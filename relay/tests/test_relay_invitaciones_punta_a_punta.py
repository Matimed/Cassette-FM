"""De punta a punta, invitaciones: el sitio de verdad (en un hilo) y el `PuenteSitio` real de la PC con un receptor WebRTC
falso. La cuenta invita con control, un cliente sin sesión abre el link y entra, pide solo TURN, su oferta llega marcada
a la PC, la PC informa el invitado, el invitado sintoniza y deja un aviso, el dueño corta y el invitado queda afuera."""
import json

import pytest

from ayudas_relay import CUENTAS, RECEPTORES, entrar, esperar, pc_en_linea, registrar
from cassette_fm.puente_sitio import PuenteSitio
from test_puente_sitio import ReceptorWebRTCFalso
from test_relay_invitaciones_api import (OFERTA, RESPUESTA, TURN_INVITADO, _cookie_invitado, _entrar_invitado, _invitar,
                                         _con_turn)
from test_relay_puente_sitio import EsperaCorta, RadioFalsa, dj_de


class RadioConAvisos(RadioFalsa):
    def __init__(self):
        super().__init__()
        self.avisos = []

    def dejar_aviso(self, emisora, texto):
        self.avisos.append((emisora, texto))


def _json(resultado):
    status, _, cuerpo = resultado
    return status, json.loads(cuerpo)


def test_invitacion_de_punta_a_punta(relay):
    token = registrar(relay, "ana")
    dueno = entrar(relay, token)
    radio, receptor = RadioConAvisos(), ReceptorWebRTCFalso(respuesta=RESPUESTA)
    puente = PuenteSitio(radio, None, relay.url, lambda: token, True, dj_de, espera=EsperaCorta(),
                         intervalo_publicacion=0.1, entre_cadenas=0.3, usuario="ana")
    puente.webrtc = receptor
    puente.iniciar()
    try:
        cuenta_id = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token)).cuenta_id
        assert esperar(lambda: relay.en_loop(lambda: any(
            r.en_linea and r.estado is not None for r in relay.app[RECEPTORES].de_cuenta(cuenta_id))))
        _con_turn(relay)

        # la cuenta invita con control y un cliente sin sesión abre el link
        fila, secreto = _invitar(relay, dueno, nombre="Asado", control=True, duracion="3h")
        status, headers, _ = _entrar_invitado(relay, secreto)
        assert status == 303
        invitado = _cookie_invitado(headers)

        # solo TURN, con la política de relevo
        status, cuerpo = _json(relay.pedir("GET", "/api/webrtc/ice", headers=invitado))
        assert status == 200 and cuerpo == {"iceServers": TURN_INVITADO, "politica": "relay"}

        # la oferta llega marcada al receptor de la PC, y la respuesta vuelve filtrada
        status, cuerpo = _json(relay.pedir("POST", "/api/webrtc", {"sdp": OFERTA}, invitado))
        assert status == 200 and cuerpo["ok"] is True and "typ host" not in cuerpo["sdp"]
        assert len(receptor.recibidos) == 1
        sdp, ice, _ = receptor.recibidos[0]
        assert ice == TURN_INVITADO and "typ host" not in sdp and "typ relay" in sdp
        invitacion, vence_en = receptor.marcas[0]
        assert invitacion == fila["id"] and 10700 <= vence_en <= 10800

        # la PC informa el invitado conectado y el dueño lo ve
        receptor.por_invitacion = {fila["id"]: 1}
        assert esperar(lambda: _json(relay.pedir("GET", "/api/invitaciones", headers=dueno))[1]
                       ["invitaciones"][0]["oyentes"] == 1)

        # el invitado con control sintoniza y la PC deja el aviso para el dueño
        nombre_radio = radio.datos["estaciones"][-1]
        status, cuerpo = _json(relay.pedir("POST", "/api/sintonizar", {"estacion": nombre_radio}, invitado))
        assert (status, cuerpo) == (200, {"ok": True})
        assert ("sintonizar", nombre_radio, False) in radio.ordenes
        assert radio.avisos == [(nombre_radio, f"Asado puso {nombre_radio}")]

        # el dueño corta: la PC recibe el corte y el invitado queda afuera
        assert relay.pedir("DELETE", f"/api/invitaciones/{fila['id']}", headers=dueno)[0] == 200
        assert esperar(lambda: receptor.cortadas == [fila["id"]])
        status, cuerpo = _json(relay.pedir("GET", "/api/estado", headers=invitado))
        assert (status, cuerpo) == (401, {"error": "la invitación terminó"})
        assert _json(relay.pedir("POST", "/api/webrtc", {"sdp": OFERTA}, invitado))[0] == 401
    finally:
        puente.cerrar()


def test_la_pc_recibe_las_vigentes_al_conectar(relay):
    """Una invitación creada con la PC desconectada: al conectar, el sitio manda `invitaciones_vigentes` con ella."""
    token = registrar(relay, "ana")
    dueno = entrar(relay, token)
    ws = pc_en_linea(relay, token)                      # la PC se conectó una vez (por eso se puede invitar) y se fue
    fila, _ = _invitar(relay, dueno)
    ws.close()
    cuenta_id = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token)).cuenta_id
    assert esperar(lambda: not relay.en_loop(lambda: any(r.en_linea for r in relay.app[RECEPTORES].de_cuenta(cuenta_id))))
    receptor = ReceptorWebRTCFalso(respuesta=RESPUESTA)
    puente = PuenteSitio(RadioConAvisos(), None, relay.url, lambda: token, True, dj_de, espera=EsperaCorta(),
                         intervalo_publicacion=0.1, entre_cadenas=0.3, usuario="ana")
    puente.webrtc = receptor
    puente.iniciar()
    try:
        assert esperar(lambda: receptor.conservadas == [{fila["id"]}], timeout=5.0), receptor.conservadas
    finally:
        puente.cerrar()
