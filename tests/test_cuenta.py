import io
import json
import stat
import urllib.error

import pytest

from cassette_fm import cuenta
from cassette_fm.config import Rutas
from cassette_fm.cuenta import CuentaLocal, ErrorCuenta

TOKEN = "tok-secreto-de-la-pc"


class _Respuesta:
    def __init__(self, cuerpo, codigo=200):
        self._datos = json.dumps(cuerpo).encode() if cuerpo is not None else b""
        self.status = codigo

    def read(self):
        return self._datos

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class SitioFalso:
    """Un `pedir` que no toca la red: anota los pedidos y contesta con lo que se le programó por (método, ruta)."""

    def __init__(self, respuestas):
        self.respuestas = respuestas
        self.pedidos = []

    def __call__(self, req, timeout=None):
        from urllib.parse import urlsplit
        ruta = urlsplit(req.full_url).path
        self.pedidos.append({"metodo": req.get_method(), "url": req.full_url, "ruta": ruta,
                             "cuerpo": json.loads(req.data) if req.data else None,
                             "autorizacion": req.get_header("Authorization")})
        codigo, cuerpo = self.respuestas[(req.get_method(), ruta)]
        if codigo >= 400:
            raise urllib.error.HTTPError(req.full_url, codigo, "x", {}, io.BytesIO(json.dumps(cuerpo).encode()))
        return _Respuesta(cuerpo, codigo)


@pytest.fixture
def rutas(tmp_path):
    return Rutas(config=tmp_path / "c" / "config.toml", estado=tmp_path / "e.json", cache=tmp_path / "d.json",
                 runtime=tmp_path)


def _alta(publica=True):
    return {("POST", "/api/registro"): (201, {"token": TOKEN, "usuario": "mati", "publica": True}),
            ("POST", "/api/asociar"): (201, {"token": TOKEN, "usuario": "mati", "publica": publica}),
            ("GET", "/casa/cuenta"): (200, {"usuario": "mati", "nombre": "Mati", "pc": 7, "publica": publica,
                                            "pcs": []})}


def test_registrar_guarda_cuenta_y_token_600(rutas):
    sitio = SitioFalso(_alta())
    c = cuenta.registrar("https://radio.example.com", "codigo-del-grupo", "mati", "Mati", "notebook", rutas, pedir=sitio)
    assert c == CuentaLocal(sitio="https://radio.example.com", usuario="mati", pc=7, publica=True)
    assert sitio.pedidos[0]["cuerpo"] == {"codigo": "codigo-del-grupo", "usuario": "mati", "nombre": "Mati",
                                          "pc": "notebook"}
    assert rutas.cuenta == rutas.config.with_name("cuenta.json")
    assert rutas.cuenta_token == rutas.config.with_name("cuenta.token")
    assert rutas.cuenta_token.read_text().strip() == TOKEN
    assert TOKEN not in rutas.cuenta.read_text() and "codigo-del-grupo" not in rutas.cuenta.read_text()
    for archivo in (rutas.cuenta, rutas.cuenta_token):
        assert stat.S_IMODE(archivo.stat().st_mode) == 0o600
    assert cuenta.leer(rutas) == (c, TOKEN)


def test_registrar_error_del_sitio(rutas):
    sitio = SitioFalso({("POST", "/api/registro"): (409, {"error": "ese nombre de usuario ya está tomado"})})
    with pytest.raises(ErrorCuenta, match="ese nombre de usuario ya está tomado"):
        cuenta.registrar("https://radio.example.com", "codigo", "mati", "Mati", "pc", rutas, pedir=sitio)
    assert cuenta.leer(rutas) is None and not rutas.cuenta_token.exists()


def test_registrar_sin_conexion_da_error_claro(rutas):
    def caido(req, timeout=None):
        raise urllib.error.URLError("sin red")
    with pytest.raises(ErrorCuenta, match="no se pudo hablar con el sitio"):
        cuenta.registrar("https://radio.example.com", "codigo", "mati", "Mati", "pc", rutas, pedir=caido)


def test_asociar_desde_el_link(rutas):
    sitio = SitioFalso(_alta(publica=False))
    c = cuenta.asociar("https://radio.example.com/asociar/abc123", "escritorio", rutas, pedir=sitio)
    assert c == CuentaLocal(sitio="https://radio.example.com", usuario="mati", pc=7, publica=False)
    assert sitio.pedidos[0]["url"] == "https://radio.example.com/api/asociar"
    assert sitio.pedidos[0]["cuerpo"] == {"link": "abc123", "pc": "escritorio"}
    assert rutas.cuenta_token.read_text().strip() == TOKEN


@pytest.mark.parametrize("link", ["", "abc", "https://radio.example.com/", "https://radio.example.com/entrar/abc",
                                  "https://radio.example.com/asociar/", "https://radio.example.com/asociar/a/b",
                                  "https://radio.example.com/asociar/abc?x=1", "ftp://radio.example.com/asociar/abc",
                                  "http://radio.example.com/asociar/abc"])
def test_link_mal_formado(rutas, link):
    sitio = SitioFalso({})
    with pytest.raises(ErrorCuenta, match="link"):
        cuenta.asociar(link, "pc", rutas, pedir=sitio)
    assert sitio.pedidos == []


@pytest.mark.parametrize("sitio, esperado", [("http://localhost:8080", "http://localhost:8080"),
                                             ("http://127.0.0.1:8080/", "http://127.0.0.1:8080"),
                                             ("https://radio.example.com/", "https://radio.example.com"),
                                             ("radio.example.com", "https://radio.example.com")])
def test_sitio_valido(sitio, esperado):
    assert cuenta.normalizar_sitio(sitio) == esperado


@pytest.mark.parametrize("sitio", ["http://radio.example.com", "https://x.com/ruta", "https://u:p@x.com", "",
                                   "https://x.com?a=1", "ftp://x.com"])
def test_sitio_http_solo_local(sitio):
    with pytest.raises(ErrorCuenta, match="sitio"):
        cuenta.normalizar_sitio(sitio)


def test_url_puente():
    assert cuenta.url_puente("https://radio.example.com") == "wss://radio.example.com"
    assert cuenta.url_puente("http://localhost:8080") == "ws://localhost:8080"


def _con_cuenta(rutas, respuestas):
    sitio = SitioFalso(_alta() | respuestas)
    cuenta.registrar("https://radio.example.com", "codigo", "mati", "Mati", "pc", rutas, pedir=sitio)
    sitio.pedidos.clear()
    return sitio


def test_pedir_link_web(rutas):
    sitio = _con_cuenta(rutas, {("POST", "/casa/link-web"): (200, {"url": "https://radio.example.com/entrar/zzz"})})
    assert cuenta.pedir_link_web(rutas, pedir=sitio) == "https://radio.example.com/entrar/zzz"
    assert sitio.pedidos[0]["autorizacion"] == f"Bearer {TOKEN}"


def test_cerrar_sesiones(rutas):
    sitio = _con_cuenta(rutas, {("POST", "/casa/cerrar-sesiones"): (204, None)})
    cuenta.cerrar_sesiones(rutas, pedir=sitio)
    assert sitio.pedidos[0]["metodo"] == "POST" and sitio.pedidos[0]["autorizacion"] == f"Bearer {TOKEN}"


def test_datos_de_la_cuenta(rutas):
    sitio = _con_cuenta(rutas, {})
    assert cuenta.datos(rutas, pedir=sitio)["usuario"] == "mati"


def test_sin_cuenta_los_pedidos_dan_error(rutas):
    with pytest.raises(ErrorCuenta, match="cassette registrar"):
        cuenta.pedir_link_web(rutas, pedir=SitioFalso({}))


def test_borrar_borra_los_archivos(rutas):
    sitio = _con_cuenta(rutas, {("DELETE", "/casa/cuenta"): (204, None)})
    cuenta.borrar(rutas, pedir=sitio)
    assert sitio.pedidos[0]["metodo"] == "DELETE" and sitio.pedidos[0]["autorizacion"] == f"Bearer {TOKEN}"
    assert not rutas.cuenta.exists() and not rutas.cuenta_token.exists()
    assert cuenta.leer(rutas) is None


def test_borrar_con_error_del_sitio_deja_los_archivos(rutas):
    sitio = _con_cuenta(rutas, {("DELETE", "/casa/cuenta"): (500, {"error": "se rompió"})})
    with pytest.raises(ErrorCuenta, match="se rompió"):
        cuenta.borrar(rutas, pedir=sitio)
    assert rutas.cuenta.exists() and rutas.cuenta_token.exists()


def test_borrar_si_el_sitio_ya_no_la_conoce_limpia_igual(rutas):
    sitio = _con_cuenta(rutas, {("DELETE", "/casa/cuenta"): (401, {"error": "clave incorrecta"})})
    cuenta.borrar(rutas, pedir=sitio)
    assert not rutas.cuenta.exists() and not rutas.cuenta_token.exists()


def test_cuenta_rota(rutas):
    rutas.cuenta.parent.mkdir(parents=True)
    rutas.cuenta.write_text("{roto")
    with pytest.raises(ErrorCuenta, match="cuenta.json"):
        cuenta.leer(rutas)


def test_admin_usa_la_clave_en_el_encabezado():
    sitio = SitioFalso({("GET", "/admin/cuentas"): (200, [{"usuario": "mati", "nombre": "Mati", "pcs": []}]),
                        ("DELETE", "/admin/cuentas/mati"): (204, None),
                        ("POST", "/admin/cuentas/mati/link-pc"): (200, {"url": "https://x.com/asociar/t"})})
    assert cuenta.admin_listar("https://x.com", "clave-admin", pedir=sitio)[0]["usuario"] == "mati"
    cuenta.admin_borrar("https://x.com", "clave-admin", "mati", pedir=sitio)
    assert cuenta.admin_link("https://x.com", "clave-admin", "mati", pedir=sitio) == "https://x.com/asociar/t"
    assert {p["autorizacion"] for p in sitio.pedidos} == {"Bearer clave-admin"}
    assert all("clave-admin" not in p["url"] for p in sitio.pedidos)


def test_admin_usuario_con_caracteres_raros_se_escapa():
    sitio = SitioFalso({("DELETE", "/admin/cuentas/a%2Fb"): (204, None)})
    cuenta.admin_borrar("https://x.com", "clave-admin", "a/b", pedir=sitio)
    assert sitio.pedidos[0]["url"] == "https://x.com/admin/cuentas/a%2Fb"


def test_admin_acepta_el_sitio_sin_esquema():
    sitio = SitioFalso({("GET", "/admin/cuentas"): (200, [])})
    cuenta.admin_listar("x.com", "clave-admin", pedir=sitio)
    assert sitio.pedidos[0]["url"] == "https://x.com/admin/cuentas"
