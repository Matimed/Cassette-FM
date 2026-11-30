---
# CASSETTE-FM-ysc0
title: 'Logo automático de las emisoras de Spotify: la imagen de la playlist recortada en círculo'
status: todo
type: feature
created_at: 2026-11-30T17:34:55Z
updated_at: 2026-11-30T17:34:55Z
---

Hoy una emisora de Spotify sin "icono" en estaciones.json usa el logo genérico (generico.png) en el applet, el dial y la web. La idea: si la playlist tiene imagen (Web API, GET /playlists/{id} → images), bajarla, recortarla en círculo con fondo transparente (el formato de los logos propios: PNG de 512 px, como los que deja la skill adaptar-iconos en ~/.config/cassette-fm/iconos/) y usarla como logo de la emisora.
Reglas: si la playlist no tiene imagen, sigue el genérico; un logo elegido a mano (cassette nueva --icono, cassette icono, "Examinar…" del applet) siempre manda y nunca se pisa. Hay que definir cuándo se baja (al crear con cassette nueva y/o en el rescan, y si se actualiza cuando cambia la imagen de la playlist) y que el logo publicado al sitio sea el mismo.
