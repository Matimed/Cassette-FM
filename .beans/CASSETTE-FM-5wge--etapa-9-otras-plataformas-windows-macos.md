---
# CASSETTE-FM-5wge
title: 'Etapa 9: Otras plataformas (Windows, macOS)'
status: todo
type: epic
created_at: 2026-12-01T01:08:57Z
updated_at: 2026-12-01T01:08:57Z
---

cassette-fm corre solo en Linux (probado en Linux Mint/Cinnamon; Wayland en CASSETTE-FM-cm0m). Esta épica junta lo necesario para que
otros sistemas (Windows, macOS) puedan usar la plataforma social (CASSETTE-FM-k960, en la rama `cadenas-compartidas`/`escritorio-wayland`):
registrarse, publicar emisoras de Spotify y escuchar las de otros desde la web. La escucha local y la interfaz de escritorio vienen después.

Relevamiento del 30/11/2026 (sesión de Claude Code). Lo que ata el código a Linux:

- **Bus de audio** (`audio_router.py`): sink virtual `radio_virtual` con `pactl` y captura con `pulsesrc` (`lan_stream.py`). Es lo más
  difícil de portar y hoy es requisito del puente al sitio central (`servicio.py`: "el puente al sitio central necesita el bus de audio").
- **mpv por socket Unix** (`mpv.py`, `AF_UNIX`); en Windows mpv usa named pipes (`\\.\pipe\...`).
- **systemd de usuario**: arranque con la sesión, `cassette stop/start` (`cli.py`) y el reinicio de `recuperacion.py`.
- **Escritorio**: MPRIS, `GrabMediaPlayerKeys`, atajos con `gsettings`, applet de Cinnamon, `notify-send`.
- **Soloist** (doc oficial leída el 30/11): hay builds para Linux x86_64/arm64/arm32, **Windows x86_64**
  (`soloist_release_windows_x86_64.zip`) y **macOS Apple Silicon** (`soloist_release_osx_arm64.tar.gz`, macOS 13+; nada para Intel).
  Sale siempre por el dispositivo predeterminado del sistema (WASAPI / Core Audio); el único flag para elegir salida es
  `--pipewire-device`, solo con PipeWire. No saca PCM a un pipe. Emparejar es solo por Spotify Connect en la misma LAN (`--pair`).
