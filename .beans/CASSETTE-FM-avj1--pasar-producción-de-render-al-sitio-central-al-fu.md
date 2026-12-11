---
# CASSETTE-FM-avj1
title: Pasar producción de Render al sitio central al fusionar en main
status: completed
type: task
priority: normal
created_at: 2026-12-11T15:50:34Z
updated_at: 2026-12-11T16:27:50Z
parent: CASSETTE-FM-k960
blocking:
    - CASSETTE-FM-dmha
---

Producción (`cassette-fm` en Render) se construye desde `main` con el Blueprint del `render.yaml` y sigue con el relay de la v0.1.0 (`INGEST_TOKEN`, `MASTER_PASSWORD`). Al fusionar `cadenas-compartidas`:

- Antes del push a `main`: *Auto-Deploy* en *Off* en `cassette-fm`, para que no despliegue el sitio nuevo sin claves.
- Base de Neon para producción; en *Environment* de `cassette-fm`, `CODIGO_GRUPO`, `ADMIN_PASSWORD` y `DATABASE_URL` (más `S3_*` y `CF_TURN_*` si producción comparte carpetas y usa TURN); sacar `INGEST_TOKEN` y `MASTER_PASSWORD`, también del `render.yaml`.
- Blueprint a la rama `main` (*Blueprint* → *Settings*); desplegar y volver *Auto-Deploy* a *On Commit*.
- Actualizar la radio estable (`~/.local/share/cassette-fm/estable`, y la notebook) a la versión nueva y registrarla en el sitio de producción.
- beans-web a `main` (ver CASSETTE-FM-dmha).



Las claves de producción viven en `~/.config/cassette-fm/sitio-prod.env` (modo 600, fuera del repo; creado el 11/12/2026 con `CODIGO_GRUPO` y `ADMIN_PASSWORD` generados). La base de Neon de producción ya existe; su `DATABASE_URL` va en ese archivo.



## Hecho (11/12/2026)

Producción recreada desde el Blueprint y desplegada con el sitio nuevo (base de Neon propia, TURN compartido con dev: topes 150 y 50 GB). Radio estable de esta PC actualizada a `main` (respaldo en `~/.local/share/cassette-fm/estable/respaldo/2026-12-11-antes-de-main/`, sin `[nube]` en `config.toml`) y registrada como `matimed`; el puente publica las 14 emisoras. La notebook tiene el applet nuevo apuntando a la estable (`:8765`). Queda `cassette spotify login` (el permiso de Premium es de una versión vieja).
