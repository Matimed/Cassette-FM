"""`cassette dial --ventana`: el dial de la terminal en una ventana propia, para atarlo a un atajo o al clic del módulo de
Waybar. Solo se asume Wayland: la terminal sale de `$TERMINAL`, de `xdg-terminal-exec` o de una lista corta, con la
clase (app-id) `cassette-fm.dial` cuando la terminal deja ponerla (así una regla del compositor la hace flotar).

Si el dial ya está abierto, `--ventana` lo cierra: el dial de la ventana guarda su PID y, como no depende del
compositor, anda en cualquiera. La lógica es pura; la CLI lanza y mata los procesos."""
import os
import shlex
import tempfile
from collections.abc import Callable
from pathlib import Path

CLASE = "cassette-fm.dial"
# Lo que tiene que poder importar un Python para correr el dial de logos (dial_gtk.py): GTK3 con cairo.
PRUEBA_GTK = ("import gi; gi.require_version('Gtk', '3.0'); gi.require_foreign('cairo'); "
              "from gi.repository import Gtk")

# Cómo pedirle a cada terminal que corra `dial` (y, si sabe, con nuestra clase).
_PLANTILLAS: dict[str, Callable[[str, list[str]], list[str]]] = {
    "xdg-terminal-exec": lambda ruta, dial: [ruta, f"--app-id={CLASE}", *dial],
    "foot": lambda ruta, dial: [ruta, f"--app-id={CLASE}", *dial],
    "kitty": lambda ruta, dial: [ruta, "--class", CLASE, *dial],
    "alacritty": lambda ruta, dial: [ruta, "--class", CLASE, "-e", *dial],
    "ghostty": lambda ruta, dial: [ruta, f"--class={CLASE}", "-e", *dial],
    "wezterm": lambda ruta, dial: [ruta, "start", "--class", CLASE, "--", *dial],
    "konsole": lambda ruta, dial: [ruta, "-e", *dial],
    "gnome-terminal": lambda ruta, dial: [ruta, "--", *dial],
}
# Si no hay `$TERMINAL` ni `xdg-terminal-exec`: primero las que aceptan la clase.
_LISTA = ("foot", "kitty", "alacritty", "ghostty", "wezterm", "konsole", "gnome-terminal")


def _armar(ruta: str, dial: list[str]) -> list[str]:
    plantilla = _PLANTILLAS.get(os.path.basename(ruta))
    return plantilla(ruta, dial) if plantilla else [ruta, "-e", *dial]


def comando_terminal(dial: list[str], quien: Callable[[str], str | None], terminal: str | None) -> list[str] | None:
    """El comando que abre una terminal nueva corriendo `dial`, o None si no hay ninguna. `quien` es `shutil.which`;
    `terminal`, el valor de `$TERMINAL` (de él se usa el programa, no sus argumentos)."""
    if terminal:
        try:
            programa = shlex.split(terminal)[0]
        except (ValueError, IndexError):
            programa = None
        ruta = quien(programa) if programa else None
        if ruta:
            return _armar(ruta, dial)
    for nombre in ("xdg-terminal-exec", *_LISTA):
        ruta = quien(nombre)
        if ruta:
            return _armar(ruta, dial)
    return None


def ruta_pid(runtime: str | None) -> Path:
    """Dónde guarda su PID el dial de la ventana (en `$XDG_RUNTIME_DIR`, o en el temporal si no está)."""
    base = Path(runtime) if runtime else Path(tempfile.gettempdir()) / f"cassette-fm-{os.getuid()}"
    return base / "cassette-fm" / "dial-ventana.pid"


def leer_cmdline(pid: int) -> bytes | None:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return None


def dial_abierto(texto_pid: str | None, cmdline: Callable[[int], bytes | None]) -> int | None:
    """El PID del dial de la ventana si sigue abierto; None si no hay, murió, o el PID ya es de otro proceso (el dial
    se cerró sin borrar su archivo): así nunca se mata algo ajeno."""
    try:
        pid = int((texto_pid or "").strip())
    except ValueError:
        return None
    argumentos = cmdline(pid)
    if argumentos is None:
        return None
    partes = argumentos.split(b"\0")
    # el de la terminal (`cassette dial --en-ventana`) o el de logos (`python3 …/dial_gtk.py --en-ventana`)
    es_nuestro = (any(p.endswith(b"cassette") or p.endswith(b"dial_gtk.py") for p in partes)
                  and b"--en-ventana" in partes)
    return pid if es_nuestro else None


def pythons_del_sistema(quien: Callable[[str], str | None], venv: str | None,
                        existe: Callable[[str], bool] = os.path.exists) -> list[str]:
    """Los Python que pueden correr el dial de logos: el del sistema y el `python3` del PATH, salvo el del .venv
    (`venv`, el sys.prefix de cassette), que no tiene PyGObject. Sin repetidos."""
    candidatos = ["/usr/bin/python3"] if existe("/usr/bin/python3") else []
    del_path = quien("python3")
    if del_path and venv:
        dentro = os.path.abspath(del_path).startswith(os.path.abspath(venv) + os.sep)
        del_path = None if dentro else del_path
    if del_path and del_path not in candidatos:
        candidatos.append(del_path)
    return candidatos


def comando_dial_gtk(python: str, script: str, puerto: int | None) -> list[str]:
    """El dial de logos: siempre con el puerto (no lee config.toml) y con la marca para que el atajo lo cierre."""
    argv = [python, script, "--en-ventana"]
    if puerto is not None:
        argv += ["--puerto", str(puerto)]
    return argv
