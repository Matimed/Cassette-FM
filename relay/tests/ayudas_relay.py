import asyncio
import http.client
import json
import logging
import threading
import time
import urllib.parse

import pytest
from aiohttp import web
from websockets.sync.client import connect

from cassette_relay.almacen import AlmacenMemoria
from cassette_relay.app import ALMACEN, CADENAS, CUENTAS, PIEZAS, RECEPTORES, TRAFICO, TURN, crear_app  # noqa: F401  (los usan los tests)
from cassette_relay.config import Ajustes, ConfigS3

CODIGO = "codigo-del-grupo"
ADMIN = "clave-de-la-administracion"

URI = "spotify:track:" + "a" * 22


def tema(uri=URI, **cambios):
    return {"uri": uri, "duracion": 200.5, "titulo": "Artista - Canción", "artista": "Artista", "cancion": "Canción",
            "album": "Álbum", "isrc": "USRC17607839", **cambios}


def emisora(nombre="Rock", **cambios):
    return {"nombre": nombre, "tipo": "spotify", "dj": {"voz": "es-AR-TomasNeural", "idioma": "es"},
            "temas": [tema()], **cambios}


ID_MP3 = "a" * 32


def tema_mp3(id=ID_MP3, **cambios):
    """Un tema de una emisora de carpetas: un id (HMAC de la ruta) en vez de la URI."""
    return {"id": id, "duracion": 200.5, "titulo": "Artista - Canción", "artista": "Artista", "cancion": "Canción",
            "album": "Álbum", "isrc": "USRC17607839", **cambios}


def emisora_mp3(nombre="Rock", **cambios):
    return {"nombre": nombre, "tipo": "mp3", "dj": {"voz": "es-AR-TomasNeural", "idioma": "es"},
            "temas": [tema_mp3()], **cambios}


def cadena(version="v1", *emisoras):
    return {"tipo": "cadena", "version": version, "emisoras": list(emisoras) or [emisora()]}


def agenda(nombre="Rock", version="a1", **cambios):
    return {"tipo": "agenda", "emisora": nombre, "version": version, "corrimiento": 12.5,
            "pedidos": [{"inicio": 30, "tema": tema()}], **cambios}


def esperar(condicion, timeout=3.0):
    fin = time.monotonic() + timeout
    while time.monotonic() < fin:
        if condicion():
            return True
        time.sleep(0.02)
    return False


class RelayEnHilo:
    """El sitio de verdad (`crear_app`) en 127.0.0.1, con su loop en un hilo aparte. Sin `almacen`, uno nuevo en
    memoria; pasando el mismo a otro `RelayEnHilo` se prueba un reinicio del sitio."""

    def __init__(self, web_dir=None, almacen=None, s3=None, s3_config=None, **ajustes):
        """Con `s3` (un `S3Falso`), el sitio ofrece piezas contra ese almacenamiento en vez de uno real. Con
        `s3_config` solamente, arma el `S3` de verdad con esa configuración."""
        if s3 is not None and s3_config is None:
            s3_config = ConfigS3("https://s3.falso", "auto", "cubo", "clave-id-falsa", "secreto-falso")
        if s3_config is not None:
            ajustes["s3"] = s3_config
        self.s3 = s3
        self.ajustes = Ajustes(codigo_grupo=CODIGO, clave_admin=ADMIN, **ajustes)
        self.almacen = almacen if almacen is not None else AlmacenMemoria()
        self.loop = asyncio.new_event_loop()
        listo = threading.Event()
        self._hilo = threading.Thread(target=self._correr, args=(listo, web_dir), daemon=True, name="relay-test")
        self._hilo.start()
        assert listo.wait(5), "el relay no arrancó"
        self.url = f"http://127.0.0.1:{self.puerto}"
        self.ws = f"ws://127.0.0.1:{self.puerto}"

    def _correr(self, listo, web_dir) -> None:
        asyncio.set_event_loop(self.loop)
        self.app = crear_app(self.ajustes, self.almacen, web_dir, s3=self.s3)
        self.runner = web.AppRunner(self.app, access_log=None, shutdown_timeout=1)
        self.loop.run_until_complete(self.runner.setup())
        sitio = web.TCPSite(self.runner, "127.0.0.1", 0)
        self.loop.run_until_complete(sitio.start())
        self.puerto = self.runner.addresses[0][1]
        listo.set()
        self.loop.run_forever()

    def en_loop(self, funcion, timeout=10):
        """Corre `funcion()` en el loop del relay (si devuelve una corrutina, la espera) y devuelve el resultado."""
        async def envoltura():
            r = funcion()
            if asyncio.iscoroutine(r):
                r = await r
            return r
        return asyncio.run_coroutine_threadsafe(envoltura(), self.loop).result(timeout)

    def pedir(self, metodo, ruta, cuerpo=None, headers=None, timeout=5):
        conexion = http.client.HTTPConnection("127.0.0.1", self.puerto, timeout=timeout)
        headers = dict(headers or {})
        if isinstance(cuerpo, (dict, list)):
            cuerpo = json.dumps(cuerpo).encode()
            headers.setdefault("Content-Type", "application/json")
        conexion.request(metodo, ruta, body=cuerpo, headers=headers)
        r = conexion.getresponse()
        datos = r.read()
        conexion.close()
        return r.status, r.headers, datos

    def cerrar(self) -> None:
        asyncio.run_coroutine_threadsafe(self.runner.cleanup(), self.loop).result(10)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._hilo.join(5)


AJUSTES_RAPIDOS = dict(gracia=0.2, espera_orden=1.0, vence_logo=0.5, trabado=0.5, sin_audio=1.0, ping=5.0,
                       entre_cadenas=0.2)


@pytest.fixture
def relay(caplog):
    caplog.set_level(logging.DEBUG)          # todo, no solo lo del sitio: ninguna clave puede aparecer en ningún log
    r = RelayEnHilo(**AJUSTES_RAPIDOS)
    yield r
    r.cerrar()
    texto = todo_el_log(caplog)
    assert CODIGO not in texto and ADMIN not in texto


def todo_el_log(caplog) -> str:
    """El log de todo el test: en el teardown de un fixture, `caplog.text` tiene solo lo del teardown."""
    formato = logging.Formatter()
    return "\n".join(formato.format(r) for fase in ("setup", "call", "teardown") for r in caplog.get_records(fase))


# --- cuentas ---

def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def registrar(relay, usuario, nombre_pc="pc") -> str:
    """Registra la cuenta `usuario` con su primera PC (la que publica) y devuelve el token de esa PC."""
    status, _, cuerpo = relay.pedir("POST", "/api/registro", {"codigo": CODIGO, "usuario": usuario,
                                                              "nombre": usuario.title(), "pc": nombre_pc})
    assert status == 201, cuerpo
    return json.loads(cuerpo)["token"]


def cookie_de(headers) -> str:
    """`sesion=…` del Set-Cookie de una respuesta."""
    return headers.get("Set-Cookie", "").split(";", 1)[0]


def link_web(relay, token, headers=None) -> str:
    """El token del link web que pide la PC (lo que va después de `/entrar/`)."""
    status, _, cuerpo = relay.pedir("POST", "/casa/link-web", headers={**bearer(token), **(headers or {})})
    assert status == 200, cuerpo
    return urllib.parse.urlsplit(json.loads(cuerpo)["url"]).path.rsplit("/", 1)[1]


def abrir_link(relay, token_link, headers=None):
    """Lo que manda el botón de la página de `/entrar/<link>`: el formulario a `POST /entrar`."""
    cuerpo = urllib.parse.urlencode({"link": token_link}).encode()
    return relay.pedir("POST", "/entrar", cuerpo,
                       {"Content-Type": "application/x-www-form-urlencoded", **(headers or {})})


def entrar(relay, token) -> dict:
    """Pide el link web con el token de la PC y lo abre como el navegador (la página y su botón): devuelve el
    encabezado de la cookie."""
    token_link = link_web(relay, token)
    assert relay.pedir("GET", f"/entrar/{token_link}")[0] == 200
    status, headers, _ = abrir_link(relay, token_link)
    assert status == 303 and headers["Location"] == "/"
    return {"Cookie": cookie_de(headers)}


# --- la PC ---

def casa(relay, ruta="/casa/control", token=None):
    headers = bearer(token) if token else {}
    return connect(relay.ws + ruta, additional_headers=headers, open_timeout=3, compression=None, legacy=True)


def recibir_tipo(ws, tipo, timeout=3.0):
    fin = time.monotonic() + timeout
    while time.monotonic() < fin:
        try:
            crudo = ws.recv(timeout=max(0.01, fin - time.monotonic()))
        except TimeoutError:
            break
        m = json.loads(crudo)
        if m.get("tipo") == tipo:
            return m
    raise AssertionError(f"no llegó un {tipo!r}")


def estado(seq=1, estacion="A", iconos=None, oyentes=0, estaciones=("A", "B", "Más Gasolina F.M.", "a/b?c"), **extra):
    return {"tipo": "estado", "seq": seq, "encendida": True, "estacion": estacion, "pista": "Artista - Tema",
            "fuente": "local", "segundo": 12.5, "estaciones": list(estaciones), "iconos": iconos or {},
            "oyentes": oyentes, **extra}


def pc_en_linea(relay, token, **campos):
    """Conecta el control como la PC (protocolo 4): hola, bienvenida y demanda, y un primer estado. Devuelve el
    WebSocket cuando el sitio ya tiene ese estado."""
    ws = casa(relay, token=token)
    ws.send(json.dumps({"tipo": "hola", "protocolo": 4, "calidades": [32, 64, 96, 160]}))
    recibir_tipo(ws, "bienvenida")
    recibir_tipo(ws, "demanda")
    ws.send(json.dumps(estado(**campos)))
    pc = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token))
    assert esperar(lambda: relay.en_loop(lambda: any(
        r.estado is not None and r.en_linea for r in relay.app[RECEPTORES].de_cuenta(pc.cuenta_id)
        if r.pc.id == pc.id)))
    return ws


# --- el almacenamiento S3 de las piezas ---

class S3Falso:
    """Lo mismo que `cassette_relay.s3.S3`, en memoria: `objetos` es lo que hay en el bucket (clave -> tamaño),
    `subir(clave)` simula la subida de la PC con el link firmado, y `borradas`, `firmas_*` dejan ver lo que pasó."""

    def __init__(self):
        self.objetos: dict[str, int] = {}
        self.modificados: dict[str, float] = {}         # clave -> `LastModified` (época); lo que no está es viejísimo
        self.borradas: list[str] = []
        self.subidas: list[tuple[str, int]] = []       # (clave, tamaño) de cada link de subida firmado
        self.bajadas: list[str] = []
        self.heads = 0
        self.listados = 0                               # los listados de las piezas (`temas/`)
        self.listados_voces = 0                         # y los de las voces (`voces/`)
        self.falla_al_borrar = False

    def url_subida(self, clave, tamano=None, vence=300):
        self.subidas.append((clave, tamano))
        return (f"https://s3.falso/{clave}?firma=sube&vence={vence}",
                {**({"Content-Length": str(tamano)} if tamano is not None else {}), "Content-Type": "audio/ogg"})

    def url_bajada(self, clave, vence=120):
        self.bajadas.append(clave)
        return f"https://s3.falso/{clave}?firma=baja&vence={vence}"

    async def head(self, clave):
        self.heads += 1
        return self.objetos.get(clave)

    async def borrar(self, clave):
        if self.falla_al_borrar:
            raise ConnectionError("el almacenamiento no contesta")
        self.borradas.append(clave)
        self.objetos.pop(clave, None)

    async def listar(self, prefijo):
        if prefijo.startswith("voces/"):
            self.listados_voces += 1
        else:
            self.listados += 1
        return sorted((k, n, self.modificados.get(k, 0.0)) for k, n in self.objetos.items() if k.startswith(prefijo))

    def subir(self, clave, tamano=None):
        """La PC sube la pieza: lo reservado (o `tamano`, para probar una subida con otro tamaño)."""
        if tamano is None:
            tamano = next(n for k, n in reversed(self.subidas) if k == clave)
        self.objetos[clave] = tamano
