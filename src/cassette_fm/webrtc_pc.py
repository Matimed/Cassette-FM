"""El audio del receptor por WebRTC: la web (o cualquier cliente de la cuenta) le manda una oferta SDP por el sitio y esta PC
contesta con la respuesta; el audio va directo de la PC al navegador, sin pasar por el sitio.

Un solo GStreamer de PCM (S16LE, 48 kHz, estéreo) repartido en cuadros de 20 ms a todas las conexiones: arranca con la primera
y para con la última, y se relanza si la fuente cambia (el monitor del bus con la radio prendida, ruido de estática
apagada; mismo criterio que `lan_stream.Difusor.revisar_fuente`). aiortc corre en un hilo propio con su loop de asyncio y es
opcional (extra `webrtc`): nada de acá lo importa hasta que llega la primera oferta, y sin él la orden contesta un error claro.

Todo lo que llega del sitio es dato no confiable: la oferta se valida (texto, ≤ 16 KB, solo audio), los `iceServers` también
(≤ 4, URLs `stun:`/`turn:`/`turns:`), hay como mucho 4 conexiones (se cierra la más vieja), la única pista es de audio
`sendonly` y no se aceptan canales de datos. Las credenciales de TURN no se escriben en ningún log.

El sitio cuenta contra un tope los bytes que pasan por el TURN de Cloudflare (se factura): `bytes_turn_desde_ultima` suma lo
que esta PC mandó por pares de conexión que pasan por TURN desde la última lectura y el puente lo informa cada minuto."""
import asyncio
import functools
import importlib.util
import logging
import re
import subprocess
import threading
import time
from collections.abc import Callable
from fractions import Fraction

from cassette_fm.lan_stream import FUENTE_ESTATICA, CodificadorNoDisponible, comando_con_origen, lanzar_gst

_log = logging.getLogger("cassette_fm")
# aioice anota en INFO cada par de candidatos (las IPs que trae la oferta) y el servicio loguea en INFO: solo sus warnings
logging.getLogger("aioice").setLevel(logging.WARNING)

MAX_SDP_BYTES = 16 * 1024
MAX_CONEXIONES = 4
MAX_ICE_SERVERS = 4
_MAX_URLS_POR_SERVIDOR = 8          # como el sitio: Cloudflare da 6 URLs de TURN en un servidor
_MAX_URL = 256
_MAX_CREDENCIAL = 512
_URL_ICE = re.compile(r"(?:stun|turn|turns):[A-Za-z0-9._~:\[\]%@/?&=+-]+")

FRECUENCIA = 48000
CANALES = 2
_MUESTRAS = FRECUENCIA * 20 // 1000              # un cuadro de 20 ms: 960 muestras
BYTES_CUADRO = _MUESTRAS * CANALES * 2           # S16LE: 3840 bytes
_CUADROS_EN_COLA = 10                            # ~200 ms por conexión: lo que se atrasa de más se descarta

SIN_WEBRTC = "esta PC no tiene WebRTC (falta aiortc)"


class ErrorWebRTC(Exception):
    """Un rechazo con texto fijo, apto para devolverle al sitio (nunca lleva datos del pedido)."""


class SinWebRTC(ErrorWebRTC):
    def __init__(self):
        super().__init__(SIN_WEBRTC)


@functools.cache
def aiortc_instalado() -> bool:
    """Si el extra `webrtc` está instalado, sin importarlo (aiortc y PyAV pesan: solo se cargan con la primera oferta)."""
    try:
        return all(importlib.util.find_spec(m) is not None for m in ("aiortc", "av"))
    except (ImportError, ValueError):
        return False


# --- validación de lo que manda el sitio ---

def validar_oferta(sdp) -> str:
    if not isinstance(sdp, str):
        raise ErrorWebRTC("la oferta WebRTC no es texto")
    if len(sdp.encode("utf-8", "replace")) > MAX_SDP_BYTES:
        raise ErrorWebRTC("la oferta WebRTC es demasiado grande")
    if not sdp.startswith("v=0"):
        raise ErrorWebRTC("la oferta WebRTC no es un SDP")
    medios = [linea[2:].split(" ", 1)[0] for linea in sdp.splitlines() if linea.startswith("m=")]
    if "audio" not in medios:
        raise ErrorWebRTC("la oferta WebRTC no tiene audio")
    if len(medios) != 1:
        raise ErrorWebRTC("la oferta WebRTC pide más que una pista de audio")
    return sdp


def validar_ice_servers(valor) -> list[dict]:
    """`[{urls, username?, credential?}]` → la misma lista, ya validada y con `urls` como lista. None es «sin servidores»."""
    if valor is None:
        return []
    if not isinstance(valor, list) or len(valor) > MAX_ICE_SERVERS:
        raise ErrorWebRTC("los servidores ICE no son válidos")
    servidores = []
    for item in valor:
        if not isinstance(item, dict):
            raise ErrorWebRTC("los servidores ICE no son válidos")
        urls = item.get("urls")
        if isinstance(urls, str):
            urls = [urls]
        if not (isinstance(urls, list) and 0 < len(urls) <= _MAX_URLS_POR_SERVIDOR
                and all(isinstance(u, str) and len(u) <= _MAX_URL and _URL_ICE.fullmatch(u) for u in urls)):
            raise ErrorWebRTC("los servidores ICE no son válidos")
        servidor = {"urls": list(urls)}
        for campo in ("username", "credential"):
            dato = item.get(campo)
            if dato is None:
                continue
            if not isinstance(dato, str) or len(dato) > _MAX_CREDENCIAL:
                raise ErrorWebRTC("los servidores ICE no son válidos")
            servidor[campo] = dato
        servidores.append(servidor)
    return servidores


# --- la fuente de PCM ---

def comando_gst(fuente: str, dispositivo: str = "radio_virtual.monitor") -> list[str]:
    """Como `lan_stream.comando_gst`, pero a PCM crudo: S16LE, 48 kHz, estéreo."""
    return comando_con_origen(fuente, dispositivo, [
        "audioconvert", "!", "audioresample", "!", f"audio/x-raw,format=S16LE,rate={FRECUENCIA},channels={CANALES}", "!",
        "fdsink", "fd=1"])


_aiortc = None        # los módulos y la clase de la pista, cargados con la primera oferta


def _cargar():
    """Importa aiortc (y define la pista) la primera vez; `SinWebRTC` si no se puede."""
    global _aiortc
    if _aiortc is not None:
        return _aiortc
    try:
        import av
        from aiortc import MediaStreamTrack, RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
        from aiortc.mediastreams import MediaStreamError
    except ImportError:
        raise SinWebRTC()

    class PistaPCM(MediaStreamTrack):
        """La pista de audio de una conexión: los cuadros de PCM que le reparte la fuente (desde otro hilo)."""
        kind = "audio"

        def __init__(self, loop: asyncio.AbstractEventLoop):
            super().__init__()
            self._loop = loop
            self._cola: asyncio.Queue = asyncio.Queue(maxsize=_CUADROS_EN_COLA)
            self._pts = 0

        def poner(self, datos: bytes) -> None:
            try:
                self._loop.call_soon_threadsafe(self._encolar, datos)
            except RuntimeError:        # el loop ya se cerró
                pass

        def _encolar(self, datos: bytes) -> None:
            if self._cola.full():
                self._cola.get_nowait()           # un cuadro viejo menos: se prefiere el audio fresco al atrasado
            self._cola.put_nowait(datos)

        async def recv(self):
            if self.readyState != "live":
                raise MediaStreamError
            datos = await self._cola.get()
            cuadro = av.AudioFrame(format="s16", layout="stereo", samples=_MUESTRAS)
            cuadro.planes[0].update(datos)
            cuadro.sample_rate = FRECUENCIA
            cuadro.pts = self._pts
            cuadro.time_base = Fraction(1, FRECUENCIA)
            self._pts += _MUESTRAS
            return cuadro

    _aiortc = type("_Aiortc", (), dict(
        PistaPCM=PistaPCM, RTCConfiguration=RTCConfiguration, RTCIceServer=RTCIceServer,
        RTCPeerConnection=RTCPeerConnection, RTCSessionDescription=RTCSessionDescription))
    return _aiortc


def lados_relay(reporte) -> int:
    """Cuántos extremos del par de candidatos elegido (el local y el remoto) son de tipo `relay`: 0, 1 o 2. Lee el reporte de
    `getStats()` de aiortc (el transporte, su `selectedCandidatePairId` y los candidatos). Lanza si el reporte no tiene la
    forma esperada: quien llama cuenta de más en ese caso."""
    transporte = next(e for e in reporte.values() if e.type == "transport")
    par = reporte[transporte.selectedCandidatePairId]
    return sum(reporte[par_id].candidateType == "relay" for par_id in (par.localCandidateId, par.remoteCandidateId))


SOBRECARGA_POR_PAQUETE = 56    # bytes por paquete que `bytesSent` no cuenta: IPv6 (40) + UDP (8) + ChannelData de TURN (4), redondeado


def _bytes_enviados(reporte) -> int:
    """Los bytes que mandó la conexión, con los encabezados de cada paquete (Cloudflare cobra el paquete entero): los del
    transporte o, si el reporte no lo trae, los del RTP saliente."""
    def total(tipo: str) -> list[int]:
        return [e.bytesSent + (getattr(e, "packetsSent", 0) or 0) * SOBRECARGA_POR_PAQUETE
                for e in reporte.values() if e.type == tipo]
    return sum(total("transport") or total("outbound-rtp"))


class _Conexion:
    def __init__(self, pc, pista):
        self.pc = pc
        self.pista = pista
        self.enviados = 0                         # bytes del transporte que ya se contaron (solo en el loop)
        self.tareas: list[asyncio.Task] = []      # esperas de «no se conectó» y «sigue desconectada»: solo en el loop


class ReceptorWebRTC:
    """Las conexiones WebRTC de esta PC. `fuente_actual` da `FUENTE_MONITOR` o `FUENTE_ESTATICA`; `al_conectarse` despierta a
    la radio (cada oferta cuenta como un oyente de la red); `lanzar` arranca el GStreamer (se inyecta en los tests)."""

    def __init__(self, fuente_actual: Callable[[], str], dispositivo: str = "radio_virtual.monitor",
                 al_conectarse: Callable[[], None] | None = None,
                 lanzar: Callable[[list[str]], subprocess.Popen] = lanzar_gst, max_conexiones: int = MAX_CONEXIONES,
                 estabilidad_segundos: float = 2.0, reloj: Callable[[], float] = time.monotonic,
                 arranque_segundos: float = 1.0, segundos_desconectada: float = 30.0,
                 segundos_para_conectar: float = 20.0):
        self._fuente_actual = fuente_actual
        self._dispositivo = dispositivo
        self._al_conectarse = al_conectarse
        self._lanzar = lanzar
        self._max = max_conexiones
        self._estabilidad = estabilidad_segundos
        self._reloj = reloj
        self._arranque = arranque_segundos
        self._segundos_desconectada = segundos_desconectada
        self._segundos_para_conectar = segundos_para_conectar
        self._lock = threading.RLock()
        self._conexiones: list[_Conexion] = []        # de la más vieja a la más nueva (las toca el loop; las lee cualquiera)
        self._turn_pendiente = 0                      # bytes por TURN ya medidos que `bytes_turn_desde_ultima` todavía no entregó
        self._reservas = 0                            # ofertas en negociación: la fuente no se apaga mientras haya una
        self._proceso = None
        self._fuente_en_uso: str | None = None
        self._candidata: str | None = None
        self._candidata_desde = 0.0
        self._listo = threading.Event()
        self._fallo: tuple | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._hilo: threading.Thread | None = None
        self._cerrado = False

    @property
    def disponible(self) -> bool:
        return aiortc_instalado()

    def cantidad_oyentes(self) -> int:
        return len(self._conexiones)             # sin el lock: la radio lo consulta bajo el suyo y no debe esperar a la fuente

    # --- la orden ---

    def responder(self, sdp, ice_servers=None, timeout: float = 10.0) -> str:
        """Atiende una oferta y devuelve la respuesta SDP (ya con los candidatos). Bloquea hasta `timeout`. `ErrorWebRTC` con un
        texto fijo si no se puede."""
        if not self.disponible:
            raise SinWebRTC()
        sdp = validar_oferta(sdp)
        servidores = validar_ice_servers(ice_servers)
        modulos = _cargar()
        with self._lock:
            if self._cerrado:
                raise ErrorWebRTC("el receptor se está cerrando")
            self._reservas += 1
        try:
            self._avisar_conexion()          # despierta a la radio (antes de elegir la fuente: monitor o estática)
            self._asegurar_fuente()
            loop = self._asegurar_loop()
            futuro = asyncio.run_coroutine_threadsafe(self._negociar(modulos, sdp, servidores), loop)
            try:
                return futuro.result(timeout)
            except TimeoutError:
                futuro.cancel()
                raise ErrorWebRTC("la conexión WebRTC tardó demasiado")
            except ErrorWebRTC:
                raise
            except Exception as e:
                _log.warning("WebRTC: no se pudo armar la conexión (%s)", type(e).__name__)
                raise ErrorWebRTC("no se pudo armar la conexión WebRTC")
        finally:
            with self._lock:
                self._reservas -= 1
            self._apagar_si_vacio()

    def _avisar_conexion(self) -> None:
        if self._al_conectarse is None:
            return
        try:
            self._al_conectarse()
        except Exception:
            _log.exception("error al avisar una conexión WebRTC a la radio")

    async def _negociar(self, modulos, sdp: str, servidores: list[dict]) -> str:
        configuracion = modulos.RTCConfiguration(iceServers=[modulos.RTCIceServer(**s) for s in servidores])
        pc = modulos.RTCPeerConnection(configuracion)
        pista = modulos.PistaPCM(asyncio.get_running_loop())
        conexion = _Conexion(pc, pista)
        registrada = False
        try:
            @pc.on("datachannel")
            def _sin_canales(canal):
                canal.close()                     # la oferta ya se rechaza si los pide; por si acaso

            @pc.on("connectionstatechange")
            async def _cambio():
                await self._cambio_de_estado(conexion)

            await pc.setRemoteDescription(modulos.RTCSessionDescription(sdp, "offer"))
            audio = [t for t in pc.getTransceivers() if t.kind == "audio"]
            if len(audio) != 1:
                raise ErrorWebRTC("la oferta WebRTC no tiene audio")
            pc.addTrack(pista)                    # reusa la transceiver de la oferta
            audio[0].direction = "sendonly"
            await pc.setLocalDescription(await pc.createAnswer())
            await self._registrar(conexion)
            registrada = True
            return pc.localDescription.sdp
        finally:
            if not registrada:
                await pc.close()
                pista.stop()

    async def _registrar(self, conexion: _Conexion) -> None:
        loop = asyncio.get_running_loop()
        while True:
            with self._lock:
                if len(self._conexiones) < self._max:
                    self._conexiones.append(conexion)
                    break
                masvieja = self._conexiones[0]
            _log.info("WebRTC: ya hay %d conexiones; se cierra la más vieja", self._max)
            await self._cerrar(masvieja)
        conexion.tareas.append(loop.create_task(self._cerrar_tras(conexion, self._segundos_para_conectar, "connected")))
        _log.info("WebRTC: una conexión nueva (%d en total)", self.cantidad_oyentes())

    async def _cambio_de_estado(self, conexion: _Conexion) -> None:
        estado = conexion.pc.connectionState
        if estado in ("failed", "closed"):
            await self._cerrar(conexion)
        elif estado == "disconnected":
            conexion.tareas.append(asyncio.get_running_loop().create_task(
                self._cerrar_tras(conexion, self._segundos_desconectada, "connected")))

    async def _cerrar_tras(self, conexion: _Conexion, segundos: float, estado_sano: str) -> None:
        await asyncio.sleep(segundos)
        if conexion.pc.connectionState != estado_sano:
            _log.info("WebRTC: una conexión no llegó a «%s» a tiempo; se cierra", estado_sano)
            await self._cerrar(conexion)

    async def _cerrar(self, conexion: _Conexion) -> None:
        with self._lock:
            if conexion not in self._conexiones:
                return
            self._conexiones.remove(conexion)
        actual = asyncio.current_task()
        for tarea in conexion.tareas:
            if tarea is not actual:
                tarea.cancel()
        await self._medir_turn(conexion)          # antes de soltarla: lo que mandó desde la última lectura no se pierde
        conexion.pista.stop()
        try:
            await conexion.pc.close()
        except Exception:
            _log.exception("WebRTC: error al cerrar una conexión")
        await asyncio.get_running_loop().run_in_executor(None, self._apagar_si_vacio)

    # --- los bytes que pasan por TURN ---

    def bytes_turn_desde_ultima(self, timeout: float = 5.0) -> int:
        """Los bytes que esta PC mandó por TURN desde la última vez que se llamó: para cada conexión viva, lo que creció su
        `bytesSent` por una conexión con candidato `relay` (el doble si lo son los dos lados), más lo de las que se cerraron
        en el medio. Si no se puede leer una conexión no se frena el resto. Bloquea hasta `timeout`."""
        with self._lock:
            loop = self._loop
            hay = bool(self._conexiones)
        if loop is not None and hay:
            futuro = asyncio.run_coroutine_threadsafe(self._medir_todas(), loop)
            try:
                futuro.result(timeout)
            except Exception as e:
                futuro.cancel()
                _log.warning("WebRTC: no se pudo medir lo que pasa por TURN (%s)", type(e).__name__)
        with self._lock:
            medidos, self._turn_pendiente = self._turn_pendiente, 0
        return medidos

    async def _medir_todas(self) -> None:
        for conexion in list(self._conexiones):
            await self._medir_turn(conexion)

    async def _medir_turn(self, conexion: _Conexion) -> None:
        """Suma a lo pendiente el delta de bytes de esta conexión si pasa por TURN. Nunca lanza."""
        try:
            reporte = await conexion.pc.getStats()
            enviados = _bytes_enviados(reporte)
            try:
                lados = lados_relay(reporte)
            except Exception:
                lados = 2        # la estructura interna cambió o todavía no hay par elegido: lo prudente es contar de más
            # sin awaits entre leer y guardar `enviados`: dos mediciones a la vez no cuentan lo mismo dos veces
            delta, conexion.enviados = max(0, enviados - conexion.enviados), max(enviados, conexion.enviados)
        except Exception as e:
            _log.debug("WebRTC: no se pudieron leer las estadísticas de una conexión (%s)", type(e).__name__)
            return
        if delta and lados:
            with self._lock:
                self._turn_pendiente += delta * lados

    # --- el loop de aiortc ---

    def _asegurar_loop(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is None:
                loop = asyncio.new_event_loop()
                self._hilo = threading.Thread(target=self._correr, args=(loop,), daemon=True, name="webrtc-loop")
                self._loop = loop
                self._hilo.start()
            return self._loop

    @staticmethod
    def _correr(loop: asyncio.AbstractEventLoop) -> None:
        asyncio.set_event_loop(loop)
        loop.run_forever()
        pendientes = asyncio.all_tasks(loop)
        for tarea in pendientes:
            tarea.cancel()
        loop.run_until_complete(asyncio.gather(*pendientes, return_exceptions=True))
        loop.close()

    # --- la fuente de PCM compartida ---

    def _asegurar_fuente(self) -> None:
        with self._lock:
            if self._proceso is not None:
                return
            try:
                self._arrancar()
            except CodificadorNoDisponible as e:
                _log.warning("WebRTC: %s", e)
                raise ErrorWebRTC("no se pudo arrancar el audio de esta PC")
            self._esperar_arranque()

    def _arrancar(self) -> None:
        fuente = self._fuente_actual()
        proceso = self._lanzar(comando_gst(fuente, self._dispositivo))
        self._proceso, self._fuente_en_uso, self._candidata = proceso, fuente, None
        self._listo, self._fallo = threading.Event(), None
        threading.Thread(target=self._leer, args=(proceso, self._listo), daemon=True, name="webrtc-fuente").start()

    def _esperar_arranque(self) -> None:
        """Una fuente que muere al arrancar (no hay bus, falta un plugin) se avisa; una lenta pero viva no es un error."""
        if self._arranque > 0:
            self._listo.wait(self._arranque)
        if self._fallo is not None and self._fallo[0] is self._proceso:
            motivo = self._fallo[1]
            self._detener()
            _log.warning("WebRTC: %s", motivo)
            raise ErrorWebRTC("no se pudo arrancar el audio de esta PC")

    def _detener(self) -> None:
        with self._lock:
            proceso, self._proceso, self._fuente_en_uso = self._proceso, None, None
        if proceso is None:
            return
        try:
            proceso.terminate()
            try:
                proceso.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proceso.kill()
        except OSError:
            pass

    def _apagar_si_vacio(self) -> None:
        with self._lock:
            if self._conexiones or self._reservas:
                return
            self._detener()

    def revisar_fuente(self) -> None:
        """Lo llama el servicio cada segundo: relanza la fuente si cambió (monitor ↔ estática) y se mantuvo
        `estabilidad_segundos`, así una radio que oscila entre prendida y apagada no la reinicia sin parar."""
        with self._lock:
            if self._proceso is None or not self._conexiones:
                return
            ahora = self._reloj()
            fuente = self._fuente_actual()
            if fuente == self._fuente_en_uso:
                self._candidata = None
            elif fuente != self._candidata:
                self._candidata, self._candidata_desde = fuente, ahora
            elif ahora - self._candidata_desde >= self._estabilidad:
                _log.info("el audio de WebRTC pasa a %s", fuente)
                self._detener()
                try:
                    self._arrancar()
                except CodificadorNoDisponible as e:
                    _log.warning("WebRTC: no se pudo relanzar la fuente (%s)", e)

    @staticmethod
    def _motivo_de_muerte(proceso) -> str:
        try:
            texto = proceso.stderr.read(2000).decode("utf-8", "replace")
            lineas = [l.strip() for l in texto.splitlines() if l.strip()]
            if lineas:
                return f"la fuente de audio terminó al arrancar: {lineas[-1][:200]}"
        except (AttributeError, OSError, ValueError):
            pass
        return "la fuente de audio terminó al arrancar (¿está el bus de audio?)"

    def _leer(self, proceso, listo: threading.Event) -> None:
        con_datos = False
        while True:
            try:
                datos = proceso.stdout.read(BYTES_CUADRO)
            except (OSError, ValueError):
                datos = b""
            if len(datos) < BYTES_CUADRO:
                break
            if not con_datos:
                con_datos = True
                listo.set()
            with self._lock:
                if self._proceso is not proceso:
                    return
                pistas = [c.pista for c in self._conexiones]
            for pista in pistas:
                pista.poner(datos)
        if not con_datos:
            self._fallo = (proceso, self._motivo_de_muerte(proceso))
            listo.set()
        with self._lock:
            propia = self._proceso is proceso
            if propia:                               # murió sola (no la paramos nosotros): se cortan las conexiones
                self._proceso = self._fuente_en_uso = None
                conexiones = list(self._conexiones)
        if propia and con_datos:
            _log.warning("la fuente de audio de WebRTC terminó")
            self._cerrar_conexiones(conexiones)

    def _cerrar_conexiones(self, conexiones: list[_Conexion]) -> None:
        loop = self._loop
        if loop is None or not conexiones:
            return
        for conexion in conexiones:
            try:
                asyncio.run_coroutine_threadsafe(self._cerrar(conexion), loop)
            except RuntimeError:
                pass

    # --- el cierre ---

    def cerrar(self) -> None:
        """Cierra todas las conexiones, apaga la fuente y el hilo de aiortc."""
        with self._lock:
            self._cerrado = True
            conexiones = list(self._conexiones)
            loop, hilo = self._loop, self._hilo
        if loop is not None:
            futuros = [asyncio.run_coroutine_threadsafe(self._cerrar(c), loop) for c in conexiones]
            for futuro in futuros:
                try:
                    futuro.result(5)
                except Exception:
                    pass
            loop.call_soon_threadsafe(loop.stop)
            if hilo is not None:
                hilo.join(timeout=5)
        self._detener()
