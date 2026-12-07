---
# CASSETTE-FM-20wa
title: Corte robusto del TURN de Cloudflare para que nunca cobre
status: completed
type: task
priority: normal
created_at: 2026-12-07T02:49:03Z
updated_at: 2026-12-07T22:34:49Z
parent: CASSETTE-FM-k960
---

El Spend Management de Cloudflare no cubre Realtime/TURN (solo Workers, Durable Objects y AI Gateway), así que el tope lo ponemos nosotros, con varias capas independientes de la app. Revocar la clave de TURN corta la facturación al instante y desconecta las sesiones (FAQ de TURN). **Obligatorio antes del merge a main** (bloquea el milestone). Tiene que estar hecho antes de cargar `CF_TURN_KEY_ID`/`CF_TURN_API_TOKEN` en el relay de producción (ntqx puede andar mientras tanto solo con STUN).

- **Vigilante independiente del relay**: cron de Cloudflare Workers (plan gratis) cada 5 min que lee los GB de TURN del mes por la GraphQL analytics API y, al pasar ~300 GB (de los 1.000 gratis), **borra la clave de TURN** y avisa. Si el relay se cae o tiene un bug, el corte sigue.
- **Segunda red en el relay**: lleva su propia cuenta de GB y deja de dar credenciales a un tope menor que el del vigilante.
- **Tokens separados, con permisos mínimos**: el del relay solo genera credenciales; leer el consumo y borrar la clave solo lo puede hacer el vigilante.
- **Credenciales de 1 h**, solo para aparatos de la misma cuenta, con límite de pedidos.
- **Alertas de facturación por mail** de Cloudflare como último aviso.
- Probar el corte de punta a punta con un umbral bajo (que se borre la clave y la web caiga al stream).

Riesgo que queda: las analytics llegan con unos minutos de atraso. Respaldo si Cloudflare da problemas: Metered (Open Relay, 20 GB/mes gratis; pide tarjeta, pero dice que no cobra en el plan gratis). Se eligió Cloudflare por confianza, ya que de todos modos había que poner tarjeta. Otras evaluadas el 06/12/2026: ExpressTURN gratis solo tiene servidores en Asia y Oceanía y credenciales fijas, coturn propio depende de que no haya CGNAT. Plan relacionado: `docs/superpowers/plans/2026-12-06-receptor-por-webrtc.md`.



## Estado (07/12/2026)

Implementado en ceba71f..6f16c87: vigilante en `relay/vigilante-turn/` (Worker, corta a 300 GB y avisa por ntfy), contador del sitio (`CF_TURN_TOPE_GB`, 200 GB, con `turn_bytes` de las PCs, protocolo 5) y credenciales por cuenta (20 por hora). Revisado por grupo y al final.

Falta (del usuario, en real): desplegar el vigilante con `relay/vigilante-turn/desplegar.sh`, suscribirse al tema en la app ntfy, configurar la alerta de facturación por mail, construir y desplegar `:dev` desde HEAD y hacer la prueba del corte con `TOPE_GB` bajo. Verificar en esa prueba que Cloudflare acepta `customIdentifier`, la consulta GraphQL con el token mínimo y el DELETE. Recién ahí se carga TURN en producción.



## Prueba real (07/12/2026)

Contra el sitio dev con `:dev` de HEAD: las credenciales por cuenta con `customIdentifier` andan; una conexión forzada por TURN mandó audio y el sitio contó 489 KB con lo que informó la PC. El vigilante desplegado (cron cada 5 min) con tope de 1 KB borró la clave a las 22:15 UTC y llegó el aviso por ntfy. Las credenciales ya dadas siguieron andando después del borrado (valen hasta vencer); al vencer la caché, el sitio dio solo STUN. Tope vuelto a 300 GB y el vigilante apunta a la clave nueva.

Queda del usuario: cargar la clave nueva en Render (`CF_TURN_KEY_ID`/`CF_TURN_KEY_SECRET`) y las alertas de facturación por mail.
