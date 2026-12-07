import json
import logging
import os
import threading
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import mutagen

_log = logging.getLogger("cassette_fm")

# Quien lee-modifica-escribe la caché (el escaneo, que la reescribe entera, y el normalizador, que le va sumando la
# ganancia de cada tema) lo hace con este lock tomado: así ninguno pisa lo del otro.
_LOCK_CACHE = threading.RLock()

EXTENSIONES = frozenset({".mp3", ".flac", ".ogg", ".m4a"})


@dataclass(frozen=True)
class Pista:
    ruta: Path | None          # None en las de Spotify
    duracion: float
    titulo: str
    fuente: str = "local"
    artista: str | None = None
    cancion: str | None = None  # solo el título del tag; `titulo` es "Artista - Título"
    album: str | None = None
    isrc: str | None = None
    uri: str | None = None     # spotify:track:… (solo las de Spotify)
    id_pieza: str | None = None   # el id del tema en el catálogo de otra PC (solo las piezas de emisoras MP3 ajenas)

    @property
    def clave(self) -> str:
        """Identidad de la pista en la agenda, el planificador y el locutor: la URI en las de Spotify, el id en las
        piezas ajenas, la ruta en las locales."""
        if self.fuente == "spotify" and self.uri:
            return self.uri
        if self.fuente == "pieza" and self.id_pieza:
            return self.id_pieza
        return str(self.ruta)


@dataclass(frozen=True)
class Pedido:
    """Un tema pedido (una petición) que empezó a sonar en `inicio` (epoch) y todavía no se plegó a la agenda."""
    pista: Pista
    inicio: float
    id: str | None = None      # el que le dio el sitio (emisoras compartidas); sin él, el pedido es solo de esta PC
    de: str | None = None      # quién lo pidió (el usuario de su cuenta, lo pone el sitio)


@dataclass(frozen=True)
class Estacion:
    nombre: str
    pistas: tuple[Pista, ...]
    fuente: str = "carpeta"   # "carpeta" o "spotify": define qué reproductor la hace sonar
    corrimiento: float = 0.0  # segundos que se corrió la agenda: + por los pedidos que sonaron, − por los salteos
    pedidos: tuple[Pedido, ...] = ()   # pedidos en curso, en orden (ver agenda.secuencia)
    publicar: bool = True     # False: una emisora de carpeta que no entra en la cadena (`"publicar": false`)
    orden_fijo: bool = False  # `pistas` ya está en el orden base (el del dueño): la agenda no lo reordena por `clave`
    peticiones: bool = True   # False: lo que encola un oyente en esta emisora suena solo para él (`"peticiones": false`)


def _tag(tags, clave: str) -> str | None:
    valor = (tags.get(clave) or [None])[0]
    if not isinstance(valor, str):
        return None
    return valor.strip() or None


def leer_pista(ruta: Path) -> Pista | None:
    try:
        f = mutagen.File(ruta, easy=True)
    except Exception:
        return None
    if f is None or f.info is None or not f.info.length or f.info.length <= 0:
        return None
    tags = f.tags or {}
    titulo = _tag(tags, "title")
    artista = _tag(tags, "artist")
    if titulo and artista:
        texto = f"{artista} - {titulo}"
    else:
        texto = titulo or Path(ruta).stem
    return Pista(ruta=Path(ruta), duracion=float(f.info.length), titulo=texto, artista=artista,
                 cancion=titulo, album=_tag(tags, "album"), isrc=_tag(tags, "isrc"))


def clave_orden(nombre: str) -> str:
    """Orden alfabético sin mayúsculas ni acentos (\"Árbol\" va con la A)."""
    sin_acentos = "".join(c for c in unicodedata.normalize("NFD", nombre)
                          if unicodedata.category(c) != "Mn")
    return sin_acentos.casefold()


def _cargar_cache(cache: Path | None) -> dict:
    if cache is None:
        return {}
    try:
        datos = json.loads(Path(cache).read_text(encoding="utf-8"))
        return datos if isinstance(datos, dict) else {}
    except (OSError, ValueError):
        return {}


def _guardar_cache(cache: Path | None, datos: dict) -> None:
    if cache is None:
        return
    cache = Path(cache)
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_suffix(cache.suffix + ".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, cache)


def leer_cache(cache: Path | None) -> dict:
    """La caché como está en disco (`{}` si no existe o no se entiende): `{ruta: {mtime_ns, tamano, duracion, ...}}`."""
    with _LOCK_CACHE:
        return _cargar_cache(cache)


def anotar_ganancia(cache: Path | None, ruta: Path, mtime_ns: int, tamano: int, campos: dict) -> bool:
    """Suma `campos` (la sonoridad medida de un tema, o la marca de que no se pudo medir) a su entrada de la caché y la
    guarda. Solo si la entrada sigue siendo la del archivo que se midió (`mtime_ns` y `tamano`): si cambió, o ya no está,
    el resultado no vale y devuelve False."""
    if cache is None:
        return False
    with _LOCK_CACHE:
        datos = _cargar_cache(cache)
        entrada = datos.get(str(ruta))
        if (not isinstance(entrada, dict) or entrada.get("mtime_ns") != mtime_ns
                or entrada.get("tamano") != tamano):
            return False
        entrada.update(campos)
        _guardar_cache(cache, datos)
        return True


def _es_utf8(ruta: Path) -> bool:
    """mpv por IPC JSON y el caché solo manejan UTF-8; los demás nombres se saltean."""
    try:
        str(ruta).encode("utf-8")
        return True
    except UnicodeEncodeError:
        _log.warning("se ignora %r: el nombre no es UTF-8 válido", os.fsencode(ruta))
        return False


def _archivos_de_audio(carpeta: Path):
    for dirpath, dirnames, filenames in os.walk(carpeta):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for nombre in filenames:
            if not nombre.startswith(".") and Path(nombre).suffix.lower() in EXTENSIONES:
                ruta = Path(dirpath) / nombre
                if _es_utf8(ruta):
                    yield ruta


def _pista_con_cache(ruta: Path, previa: dict, nueva: dict) -> Pista | None:
    try:
        st = ruta.stat()
    except OSError:
        return None
    clave = str(ruta)
    entrada = previa.get(clave)
    if (isinstance(entrada, dict) and entrada.get("mtime_ns") == st.st_mtime_ns
            and entrada.get("tamano") == st.st_size
            and isinstance(entrada.get("duracion"), (int, float))
            and isinstance(entrada.get("titulo"), str) and "artista" in entrada):
        nueva[clave] = entrada      # con lo que el normalizador le haya sumado (ganancia): vale mientras el archivo no cambie
        return Pista(ruta=ruta, duracion=entrada["duracion"], titulo=entrada["titulo"],
                     artista=entrada["artista"], cancion=entrada.get("cancion"),
                     album=entrada.get("album"), isrc=entrada.get("isrc"))
    pista = leer_pista(ruta)
    if pista is not None:
        nueva[clave] = {"mtime_ns": st.st_mtime_ns, "tamano": st.st_size,
                        "duracion": pista.duracion, "titulo": pista.titulo, "artista": pista.artista,
                        "cancion": pista.cancion, "album": pista.album, "isrc": pista.isrc}
    return pista


def carpetas_de_estaciones(raiz: Path) -> list[Path]:
    """Las subcarpetas de `raiz` que forman una estación: no ocultas, con nombre UTF-8 y con algún audio."""
    raiz = Path(raiz)
    if not raiz.is_dir():
        return []
    try:
        carpetas = list(raiz.iterdir())
    except OSError as e:
        _log.warning("no se puede leer %s: %s", raiz, e)
        return []
    elegidas = [c for c in carpetas if c.is_dir() and not c.name.startswith(".") and _es_utf8(c)
                and next(_archivos_de_audio(c), None) is not None]
    return sorted(elegidas, key=lambda c: clave_orden(c.name))


def escanear_carpetas(pares: Sequence[tuple[str, Path]], cache: Path | None = None) -> list[Estacion]:
    """Una estación por (nombre, carpeta), en el orden recibido; una carpeta ilegible o sin música se omite."""
    with _LOCK_CACHE:       # el normalizador no puede escribir entre que se lee la caché y se vuelve a guardar
        return _escanear_carpetas(pares, cache)


def _escanear_carpetas(pares: Sequence[tuple[str, Path]], cache: Path | None) -> list[Estacion]:
    previa = _cargar_cache(cache)
    nueva: dict = {}
    estaciones = []
    for nombre, carpeta in pares:
        carpeta = Path(carpeta)
        if not carpeta.is_dir():
            _log.warning("la emisora %r: no se puede leer %s", nombre, carpeta)
            continue
        pistas = [p for r in _archivos_de_audio(carpeta)
                  if (p := _pista_con_cache(r, previa, nueva)) is not None]
        if not pistas:
            _log.warning("la emisora %r no tiene música en %s", nombre, carpeta)
            continue
        pistas.sort(key=lambda p: p.clave)
        estaciones.append(Estacion(nombre, tuple(pistas)))
    _guardar_cache(cache, nueva)
    return estaciones


def escanear(raiz: Path, cache: Path | None = None) -> list[Estacion]:
    return escanear_carpetas([(c.name, c) for c in carpetas_de_estaciones(raiz)], cache)
