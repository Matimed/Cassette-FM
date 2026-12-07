"""Las piezas: el índice, en memoria, de lo que el sitio guarda en el almacenamiento S3 (un tema recodificado por
pieza), y el tope duro que lo mantiene dentro del plan gratuito del proveedor.

El audio nunca pasa por acá: el sitio solo firma links (la PC sube y el oyente baja directo del almacenamiento) y
lleva las cuentas. El tope se garantiza así:

- **Almacenamiento:** solo se sube lo que el sitio reservó, con el tamaño firmado, y antes de reservar se borra lo menos
  usado; el índice cuenta lo reservado y lo listo, y nunca pasa `piezas_max_bytes`. Una pieza que no se pudo borrar
  sigue contando (como una reserva que se reintenta), y una reserva vencida se borra del almacenamiento antes de soltar
  su lugar.
- **Operaciones y salida:** cada link firmado y cada pedido al almacenamiento se cuenta, por mes y por día UTC; al
  llegar a `piezas_corte` de un tope del plan gratuito de cualquier rubro, el sitio deja de firmar (`cortado`) hasta
  el mes siguiente (topes mensuales) o hasta las 00:00 UTC (los diarios de B2: 1 GB de bajada, 2.500 clase B, 2.500
  clase C). Un tope en 0 no corta. Un corte manual (`cortar`) dura hasta `reanudar`; el automático no se levanta a mano.
- **Una PC no quema la cuota compartida:** cada reserva admite `MAX_VERIFICACIONES` verificaciones, y cada cuenta
  `OPERACIONES_HORA` entre reservas firmadas y verificaciones por hora; pasado el tope, `reservar` da `sin_lugar` y
  `subida` da False sin preguntarle al almacenamiento.
- **Links:** vencen a los 300 s (subida) y 120 s (bajada); cada cuenta tiene un tope de links de bajada por hora.

La lógica corre toda en el loop del sitio: los métodos síncronos no esperan nada, los `async` hablan con el
almacenamiento (reservar, subida, borrar_cuenta) y las reservas van de a una (un lock)."""
import asyncio
import dataclasses
import logging
import re
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .config import Ajustes

if TYPE_CHECKING:
    from .almacen import Almacen

_log = logging.getLogger("cassette_relay.piezas")

MAX_BYTES = 50_000_000      # tope por pieza
MAX_RESERVAS = 100          # reservas vigentes por cuenta (la ventana por defecto es 20; una PC no acapara el almacenamiento)
MAX_VERIFICACIONES = 3      # `HEAD` (clase B) que admite cada reserva: pasado eso, `pieza_subida` contesta que no sin preguntar
OPERACIONES_HORA = 300      # reservas firmadas (clase A) más verificaciones (clase B) por cuenta y por hora, ventana deslizante
JOVEN = 1800.0              # s: la reconciliación nunca borra un objeto modificado hace menos que esto
RESERVA = 900.0             # s que vale una reserva si la PC no avisa `pieza_subida`
VIGENCIA_SUBIDA = 300       # s que vale el link de subida (lo firma `S3.url_subida`)
PROTEGIDA = 600.0           # s que una pieza no se borra después de usarse (subida o link de bajada)
HORA = 3600.0
RUBROS = ("clase_a", "clase_b", "clase_c", "salida")     # lo que se cuenta por mes
DIARIOS = ("clase_b", "clase_c", "salida")                # y por día UTC: los topes diarios de la cuenta gratis de B2


_ID = re.compile(r"[0-9a-f]{32}")


def clave_de(cuenta_id: int, id: str) -> str:
    """La clave del objeto de una pieza. Solo con un id de tema (32 hex): lo que firman los links nunca puede salirse de
    `temas/<cuenta>/` ni apuntar a otro objeto, aunque quien llama no haya mirado el catálogo."""
    if type(cuenta_id) is not int or type(id) is not str or not _ID.fullmatch(id):
        raise ValueError("el id de una pieza tiene que ser de 32 hex en minúscula")
    return f"temas/{cuenta_id}/{id}.opus"


def _de_clave(clave: str) -> tuple[int, str] | None:
    """`(cuenta_id, id)` de la clave de un objeto, o None si no tiene la forma de una pieza."""
    partes = clave.split("/")
    if len(partes) != 3 or partes[0] != "temas" or not partes[1].isdecimal() or not partes[2].endswith(".opus"):
        return None
    cuenta_id, id = int(partes[1]), partes[2][:-len(".opus")]
    return (cuenta_id, id) if clave_de(cuenta_id, id) == clave else None


@dataclass
class Pieza:
    cuenta_id: int
    id: str
    tamano: int
    estado: str                 # "reservada" | "lista"
    subida: float               # cuándo se reservó o subió
    uso: float                  # último uso: la subida o el último link de bajada firmado
    reserva_vence: float | None = None
    verificaciones: int = 0     # los `HEAD` que ya se hicieron sobre esta reserva


class Piezas:
    def __init__(self, s3, ajustes: Ajustes, reloj: Callable[[], float] = time.time):
        self._s3 = s3
        self._ajustes = ajustes
        self._reloj = reloj
        self._piezas: dict[tuple[int, str], Pieza] = {}
        self._bytes = 0                                     # lo reservado y lo listo
        self._lock = asyncio.Lock()                         # las reservas van de a una
        self._links: dict[int, deque[float]] = {}           # cuenta -> instantes de sus links de bajada de la última hora
        self._operaciones: dict[int, deque[float]] = {}     # cuenta -> instantes de sus reservas y verificaciones de la última hora
        self._uso: dict[str, dict[str, int]] = {}           # mes -> rubro -> valor
        self._deltas: dict[str, dict[str, int]] = {}        # mes -> rubro -> lo que la base todavía no tiene
        self._corte: str | None = None                      # corte manual o por uso real: dura hasta `reanudar`
        self._cambiadas: set[tuple[int, str]] = set()       # piezas listas nuevas o con otro uso desde el último guardado
        self._borradas: set[tuple[int, str]] = set()        # piezas listas que salieron desde el último guardado
        self._corte_cambiado = False
        self._cargada = False                               # `cargar` ya pudo leer la base

    # --- el mes, el día y los contadores ---

    def _mes(self) -> str:
        return self._mes_y_dia()[0]

    def _mes_y_dia(self) -> tuple[str, str]:
        """El mes y el día UTC de una sola lectura del reloj: leídos por separado, justo a las 00:00 del 1.º el día
        podría caer en la fila del mes anterior."""
        dia = time.strftime("%Y-%m-%d", time.gmtime(self._reloj()))
        return dia[:7], dia

    def _sumar(self, rubro: str, n: int) -> None:
        """Suma `n` al rubro del mes y, si tiene tope diario, al del día UTC (`dia:AAAA-MM-DD:rubro`, guardado en la fila
        del mes que contiene a ese día, así la tabla del almacén no cambia)."""
        mes, dia = self._mes_y_dia()
        claves = [rubro] + ([f"dia:{dia}:{rubro}"] if rubro in DIARIOS else [])
        for tabla in (self._uso, self._deltas):
            por_rubro = tabla.setdefault(mes, {})
            for clave in claves:
                por_rubro[clave] = por_rubro.get(clave, 0) + n

    def contar_voz(self, rubro: str, n: int) -> None:
        """Las voces compartidas (`voces.py`) gastan de la misma cuota que las piezas: cada link firmado y cada pedido al
        almacenamiento suma `n` al rubro (del mes y, si tiene tope diario, del día)."""
        if rubro not in RUBROS or type(n) is not int or n < 0:
            raise ValueError("rubro o cantidad que no se pueden contar")
        self._sumar(rubro, n)

    def uso_del_mes(self) -> dict[str, int]:
        uso = self._uso.get(self._mes(), {})
        return {**{rubro: uso.get(rubro, 0) for rubro in RUBROS}, "almacenamiento": self._bytes}

    def uso_del_dia(self) -> dict[str, int]:
        mes, dia = self._mes_y_dia()
        uso = self._uso.get(mes, {})
        return {rubro: uso.get(f"dia:{dia}:{rubro}", 0) for rubro in DIARIOS}

    def _limites_mes(self) -> dict[str, int | None]:
        a = self._ajustes
        return {"clase_a": a.piezas_limite_a or None, "clase_b": a.piezas_limite_b or None,
                "salida": a.piezas_limite_salida or None}

    def _limites_dia(self) -> dict[str, int | None]:
        a = self._ajustes
        return {"clase_b": a.piezas_limite_b_dia or None, "clase_c": a.piezas_limite_c_dia or None,
                "salida": a.piezas_limite_salida_dia or None}

    def _excedido(self) -> str | None:
        """El motivo del primer rubro (del mes, o del día UTC) que llegó al `piezas_corte` de su tope; los topes en 0
        (None) no cortan. El corte por el día se levanta solo a las 00:00 UTC."""
        for periodo, uso, limites, hasta in (
                ("mes", self.uso_del_mes(), self._limites_mes(), "se levanta el 1.º del mes que viene (UTC)"),
                ("día", self.uso_del_dia(), self._limites_dia(), "se levanta a las 00:00 UTC")):
            for rubro, limite in limites.items():
                if limite is not None and uso[rubro] >= self._ajustes.piezas_corte * limite:
                    return (f"el uso del {periodo} de {rubro} llegó al {round(self._ajustes.piezas_corte * 100)} % "
                            f"del plan gratuito; {hasta}")
        return None

    def cortado(self) -> bool:
        return self._corte is not None or self._excedido() is not None

    def motivo_del_corte(self) -> str | None:
        return self._corte if self._corte is not None else self._excedido()

    def estado(self) -> dict:
        """Lo que muestra la web: el uso, los topes (None: sin tope) y el motivo del corte, si lo hay."""
        motivo = self.motivo_del_corte()
        return {"usado": self._bytes, "max": self._ajustes.piezas_max_bytes, "mes": self.uso_del_mes(),
                "dia": self.uso_del_dia(), "limites": {"mes": self._limites_mes(), "dia": self._limites_dia()},
                "cortado": motivo, "aviso": motivo is not None}

    def cortar(self, motivo: str) -> None:
        """Deja de firmar hasta `reanudar` (el motivo se ve en la web)."""
        self._corte = motivo
        self._corte_cambiado = True

    def reanudar(self) -> None:
        self._corte = None
        self._corte_cambiado = True

    @property
    def sucio(self) -> bool:
        """Hay algo que la base todavía no tiene."""
        return bool(self._cambiadas or self._borradas or self._corte_cambiado
                    or any(n for por_rubro in self._deltas.values() for n in por_rubro.values()))

    # --- el índice ---

    def usado(self) -> int:
        """Bytes reservados o listos: lo que el índice cree que hay en el almacenamiento."""
        return self._bytes

    def _agregar(self, p: Pieza) -> None:
        self._piezas[(p.cuenta_id, p.id)] = p
        self._bytes += p.tamano
        if p.estado == "lista":
            self._cambiadas.add((p.cuenta_id, p.id))
            self._borradas.discard((p.cuenta_id, p.id))

    def _quitar(self, p: Pieza) -> None:
        clave = (p.cuenta_id, p.id)
        if self._piezas.pop(clave, None) is None:
            return
        self._bytes -= p.tamano
        self._cambiadas.discard(clave)
        if p.estado == "lista":
            self._borradas.add(clave)

    def _vigente(self, p: Pieza | None, ahora: float) -> bool:
        return p is not None and (p.estado == "lista" or (p.reserva_vence or 0) > ahora)

    def consultar(self, cuenta_id: int, ids: list[str]) -> dict[str, str]:
        ahora = self._reloj()
        estados = {}
        for id in ids:
            p = self._piezas.get((cuenta_id, id))
            estados[id] = "falta" if not self._vigente(p, ahora) else p.estado
        return estados

    # --- borrar del almacenamiento sin perder la cuenta de los bytes ---

    async def _borrar(self, p: Pieza, *, reintentar: bool, tamano: int | None = None) -> bool:
        """Saca `p` del índice y borra su objeto. Si el almacenamiento no contesta, la pieza vuelve al índice (con el
        tamaño `tamano`, si se sabe): lista si se la sacó para hacer lugar, o como una reserva que se reintenta a los
        900 s si estaba vencida o mal subida. Así lo que está en el bucket siempre cuenta para el tope."""
        self._quitar(p)
        try:
            await self._s3.borrar(clave_de(p.cuenta_id, p.id))
        except Exception as e:
            _log.warning("no se pudo borrar una pieza del almacenamiento (%s)", type(e).__name__)
            if (p.cuenta_id, p.id) not in self._piezas:
                if reintentar:
                    p = dataclasses.replace(p, estado="reservada", tamano=tamano or p.tamano,
                                            reserva_vence=self._reloj() + RESERVA)
                self._agregar(p)
            return False
        return True

    async def _liberar_vencidas(self) -> None:
        ahora = self._reloj()
        for p in [p for p in self._piezas.values() if p.estado == "reservada" and (p.reserva_vence or 0) <= ahora]:
            await self._borrar(p, reintentar=True)      # puede haber subido sin avisar: se borra antes de soltar el lugar

    async def _hacer_lugar(self, tamano: int) -> bool:
        """Borra lo menos usado hasta que entre `tamano` sin pasar el tope. Nunca toca lo reservado ni lo usado en los
        últimos 10 minutos; si aun así no entra, no borra nada."""
        tope = self._ajustes.piezas_max_bytes
        if tope - self._bytes >= tamano:
            return True
        ahora = self._reloj()
        sacables = sorted((p for p in self._piezas.values() if p.estado == "lista" and p.uso <= ahora - PROTEGIDA),
                          key=lambda p: (p.uso, p.subida, p.cuenta_id, p.id))
        if tope - self._bytes + sum(p.tamano for p in sacables) < tamano:
            return False
        for p in sacables:
            if tope - self._bytes >= tamano:
                break
            if self._piezas.get((p.cuenta_id, p.id)) is not p or p.uso > self._reloj() - PROTEGIDA:
                continue            # mientras se esperaba un borrado, se usó o se fue
            if not await self._borrar(p, reintentar=False):
                return False
        return tope - self._bytes >= tamano

    def _operar(self, cuenta_id: int) -> bool:
        """Anota una operación de la cuenta (reserva firmada o verificación) en su ventana de una hora; False, sin
        anotar, si ya hizo `OPERACIONES_HORA`."""
        ahora = self._reloj()
        ops = self._operaciones.setdefault(cuenta_id, deque())
        while ops and ops[0] <= ahora - HORA:
            ops.popleft()
        if len(ops) >= OPERACIONES_HORA:
            return False
        ops.append(ahora)
        return True

    def _hay_operaciones(self, cuenta_id: int) -> bool:
        ahora = self._reloj()
        ops = self._operaciones.get(cuenta_id)
        while ops and ops[0] <= ahora - HORA:
            ops.popleft()
        return not ops or len(ops) < OPERACIONES_HORA

    # --- lo que pide el sitio ---

    async def reservar(self, cuenta_id: int, id: str, tamano: int) -> dict:
        """La PC dueña quiere subir la pieza `id` de `tamano` bytes. Precondición de quien llama: `id` es del catálogo
        publicado del dueño (acá solo se valida la forma: `ValueError` si el id no es de 32 hex o el tamaño no es un entero
        de 1 a 50 MB)."""
        if type(tamano) is not int or not 0 < tamano <= MAX_BYTES:
            raise ValueError("el tamaño de una pieza tiene que ser un entero de 1 a 50 000 000 bytes")
        clave_de(cuenta_id, id)                         # un id mal formado no firma nada (ValueError)
        async with self._lock:
            if self.cortado():
                return {"estado": "cortado"}
            await self._liberar_vencidas()
            p = self._piezas.get((cuenta_id, id))
            if p is not None and p.estado == "reservada" and p.tamano == tamano and self._operar(cuenta_id):
                # la única que reserva las piezas de una cuenta es su PC, que sube de a una: si vuelve a pedir la que
                # ya tiene reservada es que el PUT anterior falló. Otro link sobre la misma reserva (sin más lugar);
                # si no, la pieza quedaría trabada los 900 s de la reserva y el oyente con la estática
                ahora = self._reloj()
                p.subida, p.reserva_vence, p.verificaciones = ahora, ahora + RESERVA, 0
                url, encabezados = self._s3.url_subida(clave_de(cuenta_id, id), tamano)
                self._sumar("clase_a", 1)
                return {"estado": "subila", "url": url, "encabezados": encabezados}
            if p is not None:                           # lista, o reservada con otro tamaño: no se pide dos veces
                if p.estado == "lista":
                    p.uso = self._reloj()
                    self._cambiadas.add((cuenta_id, id))
                return {"estado": "ya_esta"}
            if sum(1 for q in self._piezas.values() if q.cuenta_id == cuenta_id and q.estado == "reservada") >= MAX_RESERVAS:
                return {"estado": "sin_lugar"}
            if not self._hay_operaciones(cuenta_id):
                return {"estado": "sin_lugar"}              # la cuenta ya gastó su hora de operaciones
            if not await self._hacer_lugar(tamano):
                return {"estado": "sin_lugar"}
            self._operar(cuenta_id)
            ahora = self._reloj()
            self._agregar(Pieza(cuenta_id, id, tamano, "reservada", ahora, ahora, ahora + RESERVA))
            url, encabezados = self._s3.url_subida(clave_de(cuenta_id, id), tamano)
            self._sumar("clase_a", 1)
            return {"estado": "subila", "url": url, "encabezados": encabezados}

    async def subida(self, cuenta_id: int, id: str) -> bool:
        """La PC dice que subió la pieza: se verifica en el almacenamiento (existe y tiene el tamaño reservado). Con
        otro tamaño, se borra y da False."""
        p = self._piezas.get((cuenta_id, id))
        if p is None:
            return False
        if p.estado == "lista":
            return True
        if (p.reserva_vence or 0) <= self._reloj():
            return False                                # vencida: la próxima reserva la borra y suelta su lugar
        if self.cortado():
            return False                                # sin HEAD con el corte puesto: sigue reservada hasta que venza
        if p.verificaciones >= MAX_VERIFICACIONES or not self._operar(cuenta_id):
            return False                                # sin HEAD: una PC no gasta clase B de más
        p.verificaciones += 1
        self._sumar("clase_b", 1)
        try:
            tamano = await self._s3.head(clave_de(cuenta_id, id))
        except Exception as e:
            _log.warning("no se pudo verificar una pieza subida (%s)", type(e).__name__)
            return False                                # sigue reservada hasta que venza
        if self._piezas.get((cuenta_id, id)) is not p or p.estado != "reservada":
            return False                                # mientras tanto venció o se borró la cuenta
        if tamano is None:
            # todavía no llegó nada, pero el link de subida sigue valiendo: la reserva sigue contando hasta que el link
            # venza (después `_liberar_vencidas` la borra del almacenamiento antes de soltar el lugar); si no, con un
            # `pieza_subida` antes de subir se liberaría el lugar y la subida posterior quedaría fuera del índice
            p.reserva_vence = min(p.reserva_vence, p.subida + VIGENCIA_SUBIDA)
            return False
        if tamano != p.tamano:
            async with self._lock:                      # como todo lo que borra: sin que otra reserva use el lugar a mitad
                if self._piezas.get((cuenta_id, id)) is p:
                    await self._borrar(p, reintentar=True, tamano=max(tamano, p.tamano))
            return False
        ahora = self._reloj()
        p.estado, p.reserva_vence, p.subida, p.uso = "lista", None, ahora, ahora
        self._cambiadas.add((cuenta_id, id))
        return True

    def bajada(self, cuenta_oyente: int, cuenta_dueno: int, id: str, arranque: bool = False) -> dict:
        """El link para que `cuenta_oyente` baje una pieza de `cuenta_dueno`. Con `arranque` el oyente la pide para tocarla
        en frío (un GET con `Range` del encabezado y otro del resto, con el mismo link): son dos `GetObject` en vez de uno,
        así que se cuenta una clase B más y un link más de la cuota por hora (que puede pasarse por uno: la cuota se
        revisa antes de firmar, y el pedido siguiente ya la ve llena)."""
        if self.cortado():
            return {"estado": "cortado"}
        p = self._piezas.get((cuenta_dueno, id))
        if p is None or p.estado != "lista":
            return {"estado": "falta"}
        ahora = self._reloj()
        links = self._links.setdefault(cuenta_oyente, deque())
        while links and links[0] <= ahora - HORA:
            links.popleft()
        if len(links) >= self._ajustes.piezas_links_hora:
            return {"estado": "limite"}
        url = self._s3.url_bajada(clave_de(cuenta_dueno, id))
        extra = 1 if arranque else 0
        links.extend([ahora] * (1 + extra))
        p.uso = ahora
        self._cambiadas.add((cuenta_dueno, id))
        self._sumar("clase_b", 1 + extra)
        self._sumar("salida", p.tamano)
        return {"estado": "lista", "url": url, "tamano": p.tamano}

    async def borrar_cuenta(self, cuenta_id: int) -> None:
        """Se borró la cuenta: se van todas sus piezas. Si el almacenamiento no contesta, las que no se pudieron borrar
        siguen contando para el tope como reservas vencidas en 900 s, y ahí se reintenta (la red de seguridad es la regla
        de 7 días del bucket)."""
        self._links.pop(cuenta_id, None)
        self._operaciones.pop(cuenta_id, None)
        async with self._lock:
            for p in [p for p in self._piezas.values() if p.cuenta_id == cuenta_id]:
                await self._borrar(p, reintentar=True)      # la que no se pueda borrar sigue contando y se reintenta

    # --- el almacén (Neon) y el bucket ---

    async def cargar(self, almacen: "Almacen") -> bool:
        """Trae de la base el índice, los contadores del mes y el corte, y dice si pudo. Si la base no contesta no
        lanza: el sitio sigue con el índice vacío y da False, y quien llama NO tiene que reconciliar (con el índice
        vacío se borraría todo lo del bucket) sino reintentar. Se puede volver a llamar después de una falla: lo que
        se hizo mientras tanto (piezas, uso, un corte a mano) se suma a lo de la base, no se pierde."""
        if self._cargada:
            return True
        mes = self._mes()
        try:
            guardadas = await almacen.piezas()
            uso = await almacen.uso(mes)
            corte = await almacen.corte_piezas()
        except Exception as e:
            _log.warning("no se pudo leer el índice de piezas (%s): se sigue con el índice vacío", type(e).__name__)
            return False
        for p in guardadas:
            clave = (p.cuenta_id, p.id)
            if p.estado == "lista" and clave not in self._piezas and clave not in self._borradas:
                self._piezas[clave] = p                     # lo hecho mientras la base no contestaba es más nuevo
                self._bytes += p.tamano
        por_rubro = self._uso.setdefault(mes, {})
        for rubro, valor in uso.items():
            por_rubro[rubro] = por_rubro.get(rubro, 0) + valor      # lo de la base más lo contado desde que arrancó
        if not self._corte_cambiado:
            self._corte = corte
        self._cargada = True
        return True

    async def reconciliar(self) -> None:
        """Deja el índice y el bucket iguales, y manda el bucket: se borra de él lo que no está en el índice como lista
        (huérfanos de una caída antes de guardar, o de una base que no cargó) y se saca del índice lo que ya no está en el
        bucket. Lo reservado no se toca, ni lo que se subió mientras se listaba, ni NUNCA un objeto modificado hace menos
        de `JOVEN` s (lo subido mientras el índice guardado estaba atrasado, las subidas en vuelo y lo de otra instancia
        del sitio). Una falla del almacenamiento lanza. Solo se llama con el índice cargado de la base (`cargar` dio
        True): con el índice vacío por una base caída, esto vaciaría el bucket."""
        async with self._lock:
            inicio = self._reloj()
            objetos = await self._s3.listar("temas/")
            self._sumar("clase_c", max(1, -(-len(objetos) // 1000)))        # una página cada mil objetos (clase C)
            en_bucket: dict[tuple[int, str], int] = {}
            for clave, tamano, modificado in objetos:
                dueno = _de_clave(clave)
                if dueno in self._piezas:
                    en_bucket[dueno] = tamano
                elif modificado > inicio - JOVEN:
                    continue                            # joven: puede ser de una subida que el índice todavía no conoce
                else:
                    try:
                        await self._s3.borrar(clave)
                    except Exception as e:
                        _log.warning("no se pudo borrar un huérfano del almacenamiento (%s)", type(e).__name__)
            for clave, p in list(self._piezas.items()):
                if p.estado != "lista":
                    continue
                if clave not in en_bucket:
                    if p.subida <= inicio:
                        self._quitar(p)                 # se perdió del bucket (la regla de 7 días, o a mano)
                elif en_bucket[clave] != p.tamano:
                    self._bytes += en_bucket[clave] - p.tamano
                    p.tamano = en_bucket[clave]
                    self._cambiadas.add(clave)

    async def guardar(self, almacen: "Almacen") -> None:
        """Manda a la base lo que cambió desde el último guardado, y nada si no cambió nada. Si falla (o si la tarea
        se cancela a la mitad), lo pendiente queda para el próximo."""
        if not self.sucio:
            return
        cambiadas, borradas = set(self._cambiadas), set(self._borradas)
        deltas = {mes: dict(por_rubro) for mes, por_rubro in self._deltas.items()}
        corte, corte_cambiado = self._corte, self._corte_cambiado
        self._cambiadas.clear()
        self._borradas.clear()
        self._corte_cambiado = False
        for por_rubro in self._deltas.values():
            for rubro in por_rubro:
                por_rubro[rubro] = 0
        pendientes = {"piezas": True, "uso": dict(deltas), "corte": corte_cambiado}
        try:
            lista = [dataclasses.replace(self._piezas[k]) for k in sorted(cambiadas)
                     if k in self._piezas and self._piezas[k].estado == "lista"]
            await almacen.guardar_piezas(lista, sorted(borradas))
            pendientes["piezas"] = False
            for mes, por_rubro in deltas.items():
                for rubro, n in por_rubro.items():
                    if n:
                        await almacen.sumar_uso(mes, rubro, n)
                        por_rubro[rubro] = 0
            pendientes["uso"] = {}
            if corte_cambiado:
                await almacen.poner_corte_piezas(corte)
                pendientes["corte"] = False
        except BaseException as e:
            if pendientes["piezas"]:
                self._cambiadas |= {k for k in cambiadas if k in self._piezas}
                self._borradas |= {k for k in borradas if k not in self._piezas}
            for mes, por_rubro in deltas.items():
                for rubro, n in por_rubro.items():
                    if n:
                        actual = self._deltas.setdefault(mes, {})
                        actual[rubro] = actual.get(rubro, 0) + n
            if pendientes["corte"]:
                self._corte_cambiado = True
            if isinstance(e, Exception):
                _log.warning("no se pudo guardar el índice de piezas (%s); se reintenta", type(e).__name__)
                return
            raise

    async def guardar_periodico(self, almacen: "Almacen") -> None:
        """Guarda cada `piezas_guardar_cada` s, para siempre (hasta que se la cancele)."""
        while True:
            await asyncio.sleep(self._ajustes.piezas_guardar_cada)
            await self.guardar(almacen)
