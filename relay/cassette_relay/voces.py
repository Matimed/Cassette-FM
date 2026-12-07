"""Las voces compartidas: cada corte de una emisora tiene una sola voz del DJ, que fabrica un oyente (el primero que la
reserva) y que oyen todos. El audio nunca pasa por el sitio: la PC que la fabricó sube el clip (Ogg Opus) a
`voces/<cuenta_del_dueño>/<h>/<corte>-<nonce>.opus` (`h` = los primeros 16 hex del sha256 del nombre de la emisora; `nonce`,
8 hex nuevos en cada reserva: el PUT tardío de una reserva vencida no pisa el clip de la que la reemplazó) con un link
firmado y los demás lo bajan con otro. Todo se indexa por `(cuenta del dueño, emisora, corte)`: el mismo id de corte en
dos emisoras del mismo dueño son dos cosas distintas.

- **Reserva:** un corte se reserva para quien lo pide primero (`reservar`) hasta `RESERVA` s o hasta `ANTES` s antes del
  corte, lo que llegue primero; mientras tanto, a los demás les contesta `ocupado`. Si la misma PC lo vuelve a pedir con
  la reserva viva, se le contesta lo mismo (el mismo `vence`, sin extenderla): una PC no la mantiene más allá del primer
  `vence`. Si vence sin entrega, la toma otro. Una reserva a la vez por receptor y emisora, y `RESERVAS_HORA` por cuenta y
  hora (sin importar la emisora; una renovación no cuenta). `soltar` y `soltar_de` la devuelven antes de que venza.
- **Subida:** la reserva no firma nada: antes de subir, la PC dice cuánto pesa el clip (`subir`) y recibe un link de
  `VIGENCIA_SUBIDA` s con `Content-Length` y `Content-Type` firmados (cada link cuenta una clase A; como mucho
  `MAX_SUBIDAS` por reserva). El tamaño no puede pasar de `MAX_BYTES`, y como lo firma el link, el almacenamiento lo exige.
- **Entrega:** la PC avisa (`lista`) y el sitio verifica con `HEAD`, a lo sumo `MAX_VERIFICACIONES` veces por reserva
  (un `HEAD` que falla por el almacenamiento no gasta una); si el clip no pesa lo que dice la reserva permite, se
  borra. La PC tiene que entregar antes de `vence` **y** antes de `inicio_voz` (cuando empieza a sonar la voz, los demás ya
  tienen que haberla bajado): pasado `vence` el sitio ya no la acepta, aunque falte para la voz. `lista` repetida de una voz ya registrada contesta `ok`.
- **Memoria:** las voces, las reservas y lo dicho hace poco (`recientes`) viven solo acá, en memoria. Si el sitio se
  reinicia se pierden, y al arrancar se borra todo `voces/` del almacenamiento (`borrar_todo`).
- **Cuotas:** son las de las piezas. Cada link firmado y cada pedido al almacenamiento suma a los contadores de `Piezas`
  (`contar_voz`), y con `piezas.cortado()` no se firma ni se verifica nada. Cada pedido al almacenamiento lleva su
  timeout (`timeout`): uno colgado no traba la limpieza.
- **Limpieza:** `limpiar` borra cada minuto las voces de hace más de `VIDA` s del corte y lo que dejó una reserva
  vencida, y cada `HUERFANOS` s lista `voces/` y borra lo que no es de ninguna reserva vigente ni voz registrada y tiene
  más de `JOVEN` s (lo que sube una PC después de que se le venció la reserva).

La clave de un objeto nunca se arma con texto de la PC sin validar: el id del corte es de 16 hex en minúscula, el nonce lo
genera el sitio y el nombre de la emisora solo entra como hash. Cada reserva guarda su clave y la voz registrada la hereda:
la bajada, el borrado y el barrido de huérfanos usan esa clave guardada."""
import asyncio
import hashlib
import logging
import math
import re
import secrets
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from .piezas import HORA, Piezas

_log = logging.getLogger("cassette_relay.voces")

MAX_BYTES = 512 * 1024      # lo más que pesa un clip de voz
RESERVA = 180.0             # s que vale una reserva si no hay entrega
ANTES = 20.0                # s antes del corte en que vence la reserva (la voz tiene que estar lista antes)
VIDA = 600.0                # s después del corte en que se borra la voz
RESERVAS_HORA = 60          # reservas por cuenta y por hora
MAX_VERIFICACIONES = 3      # `HEAD` que admite cada reserva
MAX_SUBIDAS = 3             # links de subida que firma cada reserva
VIGENCIA_SUBIDA = 60        # s que vale un link de subida
ANTES_VOZ = 120.0           # s: lo más antes del corte que puede empezar una voz (las que cierran el tema anterior)
DESPUES_VOZ = 30.0          # s: lo más después del corte
LINK_MINIMO = 60            # s: lo menos que vale un link de bajada (la voz ya empezó)
LINK_MAXIMO = 600           # s: lo más (la PC baja la voz en cuanto le llega el empuje)
CADA = 60.0                 # s entre dos limpiezas
HUERFANOS = 300.0           # s entre dos barridos de lo que no es de nadie
JOVEN = 60.0                # s: el barrido de huérfanos no toca lo modificado hace menos que esto (puede estar subiéndose)
TIMEOUT = 30.0              # s que se espera cada pedido al almacenamiento

_CORTE = re.compile(r"[0-9a-f]{16}")
_NONCE = re.compile(r"[0-9a-f]{8}")
_CLAVE = re.compile(r"voces/[0-9]+/[0-9a-f]{16}/[0-9a-f]{16}-[0-9a-f]{8}\.opus")


def _validar(cuenta_id: int, emisora: str, corte_id: str) -> None:
    if (type(cuenta_id) is not int or type(emisora) is not str or type(corte_id) is not str
            or not _CORTE.fullmatch(corte_id)):
        raise ValueError("el id de un corte tiene que ser de 16 hex en minúscula")


def nonce_nuevo() -> str:
    """8 hex al azar: uno por reserva."""
    return secrets.token_hex(4)


def clave_de(cuenta_id: int, emisora: str, corte_id: str, nonce: str) -> str:
    """La clave del objeto de la voz de un corte de la emisora, para la reserva con ese `nonce`. `ValueError` si el id no es
    de 16 hex en minúscula o el nonce no es de 8."""
    _validar(cuenta_id, emisora, corte_id)
    if type(nonce) is not str or not _NONCE.fullmatch(nonce):
        raise ValueError("el nonce de una reserva tiene que ser de 8 hex en minúscula")
    h = hashlib.sha256(emisora.encode("utf-8", "surrogatepass")).hexdigest()[:16]
    return f"voces/{cuenta_id}/{h}/{corte_id}-{nonce}.opus"


@dataclass
class _Reserva:
    cuenta: int
    emisora: str
    quien: object                   # la cuenta que reservó
    receptor: object                # la PC que reservó
    inicio_tema: float
    vence: float
    destino: str | None
    clave: str
    verificaciones: int = 0
    subidas: int = 0                # links de subida que se firmaron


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
    quien: object = None            # la cuenta y la PC que la entregaron (para contestar `ok` a una `lista` repetida)
    receptor: object = None
    clave: str = field(default="")

    def publica(self) -> dict:
        return {"corte": self.corte, "inicio_tema": self.inicio_tema, "inicio_voz": self.inicio_voz,
                "duracion": self.duracion, "destino": self.destino, "clave": self.clave}


class Voces:
    def __init__(self, s3, piezas: Piezas, reloj: Callable[[], float] = time.time, timeout: float = TIMEOUT,
                 nonce: Callable[[], str] = nonce_nuevo):
        self._s3 = s3
        self._nonce = nonce
        self._piezas = piezas
        self._reloj = reloj
        self._timeout = timeout
        # (cuenta del dueño, emisora, corte) -> la reserva / la voz lista
        self._reservas: dict[tuple[int, str, str], _Reserva] = {}
        self._voces: dict[tuple[int, str, str], _Voz] = {}
        self._recientes: dict[tuple[int, str], list[str]] = {}      # (cuenta del dueño, emisora) -> lo dicho hace poco
        self._horas: dict[object, deque[float]] = {}                # cuenta -> instantes de sus reservas de la última hora
        self._desde = reloj()                                       # cuándo arrancó (para `borrar_todo`)

    def ahora(self) -> float:
        return self._reloj()

    def _ocupado(self, hasta: float) -> dict:
        return {"ok": False, "estado": "ocupado", "hasta": hasta}

    @staticmethod
    def _es_de(reserva_o_voz, quien, receptor) -> bool:
        return (reserva_o_voz.quien, reserva_o_voz.receptor) == (quien, receptor)

    def _vigente(self, llave: tuple[int, str, str], quien, receptor, ahora: float) -> _Reserva | None:
        """La reserva de esa PC para ese corte, si la tiene y todavía no venció."""
        reserva = self._reservas.get(llave)
        if reserva is None or not self._es_de(reserva, quien, receptor) or reserva.vence <= ahora:
            return None
        return reserva

    def reservar(self, cuenta_dueno: int, emisora: str, corte_id: str, inicio_tema: float, quien,
                 *, receptor=None, destino: str | None = None) -> dict:
        """`quien` pide el corte `corte_id` de la emisora, cuya voz empieza a cortarse en `inicio_tema` (hora del sitio).
        `receptor` es la PC (para una sola reserva a la vez por emisora) y `destino` el tema que sigue (solo informativo).
        Contesta `{"ok": True, "recientes", "vence"}` al primero (no firma nada: el link de subida se pide con `subir`)
        y, si no, `{"ok": False, "estado"}` con `ocupado` (más `hasta`), `lista`, `cortado`, `tarde` o `limite`. Si la
        misma PC vuelve a pedir el mismo corte con su reserva viva, se le contesta lo mismo (mismo `vence`, mismo
        `inicio_tema` y mismo `destino` que al principio): la reserva no se extiende ni cuenta otra vez para el tope por
        hora. Precondiciones de quien llama: `quien` está sintonizado o es el dueño, `inicio_tema` es un número finito;
        `ValueError` si el id del corte no es de 16 hex."""
        _validar(cuenta_dueno, emisora, corte_id)
        llave = (cuenta_dueno, emisora, corte_id)
        ahora = self._reloj()
        if llave in self._voces:
            return {"ok": False, "estado": "lista"}
        previa = self._reservas.get(llave)
        if previa is not None and previa.vence > ahora:
            if not self._es_de(previa, quien, receptor):
                return self._ocupado(previa.vence)
            return {"ok": True, "recientes": self.recientes(cuenta_dueno, emisora), "vence": previa.vence}
        if self._piezas.cortado():
            return {"ok": False, "estado": "cortado"}
        vence = min(ahora + RESERVA, inicio_tema - ANTES)
        if vence <= ahora:
            return {"ok": False, "estado": "tarde"}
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
        clave = clave_de(cuenta_dueno, emisora, corte_id, self._nonce())     # una clave nueva por reserva
        self._reservas[llave] = _Reserva(cuenta_dueno, emisora, quien, receptor, inicio_tema, vence, destino, clave)
        return {"ok": True, "recientes": self.recientes(cuenta_dueno, emisora), "vence": vence}

    def subir(self, cuenta_dueno: int, emisora: str, corte_id: str, quien, tamano: int, *, receptor=None) -> dict:
        """`quien` va a subir el clip del corte, que pesa `tamano` bytes. Contesta `{"ok": True, "subida": {"url",
        "encabezados"}}` (un PUT con esos encabezados, `Content-Length` y `Content-Type` firmados, que vale
        `VIGENCIA_SUBIDA` s y cuenta una clase A) o `{"ok": False, "estado"}` con `vencida` (no tiene una reserva viva de
        ese corte), `invalida` (el tamaño no está entre 1 y `MAX_BYTES`), `cortado` o `muchas` (ya firmó `MAX_SUBIDAS`
        links de esa reserva). `ValueError` si el id del corte no es de 16 hex."""
        _validar(cuenta_dueno, emisora, corte_id)
        reserva = self._vigente((cuenta_dueno, emisora, corte_id), quien, receptor, self._reloj())
        if reserva is None:
            return {"ok": False, "estado": "vencida"}
        if type(tamano) is not int or not 0 < tamano <= MAX_BYTES:
            return {"ok": False, "estado": "invalida"}
        if self._piezas.cortado():
            return {"ok": False, "estado": "cortado"}
        if reserva.subidas >= MAX_SUBIDAS:
            return {"ok": False, "estado": "muchas"}
        reserva.subidas += 1
        url, encabezados = self._s3.url_subida(reserva.clave, tamano, VIGENCIA_SUBIDA)
        self._piezas.contar_voz("clase_a", 1)
        return {"ok": True, "subida": {"url": url, "encabezados": encabezados}}

    async def lista(self, cuenta_dueno: int, emisora: str, corte_id: str, quien, inicio_voz: float, duracion: float,
                    usados: list[str], *, receptor=None, recientes_cantidad: int = 6) -> tuple[str, dict | None]:
        """`quien` dice que subió la voz del corte. Verifica en el almacenamiento que existe y pesa hasta `MAX_BYTES`
        (si pesa más, la borra y suelta la reserva), la guarda, suma `usados` a los `recientes` de la emisora
        (`recientes_cantidad` como máximo) y devuelve `(estado, voz)`: `("ok", voz)` con la voz para repartir
        (`{"corte", "inicio_tema", "inicio_voz", "duracion", "destino", "clave"}`) la primera vez, y `("ok", None)` si
        ya estaba registrada por esa misma PC (no se suma nada). El resto, `(estado, None)`: `no_llego` (el clip
        todavía no está, o no se pudo preguntar: se puede reintentar; también con las cuotas cortadas), `vencida` (no hay
        una reserva viva de esa PC para ese corte), `invalida` (`inicio_voz` cae a más de `ANTES_VOZ` antes o `DESPUES_VOZ`
        después del corte, o el clip no vale) y `tope` (se agotaron las `MAX_VERIFICACIONES`; el `HEAD` que falla por el
        almacenamiento no gasta una)."""
        _validar(cuenta_dueno, emisora, corte_id)
        llave = (cuenta_dueno, emisora, corte_id)
        voz = self._voces.get(llave)
        if voz is not None:
            return ("ok", None) if self._es_de(voz, quien, receptor) else ("vencida", None)
        reserva = self._vigente(llave, quien, receptor, self._reloj())
        if reserva is None:
            return "vencida", None
        clave = reserva.clave                           # la de esta reserva: no la de otra del mismo corte
        if not reserva.inicio_tema - ANTES_VOZ <= inicio_voz <= reserva.inicio_tema + DESPUES_VOZ:
            return "invalida", None                     # una voz que no cae junto a su corte no vale
        if reserva.verificaciones >= MAX_VERIFICACIONES:
            return "tope", None
        if self._piezas.cortado():
            return "no_llego", None
        reserva.verificaciones += 1
        self._piezas.contar_voz("clase_b", 1)
        try:
            tamano = await self._con_timeout(self._s3.head(clave))
        except Exception as e:
            reserva.verificaciones -= 1                  # el almacenamiento falló: no es culpa de la PC
            _log.warning("no se pudo verificar una voz subida (%s)", type(e).__name__)
            return "no_llego", None
        if self._reservas.get(llave) is not reserva:     # se soltó, la barrieron o se la tomó otro mientras tanto
            voz = self._voces.get(llave)
            return ("ok", None) if voz is not None and self._es_de(voz, quien, receptor) else ("vencida", None)
        if reserva.vence <= self._reloj():               # venció durante el HEAD: `barrer` ya puede estar borrándola
            return "vencida", None
        if tamano is None:
            return "no_llego", None
        if not 0 < tamano <= MAX_BYTES:
            del self._reservas[llave]
            await self._borrar(clave)
            return "invalida", None
        voz = _Voz(cuenta_dueno, emisora, corte_id, reserva.inicio_tema, float(inicio_voz), float(duracion), tamano,
                   reserva.destino, quien, receptor, clave)
        del self._reservas[llave]
        self._voces[llave] = voz
        if recientes_cantidad > 0:
            recientes = self._recientes.get((cuenta_dueno, emisora), []) + list(usados)
            self._recientes[(cuenta_dueno, emisora)] = recientes[-recientes_cantidad:]
        else:
            self._recientes.pop((cuenta_dueno, emisora), None)
        return "ok", voz.publica()

    def recientes(self, cuenta_dueno: int, emisora: str) -> list[str]:
        return list(self._recientes.get((cuenta_dueno, emisora), ()))

    def vigentes(self, cuenta_dueno: int, emisora: str) -> list[dict]:
        """Las voces de la emisora que todavía no terminaron de sonar, por `inicio_voz`."""
        ahora = self._reloj()
        voces = [v for v in self._voces.values()
                 if v.cuenta == cuenta_dueno and v.emisora == emisora and v.inicio_voz + v.duracion > ahora]
        return [v.publica() for v in sorted(voces, key=lambda v: (v.inicio_voz, v.corte))]

    def bajada(self, clave: str) -> str | None:
        """El link para bajar la voz de `clave`, vigente hasta `inicio_voz - ahora + 120` s (entre `LINK_MINIMO` y
        `LINK_MAXIMO`: la PC la baja en cuanto le llega el empuje, no hace falta más). None si no hay tal voz o las
        cuotas están cortadas (no se firma nada). `ValueError` si la clave no es de una voz."""
        if not _CLAVE.fullmatch(clave):
            raise ValueError("la clave no es la de una voz")
        voz = next((v for v in self._voces.values() if v.clave == clave), None)
        if voz is None or self._piezas.cortado():
            return None
        vence = min(LINK_MAXIMO, max(LINK_MINIMO, math.ceil(voz.inicio_voz - self._reloj() + 120)))
        url = self._s3.url_bajada(clave, vence)
        self._piezas.contar_voz("clase_b", 1)
        self._piezas.contar_voz("salida", voz.tamano)
        return url

    # --- soltar ---

    async def soltar(self, cuenta_dueno: int, emisora: str, corte_id: str, quien, *, receptor=None) -> None:
        """La PC ya no va a fabricar ese corte: se suelta su reserva y se borra lo que haya subido (si firmó algún link).
        No hace nada si la reserva no es suya o ya hay una voz registrada."""
        _validar(cuenta_dueno, emisora, corte_id)
        llave = (cuenta_dueno, emisora, corte_id)
        reserva = self._reservas.get(llave)
        if reserva is None or not self._es_de(reserva, quien, receptor):
            return
        del self._reservas[llave]
        if reserva.subidas:
            await self._borrar(reserva.clave)

    async def soltar_de(self, receptor, cuenta_dueno: int | None = None, emisora: str | None = None) -> None:
        """Suelta todas las reservas de la PC `receptor` (las de esa emisora, si se da `cuenta_dueno` y `emisora`): la PC
        se desconectó o dejó de oír esa emisora."""
        soltadas = [(llave, r) for llave, r in self._reservas.items()
                    if r.receptor == receptor and (emisora is None or (r.cuenta, r.emisora) == (cuenta_dueno, emisora))]
        for llave, _ in soltadas:
            del self._reservas[llave]
        for _, reserva in soltadas:
            if reserva.subidas:
                await self._borrar(reserva.clave)

    # --- la limpieza ---

    async def _con_timeout(self, corrutina: Awaitable):
        return await asyncio.wait_for(corrutina, self._timeout)

    async def _borrar(self, clave: str) -> bool:
        try:
            await self._con_timeout(self._s3.borrar(clave))
        except Exception as e:
            _log.warning("no se pudo borrar una voz del almacenamiento (%s)", type(e).__name__)
            return False
        return True

    async def barrer(self) -> None:
        """Borra las voces de hace más de `VIDA` s de su corte y lo que dejó una reserva vencida. Lo que no se pudo
        borrar queda para la próxima."""
        ahora = self._reloj()
        for llave, voz in list(self._voces.items()):
            if voz.inicio_tema + VIDA < ahora and self._voces.get(llave) is voz and await self._borrar(voz.clave):
                if self._voces.get(llave) is voz:
                    del self._voces[llave]
        for llave, reserva in list(self._reservas.items()):
            if reserva.vence <= ahora and self._reservas.get(llave) is reserva and await self._borrar(reserva.clave):
                if self._reservas.get(llave) is reserva:
                    del self._reservas[llave]

    def _en_uso(self, clave: str, ahora: float | None = None) -> bool:
        """Si el objeto es de una voz registrada o de una reserva vigente (con `ahora=None`, de cualquiera)."""
        return (any(v.clave == clave for v in self._voces.values())
                or any(r.clave == clave and (ahora is None or r.vence > ahora) for r in self._reservas.values()))

    async def borrar_todo(self) -> None:
        """Borra todo `voces/` del almacenamiento (lo que quedó de antes de arrancar, ya que lo guardado en memoria se
        perdió), salvo lo reservado ahora y lo modificado desde que arrancó este sitio. Lanza si el almacenamiento no
        contesta."""
        objetos = await self._con_timeout(self._s3.listar("voces/"))
        self._piezas.contar_voz("clase_c", max(1, -(-len(objetos) // 1000)))
        for clave, _, modificado in objetos:
            if self._en_uso(clave) or modificado > self._desde:
                continue                                # se mira después de cada espera: pudo reservarse mientras tanto
            await self._borrar(clave)

    async def barrer_huerfanos(self) -> None:
        """Lista `voces/` y borra lo que no es de ninguna reserva vigente ni de una voz registrada y se modificó hace
        más de `JOVEN` s: lo que subió una PC después de que se le venció la reserva (o que nunca avisó). Lanza si el
        almacenamiento no contesta al listado."""
        objetos = await self._con_timeout(self._s3.listar("voces/"))
        self._piezas.contar_voz("clase_c", max(1, -(-len(objetos) // 1000)))
        for clave, _, modificado in objetos:
            ahora = self._reloj()                       # y la pertenencia se mira después de cada espera
            if modificado >= ahora - JOVEN or self._en_uso(clave, ahora):
                continue
            await self._borrar(clave)

    async def limpiar(self, cada: float = CADA, huerfanos: float = HUERFANOS) -> None:
        """Para siempre (hasta que se la cancele): al empezar, `borrar_todo` (si falla, se reintenta en el ciclo
        siguiente) y después `barrer` cada `cada` s y `barrer_huerfanos` cada `huerfanos` s."""
        pendiente = True
        proximo = None                                  # cuándo toca el barrido de huérfanos
        while True:
            try:
                if pendiente:
                    await self.borrar_todo()
                    pendiente = False
                    proximo = self._reloj() + huerfanos
                await self.barrer()
                ahora = self._reloj()
                if proximo is not None and ahora >= proximo:
                    proximo = ahora + huerfanos
                    await self.barrer_huerfanos()
            except Exception as e:
                _log.warning("falló la limpieza de las voces (%s); se reintenta", type(e).__name__)
            await asyncio.sleep(cada)
