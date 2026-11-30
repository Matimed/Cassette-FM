"""instalar.sh y sus funciones (scripts/lib/instalador.sh): la distro, los paquetes y los elementos de GStreamer.

Cada prueba carga la biblioteca con `source` y delante del PATH real pone comandos falsos (dpkg, pacman, gst-inspect-1.0):
no se instala ni se consulta nada del sistema."""
import os
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BIBLIOTECA = REPO / "scripts" / "lib" / "instalador.sh"
INSTALAR = REPO / "instalar.sh"


def _falso(carpeta: Path, nombre: str, cuerpo: str) -> None:
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / nombre
    ruta.write_text("#!/bin/sh\n" + cuerpo + "\n")
    ruta.chmod(0o755)


def _correr(tmp_path: Path, orden: str) -> subprocess.CompletedProcess:
    entorno = {**os.environ, "PATH": f"{tmp_path / 'falsos'}:{os.environ['PATH']}"}
    return subprocess.run(
        ["bash", "-c", f"source {BIBLIOTECA}; {orden}"],
        capture_output=True, text=True, env=entorno, cwd=REPO,
    )


def _familia(tmp_path: Path, os_release: str) -> str:
    archivo = tmp_path / "os-release"
    archivo.write_text(os_release)
    resultado = _correr(tmp_path, f"familia_distro {archivo}")
    assert resultado.returncode == 0, resultado.stderr
    return resultado.stdout.strip()


def test_familia_y_paquetes(tmp_path):
    assert _familia(tmp_path, 'ID=linuxmint\nID_LIKE="ubuntu debian"\n') == "apt"
    assert _familia(tmp_path, "ID=debian\n") == "apt"
    assert _familia(tmp_path, "ID=arch\n") == "pacman"
    assert _familia(tmp_path, "ID=cachyos\nID_LIKE=arch\n") == "pacman"
    assert _familia(tmp_path, "ID=fedora\n") == "otra"

    apt = _correr(tmp_path, "paquetes_de apt").stdout.split()
    assert "gstreamer1.0-plugins-good" in apt
    assert "xdg-utils" in apt

    falsos = tmp_path / "falsos"
    _falso(falsos, "pacman", '[ "$2" != pulseaudio ]')       # pulseaudio no está instalado
    sin_pulseaudio = _correr(tmp_path, "paquetes_de pacman").stdout.split()
    assert "pipewire-pulse" in sin_pulseaudio
    assert "gst-plugins-good" in sin_pulseaudio

    _falso(falsos, "pacman", "exit 0")                       # pulseaudio sí está
    assert "pipewire-pulse" not in _correr(tmp_path, "paquetes_de pacman").stdout.split()


def test_paquetes_faltantes(tmp_path):
    _falso(tmp_path / "falsos", "dpkg", '[ "$2" = mpv ]')
    faltantes = _correr(tmp_path, "paquetes_faltantes apt").stdout.split()
    assert "mpv" not in faltantes
    assert "curl" in faltantes


def test_elementos_gst_faltantes(tmp_path):
    falsos = tmp_path / "falsos"
    _falso(falsos, "gst-inspect-1.0", 'case "$2" in pulsesrc|lamemp3enc) exit 1;; esac')
    assert _correr(tmp_path, "elementos_gst_faltantes").stdout == "pulsesrc\nlamemp3enc\n"

    _falso(falsos, "gst-inspect-1.0", "exit 0")
    assert _correr(tmp_path, "elementos_gst_faltantes").stdout == ""


def test_instalar_sh_tiene_sintaxis_valida():
    for archivo in (INSTALAR, BIBLIOTECA):
        assert subprocess.run(["bash", "-n", str(archivo)]).returncode == 0
    assert os.access(INSTALAR, os.X_OK)


def test_instalar_sh_termina_en_el_asistente():
    lineas = INSTALAR.read_text().splitlines()
    exec_final = [i for i, linea in enumerate(lineas) if linea.startswith("exec ") and 'cassette" setup' in linea]
    assert exec_final
    radio = [i for i, linea in enumerate(lineas) if "instalar-radio.sh" in linea]
    assert radio and radio[0] < exec_final[0]
