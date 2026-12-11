import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from cassette_fm.api import crear_servidor
from cassette_fm.mpv import ErrorMpv
from cassette_fm.audio_router import AudioRouterError
from cassette_fm.radio import BusInactivo, DJInactivo, RadioApagada, EstacionInexistente, SinEstaciones


class RadioFalsa:
    def __init__(self):
        self.llamadas = []
        self.error = None

    def _hacer(self, nombre, *args, **kw):
        self.llamadas.append((nombre, args, kw))
        if self.error:
            raise self.error
        return None

    def estado(self):
        return {"encendida": True, "estacion": "A", "pista": "t", "volumen": 70,
                "estaciones": ["A", "B"]}

    def estaciones(self):
        return [SimpleNamespace(nombre="A", pistas=(1, 2), fuente="spotify"),
                SimpleNamespace(nombre="B", pistas=(1,), fuente="carpeta")]

    def dj_estado(self):
        return {"activo": True, "hablando": False, "desfase_segundos": 0.4, "intervenciones": []}

    def dj_probar(self, audio=None, en_segundos=20.0):
        self._hacer("dj_probar", audio=audio, en_segundos=en_segundos)
        return {"estacion": "A", "inicio": 1.0, "duracion": 8.0, "pista_destino": "/m/t.mp3", "en_segundos": 20.0}

    def dj_modo(self, nuevo=None):
        self._hacer("dj_modo", nuevo=nuevo)
        return {"modo": nuevo or "plantillas", **({"llm": "ok"} if nuevo == "llm" else {})}

    def dj_pedir(self, en_segundos=20.0):
        self._hacer("dj_pedir", en_segundos=en_segundos)
        return {"id": "x", "estacion": "A", "inicio": 1.0, "en_segundos": en_segundos, "tema": "Artista - Tema"}

    def dj_limpiar(self, estacion=None):
        self._hacer("dj_limpiar", estacion=estacion)
        return {"estacion": estacion, "intervenciones": 3, "clips": 3, "conservadas": 0, "pedido_cancelado": True}

    def sintonizar(self, nombre): self._hacer("sintonizar", nombre)
    def siguiente(self): self._hacer("siguiente")
    def anterior(self): self._hacer("anterior")
    def saltar(self): self._hacer("saltar")
    def encender(self): self._hacer("encender")
    def apagar(self): self._hacer("apagar")
    def silenciar(self): self._hacer("silenciar")
    def alternar(self): self._hacer("alternar")
    def rescan(self): self._hacer("rescan")

    def monitor(self, activo):
        self._hacer("monitor", activo)
        return activo

    def mutear_locutor(self, muteado):
        self._hacer("mutear_locutor", muteado)
        return muteado

    def volumen(self, valor=None, delta=None):
        self._hacer("volumen", valor=valor, delta=delta)
        return 0


@pytest.fixture
def servidor():
    radio = RadioFalsa()
    srv = crear_servidor(radio, "127.0.0.1", 0, emisoras=Path("/home/x/.config/cassette-fm/estaciones.json"))
    hilo = threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.02), daemon=True)
    hilo.start()
    srv.base = f"http://127.0.0.1:{srv.server_address[1]}"
    srv.radio = radio
    yield srv
    srv.shutdown()
    srv.server_close()


def pedir(srv, metodo, ruta, cuerpo=None, crudo=None):
    datos = crudo if crudo is not None else (
        json.dumps(cuerpo, ensure_ascii=False).encode() if cuerpo is not None else None)
    req = urllib.request.Request(srv.base + ruta, data=datos, method=metodo,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            assert r.headers["Content-Type"] == "application/json; charset=utf-8"
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_get_estado(servidor):
    codigo, cuerpo = pedir(servidor, "GET", "/estado")
    assert codigo == 200 and cuerpo == servidor.radio.estado()


def test_get_estaciones(servidor):
    assert pedir(servidor, "GET", "/estaciones") == (
        200, [{"nombre": "A", "pistas": 2}, {"nombre": "B", "pistas": 1}])


def test_post_sintonizar_con_espacios_y_acentos(servidor):
    codigo, _ = pedir(servidor, "POST", "/sintonizar", {"estacion": "Música Ñandú 2000"})
    assert codigo == 200
    assert servidor.radio.llamadas == [("sintonizar", ("Música Ñandú 2000",), {})]


@pytest.mark.parametrize("ruta", ["siguiente", "anterior", "saltar", "encender", "alternar", "silenciar", "rescan"])
def test_post_acciones_simples(servidor, ruta):
    codigo, cuerpo = pedir(servidor, "POST", f"/{ruta}")
    assert codigo == 200 and cuerpo["estacion"] == "A"
    assert servidor.radio.llamadas == [(ruta, (), {})]


def test_volumen_valor_y_delta(servidor):
    pedir(servidor, "POST", "/volumen", {"valor": 40})
    pedir(servidor, "POST", "/volumen", {"delta": -5})
    assert servidor.radio.llamadas == [("volumen", (), {"valor": 40, "delta": None}),
                                       ("volumen", (), {"valor": None, "delta": -5})]


def test_volumen_sin_campos_400(servidor):
    assert pedir(servidor, "POST", "/volumen", {})[0] == 400


def test_estacion_inexistente_404(servidor):
    servidor.radio.error = EstacionInexistente("la estación 'x' no existe")
    codigo, cuerpo = pedir(servidor, "POST", "/sintonizar", {"estacion": "x"})
    assert codigo == 404 and "no existe" in cuerpo["error"]


def test_json_invalido_400(servidor):
    codigo, cuerpo = pedir(servidor, "POST", "/sintonizar", crudo=b"{no es json")
    assert codigo == 400 and "error" in cuerpo


def test_sintonizar_sin_campo_400(servidor):
    assert pedir(servidor, "POST", "/sintonizar", {"otra": 1})[0] == 400


def test_sin_estaciones_409_nombra_el_archivo_de_emisoras(servidor):
    servidor.radio.error = SinEstaciones("no hay estaciones")
    codigo, cuerpo = pedir(servidor, "POST", "/encender")
    assert codigo == 409 and "/home/x/.config/cassette-fm/estaciones.json" in cuerpo["error"]


def test_rescan_con_config_rota_es_400(servidor):
    from cassette_fm.config import ErrorConfig
    servidor.radio.error = ErrorConfig("x/estaciones.json: línea 3, columna 1: Expecting value")
    codigo, cuerpo = pedir(servidor, "POST", "/rescan")
    assert codigo == 400 and "línea 3" in cuerpo["error"]


def test_ruta_desconocida_404(servidor):
    assert pedir(servidor, "GET", "/nada")[0] == 404
    assert pedir(servidor, "POST", "/nada")[0] == 404


def test_error_de_mpv_503(servidor):
    servidor.radio.error = ErrorMpv("mpv no respondió a 'loadfile'")
    codigo, cuerpo = pedir(servidor, "POST", "/siguiente")
    assert codigo == 503 and "mpv" in cuerpo["error"]


@pytest.mark.parametrize("cuerpo", [{"valor": "x", "delta": 5}, {"delta": "5"}, {"valor": 1.5}])
def test_volumen_con_tipos_invalidos_400(servidor, cuerpo):
    assert pedir(servidor, "POST", "/volumen", cuerpo)[0] == 400
    assert servidor.radio.llamadas == []


def test_error_inesperado_500_y_se_loguea(servidor, caplog):
    servidor.radio.error = RuntimeError("explotó")
    codigo, cuerpo = pedir(servidor, "POST", "/siguiente")
    assert codigo == 500 and "error" in cuerpo
    assert "explotó" in caplog.text


def test_get_dj(servidor):
    assert pedir(servidor, "GET", "/dj") == (200, servidor.radio.dj_estado())


def test_post_dj_probar_pasa_audio_y_en_segundos(servidor):
    codigo, cuerpo = pedir(servidor, "POST", "/dj/probar", {"audio": "/tmp/x.wav", "en_segundos": 30})
    assert codigo == 200 and cuerpo["pista_destino"] == "/m/t.mp3"
    (llamada,) = servidor.radio.llamadas
    assert llamada[0] == "dj_probar"
    assert str(llamada[2]["audio"]) == "/tmp/x.wav" and llamada[2]["en_segundos"] == 30.0


def test_post_dj_probar_sin_cuerpo_usa_los_valores_por_defecto(servidor):
    assert pedir(servidor, "POST", "/dj/probar")[0] == 200
    assert servidor.radio.llamadas[0][2] == {"audio": None, "en_segundos": 20.0}


def test_dj_inactivo_409(servidor):
    servidor.radio.error = DJInactivo("apagado")
    codigo, cuerpo = pedir(servidor, "POST", "/dj/probar")
    assert codigo == 409 and "activo = true" in cuerpo["error"] and "[dj]" in cuerpo["error"]


def test_radio_apagada_409(servidor):
    servidor.radio.error = RadioApagada("apagada")
    codigo, cuerpo = pedir(servidor, "POST", "/dj/probar")
    assert codigo == 409 and "encendé la radio" in cuerpo["error"]


def test_dj_probar_valueerror_400(servidor):
    servidor.radio.error = ValueError("el clip dura 20.0 s y el máximo es 15 s")
    codigo, cuerpo = pedir(servidor, "POST", "/dj/probar")
    assert codigo == 400 and "el clip dura 20.0 s" in cuerpo["error"]


@pytest.mark.parametrize("cuerpo", [{"en_segundos": "x"}, {"audio": 5}, {"en_segundos": True}])
def test_dj_probar_tipos_invalidos_400(servidor, cuerpo):
    assert pedir(servidor, "POST", "/dj/probar", cuerpo)[0] == 400
    assert servidor.radio.llamadas == []


def test_post_dj_pedir_pasa_en_segundos(servidor):
    codigo, cuerpo = pedir(servidor, "POST", "/dj/pedir", {"en_segundos": 45})
    assert codigo == 200 and cuerpo["id"] == "x" and cuerpo["en_segundos"] == 45.0
    assert servidor.radio.llamadas == [("dj_pedir", (), {"en_segundos": 45.0})]


def test_post_dj_pedir_sin_cuerpo_usa_el_valor_por_defecto(servidor):
    assert pedir(servidor, "POST", "/dj/pedir")[0] == 200
    assert servidor.radio.llamadas[0][2] == {"en_segundos": 20.0}


def test_post_dj_pedir_dj_inactivo_409_menciona_la_url(servidor):
    servidor.radio.error = DJInactivo("sin planificador")
    codigo, cuerpo = pedir(servidor, "POST", "/dj/pedir")
    assert codigo == 409 and "url" in cuerpo["error"] and "[dj]" in cuerpo["error"]


def test_post_dj_pedir_radio_apagada_409(servidor):
    servidor.radio.error = RadioApagada("apagada")
    assert pedir(servidor, "POST", "/dj/pedir")[0] == 409


def test_post_dj_pedir_valueerror_400(servidor):
    servidor.radio.error = ValueError("ya hay un pedido en curso")
    codigo, cuerpo = pedir(servidor, "POST", "/dj/pedir")
    assert codigo == 400 and "en curso" in cuerpo["error"]


@pytest.mark.parametrize("cuerpo", [{"en_segundos": "x"}, {"en_segundos": True}, {"en_segundos": -1},
                                    {"en_segundos": None}])
def test_post_dj_pedir_tipos_invalidos_400(servidor, cuerpo):
    assert pedir(servidor, "POST", "/dj/pedir", cuerpo)[0] == 400
    assert servidor.radio.llamadas == []


def test_post_dj_limpiar_todas(servidor):
    codigo, cuerpo = pedir(servidor, "POST", "/dj/limpiar")
    assert codigo == 200 and cuerpo["intervenciones"] == 3 and cuerpo["pedido_cancelado"] is True
    assert servidor.radio.llamadas == [("dj_limpiar", (), {"estacion": None})]


def test_post_dj_limpiar_una_emisora(servidor):
    assert pedir(servidor, "POST", "/dj/limpiar", {"estacion": "A"})[0] == 200
    assert servidor.radio.llamadas == [("dj_limpiar", (), {"estacion": "A"})]


@pytest.mark.parametrize("cuerpo", [{"estacion": 3}, {"estacion": ""}, {"estacion": True}])
def test_post_dj_limpiar_tipos_invalidos_400(servidor, cuerpo):
    assert pedir(servidor, "POST", "/dj/limpiar", cuerpo)[0] == 400
    assert servidor.radio.llamadas == []


def test_post_dj_limpiar_emisora_inexistente_404(servidor):
    servidor.radio.error = EstacionInexistente("la estación 'X' no existe")
    codigo, cuerpo = pedir(servidor, "POST", "/dj/limpiar", {"estacion": "X"})
    assert codigo == 404 and "no existe" in cuerpo["error"]


def test_post_dj_limpiar_dj_apagado_409(servidor):
    servidor.radio.error = DJInactivo("apagado")
    assert pedir(servidor, "POST", "/dj/limpiar")[0] == 409


def test_get_dj_modo(servidor):
    assert pedir(servidor, "GET", "/dj/modo") == (200, {"modo": "plantillas"})
    assert servidor.radio.llamadas == [("dj_modo", (), {"nuevo": None})]


def test_post_dj_modo_pasa_el_modo(servidor):
    assert pedir(servidor, "POST", "/dj/modo", {"modo": "llm"}) == (200, {"modo": "llm", "llm": "ok"})
    assert pedir(servidor, "POST", "/dj/modo", {"modo": "plantillas"}) == (200, {"modo": "plantillas"})
    assert [l[2]["nuevo"] for l in servidor.radio.llamadas] == ["llm", "plantillas"]


def test_post_dj_modo_apagado(servidor):
    assert pedir(servidor, "POST", "/dj/modo", {"modo": "apagado"}) == (200, {"modo": "apagado"})
    assert servidor.radio.llamadas[-1][2]["nuevo"] == "apagado"


def test_dj_modo_inactivo_409(servidor):
    servidor.radio.error = DJInactivo("sin planificador")
    for metodo, cuerpo in (("GET", None), ("POST", {"modo": "llm"})):
        codigo, resp = pedir(servidor, metodo, "/dj/modo", cuerpo)
        assert codigo == 409 and "url" in resp["error"]


def test_dj_modo_valueerror_400(servidor):
    servidor.radio.error = ValueError("el servicio DJ no responde en http://x")
    for metodo, cuerpo in (("GET", None), ("POST", {"modo": "llm"})):
        codigo, resp = pedir(servidor, metodo, "/dj/modo", cuerpo)
        assert codigo == 400 and "no responde" in resp["error"]


@pytest.mark.parametrize("cuerpo", [{}, {"modo": "otro"}, {"modo": 3}, {"modo": None}])
def test_post_dj_modo_invalido_400(servidor, cuerpo):
    assert pedir(servidor, "POST", "/dj/modo", cuerpo)[0] == 400
    assert servidor.radio.llamadas == []


def test_post_monitor_prende_y_apaga(servidor):
    assert pedir(servidor, "POST", "/monitor", {"activo": True})[0] == 200
    assert pedir(servidor, "POST", "/monitor", {"activo": False})[0] == 200
    assert [l[1] for l in servidor.radio.llamadas] == [(True,), (False,)]


@pytest.mark.parametrize("cuerpo", [{}, {"activo": "si"}, {"activo": 1}, {"activo": None}])
def test_post_monitor_invalido_400(servidor, cuerpo):
    assert pedir(servidor, "POST", "/monitor", cuerpo)[0] == 400
    assert servidor.radio.llamadas == []


def test_post_locutor_mutea_y_desmutea(servidor):
    assert pedir(servidor, "POST", "/locutor", {"muteado": True})[0] == 200
    assert pedir(servidor, "POST", "/locutor", {"muteado": False})[0] == 200
    assert servidor.radio.llamadas == [("mutear_locutor", (True,), {}), ("mutear_locutor", (False,), {})]


@pytest.mark.parametrize("cuerpo", [{}, {"muteado": "si"}, {"muteado": 1}, {"muteado": None}])
def test_post_locutor_invalido_400(servidor, cuerpo):
    assert pedir(servidor, "POST", "/locutor", cuerpo)[0] == 400
    assert servidor.radio.llamadas == []


def test_monitor_sin_bus_409(servidor):
    servidor.radio.error = BusInactivo("sin bus")
    codigo, resp = pedir(servidor, "POST", "/monitor", {"activo": True})
    assert codigo == 409 and "bus" in resp["error"]


def test_monitor_con_falla_de_pactl_503(servidor):
    servidor.radio.error = AudioRouterError("no se encontró `pactl`")
    codigo, resp = pedir(servidor, "POST", "/monitor", {"activo": True})
    assert codigo == 503 and "pactl" in resp["error"]


def test_estado_agrega_lo_extra_solo_si_se_pide():
    radio = RadioFalsa()
    srv = crear_servidor(radio, "127.0.0.1", 0, extra_estado=lambda: {"nube": {"conectado": False, "subiendo": []}})
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.02), daemon=True).start()
    srv.base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        codigo, cuerpo = pedir(srv, "GET", "/estado")
        assert codigo == 200 and cuerpo == radio.estado() | {"nube": {"conectado": False, "subiendo": []}}
    finally:
        srv.shutdown()
        srv.server_close()


def test_apagar_ya_no_existe(servidor):
    codigo, cuerpo = pedir(servidor, "POST", "/apagar")
    assert codigo == 404 and "/apagar" in cuerpo["error"]
    assert servidor.radio.llamadas == []


# --- cadenas, presencia y emisoras de otras cadenas ---

class AjenasFalsa:
    def __init__(self):
        self.llamadas, self.error = [], None
        self.dir = [{"usuario": "juan", "nombre": "Juan", "emisoras": [{"nombre": "Rock", "icono": "v1"}]}]
        self.pres = [{"usuario": "juan", "nombre": "Juan", "sintonia": {"usuario": "juan", "emisora": "Rock"}},
                     {"usuario": "ana", "nombre": "Ana", "sintonia": {"usuario": "juan", "emisora": "Rock"}}]

    def directorio(self):
        return self.dir

    def presencia(self):
        return self.pres

    def sintonizar(self, usuario, nombre, oir_aca=True):
        self.llamadas.append((usuario, nombre, oir_aca))
        if self.error:
            raise self.error


class IconosFalsos:
    def __init__(self, ruta):
        self.ruta_ = ruta
        self.llamadas = []

    def ruta(self, usuario, nombre, version):
        self.llamadas.append((usuario, nombre, version))
        return self.ruta_


@pytest.fixture
def servidor_con_cadenas(tmp_path):
    from cassette_fm.api import crear_servidor
    radio, ajenas = RadioFalsa(), AjenasFalsa()
    logo = tmp_path / "ajeno.png"
    logo.write_bytes(b"\x89PNG-ajeno")
    iconos = IconosFalsos(logo)
    srv = crear_servidor(radio, "127.0.0.1", 0, ajenas=ajenas, propio="ana", iconos_ajenos=iconos)
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.02), daemon=True).start()
    srv.base = f"http://127.0.0.1:{srv.server_address[1]}"
    srv.radio, srv.ajenas, srv.iconos = radio, ajenas, iconos
    yield srv
    srv.shutdown()
    srv.server_close()


def test_api_cadenas_y_presencia(servidor_con_cadenas):
    codigo, cuerpo = pedir(servidor_con_cadenas, "GET", "/api/cadenas")
    assert codigo == 200
    assert [c["usuario"] for c in cuerpo["cadenas"]] == ["ana", "juan"]
    assert [e["nombre"] for e in cuerpo["cadenas"][0]["emisoras"]] == ["A", "B"]
    assert cuerpo["cadenas"][1]["emisoras"][0]["oyentes"] == [{"usuario": "juan", "nombre": "Juan"}]
    assert [(e["tipo"], e["disponible"]) for e in cuerpo["cadenas"][0]["emisoras"]] == [("spotify", True), ("mp3", True)]
    codigo, cuerpo = pedir(servidor_con_cadenas, "GET", "/api/presencia")
    assert codigo == 200
    assert [e["usuario"] for e in cuerpo["escuchando"]] == ["juan"]       # sin mi cuenta


def test_api_sin_sitio_cadenas_solo_la_propia(servidor):
    codigo, cuerpo = pedir(servidor, "GET", "/api/cadenas")
    assert codigo == 200 and [c["usuario"] for c in cuerpo["cadenas"]] == [""]
    assert pedir(servidor, "GET", "/api/presencia") == (200, {"escuchando": []})


def test_api_presencia_304(servidor_con_cadenas):
    srv = servidor_con_cadenas
    with urllib.request.urlopen(srv.base + "/api/presencia") as r:
        etag = r.headers["ETag"]
        assert etag and r.headers["Cache-Control"] == "no-cache"
    req = urllib.request.Request(srv.base + "/api/presencia", headers={"If-None-Match": etag})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req)
    assert e.value.code == 304
    srv.ajenas.pres = []
    req = urllib.request.Request(srv.base + "/api/presencia", headers={"If-None-Match": etag})
    with urllib.request.urlopen(req) as r:
        assert r.status == 200


def test_api_sintonizar_ajena(servidor_con_cadenas):
    srv = servidor_con_cadenas
    codigo, cuerpo = pedir(srv, "POST", "/api/sintonizar", {"usuario": "juan", "estacion": "Rock"})
    assert codigo == 200 and cuerpo["estacion"] == "A"          # el estado, como /sintonizar
    assert srv.ajenas.llamadas == [("juan", "Rock", True)]
    assert srv.radio.llamadas == []
    # sin usuario: la propia, directo a la radio
    assert pedir(srv, "POST", "/api/sintonizar", {"estacion": "B"})[0] == 200
    assert srv.radio.llamadas == [("sintonizar", ("B",), {})]
    assert pedir(srv, "POST", "/api/sintonizar", {"usuario": 3, "estacion": "B"})[0] == 400
    assert pedir(srv, "POST", "/api/sintonizar", {"usuario": "juan"})[0] == 400


def test_api_sintonizar_ajena_inexistente_404(servidor_con_cadenas):
    from cassette_fm.ajenas import EmisoraAjenaInexistente
    srv = servidor_con_cadenas
    srv.ajenas.error = EmisoraAjenaInexistente("esa emisora no existe")
    assert pedir(srv, "POST", "/api/sintonizar", {"usuario": "juan", "estacion": "X"}) == \
        (404, {"error": "esa emisora no existe"})


def test_api_sintonizar_sin_sitio_503(servidor_con_cadenas, servidor):
    from cassette_fm.ajenas import SinSitio
    srv = servidor_con_cadenas
    srv.ajenas.error = SinSitio()
    assert pedir(srv, "POST", "/api/sintonizar", {"usuario": "juan", "estacion": "Rock"}) == \
        (503, {"error": "no hay conexión con el sitio central"})
    # y si esta PC ni tiene cuenta
    assert pedir(servidor, "POST", "/api/sintonizar", {"usuario": "juan", "estacion": "Rock"}) == \
        (503, {"error": "no hay conexión con el sitio central"})


def test_api_sintonizar_y_siguiente_sin_spotify_409(servidor_con_cadenas, servidor):
    from cassette_fm.ajenas import SinSpotify
    msg = "Solo disponible con una cuenta de Spotify Premium"
    srv = servidor_con_cadenas
    srv.ajenas.error = SinSpotify()
    assert pedir(srv, "POST", "/api/sintonizar", {"usuario": "juan", "estacion": "Rock"}) == (409, {"error": msg})
    servidor.radio.error = SinSpotify()
    assert pedir(servidor, "POST", "/siguiente") == (409, {"error": msg})


def test_api_radio_sin_premium_409_con_el_texto(servidor):
    from cassette_fm.reproductores import SpotifyNoConfigurado
    msg = "Solo disponible con una cuenta de Spotify Premium"
    servidor.radio.error = SpotifyNoConfigurado()
    for ruta, cuerpo in [("/siguiente", None), ("/anterior", None), ("/encender", None),
                         ("/sintonizar", {"estacion": "Rock"}), ("/api/sintonizar", {"estacion": "Rock"})]:
        assert pedir(servidor, "POST", ruta, cuerpo) == (409, {"error": msg}), ruta


def test_api_siguiente_sin_sitio_503(servidor):
    from cassette_fm.ajenas import SinSitio, EmisoraAjenaInexistente
    servidor.radio.error = SinSitio()
    assert pedir(servidor, "POST", "/siguiente")[0] == 503
    servidor.radio.error = EmisoraAjenaInexistente("esa emisora ya no está en la cadena")
    assert pedir(servidor, "POST", "/anterior") == (404, {"error": "esa emisora ya no está en la cadena"})


def test_api_icono_ajeno_con_cache(tmp_path):
    from cassette_fm.ajenas import IconosAjenos
    bajadas = []

    def bajar(usuario, nombre, version):
        bajadas.append((usuario, nombre, version))
        return "image/png", b"\x89PNG-bajado"

    radio, ajenas = RadioFalsa(), AjenasFalsa()
    iconos = IconosAjenos(tmp_path / "iconos-ajenos", bajar)
    srv = crear_servidor(radio, "127.0.0.1", 0, ajenas=ajenas, propio="ana", iconos_ajenos=iconos)
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.02), daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/api/icono/juan/Rock?v=v1"
        for _ in range(2):
            with urllib.request.urlopen(url) as r:
                assert r.headers["Content-Type"] == "image/png" and r.read() == b"\x89PNG-bajado"
        assert bajadas == [("juan", "Rock", "v1")]
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        for ruta in ("/api/icono/juan/Otra", "/api/icono/nadie/Rock", "/api/icono/juan", "/api/icono/"):
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(base + ruta)
            assert e.value.code == 404
        assert bajadas == [("juan", "Rock", "v1")]          # lo que no está en el directorio no se pide al sitio
    finally:
        srv.shutdown()
        srv.server_close()


def test_api_icono_propio_sale_del_archivo(tmp_path):
    logo = tmp_path / "a.png"
    logo.write_bytes(b"\x89PNG-propio")
    radio = RadioFalsa()
    radio.estado = lambda: {"encendida": True, "estacion": "A", "iconos": {"A": str(logo)}}
    srv = crear_servidor(radio, "127.0.0.1", 0, ajenas=AjenasFalsa(), propio="ana")
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.02), daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        with urllib.request.urlopen(base + "/api/icono/ana/A") as r:
            assert r.read() == b"\x89PNG-propio" and r.headers["Content-Type"] == "image/png"
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + "/api/icono/ana/B")
        assert e.value.code == 404
    finally:
        srv.shutdown()
        srv.server_close()


def test_api_sintonizar_usuario_vacio_es_la_propia(servidor_con_cadenas):
    srv = servidor_con_cadenas
    assert pedir(srv, "POST", "/api/sintonizar", {"usuario": "", "estacion": "B"})[0] == 200
    assert srv.radio.llamadas == [("sintonizar", ("B",), {})] and srv.ajenas.llamadas == []


def test_api_icono_con_version_peligrosa_no_inyecta_encabezados(tmp_path):
    ajenas = AjenasFalsa()
    ajenas.dir = [{"usuario": "juan", "nombre": "Juan", "emisoras": [{"nombre": "Rock", "icono": "v1\r\nX-Inyectado: si"}]}]
    logo = tmp_path / "a.png"
    logo.write_bytes(b"\x89PNG")
    srv = crear_servidor(RadioFalsa(), "127.0.0.1", 0, ajenas=ajenas, propio="ana", iconos_ajenos=IconosFalsos(logo))
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.02), daemon=True).start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/api/icono/juan/Rock") as r:
            assert r.headers["X-Inyectado"] is None and r.headers["X-Content-Type-Options"] == "nosniff"
            assert "\n" not in r.headers["ETag"] and r.headers["ETag"].startswith('"v1')
    finally:
        srv.shutdown()
        srv.server_close()


def test_saltar_con_la_radio_apagada_409(servidor):
    from cassette_fm.radio import RadioApagada
    servidor.radio.error = RadioApagada("no hay una estación sintonizada")
    codigo, cuerpo = pedir(servidor, "POST", "/saltar")
    assert codigo == 409 and "encendé la radio" in cuerpo["error"]
