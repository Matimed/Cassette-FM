# Piezas en Cloudflare R2 y conexión directa por WebRTC — relevamiento

Fecha: 01/12/2026. Origen: la charla de diseño sobre compartir cadenas de emisoras MP3 (diseño en
[`superpowers/specs/2026-12-01-cadenas-mp3-r2-design.md`](../superpowers/specs/2026-12-01-cadenas-mp3-r2-design.md)).
Antecedentes: [hosting del sitio central](hosting-sitio-central.md) y el
[diseño de la plataforma social](../superpowers/specs/2026-11-26-plataforma-social-design.md).

## La idea general

El sitio central (Render) deja de transportar audio y pasa a **orquestar**: cuentas, catálogos, agendas, presencia, firmar
links de almacenamiento y presentar conexiones. El contenido viaja por otros caminos:

| Contenido | Camino | Proyecto |
|---|---|---|
| Temas de emisoras MP3 de otra cadena | **Piezas en R2**: el dueño las sube a demanda, los oyentes las bajan | cadenas MP3 (CASSETTE-FM-iep1) |
| Voces del DJ a demanda | Las mismas piezas en R2, otro prefijo | DJ a demanda compartido (CASSETTE-FM-svb2) |
| El audio en vivo de tu receptor hacia tu navegador o celular | **WebRTC** entre tu PC y tu navegador, el sitio solo presenta | escuchar tu receptor por WebRTC (CASSETTE-FM-ntqx) |
| Respaldo de lo anterior | El stream MP3 por el relay, como hoy | ya existe |

Con eso el límite de 5 GB de salida de Render deja de ser el cuello de botella y el pase a OVH (CASSETTE-FM-4iil) puede no
hacer falta.

## Cloudflare R2 (leído el 01/12/2026)

Fuentes: [precios](https://developers.cloudflare.com/r2/pricing/),
[links firmados](https://developers.cloudflare.com/r2/api/s3/presigned-urls/),
[ciclo de vida](https://developers.cloudflare.com/r2/buckets/object-lifecycles/).

**Plan gratuito, por mes (solo almacenamiento Standard, no Infrequent Access):**

- Almacenamiento: **10 GB-mes**. Se calcula como **el promedio del pico diario** a lo largo de 30 días (1 GB 5 días y 3 GB
  25 días = 2,66 GB-mes). Conviene tener un tope fijo por debajo de 10 GB en todo momento.
- Operaciones clase A: **1 millón**. Clase B: **10 millones**.
- Salida de datos (egress): **gratis, sin límite**.

**Qué operación es de qué clase:**

- Clase A: `PutObject`, `CopyObject`, `ListObjects`, `CreateMultipartUpload`, `UploadPart`, `CompleteMultipartUpload`,
  `PutBucketLifecycleConfiguration`, transiciones de clase de almacenamiento.
- Clase B: `GetObject`, `HeadObject`, `HeadBucket`.
- Gratis: `DeleteObject`, `DeleteBucket`, `AbortMultipartUpload`. Los borrados por ciclo de vida no figuran en ninguna clase
  (un objeto borrado deja de facturarse).
- Los pedidos que fallan por autenticación no se cobran; otros fallos sí (un `PutObject` con 412 cuenta como clase A).

**Pasado el plan gratuito:** US$ 0,015 por GB-mes, US$ 4,50 el millón de clase A, US$ 0,36 el millón de clase B. Cobra; no
suspende (al revés que Render). Redondea hacia arriba a la unidad siguiente.

**Links firmados:** GET, HEAD, PUT y DELETE (no POST); duran de 1 s a 7 días; se generan en el servidor sin hablar con R2;
**solo andan con el endpoint S3**, no con un dominio propio. La documentación no dice de qué clase es un GET o PUT por link
firmado ni si un pedido con `Range` cuenta aparte; por el nombre de la operación, un GET firmado es un `GetObject` (B) y un
PUT, un `PutObject` (A).

**Ciclo de vida:** reglas por antigüedad en días (`Expiration: { Days: N }`) o fecha; el borrado ocurre dentro de las 24 h
siguientes al vencimiento; hasta 1000 reglas.

**Sin confirmar:** si activar R2 pide cargar una tarjeta aunque no se pase del plan gratuito (las tres páginas no lo dicen;
creo que sí). Verificarlo al crear la cuenta.

### Cuánto se usaría

Supuestos: Opus a 96 kbps ≈ 0,72 MB por minuto, ≈ 2,9 MB por tema de 4 min. Caso exigente: 300 h de escucha por mes en
todo el grupo (5 amigos × 2 h × 30 días), todo en emisoras MP3 ajenas.

| | Plan gratuito | Uso estimado | % |
|---|---|---|---|
| Clase A (subidas de temas, voces y lo subido por adelantado que nadie escuchó) | 1 M | ~20 mil | ~2 % |
| Clase B (cada oyente baja cada pieza una vez) | 10 M | ~10 mil | ~0,1 % |
| Salida | sin límite | ~13 GB | — |
| Almacenamiento | 10 GB-mes | el tope que fijemos (9 GB ≈ 3.100 temas ≈ 200 h) | — |

Las operaciones no son el límite; el almacenamiento sí, y lo controla el sitio con un tope y borrando lo menos usado.

## Topes duros y alternativas sin tarjeta (leído el 01/12/2026)

El usuario acepta una tarjeta solo con un límite que **garantice** no pasar del plan gratuito.

- **R2 no tiene topes duros.** Los límites de gasto de Cloudflare
  ([Spend Management](https://developers.cloudflare.com/billing/manage/spend-management/)) frenan solo Workers y Durable
  Objects ("A Workers limit does not include ... R2"); para el resto hay
  [avisos de presupuesto](https://developers.cloudflare.com/billing/manage/budget-alerts/) por mail que no frenan nada. R2
  se activa con un *checkout* ([empezar](https://developers.cloudflare.com/r2/get-started/)) que probablemente pida tarjeta;
  la documentación no lo dice explícito.
- **Backblaze B2** ([precios](https://www.backblaze.com/cloud-storage/pricing),
  [operaciones](https://www.backblaze.com/cloud-storage/transaction-pricing),
  [topes y avisos](https://www.backblaze.com/docs/cloud-storage-data-caps-and-alerts)): 10 GB gratis siempre; las
  operaciones de clase A (subir, borrar), B (`GetObject`, `HeadObject`) y C (listar) son **gratis sin cupo**; la salida es
  gratis hasta **3 veces el almacenamiento promedio del mes** (por byte-hora) y después US$ 0,01 por GB; sin mínimos de
  duración. Topes **diarios en dólares** para almacenamiento y operaciones A, B y C (avisos al 75 % y 100 %, se reinician a
  las 00:00 GMT), **no para la salida**. Un blog de Backblaze dice que la cuenta no pide tarjeta. Sin verificar: qué pasa al
  pasarse sin tarjeta, si un tope de US$ 0 vale, los links firmados y una API de uso.
- **Filebase** ([gratis](https://filebase.com/free/)): 5 GB, salida gratis, sin tarjeta (según su página y terceros).
- **Storj** es una prueba de 30 días y desde julio de 2026 tiene un mínimo de US$ 50 por mes; **Tebi** (25 GB, 250 GB de
  tráfico, según un directorio) no se pudo confirmar en su sitio. Descartados por ahora.

Cómo garantizarlo en la app con cualquiera de ellos: el sitio es el único que firma, así que puede contar y frenar; lo que no
ve (un link reusado mientras no vence) se cubre con vencimientos cortos, la consulta del uso real a la API del proveedor y la
revocación de la clave (anula todos los links). Detalle en el diseño, §6b.

## Neon (leído el 01/12/2026)

Fuentes: [precios](https://neon.com/pricing), [planes](https://neon.com/docs/introduction/plans).

Plan gratuito, sin tarjeta: 1 GB de base por proyecto, **100 CU-horas por mes** (≈ 400 h a 0,25 CU), la base **se suspende
a los 5 min sin uso** (no se puede desactivar) y **5 GB de salida por mes**. Al agotar las CU-horas o la salida, la base se
suspende hasta el mes siguiente; al pasar el almacenamiento, fallan las escrituras.

Consecuencia: Neon sirve para que el índice de la caché sobreviva a los reinicios, pero **no hay que consultarlo por cada
pieza**: si cada pedido despertara la base, quedaría prendida todo el tiempo que alguien escucha y se comería las CU-horas.
El índice vive en memoria en el sitio y se escribe a Neon en tandas. Neon tampoco baja el tráfico de Render: lo que lo baja
es que el audio vaya por R2.

## WebRTC entre tu navegador y tu PC (TURN de Cloudflare, leído el 01/12/2026)

Fuentes: [TURN](https://developers.cloudflare.com/realtime/turn/),
[preguntas frecuentes](https://developers.cloudflare.com/realtime/turn/faq/),
[precios](https://developers.cloudflare.com/realtime/pricing/).

- **STUN** (`stun.cloudflare.com:3478/udp`): gratis e ilimitado.
- **TURN**: **1.000 GB gratis por mes** (compartidos con el SFU), después US$ 0,05 por GB de salida hacia el cliente. Las
  credenciales se generan por API y duran hasta 48 h (hay que renovarlas en sesiones largas). Sin relevo por TCP (RFC 6062)
  ni direcciones IPv6 de relevo. Recomiendan que el cliente soporte *ICE restart*. Límite por asignación de 50–100 Mbps.
- El audio va cifrado de punta a punta (DTLS-SRTP): el TURN no lo puede leer.
- No se verificó que `aiortc` (WebRTC en Python, del lado de la PC) ande contra este TURN; por cumplir el estándar debería.

**Cómo encaja:** hoy, escuchar tu receptor desde el celular pasa por el relay (y gasta su tráfico, con ~15 s de cola). Con
WebRTC el sitio solo presenta a tu navegador y a tu PC por los WebSockets que ya tienen (señalización), y **solo entre
aparatos de la misma cuenta**. La PC manda el audio del bus como pista Opus; el navegador lo toca en un `<audio>`. Si la
conexión directa no se puede (CGNAT, datos móviles), pasa por el TURN, que con 1.000 GB por mes alcanza de sobra. De yapa
la latencia baja a menos de 1 s.

**Para probar antes de diseñar:** si el audio sigue con la pantalla bloqueada en iOS (con el stream MP3 de hoy sí sigue) y
la calidad para música del Opus de `aiortc` (parámetros estéreo y bitrate). El stream por el relay queda de respaldo.

## Descartado

- **Copiar la emisora entera a la nube:** muchos GB por emisora, y la emisora igual depende de que el dueño la mantenga.
- **Un stream en vivo por emisora desde la PC del dueño:** la PC del dueño tendría que generar un stream por cada emisora
  con oyentes; un stream solo guarda unos segundos de reserva (no permite la caché amplia) y las voces del DJ habría que
  superponerlas a un audio ya mezclado.
- **P2P entre amigos para los temas MP3:** con R2 la salida es gratis, así que no ahorra nada y suma: el dueño sube cada
  tema una vez **por oyente**, se expone la IP de cada uno a los demás y con CGNAT hace falta TURN igual. El P2P queda para
  el caso de tu propio receptor, donde no hay terceros.
- **Tailscale entre amigos:** obliga a todos a instalar una VPN y abre bastante más que el audio.

## Backblaze B2: verificado al crear la cuenta (01/12/2026)

- **Cuenta:** no pidió tarjeta. El panel *Caps & Alerts* de la cuenta gratis muestra los topes diarios en US$ 0, que B2
  hace cumplir: **10 GB** guardados, **1 GB de bajada por día**, **2.500 operaciones clase B por día** y **2.500 clase C por
  día**. Es un tope duro del proveedor: no hay a quién cobrarle.
- **Bucket de desarrollo:** `cassette-fm-piezas-dev`, privado, endpoint S3 `https://s3.us-east-005.backblazeb2.com`, región
  `us-east-005` (la región es el tramo del medio del endpoint).
- **Clases de operación** (<https://www.backblaze.com/cloud-storage/transaction-pricing>, leída el 01/12): clase A
  `PutObject`, `DeleteObject`; clase B `GetObject` (también con URL firmada), `HeadObject`; clase C `ListObjectsV2`.
- **Las páginas de precios** (la de arriba y <https://www.backblaze.com/cloud-storage/pricing>) describen la cuenta con pago:
  A, B y C gratis sin cantidad tope y bajada gratis hasta 3 × el almacenamiento promedio del mes. **No valen para la cuenta
  gratis**, que tiene los topes diarios del panel.
- **Sin verificar** (las páginas de ayuda dieron 403): la hora exacta en que se reinician los topes diarios (se asume
  00:00 UTC), el error que devuelve B2 al llegar a un tope, el vencimiento máximo de una URL firmada y si existe una API de uso.
- **Consecuencias:** el costo cero lo garantiza B2. El sitio corta las firmas al 80 % de cada tope diario (plan, tarea 15) para que
  el corte se vea prolijo. Capacidad: ~1 GB/día ≈ 330 temas ≈ 20 h de escucha por día entre todos los oyentes de emisoras MP3
  ajenas.
