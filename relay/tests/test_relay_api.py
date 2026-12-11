"""La API del sitio central contra el sitio de verdad en un hilo: registro, links, sesiones, receptor elegido, audio,
logos, tráfico y administración."""
import hashlib
import http.client
import json
import socket
import threading
import time
import urllib.parse

import pytest
from websockets.exceptions import ConnectionClosed, InvalidHandshake

from ayudas_relay import (ADMIN, AJUSTES_RAPIDOS, CADENAS, CODIGO, CUENTAS, RECEPTORES, TRAFICO, RelayEnHilo,
                          abrir_link, bearer, cadena, casa, cookie_de, emisora, emisora_mp3, entrar, esperar, estado,
                          link_web, pc_en_linea, recibir_tipo, registrar)
from cassette_relay.trafico import CABECERAS

PNG = b"\x89PNG\r\n\x1a\n" + b"\x01" * 50
ADMIN_BEARER = bearer(ADMIN)


def _json(respuesta):
    return json.loads(respuesta[2])


def _cuenta_id(relay, usuario):
    return relay.en_loop(lambda: relay.app[CUENTAS].por_usuario(usuario).id)


def _contestar(ws, tipo, ok=True, error=None):
    """Un hilo que contesta como la PC la próxima orden `tipo` (y la guarda en `hilo.recibido`)."""
    def hilo():
        m = recibir_tipo(ws, tipo)
        r = {"tipo": "resultado", "id": m["id"], "ok": ok}
        if error:
            r["error"] = error
        ws.send(json.dumps(r))
        hilo.recibido = m
    t = threading.Thread(target=hilo, daemon=True)
    t.start()
    hilo.hilo = t
    return hilo


def _se_corta(ws, timeout=2.0):
    """True si el sitio cierra el WebSocket dentro del plazo (lo que llegue antes, como una demanda, se descarta)."""
    fin = time.monotonic() + timeout
    try:
        while time.monotonic() < fin:
            ws.recv(timeout=max(0.01, fin - time.monotonic()))
    except ConnectionClosed:
        return True
    except TimeoutError:
        pass
    return False


def _leer_hasta_el_corte(r, plazo=2.0):
    """Lee la respuesta de `/api/escuchar` hasta que el sitio la corta; falla si tarda más que `plazo` (con
    `sin_audio` de 10 s, el corte por falta de audio no llega antes)."""
    inicio = time.monotonic()
    datos = r.read()
    assert time.monotonic() - inicio < plazo, "el oyente no se cortó"
    return datos


@pytest.fixture
def relay_paciente():
    """Con 10 s de tolerancia sin audio: que el oyente se corte por lo que se prueba, no por falta de audio."""
    r = RelayEnHilo(**{**AJUSTES_RAPIDOS, "sin_audio": 10.0})
    yield r
    r.cerrar()


def _link_pc(relay, sesion):
    status, _, cuerpo = relay.pedir("POST", "/api/links/pc", {}, sesion)
    assert status == 200, cuerpo
    return json.loads(cuerpo)["url"]


def _asociar(relay, url, nombre_pc="notebook"):
    token_link = urllib.parse.urlsplit(url).path.rsplit("/", 1)[1]
    return relay.pedir("POST", "/api/asociar", {"link": token_link, "pc": nombre_pc})


def _escuchar(relay, sesion, calidad=64, extra=""):
    conexion = http.client.HTTPConnection("127.0.0.1", relay.puerto, timeout=5)
    conexion.request("GET", f"/api/escuchar?calidad={calidad}{extra}", headers=sesion)
    return conexion, conexion.getresponse()


def _publicar(ws, relay, usuario, nombres):
    ws.send(json.dumps({"tipo": "cadena", "version": "v1", "emisoras": [
        {"nombre": n, "tipo": "spotify", "dj": {"voz": "dora", "idioma": "es"}, "temas": []} for n in nombres]}))
    cuenta_id = _cuenta_id(relay, usuario)
    assert esperar(lambda: relay.en_loop(lambda: relay.app[CADENAS].nombres_de(cuenta_id)) == list(nombres))


# --- registro y cuenta desde la PC ---

def test_registro_y_cuenta_desde_la_pc(relay):
    status, _, cuerpo = relay.pedir("POST", "/api/registro", {"codigo": CODIGO, "usuario": "ana", "nombre": "Ana",
                                                              "pc": "escritorio"})
    assert status == 201
    r = json.loads(cuerpo)
    assert r["usuario"] == "ana" and r["publica"] is True and len(r["token"]) >= 40
    status, _, cuerpo = relay.pedir("GET", "/casa/cuenta", headers=bearer(r["token"]))
    c = json.loads(cuerpo)
    assert status == 200
    assert (c["usuario"], c["nombre"], c["publica"]) == ("ana", "Ana", True) and isinstance(c["pc"], int)
    assert c["pcs"] == [{"id": c["pc"], "nombre": "escritorio", "publica": True}]
    assert relay.pedir("GET", "/casa/cuenta", headers=bearer("otro-token"))[0] == 401
    assert relay.pedir("GET", "/casa/cuenta")[0] == 401


@pytest.mark.parametrize("cuerpo, status", [
    ({"codigo": "otro-codigo", "usuario": "beto", "nombre": "Beto", "pc": "pc"}, 401),
    ({"codigo": CODIGO, "usuario": "API", "nombre": "Beto", "pc": "pc"}, 400),
    ({"codigo": CODIGO, "usuario": "admin", "nombre": "Beto", "pc": "pc"}, 400),
    ({"codigo": CODIGO, "usuario": "beto", "nombre": "", "pc": "pc"}, 400),
    (["no", "es", "objeto"], 400),
])
def test_registro_invalido(relay, cuerpo, status):
    r = relay.pedir("POST", "/api/registro", cuerpo)
    assert r[0] == status and "error" in _json(r)


def test_registro_repetido_409_y_bloqueo_429(relay):
    registrar(relay, "ana")
    r = relay.pedir("POST", "/api/registro", {"codigo": CODIGO, "usuario": "ana", "nombre": "Ana", "pc": "pc"})
    assert r[0] == 409 and _json(r)["error"]
    for _ in range(5):
        assert relay.pedir("POST", "/api/registro", {"codigo": "mal-codigo", "usuario": "beto", "nombre": "B",
                                                     "pc": "pc"})[0] == 401
    assert relay.pedir("POST", "/api/registro", {"codigo": CODIGO, "usuario": "beto", "nombre": "B", "pc": "pc"})[0] == 429


def test_registro_exige_json_chico(relay):
    crudo = json.dumps({"codigo": CODIGO, "usuario": "ana", "nombre": "Ana", "pc": "pc"}).encode()
    assert relay.pedir("POST", "/api/registro", crudo, {"Content-Type": "text/plain"})[0] == 415
    assert relay.pedir("POST", "/api/registro", b"{roto", {"Content-Type": "application/json"})[0] == 400
    grande = {"codigo": CODIGO, "usuario": "ana", "nombre": "x" * 10_000, "pc": "pc"}
    assert relay.pedir("POST", "/api/registro", grande)[0] == 413


def test_cuerpo_grande_en_trozos_413(relay):
    s = socket.create_connection(("127.0.0.1", relay.puerto), timeout=5)
    s.sendall(b"POST /api/registro HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
              b"Transfer-Encoding: chunked\r\n\r\n")
    for _ in range(10):
        s.sendall(b"400\r\n" + b"x" * 1024 + b"\r\n")
    s.sendall(b"0\r\n\r\n")
    assert s.recv(100).startswith(b"HTTP/1.1 413")
    s.close()


# --- entrar a la web ---

def test_entrar_por_link_pone_la_sesion(relay, caplog):
    token = registrar(relay, "ana")
    status, _, cuerpo = relay.pedir("POST", "/casa/link-web", headers={**bearer(token), "Host": "sitio.example",
                                                                        "X-Forwarded-Proto": "https"})
    url = json.loads(cuerpo)["url"]
    assert status == 200 and url.startswith("https://sitio.example/entrar/")
    token_link = urllib.parse.urlsplit(url).path.rsplit("/", 1)[1]
    # la página: un botón que manda el link por POST, sin decir de quién es
    status, headers, pagina = relay.pedir("GET", f"/entrar/{token_link}")
    assert status == 200 and headers["Content-Type"].startswith("text/html")
    assert headers["Cache-Control"] == "no-store" and headers["Referrer-Policy"] == "same-origin"
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"] and "Set-Cookie" not in headers
    assert b'<form method="post" action="/entrar">' in pagina
    assert f'<input type="hidden" name="link" value="{token_link}">'.encode() in pagina
    assert b"<script" not in pagina and b"ana" not in pagina.lower() and b"Ana" not in pagina
    # el botón
    status, headers, _ = abrir_link(relay, token_link, {"X-Forwarded-Proto": "https"})
    assert status == 303 and headers["Location"] == "/"
    assert headers["Cache-Control"] == "no-store" and headers["Referrer-Policy"] == "no-referrer"
    crudo = headers["Set-Cookie"]
    assert crudo.startswith("sesion=") and "HttpOnly" in crudo and "SameSite=Lax" in crudo
    assert "Max-Age=15552000" in crudo and "Path=/" in crudo and "Secure" in crudo
    sesion = {"Cookie": cookie_de(headers)}
    assert relay.pedir("GET", "/api/estado", headers=sesion)[0] == 200
    # el link es de un solo uso, y ni él ni el token de la PC quedan en el log
    status, headers, _ = abrir_link(relay, token_link)
    assert (status, headers["Location"]) == (303, "/?entrar=vencido") and "Set-Cookie" not in headers
    assert token_link not in caplog.text and token not in caplog.text


def test_la_vista_previa_no_gasta_el_link(relay):
    """Las apps de mensajería abren el link para armar la vista previa: ese GET no puede gastarlo ni entrar."""
    token_link = link_web(relay, registrar(relay, "ana"))
    for _ in range(3):
        status, headers, _ = relay.pedir("GET", f"/entrar/{token_link}")
        assert status == 200 and "Set-Cookie" not in headers
    for _ in range(10):                                   # abrir links inventados tampoco cuenta como intento
        assert relay.pedir("GET", "/entrar/inventado")[0] == 200
    status, headers, _ = abrir_link(relay, token_link)
    assert (status, headers["Location"]) == (303, "/") and cookie_de(headers).startswith("sesion=")


def test_el_boton_de_la_pagina_entra_con_el_origin_del_sitio(relay):
    """Con `Referrer-Policy: no-referrer` el navegador manda `Origin: null` en el POST del botón (Fetch), y eso se
    rechaza por el login CSRF: la página tiene que ser `same-origin`, que tampoco deja salir el link a otros sitios.
    Después de ese GET, el navegador manda el Origin del propio sitio."""
    token_link = link_web(relay, registrar(relay, "ana"))
    sitio = {"Host": "sitio.example", "X-Forwarded-Proto": "https"}
    _, headers, _ = relay.pedir("GET", f"/entrar/{token_link}", headers=sitio)
    assert headers["Referrer-Policy"] == "same-origin"
    status, headers, _ = abrir_link(relay, token_link, {**sitio, "Origin": "https://sitio.example"})
    assert (status, headers["Location"], headers["Referrer-Policy"]) == (303, "/", "no-referrer")
    assert cookie_de(headers).startswith("sesion=")


def test_pagina_de_entrar_escapa_el_link(relay):
    status, _, pagina = relay.pedir("GET", "/entrar/" + urllib.parse.quote('"><script>alert(1)</script>', safe=""))
    assert status == 200 and b"<script" not in pagina and b"&quot;&gt;&lt;script&gt;" in pagina


def test_entrar_desde_otro_sitio_403_sin_gastar_el_link(relay):
    """Un formulario de otro sitio no puede meter al navegador en una cuenta ajena."""
    token_link = link_web(relay, registrar(relay, "ana"))
    for origen in ("https://malo.example", "null"):
        status, headers, _ = abrir_link(relay, token_link, {"Origin": origen})
        assert status == 403 and "Set-Cookie" not in headers
    status, headers, _ = abrir_link(relay, token_link, {"Origin": f"http://127.0.0.1:{relay.puerto}"})
    assert (status, headers["Location"]) == (303, "/")


def test_entrar_exige_formulario_chico(relay):
    token_link = link_web(relay, registrar(relay, "ana"))
    assert relay.pedir("POST", "/entrar", {"link": token_link})[0] == 415
    grande = urllib.parse.urlencode({"link": token_link, "relleno": "x" * 5000}).encode()
    assert relay.pedir("POST", "/entrar", grande, {"Content-Type": "application/x-www-form-urlencoded"})[0] == 413
    muchos = b"&".join(b"c%d=1" % i for i in range(50))
    assert relay.pedir("POST", "/entrar", muchos, {"Content-Type": "application/x-www-form-urlencoded"})[0] == 400
    status, headers, _ = abrir_link(relay, token_link)               # el link sigue sirviendo
    assert (status, headers["Location"]) == (303, "/")


def test_cookie_sin_https_no_es_secure(relay):
    token_link = link_web(relay, registrar(relay, "ana"))
    assert "Secure" not in abrir_link(relay, token_link)[1]["Set-Cookie"]


def test_link_vencido_redirige_con_aviso(relay):
    token_link = link_web(relay, registrar(relay, "ana"))
    cuentas = relay.app[CUENTAS]
    reloj = cuentas._reloj
    cuentas._reloj = lambda: reloj() + 601            # pasaron los 10 minutos
    try:
        status, headers, _ = abrir_link(relay, token_link)
    finally:
        cuentas._reloj = reloj
    assert (status, headers["Location"]) == (303, "/?entrar=vencido") and "Set-Cookie" not in headers
    status, headers, _ = abrir_link(relay, "inventado")
    assert (status, headers["Location"]) == (303, "/?entrar=vencido")
    status, headers, _ = relay.pedir("POST", "/entrar", b"", {"Content-Type": "application/x-www-form-urlencoded"})
    assert (status, headers["Location"]) == (303, "/?entrar=vencido")


def test_links_malos_bloquean_y_redirige_con_aviso(relay):
    token_link = link_web(relay, registrar(relay, "ana"))
    for _ in range(5):
        abrir_link(relay, "inventado")
    status, headers, _ = abrir_link(relay, token_link)     # el bueno tampoco entra mientras dura el bloqueo
    assert (status, headers["Location"]) == (303, "/?entrar=bloqueado") and "Set-Cookie" not in headers


def test_salir_borra_la_cookie(relay):
    sesion = entrar(relay, registrar(relay, "ana"))
    status, headers, _ = relay.pedir("POST", "/api/salir", {}, sesion)
    assert status == 204
    crudo = headers["Set-Cookie"]
    assert cookie_de(headers) in ("sesion=", 'sesion=""') and "Max-Age=0" in crudo


def test_salir_anula_esa_sesion_y_no_las_otras(relay):
    token = registrar(relay, "ana")
    celular = entrar(relay, token)
    time.sleep(1.1)                    # otro segundo: la cookie lleva la hora de emisión, así que es otra sesión
    notebook = entrar(relay, token)
    assert celular != notebook
    assert relay.pedir("POST", "/api/salir", {}, celular)[0] == 204
    assert relay.pedir("GET", "/api/estado", headers=celular)[0] == 401      # la copia de esa cookie ya no vale
    assert relay.pedir("GET", "/api/estado", headers=notebook)[0] == 200


def test_cerrar_sesiones_desde_la_pc(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    assert relay.pedir("POST", "/casa/cerrar-sesiones", headers=bearer(token))[0] == 204
    assert relay.pedir("GET", "/api/estado", headers=sesion)[0] == 401
    assert relay.pedir("GET", "/api/estado", headers=entrar(relay, token))[0] == 200


@pytest.mark.parametrize("metodo, ruta", [
    ("GET", "/api/estado"), ("POST", "/api/sintonizar"), ("POST", "/api/siguiente"), ("POST", "/api/anterior"),
    ("POST", "/api/saltar"), ("POST", "/api/locutor"),
    ("GET", "/api/escuchar?calidad=64"), ("GET", "/api/icono/ana/A"), ("POST", "/api/links/pc"),
    ("DELETE", "/api/pcs/1"), ("POST", "/api/salir"), ("GET", "/api/cadenas"), ("GET", "/api/presencia"),
])
def test_sin_sesion_401(relay, metodo, ruta):
    token = registrar(relay, "ana")
    for headers in ({}, {"Cookie": "sesion=1.2.3.abc"}, bearer(token), {"Cookie": "sesion=1.²3.ab"}):
        if ruta.startswith("/api/icono/") and "Authorization" in headers:
            continue                                    # los logos también los baja la PC con su token
        r = relay.pedir(metodo, ruta, {} if metodo == "POST" else None, headers)
        assert r[0] == 401 and "error" in _json(r), headers


def test_bytes_no_utf8_dan_401_no_500(relay):
    assert relay.pedir("GET", "/api/estado", headers={"Cookie": "sesion=1.2.99999999999.\xff\xff"})[0] == 401
    assert relay.pedir("GET", "/casa/cuenta", headers={"Authorization": "Bearer \xff\xfe"})[0] == 401
    assert relay.pedir("GET", "/admin/cuentas", headers={"Authorization": "Bearer \xff\xfe"})[0] == 401


# --- estado y órdenes ---

def test_estado_sin_receptor(relay):
    sesion = entrar(relay, registrar(relay, "ana", "escritorio"))
    status, _, cuerpo = relay.pedir("GET", "/api/estado", headers=sesion)
    e = json.loads(cuerpo)
    assert status == 200
    assert (e["usuario"], e["nombre"], e["receptor"], e["calidades"]) == ("ana", "Ana", None, [32, 64, 96, 160])
    assert [(r["nombre"], r["en_linea"]) for r in e["receptores"]] == [("escritorio", False)]
    assert e["trafico"]["usado"] > 0                          # lo que se sirvió para registrar y entrar
    assert {k: v for k, v in e["trafico"].items() if k != "usado"} == {"limite": 5_000_000_000, "aviso": False,
                                                                      "cortado": False}


def test_estado_radio_trae_de_quien_es_la_emisora_que_suena(relay):
    """La PC manda `sintonia` (de quién es la emisora); la web lee `radio.usuario`: el sitio lo agrega."""
    token_ana, token_beto = registrar(relay, "ana"), registrar(relay, "beto")
    sesion_ana, sesion_beto = entrar(relay, token_ana), entrar(relay, token_beto)
    ws_ana = pc_en_linea(relay, token_ana, estacion="Rock", sintonia=_sintonia("juan", "Rock"))   # una ajena
    ws_beto = pc_en_linea(relay, token_beto, estacion="Jazz", sintonia=_sintonia("beto", "Jazz"))  # una propia
    radio_ana = _json(relay.pedir("GET", "/api/estado", headers=sesion_ana))["receptor"]["radio"]
    radio_beto = _json(relay.pedir("GET", "/api/estado", headers=sesion_beto))["receptor"]["radio"]
    assert (radio_ana["usuario"], radio_ana["sintonia"]) == ("juan", {"usuario": "juan", "emisora": "Rock"})
    assert radio_beto["usuario"] == "beto"
    ws_ana.close()
    ws_beto.close()


def test_estado_radio_sin_sintonia_no_tiene_usuario(relay):
    token = registrar(relay, "ana")
    ws = pc_en_linea(relay, token, estacion="B")
    radio = _json(relay.pedir("GET", "/api/estado", headers=entrar(relay, token)))["receptor"]["radio"]
    assert radio["usuario"] is None
    ws.close()


def test_estado_radio_deja_pasar_fuera_del_aire_solo_si_es_verdadero(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)

    def radio():
        return _json(relay.pedir("GET", "/api/estado", headers=sesion))["receptor"]["radio"]

    ws = pc_en_linea(relay, token, estacion="Rock", fuera_del_aire=True, sintonia=_sintonia("juan", "Rock"))
    assert radio()["fuera_del_aire"] is True
    ws.send(json.dumps(estado(seq=2, estacion="Jazz", fuera_del_aire=False)))
    assert esperar(lambda: radio()["estacion"] == "Jazz") and radio()["fuera_del_aire"] is False
    ws.send(json.dumps(estado(seq=3, estacion="Pop", fuera_del_aire="sí")))        # lo que no es un booleano no sale a la web
    assert esperar(lambda: radio()["estacion"] == "Pop") and radio()["fuera_del_aire"] is False
    ws.close()


def test_estado_radio_spotify_solo_es_falso_si_es_falso(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)

    def radio():
        return _json(relay.pedir("GET", "/api/estado", headers=sesion))["receptor"]["radio"]

    ws = pc_en_linea(relay, token, estacion="Rock")           # una PC vieja no manda `spotify`
    assert "spotify" not in radio()
    ws.send(json.dumps(estado(seq=2, estacion="Jazz", spotify=False)))
    assert esperar(lambda: radio()["estacion"] == "Jazz") and radio()["spotify"] is False
    ws.send(json.dumps(estado(seq=3, estacion="Pop", spotify=True)))
    assert esperar(lambda: radio()["estacion"] == "Pop") and radio()["spotify"] is True
    ws.send(json.dumps(estado(seq=4, estacion="Cumbia", spotify="no")))         # lo que no es `false` cuenta como sí
    assert esperar(lambda: radio()["estacion"] == "Cumbia") and radio()["spotify"] is True
    ws.close()


def test_estado_con_receptor_y_lo_ultimo_al_irse(relay):
    token = registrar(relay, "ana", "escritorio")
    sesion = entrar(relay, token)
    ws = pc_en_linea(relay, token, estacion="B")
    e = _json(relay.pedir("GET", "/api/estado", headers=sesion))
    r = e["receptor"]
    assert (r["nombre"], r["en_linea"], r["visto_hace"], r["radio"]["estacion"]) == ("escritorio", True, None, "B")
    assert "tipo" not in r["radio"] and "seq" not in r["radio"]
    assert e["receptores"][0]["en_linea"] is True and e["receptores"][0]["pc"] == r["pc"]
    ws.close()
    assert esperar(lambda: not _json(relay.pedir("GET", "/api/estado", headers=sesion))["receptor"]["en_linea"])
    r = _json(relay.pedir("GET", "/api/estado", headers=sesion))["receptor"]
    assert r["visto_hace"] >= 0 and r["radio"]["estacion"] == "B"


def test_orden_va_al_receptor_elegido(relay):
    token = registrar(relay, "ana", "escritorio")
    sesion = entrar(relay, token)
    _, _, cuerpo = _asociar(relay, _link_pc(relay, sesion))
    token2 = json.loads(cuerpo)["token"]
    ws1 = pc_en_linea(relay, token)
    ws2 = pc_en_linea(relay, token2)                    # el último que se conectó, sin oyentes en ninguno
    hilo = _contestar(ws2, "sintonizar")
    status, _, cuerpo = relay.pedir("POST", "/api/sintonizar", {"estacion": "a/b?c"}, sesion)
    assert (status, json.loads(cuerpo)) == (200, {"ok": True})
    hilo.hilo.join(2)
    assert hilo.recibido["estacion"] == "a/b?c" and hilo.recibido["usuario"] == "ana"
    # con `?pc=` va a esa
    pc1 = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token)).id
    hilo = _contestar(ws1, "siguiente")
    assert relay.pedir("POST", f"/api/siguiente?pc={pc1}", {}, sesion)[0] == 200
    hilo.hilo.join(2)
    assert hilo.recibido["tipo"] == "siguiente"
    # otra cuenta no le puede hablar a esa PC
    otra = entrar(relay, registrar(relay, "beto"))
    assert relay.pedir("POST", f"/api/siguiente?pc={pc1}", {}, otra)[0] == 404
    assert relay.pedir("POST", "/api/siguiente", {}, otra)[0] == 503


def test_saltar_va_al_receptor_como_siguiente(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    ws = pc_en_linea(relay, token)
    hilo = _contestar(ws, "saltar")
    assert relay.pedir("POST", "/api/saltar", {}, sesion)[0] == 200
    hilo.hilo.join(2)
    assert hilo.recibido["tipo"] == "saltar"
    pc = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token)).id
    otra = entrar(relay, registrar(relay, "beto"))
    assert relay.pedir("POST", f"/api/saltar?pc={pc}", {}, otra)[0] == 404
    assert relay.pedir("POST", "/api/saltar", {}, otra)[0] == 503


def test_locutor_va_al_receptor_con_el_muteo(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    ws = pc_en_linea(relay, token)
    for muteado in (True, False):
        hilo = _contestar(ws, "locutor")
        assert relay.pedir("POST", "/api/locutor", {"muteado": muteado}, sesion)[0] == 200
        hilo.hilo.join(2)
        assert hilo.recibido["tipo"] == "locutor" and hilo.recibido["muteado"] is muteado
    pc = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token)).id
    otra = entrar(relay, registrar(relay, "beto"))
    assert relay.pedir("POST", f"/api/locutor?pc={pc}", {"muteado": True}, otra)[0] == 404
    assert relay.pedir("POST", "/api/locutor", {"muteado": True}, otra)[0] == 503


def test_locutor_con_un_cuerpo_invalido_da_400_y_no_llega_a_la_pc(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    ws = pc_en_linea(relay, token)
    for cuerpo in ({}, {"muteado": "si"}, {"muteado": 1}, {"muteado": None}, {"muteado": [True]}):
        r = relay.pedir("POST", "/api/locutor", cuerpo, sesion)
        assert r[0] == 400 and "error" in _json(r), cuerpo
    assert relay.pedir("POST", "/api/locutor", b'{"muteado": true}', {**sesion, "Content-Type": "text/plain"})[0] == 415
    with pytest.raises(AssertionError):
        recibir_tipo(ws, "locutor", timeout=0.3)          # nada llegó a la PC


def test_locutor_sin_receptor_503(relay):
    sesion = entrar(relay, registrar(relay, "ana"))
    r = relay.pedir("POST", "/api/locutor", {"muteado": True}, sesion)
    assert (r[0], _json(r)) == (503, {"error": "la radio está fuera de línea"})


@pytest.mark.parametrize("control", [False, True])
def test_un_invitado_no_puede_mutear_el_locutor(relay, control):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    ws = pc_en_linea(relay, token)
    status, _, cuerpo = relay.pedir("POST", "/api/invitaciones", {"nombre": "Asado", "control": control,
                                                                   "duracion": "6h"}, sesion)
    assert status == 201
    secreto = json.loads(cuerpo)["link"].rsplit("/invitado/", 1)[1]
    status, headers, _ = relay.pedir("POST", "/invitado", urllib.parse.urlencode({"secreto": secreto}).encode(),
                                     {"Content-Type": "application/x-www-form-urlencoded"})
    assert status == 303
    invitado = {"Cookie": headers["Set-Cookie"].split(";", 1)[0]}
    status, _, datos = relay.pedir("POST", "/api/locutor", {"muteado": True}, invitado)
    assert status == 403 and json.loads(datos) == {"error": "una invitación no permite esto"}
    with pytest.raises(AssertionError):
        recibir_tipo(ws, "locutor", timeout=0.3)          # nada llegó a la PC


def test_estado_radio_lleva_locutor_muteado_solo_si_es_verdadero(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)

    def radio():
        return _json(relay.pedir("GET", "/api/estado", headers=sesion))["receptor"]["radio"]

    ws = pc_en_linea(relay, token, estacion="Rock", locutor_muteado=True)
    assert radio()["locutor_muteado"] is True
    ws.send(json.dumps(estado(seq=2, estacion="Jazz", locutor_muteado=False)))
    assert esperar(lambda: radio()["estacion"] == "Jazz") and radio()["locutor_muteado"] is False
    ws.send(json.dumps(estado(seq=3, estacion="Pop", locutor_muteado="sí")))      # lo que no es un booleano no sale a la web
    assert esperar(lambda: radio()["estacion"] == "Pop") and radio()["locutor_muteado"] is False
    ws.close()


def test_orden_rechazada_e_invalida(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    ws = pc_en_linea(relay, token)
    _contestar(ws, "sintonizar", ok=False, error="esa emisora no existe")
    r = relay.pedir("POST", "/api/sintonizar", {"estacion": "Z"}, sesion)
    assert (r[0], _json(r)) == (409, {"error": "esa emisora no existe"})
    for cuerpo in ({"estacion": ""}, {"estacion": 3}, {}, ["A"]):
        assert relay.pedir("POST", "/api/sintonizar", cuerpo, sesion)[0] == 400
    headers = {**sesion, "Content-Type": "text/plain"}
    assert relay.pedir("POST", "/api/sintonizar", b'{"estacion": "A"}', headers)[0] == 415
    assert relay.pedir("POST", "/api/anterior", b"", headers)[0] == 415
    assert relay.pedir("POST", "/api/anterior?pc=abc", {}, sesion)[0] == 400


def test_orden_sin_receptor_503(relay):
    sesion = entrar(relay, registrar(relay, "ana"))
    r = relay.pedir("POST", "/api/siguiente", {}, sesion)
    assert (r[0], _json(r)) == (503, {"error": "la radio está fuera de línea"})


# --- audio y tráfico ---

def test_escuchar_recibe_audio_y_suma_trafico(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    ws = pc_en_linea(relay, token)
    conexion, r = _escuchar(relay, sesion)
    assert r.status == 200 and r.headers["Content-Type"] == "audio/mpeg" and r.headers["Cache-Control"] == "no-store"
    assert recibir_tipo(ws, "demanda") == {"tipo": "demanda", "calidades": [64]}
    cuenta_id = _cuenta_id(relay, "ana")
    receptor = relay.en_loop(lambda: relay.app[RECEPTORES].elegido(cuenta_id))
    assert relay.en_loop(lambda: [o.id for o in receptor.oyentes._por_calidad[64]]) == [cuenta_id]
    audio = casa(relay, "/casa/audio?calidad=64", token)
    audio.send(b"x" * 1000)
    assert r.read(1000) == b"x" * 1000
    conexion.close()
    audio.close()


def test_escuchar_suma_trafico(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    pc_en_linea(relay, token)
    antes = relay.en_loop(lambda: relay.app[TRAFICO].estado()["usado"])
    conexion, r = _escuchar(relay, sesion)
    audio = casa(relay, "/casa/audio?calidad=64", token)
    for _ in range(3):
        audio.send(b"y" * 1000)
    assert r.read(3000) == b"y" * 3000
    # el audio, más los encabezados del stream y los de la apertura del WebSocket de la PC, más la `demanda` que el
    # sitio le manda a la PC por el control cuando aparece el oyente
    demanda = len(json.dumps({"tipo": "demanda", "calidades": [64]}, ensure_ascii=False).encode()) + 6
    assert relay.en_loop(lambda: relay.app[TRAFICO].estado()["usado"]) - antes == 3000 + 2 * CABECERAS + demanda
    conexion.close()
    audio.close()


@pytest.fixture
def relay_chico():
    """Un sitio con 10 kB de tráfico por mes: el corte (95 %) llega a los 9500 bytes."""
    r = RelayEnHilo(**{**AJUSTES_RAPIDOS, "limite_trafico": 10_000, "sin_audio": 10.0})
    yield r
    r.cerrar()


def test_escuchar_corta_con_el_trafico_cortado(relay_chico):
    relay = relay_chico
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    pc_en_linea(relay, token)
    conexion, r = _escuchar(relay, sesion)
    audio = casa(relay, "/casa/audio?calidad=64", token)
    audio.send(b"z" * 9600)                           # se le sirve y con eso pasa el corte: el oyente se corta
    assert _leer_hasta_el_corte(r) == b"z" * 9600
    conexion.close()
    e = _json(relay.pedir("GET", "/api/estado", headers=sesion))
    assert e["trafico"]["cortado"] is True and e["trafico"]["aviso"] is True
    status, _, cuerpo = relay.pedir("GET", "/api/escuchar?calidad=64", headers=sesion)
    assert (status, json.loads(cuerpo)) == (503, {"error": "se terminó el audio de este mes"})
    # todo lo demás sigue andando
    assert relay.pedir("GET", "/api/estado", headers=sesion)[0] == 200
    audio.close()


def test_escuchar_sin_receptor_y_calidad_invalida(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    r = relay.pedir("GET", "/api/escuchar?calidad=64", headers=sesion)
    assert (r[0], _json(r)) == (503, {"error": "la radio está fuera de línea"})
    pc_en_linea(relay, token)
    for calidad in ("128", "abc", "24"):
        assert relay.pedir("GET", f"/api/escuchar?calidad={calidad}", headers=sesion)[0] == 400


def test_head_de_escuchar_no_suma_oyente(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    ws = pc_en_linea(relay, token)
    status, headers, cuerpo = relay.pedir("HEAD", "/api/escuchar?calidad=32", headers=sesion)
    assert status == 200 and headers["Content-Type"] == "audio/mpeg" and cuerpo == b""
    with pytest.raises(AssertionError):
        recibir_tipo(ws, "demanda", timeout=0.5)


def test_oyente_sin_audio_se_corta(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    pc_en_linea(relay, token)
    conexion, r = _escuchar(relay, sesion)
    inicio = time.monotonic()
    assert r.read() == b""
    assert time.monotonic() - inicio < 2.5
    conexion.close()


def test_oyente_lento_no_frena_a_los_demas(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    ws = pc_en_linea(relay, token)
    lento = socket.socket()
    lento.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    lento.connect(("127.0.0.1", relay.puerto))
    lento.sendall(f"GET /api/escuchar?calidad=64 HTTP/1.1\r\nHost: x\r\nCookie: {sesion['Cookie']}\r\n\r\n".encode())
    conexion, rapido = _escuchar(relay, sesion)
    cuenta_id = _cuenta_id(relay, "ana")
    receptor = relay.en_loop(lambda: relay.app[RECEPTORES].elegido(cuenta_id))
    assert esperar(lambda: relay.en_loop(lambda: receptor.oyentes.cuantos(64)) == 2)
    recibir_tipo(ws, "demanda")
    audio = casa(relay, "/casa/audio?calidad=64", token)
    total = bytearray()
    lector = threading.Thread(target=lambda: total.extend(rapido.read(400 * 1024)), daemon=True)
    lector.start()
    for i in range(100):
        audio.send(bytes([i]) * 4096)
        time.sleep(0.01)
    lector.join(5)
    assert bytes(total) == b"".join(bytes([i]) * 4096 for i in range(100))
    assert esperar(lambda: relay.en_loop(lambda: receptor.oyentes.cuantos(64)) == 1, timeout=3)
    lento.close()
    conexion.close()
    audio.close()


# --- logos ---

def test_icono_por_usuario_y_emisora(relay):
    nombre = "Más Gasolina F.M. a/b?c"
    token = registrar(relay, "ana")
    sesion = entrar(relay, registrar(relay, "beto"))     # los logos publicados los ve cualquiera con sesión
    ws = pc_en_linea(relay, token)
    _publicar(ws, relay, "ana", [nombre])
    quoted = urllib.parse.quote(nombre, safe="")
    assert relay.pedir("PUT", f"/casa/icono/{quoted}?v=v1", PNG, {"Content-Type": "image/png", **bearer(token)})[0] == 204
    antes = relay.en_loop(lambda: relay.app[TRAFICO].estado()["usado"])
    status, headers, datos = relay.pedir("GET", f"/api/icono/ana/{quoted}?v=v1", headers=sesion)
    assert status == 200 and datos == PNG and headers["Content-Type"] == "image/png"
    assert headers["Cache-Control"] == "private, max-age=31536000, immutable"
    assert relay.en_loop(lambda: relay.app[TRAFICO].estado()["usado"]) - antes == len(PNG) + CABECERAS
    assert relay.pedir("GET", f"/api/icono/ana/{quoted}", headers=sesion)[1]["Cache-Control"] == "no-cache"
    assert relay.pedir("GET", "/api/icono/ana/desconocida", headers=sesion)[0] == 404
    assert relay.pedir("GET", f"/api/icono/nadie/{quoted}", headers=sesion)[0] == 404
    assert relay.pedir("GET", "/api/icono/ana", headers=sesion)[0] == 404
    assert relay.pedir("GET", f"/api/icono/ana/{quoted}")[0] == 401


# --- cadenas, presencia y sintonizar emisoras de otras cadenas ---

def _con_cadena(relay, usuario, nombres, **estado):
    """Registra la cuenta, publica su cadena con su PC (que queda en línea) y devuelve (token, cookie, ws)."""
    token = registrar(relay, usuario)
    ws = pc_en_linea(relay, token, **estado)
    _publicar(ws, relay, usuario, nombres)
    return token, entrar(relay, token), ws


def _sintonia(usuario, emisora):
    return {"usuario": usuario, "emisora": emisora}


def _oyendo(relay, token, usuario, emisora, **campos):
    """La PC de `token` en línea, sintonizada en esa emisora y con un oyente; espera a que el sitio lo sepa."""
    ws = pc_en_linea(relay, token, sintonia=_sintonia(usuario, emisora), oyentes=1, **campos)
    return ws


def _cadenas(relay, sesion):
    r = relay.pedir("GET", "/api/cadenas", headers=sesion)
    assert r[0] == 200, r[2]
    return _json(r)["cadenas"]


def test_cadenas_propia_primero_y_sin_mi_presencia(relay):
    _, zeta, ws_zeta = _con_cadena(relay, "zeta", ["Z1"], sintonia=_sintonia("ana", "Rock"), oyentes=1)   # yo mismo
    _, _, ws_ana = _con_cadena(relay, "ana", ["Rock", "Jazz"], sintonia=_sintonia("ana", "Jazz"), oyentes=1)
    _, _, ws_beto = _con_cadena(relay, "beto", [])
    ws_carla = _oyendo(relay, registrar(relay, "carla"), "ana", "Rock")
    esperado = [[{"usuario": "carla", "nombre": "Carla"}], [{"usuario": "ana", "nombre": "Ana"}]]
    assert esperar(lambda: [e["oyentes"] for e in _cadenas(relay, zeta)[1]["emisoras"]] == esperado)
    cadenas = _cadenas(relay, zeta)
    assert [c["usuario"] for c in cadenas] == ["zeta", "ana", "beto", "carla"]   # la mía, el resto por usuario
    assert cadenas[0] == {"usuario": "zeta", "nombre": "Zeta",
                          "emisoras": [{"nombre": "Z1", "icono": None, "tipo": "spotify", "oyentes": []}]}
    assert cadenas[1]["nombre"] == "Ana" and [e["nombre"] for e in cadenas[1]["emisoras"]] == ["Rock", "Jazz"]
    assert cadenas[2]["emisoras"] == [] and cadenas[3]["emisoras"] == []
    assert all(ws is not None for ws in (ws_zeta, ws_ana, ws_beto, ws_carla))      # las PCs siguen conectadas


def test_cadenas_cada_emisora_trae_su_tipo(relay):
    token = registrar(relay, "ana")
    ws = pc_en_linea(relay, token)
    ws.send(json.dumps(cadena("v1", emisora("Rock"), emisora_mp3("Carpeta"))))
    cuenta_id = _cuenta_id(relay, "ana")
    assert esperar(lambda: relay.en_loop(lambda: relay.app[CADENAS].nombres_de(cuenta_id)) == ["Rock", "Carpeta"])
    sesion = entrar(relay, registrar(relay, "beto"))
    assert [(e["nombre"], e["tipo"]) for e in _cadenas(relay, sesion)[1]["emisoras"]] == [("Rock", "spotify"), ("Carpeta", "mp3")]
    ws.close()


def test_cadenas_icono_con_version_y_nombres_codificados(relay):
    nombre = "a/b?c"
    token, _, ws = _con_cadena(relay, "ana", [nombre, "Sin logo"])
    sesion = entrar(relay, registrar(relay, "beto"))
    quoted = urllib.parse.quote(nombre, safe="")
    assert relay.pedir("PUT", f"/casa/icono/{quoted}?v=v%201%26x", PNG,
                       {"Content-Type": "image/png", **bearer(token)})[0] == 204
    [beto, ana] = _cadenas(relay, sesion)
    assert [c["usuario"] for c in (beto, ana)] == ["beto", "ana"]
    assert [e["nombre"] for e in ana["emisoras"]] == [nombre, "Sin logo"]
    assert ana["emisoras"][0]["icono"] == f"/api/icono/ana/{quoted}?v=v%201%26x"
    assert ana["emisoras"][1]["icono"] is None
    status, headers, datos = relay.pedir("GET", ana["emisoras"][0]["icono"], headers=sesion)      # la URL sirve
    assert status == 200 and datos == PNG and headers["Cache-Control"] == "private, max-age=31536000, immutable"


def test_presencia_sin_la_propia(relay):
    tok_ana, ana, _ = _con_cadena(relay, "ana", ["Rock"])
    tok_beto, beto, _ = _con_cadena(relay, "beto", ["Jazz"])
    _oyendo(relay, tok_ana, "beto", "Jazz")
    _oyendo(relay, tok_beto, "ana", "Rock")
    assert esperar(lambda: _json(relay.pedir("GET", "/api/presencia", headers=ana))["escuchando"] != [])
    assert _json(relay.pedir("GET", "/api/presencia", headers=ana)) == {
        "escuchando": [{"usuario": "beto", "nombre": "Beto", "sintonia": _sintonia("ana", "Rock")}]}
    assert _json(relay.pedir("GET", "/api/presencia", headers=beto)) == {
        "escuchando": [{"usuario": "ana", "nombre": "Ana", "sintonia": _sintonia("beto", "Jazz")}]}


def test_presencia_etag_y_304(relay):
    tok_ana, ana, _ = _con_cadena(relay, "ana", ["Rock"])
    _, beto, _ = _con_cadena(relay, "beto", [])
    _oyendo(relay, tok_ana, "ana", "Rock")
    assert esperar(lambda: _json(relay.pedir("GET", "/api/presencia", headers=beto))["escuchando"] != [])
    status, headers, cuerpo = relay.pedir("GET", "/api/presencia", headers=beto)
    etag = headers["ETag"]
    assert status == 200 and headers["Cache-Control"] == "no-cache"
    assert etag == '"' + hashlib.sha256(cuerpo).hexdigest()[:16] + '"'
    status, headers, cuerpo = relay.pedir("GET", "/api/presencia", headers={**beto, "If-None-Match": etag})
    assert (status, cuerpo) == (304, b"") and headers["ETag"] == etag
    assert relay.pedir("GET", "/api/presencia", headers={**beto, "If-None-Match": '"otro"'})[0] == 200
    assert relay.pedir("GET", "/api/presencia", headers={**beto, "If-None-Match": f'"x", {etag}'})[0] == 304


def test_presencia_cambia_el_etag(relay):
    tok_ana, ana, ws_ana = _con_cadena(relay, "ana", ["Rock", "Jazz"])
    _, beto, _ = _con_cadena(relay, "beto", [])
    vacio = relay.pedir("GET", "/api/presencia", headers=beto)[1]["ETag"]
    ws_ana.send(json.dumps(estado(seq=2, sintonia=_sintonia("ana", "Rock"), oyentes=1)))
    assert esperar(lambda: relay.pedir("GET", "/api/presencia", headers=beto)[1]["ETag"] != vacio)
    rock = relay.pedir("GET", "/api/presencia", headers=beto)[1]["ETag"]
    ws_ana.send(json.dumps(estado(seq=3, sintonia=_sintonia("ana", "Jazz"), oyentes=1)))
    assert esperar(lambda: relay.pedir("GET", "/api/presencia", headers=beto)[1]["ETag"] not in (vacio, rock))
    ws_ana.send(json.dumps(estado(seq=4, sintonia=_sintonia("ana", "Jazz"), oyentes=0)))
    assert esperar(lambda: relay.pedir("GET", "/api/presencia", headers=beto)[1]["ETag"] == vacio)


def test_sintonizar_ajena_manda_la_orden_con_usuario(relay):
    _con_cadena(relay, "ana", ["Rock"])
    tok_beto = registrar(relay, "beto")
    beto = entrar(relay, tok_beto)
    ws = pc_en_linea(relay, tok_beto)
    hilo = _contestar(ws, "sintonizar")
    r = relay.pedir("POST", "/api/sintonizar", {"usuario": "ana", "estacion": "Rock"}, beto)
    assert (r[0], _json(r)) == (200, {"ok": True})
    hilo.hilo.join(2)
    assert hilo.recibido["usuario"] == "ana" and hilo.recibido["estacion"] == "Rock"


def test_sintonizar_sin_usuario_es_la_propia(relay):
    tok = registrar(relay, "beto")
    beto = entrar(relay, tok)
    ws = pc_en_linea(relay, tok)
    hilo = _contestar(ws, "sintonizar")
    assert relay.pedir("POST", "/api/sintonizar", {"estacion": "Una de carpeta"}, beto)[0] == 200
    hilo.hilo.join(2)
    assert hilo.recibido["usuario"] == "beto" and hilo.recibido["estacion"] == "Una de carpeta"
    hilo = _contestar(ws, "sintonizar")                                    # con el propio usuario es lo mismo
    assert relay.pedir("POST", "/api/sintonizar", {"usuario": "beto", "estacion": "B"}, beto)[0] == 200
    hilo.hilo.join(2)
    assert hilo.recibido["usuario"] == "beto"


def test_sintonizar_usuario_o_emisora_inexistente(relay):
    _con_cadena(relay, "ana", ["Rock"])
    tok = registrar(relay, "beto")
    beto = entrar(relay, tok)
    ws = pc_en_linea(relay, tok)
    r = relay.pedir("POST", "/api/sintonizar", {"usuario": "nadie", "estacion": "Rock"}, beto)
    assert (r[0], _json(r)) == (404, {"error": "ese usuario no existe"})
    r = relay.pedir("POST", "/api/sintonizar", {"usuario": "ana", "estacion": "Fantasma"}, beto)
    assert (r[0], _json(r)) == (404, {"error": "esa emisora no existe"})
    for cuerpo in ({"usuario": 3, "estacion": "Rock"}, {"usuario": "", "estacion": "Rock"}, {"usuario": "ana"}):
        assert relay.pedir("POST", "/api/sintonizar", cuerpo, beto)[0] == 400
    with pytest.raises(AssertionError):                                    # ninguna llegó a la PC
        recibir_tipo(ws, "sintonizar", timeout=0.5)


def test_icono_con_token_de_pc(relay):
    token, _, _ = _con_cadena(relay, "ana", ["Rock"])
    tok_beto = registrar(relay, "beto")
    assert relay.pedir("PUT", "/casa/icono/Rock?v=v1", PNG, {"Content-Type": "image/png", **bearer(token)})[0] == 204
    status, headers, datos = relay.pedir("GET", "/api/icono/ana/Rock?v=v1", headers=bearer(tok_beto))
    assert status == 200 and datos == PNG and headers["Content-Type"] == "image/png"
    assert relay.pedir("GET", "/api/icono/ana/Rock", headers=bearer("token-que-no-existe"))[0] == 401
    assert relay.pedir("GET", "/api/icono/ana/Rock")[0] == 401
    assert relay.pedir("GET", "/api/icono/ana/Otra", headers=bearer(tok_beto))[0] == 404
    assert relay.pedir("GET", "/api/icono/ana/Rock", headers={"Authorization": "Basic abc"})[0] == 401


def test_cadenas_y_presencia_piden_sesion(relay):
    token = registrar(relay, "ana")
    for ruta in ("/api/cadenas", "/api/presencia"):
        for headers in ({}, bearer(token), {"Cookie": "sesion=1.2.3.abc"}):     # un token de PC no sirve
            r = relay.pedir("GET", ruta, headers=headers)
            assert r[0] == 401 and "error" in _json(r), (ruta, headers)
        assert relay.pedir("GET", ruta, headers=entrar(relay, token))[0] == 200
    assert relay.pedir("POST", "/api/sintonizar", {"estacion": "A"}, bearer(token))[0] == 401


# --- PCs de la cuenta ---

def test_sumar_pc_con_link_de_la_web(relay):
    token = registrar(relay, "ana", "escritorio")
    sesion = entrar(relay, token)
    url = _link_pc(relay, {**sesion, "Host": "sitio.example", "X-Forwarded-Proto": "https"})
    assert url.startswith("https://sitio.example/asociar/")
    status, _, cuerpo = _asociar(relay, url)
    r = json.loads(cuerpo)
    assert status == 201 and r["usuario"] == "ana" and r["publica"] is False and r["token"] != token
    c = _json(relay.pedir("GET", "/casa/cuenta", headers=bearer(r["token"])))
    assert c["publica"] is False and [p["nombre"] for p in c["pcs"]] == ["escritorio", "notebook"]
    # el link ya se gastó
    assert _asociar(relay, url)[0] == 401
    assert [p["nombre"] for p in _json(relay.pedir("GET", "/api/estado", headers=sesion))["receptores"]] == [
        "escritorio", "notebook"]


def test_recuperar_la_cuenta_tras_desasociar_la_que_publica(relay):
    """Se perdió la PC que publicaba: desde la web se la desasocia y la PC nueva que se suma pasa a publicar."""
    token = registrar(relay, "ana", "vieja")
    sesion = entrar(relay, token)
    pc_vieja = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token)).id
    assert relay.pedir("DELETE", f"/api/pcs/{pc_vieja}", headers=sesion)[0] == 204
    r = _json(_asociar(relay, _link_pc(relay, sesion), "nueva"))
    assert r["publica"] is True
    assert _json(relay.pedir("GET", "/casa/cuenta", headers=bearer(r["token"])))["publica"] is True
    assert _json(_asociar(relay, _link_pc(relay, sesion), "otra"))["publica"] is False


def test_desasociar_pc_desde_la_web_la_corta(relay):
    token = registrar(relay, "ana", "escritorio")
    sesion = entrar(relay, token)
    token2 = _json(_asociar(relay, _link_pc(relay, sesion)))["token"]
    pc2 = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token2)).id
    ws2 = pc_en_linea(relay, token2)
    otra = entrar(relay, registrar(relay, "beto"))
    assert relay.pedir("DELETE", f"/api/pcs/{pc2}", headers=otra)[0] == 404      # no es de su cuenta
    assert relay.pedir("DELETE", "/api/pcs/abc", headers=sesion)[0] == 404
    assert relay.pedir("DELETE", f"/api/pcs/{pc2}", headers=sesion)[0] == 204
    assert _se_corta(ws2)
    assert relay.pedir("GET", "/casa/cuenta", headers=bearer(token2))[0] == 401
    assert relay.pedir("GET", "/casa/cuenta", headers=bearer(token))[0] == 200


def test_borrar_cuenta_corta_sus_pcs(relay_paciente):
    relay = relay_paciente
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    ws = pc_en_linea(relay, token)
    _publicar(ws, relay, "ana", ["A"])
    cuenta_id = _cuenta_id(relay, "ana")
    conexion, r = _escuchar(relay, sesion)
    assert r.status == 200
    assert relay.pedir("DELETE", "/casa/cuenta", headers=bearer(token))[0] == 204
    assert _leer_hasta_el_corte(r) == b""             # el oyente se corta en el acto
    conexion.close()
    assert _se_corta(ws)                              # el control también
    assert relay.pedir("GET", "/casa/cuenta", headers=bearer(token))[0] == 401
    assert relay.pedir("GET", "/api/estado", headers=sesion)[0] == 401
    assert relay.en_loop(lambda: relay.app[CADENAS].nombres_de(cuenta_id)) == []
    with pytest.raises(InvalidHandshake):             # no puede volver a entrar
        pc_en_linea(relay, token)
    # el usuario queda libre
    registrar(relay, "ana")


# --- administración ---

def test_admin_borra_y_emite_link(relay):
    token = registrar(relay, "ana", "escritorio")
    registrar(relay, "beto")
    ws = pc_en_linea(relay, token)
    _publicar(ws, relay, "ana", ["A"])
    cuenta_id = _cuenta_id(relay, "ana")
    r = relay.pedir("GET", "/admin/cuentas", headers=ADMIN_BEARER)
    assert r[0] == 200
    lista = _json(r)
    assert [(c["usuario"], c["nombre"]) for c in lista] == [("ana", "Ana"), ("beto", "Beto")]
    assert [p["nombre"] for p in lista[0]["pcs"]] == ["escritorio"]
    # link para asociar una PC nueva a una cuenta sin sesiones
    r = relay.pedir("POST", "/admin/cuentas/beto/link-pc", headers={**ADMIN_BEARER, "Host": "sitio.example"})
    url = _json(r)["url"]
    assert r[0] == 200 and url.startswith("http://sitio.example/asociar/")
    assert _json(_asociar(relay, url))["usuario"] == "beto"
    assert relay.pedir("POST", "/admin/cuentas/nadie/link-pc", headers=ADMIN_BEARER)[0] == 404
    # borrar una cuenta la corta
    assert relay.pedir("DELETE", "/admin/cuentas/ana", headers=ADMIN_BEARER)[0] == 204
    assert _se_corta(ws)
    assert relay.pedir("GET", "/casa/cuenta", headers=bearer(token))[0] == 401
    assert relay.en_loop(lambda: relay.app[CADENAS].nombres_de(cuenta_id)) == []
    assert relay.pedir("DELETE", "/admin/cuentas/ana", headers=ADMIN_BEARER)[0] == 404
    assert [c["usuario"] for c in _json(relay.pedir("GET", "/admin/cuentas", headers=ADMIN_BEARER))] == ["beto"]


def test_admin_sin_encabezado_no_cuenta_como_intento(relay):
    """Los bots que barren /admin no traen la clave: no pueden bloquear el registro ni los links."""
    for headers in [{}] * 8 + [{"Authorization": "Basic YWRtaW46YWRtaW4="}, {"Authorization": "Token x"}]:
        r = relay.pedir("GET", "/admin/cuentas", headers=headers)
        assert r[0] == 401 and "error" in _json(r)
    assert relay.pedir("GET", "/admin/cuentas", headers=ADMIN_BEARER)[0] == 200
    registrar(relay, "ana")


def test_admin_con_otra_clave_401_y_bloqueo_429(relay):
    for _ in range(4):
        r = relay.pedir("GET", "/admin/cuentas", headers=bearer("otra-clave-cualquiera"))
        assert r[0] == 401 and "error" in _json(r)
    assert relay.pedir("GET", "/admin/cuentas", headers=ADMIN_BEARER)[0] == 200
    relay.pedir("DELETE", "/admin/cuentas/ana", headers=bearer("otra-clave-cualquiera"))
    r = relay.pedir("GET", "/admin/cuentas", headers=ADMIN_BEARER)       # bloqueado aunque la clave sea buena
    assert r[0] == 429 and "error" in _json(r)
    # el mismo límite vale para registrarse y para los links
    assert relay.pedir("POST", "/api/registro", {"codigo": CODIGO, "usuario": "ana", "nombre": "A", "pc": "p"})[0] == 429


# --- arranque y apagado ---

def test_reinicio_sobre_el_mismo_almacen_conserva_cuentas_cadenas_y_trafico():
    primero = RelayEnHilo(**AJUSTES_RAPIDOS)
    try:
        token = registrar(primero, "ana")
        sesion = entrar(primero, token)
        ws = pc_en_linea(primero, token)
        _publicar(ws, primero, "ana", ["A", "B"])
        primero.en_loop(lambda: primero.app[TRAFICO].sumar(1234))     # queda pendiente: se guarda al apagar
        ws.close()
        usado = primero.en_loop(lambda: primero.app[TRAFICO].estado()["usado"])
    finally:
        primero.cerrar()
    segundo = RelayEnHilo(almacen=primero.almacen, **AJUSTES_RAPIDOS)
    try:
        assert segundo.pedir("GET", "/casa/cuenta", headers=bearer(token))[0] == 200
        e = _json(segundo.pedir("GET", "/api/estado", headers=sesion))      # la llave de las sesiones es la misma
        assert e["usuario"] == "ana" and e["trafico"]["usado"] >= usado > 1234      # más la respuesta de /casa/cuenta
        cuenta_id = _cuenta_id(segundo, "ana")
        assert segundo.en_loop(lambda: segundo.app[CADENAS].nombres_de(cuenta_id)) == ["A", "B"]
    finally:
        segundo.cerrar()


# --- página y salud ---

def test_salud(relay):
    status, _, cuerpo = relay.pedir("GET", "/salud")
    assert (status, cuerpo) == (200, b"ok")


def test_pagina_y_sus_archivos_son_publicos(relay):
    status, headers, _ = relay.pedir("GET", "/")
    assert status == 200 and headers["Content-Type"].startswith("text/html")
    for ruta in ["/web/favicon-32.png", "/web/apple-touch-icon.png", "/favicon.ico"]:
        status, headers, cuerpo = relay.pedir("GET", ruta)
        assert status == 200 and headers["Content-Type"].startswith("image/png") and cuerpo[:4] == b"\x89PNG", ruta
    status, headers, _ = relay.pedir("GET", "/manifest.webmanifest")
    assert status == 200 and headers["Content-Type"].startswith("application/manifest+json")
    status, headers, cuerpo = relay.pedir("GET", "/sw.js")
    assert status == 200 and "javascript" in headers["Content-Type"] and b"respondWith" not in cuerpo


def test_los_modulos_de_la_pagina_se_revalidan(relay):
    """La página (no-cache) importa `/web/social.js`: si el módulo quedara en la caché del navegador sin revalidar, tras un
    deploy la página nueva pediría funciones que el módulo viejo no tiene y quedaría en blanco."""
    status, headers, _ = relay.pedir("GET", "/web/social.js")
    assert status == 200 and headers.get("Cache-Control") == "no-cache"


def test_lo_que_se_manda_a_la_pc_suma_al_trafico(relay):
    """Los mensajes del control a la PC (la bienvenida, la demanda, el directorio…) cuentan para la cuota."""
    token = registrar(relay, "ana")
    usado = lambda: relay.en_loop(lambda: relay.app[TRAFICO].estado()["usado"])      # noqa: E731
    ws = casa(relay, token=token)                       # el saludo del WebSocket ya está contado
    antes = usado()
    ws.send(json.dumps({"tipo": "hola", "protocolo": 6, "calidades": [32, 64, 96, 160]}))
    mandado = 0
    for tipo in ("bienvenida", "demanda", "directorio", "presencia"):
        mandado += len(json.dumps(recibir_tipo(ws, tipo), ensure_ascii=False).encode()) + 6
    assert esperar(lambda: usado() - antes >= mandado)
    ws.close()


# --- la API para la web: estado de una PC, ETag de cadenas, página de cada cadena, aviso ---

def test_estado_de_la_pc_elegida(relay):
    token = registrar(relay, "ana", "escritorio")
    sesion = entrar(relay, token)
    token2 = json.loads(_asociar(relay, _link_pc(relay, sesion))[2])["token"]
    pc1 = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token)).id
    pc2 = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token2)).id
    pc_en_linea(relay, token, estacion="A")
    pc_en_linea(relay, token2, estacion="B")              # el último que se conectó: la elegida
    sin_pc = _json(relay.pedir("GET", "/api/estado", headers=sesion))
    assert sin_pc["receptor"]["pc"] == pc2 and sin_pc["receptor"]["radio"]["estacion"] == "B"
    de_la_otra = _json(relay.pedir("GET", f"/api/estado?pc={pc1}", headers=sesion))
    assert de_la_otra["receptor"]["pc"] == pc1 and de_la_otra["receptor"]["radio"]["estacion"] == "A"
    assert de_la_otra["receptores"] == sin_pc["receptores"] and len(sin_pc["receptores"]) == 2
    otra = entrar(relay, registrar(relay, "beto"))
    r = relay.pedir("GET", f"/api/estado?pc={pc1}", headers=otra)
    assert (r[0], _json(r)) == (404, {"error": "esa PC no es de tu cuenta"})
    assert relay.pedir("GET", "/api/estado?pc=x", headers=sesion)[0] == 400


def test_estado_de_una_pc_fuera_de_linea(relay):
    token = registrar(relay, "ana", "escritorio")
    sesion = entrar(relay, token)
    token2 = json.loads(_asociar(relay, _link_pc(relay, sesion))[2])["token"]
    pc1 = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token)).id
    ws1 = pc_en_linea(relay, token, estacion="A")
    pc_en_linea(relay, token2, estacion="B")
    ws1.close()
    assert esperar(lambda: not _json(relay.pedir("GET", f"/api/estado?pc={pc1}", headers=sesion))["receptor"]["en_linea"])
    r = _json(relay.pedir("GET", f"/api/estado?pc={pc1}", headers=sesion))["receptor"]
    assert r["pc"] == pc1 and r["visto_hace"] >= 0 and r["radio"]["estacion"] == "A"
    token3 = json.loads(_asociar(relay, _link_pc(relay, sesion))[2])["token"]       # una que nunca se conectó
    pc3 = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token3)).id
    assert _json(relay.pedir("GET", f"/api/estado?pc={pc3}", headers=sesion))["receptor"] is None


def test_cadenas_con_etag(relay):
    _, ana, ws_ana = _con_cadena(relay, "ana", ["Rock", "Jazz"])
    _, beto, _ = _con_cadena(relay, "beto", [])
    status, headers, cuerpo = relay.pedir("GET", "/api/cadenas", headers=beto)
    assert status == 200 and headers["Cache-Control"] == "no-cache"
    assert [c["usuario"] for c in json.loads(cuerpo)["cadenas"]] == ["beto", "ana"]
    etag = headers["ETag"]
    assert etag == '"' + hashlib.sha256(cuerpo).hexdigest()[:16] + '"'
    status, headers, cuerpo = relay.pedir("GET", "/api/cadenas", headers={**beto, "If-None-Match": etag})
    assert (status, cuerpo) == (304, b"") and headers["ETag"] == etag
    assert relay.pedir("GET", "/api/cadenas", headers={**beto, "If-None-Match": '"otro"'})[0] == 200
    ws_ana.send(json.dumps(estado(seq=2, sintonia=_sintonia("ana", "Rock"), oyentes=1)))        # alguien empieza a escuchar
    assert esperar(lambda: relay.pedir("GET", "/api/cadenas", headers=beto)[1]["ETag"] != etag)
    assert relay.pedir("GET", "/api/cadenas", headers={**beto, "If-None-Match": etag})[0] == 200


def test_pagina_de_cadena_solo_con_usuario_valido(relay, tmp_path):
    (tmp_path / "index.html").write_text("<!doctype html><title>pagina</title>")
    for nombre in ("sw.js", "manifest.webmanifest", "favicon-32.png"):
        (tmp_path / nombre).write_text("x")
    r = RelayEnHilo(web_dir=tmp_path, **AJUSTES_RAPIDOS)
    try:
        for ruta in ("/juan", "/juan-2", "/ana", "/abc"):                 # exista o no la cuenta
            status, headers, cuerpo = r.pedir("GET", ruta)
            assert status == 200, ruta
            assert headers["Cache-Control"] == "no-cache" and cuerpo == b"<!doctype html><title>pagina</title>"
        reservados = ["/api", "/casa", "/admin", "/entrar", "/asociar"]      # `/web` ya es de los archivos estáticos
        for ruta in ["/Juan", "/a", "/api2/x", "/juan/rock", "/-juan", "/juan-", "/ju_an", *reservados]:
            assert r.pedir("GET", ruta)[0] == 404, ruta
        assert r.pedir("GET", "/web")[0] != 200 and r.pedir("GET", "/web")[2] != cuerpo
        assert r.pedir("GET", "/salud")[2] == b"ok"
        assert r.pedir("GET", "/sw.js")[0] == 200 and r.pedir("GET", "/favicon.ico")[0] == 200
        assert r.pedir("GET", "/")[0] == 200
        assert r.pedir("GET", "/web/index.html")[0] == 200
        assert r.pedir("GET", "/entrar/algo")[0] == 200
        assert r.pedir("GET", "/manifest.webmanifest")[0] == 200
    finally:
        r.cerrar()


def test_aviso_del_estado_normalizado(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    bueno = {"id": 4, "emisora": "Rock", "texto": "no pudo sonar", "hace": 3}
    ws = pc_en_linea(relay, token, aviso=bueno)

    def aviso():
        return _json(relay.pedir("GET", "/api/estado", headers=sesion))["receptor"]["radio"]["aviso"]
    assert aviso() == bueno
    seq = 1
    malos = [{**bueno, "texto": "t" * 201}, {**bueno, "emisora": "e" * 101}, {**bueno, "id": -1}, {**bueno, "hace": -1},
             {**bueno, "id": 1.5}, {**bueno, "id": "4"}, {**bueno, "id": True}, {**bueno, "hace": True},
             {**bueno, "hace": "3"}, {**bueno, "texto": 5}, {"id": 4}, [bueno], "aviso", 7, {}]
    for malo in malos:
        seq += 1
        ws.send(json.dumps(estado(seq=seq, aviso=bueno)))
        assert esperar(lambda: aviso() == bueno)
        seq += 1
        ws.send(json.dumps(estado(seq=seq, aviso=malo)))
        assert esperar(lambda: aviso() is None), malo
    seq += 1
    ws.send(json.dumps(estado(seq=seq, aviso={**bueno, "id": 0, "hace": 0, "de_mas": "x"})))
    assert esperar(lambda: aviso() == {"id": 0, "emisora": "Rock", "texto": "no pudo sonar", "hace": 0})
    seq += 1
    ws.send(json.dumps(estado(seq=seq, aviso=None)))
    assert esperar(lambda: aviso() is None)


def test_el_aviso_envejece_en_el_sitio_y_vence(relay):
    """La PC calcula `hace` al mandar el estado y no vuelve a mandarlo cuando el aviso vence: el sitio lo envejece."""
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    ws = pc_en_linea(relay, token)
    pc = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token))
    receptor = relay.en_loop(lambda: next(r for r in relay.app[RECEPTORES].de_cuenta(pc.cuenta_id) if r.pc.id == pc.id))
    ahora = [5000.0]
    receptor._reloj = lambda: ahora[0]

    def aviso():
        return _json(relay.pedir("GET", "/api/estado", headers=sesion))["receptor"]["radio"]["aviso"]
    ws.send(json.dumps(estado(seq=2, aviso={"id": 4, "emisora": "Rock", "texto": "no pudo sonar", "hace": 3})))
    assert esperar(lambda: aviso() is not None)
    assert aviso() == {"id": 4, "emisora": "Rock", "texto": "no pudo sonar", "hace": 3}
    ahora[0] += 10
    assert aviso()["hace"] == 13 and aviso()["texto"] == "no pudo sonar"
    ahora[0] += 106                                         # 119 s desde que empezó
    assert aviso()["hace"] == 119
    ahora[0] += 1                                           # 120 s: vence
    assert aviso() is None
    ws.send(json.dumps(estado(seq=3, aviso={"id": 5, "emisora": "Rock", "texto": "otra", "hace": 0})))   # uno nuevo
    assert esperar(lambda: aviso() is not None and aviso()["id"] == 5)
