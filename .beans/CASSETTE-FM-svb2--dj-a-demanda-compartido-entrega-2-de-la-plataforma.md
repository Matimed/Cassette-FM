---
# CASSETTE-FM-svb2
title: DJ a demanda compartido (entrega 2 de la plataforma)
status: completed
type: feature
priority: normal
created_at: 2026-12-01T14:55:25Z
updated_at: 2026-12-07T16:02:57Z
parent: CASSETTE-FM-k960
blocked_by:
    - CASSETTE-FM-iep1
---

La voz de un corte la fabrica el receptor de cualquiera que escuche la emisora (reserva el corte en el sitio, gana el primero), la publica y la usan todos; voz de la emisora, redacción de quien fabrica. Los clips viajan por las mismas piezas en R2 que las cadenas MP3 (prefijo voces/, vida corta), y cubre también las emisoras MP3 ajenas.
A grandes rasgos en docs/superpowers/specs/2026-11-26-plataforma-social-design.md (entregas siguientes); falta su diseño.



## Hecho (07/12/2026)

Diseño: docs/superpowers/specs/2026-12-06-dj-compartido-design.md. Plan: docs/superpowers/plans/2026-12-06-dj-compartido.md. Commits afe8f09..HEAD en cadenas-compartidas (PROTOCOLO 4).

- Etapa 1: el sitio es la autoridad de la agenda de las emisoras publicadas (operaciones pedido_encolado/sacado/empezo y saltar). Opción «Acepta peticiones del público» por emisora (true por defecto) y `cassette peticiones`. Tope: un pedido sin terminar por oyente y emisora, 600 s por pedido.
- Etapa 2: plan de cortes determinista (ventanas de 1 h, ids estables), config del DJ publicada (con ubicación y zona del dueño), reserva de cortes en el sitio, clips Opus en R2 (voces/, subida con tamaño firmado, nonce por reserva, limpieza a los 10 min), DJCompartido en la PC; el Planificador de antes sigue para las no publicadas o sin sitio.
- Revisión por grupo y final (Opus) con todos los hallazgos arreglados. Suites: 4334 PC, 1271 sitio (1294 con Postgres), 44 web, 98 applet.

Pendiente de prueba real: dos PCs con el sitio dev (pedido del público, saltar, voces compartidas en las dos direcciones, dueño que se cae y vuelve, R2 real, tiempos de fabricación contra el vence de 180 s).
