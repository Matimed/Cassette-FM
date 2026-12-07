"""Lo que esta PC publica en el sitio central: su cadena (las emisoras de Spotify y las de carpetas, con sus temas y la
voz del DJ) y la agenda en vivo de cada una (corrimiento y pedidos en curso).

Las emisoras de carpetas (`"tipo": "mp3"`) publican por tema un id (HMAC de la ruta con el secreto local, ver piezas.py),
nunca la ruta ni el nombre del archivo; sin secreto (el sitio no tiene almacenamiento de piezas) no se publican.

Sale en la forma exacta que acepta el sitio (`relay/cassette_relay/cadenas.py`), que rechaza el mensaje entero si una
sola cosa no cumple: por eso acá se recortan los textos largos, se saltean los temas sin URI de Spotify y se respetan
los topes, con un aviso en el log (una vez por cada cosa) en vez de que la cadena entera no llegue."""
import hashlib
import json
import logging
import math
import re
from collections.abc import Callable
from dataclasses import replace

from cassette_fm import piezas
from cassette_fm.biblioteca import Estacion, Pista
from cassette_fm.config import ConfigDJ
from cassette_fm.dj_publicado import MAX_PERSONALIDAD, publicar_dj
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


def _duracion_valida(duracion) -> bool:
    return (isinstance(duracion, (int, float)) and not isinstance(duracion, bool) and math.isfinite(duracion)
            and duracion > 0)


def _tema(d: dict, emisora: str) -> dict | None:
    """Un tema como lo guarda el sitio, o None si no se puede publicar (sin URI de Spotify o sin duración)."""
    uri = d.get("uri")
    if not isinstance(uri, str) or not _URI.fullmatch(uri) or not _duracion_valida(d.get("duracion")):
        return None
    return {"uri": uri, "duracion": d["duracion"], "titulo": _recortar(d.get("titulo") or "", _MAX_TEXTO, emisora),
            **{campo: _recortar(d.get(campo), _MAX_TEXTO, emisora) for campo in ("artista", "cancion", "album")},
            "isrc": _recortar(d.get("isrc"), _MAX_ISRC, emisora)}


def _tema_mp3(d: dict, emisora: str) -> dict | None:
    """Un tema de una emisora MP3 como lo guarda el sitio (con `id` en vez de `uri`), o None sin duración válida."""
    if not _duracion_valida(d.get("duracion")):
        return None
    return {"id": d["id"], "duracion": d["duracion"], "titulo": _recortar(d.get("titulo") or "", _MAX_TEXTO, emisora),
            **{campo: _recortar(d.get(campo), _MAX_TEXTO, emisora) for campo in ("artista", "cancion", "album")},
            "isrc": _recortar(d.get("isrc"), _MAX_ISRC, emisora)}


def _tipo(e: Estacion) -> str:
    return "mp3" if e.fuente == "carpeta" else "spotify"


def _publicables(estaciones: list[Estacion], secreto: bytes | None = None) -> list[Estacion]:
    """Las emisoras que entran en la cadena, en orden: las de Spotify y, si hay `secreto`, las de carpetas que no
    dicen `publicar: false`, no tienen más temas de los que acepta el sitio ni alguno sin duración válida (ninguno se
    saca: sacar uno desfasaría al oyente, que no sabría que falta; la emisora entera se queda sin publicar)."""
    elegidas = []
    for e in estaciones:
        if e.fuente not in ("spotify", "carpeta"):
            continue
        if e.fuente == "carpeta":
            if not e.publicar:
                continue
            if secreto is None:
                _avisar(("", "sin-piezas"), "el sitio no tiene almacenamiento de piezas: las emisoras de carpetas no "
                        "se publican")
                continue
            if len(e.pistas) > MAX_TEMAS:
                _avisar((e.nombre, "muchos"), "la emisora %r tiene %d temas: el sitio acepta hasta %d y una emisora "
                        "de carpeta no se publica a medias; dividila en carpetas más chicas (o poné "
                        '"publicar": false)', e.nombre, len(e.pistas), MAX_TEMAS)
                continue
            malos = sum(not _duracion_valida(p.duracion) for p in e.pistas)
            if malos:
                _avisar((e.nombre, "duracion"), "la emisora %r no se publica: %d de sus temas no tienen una duración "
                        "válida (cero, negativa o infinita) y sacarlos desfasaría a los oyentes; arreglá o sacá esos "
                        "archivos de la carpeta", e.nombre, malos)
                continue
        if not e.nombre or len(e.nombre) > _MAX_NOMBRE:
            _avisar((e.nombre, "nombre"), "la emisora %r no se publica: el nombre tiene que tener entre 1 y %d "
                    "caracteres", e.nombre[:_MAX_NOMBRE] + "…", _MAX_NOMBRE)
            continue
        if len(elegidas) == MAX_EMISORAS:
            _avisar(("", "emisoras"), "hay más de %d emisoras para publicar: el sitio acepta hasta %d, se publican las "
                    "primeras", MAX_EMISORAS, MAX_EMISORAS)
            break
        elegidas.append(e)
    return elegidas


SIN_TITULO = piezas.SIN_TITULO
_titulo_mp3 = piezas.titulo_publico


def _temas_de(e: Estacion, secreto: bytes | None) -> list[dict | None]:
    if e.fuente == "carpeta":
        # el orden base de la agenda: el oyente arma su emisora con estos temas, en este orden
        return [_tema_mp3({"id": piezas.id_de(secreto, p.ruta), "duracion": p.duracion, "titulo": _titulo_mp3(p),
                           "artista": p.artista, "cancion": p.cancion, "album": p.album, "isrc": p.isrc}, e.nombre)
                for p in sorted(e.pistas, key=lambda p: p.clave)]
    return [_tema({"uri": p.uri, "duracion": p.duracion, "titulo": p.titulo, "artista": p.artista,
                   "cancion": p.cancion, "album": p.album, "isrc": p.isrc}, e.nombre) for p in e.pistas]


def clave_publica(estacion: Estacion, secreto: bytes | None) -> Callable[[Pista], str] | None:
    """La identidad de un tema como la ven los oyentes de `estacion`, para `plan_de_cortes(..., clave_de=...)`: el id que
    se publica (HMAC de la ruta) en una emisora de carpetas; None en una de Spotify (la URI de `Pista.clave` ya es la
    de todos) y sin `secreto` (la emisora no se publica)."""
    if estacion.fuente != "carpeta" or secreto is None:
        return None
    return lambda pista: piezas.id_de(secreto, pista.ruta)


def _dj(dj: ConfigDJ, ubicacion, emisora: str, zona: str | None = None) -> dict:
    """La config del DJ de una emisora como va en la cadena (`dj_publicado.publicar_dj`), con los textos largos
    recortados y avisados como el resto."""
    dj = replace(dj, voz=_recortar(dj.voz, _MAX_DJ, emisora), idioma=_recortar(dj.idioma, _MAX_DJ, emisora),
                 personalidad=_recortar(dj.personalidad, MAX_PERSONALIDAD, emisora))
    return publicar_dj(dj, ubicacion, zona)


def cadena(estaciones: list[Estacion], dj_de: Callable[[str], ConfigDJ], secreto: bytes | None = None,
           ubicacion: tuple[float, float] | None = None, zona: str | None = None) -> dict:
    """`{"version", "emisoras": [{"nombre", "tipo", "peticiones", "dj", "temas"}]}` con las emisoras de Spotify y,
    con `secreto`, las de carpetas; cada una con sus temas (los de carpetas, por id y en el orden de su `clave`). El
    `dj` es lo que decide el dueño (ver `dj_publicado.publicar_dj`); `ubicacion` es la de su servicio DJ (con 1
    decimal, para el clima de las voces compartidas); `zona`, la zona horaria de esta PC (nombre IANA), para que la voz diga
    la hora del dueño."""
    emisoras = []
    for e in _publicables(estaciones, secreto):
        temas = _temas_de(e, secreto)
        validos = [t for t in temas if t is not None]
        if len(validos) < len(temas):
            _avisar((e.nombre, "temas"), "la emisora %r tiene %d temas sin URI de Spotify o sin duración: se publica "
                    "sin ellos", e.nombre, len(temas) - len(validos))
        if len(validos) > MAX_TEMAS:
            _avisar((e.nombre, "muchos"), "la emisora %r tiene %d temas: el sitio acepta hasta %d, se publican los "
                    "primeros", e.nombre, len(validos), MAX_TEMAS)
            validos = validos[:MAX_TEMAS]
        emisoras.append({"nombre": e.nombre, "tipo": _tipo(e), "peticiones": e.peticiones, "temas": validos,
                         "dj": _dj(dj_de(e.nombre), ubicacion, e.nombre, zona)})
    return {"version": version(emisoras), "emisoras": emisoras}


def agendas(estaciones: list[Estacion], secreto: bytes | None = None) -> dict[str, dict]:
    """Por emisora de la cadena, `{"version", "corrimiento", "pedidos": [{"inicio", "tema"}]}` (lo de `agenda_de`). Un
    pedido sin URI de Spotify (un tema local) no se puede escuchar desde otra PC: no se publica, y las emisoras MP3
    salen sin pedidos."""
    resultado = {}
    for e in _publicables(estaciones, secreto):
        agenda = agenda_de(e)
        pedidos = []
        for p in agenda["pedidos"] if e.fuente == "spotify" else ():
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
