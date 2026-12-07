---
# CASSETTE-FM-be4g
title: 'Red de conversión: emisoras de Spotify para oyentes sin Spotify, con piezas sacadas de YouTube'
status: draft
type: feature
created_at: 2026-12-07T06:25:20Z
updated_at: 2026-12-07T06:25:20Z
parent: CASSETTE-FM-udiq
blocked_by:
    - CASSETTE-FM-hpwa
---

Idea del 07/12/2026 para que un oyente gratis (sin Premium ni cuenta de nada) escuche emisoras de Spotify desde el navegador; alternativa a la fase 3 (ap2f) si el reproductor web de Spotify no sirve. Cada tema de la agenda se busca en YouTube Music (artista, título y duración, como spotDL; el catálogo ya trae el ISRC), se baja con yt-dlp en Opus sin recodificar (~3,5 MB, segundos) y se sube a R2 como pieza; el oyente gratis la toca como una emisora MP3 (hpwa). Cada tema se convierte una vez para todos; R2 crece con temas distintos, no con oyentes (la caché rotativa de iep1 lo mantiene bajo el tope).
Decisiones del usuario: convierte **cualquier PC del grupo** que se ofrezca, no el dueño; **toda PC que publica se ofrece por defecto** (con interruptor y tope por hora/día, propuesta); el conversor es un **servicio aparte** que se prende y apaga sin tocar el resto (como el DJ u Ollama), así una instancia del usuario siempre prendida garantiza el servicio. Tiene que correr en conexión de casa: YouTube bloquea IPs de nube. No usar la cuenta Premium de YouTube del usuario para bajar (no hace falta y la expone).
Propuestas a confirmar al diseñar: cola en el sitio que asigna cada tema a una PC con plazo y reasigna; links firmados de subida solo para ese tema; el oyente gratis sigue la agenda de Spotify (corta o completa con silencio si la duración difiere) para que cortes y voces caigan igual. Riesgos: yt-dlp se rompe cada tanto; temas mal encontrados; bajar va contra las condiciones de YouTube (misma categoría que compartir MP3 por R2).
