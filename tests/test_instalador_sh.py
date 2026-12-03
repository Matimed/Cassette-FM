"""instalar.sh y sus funciones (scripts/lib/instalador.sh): la distro, los paquetes y los elementos de GStreamer.

Cada prueba carga la biblioteca con `source` y delante del PATH real pone comandos falsos (dpkg, pacman, gst-inspect-1.0):
no se instala ni se consulta nada del sistema."""
import os
import shutil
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
    assert "gstreamer1.0-libav" in apt            # decodifica los .m4a (AAC) al recodificar las piezas
    assert "xdg-utils" in apt

    falsos = tmp_path / "falsos"
    _falso(falsos, "pacman", '[ "$2" != pulseaudio ]')       # pulseaudio no está instalado
    sin_pulseaudio = _correr(tmp_path, "paquetes_de pacman").stdout.split()
    assert "pipewire-pulse" in sin_pulseaudio
    assert "gst-plugins-good" in sin_pulseaudio
    assert "gst-libav" in sin_pulseaudio

    _falso(falsos, "pacman", "exit 0")                       # pulseaudio sí está
    assert "pipewire-pulse" not in _correr(tmp_path, "paquetes_de pacman").stdout.split()


def test_paquetes_faltantes(tmp_path):
    _falso(tmp_path / "falsos", "dpkg-query", '[ "$3" = mpv ] && echo "install ok installed"; exit 0')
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


# --- instalar.sh de punta a punta: una copia mínima del proyecto con los scripts hijos y el comando `cassette` falsos ---

HERRAMIENTAS = ("env", "bash", "sed", "tr", "grep", "rm", "basename", "dirname", "cat", "mkdir")


class Instalacion:
    """El proyecto mínimo (instalar.sh y sus bibliotecas reales; instalar-radio.sh y `cassette` falsos) con PATH, HOME y XDG propios."""

    def __init__(self, raiz: Path, instalados: str = "", elementos_que_faltan: str = "", con_gst_inspect: bool = True,
                 sudo_falla: bool = False, python: str = "", distro: str = "ubuntu", entrada: str = "",
                 entorno_extra: dict | None = None):
        raiz.mkdir(parents=True, exist_ok=True)
        self.repo = raiz / "proyecto"
        self.log = raiz / "log"
        self.log.touch()
        (self.repo / "scripts" / "lib").mkdir(parents=True)
        shutil.copy(INSTALAR, self.repo / "instalar.sh")
        for biblioteca in ("comun.sh", "instalador.sh"):
            shutil.copy(REPO / "scripts" / "lib" / biblioteca, self.repo / "scripts" / "lib" / biblioteca)
        _falso(self.repo / "scripts", "instalar-radio.sh", 'echo "instalar-radio silenciada=${CASSETTE_SIN_AVISO_PATH:-no}" >> "$LOG"')
        _falso(self.repo / ".venv" / "bin", "cassette", 'echo "cassette $*" >> "$LOG"')
        _falso(self.repo / "scripts", "instalar-wayland.sh", 'echo "instalar-wayland" >> "$LOG"')
        self.entrada = entrada
        (raiz / "os-release").write_text(f"ID={distro}\n")

        falsos = raiz / "falsos"
        for herramienta in HERRAMIENTAS:
            (falsos).mkdir(exist_ok=True)
            (falsos / herramienta).symlink_to(shutil.which(herramienta))
        _falso(falsos, "sudo", 'echo "sudo $*" >> "$LOG"' + ("; exit 1" if sudo_falla else ""))
        _falso(falsos, "uname", "echo x86_64")
        _falso(falsos, "dpkg-query", f'case " {instalados} " in *" $3 "*) echo "install ok installed";; esac; exit 0')
        _falso(falsos, "pacman", f'case " {instalados} " in *" $2 "*|*" $3 "*) exit 0;; esac; exit 1')
        if python:
            _falso(falsos, "python3", f'[ "$1" = --version ] && echo "Python {python}" && exit 0; exit 1')
        if con_gst_inspect:
            _falso(falsos, "gst-inspect-1.0", f'case " {elementos_que_faltan} " in *" $2 "*) exit 1;; esac')

        self.entorno = {
            "PATH": str(falsos), "HOME": str(raiz / "home"), "LOG": str(self.log), "XDG_CACHE_HOME": str(raiz / "cache"),
            "CASSETTE_OS_RELEASE": str(raiz / "os-release"), **(entorno_extra or {}),
        }
        (raiz / "home").mkdir()

    def correr(self) -> subprocess.CompletedProcess:
        return subprocess.run([str(self.repo / "instalar.sh")], capture_output=True, text=True, env=self.entorno,
                              input=self.entrada)

    def lineas(self) -> list[str]:
        return self.log.read_text().splitlines()


def test_instalar_sh_con_todo_hecho_no_usa_sudo_y_sigue_con_el_asistente(tmp_path):
    todos = " ".join(subprocess.run(
        ["bash", "-c", f"source {BIBLIOTECA}; paquetes_de apt"], capture_output=True, text=True).stdout.split())
    instalacion = Instalacion(tmp_path, instalados=todos)
    resultado = instalacion.correr()
    assert resultado.returncode == 0, resultado.stderr
    assert instalacion.lineas() == ["instalar-radio silenciada=1", "cassette setup"]
    assert resultado.stdout.count("no está en tu PATH") == 1       # el aviso es solo el de instalar.sh


def test_instalar_sh_actualiza_apt_antes_de_instalar_y_lo_dice(tmp_path):
    instalacion = Instalacion(tmp_path, instalados="git")
    resultado = instalacion.correr()
    assert resultado.returncode == 0, resultado.stderr
    lineas = instalacion.lineas()
    assert lineas[0] == "sudo apt update"
    assert lineas[1].startswith("sudo apt install -y ") and "mpv" in lineas[1] and "git" not in lineas[1].split()
    assert lineas[-1] == "cassette setup"
    assert "mpv" in resultado.stdout       # antes de pedir sudo dice qué instala


def test_instalar_sh_si_sudo_falla_corta_con_un_aviso(tmp_path):
    instalacion = Instalacion(tmp_path, sudo_falla=True)
    resultado = instalacion.correr()
    assert resultado.returncode == 1
    assert "no se pudieron instalar los paquetes" in resultado.stderr
    assert "cassette setup" not in instalacion.lineas()


def test_instalar_sh_si_sigue_faltando_un_elemento_de_gstreamer_corta_y_lo_nombra(tmp_path):
    todos = subprocess.run(
        ["bash", "-c", f"source {BIBLIOTECA}; paquetes_de apt"], capture_output=True, text=True).stdout.split()
    instalacion = Instalacion(tmp_path, instalados=" ".join(todos), elementos_que_faltan="lamemp3enc")
    cache = tmp_path / "cache" / "gstreamer-1.0"
    cache.mkdir(parents=True)
    resultado = instalacion.correr()
    assert resultado.returncode == 1
    assert "lamemp3enc" in resultado.stderr
    assert not cache.exists()
    assert instalacion.lineas() == ["sudo apt install --reinstall -y gstreamer1.0-plugins-base gstreamer1.0-plugins-good"]
    assert "gstreamer1.0-plugins-good" in resultado.stdout       # dice qué reinstala antes de pedir sudo


def test_instalar_sh_sin_gst_inspect_lo_dice_en_vez_de_listar_los_elementos(tmp_path):
    todos = subprocess.run(
        ["bash", "-c", f"source {BIBLIOTECA}; paquetes_de apt"], capture_output=True, text=True).stdout.split()
    instalacion = Instalacion(tmp_path, instalados=" ".join(todos), con_gst_inspect=False)
    resultado = instalacion.correr()
    assert resultado.returncode == 1
    assert "falta gst-inspect-1.0" in resultado.stderr
    assert "pulsesrc" not in resultado.stderr
    assert instalacion.lineas() == []


def test_instalar_sh_con_un_python_viejo_corta_antes_de_los_paquetes(tmp_path):
    instalacion = Instalacion(tmp_path, python="3.10.12")
    resultado = instalacion.correr()
    assert resultado.returncode == 1
    assert "Hace falta Python 3.12 o más nuevo (tenés 3.10.12)" in resultado.stderr
    assert "Ubuntu 24.04" in resultado.stderr
    assert instalacion.lineas() == []       # sin sudo ni nada


def _todos(familia: str) -> str:
    return subprocess.run(
        ["bash", "-c", f"source {BIBLIOTECA}; paquetes_de {familia}"], capture_output=True, text=True).stdout.replace("\n", " ")


def test_instalar_sh_en_arch_sincroniza_con_syu_nunca_sy(tmp_path):
    instalacion = Instalacion(tmp_path, distro="arch", instalados="git")
    resultado = instalacion.correr()
    assert resultado.returncode == 0, resultado.stderr
    primera = instalacion.lineas()[0]
    assert primera.startswith("sudo pacman -Syu --needed --noconfirm ") and "mpv" in primera
    assert not any(" -Sy " in linea for linea in instalacion.lineas())


def test_instalar_sh_en_arch_reinstala_plugins_con_s_si_ya_sincronizo_y_con_syu_si_no(tmp_path):
    # ya sincronizó en el paso 1: los plugins se reinstalan con -S
    sincronizado = Instalacion(tmp_path / "a", instalados="git", distro="arch", elementos_que_faltan="lamemp3enc")
    assert sincronizado.correr().returncode == 1
    assert sincronizado.lineas()[-1] == "sudo pacman -S --noconfirm gst-plugins-base gst-plugins-good"
    # nada faltaba: no sincronizó, así que la reinstalación lo hace
    sin_sincronizar = Instalacion(tmp_path / "b", instalados=_todos("pacman"), distro="arch", elementos_que_faltan="lamemp3enc")
    assert sin_sincronizar.correr().returncode == 1
    assert sin_sincronizar.lineas() == ["sudo pacman -Syu --noconfirm gst-plugins-base gst-plugins-good"]


def test_aviso_de_path_se_puede_silenciar(tmp_path):
    comun = REPO / "scripts" / "lib" / "comun.sh"
    base = f'repo={REPO}; source {comun}; PATH=/usr/bin:/bin; '
    entorno = {"HOME": str(tmp_path), "PATH": os.environ["PATH"]}
    con = subprocess.run(["bash", "-c", base + "avisar_si_falta_en_el_path"], capture_output=True, text=True, env=entorno)
    assert "no está en tu PATH" in con.stdout
    sin = subprocess.run(["bash", "-c", base + "avisar_si_falta_en_el_path"], capture_output=True, text=True,
                         env={**entorno, "CASSETTE_SIN_AVISO_PATH": "1"})
    assert sin.stdout == ""


def _todos_los_paquetes() -> str:
    return " ".join(subprocess.run(
        ["bash", "-c", f"source {BIBLIOTECA}; paquetes_de apt"], capture_output=True, text=True).stdout.split())


def test_instalar_sh_en_wayland_ofrece_integrar_el_escritorio(tmp_path):
    hyprland = {"XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "Hyprland"}
    for i, (entrada, integra) in enumerate((("\n", True), ("s\n", True), ("n\n", False), ("", False))):
        instalacion = Instalacion(tmp_path / f"caso{i}", instalados=_todos_los_paquetes(), entrada=entrada,
                                  entorno_extra=hyprland)
        resultado = instalacion.correr()
        assert resultado.returncode == 0, resultado.stderr
        lineas = instalacion.lineas()
        assert ("instalar-wayland" in lineas) is integra, (entrada, lineas)
        assert lineas[-1] == "cassette setup"


def test_instalar_sh_no_ofrece_wayland_en_x11_ni_en_cinnamon(tmp_path):
    for i, extra in enumerate(({"XDG_SESSION_TYPE": "x11", "XDG_CURRENT_DESKTOP": "GNOME"},
                               {"XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "X-Cinnamon"})):
        instalacion = Instalacion(tmp_path / f"caso{i}", instalados=_todos_los_paquetes(), entrada="\n",
                                  entorno_extra=extra)
        resultado = instalacion.correr()
        assert resultado.returncode == 0, resultado.stderr
        assert "instalar-wayland" not in instalacion.lineas()


def test_instalar_sh_si_falla_la_integracion_sigue_con_el_asistente(tmp_path):
    instalacion = Instalacion(tmp_path, instalados=_todos_los_paquetes(), entrada="\n",
                              entorno_extra={"XDG_SESSION_TYPE": "wayland"})
    _falso(instalacion.repo / "scripts", "instalar-wayland.sh", 'echo "instalar-wayland" >> "$LOG"; exit 1')
    resultado = instalacion.correr()
    assert resultado.returncode == 0, resultado.stderr
    assert instalacion.lineas()[-2:] == ["instalar-wayland", "cassette setup"]
    assert "scripts/instalar-wayland.sh" in resultado.stdout


# --- los paquetes del dial de logos (GTK3), en Wayland fuera de Cinnamon ---

DIAL_APT = "python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-gtklayershell-0.1"
DIAL_PACMAN = "python-gobject python-cairo gtk3 gtk-layer-shell"
WAYLAND = {"XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "Hyprland"}


def test_paquetes_del_dial(tmp_path):
    assert _correr(tmp_path, "paquetes_dial_de apt").stdout.split() == DIAL_APT.split()
    assert _correr(tmp_path, "paquetes_dial_de pacman").stdout.split() == DIAL_PACMAN.split()
    assert _correr(tmp_path, "paquetes_dial_de otra").stdout == ""


def test_instalar_sh_en_wayland_instala_los_paquetes_del_dial(tmp_path):
    instalacion = Instalacion(tmp_path, instalados=_todos_los_paquetes(), entrada="\n", entorno_extra=WAYLAND)
    resultado = instalacion.correr()
    assert resultado.returncode == 0, resultado.stderr
    lineas = instalacion.lineas()
    instalar = f"sudo apt install -y {DIAL_APT}"
    assert instalar in lineas and lineas.index(instalar) < lineas.index("instalar-wayland")
    assert "dial de logos" in resultado.stdout


def test_instalar_sh_con_los_paquetes_del_dial_no_usa_sudo(tmp_path):
    instalacion = Instalacion(tmp_path, instalados=_todos_los_paquetes() + " " + DIAL_APT, entrada="\n",
                              entorno_extra=WAYLAND)
    assert instalacion.correr().returncode == 0
    assert not any(l.startswith("sudo") for l in instalacion.lineas())


def test_instalar_sh_si_fallan_los_paquetes_del_dial_sigue(tmp_path):
    instalacion = Instalacion(tmp_path, instalados=_todos_los_paquetes(), entrada="\n", entorno_extra=WAYLAND,
                              sudo_falla=True)
    resultado = instalacion.correr()
    assert resultado.returncode == 0, resultado.stderr
    assert instalacion.lineas()[-2:] == ["instalar-wayland", "cassette setup"]
    assert "dial de la terminal" in resultado.stdout


def test_instalar_sh_sin_integrar_no_instala_los_paquetes_del_dial(tmp_path):
    instalacion = Instalacion(tmp_path, instalados=_todos_los_paquetes(), entrada="n\n", entorno_extra=WAYLAND)
    assert instalacion.correr().returncode == 0
    assert not any(l.startswith("sudo") for l in instalacion.lineas())


def test_instalar_sh_en_arch_instala_los_paquetes_del_dial_con_syu(tmp_path):
    todos = " ".join(subprocess.run(["bash", "-c", f"source {BIBLIOTECA}; paquetes_de pacman"],
                                    capture_output=True, text=True).stdout.split())
    instalacion = Instalacion(tmp_path, instalados=todos + " pulseaudio", entrada="\n", entorno_extra=WAYLAND,
                              distro="arch")
    assert instalacion.correr().returncode == 0
    assert f"sudo pacman -Syu --needed --noconfirm {DIAL_PACMAN}" in instalacion.lineas()


def test_elementos_gst_incluye_los_de_la_recodificacion_de_piezas(tmp_path):
    """subida_piezas.comando_opus usa estos elementos: sin ellos el instalador tiene que avisar."""
    falsos = tmp_path / "falsos"
    _falso(falsos, "gst-inspect-1.0", 'case "$2" in opusenc|oggmux|decodebin|filesrc|filesink|avdec_aac) exit 1;; esac')
    assert _correr(tmp_path, "elementos_gst_faltantes").stdout.split() == [
        "opusenc", "oggmux", "decodebin", "filesrc", "filesink", "avdec_aac"]


def test_plugins_gst_de_suma_libav_solo_si_falta_avdec_aac(tmp_path):
    falsos = tmp_path / "falsos"
    _falso(falsos, "gst-inspect-1.0", "exit 0")
    assert _correr(tmp_path, "plugins_gst_de apt").stdout.split() == ["gstreamer1.0-plugins-base", "gstreamer1.0-plugins-good"]
    assert _correr(tmp_path, "plugins_gst_de pacman").stdout.split() == ["gst-plugins-base", "gst-plugins-good"]
    _falso(falsos, "gst-inspect-1.0", 'case "$2" in avdec_aac) exit 1;; esac')     # `--exists avdec_aac`
    assert _correr(tmp_path, "plugins_gst_de apt").stdout.split() == [
        "gstreamer1.0-plugins-base", "gstreamer1.0-plugins-good", "gstreamer1.0-libav"]
    assert _correr(tmp_path, "plugins_gst_de pacman").stdout.split() == [
        "gst-plugins-base", "gst-plugins-good", "gst-libav"]
