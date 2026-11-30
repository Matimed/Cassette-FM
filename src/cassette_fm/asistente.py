"""El asistente de `cassette setup`: guía, paso a paso, lo que falta para dejar la radio andando (Spotify, la primera
emisora y la cuenta en el sitio). Cada paso sabe si ya está hecho, así que volver a correrlo no repite nada.

Todo lo que toca la PC (preguntar, abrir el navegador, correr procesos, hablarle a la radio, crear la emisora, registrar
la cuenta) entra por el `Entorno`: los tests lo reemplazan con dobles. La clave de Soloist no pasa por `decir`."""
import os
import re
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from cassette_fm import config
from cassette_fm.config import ConfigSpotify, ErrorConfig, Rutas

SITIO_POR_DEFECTO = "https://cassette-fm-dev.onrender.com"
URL_DASHBOARD = "https://developer.spotify.com/dashboard"
URL_SOLOIST = "https://developer.spotify.com/dashboard/soloist"

_CLIENT_ID = re.compile(r"[0-9a-fA-F]{32}")
_ESPERA_RADIO = 20          # intentos, de a 1 s


def redirect_uri() -> str:
    return f"http://127.0.0.1:{ConfigSpotify().puerto_login}/callback"


@dataclass
class Entorno:
    rutas: Rutas
    puerto: int
    repo: Path                                              # la raíz del proyecto
    unidades: Path                                          # ~/.config/systemd/user
    preguntar: Callable[[str], str]
    preguntar_secreto: Callable[[str], str]
    abrir: Callable[[str], None]
    correr: Callable[[list[str]], int]                      # un proceso con la terminal heredada; su código de salida
    estado: Callable[[], dict | None]                       # GET /estado de la radio, o None si no responde
    nueva: Callable[[str, str], int]                        # (nombre, link): el código de `cassette nueva`
    registrar: Callable[[str | None, str | None], int]      # (sitio, link): el código de `cassette registrar`
    decir: Callable[[str], None] = print
    dormir: Callable[[float], None] = time.sleep


@dataclass
class Paso:
    titulo: str
    hecho: Callable[[Entorno], bool]
    hacer: Callable[[Entorno], bool]    # False: el usuario lo deja para después o no se pudo (corta el asistente)


def client_id_valido(texto: str) -> bool:
    return _CLIENT_ID.fullmatch(texto) is not None


def falta_client_id(archivo: Path) -> bool:
    """True si el archivo no existe, no se lee, no tiene `spotify.client_id` o es el de la app por defecto."""
    try:
        with archivo.open("rb") as f:
            cid = tomllib.load(f).get("spotify", {}).get("client_id")
    except (OSError, tomllib.TOMLDecodeError):
        return True
    return not isinstance(cid, str) or cid == ConfigSpotify().client_id


def _con_client_id(lineas: list[str], client_id: str) -> list[str]:
    """Las líneas del archivo con `client_id` puesto en `[spotify]`; todo lo demás queda igual."""
    nueva = f'client_id = "{client_id}"\n'
    inicio = next((i for i, l in enumerate(lineas) if l.rstrip("\r\n") == "[spotify]"), None)
    if inicio is None:
        base = "".join(lineas)
        return lineas + ([] if not base else ["\n"] if base.endswith("\n") else ["\n\n"]) + ["[spotify]\n", nueva]
    fin = next((i for i in range(inicio + 1, len(lineas)) if lineas[i].lstrip().startswith("[")), len(lineas))
    for i in range(inicio + 1, fin):
        if re.match(r"\s*client_id\s*=", lineas[i]):
            return lineas[:i] + [nueva] + lineas[i + 1:]
    return lineas[:inicio + 1] + [nueva] + lineas[inicio + 1:]


def escribir_client_id(archivo: Path, client_id: str) -> None:
    """Pone `client_id` en la sección `[spotify]` sin tocar nada más. Si el resultado no es un TOML válido, deja el
    archivo como estaba y lanza ErrorConfig."""
    existia = archivo.exists()
    original = archivo.read_text(encoding="utf-8") if existia else ""
    lineas = original.splitlines(keepends=True)
    if lineas and not lineas[-1].endswith("\n"):
        lineas[-1] += "\n"
    texto = "".join(_con_client_id(lineas, client_id))
    if not existia and texto.startswith("\n"):
        texto = texto.lstrip("\n")
    archivo.parent.mkdir(parents=True, exist_ok=True)
    tmp = archivo.with_name(archivo.name + ".tmp")
    tmp.write_text(texto, encoding="utf-8")
    os.replace(tmp, archivo)
    try:
        if tomllib.loads(archivo.read_text(encoding="utf-8")).get("spotify", {}).get("client_id") != client_id:
            raise ValueError("el client_id no quedó")
    except (ValueError, tomllib.TOMLDecodeError):
        if existia:
            archivo.write_text(original, encoding="utf-8")
        else:
            archivo.unlink(missing_ok=True)
        raise ErrorConfig(f"no pude escribir el Client ID en {archivo}: revisalo a mano "
                          f"(el archivo quedó como estaba)") from None


# --- los pasos -------------------------------------------------------------------------------------------------------

def _radio_hecho(e: Entorno) -> bool:
    return e.estado() is not None


def _radio_hacer(e: Entorno) -> bool:
    e.decir("Levanto la radio…")
    if e.correr(["systemctl", "--user", "start", config.unidad("cassette-fm")]) != 0:
        e.decir("No pude levantar la radio: ¿corriste `./instalar.sh`? Revisá `journalctl --user -u "
                f"{config.unidad('cassette-fm')}`.")
        return False
    for _ in range(_ESPERA_RADIO):
        e.dormir(1)
        if e.estado() is not None:
            return True
    e.decir(f"La radio no respondió en {_ESPERA_RADIO} segundos. Revisá `journalctl --user -u "
            f"{config.unidad('cassette-fm')}`.")
    return False


def _client_id_hecho(e: Entorno) -> bool:
    return not falta_client_id(e.rutas.config)


def _client_id_hacer(e: Entorno) -> bool:
    e.abrir(URL_DASHBOARD)
    e.decir("Spotify necesita una app tuya (gratis) para dejar a cassette-fm leer tus playlists:")
    e.decir("  1. En el dashboard, creá una app y marcá «Web API».")
    e.decir(f"  2. En Redirect URI poné exactamente: {redirect_uri()}")
    e.decir("  3. Guardala y copiá el Client ID (32 letras y números).")
    while True:
        cid = e.preguntar("Client ID: ").strip()
        if client_id_valido(cid):
            break
        e.decir("Eso no parece un Client ID: son 32 caracteres, solo 0-9 y a-f.")
    try:
        escribir_client_id(e.rutas.config, cid)
    except ErrorConfig as error:
        e.decir(str(error))
        return False
    e.decir(f"✓ Client ID guardado en {e.rutas.config}")
    return True


def _clave_soloist(e: Entorno) -> Path:
    return e.rutas.config.with_name("soloist.key")


def _soloist_hecho(e: Entorno) -> bool:
    try:
        return _clave_soloist(e).stat().st_size > 0
    except OSError:
        return False


def _soloist_hacer(e: Entorno) -> bool:
    e.abrir(URL_SOLOIST)
    e.decir("Soloist es lo que toca la música de Spotify. En esa página generá una API key y pegala acá "
            "(no se ve mientras escribís).")
    while True:
        clave = e.preguntar_secreto("API key de Soloist: ").strip()
        if clave:
            break
    destino = _clave_soloist(e)
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_name(destino.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(clave + "\n")
    os.replace(tmp, destino)
    e.decir(f"✓ Clave guardada en {destino} (solo la lee tu usuario)")
    return True


paso_radio = Paso("Levantar la radio", _radio_hecho, _radio_hacer)
paso_client_id = Paso("La app de Spotify (Client ID)", _client_id_hecho, _client_id_hacer)
paso_soloist = Paso("La clave de Soloist", _soloist_hecho, _soloist_hacer)
