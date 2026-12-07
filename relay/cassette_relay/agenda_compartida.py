"""La agenda de una emisora publicada, con el sitio como árbitro: las operaciones que le mandan las PCs (un pedido que se
encola, se saca o empieza; un salto) aplicadas con funciones puras sobre la forma dict que guarda el sitio.

Las reglas de la agenda (la secuencia determinista, plegar pedidos, saltar) son las de `src/cassette_fm/agenda.py` de la
PC, reescritas sobre estas formas chicas: **se mantienen iguales**. Si cambia una allá, cambia acá (hay un test que las
compara). Lo único que difiere: en la agenda compartida los pedidos se pliegan por su duración **nominal**, no por lo
que midió una PC (`plegar` real solo se usa para cortar con un salto un pedido que está sonando).

Una agenda es `{"corrimiento", "pedidos": [{"id", "inicio", "tema", "de"}]}`; el catálogo, el de la emisora guardada
(`{"tipo", "dj", "temas"}`). `aplicar` no modifica nada de lo que recibe."""
import hashlib
import math
import random
import secrets
from collections.abc import Iterator
from dataclasses import dataclass, field, replace

from .cadenas import MAX_PEDIDOS, _MAX_NOMBRE, _numero, _tema, _texto

# 2026-01-01T00:00:00Z (la misma que `agenda.EPOCA` de la PC)
EPOCA: float = 1767225600.0
# lo que un pedido puede durar de más al plegarlo (la misma que `agenda.HOLGURA_PEDIDO_SEGUNDOS`)
HOLGURA_PEDIDO_SEGUNDOS: float = 15.0

OPERACIONES = ("pedido_encolado", "pedido_sacado", "pedido_empezo", "saltar")
MAX_DURACION_PEDIDO = 600.0          # s: lo más largo que puede pedir alguien que no es el dueño
MAX_ANTICIPO = 3600.0                # s: cuánto en el futuro puede quedar el inicio de un pedido
MAX_ATRASO = 30.0                    # s: cuánto en el pasado
MAX_CORRECCION = 120.0               # s: cuánto puede corregir `pedido_empezo` el inicio de un pedido
MAX_INMINENTE = 30.0                 # s: desde cuánto antes de su hora se puede decir que un pedido empezó
MAX_SALTO = 30.0                     # s: cuánto se puede apartar el `en` de un `saltar` del reloj del sitio
MAX_SALTOS_EXTRA = 3                 # cuántos temas más se saltean buscando el `destino` de un `saltar`
_MAX_ID = 40
_MAX_DESTINO = 100               # la URI de un tema de Spotify o el id de una pieza MP3


@dataclass(frozen=True)
class _Pista:
    clave: str
    duracion: float


@dataclass(frozen=True)
class _Pedido:
    id: str
    pista: _Pista
    inicio: float
    tema: dict = field(default_factory=dict, compare=False)     # el tema como lo guarda el sitio
    de: str | None = None


@dataclass(frozen=True)
class _Estacion:
    nombre: str
    pistas: tuple[_Pista, ...]
    corrimiento: float = 0.0
    pedidos: tuple[_Pedido, ...] = ()
    orden_fijo: bool = False        # las pistas ya están en el orden base (las de una emisora MP3, en el del dueño)


# --- la agenda (copia de src/cassette_fm/agenda.py sobre las formas de acá) ---

def _mezcla(base: list[_Pista], nombre: str, k: int) -> list[_Pista]:
    semilla = int.from_bytes(hashlib.sha256(f"{nombre}\x00{k}".encode()).digest()[:8], "big")
    lista = list(base)
    random.Random(semilla).shuffle(lista)
    return lista


def _orden_ciclo(estacion: _Estacion, k: int) -> list[_Pista]:
    base = list(estacion.pistas) if estacion.orden_fijo else sorted(estacion.pistas, key=lambda p: p.clave)
    if len(base) <= 2:
        return base
    orden = _mezcla(base, estacion.nombre, k)
    if orden[0] == _mezcla(base, estacion.nombre, k - 1)[-1]:
        orden[0], orden[1] = orden[1], orden[0]
    return orden


def _secuencia(estacion: _Estacion, instante: float) -> Iterator[tuple[_Pista, float]]:
    """(tema, segundo desde el que suena) en `instante`, y después los que siguen (desde 0), sin fin."""
    if not estacion.pedidos:
        return _base(estacion, instante - estacion.corrimiento)
    return _con_pedidos(estacion, instante)


def _con_pedidos(estacion: _Estacion, instante: float) -> Iterator[tuple[_Pista, float]]:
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


def _linea(estacion: _Estacion, instante: float) -> Iterator[tuple[_Pista, float]]:
    pedidos = sorted(estacion.pedidos, key=lambda p: p.inicio)
    dentro = next((p for p in pedidos if p.inicio <= instante < p.inicio + p.pista.duracion), None)
    desde = dentro.inicio if dentro is not None else instante
    pasados = sum(p.pista.duracion for p in pedidos if p.inicio + p.pista.duracion <= desde)
    pendientes = [p for p in pedidos if p.inicio + p.pista.duracion > desde]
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
            cursor = p.inicio + p.pista.duracion
        yield pista, cursor
        cursor += pista.duracion


def _base(estacion: _Estacion, instante: float) -> Iterator[tuple[_Pista, float]]:
    ciclo = math.fsum(p.duracion for p in estacion.pistas)
    t = instante - EPOCA
    k = math.floor(t / ciclo)
    resto = max(0.0, t - k * ciclo)
    primera = True
    while True:
        for pista in _orden_ciclo(estacion, k):
            if primera:
                if resto >= pista.duracion:
                    resto -= pista.duracion
                    continue
                primera = False
                yield pista, resto
            else:
                yield pista, 0.0
        if primera:
            primera = False
            resto = 0.0
        k += 1


def _plegar(estacion: _Estacion, hasta: float) -> _Estacion:
    """Los pedidos que empezaron antes de `hasta` se pliegan al corrimiento con su duración real (hasta que empezó lo
    siguiente), con tope en la nominal más la holgura."""
    pedidos = sorted(estacion.pedidos, key=lambda p: p.inicio)
    viejos = [p for p in pedidos if p.inicio < hasta]
    if not viejos:
        return estacion
    fines = [q.inicio for q in viejos[1:]] + [hasta]
    real = sum(max(0.0, min(p.pista.duracion + HOLGURA_PEDIDO_SEGUNDOS, fin - p.inicio))
               for p, fin in zip(viejos, fines))
    return replace(estacion, corrimiento=estacion.corrimiento + real,
                   pedidos=tuple(p for p in pedidos if p.inicio >= hasta))


def _plegar_vencidos(estacion: _Estacion, ahora: float) -> _Estacion:
    """Los pedidos que ya terminaron por la agenda se pliegan con su duración nominal."""
    vencidos = [p for p in estacion.pedidos if p.inicio + p.pista.duracion <= ahora]
    if not vencidos:
        return estacion
    ids = {p.id for p in vencidos}
    return replace(estacion, corrimiento=estacion.corrimiento + sum(p.pista.duracion for p in vencidos),
                   pedidos=tuple(p for p in estacion.pedidos if p.id not in ids))


def _saltar(estacion: _Estacion, ahora: float) -> _Estacion:
    estacion = _plegar_vencidos(estacion, ahora)
    if any(p.inicio <= ahora < p.inicio + p.pista.duracion for p in estacion.pedidos):
        return _plegar(estacion, ahora)
    actual, desde = next(_secuencia(estacion, ahora))
    return replace(estacion, corrimiento=estacion.corrimiento - (actual.duracion - desde))


# --- de dict a la estación y de vuelta ---

def _id_nuevo() -> str:
    return secrets.token_hex(8)


def _estacion(nombre: str, catalogo: dict, agenda: dict) -> _Estacion | None:
    """La emisora con su agenda, o None si el catálogo no tiene temas con los que armar una. Un pedido guardado antes de
    que el sitio fuera el árbitro (sin `id`) recibe uno."""
    temas = catalogo.get("temas") if isinstance(catalogo, dict) else None
    if not temas:
        return None
    pistas = tuple(_Pista(t.get("uri") or t["id"], float(t["duracion"])) for t in temas)
    pedidos = tuple(_Pedido(p.get("id") or _id_nuevo(), _Pista(p["tema"]["uri"], float(p["tema"]["duracion"])),
                            p["inicio"], p["tema"], p.get("de")) for p in agenda.get("pedidos") or ())
    return _Estacion(nombre, pistas, float(agenda.get("corrimiento") or 0.0), pedidos,
                     orden_fijo=catalogo.get("tipo") == "mp3")


def _agenda(estacion: _Estacion) -> dict:
    pedidos = sorted(estacion.pedidos, key=lambda p: p.inicio)
    return {"corrimiento": estacion.corrimiento,
            "pedidos": [{"id": p.id, "inicio": p.inicio, "tema": p.tema, "de": p.de} for p in pedidos]}


def destino_en(nombre: str, catalogo: dict, agenda: dict | None, instante: float) -> str | None:
    """La clave (la URI, o el id de una pieza MP3) del tema que suena en `instante` según la agenda guardada, o None si
    la emisora no tiene temas. Es el destino de un corte de la voz que empieza en `instante`."""
    estacion = _estacion(nombre, catalogo, agenda or {})
    if estacion is None:
        return None
    pista, _ = next(_secuencia(estacion, instante))
    return pista.clave


# --- las operaciones ---

def aplicar(agenda: dict, op: dict, de: str, ahora: float, catalogo: dict, es_dueno: bool) -> dict | str:
    """La agenda nueva (`{"corrimiento", "pedidos"}`) que resulta de aplicar `op` (la limpia de `validar_operacion`) de
    parte de `de`, o el motivo del rechazo: `"tope"` (ya tiene un pedido sin terminar), `"largo"` (más de 600 s), `"lleno"`,
    `"no_existe"` (el pedido no está) o `"invalida"` (no se puede hacer). `ahora` es el reloj del sitio. Las emisoras
    MP3 solo aceptan `saltar` (no tienen pedidos). Con
    `pedido_encolado`, el resultado trae además `"pedido"`: el id que se le dio. Los pedidos vencidos se pliegan por su
    duración nominal."""
    tipo = op.get("op")
    if tipo not in OPERACIONES or (catalogo.get("tipo", "spotify") != "spotify" and tipo != "saltar"):
        return "invalida"
    estacion = _estacion(op.get("emisora", ""), catalogo, agenda)
    if estacion is None:
        return "invalida"
    if tipo == "saltar":
        return _op_saltar(estacion, op, de, ahora, es_dueno)
    estacion = _plegar_vencidos(estacion, ahora)
    if tipo == "pedido_encolado":
        return _op_encolar(estacion, op, de, ahora, es_dueno)
    if tipo == "pedido_sacado":
        return _op_sacar(estacion, op, de, ahora, es_dueno)
    return _op_empezo(estacion, op, de, ahora, es_dueno)


def _op_encolar(estacion: _Estacion, op: dict, de: str, ahora: float, es_dueno: bool) -> dict | str:
    tema, inicio = _tema(op.get("tema")), op.get("inicio")
    if tema is None or not _numero(inicio) or not ahora - MAX_ATRASO <= inicio <= ahora + MAX_ANTICIPO:
        return "invalida"
    if tema["duracion"] > MAX_DURACION_PEDIDO and not es_dueno:
        return "largo"
    if len(estacion.pedidos) >= MAX_PEDIDOS:
        return "lleno"
    if not es_dueno and any(p.de == de and p.inicio + p.pista.duracion > ahora for p in estacion.pedidos):
        return "tope"
    nuevo = _Pedido(_id_nuevo(), _Pista(tema["uri"], float(tema["duracion"])), inicio, tema, de)
    return {**_agenda(replace(estacion, pedidos=estacion.pedidos + (nuevo,))), "pedido": nuevo.id}


def _op_sacar(estacion: _Estacion, op: dict, de: str, ahora: float, es_dueno: bool) -> dict | str:
    pedido = next((p for p in estacion.pedidos if p.id == op.get("id")), None)
    if pedido is None:
        return "no_existe"
    if (not es_dueno and pedido.de != de) or pedido.inicio <= ahora:      # lo de otro, o ya empezó
        return "invalida"
    return _agenda(replace(estacion, pedidos=tuple(p for p in estacion.pedidos if p.id != pedido.id)))


def _op_empezo(estacion: _Estacion, op: dict, de: str, ahora: float, es_dueno: bool) -> dict | str:
    pedido = next((p for p in estacion.pedidos if p.id == op.get("id")), None)
    if pedido is None:
        return "no_existe"
    if not es_dueno and pedido.de != de:         # el inicio de un pedido lo corrige quien lo pidió (o el dueño), no otro oyente
        return "invalida"
    inicio = op.get("inicio")
    # un pedido "empieza" ahora: ni corre lejos de lo agendado ni lejos del reloj del sitio (así nadie lo va empujando),
    # y solo si ya es inminente o ya empezó (un pedido lejano no se puede mover al pasado)
    if (not _numero(inicio) or pedido.inicio > ahora + MAX_INMINENTE or abs(inicio - pedido.inicio) > MAX_CORRECCION
            or abs(inicio - ahora) > MAX_CORRECCION):
        return "invalida"
    return _agenda(replace(estacion, pedidos=tuple(replace(p, inicio=inicio) if p.id == pedido.id else p
                                                   for p in estacion.pedidos)))


def _op_saltar(estacion: _Estacion, op: dict, de: str, ahora: float, es_dueno: bool) -> dict | str:
    en = op.get("en")
    if not _numero(en) or abs(en - ahora) > MAX_SALTO:
        return "invalida"
    # un oyente que no es el dueño solo corta lo suyo: el pedido propio que suena en `en` (como cortarlo desde la app)
    if not es_dueno and not any(p.de == de and p.inicio <= en < p.inicio + p.pista.duracion for p in estacion.pedidos):
        return "invalida"
    # el instante que vio quien salta, no el de llegada
    salto = _saltar(estacion, en)
    destino = op.get("destino")
    if destino is None:
        return _agenda(salto)
    # quien salta dice qué tema espera que siga (Soloist puede haber salteado uno que no carga, o el sitio la agenda de otro
    # modo): si no es el que suena después del salto, se saltean hasta `MAX_SALTOS_EXTRA` temas más buscándolo, y si no
    # está se queda con el primer salto
    actual = salto
    for _ in range(MAX_SALTOS_EXTRA + 1):
        if next(_secuencia(actual, en))[0].clave == destino:
            return _agenda(actual)
        actual = _saltar(actual, en)
    return _agenda(salto)


# --- lo que llega de la PC ---

def validar_operacion(mensaje: object) -> dict | None:
    """`{"op", "usuario", "emisora", ...}` con solo los campos de esa operación (`tema` e `inicio`; `id`; `id` e
    `inicio`; `en` y, si lo hay, `destino`), o None si algo no cumple (tipos, largos, números finitos). El `de` no se lee: lo
    pone el sitio."""
    if not isinstance(mensaje, dict) or mensaje.get("op") not in OPERACIONES:
        return None
    tipo, usuario, emisora = mensaje["op"], mensaje.get("usuario"), mensaje.get("emisora")
    if not (_texto(usuario, _MAX_NOMBRE, vacio=False) and _texto(emisora, _MAX_NOMBRE, vacio=False)):
        return None
    base = {"op": tipo, "usuario": usuario, "emisora": emisora}
    if tipo == "pedido_encolado":
        tema = _tema(mensaje.get("tema"))
        if tema is None or not _numero(mensaje.get("inicio")):
            return None
        return {**base, "tema": tema, "inicio": mensaje["inicio"]}
    if tipo == "saltar":
        if not _numero(mensaje.get("en")):
            return None
        destino = mensaje.get("destino")           # opcional: sin él (o si no es un texto razonable) se salta sin buscar
        return {**base, "en": mensaje["en"],
                **({"destino": destino} if isinstance(destino, str) and 0 < len(destino) <= _MAX_DESTINO else {})}
    if not _texto(mensaje.get("id"), _MAX_ID, vacio=False):
        return None
    if tipo == "pedido_sacado":
        return {**base, "id": mensaje["id"]}
    return {**base, "id": mensaje["id"], "inicio": mensaje["inicio"]} if _numero(mensaje.get("inicio")) else None
