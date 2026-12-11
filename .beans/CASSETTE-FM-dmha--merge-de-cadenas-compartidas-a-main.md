---
# CASSETTE-FM-dmha
title: Merge de cadenas-compartidas a main
status: completed
type: milestone
priority: normal
created_at: 2026-12-07T02:55:48Z
updated_at: 2026-12-11T16:27:50Z
blocked_by:
    - CASSETTE-FM-20wa
---

Hito: integrar la rama `cadenas-compartidas` en `main`. Lo que lo bloquee es obligatorio antes del merge.

Al mergear, pasar beans-web a main: `git -C ~/git/cassette-fm.git symbolic-ref HEAD refs/heads/main`, borrar `~/beans-mirrors/cassette-fm` y correr `~/.local/bin/beans-mirrors-sync.sh`.



## Estado (11/12/2026)

Fusionado: `main` = `cadenas-compartidas` en 6257334 (fast-forward, con los tests de la raíz y de `relay/` en verde), y beans-web ya sigue `main`. Queda CASSETTE-FM-avj1: pasar producción de Render al sitio central y actualizar la radio estable.



Cerrado el 11/12/2026 con la `v0.2.0` (producción en el sitio central, ver CASSETTE-FM-avj1).
