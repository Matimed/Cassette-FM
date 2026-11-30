---
# CASSETTE-FM-ch52
title: 'Primera entrega del sitio central: cuentas, cadenas publicadas, emisoras ajenas, presencia, web y dial con cadenas'
status: in-progress
type: feature
priority: normal
created_at: 2026-11-27T03:48:26Z
updated_at: 2026-11-30T03:14:19Z
parent: CASSETTE-FM-k960
---

Relay de varios usuarios con Postgres (registro desde la PC con código del grupo, link de un solo uso para la web y para sumar PCs, administrador), protocolo v2 del puente (cadena, agenda en vivo, estado del receptor), sintonizar emisoras ajenas con la cuenta propia (sin voces), presencia, web con Ahora y cadenas, corte de audio al 95 % del tráfico del mes, API local con la forma del sitio, dial con una tira por cadena (rodillo cíclico) y menú del applet por cadenas.
Sin compatibilidad con el modo de un solo usuario ([nube], claves). Detalle en §1–§8 del diseño.



**Avance (29/11):** plan 1 (sitio central y publicación, `docs/superpowers/plans/2026-11-27-sitio-central-y-publicacion.md`) implementado y probado en real: sitio de desarrollo en Render (`:dev`) con Neon, instancia de desarrollo en paralelo (`docs/prueba-sitio-dev.md`): registro, publicación, login web, escucha, cambio de emisora y reinicio del sitio con la cadena persistida. Faltan los planes 2 (receptor: emisoras ajenas, presencia, API local, LAN), 3 (web social: mostrar por qué una emisora no suena, tráfico) y 4 (applet y dial con cadenas).


## Avance (29/11, tarde)

Plan 2 (receptor: emisoras ajenas, presencia, API local/CLI/LAN con la forma del sitio) implementado en la rama `cadenas-compartidas` (47709de..0550b45), con revisión por grupo de tareas y revisión final de la rama. Suite: 3201 pasan, 16 saltados. Falta la prueba en real con una segunda cuenta (parte E de `docs/prueba-sitio-dev.md`) y subir la imagen `:dev` del sitio.

Diferido de la revisión final:
- Antes del plan 3: tope de tráfico en bytes para `pedir_emisora` (o respuesta cacheada) y no mandar avisos de agenda a receptores apagados ni a otras PCs de la misma cuenta que tocan su copia local.
- Plan 4: `/status` de la LAN sin `usuario` (el applet no distingue una ajena de una propia con el mismo nombre).
- Un test integrado puente + Ajenas + Radio real + ReproductorSpotify con control falso.
- `siguiente`/`anterior` pedidos desde el sitio sobre una ajena esperan 10 s (no 7) al pedir la emisora.


## Avance (30/11)

Plan 3 (la web social) implementado en `cadenas-compartidas` (aab6e55..4d72556), con revisión por grupo de tareas y revisión final: Ahora, todas las cadenas con presencia, página `/<usuario>`, el dial con la cadena de lo que suena, elegir la PC receptora, uso del mes y el motivo de por qué no suena; el sitio cuenta lo que manda a las PCs, tope de 30 MB/hora por PC en catálogos y sin avisos a radios dormidas. Suite: 3229 pasan, 16 saltados; node 10/10. Falta subir `:dev` y la parte F de `docs/prueba-sitio-dev.md` (con sesión real).

Diferido de la revisión final del plan 3:
- Tope diario de bytes de `pedir_emisora` (hoy 30 MB/hora acota la velocidad, no el mes).
- `/{usuario}` le sirve la página (45 KB) a cualquier bot que pruebe rutas.
- Con la PC elegida desconectada, ninguna figura como "la que escuchás" (solo se aclaró en `docs/uso.md`).
- `test_el_hilo_arranca_y_se_detiene_sin_dejar_hilos` (planificador) falló una vez bajo carga.
