"""Almacén del sitio central: cuentas, PCs, links, cadenas publicadas y tráfico.

`Almacen` es la interfaz; `AlmacenMemoria` la cumple con dicts (tests y sitio sin base). La versión con
Postgres vive aparte y pasa los mismos tests de contrato.
"""
import dataclasses
import secrets
from dataclasses import dataclass
from typing import Protocol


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
        """Borra en cascada sus PCs, links, emisoras y la versión de su cadena."""

    async def cerrar_sesiones(self, cuenta_id: int, desde: int) -> None: ...

    async def agregar_pc(self, cuenta_id: int, nombre: str, huella: str, publica: bool) -> Pc: ...

    async def pcs(self) -> list[tuple[Pc, str]]:
        """Cada PC con su huella."""

    async def borrar_pc(self, pc_id: int) -> None: ...

    async def guardar_link(self, huella: str, tipo: str, cuenta_id: int, vence: float) -> None: ...

    async def usar_link(self, huella: str, tipo: str, ahora: float) -> int | None:
        """Devuelve la cuenta del link y lo gasta; vencido, de otro tipo o inexistente da None."""

    async def reemplazar_cadena(self, cuenta_id: int, version: str, emisoras: list[dict]) -> None:
        """Cada emisora es `{"nombre", "catalogo"}`. Borra las que ya no están y conserva la agenda
        y el icono de las que siguen."""

    async def guardar_agenda(self, cuenta_id: int, nombre: str, agenda: dict, version: str) -> None: ...

    async def guardar_icono(self, cuenta_id: int, nombre: str, version: str, tipo: str, datos: bytes) -> None: ...

    async def emisoras(self) -> list[EmisoraGuardada]: ...

    async def version_cadena(self, cuenta_id: int) -> str | None: ...

    async def llave_sesiones(self) -> bytes:
        """32 bytes al azar, creados la primera vez y siempre los mismos después."""

    async def sumar_trafico(self, mes: str, bytes_: int) -> int:
        """Suma al mes y devuelve el total del mes."""

    async def trafico(self, mes: str) -> int: ...

    async def cerrar(self) -> None: ...


class AlmacenMemoria:
    """Todo en dicts, con ids crecientes. Corre en un solo loop, así que no usa locks."""

    def __init__(self) -> None:
        self._cuentas: dict[int, Cuenta] = {}
        self._pcs: dict[int, tuple[Pc, str]] = {}
        self._links: dict[tuple[str, str], tuple[int, float]] = {}      # (huella, tipo) -> (cuenta, vence)
        self._cadenas: dict[int, str] = {}                              # cuenta -> versión de la cadena
        self._emisoras: dict[int, dict[str, EmisoraGuardada]] = {}      # cuenta -> nombre -> emisora
        self._llave: bytes | None = None
        self._trafico: dict[str, int] = {}
        self._ultimo_id = 0

    def _nuevo_id(self) -> int:
        self._ultimo_id += 1
        return self._ultimo_id

    async def crear_cuenta(self, usuario, nombre):
        if any(c.usuario == usuario for c in self._cuentas.values()):
            return None
        cuenta = Cuenta(self._nuevo_id(), usuario, nombre, 0)
        self._cuentas[cuenta.id] = cuenta
        return cuenta

    async def cuentas(self):
        return list(self._cuentas.values())

    async def borrar_cuenta(self, cuenta_id):
        self._cuentas.pop(cuenta_id, None)
        self._pcs = {i: par for i, par in self._pcs.items() if par[0].cuenta_id != cuenta_id}
        self._links = {k: v for k, v in self._links.items() if v[0] != cuenta_id}
        self._cadenas.pop(cuenta_id, None)
        self._emisoras.pop(cuenta_id, None)

    async def cerrar_sesiones(self, cuenta_id, desde):
        if cuenta_id in self._cuentas:
            self._cuentas[cuenta_id] = dataclasses.replace(self._cuentas[cuenta_id], sesiones_desde=desde)

    async def agregar_pc(self, cuenta_id, nombre, huella, publica):
        if cuenta_id not in self._cuentas:
            raise KeyError(cuenta_id)
        pc = Pc(self._nuevo_id(), cuenta_id, nombre, publica)
        self._pcs[pc.id] = (pc, huella)
        return pc

    async def pcs(self):
        return list(self._pcs.values())

    async def borrar_pc(self, pc_id):
        self._pcs.pop(pc_id, None)

    async def guardar_link(self, huella, tipo, cuenta_id, vence):
        self._links[(huella, tipo)] = (cuenta_id, vence)

    async def usar_link(self, huella, tipo, ahora):
        link = self._links.pop((huella, tipo), None)
        if link is None:
            return None
        cuenta_id, vence = link
        return cuenta_id if ahora < vence else None

    async def reemplazar_cadena(self, cuenta_id, version, emisoras):
        previas = self._emisoras.get(cuenta_id, {})
        nuevas = {}
        for e in emisoras:
            nombre = e["nombre"]
            vieja = previas.get(nombre)
            nuevas[nombre] = EmisoraGuardada(
                cuenta_id, nombre, version, e["catalogo"],
                vieja.agenda if vieja else None,
                vieja.agenda_version if vieja else None,
                vieja.icono if vieja else None)
        self._emisoras[cuenta_id] = nuevas
        self._cadenas[cuenta_id] = version

    async def guardar_agenda(self, cuenta_id, nombre, agenda, version):
        # una agenda de una emisora que no está en la cadena se ignora
        emisora = self._emisoras.get(cuenta_id, {}).get(nombre)
        if emisora is not None:
            self._emisoras[cuenta_id][nombre] = dataclasses.replace(
                emisora, agenda=agenda, agenda_version=version)

    async def guardar_icono(self, cuenta_id, nombre, version, tipo, datos):
        emisora = self._emisoras.get(cuenta_id, {}).get(nombre)
        if emisora is not None:
            self._emisoras[cuenta_id][nombre] = dataclasses.replace(emisora, icono=(version, tipo, datos))

    async def emisoras(self):
        return [e for por_nombre in self._emisoras.values() for e in por_nombre.values()]

    async def version_cadena(self, cuenta_id):
        return self._cadenas.get(cuenta_id)

    async def llave_sesiones(self):
        if self._llave is None:
            self._llave = secrets.token_bytes(32)
        return self._llave

    async def sumar_trafico(self, mes, bytes_):
        total = self._trafico.get(mes, 0) + bytes_
        self._trafico[mes] = total
        return total

    async def trafico(self, mes):
        return self._trafico.get(mes, 0)

    async def cerrar(self):
        pass
