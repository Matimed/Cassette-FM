"""La forma de lo que acepta el sitio al crear emisoras desde la web: todo lo del navegador y lo de la PC es dato hostil."""
import pytest

from cassette_relay import emisoras_nuevas as en
from cassette_relay.emisoras_nuevas import (TopePorHora, nombre_valido, origenes_validos, pedido_de_creacion,
                                            playlist_id)

ID = "4iHcTVQbU4QvIJV5Xao0fs"
CARPETA = "0123456789abcdef"

NOMBRES_MALOS = [
    "../x", "a/b", "a\\b", ".oculta", "-opcion", "$(reboot)", "`id`", ";rm -rf ~", "a\x00b", "a\nb", "a\tb",
    "‮", "ab‮cd", "​", "a b", "\ud800", "x" * 61, "", "   ", "<img src=x onerror=alert(1)>",
    "a|b", "a&b", "~/x", "🎸", 123, True, None, ["a"], {"a": 1}, 1.5,
    "\u3164", "\uffa0", "Rock\ufe0f", "Rock\u034f", "R\u180bock", "Rock\U000e0100", "Ro\u00adck", "Ro\u2060ck", "Ro\u115fck",
    "Ro\u1160ck", "Ro\u17b4ck", "Ro\u17b5ck", "Ro\u180fck", "Ro\u206fck", "\ufeffRock", "Rock\U000e0001", "\u3164 ", "Rock\x85", "\x1fRock", "Rock\x1c",
    "a" + "\u0301" * 59, "x\u0302\u0303\u0301\u0300", "1\u0301\u0302\u0303", "\u0301\u0302\u0303 a",
]


@pytest.mark.parametrize("nombre", NOMBRES_MALOS, ids=[repr(n)[:30] for n in NOMBRES_MALOS])
def test_nombres_malos(nombre):
    assert nombre_valido(nombre) is None
    assert pedido_de_creacion({"nombre": nombre, "spotify": ID}) == (None, en.NOMBRE)


def test_nombre_se_normaliza_y_recorta():
    assert nombre_valido("  Café del Mar ") == "Café del Mar"
    assert nombre_valido("a" * 60) == "a" * 60 and nombre_valido("a" * 61) is None


@pytest.mark.parametrize("texto", [ID, f"spotify:playlist:{ID}", f"https://open.spotify.com/playlist/{ID}",
                                   f"https://open.spotify.com/playlist/{ID}?si=abc123", f"  {ID}  ", f"{ID}\n", f"spotify:playlist:{ID}\n",     # lo pegado con espacios o salto se recorta
                                   f"https://open.spotify.com/intl-es/playlist/{ID}", f"spotify:playlist:{ID}#x"])
def test_playlist_de_link_uri_o_id_da_solo_el_id(texto):
    assert playlist_id(texto) == ID


@pytest.mark.parametrize("texto", [ID[:21], ID + "x", f"spotify:track:{ID}", f"https://evil.example/playlist/{ID}",
                                   f"http://open.spotify.com.evil.example/playlist/{ID}", f"x{ID}", f"{ID}\u2028x", "", "x" * 400, ID[:21] + "ñ", "٣" * 22, 123, None, True,
                                   [ID], f"{ID}?" + "a" * 400])
def test_playlist_mala(texto):
    assert playlist_id(texto) is None


def test_el_pedido_sale_armado_con_lo_validado_y_no_con_el_texto_recibido():
    campos, error = pedido_de_creacion({"nombre": " Rock ", "spotify": f"https://open.spotify.com/playlist/{ID}?si=zz"})
    assert (campos, error) == ({"nombre": "Rock", "spotify": ID}, None)
    campos, error = pedido_de_creacion({"nombre": "Rock", "carpeta": CARPETA, "voz": "dora", "idioma": "es"})
    assert (campos, error) == ({"nombre": "Rock", "carpeta": CARPETA, "voz": "dora", "idioma": "es"}, None)


def test_peticiones_se_acepta_si_es_booleano_y_se_copia():
    campos, error = pedido_de_creacion({"nombre": "Rock", "spotify": ID, "peticiones": False})
    assert (campos, error) == ({"nombre": "Rock", "spotify": ID, "peticiones": False}, None)
    campos, _ = pedido_de_creacion({"nombre": "Rock", "spotify": ID, "peticiones": True})
    assert campos["peticiones"] is True
    campos, _ = pedido_de_creacion({"nombre": "Rock", "spotify": ID})
    assert "peticiones" not in campos


@pytest.mark.parametrize("valor", ["si", "false", 0, 1, None, [True]])
def test_peticiones_que_no_es_booleano_se_rechaza(valor):
    assert pedido_de_creacion({"nombre": "Rock", "spotify": ID, "peticiones": valor}) == (None, en.PETICIONES)


@pytest.mark.parametrize("cuerpo,error", [
    ({"nombre": "R", "spotify": ID, "carpeta": CARPETA}, en.ORIGEN), ({"nombre": "R"}, en.ORIGEN),
    ({"nombre": "R", "spotify": ID, "icono": "/etc/passwd"}, en.CAMPOS), ({"nombre": "R", "spotify": ID, "ruta": "/"}, en.CAMPOS),
    ({"nombre": "R", "carpeta": "/etc"}, en.CARPETA), ({"nombre": "R", "carpeta": "../etc"}, en.CARPETA),
    ({"nombre": "R", "carpeta": CARPETA.upper()}, en.CARPETA), ({"nombre": "R", "carpeta": CARPETA + "0"}, en.CARPETA),
    ({"nombre": "R", "carpeta": CARPETA + "\n"}, en.CARPETA), ({"nombre": "R", "carpeta": 12}, en.CARPETA),
    ({"nombre": "R", "carpeta": CARPETA, "voz": "x\ny"}, en.VOZ), ({"nombre": "R", "carpeta": CARPETA, "voz": 3}, en.VOZ),
    ({"nombre": "R", "carpeta": CARPETA, "voz": ""}, en.VOZ), ({"nombre": "R", "carpeta": CARPETA, "voz": "v" * 61}, en.VOZ),
    ({"nombre": "R", "carpeta": CARPETA, "voz": None}, en.VOZ),
    ({"nombre": "R", "carpeta": CARPETA, "idioma": "fr"}, en.IDIOMA), ({"nombre": "R", "carpeta": CARPETA, "idioma": "ES"}, en.IDIOMA),
    ({"nombre": "R", "spotify": ID, "idioma": ["es"]}, en.IDIOMA),
])
def test_pedidos_malos(cuerpo, error):
    assert pedido_de_creacion(cuerpo) == (None, error)


# --- origenes de la PC ---

def _origenes(**cambios):
    return {"carpetas": [{"id": CARPETA, "nombre": "Rock"}], "voces": [{"alias": "dora", "idioma": "es"}], **cambios}


def test_origenes_validos_se_copian_sin_campos_de_mas():
    assert origenes_validos({"tipo": "origenes", **_origenes(), "ruta": "/home/x"}) == _origenes()


@pytest.mark.parametrize("mensaje", [
    {}, _origenes(carpetas=None), _origenes(voces="x"), _origenes(carpetas=[{"id": CARPETA}]),
    _origenes(carpetas=[{"id": CARPETA, "nombre": "R", "ruta": "/x"}]),         # una ruta de más: se descarta entero
    _origenes(carpetas=[{"id": "xyz", "nombre": "R"}]), _origenes(carpetas=[{"id": CARPETA.upper(), "nombre": "R"}]),
    _origenes(carpetas=[{"id": CARPETA, "nombre": ""}]), _origenes(carpetas=[{"id": CARPETA, "nombre": "x" * 201}]),
    _origenes(carpetas=[{"id": CARPETA, "nombre": "a\nb"}]), _origenes(carpetas=[{"id": CARPETA, "nombre": "a‮b"}]),
    _origenes(carpetas=[{"id": CARPETA, "nombre": 3}]), _origenes(carpetas=["Rock"]),
    _origenes(carpetas=[{"id": CARPETA, "nombre": "R"}] * 301), _origenes(voces=[{"alias": "v", "idioma": "es"}] * 101),
    _origenes(voces=[{"alias": "", "idioma": "es"}]), _origenes(voces=[{"alias": "a\nb", "idioma": "es"}]),
    _origenes(voces=[{"alias": "v" * 61, "idioma": "es"}]), _origenes(voces=[{"alias": "v", "idioma": "fr"}]),
    _origenes(voces=[{"alias": "v"}]), _origenes(voces=[{"alias": "v", "idioma": "es", "voz": "am_puck"}]),
])
def test_origenes_que_no_cumplen_la_forma_se_descartan_enteros(mensaje):
    assert origenes_validos(mensaje) is None


def test_origenes_en_el_tope_pasan():
    carpetas = [{"id": f"{i:016x}", "nombre": "R"} for i in range(300)]
    voces = [{"alias": f"v{i}", "idioma": "en-gb"} for i in range(100)]
    assert origenes_validos({"carpetas": carpetas, "voces": voces}) == {"carpetas": carpetas, "voces": voces}


# --- el tope ---

def test_tope_por_hora_y_por_cuenta():
    ahora = [0.0]
    tope = TopePorHora(3, reloj=lambda: ahora[0])
    for _ in range(3):
        assert tope.disponible(1)
        tope.contar(1)
    assert not tope.disponible(1) and tope.disponible(2)       # otra cuenta tiene el suyo
    ahora[0] = 3599.0
    assert not tope.disponible(1)
    ahora[0] = 3600.0
    assert tope.disponible(1)
