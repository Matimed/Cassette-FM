---
# CASSETTE-FM-5thh
title: La radio le roba Spotify al usuario cuando lo pone en esta misma PC después de escucharla
status: completed
type: bug
priority: normal
created_at: 2026-12-06T17:02:30Z
updated_at: 2026-12-06T22:01:34Z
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


## Causa y arreglo (06/12/2026)

**Causa, confirmada en el journal de la radio estable:**
- La app de Spotify de esta PC es otro dispositivo, distinto de Soloist. Al tomarla, la radio recibe `device_changed` inactivo y falla con «otro dispositivo».
- `Radio._al_fallar` lo trataba como una falla más y pasaba a otra emisora. Si era de Spotify, su `play` por Soloist le volvía a sacar la cuenta al usuario.
- Como esa emisora sonaba, `_probando_otra` se rearmaba, así que cada vez que el usuario retomaba se repetía.
- Casos en el journal:
  - 30/11 22:04: Happy Eighties → Más Gasolina F.M. → Pop Hits F.M.
  - 05/12 21:47: Whisper F.M. → Xcelerate F.M.

**Arreglo (f9ac754):**
- Con el motivo `OTRO_DISPOSITIVO` (constante en `reproductor_spotify.py`), la radio se apaga y avisa. No prueba otra emisora ni pide el reinicio.
- Es lo que decía el diseño de la etapa 4.
- Tests en `tests/test_radio.py`.

**Queda afuera:** con la radio apagada, un oyente de la red que se conecte la despierta (`despertar_para_red`) y vuelve a sintonizar. Es lo esperado: lo pide alguien.

**Pendiente:** el arreglo está en `cadenas-compartidas` y llega a la radio estable con el merge a `main`.
