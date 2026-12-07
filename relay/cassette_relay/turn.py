"""Los `iceServers` para el audio directo por WebRTC: STUN siempre y, si el sitio tiene la clave de Cloudflare TURN
(`CF_TURN_KEY_ID` y `CF_TURN_KEY_SECRET`), credenciales TURN temporales (1 h) generadas con su API, una tanda por
cuenta (`customIdentifier` es el id de la cuenta), con caché por cuenta y un tope de pedidos nuevos por hora y por cuenta.

El secreto de la clave TURN (el que Cloudflare muestra una sola vez al crearla) no sale de acá: no va a la web, a la PC ni a ningún log (tampoco el texto de un error de la red, que
podría traerlo). Si Cloudflare no contesta, se cae a solo STUN con un warning y se vuelve a probar a los 60 s."""
import asyncio
import logging
import time
from collections.abc import Callable

import aiohttp
from aiohttp import web

from .contador_turn import ContadorTurn
from .emisoras_nuevas import TopePorHora

_log = logging.getLogger("cassette_relay.turn")

STUN = "stun:stun.cloudflare.com:3478"
BASE = "https://rtc.live.cloudflare.com"
TTL = 3600                   # s de validez de las credenciales que pide el sitio
CACHE = 30 * 60              # s que el sitio reusa las que ya tiene (a las que les queda la mitad de vida)
REINTENTO = 60               # s que se espera para volver a pedirlas después de un fallo
PEDIDOS_POR_HORA = 20        # pedidos nuevos a Cloudflare por hora y por cuenta; pasado esto, esa cuenta recibe solo STUN
_PLAZO = aiohttp.ClientTimeout(total=5)
_PREFIJOS = ("stun:", "turn:", "turns:")
_MAX_SERVIDORES = 4
_MAX_URLS = 8
_MAX_TEXTO = 512


def _texto(valor: object) -> bool:
    return isinstance(valor, str) and 0 < len(valor) <= _MAX_TEXTO


def _servidor(crudo: object) -> dict | None:
    """Un `iceServer` armado con lo que cumple la forma (nunca el objeto recibido), o None."""
    if not isinstance(crudo, dict):
        return None
    urls = crudo.get("urls")
    if isinstance(urls, str):
        urls = [urls]
    if (not isinstance(urls, list) or not 0 < len(urls) <= _MAX_URLS
            or not all(_texto(u) and u.startswith(_PREFIJOS) for u in urls)):
        return None
    servidor: dict = {"urls": list(urls)}
    for campo in ("username", "credential"):
        if campo in crudo:
            if not _texto(crudo[campo]):
                return None
            servidor[campo] = crudo[campo]
    return servidor


def _servidores(respuesta: object) -> list[dict] | None:
    """Lo que contesta Cloudflare (una lista de servidores, o uno solo en la API vieja) validado; None si algo falla."""
    crudo = respuesta.get("iceServers") if isinstance(respuesta, dict) else None
    if isinstance(crudo, dict):
        crudo = [crudo]
    if not isinstance(crudo, list) or not 0 < len(crudo) <= _MAX_SERVIDORES:
        return None
    servidores = [_servidor(s) for s in crudo]
    return None if None in servidores else servidores


class Turn:
    def __init__(self, clave_id: str | None, token: str | None, base: str = BASE,
                 reloj: Callable[[], float] = time.monotonic, contador: ContadorTurn | None = None):
        self._contador = contador       # con el tope del mes alcanzado no se dan más credenciales TURN
        self._corte_avisado = False     # el aviso del tope ya salió en este corte (vuelve a salir si se agota otra vez)
        self._clave_id = clave_id
        self._token = token
        self._base = base.rstrip("/")
        self._reloj = reloj
        self._sesion: aiohttp.ClientSession | None = None
        self._cache: dict[int, tuple[float, list[dict]]] = {}     # cuenta -> (hasta cuándo vale, servidores)
        self._candados: dict[int, asyncio.Lock] = {}              # uno por cuenta: pedidos a la vez de una cuenta hacen una llamada
        self._pedidos = TopePorHora(PEDIDOS_POR_HORA, reloj)

    async def ice_servers(self, cuenta_id: int) -> list[dict]:
        """Los `iceServers` para la web y la PC de esa cuenta: con TURN si se puede, y si no solo STUN."""
        sin_turn = [{"urls": [STUN]}]
        if not self._clave_id or not self._token:
            return sin_turn
        if self._contador is not None and self._contador.agotado():
            if not self._corte_avisado:
                _log.warning("se alcanzó el tope de TURN del mes: el audio directo usa solo STUN hasta el mes que viene")
                self._corte_avisado = True
            return sin_turn
        self._corte_avisado = False
        async with self._candados.setdefault(cuenta_id, asyncio.Lock()):
            guardado = self._cache.get(cuenta_id)
            if guardado is not None and self._reloj() < guardado[0]:
                return guardado[1]
            if not self._pedidos.disponible(cuenta_id):
                # tope de la hora: sin llamar y sin recordarlo, así vuelve a poder apenas se libera un lugar
                _log.warning("la cuenta %d pidió demasiadas credenciales TURN en una hora: recibe solo STUN", cuenta_id)
                return sin_turn
            self._pedidos.contar(cuenta_id)
            servidores = await self._pedir(cuenta_id)
            if servidores is None:
                self._cache[cuenta_id] = (self._reloj() + REINTENTO, sin_turn)
                return sin_turn
            self._cache[cuenta_id] = (self._reloj() + CACHE, servidores)
            return servidores

    async def _pedir(self, cuenta_id: int) -> list[dict] | None:
        if self._sesion is None:
            self._sesion = aiohttp.ClientSession(timeout=_PLAZO)
        url = f"{self._base}/v1/turn/keys/{self._clave_id}/credentials/generate-ice-servers"
        cuerpo = {"ttl": TTL, "customIdentifier": str(cuenta_id)}
        try:
            async with self._sesion.post(url, json=cuerpo, headers={"Authorization": f"Bearer {self._token}"}) as r:
                if r.status >= 300:
                    _log.warning("Cloudflare TURN contestó %d: el audio directo usa solo STUN", r.status)
                    return None
                servidores = _servidores(await r.json(content_type=None))
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            # solo el tipo del error: el texto podría traer la URL o algo del pedido
            _log.warning("no se pudo pedir credenciales a Cloudflare TURN (%s): el audio directo usa solo STUN",
                         type(e).__name__)
            return None
        if servidores is None:
            _log.warning("Cloudflare TURN contestó algo que no se entiende: el audio directo usa solo STUN")
        return servidores

    async def cerrar(self) -> None:
        if self._sesion is not None:
            await self._sesion.close()
            self._sesion = None


TURN = web.AppKey("turn", Turn)         # el `Turn` del sitio, en la aplicación (los tests lo reemplazan por uno falso)
