"""El servidor de la radio por la red: el audio del bus, el estado y el cambio de emisora, y nada más.

Es un servidor aparte de la API de dueño (que sigue en loopback): expone solo `/status`, `/station/{id}`, `/saltar`, `/stream` e
`/icon/{id}` y, con la forma de la API del sitio, `/api/cadenas`, `/api/presencia`, `/api/sintonizar` e
`/api/icono/<usuario>/<emisora>` (las cadenas de todos y sus emisoras), todas con la clave de oyente
(`Authorization: Bearer <clave>`)."""
import hashlib
import hmac
import socket
import json
import logging
import queue
import urllib.parse
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cassette_fm import vista_cadenas
from cassette_fm.ajenas import SIN_SITIO, EmisoraAjenaInexistente, SinSitio, SinSpotify
from cassette_fm.reproductores import SpotifyNoConfigurado
from cassette_fm.lan_stream import CodificadorNoDisponible, SinCapacidad
from cassette_fm.radio import RadioApagada, SinEstaciones

_log = logging.getLogger("cassette_fm")

_CAMPOS = ("encendida", "estacion", "pista", "estaciones", "fuente", "segundo", "oyentes", "aviso",
           "fuera_del_aire", "spotify", "webrtc")
TIPOS_IMAGEN = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
                 ".gif": "image/gif"}
_MAX_LOGO_BYTES = 4 * 1024 * 1024
_BUFFER_ENVIO_BYTES = 8192      # ~0,4 s de audio (el kernel lo duplica): con uno grande el atraso de un oyente se esconde ahí


def version_logo(ruta: Path) -> str | None:
    """Cambia cuando cambia el archivo (tamaño y fecha); None si no es una imagen servible."""
    try:
        if ruta.suffix.lower() not in TIPOS_IMAGEN or not ruta.is_file():
            return None
        info = ruta.stat()
    except OSError:
        return None
    if info.st_size > _MAX_LOGO_BYTES:
        return None
    return hashlib.sha1(f"{info.st_size}:{info.st_mtime_ns}".encode()).hexdigest()[:12]


def iconos_publicos(rutas: Mapping[str, str]) -> dict[str, str]:
    """{emisora: "/icon/<id>?v=<versión>"} solo de los logos que existen; nunca rutas de esta PC."""
    publicos = {}
    for nombre, ruta in rutas.items():
        version = version_logo(Path(ruta))
        if version:
            publicos[nombre] = f"/icon/{urllib.parse.quote(nombre, safe='')}?v={version}"
    return publicos


def estado_publico(estado: dict, iconos: dict[str, str] | None = None) -> dict:
    """Lo único del estado de la radio que ve un oyente (sin volumen ni nada de esta PC)."""
    publico = {campo: estado.get(campo) for campo in _CAMPOS}
    publico["estaciones"] = list(publico["estaciones"] or [])
    publico["iconos"] = dict(iconos or {})
    return publico


def status_lan(estado: dict) -> dict:
    """Lo que responden `/status`, `/station/` y `/api/sintonizar`: el estado público y de quién es la emisora que suena
    (`usuario`; null si es una propia). `estado_publico` no cambia: también lo usa el puente al sitio."""
    return estado_publico(estado, iconos_publicos(estado.get("iconos") or {})) | {"usuario": estado.get("usuario")}


def crear_servidor_lan(radio, difusor, token, host: str, puerto: int, ajenas=None,
                       propio: str | Callable[[], str | None] | None = None,
                       iconos_ajenos=None) -> ThreadingHTTPServer:
    """`token`: la clave (texto) o una función que la devuelve (así `cassette lan regenerar` rige sin reiniciar).
    `ajenas`, `propio` (el usuario de la cuenta, o una función que lo da) e `iconos_ajenos`: las cadenas de otros (sin
    cuenta en el sitio, `ajenas` es None y solo hay la propia). Los logos de las cadenas son rutas de este servidor."""
    leer_token = token if callable(token) else (lambda: token)
    usuario_propio = propio if callable(propio) else (lambda: propio)

    class Manejador(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"        # el stream termina al cerrar la conexión

        def setup(self):
            super().setup()
            self.request.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, _BUFFER_ENVIO_BYTES)

        def log_message(self, formato, *args):
            _log.debug("lan %s", formato % args)

        def _autorizado(self) -> bool:
            clave = leer_token()
            recibido = (self.headers.get("Authorization") or "").encode("utf-8", "replace")
            return bool(clave) and hmac.compare_digest(recibido, f"Bearer {clave}".encode())

        def _responder(self, codigo: int, cuerpo: dict | None = None, extra: dict | None = None) -> None:
            datos = json.dumps(cuerpo if cuerpo is not None else {}, ensure_ascii=False).encode("utf-8")
            self.send_response(codigo)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(datos)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(datos)

        def _error(self, codigo: int, mensaje: str) -> None:
            self._responder(codigo, {"error": mensaje})

        def _no_permitido(self) -> None:
            self._responder(405, {"error": "método no permitido"}, {"Allow": "GET, POST"})

        do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _no_permitido

        def _ruta(self) -> str:
            return urllib.parse.urlsplit(self.path).path

        def do_GET(self):
            ruta = self._ruta()
            if ruta == "/status":
                accion = self._status
            elif ruta == "/stream":
                accion = self._stream
            elif ruta.startswith("/icon/"):
                accion = self._icono
            elif ruta == "/api/cadenas":
                accion = self._cadenas
            elif ruta == "/api/presencia":
                accion = self._presencia
            elif ruta.startswith("/api/icono/"):
                accion = self._icono_de_cadena
            else:
                return self._error(404, "ruta desconocida")
            if not self._autorizado():
                return self._error(401, "no autorizado")
            accion()

        def do_POST(self):
            ruta = self._ruta()
            if ruta == "/api/sintonizar":
                accion = self._sintonizar
            elif ruta.startswith("/station/"):
                accion = self._estacion
            elif ruta == "/saltar":
                accion = self._saltar
            else:
                return self._error(404, "ruta desconocida")
            if not self._autorizado():
                return self._error(401, "no autorizado")
            accion()

        def _largo_del_cuerpo(self) -> int | None:
            """El `Content-Length` (0 si falta); si no es un entero válido responde 400 y devuelve None."""
            crudo = self.headers.get("Content-Length")
            try:
                largo = int(crudo) if crudo else 0
                if largo < 0 or not (crudo or "0").strip().isdigit():
                    raise ValueError
            except ValueError:
                self._error(400, "Content-Length inválido")
                return None
            return largo

        def _cadenas(self) -> None:
            self._responder(200, vista_cadenas.cadenas(radio, ajenas, usuario_propio()))

        def _presencia(self) -> None:
            cuerpo = vista_cadenas.presencia(ajenas, usuario_propio())
            etiqueta = vista_cadenas.etag(cuerpo)
            extra = {"ETag": etiqueta, "Cache-Control": "no-cache"}
            if vista_cadenas.coincide(self.headers.get("If-None-Match"), etiqueta):
                self.send_response(304)
                for k, v in extra.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", "0")
                return self.end_headers()
            self._responder(200, cuerpo, extra)

        def _icono_de_cadena(self) -> None:
            partes = vista_cadenas.partir_ruta_icono(self.path)
            logo = vista_cadenas.icono(radio, ajenas, iconos_ajenos, usuario_propio(), *partes) if partes else None
            if logo is None:
                return self._error(404, "esa emisora no tiene logo")
            version, tipo, datos = logo
            self.send_response(200)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(datos)))
            self.send_header("ETag", f'"{version}"')
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(datos)

        def _sintonizar(self) -> None:
            """`{"usuario"?, "estacion"}`: una emisora de cualquier cadena. Sin `oir_aca`, como `/station/`."""
            largo = self._largo_del_cuerpo()
            if largo is None:
                return
            try:
                datos = json.loads(self.rfile.read(min(largo, 65536)).decode("utf-8")) if largo else {}
            except (ValueError, UnicodeDecodeError):
                return self._error(400, "el cuerpo no es JSON válido")
            usuario, nombre = datos.get("usuario") if isinstance(datos, dict) else None, \
                datos.get("estacion") if isinstance(datos, dict) else None
            if usuario == "":
                usuario = None                # la cadena propia sin cuenta publica `usuario: ""`: una emisora propia
            if not isinstance(nombre, str) or (usuario is not None and not isinstance(usuario, str)):
                return self._error(400, "falta la emisora (y, si es de otra cadena, su 'usuario')")
            try:
                if usuario is None:
                    if nombre not in [e.nombre for e in radio.estaciones()]:
                        return self._error(404, "esa emisora no existe")
                    radio.sintonizar(nombre, oir_aca=False)
                elif ajenas is None:
                    raise SinSitio()
                else:
                    ajenas.sintonizar(usuario, nombre, oir_aca=False)
            except SinSitio:
                return self._error(503, SIN_SITIO)
            except (SinSpotify, SpotifyNoConfigurado) as e:
                return self._error(409, str(e))
            except EmisoraAjenaInexistente as e:
                return self._error(404, str(e))
            except SinEstaciones:
                return self._error(409, "no hay estaciones")
            except Exception:
                _log.exception("error al sintonizar una emisora de las cadenas desde la red")
                return self._error(500, "error interno")
            estado = radio.estado()
            self._responder(200, status_lan(estado))

        def _status(self) -> None:
            estado = radio.estado()
            self._responder(200, status_lan(estado))

        def _estacion(self) -> None:
            largo = self._largo_del_cuerpo()
            if largo is None:
                return
            if largo:
                self.rfile.read(min(largo, 65536))
            nombre = urllib.parse.unquote(self._ruta()[len("/station/"):])
            if nombre not in [e.nombre for e in radio.estaciones()]:
                return self._error(404, "esa emisora no existe")
            try:
                radio.sintonizar(nombre, oir_aca=False)
            except SinEstaciones:
                return self._error(409, "no hay estaciones")
            except SpotifyNoConfigurado as e:
                return self._error(409, str(e))
            except Exception:
                _log.exception("error al sintonizar %r desde la red", nombre)
                return self._error(500, "error interno")
            estado = radio.estado()
            self._responder(200, status_lan(estado))

        def _saltar(self) -> None:
            """Corta el tema que suena y pasa al siguiente. Sin cuerpo (si viene, se ignora) y sin `oir_aca`, como
            `/station/`."""
            largo = self._largo_del_cuerpo()
            if largo is None:
                return
            if largo:
                self.rfile.read(min(largo, 65536))
            try:
                radio.saltar(oir_aca=False)
            except RadioApagada as e:
                return self._error(409, str(e) or "no hay una estación sintonizada")
            except (SinEstaciones, SpotifyNoConfigurado) as e:
                return self._error(409, str(e))
            except Exception:
                _log.exception("error al saltar el tema desde la red")
                return self._error(500, "error interno")
            self._responder(200, status_lan(radio.estado()))

        def _icono(self) -> None:
            # el logo sale del mapa que tiene la propia radio, por nombre: el cliente nunca elige una ruta
            nombre = urllib.parse.unquote(self._ruta()[len("/icon/"):])
            ruta = (radio.estado().get("iconos") or {}).get(nombre)
            version = version_logo(Path(ruta)) if ruta else None
            if version is None:
                return self._error(404, "esa emisora no tiene logo")
            ruta = Path(ruta)
            etag = f'"{version}"'
            if self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                self.send_header("ETag", etag)
                self.send_header("Content-Length", "0")
                return self.end_headers()
            try:
                datos = ruta.read_bytes()
            except OSError:
                return self._error(404, "esa emisora no tiene logo")
            self.send_response(200)
            self.send_header("Content-Type", TIPOS_IMAGEN[ruta.suffix.lower()])
            self.send_header("Content-Length", str(len(datos)))
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "private, max-age=3600")
            self.end_headers()
            self.wfile.write(datos)

        def _stream(self) -> None:
            try:
                cola = difusor.suscribir()
            except (SinCapacidad, CodificadorNoDisponible) as e:
                return self._error(503, str(e))
            try:
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                while True:
                    try:
                        bloque = cola.get(timeout=30)
                    except queue.Empty:
                        continue
                    if bloque is None:
                        break
                    self.wfile.write(bloque)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            finally:
                difusor.desuscribir(cola)

    servidor = ThreadingHTTPServer((host, puerto), Manejador)
    servidor.daemon_threads = True
    return servidor
