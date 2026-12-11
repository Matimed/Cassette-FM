---
# CASSETTE-FM-fjfw
title: 'cassette-fm en macOS: registrarse, publicar y escuchar desde la web'
status: draft
type: feature
priority: deferred
created_at: 2026-12-01T01:20:41Z
updated_at: 2026-12-01T01:20:41Z
parent: CASSETTE-FM-5wge
---

Que un usuario de macOS pueda usar la plataforma social (CASSETTE-FM-k960, en las ramas `cadenas-compartidas`/`escritorio-wayland`)
como un receptor más: **registrarse, publicar sus emisoras de Spotify y escuchar las de otros desde la web**. La escucha local con
controles (algo como el applet: un ícono en la barra de menú) y las teclas multimedia vienen después. Relevamiento del 30/11/2026;
nada de esto se probó en una Mac todavía.

## Hoy

Un usuario de Mac **no puede** registrarse ni publicar: el puente al sitio central no arranca sin el bus de audio (`servicio.py`), y
el bus es `pactl`. En teoría, con `bus_audio = false` y lanzando el servicio a mano, la radio local de carpetas y Spotify podrían sonar
por los parlantes, sin red ni sueño por oyentes (sin verificar). Lo primero que lo destraba es el "puente sin audio" de CASSETTE-FM-qnx8.

## Qué ya sirve tal cual (por ser Unix; sin probar)

- Python 3.12 y el paquete; rutas de configuración (`Path.home()`, `~/.config`, `~/.local/state`, `~/.cache` vía `_xdg` en `config.py`).
- **mpv** por socket Unix (`mpv.py`, `AF_UNIX` funciona en macOS); mpv y GStreamer (con `lamemp3enc`) se instalan con Homebrew.
  Ojo: `--ao=pulse` no existe en macOS; mpv usa `coreaudio`.
- El relay, la web y el sitio central no cambian.
- El DJ (opcional): Ollama tiene versión nativa para Mac; Kokoro y Piper usan ONNX y deberían andar en Apple Silicon (verificar
  que haya wheels de `piper-tts` para macOS arm64).

## Spotify (Soloist)

- Build oficial solo para **Apple Silicon**, macOS 13+: `https://soloist-builds.spotifycdn.com/soloist_release_osx_arm64.tar.gz`.
  **No hay build para Mac con Intel**: esos usuarios quedarían sin emisoras de Spotify (y la plataforma social es solo Spotify).
- Sale por el dispositivo predeterminado (Core Audio); no se puede elegir salida (`--pipewire-device` es solo para PipeWire) ni sacar
  PCM a un pipe. El build vence a los 90 días igual que en Linux: `scripts/actualizar-soloist.sh` tiene que bajar el `.tar.gz` de Mac.
- El emparejamiento (Spotify Connect en la misma LAN, `--pair`) anda normal porque corre nativo. Por eso **no conviene Docker** en Mac:
  Docker Desktop corre en una VM con NAT y, a diferencia de WSL2 en Windows, no hay red *mirrored*; el emparejamiento casi seguro falla.
- `scripts/actualizar-soloist.sh` hoy corta si `uname -m` no es `x86_64` (en Mac es `arm64`) y la ruta de datos por defecto de Soloist
  es otra; revisar `soloist_bin` en `config.py`.

## El bus de audio: la parte nueva

En Linux el bus es un sink virtual (`radio_virtual`) con un monitor local de volumen propio, y la red graba ese sink. En macOS:

- **Opción elegida a probar: process taps de Core Audio** (macOS 14.2+; el ejemplo de referencia, AudioCap, apunta a 14.4). Se crea un
  `CATapDescription` con los procesos de la radio (Soloist, el mpv de la música y el mpv de la voz del DJ) y `muteBehavior =
  mutedWhenTapped`: **se captura su audio y deja de sonar en los parlantes**, que es justo lo que hace hoy el sink virtual. El tap se
  envuelve en un *aggregate device* para leerlo; Core Audio pide pasar el PID a `AudioObjectID`. Pide un permiso de grabación de audio
  (aparece un diálogo la primera vez).
  - Cómo leerlo: un ayudante nativo chico en Swift que escriba PCM por stdout (y el codificador lo toma como hoy toma `pulsesrc`), o el
    paquete `catap` de PyPI (envoltorio de Python; su autor advierte que Apple documenta poco el comportamiento del tap).
  - El **monitor local** (escuchar en la Mac) sería reproducir ese mismo PCM a la salida predeterminada con volumen propio, o desmutear
    el tap (`unmuted`); a definir cuando toque la escucha local.
  - Riesgos: que el mute por tap no se comporte igual en todas las versiones; que los procesos cambien de PID al reiniciarse (hay que
    rearmar el tap); que el permiso confunda al usuario.
- **Plan B: BlackHole** (driver de audio virtual libre) como salida predeterminada y GStreamer con `osxaudiosrc` sobre él. Simple, pero
  cambia la salida de todo el sistema y hay que instalar un driver.

## Lo demás que hay que portar (vía los adaptadores de CASSETTE-FM-qnx8)

- **Servicios**: systemd de usuario → **launchd** (un `.plist` por servicio en `~/Library/LaunchAgents`, `launchctl kickstart -k` para
  reiniciar). Lo usan `cassette stop/start` (`cli.py`) y el reinicio de `recuperacion.py`. Soloist lleva la clave en la línea de
  comandos (CASSETTE-FM-q2ry): no mostrar los argumentos del proceso tampoco con `launchctl print` ni `ps`.
- **Escritorio**: avisos, teclas multimedia (en Mac, Now Playing / `MPRemoteCommandCenter` con pyobjc) y atajos: implementación vacía
  al principio.
- **Instalador**: `instalar.sh` con una rama para Homebrew (`brew install python@3.12 mpv gstreamer`), Soloist de Mac, los LaunchAgents
  y el ayudante del bus; `cassette setup` debería andar igual.

## Orden sugerido

1. Puente sin audio (CASSETTE-FM-qnx8) → en Mac ya se puede registrar y publicar.
2. Spike descartable del process tap: capturar a Soloist muteado y codificarlo a MP3 con GStreamer; medir si se oye limpio y cuánta CPU usa.
3. Adaptadores de bus, servicios (launchd) y escritorio vacío; instalador con Homebrew.
4. Probar de punta a punta con alguien que tenga una Mac con Apple Silicon (en este equipo no hay Mac).

Dificultad estimada: media. El único riesgo real es la captura de audio; el resto es portar con interfaces.

Fuentes: developer.spotify.com/documentation/soloist (overview, features, reference/command-line, downloads-and-updates);
developer.apple.com/documentation/coreaudio/catapmutebehavior; github.com/insidegui/AudioCap; pypi.org/project/catap;
recall.ai/blog/core-audio-taps.
