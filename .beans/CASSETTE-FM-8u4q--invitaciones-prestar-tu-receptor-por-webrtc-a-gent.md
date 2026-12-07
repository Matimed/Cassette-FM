---
# CASSETTE-FM-8u4q
title: 'Invitaciones: prestar tu receptor por WebRTC a gente sin cuenta'
status: in-progress
type: feature
priority: normal
created_at: 2026-12-07T06:25:20Z
updated_at: 2026-12-07T22:53:23Z
parent: CASSETTE-FM-k960
blocking:
    - CASSETTE-FM-dmha
---

Desde la web generás un link de invitación con nombre, control (cambiar de emisora y saltar) o solo escuchar, y duración (30 min, 3 h, 6 h, 12 h o sin límite). Quien lo abre, sin cuenta, escucha tu receptor por WebRTC como si fueras vos, aunque cierres la página. Un centro de conexiones lista las invitaciones con sus oyentes y las corta a mano. Cupo de invitados por PC (3), solo por TURN (nadie ve la IP de nadie) y sin caer al stream MP3 del relay. Para producción hace falta el corte del TURN (20wa), cuya regla de credenciales pasa a "la cuenta o sus invitaciones vigentes".
Diseño: docs/superpowers/specs/2026-12-07-invitaciones-design.md (charla del 07/12/2026).
