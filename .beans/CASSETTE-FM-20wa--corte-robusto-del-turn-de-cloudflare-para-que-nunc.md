---
# CASSETTE-FM-20wa
title: Corte robusto del TURN de Cloudflare para que nunca cobre
status: todo
type: task
created_at: 2026-12-07T02:49:03Z
updated_at: 2026-12-07T02:49:03Z
parent: CASSETTE-FM-k960
---

El Spend Management de Cloudflare no cubre Realtime/TURN (solo Workers, Durable Objects y AI Gateway), así que el tope lo ponemos nosotros, con varias capas independientes de la app. Revocar la clave de TURN corta la facturación al instante y desconecta las sesiones (FAQ de TURN). Tiene que estar hecho antes de cargar `CF_TURN_KEY_ID`/`CF_TURN_API_TOKEN` en el relay de producción (ntqx puede andar mientras tanto solo con STUN).

- **Vigilante independiente del relay**: cron de Cloudflare Workers (plan gratis) cada 5 min que lee los GB de TURN del mes por la GraphQL analytics API y, al pasar ~300 GB (de los 1.000 gratis), **borra la clave de TURN** y avisa. Si el relay se cae o tiene un bug, el corte sigue.
- **Segunda red en el relay**: lleva su propia cuenta de GB y deja de dar credenciales a un tope menor que el del vigilante.
- **Tokens separados, con permisos mínimos**: el del relay solo genera credenciales; leer el consumo y borrar la clave solo lo puede hacer el vigilante.
- **Credenciales de 1 h**, solo para aparatos de la misma cuenta, con límite de pedidos.
- **Alertas de facturación por mail** de Cloudflare como último aviso.
- **Tarjeta virtual prepaga con saldo mínimo** en la cuenta: el peor caso pasa a ser una cuenta suspendida, no un cobro.
- Probar el corte de punta a punta con un umbral bajo (que se borre la clave y la web caiga al stream).

Riesgo que queda: las analytics llegan con unos minutos de atraso. Alternativas evaluadas el 06/12/2026: Metered pide tarjeta, ExpressTURN gratis solo tiene servidores en Asia y Oceanía y credenciales fijas, coturn propio depende de que no haya CGNAT. Plan relacionado: `docs/superpowers/plans/2026-12-06-receptor-por-webrtc.md`.
