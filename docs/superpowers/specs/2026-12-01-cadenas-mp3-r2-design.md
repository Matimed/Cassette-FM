# Cadenas MP3: compartir emisoras de carpetas con piezas en R2 — diseño

Fecha: 01/12/2026. Estado: **borrador, a aprobar por el usuario**. Bean: CASSETTE-FM-iep1 (épica CASSETTE-FM-k960).
Rama: `cadenas-compartidas`.

Antecedentes: [plataforma social](2026-11-26-plataforma-social-design.md) (la primera entrega, con las cadenas de Spotify,
ya anda). Precios y límites investigados (R2, Neon, TURN): [`relevamiento/piezas-r2-y-webrtc.md`](../../relevamiento/piezas-r2-y-webrtc.md).

## Intención

Las cadenas compartidas andan para las emisoras de Spotify: el dueño publica el catálogo (URIs) y la agenda, y cada oyente
toca esa agenda con su propio Soloist, en paralelo y sin tocarle nada al dueño. El usuario quiere lo mismo para las
**emisoras de carpetas MP3**, que hoy no se publican.

La diferencia de fondo: con Spotify el oyente ya tiene la música (su cuenta); con MP3 no, así que además de la agenda tiene
que viajar el audio. El usuario quiere que el sitio sea el nexo, **priorizando la seguridad en todo momento**, y que A pueda
escuchar una emisora de B distinta de la que escucha B sin pausarle ni interferirle nada, como pasa hoy con Spotify.

Esto **reabre una decisión del 26/11** ("solo Spotify para lo compartido"): la reemplaza.

## Decisiones del usuario (01/12)

- **La PC que publica tiene que estar prendida**, para cualquier tipo de emisora. Los temas son a demanda; como mucho se
  publica una caché amplia de los próximos temas para que un corte de subida del dueño no trabe al oyente. Si la PC del
  dueño se apaga, sus emisoras MP3 se apagan poco después, y eso es lo esperable.
- **No copiar la emisora entera a la nube** (muchísimos GB).
- **Caché de piezas en un almacenamiento de objetos** (R2 u otro compatible con S3, ver §6): se suben los próximos temas a medida que la agenda los pide, quedan cacheados por si
  se vuelven a pedir y se borran los más viejos para mantenerse **siempre por debajo del almacenamiento gratuito**. Objetivo:
  **costo cero**.
- **El índice de la caché en Neon** (la base que ya usa el sitio), para no cargar a Render.
- **El mismo camino sirve para las voces del DJ a demanda** (CASSETTE-FM-svb2), que se diseña aparte.
- **P2P no para esto**: queda para escuchar tu propio receptor desde la web (CASSETTE-FM-ntqx). Una conexión directa entre
  PCs no es un tabú para el usuario: era un camino hacia la seguridad, no una restricción.
- **Orden de trabajo:** primero esto, después WebRTC hacia tu propia PC.

## Restricciones

- **Tope duro garantizado** (01/12): el usuario acepta cargar una tarjeta solo si hay un límite que **garantice no pasar
  nunca** del plan gratuito; si hay una alternativa igual de buena sin tarjeta, mejor.
- **R2 gratis:** 10 GB-mes (promedio del **pico diario**), 1 M de operaciones clase A y 10 M de clase B por mes, salida
  gratis. `PutObject` es A, `GetObject` y `HeadObject` son B, `DeleteObject` es gratis. Links firmados de 1 s a 7 días,
  **solo por el endpoint S3** (no con dominio propio). Pasado el plan, cobra centavos; no suspende. **No tiene topes duros**
  (los límites de gasto de Cloudflare son solo para Workers y Durable Objects; para R2 hay avisos por mail que no frenan
  nada) y la activación pasa por un *checkout* que probablemente pida tarjeta.
- **Backblaze B2 gratis:** 10 GB de almacenamiento, **todas las operaciones de lectura y escritura gratis**, salida gratis
  hasta **3 veces el almacenamiento promedio del mes** (con la caché llena, ~27 GB; con poca caché, mucho menos) y después
  US$ 0,01 por GB; según Backblaze, **no pide tarjeta**. Tiene topes diarios en dólares para almacenamiento y operaciones,
  pero **no para la salida**.
- **Neon gratis:** 100 CU-horas por mes, la base se suspende a los 5 min sin uso y 5 GB de salida por mes. **No se consulta
  por cada pieza.**
- **Render gratis:** 512 MB de RAM, sin disco, 5 GB de salida por mes. **El audio no pasa por Render.**
- **El relay no importa nada de `cassette_fm`** (proyecto aparte en `relay/`): **no puede calcular la agenda**. Todo lo que
  dependa de la agenda lo decide una PC.
- **La agenda es determinista** y, para Spotify, el orden base sale de ordenar los temas por `Pista.clave` (la URI). Para
  las emisoras de carpetas, `clave` es **la ruta del archivo**, que no se publica. El oyente tiene que obtener exactamente
  la misma secuencia que el dueño.
- La radio local de carpetas toca archivos con mpv y empieza en el segundo que marca la agenda (`Reproductor`).
- El proyecto **no usa ffmpeg** hoy: hay que sumarlo a los instaladores (o recodificar con GStreamer, que ya está).
- TDD, commits en español, sin compatibilidad con el protocolo de hoy si no hace falta (casi no hay usuarios).

## Objetivos, no objetivos, anti-objetivos

**Objetivos**

- Las emisoras de carpetas se publican en la cadena como las de Spotify, y cualquiera de la plataforma las escucha en su
  receptor, en el mismo segundo que el resto (1–2 s), **sin Spotify**.
- El dueño sube cada tema **una sola vez**, sin importar cuántos lo escuchen.
- Costo cero: R2 bajo su plan gratuito y nada de audio por Render.
- Un corte de la subida del dueño no se nota si dura menos que la ventana subida por adelantado.

**No objetivos**

- Voces del DJ en emisoras ajenas (sigue igual que con Spotify: sin voces hasta CASSETTE-FM-svb2, que usará estas piezas).
- Tocar emisoras MP3 en el navegador sin receptor (posible después: CASSETTE-FM-hpwa).
- WebRTC o P2P de cualquier tipo (CASSETTE-FM-ntqx).
- Que una emisora MP3 siga sonando con la PC del dueño apagada más allá de lo que ya está subido.
- Pedidos en emisoras MP3 (hoy los pedidos salen de la cola de Spotify; las de carpetas no tienen).

**Anti-objetivos (sería un fracaso aunque "funcione")**

- Que el audio de las emisoras MP3 pase por Render.
- Que el almacenamiento pase su plan gratuito, aunque sea con aviso: el tope tiene que **frenarlo** (§6b).
- Que salga de la PC del dueño una ruta, un nombre de archivo o cualquier archivo que no sea un tema de una emisora
  publicada; o que alguien pueda bajarse a voluntad la biblioteca entera de otro.
- Que las credenciales de R2 estén en alguna PC.
- Que publicar degrade la radio o la conexión del dueño (la subida saturándole internet, la CPU recodificando de golpe).
- Que dos oyentes de la misma emisora MP3 queden desfasados en silencio.
- Que Neon quede despierto todo el tiempo que alguien escucha.

## Enfoques considerados

**Qué viaja:**

- **Un stream en vivo por emisora** desde la PC del dueño. Descartado: la PC del dueño procesa el audio de cada emisora con
  oyentes, un stream solo guarda segundos de reserva (no hay caché amplia, cualquier corte de subida se oye) y las voces del
  DJ habría que superponerlas a un audio ya mezclado.
- **Los temas como archivos a demanda** (elegido). La agenda dice qué temas vienen; el dueño los sube por adelantado y el
  oyente los toca con su mpv como una emisora local, con la sintonía, el ducking y el planificador de siempre. Es el mismo
  modelo que las voces del DJ a demanda: **piezas publicadas**.

**Por dónde viajan:**

1. **Caché en el sitio** (elegido, con R2 como almacenamiento): el dueño sube cada pieza una vez, todos la bajan; nadie
   ve la IP de nadie, anda en cualquier red y las voces usan el mismo camino. El costo, el tráfico, lo absorbe R2 (salida
   gratis).
2. **P2P con WebRTC** entre la PC del dueño y cada oyente: el sitio casi no gasta tráfico, pero el dueño sube cada tema una
   vez **por oyente**, cada uno ve la IP del otro y con CGNAT hace falta TURN. Con R2 gratis no ahorra nada. Descartado para
   esto; se usa para el receptor propio (CASSETTE-FM-ntqx).
3. **Híbrido** (P2P y, si falla, la caché): lo más complejo, dos caminos para mantener y probar. Descartado.

También descartados: copiar la emisora entera a la nube (decisión del usuario) y Tailscale entre amigos (una VPN en cada
PC, abre más que el audio).

## Diseño

### 1. El catálogo de una emisora MP3

- `publicacion.py` publica también las emisoras de carpetas, marcadas con su tipo (`"tipo": "mp3"`; las de Spotify,
  `"spotify"`). Por tema: **un id**, duración, título, artista, canción y álbum (lo que ya hay en `Pista`). **Nunca la
  ruta ni el nombre del archivo.**
- **El id del tema** *(mi decisión)*: HMAC-SHA256 de la ruta absoluta con un **secreto local** de la PC (archivo modo 600
  en la config de cassette-fm, creado la primera vez), recortado a 32 caracteres hexadecimales. Es barato (no hay que leer
  los archivos) y no deja adivinar rutas. Si el archivo se mueve, cambia de id y se vuelve a subir: aceptable. *(Comentario
  del usuario: hoy dos emisoras solo comparten un archivo si leen la misma carpeta, porque se arman con el sistema de
  archivos; si más adelante conviene compartir temas entre emisoras, se piensa entonces.)*
- **Se publican todas las emisoras de carpetas, como las de Spotify** *(mi decisión)*, salvo las que tengan
  `"publicar": false` en `estaciones.json`, para el que tenga una carpeta que no quiera compartir.
- **El mismo orden en las dos puntas:** el oyente tiene que calcular exactamente la misma secuencia que el dueño. Hoy el
  orden base sale de ordenar por `Pista.clave`, que en el dueño es la ruta. El constructor elige el mecanismo (por ejemplo,
  que el catálogo publique los temas ya en el orden base del dueño y que las emisoras ajenas usen ese orden sin reordenar),
  con un test que arme la misma emisora en las dos puntas y compare la secuencia. **La emisora local del dueño no cambia de
  orden** por publicarse.
- `cadenas.py` del relay acepta los dos tipos de tema (con `uri` o con `id`) y sus topes.

### 2. Las piezas

- **Pieza** = un archivo de audio en R2, identificado por (cuenta del dueño, id). Clave del objeto *(mi decisión)*:
  `temas/<cuenta_id>/<id>.opus`. Las voces del DJ (CASSETTE-FM-svb2) usarán `voces/...` con el mismo mecanismo.
- **Formato** *(mi decisión)*: Ogg Opus a 96 kbps estéreo (≈ 2,9 MB por tema de 4 min). Lo recodifica la PC del dueño,
  con la **misma normalización de volumen** que aplica su radio local (el constructor verifica cuál es). Tope por pieza:
  50 MB (≈ 70 min); un tema más largo no se publica, con un aviso en el log.
- El bucket es **privado**, nunca se lista desde afuera, y solo el sitio tiene sus credenciales.

### 3. Quién decide qué se sube: la ventana del dueño

Como el relay no calcula la agenda, **la ventana la mantiene la PC del dueño**:

1. El sitio ya sabe qué receptor tiene sintonizada qué emisora (presencia). Cuando una emisora MP3 de B está sintonizada
   en **al menos un receptor que no sea la PC que la publica** (el de otro usuario u otra PC de la misma cuenta, que no
   tiene los archivos), el sitio se lo avisa a la PC de B; y cuando deja de estarlo, también. La ventana se mantiene
   **aunque la radio local de B esté dormida** (sin oyentes propios): lo que importa es que su servicio y el puente estén
   conectados.
2. Mientras una emisora suya tenga oyentes, la PC de B calcula con su agenda **el tema actual y los próximos N** (la
   **ventana**; `ventana_mp3` en la config de la radio, por defecto **20**, ≈ 1 h 20 *(mi decisión: el usuario habló de
   10, 20 o 100; 100 son ~6,5 h y ~290 MB de subida por emisora, casi todo desperdiciado si el oyente se va a los 20 min)*;
   el sitio impone un máximo, por ejemplo 100).
3. Para los que todavía no estén en R2, **reserva** en el sitio: el sitio contesta por cada id *ya está*, *subila* (con un
   link firmado de subida) o *no hay lugar*. Una reserva vigente impide que se pida dos veces la misma pieza.
4. Recodifica y sube **de a una**, la del tema actual primero y después en orden de agenda, con un **tope de velocidad de
   subida** configurable (el constructor elige un valor por defecto prudente) y a baja prioridad de CPU (`nice`).
5. Al terminar cada subida le avisa al sitio, que la verifica (`HeadObject`: existe y el tamaño cuadra y no pasa el tope)
   y la marca lista. Si no cuadra, la borra y lo registra.
6. A medida que pasan los cortes, la ventana avanza y se repite el paso 3 con los nuevos. También se recalcula cuando
   cambia el catálogo o la agenda de la emisora (un rescan que suma o saca temas).

Así **solo puede haber en R2 lo que el dueño eligió subir**: los temas de la ventana de emisoras que alguien escucha, más lo
que queda en caché de antes. Nadie puede pedirle a la PC del dueño un archivo a voluntad.

### 4. El oyente

- Sintoniza una emisora MP3 ajena igual que una de Spotify (el sitio le da catálogo y agenda), **sin necesitar Spotify**.
- Para el tema actual y los próximos pocos *(el constructor elige cuántos; 2–3 alcanzan)*, le pide al sitio **links firmados
  de bajada** (vencen a los ~10 min). Baja **la pieza entera** a una caché local de la PC (`~/.cache/cassette-fm/piezas`,
  con tope propio y borrado de lo más viejo) y la toca con mpv desde el segundo de la agenda, como una emisora local. Un GET
  por pieza, nada de pedidos con `Range` ni streaming contra R2.
- **Si la pieza del tema que tiene que sonar no está todavía** (sintonía en frío: el dueño la está recodificando y
  subiendo, ~5–10 s), suena **la estática** de cambio de emisora hasta que llega, y entra en el segundo que corresponda.
  El sitio le avisa al receptor por su WebSocket cuando una pieza pedida queda lista (sin consultas periódicas).
- **Si la PC del dueño está desconectada**, la emisora suena mientras haya piezas en R2 para los cortes que vienen; cuando se
  terminan, el receptor la da por **fuera del aire** (y la web, el applet y el dial la muestran así) y suena el **pitido
  grave** de radio dormida en vez de la estática de sintonía (CASSETTE-FM-y0g0; si todavía no existe, la estática). Sin la PC del dueño
  conectada, la emisora no se puede sintonizar si no está en R2 la pieza del tema actual.
- Las voces del DJ no suenan en emisoras ajenas (como con Spotify) hasta CASSETTE-FM-svb2.
- Escuchar desde el celular sigue igual: la web escucha el bus del receptor (por el relay hoy, por WebRTC después).
- El dueño escucha sus propias emisoras **desde sus archivos**, como hoy; nunca baja sus propias piezas.

### 5. La caché en el sitio

- **El índice vive en memoria** en el sitio: por pieza, tamaño, estado (reservada o lista), fecha de subida y último uso
  (subida o último link de bajada firmado). Se **persiste en Neon en tandas** *(mi decisión: cada 1–2 minutos y al cerrar,
  nunca por cada pedido)* y se carga al arrancar.
- **Tope de almacenamiento** `PIEZAS_MAX_GB`, por defecto **9** *(mi decisión: 1 GB de margen bajo los 10 GB-mes, que se
  miden por pico diario)*. Antes de aceptar una reserva, si no entra, el sitio borra **lo menos usado** (`DeleteObject`,
  gratis), sin tocar lo que está reservado ni lo que se firmó para bajar en los últimos minutos. Si aun así no entra, contesta
  *no hay lugar*.
- **Red de seguridad en R2:** una regla de ciclo de vida que borra lo de más de **7 días** bajo `temas/`, por si el índice se
  pierde. Al arrancar, si el índice de Neon no coincide con R2, el constructor decide cómo reconciliar (por ejemplo, un
  `ListObjects` para borrar lo huérfano: clase A, uno cada 1000 objetos).
- Al borrar una cuenta se borran sus piezas.
- **Uso visible:** el sitio cuenta el almacenamiento y las operaciones del mes (como hoy el tráfico), lo muestra en la web y
  avisa al pasar el 80 % del tope.

### 6. Seguridad

- Las credenciales del almacenamiento (`S3_ENDPOINT`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `S3_BUCKET`) son
  **variables de entorno del sitio**, con una clave limitada a ese bucket (lectura y escritura de objetos). Ninguna PC las ve.
- **Links de subida** solo para la PC dueña de la cuenta, solo para piezas que ella reservó, con vencimiento corto (~5 min,
  que empieza a correr cuando la PC está por subir) y **el tamaño y el tipo de contenido firmados**: reusar el link solo
  pisa la misma pieza con el mismo tamaño. Lo subido se verifica (tamaño, tope) antes de marcarlo listo.
- **Links de bajada** solo para receptores con sesión (token de la cuenta), solo para piezas listas de emisoras publicadas,
  con vencimiento corto (~2 min: alcanza para empezar a bajar 3 MB) y un **límite por cuenta** de links por hora *(el constructor elige el número; holgado
  para escuchar y cambiar de emisora, corto para bajarse una caché entera)*.
- De la PC del dueño solo salen piezas de temas de emisoras publicadas, dentro de su ventana. Ninguna ruta ni nombre de
  archivo sale de la PC.
- Lo que baja el oyente es audio que toca mpv, la misma exposición que tocar cualquier archivo descargado; se verifica el
  tamaño antes de tocarlo.
- Un dueño malintencionado solo puede subir basura a sus propias emisoras.
- Si el sitio no tiene R2 configurado, las emisoras MP3 **no se publican** (y la PC lo dice en el log y en `cassette`).

### 6b. El proveedor y el tope duro

**El sitio habla S3, no R2** *(mi decisión)*: endpoint, bucket y claves por configuración, así el proveedor se elige al
instalar y se cambia sin tocar código (R2, Backblaze B2 y Filebase hablan S3; el constructor verifica en cada uno los links
firmados de subida y bajada y su vencimiento máximo).

**Qué proveedor** *(mi recomendación, con el criterio del usuario)*:

1. **Backblaze B2 sin tarjeta**, si al crear la cuenta se confirma que no la pide y que una cuenta sin tarjeta **se frena**
   al pasar el plan gratuito en vez de facturar. Es la garantía más fuerte: no hay a quién cobrarle. El riesgo es la salida,
   que no tiene tope y depende de cuánto se guarde.
2. **R2 con tarjeta** y el tope duro de la app (abajo), si B2 no cumple. Tiene mejores números (salida ilimitada), pero
   sin topes propios: la garantía la pone la app.
3. **Filebase** (5 GB, salida gratis, sin tarjeta) como alternativa si las dos anteriores fallan: la mitad de caché
   (~1.700 temas).

**El tope duro de la app**, con cualquier proveedor *(mis decisiones)*:

- **Almacenamiento:** no puede pasar el tope porque solo se sube lo que el sitio reservó, con el tamaño firmado, y el sitio
  borra antes de reservar. La regla de ciclo de vida es la red de seguridad.
- **Operaciones y salida, contadas por el sitio:** cada link firmado suma al contador del mes (en Neon, como el tráfico de
  hoy). Al **80 % del plan gratuito** de cualquier rubro el sitio **deja de firmar**: las emisoras MP3 ajenas quedan fuera
  del aire hasta el mes siguiente y la web lo dice. Todo lo demás sigue andando.
- **Lo que el sitio no ve:** un link firmado se puede reusar mientras no vence (alguien malintencionado del grupo bajando la
  misma pieza en bucle). Para eso, además de los vencimientos cortos y el límite por cuenta, **el sitio consulta el uso
  real** en la API de métricas del proveedor (R2 tiene la API GraphQL de Analytics; el constructor verifica la de B2) cada
  hora. Si el uso real pasa el 90 % del plan o se despega mucho de lo que el sitio firmó, **revoca la clave del
  almacenamiento** (anula al instante todos los links en circulación), deja de firmar y avisa en la web; se reanuda con una
  clave nueva. En el peor caso se escapa una hora de abuso: centavos.
- Además, el aviso de presupuesto del proveedor (en R2, el *budget alert* por mail) como última red.

### 7. Lo que no cambia

La emisora local del dueño (orden, sintonía, DJ), las emisoras de Spotify, la presencia, la web y su audio por el relay, el
dial y el applet: una emisora MP3 ajena se ve y se sintoniza igual que una de Spotify ajena (con su logo y quién la escucha).

## Qué queda para el constructor

- Elegir el proveedor con lo de *A verificar*, crear el bucket, la clave limitada y la regla de ciclo de vida, y documentarlo
  en `relay/README.md` y `setup.md`.
- Los contadores del tope duro, la consulta del uso real y la revocación de la clave.
- El protocolo exacto (aviso de oyentes al dueño, reserva, pieza lista, pedir links de bajada, aviso de pieza lista al
  oyente) dentro del protocolo actual del puente.
- El mecanismo del orden igual en las dos puntas, con su test.
- Recodificar: ffmpeg (sumarlo a los instaladores) o GStreamer; la normalización de volumen a aplicar.
- Tope de velocidad de subida por defecto, cuántas piezas baja el oyente por adelantado y el tope de su caché local.
- El esquema de la tabla de piezas en Neon y la reconciliación con R2 al arrancar.
- Cómo el `Reproductor` espera una pieza que no llegó (estática) y entra en el segundo justo cuando llega.
- La librería S3 del relay para firmar links y hacer `HeadObject`/`DeleteObject` (firmar es local; ojo con sumar
  dependencias pesadas a la imagen de Render).
- La documentación temática (`arquitectura.md`, `configuracion.md`, `uso.md`, `setup.md`, el README del relay) y la línea
  en `project-context.md`.

## A verificar al crear la cuenta del almacenamiento

- B2: que no pida tarjeta, qué pasa con una cuenta sin tarjeta al pasar el plan gratuito (frena o factura), si los topes
  diarios aceptan US$ 0, links firmados y su vencimiento máximo, y si tiene API de uso.
- R2: si el *checkout* pide tarjeta, la API GraphQL de uso de R2 y si una clave de API se puede revocar desde el sitio.
