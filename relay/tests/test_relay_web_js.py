"""La lógica de la web (`web/social.js`, sin DOM) se prueba con `node --test`; acá se engancha a la suite de Python."""
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "web"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="sin node no se prueba la web")


def test_la_logica_de_la_web_pasa_sus_pruebas():
    r = subprocess.run(["node", "--test", str(WEB / "tests")], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1000:]
