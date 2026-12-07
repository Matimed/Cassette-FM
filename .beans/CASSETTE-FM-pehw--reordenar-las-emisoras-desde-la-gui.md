---
# CASSETTE-FM-pehw
title: Reordenar las emisoras desde la GUI
status: in-progress
type: feature
priority: normal
created_at: 2026-11-20T04:56:10Z
updated_at: 2026-12-07T23:05:59Z
---

Poder cambiar el orden de las emisoras (el del dial y el del menú del applet) sin editar estaciones.json a mano. Dos caminos posibles, a elegir el más cómodo: arrastrar y soltar dentro del listado del menú desplegable del applet (clic derecho), o una opción aparte (p. ej. "Reordenar emisoras…" con subir/bajar). El orden nuevo se persiste en ~/.config/cassette-fm/estaciones.json, probablemente con un comando de CLI/endpoint para que el applet no escriba el archivo directo.



Implementado el 07/12/2026: `cassette mover EMISORA arriba|abajo|N` (posiciones sobre las emisoras visibles) y «Reordenar emisoras…» en el menú del applet (diálogo con ▲▼). Commits 2c46cff, 5387051 y el de arreglos de la revisión. Falta: probar el diálogo en Cinnamon (no hay gjs para tests; solo se verificó la sintaxis y la lógica pura).
