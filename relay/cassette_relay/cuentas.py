"""Cuentas del sitio central: registro con el código del grupo, PCs con token, links de un solo uso y sesiones
por cookie firmada.

El almacén guarda todo; acá se mantiene una copia en memoria de cuentas y PCs (con la huella de su token) para
que reconocer un token o una cookie, que pasa en cada pedido, no toque la base. Del token de la PC y de los links
el sitio guarda solo la huella (SHA-256): son al azar y de 192 bits o más, así que no hace falta nada más lento.
"""
import asyncio
import dataclasses
import hashlib
import hmac
import logging
import re
import secrets
import time
from collections.abc import Callable
from typing import Literal

from .almacen import Almacen, Cuenta, Pc
from .config import Ajustes
from .intentos import Intentos

_log = logging.getLogger("cassette_relay.cuentas")

DURACION_SESION = 180 * 24 * 3600
RESERVADOS = {"api", "casa", "admin", "web", "entrar", "asociar", "salud", "favicon.ico", "manifest.webmanifest",
              "sw.js", "invitado"}
_USUARIO = re.compile(r"[a-z0-9](?:[a-z0-9-]{1,30}[a-z0-9])")
_MAX_NOMBRE = 60
_MAX_DIGITOS = 12


class ErrorCuenta(Exception):
    def __init__(self, status: int, texto: str):
        super().__init__(texto)
        self.status = status
        self.texto = texto


def _bytes(texto: str) -> bytes:
    """UTF-8 que acepta surrogates sueltos (bytes que no son UTF-8 en un encabezado, o `\\ud800` en un JSON): sin
    esto, una cookie o un token con basura daría un error 500."""
    return texto.encode("utf-8", "surrogatepass")


def _huella(token: str) -> str:
    return hashlib.sha256(_bytes(token)).hexdigest()


def usuario_valido(texto: str) -> bool:
    """3 a 32 caracteres (minúsculas, dígitos y guiones, sin guion al principio ni al final) y no reservado."""
    return isinstance(texto, str) and _USUARIO.fullmatch(texto) is not None and texto not in RESERVADOS


def _nombre(valor: object, que: str) -> str:
    texto = valor.strip() if isinstance(valor, str) else ""
    if not 1 <= len(texto) <= _MAX_NOMBRE:
        raise ErrorCuenta(400, f"{que} tiene que tener entre 1 y {_MAX_NOMBRE} caracteres")
    return texto


class Cuentas:
    def __init__(self, almacen: Almacen, ajustes: Ajustes, reloj: Callable[[], float] = time.time):
        self._almacen = almacen
        self._ajustes = ajustes
        self._reloj = reloj
        self.intentos = Intentos(reloj)          # compartido con la administración (mismo límite para todo)
        self._cuentas: dict[int, Cuenta] = {}
        self._por_usuario: dict[str, int] = {}
        self._pcs: dict[int, Pc] = {}
        self._por_huella: dict[str, int] = {}    # huella del token → id de la PC
        self._huellas: dict[int, str] = {}       # id de la PC → huella
        self._llave = b""
        self._cerradas: dict[str, float] = {}    # huella del cuerpo de una cookie cerrada con «Salir» → vence
        self._bajas: list[Callable[[set[int]], None]] = []
        self._publicas: list[Callable[[Pc], None]] = []
        self._conectada: Callable[[int], float | None] = lambda pc_id: None
        self._publica_en_camino: set[int] = set()   # cuentas con una PC que publica guardándose ahora

    async def cargar(self) -> None:
        """Trae del almacén cuentas, PCs con su huella y la llave de las sesiones."""
        cuentas = await self._almacen.cuentas()
        pcs = await self._almacen.pcs()
        self._llave = await self._almacen.llave_sesiones()
        self._cerradas = await self._almacen.sesiones_cerradas(self._reloj())     # trae solo las que no vencieron
        self._cuentas = {c.id: c for c in cuentas}
        self._por_usuario = {c.usuario: c.id for c in cuentas}
        self._pcs = {}
        self._por_huella = {}
        self._huellas = {}
        for pc, huella in pcs:
            self._guardar_pc(pc, huella)

    def _guardar_pc(self, pc: Pc, huella: str) -> None:
        self._pcs[pc.id] = pc
        self._por_huella[huella] = pc.id
        self._huellas[pc.id] = huella

    def _soltar_pc(self, pc_id: int) -> None:
        self._pcs.pop(pc_id, None)
        huella = self._huellas.pop(pc_id, None)
        if huella is not None:
            self._por_huella.pop(huella, None)

    # --- registro y PCs ---

    async def registrar(self, codigo: str, usuario: str, nombre: str, nombre_pc: str) -> tuple[Cuenta, Pc, str]:
        """Cuenta nueva con su primera PC (pública). Devuelve el token de la PC: es la única vez que existe."""
        if self.intentos.bloqueado():
            raise ErrorCuenta(429, "demasiados intentos, esperá un rato")
        if not isinstance(codigo, str) or not codigo or not hmac.compare_digest(
                _bytes(codigo), _bytes(self._ajustes.codigo_grupo)):
            self.intentos.fallo()
            raise ErrorCuenta(401, "código del grupo incorrecto")
        if not usuario_valido(usuario):
            raise ErrorCuenta(400, "usuario inválido o reservado (3 a 32 letras minúsculas, números o guiones)")
        nombre = _nombre(nombre, "el nombre")
        nombre_pc = _nombre(nombre_pc, "el nombre de la PC")
        cuenta = await self._almacen.crear_cuenta(usuario, nombre)
        if cuenta is None:
            raise ErrorCuenta(409, "ese usuario ya existe")
        self._cuentas[cuenta.id] = cuenta          # antes de la PC: `_nueva_pc` comprueba que la cuenta siga viva
        self._por_usuario[cuenta.usuario] = cuenta.id
        try:
            pc, token = await self._nueva_pc(cuenta, nombre_pc, publica=True)
        except BaseException:
            self._cuentas.pop(cuenta.id, None)
            self._por_usuario.pop(cuenta.usuario, None)
            await self._almacen.borrar_cuenta(cuenta.id)       # que no quede una cuenta sin PC
            raise
        return cuenta, pc, token

    async def _nueva_pc(self, cuenta: Cuenta, nombre_pc: str, publica: bool) -> tuple[Pc, str]:
        token = secrets.token_urlsafe(32)
        huella = _huella(token)
        try:
            pc = await self._almacen.agregar_pc(cuenta.id, nombre_pc, huella, publica)
        except Exception:
            if cuenta.id in self._cuentas:
                raise
            raise ErrorCuenta(401, "la cuenta ya no existe") from None     # la borraron mientras tanto
        if cuenta.id not in self._cuentas:
            # `borrar` corrió mientras se guardaba la PC y ya no la va a ver: no se cachea ni queda en el almacén
            await self._almacen.borrar_pc(pc.id)
            raise ErrorCuenta(401, "la cuenta ya no existe")
        self._guardar_pc(pc, huella)
        return pc, token

    async def link(self, tipo: Literal["web", "pc"], cuenta_id: int) -> str:
        """Un link de un solo uso para la cuenta (`web` entra desde otro navegador, `pc` asocia otra PC)."""
        if cuenta_id not in self._cuentas:
            raise ErrorCuenta(404, "la cuenta no existe")
        token = secrets.token_urlsafe(24)
        await self._almacen.guardar_link(_huella(token), tipo, cuenta_id, self._reloj() + self._ajustes.vence_link)
        return token

    async def _gastar_link(self, token_link: str, tipo: str) -> Cuenta | None:
        """La cuenta del link (que queda gastado) o None; cada link que no sirve cuenta como fallo."""
        cuenta_id = None
        if isinstance(token_link, str) and token_link:
            cuenta_id = await self._almacen.usar_link(_huella(token_link), tipo, self._reloj())
        cuenta = self._cuentas.get(cuenta_id) if cuenta_id is not None else None
        if cuenta is None:
            self.intentos.fallo()
        return cuenta

    async def asociar(self, token_link: str, nombre_pc: str) -> tuple[Cuenta, Pc, str]:
        """Agrega una PC a la cuenta del link, que se gasta. Es receptor, salvo que la cuenta ya no tenga ninguna PC que
        publique (se perdió o se desasoció): entonces publica ella, para que la cadena no quede congelada."""
        if self.intentos.bloqueado():
            raise ErrorCuenta(429, "demasiados intentos, esperá un rato")
        nombre_pc = _nombre(nombre_pc, "el nombre de la PC")       # antes de gastar el link
        cuenta = await self._gastar_link(token_link, "pc")
        if cuenta is None:
            raise ErrorCuenta(401, "el link no vale o ya venció")
        # se decide y se reserva sin ningún await en el medio: dos asociaciones a la vez no pueden publicar las dos
        publica = cuenta.id not in self._publica_en_camino and not any(p.publica for p in self.pcs_de(cuenta.id))
        if publica:
            self._publica_en_camino.add(cuenta.id)
        try:
            pc, token = await self._nueva_pc(cuenta, nombre_pc, publica=publica)
        finally:
            if publica:
                self._publica_en_camino.discard(cuenta.id)
        return cuenta, pc, token

    async def entrar(self, token_link: str) -> Cuenta | None:
        """La cuenta de un link `web` (que se gasta). Con el límite de intentos activo da None aunque sea correcto:
        quien llama puede mirar `intentos.bloqueado()` para avisar con un 429."""
        if self.intentos.bloqueado():
            return None
        return await self._gastar_link(token_link, "web")

    # --- consultas en memoria ---

    def pc_de_token(self, token: str | None) -> Pc | None:
        if not isinstance(token, str) or not token:
            return None
        huella = _huella(token)
        pc_id = self._por_huella.get(huella)       # la clave es un hash de 256 bits al azar: el tiempo no revela nada
        if pc_id is None or not hmac.compare_digest(huella.encode(), self._huellas[pc_id].encode()):
            return None
        return self._pcs.get(pc_id)

    def cuenta(self, cuenta_id: int) -> Cuenta | None:
        return self._cuentas.get(cuenta_id)

    def todas(self) -> list[Cuenta]:
        return list(self._cuentas.values())

    def por_usuario(self, usuario: str) -> Cuenta | None:
        cuenta_id = self._por_usuario.get(usuario)
        return self._cuentas.get(cuenta_id) if cuenta_id is not None else None

    def pcs_de(self, cuenta_id: int) -> list[Pc]:
        return [pc for pc in self._pcs.values() if pc.cuenta_id == cuenta_id]

    # --- sesiones ---

    def firma(self, texto: str) -> str:
        """La firma (HMAC con la llave del sitio) de un texto: la usan las cookies de sesión y las de invitado."""
        return hmac.new(self._llave, texto.encode(), hashlib.sha256).hexdigest()

    def sesion(self, cuenta: Cuenta) -> str:
        """Cookie firmada `id.emitida.vence.firma`. Si se cerraron las sesiones en este mismo segundo, la nueva
        se emite desde el segundo siguiente para que valga."""
        vigente = self._cuentas.get(cuenta.id, cuenta)
        emitida = max(int(self._reloj()), vigente.sesiones_desde)
        cuerpo = f"{cuenta.id}.{emitida}.{emitida + DURACION_SESION}"
        return f"{cuerpo}.{self.firma(cuerpo)}"

    def _leer_sesion(self, valor: str | None) -> tuple[Cuenta, str, int] | None:
        """(cuenta, cuerpo firmado, vence) de una cookie con forma, firma y vencimiento válidos y de una cuenta que
        existe, sin mirar los cierres."""
        if not isinstance(valor, str) or not valor:
            return None
        partes = valor.split(".")
        if len(partes) != 4:
            return None
        ident, emitida, vence, firma = partes
        for numero in (ident, emitida, vence):
            if not numero.isascii() or not numero.isdigit() or len(numero) > _MAX_DIGITOS:
                return None
        cuerpo = f"{int(ident)}.{int(emitida)}.{int(vence)}"
        if cuerpo != f"{ident}.{emitida}.{vence}":       # sin ceros de más: una sola forma por cookie
            return None
        if not hmac.compare_digest(_bytes(firma), self.firma(cuerpo).encode()) or int(vence) <= self._reloj():
            return None
        cuenta = self._cuentas.get(int(ident))
        if cuenta is None or int(emitida) < cuenta.sesiones_desde:
            return None
        return cuenta, cuerpo, int(vence)

    def cuenta_de_sesion(self, valor: str | None) -> Cuenta | None:
        """La cuenta de una cookie válida: firma, vencimiento, que no sea anterior al último cierre de sesiones ni
        que se haya cerrado con «Salir»."""
        sesion = self._leer_sesion(valor)
        if sesion is None or _huella(sesion[1]) in self._cerradas:
            return None
        return sesion[0]

    async def cerrar_sesion(self, valor: str | None) -> bool:
        """Anula esa cookie sola, sin tocar las demás de la cuenta (es lo que hace «Salir»). False, sin hacer nada,
        si no es una sesión válida. Se anota la huella del cuerpo firmado (`id.emitida.vence`) hasta que la cookie
        vence; el formato de la cookie no cambia, así las abiertas siguen valiendo. Dos sesiones de la misma cuenta
        emitidas en el mismo segundo tienen el mismo cuerpo: salir de una anula la otra (el lado seguro)."""
        sesion = self._leer_sesion(valor)
        if sesion is None or _huella(sesion[1]) in self._cerradas:
            return False
        _, cuerpo, vence = sesion
        huella = _huella(cuerpo)
        self._cerradas[huella] = float(vence)       # sin ningún await antes: desde ya no vale
        ahora = self._reloj()
        self._cerradas = {h: v for h, v in self._cerradas.items() if v > ahora}
        try:
            # protegido: si cancelan el pedido, el almacén igual termina de anotar el cierre
            await asyncio.shield(self._anotar_cierre(huella, float(vence), ahora))
        except Exception:
            # quien sale no tiene por qué recibir un error: en memoria ya no vale (hasta que reinicie el sitio)
            _log.exception("no se pudo guardar el cierre de una sesión")
        return True

    async def _anotar_cierre(self, huella: str, vence: float, ahora: float) -> None:
        await self._almacen.cerrar_sesion(huella, vence)
        await self._almacen.sesiones_cerradas(ahora)    # de paso borra las que ya vencieron

    async def cerrar_sesiones(self, cuenta_id: int) -> None:
        """Invalida todas las cookies emitidas hasta ahora. Se guarda el segundo siguiente: una cookie emitida en
        este mismo segundo (`emitida` es entera) también tiene que dejar de valer."""
        cuenta = self._cuentas.get(cuenta_id)
        if cuenta is None:
            return
        desde = int(self._reloj()) + 1
        await self._almacen.cerrar_sesiones(cuenta_id, desde)
        vigente = self._cuentas.get(cuenta_id)       # la pudieron borrar mientras se guardaba: no se la revive
        if vigente is not None:
            self._cuentas[cuenta_id] = dataclasses.replace(vigente, sesiones_desde=max(vigente.sesiones_desde, desde))

    # --- bajas ---

    def escuchar_bajas(self, funcion: Callable[[set[int]], None]) -> None:
        """`funcion(ids)` se llama con los ids de las PC que dejaron de valer (para cortarles la conexión)."""
        self._bajas.append(funcion)

    def _avisar(self, ids: set[int]) -> None:
        if not ids:
            return
        for funcion in self._bajas:
            try:
                funcion(set(ids))
            except Exception:
                _log.exception("falló un aviso de baja de PCs")

    async def borrar(self, cuenta_id: int) -> None:
        """Borra la cuenta con todo lo suyo: sus tokens y cookies dejan de valer ya."""
        # Primero se saca todo de la memoria (sin ningún await en el medio): desde ya no valen sus tokens ni cookies, y
        # una PC que se esté guardando en este momento ve que la cuenta no está y se descarta sola (`_nueva_pc`).
        cuenta = self._cuentas.pop(cuenta_id, None)
        if cuenta is not None:
            self._por_usuario.pop(cuenta.usuario, None)
        quitadas = [(pc, self._huellas[pc.id]) for pc in self.pcs_de(cuenta_id)]
        for pc, _ in quitadas:
            self._soltar_pc(pc.id)
        try:
            await self._almacen.borrar_cuenta(cuenta_id)
        except BaseException:
            if cuenta is not None:                  # el almacén sigue teniéndola: la memoria tiene que coincidir
                self._cuentas[cuenta_id] = cuenta
                self._por_usuario[cuenta.usuario] = cuenta_id
            for pc, huella in quitadas:
                self._guardar_pc(pc, huella)
            raise
        self._avisar({pc.id for pc, _ in quitadas})

    async def borrar_pc(self, pc_id: int) -> None:
        """Desasocia la PC. Si era la que publica y la cuenta tiene otras, publica una de ellas (la que se conectó por
        última vez; si no se sabe, la última que se sumó): una PC reinstalada que se asoció antes de desvincular la
        vieja no tiene que esperar a otra asociación para publicar."""
        await self._almacen.borrar_pc(pc_id)
        pc = self._pcs.get(pc_id)          # después del await: otra baja pudo pasarle la publicación mientras tanto
        self._soltar_pc(pc_id)
        if pc is None:
            return
        self._avisar({pc_id})
        if pc.publica:
            await self._pasar_publicacion(pc.cuenta_id)

    async def _pasar_publicacion(self, cuenta_id: int) -> None:
        while cuenta_id not in self._publica_en_camino:     # con una asociación que ya va a publicar, no hace falta
            restantes = self.pcs_de(cuenta_id)
            if not restantes or any(p.publica for p in restantes):
                return

            def orden(p: Pc) -> tuple:
                conectada = self._conectada(p.id)
                return conectada is not None, conectada or 0.0, p.id      # los ids crecen: la última que se sumó
            heredera = max(restantes, key=orden)
            # se reserva sin ningún await en el medio, como en `asociar`
            self._publica_en_camino.add(cuenta_id)
            try:
                await self._almacen.poner_publica(heredera.id, True)
            except Exception:
                _log.exception("no se pudo pasar la publicación a la PC %d; publica la próxima que se asocie",
                               heredera.id)
                return
            finally:
                self._publica_en_camino.discard(cuenta_id)
            if heredera.id in self._pcs:
                ahora = dataclasses.replace(heredera, publica=True)
                self._pcs[heredera.id] = ahora
                _log.info("la PC %d pasa a publicar la cadena de la cuenta %d", ahora.id, cuenta_id)
                self._avisar_publica(ahora)
                return
            # la desasociaron mientras se guardaba: se elige otra

    # --- publicación ---

    def escuchar_publica(self, funcion: Callable[[Pc], None]) -> None:
        """`funcion(pc)` se llama con la PC que pasó a publicar (para que se entere por su próxima bienvenida)."""
        self._publicas.append(funcion)

    def consultar_conexiones(self, funcion: Callable[[int], float | None]) -> None:
        """`funcion(pc_id)`: cuándo se conectó por última vez esa PC (cualquier reloj que crezca), o None si no se sabe.
        Sirve para elegir a quién pasarle la publicación."""
        self._conectada = funcion

    def _avisar_publica(self, pc: Pc) -> None:
        for funcion in self._publicas:
            try:
                funcion(pc)
            except Exception:
                _log.exception("falló un aviso de PC que pasa a publicar")
