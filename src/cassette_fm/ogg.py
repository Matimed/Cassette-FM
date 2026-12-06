"""Lo mínimo de un Ogg Opus (RFC 3533 y 7845) para tocar una pieza desde el medio: ubicar las páginas, el encabezado
(OpusHead y OpusTags) y el segundo en que termina cada página. Puro: solo mira `bytes`, no abre archivos.

Una pieza es un Ogg de GStreamer (`opusenc` + `oggmux`): dos páginas de encabezado y después páginas de audio, cada una con
la «granule position» (muestras a 48 kHz, contadas desde el principio y con el `pre_skip` incluido) del último paquete que
termina en ella."""
import struct
from collections.abc import Iterator
from itertools import islice
from typing import NamedTuple

_CAPTURA = b"OggS"
_CABECERA = 27                  # bytes fijos antes de la tabla de segmentos
_FRECUENCIA = 48000             # Opus siempre cuenta el granule a 48 kHz
_SIN_PAQUETE = -1               # granule de una página en la que no termina ningún paquete
_CONTINUADA = 0x01              # bit de `header_type`: la página sigue un paquete de la anterior


class ErrorOgg(ValueError):
    """Lo que se leyó no es un Ogg Opus bien formado."""


class Pagina(NamedTuple):
    """Una página completa: bytes `[inicio, fin)` de los datos que se miraron."""
    inicio: int
    fin: int
    granulo: int
    serie: int
    continuada: bool = False


def _fin_de_pagina(datos: bytes, inicio: int) -> int | None:
    """Donde termina la página que empieza en `inicio` según su cabecera; None si todavía no llegó la tabla de segmentos.
    `ErrorOgg` si lo que hay no es la cabecera de una página."""
    if len(datos) < inicio + len(_CAPTURA):
        if not _CAPTURA.startswith(datos[inicio:]):
            raise ErrorOgg("no empieza con OggS")
        return None
    if datos[inicio:inicio + 4] != _CAPTURA:
        raise ErrorOgg("no empieza con OggS")
    if len(datos) < inicio + _CABECERA:
        return None
    if datos[inicio + 4] != 0:
        raise ErrorOgg("versión de Ogg desconocida")
    cuerpo = inicio + _CABECERA + datos[inicio + 26]
    if len(datos) < cuerpo:
        return None
    return cuerpo + sum(datos[inicio + _CABECERA:cuerpo])


def _leer(datos: bytes, inicio: int) -> Pagina | None:
    """La página que empieza en `inicio`; None si todavía no llegó entera. `ErrorOgg` si lo que hay no es una página."""
    fin = _fin_de_pagina(datos, inicio)
    if fin is None or len(datos) < fin:
        return None
    granulo, serie = struct.unpack_from("<qI", datos, inicio + 6)
    return Pagina(inicio, fin, granulo, serie, bool(datos[inicio + 5] & _CONTINUADA))


def paginas(datos: bytes) -> Iterator[Pagina]:
    """Cada página completa desde el principio de `datos`; corta en la primera que falta terminar. `ErrorOgg` si los datos
    no empiezan con `OggS` (o una página no empieza donde termina la anterior)."""
    inicio = 0
    while True:
        pagina = _leer(datos, inicio)
        if pagina is None:
            return
        yield pagina
        inicio = pagina.fin


def _cuerpo(datos: bytes, pagina: Pagina) -> int:
    """El byte donde empieza el cuerpo de la página (después de la cabecera y la tabla de segmentos)."""
    return pagina.inicio + _CABECERA + datos[pagina.inicio + 26]


def fin_encabezado(datos: bytes) -> int | None:
    """El byte donde terminan las dos primeras páginas (OpusHead y OpusTags); None si todavía no están completas.
    `ErrorOgg` si la primera no trae `OpusHead`."""
    primeras = list(islice(paginas(datos), 2))
    if primeras and datos[_cuerpo(datos, primeras[0]):][:8] != b"OpusHead":
        raise ErrorOgg("la primera página no trae OpusHead")
    return primeras[1].fin if len(primeras) == 2 else None


def pre_skip(datos: bytes) -> int:
    """Las muestras iniciales que el decodificador descarta, del OpusHead (la primera página)."""
    primera = next(paginas(datos), None)
    if primera is None:
        raise ErrorOgg("falta la primera página")
    cuerpo = _cuerpo(datos, primera)
    if datos[cuerpo:cuerpo + 8] != b"OpusHead" or primera.fin - cuerpo < 12:
        raise ErrorOgg("la primera página no trae OpusHead")
    return struct.unpack_from("<H", datos, cuerpo + 10)[0]


def sincronizar(datos: bytes, completo: bool = False) -> int | None:
    """El primer `OggS` de `datos` que sea una página de verdad: cabecera válida (versión 0), la página entera cabe y a
    continuación sigue otro `OggS` (o se acaban los datos). Sirve para empezar a leer desde un byte cualquiera sin
    confundirse con un `OggS` que casualmente esté dentro del audio. Una página que termina justo al final de `datos` no
    se puede confirmar (falta ver qué sigue): se espera a tener más, salvo con `completo=True` (ya no llegan más datos).
    None si todavía no hay ninguno confirmado (con más datos puede aparecer)."""
    inicio = datos.find(_CAPTURA)
    while inicio != -1:
        try:
            fin = _fin_de_pagina(datos, inicio)
        except ErrorOgg:
            fin = -1
        if fin is None or (fin != -1 and fin > len(datos)):
            return None                # puede ser la buena, pero todavía no se la puede confirmar
        if fin != -1 and (fin < len(datos) or completo) and _CAPTURA.startswith(datos[fin:fin + 4]):
            return inicio
        inicio = datos.find(_CAPTURA, inicio + 1)
    return None


def segundo_final(pagina: Pagina, pre_skip: int) -> float:
    """El segundo (del tema) en que termina el último paquete de la página. Con `granulo == -1` ningún paquete termina
    en ella: no tiene segundo, y quien busque por tiempo la salta."""
    if pagina.granulo == _SIN_PAQUETE:
        raise ErrorOgg("una página sin paquetes terminados no tiene segundo")
    return (pagina.granulo - pre_skip) / _FRECUENCIA
