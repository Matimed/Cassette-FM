---
# CASSETTE-FM-ntqx
title: Escuchar tu receptor desde la web por WebRTC
status: in-progress
type: feature
priority: normal
created_at: 2026-12-01T14:55:17Z
updated_at: 2026-12-07T00:09:48Z
parent: CASSETTE-FM-k960
---

El audio de tu PC llega a tu navegador o celular por WebRTC directo (aiortc en la PC), con el sitio solo como señalización y solo entre aparatos de la misma cuenta; STUN gratis de Cloudflare y su TURN (1.000 GB/mes gratis) para CGNAT. Saca el audio del tráfico de Render y baja la latencia de ~15 s a <1 s. El stream por el relay queda de respaldo.
Probar antes de diseñar: audio con la pantalla bloqueada en iOS y calidad del Opus de aiortc para música. Relevamiento: docs/relevamiento/piezas-r2-y-webrtc.md.
