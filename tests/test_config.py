import json
import os

import pytest
from pathlib import Path

from cassette_fm.config import (Config, ErrorConfig, Estado, Rutas, cargar_config, cargar_estado,
                                guardar_estado, rutas)


def test_config_sin_archivo_usa_defaults(tmp_path):
    assert cargar_config(tmp_path / "no-existe.toml") == Config()


def test_config_lee_toml_y_expande_home(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('raiz_musica = "~/X"\npuerto = 8000\navisos = false\n')
    c = cargar_config(archivo)
    assert c == Config(raiz_musica=Path.home() / "X", puerto=8000, avisos=False)


def test_config_ignora_claves_desconocidas(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('puerto = 9000\nquien_sabe = 1\n')
    assert cargar_config(archivo).puerto == 9000


def test_estado_ida_y_vuelta(tmp_path):
    archivo = tmp_path / "sub" / "dir" / "estado.json"
    guardar_estado(archivo, Estado("Regueton 2000", 55))
    assert cargar_estado(archivo) == Estado("Regueton 2000", 55)


def test_estado_corrupto_o_ausente_devuelve_default(tmp_path):
    assert cargar_estado(tmp_path / "no-existe.json") == Estado()
    roto = tmp_path / "roto.json"
    roto.write_text("{no es json")
    assert cargar_estado(roto) == Estado()


def test_rutas_respeta_xdg(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "c"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "s"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "k"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "r"))
    r = rutas()
    assert r.config == tmp_path / "c" / "cassette-fm" / "config.toml"
    assert r.estado == tmp_path / "s" / "cassette-fm" / "estado.json"
    assert r.cache == tmp_path / "k" / "cassette-fm" / "duraciones.json"
    assert r.runtime == tmp_path / "r" / "cassette-fm"


def test_rutas_sin_xdg_usa_defaults(monkeypatch):
    for v in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR"):
        monkeypatch.delenv(v, raising=False)
    r = rutas()
    home = Path.home()
    assert r.config == home / ".config" / "cassette-fm" / "config.toml"
    assert r.estado == home / ".local" / "state" / "cassette-fm" / "estado.json"
    assert r.cache == home / ".cache" / "cassette-fm" / "duraciones.json"
    assert r.runtime == Path(f"/tmp/cassette-fm-{os.getuid()}")


def test_normalizar_por_defecto_y_configurable(tmp_path):
    assert Config().normalizar is True
    archivo = tmp_path / "config.toml"
    archivo.write_text("normalizar = false\n")
    assert cargar_config(archivo).normalizar is False


@pytest.mark.parametrize("contenido", [
    "esto no es toml =",
    'puerto = "7710"',
    "puerto = 70000",
    'avisos = "si"',
    "normalizar = 1",
    "raiz_musica = 5",
])
def test_config_invalida_da_error_claro(tmp_path, contenido):
    archivo = tmp_path / "config.toml"
    archivo.write_text(contenido + "\n")
    with pytest.raises(ErrorConfig) as exc:
        cargar_config(archivo)
    assert str(archivo) in str(exc.value)


# --- DJ ---

from cassette_fm.config import ConfigDJ, Frecuencia, configuracion_dj  # noqa: E402


def test_dj_por_defecto():
    assert Config().dj == ConfigDJ()
    d = ConfigDJ()
    assert d.activo is False
    assert (d.duracion_maxima_segundos, d.retraso_voz_segundos, d.nivel_musica_con_voz,
            d.rampa_bajada_segundos, d.rampa_subida_segundos, d.minimo_restante_segundos,
            d.tolerancia_desfase_segundos, d.desfase_aviso_segundos,
            d.margen_seguridad_voz_segundos) == (15.0, 1.0, 0.6, 0.4, 1.0, 1.5, 60.0, 5.0, 2.0)


def test_dj_fabricar_para_otros_por_defecto_y_se_lee(tmp_path):
    assert ConfigDJ().fabricar_para_otros is True
    archivo = tmp_path / "config.toml"
    archivo.write_text("[dj]\nfabricar_para_otros = false\n")
    assert cargar_config(archivo).dj.fabricar_para_otros is False


def test_dj_lee_la_tabla_y_acepta_enteros(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text("[dj]\nactivo = true\nduracion_maxima_segundos = 20\nnivel_musica_con_voz = 0.5\n")
    dj = cargar_config(archivo).dj
    assert dj.activo is True and dj.nivel_musica_con_voz == 0.5
    assert dj.duracion_maxima_segundos == 20.0 and isinstance(dj.duracion_maxima_segundos, float)


def test_dj_por_estacion_pisa_a_la_general(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('[dj]\nduracion_maxima_segundos = 15\nretraso_voz_segundos = 2\n'
                       '[dj.estaciones."Lentos"]\nduracion_maxima_segundos = 25\n')
    cfg = cargar_config(archivo)
    lentos = configuracion_dj(cfg, "Lentos")
    assert lentos.duracion_maxima_segundos == 25.0
    assert lentos.retraso_voz_segundos == 2.0          # lo demás es el valor general
    assert configuracion_dj(cfg, "Otra").duracion_maxima_segundos == 15.0


def test_las_claves_viejas_siguen_andando(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('[dj]\npalabras_maximas = 45\nclave_inventada = 1\n')
    assert cargar_config(archivo).dj == ConfigDJ()
    archivo.write_text('[dj]\nurl = "http://x:1"\nmargen_minutos = 3\nvoz = "am_michael"\nidioma = "en"\n'
                       'personalidad = "hola"\nfrecuencia = {modo = "minutos", min = 8, max = 15}\n')
    dj = cargar_config(archivo).dj
    assert (dj.url, dj.margen_minutos, dj.voz, dj.idioma, dj.personalidad) == (
        "http://x:1", 3.0, "am_michael", "en", "hola")
    assert dj.frecuencia == Frecuencia("minutos", 8, 15)


def test_dj_defaults_del_planificador():
    d = ConfigDJ()
    assert (d.url, d.margen_minutos, d.frecuencia, d.voz, d.idioma, d.personalidad,
            d.timeout_http_segundos, d.espera_reintento_segundos, d.espera_reintento_maxima_segundos,
            d.espera_trabajo_maxima_segundos, d.recientes_cantidad) == (
        "", 6.0, Frecuencia("temas", 2.0, 3.0), "af_heart", "en", "", 10.0, 5.0, 300.0, 600.0, 6)


def test_la_frecuencia_general_vale_para_todas(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('[dj.frecuencia]\nmin = 3\nmax = 5\n[dj.estaciones."Lentos"]\nvoz = "ef_dora"\n')
    cfg = cargar_config(archivo)
    assert configuracion_dj(cfg, "Cualquiera").frecuencia == Frecuencia("temas", 3, 5)
    assert configuracion_dj(cfg, "Lentos").frecuencia == Frecuencia("temas", 3, 5)


def test_la_estacion_pisa_la_frecuencia_solo_en_lo_que_da(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('[dj.frecuencia]\nmin = 3\nmax = 5\n'
                       '[dj.estaciones."A"]\nfrecuencia = {min = 4}\n'
                       '[dj.estaciones."B"]\nfrecuencia = {modo = "minutos", min = 8, max = 15}\n')
    cfg = cargar_config(archivo)
    assert configuracion_dj(cfg, "A").frecuencia == Frecuencia("temas", 4, 5)
    assert configuracion_dj(cfg, "B").frecuencia == Frecuencia("minutos", 8, 15)
    assert configuracion_dj(cfg, "C").frecuencia == Frecuencia("temas", 3, 5)


def test_voz_idioma_y_personalidad_por_estacion(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('[dj]\nvoz = "em_santa"\n[dj.estaciones."Rock"]\nvoz = "am_michael"\nidioma = "en-us"\n'
                       'personalidad = "sarcástico"\n')
    cfg = cargar_config(archivo)
    rock = configuracion_dj(cfg, "Rock")
    assert (rock.voz, rock.idioma, rock.personalidad) == ("am_michael", "en-us", "sarcástico")
    assert configuracion_dj(cfg, "Otra").voz == "em_santa"


def test_dj_acepta_url_vacia_y_http(tmp_path):
    archivo = tmp_path / "config.toml"
    for url in ("", "http://127.0.0.1:7720", "https://dj.example"):
        archivo.write_text(f'[dj]\nurl = "{url}"\n')
        assert cargar_config(archivo).dj.url == url


def test_rutas_planificador(tmp_path):
    from cassette_fm.config import Rutas
    r = Rutas(config=tmp_path / "c.toml", estado=tmp_path / "s" / "estado.json",
              cache=tmp_path / "k" / "d.json", runtime=tmp_path / "r")
    assert r.planificador == tmp_path / "s" / "planificador.json"


@pytest.mark.parametrize("contenido", [
    "[dj]\nnivel_musica_con_voz = 0",
    "[dj]\nnivel_musica_con_voz = 1.5",
    "[dj]\nduracion_maxima_segundos = 0",
    "[dj]\nduracion_maxima_segundos = -3",
    "[dj]\nrampa_bajada_segundos = -1",
    '[dj]\nretraso_voz_segundos = "uno"',
    '[dj]\nactivo = "si"', '[dj]\nfabricar_para_otros = "no"',
    "[dj]\nestaciones = 5",
    "[dj.estaciones]\nLentos = 3",
    "[dj]\nretraso_voz_segundos = true",
    '[dj]\nurl = "ftp://x"', "[dj]\nurl = 5", '[dj]\nvoz = "../x"', '[dj]\nidioma = "fr"',
    "[dj]\npersonalidad = 3", '[dj]\npersonalidad = "' + "x" * 301 + '"',
    "[dj]\nmargen_minutos = -1", "[dj]\ntimeout_http_segundos = 0",
    "[dj]\nespera_reintento_segundos = 400", "[dj]\nespera_trabajo_maxima_segundos = 0",
    "[dj]\nrecientes_cantidad = -1", "[dj]\nrecientes_cantidad = 1.5",
    '[dj.frecuencia]\nmodo = "dias"', "[dj.frecuencia]\nmin = 0", "[dj.frecuencia]\nmin = 5\nmax = 3",
    "[dj.frecuencia]\nmin = 1.5", '[dj.frecuencia]\nmin = "x"', "[dj.frecuencia]\nmin = true",
    '[dj.frecuencia]\nmodo = "minutos"\nmin = 0',
    '[dj.estaciones."X"]\nfrecuencia = 5', '[dj.estaciones."X"]\nfrecuencia = {min = 9}',
    "[dj]\nfrecuencia = 5",
    '[dj]\nposicion_voz = "medio"', "[dj]\nposicion_voz = 3", "[dj]\nfraccion_entre_min = 1.5",
    "[dj]\nfraccion_entre_max = 1.5", "[dj]\nfraccion_entre_min = 0.8\nfraccion_entre_max = 0.2",
    "[dj]\nfinal_antes_min_segundos = 5\nfinal_antes_max_segundos = 1",
    "[dj]\nfinal_antes_min_segundos = -1",
])
def test_dj_invalido_da_error_claro(tmp_path, contenido):
    archivo = tmp_path / "config.toml"
    archivo.write_text(contenido + "\n")
    with pytest.raises(ErrorConfig) as exc:
        cargar_config(archivo)
    assert str(archivo) in str(exc.value)


def test_rutas_del_dj(tmp_path):
    from cassette_fm.config import Rutas
    r = Rutas(config=tmp_path / "c.toml", estado=tmp_path / "s" / "estado.json",
              cache=tmp_path / "k" / "duraciones.json", runtime=tmp_path / "r")
    assert r.intervenciones == tmp_path / "s" / "intervenciones.json"
    assert r.clips == tmp_path / "k" / "dj"


def test_ganancia_de_la_voz_por_defecto_y_validacion(tmp_path):
    assert ConfigDJ().ganancia_voz_db == 7.5
    archivo = tmp_path / "config.toml"
    archivo.write_text("[dj]\nganancia_voz_db = 14\n")
    assert cargar_config(archivo).dj.ganancia_voz_db == 14.0
    for malo in ("-1", "40", '"mucho"'):
        archivo.write_text(f"[dj]\nganancia_voz_db = {malo}\n")
        with pytest.raises(ErrorConfig):
            cargar_config(archivo)


def test_velocidad_por_estacion(tmp_path):
    assert ConfigDJ().velocidad is None
    archivo = tmp_path / "config.toml"
    archivo.write_text('[dj.estaciones."Lentos"]\nvelocidad = 1.15\n')
    cfg = cargar_config(archivo)
    assert configuracion_dj(cfg, "Lentos").velocidad == 1.15 and configuracion_dj(cfg, "X").velocidad is None
    for malo in ("0.2", "3", '"x"', "true"):
        archivo.write_text(f"[dj]\nvelocidad = {malo}\n")
        with pytest.raises(ErrorConfig):
            cargar_config(archivo)


def test_voz_de_piper_y_alias_validos_en_la_config_de_la_radio(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('[dj]\nvoz = "piper:es_AR-daniela-high"\n[dj.estaciones."X"]\nvoz = "alex_santa"\n')
    cfg = cargar_config(archivo)
    assert cfg.dj.voz == "piper:es_AR-daniela-high" and configuracion_dj(cfg, "X").voz == "alex_santa"


# --- Spotify ---

def test_spotify_por_defecto_y_rutas(tmp_path):
    from cassette_fm.config import ConfigSpotify
    s = Config().spotify
    assert s == ConfigSpotify() and s.client_id == "c8f7703801e64bc890d65527fc620248" and s.puerto_login == 8888
    assert s.api_url == "https://api.spotify.com/v1" and s.cuentas_url == "https://accounts.spotify.com"
    r = Rutas(config=tmp_path / "c.toml", estado=tmp_path / "s" / "estado.json", cache=tmp_path / "ca" / "d.json",
              runtime=tmp_path)
    assert r.spotify_token == tmp_path / "s" / "spotify-token.json" and r.spotify_cache == tmp_path / "ca" / "spotify.json"


def test_spotify_se_lee_del_toml(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('[spotify]\nclient_id = "abc"\npuerto_login = 9999\ntimeout_segundos = 3\n')
    s = cargar_config(archivo).spotify
    assert (s.client_id, s.puerto_login, s.timeout_segundos) == ("abc", 9999, 3.0)


@pytest.mark.parametrize("texto, mensaje", [("puerto_login = 0", "puerto_login"), ("puerto_login = true", "puerto_login"),
                                            ('api_url = "ftp://x"', "api_url"), ("timeout_segundos = 0", "timeout"),
                                            ('client_id = ""', "client_id")])
def test_spotify_valores_invalidos(tmp_path, texto, mensaje):
    archivo = tmp_path / "config.toml"
    archivo.write_text(f"[spotify]\n{texto}\n")
    with pytest.raises(ErrorConfig, match=mensaje):
        cargar_config(archivo)


def test_spotify_campos_de_reproduccion_por_defecto(tmp_path):
    from cassette_fm.config import ConfigSpotify
    s = ConfigSpotify()
    assert (s.soloist_ws, s.nombre_dispositivo, s.ajuste_volumen_db, s.uris_por_pedido, s.tolerancia_resync_segundos,
            s.activo) == ("ws://127.0.0.1:9787", "cassette-fm", 0.0, 100, 3.0, True)
    assert s.soloist_bin == Path.home() / ".local/share/cassette-fm/soloist/bin/soloist"


def test_spotify_campos_de_reproduccion_del_toml(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('[spotify]\nactivo = false\najuste_volumen_db = -4.5\nuris_por_pedido = 50\n'
                       'nombre_dispositivo = "radio"\nsoloist_ws = "ws://127.0.0.1:1234"\nsoloist_bin = "~/x/soloist"\n')
    s = cargar_config(archivo).spotify
    assert (s.activo, s.ajuste_volumen_db, s.uris_por_pedido, s.nombre_dispositivo, s.soloist_ws) == (
        False, -4.5, 50, "radio", "ws://127.0.0.1:1234")
    assert s.soloist_bin == Path.home() / "x/soloist"


def test_ajuste_volumen_db_de_las_emisoras_locales(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text("")
    assert cargar_config(archivo).ajuste_volumen_db == 0.0
    archivo.write_text("ajuste_volumen_db = -2.5\n")
    assert cargar_config(archivo).ajuste_volumen_db == -2.5
    for malo in ('"fuerte"', "40", "-31", "true"):
        archivo.write_text(f"ajuste_volumen_db = {malo}\n")
        with pytest.raises(ErrorConfig, match="ajuste_volumen_db"):
            cargar_config(archivo)


@pytest.mark.parametrize("texto, mensaje", [("ajuste_volumen_db = 40", "ajuste_volumen_db"),
                                            ("uris_por_pedido = 0", "uris_por_pedido"),
                                            ("uris_por_pedido = 1000", "uris_por_pedido"),
                                            ('soloist_ws = "http://x"', "soloist_ws"),
                                            ("activo = 1", "activo"), ('nombre_dispositivo = ""', "nombre_dispositivo"),
                                            ("tolerancia_resync_segundos = 0", "tolerancia")])
def test_spotify_campos_de_reproduccion_invalidos(tmp_path, texto, mensaje):
    archivo = tmp_path / "config.toml"
    archivo.write_text(f"[spotify]\n{texto}\n")
    with pytest.raises(ErrorConfig, match=mensaje):
        cargar_config(archivo)


def test_estado_guarda_y_lee_agendas(tmp_path):
    archivo = tmp_path / "estado.json"
    agendas = {"Sing": {"corrimiento": 12.5, "pedidos": [
        {"inicio": 1000.0, "uri": "spotify:track:x", "ruta": None, "duracion": 180.0, "titulo": "A - B",
         "artista": "A", "cancion": "B", "album": None, "isrc": None}]}}
    guardar_estado(archivo, Estado("Sing", 50, agendas=agendas))
    assert cargar_estado(archivo).agendas == agendas


def test_agendas_con_basura_se_ignoran(tmp_path):
    archivo = tmp_path / "estado.json"
    archivo.write_text(json.dumps({"estacion": "Sing", "volumen": 40, "agendas": {
        "Buena": {"corrimiento": 3.0, "pedidos": []},
        "Rota": {"corrimiento": "mucho"},
        "Pedido roto": {"corrimiento": 0, "pedidos": [{"inicio": "ayer"}]},
        "No es dict": 5}}))
    e = cargar_estado(archivo)
    assert e.estacion == "Sing" and e.volumen == 40
    assert e.agendas == {"Buena": {"corrimiento": 3.0, "pedidos": []}}


def test_peticion_margen_se_lee_del_toml(tmp_path):
    archivo = tmp_path / "config.toml"
    assert ConfigDJ().peticion_margen_segundos == 30.0
    archivo.write_text('[dj]\npeticion_margen_segundos = 45\n')
    assert cargar_config(archivo).dj.peticion_margen_segundos == 45.0
    archivo.write_text('[dj]\npeticion_margen_segundos = 0\n')
    with pytest.raises(ErrorConfig):
        cargar_config(archivo)


def test_la_notificacion_de_cambio_de_emisora_viene_apagada():
    # alcanza con la emisora en el panel (el applet); se prende con `avisos = true`
    assert Config().avisos is False


def test_bus_de_audio_prendido_por_defecto_y_configurable(tmp_path):
    archivo = tmp_path / "config.toml"
    assert cargar_config(archivo).bus_audio is True
    archivo.write_text("bus_audio = false\n")
    assert cargar_config(archivo).bus_audio is False
    archivo.write_text('bus_audio = "si"\n')
    with pytest.raises(ErrorConfig, match="bus_audio"):
        cargar_config(archivo)


def test_el_locutor_muteado_se_guarda_en_el_estado(tmp_path):
    archivo = tmp_path / "estado.json"
    assert cargar_estado(archivo).locutor_muteado is False
    guardar_estado(archivo, Estado(locutor_muteado=True))
    assert cargar_estado(archivo).locutor_muteado is True


@pytest.mark.parametrize("valor", ["si", 1, None, [True]])
def test_un_locutor_muteado_que_no_es_true_se_lee_como_falso(tmp_path, valor):
    archivo = tmp_path / "estado.json"
    archivo.write_text(json.dumps({"estacion": "Rock", "locutor_muteado": valor}), encoding="utf-8")
    estado = cargar_estado(archivo)
    assert estado.locutor_muteado is False and estado.estacion == "Rock"


def test_el_monitor_local_se_guarda_en_el_estado(tmp_path):
    archivo = tmp_path / "estado.json"
    assert cargar_estado(archivo).monitor_local is True
    guardar_estado(archivo, Estado(monitor_local=False))
    assert cargar_estado(archivo).monitor_local is False


def test_lan_apagado_por_defecto(tmp_path):
    from cassette_fm.config import ConfigLan
    assert cargar_config(tmp_path / "config.toml").lan == ConfigLan()
    assert ConfigLan().activo is False and ConfigLan().puerto == 8765 and ConfigLan().escuchar == "auto"


def test_lan_configurable(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('[lan]\nactivo = true\npuerto = 9000\nescuchar = "100.1.2.3"\nmax_oyentes = 2\n')
    lan = cargar_config(archivo).lan
    assert (lan.activo, lan.puerto, lan.escuchar, lan.max_oyentes) == (True, 9000, "100.1.2.3", 2)


@pytest.mark.parametrize("linea, clave", [
    ('activo = "si"', "lan.activo"), ("puerto = 70000", "lan.puerto"), ("puerto = true", "lan.puerto"),
    ("max_oyentes = 0", "lan.max_oyentes"), ('escuchar = ""', "lan.escuchar"), ("escuchar = 5", "lan.escuchar")])
def test_lan_invalido(tmp_path, linea, clave):
    archivo = tmp_path / "config.toml"
    archivo.write_text(f"[lan]\n{linea}\n")
    with pytest.raises(ErrorConfig, match=clave):
        cargar_config(archivo)


def test_la_clave_de_la_lan_vive_junto_a_la_config(tmp_path):
    r = Rutas(config=tmp_path / "c" / "config.toml", estado=tmp_path / "e.json", cache=tmp_path / "d.json",
              runtime=tmp_path)
    assert r.lan_token == tmp_path / "c" / "lan.token"


# --- cuenta del sitio central (reemplaza a [nube]) ---

def test_seccion_nube_da_error(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('[nube]\nactivo = true\nurl = "wss://relay.ejemplo.com"\n')
    with pytest.raises(ErrorConfig, match=r"config.toml: la sección \[nube\] ya no existe: borrala de config.toml y registrá esta PC con `cassette registrar`"):
        cargar_config(archivo)


def test_la_cuenta_vive_junto_a_config_toml(tmp_path):
    r = Rutas(config=tmp_path / "c" / "config.toml", estado=tmp_path / "e.json", cache=tmp_path / "d.json",
              runtime=tmp_path)
    assert r.cuenta == tmp_path / "c" / "cuenta.json"
    assert r.cuenta_token == tmp_path / "c" / "cuenta.token"
    assert not hasattr(r, "nube_token") and not hasattr(r, "claves")


def test_dj_posicion_por_defecto():
    dj = ConfigDJ()
    assert dj.posicion_voz == "mixto"
    assert (dj.fraccion_entre_min, dj.fraccion_entre_max) == (0.3, 0.7)
    assert (dj.final_antes_min_segundos, dj.final_antes_max_segundos) == (0.0, 2.0)


def test_dj_lee_posicion_general_y_por_estacion(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('[dj]\nposicion_voz = "entre"\n'
                       '[dj.estaciones."Lentos"]\nposicion_voz = "final"\nfraccion_entre_min = 0.4\n')
    cfg = cargar_config(archivo)
    lentos = configuracion_dj(cfg, "Lentos")
    assert cfg.dj.posicion_voz == "entre" and configuracion_dj(cfg, "Otra").posicion_voz == "entre"
    assert lentos.posicion_voz == "final"
    assert (lentos.fraccion_entre_min, lentos.fraccion_entre_max) == (0.4, 0.7)    # solo pisa ese campo


@pytest.mark.parametrize("valor", ["inicio", "entre", "final", "mixto"])
def test_dj_acepta_todas_las_posiciones(tmp_path, valor):
    archivo = tmp_path / "config.toml"
    archivo.write_text(f'[dj]\nposicion_voz = "{valor}"\n')
    assert cargar_config(archivo).dj.posicion_voz == valor


def test_segundos_hasta_dormir_por_defecto_es_60(tmp_path):
    assert cargar_config(tmp_path / "no-existe.toml").segundos_hasta_dormir == 60.0


def test_segundos_hasta_dormir_se_lee_del_toml(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text("segundos_hasta_dormir = 15\n")
    assert cargar_config(archivo).segundos_hasta_dormir == 15.0
    archivo.write_text("segundos_hasta_dormir = 2.5\n")
    assert cargar_config(archivo).segundos_hasta_dormir == 2.5


@pytest.mark.parametrize("malo", ["0", "-5", '"mucho"', "true"])
def test_segundos_hasta_dormir_invalido(tmp_path, malo):
    archivo = tmp_path / "config.toml"
    archivo.write_text(f"segundos_hasta_dormir = {malo}\n")
    with pytest.raises(ErrorConfig, match="segundos_hasta_dormir"):
        cargar_config(archivo)


# --- instancia de desarrollo al lado de la de siempre (docs/prueba-sitio-dev.md) ---

def test_bus_nombre_y_mpris_por_defecto(tmp_path):
    c = cargar_config(tmp_path / "no-existe.toml")
    assert c.bus_nombre == "radio_virtual"
    assert c.mpris is True


def test_bus_nombre_y_mpris_se_leen_del_toml(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('bus_nombre = "radio_dev"\nmpris = false\n')
    c = cargar_config(archivo)
    assert c.bus_nombre == "radio_dev"
    assert c.mpris is False


@pytest.mark.parametrize("valor", ['""', '"radio dev"', '"radio.dev"', '"r;rm"', "3", '"' + "x" * 41 + '"'])
def test_bus_nombre_invalido(tmp_path, valor):
    archivo = tmp_path / "config.toml"
    archivo.write_text(f"bus_nombre = {valor}\n")
    with pytest.raises(ErrorConfig, match="bus_nombre"):
        cargar_config(archivo)


def test_mpris_tiene_que_ser_booleano(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('mpris = "no"\n')
    with pytest.raises(ErrorConfig, match="mpris"):
        cargar_config(archivo)


def test_la_instancia_separa_la_carpeta_de_sockets(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "r"))
    monkeypatch.setenv("CASSETTE_INSTANCIA", "dev")
    assert rutas().runtime == tmp_path / "r" / "cassette-fm-dev"
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    assert rutas().runtime == Path(f"/tmp/cassette-fm-dev-{os.getuid()}")


@pytest.mark.parametrize("valor", ["Dev", "../x", "a b", "x" * 21])
def test_instancia_invalida(monkeypatch, valor):
    monkeypatch.setenv("CASSETTE_INSTANCIA", valor)
    with pytest.raises(ErrorConfig, match="CASSETTE_INSTANCIA"):
        rutas()


def test_instancia_vacia_es_la_de_siempre(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "r"))
    monkeypatch.setenv("CASSETTE_INSTANCIA", "")
    assert rutas().runtime == tmp_path / "r" / "cassette-fm"


def test_unidad_de_systemd_de_cada_instancia(monkeypatch):
    from cassette_fm.config import unidad
    monkeypatch.delenv("CASSETTE_INSTANCIA", raising=False)
    assert unidad("cassette-fm") == "cassette-fm"
    monkeypatch.setenv("CASSETTE_INSTANCIA", "dev")
    assert unidad("cassette-fm") == "cassette-fm-dev"


def test_piezas_de_las_emisoras_mp3_por_defecto_y_leidas(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text("")
    c = cargar_config(archivo)
    assert (c.ventana_mp3, c.subida_piezas_kbps, c.cache_piezas_mb) == (20, 4000, 1024)
    archivo.write_text("ventana_mp3 = 5\nsubida_piezas_kbps = 800\ncache_piezas_mb = 200\n")
    c = cargar_config(archivo)
    assert (c.ventana_mp3, c.subida_piezas_kbps, c.cache_piezas_mb) == (5, 800, 200)


@pytest.mark.parametrize("clave, validos, invalidos", [
    ("ventana_mp3", (1, 100), (0, 101, -3)),
    ("subida_piezas_kbps", (100, 1_000_000), (99, 1_000_001)),
    ("cache_piezas_mb", (50, 100_000), (49, 100_001)),
])
def test_piezas_rangos_de_la_config(tmp_path, clave, validos, invalidos):
    archivo = tmp_path / "config.toml"
    for valor in validos:
        archivo.write_text(f"{clave} = {valor}\n")
        assert getattr(cargar_config(archivo), clave) == valor
    for valor in (*invalidos, '"mucho"', "true", "2.5"):
        archivo.write_text(f"{clave} = {valor}\n")
        with pytest.raises(ErrorConfig, match=clave):
            cargar_config(archivo)


def test_invitados_max(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text("")
    assert cargar_config(archivo).invitados_max == 3
    for valor in (0, 10):
        archivo.write_text(f"invitados_max = {valor}\n")
        assert cargar_config(archivo).invitados_max == valor
    for malo in ("11", "-1", '"3"', "true", "2.5"):
        archivo.write_text(f"invitados_max = {malo}\n")
        with pytest.raises(ErrorConfig, match="invitados_max"):
            cargar_config(archivo)
