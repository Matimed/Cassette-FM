"""La API del sitio central: registro y cuenta desde la PC (`/api/registro`, `/api/asociar`, `/casa/…`), la web con
su sesión (`/entrar/<link>`, `/api/…`) y la administración (`/admin/…`).

Credenciales: la web entra con la cookie firmada de `Cuentas`; la PC, con su token (`Authorization: Bearer`); la
administración, con `ADMIN_PASSWORD` en el mismo encabezado. Ninguna aparece en los logs."""
import asyncio
import hashlib
import hmac
import html
import json
import logging
import socket
import urllib.parse

from aiohttp import web

from .almacen import Cuenta, Pc
from .cadenas import Cadenas
from .config import CALIDADES, Ajustes
from . import emisoras_nuevas
from .contador_turn import CONTADOR_TURN
from .cuentas import DURACION_SESION, Cuentas, ErrorCuenta
from .piezas import Piezas
from .presencia import directorio, escuchando
from .receptores import Receptor, Receptores
from .trafico import Trafico
from .turn import TURN

_log = logging.getLogger("cassette_relay.api")

COOKIE = "sesion"
CUENTA = web.RequestKey("cuenta", Cuenta)    # la cuenta de la sesión, en cada pedido a /api/ que la pide
_SIN_SESION = ("/api/registro", "/api/asociar")
_MAX_CUERPO = 4 * 1024          # los pedidos JSON son chicos
_MAX_CUERPO_WEBRTC = 48 * 1024  # una oferta de 16 KB con las comillas y los saltos de línea escapados del JSON
OFERTAS_POR_MINUTO = 10         # ofertas WebRTC por minuto y por cuenta
_SNDBUF_OYENTE = 16 * 1024     # chico: que el atraso de un oyente lento se vea en su cola y no en el kernel
_BLOQUEADO = "demasiados intentos: probá de nuevo en un minuto"
_FUERA_DE_LINEA = "la radio está fuera de línea"
_DEMASIADAS_OFERTAS = "demasiadas conexiones directas en el último minuto: probá de nuevo en un rato"
_SIN_PUBLICADORA = "tu PC que publica no está en línea"


def _error(status: int, texto: str) -> web.Response:
    return web.json_response({"error": texto}, status=status)


async def _leer_acotado(request: web.Request, maximo: int) -> bytes | None:
    """El cuerpo, o None si pasa de `maximo` (sin leer más de eso: el registro no pide credencial antes de leer)."""
    if (request.content_length or 0) > maximo:
        return None
    datos = bytearray()
    while True:
        trozo = await request.content.read(maximo + 1 - len(datos))
        if not trozo:
            return bytes(datos)
        datos += trozo
        if len(datos) > maximo:
            return None


async def _json(request: web.Request, maximo: int = _MAX_CUERPO) -> tuple[dict | None, web.Response | None]:
    """El cuerpo JSON (un objeto; vacío da `{}`), o una respuesta de error: 415 si no es JSON, 413 si pasa de 4 KB (o de
    `maximo`), 400 si está roto o no es un objeto."""
    if request.content_type != "application/json":
        return None, _error(415, "el pedido tiene que ser JSON")
    crudo = await _leer_acotado(request, maximo)
    if crudo is None:
        return None, _error(413, "pedido demasiado grande")
    if not crudo:
        return {}, None
    try:
        cuerpo = json.loads(crudo)
    except ValueError:
        return None, _error(400, "JSON roto")
    if not isinstance(cuerpo, dict):
        return None, _error(400, "el pedido tiene que ser un objeto JSON")
    return cuerpo, None


def _bearer(request: web.Request) -> str | None:
    encabezado = request.headers.get("Authorization", "")
    return encabezado[len("Bearer "):] if encabezado.startswith("Bearer ") else None


def _esquema(request: web.Request) -> str:
    """`http` o `https` tal como lo ve quien pidió: detrás del proxy de Render viene en X-Forwarded-Proto."""
    return request.headers.get("X-Forwarded-Proto", "").split(",", 1)[0].strip().lower() or request.scheme


def _sitio(request: web.Request) -> str:
    return f"{_esquema(request)}://{request.host}"


_SIN_RASTRO = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}   # la URL de donde se viene lleva el link

_PAGINA_ENTRAR = """<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Entrar a cassette-fm</title>
<style>
body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; background: #0e0e13; color: #eee;
       font: 16px/1.5 system-ui, sans-serif; }}
main {{ text-align: center; padding: 24px; }}
button {{ font: inherit; font-size: 1.1em; padding: 12px 28px; border: 0; border-radius: 8px; background: #e8a33d;
         color: #0e0e13; cursor: pointer; }}
</style>
</head>
<body>
<main>
<h1>cassette-fm</h1>
<p>Tocá el botón para entrar a la radio en este navegador.</p>
<form method="post" action="/entrar">
<input type="hidden" name="link" value="{link}">
<button type="submit">Entrar</button>
</form>
</main>
</body>
</html>
"""
# sin scripts, sin recursos de afuera y que no se pueda meter en un iframe de otro sitio (el botón lo toca la persona).
# `same-origin` y no `no-referrer`: con `no-referrer` el navegador manda `Origin: null` en el POST del botón, que
# `entrar` rechaza; `same-origin` tampoco deja salir la URL (con el link) hacia otros sitios.
_ENCABEZADOS_ENTRAR = {
    "Cache-Control": "no-store", "Referrer-Policy": "same-origin",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'",
}


def _a_la_pagina(destino: str) -> web.Response:
    return web.Response(status=303, headers={"Location": destino, **_SIN_RASTRO})


def _pc_json(pc: Pc) -> dict:
    return {"id": pc.id, "nombre": pc.nombre, "publica": pc.publica}


class Api:
    def __init__(self, ajustes: Ajustes, cuentas: Cuentas, cadenas: Cadenas, receptores: Receptores,
                 trafico: Trafico, piezas: Piezas | None = None):
        self._a = ajustes
        self._cuentas = cuentas
        self._cadenas = cadenas
        self._receptores = receptores
        self._trafico = trafico
        self._piezas = piezas
        self._creadas = emisoras_nuevas.TopePorHora()      # emisoras nuevas por hora y por cuenta
        self._ofertas = emisoras_nuevas.TopePorHora(OFERTAS_POR_MINUTO, ventana=60)    # ofertas WebRTC por minuto y por cuenta

    def rutas(self, app: web.Application) -> None:
        app.middlewares.append(self._middleware)
        r = app.router
        r.add_post("/api/registro", self.registro)
        r.add_post("/api/asociar", self.asociar)
        r.add_get("/entrar/{link}", self.pagina_entrar)
        r.add_post("/entrar", self.entrar)
        r.add_post("/api/salir", self.salir)
        r.add_get("/api/estado", self.estado)
        r.add_post("/api/sintonizar", self.sintonizar)
        r.add_get("/api/origenes", self.origenes)
        r.add_post("/api/emisoras", self.crear_emisora)
        r.add_get("/api/webrtc/ice", self.webrtc_ice)
        r.add_post("/api/webrtc", self.webrtc)
        r.add_get("/api/cadenas", self.cadenas)
        r.add_get("/api/presencia", self.presencia)
        r.add_post("/api/siguiente", self.siguiente)
        r.add_post("/api/anterior", self.anterior)
        r.add_post("/api/saltar", self.saltar)
        r.add_get("/api/escuchar", self.escuchar)
        r.add_get("/api/icono/{resto:.+}", self.icono)
        r.add_post("/api/links/pc", self.link_pc)
        r.add_delete("/api/pcs/{id}", self.desasociar)
        r.add_post("/casa/link-web", self.link_web)
        r.add_get("/casa/cuenta", self.cuenta_de_pc)
        r.add_post("/casa/cerrar-sesiones", self.cerrar_sesiones)
        r.add_delete("/casa/cuenta", self.borrar_desde_pc)
        r.add_get("/admin/cuentas", self.admin_cuentas)
        r.add_delete("/admin/cuentas/{usuario}", self.admin_borrar)
        r.add_post("/admin/cuentas/{usuario}/link-pc", self.admin_link_pc)
        r.add_post("/admin/piezas/reanudar", self.admin_reanudar_piezas)

    # --- credenciales ---

    @web.middleware
    async def _middleware(self, request: web.Request, handler):
        ruta = request.path
        if ruta.startswith("/api/") and ruta not in _SIN_SESION:
            cuenta = self._cuentas.cuenta_de_sesion(request.cookies.get(COOKIE))
            if cuenta is None and request.method == "GET" and ruta.startswith("/api/icono/"):
                cuenta = self._cuenta_de_pc(request)              # la PC baja los logos de las cadenas ajenas
            if cuenta is None:
                return _error(401, "hace falta entrar con el link que te da tu PC")
            request[CUENTA] = cuenta
        elif ruta.startswith("/admin/"):
            if (rechazo := self._rechazo_admin(request)) is not None:
                return rechazo
        return await handler(request)

    def _rechazo_admin(self, request: web.Request) -> web.Response | None:
        """None si la clave de administración es la correcta. Sin `Authorization: Bearer`, 401 sin contar como intento;
        con una clave equivocada, 401 y cuenta; mientras dure el bloqueo, 429 aunque la clave sea la buena."""
        clave = _bearer(request)
        if clave is None:           # sin clave no es un intento: los bots que barren /admin no bloquean a nadie
            return _error(401, "falta la clave de administración")
        intentos = self._cuentas.intentos
        if intentos.bloqueado():
            return _error(429, _BLOQUEADO)
        esperada = self._a.clave_admin.encode("utf-8", "surrogatepass")
        if not hmac.compare_digest(clave.encode("utf-8", "surrogatepass"), esperada):
            intentos.fallo()
            _log.warning("administración: clave incorrecta")
            return _error(401, "clave de administración incorrecta")
        return None

    def _pc(self, request: web.Request) -> Pc | None:
        return self._cuentas.pc_de_token(_bearer(request))

    def _cuenta_de_pc(self, request: web.Request) -> Cuenta | None:
        pc = self._pc(request)
        return self._cuentas.cuenta(pc.cuenta_id) if pc is not None else None

    # --- registro y PCs ---

    async def registro(self, request: web.Request) -> web.Response:
        cuerpo, error = await _json(request)
        if error is not None:
            return error
        try:
            cuenta, pc, token = await self._cuentas.registrar(cuerpo.get("codigo"), cuerpo.get("usuario"),
                                                             cuerpo.get("nombre"), cuerpo.get("pc"))
        except ErrorCuenta as e:
            return _error(e.status, e.texto)
        _log.info("cuenta nueva: %s (PC %d)", cuenta.usuario, pc.id)
        return web.json_response({"token": token, "usuario": cuenta.usuario, "publica": True}, status=201)

    async def asociar(self, request: web.Request) -> web.Response:
        cuerpo, error = await _json(request)
        if error is not None:
            return error
        try:
            cuenta, pc, token = await self._cuentas.asociar(cuerpo.get("link"), cuerpo.get("pc"))
        except ErrorCuenta as e:
            return _error(e.status, e.texto)
        _log.info("%s sumó la PC %d", cuenta.usuario, pc.id)
        return web.json_response({"token": token, "usuario": cuenta.usuario, "publica": pc.publica}, status=201)

    async def link_web(self, request: web.Request) -> web.Response:
        pc = self._pc(request)
        if pc is None:
            return _error(401, "clave incorrecta")
        try:
            token = await self._cuentas.link("web", pc.cuenta_id)
        except ErrorCuenta as e:
            return _error(e.status, e.texto)
        return web.json_response({"url": f"{_sitio(request)}/entrar/{token}"})

    async def cuenta_de_pc(self, request: web.Request) -> web.Response:
        pc = self._pc(request)
        cuenta = self._cuentas.cuenta(pc.cuenta_id) if pc is not None else None
        if cuenta is None:
            return _error(401, "clave incorrecta")
        return web.json_response({"usuario": cuenta.usuario, "nombre": cuenta.nombre, "pc": pc.id,
                                  "publica": pc.publica,
                                  "pcs": [_pc_json(p) for p in self._cuentas.pcs_de(cuenta.id)]})

    async def cerrar_sesiones(self, request: web.Request) -> web.Response:
        pc = self._pc(request)
        if pc is None:
            return _error(401, "clave incorrecta")
        await self._cuentas.cerrar_sesiones(pc.cuenta_id)
        return web.Response(status=204)

    async def borrar_desde_pc(self, request: web.Request) -> web.Response:
        pc = self._pc(request)
        if pc is None:
            return _error(401, "clave incorrecta")
        await self._borrar_cuenta(pc.cuenta_id)
        return web.Response(status=204)

    async def _borrar_cuenta(self, cuenta_id: int) -> None:
        """Borra la cuenta (sus PCs se cortan en el acto, vía las bajas de `Cuentas`) y lo que publicó."""
        cuenta = self._cuentas.cuenta(cuenta_id)
        await self._cuentas.borrar(cuenta_id)
        self._cadenas.olvidar(cuenta_id, cuenta.usuario if cuenta is not None else None)
        if self._piezas is not None:
            await self._piezas.borrar_cuenta(cuenta_id)
        _log.info("se borró la cuenta %d", cuenta_id)

    # --- entrar a la web ---

    async def pagina_entrar(self, request: web.Request) -> web.Response:
        """`GET /entrar/<link>`: una página con un botón que manda el link por POST. No lo gasta ni lo mira: las apps de
        mensajería abren los links para armar la vista previa, y eso no puede quemarlo ni llevarse la sesión."""
        cuerpo = _PAGINA_ENTRAR.format(link=html.escape(request.match_info["link"], quote=True))
        return web.Response(text=cuerpo, content_type="text/html", charset="utf-8",
                            headers=_ENCABEZADOS_ENTRAR)

    async def entrar(self, request: web.Request) -> web.Response:
        """`POST /entrar` (el botón de la página): gasta el link web, pone la cookie y manda a la página. Nunca se
        registra el link."""
        origen = request.headers.get("Origin")
        if origen is not None and urllib.parse.urlsplit(origen).netloc != request.host:
            # un formulario de otro sitio metería al navegador en la cuenta de otro (el dueño del link)
            return _error(403, "pedido de otro sitio")
        if request.content_type != "application/x-www-form-urlencoded":
            return _error(415, "el pedido tiene que ser un formulario")
        crudo = await _leer_acotado(request, _MAX_CUERPO)
        if crudo is None:
            return _error(413, "pedido demasiado grande")
        try:
            campos = urllib.parse.parse_qs(crudo.decode("utf-8", "replace"), max_num_fields=10)
        except ValueError:
            return _error(400, "formulario inválido")
        link = campos.get("link", [""])[0]
        if self._cuentas.intentos.bloqueado():
            return _a_la_pagina("/?entrar=bloqueado")
        cuenta = await self._cuentas.entrar(link)
        if cuenta is None:
            _log.warning("intento de entrar con un link que no vale o ya venció")
            return _a_la_pagina("/?entrar=vencido")
        _log.info("%s entró a la web", cuenta.usuario)
        respuesta = _a_la_pagina("/")
        respuesta.set_cookie(COOKIE, self._cuentas.sesion(cuenta), max_age=DURACION_SESION, path="/",
                             httponly=True, samesite="Lax", secure=request.secure or _esquema(request) == "https")
        return respuesta

    async def salir(self, request: web.Request) -> web.Response:
        respuesta = web.Response(status=204)
        respuesta.del_cookie(COOKIE, path="/")
        return respuesta

    async def link_pc(self, request: web.Request) -> web.Response:
        _, error = await _json(request)
        if error is not None:
            return error
        return await self._link_pc(request, request[CUENTA].id)

    async def _link_pc(self, request: web.Request, cuenta_id: int) -> web.Response:
        try:
            token = await self._cuentas.link("pc", cuenta_id)
        except ErrorCuenta as e:
            return _error(e.status, e.texto)
        return web.json_response({"url": f"{_sitio(request)}/asociar/{token}"})

    async def desasociar(self, request: web.Request) -> web.Response:
        cuenta = request[CUENTA]
        try:
            pc_id = int(request.match_info["id"])
        except ValueError:
            pc_id = None
        if pc_id is None or all(p.id != pc_id for p in self._cuentas.pcs_de(cuenta.id)):
            return _error(404, "esa PC no es de tu cuenta")
        await self._cuentas.borrar_pc(pc_id)
        _log.info("%s desasoció la PC %d", cuenta.usuario, pc_id)
        return web.Response(status=204)

    # --- estado y órdenes ---

    def _pc_pedida(self, request: web.Request) -> tuple[Receptor | None, web.Response | None, bool]:
        """`?pc=<id>`: `(su receptor si ya se conectó alguna vez, error, si vino el parámetro)`. El error es 400 si no
        es un número y 404 si la PC no es de la cuenta."""
        crudo = request.query.get("pc")
        if crudo is None:
            return None, None, False
        try:
            pc_id = int(crudo)
        except ValueError:
            return None, _error(400, "pc: el número de una PC"), True
        cuenta = request[CUENTA]
        if all(p.id != pc_id for p in self._cuentas.pcs_de(cuenta.id)):
            return None, _error(404, "esa PC no es de tu cuenta"), True
        return next((r for r in self._receptores.de_cuenta(cuenta.id) if r.pc.id == pc_id), None), None, True

    def _receptor(self, request: web.Request) -> Receptor | web.Response | None:
        """El receptor al que va el pedido: el de `?pc=<id>` (de la cuenta) o el elegido; None si no hay ninguno en
        línea. Con un `?pc=` que no sirve, la respuesta de error."""
        receptor, error, pedida = self._pc_pedida(request)
        if error is not None:
            return error
        if not pedida:
            return self._receptores.elegido(request[CUENTA].id)
        return receptor if receptor is not None and receptor.en_linea else None

    def _a_mostrar(self, cuenta_id: int) -> Receptor | None:
        """El elegido; sin ninguno en línea, el último que se conectó (para mostrar lo último que sonó)."""
        elegido = self._receptores.elegido(cuenta_id)
        if elegido is not None:
            return elegido
        conocidos = self._receptores.de_cuenta(cuenta_id)
        return max(conocidos, key=lambda r: r.conectado_desde) if conocidos else None

    @staticmethod
    def _radio(receptor: Receptor) -> dict | None:
        if receptor.estado is None:
            return None
        radio = dict(receptor.estado)
        # de quién es la emisora que suena (la PC manda `sintonia`; la web lee `usuario`)
        radio["usuario"] = (radio.get("sintonia") or {}).get("usuario")
        if "aviso" in radio:
            radio["aviso"] = receptor.aviso_vigente()       # con el `hace` de ahora, y fuera cuando vence
        return radio

    async def estado(self, request: web.Request) -> web.Response:
        cuenta = request[CUENTA]
        receptor, error, pedida = self._pc_pedida(request)     # con `?pc=`, esa PC (en línea o no)
        if error is not None:
            return error
        if not pedida:
            receptor = self._a_mostrar(cuenta.id)
        conocidos = {r.pc.id: r for r in self._receptores.de_cuenta(cuenta.id)}
        receptores = []
        for pc in self._cuentas.pcs_de(cuenta.id):
            r = conocidos.get(pc.id)
            receptores.append({"pc": pc.id, "nombre": pc.nombre, "publica": pc.publica,
                               "en_linea": r is not None and r.en_linea,
                               "visto_hace": r.visto_hace() if r is not None else None})
        return web.json_response({
            "usuario": cuenta.usuario, "nombre": cuenta.nombre,
            "aviso_publicadora": self._aviso_de_la_publicadora(cuenta.id, receptor),
            "receptor": None if receptor is None else {
                "pc": receptor.pc.id, "nombre": receptor.pc.nombre, "en_linea": receptor.en_linea,
                "visto_hace": receptor.visto_hace(),
                "radio": self._radio(receptor)},
            "receptores": receptores, "calidades": list(CALIDADES), "trafico": self._trafico.estado(),
            "turn": request.app[CONTADOR_TURN].estado(),
            "piezas": None if self._piezas is None else self._piezas.estado()})

    def _aviso_de_la_publicadora(self, cuenta_id: int, mostrado: Receptor | None) -> dict | None:
        """El aviso vigente de la PC que publica cuando la web muestra a otra PC: así el resultado de una emisora creada
        desde la web le llega a quien la pidió aunque esté viendo a la notebook. Con la que publica a la vista, el aviso ya
        va en su `radio`."""
        publicadora = self._receptores.publicadora(cuenta_id)
        if publicadora is None or publicadora is mostrado:
            return None
        aviso = publicadora.aviso_vigente()
        return None if aviso is None else {"pc": publicadora.pc.id, "aviso": aviso}

    async def _orden(self, request: web.Request, tipo: str, **campos) -> web.Response:
        receptor = self._receptor(request)
        if isinstance(receptor, web.Response):
            return receptor
        if receptor is None:
            return _error(503, _FUERA_DE_LINEA)
        status, cuerpo = await receptor.orden(tipo, **campos)
        return web.json_response(cuerpo, status=status)

    async def sintonizar(self, request: web.Request) -> web.Response:
        cuerpo, error = await _json(request)
        if error is not None:
            return error
        estacion = cuerpo.get("estacion")
        if not isinstance(estacion, str) or not estacion.strip():
            return _error(400, "falta la emisora")
        propia = request[CUENTA]
        usuario = cuerpo.get("usuario", propia.usuario)
        if not isinstance(usuario, str) or not usuario:
            return _error(400, "usuario: el de la cadena donde está la emisora")
        if usuario != propia.usuario:        # las propias las conoce la PC (también las que no publica): ella contesta
            dueno = self._cuentas.por_usuario(usuario)
            if dueno is None:
                return _error(404, "ese usuario no existe")
            if estacion not in self._cadenas.nombres_de(dueno.id):
                return _error(404, "esa emisora no existe")
        return await self._orden(request, "sintonizar", usuario=usuario, estacion=estacion)

    # --- crear emisoras ---

    async def origenes(self, request: web.Request) -> web.Response:
        """Qué carpetas y voces ofrece la PC que publica de la cuenta (lo último que dijo, sin rutas)."""
        publicadora = self._receptores.publicadora(request[CUENTA].id)
        if publicadora is None:
            return _error(503, _SIN_PUBLICADORA)
        return web.json_response(publicadora.origenes or {"carpetas": [], "voces": []},
                                 headers={"Cache-Control": "no-store"})

    async def crear_emisora(self, request: web.Request) -> web.Response:
        """Le manda `crear_emisora` a la PC que publica de la cuenta (no al receptor elegido). El cuerpo se valida acá
        (forma y largo, como la PC) y lo que se manda es lo validado, nunca el texto recibido: el link de la playlist
        sale como id de 22 caracteres. 10 por hora y por cuenta."""
        cuerpo, error = await _json(request)
        if error is not None:
            return error
        campos, motivo = emisoras_nuevas.pedido_de_creacion(cuerpo)
        if campos is None:
            return _error(400, motivo)
        cuenta = request[CUENTA]
        publicadora = self._receptores.publicadora(cuenta.id)
        if publicadora is None:
            return _error(503, _SIN_PUBLICADORA)
        if not self._creadas.disponible(cuenta.id):
            return _error(429, emisoras_nuevas.TOPE)
        self._creadas.contar(cuenta.id)
        _log.info("%s pidió crear la emisora «%s» desde la web", cuenta.usuario, campos["nombre"])
        status, respuesta = await publicadora.orden("crear_emisora", **campos)
        return web.json_response(respuesta, status=status)

    # --- audio directo por WebRTC ---

    async def webrtc_ice(self, request: web.Request) -> web.Response:
        """Los `iceServers` para armar la conexión: STUN y, si el sitio tiene la clave de Cloudflare, TURN con credenciales
        de 1 h. Nunca se guardan en el navegador."""
        return web.json_response({"iceServers": await request.app[TURN].ice_servers(request[CUENTA].id)},
                                 headers={"Cache-Control": "no-store"})

    async def webrtc(self, request: web.Request) -> web.Response:
        """Le pasa la oferta de la web al receptor elegido (o al de `?pc=`) como la orden `webrtc` y devuelve su respuesta
        `{ok, sdp}`. El sitio solo señaliza: el audio va directo de la PC al navegador. El SDP (de texto, hasta 16 KB) se
        valida acá y otra vez en la PC, y no se loguea (trae direcciones IP). 10 ofertas por minuto y por cuenta."""
        cuerpo, error = await _json(request, _MAX_CUERPO_WEBRTC)
        if error is not None:
            return error
        sdp = cuerpo.get("sdp")
        if not isinstance(sdp, str) or not sdp.startswith("v=0"):
            return _error(400, "sdp: el texto de la oferta")
        if not emisoras_nuevas.sdp_valido(sdp):
            return _error(413, "la oferta es demasiado grande")
        receptor = self._receptor(request)
        if isinstance(receptor, web.Response):
            return receptor
        if receptor is None:
            return _error(503, _FUERA_DE_LINEA)
        cuenta = request[CUENTA]
        if not self._ofertas.disponible(cuenta.id):
            return _error(429, _DEMASIADAS_OFERTAS)
        self._ofertas.contar(cuenta.id)
        status, respuesta = await receptor.orden("webrtc", sdp=sdp, ice_servers=await request.app[TURN].ice_servers(cuenta.id))
        return web.json_response(respuesta, status=status)

    # --- cadenas y presencia ---

    async def cadenas(self, request: web.Request) -> web.Response:
        """Las cadenas de todos (la de la sesión primero) con el logo de cada emisora y quién la escucha, sin contar a
        quien pregunta."""
        propia = request[CUENTA]
        oyentes: dict[tuple[str, str], list[dict]] = {}
        for e in self._escuchando_sin(propia):
            s = e["sintonia"]
            oyentes.setdefault((s["usuario"], s["emisora"]), []).append({"usuario": e["usuario"], "nombre": e["nombre"]})
        cadenas = []
        for c in sorted(directorio(self._cuentas, self._cadenas), key=lambda c: c["usuario"] != propia.usuario):
            emisoras = []
            for e in c["emisoras"]:
                icono = None
                if e["icono"] is not None:
                    icono = (f"/api/icono/{urllib.parse.quote(c['usuario'], safe='')}/"
                             f"{urllib.parse.quote(e['nombre'], safe='')}?v={urllib.parse.quote(e['icono'], safe='')}")
                emisoras.append({"nombre": e["nombre"], "icono": icono, "tipo": e["tipo"],
                                 "oyentes": oyentes.get((c["usuario"], e["nombre"]), [])})
            cadenas.append({"usuario": c["usuario"], "nombre": c["nombre"], "emisoras": emisoras})
        return self._con_etag(request, {"cadenas": cadenas})

    def _escuchando_sin(self, cuenta: Cuenta) -> list[dict]:
        return [e for e in escuchando(self._cuentas, self._cadenas, self._receptores) if e["usuario"] != cuenta.usuario]

    async def presencia(self, request: web.Request) -> web.Response:
        """Quién escucha qué (sin quien pregunta). Con ETag: la web pregunta seguido y casi siempre no cambió nada."""
        return self._con_etag(request, {"escuchando": self._escuchando_sin(request[CUENTA])})

    @staticmethod
    def _con_etag(request: web.Request, datos: dict) -> web.Response:
        """El JSON con su ETag (16 hex del SHA-256 del cuerpo); con `If-None-Match` igual, 304 sin cuerpo."""
        cuerpo = json.dumps(datos, ensure_ascii=False).encode()
        etag = '"' + hashlib.sha256(cuerpo).hexdigest()[:16] + '"'
        encabezados = {"ETag": etag, "Cache-Control": "no-cache"}
        conocidos = [v.strip().removeprefix("W/") for v in request.headers.get("If-None-Match", "").split(",")]
        if etag in conocidos:
            return web.Response(status=304, headers=encabezados)
        return web.Response(body=cuerpo, content_type="application/json", headers=encabezados)

    async def siguiente(self, request: web.Request) -> web.Response:
        _, error = await _json(request)
        return error or await self._orden(request, "siguiente")

    async def anterior(self, request: web.Request) -> web.Response:
        _, error = await _json(request)
        return error or await self._orden(request, "anterior")

    async def saltar(self, request: web.Request) -> web.Response:
        _, error = await _json(request)
        return error or await self._orden(request, "saltar")

    # --- logos ---

    async def icono(self, request: web.Request) -> web.Response:
        """`/api/icono/<usuario>/<emisora>`: la emisora viene url-encoded y puede tener `/` y `?` codificados, así que
        se parte la ruta cruda antes de decodificar."""
        crudo = request.raw_path.split("?", 1)[0][len("/api/icono/"):]
        usuario, barra, nombre = crudo.partition("/")
        cuenta = self._cuentas.por_usuario(urllib.parse.unquote(usuario)) if barra and nombre else None
        logo = self._cadenas.icono(cuenta.id, urllib.parse.unquote(nombre)) if cuenta is not None else None
        if logo is None:
            return _error(404, "no hay logo para esa emisora")
        version, tipo, datos = logo
        cache = ("private, max-age=31536000, immutable" if version and request.query.get("v") == version
                 else "no-cache")
        return web.Response(body=datos, content_type=tipo, headers={"Cache-Control": cache})

    # --- audio ---

    async def escuchar(self, request: web.Request) -> web.StreamResponse:
        try:
            kbps = int(request.query.get("calidad", "96"))
        except ValueError:
            kbps = 0
        if kbps not in CALIDADES:
            return _error(400, f"calidad: una de {list(CALIDADES)}")
        if self._trafico.cortado():
            return _error(503, "se terminó el audio de este mes")
        receptor = self._receptor(request)
        if isinstance(receptor, web.Response):
            return receptor
        if receptor is None:
            return _error(503, _FUERA_DE_LINEA)
        encabezados = {"Content-Type": "audio/mpeg", "Cache-Control": "no-store"}
        if request.method == "HEAD":               # reproductores que prueban la URL: ni oyente ni audio
            return web.Response(headers=encabezados)
        respuesta = web.StreamResponse(headers=encabezados)
        await respuesta.prepare(request)
        sock = request.transport.get_extra_info("socket") if request.transport else None
        if sock is not None:
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, _SNDBUF_OYENTE)
            except OSError:
                pass
        oyentes = receptor.oyentes
        oyente = oyentes.agregar(kbps, request[CUENTA].id)
        loop = asyncio.get_running_loop()
        ultimo_audio = loop.time()
        try:
            while not oyente.cerrado:
                if request.transport is None or request.transport.is_closing():
                    break                                   # el oyente se fue
                if self._trafico.cortado():
                    _log.info("oyente de %d kbps: se terminó el tráfico del mes, se corta", kbps)
                    break
                datos = await oyente.tomar(0.5)
                if datos is None:
                    if loop.time() - ultimo_audio >= self._a.sin_audio:
                        _log.info("oyente de %d kbps sin audio de la PC: se corta", kbps)
                        break
                    continue
                if not datos:
                    break
                ultimo_audio = loop.time()
                self._trafico.sumar(len(datos))           # antes de escribir: lo que sale se cuenta aunque se corte
                try:
                    await asyncio.wait_for(respuesta.write(datos), self._a.trabado)
                except TimeoutError:
                    _log.info("oyente de %d kbps trabado: se corta", kbps)
                    if request.transport is not None:
                        request.transport.abort()
                    break
        except (ConnectionError, RuntimeError):
            pass                                            # el oyente cortó en medio de una escritura
        finally:
            oyentes.quitar(oyente)
            oyente.cerrar()
        return respuesta

    # --- administración ---

    async def admin_cuentas(self, request: web.Request) -> web.Response:
        cuentas = sorted(self._cuentas.todas(), key=lambda c: c.usuario)
        return web.json_response([{"usuario": c.usuario, "nombre": c.nombre,
                                   "pcs": [_pc_json(p) for p in self._cuentas.pcs_de(c.id)]} for c in cuentas])

    def _cuenta_de_ruta(self, request: web.Request) -> Cuenta | None:
        return self._cuentas.por_usuario(request.match_info["usuario"])

    async def admin_borrar(self, request: web.Request) -> web.Response:
        cuenta = self._cuenta_de_ruta(request)
        if cuenta is None:
            return _error(404, "ese usuario no existe")
        await self._borrar_cuenta(cuenta.id)
        return web.Response(status=204)

    async def admin_link_pc(self, request: web.Request) -> web.Response:
        cuenta = self._cuenta_de_ruta(request)
        if cuenta is None:
            return _error(404, "ese usuario no existe")
        return await self._link_pc(request, cuenta.id)

    async def admin_reanudar_piezas(self, request: web.Request) -> web.Response:
        """Levanta un corte manual de las piezas. Un corte por tope del plan (mes o día) no se levanta a mano: la
        respuesta trae el motivo que sigue vigente, si lo hay."""
        if self._piezas is None:
            return _error(404, "este sitio no tiene piezas")
        self._piezas.reanudar()
        _log.warning("administración: se reanudaron las piezas")
        return web.json_response({"cortado": self._piezas.motivo_del_corte()})
