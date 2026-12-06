"""Qué le publica la PC al sitio para crear emisoras desde la web (`origenes`): nombres e ids, nunca rutas."""
import json
import os

import pytest

from cassette_fm.config import Config, Rutas
from cassette_fm.origenes_web import (MAX_CARPETAS, carpetas_libres, id_de_carpeta, mensaje_origenes, tiene_musica,
                                      voces_publicables)

ALIAS = {"puck": "am_puck", "dora": "ef_dora", "siwis": "ff_siwis"}      # siwis habla francés: no sirve


def _con_musica(base, *partes):
    carpeta = base.joinpath(*partes)
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / "uno.mp3").write_bytes(b"x")
    return carpeta


def test_lista_las_subcarpetas_con_musica_ordenadas_por_nombre(tmp_path):
    for nombre in ("Zeta", "árbol", "Beta"):
        _con_musica(tmp_path, nombre)
    (tmp_path / "Fotos").mkdir()
    (tmp_path / "Fotos" / "a.jpg").write_bytes(b"x")
    (tmp_path / "suelto.mp3").write_bytes(b"x")
    assert [c.nombre for c in carpetas_libres(tmp_path, [])] == ["árbol", "Beta", "Zeta"]


def test_el_id_es_el_hash_de_la_ruta_resuelta_y_no_la_deja_ver(tmp_path):
    carpeta = _con_musica(tmp_path, "Rock")
    (c,) = carpetas_libres(tmp_path, [])
    assert c.id == id_de_carpeta(carpeta.resolve()) and len(c.id) == 16 and set(c.id) <= set("0123456789abcdef")
    assert c.ruta == carpeta.resolve()


def test_salta_las_ocultas_y_las_que_ya_son_de_una_emisora(tmp_path):
    _con_musica(tmp_path, ".oculta")
    _con_musica(tmp_path, "Libre")
    usada = _con_musica(tmp_path, "Usada")
    emisoras = [{"nombre": "U", "fuente": {"carpeta": str(usada)}}, {"nombre": "S", "fuente": {"spotify": "x"}}]
    assert [c.nombre for c in carpetas_libres(tmp_path, emisoras)] == ["Libre"]


def test_busca_la_subcarpeta_con_musica_hasta_en_lo_hondo(tmp_path):
    _con_musica(tmp_path, "Rock", "Disco 1", "Lado A")
    assert [c.nombre for c in carpetas_libres(tmp_path, [])] == ["Rock"]


def test_un_symlink_que_sale_de_la_raiz_no_se_ofrece(tmp_path):
    raiz = tmp_path / "Musica"
    raiz.mkdir()
    afuera = _con_musica(tmp_path, "afuera")
    (raiz / "Fuga").symlink_to(afuera)
    (raiz / "Yo").symlink_to(raiz)                      # a la raíz misma: tampoco
    _con_musica(raiz, "Propia")
    assert [c.nombre for c in carpetas_libres(raiz, [])] == ["Propia"]


def test_un_symlink_a_otra_carpeta_de_la_raiz_va_con_la_ruta_resuelta_y_sin_repetirse(tmp_path):
    destino = _con_musica(tmp_path, "Rock")
    (tmp_path / "Alias").symlink_to(destino)
    carpetas = carpetas_libres(tmp_path, [])
    assert len(carpetas) == 1 and carpetas[0].ruta == destino.resolve()


@pytest.mark.parametrize("nombre", ["con\nsalto", "bidi‮atras", "ancho​cero", " con espacio", "x" * 201])
def test_no_ofrece_nombres_que_no_se_pueden_mostrar(tmp_path, nombre):
    try:
        _con_musica(tmp_path, nombre)
    except OSError:
        pytest.skip("el sistema de archivos no acepta ese nombre")
    assert carpetas_libres(tmp_path, []) == []


def test_no_ofrece_nombres_que_no_son_utf8(tmp_path):
    ruta = os.path.join(os.fsencode(tmp_path), b"mal\xff")
    os.mkdir(ruta)
    with open(os.path.join(ruta, b"a.mp3"), "wb") as f:
        f.write(b"x")
    assert carpetas_libres(tmp_path, []) == []


def test_tope_de_300_carpetas(tmp_path):
    for i in range(MAX_CARPETAS + 5):
        _con_musica(tmp_path, f"c{i:04d}")
    carpetas = carpetas_libres(tmp_path, [])
    assert len(carpetas) == MAX_CARPETAS and carpetas[0].nombre == "c0000"


def test_el_escaneo_corta_por_tiempo_y_devuelve_lo_que_alcanzo(tmp_path):
    for i in range(10):
        _con_musica(tmp_path, f"c{i}")
    tiempos = iter([0.0, 0.1, 0.2, 5.0, 5.0, 5.0, 5.0, 5.0, 5.0, 5.0, 5.0, 5.0, 5.0])
    carpetas = carpetas_libres(tmp_path, [], limite_segundos=1.0, reloj=lambda: next(tiempos))
    assert 0 < len(carpetas) < 10


def test_raiz_que_no_existe_no_ofrece_nada(tmp_path):
    assert carpetas_libres(tmp_path / "no-esta", []) == []


def test_las_voces_son_solo_alias_e_idioma_de_las_que_sirven():
    assert voces_publicables(ALIAS, []) == [{"alias": "puck", "idioma": "en"}, {"alias": "dora", "idioma": "es"}]


def test_no_ofrece_alias_con_caracteres_raros_ni_larguisimos():
    alias = {"bien": "am_puck", "mal\nalias": "af_sarah", "x" * 61: "ef_dora", "oculto‮": "am_puck"}
    assert [v["alias"] for v in voces_publicables(alias, [])] == ["bien"]


def test_el_mensaje_no_lleva_rutas_ni_los_usos_de_las_voces(tmp_path, monkeypatch):
    raiz = tmp_path / "Musica"
    carpeta = _con_musica(raiz, "Rock")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    (tmp_path / "xdg" / "cassette-dj").mkdir(parents=True)
    (tmp_path / "xdg" / "cassette-dj" / "config.toml").write_text('[voces]\ndora = "ef_dora"\n')
    rutas = Rutas(tmp_path / "c.toml", tmp_path / "s" / "e.json", tmp_path / "ca" / "d.json", tmp_path)
    rutas.emisoras.write_text(json.dumps([{"nombre": "Otra", "fuente": {"spotify": "spotify:playlist:x"},
                                           "dj": {"voz": "dora", "idioma": "es"}}]))
    mensaje = mensaje_origenes(Config(raiz_musica=raiz), rutas)
    assert mensaje == {"carpetas": [{"id": id_de_carpeta(carpeta.resolve()), "nombre": "Rock"}],
                       "voces": [{"alias": "dora", "idioma": "es"}]}
    assert str(tmp_path) not in json.dumps(mensaje)


def test_sin_cassette_dj_las_voces_van_vacias(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    rutas = Rutas(tmp_path / "c.toml", tmp_path / "s" / "e.json", tmp_path / "ca" / "d.json", tmp_path)
    assert mensaje_origenes(Config(raiz_musica=tmp_path / "nada"), rutas) == {"carpetas": [], "voces": []}


def test_con_estaciones_json_roto_no_ofrece_carpetas(tmp_path, monkeypatch):
    raiz = tmp_path / "Musica"
    _con_musica(raiz, "Rock")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    rutas = Rutas(tmp_path / "c.toml", tmp_path / "s" / "e.json", tmp_path / "ca" / "d.json", tmp_path)
    rutas.emisoras.write_text("{roto")
    assert mensaje_origenes(Config(raiz_musica=raiz), rutas)["carpetas"] == []


def test_tiene_musica_corta_en_el_tope_de_entradas_recorridas(tmp_path):
    carpeta = tmp_path / "Enorme"
    carpeta.mkdir()
    for i in range(60):
        (carpeta / f"foto{i:02}.jpg").write_bytes(b"x")
    (carpeta / "zzz.mp3").write_bytes(b"x")
    assert tiene_musica(carpeta) is True                    # con el tope por defecto lo encuentra
    assert tiene_musica(carpeta, limite_entradas=10) is False   # lo pasó sin ver audio: cuenta como «sin música»
    assert tiene_musica(tmp_path / "no-existe") is False


def test_tiene_musica_cuenta_tambien_las_subcarpetas(tmp_path):
    carpeta = tmp_path / "Profunda"
    for i in range(20):
        (carpeta / f"d{i:02}").mkdir(parents=True)
    (carpeta / "d19" / "tema.flac").write_bytes(b"x")
    assert tiene_musica(carpeta, limite_entradas=5) is False
    assert tiene_musica(carpeta) is True
