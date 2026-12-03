"""Tráfico del mes: el hosting regala una cuota de salida y pasarse suspende todo el sitio, así que se cuenta
lo que se sirve (todas las respuestas, no solo el audio) y se corta el audio antes del límite.

`sumar` corre en el camino del audio: es síncrono, en memoria y no falla nunca. Lo contado se guarda en la base
por lotes (cada tantos bytes o segundos) en una tarea aparte, de a una por vez. Si guardar falla, los bytes
quedan pendientes y `usado` no baja: se reintenta en el próximo guardado."""
import asyncio
import logging
import time
from collections.abc import Callable

from aiohttp import web

from cassette_relay.almacen import Almacen
from cassette_relay.config import Ajustes

_log = logging.getLogger("cassette_relay.trafico")

CABECERAS = 300     # lo que pesan, más o menos, la línea de estado y los encabezados de una respuesta


class Trafico:
    def __init__(self, almacen: Almacen, ajustes: Ajustes, reloj: Callable[[], float] = time.time,
                 guardar_cada_bytes: int = 50_000_000, guardar_cada_segundos: float = 600.0):
        self._almacen = almacen
        self._ajustes = ajustes
        self._reloj = reloj
        self._cada_bytes = guardar_cada_bytes
        self._cada_segundos = guardar_cada_segundos
        self._base: dict[str, int] = {}        # mes -> lo que la base tenía de ese mes la última vez que se vio
        self._pendiente: dict[str, int] = {}   # mes -> bytes contados que la base todavía no tiene
        self._mes_visto = self._mes()
        self._desde_bytes = 0                  # lo sumado desde que se agendó el último guardado
        self._desde_tiempo = reloj()
        self._guardando = asyncio.Lock()
        self._tarea: asyncio.Task | None = None    # referencia fuerte: el loop solo guarda referencias débiles
        self._fallando = False                 # hay una racha de fallos ya registrada en el log

    def _mes(self) -> str:
        return time.strftime("%Y-%m", time.gmtime(self._reloj()))

    def _usado(self, mes: str) -> int:
        return self._base.get(mes, 0) + self._pendiente.get(mes, 0)

    async def cargar(self) -> None:
        """Lee lo que la base tiene del mes. Si no puede, el sitio arranca igual contando desde 0 y se reintenta
        en el próximo guardado."""
        await self._cargar_mes(self._mes())

    async def _cargar_mes(self, mes: str) -> None:
        try:
            guardado = await self._almacen.trafico(mes)
        except Exception as e:
            self._avisar_falla("no se pudo leer el tráfico del mes", e)
            return
        self._falla_resuelta()
        # el máximo, para que reiniciar nunca subcuente
        self._base[mes] = max(self._base.get(mes, 0), guardado)

    def _avisar_falla(self, que: str, error: Exception) -> None:
        if not self._fallando:     # una vez por racha, no por cada tanda de audio; sin el texto del error (puede traer la URL)
            _log.warning("%s (%s); se reintenta en el próximo guardado", que, type(error).__name__)
        self._fallando = True

    def _falla_resuelta(self) -> None:
        if self._fallando:
            _log.info("el tráfico del mes se vuelve a guardar")
        self._fallando = False

    def sumar(self, n: int) -> None:
        """Cuenta `n` bytes servidos. Nunca espera ni lanza: si toca guardar, lo agenda y sigue."""
        try:
            if n <= 0:
                return
            mes = self._mes()
            self._pendiente[mes] = self._pendiente.get(mes, 0) + n
            self._desde_bytes += n
            if (mes != self._mes_visto or self._desde_bytes >= self._cada_bytes
                    or self._reloj() - self._desde_tiempo >= self._cada_segundos):
                self._agendar(mes)
        except Exception:
            _log.exception("no se pudo contar el tráfico")

    def _agendar(self, mes: str) -> None:
        if self._tarea is not None and not self._tarea.done():
            return      # ya hay un guardado en camino; lo nuevo entra en el siguiente
        try:
            self._tarea = asyncio.get_running_loop().create_task(self.guardar())
        except RuntimeError:
            return      # sin loop (no debería pasar en el sitio): queda pendiente hasta el próximo guardar()
        self._mes_visto = mes
        self._desde_bytes = 0
        self._desde_tiempo = self._reloj()

    async def guardar(self) -> None:
        """Manda a la base lo pendiente (de todos los meses, cada uno al suyo). Si falla, lo deja pendiente.
        Espera a que termine un guardado en curso y después hace el suyo, así que al apagar no queda nada."""
        async with self._guardando:
            try:
                await self._guardar()
            except Exception:
                _log.exception("falló el guardado del tráfico")

    async def _guardar(self) -> None:
        for mes in sorted(self._pendiente):
            mandar = self._pendiente[mes]
            if mandar <= 0:
                continue
            try:
                total = await self._almacen.sumar_trafico(mes, mandar)
            except Exception as e:
                self._avisar_falla("no se pudo guardar el tráfico", e)
                return
            self._falla_resuelta()
            # lo que se sumó mientras esperaba sigue pendiente
            self._pendiente[mes] -= mandar
            self._base[mes] = max(self._base.get(mes, 0), total)
        actual = self._mes()
        for mes in {*self._base, *self._pendiente} - {actual}:
            if self._pendiente.get(mes, 0) <= 0:     # un mes que ya pasó y está todo guardado no se vuelve a necesitar
                self._pendiente.pop(mes, None)
                self._base.pop(mes, None)
        if actual not in self._base:
            await self._cargar_mes(actual)

    def contar_respuesta(self, request: web.BaseRequest, respuesta: web.StreamResponse) -> None:
        """Una respuesta que sale (página, JSON, logo, error, apertura de un WebSocket…): sus encabezados, estimados, y
        su cuerpo si se sabe cuánto pesa. El de un stream (el audio) no se sabe de antemano: lo cuenta quien lo
        escribe, a medida que lo escribe."""
        cuerpo = 0
        if request.method != "HEAD" and respuesta.status not in (204, 304):
            cuerpo = respuesta.content_length or 0
        self.sumar(CABECERAS + cuerpo)

    def estado(self) -> dict:
        usado = self._usado(self._mes())
        limite = self._ajustes.limite_trafico
        return {"usado": usado, "limite": limite, "aviso": usado >= limite * self._ajustes.aviso_trafico,
                "cortado": usado >= limite * self._ajustes.corte_trafico}

    def cortado(self) -> bool:
        return self._usado(self._mes()) >= self._ajustes.limite_trafico * self._ajustes.corte_trafico
