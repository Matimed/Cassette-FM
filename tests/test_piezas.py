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


def test_leer_secreto_no_toma_un_tmp_viejo_con_otros_permisos(tmp_path):
    ruta = tmp_path / "piezas.secreto"
    viejo = tmp_path / "piezas.secreto.tmp"       # restos de la versión anterior, legibles por todos
    viejo.write_bytes(b"x" * 32)
    os.chmod(viejo, 0o644)
    secreto = piezas.leer_secreto(ruta)
    assert secreto != b"x" * 32 and stat.S_IMODE(os.stat(ruta).st_mode) == 0o600


def test_leer_secreto_ajusta_el_modo_de_uno_existente(tmp_path):
    ruta = tmp_path / "piezas.secreto"
    ruta.write_bytes(b"y" * 32)
    os.chmod(ruta, 0o644)
    assert piezas.leer_secreto(ruta) == b"y" * 32
    assert stat.S_IMODE(os.stat(ruta).st_mode) == 0o600


def test_leer_secreto_a_la_vez_da_el_mismo_secreto(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    for n in range(20):
        ruta = tmp_path / f"s{n}" / "piezas.secreto"
        with ThreadPoolExecutor(8) as pool:
            vistos = list(pool.map(lambda _: piezas.leer_secreto(ruta), range(8)))
        assert len(set(vistos)) == 1 and vistos[0] == ruta.read_bytes()
        assert not list(ruta.parent.glob("*.tmp"))


def test_titulo_publico_tapa_el_nombre_del_archivo_de_un_tema_sin_tags():
    from cassette_fm.biblioteca import Pista
    sin_tags = Pista(ruta=Path("/m/Mis cosas/grabación 03.mp3"), duracion=10.0, titulo="grabación 03")
    con_tags = Pista(ruta=Path("/m/x.mp3"), duracion=10.0, titulo="Seru Giran - Seminare", cancion="Seminare")
    assert piezas.titulo_publico(sin_tags) == piezas.SIN_TITULO
    assert piezas.titulo_publico(con_tags) == "Seru Giran - Seminare"
