"""La ventana de emisora nueva en GTK3 (`nueva_gtk.py`): la corre el Python del sistema, no el del .venv. Estas pruebas la
lanzan con `--verificar` (la arma sin mostrarla) y, para el caso sin GTK, con la variable que la hace faltar. Si el
sistema no tiene GTK3 o no hay pantalla, se saltean."""
import json
import os
import subprocess
from pathlib import Path

import pytest

from cassette_fm.ventana_dial import PRUEBA_GTK

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "src" / "cassette_fm" / "nueva_gtk.py"
PYTHON = "/usr/bin/python3"


def _hay_gtk_y_pantalla() -> bool:
    if not os.path.exists(PYTHON):
        return False
    prueba = PRUEBA_GTK + "; import sys; sys.exit(0 if Gtk.init_check(sys.argv[:1])[0] else 1)"
    return subprocess.run([PYTHON, "-c", prueba], capture_output=True, timeout=30).returncode == 0


@pytest.mark.skipif(not _hay_gtk_y_pantalla(), reason="el Python del sistema no tiene GTK3 o no hay pantalla")
def test_la_ventana_se_arma_y_arma_el_comando_de_crear():
    r = subprocess.run([PYTHON, str(SCRIPT), "--verificar", "--cassette", "/bin/cassette"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    datos = json.loads(r.stdout)
    assert datos["sin_nombre"] == [None, "Falta el nombre"]
    assert datos["argv"] == ["/bin/cassette", "nueva", "--voz", "dora", "--idioma", "es", "--icono=/logos/rock.png",
                             "--", "Rock -x", "/música/Rock"]
    assert datos["idioma"] == "es"
    assert datos["peticiones_por_defecto"] is True              # la casilla viene marcada
    assert datos["argv_sin_peticiones"] == ["/bin/cassette", "nueva", "--voz", "dora", "--idioma", "es",
                                            "--icono=/logos/rock.png", "--sin-peticiones", "--", "Rock -x",
                                            "/música/Rock"]
    assert datos["voces"] == ["Al azar", "dora"]               # con el idioma en Español solo queda dora


def test_sin_gtk_sale_con_3():
    r = subprocess.run(["python3", str(SCRIPT)], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "CASSETTE_NUEVA_SIN_GTK": "1"})
    assert r.returncode == 3 and "GTK3" in r.stderr
