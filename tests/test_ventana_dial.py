"""`cassette dial --ventana`: el dial en una terminal nueva (con la clase cassette-fm.dial, para que el compositor la
haga flotar) y, si ya está abierto, lo cierra. Solo se asume Wayland: ni la terminal ni el compositor."""
import shutil
import signal
import subprocess

import pytest

from cassette_fm import cli
from cassette_fm import ventana_dial as v

DIAL = ["/bin/cassette", "dial", "--en-ventana"]


def _hay(*nombres):
    return lambda n: f"/usr/bin/{n}" if n in nombres else None


# --- con qué terminal ---

def test_terminal_de_la_variable_primero():
    assert v.comando_terminal(DIAL, _hay("foot", "kitty", "xdg-terminal-exec"), "foot") == \
        ["/usr/bin/foot", "--app-id=cassette-fm.dial", *DIAL]


def test_terminal_de_la_variable_desconocida_va_con_e():
    assert v.comando_terminal(DIAL, _hay("raraterm"), "raraterm") == ["/usr/bin/raraterm", "-e", *DIAL]


def test_terminal_de_la_variable_con_ruta_y_argumentos():
    quien = lambda n: n if n == "/opt/kitty/bin/kitty" else None
    assert v.comando_terminal(DIAL, quien, "/opt/kitty/bin/kitty --single-instance") == \
        ["/opt/kitty/bin/kitty", "--class", "cassette-fm.dial", *DIAL]


def test_terminal_de_la_variable_que_no_existe_sigue_buscando():
    assert v.comando_terminal(DIAL, _hay("kitty"), "noexiste") == ["/usr/bin/kitty", "--class", "cassette-fm.dial", *DIAL]


def test_xdg_terminal_exec_antes_que_la_lista():
    assert v.comando_terminal(DIAL, _hay("xdg-terminal-exec", "kitty"), None) == \
        ["/usr/bin/xdg-terminal-exec", "--app-id=cassette-fm.dial", *DIAL]


def test_la_lista_en_orden_con_la_opcion_de_cada_una():
    assert v.comando_terminal(DIAL, _hay("kitty", "alacritty"), None)[0] == "/usr/bin/kitty"
    assert v.comando_terminal(DIAL, _hay("alacritty"), None) == \
        ["/usr/bin/alacritty", "--class", "cassette-fm.dial", "-e", *DIAL]
    assert v.comando_terminal(DIAL, _hay("ghostty"), None) == \
        ["/usr/bin/ghostty", "--class=cassette-fm.dial", "-e", *DIAL]
    assert v.comando_terminal(DIAL, _hay("wezterm"), None) == \
        ["/usr/bin/wezterm", "start", "--class", "cassette-fm.dial", "--", *DIAL]
    assert v.comando_terminal(DIAL, _hay("konsole"), None) == ["/usr/bin/konsole", "-e", *DIAL]
    assert v.comando_terminal(DIAL, _hay("gnome-terminal"), None) == ["/usr/bin/gnome-terminal", "--", *DIAL]


def test_sin_terminal():
    assert v.comando_terminal(DIAL, _hay(), None) is None


# --- el dial que ya está abierto ---

NUESTRO = b"/x/.venv/bin/python3\0/x/.venv/bin/cassette\0dial\0--en-ventana\0"


def test_dial_abierto_vivo_y_nuestro():
    assert v.dial_abierto("4242\n", lambda pid: NUESTRO if pid == 4242 else None) == 4242


def test_pid_ajeno_no_cuenta():
    # el dial se cerró sin borrar su archivo y el PID ahora es de otro proceso: no se toca
    assert v.dial_abierto("4242", lambda pid: b"/usr/bin/firefox\0") is None
    assert v.dial_abierto("4242", lambda pid: b"/x/cassette\0dial\0") is None       # un dial en la terminal común


def test_pid_muerto_basura_o_sin_archivo():
    assert v.dial_abierto("4242", lambda pid: None) is None
    assert v.dial_abierto("hola", lambda pid: NUESTRO) is None
    assert v.dial_abierto(None, lambda pid: NUESTRO) is None


def test_ruta_pid(tmp_path):
    assert v.ruta_pid(str(tmp_path)) == tmp_path / "cassette-fm" / "dial-ventana.pid"
    assert v.ruta_pid(None).name == "dial-ventana.pid"


# --- la CLI ---

@pytest.fixture
def ventana(monkeypatch, tmp_path):
    """El entorno de `cassette dial --ventana`, sin lanzar ni matar nada de verdad."""
    hecho = {"lanzados": [], "matados": [], "corridos": [], "pedidos": []}
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.delenv("TERMINAL", raising=False)
    monkeypatch.setattr(shutil, "which", _hay("cassette", "kitty", "notify-send"))

    def llamar(puerto, metodo, ruta, cuerpo=None, timeout=10):
        hecho["pedidos"].append(ruta)
        return {"encendida": False}
    monkeypatch.setattr(cli, "_llamar", llamar)
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **k: hecho["lanzados"].append((argv, k)))
    monkeypatch.setattr(subprocess, "run", lambda argv, **k: hecho["corridos"].append(argv))
    monkeypatch.setattr(cli.os, "kill", lambda pid, senal: hecho["matados"].append((pid, senal)))
    hecho["pid"] = tmp_path / "cassette-fm" / "dial-ventana.pid"
    return hecho


def test_ventana_abre_la_terminal_sin_atarse(ventana):
    assert cli.main(["dial", "--ventana", "--puerto", "1"]) == 0
    [(argv, opciones)] = ventana["lanzados"]
    assert argv == ["/usr/bin/kitty", "--class", "cassette-fm.dial",
                    "/usr/bin/cassette", "dial", "--en-ventana", "--puerto", "1"]
    assert opciones["start_new_session"] is True
    assert ventana["pedidos"] == ["/estado"]


def test_ventana_cierra_el_dial_que_ya_esta_abierto(ventana, monkeypatch):
    ventana["pid"].parent.mkdir(parents=True)
    ventana["pid"].write_text("4242\n")
    monkeypatch.setattr(v, "leer_cmdline", lambda pid: NUESTRO if pid == 4242 else None)
    assert cli.main(["dial", "--ventana"]) == 0
    assert ventana["matados"] == [(4242, signal.SIGTERM)] and ventana["lanzados"] == []


def test_ventana_con_la_radio_caida_avisa_y_no_abre(ventana, monkeypatch, capsys):
    def caida(*a, **k):
        raise cli._ServicioCaido("cassette-fm no está corriendo")
    monkeypatch.setattr(cli, "_llamar", caida)
    assert cli.main(["dial", "--ventana"]) == 1
    assert ventana["lanzados"] == []
    assert ventana["corridos"] == [["/usr/bin/notify-send", "cassette-fm", "cassette-fm no está corriendo"]]
    assert "no está corriendo" in capsys.readouterr().err


def test_ventana_sin_notify_send_igual_lo_dice(ventana, monkeypatch, capsys):
    def caida(*a, **k):
        raise cli._ServicioCaido("cassette-fm no está corriendo")
    monkeypatch.setattr(cli, "_llamar", caida)
    monkeypatch.setattr(shutil, "which", _hay("cassette", "kitty"))
    assert cli.main(["dial", "--ventana"]) == 1
    assert ventana["corridos"] == [] and "no está corriendo" in capsys.readouterr().err


def test_ventana_sin_terminal_lo_dice(ventana, monkeypatch, capsys):
    monkeypatch.setattr(shutil, "which", _hay("cassette"))
    assert cli.main(["dial", "--ventana"]) == 1
    assert ventana["lanzados"] == [] and "terminal" in capsys.readouterr().err
