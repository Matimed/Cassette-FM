"""La lógica pura de la ventana de emisora nueva (`nueva_ventana.py`): la misma del modal del applet (`logic.js`), sin
GTK, así que corre con el Python del .venv."""
import json

import pytest

from cassette_fm import nueva_ventana as n

DORA = {"alias": "dora", "voz": "ef_dora", "idioma": "es", "emisoras": []}
PUCK = {"alias": "puck", "voz": "am_puck", "idioma": "en-us", "emisoras": ["Happy Eighties", "Rock"]}
SARAH = {"alias": "sarah", "voz": "af_sarah", "idioma": "en-gb", "emisoras": []}
VOCES = [DORA, PUCK, SARAH]


# --- las voces ---

def test_parsear_voces():
    assert n.parsear_voces(json.dumps(VOCES)) == VOCES
    assert n.parsear_voces("[]") == []


@pytest.mark.parametrize("texto", [
    None, "", "no es json", "{}", '"dora"', "[1]", "[null]",
    '[{"alias": "a", "idioma": "es"}]',                                   # sin emisoras
    '[{"alias": 3, "idioma": "es", "emisoras": []}]',                     # alias que no es texto
    '[{"alias": "a", "idioma": "es", "emisoras": "x"}]',                  # emisoras que no es lista
    '[{"alias": "a", "idioma": null, "emisoras": []}]',
    json.dumps([DORA, {"alias": "x"}]),                                   # una mala invalida todo
])
def test_parsear_voces_rechaza_lo_que_no_es_una_lista_de_voces(texto):
    assert n.parsear_voces(texto) is None


def test_idioma_base():
    assert [n.idioma_base(i) for i in ("es", "en", "en-gb", "es-AR", "fr", "", None, 3)] == \
        ["es", "en", "en", "es", "", "", "", ""]


def test_voces_del_idioma():
    assert n.voces_del_idioma(VOCES, "") == VOCES
    assert n.voces_del_idioma(VOCES, "es") == [DORA]
    assert n.voces_del_idioma(VOCES, "en") == [PUCK, SARAH]           # en-us y en-gb hablan inglés
    assert n.voces_del_idioma([], "es") == []


def test_etiqueta_de_voz():
    assert n.etiqueta_de_voz(None) == "Al azar"
    assert n.etiqueta_de_voz(DORA) == "dora"
    assert n.etiqueta_de_voz(PUCK) == "puck · Happy Eighties, Rock"


def test_elegir_voz_con_idioma_cualquiera_toma_el_de_la_voz():
    assert n.elegir_voz(n.Seleccion("", None), SARAH) == n.Seleccion("en", SARAH)
    assert n.elegir_voz(n.Seleccion("es", None), DORA) == n.Seleccion("es", DORA)
    assert n.elegir_voz(n.Seleccion("en", PUCK), None) == n.Seleccion("en", None)       # volver a «Al azar»
    assert n.elegir_voz(n.Seleccion("", DORA), None) == n.Seleccion("", None)


def test_elegir_idioma_suelta_la_voz_si_no_habla_ese_idioma():
    assert n.elegir_idioma(n.Seleccion("", DORA), "en") == n.Seleccion("en", None)
    assert n.elegir_idioma(n.Seleccion("", DORA), "es") == n.Seleccion("es", DORA)
    assert n.elegir_idioma(n.Seleccion("en", PUCK), "") == n.Seleccion("", PUCK)
    assert n.elegir_idioma(n.Seleccion("", None), "es") == n.Seleccion("es", None)


# --- crear ---

def test_faltante():
    assert n.faltante("", "x") == "Falta el nombre"
    assert n.faltante("   ", "x") == "Falta el nombre"
    assert n.faltante("X", "") == "Falta la playlist o la carpeta"
    assert n.faltante("X", "  ") == "Falta la playlist o la carpeta"
    assert n.faltante("X", "/m/Rock") is None


def test_argumentos_nueva_minimos():
    assert n.argumentos_nueva("/bin/cassette", "Rock", "/m/Rock", n.Seleccion("", None), None) == \
        ["/bin/cassette", "nueva", "--", "Rock", "/m/Rock"]


def test_argumentos_nueva_completos_con_opciones_antes_de_los_posicionales():
    argv = n.argumentos_nueva("/bin/cassette", "Rock", "/m/Rock", n.Seleccion("es", DORA), "/i/logo.png")
    assert argv == ["/bin/cassette", "nueva", "--voz", "dora", "--idioma", "es", "--icono=/i/logo.png",
                    "--", "Rock", "/m/Rock"]


def test_argumentos_nueva_sin_peticiones():
    argv = n.argumentos_nueva("/bin/cassette", "Rock", "/m/Rock", n.Seleccion("", None), None, peticiones=False)
    assert argv == ["/bin/cassette", "nueva", "--sin-peticiones", "--", "Rock", "/m/Rock"]
    assert "--sin-peticiones" not in n.argumentos_nueva("/bin/cassette", "Rock", "/m/Rock", n.Seleccion("", None), None)


def test_argumentos_nueva_con_texto_que_parece_opcion_va_despues_de_los_dos_guiones():
    """Un nombre, un origen o un logo que empiezan con «-» no se pueden tomar por opciones: son datos, sin shell."""
    argv = n.argumentos_nueva("/bin/cassette", "--si", "-x; rm -rf ~", n.Seleccion("", None), "-logo.png")
    assert argv == ["/bin/cassette", "nueva", "--icono=-logo.png", "--", "--si", "-x; rm -rf ~"]
    assert argv.index("--") < argv.index("--si")


def test_argumentos_nueva_no_toca_el_texto():
    """Sin recortar ni escapar: el nombre va tal cual (`cassette nueva` valida); cada cosa es un solo argumento."""
    argv = n.argumentos_nueva("/bin/cassette", " $(reboot) `id` ", "https://x/y z", n.Seleccion("", None), None)
    assert argv[-2:] == [" $(reboot) `id` ", "https://x/y z"] and len(argv) == 5


# --- el error ---

def test_mensaje_de_error_es_la_ultima_linea_de_stderr():
    assert n.mensaje_de_error(1, "algo\n", "Traceback…\n  x\nya existe una emisora «X»\n") == "ya existe una emisora «X»"


def test_mensaje_de_error_sin_stderr_usa_la_ultima_linea_de_stdout():
    assert n.mensaje_de_error(1, "✓ listo\nla radio no pudo releer\n\n", "  \n") == "la radio no pudo releer"


def test_mensaje_de_error_sin_nada_dice_el_codigo():
    assert n.mensaje_de_error(2, "", "") == "cassette nueva terminó con error (código 2)"
    assert n.mensaje_de_error(2, None, None) == "cassette nueva terminó con error (código 2)"


# --- el comando que lanza la ventana ---

def test_comando_nueva_gtk():
    assert n.comando_nueva_gtk("/usr/bin/python3", "/x/nueva_gtk.py", "/bin/cassette") == \
        ["/usr/bin/python3", "/x/nueva_gtk.py", "--cassette", "/bin/cassette"]
