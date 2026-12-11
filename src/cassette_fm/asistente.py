"""El asistente de `cassette setup`: guía, paso a paso, lo que falta para dejar la radio andando (Spotify, la primera
emisora y la cuenta en el sitio). Cada paso sabe si ya está hecho, así que volver a correrlo no repite nada.

Todo lo que toca la PC (preguntar, abrir el navegador, correr procesos, hablarle a la radio, crear la emisora, registrar
la cuenta) entra por el `Entorno`: los tests lo reemplazan con dobles. La clave de Soloist no pasa por `decir`."""
import os
import re
import time
import tomllib
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from cassette_fm import config
from cassette_fm.config import ConfigSpotify, ErrorConfig, Rutas

SITIO_POR_DEFECTO = "https://cassette-fm.onrender.com"
SITIO_DEV = "https://cassette-fm-dev.onrender.com"      # el de la instancia de desarrollo (CASSETTE_INSTANCIA=dev)
URL_DASHBOARD = "https://developer.spotify.com/dashboard"
URL_SOLOIST = "https://developer.spotify.com/dashboard/soloist"

_CLIENT_ID = re.compile(r"[0-9a-fA-F]{32}")
_SI = ("s", "si", "sí", "y", "yes")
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
    nueva: Callable[[str, str], int]                        # (nombre, origen): el código de `cassette nueva`
    registrar: Callable[[str | None, str | None], int]      # (sitio, link): el código de `cassette registrar`
    despertar: Callable[[str], bool]                        # un GET al sitio (hasta ~90 s): ¿respondió algo?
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
    """True si el archivo no existe, no se lee, no tiene un `spotify.client_id` válido (32 hexadecimales) o es el de la
    app por defecto."""
    try:
        with archivo.open("rb") as f:
            cid = tomllib.load(f).get("spotify", {}).get("client_id")
    except (OSError, tomllib.TOMLDecodeError):
        return True
    return not isinstance(cid, str) or not client_id_valido(cid) or cid == ConfigSpotify().client_id


_ENCABEZADO_SPOTIFY = re.compile(r"\s*\[\s*spotify\s*\]\s*(#.*)?")


def _literal_toml(valor: str | bool) -> str:
    return ("true" if valor else "false") if isinstance(valor, bool) else f'"{valor}"'


def _con_clave_spotify(lineas: list[str], clave: str, valor: str | bool, eol: str) -> list[str]:
    """Las líneas del archivo con `clave` puesta en `[spotify]`; todo lo demás queda igual."""
    nueva = f"{clave} = {_literal_toml(valor)}{eol}"
    inicio = next((i for i, l in enumerate(lineas) if _ENCABEZADO_SPOTIFY.fullmatch(l.rstrip("\r\n"))), None)
    if inicio is None:
        return lineas + ([eol] if lineas else []) + [f"[spotify]{eol}", nueva]
    fin = next((i for i in range(inicio + 1, len(lineas)) if lineas[i].lstrip().startswith("[")), len(lineas))
    for i in range(inicio + 1, fin):
        if re.match(rf"\s*{re.escape(clave)}\s*=", lineas[i]):
            return lineas[:i] + [nueva] + lineas[i + 1:]
    return lineas[:inicio + 1] + [nueva] + lineas[inicio + 1:]


def escribir_spotify(archivo: Path, clave: str, valor: str | bool) -> None:
    """Pone `clave` en la sección `[spotify]` sin tocar nada más (ni los fines de línea). Si el resultado no es un TOML
    válido o la clave no quedó con ese valor, deja el archivo como estaba y lanza ErrorConfig."""
    existia = archivo.exists()
    if existia:
        with archivo.open(encoding="utf-8", newline="") as f:     # newline="": CRLF se conserva
            original = f.read()
    else:
        original = ""
    eol = "\r\n" if "\r\n" in original else "\n"
    lineas = original.splitlines(keepends=True)
    if lineas and not lineas[-1].endswith(("\n", "\r")):
        lineas[-1] += eol
    texto = "".join(_con_clave_spotify(lineas, clave, valor, eol))
    archivo.parent.mkdir(parents=True, exist_ok=True)
    tmp = archivo.with_name(archivo.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        f.write(texto)
    os.replace(tmp, archivo)
    try:
        guardado = tomllib.loads(texto).get("spotify", {}).get(clave)
        if guardado != valor or type(guardado) is not type(valor):
            raise ValueError(f"{clave} no quedó")
    except (ValueError, tomllib.TOMLDecodeError):
        if existia:
            with archivo.open("w", encoding="utf-8", newline="") as f:
                f.write(original)
        else:
            archivo.unlink(missing_ok=True)
        nombre = "el Client ID" if clave == "client_id" else f"`{clave}` de [spotify]"
        raise ErrorConfig(f"no pude escribir {nombre} en {archivo}: revisalo a mano "
                          f"(el archivo quedó como estaba)") from None


def escribir_client_id(archivo: Path, client_id: str) -> None:
    """Pone `client_id` en la sección `[spotify]` (ver `escribir_spotify`)."""
    escribir_spotify(archivo, "client_id", client_id)


def spotify_inactivo(archivo: Path) -> bool:
    """True si `[spotify] activo = false` está escrito (el usuario no tiene Premium)."""
    try:
        with archivo.open("rb") as f:
            tabla = tomllib.load(f).get("spotify", {})
    except (OSError, tomllib.TOMLDecodeError):
        return False
    return isinstance(tabla, dict) and tabla.get("activo") is False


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


def _sin_spotify(e: Entorno) -> bool:
    return spotify_inactivo(e.rutas.config)


def _premium_hecho(e: Entorno) -> bool:
    return not falta_client_id(e.rutas.config) or _sin_spotify(e)


def _premium_hacer(e: Entorno) -> bool:
    if e.preguntar("¿Tenés Spotify Premium? (S/n) ").strip().casefold() not in ("n", "no"):
        return True
    try:
        escribir_spotify(e.rutas.config, "activo", False)
    except ErrorConfig as error:
        e.decir(str(error))
        return False
    e.decir("Sin Premium escuchás las emisoras de carpetas de todas las cadenas y armás las tuyas con tu música.")
    e.decir(f"✓ Spotify desactivado en {e.rutas.config}")
    return True


def _client_id_hecho(e: Entorno) -> bool:
    return not falta_client_id(e.rutas.config) or _sin_spotify(e)


def _client_id_hacer(e: Entorno) -> bool:
    e.abrir(URL_DASHBOARD)
    e.decir("Spotify necesita una app tuya (gratis) para dejar a cassette-fm leer tus playlists. En el dashboard:")
    e.decir("  1. Tocá «Create app»: el nombre y la descripción pueden ser cualquiera.")
    e.decir(f"  2. En Redirect URIs pegá {redirect_uri()} y tocá «Add»; después, abajo, «Save».")
    e.decir("  3. En «Which API/SDKs are you planning to use?» tildá «Web API».")
    e.decir("  4. Aceptá los términos y guardá la app.")
    e.decir("  5. El Client ID está en la página de la app (Settings / Basic Information): copialo.")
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
    if _sin_spotify(e):
        return True
    try:
        return bool(_clave_soloist(e).read_text().strip())
    except OSError:
        return False


def _soloist_hacer(e: Entorno) -> bool:
    e.abrir(URL_SOLOIST)
    e.decir("Soloist es lo que toca la música de Spotify. En esa página, con tu cuenta de Spotify, generá tu "
            "API key, copiala y pegala acá (no se ve mientras escribís).")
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
paso_premium = Paso("Spotify Premium", _premium_hecho, _premium_hacer)
paso_client_id = Paso("La app de Spotify (Client ID)", _client_id_hecho, _client_id_hacer)
paso_soloist = Paso("La clave de Soloist", _soloist_hecho, _soloist_hacer)


def _spotify_hecho(e: Entorno) -> bool:
    return _sin_spotify(e) or e.rutas.spotify_token.exists() and (e.unidades / "cassette-soloist.service").exists()


def _spotify_hacer(e: Entorno) -> bool:
    e.decir("Conecto Spotify. Si te pide emparejar, seguí lo que dice.")
    while True:
        if e.correr([str(e.repo / "scripts" / "instalar-spotify.sh")]) == 0:
            return True
        # lo más común: el Client ID o la clave de Soloist mal copiados (los pasos 2 y 3 los dan por hechos)
        if e.preguntar("¿Cargamos de nuevo el Client ID y la clave de Soloist? (s/N) ").strip().casefold() not in _SI:
            e.decir("Revisá el `client_id` de la sección [spotify] en "
                    f"{e.rutas.config} y la clave en {_clave_soloist(e)}; después volvé a correr `cassette setup`.")
            return False
        if not (_client_id_hacer(e) and _soloist_hacer(e)):
            return False


def _tiene_emisora(e: Entorno) -> bool:
    from cassette_fm import cli
    return cli._tiene_emisoras_de_spotify(e.rutas)


def _existe_emisora(e: Entorno, nombre: str) -> bool:
    """Si `estaciones.json` ya tiene una emisora con ese nombre (sea de Spotify o de carpeta)."""
    from cassette_fm import emisora_nueva
    try:
        emisora_nueva.buscar(emisora_nueva.leer_crudo(e.rutas.emisoras), nombre)
    except ErrorConfig:
        return False
    return True


def _hay_cuenta(e: Entorno) -> bool:
    """Si la cuenta local existe y se lee; si está rota, lo dice y la da por no hecha."""
    from cassette_fm import cuenta
    try:
        return cuenta.leer(e.rutas) is not None
    except cuenta.ErrorCuenta as error:
        e.decir(str(error))
        return False


def _emisora_hecho(e: Entorno) -> bool:
    # una PC con cuenta que no tiene emisoras propias es un receptor: la emisora se saltea y no se repregunta
    if _tiene_emisora(e):
        return True
    from cassette_fm import cuenta
    try:
        return cuenta.leer(e.rutas) is not None
    except cuenta.ErrorCuenta:
        return False


def _emisora_hacer(e: Entorno) -> bool:
    if _sin_spotify(e):
        pregunta = "Ruta de una carpeta con música (Enter para hacerlo después): "
    else:
        e.decir("La playlist tiene que estar creada por vos: Spotify no deja leer las que armó Spotify (las «Mix», "
                "«Descubrimiento semanal», etc.). Podés usar una tuya o armar una nueva con unos temas.")
        pregunta = "Link de una playlist de Spotify o ruta de una carpeta con música (Enter para hacerlo después): "
    while True:
        link = e.preguntar(pregunta).strip()
        if not link:
            e.decir("Listo: la creás después con `cassette nueva`.")
            return True
        nombre = ""
        while not nombre:
            nombre = e.preguntar("Nombre de la emisora: ").strip()
        # a veces la emisora queda guardada aunque algo falle (y una de carpeta no cuenta como `_tiene_emisora`); una que
        # ya existía con ese nombre no cuenta: `cassette nueva` falló justamente por eso
        habia_spotify, existia = _tiene_emisora(e), _existe_emisora(e, nombre)
        if (e.nueva(nombre, link) == 0 or (not habia_spotify and _tiene_emisora(e))
                or (not existia and _existe_emisora(e, nombre))):
            return True
        e.decir("No se pudo crear: probá de nuevo (otro link u otro nombre).")


def _cuenta_hecho(e: Entorno) -> bool:
    return _hay_cuenta(e)


_ESPERA_PUENTE = 30         # intentos, de a 3 s (90 s)


def _puente_conectado(e: Entorno) -> bool:
    return bool(((e.estado() or {}).get("sitio") or {}).get("conectado"))


def _origen(link: str) -> str | None:
    """`https://host[:puerto]` de un link, o None si no parece uno."""
    partes = urllib.parse.urlsplit(link)
    return f"{partes.scheme}://{partes.netloc}" if partes.scheme in ("http", "https") and partes.netloc else None


def _reintentar(e: Entorno) -> bool:
    if e.preguntar("¿Probás de nuevo? (S/n) ").strip().casefold() in ("n", "no"):
        e.decir("Cuando quieras, volvé a correr `cassette setup`")
        return False
    return True


def _cuenta_hacer(e: Entorno) -> bool:
    while True:
        if e.preguntar("¿Ya tenés cuenta y te pasaron un link para sumar esta PC? (s/N) ").strip().casefold() in _SI:
            link = ""
            while not link:
                link = e.preguntar("Link para sumar esta PC (https://…/asociar/…): ").strip()
            sitio, destino = None, _origen(link)
        else:
            e.decir("Se crea tu cuenta en el sitio. El código del grupo te lo pasa quien te invitó.")
            link, sitio = None, SITIO_DEV if config.instancia() == "dev" else SITIO_POR_DEFECTO
            destino = sitio
        # un sitio dormido haría vencer el pedido de registro (y la cuenta podría quedar creada sin cuenta.json)
        if destino:
            e.decir("Despertando el sitio (puede tardar hasta un minuto)…")
            if not e.despertar(destino):
                e.decir("El sitio no respondió.")
                if _reintentar(e):
                    continue
                return False
        if e.registrar(sitio, link) == 0:
            break
        if not _reintentar(e):
            return False
    e.decir("Reinicio la radio para que se conecte al sitio…")
    e.correr(["systemctl", "--user", "restart", config.unidad("cassette-fm")])
    for _ in range(_ESPERA_PUENTE):
        if _puente_conectado(e):
            e.decir("✓ La radio está conectada al sitio.")
            return True
        e.dormir(3)
    e.decir("La radio todavía no se conectó al sitio. Mirá `cassette cuenta` en un rato.")
    return True


paso_spotify = Paso("Conectar Spotify (Soloist)", _spotify_hecho, _spotify_hacer)
paso_emisora = Paso("Tu primera emisora", _emisora_hecho, _emisora_hacer)
paso_cuenta = Paso("Tu cadena en el sitio", _cuenta_hecho, _cuenta_hacer)

PASOS = [paso_radio, paso_premium, paso_client_id, paso_soloist, paso_spotify, paso_emisora, paso_cuenta]


def _cierre(e: Entorno) -> None:
    e.decir("")
    e.decir("Para seguir:")
    e.decir("  · Empezá por `cassette dial` (o `cassette sintonizar`): todas las cadenas con sus emisoras; elegís con las")
    e.decir("    flechas y Enter, y la radio se prende para que la oigas acá.")
    e.decir("  · `cassette web` te da el link para entrar a la web.")
    if "cinnamon" in os.environ.get("XDG_CURRENT_DESKTOP", "").casefold():
        e.decir("  · El dial se abre con Super+Alt+Espacio. Para ver el applet en el panel, recargá Cinnamon "
                "con Ctrl+Alt+Esc.")
    elif os.environ.get("XDG_SESSION_TYPE") == "wayland":
        hypr = e.rutas.config.parent.parent / "hypr"       # ~/.config/hypr: lo que dejó `cassette wayland`
        if (hypr / "cassette-fm.conf").is_file() or (hypr / "cassette_fm.lua").is_file():
            e.decir("  · El dial se abre y se cierra con Super+Alt+R (o con un clic en el módulo de la barra, si usás Waybar).")
        else:
            e.decir("  · `cassette dial --ventana` abre el dial en su propia ventana: atalo a un atajo de tu escritorio.")
            e.decir("    Para el módulo de Waybar y, en Hyprland, el atajo Super+Alt+R: scripts/instalar-wayland.sh.")
    e.decir("  · Las voces del DJ se instalan aparte: están en docs/setup.md.")


def correr_asistente(e: Entorno) -> int:
    if all(p.hecho(e) for p in PASOS):
        e.decir("Ya está todo instalado.")
        _cierre(e)
        return 0
    e.decir("Antes de empezar, vas a necesitar:")
    e.decir("  · Spotify Premium (opcional: sin Premium escuchás las emisoras de carpetas de todas las cadenas y armás "
            "las tuyas con tu música).")
    e.decir("  · Una playlist creada por vos (o una carpeta con música).")
    e.decir("  · El código del grupo, que te pasa quien te invitó.")
    if e.preguntar("¿Seguimos? (S/n) ").strip().casefold() in ("n", "no"):
        e.decir("Listo, cuando quieras: `cassette setup`")
        return 1
    for i, paso in enumerate(PASOS, 1):
        if paso.hecho(e):
            continue
        e.decir("")
        e.decir(f"Paso {i} de {len(PASOS)} · {paso.titulo}")
        if not paso.hacer(e):
            return 1
    e.decir("")
    e.decir("✓ Listo.")
    _cierre(e)
    return 0
