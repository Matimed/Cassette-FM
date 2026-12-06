---
# CASSETTE-FM-srr5
title: Crear emisoras de carpeta además de playlist (applet, CLI y demás controles)
status: completed
type: feature
priority: normal
created_at: 2026-12-06T15:55:51Z
updated_at: 2026-12-06T22:28:17Z
---

Hoy `cassette nueva` y el diálogo «Nueva emisora…» del applet solo crean emisoras de Spotify con un link de playlist; las de carpeta se agregan a mano en estaciones.json. Que el applet y todo comando o control parecido (CLI, control de Wayland, dial, API) dejen elegir entre una carpeta de música (selector de carpeta en el applet; ruta en la CLI) y una playlist de Spotify, con la misma voz, idioma e ícono. Ahora que las emisoras de carpeta también se comparten en la cadena (CASSETTE-FM-iep1), crearlas tiene que ser igual de fácil que las de Spotify.



## Hecho (06/12/2026)

Plan: `docs/superpowers/plans/2026-12-06-emisoras-de-carpeta.md`, commits 0ec53d2..b4db684.
- `cassette nueva NOMBRE ORIGEN` acepta el link de una playlist o la ruta de una carpeta con música. La carpeta se guarda absoluta y se valida sin escanear todo. Si otra emisora ya usa esa carpeta, avisa y la crea igual.
- El asistente acepta una carpeta en el paso de la primera emisora.
- El modal del applet tiene la fila «Origen» con el botón «Carpeta…» (zenity).
- Docs actualizados.

Lo implementó un Sonnet, lo revisó otro Sonnet y sus arreglos están incluidos. Suite: 4069 pasan, node 103/103.

Wayland y la web siguen en CASSETTE-FM-v040. El asistente sin Spotify queda anotado en CASSETTE-FM-lc3r.
