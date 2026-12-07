"""Si esta PC puede tocar Spotify: la config lo permite (`[spotify] activo`), está Soloist y la cuenta es Premium.

El producto de la cuenta se pregunta a `/me` al arrancar y cada tanto. Mientras no se sabe (sin red, sin pedido todavía) se
da por disponible: un corte de red no tiene que dejar todas las emisoras de Spotify en gris."""
import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path

from cassette_fm.spotify.api import ErrorSpotify

_log = logging.getLogger("cassette_fm")
_CADA = 6 * 3600       # s: cada cuánto se vuelve a mirar la cuenta
_REINTENTO = 300       # s: mientras no se sabe el producto (sin red al arrancar), se reintenta mucho antes


class CapacidadSpotify:
    def __init__(self, config_spotify, cliente, reloj: Callable[[], float] = time.monotonic,
                 existe: Callable[[Path], bool] = Path.exists):
        self._config = config_spotify
        self._cliente = cliente
        self._reloj = reloj
        self._existe = existe
        self._premium: bool | None = None       # None = no se sabe
        self._sin_producto = False              # `/me` contestó sin `product` (un token de antes de `user-read-private`)
        self.ultima_comprobacion: float | None = None
        self.al_cambiar: Callable[[bool], None] | None = None     # recibe el `puede()` nuevo

    def puede(self) -> bool:
        if not self._config.activo or not self._existe(Path(self._config.soloist_bin)):
            return False
        return self._premium is not False

    def comprobar(self) -> None:
        """Le pregunta a Spotify el producto de la cuenta. Un error de red deja lo que se sabía."""
        if self._cliente is None or not self._config.activo:
            return
        antes = self.puede()
        try:
            producto = self._cliente.get("/me").get("product")
        except ErrorSpotify as e:
            _log.warning("no se pudo ver si la cuenta de Spotify es Premium (%s)", e)
            return
        self.ultima_comprobacion = self._reloj()
        if not isinstance(producto, str):
            if not self._sin_producto:
                _log.warning("Spotify no dice si la cuenta es Premium (el permiso es de una versión vieja): "
                             "volvé a conectarla con `cassette spotify login`")
            self._sin_producto = True           # no es la red: reintentar cada 5 min no lo arregla
            return
        self._premium = producto == "premium"
        ahora = self.puede()
        if ahora != antes and self.al_cambiar is not None:
            self.al_cambiar(ahora)

    def arrancar(self, parar: threading.Event) -> threading.Thread:
        """Comprueba al arrancar y cada `_CADA` s hasta que se setee `parar` (cada `_REINTENTO` s mientras no se sabe el
        producto: una red que todavía no subió al arrancar no tiene que dejar a una cuenta gratuita 6 h como Premium)."""
        def bucle():
            while True:
                try:
                    self.comprobar()
                except Exception:
                    _log.exception("error al comprobar la cuenta de Spotify")
                if parar.wait(_CADA if self._premium is not None or self._sin_producto else _REINTENTO):
                    return

        hilo = threading.Thread(target=bucle, daemon=True, name="capacidad-spotify")
        hilo.start()
        return hilo
