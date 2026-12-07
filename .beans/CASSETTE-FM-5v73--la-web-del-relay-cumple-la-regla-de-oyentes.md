---
# CASSETTE-FM-5v73
title: La web del relay cumple la regla de oyentes
status: completed
type: feature
priority: normal
created_at: 2026-11-21T02:25:14Z
updated_at: 2026-12-07T01:10:46Z
parent: CASSETTE-FM-abja
blocked_by:
    - CASSETTE-FM-ta67
---

Pausar, cerrar la reproducción o poner el volumen de la radio en 0 en la web cierra la conexión de audio (que es lo que cuenta como oyente), y subirlo desde 0 la reabre. Diseño: docs/superpowers/specs/2026-11-20-radio-por-oyentes-design.md (sección Qué es un oyente).



**Hecho (06/12/2026):** la pausa con el botón, la barra o `mediaSession` ya cerraba el audio. Ahora también el volumen en 0 (y subirlo desde 0 lo reabre, si se cerró por el volumen) y una pausa que no hizo la página (controles del sistema, llamada, auriculares). Al escuchar con el volumen en 0 arranca en 50. Falta probarlo en el teléfono.
