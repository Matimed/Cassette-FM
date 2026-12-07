"""Una emisora nueva en `estaciones.json` (`cassette nueva`): el nombre, la voz del DJ y su idioma.

La emisora sale de una playlist de Spotify o de una carpeta de música (`origen_de` decide cuál).
La voz sale de los alias de `[voces]` del config de cassette-dj: al azar entre los que no usa ninguna emisora, para
que cada una suene distinta. El idioma del DJ se deduce de la voz (una voz de Kokoro o Piper habla un solo idioma)."""
import fcntl
import json
import os
import random
import re
import shutil
import stat
import tempfile
import unicodedata
from collections import Counter
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from cassette_fm import config
from cassette_fm.biblioteca import _archivos_de_audio
from cassette_fm.config import ErrorConfig
from cassette_fm.emisoras import playlist_de

_KOKORO = re.compile(r"^([a-z])[fm]_")
_IDIOMA_KOKORO = {"a": "en", "b": "en-gb", "e": "es"}     # el resto (francés, japonés…) la radio no lo habla


class ErrorPlaylistVacia(ErrorConfig):
    """La playlist no tiene temas que se puedan reproducir (un `ErrorConfig` más: la CLI la trata igual)."""


@dataclass(frozen=True)
class Eleccion:
    voz: str            # el alias (o la voz cruda si se pidió así)
    idioma: str
    repetida: bool      # ya la usa otra emisora: no quedaban alias libres en ese idioma


@dataclass(frozen=True)
class Creada:
    """Lo que `crear` dejó hecho en `estaciones.json`, para que quien la llamó lo cuente a su manera."""
    nombre: str
    tipo: str                   # "spotify" o "carpeta"
    temas: int
    eleccion: Eleccion | None   # None: sin DJ (no hay voces instaladas)
    compartida: str | None      # otra emisora que ya usa la misma carpeta (la creó igual)


def leer_crudo(archivo: Path) -> list[dict]:
    """`estaciones.json` tal como está (para agregarle una emisora sin perder nada)."""
    try:
        datos = json.loads(Path(archivo).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ErrorConfig(f"{archivo}: no existe (arrancá la radio una vez para crearlo)") from None
    except json.JSONDecodeError as e:
        raise ErrorConfig(f"{archivo}: línea {e.lineno}, columna {e.colno}: {e.msg}") from None
    except (OSError, UnicodeDecodeError) as e:
        raise ErrorConfig(f"{archivo}: {e}") from None
    if not isinstance(datos, list):
        raise ErrorConfig(f"{archivo}: tiene que ser una lista de emisoras ([{{…}}, {{…}}])")
    return datos


def origen_de(texto: str) -> tuple[str, str]:
    """De dónde sale la música de la emisora nueva: `("spotify", texto)` si es el link o la URI de una playlist, y si no
    `("carpeta", ruta_absoluta)` (con `~` expandido). Error si no es ninguna de las dos o si la carpeta no tiene
    archivos de audio (en ella o en sus subcarpetas). Vacío es un error: no es la carpeta desde donde se corre."""
    if not texto.strip():
        raise ErrorConfig("falta la playlist o la carpeta")
    if playlist_de(texto) is not None:
        return "spotify", texto
    try:
        ruta = Path(texto.strip()).expanduser().resolve()
    except (RuntimeError, OSError):         # "~Música/x": Python lo toma como el home de un usuario "Música"
        ruta = None
    if ruta is None or not ruta.is_dir():
        raise ErrorConfig(f"«{texto.strip()}» no es el link de una playlist de Spotify ni una carpeta")
    if next(_archivos_de_audio(ruta), None) is None:        # corta en el primer tema: no escanea toda la biblioteca
        raise ErrorConfig(f"«{texto.strip()}» no tiene música (mp3, flac, ogg o m4a)")
    return "carpeta", str(ruta)


def contar_temas(carpeta: Path) -> int:
    """Cuántos archivos de audio tiene la carpeta (con subcarpetas), los mismos que ve la radio."""
    return sum(1 for _ in _archivos_de_audio(Path(carpeta)))


def emisora_con_carpeta(emisoras: list[dict], carpeta: str) -> str | None:
    """El nombre de la primera emisora que ya usa esa carpeta (ruta absoluta), o None."""
    for e in emisoras:
        fuente = e.get("fuente") if isinstance(e, dict) else None
        usada = fuente.get("carpeta") if isinstance(fuente, dict) else None
        if isinstance(usada, str) and usada.strip():
            try:
                igual = Path(usada.strip()).expanduser().resolve() == Path(carpeta).resolve()
            except (RuntimeError, OSError):
                continue
            if igual and isinstance(e.get("nombre"), str):
                return e["nombre"].strip()
    return None


def _normalizar(nombre: str) -> str:
    return unicodedata.normalize("NFKC", nombre).casefold()


def chequear_nombre(emisoras: list[dict], nombre: str) -> str:
    """El nombre sin espacios alrededor; error si está vacío o ya lo tiene otra emisora."""
    nombre = nombre.strip()
    if not nombre:
        raise ErrorConfig("la emisora necesita un nombre")
    for e in emisoras:
        otro = e.get("nombre") if isinstance(e, dict) else None
        if isinstance(otro, str) and _normalizar(otro.strip()) == _normalizar(nombre):
            raise ErrorConfig(f"ya hay una emisora que se llama «{otro.strip()}»")
    return nombre


def voces_en_uso(emisoras: list[dict]) -> list[str]:
    voces = []
    for e in emisoras:
        dj = e.get("dj") if isinstance(e, dict) else None
        if isinstance(dj, dict) and isinstance(dj.get("voz"), str):
            voces.append(dj["voz"])
    return voces


def idioma_de_voz(voz: str) -> str | None:
    """El idioma que habla una voz de Kokoro (`ef_dora`) o Piper (`piper:es_AR-…`); en una mezcla, la primera."""
    primera = voz.split("+")[0]
    if primera.startswith("piper:"):
        modelo = primera.removeprefix("piper:")
        if modelo.startswith("es_"):
            return "es"
        if modelo.startswith("en_GB"):
            return "en-gb"
        return "en" if modelo.startswith("en_") else None
    m = _KOKORO.match(primera)
    return _IDIOMA_KOKORO.get(m.group(1)) if m else None


def _base(idioma: str) -> str:
    return idioma.split("-")[0]


def elegir_voz(alias: Mapping[str, str], en_uso: list[str], idioma: str | None = None, voz: str | None = None,
               azar: random.Random | None = None) -> Eleccion:
    """La voz del DJ de la emisora nueva: `voz` si se pidió (alias o voz cruda), si no un alias libre al azar (del
    `idioma` pedido, si hay); sin libres, uno de los menos usados."""
    utiles = {a: i for a, v in alias.items() if (i := idioma_de_voz(v)) is not None}
    if voz is not None:
        propio = utiles.get(voz) if voz in alias else idioma_de_voz(voz)
        if propio is None:
            disponibles = ", ".join(utiles) or "ninguno"
            raise ErrorConfig(f"la voz «{voz}» no existe o no habla inglés ni español (alias: {disponibles})")
        if idioma is not None and _base(propio) != _base(idioma):
            raise ErrorConfig(f"la voz «{voz}» habla {propio}, no {idioma}")
        return Eleccion(voz, propio, False)
    candidatos = [a for a, i in utiles.items() if idioma is None or _base(i) == _base(idioma)]
    if not candidatos:
        donde = "en inglés ni en español" if idioma is None else f"en {idioma}"
        raise ErrorConfig(f"no hay voces con alias {donde}: se definen en [voces] del config de cassette-dj "
                          f"(cassette-dj voces las lista)")
    usos = Counter(en_uso)
    menos = min(usos[a] for a in candidatos)
    elegido = (azar or random).choice([a for a in candidatos if usos[a] == menos])
    return Eleccion(elegido, utiles[elegido], menos > 0)


def voces_disponibles(alias: Mapping[str, str], emisoras: list[dict]) -> list[dict]:
    """Los alias que sirven para una emisora (hablan inglés o español), con su voz, su idioma y las emisoras que ya
    los usan; en el orden del config (para `cassette voces` y el modal del applet)."""
    usos: dict[str, list[str]] = {}
    for e in emisoras:
        dj = e.get("dj") if isinstance(e, dict) else None
        if isinstance(dj, dict) and isinstance(dj.get("voz"), str) and isinstance(e.get("nombre"), str):
            usos.setdefault(dj["voz"], []).append(e["nombre"].strip())
    return [{"alias": a, "voz": v, "idioma": i, "emisoras": usos.get(a, [])}
            for a, v in alias.items() if (i := idioma_de_voz(v)) is not None]


def buscar(emisoras: list[dict], nombre: str) -> int:
    """El índice de la emisora que se llama `nombre` (sin distinguir mayúsculas ni espacios alrededor)."""
    buscado = _normalizar(nombre.strip())
    nombres = []
    for i, e in enumerate(emisoras):
        otro = e.get("nombre") if isinstance(e, dict) else None
        if isinstance(otro, str):
            if _normalizar(otro.strip()) == buscado:
                return i
            nombres.append(otro.strip())
    raise ErrorConfig(f"no hay ninguna emisora que se llame «{nombre.strip()}» (hay: {', '.join(nombres) or 'ninguna'})")


def destino_de_mover(donde: str, i: int, n: int) -> int:
    """El índice (0-based) al que va la emisora que hoy está en `i` de `n`: `arriba` (una menos), `abajo` (una más) o una
    posición 1-based de 1 a `n`. `arriba` en la primera y `abajo` en la última se quedan donde están; una posición fuera
    de rango es un error (no se acota: pedir la 7 de 3 casi seguro es un error de tipeo)."""
    donde = donde.strip().casefold()
    if donde == "arriba":
        return max(i - 1, 0)
    if donde == "abajo":
        return min(i + 1, n - 1)
    if donde.isascii() and donde.isdigit() and 1 <= int(donde) <= n:
        return int(donde) - 1
    raise ErrorConfig(f"«{donde}» no sirve para mover: se puede arriba, abajo o una posición de 1 a {n}")


def destino_de_mover_visible(donde: str, i: int, emisoras: list[dict], visibles: list[str] | None) -> tuple[int, int, int]:
    """Como `destino_de_mover`, pero `arriba`, `abajo` y la posición N cuentan sobre las emisoras que la radio muestra
    (`visibles`, por nombre): las que no cargó (Spotify sin red, playlist vacía, carpeta sin audio) no ocupan lugar.
    Devuelve `(destino, posición, cantidad)`: `destino` es el índice (0-based) de `mover_a` (el mismo `i` si no hay nada
    que mover), `posición` la que queda entre las visibles (0-based) y `cantidad` cuántas hay. La emisora va justo antes de
    la visible a la que le gana el lugar (o justo después, si baja); las ocultas se quedan donde estaban lo mejor posible.
    Sin `visibles`, o si la que se mueve no está entre ellas, cuenta sobre todo el archivo."""
    nombres = {_normalizar(v.strip()) for v in visibles} if visibles is not None else None
    indices = [k for k, e in enumerate(emisoras)
               if nombres is None or _normalizar(str(e.get("nombre", "")).strip()) in nombres]
    if i not in indices:
        indices = list(range(len(emisoras)))
    j = indices.index(i)
    destino_j = destino_de_mover(donde, j, len(indices))
    if destino_j == j:
        return i, j, len(indices)
    resto = [k - (k > i) for k in indices if k != i]       # donde quedan las visibles al sacar la emisora
    destino = resto[destino_j] if destino_j < j else resto[destino_j - 1] + 1
    return destino, destino_j, len(indices)


def mover_a(emisoras: list[dict], i: int, destino: int) -> list[dict]:
    """Una lista nueva con la emisora `i` en el índice `destino` y las demás en el mismo orden relativo."""
    resto = emisoras[:i] + emisoras[i + 1:]
    return resto[:destino] + [emisoras[i]] + resto[destino:]


def describir(emisora: dict) -> str:
    """De dónde sale la música de la emisora, para preguntar antes de borrarla."""
    fuente = emisora.get("fuente") if isinstance(emisora, dict) else None
    if isinstance(fuente, dict) and "spotify" in fuente:
        return "Spotify"
    if isinstance(fuente, dict) and isinstance(fuente.get("carpeta"), str):
        return f"carpeta {fuente['carpeta']}"
    return "fuente desconocida"


@contextmanager
def bloqueado(archivo: Path) -> Iterator[None]:
    """Lock exclusivo (`flock` sobre `<archivo>.lock`, en la misma carpeta) para leer, chequear y reescribir
    `estaciones.json` sin que otro proceso (la radio por una orden del sitio, otro `cassette`) se cuele en el medio y
    pierda un cambio. Se suelta al salir, falle lo que falle (también si muere el proceso: lo suelta el sistema). El
    archivo `.lock` se deja (vacío): borrarlo mientras otro espera dejaría dos locks sobre archivos distintos."""
    archivo = Path(archivo)
    archivo.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(archivo.with_name(archivo.name + ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)                 # cerrar el descriptor suelta el lock


def escribir(archivo: Path, emisoras: list[dict]) -> None:
    """Reescribe `estaciones.json` con `emisoras` (escritura atómica: nunca queda a medias, y si falla no queda un temporal
    tirado). Quien lee y después escribe lo hace dentro de `bloqueado(archivo)`."""
    archivo = Path(archivo)
    archivo.parent.mkdir(parents=True, exist_ok=True)
    texto = json.dumps(emisoras, ensure_ascii=False, indent=2) + "\n"
    try:
        modo = stat.S_IMODE(archivo.stat().st_mode)
    except OSError:
        modo = 0o644
    fd, tmp = tempfile.mkstemp(dir=archivo.parent, prefix=archivo.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(texto)
        os.chmod(tmp, modo)
        os.replace(tmp, archivo)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


_IMAGENES = (".png", ".jpg", ".jpeg", ".svg")


def copiar_icono(origen: Path, base: Path) -> str:
    """Deja el logo en `base/iconos/` y devuelve su ruta relativa a `base` (la que va en `"icono"`): si ya está ahí
    adentro no se copia; si hay otro con el mismo nombre, se reusa si es igual y si no se numera (`power-2.png`). Así
    borrar la imagen original no deja a la emisora sin logo, y la misma imagen para dos emisoras no se duplica."""
    origen = Path(origen).expanduser()
    if origen.suffix.lower() not in _IMAGENES:
        raise ErrorConfig(f"«{origen}»: el logo tiene que ser una imagen PNG, JPG o SVG")
    if not origen.is_file():
        raise ErrorConfig(f"«{origen}»: no existe")
    carpeta = Path(base) / "iconos"
    if origen.resolve().is_relative_to(carpeta.resolve()):
        return origen.resolve().relative_to(Path(base).resolve()).as_posix()
    contenido = origen.read_bytes()
    carpeta.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        nombre = origen.name if n == 1 else f"{origen.stem}-{n}{origen.suffix}"
        destino = carpeta / nombre
        if not destino.exists():
            shutil.copyfile(origen, destino)
            break
        if destino.read_bytes() == contenido:
            break
        n += 1
    return f"iconos/{nombre}"


def guardar(archivo: Path, emisoras: list[dict], nueva: dict) -> None:
    """Reescribe `estaciones.json` con la emisora nueva al final."""
    escribir(archivo, [*emisoras, nueva])


def crear(rutas, cfg, nombre: str, origen: str, voz: str | None = None, idioma: str | None = None,
          icono: str | None = None, peticiones: bool = True) -> Creada:
    """Valida todo antes de escribir: nombre libre, origen (link de playlist o carpeta con música), voz y, si es una
    playlist, que Spotify deje leerla (queda en la caché: el rescan de la radio no la vuelve a bajar). Si todo está bien
    agrega la emisora a `estaciones.json`; si no, `ErrorConfig` o `ErrorSpotify` y no escribe nada. No toca la radio:
    quien llama pide el rescan. La usan `cassette nueva` y las órdenes del sitio (`crear_emisora`). `peticiones` es la
    opción «Acepta peticiones del público»: con `True` (lo normal) no se escribe, es lo que vale si falta."""
    from cassette_fm import emisoras, servicio
    from cassette_fm.dj.config import cargar_config_dj, rutas_dj
    with bloqueado(rutas.emisoras):       # leer, chequear y escribir sin que otro `cassette` se cuele en el medio
        # sin carpetas en ~/Música la radio no crea `estaciones.json`: la primera emisora de Spotify lo crea
        definidas = leer_crudo(rutas.emisoras) if rutas.emisoras.exists() else []
        if definidas:
            emisoras.leer_emisoras(rutas.emisoras, cfg.dj)     # si ya está roto, la radio no la vería: no se toca
        nombre = chequear_nombre(definidas, nombre)
        tipo, origen = origen_de(origen)
        archivo_dj = rutas_dj().config
        alias = cargar_config_dj(archivo_dj).voces if archivo_dj.exists() else {}
        sin_voces = voz is None and not voces_disponibles(alias, definidas)
        if sin_voces:           # sin cassette-dj instalado: la emisora va sin DJ
            eleccion, dj = None, {}
        else:
            eleccion = elegir_voz(alias, voces_en_uso(definidas), idioma, voz)
            dj = {"idioma": eleccion.idioma, "voz": eleccion.voz}
            config.campos_dj(rutas.emisoras, dj, f'"{nombre}".dj.', cfg.dj)   # lo que la radio aceptará al leerla
        if tipo == "spotify":
            temas = len(servicio.catalogo_spotify(cfg, rutas).pistas(emisoras.playlist_de(origen)))
            if not temas:
                raise ErrorPlaylistVacia("la playlist está vacía (o no tiene temas que se puedan reproducir)")
            fuente, compartida = {"spotify": origen.strip()}, None
        else:
            temas = contar_temas(Path(origen))
            fuente, compartida = {"carpeta": origen}, emisora_con_carpeta(definidas, origen)
        ruta_icono = copiar_icono(Path(icono), rutas.emisoras.parent) if icono else None
        guardar(rutas.emisoras, definidas, {
            "nombre": nombre, "fuente": fuente,
            **({"dj": dj} if dj else {}), **({"icono": ruta_icono} if ruta_icono else {}),
            **({} if peticiones else {"peticiones": False})})
        return Creada(nombre, tipo, temas, eleccion, compartida)
