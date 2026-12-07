"""Crear emisoras desde la web: la forma de lo que se acepta del navegador y de lo que dice la PC que publica.

El sitio no crea nada: valida la forma, cuenta el tope y le manda la orden `crear_emisora` a la PC que publica de la
cuenta, que vuelve a validar todo (es la que decide: ver `cassette_fm/emisora_web.py`). Acá se repiten sus reglas para no
mandarle basura, pero **nada de lo que llega del navegador se manda sin pasar por estas funciones**, y lo que sale es
siempre un valor armado acá (el id de la playlist, el nombre normalizado), no el texto recibido.

Lo que dice la PC (`origenes`) tampoco es de fiar: se descarta entero si algo no cumple la forma."""
import collections
import re
import time
import unicodedata
from collections.abc import Callable

NOMBRE_MAX = 60               # el nombre de una emisora creada desde la web
NOMBRE_CARPETA_MAX = 200      # el de una carpeta que publica la PC
ALIAS_MAX = 60
MAX_CARPETAS = 300
MAX_VOCES = 100
POR_HORA = 10                 # emisoras creadas por hora y por cuenta
IDIOMAS = ("es", "en")
IDIOMAS_DE_VOZ = ("es", "en", "en-gb")

_PUNTUACION = frozenset(".,'’-_()!?+:¡¿")
_PLAYLIST = re.compile(r"(?:https?://open\.spotify\.com/(?:intl-[a-z-]+/)?playlist/|spotify:playlist:)?"
                       r"([A-Za-z0-9]{22})(?:[?#].*)?", re.ASCII)
_ID_PLAYLIST = re.compile(r"[A-Za-z0-9]{22}", re.ASCII)
_ID_CARPETA = re.compile(r"[0-9a-f]{16}", re.ASCII)
_CAMPOS = frozenset({"nombre", "spotify", "carpeta", "voz", "idioma", "peticiones"})

NOMBRE = (f"el nombre tiene que tener de 1 a {NOMBRE_MAX} letras, números, espacios y . , ' - _ ( ) ! ? + :, "
          f"sin empezar con punto ni guion")
ORIGEN = "elegí una sola fuente: una playlist de Spotify o una carpeta"
PLAYLIST = "el link de la playlist de Spotify no es válido"
CARPETA = "esa carpeta no es válida"
VOZ = "esa voz no es válida"
IDIOMA = "el idioma tiene que ser es o en"
PETICIONES = "las peticiones del público tienen que ser sí o no"
CAMPOS = "el pedido tiene campos que no corresponden"
TOPE = "demasiadas emisoras nuevas en la última hora: probá más tarde"


def _sin_control(texto: str) -> bool:
    """Sin caracteres de control, de formato, de separador de línea o de uso privado (salvo el espacio común)."""
    return all(unicodedata.category(c)[0] not in "CZ" or c == " " for c in texto)


# los Default_Ignorable_Code_Point de Unicode (la misma lista que la PC): no se ven y sirven para nombres «iguales» o vacíos
_IGNORABLES = ((0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F),
               (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF),
               (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF))
MARCAS_SEGUIDAS_MAX = 2       # marcas combinantes seguidas


_ESPACIOS = " \t\n\r\x0b\x0c\u1680\u2028\u2029"       # lo que recorta `trim` de JS (tras NFKC): los tres lados recortan igual


def _ignorable(c: str) -> bool:
    return any(desde <= ord(c) <= hasta for desde, hasta in _IGNORABLES)


def nombre_valido(valor: object) -> str | None:
    """El nombre normalizado (NFKC, sin espacios alrededor) o None: lista blanca de letras, marcas, dígitos, espacio y
    `. , ' ’ - _ ( ) ! ? + : ¡ ¿`, de 1 a 60 caracteres, con alguna letra o dígito y sin empezar con `.` ni `-`; sin
    invisibles de Unicode ni más de dos marcas combinantes seguidas. La misma regla que la PC."""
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
        categoria = unicodedata.category(c)
        if _ignorable(c) or not (c == " " or c in _PUNTUACION or categoria[0] in "LM" or categoria == "Nd"):
            return None
        marcas = marcas + 1 if categoria[0] == "M" else 0
        if marcas > MARCAS_SEGUIDAS_MAX:
            return None
    return nombre if any(unicodedata.category(c)[0] == "L" or unicodedata.category(c) == "Nd" for c in nombre) else None


def playlist_id(valor: object) -> str | None:
    """El id (22 caracteres base62) de lo que pegó la persona: el link, la URI o el id solo; None si no es ninguno."""
    if type(valor) is not str or len(valor) > 300:
        return None
    m = _PLAYLIST.fullmatch(valor.strip())
    return m.group(1) if m else None


def pedido_de_creacion(cuerpo: dict) -> tuple[dict | None, str | None]:
    """`(campos de la orden, None)` o `(None, texto del error)`. Los campos son nuevos, armados con lo validado."""
    if not set(cuerpo) <= _CAMPOS:
        return None, CAMPOS
    nombre = nombre_valido(cuerpo.get("nombre"))
    if nombre is None:
        return None, NOMBRE
    if ("spotify" in cuerpo) == ("carpeta" in cuerpo):
        return None, ORIGEN
    campos: dict = {"nombre": nombre}
    if "spotify" in cuerpo:
        ident = playlist_id(cuerpo["spotify"])
        if ident is None:
            return None, PLAYLIST
        campos["spotify"] = ident
    else:
        ident = cuerpo["carpeta"]
        if type(ident) is not str or _ID_CARPETA.fullmatch(ident) is None:
            return None, CARPETA
        campos["carpeta"] = ident
    for clave, error, valido in (("voz", VOZ, _alias_valido), ("idioma", IDIOMA, lambda v: v in IDIOMAS)):
        if clave in cuerpo:
            if type(cuerpo[clave]) is not str or not valido(cuerpo[clave]):
                return None, error
            campos[clave] = cuerpo[clave]
    if "peticiones" in cuerpo:
        if type(cuerpo["peticiones"]) is not bool:
            return None, PETICIONES
        campos["peticiones"] = cuerpo["peticiones"]
    return campos, None


def _alias_valido(valor: object) -> bool:
    return type(valor) is str and 1 <= len(valor) <= ALIAS_MAX and _sin_control(valor)


def origenes_validos(mensaje: dict) -> dict | None:
    """Lo que dijo la PC en `origenes`, si cumple la forma: `{"carpetas": [{"id", "nombre"}], "voces": [{"alias",
    "idioma"}]}` con topes de 300 y 100, ids de 16 hex y nombres de hasta 200 caracteres sin control. Si algo no
    cumple, None: se descarta entero."""
    carpetas, voces = mensaje.get("carpetas"), mensaje.get("voces")
    if (not isinstance(carpetas, list) or not isinstance(voces, list) or len(carpetas) > MAX_CARPETAS
            or len(voces) > MAX_VOCES):
        return None
    limpias = []
    for c in carpetas:
        if (not isinstance(c, dict) or set(c) != {"id", "nombre"} or type(c["id"]) is not str
                or _ID_CARPETA.fullmatch(c["id"]) is None or type(c["nombre"]) is not str
                or not 1 <= len(c["nombre"]) <= NOMBRE_CARPETA_MAX or not _sin_control(c["nombre"])):
            return None
        limpias.append({"id": c["id"], "nombre": c["nombre"]})
    habladas = []
    for v in voces:
        if (not isinstance(v, dict) or set(v) != {"alias", "idioma"} or not _alias_valido(v["alias"])
                or v["idioma"] not in IDIOMAS_DE_VOZ):
            return None
        habladas.append({"alias": v["alias"], "idioma": v["idioma"]})
    return {"carpetas": limpias, "voces": habladas}


SDP_MAX = 16 * 1024            # bytes de una oferta o respuesta WebRTC


def sdp_valido(sdp: object) -> bool:
    """Un SDP de texto: empieza con `v=0` y no pasa de 16 KB (en bytes)."""
    return isinstance(sdp, str) and sdp.startswith("v=0") and len(sdp.encode("utf-8", "surrogatepass")) <= SDP_MAX


class TopePorHora:
    """A lo sumo `maximo` cosas por `ventana` s (una hora) y por clave (en memoria, con ventana deslizante)."""

    def __init__(self, maximo: int = POR_HORA, reloj: Callable[[], float] = time.monotonic, ventana: float = 3600):
        self._maximo = maximo
        self._reloj = reloj
        self._ventana = ventana
        self._por_clave: dict[object, collections.deque[float]] = {}

    def disponible(self, clave: object) -> bool:
        return len(self._vigentes(clave)) < self._maximo

    def contar(self, clave: object) -> None:
        self._vigentes(clave).append(self._reloj())

    def _vigentes(self, clave: object) -> collections.deque[float]:
        hechas = self._por_clave.setdefault(clave, collections.deque())
        ahora = self._reloj()
        while hechas and ahora - hechas[0] >= self._ventana:
            hechas.popleft()
        return hechas
