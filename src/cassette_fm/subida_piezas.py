"""Recodificar un tema a una pieza Opus y subirla al almacenamiento del sitio (lo que hace la PC dueña, ver
ventana_piezas.py).

Nada de lo que sale de acá (ni los mensajes de error, que van al log) lleva la ruta del tema ni el link firmado."""
import logging
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from cassette_fm import piezas

_log = logging.getLogger("cassette_fm")

BLOQUE = 16 * 1024          # lo que se lee del archivo por vez al subir
_ESPERA_RED = 60.0          # s sin que la red avance (no el total de la subida, que el tope de velocidad estira)
_COLA_ERROR = 200           # caracteres del final de lo que dice GStreamer al fallar


class ErrorPieza(Exception):
    """Un tema que no se pudo recodificar o subir; el mensaje no nombra archivos ni links."""


def comando_opus(origen: Path, destino: Path, canales: int = 2, kbps: int = 96, ganancia_db: float = 0.0) -> list[str]:
    """Ogg Opus con GStreamer (por defecto 96 kbps estéreo, una pieza; una voz del DJ va mono a 48 kbps), a baja
    prioridad de CPU. Cada ruta va como un solo argumento (gst-launch arma el pipeline desde el `argv`, sin pasar por un
    shell). `ganancia_db`: la normalización del tema (ver normalizacion.py), que viaja en la pieza porque quien escucha la
    cadena la toca tal cual; ya viene acotada por el pico, así que no satura."""
    volumen = ["volume", f"volume={10 ** (ganancia_db / 20):.4f}", "!"] if abs(ganancia_db) >= 0.05 else []
    return ["nice", "-n", "19", "gst-launch-1.0", "-q", "filesrc", f"location={origen}", "!", "decodebin", "!",
            "audioconvert", "!", *volumen, "audioresample", "!", f"audio/x-raw,channels={canales},rate=48000", "!",
            "opusenc", f"bitrate={kbps * 1000}", "!", "oggmux", "!", "filesink", f"location={destino}"]


def _sin_rutas(texto: str, *rutas: Path) -> str:
    for ruta in rutas:
        for nombre in (str(ruta), ruta.name):
            if nombre:
                texto = texto.replace(nombre, "<archivo>")
    return texto.strip()[-_COLA_ERROR:]


def _correr_cancelable(parar: threading.Event) -> Callable[..., subprocess.CompletedProcess]:
    """Un `subprocess.run` que además mata a GStreamer en cuanto `parar` se activa (si no, al cerrar el servicio queda un
    proceso huérfano recodificando hasta el final)."""
    def correr(comando, stdin=None, capture_output=True, timeout=None):
        limite = None if timeout is None else time.monotonic() + timeout
        with subprocess.Popen(comando, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proceso:
            try:
                while True:
                    try:
                        salida, error = proceso.communicate(timeout=0.5)
                        return subprocess.CompletedProcess(comando, proceso.returncode, salida, error)
                    except subprocess.TimeoutExpired:
                        if parar.is_set():
                            raise ErrorPieza("la ventana se está cerrando") from None
                        if limite is not None and time.monotonic() >= limite:
                            raise
            except BaseException:
                proceso.kill()
                proceso.wait()
                raise
    return correr


def recodificar(origen: Path, destino: Path, correr=None, timeout: float = 600,
                parar: threading.Event | None = None, canales: int = 2, kbps: int = 96, ganancia_db: float = 0.0) -> int:
    """Recodifica `origen` a `destino` (Ogg Opus) y devuelve su tamaño. Escribe a un temporal junto a `destino` y lo
    renombra, así nunca queda a medias; `ErrorPieza` si GStreamer falla o no termina, no hay salida o pasa
    `piezas.MAX_BYTES` (y no queda nada). GStreamer lee el tema por un enlace con nombre de id junto a `destino`: así
    ninguna ruta, por rara que sea (con `\\` o tabuladores el parser de `gst-launch` la rompe), entra en su pipeline ni
    en lo que cuenta al fallar. `correr` (por defecto `subprocess.run`, o uno que corta si `parar` se activa) es para
    los tests. `canales` y `kbps`: la salida (por defecto la de las piezas; una voz del DJ va mono a 48); `ganancia_db`,
    la del tema."""
    origen, destino = Path(origen), Path(destino)
    tmp = destino.with_name(destino.name + ".tmp")
    enlace = destino.with_name(destino.name + ".src")
    if correr is None:
        correr = subprocess.run if parar is None else _correr_cancelable(parar)
    try:
        try:
            enlace.unlink(missing_ok=True)
            os.symlink(os.path.abspath(origen), enlace)
        except OSError as e:
            raise ErrorPieza(f"no se pudo preparar la recodificación ({type(e).__name__})") from None
        try:
            comando = comando_opus(enlace, tmp, canales, kbps, ganancia_db)
            r = correr(comando, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ErrorPieza(f"recodificar tardó más de {timeout:g} s") from None
        except OSError as e:
            raise ErrorPieza(f"no se pudo ejecutar gst-launch-1.0 ({type(e).__name__})") from None
        if r.returncode != 0:
            detalle = _sin_rutas((r.stderr or b"").decode("utf-8", "replace"), origen, enlace, tmp, destino)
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
        enlace.unlink(missing_ok=True)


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
    if urlsplit(url).scheme not in ("http", "https"):
        raise ErrorPieza("el link de subida no es http(s)")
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
        e.close()                                    # sin esto el socket queda abierto hasta que lo junte el GC
        raise ErrorPieza(f"el almacenamiento contestó {e.code} a la subida") from None
    except (urllib.error.URLError, OSError) as e:
        raise ErrorPieza(f"no se pudo subir la pieza ({type(getattr(e, 'reason', e)).__name__})") from None
