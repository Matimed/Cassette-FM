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
    hecho["pythons"] = []                     # los Python del sistema que hay (ninguno: el dial de la terminal)
    hecho["gtk"] = False                      # si esos Python tienen GTK3
    monkeypatch.setattr(v, "pythons_del_sistema", lambda quien, venv: list(hecho["pythons"]))
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **k: hecho["lanzados"].append((argv, k)))

    def correr(argv, **k):
        hecho["corridos"].append(argv)
        prueba = argv[1:2] == ["-c"]
        return subprocess.CompletedProcess(argv, 0 if not prueba or hecho["gtk"] else 1)
    monkeypatch.setattr(subprocess, "run", correr)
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


def test_el_aviso_del_escritorio_escapa_el_markup(ventana, monkeypatch):
    def caida(*a, **k):
        raise cli._ServicioCaido("la emisora <b>--urgency=critical</b> & más")
    monkeypatch.setattr(cli, "_llamar", caida)
    cli.main(["dial", "--ventana"])
    assert ventana["corridos"] == [["/usr/bin/notify-send", "--", "cassette-fm",
                                    "la emisora &lt;b&gt;--urgency=critical&lt;/b&gt; &amp; más"]]


def test_ventana_con_la_radio_caida_avisa_y_no_abre(ventana, monkeypatch, capsys):
    def caida(*a, **k):
        raise cli._ServicioCaido("cassette-fm no está corriendo")
    monkeypatch.setattr(cli, "_llamar", caida)
    assert cli.main(["dial", "--ventana"]) == 1
    assert ventana["lanzados"] == []
    assert ventana["corridos"] == [["/usr/bin/notify-send", "--", "cassette-fm", "cassette-fm no está corriendo"]]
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


# --- el dial de logos (GTK3), si el Python del sistema lo puede correr ---

def test_ventana_con_gtk_abre_el_dial_de_logos(ventana):
    ventana["pythons"] = ["/usr/bin/python3"]
    ventana["gtk"] = True
    assert cli.main(["dial", "--ventana", "--puerto", "1"]) == 0
    [(argv, opciones)] = ventana["lanzados"]
    assert argv[0] == "/usr/bin/python3" and argv[1].endswith("/cassette_fm/dial_gtk.py")
    assert argv[2:] == ["--en-ventana", "--puerto", "1"]
    assert opciones["start_new_session"] is True
    assert ventana["corridos"] == [["/usr/bin/python3", "-c", v.PRUEBA_GTK]]


def test_ventana_sin_gtk_abre_la_terminal(ventana):
    ventana["pythons"] = ["/usr/bin/python3", "/usr/local/bin/python3"]
    assert cli.main(["dial", "--ventana", "--puerto", "1"]) == 0
    [(argv, _)] = ventana["lanzados"]
    assert argv[:3] == ["/usr/bin/kitty", "--class", "cassette-fm.dial"]
    assert [a[0] for a in ventana["corridos"]] == ["/usr/bin/python3", "/usr/local/bin/python3"]   # probó los dos


def test_ventana_prueba_el_segundo_python_si_el_primero_no_tiene_gtk(ventana, monkeypatch):
    ventana["pythons"] = ["/usr/bin/python3", "/opt/python3"]
    original = subprocess.run

    def correr(argv, **k):
        r = original(argv, **k)
        return subprocess.CompletedProcess(argv, 0 if argv[0] == "/opt/python3" else 1)
    monkeypatch.setattr(subprocess, "run", correr)
    assert cli.main(["dial", "--ventana", "--puerto", "1"]) == 0
    assert ventana["lanzados"][0][0][0] == "/opt/python3"


# --- cassette nueva --ventana ---

def test_nueva_ventana_abre_la_ventana_de_gtk_sin_atarse(ventana):
    ventana["pythons"] = ["/usr/bin/python3"]
    ventana["gtk"] = True
    assert cli.main(["nueva", "--ventana"]) == 0
    [(argv, opciones)] = ventana["lanzados"]
    assert argv[0] == "/usr/bin/python3" and argv[1].endswith("/cassette_fm/nueva_gtk.py")
    assert argv[2:] == ["--cassette", "/usr/bin/cassette"]
    assert opciones["start_new_session"] is True
    assert ventana["corridos"] == [["/usr/bin/python3", "-c", v.PRUEBA_GTK]]
    assert ventana["pedidos"] == []                     # no le pide nada a la radio: la ventana corre cassette nueva


def test_nueva_ventana_no_necesita_nombre_ni_origen_pero_sin_ventana_si(ventana, capsys):
    ventana["pythons"] = ["/usr/bin/python3"]
    ventana["gtk"] = True
    assert cli.main(["nueva", "--ventana"]) == 0
    with pytest.raises(SystemExit) as e:
        cli.main(["nueva"])
    assert e.value.code == 2 and "nombre" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["nueva", "Solo el nombre"])
    assert len(ventana["lanzados"]) == 1


def test_nueva_ventana_prueba_el_segundo_python_si_el_primero_no_tiene_gtk(ventana, monkeypatch):
    ventana["pythons"] = ["/usr/bin/python3", "/opt/python3"]
    original = subprocess.run

    def correr(argv, **k):
        r = original(argv, **k)
        return subprocess.CompletedProcess(argv, 0 if argv[0] == "/opt/python3" else 1)
    monkeypatch.setattr(subprocess, "run", correr)
    assert cli.main(["nueva", "--ventana"]) == 0
    assert ventana["lanzados"][0][0][0] == "/opt/python3"


def test_nueva_ventana_sin_gtk_avisa_en_el_escritorio_y_sale_con_1(ventana, capsys):
    ventana["pythons"] = ["/usr/bin/python3"]           # sin GTK3
    assert cli.main(["nueva", "--ventana"]) == 1
    assert ventana["lanzados"] == []
    [aviso] = [c for c in ventana["corridos"] if c[0] == "/usr/bin/notify-send"]
    assert aviso[1:3] == ["--", "cassette-fm"] and "cassette nueva" in aviso[3] and "terminal" in aviso[3]
    assert "cassette nueva" in capsys.readouterr().err


def test_nueva_ventana_sin_ningun_python_del_sistema_avisa(ventana):
    assert cli.main(["nueva", "--ventana"]) == 1 and ventana["lanzados"] == []


def test_nueva_ventana_no_corre_con_shell(ventana):
    ventana["pythons"] = ["/usr/bin/python3"]
    ventana["gtk"] = True
    cli.main(["nueva", "--ventana"])
    assert all(k.get("shell") is not True for _, k in ventana["lanzados"])


def test_dial_abierto_reconoce_el_de_gtk():
    gtk = b"/usr/bin/python3\0/x/src/cassette_fm/dial_gtk.py\0--en-ventana\0--puerto\0" + b"7710\0"
    assert v.dial_abierto("77", lambda pid: gtk) == 77
    sin_marca = b"/usr/bin/python3\0/x/src/cassette_fm/dial_gtk.py\0--captura\0x.png\0"
    assert v.dial_abierto("77", lambda pid: sin_marca) is None


def test_pythons_del_sistema():
    venv = "/home/ana/cassette-fm/.venv"
    quien = lambda n: f"{venv}/bin/python3" if n == "python3" else None          # noqa: E731
    assert v.pythons_del_sistema(quien, venv, existe=lambda r: r == "/usr/bin/python3") == ["/usr/bin/python3"]
    quien = lambda n: "/usr/local/bin/python3"                                    # noqa: E731
    assert v.pythons_del_sistema(quien, venv, existe=lambda r: True) == ["/usr/bin/python3", "/usr/local/bin/python3"]
    quien = lambda n: "/usr/bin/python3"                                          # noqa: E731
    assert v.pythons_del_sistema(quien, venv, existe=lambda r: True) == ["/usr/bin/python3"]
    assert v.pythons_del_sistema(lambda n: None, venv, existe=lambda r: False) == []


def test_comando_dial_gtk():
    assert v.comando_dial_gtk("/usr/bin/python3", "/x/dial_gtk.py", 7710) == \
        ["/usr/bin/python3", "/x/dial_gtk.py", "--en-ventana", "--puerto", "7710"]
