import os
import stat
from pathlib import Path

from cassette_fm import piezas


def test_id_de_es_estable_y_no_revela_la_ruta():
    ruta = Path("/home/ana/Música/Rock/Los Redondos - Ji ji ji.mp3")
    i = piezas.id_de(b"s" * 32, ruta)
    assert len(i) == 32 and set(i) <= set("0123456789abcdef")
    assert piezas.id_de(b"s" * 32, ruta) == i                               # mismo secreto y ruta, mismo id
    assert piezas.id_de(b"t" * 32, ruta) != i                               # otro secreto, otro id
    assert piezas.id_de(b"s" * 32, Path("/home/ana/Música/Rock/otro.mp3")) != i
    for pedazo in ("home", "ana", "Rock", "Redondos", "mp3"):
        assert pedazo not in i


def test_leer_secreto_crea_con_modo_600(tmp_path):
    ruta = tmp_path / "config" / "piezas.secreto"
    secreto = piezas.leer_secreto(ruta)
    assert isinstance(secreto, bytes) and len(secreto) == 32
    assert stat.S_IMODE(os.stat(ruta).st_mode) == 0o600
    assert not list(ruta.parent.glob("*.tmp"))


def test_leer_secreto_reusa_el_existente(tmp_path):
    ruta = tmp_path / "piezas.secreto"
    primero = piezas.leer_secreto(ruta)
    assert piezas.leer_secreto(ruta) == primero
    assert piezas.id_de(primero, Path("/m/a.mp3")) == piezas.id_de(piezas.leer_secreto(ruta), Path("/m/a.mp3"))


def test_publicable_hasta_el_tope_de_duracion():
    assert piezas.publicable(240.0)
    assert piezas.publicable(piezas.MAX_DURACION)
    assert not piezas.publicable(piezas.MAX_DURACION + 0.1)
    assert not piezas.publicable(0.0) and not piezas.publicable(float("nan"))
    assert piezas.MAX_BYTES == 50_000_000
