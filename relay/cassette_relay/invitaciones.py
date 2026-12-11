"""Invitaciones: prestar el receptor de una cuenta a alguien sin cuenta, por un link.

El sitio es la autoridad. Una invitación tiene su PC, un nombre, si deja controlar y cuándo vence (a lo sumo a las 48 h;
las viejas sin vencimiento solo se cortan a mano). El secreto del link es al azar (192 bits) y el sitio guarda solo su huella (SHA-256); a diferencia
de los links de entrada no se gasta: vale para varios oyentes hasta que vence o se corta. El invitado entra con una
cookie propia, firmada, que lleva el id de la invitación y se revalida en cada pedido: cortar o vencer la invalida al
instante.

En memoria viven solo las vigentes (con índice por id y por huella, como `Cuentas`); lo que ya no vale se olvida y queda
en el almacén un día más (`cortada` o `vence`). Quien quiera enterarse de que una invitación dejó de valer (para
avisarle a la PC o revocarle el TURN) se anota con `escuchar_cortes`: se la llama una sola vez por invitación, sea por
`cortar` (o `cortar_de_cuenta`, con «Cerrar sesiones»), por vencer (`revisar_vencidas`) o por la baja de su PC o de su
cuenta.
"""
import asyncio
import hmac
import logging
import re
import secrets
import time
from collections.abc import Callable

from aiohttp import web

from .almacen import Almacen, Invitacion, SinCuentaNiPc
from .cuentas import Cuentas, ErrorCuenta, _bytes, _huella
from .emisoras_nuevas import TopePorHora

_log = logging.getLogger("cassette_relay.invitaciones")

DURACIONES: dict[str, int | None] = {"30m": 1800, "3h": 10800, "6h": 21600, "12h": 43200, "48h": 172800}
# sin «sin límite»: las credenciales de TURN de un invitado duran a lo sumo 48 h (turn.TTL_INVITADO). Las filas viejas sin
# `vence` se siguen respetando
MAX_VIGENTES = 10           # invitaciones vigentes por cuenta
CREADAS_POR_HORA = 20       # invitaciones nuevas por hora y por cuenta
MAX_NOMBRE = 40
_MAX_DIGITOS = 12


class Invitaciones:
    def __init__(self, almacen: Almacen, cuentas: Cuentas, reloj: Callable[[], float] = time.time):
        self._almacen = almacen
        self._cuentas = cuentas
        self._reloj = reloj
        self._por_id: dict[int, Invitacion] = {}        # solo las vigentes
        self._por_huella: dict[str, int] = {}
        self._huellas: dict[int, str] = {}
        self._en_camino: dict[int, int] = {}            # cuenta -> invitaciones que se están guardando ahora
        self._creadas = TopePorHora(CREADAS_POR_HORA, reloj)
        self._cortes: list[Callable[[Invitacion], None]] = []
        cuentas.escuchar_bajas(self._baja_de_pcs)       # sin su PC (o su cuenta) una invitación no sirve

    async def cargar(self) -> None:
        """Trae del almacén las invitaciones que siguen vigentes."""
        ahora = self._reloj()
        self._por_id, self._por_huella, self._huellas = {}, {}, {}
        for invitacion, huella in await self._almacen.invitaciones(ahora):
            if invitacion.vigente(ahora):
                self._guardar(invitacion, huella)

    def _guardar(self, invitacion: Invitacion, huella: str) -> None:
        self._por_id[invitacion.id] = invitacion
        self._por_huella[huella] = invitacion.id
        self._huellas[invitacion.id] = huella

    def _soltar(self, invitacion_id: int) -> Invitacion | None:
        invitacion = self._por_id.pop(invitacion_id, None)
        huella = self._huellas.pop(invitacion_id, None)
        if huella is not None:
            self._por_huella.pop(huella, None)
        return invitacion

    def _pc_es_de(self, invitacion: Invitacion) -> bool:
        return any(pc.id == invitacion.pc_id for pc in self._cuentas.pcs_de(invitacion.cuenta_id))

    def _vale(self, invitacion: Invitacion) -> bool:
        return invitacion.vigente(self._reloj()) and self._cuentas.cuenta(invitacion.cuenta_id) is not None

    # --- crear y cortar ---

    async def crear(self, cuenta_id: int, pc_id: int, nombre: str, control: bool, duracion: str
                    ) -> tuple[Invitacion, str]:
        """Crea la invitación y devuelve el secreto del link: es la única vez que existe."""
        nombre = nombre.strip() if isinstance(nombre, str) else ""
        if not 1 <= len(nombre) <= MAX_NOMBRE:
            raise ErrorCuenta(400, f"el nombre tiene que tener entre 1 y {MAX_NOMBRE} caracteres")
        if not isinstance(duracion, str) or duracion not in DURACIONES:
            raise ErrorCuenta(400, "la duración no es válida")
        if not any(pc.id == pc_id for pc in self._cuentas.pcs_de(cuenta_id)):
            raise ErrorCuenta(404, "esa PC no es de la cuenta")
        if len(self.vigentes_de_cuenta(cuenta_id)) + self._en_camino.get(cuenta_id, 0) >= MAX_VIGENTES:
            raise ErrorCuenta(409, f"ya hay {MAX_VIGENTES} invitaciones vigentes: cortá alguna antes de hacer otra")
        if not self._creadas.disponible(cuenta_id):
            raise ErrorCuenta(429, "hiciste demasiadas invitaciones en la última hora, esperá un rato")
        self._creadas.contar(cuenta_id)
        segundos = DURACIONES[duracion]
        secreto = secrets.token_urlsafe(24)
        huella = _huella(secreto)
        creada = self._reloj()
        self._en_camino[cuenta_id] = self._en_camino.get(cuenta_id, 0) + 1     # sin ningún await entre el chequeo y esto
        try:
            invitacion = await self._almacen.guardar_invitacion(
                cuenta_id, pc_id, nombre, bool(control), huella, creada, None if segundos is None else creada + segundos)
        except SinCuentaNiPc:                               # las borraron mientras se guardaba
            raise ErrorCuenta(404, "esa PC ya no es de la cuenta") from None
        finally:
            self._en_camino[cuenta_id] -= 1
        if self._cuentas.cuenta(cuenta_id) is None:         # la borraron mientras se guardaba: el almacén la descartó
            raise ErrorCuenta(401, "la cuenta ya no existe")
        if not self._pc_es_de(invitacion):                  # desasociaron la PC mientras se guardaba
            await asyncio.shield(self._almacen.cortar_invitacion(invitacion.id, self._reloj()))     # por si la fila quedó
            raise ErrorCuenta(404, "esa PC ya no es de la cuenta")
        self._guardar(invitacion, huella)
        return invitacion, secreto

    async def cortar(self, cuenta_id: int, invitacion_id: int) -> bool:
        """Corta la invitación. False si no es de esa cuenta o ya no está vigente."""
        invitacion = self._por_id.get(invitacion_id)
        if invitacion is None or invitacion.cuenta_id != cuenta_id or not self._vale(invitacion):
            return False
        huella = self._huellas[invitacion_id]
        self._soltar(invitacion_id)                 # sin ningún await antes: desde ya no vale, y un segundo corte da False
        try:
            # protegido: si cancelan al que corta, el almacén igual termina de anotar el corte
            await asyncio.shield(self._almacen.cortar_invitacion(invitacion_id, self._reloj()))
        except asyncio.CancelledError:
            self._avisar_corte(invitacion)          # en memoria ya está cortada y la escritura sigue: nadie la revive
            raise
        except Exception:
            if self._pc_es_de(invitacion):          # el almacén sigue teniéndola vigente: la memoria coincide
                self._guardar(invitacion, huella)
            raise
        self._avisar_corte(invitacion)
        return True

    async def cortar_de_cuenta(self, cuenta_id: int) -> int:
        """Corta todas las vigentes de la cuenta («Cerrar sesiones»). Devuelve cuántas cortó."""
        cortadas = 0
        for invitacion in self.vigentes_de_cuenta(cuenta_id):
            cortadas += await self.cortar(cuenta_id, invitacion.id)
        return cortadas

    # --- consultas ---

    def de_secreto(self, secreto: str) -> Invitacion | None:
        """La invitación vigente de un secreto, o None. Con el límite de intentos activo da None aunque sea bueno;
        un secreto que no sirve cuenta como fallo."""
        if self._cuentas.intentos.bloqueado():
            return None
        invitacion = None
        if isinstance(secreto, str) and secreto:
            invitacion = self._por_id.get(self._por_huella.get(_huella(secreto), 0))
        if invitacion is None or not self._vale(invitacion):
            self._cuentas.intentos.fallo()
            return None
        return invitacion

    def vigente(self, invitacion_id: int) -> Invitacion | None:
        invitacion = self._por_id.get(invitacion_id)
        return invitacion if invitacion is not None and self._vale(invitacion) else None

    def restante(self, invitacion: Invitacion) -> float | None:
        """Los segundos que le quedan (nunca negativos), o None si no vence."""
        return None if invitacion.vence is None else max(0.0, invitacion.vence - self._reloj())

    def vigentes_de_cuenta(self, cuenta_id: int) -> list[Invitacion]:
        """Las más nuevas primero."""
        return sorted((i for i in self._por_id.values() if i.cuenta_id == cuenta_id and self._vale(i)),
                      key=lambda i: i.id, reverse=True)

    def vigentes_de_pc(self, pc_id: int) -> list[Invitacion]:
        return sorted((i for i in self._por_id.values() if i.pc_id == pc_id and self._vale(i)), key=lambda i: i.id)

    # --- cookie del invitado ---

    def cookie(self, invitacion: Invitacion) -> str:
        """`<id>.<firma>`: la cookie del invitado (la firma es del sitio, no de la invitación)."""
        return f"{invitacion.id}.{self._cuentas.firma(f'inv.{invitacion.id}')}"

    def de_cookie(self, valor: str | None) -> Invitacion | None:
        """La invitación de una cookie con firma válida, si sigue vigente."""
        if not isinstance(valor, str):
            return None
        partes = valor.split(".")
        if len(partes) != 2:
            return None
        ident, firma = partes
        if not ident.isascii() or not ident.isdigit() or len(ident) > _MAX_DIGITOS or str(int(ident)) != ident:
            return None
        if not hmac.compare_digest(_bytes(firma), self._cuentas.firma(f"inv.{ident}").encode()):
            return None
        return self.vigente(int(ident))

    # --- cortes ---

    def escuchar_cortes(self, funcion: Callable[[Invitacion], None]) -> None:
        """`funcion(invitacion)` se llama una vez por invitación que deja de valer (para avisar a su PC y revocar su TURN)."""
        self._cortes.append(funcion)

    def _avisar_corte(self, invitacion: Invitacion) -> None:
        for funcion in self._cortes:
            try:
                funcion(invitacion)
            except Exception:
                _log.exception("falló un aviso de corte de invitación")

    def revisar_vencidas(self) -> None:
        """Olvida y avisa las que vencieron desde la última vez (el sitio lo llama cada pocos segundos)."""
        ahora = self._reloj()
        for invitacion in [i for i in self._por_id.values() if not i.vigente(ahora)]:
            self._soltar(invitacion.id)
            self._avisar_corte(invitacion)

    def _baja_de_pcs(self, pc_ids: set[int]) -> None:
        """Se desasoció una PC o se borró una cuenta: el almacén ya borró sus invitaciones en cascada."""
        for invitacion in [i for i in self._por_id.values() if i.pc_id in pc_ids]:
            self._soltar(invitacion.id)
            self._avisar_corte(invitacion)


_LINEA_CON_DIRECCION = re.compile(r"(.*?\bIN) (IP4|IP6) \S+")
_LINEA_M = re.compile(r"(m=\S+) \d+(?:/\d+)?( .*)?")
_RTCP_SIN_DIRECCION = re.compile(r"a=rtcp:\d+")


def _sin_direccion(texto: str) -> str | None:
    """Una línea `… IN IP4 <dirección>` (`c=`, `o=`, `a=rtcp:`) con la dirección en cero: es la propia de quien armó el SDP.
    None si la línea debería traer una dirección pero no tiene la forma esperada: no se puede borrar con seguridad."""
    partes = _LINEA_CON_DIRECCION.fullmatch(texto)
    if partes is None:
        return texto if texto.startswith("a=rtcp:") and _RTCP_SIN_DIRECCION.fullmatch(texto) else None
    return f"{partes[1]} {partes[2]} {'0.0.0.0' if partes[2] == 'IP4' else '::'}"


def _candidato_de_relevo(texto: str) -> str | None:
    """El candidato si su tipo declarado (el campo que sigue a `typ`, en su lugar fijo) es `relay`, con su dirección
    relacionada en cero; None si es de otro tipo o está mal formado."""
    campos = texto.split(" ")
    if len(campos) < 8 or campos[6] != "typ" or campos[7] != "relay":
        return None
    for i in range(8, len(campos) - 1, 2):
        if campos[i] == "raddr":
            campos[i + 1] = "0.0.0.0"
        elif campos[i] == "rport":
            campos[i + 1] = "0"
    return " ".join(campos)


def solo_relevo(sdp: str) -> str | None:
    """El SDP solo con candidatos de relevo (`typ relay`): sin los `host` ni `srflx`, que traen la IP de la PC, y sin las
    direcciones propias que quedan en el `c=`, el `o=`, el `a=rtcp:` y el `raddr` de los de relevo, y con el puerto del `m=` en 9
    (aiortc pone ahí el de su primer candidato). Una sola
    `a=end-of-candidates` por sección. None si no queda ningún candidato de relevo (con eso no hay conexión posible) o si una línea con dirección
    no tiene la forma esperada (no se la puede borrar con seguridad).
    Lo demás no cambia. La PC aplica la misma regla a su respuesta (`webrtc_pc.solo_relevo_pc`): son dos capas."""
    salida: list[str] = []
    hay = fin_visto = False
    for linea in sdp.splitlines(keepends=True):
        texto = linea.rstrip("\r\n")
        final = linea[len(texto):]
        if texto.startswith("m="):
            fin_visto = False
            partes = _LINEA_M.fullmatch(texto)
            if partes is None:
                return None
            texto = f"{partes[1]} 9{partes[2] or ''}"     # aiortc pone acá el puerto de su primer candidato (puede ser el de la PC)
        if texto.startswith("a=candidate:"):
            candidato = _candidato_de_relevo(texto)
            if candidato is None:
                continue
            hay = True
            texto = candidato
        elif texto == "a=end-of-candidates":
            if fin_visto:
                continue
            fin_visto = True
        elif texto.startswith(("c=", "o=", "a=rtcp:")):
            texto = _sin_direccion(texto)
            if texto is None:
                return None
        salida.append(texto + final)
    return "".join(salida) if hay else None


INVITACIONES = web.AppKey("invitaciones", Invitaciones)
