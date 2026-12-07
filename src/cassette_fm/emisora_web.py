"""Crear emisoras por orden del sitio (`crear_emisora`) y publicarle qué se puede crear (`origenes`).

**Todo lo que llega del sitio es dato no confiable** (una sesión robada o un sitio comprometido pueden mandar cualquier
cosa): ninguna parte del pedido llega a un comando, a una ruta ni a un archivo. Por eso:

- el sitio nunca ve rutas: de las carpetas solo conoce el nombre y un id (`sha256` de la ruta resuelta); la ruta sale de
  una lista que esta PC **recalcula en el momento** del pedido, y tiene que seguir dentro de `raiz_musica`;
- de una playlist se acepta el id (22 caracteres base62) y la PC arma ella misma `spotify:playlist:<id>`;
- el nombre es una lista blanca de caracteres (letras, números, espacio y unos signos), no una lista de prohibidos;
- la voz es uno de los alias que la PC misma lista, y el idioma `es` o `en`;
- los errores son textos fijos: nunca repiten lo que mandó el sitio.

`validar_pedido` es la función pura que decide; `CreadorWeb` la usa, cuenta el tope por hora, y hace lo lento (leer la
playlist, escribir `estaciones.json`, el rescan de la radio) en un hilo aparte, de a uno, avisando el resultado en el
escritorio y en el estado de la radio (`aviso`, que el sitio muestra en la web)."""
import json
import logging
import queue
import threading
import time
import unicodedata
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from cassette_fm import emisora_nueva
from cassette_fm.config import ErrorConfig
from cassette_fm.origenes_web import Carpeta, alias_del_dj, carpetas_libres, emisoras_definidas, tiene_musica, voces_publicables

_log = logging.getLogger("cassette_fm")

NOMBRE_MAX = 60               # caracteres del nombre de una emisora creada desde la web
CREACIONES_POR_HORA = 10
INTENTOS_POR_MINUTO = 30      # pedidos que se atienden por minuto, también los rechazados: cada uno puede tocar el disco
CACHE_CARPETAS_S = 30.0       # cuánto vale la lista de carpetas libres que arma `_carpetas`
AVISO_CADA_S = 60.0           # el mismo aviso de rechazo en el log, a lo sumo una vez por este tiempo
_PUNTUACION = frozenset(".,'’-_()!?+:¡¿")
_HEX = frozenset("0123456789abcdef")
_BASE62 = frozenset("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
_CAMPOS = frozenset({"tipo", "id", "nombre", "spotify", "carpeta", "voz", "idioma", "peticiones"})
_IDIOMAS = ("es", "en")
_ID_MAX = 100

# los únicos errores que salen de esta PC hacia el sitio: fijos, sin eco de lo que mandó
E_FORMA = "el pedido no tiene la forma esperada"
E_NOMBRE = (f"el nombre no es válido: de 1 a {NOMBRE_MAX} letras, números, espacios y . , ' - _ ( ) ! ? + :, "
            f"sin empezar con punto ni guion")
E_REPETIDA = "ya hay una emisora con ese nombre"
E_ORIGEN = "hace falta una sola fuente: una playlist de Spotify o una carpeta"
E_PLAYLIST = "la playlist no es válida"
E_CARPETA = "esa carpeta ya no está disponible"
E_VOZ = "esa voz no existe"
E_IDIOMA = "el idioma tiene que ser es o en"
E_VOZ_IDIOMA = "esa voz no habla ese idioma"
E_PETICIONES = "las peticiones tienen que ser true o false"
E_TOPE = "demasiados pedidos de emisoras desde la web: probá más tarde"
E_NO_PUBLICA = "esta PC no publica las emisoras de la cuenta"
E_SIN_CREADOR = "esta PC no puede crear emisoras desde la web"
E_EMISORAS = "no se pueden leer las emisoras de esta PC"
E_INTERNO = "error interno"


class PedidoInvalido(Exception):
    """Un pedido que se rechaza; el único argumento es uno de los textos fijos `E_*`."""


@dataclass(frozen=True)
class Pedido:
    """Un pedido ya validado: lo único que sale de él son estos valores, armados por esta PC."""
    nombre: str
    origen: str               # `spotify:playlist:<id>` o la ruta absoluta (resuelta) de una carpeta
    voz: str | None           # un alias de los que lista esta PC
    idioma: str | None        # `es` o `en`
    peticiones: bool = True   # «Acepta peticiones del público»


# --- el nombre ---

# los Default_Ignorable_Code_Point de Unicode: no se ven (o cambian cómo se ve lo de al lado) y sirven para nombres
# «iguales» o que parecen vacíos; los de categoría `Cf` ya caerían, pero U+3164 y U+FFA0 son `Lo` y las variaciones `Mn`
_IGNORABLES = ((0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F),
               (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF),
               (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF))
MARCAS_SEGUIDAS_MAX = 2       # marcas combinantes (`M*`) seguidas: más es el «zalgo» que se sale de la línea


_ESPACIOS = " \t\n\r\x0b\x0c\u1680\u2028\u2029"       # lo que recorta `trim` de JS (tras NFKC): los tres lados recortan igual


def _ignorable(c: str) -> bool:
    return any(desde <= ord(c) <= hasta for desde, hasta in _IGNORABLES)


def _caracter_de_nombre(c: str) -> bool:
    categoria = unicodedata.category(c)
    return c == " " or c in _PUNTUACION or categoria[0] in "LM" or categoria == "Nd"


def nombre_valido(valor: object) -> str | None:
    """El nombre normalizado (NFKC, sin espacios alrededor) si sirve para una emisora creada desde la web; None si no.
    Es una lista blanca: letras, marcas, dígitos, espacio y `. , ' ’ - _ ( ) ! ? + : ¡ ¿`; con al menos una letra o dígito
    (que no sea invisible) y sin empezar con `.` ni `-`. Con eso no pasa ningún carácter de control ni de formato
    (`\\u202e`, `\\u200b`), ni los invisibles de Unicode (`\\u3164`, variaciones, etiquetas), ni más de dos marcas
    combinantes seguidas, ni `/`, `\\`, `$`, comillas inversas, `;`, `|`, `&`, `<`, `>` ni `~`. NFKC y no NFC: «Ｒｏｃｋ» es
    «Rock»."""
    if type(valor) is not str:
        return None
    nombre = unicodedata.normalize("NFKC", valor)
    if any(_ignorable(c) for c in nombre):           # antes de recortar: `trim` de JS se come U+FEFF, `strip` de Python no
        return None
    nombre = nombre.strip(_ESPACIOS)
    if not 1 <= len(nombre) <= NOMBRE_MAX or nombre[0] in ".-":
        return None
    marcas = 0
    for c in nombre:
        if _ignorable(c) or not _caracter_de_nombre(c):
            return None
        marcas = marcas + 1 if unicodedata.category(c)[0] == "M" else 0
        if marcas > MARCAS_SEGUIDAS_MAX:
            return None
    if not any(unicodedata.category(c)[0] == "L" or unicodedata.category(c) == "Nd" for c in nombre):
        return None
    return nombre


# --- validar el pedido ---

def validar_pedido(mensaje: object, emisoras: list[dict], alias: Mapping[str, str], carpetas: Sequence[Carpeta],
                   raiz: Path) -> Pedido:
    """Decide si el pedido `crear_emisora` del sitio se acepta, sin tocar nada: devuelve el `Pedido` o levanta
    `PedidoInvalido` con un texto fijo. `emisoras`: lo que hay en `estaciones.json`; `alias`: los de cassette-dj;
    `carpetas`: la lista de carpetas libres recalculada ahora (`carpetas_libres`); `raiz`: `raiz_musica`."""
    if type(mensaje) is not dict or not set(mensaje) <= _CAMPOS:
        raise PedidoInvalido(E_FORMA)
    ident = mensaje.get("id")
    if type(ident) is not str or not 1 <= len(ident) <= _ID_MAX:
        raise PedidoInvalido(E_FORMA)
    nombre = nombre_valido(mensaje.get("nombre"))
    if nombre is None:
        raise PedidoInvalido(E_NOMBRE)
    if ("spotify" in mensaje) == ("carpeta" in mensaje):
        raise PedidoInvalido(E_ORIGEN)
    origen = _origen(mensaje, carpetas, raiz)
    voz, idioma = _voz_e_idioma(mensaje, emisoras, alias)
    peticiones = mensaje.get("peticiones", True)
    if type(peticiones) is not bool:
        raise PedidoInvalido(E_PETICIONES)
    try:
        emisora_nueva.chequear_nombre(emisoras, nombre)
    except ErrorConfig:
        raise PedidoInvalido(E_REPETIDA) from None
    return Pedido(nombre, origen, voz, idioma, peticiones)


def _origen(mensaje: dict, carpetas: Sequence[Carpeta], raiz: Path) -> str:
    if "spotify" in mensaje:
        id_ = mensaje["spotify"]
        if type(id_) is not str or len(id_) != 22 or not all(c in _BASE62 for c in id_):
            raise PedidoInvalido(E_PLAYLIST)
        return f"spotify:playlist:{id_}"                     # la PC arma el texto: el recibido no se guarda
    ident = mensaje["carpeta"]
    if type(ident) is not str or len(ident) != 16 or not all(c in _HEX for c in ident):
        raise PedidoInvalido(E_CARPETA)
    encontrada = next((c for c in carpetas if c.id == ident), None)
    if encontrada is None:
        raise PedidoInvalido(E_CARPETA)
    try:     # se vuelve a resolver y a comprobar: entre la lista y ahora un symlink pudo cambiar
        ruta = encontrada.ruta.resolve(strict=True)
        base = Path(raiz).expanduser().resolve(strict=True)
        if (ruta == base or not ruta.is_relative_to(base) or not ruta.is_dir() or str(ruta) != str(ruta).strip()
                or not tiene_musica(ruta)):
            raise PedidoInvalido(E_CARPETA)
        ruta.as_posix().encode("utf-8")
    except (OSError, RuntimeError, UnicodeEncodeError):
        raise PedidoInvalido(E_CARPETA) from None
    return str(ruta)


def _voz_e_idioma(mensaje: dict, emisoras: list[dict], alias: Mapping[str, str]) -> tuple[str | None, str | None]:
    voz, idioma = mensaje.get("voz"), mensaje.get("idioma")
    if "voz" in mensaje:
        propios = {v["alias"] for v in voces_publicables(alias, emisoras)}
        if type(voz) is not str or voz not in propios:
            raise PedidoInvalido(E_VOZ)
    if "idioma" in mensaje and (type(idioma) is not str or idioma not in _IDIOMAS):
        raise PedidoInvalido(E_IDIOMA)
    if voz is not None or (idioma is not None and voces_publicables(alias, emisoras)):
        try:     # lo mismo que hará `crear`: la voz y el idioma tienen que coincidir, o haber una voz de ese idioma
            emisora_nueva.elegir_voz(alias, emisora_nueva.voces_en_uso(emisoras), idioma, voz)
        except ErrorConfig:
            raise PedidoInvalido(E_VOZ_IDIOMA) from None
    return voz, idioma


# --- ejecutar ---

class CreadorWeb:
    """Atiende las órdenes `crear_emisora`: valida enseguida (`aceptar`) y lo lento lo hace un hilo, de a una.

    `radio`: la `Radio` (para el rescan y el aviso del estado); `notificar(titulo, texto)`: la notificación de
    escritorio (el dueño se entera aunque no haya sido él); `crear`: `emisora_nueva.crear` (se inyecta en los tests)."""

    def __init__(self, cfg, rutas, radio, notificar: Callable[[str, str], None] | None = None,
                 crear: Callable = emisora_nueva.crear, reloj: Callable[[], float] = time.monotonic,
                 por_hora: int = CREACIONES_POR_HORA, intentos_por_minuto: int = INTENTOS_POR_MINUTO):
        self._cfg, self._rutas, self._radio = cfg, rutas, radio
        self._notificar = notificar
        self._crear = crear
        self._reloj = reloj
        self._por_hora = por_hora
        self._por_minuto = intentos_por_minuto
        self._lock = threading.Lock()
        self._intentos: deque[float] = deque()          # cuándo llegó cada pedido del último minuto, rechazado o no
        self._cache: tuple[str, float, list[Carpeta]] | None = None    # (emisoras, cuándo, carpetas libres)
        self._avisos: dict[str, float] = {}             # cuándo se logueó por última vez cada rechazo
        self._aceptadas: deque[float] = deque()         # cuándo (con `reloj`) se aceptó cada pedido de la última hora
        self._cola: queue.Queue[Pedido | None] = queue.Queue()
        self._hilo: threading.Thread | None = None

    def iniciar(self) -> None:
        self._hilo = threading.Thread(target=self._bucle, daemon=True, name="sitio-crear-emisora")
        self._hilo.start()

    def cerrar(self) -> None:
        self._cola.put(None)
        if self._hilo is not None:
            self._hilo.join(timeout=5)

    def esperar(self, timeout: float = 10.0) -> bool:
        """Espera a que no quede nada en cola ni en curso (para los tests); False si no terminó a tiempo."""
        fin = time.monotonic() + timeout
        while self._cola.unfinished_tasks and time.monotonic() < fin:
            time.sleep(0.01)
        return not self._cola.unfinished_tasks

    def aceptar(self, mensaje: object) -> dict:
        """La respuesta a la orden: `{"ok": True}` quiere decir «aceptada» (se crea en segundo plano) y `{"ok": False,
        "error": …}` un texto fijo. Nunca escribe nada ni llama a Spotify: eso lo hace el hilo, con el pedido ya
        validado."""
        try:
            self._contar_intento()          # antes de cualquier cosa que toque el disco
            pedido = self._validar(mensaje)
            self._contar_tope()
        except PedidoInvalido as e:
            self._avisar_poco("pedido del sitio para crear una emisora, rechazado: %s", e.args[0])
            return {"ok": False, "error": e.args[0]}
        except Exception:
            _log.exception("error al validar un pedido del sitio para crear una emisora")
            return {"ok": False, "error": E_INTERNO}
        _log.info("el sitio pidió crear la emisora «%s»", pedido.nombre)
        self._cola.put(pedido)
        return {"ok": True}

    def _validar(self, mensaje: object) -> Pedido:
        try:
            emisoras = emisoras_definidas(self._rutas)
        except ErrorConfig:
            raise PedidoInvalido(E_EMISORAS) from None
        # la lista no es la que se le mandó al sitio: se arma acá (con caché de unos segundos) y solo si el pedido es de
        # una carpeta; la ruta elegida se vuelve a comprobar entera, en el momento, en `validar_pedido`
        pide_carpeta = type(mensaje) is dict and "carpeta" in mensaje
        carpetas = self._carpetas(emisoras) if pide_carpeta else []
        return validar_pedido(mensaje, emisoras, alias_del_dj(), carpetas, self._cfg.raiz_musica)

    def _carpetas(self, emisoras: list[dict]) -> list[Carpeta]:
        """`carpetas_libres`, cacheada `CACHE_CARPETAS_S` s mientras no cambien las emisoras (escanear cuesta hasta 2 s)."""
        firma = json.dumps(emisoras, sort_keys=True, default=str)
        ahora = self._reloj()
        with self._lock:
            if self._cache is not None and self._cache[0] == firma and 0 <= ahora - self._cache[1] < CACHE_CARPETAS_S:
                return self._cache[2]
        carpetas = carpetas_libres(self._cfg.raiz_musica, emisoras)
        with self._lock:
            self._cache = (firma, ahora, carpetas)
        return carpetas

    def _contar_intento(self) -> None:
        ahora = self._reloj()
        with self._lock:
            while self._intentos and ahora - self._intentos[0] >= 60:
                self._intentos.popleft()
            if len(self._intentos) >= self._por_minuto:
                raise PedidoInvalido(E_TOPE)
            self._intentos.append(ahora)

    def _avisar_poco(self, texto: str, *args) -> None:
        """Un warning al log, el mismo texto a lo sumo una vez por `AVISO_CADA_S`: el sitio puede mandar rechazos sin parar."""
        clave, ahora = texto % args, self._reloj()
        with self._lock:
            ultimo = self._avisos.get(clave)
            if ultimo is not None and 0 <= ahora - ultimo < AVISO_CADA_S:
                return
            self._avisos[clave] = ahora
        _log.warning("%s", clave)

    def _contar_tope(self) -> None:
        ahora = self._reloj()
        with self._lock:
            while self._aceptadas and ahora - self._aceptadas[0] >= 3600:
                self._aceptadas.popleft()
            if len(self._aceptadas) >= self._por_hora:
                raise PedidoInvalido(E_TOPE)
            self._aceptadas.append(ahora)

    def _bucle(self) -> None:
        while True:
            pedido = self._cola.get()
            try:
                if pedido is None:
                    return
                self._correr(pedido)
            except Exception:
                _log.exception("error inesperado al crear una emisora pedida por el sitio")
            finally:
                self._cola.task_done()

    def _correr(self, pedido: Pedido) -> None:
        from cassette_fm.spotify.api import ErrorSpotify
        try:
            self._crear(self._rutas, self._cfg, pedido.nombre, pedido.origen, pedido.voz, pedido.idioma, None,
                        peticiones=pedido.peticiones)
        except ErrorSpotify as e:
            _log.warning("no se pudo crear «%s» (pedida por el sitio): %s", pedido.nombre, e)
            return self._avisar(pedido.nombre, False, "Spotify no dejó leer la playlist")
        except emisora_nueva.ErrorPlaylistVacia:
            return self._avisar(pedido.nombre, False, "la playlist está vacía")
        except ErrorConfig as e:
            _log.warning("no se pudo crear «%s» (pedida por el sitio): %s", pedido.nombre, e)
            return self._avisar(pedido.nombre, False, "revisá el log de la radio")
        try:
            self._radio.rescan()
        except Exception:
            _log.exception("«%s» quedó guardada pero la radio no pudo releer las emisoras", pedido.nombre)
            return self._avisar(pedido.nombre, False, "se guardó, pero la radio no pudo releer las emisoras")
        _log.info("emisora «%s» creada por pedido del sitio", pedido.nombre)
        self._avisar(pedido.nombre, True, None)

    def _avisar(self, nombre: str, bien: bool, motivo: str | None) -> None:
        """El resultado, por los dos lados: la notificación de esta PC y el `aviso` del estado (que lee la web)."""
        escritorio = (f"Se creó la emisora {nombre} desde la web" if bien
                      else f"No se pudo crear {nombre} desde la web: {motivo}")
        en_la_web = "creada desde la web" if bien else f"no se pudo crear desde la web: {motivo}"
        if self._notificar is not None:
            try:
                self._notificar("cassette-fm", escritorio)
            except Exception:
                _log.exception("no se pudo mostrar la notificación de una emisora creada desde la web")
        try:
            self._radio.dejar_aviso(nombre, en_la_web)
        except Exception:
            _log.exception("no se pudo dejar el aviso de una emisora creada desde la web")
