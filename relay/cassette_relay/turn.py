"""Los `iceServers` para el audio directo por WebRTC: STUN siempre y, si el sitio tiene la clave de Cloudflare TURN
(`CF_TURN_KEY_ID` y `CF_TURN_KEY_SECRET`), credenciales TURN temporales (48 h, el máximo) generadas con su API, una tanda por
cuenta (`customIdentifier` es el id de la cuenta), con caché por cuenta y un tope de pedidos nuevos por hora y por cuenta.

El secreto de la clave TURN (el que Cloudflare muestra una sola vez al crearla) no sale de acá: no va a la web, a la PC ni a ningún log (tampoco el texto de un error de la red, que
podría traerlo). Si Cloudflare no contesta, se cae a solo STUN con un warning y se vuelve a probar a los 60 s.

Los invitados (gente sin cuenta con un link de invitación) no comparten ese juego: `ice_servers_invitado` les pide a
Cloudflare credenciales propias que viven lo que le queda a la invitación (48 h si no vence; `customIdentifier`
`inv-<id>`), solo con URLs `turn:`/`turns:`, y anota sus usuarios. Se reusan por invitación hasta 24 h o hasta que vencen
(caché propia): así el `GET /api/webrtc/ice`, el `POST /api/webrtc` y los reintentos de la web no agotan el tope de
pedidos por hora. Nunca viven menos que la escucha: Cloudflare pide credenciales vigentes para renovar el relevo.
`revocar_invitacion` borra esa caché y las revoca cuando la invitación se corta o vence."""
import asyncio
import logging
import math
import time
import urllib.parse
from collections.abc import Callable

import aiohttp
from aiohttp import web

from .contador_turn import ContadorTurn
from .emisoras_nuevas import TopePorHora

_log = logging.getLogger("cassette_relay.turn")

STUN = "stun:stun.cloudflare.com:3478"
BASE = "https://rtc.live.cloudflare.com"
# s de validez de las credenciales que pide el sitio: el máximo de Cloudflare. El relevo TURN se renueva cada pocos minutos
# y cada renovación pide credenciales vigentes: al vencer, el audio por TURN se corta (visto el 10/12/2026 con 900 s).
TTL = 48 * 3600
CACHE = 24 * 3600            # s que el sitio reusa las que ya tiene: a cualquier escucha le quedan al menos 24 h
REINTENTO = 60               # s que se espera para volver a pedirlas después de un fallo
PEDIDOS_POR_HORA = 20        # pedidos nuevos a Cloudflare por hora y por cuenta; pasado esto, esa cuenta recibe solo STUN
# s de validez de las credenciales de un invitado de una invitación vieja sin vencimiento; las demás viven lo que le
# queda a la invitación (al menos TTL_MINIMO, a lo sumo esto). Se revocan al cortarla.
TTL_INVITADO = TTL
TTL_MINIMO = 60
CACHE_INVITADO = CACHE       # s que se reusan las de una invitación (o hasta que vencen, si es antes)
_PLAZO = aiohttp.ClientTimeout(total=5)
_PREFIJOS = ("stun:", "turn:", "turns:")
_PREFIJOS_TURN = ("turn:", "turns:")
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


def _solo_turn(servidores: list[dict]) -> list[dict]:
    """Los servidores sin sus URLs `stun:`, y sin los que se quedan sin URLs o sin credenciales (un TURN sin ellas no sirve)."""
    solos = []
    for s in servidores:
        urls = [u for u in s["urls"] if u.startswith(_PREFIJOS_TURN)]
        if urls and "username" in s and "credential" in s:
            solos.append({**s, "urls": urls})
    return solos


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
        self._pedidos = TopePorHora(PEDIDOS_POR_HORA, reloj)     # por cuenta (id) y por invitación (`inv-<id>`)
        self._cache_invitados: dict[int, tuple[float, list[dict]]] = {}   # invitación -> (hasta cuándo se reusan, servidores)
        self._candados_invitados: dict[int, asyncio.Lock] = {}     # uno por invitación: a la vez, una sola llamada
        self._entregadas: dict[int, set[str]] = {}     # invitación -> usuarios de TURN que se le dieron (para revocarlos)
        self._cortes: dict[int, int] = {}              # invitación -> veces que se revocó (para pedidos que quedaron en el aire)

    def _tope_alcanzado(self) -> bool:
        """El tope de TURN del mes: se avisa una sola vez por corte (vuelve a avisar si se agota otra vez)."""
        if self._contador is not None and self._contador.agotado():
            if not self._corte_avisado:
                _log.warning("se alcanzó el tope de TURN del mes: no se dan credenciales TURN hasta el mes que viene")
                self._corte_avisado = True
            return True
        self._corte_avisado = False
        return False

    async def ice_servers(self, cuenta_id: int) -> list[dict]:
        """Los `iceServers` para la web y la PC de esa cuenta: con TURN si se puede, y si no solo STUN."""
        sin_turn = [{"urls": [STUN]}]
        if not self._clave_id or not self._token:
            return sin_turn
        if self._tope_alcanzado():
            return sin_turn
        async with self._candados.setdefault(cuenta_id, asyncio.Lock()):
            guardado = self._cache.get(cuenta_id)
            if guardado is not None and self._reloj() < guardado[0]:
                return guardado[1]
            if not self._pedidos.disponible(cuenta_id):
                # tope de la hora: sin llamar y sin recordarlo, así vuelve a poder apenas se libera un lugar
                _log.warning("la cuenta %d pidió demasiadas credenciales TURN en una hora: recibe solo STUN", cuenta_id)
                return sin_turn
            self._pedidos.contar(cuenta_id)
            servidores = await self._pedir(TTL, str(cuenta_id), "el audio directo usa solo STUN")
            if servidores is None:
                self._cache[cuenta_id] = (self._reloj() + REINTENTO, sin_turn)
                return sin_turn
            self._cache[cuenta_id] = (self._reloj() + CACHE, servidores)
            return servidores

    async def ice_servers_invitado(self, invitacion_id: int, restante: float | None = None) -> list[dict] | None:
        """Credenciales TURN propias para un invitado, o None si no se pueden dar. `restante` son los s que le quedan a la
        invitación (None: una vieja sin vencimiento); las credenciales viven eso (entre `TTL_MINIMO` y `TTL_INVITADO`) y se reusan
        `CACHE_INVITADO` s por invitación o hasta que vencen, si es antes; devuelve solo URLs `turn:`/`turns:`: nunca cae
        a STUN. Es None sin TURN configurado, con el tope del mes alcanzado, con el tope de pedidos por hora de esa
        invitación alcanzado (lo reusado no lo gasta), o si Cloudflare falla (un fallo no se guarda)."""
        if not self._clave_id or not self._token or self._tope_alcanzado():
            return None
        clave = f"inv-{invitacion_id}"
        cortes = self._cortes.get(invitacion_id, 0)        # antes de esperar el candado: un corte mientras tanto vale
        async with self._candados_invitados.setdefault(invitacion_id, asyncio.Lock()):
            if self._cortes.get(invitacion_id, 0) != cortes:
                return None                                 # se cortó mientras esperaba: ya no hay a quién dárselas
            guardado = self._cache_invitados.get(invitacion_id)
            if guardado is not None and self._reloj() < guardado[0]:
                return [dict(s) for s in guardado[1]]
            if not self._pedidos.disponible(clave):
                _log.warning("la invitación %d pidió demasiadas credenciales TURN en una hora: no recibe más", invitacion_id)
                return None
            self._pedidos.contar(clave)
            ttl = TTL_INVITADO if restante is None else max(TTL_MINIMO, min(TTL_INVITADO, math.ceil(restante)))
            servidores = await self._pedir(ttl, clave, "no se le dan credenciales al invitado")
            propios = [] if servidores is None else _solo_turn(servidores)
            if servidores is not None and not propios:
                _log.warning("Cloudflare TURN no dio ningún servidor TURN: no se le dan credenciales al invitado")
            usuarios = {s["username"] for s in propios}
            if self._cortes.get(invitacion_id, 0) != cortes:
                # la invitación se cortó con este pedido en el aire: lo recién entregado no sirve para nada
                await asyncio.gather(*(self._revocar(u) for u in usuarios))
                return None
            if not propios:
                return None
            self._entregadas.setdefault(invitacion_id, set()).update(usuarios)
            self._cache_invitados[invitacion_id] = (self._reloj() + min(CACHE_INVITADO, ttl), propios)
            return [dict(s) for s in propios]

    async def revocar_invitacion(self, invitacion_id: int) -> None:
        """Revoca las credenciales que se le dieron a la invitación, las olvida y borra su caché. Nunca lanza: si Cloudflare falla, se
        loguea el tipo del error y quedan vivas hasta vencer (como mucho, lo que le quedaba a la invitación o 48 h).

        La ruta es la de la documentación de Cloudflare Realtime TURN (`POST /v1/turn/keys/{clave}/credentials/{usuario}/
        revoke`, con el secreto de la clave como Bearer; contesta 204). Ojo: borrar la clave entera NO invalidó al
        instante credenciales ya dadas (comprobado el 07/12/2026), así que no es una forma de cortar."""
        self._cortes[invitacion_id] = self._cortes.get(invitacion_id, 0) + 1
        self._cache_invitados.pop(invitacion_id, None)
        usuarios = self._entregadas.pop(invitacion_id, set())
        if usuarios:
            await asyncio.gather(*(self._revocar(u) for u in usuarios))

    async def _revocar(self, usuario: str) -> None:
        if self._sesion is None:
            self._sesion = aiohttp.ClientSession(timeout=_PLAZO)
        url = (f"{self._base}/v1/turn/keys/{self._clave_id}/credentials/"
               f"{urllib.parse.quote(usuario, safe='')}/revoke")
        try:
            async with self._sesion.post(url, headers={"Authorization": f"Bearer {self._token}"}) as r:
                if r.status >= 300:
                    _log.warning("Cloudflare TURN contestó %d al revocar unas credenciales: vencen solas", r.status)
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            _log.warning("no se pudieron revocar unas credenciales de Cloudflare TURN (%s): vencen solas",
                         type(e).__name__)

    async def _pedir(self, ttl: int, identificador: str, consecuencia: str) -> list[dict] | None:
        """Pide credenciales a Cloudflare; `consecuencia` es lo que pasa si no hay (va al log de cada fallo)."""
        if self._sesion is None:
            self._sesion = aiohttp.ClientSession(timeout=_PLAZO)
        url = f"{self._base}/v1/turn/keys/{self._clave_id}/credentials/generate-ice-servers"
        cuerpo = {"ttl": ttl, "customIdentifier": identificador}
        try:
            async with self._sesion.post(url, json=cuerpo, headers={"Authorization": f"Bearer {self._token}"}) as r:
                if r.status >= 300:
                    _log.warning("Cloudflare TURN contestó %d: %s", r.status, consecuencia)
                    return None
                servidores = _servidores(await r.json(content_type=None))
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            # solo el tipo del error: el texto podría traer la URL o algo del pedido
            _log.warning("no se pudo pedir credenciales a Cloudflare TURN (%s): %s", type(e).__name__, consecuencia)
            return None
        if servidores is None:
            _log.warning("Cloudflare TURN contestó algo que no se entiende: %s", consecuencia)
        return servidores

    async def cerrar(self) -> None:
        if self._sesion is not None:
            await self._sesion.close()
            self._sesion = None


TURN = web.AppKey("turn", Turn)         # el `Turn` del sitio, en la aplicación (los tests lo reemplazan por uno falso)
