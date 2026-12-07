"""Las credenciales TURN de Cloudflare: contra un servidor falso (nunca se llama a Cloudflare de verdad)."""
import asyncio
import json
import logging

import pytest

from aiohttp import web

from cassette_relay.turn import STUN, Turn

CLAVE_ID = "0123456789abcdef0123456789abcdef"
TOKEN = "token-secretisimo-de-cloudflare"

CLOUDFLARE = {"iceServers": [
    {"urls": ["stun:stun.cloudflare.com:3478", "stun:stun.cloudflare.com:53"]},
    {"urls": ["turn:turn.cloudflare.com:3478?transport=udp", "turns:turn.cloudflare.com:5349?transport=tcp"],
     "username": "usuario-temporal", "credential": "credencial-temporal"}]}


class CloudflareFalso:
    def __init__(self, status=200, cuerpo=None):
        self.status = status
        self.cuerpo = CLOUDFLARE if cuerpo is None else cuerpo
        self.pedidos = []

    async def generar(self, request: web.Request) -> web.Response:
        self.pedidos.append((request.path, request.headers.get("Authorization"), await request.json()))
        return web.json_response(self.cuerpo, status=self.status)


def _con_servidor(falso, escenario, contador=None):
    async def principal():
        app = web.Application()
        app.router.add_post("/v1/turn/keys/{clave}/credentials/generate-ice-servers", falso.generar)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        base = f"http://127.0.0.1:{runner.addresses[0][1]}"
        turn = Turn(CLAVE_ID, TOKEN, base=base, reloj=lambda: reloj[0], contador=contador)
        try:
            return await escenario(turn)
        finally:
            await turn.cerrar()
            await runner.cleanup()
    reloj = [1000.0]
    falso.reloj = reloj
    return asyncio.run(principal())


def test_sin_credenciales_solo_stun_y_sin_llamar_a_nadie():
    async def principal():
        turn = Turn(None, None)
        return await turn.ice_servers(1)
    assert asyncio.run(principal()) == [{"urls": [STUN]}]
    assert STUN == "stun:stun.cloudflare.com:3478"


def test_pide_las_credenciales_con_el_token_y_ttl_de_una_hora():
    falso = CloudflareFalso()

    async def escenario(turn):
        return await turn.ice_servers(7)
    servidores = _con_servidor(falso, escenario)
    assert servidores == CLOUDFLARE["iceServers"]
    ruta, auth, cuerpo = falso.pedidos[0]
    assert ruta == f"/v1/turn/keys/{CLAVE_ID}/credentials/generate-ice-servers"
    assert auth == f"Bearer {TOKEN}" and cuerpo == {"ttl": 3600, "customIdentifier": "7"}


def test_custom_identifier_es_la_cuenta():
    falso = CloudflareFalso()

    async def escenario(turn):
        await turn.ice_servers(42)
    _con_servidor(falso, escenario)
    assert falso.pedidos[0][2] == {"ttl": 3600, "customIdentifier": "42"}


def test_cache_por_cuenta_30_min():
    falso = CloudflareFalso()

    async def escenario(turn):
        await turn.ice_servers(1)
        falso.reloj[0] += 29 * 60
        await turn.ice_servers(1)
        assert len(falso.pedidos) == 1
        falso.reloj[0] += 2 * 60
        await turn.ice_servers(1)
        assert len(falso.pedidos) == 2
    _con_servidor(falso, escenario)


def test_credenciales_por_cuenta_no_se_comparten():
    falso = CloudflareFalso()

    async def escenario(turn):
        await turn.ice_servers(1)
        await turn.ice_servers(2)
        await turn.ice_servers(1)
        await turn.ice_servers(2)
    _con_servidor(falso, escenario)
    assert [p[2]["customIdentifier"] for p in falso.pedidos] == ["1", "2"]


def test_tope_de_pedidos_por_hora():
    falso = CloudflareFalso(status=500)           # con fallos se reintenta cada 60 s: es lo que más pedidos genera

    async def escenario(turn):
        for _ in range(20):
            await turn.ice_servers(1)
            falso.reloj[0] += 61
        assert len(falso.pedidos) == 20
        assert await turn.ice_servers(1) == [{"urls": [STUN]}]     # el pedido nuevo número 21 de la hora: sin llamar
        assert len(falso.pedidos) == 20
        assert await turn.ice_servers(2) == [{"urls": [STUN]}]     # otra cuenta no se ve afectada
        assert len(falso.pedidos) == 21
        falso.reloj[0] += 3600                                      # pasada la hora, vuelve a poder
        await turn.ice_servers(1)
        assert len(falso.pedidos) == 22
    _con_servidor(falso, escenario)


def test_tope_de_pedidos_con_exito_da_stun_sin_llamar():
    falso = CloudflareFalso()

    async def escenario(turn):
        for _ in range(20):
            turn._cache.clear()                                      # fuerza pedidos nuevos como un abuso
            await turn.ice_servers(1)
        assert len(falso.pedidos) == 20
        turn._cache.clear()
        assert await turn.ice_servers(1) == [{"urls": [STUN]}]
        assert len(falso.pedidos) == 20
    _con_servidor(falso, escenario)


def test_pedidos_a_la_vez_hacen_una_sola_llamada():
    falso = CloudflareFalso()

    async def escenario(turn):
        await asyncio.gather(*(turn.ice_servers(1) for _ in range(5)))
        assert len(falso.pedidos) == 1
    _con_servidor(falso, escenario)


def test_fallo_reintenta_a_los_60_s_y_es_por_cuenta():
    falso = CloudflareFalso(status=500)

    async def escenario(turn):
        assert await turn.ice_servers(1) == [{"urls": [STUN]}]
        assert await turn.ice_servers(1) == [{"urls": [STUN]}]
        assert len(falso.pedidos) == 1
        assert await turn.ice_servers(2) == [{"urls": [STUN]}]      # el fallo de una cuenta no tapa a la otra
        assert len(falso.pedidos) == 2
        falso.reloj[0] += 61
        await turn.ice_servers(1)
        assert len(falso.pedidos) == 3
    _con_servidor(falso, escenario)


@pytest.mark.parametrize("status", [401, 404])
def test_clave_borrada_da_solo_stun_sin_romperse(status, caplog):
    falso = CloudflareFalso(status=status, cuerpo={"error": "no existe"})

    async def escenario(turn):
        return await turn.ice_servers(1)
    assert _con_servidor(falso, escenario) == [{"urls": [STUN]}]
    assert TOKEN not in caplog.text


def test_si_cloudflare_falla_cae_a_stun_con_un_warning_sin_el_token(caplog):
    caplog.set_level(logging.DEBUG)
    falso = CloudflareFalso(status=500, cuerpo={"error": TOKEN})

    async def escenario(turn):
        assert await turn.ice_servers(1) == [{"urls": [STUN]}]
        assert await turn.ice_servers(1) == [{"urls": [STUN]}]          # el fallo se recuerda un rato: no se insiste
        assert len(falso.pedidos) == 1
        falso.reloj[0] += 61
        await turn.ice_servers(1)
        assert len(falso.pedidos) == 2
    _con_servidor(falso, escenario)
    avisos = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert avisos
    texto = "\n".join(r.getMessage() for r in caplog.records)
    assert TOKEN not in texto and "Bearer" not in texto and CLAVE_ID not in texto


def test_servidor_inalcanzable_cae_a_stun(caplog):
    async def principal():
        turn = Turn(CLAVE_ID, TOKEN, base="http://127.0.0.1:1")
        try:
            return await turn.ice_servers(1)
        finally:
            await turn.cerrar()
    assert asyncio.run(principal()) == [{"urls": [STUN]}]
    assert TOKEN not in caplog.text and CLAVE_ID not in caplog.text


def test_respuesta_rara_cae_a_stun():
    for cuerpo in ({"iceServers": "mal"}, {"iceServers": []}, {"otra": 1}, {"iceServers": [{"urls": ["http://x"]}]},
                   {"iceServers": [{"urls": ["turn:x"], "username": 5, "credential": "c"}]}):
        falso = CloudflareFalso(cuerpo=cuerpo)

        async def escenario(turn):
            return await turn.ice_servers(1)
        assert _con_servidor(falso, escenario) == [{"urls": [STUN]}], cuerpo


def test_acepta_la_forma_vieja_de_un_solo_servidor():
    falso = CloudflareFalso(cuerpo={"iceServers": {"urls": ["turn:turn.cloudflare.com:3478"], "username": "u",
                                                   "credential": "c"}})

    async def escenario(turn):
        return await turn.ice_servers(1)
    assert _con_servidor(falso, escenario) == [{"urls": ["turn:turn.cloudflare.com:3478"], "username": "u",
                                                "credential": "c"}]


def test_lo_que_sale_es_lo_validado_y_no_lo_recibido():
    falso = CloudflareFalso(cuerpo={"iceServers": [{"urls": ["turn:a:1"], "username": "u", "credential": "c",
                                                    "extra": "<script>"}]})

    async def escenario(turn):
        return await turn.ice_servers(1)
    assert _con_servidor(falso, escenario) == [{"urls": ["turn:a:1"], "username": "u", "credential": "c"}]


class ContadorFalso:
    def __init__(self, agotado):
        self._agotado = agotado

    def agotado(self):
        return self._agotado


def test_turn_agotado_da_solo_stun_sin_llamar_y_loguea_una_sola_vez(caplog):
    caplog.set_level(logging.DEBUG)
    falso = CloudflareFalso()
    contador = ContadorFalso(True)

    async def escenario(turn):
        for cuenta in (1, 2, 1, 3, 1):
            assert await turn.ice_servers(cuenta) == [{"urls": [STUN]}]
        assert falso.pedidos == []
        contador._agotado = False                                  # mes nuevo: vuelve el TURN
        assert await turn.ice_servers(1) == CLOUDFLARE["iceServers"]
        contador._agotado = True                                   # y si se agota otra vez, se avisa otra vez
        assert await turn.ice_servers(4) == [{"urls": [STUN]}]
    _con_servidor(falso, escenario, contador)
    avisos = [r for r in caplog.records if r.levelno == logging.WARNING and "tope" in r.getMessage()]
    assert len(avisos) == 2
    texto = caplog.text
    assert TOKEN not in texto and CLAVE_ID not in texto


def test_turn_agotado_tambien_corta_lo_que_ya_estaba_en_cache():
    falso = CloudflareFalso()
    contador = ContadorFalso(False)

    async def escenario(turn):
        assert await turn.ice_servers(1) == CLOUDFLARE["iceServers"]
        contador._agotado = True
        assert await turn.ice_servers(1) == [{"urls": [STUN]}]
        assert len(falso.pedidos) == 1
    _con_servidor(falso, escenario, contador)
