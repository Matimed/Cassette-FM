# Escuchar tu receptor desde la web por WebRTC (CASSETTE-FM-ntqx)

**Objetivo:** la web escucha el audio de tu receptor por WebRTC directo desde la PC (aiortc), con el sitio solo como
señalización y solo entre aparatos de la misma cuenta. Saca el audio del tráfico de Render y baja la latencia de
~15 s a menos de 1 s. El stream MP3 por el sitio (`/api/escuchar`) queda de respaldo y no cambia.

**Lo medido (06/12/2026):** aiortc 1.17.2 codifica Opus **estéreo a 96 kbps, 48 kHz** (alcanza para música). El
navegador decodifica en mono si el SDP no dice `stereo=1`: la web lo agrega al `fmtp` de Opus de su oferta.

**Lo que depende del usuario y no frena la tarea:**
- **TURN de Cloudflare** (1.000 GB/mes gratis): hace falta su cuenta. El sitio lo usa si están `CF_TURN_KEY_ID` y
  `CF_TURN_API_TOKEN` en el entorno; sin ellas, solo STUN (`stun:stun.cloudflare.com:3478`). Con CGNAT (datos móviles)
  sin TURN la conexión puede no armarse: la web cae sola al stream.
- **iOS con la pantalla bloqueada**: sin probar. Hasta probarlo, en iOS (iPhone/iPad, también iPadOS que se presenta
  como Mac con pantalla táctil) la web sigue usando el stream. Una constante `WEBRTC_EN_IOS = false` en `social.js` lo
  habilita después.

## Diseño

**Señalización sin trickle**, en un solo pedido: la web arma la oferta, espera a juntar sus candidatos
(`iceGatheringState === "complete"`, tope 3 s) y hace `POST /api/webrtc {sdp}`. El sitio la pasa al receptor elegido
como una orden más (`receptor.orden("webrtc", sdp=…)`, como `sintonizar`), la PC contesta `{ok, sdp}` con la respuesta
ya con sus candidatos, y el sitio se la devuelve a la web. Antes, `GET /api/webrtc/ice` le da a la web los
`iceServers`. La PC recibe los mismos `iceServers` dentro de la orden.

**Seguridad:**
- El sitio solo acepta la orden de una sesión de la cuenta dueña del receptor (`_receptor(request)` ya lo hace) y la
  limita: SDP de texto, ≤ 16 KB, y 10 ofertas por minuto por cuenta (usar `relay/cassette_relay/intentos.py` si sirve).
- La PC valida lo mismo (texto, ≤ 16 KB, que empiece con `v=0`), acepta como mucho 4 conexiones WebRTC a la vez (la
  más vieja se cierra si llega una quinta), solo agrega una pista de audio `sendonly` y no acepta canales de datos.
  Si la oferta no tiene audio, error.
- Los `iceServers` que llegan del sitio se validan (lista ≤ 4, URLs `stun:`/`turn:`/`turns:`, textos cortos).
- Las credenciales de TURN se generan en el sitio por pedido con la API de Cloudflare (vencen en 1 h). La clave nunca
  sale del sitio ni se loguea.

**El audio en la PC** (`src/cassette_fm/webrtc_pc.py`, nuevo):
- Un hilo con su propio loop de asyncio para aiortc. `responder(sdp, ice_servers, timeout=10) -> str` (bloqueante,
  lo llama el puente) corre la negociación en ese loop.
- La pista (`MediaStreamTrack` de audio) lee PCM de un GStreamer propio: `pulsesrc device=<bus>.monitor` con la radio
  prendida y `audiotestsrc wave=white-noise volume=0.05` apagada, igual que `lan_stream.comando_gst`, pero a
  `audio/x-raw,format=S16LE,rate=48000,channels=2 ! fdsink`. Cuadros de 20 ms (960 muestras, 3840 bytes) como
  `av.AudioFrame` con `pts` creciente. Un solo GStreamer compartido por todas las conexiones (como el `Difusor`), que
  arranca con la primera y para con la última. Al cambiar la fuente (`revisar_fuente`, mismo criterio que
  `Difusores`), se relanza.
- **Oyentes:** cada conexión WebRTC abierta cuenta como oyente de la red: `radio.oyentes_red` suma los de los difusores
  y los de WebRTC, y al abrirse una llama a `radio.despertar_para_red` (como `al_conectarse` del `Difusor`). Al pasar a
  `failed`/`closed`, o 30 s en `disconnected`, se cierra y deja de contar.
- **aiortc opcional:** extra `webrtc = ["aiortc>=1.9"]` en `pyproject.toml`. Si no se puede importar, la PC contesta
  `{ok: false, error: "esta PC no tiene WebRTC (falta aiortc)"}` y la web usa el stream. Los instaladores
  (`instalar.sh` o el script que haga `uv sync`/`pip install`) instalan el extra; si falla, siguen sin él.
- La PC anuncia `webrtc: true` en su estado (`_CAMPOS` de `lan_server.py`) cuando aiortc está y hay bus. La web solo
  intenta WebRTC si el receptor lo anuncia.

**El sitio** (`relay/cassette_relay/`):
- `api.py`: `GET /api/webrtc/ice` → `{"iceServers": [...]}`; `POST /api/webrtc` → orden `webrtc` al receptor
  elegido (con `?pc=` como las demás). Las credenciales de TURN, en un módulo `turn.py` (`aiohttp` a
  `https://rtc.live.cloudflare.com/v1/turn/keys/{id}/credentials/generate-ice-servers` con `{"ttl": 3600}`; caché de
  30 min; si falla, solo STUN y un warning sin la clave).
- `receptores.py`: la orden `webrtc` es como `sintonizar`, con su propio timeout (15 s).
- `config.py` del relay: las dos variables nuevas, opcionales.

**La web** (`relay/web/index.html`, `social.js`):
- `social.js`: `usarWebrtc(radio, navegador)` (el receptor anuncia `webrtc`, hay `RTCPeerConnection`, y no es iOS salvo
  `WEBRTC_EN_IOS`), `conStereo(sdp)` (agrega `stereo=1;sprop-stereo=1` al `a=fmtp` del payload de Opus, o crea la
  línea), `esIos(navigator)`. Con tests.
- Al darle play: si `usarWebrtc`, `RTCPeerConnection({iceServers})`, `addTransceiver("audio", {direction: "recvonly"})`,
  oferta con `conStereo`, `POST /api/webrtc`, `setRemoteDescription`. La pista va a un `<audio>` (`srcObject`). Si en
  8 s no está `connected`, o falla, se cierra y se usa el stream como hoy. Si se cae a mitad (`failed`, o
  `disconnected` más de 5 s), un intento de reconexión WebRTC y después el stream.
- El vigía de `crearVigia` (0na2) sigue valiendo para el stream. Para WebRTC alcanza con el estado de la conexión; al
  cambiar de red (`online`, `connection.change`) se rehace la conexión (como `reconectar()`).
- Pausa = cerrar la conexión (deja de ser oyente). Volumen y mute, sobre el `<audio>`.
- Un indicador discreto de por dónde llega («directo» / «por el sitio») en el lugar donde hoy se ve la calidad.
- La calidad (`?calidad=`) no aplica a WebRTC (Opus 96k fijo). El selector queda para el stream.

## Grupos

1. **PC:** `webrtc_pc.py` + orden `webrtc` en `puente_sitio.py` + oyentes + `webrtc` en el estado + extra y
   instaladores. Tests con aiortc instalado en el venv de dev (agregarlo a `dev`): una negociación real
   PC ↔ `RTCPeerConnection` de aiortc en el mismo proceso, con un GStreamer falso que da silencio, que reciba cuadros
   estéreo de 48 kHz.
2. **Sitio y web:** rutas, `turn.py`, límites, web y `social.js`. Tests del relay y de JS.

## Verificación

- Las suites (`uv run pytest -q`, `node --test applet/tests relay/web/tests`).
- Prueba real yo mismo, con la instancia de prueba de la notebook y el sitio dev (después del deploy de `:dev`): un
  cliente aiortc (o Chromium headless) que haga de web, se conecte por `/api/webrtc` y reciba audio con la radio prendida.
- Las del usuario, al final: el teléfono en wifi y en datos (sin TURN puede caer al stream), e iOS con la pantalla
  bloqueada antes de poner `WEBRTC_EN_IOS = true`.
