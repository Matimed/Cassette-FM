"""Volumen parejo entre temas locales: una ganancia por tema, calculada una sola vez y en segundo plano.

Cada tema se mide (sonoridad integrada en LUFS y pico real en dBTP) con ffmpeg `ebur128`, o se toma de sus tags
ReplayGain si los trae. El resultado vive en la caché de la biblioteca (`duraciones.json`), junto a la duración, y vale
mientras el archivo no cambie. Al cargar el tema en mpv, el reproductor le pide a `Normalizador.ganancia` los dB que lo
llevan a `OBJETIVO_LUFS` sin pasar de `TECHO_PICO_DBTP`; un tema sin datos suena tal cual.
"""
import logging
import math
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from pathlib import Path

import mutagen

from cassette_fm import biblioteca
from cassette_fm.biblioteca import Estacion, Pista

_log = logging.getLogger("cassette_fm")

OBJETIVO_LUFS = -14.0          # a lo que se lleva cada tema (lo habitual de las plataformas de streaming)
TECHO_PICO_DBTP = -1.0         # el pico real de un tema ya ganado no pasa de acá
REFERENCIA_REPLAYGAIN_LUFS = -18.0     # ReplayGain 2.0: la ganancia de los tags lleva el tema a -18 LUFS
MAX_GANANCIA_DB = 12.0         # topes de sensatez: una medición absurda (un tema casi mudo) no dispara el volumen
MIN_GANANCIA_DB = -20.0
TIMEOUT_MEDICION = 600         # segundos por tema

_NUMERO = r"(-?\d+(?:\.\d+)?|-?inf)"
_INTEGRADA = re.compile(r"\bI:\s+" + _NUMERO + r"\s+LUFS")
_PICO = re.compile(r"\bPeak:\s+" + _NUMERO + r"\s+dBFS")


def ganancia_db(lufs: float, pico: float) -> float:
    """Los dB que llevan un tema de `lufs` y `pico` (dBTP) a -14 LUFS sin que su pico pase de -1 dBTP."""
    ganancia = min(OBJETIVO_LUFS - lufs, TECHO_PICO_DBTP - pico)
    return max(MIN_GANANCIA_DB, min(MAX_GANANCIA_DB, ganancia))


def _flotante(texto: str) -> float | None:
    try:
        valor = float(texto)
    except ValueError:
        return None
    return valor if math.isfinite(valor) else None


def _matar(proc: subprocess.Popen) -> None:
    proc.kill()
    try:
        proc.communicate(timeout=5)
    except Exception:
        pass


def medir_ffmpeg(ruta: Path, ffmpeg: str | None = None, parar: threading.Event | None = None
                 ) -> tuple[float, float] | None:
    """`(LUFS integrados, pico real en dBTP)` del archivo, medidos con ffmpeg `ebur128` a la menor prioridad de CPU y de
    disco; None si ffmpeg falla, tarda demasiado, `parar` se activa (se lo mata en el acto) o el audio no tiene sonoridad
    medible (silencio). `FileNotFoundError` si no hay ffmpeg."""
    ffmpeg = ffmpeg or shutil.which("ffmpeg")
    if not ffmpeg:
        raise FileNotFoundError("ffmpeg")
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-threads", "1", "-i", str(ruta), "-vn",
           "-af", "ebur128=peak=true", "-f", "null", "-"]
    ionice = shutil.which("ionice")
    if ionice:
        cmd = [ionice, "-c", "3", *cmd]
    nice = shutil.which("nice")
    if nice:
        cmd = [nice, "-n", "19", *cmd]
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            text=True, errors="replace")
    limite = time.monotonic() + TIMEOUT_MEDICION
    while True:
        try:
            _, stderr = proc.communicate(timeout=0.25)
            break
        except subprocess.TimeoutExpired:
            if parar is not None and parar.is_set():
                _matar(proc)
                return None
            if time.monotonic() >= limite:
                _log.warning("ffmpeg tardó demasiado en medir %s", ruta)
                _matar(proc)
                return None
    if proc.returncode != 0:
        return None
    # lo que cuenta es el resumen del final: antes hay una línea de progreso por cada tanda de audio
    texto = stderr.rsplit("Summary:", 1)[-1] if "Summary:" in stderr else ""
    integrada, pico = _INTEGRADA.search(texto), _PICO.search(texto)
    if integrada is None or pico is None:
        return None
    lufs, pico_db = _flotante(integrada.group(1)), _flotante(pico.group(1))
    if lufs is None or pico_db is None:
        return None
    return lufs, pico_db


def _tag_rg(tags, nombre: str) -> str | None:
    """El texto del tag ReplayGain `nombre` ("track_gain") en ID3 (TXXX), Vorbis/FLAC o MP4, o None."""
    if tags is None:
        return None
    clave = f"replaygain_{nombre}"
    for k in list(tags.keys()):
        k_ = str(k)
        if k_.lower() in (clave, f"txxx:{clave}", f"----:com.apple.itunes:{clave}"):
            valor = tags[k]
            valor = getattr(valor, "text", valor)
            if isinstance(valor, (list, tuple)):
                valor = valor[0] if valor else None
            if isinstance(valor, bytes):
                valor = valor.decode("utf-8", "replace")
            return str(valor) if valor is not None else None
    return None


def leer_replaygain(ruta: Path) -> tuple[float, float] | None:
    """`(LUFS, pico en dB)` equivalentes a los tags REPLAYGAIN_TRACK_GAIN/PEAK del archivo, o None si no los trae. Sin el
    pico se supone el peor caso (0 dBFS), que solo deja subir hasta -1 dB."""
    try:
        f = mutagen.File(ruta)
        gain = _tag_rg(f.tags if f is not None else None, "track_gain")
    except Exception:
        return None
    ganancia = _flotante(re.sub(r"(?i)\s*db\s*$", "", gain).strip()) if gain else None
    if ganancia is None:
        return None
    pico_lineal = _flotante(_tag_rg(f.tags, "track_peak") or "")
    pico = 20 * math.log10(pico_lineal) if pico_lineal and pico_lineal > 0 else 0.0
    return REFERENCIA_REPLAYGAIN_LUFS - ganancia, pico


class Normalizador:
    """Mide en segundo plano los temas locales que no tienen ganancia en la caché y la entrega al reproductor."""

    def __init__(self, cache: Path, medir: Callable[[Path], tuple[float, float] | None] | None = None,
                 leer_tags: Callable[[Path], tuple[float, float] | None] = leer_replaygain):
        self._cache = Path(cache)
        self._parar = threading.Event()
        self._medir = medir or (lambda ruta: medir_ffmpeg(ruta, parar=self._parar))
        self._leer_tags = leer_tags
        self._lock = threading.Lock()
        self._ganancias: dict[str, float] = {}     # str(ruta) -> dB
        self._pendientes: deque[Path] = deque()
        self._hilo: threading.Thread | None = None
        self._avisado_sin_ffmpeg = False

    def ganancia(self, pista: Pista) -> float:
        """Los dB a aplicarle a `pista` al cargarla; 0 si no es un tema local o todavía no hay datos."""
        if pista.fuente != "local" or pista.ruta is None:
            return 0.0
        with self._lock:
            return self._ganancias.get(str(pista.ruta), 0.0)

    def ganancia_de_pieza(self, ruta: Path) -> float:
        """Los dB de un tema que se va a recodificar como pieza (ver ventana_piezas.py). Si todavía no está medido se lo
        mide ahora, en el hilo de quien pide (la ventana, que de todos modos recodifica): una pieza sube una sola vez y
        quien escucha la cadena la toca tal cual. 0 si no se puede medir."""
        with self._lock:
            ganancia = self._ganancias.get(str(ruta))
        if ganancia is not None:
            return ganancia
        try:
            self._procesar(Path(ruta))
        except Exception:
            _log.warning("no se pudo medir un tema para su pieza: sale sin normalizar", exc_info=True)
        with self._lock:
            return self._ganancias.get(str(ruta), 0.0)

    def ver(self, estaciones: Sequence[Estacion]) -> None:
        """Lo que dejó el escaneo: toma de la caché la ganancia de los temas que ya la tienen y deja en cola, para el
        hilo de fondo, los que no (salvo los marcados como imposibles de medir). Vuelve enseguida."""
        rutas = dict.fromkeys(p.ruta for e in estaciones if e.fuente == "carpeta" for p in e.pistas
                              if p.fuente == "local" and p.ruta is not None)
        datos = biblioteca.leer_cache(self._cache)
        ganancias: dict[str, float] = {}
        pendientes: deque[Path] = deque()
        for ruta in rutas:
            entrada = datos.get(str(ruta))
            if not isinstance(entrada, dict):
                continue
            lufs, pico = entrada.get("lufs"), entrada.get("pico")
            if all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (lufs, pico)):
                ganancias[str(ruta)] = ganancia_db(lufs, pico)
            elif not entrada.get("sin_ganancia"):
                pendientes.append(ruta)
        with self._lock:
            self._ganancias = ganancias
            self._pendientes = pendientes
            if pendientes and not self._parar.is_set() and self._hilo is None:
                self._hilo = threading.Thread(target=self._trabajar, daemon=True, name="normalizador")
                self._hilo.start()

    def detener(self) -> None:
        self._parar.set()
        with self._lock:
            hilo = self._hilo
        if hilo is not None and hilo is not threading.current_thread():
            hilo.join(timeout=5)

    def _siguiente(self) -> Path | None:
        """El próximo tema a medir; sin más, el hilo se da de baja en el mismo momento (bajo el lock, para que un `ver`
        que llega justo después arranque otro en vez de dejar sus temas sin atender)."""
        with self._lock:
            if self._pendientes:
                return self._pendientes.popleft()
            self._hilo = None
            return None

    def _trabajar(self) -> None:
        try:
            while not self._parar.is_set():
                ruta = self._siguiente()
                if ruta is None:
                    return
                try:
                    if not self._procesar(ruta):
                        return
                except Exception:
                    _log.exception("no se pudo normalizar %s", ruta)
        finally:
            with self._lock:
                if self._hilo is threading.current_thread():
                    self._hilo = None

    def _procesar(self, ruta: Path) -> bool:
        """Mide un tema y guarda el resultado. False si no hay ffmpeg (no tiene sentido seguir con los demás)."""
        try:
            st = ruta.stat()
        except OSError:
            return True
        medida = None
        try:
            medida = self._leer_tags(ruta)
            if medida is None:
                medida = self._medir(ruta)
        except FileNotFoundError:
            if not self._avisado_sin_ffmpeg:
                self._avisado_sin_ffmpeg = True
                _log.warning("no hay ffmpeg: los temas sin tags ReplayGain suenan sin normalizar (instalá ffmpeg y se "
                             "miden solos en el próximo escaneo)")
            return False
        if self._parar.is_set():
            return False        # se cortó por el apagado (la medición salió None sin que el tema esté "roto")
        campos = {"lufs": medida[0], "pico": medida[1]} if medida is not None else {"sin_ganancia": True}
        if biblioteca.anotar_ganancia(self._cache, ruta, st.st_mtime_ns, st.st_size, campos) and medida is not None:
            with self._lock:
                self._ganancias[str(ruta)] = ganancia_db(*medida)
        return True
