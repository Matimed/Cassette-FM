"""El plan de cortes de una emisora compartida: en qué transiciones entre temas habla el DJ y dónde cae su voz. Es una
función determinista de la agenda (la que reparte el sitio), la config publicada del dueño y semillas fijas: todas las
PCs que escuchan la emisora llegan a los mismos cortes, con los mismos ids, sin hablarse. El sitio solo registra quién
fabrica la voz de cada uno (ver docs/superpowers/specs/2026-12-06-dj-compartido-design.md).

El algoritmo está fijado así para que coincidan (cambiarlo desfasa a quien tenga otra versión):
- Ventanas de 3600 s alineadas a `EPOCA`. Cada ventana arranca su cadena de cortes de cero, con la semilla
  `semilla(emisora, "ventana", W)`: el costo y el resultado no dependen de cuánto hace que se sintonizó.
- Modo `temas`: el primer corte cae en la transición número `randint(min, max)` de la ventana y cada siguiente
  `randint(min, max)` transiciones después. Modo `minutos`: objetivo `W + uniform(min, max) * 60`; el corte es la primera
  transición desde el objetivo y el siguiente objetivo se cuenta desde ese corte.
- Un destino sin artista y canción no se anuncia: el corte pasa a la transición siguiente.
- Cada pedido de la agenda con `id` suma un corte extra en su `inicio` (`peticion="antes"`; uno sin `id` es de una
  sola PC y no cuenta). Entre dos extras a menos del umbral se queda el primero; los cortes del plan demasiado cerca
  de un extra se descartan.
- Una transición exactamente en el borde de una ventana cuenta para la que empieza ahí (con una tolerancia de
  `TOLERANCIA`, por el redondeo de los floats).
- El id de un corte del plan (y con él la posición de la voz) sale de la ventana `W`, del número `k` de la transición
  (contada desde `W`) en la que cae y de la identidad del tema destino, que en una emisora de carpetas del dueño es el id
  que publica (`clave_de`), no la ruta de su disco. No depende del instante: un corrimiento chico de la agenda (el
  `pedido_empezo` de unos segundos) no cambia los ids. El corte extra de un pedido sale del `id` del pedido.
- Un corte del plan a menos de `2 * (duracion_maxima + retraso_voz)` del corte anterior de la misma ventana se saltea (la
  cuenta de frecuencia sigue como si saliera). Entre ventanas no hace falta: el borde ya las separa."""
import hashlib
import math
import random
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from cassette_fm.agenda import EPOCA, secuencia, transiciones
from cassette_fm.biblioteca import Estacion, Pista
from cassette_fm.config import ConfigDJ
from cassette_fm.planificacion import _tiene_nombre, sortear_posicion

VENTANA_SEGUNDOS = 3600.0
MAX_CORTES = 200
TOLERANCIA = 0.0005          # s: una transición a menos de esto del borde de una ventana está en el borde


@dataclass(frozen=True)
class Corte:
    id: str                       # plan: sha256(emisora, "plan", W, k, clave del destino)[:16]; extra: sha256(emisora, "pedido", id)
    inicio_tema: float            # el corte (epoch): cuándo termina el origen y empieza el destino
    destino: Pista                # el tema que empieza
    origen: Pista                 # el que termina
    posicion: str                 # inicio | entre | final
    peticion: str | None = None   # "antes" en el corte extra de un pedido
    de: str | None = None         # quien pidió (corte de pedido)


def semilla(emisora: str, *partes) -> random.Random:
    """Un generador que sale solo de `emisora` y las `partes` (como `agenda._mezcla`: sha256, no `hash()`, que cambia
    entre procesos)."""
    texto = "\x00".join([emisora, *(str(p) for p in partes)])
    return random.Random(int.from_bytes(hashlib.sha256(texto.encode()).digest()[:8], "big"))


def _id(emisora: str, *partes) -> str:
    return hashlib.sha256("\x00".join([emisora, *(str(p) for p in partes)]).encode()).hexdigest()[:16]


def _origen(estacion: Estacion, inicio: float) -> Pista:
    return next(secuencia(estacion, inicio - 0.001))[0]


def _inicios_de_ventana(desde: float, hasta: float) -> list[float]:
    primera = EPOCA + math.floor((desde - EPOCA) / VENTANA_SEGUNDOS) * VENTANA_SEGUNDOS
    ventanas = []
    w = primera
    while w < hasta:
        ventanas.append(w)
        w = EPOCA + (math.floor((w - EPOCA) / VENTANA_SEGUNDOS) + 1) * VENTANA_SEGUNDOS
    return ventanas


def _de_la_ventana_en_orden(estacion: Estacion, w: float) -> Iterator[tuple[Pista, float]]:
    """Las transiciones de la ventana que empieza en `w`, en orden (una en `w` mismo entra; una en `w + 3600`, no)."""
    fin = w + VENTANA_SEGUNDOS
    for pista, inicio in transiciones(estacion, w - 0.001):
        if inicio < w - TOLERANCIA:
            continue
        if inicio >= fin - TOLERANCIA:
            return
        yield pista, inicio


def _de_la_ventana(estacion: Estacion, cfg: ConfigDJ, w: float) -> list[tuple[Pista, float, int]]:
    """(destino, inicio, k) de los cortes que caen en la ventana que empieza en `w`; `k` es el número de la transición (la
    primera de la ventana es la 1) en la que cae cada uno."""
    azar = semilla(estacion.nombre, "ventana", w)
    f = cfg.frecuencia
    umbral = 2 * (cfg.duracion_maxima_segundos + cfg.retraso_voz_segundos)
    cortes: list[tuple[Pista, float, int]] = []

    def agregar(pista: Pista, inicio: float, k: int) -> None:
        if not cortes or inicio - cortes[-1][1] >= umbral:         # muy cerca del anterior: se saltea (no habla)
            cortes.append((pista, inicio, k))

    if f.modo == "minutos":
        objetivo = w + azar.uniform(f.min, f.max) * 60
        for k, (pista, inicio) in enumerate(_de_la_ventana_en_orden(estacion, w), 1):
            if inicio >= objetivo and _tiene_nombre(pista):
                agregar(pista, inicio, k)
                objetivo = inicio + azar.uniform(f.min, f.max) * 60
        return cortes
    minimo = max(1, int(f.min))
    maximo = max(minimo, int(f.max))
    faltan = azar.randint(minimo, maximo)
    for k, (pista, inicio) in enumerate(_de_la_ventana_en_orden(estacion, w), 1):
        faltan -= 1
        if faltan <= 0 and _tiene_nombre(pista):
            agregar(pista, inicio, k)
            faltan = azar.randint(minimo, maximo)
    return cortes


def _corte(estacion: Estacion, cfg: ConfigDJ, destino: Pista, inicio: float, id_: str, **campos) -> Corte:
    return Corte(id_, inicio, destino, _origen(estacion, inicio),
                 sortear_posicion(cfg, semilla(estacion.nombre, "pos", id_)), **campos)


def _clave(pista: Pista) -> str:
    return pista.clave


def plan_de_cortes(estacion: Estacion, cfg: ConfigDJ, desde: float, hasta: float,
                   clave_de: Callable[[Pista], str] | None = None) -> list[Corte]:
    """Los cortes de `estacion` con `desde <= inicio_tema < hasta`, ordenados (a lo sumo `MAX_CORTES`). `clave_de` da la
    identidad de un tema destino para el id del corte (por defecto `Pista.clave`): el dueño de una emisora de carpetas
    pasa el id que publica (`publicacion.clave_publica`), porque su `clave` es la ruta de su disco y el oyente no la
    conoce."""
    if not hasta > desde or not estacion.pistas:
        return []
    umbral = 2 * (cfg.duracion_maxima_segundos + cfg.retraso_voz_segundos)
    extras = []
    ultimo = None
    # solo los pedidos con id (los de la agenda del sitio: los ven todas las PCs); el orden es el mismo en todas
    for p in sorted((p for p in estacion.pedidos if p.id and _tiene_nombre(p.pista)), key=lambda p: (p.inicio, p.id)):
        if ultimo is None or p.inicio - ultimo >= umbral:
            extras.append((p, _id(estacion.nombre, "pedido", p.id)))
            ultimo = p.inicio
    inicios_extra = [p.inicio for p, _ in extras]

    del_plan: list[Corte] = []
    for w in _inicios_de_ventana(desde, hasta):
        for destino, inicio, k in _de_la_ventana(estacion, cfg, w):
            if inicio < desde or inicio >= hasta or any(abs(inicio - e) < umbral for e in inicios_extra):
                continue
            id_ = _id(estacion.nombre, "plan", int(round(w)), k, (clave_de or _clave)(destino))
            del_plan.append(_corte(estacion, cfg, destino, inicio, id_))
        if len(del_plan) >= MAX_CORTES:
            break
    del_extras = [_corte(estacion, cfg, p.pista, p.inicio, id_, peticion="antes", de=p.de)
                  for p, id_ in extras if desde <= p.inicio < hasta]
    return sorted(del_plan + del_extras, key=lambda c: c.inicio_tema)[:MAX_CORTES]
