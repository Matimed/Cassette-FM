---
# CASSETTE-FM-4iil
title: Evaluar el pase del sitio central de Render a OVHcloud
status: todo
type: task
priority: normal
created_at: 2026-11-27T02:36:35Z
updated_at: 2026-11-27T03:48:26Z
parent: CASSETTE-FM-k960
---

El relay va a pasar a ser el sitio central de varios usuarios (cadenas, presencia, voces y audio de cada receptor), y Render gratis incluye solo 5 GB de tráfico por mes (al pasarse sin tarjeta suspende todo hasta fin de mes).
Decisión del 26/11: seguir en Render y evaluar el pase cuando la plataforma ande o se agote el límite. Candidato: OVHcloud VPS-1 (~US$ 4,54/mes, tráfico ilimitado, 4 GB); alternativa DigitalOcean US$ 6. Antes de contratar: IVA, letra chica del ilimitado y ubicaciones en el configurador.
Relevamiento completo (precios, complejidad de mantenerlo, cómo no gastar de más, descartados): docs/relevamiento/hosting-sitio-central.md

Nota del 01/12: con las piezas en Cloudflare R2 (salida gratis; CASSETTE-FM-iep1) y el audio del receptor propio por WebRTC (CASSETTE-FM-ntqx), Render dejaría de transportar audio y este pase puede no hacer falta. Ver docs/relevamiento/piezas-r2-y-webrtc.md.
