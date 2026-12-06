---
# CASSETTE-FM-lc3r
title: 'Oyentes sin Spotify Premium: emisoras de Spotify visibles pero deshabilitadas'
status: todo
type: feature
created_at: 2026-12-06T16:10:22Z
updated_at: 2026-12-06T16:10:22Z
parent: CASSETTE-FM-k960
---

Un oyente sin Spotify Premium, o sin Soloist instalado, puede escuchar todas las emisoras MP3 de las cadenas, que no necesitan Spotify (CASSETTE-FM-iep1). Las de Spotify no puede tocarlas. Hoy las ve igual que las demás y, si las elige, la radio falla.

**Lo que se quiere:** que esas emisoras se sigan viendo pero no se puedan sintonizar. Que se note claro:
- el nombre en gris;
- el logo en blanco y negro;
- un aviso del tipo «Solo disponible con una cuenta de Spotify Premium».

Tiene que verse así en el applet, el dial (logos y terminal), la web, el control de Wayland y la CLI (`cassette cadenas`, y `tune` con un mensaje claro en vez de un error).

**Lo que ya hay:** la cadena publicada lleva el tipo de cada emisora (`catalogo.tipo`: `mp3` o `spotify`, en `publicacion._tipo`).

**Lo que falta:**
- que cada PC sepa y diga si puede tocar Spotify: `[spotify] activo`, Soloist instalado y la cuenta Premium;
- que el receptor lo informe al sitio, así la web elige cómo mostrar las emisoras según la PC que escucha.

**Hay que decidir:**
- si una PC sin Spotify puede tener emisoras propias de Spotify (seguramente no: no tiene forma de crearlas);
- qué pasa si Premium se vence con una emisora de Spotify sonando: pasa a fuera del aire con el mismo aviso.
