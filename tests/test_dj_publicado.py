import json
import threading

import pytest
from cassette_relay.cadenas import validar_cadena

from cassette_fm.cliente_dj import ErrorDJ
from cassette_fm.config import ConfigDJ, Frecuencia
from cassette_fm.dj_publicado import UbicacionDelDJ, config_de, publicar_dj, ubicacion_de


def test_publicar_dj_lleva_lo_que_decide_el_dueno():
    cfg = ConfigDJ(voz="ef_dora", idioma="es", velocidad=1.2, personalidad="cálido", frecuencia=Frecuencia("minutos", 5, 9),
                   posicion_voz="entre", fraccion_entre_min=0.2, fraccion_entre_max=0.6, final_antes_min_segundos=0.5,
                   final_antes_max_segundos=3.0, duracion_maxima_segundos=20, retraso_voz_segundos=2,
                   margen_minutos=8, recientes_cantidad=4)
    dj = publicar_dj(cfg, (-34.6037, -58.3816))
    assert dj == {"voz": "ef_dora", "idioma": "es", "velocidad": 1.2, "personalidad": "cálido",
                  "frecuencia": {"modo": "minutos", "min": 5, "max": 9}, "posicion_voz": "entre",
                  "fraccion_entre_min": 0.2, "fraccion_entre_max": 0.6, "final_antes_min_segundos": 0.5,
                  "final_antes_max_segundos": 3.0, "duracion_maxima_segundos": 20, "retraso_voz_segundos": 2,
                  "margen_minutos": 8, "recientes_cantidad": 4, "ubicacion": {"lat": -34.6, "lon": -58.4}}


def test_publicar_dj_por_defecto_lo_acepta_el_sitio():
    dj = publicar_dj(ConfigDJ(), None)
    assert dj["velocidad"] is None and dj["ubicacion"] is None
    json.dumps(dj)
    assert validar_cadena({"version": "v", "emisoras": [
        {"nombre": "Rock", "tipo": "spotify", "dj": dj, "temas": []}]})


@pytest.mark.parametrize("ubicacion, esperado", [
    ((-34.6037, -58.3816), {"lat": -34.6, "lon": -58.4}),
    ((40.7128, -74.006), {"lat": 40.7, "lon": -74.0}),
    ((-0.04, 0.04), {"lat": 0.0, "lon": 0.0}),
])
def test_ubicacion_con_un_decimal(ubicacion, esperado):
    publicada = publicar_dj(ConfigDJ(), ubicacion)["ubicacion"]
    assert publicada == esperado
    assert str(publicada["lat"]) == str(esperado["lat"]) and str(publicada["lon"]) == str(esperado["lon"])


@pytest.mark.parametrize("ubicacion", [None, (91, 0), (0, 181), (float("nan"), 0), ("a", "b"), (1,), (True, 2)])
def test_ubicacion_que_no_sirve_no_se_publica(ubicacion):
    assert publicar_dj(ConfigDJ(), ubicacion)["ubicacion"] is None


def test_publicar_dj_acota_lo_que_el_sitio_no_acepta(caplog):
    cfg = ConfigDJ(velocidad=5.0, personalidad="x" * 400, voz="v" * 80, duracion_maxima_segundos=500,
                   frecuencia=Frecuencia("raro", 0, 900), posicion_voz="al_revés", recientes_cantidad=99)
    dj = publicar_dj(cfg, None)
    assert dj["velocidad"] == 2.0 and len(dj["personalidad"]) == 300 and len(dj["voz"]) == 50
    assert dj["duracion_maxima_segundos"] == 60 and dj["recientes_cantidad"] == 20
    assert dj["frecuencia"]["modo"] == "temas" and 0 < dj["frecuencia"]["min"] <= dj["frecuencia"]["max"] <= 120
    assert dj["posicion_voz"] == "mixto"
    assert validar_cadena({"version": "v", "emisoras": [{"nombre": "R", "tipo": "spotify", "dj": dj, "temas": []}]})


def test_lo_de_quien_escucha_no_se_pisa():
    local = ConfigDJ(ganancia_voz_db=3.0, nivel_musica_con_voz=0.4, rampa_bajada_segundos=0.9,
                     rampa_subida_segundos=2.0, url="http://127.0.0.1:7720", activo=True, voz="local", idioma="en",
                     minimo_restante_segundos=4.0, tolerancia_desfase_segundos=10.0)
    publicado = publicar_dj(ConfigDJ(voz="ef_dora", idioma="es", ganancia_voz_db=99.0, nivel_musica_con_voz=0.1,
                                     url="http://otro"), None)
    cfg = config_de(publicado, local)
    assert (cfg.voz, cfg.idioma) == ("ef_dora", "es")
    assert (cfg.ganancia_voz_db, cfg.nivel_musica_con_voz, cfg.rampa_bajada_segundos, cfg.rampa_subida_segundos) == (
        3.0, 0.4, 0.9, 2.0)
    assert (cfg.url, cfg.activo, cfg.minimo_restante_segundos, cfg.tolerancia_desfase_segundos) == (
        "http://127.0.0.1:7720", True, 4.0, 10.0)


def test_config_de_toma_lo_publicado():
    dueno = ConfigDJ(voz="ef_dora", idioma="es", velocidad=0.9, personalidad="serio", frecuencia=Frecuencia("minutos", 3, 4),
                     posicion_voz="final", margen_minutos=10, recientes_cantidad=2, duracion_maxima_segundos=12)
    cfg = config_de(publicar_dj(dueno, None), ConfigDJ())
    for campo in ("voz", "idioma", "velocidad", "personalidad", "frecuencia", "posicion_voz", "margen_minutos",
                  "recientes_cantidad", "duracion_maxima_segundos", "fraccion_entre_min", "final_antes_max_segundos",
                  "retraso_voz_segundos"):
        assert getattr(cfg, campo) == getattr(dueno, campo), campo


def test_config_de_ignora_lo_que_no_tiene_la_forma():
    local = ConfigDJ(voz="local", idioma="en", velocidad=1.3, frecuencia=Frecuencia("temas", 2, 3))
    basura = {"voz": 3, "idioma": "", "velocidad": "rápido", "frecuencia": {"modo": "x", "min": 5, "max": 1},
              "posicion_voz": "arriba", "margen_minutos": float("nan"), "recientes_cantidad": 500,
              "duracion_maxima_segundos": True}
    assert config_de(basura, local) == local
    assert config_de(None, local) == local
    assert config_de([], local) == local


def test_config_de_velocidad_nula_usa_la_del_servicio():
    assert config_de({"velocidad": None}, ConfigDJ(velocidad=1.4)).velocidad is None


def test_ubicacion_de():
    assert ubicacion_de({"ubicacion": {"lat": -34.6, "lon": -58.4}}) == (-34.6, -58.4)
    assert ubicacion_de({"ubicacion": None}) is None
    assert ubicacion_de({}) is None
    assert ubicacion_de(None) is None
    assert ubicacion_de({"ubicacion": {"lat": "x", "lon": 1}}) is None


# --- la ubicación que dice el servicio DJ local ---

class SaludFalsa:
    def __init__(self, respuestas):
        self.respuestas = list(respuestas)
        self.llamadas = 0

    def salud(self):
        self.llamadas += 1
        r = self.respuestas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class Reloj:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def esperar_hilo():
    for h in threading.enumerate():
        if h.name == "dj-ubicacion":
            h.join(2)


def test_ubicacion_del_dj_no_traba_y_se_refresca_en_un_hilo():
    reloj = Reloj()
    ubicacion = UbicacionDelDJ(SaludFalsa([{"ok": True, "ubicacion": [-34.6, -58.4]}]), reloj)
    assert ubicacion() is None                      # la primera vez no espera
    esperar_hilo()
    assert ubicacion() == (-34.6, -58.4)


def test_ubicacion_del_dj_sin_servicio_o_viejo_es_none():
    assert UbicacionDelDJ(None)() is None
    ubicacion = UbicacionDelDJ(SaludFalsa([{"ok": True}]), Reloj())      # un servicio sin el campo
    ubicacion()
    esperar_hilo()
    assert ubicacion() is None


def test_ubicacion_del_dj_conserva_lo_ultimo_si_el_servicio_falla_y_reintenta_despues():
    reloj = Reloj()
    cliente = SaludFalsa([{"ubicacion": [1.0, 2.0]}, ErrorDJ("caído"), {"ubicacion": [3.0, 4.0]}])
    ubicacion = UbicacionDelDJ(cliente, reloj, vigencia=300, vigencia_error=30)
    ubicacion()
    esperar_hilo()
    reloj.t += 301
    assert ubicacion() == (1.0, 2.0)                 # vencida: devuelve lo último y refresca
    esperar_hilo()
    assert cliente.llamadas == 2
    reloj.t += 10
    assert ubicacion() == (1.0, 2.0) and cliente.llamadas == 2      # tras el error espera 30 s
    reloj.t += 30
    ubicacion()
    esperar_hilo()
    assert ubicacion() == (3.0, 4.0)


def test_publicar_dj_es_json_puro():
    dj = publicar_dj(ConfigDJ(velocidad=1.0), (1.23, 4.56))
    assert json.loads(json.dumps(dj)) == dj
