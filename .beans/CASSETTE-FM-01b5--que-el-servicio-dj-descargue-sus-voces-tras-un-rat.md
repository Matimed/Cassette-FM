---
# CASSETTE-FM-01b5
title: Que el servicio DJ descargue sus voces tras un rato sin pedidos
status: completed
type: feature
priority: normal
created_at: 2026-11-21T02:25:12Z
updated_at: 2026-12-07T02:24:48Z
---

Con la radio dormida (sin oyentes) cassette-dj sigue ocupando ~1 GB de RAM con las voces cargadas; hoy solo cassette stop lo libera. Descargar modelos y voces tras un rato sin pedidos y recargarlos al volver uno (la radio despierta y el planificador vuelve a pedir). Idea que quedó fuera de CASSETTE-FM-ta67.



**Cerrada (06/12/2026):** ya cubierta por la descarga por inactividad del sintetizador (desde el 13/11, con `malloc_trim`). Medido con la radio dormida: cassette-dj 15 MB, el contenedor de Ollama 12 MB y ningún modelo cargado.
