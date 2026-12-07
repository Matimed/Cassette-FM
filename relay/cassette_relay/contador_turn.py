"""Los bytes que pasan por el TURN de Cloudflare en el mes: la segunda red del tope (la primera es el vigilante, que lee
el consumo real de la cuenta). Cada PC informa lo que mandó por pares que pasan por TURN y el sitio lo suma acá; al llegar
al tope deja de dar credenciales TURN.

`sumar` es síncrono, en memoria y no falla nunca: lo contado se guarda en la base en una tarea aparte, de a una por vez,
con la clave de mes `turn:AAAA-MM` (el mes en UTC). Si guardar falla, los bytes quedan pendientes y `usado` no baja: se
reintenta con la próxima suma (o al apagar el sitio). Modelo: `trafico.py`."""
import asyncio
import logging
import time
from collections.abc import Callable

from aiohttp import web

from .almacen import Almacen

_log = logging.getLogger("cassette_relay.contador_turn")


class ContadorTurn:
    def __init__(self, almacen: Almacen, tope_bytes: int, reloj: Callable[[], float] = time.time):
        self._almacen = almacen
        self._tope = tope_bytes
        self._reloj = reloj
        self._base: dict[str, int] = {}        # mes -> lo que la base tenía de ese mes la última vez que se vio
        self._pendiente: dict[str, int] = {}   # mes -> bytes contados que la base todavía no tiene
        self._guardando = asyncio.Lock()
        self._tarea: asyncio.Task | None = None    # referencia fuerte: el loop solo guarda referencias débiles
        self._fallando = False                 # hay una racha de fallos ya registrada en el log

    def _mes(self) -> str:
        return "turn:" + time.strftime("%Y-%m", time.gmtime(self._reloj()))

    def _usado(self, mes: str) -> int:
        return self._base.get(mes, 0) + self._pendiente.get(mes, 0)

    async def cargar(self) -> None:
        """Lee lo que la base tiene del mes. Si no puede, el sitio arranca contando desde 0 y se reintenta en el
        próximo guardado."""
        await self._cargar_mes(self._mes())

    async def _cargar_mes(self, mes: str) -> None:
        try:
            guardado = await self._almacen.trafico(mes)
        except Exception as e:
            self._avisar_falla("no se pudo leer el consumo de TURN del mes", e)
            return
        self._falla_resuelta()
        # el máximo, para que reiniciar nunca subcuente
        self._base[mes] = max(self._base.get(mes, 0), guardado)

    def _avisar_falla(self, que: str, error: Exception) -> None:
        if not self._fallando:     # una vez por racha; sin el texto del error (puede traer la URL de la base)
            _log.warning("%s (%s); se reintenta con la próxima suma", que, type(error).__name__)
        self._fallando = True

    def _falla_resuelta(self) -> None:
        if self._fallando:
            _log.info("el consumo de TURN del mes se vuelve a guardar")
        self._fallando = False

    def sumar(self, bytes_: int) -> None:
        """Cuenta `bytes_` que pasaron por TURN. Nunca espera ni lanza: lo agenda para guardar y sigue."""
        try:
            if bytes_ <= 0:
                return
            mes = self._mes()
            self._pendiente[mes] = self._pendiente.get(mes, 0) + bytes_
            self._agendar()
        except Exception:
            _log.exception("no se pudo contar el consumo de TURN")

    def _agendar(self) -> None:
        if self._tarea is not None and not self._tarea.done():
            return      # ya hay un guardado en camino; lo nuevo entra en el siguiente
        try:
            self._tarea = asyncio.get_running_loop().create_task(self.guardar())
        except RuntimeError:
            return      # sin loop (no debería pasar en el sitio): queda pendiente hasta el próximo guardar()

    async def guardar(self) -> None:
        """Manda a la base lo pendiente (de cada mes, al suyo). Si falla, lo deja pendiente. Espera a que termine un
        guardado en curso y después hace el suyo, así que al apagar no queda nada."""
        async with self._guardando:
            try:
                await self._guardar()
            except Exception:
                _log.exception("falló el guardado del consumo de TURN")

    async def _guardar(self) -> None:
        # lo que se suma mientras se espera a la base entra en otra vuelta: si no, quedaría sin guardar hasta la próxima suma
        while any(n > 0 for n in self._pendiente.values()):
            for mes in sorted(self._pendiente):
                mandar = self._pendiente[mes]
                if mandar <= 0:
                    continue
                try:
                    total = await self._almacen.sumar_trafico(mes, mandar)
                except Exception as e:
                    self._avisar_falla("no se pudo guardar el consumo de TURN", e)
                    return
                self._falla_resuelta()
                self._pendiente[mes] -= mandar
                self._base[mes] = max(self._base.get(mes, 0), total)
        actual = self._mes()
        for mes in {*self._base, *self._pendiente} - {actual}:
            if self._pendiente.get(mes, 0) <= 0:     # un mes que ya pasó y está todo guardado no se vuelve a necesitar
                self._pendiente.pop(mes, None)
                self._base.pop(mes, None)
        if actual not in self._base:
            await self._cargar_mes(actual)

    def agotado(self) -> bool:
        return self._usado(self._mes()) >= self._tope

    def estado(self) -> dict:
        return {"usado": self._usado(self._mes()), "tope": self._tope}


CONTADOR_TURN = web.AppKey("contador_turn", ContadorTurn)     # el `ContadorTurn` del sitio, en la aplicación
