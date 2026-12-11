import importlib.util
import json
import os
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

RUTA = Path(__file__).resolve().parents[1] / "applet" / "cassette-fm@cassette-fm" / "lan_receiver.py"
TOKEN = "clave-del-receptor-123"


def _cargar():
    spec = importlib.util.spec_from_file_location("lan_receiver", RUTA)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


lan_receiver = _cargar()


def _wav_cabecera():
    import struct
    return (b"RIFF" + struct.pack("<I", 0x7FFFFFF0) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 8000, 16000, 2, 16)
            + b"data" + struct.pack("<I", 0x7FFFFF00))


class ServidorFalso:
    def __init__(self):
        self.pedidos_stream = []
        self.pedidos_icono = []
        self.con_logo = ["Pop Hits F.M.", "A"]
        self.version = "v1"
        self.stream_ok = True
        self.motivo = None
        self.token = TOKEN
        servidor = self

        class Manejador(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):
                pass

            def _autorizado(self):
                return self.headers.get("Authorization") == f"Bearer {servidor.token}"

            def do_GET(self):
                if not self._autorizado():
                    self.send_response(401)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if self.path.startswith("/icon/"):
                    servidor.pedidos_icono.append(self.path)
                    cuerpo = b"\x89PNG" + servidor.version.encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(cuerpo)))
                    self.end_headers()
                    self.wfile.write(cuerpo)
                elif self.path == "/status":
                    iconos = {n: f"/icon/{urllib.parse.quote(n, safe='')}?v={servidor.version}" for n in servidor.con_logo}
                    cuerpo = json.dumps({"encendida": True, "estaciones": [], "iconos": iconos}).encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(cuerpo)))
                    self.end_headers()
                    self.wfile.write(cuerpo)
                elif self.path == "/stream":
                    servidor.pedidos_stream.append(self.headers.get("Authorization"))
                    if not servidor.stream_ok:
                        cuerpo = json.dumps({"error": servidor.motivo}).encode() if servidor.motivo else b""
                        self.send_response(503)
                        self.send_header("Content-Length", str(len(cuerpo)))
                        self.end_headers()
                        self.wfile.write(cuerpo)
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/x-wav")
                    self.end_headers()
                    try:
                        self.wfile.write(_wav_cabecera())
                        while True:
                            self.wfile.write(b"\0" * 1600)      # 0,1 s de silencio a 8 kHz
                            time.sleep(0.1)
                    except OSError:
                        pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
        self.http.daemon_threads = True
        self.puerto = self.http.server_address[1]
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.puerto}"

    def cerrar(self):
        self.http.shutdown()
        self.http.server_close()


@pytest.fixture
def servidor():
    s = ServidorFalso()
    yield s
    s.cerrar()


@pytest.fixture
def entorno(dir_corto, servidor):
    env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/"), "CASSETTE_LAN_URL": servidor.url,
           "CASSETTE_LAN_TOKEN": TOKEN, "CASSETTE_LAN_RUNTIME": str(dir_corto / "lan"),
           "CASSETTE_LAN_CACHE": str(dir_corto / "cache"),
           "CASSETTE_LAN_MPV_ARGS": "--ao=null"}
    yield env
    lan_receiver.main(["off"], env)
    # la estática del resync dura ~1 s y sigue sonando aunque termine el test: que no contamine al siguiente
    esperar(lambda: not procesos_con("estatica.wav"), 5)


def esperar(condicion, timeout=8.0):
    fin = time.monotonic() + timeout
    while time.monotonic() < fin:
        if condicion():
            return True
        time.sleep(0.05)
    return False


def estado(env, capsys):
    capsys.readouterr()
    assert lan_receiver.main(["status", "--json"], env) == 0
    return json.loads(capsys.readouterr().out)


def procesos_mpv(env):
    socket_ipc = str(Path(env["CASSETTE_LAN_RUNTIME"]) / "mpv.sock")
    encontrados = []
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                linea = Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace")
            except OSError:
                continue
            if socket_ipc in linea:
                encontrados.append((int(pid), linea))
    return encontrados


def test_on_deja_un_mpv_sonando_y_status_lo_ve(entorno, servidor, capsys):
    assert lan_receiver.main(["on"], entorno) == 0
    assert esperar(lambda: servidor.pedidos_stream)
    assert servidor.pedidos_stream[0] == f"Bearer {TOKEN}"
    assert esperar(lambda: estado(entorno, capsys)["escuchando"] is True)
    assert estado(entorno, capsys)["error"] is None


def test_dos_on_seguidos_dejan_un_solo_mpv(entorno, servidor):
    assert lan_receiver.main(["on"], entorno) == 0
    assert lan_receiver.main(["on"], entorno) == 0
    assert len(procesos_mpv(entorno)) == 1


def test_dos_on_a_la_vez_dejan_un_solo_mpv(entorno):
    resultados = []
    hilos = [threading.Thread(target=lambda: resultados.append(lan_receiver.main(["on"], entorno))) for _ in range(3)]
    [h.start() for h in hilos]
    [h.join(15) for h in hilos]
    assert resultados == [0, 0, 0] and len(procesos_mpv(entorno)) == 1


def test_on_con_socket_viejo_sin_mpv_lo_recrea(entorno):
    runtime = Path(entorno["CASSETTE_LAN_RUNTIME"])
    runtime.mkdir(parents=True, exist_ok=True)
    viejo = socket.socket(socket.AF_UNIX)
    viejo.bind(str(runtime / "mpv.sock"))            # un socket que nadie atiende
    viejo.close()
    assert lan_receiver.main(["on"], entorno) == 0
    assert len(procesos_mpv(entorno)) == 1


def test_off_cierra_el_mpv_y_es_idempotente(entorno, capsys):
    lan_receiver.main(["on"], entorno)
    assert lan_receiver.main(["off"], entorno) == 0
    assert esperar(lambda: not procesos_mpv(entorno))
    assert lan_receiver.main(["off"], entorno) == 0
    assert estado(entorno, capsys)["escuchando"] is False


def test_off_sin_haber_prendido_no_falla(entorno):
    assert lan_receiver.main(["off"], entorno) == 0


def test_volume_se_aplica_se_recuerda_y_se_reaplica_en_el_proximo_on(entorno, capsys):
    assert lan_receiver.main(["volume", "40"], entorno) == 0
    assert estado(entorno, capsys)["volumen"] == 40          # sin mpv, solo se recuerda
    lan_receiver.main(["on"], entorno)
    ruta = Path(entorno["CASSETTE_LAN_RUNTIME"]) / "mpv.sock"
    assert lan_receiver.ipc(ruta, ["get_property", "volume"])["data"] == 40
    lan_receiver.main(["volume", "+10"], entorno)
    assert lan_receiver.ipc(ruta, ["get_property", "volume"])["data"] == 50
    lan_receiver.main(["off"], entorno)
    lan_receiver.main(["on"], entorno)
    assert lan_receiver.ipc(ruta, ["get_property", "volume"])["data"] == 50


@pytest.mark.parametrize("pedido, esperado", [("-100", 0), ("500", 100), ("+500", 100), ("0", 0)])
def test_volume_se_acota_a_0_100(entorno, capsys, pedido, esperado):
    assert lan_receiver.main(["volume", pedido], entorno) == 0
    assert estado(entorno, capsys)["volumen"] == esperado


def test_volume_invalido_falla_sin_cambiar_nada(entorno, capsys):
    lan_receiver.main(["volume", "30"], entorno)
    assert lan_receiver.main(["volume", "abc"], entorno) == 2
    assert estado(entorno, capsys)["volumen"] == 30


def test_la_clave_no_esta_en_la_linea_de_comandos_de_mpv(entorno, servidor):
    lan_receiver.main(["on"], entorno)
    assert esperar(lambda: servidor.pedidos_stream)
    (pid, linea), = procesos_mpv(entorno)
    assert TOKEN not in linea and "Bearer" not in linea


def test_status_con_clave_rechazada(entorno, capsys):
    entorno["CASSETTE_LAN_TOKEN"] = "mala"
    lan_receiver.main(["on"], entorno)
    assert esperar(lambda: estado(entorno, capsys)["error"] == "clave rechazada")
    assert estado(entorno, capsys)["escuchando"] is False


def test_status_con_servidor_caido(entorno, servidor, capsys):
    entorno["CASSETTE_LAN_URL"] = "http://127.0.0.1:1"
    lan_receiver.main(["on"], entorno)
    assert esperar(lambda: estado(entorno, capsys)["error"] == "sin conexión")


def test_status_con_mpv_ocioso_y_servidor_ok_vuelve_a_cargar_el_stream(entorno, servidor, capsys):
    servidor.stream_ok = False
    lan_receiver.main(["on"], entorno)
    assert esperar(lambda: len(servidor.pedidos_stream) >= 1)
    time.sleep(0.5)
    servidor.stream_ok = True
    # el applet consulta `status` cada tanto: una consulta que cae con la carga fallida todavía en curso no recarga, la
    # siguiente sí
    assert esperar(lambda: estado(entorno, capsys) is not None and len(servidor.pedidos_stream) >= 2)
    assert esperar(lambda: estado(entorno, capsys)["escuchando"] is True)


def test_sin_variables_de_entorno_falla_con_un_mensaje_claro(entorno, capsys):
    vacio = {k: v for k, v in entorno.items() if not k.startswith("CASSETTE_LAN_URL") and k != "CASSETTE_LAN_TOKEN"}
    capsys.readouterr()
    assert lan_receiver.main(["on"], vacio) == 1
    err = capsys.readouterr().err
    assert "CASSETTE_LAN_URL" in err and "CASSETTE_LAN_TOKEN" in err


def iconos(env, capsys):
    capsys.readouterr()
    codigo = lan_receiver.main(["icons"], env)
    return codigo, capsys.readouterr().out


def test_icons_baja_los_logos_y_devuelve_las_rutas_locales(entorno, servidor, capsys):
    codigo, salida = iconos(entorno, capsys)
    mapa = json.loads(salida)
    assert codigo == 0 and set(mapa) == {"Pop Hits F.M.", "A"}
    for ruta in mapa.values():
        assert Path(ruta).is_file() and Path(ruta).read_bytes().startswith(b"\x89PNG") and ruta.endswith(".png")
    assert len(servidor.pedidos_icono) == 2


def test_icons_no_vuelve_a_bajar_los_que_no_cambiaron(entorno, servidor, capsys):
    iconos(entorno, capsys)
    codigo, salida = iconos(entorno, capsys)
    assert codigo == 0 and len(servidor.pedidos_icono) == 2 and len(json.loads(salida)) == 2


def test_icons_baja_de_nuevo_solo_los_que_cambiaron_y_borra_la_version_vieja(entorno, servidor, capsys):
    primero = json.loads(iconos(entorno, capsys)[1])
    servidor.version = "v2"
    segundo = json.loads(iconos(entorno, capsys)[1])
    assert len(servidor.pedidos_icono) == 4 and segundo != primero
    assert not Path(primero["A"]).exists() and Path(segundo["A"]).is_file()


def test_icons_con_el_logo_sacado_del_servidor_lo_quita_del_mapa_y_de_la_cache(entorno, servidor, capsys):
    primero = json.loads(iconos(entorno, capsys)[1])
    servidor.con_logo = ["A"]
    segundo = json.loads(iconos(entorno, capsys)[1])
    assert set(segundo) == {"A"} and not Path(primero["Pop Hits F.M."]).exists()


def test_icons_sin_logos_devuelve_un_mapa_vacio(entorno, servidor, capsys):
    servidor.con_logo = []
    assert iconos(entorno, capsys) == (0, "{}\n")


def test_icons_con_clave_mala_o_servidor_caido_falla_sin_imprimir_un_mapa(entorno, capsys):
    entorno["CASSETTE_LAN_TOKEN"] = "mala"
    codigo, salida = iconos(entorno, capsys)
    assert codigo == 1 and salida == ""
    entorno["CASSETTE_LAN_URL"] = "http://127.0.0.1:1"
    assert iconos(entorno, capsys)[0] == 1


def test_icons_tolera_nombres_con_caracteres_raros_y_no_escribe_fuera_de_la_cache(entorno, servidor, capsys):
    servidor.con_logo = ["../../../etc/x", "¿Qué?"]
    mapa = json.loads(iconos(entorno, capsys)[1])
    cache = Path(entorno["CASSETTE_LAN_CACHE"]).resolve()
    assert len(mapa) == 2 and all(Path(r).resolve().parent == cache for r in mapa.values())


def test_status_no_dice_escuchando_si_el_stream_es_rechazado_y_cuenta_el_motivo(entorno, servidor, capsys):
    servidor.stream_ok, servidor.motivo = False, "ya hay 4 oyentes"
    lan_receiver.main(["on"], entorno)
    assert esperar(lambda: len(servidor.pedidos_stream) >= 1)
    assert esperar(lambda: "ya hay 4 oyentes" in (estado(entorno, capsys)["error"] or ""))
    assert estado(entorno, capsys)["escuchando"] is False


def test_status_con_stream_rechazado_sin_motivo_dice_que_el_servidor_lo_rechazo(entorno, servidor, capsys):
    servidor.stream_ok = False
    lan_receiver.main(["on"], entorno)
    assert esperar(lambda: (estado(entorno, capsys)["error"] or "").startswith("stream"))
    assert estado(entorno, capsys)["escuchando"] is False


def test_on_con_un_mpv_colgado_lo_corta_y_deja_uno_solo(entorno):
    import subprocess
    import sys
    runtime = Path(entorno["CASSETTE_LAN_RUNTIME"])
    runtime.mkdir(parents=True, exist_ok=True)
    socket_ipc = runtime / "mpv.sock"
    colgado = subprocess.Popen([sys.executable, "-c",
                                "import socket,sys,time;s=socket.socket(socket.AF_UNIX);s.bind(sys.argv[1]);s.listen();"
                                "time.sleep(600)", str(socket_ipc)])
    try:
        assert esperar(lambda: socket_ipc.exists())
        (runtime / "pid").write_text(str(colgado.pid))
        assert lan_receiver.main(["on"], entorno) == 0
        assert colgado.wait(timeout=5) is not None            # el viejo ya no existe
        assert len(procesos_mpv(entorno)) == 1
    finally:
        colgado.kill()
        colgado.wait()


def test_on_con_otra_direccion_vuelve_a_cargar_el_stream_del_servidor_nuevo(entorno, servidor):
    otro = ServidorFalso()
    try:
        assert lan_receiver.main(["on"], entorno) == 0
        assert esperar(lambda: servidor.pedidos_stream)
        entorno2 = dict(entorno, CASSETTE_LAN_URL=otro.url)
        assert lan_receiver.main(["on"], entorno2) == 0
        assert esperar(lambda: otro.pedidos_stream)
        assert len(procesos_mpv(entorno)) == 1
    finally:
        otro.cerrar()


def test_mpv_se_lanza_con_buffers_de_red_chicos_y_reconexion_al_cortar_el_servidor(entorno, servidor):
    lan_receiver.main(["on"], entorno)
    (pid, linea), = procesos_mpv(entorno)
    # un atraso acumulado (cortes de red, picos de CPU) no se recupera solo: se acota con buffers chicos y, si el
    # servidor descarta al oyente atrasado, mpv vuelve a conectarse al "ahora"
    assert "recv_buffer_size=" in linea and "reconnect_at_eof=1" in linea


def test_resync_vuelve_a_cargar_el_stream_sin_duplicar_mpv(entorno, servidor):
    assert lan_receiver.main(["on"], entorno) == 0
    assert esperar(lambda: len(servidor.pedidos_stream) >= 1)
    assert lan_receiver.main(["resync"], entorno) == 0
    assert esperar(lambda: len(servidor.pedidos_stream) >= 2)          # una conexión nueva: el stream "en vivo"
    assert len(procesos_mpv(entorno)) == 1


def test_resync_sin_escuchar_no_hace_nada(entorno, servidor):
    assert lan_receiver.main(["resync"], entorno) == 0
    assert procesos_mpv(entorno) == [] and servidor.pedidos_stream == []


def procesos_con(texto):
    encontrados = []
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                linea = Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace")
            except OSError:
                continue
            if texto in linea and Path(linea.split("\x00", 1)[0]).name == "mpv":     # solo mpv, no quien lo mencione
                encontrados.append((int(pid), linea))
    return encontrados


def test_la_estatica_del_receptor_es_la_misma_de_la_radio(tmp_path):
    from cassette_fm.clips import generar_estatica
    propia = lan_receiver._estatica(tmp_path / "runtime")       # el receptor no depende de cassette_fm: la genera él
    assert propia == tmp_path / "runtime" / "estatica.wav"
    assert propia.read_bytes() == generar_estatica(tmp_path / "e.wav", segundos=1.0).read_bytes()


def test_la_estatica_se_genera_una_sola_vez(tmp_path):
    primera = lan_receiver._estatica(tmp_path)
    antes = primera.stat().st_mtime_ns
    time.sleep(0.01)
    assert lan_receiver._estatica(tmp_path).stat().st_mtime_ns == antes



def test_resync_toca_la_estatica_mientras_reconecta_con_el_volumen_de_la_escucha(entorno, servidor):
    lan_receiver.main(["volume", "35"], entorno)
    lan_receiver.main(["on"], entorno)
    assert esperar(lambda: servidor.pedidos_stream)
    lan_receiver.main(["resync"], entorno)
    assert esperar(lambda: procesos_con("estatica.wav"), 3)
    (_, linea), = procesos_con("estatica.wav")[:1]
    assert "--volume=35" in linea and "Bearer" not in linea
    assert esperar(lambda: not procesos_con("estatica.wav"), 5)          # dura ~1 s: no queda colgada


def test_resync_sin_escuchar_no_toca_estatica(entorno, servidor):
    lan_receiver.main(["resync"], entorno)
    time.sleep(0.5)
    assert procesos_con("estatica.wav") == []


def test_resync_con_volumen_0_no_toca_estatica(entorno, servidor):
    lan_receiver.main(["on"], entorno)
    lan_receiver.main(["volume", "0"], entorno)          # el volumen en 0 cierra el stream: no hay nada que resincronizar
    lan_receiver.main(["resync"], entorno)
    time.sleep(0.6)
    assert procesos_con("estatica.wav") == []


# --- radio por oyentes: el volumen en 0 es "me desconecté" y subirlo vuelve a escuchar ---

def _ruta_ipc(env):
    return Path(env["CASSETTE_LAN_RUNTIME"]) / "mpv.sock"


def test_volume_0_cierra_el_mpv_como_off(entorno, capsys):
    lan_receiver.main(["on"], entorno)
    assert esperar(lambda: procesos_mpv(entorno))
    assert lan_receiver.main(["volume", "0"], entorno) == 0
    assert esperar(lambda: not procesos_mpv(entorno))
    datos = estado(entorno, capsys)
    assert datos["escuchando"] is False and datos["volumen"] == 0


def test_volume_sube_desde_0_con_el_mpv_cerrado_lo_abre(entorno, capsys):
    lan_receiver.main(["on"], entorno)
    lan_receiver.main(["volume", "0"], entorno)
    assert esperar(lambda: not procesos_mpv(entorno))
    assert lan_receiver.main(["volume", "+10"], entorno) == 0
    assert esperar(lambda: estado(entorno, capsys)["escuchando"])
    assert estado(entorno, capsys)["volumen"] == 10
    assert lan_receiver.ipc(_ruta_ipc(entorno), ["get_property", "volume"])["data"] == 10


def test_volume_hacia_abajo_con_el_mpv_cerrado_no_lo_abre(entorno, capsys):
    assert lan_receiver.main(["volume", "-10"], entorno) == 0     # parte de 70, sin mpv
    assert procesos_mpv(entorno) == []
    assert estado(entorno, capsys)["volumen"] == 60


def test_volume_hacia_arriba_con_el_mpv_cerrado_por_off_lo_abre(entorno, capsys):
    lan_receiver.main(["on"], entorno)
    lan_receiver.main(["off"], entorno)
    assert esperar(lambda: not procesos_mpv(entorno))
    assert lan_receiver.main(["volume", "+10"], entorno) == 0
    assert esperar(lambda: estado(entorno, capsys)["escuchando"])
    assert estado(entorno, capsys)["volumen"] == 80


def test_on_con_el_volumen_en_0_arranca_en_50(entorno, capsys):
    lan_receiver.main(["volume", "0"], entorno)                    # sin mpv: solo se recuerda
    assert lan_receiver.main(["on"], entorno) == 0
    assert estado(entorno, capsys)["volumen"] == 50
    assert lan_receiver.ipc(_ruta_ipc(entorno), ["get_property", "volume"])["data"] == 50


def test_volume_con_mpv_vivo_se_aplica_en_caliente_sin_reabrirlo(entorno):
    lan_receiver.main(["on"], entorno)
    (pid, _), = procesos_mpv(entorno)
    lan_receiver.main(["volume", "40"], entorno)
    assert lan_receiver.ipc(_ruta_ipc(entorno), ["get_property", "volume"])["data"] == 40
    assert [p for p, _ in procesos_mpv(entorno)] == [pid]


# --- logos de las cadenas ajenas (`logos`): /api/cadenas, sin clave si no hay (la API local) ---

class ServidorDeCadenas:
    def __init__(self):
        self.pedidos = []                 # (ruta, Authorization)
        self.version_juan = "ab"
        self.con_juan = True
        self.extra = []                   # cadenas ajenas más, después de la de juan
        servidor = self

        class Manejador(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):
                pass

            def do_GET(self):
                servidor.pedidos.append((self.path, self.headers.get("Authorization")))
                if self.path == "/api/cadenas":
                    cadenas = [{"usuario": "yo", "emisoras": [{"nombre": "Mia", "icono": "/api/icono/yo/Mia?v=1"}]}]
                    if servidor.con_juan:
                        cadenas.append({"usuario": "juan", "emisoras": [
                            {"nombre": "Rock/Pop", "icono": f"/api/icono/juan/Rock%2FPop?v={servidor.version_juan}"},
                            {"nombre": "Sin", "icono": None}]})
                    cadenas += servidor.extra
                    cuerpo, tipo = json.dumps({"cadenas": cadenas}).encode(), "application/json"
                elif self.path.startswith("/api/icono/juan/"):
                    cuerpo, tipo = b"\x89PNG-juan", "image/png"
                else:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", tipo)
                self.send_header("Content-Length", str(len(cuerpo)))
                self.end_headers()
                self.wfile.write(cuerpo)

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.http.server_address[1]}"

    def cerrar(self):
        self.http.shutdown()
        self.http.server_close()


@pytest.fixture
def cadenas():
    s = ServidorDeCadenas()
    yield s
    s.cerrar()


def entorno_logos(cadenas, tmp_path, **extra):
    return {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/"), "CASSETTE_LAN_URL": cadenas.url,
            "CASSETTE_LOGOS_CACHE": str(tmp_path / "c"), **extra}


def logos(env, capsys):
    capsys.readouterr()
    codigo = lan_receiver.main(["logos"], env)
    salida = capsys.readouterr()
    return codigo, salida.out, salida.err


def test_logos_baja_los_de_las_otras_cadenas_sin_token(cadenas, tmp_path, capsys):
    env = entorno_logos(cadenas, tmp_path)
    codigo, salida, _ = logos(env, capsys)
    mapa = json.loads(salida)
    assert codigo == 0 and set(mapa) == {"juan/Rock/Pop"}
    assert Path(mapa["juan/Rock/Pop"]).is_file() and mapa["juan/Rock/Pop"].endswith("-ab.png")
    assert Path(mapa["juan/Rock/Pop"]).read_bytes() == b"\x89PNG-juan"
    assert all(auth is None for _, auth in cadenas.pedidos)
    assert not any(ruta.startswith("/api/icono/yo/") for ruta, _ in cadenas.pedidos)


def test_logos_con_token_lo_manda(cadenas, tmp_path, capsys):
    env = entorno_logos(cadenas, tmp_path, CASSETTE_LAN_TOKEN="t")
    assert logos(env, capsys)[0] == 0
    assert len(cadenas.pedidos) == 2 and all(auth == "Bearer t" for _, auth in cadenas.pedidos)


def test_logos_borra_versiones_y_emisoras_viejas(cadenas, tmp_path, capsys):
    env = entorno_logos(cadenas, tmp_path)
    cache = tmp_path / "c"
    logos(env, capsys)
    cadenas.version_juan = "cd"
    codigo, salida, _ = logos(env, capsys)
    archivos = list(cache.iterdir())
    assert codigo == 0 and len(archivos) == 1 and archivos[0].name.endswith("-cd.png")
    assert json.loads(salida)["juan/Rock/Pop"] == str(archivos[0])
    cadenas.con_juan = False
    codigo, salida, _ = logos(env, capsys)
    assert codigo == 0 and json.loads(salida) == {} and list(cache.iterdir()) == []


def test_logos_no_vuelve_a_bajar_lo_que_no_cambio(cadenas, tmp_path, capsys):
    env = entorno_logos(cadenas, tmp_path)
    logos(env, capsys)
    logos(env, capsys)
    assert sum(1 for ruta, _ in cadenas.pedidos if ruta.startswith("/api/icono/")) == 1


def test_logos_sin_servidor_sale_con_1(tmp_path, capsys):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        puerto = s.getsockname()[1]                  # un puerto que nadie atiende
    env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/"),
           "CASSETTE_LAN_URL": f"http://127.0.0.1:{puerto}", "CASSETTE_LOGOS_CACHE": str(tmp_path / "c")}
    codigo, salida, err = logos(env, capsys)
    assert codigo == 1 and salida == "" and err.strip()


def test_logos_sin_url_sale_con_1(tmp_path, capsys):
    env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/"), "CASSETTE_LOGOS_CACHE": str(tmp_path / "c")}
    codigo, salida, err = logos(env, capsys)
    assert codigo == 1 and "CASSETTE_LAN_URL" in err


# --- ronda 1: entradas raras y el token que no se filtra ---

def test_logos_con_token_con_caracteres_de_control_no_lo_filtra_por_stderr(cadenas, tmp_path, capsys):
    env = entorno_logos(cadenas, tmp_path, CASSETTE_LAN_TOKEN="abc\ndef")
    codigo, salida, err = logos(env, capsys)
    assert codigo == 1 and salida == "" and err.strip()
    assert "abc" not in err and "def" not in err and "Bearer" not in err


def test_logos_con_emisoras_que_no_son_una_lista_saltea_esa_cadena(cadenas, tmp_path, capsys):
    for raro in (5, True, "x", {"a": 1}):
        cadenas.extra = [{"usuario": "raro", "emisoras": raro}]
        codigo, salida, _ = logos(entorno_logos(cadenas, tmp_path), capsys)
        assert codigo == 0 and set(json.loads(salida)) == {"juan/Rock/Pop"}


@pytest.mark.parametrize("icono", ["/api/icono/juan/a b", "http://otro/x", "//otro/x", "/api/icono/juan/..",
                                    "/api/icono/../x", "/api/icono/./x", "/api/icono/juan/x\r\nHost: otro"])
def test_logos_con_un_icono_de_ruta_rara_no_lo_pide_y_no_entra_al_mapa(cadenas, tmp_path, capsys, icono):
    cadenas.extra = [{"usuario": "ana", "emisoras": [{"nombre": "Rara", "icono": icono}]}]
    codigo, salida, _ = logos(entorno_logos(cadenas, tmp_path), capsys)
    assert codigo == 0 and set(json.loads(salida)) == {"juan/Rock/Pop"}
    assert [ruta for ruta, _ in cadenas.pedidos if ruta not in ("/api/cadenas", "/api/icono/juan/Rock%2FPop?v=ab")] == []


def test_logos_tolera_una_respuesta_cortada_o_mal_formada_del_servidor(tmp_path, capsys):
    class Corto(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path == "/api/cadenas":
                cuerpo = json.dumps({"cadenas": [{"usuario": "yo", "emisoras": []}, {"usuario": "juan", "emisoras": [
                    {"nombre": "R", "icono": "/api/icono/juan/R?v=1"},
                    {"nombre": "M", "icono": "/api/icono/juan/M?v=1"}]}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(cuerpo)))
                self.end_headers()
                self.wfile.write(cuerpo)
            elif self.path.startswith("/api/icono/juan/M"):
                self.wfile.write(b"basura que no es HTTP\r\n\r\n")         # BadStatusLine
                self.close_connection = True
            else:
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", "1000")          # promete más de lo que manda
                self.end_headers()
                self.wfile.write(b"\x89PNG")
                self.close_connection = True

    http = ThreadingHTTPServer(("127.0.0.1", 0), Corto)
    http.daemon_threads = True
    threading.Thread(target=http.serve_forever, daemon=True).start()
    try:
        env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/"),
               "CASSETTE_LAN_URL": f"http://127.0.0.1:{http.server_address[1]}", "CASSETTE_LOGOS_CACHE": str(tmp_path / "c")}
        codigo, salida, _ = logos(env, capsys)
        assert codigo == 0 and json.loads(salida) == {} and list((tmp_path / "c").iterdir()) == []
    finally:
        http.shutdown()
        http.server_close()


def test_logos_no_borra_directorios_ni_archivos_ajenos_de_la_cache(cadenas, tmp_path, capsys):
    cache = tmp_path / "c"
    (cache / "subdir").mkdir(parents=True)
    (cache / "notas.txt").write_text("mías")
    viejo = cache / ("0123456789abcdef-1.png")
    viejo.write_bytes(b"x")
    tmp_viejo = cache / ("fedcba9876543210-1.png.tmp")
    tmp_viejo.write_bytes(b"x")
    codigo, _, _ = logos(entorno_logos(cadenas, tmp_path), capsys)
    assert codigo == 0
    assert (cache / "subdir").is_dir() and (cache / "notas.txt").read_text() == "mías"
    assert not viejo.exists() and not tmp_viejo.exists()


# --- contrato: `logos` contra la API local real (no contra un doble que se parezca) ---

def test_logos_contra_la_api_local_real_baja_el_logo_de_una_emisora_ajena(tmp_path, capsys):
    from types import SimpleNamespace

    from cassette_fm.api import crear_servidor

    class RadioFalsa:
        def estado(self):
            return {"iconos": {}}

        def estaciones(self):
            return [SimpleNamespace(nombre="Mia", pistas=(1,), fuente="carpeta")]

    class AjenasFalsa:
        def directorio(self):
            return [{"usuario": "juan", "nombre": "Juan", "emisoras": [{"nombre": "Rock/Pop", "icono": "v1"}]}]

        def presencia(self):
            return []

    logo = tmp_path / "ajeno.png"
    logo.write_bytes(b"\x89PNG-ajeno")

    class IconosFalsos:
        def ruta(self, usuario, nombre, version):
            return logo

    srv = crear_servidor(RadioFalsa(), "127.0.0.1", 0, ajenas=AjenasFalsa(), propio="yo", iconos_ajenos=IconosFalsos())
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.02), daemon=True).start()
    try:
        env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/"),
               "CASSETTE_LAN_URL": f"http://127.0.0.1:{srv.server_address[1]}", "CASSETTE_LOGOS_CACHE": str(tmp_path / "c")}
        codigo, salida, err = logos(env, capsys)
        assert codigo == 0, err
        mapa = json.loads(salida)
        assert list(mapa) == ["juan/Rock/Pop"]
        assert Path(mapa["juan/Rock/Pop"]).read_bytes() == b"\x89PNG-ajeno"
    finally:
        srv.shutdown()
        srv.server_close()
