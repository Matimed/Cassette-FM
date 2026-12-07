"""Audio directo por WebRTC desde el sitio: `GET /api/webrtc/ice` y `POST /api/webrtc`, que le pasa la oferta de la web a
la PC como una orden más y devuelve su respuesta. El sitio solo es señalización: nunca toca el audio."""
import json
import logging
import threading

import pytest
from ayudas_relay import (AJUSTES_RAPIDOS, CONTADOR_TURN, CUENTAS, TURN, RelayEnHilo, entrar, esperar, estado,
                          pc_en_linea, recibir_tipo, registrar)
from test_relay_api import _asociar, _json, _link_pc

from cassette_relay.emisoras_nuevas import TopePorHora
from cassette_relay.turn import STUN

OFERTA = "v=0\r\no=- 1 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\na=recvonly\r\n"
RESPUESTA = "v=0\r\no=- 3 4 IN IP4 10.0.0.5\r\ns=-\r\nt=0 0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\na=sendonly\r\n"
SERVIDORES = [{"urls": ["stun:stun.cloudflare.com:3478"]},
              {"urls": ["turn:turn.cloudflare.com:3478?transport=udp"], "username": "u", "credential": "c"}]


def _pc(relay, usuario="ana"):
    token = registrar(relay, usuario)
    return token, entrar(relay, token), pc_en_linea(relay, token)


def _responder(ws, **resultado):
    """Un hilo que contesta como la PC la próxima orden `webrtc` (y la guarda en `hilo.recibido`)."""
    def hilo():
        m = recibir_tipo(ws, "webrtc")
        hilo.recibido = m
        ws.send(json.dumps({"tipo": "resultado", "id": m["id"], **(resultado or {"ok": True, "sdp": RESPUESTA})}))
    t = threading.Thread(target=hilo, daemon=True)
    t.start()
    hilo.hilo = t
    return hilo


def _sin_orden(ws, timeout=0.4):
    with pytest.raises(AssertionError):
        recibir_tipo(ws, "webrtc", timeout=timeout)


def _ofrecer(relay, sesion, sdp=OFERTA, ruta="/api/webrtc"):
    return relay.pedir("POST", ruta, {"sdp": sdp}, sesion)


# --- sin sesión ---

def test_sin_sesion_es_401_y_no_llega_nada_a_la_pc(relay):
    token, _, ws = _pc(relay)
    for metodo, ruta, cuerpo in (("GET", "/api/webrtc/ice", None), ("POST", "/api/webrtc", {"sdp": OFERTA})):
        for headers in ({}, {"Authorization": f"Bearer {token}"}, {"Cookie": "sesion=1.2.3.abc"}):
            assert relay.pedir(metodo, ruta, cuerpo, headers)[0] == 401, (ruta, headers)
    _sin_orden(ws)


# --- iceServers ---

def test_ice_sin_turn_es_solo_stun_y_no_se_guarda(relay):
    sesion = entrar(relay, registrar(relay, "ana"))
    status, headers, cuerpo = relay.pedir("GET", "/api/webrtc/ice", headers=sesion)
    assert status == 200 and json.loads(cuerpo) == {"iceServers": [{"urls": [STUN]}], "politica": "all"}
    assert STUN == "stun:stun.cloudflare.com:3478"
    assert headers["Cache-Control"] == "no-store"


def test_ice_con_turn_devuelve_lo_que_arma_turn(relay):
    llamadas = []

    async def falso(cuenta_id):
        llamadas.append(cuenta_id)
        return SERVIDORES
    relay.app[TURN].ice_servers = falso
    sesion = entrar(relay, registrar(relay, "ana"))
    assert _json(relay.pedir("GET", "/api/webrtc/ice", headers=sesion)) == {"iceServers": SERVIDORES, "politica": "all"}
    assert llamadas == [relay.app[CUENTAS].por_usuario("ana").id]     # las credenciales se piden por cuenta


# --- la oferta ---

def test_la_oferta_llega_a_la_pc_con_los_ice_servers_y_vuelve_su_respuesta(relay):
    llamadas = []

    async def falso(cuenta_id):
        llamadas.append(cuenta_id)
        return SERVIDORES
    relay.app[TURN].ice_servers = falso
    token, sesion, ws = _pc(relay)
    hilo = _responder(ws)
    status, _, cuerpo = _ofrecer(relay, sesion)
    assert (status, json.loads(cuerpo)) == (200, {"ok": True, "sdp": RESPUESTA})
    hilo.hilo.join(2)
    assert {k: v for k, v in hilo.recibido.items() if k != "id"} == {
        "tipo": "webrtc", "sdp": OFERTA, "ice_servers": SERVIDORES}
    assert llamadas == [relay.app[CUENTAS].por_usuario("ana").id]


def test_la_pc_dice_que_no_se_puede_y_la_web_recibe_409_con_el_motivo(relay):
    _, sesion, ws = _pc(relay)
    hilo = _responder(ws, ok=False, error="esta PC no tiene WebRTC (falta aiortc)")
    r = _ofrecer(relay, sesion)
    assert (r[0], _json(r)) == (409, {"error": "esta PC no tiene WebRTC (falta aiortc)"})
    hilo.hilo.join(2)


@pytest.mark.parametrize("resultado", [
    {"ok": True},                                           # sin respuesta
    {"ok": True, "sdp": 5},
    {"ok": True, "sdp": ""},
    {"ok": True, "sdp": "no es un sdp"},
    {"ok": True, "sdp": "v=0\r\n" + "a=x\r\n" * 5000},      # de más de 16 KB
])
def test_una_respuesta_rara_de_la_pc_no_llega_a_la_web(relay, resultado):
    _, sesion, ws = _pc(relay)
    hilo = _responder(ws, **resultado)
    r = _ofrecer(relay, sesion)
    assert r[0] == 502 and "sdp" not in _json(r)
    hilo.hilo.join(2)


def test_sin_pc_en_linea_es_503(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    r = _ofrecer(relay, sesion)
    assert (r[0], _json(r)) == (503, {"error": "la radio está fuera de línea"})


def test_si_la_pc_no_contesta_a_tiempo_es_504_con_el_plazo_propio():
    r = RelayEnHilo(**{**AJUSTES_RAPIDOS, "espera_orden": 5.0, "espera_webrtc": 0.4})
    try:
        token = registrar(r, "ana")
        sesion = entrar(r, token)
        ws = pc_en_linea(r, token)
        assert _ofrecer(r, sesion, ruta="/api/webrtc")[0] == 504           # con `espera_orden` (5 s) no volvía antes
        ws.close()
    finally:
        r.cerrar()


def test_el_plazo_por_defecto_es_de_15_segundos(relay):
    assert relay.ajustes.espera_webrtc == 15.0


def test_con_pc_va_a_esa_y_otra_cuenta_no_puede(relay):
    token = registrar(relay, "ana", "escritorio")
    sesion = entrar(relay, token)
    _, _, cuerpo = _asociar(relay, _link_pc(relay, sesion))
    token2 = json.loads(cuerpo)["token"]
    ws1 = pc_en_linea(relay, token)
    ws2 = pc_en_linea(relay, token2)
    pc1 = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token)).id
    hilo = _responder(ws1)
    assert _ofrecer(relay, sesion, ruta=f"/api/webrtc?pc={pc1}")[0] == 200
    hilo.hilo.join(2)
    _sin_orden(ws2)
    otra = entrar(relay, registrar(relay, "beto"))
    assert _ofrecer(relay, otra, ruta=f"/api/webrtc?pc={pc1}")[0] == 404
    assert _ofrecer(relay, otra)[0] == 503
    assert _ofrecer(relay, sesion, ruta="/api/webrtc?pc=x")[0] == 400
    _sin_orden(ws1)


# --- lo que manda la web es dato hostil ---

@pytest.mark.parametrize("cuerpo, status", [
    ({}, 400), ({"sdp": 5}, 400), ({"sdp": None}, 400), ({"sdp": ["v=0"]}, 400), ({"sdp": ""}, 400),
    ({"sdp": "hola"}, 400), ({"sdp": " v=0\r\n"}, 400),
    ({"sdp": "v=0\r\n" + "a" * 16384}, 413),
    ({"sdp": "v=0\r\n" + "ñ" * 8200}, 413),                  # 16 KB en bytes, no en caracteres
])
def test_ofertas_que_no_cumplen_la_forma_no_llegan_a_la_pc(relay, cuerpo, status):
    _, sesion, ws = _pc(relay)
    r = relay.pedir("POST", "/api/webrtc", cuerpo, sesion)
    assert r[0] == status and "error" in _json(r)
    _sin_orden(ws, timeout=0.2)


def test_no_json_y_cuerpos_enormes(relay):
    _, sesion, ws = _pc(relay)
    assert relay.pedir("POST", "/api/webrtc", OFERTA.encode(), {**sesion, "Content-Type": "text/plain"})[0] == 415
    assert relay.pedir("POST", "/api/webrtc", b"{roto", {**sesion, "Content-Type": "application/json"})[0] == 400
    enorme = json.dumps({"sdp": "v=0\r\n", "relleno": "x" * 100_000}).encode()
    assert relay.pedir("POST", "/api/webrtc", enorme, {**sesion, "Content-Type": "application/json"})[0] == 413
    _sin_orden(ws, timeout=0.2)


def test_un_sdp_de_16_kb_justos_pasa(relay):
    _, sesion, ws = _pc(relay)
    sdp = "v=0\r\n" + "a" * (16384 - 5)
    hilo = _responder(ws)
    assert _ofrecer(relay, sesion, sdp=sdp)[0] == 200
    hilo.hilo.join(2)
    assert hilo.recibido["sdp"] == sdp


def test_el_sitio_no_loguea_la_oferta_ni_la_respuesta(relay, caplog):
    _, sesion, ws = _pc(relay)
    secreta = OFERTA + "a=candidate:1 1 UDP 1 203.0.113.77 5000 typ host\r\n"
    hilo = _responder(ws, ok=True, sdp=RESPUESTA + "a=candidate:2 1 UDP 1 198.51.100.9 6000 typ host\r\n")
    assert _ofrecer(relay, sesion, sdp=secreta)[0] == 200
    hilo.hilo.join(2)
    texto = "\n".join(r.getMessage() for r in caplog.records)
    assert "203.0.113.77" not in texto and "198.51.100.9" not in texto


# --- el tope: 10 por minuto y por cuenta ---

def test_diez_por_minuto_y_por_cuenta_y_despues_429(relay):
    token, sesion, ws = _pc(relay)
    parar = threading.Event()

    def contestar_todo():
        while not parar.is_set():
            try:
                m = recibir_tipo(ws, "webrtc", timeout=0.2)
            except AssertionError:
                continue
            ws.send(json.dumps({"tipo": "resultado", "id": m["id"], "ok": True, "sdp": RESPUESTA}))
    hilo = threading.Thread(target=contestar_todo, daemon=True)
    hilo.start()
    try:
        for _ in range(10):
            assert _ofrecer(relay, sesion)[0] == 200
        r = _ofrecer(relay, sesion)
        assert r[0] == 429 and "error" in _json(r)
        # otra cuenta tiene el suyo
        _, sesion_beto, ws_beto = _pc(relay, "beto")
        hilo_beto = _responder(ws_beto)
        assert _ofrecer(relay, sesion_beto)[0] == 200
        hilo_beto.hilo.join(2)
    finally:
        parar.set()
        hilo.join(2)


def test_lo_rechazado_por_forma_o_sin_pc_no_gasta_del_tope(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    for _ in range(15):
        assert relay.pedir("POST", "/api/webrtc", {"sdp": "hola"}, sesion)[0] == 400
        assert _ofrecer(relay, sesion)[0] == 503                       # sin PC en línea
    ws = pc_en_linea(relay, token)
    hilo = _responder(ws)
    assert _ofrecer(relay, sesion)[0] == 200
    hilo.hilo.join(2)


def test_la_ventana_del_tope_se_desliza():
    ahora = [0.0]
    tope = TopePorHora(10, reloj=lambda: ahora[0], ventana=60)
    for _ in range(10):
        assert tope.disponible("ana")
        tope.contar("ana")
    assert not tope.disponible("ana") and tope.disponible("beto")
    ahora[0] = 59.9
    assert not tope.disponible("ana")
    ahora[0] = 60.0
    assert tope.disponible("ana")


# --- lo que anuncia la PC ---

def test_el_estado_trae_si_la_pc_anuncia_webrtc(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    ws = pc_en_linea(relay, token, webrtc=True)
    assert _json(relay.pedir("GET", "/api/estado", headers=sesion))["receptor"]["radio"]["webrtc"] is True
    ws.send(json.dumps(estado(seq=2, webrtc="si")))                    # solo `true` vale
    assert esperar(lambda: _json(relay.pedir("GET", "/api/estado", headers=sesion))["receptor"]["radio"]["webrtc"] is False)
    ws.close()


# --- el contador de TURN del sitio (20wa) ---

def test_estado_trae_el_consumo_de_turn_y_la_pc_lo_informa_por_turn_bytes(relay):
    token, sesion, ws = _pc(relay)
    assert _json(relay.pedir("GET", "/api/estado", headers=sesion))["turn"] == {"usado": 0, "tope": 200_000_000_000}
    ws.send(json.dumps({"tipo": "turn_bytes", "bytes": 5_000_000}))
    ws.send(json.dumps({"tipo": "turn_bytes", "bytes": -1}))                 # inválido: se ignora
    assert esperar(lambda: _json(relay.pedir("GET", "/api/estado", headers=sesion))["turn"]["usado"] == 5_000_000)


def test_al_llegar_al_tope_el_sitio_da_solo_stun_en_la_web_y_en_la_orden():
    relay = RelayEnHilo(cf_turn_key_id="clave", cf_turn_key_secret="secreto-de-cf", cf_turn_tope_gb=1, **AJUSTES_RAPIDOS)
    try:
        token, sesion, ws = _pc(relay)
        relay.app[CONTADOR_TURN].sumar(1_000_000_000)
        assert esperar(lambda: relay.app[CONTADOR_TURN].agotado())
        assert _json(relay.pedir("GET", "/api/webrtc/ice", headers=sesion)) == {"iceServers": [{"urls": [STUN]}], "politica": "all"}
        hilo = _responder(ws)
        assert _ofrecer(relay, sesion)[0] == 200
        hilo.hilo.join(2)
        assert hilo.recibido["ice_servers"] == [{"urls": [STUN]}]
    finally:
        relay.cerrar()
