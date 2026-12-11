"""Almacén del sitio central sobre Postgres (asyncpg). Cumple la interfaz `Almacen` de `almacen.py`."""
import json
import secrets
import time

import asyncpg

from cassette_relay.almacen import GRACIA_INVITACIONES, Cuenta, EmisoraGuardada, Invitacion, Pc, SinCuentaNiPc
from cassette_relay.piezas import Pieza

# se crean con IF NOT EXISTS: conectar a una base que ya tiene datos no los toca
_ESQUEMA = """
CREATE TABLE IF NOT EXISTS cuentas (
    id bigserial PRIMARY KEY,
    usuario text NOT NULL UNIQUE,
    nombre text NOT NULL,
    sesiones_desde bigint NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS pcs (
    id bigserial PRIMARY KEY,
    cuenta_id bigint NOT NULL REFERENCES cuentas ON DELETE CASCADE,
    nombre text NOT NULL,
    huella text NOT NULL UNIQUE,
    publica boolean NOT NULL
);
CREATE TABLE IF NOT EXISTS links (
    huella text PRIMARY KEY,
    tipo text NOT NULL,
    cuenta_id bigint NOT NULL REFERENCES cuentas ON DELETE CASCADE,
    vence double precision NOT NULL
);
CREATE TABLE IF NOT EXISTS sesiones_cerradas (
    huella text PRIMARY KEY,
    vence double precision NOT NULL
);
CREATE TABLE IF NOT EXISTS invitaciones (
    id bigserial PRIMARY KEY,
    cuenta_id bigint NOT NULL REFERENCES cuentas ON DELETE CASCADE,
    pc_id bigint NOT NULL REFERENCES pcs ON DELETE CASCADE,
    nombre text NOT NULL,
    control boolean NOT NULL,
    huella text NOT NULL UNIQUE,
    creada double precision NOT NULL,
    vence double precision,
    cortada double precision
);
CREATE TABLE IF NOT EXISTS emisoras (
    cuenta_id bigint NOT NULL REFERENCES cuentas ON DELETE CASCADE,
    nombre text NOT NULL,
    posicion integer NOT NULL,
    version text NOT NULL,
    catalogo jsonb NOT NULL,
    agenda jsonb,
    agenda_version text,
    icono_version text,
    icono_tipo text,
    icono bytea,
    PRIMARY KEY (cuenta_id, nombre)
);
CREATE TABLE IF NOT EXISTS versiones_cadena (
    cuenta_id bigint PRIMARY KEY REFERENCES cuentas ON DELETE CASCADE,
    version text NOT NULL
);
CREATE TABLE IF NOT EXISTS ajustes (
    clave text PRIMARY KEY,
    valor bytea NOT NULL
);
CREATE TABLE IF NOT EXISTS trafico (
    mes text PRIMARY KEY,
    bytes bigint NOT NULL
);
CREATE TABLE IF NOT EXISTS piezas (
    cuenta_id bigint NOT NULL REFERENCES cuentas ON DELETE CASCADE,
    id text NOT NULL,
    tamano bigint NOT NULL,
    estado text NOT NULL,
    subida double precision NOT NULL,
    uso double precision NOT NULL,
    PRIMARY KEY (cuenta_id, id)
);
CREATE TABLE IF NOT EXISTS uso_piezas (
    mes text NOT NULL,
    rubro text NOT NULL,
    valor bigint NOT NULL,
    PRIMARY KEY (mes, rubro)
);
"""

_CLAVE_LLAVE = "llave_sesiones"
_CLAVE_CORTE_PIEZAS = "corte_piezas"
_BLOQUEO_ESQUEMA = 7_300_001     # número arbitrario: serializa la creación de tablas entre procesos


async def _preparar_conexion(conexion: asyncpg.Connection) -> None:
    # jsonb entra y sale como objetos de Python
    await conexion.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


def _invitacion(fila) -> Invitacion:
    return Invitacion(fila["id"], fila["cuenta_id"], fila["pc_id"], fila["nombre"], fila["control"], fila["creada"],
                      fila["vence"], fila["cortada"])


def _cuenta(fila) -> Cuenta:
    return Cuenta(fila["id"], fila["usuario"], fila["nombre"], fila["sesiones_desde"])


class AlmacenPostgres:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    @classmethod
    async def conectar(cls, dsn: str) -> "AlmacenPostgres":
        # statement_cache_size=0: anda también detrás de un pooler en modo transacción
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4, statement_cache_size=0,
                                         init=_preparar_conexion)
        try:
            async with pool.acquire() as conexion, conexion.transaction():
                await conexion.execute("SELECT pg_advisory_xact_lock($1)", _BLOQUEO_ESQUEMA)
                await conexion.execute(_ESQUEMA)
        except BaseException:
            await pool.close()
            raise
        return cls(pool)

    async def crear_cuenta(self, usuario: str, nombre: str) -> Cuenta | None:
        fila = await self._pool.fetchrow(
            "INSERT INTO cuentas (usuario, nombre) VALUES ($1, $2) ON CONFLICT (usuario) DO NOTHING "
            "RETURNING id, usuario, nombre, sesiones_desde", usuario, nombre)
        return _cuenta(fila) if fila else None

    async def cuentas(self) -> list[Cuenta]:
        filas = await self._pool.fetch("SELECT id, usuario, nombre, sesiones_desde FROM cuentas ORDER BY id")
        return [_cuenta(f) for f in filas]

    async def borrar_cuenta(self, cuenta_id: int) -> None:
        await self._pool.execute("DELETE FROM cuentas WHERE id = $1", cuenta_id)

    async def cerrar_sesiones(self, cuenta_id: int, desde: int) -> None:
        await self._pool.execute("UPDATE cuentas SET sesiones_desde = $2 WHERE id = $1", cuenta_id, desde)

    async def cerrar_sesion(self, huella: str, vence: float) -> None:
        await self._pool.execute(
            "INSERT INTO sesiones_cerradas (huella, vence) VALUES ($1, $2) ON CONFLICT (huella) DO NOTHING",
            huella, vence)

    async def sesiones_cerradas(self, ahora: float) -> dict[str, float]:
        async with self._pool.acquire() as conexion, conexion.transaction():
            await conexion.execute("DELETE FROM sesiones_cerradas WHERE vence <= $1", ahora)
            filas = await conexion.fetch("SELECT huella, vence FROM sesiones_cerradas")
        return {f["huella"]: f["vence"] for f in filas}

    async def agregar_pc(self, cuenta_id: int, nombre: str, huella: str, publica: bool) -> Pc:
        fila = await self._pool.fetchrow(
            "INSERT INTO pcs (cuenta_id, nombre, huella, publica) VALUES ($1, $2, $3, $4) RETURNING id",
            cuenta_id, nombre, huella, publica)
        return Pc(fila["id"], cuenta_id, nombre, publica)

    async def pcs(self) -> list[tuple[Pc, str]]:
        filas = await self._pool.fetch("SELECT id, cuenta_id, nombre, huella, publica FROM pcs ORDER BY id")
        return [(Pc(f["id"], f["cuenta_id"], f["nombre"], f["publica"]), f["huella"]) for f in filas]

    async def borrar_pc(self, pc_id: int) -> None:
        await self._pool.execute("DELETE FROM pcs WHERE id = $1", pc_id)

    async def poner_publica(self, pc_id: int, publica: bool) -> None:
        await self._pool.execute("UPDATE pcs SET publica = $2 WHERE id = $1", pc_id, publica)

    async def guardar_link(self, huella: str, tipo: str, cuenta_id: int, vence: float) -> None:
        await self._pool.execute(
            "INSERT INTO links (huella, tipo, cuenta_id, vence) VALUES ($1, $2, $3, $4) "
            "ON CONFLICT (huella) DO UPDATE SET tipo = $2, cuenta_id = $3, vence = $4",
            huella, tipo, cuenta_id, vence)

    async def usar_link(self, huella: str, tipo: str, ahora: float) -> int | None:
        async with self._pool.acquire() as conexion, conexion.transaction():
            fila = await conexion.fetchrow(
                "DELETE FROM links WHERE huella = $1 AND tipo = $2 RETURNING cuenta_id, vence", huella, tipo)
        if fila is None:
            return None
        return fila["cuenta_id"] if ahora < fila["vence"] else None

    async def guardar_invitacion(self, cuenta_id: int, pc_id: int, nombre: str, control: bool, huella: str,
                                 creada: float, vence: float | None) -> Invitacion:
        # la PC tiene que ser de la cuenta (la clave foránea sola no lo exige), y las dos tienen que existir
        try:
            fila = await self._pool.fetchrow(
                "INSERT INTO invitaciones (cuenta_id, pc_id, nombre, control, huella, creada, vence) "
                "SELECT $1::bigint, p.id, $3::text, $4::boolean, $5::text, $6::double precision, $7::double precision FROM pcs p WHERE p.id = $2 AND p.cuenta_id = $1 "
                "RETURNING id, cuenta_id, pc_id, nombre, control, creada, vence, cortada",
                cuenta_id, pc_id, nombre, control, huella, creada, vence)
        except asyncpg.ForeignKeyViolationError:
            raise SinCuentaNiPc() from None
        if fila is None:
            raise SinCuentaNiPc()
        return _invitacion(fila)

    async def invitaciones(self, ahora: float | None = None) -> list[tuple[Invitacion, str]]:
        desde = (time.time() if ahora is None else ahora) - GRACIA_INVITACIONES
        # LEAST ignora los NULL: la fecha en que dejó de valer es la menor de las dos, y sin ninguna no deja de valer
        filas = await self._pool.fetch(
            "SELECT id, cuenta_id, pc_id, nombre, control, huella, creada, vence, cortada FROM invitaciones "
            "WHERE COALESCE(LEAST(cortada, vence), 'Infinity'::double precision) >= $1 ORDER BY id", desde)
        return [(_invitacion(f), f["huella"]) for f in filas]

    async def cortar_invitacion(self, invitacion_id: int, cuando: float) -> None:
        await self._pool.execute(
            "UPDATE invitaciones SET cortada = $2 WHERE id = $1 AND cortada IS NULL", invitacion_id, cuando)

    async def reemplazar_cadena(self, cuenta_id: int, version: str, emisoras: list[dict]) -> None:
        nombres = [e["nombre"] for e in emisoras]
        async with self._pool.acquire() as conexion, conexion.transaction():
            await conexion.execute(
                "INSERT INTO versiones_cadena (cuenta_id, version) VALUES ($1, $2) "
                "ON CONFLICT (cuenta_id) DO UPDATE SET version = $2", cuenta_id, version)
            await conexion.execute(
                "DELETE FROM emisoras WHERE cuenta_id = $1 AND nombre <> ALL($2::text[])", cuenta_id, nombres)
            # las que siguen conservan agenda e icono: solo se pisan la posición, la versión y el catálogo (y la agenda
            # si la emisora cambió de tipo, spotify o mp3; sin tipo es spotify; los SET leen la fila vieja)
            await conexion.executemany(
                "INSERT INTO emisoras (cuenta_id, nombre, posicion, version, catalogo) VALUES ($1, $2, $3, $4, $5) "
                "ON CONFLICT (cuenta_id, nombre) DO UPDATE SET posicion = $3, version = $4, catalogo = $5, "
                "agenda = CASE WHEN COALESCE(emisoras.catalogo->>'tipo', 'spotify') = "
                "COALESCE(EXCLUDED.catalogo->>'tipo', 'spotify') THEN emisoras.agenda END, "
                "agenda_version = CASE WHEN COALESCE(emisoras.catalogo->>'tipo', 'spotify') = "
                "COALESCE(EXCLUDED.catalogo->>'tipo', 'spotify') THEN emisoras.agenda_version END",
                [(cuenta_id, e["nombre"], i, version, e["catalogo"]) for i, e in enumerate(emisoras)])

    async def guardar_agenda(self, cuenta_id: int, nombre: str, agenda: dict, version: str) -> None:
        await self._pool.execute(
            "UPDATE emisoras SET agenda = $3, agenda_version = $4 WHERE cuenta_id = $1 AND nombre = $2",
            cuenta_id, nombre, agenda, version)

    async def guardar_icono(self, cuenta_id: int, nombre: str, version: str, tipo: str, datos: bytes) -> None:
        await self._pool.execute(
            "UPDATE emisoras SET icono_version = $3, icono_tipo = $4, icono = $5 "
            "WHERE cuenta_id = $1 AND nombre = $2", cuenta_id, nombre, version, tipo, datos)

    async def emisoras(self) -> list[EmisoraGuardada]:
        filas = await self._pool.fetch(
            "SELECT cuenta_id, nombre, version, catalogo, agenda, agenda_version, icono_version, icono_tipo, icono "
            "FROM emisoras ORDER BY cuenta_id, posicion")
        return [
            EmisoraGuardada(
                f["cuenta_id"], f["nombre"], f["version"], f["catalogo"], f["agenda"], f["agenda_version"],
                None if f["icono"] is None else (f["icono_version"], f["icono_tipo"], bytes(f["icono"])))
            for f in filas]

    async def version_cadena(self, cuenta_id: int) -> str | None:
        return await self._pool.fetchval("SELECT version FROM versiones_cadena WHERE cuenta_id = $1", cuenta_id)

    async def llave_sesiones(self) -> bytes:
        # si dos procesos la crean a la vez gana el primero y los dos releen la misma
        async with self._pool.acquire() as conexion:
            await conexion.execute(
                "INSERT INTO ajustes (clave, valor) VALUES ($1, $2) ON CONFLICT (clave) DO NOTHING",
                _CLAVE_LLAVE, secrets.token_bytes(32))
            return bytes(await conexion.fetchval("SELECT valor FROM ajustes WHERE clave = $1", _CLAVE_LLAVE))

    async def sumar_trafico(self, mes: str, bytes_: int) -> int:
        return await self._pool.fetchval(
            "INSERT INTO trafico (mes, bytes) VALUES ($1, $2) "
            "ON CONFLICT (mes) DO UPDATE SET bytes = trafico.bytes + EXCLUDED.bytes RETURNING bytes", mes, bytes_)

    async def trafico(self, mes: str) -> int:
        return await self._pool.fetchval("SELECT bytes FROM trafico WHERE mes = $1", mes) or 0

    async def guardar_piezas(self, piezas: list[Pieza], borradas: list[tuple[int, str]]) -> None:
        if not piezas and not borradas:
            return
        async with self._pool.acquire() as conexion, conexion.transaction():
            await conexion.executemany(
                "INSERT INTO piezas (cuenta_id, id, tamano, estado, subida, uso) VALUES ($1, $2, $3, $4, $5, $6) "
                "ON CONFLICT (cuenta_id, id) DO UPDATE SET tamano = $3, estado = $4, subida = $5, uso = $6",
                [(p.cuenta_id, p.id, p.tamano, p.estado, p.subida, p.uso) for p in piezas])
            await conexion.executemany("DELETE FROM piezas WHERE cuenta_id = $1 AND id = $2", list(borradas))

    async def piezas(self) -> list[Pieza]:
        filas = await self._pool.fetch(
            "SELECT cuenta_id, id, tamano, estado, subida, uso FROM piezas ORDER BY cuenta_id, id")
        return [Pieza(f["cuenta_id"], f["id"], f["tamano"], f["estado"], f["subida"], f["uso"], None) for f in filas]

    async def sumar_uso(self, mes: str, rubro: str, n: int) -> None:
        await self._pool.execute(
            "INSERT INTO uso_piezas (mes, rubro, valor) VALUES ($1, $2, $3) "
            "ON CONFLICT (mes, rubro) DO UPDATE SET valor = uso_piezas.valor + EXCLUDED.valor", mes, rubro, n)

    async def uso(self, mes: str) -> dict[str, int]:
        filas = await self._pool.fetch("SELECT rubro, valor FROM uso_piezas WHERE mes = $1", mes)
        return {f["rubro"]: f["valor"] for f in filas}

    async def corte_piezas(self) -> str | None:
        valor = await self._pool.fetchval("SELECT valor FROM ajustes WHERE clave = $1", _CLAVE_CORTE_PIEZAS)
        return None if valor is None else bytes(valor).decode("utf-8")

    async def poner_corte_piezas(self, motivo: str | None) -> None:
        if motivo is None:
            await self._pool.execute("DELETE FROM ajustes WHERE clave = $1", _CLAVE_CORTE_PIEZAS)
            return
        await self._pool.execute(
            "INSERT INTO ajustes (clave, valor) VALUES ($1, $2) ON CONFLICT (clave) DO UPDATE SET valor = $2",
            _CLAVE_CORTE_PIEZAS, motivo.encode("utf-8"))

    async def cerrar(self) -> None:
        await self._pool.close()
