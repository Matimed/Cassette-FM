"""Almacén del sitio central: cuentas, PCs, links, invitaciones, cadenas publicadas, tráfico y el índice de piezas.

`Almacen` es la interfaz; `AlmacenMemoria` la cumple con dicts (tests y sitio sin base). La versión con
Postgres (`almacen_pg.py`) pasa los mismos tests de contrato.

Precondiciones de quien llama (la capa de cuentas las garantiza, el almacén no las revisa): la cuenta existe en
`agregar_pc` y `guardar_link`; los nombres de `reemplazar_cadena` no se repiten.
"""
import copy
import dataclasses
import secrets
import time
from dataclasses import dataclass
from typing import Protocol

from .piezas import Pieza


@dataclass(frozen=True)
class Cuenta:
    id: int
    usuario: str
    nombre: str
    sesiones_desde: int        # las sesiones emitidas antes de este instante ya no valen


@dataclass(frozen=True)
class Pc:
    id: int
    cuenta_id: int
    nombre: str
    publica: bool


class SinCuentaNiPc(Exception):
    """Se quiso guardar algo de una cuenta o de una PC que ya no existe (o que no son una de la otra)."""


@dataclass(frozen=True)
class Invitacion:
    id: int
    cuenta_id: int
    pc_id: int
    nombre: str
    control: bool
    creada: float
    vence: float | None        # None: sin límite, solo se corta a mano
    cortada: float | None      # cuándo la cortó su dueño, o None

    def vigente(self, ahora: float) -> bool:
        return self.cortada is None and (self.vence is None or ahora < self.vence)


# las invitaciones que dejaron de valer se siguen listando un día: el tiempo de que el aviso de corte llegue a todos lados
GRACIA_INVITACIONES = 24 * 3600


def tipo_del_catalogo(catalogo: dict) -> str:
    """`"spotify"` o `"mp3"`; un catálogo guardado antes de los tipos es de Spotify."""
    return catalogo.get("tipo", "spotify")


@dataclass(frozen=True)
class EmisoraGuardada:
    cuenta_id: int
    nombre: str
    version: str               # versión de la cadena en la que se guardó
    catalogo: dict
    agenda: dict | None
    agenda_version: str | None
    icono: tuple[str, str, bytes] | None    # (versión, tipo, bytes)


class Almacen(Protocol):
    async def crear_cuenta(self, usuario: str, nombre: str) -> Cuenta | None:
        """None si el usuario ya existe."""

    async def cuentas(self) -> list[Cuenta]: ...

    async def borrar_cuenta(self, cuenta_id: int) -> None:
        """Borra en cascada sus PCs, links, invitaciones, emisoras y la versión de su cadena."""

    async def cerrar_sesiones(self, cuenta_id: int, desde: int) -> None: ...

    async def cerrar_sesion(self, huella: str, vence: float) -> None:
        """Anota la huella del cuerpo de una cookie de sesión como cerrada hasta que `vence`. Repetirla no falla."""

    async def sesiones_cerradas(self, ahora: float) -> dict[str, float]:
        """Huella → vencimiento de las sesiones cerradas que todavía no vencieron; borra las que ya vencieron."""

    async def agregar_pc(self, cuenta_id: int, nombre: str, huella: str, publica: bool) -> Pc:
        """La cuenta tiene que existir (precondición de quien llama)."""

    async def pcs(self) -> list[tuple[Pc, str]]:
        """Cada PC con su huella."""

    async def borrar_pc(self, pc_id: int) -> None:
        """Borra en cascada sus invitaciones."""

    async def poner_publica(self, pc_id: int, publica: bool) -> None:
        """Si la PC no existe, no hace nada."""

    async def guardar_link(self, huella: str, tipo: str, cuenta_id: int, vence: float) -> None:
        """La cuenta tiene que existir (precondición de quien llama)."""

    async def usar_link(self, huella: str, tipo: str, ahora: float) -> int | None:
        """Devuelve la cuenta del link y lo gasta; vencido, de otro tipo o inexistente da None."""

    async def guardar_invitacion(self, cuenta_id: int, pc_id: int, nombre: str, control: bool, huella: str,
                                 creada: float, vence: float | None) -> Invitacion:
        """Si la cuenta no existe, o la PC no existe o no es de esa cuenta (porque las borraron mientras tanto), no guarda
        nada y lanza `SinCuentaNiPc`."""

    async def invitaciones(self, ahora: float | None = None) -> list[tuple[Invitacion, str]]:
        """Cada invitación con su huella, por id. Incluye las cortadas o vencidas hace menos de 24 h (respecto de
        `ahora`, por defecto el reloj del sistema): nada más viejo."""

    async def cortar_invitacion(self, invitacion_id: int, cuando: float) -> None:
        """Si ya estaba cortada, o no existe, no cambia nada."""

    async def reemplazar_cadena(self, cuenta_id: int, version: str, emisoras: list[dict]) -> None:
        """Cada emisora es `{"nombre", "catalogo"}`. Borra las que ya no están y conserva la agenda
        y el icono de las que siguen (la agenda solo si la emisora no cambió de tipo, spotify o mp3). Los nombres no pueden repetirse (precondición de quien llama)."""

    async def guardar_agenda(self, cuenta_id: int, nombre: str, agenda: dict, version: str) -> None:
        """Si la emisora no está en la cadena de la cuenta, no hace nada."""

    async def guardar_icono(self, cuenta_id: int, nombre: str, version: str, tipo: str, datos: bytes) -> None:
        """Si la emisora no está en la cadena de la cuenta, no hace nada."""

    async def emisoras(self) -> list[EmisoraGuardada]:
        """Catálogo y agenda son copias: modificarlos no cambia lo guardado."""

    async def version_cadena(self, cuenta_id: int) -> str | None: ...

    async def llave_sesiones(self) -> bytes:
        """32 bytes al azar, creados la primera vez y siempre los mismos después."""

    async def sumar_trafico(self, mes: str, bytes_: int) -> int:
        """Suma al mes y devuelve el total del mes."""

    async def trafico(self, mes: str) -> int: ...

    async def guardar_piezas(self, piezas: list[Pieza], borradas: list[tuple[int, str]]) -> None:
        """Guarda (o pisa) esas piezas listas y borra las `borradas` (cuenta_id, id); una que no existe no hace nada.
        Las reservas no se guardan."""

    async def piezas(self) -> list[Pieza]:
        """Todas las piezas guardadas, por cuenta e id."""

    async def sumar_uso(self, mes: str, rubro: str, n: int) -> None:
        """Suma `n` al contador `rubro` (`clase_a`, `clase_b`, `salida`) del mes."""

    async def uso(self, mes: str) -> dict[str, int]:
        """Los contadores del mes (los rubros que nunca se sumaron no están)."""

    async def corte_piezas(self) -> str | None:
        """El motivo del corte de las piezas, o None si no hay."""

    async def poner_corte_piezas(self, motivo: str | None) -> None:
        """Guarda el motivo del corte; None lo levanta."""

    async def cerrar(self) -> None: ...


class AlmacenMemoria:
    """Todo en dicts, con ids crecientes. Corre en un solo loop, así que no usa locks.

    Guarda y devuelve copias de catálogo y agenda, como Postgres, para que nadie pueda tocar lo guardado
    por la espalda.
    """

    def __init__(self) -> None:
        self._cuentas: dict[int, Cuenta] = {}
        self._pcs: dict[int, tuple[Pc, str]] = {}
        self._links: dict[tuple[str, str], tuple[int, float]] = {}      # (huella, tipo) -> (cuenta, vence)
        self._sesiones_cerradas: dict[str, float] = {}                  # huella del cuerpo de la cookie -> vence
        self._invitaciones: dict[int, tuple[Invitacion, str]] = {}      # id -> (invitación, huella)
        self._cadenas: dict[int, str] = {}                              # cuenta -> versión de la cadena
        self._emisoras: dict[int, dict[str, EmisoraGuardada]] = {}      # cuenta -> nombre -> emisora
        self._llave: bytes | None = None
        self._trafico: dict[str, int] = {}
        self._piezas: dict[tuple[int, str], Pieza] = {}
        self._uso: dict[str, dict[str, int]] = {}
        self._corte_piezas: str | None = None
        self._ultimo_id = 0

    def _nuevo_id(self) -> int:
        self._ultimo_id += 1
        return self._ultimo_id

    async def crear_cuenta(self, usuario: str, nombre: str) -> Cuenta | None:
        if any(c.usuario == usuario for c in self._cuentas.values()):
            return None
        cuenta = Cuenta(self._nuevo_id(), usuario, nombre, 0)
        self._cuentas[cuenta.id] = cuenta
        return cuenta

    async def cuentas(self) -> list[Cuenta]:
        return list(self._cuentas.values())

    async def borrar_cuenta(self, cuenta_id: int) -> None:
        self._cuentas.pop(cuenta_id, None)
        self._pcs = {i: par for i, par in self._pcs.items() if par[0].cuenta_id != cuenta_id}
        self._links = {k: v for k, v in self._links.items() if v[0] != cuenta_id}
        self._invitaciones = {i: par for i, par in self._invitaciones.items() if par[0].cuenta_id != cuenta_id}
        self._cadenas.pop(cuenta_id, None)
        self._emisoras.pop(cuenta_id, None)
        self._piezas = {k: p for k, p in self._piezas.items() if k[0] != cuenta_id}

    async def cerrar_sesiones(self, cuenta_id: int, desde: int) -> None:
        if cuenta_id in self._cuentas:
            self._cuentas[cuenta_id] = dataclasses.replace(self._cuentas[cuenta_id], sesiones_desde=desde)

    async def cerrar_sesion(self, huella: str, vence: float) -> None:
        self._sesiones_cerradas[huella] = vence

    async def sesiones_cerradas(self, ahora: float) -> dict[str, float]:
        self._sesiones_cerradas = {h: v for h, v in self._sesiones_cerradas.items() if v > ahora}
        return dict(self._sesiones_cerradas)

    async def agregar_pc(self, cuenta_id: int, nombre: str, huella: str, publica: bool) -> Pc:
        if cuenta_id not in self._cuentas:
            raise KeyError(cuenta_id)
        pc = Pc(self._nuevo_id(), cuenta_id, nombre, publica)
        self._pcs[pc.id] = (pc, huella)
        return pc

    async def pcs(self) -> list[tuple[Pc, str]]:
        return list(self._pcs.values())

    async def borrar_pc(self, pc_id: int) -> None:
        self._pcs.pop(pc_id, None)
        self._invitaciones = {i: par for i, par in self._invitaciones.items() if par[0].pc_id != pc_id}

    async def poner_publica(self, pc_id: int, publica: bool) -> None:
        if pc_id in self._pcs:
            pc, huella = self._pcs[pc_id]
            self._pcs[pc_id] = (dataclasses.replace(pc, publica=publica), huella)

    async def guardar_link(self, huella: str, tipo: str, cuenta_id: int, vence: float) -> None:
        self._links[(huella, tipo)] = (cuenta_id, vence)

    async def usar_link(self, huella: str, tipo: str, ahora: float) -> int | None:
        link = self._links.pop((huella, tipo), None)
        if link is None:
            return None
        cuenta_id, vence = link
        return cuenta_id if ahora < vence else None

    async def guardar_invitacion(self, cuenta_id: int, pc_id: int, nombre: str, control: bool, huella: str,
                                 creada: float, vence: float | None) -> Invitacion:
        pc = self._pcs.get(pc_id)
        if cuenta_id not in self._cuentas or pc is None or pc[0].cuenta_id != cuenta_id:
            raise SinCuentaNiPc()
        invitacion = Invitacion(self._nuevo_id(), cuenta_id, pc_id, nombre, control, creada, vence, None)
        self._invitaciones[invitacion.id] = (invitacion, huella)
        return invitacion

    async def invitaciones(self, ahora: float | None = None) -> list[tuple[Invitacion, str]]:
        desde = (time.time() if ahora is None else ahora) - GRACIA_INVITACIONES
        return [(i, h) for i, h in sorted(self._invitaciones.values(), key=lambda par: par[0].id)
                if min((t for t in (i.cortada, i.vence) if t is not None), default=desde) >= desde]

    async def cortar_invitacion(self, invitacion_id: int, cuando: float) -> None:
        par = self._invitaciones.get(invitacion_id)
        if par is not None and par[0].cortada is None:
            self._invitaciones[invitacion_id] = (dataclasses.replace(par[0], cortada=cuando), par[1])

    async def reemplazar_cadena(self, cuenta_id: int, version: str, emisoras: list[dict]) -> None:
        previas = self._emisoras.get(cuenta_id, {})
        nuevas = {}
        for e in emisoras:
            nombre = e["nombre"]
            vieja = previas.get(nombre)
            if vieja is not None and tipo_del_catalogo(vieja.catalogo) != tipo_del_catalogo(e["catalogo"]):
                vieja = dataclasses.replace(vieja, agenda=None, agenda_version=None)   # otro tipo: otra agenda
            nuevas[nombre] = EmisoraGuardada(
                cuenta_id, nombre, version, copy.deepcopy(e["catalogo"]),
                vieja.agenda if vieja else None,
                vieja.agenda_version if vieja else None,
                vieja.icono if vieja else None)
        self._emisoras[cuenta_id] = nuevas
        self._cadenas[cuenta_id] = version

    async def guardar_agenda(self, cuenta_id: int, nombre: str, agenda: dict, version: str) -> None:
        # una agenda de una emisora que no está en la cadena se ignora
        emisora = self._emisoras.get(cuenta_id, {}).get(nombre)
        if emisora is not None:
            self._emisoras[cuenta_id][nombre] = dataclasses.replace(
                emisora, agenda=copy.deepcopy(agenda), agenda_version=version)

    async def guardar_icono(self, cuenta_id: int, nombre: str, version: str, tipo: str, datos: bytes) -> None:
        emisora = self._emisoras.get(cuenta_id, {}).get(nombre)
        if emisora is not None:
            self._emisoras[cuenta_id][nombre] = dataclasses.replace(emisora, icono=(version, tipo, datos))

    async def emisoras(self) -> list[EmisoraGuardada]:
        return [dataclasses.replace(e, catalogo=copy.deepcopy(e.catalogo), agenda=copy.deepcopy(e.agenda))
                for por_nombre in self._emisoras.values() for e in por_nombre.values()]

    async def version_cadena(self, cuenta_id: int) -> str | None:
        return self._cadenas.get(cuenta_id)

    async def llave_sesiones(self) -> bytes:
        if self._llave is None:
            self._llave = secrets.token_bytes(32)
        return self._llave

    async def sumar_trafico(self, mes: str, bytes_: int) -> int:
        total = self._trafico.get(mes, 0) + bytes_
        self._trafico[mes] = total
        return total

    async def trafico(self, mes: str) -> int:
        return self._trafico.get(mes, 0)

    async def guardar_piezas(self, piezas: list[Pieza], borradas: list[tuple[int, str]]) -> None:
        for p in piezas:
            self._piezas[(p.cuenta_id, p.id)] = dataclasses.replace(p)
        for clave in borradas:
            self._piezas.pop(clave, None)

    async def piezas(self) -> list[Pieza]:
        return [dataclasses.replace(self._piezas[k]) for k in sorted(self._piezas)]

    async def sumar_uso(self, mes: str, rubro: str, n: int) -> None:
        por_rubro = self._uso.setdefault(mes, {})
        por_rubro[rubro] = por_rubro.get(rubro, 0) + n

    async def uso(self, mes: str) -> dict[str, int]:
        return dict(self._uso.get(mes, {}))

    async def corte_piezas(self) -> str | None:
        return self._corte_piezas

    async def poner_corte_piezas(self, motivo: str | None) -> None:
        self._corte_piezas = motivo

    async def cerrar(self) -> None:
        pass
