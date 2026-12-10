import json
import os
import threading
import time
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TXXX

from cassette_fm import biblioteca, normalizacion
from cassette_fm.biblioteca import Estacion, Pista, escanear_carpetas
from cassette_fm.normalizacion import Normalizador, ganancia_db, leer_replaygain, medir_ffmpeg

RESUMEN = """\
[Parsed_ebur128_0 @ 0x55d0] Summary:

  Integrated loudness:
    I:         -11.4 LUFS
    Threshold: -21.8 LUFS

  Loudness range:
    LRA:         6.3 LU
    LRA threshold: -31.8 LUFS
    LRA low:   -15.1 LUFS
    LRA high:   -8.8 LUFS

  True peak:
    Peak:       -0.4 dBFS
"""


def test_ganancia_lleva_a_menos_14_lufs():
    assert ganancia_db(-20.0, -10.0) == pytest.approx(6.0)
    assert ganancia_db(-9.0, -1.0) == pytest.approx(-5.0)


def test_ganancia_no_deja_pasar_el_pico_de_menos_1_dbtp():
    # hacen falta +8 dB para el nivel, pero el pico (-3) solo deja subir 2
    assert ganancia_db(-22.0, -3.0) == pytest.approx(2.0)


def test_ganancia_esta_acotada():
    assert ganancia_db(-60.0, -50.0) == normalizacion.MAX_GANANCIA_DB
    assert ganancia_db(10.0, 5.0) == normalizacion.MIN_GANANCIA_DB


def _ffmpeg_falso(tmp_path, stderr="", codigo=0, antes=""):
    """Un ejecutable que hace de ffmpeg: anota sus argumentos en `args.txt`, escribe `stderr` y sale con `codigo`."""
    salida = tmp_path / "salida.txt"
    salida.write_text(stderr)
    script = tmp_path / "ffmpeg-falso"
    script.write_text("#!/bin/sh\n" + f'printf "%s\\n" "$@" > "{tmp_path}/args.txt"\n{antes}\ncat "{salida}" >&2\nexit {codigo}\n')
    script.chmod(0o755)
    return str(script)


def test_medir_ffmpeg_lee_la_sonoridad_y_el_pico_del_resumen(tmp_path):
    ffmpeg = _ffmpeg_falso(tmp_path, RESUMEN)
    ruta = tmp_path / "-raro 'a' $x;.mp3"
    assert medir_ffmpeg(ruta, ffmpeg=ffmpeg) == (-11.4, -0.4)
    args = (tmp_path / "args.txt").read_text().splitlines()      # sin shell: la ruta llega entera, tal cual
    assert "ebur128=peak=true" in args and args[args.index("-i") + 1] == str(ruta)


def test_medir_ffmpeg_corre_a_la_menor_prioridad_de_cpu_y_de_disco(monkeypatch, tmp_path):
    llamadas = []

    class Falso:
        def __init__(self, cmd, **kw):
            llamadas.append(cmd)
            self.returncode = 0

        def communicate(self, timeout=None):
            return "", RESUMEN

        def kill(self):
            pass

    monkeypatch.setattr(normalizacion.subprocess, "Popen", Falso)
    monkeypatch.setattr(normalizacion.shutil, "which", lambda n: f"/usr/bin/{n}")
    assert medir_ffmpeg(tmp_path / "a.mp3", ffmpeg="/usr/bin/ffmpeg") == (-11.4, -0.4)
    cmd = llamadas[0]
    assert cmd[:3] == ["/usr/bin/nice", "-n", "19"]
    assert cmd[3:7] == ["/usr/bin/ionice", "-c", "3", "/usr/bin/ffmpeg"]


def test_medir_ffmpeg_ignora_las_lineas_de_progreso_y_toma_el_ultimo_resumen(tmp_path):
    texto = "[Parsed_ebur128_0 @ 0x1] t: 0.1  I: -70.0 LUFS  LRA: 0.0 LU\n" + RESUMEN
    assert medir_ffmpeg(tmp_path / "a.mp3", ffmpeg=_ffmpeg_falso(tmp_path, texto)) == (-11.4, -0.4)


@pytest.mark.parametrize("codigo,salida", [(1, RESUMEN), (0, "sin resumen"),
                                           (0, RESUMEN.replace("-11.4 LUFS", "-inf LUFS"))])
def test_medir_ffmpeg_devuelve_none_si_falla_o_no_se_entiende(tmp_path, codigo, salida):
    assert medir_ffmpeg(tmp_path / "a.mp3", ffmpeg=_ffmpeg_falso(tmp_path, salida, codigo)) is None


def test_medir_ffmpeg_devuelve_none_si_se_pasa_del_tiempo(monkeypatch, tmp_path):
    monkeypatch.setattr(normalizacion, "TIMEOUT_MEDICION", 0.3)
    ffmpeg = _ffmpeg_falso(tmp_path, RESUMEN, antes="exec sleep 30")
    t = time.monotonic()
    assert medir_ffmpeg(tmp_path / "a.mp3", ffmpeg=ffmpeg) is None
    assert time.monotonic() - t < 5


def test_medir_ffmpeg_se_corta_al_pedir_parar(tmp_path):
    """Al apagar la radio no queda un ffmpeg huérfano midiendo: se lo mata enseguida."""
    parar = threading.Event()
    ffmpeg = _ffmpeg_falso(tmp_path, RESUMEN, antes=f'echo $$ > "{tmp_path}/pid.txt"; exec sleep 30')
    threading.Timer(0.3, parar.set).start()
    t = time.monotonic()
    assert medir_ffmpeg(tmp_path / "a.mp3", ffmpeg=ffmpeg, parar=parar) is None
    assert time.monotonic() - t < 5
    pid = int((tmp_path / "pid.txt").read_text())
    time.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_medir_ffmpeg_sin_ffmpeg_avisa_con_filenotfound(monkeypatch, tmp_path):
    monkeypatch.setattr(normalizacion.shutil, "which", lambda n: None)
    with pytest.raises(FileNotFoundError):
        medir_ffmpeg(tmp_path / "a.mp3")


def test_leer_replaygain_de_un_mp3(tmp_path, crear_mp3):
    p = crear_mp3(tmp_path / "a.mp3", 2, titulo="T")
    tags = ID3(p)
    tags.add(TXXX(encoding=3, desc="REPLAYGAIN_TRACK_GAIN", text=["-6.50 dB"]))
    tags.add(TXXX(encoding=3, desc="REPLAYGAIN_TRACK_PEAK", text=["0.891251"]))
    tags.save(p)
    lufs, pico = leer_replaygain(p)
    assert lufs == pytest.approx(-18.0 + 6.5)       # ReplayGain 2.0 apunta a -18 LUFS
    assert pico == pytest.approx(-1.0, abs=0.01)    # 20 log10(0,891251)


def test_leer_replaygain_sin_pico_supone_el_peor_caso(tmp_path, crear_mp3):
    p = crear_mp3(tmp_path / "a.mp3", 2)
    tags = ID3()
    tags.add(TXXX(encoding=3, desc="REPLAYGAIN_TRACK_GAIN", text=["+2.0 dB"]))
    tags.save(p)
    assert leer_replaygain(p) == (pytest.approx(-20.0), 0.0)


def test_leer_replaygain_sin_tags_o_ilegible_da_none(tmp_path, crear_mp3):
    assert leer_replaygain(crear_mp3(tmp_path / "a.mp3", 2, titulo="T")) is None
    roto = tmp_path / "roto.mp3"
    roto.write_text("basura")
    assert leer_replaygain(roto) is None
    assert leer_replaygain(tmp_path / "no-existe.mp3") is None


# ---- el normalizador ----

def _escanear(tmp_path, crear_mp3, n=3):
    raiz = tmp_path / "m"
    for i in range(n):
        crear_mp3(raiz / "E" / f"{i}.mp3", 1)
    cache = tmp_path / "cache.json"
    return escanear_carpetas([("E", raiz / "E")], cache), cache


def _esperar(condicion, segundos=5.0):
    limite = time.monotonic() + segundos
    while time.monotonic() < limite:
        if condicion():
            return True
        time.sleep(0.01)
    return condicion()


def _normalizador(cache, medir, leer_tags=lambda r: None):
    return Normalizador(cache, medir=medir, leer_tags=leer_tags)


def test_mide_cada_tema_una_vez_y_guarda_el_resultado_en_la_cache(tmp_path, crear_mp3):
    estaciones, cache = _escanear(tmp_path, crear_mp3)
    medidos = []
    n = _normalizador(cache, lambda r: (medidos.append(r), (-20.0, -10.0))[1])
    n.ver(estaciones)
    pistas = estaciones[0].pistas
    assert _esperar(lambda: all(n.ganancia(p) == pytest.approx(6.0) for p in pistas))
    n.detener()
    assert sorted(medidos) == sorted(p.ruta for p in pistas)
    datos = json.loads(cache.read_text())
    assert all(datos[str(p.ruta)]["lufs"] == -20.0 and datos[str(p.ruta)]["pico"] == -10.0 for p in pistas)
    # con la cache ya llena no se mide de nuevo (ni tras otro escaneo)
    medidos.clear()
    n2 = _normalizador(cache, lambda r: medidos.append(r))
    n2.ver(escanear_carpetas([("E", tmp_path / "m" / "E")], cache))
    assert n2.ganancia(pistas[0]) == pytest.approx(6.0)     # sale de la cache al instante
    time.sleep(0.1)
    n2.detener()
    assert medidos == []


def test_sin_datos_la_ganancia_es_cero(tmp_path, crear_mp3):
    estaciones, cache = _escanear(tmp_path, crear_mp3, 1)
    n = _normalizador(cache, lambda r: None)
    assert n.ganancia(estaciones[0].pistas[0]) == 0.0
    assert n.ganancia(Pista(None, 10, "x", fuente="spotify", uri="spotify:track:1")) == 0.0


def test_si_hay_tags_replaygain_se_usan_y_no_se_mide(tmp_path, crear_mp3):
    estaciones, cache = _escanear(tmp_path, crear_mp3, 1)
    medidos = []
    n = _normalizador(cache, lambda r: medidos.append(r), leer_tags=lambda r: (-20.0, -10.0))
    n.ver(estaciones)
    assert _esperar(lambda: n.ganancia(estaciones[0].pistas[0]) == pytest.approx(6.0))
    n.detener()
    assert medidos == []
    assert json.loads(cache.read_text())[str(estaciones[0].pistas[0].ruta)]["lufs"] == -20.0


def test_un_tema_que_falla_se_marca_y_no_se_reintenta(tmp_path, crear_mp3):
    estaciones, cache = _escanear(tmp_path, crear_mp3, 2)
    intentos = []

    def medir(r):
        intentos.append(r)
        return None if r.name == "0.mp3" else (-14.0, -3.0)

    n = _normalizador(cache, medir)
    n.ver(estaciones)
    sano = estaciones[0].pistas[1]
    assert _esperar(lambda: n.ganancia(sano) != 0.0 or len(intentos) == 2)
    n.detener()
    malo = estaciones[0].pistas[0]
    assert n.ganancia(malo) == 0.0
    assert json.loads(cache.read_text())[str(malo.ruta)]["sin_ganancia"] is True
    intentos.clear()
    n2 = _normalizador(cache, medir)
    n2.ver(estaciones)
    time.sleep(0.1)
    n2.detener()
    assert intentos == []


def test_si_el_archivo_cambia_se_vuelve_a_medir(tmp_path, crear_mp3):
    estaciones, cache = _escanear(tmp_path, crear_mp3, 1)
    n = _normalizador(cache, lambda r: (-20.0, -10.0))
    n.ver(estaciones)
    assert _esperar(lambda: n.ganancia(estaciones[0].pistas[0]) != 0.0)
    n.detener()
    crear_mp3(estaciones[0].pistas[0].ruta, 3)
    estaciones = escanear_carpetas([("E", tmp_path / "m" / "E")], cache)
    n2 = _normalizador(cache, lambda r: (-24.0, -20.0))
    n2.ver(estaciones)
    assert n2.ganancia(estaciones[0].pistas[0]) == 0.0      # lo viejo no vale
    assert _esperar(lambda: n2.ganancia(estaciones[0].pistas[0]) == pytest.approx(10.0))
    n2.detener()


def test_sin_ffmpeg_los_temas_quedan_sin_marcar_para_cuando_haya(tmp_path, crear_mp3, caplog):
    estaciones, cache = _escanear(tmp_path, crear_mp3, 2)

    def sin_ffmpeg(r):
        raise FileNotFoundError("ffmpeg")

    n = _normalizador(cache, sin_ffmpeg)
    n.ver(estaciones)
    time.sleep(0.2)
    n.detener()
    assert all(n.ganancia(p) == 0.0 for p in estaciones[0].pistas)
    assert "sin_ganancia" not in cache.read_text()
    assert sum("ffmpeg" in r.message for r in caplog.records) == 1


def test_no_pisa_lo_que_escribe_el_escaneo(tmp_path, crear_mp3):
    """Mientras el normalizador mide, un escaneo reescribe la cache: sus resultados no se pierden."""
    raiz = tmp_path / "m"
    for i in range(20):
        crear_mp3(raiz / "E" / f"{i}.mp3", 1)
    cache = tmp_path / "cache.json"
    estaciones = escanear_carpetas([("E", raiz / "E")], cache)
    n = _normalizador(cache, lambda r: (-20.0, -10.0))
    n.ver(estaciones)
    for _ in range(10):
        escanear_carpetas([("E", raiz / "E")], cache)
    assert _esperar(lambda: all(n.ganancia(p) != 0.0 for p in estaciones[0].pistas))
    n.detener()
    datos = json.loads(cache.read_text())
    assert all("lufs" in datos[str(p.ruta)] for p in estaciones[0].pistas)


def test_detener_corta_el_hilo_entre_temas(tmp_path, crear_mp3):
    estaciones, cache = _escanear(tmp_path, crear_mp3, 5)
    adentro = threading.Event()
    soltar = threading.Event()

    def medir(r):
        adentro.set()
        soltar.wait(5)
        return (-20.0, -10.0)

    n = _normalizador(cache, medir)
    n.ver(estaciones)
    assert adentro.wait(5)
    soltar.set()
    n.detener()
    assert n._hilo is None


def test_detener_mata_la_medicion_en_curso_y_no_marca_el_tema(tmp_path, crear_mp3):
    estaciones, cache = _escanear(tmp_path, crear_mp3, 2)
    adentro = threading.Event()
    n = None

    def medir(r):
        adentro.set()
        n._parar.wait(10)       # una medición larga que se corta al parar (como hace medir_ffmpeg)
        return None             # lo que devuelve medir_ffmpeg al matarlo

    n = _normalizador(cache, medir)
    n.ver(estaciones)
    assert adentro.wait(5)
    n.detener()
    assert n._hilo is None
    assert "sin_ganancia" not in cache.read_text()      # se cortó por el apagado: el tema no está "roto"



def test_ganancia_de_pieza_usa_la_medida_o_mide_en_el_momento(tmp_path, crear_mp3):
    """La ventana de piezas pide la ganancia de un tema que todavía puede no estar medido: se lo mide ahí mismo (una
    sola vez) en vez de subir la pieza sin normalizar."""
    estaciones, cache = _escanear(tmp_path, crear_mp3, 2)
    medidos = []
    n = _normalizador(cache, lambda r: (medidos.append(r), (-20.0, -10.0))[1])
    uno, otro = (p.ruta for p in estaciones[0].pistas)
    assert n.ganancia_de_pieza(uno) == pytest.approx(6.0)
    assert n.ganancia_de_pieza(uno) == pytest.approx(6.0)
    assert medidos == [uno]
    assert json.loads(cache.read_text())[str(uno)]["lufs"] == -20.0
    sin_ffmpeg = _normalizador(cache, lambda r: (_ for _ in ()).throw(FileNotFoundError()))
    assert sin_ffmpeg.ganancia_de_pieza(otro) == 0.0
    imposible = _normalizador(cache, lambda r: None)
    assert imposible.ganancia_de_pieza(otro) == 0.0
