import base64
import hashlib
import json
import logging
import queue
import socket
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from websockets.datastructures import Headers
from websockets.http11 import Response
from websockets.sync.server import serve

from cassette_fm.biblioteca import Estacion
from cassette_fm.config import ConfigDJ
from cassette_fm.ajenas import Ajenas, EmisoraAjenaInexistente, SinSitio, SinSpotify
from cassette_fm.puente_sitio import CALIDADES, PROTOCOLO, Espera, PuenteSitio, mensaje_estado
from cassette_fm.radio import SinEstaciones

CLAVE = "clave-secreta-de-prueba"
# el del sitio de prueba, sin DEBUG: ahí websockets escribe los encabezados que recibe (el token que manda la PC), y lo
# que se revisa es que la PC no lo escriba
_LOG_RELAY_FALSO = logging.getLogger("relay-falso")
_LOG_RELAY_FALSO.setLevel(logging.INFO)


def esperar(condicion, timeout=3.0):
    fin = time.monotonic() + timeout
    while time.monotonic() < fin:
        if condicion():
            return True
        time.sleep(0.02)
    return False


class RelayFalso:
    """El lado sitio del protocolo 3, en 127.0.0.1: contesta el `hola` con una `bienvenida`, guarda lo que llega por
    cada conexión y puede mandar, cortar y rechazar con 401."""

    def __init__(self, buffer_recepcion: int | None = None):
        self.rechazar = False
        self.saludar = True                 # contesta el hola con la bienvenida
        self.bienvenida = {"tipo": "bienvenida", "usuario": "ana", "publica": False, "hora": None, "cadena": None,
                           "agendas": {}}
        self.audio_mudo = False            # acepta el audio y no lo lee nunca (relay colgado)
        self._fin = threading.Event()
        self.intentos = 0
        self.conexiones: list[SimpleNamespace] = []
        escucha = socket.socket()
        if buffer_recepcion:                # chico: un relay que no lee traba de verdad el envío de la PC
            escucha.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, buffer_recepcion)
        escucha.bind(("127.0.0.1", 0))
        escucha.listen()
        self._servidor = serve(self._atender, sock=escucha, process_request=self._pedido, compression=None,
                               close_timeout=1, logger=_LOG_RELAY_FALSO)
        self.puerto = self._servidor.socket.getsockname()[1]
        self.url = f"ws://127.0.0.1:{self.puerto}"
        self.sitio = f"http://127.0.0.1:{self.puerto}"
        threading.Thread(target=self._servidor.serve_forever, daemon=True).start()

    def _pedido(self, conexion, pedido):
        self.intentos += 1
        if self.rechazar:
            return conexion.respond(401, "no autorizado\n")
        return None

    def _atender(self, ws):
        c = SimpleNamespace(ws=ws, ruta=ws.request.path, headers=ws.request.headers, mensajes=queue.Queue(),
                            binarios=queue.Queue(), abierta=True)
        self.conexiones.append(c)
        if self.audio_mudo and c.ruta.startswith("/casa/audio"):
            self._fin.wait()
            return
        try:
            for m in ws:
                (c.binarios if isinstance(m, bytes) else c.mensajes).put(m)
                if self.saludar and isinstance(m, str) and '"hola"' in m:
                    ws.send(json.dumps({**self.bienvenida, "hora": self.bienvenida["hora"] or time.time()}))
        except Exception:
            pass
        c.abierta = False

    def control(self, n=-1):
        assert esperar(lambda: any(c.ruta == "/casa/control" for c in self.conexiones))
        return [c for c in self.conexiones if c.ruta == "/casa/control"][n]

    def recibir(self, c, timeout=3.0):
        return json.loads(c.mensajes.get(timeout=timeout))

    def recibir_tipo(self, c, tipo, timeout=3.0):
        fin = time.monotonic() + timeout
        while time.monotonic() < fin:
            try:
                m = self.recibir(c, max(0.01, fin - time.monotonic()))
            except queue.Empty:
                break
            if m["tipo"] == tipo:
                return m
        raise AssertionError(f"no llegó un {tipo!r}")

    def mandar(self, c, mensaje):
        c.ws.send(mensaje if isinstance(mensaje, (str, bytes)) else json.dumps(mensaje))

    def cerrar(self):
        self._fin.set()
        self._servidor.shutdown()


class RadioFalsa:
    def __init__(self, estaciones=("A", "B", "Más Gasolina F.M.", "a/b?c")):
        self._estaciones = list(estaciones)
        self.encendida = True
        self.datos = {"encendida": True, "estacion": "A", "pista": "Tema 1", "volumen": 40, "monitor_local": False,
                      "estaciones": list(estaciones), "fuente": "spotify", "segundo": 3.0, "iconos": {}}
        self.ordenes = []
        self._interesados = []
        self.falla = None

    def estado(self):
        return dict(self.datos)

    def estaciones(self):
        return [Estacion(n, ()) for n in self._estaciones]

    def oyentes(self):
        return self.datos.get("oyentes", 0)

    def escuchar_cambios(self, funcion):
        self._interesados.append(funcion)

    def cambiar(self, **campos):
        self.datos.update(campos)
        for f in self._interesados:
            f()

    def sintonizar(self, nombre, oir_aca=True):
        if self.falla:
            raise self.falla
        self.ordenes.append(("sintonizar", nombre, oir_aca))
        self.cambiar(estacion=nombre)

    def siguiente(self, oir_aca=True):
        self.ordenes.append(("siguiente", oir_aca))

    def anterior(self, oir_aca=True):
        self.ordenes.append(("anterior", oir_aca))

    def saltar(self, oir_aca=True):
        if self.falla:
            raise self.falla
        self.ordenes.append(("saltar", oir_aca))

    def mutear_locutor(self, muteado):
        self.ordenes.append(("mutear_locutor", muteado))
        self.cambiar(locutor_muteado=muteado)
        return muteado


class EsperaCorta(Espera):
    def __init__(self):
        super().__init__(minimo=0.05, maximo=0.05, azar=lambda: 1.0)


@pytest.fixture
def relay():
    r = RelayFalso()
    yield r
    r.cerrar()


@pytest.fixture
def armar(relay, caplog):
    caplog.set_level(logging.DEBUG)          # todo, también lo de las bibliotecas
    creados = []

    def crear(radio=None, **kw):
        kw.setdefault("espera", EsperaCorta())
        p = PuenteSitio(radio or RadioFalsa(), kw.pop("difusores", None), kw.pop("sitio", relay.sitio),
                        kw.pop("token", lambda: CLAVE), kw.pop("publica", False), kw.pop("dj_de", lambda n: ConfigDJ()),
                        **kw)
        creados.append(p)
        p.iniciar()
        return p

    yield crear
    for p in creados:
        p.cerrar()
    formato = logging.Formatter()          # en el teardown, `caplog.text` tiene solo lo del teardown
    assert all(CLAVE not in formato.format(r) for fase in ("setup", "call", "teardown")
               for r in caplog.get_records(fase))


def test_al_conectar_manda_hola_y_estado(relay, armar):
    armar()
    c = relay.control()
    assert c.headers["Authorization"] == f"Bearer {CLAVE}"
    hola = relay.recibir(c)
    assert hola == {"tipo": "hola", "protocolo": PROTOCOLO, "calidades": list(CALIDADES)} and PROTOCOLO == 6
    assert CALIDADES == (32, 64, 96, 160)             # 32: ahorro de datos (mono a 22,05 kHz)
    estado = relay.recibir(c)
    assert estado["tipo"] == "estado" and estado["seq"] == 1 and estado["estacion"] == "A"


def test_estado_sin_volumen_ni_rutas(relay, armar, tmp_path):
    logo = tmp_path / "logo.png"
    logo.write_bytes(b"\x89PNG...")
    radio = RadioFalsa()
    radio.datos["iconos"] = {"A": str(logo), "B": str(tmp_path / "no-existe.png")}
    armar(radio)
    estado = relay.recibir_tipo(relay.control(), "estado")
    assert "volumen" not in estado and "monitor_local" not in estado and "oyentes_red" not in estado
    assert set(estado["iconos"]) == {"A"} and str(tmp_path) not in json.dumps(estado)


def test_mensaje_estado_tiene_los_campos_del_status_de_la_lan_con_oyentes():
    m = mensaje_estado(RadioFalsa().estado() | {"oyentes": 2, "oyentes_red": 1}, 7)
    assert set(m) == {"tipo", "seq", "encendida", "estacion", "pista", "estaciones", "fuente", "segundo", "oyentes",
                      "iconos", "sintonia", "desfase_reloj", "aviso", "fuera_del_aire", "spotify", "webrtc", "invitados", "locutor_muteado"}
    assert m["seq"] == 7 and m["oyentes"] == 2 and m["invitados"] == {}


def test_mensaje_estado_lleva_si_el_locutor_esta_muteado():
    assert mensaje_estado(RadioFalsa().estado() | {"locutor_muteado": True}, 1)["locutor_muteado"] is True
    assert mensaje_estado(RadioFalsa().estado() | {"locutor_muteado": False}, 1)["locutor_muteado"] is False
    assert mensaje_estado(RadioFalsa().estado(), 1)["locutor_muteado"] is False      # una radio sin el campo


def test_mensaje_estado_lleva_fuera_del_aire():
    assert mensaje_estado(RadioFalsa().estado() | {"fuera_del_aire": True}, 1)["fuera_del_aire"] is True
    assert mensaje_estado(RadioFalsa().estado(), 1)["fuera_del_aire"] is None      # una radio sin el campo


def test_mensaje_estado_lleva_el_aviso():
    aviso = {"id": 1, "emisora": "A", "texto": "no suena", "hace": 0}
    assert mensaje_estado(RadioFalsa().estado() | {"aviso": aviso}, 1)["aviso"] == aviso


def test_estado_lleva_los_oyentes(relay, armar):
    radio = RadioFalsa()
    radio.datos["oyentes"] = 3                       # el sitio elige el receptor por esto
    armar(radio)
    assert relay.recibir_tipo(relay.control(), "estado")["oyentes"] == 3


def test_cambio_de_oyentes_manda_el_estado_aunque_la_radio_no_avise(relay, armar):
    """Un oyente de la LAN que entra o sale no pasa por `escuchar_cambios`: lo ve la revisión periódica y el sitio se
    entera (elige por eso a qué receptor hablarle)."""
    radio = RadioFalsa()
    radio.datos["oyentes"] = 0
    armar(radio, intervalo_publicacion=0.1)
    c = relay.control()
    assert relay.recibir_tipo(c, "estado")["oyentes"] == 0
    with pytest.raises(AssertionError):
        relay.recibir_tipo(c, "estado", timeout=0.4)          # sin cambios no manda nada
    radio.datos["oyentes"] = 1                                # sin avisar
    assert relay.recibir_tipo(c, "estado", timeout=1.0)["oyentes"] == 1
    radio.datos["oyentes"] = 0
    assert relay.recibir_tipo(c, "estado", timeout=1.0)["oyentes"] == 0


def test_rafaga_de_cambios_manda_el_ultimo_sin_inundar(relay, armar):
    radio = RadioFalsa()
    armar(radio)
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    time.sleep(0.6)
    for i in range(2, 5):
        radio.cambiar(pista=f"Tema {i}")
        time.sleep(0.03)
    recibidos = []
    while True:
        try:
            recibidos.append(relay.recibir(c, 1.2))
        except queue.Empty:
            break
    assert 1 <= len(recibidos) <= 2 and recibidos[-1]["pista"] == "Tema 4"
    assert [m["seq"] for m in recibidos] == list(range(2, 2 + len(recibidos)))


def test_sintonizar_desde_el_sitio(relay, armar):
    radio = RadioFalsa()
    armar(radio)
    c = relay.control()
    relay.mandar(c, {"tipo": "sintonizar", "id": "o1", "estacion": "B"})
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": "o1", "ok": True}
    assert radio.ordenes == [("sintonizar", "B", False)]
    assert relay.recibir_tipo(c, "estado")["estacion"] == "B"


@pytest.mark.parametrize("nombre", ["Más Gasolina F.M.", "a/b?c"])
def test_nombre_con_acentos_y_barra(relay, armar, nombre):
    radio = RadioFalsa()
    armar(radio)
    c = relay.control()
    relay.mandar(c, {"tipo": "sintonizar", "id": 5, "estacion": nombre})
    assert relay.recibir_tipo(c, "resultado")["ok"] is True and radio.ordenes == [("sintonizar", nombre, False)]


def test_emisora_inexistente_devuelve_error(relay, armar):
    radio = RadioFalsa()
    armar(radio)
    c = relay.control()
    relay.mandar(c, {"tipo": "sintonizar", "id": "x", "estacion": "Z"})
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": "x", "ok": False,
                                                  "error": "esa emisora no existe"}
    assert radio.ordenes == []


def test_sin_estaciones_devuelve_error(relay, armar):
    radio = RadioFalsa()
    radio.falla = SinEstaciones("no hay")
    armar(radio)
    c = relay.control()
    relay.mandar(c, {"tipo": "sintonizar", "id": "x", "estacion": "A"})
    assert relay.recibir_tipo(c, "resultado")["error"] == "no hay estaciones"


def test_siguiente_y_anterior(relay, armar):
    radio = RadioFalsa()
    armar(radio)
    c = relay.control()
    relay.mandar(c, {"tipo": "siguiente", "id": 1})
    relay.mandar(c, {"tipo": "anterior", "id": 2})
    assert relay.recibir_tipo(c, "resultado")["id"] == 1 and relay.recibir_tipo(c, "resultado")["id"] == 2
    assert radio.ordenes == [("siguiente", False), ("anterior", False)]


def test_saltar_responde_como_siguiente(relay, armar):
    radio = RadioFalsa()
    armar(radio)
    c = relay.control()
    relay.mandar(c, {"tipo": "saltar", "id": 7})
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": 7, "ok": True}
    assert radio.ordenes == [("saltar", False)]


def test_locutor_muteado_manda_la_orden_a_la_radio_y_el_estado_lo_refleja(relay, armar):
    radio = RadioFalsa()
    armar(radio)
    c = relay.control()
    relay.mandar(c, {"tipo": "locutor", "id": 3, "muteado": True})
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": 3, "ok": True}
    assert radio.ordenes == [("mutear_locutor", True)]
    assert relay.recibir_tipo(c, "estado")["locutor_muteado"] is True
    relay.mandar(c, {"tipo": "locutor", "id": 4, "muteado": False})
    assert relay.recibir_tipo(c, "resultado")["id"] == 4
    assert radio.ordenes[-1] == ("mutear_locutor", False)


@pytest.mark.parametrize("muteado", [None, "si", 1, [True]])
def test_locutor_con_un_muteado_que_no_es_booleano_se_rechaza(relay, armar, muteado):
    radio = RadioFalsa()
    armar(radio)
    c = relay.control()
    relay.mandar(c, {"tipo": "locutor", "id": 5, "muteado": muteado})
    resultado = relay.recibir_tipo(c, "resultado")
    assert resultado["ok"] is False and resultado["error"] and radio.ordenes == []


def test_saltar_con_la_radio_apagada_responde_con_el_error(relay, armar):
    from cassette_fm.radio import RadioApagada
    radio = RadioFalsa()
    radio.falla = RadioApagada("no hay una estación sintonizada")
    armar(radio)
    c = relay.control()
    relay.mandar(c, {"tipo": "saltar", "id": 8})
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": 8, "ok": False,
                                                  "error": "no hay una estación sintonizada"}


def test_orden_de_la_radio_sin_premium_responde_con_el_texto(relay, armar):
    from cassette_fm.reproductores import SpotifyNoConfigurado
    radio = RadioFalsa()
    radio.falla = SpotifyNoConfigurado()
    armar(radio)
    c = relay.control()
    relay.mandar(c, {"tipo": "sintonizar", "id": "x", "estacion": "A"})
    assert relay.recibir_tipo(c, "resultado")["error"] == "Solo disponible con una cuenta de Spotify Premium"


def test_tipo_desconocido_y_json_roto_no_cortan(relay, armar, caplog):
    radio = RadioFalsa()
    armar(radio)
    c = relay.control()
    relay.mandar(c, {"tipo": "bailar"})
    relay.mandar(c, "{no es json")
    relay.mandar(c, b"\x00\x01")
    relay.mandar(c, {"tipo": "siguiente", "id": 9})
    assert relay.recibir_tipo(c, "resultado")["id"] == 9
    assert len([x for x in relay.conexiones if x.ruta == "/casa/control"]) == 1
    assert "bailar" in caplog.text


def test_reconecta_si_el_relay_corta(relay, armar):
    p = armar()
    primera = relay.control()
    relay.recibir_tipo(primera, "estado")
    primera.ws.close()
    assert esperar(lambda: len([x for x in relay.conexiones if x.ruta == "/casa/control"]) == 2)
    segunda = relay.control()
    assert relay.recibir(segunda)["tipo"] == "hola" and relay.recibir_tipo(segunda, "estado")["seq"] == 1
    assert esperar(lambda: p.info()["conectado"])


class RelayMudo:
    """Acepta el WebSocket y después no contesta nada (ni los pings): un TCP medio abierto."""

    def __init__(self):
        self.conexiones = 0
        self._s = socket.socket()
        self._s.bind(("127.0.0.1", 0))
        self._s.listen()
        self.sitio = f"http://127.0.0.1:{self._s.getsockname()[1]}"
        self._abiertos = []
        threading.Thread(target=self._aceptar, daemon=True).start()

    def _aceptar(self):
        while True:
            try:
                s, _ = self._s.accept()
            except OSError:
                return
            pedido = b""
            while b"\r\n\r\n" not in pedido:
                pedido += s.recv(4096)
            clave = [l.split(b":", 1)[1].strip() for l in pedido.split(b"\r\n") if l.lower().startswith(b"sec-websocket-key")][0]
            acepta = base64.b64encode(hashlib.sha1(clave + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
            s.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      b"Sec-WebSocket-Accept: " + acepta + b"\r\n\r\n")
            self._abiertos.append(s)
            self.conexiones += 1

    def cerrar(self):
        self._s.close()
        for s in self._abiertos:
            s.close()


def test_ping_sin_respuesta_reconecta(armar):
    mudo = RelayMudo()
    try:
        armar(sitio=mudo.sitio, ping_segundos=0.2)
        assert esperar(lambda: mudo.conexiones >= 2, 4)
    finally:
        mudo.cerrar()


def test_401_no_reintenta_en_bucle(relay, armar, caplog):
    relay.rechazar = True
    p = armar(espera_401=60)
    assert esperar(lambda: p.info()["error"] is not None)
    time.sleep(0.5)
    error = p.info()["error"]
    assert relay.intentos == 1 and not p.info()["conectado"]
    assert error == "el sitio no reconoce esta PC: registrala con `cassette registrar`"
    assert error in caplog.text


def test_reconectar_usa_el_token_vigente(relay, armar):
    claves = [CLAVE]
    p = armar(token=lambda: claves[-1])
    relay.recibir_tipo(relay.control(), "estado")
    claves.append("otra-clave")
    p.reconectar()
    assert esperar(lambda: len([x for x in relay.conexiones if x.ruta == "/casa/control"]) == 2)
    assert relay.control().headers["Authorization"] == "Bearer otra-clave"


def test_cerrar_termina_los_hilos(relay):
    antes = set(threading.enumerate())
    p = PuenteSitio(RadioFalsa(), None, relay.sitio, lambda: CLAVE, False, lambda n: ConfigDJ(), espera=EsperaCorta())
    p.iniciar()
    relay.recibir_tipo(relay.control(), "estado")
    p.cerrar()
    assert esperar(lambda: not [t for t in set(threading.enumerate()) - antes if t.name.startswith("sitio")])
    assert esperar(lambda: not relay.control().abierta)


def test_espera_crece_hasta_el_maximo_y_se_reinicia():
    e = Espera(minimo=1.0, maximo=30.0, azar=lambda: 1.0)
    assert [e.siguiente() for _ in range(7)] == [1, 2, 4, 8, 16, 30, 30]
    e.reiniciar()
    assert e.siguiente() == 1
    con_azar = Espera(minimo=1.0, maximo=30.0, azar=lambda: 0.0)
    assert 0.5 <= con_azar.siguiente() < 1.0


# --- audio bajo demanda ---

from cassette_fm.lan_stream import FUENTE_MONITOR, Difusor, Difusores  # noqa: E402
from test_lan_stream import ProcesoFalso  # noqa: E402


class Codificadores:
    """Los `gst-launch` falsos que lanzan los `Difusor`."""

    def __init__(self):
        self.procesos: list[ProcesoFalso] = []

    def lanzar(self, comando):
        p = ProcesoFalso(comando)
        self.procesos.append(p)
        return p

    def de(self, kbps):
        return [p for p in self.procesos if f"bitrate={kbps}" in p.comando]

    def registro(self, **kw):
        kw.setdefault("gracia_segundos", 0.1)
        return Difusores(lambda: FUENTE_MONITOR, crear=lambda f, **o: Difusor(
            f, lanzar=self.lanzar, arranque_segundos=0.0, **{**o, **kw}))


def _audios(relay, kbps=None):
    return [c for c in relay.conexiones if c.ruta.startswith("/casa/audio")
            and (kbps is None or c.ruta == f"/casa/audio?calidad={kbps}")]


@pytest.fixture
def gst():
    return Codificadores()


def _pedir(relay, calidades, n=-1):
    c = relay.control(n)
    relay.recibir_tipo(c, "estado")
    relay.mandar(c, {"tipo": "demanda", "calidades": calidades})
    return c


def test_demanda_abre_audio_en_esa_calidad(relay, armar, gst):
    p = armar(difusores=gst.registro())
    _pedir(relay, [96])
    assert esperar(lambda: _audios(relay, 96) and gst.de(96))
    audio = _audios(relay, 96)[0]
    assert audio.headers["Authorization"] == f"Bearer {CLAVE}"
    gst.de(96)[0].emitir(b"frame-1")
    assert audio.binarios.get(timeout=2) == b"frame-1"
    gst.de(96)[0].emitir(b"frame-2")
    assert audio.binarios.get(timeout=2) == b"frame-2"
    assert esperar(lambda: p.info()["subiendo"] == [96])


def test_demanda_vacia_cierra_y_el_codificador_se_apaga(relay, armar, gst):
    registro = gst.registro()
    p = armar(difusores=registro)
    c = _pedir(relay, [64])
    assert esperar(lambda: _audios(relay, 64) and gst.de(64))
    relay.mandar(c, {"tipo": "demanda", "calidades": []})
    assert esperar(lambda: not _audios(relay, 64)[0].abierta)
    assert esperar(lambda: p.info()["subiendo"] == [])

    def apagado():
        registro.revisar_fuente()          # lo que hace el servicio cada segundo
        return gst.de(64)[0].terminado

    assert esperar(apagado)


def test_dos_calidades_a_la_vez(relay, armar, gst):
    p = armar(difusores=gst.registro())
    _pedir(relay, [64, 160])
    assert esperar(lambda: _audios(relay, 64) and _audios(relay, 160))
    assert esperar(lambda: p.info()["subiendo"] == [64, 160])


def test_calidad_desconocida_se_ignora(relay, armar, gst, caplog):
    armar(difusores=gst.registro())
    c = _pedir(relay, [128, "x", 96])
    assert esperar(lambda: _audios(relay, 96))
    time.sleep(0.2)
    assert len(_audios(relay)) == 1 and "128" in caplog.text


def test_si_el_difusor_corta_la_conexion_se_reabre_en_vivo(relay, armar, gst):
    registro = gst.registro()
    armar(difusores=registro)
    _pedir(relay, [96])
    assert esperar(lambda: _audios(relay, 96))
    registro.de(96).cortar_oyentes()       # lo que hace con un oyente que se atrasó demasiado
    assert esperar(lambda: len(_audios(relay, 96)) == 2)
    assert not _audios(relay, 96)[0].abierta or esperar(lambda: not _audios(relay, 96)[0].abierta)


def test_control_caido_mantiene_el_audio_y_despues_de_la_gracia_lo_cierra(relay, armar, gst):
    armar(difusores=gst.registro(), gracia_control=0.5, espera_401=60)
    c = _pedir(relay, [96])
    assert esperar(lambda: _audios(relay, 96))
    relay.rechazar = True                  # el control no puede volver
    c.ws.close()
    time.sleep(0.25)
    assert _audios(relay, 96)[0].abierta
    assert esperar(lambda: not _audios(relay, 96)[0].abierta, 2)
    assert len(_audios(relay, 96)) == 1


def test_demanda_al_reconectar_corrige(relay, armar, gst):
    armar(difusores=gst.registro())
    c = _pedir(relay, [96])
    assert esperar(lambda: _audios(relay, 96))
    c.ws.close()
    assert esperar(lambda: len([x for x in relay.conexiones if x.ruta == "/casa/control"]) == 2)
    assert _audios(relay, 96)[0].abierta
    _pedir(relay, [])
    assert esperar(lambda: not _audios(relay, 96)[0].abierta)


def test_reconectar_corta_y_reabre_audio_con_el_token_vigente(relay, armar, gst):
    claves = [CLAVE]
    p = armar(difusores=gst.registro(), token=lambda: claves[-1])
    _pedir(relay, [96])
    assert esperar(lambda: _audios(relay, 96))
    claves.append("otra")
    p.reconectar()
    assert esperar(lambda: len(_audios(relay, 96)) == 2)
    assert _audios(relay, 96)[-1].headers["Authorization"] == "Bearer otra"


def test_sitio_160_y_lan_comparten_codificador(relay, armar, gst):
    registro = gst.registro()
    oyente_lan = registro.de(160).suscribir()
    armar(difusores=registro)
    _pedir(relay, [160])
    assert esperar(lambda: _audios(relay, 160))
    gst.de(160)[0].emitir(b"compartido")
    assert _audios(relay, 160)[0].binarios.get(timeout=2) == b"compartido"
    assert oyente_lan.get(timeout=2) == b"compartido"
    assert len(gst.de(160)) == 1
    registro.de(160).desuscribir(oyente_lan)


# --- logos ---

from cassette_fm.puente_sitio import url_icono  # noqa: E402


def test_url_icono():
    assert url_icono("https://radio.x.com", "Más Gasolina F.M.", "abc") == \
        "https://radio.x.com/casa/icono/M%C3%A1s%20Gasolina%20F.M.?v=abc"
    assert url_icono("http://127.0.0.1:9000", "a/b?c", "v1") == "http://127.0.0.1:9000/casa/icono/a%2Fb%3Fc?v=v1"


class Subidor:
    def __init__(self, falla=None):
        self.subidas = []
        self.falla = falla

    def __call__(self, url, token, datos, tipo):
        if self.falla:
            raise self.falla
        self.subidas.append((url, token, datos, tipo))


def _radio_con_logo(tmp_path):
    logo = tmp_path / "logo.png"
    logo.write_bytes(b"\x89PNG-datos")
    radio = RadioFalsa()
    radio.datos["iconos"] = {"Más Gasolina F.M.": str(logo)}
    return radio


def test_pedir_icono_sube_el_logo(relay, armar, tmp_path):
    subidor = Subidor()
    armar(_radio_con_logo(tmp_path), subir=subidor)
    c = relay.control()
    version = relay.recibir_tipo(c, "estado")["iconos"]["Más Gasolina F.M."]
    relay.mandar(c, {"tipo": "pedir_icono", "estacion": "Más Gasolina F.M."})
    assert esperar(lambda: subidor.subidas)
    assert subidor.subidas == [(url_icono(relay.sitio, "Más Gasolina F.M.", version), CLAVE, b"\x89PNG-datos",
                                "image/png")]


def test_pedir_icono_de_emisora_sin_logo_no_sube(relay, armar, tmp_path):
    subidor = Subidor()
    armar(_radio_con_logo(tmp_path), subir=subidor)
    c = relay.control()
    relay.mandar(c, {"tipo": "pedir_icono", "estacion": "A"})
    relay.mandar(c, {"tipo": "siguiente", "id": 1})
    assert relay.recibir_tipo(c, "resultado")["id"] == 1 and subidor.subidas == []


def test_logo_que_falla_al_subir_no_corta_el_control(relay, armar, tmp_path, caplog):
    armar(_radio_con_logo(tmp_path), subir=Subidor(falla=OSError("sin red")))
    c = relay.control()
    relay.mandar(c, {"tipo": "pedir_icono", "estacion": "Más Gasolina F.M."})
    relay.mandar(c, {"tipo": "siguiente", "id": 2})
    assert relay.recibir_tipo(c, "resultado")["id"] == 2
    assert esperar(lambda: "sin red" in caplog.text)
    assert len([x for x in relay.conexiones if x.ruta == "/casa/control"]) == 1


def test_subir_icono_hace_un_put_con_la_clave(tmp_path):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from cassette_fm.puente_sitio import subir_icono
    recibido = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_PUT(self):
            recibido.update(ruta=self.path, auth=self.headers["Authorization"], tipo=self.headers["Content-Type"],
                            datos=self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(204)
            self.end_headers()

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    subir_icono(f"http://127.0.0.1:{srv.server_port}/casa/icono/A?v=1", CLAVE, b"img", "image/png")
    srv.server_close()
    assert recibido == {"ruta": "/casa/icono/A?v=1", "auth": f"Bearer {CLAVE}", "tipo": "image/png", "datos": b"img"}


# --- revisión final: subida trabada, logos aparte, error visible, hilos que no mueren ---

def _inundar(proceso, parar):
    def correr():
        while not parar.is_set():
            try:
                proceso.emitir(b"\x00" * 4096)
            except OSError:
                return
            time.sleep(0.02)                   # ~200 KB/s: llena los buffers sin desbordar la cola del Difusor
    threading.Thread(target=correr, daemon=True).start()


@pytest.fixture
def relay_mudo():
    r = RelayFalso(buffer_recepcion=4096)
    r.audio_mudo = True
    yield r
    r.cerrar()


def _trabada(p):
    """True si el hilo de audio está metido en un envío al socket."""
    import sys
    import traceback
    for hilo in threading.enumerate():
        if hilo.name.startswith("sitio-audio") and hilo.ident in sys._current_frames():
            if any("sendall" in linea for linea in traceback.format_stack(sys._current_frames()[hilo.ident])):
                return True
    return False


def test_subida_trabada_no_traba_las_ordenes_ni_el_cierre(relay_mudo, gst, caplog):
    relay = relay_mudo
    p = PuenteSitio(RadioFalsa(), gst.registro(), relay.sitio, lambda: CLAVE, False, lambda n: ConfigDJ(),
                    espera=EsperaCorta(), timeout_envio_audio=30)
    p.iniciar()
    c = _pedir(relay, [96])
    assert esperar(lambda: _audios(relay, 96) and gst.de(96))
    parar = threading.Event()
    _inundar(gst.de(96)[0], parar)
    try:
        assert esperar(lambda: _trabada(p), 5)
        relay.mandar(c, {"tipo": "demanda", "calidades": []})
        relay.mandar(c, {"tipo": "siguiente", "id": "rapida"})
        assert relay.recibir_tipo(c, "resultado", timeout=2)["id"] == "rapida"
        inicio = time.monotonic()
        p.cerrar()
        assert time.monotonic() - inicio < 3
    finally:
        parar.set()
        p.cerrar()


def test_subida_trabada_se_detecta_y_se_reabre(relay_mudo, gst):
    relay = relay_mudo
    p = PuenteSitio(RadioFalsa(), gst.registro(), relay.sitio, lambda: CLAVE, False, lambda n: ConfigDJ(),
                    espera=EsperaCorta(), timeout_envio_audio=0.5)
    p.iniciar()
    _pedir(relay, [96])
    assert esperar(lambda: _audios(relay, 96) and gst.de(96))
    parar = threading.Event()
    _inundar(gst.de(96)[0], parar)
    try:
        assert esperar(lambda: _trabada(p), 5)
        assert esperar(lambda: len(_audios(relay, 96)) >= 2, 6)
    finally:
        parar.set()
        p.cerrar()


def test_los_logos_no_demoran_las_ordenes(relay, armar, tmp_path):
    lento = threading.Event()

    def subidor(*a):
        lento.wait(5)

    armar(_radio_con_logo(tmp_path), subir=subidor)
    c = relay.control()
    relay.mandar(c, {"tipo": "pedir_icono", "estacion": "Más Gasolina F.M."})
    relay.mandar(c, {"tipo": "siguiente", "id": "ya"})
    try:
        assert relay.recibir_tipo(c, "resultado", timeout=1)["id"] == "ya"
    finally:
        lento.set()


def test_info_trae_el_error_y_cuanto_hace_que_esta_conectado(relay, armar):
    relay.rechazar = True
    p = armar(espera_401=0.2)
    assert esperar(lambda: p.info()["error"] is not None)
    assert p.info()["conectado_hace"] is None and "no reconoce esta PC" in p.info()["error"]
    relay.rechazar = False
    assert esperar(lambda: p.info()["conectado"])
    assert p.info()["error"] is None and p.info()["conectado_hace"] >= 0


def test_un_error_inesperado_no_mata_el_control(relay, armar, caplog):
    radio = RadioFalsa()
    original, fallas = radio.estado, []

    def estado():
        if not fallas:
            fallas.append(1)
            raise RuntimeError("se rompió algo")
        return original()

    radio.estado = estado
    armar(radio)
    assert esperar(lambda: len([x for x in relay.conexiones if x.ruta == "/casa/control"]) >= 2)
    assert relay.recibir_tipo(relay.control(), "estado")["seq"] == 1
    assert "se rompió algo" in caplog.text


def test_un_error_inesperado_no_mata_el_audio(relay, armar, gst):
    registro = gst.registro()
    real, fallas = registro.de, []

    def de(kbps):
        if not fallas:
            fallas.append(1)
            raise RuntimeError("registro roto")
        return real(kbps)

    registro.de = de
    armar(difusores=registro)
    _pedir(relay, [96])
    assert esperar(lambda: gst.de(96), 6)


def test_latido_si_no_hay_nada_que_mandar(relay, armar):
    armar(latido_segundos=0.3)
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    assert relay.recibir_tipo(c, "latido", timeout=1.5) == {"tipo": "latido"}


def test_sin_latido_mientras_hay_otros_mensajes(relay, armar):
    radio = RadioFalsa()
    armar(radio, latido_segundos=0.5, intervalo_estado=0.05)
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    fin = time.monotonic() + 1.2
    tipos = []
    while time.monotonic() < fin:
        radio.cambiar(segundo=time.monotonic())
        time.sleep(0.1)
        while not c.mensajes.empty():
            tipos.append(json.loads(c.mensajes.get())["tipo"])
    assert "estado" in tipos and "latido" not in tipos


def test_subir_icono_no_sigue_redirecciones(tmp_path):
    """El PUT lleva el token de la PC: una redirección no se sigue (llevaría el `Authorization` a otro lado)."""
    import urllib.error
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from cassette_fm.puente_sitio import subir_icono
    destino = {"pedidos": 0}

    class Destino(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_PUT(self):
            destino["pedidos"] += 1
            self.send_response(204)
            self.end_headers()

    otro = HTTPServer(("127.0.0.1", 0), Destino)
    threading.Thread(target=otro.serve_forever, daemon=True).start()

    class Redirige(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_PUT(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(307)
            self.send_header("Location", f"http://127.0.0.1:{otro.server_port}/robar")
            self.send_header("Content-Length", "0")
            self.end_headers()

    srv = HTTPServer(("127.0.0.1", 0), Redirige)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    try:
        with pytest.raises(urllib.error.HTTPError):
            subir_icono(f"http://127.0.0.1:{srv.server_port}/casa/icono/A?v=1", CLAVE, b"img", "image/png")
        assert destino["pedidos"] == 0
    finally:
        srv.server_close()
        otro.shutdown()
        otro.server_close()


# --- protocolo 2: bienvenida y publicación ---

def test_bienvenida_trae_usuario_publica_y_desfase(relay, armar):
    relay.bienvenida.update(usuario="caro", publica=False, hora=time.time() + 100.0)
    p = armar(usuario="local")
    assert p.info()["usuario"] == "local" and p.info()["publica"] is False      # antes de conectar, lo de la cuenta
    relay.recibir_tipo(relay.control(), "estado")
    assert esperar(lambda: p.info()["usuario"] == "caro")
    assert p.info()["publica"] is False and 99.0 < p.desfase_reloj < 101.0


def test_estado_sale_despues_de_la_bienvenida(relay, armar):
    armar()
    c = relay.control()
    assert [relay.recibir(c)["tipo"], relay.recibir(c)["tipo"]] == ["hola", "estado"]


def test_sin_bienvenida_se_reconecta(relay, armar, caplog):
    relay.saludar = False
    armar(espera_bienvenida=0.3)
    assert esperar(lambda: len([x for x in relay.conexiones if x.ruta == "/casa/control"]) >= 2)
    primera = relay.control(0)
    assert relay.recibir(primera)["tipo"] == "hola" and primera.mensajes.empty()     # sin bienvenida, nada más
    assert "bienvenida" in caplog.text


def _tipos_pendientes(c):
    salida = []
    while not c.mensajes.empty():
        salida.append(json.loads(c.mensajes.get())["tipo"])
    return salida


def _pesada(nombre, cantidad=10_000):
    """Una emisora de Spotify con temas de textos largos: dos de estas pasan los 16 MB."""
    from cassette_fm.biblioteca import Pista
    return Estacion(nombre, tuple(Pista(ruta=None, duracion=200.0, titulo=f"{i}" + "t" * 290, fuente="spotify",
                                        artista="a" * 300, cancion="c" * 300, album="d" * 300, isrc="X" * 12,
                                        uri=f"spotify:track:{i:022d}") for i in range(cantidad)), fuente="spotify")


def test_cadena_de_mas_de_16_mb_no_se_manda_y_el_resto_sigue(relay, armar, caplog):
    caplog.set_level(logging.DEBUG, logger="cassette_fm")
    relay.bienvenida["publica"] = True
    radio = RadioFalsa()
    pesadas = [_pesada("Uno"), _pesada("Dos")]
    radio.estaciones = lambda: pesadas
    armar(radio, publica=True, intervalo_publicacion=0.1)
    c = relay.control()
    tipos = []
    while "estado" not in tipos:
        tipos.append(relay.recibir(c, 10)["tipo"])
    relay.mandar(c, {"tipo": "siguiente", "id": "sigue"})
    while "resultado" not in tipos:
        tipos.append(relay.recibir(c)["tipo"])
    time.sleep(0.5)                                     # varias revisiones de la publicación
    tipos += _tipos_pendientes(c)
    assert "cadena" not in tipos and "agenda" not in tipos    # sin la cadena en el sitio, sus agendas no valen
    assert caplog.text.count("y el sitio acepta hasta 16 MB") == 1
    assert "la cadena pesa 2" in caplog.text


def test_cadena_pesada_no_se_vuelve_a_serializar_en_cada_revision(relay, armar, monkeypatch):
    """Serializar una cadena de más de 16 MB cuesta: la versión que ya se vio pesada no se vuelve a armar en texto."""
    import cassette_fm.puente_sitio as puente_sitio
    real, cadenas = puente_sitio.json, []

    class JsonContado:
        loads = staticmethod(real.loads)

        @staticmethod
        def dumps(objeto, **kw):
            if isinstance(objeto, dict) and objeto.get("tipo") == "cadena":
                cadenas.append(objeto["version"])
            return real.dumps(objeto, **kw)
    monkeypatch.setattr(puente_sitio, "json", JsonContado)
    relay.bienvenida["publica"] = True
    radio = RadioFalsa()
    pesadas = [_pesada("Uno"), _pesada("Dos")]
    radio.estaciones = lambda: pesadas
    armar(radio, publica=True, intervalo_publicacion=0.05)
    relay.recibir_tipo(relay.control(), "estado", timeout=10)
    time.sleep(0.5)                                     # varias revisiones de la publicación
    assert len(cadenas) == 1


def test_pc_que_el_sitio_dice_que_publica_publica(relay, armar):
    """Manda lo que dice la bienvenida: el sitio puede haber pasado la publicación a esta PC."""
    from cassette_fm.biblioteca import Pista
    relay.bienvenida["publica"] = True
    radio = RadioFalsa()
    tema = Pista(ruta=None, duracion=100.0, titulo="T", fuente="spotify", uri="spotify:track:" + "a" * 22)
    radio.estaciones = lambda: [Estacion("Rock", (tema,), fuente="spotify")]
    p = armar(radio, publica=False)
    cadena = relay.recibir_tipo(relay.control(), "cadena")
    assert [e["nombre"] for e in cadena["emisoras"]] == ["Rock"] and p.info()["publica"] is True


def test_dos_cadenas_seguidas_salen_con_el_respiro_que_pide_el_sitio(relay, armar):
    """El sitio corta el control si le llegan dos cadenas a menos de 10 s: la segunda espera, y sus agendas con ella."""
    from cassette_fm.biblioteca import Pista
    relay.bienvenida["publica"] = True
    radio = RadioFalsa()
    tema = Pista(ruta=None, duracion=100.0, titulo="T", fuente="spotify", uri="spotify:track:" + "a" * 22)
    estaciones = [Estacion("Rock", (tema,), fuente="spotify")]
    radio.estaciones = lambda: list(estaciones)
    armar(radio, publica=True, intervalo_publicacion=0.05, entre_cadenas=0.8)
    c = relay.control()
    relay.recibir_tipo(c, "cadena")
    inicio = time.monotonic()
    estaciones.append(Estacion("Jazz", (tema,), fuente="spotify"))      # un rescan enseguida
    recibidos = []
    while not recibidos or recibidos[-1]["tipo"] != "cadena":
        recibidos.append(relay.recibir(c, 3))
    assert time.monotonic() - inicio >= 0.7
    assert [e["nombre"] for e in recibidos[-1]["emisoras"]] == ["Rock", "Jazz"]
    assert all(m.get("emisora") != "Jazz" for m in recibidos if m["tipo"] == "agenda")   # ninguna antes de su cadena
    assert relay.recibir_tipo(c, "agenda")["emisora"] == "Jazz"


# --- emisoras ajenas (protocolo 2: pedir_emisora, pushes del sitio, sintonía y desfase) ---

def _pedir_en_hilo(p, usuario="juan", nombre="Rock", **kw):
    resultado = {}

    def pedir():
        try:
            resultado["r"] = p.pedir_emisora(usuario, nombre, **kw)
        except Exception as e:
            resultado["e"] = e

    hilo = threading.Thread(target=pedir, daemon=True)
    hilo.start()
    return hilo, resultado


def test_pedir_emisora_ida_y_vuelta(relay, armar):
    p = armar()
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    hilo, resultado = _pedir_en_hilo(p)
    pedido = relay.recibir_tipo(c, "pedir_emisora")
    assert pedido["usuario"] == "juan" and pedido["emisora"] == "Rock" and isinstance(pedido["id"], str)
    relay.mandar(c, {"tipo": "emisora", "id": "otro-id", "ok": True})          # un id que nadie espera se ignora
    relay.mandar(c, {"tipo": "emisora", "id": pedido["id"], "ok": True, "usuario": "juan", "emisora": "Rock",
                     "catalogo": {"dj": {}, "temas": []}, "agenda": None})
    hilo.join(3)
    assert resultado["r"]["ok"] is True and resultado["r"]["emisora"] == "Rock"
    assert resultado["r"]["id"] == pedido["id"]


def test_pedir_emisora_con_ids_distintos_por_pedido(relay, armar):
    p = armar()
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    h1, r1 = _pedir_en_hilo(p, nombre="Uno")
    h2, r2 = _pedir_en_hilo(p, nombre="Dos")
    a, b = relay.recibir_tipo(c, "pedir_emisora"), relay.recibir_tipo(c, "pedir_emisora")
    assert a["id"] != b["id"]
    for m in (b, a):                                  # contestados al revés
        relay.mandar(c, {"tipo": "emisora", "id": m["id"], "ok": True, "emisora": m["emisora"]})
    h1.join(3), h2.join(3)
    assert (r1["r"]["emisora"], r2["r"]["emisora"]) == ("Uno", "Dos")


def test_pedir_emisora_sin_control(relay):
    p = PuenteSitio(RadioFalsa(), None, relay.sitio, lambda: CLAVE, False, lambda n: ConfigDJ())     # sin iniciar
    with pytest.raises(SinSitio, match="no hay conexión con el sitio central"):
        p.pedir_emisora("juan", "Rock")


def test_pedir_emisora_sin_respuesta_a_tiempo(relay, armar):
    p = armar()
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    inicio = time.monotonic()
    with pytest.raises(SinSitio):
        p.pedir_emisora("juan", "Rock", timeout=0.2)
    assert time.monotonic() - inicio < 2
    assert p._esperas == {}                           # no deja el pedido colgado


def test_pedir_emisora_se_corta_si_cae_el_control(relay, armar):
    p = armar()
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    hilo, resultado = _pedir_en_hilo(p, timeout=10)
    relay.recibir_tipo(c, "pedir_emisora")
    inicio = time.monotonic()
    c.ws.close()
    hilo.join(5)
    assert isinstance(resultado.get("e"), SinSitio) and time.monotonic() - inicio < 4


def test_mensaje_estado_sintonia():
    propia = RadioFalsa().estado()
    assert mensaje_estado(propia | {"usuario": None}, 1, propio="ana", desfase=0.25)["sintonia"] == \
        {"usuario": "ana", "emisora": "A"}
    assert mensaje_estado(propia | {"usuario": "juan"}, 1, propio="ana")["sintonia"] == {"usuario": "juan", "emisora": "A"}
    assert mensaje_estado(propia, 1)["sintonia"] is None                        # sin usuario propio ni ajeno
    assert mensaje_estado(propia | {"estacion": None}, 1, propio="ana")["sintonia"] is None
    assert mensaje_estado(propia, 1, desfase=0.25)["desfase_reloj"] == 0.25
    assert mensaje_estado(propia, 1)["desfase_reloj"] is None


def test_estado_lleva_sintonia_y_desfase(relay, armar):
    relay.bienvenida.update(usuario="caro", hora=time.time() + 100.0)
    radio = RadioFalsa()
    radio.datos["usuario"] = "juan"
    armar(radio)
    c = relay.control()
    estado = relay.recibir_tipo(c, "estado")
    assert estado["sintonia"] == {"usuario": "juan", "emisora": "A"} and 99.0 < estado["desfase_reloj"] < 101.0
    radio.cambiar(usuario=None)
    estado = relay.recibir_tipo(c, "estado")
    assert estado["sintonia"] == {"usuario": "caro", "emisora": "A"}            # la propia: el usuario del sitio


def test_desfase_con_ida_y_vuelta(relay, armar):
    horas = iter([100.0, 104.0])                     # antes del hola, al llegar la bienvenida
    relay.bienvenida["hora"] = 1000.0
    p = armar(hora=lambda: next(horas))
    relay.recibir_tipo(relay.control(), "estado")
    assert p.desfase_reloj == 1000.0 - 102.0


class AjenasFalsas:
    def __init__(self, falla=None):
        self.sintonizadas, self.mensajes, self.falla = [], [], falla

    def sintonizar(self, usuario, nombre, oir_aca=True, timeout=None):
        if self.falla:
            raise self.falla
        self.sintonizadas.append((usuario, nombre, oir_aca))
        self.timeouts = getattr(self, "timeouts", []) + [timeout]

    def resincronizar(self):
        self.resincronizadas = getattr(self, "resincronizadas", 0) + 1

    def sin_control(self):
        self.sin_controles = getattr(self, "sin_controles", 0) + 1


def test_orden_sintonizar_ajena(relay, armar):
    radio, ajenas = RadioFalsa(), AjenasFalsas()
    p = armar(radio)
    p.ajenas = ajenas
    c = relay.control()
    relay.mandar(c, {"tipo": "sintonizar", "id": "o1", "usuario": "juan", "estacion": "Rock"})
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": "o1", "ok": True}
    assert ajenas.sintonizadas == [("juan", "Rock", False)] and radio.ordenes == []


def test_orden_sintonizar_propia_con_usuario_va_a_la_radio(relay, armar):
    radio, ajenas = RadioFalsa(), AjenasFalsas()
    p = armar(radio)
    p.ajenas = ajenas
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    relay.mandar(c, {"tipo": "sintonizar", "id": "o1", "usuario": "ana", "estacion": "B"})
    assert relay.recibir_tipo(c, "resultado")["ok"] is True
    assert radio.ordenes == [("sintonizar", "B", False)] and ajenas.sintonizadas == []


def test_orden_sintonizar_propia_que_esta_pc_no_tiene_se_pide_al_sitio(relay, armar):
    radio, ajenas = RadioFalsa(), AjenasFalsas()
    p = armar(radio)
    p.ajenas = ajenas
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    relay.mandar(c, {"tipo": "sintonizar", "id": "o1", "usuario": "ana", "estacion": "De otra PC"})
    assert relay.recibir_tipo(c, "resultado")["ok"] is True
    assert ajenas.sintonizadas == [("ana", "De otra PC", False)]


@pytest.mark.parametrize("falla, error", [(EmisoraAjenaInexistente("esa emisora no existe"), "esa emisora no existe"),
                                          (SinSitio(), "no hay conexión con el sitio central")])
def test_orden_sintonizar_ajena_inexistente(relay, armar, falla, error):
    p = armar()
    p.ajenas = AjenasFalsas(falla)
    c = relay.control()
    relay.mandar(c, {"tipo": "sintonizar", "id": "o1", "usuario": "juan", "estacion": "Rock"})
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": "o1", "ok": False, "error": error}


def test_siguiente_sin_sitio_es_un_error_claro(relay, armar):
    radio = RadioFalsa()
    radio.siguiente = lambda oir_aca=True: (_ for _ in ()).throw(SinSitio())
    armar(radio)
    c = relay.control()
    relay.mandar(c, {"tipo": "siguiente", "id": 1})
    assert relay.recibir_tipo(c, "resultado")["error"] == "no hay conexión con el sitio central"


def test_orden_sintonizar_ajena_sin_ajenas(relay, armar):
    armar()
    c = relay.control()
    relay.mandar(c, {"tipo": "sintonizar", "id": "o1", "usuario": "juan", "estacion": "A"})     # "A" es de ana, no de juan
    assert relay.recibir_tipo(c, "resultado")["ok"] is False


def test_mensajes_al_mensaje(relay, armar):
    recibidos = queue.Queue()
    p = armar()
    p.al_mensaje = recibidos.put
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    enviados = [{"tipo": "directorio", "version": "d", "cadenas": []},
                {"tipo": "presencia", "version": "p", "escuchando": []},
                {"tipo": "agenda_ajena", "usuario": "juan", "emisora": "Rock", "agenda": {}},
                {"tipo": "agenda_propia", "emisora": "Rock", "agenda": {}},
                {"tipo": "emisora", "ok": True, "usuario": "juan", "emisora": "Rock"},
                {"tipo": "emisora_quitada", "usuario": "juan", "emisora": "Rock"}]
    for m in enviados:
        relay.mandar(c, m)
    assert [recibidos.get(timeout=3) for _ in enviados] == enviados


def test_un_al_mensaje_que_falla_no_corta_el_control(relay, armar):
    vistos = []

    def al_mensaje(m):
        vistos.append(m["tipo"])
        if m["tipo"] == "directorio":
            raise RuntimeError("boom")

    p = armar()
    p.al_mensaje = al_mensaje
    c = relay.control()
    relay.mandar(c, {"tipo": "directorio", "cadenas": []})
    relay.mandar(c, {"tipo": "presencia", "escuchando": []})
    assert esperar(lambda: vistos == ["directorio", "presencia"]) and len(relay.conexiones) == 1


def test_publica_emisora(relay, armar):
    from cassette_fm.biblioteca import Pista
    relay.bienvenida["publica"] = True
    radio = RadioFalsa()
    tema = Pista(ruta=None, duracion=100.0, titulo="T", fuente="spotify", uri="spotify:track:" + "a" * 22)
    radio.estaciones = lambda: [Estacion("Rock", (tema,), fuente="spotify"), Estacion("Carpeta", ())]
    p = armar(radio, publica=True)
    assert p.publica_emisora("Rock") is False        # todavía no se publicó nada
    relay.recibir_tipo(relay.control(), "cadena")
    assert esperar(lambda: p.publica_emisora("Rock"))
    assert p.publica_emisora("Carpeta") is False and p.publica_emisora("Otra") is False


def test_pc_que_no_publica_no_publica_emisora(relay, armar):
    from cassette_fm.biblioteca import Pista
    radio = RadioFalsa()
    tema = Pista(ruta=None, duracion=100.0, titulo="T", fuente="spotify", uri="spotify:track:" + "a" * 22)
    radio.estaciones = lambda: [Estacion("Rock", (tema,), fuente="spotify")]
    p = armar(radio, publica=False)
    relay.recibir_tipo(relay.control(), "estado")
    assert p.publica_emisora("Rock") is False


# --- íconos de las cadenas ajenas ---

def _puente_sin_iniciar(servidor_http):
    return PuenteSitio(RadioFalsa(), None, servidor_http.url, lambda: CLAVE, False, lambda n: ConfigDJ())


def test_bajar_icono_pide_con_la_clave_y_devuelve_tipo_y_bytes(servidor_http):
    servidor_http.responder("/api/icono/", b"\x89PNG-ajeno", tipo="image/png")
    assert _puente_sin_iniciar(servidor_http).bajar_icono("juan", "Rock/Pop ?", "v 1") == ("image/png", b"\x89PNG-ajeno")
    ruta, cabeceras = servidor_http.pedidos[0]
    assert ruta == "/api/icono/juan/Rock%2FPop%20%3F?v=v%201"
    assert cabeceras["Authorization"] == f"Bearer {CLAVE}"


def test_bajar_icono_sin_logo_tipo_raro_o_demasiado_grande_es_none(servidor_http):
    puente = _puente_sin_iniciar(servidor_http)
    assert puente.bajar_icono("juan", "NoHay", "v1") is None                        # 404
    servidor_http.responder("/api/icono/juan/Html", b"<html>", tipo="text/html")
    assert puente.bajar_icono("juan", "Html", "v1") is None
    servidor_http.responder("/api/icono/juan/Grande", b"x" * (4 * 1024 * 1024 + 1), tipo="image/png")
    assert puente.bajar_icono("juan", "Grande", "v1") is None


def test_bajar_icono_no_sigue_redirecciones(servidor_http):
    servidor_http.responder("/api/icono/juan/R", b"", codigo=307, encabezados={"Location": servidor_http.url + "/robar"})
    servidor_http.responder("/robar", b"\x89PNG", tipo="image/png")
    assert _puente_sin_iniciar(servidor_http).bajar_icono("juan", "R", "v1") is None
    assert [r for r, _ in servidor_http.pedidos] == ["/api/icono/juan/R?v=v1"]


class RadioQueAvisa(RadioFalsa):
    def __init__(self):
        super().__init__()
        self.republicadas = 0

    def republicada(self):
        self.republicadas += 1


def _radio_con_rock():
    from cassette_fm.biblioteca import Pista
    radio = RadioQueAvisa()
    tema = Pista(ruta=None, duracion=100.0, titulo="T", fuente="spotify", uri="spotify:track:" + "a" * 22)
    estaciones = [Estacion("Rock", (tema,), fuente="spotify")]
    radio.estaciones = lambda: list(estaciones)
    return radio, estaciones, tema


def test_avisa_a_la_radio_cuando_cambia_lo_publicado(relay, armar):
    relay.bienvenida["publica"] = True
    radio, estaciones, tema = _radio_con_rock()
    p = armar(radio, publica=True, intervalo_publicacion=0.05, entre_cadenas=0.0)
    assert esperar(lambda: radio.republicadas == 1 and p.publica_emisora("Rock"))      # la primera publicación
    time.sleep(0.3)
    assert radio.republicadas == 1                                                      # sin cambios no vuelve a avisar
    estaciones.append(Estacion("Jazz", (tema,), fuente="spotify"))
    assert esperar(lambda: radio.republicadas == 2 and p.publica_emisora("Jazz"))
    estaciones.pop(0)                                                                   # Rock sale de la cadena
    assert esperar(lambda: radio.republicadas == 3 and not p.publica_emisora("Rock"))


def test_avisa_a_la_radio_si_el_sitio_ya_tenia_la_cadena(relay, armar):
    from cassette_fm import publicacion
    radio, estaciones, _ = _radio_con_rock()
    relay.bienvenida.update(publica=True, cadena=publicacion.cadena(estaciones, lambda n: ConfigDJ())["version"])
    p = armar(radio, publica=True)
    assert esperar(lambda: radio.republicadas == 1 and p.publica_emisora("Rock"))


def test_avisa_a_la_radio_si_el_sitio_cambia_quien_publica(relay, armar):
    radio, _, _ = _radio_con_rock()
    relay.bienvenida["publica"] = False
    armar(radio, publica=True)
    assert esperar(lambda: radio.republicadas == 1)


def test_un_republicada_que_falla_no_corta_el_control(relay, armar):
    relay.bienvenida["publica"] = True
    radio, _, _ = _radio_con_rock()
    radio.republicada = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    p = armar(radio, publica=True)
    assert esperar(lambda: p.publica_emisora("Rock")) and len(relay.conexiones) == 1


def test_orden_sintonizar_con_campos_raros(relay, armar):
    p = armar()
    p.ajenas = AjenasFalsas()
    c = relay.control()
    for raro in ({"usuario": 5, "estacion": "A"}, {"usuario": "", "estacion": "A"}, {"usuario": "juan", "estacion": ""},
                 {"usuario": "juan", "estacion": ["x"]}, {"usuario": "juan"}):
        relay.mandar(c, {"tipo": "sintonizar", "id": "r", **raro})
        assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": "r", "ok": False,
                                                      "error": "esa emisora no existe"}
    assert p.ajenas.sintonizadas == []


def test_orden_sintonizar_ajena_conserva_el_error_del_sitio(relay, armar):
    p = armar()
    p.ajenas = AjenasFalsas(EmisoraAjenaInexistente("demasiados pedidos: probá en un rato"))
    c = relay.control()
    relay.mandar(c, {"tipo": "sintonizar", "id": "o1", "usuario": "juan", "estacion": "Rock"})
    assert relay.recibir_tipo(c, "resultado")["error"] == "demasiados pedidos: probá en un rato"


def test_empuje_mas_viejo_que_la_respuesta_no_se_aplica(relay, armar):
    """La agenda que el sitio empujó antes de contestar un `pedir_emisora` es más vieja que lo que la respuesta trajo."""
    recibidos = queue.Queue()
    p = armar()
    p.al_mensaje = recibidos.put
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    vieja = {"tipo": "agenda_ajena", "usuario": "juan", "emisora": "Rock", "agenda": {"version": "v1"}}
    otra = {"tipo": "agenda_ajena", "usuario": "juan", "emisora": "Jazz", "agenda": {"version": "j"}}
    nueva = {"tipo": "agenda_ajena", "usuario": "juan", "emisora": "Rock", "agenda": {"version": "v3"}}
    # el hilo de las órdenes no entrega nada hasta que el control procesó la respuesta: si no, `vieja` se podía entregar
    # antes de que la respuesta llegara (y entonces no era "más vieja que lo que trajo"), y el test dependía de la carrera
    abierta = threading.Event()
    entregar = p._entregar
    p._entregar = lambda mensaje, llegada: (abierta.wait(5), entregar(mensaje, llegada))[1]
    hilo, resultado = _pedir_en_hilo(p)
    pedido = relay.recibir_tipo(c, "pedir_emisora")
    relay.mandar(c, vieja)
    relay.mandar(c, otra)
    relay.mandar(c, {"tipo": "emisora", "id": pedido["id"], "ok": True, "usuario": "juan", "emisora": "Rock",
                     "catalogo": {}, "agenda": {"version": "v2"}})
    relay.mandar(c, nueva)
    assert esperar(lambda: p._ultima_respuesta is not None)
    abierta.set()
    hilo.join(3)
    assert recibidos.get(timeout=3) == otra and recibidos.get(timeout=3) == nueva
    assert recibidos.empty()


# --- final del plan 2: reconexión, timeouts, presencia y Spotify ---

def test_orden_sintonizar_del_sitio_espera_menos_que_el_sitio(relay, armar):
    p = armar()
    p.ajenas = AjenasFalsas()
    c = relay.control()
    relay.mandar(c, {"tipo": "sintonizar", "id": "o1", "usuario": "juan", "estacion": "Rock"})
    relay.recibir_tipo(c, "resultado")
    assert p.ajenas.timeouts == [7.0]                  # el sitio espera 10 s la respuesta a una orden


def test_orden_sintonizar_sin_spotify_responde_con_un_error_claro(relay, armar):
    p = armar()
    p.ajenas = AjenasFalsas(SinSpotify())
    c = relay.control()
    relay.mandar(c, {"tipo": "sintonizar", "id": "o1", "usuario": "juan", "estacion": "Rock"})
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": "o1", "ok": False,
                                                  "error": "Solo disponible con una cuenta de Spotify Premium"}


def _puente_con_ajenas(relay, radio, ajenas=None, **kw):
    """Un puente con sus `ajenas` ya conectadas antes de iniciar (nada se pierde al conectar)."""
    p = PuenteSitio(radio, None, relay.sitio, lambda: CLAVE, False, lambda n: ConfigDJ(), espera=EsperaCorta(), **kw)
    p.ajenas = ajenas if ajenas is not None else Ajenas(radio, p.pedir_emisora, lambda: "ana", lambda: p.desfase_reloj)
    p.al_mensaje = getattr(p.ajenas, "al_mensaje", None)
    p.iniciar()
    return p


class RadioConAjena(RadioFalsa):
    """Con una emisora de Juan sintonizada: anota lo que la radio recibe del sitio."""

    def __init__(self, sintonia=("juan", "Rock")):
        super().__init__()
        self._sintonia, self.llamadas = sintonia, []

    def sintonia(self):
        return self._sintonia

    def actualizar_ajena(self, usuario, estacion, ajuste_reloj=None):
        self.llamadas.append(("actualizar_ajena", usuario, estacion, ajuste_reloj))

    def quitar_ajena(self, usuario, nombre):
        self.llamadas.append(("quitar_ajena", usuario, nombre))


def _tema(uri="spotify:track:" + "a" * 22):
    return {"uri": uri, "duracion": 200.0, "titulo": "T"}


def test_al_reconectar_con_una_ajena_sonando_se_vuelve_a_pedir_y_se_aplica_la_agenda_nueva(relay):
    relay.bienvenida["hora"] = time.time() + 10.0
    radio = RadioConAjena()
    p = _puente_con_ajenas(relay, radio)
    try:
        c = relay.control()
        pedido = relay.recibir_tipo(c, "pedir_emisora")
        assert (pedido["usuario"], pedido["emisora"]) == ("juan", "Rock")
        relay.mandar(c, {"tipo": "emisora", "id": pedido["id"], "ok": True, "usuario": "juan", "emisora": "Rock",
                         "catalogo": {"dj": {}, "temas": [_tema()]},
                         "agenda": {"version": "v9", "corrimiento": 42.0, "pedidos": []}})
        assert esperar(lambda: radio.llamadas)
        (nombre, usuario, estacion, ajuste), = radio.llamadas
        assert (nombre, usuario, estacion.corrimiento) == ("actualizar_ajena", "juan", 42.0)
        assert 8.0 < ajuste < 10.0                                   # desfase propio (~10) − el del dueño (1)
        with pytest.raises(AssertionError):
            relay.recibir_tipo(c, "pedir_emisora", timeout=0.3)      # un solo pedido por reconexión
    finally:
        p.cerrar()


def test_al_reconectar_con_la_emisora_borrada_la_radio_se_apaga(relay):
    radio = RadioConAjena()
    p = _puente_con_ajenas(relay, radio)
    try:
        c = relay.control()
        pedido = relay.recibir_tipo(c, "pedir_emisora")
        relay.mandar(c, {"tipo": "emisora", "id": pedido["id"], "ok": False, "error": "esa emisora no existe"})
        assert esperar(lambda: radio.llamadas == [("quitar_ajena", "juan", "Rock")])
    finally:
        p.cerrar()


def test_al_reconectar_con_una_propia_sonando_no_pide_nada(relay):
    radio = RadioConAjena(sintonia=(None, "A"))
    p = _puente_con_ajenas(relay, radio)
    try:
        c = relay.control()
        relay.recibir_tipo(c, "estado")
        with pytest.raises(AssertionError):
            relay.recibir_tipo(c, "pedir_emisora", timeout=0.4)
    finally:
        p.cerrar()


def test_al_cortarse_el_control_se_limpia_la_presencia_de_ajenas(relay):
    ajenas = AjenasFalsas()
    p = _puente_con_ajenas(relay, RadioFalsa(), ajenas)
    try:
        c = relay.control()
        relay.recibir_tipo(c, "estado")
        c.ws.close()
        assert esperar(lambda: getattr(ajenas, "sin_controles", 0) >= 1)
    finally:
        p.cerrar()


# --- las emisoras de carpetas en la cadena ---

def test_la_cadena_del_puente_incluye_las_de_carpetas_si_hay_secreto():
    from pathlib import Path

    from cassette_fm import piezas
    from cassette_fm.biblioteca import Pista
    secreto = b"s" * 32
    rock = Estacion("Rock", (Pista(ruta=Path("/m/Rock/a.mp3"), duracion=100.0, titulo="A"),))
    con = PuenteSitio(RadioFalsa(), None, "https://x.test", lambda: CLAVE, True, lambda n: ConfigDJ(), secreto=secreto)
    con.hay_piezas = True                                           # el sitio lo dijo en la bienvenida
    cadena = con._cadena([rock])
    assert [(e["nombre"], e["tipo"]) for e in cadena["emisoras"]] == [("Rock", "mp3")]
    assert cadena["emisoras"][0]["temas"][0]["id"] == piezas.id_de(secreto, Path("/m/Rock/a.mp3"))
    assert "/m/" not in json.dumps(cadena)
    sin = PuenteSitio(RadioFalsa(), None, "https://x.test", lambda: CLAVE, True, lambda n: ConfigDJ())   # secreto=None
    assert sin._cadena([rock])["emisoras"] == []


def test_la_cadena_del_puente_se_rearma_si_cambian_las_de_carpetas():
    from pathlib import Path

    from cassette_fm.biblioteca import Pista
    p = PuenteSitio(RadioFalsa(), None, "https://x.test", lambda: CLAVE, True, lambda n: ConfigDJ(), secreto=b"s" * 32)
    uno = Estacion("Rock", (Pista(ruta=Path("/m/Rock/a.mp3"), duracion=100.0, titulo="A"),))
    dos = Estacion("Rock", (Pista(ruta=Path("/m/Rock/a.mp3"), duracion=100.0, titulo="A"),
                            Pista(ruta=Path("/m/Rock/b.mp3"), duracion=90.0, titulo="B")))
    p.hay_piezas = True
    privada = Estacion("Rock", dos.pistas, publicar=False)
    assert len(p._cadena([uno])["emisoras"][0]["temas"]) == 1
    assert len(p._cadena([dos])["emisoras"][0]["temas"]) == 2
    assert p._cadena([privada])["emisoras"] == []
    assert p._cadena([dos]) is p._cadena([dos])                    # sin cambios, la misma cadena


# --- protocolo 3: piezas ---

def _rock_mp3(*nombres):
    from pathlib import Path

    from cassette_fm.biblioteca import Pista
    return Estacion("Rock", tuple(Pista(ruta=Path(f"/m/Rock/{n}.mp3"), duracion=100.0, titulo=n) for n in nombres))


def test_la_bienvenida_dice_si_el_sitio_tiene_piezas(relay, armar):
    p = armar()
    relay.recibir_tipo(relay.control(), "estado")
    assert p.hay_piezas is False and p.info()["piezas"] is False
    relay.bienvenida["piezas"] = True
    p2 = armar()
    assert esperar(lambda: p2.hay_piezas is True) and p2.info()["piezas"] is True


def test_sin_piezas_en_el_sitio_las_de_carpetas_no_se_publican_y_el_log_lo_dice_una_vez(relay, armar, caplog,
                                                                                         monkeypatch):
    from cassette_fm import publicacion
    monkeypatch.setattr(publicacion, "_avisados", set())      # el aviso es de una vez por proceso
    relay.bienvenida.update(publica=True, piezas=False)
    radio = RadioFalsa()
    radio.estaciones = lambda: [_rock_mp3("a", "b")]
    armar(radio, publica=True, secreto=b"s" * 32, intervalo_publicacion=0.05)
    c = relay.control()
    assert relay.recibir_tipo(c, "cadena")["emisoras"] == []
    time.sleep(0.4)                                        # varias revisiones: el aviso sale una sola vez
    assert caplog.text.count("el sitio no tiene almacenamiento de piezas") == 1


def test_con_piezas_en_el_sitio_las_de_carpetas_se_publican_sin_rutas(relay, armar):
    from cassette_fm import piezas
    from pathlib import Path
    relay.bienvenida.update(publica=True, piezas=True)
    radio = RadioFalsa()
    radio.estaciones = lambda: [_rock_mp3("a", "b")]
    armar(radio, publica=True, secreto=b"s" * 32)
    cadena = relay.recibir_tipo(relay.control(), "cadena")
    assert [(e["nombre"], e["tipo"]) for e in cadena["emisoras"]] == [("Rock", "mp3")]
    assert cadena["emisoras"][0]["temas"][0]["id"] == piezas.id_de(b"s" * 32, Path("/m/Rock/a.mp3"))
    assert "/m/" not in json.dumps(cadena)
    assert relay.recibir_tipo(relay.control(), "agenda")["emisora"] == "Rock"


def test_la_cadena_cambia_si_el_sitio_pasa_a_tener_piezas(relay, armar):
    """Una reconexión a un sitio que ahora sí tiene piezas publica las de carpetas sin reiniciar la radio."""
    relay.bienvenida.update(publica=True, piezas=False)
    radio = RadioFalsa()
    radio.estaciones = lambda: [_rock_mp3("a")]
    armar(radio, publica=True, secreto=b"s" * 32, intervalo_publicacion=0.05, entre_cadenas=0.1)
    c = relay.control()
    assert relay.recibir_tipo(c, "cadena")["emisoras"] == []
    relay.bienvenida["piezas"] = True
    c.ws.close()
    assert esperar(lambda: len([x for x in relay.conexiones if x.ruta == "/casa/control"]) >= 2)
    c2 = relay.control()
    assert [e["nombre"] for e in relay.recibir_tipo(c2, "cadena", timeout=5)["emisoras"]] == ["Rock"]


def test_consultar_ida_y_vuelta(relay, armar):
    p = armar()
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    resultado = {}
    hilo = threading.Thread(target=lambda: resultado.update(r=p.consultar(
        {"tipo": "consultar_piezas", "ids": ["a" * 32]}, "piezas_estado")), daemon=True)
    hilo.start()
    pedido = relay.recibir_tipo(c, "consultar_piezas")
    assert pedido["ids"] == ["a" * 32] and isinstance(pedido["id"], str)
    relay.mandar(c, {"tipo": "piezas_estado", "id": "otro", "estados": {}})                 # otro id: no es para este
    relay.mandar(c, {"tipo": "reserva", "id": pedido["id"], "estado": "subila"})            # otro tipo: tampoco
    relay.mandar(c, {"tipo": "piezas_estado", "id": pedido["id"], "estados": {"a" * 32: "lista"}})
    hilo.join(3)
    assert resultado["r"] == {"tipo": "piezas_estado", "id": pedido["id"], "estados": {"a" * 32: "lista"}}
    assert p._esperas == {}


def test_consultar_sin_control_o_sin_respuesta_es_sin_sitio(relay, armar):
    sin = PuenteSitio(RadioFalsa(), None, relay.sitio, lambda: CLAVE, False, lambda n: ConfigDJ())     # sin iniciar
    with pytest.raises(SinSitio):
        sin.consultar({"tipo": "reservar_pieza", "pieza": "a" * 32, "tamano": 4}, "reserva")
    p = armar()
    relay.recibir_tipo(relay.control(), "estado")
    inicio = time.monotonic()
    with pytest.raises(SinSitio):
        p.consultar({"tipo": "reservar_pieza", "pieza": "a" * 32, "tamano": 4}, "reserva", timeout=0.2)
    assert time.monotonic() - inicio < 2 and p._esperas == {}


def test_consultar_usa_la_respuesta_que_llego_justo_al_vencer_el_timeout(relay, monkeypatch):
    """La respuesta llega mientras `wait` vence (el `wait` da False, pero `espera[1]` ya tiene el mensaje): se usa."""
    p = PuenteSitio(RadioFalsa(), None, relay.sitio, lambda: CLAVE, False, lambda n: ConfigDJ())     # sin iniciar
    p._ws_sesion = object()
    enviados = []
    monkeypatch.setattr(p, "_mandar", lambda ws, mensaje: enviados.append(mensaje))

    class EventoQueVenceConLaRespuestaPuesta:
        def set(self):
            pass

        def wait(self, timeout=None):
            ident = enviados[0]["id"]
            with p._lock:
                p._esperas[ident][1].append({"tipo": "reserva", "id": ident, "estado": "subila"})
            return False                                                    # el timeout venció igual

    monkeypatch.setattr("cassette_fm.puente_sitio.threading",
                        SimpleNamespace(**{**vars(threading), "Event": EventoQueVenceConLaRespuestaPuesta}))
    r = p.consultar({"tipo": "reservar_pieza", "pieza": "a" * 32, "tamano": 4}, "reserva", timeout=0.01)
    assert r == {"tipo": "reserva", "id": enviados[0]["id"], "estado": "subila"}
    assert p._esperas == {}


def test_consultar_se_corta_si_cae_el_control(relay, armar):
    p = armar()
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    resultado = {}

    def pedir():
        try:
            p.consultar({"tipo": "pieza_subida", "pieza": "a" * 32}, "pieza_verificada", timeout=10)
        except Exception as e:
            resultado["e"] = e
    hilo = threading.Thread(target=pedir, daemon=True)
    hilo.start()
    relay.recibir_tipo(c, "pieza_subida")
    c.ws.close()
    hilo.join(5)
    assert isinstance(resultado.get("e"), SinSitio)


def test_oyentes_mp3_llega_a_quien_lo_espera(relay, armar):
    recibidos = queue.Queue()
    p = armar()
    p.al_oyentes_mp3 = recibidos.put
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    relay.mandar(c, {"tipo": "oyentes_mp3", "emisoras": ["Rock", "Jazz"]})
    assert recibidos.get(timeout=3) == frozenset({"Rock", "Jazz"})
    relay.mandar(c, {"tipo": "oyentes_mp3", "emisoras": "Rock"})            # mal formado: se ignora
    relay.mandar(c, {"tipo": "oyentes_mp3", "emisoras": ["Rock", 3]})
    relay.mandar(c, {"tipo": "oyentes_mp3", "emisoras": []})
    assert recibidos.get(timeout=3) == frozenset() and recibidos.empty()


def test_al_perder_el_control_se_dan_por_idos_los_oyentes_mp3(relay, armar):
    """El sitio no vuelve a mandar una lista vacía al reconectar: si la PC se quedara con la vieja, subiría para nadie."""
    recibidos = queue.Queue()
    p = armar()
    p.al_oyentes_mp3 = recibidos.put
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    relay.mandar(c, {"tipo": "oyentes_mp3", "emisoras": ["Rock"]})
    assert recibidos.get(timeout=3) == frozenset({"Rock"})
    c.ws.close()
    assert recibidos.get(timeout=3) == frozenset()


def test_un_empuje_de_piezas_llega_a_al_piezas_y_uno_con_id_no(relay, armar):
    recibidos = queue.Queue()
    p = armar()
    p.al_piezas = recibidos.put
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    empuje = {"tipo": "piezas", "usuario": "juan", "emisora": "Rock", "piezas": [{"id": "a" * 32, "estado": "lista"}]}
    relay.mandar(c, {"tipo": "piezas", "id": "nadie-lo-espera", "piezas": []})       # la respuesta a un pedido que no está
    relay.mandar(c, empuje)
    assert recibidos.get(timeout=3) == empuje and recibidos.empty()


def test_un_empuje_mal_formado_o_sin_quien_lo_escuche_se_ignora(relay, armar, caplog):
    p = armar()
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    relay.mandar(c, {"tipo": "piezas", "usuario": "juan", "emisora": "Rock", "piezas": []})   # nadie escucha: nada pasa
    time.sleep(0.3)
    recibidos = queue.Queue()
    p.al_piezas = recibidos.put
    relay.mandar(c, {"tipo": "piezas", "usuario": "juan", "emisora": "Rock", "piezas": "no"})
    relay.mandar(c, {"tipo": "piezas", "usuario": 3, "emisora": "Rock", "piezas": []})
    relay.mandar(c, {"tipo": "piezas", "usuario": "juan", "emisora": "Rock", "piezas": [{"id": "x"}, 3]})
    time.sleep(0.3)
    assert recibidos.empty()


def test_un_oyentes_mp3_de_una_conexion_que_ya_se_cayo_no_se_aplica(relay, armar):
    """El hilo de las órdenes puede estar ocupado (sintonizar una ajena) cuando el control se cae: un `oyentes_mp3`
    que quedó en la cola es de la conexión muerta y, aplicado después del vacío de `_sin_control`, dejaría a la PC
    subiendo para nadie (el sitio no repite una lista vacía al reconectar)."""
    recibidos = queue.Queue()
    p = armar()
    p.al_oyentes_mp3 = recibidos.put
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    viejo = object()                                                   # el `ws` de otra conexión
    p._ordenes.put((viejo, {"tipo": "oyentes_mp3", "emisoras": ["Rock"]}, next(p._llegadas)))
    relay.mandar(c, {"tipo": "oyentes_mp3", "emisoras": ["Jazz"]})     # de la conexión vigente: sí
    assert recibidos.get(timeout=3) == frozenset({"Jazz"}) and recibidos.empty()


def test_mensaje_estado_manda_el_titulo_publico_y_no_el_nombre_del_archivo():
    estado = RadioFalsa().estado() | {"pista": "grabación 03", "pista_publica": "Sin título"}
    m = mensaje_estado(estado, 1)
    assert m["pista"] == "Sin título" and "pista_publica" not in m
    assert "grabación 03" not in json.dumps(m, ensure_ascii=False)


# --- origenes: qué se puede crear desde la web ---

ORIGENES = {"carpetas": [{"id": "0123456789abcdef", "nombre": "Rock"}], "voces": [{"alias": "dora", "idioma": "es"}]}


def test_la_pc_que_publica_manda_origenes_al_conectar(relay, armar):
    relay.bienvenida["publica"] = True
    armar(publica=True, origenes=lambda: ORIGENES)
    c = relay.control()
    assert relay.recibir_tipo(c, "origenes") == {"tipo": "origenes", **ORIGENES}


def test_una_pc_que_no_publica_no_manda_origenes(relay, armar):
    armar(publica=False, origenes=lambda: ORIGENES)
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    with pytest.raises(AssertionError):
        relay.recibir_tipo(c, "origenes", timeout=0.4)


def test_la_bienvenida_manda_sobre_si_publica(relay, armar):
    """La PC creía publicar pero el sitio dice que no: no manda `origenes`."""
    relay.bienvenida["publica"] = False
    armar(publica=True, origenes=lambda: ORIGENES)
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    with pytest.raises(AssertionError):
        relay.recibir_tipo(c, "origenes", timeout=0.4)


def test_origenes_se_vuelve_a_mandar_si_cambian_las_emisoras_y_no_si_no(relay, armar):
    relay.bienvenida["publica"] = True
    actual = {"v": ORIGENES}
    llamadas = []

    def origenes():
        llamadas.append(1)
        return actual["v"]
    radio = RadioFalsa()
    armar(radio, publica=True, origenes=origenes, intervalo_publicacion=0.1, intervalo_estado=0.05)
    c = relay.control()
    relay.recibir_tipo(c, "origenes")
    time.sleep(0.5)                                       # sin cambios en las emisoras: no se vuelve a armar
    assert len(llamadas) == 1
    actual["v"] = {"carpetas": [], "voces": []}
    radio._estaciones.append("Nueva")                     # un rescan que trajo una emisora
    radio.cambiar()
    assert relay.recibir_tipo(c, "origenes", timeout=2.0) == {"tipo": "origenes", "carpetas": [], "voces": []}


def test_origenes_igual_no_se_repite_aunque_se_rearme(relay, armar):
    relay.bienvenida["publica"] = True
    radio = RadioFalsa()
    armar(radio, publica=True, origenes=lambda: ORIGENES, intervalo_publicacion=0.1, intervalo_estado=0.05)
    c = relay.control()
    relay.recibir_tipo(c, "origenes")
    radio._estaciones.append("Nueva")
    radio.cambiar()
    with pytest.raises(AssertionError):
        relay.recibir_tipo(c, "origenes", timeout=0.6)


def test_origenes_que_falla_no_rompe_el_control(relay, armar):
    relay.bienvenida["publica"] = True

    def roto():
        raise RuntimeError("disco roto")
    armar(publica=True, origenes=roto)
    c = relay.control()
    assert relay.recibir_tipo(c, "estado")["tipo"] == "estado"


def test_al_reconectar_se_vuelve_a_mandar_origenes(relay, armar):
    relay.bienvenida["publica"] = True
    p = armar(publica=True, origenes=lambda: ORIGENES)
    relay.recibir_tipo(relay.control(0), "origenes")
    p.reconectar()
    assert esperar(lambda: len([c for c in relay.conexiones if c.ruta == "/casa/control"]) >= 2)
    assert relay.recibir_tipo(relay.control(-1), "origenes")["carpetas"] == ORIGENES["carpetas"]


# --- crear_emisora: la orden del sitio ---

class CreadorFalso:
    def __init__(self, respuesta=None):
        self.recibidos = []
        self.respuesta = respuesta or {"ok": True}

    def aceptar(self, mensaje):
        self.recibidos.append(mensaje)
        return self.respuesta


def test_crear_emisora_en_la_pc_que_publica_va_al_creador_y_contesta_enseguida(relay, armar):
    relay.bienvenida["publica"] = True
    creador = CreadorFalso()
    armar(publica=True, creador=creador)
    c = relay.control()
    orden = {"tipo": "crear_emisora", "id": "o1", "nombre": "Rock", "spotify": "4iHcTVQbU4QvIJV5Xao0fs"}
    relay.mandar(c, orden)
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": "o1", "ok": True}
    assert creador.recibidos == [orden]


def test_crear_emisora_rechazada_por_el_creador_lleva_su_texto_fijo(relay, armar):
    relay.bienvenida["publica"] = True
    armar(publica=True, creador=CreadorFalso({"ok": False, "error": "el pedido no tiene la forma esperada"}))
    c = relay.control()
    relay.mandar(c, {"tipo": "crear_emisora", "id": "o1", "nombre": "../x"})
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": "o1", "ok": False,
                                                  "error": "el pedido no tiene la forma esperada"}


def test_crear_emisora_en_una_pc_que_no_publica_se_rechaza_sin_llamar_al_creador(relay, armar):
    relay.bienvenida["publica"] = False
    creador = CreadorFalso()
    armar(publica=False, creador=creador)
    c = relay.control()
    relay.mandar(c, {"tipo": "crear_emisora", "id": "o1", "nombre": "Rock", "spotify": "4iHcTVQbU4QvIJV5Xao0fs"})
    resultado = relay.recibir_tipo(c, "resultado")
    assert resultado["ok"] is False and "no publica" in resultado["error"] and creador.recibidos == []


def test_la_bienvenida_manda_sobre_si_publica_tambien_para_crear(relay, armar):
    """La PC creía publicar y el sitio le dijo que no (pasó la publicación a otra): se rechaza."""
    relay.bienvenida["publica"] = False
    creador = CreadorFalso()
    armar(publica=True, creador=creador)
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    relay.mandar(c, {"tipo": "crear_emisora", "id": "o1", "nombre": "Rock", "spotify": "4iHcTVQbU4QvIJV5Xao0fs"})
    assert relay.recibir_tipo(c, "resultado")["ok"] is False and creador.recibidos == []


def test_crear_emisora_sin_creador_conectado_es_un_error_claro(relay, armar):
    relay.bienvenida["publica"] = True
    armar(publica=True)
    c = relay.control()
    relay.mandar(c, {"tipo": "crear_emisora", "id": "o1", "nombre": "Rock", "spotify": "4iHcTVQbU4QvIJV5Xao0fs"})
    resultado = relay.recibir_tipo(c, "resultado")
    assert resultado["ok"] is False and "no puede crear" in resultado["error"]


def test_crear_emisora_que_hace_explotar_al_creador_no_tumba_el_control(relay, armar):
    relay.bienvenida["publica"] = True

    class Roto:
        def aceptar(self, mensaje):
            raise RuntimeError("boom")
    armar(publica=True, creador=Roto())
    c = relay.control()
    relay.mandar(c, {"tipo": "crear_emisora", "id": "o1"})
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": "o1", "ok": False, "error": "error interno"}
    relay.mandar(c, {"tipo": "crear_emisora", "id": "o2"})
    assert relay.recibir_tipo(c, "resultado")["id"] == "o2"


# --- webrtc: la orden del sitio ---

class ReceptorWebRTCFalso:
    def __init__(self, respuesta="v=0\r\nrespuesta", disponible=True, falla=None):
        self.recibidos = []
        self.respuesta = respuesta
        self.disponible = disponible
        self.falla = falla
        self.soltar = None                  # un Event: la respuesta espera a que lo seteen
        self.turn = []                      # lo que va a devolver `bytes_turn_desde_ultima`, uno por lectura (0 si se acaba)
        self.lecturas = 0
        self.marcas = []                    # (invitacion, vence_en) de cada oferta
        self.cortadas = []                  # ids que le mandaron a `cortar_invitacion`
        self.conservadas = []               # conjuntos que le mandaron a `conservar_invitaciones`
        self.por_invitacion = {}            # lo que devuelve `invitados()`

    def bytes_turn_desde_ultima(self):
        self.lecturas += 1
        if isinstance(self.turn, Exception):
            raise self.turn
        return self.turn.pop(0) if self.turn else 0

    def invitados(self):
        return dict(self.por_invitacion)

    def cortar_invitacion(self, invitacion_id):
        self.cortadas.append(invitacion_id)

    def conservar_invitaciones(self, ids):
        self.conservadas.append(ids)

    def responder(self, sdp, ice_servers=None, timeout=10.0, invitacion=None, vence_en=None):
        self.recibidos.append((sdp, ice_servers, timeout))
        self.marcas.append((invitacion, vence_en))
        if self.soltar is not None:
            self.soltar.wait(5)
        if self.falla is not None:
            raise self.falla
        return self.respuesta


def _armar_con_webrtc(armar, receptor):
    puente = armar()
    puente.webrtc = receptor
    return puente


def test_webrtc_pasa_la_oferta_y_los_servidores_ice_y_contesta_la_respuesta(relay, armar):
    receptor = ReceptorWebRTCFalso()
    _armar_con_webrtc(armar, receptor)
    c = relay.control()
    ice = [{"urls": "stun:stun.cloudflare.com:3478"}]
    relay.mandar(c, {"tipo": "webrtc", "id": "w1", "sdp": "v=0\r\noferta", "ice_servers": ice})
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": "w1", "ok": True, "sdp": "v=0\r\nrespuesta"}
    assert receptor.recibidos == [("v=0\r\noferta", ice, 10.0)]


def test_webrtc_sin_receptor_o_sin_aiortc_dice_que_falta(relay, armar):
    armar()                                    # el servicio no conectó ningún receptor
    c = relay.control()
    relay.mandar(c, {"tipo": "webrtc", "id": "w1", "sdp": "v=0"})
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": "w1", "ok": False,
                                                  "error": "esta PC no tiene WebRTC (falta aiortc)"}


def test_webrtc_con_aiortc_sin_instalar_no_llama_al_receptor(relay, armar):
    receptor = ReceptorWebRTCFalso(disponible=False)
    _armar_con_webrtc(armar, receptor)
    c = relay.control()
    relay.mandar(c, {"tipo": "webrtc", "id": "w1", "sdp": "v=0"})
    resultado = relay.recibir_tipo(c, "resultado")
    assert resultado["ok"] is False and "falta aiortc" in resultado["error"] and receptor.recibidos == []


def test_webrtc_rechazada_lleva_el_texto_fijo_del_receptor(relay, armar):
    from cassette_fm.webrtc_pc import ErrorWebRTC
    _armar_con_webrtc(armar, ReceptorWebRTCFalso(falla=ErrorWebRTC("la oferta WebRTC no tiene audio")))
    c = relay.control()
    relay.mandar(c, {"tipo": "webrtc", "id": "w1", "sdp": "v=0"})
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": "w1", "ok": False,
                                                  "error": "la oferta WebRTC no tiene audio"}


def test_webrtc_con_un_error_inesperado_contesta_error_interno_sin_el_detalle(relay, armar):
    _armar_con_webrtc(armar, ReceptorWebRTCFalso(falla=RuntimeError("clave-turn-secreta")))
    c = relay.control()
    relay.mandar(c, {"tipo": "webrtc", "id": "w1", "sdp": "v=0"})
    resultado = relay.recibir_tipo(c, "resultado")
    assert resultado == {"tipo": "resultado", "id": "w1", "ok": False, "error": "error interno"}


def test_una_webrtc_lenta_no_demora_un_sintonizar(relay, armar):
    receptor = ReceptorWebRTCFalso()
    receptor.soltar = threading.Event()
    radio = RadioFalsa()
    puente = armar(radio)
    puente.webrtc = receptor
    c = relay.control()
    try:
        relay.mandar(c, {"tipo": "webrtc", "id": "w1", "sdp": "v=0"})
        assert esperar(lambda: receptor.recibidos)
        relay.mandar(c, {"tipo": "sintonizar", "id": "s1", "estacion": "B"})
        assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": "s1", "ok": True}
    finally:
        receptor.soltar.set()
    assert relay.recibir_tipo(c, "resultado")["id"] == "w1"


def test_una_oferta_webrtc_que_espero_demasiado_detras_de_otra_no_se_arma(relay, armar):
    receptor = ReceptorWebRTCFalso()
    receptor.soltar = threading.Event()
    desfase = [0.0]
    puente = armar(reloj=lambda: time.monotonic() + desfase[0])
    puente.webrtc = receptor
    c = relay.control()
    try:
        relay.mandar(c, {"tipo": "webrtc", "id": "w1", "sdp": "v=0"})
        assert esperar(lambda: receptor.recibidos)
        relay.mandar(c, {"tipo": "webrtc", "id": "w2", "sdp": "v=0"})
        assert esperar(lambda: puente._webrtc_ordenes.qsize() == 1)
        desfase[0] = 6.0                           # w2 quedó 6 s en la cola detrás de w1
    finally:
        receptor.soltar.set()
    assert relay.recibir_tipo(c, "resultado")["id"] == "w1"
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": "w2", "ok": False,
                                                  "error": "la oferta WebRTC esperó demasiado"}
    assert len(receptor.recibidos) == 1


# --- invitaciones (protocolo 6) ---

def test_webrtc_de_invitado_pasa_la_marca(relay, armar):
    receptor = ReceptorWebRTCFalso()
    _armar_con_webrtc(armar, receptor)
    c = relay.control()
    relay.mandar(c, {"tipo": "webrtc", "id": "w1", "sdp": "v=0\r\noferta", "ice_servers": [], "invitacion": 7, "vence_en": 60})
    assert relay.recibir_tipo(c, "resultado")["ok"] is True
    assert receptor.marcas == [(7, 60)]
    relay.mandar(c, {"tipo": "webrtc", "id": "w2", "sdp": "v=0", "invitacion": 8})            # sin límite: sin vence_en
    assert relay.recibir_tipo(c, "resultado")["ok"] is True
    relay.mandar(c, {"tipo": "webrtc", "id": "w3", "sdp": "v=0"})                                # la cuenta: sin marca
    assert relay.recibir_tipo(c, "resultado")["ok"] is True
    assert receptor.marcas == [(7, 60), (8, None), (None, None)]


@pytest.mark.parametrize("marca", [{"invitacion": "x"}, {"invitacion": 0}, {"invitacion": -2}, {"invitacion": True},
                                   {"invitacion": 1.5}, {"invitacion": None}, {"invitacion": [3]},
                                   {"invitacion": 7, "vence_en": "60"}, {"invitacion": 7, "vence_en": 0},
                                   {"invitacion": 7, "vence_en": -1}, {"invitacion": 7, "vence_en": True},
                                   {"invitacion": 7, "vence_en": float("inf")}, {"invitacion": 7, "vence_en": None}])
def test_webrtc_con_marca_invalida_se_rechaza_sin_armar_nada(relay, armar, marca):
    receptor = ReceptorWebRTCFalso()
    _armar_con_webrtc(armar, receptor)
    c = relay.control()
    relay.mandar(c, json.dumps({"tipo": "webrtc", "id": "w1", "sdp": "v=0", **marca}))
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": "w1", "ok": False, "error": "oferta inválida"}
    assert receptor.recibidos == []


def test_cortar_y_vigentes_llegan_al_webrtc(relay, armar):
    receptor = ReceptorWebRTCFalso()
    _armar_con_webrtc(armar, receptor)
    c = relay.control()
    relay.mandar(c, {"tipo": "cortar_invitacion", "id": 7})
    relay.mandar(c, {"tipo": "cortar_invitacion", "id": "x"})               # no entero: se descarta
    relay.mandar(c, {"tipo": "cortar_invitacion", "id": True})
    relay.mandar(c, {"tipo": "invitaciones_vigentes", "ids": [3, "x", 4, True, 0, 4.5]})
    assert esperar(lambda: receptor.cortadas == [7] and receptor.conservadas == [{3, 4}])
    relay.mandar(c, {"tipo": "invitaciones_vigentes", "ids": []})            # ninguna vigente: se cierran todas las de invitados
    relay.mandar(c, {"tipo": "invitaciones_vigentes", "ids": "mal"})        # mal formado: no se toca nada
    assert esperar(lambda: receptor.conservadas == [{3, 4}, set()])
    time.sleep(0.2)
    assert receptor.cortadas == [7] and receptor.conservadas == [{3, 4}, set()]


def test_cortar_y_vigentes_no_esperan_a_una_orden_lenta(relay, armar):
    """Un corte (o la lista de vigentes de una reconexión) no queda detrás de un `sintonizar` lento: ni se demora el corte ni
    la lista llega después de la oferta de una invitación nueva, que la cerraría."""
    soltar = threading.Event()

    class RadioLenta(RadioFalsa):
        def sintonizar(self, nombre, oir_aca=True):
            soltar.wait(5)
            super().sintonizar(nombre, oir_aca)
    receptor = ReceptorWebRTCFalso()
    puente = armar(RadioLenta())
    puente.webrtc = receptor
    c = relay.control()
    try:
        relay.mandar(c, {"tipo": "sintonizar", "id": "s1", "estacion": "B"})
        time.sleep(0.2)                                     # el hilo de órdenes ya está dentro del sintonizar
        relay.mandar(c, {"tipo": "cortar_invitacion", "id": 7})
        relay.mandar(c, {"tipo": "invitaciones_vigentes", "ids": [3]})
        assert esperar(lambda: receptor.cortadas == [7] and receptor.conservadas == [{3}])
    finally:
        soltar.set()


def test_cortar_sin_receptor_webrtc_no_rompe_el_control(relay, armar):
    armar()
    c = relay.control()
    relay.mandar(c, {"tipo": "cortar_invitacion", "id": 7})
    relay.mandar(c, {"tipo": "invitaciones_vigentes", "ids": [1]})
    relay.mandar(c, {"tipo": "sintonizar", "id": "s1", "estacion": "B"})
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": "s1", "ok": True}


def test_estado_lleva_invitados(relay, armar):
    receptor = ReceptorWebRTCFalso()
    receptor.por_invitacion = {7: 2}
    _armar_con_webrtc(armar, receptor)
    assert relay.recibir_tipo(relay.control(), "estado")["invitados"] == {"7": 2}


def test_estado_sin_webrtc_lleva_invitados_vacio(relay, armar):
    armar()
    assert relay.recibir_tipo(relay.control(), "estado")["invitados"] == {}


def test_un_cambio_de_invitados_manda_el_estado(relay, armar):
    receptor = ReceptorWebRTCFalso()
    puente = armar(intervalo_publicacion=0.1)
    puente.webrtc = receptor
    c = relay.control()
    assert relay.recibir_tipo(c, "estado")["invitados"] == {}
    receptor.por_invitacion = {7: 1}
    assert relay.recibir_tipo(c, "estado", timeout=2.0)["invitados"] == {"7": 1}
    receptor.por_invitacion = {9: 1}                # cambia quién, no cuántos
    assert relay.recibir_tipo(c, "estado", timeout=2.0)["invitados"] == {"9": 1}


def test_sintonizar_de_invitado_deja_aviso(relay, armar):
    class RadioConAviso(RadioFalsa):
        avisos = []

        def dejar_aviso(self, emisora, texto):
            self.avisos.append((emisora, texto))

    radio = RadioConAviso()
    armar(radio)
    c = relay.control()
    relay.mandar(c, {"tipo": "sintonizar", "id": "s1", "estacion": "B", "invitacion": "Asado del sábado"})
    assert relay.recibir_tipo(c, "resultado") == {"tipo": "resultado", "id": "s1", "ok": True}
    assert radio.avisos == [("B", "Asado del sábado puso B")]
    for malo in ("", "x" * 41, 5, None):          # un nombre que no sirve no hace fallar la orden: solo no hay aviso
        relay.mandar(c, {"tipo": "sintonizar", "id": "s2", "estacion": "A", "invitacion": malo})
        assert relay.recibir_tipo(c, "resultado")["ok"] is True
    relay.mandar(c, {"tipo": "sintonizar", "id": "s3", "estacion": "A"})                  # la cuenta: sin aviso
    assert relay.recibir_tipo(c, "resultado")["ok"] is True
    assert radio.avisos == [("B", "Asado del sábado puso B")]


def test_sintonizar_de_invitado_que_falla_no_deja_aviso(relay, armar):
    class RadioConAviso(RadioFalsa):
        avisos = []

        def dejar_aviso(self, emisora, texto):
            self.avisos.append((emisora, texto))

    radio = RadioConAviso()
    armar(radio)
    c = relay.control()
    relay.mandar(c, {"tipo": "sintonizar", "id": "s1", "estacion": "no existe", "invitacion": "Lucía"})
    assert relay.recibir_tipo(c, "resultado")["ok"] is False
    assert radio.avisos == []


# --- protocolo 4: la agenda compartida (operaciones hacia el sitio, agenda_propia, agenda entera solo si no la tiene) ---

class RadioCompartida(RadioFalsa):
    """Una radio con Spotify publicada: anota lo que el puente le avisa de la agenda compartida."""

    def __init__(self, estaciones=None):
        super().__init__()
        self._propias = estaciones if estaciones is not None else [_rock_spotify()]
        self.rechazadas, self.tomadas = [], []

    def estaciones(self):
        return list(self._propias)

    def operacion_rechazada(self, op, error):
        self.rechazadas.append((op, error))

    def actualizar_propia(self, nombre, agenda):
        self.tomadas.append((nombre, agenda))


def _rock_spotify(*temas):
    from cassette_fm.biblioteca import Pista
    temas = temas or ("a" * 22,)
    return Estacion("Rock", tuple(Pista(ruta=None, duracion=100.0, titulo="T", fuente="spotify",
                                        uri="spotify:track:" + t) for t in temas), fuente="spotify")


def _operacion(op="saltar", **campos):
    return {"op": op, "usuario": None, "emisora": "Rock", **({"en": 5.0} if op == "saltar" else {}), **campos}


def test_operar_manda_la_operacion_con_un_id_y_el_usuario_de_la_cuenta(relay, armar):
    p = armar()
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    p.operar(_operacion())
    p.operar(_operacion(usuario="juan"))                               # sintonizada en una emisora de otro
    propia, ajena = relay.recibir_tipo(c, "operacion"), relay.recibir_tipo(c, "operacion")
    assert (propia["usuario"], propia["emisora"], propia["op"], propia["en"]) == ("ana", "Rock", "saltar", 5.0)
    assert ajena["usuario"] == "juan" and propia["id"] != ajena["id"] and isinstance(propia["id"], str)


def test_operaciones_en_cola_salen_tras_la_bienvenida(relay):
    """Sin conexión la cola guarda hasta 50 (las más nuevas) y salen después de la `hola` y la `bienvenida`."""
    p = PuenteSitio(RadioFalsa(), None, relay.sitio, lambda: CLAVE, False, lambda n: ConfigDJ(), espera=EsperaCorta())
    for i in range(60):
        p.operar(_operacion(en=float(i)))
    p.iniciar()
    try:
        c = relay.control()
        tipos, operaciones = [], []
        while len(operaciones) < 50:
            m = relay.recibir(c)
            tipos.append(m["tipo"])
            if m["tipo"] == "operacion":
                operaciones.append(m)
        assert tipos[0] == "hola" and [o["en"] for o in operaciones] == [float(i) for i in range(10, 60)]
        assert all(o["usuario"] == "ana" for o in operaciones)          # el de la bienvenida
        with pytest.raises(AssertionError):
            relay.recibir_tipo(c, "operacion", timeout=0.3)
    finally:
        p.cerrar()


def test_una_operacion_que_no_salio_porque_se_corto_el_control_sale_en_la_reconexion(relay, armar, monkeypatch):
    p = armar()
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    c.ws.close()
    p.operar(_operacion(en=7.0))
    assert esperar(lambda: len([x for x in relay.conexiones if x.ruta == "/casa/control"]) >= 2)
    assert relay.recibir_tipo(relay.control(), "operacion", timeout=5)["en"] == 7.0


def test_operacion_hecha_rechazada_le_avisa_a_la_radio_con_la_operacion(relay, armar):
    radio = RadioCompartida()
    p = armar(radio)
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    op = _operacion("pedido_encolado", usuario="juan", tema={"uri": "spotify:track:" + "a" * 22}, inicio=9.0)
    p.operar(dict(op))
    enviada = relay.recibir_tipo(c, "operacion")
    relay.mandar(c, {"tipo": "operacion_hecha", "id": enviada["id"], "ok": False, "error": "tope"})
    assert esperar(lambda: radio.rechazadas)
    assert radio.rechazadas == [(op, "tope")]


def test_operacion_hecha_que_salio_bien_o_que_no_es_nuestra_no_avisa_nada(relay, armar):
    radio = RadioCompartida()
    p = armar(radio)
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    p.operar(_operacion())
    enviada = relay.recibir_tipo(c, "operacion")
    relay.mandar(c, {"tipo": "operacion_hecha", "id": "de-otra", "ok": False, "error": "tope"})
    relay.mandar(c, {"tipo": "operacion_hecha", "id": enviada["id"], "ok": True, "pedido": {"id": "p1"}})
    relay.mandar(c, {"tipo": "operacion_hecha", "id": enviada["id"], "ok": False, "error": "tope"})      # ya contestada
    relay.mandar(c, {"tipo": "operacion_hecha", "ok": False})                                            # sin id
    time.sleep(0.3)
    assert radio.rechazadas == []


def test_operacion_hecha_sin_texto_de_error_llega_como_invalida(relay, armar):
    radio = RadioCompartida()
    p = armar(radio)
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    p.operar(_operacion())
    relay.mandar(c, {"tipo": "operacion_hecha", "id": relay.recibir_tipo(c, "operacion")["id"], "ok": False})
    assert esperar(lambda: radio.rechazadas) and radio.rechazadas[0][1] == "invalida"


def test_agenda_propia_llega_al_mensaje_del_servicio(relay, armar):
    recibidos = queue.Queue()
    p = armar(RadioCompartida())
    p.al_mensaje = recibidos.put
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    propia = {"tipo": "agenda_propia", "emisora": "Rock", "agenda": {"version": "v1", "corrimiento": 0.0, "pedidos": []}}
    relay.mandar(c, propia)
    assert recibidos.get(timeout=3) == propia


def test_el_usuario_es_el_de_la_bienvenida(relay, armar):
    p = armar(usuario="local")
    assert p.usuario() == "local"
    relay.recibir_tipo(relay.control(), "estado")
    assert esperar(lambda: p.usuario() == "ana")


def test_manda_la_agenda_entera_de_la_emisora_que_el_sitio_no_tiene(relay, armar):
    relay.bienvenida.update(publica=True, agendas={})
    armar(RadioCompartida(), publica=True)
    agenda = relay.recibir_tipo(relay.control(), "agenda")
    assert agenda["emisora"] == "Rock" and agenda["pedidos"] == []


def test_no_manda_agenda_entera_si_el_sitio_la_tiene(relay, armar):
    """La agenda de una emisora publicada es del sitio: si ya tiene una, ni un pedido local nuevo la reemplaza."""
    relay.bienvenida.update(publica=True, agendas={"Rock": "la-del-sitio"})
    radio = RadioCompartida()
    armar(radio, publica=True, intervalo_publicacion=0.05)
    c = relay.control()
    assert relay.recibir_tipo(c, "cadena")["emisoras"][0]["nombre"] == "Rock"
    time.sleep(0.4)
    assert "agenda" not in _tipos_pendientes(c)


def test_una_emisora_mp3_sin_agenda_en_el_sitio_manda_la_suya_vacia(relay, armar):
    relay.bienvenida.update(publica=True, piezas=True, agendas={})
    radio = RadioFalsa()
    radio.estaciones = lambda: [_rock_mp3("a", "b")]
    armar(radio, publica=True, secreto=b"s" * 32)
    agenda = relay.recibir_tipo(relay.control(), "agenda")
    assert (agenda["emisora"], agenda["pedidos"]) == ("Rock", [])


def test_la_agenda_de_una_emisora_nueva_sale_una_sola_vez(relay, armar):
    relay.bienvenida.update(publica=True, agendas={"Rock": "v"})
    estaciones = [_rock_spotify()]
    radio = RadioCompartida(estaciones)
    armar(radio, publica=True, intervalo_publicacion=0.05, entre_cadenas=0.1)
    c = relay.control()
    relay.recibir_tipo(c, "cadena")
    jazz = Estacion("Jazz", estaciones[0].pistas, fuente="spotify")
    estaciones.append(jazz)
    assert relay.recibir_tipo(c, "agenda", timeout=5)["emisora"] == "Jazz"
    jazz2 = Estacion("Jazz", estaciones[0].pistas, fuente="spotify", corrimiento=40.0)
    estaciones[1] = jazz2                                    # cambia lo local: el sitio ya la tiene
    time.sleep(0.4)
    assert "agenda" not in _tipos_pendientes(c)


# --- las agendas propias llegan en la bienvenida ---

def _agenda_propia(version="v7", corrimiento=3.0):
    return {"version": version, "corrimiento": corrimiento, "pedidos": [
        {"id": "p1", "inicio": 50.0, "de": "juan", "tema": {"uri": "spotify:track:" + "b" * 22}}]}


def test_la_bienvenida_trae_las_agendas_propias_y_la_pc_que_publica_las_toma_sin_pedirlas(relay, armar):
    relay.bienvenida.update(publica=True, agendas={"Rock": "v7"},
                            agendas_propias={"Rock": _agenda_propia(), "Carpeta": _agenda_propia("c1", 9.0)})
    radio = RadioCompartida()
    armar(radio, publica=True)
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    assert esperar(lambda: len(radio.tomadas) == 2)
    assert dict(radio.tomadas) == {"Rock": _agenda_propia(), "Carpeta": _agenda_propia("c1", 9.0)}
    assert "pedir_emisora" not in _tipos_pendientes(c)


def test_las_agendas_propias_se_toman_en_el_hilo_del_control_antes_de_atender_nada_mas(relay, armar):
    hilos = []

    class Radio(RadioCompartida):
        def actualizar_propia(self, nombre, agenda):
            hilos.append(threading.current_thread().name)
            super().actualizar_propia(nombre, agenda)
    relay.bienvenida.update(publica=True, agendas={"Rock": "v7"}, agendas_propias={"Rock": _agenda_propia()})
    radio = Radio()
    armar(radio, publica=True)
    assert esperar(lambda: radio.tomadas) and hilos == ["sitio-control"]


def test_una_pc_que_no_publica_no_toma_agendas_propias(relay, armar):
    relay.bienvenida.update(publica=False, agendas={"Rock": "v7"}, agendas_propias={"Rock": _agenda_propia()})
    radio = RadioCompartida()
    armar(radio, publica=False)
    relay.recibir_tipo(relay.control(), "estado")
    time.sleep(0.3)
    assert radio.tomadas == []


def test_las_agendas_propias_de_emisoras_mp3_tambien_se_toman(relay, armar):
    relay.bienvenida.update(publica=True, piezas=True, agendas={"Rock": "m1"},
                            agendas_propias={"Rock": {"version": "m1", "corrimiento": 12.0, "pedidos": []}})
    radio = RadioCompartida([_rock_mp3("a")])
    armar(radio, publica=True, secreto=b"s" * 32)
    assert esperar(lambda: radio.tomadas) and radio.tomadas[0][0] == "Rock" and radio.tomadas[0][1]["corrimiento"] == 12.0


def test_cada_bienvenida_vuelve_a_tomar_la_agenda_aunque_la_version_sea_la_misma(relay, armar):
    """Mientras el control estuvo caído la agenda local pudo cambiar (un salto solo local): el sitio manda, así que la PC toma
    la de la bienvenida aunque no haya cambiado de versión (`actualizar_propia` no hace nada si coincide con lo que tiene)."""
    relay.bienvenida.update(publica=True, agendas={"Rock": "v7"}, agendas_propias={"Rock": _agenda_propia()})
    radio = RadioCompartida()
    armar(radio, publica=True)
    c = relay.control()
    assert esperar(lambda: radio.tomadas)
    c.ws.close()                                              # reconecta y el sitio sigue en v7
    assert esperar(lambda: len([x for x in relay.conexiones if x.ruta == "/casa/control"]) >= 2)
    relay.recibir_tipo(relay.control(), "estado")
    assert esperar(lambda: len(radio.tomadas) == 2) and radio.tomadas[-1][1]["version"] == "v7"
    relay.bienvenida["agendas_propias"] = {"Rock": _agenda_propia("v8", 4.0)}      # y una versión nueva también
    relay.control().ws.close()
    assert esperar(lambda: len(radio.tomadas) == 3) and radio.tomadas[-1][1]["version"] == "v8"


def test_agenda_propia_de_la_version_ya_aplicada_no_llega_de_nuevo_y_una_nueva_si(relay, armar):
    recibidos = queue.Queue()
    relay.bienvenida.update(publica=True, agendas={"Rock": "v7"}, agendas_propias={"Rock": _agenda_propia()})
    radio = RadioCompartida()
    p = armar(radio, publica=True)
    p.al_mensaje = recibidos.put
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    assert esperar(lambda: radio.tomadas)
    vieja = {"tipo": "agenda_propia", "emisora": "Rock", "agenda": _agenda_propia("v7")}
    nueva = {"tipo": "agenda_propia", "emisora": "Rock", "agenda": _agenda_propia("v8", 6.0)}
    relay.mandar(c, vieja)
    relay.mandar(c, nueva)
    assert recibidos.get(timeout=3) == nueva                  # la v7 ya estaba aplicada: no se entregó
    assert recibidos.empty()


def test_agenda_propia_de_una_conexion_que_ya_se_cayo_no_se_entrega(relay, armar):
    recibidos = queue.Queue()
    p = armar(RadioCompartida(), publica=True)
    p.al_mensaje = recibidos.put
    relay.recibir_tipo(relay.control(), "estado")
    vieja = object()                                          # el socket de una conexión anterior
    p._ordenes.put((vieja, {"tipo": "agenda_propia", "emisora": "Rock", "agenda": _agenda_propia("v1")}, 1))
    p._ordenes.put((p._ws, {"tipo": "agenda_propia", "emisora": "Rock", "agenda": _agenda_propia("v2")}, 2))
    assert recibidos.get(timeout=3)["agenda"]["version"] == "v2" and recibidos.empty()


# --- operaciones viejas, relojes y agenda entera en el reloj del sitio ---

def test_las_operaciones_que_esperaron_mas_de_25_segundos_sin_conexion_se_descartan(relay, caplog):
    caplog.set_level(logging.DEBUG, logger="cassette_fm")
    adelanto = [0.0]
    p = PuenteSitio(RadioFalsa(), None, relay.sitio, lambda: CLAVE, False, lambda n: ConfigDJ(), espera=EsperaCorta(),
                    reloj=lambda: time.monotonic() + adelanto[0])
    p.operar(_operacion(en=1.0))
    adelanto[0] = 26.0
    p.operar(_operacion(en=2.0))                       # esta espera 0 s: sale
    adelanto[0] = 30.0
    p.operar(_operacion(en=3.0))
    p.iniciar()
    try:
        c = relay.control()
        assert relay.recibir_tipo(c, "operacion")["en"] == 2.0
        assert relay.recibir_tipo(c, "operacion")["en"] == 3.0
        with pytest.raises(AssertionError):
            relay.recibir_tipo(c, "operacion", timeout=0.3)
    finally:
        p.cerrar()
    assert "se descarta la operación 'saltar'" in caplog.text


def test_la_agenda_entera_de_la_migracion_va_en_el_reloj_del_sitio(relay, armar):
    from cassette_fm.biblioteca import Pedido
    relay.bienvenida.update(publica=True, agendas={}, hora=time.time() + 40.0)
    base = _rock_spotify()
    pedido = Pedido(base.pistas[0], 1000.0)
    radio = RadioCompartida([replace(base, corrimiento=12.0, pedidos=(pedido,))])
    armar(radio, publica=True)
    agenda = relay.recibir_tipo(relay.control(), "agenda")
    assert agenda["corrimiento"] == pytest.approx(52.0, abs=1.0)
    assert agenda["pedidos"][0]["inicio"] == pytest.approx(1040.0, abs=1.0)
    from cassette_fm.publicacion import version
    assert agenda["version"] == version({"corrimiento": agenda["corrimiento"], "pedidos": agenda["pedidos"]})


def test_la_cadena_del_puente_se_rearma_si_cambia_aceptar_peticiones():
    p = PuenteSitio(RadioFalsa(), None, "https://x.test", lambda: CLAVE, True, lambda n: ConfigDJ())
    abierta = _rock_spotify()
    cerrada = Estacion("Rock", abierta.pistas, fuente="spotify", peticiones=False)
    assert p._cadena([abierta])["emisoras"][0]["peticiones"] is True
    assert p._cadena([cerrada])["emisoras"][0]["peticiones"] is False


def test_la_cadena_del_puente_lleva_la_zona_y_se_rearma_si_cambia():
    p = PuenteSitio(RadioFalsa(), None, "https://x.test", lambda: CLAVE, True, lambda n: ConfigDJ())
    rock = _rock_spotify()
    assert p._cadena([rock])["emisoras"][0]["dj"]["zona"] is None           # sin dato
    zona = ["America/Argentina/Buenos_Aires"]
    p.zona = lambda: zona[0]
    assert p._cadena([rock])["emisoras"][0]["dj"]["zona"] == "America/Argentina/Buenos_Aires"
    assert p._cadena([rock]) is p._cadena([rock])
    zona[0] = "Europe/Madrid"
    assert p._cadena([rock])["emisoras"][0]["dj"]["zona"] == "Europe/Madrid"


def test_la_cadena_del_puente_lleva_el_dj_y_la_ubicacion_y_se_rearma_si_cambian():
    dj = {"personalidad": "cálido"}
    p = PuenteSitio(RadioFalsa(), None, "https://x.test", lambda: CLAVE, True, lambda n: ConfigDJ(**dj))
    rock = _rock_spotify()
    assert p._cadena([rock])["emisoras"][0]["dj"]["ubicacion"] is None
    ubicacion = [None]
    p.ubicacion = lambda: ubicacion[0]
    ubicacion[0] = (-34.6037, -58.3816)
    assert p._cadena([rock])["emisoras"][0]["dj"]["ubicacion"] == {"lat": -34.6, "lon": -58.4}
    assert p._cadena([rock]) is p._cadena([rock])
    dj["personalidad"] = "serio"
    assert p._cadena([rock])["emisoras"][0]["dj"]["personalidad"] == "serio"
    assert p._cadena([rock]) is p._cadena([rock])


def test_el_dj_de_la_propia_es_el_de_la_ultima_cadena_que_el_sitio_acepto(relay, armar):
    """El dueño arma su plan con el `dj` que tiene el sitio (el de los oyentes), no con su config local: si cambió y todavía no
    se republicó, su plan sigue igual al de los demás."""
    from cassette_fm.biblioteca import Pista
    relay.bienvenida["publica"] = True
    dj = {"personalidad": "cálido"}
    radio = RadioFalsa()
    tema = Pista(ruta=None, duracion=100.0, titulo="T", fuente="spotify", uri="spotify:track:" + "a" * 22)
    radio.estaciones = lambda: [Estacion("Rock", (tema,), fuente="spotify")]
    p = armar(radio, publica=True, dj_de=lambda n: ConfigDJ(**dj))
    assert p.dj_enviado("Rock") is None                      # todavía no se publicó nada
    relay.recibir_tipo(relay.control(), "cadena")
    assert esperar(lambda: p.dj_enviado("Rock") is not None)
    enviado = p.dj_enviado("Rock")
    assert enviado["personalidad"] == "cálido"
    dj["personalidad"] = "serio"                             # cambia la config local sin republicar
    assert p.dj_enviado("Rock") == enviado
    assert p.dj_enviado("Otra") is None


# --- voces compartidas (reservar_corte, subir_voz, voz_lista, soltar_corte y el empuje voz) ---

CORTE = "a1" * 8


def _en_hilo(funcion, *args, **kw):
    resultado = {}

    def correr():
        try:
            resultado["r"] = funcion(*args, **kw)
        except Exception as e:
            resultado["e"] = e

    hilo = threading.Thread(target=correr, daemon=True)
    hilo.start()
    return hilo, resultado


def test_reservar_corte_ida_y_vuelta(relay, armar):
    p = armar()
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    hilo, resultado = _en_hilo(p.reservar_corte, "juan", "Rock", CORTE, 1234.5)
    pedido = relay.recibir_tipo(c, "reservar_corte")
    assert pedido["usuario"] == "juan" and pedido["emisora"] == "Rock" and isinstance(pedido["id"], str)
    assert pedido["corte"] == {"id": CORTE, "inicio_tema": 1234.5}            # sin `extra` si no lo es
    relay.mandar(c, {"tipo": "corte_reservado", "id": pedido["id"], "ok": True, "recientes": ["a"], "vence": 1300.0})
    hilo.join(3)
    assert resultado["r"]["ok"] is True and resultado["r"]["recientes"] == ["a"] and resultado["r"]["vence"] == 1300.0


def test_reservar_corte_extra_lleva_extra_true(relay, armar):
    p = armar()
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    _en_hilo(p.reservar_corte, "ana", "Rock", CORTE, 10.0, extra=True)
    assert relay.recibir_tipo(c, "reservar_corte")["corte"] == {"id": CORTE, "inicio_tema": 10.0, "extra": True}


def test_reservar_corte_rechazado_devuelve_el_estado(relay, armar):
    p = armar()
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    hilo, resultado = _en_hilo(p.reservar_corte, "juan", "Rock", CORTE, 10.0)
    pedido = relay.recibir_tipo(c, "reservar_corte")
    relay.mandar(c, {"tipo": "corte_reservado", "id": pedido["id"], "ok": False, "estado": "ocupado", "hasta": 99.0})
    hilo.join(3)
    assert resultado["r"] == {"tipo": "corte_reservado", "id": pedido["id"], "ok": False, "estado": "ocupado",
                              "hasta": 99.0}


def test_subir_voz_pide_el_link_con_el_tamano(relay, armar):
    p = armar()
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    hilo, resultado = _en_hilo(p.subir_voz, "juan", "Rock", CORTE, 4321)
    pedido = relay.recibir_tipo(c, "subir_voz")
    assert (pedido["usuario"], pedido["emisora"], pedido["corte"], pedido["tamano"]) == ("juan", "Rock", CORTE, 4321)
    relay.mandar(c, {"tipo": "voz_subida", "id": pedido["id"], "ok": True,
                     "subida": {"url": "http://x/y", "encabezados": {"Content-Length": "4321"}}})
    hilo.join(3)
    assert resultado["r"]["subida"]["encabezados"] == {"Content-Length": "4321"}


def test_voz_lista_manda_los_campos_y_espera_voz_registrada(relay, armar):
    p = armar()
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    hilo, resultado = _en_hilo(p.voz_lista, "juan", "Rock", CORTE, 1000.0, 7.5, ["uno", "dos"])
    pedido = relay.recibir_tipo(c, "voz_lista")
    assert {k: pedido[k] for k in ("usuario", "emisora", "corte", "inicio_voz", "duracion", "usados")} == {
        "usuario": "juan", "emisora": "Rock", "corte": CORTE, "inicio_voz": 1000.0, "duracion": 7.5,
        "usados": ["uno", "dos"]}
    relay.mandar(c, {"tipo": "voz_registrada", "id": pedido["id"], "ok": True, "estado": "ok"})
    hilo.join(3)
    assert resultado["r"]["estado"] == "ok"


def test_pedir_voces_ida_y_vuelta(relay, armar):
    p = armar()
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    hilo, resultado = _en_hilo(p.pedir_voces, "ana", "Rock")
    pedido = relay.recibir_tipo(c, "pedir_voces")
    assert (pedido["usuario"], pedido["emisora"], isinstance(pedido["id"], str)) == ("ana", "Rock", True)
    voz = {"corte": CORTE, "inicio_tema": 10.0, "inicio_voz": 11.0, "duracion": 5.0, "destino": "x", "url": "http://x/y"}
    relay.mandar(c, {"tipo": "voces", "id": pedido["id"], "ok": True, "estado": "ok", "voces": [voz]})
    hilo.join(3)
    assert resultado["r"]["voces"] == [voz]


def test_soltar_corte_manda_y_no_espera(relay, armar):
    p = armar()
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    p.soltar_corte("juan", "Rock", CORTE)
    m = relay.recibir_tipo(c, "soltar_corte")
    assert (m["usuario"], m["emisora"], m["corte"]) == ("juan", "Rock", CORTE) and "id" not in m


def test_soltar_corte_sin_control_no_falla(relay):
    p = PuenteSitio(RadioFalsa(), None, relay.sitio, lambda: CLAVE, False, lambda n: ConfigDJ())     # sin iniciar
    p.soltar_corte("juan", "Rock", CORTE)                         # no hay a quién soltárselo: el sitio ya lo suelta solo
    with pytest.raises(SinSitio):
        p.reservar_corte("juan", "Rock", CORTE, 10.0)


def test_el_empuje_voz_llega_a_al_mensaje(relay, armar):
    recibidos = []
    p = armar()
    p.al_mensaje = recibidos.append
    c = relay.control()
    relay.recibir_tipo(c, "estado")
    voz = {"tipo": "voz", "usuario": "juan", "emisora": "Rock", "corte": CORTE, "inicio_tema": 10.0,
           "inicio_voz": 11.0, "duracion": 5.0, "destino": "spotify:track:1", "url": "http://x/y"}
    relay.mandar(c, voz)
    assert esperar(lambda: voz in recibidos)


def test_al_conexion_avisa_cuando_se_corta_y_cuando_vuelve(relay, armar):
    avisos = []
    p = armar()
    relay.control()
    assert esperar(p.conectado)
    p.al_conexion = avisos.append
    p.reconectar()
    assert esperar(lambda: avisos[-2:] == [False, True])
    assert p.conectado()


# --- webrtc: los bytes que pasan por TURN (protocolo 5) ---

def test_manda_turn_bytes_cada_intervalo_y_solo_si_es_mayor_que_cero(relay, armar):
    receptor = ReceptorWebRTCFalso()
    receptor.turn = [0, 1234, 0, 5678]
    puente = armar(intervalo_turn=0.2)
    puente.webrtc = receptor
    c = relay.control()
    assert relay.recibir_tipo(c, "turn_bytes", timeout=3) == {"tipo": "turn_bytes", "bytes": 1234}
    assert relay.recibir_tipo(c, "turn_bytes", timeout=3) == {"tipo": "turn_bytes", "bytes": 5678}
    assert esperar(lambda: receptor.lecturas >= 5)          # siguió leyendo, y los 0 no se mandaron
    with pytest.raises(AssertionError):
        relay.recibir_tipo(c, "turn_bytes", timeout=0.5)


def test_turn_bytes_se_acota_a_cien_millones(relay, armar):
    receptor = ReceptorWebRTCFalso()
    receptor.turn = [250_000_000]
    puente = armar(intervalo_turn=0.2)
    puente.webrtc = receptor
    c = relay.control()
    assert relay.recibir_tipo(c, "turn_bytes", timeout=3) == {"tipo": "turn_bytes", "bytes": 100_000_000}


def test_turn_bytes_de_mas_de_cien_millones_no_pierde_el_resto(relay, armar):
    receptor = ReceptorWebRTCFalso()
    receptor.turn = [250_000_000]
    puente = armar(intervalo_turn=0.2)
    puente.webrtc = receptor
    c = relay.control()
    enviados = [relay.recibir_tipo(c, "turn_bytes", timeout=3)["bytes"] for _ in range(3)]
    assert enviados == [100_000_000, 100_000_000, 50_000_000]       # el resto sale en los informes que siguen


def test_sin_receptor_webrtc_no_manda_turn_bytes(relay, armar):
    armar(intervalo_turn=0.1)                              # el servicio no conectó ningún receptor
    c = relay.control()
    with pytest.raises(AssertionError):
        relay.recibir_tipo(c, "turn_bytes", timeout=0.6)


def test_sin_aiortc_no_lee_ni_manda_turn_bytes(relay, armar):
    receptor = ReceptorWebRTCFalso(disponible=False)
    receptor.turn = [999]
    puente = armar(intervalo_turn=0.1)
    puente.webrtc = receptor
    c = relay.control()
    with pytest.raises(AssertionError):
        relay.recibir_tipo(c, "turn_bytes", timeout=0.6)
    assert receptor.lecturas == 0


def test_un_receptor_que_falla_al_leer_no_corta_el_control(relay, armar):
    receptor = ReceptorWebRTCFalso()
    receptor.turn = RuntimeError("boom")
    puente = armar(intervalo_turn=0.1)
    puente.webrtc = receptor
    c = relay.control()
    assert esperar(lambda: receptor.lecturas >= 3)
    receptor.turn = [77]
    assert relay.recibir_tipo(c, "turn_bytes", timeout=3) == {"tipo": "turn_bytes", "bytes": 77}
