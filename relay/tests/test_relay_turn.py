"""Las credenciales TURN de Cloudflare: contra un servidor falso (nunca se llama a Cloudflare de verdad)."""
import asyncio
import json
import logging

import pytest

from aiohttp import web

from cassette_relay.turn import CACHE, CACHE_INVITADO, STUN, TTL, TTL_INVITADO, Turn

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
        if hasattr(falso, "revocar"):
            app.router.add_post("/v1/turn/keys/{clave}/credentials/{usuario}/revoke", falso.revocar)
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


def test_pide_las_credenciales_con_el_token_y_ttl_de_48_h():
    falso = CloudflareFalso()

    async def escenario(turn):
        return await turn.ice_servers(7)
    servidores = _con_servidor(falso, escenario)
    assert servidores == CLOUDFLARE["iceServers"]
    ruta, auth, cuerpo = falso.pedidos[0]
    assert ruta == f"/v1/turn/keys/{CLAVE_ID}/credentials/generate-ice-servers"
    assert auth == f"Bearer {TOKEN}" and cuerpo == {"ttl": 172800, "customIdentifier": "7"}


def test_custom_identifier_es_la_cuenta():
    falso = CloudflareFalso()

    async def escenario(turn):
        await turn.ice_servers(42)
    _con_servidor(falso, escenario)
    assert falso.pedidos[0][2] == {"ttl": 172800, "customIdentifier": "42"}


def test_cache_por_cuenta_24_h():
    """Cloudflare pide credenciales vigentes para renovar el relevo: si vencen, el audio por TURN se corta (visto el
    10/12/2026). Reusadas hasta las 24 h, a cualquier escucha le quedan al menos 24 h de vida."""
    falso = CloudflareFalso()

    async def escenario(turn):
        await turn.ice_servers(1)
        falso.reloj[0] += 24 * 3600 - 60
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


# --- credenciales propias de los invitados ---

class CloudflareConRevocacion(CloudflareFalso):
    """El usuario de la respuesta de siempre cambia en cada pedido (`usuario-1`, `usuario-2`, …) y se anotan las revocaciones."""

    def __init__(self, status_revocar=204, **kw):
        super().__init__(**kw)
        self.revocaciones = []                       # (ruta, Authorization) de cada pedido de revocación
        self.status_revocar = status_revocar
        self.pedido_llegado = asyncio.Event()
        self.soltar = None                           # un Event: si está, el pedido de credenciales espera a que se active

    async def generar(self, request: web.Request) -> web.Response:
        n = len(self.pedidos) + 1
        self.pedidos.append((request.path, request.headers.get("Authorization"), await request.json()))
        self.pedido_llegado.set()
        if self.soltar is not None:
            await self.soltar.wait()
        servidores = [dict(s, username=f"usuario-{n}") if s.get("username") == "usuario-temporal" else s for s in self.cuerpo["iceServers"]]
        return web.json_response({"iceServers": servidores}, status=self.status)

    async def revocar(self, request: web.Request) -> web.Response:
        self.revocaciones.append((request.raw_path, request.headers.get("Authorization")))
        return web.Response(status=self.status_revocar)


def _urls(servidores):
    return [u for s in servidores for u in s["urls"]]


def test_invitado_recibe_credenciales_propias_sin_stun():
    falso = CloudflareConRevocacion()

    async def escenario(turn):
        primeras = await turn.ice_servers_invitado(7)
        falso.reloj[0] += CACHE_INVITADO                        # vencida la caché, la siguiente es nueva
        segundas = await turn.ice_servers_invitado(7)
        assert primeras == [{"urls": ["turn:turn.cloudflare.com:3478?transport=udp",
                                      "turns:turn.cloudflare.com:5349?transport=tcp"],
                             "username": "usuario-1", "credential": "credencial-temporal"}]
        assert segundas[0]["username"] == "usuario-2"
        assert not any(u.startswith("stun:") for u in _urls(primeras + segundas))
    _con_servidor(falso, escenario)
    assert len(falso.pedidos) == 2
    for ruta, auth, cuerpo in falso.pedidos:
        assert ruta == f"/v1/turn/keys/{CLAVE_ID}/credentials/generate-ice-servers"
        assert auth == f"Bearer {TOKEN}" and cuerpo == {"ttl": 172800, "customIdentifier": "inv-7"}
    assert TTL == TTL_INVITADO == 48 * 3600 and CACHE == CACHE_INVITADO == 24 * 3600


def test_invitado_quita_solo_las_urls_stun_de_un_servidor_mixto():
    falso = CloudflareConRevocacion(cuerpo={"iceServers": [
        {"urls": ["stun:stun.cloudflare.com:3478", "turn:turn.cloudflare.com:3478"], "username": "u",
         "credential": "c"}]})

    async def escenario(turn):
        return await turn.ice_servers_invitado(1)
    assert _con_servidor(falso, escenario) == [{"urls": ["turn:turn.cloudflare.com:3478"], "username": "u",
                                                "credential": "c"}]


def test_invitado_sin_turn_da_none_sin_llamar():
    falso = CloudflareConRevocacion()

    async def sin_clave():
        turn = Turn(None, None)
        return await turn.ice_servers_invitado(7)
    assert asyncio.run(sin_clave()) is None

    async def agotado(turn):
        assert await turn.ice_servers_invitado(7) is None
    _con_servidor(falso, agotado, ContadorFalso(True))
    assert falso.pedidos == []


@pytest.mark.parametrize("cuerpo, status", [
    ({"error": "roto"}, 500), ({"error": "no existe"}, 404), ({"iceServers": "mal"}, 200),
    ({"iceServers": [{"urls": ["stun:stun.cloudflare.com:3478"]}]}, 200)])        # solo STUN: nunca se le pasa
def test_invitado_con_cloudflare_roto_o_sin_turn_da_none(cuerpo, status, caplog):
    caplog.set_level(logging.DEBUG)
    falso = CloudflareConRevocacion(status=status, cuerpo=cuerpo)

    async def escenario(turn):
        assert await turn.ice_servers_invitado(7) is None
        await turn.revocar_invitacion(7)                       # y no quedó nada que revocar
    _con_servidor(falso, escenario)
    assert falso.revocaciones == []
    assert TOKEN not in caplog.text and CLAVE_ID not in caplog.text


def test_invitado_con_cloudflare_inalcanzable_da_none(caplog):
    caplog.set_level(logging.DEBUG)

    async def principal():
        turn = Turn(CLAVE_ID, TOKEN, base="http://127.0.0.1:1")
        try:
            assert await turn.ice_servers_invitado(7) is None
            await turn.revocar_invitacion(7)
        finally:
            await turn.cerrar()
    asyncio.run(principal())
    assert TOKEN not in caplog.text and CLAVE_ID not in caplog.text


def test_tope_por_invitacion():
    falso = CloudflareConRevocacion()

    async def escenario(turn):
        for _ in range(20):
            assert await turn.ice_servers_invitado(7) is not None
            turn._cache_invitados.clear()                           # (sin caché, cada uno sería un pedido nuevo)
        assert await turn.ice_servers_invitado(7) is None          # el pedido 21 de la hora: sin llamar
        assert len(falso.pedidos) == 20
        assert await turn.ice_servers_invitado(8) is not None      # otra invitación sigue pudiendo
        assert len(falso.pedidos) == 21
        falso.reloj[0] += 3600                                      # pasada la hora, vuelve a poder
        assert await turn.ice_servers_invitado(7) is not None
    _con_servidor(falso, escenario)


def test_el_tope_de_los_invitados_no_toca_el_de_las_cuentas():
    falso = CloudflareConRevocacion()

    async def escenario(turn):
        for _ in range(20):
            await turn.ice_servers_invitado(7)
            turn._cache_invitados.clear()
        assert await turn.ice_servers_invitado(7) is None
        assert (await turn.ice_servers(7))[1]["username"].startswith("usuario-")      # la cuenta 7 es otra cosa
    _con_servidor(falso, escenario)
    assert falso.pedidos[-1][2] == {"ttl": 172800, "customIdentifier": "7"}


def test_revocar_invitacion_revoca_lo_dado():
    falso = CloudflareConRevocacion()

    async def escenario(turn):
        await turn.ice_servers_invitado(7)
        falso.reloj[0] += CACHE_INVITADO
        await turn.ice_servers_invitado(7)
        await turn.ice_servers_invitado(9)                      # de otra invitación: no se toca
        await turn.revocar_invitacion(7)
        assert sorted(falso.revocaciones) == [
            (f"/v1/turn/keys/{CLAVE_ID}/credentials/usuario-1/revoke", f"Bearer {TOKEN}"),
            (f"/v1/turn/keys/{CLAVE_ID}/credentials/usuario-2/revoke", f"Bearer {TOKEN}")]
        await turn.revocar_invitacion(7)                        # lo dado ya se olvidó: no hace nada
        assert len(falso.revocaciones) == 2
        await turn.revocar_invitacion(9)
        assert len(falso.revocaciones) == 3
        await turn.revocar_invitacion(1234)                     # una que nunca pidió nada
        assert len(falso.revocaciones) == 3
    _con_servidor(falso, escenario)


def test_revocar_escapa_el_usuario_en_la_ruta():
    falso = CloudflareConRevocacion(cuerpo={"iceServers": [
        {"urls": ["turn:turn.cloudflare.com:3478"], "username": "a/b c?d#e", "credential": "c"}]})

    async def escenario(turn):
        await turn.ice_servers_invitado(7)
        await turn.revocar_invitacion(7)
    _con_servidor(falso, escenario)
    assert [r[0] for r in falso.revocaciones] == [f"/v1/turn/keys/{CLAVE_ID}/credentials/a%2Fb%20c%3Fd%23e/revoke"]


@pytest.mark.parametrize("status", [401, 404, 500])
def test_revocar_que_falla_no_propaga_ni_filtra_secretos(status, caplog):
    caplog.set_level(logging.DEBUG)
    falso = CloudflareConRevocacion(status_revocar=status)

    async def escenario(turn):
        await turn.ice_servers_invitado(7)
        await turn.revocar_invitacion(7)                        # no lanza
        await turn.revocar_invitacion(7)                        # y lo dado se olvidó igual: no insiste
    _con_servidor(falso, escenario)
    assert len(falso.revocaciones) == 1
    assert [r for r in caplog.records if r.levelno == logging.WARNING]
    assert TOKEN not in caplog.text and CLAVE_ID not in caplog.text and "usuario-1" not in caplog.text
    assert "credencial-temporal" not in caplog.text


def test_revocar_sin_turn_solo_olvida():
    async def principal():
        turn = Turn(None, None)
        await turn.revocar_invitacion(7)
    asyncio.run(principal())


def test_revocar_mientras_se_pide_revoca_lo_que_llega_y_da_none():
    falso = CloudflareConRevocacion()

    async def escenario(turn):
        falso.soltar = asyncio.Event()
        pedido = asyncio.create_task(turn.ice_servers_invitado(7))
        await falso.pedido_llegado.wait()
        await turn.revocar_invitacion(7)                        # se corta la invitación con el pedido en el aire
        falso.soltar.set()
        assert await pedido is None                             # el invitado ya no vale: no se le entrega nada
        assert [r[0].split("/")[-2] for r in falso.revocaciones] == ["usuario-1"]    # y lo que llegó se revoca
    _con_servidor(falso, escenario)


def test_las_cuentas_no_cambian():
    falso = CloudflareConRevocacion()

    async def escenario(turn):
        cuenta = await turn.ice_servers(7)
        assert cuenta[0] == CLOUDFLARE["iceServers"][0]                  # con su STUN
        assert await turn.ice_servers(7) == cuenta and len(falso.pedidos) == 1         # y su caché de 30 min
        await turn.ice_servers_invitado(7)
        await turn.revocar_invitacion(7)
        assert await turn.ice_servers(7) == cuenta and len(falso.pedidos) == 2       # lo de los invitados no la toca
        assert await Turn(None, None).ice_servers(1) == [{"urls": [STUN]}]
    _con_servidor(falso, escenario)
    assert falso.pedidos[0][2] == {"ttl": 172800, "customIdentifier": "7"}
    assert falso.pedidos[1][2] == {"ttl": 172800, "customIdentifier": "inv-7"}


# --- caché por invitación (24 h: las credenciales viven 48 h, o lo que le queda a la invitación) ---

def test_invitado_reusa_sus_credenciales_hasta_las_24_h():
    falso = CloudflareConRevocacion()

    async def escenario(turn):
        primeras = await turn.ice_servers_invitado(7)
        for _ in range(50):                                     # el ice, la oferta y los reintentos de la web
            assert await turn.ice_servers_invitado(7) == primeras
        assert len(falso.pedidos) == 1
        falso.reloj[0] += CACHE_INVITADO - 1
        assert await turn.ice_servers_invitado(7) == primeras   # un segundo antes siguen
        falso.reloj[0] += 1
        nuevas = await turn.ice_servers_invitado(7)             # cumplidas, se piden otras
        assert nuevas[0]["username"] == "usuario-2" and len(falso.pedidos) == 2
        assert (await turn.ice_servers_invitado(8))[0]["username"] == "usuario-3"      # la caché es por invitación
        assert (await turn.ice_servers_invitado(7)) == nuevas
        assert CACHE_INVITADO < TTL_INVITADO                    # siempre quedan minutos de vida al reusarlas
    _con_servidor(falso, escenario)


def test_reusar_no_gasta_el_tope_por_hora():
    falso = CloudflareConRevocacion()

    async def escenario(turn):
        for _ in range(100):
            assert await turn.ice_servers_invitado(7) is not None
        assert len(falso.pedidos) == 1
        # una hora de reintentos cada 30 s: unos 7 pedidos a Cloudflare, no 120
        for _ in range(120):
            falso.reloj[0] += 30
            assert await turn.ice_servers_invitado(7) is not None
        assert len(falso.pedidos) <= 8      # 20 por hora es el tope: sobra
    _con_servidor(falso, escenario)


def test_pedidos_a_la_vez_de_una_invitacion_hacen_una_sola_llamada():
    falso = CloudflareConRevocacion()

    async def escenario(turn):
        resultados = await asyncio.gather(*(turn.ice_servers_invitado(7) for _ in range(5)))
        assert all(r == resultados[0] and r is not None for r in resultados)
        assert len(falso.pedidos) == 1
    _con_servidor(falso, escenario)


def test_cortar_la_invitacion_borra_la_cache_y_revoca_lo_dado():
    falso = CloudflareConRevocacion()

    async def escenario(turn):
        await turn.ice_servers_invitado(7)
        await turn.ice_servers_invitado(9)
        await turn.revocar_invitacion(7)
        assert [r[0].split("/")[-2] for r in falso.revocaciones] == ["usuario-1"]
        assert (await turn.ice_servers_invitado(7))[0]["username"] == "usuario-3"      # nada se reusa tras el corte
        assert (await turn.ice_servers_invitado(9))[0]["username"] == "usuario-2"      # y la otra sigue con su caché
    _con_servidor(falso, escenario)


def test_un_fallo_no_se_guarda_en_la_cache():
    falso = CloudflareConRevocacion(status=500)

    async def escenario(turn):
        assert await turn.ice_servers_invitado(7) is None
        falso.status = 200
        assert await turn.ice_servers_invitado(7) is not None   # el siguiente pedido vuelve a intentar
        assert len(falso.pedidos) == 2
    _con_servidor(falso, escenario)


def test_corte_con_pedido_en_el_aire_no_deja_nada_en_la_cache():
    falso = CloudflareConRevocacion()

    async def escenario(turn):
        falso.soltar = asyncio.Event()
        pedido = asyncio.create_task(turn.ice_servers_invitado(7))
        await falso.pedido_llegado.wait()
        await turn.revocar_invitacion(7)
        falso.soltar.set()
        assert await pedido is None
        assert (await turn.ice_servers_invitado(7))[0]["username"] == "usuario-2"     # no reusa lo cortado
    _con_servidor(falso, escenario)


def test_con_el_tope_del_mes_alcanzado_no_se_reusa_la_cache():
    falso = CloudflareConRevocacion()
    contador = ContadorFalso(False)

    async def escenario(turn):
        assert await turn.ice_servers_invitado(7) is not None
        contador._agotado = True
        assert await turn.ice_servers_invitado(7) is None
    _con_servidor(falso, escenario, contador)


def test_corte_con_otro_pedido_esperando_el_candado_no_pide_nada_nuevo():
    falso = CloudflareConRevocacion()

    async def escenario(turn):
        falso.soltar = asyncio.Event()
        primero = asyncio.create_task(turn.ice_servers_invitado(7))
        await falso.pedido_llegado.wait()
        segundo = asyncio.create_task(turn.ice_servers_invitado(7))      # espera al primero
        await asyncio.sleep(0.05)
        await turn.revocar_invitacion(7)
        falso.soltar.set()
        assert await primero is None and await segundo is None
        assert len(falso.pedidos) == 1                                     # el segundo no le pidió nada a Cloudflare
        assert [r[0].split("/")[-2] for r in falso.revocaciones] == ["usuario-1"]
    _con_servidor(falso, escenario)


def test_invitacion_con_vencimiento_pide_credenciales_que_viven_lo_que_le_queda():
    """Viven hasta que vence la invitación (no más: al vencer, el relevo ya no se puede renovar) y se reusan hasta entonces."""
    falso = CloudflareConRevocacion()

    async def escenario(turn):
        primeras = await turn.ice_servers_invitado(7, restante=3 * 3600 - 0.5)
        falso.reloj[0] += 3 * 3600 - 2
        assert await turn.ice_servers_invitado(7, restante=1.5) == primeras
        falso.reloj[0] += 2
        await turn.ice_servers_invitado(7, restante=0.5)       # ya vencidas: otras, con la vida mínima
        await turn.ice_servers_invitado(8, restante=None)      # sin límite: 48 h
        await turn.ice_servers_invitado(9, restante=5 * 24 * 3600)
    _con_servidor(falso, escenario)
    assert [p[2]["ttl"] for p in falso.pedidos] == [3 * 3600, 60, 48 * 3600, 48 * 3600]
