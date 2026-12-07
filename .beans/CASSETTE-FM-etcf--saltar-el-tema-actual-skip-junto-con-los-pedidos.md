---
# CASSETTE-FM-etcf
title: Saltar el tema actual (skip), junto con los pedidos
status: completed
type: feature
priority: normal
created_at: 2026-11-14T05:25:16Z
updated_at: 2026-12-07T01:42:56Z
parent: CASSETTE-FM-80sa
---

Opción de saltar el tema que suena. Se hace junto con los pedidos al DJ (Etapa 7): saltar cambia la agenda de la estación, así que anula automáticamente las intervenciones futuras reservadas de esa emisora (Planificador.al_rescan / Locutor.descartar_estacion ya hacen eso para cambios de agenda). Pedido del usuario el 14/11.



**Hecho (06/12/2026):** plan en `docs/superpowers/plans/2026-12-06-saltar-tema.md`, commits a77e822..HEAD. `cassette saltar`/`skip`, `POST /saltar` (local y LAN), orden `saltar` del sitio, botón y tecla `s` en la web, ítem del applet y tecla `s` en los diales. Falta probarlo con la radio real (sobre todo Spotify).
