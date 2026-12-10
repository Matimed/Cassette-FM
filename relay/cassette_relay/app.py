"""La aplicación aiohttp del sitio central: rutas de las PCs (`/casa/…`), de la web (`/api/…`, `/entrar/…`), de la
administración (`/admin/…`), la página y `/salud`."""
import asyncio
import contextlib
import logging
from pathlib import Path

import aiohttp
from aiohttp import web

from .almacen import Almacen
from .api import Api
from .cadenas import Cadenas
from .config import Ajustes
from .contador_turn import CONTADOR_TURN, ContadorTurn
from .cuentas import Cuentas, usuario_valido
from .invitaciones import INVITACIONES, Invitaciones
from .piezas import Piezas
from .receptores import MAX_LOGO, Receptores
from .s3 import S3
from .trafico import Trafico
from .voces import Voces
from .turn import TURN, Turn

_log = logging.getLogger("cassette_relay.app")

AJUSTES = web.AppKey("ajustes", Ajustes)
ALMACEN = web.AppKey("almacen", object)
CUENTAS = web.AppKey("cuentas", Cuentas)
CADENAS = web.AppKey("cadenas", Cadenas)
RECEPTORES = web.AppKey("receptores", Receptores)
TRAFICO = web.AppKey("trafico", Trafico)
PIEZAS = web.AppKey("piezas", Piezas)       # solo existe si el sitio tiene almacenamiento S3 (`ajustes.s3`)
VOCES = web.AppKey("voces", Voces)          # ídem

REVISAR_INVITACIONES_CADA = 15      # s entre una revisión de invitaciones vencidas y la siguiente

WEB_POR_DEFECTO = Path(__file__).resolve().parent.parent / "web"


async def _salud(request: web.Request) -> web.Response:
    return web.Response(text="ok")


def crear_app(ajustes: Ajustes, almacen: Almacen, web_dir: Path | None = None, s3=None) -> web.Application:
    """`s3` reemplaza al almacenamiento de `ajustes.s3` (los tests le pasan uno falso); sin `ajustes.s3`, no hay piezas."""
    app = web.Application(client_max_size=MAX_LOGO + 64 * 1024)
    cuentas = Cuentas(almacen, ajustes)
    invitaciones = Invitaciones(almacen, cuentas)       # se anota solo en las bajas de PCs y cuentas
    cadenas = Cadenas(almacen, lambda cuenta_id: cuentas.cuenta(cuenta_id) is not None)
    # con la cadencia del índice de piezas: guardar más seguido no deja que Neon se suspenda mientras alguien escucha
    trafico = Trafico(almacen, ajustes, guardar_cada_segundos=ajustes.piezas_guardar_cada)
    piezas = voces = None
    s3_propio = None                    # el que arma el sitio: su sesión HTTP se abre al arrancar y se cierra al terminar
    if ajustes.s3 is not None:
        if s3 is None:
            c = ajustes.s3
            s3 = s3_propio = S3(c.endpoint, c.region, c.bucket, c.clave_id, c.secreto, sesion=None)
        piezas = Piezas(s3, ajustes)
        app[PIEZAS] = piezas
        voces = Voces(s3, piezas)
        app[VOCES] = voces
    contador_turn = ContadorTurn(almacen, ajustes.cf_turn_tope_gb * 1_000_000_000)    # lo que informan las PCs
    receptores = Receptores(ajustes, cuentas, cadenas, contar=trafico.sumar,    # lo que se manda a las PCs también cuenta
                            contar_turn=contador_turn.sumar, piezas=piezas, voces=voces,
                            invitaciones=invitaciones)
    app[AJUSTES] = ajustes
    app[ALMACEN] = almacen
    app[CUENTAS] = cuentas
    app[CADENAS] = cadenas
    app[INVITACIONES] = invitaciones
    app[RECEPTORES] = receptores
    app[TRAFICO] = trafico
    app[CONTADOR_TURN] = contador_turn
    app[TURN] = Turn(ajustes.cf_turn_key_id, ajustes.cf_turn_key_secret,     # los `iceServers` del audio directo
                     contador=contador_turn)

    tareas: list[asyncio.Task] = []     # referencias fuertes: el loop solo guarda referencias débiles
    revocaciones: set[asyncio.Task] = set()

    def revocar_turn(invitacion) -> None:
        """Una invitación dejó de valer: se le revocan en Cloudflare las credenciales de TURN que se le dieron."""
        tarea = asyncio.get_running_loop().create_task(app[TURN].revocar_invitacion(invitacion.id),
                                                       name="invitaciones-revocar-turn")
        revocaciones.add(tarea)
        tarea.add_done_callback(revocaciones.discard)
    invitaciones.escuchar_cortes(revocar_turn)
    invitaciones.escuchar_cortes(receptores.cortar_invitacion)      # y a su PC, para que cierre sus conexiones

    async def cargar_y_reconciliar() -> None:
        """Carga el índice de la base y lo reconcilia con el bucket, y si algo no contesta reintenta cada
        `piezas_reintento` s hasta que salga. Con la base caída NO se reconcilia: con el índice vacío se borraría todo
        el bucket; mientras tanto el sitio funciona con el índice vacío."""
        while True:
            if await piezas.cargar(almacen):
                try:
                    await piezas.reconciliar()
                    return
                except Exception as e:  # el bucket no contesta
                    _log.warning("no se pudo reconciliar el índice de piezas con el almacenamiento (%s)",
                                 type(e).__name__)
            await asyncio.sleep(ajustes.piezas_reintento)

    async def revisar_invitaciones() -> None:
        """Las invitaciones que vencen avisan su corte (a la PC, al TURN) sin que nadie haga ningún pedido."""
        while True:
            await asyncio.sleep(REVISAR_INVITACIONES_CADA)
            invitaciones.revisar_vencidas()

    async def al_arrancar(app: web.Application) -> None:
        await cuentas.cargar()
        await invitaciones.cargar()
        tareas.append(asyncio.create_task(revisar_invitaciones(), name="invitaciones-revisar"))
        await cadenas.cargar()
        await trafico.cargar()          # si la base no contesta, arranca contando desde 0 (no lanza)
        await contador_turn.cargar()    # ídem para los GB de TURN del mes
        if piezas is not None:
            if s3_propio is not None:
                s3_propio.sesion = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
            await piezas.cargar(almacen)        # no lanza; si la base no contesta, la tarea reintenta (ya cargada, no hace nada)
            tareas.append(asyncio.create_task(cargar_y_reconciliar(), name="piezas-reconciliar"))
            tareas.append(asyncio.create_task(piezas.guardar_periodico(almacen), name="piezas-guardar"))
            tareas.append(asyncio.create_task(voces.limpiar(), name="voces-limpiar"))
    app.on_startup.append(al_arrancar)

    async def al_responder(request: web.Request, respuesta: web.StreamResponse) -> None:
        trafico.contar_respuesta(request, respuesta)        # todo lo que sale cuenta para la cuota del hosting
    app.on_response_prepare.append(al_responder)

    async def al_apagar(app: web.Application) -> None:
        await receptores.cerrar()       # corta a las PCs y a los oyentes: ya no se sirve más audio
    app.on_shutdown.append(al_apagar)

    async def al_terminar(app: web.Application) -> None:
        # en on_cleanup, cuando ya no queda ningún pedido en curso que pueda sumar tráfico o usar la base
        for tarea in [*tareas, *revocaciones]:
            tarea.cancel()
        for tarea in [*tareas, *revocaciones]:
            with contextlib.suppress(asyncio.CancelledError):
                await tarea
        await app[TURN].cerrar()
        try:
            await trafico.guardar()
            await contador_turn.guardar()
            if piezas is not None:
                await piezas.guardar(almacen)
        finally:
            if s3_propio is not None and s3_propio.sesion is not None:
                await s3_propio.sesion.close()
            await almacen.cerrar()
    app.on_cleanup.append(al_terminar)

    app.router.add_get("/salud", _salud)
    app.router.add_get("/casa/control", receptores.control)
    app.router.add_get("/casa/audio", receptores.audio)
    app.router.add_put("/casa/icono/{nombre:.+}", receptores.subir_icono)
    Api(ajustes, cuentas, cadenas, receptores, trafico, piezas).rutas(app)

    carpeta = web_dir or WEB_POR_DEFECTO

    async def pagina(request: web.Request) -> web.FileResponse:
        return web.FileResponse(carpeta / "index.html", headers={"Cache-Control": "no-cache"})
    app.router.add_get("/", pagina)

    async def favicon(request: web.Request) -> web.FileResponse:     # los navegadores lo piden solos, sin mirar el <link>
        return web.FileResponse(carpeta / "favicon-32.png", headers={"Cache-Control": "public, max-age=86400"})
    app.router.add_get("/favicon.ico", favicon)

    def archivo(nombre: str, tipo: str | None = None) -> web.FileResponse:
        cabeceras = {"Cache-Control": "no-cache"}
        if tipo:
            cabeceras["Content-Type"] = tipo
        return web.FileResponse(carpeta / nombre, headers=cabeceras)

    async def manifiesto(request: web.Request) -> web.FileResponse:      # instalar la página como app (Android)
        return archivo("manifest.webmanifest", "application/manifest+json")
    app.router.add_get("/manifest.webmanifest", manifiesto)

    async def service_worker(request: web.Request) -> web.FileResponse:   # en la raíz: su alcance es toda la página
        return archivo("sw.js", "text/javascript")
    app.router.add_get("/sw.js", service_worker)
    if carpeta.is_dir():
        app.router.add_static("/web", carpeta)

    async def revalidar_web(request: web.Request, respuesta: web.StreamResponse) -> None:
        # Lo de /web se revalida siempre (con el ETag da 304): un social.js viejo en la caché del navegador, junto a la
        # página nueva, la deja en blanco después de un deploy.
        if request.path.startswith("/web/") and "Cache-Control" not in respuesta.headers:
            respuesta.headers["Cache-Control"] = "no-cache"
    app.on_response_prepare.append(revalidar_web)

    async def pagina_de_cadena(request: web.Request) -> web.FileResponse:     # `/<usuario>`: la web abre su cadena
        if not usuario_valido(request.match_info["usuario"]):
            raise web.HTTPNotFound()
        return await pagina(request)
    app.router.add_get("/{usuario}", pagina_de_cadena)    # al final: las demás rutas tienen prioridad
    return app
