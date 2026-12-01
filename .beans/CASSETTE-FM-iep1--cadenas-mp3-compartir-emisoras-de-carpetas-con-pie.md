---
# CASSETTE-FM-iep1
title: 'Cadenas MP3: compartir emisoras de carpetas con piezas en R2'
status: todo
type: feature
created_at: 2026-12-01T14:55:17Z
updated_at: 2026-12-01T14:55:17Z
parent: CASSETTE-FM-k960
---

Las emisoras de carpetas también se publican: el dueño sube a demanda los próximos temas (Opus 96 kbps) a un bucket privado de Cloudflare R2 con links firmados por el sitio, y cada oyente los baja y los toca con su mpv en el segundo de la agenda. Render solo orquesta; el audio no pasa por él. Caché con tope (9 GB) y borrado de lo menos usado, índice en memoria persistido en Neon en tandas.
Diseño: docs/superpowers/specs/2026-12-01-cadenas-mp3-r2-design.md. Relevamiento (precios de R2 y Neon): docs/relevamiento/piezas-r2-y-webrtc.md.
