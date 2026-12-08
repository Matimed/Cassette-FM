import asyncio
import io
import logging
import threading
import time
from types import SimpleNamespace

import pytest

from cassette_fm import webrtc_pc
from cassette_fm.lan_stream import CodificadorNoDisponible, FUENTE_ESTATICA, FUENTE_MONITOR
from cassette_fm.webrtc_pc import (BYTES_CUADRO, ErrorWebRTC, ReceptorWebRTC, SIN_WEBRTC, comando_gst, solo_relevo_pc,
                                   validar_ice_servers, validar_oferta)

OFERTA = ("v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
          "c=IN IP4 0.0.0.0\r\na=recvonly\r\na=rtpmap:111 opus/48000/2\r\n")


def esperar(condicion, timeout=5.0):
    fin = time.monotonic() + timeout
    while time.monotonic() < fin:
        if condicion():
            return True
        time.sleep(0.02)
    return False


# --- validación ---

def test_la_oferta_valida_pasa():
    assert validar_oferta(OFERTA) == OFERTA


@pytest.mark.parametrize("sdp", [None, 5, b"v=0", ["v=0"], {"sdp": "v=0"}])
def test_una_oferta_que_no_es_texto_se_rechaza(sdp):
    with pytest.raises(ErrorWebRTC, match="no es texto"):
        validar_oferta(sdp)


def test_una_oferta_de_mas_de_16_kb_se_rechaza():
    with pytest.raises(ErrorWebRTC, match="demasiado grande"):
        validar_oferta(OFERTA + "a=x:" + "y" * (16 * 1024))
    validar_oferta(OFERTA + "a=x:" + "y" * 1000)


def test_una_oferta_que_no_empieza_con_v0_se_rechaza():
    with pytest.raises(ErrorWebRTC, match="no es un SDP"):
        validar_oferta("hola")
    with pytest.raises(ErrorWebRTC, match="no es un SDP"):
        validar_oferta(" " + OFERTA)


def test_una_oferta_sin_audio_se_rechaza():
    with pytest.raises(ErrorWebRTC, match="no tiene audio"):
        validar_oferta("v=0\r\ns=-\r\nt=0 0\r\n")


@pytest.mark.parametrize("medio", ["m=application 9 UDP/DTLS/SCTP webrtc-datachannel", "m=video 9 UDP/TLS/RTP/SAVPF 96",
                                   "m=audio 9 UDP/TLS/RTP/SAVPF 111"])
def test_una_oferta_con_canales_de_datos_video_u_otro_audio_se_rechaza(medio):
    with pytest.raises(ErrorWebRTC, match="más que una pista de audio"):
        validar_oferta(OFERTA + medio + "\r\n")


def test_los_servidores_ice_validos_pasan_con_urls_como_lista():
    entrada = [{"urls": "stun:stun.cloudflare.com:3478"},
               {"urls": ["turn:turn.cloudflare.com:3478?transport=udp", "turns:turn.cloudflare.com:5349?transport=tcp"],
                "username": "u", "credential": "c"}]
    assert validar_ice_servers(entrada) == [
        {"urls": ["stun:stun.cloudflare.com:3478"]},
        {"urls": ["turn:turn.cloudflare.com:3478?transport=udp", "turns:turn.cloudflare.com:5349?transport=tcp"],
         "username": "u", "credential": "c"}]
    assert validar_ice_servers(None) == [] and validar_ice_servers([]) == []


def test_los_servidores_de_cloudflare_pasan_con_sus_seis_urls_de_turn():
    # lo que contesta generate-ice-servers de Cloudflare: el sitio lo pasa tal cual (hasta 8 URLs por servidor)
    turn = ["turn:turn.cloudflare.com:3478?transport=udp", "turn:turn.cloudflare.com:3478?transport=tcp",
            "turns:turn.cloudflare.com:5349?transport=tcp", "turn:turn.cloudflare.com:53?transport=udp",
            "turn:turn.cloudflare.com:80?transport=tcp", "turns:turn.cloudflare.com:443?transport=tcp"]
    entrada = [{"urls": ["stun:stun.cloudflare.com:3478", "stun:stun.cloudflare.com:53"]},
               {"urls": turn, "username": "u", "credential": "c"}]
    assert validar_ice_servers(entrada) == entrada


@pytest.mark.parametrize("malos", [
    "stun:x", {"urls": "stun:x"}, [None], ["stun:x"], [{}], [{"urls": []}], [{"urls": 5}],
    [{"urls": "http://x"}], [{"urls": "file:///etc/passwd"}], [{"urls": "stun:x y"}], [{"urls": "stun:" + "a" * 300}],
    [{"urls": ["stun:a"] * 9}], [{"urls": "stun:x"}] * 5, [{"urls": "turn:x", "username": 5}],
    [{"urls": "turn:x", "credential": "c" * 600}], [{"urls": "turn:x", "username": ["u"]}],
])
def test_los_servidores_ice_invalidos_se_rechazan(malos):
    with pytest.raises(ErrorWebRTC, match="servidores ICE"):
        validar_ice_servers(malos)


def test_el_comando_de_gstreamer_es_pcm_de_48k_estereo():
    monitor = comando_gst(FUENTE_MONITOR, "bus.monitor")
    assert "device=bus.monitor" in monitor and "pulsesrc" in monitor
    assert "audio/x-raw,format=S16LE,rate=48000,channels=2" in monitor and monitor[-2:] == ["fdsink", "fd=1"]
    pitido = comando_gst(FUENTE_ESTATICA)
    assert "pulsesrc" not in pitido and pitido.count("wave=ticks") == 2 and "audiomixer" in pitido
    assert "audio/x-raw,format=S16LE,rate=48000,channels=2" in pitido
    assert BYTES_CUADRO == 3840


# --- la fuente y las conexiones ---

class SalidaFalsa:
    """Un cuadro de silencio cada 20 ms, como una fuente en vivo."""

    def __init__(self, fin: threading.Event):
        self._fin = fin

    def read(self, n):
        if self._fin.wait(0.02):
            return b""
        return b"\x00" * n


class ProcesoFalso:
    def __init__(self, comando, muerto=False):
        self.comando = comando
        self.fin = threading.Event()
        if muerto:
            self.fin.set()
        self.stdout = SalidaFalsa(self.fin)
        self.stderr = io.BytesIO(b"no existe el dispositivo\n")

    def terminate(self):
        self.fin.set()

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.fin.set()


class Banco:
    """Lo que el receptor usa de afuera: el lanzador de GStreamer, la fuente y el aviso a la radio."""

    def __init__(self):
        self.procesos: list[ProcesoFalso] = []
        self.fuente = FUENTE_MONITOR
        self.avisos = 0
        self.muerto = False
        self.ahora = 0.0

    def lanzar(self, comando):
        proceso = ProcesoFalso(comando, self.muerto)
        self.procesos.append(proceso)
        return proceso

    def avisar(self):
        self.avisos += 1

    def receptor(self, **kw):
        kw.setdefault("lanzar", self.lanzar)
        kw.setdefault("reloj", lambda: self.ahora)
        return ReceptorWebRTC(lambda: self.fuente, "bus.monitor", al_conectarse=self.avisar, **kw)


@pytest.fixture
def banco():
    yield Banco()


@pytest.fixture
def receptor(banco):
    r = banco.receptor()
    yield r
    r.cerrar()


aiortc = pytest.importorskip("aiortc")


def _pc_web():
    return aiortc.RTCPeerConnection(aiortc.RTCConfiguration(iceServers=[]))     # sin STUN: nada sale de la máquina


async def _web(receptor, ice_servers=None, **kw):
    """Una «web»: un RTCPeerConnection de aiortc que ofrece recibir audio y negocia contra el receptor."""
    web = _pc_web()
    web.addTransceiver("audio", direction="recvonly")
    pistas = asyncio.Queue()
    web.on("track", pistas.put_nowait)
    await web.setLocalDescription(await web.createOffer())
    loop = asyncio.get_running_loop()
    respuesta = await loop.run_in_executor(None, lambda: receptor.responder(web.localDescription.sdp, ice_servers, **kw))
    await web.setRemoteDescription(aiortc.RTCSessionDescription(respuesta, "answer"))
    return web, await asyncio.wait_for(pistas.get(), 5), respuesta


def correr(corrutina):
    return asyncio.run(corrutina)


def test_la_web_recibe_cuadros_estereo_de_48k(banco, receptor):
    async def prueba():
        web, pista, respuesta = await _web(receptor)
        try:
            cuadros = [await asyncio.wait_for(pista.recv(), 10) for _ in range(5)]
            assert all(c.sample_rate == 48000 and len(c.layout.channels) == 2 for c in cuadros)
            assert "a=sendonly" in respuesta and "opus/48000/2" in respuesta and "m=application" not in respuesta
            assert receptor.cantidad_oyentes() == 1
        finally:
            await web.close()
    correr(prueba())
    assert banco.avisos == 1
    assert len(banco.procesos) == 1 and "audio/x-raw,format=S16LE,rate=48000,channels=2" in banco.procesos[0].comando


def test_dos_conexiones_comparten_una_fuente_que_para_con_la_ultima(banco, receptor):
    async def prueba():
        web1, pista1, _ = await _web(receptor)
        web2, pista2, _ = await _web(receptor)
        try:
            await asyncio.wait_for(pista1.recv(), 10)
            await asyncio.wait_for(pista2.recv(), 10)
            assert receptor.cantidad_oyentes() == 2 and len(banco.procesos) == 1
            await web1.close()
            assert await asyncio.get_running_loop().run_in_executor(None, lambda: esperar(
                lambda: receptor.cantidad_oyentes() == 1, 15))
            assert not banco.procesos[0].fin.is_set()
            await asyncio.wait_for(pista2.recv(), 10)           # la otra sigue recibiendo
        finally:
            await web2.close()
        assert await asyncio.get_running_loop().run_in_executor(None, lambda: esperar(
            lambda: receptor.cantidad_oyentes() == 0, 15))
    correr(prueba())
    assert esperar(lambda: banco.procesos[0].fin.is_set())


def test_con_el_maximo_de_conexiones_se_cierra_la_mas_vieja(banco):
    receptor = banco.receptor(max_conexiones=2)

    async def prueba():
        webs = []
        try:
            for _ in range(3):
                webs.append((await _web(receptor))[0])
            assert receptor.cantidad_oyentes() == 2
            loop = asyncio.get_running_loop()
            assert await loop.run_in_executor(None, lambda: esperar(
                lambda: webs[0].connectionState in ("closed", "failed") or webs[0].iceConnectionState == "closed", 15))
            assert webs[2].connectionState != "closed"
        finally:
            for web in webs:
                await web.close()
    try:
        correr(prueba())
    finally:
        receptor.cerrar()
    assert len(banco.procesos) == 1


def test_el_maximo_por_defecto_es_cuatro(banco):
    assert banco.receptor()._max == 4 == webrtc_pc.MAX_CONEXIONES


def test_cambiar_de_fuente_relanza_el_gstreamer_tras_la_estabilidad(banco, receptor):
    async def prueba():
        web, pista, _ = await _web(receptor)
        try:
            await asyncio.wait_for(pista.recv(), 10)
            banco.fuente = FUENTE_ESTATICA
            receptor.revisar_fuente()                 # la primera vez que se ve el cambio
            banco.ahora = 1.0
            receptor.revisar_fuente()
            assert len(banco.procesos) == 1           # todavía no se mantuvo lo suficiente
            banco.ahora = 2.5
            receptor.revisar_fuente()
            assert len(banco.procesos) == 2 and banco.procesos[0].fin.is_set()
            assert "audiotestsrc" in banco.procesos[1].comando
            await asyncio.wait_for(pista.recv(), 10)  # la conexión sigue viva con la fuente nueva
        finally:
            await web.close()
    correr(prueba())


def test_una_fuente_que_oscila_no_se_relanza(banco, receptor):
    async def prueba():
        web, pista, _ = await _web(receptor)
        try:
            banco.fuente = FUENTE_ESTATICA
            receptor.revisar_fuente()
            banco.ahora = 1.5
            banco.fuente = FUENTE_MONITOR
            receptor.revisar_fuente()
            banco.ahora = 3.0
            banco.fuente = FUENTE_ESTATICA
            receptor.revisar_fuente()
            banco.ahora = 4.0
            receptor.revisar_fuente()
            assert len(banco.procesos) == 1
        finally:
            await web.close()
    correr(prueba())


def test_una_fuente_que_muere_al_arrancar_es_un_error_sin_conexion(banco, receptor):
    banco.muerto = True
    with pytest.raises(ErrorWebRTC, match="no se pudo arrancar el audio"):
        receptor.responder(OFERTA, [])
    assert receptor.cantidad_oyentes() == 0


def test_una_fuente_que_no_se_puede_lanzar_no_es_un_traceback(banco):
    def lanzar(comando):
        raise CodificadorNoDisponible("falta gst-launch-1.0")
    receptor = banco.receptor(lanzar=lanzar)
    try:
        with pytest.raises(ErrorWebRTC, match="no se pudo arrancar el audio"):
            receptor.responder(OFERTA, [])
    finally:
        receptor.cerrar()


def test_una_oferta_que_no_es_un_sdp_de_verdad_es_un_error_sin_dejar_nada_abierto(banco, receptor):
    with pytest.raises(ErrorWebRTC, match="no se pudo armar"):
        receptor.responder("v=0\r\nm=audio 9 RTP/AVP 0\r\n", [])
    assert receptor.cantidad_oyentes() == 0
    assert esperar(lambda: all(p.fin.is_set() for p in banco.procesos))


def test_las_credenciales_de_turn_no_se_escriben_en_el_log(banco, receptor, caplog):
    caplog.set_level(logging.DEBUG)
    ice = [{"urls": "stun:127.0.0.1:9", "username": "usuario-turn", "credential": "clave-turn-secreta"}]

    async def prueba():
        web, pista, _ = await _web(receptor, ice)
        await web.close()
    correr(prueba())
    assert "clave-turn-secreta" not in caplog.text and "usuario-turn" not in caplog.text


def test_ice_no_escribe_en_el_log_las_direcciones_de_la_web(banco, receptor, caplog):
    # aioice anota en INFO cada par de candidatos (las IPs que vienen en la oferta): con el log del servicio en INFO
    # terminarían en el journal
    caplog.set_level(logging.INFO)

    async def prueba():
        web, pista, _ = await _web(receptor)
        try:
            await asyncio.wait_for(pista.recv(), 10)
        finally:
            await web.close()
    correr(prueba())
    assert not [r for r in caplog.records if r.name.startswith("aioice")]


def test_cerrar_cierra_las_conexiones_apaga_la_fuente_y_el_hilo(banco):
    receptor = banco.receptor()

    async def prueba():
        web, pista, _ = await _web(receptor)
        await asyncio.wait_for(pista.recv(), 10)
        await asyncio.get_running_loop().run_in_executor(None, receptor.cerrar)
        await web.close()
    correr(prueba())
    assert receptor.cantidad_oyentes() == 0 and banco.procesos[0].fin.is_set()
    assert not receptor._hilo.is_alive()
    with pytest.raises(ErrorWebRTC):
        receptor.responder(OFERTA, [])


def test_una_conexion_que_nunca_llega_a_conectarse_se_cierra(banco):
    receptor = banco.receptor(segundos_para_conectar=0.3)
    try:
        # una «web» que ofrece pero no completa la conexión: la respuesta se descarta
        async def prueba():
            web = _pc_web()
            web.addTransceiver("audio", direction="recvonly")
            await web.setLocalDescription(await web.createOffer())
            await asyncio.get_running_loop().run_in_executor(None, lambda: receptor.responder(web.localDescription.sdp, []))
            assert receptor.cantidad_oyentes() == 1
            assert await asyncio.get_running_loop().run_in_executor(None, lambda: esperar(
                lambda: receptor.cantidad_oyentes() == 0, 5))
            await web.close()
        correr(prueba())
    finally:
        receptor.cerrar()


# --- sin aiortc ---

def test_sin_aiortc_la_orden_dice_que_falta(banco, monkeypatch):
    monkeypatch.setattr(webrtc_pc, "aiortc_instalado", lambda: False)
    receptor = banco.receptor()
    assert receptor.disponible is False
    with pytest.raises(ErrorWebRTC) as e:
        receptor.responder(OFERTA, [])
    assert str(e.value) == SIN_WEBRTC == "esta PC no tiene WebRTC (falta aiortc)"
    assert banco.procesos == [] and banco.avisos == 0


# --- los bytes que pasan por TURN (se informan al sitio, que los cuenta contra el tope de Cloudflare) ---

class PistaFalsa:
    def stop(self):
        pass


class PcFalso:
    """Un RTCPeerConnection que solo sabe contestar `getStats` como aiortc: el transporte, el par elegido y sus candidatos."""

    def __init__(self, enviados=0, local="host", remoto="host", reporte=None, falla=None):
        self.enviados = enviados
        self.local, self.remoto = local, remoto
        self.reporte = reporte
        self.falla = falla
        self.connectionState = "connected"

    async def getStats(self):
        if self.falla is not None:
            raise self.falla
        if self.reporte is not None:
            return self.reporte
        return reporte_de_stats(self.enviados, self.local, self.remoto)

    async def close(self):
        self.connectionState = "closed"


N = SimpleNamespace


def reporte_de_stats(enviados, local="host", remoto="host", par="par"):
    return {"transport": N(type="transport", id="transport", bytesSent=enviados, selectedCandidatePairId=par),
            "outbound-rtp": N(type="outbound-rtp", id="outbound-rtp", bytesSent=enviados // 2),
            "par": N(type="candidate-pair", id="par", localCandidateId="loc", remoteCandidateId="rem", nominated=True),
            "loc": N(type="local-candidate", id="loc", candidateType=local),
            "rem": N(type="remote-candidate", id="rem", candidateType=remoto)}


def _con_pc(receptor, **kw):
    conexion = webrtc_pc._Conexion(PcFalso(**kw), PistaFalsa())
    receptor._asegurar_loop()                      # las conexiones de verdad viven en el loop de aiortc
    receptor._conexiones.append(conexion)
    return conexion


def test_sin_conexiones_no_hay_bytes_de_turn_ni_se_arma_el_loop(receptor):
    assert receptor.bytes_turn_desde_ultima() == 0
    assert receptor._loop is None


def test_una_conexion_sin_relay_suma_cero(receptor):
    _con_pc(receptor, enviados=50_000, local="host", remoto="srflx")
    assert receptor.bytes_turn_desde_ultima() == 0


def test_con_relay_de_un_lado_suma_el_delta_desde_la_ultima_lectura(receptor):
    conexion = _con_pc(receptor, enviados=50_000, local="relay", remoto="host")
    assert receptor.bytes_turn_desde_ultima() == 50_000
    assert receptor.bytes_turn_desde_ultima() == 0                       # nada nuevo
    conexion.pc.enviados = 53_500
    assert receptor.bytes_turn_desde_ultima() == 3_500
    conexion.pc.local, conexion.pc.remoto = "host", "relay"             # el relay del lado de la web también cuenta
    conexion.pc.enviados = 54_000
    assert receptor.bytes_turn_desde_ultima() == 500


def test_con_relay_en_los_dos_lados_cuenta_el_doble(receptor):
    _con_pc(receptor, enviados=40_000, local="relay", remoto="relay")
    assert receptor.bytes_turn_desde_ultima() == 80_000


def test_suma_todas_las_conexiones(receptor):
    _con_pc(receptor, enviados=1_000, local="relay")
    _con_pc(receptor, enviados=2_000, remoto="relay")
    _con_pc(receptor, enviados=4_000)
    assert receptor.bytes_turn_desde_ultima() == 3_000


def test_una_conexion_que_se_cierra_no_pierde_sus_bytes(receptor):
    conexion = _con_pc(receptor, enviados=7_000, local="relay")
    asyncio.run_coroutine_threadsafe(receptor._cerrar(conexion), receptor._loop).result(5)
    assert receptor.cantidad_oyentes() == 0
    assert receptor.bytes_turn_desde_ultima() == 7_000
    assert receptor.bytes_turn_desde_ultima() == 0


def test_lo_que_se_leyo_antes_de_cerrar_no_se_cuenta_dos_veces(receptor):
    conexion = _con_pc(receptor, enviados=7_000, local="relay")
    assert receptor.bytes_turn_desde_ultima() == 7_000
    conexion.pc.enviados = 7_500
    asyncio.run_coroutine_threadsafe(receptor._cerrar(conexion), receptor._loop).result(5)
    assert receptor.bytes_turn_desde_ultima() == 500


@pytest.mark.parametrize("reporte", [
    {"transport": N(type="transport", id="t", bytesSent=9_000,
                                                      selectedCandidatePairId=None)},       # todavía sin par elegido
    {"transport": N(type="transport", id="t", bytesSent=9_000,
                                                      selectedCandidatePairId="no-existe")},
    {"transport": N(type="transport", id="t", bytesSent=9_000)},   # sin el campo
])
def test_si_no_se_puede_saber_si_hay_relay_se_cuenta_de_mas(receptor, reporte):
    _con_pc(receptor, reporte=reporte)
    assert receptor.bytes_turn_desde_ultima() == 18_000                  # lo prudente: como si fuera relay en los dos lados


def test_si_la_funcion_que_mira_los_pares_se_rompe_se_cuenta_de_mas(receptor, monkeypatch):
    def rota(reporte):
        raise AttributeError("aiortc cambió por dentro")
    monkeypatch.setattr(webrtc_pc, "lados_relay", rota)
    _con_pc(receptor, enviados=5_000)
    assert receptor.bytes_turn_desde_ultima() == 10_000


def test_sin_el_transporte_se_usan_los_bytes_del_rtp_saliente(receptor):
    reporte = reporte_de_stats(0, local="relay")
    del reporte["transport"]
    reporte["outbound-rtp"] = N(type="outbound-rtp", id="o", bytesSent=1_234)
    _con_pc(receptor, reporte=reporte)
    assert receptor.bytes_turn_desde_ultima() == 1_234 * 2               # sin transporte tampoco se sabe el par: de más


def test_si_getstats_falla_no_lanza_ni_cuenta_ni_se_pierde_lo_demas(receptor, caplog):
    _con_pc(receptor, falla=RuntimeError("boom"))
    _con_pc(receptor, enviados=3_000, local="relay")
    assert receptor.bytes_turn_desde_ultima() == 3_000
    assert "boom" not in caplog.text


def test_una_conexion_real_sin_relay_suma_cero_y_se_lee_el_par_de_verdad(banco, receptor):
    async def prueba():
        web, pista, _ = await _web(receptor)
        await asyncio.wait_for(pista.recv(), 10)
        loop = asyncio.get_running_loop()
        conexion = receptor._conexiones[0]
        reporte = await loop.run_in_executor(None, lambda: asyncio.run_coroutine_threadsafe(
            conexion.pc.getStats(), receptor._loop).result(5))
        assert webrtc_pc.lados_relay(reporte) == 0                       # sin excepción: la forma real del reporte se entiende
        assert await loop.run_in_executor(None, receptor.bytes_turn_desde_ultima) == 0
        await web.close()
    correr(prueba())


def test_cada_paquete_suma_los_encabezados_que_bytes_sent_no_cuenta(receptor):
    reporte = reporte_de_stats(10_000, local="relay")
    reporte["transport"].packetsSent = 100
    _con_pc(receptor, reporte=reporte)
    assert receptor.bytes_turn_desde_ultima() == 10_000 + 100 * webrtc_pc.SOBRECARGA_POR_PAQUETE
    assert webrtc_pc.SOBRECARGA_POR_PAQUETE >= 52            # IPv6 (40) + UDP (8) + ChannelData de TURN (4)


# --- invitados: cupo aparte, cortes, vencimiento y solo relevo ---

def _sdp(*lineas):
    return "v=0\r\no=- 1 2 IN IP4 0.0.0.0\r\ns=-\r\nt=0 0\r\n" + "".join(l + "\r\n" for l in lineas)


HOST = "a=candidate:1 1 UDP 2130706431 192.168.1.20 50000 typ host"
SRFLX = "a=candidate:2 1 UDP 1694498815 203.0.113.7 50001 typ srflx raddr 192.168.1.20 rport 50000"
RELAY = "a=candidate:3 1 UDP 16777215 198.51.100.4 60000 typ relay raddr 0.0.0.0 rport 0"


def test_solo_relevo_pc():
    # los mismos casos que `test_solo_relevo` del sitio (relay/tests/test_relay_invitaciones.py): son dos copias de una regla
    entrada = _sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", "c=IN IP4 0.0.0.0", "a=sendonly", HOST, SRFLX, RELAY,
                   "a=end-of-candidates")
    esperada = _sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", "c=IN IP4 0.0.0.0", "a=sendonly", RELAY, "a=end-of-candidates")
    assert solo_relevo_pc(entrada) == esperada
    assert solo_relevo_pc(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", HOST, SRFLX)) is None
    assert solo_relevo_pc(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", "a=sendonly")) is None


def test_solo_relevo_pc_no_se_deja_enganar_por_el_texto():
    engano = "a=candidate:1 1 UDP 2130706431 192.168.1.20 50000 typ host raddr typ relay"
    roto = "a=candidate:1 1 UDP 2130706431"
    otro = "a=candidate:1 1 UDP 1 198.51.100.4 6000 typ relayed"
    assert solo_relevo_pc(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", engano, roto, otro)) is None
    assert solo_relevo_pc(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", engano, RELAY)).count("a=candidate:") == 1
    assert "192.168.1.20" not in solo_relevo_pc(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", engano, RELAY))


def test_solo_relevo_pc_borra_las_direcciones_de_la_pc():
    relay = "a=candidate:3 1 UDP 16777215 198.51.100.4 60000 typ relay raddr 192.168.1.20 rport 50000"
    salida = solo_relevo_pc(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", "c=IN IP4 192.168.1.20",
                                 "a=rtcp:9 IN IP4 192.168.1.20", relay))
    assert "192.168.1.20" not in salida and "50000" not in salida
    assert "c=IN IP4 0.0.0.0" in salida and "typ relay raddr 0.0.0.0 rport 0" in salida
    assert "198.51.100.4 60000 typ relay" in salida


def test_solo_relevo_pc_una_sola_marca_de_fin_por_seccion():
    entrada = _sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", RELAY, "a=end-of-candidates", "a=end-of-candidates")
    assert solo_relevo_pc(entrada).count("a=end-of-candidates") == 1


def test_solo_relevo_pc_pone_el_puerto_del_m_en_9():
    salida = solo_relevo_pc(_sdp("m=audio 54321 UDP/TLS/RTP/SAVPF 111", "c=IN IP4 0.0.0.0", RELAY))
    assert "m=audio 9 UDP/TLS/RTP/SAVPF 111" in salida and "54321" not in salida


def test_solo_relevo_pc_no_deja_pasar_una_direccion_que_no_entiende():
    for rara in ("c=IN  IP4 192.168.1.20", "c=IN IP4 192.168.1.20 ", "c=192.168.1.20", "o=- 1 2 IN IP4", "a=rtcp:9 IN IP4"):
        assert solo_relevo_pc(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", rara, RELAY)) is None, rara
    assert solo_relevo_pc(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", "a=rtcp:9", RELAY)) is not None


def test_solo_relevo_pc_borra_el_raddr_donde_este():
    relay = "a=candidate:3 1 UDP 16777215 198.51.100.4 60000 typ relay tcptype passive raddr 192.168.1.20 rport 50000 generation 0"
    salida = solo_relevo_pc(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", relay))
    assert "192.168.1.20" not in salida and "50000" not in salida and "raddr 0.0.0.0 rport 0 generation 0" in salida


def test_solo_relevo_pc_con_un_sdp_de_aiortc_no_deja_la_ip_propia():
    sdp = ("v=0\r\no=- 3 3 IN IP4 0.0.0.0\r\ns=-\r\nt=0 0\r\na=group:BUNDLE 0\r\n"
           "m=audio 51423 UDP/TLS/RTP/SAVPF 111\r\nc=IN IP4 192.168.1.20\r\na=sendonly\r\na=mid:0\r\n"
           "a=rtcp:9 IN IP4 0.0.0.0\r\na=ice-ufrag:abcd\r\na=ice-pwd:xxxxxxxxxxxxxxxxxxxxxxxx\r\n"
           "a=candidate:1 1 UDP 2130706431 192.168.1.20 51423 typ host\r\n"
           "a=candidate:2 1 UDP 1694498815 203.0.113.7 51424 typ srflx raddr 192.168.1.20 rport 51423\r\n"
           "a=candidate:3 1 UDP 16777215 198.51.100.4 60000 typ relay raddr 203.0.113.7 rport 51424\r\n"
           "a=end-of-candidates\r\n")
    salida = solo_relevo_pc(sdp)
    for propio in ("192.168.1.20", "203.0.113.7", "51423", "51424"):
        assert propio not in salida, propio


# --- los candidatos locales de un invitado: solo los de relevo (su reserva en el TURN) ---

class _Candidato:
    def __init__(self, tipo):
        self.type = tipo


def _pc_con_candidatos_locales(*tipos, roto=False):
    """La cadena de aiortc que lee `_verificar_solo_relevo`: transceiver → receiver → transport (DTLS) → transport (ICE) → gatherer."""
    gatherer = N(getLocalCandidates=lambda: [_Candidato(t) for t in tipos])
    cadena = N(receiver=N(transport=N(transport=N(iceGatherer=gatherer))))
    return N(getTransceivers=lambda: [] if roto else [cadena])


def test_verificar_solo_relevo_deja_pasar_solo_candidatos_de_relevo():
    webrtc_pc._verificar_solo_relevo(_pc_con_candidatos_locales("relay"))
    webrtc_pc._verificar_solo_relevo(_pc_con_candidatos_locales("relay", "relay"))


@pytest.mark.parametrize("tipos", [(), ("host",), ("srflx",), ("relay", "host"), ("host", "relay"), ("relay", "prflx")])
def test_verificar_solo_relevo_rechaza_cualquier_otro_candidato_o_ninguno(tipos):
    with pytest.raises(ErrorWebRTC, match="por TURN"):
        webrtc_pc._verificar_solo_relevo(_pc_con_candidatos_locales(*tipos))


def test_verificar_solo_relevo_falla_si_no_puede_mirar_por_dentro_de_aiortc():
    """Si aiortc cambió su estructura interna no se sigue a ciegas: la conexión del invitado falla."""
    with pytest.raises(ErrorWebRTC, match="por TURN"):
        webrtc_pc._verificar_solo_relevo(_pc_con_candidatos_locales("relay", roto=True))
    with pytest.raises(ErrorWebRTC, match="por TURN"):
        webrtc_pc._verificar_solo_relevo(N())


def test_aiortc_con_politica_relay_no_reune_candidatos_host_ni_srflx():
    """La política de verdad, con aiortc real: sin servidor TURN no hay ningún candidato local (y con la política `all`, sí)."""
    async def reunir(politica):
        pc = aiortc.RTCPeerConnection(aiortc.RTCConfiguration(iceServers=[], iceTransportPolicy=politica))
        pc.addTransceiver("audio", direction="sendrecv")
        await pc.setLocalDescription(await pc.createOffer())
        sdp = pc.localDescription.sdp
        await pc.close()
        return sdp
    assert "a=candidate:" not in asyncio.run(reunir(aiortc.RTCIceTransportPolicy.RELAY))
    assert "typ host" in asyncio.run(reunir(aiortc.RTCIceTransportPolicy.ALL))


def test_el_invitado_arma_su_conexion_con_la_politica_relay(banco, monkeypatch):
    """Las conexiones de invitados se arman con `iceTransportPolicy=relay` y las de la cuenta con la de siempre."""
    politicas = []
    original = aiortc.RTCPeerConnection

    def espia(configuracion=None):
        politicas.append(configuracion.iceTransportPolicy)
        return original(configuracion)
    monkeypatch.setattr(aiortc, "RTCPeerConnection", espia)
    monkeypatch.setattr(webrtc_pc, "_aiortc", None)                     # que `_cargar` vuelva a leer el módulo parchado
    receptor = banco.receptor()

    async def prueba():
        web = _pc_web()
        web.addTransceiver("audio", direction="recvonly")
        await web.setLocalDescription(await web.createOffer())
        loop = asyncio.get_running_loop()
        with pytest.raises(ErrorWebRTC):                                # sin TURN no hay candidatos de relevo: falla
            await loop.run_in_executor(None, lambda: receptor.responder(web.localDescription.sdp, [], invitacion=7))
        respuesta = await loop.run_in_executor(None, lambda: receptor.responder(web.localDescription.sdp, []))
        assert "typ host" in respuesta
        await web.close()
    try:
        correr(prueba())
    finally:
        receptor.cerrar()
        monkeypatch.setattr(webrtc_pc, "_aiortc", None)
    # la primera es la de la «web» de la prueba; después, la del invitado y la de la cuenta
    assert politicas == [aiortc.RTCIceTransportPolicy.ALL, aiortc.RTCIceTransportPolicy.RELAY,
                         aiortc.RTCIceTransportPolicy.ALL]


def test_sin_politica_de_relevo_en_aiortc_el_invitado_falla(banco, monkeypatch):
    monkeypatch.delattr(aiortc, "RTCIceTransportPolicy")
    monkeypatch.setattr(webrtc_pc, "_aiortc", None)
    receptor = banco.receptor()
    try:
        async def prueba():
            with pytest.raises(ErrorWebRTC, match="por TURN"):
                await _web(receptor, [], invitacion=7)
            assert receptor.cantidad_oyentes() == 0
        correr(prueba())
    finally:
        receptor.cerrar()
        monkeypatch.setattr(webrtc_pc, "_aiortc", None)


@pytest.fixture
def con_relevo(monkeypatch):
    """Sin un TURN de verdad la PC no consigue candidatos de relevo: para probar cupos y cortes con aiortc real se deja pasar
    (el SDP, la verificación de los candidatos locales y la política `relay`, que se prueban aparte)."""
    monkeypatch.setattr(webrtc_pc, "solo_relevo_pc", lambda sdp: sdp)
    monkeypatch.setattr(webrtc_pc, "_verificar_solo_relevo", lambda pc: None)
    # y sin la política `relay` (con ella, sin ningún candidato local, aiortc da la conexión por fallida enseguida)
    monkeypatch.setattr(webrtc_pc, "_politica_de_invitado", lambda modulos: modulos.RTCIceTransportPolicy.ALL)


def _en_hilo(funcion):
    return asyncio.get_running_loop().run_in_executor(None, funcion)


def test_el_maximo_de_invitados_por_defecto_es_tres(banco):
    assert banco.receptor()._max_invitados == 3 == webrtc_pc.MAX_INVITADOS


def test_cupo_de_invitados_rechaza_sin_sacar(banco, con_relevo):
    receptor = banco.receptor(max_invitados=2)

    async def prueba():
        webs = []
        try:
            webs.append((await _web(receptor, invitacion=7))[0])
            webs.append((await _web(receptor, invitacion=9))[0])
            with pytest.raises(ErrorWebRTC) as e:
                await _web(receptor, invitacion=9)
            assert str(e.value) == "la radio no tiene lugar para más invitados"
            assert receptor.invitados() == {7: 1, 9: 1} and receptor.cantidad_oyentes() == 2
            assert all(w.connectionState != "closed" for w in webs)
        finally:
            for web in webs:
                await web.close()
    try:
        correr(prueba())
    finally:
        receptor.cerrar()


def test_el_cupo_de_invitados_se_mira_antes_de_despertar_a_la_radio(banco, con_relevo):
    receptor = banco.receptor(max_invitados=0)
    try:
        with pytest.raises(ErrorWebRTC, match="no tiene lugar para más invitados"):
            receptor.responder(OFERTA, [], invitacion=7)
        assert banco.avisos == 0 and banco.procesos == []
    finally:
        receptor.cerrar()


def test_la_cuenta_no_saca_invitados_ni_al_reves(banco, con_relevo):
    receptor = banco.receptor(max_conexiones=2, max_invitados=2)

    async def prueba():
        webs = []
        try:
            cuenta1 = (await _web(receptor))[0]
            webs.append(cuenta1)
            webs.append((await _web(receptor, invitacion=7))[0])
            webs.append((await _web(receptor, invitacion=9))[0])
            cuenta2 = (await _web(receptor))[0]
            webs.append(cuenta2)
            assert receptor.cantidad_oyentes() == 4
            cuenta3 = (await _web(receptor))[0]          # la tercera de la cuenta saca a la más vieja DE LA CUENTA
            webs.append(cuenta3)
            assert receptor.cantidad_oyentes() == 4 and receptor.invitados() == {7: 1, 9: 1}
            assert await _en_hilo(lambda: esperar(lambda: cuenta1.connectionState in ("closed", "failed")
                                                  or cuenta1.iceConnectionState == "closed", 15))
            assert webs[1].connectionState != "closed" and webs[2].connectionState != "closed"
        finally:
            for web in webs:
                await web.close()
    try:
        correr(prueba())
    finally:
        receptor.cerrar()


def test_cortar_invitacion_cierra_solo_las_suyas(banco, con_relevo):
    receptor = banco.receptor()

    async def prueba():
        webs = []
        try:
            web7a = (await _web(receptor, invitacion=7))[0]
            web7b = (await _web(receptor, invitacion=7))[0]
            web9 = (await _web(receptor, invitacion=9))[0]
            cuenta = (await _web(receptor))[0]
            webs += [web7a, web7b, web9, cuenta]
            assert receptor.invitados() == {7: 2, 9: 1}
            await _en_hilo(lambda: receptor.cortar_invitacion(7))        # desde otro hilo, como el puente
            assert await _en_hilo(lambda: esperar(lambda: receptor.invitados() == {9: 1}, 15))
            assert receptor.cantidad_oyentes() == 2
            assert await _en_hilo(lambda: esperar(lambda: web7a.connectionState in ("closed", "failed")
                                                  or web7a.iceConnectionState == "closed", 15))
        finally:
            for web in webs:
                await web.close()
    try:
        correr(prueba())
    finally:
        receptor.cerrar()


def test_conservar_invitaciones_cierra_las_demas(banco, con_relevo):
    receptor = banco.receptor(max_invitados=5)

    async def prueba():
        webs = []
        try:
            for inv in (7, 7, 9, 11):
                webs.append((await _web(receptor, invitacion=inv))[0])
            webs.append((await _web(receptor))[0])
            await _en_hilo(lambda: receptor.conservar_invitaciones({9}))
            assert await _en_hilo(lambda: esperar(lambda: receptor.invitados() == {9: 1}, 15))
            assert receptor.cantidad_oyentes() == 2           # la de la cuenta sigue
            await _en_hilo(lambda: receptor.conservar_invitaciones(set()))
            assert await _en_hilo(lambda: esperar(lambda: receptor.invitados() == {}, 15))
            assert receptor.cantidad_oyentes() == 1
        finally:
            for web in webs:
                await web.close()
    try:
        correr(prueba())
    finally:
        receptor.cerrar()


def test_cortar_sin_conexiones_ni_loop_no_hace_nada(receptor):
    receptor.cortar_invitacion(7)
    receptor.conservar_invitaciones({1})
    assert receptor._loop is None


def test_una_oferta_de_una_invitacion_ya_cortada_se_rechaza(banco, con_relevo):
    """Un corte que llega mientras la oferta se negocia (o un poco antes) no puede dejar la conexión abierta."""
    receptor = banco.receptor()

    async def prueba():
        receptor.cortar_invitacion(7)
        with pytest.raises(ErrorWebRTC, match="la invitación terminó"):
            await _web(receptor, invitacion=7)
        assert receptor.cantidad_oyentes() == 0
    try:
        correr(prueba())
    finally:
        receptor.cerrar()


def test_vence_en_cierra_sola(banco, con_relevo):
    receptor = banco.receptor()

    async def prueba():
        web = (await _web(receptor, invitacion=7, vence_en=0.2))[0]
        otra = (await _web(receptor, invitacion=9))[0]            # sin vencimiento
        try:
            assert await _en_hilo(lambda: esperar(lambda: receptor.invitados() == {9: 1}, 5))
        finally:
            await web.close()
            await otra.close()
    try:
        correr(prueba())
    finally:
        receptor.cerrar()


def test_invitados_por_id(banco, con_relevo):
    receptor = banco.receptor()

    async def prueba():
        webs = []
        try:
            for inv in (7, 7, 9):
                webs.append((await _web(receptor, invitacion=inv))[0])
            webs.append((await _web(receptor))[0])
            assert receptor.invitados() == {7: 2, 9: 1}
            assert receptor.cantidad_oyentes() == 4              # la presencia muestra al dueño: cuentan todas
        finally:
            for web in webs:
                await web.close()
    try:
        correr(prueba())
    finally:
        receptor.cerrar()


def test_invitado_sin_relevo_falla(banco):
    """Sin TURN la respuesta no tiene ningún candidato de relevo: la oferta falla con un texto fijo y no queda nada abierto."""
    receptor = banco.receptor()
    try:
        async def prueba():
            with pytest.raises(ErrorWebRTC) as e:
                await _web(receptor, [], invitacion=7)
            assert str(e.value) == "no se pudo armar la conexión por TURN"
        correr(prueba())
        assert receptor.cantidad_oyentes() == 0 and receptor.invitados() == {}
    finally:
        receptor.cerrar()


@pytest.mark.parametrize("invitacion", [0, -3, "7", 7.0, True, [7]])
def test_una_invitacion_que_no_es_un_entero_positivo_se_rechaza(banco, invitacion):
    receptor = banco.receptor()
    try:
        with pytest.raises(ErrorWebRTC, match="invitación"):
            receptor.responder(OFERTA, [], invitacion=invitacion)
        assert banco.avisos == 0
    finally:
        receptor.cerrar()


@pytest.mark.parametrize("vence_en", [0, -1, "5", True, float("inf"), float("nan")])
def test_un_vencimiento_que_no_es_un_numero_positivo_se_rechaza(banco, vence_en):
    receptor = banco.receptor()
    try:
        with pytest.raises(ErrorWebRTC, match="vencimiento"):
            receptor.responder(OFERTA, [], invitacion=7, vence_en=vence_en)
    finally:
        receptor.cerrar()


def test_las_conexiones_de_invitados_suman_a_los_bytes_de_turn(receptor):
    conexion = _con_pc(receptor, enviados=40_000, local="relay", remoto="relay")
    conexion.invitacion = 7
    assert receptor.bytes_turn_desde_ultima() == 80_000


# --- cortes sin el lock de la fuente, y un corte que cae entre la mirada y el alta ---

def test_cortar_y_conservar_no_esperan_al_lock_de_la_fuente(receptor):
    """El lock grande lo tiene la fuente de audio mientras arranca o se relanza (segundos): un corte que llega al hilo del
    puente no puede quedar esperándolo."""
    tomado, soltar = threading.Event(), threading.Event()

    def retener():
        with receptor._lock:
            tomado.set()
            soltar.wait(10)
    hilo = threading.Thread(target=retener, daemon=True)
    hilo.start()
    assert tomado.wait(5)
    try:
        corte = threading.Thread(target=lambda: (receptor.cortar_invitacion(7), receptor.conservar_invitaciones(set())),
                                 daemon=True)
        corte.start()
        corte.join(2)
        assert not corte.is_alive()
    finally:
        soltar.set()
        hilo.join(5)


def test_un_corte_entre_la_mirada_y_el_alta_no_deja_la_conexion_abierta(receptor):
    """El corte marca la invitación y mira las conexiones sin el lock grande: una conexión que mira «no cortada» y se anota
    justo después no la ve el corte, así que el alta lo vuelve a mirar al terminar."""
    receptor._asegurar_loop()

    class CorteAlMirar(dict):
        disparado = False

        def __contains__(self, clave):
            visto = super().__contains__(clave)
            if not self.disparado:
                self.disparado = True
                receptor.cortar_invitacion(7)          # justo después de mirar y antes de anotarse
            return visto
    receptor._cortadas = CorteAlMirar()
    conexion = webrtc_pc._Conexion(PcFalso(), PistaFalsa(), 7)

    async def alta():
        with pytest.raises(ErrorWebRTC, match="la invitación terminó"):
            await receptor._registrar(conexion)
    asyncio.run_coroutine_threadsafe(alta(), receptor._loop).result(5)
    assert receptor.cantidad_oyentes() == 0
    assert conexion.tareas == [] or all(t.cancelled() or t.done() for t in conexion.tareas)


def test_una_invitacion_ya_cortada_se_rechaza_antes_de_despertar_a_la_radio(banco, receptor):
    receptor.cortar_invitacion(7)
    with pytest.raises(ErrorWebRTC, match="la invitación terminó"):
        receptor.responder("v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n", [], invitacion=7)
    assert banco.avisos == 0 and not banco.procesos
