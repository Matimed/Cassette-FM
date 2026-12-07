"""Las voces compartidas: cada corte de una emisora tiene una sola voz del DJ, que fabrica un oyente (el primero que la
reserva) y que oyen todos. El audio nunca pasa por el sitio: la PC que la fabricó sube el clip (Ogg Opus) a
`voces/<cuenta_del_dueño>/<corte>.opus` con un link firmado y los demás lo bajan con otro.

- **Reserva:** un corte se reserva para quien lo pide primero (`reservar`) hasta `RESERVA` s o hasta `ANTES` s antes del
  corte, lo que llegue primero; mientras tanto, a los demás les contesta `ocupado`. Si la reserva vence sin entrega, la
  toma otro. Una reserva a la vez por receptor y emisora, y `RESERVAS_HORA` por cuenta y hora.
- **Clip:** el link de subida no firma el tamaño (se reserva antes de fabricar), así que el sitio lo verifica después
  (`lista`): con `HEAD`, a lo sumo `MAX_VERIFICACIONES` veces por reserva, y un clip de más de `MAX_BYTES` se borra. El
  link vence junto con la reserva, así lo subido siempre llega antes de que la reserva se suelte.
- **Memoria:** las voces, las reservas y lo dicho hace poco (`recientes`) viven solo acá, en memoria. Si el sitio se
  reinicia se pierden, y al arrancar se borra todo `voces/` del almacenamiento (`borrar_todo`).
- **Cuotas:** son las de las piezas. Cada link firmado y cada pedido al almacenamiento suma a los contadores de `Piezas`
  (`contar_voz`), y con `piezas.cortado()` no se firma ni se verifica nada.
- **Limpieza:** `limpiar` borra cada minuto las voces de hace más de `VIDA` s del corte y lo que dejó una reserva vencida.

La clave de un objeto nunca se arma con texto de la PC sin validar: el id del corte es de 16 hex en minúscula."""
import asyncio
import logging
import math
import re
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from .piezas import HORA, Piezas

_log = logging.getLogger("cassette_relay.voces")

MAX_BYTES = 512 * 1024      # lo más que pesa un clip de voz
RESERVA = 180.0             # s que vale una reserva si no hay entrega
ANTES = 20.0                # s antes del corte en que vence la reserva (la voz tiene que estar lista antes)
VIDA = 600.0                # s después del corte en que se borra la voz
RESERVAS_HORA = 60          # reservas por cuenta y por hora
MAX_VERIFICACIONES = 3      # `HEAD` que admite cada reserva
ANTES_VOZ = 120.0           # s: lo más antes del corte que puede empezar una voz (las que cierran el tema anterior)
DESPUES_VOZ = 30.0          # s: lo más después del corte
LINK_MINIMO = 60            # s: lo menos que vale un link de bajada (la voz ya empezó)
CADA = 60.0                 # s entre dos limpiezas

_CORTE = re.compile(r"[0-9a-f]{16}")
_CLAVE = re.compile(r"voces/[0-9]+/[0-9a-f]{16}\.opus")


def clave_de(cuenta_id: int, corte_id: str) -> str:
    """La clave del objeto de la voz de un corte. `ValueError` si el id no es de 16 hex en minúscula."""
    if type(cuenta_id) is not int or type(corte_id) is not str or not _CORTE.fullmatch(corte_id):
        raise ValueError("el id de un corte tiene que ser de 16 hex en minúscula")
    return f"voces/{cuenta_id}/{corte_id}.opus"


@dataclass
class _Reserva:
    cuenta: int
    emisora: str
    quien: object                   # la cuenta que reservó
    receptor: object                # la PC que reservó
    inicio_tema: float
    vence: float
    destino: str | None
    verificaciones: int = 0


@dataclass
class _Voz:
    cuenta: int
    emisora: str
    corte: str
    inicio_tema: float
    inicio_voz: float
    duracion: float
    tamano: int
    destino: str | None
    clave: str = field(default="")

    def publica(self) -> dict:
        return {"corte": self.corte, "inicio_tema": self.inicio_tema, "inicio_voz": self.inicio_voz,
                "duracion": self.duracion, "destino": self.destino, "clave": self.clave}


class Voces:
    def __init__(self, s3, piezas: Piezas, reloj: Callable[[], float] = time.time):
        self._s3 = s3
        self._piezas = piezas
        self._reloj = reloj
        self._reservas: dict[str, _Reserva] = {}                    # clave del objeto -> la reserva
        self._voces: dict[str, _Voz] = {}                           # clave del objeto -> la voz lista
        self._recientes: dict[tuple[int, str], list[str]] = {}      # (cuenta del dueño, emisora) -> lo dicho hace poco
        self._horas: dict[object, deque[float]] = {}                # cuenta -> instantes de sus reservas de la última hora
        self._desde = reloj()                                       # cuándo arrancó (para `borrar_todo`)

    def ahora(self) -> float:
        return self._reloj()

    def _ocupado(self, hasta: float) -> dict:
        return {"ok": False, "estado": "ocupado", "hasta": hasta}

    def reservar(self, cuenta_dueno: int, emisora: str, corte_id: str, inicio_tema: float, quien,
                 *, receptor=None, destino: str | None = None) -> dict:
        """`quien` pide el corte `corte_id` de la emisora, cuya voz empieza a cortarse en `inicio_tema` (hora del sitio).
        `receptor` es la PC (para una sola reserva a la vez por emisora) y `destino` el tema que sigue (solo informativo).
        Contesta `{"ok": True, "recientes", "vence", "subida": {"url", "encabezados"}}` al primero y, si no,
        `{"ok": False, "estado"}` con `ocupado` (más `hasta`), `lista`, `cortado`, `tarde` o `limite`. Precondiciones de
        quien llama: `quien` está sintonizado o es el dueño, `inicio_tema` es un número finito; `ValueError` si el id
        del corte no es de 16 hex."""
        clave = clave_de(cuenta_dueno, corte_id)
        ahora = self._reloj()
        voz = self._voces.get(clave)
        if voz is not None:
            if voz.emisora != emisora:                  # la clave no lleva la emisora: dos del mismo dueño no la comparten
                return self._ocupado(voz.inicio_tema + VIDA)
            return {"ok": False, "estado": "lista"}
        previa = self._reservas.get(clave)
        reintento = False
        if previa is not None and previa.vence > ahora:
            if (previa.emisora, previa.quien, previa.receptor) != (emisora, quien, receptor):
                return self._ocupado(previa.vence)
            reintento = True                            # la misma PC vuelve a pedir lo que ya tiene (se le perdió la respuesta)
        if self._piezas.cortado():
            return {"ok": False, "estado": "cortado"}
        vence = min(ahora + RESERVA, inicio_tema - ANTES)
        if vence <= ahora:
            return {"ok": False, "estado": "tarde"}
        if not reintento:
            if receptor is not None:
                for otra in self._reservas.values():
                    if (otra.cuenta, otra.emisora, otra.receptor) == (cuenta_dueno, emisora, receptor) and otra.vence > ahora:
                        return self._ocupado(otra.vence)
            horas = self._horas.setdefault(quien, deque())
            while horas and horas[0] <= ahora - HORA:
                horas.popleft()
            if len(horas) >= RESERVAS_HORA:
                return {"ok": False, "estado": "limite"}
            horas.append(ahora)
        self._reservas[clave] = _Reserva(cuenta_dueno, emisora, quien, receptor, inicio_tema, vence, destino,
                                         previa.verificaciones if reintento else 0)
        url, encabezados = self._s3.url_subida(clave, None, max(1, int(vence - ahora)))     # vence con la reserva
        self._piezas.contar_voz("clase_a", 1)
        return {"ok": True, "recientes": list(self._recientes.get((cuenta_dueno, emisora), ())), "vence": vence,
                "subida": {"url": url, "encabezados": encabezados}}

    async def lista(self, cuenta_dueno: int, emisora: str, corte_id: str, quien, inicio_voz: float, duracion: float,
                    usados: list[str], *, receptor=None, recientes_cantidad: int = 6) -> dict | None:
        """`quien` dice que subió la voz del corte. Verifica en el almacenamiento que existe y pesa hasta `MAX_BYTES`
        (si pesa más, la borra y suelta la reserva), la guarda, suma `usados` a los `recientes` de la emisora
        (`recientes_cantidad` como máximo) y devuelve la voz para repartir (`{"corte", "inicio_tema", "inicio_voz",
        "duracion", "destino", "clave"}`). None si no hay una reserva de ese `quien` y `receptor` para ese corte, si
        `inicio_voz` cae a más de `ANTES_VOZ` antes o `DESPUES_VOZ` después del corte, si el clip todavía no está, no vale, se agotaron las verificaciones o las cuotas están cortadas."""
        clave = clave_de(cuenta_dueno, corte_id)
        reserva = self._reservas.get(clave)
        if (reserva is None or (reserva.emisora, reserva.quien, reserva.receptor) != (emisora, quien, receptor)
                or reserva.verificaciones >= MAX_VERIFICACIONES or self._piezas.cortado()):
            return None
        if not reserva.inicio_tema - ANTES_VOZ <= inicio_voz <= reserva.inicio_tema + DESPUES_VOZ:
            return None                                 # una voz que no cae junto a su corte no vale
        reserva.verificaciones += 1
        self._piezas.contar_voz("clase_b", 1)
        try:
            tamano = await self._s3.head(clave)
        except Exception as e:
            _log.warning("no se pudo verificar una voz subida (%s)", type(e).__name__)
            return None
        if self._reservas.get(clave) is not reserva or tamano is None:
            return None                                 # se la tomó otro mientras tanto, o todavía no llegó
        if not 0 < tamano <= MAX_BYTES:
            del self._reservas[clave]
            await self._borrar(clave)
            return None
        voz = _Voz(cuenta_dueno, emisora, corte_id, reserva.inicio_tema, float(inicio_voz), float(duracion), tamano,
                   reserva.destino, clave)
        del self._reservas[clave]
        self._voces[clave] = voz
        if recientes_cantidad > 0:
            recientes = self._recientes.get((cuenta_dueno, emisora), []) + list(usados)
            self._recientes[(cuenta_dueno, emisora)] = recientes[-recientes_cantidad:]
        else:
            self._recientes.pop((cuenta_dueno, emisora), None)
        return voz.publica()

    def recientes(self, cuenta_dueno: int, emisora: str) -> list[str]:
        return list(self._recientes.get((cuenta_dueno, emisora), ()))

    def vigentes(self, cuenta_dueno: int, emisora: str) -> list[dict]:
        """Las voces de la emisora que todavía no terminaron de sonar, por `inicio_voz`."""
        ahora = self._reloj()
        voces = [v for v in self._voces.values()
                 if v.cuenta == cuenta_dueno and v.emisora == emisora and v.inicio_voz + v.duracion > ahora]
        return [v.publica() for v in sorted(voces, key=lambda v: (v.inicio_voz, v.corte))]

    def bajada(self, clave: str) -> str | None:
        """El link para bajar la voz de `clave`, vigente hasta `inicio_voz - ahora + 120` s (`LINK_MINIMO` como poco).
        None si no hay tal voz o las cuotas están cortadas (no se firma nada). `ValueError` si la clave no es de una voz."""
        if not _CLAVE.fullmatch(clave):
            raise ValueError("la clave no es la de una voz")
        voz = self._voces.get(clave)
        if voz is None or self._piezas.cortado():
            return None
        vence = max(LINK_MINIMO, math.ceil(voz.inicio_voz - self._reloj() + 120))
        url = self._s3.url_bajada(clave, vence)
        self._piezas.contar_voz("clase_b", 1)
        self._piezas.contar_voz("salida", voz.tamano)
        return url

    # --- la limpieza ---

    async def _borrar(self, clave: str) -> bool:
        try:
            await self._s3.borrar(clave)
        except Exception as e:
            _log.warning("no se pudo borrar una voz del almacenamiento (%s)", type(e).__name__)
            return False
        return True

    async def barrer(self) -> None:
        """Borra las voces de hace más de `VIDA` s de su corte y lo que dejó una reserva vencida. Lo que no se pudo
        borrar queda para la próxima."""
        ahora = self._reloj()
        for clave, voz in list(self._voces.items()):
            if voz.inicio_tema + VIDA < ahora and await self._borrar(clave):
                self._voces.pop(clave, None)
        for clave, reserva in list(self._reservas.items()):
            if reserva.vence <= ahora and await self._borrar(clave) and self._reservas.get(clave) is reserva:
                del self._reservas[clave]

    async def borrar_todo(self) -> None:
        """Borra todo `voces/` del almacenamiento (lo que quedó de antes de arrancar, ya que lo guardado en memoria se
        perdió), salvo lo reservado ahora y lo modificado desde que arrancó este sitio. Lanza si el almacenamiento no
        contesta."""
        objetos = await self._s3.listar("voces/")
        self._piezas.contar_voz("clase_c", max(1, -(-len(objetos) // 1000)))
        for clave, _, modificado in objetos:
            if clave in self._reservas or clave in self._voces or modificado > self._desde:
                continue
            await self._borrar(clave)

    async def limpiar(self, cada: float = CADA) -> None:
        """Para siempre (hasta que se la cancele): al empezar, `borrar_todo` (si falla, se reintenta en el ciclo
        siguiente) y después `barrer` cada `cada` s."""
        pendiente = True
        while True:
            try:
                if pendiente:
                    await self.borrar_todo()
                    pendiente = False
                await self.barrer()
            except Exception as e:
                _log.warning("falló la limpieza de las voces (%s); se reintenta", type(e).__name__)
            await asyncio.sleep(cada)
