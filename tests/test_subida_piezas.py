import shutil
import subprocess
import urllib.error
from pathlib import Path

import pytest

from cassette_fm import piezas
from cassette_fm.subida_piezas import ErrorPieza, comando_opus, recodificar, subir


def test_comando_opus_exacto_con_la_ruta_como_un_solo_argumento():
    origen, destino = Path("/m/Los Redondos/Ji \"ji\" 'ji'.mp3"), Path("/tmp/p ieza/ab.opus.tmp")
    assert comando_opus(origen, destino) == [
        "nice", "-n", "19", "gst-launch-1.0", "-q", "filesrc", f"location={origen}", "!", "decodebin", "!",
        "audioconvert", "!", "audioresample", "!", "audio/x-raw,channels=2,rate=48000", "!", "opusenc",
        "bitrate=96000", "!", "oggmux", "!", "filesink", f"location={destino}"]


def test_comando_opus_mono_a_48_kbps_para_una_voz():
    comando = comando_opus(Path("/a.wav"), Path("/b.opus"), canales=1, kbps=48)
    assert "audio/x-raw,channels=1,rate=48000" in comando and "bitrate=48000" in comando


def test_recodificar_pasa_canales_y_kbps_al_comando(tmp_path):
    origen, destino = tmp_path / "v.wav", tmp_path / "v.opus"
    origen.write_bytes(b"x")
    gst = _Gst()
    recodificar(origen, destino, correr=gst, canales=1, kbps=48)
    assert "bitrate=48000" in gst.llamadas[0][0] and "audio/x-raw,channels=1,rate=48000" in gst.llamadas[0][0]


def test_comando_opus_con_ganancia_lleva_el_volumen_lineal_antes_de_remuestrear():
    """La normalización de un tema viaja en su pieza: quien escucha la cadena toca el Opus tal cual."""
    comando = comando_opus(Path("/a.mp3"), Path("/b.opus"), ganancia_db=-6.0)
    i = comando.index("volume")
    assert comando[i - 2:i + 4] == ["audioconvert", "!", "volume", "volume=0.5012", "!", "audioresample"]
    assert "volume" not in comando_opus(Path("/a.mp3"), Path("/b.opus"), ganancia_db=0.02)   # menos de 0,05 dB: nada
    assert "volume=3.9811" in comando_opus(Path("/a.mp3"), Path("/b.opus"), ganancia_db=12.0)


def test_recodificar_pasa_la_ganancia_al_comando(tmp_path):
    origen, destino = tmp_path / "t.mp3", tmp_path / "t.opus"
    origen.write_bytes(b"x")
    gst = _Gst()
    recodificar(origen, destino, correr=gst, ganancia_db=3.0)
    assert "volume=1.4125" in gst.llamadas[0][0]


class _Gst:
    """Un `correr` falso que escribe `contenido` donde pide el filesink; guarda lo que se le pidió."""

    def __init__(self, contenido: bytes = b"O" * 1000, codigo: int = 0, stderr: str = ""):
        self.contenido, self.codigo, self.stderr, self.llamadas = contenido, codigo, stderr, []

    def __call__(self, comando, **kw):
        self.llamadas.append((comando, kw))
        if self.contenido is not None:
            Path(comando[-1].removeprefix("location=")).write_bytes(self.contenido)
        return subprocess.CompletedProcess(comando, self.codigo, b"", self.stderr.encode())


def test_recodificar_escribe_a_un_temporal_y_renombra(tmp_path):
    origen, destino = tmp_path / "t.mp3", tmp_path / "salida" / "ab.opus"
    origen.write_bytes(b"x")
    destino.parent.mkdir()
    gst = _Gst()
    assert recodificar(origen, destino, correr=gst, timeout=7) == 1000
    assert destino.read_bytes() == b"O" * 1000
    assert [p.name for p in destino.parent.iterdir()] == ["ab.opus"]
    comando, kw = gst.llamadas[0]
    assert comando[-1] != f"location={destino}" and comando[-1].startswith("location=")   # nunca al destino directo
    assert kw["timeout"] == 7


@pytest.mark.parametrize("contenido, codigo", [(b"", 0), (b"O" * 60_000_000, 0), (b"O" * 10, 1), (None, 0)])
def test_recodificar_sin_salida_vacia_enorme_o_con_error_falla_sin_dejar_restos(tmp_path, contenido, codigo):
    origen, destino = tmp_path / "t.mp3", tmp_path / "ab.opus"
    origen.write_bytes(b"x")
    with pytest.raises(ErrorPieza):
        recodificar(origen, destino, correr=_Gst(contenido, codigo))
    assert not destino.exists() and not list(tmp_path.glob("*.tmp")) and not list(tmp_path.glob("*.opus*"))


def test_recodificar_con_tiempo_agotado_o_sin_gstreamer_falla_sin_restos(tmp_path):
    origen, destino = tmp_path / "t.mp3", tmp_path / "ab.opus"
    origen.write_bytes(b"x")

    def tarda(comando, **kw):
        Path(comando[-1].removeprefix("location=")).write_bytes(b"parcial")
        raise subprocess.TimeoutExpired(comando, kw["timeout"])

    def no_esta(comando, **kw):
        raise FileNotFoundError("gst-launch-1.0")

    for correr in (tarda, no_esta):
        with pytest.raises(ErrorPieza):
            recodificar(origen, destino, correr=correr)
        assert not list(tmp_path.glob("*.opus*"))


def test_el_error_de_recodificar_no_nombra_el_archivo(tmp_path):
    origen, destino = tmp_path / "Secreto de Ana.mp3", tmp_path / "ab.opus"
    origen.write_bytes(b"x")
    gst = _Gst(None, 1, f"ERROR: no se puede abrir {origen} ({origen.name})")
    with pytest.raises(ErrorPieza) as e:
        recodificar(origen, destino, correr=gst)
    assert "Secreto" not in str(e.value) and str(tmp_path) not in str(e.value)


@pytest.mark.skipif(not shutil.which("gst-launch-1.0") or not shutil.which("nice"), reason="sin GStreamer")
def test_recodificar_de_verdad_da_un_opus_de_la_misma_duracion(tmp_path, crear_mp3):
    from mutagen.oggopus import OggOpus
    origen = crear_mp3(tmp_path / "con espacios" / "Ji \"ji\" 'ji' (en vivo).mp3", segundos=3.0)
    destino = tmp_path / "ab.opus"
    tamano = recodificar(origen, destino)
    assert tamano == destino.stat().st_size and 0 < tamano < piezas.MAX_BYTES
    assert abs(OggOpus(destino).info.length - 3.0) <= 0.1
    assert not list(tmp_path.glob("*.tmp"))


def test_subir_manda_los_bytes_con_su_content_length(tmp_path, servidor_http):
    archivo = tmp_path / "ab.opus"
    cuerpo = bytes(range(256)) * 200                  # 51 200 bytes: más de un bloque de 16 KiB
    archivo.write_bytes(cuerpo)
    servidor_http.responder("/bucket/", "")
    subir(servidor_http.url + "/bucket/temas/1/ab.opus?firma=x",
          {"Content-Length": str(len(cuerpo)), "Content-Type": "audio/ogg"}, archivo, kbps=1_000_000)
    (ruta, recibido), = servidor_http.cuerpos
    assert ruta.startswith("/bucket/temas/1/ab.opus") and recibido == cuerpo
    cabeceras = {k.lower(): v for k, v in servidor_http.pedidos[0][1].items()}
    assert cabeceras["content-length"] == str(len(cuerpo)) and cabeceras["content-type"] == "audio/ogg"


class _Respuesta:
    def __init__(self, status=200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_subir_con_tope_de_velocidad_duerme_lo_justo(tmp_path):
    archivo = tmp_path / "ab.opus"
    archivo.write_bytes(b"a" * 4096)
    dormidas, leido = [], []

    def abrir(pedido, timeout=None):
        while bloque := pedido.data.read(16384):
            leido.append(len(bloque))
        return _Respuesta()

    # 4 KiB a 8 kbps (1000 bytes/s): 4,096 s
    subir("https://almacen/x", {"Content-Length": "4096"}, archivo, 8, abrir=abrir, dormir=dormidas.append,
          reloj=lambda: 100.0)
    assert sum(leido) == 4096 and sum(dormidas) >= 3.9


def test_subir_lee_en_bloques_de_16_kib_y_no_carga_el_archivo(tmp_path):
    archivo = tmp_path / "ab.opus"
    archivo.write_bytes(b"a" * 40_000)
    pedidos = []

    def abrir(pedido, timeout=None):
        pedidos.append(pedido)
        tam = []
        while bloque := pedido.data.read(1_000_000):          # pide de más: el cuerpo entrega a lo sumo 16 KiB
            tam.append(len(bloque))
        assert max(tam) <= 16384 and sum(tam) == 40_000
        return _Respuesta()

    subir("https://almacen/x", {"Content-Length": "40000"}, archivo, 1_000_000, abrir=abrir)
    assert not isinstance(pedidos[0].data, (bytes, bytearray))


def test_subir_no_manda_mas_que_el_content_length_firmado(tmp_path):
    archivo = tmp_path / "ab.opus"
    archivo.write_bytes(b"a" * 5000)
    with pytest.raises(ErrorPieza):                           # el archivo no es del tamaño que se firmó: no se manda
        subir("https://almacen/x", {"Content-Length": "4000"}, archivo, 1_000_000,
              abrir=lambda *a, **k: pytest.fail("no tendría que haber abierto nada"))


def test_subir_con_un_codigo_que_no_es_200_falla_sin_mostrar_la_url(tmp_path, servidor_http):
    archivo = tmp_path / "ab.opus"
    archivo.write_bytes(b"abc")
    servidor_http.responder("/", "denegado", codigo=403)
    with pytest.raises(ErrorPieza) as e:
        subir(servidor_http.url + "/firmado?X-Amz-Signature=secreto", {"Content-Length": "3"}, archivo, 1000)
    assert "403" in str(e.value) and "secreto" not in str(e.value)


def test_subir_con_el_almacenamiento_caido_falla(tmp_path):
    archivo = tmp_path / "ab.opus"
    archivo.write_bytes(b"abc")

    def abrir(pedido, timeout=None):
        raise urllib.error.URLError("conexión rechazada")

    with pytest.raises(ErrorPieza):
        subir("https://almacen/x?X-Amz-Signature=secreto", {"Content-Length": "3"}, archivo, 1000, abrir=abrir)


# --- revisión grupo D ---

@pytest.mark.skipif(not shutil.which("gst-launch-1.0") or not shutil.which("nice"), reason="sin GStreamer")
@pytest.mark.parametrize("nombre", ["con\\barra.mp3", "con\ttab.mp3", "con\nsalto.mp3", "a ! b.mp3", "ñandú (en vivo).mp3"])
def test_recodificar_de_verdad_con_nombres_que_rompen_el_parser_de_gst(tmp_path, crear_mp3, nombre):
    origen = crear_mp3(tmp_path / "con\\barra" / nombre, segundos=2.0)
    destino = tmp_path / "cache" / "ab.opus"
    destino.parent.mkdir()
    assert recodificar(origen, destino) > 0
    assert [p.name for p in destino.parent.iterdir()] == ["ab.opus"]       # ni .tmp ni el enlace de entrada


def test_recodificar_le_pasa_a_gst_un_enlace_y_no_la_ruta_del_tema(tmp_path):
    origen, destino = tmp_path / "Secreto de Ana.mp3", tmp_path / "ab.opus"
    origen.write_bytes(b"x")
    vistos = []

    def correr(comando, **kw):
        enlace = Path(comando[comando.index("filesrc") + 1].removeprefix("location="))
        vistos.append((enlace.is_symlink(), enlace.resolve()))
        Path(comando[-1].removeprefix("location=")).write_bytes(b"O" * 10)
        return subprocess.CompletedProcess(comando, 0, b"", b"")

    recodificar(origen, destino, correr=correr)
    assert vistos == [(True, origen.resolve())]
    assert not list(tmp_path.glob("*.src")) and not list(tmp_path.glob("*.tmp"))


def test_gst_no_ve_el_nombre_del_tema_ni_en_el_comando(tmp_path):
    origen, destino = tmp_path / "Secreto de Ana.mp3", tmp_path / "ab.opus"
    origen.write_bytes(b"x")
    comandos = []

    def correr(comando, **kw):
        comandos.append(comando)
        return subprocess.CompletedProcess(comando, 1, b"", b"")

    with pytest.raises(ErrorPieza):
        recodificar(origen, destino, correr=correr)
    assert "Secreto" not in " ".join(comandos[0])


@pytest.fixture
def gst_que_tarda(monkeypatch):
    """`comando_opus` pasa a ser un `sleep` largo; devuelve los procesos lanzados."""
    from cassette_fm import subida_piezas
    lanzados = []
    original = subprocess.Popen

    def popen(*a, **k):
        p = original(*a, **k)
        lanzados.append(p)
        return p

    monkeypatch.setattr(subida_piezas, "comando_opus", lambda origen, destino, *resto: ["sleep", "30"])
    monkeypatch.setattr(subprocess, "Popen", popen)
    return lanzados


def test_recodificar_mata_a_gst_al_cerrarse_la_ventana(tmp_path, gst_que_tarda):
    import threading
    import time
    origen, destino = tmp_path / "t.mp3", tmp_path / "ab.opus"
    origen.write_bytes(b"x")
    parar = threading.Event()
    threading.Timer(0.3, parar.set).start()
    inicio = time.monotonic()
    with pytest.raises(ErrorPieza):
        recodificar(origen, destino, parar=parar)
    assert time.monotonic() - inicio < 5
    assert len(gst_que_tarda) == 1 and gst_que_tarda[0].poll() is not None       # no queda huérfano
    assert not list(tmp_path.glob("*.opus*")) and not list(tmp_path.glob("*.src"))


def test_recodificar_mata_a_gst_al_agotarse_el_tiempo(tmp_path, gst_que_tarda):
    import threading
    origen, destino = tmp_path / "t.mp3", tmp_path / "ab.opus"
    origen.write_bytes(b"x")
    with pytest.raises(ErrorPieza, match="tardó"):
        recodificar(origen, destino, timeout=0.6, parar=threading.Event())
    assert gst_que_tarda[0].poll() is not None
    with pytest.raises(ErrorPieza, match="tardó"):                # y con el `subprocess.run` común
        recodificar(origen, destino, timeout=0.6)
    assert gst_que_tarda[1].poll() is not None


@pytest.fixture
def redirige(tmp_path):
    """Un servidor que contesta a todo PUT a /a con una redirección y cuenta lo que le llega."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    vistos = []

    class H(BaseHTTPRequestHandler):
        codigo = 307

        def log_message(self, *a):
            pass

        def do_PUT(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            vistos.append(self.path)
            self.send_response(self.server.codigo if self.path.startswith("/a") else 200)
            self.send_header("Location", "/b")
            self.send_header("Content-Length", "0")
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.daemon_threads = True
    srv.codigo = 307
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.02), daemon=True).start()
    srv.url, srv.vistos = f"http://127.0.0.1:{srv.server_address[1]}", vistos
    yield srv
    srv.shutdown()
    srv.server_close()


@pytest.mark.parametrize("codigo", [301, 302, 303, 307, 308])
def test_subir_no_sigue_redirecciones(tmp_path, redirige, codigo):
    archivo = tmp_path / "ab.opus"
    archivo.write_bytes(b"abc")
    redirige.codigo = codigo
    with pytest.raises(ErrorPieza) as e:
        subir(redirige.url + "/a?X-Amz-Signature=secreto", {"Content-Length": "3"}, archivo, 1000)
    assert str(codigo) in str(e.value) and "secreto" not in str(e.value)
    assert redirige.vistos == ["/a?X-Amz-Signature=secreto"]            # nunca llegó a /b


@pytest.mark.parametrize("url", ["file:///etc/hostname", "ftp://almacen/x", "gopher://almacen/x", "almacen/x"])
def test_subir_solo_a_http_o_https(tmp_path, url):
    archivo = tmp_path / "ab.opus"
    archivo.write_bytes(b"abc")
    with pytest.raises(ErrorPieza):
        subir(url, {"Content-Length": "3"}, archivo, 1000, abrir=lambda *a, **k: pytest.fail("no se abre"))


def test_subir_cierra_la_respuesta_de_error(tmp_path):
    archivo = tmp_path / "ab.opus"
    archivo.write_bytes(b"abc")
    cerrado = []

    class Fp:
        def read(self, *a):
            return b""

        def close(self):
            cerrado.append(True)

    def abrir(pedido, timeout=None):
        raise urllib.error.HTTPError(pedido.full_url, 403, "no", {}, Fp())

    with pytest.raises(ErrorPieza):
        subir("https://almacen/x", {"Content-Length": "3"}, archivo, 1000, abrir=abrir)
    assert cerrado
