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
