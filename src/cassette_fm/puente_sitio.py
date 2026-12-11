"""El puente al sitio central: esta PC se conecta (siempre hacia afuera) con el token de su cuenta, publica su cadena
y la agenda de cada emisora (si es la PC que publica), reporta su estado de receptor, recibe órdenes y sube el audio
del bus.

Un WebSocket de control permanente (`/casa/control`) y, mientras el sitio pida una calidad, uno de audio por calidad
(`/casa/audio?calidad=<kbps>`). Todo con `Authorization: Bearer <token de la PC>`; se reconecta solo. Es el protocolo 6
(el lado del sitio está en relay/cassette_relay/receptores.py): `hola` → `bienvenida` (con las versiones que el sitio
ya tiene y si tiene almacenamiento de piezas) → `cadena` y `agenda` de lo que cambió → `estado`. Las piezas de las
emisoras MP3 viajan por consultas (`consultar`: se manda un mensaje con `id` y se espera la respuesta con ese `id`) y por
dos avisos del sitio: `oyentes_mp3` (a quién se le tiene que subir) y `piezas` (una pieza pedida ya está lista).

La agenda de una emisora publicada es del sitio, y está en su reloj: la PC no manda la agenda entera (solo si el sitio no
tiene una, y entonces la pasa a su reloj con el desfase de la bienvenida) sino operaciones (`operar`: `pedido_encolado`,
`pedido_sacado`, `pedido_empezo`, `saltar`), que se encolan sin esperar y salen por el control (hasta 50 si no hay conexión;
las que esperaron más de 25 s se descartan). El sitio contesta `operacion_hecha {id, ok, error?}`, reparte la agenda nueva y
se la manda a la PC dueña como `agenda_propia`. Al conectar, la `bienvenida` de la PC que publica trae las agendas completas
de sus emisoras (`agendas_propias`, Spotify y MP3) y se aplican en el hilo del control, sin pedirlas; una versión que ya se
aplicó no se aplica de nuevo.

`pedir_piezas {usuario, emisora, ids}` lleva además, cuando el oyente va a tocar en frío la pieza del tema actual mientras se
baja (ver bajada_piezas.py), `arranque: [id]` (un id de `ids`): son dos GET con `Range` del mismo link y el sitio cuenta una
clase B y un link de la cuota por hora de más. Es un campo opcional que un sitio viejo ignora: no cambia el protocolo.

Crear emisoras desde la web (todo lo que manda el sitio es dato no confiable: ver emisora_web.py y origenes_web.py). La PC que
publica manda `origenes {carpetas: [{id, nombre}], voces: [{alias, idioma}]}` al conectarse y cuando cambian sus emisoras
(nunca rutas: el id es el `sha256` de la ruta resuelta y la PC lo vuelve a buscar al recibir el pedido). El sitio manda a esa
misma PC la orden `crear_emisora {id, nombre, spotify: <id de playlist>, peticiones?}` o `{id, nombre, carpeta: <id>, voz?, idioma?, peticiones?}`; la PC
la valida con textos fijos de error, contesta enseguida `resultado {ok}` («aceptada») y lo lento corre aparte: el resultado
llega por el `aviso` del estado y una notificación de escritorio. Son mensajes nuevos que un sitio o una PC viejos ignoran:
sigue siendo el protocolo 4.

Mutear al locutor: el sitio manda la orden `locutor {id, muteado: bool}` (de `POST /api/locutor`, solo la cuenta) y la PC la cumple
con `Radio.mutear_locutor` (se recuerda en su estado); el `estado` que manda lleva `locutor_muteado`. Tampoco cambia el protocolo.

Escuchar el receptor por WebRTC: el sitio manda la orden `webrtc {id, sdp, ice_servers}` (la oferta de la web, ya sin trickle, y los
servidores STUN/TURN que ella usó) y la PC contesta `resultado {ok: true, sdp}` con la respuesta ya con sus candidatos, o
`{ok: false, error}` con un texto fijo (ver webrtc_pc.py). La negociación puede tardar unos segundos: corre en su propio hilo para
no demorar un `sintonizar`. Tampoco cambia el protocolo: un sitio viejo no manda la orden y una PC vieja la ignora.

Protocolo 5 (tope del TURN de Cloudflare, 20wa): cada `intervalo_turn` (60 s) la PC manda `turn_bytes {bytes}` con lo que mandó por
pares de WebRTC que pasan por TURN desde el último informe (`ReceptorWebRTC.bytes_turn_desde_ultima`), solo si es mayor que 0 y
como mucho 100 000 000. El sitio los suma por mes y corta las credenciales TURN al llegar al tope. Si el control se corta con
bytes sin informar, se mandan en la próxima conexión. Un sitio con el protocolo viejo corta el `hola` de un 5, así que van juntos.

Protocolo 6 (invitaciones: gente sin cuenta que escucha con un link del dueño): la orden `webrtc` puede traer `invitacion` (el id,
entero ≥ 1) y `vence_en` (segundos que le quedan, ausente si no vence); con otra cosa en esos campos la oferta se rechaza
(`oferta inválida`). Un `sintonizar` de un invitado trae `invitacion` (el nombre, de 1 a 40) y deja un aviso «<nombre> puso
<emisora>». El sitio manda además `cortar_invitacion {id}` y, justo después de la bienvenida, `invitaciones_vigentes {ids}`
(la PC cierra las conexiones de invitados que no estén); los dos se atienden en el hilo que lee el control. El estado suma `invitados`
(`{"<id>": conexiones}`) para el centro de conexiones. Un sitio con el protocolo viejo corta el `hola` de un 6."""
import collections
import json
import logging
import math
import queue
import random
import socket
import struct
import threading
import time
import urllib.parse
import urllib.request
import uuid
from itertools import count
from collections.abc import Callable
from pathlib import Path

from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus, WebSocketException
from websockets.sync.client import connect

from cassette_fm import publicacion
from cassette_fm.ajenas import SIN_SITIO, EmisoraAjenaInexistente, SinSitio, SinSpotify
from cassette_fm.reproductores import SpotifyNoConfigurado
from cassette_fm.config import ConfigDJ
from cassette_fm.dj_publicado import publicar_dj
from cassette_fm.cuenta import _abrir as _abrir_sin_redireccion, url_puente
from cassette_fm.emisora_web import E_NO_PUBLICA, E_SIN_CREADOR
from cassette_fm.lan_server import TIPOS_IMAGEN, estado_publico, version_logo
from cassette_fm.lan_stream import CodificadorNoDisponible, SinCapacidad
from cassette_fm.radio import RadioApagada, SinEstaciones
from cassette_fm.webrtc_pc import ErrorWebRTC, SIN_WEBRTC

_log = logging.getLogger("cassette_fm")
# el log de las conexiones de websockets: en DEBUG escribe los encabezados del pedido, con el token de la PC
_log_ws = logging.getLogger("cassette_fm.puente_sitio.websocket")
_log_ws.setLevel(logging.INFO)

PROTOCOLO = 6
CALIDADES = (32, 64, 96, 160)
# lo que se espera la respuesta a un `pedir_emisora` de una orden `sintonizar` del sitio: menos que los 10 s que el sitio
# espera el resultado de la orden, así el error llega como error y no como "no respondió"
_ESPERA_PEDIDO_ORDEN = 7.0
_ESPERA_WEBRTC = 10.0          # lo que la PC espera armar una conexión WebRTC (el sitio espera 15 s la orden)
# una oferta que esperó más que esto detrás de otra ya no se arma: el sitio dejaría de esperarla antes de la respuesta (y la
# web ya cayó al stream a los 8 s); armarla dejaría un oyente fantasma que hasta podría desplazar a uno de verdad
_OFERTA_VIEJA = 5.0
_MAX_NOMBRE_INVITACION = 40
_MAX_LOGO = 4 * 1024 * 1024    # lo más grande que se baja de un logo ajeno
MAX_MENSAJE = 16 * 1024 * 1024  # lo más grande que el sitio acepta por el control
RECHAZADO = "el sitio no reconoce esta PC: registrala con `cassette registrar`"
_CONEXION_ESTABLE = 60.0       # una conexión que duró más que esto vuelve la espera al mínimo
_VUELTA_LECTURA = 0.05         # cada cuánto el control mira si hay un estado para mandar
_VUELTA_AUDIO = 0.2            # cada cuánto una conexión de audio mira si sigue pedida
_BUFFER_ENVIO_BYTES = 8192     # como en la LAN: que el atraso no se esconda en el kernel
# lo que el sitio empuja sobre emisoras de otras cadenas y sobre quién escucha: se le pasa a `PuenteSitio.al_mensaje`
_EMPUJES = ("directorio", "presencia", "agenda_ajena", "agenda_propia", "emisora_quitada", "voz")
_MAX_OPERACIONES = 50          # operaciones sobre la agenda que se guardan sin conexión con el sitio (las más nuevas)
_MAX_TURN_BYTES = 100_000_000   # lo más que se informa por TURN en un mensaje (el sitio ignora lo que pasa de esto)
_EDAD_MAXIMA_OPERACION = 25.0  # s: una operación que esperó más sin conexión ya no vale (describe un momento que pasó)
# las respuestas a una `consulta` (llevan el `id` del mensaje que contestan); `emisora` y `piezas` sin `id` son empujes
_RESPUESTAS = ("emisora", "piezas_estado", "reserva", "pieza_verificada", "piezas", "corte_reservado", "voz_subida",
               "voz_registrada", "voces")
_REFRESCO_ORIGENES = 300.0     # s: cada cuánto se revisan las carpetas aunque las emisoras no hayan cambiado


def mensaje_estado(estado: dict, seq: int, propio: str | None = None, desfase: float | None = None,
                   invitados: dict[int, int] | None = None) -> dict:
    """Lo mismo que el `/status` de la LAN (con `oyentes`: el sitio elige por eso a qué receptor hablarle), pero
    `iconos` lleva solo la versión de cada logo (el sitio pide los que no tiene). Suma la `sintonia` (de quién es la
    emisora que suena: la de otra cadena o, si no, la `propio` de esta cuenta), el `desfase_reloj` de esta PC, si el locutor está muteado (`locutor_muteado`) y las conexiones por invitación (`invitados`)."""
    usuario = estado.get("usuario") or propio
    sintonia = {"usuario": usuario, "emisora": estado["estacion"]} if estado.get("estacion") and usuario else None
    iconos = {}
    for nombre, ruta in (estado.get("iconos") or {}).items():
        version = version_logo(Path(ruta))
        if version:
            iconos[nombre] = version
    publico = estado_publico(estado)
    if "pista_publica" in estado:              # sin tags, la pista es el nombre del archivo: eso no sale de la PC
        publico["pista"] = estado["pista_publica"]
    return {"tipo": "estado", "seq": seq, **publico, "iconos": iconos, "sintonia": sintonia, "desfase_reloj": desfase,
            "locutor_muteado": estado.get("locutor_muteado") is True,
            "invitados": {str(i): n for i, n in (invitados or {}).items()}}


def url_icono(sitio: str, emisora: str, version: str) -> str:
    return f"{sitio}/casa/icono/{urllib.parse.quote(emisora, safe='')}?v={urllib.parse.quote(version)}"


def subir_icono(url: str, token: str, datos: bytes, tipo: str) -> None:
    """Sin seguir redirecciones: el pedido lleva el token de la PC y `urllib` lo reenviaría al nuevo destino."""
    pedido = urllib.request.Request(url, data=datos, method="PUT",
                                    headers={"Authorization": f"Bearer {token}", "Content-Type": tipo})
    with _abrir_sin_redireccion(pedido, timeout=15) as respuesta:
        respuesta.read()


def _empuje_de_piezas_valido(mensaje: dict) -> bool:
    """Un `piezas` sin `id`: de qué emisora de quién y una lista de piezas, cada una con su `id`."""
    piezas = mensaje.get("piezas")
    return (isinstance(mensaje.get("usuario"), str) and isinstance(mensaje.get("emisora"), str)
            and isinstance(piezas, list) and all(isinstance(p, dict) and isinstance(p.get("id"), str) for p in piezas))


def _id_de_invitacion(valor) -> bool:
    return type(valor) is int and valor >= 1


def _segundos_validos(valor) -> bool:
    return type(valor) in (int, float) and math.isfinite(valor) and valor > 0


class Espera:
    """Espera entre reintentos: se duplica hasta `maximo`, con algo de azar para no reconectar todos a la vez."""

    def __init__(self, minimo: float = 1.0, maximo: float = 30.0, azar: Callable[[], float] = random.random):
        self._minimo, self._maximo, self._azar = minimo, maximo, azar
        self._intentos = 0

    def siguiente(self) -> float:
        base = min(self._maximo, self._minimo * 2 ** self._intentos)
        self._intentos += 1
        return base * (0.5 + 0.5 * self._azar())

    def reiniciar(self) -> None:
        self._intentos = 0


class _Rechazado(Exception):
    """El sitio no aceptó el token."""


def _cortar_socket(ws) -> None:
    """Corta una conexión desde otro hilo sin esperar nada: el hilo que la usa ve el error y la cierra él."""
    if ws is None:
        return
    try:
        ws.socket.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


class _Audio:
    """Una conexión de audio de una calidad: su hilo y cómo pararla."""

    def __init__(self):
        self.parar = threading.Event()
        self.reabrir = threading.Event()      # reconectar(): se cierra y se vuelve a abrir (con el token vigente)
        self.ws = None
        self.hilo: threading.Thread | None = None



def _djs(cadena: dict) -> dict[str, dict]:
    return {e["nombre"]: e["dj"] for e in cadena["emisoras"] if isinstance(e.get("dj"), dict)}

class PuenteSitio:
    """`sitio`: `https://host[:puerto]` (el de la cuenta). `publica`: lo que dice la cuenta hasta la `bienvenida`, que
    manda (el sitio pudo pasarle la publicación a esta PC o a otra). `dj_de`: los ajustes del DJ de cada emisora."""

    def __init__(self, radio, difusores, sitio: str, token: Callable[[], str], publica: bool,
                 dj_de: Callable[[str], ConfigDJ], conectar=connect, subir=None,
                 reloj: Callable[[], float] = time.monotonic, ping_segundos: float = 20.0,
                 intervalo_estado: float = 0.5, espera_401: float = 300.0, gracia_control: float = 60.0,
                 espera: Espera | None = None, timeout_envio_audio: float = 10.0, latido_segundos: float = 120.0,
                 intervalo_publicacion: float = 5.0, espera_bienvenida: float = 10.0, usuario: str | None = None,
                 entre_cadenas: float = 11.0, hora: Callable[[], float] = time.time,
                 secreto: bytes | None = None, origenes: Callable[[], dict] | None = None, creador=None,
                 intervalo_turn: float = 60.0):
        self._radio = radio
        self._secreto = secreto                    # el de los ids de los temas (piezas.py); None: sin emisoras MP3
        self.hay_piezas = False                    # el sitio tiene almacenamiento de piezas (de la bienvenida)
        self._difusores = difusores
        self._sitio = sitio.rstrip("/")
        self._url = url_puente(self._sitio)
        self._token = token
        self._dj_de = dj_de
        self._conectar = conectar
        self._subir = subir or subir_icono
        self._reloj = reloj
        self._hora = hora                          # la hora de pared, para medir el desfase con la del sitio
        self._ping = ping_segundos
        self._intervalo_estado = intervalo_estado
        self._espera_401 = espera_401
        self._gracia_control = gracia_control
        self._espera = espera or Espera()
        self._timeout_envio = timeout_envio_audio
        self._intervalo_turn = intervalo_turn         # cada cuánto se informan al sitio los bytes que pasaron por TURN
        self._turn_sin_enviar = 0                     # bytes por TURN leídos que no llegaron a salir (el control se cortó)
        self._latido = latido_segundos               # Render duerme el sitio tras 15 min sin mensajes entrantes
        self._intervalo_publicacion = intervalo_publicacion
        self._espera_bienvenida = espera_bienvenida
        # el sitio corta el control si recibe dos cadenas a menos de 10 s: se espera un poco más (la red puede acercarlas)
        self._entre_cadenas = entre_cadenas
        self._ultima_cadena: float | None = None  # cuándo se mandó la última cadena (con `reloj`)
        self._ultimo_envio = 0.0
        self._parar = threading.Event()
        self._despertar = threading.Event()      # reconectar() corta la espera entre intentos
        self._lock = threading.Lock()
        self._envio = threading.Lock()           # un mensaje a la vez por el control
        self._ws = None                          # la conexión de control abierta, si hay
        self._desde: float | None = None
        self._error: str | None = None
        self._cambio = threading.Event()         # hay un estado nuevo para mandar
        self._revisar = threading.Event()        # algo cambió en la radio: revisar si cambió lo publicado
        self._ordenes: queue.Queue = queue.Queue()
        self._webrtc_ordenes: queue.Queue = queue.Queue()   # aparte: armar una conexión tarda y no demora un "sintonizar"
        self._logos: queue.Queue = queue.Queue()  # aparte de las órdenes: un PUT lento no demora un "sintonizar"
        self._logos_pendientes: set[str] = set()
        self._hilos: list[threading.Thread] = []
        self._audios: dict[int, _Audio] = {}     # calidades pedidas por el sitio, con su conexión
        self._control_caido_desde: float | None = None
        self._usuario = usuario
        self._publica = publica
        self.desfase_reloj: float | None = None  # hora del sitio − hora de esta PC (de la última bienvenida)
        # lo que el sitio tiene publicado (según la bienvenida y lo que se le mandó después): solo el hilo del control
        self._sitio_cadena: str | None = None
        self._sitio_agendas: dict[str, str] = {}
        self._cadena_cache: tuple | None = None  # (lo que la define, la cadena): no rearmarla si no cambió
        self._cadena_pesada: str | None = None   # la versión que no se pudo mandar por pesada (no se reintenta)
        # el `dj` de cada emisora de la última cadena que el sitio tiene de esta PC: con él (y no con la config local, que puede
        # haber cambiado sin republicarse) arma su plan el dueño, igual que los oyentes
        self._dj_enviado: dict[str, dict] = {}
        self._publicados: frozenset[str] = frozenset()   # las emisoras de la última cadena que el sitio tiene de esta PC
        # emisoras ajenas: lo conecta el servicio
        self.al_mensaje: Callable[[dict], None] | None = None   # recibe lo que el sitio empuja (`_EMPUJES` y `emisora`)
        self.ubicacion: Callable[[], tuple[float, float] | None] | None = None   # la del servicio DJ (`UbicacionDelDJ`)
        self.zona: Callable[[], str | None] | None = None        # la zona horaria de esta PC (`dj_publicado.zona_local`)
        self.ajenas = None                                       # `Ajenas`: las órdenes de sintonizar emisoras de otros
        # se conectó (True, con la bienvenida y lo publicado) o se cortó (False) el control: lo conecta el servicio para que la
        # radio elija entre el DJ de siempre y el compartido; corre en el hilo del control, sin demorarlo
        self.al_conexion: Callable[[bool], None] | None = None
        # piezas (los conecta el servicio): a quién le tiene que subir (las emisoras MP3 propias con oyentes en otra PC) y
        # las piezas pedidas que el sitio dice que ya están listas; los dos corren en el hilo de las órdenes
        self.al_oyentes_mp3: Callable[[frozenset[str]], None] | None = None
        self.al_piezas: Callable[[dict], None] | None = None
        # crear emisoras desde la web (los conecta el servicio): `origenes()` arma el mensaje de qué se puede crear y
        # `creador` (`CreadorWeb`) atiende las órdenes `crear_emisora`
        self.origenes = origenes
        self.creador = creador
        self.webrtc = None                       # `ReceptorWebRTC` (lo conecta el servicio): atiende las órdenes `webrtc`
        self._origenes_firma: tuple | None = None     # las emisoras con las que se armó lo último (solo el hilo del control)
        self._origenes_hora = 0.0
        self._origenes_enviado: str | None = None
        self._ws_sesion = None                   # el control, ya con la bienvenida (antes no se le pide nada al sitio)
        # consultas en curso por id: (se espera, dónde queda la respuesta, el tipo de respuesta) (bajo `_lock`)
        self._esperas: dict[str, tuple[threading.Event, list, str]] = {}
        # orden de llegada al control (solo su hilo lo usa): un empuje de la agenda de una emisora que llegó antes que
        # la respuesta a su último `pedir_emisora` es más viejo que lo que esa respuesta trajo y no se aplica
        self._llegadas = count()
        self._ultima_respuesta: tuple[tuple, int] | None = None
        # agenda compartida: las operaciones por mandar, las mandadas que el sitio todavía no contestó (por id) y la última
        # versión que se tiene de la agenda de cada emisora propia (bajo `_lock`)
        self._operaciones: collections.deque = collections.deque(maxlen=_MAX_OPERACIONES)     # (cuándo se encoló, la operación)
        self._pendientes: collections.OrderedDict[str, dict] = collections.OrderedDict()
        self._agenda_vista: dict[str, str] = {}

    # --- ciclo de vida ---

    def iniciar(self) -> None:
        self._radio.escuchar_cambios(self._al_cambiar)
        for nombre, objetivo in (("sitio-control", self._bucle_control), ("sitio-ordenes", self._bucle_ordenes),
                                 ("sitio-webrtc", self._bucle_webrtc), ("sitio-logos", self._bucle_logos)):
            hilo = threading.Thread(target=objetivo, daemon=True, name=nombre)
            hilo.start()
            self._hilos.append(hilo)

    def cerrar(self) -> None:
        self._parar.set()
        self._despertar.set()
        self._ordenes.put(None)
        self._webrtc_ordenes.put(None)
        self._logos.put(None)
        self._cerrar_control()
        for audio in self._pedir_calidades(set()):
            audio.hilo.join(timeout=5)
        for hilo in self._hilos:
            hilo.join(timeout=5)

    def reconectar(self) -> None:
        """Corta las conexiones y vuelve a conectar enseguida (con lo que devuelva `token` en ese momento)."""
        self._despertar.set()
        self._cerrar_control()
        with self._lock:
            audios = list(self._audios.values())
        for audio in audios:
            audio.reabrir.set()
            _cortar_socket(audio.ws)          # aunque esté trabada en un envío

    def info(self) -> dict:
        with self._lock:
            subiendo = sorted(k for k, a in self._audios.items() if a.ws is not None)
            hace = self._reloj() - self._desde if self._desde is not None else None
            return {"conectado": self._ws is not None, "conectado_hace": hace, "error": self._error,
                    "subiendo": subiendo, "usuario": self._usuario, "publica": self._publica,
                    "piezas": self.hay_piezas}

    def conectado(self) -> bool:
        """Hay control con el sitio y ya llegó su bienvenida: se le puede pedir cosas."""
        with self._lock:
            return self._ws_sesion is not None

    def usuario(self) -> str | None:
        """El usuario de la cuenta de esta PC (el de la bienvenida, o el de la cuenta hasta entonces)."""
        with self._lock:
            return self._usuario

    def operar(self, op: dict) -> None:
        """Encola una operación sobre la agenda de una emisora compartida (`op`, `emisora` y lo suyo; `usuario`: el dueño de
        la emisora, o None si es de esta cuenta) y vuelve enseguida: la manda el hilo del control, y sin conexión espera (se
        guardan las últimas 50). El sitio contesta con `operacion_hecha`; si no la hizo, la radio se entera."""
        with self._lock:
            self._operaciones.append((self._reloj(), dict(op)))

    def _al_cambiar(self) -> None:
        self._cambio.set()
        self._revisar.set()

    # --- control ---

    def _encabezados(self) -> dict:
        return {"Authorization": f"Bearer {self._token()}"}

    def _abrir(self, ruta: str):
        try:
            return self._conectar(self._url + ruta, additional_headers=self._encabezados(), open_timeout=10,
                                  ping_interval=self._ping, ping_timeout=self._ping, close_timeout=2,
                                  compression=None, proxy=None, legacy=True, logger=_log_ws)
        except InvalidStatus as e:
            if e.response.status_code in (401, 403):
                raise _Rechazado(RECHAZADO) from None
            raise

    def _bucle_control(self) -> None:
        caido_desde: float | None = None
        while not self._parar.is_set():
            try:
                ws = self._abrir("/casa/control")
            except _Rechazado as e:
                if self._error != str(e):
                    _log.error("puente al sitio: %s", e)
                with self._lock:
                    self._error = str(e)
                self._esperar(self._espera_401)
                continue
            except (OSError, TimeoutError, InvalidHandshake, WebSocketException) as e:
                if caido_desde is None:
                    caido_desde = self._reloj()
                    _log.warning("puente al sitio: no se pudo conectar con el sitio (%s); se reintenta", e)
                else:
                    _log.debug("puente al sitio: reintento fallido (%s)", e)
                with self._lock:
                    self._error = f"no se pudo conectar con el sitio: {e}"
                self._esperar(self._espera.siguiente())
                continue
            inicio = self._reloj()
            if caido_desde is not None:
                _log.info("puente al sitio: conectado de nuevo al sitio después de %.0f s", inicio - caido_desde)
            else:
                _log.info("puente al sitio: conectado al sitio")
            with self._lock:
                self._ws, self._desde, self._error = ws, inicio, None
                self._control_caido_desde = None
            try:
                self._sesion(ws)
            except Exception:
                _log.exception("puente al sitio: error inesperado en el control; se reconecta")
            finally:
                with self._lock:
                    self._ws = self._ws_sesion = self._desde = None
                    self._control_caido_desde = self._reloj()
                    for evento, *_ in self._esperas.values():       # los pedidos en curso no esperan una respuesta que no viene
                        evento.set()
                self._sin_control()
                ws.close()
            if self._parar.is_set():
                break
            caido_desde = self._reloj()
            _log.warning("puente al sitio: se cortó la conexión con el sitio; se reintenta")
            if caido_desde - inicio >= _CONEXION_ESTABLE:
                self._espera.reiniciar()
            if not self._despertar.is_set():
                self._esperar(self._espera.siguiente())

    def _avisar_conexion(self, conectado: bool) -> None:
        if self.al_conexion is not None:
            self._llamar("conexión", self.al_conexion, conectado)

    def _sin_control(self) -> None:
        self._avisar_conexion(False)
        self._entregar_oyentes_mp3(frozenset())        # el sitio no repite una lista vacía al reconectar: se da por idos
        ajenas = self.ajenas
        if ajenas is not None:
            try:
                ajenas.sin_control()
            except Exception:
                _log.exception("puente al sitio: error al avisar que se cortó el control")

    def _esperar(self, segundos: float) -> None:
        self._despertar.wait(segundos)
        self._despertar.clear()

    def _cerrar_control(self) -> None:
        with self._lock:
            ws = self._ws
        if ws is not None:
            ws.close()

    def _sesion(self, ws) -> None:
        seq = 0
        try:
            antes = self._hora()
            self._mandar(ws, {"tipo": "hola", "protocolo": PROTOCOLO, "calidades": list(CALIDADES)})
            esperada = self._esperar_bienvenida(ws)
            if esperada is None:
                return
            bienvenida, llegada = esperada
            self._saludo(bienvenida, antes, llegada)
            with self._lock:
                self._ws_sesion = ws
            if self.ajenas is not None:           # lo que cambió con el control caído (agenda, emisora quitada)
                self._ordenes.put((ws, {"tipo": "resincronizar"}))
            self._cambio.clear()
            self._revisar.clear()
            self._origenes_firma = self._origenes_enviado = None      # al conectar se vuelve a mandar
            with self._lock:
                self._pendientes.clear()          # lo mandado por una conexión anterior ya no se va a contestar
            self._tomar_agendas_propias(bienvenida)
            self._publicar(ws)                   # antes del estado: el sitio pide los logos de lo que ya tiene
            self._avisar_conexion(True)
            self._publicar_origenes(ws)
            self._mandar_operaciones(ws)          # después de la agenda: el sitio no acepta operaciones sobre lo que no tiene
            seq += 1
            self._mandar(ws, self._estado(seq))
            ultimo = revisado = ultimo_turn = self._reloj()
            oyentes = self._radio.oyentes()
            invitados = self._invitados()
            while not self._parar.is_set():
                try:
                    crudo = ws.recv(timeout=_VUELTA_LECTURA)
                except TimeoutError:
                    crudo = None
                mensaje = self._leer(crudo) if crudo is not None else None
                if mensaje is not None:
                    if mensaje["tipo"] == "bienvenida":
                        _log.warning("puente al sitio: una segunda bienvenida; se ignora")
                    else:
                        self._atender(ws, mensaje)
                self._mandar_operaciones(ws)
                ahora = self._reloj()
                # con cada cambio de la radio (con el mismo respiro que el estado) y, si no, cada tanto: un rescan o un
                # pedido que cambia la agenda no siempre avisan
                if ((self._revisar.is_set() and ahora - revisado >= self._intervalo_estado)
                        or ahora - revisado >= self._intervalo_publicacion):
                    self._revisar.clear()
                    revisado = ahora
                    if self._publicar(ws):
                        self._cambio.set()
                        ultimo = float("-inf")   # el estado sale ya: con la cadena nueva, el sitio pide sus logos
                    self._publicar_origenes(ws)
                    # un oyente de la LAN que entra o sale no avisa como cambio de la radio, y el sitio elige por los
                    # oyentes a qué receptor hablarle
                    if (ahora_oyentes := self._radio.oyentes()) != oyentes:
                        oyentes = ahora_oyentes
                        self._cambio.set()
                    # quién está colgado de cada invitación (aunque el total no cambie) es lo que ve el centro de conexiones
                    if (ahora_invitados := self._invitados()) != invitados:
                        invitados = ahora_invitados
                        self._cambio.set()
                if self._cambio.is_set() and self._reloj() - ultimo >= self._intervalo_estado:
                    self._cambio.clear()
                    seq += 1
                    self._mandar(ws, self._estado(seq))
                    ultimo = self._reloj()
                if self._reloj() - ultimo_turn >= self._intervalo_turn:
                    ultimo_turn = self._reloj()
                    self._informar_turn(ws)
                if self._reloj() - self._ultimo_envio >= self._latido:
                    self._mandar(ws, {"tipo": "latido"})
        except ConnectionClosed:
            pass

    def _informar_turn(self, ws) -> None:
        """Manda `turn_bytes` con lo que pasó por TURN desde el último informe, si es mayor que 0 y como mucho
        `_MAX_TURN_BYTES`. Sin receptor WebRTC (o sin aiortc) no hay nada que leer. Si el control se corta al mandarlo, los
        bytes quedan para la próxima conexión."""
        webrtc = self.webrtc
        if webrtc is None or not webrtc.disponible:
            return
        try:
            cantidad = self._turn_sin_enviar + webrtc.bytes_turn_desde_ultima()
        except Exception as e:
            _log.warning("puente al sitio: no se pudo leer lo que pasó por TURN (%s)", type(e).__name__)
            return
        self._turn_sin_enviar = 0
        if cantidad <= 0:
            return
        mandar = min(cantidad, _MAX_TURN_BYTES)
        self._turn_sin_enviar = cantidad - mandar      # lo que no entra en un mensaje sale en los siguientes: nunca se descarta
        try:
            self._mandar(ws, {"tipo": "turn_bytes", "bytes": mandar})
        except (ConnectionClosed, OSError):
            self._turn_sin_enviar = cantidad
            raise

    def _mandar_operaciones(self, ws) -> None:
        """Manda las operaciones encoladas (de a una, con un id nuevo y `usuario` de esta cuenta si no traen otro), salvo las
        que esperaron más de `_EDAD_MAXIMA_OPERACION` s (se descartan). Si se corta el control en medio, la que no salió
        vuelve al principio de la cola."""
        while True:
            with self._lock:
                if not self._operaciones:
                    return
                cuando, op = self._operaciones.popleft()
                if self._reloj() - cuando > _EDAD_MAXIMA_OPERACION:
                    _log.debug("puente al sitio: se descarta la operación %r de %r, que esperó %.0f s sin conexión",
                               op.get("op"), str(op.get("emisora"))[:40], self._reloj() - cuando)
                    continue
                propio = self._usuario
                ident = uuid.uuid4().hex
                self._pendientes[ident] = op
                while len(self._pendientes) > 2 * _MAX_OPERACIONES:
                    self._pendientes.popitem(last=False)
            try:
                self._mandar(ws, {**op, "tipo": "operacion", "id": ident,
                                  "usuario": op.get("usuario") or propio})
            except (ConnectionClosed, OSError):
                with self._lock:
                    self._pendientes.pop(ident, None)
                    if len(self._operaciones) < _MAX_OPERACIONES:
                        self._operaciones.appendleft((cuando, op))
                raise

    def _tomar_agendas_propias(self, bienvenida: dict) -> None:
        """La PC que publica toma las agendas completas de sus emisoras que trae la bienvenida (`agendas_propias`: lo que
        dejaron los pedidos del público mientras esta PC no estaba), en el hilo del control y antes de atender nada más: lo que
        llegue después es más nuevo."""
        with self._lock:
            if not self._publica:
                return
        agendas = bienvenida.get("agendas_propias")
        if not isinstance(agendas, dict):
            return
        for nombre, agenda in agendas.items():
            if isinstance(nombre, str) and isinstance(agenda, dict) and self._agenda_nueva(nombre, agenda):
                self._llamar("agenda_propia", lambda a, nombre=nombre: self._radio.actualizar_propia(nombre, a), agenda)

    def _agenda_nueva(self, nombre: str, agenda: dict) -> bool:
        """Si la versión de la agenda de `nombre` es distinta de la última que se aplicó (y la recuerda como la última). Una
        igual (el eco de lo que ya se tiene, o la de una reconexión sin cambios) no se aplica de nuevo."""
        version = agenda.get("version")
        if not isinstance(version, str):
            return False
        with self._lock:
            if self._agenda_vista.get(nombre) == version:
                return False
            self._agenda_vista[nombre] = version
            return True

    def _estado(self, seq: int) -> dict:
        with self._lock:
            propio = self._usuario
        return mensaje_estado(self._radio.estado(), seq, propio, self.desfase_reloj, self._invitados())

    def _invitados(self) -> dict[int, int]:
        """Las conexiones de invitados por invitación; vacío sin WebRTC (o si no se puede leer)."""
        webrtc = self.webrtc
        if webrtc is None or not webrtc.disponible:
            return {}
        try:
            return webrtc.invitados()
        except Exception as e:
            _log.warning("puente al sitio: no se pudo leer los invitados conectados (%s)", type(e).__name__)
            return {}

    def _esperar_bienvenida(self, ws) -> tuple[dict, float] | None:
        """La bienvenida y la hora (de pared) a la que llegó. Lo que llegue antes se atiende igual; sin bienvenida a
        tiempo, se corta y se reintenta."""
        fin = self._reloj() + self._espera_bienvenida
        while not self._parar.is_set() and self._reloj() < fin:
            try:
                crudo = ws.recv(timeout=_VUELTA_LECTURA)
            except TimeoutError:
                continue
            mensaje = self._leer(crudo)
            if mensaje is None:
                continue
            if mensaje["tipo"] == "bienvenida":
                return mensaje, self._hora()
            self._atender(ws, mensaje)
        if not self._parar.is_set():
            _log.warning("puente al sitio: el sitio no mandó la bienvenida en %.0f s; se reconecta",
                         self._espera_bienvenida)
        return None

    def _saludo(self, bienvenida: dict, antes: float, llegada: float) -> None:
        """La bienvenida: quién es esta PC para el sitio, la hora del sitio y las versiones que ya tiene publicadas.
        `antes` y `llegada`: la hora de esta PC al mandar el `hola` y al llegar la bienvenida; el sitio puso su hora a
        mitad de camino, así que el desfase es `hora − (antes + llegada) / 2`."""
        hora = bienvenida.get("hora")
        if isinstance(hora, (int, float)) and not isinstance(hora, bool) and math.isfinite(hora):
            self.desfase_reloj = hora - (antes + llegada) / 2
        usuario, publica = bienvenida.get("usuario"), bienvenida.get("publica")
        self.hay_piezas = bienvenida.get("piezas") is True
        with self._lock:
            # lo que se aplicó antes de este corte ya no vale como «lo que se tiene»: mientras el control estuvo caído la agenda
            # local pudo cambiar (un salto solo local, una operación que se descartó) y el sitio es el árbitro; la PC vuelve a
            # tomar la que trae la bienvenida aunque su versión no haya cambiado (`actualizar_propia` no hace nada si coincide)
            self._agenda_vista.clear()
            if isinstance(usuario, str):
                self._usuario = usuario
            cambio_publica = isinstance(publica, bool) and publica != self._publica
            if isinstance(publica, bool):
                self._publica = publica
        if cambio_publica:
            self._avisar_republicada()
        cadena, agendas = bienvenida.get("cadena"), bienvenida.get("agendas")
        self._sitio_cadena = cadena if isinstance(cadena, str) else None
        self._sitio_agendas = ({k: v for k, v in agendas.items() if isinstance(k, str) and isinstance(v, str)}
                               if isinstance(agendas, dict) else {})

    # --- publicación ---

    def _publicar(self, ws) -> bool:
        """Manda la cadena y las agendas que el sitio no tiene. True si mandó una cadena nueva. Una PC que no publica
        no manda nada."""
        with self._lock:
            publica = self._publica
        if not publica:
            return False
        estaciones = self._radio.estaciones()
        cadena = self._cadena(estaciones)
        nueva = False
        if cadena["version"] == self._sitio_cadena:
            self._dj_enviado = _djs(cadena)
            self._fijar_publicados(frozenset(e["nombre"] for e in cadena["emisoras"]))   # el sitio ya la tiene
        else:
            if self._ultima_cadena is not None and self._reloj() - self._ultima_cadena < self._entre_cadenas:
                return False                  # sale en una próxima revisión; sus agendas, recién con ella
            if cadena["version"] == self._cadena_pesada:
                return False                  # ya se vio que no entra: no se vuelve a armar el texto en cada revisión
            texto = json.dumps({"tipo": "cadena", **cadena}, ensure_ascii=False)
            peso = len(texto.encode("utf-8"))
            if peso >= MAX_MENSAJE:
                self._cadena_pesada = cadena["version"]
                _log.error("puente al sitio: la cadena pesa %.1f MB y el sitio acepta hasta %d MB: no se publica "
                           "(ni las agendas); sacá emisoras o achicá las playlists más largas", peso / 2 ** 20,
                           MAX_MENSAJE // 2 ** 20)
                return False                  # sin la cadena en el sitio, las agendas de sus emisoras no valen
            self._mandar_texto(ws, texto)
            self._ultima_cadena = self._reloj()
            self._sitio_cadena = cadena["version"]
            nombres = {e["nombre"] for e in cadena["emisoras"]}
            self._dj_enviado = _djs(cadena)
            self._fijar_publicados(frozenset(nombres))
            self._sitio_agendas = {n: v for n, v in self._sitio_agendas.items() if n in nombres}
            nueva = True
            _log.info("puente al sitio: se publicó la cadena (%d emisoras)", len(nombres))
        for nombre, agenda in publicacion.agendas(estaciones, self._secreto_de_piezas()).items():
            if nombre not in self._sitio_agendas:     # la agenda de lo publicado es del sitio: solo se manda si no tiene una
                agenda = self._al_reloj_del_sitio(agenda)
                self._mandar(ws, {"tipo": "agenda", "emisora": nombre, **agenda})
                self._sitio_agendas[nombre] = agenda["version"]
                with self._lock:
                    self._agenda_vista[nombre] = agenda["version"]
        return nueva

    def _al_reloj_del_sitio(self, agenda: dict) -> dict:
        """La agenda de esta PC (`{"version", "corrimiento", "pedidos"}`, en su reloj) en el reloj del sitio, que es el de toda
        agenda compartida: lo que se corre la hora de acá al sitio (`desfase_reloj`) se suma al corrimiento y a los inicios. Con
        la versión de lo nuevo."""
        desfase = self.desfase_reloj
        if not desfase:
            return agenda
        contenido = {"corrimiento": agenda["corrimiento"] + desfase,
                     "pedidos": [{**p, "inicio": p["inicio"] + desfase} for p in agenda["pedidos"]]}
        return {"version": publicacion.version(contenido), **contenido}

    def _publicar_origenes(self, ws) -> None:
        """Manda `origenes` (qué carpetas y voces se pueden usar para crear una emisora desde la web) si cambió. Solo la PC
        que publica. Se vuelve a armar cuando cambian las emisoras (después de un rescan) y cada `_REFRESCO_ORIGENES` s; no
        en cada revisión, porque mira el disco."""
        with self._lock:
            publica = self._publica
        if not publica or self.origenes is None:
            return
        ahora = self._reloj()
        firma = tuple((e.nombre, len(e.pistas)) for e in self._radio.estaciones())
        if firma == self._origenes_firma and ahora - self._origenes_hora < _REFRESCO_ORIGENES:
            return
        self._origenes_firma, self._origenes_hora = firma, ahora
        try:
            texto = json.dumps({"tipo": "origenes", **self.origenes()}, ensure_ascii=False)
        except Exception:
            _log.exception("puente al sitio: no se pudo armar qué emisoras se pueden crear desde la web")
            return
        if texto != self._origenes_enviado:
            self._mandar_texto(ws, texto)
            self._origenes_enviado = texto

    def _fijar_publicados(self, nombres: frozenset[str]) -> None:
        """Lo que esta PC tiene publicado cambió: la radio revisa si la emisora que suena pasa a ser compartida (o deja de
        serlo)."""
        if nombres != self._publicados:
            self._publicados = nombres
            self._avisar_republicada()

    def _avisar_republicada(self) -> None:
        try:
            self._radio.republicada()
        except Exception:
            _log.exception("puente al sitio: error al avisar a la radio lo que se publicó")

    def _cadena(self, estaciones) -> dict:
        """La cadena de estas estaciones; la anterior si nada de lo que la define cambió (armarla y su versión cuestan
        con playlists largas, y se revisa seguido). Las tuplas de temas se comparan primero por identidad."""
        secreto = self._secreto_de_piezas()
        ubicacion = self.ubicacion() if self.ubicacion is not None else None
        zona = self.zona() if self.zona is not None else None
        clave = (secreto is not None, ubicacion, zona,
                 *((e.nombre, e.pistas, publicar_dj(self._dj_de(e.nombre), None), e.publicar, e.peticiones)
                   for e in estaciones if e.fuente in ("spotify", "carpeta")))
        if self._cadena_cache is None or self._cadena_cache[0] != clave:
            self._cadena_cache = (clave, publicacion.cadena(estaciones, self._dj_de, secreto, ubicacion, zona))
        return self._cadena_cache[1]

    def _secreto_de_piezas(self) -> bytes | None:
        """El secreto de los ids solo si el sitio tiene dónde guardar las piezas: sin él las emisoras de carpetas no se
        publican (`publicacion` lo avisa en el log una vez)."""
        return self._secreto if self.hay_piezas else None

    def _mandar(self, ws, mensaje: dict) -> None:
        self._mandar_texto(ws, json.dumps(mensaje, ensure_ascii=False))

    def _mandar_texto(self, ws, texto: str) -> None:
        with self._envio:
            ws.send(texto)
            self._ultimo_envio = self._reloj()

    def _leer(self, crudo) -> dict | None:
        if isinstance(crudo, bytes):
            _log.warning("puente al sitio: el sitio mandó datos binarios por el control; se ignoran")
            return None
        try:
            mensaje = json.loads(crudo)
            mensaje["tipo"]
        except (ValueError, TypeError, KeyError):
            _log.warning("puente al sitio: mensaje del sitio que no se entiende; se ignora")
            return None
        return mensaje

    def _atender(self, ws, mensaje: dict) -> None:
        tipo = mensaje["tipo"]
        if tipo in ("sintonizar", "siguiente", "anterior", "saltar", "crear_emisora", "locutor"):
            self._ordenes.put((ws, mensaje))
        elif tipo == "webrtc":
            self._webrtc_ordenes.put((ws, mensaje, self._reloj()))
        elif tipo in ("cortar_invitacion", "invitaciones_vigentes"):
            # acá mismo, en el hilo que lee el control (no bloquea: el receptor solo marca y avisa a su loop): en la cola de
            # órdenes quedarían detrás de un `sintonizar` lento, y la lista de vigentes de una reconexión podría llegar después
            # de la oferta de una invitación nueva (que viene detrás de ella en el control) y cerrarla
            self._invitaciones(mensaje)
        elif tipo == "pedir_icono":
            nombre = mensaje.get("estacion")
            if isinstance(nombre, str) and nombre not in self._logos_pendientes:
                self._logos_pendientes.add(nombre)    # el mismo logo pedido dos veces se sube una
                self._logos.put(nombre)
        elif tipo == "demanda":
            self._demanda(mensaje)
        elif tipo in _RESPUESTAS:
            self._respuesta(ws, mensaje)
        elif tipo == "operacion_hecha":
            self._ordenes.put((ws, mensaje, next(self._llegadas)))
        elif tipo == "oyentes_mp3":
            self._ordenes.put((ws, mensaje, next(self._llegadas)))
        elif tipo in _EMPUJES:
            self._ordenes.put((ws, mensaje, next(self._llegadas)))    # a su hilo: actualizar la radio puede tardar
        else:
            _log.warning("puente al sitio: tipo de mensaje desconocido %r; se ignora", str(tipo)[:40])

    # --- emisoras de otras cadenas ---

    def publica_emisora(self, nombre: str) -> bool:
        """Esta PC publica y `nombre` está en la última cadena que se publicó (sus salteos son locales, no de la
        agenda compartida). Sin tomar locks: la radio la llama con el suyo tomado."""
        return self._publica and nombre in self._publicados

    def dj_enviado(self, nombre: str) -> dict | None:
        """El `dj` que el sitio tiene de la emisora propia `nombre` (el de la última cadena que aceptó); None si no la tiene.
        Sin tomar locks."""
        return self._dj_enviado.get(nombre)

    def pedir_emisora(self, usuario: str, nombre: str, timeout: float = 10.0) -> dict:
        """Le pide al sitio el catálogo y la agenda de una emisora de la cadena de `usuario` y espera su `emisora`.
        `SinSitio` si no hay control o el sitio no contesta a tiempo. No desde el hilo del control (que es el que
        entrega la respuesta)."""
        return self.consultar({"tipo": "pedir_emisora", "usuario": usuario, "emisora": nombre}, "emisora", timeout)

    def consultar(self, mensaje: dict, respuesta: str, timeout: float = 10.0) -> dict:
        """Le manda `mensaje` al sitio con un `id` nuevo y espera el mensaje de tipo `respuesta` con ese `id`. `SinSitio`
        si no hay control (o se corta mientras se espera) o el sitio no contesta a tiempo. No desde el hilo del control
        (que es el que entrega la respuesta)."""
        ident = uuid.uuid4().hex
        espera: tuple[threading.Event, list, str] = (threading.Event(), [], respuesta)
        with self._lock:
            ws = self._ws_sesion
            if ws is None:
                raise SinSitio()
            self._esperas[ident] = espera
        try:
            try:
                self._mandar(ws, {**mensaje, "id": ident})
            except (ConnectionClosed, OSError):
                raise SinSitio() from None
            espera[0].wait(timeout)
            if not espera[1]:                       # si la respuesta llegó justo al vencer el timeout, se usa igual
                raise SinSitio()
            return espera[1][0]
        finally:
            with self._lock:
                self._esperas.pop(ident, None)

    # --- las voces compartidas (todo lo que se le dice al sitio de ellas está en esta sección) ---
    #
    # `usuario` es el dueño de la emisora. Los instantes van en hora del sitio. Los pedidos con respuesta esperan
    # `timeout` s y lanzan `SinSitio` sin control o sin respuesta a tiempo; no se llaman desde el hilo del control.

    def reservar_corte(self, usuario: str, emisora: str, corte: str, inicio_tema: float, extra: bool = False,
                       timeout: float = 10.0) -> dict:
        """`corte_reservado`: `{ok: true, recientes, vence}` al que gana el corte, o `{ok: false, estado, hasta?}`. `extra`:
        el corte de `cassette dj ahora` (solo el dueño)."""
        datos = {"id": corte, "inicio_tema": inicio_tema, **({"extra": True} if extra else {})}
        return self.consultar({"tipo": "reservar_corte", "usuario": usuario, "emisora": emisora, "corte": datos},
                              "corte_reservado", timeout)

    def subir_voz(self, usuario: str, emisora: str, corte: str, tamano: int, timeout: float = 10.0) -> dict:
        """`voz_subida`: `{ok: true, subida: {url, encabezados}}` (el PUT lleva exactamente esos encabezados y `tamano`
        bytes; el link dura 60 s) o `{ok: false, estado}`."""
        return self.consultar({"tipo": "subir_voz", "usuario": usuario, "emisora": emisora, "corte": corte,
                               "tamano": tamano}, "voz_subida", timeout)

    def voz_lista(self, usuario: str, emisora: str, corte: str, inicio_voz: float, duracion: float,
                  usados: list[str], timeout: float = 10.0) -> dict:
        """`voz_registrada`: `{ok, estado}` con `estado` en `ok`, `no_llego` (el clip todavía no se ve: se reintenta en 2 s),
        `vencida`, `invalida` o `tope`."""
        return self.consultar({"tipo": "voz_lista", "usuario": usuario, "emisora": emisora, "corte": corte,
                               "inicio_voz": inicio_voz, "duracion": duracion, "usados": list(usados)},
                              "voz_registrada", timeout)

    def pedir_voces(self, usuario: str, emisora: str, timeout: float = 10.0) -> dict:
        """`voces`: `{ok: true, voces: [...]}` con las voces vigentes de la emisora (cada una con su link, como en `voz`) o
        `{ok: false, estado}`. Para el dueño, que no recibe las voces en la respuesta `emisora`."""
        return self.consultar({"tipo": "pedir_voces", "usuario": usuario, "emisora": emisora}, "voces", timeout)

    def soltar_corte(self, usuario: str, emisora: str, corte: str) -> None:
        """Avisa que no se va a entregar la voz de un corte reservado (así lo puede tomar otro). Sin respuesta, y sin falla
        si no hay conexión: el sitio ya suelta solo las reservas de una PC que se desconecta."""
        with self._lock:
            ws = self._ws_sesion
        if ws is None:
            return
        try:
            self._mandar(ws, {"tipo": "soltar_corte", "usuario": usuario, "emisora": emisora, "corte": corte})
        except (ConnectionClosed, OSError):
            pass

    def _respuesta(self, ws, mensaje: dict) -> None:
        """`emisora`, `piezas_estado`, `reserva`, `pieza_verificada`, `piezas` y las de las voces (`corte_reservado`,
        `voz_subida`, `voz_registrada` y `voces`): con `id` son la respuesta a una consulta
        (quien espera la recibe; si nadie, o es de otro tipo del que espera, se ignora); sin `id`, un empuje del sitio:
        la emisora sintonizada que cambió de catálogo, o piezas pedidas que ya están listas."""
        ident, tipo = mensaje.get("id"), mensaje["tipo"]
        if ident is None:
            if tipo in ("emisora", "piezas"):
                self._ordenes.put((ws, mensaje, next(self._llegadas)))
            return
        if tipo == "emisora":
            self._ultima_respuesta = ((mensaje.get("usuario"), mensaje.get("emisora")), next(self._llegadas))
        with self._lock:
            espera = self._esperas.get(ident) if isinstance(ident, str) else None
            if espera is not None and espera[2] == tipo:
                espera[1].append(mensaje)
                espera[0].set()

    def _entregar(self, mensaje: dict, llegada: int) -> None:
        tipo = mensaje["tipo"]
        if tipo == "oyentes_mp3":
            emisoras = mensaje.get("emisoras")
            if isinstance(emisoras, list) and all(isinstance(e, str) for e in emisoras):
                self._entregar_oyentes_mp3(frozenset(emisoras))
            else:
                _log.warning("puente al sitio: oyentes_mp3 mal formado; se ignora")
            return
        if tipo == "piezas":
            if self.al_piezas is not None and _empuje_de_piezas_valido(mensaje):
                self._llamar("piezas", self.al_piezas, mensaje)
            return
        if tipo == "operacion_hecha":
            self._operacion_hecha(mensaje)
            return
        if tipo == "agenda_propia":
            agenda = mensaje.get("agenda")
            version = agenda.get("version") if isinstance(agenda, dict) else None
            emisora = mensaje.get("emisora")
            if isinstance(version, str) and isinstance(emisora, str) and not self._agenda_nueva(emisora, agenda):
                return          # la versión que ya se aplicó (el eco de lo propio o lo que trajo la bienvenida)
        al_mensaje = self.al_mensaje
        if al_mensaje is None:
            return
        respuesta = self._ultima_respuesta
        if (tipo in ("agenda_ajena", "emisora") and respuesta is not None
                and respuesta[0] == (mensaje.get("usuario"), mensaje.get("emisora")) and llegada < respuesta[1]):
            return                  # más viejo que lo que trajo la respuesta de un pedir_emisora (de esa misma emisora)
        self._llamar(str(tipo), al_mensaje, mensaje)

    def _invitaciones(self, mensaje: dict) -> None:
        """`cortar_invitacion {id}` y `invitaciones_vigentes {ids}` del sitio, hacia el receptor WebRTC. Un id que no es un
        entero ≥ 1 se descarta; una lista de vigentes que no es una lista no se aplica (cerraría a todos por un mensaje roto)."""
        webrtc = self.webrtc
        if webrtc is None:
            return
        try:
            if mensaje["tipo"] == "cortar_invitacion":
                if _id_de_invitacion(mensaje.get("id")):
                    webrtc.cortar_invitacion(mensaje["id"])
                else:
                    _log.warning("puente al sitio: cortar_invitacion con un id que no vale; se ignora")
            else:
                ids = mensaje.get("ids")
                if isinstance(ids, list):
                    webrtc.conservar_invitaciones({i for i in ids if _id_de_invitacion(i)})
                else:
                    _log.warning("puente al sitio: invitaciones_vigentes mal formado; se ignora")
        except Exception:
            _log.exception("puente al sitio: error al atender %s", mensaje["tipo"])

    def _operacion_hecha(self, mensaje: dict) -> None:
        """El sitio contestó una operación nuestra: si no la hizo, la radio se entera (con la operación y el motivo). Una
        respuesta a algo que no se mandó (o que ya se contestó) se ignora."""
        ident = mensaje.get("id")
        with self._lock:
            op = self._pendientes.pop(ident, None) if isinstance(ident, str) else None
        if op is None or mensaje.get("ok") is True:
            return
        error = mensaje.get("error")
        self._llamar("operacion_hecha", lambda _: self._radio.operacion_rechazada(
            op, error if isinstance(error, str) and error else "invalida"), mensaje)

    def _entregar_oyentes_mp3(self, emisoras: frozenset[str]) -> None:
        if self.al_oyentes_mp3 is not None:
            self._llamar("oyentes_mp3", self.al_oyentes_mp3, emisoras)

    @staticmethod
    def _llamar(que: str, funcion: Callable, argumento) -> None:
        try:
            funcion(argumento)
        except Exception:
            _log.exception("puente al sitio: error al atender un %r del sitio", que[:40])

    # --- audio ---

    def _demanda(self, mensaje: dict) -> None:
        calidades = mensaje.get("calidades")
        if not isinstance(calidades, list):
            _log.warning("puente al sitio: demanda sin lista de calidades; se ignora")
            return
        validas = {c for c in calidades if isinstance(c, int) and not isinstance(c, bool) and c in CALIDADES}
        if len(validas) != len(calidades):
            _log.warning("puente al sitio: calidades que no se ofrecen en la demanda %s; se ignoran",
                         str(calidades)[:80])
        self._pedir_calidades(validas)

    def _pedir_calidades(self, calidades: set[int]) -> list[_Audio]:
        """Abre las conexiones que faltan y para las que sobran; devuelve las paradas."""
        if self._difusores is None:
            return []
        paradas = []
        with self._lock:
            for kbps in list(self._audios):
                if kbps not in calidades:
                    audio = self._audios.pop(kbps)
                    audio.parar.set()
                    paradas.append(audio)
            for kbps in calidades - set(self._audios):
                if self._parar.is_set():
                    break
                audio = self._audios[kbps] = _Audio()
                audio.hilo = threading.Thread(target=self._bucle_audio, args=(kbps, audio), daemon=True,
                                              name=f"sitio-audio-{kbps}")
                audio.hilo.start()
        for audio in paradas:
            _cortar_socket(audio.ws)           # sin close() acá: con el envío trabado colgaría a quien llama
        return paradas

    def _audio_vigente(self, kbps: int, audio: _Audio) -> bool:
        """Sigue pedida y el control no lleva caído más que la gracia (sin control no hay cómo saber si se pide)."""
        if audio.parar.is_set() or self._parar.is_set():
            return False
        with self._lock:
            caido = self._control_caido_desde
        if caido is not None and self._reloj() - caido > self._gracia_control:
            _log.info("puente al sitio: sin control hace más de %.0f s, se deja de subir %d kbps",
                      self._gracia_control, kbps)
            with self._lock:
                if self._audios.get(kbps) is audio:
                    del self._audios[kbps]
            audio.parar.set()
            return False
        return True

    def _bucle_audio(self, kbps: int, audio: _Audio) -> None:
        espera = Espera()
        while self._audio_vigente(kbps, audio):
            try:
                ws = self._abrir(f"/casa/audio?calidad={kbps}")
            except (_Rechazado, OSError, TimeoutError, InvalidHandshake, WebSocketException) as e:
                _log.debug("puente al sitio: no se pudo abrir el audio de %d kbps (%s)", kbps, e)
                audio.parar.wait(espera.siguiente())
                continue
            try:
                ws.socket.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, _BUFFER_ENVIO_BYTES)
                # un sitio que deja de leer traba el envío (y con él el ping): pasado este plazo falla y se reabre
                segundos = max(self._timeout_envio, 0.001)
                ws.socket.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO,
                                     struct.pack("ll", int(segundos), int(segundos % 1 * 1_000_000)))
            except OSError:
                pass
            with self._lock:
                audio.ws = ws
            audio.reabrir.clear()
            if audio.parar.is_set():           # la pararon mientras se abría: el corte no la alcanzó
                _cortar_socket(ws)
            try:
                self._subir_audio(kbps, audio, ws)
                espera.reiniciar()
            except (CodificadorNoDisponible, SinCapacidad) as e:
                _log.warning("puente al sitio: no se puede codificar a %d kbps: %s", kbps, e)
                audio.parar.wait(espera.siguiente())
            except Exception:
                _log.exception("puente al sitio: error inesperado en el audio de %d kbps; se reintenta", kbps)
                audio.parar.wait(espera.siguiente())
            finally:
                with self._lock:
                    audio.ws = None
                ws.close()

    def _subir_audio(self, kbps: int, audio: _Audio, ws) -> None:
        difusor = self._difusores.de(kbps)
        cola = difusor.suscribir()
        try:
            while self._audio_vigente(kbps, audio):
                if audio.reabrir.is_set():
                    audio.reabrir.clear()
                    return
                try:
                    datos = cola.get(timeout=_VUELTA_AUDIO)
                except queue.Empty:
                    continue
                if datos is None:              # el difusor la cortó (atrasada, o se recreó el bus): se reabre en vivo
                    return
                ws.send(datos)
        except (ConnectionClosed, OSError):
            return
        finally:
            difusor.desuscribir(cola)

    # --- órdenes (de a una, fuera del hilo que lee la conexión) ---

    def _bucle_ordenes(self) -> None:
        while True:
            item = self._ordenes.get()
            if item is None:
                return
            ws, mensaje, *llegada = item
            if llegada:
                if mensaje.get("tipo") in ("oyentes_mp3", "agenda_propia") and ws is not self._ws:
                    continue            # de una conexión que ya se cayó: `_sin_control` dio por idos a los oyentes, y la
                    #                     bienvenida de la nueva trae la agenda más nueva
                self._entregar(mensaje, llegada[0])
                continue
            respuesta = self._ejecutar(mensaje)
            if respuesta is None:
                continue
            try:
                self._mandar(ws, {"tipo": "resultado", "id": mensaje.get("id"), **respuesta})
            except (ConnectionClosed, OSError):
                pass                      # se cortó el control: el sitio no espera más este resultado

    def _bucle_webrtc(self) -> None:
        while True:
            item = self._webrtc_ordenes.get()
            if item is None:
                return
            ws, mensaje, llegada = item
            if self._reloj() - llegada > _OFERTA_VIEJA:
                respuesta = {"ok": False, "error": "la oferta WebRTC esperó demasiado"}
            else:
                respuesta = self._webrtc_responder(mensaje)
            try:
                self._mandar(ws, {"tipo": "resultado", "id": mensaje.get("id"), **respuesta})
            except (ConnectionClosed, OSError):
                pass                      # se cortó el control: el sitio no espera más este resultado

    def _webrtc_responder(self, mensaje: dict) -> dict:
        """`webrtc` del sitio: la oferta y los servidores ICE los valida `ReceptorWebRTC` (texto fijo si los rechaza)."""
        webrtc = self.webrtc
        if webrtc is None or not webrtc.disponible:
            return {"ok": False, "error": SIN_WEBRTC}
        ice = mensaje["ice_servers"] if "ice_servers" in mensaje else mensaje.get("iceServers")
        marca = {}
        if "invitacion" in mensaje:          # un invitado: si la marca no vale no se arma la conexión como si fuera de la cuenta
            if not _id_de_invitacion(mensaje["invitacion"]) or ("vence_en" in mensaje
                                                                 and not _segundos_validos(mensaje["vence_en"])):
                return {"ok": False, "error": "oferta inválida"}
            marca = {"invitacion": mensaje["invitacion"]}
            if "vence_en" in mensaje:
                marca["vence_en"] = mensaje["vence_en"]
        try:
            return {"ok": True, "sdp": webrtc.responder(mensaje.get("sdp"), ice, timeout=_ESPERA_WEBRTC, **marca)}
        except ErrorWebRTC as e:
            return {"ok": False, "error": str(e)}
        except Exception:
            _log.exception("puente al sitio: error al atender una conexión WebRTC")
            return {"ok": False, "error": "error interno"}

    def _ejecutar(self, mensaje: dict) -> dict | None:
        tipo = mensaje["tipo"]
        try:
            if tipo == "sintonizar":
                nombre, usuario = mensaje.get("estacion"), mensaje.get("usuario")
                if not (isinstance(nombre, str) and nombre) or (usuario is not None and not (isinstance(usuario, str)
                                                                                           and usuario)):
                    return {"ok": False, "error": "esa emisora no existe"}
                propias = [e.nombre for e in self._radio.estaciones()]
                with self._lock:
                    propio = self._usuario
                # la de otra cadena, o de la propia cuenta pero que esta PC no tiene (no publica): se pide al sitio
                if self.ajenas is not None and isinstance(usuario, str) and (usuario != propio or nombre not in propias):
                    self.ajenas.sintonizar(usuario, nombre, oir_aca=False, timeout=_ESPERA_PEDIDO_ORDEN)
                    self._aviso_de_invitado(mensaje, nombre)
                    return {"ok": True}
                if nombre not in propias or (isinstance(usuario, str) and usuario != propio):   # sin `ajenas`: de otro, no
                    return {"ok": False, "error": "esa emisora no existe"}
                self._radio.sintonizar(nombre, oir_aca=False)
                self._aviso_de_invitado(mensaje, nombre)
            elif tipo == "resincronizar":
                if self.ajenas is not None:
                    self.ajenas.resincronizar()
                return None
            elif tipo == "crear_emisora":
                return self._crear_emisora(mensaje)
            elif tipo == "siguiente":
                self._radio.siguiente(oir_aca=False)
            elif tipo == "anterior":
                self._radio.anterior(oir_aca=False)
            elif tipo == "saltar":
                self._radio.saltar(oir_aca=False)
            elif tipo == "locutor":
                muteado = mensaje.get("muteado")
                if not isinstance(muteado, bool):
                    return {"ok": False, "error": "muteado: tiene que ser true o false"}
                self._radio.mutear_locutor(muteado)
            else:
                return None
        except SinEstaciones:
            return {"ok": False, "error": "no hay estaciones"}
        except RadioApagada as e:
            return {"ok": False, "error": str(e) or "no hay una estación sintonizada"}
        except EmisoraAjenaInexistente as e:
            return {"ok": False, "error": str(e) or "esa emisora no existe"}      # el texto del sitio, si lo trae
        except SinSitio:
            return {"ok": False, "error": SIN_SITIO}
        except (SinSpotify, SpotifyNoConfigurado) as e:
            return {"ok": False, "error": str(e)}
        except Exception:
            _log.exception("puente al sitio: error al ejecutar %r", tipo)
            return {"ok": False, "error": "error interno"}
        return {"ok": True}

    def _aviso_de_invitado(self, mensaje: dict, emisora: str) -> None:
        """Un invitado con control cambió de emisora: el dueño lo ve como aviso («<invitación> puso <emisora>»). Sin nombre
        válido (texto de 1 a 40) no hay aviso, pero la orden ya se cumplió."""
        invitacion = mensaje.get("invitacion")
        if isinstance(invitacion, str) and 1 <= len(invitacion) <= _MAX_NOMBRE_INVITACION:
            self._radio.dejar_aviso(emisora, f"{invitacion} puso {emisora}")

    def _crear_emisora(self, mensaje: dict) -> dict:
        """`crear_emisora` del sitio: solo si esta PC publica (el sitio ya la manda solo a esa, pero acá se verifica) y con
        el pedido validado por `CreadorWeb`, que contesta con un texto fijo si lo rechaza."""
        with self._lock:
            publica = self._publica
        if not publica:
            _log.warning("puente al sitio: el sitio pidió crear una emisora y esta PC no publica; se rechaza")
            return {"ok": False, "error": E_NO_PUBLICA}
        creador = self.creador
        if creador is None:
            return {"ok": False, "error": E_SIN_CREADOR}
        return creador.aceptar(mensaje)

    def bajar_icono(self, usuario: str, nombre: str, version: str) -> tuple[str, bytes] | None:
        """El logo de una emisora de otra cadena, del sitio (`GET /api/icono/<usuario>/<emisora>?v=`, con el token de
        esta PC): `(tipo, bytes)`, o None si no hay, no es una imagen o pesa más de 4 MiB. No sigue redirecciones: el
        pedido lleva el token."""
        url = (f"{self._sitio}/api/icono/{urllib.parse.quote(usuario, safe='')}/{urllib.parse.quote(nombre, safe='')}"
               f"?v={urllib.parse.quote(version, safe='')}")
        pedido = urllib.request.Request(url, headers=self._encabezados())
        try:
            with _abrir_sin_redireccion(pedido, timeout=15) as respuesta:
                tipo = (respuesta.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                datos = respuesta.read(_MAX_LOGO + 1)
        except Exception as e:           # sin logo (404), sin red, redirección: sin logo (ni el token ni la URL al log)
            _log.debug("puente al sitio: no se pudo bajar un logo ajeno (%s)", type(e).__name__)
            return None
        if tipo not in TIPOS_IMAGEN.values() or not datos or len(datos) > _MAX_LOGO:
            return None
        return tipo, datos

    def _bucle_logos(self) -> None:
        while True:
            nombre = self._logos.get()
            if nombre is None:
                return
            self._logos_pendientes.discard(nombre)
            self._subir_logo(nombre)

    def _subir_logo(self, nombre) -> None:
        """Solo logos del mapa de la propia radio, por nombre: el sitio nunca elige una ruta de esta PC."""
        ruta = (self._radio.estado().get("iconos") or {}).get(nombre) if isinstance(nombre, str) else None
        version = version_logo(Path(ruta)) if ruta else None
        if version is None:
            _log.warning("puente al sitio: el sitio pidió un logo que no hay (%r)", str(nombre)[:60])
            return
        try:
            datos = Path(ruta).read_bytes()
            self._subir(url_icono(self._sitio, nombre, version), self._token(), datos,
                        TIPOS_IMAGEN[Path(ruta).suffix.lower()])
        except Exception as e:
            _log.warning("puente al sitio: no se pudo subir el logo de %r: %s", nombre, e)
