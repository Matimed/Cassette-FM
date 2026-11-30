"""El logo automático de las emisoras de Spotify: la imagen de la playlist recortada en círculo, con fondo
transparente y de 512 px (el formato de los logos propios de `iconos/`).

Vive en la caché (`~/.cache/cassette-fm/logos-playlists/<id de la playlist>.png`), nunca en `estaciones.json`: así un
`"icono"` puesto a mano siempre manda y nada lo pisa. Al lado de cada logo, `<id>.url` guarda la URL de la imagen de la
que salió: se vuelve a bajar solo si la playlist cambió de tapa. Necesita Pillow; sin él, las emisoras siguen con el
genérico."""
import contextlib
import io
import logging
import os
import re
import tempfile
import threading
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path

from cassette_fm.spotify.archivos import escribir_atomico

_log = logging.getLogger("cassette_fm")

LADO = 512
_MAX_BYTES = 5 * 1024 * 1024        # las tapas de Spotify pesan ~100 KB
_TIMEOUT = 10.0
_SUPERMUESTREO = 4                  # el círculo se dibuja más grande y se achica: borde suave
_ID = re.compile(r"^[A-Za-z0-9]{22}$")


def bajar_imagen(url: str) -> bytes:
    """Los bytes de la imagen (sin credenciales: las tapas de Spotify son públicas). ValueError si la URL no es http(s)
    o la imagen es demasiado grande; OSError si no se pudo bajar."""
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise ValueError(f"la imagen no es una URL web: {url}")
    with urllib.request.urlopen(urllib.request.Request(url), timeout=_TIMEOUT) as r:
        datos = r.read(_MAX_BYTES + 1)
    if len(datos) > _MAX_BYTES:
        raise ValueError("la imagen es demasiado grande")
    return datos


def recortar_en_circulo(datos: bytes, lado: int = LADO) -> bytes:
    """PNG de `lado`×`lado`: el cuadrado del centro de la imagen, dentro de un círculo, con el resto transparente.
    ValueError si no es una imagen JPEG, PNG o WebP; ImportError si falta Pillow."""
    from PIL import Image, ImageChops, ImageDraw, UnidentifiedImageError
    try:
        with Image.open(io.BytesIO(datos), formats=["JPEG", "PNG", "WEBP"]) as original:
            img = original.convert("RGBA")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        raise ValueError(f"no es una imagen que se pueda usar ({e})") from None
    ancho, alto = img.size
    m = min(ancho, alto)
    izq, arriba = (ancho - m) // 2, (alto - m) // 2
    img = img.crop((izq, arriba, izq + m, arriba + m)).resize((lado, lado), Image.Resampling.LANCZOS)
    grande = lado * _SUPERMUESTREO
    mascara = Image.new("L", (grande, grande), 0)
    ImageDraw.Draw(mascara).ellipse((0, 0, grande - 1, grande - 1), fill=255)
    mascara = mascara.resize((lado, lado), Image.Resampling.LANCZOS)
    img.putalpha(ImageChops.multiply(img.getchannel("A"), mascara))
    salida = io.BytesIO()
    img.save(salida, "PNG", optimize=True)
    return salida.getvalue()


class LogosPlaylists:
    """La caché de logos automáticos, por id de playlist (renombrar la emisora no lo pierde)."""

    def __init__(self, carpeta: Path, bajar: Callable[[str], bytes] = bajar_imagen):
        self._carpeta = Path(carpeta)
        self._bajar = bajar
        self._lock = threading.Lock()
        self._sin_pillow_avisado = False

    def _png(self, playlist: str) -> Path:
        return self._carpeta / f"{playlist}.png"

    def _url(self, playlist: str) -> Path:
        return self._carpeta / f"{playlist}.url"

    def ruta(self, playlist: str) -> Path | None:
        """El logo que ya está en la caché, sin bajar nada (para cuando no hay red)."""
        png = self._png(playlist)
        return png if _ID.match(playlist) and png.is_file() else None

    def sincronizar(self, playlist: str, url: str | None) -> Path | None:
        """Deja el logo de la playlist al día con su imagen `url` (None: no tiene, y se borra el que hubiera) y devuelve
        su ruta. Si la bajada falla, queda el anterior (o ninguno) y se reintenta en el próximo rescan."""
        if not _ID.match(playlist):
            return None
        png, marca = self._png(playlist), self._url(playlist)
        with self._lock:
            if url is None:
                for archivo in (png, marca):
                    archivo.unlink(missing_ok=True)
                return None
            try:
                if png.is_file() and marca.read_text(encoding="utf-8") == url:
                    return png
            except OSError:
                pass
            try:
                logo = recortar_en_circulo(self._bajar(url))
            except ImportError:
                if not self._sin_pillow_avisado:
                    self._sin_pillow_avisado = True
                    _log.warning("falta Pillow para el logo automático de las emisoras de Spotify (se usa el "
                                 "genérico): reinstalá con `pip install -e .` en el entorno de cassette-fm")
                return self.ruta(playlist)
            except (OSError, ValueError) as e:
                _log.warning("no se pudo bajar la imagen de la playlist %s para el logo: %s", playlist, e)
                return self.ruta(playlist)
            self._carpeta.mkdir(parents=True, exist_ok=True)
            _escribir_bytes(png, logo)
            escribir_atomico(marca, url)
            _log.info("logo de la playlist %s al día con su imagen", playlist)
            return png

    def limpiar(self, en_uso: Iterable[str]) -> None:
        """Borra los logos de playlists que ya no son de ninguna emisora."""
        en_uso = set(en_uso)
        with self._lock:
            try:
                archivos = list(self._carpeta.iterdir())
            except OSError:
                return
            for archivo in archivos:
                if archivo.suffix in (".png", ".url") and _ID.match(archivo.stem) and archivo.stem not in en_uso:
                    archivo.unlink(missing_ok=True)


def _escribir_bytes(archivo: Path, datos: bytes) -> None:
    """Como `escribir_atomico`, en binario: el applet, el dial y el sitio nunca leen un PNG a medias."""
    fd, tmp = tempfile.mkstemp(dir=archivo.parent, prefix=f".{archivo.name}.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o644)
        with os.fdopen(fd, "wb") as f:
            f.write(datos)
        os.replace(tmp, archivo)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
