import json
from types import SimpleNamespace

from cassette_fm.vista_cadenas import cadenas, etag, presencia


class RadioFalsa:
    def __init__(self, iconos=None, nombres=("Rock", "Carpeta Jazz"), spotify=True):
        self._iconos = iconos or {}
        self._nombres = nombres
        self._spotify = spotify

    def estaciones(self):
        return [SimpleNamespace(nombre=n, pistas=(), fuente="carpeta" if "Carpeta" in n else "spotify")
                for n in self._nombres]

    def estado(self):
        return {"estaciones": list(self._nombres), "iconos": self._iconos, "spotify": self._spotify}


class AjenasFalsa:
    def __init__(self, directorio=None, presencia=None):
        self._directorio, self._presencia = directorio, presencia

    def directorio(self):
        return self._directorio

    def presencia(self):
        return self._presencia


DIRECTORIO = [
    {"usuario": "ana", "nombre": "Ana", "emisoras": [{"nombre": "Rock", "icono": "abc123"},
                                                     {"nombre": "Cumbia/Vieja", "icono": None}]},
    {"usuario": "caro", "nombre": "Caro", "emisoras": []},
    {"usuario": "juan", "nombre": "Juan", "emisoras": [{"nombre": "Rock", "icono": "v9"}]},
]
PRESENCIA = [
    {"usuario": "caro", "nombre": "Caro", "sintonia": {"usuario": "juan", "emisora": "Rock"}},
    {"usuario": "juan", "nombre": "Juan", "sintonia": {"usuario": "ana", "emisora": "Rock"}},
    {"usuario": "ana", "nombre": "Ana", "sintonia": {"usuario": "ana", "emisora": "Rock"}},
]


def test_vista_propia_primero_con_carpetas():
    vista = cadenas(RadioFalsa(), AjenasFalsa(DIRECTORIO, PRESENCIA), "ana")
    assert [c["usuario"] for c in vista["cadenas"]] == ["ana", "caro", "juan"]
    propia = vista["cadenas"][0]
    assert propia["nombre"] == "Ana"
    # todas las emisoras de la radio (también la de carpeta), no las del directorio
    assert [e["nombre"] for e in propia["emisoras"]] == ["Rock", "Carpeta Jazz"]
    assert vista["cadenas"][2]["emisoras"] == [{"nombre": "Rock", "icono": "/api/icono/juan/Rock?v=v9",
                                               "oyentes": [{"usuario": "caro", "nombre": "Caro"}], "tipo": "mp3",
                                               "disponible": True}]


def _por_nombre(cadena):
    return {e["nombre"]: e for e in cadena["emisoras"]}


def test_vista_propias_con_tipo_y_disponibilidad():
    vista = cadenas(RadioFalsa(), None, None)
    propias = _por_nombre(vista["cadenas"][0])
    assert (propias["Rock"]["tipo"], propias["Rock"]["disponible"]) == ("spotify", True)
    assert (propias["Carpeta Jazz"]["tipo"], propias["Carpeta Jazz"]["disponible"]) == ("mp3", True)


def test_vista_sin_premium_deshabilita_solo_las_de_spotify():
    directorio = [{"usuario": "juan", "nombre": "Juan", "emisoras": [
        {"nombre": "Rock", "icono": None, "tipo": "spotify"}, {"nombre": "Jazz", "icono": None, "tipo": "mp3"},
        {"nombre": "Viejo", "icono": None}, {"nombre": "Raro", "icono": None, "tipo": "otra"}]}]
    vista = cadenas(RadioFalsa(spotify=False), AjenasFalsa(directorio, []), "ana")
    propias = _por_nombre(vista["cadenas"][0])
    assert (propias["Rock"]["tipo"], propias["Rock"]["disponible"]) == ("spotify", False)
    assert (propias["Carpeta Jazz"]["tipo"], propias["Carpeta Jazz"]["disponible"]) == ("mp3", True)
    ajenas = _por_nombre(vista["cadenas"][1])
    assert [(n, ajenas[n]["tipo"], ajenas[n]["disponible"]) for n in ("Rock", "Jazz", "Viejo", "Raro")] == [
        ("Rock", "spotify", False), ("Jazz", "mp3", True), ("Viejo", "mp3", True), ("Raro", "mp3", True)]
    con_premium = cadenas(RadioFalsa(spotify=True), AjenasFalsa(directorio, []), "ana")
    assert _por_nombre(con_premium["cadenas"][1])["Rock"]["disponible"] is True


def test_vista_sin_saber_la_capacidad_todo_disponible():
    radio = RadioFalsa()
    radio.estado = lambda: {"estaciones": [], "iconos": {}}          # una radio sin el campo `spotify`
    vista = cadenas(radio, None, None)
    assert all(e["disponible"] for e in vista["cadenas"][0]["emisoras"])


def test_vista_sin_cuenta():
    vista = cadenas(RadioFalsa(), None, None)
    assert [c["usuario"] for c in vista["cadenas"]] == [""]
    assert vista["cadenas"][0]["nombre"] == ""
    assert [e["nombre"] for e in vista["cadenas"][0]["emisoras"]] == ["Rock", "Carpeta Jazz"]
    assert all(e["oyentes"] == [] and e["icono"] is None for e in vista["cadenas"][0]["emisoras"])
    assert presencia(None, None) == {"escuchando": []}


def test_vista_sin_directorio_todavia_solo_la_propia():
    vista = cadenas(RadioFalsa(), AjenasFalsa(None, None), "ana")
    assert [c["usuario"] for c in vista["cadenas"]] == ["ana"]
    assert vista["cadenas"][0]["nombre"] == "ana"


def test_vista_sin_mi_presencia():
    vista = cadenas(RadioFalsa(), AjenasFalsa(DIRECTORIO, PRESENCIA), "ana")
    # Juan escucha mi Rock: se ve; yo mismo ("ana") no
    assert vista["cadenas"][0]["emisoras"][0]["oyentes"] == [{"usuario": "juan", "nombre": "Juan"}]
    assert presencia(AjenasFalsa(DIRECTORIO, PRESENCIA), "ana") == {"escuchando": PRESENCIA[:2]}


def test_vista_icono_propio_y_ajeno(tmp_path):
    logo = tmp_path / "rock.png"
    logo.write_bytes(b"\x89PNG")
    radio = RadioFalsa({"Rock": str(logo), "Carpeta Jazz": str(tmp_path / "no-existe.png")})
    vista = cadenas(radio, AjenasFalsa(DIRECTORIO, []), "ana")
    rock, jazz = vista["cadenas"][0]["emisoras"]
    assert rock["icono"].startswith("/api/icono/ana/Rock?v=") and len(rock["icono"]) > len("/api/icono/ana/Rock?v=")
    assert str(tmp_path) not in json.dumps(vista)        # nunca rutas de esta PC
    assert jazz["icono"] is None
    # el de una ajena, con su nombre url-encoded
    assert cadenas(radio, AjenasFalsa(DIRECTORIO, []), "caro")["cadenas"][1]["emisoras"][1]["icono"] is None
    assert cadenas(radio, AjenasFalsa(DIRECTORIO, []), "caro")["cadenas"][1]["emisoras"][0]["icono"] == \
        "/api/icono/ana/Rock?v=abc123"


def test_vista_directorio_roto_se_ignora():
    ajenas = AjenasFalsa([{"usuario": "x"}, "basura", {"usuario": "y", "nombre": "Y", "emisoras": [3, {"nombre": "A"}]}],
                         ["basura", {"usuario": "q"}])
    vista = cadenas(RadioFalsa(), ajenas, "ana")
    assert [c["usuario"] for c in vista["cadenas"]] == ["ana", "y"]
    assert presencia(ajenas, "ana") == {"escuchando": []}


def test_etag_como_el_del_sitio():
    import hashlib
    cuerpo = {"escuchando": [{"usuario": "ñ"}]}
    esperado = '"' + hashlib.sha256(json.dumps(cuerpo, ensure_ascii=False).encode()).hexdigest()[:16] + '"'
    assert etag(cuerpo) == esperado
