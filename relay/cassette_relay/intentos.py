"""Límite de intentos fallidos: pasados `max_fallos` en una `ventana`, se bloquea todo por un rato (también lo
correcto). Hay un solo `Intentos` para registro, links y administración, así que quien adivina no gana nada
cambiando de puerta."""
import time
from collections import deque
from collections.abc import Callable


class Intentos:
    def __init__(self, reloj: Callable[[], float] = time.time, max_fallos: int = 5, ventana: float = 60.0,
                 bloqueo: float = 60.0):
        self._reloj = reloj
        self._max_fallos = max_fallos
        self._ventana = ventana
        self._bloqueo = bloqueo
        self._fallos: deque[float] = deque()
        self._bloqueado_hasta = 0.0

    def bloqueado(self) -> bool:
        return self._reloj() < self._bloqueado_hasta

    def fallo(self) -> None:
        """Anota un intento fallido; al llegar al máximo dentro de la ventana, bloquea."""
        ahora = self._reloj()
        while self._fallos and self._fallos[0] <= ahora - self._ventana:
            self._fallos.popleft()
        self._fallos.append(ahora)
        if len(self._fallos) >= self._max_fallos:
            self._bloqueado_hasta = ahora + self._bloqueo
            self._fallos.clear()
