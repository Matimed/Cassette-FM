"""La config del DJ que una emisora publicada lleva en su cadena: es del dueño y la siguen todos los que fabrican voces
para esa emisora (la voz, el idioma, la personalidad, cada cuánto y dónde habla). Lo de quien escucha (ganancia de la
voz, nivel de la música con voz, rampas, la `url` de su servicio DJ) no viaja: queda el de cada PC.

Sale en la forma que acepta el sitio (`relay/cassette_relay/cadenas.py`, `_dj`), que rechaza la cadena entera si algo
no cumple: por eso acá los números se acotan a sus rangos en vez de publicar algo inválido."""
import logging
import math
import os
import re
import threading
import time
import zoneinfo
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from cassette_fm.config import ConfigDJ, Frecuencia
from cassette_fm.dj.pedido import _VOZ, IDIOMAS
from cassette_fm.posiciones import POSICIONES

_log = logging.getLogger("cassette_fm")

# los topes del sitio (cadenas.py)
MAX_TEXTO = 50               # voz e idioma
MAX_PERSONALIDAD = 300
MODOS = ("temas", "minutos")
POSICIONES_DJ = (*POSICIONES, "mixto")

# campo -> (mínimo, máximo) de los números sueltos
RANGOS = {
    "fraccion_entre_min": (0.0, 1.0), "fraccion_entre_max": (0.0, 1.0),
    "final_antes_min_segundos": (0.0, 30.0), "final_antes_max_segundos": (0.0, 30.0),
    "duracion_maxima_segundos": (1.0, 60.0), "retraso_voz_segundos": (0.0, 10.0),
    "margen_minutos": (1.0, 30.0), "recientes_cantidad": (0, 20),
}
PARES = (("fraccion_entre_min", "fraccion_entre_max"), ("final_antes_min_segundos", "final_antes_max_segundos"))
MAX_ZONA = 64
FRECUENCIA_MAXIMA = 120.0
VELOCIDAD = (0.5, 2.0)

_ZONA = re.compile(r"[A-Za-z0-9_+/-]+")
_LOCALTIME = Path("/etc/localtime")
_TIMEZONE = Path("/etc/timezone")
_avisados: set[str] = set()


def _avisar(clave: str, mensaje: str, *args) -> None:
    if clave not in _avisados:
        _avisados.add(clave)
        _log.warning(mensaje, *args)


def _numero(valor) -> bool:
    return isinstance(valor, (int, float)) and not isinstance(valor, bool) and math.isfinite(valor)


def _acotar(valor, minimo, maximo, campo: str):
    """`valor` dentro de [minimo, maximo]: lo que no es un número o cae afuera se acota (con un aviso, una vez)."""
    if not _numero(valor):
        valor = minimo
    acotado = min(max(valor, minimo), maximo)
    if acotado != valor:
        _avisar(campo, "el DJ publicado: %s vale %s y el sitio acepta de %s a %s: se publica %s", campo, valor,
                minimo, maximo, acotado)
    return acotado


def _voz_valida(voz) -> bool:
    """Lo que acepta el servicio DJ de una voz (`dj/pedido.py`): lo demás falla en cada pedido."""
    return isinstance(voz, str) and bool(_VOZ.fullmatch(voz))


def _idioma_valido(idioma) -> bool:
    return isinstance(idioma, str) and idioma in IDIOMAS


def _ordenar(valores: dict) -> None:
    """Deja cada par (mínimo, máximo) en orden: al revés el sitio rechaza la cadena y el sorteo daría cualquier cosa."""
    for minimo, maximo in PARES:
        if minimo in valores and maximo in valores and valores[minimo] > valores[maximo]:
            valores[minimo], valores[maximo] = valores[maximo], valores[minimo]


def _ubicacion(ubicacion) -> dict | None:
    """`{"lat", "lon"}` con 1 decimal (~10 km), o None."""
    if ubicacion is None:
        return None
    try:
        lat, lon = ubicacion
    except (TypeError, ValueError):
        return None
    if not (_numero(lat) and _numero(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return {"lat": round(float(lat), 1) + 0.0, "lon": round(float(lon), 1) + 0.0}      # + 0.0: "-0.0" sale "0.0"


def _zona(zona) -> str | None:
    return zona if isinstance(zona, str) and len(zona) <= MAX_ZONA and _ZONA.fullmatch(zona) else None


def publicar_dj(cfg: ConfigDJ, ubicacion: tuple[float, float] | None, zona: str | None = None) -> dict:
    """El `dj` de una emisora en la cadena: lo que sigue quien fabrique su voz. `ubicacion` (latitud y longitud, la del
    servicio DJ de esta PC si las puso a mano; None si no) sale redondeada a 1 decimal. `zona` es la zona horaria de la
    PC del dueño (nombre IANA; None si no se sabe): la hora que dice la voz es la suya."""
    f = cfg.frecuencia
    modo = f.modo if f.modo in MODOS else "temas"
    minimo = _acotar(f.min, 0.1, FRECUENCIA_MAXIMA, "frecuencia.min")
    maximo = _acotar(f.max, minimo, FRECUENCIA_MAXIMA, "frecuencia.max")
    voz, idioma = cfg.voz[:MAX_TEXTO], cfg.idioma
    if not _voz_valida(voz) or not _idioma_valido(idioma):
        por_defecto = ConfigDJ()
        _avisar("voz", "el DJ publicado: la voz %r o el idioma %r no los acepta el servicio DJ: se publican %r y %r",
                voz, idioma, por_defecto.voz, por_defecto.idioma)
        voz = voz if _voz_valida(voz) else por_defecto.voz
        idioma = idioma if _idioma_valido(idioma) else por_defecto.idioma
    dj = {"voz": voz, "idioma": idioma,
          "velocidad": _acotar(cfg.velocidad, *VELOCIDAD, "velocidad") if cfg.velocidad is not None else None,
          "personalidad": cfg.personalidad[:MAX_PERSONALIDAD],
          "frecuencia": {"modo": modo, "min": minimo, "max": maximo},
          "posicion_voz": cfg.posicion_voz if cfg.posicion_voz in POSICIONES_DJ else "mixto"}
    for campo, (bajo, alto) in RANGOS.items():
        valor = _acotar(getattr(cfg, campo), bajo, alto, campo)
        dj[campo] = int(valor) if campo == "recientes_cantidad" else valor
    _ordenar(dj)
    dj["ubicacion"] = _ubicacion(ubicacion)
    dj["zona"] = _zona(zona)
    return dj


def _zona_conocida(nombre) -> str | None:
    """`nombre` si es una zona IANA que existe en esta PC y entra en lo que acepta el sitio; si no, None."""
    if not isinstance(nombre, str) or not nombre or len(nombre) > MAX_ZONA or not _ZONA.fullmatch(nombre):
        return None
    try:
        zoneinfo.ZoneInfo(nombre)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
        return None
    return nombre


def zona_local() -> str | None:
    """El nombre IANA de la zona horaria de esta PC (`America/Argentina/Buenos_Aires`), o None si no se sabe: `TZ`, el
    enlace de `/etc/localtime` o `/etc/timezone`."""
    candidatos = []
    tz = os.environ.get("TZ")
    if tz:
        candidatos.append(tz.lstrip(":"))
    try:
        destino = str(_LOCALTIME.resolve())
        if "zoneinfo/" in destino:
            candidatos.append(destino.split("zoneinfo/", 1)[1])
    except OSError:
        pass
    try:
        candidatos.append(_TIMEZONE.read_text().strip())
    except OSError:
        pass
    return next((z for z in map(_zona_conocida, candidatos) if z), None)


def zona_de(publicado: dict | None) -> str | None:
    """La zona horaria (nombre IANA) del dueño en el `dj` publicado, o None si no la dice o no es una que esta PC
    conozca."""
    return _zona_conocida(publicado.get("zona")) if isinstance(publicado, dict) else None


def ubicacion_de(publicado: dict | None) -> tuple[float, float] | None:
    """(latitud, longitud) del `dj` publicado, o None."""
    u = publicado.get("ubicacion") if isinstance(publicado, dict) else None
    if not isinstance(u, dict):
        return None
    lat, lon = u.get("lat"), u.get("lon")
    return (float(lat), float(lon)) if _numero(lat) and _numero(lon) else None


def config_de(publicado: dict | None, local: ConfigDJ) -> ConfigDJ:
    """La config con la que se fabrica la voz de una emisora: la publicada pisa a la local en lo que el dueño decide, y
    lo de quien escucha (`ganancia_voz_db`, `nivel_musica_con_voz`, las rampas, la `url`...) queda el local. Lo
    publicado que no tiene la forma esperada se ignora campo por campo (lo manda el sitio, pero se revisa igual)."""
    if not isinstance(publicado, dict):
        return local
    cambios: dict = {}
    if _voz_valida(publicado.get("voz")):
        cambios["voz"] = publicado["voz"][:MAX_TEXTO]
    if _idioma_valido(publicado.get("idioma")):
        cambios["idioma"] = publicado["idioma"]
    if isinstance(publicado.get("personalidad"), str):
        cambios["personalidad"] = publicado["personalidad"][:MAX_PERSONALIDAD]
    if "velocidad" in publicado:
        v = publicado["velocidad"]
        if v is None:
            cambios["velocidad"] = None
        elif _numero(v) and VELOCIDAD[0] <= v <= VELOCIDAD[1]:
            cambios["velocidad"] = float(v)
    if publicado.get("posicion_voz") in POSICIONES_DJ:
        cambios["posicion_voz"] = publicado["posicion_voz"]
    f = publicado.get("frecuencia")
    if (isinstance(f, dict) and f.get("modo") in MODOS and _numero(f.get("min")) and _numero(f.get("max"))
            and 0 < f["min"] <= f["max"] <= FRECUENCIA_MAXIMA):
        cambios["frecuencia"] = Frecuencia(f["modo"], float(f["min"]), float(f["max"]))
    for campo, (bajo, alto) in RANGOS.items():
        v = publicado.get(campo)
        if _numero(v) and bajo <= v <= alto:
            cambios[campo] = int(v) if campo == "recientes_cantidad" else float(v)
    pares = {campo: cambios.get(campo, getattr(local, campo)) for par in PARES for campo in par}
    _ordenar(pares)            # un extremo publicado puede quedar al revés del otro, que es el local
    cambios.update({campo: valor for campo, valor in pares.items() if valor != getattr(local, campo)})
    return replace(local, **cambios)


class UbicacionDelDJ:
    """La ubicación que dice el servicio DJ local (`GET /salud` → `ubicacion`), sin trabar a quien la pide: devuelve lo
    último que se supo (None al principio, o sin servicio DJ) y se refresca en un hilo cuando se vence. `cliente` es un
    `ClienteDJ` (o None sin servicio DJ)."""

    def __init__(self, cliente, reloj: Callable[[], float] = time.monotonic, vigencia: float = 300.0,
                 vigencia_error: float = 30.0):
        self._cliente = cliente
        self._reloj = reloj
        self._vigencia = vigencia
        self._vigencia_error = vigencia_error
        self._lock = threading.Lock()
        self._valor: tuple[float, float] | None = None
        self._vence = float("-inf")
        self._buscando = False

    def __call__(self) -> tuple[float, float] | None:
        if self._cliente is None:
            return None
        with self._lock:
            valor = self._valor
            if self._buscando or self._reloj() < self._vence:
                return valor
            self._buscando = True
        threading.Thread(target=self._buscar, daemon=True, name="dj-ubicacion").start()
        return valor

    def _buscar(self) -> None:
        try:
            u = self._cliente.salud().get("ubicacion")
            lat, lon = u if isinstance(u, (list, tuple)) and len(u) == 2 else (None, None)
            valor = (float(lat), float(lon)) if _numero(lat) and _numero(lon) else None
            vigencia = self._vigencia
        except Exception:                      # sin servicio DJ (o uno viejo): queda lo último que se supo
            valor, vigencia = self._valor, self._vigencia_error
        with self._lock:
            self._valor = valor
            self._vence = self._reloj() + vigencia
            self._buscando = False
