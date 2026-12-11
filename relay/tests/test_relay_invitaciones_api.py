"""Invitaciones por la API del sitio: el dueño las crea, lista y corta; el invitado entra con el link y tiene su propia
cookie (con lo que puede y no puede hacer)."""
import json
import threading
import urllib.parse

import pytest
from ayudas_relay import (CUENTAS, RECEPTORES, TURN, abrir_link, bearer, entrar, esperar, estado, pc_en_linea, recibir_tipo,
                          registrar)
from test_relay_api import _asociar, _contestar, _json, _link_pc

from cassette_relay.app import INVITACIONES

FORMULARIO = {"Content-Type": "application/x-www-form-urlencoded"}


def _dueno(relay, usuario="ana"):
    token = registrar(relay, usuario)
    return token, entrar(relay, token), pc_en_linea(relay, token)


def _invitar(relay, sesion, nombre="Asado del sábado", control=False, duracion="6h", **extra):
    status, _, cuerpo = relay.pedir("POST", "/api/invitaciones",
                                    {"nombre": nombre, "control": control, "duracion": duracion, **extra}, sesion)
    assert status == 201, cuerpo
    respuesta = json.loads(cuerpo)
    return respuesta["invitacion"], respuesta["link"].rsplit("/invitado/", 1)[1]


def _entrar_invitado(relay, secreto, headers=None):
    """Lo que hace el navegador del invitado: la página del link y su botón (`POST /invitado`)."""
    cuerpo = urllib.parse.urlencode({"secreto": secreto}).encode()
    return relay.pedir("POST", "/invitado", cuerpo, {**FORMULARIO, **(headers or {})})


def _cookie_invitado(headers) -> dict:
    cookie = headers.get("Set-Cookie", "")
    assert cookie.startswith("invitado="), cookie
    return {"Cookie": cookie.split(";", 1)[0]}


# --- el dueño ---

def test_crear_listar_y_cortar(relay):
    _, sesion, _ = _dueno(relay)
    status, _, cuerpo = relay.pedir("POST", "/api/invitaciones",
                                    {"nombre": "Asado del sábado", "control": True, "duracion": "6h"}, sesion)
    assert status == 201
    creada = json.loads(cuerpo)
    assert creada["link"].startswith(f"http://127.0.0.1:{relay.puerto}/invitado/")
    assert len(creada["link"].rsplit("/invitado/", 1)[1]) > 20
    fila = creada["invitacion"]
    assert fila["nombre"] == "Asado del sábado" and fila["control"] is True

    lista = _json(relay.pedir("GET", "/api/invitaciones", headers=sesion))["invitaciones"]
    assert len(lista) == 1
    assert lista[0]["id"] == fila["id"] and lista[0]["nombre"] == "Asado del sábado" and lista[0]["control"] is True
    assert 21500 < lista[0]["vence_en"] <= 21600
    assert lista[0]["en_linea"] is True and lista[0]["oyentes"] == 0 and lista[0]["pc_nombre"] == "pc"

    assert relay.pedir("DELETE", f"/api/invitaciones/{fila['id']}", headers=sesion)[0] == 200
    assert _json(relay.pedir("GET", "/api/invitaciones", headers=sesion)) == {"invitaciones": []}
    assert relay.pedir("DELETE", f"/api/invitaciones/{fila['id']}", headers=sesion)[0] == 404


def test_la_mas_larga_vence_a_las_48_h(relay):
    """No hay invitaciones sin límite: las credenciales de TURN duran 48 h, y la invitación más larga también."""
    _, sesion, _ = _dueno(relay)
    _invitar(relay, sesion, duracion="48h")
    lista = _json(relay.pedir("GET", "/api/invitaciones", headers=sesion))["invitaciones"]
    assert 48 * 3600 - 60 < lista[0]["vence_en"] <= 48 * 3600
    assert relay.pedir("POST", "/api/invitaciones", {"nombre": "x", "control": False, "duracion": "sin_limite"},
                       sesion)[0] == 400


def test_crear_rechaza_lo_que_no_sirve(relay):
    _, sesion, _ = _dueno(relay)
    for cuerpo in ({"nombre": "x", "control": False, "duracion": "1h"}, {"nombre": "", "control": False, "duracion": "3h"},
                   {"nombre": "x", "control": "si", "duracion": "3h"}, {"nombre": "x", "control": "false", "duracion": "3h"}, {"nombre": 5, "control": False, "duracion": "3h"},
                   {"nombre": "x", "control": False, "duracion": "3h", "pc": "uno"},
                   {"nombre": "x", "control": False, "duracion": "3h", "pc": True}):
        assert relay.pedir("POST", "/api/invitaciones", cuerpo, sesion)[0] == 400, cuerpo
    assert relay.pedir("POST", "/api/invitaciones", {"nombre": "x", "control": False, "duracion": "3h", "pc": 9999},
                       sesion)[0] == 404


def test_sin_pc_conocida_es_409(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    relay.pedir("DELETE", f"/api/pcs/{_pc_id(relay, 'ana')}", headers=sesion)      # sin PCs no hay a quién prestar
    status, _, _ = relay.pedir("POST", "/api/invitaciones", {"nombre": "x", "control": False, "duracion": "3h"}, sesion)
    assert status == 409


def _pc_id(relay, usuario):
    return relay.en_loop(lambda: relay.app[CUENTAS].pcs_de(relay.app[CUENTAS].por_usuario(usuario).id)[0].id)


def test_sin_sesion_no_hay_api_de_invitaciones(relay):
    for metodo, ruta, cuerpo in (("POST", "/api/invitaciones", {"nombre": "x", "control": False, "duracion": "3h"}),
                                 ("GET", "/api/invitaciones", None), ("DELETE", "/api/invitaciones/1", None)):
        assert relay.pedir(metodo, ruta, cuerpo)[0] == 401


def test_la_lista_es_solo_de_la_cuenta(relay):
    _, sesion_ana, _ = _dueno(relay, "ana")
    _, sesion_beto, _ = _dueno(relay, "beto")
    fila, _ = _invitar(relay, sesion_ana)
    assert _json(relay.pedir("GET", "/api/invitaciones", headers=sesion_beto)) == {"invitaciones": []}
    assert relay.pedir("DELETE", f"/api/invitaciones/{fila['id']}", headers=sesion_beto)[0] == 404
    assert len(_json(relay.pedir("GET", "/api/invitaciones", headers=sesion_ana))["invitaciones"]) == 1


def test_pc_de_otra_cuenta_es_404(relay):
    _, sesion_ana, _ = _dueno(relay, "ana")
    _dueno(relay, "beto")
    status, _, _ = relay.pedir("POST", "/api/invitaciones", {"nombre": "x", "control": False, "duracion": "3h",
                                                            "pc": _pc_id(relay, "beto")}, sesion_ana)
    assert status == 404


# --- el invitado entra ---

def test_entrar_como_invitado_pone_la_cookie(relay):
    _, sesion, _ = _dueno(relay)
    _, secreto = _invitar(relay, sesion)
    status, headers, cuerpo = relay.pedir("GET", f"/invitado/{secreto}")
    assert status == 200 and "Te invitaron a escuchar una radio de cassette-fm." in cuerpo.decode()
    assert "Content-Security-Policy" in headers and headers["Cache-Control"] == "no-store"
    assert all(secreto not in valor for valor in headers.values())          # el secreto no sale en ningún encabezado
    status, headers, _ = _entrar_invitado(relay, secreto)
    assert status == 303 and headers["Location"] == "/"
    cookie = headers["Set-Cookie"]
    assert cookie.startswith("invitado=") and "HttpOnly" in cookie and "SameSite=Lax" in cookie
    assert "Max-Age=216" in cookie or "Max-Age=215" in cookie                # lo que le queda a la invitación (6 h)
    assert secreto not in cookie


def test_la_pagina_del_link_no_valida_ni_gasta(relay):
    _, sesion, _ = _dueno(relay)
    _, secreto = _invitar(relay, sesion)
    for _ in range(8):                          # la vista previa de un chat abre el link varias veces
        assert relay.pedir("GET", f"/invitado/{secreto}")[0] == 200
    assert relay.pedir("GET", "/invitado/inventado")[0] == 200
    assert _entrar_invitado(relay, secreto)[1]["Location"] == "/"
    assert _entrar_invitado(relay, secreto)[1]["Location"] == "/"          # el link no se gasta


def test_la_cookie_dura_lo_que_la_invitacion(relay):
    _, sesion, _ = _dueno(relay)
    _, secreto = _invitar(relay, sesion, duracion="48h")
    assert f"Max-Age={48 * 3600}" in _entrar_invitado(relay, secreto)[1]["Set-Cookie"]


def test_link_vencido_o_inventado(relay):
    _, sesion, _ = _dueno(relay)
    fila, secreto = _invitar(relay, sesion)
    status, headers, _ = _entrar_invitado(relay, "inventado")
    assert status == 303 and headers["Location"] == "/?invitacion=vencida" and "Set-Cookie" not in headers
    relay.pedir("DELETE", f"/api/invitaciones/{fila['id']}", headers=sesion)
    assert _entrar_invitado(relay, secreto)[1]["Location"] == "/?invitacion=vencida"
    assert _entrar_invitado(relay, secreto, {"Origin": "https://otro.example"})[0] == 403
    cuerpo = urllib.parse.urlencode({"secreto": secreto}).encode()
    assert relay.pedir("POST", "/invitado", cuerpo, {"Content-Type": "application/json"})[0] == 415


def test_secretos_al_azar_bloquean(relay):
    """Review Focus 5."""
    _, sesion, _ = _dueno(relay)
    _, secreto = _invitar(relay, sesion)
    for i in range(5):
        assert _entrar_invitado(relay, f"mal-{i}")[1]["Location"] == "/?invitacion=vencida"
    status, headers, _ = _entrar_invitado(relay, secreto)               # bloqueado: ni el bueno entra
    assert status == 303 and headers["Location"] == "/?invitacion=bloqueado" and "Set-Cookie" not in headers


def test_el_dueno_con_sesion_no_pasa_a_invitado(relay):
    """Review Focus 1."""
    _, sesion, _ = _dueno(relay)
    _, secreto = _invitar(relay, sesion)
    status, headers, _ = _entrar_invitado(relay, secreto, sesion)
    assert status == 303 and headers["Location"] == "/" and "Set-Cookie" not in headers
    # ni siquiera cuenta como intento con un secreto que no sirve
    for i in range(6):
        assert _entrar_invitado(relay, f"mal-{i}", sesion)[1]["Location"] == "/"
    assert relay.pedir("GET", "/api/estado", headers=sesion)[0] == 200


def test_cortar_revoca_el_turn(relay):
    revocadas = []

    async def falso(invitacion_id):
        revocadas.append(invitacion_id)
    relay.app[TURN].revocar_invitacion = falso
    _, sesion, _ = _dueno(relay)
    fila, _ = _invitar(relay, sesion)
    assert relay.pedir("DELETE", f"/api/invitaciones/{fila['id']}", headers=sesion)[0] == 200
    assert esperar(lambda: revocadas == [fila["id"]])


def test_desasociar_la_pc_revoca_el_turn(relay):
    revocadas = []

    async def falso(invitacion_id):
        revocadas.append(invitacion_id)
    relay.app[TURN].revocar_invitacion = falso
    _, sesion, _ = _dueno(relay)
    fila, _ = _invitar(relay, sesion)
    assert relay.pedir("DELETE", f"/api/pcs/{_pc_id(relay, 'ana')}", headers=sesion)[0] == 204
    assert esperar(lambda: revocadas == [fila["id"]])


def test_el_usuario_invitado_esta_reservado(relay):
    status, _, _ = relay.pedir("POST", "/api/registro", {"codigo": "codigo-del-grupo", "usuario": "invitado",
                                                         "nombre": "X", "pc": "pc"})
    assert status == 400


# --- qué puede hacer un invitado ---

def _invitado(relay, sesion, control=False, **extra):
    """Crea una invitación y entra con ella: devuelve (fila, la cookie del invitado)."""
    fila, secreto = _invitar(relay, sesion, control=control, **extra)
    status, headers, _ = _entrar_invitado(relay, secreto)
    assert status == 303
    return fila, _cookie_invitado(headers)


def test_invitado_sin_control_solo_escucha(relay):
    _, sesion, ws = _dueno(relay)
    _, invitado = _invitado(relay, sesion, control=False)
    status, _, cuerpo = relay.pedir("GET", "/api/estado", headers=invitado)
    assert status == 200
    estado = json.loads(cuerpo)
    assert estado["invitado"]["control"] is False and estado["invitado"]["nombre"] == "Asado del sábado"
    assert estado["invitado"]["dueno"] == "Ana" and estado["invitado"]["usuario"] == "ana"
    assert 21500 < estado["invitado"]["vence_en"] <= 21600
    assert estado["receptor"]["en_linea"] is True and estado["receptor"]["radio"]["estacion"] == "A"
    for clave in ("receptores", "trafico", "turn", "piezas", "aviso_publicadora", "calidades", "usuario"):
        assert clave not in estado, clave
    # sin control no hay dial: los nombres de las emisoras de la PC (también las que no publica) no son suyos
    assert "estaciones" not in estado["receptor"]["radio"] and "iconos" not in estado["receptor"]["radio"]
    prohibidas = (("POST", "/api/sintonizar", {"estacion": "B"}), ("GET", "/api/cadenas", None),
                  ("GET", "/api/escuchar", None), ("POST", "/api/invitaciones", {"nombre": "x", "control": True,
                                                                                  "duracion": "3h"}),
                  ("GET", "/api/invitaciones", None), ("DELETE", "/api/invitaciones/1", None),
                  ("POST", "/api/links/pc", {}), ("GET", "/api/presencia", None), ("POST", "/api/siguiente", {}),
                  ("POST", "/api/anterior", {}), ("POST", "/api/saltar", {}), ("POST", "/api/emisoras", {}),
                  ("GET", "/api/origenes", None), ("POST", "/api/salir", None), ("DELETE", "/api/pcs/1", None))
    for metodo, ruta, cuerpo in prohibidas:
        status, _, datos = relay.pedir(metodo, ruta, cuerpo, invitado)
        assert status == 403, (metodo, ruta)
        assert json.loads(datos) == {"error": "una invitación no permite esto"}
    with pytest.raises(AssertionError):
        recibir_tipo(ws, "sintonizar", timeout=0.3)               # nada llegó a la PC


def test_invitado_con_control_ve_las_cadenas_pero_nada_mas(relay):
    _, sesion, _ = _dueno(relay)
    _, invitado = _invitado(relay, sesion, control=True)
    assert _json(relay.pedir("GET", "/api/estado", headers=invitado))["receptor"]["radio"]["estaciones"]     # con dial
    assert relay.pedir("GET", "/api/cadenas", headers=invitado)[0] == 200
    for metodo, ruta in (("GET", "/api/escuchar"), ("GET", "/api/presencia"), ("GET", "/api/invitaciones"),
                         ("POST", "/api/links/pc"), ("POST", "/api/emisoras"), ("GET", "/api/origenes"),
                         ("POST", "/api/salir"), ("DELETE", "/api/pcs/1"), ("DELETE", "/api/invitaciones/1")):
        assert relay.pedir(metodo, ruta, {} if metodo == "POST" else None, invitado)[0] == 403, ruta


def test_las_variantes_de_ruta_y_metodo_no_abren_nada_fuera_de_la_lista(relay):
    """Mayúsculas, barra final, `//`, `..`, `%2F`, métodos raros: con la cookie de invitado (con control) nada llega a un
    manejador que no sea de su lista."""
    _, sesion, ws = _dueno(relay)
    _, invitado = _invitado(relay, sesion, control=True)
    rutas = ("/api/invitaciones", "/api/invitaciones/", "/api/INVITACIONES", "/API/invitaciones", "/api//invitaciones",
             "/api/%69nvitaciones", "/api/./invitaciones", "/api/x/../invitaciones", "/api/invitaciones%2F1",
             "/api/links/pc", "/api/links%2Fpc", "/api/presencia", "/api/estado/", "/api/estado/.", "/api/sintonizar/",
             "/api/escuchar", "/api/Cadenas", "/api/cadenas/", "/api/webrtc/ice/", "/api/webrtc/", "/admin/cuentas",
             "/admin/cuentas/", "/ADMIN/cuentas", "/casa/cuenta", "/casa/link-web", "/casa/control",
             "/api%2Finvitaciones", "/api/icono/../invitaciones", "/api/pcs/1", "/api/emisoras", "/api/origenes")
    for ruta in rutas:
        for metodo in ("GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
            status, _, datos = relay.pedir(metodo, ruta, {} if metodo in ("POST", "PUT", "PATCH", "DELETE") else None,
                                           invitado)
            assert status in (401, 403, 404, 405), (metodo, ruta, status, datos[:80])
    for metodo, ruta in (("OPTIONS", "/api/estado"), ("PUT", "/api/estado"), ("HEAD", "/api/webrtc"),
                         ("HEAD", "/api/sintonizar"), ("HEAD", "/api/icono/ana/Rock"), ("GET", "/api/webrtc")):
        assert relay.pedir(metodo, ruta, None, invitado)[0] in (403, 405), (metodo, ruta)
    assert relay.pedir("GET", "/api/%65stado", headers=invitado)[0] == 200       # el mismo `/api/estado`, decodificado
    with pytest.raises(AssertionError):
        recibir_tipo(ws, "sintonizar", timeout=0.3)


def test_invitado_con_control_cambia_de_emisora(relay):
    _, sesion, ws = _dueno(relay)
    _, invitado = _invitado(relay, sesion, control=True, nombre="Asado del sábado")
    for ruta, cuerpo, tipo in (("/api/sintonizar", {"estacion": "B"}, "sintonizar"), ("/api/siguiente", {}, "siguiente"),
                               ("/api/anterior", {}, "anterior"), ("/api/saltar", {}, "saltar")):
        hilo = _contestar(ws, tipo)
        status, _, datos = relay.pedir("POST", ruta, cuerpo, invitado)
        assert status == 200, (ruta, datos)
        hilo.hilo.join(3)
        if tipo == "sintonizar":
            assert hilo.recibido["usuario"] == "ana" and hilo.recibido["estacion"] == "B"
            assert hilo.recibido["invitacion"] == "Asado del sábado"
        else:
            assert "invitacion" not in hilo.recibido
    assert relay.pedir("GET", "/api/cadenas", headers=invitado)[0] == 200


def test_el_dueno_al_sintonizar_no_lleva_invitacion(relay):
    _, sesion, ws = _dueno(relay)
    hilo = _contestar(ws, "sintonizar")
    assert relay.pedir("POST", "/api/sintonizar", {"estacion": "B"}, sesion)[0] == 200
    hilo.hilo.join(3)
    assert "invitacion" not in hilo.recibido


def test_invitado_ignora_pc_pedida(relay):
    """Review Focus 2."""
    token, sesion, ws = _dueno(relay)
    fila, invitado = _invitado(relay, sesion, control=True)
    _, _, cuerpo = _asociar(relay, _link_pc(relay, sesion))
    token2 = json.loads(cuerpo)["token"]
    ws2 = pc_en_linea(relay, token2)
    otra = next(p.id for p in relay.en_loop(lambda: relay.app[CUENTAS].pcs_de(relay.app[CUENTAS].por_usuario("ana").id))
                if p.id != fila["pc"])
    hilo = _contestar(ws, "sintonizar")
    status, _, datos = relay.pedir("POST", f"/api/sintonizar?pc={otra}", {"estacion": "B"}, invitado)
    assert status == 200, datos
    hilo.hilo.join(3)
    assert hilo.recibido["estacion"] == "B"
    with pytest.raises(AssertionError):
        recibir_tipo(ws2, "sintonizar", timeout=0.3)
    estado = _json(relay.pedir("GET", f"/api/estado?pc={otra}", headers=invitado))
    assert estado["receptor"]["pc"] == fila["pc"]


def test_invitado_con_su_pc_fuera_de_linea(relay):
    _, sesion, ws = _dueno(relay)
    fila, invitado = _invitado(relay, sesion, control=True)
    ws.close()
    assert esperar(lambda: not relay.en_loop(lambda: relay.app[RECEPTORES].de_cuenta(
        relay.app[CUENTAS].por_usuario("ana").id)[0].en_linea))
    assert relay.pedir("POST", "/api/sintonizar", {"estacion": "B"}, invitado)[0] == 503
    estado = _json(relay.pedir("GET", "/api/estado", headers=invitado))
    assert estado["receptor"]["en_linea"] is False


def test_invitacion_cortada_corta_al_invitado(relay):
    _, sesion, _ = _dueno(relay)
    fila, invitado = _invitado(relay, sesion)
    assert relay.pedir("GET", "/api/estado", headers=invitado)[0] == 200
    assert relay.pedir("DELETE", f"/api/invitaciones/{fila['id']}", headers=sesion)[0] == 200
    for metodo, ruta in (("GET", "/api/estado"), ("GET", "/api/escuchar"), ("POST", "/api/sintonizar"),
                         ("DELETE", "/api/invitaciones/1")):
        status, _, datos = relay.pedir(metodo, ruta, {} if metodo == "POST" else None, invitado)
        assert (status, json.loads(datos)) == (401, {"error": "la invitación terminó"}), ruta


def test_cookie_de_invitado_falsa_o_rota_es_401(relay):
    _, sesion, _ = _dueno(relay)
    fila, invitado = _invitado(relay, sesion)
    valor = invitado["Cookie"].split("=", 1)[1]
    for falsa in (f"{fila['id']}.{'0' * 64}", "1.abc", valor[:-1] + ("0" if valor[-1] != "0" else "1"), "x", ""):
        status, _, datos = relay.pedir("GET", "/api/estado", headers={"Cookie": f"invitado={falsa}"})
        assert status == 401, falsa
    assert relay.pedir("GET", "/api/estado")[0] == 401


def test_la_sesion_gana_sobre_la_invitacion(relay):
    _, sesion, _ = _dueno(relay)
    _, invitado = _invitado(relay, sesion)
    ambas = {"Cookie": f"{sesion['Cookie']}; {invitado['Cookie']}"}
    estado = _json(relay.pedir("GET", "/api/estado", headers=ambas))
    assert "invitado" not in estado and estado["usuario"] == "ana" and "receptores" in estado
    assert relay.pedir("GET", "/api/invitaciones", headers=ambas)[0] == 200


def test_la_sesion_ajena_no_se_mezcla_con_la_invitacion(relay):
    """Con la sesión de beto y la invitación de ana, manda la sesión: el estado es el de beto."""
    _, sesion_ana, _ = _dueno(relay, "ana")
    _, sesion_beto, _ = _dueno(relay, "beto")
    _, invitado = _invitado(relay, sesion_ana)
    estado = _json(relay.pedir("GET", "/api/estado", headers={"Cookie": f"{sesion_beto['Cookie']}; {invitado['Cookie']}"}))
    assert estado["usuario"] == "beto"


def test_invitado_baja_los_logos(relay):
    _, sesion, _ = _dueno(relay)
    _, invitado = _invitado(relay, sesion)
    assert relay.pedir("GET", "/api/icono/ana/Rock", headers=invitado)[0] == 404      # llega al manejador (no hay logo)
    assert relay.pedir("POST", "/api/icono/ana/Rock", {}, invitado)[0] in (403, 405)


def test_invitado_cuyo_dueno_se_borra_queda_sin_invitacion(relay):
    token, sesion, _ = _dueno(relay)
    _, invitado = _invitado(relay, sesion)
    assert relay.pedir("DELETE", "/casa/cuenta", headers={"Authorization": f"Bearer {token}"})[0] == 204
    assert relay.pedir("GET", "/api/estado", headers=invitado)[0] == 401


# --- WebRTC de invitados ---

CANDIDATOS_DEL_NAVEGADOR = ("a=candidate:1 1 UDP 2130706431 10.0.0.77 52000 typ host\r\n"
                            "a=candidate:2 1 UDP 1694498815 198.18.0.9 52001 typ srflx raddr 10.0.0.77 rport 52000\r\n"
                            "a=candidate:3 1 UDP 16777215 198.51.100.200 61000 typ relay raddr 198.18.0.9 rport 52001\r\n")
OFERTA_SIN_CANDIDATOS = ("v=0\r\no=- 1 2 IN IP4 10.0.0.77\r\ns=-\r\nt=0 0\r\nm=audio 52000 UDP/TLS/RTP/SAVPF 111\r\n"
                         "c=IN IP4 10.0.0.77\r\na=recvonly\r\n")
OFERTA = OFERTA_SIN_CANDIDATOS + CANDIDATOS_DEL_NAVEGADOR
CANDIDATOS = ("a=candidate:1 1 UDP 2130706431 192.168.1.20 50000 typ host\r\n"
              "a=candidate:2 1 UDP 1694498815 203.0.113.7 50001 typ srflx raddr 192.168.1.20 rport 50000\r\n"
              "a=candidate:3 1 UDP 16777215 198.51.100.4 60000 typ relay raddr 0.0.0.0 rport 0\r\n")
RESPUESTA = ("v=0\r\no=- 3 4 IN IP4 0.0.0.0\r\ns=-\r\nt=0 0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
             "c=IN IP4 192.168.1.20\r\na=sendonly\r\n" + CANDIDATOS)
TURN_INVITADO = [{"urls": ["turn:turn.cloudflare.com:3478?transport=udp"], "username": "inv", "credential": "secreta"}]


class _Pedidas(list):
    """Las invitaciones para las que se pidieron credenciales; en `restantes`, lo que les quedaba a cada una."""
    restantes: list


def _con_turn(relay):
    pedidas = _Pedidas()
    pedidas.restantes = []

    async def falso(invitacion_id, restante=None):
        pedidas.append(invitacion_id)
        pedidas.restantes.append(restante)
        return TURN_INVITADO

    async def de_cuenta(cuenta_id):
        raise AssertionError("un invitado nunca recibe las credenciales compartidas de la cuenta")
    relay.app[TURN].ice_servers_invitado = falso
    relay.app[TURN].ice_servers = de_cuenta
    return pedidas


def _responder(ws, sdp=RESPUESTA, **resultado):
    def hilo():
        m = recibir_tipo(ws, "webrtc")
        hilo.recibido = m
        ws.send(json.dumps({"tipo": "resultado", "id": m["id"], **(resultado or {"ok": True, "sdp": sdp})}))
    t = threading.Thread(target=hilo, daemon=True)
    t.start()
    hilo.hilo = t
    return hilo


def test_ice_de_invitado_solo_turn(relay):
    _, sesion, _ = _dueno(relay)
    fila, invitado = _invitado(relay, sesion)
    pedidas = _con_turn(relay)
    status, headers, cuerpo = relay.pedir("GET", "/api/webrtc/ice", headers=invitado)
    assert status == 200 and json.loads(cuerpo) == {"iceServers": TURN_INVITADO, "politica": "relay"}
    assert headers["Cache-Control"] == "no-store" and pedidas == [fila["id"]]
    relay.pedir("GET", "/api/webrtc/ice", headers=invitado)
    assert pedidas == [fila["id"]] * 2                       # cada pedido va a `Turn`, que reusa las suyas 10 min


def test_las_credenciales_del_invitado_viven_lo_que_le_queda_a_la_invitacion(relay):
    """Cloudflare no deja renovar el relevo con credenciales vencidas: tienen que durar lo que dure la invitación."""
    _, sesion, ws = _dueno(relay)
    _, invitado = _invitado(relay, sesion, duracion="6h")
    _, larga = _invitado(relay, sesion, nombre="Larga", duracion="48h")
    pedidas = _con_turn(relay)
    assert relay.pedir("GET", "/api/webrtc/ice", headers=invitado)[0] == 200
    hilo = _responder(ws)
    assert relay.pedir("POST", "/api/webrtc", {"sdp": OFERTA}, invitado)[0] == 200
    hilo.hilo.join(5)
    assert relay.pedir("GET", "/api/webrtc/ice", headers=larga)[0] == 200
    seis, seis_oferta, dos_dias = pedidas.restantes
    assert 6 * 3600 - 60 < seis <= 6 * 3600 and 6 * 3600 - 60 < seis_oferta <= 6 * 3600
    assert 48 * 3600 - 60 < dos_dias <= 48 * 3600


def test_ice_de_invitado_cortado_durante_el_pedido_de_turn_da_401(relay):
    _, sesion, _ = _dueno(relay)
    fila, invitado = _invitado(relay, sesion)

    async def cortando(invitacion_id, restante=None):
        await relay.app[INVITACIONES].cortar(relay.app[CUENTAS].por_usuario("ana").id, invitacion_id)
        return TURN_INVITADO
    relay.app[TURN].ice_servers_invitado = cortando
    status, _, cuerpo = relay.pedir("GET", "/api/webrtc/ice", headers=invitado)
    assert (status, json.loads(cuerpo)) == (401, {"error": "la invitación terminó"})


def test_ice_de_invitado_sin_turn_da_503(relay):
    _, sesion, _ = _dueno(relay)
    _, invitado = _invitado(relay, sesion)                  # el sitio de prueba no tiene clave de Cloudflare
    status, _, cuerpo = relay.pedir("GET", "/api/webrtc/ice", headers=invitado)
    assert (status, json.loads(cuerpo)) == (503, {"error": "la radio no acepta invitados en este momento"})


def test_ice_de_invitado_con_la_pc_fuera_de_linea_no_gasta_credenciales(relay):
    _, sesion, ws = _dueno(relay)
    _, invitado = _invitado(relay, sesion)
    pedidas = _con_turn(relay)
    ws.close()
    assert esperar(lambda: not relay.en_loop(lambda: any(
        r.en_linea for r in relay.app[RECEPTORES].de_cuenta(relay.app[CUENTAS].por_usuario("ana").id))))
    status, _, cuerpo = relay.pedir("GET", "/api/webrtc/ice", headers=invitado)
    assert (status, json.loads(cuerpo)) == (503, {"error": "la radio está fuera de línea"}) and pedidas == []


def test_oferta_de_invitado_llega_marcada_y_sale_filtrada(relay):
    _, sesion, ws = _dueno(relay)
    fila, invitado = _invitado(relay, sesion, duracion="3h")
    _con_turn(relay)
    hilo = _responder(ws)
    status, _, cuerpo = relay.pedir("POST", "/api/webrtc", {"sdp": OFERTA}, invitado)
    assert status == 200
    hilo.hilo.join(3)
    m = hilo.recibido
    assert m["invitacion"] == fila["id"] and m["ice_servers"] == TURN_INVITADO
    assert 10700 <= m["vence_en"] <= 10800
    sdp = json.loads(cuerpo)["sdp"]
    assert json.loads(cuerpo)["ok"] is True
    assert "typ relay" in sdp and "typ host" not in sdp and "typ srflx" not in sdp
    assert "192.168.1.20" not in sdp and "203.0.113.7" not in sdp


def test_la_oferta_del_invitado_llega_a_la_pc_solo_con_relevo(relay):
    """Un invitado a mano puede mandar candidatos `host`/`srflx` propios: la PC les contestaría directo y le mostraría su
    IP. La oferta se filtra como la respuesta; lo único que queda de la dirección del invitado es su relevo."""
    _, sesion, ws = _dueno(relay)
    _, invitado = _invitado(relay, sesion)
    _con_turn(relay)
    hilo = _responder(ws)
    assert relay.pedir("POST", "/api/webrtc", {"sdp": OFERTA}, invitado)[0] == 200
    hilo.hilo.join(3)
    enviada = hilo.recibido["sdp"]
    assert "typ relay" in enviada and "typ host" not in enviada and "typ srflx" not in enviada
    assert "10.0.0.77" not in enviada and "198.18.0.9" not in enviada and "52000" not in enviada
    assert "198.51.100.200 61000 typ relay" in enviada


def test_oferta_de_invitado_sin_relevo_da_400_y_no_llega_a_la_pc(relay):
    _, sesion, ws = _dueno(relay)
    _, invitado = _invitado(relay, sesion)
    _con_turn(relay)
    solo_host = OFERTA_SIN_CANDIDATOS + CANDIDATOS_DEL_NAVEGADOR.split("\r\n")[0] + "\r\n"
    for sdp in (OFERTA_SIN_CANDIDATOS, solo_host):
        status, _, cuerpo = relay.pedir("POST", "/api/webrtc", {"sdp": sdp}, invitado)
        assert status == 400 and "relevo" in json.loads(cuerpo)["error"]
    with pytest.raises(AssertionError):
        recibir_tipo(ws, "webrtc", timeout=0.3)


def test_la_oferta_de_la_cuenta_no_lleva_marca_ni_filtro(relay):
    _, sesion, ws = _dueno(relay)
    hilo = _responder(ws)
    status, _, cuerpo = relay.pedir("POST", "/api/webrtc", {"sdp": OFERTA}, sesion)
    hilo.hilo.join(3)
    assert status == 200 and "typ host" in json.loads(cuerpo)["sdp"] and hilo.recibido["sdp"] == OFERTA
    assert "invitacion" not in hilo.recibido and "vence_en" not in hilo.recibido


def test_respuesta_sin_relevo_da_502(relay):
    _, sesion, ws = _dueno(relay)
    _, invitado = _invitado(relay, sesion)
    _con_turn(relay)
    sin_relevo = RESPUESTA.replace("typ relay", "typ host")
    hilo = _responder(ws, sdp=sin_relevo)
    status, _, cuerpo = relay.pedir("POST", "/api/webrtc", {"sdp": OFERTA}, invitado)
    hilo.hilo.join(3)
    assert (status, json.loads(cuerpo)) == (502, {"error": "la radio no pudo conectarse por TURN"})


def test_la_de_48_h_manda_vence_en(relay):
    _, sesion, ws = _dueno(relay)
    _, invitado = _invitado(relay, sesion, duracion="48h")
    _con_turn(relay)
    hilo = _responder(ws)
    assert relay.pedir("POST", "/api/webrtc", {"sdp": OFERTA}, invitado)[0] == 200
    hilo.hilo.join(3)
    assert 48 * 3600 - 60 < hilo.recibido["vence_en"] <= 48 * 3600 and hilo.recibido["invitacion"] > 0


def test_oferta_de_invitado_sin_turn_no_llega_a_la_pc(relay):
    _, sesion, ws = _dueno(relay)
    _, invitado = _invitado(relay, sesion)
    status, _, cuerpo = relay.pedir("POST", "/api/webrtc", {"sdp": OFERTA}, invitado)
    assert (status, json.loads(cuerpo)) == (503, {"error": "la radio no acepta invitados en este momento"})
    with pytest.raises(AssertionError):
        recibir_tipo(ws, "webrtc", timeout=0.3)


def test_oferta_de_invitado_ignora_pc_y_exige_la_suya_en_linea(relay):
    _, sesion, ws = _dueno(relay)
    fila, invitado = _invitado(relay, sesion)
    _con_turn(relay)
    ws.close()
    assert esperar(lambda: not relay.en_loop(lambda: any(
        r.en_linea for r in relay.app[RECEPTORES].de_cuenta(relay.app[CUENTAS].por_usuario("ana").id))))
    status, _, cuerpo = relay.pedir("POST", "/api/webrtc?pc=9999", {"sdp": OFERTA}, invitado)
    assert (status, json.loads(cuerpo)) == (503, {"error": "la radio está fuera de línea"})


def test_tope_de_ofertas_por_invitacion(relay):
    _, sesion, ws = _dueno(relay)
    _, invitado = _invitado(relay, sesion)
    _, otro = _invitado(relay, sesion, nombre="Otra")
    _con_turn(relay)

    def contestar_siempre():
        try:
            while True:
                m = recibir_tipo(ws, "webrtc", timeout=5)
                ws.send(json.dumps({"tipo": "resultado", "id": m["id"], "ok": True, "sdp": RESPUESTA}))
        except Exception:
            pass
    threading.Thread(target=contestar_siempre, daemon=True).start()
    for _ in range(10):
        assert relay.pedir("POST", "/api/webrtc", {"sdp": OFERTA}, invitado)[0] == 200
    assert relay.pedir("POST", "/api/webrtc", {"sdp": OFERTA}, invitado)[0] == 429
    assert relay.pedir("POST", "/api/webrtc", {"sdp": OFERTA}, otro)[0] == 200       # cada invitación tiene su tope
    async def de_cuenta(cuenta_id):
        return [{"urls": ["stun:stun.cloudflare.com:3478"]}]
    relay.app[TURN].ice_servers = de_cuenta
    assert relay.pedir("POST", "/api/webrtc", {"sdp": OFERTA}, sesion)[0] == 200      # y la cuenta, el suyo


def test_invitacion_cortada_durante_el_pedido_de_turn_no_llega_a_la_pc(relay):
    _, sesion, ws = _dueno(relay)
    fila, invitado = _invitado(relay, sesion)

    async def cortando(invitacion_id, restante=None):
        await relay.app[INVITACIONES].cortar(relay.app[CUENTAS].por_usuario("ana").id, invitacion_id)
        return TURN_INVITADO
    relay.app[TURN].ice_servers_invitado = cortando
    status, _, cuerpo = relay.pedir("POST", "/api/webrtc", {"sdp": OFERTA}, invitado)
    assert (status, json.loads(cuerpo)) == (401, {"error": "la invitación terminó"})
    with pytest.raises(AssertionError):
        recibir_tipo(ws, "webrtc", timeout=0.3)


def test_cortar_manda_cortar_invitacion_a_la_pc(relay):
    _, sesion, ws = _dueno(relay)
    fila, _ = _invitar(relay, sesion)
    assert relay.pedir("DELETE", f"/api/invitaciones/{fila['id']}", headers=sesion)[0] == 200
    assert recibir_tipo(ws, "cortar_invitacion") == {"tipo": "cortar_invitacion", "id": fila["id"]}


def test_cerrar_sesiones_corta_tambien_las_invitaciones(relay):
    """«Cerrar sesiones» desde la PC saca a todos: las sesiones de la cuenta y los invitados (avisando a la PC)."""
    token, sesion, ws = _dueno(relay)
    fila, invitado = _invitado(relay, sesion)
    otra, _ = _invitar(relay, sesion, nombre="Lucía")
    _, ajena_sesion, _ = _dueno(relay, "beto")
    _, ajeno_invitado = _invitado(relay, ajena_sesion)
    assert relay.pedir("POST", "/casa/cerrar-sesiones", headers=bearer(token))[0] == 204
    assert relay.pedir("GET", "/api/estado", headers=invitado)[0] == 401
    cortadas = {recibir_tipo(ws, "cortar_invitacion")["id"], recibir_tipo(ws, "cortar_invitacion")["id"]}
    assert cortadas == {fila["id"], otra["id"]}
    assert _json(relay.pedir("GET", "/api/invitaciones", headers=entrar(relay, token))) == {"invitaciones": []}
    assert relay.pedir("GET", "/api/estado", headers=ajeno_invitado)[0] == 200     # las de otra cuenta siguen


def test_la_pc_informa_los_invitados_y_el_dueno_los_ve(relay):
    token, sesion, ws = _dueno(relay)
    fila, invitado = _invitado(relay, sesion, control=False)
    otra, _ = _invitar(relay, sesion, nombre="Lucía")
    ws.send(json.dumps(estado(seq=2, invitados={str(fila["id"]): 2, "99999": 1})))
    assert esperar(lambda: {f["id"]: f["oyentes"] for f in _json(
        relay.pedir("GET", "/api/invitaciones", headers=sesion))["invitaciones"]} == {fila["id"]: 2, otra["id"]: 0})
    estado_invitado = _json(relay.pedir("GET", "/api/estado", headers=invitado))
    assert "invitados" not in estado_invitado["receptor"]["radio"]           # el detalle es solo del dueño
    assert "invitados" not in _json(relay.pedir("GET", "/api/estado", headers=sesion))["receptor"]["radio"]
