---
# CASSETTE-FM-0na2
title: La web en el celular a veces queda en silencio en vez de estática
status: todo
type: bug
created_at: 2026-12-01T15:42:18Z
updated_at: 2026-12-01T15:42:18Z
parent: CASSETTE-FM-abja
---

Escuchando desde la web en el teléfono, en algunos momentos queda en silencio cuando debería sonar la estática (al sintonizar o con la radio dormida); el usuario no encontró el patrón. Sospechas a revisar: el AudioContext de la estática suspendido por el navegador móvil (prepararEstatica suspende el ctx con volumenNativo), la pantalla bloqueada o la página en segundo plano, y el corte o la reconexión del /stream sin que llegue el evento que arranca la estática (esperandoAudio). Reproducir con registro en la página antes de arreglar.
