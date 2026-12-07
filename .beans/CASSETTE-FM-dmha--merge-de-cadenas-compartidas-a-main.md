---
# CASSETTE-FM-dmha
title: Merge de cadenas-compartidas a main
status: todo
type: milestone
created_at: 2026-12-07T02:55:48Z
updated_at: 2026-12-07T02:55:48Z
blocked_by:
    - CASSETTE-FM-20wa
---

Hito: integrar la rama `cadenas-compartidas` en `main`. Lo que lo bloquee es obligatorio antes del merge.

Al mergear, pasar beans-web a main: `git -C ~/git/cassette-fm.git symbolic-ref HEAD refs/heads/main`, borrar `~/beans-mirrors/cassette-fm` y correr `~/.local/bin/beans-mirrors-sync.sh`.
