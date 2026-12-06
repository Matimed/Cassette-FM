"""El dial de logos en GTK3 (`dial_gtk.py`): lo corre el Python del sistema, no el del .venv. Estas pruebas lo lanzan con
`--captura` (dibuja la tira en un PNG, sin abrir ventanas) y leen los píxeles con cairo, también del sistema. Si el
sistema no tiene GTK3 + cairo para Python, se saltean."""
import json
import os
import subprocess
from pathlib import Path

import pytest

from cassette_fm import dial_logos as L
from cassette_fm.ventana_dial import PRUEBA_GTK

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "src" / "cassette_fm" / "dial_gtk.py"
PYTHON = "/usr/bin/python3"


def _hay_gtk() -> bool:
    if not os.path.exists(PYTHON):
        return False
    return subprocess.run([PYTHON, "-c", PRUEBA_GTK], capture_output=True, timeout=30).returncode == 0


pytestmark = pytest.mark.skipif(not _hay_gtk(), reason="el Python del sistema no tiene GTK3 + cairo")

# lee el alfa y el rojo de unos puntos de un PNG (formato ARGB32 de cairo, premultiplicado, little-endian: B G R A)
LEER_PIXELES = """
import cairo, json, sys
s = cairo.ImageSurface.create_from_png(sys.argv[1])
d, ancho, alto, paso = s.get_data(), s.get_width(), s.get_height(), s.get_stride()
puntos = json.loads(sys.argv[2])
print(json.dumps({"ancho": ancho, "alto": alto,
                  "pixeles": [[d[y * paso + x * 4 + 3], d[y * paso + x * 4 + 2]] for x, y in puntos]}))
"""


def _logo_rojo(destino: Path) -> None:
    subprocess.run([PYTHON, "-c", "import cairo, sys\n"
                    "s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 64, 64)\n"
                    "c = cairo.Context(s); c.set_source_rgb(1, 0, 0); c.paint(); s.write_to_png(sys.argv[1])",
                    str(destino)], check=True)


def _capturar(tmp_path: Path, logos: Path | None = None) -> subprocess.CompletedProcess:
    argumentos = [PYTHON, str(SCRIPT), "--captura", str(tmp_path / "dial.png")]
    if logos is not None:
        argumentos += ["--logos", str(logos)]
    return subprocess.run(argumentos, capture_output=True, text=True, timeout=60)


def _pixeles(png: Path, puntos: list[tuple[int, int]]) -> dict:
    r = subprocess.run([PYTHON, "-c", LEER_PIXELES, str(png), json.dumps(puntos)], capture_output=True, text=True,
                       check=True)
    return json.loads(r.stdout)


def test_captura_dibuja_el_dial(tmp_path):
    logos = tmp_path / "logos"
    logos.mkdir()
    _logo_rojo(logos / "Uno.png")                           # la emisora del centro
    r = _capturar(tmp_path, logos)
    assert r.returncode == 0, r.stderr
    medio = int(L.ANCHO_FILA / 2)
    centro_logo = (medio, L.OYENTES_ALTO + L.GRANDE // 2)
    borde_fila = (3, L.OYENTES_ALTO + L.GRANDE // 2)
    recuadro = (medio - L.ANCHO_TEXTOS // 2 + 30, L.ALTO_FILA + 10 + 6)      # el fondo del recuadro, sin texto
    p = _pixeles(tmp_path / "dial.png", [centro_logo, borde_fila, recuadro])
    assert p["ancho"] == int(L.ANCHO_FILA)
    (alfa_centro, rojo_centro), (alfa_borde, _), (alfa_recuadro, rojo_recuadro) = p["pixeles"]
    assert alfa_centro > 200 and rojo_centro > 200          # el logo rojo, entero
    assert alfa_borde < 30                                   # la fila se desvanece hacia los costados
    assert 100 < alfa_recuadro < 200 and rojo_recuadro < 40  # el recuadro oscuro y semitransparente


# el rojo y el verde de unos puntos de un PNG (premultiplicados, B G R A)
LEER_COLORES = """
import cairo, json, sys
s = cairo.ImageSurface.create_from_png(sys.argv[1])
d, paso = s.get_data(), s.get_stride()
print(json.dumps([[d[y * paso + x * 4 + 2], d[y * paso + x * 4 + 1]] for x, y in json.loads(sys.argv[2])]))
"""


def test_captura_pone_en_gris_el_logo_de_una_no_disponible(tmp_path):
    logos = tmp_path / "logos"
    logos.mkdir()
    for nombre in ("Dos", "Tres"):                           # "Dos" no está disponible (ver MUESTRA); "Tres" sí
        _logo_rojo(logos / f"{nombre}.png")
    r = _capturar(tmp_path, logos)
    assert r.returncode == 0, r.stderr
    medio, y = int(L.ANCHO_FILA / 2), L.OYENTES_ALTO + L.GRANDE // 2
    puntos = [(medio + int(L.centro(1)), y), (medio + int(L.centro(2)), y)]
    salida = subprocess.run([PYTHON, "-c", LEER_COLORES, str(tmp_path / "dial.png"), json.dumps(puntos)],
                            capture_output=True, text=True, check=True)
    (rojo_dos, verde_dos), (rojo_tres, verde_tres) = json.loads(salida.stdout)
    assert verde_dos > 20 and abs(rojo_dos - verde_dos) <= 3     # gris: los canales iguales
    assert rojo_tres > 20 and verde_tres == 0                    # la disponible sigue roja


def test_captura_con_logo_roto(tmp_path):
    logos = tmp_path / "logos"
    logos.mkdir()
    (logos / "Uno.png").write_bytes(b"esto no es una imagen")
    r = _capturar(tmp_path, logos)
    assert r.returncode == 0, r.stderr
    medio = int(L.ANCHO_FILA / 2)
    (alfa, _), = _pixeles(tmp_path / "dial.png", [(medio, L.OYENTES_ALTO + L.GRANDE // 2)])["pixeles"]
    assert alfa > 200                                        # el genérico, en lugar del roto


def test_sin_gtk_sale_con_3(tmp_path):
    r = subprocess.run([PYTHON, str(SCRIPT), "--puerto", "1"], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "CASSETTE_DIAL_SIN_GTK": "1"})
    assert r.returncode == 3
