#!/usr/bin/env python3
"""Receptor de la radio por la red (PC secundaria): reproduce el stream de cassette-fm con mpv.

Sin demonio y sin depender de cassette_fm: el proceso que suena es un `mpv` con socket IPC; cada subcomando es un
programa corto que lo prende, lo apaga, le mueve el volumen o cuenta cómo está.

    lan_receiver.py on | off | resync | volume N|+N|-N | status [--json] | icons | logos

Entorno: CASSETTE_LAN_URL (por ejemplo http://100.104.222.41:8765) y CASSETTE_LAN_TOKEN (la clave de oyente; llega a
mpv por IPC, nunca por su línea de comandos). Para pruebas: CASSETTE_LAN_RUNTIME (dónde guardar socket y estado) y
CASSETTE_LAN_MPV_ARGS (argumentos extra para mpv) y CASSETTE_LAN_CACHE (dónde guardar los logos).

`logos` baja los de las cadenas ajenas desde `/api/cadenas`: pide solo CASSETTE_LAN_URL (la clave es opcional, la API
local en 127.0.0.1 no la usa) y guarda en CASSETTE_LOGOS_CACHE."""
import argparse
import fcntl
import hashlib
import http.client
import json
import math
import os
import random
import re
import shlex
import signal
import socket
import subprocess
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from collections.abc import Mapping
from pathlib import Path

VOLUMEN_INICIAL = 70
VOLUMEN_AL_ESCUCHAR = 50      # al prender con el volumen en 0 (como VOLUMEN_MINIMO de la radio)
ESPERA_SOCKET_SEGUNDOS = 5.0
ARRANQUE_ESTATICA_SEGUNDOS = 0.15    # lo que tarda en arrancar el mpv de la estática


def _runtime(env: Mapping[str, str]) -> Path:
    if env.get("CASSETTE_LAN_RUNTIME"):
        return Path(env["CASSETTE_LAN_RUNTIME"])
    base = env.get("XDG_RUNTIME_DIR")
    return Path(base) / "cassette-fm-lan" if base else Path(f"/tmp/cassette-fm-lan-{os.getuid()}")


def ipc(ruta: Path, comando: list, timeout: float = 2.0) -> dict:
    """Un comando al IPC JSON de mpv; devuelve su respuesta. Levanta OSError si mpv no atiende."""
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(timeout)
        s.connect(str(ruta))
        s.sendall(json.dumps({"command": comando, "request_id": 1}).encode() + b"\n")
        buffer = b""
        while True:
            while b"\n" in buffer:
                linea, buffer = buffer.split(b"\n", 1)
                try:
                    mensaje = json.loads(linea)
                except ValueError:
                    continue
                if mensaje.get("request_id") == 1:
                    return mensaje
            trozo = s.recv(65536)
            if not trozo:
                raise OSError("mpv cerró el socket")
            buffer += trozo


def _vivo(socket_ipc: Path) -> bool:
    try:
        return ipc(socket_ipc, ["get_property", "idle-active"]).get("error") == "success"
    except (OSError, ValueError):
        return False


def _ocioso(socket_ipc: Path) -> bool:
    try:
        return ipc(socket_ipc, ["get_property", "idle-active"]).get("data") is True
    except (OSError, ValueError):
        return False


def _credenciales(env: Mapping[str, str]) -> tuple[str, str] | None:
    url, token = env.get("CASSETTE_LAN_URL", "").strip().rstrip("/"), env.get("CASSETTE_LAN_TOKEN", "").strip()
    return (url, token) if url and token else None


def _cargar(socket_ipc: Path, url: str, token: str) -> None:
    """Le pasa la clave y el stream a mpv por IPC (así la clave no queda en su línea de comandos)."""
    ipc(socket_ipc, ["set_property", "http-header-fields", [f"Authorization: Bearer {token}"]])
    ipc(socket_ipc, ["loadfile", f"{url}/stream", "replace"])
    socket_ipc.with_name("url").write_text(url)         # de dónde se está escuchando (la clave nunca se guarda)


def _probar(url: str, token: str) -> str:
    """'ok', 'clave rechazada' o 'sin conexión' según responda `/status` del servidor."""
    pedido = urllib.request.Request(f"{url}/status", headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(pedido, timeout=2):
            return "ok"
    except urllib.error.HTTPError as e:
        return "clave rechazada" if e.code in (401, 403) else "sin conexión"
    except (OSError, ValueError):
        return "sin conexión"


def _probar_stream(url: str, token: str) -> str | None:
    """None si el servidor acepta el stream; si no, el motivo (el que dé el servidor, si lo da)."""
    pedido = urllib.request.Request(f"{url}/stream", headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(pedido, timeout=3):
            return None
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return "clave rechazada"
        try:
            motivo = str(json.loads(e.read(2000)).get("error", "")).strip()[:150]
        except (OSError, ValueError, AttributeError):
            motivo = ""
        return f"stream: {motivo}" if motivo else f"stream rechazado por el servidor ({e.code})"
    except (OSError, ValueError):
        return "sin conexión"


def _volumen_guardado(runtime: Path) -> int:
    try:
        return max(0, min(100, int((runtime / "volumen").read_text().strip())))
    except (OSError, ValueError):
        return VOLUMEN_INICIAL


class _Candado:
    """Un solo prender/apagar a la vez (dos `on` seguidos o simultáneos no dejan dos mpv)."""

    def __init__(self, runtime: Path):
        runtime.mkdir(parents=True, exist_ok=True)
        self._archivo = open(runtime / "candado", "w")

    def __enter__(self):
        fcntl.flock(self._archivo, fcntl.LOCK_EX)

    def __exit__(self, *_):
        fcntl.flock(self._archivo, fcntl.LOCK_UN)
        self._archivo.close()


def _error(mensaje: str) -> int:
    print(mensaje, file=sys.stderr)
    return 1


def _on(env: Mapping[str, str]) -> int:
    credenciales = _credenciales(env)
    if credenciales is None:
        return _error("faltan CASSETTE_LAN_URL y CASSETTE_LAN_TOKEN (la dirección y la clave de la radio)")
    url, token = credenciales
    runtime = _runtime(env)
    socket_ipc = runtime / "mpv.sock"
    if _volumen_guardado(runtime) == 0:                  # escuchar con el volumen en 0 no tiene sentido: se parte de 50
        runtime.mkdir(parents=True, exist_ok=True)
        (runtime / "volumen").write_text(str(VOLUMEN_AL_ESCUCHAR))
    with _Candado(runtime):
        if _vivo(socket_ipc):
            try:
                cargada = (runtime / "url").read_text().strip()
            except OSError:
                cargada = None
            if _ocioso(socket_ipc) or cargada != url:      # otra dirección: se escucha la nueva
                _cargar(socket_ipc, url, token)
            return 0
        _matar_pid(runtime, socket_ipc)                     # un mpv que no contesta no se deja huérfano
        socket_ipc.unlink(missing_ok=True)
        extra = shlex.split(env.get("CASSETTE_LAN_MPV_ARGS", ""))
        try:
            proceso = subprocess.Popen(
                ["mpv", "--no-config", "--idle=yes", "--no-video", "--no-terminal", f"--input-ipc-server={socket_ipc}",
                 f"--volume={_volumen_guardado(runtime)}", "--cache=no", "--audio-buffer=0.1",
                 "--stream-lavf-o=reconnect=1,reconnect_streamed=1,reconnect_at_eof=1,reconnect_delay_max=5,"
                 "recv_buffer_size=8192", *extra],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True, env=dict(env))
        except OSError as e:
            return _error(f"no pude lanzar mpv (¿está instalado?): {e}")
        (runtime / "pid").write_text(str(proceso.pid))
        fin = time.monotonic() + ESPERA_SOCKET_SEGUNDOS
        while not _vivo(socket_ipc):
            if proceso.poll() is not None or time.monotonic() > fin:
                return _error("mpv no arrancó")
            time.sleep(0.03)
        _cargar(socket_ipc, url, token)
    return 0


def _resync(env: Mapping[str, str]) -> int:
    """Vuelve a "en vivo": se vuelve a cargar el stream (conexión nueva, buffers vacíos). Un retraso acumulado por cortes
    de red no se recupera solo, y el momento de cambiar de emisora es cuando un salto no se nota."""
    credenciales = _credenciales(env)
    runtime = _runtime(env)
    socket_ipc = runtime / "mpv.sock"
    if credenciales is None or not runtime.exists():
        return 0
    with _Candado(runtime):
        if _vivo(socket_ipc):
            if _tocar_estatica(env, runtime):
                time.sleep(ARRANQUE_ESTATICA_SEGUNDOS)       # que la estática ya suene cuando se corta el stream viejo
            try:
                _cargar(socket_ipc, *credenciales)
            except (OSError, ValueError):
                return _error("no pude volver a cargar el stream")
    return 0


_FRECUENCIA_ESTATICA = 22050


def _estatica(runtime: Path) -> Path:
    """La estática de sintonía, generada la primera vez en `runtime`. Es la de `cassette_fm.clips.generar_estatica` con
    1 s (mismo algoritmo y misma semilla: un test lo compara byte a byte), copiada acá porque el receptor no depende de
    cassette_fm y el repo no versiona los .wav."""
    ruta = runtime / "estatica.wav"
    if ruta.is_file():
        return ruta
    total = _FRECUENCIA_ESTATICA
    azar = random.Random(4)
    bajo = 0.0
    crudo = []
    for _ in range(total):
        blanco = azar.uniform(-1.0, 1.0)
        bajo = 0.92 * bajo + 0.08 * blanco
        crudo.append(0.55 * blanco + 0.45 * bajo * 4)
    rms = math.sqrt(sum(x * x for x in crudo) / total)
    escala = 10 ** (-24 / 20) / rms
    fundido = int(0.03 * _FRECUENCIA_ESTATICA)
    muestras = [max(-32767, min(32767, int(x * escala * min(1.0, i / fundido, (total - 1 - i) / fundido) * 32767)))
                for i, x in enumerate(crudo)]
    runtime.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(f".estatica-{os.getpid()}.wav")      # que otro proceso nunca lea un archivo a medias
    with wave.open(str(temporal), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(_FRECUENCIA_ESTATICA)
        w.writeframes(struct.pack(f"<{total}h", *muestras))
    os.replace(temporal, ruta)
    return ruta


def _tocar_estatica(env: Mapping[str, str], runtime: Path) -> bool:
    """La misma estática que suena en la radio al sintonizar, mientras se reconecta: el salto del resync queda
    disimulado y suena igual que en la PC principal. Un mpv corto que se cierra solo; con el volumen de la escucha."""
    volumen = _volumen_guardado(runtime)
    if volumen == 0:
        return False
    try:
        estatica = _estatica(runtime)
    except OSError:
        return False                          # sin estática el resync igual anda
    try:
        subprocess.Popen(["mpv", "--no-config", "--no-video", "--no-terminal", "--really-quiet", f"--volume={volumen}",
                          *shlex.split(env.get("CASSETTE_LAN_MPV_ARGS", "")), str(estatica)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, env=dict(env))
        return True
    except OSError:
        return False                          # sin estática el resync igual anda


def _es_nuestro_mpv(pid: int, socket_ipc: Path) -> bool:
    try:
        return str(socket_ipc) in Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace")
    except OSError:
        return False


def _matar_pid(runtime: Path, socket_ipc: Path) -> None:
    """Si quedó un mpv nuestro que no contesta (según el pid guardado y su socket), se lo corta."""
    try:
        pid = int((runtime / "pid").read_text())
    except (OSError, ValueError):
        return
    if not _es_nuestro_mpv(pid, socket_ipc):
        return
    for senal in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.kill(pid, senal)
        except OSError:
            return
        time.sleep(0.3)
        if not _es_nuestro_mpv(pid, socket_ipc):
            return


def _off(env: Mapping[str, str]) -> int:
    runtime = _runtime(env)
    socket_ipc = runtime / "mpv.sock"
    with _Candado(runtime):
        try:
            ipc(socket_ipc, ["quit"])
        except (OSError, ValueError):
            pass
        fin = time.monotonic() + 2.0
        while _vivo(socket_ipc) and time.monotonic() < fin:
            time.sleep(0.05)
        _matar_pid(runtime, socket_ipc)
        socket_ipc.unlink(missing_ok=True)
        (runtime / "pid").unlink(missing_ok=True)
        (runtime / "url").unlink(missing_ok=True)
    return 0


def _volume(env: Mapping[str, str], pedido: str) -> int:
    if not re.fullmatch(r"[+-]?\d+", pedido):
        print(f"volumen inválido: {pedido!r} (N, +N o -N)", file=sys.stderr)
        return 2
    runtime = _runtime(env)
    actual = _volumen_guardado(runtime)
    nuevo = max(0, min(100, actual + int(pedido) if pedido[0] in "+-" else int(pedido)))
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "volumen").write_text(str(nuevo))
    # el volumen de la radio en 0 es "me desconecté" (se cierra el stream); subirlo con el stream cerrado vuelve a escuchar
    if nuevo == 0:
        resultado = _off(env)
    elif nuevo > actual and not _vivo(runtime / "mpv.sock"):
        resultado = _on(env)
    else:
        resultado = 0
        try:
            ipc(runtime / "mpv.sock", ["set_property", "volume", nuevo])
        except (OSError, ValueError):
            pass                              # sin mpv solo se recuerda para el próximo `on`
    print(nuevo)
    return resultado


def _status(env: Mapping[str, str], como_json: bool) -> int:
    runtime = _runtime(env)
    socket_ipc = runtime / "mpv.sock"
    escuchando, error = False, None
    if _vivo(socket_ipc):
        if not _ocioso(socket_ipc):
            escuchando = True
        else:                                 # mpv vivo pero sin reproducir: se corta el stream o falló al cargar
            credenciales = _credenciales(env)
            if credenciales is None:
                error = "sin conexión"
            else:
                resultado = _probar(*credenciales)
                if resultado == "ok":         # el servidor responde: ¿acepta el stream? (límite de oyentes, codificador)
                    resultado = _probar_stream(*credenciales) or "ok"
                if resultado == "ok":
                    try:
                        _cargar(socket_ipc, *credenciales)
                        escuchando = True
                    except (OSError, ValueError):
                        error = "sin conexión"
                else:
                    error = resultado
    datos = {"escuchando": escuchando, "volumen": _volumen_guardado(runtime), "error": error}
    if como_json:
        print(json.dumps(datos, ensure_ascii=False))
    else:
        print(("Escuchando" if escuchando else "Apagado") + f" · volumen {datos['volumen']}"
              + (f" · {error}" if error else ""))
    return 0


_EXTENSIONES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}


def _cache(env: Mapping[str, str]) -> Path:
    if env.get("CASSETTE_LAN_CACHE"):
        return Path(env["CASSETTE_LAN_CACHE"])
    base = env.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "cassette-fm" / "lan-iconos"


def _pedir(url: str, token: str, ruta: str, timeout: float = 5.0):
    """GET a `url + ruta`; con `Authorization` solo si hay clave (la API local en 127.0.0.1 no la pide)."""
    cabeceras = {"Authorization": f"Bearer {token}"} if token else {}
    return urllib.request.urlopen(urllib.request.Request(url + ruta, headers=cabeceras), timeout=timeout)


def _version_de(relativa: str) -> str:
    version = urllib.parse.parse_qs(urllib.parse.urlsplit(relativa).query).get("v", [""])[0]
    return re.sub(r"[^A-Za-z0-9]", "", version)[:32] or "0"


def _bajar_logo(url: str, token: str, relativa: str, cache: Path, base: str, version: str) -> Path | None:
    """El logo de `base`-`version` en la caché: el que ya está o, si no, el que baja de `url + relativa`. Al quedar uno
    vigente borra las versiones anteriores del mismo logo. None si no se pudo bajar o no es una imagen conocida."""
    existente = next(iter(sorted(cache.glob(f"{base}-{version}.*"))), None)
    if existente is None:
        try:
            with _pedir(url, token, relativa) as r:
                extension = _EXTENSIONES.get(r.headers.get_content_type())
                datos = r.read(5 * 1024 * 1024)
                esperado = r.headers.get("Content-Length")
            if esperado is not None and esperado.isdigit() and len(datos) < int(esperado) <= 5 * 1024 * 1024:
                raise OSError("logo cortado")                    # no se guarda una imagen a medias
        except (OSError, ValueError, http.client.HTTPException):
            print("no pude bajar el logo de una emisora", file=sys.stderr)
            return None
        if extension is None:
            return None
        existente = cache / f"{base}-{version}{extension}"
        tmp = existente.with_name(existente.name + ".tmp")
        tmp.write_bytes(datos)
        os.replace(tmp, existente)
    for viejo in cache.glob(f"{base}-*"):                               # versiones anteriores del mismo logo
        if viejo != existente:
            viejo.unlink(missing_ok=True)
    return existente


_ARCHIVO_DE_LOGO = re.compile(r"[0-9a-f]{16}-")


def _limpiar_cache(cache: Path, vigentes: set[str]) -> None:
    """Borra los logos (y sus `.tmp`) que ya no se publican; lo que no tenga la forma de un logo nuestro no se toca."""
    for archivo in cache.iterdir():
        if _ARCHIVO_DE_LOGO.match(archivo.name) and not archivo.is_dir() \
                and archivo.name.split("-", 1)[0] not in vigentes:
            archivo.unlink(missing_ok=True)


_ICONO_DE_CADENA = re.compile(r"/api/icono/([A-Za-z0-9._~%-]+)/([A-Za-z0-9._~%-]+)(\?[A-Za-z0-9=&._~%-]*)?")


def _icono_valido(ruta: object) -> bool:
    """Una ruta `/api/icono/<usuario>/<emisora>?...` sin nada raro (ni otro host, ni segmentos `.` o `..`)."""
    coincide = _ICONO_DE_CADENA.fullmatch(ruta) if isinstance(ruta, str) else None
    return coincide is not None and not {".", ".."} & set(coincide.group(1, 2))


def _icons(env: Mapping[str, str]) -> int:
    """Baja a una caché local los logos que publica la radio y devuelve {emisora: ruta local} (JSON)."""
    credenciales = _credenciales(env)
    if credenciales is None:
        return _error("faltan CASSETTE_LAN_URL y CASSETTE_LAN_TOKEN (la dirección y la clave de la radio)")
    url, token = credenciales
    try:
        with _pedir(url, token, "/status") as r:
            publicados = json.load(r).get("iconos") or {}
    except (OSError, ValueError, AttributeError) as e:
        return _error(f"no pude consultar la radio: {type(e).__name__}")
    cache = _cache(env)
    cache.mkdir(parents=True, exist_ok=True)
    mapa, vigentes = {}, set()
    for nombre, relativa in publicados.items():
        if not isinstance(nombre, str) or not isinstance(relativa, str) or not relativa.startswith("/icon/"):
            continue
        base = hashlib.sha1(nombre.encode()).hexdigest()[:16]          # el nombre real nunca llega al disco
        vigentes.add(base)
        ruta = _bajar_logo(url, token, relativa, cache, base, _version_de(relativa))
        if ruta is not None:
            mapa[nombre] = str(ruta)
    _limpiar_cache(cache, vigentes)
    print(json.dumps(mapa, ensure_ascii=False))
    return 0


def _cache_de_logos(env: Mapping[str, str]) -> Path:
    if env.get("CASSETTE_LOGOS_CACHE"):
        return Path(env["CASSETTE_LOGOS_CACHE"])
    base = env.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "cassette-fm" / "logos-cadenas"


def _logos(env: Mapping[str, str]) -> int:
    """Baja los logos de las cadenas ajenas (todas menos la primera, la propia, que el applet ya tiene por
    `estado.iconos`) y devuelve {"usuario/emisora": ruta local} (JSON). La clave es opcional: la API local no la pide."""
    url, token = env.get("CASSETTE_LAN_URL", "").strip().rstrip("/"), env.get("CASSETTE_LAN_TOKEN", "").strip()
    if not url:
        return _error("falta CASSETTE_LAN_URL (la dirección de la radio)")
    try:
        with _pedir(url, token, "/api/cadenas") as r:
            datos = json.load(r)
        cadenas = datos.get("cadenas") if isinstance(datos, dict) else None          # la API responde {"cadenas": [...]}
        if not isinstance(cadenas, list):
            raise ValueError("la respuesta no es una lista de cadenas")
    except (OSError, ValueError, http.client.HTTPException) as e:
        return _error(f"no pude consultar /api/cadenas: {type(e).__name__}")        # sin el mensaje: puede traer la clave
    cache = _cache_de_logos(env)
    cache.mkdir(parents=True, exist_ok=True)
    mapa, vigentes = {}, set()
    for cadena in cadenas[1:]:
        if not isinstance(cadena, dict) or not isinstance(cadena.get("usuario"), str):
            continue
        usuario = cadena["usuario"]
        emisoras = cadena.get("emisoras")
        for emisora in emisoras if isinstance(emisoras, list) else []:
            nombre = emisora.get("nombre") if isinstance(emisora, dict) else None
            relativa = emisora.get("icono") if isinstance(emisora, dict) else None
            if not isinstance(nombre, str) or not _icono_valido(relativa):
                continue                                                # sin logo (`icono: null`) o algo inesperado
            clave = f"{usuario}/{nombre}"
            base = hashlib.sha1(clave.encode()).hexdigest()[:16]        # los nombres reales nunca llegan al disco
            vigentes.add(base)
            ruta = _bajar_logo(url, token, relativa, cache, base, _version_de(relativa))
            if ruta is not None:
                mapa[clave] = str(ruta)
    _limpiar_cache(cache, vigentes)
    print(json.dumps(mapa, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    parser = argparse.ArgumentParser(prog="lan_receiver", description="Receptor de la radio de cassette-fm por la red")
    sub = parser.add_subparsers(dest="comando", required=True)
    sub.add_parser("on", help="empieza a escuchar")
    sub.add_parser("off", help="deja de escuchar")
    sub.add_parser("resync", help="vuelve a \"en vivo\" (reconecta el stream y descarta lo acumulado)")
    vol = sub.add_parser("volume", help="volumen local: N, +N o -N")
    vol.add_argument("pedido")
    sub.add_parser("icons", help="baja los logos de las emisoras y devuelve sus rutas locales (JSON)")
    sub.add_parser("logos", help="baja los logos de las cadenas ajenas y devuelve sus rutas locales (JSON)")
    estado = sub.add_parser("status", help="cómo está")
    estado.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.comando == "on":
        return _on(env)
    if args.comando == "off":
        return _off(env)
    if args.comando == "resync":
        return _resync(env)
    if args.comando == "volume":
        return _volume(env, args.pedido)
    if args.comando == "icons":
        return _icons(env)
    if args.comando == "logos":
        return _logos(env)
    return _status(env, args.json)


if __name__ == "__main__":
    sys.exit(main())
