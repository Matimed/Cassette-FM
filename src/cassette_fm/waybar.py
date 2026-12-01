"""`cassette waybar`: el módulo de Waybar (un `custom` con `"return-type": "json"`). Escribe una línea JSON
(`{"text", "tooltip", "class"}`) cada vez que cambia lo que hay que mostrar, como el ícono del applet de Cinnamon:
mientras suena y se oye, las barritas de puntos que suben y bajan (las de `puntos.js`, en Braille) y el nombre de la
emisora; si suena pero no se oye en esta PC, solo el nombre; apagada, el casete.

Solo se asume Wayland: los glifos dependen de las fuentes instaladas (se le pregunta a fontconfig) y, si no hay ninguna
que sirva, se cae a texto. La lógica es pura; el bucle recibe cómo leer el estado, escribir, dormir y medir el tiempo."""
import json
import math
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass

CUADRO = 0.09           # cada cuánto cambian las barritas (el BARRAS_CUADRO_MS del applet)
CONSULTA = 1.0          # cada cuánto se le pregunta el estado a la radio
CASETE_NERD = "\U000F09D4"      # md-cassette de Nerd Fonts
CASETE_EMOJI = "\U0001F4FC"     # 📼
CASETE_TEXTO = "casete"

# Las de applet/cassette-fm@cassette-fm/puntos.js: cada columna mezcla dos ondas con su propio ritmo (radianes por ms).
RITMOS = ((0.0052, 0.0113), (0.0063, 0.0097), (0.0057, 0.0131), (0.0071, 0.0089), (0.0047, 0.0107))
# Los puntos de un carácter Braille (2 columnas × 4 filas), de abajo hacia arriba en cada columna.
_BITS = ((0x40, 0x04, 0x02, 0x01), (0x80, 0x20, 0x10, 0x08))


@dataclass(frozen=True)
class Glifos:
    casete: str
    braille: bool       # si hay una fuente con Braille: si no, al sonar va solo el nombre


GLIFOS_COMPLETOS = Glifos(casete=CASETE_NERD, braille=True)


def familias_fc(codigo: int) -> list[str]:
    """Las familias de fuente instaladas que tienen el carácter `codigo` (según `fc-list`); [] si no se puede saber."""
    try:
        r = subprocess.run(["fc-list", f":charset={codigo:x}", "family"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    return [linea.strip() for linea in r.stdout.splitlines() if linea.strip()] if r.returncode == 0 else []


def elegir_glifos(familias: Callable[[int], list[str]]) -> Glifos:
    """El casete de Nerd Fonts solo si lo tiene una Nerd Font (U+F09D4 es de uso privado: otras fuentes, como Unifont
    CSUR, tienen ahí otro dibujo); si no, el 📼 si hay una fuente con emoji; si no, la palabra."""
    if any("nerd" in f.casefold() for f in familias(0xF09D4)):
        casete = CASETE_NERD
    elif familias(0x1F4FC):
        casete = CASETE_EMOJI
    else:
        casete = CASETE_TEXTO
    return Glifos(casete=casete, braille=bool(familias(0x28FF)))


def alturas(ms: float, columnas: int = 4, filas: int = 4) -> list[int]:
    """Cuántos puntos prendidos (de 1 a `filas`, desde abajo) tiene cada columna en el instante `ms`: `alturas` de
    puntos.js, redondeando como el `Math.round` de JS."""
    salida = []
    for c in range(columnas):
        a, b = RITMOS[c % len(RITMOS)]
        fase = c * 2.1
        v = 0.5 + 0.3 * math.sin(ms * a + fase) + 0.2 * math.sin(ms * b + fase * 1.3)
        salida.append(1 + math.floor(v * (filas - 1) + 0.5))
    return salida


def barritas(ms: float) -> str:
    """La grilla de 4×4 puntos del applet en dos caracteres Braille (cada uno, dos columnas)."""
    columnas = alturas(ms)
    texto = ""
    for par in range(0, len(columnas), 2):
        bits = 0
        for lado, altura in enumerate(columnas[par:par + 2]):
            for fila in range(altura):
                bits |= _BITS[lado][fila]
        texto += chr(0x2800 + bits)
    return texto


def _clase(estado: dict | None) -> str:
    if estado is None:
        return "caida"
    if not estado.get("encendida"):
        return "apagada"
    return "muda" if estado.get("monitor_local") is False else "sonando"


def modulo(estado: dict | None, ms: float = 0, glifos: Glifos = GLIFOS_COMPLETOS) -> dict:
    """Lo que muestra Waybar para el `estado` de `GET /estado` (None: la radio no responde) en el instante `ms`."""
    clase = _clase(estado)
    if estado is None:
        return {"text": glifos.casete, "tooltip": "cassette-fm no responde", "class": clase}
    aviso = [estado["aviso"]] if estado.get("aviso") else []
    if clase == "apagada":
        return {"text": glifos.casete, "tooltip": "\n".join([f"Apagada · volumen {estado.get('volumen')}", *aviso]),
                "class": clase}
    titulo = estado.get("estacion") or "cassette-fm"
    if estado.get("usuario"):
        titulo = f"{titulo} · @{estado['usuario']}"
    lineas = [titulo]
    if estado.get("pista"):
        lineas.append(estado["pista"])
    lineas.append(f"Volumen {estado.get('volumen')}")
    if "oyentes" in estado:
        n = estado["oyentes"]
        lineas.append(f"{n} oyente{'' if n == 1 else 's'}")
    if clase == "muda":
        lineas.append("No se oye en esta PC")
    texto = f"{barritas(ms)} {titulo}" if clase == "sonando" and glifos.braille else titulo
    return {"text": texto, "tooltip": "\n".join(lineas + aviso), "class": clase}


def correr(leer: Callable[[], dict | None], escribir: Callable[[str], None],
           dormir: Callable[[float], None] = time.sleep, ahora: Callable[[], float] = time.monotonic,
           glifos: Glifos = GLIFOS_COMPLETOS, vueltas: int | None = None) -> int:
    """El bucle del módulo: consulta la radio cada `CONSULTA` s y escribe solo cuando la línea cambia (mientras suena,
    las barritas cambian cada `CUADRO` s). Si Waybar cierra la tubería (se recargó), termina sin error."""
    anterior = None
    estado = None
    proxima = -math.inf
    hechas = 0
    try:
        while vueltas is None or hechas < vueltas:
            if ahora() >= proxima:
                estado = leer()
                proxima = ahora() + CONSULTA
            m = modulo(estado, ahora() * 1000, glifos)
            linea = json.dumps(m, ensure_ascii=False)
            if linea != anterior:
                escribir(linea)
                anterior = linea
            hechas += 1
            anima = m["class"] == "sonando" and glifos.braille
            dormir(CUADRO if anima else max(0.0, proxima - ahora()))
    except BrokenPipeError:
        return 0
    return 0
