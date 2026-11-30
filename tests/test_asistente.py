import tomllib

import pytest

from cassette_fm import asistente, config
from cassette_fm.asistente import (Entorno, SITIO_POR_DEFECTO, URL_DASHBOARD, URL_SOLOIST, client_id_valido,
                                   escribir_client_id, falta_client_id, paso_client_id, paso_radio, paso_soloist,
                                   redirect_uri)
from cassette_fm.config import Rutas, ConfigSpotify, ErrorConfig


class Dobles:
    """Lo que el Entorno de prueba anota y lo que contesta: nada toca la PC."""

    def __init__(self):
        self.respuestas = []        # lo que contesta `preguntar`
        self.secretos = []          # lo que contesta `preguntar_secreto`
        self.preguntas = []
        self.abiertas = []
        self.corridas = []
        self.dicho = []
        self.dormidas = []
        self.estados = [{}]         # `estado` va devolviendo estos; el último se repite
        self.codigo_correr = 0
        self.nuevas = []
        self.codigos_nueva = [0]
        self.registros = []
        self.codigos_registrar = [0]

    def preguntar(self, texto):
        self.preguntas.append(texto)
        return self.respuestas.pop(0)

    def preguntar_secreto(self, texto):
        self.preguntas.append(texto)
        return self.secretos.pop(0)

    def estado(self):
        return self.estados.pop(0) if len(self.estados) > 1 else self.estados[0]

    def correr(self, argv):
        self.corridas.append(argv)
        return self.codigo_correr

    def nueva(self, nombre, link):
        self.nuevas.append((nombre, link))
        return self.codigos_nueva.pop(0) if len(self.codigos_nueva) > 1 else self.codigos_nueva[0]

    def registrar(self, sitio, link):
        self.registros.append((sitio, link))
        return self.codigos_registrar.pop(0) if len(self.codigos_registrar) > 1 else self.codigos_registrar[0]


@pytest.fixture
def dobles():
    return Dobles()


@pytest.fixture
def ent(tmp_path, dobles):
    rutas = Rutas(config=tmp_path / "c" / "config.toml", estado=tmp_path / "s" / "estado.json",
                  cache=tmp_path / "ca" / "cache.json", runtime=tmp_path)
    e = Entorno(rutas=rutas, puerto=8000, repo=tmp_path / "repo", unidades=tmp_path / "unidades",
                preguntar=dobles.preguntar, preguntar_secreto=dobles.preguntar_secreto,
                abrir=dobles.abiertas.append, correr=dobles.correr, estado=dobles.estado, nueva=dobles.nueva,
                registrar=dobles.registrar, decir=dobles.dicho.append, dormir=dobles.dormidas.append)
    e.dobles = dobles
    return e


def test_constantes():
    assert SITIO_POR_DEFECTO == "https://cassette-fm-dev.onrender.com"
    assert URL_DASHBOARD == "https://developer.spotify.com/dashboard"
    assert URL_SOLOIST == "https://developer.spotify.com/dashboard/soloist"
    assert redirect_uri() == "http://127.0.0.1:8888/callback"


def test_client_id_valido():
    assert client_id_valido("c8f7703801e64bc890d65527fc620248")
    assert not client_id_valido("c8f7703801e64bc890d65527fc62024")      # 31
    assert not client_id_valido("g8f7703801e64bc890d65527fc620248")
    assert not client_id_valido("")


def test_falta_client_id(tmp_path):
    archivo = tmp_path / "config.toml"
    assert falta_client_id(archivo)                                      # sin archivo
    archivo.write_text("[spotify]\n")
    assert falta_client_id(archivo)                                      # sin client_id
    archivo.write_text(f'[spotify]\nclient_id = "{ConfigSpotify().client_id}"\n')
    assert falta_client_id(archivo)                                      # el id por defecto
    archivo.write_text("esto no es toml [")
    assert falta_client_id(archivo)                                      # roto
    archivo.write_text('[spotify]\nclient_id = "' + "a" * 32 + '"\n')
    assert not falta_client_id(archivo)


def test_escribir_client_id_conserva_el_resto(tmp_path):
    archivo = tmp_path / "config.toml"
    original = ('# mío\npuerto = 7711\n\n[spotify]\n# app\nclient_id = "viejo"\n\n[spotify.extra]\nx = 1\n\n'
                '[dj]\nactivo = true\n')
    archivo.write_text(original)
    escribir_client_id(archivo, "a" * 32)
    assert archivo.read_text() == original.replace('"viejo"', f'"{"a" * 32}"')

    nuevo = tmp_path / "otra" / "carpeta" / "config.toml"           # sin archivo ni carpeta
    escribir_client_id(nuevo, "b" * 32)
    assert tomllib.loads(nuevo.read_text()) == {"spotify": {"client_id": "b" * 32}}

    sin_spotify = tmp_path / "dj.toml"
    sin_spotify.write_text("[dj]\nactivo = true\n")
    escribir_client_id(sin_spotify, "c" * 32)
    assert sin_spotify.read_text() == f'[dj]\nactivo = true\n\n[spotify]\nclient_id = "{"c" * 32}"\n'


def test_escribir_client_id_inserta_bajo_el_encabezado(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('[spotify]\nactivo = true\n[dj]\nactivo = true\n')
    escribir_client_id(archivo, "d" * 32)
    assert archivo.read_text() == f'[spotify]\nclient_id = "{"d" * 32}"\nactivo = true\n[dj]\nactivo = true\n'


def test_escribir_client_id_no_toca_el_client_id_de_otra_seccion(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('[spotify]\nactivo = true\n[otra]\nclient_id = "x"\n')
    escribir_client_id(archivo, "e" * 32)
    assert tomllib.loads(archivo.read_text()) == {"spotify": {"activo": True, "client_id": "e" * 32},
                                                  "otra": {"client_id": "x"}}


def test_escribir_client_id_sobre_un_archivo_roto_lo_deja_como_estaba(tmp_path):
    archivo = tmp_path / "config.toml"
    roto = "puerto = \n[spotify]\n"
    archivo.write_text(roto)
    with pytest.raises(ErrorConfig):
        escribir_client_id(archivo, "f" * 32)
    assert archivo.read_text() == roto
    assert not list(tmp_path.glob("*.tmp"))


def test_paso_client_id_abre_el_dashboard_y_repregunta(ent):
    ent.dobles.respuestas[:] = ["no-sirve", "b" * 32]
    assert paso_client_id.hecho(ent) is False
    assert paso_client_id.hacer(ent) is True
    assert ent.dobles.abiertas == [URL_DASHBOARD]
    assert any(redirect_uri() in linea for linea in ent.dobles.dicho)
    assert tomllib.loads(ent.rutas.config.read_text())["spotify"]["client_id"] == "b" * 32
    assert paso_client_id.hecho(ent) is True


def test_la_clave_no_se_muestra(ent):
    ent.dobles.secretos[:] = ["", "CLAVE-SECRETA"]
    clave = ent.rutas.config.with_name("soloist.key")
    assert paso_soloist.hecho(ent) is False
    assert paso_soloist.hacer(ent) is True
    assert clave.read_text().strip() == "CLAVE-SECRETA"
    assert clave.stat().st_mode & 0o777 == 0o600
    assert not any("CLAVE-SECRETA" in linea for linea in ent.dobles.dicho)
    assert not any("CLAVE-SECRETA" in p for p in ent.dobles.preguntas)
    assert ent.dobles.abiertas == [URL_SOLOIST]
    assert paso_soloist.hecho(ent) is True


def test_paso_soloist_con_clave_vacia_no_esta_hecho(ent):
    clave = ent.rutas.config.with_name("soloist.key")
    clave.parent.mkdir(parents=True)
    clave.write_text("")
    assert paso_soloist.hecho(ent) is False


def test_paso_radio_la_levanta(ent):
    ent.dobles.estados[:] = [None, None, {}]
    assert paso_radio.hecho(ent) is False
    assert paso_radio.hacer(ent) is True
    assert ent.dobles.corridas == [["systemctl", "--user", "start", config.unidad("cassette-fm")]]
    assert ent.dobles.dormidas == [1, 1]


def test_paso_radio_que_nunca_responde(ent):
    ent.dobles.estados[:] = [None]
    assert paso_radio.hacer(ent) is False
    assert len(ent.dobles.dormidas) == 20
    assert paso_radio.hecho(ent) is False


def test_paso_radio_hecho_si_responde(ent):
    ent.dobles.estados[:] = [{}]
    assert paso_radio.hecho(ent) is True


def test_paso_radio_si_systemctl_falla_no_espera(ent):
    ent.dobles.estados[:] = [None]
    ent.dobles.codigo_correr = 1
    assert paso_radio.hacer(ent) is False
    assert ent.dobles.dormidas == []
