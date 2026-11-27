"""Lo que esta PC publica en el sitio central: su cadena (las emisoras de Spotify, con sus temas y la voz del DJ) y la
agenda en vivo de cada una (corrimiento y pedidos en curso).

Sale en la forma exacta que acepta el sitio (`relay/cassette_relay/cadenas.py`), que rechaza el mensaje entero si una
sola cosa no cumple: por eso acá se recortan los textos largos, se saltean los temas sin URI de Spotify y se respetan
los topes, con un aviso en el log (una vez por cada cosa) en vez de que la cadena entera no llegue."""
import hashlib
import json
import logging
import math
import re
from collections.abc import Callable

from cassette_fm.biblioteca import Estacion
from cassette_fm.config import ConfigDJ
from cassette_fm.radio import agenda_de

_log = logging.getLogger("cassette_fm")

# los topes del sitio (cadenas.py)
MAX_EMISORAS = 100
MAX_TEMAS = 10_000
MAX_PEDIDOS = 50
_MAX_NOMBRE = 100
_MAX_TEXTO = 300             # titulo, artista, cancion y album
_MAX_ISRC = 20
_MAX_DJ = 50                 # voz e idioma
_URI = re.compile(r"spotify:track:[A-Za-z0-9]{22}")

_avisados: set[tuple] = set()


def version(contenido) -> str:
    """SHA-256 del JSON canónico: el mismo contenido da la misma versión."""
    canonico = json.dumps(contenido, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def _avisar(clave: tuple, mensaje: str, *args) -> None:
    """Un aviso por cosa: la cadena se revisa seguido y el problema sigue ahí hasta que el usuario lo arregle."""
    if clave not in _avisados:
        _avisados.add(clave)
        _log.warning(mensaje, *args)


def _recortar(valor, maximo: int, emisora: str):
    if isinstance(valor, str) and len(valor) > maximo:
        _avisar((emisora, "recorte"), "la emisora %r tiene textos de más de %d caracteres (títulos, artistas, "
                "álbumes o la voz del DJ): se publican recortados", emisora, maximo)
        return valor[:maximo]
    return valor


def _tema(d: dict, emisora: str) -> dict | None:
    """Un tema como lo guarda el sitio, o None si no se puede publicar (sin URI de Spotify o sin duración)."""
    uri, duracion = d.get("uri"), d.get("duracion")
    if (not isinstance(uri, str) or not _URI.fullmatch(uri) or not isinstance(duracion, (int, float))
            or isinstance(duracion, bool) or not math.isfinite(duracion) or duracion <= 0):
        return None
    return {"uri": uri, "duracion": duracion, "titulo": _recortar(d.get("titulo") or "", _MAX_TEXTO, emisora),
            **{campo: _recortar(d.get(campo), _MAX_TEXTO, emisora) for campo in ("artista", "cancion", "album")},
            "isrc": _recortar(d.get("isrc"), _MAX_ISRC, emisora)}


def _publicables(estaciones: list[Estacion]) -> list[Estacion]:
    """Las emisoras de Spotify que entran en la cadena, en orden."""
    elegidas = []
    for e in estaciones:
        if e.fuente != "spotify":
            continue
        if not e.nombre or len(e.nombre) > _MAX_NOMBRE:
            _avisar((e.nombre, "nombre"), "la emisora %r no se publica: el nombre tiene que tener entre 1 y %d "
                    "caracteres", e.nombre[:_MAX_NOMBRE] + "…", _MAX_NOMBRE)
            continue
        if len(elegidas) == MAX_EMISORAS:
            _avisar(("", "emisoras"), "hay más de %d emisoras de Spotify: el sitio acepta hasta %d, se publican las "
                    "primeras", MAX_EMISORAS, MAX_EMISORAS)
            break
        elegidas.append(e)
    return elegidas


def cadena(estaciones: list[Estacion], dj_de: Callable[[str], ConfigDJ]) -> dict:
    """`{"version", "emisoras": [{"nombre", "dj": {"voz", "idioma"}, "temas"}]}` con las emisoras de Spotify, cada una
    con sus temas en el orden de la emisora."""
    emisoras = []
    for e in _publicables(estaciones):
        temas = [_tema({"uri": p.uri, "duracion": p.duracion, "titulo": p.titulo, "artista": p.artista,
                        "cancion": p.cancion, "album": p.album, "isrc": p.isrc}, e.nombre) for p in e.pistas]
        validos = [t for t in temas if t is not None]
        if len(validos) < len(temas):
            _avisar((e.nombre, "temas"), "la emisora %r tiene %d temas sin URI de Spotify o sin duración: se publica "
                    "sin ellos", e.nombre, len(temas) - len(validos))
        if len(validos) > MAX_TEMAS:
            _avisar((e.nombre, "muchos"), "la emisora %r tiene %d temas: el sitio acepta hasta %d, se publican los "
                    "primeros", e.nombre, len(validos), MAX_TEMAS)
            validos = validos[:MAX_TEMAS]
        dj = dj_de(e.nombre)
        emisoras.append({"nombre": e.nombre, "temas": validos,
                         "dj": {"voz": _recortar(dj.voz, _MAX_DJ, e.nombre),
                                "idioma": _recortar(dj.idioma, _MAX_DJ, e.nombre)}})
    return {"version": version(emisoras), "emisoras": emisoras}


def agendas(estaciones: list[Estacion]) -> dict[str, dict]:
    """Por emisora de la cadena, `{"version", "corrimiento", "pedidos": [{"inicio", "tema"}]}` (lo de `agenda_de`). Un
    pedido sin URI de Spotify (un tema local) no se puede escuchar desde otra PC: no se publica."""
    resultado = {}
    for e in _publicables(estaciones):
        agenda = agenda_de(e)
        pedidos = []
        for p in agenda["pedidos"]:
            tema = _tema(p, e.nombre)
            if tema is not None:
                pedidos.append({"inicio": p["inicio"], "tema": tema})
        if len(pedidos) > MAX_PEDIDOS:
            _avisar((e.nombre, "pedidos"), "la emisora %r tiene %d pedidos en curso: el sitio acepta hasta %d, se "
                    "publican los primeros", e.nombre, len(pedidos), MAX_PEDIDOS)
            pedidos = pedidos[:MAX_PEDIDOS]
        contenido = {"corrimiento": agenda["corrimiento"], "pedidos": pedidos}
        resultado[e.nombre] = {"version": version(contenido), **contenido}
    return resultado
