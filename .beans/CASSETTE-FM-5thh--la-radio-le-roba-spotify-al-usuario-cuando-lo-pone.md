---
# CASSETTE-FM-5thh
title: La radio le roba Spotify al usuario cuando lo pone en esta misma PC después de escucharla
status: todo
type: bug
created_at: 2026-12-06T17:02:30Z
updated_at: 2026-12-06T17:02:30Z
---

Visto en la versión de `main` (la estable); no se sabe si sigue en la rama `cadenas-compartidas`.

**Pasos:**
1. Escuchar la radio en una emisora de Spotify.
2. Unos minutos después, en la app de Spotify, poner a reproducir en **esta misma PC** y elegir otra playlist.

**Qué pasa:** la radio toma el control y empieza a cambiar de playlist una y otra vez, igual que cuando falla al reproducir y salta de emisora. La única forma de recuperar la cuenta de Spotify es `cassette stop`.

**Qué tendría que pasar:** que la radio lo tome como que el usuario se puso a escuchar Spotify por su cuenta y le ceda el control sin volver a mandarle comandos.

**Pista:**
- Hoy, cuando Spotify suena en *otro* dispositivo, `ReproductorSpotify` lo detecta y deja de mandarle comandos (`_perdido` en `reproductor_spotify.py`, con el motivo «Spotify se está escuchando en otro dispositivo»).
- Acá el dispositivo es el mismo (Soloist en esta PC). Probablemente la radio ve una playlist o un tema que no es el de la agenda, lo toma como un fallo o un desvío, resintoniza y salta de emisora.
- Hay que distinguir un cambio hecho por el usuario en el mismo dispositivo de un fallo de reproducción, y ver la relación con la recuperación (`recuperacion.py`) y con la radio dormida (sin oyentes).
