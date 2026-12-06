---
# CASSETTE-FM-lxhm
title: Evaluar reproducir la pieza MP3 mientras se baja, para no esperar la primera vez
status: todo
type: task
created_at: 2026-12-06T15:55:51Z
updated_at: 2026-12-06T15:55:51Z
parent: CASSETTE-FM-k960
---

En la prueba real de CASSETTE-FM-iep1 la notebook escuchó 87 s de estática al sintonizar en frío una emisora de carpeta ajena. La causa: con ~39 KB/s de internet, BajadaPiezas espera el archivo .opus entero (~3 MB) antes de dárselo a mpv. Opus a 96 kbps son 12 KB/s, así que bastaría con unos segundos de colchón. Evaluar si mpv puede tocar la pieza mientras se baja (el link firmado directo, el .tmp que va creciendo o un pipe), arrancando en el segundo de la agenda. Hay que cuidar tres cosas: que una bajada cortada no deje un archivo incompleto en la caché, que el seek al segundo de la agenda funcione sobre lo que todavía no llegó, y el costo en clase B y en bajada si mpv pide rangos.
