"""El lado de las PC: un receptor por cada PC conectada (su WebSocket de control, uno de audio por calidad y sus
oyentes) y la subida de logos (protocolo versión 2, docs/superpowers/specs/2026-11-19-puente-nube-design.md).

Cada PC entra con su propio token. Lo que sabe el sitio de la cadena y los logos lo guarda `cadenas` (otro módulo, que
se le inyecta): acá solo se atiende el protocolo."""
import asyncio
import itertools
import json
import logging
import time
import urllib.parse
from collections.abc import Callable
from typing import Protocol

from aiohttp import WSMsgType, web

from .almacen import Pc
from .config import CALIDADES, PROTOCOLO, Ajustes
from .cuentas import Cuentas
from .oyentes import Oyentes

_log = logging.getLogger("cassette_relay.receptores")

TIPOS_LOGO = ("image/png", "image/jpeg", "image/webp", "image/gif")
MAX_LOGO = 4 * 1024 * 1024
# control: la cadena entera va en un solo mensaje. Con unos 300 bytes por tema, entran del orden de 50 000 temas en
# total; la PC no manda una que pase de esto (avisa en su log)
_MAX_MENSAJE = 16 * 1024 * 1024
_MAX_AUDIO = 4 * 1024 * 1024         # audio: son trozos de MP3, chicos


class Cadenas(Protocol):
    """Lo que `Receptores` le pide a las cadenas guardadas por cuenta."""

    def versiones(self, cuenta_id: int) -> dict:
        """`{"cadena": versión guardada o None, "agendas": {emisora: versión}}`."""

    def nombres_de(self, cuenta_id: int) -> list[str]:
        """Las emisoras de la cadena guardada de la cuenta."""

    def icono_version(self, cuenta_id: int, nombre: str) -> str | None:
        """La versión del logo que ya se guardó para esa emisora."""

    async def poner_icono(self, cuenta_id: int, nombre: str, version: str, tipo: str, datos: bytes) -> bool:
        """Guarda el logo; False si no se pudo (la emisora ya no está en la cadena)."""

    async def publicar(self, cuenta_id: int, mensaje: dict) -> bool:
        """Guarda la cadena que mandó la PC; False si el mensaje no vale (no se toca nada)."""

    async def agenda(self, cuenta_id: int, mensaje: dict) -> bool:
        """Guarda la agenda de una emisora de la cadena; False si no vale o la emisora no está."""


def nombre_en_ruta(request: web.Request, prefijo: str) -> str:
    """El nombre de la emisora tal como vino en la ruta (url-encoded, puede tener `/` y `?` codificados)."""
    crudo = request.raw_path.split("?", 1)[0]
    return urllib.parse.unquote(crudo[len(prefijo):])


def _error(status: int, texto: str) -> web.Response:
    return web.json_response({"error": texto}, status=status)


def _token(request: web.Request) -> str:
    encabezado = request.headers.get("Authorization", "")
    return encabezado[len("Bearer "):] if encabezado.startswith("Bearer ") else ""


class _Control:
    """Una conexión de control: manda en orden lo que se le encola, sin trabar a quien lo encola."""

    def __init__(self, ws: web.WebSocketResponse, desde: float):
        self.ws = ws
        self.desde = desde
        self.saludo = False
        self.ultimo_seq = 0
        self._salida: asyncio.Queue = asyncio.Queue()
        self._envio = asyncio.create_task(self._enviar())

    def mandar(self, mensaje: dict) -> None:
        self._salida.put_nowait(mensaje)

    async def _enviar(self) -> None:
        while True:
            mensaje = await self._salida.get()
            try:
                await self.ws.send_str(json.dumps(mensaje, ensure_ascii=False))
            except (ConnectionError, RuntimeError):
                return

    async def cerrar(self) -> None:
        self._envio.cancel()
        await self.ws.close()


class Receptor:
    """Una PC: su control, su audio por calidad, el último estado que mandó y los oyentes que se le reparten."""

    def __init__(self, pc: Pc, ajustes: Ajustes, cuentas: Cuentas, cadenas: Cadenas,
                 reloj: Callable[[], float] = time.monotonic):
        self.pc = pc
        self.estado: dict | None = None
        self.conectado_desde = 0.0                   # cuándo abrió el control vigente (con `reloj`)
        self.desconectado_desde: float | None = None  # cuándo se cortó su último control (con `reloj`)
        self.oyentes = Oyentes(self._mandar_demanda, gracia=ajustes.gracia, cola_segundos=ajustes.cola_segundos)
        self._a = ajustes
        self._cuentas = cuentas
        self._cadenas = cadenas
        self._reloj = reloj
        self._control: _Control | None = None
        self._audios: dict[int, web.WebSocketResponse] = {}
        self._pedidos: dict[str, tuple[str, float]] = {}   # emisora → (versión pedida, cuándo)
        self._ordenes: dict[str, asyncio.Future] = {}
        self._ids = itertools.count(1)
        self._ultima_cadena: float | None = None     # cuándo se guardó la última cadena que mandó (con `reloj`)

    @property
    def en_linea(self) -> bool:
        return self._control is not None and self._control.saludo

    def oyentes_declarados(self) -> int:
        """Los oyentes que la PC dice tener en su último estado (0 si no lo dijo bien)."""
        cuantos = (self.estado or {}).get("oyentes")
        return cuantos if isinstance(cuantos, int) and not isinstance(cuantos, bool) else 0

    def visto_hace(self) -> int | None:
        """Segundos desde que se desconectó; None si está en línea o nunca se desconectó."""
        if self.en_linea or self.desconectado_desde is None:
            return None
        return int(self._reloj() - self.desconectado_desde)

    async def orden(self, tipo: str, **campos) -> tuple[int, dict]:
        if not self.en_linea:
            return 503, {"error": "la radio está fuera de línea"}
        ident = str(next(self._ids))
        futuro = asyncio.get_running_loop().create_future()
        self._ordenes[ident] = futuro
        self._control.mandar({"tipo": tipo, "id": ident, **campos})
        try:
            resultado = await asyncio.wait_for(futuro, self._a.espera_orden)
        except TimeoutError:
            _log.warning("la PC %d no contestó la orden %s a tiempo", self.pc.id, tipo)
            return 504, {"error": "la radio no contestó"}
        finally:
            self._ordenes.pop(ident, None)
        if resultado is None:
            return 503, {"error": "la radio se desconectó"}
        if resultado.get("ok") is True:
            return 200, {"ok": True}
        return 409, {"error": str(resultado.get("error") or "la radio no pudo hacerlo")[:200]}

    def _mandar_demanda(self, calidades: list[int]) -> None:
        if self.en_linea:
            _log.info("PC %d: calidades pedidas: %s", self.pc.id, calidades or "ninguna")
            self._control.mandar({"tipo": "demanda", "calidades": calidades})

    async def cerrar(self) -> None:
        """Cierra control y audios y corta a los oyentes (la PC se dio de baja o el sitio se apaga)."""
        self.oyentes.cortar_todos()
        control, self._control = self._control, None
        self._fallar_ordenes()
        if control is not None:
            await control.cerrar()
        for ws in list(self._audios.values()):
            await ws.close()

    def cortar_control(self) -> asyncio.Task | None:
        """Cierra el control (no el audio ni los oyentes): la PC vuelve a entrar sola y su bienvenida la pone al día."""
        control = self._control
        if control is None:
            return None
        return asyncio.get_running_loop().create_task(control.cerrar())

    def conectado_por_ultima_vez(self) -> float | None:
        """Ahora si está en línea; si no, cuándo se cortó su último control; None si nunca tuvo uno (con `reloj`)."""
        return self._reloj() if self.en_linea else self.desconectado_desde

    def pedido_de_icono_hecho(self, nombre: str) -> None:
        self._pedidos.pop(nombre, None)

    # --- control ---

    async def atender_control(self, ws: web.WebSocketResponse) -> None:
        conexion = _Control(ws, self._reloj())
        viejo, self._control = self._control, conexion
        self.conectado_desde = conexion.desde
        if viejo is not None:
            _log.info("PC %d: abrió otro control, se cierra el anterior", self.pc.id)
            self._fallar_ordenes()
            asyncio.create_task(viejo.cerrar())
        try:
            async for mensaje in ws:
                if mensaje.type == WSMsgType.TEXT:
                    await self._mensaje(conexion, mensaje.data)
                elif mensaje.type == WSMsgType.BINARY:
                    _log.warning("PC %d: datos binarios por el control; se ignoran", self.pc.id)
        finally:
            conexion._envio.cancel()
            if self._control is conexion:
                if conexion.saludo:
                    _log.info("PC %d: se desconectó", self.pc.id)
                self._control = None
                self.desconectado_desde = self._reloj()
                self._fallar_ordenes()

    def _fallar_ordenes(self) -> None:
        for futuro in self._ordenes.values():
            if not futuro.done():
                futuro.set_result(None)

    async def _mensaje(self, conexion: _Control, crudo: str) -> None:
        try:
            mensaje = json.loads(crudo)
            tipo = mensaje["tipo"]
        except (ValueError, TypeError, KeyError):
            _log.warning("PC %d: mensaje que no se entiende; se ignora", self.pc.id)
            return
        if tipo == "hola":
            await self._hola(conexion, mensaje)
            return
        if not conexion.saludo:
            _log.warning("PC %d: mensaje %r antes del hola; se ignora", self.pc.id, str(tipo)[:40])
            return
        if tipo == "estado":
            self._estado_nuevo(conexion, mensaje)
        elif tipo == "resultado":
            futuro = self._ordenes.get(str(mensaje.get("id")))
            if futuro is not None and not futuro.done():
                futuro.set_result(mensaje)
        elif tipo in ("cadena", "agenda"):
            await self._publicacion(conexion, tipo, mensaje)
        elif tipo == "latido":
            pass
        else:
            _log.warning("PC %d: tipo de mensaje desconocido %r; se ignora", self.pc.id, str(tipo)[:40])

    async def _publicacion(self, conexion: _Control, tipo: str, mensaje: dict) -> None:
        """`cadena` o `agenda` de la PC. Solo vale la de una PC que publica; lo que no sirve se ignora con un aviso,
        sin cortar la conexión (la PC puede estar equivocada, pero el resto de lo que dice sigue valiendo).

        Se corta el control (la PC reconecta con su espera y la bienvenida le dice lo que el sitio tiene de verdad) si
        no se pudo guardar, o si manda cadenas más seguido que `entre_cadenas` (cada una cuesta reescribir la base)."""
        if not self.pc.publica:
            _log.warning("PC %d: manda %s pero no publica; se ignora", self.pc.id, tipo)
            return
        if (tipo == "cadena" and self._ultima_cadena is not None
                and self._reloj() - self._ultima_cadena < self._a.entre_cadenas):
            _log.warning("PC %d: manda cadenas cada menos de %g s; se corta el control", self.pc.id,
                         self._a.entre_cadenas)
            await conexion.cerrar()
            return
        guardar = self._cadenas.publicar if tipo == "cadena" else self._cadenas.agenda
        try:
            guardado = await guardar(self.pc.cuenta_id, mensaje)
        except Exception:
            _log.exception("PC %d: no se pudo guardar la %s; se corta el control para que reconecte y se ponga al día",
                           self.pc.id, tipo)
            await conexion.cerrar()
            return
        if not guardado:
            _log.warning("PC %d: %s inválida (o de algo que ya no está); se ignora", self.pc.id, tipo)
        elif tipo == "cadena":
            self._ultima_cadena = self._reloj()

    async def _hola(self, conexion: _Control, mensaje: dict) -> None:
        if mensaje.get("protocolo") != PROTOCOLO:
            _log.error("PC %d: habla otro protocolo (%r); se corta", self.pc.id, str(mensaje.get("protocolo"))[:20])
            await conexion.ws.close()
            return
        cuenta = self._cuentas.cuenta(self.pc.cuenta_id)
        if cuenta is None:                                    # la cuenta se borró justo ahora
            await conexion.ws.close()
            return
        conexion.saludo = True
        self._pedidos.clear()                  # lo que estaba pedido se vuelve a pedir con el próximo estado
        _log.info("PC %d: se conectó", self.pc.id)
        versiones = self._cadenas.versiones(self.pc.cuenta_id)
        conexion.mandar({"tipo": "bienvenida", "usuario": cuenta.usuario, "publica": self.pc.publica,
                         "hora": time.time(), "cadena": versiones["cadena"], "agendas": versiones["agendas"]})
        conexion.mandar({"tipo": "demanda", "calidades": self.oyentes.pedidas()})

    def _estado_nuevo(self, conexion: _Control, mensaje: dict) -> None:
        seq = mensaje.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool) or seq <= conexion.ultimo_seq:
            return
        conexion.ultimo_seq = seq
        self.estado = {k: v for k, v in mensaje.items() if k not in ("tipo", "seq")}
        if self.pc.publica:
            self._pedir_iconos(conexion, mensaje.get("iconos"))

    def _pedir_iconos(self, conexion: _Control, iconos: object) -> None:
        """Pide los logos que el sitio todavía no tiene (de las emisoras de la cadena), cada uno una vez hasta que
        venza el pedido."""
        if not isinstance(iconos, dict):
            return
        cuenta_id = self.pc.cuenta_id
        nombres = set(self._cadenas.nombres_de(cuenta_id))
        ahora = self._reloj()
        for nombre, version in iconos.items():
            if nombre not in nombres or self._cadenas.icono_version(cuenta_id, nombre) == version:
                continue
            pedido = self._pedidos.get(nombre)
            if pedido is not None and pedido[0] == version and ahora - pedido[1] < self._a.vence_logo:
                continue
            self._pedidos[nombre] = (version, ahora)
            conexion.mandar({"tipo": "pedir_icono", "estacion": nombre})

    # --- audio ---

    async def atender_audio(self, ws: web.WebSocketResponse, kbps: int) -> None:
        viejo, self._audios[kbps] = self._audios.get(kbps), ws
        if viejo is not None:
            asyncio.create_task(viejo.close())
        _log.info("PC %d: audio de %d kbps, empezó a subir", self.pc.id, kbps)
        try:
            async for mensaje in ws:
                if mensaje.type == WSMsgType.BINARY:
                    self.oyentes.repartir(kbps, mensaje.data)
        finally:
            if self._audios.get(kbps) is ws:
                del self._audios[kbps]
            _log.info("PC %d: audio de %d kbps, dejó de subir", self.pc.id, kbps)


class Receptores:
    def __init__(self, ajustes: Ajustes, cuentas: Cuentas, cadenas: Cadenas,
                 reloj: Callable[[], float] = time.monotonic):
        self._a = ajustes
        self._cuentas = cuentas
        self._cadenas = cadenas
        self._reloj = reloj
        self._por_pc: dict[int, Receptor] = {}
        self._cierres: set[asyncio.Task] = set()
        cuentas.escuchar_bajas(self._bajas)
        cuentas.escuchar_publica(self._publica_nueva)
        cuentas.consultar_conexiones(self._conectada)

    # --- consultas ---

    def de_cuenta(self, cuenta_id: int) -> list[Receptor]:
        return [r for r in self._por_pc.values() if r.pc.cuenta_id == cuenta_id]

    def en_orden(self, cuenta_id: int) -> list[Receptor]:
        """Los receptores de la cuenta con el control en línea, del más al menos indicado para hablarle: primero uno
        con oyentes de la web (eso el sitio lo sabe en el acto), después uno que dice tener oyentes en su último
        estado (pueden ser de la LAN o de hace un rato) y, a igualdad, el último que se conectó."""
        en_linea = [r for r in self.de_cuenta(cuenta_id) if r.en_linea]
        return sorted(en_linea, reverse=True,
                      key=lambda r: (r.oyentes.hay_alguno(), r.oyentes_declarados() > 0, r.conectado_desde))

    def elegido(self, cuenta_id: int) -> Receptor | None:
        """El receptor al que se le habla por la cuenta: el primero de `en_orden`."""
        en_orden = self.en_orden(cuenta_id)
        return en_orden[0] if en_orden else None

    async def cerrar(self) -> None:
        receptores = list(self._por_pc.values())
        self._por_pc.clear()
        for r in receptores:
            await r.cerrar()
        if self._cierres:
            await asyncio.gather(*self._cierres, return_exceptions=True)

    def _bajas(self, ids: set[int]) -> None:
        """Una PC que ya no vale: se le cierra todo y se olvida."""
        for pc_id in ids:
            receptor = self._por_pc.pop(pc_id, None)
            if receptor is not None:
                _log.info("PC %d dada de baja: se corta", pc_id)
                self._seguir(asyncio.get_running_loop().create_task(receptor.cerrar()))

    def _publica_nueva(self, pc: Pc) -> None:
        """La PC pasó a publicar (se desasoció la que publicaba): se le corta el control para que reconecte y su
        bienvenida le diga que publica."""
        receptor = self._por_pc.get(pc.id)
        if receptor is None:
            return
        receptor.pc = pc
        self._seguir(receptor.cortar_control())

    def _conectada(self, pc_id: int) -> float | None:
        receptor = self._por_pc.get(pc_id)
        return receptor.conectado_por_ultima_vez() if receptor is not None else None

    def _seguir(self, tarea: asyncio.Task | None) -> None:
        """Guarda la tarea hasta que termine (el loop solo tiene referencias débiles) y `cerrar` la espera."""
        if tarea is not None:
            self._cierres.add(tarea)
            tarea.add_done_callback(self._cierres.discard)

    def _receptor(self, pc: Pc) -> Receptor:
        receptor = self._por_pc.get(pc.id)
        if receptor is None:
            receptor = self._por_pc[pc.id] = Receptor(pc, self._a, self._cuentas, self._cadenas, self._reloj)
        return receptor

    # --- control ---

    async def control(self, request: web.Request) -> web.StreamResponse:
        pc = self._cuentas.pc_de_token(_token(request))
        if pc is None:
            _log.warning("conexión de control rechazada: token desconocido")
            return _error(401, "clave incorrecta")
        ws = web.WebSocketResponse(heartbeat=self._a.ping, max_msg_size=_MAX_MENSAJE)
        await ws.prepare(request)
        if self._cuentas.pc_de_token(_token(request)) is None:     # la dieron de baja mientras se abría
            await ws.close()
            return ws
        await self._receptor(pc).atender_control(ws)
        return ws

    # --- audio ---

    async def audio(self, request: web.Request) -> web.StreamResponse:
        pc = self._cuentas.pc_de_token(_token(request))
        if pc is None:
            _log.warning("conexión de audio rechazada: token desconocido")
            return _error(401, "clave incorrecta")
        ws = web.WebSocketResponse(heartbeat=self._a.ping, max_msg_size=_MAX_AUDIO)
        await ws.prepare(request)
        try:
            kbps = int(request.query.get("calidad", ""))
        except ValueError:
            kbps = 0
        if kbps not in CALIDADES:
            await ws.close(code=1008, message=b"calidad desconocida")
            return ws
        if self._cuentas.pc_de_token(_token(request)) is None:
            await ws.close()
            return ws
        await self._receptor(pc).atender_audio(ws, kbps)
        return ws

    # --- logos ---

    async def subir_icono(self, request: web.Request) -> web.Response:
        pc = self._cuentas.pc_de_token(_token(request))
        if pc is None:
            _log.warning("subida de logo rechazada: token desconocido")
            return _error(401, "clave incorrecta")
        if not pc.publica:
            return _error(403, "esta PC no publica la cadena")
        nombre = nombre_en_ruta(request, "/casa/icono/")
        if nombre not in self._cadenas.nombres_de(pc.cuenta_id):
            return _error(400, "esa emisora no está en la cadena")
        if request.content_type not in TIPOS_LOGO:
            return _error(415, "tipo de imagen no permitido")
        if (request.content_length or 0) > MAX_LOGO:
            return _error(413, "logo demasiado grande")
        datos = await request.read()
        if len(datos) > MAX_LOGO:
            return _error(413, "logo demasiado grande")
        if not datos:
            return _error(400, "logo vacío")
        version = request.query.get("v", "")
        if not await self._cadenas.poner_icono(pc.cuenta_id, nombre, version, request.content_type, datos):
            return _error(409, "no se pudo guardar el logo")
        receptor = self._por_pc.get(pc.id)
        if receptor is not None:
            receptor.pedido_de_icono_hecho(nombre)
        return web.Response(status=204)

