---
# CASSETTE-FM-8u4q
title: 'Invitaciones: prestar tu receptor por WebRTC a gente sin cuenta'
status: completed
type: feature
priority: normal
created_at: 2026-12-07T06:25:20Z
updated_at: 2026-12-11T14:01:38Z
parent: CASSETTE-FM-k960
blocking:
    - CASSETTE-FM-dmha
---

Desde la web generás un link de invitación con nombre, control (cambiar de emisora y saltar) o solo escuchar, y duración (30 min, 3 h, 6 h, 12 h o sin límite). Quien lo abre, sin cuenta, escucha tu receptor por WebRTC como si fueras vos, aunque cierres la página. Un centro de conexiones lista las invitaciones con sus oyentes y las corta a mano. Cupo de invitados por PC (3), solo por TURN (nadie ve la IP de nadie) y sin caer al stream MP3 del relay. Para producción hace falta el corte del TURN (20wa), cuya regla de credenciales pasa a "la cuenta o sus invitaciones vigentes".
Diseño: docs/superpowers/specs/2026-12-07-invitaciones-design.md (charla del 07/12/2026).


## Estado (07/12/2026)

Implementado en la rama `cadenas-compartidas` y revisado por grupos: sitio (invitaciones, cookie de invitado, TURN propio y revocable, filtro `solo_relevo`, cortes y vigentes hacia la PC), PC (cupo `invitados_max`, conexiones solo con relevo, `cortar_invitacion`, `invitaciones_vigentes`, campo `invitados` del estado, protocolo 6, aviso de `sintonizar` de invitado) y web (modo invitado, formulario y centro de conexiones). Test de punta a punta en `relay/tests/test_relay_invitaciones_punta_a_punta.py` y documentación en `docs/uso.md`, `docs/arquitectura.md` y `relay/README.md`. Queda `in-progress` hasta la prueba real.

## Pendiente: prueba real (Step 6, del usuario)

Con el sitio desplegado: un celular Android y un iPhone abren un link de invitación con datos móviles (fuera de la Wi-Fi de la casa), escuchan, bloquean la pantalla, y el dueño corta desde el centro de conexiones. Anotar acá cómo anduvo, sobre todo iOS (la web habilita WebRTC en iOS para invitados sin haberlo probado; ver si el aviso alcanza o hay que cambiar algo), y cerrar.

## A verificar en real: TURN a los ~15 min

Las credenciales TURN de un invitado vencen a los 900 s (el sitio las reusa 600 s y las revoca al cortar). Si Cloudflare no deja refrescar la reserva TURN con credenciales vencidas, el audio del invitado se cortaría a los ~15 min; la web reintenta sola (2 s, 5 s, 15 s, luego cada 30 s) y consigue credenciales nuevas, así que sería un corte breve. Probar con un invitado escuchando más de 20 minutos seguidos y mirar si se corta y cuánto tarda en volver. Si pasa y molesta, alargar la vida de las credenciales o renovarlas antes de que venzan.



## Prueba real (10/12/2026)

- Invitado por TURN desde el celular (Chrome en Android): suena, sigue con la pantalla apagada (gracias al silencio en bucle,
  aa7d760) y el corte desde «Conexiones» lo calla al instante.
- Oyente automático (aiortc) como invitado: con credenciales de 900 s el audio se cortó a los 17 min (Cloudflare no renueva el
  relevo con credenciales vencidas); con la vida de la invitación (0c38a70) escuchó
  25 min sin cortes.
- Queda en curso solo por dos decisiones del usuario: si los links «sin límite» están bien (ahora dan credenciales de 48 h que
  el contador del sitio no ve fuera de la radio) y si «Cerrar sesiones» tiene que cortar también las invitaciones.


**Decidido (11/12/2026), 5df4568:** «Sin límite» pasa a ser «48 h» (lo que duran las credenciales TURN), y «Cerrar sesiones»
corta también todas las invitaciones de la cuenta, avisándole a la PC y revocando su TURN.
