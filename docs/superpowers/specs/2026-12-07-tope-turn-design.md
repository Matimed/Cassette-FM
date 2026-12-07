# Tope del TURN de Cloudflare (CASSETTE-FM-20wa)

Aprobado por el usuario el 07/12/2026.

## Por qué

El audio directo por WebRTC usa el TURN de Cloudflare cuando la conexión directa no se puede armar. Cloudflare regala
1.000 GB por mes y cobra lo que pase de eso. Su límite de gastos (Spend Management) no cubre TURN, así que el tope lo
ponemos nosotros, en capas que no dependen unas de otras. Lo que se busca es que **nunca cobre**, aunque el sitio
tenga un bug, se caiga o alguien abuse de las credenciales.

## Capas

1. **Vigilante (Worker de Cloudflare, plan gratis)**, en `relay/vigilante-turn/`. Corre cada 5 minutos con un cron.
   Suma los `egressBytes` de TURN del mes en curso, de **toda la cuenta de Cloudflare**, con la consulta GraphQL
   `callsTurnUsageAdaptiveGroups`. Si la suma llega al tope (`TOPE_GB`, 300 por defecto), **borra la clave de TURN**
   con `DELETE /accounts/{cuenta}/calls/turn_keys/{clave}`. Desde ahí no se generan credenciales nuevas. Las credenciales ya entregadas siguen valiendo hasta que vencen (como mucho 1 h; probado el 07/12/2026): el margen hasta los 1.000 GB lo cubre.
   Después avisa por ntfy.sh (`NTFY_TEMA`, secreto). Tiene su propio token, con permiso solo para leer analytics y
   editar Calls/Realtime.
2. **Segunda red en el sitio.** Cada PC informa por su conexión de control, una vez por minuto, los bytes que mandó
   en el último minuto por pares de conexión que pasan por TURN. Son los pares donde el candidato local o el remoto es
   `relay`; si son los dos, cuenta el doble. El sitio los suma por mes en la base. Al llegar a `CF_TURN_TOPE_GB` (200
   por defecto, siempre menor que el del vigilante) deja de dar credenciales TURN: solo STUN. Si con STUN no alcanza,
   la web cae al stream de siempre. Una PC con bug o que miente queda cubierta por la capa 1.
3. **Credenciales por cuenta.** Hoy el sitio reusa una sola credencial para todas las cuentas durante 30 minutos. Pasa
   a pedirlas por cuenta, con `customIdentifier` = id de la cuenta, TTL de 1 hora, una caché por cuenta de 30 minutos
   y un tope de 20 pedidos nuevos por hora y por cuenta. Pasado ese tope, la cuenta recibe solo STUN. El secreto de la
   clave que usa el sitio ya sirve solo para generar credenciales: no puede leer el consumo ni borrar la clave.
4. **Alertas de facturación por mail de Cloudflare.** Las configura el usuario en el panel (paso a paso en
   `relay/README.md`).
5. **Prueba de punta a punta** con un tope bajo: se borra la clave, el sitio deja de dar TURN y la web cae al stream.
   La hace el usuario con el script de despliegue, porque necesita su login de `wrangler` y sus tokens, que no pasan
   por el chat.

## Decisiones mías

- El aviso va por ntfy.sh y no por mail. Mandar mail desde un Worker exige un dominio con Email Routing; ntfy es
  gratis y no pide cuenta.
- Para no llenar de avisos, el vigilante sin estado solo avisa cuando el `DELETE` devuelve éxito. Si la consulta a
  Cloudflare falla, avisa como mucho una vez por hora: en la corrida cuyo minuto UTC es menor que 5.
- Cuando se borra la clave, rehabilitar TURN es manual a propósito: se crea una clave nueva y se carga en Render.
- La PC con protocolo viejo no informa bytes, así que el sitio sube `PROTOCOLO` a 5 en las dos puntas.
- Los bytes que informa una PC se acotan a 100 MB por minuto. Lo que no cumple la forma se ignora con un aviso.
