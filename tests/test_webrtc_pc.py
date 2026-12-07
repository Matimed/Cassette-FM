import asyncio
import io
import logging
import threading
import time

import pytest

from cassette_fm import webrtc_pc
from cassette_fm.lan_stream import CodificadorNoDisponible, FUENTE_ESTATICA, FUENTE_MONITOR
from cassette_fm.webrtc_pc import (BYTES_CUADRO, ErrorWebRTC, ReceptorWebRTC, SIN_WEBRTC, comando_gst, validar_ice_servers,
                                   validar_oferta)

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


async def _web(receptor, ice_servers=None):
    """Una «web»: un RTCPeerConnection de aiortc que ofrece recibir audio y negocia contra el receptor."""
    web = _pc_web()
    web.addTransceiver("audio", direction="recvonly")
    pistas = asyncio.Queue()
    web.on("track", pistas.put_nowait)
    await web.setLocalDescription(await web.createOffer())
    loop = asyncio.get_running_loop()
    respuesta = await loop.run_in_executor(None, lambda: receptor.responder(web.localDescription.sdp, ice_servers))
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
