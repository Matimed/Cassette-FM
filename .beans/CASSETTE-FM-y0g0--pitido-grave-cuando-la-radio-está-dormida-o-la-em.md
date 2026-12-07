---
# CASSETTE-FM-y0g0
title: Pitido grave cuando la radio está dormida o la emisora fuera del aire
status: completed
type: feature
priority: normal
created_at: 2026-12-01T15:42:18Z
updated_at: 2026-12-07T01:09:30Z
parent: CASSETTE-FM-abja
---

Hoy la misma estática significa dos cosas: sintonizando (la web la genera al cambiar de emisora, relay/web/index.html) y radio dormida o apagada (el /stream manda ruido blanco con FUENTE_ESTATICA, lan_stream.py). Idea del usuario (01/12): cuando la radio está dormida, en vez de estática, un pitido grave (no agudo, que no moleste) para distinguirlo de la sintonía. Vale para el /stream de la LAN, la web, el applet y el dial, y para las emisoras MP3 ajenas fuera del aire (docs/superpowers/specs/2026-12-01-cadenas-mp3-r2-design.md).



**Hecho (06/12/2026):** pitido de 0,3 s cada 3 s (220 Hz + 440 Hz bajito) en el stream de la LAN, el del sitio y WebRTC con la radio dormida o apagada, y en el mpv durante el fuera del aire. Falta oírlo de verdad (en el deploy).
