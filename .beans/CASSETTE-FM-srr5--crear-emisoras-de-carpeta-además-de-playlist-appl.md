---
# CASSETTE-FM-srr5
title: Crear emisoras de carpeta además de playlist (applet, CLI y demás controles)
status: in-progress
type: feature
priority: normal
created_at: 2026-12-06T15:55:51Z
updated_at: 2026-12-06T22:13:21Z
---

Hoy `cassette nueva` y el diálogo «Nueva emisora…» del applet solo crean emisoras de Spotify con un link de playlist; las de carpeta se agregan a mano en estaciones.json. Que el applet y todo comando o control parecido (CLI, control de Wayland, dial, API) dejen elegir entre una carpeta de música (selector de carpeta en el applet; ruta en la CLI) y una playlist de Spotify, con la misma voz, idioma e ícono. Ahora que las emisoras de carpeta también se comparten en la cadena (CASSETTE-FM-iep1), crearlas tiene que ser igual de fácil que las de Spotify.
