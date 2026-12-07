import hashlib
import math
import random
from collections.abc import Iterator
from dataclasses import replace

from cassette_fm.biblioteca import Estacion, Pedido, Pista

# 2026-01-01T00:00:00Z
EPOCA: float = 1767225600.0
# lo que un pedido puede durar de más al plegarlo: Spotify tarda en cargar el tema siguiente (o en saltar a la posición
# al retomarlo); más que esto es una pausa, y la radio sigue siendo un reloj
HOLGURA_PEDIDO_SEGUNDOS: float = 15.0
# cuánto puede apartarse el inicio de un pedido que dice el sitio del que vio empezar esta PC (lo mismo que acepta el sitio
# en `pedido_empezo`)
CORRECCION_PEDIDO_SEGUNDOS: float = 120.0
# desde cuánto de diferencia entre el inicio real de un pedido y el agendado vale la pena avisarle al sitio (`pedido_empezo`):
# menos que esto es ruido de Spotify y no cambia nada que alguien note
CORRECCION_MINIMA_SEGUNDOS: float = 2.0


def _mezcla(base: list[Pista], nombre: str, k: int) -> list[Pista]:
    semilla = int.from_bytes(hashlib.sha256(f"{nombre}\x00{k}".encode()).digest()[:8], "big")
    lista = list(base)
    random.Random(semilla).shuffle(lista)
    return lista


def orden_ciclo(estacion: Estacion, k: int) -> list[Pista]:
    base = list(estacion.pistas) if estacion.orden_fijo else sorted(estacion.pistas, key=lambda p: p.clave)
    if len(base) <= 2:
        return base
    orden = _mezcla(base, estacion.nombre, k)
    if orden[0] == _mezcla(base, estacion.nombre, k - 1)[-1]:
        # con len >= 3 el intercambio no toca el último: no hay cascada entre ciclos
        orden[0], orden[1] = orden[1], orden[0]
    return orden


def secuencia(estacion: Estacion, instante: float) -> Iterator[tuple[Pista, float]]:
    """(tema, segundo desde el que suena) en `instante`, y después los que siguen (desde 0), sin fin.

    Con pedidos: durante un pedido suena el pedido; mientras tanto la agenda "se detiene" y después sigue donde
    estaba. El corrimiento atrasa la agenda lo que ya duraron los pedidos plegados."""
    if not estacion.pedidos:
        return _base(estacion, instante - estacion.corrimiento)
    return _con_pedidos(estacion, instante)


def _duracion(p: Pedido) -> float:
    return p.pista.duracion


def _con_pedidos(estacion: Estacion, instante: float) -> Iterator[tuple[Pista, float]]:
    linea = _linea(estacion, instante)
    pista, inicio = next(linea)
    for siguiente, inicio_sig in linea:
        if inicio_sig > instante:
            break
        pista, inicio = siguiente, inicio_sig
    else:                                  # la línea es infinita: no se llega acá
        return
    yield pista, max(0.0, instante - inicio)
    yield siguiente, 0.0
    for p, _ in linea:
        yield p, 0.0


def _linea(estacion: Estacion, instante: float) -> Iterator[tuple[Pista, float]]:
    """La línea de tiempo real: (tema, epoch en que empieza), desde el tema que suena en `instante` o un poco antes.

    Cada tema termina cuando empieza el siguiente. Un pedido se mete antes del tema de la agenda que empezaría
    pasada menos de la mitad de ese tema desde el inicio del pedido (en la práctica empiezan en un borde)."""
    pedidos = sorted(estacion.pedidos, key=lambda p: p.inicio)
    dentro = next((p for p in pedidos if p.inicio <= instante < p.inicio + _duracion(p)), None)
    desde = dentro.inicio if dentro is not None else instante
    pasados = sum(_duracion(p) for p in pedidos if p.inicio + _duracion(p) <= desde)
    pendientes = [p for p in pedidos if p.inicio + _duracion(p) > desde]
    base = _base(estacion, desde - estacion.corrimiento - pasados)
    primera, d0 = next(base)
    cursor = desde - d0

    def agenda():
        yield primera
        for p, _ in base:
            yield p

    for pista in agenda():
        while pendientes and pendientes[0].inicio <= cursor + pista.duracion / 2:
            p = pendientes.pop(0)
            yield p.pista, p.inicio
            cursor = p.inicio + _duracion(p)
        yield pista, cursor
        cursor += pista.duracion


def corrimiento_total(estacion: Estacion) -> float:
    """El atraso total de la agenda contando los pedidos en curso por su duración nominal."""
    return estacion.corrimiento + sum(_duracion(p) for p in estacion.pedidos)


def con_pedido(estacion: Estacion, pista: Pista, inicio: float) -> Estacion:
    """Empezó un pedido en `inicio`: los que empezaron antes terminaron (se pliegan con lo que sonaron)."""
    plegada = plegar(estacion, inicio)
    return replace(plegada, pedidos=plegada.pedidos + (Pedido(pista, inicio),))


def empezar_pedido(estacion: Estacion, pista: Pista, inicio: float, previo: Pedido | None) -> Estacion:
    """Empezó (en `inicio`) un pedido que la agenda compartida ya tenía (`previo`, con su `id` y su `de`, y un inicio
    estimado): vuelve a la lista con el inicio real, sin duplicarse ni plegarse a sí mismo. Sin `previo`, es `con_pedido`."""
    if previo is None:
        return con_pedido(estacion, pista, inicio)
    plegada = plegar(replace(estacion, pedidos=tuple(p for p in estacion.pedidos if p != previo)),
                     inicio)
    return replace(plegada, pedidos=plegada.pedidos + (Pedido(pista, inicio, previo.id, previo.de),))


def _emparejar(nueva: Estacion, local: Estacion, ahora: float) -> list[tuple[Pedido, Pedido | None]]:
    """Cada pedido de la agenda del sitio (`nueva`) con el de `local` que esta PC ya vio empezar y es el mismo (por su `id`,
    o por su tema si el de `local` todavía no tiene `id`), o None."""
    usados: set[int] = set()
    pares = []
    for p in nueva.pedidos:
        q = next((q for i, q in enumerate(local.pedidos)
                  if i not in usados and q.inicio <= ahora and abs(q.inicio - p.inicio) <= CORRECCION_PEDIDO_SEGUNDOS
                  and ((p.id is not None and q.id == p.id) or (q.id is None and q.pista.clave == p.pista.clave))), None)
        if q is not None:
            usados.add(next(i for i, x in enumerate(local.pedidos) if x is q))
        pares.append((p, q))
    return pares


def conservar_inicios(nueva: Estacion, local: Estacion, ahora: float) -> Estacion:
    """La agenda que mandó el sitio (`nueva`) puede traer un inicio estimado para un pedido que esta PC ya vio empezar
    (`local`): ese inicio real vale más, y se queda (si no, la agenda correría al tema que suena y lo re-sintonizaría dos
    veces: con la agenda del sitio y con la corrección que le sigue). El pedido de `local` sin `id` (empezó antes de que
    llegara la agenda del sitio) se reconoce por su tema y toma el `id` del sitio."""
    if not nueva.pedidos or not local.pedidos:
        return nueva
    return replace(nueva, pedidos=tuple(p if q is None else replace(p, inicio=q.inicio, id=p.id or q.id, de=p.de or q.de)
                                        for p, q in _emparejar(nueva, local, ahora)))


def inicios_por_corregir(nueva: Estacion, local: Estacion, ahora: float) -> list[Pedido]:
    """Los pedidos que `conservar_inicios` va a reconocer por su tema (el de `local` empezó sin `id`: el sitio todavía no lo
    tenía) y cuyo inicio real se aparta `CORRECCION_MINIMA_SEGUNDOS` o más del que estimó el sitio: el sitio tiene que enterarse (`pedido_empezo`).
    Vuelven con el `id` del sitio y el inicio real."""
    if not nueva.pedidos or not local.pedidos:
        return []
    return [replace(p, inicio=q.inicio, de=p.de or q.de) for p, q in _emparejar(nueva, local, ahora)
            if q is not None and q.id is None and p.id is not None and abs(q.inicio - p.inicio) >= CORRECCION_MINIMA_SEGUNDOS]


def plegar(estacion: Estacion, hasta: float) -> Estacion:
    """En `hasta` empezó otra cosa: los pedidos que empezaron antes se pliegan al corrimiento con su duración real
    (hasta que empezó lo siguiente), con tope en la nominal más la holgura."""
    pedidos = sorted(estacion.pedidos, key=lambda p: p.inicio)
    viejos = [p for p in pedidos if p.inicio < hasta]
    if not viejos:
        return estacion
    fines = [q.inicio for q in viejos[1:]] + [hasta]
    real = sum(max(0.0, min(_duracion(p) + HOLGURA_PEDIDO_SEGUNDOS, fin - p.inicio))
               for p, fin in zip(viejos, fines))
    return replace(estacion, corrimiento=estacion.corrimiento + real,
                   pedidos=tuple(p for p in pedidos if p.inicio >= hasta))


def plegar_vencidos(estacion: Estacion, ahora: float) -> Estacion:
    """Los pedidos que ya terminaron por la agenda (sin que se viera el tema siguiente) se pliegan con su duración
    nominal: la agenda da lo mismo que antes, pero la lista queda corta."""
    vencidos = [p for p in estacion.pedidos if p.inicio + _duracion(p) <= ahora]
    if not vencidos:
        return estacion
    return replace(estacion, corrimiento=estacion.corrimiento + sum(_duracion(p) for p in vencidos),
                   pedidos=tuple(p for p in estacion.pedidos if p not in vencidos))


def saltar(estacion: Estacion, ahora: float) -> Estacion:
    """El tema que suena en `ahora` se corta y pasa el que sigue, desde 0. Un pedido que suena se pliega con lo que
    alcanzó a sonar (la agenda sigue donde estaba); un tema de la agenda adelanta el corrimiento lo que le faltaba. Los
    pedidos futuros, anclados por su inicio, no se tocan."""
    estacion = plegar_vencidos(estacion, ahora)
    if any(p.inicio <= ahora < p.inicio + _duracion(p) for p in estacion.pedidos):
        return plegar(estacion, ahora)
    actual, desde = next(secuencia(estacion, ahora))
    return replace(estacion, corrimiento=estacion.corrimiento - (actual.duracion - desde))


def _base(estacion: Estacion, instante: float) -> Iterator[tuple[Pista, float]]:
    """La agenda determinista sin pedidos ni corrimiento."""
    if not estacion.pistas:
        raise ValueError(f"la estación {estacion.nombre!r} no tiene pistas")
    ciclo = math.fsum(p.duracion for p in estacion.pistas)   # exacta: no depende del orden de las pistas
    t = instante - EPOCA
    k = math.floor(t / ciclo)
    resto = max(0.0, t - k * ciclo)  # puede salir -ε por redondeo justo en un borde
    primera = True
    while True:
        for pista in orden_ciclo(estacion, k):
            if primera:
                if resto >= pista.duracion:
                    resto -= pista.duracion
                    continue
                primera = False
                yield pista, resto
            else:
                yield pista, 0.0
        if primera:
            # error de redondeo: el resto quedó en el borde del ciclo
            primera = False
            resto = 0.0
        k += 1


def transiciones(estacion: Estacion, instante: float) -> Iterator[tuple[Pista, float]]:
    """(tema que empieza, epoch de su inicio) para todos los temas posteriores a `instante`, en orden."""
    siguientes = secuencia(estacion, instante)
    actual, desde = next(siguientes)
    inicio = instante + (actual.duracion - desde)
    for pista, _ in siguientes:
        yield pista, inicio
        inicio += pista.duracion


def desfase(estacion: Estacion, pista: Pista, instante: float) -> float | None:
    """Cuánto se aparta la música real del reloj cuando `pista` acaba de empezar a sonar.

    > 0: la agenda ya contó esos segundos de `pista` (la música real va atrasada);
    < 0: la agenda todavía está en el tema anterior y `pista` empieza en |valor| s (la real va adelantada);
    None: `pista` no es ni el tema actual ni el siguiente de la agenda.
    """
    it = secuencia(estacion, instante)
    actual, desde = next(it)
    siguiente, _ = next(it)
    candidatos = []
    if actual == pista:
        candidatos.append(desde)
    if siguiente == pista:
        candidatos.append(-(actual.duracion - desde))
    return min(candidatos, key=abs) if candidatos else None
