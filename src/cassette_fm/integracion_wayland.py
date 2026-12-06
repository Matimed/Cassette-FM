"""`cassette wayland`: integra cassette-fm con lo que haya en el escritorio, sin dar nada por supuesto más que Wayland.

- **Waybar**, si hay una configuración de usuario: suma el módulo `custom/cassette-fm` (`cassette waybar`) al principio
  de `modules-right`, con copia del original; si la estructura no se reconoce, no se toca y se muestra qué pegar.
- **Hyprland**, solo dentro de una sesión (así se puede verificar): el atajo Super+Alt+R para `cassette dial --ventana`
  y las reglas que hacen flotar su ventana, en un archivo propio incluido desde el principal. Hay tres sintaxis: Lua
  (0.55 en adelante, si existe `hyprland.lua`), hyprlang de la 0.53 en adelante y hyprlang anterior. Después de
  escribir se recarga y, si aparece un error nuevo, se deja todo como estaba.

Las funciones de texto son puras; `instalar` recibe el entorno y cómo correr comandos."""
import json
import re
import shlex
from collections.abc import Callable
from pathlib import Path

from cassette_fm.ventana_dial import CLASE

MODULO = "custom/cassette-fm"
_MODMASK = 72               # SUPER (64) + ALT (8)
_TECLA = "R"
_REGLA_CLASE = "^(" + CLASE.replace(".", "\\.") + ")$"        # ^(cassette-fm\.dial)$
_TAMANO = "875 600"
_ENCABEZADO = "cassette-fm: el dial (lo escribe `cassette wayland`; si lo volvés a correr, se reescribe)."
_OCUPADO = "Super+Alt+R ya está ocupado: cambiá la tecla y sacale el comentario a la línea de abajo."
MARCA_CSS = "/* cassette-fm */"
_CSS = (f"{MARCA_CSS}\n"
        "#custom-cassette-fm { margin: 0 7.5px; }\n"
        "#custom-cassette-fm.apagada, #custom-cassette-fm.muda, #custom-cassette-fm.caida { opacity: 0.5; }\n")

Correr = Callable[[list[str]], tuple[int, str]]


# --- Hyprland ---

def version(texto: str) -> tuple[int, int] | None:
    """(mayor, menor) de la salida de `hyprctl version -j`; None si no se entiende."""
    try:
        datos = json.loads(texto)
    except ValueError:
        return None
    if not isinstance(datos, dict):
        return None
    for clave in ("tag", "version"):
        m = re.search(r"(\d+)\.(\d+)", str(datos.get(clave) or ""))
        if m:
            return int(m.group(1)), int(m.group(2))
    return None


def atajo_libre(binds: list[dict]) -> bool:
    """Si Super+Alt+R no lo usa otra cosa (un atajo nuestro de antes no cuenta)."""
    return not any(b.get("modmask") == _MODMASK and str(b.get("key", "")).casefold() == _TECLA.casefold()
                   and "cassette" not in str(b.get("arg", "")) for b in binds if isinstance(b, dict))


def _comando(cassette: str, *args: str) -> str:
    return " ".join([shlex.quote(cassette), *args])


def conf_hyprlang(cassette: str, sintaxis_nueva: bool, libre: bool) -> str:
    comando = _comando(cassette, "dial", "--ventana")
    if sintaxis_nueva:          # 0.53 en adelante
        atajo = f"bindd = SUPER ALT, {_TECLA}, cassette-fm: dial, exec, {comando}"
        reglas = [f"windowrule = {efecto}, match:class {_REGLA_CLASE}"
                  for efecto in ("float on", "center on", f"size {_TAMANO}")]
    else:
        atajo = f"bind = SUPER ALT, {_TECLA}, exec, {comando}"
        reglas = [f"windowrulev2 = {efecto}, class:{_REGLA_CLASE}" for efecto in ("float", "center", f"size {_TAMANO}")]
    lineas = [f"# {_ENCABEZADO}"]
    lineas += [atajo] if libre else [f"# {_OCUPADO}", f"# {atajo}"]
    return "\n".join(lineas + reglas) + "\n"


def _lua(texto: str) -> str:
    return '"' + texto.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def conf_lua(cassette: str, libre: bool) -> str:
    atajo = f"hl.bind({_lua('SUPER + ALT + ' + _TECLA)}, hl.dsp.exec_cmd({_lua(_comando(cassette, 'dial', '--ventana'))}))"
    lineas = [f"-- {_ENCABEZADO}"]
    lineas += [atajo] if libre else [f"-- {_OCUPADO}", f"-- {atajo}"]
    lineas += ["hl.window_rule({",
               '    name   = "cassette-fm-dial",',
               f"    match  = {{ class = {_lua(_REGLA_CLASE)} }},",
               "    float  = true,",
               "    center = true,",
               f"    size   = {_lua(_TAMANO)},",
               "})"]
    return "\n".join(lineas) + "\n"


def incluir(texto: str, linea: str) -> str:
    """El archivo principal con `linea` al final, salvo que ya la tenga."""
    if any(l.strip() == linea for l in texto.splitlines()):
        return texto
    separador = "" if texto == "" or texto.endswith("\n") else "\n"
    return f"{texto}{separador}{linea}\n"


# --- Waybar ---

def modulo_waybar(cassette: str) -> dict:
    return {
        "exec": _comando(cassette, "waybar"),
        "return-type": "json",
        "format": "{}",                  # el ícono (las barritas o el casete) ya viene en el texto
        "max-length": 30,
        "escape": True,                  # un "&" en el nombre de una emisora no rompe el markup de Pango
        "tooltip": True,
        "on-click": _comando(cassette, "dial", "--ventana"),
        "on-click-right": _comando(cassette, "toggle"),
        "on-click-middle": _comando(cassette, "nueva", "--ventana"),       # la ventana de emisora nueva
        "on-scroll-up": _comando(cassette, "next"),
        "on-scroll-down": _comando(cassette, "prev"),
        "smooth-scrolling-threshold": 2,
        "restart-interval": 5,           # si el proceso se muere igual (config.toml roto, por ejemplo), Waybar lo relanza
    }


def _sin_comentarios(texto: str) -> str:
    """El JSONC con los comentarios (`//` y `/* */`, fuera de las cadenas) cambiados por espacios: mismo largo, así las
    posiciones valen para el texto original."""
    salida = list(texto)
    i, n, en_cadena = 0, len(texto), False
    while i < n:
        c = texto[i]
        if en_cadena:
            if c == "\\":
                i += 2
                continue
            en_cadena = c != '"'
            i += 1
        elif c == '"':
            en_cadena = True
            i += 1
        elif texto.startswith("//", i) or texto.startswith("/*", i):
            if texto[i + 1] == "/":
                fin = texto.find("\n", i)
                fin = n if fin == -1 else fin
            else:
                fin = texto.find("*/", i + 2)
                fin = n if fin == -1 else fin + 2
            for j in range(i, fin):
                if salida[j] != "\n":
                    salida[j] = " "
            i = fin
        else:
            i += 1
    return "".join(salida)


def _entiende(texto: str) -> dict | None:
    try:
        datos = json.loads(_sin_comentarios(texto))
    except ValueError:
        return None
    if not isinstance(datos, dict) or not isinstance(datos.get("modules-right"), list):
        return None
    return datos


def agregar_modulo_waybar(texto: str, definicion: dict) -> str | None:
    """La configuración con el módulo al principio de `modules-right` y su definición al principio del objeto; el mismo
    texto si ya lo tenía; None si no es un único objeto con `modules-right` que se entienda (no se toca)."""
    datos = _entiende(texto)
    if datos is None:
        return None
    if MODULO in datos or MODULO in datos["modules-right"]:
        return texto
    limpio = _sin_comentarios(texto)
    listas = list(re.finditer(r'"modules-right"\s*:\s*\[', limpio))
    if len(listas) != 1:
        return None
    despues = listas[0].end()
    espacio = re.match(r"\s*", texto[despues:]).group(0)
    if limpio[despues + len(espacio):].startswith("]"):
        entrada = f'"{MODULO}"'
    else:
        entrada = f'{espacio}"{MODULO}",' if espacio else f'"{MODULO}", '
    abre = limpio.index("{") + 1
    bloque = json.dumps({MODULO: definicion}, indent=2, ensure_ascii=False)[1:-1].strip("\n")
    nuevo = texto[:despues] + entrada + texto[despues:]
    nuevo = nuevo[:abre] + "\n" + bloque + "," + nuevo[abre:]
    final = _entiende(nuevo)
    if final is None or final["modules-right"][:1] != [MODULO] or final.get(MODULO) != definicion:
        return None
    return nuevo


def agregar_css(texto: str) -> str:
    if MARCA_CSS in texto:
        return texto
    separador = "" if texto == "" or texto.endswith("\n") else "\n"
    return f"{texto}{separador}\n{_CSS}"


# --- la instalación ---

def _instalar_waybar(cassette: str, carpeta: Path, correr: Correr) -> list[str]:
    definicion = modulo_waybar(cassette)
    bloque = json.dumps({MODULO: definicion}, indent=2, ensure_ascii=False)
    a_mano = f'sumá esta definición y "{MODULO}" a "modules-right":\n{bloque}'
    config = next((carpeta / n for n in ("config.jsonc", "config") if (carpeta / n).is_file()), None)
    if config is None:
        return [f"Waybar: no encontré tu configuración en {carpeta}. Si usás Waybar, {a_mano}"]
    texto = config.read_text()
    nuevo = agregar_modulo_waybar(texto, definicion)
    if nuevo is None:
        return [f"Waybar: no reconozco la estructura de {config} (¿varias barras?) y no lo toco. A mano, {a_mano}"]
    mensajes, cambio = [], False
    if nuevo == texto:
        ya = _entiende(texto).get(MODULO)
        if isinstance(ya, dict) and "on-click-middle" not in ya:      # una instalación de antes de la ventana nueva
            mensajes.append(f"Waybar: el módulo ya estaba en {config}, pero sin el clic del medio (crear una emisora): "
                            f'sumale "on-click-middle": {json.dumps(definicion["on-click-middle"], ensure_ascii=False)}')
        else:
            mensajes.append(f"Waybar: el módulo ya estaba en {config}")
    else:
        respaldo = config.with_name(config.name + ".cassette-fm.bak")
        respaldo.write_text(texto)
        config.write_text(nuevo)
        cambio = True
        mensajes.append(f"Waybar: módulo agregado a {config} (el original quedó en {respaldo.name})")
    estilo = carpeta / "style.css"
    if estilo.is_file():
        css = estilo.read_text()
        if agregar_css(css) != css:
            estilo.write_text(agregar_css(css))
            cambio = True
            mensajes.append(f"Waybar: estilo del módulo agregado a {estilo}")
    if cambio:
        correr(["pkill", "-SIGUSR2", "-x", "waybar"])           # si está abierta, relee la configuración
    return mensajes


def _errores(correr: Correr) -> list[str]:
    _, salida = correr(["hyprctl", "configerrors", "-j"])
    try:
        errores = json.loads(salida)
    except ValueError:
        return []
    return [e for e in errores if isinstance(e, str) and e.strip()] if isinstance(errores, list) else []


def _instalar_hyprland(cassette: str, carpeta: Path, entorno: dict, correr: Correr) -> list[str]:
    lua, conf = carpeta / "hyprland.lua", carpeta / "hyprland.conf"
    if not entorno.get("HYPRLAND_INSTANCE_SIGNATURE"):
        if lua.is_file() or conf.is_file():
            return ["Hyprland: no estás en una sesión de Hyprland, así que no toco su configuración (no la podría "
                    "verificar). Corré `cassette wayland` desde Hyprland para el atajo del dial."]
        return []
    try:
        binds = json.loads(correr(["hyprctl", "binds", "-j"])[1])
    except ValueError:
        binds = []
    libre = atajo_libre(binds if isinstance(binds, list) else [])
    if lua.is_file():
        principal, propio = lua, carpeta / "cassette_fm.lua"
        contenido, linea = conf_lua(cassette, libre), 'require("cassette_fm")'
    elif conf.is_file():
        actual = version(correr(["hyprctl", "version", "-j"])[1])
        principal, propio = conf, carpeta / "cassette-fm.conf"
        contenido, linea = conf_hyprlang(cassette, actual is None or actual >= (0, 53), libre), f"source = {propio}"
    else:
        return [f"Hyprland: no encontré hyprland.lua ni hyprland.conf en {carpeta}; no toco nada."]
    texto_principal = principal.read_text()
    texto_propio = propio.read_text() if propio.is_file() else None
    nuevo_principal = incluir(texto_principal, linea)
    if nuevo_principal == texto_principal and texto_propio == contenido:
        return ["Hyprland: el atajo del dial ya estaba" + (" (Super+Alt+R)." if libre else ".")]
    errores_antes = set(_errores(correr))
    propio.write_text(contenido)
    principal.write_text(nuevo_principal)
    correr(["hyprctl", "reload"])
    nuevos = [e for e in _errores(correr) if e not in errores_antes]
    if nuevos:
        principal.write_text(texto_principal)
        if texto_propio is None:
            propio.unlink()
        else:
            propio.write_text(texto_propio)
        correr(["hyprctl", "reload"])
        return [f"Hyprland no aceptó la configuración ({nuevos[0]}), así que la dejé como estaba. Para el atajo del "
                f"dial, adaptá esto a tu versión de Hyprland y sumalo a mano:\n{contenido}"]
    mensajes = [f"Hyprland: {propio.name} con el atajo del dial y su ventana flotante, incluido desde {principal.name}"]
    if libre:
        mensajes.append("Hyprland: el dial se abre y se cierra con Super+Alt+R.")
    else:
        mensajes.append(f"Hyprland: Super+Alt+R ya está ocupado, así que el atajo quedó comentado en {propio}: "
                        "elegí otra tecla y sacale el comentario.")
    return mensajes


def instalar(cassette: str, config_dir: Path, entorno: dict, correr: Correr) -> list[str]:
    """Integra lo que haya (Waybar, Hyprland) y devuelve qué hizo, para mostrárselo a la persona."""
    config_dir = Path(config_dir)
    return (_instalar_waybar(cassette, config_dir / "waybar", correr)
            + _instalar_hyprland(cassette, config_dir / "hypr", entorno, correr))
