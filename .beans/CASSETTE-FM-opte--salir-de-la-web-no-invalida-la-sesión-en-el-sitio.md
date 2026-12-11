---
# CASSETTE-FM-opte
title: Salir de la web no invalida la sesión en el sitio
status: completed
type: bug
priority: normal
created_at: 2026-12-10T23:41:37Z
updated_at: 2026-12-11T15:15:16Z
---

Visto en la prueba real del 10/12/2026: `POST /api/salir` (relay/cassette_relay/api.py `salir`) solo borra la cookie del
navegador; la sesión es una cookie firmada de 180 días (`DURACION_SESION`) y sigue valiendo si alguien la copió antes. La única
revocación es «Cerrar sesiones», que corta todas las de la cuenta. Viene de f65d036 (19/11). Ver si conviene revocar esa
sesión sola al salir (p. ej. una lista de sesiones cerradas hasta que vencen).


## Arreglo
«Salir» (`POST /api/salir`) ahora anula en el sitio esa cookie y solo esa: `Cuentas.cerrar_sesion` anota la huella del cuerpo firmado (`id.emitida.vence`) hasta que vence, en memoria y en la tabla `sesiones_cerradas` (métodos `cerrar_sesion` y `sesiones_cerradas` del almacén). El formato de la cookie no cambió, así las sesiones abiertas siguen valiendo. Dos sesiones de la misma cuenta emitidas en el mismo segundo comparten cuerpo: salir de una anula la otra (lado seguro). Commit 4d9659c.
