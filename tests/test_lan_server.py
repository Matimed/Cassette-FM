import http.client
import json
import logging
import queue
import threading
import urllib.parse
from types import SimpleNamespace

import pytest

from cassette_fm.lan_server import crear_servidor_lan, estado_publico
from cassette_fm.lan_stream import CodificadorNoDisponible, SinCapacidad

TOKEN = "clave-de-prueba-123"
NOMBRES = ["Pop Hits F.M.", "Más Gasolina F.M.", "A/B", "¿Qué?", "100%"]


class RadioFalsa:
    def __init__(self):
        self.llamadas = []
        self.error = None
        self.aviso = None
        self.usuario = None
        self.fuera_del_aire = False
        self.spotify = True

    def estado(self):
        return {"encendida": True, "estacion": "Pop Hits F.M.", "pista": "Artista - Tema", "volumen": 70,
                "monitor_local": True, "estaciones": list(NOMBRES), "fuente": "spotify", "segundo": 12.3,
                "oyentes": 2, "oyentes_red": 1, "iconos": self.iconos(), "aviso": self.aviso,
                "usuario": self.usuario, "fuera_del_aire": self.fuera_del_aire, "spotify": self.spotify}

    def iconos(self):
        return {"Pop Hits F.M.": str(self.logo), "Más Gasolina F.M.": str(self.sin_logo)}

    def estaciones(self):
        return [SimpleNamespace(nombre=n, pistas=(), fuente="spotify") for n in NOMBRES]

    def sintonizar(self, nombre, oir_aca=True):
        if self.error:
            raise self.error
        self.llamadas.append((nombre, oir_aca))

    def saltar(self, oir_aca=True):
        if self.error:
            raise self.error
        self.llamadas.append(("saltar", oir_aca))


class DifusorFalso:
    def __init__(self):
        self.cola = queue.Queue()
        self.error = None
        self.desuscritos = 0

    def suscribir(self):
        if self.error:
            raise self.error
        return self.cola

    def desuscribir(self, cola):
        self.desuscritos += 1


@pytest.fixture
def servidor(tmp_path):
    radio, difusor = RadioFalsa(), DifusorFalso()
    radio.logo = tmp_path / "logo.png"
    radio.logo.write_bytes(b"\x89PNG-de-prueba")
    radio.sin_logo = tmp_path / "no-existe.png"
    srv = crear_servidor_lan(radio, difusor, TOKEN, "127.0.0.1", 0)
    hilo = threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.05), daemon=True)
    hilo.start()
    srv.radio, srv.difusor, srv.puerto = radio, difusor, srv.server_address[1]
    yield srv
    srv.shutdown()
    srv.server_close()


def pedir(srv, metodo, ruta, token=TOKEN, autorizacion=None, cuerpo=None):
    conexion = http.client.HTTPConnection("127.0.0.1", srv.puerto, timeout=5)
    cabeceras = {}
    if autorizacion is not None:
        cabeceras["Authorization"] = autorizacion
    elif token is not None:
        cabeceras["Authorization"] = f"Bearer {token}"
    conexion.request(metodo, ruta, body=cuerpo, headers=cabeceras)
    r = conexion.getresponse()
    datos = r.read()
    conexion.close()
    return r.status, r, datos


RUTAS = [("GET", "/status"), ("POST", "/station/Pop%20Hits%20F.M."), ("POST", "/saltar"), ("GET", "/stream"),
         ("GET", "/icon/Pop%20Hits%20F.M.")]


@pytest.mark.parametrize("metodo, ruta", RUTAS)
@pytest.mark.parametrize("autorizacion", [None, "", "Bearer ", "Bearer mala", "Basic " + TOKEN, TOKEN])
def test_sin_clave_o_con_clave_mala_401_sin_detalle(servidor, metodo, ruta, autorizacion):
    if autorizacion is None:
        codigo, _, datos = pedir(servidor, metodo, ruta, token=None)
    else:
        codigo, _, datos = pedir(servidor, metodo, ruta, autorizacion=autorizacion)
    assert codigo == 401
    assert TOKEN.encode() not in datos and b"mala" not in datos
    assert servidor.radio.llamadas == []


@pytest.mark.parametrize("metodo, ruta", [("GET", "/estado"), ("GET", "/volumen"), ("POST", "/volumen"), ("GET", "/dj"),
                                          ("POST", "/apagar"), ("GET", "/"), ("GET", "/status/x")])
def test_otras_rutas_404_aunque_no_haya_clave(servidor, metodo, ruta):
    assert pedir(servidor, metodo, ruta, token=None)[0] == 404
    assert pedir(servidor, metodo, ruta)[0] == 404
    assert servidor.radio.llamadas == []


@pytest.mark.parametrize("metodo", ["PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"])
def test_metodos_no_previstos_405_y_no_ejecutan_nada(servidor, metodo):
    assert pedir(servidor, metodo, "/stream")[0] == 405
    assert pedir(servidor, metodo, "/station/Pop%20Hits%20F.M.")[0] == 405
    assert servidor.radio.llamadas == [] and servidor.difusor.desuscritos == 0


def test_status_trae_solo_los_campos_publicos(servidor):
    codigo, r, datos = pedir(servidor, "GET", "/status")
    cuerpo = json.loads(datos)
    assert codigo == 200 and r.getheader("Content-Type").startswith("application/json")
    assert set(cuerpo) == {"encendida", "estacion", "pista", "estaciones", "fuente", "segundo", "oyentes", "iconos",
                            "aviso", "usuario", "fuera_del_aire", "spotify", "webrtc"}
    assert cuerpo["oyentes"] == 2
    assert list(cuerpo["iconos"]) == ["Pop Hits F.M."] and cuerpo["estaciones"] == NOMBRES
    assert b"volumen" not in datos and b"monitor_local" not in datos and b"/home/usuario" not in datos
    assert b"oyentes_red" not in datos


def test_status_lleva_el_usuario_de_la_emisora_ajena(servidor):
    servidor.radio.usuario = "juan"
    assert json.loads(pedir(servidor, "GET", "/status")[2])["usuario"] == "juan"
    servidor.radio.usuario = None
    assert json.loads(pedir(servidor, "GET", "/status")[2])["usuario"] is None


def test_station_responde_con_usuario(servidor):
    servidor.radio.usuario = "juan"
    cuerpo = json.loads(pedir(servidor, "POST", "/station/M%C3%A1s%20Gasolina%20F.M.")[2])
    assert cuerpo["usuario"] == "juan"


def test_api_sintonizar_responde_con_usuario(con_cadenas):
    con_cadenas.radio.usuario = "juan"
    cuerpo = json.dumps({"usuario": "juan", "estacion": "Rock"}).encode()
    assert json.loads(pedir(con_cadenas, "POST", "/api/sintonizar", cuerpo=cuerpo)[2])["usuario"] == "juan"


def test_el_estado_al_sitio_no_cambia():
    assert "usuario" not in estado_publico({"usuario": "juan", "estacion": "X"})


def test_estado_publico_no_inventa_campos():
    assert estado_publico({"volumen": 1, "monitor_local": True}) == {
        "encendida": None, "estacion": None, "pista": None, "estaciones": [], "fuente": None, "segundo": None,
        "oyentes": None, "iconos": {}, "aviso": None, "fuera_del_aire": None, "spotify": None, "webrtc": None}


def test_status_lleva_fuera_del_aire(servidor):
    servidor.radio.fuera_del_aire = True
    assert json.loads(pedir(servidor, "GET", "/status")[2])["fuera_del_aire"] is True


def test_status_lleva_si_la_pc_puede_spotify(servidor):
    assert json.loads(pedir(servidor, "GET", "/status")[2])["spotify"] is True
    servidor.radio.spotify = False
    assert json.loads(pedir(servidor, "GET", "/status")[2])["spotify"] is False


def test_station_de_spotify_sin_premium_409_con_el_texto(servidor):
    from cassette_fm.reproductores import SpotifyNoConfigurado
    servidor.radio.error = SpotifyNoConfigurado()
    codigo, _, datos = pedir(servidor, "POST", "/station/Pop%20Hits%20F.M.")
    assert codigo == 409 and json.loads(datos) == {"error": "Solo disponible con una cuenta de Spotify Premium"}


def test_status_lleva_el_aviso(servidor):
    aviso = {"id": 3, "emisora": "Pop Hits F.M.", "texto": "no suena · se pasó a Más Gasolina F.M.", "hace": 5}
    servidor.radio.aviso = aviso
    assert json.loads(pedir(servidor, "GET", "/status")[2])["aviso"] == aviso


def test_station_sintoniza_sin_oir_aca_y_devuelve_el_estado_publico(servidor):
    codigo, _, datos = pedir(servidor, "POST", "/station/M%C3%A1s%20Gasolina%20F.M.")
    assert codigo == 200 and "estaciones" in json.loads(datos)
    assert servidor.radio.llamadas == [("Más Gasolina F.M.", False)]


@pytest.mark.parametrize("nombre", ["A/B", "¿Qué?", "100%", "Pop Hits F.M."])
def test_station_ida_y_vuelta_de_nombres_con_caracteres_raros(servidor, nombre):
    ruta = "/station/" + urllib.parse.quote(nombre, safe="")
    assert pedir(servidor, "POST", ruta)[0] == 200
    assert servidor.radio.llamadas[-1] == (nombre, False)


@pytest.mark.parametrize("nombre", ["Pop", "pop hits f.m.", "", "Inexistente"])
def test_station_inexistente_404_sin_sintonia_aproximada(servidor, nombre):
    assert pedir(servidor, "POST", "/station/" + urllib.parse.quote(nombre, safe=""))[0] == 404
    assert servidor.radio.llamadas == []


def test_stream_entrega_los_bytes_del_difusor_con_los_headers(servidor):
    servidor.difusor.cola.put(b"ID3-uno")
    servidor.difusor.cola.put(b"dos")
    servidor.difusor.cola.put(None)
    codigo, r, datos = pedir(servidor, "GET", "/stream")
    assert codigo == 200 and datos == b"ID3-unodos"
    assert r.getheader("Content-Type") == "audio/mpeg" and r.getheader("Content-Length") is None
    assert r.getheader("Cache-Control") == "no-store"
    assert servidor.difusor.desuscritos == 1


def test_stream_se_desuscribe_cuando_el_cliente_corta(servidor):
    conexion = http.client.HTTPConnection("127.0.0.1", servidor.puerto, timeout=5)
    conexion.request("GET", "/stream", headers={"Authorization": f"Bearer {TOKEN}"})
    r = conexion.getresponse()
    servidor.difusor.cola.put(b"x" * 100)
    assert r.read(100) == b"x" * 100
    r.close()                      # el socket sigue abierto mientras la respuesta lo use
    conexion.close()
    for _ in range(200):
        servidor.difusor.cola.put(b"x" * 4096)
        if servidor.difusor.desuscritos:
            break
        threading.Event().wait(0.02)
    assert servidor.difusor.desuscritos == 1


@pytest.mark.parametrize("error", [SinCapacidad("ya hay 4 oyentes"), CodificadorNoDisponible("falta gst-launch-1.0")])
def test_stream_503_con_el_motivo(servidor, error):
    servidor.difusor.error = error
    codigo, _, datos = pedir(servidor, "GET", "/stream")
    assert codigo == 503 and str(error).encode() in datos


def test_la_clave_no_aparece_en_los_logs(servidor, caplog):
    caplog.set_level(logging.DEBUG)
    pedir(servidor, "GET", "/status")
    pedir(servidor, "GET", "/status", token="otra-clave-secreta")
    pedir(servidor, "POST", "/station/Inexistente")
    assert TOKEN not in caplog.text and "otra-clave-secreta" not in caplog.text


def test_status_trae_los_logos_como_urls_versionadas_sin_rutas_locales(servidor):
    _, _, datos = pedir(servidor, "GET", "/status")
    iconos = json.loads(datos)["iconos"]
    assert list(iconos) == ["Pop Hits F.M."]                       # el archivo que no existe no se publica
    assert iconos["Pop Hits F.M."].startswith("/icon/Pop%20Hits%20F.M.?v=") and len(iconos["Pop Hits F.M."]) > 30
    assert str(servidor.radio.logo.parent).encode() not in datos


def test_la_version_del_logo_cambia_cuando_cambia_el_archivo(servidor):
    antes = json.loads(pedir(servidor, "GET", "/status")[2])["iconos"]["Pop Hits F.M."]
    servidor.radio.logo.write_bytes(b"\x89PNG-otro-logo-mas-largo")
    despues = json.loads(pedir(servidor, "GET", "/status")[2])["iconos"]["Pop Hits F.M."]
    assert antes != despues


def test_icon_content_type_etag_y_cuerpo(servidor):
    codigo, r, datos = pedir(servidor, "GET", "/icon/Pop%20Hits%20F.M.")
    assert codigo == 200 and datos == b"\x89PNG-de-prueba"
    assert r.getheader("Content-Type") == "image/png" and r.getheader("ETag")
    assert r.getheader("Content-Length") == str(len(datos))


def test_icon_conditional_get_devuelve_304(servidor):
    etag = pedir(servidor, "GET", "/icon/Pop%20Hits%20F.M.")[1].getheader("ETag")
    conexion = http.client.HTTPConnection("127.0.0.1", servidor.puerto, timeout=5)
    conexion.request("GET", "/icon/Pop%20Hits%20F.M.", headers={"Authorization": f"Bearer {TOKEN}", "If-None-Match": etag})
    r = conexion.getresponse()
    assert r.status == 304 and r.read() == b""
    conexion.close()


def test_icon_jpeg_y_otras_extensiones(servidor, tmp_path):
    jpg = tmp_path / "foto.JPG"
    jpg.write_bytes(b"\xff\xd8jpeg")
    servidor.radio.iconos = lambda: {"Pop Hits F.M.": str(jpg)}
    assert pedir(servidor, "GET", "/icon/Pop%20Hits%20F.M.")[1].getheader("Content-Type") == "image/jpeg"
    texto = tmp_path / "secreto.txt"
    texto.write_text("no es una imagen")
    servidor.radio.iconos = lambda: {"Pop Hits F.M.": str(texto)}
    assert pedir(servidor, "GET", "/icon/Pop%20Hits%20F.M.")[0] == 404          # solo se sirven imágenes
    assert "iconos" in json.loads(pedir(servidor, "GET", "/status")[2]) and \
        json.loads(pedir(servidor, "GET", "/status")[2])["iconos"] == {}


@pytest.mark.parametrize("ruta", ["/icon/..%2F..%2Fetc%2Fpasswd", "/icon/%2Fetc%2Fpasswd", "/icon/Inexistente",
                                  "/icon/M%C3%A1s%20Gasolina%20F.M.", "/icon/", "/icon/Pop%20Hits%20F.M./x"])
def test_icon_sirve_solo_los_logos_registrados_y_nunca_una_ruta_del_cliente(servidor, ruta):
    assert pedir(servidor, "GET", ruta)[0] == 404


def test_la_clave_regenerada_rige_sin_reiniciar_y_la_vieja_deja_de_valer(servidor):
    actual = {"token": TOKEN}
    srv = crear_servidor_lan(servidor.radio, servidor.difusor, lambda: actual["token"], "127.0.0.1", 0)
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.05), daemon=True).start()
    srv.puerto = srv.server_address[1]
    try:
        assert pedir(srv, "GET", "/status")[0] == 200
        actual["token"] = "clave-nueva-456"
        assert pedir(srv, "GET", "/status", token=TOKEN)[0] == 401
        assert pedir(srv, "GET", "/status", token="clave-nueva-456")[0] == 200
    finally:
        srv.shutdown()
        srv.server_close()


def test_el_socket_de_cada_oyente_tiene_un_buffer_de_envio_chico(servidor, monkeypatch):
    import socket
    ajustes = []
    original = socket.socket.setsockopt

    def espiar(self, nivel, opcion, valor, *resto):
        ajustes.append((nivel, opcion, valor))
        return original(self, nivel, opcion, valor, *resto)

    monkeypatch.setattr(socket.socket, "setsockopt", espiar)
    assert pedir(servidor, "GET", "/status")[0] == 200
    enviados = [v for n, o, v in ajustes if n == socket.SOL_SOCKET and o == socket.SO_SNDBUF]
    # un buffer grande del lado del servidor es retraso permanente para un oyente que se atrasó
    assert enviados and max(enviados) <= 16384


# --- cadenas, presencia y emisoras de otras cadenas ---

class AjenasFalsa:
    def __init__(self):
        self.llamadas, self.error = [], None
        self.dir = [{"usuario": "juan", "nombre": "Juan", "emisoras": [{"nombre": "Rock", "icono": "v1"}]}]
        self.pres = [{"usuario": "juan", "nombre": "Juan", "sintonia": {"usuario": "juan", "emisora": "Rock"}},
                     {"usuario": "ana", "nombre": "Ana", "sintonia": {"usuario": "juan", "emisora": "Rock"}}]

    def directorio(self):
        return self.dir

    def presencia(self):
        return self.pres

    def sintonizar(self, usuario, nombre, oir_aca=True):
        self.llamadas.append((usuario, nombre, oir_aca))
        if self.error:
            raise self.error


class IconosFalsos:
    def __init__(self, ruta):
        self.ruta_, self.llamadas = ruta, []

    def ruta(self, usuario, nombre, version):
        self.llamadas.append((usuario, nombre, version))
        return self.ruta_


@pytest.fixture
def con_cadenas(tmp_path):
    radio, difusor = RadioFalsa(), DifusorFalso()
    radio.logo = tmp_path / "logo.png"
    radio.logo.write_bytes(b"\x89PNG-de-prueba")
    radio.sin_logo = tmp_path / "no-existe.png"
    ajeno = tmp_path / "ajeno.png"
    ajeno.write_bytes(b"\x89PNG-ajeno")
    ajenas, iconos = AjenasFalsa(), IconosFalsos(ajeno)
    srv = crear_servidor_lan(radio, difusor, TOKEN, "127.0.0.1", 0, ajenas=ajenas, propio="ana", iconos_ajenos=iconos)
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.05), daemon=True).start()
    srv.radio, srv.difusor, srv.puerto = radio, difusor, srv.server_address[1]
    srv.ajenas, srv.iconos = ajenas, iconos
    yield srv
    srv.shutdown()
    srv.server_close()


RUTAS_CADENAS = [("GET", "/api/cadenas"), ("GET", "/api/presencia"), ("POST", "/api/sintonizar"),
                 ("GET", "/api/icono/juan/Rock")]


@pytest.mark.parametrize("metodo, ruta", RUTAS_CADENAS)
@pytest.mark.parametrize("autorizacion", [None, "Bearer ", "Bearer mala", TOKEN])
def test_lan_cadenas_sin_clave_401(con_cadenas, metodo, ruta, autorizacion):
    codigo, _, datos = (pedir(con_cadenas, metodo, ruta, token=None) if autorizacion is None
                        else pedir(con_cadenas, metodo, ruta, autorizacion=autorizacion))
    assert codigo == 401 and TOKEN.encode() not in datos
    assert con_cadenas.radio.llamadas == [] and con_cadenas.ajenas.llamadas == []


def test_lan_cadenas_con_clave(con_cadenas):
    codigo, r, datos = pedir(con_cadenas, "GET", "/api/cadenas")
    assert codigo == 200 and r.getheader("Content-Type") == "application/json; charset=utf-8"
    cuerpo = json.loads(datos)
    assert [c["usuario"] for c in cuerpo["cadenas"]] == ["ana", "juan"]
    assert [e["nombre"] for e in cuerpo["cadenas"][0]["emisoras"]] == NOMBRES
    iconos = {e["nombre"]: e["icono"] for c in cuerpo["cadenas"] for e in c["emisoras"] if e["icono"]}
    assert iconos["Pop Hits F.M."].startswith("/api/icono/ana/Pop%20Hits%20F.M.?v=")
    assert iconos["Rock"] == "/api/icono/juan/Rock?v=v1"
    assert str(con_cadenas.radio.logo.parent).encode() not in datos          # nunca rutas de la PC
    assert cuerpo["cadenas"][1]["emisoras"][0]["oyentes"] == [{"usuario": "juan", "nombre": "Juan"}]
    assert all(e["tipo"] == "spotify" and e["disponible"] is True for e in cuerpo["cadenas"][0]["emisoras"])


def test_lan_cadenas_sin_premium_marca_las_de_spotify_no_disponibles(con_cadenas):
    con_cadenas.radio.spotify = False
    cuerpo = json.loads(pedir(con_cadenas, "GET", "/api/cadenas")[2])
    assert all(e["disponible"] is False for e in cuerpo["cadenas"][0]["emisoras"])


def test_lan_sin_cuenta_solo_la_propia(tmp_path):
    radio = RadioFalsa()
    radio.logo = tmp_path / "logo.png"
    radio.logo.write_bytes(b"\x89PNG")
    radio.sin_logo = tmp_path / "no.png"
    srv = crear_servidor_lan(radio, DifusorFalso(), TOKEN, "127.0.0.1", 0)
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.05), daemon=True).start()
    srv.puerto = srv.server_address[1]
    try:
        cuerpo = json.loads(pedir(srv, "GET", "/api/cadenas")[2])
        assert [c["usuario"] for c in cuerpo["cadenas"]] == [""]
        assert json.loads(pedir(srv, "GET", "/api/presencia")[2]) == {"escuchando": []}
        codigo, _, datos = pedir(srv, "POST", "/api/sintonizar", cuerpo=b'{"usuario": "juan", "estacion": "Rock"}')
        assert codigo == 503 and json.loads(datos) == {"error": "no hay conexión con el sitio central"}
        assert pedir(srv, "GET", "/api/icono/juan/Rock")[0] == 404
        assert pedir(srv, "GET", "/api/icono//Pop%20Hits%20F.M.")[0] == 200        # el propio, sin cuenta
    finally:
        srv.shutdown()
        srv.server_close()


def test_lan_presencia_304(con_cadenas):
    codigo, r, datos = pedir(con_cadenas, "GET", "/api/presencia")
    assert codigo == 200 and [e["usuario"] for e in json.loads(datos)["escuchando"]] == ["juan"]    # sin la cuenta propia
    etag = r.getheader("ETag")
    conexion = http.client.HTTPConnection("127.0.0.1", con_cadenas.puerto, timeout=5)
    conexion.request("GET", "/api/presencia", headers={"Authorization": f"Bearer {TOKEN}", "If-None-Match": etag})
    r2 = conexion.getresponse()
    assert r2.status == 304 and r2.read() == b"" and r2.getheader("ETag") == etag
    conexion.close()
    con_cadenas.ajenas.pres = []
    conexion = http.client.HTTPConnection("127.0.0.1", con_cadenas.puerto, timeout=5)
    conexion.request("GET", "/api/presencia", headers={"Authorization": f"Bearer {TOKEN}", "If-None-Match": etag})
    assert conexion.getresponse().status == 200
    conexion.close()


def test_lan_sintonizar_ajena_sin_tocar_el_monitor(con_cadenas):
    cuerpo = json.dumps({"usuario": "juan", "estacion": "Rock"}).encode()
    codigo, _, datos = pedir(con_cadenas, "POST", "/api/sintonizar", cuerpo=cuerpo)
    assert codigo == 200 and json.loads(datos)["estacion"] == "Pop Hits F.M."          # el estado público, como /station
    assert "volumen" not in json.loads(datos)
    assert con_cadenas.ajenas.llamadas == [("juan", "Rock", False)]         # oir_aca=False: no enciende el monitor local
    assert con_cadenas.radio.llamadas == []
    # una propia: directo a la radio, también sin monitor
    codigo, _, _ = pedir(con_cadenas, "POST", "/api/sintonizar", cuerpo=b'{"estacion": "A/B"}')
    assert codigo == 200 and con_cadenas.radio.llamadas == [("A/B", False)]
    assert pedir(con_cadenas, "POST", "/api/sintonizar", cuerpo=b'{"estacion": "No existe"}')[0] == 404
    assert pedir(con_cadenas, "POST", "/api/sintonizar", cuerpo=b'{"usuario": 3, "estacion": "A/B"}')[0] == 400
    assert pedir(con_cadenas, "POST", "/api/sintonizar", cuerpo=b'no es json')[0] == 400
    assert pedir(con_cadenas, "POST", "/api/sintonizar", cuerpo=b'{}')[0] == 400


def test_lan_sintonizar_ajena_con_errores(con_cadenas):
    from cassette_fm.ajenas import EmisoraAjenaInexistente, SinSitio
    cuerpo = b'{"usuario": "juan", "estacion": "Rock"}'
    con_cadenas.ajenas.error = SinSitio()
    codigo, _, datos = pedir(con_cadenas, "POST", "/api/sintonizar", cuerpo=cuerpo)
    assert codigo == 503 and json.loads(datos) == {"error": "no hay conexión con el sitio central"}
    con_cadenas.ajenas.error = EmisoraAjenaInexistente("esa emisora no existe")
    codigo, _, datos = pedir(con_cadenas, "POST", "/api/sintonizar", cuerpo=cuerpo)
    assert codigo == 404 and json.loads(datos) == {"error": "esa emisora no existe"}
    from cassette_fm.ajenas import SinSpotify
    con_cadenas.ajenas.error = SinSpotify()
    codigo, _, datos = pedir(con_cadenas, "POST", "/api/sintonizar", cuerpo=cuerpo)
    assert codigo == 409 and json.loads(datos) == {"error": "Solo disponible con una cuenta de Spotify Premium"}
    con_cadenas.ajenas.error = RuntimeError("detalle interno " + TOKEN)
    codigo, _, datos = pedir(con_cadenas, "POST", "/api/sintonizar", cuerpo=cuerpo)
    assert codigo == 500 and b"detalle" not in datos


def test_lan_sintonizar_propia_de_spotify_sin_premium_409(con_cadenas):
    from cassette_fm.reproductores import SpotifyNoConfigurado
    con_cadenas.radio.error = SpotifyNoConfigurado()
    cuerpo = json.dumps({"usuario": "", "estacion": NOMBRES[0]}).encode()
    codigo, _, datos = pedir(con_cadenas, "POST", "/api/sintonizar", cuerpo=cuerpo)
    assert codigo == 409 and json.loads(datos) == {"error": "Solo disponible con una cuenta de Spotify Premium"}


def test_lan_icono_ajeno(con_cadenas):
    codigo, r, datos = pedir(con_cadenas, "GET", "/api/icono/juan/Rock?v=lo-que-diga-el-cliente")
    assert codigo == 200 and datos == b"\x89PNG-ajeno" and r.getheader("Content-Type") == "image/png"
    assert con_cadenas.iconos.llamadas == [("juan", "Rock", "v1")]       # la versión del directorio, no la del pedido
    assert pedir(con_cadenas, "GET", "/api/icono/juan/Otra")[0] == 404
    assert pedir(con_cadenas, "GET", "/api/icono/nadie/Rock")[0] == 404
    # el logo propio, del archivo de la radio por nombre
    codigo, _, datos = pedir(con_cadenas, "GET", "/api/icono/ana/Pop%20Hits%20F.M.")
    assert codigo == 200 and datos == b"\x89PNG-de-prueba"
    assert pedir(con_cadenas, "GET", "/api/icono/ana/M%C3%A1s%20Gasolina%20F.M.")[0] == 404        # su archivo no existe
    assert pedir(con_cadenas, "GET", "/api/icono/ana/..%2F..%2Fetc%2Fpasswd")[0] == 404


@pytest.mark.parametrize("metodo", ["PUT", "DELETE", "PATCH"])
def test_lan_cadenas_metodos_no_previstos_405(con_cadenas, metodo):
    assert pedir(con_cadenas, metodo, "/api/cadenas")[0] == 405


def test_lan_sintonizar_usuario_vacio_es_la_propia(con_cadenas):
    codigo, _, _ = pedir(con_cadenas, "POST", "/api/sintonizar", cuerpo=b'{"usuario": "", "estacion": "A/B"}')
    assert codigo == 200 and con_cadenas.radio.llamadas == [("A/B", False)] and con_cadenas.ajenas.llamadas == []


def test_lan_icono_ajeno_con_version_peligrosa_no_inyecta_encabezados(con_cadenas):
    con_cadenas.ajenas.dir[0]["emisoras"][0]["icono"] = "v1\r\nX-Inyectado: si"
    codigo, r, _ = pedir(con_cadenas, "GET", "/api/icono/juan/Rock")
    assert codigo == 200 and r.getheader("X-Inyectado") is None and r.getheader("X-Content-Type-Options") == "nosniff"
    assert "\n" not in r.getheader("ETag")


@pytest.mark.parametrize("ruta", ["/api/sintonizar", "/station/Pop%20Hits%20F.M."])
@pytest.mark.parametrize("largo", ["abc", "-5", "1e3"])
def test_lan_content_length_roto_400(con_cadenas, ruta, largo):
    import socket
    s = socket.create_connection(("127.0.0.1", con_cadenas.puerto), timeout=5)
    s.sendall(f"POST {ruta} HTTP/1.0\r\nAuthorization: Bearer {TOKEN}\r\nContent-Length: {largo}\r\n\r\n".encode())
    respuesta = b""
    while chunk := s.recv(4096):
        respuesta += chunk
    s.close()
    assert respuesta.startswith(b"HTTP/1.0 400") and "Content-Length".encode() in respuesta
    assert con_cadenas.radio.llamadas == [] and con_cadenas.ajenas.llamadas == []


def test_saltar_sin_oir_aca_y_responde_como_station(servidor):
    codigo, r, datos = pedir(servidor, "POST", "/saltar")
    assert codigo == 200 and servidor.radio.llamadas == [("saltar", False)]
    cuerpo = json.loads(datos)
    assert cuerpo["estacion"] == "Pop Hits F.M." and "usuario" in cuerpo


def test_saltar_con_cuerpo_lo_ignora(servidor):
    assert pedir(servidor, "POST", "/saltar", cuerpo=b"{}")[0] == 200
    assert servidor.radio.llamadas == [("saltar", False)]


def test_saltar_con_la_radio_apagada_409(servidor):
    from cassette_fm.radio import RadioApagada
    servidor.radio.error = RadioApagada("no hay una estación sintonizada")
    codigo, _, datos = pedir(servidor, "POST", "/saltar")
    assert codigo == 409 and "error" in json.loads(datos)


def test_saltar_con_un_fallo_inesperado_500_sin_detalle(servidor):
    servidor.radio.error = RuntimeError("secreto interno")
    codigo, _, datos = pedir(servidor, "POST", "/saltar")
    assert codigo == 500 and b"secreto" not in datos


def test_saltar_con_get_no_existe(servidor):
    assert pedir(servidor, "GET", "/saltar")[0] in (404, 405)
    assert servidor.radio.llamadas == []
