import hashlib
import json
import logging
from pathlib import Path

from cassette_relay.cadenas import validar_agenda, validar_cadena

import pytest

from cassette_fm import piezas, publicacion
from cassette_fm.biblioteca import Estacion, Pedido, Pista
from cassette_fm.config import ConfigDJ, Frecuencia
from cassette_fm.dj_publicado import publicar_dj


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
    assert rock["dj"] == publicar_dj(dj_de("Rock"), None)
    assert rock["dj"]["voz"] == "ef_dora" and rock["dj"]["idioma"] == "es"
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
    assert validar_cadena(c) is not None and "Mezcla" in caplog.text and "URI" in caplog.text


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


# --- emisoras de carpetas (MP3) ---

SECRETO = b"s" * 32


@pytest.fixture(autouse=True)
def _avisos_nuevos(monkeypatch):
    monkeypatch.setattr(publicacion, "_avisados", set())


def mp3(nombre: str, duracion: float = 200.0, **campos) -> Pista:
    datos = dict(ruta=Path(f"/m/Rock/{nombre}.mp3"), duracion=duracion, titulo=f"Artista - {nombre}", artista="Artista",
                 cancion=nombre, album="Disco", isrc=None)
    return Pista(**(datos | campos))


def carpeta(nombre, *pistas, **campos) -> Estacion:
    return Estacion(nombre, tuple(pistas), **campos)


def test_cadena_publica_las_de_carpetas_sin_rutas():
    estaciones = [carpeta("Rock", mp3("zeta", 181.1), mp3("alfa", 203.37), mp3("beta", 99.99)),
                  spotify("Jazz", tema(3))]
    c = publicacion.cadena(estaciones, dj_de, SECRETO)
    assert [(e["nombre"], e["tipo"]) for e in c["emisoras"]] == [("Rock", "mp3"), ("Jazz", "spotify")]
    texto = json.dumps(c, ensure_ascii=False)
    assert "/m/" not in texto and "alfa.mp3" not in texto and "Rock/" not in texto
    rock = c["emisoras"][0]
    orden = sorted(["zeta", "alfa", "beta"], key=lambda n: str(Path(f"/m/Rock/{n}.mp3")))
    assert [t["id"] for t in rock["temas"]] == [piezas.id_de(SECRETO, Path(f"/m/Rock/{n}.mp3")) for n in orden]
    assert rock["temas"][0] == {"id": piezas.id_de(SECRETO, Path("/m/Rock/alfa.mp3")), "duracion": 203.37,
                                "titulo": "Artista - alfa", "artista": "Artista", "cancion": "alfa", "album": "Disco",
                                "isrc": None}
    assert all("uri" not in t for t in rock["temas"])
    assert rock["dj"] == publicar_dj(dj_de("Rock"), None)
    assert c["emisoras"][1]["tipo"] == "spotify" and "uri" in c["emisoras"][1]["temas"][0]


def test_cadena_no_publica_el_nombre_del_archivo_de_un_tema_sin_tag_de_titulo():
    # sin tag de título, el escaneo deja el nombre del archivo (sin extensión) como título
    sin_tag = mp3("Mi Secreto - pista 01", titulo="Mi Secreto - pista 01", artista=None, cancion=None)
    c = publicacion.cadena([carpeta("Rock", sin_tag, mp3("b"))], dj_de, SECRETO)
    texto = json.dumps(c, ensure_ascii=False)
    assert "Mi Secreto" not in texto and "pista 01" not in texto
    assert {t["titulo"] for t in c["emisoras"][0]["temas"]} == {publicacion.SIN_TITULO, "Artista - b"}


def test_cadena_ordena_los_temas_por_clave_aunque_lleguen_desordenados():
    c = publicacion.cadena([carpeta("Rock", mp3("b"), mp3("c"), mp3("a"))], dj_de, SECRETO)
    ids = [t["id"] for t in c["emisoras"][0]["temas"]]
    assert ids == [piezas.id_de(SECRETO, Path(f"/m/Rock/{n}.mp3")) for n in "abc"]


def test_cadena_sin_secreto_no_publica_mp3(caplog):
    caplog.set_level(logging.WARNING, logger="cassette_fm")
    estaciones = [carpeta("Rock", mp3("a")), spotify("Jazz", tema(3))]
    c = publicacion.cadena(estaciones, dj_de, None)
    assert [e["nombre"] for e in c["emisoras"]] == ["Jazz"]
    assert publicacion.cadena(estaciones, dj_de)["emisoras"] == c["emisoras"]       # el secreto es opcional
    assert caplog.text.count("almacenamiento de piezas") == 1                       # avisa una sola vez


def test_cadena_no_publica_las_que_dicen_publicar_false():
    estaciones = [carpeta("Privada", mp3("a"), publicar=False), carpeta("Rock", mp3("b"))]
    c = publicacion.cadena(estaciones, dj_de, SECRETO)
    assert [e["nombre"] for e in c["emisoras"]] == ["Rock"]
    assert list(publicacion.agendas(estaciones, SECRETO)) == ["Rock"]


def test_la_cadena_publica_peticiones_y_el_sitio_la_acepta():
    c = publicacion.cadena([spotify("Rock", tema(1)), spotify("Jazz", tema(2), peticiones=False)], dj_de)
    assert [e["peticiones"] for e in c["emisoras"]] == [True, False]
    emisoras = validar_cadena(c)
    assert [e["catalogo"]["peticiones"] for e in emisoras] == [True, False]


def test_peticiones_cambia_la_version_de_la_cadena():
    abierta = publicacion.cadena([spotify("Rock", tema(1))], dj_de)
    cerrada = publicacion.cadena([spotify("Rock", tema(1), peticiones=False)], dj_de)
    assert abierta["version"] != cerrada["version"]


def test_cadena_mp3_con_tema_largo_lo_incluye():
    c = publicacion.cadena([carpeta("Rock", mp3("corto"), mp3("largo", 5000.0))], dj_de, SECRETO)
    assert 5000.0 in [t["duracion"] for t in c["emisoras"][0]["temas"]]            # nunca se saca del catálogo


def test_cadena_mp3_con_mas_de_10000_temas_no_se_publica(caplog):
    caplog.set_level(logging.WARNING, logger="cassette_fm")
    enorme = carpeta("Enorme", *(mp3(f"t{i:05d}") for i in range(publicacion.MAX_TEMAS + 1)))
    justo = carpeta("Justo", *(mp3(f"t{i:05d}") for i in range(publicacion.MAX_TEMAS)))
    c = publicacion.cadena([enorme, justo], dj_de, SECRETO)
    assert [e["nombre"] for e in c["emisoras"]] == ["Justo"] and len(c["emisoras"][0]["temas"]) == publicacion.MAX_TEMAS
    assert "Enorme" in caplog.text
    assert list(publicacion.agendas([enorme, justo], SECRETO)) == ["Justo"]


@pytest.mark.parametrize("mala", [0.0, -3.0, float("nan"), float("inf")])
def test_cadena_mp3_con_un_tema_sin_duracion_valida_no_publica_la_emisora_entera(caplog, mala):
    caplog.set_level(logging.WARNING, logger="cassette_fm")
    rota = carpeta("Rota", mp3("a"), mp3("b", mala), mp3("c"))          # sacar el tema desfasaría al oyente
    c = publicacion.cadena([rota, carpeta("Sana", mp3("a")), spotify("Jazz", tema(3))], dj_de, SECRETO)
    assert [e["nombre"] for e in c["emisoras"]] == ["Sana", "Jazz"]
    assert "Rota" in caplog.text and "duración" in caplog.text and "URI" not in caplog.text
    assert "/m/" not in caplog.text and "b.mp3" not in caplog.text                  # el aviso no dice qué archivo es
    assert set(publicacion.agendas([rota, carpeta("Sana", mp3("a"))], SECRETO)) == {"Sana"}
    assert caplog.text.count("Rota") == 1                                           # un aviso, no uno por llamada
    assert validar_cadena(c) is not None


def test_cadena_cuenta_las_dos_fuentes_juntas_contra_el_tope():
    muchas = [carpeta(f"C{i}", mp3("a")) for i in range(60)] + [spotify(f"S{i}", tema(i)) for i in range(60)]
    c = publicacion.cadena(muchas, dj_de, SECRETO)
    assert len(c["emisoras"]) == publicacion.MAX_EMISORAS
    assert [e["tipo"] for e in c["emisoras"]].count("mp3") == 60


def test_cadena_mp3_cambia_de_version_si_cambia_el_secreto():
    estaciones = [carpeta("Rock", mp3("a"))]
    assert (publicacion.cadena(estaciones, dj_de, SECRETO)["version"]
            != publicacion.cadena(estaciones, dj_de, b"t" * 32)["version"])


def test_agendas_mp3_salen_sin_pedidos():
    pedido = Pedido(mp3("pedida"), 1_800_000_000.5)
    estaciones = [carpeta("Rock", mp3("a"), corrimiento=12.5, pedidos=(pedido,)), spotify("Jazz", tema(3))]
    agendas = publicacion.agendas(estaciones, SECRETO)
    assert set(agendas) == {"Rock", "Jazz"}
    assert agendas["Rock"]["corrimiento"] == 12.5 and agendas["Rock"]["pedidos"] == []
    assert "/m/" not in json.dumps(agendas)
    canonico = json.dumps({"corrimiento": 12.5, "pedidos": []}, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"))
    assert agendas["Rock"]["version"] == hashlib.sha256(canonico.encode()).hexdigest()


def test_la_publicacion_de_spotify_solo_suma_el_tipo():
    estaciones = [spotify("Rock", tema(2), tema(1)), spotify("Jazz", tema(3))]
    c = publicacion.cadena(estaciones, dj_de, SECRETO)
    assert [e["tipo"] for e in c["emisoras"]] == ["spotify", "spotify"]
    sin = [{k: v for k, v in e.items() if k not in ("tipo", "peticiones")} for e in c["emisoras"]]
    assert sin == [{"nombre": "Rock", "temas": c["emisoras"][0]["temas"], "dj": publicar_dj(dj_de("Rock"), None)},
                   {"nombre": "Jazz", "temas": c["emisoras"][1]["temas"], "dj": publicar_dj(dj_de("Jazz"), None)}]
    assert validar_cadena(c) is not None                                           # el sitio de hoy ignora `tipo`


def test_la_cadena_publica_la_config_del_dj_de_cada_emisora():
    dj = lambda nombre: ConfigDJ(voz="ef_dora", idioma="es", personalidad=f"de {nombre}", velocidad=1.1,
                                 frecuencia=Frecuencia("minutos", 4, 6), posicion_voz="final")
    c = publicacion.cadena([spotify("Rock", tema(1)), spotify("Jazz", tema(2))], dj)
    assert c["emisoras"][0]["dj"]["personalidad"] == "de Rock" and c["emisoras"][1]["dj"]["personalidad"] == "de Jazz"
    assert c["emisoras"][0]["dj"]["frecuencia"] == {"modo": "minutos", "min": 4, "max": 6}
    guardadas = validar_cadena(c)
    assert [e["catalogo"]["dj"] for e in guardadas] == [e["dj"] for e in c["emisoras"]]


def test_la_cadena_publica_la_ubicacion_con_un_decimal():
    c = publicacion.cadena([spotify("Rock", tema(1))], dj_de, ubicacion=(-34.6037, -58.3816))
    assert c["emisoras"][0]["dj"]["ubicacion"] == {"lat": -34.6, "lon": -58.4}
    assert validar_cadena(c)[0]["catalogo"]["dj"]["ubicacion"] == {"lat": -34.6, "lon": -58.4}
    assert publicacion.cadena([spotify("Rock", tema(1))], dj_de)["emisoras"][0]["dj"]["ubicacion"] is None


def test_la_cadena_publica_la_zona_del_dueno():
    c = publicacion.cadena([spotify("Rock", tema(1))], dj_de, zona="America/Argentina/Buenos_Aires")
    assert c["emisoras"][0]["dj"]["zona"] == "America/Argentina/Buenos_Aires"
    assert validar_cadena(c)[0]["catalogo"]["dj"]["zona"] == "America/Argentina/Buenos_Aires"
    assert publicacion.cadena([spotify("Rock", tema(1))], dj_de)["emisoras"][0]["dj"]["zona"] is None
    assert (c["version"] != publicacion.cadena([spotify("Rock", tema(1))], dj_de)["version"])


def test_cambiar_el_dj_cambia_la_version_de_la_cadena():
    base = publicacion.cadena([spotify("Rock", tema(1))], dj_de)["version"]
    otro = publicacion.cadena([spotify("Rock", tema(1))], lambda n: ConfigDJ(voz="ef_dora", idioma="es",
                                                                           posicion_voz="inicio"))["version"]
    con_ubicacion = publicacion.cadena([spotify("Rock", tema(1))], dj_de, ubicacion=(1.0, 2.0))["version"]
    assert len({base, otro, con_ubicacion}) == 3


def test_lo_de_quien_escucha_no_cambia_la_cadena():
    base = publicacion.cadena([spotify("Rock", tema(1))], dj_de)["version"]
    otra = publicacion.cadena([spotify("Rock", tema(1))], lambda n: ConfigDJ(
        voz="ef_dora", idioma="es", ganancia_voz_db=0.0, nivel_musica_con_voz=0.2, url="http://x"))["version"]
    assert base == otra
