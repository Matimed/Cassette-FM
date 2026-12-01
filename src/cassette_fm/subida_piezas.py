"""Recodificar un tema a una pieza Opus y subirla al almacenamiento del sitio (lo que hace la PC dueña, ver
ventana_piezas.py).

Nada de lo que sale de acá (ni los mensajes de error, que van al log) lleva la ruta del tema ni el link firmado."""
import logging
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from cassette_fm import piezas

_log = logging.getLogger("cassette_fm")

BLOQUE = 16 * 1024          # lo que se lee del archivo por vez al subir
_ESPERA_RED = 60.0          # s sin que la red avance (no el total de la subida, que el tope de velocidad estira)
_COLA_ERROR = 200           # caracteres del final de lo que dice GStreamer al fallar


class ErrorPieza(Exception):
    """Un tema que no se pudo recodificar o subir; el mensaje no nombra archivos ni links."""


def comando_opus(origen: Path, destino: Path) -> list[str]:
    """Ogg Opus 96 kbps estéreo con GStreamer, a baja prioridad de CPU. Cada ruta va como un solo argumento (gst-launch
    arma el pipeline desde el `argv`, sin pasar por un shell)."""
    return ["nice", "-n", "19", "gst-launch-1.0", "-q", "filesrc", f"location={origen}", "!", "decodebin", "!",
            "audioconvert", "!", "audioresample", "!", "audio/x-raw,channels=2,rate=48000", "!", "opusenc",
            "bitrate=96000", "!", "oggmux", "!", "filesink", f"location={destino}"]


def _sin_rutas(texto: str, *rutas: Path) -> str:
    for ruta in rutas:
        for nombre in (str(ruta), ruta.name):
            if nombre:
                texto = texto.replace(nombre, "<archivo>")
    return texto.strip()[-_COLA_ERROR:]


def recodificar(origen: Path, destino: Path, correr=subprocess.run, timeout: float = 600) -> int:
    """Recodifica `origen` a `destino` (Ogg Opus) y devuelve su tamaño. Escribe a un temporal junto a `destino` y lo
    renombra, así nunca queda a medias; `ErrorPieza` si GStreamer falla o no termina, no hay salida o pasa
    `piezas.MAX_BYTES` (y no queda nada)."""
    origen, destino = Path(origen), Path(destino)
    tmp = destino.with_name(destino.name + ".tmp")
    try:
        try:
            r = correr(comando_opus(origen, tmp), stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ErrorPieza(f"recodificar tardó más de {timeout:g} s") from None
        except OSError as e:
            raise ErrorPieza(f"no se pudo ejecutar gst-launch-1.0 ({type(e).__name__})") from None
        if r.returncode != 0:
            detalle = _sin_rutas((r.stderr or b"").decode("utf-8", "replace"), origen, tmp, destino)
            raise ErrorPieza(f"gst-launch-1.0 falló (código {r.returncode}){': ' + detalle if detalle else ''}")
        try:
            tamano = tmp.stat().st_size
        except OSError:
            raise ErrorPieza("la recodificación no dejó ninguna salida") from None
        if tamano <= 0:
            raise ErrorPieza("la recodificación dejó una salida vacía")
        if tamano > piezas.MAX_BYTES:
            raise ErrorPieza(f"la pieza pesa {tamano} bytes y el tope es {piezas.MAX_BYTES}")
        try:
            tmp.replace(destino)
        except OSError as e:
            raise ErrorPieza(f"no se pudo guardar la pieza ({type(e).__name__})") from None
        return tamano
    finally:
        tmp.unlink(missing_ok=True)


class _Cuerpo:
    """El cuerpo del PUT: el archivo en bloques de a lo sumo 16 KiB, sin pasar de `largo` bytes ni de `kbps`."""

    def __init__(self, archivo, largo: int, kbps: int, dormir: Callable[[float], None], reloj: Callable[[], float]):
        self._archivo, self._resto, self._kbps = archivo, largo, kbps
        self._dormir, self._reloj = dormir, reloj
        self._enviado = 0
        self._inicio: float | None = None

    def read(self, n: int = -1) -> bytes:
        if self._resto <= 0:
            return b""
        bloque = self._archivo.read(min(BLOQUE, self._resto, n if n > 0 else BLOQUE))
        if not bloque:
            raise ErrorPieza("el archivo se achicó mientras se subía")
        self._resto -= len(bloque)
        ahora = self._reloj()
        if self._inicio is None:
            self._inicio = ahora
        self._enviado += len(bloque)
        espera = self._enviado * 8 / (self._kbps * 1000) - (ahora - self._inicio)
        if espera > 0:
            self._dormir(espera)
        return bloque


def subir(url: str, encabezados: dict, archivo: Path, kbps: int, abrir=urllib.request.urlopen,
          dormir: Callable[[float], None] = time.sleep, reloj: Callable[[], float] = time.monotonic) -> None:
    """PUT del archivo a `url` con los `encabezados` que dio el sitio (el `Content-Length` y el `Content-Type` van
    firmados), a no más de `kbps` kilobits por segundo. Manda exactamente `Content-Length` bytes, leídos en bloques (el
    archivo no se carga entero). `ErrorPieza` ante cualquier fallo o un código que no sea 200."""
    archivo = Path(archivo)
    largo = next((v for k, v in encabezados.items() if k.lower() == "content-length"), None)
    try:
        largo = int(largo)
        tamano = archivo.stat().st_size
    except (TypeError, ValueError):
        raise ErrorPieza("el sitio no dio un Content-Length válido") from None
    except OSError as e:
        raise ErrorPieza(f"no se pudo leer la pieza a subir ({type(e).__name__})") from None
    if tamano != largo:
        raise ErrorPieza(f"la pieza pesa {tamano} bytes y el link firmado es de {largo}")
    try:
        with open(archivo, "rb") as f:
            cuerpo = _Cuerpo(f, largo, kbps, dormir, reloj)
            pedido = urllib.request.Request(url, data=cuerpo, headers=dict(encabezados), method="PUT")
            with abrir(pedido, timeout=_ESPERA_RED) as r:
                if r.status != 200:
                    raise ErrorPieza(f"el almacenamiento contestó {r.status} a la subida")
    except urllib.error.HTTPError as e:
        raise ErrorPieza(f"el almacenamiento contestó {e.code} a la subida") from None
    except (urllib.error.URLError, OSError) as e:
        raise ErrorPieza(f"no se pudo subir la pieza ({type(getattr(e, 'reason', e)).__name__})") from None
