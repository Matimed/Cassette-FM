# Vigilante del TURN de Cloudflare

Un Worker de Cloudflare (plan gratis) que cada 5 minutos suma lo que el TURN de **toda tu cuenta** mandó en el mes
(UTC). Si llega a `TOPE_GB` (300 por defecto; Cloudflare regala 1.000 GB por mes), **borra la clave TURN**. Desde ahí no se
pueden generar credenciales nuevas; las credenciales ya entregadas siguen valiendo hasta que vencen (como mucho 1 h; probado el 07/12/2026), y el margen hasta los 1.000 GB lo cubre de sobra. Además te avisa al celular por [ntfy.sh](https://ntfy.sh). Es la última red: sigue
andando aunque el sitio tenga un bug o esté caído.

El diseño completo está en `docs/superpowers/specs/2026-12-07-tope-turn-design.md`.

Cuando se borra la clave, el sitio deja de dar TURN (solo STUN) y la web cae al stream de siempre. Volver a habilitarlo
es manual a propósito (ver el último punto).

## Qué guarda cada cosa

- `wrangler.toml`: el cron y `TOPE_GB`. No lleva secretos.
- Secretos del Worker (los carga `desplegar.sh`, quedan en Cloudflare y no en el repo):
  `CUENTA_ID`, `CLAVE_TURN_ID`, `CF_API_TOKEN` y `NTFY_TEMA`.

Producción y desarrollo comparten **una sola clave TURN** (la misma `CF_TURN_KEY_ID` en los dos sitios): el vigilante
suma toda la cuenta igual, y al borrarla corta a los dos. Con dos claves habría que enseñarle a borrar las dos.

Puse como secretos también `CUENTA_ID` y `CLAVE_TURN_ID` para que cambiar la clave sea un solo comando, sin tocar
archivos ni volver a desplegar.

## Pasos

### 1. Crear el token del vigilante (permisos mínimos)

En el panel de Cloudflare: **Mi perfil > Tokens de API > Crear token > Crear token personalizado**.

- Permisos, en **Cuenta**:
  - **Account Analytics: Read** (para leer el consumo).
  - **Realtime: Edit** (para borrar la clave TURN y para listar las claves; el panel lo muestra como «Realtime»
    o «Cloudflare Realtime» con la opción **Edit**). En la referencia de la API de Cloudflare, el borrado de claves
    TURN pide `Realtime Admin`, `Realtime` o `Calls Write`: son nombres de la misma familia, y «Calls» es el nombre
    viejo de Realtime. Si tu panel no ofrece «Realtime: Edit», elegí el permiso de cuenta que diga **Calls: Edit**.
- Recursos de la cuenta: **solo tu cuenta** (Incluir > Cuenta específica).
- Sin IP restringida (los Workers salen de IPs variables) y sin fecha de vencimiento, o una lejana.

Copiá el token: se muestra una sola vez. No es el mismo que usa el sitio: la clave TURN del sitio solo sirve para
generar credenciales.


### 2. Anotar los ids

- **CUENTA_ID**: panel de Cloudflare > cualquier dominio o la página de Workers > «Account ID» (columna derecha).
- **CLAVE_TURN_ID**: Realtime > TURN > la clave que usa el sitio > «Key ID». Es el mismo valor que cargaste en Render
  como `CF_TURN_KEY_ID`.

### 3. Instalar ntfy y suscribirte

1. Instalá la app **ntfy** en el celular (Android: Play Store o F-Droid; iOS: App Store).
2. Tocá «+» y suscribite a un tema. El tema es como una contraseña: cualquiera que lo sepa lo lee. Dejá que
   `desplegar.sh` genere uno al azar (te lo muestra) y poné ese mismo nombre en la app, con el servidor `ntfy.sh`.
3. Subí la importancia del tema a «alta» en la app para que suene aunque tengas el celular en silencio.

### 4. Desplegar

Si la cuenta nunca usó Workers, abrí una vez *Workers & Pages* en el panel: crea el subdominio `workers.dev`, sin el
cual Cloudflare no acepta el cron (error 10063).

```bash
cd relay/vigilante-turn
npx wrangler login      # una sola vez, abre el navegador (wrangler pide Node 22 o más nuevo)
./desplegar.sh
```

El script despliega y te pide los cuatro valores (el token no se muestra al tipearlo). Dejá vacío el tema para que
genere uno. Para ver las corridas: `npx wrangler tail`. Para cambiar un solo secreto: `npx wrangler secret put NOMBRE`. Con `./desplegar.sh --secretos` se piden los cuatro de nuevo (y un tema vacío genera uno nuevo).

Para correr los tests (sin instalar nada): `node --test relay/vigilante-turn/` desde la raíz del repo.

### 5. Alertas de facturación por mail (segunda red, hecha por Cloudflare)

El límite de gastos (Spend Management) de Cloudflare **no cubre TURN**, así que hay que sumar las alertas por mail:

1. Panel de Cloudflare > **Notificaciones** > **Agregar**.
2. Elegí **Billing** > «Usage-based billing» (alerta de uso) o la que ofrezca tu panel para Realtime/TURN, con un
   umbral bien abajo del tope (por ejemplo 80 % de los 1.000 GB gratis).
3. Destino: tu mail. Agregá también la alerta de factura/pago por si acaso.

Los nombres cambian de vez en cuando; lo importante es tener alertas de uso por mail con un umbral anterior al cobro.

### 6. Probar el corte de punta a punta (con `TOPE_GB` bajo)

Esto borra la clave **de verdad**, así que usá una clave de prueba o estate listo para rehabilitar (paso siguiente).

1. En `wrangler.toml` poné `TOPE_GB = "1"` (o menos, por ejemplo `"0.001"`) y corré `./desplegar.sh`.
2. Generá algo de tráfico TURN (una conexión de audio directo que use relay) hasta pasar ese valor. Cloudflare tarda
   unos minutos en reflejar el consumo.
3. En la próxima corrida (como mucho 5 minutos) deberías recibir el aviso en ntfy y la clave deja de existir. Con
   `npx wrangler tail` ves `acción cortada`. En las corridas siguientes la acción es `ya_cortada` y no avisa de nuevo.
4. Verificá que el sitio da solo STUN y que la web cae al stream.
5. Volvé `TOPE_GB = "300"`, desplegá y rehabilitá TURN como sigue.

Aclaración: si la consulta o el borrado fallan, o si `TOPE_GB` está mal escrito, el vigilante avisa como mucho una vez
por hora (en la corrida cuyo minuto UTC es menor que 5), para no llenarte de avisos. Un `TOPE_GB` inválido no apaga el
vigilante: usa 300 GB y avisa. Para que la prueba sirva, comprobá que realmente llega el aviso de «TURN cortado» y no
uno de «Vigilante TURN con problemas».

### 7. Rehabilitar TURN después de un corte (o de la prueba)

1. Cloudflare > Realtime > TURN > **Crear clave**. Copiá el **Key ID** y el **API Token** (secreto) de la clave nueva.
2. En Render, cargá `CF_TURN_KEY_ID` y `CF_TURN_KEY_SECRET` con los valores nuevos y dejá que reinicie el servicio.
3. Actualizá el vigilante con el id nuevo, para que sepa qué clave borrar la próxima vez:

   ```bash
   cd relay/vigilante-turn
   npx wrangler secret put CLAVE_TURN_ID   # pegá el Key ID nuevo
   ```

   No hace falta volver a desplegar. Si te olvidás, al pasar el tope el vigilante recibe un 404 al borrar la clave
   vieja y ve que la cuenta tiene otra clave: lo trata como error y te avisa («CLAVE_TURN_ID no existe pero la cuenta
   tiene otras claves TURN»), una vez por hora, sin cortar la nueva. Si recibís ese aviso, actualizá el secreto.
4. Si el corte fue real (no una prueba), mirá primero por qué se pasó el consumo antes de rehabilitar.

Ojo: el contador del mes se reinicia solo el día 1 (UTC). Si rehabilitás en el mismo mes con el consumo todavía arriba
del tope, el vigilante vuelve a borrar la clave nueva en la próxima corrida.

## Cómo está armado

- Consulta GraphQL a `https://api.cloudflare.com/client/v4/graphql`, dataset `callsTurnUsageAdaptiveGroups`, suma de
  `egressBytes` (lo que cobra Cloudflare) del día 1 del mes a hoy, de toda la cuenta.
- Corte: `DELETE /accounts/{CUENTA_ID}/calls/turn_keys/{CLAVE_TURN_ID}`. Con éxito avisa. Con 404 lista las claves
  TURN de la cuenta: si no queda ninguna, la clave ya estaba cortada y no avisa; si queda alguna, el id está
  desactualizado y avisa como error.
- Una respuesta rara (sin datos de la cuenta, `egressBytes` nulo o no numérico, errores de GraphQL aunque el status sea
  200) es un error que avisa, nunca «0 GB». Solo un mes sin tráfico (lista vacía) cuenta como cero.
- El token solo viaja en el encabezado `Authorization` hacia Cloudflare. Nunca en un cuerpo, un aviso ni un log.
