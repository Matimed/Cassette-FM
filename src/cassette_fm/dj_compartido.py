"""El DJ de las emisoras compartidas (publicadas, o de otra cadena): cada corte entre dos temas tiene una sola voz, que fabrica
el primer oyente que la reserva en el sitio y oyen todos. El plan de cortes (`plan_de_cortes`) sale igual en todas las PCs;
el sitio solo reparte quién fabrica cada uno y por dónde viaja el clip (R2, con links firmados). Ver
docs/superpowers/specs/2026-12-06-dj-compartido-design.md.

Reglas para que todas las PCs coincidan:
- El plan se calcula con la agenda cruda del sitio (`al_cambiar_agenda`: el corrimiento y los pedidos tal como llegaron, sin
  plegar ni retocar con lo local) y en la hora del sitio. Los instantes se pasan a la hora de esta PC (`- desfase_reloj`)
  recién al registrar la voz en el locutor.
- El dueño de una emisora de carpetas identifica los temas por el id que publica (`publicacion.clave_publica`); el oyente y
  Spotify, por `Pista.clave`.
- Una voz ajena se toca en `inicio_voz - inicio_tema` (del mensaje) sobre el corte propio, no en el `inicio_voz` absoluto.

Cada `paso` (el hilo corre uno cada 5 s) hace, de a una cosa por vez y sin trabar nunca a la radio ni al control del sitio
(las consultas al sitio llevan timeout y el servicio DJ local se consulta con el cliente de siempre):
bajar las voces que llegaron, y reservar el corte que toca o avanzar el que se reservó (pedir el clip al servicio DJ,
recodificarlo a Opus mono 48 kbps, pedir el link de subida al sitio, subirlo y avisar `voz_lista`). Si algo falla, el corte
se suelta (`soltar_corte`) para que lo tome otra PC: no se reintenta.

Nada de lo que sale de acá (ni lo que se loguea) lleva links firmados."""
import http.client
import logging
import math
import os
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from itertools import islice
from pathlib import Path
from urllib.parse import urlsplit

from cassette_fm.agenda import transiciones
from cassette_fm.ajenas import SinSitio
from cassette_fm.bajada_piezas import _abridor
from cassette_fm.biblioteca import Estacion
from cassette_fm.cliente_dj import ErrorDJ
from cassette_fm.config import ConfigDJ
from cassette_fm.dj_publicado import config_de, ubicacion_de, zona_de
from cassette_fm.intervenciones import PREFIJO_VOZ, Intervencion
from cassette_fm.plan_de_cortes import Corte, _id, _origen, plan_de_cortes, semilla
from cassette_fm.planificacion import Hueco, _tiene_nombre, armar_pedido, inicio_de_la_voz
from cassette_fm.subida_piezas import ErrorPieza, recodificar

_log = logging.getLogger("cassette_fm")

MAX_BYTES = 512 * 1024            # lo más que pesa el clip de una voz (el sitio lo verifica)
MAX_DURACION = 120.0              # lo más que dura una voz que llega del sitio
PASO_SEGUNDOS = 5.0
VENCE_ANTES = 20.0                # s antes del corte en que el sitio vence la reserva (si no dice otra cosa)
VIDA_MINIMA_RESERVA = 45.0        # s: a una reserva que le quedan menos de estos hasta `vence` no se le empieza a fabricar la voz
ANTICIPO_MINIMO = VENCE_ANTES + VIDA_MINIMA_RESERVA   # s: un corte que empieza antes de esto ya no da tiempo a fabricar su voz
MARGEN_ULTIMO_PASO = 3.0          # s: antes de cada paso de la entrega tienen que faltar al menos estos para `inicio_voz` y para `vence`
ANTICIPO_EXTRA_MINIMO = ANTICIPO_MINIMO   # s: un corte extra que espera (sin conexión) y ya empieza antes de esto se abandona
ESPERA_EXTRA = 15.0               # s: lo que se le da de más a un corte extra (`dj ahora`) para esperar la conexión con el sitio
TIMEOUT_BAJADA = 15.0             # s: lo que se espera cada bajada (el socket y la bajada entera)
MARGEN_ENTREGA = 4.0              # s: lo que se calcula que tarda subir el clip y avisar
VIGENCIA_VOCES = 60.0             # s: cuánto vale la lista de voces de `GET /salud`
VIGENCIA_VOCES_ERROR = 10.0       # s: si el servicio DJ no contestó, se vuelve a preguntar antes (y no se descarta nada)
EDAD_ARCHIVOS = 900.0             # s: los archivos de voces sin uso más viejos que esto se borran
VIDA_VOZ = 600.0                  # s después de que termina una voz: se olvida
ESPERA_NO_LLEGO = 2.0             # s entre dos `voz_lista` si el sitio todavía no ve el clip
INTENTOS_VOZ_LISTA = 3
ESPERA_FALLO = 30.0               # s hasta volver a probar un corte en el que algo falló
MAX_FALLOS = 3
RESERVAS_POR_PASO = 3             # cuántos cortes se prueban a reservar en un solo paso (si los primeros están ocupados)
MAX_RECIENTES = 20
MAX_USADO = 40
MAX_DE = 50
BUSQUEDA_ID = 60.0                # s: cuánto se aparta, a lo sumo, el inicio de un corte (por un corrimiento) para seguir siendo el mismo
AJENA = "En una emisora ajena el DJ habla solo en sus cortes"

_CORTE_ID = re.compile(r"[0-9a-f]{16}")
# qué hacer con cada rechazo de `reservar_corte`: segundos hasta volver a probar, o None si ese corte ya no se prueba
_ESPERA_ESTADO: dict[str, float | None] = {"lista": None, "tarde": None, "invalido": None, "no_existe": None,
                                           "solo_dueno": None, "cortado": 60.0, "limite": 300.0, "muchas": 60.0,
                                           "no_sintonizado": 15.0, "sin_dj": 300.0, "sin_voces": 300.0}
# los rechazos que valen para toda la PC o todo el sitio (el tope por minuto, el sitio sin almacenamiento, las 60 reservas por
# hora): no se prueba otro corte
_RECHAZOS_GLOBALES = ("muchas", "sin_voces", "limite")


def clave_de_voz(usuario: str | None, nombre: str) -> str:
    """Con qué nombre conoce el locutor a una emisora compartida: el de siempre en una propia (`usuario` None) y
    `usuario/emisora` en una de otra cadena (dos cadenas pueden tener una «Rock»)."""
    return nombre if usuario is None else f"{usuario}/{nombre}"


class _ErrorVoz(Exception):
    """Una voz que no se pudo bajar o subir; el mensaje no trae links ni rutas."""


def _numero(valor) -> bool:
    return isinstance(valor, (int, float)) and not isinstance(valor, bool) and math.isfinite(valor)


def _bajar_http(url: str, destino: Path, limite: int) -> None:
    """Baja `url` (un GET simple) a `destino`, sin pasar de `limite` bytes; deja el archivo entero o nada."""
    if urlsplit(url).scheme not in ("http", "https"):
        raise _ErrorVoz("el link de bajada no es http(s)")
    tmp = destino.with_name(destino.name + ".tmp")
    try:
        destino.parent.mkdir(parents=True, exist_ok=True)
        total = 0
        vence = time.monotonic() + TIMEOUT_BAJADA
        with _abridor().open(urllib.request.Request(url), timeout=TIMEOUT_BAJADA) as r, open(tmp, "wb") as f:
            while bloque := r.read(16 * 1024):
                total += len(bloque)
                if total > limite:
                    raise _ErrorVoz("la voz pesa más de lo permitido")
                if time.monotonic() > vence:
                    raise _ErrorVoz("la bajada de la voz tarda demasiado")
                f.write(bloque)
        if total == 0:
            raise _ErrorVoz("la voz llegó vacía")
        os.replace(tmp, destino)
    except _ErrorVoz:
        raise
    except urllib.error.HTTPError as e:
        e.close()
        raise _ErrorVoz(f"el almacenamiento contestó {e.code} a la bajada") from None
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
        raise _ErrorVoz(f"no se pudo bajar la voz ({type(getattr(e, 'reason', e)).__name__})") from None
    finally:
        tmp.unlink(missing_ok=True)


def _subir_http(url: str, encabezados: dict, datos: bytes) -> None:
    """PUT de `datos` a `url` con exactamente los `encabezados` que dio el sitio (el `Content-Length` y el `Content-Type` van
    firmados)."""
    if urlsplit(url).scheme not in ("http", "https"):
        raise _ErrorVoz("el link de subida no es http(s)")
    largo = next((v for k, v in encabezados.items() if k.lower() == "content-length"), None)
    if largo is not None and str(largo) != str(len(datos)):
        raise _ErrorVoz("el link de subida es de otro tamaño")
    pedido = urllib.request.Request(url, data=datos, method="PUT", headers=dict(encabezados))
    try:
        with _abridor().open(pedido, timeout=30) as r:
            if r.status != 200:
                raise _ErrorVoz(f"el almacenamiento contestó {r.status} a la subida")
    except _ErrorVoz:
        raise
    except urllib.error.HTTPError as e:
        e.close()
        raise _ErrorVoz(f"el almacenamiento contestó {e.code} a la subida") from None
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
        raise _ErrorVoz(f"no se pudo subir la voz ({type(getattr(e, 'reason', e)).__name__})") from None


@dataclass
class _Voz:
    """Una voz que esta PC tiene: la fabricó o la bajó. Los instantes, en hora del sitio."""
    corte: Corte
    inicio_voz: float
    duracion: float
    audio: Path
    posicion: str
    extra: bool = False
    registrada: bool = False        # está en el locutor

    @property
    def fin(self) -> float:
        return self.inicio_voz + self.duracion


@dataclass
class _Emisora:
    usuario: str                    # el dueño
    clave: str
    propia: bool                    # es de esta PC (no la de otra cadena)
    estacion: Estacion              # con la agenda cruda del sitio
    dj: dict                        # el `dj` publicado
    voces: dict[str, _Voz]
    distinta: bool = False          # la agenda local no coincide con la del sitio: ni se reserva ni se registran voces
    pedir_voces: bool = False       # por pedirle al sitio las voces vigentes (el dueño no las recibe en la respuesta `emisora`)


@dataclass
class _Trabajo:
    em: _Emisora
    corte: Corte
    id: str                         # el del pedido al servicio DJ
    cfg: ConfigDJ
    enviado_en: float
    extra: bool
    vence: float                    # hasta cuándo acepta el sitio la entrega (hora del sitio)


@dataclass(frozen=True)
class _PorBajar:
    em: _Emisora
    corte: Corte
    inicio_voz: float
    duracion: float
    url: str = field(repr=False)    # nunca se muestra ni se loguea
    extra: bool


class DJCompartido:
    """`cliente`: el `ClienteDJ` de esta PC, o None sin servicio DJ o con `[dj] activo = false` (no fabrica nada, ni para sí ni
    para otros; igual se oyen las voces de otros). `puente`: el del sitio
    (`reservar_corte`, `subir_voz`, `voz_lista`, `pedir_voces`, `soltar_corte` y `desfase_reloj`). `cfg_local(clave)`: la
    config del DJ de esta PC para esa emisora (lo de quien escucha). `rutas.runtime / "voces"` es donde se guardan los clips.

    Los ganchos de la radio (`al_sintonizar`, `al_cambiar_agenda`, `al_rescan`, `agenda_local_distinta`, `al_apagar`, `al_voz`,
    `al_voces`, `al_conectar`) no esperan a ningún lock: encolan el evento y el hilo del DJ lo procesa en su próximo `paso` (o
    enseguida: lo despiertan). Así la radio nunca espera a `locutor.registrar` ni a mpv."""

    def __init__(self, cliente, locutor, puente, cfg_local: Callable[[str], ConfigDJ], rutas,
                 reloj: Callable[[], float] = time.time, fabricar_para_otros: bool = True,
                 secreto: bytes | None = None, recodificar_a=recodificar, bajar=_bajar_http, subir=_subir_http,
                 dormir: Callable[[float], None] = time.sleep, intervalo_segundos: float = PASO_SEGUNDOS,
                 avisar: Callable[[str, str], None] | None = None):
        self._cliente = cliente
        self._locutor = locutor
        self._puente = puente
        self._cfg_local = cfg_local
        self._carpeta = Path(rutas.runtime) / "voces"
        self._reloj = reloj
        self._fabricar_para_otros = fabricar_para_otros
        self._secreto = secreto
        self._recodificar = recodificar_a
        self._bajar = bajar
        self._subir = subir
        self._dormir = dormir
        self._intervalo = intervalo_segundos
        self.avisar = avisar                  # (emisora, texto): un aviso en la radio (lo conecta la radio)
        self._lock = threading.RLock()        # el estado (secciones cortas, sin red); los ganchos de la radio no lo toman
        self._turno = threading.Lock()        # un `paso` a la vez (el hilo y los tests)
        self._eventos: deque = deque()        # lo que la radio cuenta, por procesar (append y popleft no necesitan lock)
        self._activa: _Emisora | None = None
        self._djs: OrderedDict[str, dict] = OrderedDict()                 # clave -> `dj` publicado (para `config`)
        self._crudas: OrderedDict[str, Estacion] = OrderedDict()          # clave -> la última agenda cruda del sitio
        self._voces: dict[str, dict[str, _Voz]] = {}                      # clave -> corte -> voz
        self._trabajo: _Trabajo | None = None
        self._extra: tuple[_Emisora, Corte] | None = None                 # el corte de `cassette dj ahora` por reservar
        self._por_bajar: list[_PorBajar] = []
        self._generacion: dict[str | None, int] = {}                      # sube con `olvidar_voces` (por emisora; None: todas):
                                                                          # lo que se estaba bajando antes ya no se publica
        self._a_soltar: list[tuple[str, str, str]] = []                   # (usuario, emisora, corte) por soltar en el sitio
        self._a_cancelar: list[str] = []                                  # pedidos al servicio DJ por cancelar
        self._proximo: dict[str, float] = {}                              # corte -> hasta cuándo no se prueba (hora de esta PC)
        self._cerrados: set[str] = set()                                  # cortes que no se prueban más
        self._fallos: dict[str, int] = {}
        self._frenado_hasta = 0.0                                         # un rechazo global: ningún corte hasta entonces
        self._voces_dj: set[str] | None = None                            # las voces del servicio DJ (`/salud`)
        self._voces_dj_vence = 0.0
        self._error: str | None = None
        self._parar = threading.Event()
        self._despertar = threading.Event()
        self._hilo: threading.Thread | None = None
        self._hay_bajadas = threading.Event()
        self._hilo_bajadas: threading.Thread | None = None               # sin él (los tests) baja el `paso`

    def conectar_puente(self, puente, secreto: bytes | None = None) -> None:
        """El puente se crea después (en `iniciar_sitio`): hasta entonces `puente` es None y no se reserva nada."""
        with self._lock:
            self._puente = puente
            self._secreto = secreto
        self._despertar.set()

    def _sitio(self):
        puente = self._puente
        if puente is None:
            raise SinSitio("esta PC no tiene puente al sitio")
        return puente

    def _soltar(self, usuario: str, emisora: str, corte: str) -> None:
        puente = self._puente
        if puente is not None:
            puente.soltar_corte(usuario, emisora, corte)

    def _avisar(self, emisora: str, texto: str) -> None:
        """Un aviso en la radio. Nunca con el lock tomado (la radio tiene el suyo)."""
        if self.avisar is not None:
            try:
                self.avisar(emisora, texto)
            except Exception:
                _log.exception("no se pudo dejar un aviso en la radio")

    # --- el hilo ---

    def iniciar(self) -> None:
        if self._hilo is not None:
            return
        self._parar.clear()
        self._hilo = threading.Thread(target=self._correr, daemon=True, name="dj-compartido")
        self._hilo_bajadas = threading.Thread(target=self._correr_bajadas, daemon=True, name="dj-compartido-bajadas")
        self._hilo.start()
        self._hilo_bajadas.start()

    def cerrar(self) -> None:
        self._parar.set()
        self._despertar.set()
        self._hay_bajadas.set()
        for hilo in (self._hilo, self._hilo_bajadas):
            if hilo is not None:
                hilo.join(timeout=15)
        self._hilo = self._hilo_bajadas = None

    def _correr(self) -> None:
        while not self._parar.is_set():
            self._despertar.wait(self._intervalo)
            self._despertar.clear()
            if self._parar.is_set():
                break
            try:
                self.paso()
            except Exception:
                _log.exception("error inesperado en el DJ compartido")

    def _correr_bajadas(self) -> None:
        """Las bajadas van aparte, de a una (cada una con su timeout): una lenta no demora a los cortes ni a la entrega."""
        while not self._parar.is_set():
            self._hay_bajadas.wait(self._intervalo)
            self._hay_bajadas.clear()
            if self._parar.is_set():
                break
            try:
                self.bajar_pendientes()
            except Exception:
                _log.exception("error inesperado al bajar las voces del DJ compartido")

    # --- lo que la radio le cuenta (solo encolan: ver la docstring de la clase) ---

    def _encolar(self, *evento) -> None:
        self._eventos.append(evento)
        self._despertar.set()

    def al_sintonizar(self, usuario: str, estacion: Estacion, dj_publicado: dict, propia: bool) -> None:
        """Suena `estacion` (en hora del sitio) de la cadena de `usuario`; `dj_publicado` es su `dj` de la cadena y `propia`
        que es una emisora de esta PC. Con la misma emisora de antes solo se refresca lo que cambió (también la config
        publicada del dueño: el plan se recalcula). No toca la red."""
        self._encolar("sintonizar", usuario, estacion, dj_publicado, propia)

    def al_cambiar_agenda(self, estacion: Estacion, usuario: str | None = None) -> None:
        """El sitio mandó la agenda de `estacion` (en su reloj, tal como llegó: sin plegar ni retocar). `usuario`: el dueño si
        es de otra cadena; None si es de esta PC."""
        self._encolar("agenda", estacion, usuario)

    def al_rescan(self, estaciones) -> None:
        """Las emisoras de esta PC se volvieron a leer: la que suena toma sus temas nuevos (la agenda sigue siendo la del
        sitio)."""
        self._encolar("rescan", list(estaciones))

    def agenda_local_distinta(self, valor: bool, local: Estacion | None = None) -> None:
        """La agenda local de la emisora que suena no coincide con la del sitio (un pedido propio que el sitio rechazó, una
        emisora sin peticiones con un pedido local, un salto solo de esta PC): ni se reservan cortes ni se registran voces
        de esa emisora hasta que vuelva a coincidir (las que llegan se guardan). `local`: la agenda local en hora del sitio;
        una voz que está sonando y cuyo corte sigue en el plan de esa agenda no se corta."""
        self._encolar("distinta", bool(valor), local)

    def al_apagar(self) -> None:
        """Ya no suena una emisora compartida (otra emisora, la radio apagada, o vuelve el DJ de siempre)."""
        self._encolar("apagar")

    def al_conectar(self) -> None:
        """Se (re)conectó el control con el sitio: las voces que se hayan perdido de la emisora propia que suena se piden."""
        self._encolar("conectar")

    def al_voz(self, mensaje: dict) -> None:
        """Llegó `voz` del sitio (`usuario`, `emisora`, `corte`, `inicio_tema`, `inicio_voz`, `duracion`, `url`): si es de la
        emisora que suena, su corte está en el plan de esta PC y todavía no pasó su momento, se baja (en el hilo de las
        bajadas, no acá) y se toca. Todo lo demás se ignora."""
        corte_id, usuario, emisora = mensaje.get("corte"), mensaje.get("usuario"), mensaje.get("emisora")
        inicio_tema, inicio_voz, duracion, url = (mensaje.get(c) for c in ("inicio_tema", "inicio_voz", "duracion", "url"))
        if (not isinstance(corte_id, str) or not _CORTE_ID.fullmatch(corte_id) or not isinstance(url, str) or not url
                or not isinstance(usuario, str) or not isinstance(emisora, str)
                or not all(_numero(x) for x in (inicio_tema, inicio_voz, duracion)) or not 0 < duracion <= MAX_DURACION):
            _log.warning("el sitio mandó una voz que no se entiende; se ignora")
            return
        self._encolar("voz", corte_id, usuario, emisora, float(inicio_tema), float(inicio_voz), float(duracion), url)

    def al_voces(self, usuario: str, emisora: str, voces) -> None:
        """Las voces vigentes que trae la respuesta `emisora` al sintonizar (o `voces`, al pedirlas el dueño): cada una igual
        a un empuje `voz` sin los campos de la emisora."""
        if not isinstance(voces, list):
            return
        for v in voces[:50]:
            if isinstance(v, dict):
                self.al_voz({**v, "usuario": usuario, "emisora": emisora})

    def procesar_eventos(self) -> None:
        """Procesa lo que la radio contó, en el orden en que llegó (lo hace cada `paso`; también lo que necesita el estado al
        día). Con el lock tomado: no es para los ganchos de la radio."""
        with self._lock:
            while True:
                try:
                    evento = self._eventos.popleft()
                except IndexError:
                    return
                tipo, args = evento[0], evento[1:]
                try:
                    getattr(self, f"_ev_{tipo}")(*args)
                except Exception:
                    _log.exception("error inesperado al procesar %r en el DJ compartido", tipo)

    def pedir_ahora(self, en_segundos: float) -> dict:
        """`cassette dj ahora` en una emisora compartida propia: un corte extra en el primer tema con nombre que empiece dentro
        de `en_segundos` o más (como mínimo lo que hace falta para fabricarlo y esperar un poco la conexión), reservado con `extra`. Salta los temas que
        tienen un corte del plan (o una voz) a menos de lo que se descarta entre dos cortes: dos voces juntas no entran.
        ValueError con el motivo si no se puede (en una ajena, el DJ habla solo en sus cortes)."""
        self.procesar_eventos()
        with self._lock:
            em = self._activa
            if em is None:
                raise ValueError("no hay ninguna emisora compartida sintonizada")
            if not em.propia:
                raise ValueError(AJENA)
            if self._cliente is None:
                raise ValueError("el DJ no tiene servicio: poné `activo = true` y `url` en la sección [dj] del config.toml")
            if em.distinta:
                raise ValueError("la agenda de esta PC difiere de la compartida: el DJ no habla hasta que vuelva a coincidir")
            if self._trabajo is not None or self._extra is not None:
                raise ValueError("ya hay un pedido en curso: esperá a que termine")
            ahora_s = self._ahora_sitio()
            cfg = self._cfg(em)
            umbral = 2 * (cfg.duracion_maxima_segundos + cfg.retraso_voz_segundos)
            for pista, inicio in islice(transiciones(em.estacion, ahora_s + max(float(en_segundos), ANTICIPO_MINIMO + ESPERA_EXTRA)), 50):
                if not _tiene_nombre(pista):
                    continue
                if any(abs(v.corte.inicio_tema - inicio) < umbral for v in em.voces.values()) or any(
                        abs(c.inicio_tema - inicio) < umbral for c in
                        plan_de_cortes(em.estacion, cfg, inicio - umbral, inicio + umbral, self._clave_de(em))):
                    continue
                corte = self._corte_extra(em, pista, inicio)
                if corte.id in em.voces:
                    continue
                self._extra = (em, corte)
                self._despertar.set()
                return {"id": corte.id, "estacion": em.estacion.nombre, "inicio": inicio - self._desfase(),
                        "en_segundos": inicio - ahora_s, "tema": pista.titulo}
        raise ValueError("no hay un tema con artista y título para dedicarle una intervención (que no caiga sobre otra voz)")

    def olvidar_voces(self, clave: str | None = None) -> int:
        """`cassette dj limpiar`: olvida las voces que esta PC tiene de la emisora `clave` (de todas, sin clave) y borra sus
        archivos; las que estaban por bajar se descartan y el corte que se estaba fabricando se suelta (y su pedido al servicio
        DJ se cancela). Se llama después de que el locutor sacó las suyas: una voz que todavía está registrada (la que suena)
        se deja con su archivo. Nada se vuelve a bajar solo: si el sitio las reenvía (`voz`, `voces` al sintonizar o reconectar)
        entran por el flujo de siempre. Devuelve cuántos archivos se borraron."""
        self.procesar_eventos()
        with self._lock:
            registradas = self._locutor.audios_registrados() if hasattr(self._locutor, "audios_registrados") else set()
            archivos = []
            for c in [clave] if clave is not None else list(self._voces):
                voces = self._voces.get(c, {})
                for id_, v in list(voces.items()):
                    if v.audio not in registradas:
                        del voces[id_]
                        archivos.append(v.audio)
            self._por_bajar = [p for p in self._por_bajar if clave is not None and p.em.clave != clave]
            self._generacion[clave] = self._generacion.get(clave, 0) + 1     # y las que `bajar_pendientes` ya sacó tampoco se publican
            t = self._trabajo
            if t is not None and (clave is None or t.em.clave == clave):
                self._soltar_trabajo()
        borrados = 0
        for a in archivos:
            try:
                if a.parent == self._carpeta and a.exists():
                    a.unlink()
                    borrados += 1
            except OSError:
                _log.warning("no se pudo borrar la voz %s", a)
        return borrados

    def config(self, clave: str) -> ConfigDJ:
        """La config con la que se habla en esa emisora (la publicada pisando a la local): la usa el locutor."""
        dj = self._djs.get(clave)
        return config_de(dj, self._cfg_local(clave)) if dj is not None else self._cfg_local(clave)

    def estado(self) -> dict:
        self.procesar_eventos()
        with self._lock:
            em, t = self._activa, self._trabajo
            ahora_s = self._ahora_sitio()
            return {"emisora": em.clave if em else None, "propia": em.propia if em else None,
                    "distinta": em.distinta if em else None,
                    "en_curso": ({"corte": t.corte.id, "en_segundos": t.corte.inicio_tema - ahora_s} if t else None),
                    "voces": len([v for v in em.voces.values() if v.registrada]) if em else 0,
                    "error": self._error}

    # --- la vuelta ---

    def paso(self) -> None:
        with self._turno:
            ahora = self._reloj()
            self.procesar_eventos()
            self._vaciar_pendientes()
            self._limpiar(ahora)
            self._pedir_voces_publicadas()
            if self._hilo_bajadas is None:
                self.bajar_pendientes()
            with self._lock:
                em, trabajo = self._activa, self._trabajo
            if em is None or em.distinta:
                return
            if trabajo is not None:
                self._avanzar(trabajo)
            else:
                self._iniciar(em)

    # --- los eventos (con el lock tomado) ---

    def _ev_sintonizar(self, usuario: str, estacion: Estacion, dj_publicado: dict, propia: bool) -> None:
        clave = clave_de_voz(None if propia else usuario, estacion.nombre)
        self._djs.pop(clave, None)
        self._djs[clave] = dj_publicado if isinstance(dj_publicado, dict) else {}
        while len(self._djs) > 16:
            del self._djs[next(iter(self._djs))]
        cruda = self._crudas.get(clave)
        previa = self._activa
        if previa is not None and previa.clave == clave:
            previa.usuario, previa.propia, previa.dj = usuario, propia, self._djs[clave]
            previa.estacion = (replace(estacion, corrimiento=cruda.corrimiento, pedidos=cruda.pedidos)
                               if cruda is not None else replace(previa.estacion, pistas=estacion.pistas,
                                                                  fuente=estacion.fuente))
            self._revisar_voces()
            return
        self._soltar_lo_de_antes()
        base = replace(estacion, corrimiento=cruda.corrimiento, pedidos=cruda.pedidos) if cruda is not None else estacion
        em = _Emisora(usuario, clave, propia, base, self._djs[clave], self._voces.setdefault(clave, {}),
                      pedir_voces=propia)
        self._activa = em
        self._revisar_voces()                 # las que se guardaron de antes (se volvió a esta emisora): solo valen las del plan
        self._registrar_las_que_valen(em)

    def _ev_agenda(self, estacion: Estacion, usuario: str | None) -> None:
        clave = clave_de_voz(usuario, estacion.nombre)
        self._crudas.pop(clave, None)
        self._crudas[clave] = estacion
        while len(self._crudas) > 16:
            del self._crudas[next(iter(self._crudas))]
        em = self._activa
        if em is None or em.clave != clave:
            return
        em.estacion = estacion
        self._revisar_voces()

    def _ev_rescan(self, estaciones) -> None:
        em = self._activa
        if em is None or not em.propia:
            return
        nueva = next((e for e in estaciones if e.nombre == em.estacion.nombre), None)
        if nueva is None:
            return
        em.estacion = replace(em.estacion, pistas=nueva.pistas, fuente=nueva.fuente, orden_fijo=nueva.orden_fijo)
        if em.clave in self._crudas:
            self._crudas[em.clave] = replace(self._crudas[em.clave], pistas=nueva.pistas, fuente=nueva.fuente,
                                              orden_fijo=nueva.orden_fijo)
        self._revisar_voces()

    def _ev_distinta(self, valor: bool, local: Estacion | None) -> None:
        em = self._activa
        if em is None or em.distinta == valor:
            return
        em.distinta = valor
        if valor:
            self._soltar_trabajo()
            ahora_s = self._ahora_sitio()
            sacar = [v for v in em.voces.values() if v.registrada and not (
                v.inicio_voz <= ahora_s < v.fin and local is not None
                and self._corte_del_plan(em, v.corte.id, v.corte.inicio_tema, local) is not None)]
            self._sacar_del_locutor(em, sacar)
        else:
            self._registrar_las_que_valen(em)
            em.pedir_voces = em.propia          # lo que llegó mientras la agenda era distinta se pierde: se vuelve a pedir

    def _ev_apagar(self) -> None:
        em = self._activa
        self._soltar_lo_de_antes()
        if em is not None:      # el planificador (o nadie) toma la emisora: sus voces no se quedan en el locutor
            self._sacar_del_locutor(em, [v for v in em.voces.values() if v.registrada])
        self._activa = None
        self._djs.clear()

    def _ev_conectar(self) -> None:
        em = self._activa
        if em is not None and em.propia:
            em.pedir_voces = True

    def _ev_voz(self, corte_id: str, usuario: str, emisora: str, inicio_tema: float, inicio_voz: float, duracion: float,
                url: str) -> None:
        em = self._activa
        if (em is None or (em.usuario, em.estacion.nombre) != (usuario, emisora)
                or corte_id in em.voces or any(p.corte.id == corte_id for p in self._por_bajar)):
            return
        corte = self._corte_del_plan(em, corte_id, inicio_tema)
        if corte is None:
            _log.info("llegó la voz de un corte que no está en el plan de %r: se ignora", emisora[:40])
            return
        cfg = self._cfg(em)
        propio_inicio = corte.inicio_tema + (inicio_voz - inicio_tema)
        if propio_inicio + cfg.minimo_restante_segundos <= self._ahora_sitio() or duracion > cfg.duracion_maxima_segundos:
            _log.info("llegó la voz de un corte de %r que ya pasó o es muy larga: no se toca", emisora[:40])
            return
        self._por_bajar.append(_PorBajar(em, corte, propio_inicio, duracion, url, False))
        self._hay_bajadas.set()

    # --- internos: el estado (con el lock tomado) ---

    def _desfase(self) -> float:
        valor = getattr(self._puente, "desfase_reloj", None)
        return float(valor) if _numero(valor) else 0.0

    def _ahora_sitio(self) -> float:
        return self._reloj() + self._desfase()

    def _cfg(self, em: _Emisora) -> ConfigDJ:
        return config_de(em.dj, self._cfg_local(em.clave))

    def _clave_de(self, em: _Emisora):
        from cassette_fm.publicacion import clave_publica      # acá: `publicacion` importa la radio, que importa este módulo
        return clave_publica(em.estacion, self._secreto) if em.propia else None

    def _corte_extra(self, em: _Emisora, pista, inicio: float) -> Corte:
        clave = (self._clave_de(em) or (lambda p: p.clave))(pista)
        return Corte(_id(em.estacion.nombre, "extra", round(inicio, 1), clave), inicio, pista,
                     _origen(em.estacion, inicio), "inicio")

    def _corte_del_plan(self, em: _Emisora, corte_id: str, inicio_tema: float, estacion: Estacion | None = None) -> Corte | None:
        """El corte `corte_id` si está en el plan cerca de `inicio_tema` (el de esta PC, o el de `estacion` si se da), o si es
        un corte extra (`cassette dj ahora`: no está en el plan, pero su id se puede comprobar con la agenda). Un corte se
        reconoce por su id, no por su inicio: el inicio puede haberse corrido unos segundos (el `pedido_empezo` de quien pidió) y
        el corte sigue siendo el mismo; por eso se busca en `BUSQUEDA_ID` s a cada lado."""
        em_estacion = em.estacion if estacion is None else estacion
        for c in plan_de_cortes(em_estacion, self._cfg(em), inicio_tema - BUSQUEDA_ID, inicio_tema + BUSQUEDA_ID,
                                self._clave_de(em)):
            if c.id == corte_id:
                return c
        for pista, inicio in islice(transiciones(em_estacion, inicio_tema - 1.0), 3):
            if abs(inicio - inicio_tema) <= 1.0 and _tiene_nombre(pista):
                extra = self._corte_extra(replace(em, estacion=em_estacion), pista, inicio_tema)
                if extra.id == corte_id:
                    return replace(extra, inicio_tema=inicio)
        return None

    def _conservar_voz(self, em: _Emisora, v: _Voz) -> bool:
        """Con el lock tomado: ¿el corte de la voz sigue en el plan (con el mismo id)? Si sí, se queda aunque su inicio se haya
        corrido: el corte y el `inicio_voz` se recalculan con lo que la voz tenía de diferencia, y el locutor la reubica (no
        se saca)."""
        nuevo = self._corte_del_plan(em, v.corte.id, v.corte.inicio_tema)
        if nuevo is None:
            return False
        if nuevo != v.corte:
            v.inicio_voz = nuevo.inicio_tema + (v.inicio_voz - v.corte.inicio_tema)
            v.corte = nuevo
            if v.registrada:
                self._reubicar(em, v)
        return True

    def _soltar_trabajo(self) -> None:
        """Con el lock tomado: deja el trabajo en curso (suelta su corte y cancela su pedido)."""
        t, self._trabajo, self._extra = self._trabajo, None, None
        if t is not None:
            self._a_soltar.append((t.em.usuario, t.em.estacion.nombre, t.corte.id))
            self._a_cancelar.append(t.id)

    def _soltar_lo_de_antes(self) -> None:
        self._soltar_trabajo()
        self._por_bajar = []

    def _revisar_voces(self) -> None:
        """Con el lock tomado: la agenda cambió. Las voces cuyo corte ya no está en el plan (por su id) se descartan (del locutor y
        de acá); las que siguen se reubican si su corte se corrió. El trabajo en curso se suelta si su corte ya no está."""
        em = self._activa
        if em is None:
            return
        no_valen = [v for v in list(em.voces.values()) if not self._conservar_voz(em, v)]
        self._sacar_del_locutor(em, no_valen)
        for v in no_valen:
            del em.voces[v.corte.id]
        t = self._trabajo
        if t is not None and t.em is em:
            nuevo = self._corte_del_plan(em, t.corte.id, t.corte.inicio_tema)
            if nuevo is None:
                self._soltar_trabajo()
            else:
                t.corte = nuevo
        por_bajar = []
        for p in self._por_bajar:
            nuevo = self._corte_del_plan(em, p.corte.id, p.corte.inicio_tema) if p.em is em else p.corte
            if nuevo is None:
                continue
            if nuevo != p.corte:
                p = replace(p, corte=nuevo, inicio_voz=p.inicio_voz + (nuevo.inicio_tema - p.corte.inicio_tema))
            por_bajar.append(p)
        self._por_bajar = por_bajar

    def _sacar_del_locutor(self, em: _Emisora, voces: list[_Voz]) -> None:
        ids = {f"{PREFIJO_VOZ}{v.corte.id}" for v in voces if v.registrada}
        if ids:
            self._locutor.quitar(em.clave, ids)
        for v in voces:
            v.registrada = False

    def _intervencion(self, em: _Emisora, v: _Voz) -> Intervencion:
        d = self._desfase()
        return Intervencion(f"{PREFIJO_VOZ}{v.corte.id}", em.clave, v.inicio_voz - d, v.duracion, v.audio, "(voz compartida)",
                            v.corte.destino.clave, v.corte.peticion, corte=v.corte.inicio_tema - d,
                            pista_origen=v.corte.origen.clave, posicion=v.posicion)

    def _reubicar(self, em: _Emisora, v: _Voz) -> None:
        """Con el lock tomado: el corte de una voz registrada se corrió unos segundos; el locutor la mueve (sin sacarla)."""
        try:
            self._locutor.reubicar(self._intervencion(em, v))
        except ValueError as e:
            _log.warning("no se pudo reubicar la voz de un corte de %r: %s", em.estacion.nombre[:40], e)
            self._sacar_del_locutor(em, [v])

    def _registrar(self, em: _Emisora, v: _Voz) -> None:
        """Con el lock tomado: le entrega la voz al locutor, en la hora de esta PC."""
        i = self._intervencion(em, v)
        try:
            self._locutor.registrar(i)
            v.registrada = True
        except ValueError as e:
            _log.warning("no se pudo reservar la voz de un corte de %r: %s", em.estacion.nombre[:40], e)

    def _registrar_las_que_valen(self, em: _Emisora) -> None:
        if em.distinta:
            return
        ahora_s = self._ahora_sitio()
        for v in list(em.voces.values()):
            if v.registrada or v.fin <= ahora_s:
                continue
            if not self._conservar_voz(em, v):
                del em.voces[v.corte.id]
                continue
            self._registrar(em, v)

    # --- internos: la red y los archivos (sin el lock) ---

    def _vaciar_pendientes(self) -> None:
        with self._lock:
            soltar, self._a_soltar = self._a_soltar, []
            cancelar, self._a_cancelar = self._a_cancelar, []
        for usuario, emisora, corte in soltar:
            self._soltar(usuario, emisora, corte)
        for id_ in cancelar:
            if self._cliente is None:
                break
            try:
                self._cliente.cancelar(id_)
            except (ErrorDJ, ValueError) as e:
                _log.info("no se pudo cancelar el pedido %s en el servicio DJ: %s", id_, e)

    def _limpiar(self, ahora: float) -> None:
        """Olvida las voces que ya sonaron y borra los archivos viejos que ninguna voz vigente usa."""
        ahora_s = ahora + self._desfase()
        with self._lock:
            for voces in self._voces.values():
                for id_ in [i for i, v in voces.items() if v.fin + VIDA_VOZ < ahora_s]:
                    del voces[id_]
            en_uso = {v.audio for voces in self._voces.values() for v in voces.values()}
            registradas = getattr(self._locutor, "audios_registrados", None)
            if registradas is not None:
                en_uso |= set(registradas())          # lo que el locutor todavía tiene por tocar no se borra
            if len(self._cerrados) > 500:
                self._cerrados.clear()
            for tabla in (self._proximo, self._fallos):
                if len(tabla) > 500:
                    tabla.clear()
        try:
            archivos = list(self._carpeta.iterdir()) if self._carpeta.is_dir() else []
        except OSError:
            return
        for a in archivos:
            try:
                if a not in en_uso and ahora - a.stat().st_mtime > EDAD_ARCHIVOS:
                    a.unlink(missing_ok=True)
            except OSError:
                pass

    def _pedir_voces_publicadas(self) -> None:
        """El dueño no recibe las voces vigentes en la respuesta `emisora` (la emisora es suya): al sintonizar, al reconectar y
        cuando su agenda vuelve a coincidir con la del sitio se las pide (`pedir_voces`) y las trata como las que llegan."""
        with self._lock:
            em = self._activa
            if em is None or not em.pedir_voces or not em.propia or em.distinta or self._puente is None:
                return
            em.pedir_voces = False
            usuario, nombre = em.usuario, em.estacion.nombre
        try:
            r = self._sitio().pedir_voces(usuario, nombre)
        except SinSitio:
            return
        if isinstance(r, dict) and r.get("ok") is True:
            self.al_voces(usuario, nombre, r.get("voces"))
            self.procesar_eventos()

    def _generacion_de(self, clave: str) -> tuple[int, int]:
        """Con el lock tomado: cuántas veces se limpiaron las voces de `clave` (o todas)."""
        return self._generacion.get(None, 0), self._generacion.get(clave, 0)

    def bajar_pendientes(self) -> None:
        """Baja las voces que llegaron, de a una (en el hilo de las bajadas; sin él, en el `paso`) y las toca (o las guarda, si
        la agenda local es distinta)."""
        with self._lock:
            pendientes, self._por_bajar = self._por_bajar, []
            generacion = {p.em.clave: self._generacion_de(p.em.clave) for p in pendientes}
        for p in pendientes:
            with self._lock:
                em = self._activa
                valida = em is p.em and p.corte.id not in em.voces and generacion[p.em.clave] == self._generacion_de(p.em.clave)
            if not valida:
                continue
            destino = self._carpeta / f"{p.corte.id}.opus"
            try:
                self._bajar(p.url, destino, MAX_BYTES)
            except _ErrorVoz as e:
                _log.warning("no se pudo bajar una voz de %r: %s", p.em.estacion.nombre[:40], e)
                continue
            with self._lock:
                cfg = self._cfg(p.em)
                if (self._activa is not p.em or p.corte.id in p.em.voces or generacion[p.em.clave] != self._generacion_de(p.em.clave)
                        or p.inicio_voz + cfg.minimo_restante_segundos <= self._ahora_sitio()):
                    destino.unlink(missing_ok=True)       # mientras se bajaba cambió todo o se hizo tarde
                    continue
                v = _Voz(p.corte, p.inicio_voz, p.duracion, destino, p.corte.posicion, p.extra)
                p.em.voces[p.corte.id] = v
                if not p.em.distinta:
                    self._registrar(p.em, v)

    def _voz_disponible(self, cfg: ConfigDJ, ahora: float) -> bool | None:
        """¿El servicio DJ de esta PC tiene la voz de `cfg`? None si no se sabe (no contestó y no hay nada guardado): un
        timeout no es «no tengo la voz»."""
        if self._voces_dj is None or ahora >= self._voces_dj_vence:
            try:
                voces = self._cliente.salud().get("voces")
            except ErrorDJ:
                self._voces_dj_vence = ahora + VIGENCIA_VOCES_ERROR
            else:
                if isinstance(voces, list):
                    self._voces_dj = {v for v in voces if isinstance(v, str)}
                    self._voces_dj_vence = ahora + VIGENCIA_VOCES
                else:
                    self._voces_dj_vence = ahora + VIGENCIA_VOCES_ERROR
        # una mezcla de voces (`a+b`) está disponible si el servicio tiene todas sus partes
        partes = [p for p in cfg.voz.split("+") if p]
        return None if self._voces_dj is None else bool(partes) and all(p in self._voces_dj for p in partes)

    def _iniciar(self, em: _Emisora) -> None:
        """Reserva el próximo corte sin voz que esta PC puede fabricar (hasta `RESERVAS_POR_PASO` pruebas por paso). El corte
        extra de `cassette dj ahora` se consume solo cuando el sitio lo reserva; si no se puede, queda un aviso en la radio."""
        if self._cliente is None or not (em.propia or self._fabricar_para_otros):
            return
        ahora = self._reloj()
        with self._lock:
            ahora_s = self._ahora_sitio()
            cfg = self._cfg(em)
            extra = self._extra[1] if self._extra is not None and self._extra[0] is em else None
            if extra is not None and extra.inicio_tema - ahora_s < ANTICIPO_EXTRA_MINIMO:
                self._extra, extra = None, None
                return self._fallo_del_extra(em, "ya no da tiempo")
            candidatos = [(extra, True)] if extra is not None else []
            desde, hasta = ahora_s + ANTICIPO_MINIMO, ahora_s + cfg.margen_minutos * 60
            candidatos += [(c, False) for c in plan_de_cortes(em.estacion, cfg, desde, hasta, self._clave_de(em))
                           if c.id not in em.voces and c.id not in self._cerrados
                           and self._proximo.get(c.id, 0.0) <= ahora]
        if not candidatos or ahora < self._frenado_hasta:
            return
        disponible = self._voz_disponible(cfg, ahora)
        if not disponible:
            if disponible is not None:
                _log.debug("el servicio DJ de esta PC no tiene la voz %r: no se fabrica", cfg.voz)
                if extra is not None:
                    self._descartar_extra(em, "el servicio DJ no tiene la voz")
            return
        for corte, es_extra in candidatos[:RESERVAS_POR_PASO]:
            try:
                r = self._sitio().reservar_corte(em.usuario, em.estacion.nombre, corte.id, corte.inicio_tema, extra=es_extra)
            except SinSitio:
                self._proximo[corte.id] = ahora + 10.0       # el extra espera la conexión (hasta que ya no dé tiempo)
                return
            if r.get("ok") is True:
                if es_extra:
                    with self._lock:
                        self._extra = None
                vence = r.get("vence")
                self._fabricar(em, corte, cfg, es_extra, r.get("recientes"),
                               float(vence) if _numero(vence) else corte.inicio_tema - VENCE_ANTES)
                return
            if es_extra:
                self._descartar_extra(em, f"el sitio no dio el corte ({str(r.get('estado'))[:20]})")
            self._rechazado(corte, r, ahora)
            if r.get("estado") in _RECHAZOS_GLOBALES:
                self._frenado_hasta = self._proximo[corte.id]
                return

    def _descartar_extra(self, em: _Emisora, motivo: str) -> None:
        with self._lock:
            self._extra = None
        self._fallo_del_extra(em, motivo)

    def _fallo_del_extra(self, em: _Emisora, motivo: str) -> None:
        """El corte de `cassette dj ahora` no salió: se deja un aviso en la radio (fuera del lock)."""
        _log.info("no se pudo pedir el DJ ahora en %r: %s", em.estacion.nombre[:40], motivo)
        self._avisar(em.estacion.nombre, f'No se pudo pedir el DJ ahora en "{em.estacion.nombre}"')

    def _rechazado(self, corte: Corte, r: dict, ahora: float) -> None:
        estado = r.get("estado")
        if estado == "ocupado":
            hasta = r.get("hasta")
            self._proximo[corte.id] = (hasta - self._desfase() if _numero(hasta) else ahora + ESPERA_FALLO) + 1.0
        elif estado in _ESPERA_ESTADO and _ESPERA_ESTADO[estado] is None:
            self._cerrados.add(corte.id)
        else:
            self._proximo[corte.id] = ahora + _ESPERA_ESTADO.get(estado, 60.0)
        _log.debug("el sitio no dio un corte de voz: %s", str(estado)[:20])

    def _fallo(self, corte: Corte, ahora: float) -> None:
        """Algo falló con un corte reservado (ya soltado): se vuelve a probar un par de veces, no más."""
        self._fallos[corte.id] = self._fallos.get(corte.id, 0) + 1
        if self._fallos[corte.id] >= MAX_FALLOS:
            self._cerrados.add(corte.id)
        else:
            self._proximo[corte.id] = ahora + ESPERA_FALLO

    def _fabricar(self, em: _Emisora, corte: Corte, cfg: ConfigDJ, extra: bool, recientes, vence: float) -> None:
        """Con el corte reservado: le pide el clip al servicio DJ (`armar_pedido` con la config publicada, lo dicho hace poco que
        trajo el sitio, la ubicación del dueño y quién pidió). `vence`: hasta cuándo acepta el sitio la entrega; si quedan menos
        de `VIDA_MINIMA_RESERVA` s no se empieza (no da tiempo a fabricar, bajar, recodificar y subir): se suelta el corte."""
        if vence - self._ahora_sitio() < VIDA_MINIMA_RESERVA:
            _log.info("la reserva de un corte de %r vence en menos de %g s: no se fabrica", em.estacion.nombre[:40],
                      VIDA_MINIMA_RESERVA)
            self._soltar(em.usuario, em.estacion.nombre, corte.id)
            with self._lock:
                self._cerrados.add(corte.id)
            if extra:
                self._fallo_del_extra(em, "la reserva vence muy pronto")
            return
        recientes = [x for x in recientes if isinstance(x, str)] if isinstance(recientes, list) else []
        id_ = uuid.uuid4().hex
        hueco = Hueco(corte.destino, corte.inicio_tema, corte.inicio_tema + cfg.retraso_voz_segundos, corte.origen,
                      corte.posicion, corte.origen)
        pedido = armar_pedido(id_, em.estacion.nombre, hueco, cfg, recientes, peticion=corte.peticion,
                              ubicacion=ubicacion_de(em.dj), de=(corte.de or "")[:MAX_DE] or None, zona=zona_de(em.dj))
        try:
            if self._cliente.enviar(pedido) != id_:
                raise ErrorDJ("el servicio DJ contestó otro id")
        except (ErrorDJ, ValueError) as e:
            _log.warning("el servicio DJ no aceptó el pedido de una voz compartida: %s", e)
            self._soltar(em.usuario, em.estacion.nombre, corte.id)
            self._fallo(corte, self._reloj())
            if extra:
                self._fallo_del_extra(em, "el servicio DJ no aceptó el pedido")
            return
        with self._lock:
            if self._activa is not em or em.distinta:                  # mientras tanto cambió la emisora
                self._a_soltar.append((em.usuario, em.estacion.nombre, corte.id))
                self._a_cancelar.append(id_)
            else:
                self._trabajo = _Trabajo(em, corte, id_, cfg, self._reloj(), extra, vence)
        self._vaciar_pendientes()

    def _vigente(self, t: _Trabajo) -> bool:
        with self._lock:
            return self._trabajo is t

    def _abandonar(self, t: _Trabajo, motivo: str, cancelar: bool = True) -> None:
        with self._lock:
            if self._trabajo is t:
                self._trabajo = None
                self._a_soltar.append((t.em.usuario, t.em.estacion.nombre, t.corte.id))
                if cancelar:
                    self._a_cancelar.append(t.id)
                self._fallo(t.corte, self._reloj())
        _log.info("la voz de un corte de %r no se entrega: %s", t.em.estacion.nombre[:40], motivo)
        self._vaciar_pendientes()
        if t.extra:
            self._fallo_del_extra(t.em, motivo)

    def _avanzar(self, t: _Trabajo) -> None:
        ahora, ahora_s = self._reloj(), self._ahora_sitio()
        cfg = t.cfg
        if ahora_s > t.corte.inicio_tema + cfg.retraso_voz_segundos:
            return self._abandonar(t, "llegó tarde: su corte ya pasó")
        if ahora - t.enviado_en > cfg.espera_trabajo_maxima_segundos:
            return self._abandonar(t, "el servicio DJ tarda demasiado")
        try:
            estado = self._cliente.estado(t.id)
        except ErrorDJ as e:
            with self._lock:
                self._error = str(e)
            return
        with self._lock:
            self._error = None
        if estado is None:
            return self._abandonar(t, "el servicio DJ ya no conoce el pedido", cancelar=False)
        situacion = estado.get("estado")
        if situacion in ("cancelado", "error"):
            return self._abandonar(t, "el servicio DJ no lo pudo preparar", cancelar=False)
        if situacion == "listo":
            self._entregar(t, estado)

    def _entregar(self, t: _Trabajo, estado: dict) -> None:
        """El clip está listo: lo baja del servicio DJ, lo recodifica a Opus, pide el link de subida, lo sube, avisa `voz_lista` y,
        con el sitio de acuerdo, toca su copia local. Cualquier falla suelta el corte (no se reintenta)."""
        em, corte, cfg = t.em, t.corte, t.cfg
        usuario, nombre = em.usuario, em.estacion.nombre
        duracion = estado.get("duracion")
        if not _numero(duracion) or not 0 < duracion <= cfg.duracion_maxima_segundos:
            return self._abandonar(t, "el servicio DJ mandó una duración inválida")
        wav, opus = self._carpeta / f"{corte.id}.wav", self._carpeta / f"{corte.id}.opus"
        try:
            self._cliente.descargar_audio(t.id, wav)
            tamano = self._recodificar(wav, opus, canales=1, kbps=48, timeout=60)
        except (ErrorDJ, ErrorPieza) as e:
            wav.unlink(missing_ok=True)
            return self._abandonar(t, f"no se pudo preparar el clip ({e})", cancelar=False)
        if tamano > MAX_BYTES:
            opus.unlink(missing_ok=True)
            return self._abandonar(t, "el clip pesa más de lo permitido", cancelar=False)
        ahora_s = self._ahora_sitio()
        posicion = corte.posicion
        inicio = inicio_de_la_voz(posicion, corte.inicio_tema, float(duracion), cfg,
                                  semilla(nombre, "voz", corte.id), corte.origen.duracion)
        if posicion != "inicio" and inicio < ahora_s + MARGEN_ENTREGA:
            posicion, inicio = "inicio", corte.inicio_tema + cfg.retraso_voz_segundos      # ya no llega antes del corte
        if inicio + duracion - cfg.minimo_restante_segundos <= ahora_s + MARGEN_ENTREGA:
            opus.unlink(missing_ok=True)
            return self._abandonar(t, "llegó tarde: la voz ya no se alcanza a tocar", cancelar=False)
        if not self._vigente(t):
            return
        if not self._a_tiempo(inicio, t.vence):
            return self._abandonar(t, "llegó tarde: no da tiempo a pedir el link de subida", cancelar=False)
        try:
            subida = self._sitio().subir_voz(usuario, nombre, corte.id, tamano)
        except SinSitio:
            return self._abandonar(t, "sin conexión con el sitio", cancelar=False)
        datos = subida.get("subida") if subida.get("ok") is True else None
        if not isinstance(datos, dict) or not isinstance(datos.get("url"), str) or not isinstance(datos.get("encabezados"), dict):
            return self._abandonar(t, f"el sitio no dio el link de subida ({str(subida.get('estado'))[:20]})", cancelar=False)
        if not self._a_tiempo(inicio, t.vence):
            return self._abandonar(t, "llegó tarde: no da tiempo a subir el clip", cancelar=False)
        try:
            self._subir(datos["url"], datos["encabezados"], opus.read_bytes())
        except (_ErrorVoz, OSError) as e:
            return self._abandonar(t, f"no se pudo subir el clip ({e})", cancelar=False)
        usados = [u for u in estado.get("ingredientes") or [] if isinstance(u, str) and 1 <= len(u) <= MAX_USADO]
        if self._avisar_lista(t, inicio, float(duracion), usados[:MAX_RECIENTES]):
            with self._lock:
                if self._trabajo is t:
                    self._trabajo = None
                    v = _Voz(corte, inicio, float(duracion), wav, posicion, t.extra)
                    em.voces[corte.id] = v
                    self._fallos.pop(corte.id, None)
                    if self._activa is em and not em.distinta:
                        self._registrar(em, v)

    def _a_tiempo(self, inicio_voz: float, vence: float) -> bool:
        """Antes de cada paso de la entrega: ¿faltan al menos `MARGEN_ULTIMO_PASO` s para que empiece la voz **y** para que el
        sitio venza la reserva? (Hay que entregar antes de las dos cosas: pasado `vence` el sitio ya no acepta nada.)"""
        ahora_s = self._ahora_sitio()
        return inicio_voz - ahora_s >= MARGEN_ULTIMO_PASO and vence - ahora_s >= MARGEN_ULTIMO_PASO

    def _avisar_lista(self, t: _Trabajo, inicio: float, duracion: float, usados: list[str]) -> bool:
        """`voz_lista` y su respuesta: `no_llego` (el sitio todavía no ve el clip) se repite en 2 s, hasta 3 veces, y solo si
        todavía falta tiempo para la voz. True si el sitio la registró; si no, el corte se suelta."""
        em, corte = t.em, t.corte
        estado = None
        for intento in range(INTENTOS_VOZ_LISTA):
            if intento:
                self._dormir(ESPERA_NO_LLEGO)
            if not self._a_tiempo(inicio, t.vence):
                estado = "tarde"
                break
            try:
                r = self._sitio().voz_lista(em.usuario, em.estacion.nombre, corte.id, inicio, duracion, usados)
            except SinSitio:
                estado = "sin_conexion"
                continue
            estado = r.get("estado")
            if estado != "no_llego":
                break
        if estado == "ok":
            return True
        with self._lock:
            if self._trabajo is t:
                self._trabajo = None
                self._fallo(corte, self._reloj())
        self._soltar(em.usuario, em.estacion.nombre, corte.id)      # vencida, invalida, tope, no_llego...: otro lo puede tomar
        _log.info("el sitio no registró la voz de un corte de %r (%s)", em.estacion.nombre[:40], str(estado)[:20])
        if t.extra:
            self._fallo_del_extra(em, f"el sitio no registró la voz ({str(estado)[:20]})")
        return False
