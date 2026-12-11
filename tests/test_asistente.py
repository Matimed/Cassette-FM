import tomllib

import pytest

import json

from cassette_fm import asistente, config, cuenta
from cassette_fm.asistente import (Entorno, PASOS, SITIO_DEV, SITIO_POR_DEFECTO, URL_DASHBOARD, URL_SOLOIST, client_id_valido,
                                   correr_asistente, escribir_client_id, escribir_spotify, falta_client_id,
                                   paso_client_id, paso_cuenta, paso_emisora, paso_premium, paso_radio, paso_soloist,
                                   paso_spotify, redirect_uri)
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
        self.codigos_correr = []    # si hay, `correr` los va devolviendo antes de volver a `codigo_correr`
        self.nuevas = []
        self.codigos_nueva = [0]
        self.registros = []
        self.codigos_registrar = [0]
        self.eventos = []           # el orden de los despertares y los registros
        self.despiertos = [True]    # lo que contesta `despertar`, uno por vez (el último se repite)
        self.despertados = []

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
        return self.codigos_correr.pop(0) if self.codigos_correr else self.codigo_correr

    def nueva(self, nombre, link):
        self.nuevas.append((nombre, link))
        return self.codigos_nueva.pop(0) if len(self.codigos_nueva) > 1 else self.codigos_nueva[0]

    def despertar(self, sitio):
        self.despertados.append(sitio)
        self.eventos.append(("despertar", sitio))
        return self.despiertos.pop(0) if len(self.despiertos) > 1 else self.despiertos[0]

    def registrar(self, sitio, link):
        self.eventos.append(("registrar", sitio, link))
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
                registrar=dobles.registrar, despertar=dobles.despertar, decir=dobles.dicho.append, dormir=dobles.dormidas.append)
    e.dobles = dobles
    return e


def test_constantes():
    assert SITIO_POR_DEFECTO == "https://cassette-fm.onrender.com"
    assert SITIO_DEV == "https://cassette-fm-dev.onrender.com"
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


@pytest.mark.parametrize("malo", ["tu-client-id", "c8f7703801e64bc890d65527fc62024", "g" * 32, "", " " + "a" * 32])
def test_falta_client_id_si_el_que_hay_no_es_valido(tmp_path, malo):
    archivo = tmp_path / "config.toml"
    archivo.write_text(f'[spotify]\nclient_id = "{malo}"\n')
    assert falta_client_id(archivo)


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


@pytest.mark.parametrize("encabezado", ["[spotify]  # mi app", "[ spotify ]", "  [spotify]", "[spotify]\t"])
def test_escribir_client_id_reconoce_encabezados_validos(tmp_path, encabezado):
    archivo = tmp_path / "config.toml"
    archivo.write_text(f'[dj]\nactivo = true\n\n{encabezado}\nclient_id = "viejo"\n')
    escribir_client_id(archivo, "a" * 32)
    assert archivo.read_text() == f'[dj]\nactivo = true\n\n{encabezado}\nclient_id = "{"a" * 32}"\n'
    assert tomllib.loads(archivo.read_text())["spotify"]["client_id"] == "a" * 32


def test_escribir_client_id_conserva_los_fines_de_linea_crlf(tmp_path):
    archivo = tmp_path / "config.toml"
    original = b'# mio\r\npuerto = 7711\r\n\r\n[spotify]\r\nclient_id = "viejo"\r\n\r\n[dj]\r\nactivo = true\r\n'
    archivo.write_bytes(original)
    escribir_client_id(archivo, "a" * 32)
    assert archivo.read_bytes() == original.replace(b'"viejo"', b'"' + b"a" * 32 + b'"')
    solo_dj = tmp_path / "dj.toml"
    solo_dj.write_bytes(b"[dj]\r\nactivo = true\r\n")
    escribir_client_id(solo_dj, "b" * 32)
    assert solo_dj.read_bytes() == b'[dj]\r\nactivo = true\r\n\r\n[spotify]\r\nclient_id = "' + b"b" * 32 + b'"\r\n'


def test_escribir_client_id_restaura_los_fines_de_linea_si_falla(tmp_path):
    archivo = tmp_path / "config.toml"
    roto = b"puerto = \r\n[spotify]\r\n"
    archivo.write_bytes(roto)
    with pytest.raises(ErrorConfig):
        escribir_client_id(archivo, "f" * 32)
    assert archivo.read_bytes() == roto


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


# --- segunda parte: Spotify, la primera emisora, la cuenta y el asistente entero -------------------------------------

LINK = "https://open.spotify.com/playlist/4iHcTVQbU4QvIJV5Xao0fs"


def _hacer_spotify(ent):
    ent.rutas.spotify_token.parent.mkdir(parents=True, exist_ok=True)
    ent.rutas.spotify_token.write_text("{}")
    ent.unidades.mkdir(parents=True, exist_ok=True)
    (ent.unidades / "cassette-soloist.service").write_text("[Service]\n")


def _hacer_emisora(ent):
    ent.rutas.config.parent.mkdir(parents=True, exist_ok=True)
    ent.rutas.emisoras.write_text(json.dumps([{"nombre": "Sing", "fuente": {"spotify": LINK}}]))


def _hacer_cuenta(ent):
    cuenta._guardar(ent.rutas, cuenta.CuentaLocal(sitio=SITIO_POR_DEFECTO, usuario="mati", pc=1, publica=True), "tok")


@pytest.fixture
def todo_hecho(ent):
    escribir_client_id(ent.rutas.config, "a" * 32)
    ent.rutas.config.with_name("soloist.key").write_text("clave\n")
    _hacer_spotify(ent)
    _hacer_emisora(ent)
    _hacer_cuenta(ent)
    ent.dobles.estados[:] = [{}]
    return ent


def test_pasos_en_orden():
    assert PASOS == [paso_radio, paso_premium, paso_client_id, paso_soloist, paso_spotify, paso_emisora, paso_cuenta]


def test_todo_hecho_no_pregunta_nada(todo_hecho):
    e = todo_hecho
    assert correr_asistente(e) == 0
    assert e.dobles.preguntas == [] and e.dobles.abiertas == [] and e.dobles.corridas == []
    assert e.dobles.nuevas == [] and e.dobles.registros == []
    assert any("Ya está todo instalado" in l for l in e.dobles.dicho)
    assert any("cassette dial" in l for l in e.dobles.dicho) and any("cassette web" in l for l in e.dobles.dicho)
    assert any("docs/setup.md" in l for l in e.dobles.dicho)


def test_el_cierre_nombra_el_atajo_del_dial_solo_con_cinnamon(todo_hecho, monkeypatch):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "X-Cinnamon")
    correr_asistente(todo_hecho)
    assert any("Super+Alt+Espacio" in l for l in todo_hecho.dobles.dicho)
    todo_hecho.dobles.dicho.clear()
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")
    correr_asistente(todo_hecho)
    assert not any("Super+Alt" in l for l in todo_hecho.dobles.dicho)


def test_recorre_los_pasos_pendientes_en_orden(todo_hecho):
    e = todo_hecho
    e.rutas.emisoras.unlink()
    e.rutas.cuenta.unlink()
    e.dobles.estados[:] = [{"sitio": {"conectado": True}}]
    e.dobles.respuestas[:] = ["", "", "n"]          # seguir, saltear la emisora, "no tengo link"
    assert correr_asistente(e) == 0
    assert e.dobles.registros == [(SITIO_POR_DEFECTO, None)]


def test_la_instancia_de_desarrollo_registra_en_el_sitio_de_desarrollo(todo_hecho, monkeypatch):
    monkeypatch.setenv("CASSETTE_INSTANCIA", "dev")
    e = todo_hecho
    e.rutas.emisoras.unlink()
    e.rutas.cuenta.unlink()
    e.dobles.estados[:] = [{"sitio": {"conectado": True}}]
    e.dobles.respuestas[:] = ["", "", "n"]
    assert correr_asistente(e) == 0
    assert e.dobles.registros == [(SITIO_DEV, None)]
    assert ["systemctl", "--user", "restart", config.unidad("cassette-fm")] in e.dobles.corridas
    vistas = [l for l in e.dobles.dicho if l.startswith("Paso ")]
    assert [v.split(" · ")[0] for v in vistas] == ["Paso 6 de 7", "Paso 7 de 7"]
    assert any("cassette nueva" in l for l in e.dobles.dicho)
    assert e.dobles.nuevas == []


def test_seguir_con_n_corta_sin_hacer_nada(ent):
    ent.dobles.respuestas[:] = ["n"]
    assert correr_asistente(ent) == 1
    assert ent.dobles.corridas == [] and ent.dobles.abiertas == []
    assert any("Spotify Premium" in l for l in ent.dobles.dicho)


def test_un_paso_que_no_se_pudo_corta_con_1(todo_hecho):
    e = todo_hecho
    e.dobles.estados[:] = [None]
    e.dobles.codigo_correr = 1                      # systemctl start falla
    e.dobles.respuestas[:] = [""]
    assert correr_asistente(e) == 1
    assert e.dobles.abiertas == []                  # no siguió con los demás


def test_emisora_fallida_vuelve_a_pedir(ent):
    ent.dobles.respuestas[:] = [LINK, "Sing", LINK + "?otro", "Sing 2"]
    ent.dobles.codigos_nueva[:] = [1, 0]
    assert paso_emisora.hecho(ent) is False
    assert paso_emisora.hacer(ent) is True
    assert ent.dobles.nuevas == [("Sing", LINK), ("Sing 2", LINK + "?otro")]


def test_emisora_pide_el_nombre_hasta_que_no_este_vacio(ent):
    ent.dobles.respuestas[:] = [LINK, "", "Sing"]
    assert paso_emisora.hacer(ent) is True
    assert ent.dobles.nuevas == [("Sing", LINK)]


def test_emisora_hecha_si_hay_una_de_spotify(ent):
    _hacer_emisora(ent)
    assert paso_emisora.hecho(ent) is True


def test_registro_fallido_reintenta_o_deja(ent):
    ent.dobles.codigos_registrar[:] = [1]
    ent.dobles.respuestas[:] = ["n", "n"]           # sin link; "¿Probás de nuevo?" no
    assert paso_cuenta.hacer(ent) is False
    assert any("cassette setup" in l for l in ent.dobles.dicho)
    assert any("¿Probás de nuevo? (S/n)" in p for p in ent.dobles.preguntas)
    assert ent.dobles.corridas == []                # sin cuenta no se reinicia nada

    ent.dobles.codigos_registrar[:] = [1, 0]
    ent.dobles.respuestas[:] = ["n", "s", "n"]      # sin link, reintento, sin link
    ent.dobles.estados[:] = [{"sitio": {"conectado": True}}]
    assert paso_cuenta.hacer(ent) is True
    assert len(ent.dobles.registros) == 3


def test_registro_con_link(ent):
    ent.dobles.respuestas[:] = ["s", "https://sitio.ejemplo/asociar/abc"]
    ent.dobles.estados[:] = [{"sitio": {"conectado": True}}]
    assert paso_cuenta.hacer(ent) is True
    assert ent.dobles.registros == [(None, "https://sitio.ejemplo/asociar/abc")]
    assert any("¿Ya tenés cuenta y te pasaron un link para sumar esta PC? (s/N)" in p for p in ent.dobles.preguntas)


def test_puente_que_no_conecta_no_traba(ent):
    ent.dobles.respuestas[:] = ["n"]
    ent.dobles.estados[:] = [{"sitio": {"conectado": False}}]
    assert paso_cuenta.hacer(ent) is True
    assert any("cassette cuenta" in l for l in ent.dobles.dicho)
    assert 0 < len(ent.dobles.dormidas) <= 31 and set(ent.dobles.dormidas) == {3}


def test_puente_sin_sitio_en_el_estado_no_rompe(ent):
    ent.dobles.respuestas[:] = ["n"]
    ent.dobles.estados[:] = [{"sitio": None}]
    assert paso_cuenta.hacer(ent) is True


def test_spotify_corre_el_script(ent):
    assert paso_spotify.hecho(ent) is False
    ent.dobles.codigo_correr = 1
    ent.dobles.respuestas[:] = ["n"]
    assert paso_spotify.hacer(ent) is False
    assert ent.dobles.corridas == [[str(ent.repo / "scripts" / "instalar-spotify.sh")]]
    assert any("si te pide emparejar" in l.casefold() for l in ent.dobles.dicho)
    ent.dobles.codigo_correr = 0
    assert paso_spotify.hacer(ent) is True


def test_spotify_hecho_pide_el_token_y_la_unidad(ent):
    ent.rutas.spotify_token.parent.mkdir(parents=True, exist_ok=True)
    ent.rutas.spotify_token.write_text("{}")
    assert paso_spotify.hecho(ent) is False         # falta la unidad
    _hacer_spotify(ent)
    assert paso_spotify.hecho(ent) is True


def test_spotify_fallido_ofrece_cargar_de_nuevo_el_client_id_y_la_clave(ent):
    escribir_client_id(ent.rutas.config, "a" * 32)
    clave = ent.rutas.config.with_name("soloist.key")
    clave.write_text("MALA\n")
    ent.dobles.codigos_correr[:] = [1, 0]
    ent.dobles.respuestas[:] = ["s", "b" * 32]
    ent.dobles.secretos[:] = ["BUENA"]
    assert paso_spotify.hacer(ent) is True
    assert any("¿Cargamos de nuevo el Client ID y la clave de Soloist? (s/N)" in p for p in ent.dobles.preguntas)
    assert tomllib.loads(ent.rutas.config.read_text())["spotify"]["client_id"] == "b" * 32
    assert clave.read_text().strip() == "BUENA" and clave.stat().st_mode & 0o777 == 0o600
    script = [str(ent.repo / "scripts" / "instalar-spotify.sh")]
    assert ent.dobles.corridas == [script, script]
    assert not any("BUENA" in l or "MALA" in l for l in ent.dobles.dicho)


def test_spotify_fallido_sin_recargar_dice_que_archivos_revisar(ent):
    ent.dobles.codigo_correr = 1
    ent.dobles.respuestas[:] = [""]
    assert paso_spotify.hacer(ent) is False
    dicho = "\n".join(ent.dobles.dicho)
    assert str(ent.rutas.config) in dicho and "client_id" in dicho
    assert str(ent.rutas.config.with_name("soloist.key")) in dicho
    assert "cassette setup" in dicho
    assert len(ent.dobles.corridas) == 1


def test_clave_de_soloist_solo_con_espacios_no_cuenta(ent):
    clave = ent.rutas.config.with_name("soloist.key")
    clave.parent.mkdir(parents=True)
    clave.write_text("  \n\n")
    assert paso_soloist.hecho(ent) is False


def test_clave_de_soloist_se_guarda_sin_espacios(ent):
    ent.dobles.secretos[:] = ["   ", "  CLAVE  "]
    assert paso_soloist.hacer(ent) is True
    assert ent.rutas.config.with_name("soloist.key").read_text() == "CLAVE\n"


def test_los_textos_del_dashboard_dicen_que_tocar(ent):
    ent.dobles.respuestas[:] = ["b" * 32]
    paso_client_id.hacer(ent)
    dicho = "\n".join(ent.dobles.dicho)
    for clave in ("Web API", "Add", "Save", "términos", "Settings"):
        assert clave in dicho
    ent.dobles.dicho.clear()
    ent.dobles.secretos[:] = ["x"]
    paso_soloist.hacer(ent)
    assert "API key" in "\n".join(ent.dobles.dicho)


# --- la ola final: sitio dormido, cuenta rota, emisora a medias, receptor --------------------------------------------

def test_despierta_el_sitio_antes_de_registrar(ent):
    ent.dobles.respuestas[:] = ["n"]
    ent.dobles.estados[:] = [{"sitio": {"conectado": True}}]
    assert paso_cuenta.hacer(ent) is True
    assert ent.dobles.eventos == [("despertar", SITIO_POR_DEFECTO), ("registrar", SITIO_POR_DEFECTO, None)]
    assert any("Despertando el sitio (puede tardar hasta un minuto)" in l for l in ent.dobles.dicho)


def test_con_link_despierta_el_host_del_link(ent):
    ent.dobles.respuestas[:] = ["s", "https://otro.ejemplo.com:8443/asociar/abc"]
    ent.dobles.estados[:] = [{"sitio": {"conectado": True}}]
    assert paso_cuenta.hacer(ent) is True
    assert ent.dobles.despertados == ["https://otro.ejemplo.com:8443"]


def test_sitio_que_no_despierta_no_registra_y_ofrece_reintentar(ent):
    ent.dobles.despiertos[:] = [False]
    ent.dobles.respuestas[:] = ["n", "n"]           # sin link; no probar de nuevo
    assert paso_cuenta.hacer(ent) is False
    assert ent.dobles.registros == []
    assert any("cassette setup" in l for l in ent.dobles.dicho)
    assert any("¿Probás de nuevo? (S/n)" in p for p in ent.dobles.preguntas)

    ent.dobles.despiertos[:] = [False, True]
    ent.dobles.respuestas[:] = ["n", "s", "n"]      # sin link; probar de nuevo; sin link
    ent.dobles.estados[:] = [{"sitio": {"conectado": True}}]
    assert paso_cuenta.hacer(ent) is True
    assert ent.dobles.registros == [(SITIO_POR_DEFECTO, None)]


def test_cuenta_rota_no_da_traceback_y_cuenta_como_no_hecha(ent):
    _hacer_cuenta(ent)
    ent.rutas.cuenta_token.write_text("")           # token vacío: cuenta.leer lanza ErrorCuenta
    assert paso_cuenta.hecho(ent) is False
    assert any("están rotos" in l for l in ent.dobles.dicho)
    assert paso_emisora.hecho(ent) is False         # una cuenta rota no cuenta para saltear la emisora


def test_emisora_fallida_pero_guardada_da_el_paso_por_hecho(ent):
    ent.dobles.respuestas[:] = [LINK, "Sing"]
    ent.dobles.codigos_nueva[:] = [1]               # p. ej. se guardó pero la radio no pudo sintonizarla
    _hacer_emisora(ent)
    ent.dobles.nuevas.clear()
    assert paso_emisora.hecho(ent) is True
    ent.rutas.emisoras.unlink()

    def nueva_que_guarda(nombre, link):
        _hacer_emisora(ent)
        return 1
    ent.nueva = nueva_que_guarda
    assert paso_emisora.hacer(ent) is True
    assert ent.dobles.respuestas == []


def test_emisora_acepta_la_ruta_de_una_carpeta(ent):
    ent.dobles.respuestas[:] = ["~/Música/Rock", "Rock"]
    assert paso_emisora.hacer(ent) is True
    assert ent.dobles.nuevas == [("Rock", "~/Música/Rock")]
    assert any("playlist de Spotify o ruta de una carpeta con música" in p for p in ent.dobles.preguntas)
    assert any("Mix" in l for l in ent.dobles.dicho)        # lo de las playlists que arma Spotify sigue valiendo


def test_emisora_de_carpeta_guardada_aunque_algo_fallo_no_se_vuelve_a_pedir(ent):
    ent.dobles.respuestas[:] = ["/musica/Rock", "Rock"]
    ent.dobles.codigos_nueva[:] = [1]               # se guardó pero la radio no pudo sintonizarla

    def nueva_que_guarda(nombre, origen):
        ent.rutas.config.parent.mkdir(parents=True, exist_ok=True)
        ent.rutas.emisoras.write_text(json.dumps([{"nombre": nombre, "fuente": {"carpeta": origen}}]))
        return 1
    ent.nueva = nueva_que_guarda
    assert paso_emisora.hacer(ent) is True
    assert ent.dobles.respuestas == []


def test_emisora_con_un_nombre_que_ya_existia_y_falla_se_vuelve_a_pedir(ent):
    # la radio migra sola las subcarpetas de ~/Música: «Rock» ya estaba; `cassette nueva` falla y no es un éxito
    ent.rutas.config.parent.mkdir(parents=True, exist_ok=True)
    ent.rutas.emisoras.write_text(json.dumps([{"nombre": "Rock", "fuente": {"carpeta": "/musica/Rock"}}]))
    ent.dobles.respuestas[:] = ["/musica/otra", "Rock", ""]
    ent.dobles.codigos_nueva[:] = [1]
    assert paso_emisora.hacer(ent) is True
    assert ent.dobles.respuestas == []                   # se volvió a preguntar (y ahí se dejó para después)
    assert any("No se pudo crear" in l for l in ent.dobles.dicho)


def test_emisora_fallida_no_culpa_al_link(ent):
    ent.dobles.respuestas[:] = [LINK, "Sing", ""]
    ent.dobles.codigos_nueva[:] = [1]
    assert paso_emisora.hacer(ent) is True
    dicho = "\n".join(ent.dobles.dicho)
    assert "otro link u otro nombre" in dicho and "Probá con otro link" not in dicho


def test_con_cuenta_la_emisora_salteada_cuenta_como_resuelta(todo_hecho):
    e = todo_hecho
    e.rutas.emisoras.unlink()
    assert paso_emisora.hecho(e) is True
    assert correr_asistente(e) == 0
    assert e.dobles.preguntas == []
    assert any("Ya está todo instalado" in l for l in e.dobles.dicho)


def test_seguir_con_n_dice_como_retomar(ent):
    ent.dobles.respuestas[:] = ["n"]
    assert correr_asistente(ent) == 1
    assert "Listo, cuando quieras: `cassette setup`" in ent.dobles.dicho


def test_el_cierre_dice_que_recargue_cinnamon_para_ver_el_applet(todo_hecho, monkeypatch):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "X-Cinnamon")
    correr_asistente(todo_hecho)
    assert any("Ctrl+Alt+Esc" in l and "applet" in l for l in todo_hecho.dobles.dicho)
    todo_hecho.dobles.dicho.clear()
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")
    correr_asistente(todo_hecho)
    assert not any("Ctrl+Alt+Esc" in l for l in todo_hecho.dobles.dicho)


def test_el_cierre_en_wayland_con_hyprland_integrado_nombra_el_atajo(todo_hecho, monkeypatch):
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "Hyprland")
    hypr = todo_hecho.rutas.config.parent.parent / "hypr"
    hypr.mkdir(parents=True)
    (hypr / "cassette_fm.lua").write_text("-- cassette-fm\n")
    correr_asistente(todo_hecho)
    assert any("Super+Alt+R" in l for l in todo_hecho.dobles.dicho)
    assert not any("instalar-wayland.sh" in l for l in todo_hecho.dobles.dicho)


def test_el_cierre_en_wayland_sin_integrar_dice_como(todo_hecho, monkeypatch):
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "sway")
    correr_asistente(todo_hecho)
    dicho = todo_hecho.dobles.dicho
    assert any("cassette dial --ventana" in l for l in dicho)
    assert any("scripts/instalar-wayland.sh" in l for l in dicho)
    assert not any("se abre y se cierra con Super+Alt+R" in l for l in dicho)     # no está: no prometerlo


def test_el_cierre_en_x11_no_habla_de_wayland(todo_hecho, monkeypatch):
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")
    correr_asistente(todo_hecho)
    assert not any("--ventana" in l or "instalar-wayland" in l for l in todo_hecho.dobles.dicho)


# --- sin Spotify Premium -----------------------------------------------------------------------------------------------

def test_escribir_spotify_pone_activo_false_y_se_lee_con_config(tmp_path):
    nuevo = tmp_path / "otra" / "config.toml"                       # sin archivo ni carpeta
    escribir_spotify(nuevo, "activo", False)
    assert nuevo.read_text() == "[spotify]\nactivo = false\n"
    assert config.cargar_config(nuevo).spotify.activo is False

    sin_spotify = tmp_path / "dj.toml"                               # sin [spotify]
    sin_spotify.write_text("[dj]\nactivo = true\n")
    escribir_spotify(sin_spotify, "activo", False)
    assert sin_spotify.read_text() == "[dj]\nactivo = true\n\n[spotify]\nactivo = false\n"


def test_escribir_spotify_reemplaza_un_activo_true_sin_duplicar_la_clave(tmp_path):
    archivo = tmp_path / "config.toml"
    archivo.write_text('[spotify]\nclient_id = "x"\nactivo = true  # antes\n[dj]\nactivo = true\n')
    escribir_spotify(archivo, "activo", False)
    assert archivo.read_text() == '[spotify]\nclient_id = "x"\nactivo = false\n[dj]\nactivo = true\n'
    assert tomllib.loads(archivo.read_text())["spotify"] == {"client_id": "x", "activo": False}


def test_escribir_spotify_sobre_un_archivo_roto_lo_deja_como_estaba(tmp_path):
    archivo = tmp_path / "config.toml"
    roto = "puerto = \n[spotify]\n"
    archivo.write_text(roto)
    with pytest.raises(ErrorConfig):
        escribir_spotify(archivo, "activo", False)
    assert archivo.read_text() == roto
    assert not list(tmp_path.glob("*.tmp"))


def test_premium_hecho_con_client_id_o_con_activo_false(ent):
    assert paso_premium.hecho(ent) is False                          # sin config
    ent.rutas.config.parent.mkdir(parents=True)
    ent.rutas.config.write_text("[spotify]\nactivo = true\n")
    assert paso_premium.hecho(ent) is False
    escribir_client_id(ent.rutas.config, "a" * 32)
    assert paso_premium.hecho(ent) is True
    ent.rutas.config.write_text("[spotify]\nactivo = false\n")
    assert paso_premium.hecho(ent) is True


def test_premium_con_si_sigue_sin_escribir_nada(ent):
    ent.dobles.respuestas[:] = ["s"]
    assert paso_premium.hacer(ent) is True
    assert ent.dobles.preguntas == ["¿Tenés Spotify Premium? (S/n) "]
    assert not ent.rutas.config.exists()
    ent.dobles.respuestas[:] = [""]                                  # Enter: sí
    assert paso_premium.hacer(ent) is True
    assert not ent.rutas.config.exists()


def test_premium_con_no_escribe_activo_false_y_lo_dice(ent):
    ent.dobles.respuestas[:] = ["n"]
    assert paso_premium.hacer(ent) is True
    assert config.cargar_config(ent.rutas.config).spotify.activo is False
    assert any("Sin Premium escuchás las emisoras de carpetas" in l for l in ent.dobles.dicho)
    assert paso_premium.hecho(ent) is True


def test_premium_con_no_reemplaza_un_activo_true_ya_escrito(ent):
    ent.rutas.config.parent.mkdir(parents=True)
    ent.rutas.config.write_text("[spotify]\nactivo = true\n")
    ent.dobles.respuestas[:] = ["no"]
    assert paso_premium.hacer(ent) is True
    assert ent.rutas.config.read_text() == "[spotify]\nactivo = false\n"


def test_premium_si_no_se_pudo_escribir_corta(ent):
    ent.rutas.config.parent.mkdir(parents=True)
    ent.rutas.config.write_text("puerto = \n")
    ent.dobles.respuestas[:] = ["n"]
    assert paso_premium.hacer(ent) is False
    assert ent.rutas.config.read_text() == "puerto = \n"


def test_sin_spotify_los_pasos_de_spotify_se_dan_por_hechos(ent):
    escribir_spotify(ent.rutas.config, "activo", False)
    for paso in (paso_premium, paso_client_id, paso_soloist, paso_spotify):
        assert paso.hecho(ent) is True
    assert paso_emisora.hecho(ent) is False                          # sin cuenta ni emisoras: se pregunta
    ent.rutas.config.write_text("[spotify]\nactivo = true\n")
    for paso in (paso_client_id, paso_soloist, paso_spotify):
        assert paso.hecho(ent) is False


def test_sin_spotify_la_emisora_pide_solo_una_carpeta(ent):
    escribir_spotify(ent.rutas.config, "activo", False)
    ent.dobles.respuestas[:] = ["/musica/Rock", "Rock"]
    assert paso_emisora.hacer(ent) is True
    assert ent.dobles.nuevas == [("Rock", "/musica/Rock")]
    assert any("Ruta de una carpeta" in p for p in ent.dobles.preguntas)
    todo = "\n".join(ent.dobles.dicho + ent.dobles.preguntas)
    assert "playlist" not in todo.casefold() and "Spotify" not in todo


def test_con_spotify_la_emisora_sigue_hablando_de_playlists(ent):
    ent.dobles.respuestas[:] = [""]
    paso_emisora.hacer(ent)
    assert any("playlist" in l for l in ent.dobles.dicho)


def test_las_emisoras_de_carpetas_no_dan_la_emisora_por_hecha(ent):
    escribir_spotify(ent.rutas.config, "activo", False)
    ent.rutas.emisoras.write_text(json.dumps([{"nombre": "Rock", "fuente": {"carpeta": "/musica/Rock"}}]))
    assert paso_emisora.hecho(ent) is False                          # `estaciones.json` se llena solo con ~/Música


def test_asistente_sin_premium_no_pide_nada_de_spotify(ent):
    e = ent
    e.dobles.estados[:] = [{"sitio": {"conectado": True}}]
    # seguir, ¿Premium? no, carpeta de la emisora, su nombre, ¿ya tenés cuenta? no
    e.dobles.respuestas[:] = ["", "n", "/musica/Rock", "Rock", "n"]
    assert correr_asistente(e) == 0
    assert e.dobles.abiertas == [] and e.dobles.secretos == []
    assert e.dobles.nuevas == [("Rock", "/musica/Rock")]
    assert config.cargar_config(e.rutas.config).spotify.activo is False
    assert not any("instalar-spotify" in " ".join(c) for c in e.dobles.corridas)
    vistas = [l.split(" · ")[1] for l in e.dobles.dicho if l.startswith("Paso ")]
    assert vistas == ["Spotify Premium", "Tu primera emisora", "Tu cadena en el sitio"]


def test_la_intro_dice_que_premium_es_opcional(ent):
    ent.dobles.respuestas[:] = ["n"]
    correr_asistente(ent)
    assert any("Spotify Premium (opcional: sin Premium escuchás las emisoras de carpetas de todas las cadenas y "
               "armás las tuyas con tu música)." in l for l in ent.dobles.dicho)
    assert not any(l.strip() == "· Spotify Premium." for l in ent.dobles.dicho)
