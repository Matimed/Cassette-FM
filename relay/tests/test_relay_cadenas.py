import asyncio
import copy
import dataclasses
import json
import logging
from unittest.mock import ANY

import pytest

from cassette_relay.almacen import AlmacenMemoria
from cassette_relay.cadenas import Cadenas, validar_agenda, validar_cadena
from cassette_relay.presencia import version as version_de
from cassette_relay.config import Ajustes
from ayudas_relay import ID_MP3, URI, agenda, cadena, emisora, emisora_mp3, tema, tema_mp3  # noqa: F401  (los usan los tests)
from test_relay_receptores import AJUSTES, PNG, Mundo, correr, esperar, recibir, se_cierra

def nueva(almacen=None, existe=None):
    almacen = almacen or AlmacenMemoria()
    return almacen, Cadenas(almacen, existe)


def correr_cadenas(escenario, existe=None):
    async def principal():
        almacen, cadenas = nueva(existe=existe)
        await cadenas.cargar()
        return await escenario(almacen, cadenas)
    return asyncio.run(principal())


# --- validación ---

def test_validar_cadena_deja_solo_lo_conocido():
    sucio = cadena("v1", emisora(extra="x", dj={"voz": "v", "idioma": "es", "mas": 1},
                                 temas=[tema(otro=1), tema(cancion=None, album=None, isrc=None, artista=None)]))
    sucio["basura"] = 1
    [e] = validar_cadena(sucio)
    assert e["nombre"] == "Rock"
    assert e["catalogo"]["tipo"] == "spotify"
    assert e["catalogo"]["dj"] == {"voz": "v", "idioma": "es"}
    assert e["catalogo"]["temas"][0] == tema()
    assert e["catalogo"]["temas"][1]["isrc"] is None and e["catalogo"]["temas"][1]["artista"] is None
    assert set(e) == {"nombre", "catalogo"}


def test_validar_cadena_mp3_se_guarda_con_tipo_e_ids():
    mp3 = emisora_mp3(temas=[tema_mp3(otro=1), tema_mp3("b" * 32, artista=None, cancion=None, album=None, isrc=None)])
    [e] = validar_cadena(cadena("v1", mp3))
    assert e["catalogo"]["tipo"] == "mp3"
    assert e["catalogo"]["temas"][0] == tema_mp3()
    assert e["catalogo"]["temas"][1] == tema_mp3("b" * 32, artista=None, cancion=None, album=None, isrc=None)
    assert all("uri" not in t for t in e["catalogo"]["temas"])


def test_validar_cadena_mezcla_spotify_y_mp3():
    [a, b] = validar_cadena(cadena("v1", emisora("Spot"), emisora_mp3("Carpeta")))
    assert (a["catalogo"]["tipo"], b["catalogo"]["tipo"]) == ("spotify", "mp3")


@pytest.mark.parametrize("mala", [
    {"version": "v", "emisoras": [emisora_mp3(temas=[tema_mp3("A" * 32)])]},                    # mayúsculas
    {"version": "v", "emisoras": [emisora_mp3(temas=[tema_mp3("a" * 31)])]},                    # 31 caracteres
    {"version": "v", "emisoras": [emisora_mp3(temas=[tema_mp3("a" * 33)])]},
    {"version": "v", "emisoras": [emisora_mp3(temas=[tema_mp3("g" * 32)])]},                    # no es hex
    {"version": "v", "emisoras": [emisora_mp3(temas=[tema_mp3(ID_MP3 + "\n")])]},
    {"version": "v", "emisoras": [emisora_mp3(temas=[tema_mp3(3)])]},
    {"version": "v", "emisoras": [emisora_mp3(temas=[tema_mp3(uri=URI)])]},                     # con uri además
    {"version": "v", "emisoras": [emisora_mp3(temas=[{k: v for k, v in tema_mp3().items() if k != "id"}])]},
    {"version": "v", "emisoras": [emisora_mp3(temas=[tema(uri=URI)])]},                         # uri en una MP3
    {"version": "v", "emisoras": [emisora_mp3(temas=[tema_mp3("a" * 32), tema_mp3("a" * 32)])]},  # ids repetidos
    {"version": "v", "emisoras": [emisora_mp3(temas=[tema_mp3(duracion=0)])]},
    {"version": "v", "emisoras": [emisora_mp3(temas=[tema_mp3(titulo=None)])]},
    {"version": "v", "emisoras": [emisora_mp3(temas=[tema_mp3(f"{i:032x}") for i in range(10001)])]},
    {"version": "v", "emisoras": [emisora("Bien"), emisora_mp3("Mal", temas=[tema_mp3("A" * 32)])]},   # una mala tira todo
], ids=["mayusculas", "31", "33", "no-hex", "salto", "no-str", "con-uri", "sin-id", "uri-en-mp3", "repetidos",
        "duracion-cero", "sin-titulo", "10001-temas", "una-mala-tira-todo"])
def test_validar_cadena_mp3_rechaza(mala):
    assert validar_cadena(mala) is None


def test_validar_cadena_admite_cadena_vacia():
    assert validar_cadena(cadena("v1", )) is not None
    assert validar_cadena({"version": "v1", "emisoras": []}) == []


@pytest.mark.parametrize("malo", [
    None, [], "x", 3,
    {"emisoras": []},
    {"version": "", "emisoras": []},
    {"version": 3, "emisoras": []},
    {"version": "v" * 201, "emisoras": []},
    {"version": "v", "emisoras": "no"},
    {"version": "v", "emisoras": [emisora(nombre=str(i)) for i in range(101)]},
    {"version": "v", "emisoras": [emisora("A"), emisora("A")]},
    {"version": "v", "emisoras": [emisora("")]},
    {"version": "v", "emisoras": [emisora("x" * 101)]},
    {"version": "v", "emisoras": [emisora(3)]},
    {"version": "v", "emisoras": ["no es un dict"]},
    {"version": "v", "emisoras": [emisora(dj="no")]},
    {"version": "v", "emisoras": [emisora(dj={"voz": "v"})]},
    {"version": "v", "emisoras": [emisora(dj={"voz": "v" * 51, "idioma": "es"})]},
    {"version": "v", "emisoras": [emisora(dj={"voz": "v", "idioma": 3})]},
    {"version": "v", "emisoras": [emisora(temas="no")]},
    {"version": "v", "emisoras": [emisora(temas=[tema()] * 10001)]},
    {"version": "v", "emisoras": [emisora(temas=["no"])]},
    {"version": "v", "emisoras": [{k: v for k, v in emisora().items() if k != "tipo"}]},      # sin tipo: protocolo 3
    {"version": "v", "emisoras": [emisora(tipo="otro")]},
    {"version": "v", "emisoras": [emisora(tipo=None)]},
    {"version": "v", "emisoras": [emisora(tipo=3)]},
    {"version": "v", "emisoras": [emisora(temas=[tema_mp3()])]},                                 # id en una de Spotify
    {"version": "v", "emisoras": [emisora(temas=[tema(uri="spotify:episode:" + "a" * 22)])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(uri="http://x.com/" + "a" * 22)])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(uri=URI + "\n")])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(uri="spotify:track:corta")])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(duracion=0)])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(duracion=-3)])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(duracion=float("nan"))])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(duracion=float("inf"))])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(duracion=True)])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(duracion="200")])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(duracion=10**400)])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(duracion=1e308)])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(duracion=86400.5)])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(titulo=None)])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(titulo="t" * 301)])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(artista="t" * 301)])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(cancion="t" * 301)])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(album="t" * 301)])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(isrc="I" * 21)])]},
    {"version": "v", "emisoras": [emisora(temas=[tema(isrc=5)])]},
    {"version": "v", "emisoras": [emisora(temas=[{k: v for k, v in tema().items() if k != "uri"}])]},
])
def test_validar_cadena_rechaza(malo):
    assert validar_cadena(malo) is None


DJ_COMPLETO = {"voz": "ef_dora", "idioma": "es", "velocidad": 1.2, "personalidad": "cálido",
               "frecuencia": {"modo": "minutos", "min": 5, "max": 9}, "posicion_voz": "entre",
               "fraccion_entre_min": 0.2, "fraccion_entre_max": 0.6, "final_antes_min_segundos": 0.5,
               "final_antes_max_segundos": 3.0, "duracion_maxima_segundos": 20, "retraso_voz_segundos": 2,
               "margen_minutos": 8, "recientes_cantidad": 4, "ubicacion": {"lat": -34.6, "lon": -58.4}}


def test_validar_cadena_guarda_el_dj_publicado_completo():
    [e] = validar_cadena(cadena("v1", emisora(dj={**DJ_COMPLETO, "basura": 1})))
    assert e["catalogo"]["dj"] == DJ_COMPLETO


def test_validar_cadena_dj_sin_los_campos_nuevos_vale_y_no_los_inventa():
    [e] = validar_cadena(cadena("v1", emisora(dj={"voz": "v", "idioma": "es"})))
    assert e["catalogo"]["dj"] == {"voz": "v", "idioma": "es"}


def test_validar_cadena_dj_acepta_velocidad_y_ubicacion_nulas():
    [e] = validar_cadena(cadena("v1", emisora(dj={**DJ_COMPLETO, "velocidad": None, "ubicacion": None})))
    assert e["catalogo"]["dj"]["velocidad"] is None and e["catalogo"]["dj"]["ubicacion"] is None


@pytest.mark.parametrize("campo, valor", [
    ("velocidad", 0.4), ("velocidad", 2.1), ("velocidad", "1"), ("velocidad", True), ("velocidad", float("nan")),
    ("personalidad", "p" * 301), ("personalidad", 3), ("personalidad", None),
    ("frecuencia", "temas"), ("frecuencia", {"modo": "horas", "min": 1, "max": 2}),
    ("frecuencia", {"modo": "temas", "min": 0, "max": 2}), ("frecuencia", {"modo": "temas", "min": 3, "max": 2}),
    ("frecuencia", {"modo": "temas", "min": 1, "max": 121}), ("frecuencia", {"modo": "temas", "min": 1}),
    ("frecuencia", {"modo": "temas", "min": True, "max": 2}),
    ("posicion_voz", "arriba"), ("posicion_voz", 1),
    ("fraccion_entre_min", -0.1), ("fraccion_entre_max", 1.1), ("fraccion_entre_min", "0"),
    ("final_antes_min_segundos", -1), ("final_antes_max_segundos", 31),
    ("duracion_maxima_segundos", 0.5), ("duracion_maxima_segundos", 61),
    ("retraso_voz_segundos", -1), ("retraso_voz_segundos", 11),
    ("margen_minutos", 0.5), ("margen_minutos", 31),
    ("recientes_cantidad", -1), ("recientes_cantidad", 21), ("recientes_cantidad", 2.5),
    ("ubicacion", "Buenos Aires"), ("ubicacion", {"lat": 1.0}), ("ubicacion", {"lat": 91.0, "lon": 0.0}),
    ("ubicacion", {"lat": 0.0, "lon": 181.0}), ("ubicacion", {"lat": -34.6037, "lon": -58.4}),
    ("ubicacion", {"lat": 1.0, "lon": float("nan")}), ("ubicacion", {"lat": True, "lon": 1.0}),
    # la voz y el idioma tienen las reglas del servicio DJ (`dj/pedido.py`): si no, el pedido falla en cada corte
    ("voz", "voz con espacios"), ("voz", "voz;rm"), ("voz", 'a"b'), ("voz", "é"), ("voz", ""),
    ("idioma", "fr"), ("idioma", "ES"), ("idioma", ""),
    ("fraccion_entre_min", 0.8), ("final_antes_min_segundos", 5.0),
    ("zona", "x" * 65), ("zona", "America/Buenos Aires"), ("zona", "a;b"), ("zona", 3), ("zona", ""),
])
def test_validar_cadena_dj_rechaza_lo_que_no_cumple(campo, valor):
    assert validar_cadena(cadena("v1", emisora(dj={**DJ_COMPLETO, campo: valor}))) is None


@pytest.mark.parametrize("voz", ["em_santa", "piper:es_AR-daniela-high", "bf_emma+am_adam", "v.1", "es-AR-TomasNeural"])
def test_validar_cadena_dj_acepta_voces_del_servicio(voz):
    assert validar_cadena(cadena("v1", emisora(dj={**DJ_COMPLETO, "voz": voz}))) is not None


@pytest.mark.parametrize("idioma", ["es", "en", "en-us", "en-gb"])
def test_validar_cadena_dj_acepta_idiomas_del_servicio(idioma):
    assert validar_cadena(cadena("v1", emisora(dj={**DJ_COMPLETO, "idioma": idioma}))) is not None


@pytest.mark.parametrize("zona", ["America/Argentina/Buenos_Aires", "Etc/GMT+3", "UTC", "a" * 64, None])
def test_validar_cadena_dj_guarda_la_zona(zona):
    [e] = validar_cadena(cadena("v1", emisora(dj={**DJ_COMPLETO, "zona": zona})))
    assert e["catalogo"]["dj"]["zona"] == zona


def test_validar_cadena_peticiones_por_defecto_true():
    [e] = validar_cadena(cadena("v1", emisora("Rock")))
    assert e["catalogo"]["peticiones"] is True
    [e] = validar_cadena(cadena("v1", emisora("Rock", peticiones=False)))
    assert e["catalogo"]["peticiones"] is False
    [e] = validar_cadena(cadena("v1", emisora_mp3("Carpeta", peticiones=True)))
    assert e["catalogo"]["peticiones"] is True


@pytest.mark.parametrize("valor", ["si", 1, 0, None, "false", [], {}])
def test_validar_cadena_peticiones_que_no_es_bool_la_rechaza(valor):
    assert validar_cadena(cadena("v1", emisora("Rock", peticiones=valor))) is None


def test_validar_agenda_deja_solo_lo_conocido():
    sucia = agenda(extra=1)
    sucia["pedidos"][0]["otro"] = 2
    assert validar_agenda(sucia) == {"emisora": "Rock", "version": "a1", "corrimiento": 12.5,
                                     "pedidos": [{"inicio": 30, "tema": tema()}]}
    assert validar_agenda(agenda(pedidos=[]))["pedidos"] == []


@pytest.mark.parametrize("mala", [
    None, [], "x",
    agenda(nombre=""), agenda(nombre=3), agenda(nombre="x" * 101),
    agenda(version=""), agenda(version=3),
    agenda(corrimiento="3"), agenda(corrimiento=True), agenda(corrimiento=float("nan")),
    agenda(corrimiento=float("inf")), agenda(corrimiento=10**400),
    agenda(pedidos=[{"inicio": 10**400, "tema": tema()}]),
    agenda(pedidos=[{"inicio": 1, "tema": tema(duracion=10**400)}]),
    agenda(pedidos=[{"inicio": 1, "tema": tema(duracion=1e308)}]),
    agenda(pedidos="no"), agenda(pedidos=["no"]), agenda(pedidos=[{"inicio": 1}]),
    agenda(pedidos=[{"inicio": "1", "tema": tema()}]), agenda(pedidos=[{"inicio": float("nan"), "tema": tema()}]),
    agenda(pedidos=[{"inicio": True, "tema": tema()}]),
    agenda(pedidos=[{"inicio": 1, "tema": tema(duracion=0)}]),
    agenda(pedidos=[{"inicio": 1, "tema": tema(uri="otra cosa")}]),
    agenda(pedidos=[{"inicio": i, "tema": tema()} for i in range(51)]),
    agenda(pedidos=[{"inicio": 1, "tema": tema(), "id": ""}]), agenda(pedidos=[{"inicio": 1, "tema": tema(), "id": 3}]),
    agenda(pedidos=[{"inicio": 1, "tema": tema(), "id": "i" * 41}]),
    agenda(pedidos=[{"inicio": 1, "tema": tema(), "de": 3}]), agenda(pedidos=[{"inicio": 1, "tema": tema(), "de": "d" * 101}]),
])
def test_validar_agenda_rechaza(mala):
    assert validar_agenda(mala) is None


def test_validar_agenda_deja_pasar_id_y_de_de_los_pedidos():
    mensaje = agenda(pedidos=[{"inicio": 30, "tema": tema(), "id": "abc", "de": "beto", "otro": 1},
                              {"inicio": 40, "tema": tema(), "id": "def", "de": None}])
    assert validar_agenda(mensaje)["pedidos"] == [{"inicio": 30, "tema": tema(), "id": "abc", "de": "beto"},
                                                  {"inicio": 40, "tema": tema(), "id": "def", "de": None}]


def test_validar_no_modifica_lo_que_recibe_mp3():
    mensaje = cadena("v1", emisora_mp3(extra="x"))
    antes = copy.deepcopy(mensaje)
    validar_cadena(mensaje)
    assert mensaje == antes


def test_validar_no_modifica_lo_que_recibe():
    mensaje = cadena("v1", emisora(extra="x"))
    antes = copy.deepcopy(mensaje)
    validar_cadena(mensaje)
    assert mensaje == antes


# --- Cadenas ---

def test_publicar_guarda_y_sobrevive_a_un_cargar_nuevo():
    async def escenario():
        almacen, cadenas = nueva()
        await almacen.crear_cuenta("ana", "Ana")
        await cadenas.cargar()
        assert cadenas.versiones(1) == {"cadena": None, "agendas": {}}
        assert await cadenas.publicar(1, cadena("v1", emisora("Rock"), emisora("Jazz")))
        assert await cadenas.agenda(1, agenda("Jazz", "a7"))
        assert await cadenas.poner_icono(1, "Rock", "i1", "image/png", PNG)
        assert cadenas.versiones(1) == {"cadena": "v1", "agendas": {"Jazz": cadenas.agenda_de(1, "Jazz")["version"]}}
        assert cadenas.nombres_de(1) == ["Rock", "Jazz"]
        assert cadenas.icono(1, "Rock") == ("i1", "image/png", PNG)
        assert cadenas.icono_version(1, "Rock") == "i1" and cadenas.icono_version(1, "Jazz") is None
        antes = cadenas.emisoras_de(1)

        otra = Cadenas(almacen)                 # como después de un reinicio del sitio
        await otra.cargar()
        assert otra.versiones(1) == cadenas.versiones(1)
        assert otra.nombres_de(1) == ["Rock", "Jazz"]
        assert otra.icono(1, "Rock") == ("i1", "image/png", PNG)
        assert otra.emisoras_de(1) == antes
        jazz = otra.emisoras_de(1)[1]
        assert jazz.agenda == {"corrimiento": 12.5, "pedidos": [{"id": ANY, "inicio": 30, "tema": tema(), "de": None}]}
        assert jazz.catalogo == {"tipo": "spotify", "dj": {"voz": "es-AR-TomasNeural", "idioma": "es"}, "peticiones": True,
                                "temas": [tema()]}
    asyncio.run(escenario())


def test_una_emisora_que_cambia_de_tipo_no_hereda_la_agenda_vieja():
    async def escenario(almacen, cadenas):
        mp3 = emisora_mp3("Rock")
        assert await cadenas.publicar(1, cadena("v1", emisora("Rock"), emisora("Jazz")))
        assert await cadenas.agenda(1, agenda("Rock", "a1"))
        assert await cadenas.agenda(1, agenda("Jazz", "a2"))
        version_jazz = cadenas.agenda_de(1, "Jazz")["version"]
        assert await cadenas.publicar(1, cadena("v2", mp3, emisora("Jazz")))
        assert cadenas.agenda_de(1, "Rock") is None                    # spotify -> mp3: sin agenda
        assert cadenas.agenda_de(1, "Jazz")["version"] == version_jazz   # la que no cambió de tipo la conserva
        assert cadenas.versiones(1)["agendas"] == {"Jazz": version_jazz}
        assert {e.nombre: e.agenda for e in await almacen.emisoras()}["Rock"] is None
        assert await cadenas.agenda(1, agenda("Rock", "a3", pedidos=[]))
        assert await cadenas.publicar(1, cadena("v3", emisora("Rock"), emisora("Jazz")))      # mp3 -> spotify
        assert cadenas.agenda_de(1, "Rock") is None
    correr_cadenas(escenario)


def test_cadena_vacia_se_recuerda_tras_cargar():
    async def escenario():
        almacen, cadenas = nueva()
        await almacen.crear_cuenta("ana", "Ana")
        await cadenas.cargar()
        assert await cadenas.publicar(1, {"version": "vacia", "emisoras": []})
        otra = Cadenas(almacen)
        await otra.cargar()
        assert otra.versiones(1) == {"cadena": "vacia", "agendas": {}}
        assert otra.nombres_de(1) == []
    asyncio.run(escenario())


def test_publicar_de_nuevo_conserva_agenda_e_icono_de_las_que_siguen():
    async def escenario(almacen, cadenas):
        await almacen.crear_cuenta("ana", "Ana")
        await cadenas.publicar(1, cadena("v1", emisora("Rock"), emisora("Jazz")))
        await cadenas.agenda(1, agenda("Rock", "a1"))
        await cadenas.agenda(1, agenda("Jazz", "a2"))
        version_rock = cadenas.agenda_de(1, "Rock")["version"]
        await cadenas.poner_icono(1, "Rock", "i1", "image/png", PNG)
        await cadenas.poner_icono(1, "Jazz", "i2", "image/png", PNG)
        await cadenas.publicar(1, cadena("v2", emisora("Pop"), emisora("Rock", temas=[tema(duracion=99)])))
        assert cadenas.nombres_de(1) == ["Pop", "Rock"]                      # el orden es el de la cadena nueva
        assert cadenas.versiones(1) == {"cadena": "v2", "agendas": {"Rock": version_rock}}
        assert cadenas.icono_version(1, "Rock") == "i1" and cadenas.icono_version(1, "Jazz") is None
        assert cadenas.emisoras_de(1)[1].catalogo["temas"][0]["duracion"] == 99
        # y lo mismo después de recargar
        otra = Cadenas(almacen)
        await otra.cargar()
        assert otra.emisoras_de(1) == cadenas.emisoras_de(1)
    correr_cadenas(escenario)


@pytest.mark.parametrize("mala", [
    cadena("v2", emisora(temas=[tema(uri="spotify:episode:" + "a" * 22)])),
    {"version": "v2", "emisoras": [emisora(f"E{i}") for i in range(101)]},
    cadena("v2", emisora("Rock"), emisora("Rock")),
    cadena("v2", emisora(temas=[tema(duracion=0)])),
    "no es un dict",
], ids=["uri-no-spotify", "101-emisoras", "nombre-repetido", "duracion-cero", "no-dict"])
def test_cadena_invalida_no_toca_lo_guardado(mala):
    async def escenario(almacen, cadenas):
        await almacen.crear_cuenta("ana", "Ana")
        assert await cadenas.publicar(1, cadena("v1", emisora("Rock")))
        await cadenas.agenda(1, agenda("Rock", "a1"))
        version_rock = cadenas.agenda_de(1, "Rock")["version"]
        antes = cadenas.emisoras_de(1)
        assert not await cadenas.publicar(1, mala)
        assert cadenas.versiones(1) == {"cadena": "v1", "agendas": {"Rock": version_rock}}
        assert cadenas.emisoras_de(1) == antes
        assert await almacen.version_cadena(1) == "v1"
        assert [e.nombre for e in await almacen.emisoras()] == ["Rock"]
    correr_cadenas(escenario)


def test_agenda_de_emisora_que_no_esta():
    async def escenario(almacen, cadenas):
        await almacen.crear_cuenta("ana", "Ana")
        assert not await cadenas.agenda(1, agenda("Rock"))              # sin cadena
        await cadenas.publicar(1, cadena("v1", emisora("Rock")))
        assert not await cadenas.agenda(1, agenda("Jazz"))
        assert not await cadenas.agenda(1, agenda("Rock", corrimiento="x"))   # inválida
        assert cadenas.versiones(1)["agendas"] == {}
        assert all(e.agenda is None for e in await almacen.emisoras())
        assert await cadenas.agenda(1, agenda("Rock", "a9"))
        assert cadenas.versiones(1)["agendas"] == {"Rock": cadenas.agenda_de(1, "Rock")["version"]}
    correr_cadenas(escenario)


def test_icono_solo_de_emisoras_de_la_cadena():
    async def escenario(almacen, cadenas):
        await almacen.crear_cuenta("ana", "Ana")
        await almacen.crear_cuenta("beto", "Beto")
        assert not await cadenas.poner_icono(1, "Rock", "i1", "image/png", PNG)      # sin cadena
        await cadenas.publicar(1, cadena("v1", emisora("Rock")))
        assert not await cadenas.poner_icono(1, "Jazz", "i1", "image/png", PNG)
        assert not await cadenas.poner_icono(2, "Rock", "i1", "image/png", PNG)      # es de la cuenta 1
        assert cadenas.icono(1, "Jazz") is None and cadenas.icono(2, "Rock") is None
        assert all(e.icono is None for e in await almacen.emisoras())
        assert await cadenas.poner_icono(1, "Rock", "i1", "image/png", PNG)
        assert cadenas.icono(1, "Rock") == ("i1", "image/png", PNG)
    correr_cadenas(escenario)


def test_cada_cuenta_tiene_su_cadena():
    async def escenario(almacen, cadenas):
        await almacen.crear_cuenta("ana", "Ana")
        await almacen.crear_cuenta("beto", "Beto")
        await cadenas.publicar(1, cadena("va", emisora("Rock")))
        await cadenas.publicar(2, cadena("vb", emisora("Rock"), emisora("Jazz")))
        assert cadenas.nombres_de(1) == ["Rock"] and cadenas.nombres_de(2) == ["Rock", "Jazz"]
        assert cadenas.versiones(1)["cadena"] == "va" and cadenas.versiones(2)["cadena"] == "vb"
        assert cadenas.nombres_de(3) == [] and cadenas.versiones(3) == {"cadena": None, "agendas": {}}
    correr_cadenas(escenario)


def test_leer_no_consulta_la_base():
    class Prohibido(AlmacenMemoria):
        async def emisoras(self):
            raise AssertionError("leer no tiene que ir a la base")

        async def version_cadena(self, cuenta_id):
            raise AssertionError("leer no tiene que ir a la base")

    async def escenario():
        almacen = Prohibido()
        await almacen.crear_cuenta("ana", "Ana")
        cadenas = Cadenas(almacen)                      # sin cargar: no hay nada, y leer no falla
        assert cadenas.versiones(1)["cadena"] is None
        await cadenas.publicar(1, cadena())
        cadenas.versiones(1), cadenas.nombres_de(1), cadenas.icono(1, "Rock"), cadenas.emisoras_de(1)
    asyncio.run(escenario())


def test_cuenta_borrada_en_pleno_publicar_no_revive_en_memoria():
    class Lento(AlmacenMemoria):
        """Deja pasar el tiempo dentro de cada escritura, como una base de verdad."""
        def __init__(self):
            super().__init__()
            self.suelta = asyncio.Event()

        async def reemplazar_cadena(self, *args):
            await self.suelta.wait()
            await super().reemplazar_cadena(*args)

        async def guardar_agenda(self, *args):
            await self.suelta.wait()
            await super().guardar_agenda(*args)

        async def guardar_icono(self, *args):
            await self.suelta.wait()
            await super().guardar_icono(*args)

    async def escenario():
        almacen = Lento()
        vivas = {1}
        cadenas = Cadenas(almacen, lambda cuenta_id: cuenta_id in vivas)
        await almacen.crear_cuenta("ana", "Ana")

        tarea = asyncio.create_task(cadenas.publicar(1, cadena("v1", emisora("Rock"))))
        await asyncio.sleep(0.01)
        vivas.clear()                                   # se borra la cuenta con la publicación en vuelo
        cadenas.olvidar(1)
        almacen.suelta.set()
        assert await tarea is False
        assert cadenas.versiones(1) == {"cadena": None, "agendas": {}}
        assert cadenas.nombres_de(1) == [] and cadenas.emisoras_de(1) == []

        # lo mismo para la agenda y el logo: la cuenta existía al empezar y se borra en el medio
        vivas.add(1)
        almacen.suelta.set()
        assert await cadenas.publicar(1, cadena("v1", emisora("Rock")))
        almacen.suelta.clear()
        tareas = [asyncio.create_task(cadenas.agenda(1, agenda("Rock"))),
                  asyncio.create_task(cadenas.poner_icono(1, "Rock", "i", "image/png", PNG))]
        await asyncio.sleep(0.01)
        vivas.clear()
        cadenas.olvidar(1)
        almacen.suelta.set()
        assert await asyncio.gather(*tareas) == [False, False]
        assert cadenas.nombres_de(1) == [] and cadenas.icono(1, "Rock") is None
    asyncio.run(escenario())


def test_cuenta_que_no_existe_no_publica():
    async def escenario(almacen, cadenas):
        assert not await cadenas.publicar(7, cadena())
        assert cadenas.versiones(7)["cadena"] is None and await almacen.version_cadena(7) is None
    correr_cadenas(escenario, existe=lambda cuenta_id: False)


def test_olvidar_suelta_la_cuenta_de_memoria():
    async def escenario(almacen, cadenas):
        await almacen.crear_cuenta("ana", "Ana")
        await cadenas.publicar(1, cadena())
        cadenas.olvidar(1)
        cadenas.olvidar(1)                              # dos veces no pasa nada
        assert cadenas.nombres_de(1) == [] and cadenas.versiones(1)["cadena"] is None
    correr_cadenas(escenario)


def test_dos_publicaciones_seguidas_quedan_en_orden():
    async def escenario(almacen, cadenas):
        await almacen.crear_cuenta("ana", "Ana")
        await asyncio.gather(cadenas.publicar(1, cadena("v1", emisora("A"))),
                             cadenas.publicar(1, cadena("v2", emisora("B"))))
        assert cadenas.versiones(1)["cadena"] == "v2" and cadenas.nombres_de(1) == ["B"]
        assert await almacen.version_cadena(1) == "v2"
    correr_cadenas(escenario)


# --- avisos y lectura para las emisoras ajenas ---

def test_escuchar_cambios_avisa_cada_escritura():
    async def escenario(almacen, cadenas):
        avisos = []
        cadenas.escuchar_cambios(lambda *a: avisos.append(a))
        cadenas.escuchar_cambios(lambda *a: 1 / 0)                       # uno que falla no frena a los demás
        assert not await cadenas.publicar(1, {"tipo": "cadena", "version": "", "emisoras": []})
        assert not await cadenas.agenda(1, agenda("Rock"))                # la emisora todavía no está
        assert avisos == []                                                # lo que no se guardó no se avisa
        assert await cadenas.publicar(1, cadena("v1", emisora("Rock")))
        assert await cadenas.agenda(1, agenda("Rock", "a1"))
        assert await cadenas.poner_icono(1, "Rock", "vi", "image/png", b"x")
        cadenas.olvidar(1)
        assert avisos == [(1, "cadena", None), (1, "agenda", "Rock"), (1, "icono", "Rock"), (1, "olvidada", None)]
    correr_cadenas(escenario)


def test_escuchar_quitadas_dice_que_emisoras_se_fueron():
    async def escenario(almacen, cadenas):
        quitadas = []
        cadenas.escuchar_quitadas(lambda *a: quitadas.append(a))
        cadenas.escuchar_quitadas(lambda *a: 1 / 0)                       # uno que falla no frena a los demás
        assert await cadenas.publicar(1, cadena("v1", emisora("Rock"), emisora("Jazz"), emisora("Cafe")))
        assert quitadas == []                                              # la primera vez no se quitó nada
        assert await cadenas.publicar(1, cadena("v2", emisora("Jazz")))
        cadenas.olvidar(1, "ana")
        assert quitadas == [(1, ["Rock", "Cafe"], None), (1, ["Jazz"], "ana")]
        cadenas.olvidar(2)                                                 # sin cadena: nada que quitar
        assert len(quitadas) == 2
        otra = Cadenas(almacen)                                            # tras un reinicio, lo guardado cuenta
        await otra.cargar()
        avisos = []
        otra.escuchar_quitadas(lambda *a: avisos.append(a))
        assert await otra.publicar(1, cadena("v3", emisora("Nueva")))
        assert avisos == [(1, ["Jazz"], None)]
    correr_cadenas(escenario)


def test_catalogo_y_agenda_de():
    async def escenario(almacen, cadenas):
        assert cadenas.catalogo_de(1, "Rock") is None and cadenas.agenda_de(1, "Rock") is None
        assert await cadenas.publicar(1, cadena("v1", emisora("Rock"), emisora("Jazz")))
        assert cadenas.catalogo_de(1, "Rock") == {"tipo": "spotify", "dj": {"voz": "es-AR-TomasNeural", "idioma": "es"},
                                                  "peticiones": True, "temas": [tema()]}
        assert cadenas.agenda_de(1, "Rock") is None                       # sin agenda todavía
        assert await cadenas.agenda(1, agenda("Rock", "a1"))
        assert cadenas.agenda_de(1, "Rock") == {"version": ANY, "corrimiento": 12.5,
                                                "pedidos": [{"id": ANY, "inicio": 30, "tema": tema(), "de": None}]}
        assert cadenas.catalogo_de(2, "Rock") is None and cadenas.catalogo_de(1, "Otra") is None
        assert cadenas.agenda_de(1, "Jazz") is None
    correr_cadenas(escenario)


# --- por los receptores ---

def con_cadenas(almacen, cuentas):
    return Cadenas(almacen, lambda cuenta_id: cuentas.cuenta(cuenta_id) is not None)


def test_pc_publica_su_cadena_y_la_agenda_por_el_control():
    async def escenario(m):
        cuenta, _, token = await m.cuenta("ana")
        ws = await m.pc_en_linea(token)
        await ws.send_json(cadena("v1", emisora("Rock"), emisora("Jazz")))
        assert await esperar(lambda: m.cadenas.versiones(cuenta.id)["cadena"] == "v1")
        await ws.send_json(agenda("Jazz", "a3"))
        assert await esperar(lambda: set(m.cadenas.versiones(cuenta.id)["agendas"]) == {"Jazz"})
        assert not ws.closed
    correr(escenario, con_cadenas)


def test_cadena_grande_de_mas_de_4_mb_se_acepta():
    titulo = "t" * 300
    # textos largos: 4500 temas llegan a ~5,5 MB sin tardar
    temas = [tema(uri="spotify:track:" + f"{i:022d}", titulo=titulo, artista=titulo, cancion=titulo, album=titulo)
             for i in range(4500)]
    mensaje = cadena("grande", emisora("Rock", temas=temas))
    assert 4 * 1024 * 1024 < len(json.dumps(mensaje, ensure_ascii=False)) < 16 * 1024 * 1024

    async def escenario(m):
        cuenta, _, token = await m.cuenta("ana")
        ws = await m.pc_en_linea(token)
        await ws.send_json(mensaje)
        assert await esperar(lambda: m.cadenas.versiones(cuenta.id)["cadena"] == "grande", timeout=5)
        assert len(m.cadenas.emisoras_de(cuenta.id)[0].catalogo["temas"]) == 4500
        assert not ws.closed
    correr(escenario, con_cadenas)


def test_pc_que_no_publica_no_cambia_la_cadena(caplog):
    caplog.set_level(logging.WARNING, logger="cassette_relay")

    async def escenario(m):
        cuenta, _, token_duena = await m.cuenta("ana")
        _, token = await m.otra_pc(cuenta)
        duena = await m.pc_en_linea(token_duena)
        await duena.send_json(cadena("v1", emisora("Rock")))
        assert await esperar(lambda: m.cadenas.versiones(cuenta.id)["cadena"] == "v1")

        ws = await m.pc_en_linea(token)                      # la otra PC no publica
        await ws.send_json(cadena("v2", emisora("Otra")))
        await ws.send_json(agenda("Rock", "a1"))
        await ws.send_json(estado_pc_simple())
        await asyncio.sleep(0.1)
        assert m.cadenas.versiones(cuenta.id) == {"cadena": "v1", "agendas": {}}
        assert m.cadenas.nombres_de(cuenta.id) == ["Rock"]
        assert not ws.closed
    correr(escenario, con_cadenas)
    assert "no publica" in caplog.text


def estado_pc_simple():
    return {"tipo": "estado", "seq": 1, "encendida": True, "estacion": "Rock", "pista": "x", "estaciones": ["Rock"],
            "fuente": "spotify", "segundo": 1.0, "oyentes": 0, "iconos": {}}


def test_mensaje_invalido_se_ignora_sin_cortar(caplog):
    caplog.set_level(logging.WARNING, logger="cassette_relay")

    async def escenario(m):
        cuenta, _, token = await m.cuenta("ana")
        ws = await m.pc_en_linea(token)
        await ws.send_json(cadena("v1", emisora("Rock")))
        assert await esperar(lambda: m.cadenas.versiones(cuenta.id)["cadena"] == "v1")
        await ws.send_json(cadena("v2", emisora(temas=[tema(duracion=0)])))
        await ws.send_json(agenda("Rock", corrimiento="x"))
        await ws.send_json({"tipo": "cadena"})
        await ws.send_json(agenda("Jazz", "a1"))              # de una emisora que no está
        await ws.send_json(estado_pc_simple())                # y la conexión sigue andando
        assert await esperar(lambda: m.receptores.de_cuenta(cuenta.id)[0].estado is not None)
        assert m.cadenas.versiones(cuenta.id) == {"cadena": "v1", "agendas": {}}
        assert not ws.closed
    correr(escenario, con_cadenas, dataclasses.replace(AJUSTES, entre_cadenas=0))     # acá no importa lo seguido
    assert "cadena inválida" in caplog.text and "agenda inválida" in caplog.text


@pytest.mark.parametrize("que", ["cadena", "agenda"])
def test_falla_del_almacen_corta_el_control_y_la_bienvenida_pone_al_dia(caplog, que):
    """Guardar falló (no es un mensaje inválido): se corta el control, la PC reconecta y, como la bienvenida le dice lo
    que el sitio de verdad tiene, vuelve a mandarlo."""
    class Roto(AlmacenMemoria):
        async def reemplazar_cadena(self, *args):
            if que == "cadena":
                raise OSError("se cayó la base")
            await super().reemplazar_cadena(*args)

        async def guardar_agenda(self, *args):
            raise OSError("se cayó la base")

    def con_base_rota(almacen, cuentas):
        return Cadenas(Roto(), lambda cuenta_id: cuentas.cuenta(cuenta_id) is not None)

    async def escenario(m):
        cuenta, _, token = await m.cuenta("ana")
        ws = await m.pc_en_linea(token)
        await ws.send_json(cadena("v1", emisora("Rock")))
        if que == "agenda":
            await ws.send_json(agenda("Rock", "a1"))
        assert await se_cierra(ws)
        ws = await m.conectar("/casa/control", token)
        await ws.send_json({"tipo": "hola", "protocolo": 4, "calidades": [96]})
        bienvenida = await recibir(ws, "bienvenida")
        assert (bienvenida["cadena"], bienvenida["agendas"]) == (None if que == "cadena" else "v1", {})
        await ws.close()
    caplog.set_level(logging.ERROR, logger="cassette_relay")
    correr(escenario, con_base_rota)
    assert "se cayó la base" in caplog.text


def test_cadena_muy_seguida_corta_el_control(caplog):
    """Una PC que manda cadenas más seguido que `entre_cadenas` (un bucle, un error) se corta: reconecta con su espera y
    la bienvenida la pone al día. La cadena de más no se guarda."""
    async def escenario(m):
        cuenta, _, token = await m.cuenta("ana")
        ws = await m.pc_en_linea(token)
        await ws.send_json(cadena("v1", emisora("Rock")))
        assert await esperar(lambda: m.cadenas.versiones(cuenta.id)["cadena"] == "v1")
        await ws.send_json(cadena("v2", emisora("Jazz")))
        assert await se_cierra(ws)
        assert m.cadenas.versiones(cuenta.id)["cadena"] == "v1" and m.cadenas.nombres_de(cuenta.id) == ["Rock"]
        await asyncio.sleep(0.3)                                # pasado el plazo, la misma cadena vale
        ws = await m.pc_en_linea(token)
        await ws.send_json(cadena("v2", emisora("Jazz")))
        assert await esperar(lambda: m.cadenas.versiones(cuenta.id)["cadena"] == "v2")
        assert not ws.closed
        await ws.close()
    caplog.set_level(logging.WARNING, logger="cassette_relay")
    correr(escenario, con_cadenas, dataclasses.replace(AJUSTES, entre_cadenas=0.3))
    assert "cadenas cada menos de" in caplog.text


def test_entre_cadenas_por_defecto_son_10_segundos():
    assert Ajustes(codigo_grupo="x" * 8, clave_admin="y" * 8).entre_cadenas == 10.0


def test_la_bienvenida_trae_las_agendas_propias_completas():
    async def escenario(m):
        cuenta, _, token = await m.cuenta("ana")
        otra, token_otra = await m.otra_pc(cuenta)                   # una PC que no publica
        ws = await m.pc_en_linea(token)
        await ws.send_json(cadena("v1", emisora("Rock"), emisora_mp3("Carpeta")))
        await ws.send_json(agenda("Rock", "a1"))
        await ws.send_json(agenda("Carpeta", "a2", pedidos=[]))
        assert await esperar(lambda: set(m.cadenas.versiones(cuenta.id)["agendas"]) == {"Rock", "Carpeta"})
        await ws.close()

        ws = await m.conectar("/casa/control", token)
        await ws.send_json({"tipo": "hola", "protocolo": 4, "calidades": [96]})
        bienvenida = await recibir(ws, "bienvenida")
        propias = bienvenida["agendas_propias"]
        assert set(propias) == {"Rock", "Carpeta"}
        assert propias["Rock"] == {"version": m.cadenas.agenda_de(cuenta.id, "Rock")["version"], "corrimiento": 12.5,
                                   "pedidos": m.cadenas.agenda_de(cuenta.id, "Rock")["pedidos"]}
        assert propias["Carpeta"]["version"] == m.cadenas.agenda_de(cuenta.id, "Carpeta")["version"]
        assert propias["Carpeta"]["pedidos"] == []
        ws2 = await m.conectar("/casa/control", token_otra)
        await ws2.send_json({"tipo": "hola", "protocolo": 4, "calidades": [96]})
        assert (await recibir(ws2, "bienvenida"))["agendas_propias"] == {}      # no publica: no las necesita
    correr(escenario, con_cadenas)


def test_reconexion_no_resube_lo_que_no_cambio():
    async def escenario(m):
        cuenta, _, token = await m.cuenta("ana")
        ws = await m.pc_en_linea(token)
        await ws.send_json(cadena("v1", emisora("Rock"), emisora("Jazz")))
        await ws.send_json(agenda("Rock", "a1"))
        await ws.send_json(agenda("Jazz", "a2"))
        assert await esperar(lambda: set(m.cadenas.versiones(cuenta.id)["agendas"]) == {"Rock", "Jazz"})
        guardadas = m.cadenas.versiones(cuenta.id)["agendas"]
        await ws.close()

        ws = await m.conectar("/casa/control", token)         # la PC vuelve (o el sitio se reinició)
        await ws.send_json({"tipo": "hola", "protocolo": 4, "calidades": [96]})
        bienvenida = await recibir(ws, "bienvenida")
        assert bienvenida["cadena"] == "v1"
        assert bienvenida["agendas"] == guardadas

        # y tras un reinicio del sitio (otro Cadenas cargado de la misma base) pasa lo mismo
        reiniciadas = Cadenas(m.almacen)
        await reiniciadas.cargar()
        assert reiniciadas.versiones(cuenta.id) == {"cadena": "v1", "agendas": guardadas}
    correr(escenario, con_cadenas)


def test_logo_de_emisora_de_la_cadena_por_los_receptores():
    async def escenario(m):
        cuenta, _, token = await m.cuenta("ana")
        ws = await m.pc_en_linea(token)
        await ws.send_json(cadena("v1", emisora("Rock")))
        assert await esperar(lambda: m.cadenas.nombres_de(cuenta.id) == ["Rock"])
        async with m.subir("Rock", token, v="i1") as r:
            assert r.status == 204
        async with m.subir("Jazz", token, v="i1") as r:
            assert r.status == 400
        assert m.cadenas.icono(cuenta.id, "Rock") == ("i1", "image/png", PNG)
    correr(escenario, con_cadenas)


def test_ids_de_y_tipo_de():
    async def escenario(almacen, cadenas):
        await almacen.crear_cuenta("ana", "Ana")
        mp3 = emisora_mp3("Carpeta", temas=[tema_mp3("a" * 32), tema_mp3("b" * 32)])
        assert await cadenas.publicar(1, cadena("v1", emisora("Spot"), mp3))
        assert cadenas.ids_de(1, "Carpeta") == frozenset({"a" * 32, "b" * 32})
        assert cadenas.tipo_de(1, "Carpeta") == "mp3" and cadenas.tipo_de(1, "Spot") == "spotify"
        assert cadenas.ids_de(1, "Spot") == frozenset()           # no es MP3
        assert cadenas.ids_de(1, "No existe") == frozenset() and cadenas.tipo_de(1, "No existe") is None
        assert cadenas.ids_de(2, "Carpeta") == frozenset() and cadenas.tipo_de(2, "Carpeta") is None
        # sobrevive a recargar
        otra = Cadenas(almacen)
        await otra.cargar()
        assert otra.tipo_de(1, "Carpeta") == "mp3" and otra.ids_de(1, "Carpeta") == cadenas.ids_de(1, "Carpeta")
        # y una cadena nueva cambia el conjunto
        assert await cadenas.publicar(1, cadena("v2", emisora_mp3("Carpeta", temas=[tema_mp3("c" * 32)])))
        assert cadenas.ids_de(1, "Carpeta") == frozenset({"c" * 32})
    correr_cadenas(escenario)


def test_ids_mp3_de_junta_los_ids_de_todas_las_emisoras_mp3_de_la_cuenta():
    async def escenario(almacen, cadenas):
        await almacen.crear_cuenta("ana", "Ana")
        assert cadenas.ids_mp3_de(1) == frozenset()
        assert await cadenas.publicar(1, cadena("v1", emisora("Spot"), emisora_mp3("A", temas=[tema_mp3("a" * 32)]),
                                                emisora_mp3("B", temas=[tema_mp3("a" * 32), tema_mp3("b" * 32)])))
        assert cadenas.ids_mp3_de(1) == frozenset({"a" * 32, "b" * 32}) and cadenas.ids_mp3_de(2) == frozenset()
        assert cadenas.ids_mp3_de(1) is cadenas.ids_mp3_de(1)                   # no se rearma por cada consulta
        assert await cadenas.publicar(1, cadena("v2", emisora("Spot"), emisora_mp3("B", temas=[tema_mp3("c" * 32)])))
        assert cadenas.ids_mp3_de(1) == frozenset({"c" * 32})
        cadenas.olvidar(1)
        assert cadenas.ids_mp3_de(1) == frozenset()
    correr_cadenas(escenario)


def test_la_agenda_de_una_emisora_mp3_no_lleva_pedidos():
    async def escenario(almacen, cadenas):
        await almacen.crear_cuenta("ana", "Ana")
        assert await cadenas.publicar(1, cadena("v1", emisora("Spot"), emisora_mp3("Carpeta")))
        assert not await cadenas.agenda(1, agenda("Carpeta", "a1"))                 # con un pedido
        assert cadenas.agenda_de(1, "Carpeta") is None
        assert await cadenas.agenda(1, agenda("Carpeta", "a2", pedidos=[]))
        assert cadenas.agenda_de(1, "Carpeta") == {"version": version_de({"corrimiento": 12.5, "pedidos": []}),
                                                   "corrimiento": 12.5, "pedidos": []}
        assert await cadenas.agenda(1, agenda("Spot", "a1"))                        # las de Spotify, como siempre
    correr_cadenas(escenario)


# --- la agenda con el sitio como árbitro ---

AHORA = 1_800_000_000.0


def operar_ana(cadenas, op, de="beto", es_dueno=False, **campos):
    return cadenas.operar(1, "Rock", {"op": op, "usuario": "ana", "emisora": "Rock", **campos}, de, es_dueno)


async def con_agenda(cadenas, nombre="Rock", cuenta=1):
    """Lo que hace la PC dueña al conectar: le manda al sitio la agenda de la emisora (vacía) para que se pueda operar."""
    assert await cadenas.agenda(cuenta, agenda(nombre, "a0", corrimiento=0.0, pedidos=[]))


def correr_con_reloj(escenario, reloj):
    async def principal():
        almacen = AlmacenMemoria()
        cadenas = Cadenas(almacen, reloj=reloj)
        await cadenas.cargar()
        await almacen.crear_cuenta("ana", "Ana")
        return await escenario(almacen, cadenas)
    return asyncio.run(principal())


def test_operar_guarda_la_agenda_con_su_version_y_avisa():
    from cassette_relay.presencia import version

    async def escenario(almacen, cadenas):
        avisos = []
        cadenas.escuchar_cambios(lambda cuenta, que, nombre: avisos.append((cuenta, que, nombre)))
        assert await cadenas.publicar(1, cadena("v1", emisora("Rock")))
        await con_agenda(cadenas)
        avisos.clear()
        r = await operar_ana(cadenas, "pedido_encolado", tema=tema(), inicio=AHORA + 300)
        assert isinstance(r, dict) and len(r["pedido"]) == 16
        guardada = cadenas.agenda_de(1, "Rock")
        assert guardada["pedidos"] == [{"id": r["pedido"], "inicio": AHORA + 300, "tema": tema(), "de": "beto"}]
        assert guardada["version"] == version({"corrimiento": guardada["corrimiento"], "pedidos": guardada["pedidos"]})
        assert r["version"] == guardada["version"] and avisos == [(1, "agenda", "Rock")]
        otra = Cadenas(almacen)                        # y quedó en la base
        await otra.cargar()
        assert otra.agenda_de(1, "Rock") == guardada
    correr_con_reloj(escenario, lambda: AHORA)


def test_operar_arranca_de_la_agenda_que_hay_y_pone_id_a_lo_que_no_tiene():
    async def escenario(almacen, cadenas):
        assert await cadenas.publicar(1, cadena("v1", emisora("Rock")))
        assert await cadenas.agenda(1, agenda("Rock", "a1", corrimiento=7.0, pedidos=[{"inicio": AHORA + 900, "tema": tema()}]))
        await operar_ana(cadenas, "pedido_encolado", tema=tema(), inicio=AHORA + 300)
        guardada = cadenas.agenda_de(1, "Rock")
        assert guardada["corrimiento"] == 7.0 and guardada["version"] != "a1"
        assert [(p["inicio"], p["de"]) for p in guardada["pedidos"]] == [(AHORA + 300, "beto"), (AHORA + 900, None)]
        assert all(len(p["id"]) == 16 for p in guardada["pedidos"])
    correr_con_reloj(escenario, lambda: AHORA)


def test_operar_rechazado_no_toca_nada():
    async def escenario(almacen, cadenas):
        avisos = []
        assert await cadenas.publicar(1, cadena("v1", emisora("Rock"), emisora_mp3("Carpeta")))
        await con_agenda(cadenas)
        await con_agenda(cadenas, "Carpeta")
        cadenas.escuchar_cambios(lambda cuenta, que, nombre: avisos.append(que))
        assert await operar_ana(cadenas, "pedido_encolado", tema=tema(), inicio=AHORA + 300) != "tope"
        avisos.clear()
        antes = cadenas.agenda_de(1, "Rock")
        assert await operar_ana(cadenas, "pedido_encolado", tema=tema(), inicio=AHORA + 600) == "tope"
        assert await operar_ana(cadenas, "pedido_sacado", id="no-esta") == "no_existe"
        assert await cadenas.operar(1, "Jazz", {"op": "saltar", "usuario": "ana", "emisora": "Jazz", "en": AHORA},
                                    "ana", True) == "no_existe"
        assert await cadenas.operar(1, "Carpeta", {"op": "pedido_sacado", "usuario": "ana", "emisora": "Carpeta",
                                                   "id": "x"}, "ana", True) == "invalida"     # sin pedidos
        assert await cadenas.operar(2, "Rock", {"op": "saltar", "usuario": "x", "emisora": "Rock", "en": AHORA},
                                    "x", True) == "no_existe"
        assert cadenas.agenda_de(1, "Rock") == antes and avisos == []
    correr_con_reloj(escenario, lambda: AHORA)


def test_saltar_de_un_oyente_solo_vale_si_corta_un_pedido_suyo():
    async def escenario(almacen, cadenas):
        assert await cadenas.publicar(1, cadena("v1", emisora("Rock")))
        await con_agenda(cadenas)
        antes = cadenas.agenda_de(1, "Rock")
        assert await operar_ana(cadenas, "saltar", en=AHORA) == "invalida"
        assert cadenas.agenda_de(1, "Rock") == antes
        r = await operar_ana(cadenas, "saltar", de="ana", es_dueno=True, en=AHORA)
        assert isinstance(r, dict) and cadenas.agenda_de(1, "Rock") != antes
        # un pedido de beto que suena: lo corta él, no carla
        await operar_ana(cadenas, "pedido_encolado", tema=tema(), inicio=AHORA - 5)
        assert await operar_ana(cadenas, "saltar", de="carla", en=AHORA) == "invalida"
        r = await operar_ana(cadenas, "saltar", en=AHORA)
        assert isinstance(r, dict) and r["pedidos"] == []
    correr_con_reloj(escenario, lambda: AHORA)


def test_saltar_en_una_emisora_mp3_vale_para_el_dueno():
    async def escenario(almacen, cadenas):
        assert await cadenas.publicar(1, cadena("v1", emisora_mp3("Carpeta")))
        await con_agenda(cadenas, "Carpeta")
        r = await cadenas.operar(1, "Carpeta", {"op": "saltar", "usuario": "ana", "emisora": "Carpeta", "en": AHORA},
                                 "ana", True)
        assert isinstance(r, dict) and r["pedidos"] == [] and r["corrimiento"] != 12.5
        assert cadenas.agenda_de(1, "Carpeta")["version"] == r["version"]
    correr_con_reloj(escenario, lambda: AHORA)


def test_operar_de_una_cuenta_que_se_borra_no_deja_nada():
    async def escenario(almacen, cadenas):
        assert await cadenas.publicar(1, cadena("v1", emisora("Rock")))
        await con_agenda(cadenas)
        cadenas._existe = lambda cuenta_id: False
        assert await operar_ana(cadenas, "pedido_encolado", tema=tema(), inicio=AHORA + 300) == "no_existe"
    correr_con_reloj(escenario, lambda: AHORA)


def test_agenda_entera_solo_si_el_sitio_no_tiene(caplog):
    async def escenario(almacen, cadenas):
        assert await cadenas.publicar(1, cadena("v1", emisora("Rock")))
        assert await cadenas.agenda(1, agenda("Rock", "a1"))                 # el sitio no tenía: migración
        assert cadenas.agenda_de(1, "Rock")["version"] != "a1"
        assert not await cadenas.agenda(1, agenda("Rock", "a2", corrimiento=99.0))
        primera = cadenas.agenda_de(1, "Rock")
        assert primera["version"] != "a2" and primera["corrimiento"] == 12.5
        assert [e.agenda_version for e in await almacen.emisoras()] == [primera["version"]]
        await operar_ana(cadenas, "saltar", de="ana", es_dueno=True, en=AHORA)
        assert not await cadenas.agenda(1, agenda("Rock", "a3"))             # tampoco después de una operación
    caplog.set_level(logging.WARNING, logger="cassette_relay")
    correr_con_reloj(escenario, lambda: AHORA)
    assert "ya la tiene" in caplog.text


def test_operar_sin_agenda_da_sin_agenda_y_la_de_la_pc_entra_despues():
    async def escenario(almacen, cadenas):
        avisos = []
        assert await cadenas.publicar(1, cadena("v1", emisora("Rock")))
        cadenas.escuchar_cambios(lambda cuenta, que, nombre: avisos.append(que))
        for op, de, dueno, campos in (("pedido_encolado", "beto", False, {"tema": tema(), "inicio": AHORA + 300}),
                                      ("pedido_sacado", "beto", False, {"id": "x"}),
                                      ("saltar", "ana", True, {"en": AHORA})):
            assert await operar_ana(cadenas, op, de=de, es_dueno=dueno, **campos) == "sin_agenda"
        assert cadenas.agenda_de(1, "Rock") is None and avisos == [] and await almacen.emisoras() != []
        assert [e.agenda for e in await almacen.emisoras()] == [None]
        assert await cadenas.agenda(1, agenda("Rock", "a1"))                 # la PC dueña la publica al conectar
        assert isinstance(await operar_ana(cadenas, "pedido_encolado", tema=tema(), inicio=AHORA + 300), dict)
    correr_con_reloj(escenario, lambda: AHORA)


def test_la_agenda_entera_de_la_pc_pierde_el_de_y_estrena_ids():
    async def escenario(almacen, cadenas):
        assert await cadenas.publicar(1, cadena("v1", emisora("Rock")))
        pedidos = [{"id": "repetido", "inicio": AHORA + 100, "tema": tema(), "de": "inventado"},
                   {"id": "repetido", "inicio": AHORA + 200, "tema": tema(), "de": "ana"},
                   {"inicio": AHORA + 300, "tema": tema()}]
        assert await cadenas.agenda(1, agenda("Rock", "a1", pedidos=pedidos))
        guardados = cadenas.agenda_de(1, "Rock")["pedidos"]
        assert [p["de"] for p in guardados] == [None, None, None]
        assert [p["inicio"] for p in guardados] == [AHORA + 100, AHORA + 200, AHORA + 300]
        assert len({p["id"] for p in guardados}) == 3 and "repetido" not in {p["id"] for p in guardados}
        assert all(len(p["id"]) == 16 for p in guardados)
        otra = Cadenas(almacen)                                              # y es lo que quedó en la base
        await otra.cargar()
        assert otra.agenda_de(1, "Rock")["pedidos"] == guardados
    correr_con_reloj(escenario, lambda: AHORA)


def test_la_agenda_entera_de_la_pc_se_guarda_con_la_version_de_lo_que_se_guarda():
    async def escenario(almacen, cadenas):
        assert await cadenas.publicar(1, cadena("v1", emisora("Rock")))
        assert await cadenas.agenda(1, agenda("Rock", "la-de-la-pc"))
        guardada = cadenas.agenda_de(1, "Rock")
        contenido = {"corrimiento": guardada["corrimiento"], "pedidos": guardada["pedidos"]}
        assert guardada["version"] == version_de(contenido) != "la-de-la-pc"      # con los ids nuevos: otro contenido
        assert [e.agenda_version for e in await almacen.emisoras()] == [guardada["version"]]
        assert cadenas.versiones(1)["agendas"] == {"Rock": guardada["version"]}
    correr_con_reloj(escenario, lambda: AHORA)


def test_operar_con_las_peticiones_cerradas_rechaza_al_oyente_y_deja_pasar_al_dueno():
    async def escenario(almacen, cadenas):
        assert await cadenas.publicar(1, cadena("v1", emisora("Rock", peticiones=False)))
        await con_agenda(cadenas)
        antes = cadenas.agenda_de(1, "Rock")
        assert await operar_ana(cadenas, "pedido_encolado", tema=tema(), inicio=AHORA + 300) == "cerrada"
        assert cadenas.agenda_de(1, "Rock") == antes
        assert isinstance(await operar_ana(cadenas, "pedido_encolado", de="ana", es_dueno=True, tema=tema(),
                                           inicio=AHORA + 300), dict)
        # vale el catálogo actual: si se abre o se cierra, el oyente lo nota en su próxima operación
        assert await cadenas.publicar(1, cadena("v2", emisora("Rock", peticiones=True)))
        assert isinstance(await operar_ana(cadenas, "pedido_encolado", tema=tema(), inicio=AHORA + 400), dict)
        assert await cadenas.publicar(1, cadena("v3", emisora("Rock", peticiones=False)))
        assert await operar_ana(cadenas, "pedido_encolado", de="carla", tema=tema(), inicio=AHORA + 500) == "cerrada"
    correr_con_reloj(escenario, lambda: AHORA)
