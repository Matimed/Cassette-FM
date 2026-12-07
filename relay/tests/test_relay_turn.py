"""Las credenciales TURN de Cloudflare: contra un servidor falso (nunca se llama a Cloudflare de verdad)."""
import asyncio
import json
import logging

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


def _con_servidor(falso, escenario):
    async def principal():
        app = web.Application()
        app.router.add_post("/v1/turn/keys/{clave}/credentials/generate-ice-servers", falso.generar)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        base = f"http://127.0.0.1:{runner.addresses[0][1]}"
        turn = Turn(CLAVE_ID, TOKEN, base=base, reloj=lambda: reloj[0])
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
        return await turn.ice_servers()
    assert asyncio.run(principal()) == [{"urls": [STUN]}]
    assert STUN == "stun:stun.cloudflare.com:3478"


def test_pide_las_credenciales_con_el_token_y_ttl_de_una_hora():
    falso = CloudflareFalso()

    async def escenario(turn):
        return await turn.ice_servers()
    servidores = _con_servidor(falso, escenario)
    assert servidores == CLOUDFLARE["iceServers"]
    ruta, auth, cuerpo = falso.pedidos[0]
    assert ruta == f"/v1/turn/keys/{CLAVE_ID}/credentials/generate-ice-servers"
    assert auth == f"Bearer {TOKEN}" and cuerpo == {"ttl": 3600}


def test_cachea_30_minutos():
    falso = CloudflareFalso()

    async def escenario(turn):
        await turn.ice_servers()
        falso.reloj[0] += 29 * 60
        await turn.ice_servers()
        assert len(falso.pedidos) == 1
        falso.reloj[0] += 2 * 60
        await turn.ice_servers()
        assert len(falso.pedidos) == 2
    _con_servidor(falso, escenario)


def test_pedidos_a_la_vez_hacen_una_sola_llamada():
    falso = CloudflareFalso()

    async def escenario(turn):
        await asyncio.gather(*(turn.ice_servers() for _ in range(5)))
        assert len(falso.pedidos) == 1
    _con_servidor(falso, escenario)


def test_si_cloudflare_falla_cae_a_stun_con_un_warning_sin_el_token(caplog):
    caplog.set_level(logging.DEBUG)
    falso = CloudflareFalso(status=500, cuerpo={"error": TOKEN})

    async def escenario(turn):
        assert await turn.ice_servers() == [{"urls": [STUN]}]
        assert await turn.ice_servers() == [{"urls": [STUN]}]          # el fallo se recuerda un rato: no se insiste
        assert len(falso.pedidos) == 1
        falso.reloj[0] += 61
        await turn.ice_servers()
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
            return await turn.ice_servers()
        finally:
            await turn.cerrar()
    assert asyncio.run(principal()) == [{"urls": [STUN]}]
    assert TOKEN not in caplog.text and CLAVE_ID not in caplog.text


def test_respuesta_rara_cae_a_stun():
    for cuerpo in ({"iceServers": "mal"}, {"iceServers": []}, {"otra": 1}, {"iceServers": [{"urls": ["http://x"]}]},
                   {"iceServers": [{"urls": ["turn:x"], "username": 5, "credential": "c"}]}):
        falso = CloudflareFalso(cuerpo=cuerpo)

        async def escenario(turn):
            return await turn.ice_servers()
        assert _con_servidor(falso, escenario) == [{"urls": [STUN]}], cuerpo


def test_acepta_la_forma_vieja_de_un_solo_servidor():
    falso = CloudflareFalso(cuerpo={"iceServers": {"urls": ["turn:turn.cloudflare.com:3478"], "username": "u",
                                                   "credential": "c"}})

    async def escenario(turn):
        return await turn.ice_servers()
    assert _con_servidor(falso, escenario) == [{"urls": ["turn:turn.cloudflare.com:3478"], "username": "u",
                                                "credential": "c"}]


def test_lo_que_sale_es_lo_validado_y_no_lo_recibido():
    falso = CloudflareFalso(cuerpo={"iceServers": [{"urls": ["turn:a:1"], "username": "u", "credential": "c",
                                                    "extra": "<script>"}]})

    async def escenario(turn):
        return await turn.ice_servers()
    assert _con_servidor(falso, escenario) == [{"urls": ["turn:a:1"], "username": "u", "credential": "c"}]
