---
# CASSETTE-FM-p6ha
title: 'Fase 2: emisoras MP3 en el iPhone'
status: todo
type: feature
created_at: 2026-12-07T03:23:21Z
updated_at: 2026-12-07T03:23:21Z
parent: CASSETTE-FM-udiq
blocked_by:
    - CASSETTE-FM-hpwa
---

Safari en iOS no toca de forma confiable Ogg Opus en <audio>, y el formato no se cambia (decisión del usuario). Camino propuesto: decodificar las piezas en la página (decodificador WASM de Ogg Opus + Web Audio). Verificar primero en un iPhone real que el audio siga con la pantalla bloqueada (Web Audio suele cortarse). Si no alcanza: una app nativa como opción (registrar la decisión acá).
