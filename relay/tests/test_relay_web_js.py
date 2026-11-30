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


def test_el_script_de_la_pagina_es_un_modulo_valido(tmp_path):
    html = (WEB / "index.html").read_text(encoding="utf-8")
    partes = html.split('<script type="module">')
    assert len(partes) == 2, "index.html tiene que tener un único <script type=\"module\">"
    codigo = partes[1].split("</script>")[0]
    assert 'from "/web/social.js"' in codigo
    archivo = tmp_path / "pagina.mjs"
    archivo.write_text(codigo, encoding="utf-8")
    r = subprocess.run(["node", "--check", str(archivo)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-3000:]
