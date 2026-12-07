"""Los dos reproductores de la radio detrás de una sola interfaz: el de mpv (emisoras locales y piezas de emisoras MP3
ajenas) y el de Spotify.

Nunca suenan los dos: al cambiar de fuente se detiene el otro. Mientras una emisora de Spotify arranca, el mpv de la
música toca la estática; la saca el primer `al_sonar` de Spotify (si Spotify sigue siendo el activo)."""
import threading
from pathlib import Path

from cassette_fm.biblioteca import Estacion


SOLO_PREMIUM = "Solo disponible con una cuenta de Spotify Premium"     # el único texto: radio, API, web y applet


class SpotifyNoConfigurado(ValueError):
    """Una emisora de Spotify y esta PC no puede tocar Spotify (sin configurar o sin cuenta Premium)."""

    def __init__(self, mensaje: str = SOLO_PREMIUM):
        super().__init__(mensaje)


class Reproductores:
    def __init__(self, local, spotify=None, estatica: Path | None = None):
        self._local = local
        self._spotify = spotify
        self._estatica = estatica
        self._activo = local
        self._lock = threading.RLock()
        self.al_cambiar_pista = None
        self.al_fallar = None
        self.al_cambiar_agenda = None     # solo Spotify: empezó o terminó un pedido (la cola de la app)
        self.al_encolado = None
        self.al_desencolado = None
        local.al_cambiar_pista = self._cambio
        local.al_fallar = self._falla
        if spotify is not None:
            spotify.al_cambiar_pista = self._cambio
            spotify.al_fallar = self._falla
            spotify.al_sonar = self._sono_spotify
            spotify.al_cambiar_agenda = lambda *a: self.al_cambiar_agenda and self.al_cambiar_agenda(*a)
            spotify.al_encolado = lambda *a: self.al_encolado and self.al_encolado(*a)
            spotify.al_desencolado = lambda *a: self.al_desencolado and self.al_desencolado(*a)

    @property
    def pista_actual(self):
        return self._activo.pista_actual

    def sintonizar(self, estacion: Estacion, compartida: bool = False, ajuste_reloj: float = 0.0) -> None:
        with self._lock:
            if estacion.fuente == "spotify":
                if self._spotify is None:
                    raise SpotifyNoConfigurado()
                if self._activo is self._spotify:
                    self._spotify.detener()          # de Spotify a Spotify: que no siga sonando la anterior
                else:
                    self._local.detener()
                    self._local.atenuar(1.0)         # si el DJ estaba hablando, la estática va a volumen pleno
                if self._estatica is not None:
                    self._local.estatica(self._estatica)
                self._activo = self._spotify
                self._spotify.sintonizar(estacion, compartida=compartida, ajuste_reloj=ajuste_reloj)
            else:
                if self._activo is self._spotify:
                    self._spotify.detener()
                    self._spotify.atenuar(1.0)       # la bajada del DJ no queda pegada para la próxima vez
                self._activo = self._local
                if estacion.fuente == "pieza":       # emisora MP3 de otra cadena: suena según la hora de su dueño
                    self._local.sintonizar(estacion, ajuste_reloj=ajuste_reloj)
                else:
                    self._local.sintonizar(estacion)

    def detener(self) -> None:
        with self._lock:
            if self._activo is self._spotify:
                self._spotify.detener()
                self._spotify.atenuar(1.0)
            self._local.detener()
            self._activo = self._local

    def volumen(self, valor: int) -> int:
        if self._spotify is not None:
            self._spotify.volumen(valor)
        return self._local.volumen(valor)

    def atenuar(self, factor: float, segundos: float = 0.0) -> None:
        self._activo.atenuar(factor, segundos)

    def posicion(self) -> float | None:
        return self._activo.posicion()

    def asegurar(self) -> None:
        self._local.asegurar()

    def actualizar(self, estacion: Estacion) -> None:
        """El rescan: la emisora que suena con sus pistas nuevas (solo le importa a Spotify, que sigue los pedidos)."""
        with self._lock:
            if self._activo is self._spotify:
                self._spotify.actualizar(estacion)

    def reacomodar(self, estacion: Estacion, ajuste_reloj: float | None = None) -> None:
        """La emisora compartida que suena cambió de agenda o catálogo (a Spotify o al mpv: una MP3 ajena o propia
        publicada), y quizá el ajuste de su reloj."""
        with self._lock:
            if self._activo is self._spotify:
                if ajuste_reloj is None:
                    self._spotify.reacomodar(estacion)
                else:
                    self._spotify.reacomodar(estacion, ajuste_reloj=ajuste_reloj)
            elif estacion.fuente in ("pieza", "carpeta"):       # una MP3 ajena, o una propia publicada que cambió de agenda
                self._local.reacomodar(estacion, ajuste_reloj=ajuste_reloj)

    def pieza_lista(self) -> None:
        """Llegó una pieza a la caché del oyente (solo le importa al mpv, que espera las piezas con la estática)."""
        with self._lock:
            if self._activo is self._local:
                self._local.pieza_lista()

    def fuera_del_aire(self, valor: bool) -> None:
        """La emisora de piezas que suena está fuera del aire (o volvió): solo le importa al mpv (pitido o estática)."""
        with self._lock:
            if self._activo is self._local:
                self._local.fuera_del_aire(valor)

    def corte_listo(self, pista, fifo: Path, inicio: float) -> None:
        """Hay un corte de la pieza del tema actual para tocar por `fifo` (la pieza en frío, mientras se baja): solo le
        importa al mpv. Lo llama el hilo alimentador de la bajada, que no debe quedarse esperando nada más que este lock."""
        with self._lock:
            if self._activo is self._local:
                self._local.corte_listo(pista, fifo, inicio)

    def corte_fallido(self, pista, fifo: Path) -> None:
        """El corte que tocaba por `fifo` se cortó antes de tiempo (solo le importa al mpv)."""
        with self._lock:
            if self._activo is self._local:
                self._local.corte_fallido(pista, fifo)

    def marcar_compartida(self, estacion: Estacion | None) -> None:
        """La emisora de Spotify que suena pasó a ser publicada (o dejó de serlo) sin cortar el tema."""
        with self._lock:
            if self._activo is self._spotify:
                self._spotify.marcar_compartida(estacion)

    def _sono_spotify(self) -> None:
        with self._lock:
            if self._activo is self._spotify and self._estatica is not None:
                self._local.estatica(None)

    def _cambio(self, pista, estacion) -> None:
        if self.al_cambiar_pista is not None:
            self.al_cambiar_pista(pista, estacion)

    def _falla(self, estacion, motivo=None) -> None:
        if self.al_fallar is not None:
            self.al_fallar(estacion, motivo)
