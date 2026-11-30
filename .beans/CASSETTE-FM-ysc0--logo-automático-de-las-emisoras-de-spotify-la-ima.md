---
# CASSETTE-FM-ysc0
title: 'Logo automático de las emisoras de Spotify: la imagen de la playlist recortada en círculo'
status: todo
type: feature
created_at: 2026-11-30T17:34:55Z
updated_at: 2026-11-30T21:00:00Z
---

Hoy una emisora de Spotify sin "icono" en estaciones.json usa el logo genérico (generico.png) en el applet, el dial y la web. La idea: si la playlist tiene imagen (Web API, GET /playlists/{id} → images), bajarla, recortarla en círculo con fondo transparente (el formato de los logos propios: PNG de 512 px, como los que deja la skill adaptar-iconos en ~/.config/cassette-fm/iconos/) y usarla como logo de la emisora.
Reglas: si la playlist no tiene imagen, sigue el genérico; un logo elegido a mano (cassette nueva --icono, cassette icono, "Examinar…" del applet) siempre manda y nunca se pisa. Decisiones del usuario (30/11):
- Se baja al crear la emisora (cassette nueva) y se vuelve a mirar en cada rescan: mientras la emisora no tenga un logo puesto a mano, se mantiene sincronizado con la imagen de la playlist (si la cambian, el rescan trae la nueva).
- Si el usuario puso un logo a mano, ese queda para siempre: aunque cambie la imagen de la playlist, no se toca. Hace falta distinguir en estaciones.json un logo manual de uno automático (p. ej. el automático no se escribe en "icono" sino en la caché, o se marca como tal).
- Es el logo que se publica al sitio: el mismo que ven el applet, el dial y la web de todos (y las PCs que sintonizan la emisora como ajena).
