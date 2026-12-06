---
# CASSETTE-FM-0na2
title: La web en el celular a veces queda en silencio en vez de estática
status: in-progress
type: bug
priority: normal
created_at: 2026-12-01T15:42:18Z
updated_at: 2026-12-06T22:09:04Z
parent: CASSETTE-FM-abja
---

Escuchando desde la web en el teléfono, en algunos momentos queda en silencio cuando debería sonar la estática (al sintonizar o con la radio dormida); el usuario no encontró el patrón. Sospechas a revisar: el AudioContext de la estática suspendido por el navegador móvil (prepararEstatica suspende el ctx con volumenNativo), la pantalla bloqueada o la página en segundo plano, y el corte o la reconexión del /stream sin que llegue el evento que arranca la estática (esperandoAudio). Reproducir con registro en la página antes de arreglar.


## Causa probable y arreglo (06/12/2026)

**Pista del usuario:** pasa al cambiar de red (de wifi a datos, al salir de casa). Queda en silencio hasta que cambia de emisora; después puede andar 40 min sin cortes.

**Causa probable:** la página solo reabría el audio con los eventos `error` y `ended`. Al cambiar de red, la conexión vieja queda colgada sin ninguno de los dos y el `<audio>` espera para siempre. Cambiar de emisora era lo único que llamaba a `abrirAudio`.

**Arreglo:**
- `crearVigia` en `social.js`, con tests: si escuchando el `currentTime` no cambia en 8 s, suena la estática y se reabre el stream. Mientras no vuelva, reintenta cada 8 s.
- También reconecta con `online` y cuando cambia `navigator.connection.type`, no con cada cambio de calidad de la señal.

**Falta:** la prueba real en el teléfono (salir de casa escuchando). Con la pantalla apagada más de 5 min, Chrome puede espaciar los timers hasta 1 por minuto; el aviso de cambio de red no depende de eso.
