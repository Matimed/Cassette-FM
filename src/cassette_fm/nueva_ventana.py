"""La lógica de la ventana de emisora nueva (`nueva_gtk.py`), sin GTK para poder probarla con el Python del .venv: las
voces según el idioma, los argumentos de `cassette nueva` y el error que se muestra. Es el equivalente de lo puro de
`applet/cassette-fm@cassette-fm/logic.js` (el modal `DialogoEmisora`). Compatible con Python 3.10, porque la corre
también el Python del sistema."""
from __future__ import annotations

import json
from typing import NamedTuple


class Seleccion(NamedTuple):
    """Lo elegido en la ventana: el idioma ("", "es" o "en") y la voz (una de las de `cassette voces --json`, o None
    para «Al azar»)."""
    idioma: str
    voz: dict | None


def parsear_voces(texto) -> list[dict] | None:
    """La salida de `cassette voces --json`: [{alias, voz, idioma, emisoras}]; cualquier otra cosa, None."""
    if not isinstance(texto, str):
        return None
    try:
        voces = json.loads(texto)
    except ValueError:
        return None
    if not isinstance(voces, list):
        return None
    for v in voces:
        if not (isinstance(v, dict) and isinstance(v.get("alias"), str) and isinstance(v.get("idioma"), str)
                and isinstance(v.get("emisoras"), list)):
            return None
    return voces


def idioma_base(idioma) -> str:
    """«es» o «en» («en-gb» habla inglés); "" si no es ninguno."""
    base = idioma.split("-")[0] if isinstance(idioma, str) else ""
    return base if base in ("es", "en") else ""


def voces_del_idioma(voces: list[dict], idioma: str) -> list[dict]:
    if idioma == "":
        return voces
    return [v for v in voces if idioma_base(v["idioma"]) == idioma]


def etiqueta_de_voz(voz: dict | None) -> str:
    if not voz:
        return "Al azar"
    return f"{voz['alias']} · {', '.join(voz['emisoras'])}" if voz["emisoras"] else voz["alias"]


def elegir_voz(seleccion: Seleccion, voz: dict | None) -> Seleccion:
    """Elegir una voz con el idioma en «Cualquiera» deja el idioma de la voz."""
    idioma = idioma_base(voz["idioma"]) if seleccion.idioma == "" and voz else seleccion.idioma
    return Seleccion(idioma, voz)


def elegir_idioma(seleccion: Seleccion, idioma: str) -> Seleccion:
    """Cambiar de idioma suelta la voz si no habla el idioma nuevo (vuelve a «Al azar»)."""
    habla = not seleccion.voz or idioma == "" or idioma_base(seleccion.voz["idioma"]) == idioma
    return Seleccion(idioma, seleccion.voz if habla else None)


def faltante(nombre: str, origen: str) -> str | None:
    if not nombre.strip():
        return "Falta el nombre"
    if not origen.strip():
        return "Falta la playlist o la carpeta"
    return None


def argumentos_nueva(cassette: str, nombre: str, origen: str, seleccion: Seleccion, icono: str | None,
                     peticiones: bool = True) -> list[str]:
    """El comando `cassette nueva`, un argumento por elemento (se lanza sin shell). Las opciones van antes de «--» para
    que un nombre o un origen que empiecen con «-» no se tomen por opciones, y cada valor pegado a la suya
    (`--icono=…`). El texto va tal cual: lo valida `cassette nueva`."""
    argv = [cassette, "nueva"]
    if seleccion.voz:
        argv += ["--voz", seleccion.voz["alias"]]
    if seleccion.idioma != "":
        argv += ["--idioma", seleccion.idioma]
    if icono:
        argv.append(f"--icono={icono}")
    if not peticiones:
        argv.append("--sin-peticiones")
    return argv + ["--", nombre, origen]


def _ultima_linea(texto) -> str:
    lineas = [l.strip() for l in (texto or "").splitlines() if l.strip()]
    return lineas[-1] if lineas else ""


def mensaje_de_error(codigo: int, stdout, stderr) -> str:
    """Lo que se le muestra a la persona cuando `cassette nueva` falla: la última línea de stderr o, si no hay, la de
    stdout (como `mensajeDeError` del applet, pero sin volcar un traceback entero)."""
    return (_ultima_linea(stderr) or _ultima_linea(stdout)
            or f"cassette nueva terminó con error (código {codigo})")


def comando_nueva_gtk(python: str, script: str, cassette: str) -> list[str]:
    """La ventana de emisora nueva (`nueva_gtk.py`) con el `cassette` que va a correr por dentro."""
    return [python, script, "--cassette", cassette]
