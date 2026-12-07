"""Invitaciones por la API del sitio: el dueño las crea, lista y corta; el invitado entra con el link y tiene su propia
cookie (con lo que puede y no puede hacer)."""
import json
import threading
import urllib.parse

import pytest
from ayudas_relay import CUENTAS, RECEPTORES, TURN, abrir_link, entrar, esperar, pc_en_linea, recibir_tipo, registrar
from test_relay_api import _json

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


def test_sin_limite_no_tiene_vence_en(relay):
    _, sesion, _ = _dueno(relay)
    _invitar(relay, sesion, duracion="sin_limite")
    lista = _json(relay.pedir("GET", "/api/invitaciones", headers=sesion))["invitaciones"]
    assert lista[0]["vence_en"] is None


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


def test_sin_limite_la_cookie_dura_30_dias(relay):
    _, sesion, _ = _dueno(relay)
    _, secreto = _invitar(relay, sesion, duracion="sin_limite")
    assert f"Max-Age={30 * 24 * 3600}" in _entrar_invitado(relay, secreto)[1]["Set-Cookie"]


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
