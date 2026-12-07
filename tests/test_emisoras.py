import json
from pathlib import Path

import pytest

from cassette_fm.config import ConfigDJ, ErrorConfig
import logging

from cassette_fm.config import Config, Rutas, cargar_config
from cassette_fm.emisoras import Catalogo, Fuente, leer_emisoras, migrar_emisoras, playlist_de

PLAYLIST = "4iHcTVQbU4QvIJV5Xao0fs"


def escribir(tmp_path, datos):
    archivo = tmp_path / "estaciones.json"
    archivo.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    return archivo


# --- lectura y validación ---

def test_lee_carpeta_y_dj_fusionado_con_el_general(tmp_path):
    a = escribir(tmp_path, [{"nombre": "Lentos", "fuente": {"carpeta": str(tmp_path / "m")},
                             "dj": {"voz": "af_nicole", "frecuencia": {"min": 1, "max": 1}}}])
    (e,) = leer_emisoras(a, ConfigDJ(idioma="en", duracion_maxima_segundos=25))
    assert e.nombre == "Lentos" and e.fuente == Fuente("carpeta", str(tmp_path / "m"))
    assert e.dj.voz == "af_nicole" and e.dj.idioma == "en" and e.dj.duracion_maxima_segundos == 25.0
    assert e.dj.frecuencia.min == 1 and e.dj_crudo == {"voz": "af_nicole", "frecuencia": {"min": 1, "max": 1}}


def test_sin_dj_usa_el_general(tmp_path):
    general = ConfigDJ(voz="am_puck")
    (e,) = leer_emisoras(escribir(tmp_path, [{"nombre": "A", "fuente": {"carpeta": "/m"}}]), general)
    assert e.dj == general and e.dj_crudo == {}


def test_respeta_el_orden_del_archivo(tmp_path):
    a = escribir(tmp_path, [{"nombre": "Zeta", "fuente": {"carpeta": "/z"}},
                            {"nombre": "Alfa", "fuente": {"carpeta": "/a"}}])
    assert [e.nombre for e in leer_emisoras(a, ConfigDJ())] == ["Zeta", "Alfa"]


def test_carpeta_con_tilde_se_expande_y_relativa_es_error(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (e,) = leer_emisoras(escribir(tmp_path, [{"nombre": "A", "fuente": {"carpeta": "~/m"}}]), ConfigDJ())
    assert e.fuente.valor == str(tmp_path / "m")
    with pytest.raises(ErrorConfig, match="absoluta"):
        leer_emisoras(escribir(tmp_path, [{"nombre": "A", "fuente": {"carpeta": "m"}}]), ConfigDJ())


@pytest.mark.parametrize("link", [f"https://open.spotify.com/playlist/{PLAYLIST}?si=3572b2afcfa0465a",
                                  f"https://open.spotify.com/playlist/{PLAYLIST}",
                                  f"https://open.spotify.com/intl-es/playlist/{PLAYLIST}",
                                  f"spotify:playlist:{PLAYLIST}"])
def test_links_de_playlist(link):
    assert playlist_de(link) == PLAYLIST


@pytest.mark.parametrize("link", [f"https://open.spotify.com/album/{PLAYLIST}", f"spotify:track:{PLAYLIST}",
                                  "https://open.spotify.com/playlist/corto", "hola", ""])
def test_lo_que_no_es_una_playlist(link):
    assert playlist_de(link) is None


def test_fuente_spotify_se_guarda_como_id(tmp_path):
    a = escribir(tmp_path, [{"nombre": "Sing", "fuente": {"spotify": f"https://open.spotify.com/playlist/{PLAYLIST}?si=x"}}])
    assert leer_emisoras(a, ConfigDJ())[0].fuente == Fuente("spotify", PLAYLIST)


@pytest.mark.parametrize("datos, mensaje", [
    ({"nombre": "A", "fuente": {"spotify": "spotify:album:x"}}, "playlist"),
    ({"nombre": "A", "fuente": {"carpeta": "/m", "spotify": f"spotify:playlist:{PLAYLIST}"}}, "una sola"),
    ({"nombre": "A", "fuente": {}}, "una sola"),
    ({"nombre": "A", "fuente": {"cassette": "/m"}}, "carpeta"),
    ({"nombre": "A", "fuente": {"carpeta": 3}}, "carpeta"),
    ({"nombre": "", "fuente": {"carpeta": "/m"}}, "nombre"),
    ({"nombre": "   ", "fuente": {"carpeta": "/m"}}, "nombre"),
    ({"fuente": {"carpeta": "/m"}}, "nombre"),
    ({"nombre": "A"}, "fuente"),
    ({"nombre": "A", "fuente": "/m"}, "fuente"),
    ({"nombre": "A", "fuente": {"carpeta": "/m"}, "color": "rojo"}, "color"),
    ({"nombre": "A", "fuente": {"carpeta": "/m"}, "dj": {"idioma": "fr"}}, "idioma"),
    ({"nombre": "A", "fuente": {"carpeta": "/m"}, "dj": "af_heart"}, "dj"),
    ("Lentos", "objeto"),
])
def test_errores_de_una_emisora(tmp_path, datos, mensaje):
    with pytest.raises(ErrorConfig, match=mensaje):
        leer_emisoras(escribir(tmp_path, [datos]), ConfigDJ())


def test_publicar_false_se_lee_y_por_defecto_es_true(tmp_path):
    a = escribir(tmp_path, [{"nombre": "A", "fuente": {"carpeta": "/m/a"}, "publicar": False},
                            {"nombre": "B", "fuente": {"carpeta": "/m/b"}, "publicar": True},
                            {"nombre": "C", "fuente": {"carpeta": "/m/c"}}])
    assert [e.publicar for e in leer_emisoras(a, ConfigDJ())] == [False, True, True]


@pytest.mark.parametrize("valor", ["no", 0, 1, None, []])
def test_publicar_que_no_es_booleano_es_error_de_config(tmp_path, valor):
    a = escribir(tmp_path, [{"nombre": "A", "fuente": {"carpeta": "/m"}, "publicar": valor}])
    with pytest.raises(ErrorConfig, match=r'"A".*publicar'):
        leer_emisoras(a, ConfigDJ())


def test_peticiones_por_defecto_es_true_y_se_lee(tmp_path):
    a = escribir(tmp_path, [{"nombre": "A", "fuente": {"carpeta": "/m/a"}, "peticiones": False},
                            {"nombre": "B", "fuente": {"carpeta": "/m/b"}, "peticiones": True},
                            {"nombre": "C", "fuente": {"carpeta": "/m/c"}}])
    assert [e.peticiones for e in leer_emisoras(a, ConfigDJ())] == [False, True, True]


@pytest.mark.parametrize("valor", ["si", "no", 0, 1, None, []])
def test_peticiones_que_no_es_booleano_es_error_de_config(tmp_path, valor):
    a = escribir(tmp_path, [{"nombre": "A", "fuente": {"carpeta": "/m"}, "peticiones": valor}])
    with pytest.raises(ErrorConfig, match=r'"A".*peticiones'):
        leer_emisoras(a, ConfigDJ())


def test_el_mensaje_del_dj_dice_que_emisora(tmp_path):
    a = escribir(tmp_path, [{"nombre": "Lentos", "fuente": {"carpeta": "/m"}, "dj": {"idioma": "fr"}}])
    with pytest.raises(ErrorConfig, match=r'estaciones\.json.*"Lentos".*idioma'):
        leer_emisoras(a, ConfigDJ())


def test_nombres_repetidos_sin_importar_mayusculas(tmp_path):
    a = escribir(tmp_path, [{"nombre": "Lentos", "fuente": {"carpeta": "/a"}},
                            {"nombre": "lentos", "fuente": {"carpeta": "/b"}}])
    with pytest.raises(ErrorConfig, match="repetid"):
        leer_emisoras(a, ConfigDJ())


def test_json_roto_dice_la_linea(tmp_path):
    a = tmp_path / "estaciones.json"
    a.write_text('[\n  {"nombre": "A", "fuente": {"carpeta": "/m"}},\n]\n')
    with pytest.raises(ErrorConfig, match=r"estaciones\.json.*l[ií]nea 3"):
        leer_emisoras(a, ConfigDJ())


def test_la_raiz_tiene_que_ser_una_lista(tmp_path):
    with pytest.raises(ErrorConfig, match="lista"):
        leer_emisoras(escribir(tmp_path, {"nombre": "A"}), ConfigDJ())


def test_archivo_ilegible_es_error_de_config(tmp_path):
    with pytest.raises(ErrorConfig, match="estaciones"):
        leer_emisoras(tmp_path / "estaciones.json", ConfigDJ())


# --- migración ---

def test_migra_las_carpetas_con_sus_ajustes(tmp_path, crear_mp3):
    musica = tmp_path / "Música"
    crear_mp3(musica / "Power F.M." / "a.mp3")
    crear_mp3(musica / "Happy Eighties" / "b.mp3")
    toml = tmp_path / "config.toml"
    toml.write_text('[dj]\nactivo = true\n[dj.estaciones."Power F.M."]\nidioma = "en"\nvoz = "am_onyx"\n'
                    '[dj.estaciones."Power F.M.".frecuencia]\nmin = 1\nmax = 1\n')
    archivo = tmp_path / "estaciones.json"
    assert migrar_emisoras(archivo, musica, toml) is True
    assert json.loads(archivo.read_text()) == [
        {"nombre": "Happy Eighties", "fuente": {"carpeta": str(musica / "Happy Eighties")}},
        {"nombre": "Power F.M.", "fuente": {"carpeta": str(musica / "Power F.M.")},
         "dj": {"idioma": "en", "voz": "am_onyx", "frecuencia": {"min": 1, "max": 1}}}]
    (_, power) = leer_emisoras(archivo, ConfigDJ())
    assert power.dj.voz == "am_onyx" and power.dj.frecuencia.max == 1


def test_no_pisa_un_json_existente(tmp_path, crear_mp3):
    crear_mp3(tmp_path / "m" / "A" / "a.mp3")
    archivo = tmp_path / "estaciones.json"
    archivo.write_text("[]")
    assert migrar_emisoras(archivo, tmp_path / "m", tmp_path / "c.toml") is False
    assert archivo.read_text() == "[]"


def test_sin_carpetas_no_escribe(tmp_path):
    archivo = tmp_path / "estaciones.json"
    (tmp_path / "vacia").mkdir()
    assert migrar_emisoras(archivo, tmp_path / "vacia", tmp_path / "c.toml") is False
    assert migrar_emisoras(archivo, tmp_path / "no-existe", tmp_path / "c.toml") is False
    assert not archivo.exists()


def test_sin_toml_migra_sin_dj(tmp_path, crear_mp3):
    crear_mp3(tmp_path / "m" / "A" / "a.mp3")
    archivo = tmp_path / "estaciones.json"
    assert migrar_emisoras(archivo, tmp_path / "m", tmp_path / "no-existe.toml") is True
    assert json.loads(archivo.read_text()) == [{"nombre": "A", "fuente": {"carpeta": str(tmp_path / "m" / "A")}}]


def test_ajustes_de_una_estacion_sin_carpeta_avisan(tmp_path, crear_mp3, caplog):
    crear_mp3(tmp_path / "m" / "A" / "a.mp3")
    toml = tmp_path / "c.toml"
    toml.write_text('[dj.estaciones."Vieja"]\nvoz = "am_puck"\n')
    with caplog.at_level(logging.WARNING, logger="cassette_fm"):
        migrar_emisoras(tmp_path / "estaciones.json", tmp_path / "m", toml)
    assert "Vieja" in caplog.text


# --- catálogo ---

def montar(tmp_path, crear_mp3, toml=""):
    musica = tmp_path / "musica"
    crear_mp3(musica / "A" / "a.mp3")
    crear_mp3(musica / "B" / "b.mp3")
    rutas = Rutas(config=tmp_path / "cfg" / "config.toml", estado=tmp_path / "st" / "e.json",
                  cache=tmp_path / "ca" / "d.json", runtime=tmp_path / "run")
    rutas.config.parent.mkdir(parents=True, exist_ok=True)
    rutas.config.write_text(f'raiz_musica = "{musica}"\n' + toml)
    return Catalogo(cargar_config(rutas.config), rutas), rutas, musica


def test_el_catalogo_pasa_publicar_a_la_estacion(tmp_path, crear_mp3):
    cat, rutas, musica = montar(tmp_path, crear_mp3)
    rutas.emisoras.write_text(json.dumps([{"nombre": "Priv", "fuente": {"carpeta": str(musica / "A")}, "publicar": False},
                                          {"nombre": "Pub", "fuente": {"carpeta": str(musica / "B")}}]))
    assert {e.nombre: e.publicar for e in cat.escanear()} == {"Priv": False, "Pub": True}


def test_el_catalogo_pasa_peticiones_a_la_estacion(tmp_path, crear_mp3):
    cat, rutas, musica = montar(tmp_path, crear_mp3)
    rutas.emisoras.write_text(json.dumps([{"nombre": "Cerrada", "fuente": {"carpeta": str(musica / "A")}, "peticiones": False},
                                          {"nombre": "Abierta", "fuente": {"carpeta": str(musica / "B")}}]))
    assert {e.nombre: e.peticiones for e in cat.escanear()} == {"Cerrada": False, "Abierta": True}


def test_rutas_emisoras_esta_al_lado_del_config(tmp_path):
    r = Rutas(config=tmp_path / "x" / "config.toml", estado=tmp_path / "e", cache=tmp_path / "c", runtime=tmp_path)
    assert r.emisoras == tmp_path / "x" / "estaciones.json"
    assert r.secreto_piezas == tmp_path / "x" / "piezas.secreto"


def test_catalogo_migra_escanea_y_da_el_dj(tmp_path, crear_mp3):
    cat, rutas, _ = montar(tmp_path, crear_mp3, '[dj]\nvoz = "af_heart"\n[dj.estaciones."B"]\nvoz = "am_onyx"\n')
    assert [e.nombre for e in cat.escanear()] == ["A", "B"]
    assert rutas.emisoras.exists()
    assert cat.configuracion_dj("B").voz == "am_onyx"
    assert cat.configuracion_dj("A").voz == "af_heart" and cat.configuracion_dj("X").voz == "af_heart"


def test_catalogo_relee_el_json_en_cada_escaneo(tmp_path, crear_mp3):
    cat, rutas, musica = montar(tmp_path, crear_mp3)
    cat.escanear()
    rutas.emisoras.write_text(json.dumps([
        {"nombre": "B", "fuente": {"carpeta": str(musica / "B")}, "dj": {"voz": "am_puck"}},
        {"nombre": "A", "fuente": {"carpeta": str(musica / "A")}}]))
    assert [e.nombre for e in cat.escanear()] == ["B", "A"]
    assert cat.configuracion_dj("B").voz == "am_puck"


def test_catalogo_con_json_roto_lanza_y_conserva_lo_anterior(tmp_path, crear_mp3):
    cat, rutas, musica = montar(tmp_path, crear_mp3)
    rutas.emisoras.parent.mkdir(parents=True, exist_ok=True)
    rutas.emisoras.write_text(json.dumps([{"nombre": "A", "fuente": {"carpeta": str(musica / "A")},
                                           "dj": {"voz": "am_puck"}}]))
    cat.escanear()
    rutas.emisoras.write_text("[{")
    with pytest.raises(ErrorConfig, match="estaciones.json"):
        cat.escanear()
    assert cat.configuracion_dj("A").voz == "am_puck"


def test_catalogo_omite_spotify_con_aviso(tmp_path, crear_mp3, caplog):
    cat, rutas, musica = montar(tmp_path, crear_mp3)
    rutas.emisoras.parent.mkdir(parents=True, exist_ok=True)
    rutas.emisoras.write_text(json.dumps([{"nombre": "Sing", "fuente": {"spotify": f"spotify:playlist:{PLAYLIST}"}},
                                          {"nombre": "A", "fuente": {"carpeta": str(musica / "A")}}]))
    with caplog.at_level(logging.WARNING, logger="cassette_fm"):
        assert [e.nombre for e in cat.escanear()] == ["A"]
    assert "Sing" in caplog.text and "Spotify" in caplog.text


def test_catalogo_avisa_que_dj_estaciones_del_toml_se_ignora(tmp_path, crear_mp3, caplog):
    cat, rutas, musica = montar(tmp_path, crear_mp3, '[dj.estaciones."A"]\nvoz = "am_onyx"\n')
    rutas.emisoras.parent.mkdir(parents=True, exist_ok=True)
    rutas.emisoras.write_text(json.dumps([{"nombre": "A", "fuente": {"carpeta": str(musica / "A")}}]))
    with caplog.at_level(logging.WARNING, logger="cassette_fm"):
        cat.escanear()
        cat.escanear()
    assert caplog.text.count("[dj.estaciones]") == 1
    assert cat.configuracion_dj("A").voz != "am_onyx"


def test_tilde_sin_barra_es_error_de_config(tmp_path):
    a = escribir(tmp_path, [{"nombre": "A", "fuente": {"carpeta": "~Música/Lentos"}}])
    with pytest.raises(ErrorConfig, match="barra"):
        leer_emisoras(a, ConfigDJ())


# --- emisoras de Spotify ---

class CatalogoSpotifyFalso:
    def __init__(self, respuestas, imagenes=None):
        self.respuestas = respuestas
        self.imagenes = imagenes or {}
        self.pedidas = []

    def imagen(self, playlist):
        return self.imagenes.get(playlist)

    def pistas(self, playlist, solo_cache=False):
        self.pedidas.append((playlist, solo_cache) if solo_cache else playlist)
        r = self.respuestas[(playlist, "cache")] if solo_cache else self.respuestas[playlist]
        if isinstance(r, Exception):
            raise r
        return r


def pistas_spotify(n):
    from cassette_fm.biblioteca import Pista
    return tuple(Pista(ruta=None, duracion=200.0, titulo=f"A - T{i}", fuente="spotify", artista="A",
                       cancion=f"T{i}", uri=f"spotify:track:{i:022d}") for i in range(n))


OTRA = "37i9dQZF1DXcBWIGoYBM5M"


def montar_spotify(tmp_path, crear_mp3, respuestas, reproduce=False, imagenes=None, logos=None, icono_sing=None):
    cat, rutas, musica = montar(tmp_path, crear_mp3)
    rutas.emisoras.parent.mkdir(parents=True, exist_ok=True)
    rutas.emisoras.write_text(json.dumps([
        {"nombre": "Sing", "fuente": {"spotify": f"spotify:playlist:{PLAYLIST}"}, "dj": {"voz": "af_heart"},
         **({"icono": icono_sing} if icono_sing else {})},
        {"nombre": "A", "fuente": {"carpeta": str(musica / "A")}},
        {"nombre": "Ajena", "fuente": {"spotify": f"spotify:playlist:{OTRA}"}}]))
    falso = CatalogoSpotifyFalso(respuestas, imagenes)
    return Catalogo(cargar_config(rutas.config), rutas, spotify=falso, reproduce_spotify=reproduce, logos=logos), falso


def test_catalogo_arma_la_emisora_spotify_y_en_4b_la_omite_con_aviso(tmp_path, crear_mp3, caplog):
    cat, falso = montar_spotify(tmp_path, crear_mp3, {PLAYLIST: pistas_spotify(12), OTRA: pistas_spotify(3)})
    with caplog.at_level(logging.INFO, logger="cassette_fm"):
        assert [e.nombre for e in cat.escanear()] == ["A"]
    assert falso.pedidas == [PLAYLIST, OTRA]
    assert "Sing" in caplog.text and "12 temas" in caplog.text and "4c" in caplog.text


def test_catalogo_con_reproduce_spotify_incluye_la_emisora_en_su_lugar(tmp_path, crear_mp3):
    cat, _ = montar_spotify(tmp_path, crear_mp3, {PLAYLIST: pistas_spotify(12), OTRA: pistas_spotify(3)}, reproduce=True)
    estaciones = cat.escanear()
    assert [(e.nombre, e.fuente, len(e.pistas)) for e in estaciones] == [("Sing", "spotify", 12), ("A", "carpeta", 1),
                                                                         ("Ajena", "spotify", 3)]


def test_catalogo_error_de_spotify_omite_solo_esa_emisora(tmp_path, crear_mp3, caplog):
    from cassette_fm.spotify.api import ErrorSpotify
    error = ErrorSpotify("la playlist «X» no es tuya: Spotify no deja leer sus temas; copiala a una playlist propia", 403)
    cat, _ = montar_spotify(tmp_path, crear_mp3, {PLAYLIST: pistas_spotify(12), OTRA: error}, reproduce=True)
    with caplog.at_level(logging.WARNING, logger="cassette_fm"):
        assert [e.nombre for e in cat.escanear()] == ["Sing", "A"]
    assert "Ajena" in caplog.text and "no es tuya" in caplog.text


def test_catalogo_playlist_sin_temas_avisa(tmp_path, crear_mp3, caplog):
    cat, _ = montar_spotify(tmp_path, crear_mp3, {PLAYLIST: (), OTRA: pistas_spotify(3)}, reproduce=True)
    with caplog.at_level(logging.WARNING, logger="cassette_fm"):
        assert [e.nombre for e in cat.escanear()] == ["A", "Ajena"]
    assert "Sing" in caplog.text and "no tiene temas" in caplog.text


def test_catalogo_dj_de_la_emisora_spotify_disponible(tmp_path, crear_mp3):
    cat, _ = montar_spotify(tmp_path, crear_mp3, {PLAYLIST: pistas_spotify(1), OTRA: pistas_spotify(1)})
    cat.escanear()
    assert cat.configuracion_dj("Sing").voz == "af_heart"


def test_sin_red_las_demas_playlists_salen_de_la_cache_sin_esperar(tmp_path, crear_mp3, caplog):
    from cassette_fm.spotify.api import ErrorSpotify
    cat, falso = montar_spotify(tmp_path, crear_mp3, {PLAYLIST: ErrorSpotify("Spotify no responde (timed out)"),
                                                      (OTRA, "cache"): pistas_spotify(3)}, reproduce=True)
    with caplog.at_level(logging.WARNING, logger="cassette_fm"):
        assert [e.nombre for e in cat.escanear()] == ["A", "Ajena"]
    assert falso.pedidas == [PLAYLIST, (OTRA, True)]


def test_un_error_inesperado_de_spotify_no_tumba_a_las_locales(tmp_path, crear_mp3, caplog):
    cat, _ = montar_spotify(tmp_path, crear_mp3, {PLAYLIST: OSError("disco lleno"), OTRA: pistas_spotify(3)},
                            reproduce=True)
    with caplog.at_level(logging.ERROR, logger="cassette_fm"):
        assert [e.nombre for e in cat.escanear()] == ["A", "Ajena"]
    assert "Sing" in caplog.text


# --- logos ---

def test_icono_relativo_se_resuelve_contra_la_carpeta(tmp_path):
    a = escribir(tmp_path, [{"nombre": "A", "fuente": {"carpeta": "/m"}, "icono": "iconos/p.png"},
                            {"nombre": "B", "fuente": {"carpeta": "/m"}, "icono": "/abs/b.svg"},
                            {"nombre": "C", "fuente": {"carpeta": "/m"}}])
    assert [e.icono for e in leer_emisoras(a, ConfigDJ())] == [tmp_path / "iconos" / "p.png", Path("/abs/b.svg"), None]


@pytest.mark.parametrize("icono", [3, "", "   "])
def test_icono_que_no_es_texto_es_error(tmp_path, icono):
    a = escribir(tmp_path, [{"nombre": "A", "fuente": {"carpeta": "/m"}, "icono": icono}])
    with pytest.raises(ErrorConfig, match="icono"):
        leer_emisoras(a, ConfigDJ())


def test_iconos_solo_los_que_existen(tmp_path, crear_mp3, caplog):
    cat, rutas, musica = montar(tmp_path, crear_mp3)
    (rutas.emisoras.parent / "iconos").mkdir()
    (rutas.emisoras.parent / "iconos" / "a.png").write_bytes(b"png")
    rutas.emisoras.write_text(json.dumps([
        {"nombre": "A", "fuente": {"carpeta": str(musica / "A")}, "icono": "iconos/a.png"},
        {"nombre": "B", "fuente": {"carpeta": str(musica / "B")}, "icono": "iconos/falta.png"}]))
    with caplog.at_level(logging.WARNING, logger="cassette_fm"):
        cat.escanear()
        cat.escanear()
    assert cat.iconos() == {"A": str(rutas.emisoras.parent / "iconos" / "a.png")}
    avisos = [r for r in caplog.records if "falta.png" in r.getMessage()]
    assert len(avisos) == 1


class LogosFalsos:
    """Como LogosPlaylists: el logo de cada playlist es `<carpeta>/<id>.png` y se crea al sincronizar."""

    def __init__(self, carpeta):
        self.carpeta = carpeta
        self.sincronizadas, self.limpiezas = [], []

    def ruta(self, playlist):
        archivo = self.carpeta / f"{playlist}.png"
        return archivo if archivo.is_file() else None

    def sincronizar(self, playlist, url):
        self.sincronizadas.append((playlist, url))
        archivo = self.carpeta / f"{playlist}.png"
        if url is None:
            archivo.unlink(missing_ok=True)
            return None
        self.carpeta.mkdir(parents=True, exist_ok=True)
        archivo.write_bytes(url.encode())
        return archivo

    def limpiar(self, en_uso):
        self.limpiezas.append(set(en_uso))


IMG = "https://image-cdn-ak.spotifycdn.com/image/sing"


def test_emisora_de_spotify_sin_logo_usa_la_imagen_de_su_playlist(tmp_path, crear_mp3):
    logos = LogosFalsos(tmp_path / "logos")
    cat, _ = montar_spotify(tmp_path, crear_mp3, {PLAYLIST: pistas_spotify(2), OTRA: pistas_spotify(2)},
                            reproduce=True, imagenes={PLAYLIST: IMG}, logos=logos)
    cat.escanear()
    assert cat.iconos() == {"Sing": str(tmp_path / "logos" / f"{PLAYLIST}.png")}       # "Ajena" no tiene imagen
    assert logos.sincronizadas == [(PLAYLIST, IMG), (OTRA, None)]
    assert logos.limpiezas == [{PLAYLIST, OTRA}]


def test_el_logo_puesto_a_mano_manda_y_no_se_sincroniza(tmp_path, crear_mp3):
    logos = LogosFalsos(tmp_path / "logos")
    cat, _ = montar_spotify(tmp_path, crear_mp3, {PLAYLIST: pistas_spotify(2), OTRA: pistas_spotify(2)},
                            reproduce=True, imagenes={PLAYLIST: IMG}, logos=logos, icono_sing="iconos/mio.png")
    (tmp_path / "cfg" / "iconos").mkdir()
    (tmp_path / "cfg" / "iconos" / "mio.png").write_bytes(b"png")
    cat.escanear()
    assert cat.iconos() == {"Sing": str(tmp_path / "cfg" / "iconos" / "mio.png")}
    assert [p for p, _ in logos.sincronizadas] == [OTRA]
    assert logos.limpiezas == [{PLAYLIST, OTRA}]        # el automático no se borra: vuelve si se saca el manual


def test_sin_red_usa_el_logo_que_ya_estaba_sin_intentar_bajarlo(tmp_path, crear_mp3):
    from cassette_fm.spotify.api import ErrorSpotify
    logos = LogosFalsos(tmp_path / "logos")
    (tmp_path / "logos").mkdir()
    (tmp_path / "logos" / f"{PLAYLIST}.png").write_bytes(b"png")
    cat, _ = montar_spotify(tmp_path, crear_mp3, {PLAYLIST: ErrorSpotify("Spotify no responde (timed out)"),
                                                  (OTRA, "cache"): pistas_spotify(3)},
                            reproduce=True, imagenes={PLAYLIST: IMG}, logos=logos)
    cat.escanear()
    assert cat.iconos() == {"Sing": str(tmp_path / "logos" / f"{PLAYLIST}.png")} and logos.sincronizadas == []


def test_un_error_con_los_logos_no_tumba_el_escaneo(tmp_path, crear_mp3, caplog):
    class LogosRotos(LogosFalsos):
        def sincronizar(self, playlist, url):
            raise RuntimeError("se rompió")
    cat, _ = montar_spotify(tmp_path, crear_mp3, {PLAYLIST: pistas_spotify(2), OTRA: pistas_spotify(2)},
                            reproduce=True, imagenes={PLAYLIST: IMG}, logos=LogosRotos(tmp_path / "logos"))
    with caplog.at_level(logging.ERROR, logger="cassette_fm"):
        assert [e.nombre for e in cat.escanear()] == ["Sing", "A", "Ajena"]
    assert cat.iconos() == {} and "Sing" in caplog.text


def test_posicion_de_la_voz_por_emisora(tmp_path):
    a = escribir(tmp_path, [{"nombre": "Lentos", "fuente": {"carpeta": "/m"}, "dj": {"posicion_voz": "final"}},
                            {"nombre": "Otra", "fuente": {"carpeta": "/o"}}])
    lentos, otra = leer_emisoras(a, ConfigDJ(posicion_voz="entre"))
    assert lentos.dj.posicion_voz == "final" and otra.dj.posicion_voz == "entre"
    mala = escribir(tmp_path, [{"nombre": "X", "fuente": {"carpeta": "/m"}, "dj": {"posicion_voz": "medio"}}])
    with pytest.raises(ErrorConfig):
        leer_emisoras(mala, ConfigDJ())
