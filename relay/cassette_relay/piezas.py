"""Las piezas: el índice, en memoria, de lo que el sitio guarda en el almacenamiento S3 (un tema recodificado por
pieza), y el tope duro que lo mantiene dentro del plan gratuito del proveedor.

El audio nunca pasa por acá: el sitio solo firma links (la PC sube y el oyente baja directo del almacenamiento) y
lleva las cuentas. El tope se garantiza así:

- **Almacenamiento:** solo se sube lo que el sitio reservó, con el tamaño firmado, y antes de reservar se borra lo menos
  usado; el índice cuenta lo reservado y lo listo, y nunca pasa `piezas_max_bytes`. Una pieza que no se pudo borrar
  sigue contando (como una reserva que se reintenta), y una reserva vencida se borra del almacenamiento antes de soltar
  su lugar.
- **Operaciones y salida:** cada link firmado y cada pedido al almacenamiento se cuenta; al llegar a `piezas_corte`
  del plan gratuito de cualquier rubro, el sitio deja de firmar (`cortado`) hasta el mes siguiente. Un corte manual
  (`cortar`) dura hasta `reanudar`.
- **Links:** vencen a los 300 s (subida) y 120 s (bajada); cada cuenta tiene un tope de links de bajada por hora.

La lógica corre toda en el loop del sitio: los métodos síncronos no esperan nada, los `async` hablan con el
almacenamiento (reservar, subida, borrar_cuenta) y las reservas van de a una (un lock)."""
import asyncio
import dataclasses
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from .config import Ajustes

_log = logging.getLogger("cassette_relay.piezas")

MAX_BYTES = 50_000_000      # tope por pieza
RESERVA = 900.0             # s que vale una reserva si la PC no avisa `pieza_subida`
PROTEGIDA = 600.0           # s que una pieza no se borra después de usarse (subida o link de bajada)
HORA = 3600.0
RUBROS = ("clase_a", "clase_b", "salida")


def clave_de(cuenta_id: int, id: str) -> str:
    return f"temas/{cuenta_id}/{id}.opus"


@dataclass
class Pieza:
    cuenta_id: int
    id: str
    tamano: int
    estado: str                 # "reservada" | "lista"
    subida: float               # cuándo se reservó o subió
    uso: float                  # último uso: la subida o el último link de bajada firmado
    reserva_vence: float | None = None


class Piezas:
    def __init__(self, s3, ajustes: Ajustes, reloj: Callable[[], float] = time.time):
        self._s3 = s3
        self._ajustes = ajustes
        self._reloj = reloj
        self._piezas: dict[tuple[int, str], Pieza] = {}
        self._bytes = 0                                     # lo reservado y lo listo
        self._lock = asyncio.Lock()                         # las reservas van de a una
        self._links: dict[int, deque[float]] = {}           # cuenta -> instantes de sus links de bajada de la última hora
        self._uso: dict[str, dict[str, int]] = {}           # mes -> rubro -> valor
        self._deltas: dict[str, dict[str, int]] = {}        # mes -> rubro -> lo que la base todavía no tiene
        self._corte: str | None = None                      # corte manual o por uso real: dura hasta `reanudar`
        self._cambiadas: set[tuple[int, str]] = set()       # piezas listas nuevas o con otro uso desde el último guardado
        self._borradas: set[tuple[int, str]] = set()        # piezas listas que salieron desde el último guardado
        self._corte_cambiado = False

    # --- el mes y los contadores ---

    def _mes(self) -> str:
        return time.strftime("%Y-%m", time.gmtime(self._reloj()))

    def _sumar(self, rubro: str, n: int) -> None:
        mes = self._mes()
        for tabla in (self._uso, self._deltas):
            por_rubro = tabla.setdefault(mes, {})
            por_rubro[rubro] = por_rubro.get(rubro, 0) + n

    def uso_del_mes(self) -> dict[str, int]:
        uso = self._uso.get(self._mes(), {})
        return {"clase_a": uso.get("clase_a", 0), "clase_b": uso.get("clase_b", 0), "salida": uso.get("salida", 0),
                "almacenamiento": self._bytes}

    def _limites(self) -> dict[str, int | None]:
        a = self._ajustes
        return {"clase_a": a.piezas_limite_a, "clase_b": a.piezas_limite_b, "salida": a.piezas_limite_salida}

    def _excedido(self) -> str | None:
        """El primer rubro que llegó al `piezas_corte` de su plan gratuito (la salida solo si hay límite)."""
        uso = self.uso_del_mes()
        for rubro, limite in self._limites().items():
            if limite is not None and uso[rubro] >= self._ajustes.piezas_corte * limite:
                return rubro
        return None

    def cortado(self) -> bool:
        return self._corte is not None or self._excedido() is not None

    def motivo_del_corte(self) -> str | None:
        if self._corte is not None:
            return self._corte
        rubro = self._excedido()
        if rubro is None:
            return None
        return f"el uso del mes de {rubro} llegó al {round(self._ajustes.piezas_corte * 100)} % del plan gratuito"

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

    # --- lo que pide el sitio ---

    async def reservar(self, cuenta_id: int, id: str, tamano: int) -> dict:
        """La PC dueña quiere subir la pieza `id` de `tamano` bytes. Precondición de quien llama: `id` es del catálogo
        publicado del dueño (acá solo se valida el tamaño: `ValueError` si no es un entero de 1 a 50 MB)."""
        if type(tamano) is not int or not 0 < tamano <= MAX_BYTES:
            raise ValueError("el tamaño de una pieza tiene que ser un entero de 1 a 50 000 000 bytes")
        async with self._lock:
            if self.cortado():
                return {"estado": "cortado"}
            await self._liberar_vencidas()
            p = self._piezas.get((cuenta_id, id))
            if p is not None:                           # lista, o con una reserva vigente: no se pide dos veces
                if p.estado == "lista":
                    p.uso = self._reloj()
                    self._cambiadas.add((cuenta_id, id))
                return {"estado": "ya_esta"}
            if not await self._hacer_lugar(tamano):
                return {"estado": "sin_lugar"}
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
        self._sumar("clase_b", 1)
        try:
            tamano = await self._s3.head(clave_de(cuenta_id, id))
        except Exception as e:
            _log.warning("no se pudo verificar una pieza subida (%s)", type(e).__name__)
            return False                                # sigue reservada hasta que venza
        if self._piezas.get((cuenta_id, id)) is not p or p.estado != "reservada":
            return False                                # mientras tanto venció o se borró la cuenta
        if tamano is None:
            self._quitar(p)                             # nunca llegó nada
            return False
        if tamano != p.tamano:
            await self._borrar(p, reintentar=True, tamano=max(tamano, p.tamano))
            return False
        ahora = self._reloj()
        p.estado, p.reserva_vence, p.subida, p.uso = "lista", None, ahora, ahora
        self._cambiadas.add((cuenta_id, id))
        return True

    def bajada(self, cuenta_oyente: int, cuenta_dueno: int, id: str) -> dict:
        """El link para que `cuenta_oyente` baje una pieza de `cuenta_dueno`."""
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
        links.append(ahora)
        p.uso = ahora
        self._cambiadas.add((cuenta_dueno, id))
        self._sumar("clase_b", 1)
        self._sumar("salida", p.tamano)
        return {"estado": "lista", "url": url, "tamano": p.tamano}

    async def borrar_cuenta(self, cuenta_id: int) -> None:
        """Se borró la cuenta: se van todas sus piezas. Si el almacenamiento no contesta, las que queden las barre la
        regla de 7 días del bucket."""
        propias = [p for p in self._piezas.values() if p.cuenta_id == cuenta_id]
        for p in propias:
            self._quitar(p)
        self._links.pop(cuenta_id, None)
        for p in propias:
            try:
                await self._s3.borrar(clave_de(p.cuenta_id, p.id))
            except Exception as e:
                _log.warning("no se pudo borrar una pieza de una cuenta borrada (%s)", type(e).__name__)
