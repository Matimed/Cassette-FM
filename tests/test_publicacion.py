import hashlib
import json
import logging
from pathlib import Path

from cassette_relay.cadenas import validar_agenda, validar_cadena

from cassette_fm import publicacion
from cassette_fm.biblioteca import Estacion, Pedido, Pista
from cassette_fm.config import ConfigDJ


def uri(n: int) -> str:
    return f"spotify:track:{n:022d}"


def tema(n: int, **campos) -> Pista:
    datos = dict(ruta=None, duracion=180.0 + n, titulo=f"Artista {n} - Tema {n}", fuente="spotify",
                 artista=f"Artista {n}", cancion=f"Tema {n}", album=f"Disco {n}", isrc=f"ISRC{n:08d}", uri=uri(n))
    return Pista(**(datos | campos))


def spotify(nombre, *pistas, **campos) -> Estacion:
    return Estacion(nombre, tuple(pistas), fuente="spotify", **campos)


def dj_de(nombre):
    return ConfigDJ(voz="ef_dora" if nombre == "Rock" else "af_heart", idioma="es" if nombre == "Rock" else "en")


def test_cadena_solo_spotify_y_version_estable():
    carpeta = Estacion("Carpeta", (Pista(ruta=Path("/m/a.mp3"), duracion=100.0, titulo="Local"),))
    estaciones = [spotify("Rock", tema(2), tema(1)), carpeta, spotify("Jazz", tema(3))]
    c = publicacion.cadena(estaciones, dj_de)
    assert [e["nombre"] for e in c["emisoras"]] == ["Rock", "Jazz"]
    rock = c["emisoras"][0]
    assert rock["dj"] == {"voz": "ef_dora", "idioma": "es"}
    assert [t["uri"] for t in rock["temas"]] == [uri(2), uri(1)]          # el orden de la emisora
    assert rock["temas"][0] == {"uri": uri(2), "duracion": 182.0, "titulo": "Artista 2 - Tema 2", "artista": "Artista 2",
                                "cancion": "Tema 2", "album": "Disco 2", "isrc": "ISRC00000002"}
    canonico = json.dumps(c["emisoras"], sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    assert c["version"] == hashlib.sha256(canonico.encode()).hexdigest()
    assert publicacion.cadena(list(estaciones), dj_de)["version"] == c["version"]      # el mismo contenido, la misma
    otra = [spotify("Rock", tema(2), tema(4)), carpeta, spotify("Jazz", tema(3))]
    assert publicacion.cadena(otra, dj_de)["version"] != c["version"]                  # un tema distinto, otra
    assert validar_cadena(c) is not None


def test_cadena_vacia_es_valida():
    c = publicacion.cadena([Estacion("Carpeta", ())], dj_de)
    assert c["emisoras"] == [] and validar_cadena(c) == []


def test_cadena_con_textos_largos_se_recorta_y_vale(caplog):
    caplog.set_level(logging.WARNING, logger="cassette_fm")
    largo = tema(1, titulo="T" * 400, artista="A" * 301, album="B" * 500, isrc="X" * 30)
    estaciones = [spotify("Larga", largo, tema(2, artista=None, cancion=None, album=None, isrc=None))]
    dj = lambda nombre: ConfigDJ(voz="v" * 60, idioma="es")
    c = publicacion.cadena(estaciones, dj)
    assert validar_cadena(c) is not None
    t = c["emisoras"][0]["temas"]
    assert len(t) == 2 and t[0]["titulo"] == "T" * 300 and t[0]["artista"] == "A" * 300 and t[0]["isrc"] == "X" * 20
    assert t[1]["artista"] is None and c["emisoras"][0]["dj"]["voz"] == "v" * 50
    assert "Larga" in caplog.text
    avisos = caplog.text.count("Larga")
    publicacion.cadena(estaciones, dj)
    assert caplog.text.count("Larga") == avisos                      # el aviso sale una vez


def test_cadena_saltea_temas_que_el_sitio_no_acepta(caplog):
    caplog.set_level(logging.WARNING, logger="cassette_fm")
    malos = [tema(1, uri="spotify:local:abc"), tema(2, uri=None), tema(3, duracion=0.0), tema(4, duracion=float("nan"))]
    c = publicacion.cadena([spotify("Mezcla", *malos, tema(5))], dj_de)
    assert [t["uri"] for t in c["emisoras"][0]["temas"]] == [uri(5)]
    assert validar_cadena(c) is not None and "Mezcla" in caplog.text


def test_cadena_respeta_los_topes_del_sitio(caplog):
    caplog.set_level(logging.WARNING, logger="cassette_fm")
    muchas = [spotify(f"E{i}", tema(i)) for i in range(publicacion.MAX_EMISORAS + 3)]
    c = publicacion.cadena(muchas + [spotify("N" * 101, tema(1))], dj_de)
    assert len(c["emisoras"]) == publicacion.MAX_EMISORAS and validar_cadena(c) is not None
    enorme = spotify("Enorme", *(tema(i) for i in range(publicacion.MAX_TEMAS + 5)))
    c = publicacion.cadena([enorme], dj_de)
    assert len(c["emisoras"][0]["temas"]) == publicacion.MAX_TEMAS and validar_cadena(c) is not None


def test_agendas_con_pedidos():
    pedido = Pedido(tema(9, titulo="P" * 350), 1_800_000_000.5)
    sin_uri = Pedido(Pista(ruta=Path("/m/local.mp3"), duracion=90.0, titulo="Local"), 1_800_000_100.0)
    estaciones = [spotify("Rock", tema(1), corrimiento=42.5, pedidos=(pedido, sin_uri)), spotify("Jazz", tema(2)),
                  Estacion("Carpeta", (), corrimiento=3.0)]
    agendas = publicacion.agendas(estaciones)
    assert set(agendas) == {"Rock", "Jazz"}
    rock = agendas["Rock"]
    assert rock["corrimiento"] == 42.5
    assert rock["pedidos"] == [{"inicio": 1_800_000_000.5, "tema": {
        "uri": uri(9), "duracion": 189.0, "titulo": "P" * 300, "artista": "Artista 9", "cancion": "Tema 9",
        "album": "Disco 9", "isrc": "ISRC00000009"}}]                 # sin `ruta`, y el pedido sin URI no va
    canonico = json.dumps({"corrimiento": 42.5, "pedidos": rock["pedidos"]}, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"))
    assert rock["version"] == hashlib.sha256(canonico.encode()).hexdigest()
    assert agendas["Jazz"]["pedidos"] == [] and agendas["Jazz"]["corrimiento"] == 0.0
    assert publicacion.agendas(list(estaciones))["Rock"]["version"] == rock["version"]
    corrida = [spotify("Rock", tema(1), corrimiento=43.0, pedidos=(pedido,))]
    assert publicacion.agendas(corrida)["Rock"]["version"] != rock["version"]
    for nombre, agenda in agendas.items():
        assert validar_agenda({"emisora": nombre, **agenda}) is not None


def test_agendas_solo_de_las_emisoras_de_la_cadena():
    estaciones = [spotify("N" * 101, tema(1))] + [spotify(f"E{i}", tema(i)) for i in range(publicacion.MAX_EMISORAS + 1)]
    nombres = [e["nombre"] for e in publicacion.cadena(estaciones, dj_de)["emisoras"]]
    assert list(publicacion.agendas(estaciones)) == nombres
