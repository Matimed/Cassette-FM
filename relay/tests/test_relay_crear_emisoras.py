"""Crear emisoras desde la web contra el sitio de verdad: `GET /api/origenes`, `POST /api/emisoras` y lo que le llega a
la PC que publica. Todo lo que manda el navegador es dato hostil: lo que no cumple la forma no llega a ninguna PC."""
import json
import threading

import pytest
from ayudas_relay import CUENTAS, RECEPTORES, casa, entrar, esperar, pc_en_linea, recibir_tipo, registrar
from test_relay_api import _asociar, _contestar, _json, _link_pc

ID = "4iHcTVQbU4QvIJV5Xao0fs"
CARPETA = "0123456789abcdef"
ORIGENES = {"tipo": "origenes", "carpetas": [{"id": CARPETA, "nombre": "Rock"}],
            "voces": [{"alias": "dora", "idioma": "es"}]}


def _en_loop_receptor(relay, token):
    """El `Receptor` de la PC de `token` (para llamarla dentro del loop del sitio, con `relay.en_loop`)."""
    pc = relay.app[CUENTAS].pc_de_token(token)
    return next(r for r in relay.app[RECEPTORES].de_cuenta(pc.cuenta_id) if r.pc.id == pc.id)


def _receptor(relay, token):
    return relay.en_loop(lambda: _en_loop_receptor(relay, token))


def _origenes_de(relay, token):
    return relay.en_loop(lambda: _en_loop_receptor(relay, token).origenes)


def _sin_recibir(ws, tipo, timeout=0.4):
    with pytest.raises(AssertionError):
        recibir_tipo(ws, tipo, timeout=timeout)


def _publicadora(relay, usuario="ana"):
    """La cuenta con su PC que publica en línea y la sesión de la web."""
    token = registrar(relay, usuario)
    return token, entrar(relay, token), pc_en_linea(relay, token)


# --- sin sesión ---

def test_sin_sesion_es_401_y_no_llega_nada_a_la_pc(relay):
    token, _, ws = _publicadora(relay)
    for metodo, ruta, cuerpo in (("GET", "/api/origenes", None), ("POST", "/api/emisoras", {"nombre": "R", "spotify": ID})):
        for headers in ({}, {"Authorization": f"Bearer {token}"}, {"Cookie": "sesion=1.2.3.abc"}):    # el token de PC no sirve
            assert relay.pedir(metodo, ruta, cuerpo, headers)[0] == 401, (ruta, headers)
    _sin_recibir(ws, "crear_emisora")


# --- origenes ---

def test_origenes_sin_la_pc_que_publica_en_linea_es_503(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    r = relay.pedir("GET", "/api/origenes", headers=sesion)
    assert (r[0], _json(r)) == (503, {"error": "tu PC que publica no está en línea"})
    ws = pc_en_linea(relay, token)
    assert relay.pedir("GET", "/api/origenes", headers=sesion)[0] == 200
    ws.close()
    assert esperar(lambda: relay.pedir("GET", "/api/origenes", headers=sesion)[0] == 503)


def test_origenes_de_la_pc_se_sirven_tal_cual_y_se_olvidan_al_desconectar(relay):
    token, sesion, ws = _publicadora(relay)
    assert _json(relay.pedir("GET", "/api/origenes", headers=sesion)) == {"carpetas": [], "voces": []}   # aún no dijo nada
    ws.send(json.dumps(ORIGENES))
    assert esperar(lambda: _origenes_de(relay, token))
    r = relay.pedir("GET", "/api/origenes", headers=sesion)
    assert _json(r) == {"carpetas": ORIGENES["carpetas"], "voces": ORIGENES["voces"]}
    assert r[1]["Cache-Control"] == "no-store"
    ws.close()
    assert esperar(lambda: _origenes_de(relay, token) is None)


def test_origenes_mal_formados_se_descartan_enteros_y_queda_lo_anterior(relay):
    token, sesion, ws = _publicadora(relay)
    ws.send(json.dumps(ORIGENES))
    assert esperar(lambda: _origenes_de(relay, token))
    for malo in ({**ORIGENES, "carpetas": [{"id": CARPETA, "nombre": "R", "ruta": "/home/x"}]},
                 {**ORIGENES, "carpetas": [{"id": "zz", "nombre": "R"}]},
                 {**ORIGENES, "voces": [{"alias": "a\nb", "idioma": "es"}]},
                 {**ORIGENES, "carpetas": [{"id": f"{i:016x}", "nombre": "R"} for i in range(301)]},
                 {"tipo": "origenes"}):
        ws.send(json.dumps(malo))
    ws.send(json.dumps({"tipo": "estado", "seq": 9, "encendida": True, "estacion": "A", "pista": "listo",
                        "fuente": "local", "segundo": 1, "estaciones": ["A"], "iconos": {}, "oyentes": 0}))
    assert esperar(lambda: _receptor(relay, token).estado.get("pista") == "listo")     # ya procesó lo anterior
    assert _json(relay.pedir("GET", "/api/origenes", headers=sesion))["carpetas"] == ORIGENES["carpetas"]


def test_origenes_de_una_pc_que_no_publica_se_ignoran(relay):
    token = registrar(relay, "ana", "escritorio")
    sesion = entrar(relay, token)
    _, _, cuerpo = _asociar(relay, _link_pc(relay, sesion))
    notebook = json.loads(cuerpo)["token"]
    ws = pc_en_linea(relay, notebook)
    ws.send(json.dumps(ORIGENES))
    ws.send(json.dumps({"tipo": "estado", "seq": 9, "encendida": True, "estacion": "A", "pista": "listo", "fuente": "local",
                        "segundo": 1, "estaciones": ["A"], "iconos": {}, "oyentes": 0}))
    assert esperar(lambda: _receptor(relay, notebook).estado.get("pista") == "listo")
    assert _origenes_de(relay, notebook) is None
    pc_en_linea(relay, token)                              # la que publica
    assert _json(relay.pedir("GET", "/api/origenes", headers=sesion)) == {"carpetas": [], "voces": []}


def test_origenes_es_de_la_pc_que_publica_de_la_cuenta_y_no_de_otra_cuenta(relay):
    token_ana, _, ws_ana = _publicadora(relay, "ana")
    token_beto, sesion_beto, _ = _publicadora(relay, "beto")
    ws_ana.send(json.dumps(ORIGENES))
    assert esperar(lambda: _origenes_de(relay, token_ana))
    assert _json(relay.pedir("GET", "/api/origenes", headers=sesion_beto)) == {"carpetas": [], "voces": []}


# --- crear ---

def test_crear_de_una_playlist_manda_solo_el_id_a_la_pc_que_publica(relay):
    token, sesion, ws = _publicadora(relay)
    hilo = _contestar(ws, "crear_emisora")
    link = f"https://open.spotify.com/playlist/{ID}?si=abc123"
    r = relay.pedir("POST", "/api/emisoras", {"nombre": "  Synth  ", "spotify": link}, sesion)
    assert (r[0], _json(r)) == (200, {"ok": True})
    hilo.hilo.join(2)
    recibido = hilo.recibido
    assert {k: v for k, v in recibido.items() if k != "id"} == {"tipo": "crear_emisora", "nombre": "Synth", "spotify": ID}
    assert "open.spotify" not in json.dumps(recibido) and "abc123" not in json.dumps(recibido)


@pytest.mark.parametrize("texto", [ID, f"spotify:playlist:{ID}", f"https://open.spotify.com/intl-es/playlist/{ID}"])
def test_crear_acepta_link_uri_o_id_y_manda_siempre_el_id(relay, texto):
    token, sesion, ws = _publicadora(relay)
    hilo = _contestar(ws, "crear_emisora")
    assert relay.pedir("POST", "/api/emisoras", {"nombre": "S", "spotify": texto}, sesion)[0] == 200
    hilo.hilo.join(2)
    assert hilo.recibido["spotify"] == ID


def test_crear_de_una_carpeta_con_voz_e_idioma(relay):
    token, sesion, ws = _publicadora(relay)
    hilo = _contestar(ws, "crear_emisora")
    cuerpo = {"nombre": "Rock", "carpeta": CARPETA, "voz": "dora", "idioma": "es"}
    assert relay.pedir("POST", "/api/emisoras", cuerpo, sesion)[0] == 200
    hilo.hilo.join(2)
    assert {k: v for k, v in hilo.recibido.items() if k not in ("id", "tipo")} == cuerpo


def test_si_la_pc_rechaza_el_sitio_devuelve_su_texto(relay):
    token, sesion, ws = _publicadora(relay)
    hilo = _contestar(ws, "crear_emisora", ok=False, error="esa carpeta ya no está disponible")
    r = relay.pedir("POST", "/api/emisoras", {"nombre": "Rock", "carpeta": CARPETA}, sesion)
    assert (r[0], _json(r)) == (409, {"error": "esa carpeta ya no está disponible"})
    hilo.hilo.join(2)


def test_crear_sin_la_pc_que_publica_es_503(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    r = relay.pedir("POST", "/api/emisoras", {"nombre": "Rock", "spotify": ID}, sesion)
    assert (r[0], _json(r)) == (503, {"error": "tu PC que publica no está en línea"})


def test_va_a_la_pc_que_publica_y_no_al_receptor_elegido(relay):
    token = registrar(relay, "ana", "escritorio")
    sesion = entrar(relay, token)
    _, _, cuerpo = _asociar(relay, _link_pc(relay, sesion))
    notebook = json.loads(cuerpo)["token"]
    ws_pc = pc_en_linea(relay, token)
    ws_nb = pc_en_linea(relay, notebook)                    # la última en conectarse: la elegida para sintonizar y demás
    assert relay.en_loop(lambda: relay.app[RECEPTORES].elegido(_en_loop_receptor(relay, token).pc.cuenta_id).pc.nombre) \
        == "notebook"
    hilo = _contestar(ws_pc, "crear_emisora")
    assert relay.pedir("POST", "/api/emisoras", {"nombre": "Rock", "spotify": ID}, sesion)[0] == 200
    hilo.hilo.join(2)
    assert hilo.recibido["nombre"] == "Rock"
    _sin_recibir(ws_nb, "crear_emisora")
    # aunque el navegador pida `?pc=` de la notebook, la orden sigue yendo a la que publica
    hilo = _contestar(ws_pc, "crear_emisora")
    assert relay.pedir("POST", f"/api/emisoras?pc={_receptor(relay, notebook).pc.id}", {"nombre": "Otra", "spotify": ID},
                       sesion)[0] == 200
    hilo.hilo.join(2)
    _sin_recibir(ws_nb, "crear_emisora")


def test_otra_cuenta_no_puede_crear_en_la_pc_de_ana(relay):
    _, _, ws_ana = _publicadora(relay, "ana")
    token_beto = registrar(relay, "beto")
    sesion_beto = entrar(relay, token_beto)
    # beto sin su PC en línea: 503 y a ana no le llega nada
    assert relay.pedir("POST", "/api/emisoras", {"nombre": "Rock", "spotify": ID}, sesion_beto)[0] == 503
    ws_beto = pc_en_linea(relay, token_beto)
    hilo = _contestar(ws_beto, "crear_emisora")
    assert relay.pedir("POST", "/api/emisoras", {"nombre": "Rock", "spotify": ID}, sesion_beto)[0] == 200
    hilo.hilo.join(2)
    _sin_recibir(ws_ana, "crear_emisora")


BODIES_MALOS = [
    ({"nombre": "../x", "spotify": ID}, "nombre"), ({"nombre": "a/b", "spotify": ID}, "nombre"),
    ({"nombre": "a\\b", "spotify": ID}, "nombre"), ({"nombre": ".oculta", "spotify": ID}, "nombre"),
    ({"nombre": "-opcion", "spotify": ID}, "nombre"), ({"nombre": "$(reboot)", "spotify": ID}, "nombre"),
    ({"nombre": "`id`", "spotify": ID}, "nombre"), ({"nombre": ";rm -rf ~", "spotify": ID}, "nombre"),
    ({"nombre": "a\u0000b", "spotify": ID}, "nombre"), ({"nombre": "a\nb", "spotify": ID}, "nombre"),
    ({"nombre": "‮", "spotify": ID}, "nombre"), ({"nombre": "​", "spotify": ID}, "nombre"),
    ({"nombre": "x" * 61, "spotify": ID}, "nombre"), ({"nombre": "", "spotify": ID}, "nombre"),
    ({"nombre": "   ", "spotify": ID}, "nombre"), ({"nombre": 123, "spotify": ID}, "nombre"),
    ({"nombre": True, "spotify": ID}, "nombre"), ({"nombre": ["a"], "spotify": ID}, "nombre"),
    ({"spotify": ID}, "nombre"),
    ({"nombre": "R", "spotify": ID[:21]}, "playlist"), ({"nombre": "R", "spotify": ID + "x"}, "playlist"),
    ({"nombre": "R", "spotify": f"https://evil.example/playlist/{ID}"}, "playlist"), ({"nombre": "R", "spotify": 5}, "playlist"),
    ({"nombre": "R", "spotify": ["a"]}, "playlist"),
    ({"nombre": "R", "carpeta": "/etc"}, "carpeta"), ({"nombre": "R", "carpeta": "../etc"}, "carpeta"),
    ({"nombre": "R", "carpeta": CARPETA[:15]}, "carpeta"), ({"nombre": "R", "carpeta": CARPETA + "\n"}, "carpeta"),
    ({"nombre": "R", "carpeta": CARPETA.upper()}, "carpeta"), ({"nombre": "R", "carpeta": None}, "carpeta"),
    ({"nombre": "R", "spotify": ID, "carpeta": CARPETA}, "origen"), ({"nombre": "R"}, "origen"),
    ({"nombre": "R", "spotify": ID, "icono": "/etc/passwd"}, "campos"), ({"nombre": "R", "spotify": ID, "ruta": "/"}, "campos"),
    ({"nombre": "R", "carpeta": CARPETA, "voz": "a\nb"}, "voz"), ({"nombre": "R", "carpeta": CARPETA, "voz": 3}, "voz"),
    ({"nombre": "R", "carpeta": CARPETA, "idioma": "fr"}, "idioma"),
]


@pytest.mark.parametrize("cuerpo,que", BODIES_MALOS, ids=[f"{q}-{i}" for i, (_, q) in enumerate(BODIES_MALOS)])
def test_lo_que_no_cumple_la_forma_es_400_y_no_llega_a_la_pc(relay, cuerpo, que):
    token, sesion, ws = _publicadora(relay)
    r = relay.pedir("POST", "/api/emisoras", cuerpo, sesion)
    assert r[0] == 400 and "error" in _json(r)
    _sin_recibir(ws, "crear_emisora", timeout=0.2)


@pytest.mark.parametrize("crudo,status", [(b"", 400), (b"{roto", 400), (b"[]", 400), (b'"x"', 400), (b"x" * 5000, 413)])
def test_cuerpos_que_no_son_un_objeto_json_chico(relay, crudo, status):
    token, sesion, ws = _publicadora(relay)
    r = relay.pedir("POST", "/api/emisoras", crudo, {**sesion, "Content-Type": "application/json"})
    assert r[0] == status
    _sin_recibir(ws, "crear_emisora", timeout=0.2)


def test_sin_content_type_json_es_415(relay):
    token, sesion, ws = _publicadora(relay)
    r = relay.pedir("POST", "/api/emisoras", b'{"nombre": "R", "spotify": "' + ID.encode() + b'"}',
                    {**sesion, "Content-Type": "text/plain"})
    assert r[0] == 415
    _sin_recibir(ws, "crear_emisora", timeout=0.2)


def test_diez_por_hora_y_por_cuenta_y_despues_429(relay):
    token, sesion, ws = _publicadora(relay)
    parar = threading.Event()

    def contestar_todo():
        while not parar.is_set():
            try:
                m = recibir_tipo(ws, "crear_emisora", timeout=0.2)
            except AssertionError:
                continue
            ws.send(json.dumps({"tipo": "resultado", "id": m["id"], "ok": True}))
    hilo = threading.Thread(target=contestar_todo, daemon=True)
    hilo.start()
    try:
        for i in range(10):
            assert relay.pedir("POST", "/api/emisoras", {"nombre": f"E{i}", "spotify": ID}, sesion)[0] == 200
        r = relay.pedir("POST", "/api/emisoras", {"nombre": "Once", "spotify": ID}, sesion)
        assert r[0] == 429 and "error" in _json(r)
        # los rechazados por forma no gastan del tope, y otra cuenta tiene el suyo
        token_beto, sesion_beto, ws_beto = _publicadora(relay, "beto")
        hilo_beto = _contestar(ws_beto, "crear_emisora")
        assert relay.pedir("POST", "/api/emisoras", {"nombre": "Rock", "spotify": ID}, sesion_beto)[0] == 200
        hilo_beto.hilo.join(2)
    finally:
        parar.set()
        hilo.join(2)


def test_un_pedido_rechazado_por_forma_no_gasta_del_tope(relay):
    token, sesion, ws = _publicadora(relay)
    for _ in range(30):
        assert relay.pedir("POST", "/api/emisoras", {"nombre": "../x", "spotify": ID}, sesion)[0] == 400
    hilo = _contestar(ws, "crear_emisora")
    assert relay.pedir("POST", "/api/emisoras", {"nombre": "Rock", "spotify": ID}, sesion)[0] == 200
    hilo.hilo.join(2)


def test_el_sitio_no_loguea_lo_que_manda_el_navegador_mas_que_el_nombre_validado(relay, caplog):
    token, sesion, ws = _publicadora(relay)
    veneno = "VENENO-" + "z" * 10
    relay.pedir("POST", "/api/emisoras", {"nombre": veneno + "$", "spotify": veneno, "voz": veneno}, sesion)
    relay.pedir("POST", "/api/emisoras", {"nombre": "R", "carpeta": veneno}, sesion)
    assert "VENENO" not in caplog.text


# --- el resultado le llega a la web ---

def test_el_aviso_de_la_pc_que_publica_llega_aunque_la_web_muestre_otra_pc(relay):
    token = registrar(relay, "ana", "escritorio")
    sesion = entrar(relay, token)
    _, _, cuerpo = _asociar(relay, _link_pc(relay, sesion))
    notebook = json.loads(cuerpo)["token"]
    aviso = {"id": 7, "emisora": "Rock", "texto": "creada desde la web", "hace": 0}
    ws_pc = pc_en_linea(relay, token, aviso=aviso)
    pc_en_linea(relay, notebook)                               # la web muestra a la notebook (la última en conectarse)
    e = _json(relay.pedir("GET", "/api/estado", headers=sesion))
    assert e["receptor"]["nombre"] == "notebook"
    assert e["aviso_publicadora"]["aviso"]["texto"] == "creada desde la web" and e["aviso_publicadora"]["aviso"]["id"] == 7
    assert e["aviso_publicadora"]["pc"] == _receptor(relay, token).pc.id
    ws_pc.close()


def test_si_la_web_muestra_a_la_que_publica_el_aviso_va_en_su_radio_y_no_se_repite(relay):
    token, sesion, ws = _publicadora(relay)
    ws.send(json.dumps({"tipo": "estado", "seq": 5, "encendida": True, "estacion": "A", "pista": "t", "fuente": "local",
                        "segundo": 1, "estaciones": ["A"], "iconos": {}, "oyentes": 0,
                        "aviso": {"id": 8, "emisora": "Rock", "texto": "creada desde la web", "hace": 0}}))
    assert esperar(lambda: _json(relay.pedir("GET", "/api/estado", headers=sesion))["receptor"]["radio"]["aviso"])
    e = _json(relay.pedir("GET", "/api/estado", headers=sesion))
    assert e["receptor"]["radio"]["aviso"]["texto"] == "creada desde la web" and e["aviso_publicadora"] is None
