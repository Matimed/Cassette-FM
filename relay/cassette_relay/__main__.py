"""`python -m cassette_relay`: lee la configuración del entorno, abre la base (o la memoria) y atiende en
0.0.0.0:$PORT."""
import logging
import os
import sys

from aiohttp import web

from .almacen import AlmacenMemoria
from .app import crear_app
from .config import Ajustes, ErrorConfig, desde_entorno

_log = logging.getLogger("cassette_relay")


class _SinBase(Exception):
    """No se pudo conectar a la base de DATABASE_URL (ya quedó en el log)."""


async def _armar(ajustes: Ajustes) -> web.Application:
    if ajustes.base_datos is None:
        _log.warning("sin DATABASE_URL: todo queda en memoria y se pierde al reiniciar")
        return crear_app(ajustes, AlmacenMemoria())
    from .almacen_pg import AlmacenPostgres     # asyncpg solo hace falta con base
    try:
        almacen = await AlmacenPostgres.conectar(ajustes.base_datos)
    except Exception as e:
        # sin el texto del error: puede traer la URL de la base, con su clave
        _log.error("no se pudo conectar a la base de DATABASE_URL (%s)", type(e).__name__)
        raise _SinBase from None
    _log.info("base de datos conectada")
    return crear_app(ajustes, almacen)


def main() -> int:
    try:
        ajustes = desde_entorno(os.environ)
    except ErrorConfig as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    _log.info("relay escuchando en el puerto %d", ajustes.puerto)
    try:
        web.run_app(_armar(ajustes), host="0.0.0.0", port=ajustes.puerto, access_log=None, print=None,
                    shutdown_timeout=5)
    except _SinBase:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
