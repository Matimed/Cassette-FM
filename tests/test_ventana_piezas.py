import json
import threading
from itertools import islice
from pathlib import Path

import pytest

from cassette_fm import agenda, piezas
from cassette_fm.agenda import EPOCA, secuencia, transiciones
from cassette_fm.biblioteca import Estacion, Pista
from cassette_fm.subida_piezas import ErrorPieza
from cassette_fm.ventana_piezas import VentanaPiezas

SECRETO = b"s" * 32
MUSICA = "/home/ana/Música"
AHORA = EPOCA + 123_456.5


def carpeta_de(nombre: str, n: int, duracion: float = 100.0, **kw) -> Estacion:
    return Estacion(nombre, tuple(Pista(ruta=Path(f"{MUSICA}/{nombre}/t{i:02d}.mp3"), duracion=duracion + i,
                                        titulo=f"t{i}") for i in range(n)), **kw)


class RadioFalsa:
    def __init__(self, estaciones, publicadas=None):
        self._estaciones = estaciones
        self._publicadas = publicadas
        self.interesados = []

    def estaciones(self):
        return list(self._estaciones)

    def publicada(self, nombre):
        return nombre in self._publicadas if self._publicadas is not None else True

    def escuchar_cambios(self, funcion):
        self.interesados.append(funcion)


class Sitio:
    """`consultar` falso: guarda todo lo que pasó, contesta como el sitio y puede simular lo que ya tiene."""

    def __init__(self):
        self.mensajes = []
        self.en_sitio = set()
        self.reserva = {"estado": "subila", "url": "https://almacen/firmado?X-Amz-Signature=zzz",
                        "encabezados": {"Content-Length": "0", "Content-Type": "audio/ogg"}}
        self.verificada = True
        self.fallar_con = None
        self.sin_respuesta_a = set()         # ids de piezas cuya reserva el sitio ignora (el puente da SinSitio al rato)
        self.hilos = set()

    def __call__(self, mensaje, respuesta, timeout=10.0):
        self.hilos.add(threading.current_thread().name)
        if self.fallar_con is not None:
            raise self.fallar_con
        self.mensajes.append(json.loads(json.dumps(mensaje)))
        if mensaje["tipo"] == "consultar_piezas":
            return {"tipo": "piezas_estado", "estados": {i: "lista" if i in self.en_sitio else "falta"
                                                         for i in mensaje["ids"]}}
        if mensaje["tipo"] == "reservar_pieza":
            if mensaje["pieza"] in self.sin_respuesta_a:
                from cassette_fm.ajenas import SinSitio
                raise SinSitio()
            return {"tipo": "reserva", **self.reserva}
        return {"tipo": "pieza_verificada", "ok": self.verificada}

    def de_tipo(self, tipo):
        return [m for m in self.mensajes if m["tipo"] == tipo]

    def reservadas(self):
        return [m["pieza"] for m in self.de_tipo("reservar_pieza")]


class Mundo:
    def __init__(self, tmp_path, estaciones, **kw):
        self.reloj = [AHORA]
        self.radio = RadioFalsa(estaciones, kw.pop("publicadas", None))
        self.sitio = Sitio()
        self.carpeta = tmp_path / "piezas-subida"
        self.recodificadas, self.subidas, self.existian = [], [], []
        self.ganancias = []
        self.falla = set()               # rutas que no se pueden recodificar
        self.ventana = VentanaPiezas(self.radio, self.sitio, SECRETO, self.carpeta, kw.pop("ventana", 5), 4000,
                                     recodificar=self._recodificar, subir=self._subir, reloj=lambda: self.reloj[0])

    def _recodificar(self, origen, destino, **kw):
        if origen in self.falla:
            raise ErrorPieza("gst-launch-1.0 falló (código 1)")
        self.recodificadas.append(origen)
        self.ganancias.append(kw.get("ganancia_db", 0.0))
        destino.write_bytes(b"O" * 1234)
        return 1234

    def _subir(self, url, encabezados, archivo, kbps, **kw):
        self.existian.append(archivo.is_file())
        self.subidas.append((url, dict(encabezados), archivo.name, kbps))

    def ids_de(self, estacion, posiciones):
        orden = [p for p, _ in islice(secuencia(estacion, self.reloj[0]), 100)]
        return [piezas.id_de(SECRETO, orden[i].ruta) for i in posiciones]


def test_sube_el_tema_actual_primero_y_despues_en_orden_de_agenda(tmp_path):
    a, b = carpeta_de("Rock", 40), carpeta_de("Jazz", 40)
    m = Mundo(tmp_path, [a, b], ventana=3)
    m.ventana.al_oyentes(frozenset({"Rock", "Jazz"}))
    m.ventana.trabajar()
    esperado = [m.ids_de(a, [0])[0], m.ids_de(b, [0])[0], m.ids_de(a, [1])[0], m.ids_de(b, [1])[0],
                m.ids_de(a, [2])[0], m.ids_de(b, [2])[0]]
    assert m.sitio.reservadas() == esperado
    assert [Path(n).stem for _, _, n, _ in m.subidas] == esperado
    assert all(k == 4000 for *_, k in m.subidas)
    assert len(m.sitio.de_tipo("pieza_subida")) == 6
    assert m.existian == [True] * 6
    assert not list(m.carpeta.glob("*"))               # el archivo local se borra siempre
    # el sitio se consulta de a 100 ids y por los de toda la ventana
    consultas = m.sitio.de_tipo("consultar_piezas")
    assert len(consultas) == 1 and set(consultas[0]["ids"]) == set(esperado)


def test_la_consulta_va_de_a_100_ids(tmp_path):
    a, b = carpeta_de("Rock", 150), carpeta_de("Jazz", 150)
    m = Mundo(tmp_path, [a, b], ventana=70)
    m.sitio.en_sitio = {piezas.id_de(SECRETO, p.ruta) for e in (a, b) for p in e.pistas}   # ya está todo
    m.ventana.al_oyentes(frozenset({"Rock", "Jazz"}))
    m.ventana.trabajar()
    total = len(set(m.ids_de(a, range(70))) | set(m.ids_de(b, range(70))))
    assert total > 100
    assert [len(c["ids"]) for c in m.sitio.de_tipo("consultar_piezas")] == [100, total - 100]
    assert not m.sitio.de_tipo("reservar_pieza")


def test_no_sube_lo_que_el_sitio_ya_tiene(tmp_path):
    a = carpeta_de("Rock", 40)
    m = Mundo(tmp_path, [a], ventana=3)
    ids = m.ids_de(a, [0, 1, 2])
    m.sitio.en_sitio = {ids[0], ids[2]}
    m.ventana.al_oyentes(frozenset({"Rock"}))
    m.ventana.trabajar()
    assert m.sitio.reservadas() == [ids[1]]
    m.ventana.trabajar()                               # lo ya subido en esta sesión no se vuelve a consultar
    assert len(m.sitio.de_tipo("consultar_piezas")) == 1


def test_no_sube_temas_largos(tmp_path):
    estacion = Estacion("Rock", (Pista(ruta=Path(f"{MUSICA}/largo.mp3"), duracion=5000.0, titulo="largo"),
                                 Pista(ruta=Path(f"{MUSICA}/corto.mp3"), duracion=200.0, titulo="corto")))
    m = Mundo(tmp_path, [estacion], ventana=5)
    m.ventana.al_oyentes(frozenset({"Rock"}))
    m.ventana.trabajar()
    assert m.sitio.reservadas() == [piezas.id_de(SECRETO, Path(f"{MUSICA}/corto.mp3"))]
    assert all("largo" not in str(p) for p in m.recodificadas)


def test_sin_repetir_el_mismo_tema_dentro_de_la_ventana(tmp_path):
    estacion = carpeta_de("Rock", 3)
    m = Mundo(tmp_path, [estacion], ventana=10)        # el ciclo tiene 3 temas: la ventana de 10 los repite
    m.ventana.al_oyentes(frozenset({"Rock"}))
    m.ventana.trabajar()
    assert len(m.sitio.reservadas()) == 3 == len(set(m.sitio.reservadas()))


def test_al_irse_los_oyentes_deja_de_subir(tmp_path):
    a = carpeta_de("Rock", 40)
    m = Mundo(tmp_path, [a], ventana=6)
    ventana = m.ventana
    llamadas = []
    original = m._recodificar

    def al_tercero(origen, destino, **kw):
        llamadas.append(origen)
        if len(llamadas) == 3:
            ventana.al_oyentes(frozenset())            # se van a mitad de la ventana
        return original(origen, destino, **kw)

    ventana._recodificar = al_tercero
    ventana.al_oyentes(frozenset({"Rock"}))
    ventana.trabajar()
    assert len(m.sitio.de_tipo("reservar_pieza")) <= 3
    antes = len(m.sitio.mensajes)
    assert ventana.trabajar() is None                  # sin oyentes: nada que hacer ni a qué hora despertar
    assert len(m.sitio.mensajes) == antes


def test_un_tema_que_no_se_puede_recodificar_no_traba_la_ventana(tmp_path, caplog):
    a = carpeta_de("Rock", 40)
    m = Mundo(tmp_path, [a], ventana=3)
    ids = m.ids_de(a, [0, 1, 2])
    orden = [p for p, _ in islice(secuencia(a, AHORA), 3)]
    m.falla = {orden[0].ruta}
    m.ventana.al_oyentes(frozenset({"Rock"}))
    with caplog.at_level("WARNING"):
        m.ventana.trabajar()
    assert m.sitio.reservadas() == ids[1:]
    avisos = [r.getMessage() for r in caplog.records]
    assert any("Rock" in t for t in avisos)
    assert all(MUSICA not in t and "t0" not in t and ".mp3" not in t for t in avisos)     # nombra la emisora, no el archivo
    m.ventana.trabajar()                               # el roto no se reintenta en cada vuelta
    assert len(m.recodificadas) == 2


def test_un_fallo_al_subir_sigue_con_el_proximo_y_no_deja_restos(tmp_path, caplog):
    a = carpeta_de("Rock", 40)
    m = Mundo(tmp_path, [a], ventana=3)
    subir_ok = m._subir
    intentos = []

    def subir(url, encabezados, archivo, kbps, **kw):
        intentos.append(archivo.name)
        if len(intentos) == 1:
            raise ErrorPieza("el almacenamiento contestó 403 a la subida")
        subir_ok(url, encabezados, archivo, kbps)

    m.ventana._subir = subir
    m.ventana.al_oyentes(frozenset({"Rock"}))
    with caplog.at_level("WARNING"):
        m.ventana.trabajar()
    assert len(intentos) == 3 and len(m.subidas) == 2 and len(m.sitio.de_tipo("pieza_subida")) == 2
    assert not list(m.carpeta.glob("*"))
    assert any("Rock" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("estado", ["sin_lugar", "cortado"])
def test_sin_lugar_espera_al_proximo_corte(tmp_path, estado):
    a = carpeta_de("Rock", 40)
    m = Mundo(tmp_path, [a], ventana=4)
    m.sitio.reserva = {"estado": estado}
    m.ventana.al_oyentes(frozenset({"Rock"}))
    espera = m.ventana.trabajar()
    assert len(m.sitio.reservadas()) == 1 and not m.subidas       # no insiste con el resto de la ventana
    corte = next(transiciones(a, AHORA))[1]
    assert espera == pytest.approx(corte - AHORA, abs=1.0)
    m.reloj[0] += espera / 2
    m.ventana.trabajar()
    assert len(m.sitio.reservadas()) == 1                         # antes del corte no vuelve a probar
    m.reloj[0] = corte + 0.1
    m.sitio.reserva = {"estado": "subila", "url": "https://almacen/x", "encabezados": {"Content-Length": "1234"}}
    m.ventana.trabajar()
    assert [Path(n).stem for _, _, n, _ in m.subidas] == m.ids_de(a, range(4)) and not list(m.carpeta.glob("*"))


def test_el_sitio_sin_piezas_o_caido_no_rompe_nada(tmp_path):
    from cassette_fm.ajenas import SinSitio
    a = carpeta_de("Rock", 40)
    m = Mundo(tmp_path, [a], ventana=3)
    m.ventana.al_oyentes(frozenset({"Rock"}))
    m.sitio.fallar_con = SinSitio()
    espera = m.ventana.trabajar()
    assert espera is not None and 1 <= espera <= 60                # reintenta pronto
    m.sitio.fallar_con = None
    m.ventana.trabajar()
    assert len(m.subidas) == 3


def test_nunca_manda_rutas(tmp_path):
    a = carpeta_de("Rock", 40)
    m = Mundo(tmp_path, [a], ventana=5)
    m.ventana.al_oyentes(frozenset({"Rock"}))
    m.ventana.trabajar()
    todo = json.dumps(m.sitio.mensajes)
    assert m.sitio.mensajes and "reservar_pieza" in todo
    assert MUSICA not in todo and "Música" not in todo and ".mp3" not in todo and str(tmp_path) not in todo
    for mensaje in m.sitio.mensajes:                               # solo ids de 32 hex, tamaños y el nombre de la emisora
        assert set(mensaje) <= {"tipo", "ids", "pieza", "tamano"}
        assert all(len(i) == 32 for i in mensaje.get("ids", [])) and len(mensaje.get("pieza", "x" * 32)) == 32
    assert {m["tamano"] for m in m.sitio.de_tipo("reservar_pieza")} == {1234}


def test_avanza_la_ventana_al_pasar_un_corte(tmp_path):
    a = carpeta_de("Rock", 40)
    m = Mundo(tmp_path, [a], ventana=3)
    m.ventana.al_oyentes(frozenset({"Rock"}))
    cuatro = m.ids_de(a, [0, 1, 2, 3])
    espera = m.ventana.trabajar()
    assert m.sitio.reservadas() == cuatro[:3]
    assert espera == pytest.approx(next(transiciones(a, AHORA))[1] - AHORA, abs=1.0)
    m.reloj[0] += espera + 0.1                                     # pasó el corte: el tema actual es el que era el 1
    m.ventana.trabajar()
    assert m.sitio.reservadas() == cuatro                          # solo se suma el que entró en la ventana


def test_emisora_de_spotify_o_no_publicada_no_se_sube(tmp_path):
    spotify = Estacion("Spotify", (Pista(ruta=None, duracion=200.0, titulo="x", fuente="spotify",
                                         uri="spotify:track:" + "a" * 22),), fuente="spotify")
    oculta = carpeta_de("Oculta", 4, publicar=False)
    sin_publicar = carpeta_de("Nueva", 4)                           # todavía no está en la cadena del sitio
    m = Mundo(tmp_path, [spotify, oculta, sin_publicar, carpeta_de("Rock", 4)], publicadas={"Rock", "Oculta"},
              ventana=10)
    m.ventana.al_oyentes(frozenset({"Spotify", "Oculta", "Nueva", "Rock"}))
    m.ventana.trabajar()
    assert set(m.sitio.reservadas()) == {piezas.id_de(SECRETO, p.ruta) for p in carpeta_de("Rock", 4).pistas}


def test_oyentes_que_no_son_emisoras_propias_se_ignoran(tmp_path):
    m = Mundo(tmp_path, [carpeta_de("Rock", 4)])
    m.ventana.al_oyentes(frozenset({"Otra"}))
    assert m.ventana.trabajar() is None and not m.sitio.mensajes


def test_al_oyentes_no_hace_trabajo_y_consultar_corre_en_el_hilo_de_la_ventana(tmp_path):
    a = carpeta_de("Rock", 4)
    m = Mundo(tmp_path, [a], ventana=2)
    m.ventana.iniciar()
    try:
        m.ventana.al_oyentes(frozenset({"Rock"}))
        assert not m.sitio.mensajes or threading.current_thread().name not in m.sitio.hilos
        fin = 0
        while len(m.subidas) < 2 and fin < 500:
            threading.Event().wait(0.01)
            fin += 1
        assert len(m.subidas) == 2
        assert m.sitio.hilos == {"piezas-ventana"}
    finally:
        m.ventana.cerrar()


def test_cerrar_corta_la_espera_enseguida(tmp_path):
    import time
    m = Mundo(tmp_path, [carpeta_de("Rock", 4)])
    m.ventana.iniciar()
    m.ventana.al_oyentes(frozenset({"Rock"}))
    t = time.monotonic()
    m.ventana.cerrar()
    assert time.monotonic() - t < 2
    assert not any(h.name == "piezas-ventana" and h.is_alive() for h in threading.enumerate())


def test_cerrar_corta_una_subida_lenta(tmp_path):
    import time
    a = carpeta_de("Rock", 4)
    m = Mundo(tmp_path, [a], ventana=3)
    dentro = threading.Event()

    def subir_lenta(url, encabezados, archivo, kbps, dormir=None, **kw):
        dentro.set()
        dormir(60)                                    # el tope de velocidad dormiría un minuto
        raise ErrorPieza("no tendría que llegar acá si cerraron")

    m.ventana._subir = subir_lenta
    m.ventana.iniciar()
    m.ventana.al_oyentes(frozenset({"Rock"}))
    assert dentro.wait(5)
    t = time.monotonic()
    m.ventana.cerrar()
    assert time.monotonic() - t < 2
    assert not list(m.carpeta.glob("*"))


def test_iniciar_vacia_la_carpeta_y_se_conecta_a_los_cambios_de_la_radio(tmp_path):
    m = Mundo(tmp_path, [carpeta_de("Rock", 4)])
    m.carpeta.mkdir()
    (m.carpeta / "viejo.opus").write_bytes(b"x")
    (m.carpeta / "viejo.opus.tmp").write_bytes(b"x")
    m.ventana.iniciar()
    try:
        assert not list(m.carpeta.glob("*")) and len(m.radio.interesados) == 1
    finally:
        m.ventana.cerrar()


# --- revisión grupo D ---

def test_con_oyentes_en_una_emisora_que_todavia_no_se_publico_vuelve_a_mirar_en_un_rato(tmp_path):
    a = carpeta_de("Rock", 4)
    m = Mundo(tmp_path, [a, carpeta_de("Oculta", 4, publicar=False)], publicadas=set(), ventana=2)
    m.ventana.al_oyentes(frozenset({"Rock"}))
    espera = m.ventana.trabajar()                       # el aviso del sitio llegó antes que la cadena
    assert espera is not None and 1 <= espera <= 60 and not m.sitio.mensajes
    m.radio._publicadas.add("Rock")                     # la cadena se publicó: nadie despierta a la radio
    m.reloj[0] += espera
    m.ventana.trabajar()
    assert len(m.subidas) == 2
    # lo que no es una emisora publicable de carpeta no hace girar al hilo
    m.ventana.al_oyentes(frozenset({"Oculta", "Otra"}))
    assert m.ventana.trabajar() is None


def test_si_el_sitio_no_contesta_la_reserva_de_un_tema_no_se_lo_recodifica_en_cada_vuelta(tmp_path):
    a = carpeta_de("Rock", 40, duracion=1000.0)         # sin cortes en los segundos que se esperan
    m = Mundo(tmp_path, [a], ventana=3)
    primero, segundo, tercero = m.ids_de(a, [0, 1, 2])
    m.sitio.sin_respuesta_a = {primero}
    m.ventana.al_oyentes(frozenset({"Rock"}))
    espera = m.ventana.trabajar()
    assert 1 <= espera <= 60 and m.sitio.reservadas() == [primero]
    m.reloj[0] += espera                                # vuelve a los 15 s: el primero sigue quieto, no traba a los otros
    m.ventana.trabajar()
    assert m.sitio.reservadas() == [primero, segundo, tercero] and len(m.recodificadas) == 3
    assert not list(m.carpeta.glob("*"))


def test_recodificar_se_corta_si_cierran_y_no_se_avisa_de_un_tema_roto(tmp_path, caplog):
    a = carpeta_de("Rock", 4)
    m = Mundo(tmp_path, [a], ventana=2)
    vistos = []

    def recodificar(origen, destino, parar=None, **kw):
        vistos.append(parar)
        m.ventana._parar.set()                          # cierran a mitad de la recodificación
        raise ErrorPieza("la ventana se está cerrando")

    m.ventana._recodificar = recodificar
    m.ventana.al_oyentes(frozenset({"Rock"}))
    with caplog.at_level("DEBUG", logger="cassette_fm"):
        m.ventana.trabajar()
    assert vistos == [m.ventana._parar] and not caplog.records and not m.ventana._quietos


def test_iniciar_tambien_borra_los_enlaces_de_entrada_que_quedaron(tmp_path):
    m = Mundo(tmp_path, [carpeta_de("Rock", 4)])
    m.carpeta.mkdir()
    (m.carpeta / "viejo.opus.src").symlink_to(tmp_path / "no-existe.mp3")
    (m.carpeta / "otra-cosa.txt").write_bytes(b"x")
    m.ventana.iniciar()
    try:
        assert [p.name for p in m.carpeta.iterdir()] == ["otra-cosa.txt"]
    finally:
        m.ventana.cerrar()


# --- reintento del tema que suena ---

def _con_subida_que_falla(m, ids_que_fallan):
    """Cambia la subida del mundo: para esos ids lanza un `ErrorPieza`; devuelve la lista de ids que se intentaron."""
    subir_ok = m._subir
    intentos = []

    def subir(url, encabezados, archivo, kbps, **kw):
        intentos.append(archivo.stem)
        if archivo.stem in ids_que_fallan:
            raise ErrorPieza("el almacenamiento contestó 403 a la subida")
        subir_ok(url, encabezados, archivo, kbps)

    m.ventana._subir = subir
    return intentos


def test_si_falla_la_subida_del_tema_que_suena_la_ventana_reintenta_a_los_60_s(tmp_path):
    a = carpeta_de("Rock", 40, duracion=1000.0)
    m = Mundo(tmp_path, [a], ventana=3)
    primero, segundo, tercero = m.ids_de(a, [0, 1, 2])
    fallan = {primero}
    intentos = _con_subida_que_falla(m, fallan)
    m.ventana.al_oyentes(frozenset({"Rock"}))
    espera = m.ventana.trabajar()
    assert intentos == [primero, segundo, tercero] and len(m.subidas) == 2
    assert espera == pytest.approx(60.0, abs=1.0)                  # no duerme hasta el corte (911 s)
    fallan.clear()                                                 # el sitio se arregló
    m.reloj[0] += espera
    espera = m.ventana.trabajar()
    assert intentos == [primero, segundo, tercero, primero]        # reintenta solo el tema que suena (los demás ya están)
    assert [Path(n).stem for _, _, n, _ in m.subidas] == [segundo, tercero, primero]
    assert espera == pytest.approx(next(transiciones(a, m.reloj[0]))[1] - m.reloj[0], abs=1.0)    # ahora sí, al corte
    assert not list(m.carpeta.glob("*"))


def test_el_reintento_del_tema_que_suena_es_de_a_lo_sumo_3_por_corte(tmp_path):
    a = carpeta_de("Rock", 40, duracion=1000.0)
    m = Mundo(tmp_path, [a], ventana=1)
    primero = m.ids_de(a, [0])[0]
    intentos = _con_subida_que_falla(m, {primero})
    m.ventana.al_oyentes(frozenset({"Rock"}))
    espera = m.ventana.trabajar()
    for _ in range(3):                                             # los 3 reintentos
        assert espera == pytest.approx(60.0, abs=1.0)
        m.reloj[0] += espera
        espera = m.ventana.trabajar()
    assert intentos == [primero] * 4
    corte = next(transiciones(a, AHORA))[1]
    assert espera == pytest.approx(corte - m.reloj[0], abs=1.0)    # después duerme hasta el corte, sin un cuarto reintento


def test_un_tema_que_no_se_recodifica_no_despierta_a_la_ventana(tmp_path):
    a = carpeta_de("Rock", 40, duracion=1000.0)
    m = Mundo(tmp_path, [a], ventana=2)
    m.falla = {next(secuencia(a, AHORA))[0].ruta}
    m.ventana.al_oyentes(frozenset({"Rock"}))
    espera = m.ventana.trabajar()
    assert espera == pytest.approx(next(transiciones(a, AHORA))[1] - AHORA, abs=1.0)
    assert len(m.sitio.reservadas()) == 1                          # solo el segundo: el roto se deja en paz


def test_un_fallo_de_un_tema_que_todavia_no_suena_no_despierta_a_la_ventana(tmp_path):
    a = carpeta_de("Rock", 40, duracion=1000.0)
    m = Mundo(tmp_path, [a], ventana=3)
    primero, segundo, tercero = m.ids_de(a, [0, 1, 2])
    _con_subida_que_falla(m, {segundo})
    m.ventana.al_oyentes(frozenset({"Rock"}))
    espera = m.ventana.trabajar()
    assert espera == pytest.approx(next(transiciones(a, AHORA))[1] - AHORA, abs=1.0)


def test_si_el_sitio_no_pudo_verificar_la_pieza_que_suena_reintenta_a_los_60_s(tmp_path):
    a = carpeta_de("Rock", 40, duracion=1000.0)
    m = Mundo(tmp_path, [a], ventana=1)
    m.sitio.verificada = False
    m.ventana.al_oyentes(frozenset({"Rock"}))
    espera = m.ventana.trabajar()
    assert espera == pytest.approx(60.0, abs=1.0)
    m.sitio.verificada = True
    m.reloj[0] += espera
    espera = m.ventana.trabajar()
    assert len(m.sitio.de_tipo("pieza_subida")) == 2
    assert espera == pytest.approx(next(transiciones(a, m.reloj[0]))[1] - m.reloj[0], abs=1.0)


def test_cuando_el_tema_que_suena_ya_esta_en_el_sitio_no_hay_reintento(tmp_path):
    a = carpeta_de("Rock", 40, duracion=1000.0)
    m = Mundo(tmp_path, [a], ventana=1)
    m.sitio.reserva = {"estado": "ya_esta"}                        # otra reserva vigente: no es un fallo
    m.ventana.al_oyentes(frozenset({"Rock"}))
    espera = m.ventana.trabajar()
    assert espera == pytest.approx(next(transiciones(a, AHORA))[1] - AHORA, abs=1.0)


def test_al_cortarse_el_control_olvida_lo_que_creia_subido(tmp_path):
    """Un sitio que se reinicia sin haber guardado su índice (o un control que se corta) ya no tiene lo que esta PC le
    subió: al volver los oyentes se le pregunta de nuevo, en vez de dar todo por subido 15 minutos y dejar al oyente con
    la estática esperando una pieza que nadie sube."""
    a = carpeta_de("Rock", 10)
    m = Mundo(tmp_path, [a], ventana=2)
    m.ventana.al_oyentes(frozenset({"Rock"}))
    m.ventana.trabajar()
    assert len(m.sitio.reservadas()) == 2
    m.ventana.al_oyentes(frozenset())                  # `_sin_control` del puente: se dan por idos
    m.ventana.al_oyentes(frozenset({"Rock"}))          # reconecta y el sitio (vacío) vuelve a avisar
    m.sitio.mensajes.clear()
    m.ventana.trabajar()
    assert m.sitio.reservadas() == m.ids_de(a, [0, 1])


def test_una_pieza_que_el_sitio_tiene_reservada_se_vuelve_a_subir(tmp_path):
    """Sola, esta PC sube de a una: si el sitio dice que una pieza está `reservada`, es que su subida anterior falló (o la
    cortó un reinicio). Se la vuelve a reservar (el sitio da otro link) en vez de esperar los 15 minutos de la reserva."""
    a = carpeta_de("Rock", 10)
    m = Mundo(tmp_path, [a], ventana=2)
    actual = m.ids_de(a, [0])[0]
    responder = m.sitio.__call__

    def con_reservada(mensaje, respuesta, timeout=10.0):
        r = responder(mensaje, respuesta, timeout)
        if mensaje["tipo"] == "consultar_piezas":
            r["estados"] = {i: "reservada" if i == actual else e for i, e in r["estados"].items()}
        return r

    m.ventana._consultar = con_reservada
    m.ventana.al_oyentes(frozenset({"Rock"}))
    m.ventana.trabajar()
    assert m.sitio.reservadas() == m.ids_de(a, [0, 1])


def test_cada_pieza_lleva_la_ganancia_de_su_tema(tmp_path):
    """Quien escucha una cadena MP3 toca las piezas sin normalizar: la ganancia va en la recodificación."""
    a = carpeta_de("Rock", 40)
    m = Mundo(tmp_path, [a], ventana=2)
    ganancias = {p.ruta: -3.0 - i for i, p in enumerate(a.pistas)}
    pedidas = []
    m.ventana.ganancia_de = lambda ruta: (pedidas.append(ruta), ganancias[ruta])[1]
    m.ventana.al_oyentes(frozenset({"Rock"}))
    m.ventana.trabajar()
    assert m.recodificadas and pedidas == m.recodificadas
    assert m.ganancias == [ganancias[r] for r in m.recodificadas]


def test_si_pedir_la_ganancia_falla_la_pieza_sale_igual_sin_ganancia(tmp_path, caplog):
    a = carpeta_de("Rock", 40)
    m = Mundo(tmp_path, [a], ventana=1)

    def rota(ruta):
        raise RuntimeError("caché ilegible")
    m.ventana.ganancia_de = rota
    m.ventana.al_oyentes(frozenset({"Rock"}))
    m.ventana.trabajar()
    assert m.ganancias == [0.0] and len(m.subidas) == 1
