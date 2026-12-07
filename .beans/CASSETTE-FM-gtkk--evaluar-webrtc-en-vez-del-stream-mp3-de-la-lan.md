---
# CASSETTE-FM-gtkk
title: Evaluar WebRTC en vez del stream MP3 de la LAN
status: draft
type: task
priority: normal
created_at: 2026-12-07T01:12:42Z
updated_at: 2026-12-07T03:23:21Z
parent: CASSETTE-FM-abja
blocked_by:
    - CASSETTE-FM-ntqx
---

Una vez probado CASSETTE-FM-ntqx en uso real: que el receptor de la LAN (lan_receiver con mpv, el modo remoto del applet) reciba el audio por WebRTC, con la señalización directa en el servidor de la LAN (sin el sitio). Ventajas: menos de 1 s de latencia y Opus estéreo de 96 kbps.
Contras: el receptor necesitaría aiortc/PyAV (hoy lan_receiver es solo biblioteca estándar + mpv), y el codificador MP3 sigue haciendo falta para el stream del sitio (respaldo de iOS y de CGNAT), así que no se ahorra ese código. Alternativa intermedia: lan_receiver usa WebRTC si tiene aiortc y, si no, el MP3.



**Decisión (06/12/2026):** opción A. No se toca la LAN hasta probar WebRTC (ntqx). Si anda bien, el servidor de la LAN ofrece WebRTC directo (sin el sitio) y el receptor lo usa si tiene aiortc; si no, sigue con el MP3. Revisar junto con CASSETTE-FM-hpwa, que puede cambiar el enfoque.



07/12/2026: hpwa pasó a la etapa 10 (CASSETTE-FM-udiq); esta decisión se revisa ahí.
