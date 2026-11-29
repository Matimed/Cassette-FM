---
# CASSETTE-FM-ch52
title: 'Primera entrega del sitio central: cuentas, cadenas publicadas, emisoras ajenas, presencia, web y dial con cadenas'
status: in-progress
type: feature
priority: normal
created_at: 2026-11-27T03:48:26Z
updated_at: 2026-11-29T08:06:18Z
parent: CASSETTE-FM-k960
---

Relay de varios usuarios con Postgres (registro desde la PC con código del grupo, link de un solo uso para la web y para sumar PCs, administrador), protocolo v2 del puente (cadena, agenda en vivo, estado del receptor), sintonizar emisoras ajenas con la cuenta propia (sin voces), presencia, web con Ahora y cadenas, corte de audio al 95 % del tráfico del mes, API local con la forma del sitio, dial con una tira por cadena (rodillo cíclico) y menú del applet por cadenas.
Sin compatibilidad con el modo de un solo usuario ([nube], claves). Detalle en §1–§8 del diseño.



**Avance (29/11):** plan 1 (sitio central y publicación, `docs/superpowers/plans/2026-11-27-sitio-central-y-publicacion.md`) implementado y probado en real: sitio de desarrollo en Render (`:dev`) con Neon, instancia de desarrollo en paralelo (`docs/prueba-sitio-dev.md`): registro, publicación, login web, escucha, cambio de emisora y reinicio del sitio con la cadena persistida. Faltan los planes 2 (receptor: emisoras ajenas, presencia, API local, LAN), 3 (web social: mostrar por qué una emisora no suena, tráfico) y 4 (applet y dial con cadenas).
