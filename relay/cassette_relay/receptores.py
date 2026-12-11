"""El lado de las PC: un receptor por cada PC conectada (su WebSocket de control, uno de audio por calidad y sus
oyentes) y la subida de logos (protocolo versión 3, docs/superpowers/specs/2026-11-19-puente-nube-design.md).

Cada PC entra con su propio token. Lo que sabe el sitio de la cadena y los logos lo guarda `cadenas` (otro módulo, que
se le inyecta): acá solo se atiende el protocolo.

Crear emisoras desde la web (dos mensajes nuevos; un sitio o una PC viejos los ignoran, sigue siendo el protocolo 3):

- `origenes {carpetas: [{id, nombre}], voces: [{alias, idioma}]}`, de la PC **que publica**: qué carpetas de su música y
  qué voces se pueden usar. Nunca rutas (el id es un hash que solo la PC sabe volver a buscar). Se guarda en memoria, por
  receptor; si no cumple la forma (topes de 300 y 100, ids de 16 hex, nombres de hasta 200) se descarta entero, y se olvida
  cuando la PC se desconecta. Lo sirve `GET /api/origenes` (ver `emisoras_nuevas.py`).
- `crear_emisora {id, nombre, spotify: <id>}` o `{id, nombre, carpeta: <id>, voz?, idioma?}`, del sitio a la PC que publica
  de la cuenta (nunca al receptor elegido): sale de `POST /api/emisoras`, ya validado y con el tope de 10 por hora. La PC
  vuelve a validar todo y contesta enseguida `resultado {ok}` («aceptada», se crea en segundo plano) o `{ok: false, error}`
  con un texto fijo; el resultado final llega por el `aviso` de su estado.

Agenda compartida (protocolo 4): el sitio es el árbitro de la agenda de cada emisora publicada. Las PC no mandan la agenda
entera (solo se acepta si el sitio no tiene una: migración y emisoras nuevas) sino **operaciones**:
`operacion {id, op, usuario, emisora, ...}` con `op` en `pedido_encolado {tema, inicio}`, `pedido_sacado {id}`,
`pedido_empezo {id, inicio}` y `saltar {en}` (ver `agenda_compartida.py`), de la PC dueña o de una sintonizada en esa
emisora; contesta `operacion_hecha {id, ok, error?, pedido?}`. El sitio aplica la operación, guarda la agenda y la reparte
a todos: `agenda_ajena` a los oyentes y `agenda_propia {emisora, agenda}` a la PC que publica de la dueña. Al conectar,
la `bienvenida` de la PC que publica trae además `agendas_propias {emisora: agenda completa con su versión}` (Spotify y MP3).
`saltar` también vale en las emisoras MP3 (sin pedidos) y, de un oyente que no es el dueño, solo para cortar un pedido
suyo que está sonando.

Voces compartidas (protocolo 4): cada corte del DJ de una emisora publicada (con `dj` en su catálogo) tiene una sola voz,
que fabrica el primero que la reserva y oyen todos (ver `voces.py`; sin almacenamiento el sitio contesta `sin_voces` a
todo). Hora del sitio en todos los instantes. Los pedidos de voces (los seis de abajo) cuentan en un tope por minuto
aparte del de las operaciones de la agenda, con el mismo límite (`max_operaciones_minuto`); los de más se contestan
`muchas` (los que no tienen respuesta, se ignoran). Todo lo que se contesta lleva el `id` del pedido.

- `reservar_corte {id, usuario, emisora, corte: {id (16 hex), inicio_tema, extra?}}`, de quien está sintonizado en esa
  emisora o es su dueño (`extra: true`, el corte de `cassette dj ahora`, solo del dueño). Contesta `corte_reservado {id,
  ok: true, recientes, vence}` al primero, y `{id, ok: false, estado}` con `estado` en `ocupado` (más `hasta`), `lista`,
  `cortado`, `tarde`, `limite` (60 reservas por hora por cuenta, de cualquier emisora) y, por no valer, `invalido`,
  `no_existe`, `no_sintonizado`, `solo_dueno`, `sin_dj` (la emisora no tiene DJ), `muchas` y `sin_voces`. Si la misma PC
  vuelve a pedir el mismo corte con la reserva viva, se le contesta lo mismo (mismo `vence`; la reserva no se extiende).
  Una reserva vale hasta `vence`: la PC tiene que entregar la voz antes de `vence` **y** antes de su `inicio_voz` (pasado
  `vence` el sitio ya no la acepta, aunque falte para la voz).
- `subir_voz {id, usuario, emisora, corte, tamano}`, de la PC que tiene la reserva: contesta `voz_subida {id, ok: true,
  subida: {url, encabezados}}` (un PUT con esos encabezados, `Content-Length` y `Content-Type` firmados; el link vale
  60 s, como mucho 3 por reserva) o `{id, ok: false, estado}` con `vencida` (no tiene una reserva viva de ese corte),
  `invalida` (el tamaño no está entre 1 y 512 KB, o lo demás no vale), `cortado`, `muchas` y `sin_voces`.
- `voz_lista {id, usuario, emisora, corte, inicio_voz, duracion, usados}`, cuando ya subió el clip: el sitio lo verifica
  y contesta `voz_registrada {id, ok, estado}` con `estado` en `ok` (también si ya estaba registrada por esa PC),
  `no_llego` (todavía no se ve el clip, o no se pudo preguntar: se puede reintentar), `vencida`, `invalida`, `tope` (se
  agotaron las 3 verificaciones), `muchas` y `sin_voces`. Si es nueva, el sitio reparte `voz {usuario, emisora, corte,
  inicio_tema, inicio_voz, duracion, destino, url}` a las demás PC sintonizadas y a las del dueño.
- `pedir_voces {id, usuario, emisora}`, de quien está sintonizado en esa emisora o es su dueño: contesta `voces {id, ok:
  true, estado: "ok", voces: [...]}` con las voces vigentes (como las de la respuesta `emisora`, cada una con su link) o
  `{id, ok: false, estado}` con `invalido`, `no_existe`, `no_sintonizado`, `muchas` y `sin_voces`. El dueño las pide al
  sintonizar una emisora propia, al reconectar y cuando su agenda vuelve a coincidir con la del sitio.
- `soltar_corte {usuario, emisora, corte}`, sin respuesta: la PC desiste de ese corte; se borra su reserva y lo que haya
  subido. El sitio suelta solo todas las reservas de una PC cuando se desconecta, y las de una emisora cuando la PC
  deja de estar sintonizada en ella.

Consumo de TURN (20wa): la PC manda `turn_bytes {bytes}` una vez por minuto, solo si es mayor que 0, con los bytes que
mandó en ese rato por pares de WebRTC que pasan por el TURN de Cloudflare. Un entero de 0 a 100 000 000; lo que no cumple se
ignora. El sitio los suma por mes (`contador_turn.py`) y al llegar al tope deja de dar credenciales TURN. Es el protocolo 5.

La respuesta `emisora` suma `"voces"`: las vigentes, con los mismos campos que `voz` menos los de la emisora.

Audio directo por WebRTC (ntqx): `webrtc {id, sdp, ice_servers}`, del sitio al receptor que pidió la web (sale de
`POST /api/webrtc`, con el SDP de la oferta y los `iceServers` que armó `turn.py`). La PC contesta `resultado {ok, sdp}` con
la respuesta ya con sus candidatos, o `{ok: false, error}`; se espera `espera_webrtc` s (la negociación tarda más que una
orden común). El SDP no se loguea. La PC anuncia `webrtc: true` en su estado cuando puede (solo `true` vale)."""
import asyncio
import collections
import contextvars
import itertools
import json
import logging
import math
import re
import time
import urllib.parse
from collections.abc import Callable
from typing import Protocol

from aiohttp import WSMsgType, web

from .agenda_compartida import destino_en, validar_operacion
from .almacen import Pc
from .config import CALIDADES, PROTOCOLO, Ajustes
from .cuentas import Cuentas
from .emisoras_nuevas import origenes_validos, sdp_valido
from .oyentes import Oyentes
from .piezas import Piezas
from .presencia import directorio, escuchando, sintonia_de, sintonia_valida, version
from .voces import Voces

_log = logging.getLogger("cassette_relay.receptores")

TIPOS_LOGO = ("image/png", "image/jpeg", "image/webp", "image/gif")
MAX_LOGO = 4 * 1024 * 1024
MAX_INVITADOS_ESTADO = 10            # invitaciones distintas que la PC puede declarar en su estado
# control: la cadena entera va en un solo mensaje. Con unos 300 bytes por tema, entran del orden de 50 000 temas en
# total; la PC no manda una que pase de esto (avisa en su log)
_MAX_MENSAJE = 16 * 1024 * 1024
_MAX_AUDIO = 4 * 1024 * 1024         # audio: son trozos de MP3, chicos
_MAX_DESFASE = 86400                 # s: un desfase de reloj de un día o más no es creíble
_MAX_ID = 40
_MAX_CONSULTA = 100                  # ids por `consultar_piezas`
_MAX_PEDIDO = 5                      # ids por `pedir_piezas`
_MAX_PIEZA = 50_000_000              # bytes por pieza (`piezas.MAX_BYTES`)
_RESPUESTA_PIEZAS = {"consultar_piezas": "piezas_estado", "reservar_pieza": "reserva", "pieza_subida": "pieza_verificada",
                     "pedir_piezas": "piezas"}
_MAX_NOMBRE = 100
_ANTICIPO_CORTE = 3600.0             # s: cuánto antes del corte se puede reservar
_MAX_DURACION_VOZ = 120.0            # s: lo más que dura el clip de una voz
_MAX_TURN_BYTES = 100_000_000       # lo más que una PC puede informar por TURN en un informe (uno por minuto)
_MAX_USADOS = 20                     # ingredientes que dice haber usado la voz
_MAX_USADO = 40                      # caracteres de cada uno
_CORTE_ID = re.compile(r"[0-9a-f]{16}")
DURACION_AVISO = 120                 # s: cuánto dura el aviso de falla de la PC (igual que `radio.DURACION_AVISO` en la PC)
_MAX_AVISO = 200                     # caracteres del texto del aviso de la PC que se muestra en la web
_VENTANA = 60.0                      # s de la ventana del tope de `pedir_emisora`
_MUCHOS_PEDIDOS = "demasiados pedidos: probá en un minuto"
_HORA = 3600.0                       # s de la ventana del tope en bytes de las respuestas a `pedir_emisora`
_MUCHOS_BYTES = "demasiados pedidos de emisoras: probá en un rato"
_ENCABEZADO_WS = 6                   # bytes que se suman por mensaje al contar lo que sale por un WebSocket
# la PC que está publicando (para no devolverle a ella lo que acaba de mandar): lo pone `_publicacion` mientras guarda
_ORIGEN: contextvars.ContextVar[int | None] = contextvars.ContextVar("origen_de_publicacion", default=None)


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
        """Guarda la agenda entera de una emisora de la cadena si el sitio no tiene una; False si no vale, si la emisora
        no está o si ya tiene."""

    async def operar(self, cuenta_dueno: int, nombre: str, op: dict, de: str, es_dueno: bool) -> dict | str:
        """Aplica una operación sobre la agenda de la emisora: la agenda guardada o el motivo del rechazo."""

    def emisoras_de(self, cuenta_id: int) -> list:
        """Las emisoras guardadas de la cuenta, en orden (`EmisoraGuardada`)."""

    def catalogo_de(self, cuenta_id: int, nombre: str) -> dict | None:
        """`{"dj", "temas"}` de esa emisora; None si no está."""

    def agenda_de(self, cuenta_id: int, nombre: str) -> dict | None:
        """`{"version", "corrimiento", "pedidos"}` de su última agenda; None si no tiene."""

    def tipo_de(self, cuenta_id: int, nombre: str) -> str | None:
        """`"spotify"` o `"mp3"`; None si la emisora no está."""

    def ids_de(self, cuenta_id: int, nombre: str) -> frozenset[str]:
        """Los ids de los temas de una emisora MP3; vacío si no está o no es MP3."""

    def ids_mp3_de(self, cuenta_id: int) -> frozenset[str]:
        """Los ids de los temas de todas las emisoras MP3 de la cuenta."""

    def escuchar_cambios(self, funcion: Callable[[int, str, str | None], None]) -> None:
        """`funcion(cuenta_id, "agenda" | "cadena" | "icono" | "olvidada", emisora o None)` tras cada cambio."""

    def escuchar_quitadas(self, funcion: Callable[[int, list[str], str | None], None]) -> None:
        """`funcion(cuenta_id, nombres, usuario o None)` cuando esas emisoras dejan de estar en la cadena."""


def nombre_en_ruta(request: web.Request, prefijo: str) -> str:
    """El nombre de la emisora tal como vino en la ruta (url-encoded, puede tener `/` y `?` codificados)."""
    crudo = request.raw_path.split("?", 1)[0]
    return urllib.parse.unquote(crudo[len(prefijo):])


def _error(status: int, texto: str) -> web.Response:
    return web.json_response({"error": texto}, status=status)


def _texto(valor: object, maximo: int) -> bool:
    return isinstance(valor, str) and 1 <= len(valor) <= maximo


def _version(valor: object) -> str | None:
    return valor if isinstance(valor, str) else None


def _desfase(valor: object) -> float | None:
    """El desfase de reloj de la PC si es un número creíble (finito y de menos de un día); si no, None."""
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return None
    return valor if math.isfinite(valor) and abs(valor) < _MAX_DESFASE else None


def _largo(mensaje: dict) -> int:
    """Lo que pesa el mensaje serializado (como va por el WebSocket de control)."""
    return len(json.dumps(mensaje, ensure_ascii=False).encode())


def _apagada(receptor: "Receptor") -> bool:
    """La PC dice en su último estado que la radio está apagada (si no lo dice, se la da por prendida)."""
    return (receptor.estado or {}).get("encendida") is False


def _numero_finito(valor: object) -> bool:
    """Un número (no booleano) que no es nan ni infinito."""
    return isinstance(valor, (int, float)) and not isinstance(valor, bool) and math.isfinite(valor)


def _entero(valor: object) -> bool:
    """Un entero (no booleano) de 0 para arriba."""
    return isinstance(valor, int) and not isinstance(valor, bool) and valor >= 0


def aviso_valido(valor: object) -> dict | None:
    """El `aviso` del estado de la PC (`{"id", "emisora", "texto", "hace"}`: el último que falló y hace cuántos
    segundos) si tiene esa forma y los topes de largo; solo esos cuatro campos. Si no, None: lo que sale a la web es
    lo que se entiende."""
    if not isinstance(valor, dict):
        return None
    ident, emisora, texto, hace = (valor.get(k) for k in ("id", "emisora", "texto", "hace"))
    if not (_entero(ident) and _texto(emisora, _MAX_NOMBRE) and _texto(texto, _MAX_AVISO)):
        return None
    if isinstance(hace, bool) or not isinstance(hace, (int, float)) or not math.isfinite(hace) or hace < 0:
        return None
    return {"id": ident, "emisora": emisora, "texto": texto, "hace": hace}


def _token(request: web.Request) -> str:
    encabezado = request.headers.get("Authorization", "")
    return encabezado[len("Bearer "):] if encabezado.startswith("Bearer ") else ""


class _Control:
    """Una conexión de control: manda en orden lo que se le encola, sin trabar a quien lo encola."""

    def __init__(self, ws: web.WebSocketResponse, desde: float, contar: Callable[[int], None] = lambda n: None):
        self.ws = ws
        self.desde = desde
        self._contar = contar                         # cuenta cada mensaje mandado para la cuota del hosting
        self.saludo = False
        self.ultimo_seq = 0
        self.version_directorio: str | None = None    # lo último que se le mandó de cada cosa
        self.version_presencia: str | None = None
        self.oyentes_mp3: list[str] = []              # lo último que se le dijo de sus oyentes de emisoras MP3
        self._salida: asyncio.Queue = asyncio.Queue()
        self._envio = asyncio.create_task(self._enviar())

    def mandar(self, mensaje: dict) -> None:
        self._salida.put_nowait(mensaje)

    async def _enviar(self) -> None:
        while True:
            mensaje = await self._salida.get()
            texto = json.dumps(mensaje, ensure_ascii=False)
            try:
                await self.ws.send_str(texto)
            except (ConnectionError, RuntimeError):
                return
            try:
                self._contar(len(texto.encode()) + _ENCABEZADO_WS)
            except Exception:
                _log.exception("no se pudo contar un mensaje de control")

    async def cerrar(self) -> None:
        self._envio.cancel()
        await self.ws.close()


class Receptor:
    """Una PC: su control, su audio por calidad, el último estado que mandó y los oyentes que se le reparten."""

    def __init__(self, pc: Pc, ajustes: Ajustes, cuentas: Cuentas, cadenas: Cadenas, grupo: "Receptores",
                 reloj: Callable[[], float] = time.monotonic, contar: Callable[[int], None] = lambda n: None):
        self.pc = pc
        self.estado: dict | None = None
        # `((usuario, emisora), catálogo, versión de la agenda)` de la última ajena que pidió (o que se le avisó)
        self.servida: tuple[tuple[str, str], dict, str | None] | None = None
        # las piezas que pidió con `pedir_piezas` y todavía no están: `{"usuario", "emisora", "ids", "arranque"}` (a lo
        # sumo 5; `arranque`: las que se pidieron para tocarlas en frío)
        self.pendientes: dict | None = None
        # lo que esta PC dijo que se puede crear desde la web (`origenes`, ya validado); solo mientras está conectada
        self.origenes: dict | None = None
        self._aviso_desde: float | None = None       # cuándo (con `reloj`) empezó el aviso del último estado
        self.conectado_desde = 0.0                   # cuándo abrió el control vigente (con `reloj`)
        self.desconectado_desde: float | None = None  # cuándo se cortó su último control (con `reloj`)
        self.oyentes = Oyentes(self._mandar_demanda, gracia=ajustes.gracia, cola_segundos=ajustes.cola_segundos,
                               al_cambiar_oyentes=lambda: self._grupo.marcar_cambio())
        self._a = ajustes
        self._cuentas = cuentas
        self._cadenas = cadenas
        self._reloj = reloj
        self._grupo = grupo
        self._contar = contar
        self._pedidos_emisora: collections.deque[float] = collections.deque()   # cuándo (con `reloj`) pidió ajenas
        self._operaciones: collections.deque[float] = collections.deque()       # cuándo (con `reloj`) operó la agenda
        self._cortes: collections.deque[float] = collections.deque()            # cuándo (con `reloj`) pidió algo de las voces
        # (cuándo con `reloj`, bytes) de cada respuesta ok a `pedir_emisora`, de la última hora
        self._bytes_emisora: collections.deque[tuple[float, int]] = collections.deque()
        self._avisos: dict[str, float] = {}           # el último aviso de cada clase, para no llenar el log
        self._control: _Control | None = None
        self._audios: dict[int, web.WebSocketResponse] = {}
        self._pedidos: dict[str, tuple[str, float]] = {}   # emisora → (versión pedida, cuándo)
        self._ordenes: dict[str, asyncio.Future] = {}
        self._ids = itertools.count(1)
        self._ultima_cadena: float | None = None     # cuándo se guardó la última cadena que mandó (con `reloj`)

    @property
    def en_linea(self) -> bool:
        return self._control is not None and self._control.saludo

    def aviso_vigente(self) -> dict | None:
        """El aviso del último estado con su `hace` de ahora (la PC lo calcula al mandar el estado y no vuelve a mandarlo
        cuando vence); None si no hay o ya pasaron `DURACION_AVISO` segundos."""
        aviso = (self.estado or {}).get("aviso")
        if aviso is None or self._aviso_desde is None:
            return None
        hace = round(self._reloj() - self._aviso_desde)
        return {**aviso, "hace": hace} if hace < DURACION_AVISO else None

    @property
    def invitados(self) -> dict[int, int]:
        """Los oyentes que la PC dice tener por invitación (`{id: cantidad}`, de su último estado). Solo se acepta un
        objeto con hasta `MAX_INVITADOS_ESTADO` claves de dígitos y cantidades enteras de 0 a 10; con cualquier otra
        cosa, `{}`: nada de lo que dice la PC es de fiar sin mirar."""
        crudo = (self.estado or {}).get("invitados")
        if not isinstance(crudo, dict) or len(crudo) > MAX_INVITADOS_ESTADO:
            return {}
        for clave, cuantos in crudo.items():
            if (not isinstance(clave, str) or not clave.isascii() or not clave.isdigit() or len(clave) > 12
                    or not isinstance(cuantos, int) or isinstance(cuantos, bool) or not 0 <= cuantos <= 10):
                return {}
        return {int(clave): cuantos for clave, cuantos in crudo.items()}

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
        if tipo == "sintonizar":
            cuenta = self._cuentas.cuenta(self.pc.cuenta_id)
            if cuenta is None:                                  # la cuenta se borró justo ahora
                return 503, {"error": "la radio está fuera de línea"}
            campos.setdefault("usuario", cuenta.usuario)        # siempre dice de quién es
        ident = str(next(self._ids))
        futuro = asyncio.get_running_loop().create_future()
        self._ordenes[ident] = futuro
        self._control.mandar({"tipo": tipo, "id": ident, **campos})
        try:
            resultado = await asyncio.wait_for(futuro, self._a.espera_webrtc if tipo == "webrtc" else self._a.espera_orden)
        except TimeoutError:
            _log.warning("la PC %d no contestó la orden %s a tiempo", self.pc.id, tipo)
            return 504, {"error": "la radio no contestó"}
        finally:
            self._ordenes.pop(ident, None)
        if resultado is None:
            return 503, {"error": "la radio se desconectó"}
        if resultado.get("ok") is True:
            if tipo != "webrtc":
                return 200, {"ok": True}
            sdp = resultado.get("sdp")        # la respuesta de la PC: lo que no es un SDP de texto razonable no sale a la web
            if not sdp_valido(sdp):
                _log.warning("la PC %d contestó una respuesta WebRTC inválida", self.pc.id)
                return 502, {"error": "la radio contestó algo que no se entiende"}
            return 200, {"ok": True, "sdp": sdp}
        return 409, {"error": str(resultado.get("error") or "la radio no pudo hacerlo")[:200]}

    def _mandar_demanda(self, calidades: list[int]) -> None:
        if self.en_linea:
            _log.info("PC %d: calidades pedidas: %s", self.pc.id, calidades or "ninguna")
            self._control.mandar({"tipo": "demanda", "calidades": calidades})
        self._grupo.marcar_cambio()                    # aparece o se va el primer oyente de la web: cambia la presencia

    def avisar(self, mensaje: dict) -> None:
        """Le manda el mensaje por el control, si está en línea."""
        if self.en_linea:
            self._control.mandar(mensaje)

    def difundir(self, directorio_: dict, presencia: dict) -> None:
        """Le manda el directorio y la presencia si cambiaron desde lo último que se le mandó por esta conexión."""
        conexion = self._control
        if conexion is None or not conexion.saludo:
            return
        if conexion.version_directorio != directorio_["version"]:
            conexion.version_directorio = directorio_["version"]
            conexion.mandar(directorio_)
        if conexion.version_presencia != presencia["version"]:
            conexion.version_presencia = presencia["version"]
            conexion.mandar(presencia)

    def difundir_oyentes_mp3(self, emisoras: list[str]) -> None:
        """Le manda cuáles de sus emisoras MP3 tienen oyentes en otra PC, si cambió desde lo último que se le dijo por
        esta conexión (al conectar se da por sabido que no hay ninguna)."""
        conexion = self._control
        if conexion is None or not conexion.saludo or conexion.oyentes_mp3 == emisoras:
            return
        conexion.oyentes_mp3 = emisoras
        conexion.mandar({"tipo": "oyentes_mp3", "emisoras": emisoras})

    def _avisar_poco(self, clave: str, texto: str) -> None:
        """Un aviso al log por minuto de cada clase: una PC con errores no lo llena."""
        ahora = self._reloj()
        ultimo = self._avisos.get(clave)
        if ultimo is None or ahora - ultimo >= _VENTANA:
            self._avisos[clave] = ahora
            _log.warning("PC %d: %s", self.pc.id, texto)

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
        conexion = _Control(ws, self._reloj(), self._contar)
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
                self.pendientes = None
                self.origenes = None
                self._fallar_ordenes()
                self._grupo.pc_desconectada(self)
                self._grupo.marcar_cambio()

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
        elif tipo == "pedir_emisora":
            self._pedir_emisora(conexion, mensaje)
        elif tipo in ("cadena", "agenda"):
            await self._publicacion(conexion, tipo, mensaje)
        elif tipo == "operacion":
            await self._operacion(conexion, mensaje)
        elif tipo in _RESPUESTA_PIEZAS:
            self._mensaje_de_piezas(conexion, tipo, mensaje)
        elif tipo == "reservar_corte":
            self._reservar_corte(conexion, mensaje)
        elif tipo == "subir_voz":
            self._subir_voz(conexion, mensaje)
        elif tipo == "voz_lista":
            self._voz_lista(conexion, mensaje)
        elif tipo == "soltar_corte":
            self._soltar_corte(mensaje)
        elif tipo == "pedir_voces":
            self._pedir_voces(conexion, mensaje)
        elif tipo == "origenes":
            self._origenes_nuevos(mensaje)
        elif tipo == "turn_bytes":
            self._turn_bytes(mensaje)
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
        origen = _ORIGEN.set(self.pc.id)
        try:
            guardado = await guardar(self.pc.cuenta_id, mensaje)
        except Exception:
            _log.exception("PC %d: no se pudo guardar la %s; se corta el control para que reconecte y se ponga al día",
                           self.pc.id, tipo)
            await conexion.cerrar()
            return
        finally:
            _ORIGEN.reset(origen)
        if not guardado:
            _log.warning("PC %d: %s inválida (o de algo que ya no está); se ignora", self.pc.id, tipo)
        elif tipo == "cadena":
            self._ultima_cadena = self._reloj()
        else:
            # la agenda entera de la PC se guardó con ids nuevos y otra versión: la PC de origen toma la del sitio (a las otras
            # ya se las mandó `_cambio_de_cadenas`)
            nombre = mensaje.get("emisora")
            agenda = self._cadenas.agenda_de(self.pc.cuenta_id, nombre) if isinstance(nombre, str) else None
            if agenda is not None:
                self.avisar({"tipo": "agenda_propia", "emisora": nombre, "agenda": agenda})

    async def _operacion(self, conexion: _Control, mensaje: dict) -> None:
        """`operacion` de la PC: un cambio en la agenda de una emisora (de la cuenta de esta PC o de otra en la que está
        sintonizada). Con a lo sumo `max_operaciones_minuto` por minuto y PC (también cuentan las que no valen). Siempre se contesta con `operacion_hecha`,
        salvo que ni siquiera traiga un `id`. Quien pide es el `de` del pedido: lo pone el sitio, no el mensaje."""
        ident = mensaje.get("id")
        if not _texto(ident, _MAX_ID):
            self._avisar_poco("operacion inválida", "operacion sin un id que se entienda; se ignora")
            return

        def responder(**campos) -> None:
            conexion.mandar({"tipo": "operacion_hecha", "id": ident, **campos})

        ahora = self._reloj()
        recientes = self._operaciones
        while recientes and ahora - recientes[0] >= _VENTANA:
            recientes.popleft()
        if len(recientes) >= self._a.max_operaciones_minuto:
            self._avisar_poco("operacion de más", f"más de {self._a.max_operaciones_minuto} operaciones por minuto")
            responder(ok=False, error="muchas")
            return
        recientes.append(ahora)                  # cuentan también las que no valen: contestarlas cuesta
        op = validar_operacion(mensaje)
        if op is None:
            responder(ok=False, error="invalida")
            return
        quien, dueno = self._cuentas.cuenta(self.pc.cuenta_id), self._cuentas.por_usuario(op["usuario"])
        catalogo = self._cadenas.catalogo_de(dueno.id, op["emisora"]) if dueno is not None else None
        if quien is None or catalogo is None:
            responder(ok=False, error="no_existe")
            return
        es_dueno = dueno.id == quien.id
        if not es_dueno:
            if sintonia_de(self) != (op["usuario"], op["emisora"]):
                responder(ok=False, error="no_sintonizado")
                return
        try:
            resultado = await self._cadenas.operar(dueno.id, op["emisora"], op, quien.usuario, es_dueno)
        except Exception:
            _log.exception("PC %d: no se pudo guardar la operación; se corta el control para que reconecte y se ponga al "
                           "día", self.pc.id)
            await conexion.cerrar()
            return
        if isinstance(resultado, str):
            responder(ok=False, error=resultado)
        elif resultado.get("pedido") is not None:
            responder(ok=True, pedido=resultado["pedido"])
        else:
            responder(ok=True)

    def _origenes_nuevos(self, mensaje: dict) -> None:
        """`origenes` de la PC. Solo vale el de una PC que publica; si no cumple la forma se descarta entero (y queda lo
        anterior), con un aviso al log por minuto."""
        if not self.pc.publica:
            self._avisar_poco("origenes", "manda origenes pero no publica; se ignora")
            return
        validos = origenes_validos(mensaje)
        if validos is None:
            self._avisar_poco("origenes_mal", "origenes con una forma que no vale; se descarta")
            return
        self.origenes = validos

    def _turn_bytes(self, mensaje: dict) -> None:
        """`turn_bytes` de la PC: los bytes que mandó en el último minuto por pares de WebRTC que pasan por TURN. Se suman
        al contador del mes. Un entero de 0 a `_MAX_TURN_BYTES`; lo que no cumple se ignora con un aviso por minuto."""
        cantidad = mensaje.get("bytes")
        if isinstance(cantidad, bool) or not isinstance(cantidad, int) or not 0 <= cantidad <= _MAX_TURN_BYTES:
            self._avisar_poco("turn_bytes", "turn_bytes con una forma que no vale; se ignora")
            return
        self._grupo.contar_turn(cantidad)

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
                         "hora": time.time(), "cadena": versiones["cadena"], "agendas": versiones["agendas"],
                         "agendas_propias": self._agendas_propias(),
                         "piezas": self._grupo.piezas is not None})
        vigentes = self._grupo.invitaciones_vigentes(self.pc.id)
        if vigentes is not None:                # la PC cierra las conexiones de invitados que no estén en la lista
            conexion.mandar({"tipo": "invitaciones_vigentes", "ids": vigentes})
        conexion.mandar({"tipo": "demanda", "calidades": self.oyentes.pedidas()})
        self.difundir(*self._grupo.difusion())
        self._grupo.marcar_cambio()

    def _agendas_propias(self) -> dict:
        """Las agendas completas (`{"version", "corrimiento", "pedidos"}`) de las emisoras de la cuenta (Spotify y MP3), para
        la PC que publica: la agenda es del sitio, y esta es la que la PC toma al conectar (sin pedirlas una por una). Una PC
        que no publica no las usa."""
        if not self.pc.publica:
            return {}
        agendas = ((e.nombre, self._cadenas.agenda_de(self.pc.cuenta_id, e.nombre))
                   for e in self._cadenas.emisoras_de(self.pc.cuenta_id))
        return {nombre: agenda for nombre, agenda in agendas if agenda is not None}

    def _pedir_emisora(self, conexion: _Control, mensaje: dict) -> None:
        """`pedir_emisora` de la PC: el catálogo y la agenda de una emisora de la cadena de otro (o de ella misma).
        Con a lo sumo `max_pedidos_emisora` por minuto y `max_bytes_emisora_hora` bytes de respuestas por hora; los
        inválidos se ignoran (sin gastar del tope) y los de más se contestan con un error."""
        ident, usuario, emisora = mensaje.get("id"), mensaje.get("usuario"), mensaje.get("emisora")
        if not (_texto(ident, _MAX_ID) and _texto(usuario, _MAX_NOMBRE) and _texto(emisora, _MAX_NOMBRE)):
            self._avisar_poco("pedir_emisora inválido", "pedir_emisora inválido; se ignora")
            return
        ahora = self._reloj()
        recientes = self._pedidos_emisora
        while recientes and ahora - recientes[0] >= _VENTANA:
            recientes.popleft()
        if len(recientes) >= self._a.max_pedidos_emisora:
            self._avisar_poco("pedir_emisora de más", f"más de {self._a.max_pedidos_emisora} pedir_emisora por minuto")
            conexion.mandar({"tipo": "emisora", "id": ident, "ok": False, "error": _MUCHOS_PEDIDOS})
            return
        gastados = self._bytes_emisora
        while gastados and ahora - gastados[0][0] >= _HORA:
            gastados.popleft()
        if sum(n for _, n in gastados) >= self._a.max_bytes_emisora_hora:
            self._avisar_poco("pedir_emisora en bytes de más",
                              f"más de {self._a.max_bytes_emisora_hora} bytes de emisoras por hora")
            conexion.mandar({"tipo": "emisora", "id": ident, "ok": False, "error": _MUCHOS_BYTES})
            return
        recientes.append(ahora)
        dueno = self._cuentas.por_usuario(usuario)
        respuesta = self._grupo.mensaje_emisora(dueno, emisora) if dueno is not None else None
        if respuesta is None:
            conexion.mandar({"tipo": "emisora", "id": ident, "ok": False, "error": "esa emisora no existe"})
            return
        self.servida = ((usuario, emisora), respuesta["catalogo"], _version((respuesta.get("agenda") or {}).get("version")))
        enviado = {"tipo": "emisora", "id": ident, **{k: v for k, v in respuesta.items() if k != "tipo"},
                   "voces": self._grupo.voces_de(dueno, emisora)}
        gastados.append((ahora, _largo(enviado)))
        conexion.mandar(enviado)

    # --- voces ---

    def _tope_de_voces(self) -> bool:
        """Anota un pedido de voces de esta PC en la ventana de un minuto (un contador aparte del de la agenda, con el
        mismo límite); False, sin anotarlo, si ya hizo `max_operaciones_minuto` (cuentan también los que no valen:
        contestarlos cuesta)."""
        ahora = self._reloj()
        recientes = self._cortes
        while recientes and ahora - recientes[0] >= _VENTANA:
            recientes.popleft()
        if len(recientes) >= self._a.max_operaciones_minuto:
            self._avisar_poco("voces de más", f"más de {self._a.max_operaciones_minuto} pedidos de voces por minuto")
            return False
        recientes.append(ahora)
        return True

    @staticmethod
    def _corte_valido(corte: object, ahora: float) -> dict | None:
        """`{"id", "inicio_tema", "extra"}` del `corte` de un `reservar_corte` si cumple la forma (id de 16 hex en
        minúscula, `inicio_tema` finito y a lo sumo una hora adelante, `extra` booleano si viene); None si no."""
        if not isinstance(corte, dict):
            return None
        ident, inicio, extra = corte.get("id"), corte.get("inicio_tema"), corte.get("extra", False)
        if not (isinstance(ident, str) and _CORTE_ID.fullmatch(ident) and isinstance(extra, bool)):
            return None
        if (isinstance(inicio, bool) or not isinstance(inicio, (int, float)) or not math.isfinite(inicio)
                or inicio > ahora + _ANTICIPO_CORTE):
            return None
        return {"id": ident, "inicio_tema": float(inicio), "extra": extra}

    def _pedido_de_voces(self, conexion: _Control, mensaje: dict, respuesta: str | None):
        """Lo común a los pedidos de voces: `(id, voces, responder)`, o None si no hay nada más que hacer. Con
        `respuesta`, un pedido sin un `id` que se entienda se ignora (con un aviso), y al sitio sin almacenamiento o a
        la PC que hizo demasiados pedidos se les contesta `sin_voces` o `muchas` (`responder(ok, estado, **campos)`
        manda la respuesta). Sin `respuesta` (no se contesta) esas dos cosas se ignoran."""
        ident = mensaje.get("id")
        if respuesta is not None and not _texto(ident, _MAX_ID):
            self._avisar_poco(f"{respuesta} inválido", f"{respuesta}: pedido de voces sin un id que se entienda; se ignora")
            return None

        def responder(ok: bool, estado: str, **campos) -> None:
            if respuesta is not None:
                conexion.mandar({"tipo": respuesta, "id": ident, "ok": ok, "estado": estado, **campos})

        voces = self._grupo.voces
        if voces is None:
            responder(False, "sin_voces")
            return None
        if not self._tope_de_voces():
            responder(False, "muchas")
            return None
        return ident, voces, responder

    def _corte_de(self, mensaje: dict):
        """`(dueño, usuario, emisora, corte)` de un pedido sobre un corte de una emisora (`usuario`, `emisora`, `corte`
        con la forma de un id), o None si no vale o el dueño no existe."""
        usuario, emisora, corte = mensaje.get("usuario"), mensaje.get("emisora"), mensaje.get("corte")
        if not (_texto(usuario, _MAX_NOMBRE) and _texto(emisora, _MAX_NOMBRE) and isinstance(corte, str)
                and _CORTE_ID.fullmatch(corte)):
            return None
        dueno = self._cuentas.por_usuario(usuario)
        return None if dueno is None else (dueno, emisora, corte)

    def _reservar_corte(self, conexion: _Control, mensaje: dict) -> None:
        """`reservar_corte` de la PC: el corte de una emisora para fabricar su voz. Solo de quien está sintonizado en esa
        emisora o es su dueño. Siempre se contesta con `corte_reservado`, salvo que ni siquiera traiga un `id`."""
        pedido = self._pedido_de_voces(conexion, mensaje, "corte_reservado")
        if pedido is None:
            return
        ident, voces, responder = pedido
        usuario, emisora = mensaje.get("usuario"), mensaje.get("emisora")
        corte = self._corte_valido(mensaje.get("corte"), voces.ahora())
        if corte is None or not (_texto(usuario, _MAX_NOMBRE) and _texto(emisora, _MAX_NOMBRE)):
            responder(False, "invalido")
            return
        quien, dueno = self._cuentas.cuenta(self.pc.cuenta_id), self._cuentas.por_usuario(usuario)
        catalogo = self._cadenas.catalogo_de(dueno.id, emisora) if dueno is not None else None
        if quien is None or catalogo is None:
            responder(False, "no_existe")
            return
        es_dueno = dueno.id == quien.id
        if not es_dueno and sintonia_de(self) != (usuario, emisora):
            responder(False, "no_sintonizado")
            return
        if corte["extra"] and not es_dueno:
            responder(False, "solo_dueno")
            return
        if not catalogo.get("dj"):
            responder(False, "sin_dj")
            return
        try:
            destino = destino_en(emisora, catalogo, self._cadenas.agenda_de(dueno.id, emisora), corte["inicio_tema"] + 0.5)
        except Exception:
            _log.exception("PC %d: no se pudo calcular el destino de un corte", self.pc.id)
            destino = None
        respuesta = voces.reservar(dueno.id, emisora, corte["id"], corte["inicio_tema"], quien.id,
                                   receptor=self.pc.id, destino=destino)
        conexion.mandar({"tipo": "corte_reservado", "id": ident, **respuesta})

    def _subir_voz(self, conexion: _Control, mensaje: dict) -> None:
        """`subir_voz` de la PC que tiene la reserva: el link para subir el clip, con el tamaño firmado. Siempre se
        contesta con `voz_subida`, salvo que ni siquiera traiga un `id`."""
        pedido = self._pedido_de_voces(conexion, mensaje, "voz_subida")
        if pedido is None:
            return
        ident, voces, responder = pedido
        de = self._corte_de(mensaje)
        quien = self._cuentas.cuenta(self.pc.cuenta_id)
        if de is None or quien is None:
            responder(False, "invalida")
            return
        dueno, emisora, corte = de
        respuesta = voces.subir(dueno.id, emisora, corte, quien.id, mensaje.get("tamano"), receptor=self.pc.id)
        conexion.mandar({"tipo": "voz_subida", "id": ident, **respuesta})

    def _voz_lista(self, conexion: _Control, mensaje: dict) -> None:
        """`voz_lista` de la PC que reservó el corte y ya subió el clip. Siempre se contesta con `voz_registrada`
        (salvo que no traiga un `id`); lo que vale se reparte además como `voz` a las demás PC."""
        pedido = self._pedido_de_voces(conexion, mensaje, "voz_registrada")
        if pedido is None:
            return
        ident, voces, responder = pedido
        de = self._corte_de(mensaje)
        inicio_voz, duracion, usados = mensaje.get("inicio_voz"), mensaje.get("duracion"), mensaje.get("usados")
        quien = self._cuentas.cuenta(self.pc.cuenta_id)
        if (de is None or quien is None or not _numero_finito(inicio_voz) or not _numero_finito(duracion)
                or not 0 < duracion <= _MAX_DURACION_VOZ or not isinstance(usados, list) or len(usados) > _MAX_USADOS
                or not all(_texto(u, _MAX_USADO) for u in usados)):
            self._avisar_poco("voz_lista inválido", "voz_lista inválido; se ignora")
            responder(False, "invalida")
            return
        dueno, emisora, corte = de
        catalogo = self._cadenas.catalogo_de(dueno.id, emisora)
        if catalogo is None:
            responder(False, "invalida")
            return
        cantidad = (catalogo.get("dj") or {}).get("recientes_cantidad", 6)
        self._grupo.correr(self._entregar_voz(conexion, ident, voces, dueno, emisora, corte, quien.id, float(inicio_voz),
                                              float(duracion), list(usados), cantidad))

    async def _entregar_voz(self, conexion: _Control, ident: str, voces: Voces, dueno, emisora: str, corte: str,
                            quien: int, inicio_voz: float, duracion: float, usados: list[str], cantidad: int) -> None:
        try:
            estado, voz = await voces.lista(dueno.id, emisora, corte, quien, inicio_voz, duracion, usados,
                                            receptor=self.pc.id, recientes_cantidad=cantidad)
        except Exception:
            _log.exception("PC %d: no se pudo registrar una voz", self.pc.id)
            estado, voz = "no_llego", None
        conexion.mandar({"tipo": "voz_registrada", "id": ident, "ok": estado == "ok", "estado": estado})
        if voz is None:
            if estado != "ok":
                self._avisar_poco("voz_lista sin entrega", f"voz_lista que no se registró ({estado})")
            return
        try:
            self._grupo.repartir_voz(self, dueno, emisora, voz)
        except Exception:
            _log.exception("PC %d: no se pudo repartir una voz", self.pc.id)

    def _pedir_voces(self, conexion: _Control, mensaje: dict) -> None:
        """`pedir_voces` de la PC: las voces vigentes de una emisora (las mismas que trae la respuesta `emisora`, cada una con
        su link), para quien está sintonizado en ella o es su dueño (el dueño no la sintoniza para publicar). Siempre se
        contesta con `voces`, salvo que ni siquiera traiga un `id`."""
        pedido = self._pedido_de_voces(conexion, mensaje, "voces")
        if pedido is None:
            return
        ident, _, responder = pedido
        usuario, emisora = mensaje.get("usuario"), mensaje.get("emisora")
        if not (_texto(usuario, _MAX_NOMBRE) and _texto(emisora, _MAX_NOMBRE)):
            responder(False, "invalido")
            return
        quien, dueno = self._cuentas.cuenta(self.pc.cuenta_id), self._cuentas.por_usuario(usuario)
        if quien is None or dueno is None or self._cadenas.catalogo_de(dueno.id, emisora) is None:
            responder(False, "no_existe")
            return
        if dueno.id != quien.id and sintonia_de(self) != (usuario, emisora):
            responder(False, "no_sintonizado")
            return
        responder(True, "ok", voces=self._grupo.voces_de(dueno, emisora))

    def _soltar_corte(self, mensaje: dict) -> None:
        """`soltar_corte` de la PC que desiste de su reserva: no se contesta."""
        pedido = self._pedido_de_voces(None, mensaje, None)
        de = self._corte_de(mensaje)
        quien = self._cuentas.cuenta(self.pc.cuenta_id)
        if pedido is None or de is None or quien is None:
            return
        _, voces, _ = pedido
        dueno, emisora, corte = de
        self._grupo.correr(voces.soltar(dueno.id, emisora, corte, quien.id, receptor=self.pc.id))

    def soltar_voces(self, emisora: tuple[str, str] | None = None) -> None:
        """Suelta las reservas de esta PC (las de esa emisora `(usuario, emisora)`, si se da): se desconectó, o dejó de
        estar sintonizada en ella."""
        voces = self._grupo.voces
        if voces is None:
            return
        dueno = None
        if emisora is not None:
            dueno = self._cuentas.por_usuario(emisora[0])
            if dueno is None:
                return
        self._grupo.correr(voces.soltar_de(self.pc.id, dueno.id if dueno is not None else None,
                                           emisora[1] if emisora is not None else None))

    # --- piezas ---

    def _mensaje_de_piezas(self, conexion: _Control, tipo: str, mensaje: dict) -> None:
        """`consultar_piezas`, `reservar_pieza` y `pieza_subida` (solo de la PC que publica, sobre ids de sus propias
        emisoras MP3) y `pedir_piezas` (de cualquier PC, sobre ids de la emisora MP3 de otro o suya). Todo lo que no
        tiene la forma o no es del catálogo guardado del dueño se ignora con un aviso, sin firmar nada y sin
        contestar. Sin almacenamiento, lo bien formado contesta `sin_piezas`."""
        ident = mensaje.get("id")
        if not _texto(ident, _MAX_ID):
            self._avisar_poco(f"{tipo} inválido", f"{tipo} sin un id de mensaje válido; se ignora")
            return
        if tipo != "pedir_piezas" and not self.pc.publica:
            self._avisar_poco(f"{tipo} de una PC que no publica", f"manda {tipo} pero no publica; se ignora")
            return
        piezas = self._grupo.piezas
        if piezas is None:
            conexion.mandar({"tipo": _RESPUESTA_PIEZAS[tipo], "id": ident, "estado": "sin_piezas"})
            return
        if tipo == "pedir_piezas":
            self._pedir_piezas(conexion, ident, mensaje, piezas)
            return
        permitidos = self._cadenas.ids_mp3_de(self.pc.cuenta_id)
        pieza = mensaje.get("pieza")
        if tipo == "consultar_piezas":
            ids = mensaje.get("ids")
            if (not isinstance(ids, list) or not 0 < len(ids) <= _MAX_CONSULTA
                    or not all(isinstance(i, str) and i in permitidos for i in ids)):
                self._avisar_poco("consultar_piezas inválido", "consultar_piezas inválido; se ignora")
                return
            conexion.mandar({"tipo": "piezas_estado", "id": ident, "estados": piezas.consultar(self.pc.cuenta_id, ids)})
            return
        if not isinstance(pieza, str) or pieza not in permitidos:
            self._avisar_poco(f"{tipo} de otro id", f"{tipo} de una pieza que no es del catálogo; se ignora")
            return
        if tipo == "reservar_pieza":
            tamano = mensaje.get("tamano")
            if type(tamano) is not int or not 0 < tamano <= _MAX_PIEZA:
                self._avisar_poco("reservar_pieza con tamaño inválido", "reservar_pieza con un tamaño inválido; se ignora")
                return
            self._grupo.correr(self._reservar(conexion, ident, pieza, tamano, piezas))
        else:
            self._grupo.correr(self._subida(conexion, ident, pieza, piezas))

    async def _reservar(self, conexion: _Control, ident: str, pieza: str, tamano: int, piezas: Piezas) -> None:
        try:
            respuesta = await piezas.reservar(self.pc.cuenta_id, pieza, tamano)
        except Exception:
            _log.exception("PC %d: no se pudo reservar una pieza", self.pc.id)
            return
        conexion.mandar({"tipo": "reserva", "id": ident, **respuesta})

    async def _subida(self, conexion: _Control, ident: str, pieza: str, piezas: Piezas) -> None:
        try:
            ok = await piezas.subida(self.pc.cuenta_id, pieza)
        except Exception:
            _log.exception("PC %d: no se pudo verificar una pieza", self.pc.id)
            return
        conexion.mandar({"tipo": "pieza_verificada", "id": ident, "ok": ok})
        if ok:
            try:
                self._grupo.pieza_lista(self.pc.cuenta_id, pieza)
            except Exception:
                _log.exception("PC %d: no se pudo empujar una pieza lista a los oyentes", self.pc.id)

    def _pedir_piezas(self, conexion: _Control, ident: str, mensaje: dict, piezas: Piezas) -> None:
        """Los links de bajada de hasta 5 piezas de una emisora MP3. Lo que todavía no está queda `pendiente` (la PC
        que publica está en línea: se empuja cuando esté) o `fuera_del_aire` (no lo está); lo pendiente de un pedido
        anterior se olvida, porque el oyente ya sigue con otras.

        Campo opcional `arranque`: lista de a lo sumo un id de `ids`, la pieza que el oyente va a tocar en frío mientras se
        baja (dos GET con `Range` del mismo link en vez de uno). El sitio cuenta de más, para esa pieza y solo si sale con
        link, una clase B y un link de la cuota por hora (`Piezas.bajada`). Un sitio viejo lo ignora (cuenta uno menos); no
        cambia `PROTOCOLO`. Mal formado, se ignora sin romper el pedido. Si la pieza estaba pendiente, el empuje `lista` la
        trae con `arranque: true` y se cuenta igual (dos links, dos clase B, la salida una vez)."""
        usuario, emisora, ids = mensaje.get("usuario"), mensaje.get("emisora"), mensaje.get("ids")
        dueno = self._cuentas.por_usuario(usuario) if _texto(usuario, _MAX_NOMBRE) and _texto(emisora, _MAX_NOMBRE) else None
        permitidos = self._cadenas.ids_de(dueno.id, emisora) if dueno is not None else frozenset()
        if (not permitidos or not isinstance(ids, list) or not 0 < len(ids) <= _MAX_PEDIDO
                or not all(isinstance(i, str) and i in permitidos for i in ids)):
            self._avisar_poco("pedir_piezas inválido", "pedir_piezas inválido; se ignora")
            return
        arranque = self._arranque_de(mensaje.get("arranque"), ids)
        en_linea = self._grupo.publicadora_en_linea(dueno.id)
        respuestas, pendientes = [], []
        for id in dict.fromkeys(ids):
            bajada = piezas.bajada(self.pc.cuenta_id, dueno.id, id, arranque=id in arranque)
            if bajada["estado"] == "falta":
                bajada = {"estado": "pendiente" if en_linea else "fuera_del_aire"}
                if en_linea:
                    pendientes.append(id)
            respuestas.append({"id": id, **bajada})
        # `arranque`: las pendientes que se pidieron para tocarlas en frío; al empujarlas listas se cuentan como tales
        self.pendientes = ({"usuario": usuario, "emisora": emisora, "ids": pendientes,
                            "arranque": [i for i in pendientes if i in arranque]} if pendientes else None)
        conexion.mandar({"tipo": "piezas", "id": ident, "piezas": respuestas})

    @staticmethod
    def _arranque_de(arranque, ids: list[str]) -> frozenset[str]:
        """El campo opcional `arranque` de `pedir_piezas`: una lista de a lo sumo un id de los pedidos, el de la pieza que
        el oyente va a tocar en frío (dos GET con `Range` en vez de uno: ver `Piezas.bajada`). Un sitio viejo lo ignora. Si
        no tiene esa forma se descarta sin romper el pedido (no se cuenta el GET de más)."""
        if (isinstance(arranque, list) and len(arranque) == 1 and isinstance(arranque[0], str)
                and arranque[0] in ids):
            return frozenset(arranque)
        return frozenset()

    def empujar_piezas(self, piezas: list[dict]) -> None:
        """Le manda al oyente (sin `id`, es un empuje) las piezas pendientes que ya tienen respuesta."""
        pendientes = self.pendientes
        if pendientes is None or not piezas:
            return
        hechas = {p["id"] for p in piezas}
        pendientes["ids"] = [i for i in pendientes["ids"] if i not in hechas]
        if not pendientes["ids"]:
            self.pendientes = None
        self.avisar({"tipo": "piezas", "usuario": pendientes["usuario"], "emisora": pendientes["emisora"],
                     "piezas": piezas})

    def _estado_nuevo(self, conexion: _Control, mensaje: dict) -> None:
        seq = mensaje.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool) or seq <= conexion.ultimo_seq:
            return
        conexion.ultimo_seq = seq
        nuevo = {k: v for k, v in mensaje.items() if k not in ("tipo", "seq")}
        if "sintonia" in nuevo:                              # solo lo que se entiende: lo de más no sale a la web
            sintonia = sintonia_valida(nuevo["sintonia"])
            nuevo["sintonia"] = {"usuario": sintonia[0], "emisora": sintonia[1]} if sintonia else None
        if "aviso" in nuevo:
            nuevo["aviso"] = aviso_valido(nuevo["aviso"])
            self._aviso_desde = self._reloj() - nuevo["aviso"]["hace"] if nuevo["aviso"] is not None else None
        if "fuera_del_aire" in nuevo:                        # una emisora MP3 ajena sin piezas: la web lo muestra tal cual
            nuevo["fuera_del_aire"] = nuevo["fuera_del_aire"] is True
        if "webrtc" in nuevo:                                # solo `true` lo anuncia
            nuevo["webrtc"] = nuevo["webrtc"] is True
        if "locutor_muteado" in nuevo:                       # idem: solo `true` es muteado
            nuevo["locutor_muteado"] = nuevo["locutor_muteado"] is True
        if "spotify" in nuevo:                               # solo `false` lo apaga: una PC vieja no lo manda y se ve con Spotify
            nuevo["spotify"] = nuevo["spotify"] is not False
        if "desfase_reloj" in nuevo:
            nuevo["desfase_reloj"] = _desfase(nuevo["desfase_reloj"])
        anterior = self.estado or {}
        sintonia_anterior = sintonia_de(self)
        cambio = any(anterior.get(k) != nuevo.get(k) for k in ("sintonia", "oyentes", "desfase_reloj", "encendida"))
        self.estado = nuevo
        pendientes = self.pendientes
        if pendientes is not None:      # los pendientes valen mientras siga en esa emisora y con la radio prendida
            cambio_de_sintonia = (sintonia_de(self) != sintonia_anterior
                                  and sintonia_de(self) != (pendientes["usuario"], pendientes["emisora"]))
            if cambio_de_sintonia or nuevo.get("encendida") is False:
                self.pendientes = None
        if cambio:
            self._grupo.marcar_cambio()
        prendida = anterior.get("encendida") is not True and nuevo.get("encendida") is True
        if sintonia_anterior is not None and sintonia_de(self) != sintonia_anterior:
            self.soltar_voces(sintonia_anterior)                    # ya no oye esa emisora: no va a entregar sus cortes
        if sintonia_de(self) != sintonia_anterior or prendida:      # lo que se guardó para ella mientras no lo recibía
            self._grupo.agenda_al_sintonizar(self)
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
                 reloj: Callable[[], float] = time.monotonic, contar: Callable[[int], None] = lambda n: None,
                 piezas: Piezas | None = None, voces: Voces | None = None,
                 contar_turn: Callable[[int], None] = lambda n: None, invitaciones=None):
        self._a = ajustes
        self._invitaciones = invitaciones              # las del sitio (`Invitaciones`); sin ellas no se manda su lista
        self.piezas = piezas                           # None: el sitio no tiene almacenamiento de piezas
        self.voces = voces                             # None: sin almacenamiento, sin voces
        self._contar = contar
        self.contar_turn = contar_turn                 # los bytes por TURN que informa cada PC (`turn_bytes`)
        self._cuentas = cuentas
        self._cadenas = cadenas
        self._reloj = reloj
        self._por_pc: dict[int, Receptor] = {}
        self._cierres: set[asyncio.Task] = set()
        self._difusion: asyncio.Task | None = None     # el reparto pendiente del directorio y la presencia
        self._ultima_difusion: float | None = None     # cuándo corrió el último (con el reloj del loop)
        self._cerrado = False
        cadenas.escuchar_cambios(self._cambio_de_cadenas)
        cadenas.escuchar_quitadas(self._emisoras_quitadas)
        cuentas.escuchar_bajas(self._bajas)
        cuentas.escuchar_publica(self._publica_nueva)
        cuentas.consultar_conexiones(self._conectada)

    # --- invitaciones ---

    def invitaciones_vigentes(self, pc_id: int) -> list[int] | None:
        """Los ids de las invitaciones vigentes de esa PC (para la bienvenida); None si el sitio no tiene invitaciones."""
        if self._invitaciones is None:
            return None
        return [i.id for i in self._invitaciones.vigentes_de_pc(pc_id)]

    def cortar_invitacion(self, invitacion) -> None:
        """Le avisa a la PC de la invitación (si está en línea) que la corte: la PC cierra las conexiones de esa
        invitación. Si no está en línea no hace falta: al reconectar recibe la lista de las vigentes."""
        receptor = self._por_pc.get(invitacion.pc_id)
        if receptor is not None:
            receptor.avisar({"tipo": "cortar_invitacion", "id": invitacion.id})

    # --- consultas ---

    def de_cuenta(self, cuenta_id: int) -> list[Receptor]:
        return [r for r in self._por_pc.values() if r.pc.cuenta_id == cuenta_id]

    def mensaje_emisora(self, dueno, nombre: str) -> dict | None:
        """`{"tipo": "emisora", "ok": True, …}` sin `id`, con lo que el sitio sabe de la emisora de esa cuenta; None si
        no está en su cadena."""
        catalogo = self._cadenas.catalogo_de(dueno.id, nombre)
        if catalogo is None:
            return None
        return {"tipo": "emisora", "ok": True, "usuario": dueno.usuario, "emisora": nombre, "catalogo": catalogo,
                "agenda": self._cadenas.agenda_de(dueno.id, nombre)}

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

    # --- directorio y presencia ---

    def difusion(self) -> tuple[dict, dict]:
        """Los mensajes `directorio` y `presencia` de ahora (con la versión de su contenido)."""
        cadenas = directorio(self._cuentas, self._cadenas)
        quienes = escuchando(self._cuentas, self._cadenas, self)
        return ({"tipo": "directorio", "version": version(cadenas), "cadenas": cadenas},
                {"tipo": "presencia", "version": version(quienes), "escuchando": quienes})

    def marcar_cambio(self) -> None:
        """Algo que cambia el directorio o la presencia: se repartirá a las PCs, a lo sumo una vez por
        `entre_difusiones` y solo a las que no tienen ya esa versión."""
        if self._cerrado or (self._difusion is not None and not self._difusion.done()):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        espera = 0.0
        if self._ultima_difusion is not None:
            espera = max(0.0, self._ultima_difusion + self._a.entre_difusiones - loop.time())
        self._difusion = loop.create_task(self._difundir_en(espera))
        self._seguir(self._difusion)

    async def _difundir_en(self, espera: float) -> None:
        if espera > 0:
            await asyncio.sleep(espera)
        self._ultima_difusion = asyncio.get_running_loop().time()
        self._difusion = None                          # desde acá, un cambio programa el próximo
        try:
            directorio_, presencia = self.difusion()
            for receptor in list(self._por_pc.values()):
                receptor.difundir(directorio_, presencia)
                if self.piezas is not None and receptor.pc.publica:
                    receptor.difundir_oyentes_mp3(self.oyentes_mp3(receptor))
        except Exception:
            _log.exception("falló el reparto del directorio y la presencia")

    # --- piezas ---

    def oyentes_mp3(self, publicadora: Receptor) -> list[str]:
        """Las emisoras MP3 de la cuenta de la PC que publica sintonizadas en algún receptor en línea y no apagado que no
        es ella (otra PC de la misma cuenta cuenta como oyente: no tiene los archivos), ordenadas."""
        dueno = self._cuentas.cuenta(publicadora.pc.cuenta_id)
        if dueno is None:
            return []
        nombres: set[str] = set()
        for r in self._por_pc.values():
            sintonia = sintonia_de(r)
            if (r.pc.id == publicadora.pc.id or not r.en_linea or _apagada(r) or sintonia is None
                    or sintonia[0] != dueno.usuario or sintonia[1] in nombres):
                continue
            if self._cadenas.tipo_de(dueno.id, sintonia[1]) == "mp3":
                nombres.add(sintonia[1])
        return sorted(nombres)

    def publicadora(self, cuenta_id: int) -> Receptor | None:
        """La PC que publica de la cuenta, si tiene el control en línea (la que sube las piezas y crea emisoras)."""
        return next((r for r in self.de_cuenta(cuenta_id) if r.en_linea and r.pc.publica), None)

    def publicadora_en_linea(self, cuenta_id: int) -> bool:
        """Si la PC que publica de la cuenta tiene el control en línea (la que sube las piezas)."""
        return self.publicadora(cuenta_id) is not None

    def correr(self, corrutina) -> None:
        """Corre la corrutina en segundo plano (así un almacenamiento lento no frena el resto del control de la PC)."""
        self._seguir(asyncio.get_running_loop().create_task(corrutina))

    def pieza_lista(self, cuenta_id: int, id: str) -> None:
        """La PC de `cuenta_id` terminó de subir la pieza `id`: a cada oyente que la esperaba, su link de bajada."""
        dueno = self._cuentas.cuenta(cuenta_id)
        if dueno is None or self.piezas is None:
            return
        for r in list(self._por_pc.values()):
            pendientes = r.pendientes
            if not r.en_linea or pendientes is None or pendientes["usuario"] != dueno.usuario or id not in pendientes["ids"]:
                continue
            arranque = id in pendientes.get("arranque", ())
            bajada = self.piezas.bajada(r.pc.cuenta_id, cuenta_id, id, arranque=arranque)
            if bajada["estado"] != "falta":
                # una pieza pedida con `arranque` se empuja con `arranque: true` (y se contó como tal: dos GET con el
                # link): la PC la toca en frío con ese link, sin volver a pedirla. Un sitio viejo no lo manda.
                r.empujar_piezas([{"id": id, **bajada, **({"arranque": True} if arranque and bajada["estado"] == "lista"
                                                          else {})}])

    def pc_desconectada(self, receptor: Receptor) -> None:
        """Se cortó el control de una PC. Si era la que publica, a los oyentes que esperaban piezas suyas se les dice que
        la emisora está fuera del aire (lo que ya está en el almacenamiento lo siguen pidiendo, y lo bajan). Y se
        sueltan las reservas de voces de la PC."""
        receptor.soltar_voces()
        if not receptor.pc.publica or self.publicadora_en_linea(receptor.pc.cuenta_id):
            return
        dueno = self._cuentas.cuenta(receptor.pc.cuenta_id)
        if dueno is None:
            return
        for r in list(self._por_pc.values()):
            pendientes = r.pendientes
            if r.en_linea and pendientes is not None and pendientes["usuario"] == dueno.usuario:
                r.empujar_piezas([{"id": i, "estado": "fuera_del_aire"} for i in pendientes["ids"]])

    # --- voces ---

    def _mensaje_de_voz(self, voz: dict, url: str) -> dict:
        return {"corte": voz["corte"], "inicio_tema": voz["inicio_tema"], "inicio_voz": voz["inicio_voz"],
                "duracion": voz["duracion"], "destino": voz["destino"], "url": url}

    def voces_de(self, dueno, emisora: str) -> list[dict]:
        """Las voces vigentes de la emisora para la respuesta `emisora`, cada una con su link de bajada (que cuenta en
        las cuotas); las que no se pueden firmar (sitio cortado) no van."""
        if self.voces is None:
            return []
        resultado = []
        for voz in self.voces.vigentes(dueno.id, emisora):
            url = self.voces.bajada(voz["clave"])
            if url is not None:
                resultado.append(self._mensaje_de_voz(voz, url))
        return resultado

    def repartir_voz(self, origen: "Receptor", dueno, emisora: str, voz: dict) -> None:
        """Una voz nueva (la que devolvió `Voces.lista`): `voz` a las PC en línea sintonizadas en la emisora y a las del
        dueño (con la radio prendida), cada una con su link. No a la que la fabricó, que ya la tiene."""
        if self.voces is None:
            return
        destinatarios = {r.pc.id: r for r in self._sintonizados(dueno.usuario, emisora, origen.pc.id)}
        destinatarios.update({r.pc.id: r for r in self.de_cuenta(dueno.id) if r.en_linea and r.pc.id != origen.pc.id})
        for r in destinatarios.values():
            if _apagada(r):
                continue
            url = self.voces.bajada(voz["clave"])
            if url is None:                             # el sitio se cortó: no se firma más
                return
            r.avisar({"tipo": "voz", "usuario": dueno.usuario, "emisora": emisora, **self._mensaje_de_voz(voz, url)})

    # --- cambios en las cadenas ---

    def _sintonizados(self, usuario: str, emisora: str, salvo: int | None) -> list[Receptor]:
        """Los receptores en línea cuyo último estado dice estar en esa emisora (menos la PC `salvo`)."""
        return [r for r in self._por_pc.values()
                if r.en_linea and r.pc.id != salvo and sintonia_de(r) == (usuario, emisora)]

    def _cambio_de_cadenas(self, cuenta_id: int, que: str, nombre: str | None) -> None:
        """Reparte a las PC sintonizadas lo que cambió de una emisora ajena (lo escribió `origen`, que ya lo sabe)."""
        if que in ("cadena", "icono", "olvidada"):
            self.marcar_cambio()
        origen = _ORIGEN.get()
        if que == "olvidada":
            return
        dueno = self._cuentas.cuenta(cuenta_id)
        if dueno is None:
            return
        if que == "agenda":
            agenda = self._cadenas.agenda_de(cuenta_id, nombre)
            if agenda is None:
                return
            # la PC que publica de la dueña toma la agenda como propia (esté o no en esa emisora, y apagada o no); a las
            # operaciones las contestó el sitio (`origen` es None) y la que operó la recibe también
            for r in self.de_cuenta(cuenta_id):
                if r.en_linea and r.pc.publica and r.pc.id != origen:
                    r.avisar({"tipo": "agenda_propia", "emisora": nombre, "agenda": agenda})
            for r in self._sintonizados(dueno.usuario, nombre, origen):
                if r.pc.cuenta_id == dueno.id and r.pc.publica:         # ya recibió `agenda_propia`
                    continue
                if not self._recibe_avisos(r, dueno, nombre):
                    continue
                r.avisar({"tipo": "agenda_ajena", "usuario": dueno.usuario, "emisora": nombre, "agenda": agenda})
                if r.servida is not None and r.servida[0] == (dueno.usuario, nombre):
                    r.servida = (r.servida[0], r.servida[1], _version(agenda.get("version")))
        elif que == "cadena":
            self._cadena_nueva(dueno, origen)

    def _recibe_avisos(self, receptor: "Receptor", dueno, nombre: str) -> bool:
        """Si vale mandarle a esa PC (ya sintonizada en la emisora) lo que cambió de ella: no a una radio apagada (se
        pone al día cuando prende) ni a otra PC de la cuenta del dueño que no la pidió (la toca de su copia local)."""
        if _apagada(receptor):
            return False
        if receptor.pc.cuenta_id == dueno.id:
            return receptor.servida is not None and receptor.servida[0] == (dueno.usuario, nombre)
        return True

    def agenda_al_sintonizar(self, receptor: "Receptor") -> None:
        """La PC acaba de figurar sintonizada en otra emisora, o de prender la radio (su `estado` nuevo): si ya le
        habíamos servido esa emisora y su catálogo o su agenda cambiaron desde entonces, se los manda (hasta ahora no
        figuraba como sintonizada, o estaba apagada, y el aviso no le llegó)."""
        sintonia, servida = sintonia_de(receptor), receptor.servida
        if sintonia is None or servida is None or servida[0] != sintonia or not receptor.en_linea \
                or _apagada(receptor):
            return
        dueno = self._cuentas.por_usuario(sintonia[0])
        mensaje = self.mensaje_emisora(dueno, sintonia[1]) if dueno is not None else None
        if mensaje is None:                       # ya no está: se lo dice `_emisoras_quitadas`
            return
        agenda = mensaje["agenda"]
        version_agenda = _version((agenda or {}).get("version"))
        catalogo_nuevo = not (servida[1] is mensaje["catalogo"] or servida[1] == mensaje["catalogo"])
        agenda_nueva = agenda is not None and version_agenda != servida[2]
        if not (catalogo_nuevo or agenda_nueva):
            return
        receptor.servida = (servida[0], mensaje["catalogo"], version_agenda)
        if catalogo_nuevo:
            receptor.avisar(mensaje)
        if agenda_nueva and not catalogo_nuevo:               # la `emisora` ya trae la agenda
            receptor.avisar({"tipo": "agenda_ajena", "usuario": sintonia[0], "emisora": sintonia[1], "agenda": agenda})

    def _cadena_nueva(self, dueno, origen: int | None) -> None:
        """La cadena de `dueno` se reemplazó: a quien está en una emisora que ya no está, que se quitó; a quien está en
        una cuyo catálogo cambió, el catálogo nuevo (si no cambió no se le manda nada)."""
        nombres = set(self._cadenas.nombres_de(dueno.id))
        for r in list(self._por_pc.values()):
            sintonia = sintonia_de(r)
            if not r.en_linea or r.pc.id == origen or sintonia is None or sintonia[0] != dueno.usuario:
                continue
            if sintonia[1] not in nombres:                    # ya no está: se lo dice `_emisoras_quitadas`
                continue
            if not self._recibe_avisos(r, dueno, sintonia[1]):
                continue
            mensaje = self.mensaje_emisora(dueno, sintonia[1])
            previo = r.servida[1] if r.servida is not None and r.servida[0] == sintonia else None
            if previo is not None and (previo is mensaje["catalogo"] or previo == mensaje["catalogo"]):
                continue
            r.servida = (sintonia, mensaje["catalogo"], _version((mensaje.get("agenda") or {}).get("version")))
            r.avisar(mensaje)

    def _emisoras_quitadas(self, cuenta_id: int, nombres: list[str], usuario: str | None) -> None:
        """Esas emisoras de la cuenta dejaron de estar (cadena sin ellas o cuenta borrada): a todo receptor en línea
        que dice estar sintonizado en una, que se quitó. No depende de lo que se le haya servido antes (el sitio pudo
        reiniciarse). Una `sintonia` que nunca existió no está entre las quitadas, así que no recibe nada."""
        if usuario is None:
            dueno = self._cuentas.cuenta(cuenta_id)
            usuario = dueno.usuario if dueno is not None else None
        origen = _ORIGEN.get()
        quitadas = set(nombres)
        for r in list(self._por_pc.values()):
            sintonia = sintonia_de(r)
            if not r.en_linea or r.pc.id == origen or sintonia is None or sintonia[1] not in quitadas:
                continue
            if usuario is not None:
                if sintonia[0] != usuario:
                    continue
            elif self._cuentas.por_usuario(sintonia[0]) is not None:     # dueño desconocido: solo cuentas ya borradas
                continue
            r.servida = None
            r.avisar({"tipo": "emisora_quitada", "usuario": sintonia[0], "emisora": sintonia[1]})

    async def cerrar(self) -> None:
        self._cerrado = True
        if self._difusion is not None:
            self._difusion.cancel()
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
                self.pc_desconectada(receptor)      # `cerrar` suelta el control antes de que `atender_control` lo note
                self._seguir(asyncio.get_running_loop().create_task(receptor.cerrar()))
        self.marcar_cambio()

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
            receptor = self._por_pc[pc.id] = Receptor(pc, self._a, self._cuentas, self._cadenas, self, self._reloj,
                                                  self._contar)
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

