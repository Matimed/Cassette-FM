import os
import socket
import time
from itertools import islice
from pathlib import Path

import pytest

from cassette_fm.agenda import EPOCA, secuencia
from cassette_fm.ajenas import SinSitio, estacion_de
from cassette_fm.bajada_piezas import BajadaPiezas, _abridor
from cassette_fm.piezas import MAX_BYTES

T = EPOCA + 30
N = 6
CATALOGO = {"tipo": "mp3", "temas": [{"id": f"{i:032x}", "duracion": 100.0 + i, "titulo": f"t{i}"} for i in range(N)]}


class Sitio:
    """El `consultar` falso: anota lo que se manda y contesta con `respuesta(mensaje)` (por defecto, todo pendiente)."""

    def __init__(self, respuesta=None):
        self.mensajes = []
        self.respuesta = respuesta or (lambda m: {"tipo": "piezas", "piezas": [{"id": i, "estado": "pendiente"}
                                                                                for i in m["ids"]]})

    def __call__(self, mensaje, respuesta, timeout=10.0):
        self.mensajes.append((mensaje, respuesta))
        r = self.respuesta(mensaje)
        if isinstance(r, Exception):
            raise r
        return r


class Reloj:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def carpeta(tmp_path):
    return tmp_path / "piezas"


@pytest.fixture
def estacion(carpeta):
    return estacion_de("Rock", CATALOGO, None, carpeta, "juan")


def secu(estacion, n=6):
    return [p for p, _ in islice(secuencia(estacion, T), n)]


def armar(carpeta, estacion, sitio=None, tope=10**9, **kw):
    sitio = sitio or Sitio()
    avisos = {"lista": 0, "fuera": []}
    reloj = Reloj()
    b = BajadaPiezas(sitio, carpeta, tope, lambda: avisos.__setitem__("lista", avisos["lista"] + 1),
                     avisos["fuera"].append, reloj=lambda: T, monotonico=reloj, **kw)
    b.seguir("juan", estacion, 0.0)
    return b, sitio, avisos, reloj


def hay(pista, tamano=10):
    pista.ruta.parent.mkdir(parents=True, exist_ok=True)
    pista.ruta.write_bytes(b"x" * tamano)


def lista(pista, url, tamano):
    return {"id": pista.id_pieza, "estado": "lista", "url": url, "tamano": tamano}


def test_pide_la_actual_y_las_dos_siguientes(carpeta, estacion):
    b, sitio, _, _ = armar(carpeta, estacion)
    b.trabajar()
    s = secu(estacion)
    assert sitio.mensajes == [({"tipo": "pedir_piezas", "usuario": "juan", "emisora": "Rock",
                                "ids": [p.id_pieza for p in s[:3]]}, "piezas")]


def test_no_pide_las_que_no_se_pueden_subir(carpeta):
    catalogo = {"tipo": "mp3", "temas": [{"id": f"{i:032x}", "duracion": 5000.0 if i in (0, 1, 2) else 100.0 + i,
                                          "titulo": "t"} for i in range(N)]}
    e = estacion_de("Rock", catalogo, None, carpeta, "juan")
    b, sitio, _, _ = armar(carpeta, e)
    b.trabajar()
    esperadas = [p.id_pieza for p in secu(e, 12) if p.duracion <= 4000][:3]      # las que no se suben, se saltean
    assert sitio.mensajes[0][0]["ids"] == esperadas


def test_no_vuelve_a_pedir_lo_que_esta_en_disco(carpeta, estacion):
    s = secu(estacion)
    b, sitio, _, _ = armar(carpeta, estacion)
    for p in s[:3]:
        hay(p)
    assert b.trabajar() > 0
    assert sitio.mensajes == []
    carpeta.joinpath(s[2].ruta.name).unlink()
    b.trabajar()
    assert [m[0]["ids"] for m in sitio.mensajes] == [[s[2].id_pieza]]


def test_nunca_mas_de_un_pedido_cada_30_s_por_pieza(carpeta, estacion):
    b, sitio, _, reloj = armar(carpeta, estacion)
    b.trabajar()
    reloj.t += 29
    espera = b.trabajar()
    assert len(sitio.mensajes) == 1 and 0 < espera <= 1.5
    reloj.t += 1.5
    b.trabajar()
    assert len(sitio.mensajes) == 2


def test_con_el_limite_o_el_corte_espera_cinco_minutos(carpeta, estacion):
    for estado in ("limite", "cortado"):
        sitio = Sitio(lambda m, estado=estado: {"tipo": "piezas", "piezas": [{"id": i, "estado": estado} for i in m["ids"]]})
        b, sitio, _, reloj = armar(carpeta, estacion, sitio)
        b.trabajar()
        reloj.t += 60
        assert b.trabajar() > 200
        assert len(sitio.mensajes) == 1
        reloj.t += 241
        b.trabajar()
        assert len(sitio.mensajes) == 2


def test_sin_piezas_en_el_sitio_espera_cinco_minutos(carpeta, estacion):
    b, sitio, _, reloj = armar(carpeta, estacion, Sitio(lambda m: {"tipo": "piezas", "estado": "sin_piezas"}))
    assert b.trabajar() > 200
    reloj.t += 100
    b.trabajar()
    assert len(sitio.mensajes) == 1


def test_sin_sitio_reintenta_a_los_30_s_sin_caerse(carpeta, estacion):
    b, sitio, _, reloj = armar(carpeta, estacion, Sitio(lambda m: SinSitio()))
    assert 29 <= b.trabajar() <= 30
    reloj.t += 30
    b.trabajar()
    assert len(sitio.mensajes) == 2


def test_baja_entera_verifica_tamano_y_avisa(carpeta, estacion, servidor_http):
    s = secu(estacion)
    servidor_http.responder("/a", b"A" * 1000, tipo="audio/ogg")
    servidor_http.responder("/b", b"B" * 1000, tipo="audio/ogg")
    respuestas = {s[0].id_pieza: lista(s[0], servidor_http.url + "/a?firma=SECRETO", 1000),
                  s[1].id_pieza: lista(s[1], servidor_http.url + "/b?firma=SECRETO", 999)}   # el tamaño no coincide
    sitio = Sitio(lambda m: {"tipo": "piezas", "piezas": [respuestas.get(i, {"id": i, "estado": "pendiente"})
                                                         for i in m["ids"]]})
    b, _, avisos, _ = armar(carpeta, estacion, sitio)
    b.trabajar()
    assert s[0].ruta.read_bytes() == b"A" * 1000 and avisos["lista"] == 1
    assert not s[1].ruta.exists()
    assert not list(carpeta.glob("*.tmp"))


def test_una_bajada_que_falla_no_deja_tmp_ni_loguea_la_url(carpeta, estacion, servidor_http, caplog):
    s = secu(estacion)
    servidor_http.responder("/roto", b"", codigo=403)
    sitio = Sitio(lambda m: {"tipo": "piezas", "piezas": [lista(s[0], servidor_http.url + "/roto?X-Amz-Signature=SECRETO", 10)]})
    b, _, avisos, _ = armar(carpeta, estacion, sitio)
    with caplog.at_level("DEBUG", logger="cassette_fm"):
        b.trabajar()
    assert not s[0].ruta.exists() and not list(carpeta.glob("*.tmp")) and avisos["lista"] == 0
    assert caplog.records and "SECRETO" not in caplog.text and "127.0.0.1" not in caplog.text


def test_una_pieza_que_pasa_el_tope_o_viene_mal_anunciada_no_se_baja(carpeta, estacion, servidor_http):
    s = secu(estacion)
    servidor_http.responder("/", b"x" * 10)
    malas = [MAX_BYTES + 1, 0, -5, "10", None, True]
    for tamano in malas:
        sitio = Sitio(lambda m, t=tamano: {"tipo": "piezas", "piezas": [lista(s[0], servidor_http.url + "/", t)]})
        b, _, avisos, _ = armar(carpeta, estacion, sitio)
        b.trabajar()
        assert not s[0].ruta.exists()
    assert servidor_http.pedidos == []


def test_una_bajada_mas_grande_de_lo_anunciado_se_corta(carpeta, estacion, servidor_http):
    s = secu(estacion)
    servidor_http.responder("/", b"x" * 5000)
    sitio = Sitio(lambda m: {"tipo": "piezas", "piezas": [lista(s[0], servidor_http.url + "/", 100)]})
    b, _, avisos, _ = armar(carpeta, estacion, sitio)
    b.trabajar()
    assert not s[0].ruta.exists() and not list(carpeta.glob("*.tmp"))


def test_empuje_de_pieza_lista_la_baja(carpeta, estacion, servidor_http):
    s = secu(estacion)
    servidor_http.responder("/p", b"P" * 50)
    b, sitio, avisos, _ = armar(carpeta, estacion)
    b.trabajar()                                                       # todo pendiente
    b.al_empuje({"tipo": "piezas", "usuario": "juan", "emisora": "Rock",
                 "piezas": [lista(s[1], servidor_http.url + "/p", 50)]})
    b.trabajar()
    assert s[1].ruta.read_bytes() == b"P" * 50 and avisos["lista"] == 1
    assert len(sitio.mensajes) == 1                                     # sin pedir de nuevo


def test_un_empuje_de_otra_emisora_se_ignora(carpeta, estacion, servidor_http):
    s = secu(estacion)
    servidor_http.responder("/p", b"P" * 50)
    b, _, avisos, _ = armar(carpeta, estacion)
    b.trabajar()
    for usuario, emisora in (("pepe", "Rock"), ("juan", "Jazz")):
        b.al_empuje({"tipo": "piezas", "usuario": usuario, "emisora": emisora,
                     "piezas": [lista(s[1], servidor_http.url + "/p", 50)]})
    b.al_empuje({"tipo": "piezas", "usuario": "juan", "emisora": "Rock", "piezas": "no"})
    b.al_empuje({"tipo": "piezas", "usuario": "juan", "emisora": "Rock",
                 "piezas": [lista(secu(estacion, 6)[5], servidor_http.url + "/p", 50), 7, {"id": 3}]})
    b.trabajar()
    assert not s[1].ruta.exists() and avisos["lista"] == 0 and servidor_http.pedidos == []


def test_fuera_del_aire_solo_si_falta_la_actual(carpeta, estacion):
    s = secu(estacion)
    hay(s[0])                                                          # la actual está
    sitio = Sitio(lambda m: {"tipo": "piezas", "piezas": [{"id": i, "estado": "fuera_del_aire"} for i in m["ids"]]})
    b, _, avisos, _ = armar(carpeta, estacion, sitio)
    b.trabajar()
    assert avisos["fuera"] == []


def test_fuera_del_aire_se_apaga_al_llegar(carpeta, estacion, servidor_http):
    s = secu(estacion)
    servidor_http.responder("/p", b"P" * 50)
    estados = {"estado": "fuera_del_aire"}
    sitio = Sitio(lambda m: {"tipo": "piezas", "piezas": [
        {"id": i, "estado": "fuera_del_aire"} if estados["estado"] == "fuera_del_aire"
        else lista(next(p for p in s if p.id_pieza == i), servidor_http.url + "/p", 50) for i in m["ids"]]})
    b, _, avisos, reloj = armar(carpeta, estacion, sitio)
    b.trabajar()
    assert avisos["fuera"] == [True]
    b.trabajar()
    assert avisos["fuera"] == [True]                                   # sin cambios no repite
    estados["estado"] = "lista"                                        # el dueño volvió
    reloj.t += 31
    b.trabajar()
    assert avisos["fuera"] == [True, False] and s[0].ruta.exists()


def test_con_el_tope_del_sitio_la_ajena_sin_su_actual_queda_fuera_del_aire(carpeta, estacion, servidor_http):
    """`limite` (la cuota de links de esta cuenta) o `cortado` (el tope del plan): sin la pieza que suena no hay audio."""
    for estado in ("limite", "cortado"):
        s = secu(estacion)
        servidor_http.responder("/p", b"P" * 50)
        contesta = {"estado": estado}
        sitio = Sitio(lambda m: {"tipo": "piezas", "piezas": [
            {"id": i, "estado": contesta["estado"]} if contesta["estado"] != "lista"
            else lista(next(p for p in s if p.id_pieza == i), servidor_http.url + "/p", 50) for i in m["ids"]]})
        b, _, avisos, reloj = armar(carpeta, estacion, sitio)
        b.trabajar()
        assert avisos["fuera"] == [True], estado
        b.trabajar()
        assert avisos["fuera"] == [True], estado                       # sin cambios no repite
        contesta["estado"] = "lista"                                   # el sitio volvió a firmar
        reloj.t += 301
        b.trabajar()
        assert avisos["fuera"] == [True, False] and s[0].ruta.exists(), estado
        s[0].ruta.unlink()


def test_con_el_tope_si_la_actual_esta_en_disco_no_hay_fuera_del_aire(carpeta, estacion):
    s = secu(estacion)
    hay(s[0])
    sitio = Sitio(lambda m: {"tipo": "piezas", "piezas": [{"id": i, "estado": "cortado"} for i in m["ids"]]})
    b, _, avisos, _ = armar(carpeta, estacion, sitio)
    b.trabajar()
    assert avisos["fuera"] == []


def test_fuera_del_aire_se_apaga_al_dejar_la_emisora(carpeta, estacion):
    sitio = Sitio(lambda m: {"tipo": "piezas", "piezas": [{"id": i, "estado": "fuera_del_aire"} for i in m["ids"]]})
    b, _, avisos, _ = armar(carpeta, estacion, sitio)
    b.trabajar()
    b.dejar()
    assert avisos["fuera"] == [True, False]
    assert b.trabajar() is None                                        # sin emisora no hay nada que hacer


def test_la_cache_borra_lo_mas_viejo_pero_no_lo_que_suena(carpeta, estacion):
    s = secu(estacion)
    for p in s[:3]:
        hay(p, 100)
    otras = [p for p in estacion.pistas if p not in s[:3]]
    reciente = time.time() - 3600
    for i, p in enumerate(otras):                                      # 3 más, de más vieja a más nueva
        hay(p, 100)
        os.utime(p.ruta, (reciente + i, reciente + i))
    for p in s[:3]:
        os.utime(p.ruta, (reciente - 1000, reciente - 1000))                                  # las que necesita son las más viejas de todas
    b, _, _, _ = armar(carpeta, estacion, tope=450)
    b.trabajar()
    assert all(p.ruta.exists() for p in s[:3])
    assert not otras[0].ruta.exists() and not otras[1].ruta.exists() and otras[2].ruta.exists()


def test_iniciar_borra_los_tmp_que_quedaron(carpeta, estacion):
    carpeta.mkdir(parents=True)
    resto = carpeta / "abc-def.opus.tmp"
    resto.write_bytes(b"x")
    b, _, _, _ = armar(carpeta, estacion)
    b.iniciar()
    try:
        assert not resto.exists()
    finally:
        b.cerrar()


def _con_mtime(pista, hace, tamano=100):
    hay(pista, tamano)
    t = time.time() - hace
    os.utime(pista.ruta, (t, t))


def test_iniciar_recorta_la_cache_al_tope_aunque_no_se_siga_ninguna_emisora(carpeta, estacion):
    piezas_ = list(estacion.pistas)
    for i, p in enumerate(piezas_[:4]):
        _con_mtime(p, 3600 - i * 100)                                  # la primera es la más vieja
    b = BajadaPiezas(Sitio(), carpeta, 250, lambda: None, lambda v: None)
    b.iniciar()
    try:
        assert [p.ruta.exists() for p in piezas_[:4]] == [False, False, True, True]
    finally:
        b.cerrar()


def test_la_cache_borra_lo_que_lleva_mas_de_siete_dias_sin_usarse(carpeta, estacion):
    s = secu(estacion)
    otras = [p for p in estacion.pistas if p not in s[:3]]
    _con_mtime(otras[0], 8 * 86400)                                    # vieja
    _con_mtime(otras[1], 6 * 86400)                                    # todavía vale
    _con_mtime(s[0], 9 * 86400)                                        # vieja, pero es la que suena: no se toca
    b, _, _, _ = armar(carpeta, estacion)                              # el tope es enorme: solo cuenta la edad
    b.trabajar()
    assert not otras[0].ruta.exists() and otras[1].ruta.exists() and s[0].ruta.exists()


def test_iniciar_tambien_borra_lo_de_mas_de_siete_dias(carpeta, estacion):
    p = estacion.pistas[0]
    _con_mtime(p, 8 * 86400)
    b = BajadaPiezas(Sitio(), carpeta, 10**9, lambda: None, lambda v: None)
    b.iniciar()
    try:
        assert not p.ruta.exists()
    finally:
        b.cerrar()


def test_el_hilo_trabaja_y_se_cierra(carpeta, estacion):
    sitio = Sitio()
    b = BajadaPiezas(sitio, carpeta, 10**9, lambda: None, lambda v: None)
    b.iniciar()
    b.seguir("juan", estacion, 0.0)
    import time
    t0 = time.monotonic()
    while not sitio.mensajes and time.monotonic() - t0 < 3:
        time.sleep(0.02)
    b.cerrar()
    assert sitio.mensajes and sitio.mensajes[0][0]["tipo"] == "pedir_piezas"


def _siempre_lista(pista, url, tamano=10):
    return Sitio(lambda m: {"tipo": "piezas", "piezas": [lista(pista, url, tamano)]})


def test_una_pieza_que_baja_y_falla_espera_el_doble_cada_vez_hasta_diez_minutos(carpeta, estacion, servidor_http):
    s = secu(estacion)
    servidor_http.responder("/roto", b"", codigo=403)
    hay(s[1])
    hay(s[2])                                                            # las otras dos ya están: solo falla la actual
    b, sitio, _, reloj = armar(carpeta, estacion, _siempre_lista(s[0], servidor_http.url + "/roto"))
    esperas = []
    for _ in range(8):
        b.trabajar()
        n = len(sitio.mensajes)
        esperas.append(round(b._proximo[s[0].id_pieza] - reloj.t))
        reloj.t = b._proximo[s[0].id_pieza] - 1
        b.trabajar()
        assert len(sitio.mensajes) == n                                  # un segundo antes de tiempo no pide
        reloj.t += 1
    assert esperas == [30, 60, 120, 240, 480, 600, 600, 600]


def test_un_link_entregado_por_hora_se_acota_con_tres_piezas_rotas(carpeta, estacion, servidor_http):
    s = secu(estacion)
    servidor_http.responder("/roto", b"", codigo=403)
    sitio = Sitio(lambda m: {"tipo": "piezas", "piezas": [lista(next(p for p in s if p.id_pieza == i),
                                                                  servidor_http.url + "/roto", 10) for i in m["ids"]]})
    b, sitio, _, reloj = armar(carpeta, estacion, sitio)
    entregados = 0
    inicio = reloj.t
    while reloj.t - inicio < 3600:
        b.trabajar()
        reloj.t += 1
    entregados = sum(len(m[0]["ids"]) for m in sitio.mensajes)
    assert entregados <= 3 * 12                                         # eran 360 por hora con 30 s fijos


def test_una_pieza_que_sirve_vuelve_a_empezar_el_retroceso(carpeta, estacion, servidor_http):
    s = secu(estacion)
    servidor_http.responder("/p", b"P" * 10)
    hay(s[1])
    hay(s[2])
    b, sitio, avisos, reloj = armar(carpeta, estacion, _siempre_lista(s[0], servidor_http.url + "/p", 10))
    b._vista = b._generacion                                             # (sin esto el primer pase vacía lo recordado)
    b._entregas[s[0].id_pieza] = 4                                       # venía fallando
    b._proximo[s[0].id_pieza] = reloj.t + 240
    hay(s[0])                                                            # y esta vez quedó en la caché
    b.trabajar()
    assert b._entregas[s[0].id_pieza] == 4                               # todavía dentro del retroceso: no se sabe
    reloj.t += 241
    b.trabajar()
    assert s[0].id_pieza not in b._entregas                              # sobrevivió al retroceso: sirvió
    s[0].ruta.unlink()
    b.trabajar()                                                         # la baja de nuevo: su retroceso vuelve a 30 s
    assert b._entregas[s[0].id_pieza] == 1 and round(b._proximo[s[0].id_pieza] - reloj.t) == 30


def test_un_link_que_no_es_http_no_se_abre(carpeta, estacion):
    s = secu(estacion)
    abiertos = []
    for url in ("file:///etc/passwd", "ftp://x/y", "//host/x", "http://[mal", "/etc/passwd"):
        b, _, avisos, _ = armar(carpeta, estacion, _siempre_lista(s[0], url), bajar=lambda *a, **k: abiertos.append(a))
        b.trabajar()
        assert not s[0].ruta.exists() and avisos["lista"] == 0
    assert abiertos == []


def test_el_abridor_de_las_bajadas_solo_habla_http_y_https():
    import urllib.request as ur
    tipos = {type(h) for h in _abridor().handlers}
    assert ur.HTTPHandler in tipos and ur.HTTPSHandler in tipos
    assert not tipos & {ur.FTPHandler, ur.FileHandler, ur.DataHandler}


def test_una_redireccion_a_otro_esquema_no_se_sigue(carpeta, estacion, servidor_http):
    """El link firmado redirige a un ftp:// (que `urlopen` por defecto sí seguiría): no se conecta a nadie."""
    s = secu(estacion)
    with socket.socket() as oyente:
        oyente.bind(("127.0.0.1", 0))
        oyente.listen()
        oyente.settimeout(0.5)
        destino = f"ftp://127.0.0.1:{oyente.getsockname()[1]}/pieza"
        servidor_http.responder("/r", b"", codigo=302, encabezados={"Location": destino})
        b, _, avisos, _ = armar(carpeta, estacion, _siempre_lista(s[0], servidor_http.url + "/r"))
        b.trabajar()
        with pytest.raises(socket.timeout):
            oyente.accept()
    assert not s[0].ruta.exists() and avisos["lista"] == 0 and not list(carpeta.glob("*.tmp"))


def test_una_redireccion_http_a_http_si_se_sigue(carpeta, estacion, servidor_http):
    s = secu(estacion)
    servidor_http.responder("/r", b"", codigo=302, encabezados={"Location": servidor_http.url + "/p"})
    servidor_http.responder("/p", b"P" * 10, tipo="audio/ogg")
    b, _, avisos, _ = armar(carpeta, estacion, _siempre_lista(s[0], servidor_http.url + "/r"))
    b.trabajar()
    assert s[0].ruta.read_bytes() == b"P" * 10 and avisos["lista"] == 1


def test_deja_de_mirar_cada_poco_si_el_reproductor_descarto_una_pieza(carpeta, estacion):
    s = secu(estacion)
    for p in s[:3]:
        hay(p)
    b, sitio, _, reloj = armar(carpeta, estacion)
    assert b.trabajar() <= 15


# --- el arranque en frío: la pieza del tema actual suena por un FIFO mientras se baja ---

import threading            # noqa: E402
import urllib.request       # noqa: E402

from test_ogg import opus_head, pagina     # noqa: E402

PRE_SKIP = 312
LARGO = {"tipo": "mp3", "temas": [{"id": f"{i:032x}", "duracion": 300.0 + i, "titulo": f"t{i}"} for i in range(N)]}


def pieza_sintetica(duracion: float, cuerpo: int = 1000):
    """Un Ogg Opus de `duracion` páginas de 1 s y del mismo largo cada una: (bytes, fin del encabezado, inicio de cada página
    de audio)."""
    cabeza = pagina(opus_head(PRE_SKIP), 0, tipo=2) + pagina(b"OpusTags" + b"x" * 40, 0, secuencia=1)
    audio = [pagina(bytes([k % 250]) * cuerpo, PRE_SKIP + 48000 * (k + 1), secuencia=2 + k) for k in range(int(duracion))]
    inicios = [len(cabeza) + sum(len(a) for a in audio[:k]) for k in range(len(audio))]
    return cabeza + b"".join(audio), len(cabeza), inicios


class Respuesta:
    """La respuesta de un GET falso: `status`, `headers`, `read1` por trozos de lo que el servidor quiera; `antes(n)` se llama
    antes de cada trozo (para frenar o fallar a mitad) con los bytes ya entregados."""

    def __init__(self, status, cuerpo, headers, antes=None):
        self.status, self.headers, self._cuerpo, self._pos, self._antes = status, headers, cuerpo, 0, antes

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def close(self):
        pass

    def read1(self, n=-1):
        if self._antes is not None:
            self._antes(self._pos)
        trozo = self._cuerpo[self._pos:self._pos + (4000 if n < 0 else min(n, 4000))]
        self._pos += len(trozo)
        return trozo

    def read(self, n=-1):
        if n is None or n < 0:
            n = len(self._cuerpo) - self._pos
        trozo = self._cuerpo[self._pos:self._pos + n]
        self._pos += len(trozo)
        return trozo


class Servidor:
    """El `bajar` falso: entiende `Range: bytes=a-b` sobre `datos` (o lo ignora, con `ignora_rango`). `pedidos`: lo pedido
    (el `Range` o None para un GET entero). `antes`: ver `Respuesta`, solo para el GET del resto."""

    def __init__(self, datos: bytes, ignora_rango=False, antes=None, contenido=None):
        self.datos, self.ignora_rango, self.antes, self.contenido, self.pedidos = datos, ignora_rango, antes, contenido, []

    def __call__(self, pedido, timeout=None):
        rango = pedido.get_header("Range") if isinstance(pedido, urllib.request.Request) else None
        self.pedidos.append(rango)
        total = len(self.datos)
        if rango is None or self.ignora_rango:
            return Respuesta(200, self.datos, {})
        primero, ultimo = rango.removeprefix("bytes=").split("-")
        primero, ultimo = int(primero), min(int(ultimo), total - 1) if ultimo else total - 1
        return Respuesta(206, self.datos[primero:ultimo + 1],
                         {"Content-Range": self.contenido or f"bytes {primero}-{ultimo}/{total}"},
                         self.antes if ultimo == total - 1 and primero > 0 else None)


class Lector:
    """Hace de mpv: cuando le avisan del corte abre el FIFO y lee hasta que se cierra."""

    def __init__(self):
        self.avisos, self.datos, self.listo, self.hilos = [], bytearray(), threading.Event(), []

    def al_corte(self, pista, fifo, inicio):
        self.avisos.append((pista, inicio))

        def leer():
            with open(fifo, "rb") as f:
                while bloque := f.read(4096):
                    self.datos += bloque
            self.listo.set()
        hilo = threading.Thread(target=leer, daemon=True)
        hilo.start()
        self.hilos.append(hilo)


@pytest.fixture
def estacion_larga(carpeta):
    return estacion_de("Rock", LARGO, None, carpeta, "juan")


def en_frio(carpeta, estacion, tmp_path, servidor, lector, fallidos=None, ajuste=0.0, **kw):
    """Una BajadaPiezas que ve la pieza actual lista en `http://pieza` y solo esa; devuelve (b, sitio, avisos, pieza)."""
    s = secu(estacion)
    sitio = Sitio(lambda m: {"tipo": "piezas", "piezas": [
        lista(s[0], "http://pieza/firmada?X-Amz-Signature=SECRETO", len(servidor.datos)) if i == s[0].id_pieza
        else {"id": i, "estado": "pendiente"} for i in m["ids"]]})
    b, sitio, avisos, _ = armar(carpeta, estacion, sitio, bajar=servidor, runtime=tmp_path / "runtime",
                                al_corte=lector.al_corte, al_corte_fallido=lambda pista, fifo: (fallidos if fallidos is not None else []).append(pista), **kw)
    if ajuste:
        b.seguir("juan", estacion, ajuste)
    return b, sitio, avisos, s[0]


def esperar_corte(b, segundos=5.0):
    corte = b._corte
    assert corte is not None
    corte.hilo.join(segundos)
    assert not corte.hilo.is_alive()


def rango_resto(servidor):
    """El byte desde el que se pidió el resto (el encabezado se pide en paralelo: el orden de los dos GET no importa)."""
    (rango,) = [r for r in servidor.pedidos if r is not None and r != "bytes=0-16383"]
    return int(rango.removeprefix("bytes=").removesuffix("-"))


def margen(tamano, duracion):
    return min(0.03 * tamano, 4.0 * tamano / duracion)


def sin_restos(carpeta, tmp_path):
    assert not list(carpeta.glob("*.tmp")) and not list(carpeta.glob("*.opus"))
    assert not list((tmp_path / "runtime").iterdir())


def test_el_arranque_pide_el_encabezado_y_el_resto_y_avisa_al_sitio(carpeta, estacion_larga, tmp_path):
    actual = secu(estacion_larga)[0]
    datos, fin, inicios = pieza_sintetica(actual.duracion)
    servidor, lector = Servidor(datos), Lector()
    b, sitio, avisos, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector)
    b.trabajar()
    esperar_corte(b)
    assert sitio.mensajes[0][0]["arranque"] == [actual.id_pieza]
    assert len(servidor.pedidos) == 2 and "bytes=0-16383" in servidor.pedidos
    desde = rango_resto(servidor)
    esperado = int(len(datos) * (33.0 / actual.duracion) - margen(len(datos), actual.duracion))   # la agenda más 3 s
    assert desde == esperado and desde > fin


def test_lo_que_sale_por_el_fifo_es_el_encabezado_y_las_paginas_desde_la_agenda(carpeta, estacion_larga, tmp_path):
    actual = secu(estacion_larga)[0]
    datos, fin, inicios = pieza_sintetica(actual.duracion)
    servidor, lector = Servidor(datos), Lector()
    b, _, avisos, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector)
    b.trabajar()
    esperar_corte(b)
    assert lector.listo.wait(5)
    assert lector.avisos == [(actual, pytest.approx(30.0))]                # el segundo en que empieza el audio que sale
    assert bytes(lector.datos) == datos[:fin] + datos[inicios[30]:]       # la página que termina en el segundo 31
    assert avisos["lista"] == 0                                            # no es una pieza de la caché
    assert actual.id_pieza not in b._entregas                              # se sirvió entera: sin retroceso para la próxima
    sin_restos(carpeta, tmp_path)


def test_el_corte_no_vuelve_a_pedirse_mientras_suena(carpeta, estacion_larga, tmp_path):
    actual = secu(estacion_larga)[0]
    datos, _, _ = pieza_sintetica(actual.duracion)
    puerta = threading.Event()
    servidor, lector = Servidor(datos, antes=lambda n: puerta.wait(5) if n > 100_000 else None), Lector()
    b, sitio, _, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector)
    hilo = threading.Thread(target=b.trabajar, daemon=True)
    hilo.start()
    t0 = time.monotonic()
    while len(lector.datos) < 1000 and time.monotonic() - t0 < 5:
        time.sleep(0.01)
    assert len(lector.datos) >= 1000                                       # ya suena, con la bajada a medias
    assert b._cortando(actual.id_pieza)
    assert not list(carpeta.glob("*"))                                     # nada del corte en la caché...
    (privada,) = (tmp_path / "runtime").glob("corte-*")                    # ...todo en su carpeta privada
    assert privada.stat().st_mode & 0o777 == 0o700 and sorted(p.name for p in privada.iterdir()) == ["pieza.fifo", "resto.tmp"]
    puerta.set()
    hilo.join(5)
    esperar_corte(b)
    assert lector.listo.wait(5)
    sin_restos(carpeta, tmp_path)


def test_con_la_estimacion_pasada_cae_a_la_bajada_entera(carpeta, estacion_larga, tmp_path, monkeypatch):
    from cassette_fm import bajada_piezas
    monkeypatch.setattr(bajada_piezas, "_MARGEN_VBR", -0.3)                # el byte estimado queda 30 % después
    actual = secu(estacion_larga)[0]
    datos, _, _ = pieza_sintetica(actual.duracion)
    servidor, lector = Servidor(datos), Lector()
    b, _, avisos, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector)
    b.trabajar()
    assert len(servidor.pedidos) == 3 and servidor.pedidos[2] is None      # el encabezado, el resto, y la pieza entera
    assert actual.ruta.read_bytes() == datos and avisos["lista"] == 1
    assert lector.avisos == [] and b._corte is None
    assert [p.name for p in carpeta.glob("*")] == [actual.ruta.name] and not list((tmp_path / "runtime").iterdir())


def test_con_un_200_en_vez_de_206_cae_a_la_bajada_entera(carpeta, estacion_larga, tmp_path, caplog):
    actual = secu(estacion_larga)[0]
    datos, _, _ = pieza_sintetica(actual.duracion)
    servidor, lector = Servidor(datos, ignora_rango=True), Lector()
    b, _, avisos, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector)
    with caplog.at_level("DEBUG", logger="cassette_fm"):
        b.trabajar()
    assert caplog.records and "SECRETO" not in caplog.text and "pieza/firmada" not in caplog.text
    assert sorted(servidor.pedidos[:2]) == sorted(["bytes=0-16383", f"bytes={rango_resto(servidor)}-"])
    assert servidor.pedidos[2:] == [None]                                  # después, la pieza entera
    assert actual.ruta.read_bytes() == datos and avisos["lista"] == 1 and lector.avisos == []
    assert not list(carpeta.glob("*.tmp"))


def test_con_un_contenido_que_no_es_el_pedido_cae_a_la_bajada_entera(carpeta, estacion_larga, tmp_path):
    actual = secu(estacion_larga)[0]
    datos, _, _ = pieza_sintetica(actual.duracion)
    servidor, lector = Servidor(datos, contenido="bytes 0-5/99"), Lector()
    b, _, avisos, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector)
    b.trabajar()
    assert actual.ruta.read_bytes() == datos and avisos["lista"] == 1 and lector.avisos == []


def test_cambiar_de_emisora_en_medio_corta_todo(carpeta, estacion_larga, tmp_path):
    actual = secu(estacion_larga)[0]
    datos, _, _ = pieza_sintetica(actual.duracion)
    puerta = threading.Event()
    servidor, lector = Servidor(datos, antes=lambda n: puerta.wait(5) if n > 100_000 else None), Lector()
    b, _, avisos, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector)
    hilo = threading.Thread(target=b.trabajar, daemon=True)
    hilo.start()
    t0 = time.monotonic()
    while len(lector.datos) < 1000 and time.monotonic() - t0 < 5:
        time.sleep(0.01)
    corte = b._corte
    b.dejar()
    puerta.set()
    hilo.join(5)
    corte.hilo.join(5)
    assert not hilo.is_alive() and not corte.hilo.is_alive() and lector.listo.wait(5)
    assert len(lector.datos) < len(datos) and avisos["lista"] == 0
    sin_restos(carpeta, tmp_path)


def test_con_menos_de_diez_segundos_del_tema_no_hay_arranque(carpeta, estacion_larga, tmp_path):
    actual = secu(estacion_larga)[0]
    datos, _, _ = pieza_sintetica(actual.duracion)
    servidor, lector = Servidor(datos), Lector()
    b, sitio, avisos, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector, ajuste=actual.duracion - 30 - 5)
    b.trabajar()
    assert "arranque" not in sitio.mensajes[0][0]
    assert servidor.pedidos == [None] and actual.ruta.read_bytes() == datos and lector.avisos == []


def test_sin_runtime_o_sin_al_corte_no_hay_arranque(carpeta, estacion_larga, tmp_path):
    actual = secu(estacion_larga)[0]
    datos, _, _ = pieza_sintetica(actual.duracion)
    servidor = Servidor(datos)
    sitio = Sitio(lambda m: {"tipo": "piezas", "piezas": [lista(actual, "http://pieza/x", len(datos))
                                                          if i == actual.id_pieza else {"id": i, "estado": "pendiente"}
                                                          for i in m["ids"]]})
    b, sitio, _, _ = armar(carpeta, estacion_larga, sitio, bajar=servidor)
    b.trabajar()
    assert "arranque" not in sitio.mensajes[0][0] and servidor.pedidos == [None]


def test_una_bajada_que_falla_despues_de_empezar_a_sonar_avisa_y_no_deja_restos(carpeta, estacion_larga, tmp_path, caplog):
    actual = secu(estacion_larga)[0]
    datos, _, _ = pieza_sintetica(actual.duracion)

    def romper(n):
        if n > 100_000:
            raise OSError("se cortó la red")
    servidor, lector, fallidos = Servidor(datos, antes=romper), Lector(), []
    b, _, avisos, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector, fallidos)
    with caplog.at_level("DEBUG", logger="cassette_fm"):
        b.trabajar()
    esperar_corte(b)
    assert lector.listo.wait(5)
    assert caplog.records and "SECRETO" not in caplog.text and "pieza/firmada" not in caplog.text
    assert fallidos == [actual] and avisos["lista"] == 0
    assert len(lector.datos) < len(datos)
    assert not b._cortando(actual.id_pieza) and b._entregas[actual.id_pieza] == 1      # el retroceso sigue
    sin_restos(carpeta, tmp_path)


def test_si_mpv_no_abre_el_fifo_se_limpia_y_se_avisa(carpeta, estacion_larga, tmp_path, monkeypatch):
    from cassette_fm import bajada_piezas
    monkeypatch.setattr(bajada_piezas, "_ESPERA_FIFO", 0.3)
    actual = secu(estacion_larga)[0]
    datos, _, _ = pieza_sintetica(actual.duracion)
    avisos_corte, fallidos = [], []
    servidor = Servidor(datos)
    lector = Lector()
    lector.al_corte = lambda pista, fifo, inicio: avisos_corte.append(inicio)         # nadie abre el FIFO
    b, _, avisos, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector, fallidos)
    b.trabajar()
    esperar_corte(b)
    assert len(avisos_corte) == 1 and fallidos == [actual]
    sin_restos(carpeta, tmp_path)


def test_si_mpv_cierra_el_fifo_antes_de_tiempo_no_es_un_error(carpeta, estacion_larga, tmp_path):
    actual = secu(estacion_larga)[0]
    datos, _, _ = pieza_sintetica(actual.duracion)
    fallidos = []

    class Medio(Lector):
        def al_corte(self, pista, fifo, inicio):
            def leer():
                with open(fifo, "rb") as f:
                    self.datos += f.read(2000)             # lee un poco y se va
                self.listo.set()
            threading.Thread(target=leer, daemon=True).start()
    servidor, lector = Servidor(datos), Medio()
    b, _, _, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector, fallidos)
    b.trabajar()
    esperar_corte(b)
    assert fallidos == []
    sin_restos(carpeta, tmp_path)


def test_las_piezas_siguientes_se_bajan_enteras_despues_del_arranque(carpeta, estacion_larga, tmp_path):
    s = secu(estacion_larga)
    datos = {p.id_pieza: pieza_sintetica(p.duracion)[0] for p in s[:3]}
    pedidos = []

    def bajar(pedido, timeout=None):
        url = pedido.full_url if isinstance(pedido, urllib.request.Request) else pedido
        id = url.rsplit("/", 1)[1]
        return Servidor(datos[id])(pedido, timeout)
    sitio = Sitio(lambda m: {"tipo": "piezas", "piezas": [lista(next(p for p in s if p.id_pieza == i),
                                                                "http://pieza/" + i, len(datos[i])) for i in m["ids"]]})
    lector = Lector()
    b, _, avisos, _ = armar(carpeta, estacion_larga, sitio, bajar=bajar, runtime=tmp_path / "runtime",
                            al_corte=lector.al_corte)
    b.trabajar()
    esperar_corte(b)
    assert not s[0].ruta.exists() and s[1].ruta.read_bytes() == datos[s[1].id_pieza]
    assert s[2].ruta.read_bytes() == datos[s[2].id_pieza] and avisos["lista"] == 2
    assert lector.listo.wait(5)


def test_iniciar_borra_los_fifo_que_dejo_una_sesion_caida(carpeta, estacion, tmp_path):
    resto = tmp_path / "runtime" / "corte-abc123"
    resto.mkdir(parents=True)
    os.mkfifo(resto / "pieza.fifo")
    otro = tmp_path / "runtime" / "mpv.sock"
    otro.write_bytes(b"")
    b, _, _, _ = armar(carpeta, estacion, runtime=tmp_path / "runtime")
    b.iniciar()
    try:
        assert not resto.exists() and otro.exists()
    finally:
        b.cerrar()


def test_el_corte_sigue_contando_como_sonando_hasta_el_final_del_tema_aunque_el_alimentador_termine(carpeta, estacion_larga,
                                                                                                    tmp_path):
    actual = secu(estacion_larga)[0]
    datos, _, _ = pieza_sintetica(actual.duracion)
    servidor, lector = Servidor(datos), Lector()
    b, sitio, _, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector)
    reloj = b._monotonico
    b.trabajar()
    esperar_corte(b)                                                       # el alimentador ya le entregó todo a mpv
    assert b._cortando(actual.id_pieza)
    reloj.t += 100                                                         # y mpv lo sigue tocando
    b.trabajar()
    assert all(actual.id_pieza not in m[0]["ids"] for m in sitio.mensajes[1:]) and len(servidor.pedidos) == 2
    reloj.t += actual.duracion - 30 - 100 + 1                              # pasó el final del tema
    assert not b._cortando(actual.id_pieza)


def test_un_corte_cortado_deja_de_contar_como_sonando(carpeta, estacion_larga, tmp_path):
    actual = secu(estacion_larga)[0]
    datos, _, _ = pieza_sintetica(actual.duracion)
    servidor, lector = Servidor(datos), Lector()
    b, _, _, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector)
    b.trabajar()
    esperar_corte(b)
    assert b._cortando(actual.id_pieza)
    b.dejar()
    assert not b._cortando(actual.id_pieza)


def test_el_aviso_de_corte_fallido_lleva_el_fifo_del_corte(carpeta, estacion_larga, tmp_path):
    actual = secu(estacion_larga)[0]
    datos, _, _ = pieza_sintetica(actual.duracion)

    def romper(n):
        if n > 100_000:
            raise OSError("se cortó la red")
    servidor, lector, avisos_fallo = Servidor(datos, antes=romper), Lector(), []
    s = secu(estacion_larga)
    sitio = Sitio(lambda m: {"tipo": "piezas", "piezas": [
        lista(s[0], "http://pieza/x", len(datos)) if i == s[0].id_pieza else {"id": i, "estado": "pendiente"}
        for i in m["ids"]]})
    fifos = []

    def al_corte(pista, fifo, inicio):
        fifos.append(fifo)
        lector.al_corte(pista, fifo, inicio)
    b, _, _, _ = armar(carpeta, estacion_larga, sitio, bajar=servidor, runtime=tmp_path / "runtime", al_corte=al_corte,
                       al_corte_fallido=lambda pista, fifo: avisos_fallo.append((pista, fifo)))
    b.trabajar()
    esperar_corte(b)
    assert avisos_fallo == [(actual, fifos[0])]


def respuestas_por_estado(s, url, tamano, estado):
    """Un sitio que contesta lo de `estado["actual"]` ("pendiente" o "lista") para la pieza actual y `pendiente` al resto."""
    return Sitio(lambda m: {"tipo": "piezas", "piezas": [
        lista(s[0], url, tamano) if i == s[0].id_pieza and estado["actual"] == "lista" else {"id": i, "estado": "pendiente"}
        for i in m["ids"]]})


def test_la_actual_empujada_lista_se_vuelve_a_pedir_con_arranque_y_suena_mientras_se_baja(carpeta, estacion_larga, tmp_path):
    s = secu(estacion_larga)
    datos, fin, inicios = pieza_sintetica(s[0].duracion)
    estado = {"actual": "pendiente"}
    sitio = respuestas_por_estado(s, "http://pieza/nueva?X-Amz-Signature=SECRETO", len(datos), estado)
    servidor, lector = Servidor(datos), Lector()
    b, sitio, avisos, _ = armar(carpeta, estacion_larga, sitio, bajar=servidor, runtime=tmp_path / "runtime",
                                al_corte=lector.al_corte)
    b.trabajar()
    assert "arranque" in sitio.mensajes[0][0] and servidor.pedidos == []            # todo pendiente: nada que bajar
    estado["actual"] = "lista"                                                       # el dueño la subió
    b.al_empuje({"tipo": "piezas", "usuario": "juan", "emisora": "Rock",
                 "piezas": [lista(s[0], "http://pieza/del-empuje", len(datos))]})
    b.trabajar()                                                                     # enseguida, sin esperar los 30 s
    esperar_corte(b)
    assert sitio.mensajes[1][0]["ids"] == [s[0].id_pieza] and sitio.mensajes[1][0]["arranque"] == [s[0].id_pieza]
    assert len(servidor.pedidos) == 2 and servidor.pedidos[0] == "bytes=0-16383"    # dos rangos con el link nuevo, no el entero
    assert lector.listo.wait(5) and bytes(lector.datos) == datos[:fin] + datos[inicios[30]:]
    assert not s[0].ruta.exists() and avisos["lista"] == 0
    sin_restos(carpeta, tmp_path)


def test_una_pieza_que_no_es_la_actual_empujada_lista_se_baja_entera(carpeta, estacion_larga, tmp_path):
    s = secu(estacion_larga)
    datos, _, _ = pieza_sintetica(s[1].duracion)
    servidor, lector = Servidor(datos), Lector()
    b, sitio, avisos, _ = armar(carpeta, estacion_larga, Sitio(), bajar=servidor, runtime=tmp_path / "runtime",
                                al_corte=lector.al_corte)
    b.trabajar()
    b.al_empuje({"tipo": "piezas", "usuario": "juan", "emisora": "Rock", "piezas": [lista(s[1], "http://pieza/x", len(datos))]})
    b.trabajar()
    assert servidor.pedidos == [None] and s[1].ruta.read_bytes() == datos and avisos["lista"] == 1
    assert lector.avisos == [] and len(sitio.mensajes) == 1


def test_la_actual_empujada_con_menos_de_diez_segundos_se_baja_entera(carpeta, estacion_larga, tmp_path):
    s = secu(estacion_larga)
    datos, _, _ = pieza_sintetica(s[0].duracion)
    servidor, lector = Servidor(datos), Lector()
    b, sitio, avisos, _ = armar(carpeta, estacion_larga, Sitio(), bajar=servidor, runtime=tmp_path / "runtime",
                                al_corte=lector.al_corte)
    b.seguir("juan", estacion_larga, s[0].duracion - 30 - 5)                         # quedan 5 s del tema
    b.trabajar()
    b.al_empuje({"tipo": "piezas", "usuario": "juan", "emisora": "Rock", "piezas": [lista(s[0], "http://pieza/x", len(datos))]})
    b.trabajar()
    assert servidor.pedidos == [None] and s[0].ruta.read_bytes() == datos and lector.avisos == []


def test_la_actual_empujada_con_el_corte_sonando_no_se_vuelve_a_pedir(carpeta, estacion_larga, tmp_path):
    actual = secu(estacion_larga)[0]
    datos, _, _ = pieza_sintetica(actual.duracion)
    servidor, lector = Servidor(datos), Lector()
    b, sitio, _, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector)
    b.trabajar()
    esperar_corte(b)
    n, pedidos = len(sitio.mensajes), len(servidor.pedidos)
    b.al_empuje({"tipo": "piezas", "usuario": "juan", "emisora": "Rock",
                 "piezas": [lista(actual, "http://pieza/otra", len(datos))]})
    b.trabajar()
    assert all(actual.id_pieza not in m[0]["ids"] for m in sitio.mensajes[n:]) and len(servidor.pedidos) == pedidos
    assert not actual.ruta.exists()


def test_la_actual_empujada_con_arranque_se_arranca_con_ese_link_sin_volver_a_pedir(carpeta, estacion_larga, tmp_path):
    s = secu(estacion_larga)
    datos, fin, inicios = pieza_sintetica(s[0].duracion)
    servidor, lector = Servidor(datos), Lector()
    b, sitio, avisos, _ = armar(carpeta, estacion_larga, Sitio(), bajar=servidor, runtime=tmp_path / "runtime",
                                al_corte=lector.al_corte)
    b.trabajar()
    assert sitio.mensajes[0][0]["arranque"] == [s[0].id_pieza]
    b.al_empuje({"tipo": "piezas", "usuario": "juan", "emisora": "Rock",
                 "piezas": [{**lista(s[0], "http://pieza/del-empuje", len(datos)), "arranque": True}]})
    b.trabajar()
    esperar_corte(b)
    assert len(sitio.mensajes) == 1                                                  # no se vuelve a pedir
    assert len(servidor.pedidos) == 2 and servidor.pedidos[0] == "bytes=0-16383"
    assert lector.listo.wait(5) and bytes(lector.datos) == datos[:fin] + datos[inicios[30]:]
    assert not s[0].ruta.exists() and avisos["lista"] == 0
    sin_restos(carpeta, tmp_path)


def test_la_actual_empujada_con_arranque_pero_con_menos_de_diez_segundos_se_baja_entera(carpeta, estacion_larga, tmp_path):
    s = secu(estacion_larga)
    datos, _, _ = pieza_sintetica(s[0].duracion)
    servidor, lector = Servidor(datos), Lector()
    b, sitio, avisos, _ = armar(carpeta, estacion_larga, Sitio(), bajar=servidor, runtime=tmp_path / "runtime",
                                al_corte=lector.al_corte)
    b.seguir("juan", estacion_larga, s[0].duracion - 30 - 5)
    b.trabajar()
    b.al_empuje({"tipo": "piezas", "usuario": "juan", "emisora": "Rock",
                 "piezas": [{**lista(s[0], "http://pieza/x", len(datos)), "arranque": True}]})
    b.trabajar()
    assert servidor.pedidos == [None] and s[0].ruta.read_bytes() == datos and lector.avisos == []


@pytest.mark.parametrize("sitio_nuevo", [True, False], ids=["con arranque en el empuje", "sitio viejo: se vuelve a pedir"])
def test_la_actual_se_arranca_antes_de_bajar_las_otras_piezas_empujadas(carpeta, estacion_larga, tmp_path, sitio_nuevo):
    s = secu(estacion_larga)
    datos = {p.id_pieza: pieza_sintetica(p.duracion)[0] for p in s[:2]}
    registro, estado = [], {"actual": "pendiente"}

    def bajar(pedido, timeout=None):
        url = pedido.full_url if isinstance(pedido, urllib.request.Request) else pedido
        registro.append(("get", url.rsplit("/", 1)[1], pedido.get_header("Range") if hasattr(pedido, "get_header") else None))
        return Servidor(datos[url.rsplit("/", 1)[1]])(pedido, timeout)

    def sitio_responde(m):
        registro.append(("pedido", tuple(m["ids"])))
        return {"tipo": "piezas", "piezas": [
            lista(s[0], "http://pieza/" + s[0].id_pieza, len(datos[s[0].id_pieza])) if i == s[0].id_pieza
            and estado["actual"] == "lista" else {"id": i, "estado": "pendiente"} for i in m["ids"]]}
    lector = Lector()
    b, _, _, _ = armar(carpeta, estacion_larga, Sitio(sitio_responde), bajar=bajar, runtime=tmp_path / "runtime",
                       al_corte=lector.al_corte)
    b.trabajar()                                                                     # todo pendiente
    estado["actual"] = "lista"
    del registro[:]
    marca = {"arranque": True} if sitio_nuevo else {}
    b.al_empuje({"tipo": "piezas", "usuario": "juan", "emisora": "Rock", "piezas": [
        {**lista(s[1], "http://pieza/" + s[1].id_pieza, len(datos[s[1].id_pieza]))},         # primero la otra, en el empuje
        {**lista(s[0], "http://pieza/" + s[0].id_pieza, len(datos[s[0].id_pieza])), **marca}]})
    b.trabajar()
    esperar_corte(b)
    primero_actual = next(i for i, r in enumerate(registro) if r[0] == "get" and r[1] == s[0].id_pieza and r[2])
    entera_otra = next(i for i, r in enumerate(registro) if r[0] == "get" and r[1] == s[1].id_pieza)
    assert primero_actual < entera_otra
    assert s[1].ruta.read_bytes() == datos[s[1].id_pieza] and not s[0].ruta.exists()
    assert (("pedido", (s[0].id_pieza,)) in registro) == (not sitio_nuevo)           # solo el sitio viejo la vuelve a pedir


def test_un_tema_largo_arranca_con_un_margen_acotado_en_segundos(carpeta, tmp_path):
    catalogo = {"tipo": "mp3", "temas": [{"id": f"{i:032x}", "duracion": 3600.0 + i, "titulo": f"t{i}"} for i in range(N)]}
    estacion = estacion_de("Rock", catalogo, None, carpeta, "juan")
    actual = secu(estacion)[0]
    datos, fin, inicios = pieza_sintetica(actual.duracion, cuerpo=6000)             # ~22 MB: el 3 % pasaba los 512 KB de antes
    assert 0.03 * len(datos) > 512 * 1024
    servidor, lector = Servidor(datos), Lector()
    b, _, avisos, _ = en_frio(carpeta, estacion, tmp_path, servidor, lector)
    b.trabajar()
    esperar_corte(b)
    desde = rango_resto(servidor)
    assert len(datos) * (33.0 / actual.duracion) - desde == pytest.approx(4 * len(datos) / actual.duracion, abs=2)   # 4 s
    assert lector.listo.wait(10) and bytes(lector.datos) == datos[:fin] + datos[inicios[30]:]
    assert avisos["lista"] == 0 and not actual.ruta.exists()
    sin_restos(carpeta, tmp_path)


def test_el_encabezado_y_el_resto_se_piden_en_paralelo(carpeta, estacion_larga, tmp_path):
    actual = secu(estacion_larga)[0]
    datos, fin, inicios = pieza_sintetica(actual.duracion)
    resto_pedido, solapados = threading.Event(), []

    class Paralelo(Servidor):
        def __call__(self, pedido, timeout=None):
            if pedido.get_header("Range") == "bytes=0-16383":
                solapados.append(resto_pedido.wait(5))     # el GET del encabezado no contesta hasta que se pidió el resto
            else:
                resto_pedido.set()
            return super().__call__(pedido, timeout)
    servidor, lector = Paralelo(datos), Lector()
    b, _, _, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector)
    b.trabajar()
    esperar_corte(b)
    assert solapados == [True]
    assert lector.listo.wait(5) and bytes(lector.datos) == datos[:fin] + datos[inicios[30]:]
    sin_restos(carpeta, tmp_path)


def test_si_el_encabezado_falla_cae_a_la_bajada_entera_sin_restos(carpeta, estacion_larga, tmp_path):
    actual = secu(estacion_larga)[0]
    datos, _, _ = pieza_sintetica(actual.duracion)

    class SinEncabezado(Servidor):
        def __call__(self, pedido, timeout=None):
            if isinstance(pedido, urllib.request.Request) and pedido.get_header("Range") == "bytes=0-16383":
                self.pedidos.append("bytes=0-16383")
                raise urllib.error.URLError("se cortó")
            return super().__call__(pedido, timeout)
    servidor, lector = SinEncabezado(datos), Lector()
    b, _, avisos, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector)
    b.trabajar()
    assert servidor.pedidos[-1] is None and actual.ruta.read_bytes() == datos and avisos["lista"] == 1
    assert lector.avisos == [] and not list((tmp_path / "runtime").iterdir())


def test_con_la_estimacion_un_poco_pasada_el_corte_espera_a_la_agenda(carpeta, estacion_larga, tmp_path, monkeypatch):
    from cassette_fm import bajada_piezas
    monkeypatch.setattr(bajada_piezas, "_MARGEN_MAX", 0.0)
    monkeypatch.setattr(bajada_piezas, "_ADELANTO", 0.5)      # el resto empieza a mitad del segundo 30 de la agenda...
    actual = secu(estacion_larga)[0]
    datos, fin, inicios = pieza_sintetica(actual.duracion)
    servidor, lector = Servidor(datos), Lector()
    avisado = []
    al_corte = lector.al_corte
    lector.al_corte = lambda *a: (avisado.append(time.monotonic()), al_corte(*a))
    b, _, avisos, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector)
    t0 = time.monotonic()
    b.trabajar()
    esperar_corte(b)
    # ...así que la primera página entera es la 31 (termina en el 32) y se toca desde la siguiente: 2 s después de la agenda
    assert lector.avisos == [(actual, pytest.approx(32.0))] and avisado[0] - t0 >= 1.9
    assert lector.listo.wait(5) and bytes(lector.datos) == datos[:fin] + datos[inicios[32]:]
    assert avisos["lista"] == 0
    sin_restos(carpeta, tmp_path)


def test_un_corte_que_espera_la_agenda_se_corta_si_se_deja_la_emisora(carpeta, estacion_larga, tmp_path, monkeypatch):
    from cassette_fm import bajada_piezas
    monkeypatch.setattr(bajada_piezas, "_MARGEN_MAX", 0.0)
    monkeypatch.setattr(bajada_piezas, "_ADELANTO", 8.5)       # el corte tendría que esperar 10 s
    actual = secu(estacion_larga)[0]
    datos, _, _ = pieza_sintetica(actual.duracion)
    puerta = threading.Event()
    servidor, lector = Servidor(datos, antes=lambda n: puerta.wait(5) if n > 5000 else None), Lector()
    b, _, _, _ = en_frio(carpeta, estacion_larga, tmp_path, servidor, lector)
    hilo = threading.Thread(target=b.trabajar, daemon=True)
    hilo.start()
    t0 = time.monotonic()
    while b._corte is None and time.monotonic() - t0 < 5:
        time.sleep(0.01)
    assert b._corte is not None and b._corte.espera == pytest.approx(10.0)
    b.dejar()
    puerta.set()
    hilo.join(5)
    t1 = time.monotonic()
    esperar_corte(b, 3)
    assert time.monotonic() - t1 < 2 and lector.avisos == []
    sin_restos(carpeta, tmp_path)
