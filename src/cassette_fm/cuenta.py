"""La cuenta de esta PC en el sitio central: registrarse, sumarse con un link, pedir el link para la web y administrar.

Los archivos son `cuenta.json` (sitio, usuario, número de PC: nada secreto) y `cuenta.token` (la clave de esta PC, modo
600). La clave y el código del grupo no se imprimen, no se loguean ni van en la línea de comandos ni en la URL: viajan en
el cuerpo del pedido o en `Authorization: Bearer`. Los pedidos pasan por `pedir` (por defecto un abridor que no sigue redirecciones) para probarlos
sin red."""
import http.client
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from cassette_fm.config import Rutas

_HOSTS_LOCALES = ("127.0.0.1", "localhost", "::1")
_TIMEOUT = 15.0
_LINK_PC = re.compile(r"^/asociar/([A-Za-z0-9_-]+)$")


class _SinRedireccion(urllib.request.HTTPRedirectHandler):
    """Una redirección no se sigue: `urllib` reenvía `Authorization` al nuevo destino (otro host, o http en claro) y
    se filtraría la clave de la PC o la de administración. Sin seguirla, el 3xx llega como `HTTPError`."""

    def redirect_request(self, *args, **kwargs):
        return None


_abrir = urllib.request.build_opener(_SinRedireccion).open


class ErrorCuenta(Exception):
    """Un problema con la cuenta, con un mensaje para el usuario (nunca lleva la clave). `status` es el HTTP del sitio."""

    def __init__(self, mensaje: str, status: int | None = None):
        super().__init__(mensaje)
        self.status = status


@dataclass(frozen=True)
class CuentaLocal:
    sitio: str        # https://host[:puerto] (http:// solo contra esta misma PC)
    usuario: str
    pc: int           # el número de esta PC en el sitio (0 si no se pudo averiguar)
    publica: bool     # si esta PC es la que publica las emisoras de Spotify de la cuenta


def normalizar_sitio(texto: str) -> str:
    """`https://host[:puerto]`; sin esquema se toma https. `http://` solo contra localhost: la clave no viaja en claro."""
    error = ErrorCuenta("el sitio tiene que ser https://host[:puerto] (sin ruta, consulta ni usuario; "
                        "http:// solo contra localhost)")
    texto = texto.strip() if isinstance(texto, str) else ""
    if not texto:
        raise error
    try:
        partes = urllib.parse.urlsplit(texto if "://" in texto else f"https://{texto}")
        partes.port
    except ValueError:
        raise error from None
    if (partes.scheme not in ("https", "http") or not partes.hostname or partes.path not in ("", "/")
            or partes.query or partes.fragment or partes.username or partes.password):
        raise error
    if partes.scheme == "http" and partes.hostname not in _HOSTS_LOCALES:
        raise error
    return f"{partes.scheme}://{partes.netloc}"


def url_puente(sitio: str) -> str:
    """Adónde se conecta el puente: el mismo sitio por WebSocket (https → wss, http → ws)."""
    return ("wss" if sitio.startswith("https://") else "ws") + sitio[sitio.index("://"):]


def _separar_link(link: str) -> tuple[str, str]:
    """(sitio, token) de un link `https://host/asociar/<token>`."""
    error = ErrorCuenta("el link no es válido: tiene que ser https://sitio/asociar/… (el que da la web o el administrador)")
    try:
        partes = urllib.parse.urlsplit(link.strip() if isinstance(link, str) else "")
        coincide = _LINK_PC.match(partes.path)
        if not coincide or partes.query or partes.fragment or not partes.scheme or not partes.netloc:
            raise error
        return normalizar_sitio(f"{partes.scheme}://{partes.netloc}"), coincide.group(1)
    except (ValueError, ErrorCuenta):
        raise error from None


def _llamar(pedir: Callable, metodo: str, sitio: str, ruta: str, cuerpo: dict | None = None, token: str | None = None):
    """Un pedido JSON al sitio. Devuelve el JSON de la respuesta (None si no trae cuerpo); los errores, como ErrorCuenta."""
    cabeceras = {"Content-Type": "application/json"}
    if token:
        cabeceras["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"{sitio}{ruta}", method=metodo, headers=cabeceras,
                                 data=json.dumps(cuerpo).encode() if cuerpo is not None else None)
    try:
        with pedir(req, timeout=_TIMEOUT) as r:
            crudo = r.read()
    except urllib.error.HTTPError as e:
        if 300 <= e.code < 400:
            raise ErrorCuenta("el sitio respondió con una redirección; revisá la dirección (tiene que ser la de tu "
                              "sitio, con https://)", e.code) from None
        try:
            mensaje = json.loads(e.read())["error"]
            if not isinstance(mensaje, str):
                raise ValueError
        except (ValueError, KeyError, TypeError, OSError):
            mensaje = f"el sitio respondió con el error {e.code}"
        raise ErrorCuenta(mensaje, e.code) from None
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        # HTTPException: la respuesta se cortó o vino rota (un IncompleteRead, aunque el sitio haya hecho el pedido); sin
        # su texto, que puede traer un pedazo de la respuesta (la clave)
        motivo = (e.reason if isinstance(e, urllib.error.URLError)
                  else type(e).__name__ if isinstance(e, http.client.HTTPException) else e)
        raise ErrorCuenta(f"no se pudo hablar con el sitio {sitio} ({motivo})") from None
    if not crudo:
        return None
    try:
        return json.loads(crudo)
    except ValueError:
        raise ErrorCuenta("el sitio contestó algo que no se entiende") from None


def _escribir(ruta: Path, texto: str) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_name(ruta.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(texto)
    os.replace(tmp, ruta)


def _guardar(rutas: Rutas, cuenta: CuentaLocal, token: str) -> None:
    _escribir(rutas.cuenta_token, token + "\n")          # primero la clave: `cuenta.json` es lo que marca que hay cuenta
    _escribir(rutas.cuenta, json.dumps(asdict(cuenta), ensure_ascii=False) + "\n")


def leer(rutas: Rutas) -> tuple[CuentaLocal, str] | None:
    """La cuenta de esta PC y su clave, o None si no está registrada."""
    try:
        crudo = rutas.cuenta.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    roto = ErrorCuenta(f"{rutas.cuenta} o {rutas.cuenta_token.name} están rotos: borralos y registrá la PC de nuevo "
                       f"con `cassette registrar`")
    try:
        datos = json.loads(crudo)
        cuenta = CuentaLocal(sitio=normalizar_sitio(datos["sitio"]), usuario=datos["usuario"], pc=datos["pc"],
                             publica=datos["publica"])
        token = rutas.cuenta_token.read_text().strip()
    except (OSError, ValueError, KeyError, TypeError, ErrorCuenta):
        raise roto from None
    if (not isinstance(cuenta.usuario, str) or isinstance(cuenta.pc, bool) or not isinstance(cuenta.pc, int)
            or not isinstance(cuenta.publica, bool) or not token):
        raise roto
    return cuenta, token


def _exigir(rutas: Rutas) -> tuple[CuentaLocal, str]:
    leida = leer(rutas)
    if leida is None:
        raise ErrorCuenta("esta PC no tiene cuenta: registrala con `cassette registrar SITIO` o con "
                          "`cassette registrar --link LINK`")
    return leida


def _numero_de_pc(pedir: Callable, sitio: str, token: str) -> int:
    """El alta no devuelve el número de la PC: se lo pregunta al sitio (0 si no contesta; no es imprescindible)."""
    try:
        pc = _llamar(pedir, "GET", sitio, "/casa/cuenta", token=token)["pc"]
    except (ErrorCuenta, KeyError, TypeError):
        return 0
    return pc if isinstance(pc, int) and not isinstance(pc, bool) else 0


def _alta(rutas: Rutas, sitio: str, respuesta, pedir: Callable, nueva: bool) -> CuentaLocal:
    """Guarda lo que devolvió el sitio. Si no se puede guardar la clave (disco lleno, permisos), el alta ya está hecha en
    el sitio y la clave se perdería: con una cuenta nueva se intenta borrarla; con un link no (la cuenta es de otros
    dispositivos también). En los dos casos el mensaje dice qué hacer."""
    try:
        token, usuario, publica = respuesta["token"], respuesta["usuario"], respuesta["publica"]
        if not (isinstance(token, str) and token and isinstance(usuario, str) and isinstance(publica, bool)):
            raise TypeError
    except (KeyError, TypeError):
        raise ErrorCuenta("el sitio contestó algo que no se entiende") from None
    cuenta = CuentaLocal(sitio=sitio, usuario=usuario, pc=_numero_de_pc(pedir, sitio, token), publica=publica)
    try:
        _guardar(rutas, cuenta, token)
    except OSError as e:
        for ruta in (rutas.cuenta, rutas.cuenta_token):          # lo que haya quedado a medias
            try:
                ruta.unlink(missing_ok=True)
            except OSError:
                pass
        motivo = e.strerror or type(e).__name__
        no_guardo = f"no se pudo guardar la clave en {rutas.cuenta_token} ({motivo})"
        if not nueva:
            raise ErrorCuenta(f"esta PC se asoció a la cuenta «{usuario}» en el sitio, pero {no_guardo}: desvinculala "
                              f"desde la web (Tus PCs → Desasociar), arreglá el problema y pedí un link nuevo") from None
        try:
            _llamar(pedir, "DELETE", sitio, "/casa/cuenta", token=token)
        except ErrorCuenta:
            raise ErrorCuenta(f"la cuenta «{usuario}» se creó en el sitio, pero {no_guardo}: pedile al administrador "
                              f"`cassette admin {sitio} borrar {usuario}` y registrá de nuevo") from None
        raise ErrorCuenta(f"{no_guardo}: la cuenta que se acababa de crear se borró del sitio; arreglá el problema y "
                          f"registrá de nuevo") from None
    return cuenta


def _sin_cuenta_previa(rutas: Rutas) -> None:
    if leer(rutas) is not None:
        raise ErrorCuenta("esta PC ya tiene una cuenta: para registrarla de nuevo, primero `cassette cuenta --borrar`")


def registrar(sitio: str, codigo: str, usuario: str, nombre: str, nombre_pc: str, rutas: Rutas,
              pedir: Callable = _abrir) -> CuentaLocal:
    """Crea una cuenta nueva con el código del grupo; esta PC es la primera (y publica)."""
    sitio = normalizar_sitio(sitio)
    _sin_cuenta_previa(rutas)
    respuesta = _llamar(pedir, "POST", sitio, "/api/registro",
                        {"codigo": codigo, "usuario": usuario, "nombre": nombre, "pc": nombre_pc})
    return _alta(rutas, sitio, respuesta, pedir, nueva=True)


def asociar(link: str, nombre_pc: str, rutas: Rutas, pedir: Callable = _abrir) -> CuentaLocal:
    """Suma esta PC a una cuenta con el link de la web (`https://sitio/asociar/<token>`). El sitio decide si publica."""
    sitio, token_link = _separar_link(link)
    _sin_cuenta_previa(rutas)
    respuesta = _llamar(pedir, "POST", sitio, "/api/asociar", {"link": token_link, "pc": nombre_pc})
    return _alta(rutas, sitio, respuesta, pedir, nueva=False)


def datos(rutas: Rutas, pedir: Callable = _abrir) -> dict:
    """`{usuario, nombre, pc, publica, pcs}` de la cuenta, como lo cuenta el sitio."""
    cuenta, token = _exigir(rutas)
    respuesta = _llamar(pedir, "GET", cuenta.sitio, "/casa/cuenta", token=token)
    if not isinstance(respuesta, dict):
        raise ErrorCuenta("el sitio contestó algo que no se entiende")
    return respuesta


def pedir_link_web(rutas: Rutas, pedir: Callable = _abrir) -> str:
    """El link de un solo uso (vence a los 10 minutos) para entrar a la web: `<sitio>/entrar/<token>`."""
    cuenta, token = _exigir(rutas)
    return _url(_llamar(pedir, "POST", cuenta.sitio, "/casa/link-web", {}, token))


def cerrar_sesiones(rutas: Rutas, pedir: Callable = _abrir) -> None:
    cuenta, token = _exigir(rutas)
    _llamar(pedir, "POST", cuenta.sitio, "/casa/cerrar-sesiones", {}, token)


def borrar(rutas: Rutas, pedir: Callable = _abrir) -> None:
    """Borra la cuenta en el sitio (con todo lo que publicó) y los dos archivos de esta PC. Si el sitio ya no la
    conoce (401: la borraron desde otro lado), igual limpia los archivos; con cualquier otro error, no toca nada."""
    cuenta, token = _exigir(rutas)
    try:
        _llamar(pedir, "DELETE", cuenta.sitio, "/casa/cuenta", token=token)
    except ErrorCuenta as e:
        if e.status != 401:
            raise
    rutas.cuenta.unlink(missing_ok=True)             # primero el que marca que hay cuenta
    rutas.cuenta_token.unlink(missing_ok=True)


def _url(respuesta) -> str:
    try:
        url = respuesta["url"]
    except (KeyError, TypeError):
        url = None
    if not isinstance(url, str) or not url:
        raise ErrorCuenta("el sitio contestó algo que no se entiende")
    return url


# --- administración del sitio (con la clave de administración, no con la de la PC) ---

def _admin(pedir: Callable, metodo: str, sitio: str, clave: str, ruta: str):
    return _llamar(pedir, metodo, normalizar_sitio(sitio), ruta, token=clave)


def _ruta_usuario(usuario: str) -> str:
    return f"/admin/cuentas/{urllib.parse.quote(usuario, safe='')}"


def admin_listar(sitio: str, clave: str, pedir: Callable = _abrir) -> list[dict]:
    """`[{usuario, nombre, pcs: [{id, nombre, publica}]}]`."""
    lista = _admin(pedir, "GET", sitio, clave, "/admin/cuentas")
    if not isinstance(lista, list):
        raise ErrorCuenta("el sitio contestó algo que no se entiende")
    return lista


def admin_borrar(sitio: str, clave: str, usuario: str, pedir: Callable = _abrir) -> None:
    _admin(pedir, "DELETE", sitio, clave, _ruta_usuario(usuario))


def admin_link(sitio: str, clave: str, usuario: str, pedir: Callable = _abrir) -> str:
    """Un link para asociar una PC nueva a la cuenta de `usuario` (`<sitio>/asociar/<token>`)."""
    return _url(_admin(pedir, "POST", sitio, clave, f"{_ruta_usuario(usuario)}/link-pc"))
