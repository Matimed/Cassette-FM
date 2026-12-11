# Sitio central de cassette-fm

El sitio donde se encuentran las radios de todos. Cada PC se registra con una cuenta y se conecta **hacia afuera** al
sitio con su token (el puente, protocolo 3); el sitio le pasa las órdenes de la web (sintonizar, siguiente, anterior),
reparte el audio de cada PC a los oyentes de su cuenta, guarda la cadena que publica cada una (catálogo, agenda y logo
de cada emisora; de las de carpeta, el audio no pasa por acá: viaja como piezas por un bucket S3 donde el sitio solo reserva
lugar, firma links y cuenta lo que se usa) y cuenta el tráfico del mes para cortar el audio antes del límite del hosting. La PC sube
cada calidad una sola vez, y solo mientras alguien la escucha.

Diseño: [`docs/superpowers/specs/2026-11-26-plataforma-social-design.md`](../docs/superpowers/specs/2026-11-26-plataforma-social-design.md).

## Variables

| Variable | Qué es |
|---|---|
| `CODIGO_GRUPO` | El código que escribe quien se une al grupo para registrar su PC (al menos 8 caracteres). Cambiarlo no afecta a las cuentas que ya existen. |
| `ADMIN_PASSWORD` | La clave de la administración del sitio (al menos 8 caracteres). Ver «Administración». |
| `DATABASE_URL` | La base Postgres donde se guardan cuentas, PCs, cadenas, logos y el tráfico del mes. Sin ella, el sitio arranca igual pero **todo queda en memoria y se pierde al reiniciar** (lo avisa en el log). |
| `PORT` | Puerto donde escucha (Render la pone sola). Por defecto 8080. |
| `LIMITE_TRAFICO_GB` | Tráfico de salida por mes que da el hosting, en GB (10⁹ bytes). Por defecto 5 (el de Render gratis). |
| `CORTE_TRAFICO` | Fracción del límite a la que se corta el audio (todo lo demás sigue andando). Por defecto 0.95. |
| `AVISO_TRAFICO` | Fracción del límite a la que la web avisa. Por defecto 0.80; tiene que ser menor que `CORTE_TRAFICO`. |
| `S3_ENDPOINT` | El endpoint S3 del bucket de las piezas, `https://host` (sin camino ni usuario). Con B2: `https://s3.<región>.backblazeb2.com`. |
| `S3_BUCKET` | El nombre del bucket (privado). |
| `S3_ACCESS_KEY_ID` | El `keyID` de una clave limitada a ese bucket, con lectura, escritura, listado y borrado. |
| `S3_SECRET_ACCESS_KEY` | La clave secreta de la anterior. |
| `S3_REGION` | La región con la que se firma. Por defecto `auto` (R2); con B2 es la del endpoint (`us-east-005`). |
| `PIEZAS_MAX_GB` | Lo máximo que guarda el sitio en el bucket, en GB (10⁹ bytes; acepta decimales). Por defecto 9; antes de reservar borra lo menos usado. |
| `PIEZAS_LINKS_HORA` | Links de bajada que entrega por hora a cada cuenta. Por defecto 240. |
| `PIEZAS_LIMITE_B_DIA` | Operaciones clase B (`GetObject`, `HeadObject`) por día UTC de la cuenta gratis. Por defecto 2500. |
| `PIEZAS_LIMITE_C_DIA` | Operaciones clase C (`ListObjectsV2`) por día UTC. Por defecto 2500. |
| `PIEZAS_LIMITE_SALIDA_DIA_GB` | GB de bajada por día UTC. Por defecto 1. |
| `PIEZAS_LIMITE_A`, `PIEZAS_LIMITE_B` | Operaciones clase A y B por mes. Por defecto 0. |
| `PIEZAS_LIMITE_SALIDA_GB` | GB de bajada por mes. Por defecto 0. |
| `CF_TURN_KEY_ID`, `CF_TURN_KEY_SECRET` | Opcionales, van juntas. La clave de Cloudflare TURN (el id y el secreto que Cloudflare muestra una sola vez al crearla): con ellas el audio directo por WebRTC usa un relé TURN cuando no hay camino directo (datos móviles con CGNAT); sin ellas, solo STUN (`stun:stun.cloudflare.com:3478`) y esos casos caen al stream. El secreto no sale del sitio ni se loguea. |
| `CF_TURN_TOPE_GB` | GB de TURN por mes (de 1 a 1000) que el sitio deja pasar antes de dar solo STUN. Por defecto 200. Lo cuenta con lo que informan las PCs (`turn_bytes`); el vigilante de Cloudflare corta aparte a los 300 (ver «El tope del TURN»). |

Las cuatro `S3_*` obligatorias (`S3_ENDPOINT`, `S3_BUCKET`, `S3_ACCESS_KEY_ID` y `S3_SECRET_ACCESS_KEY`) van juntas o ninguna:
sin ellas el sitio anda igual pero **no ofrece piezas**, y las emisoras de carpetas no se publican. En todos los `PIEZAS_LIMITE_*`,
**0 es «sin límite»** y nunca corta. Los topes por día (UTC) y por mes son los del plan gratuito del proveedor, y el sitio
**deja de firmar links al 80 % de cualquiera** (ver «El almacenamiento de las piezas»). Los valores por defecto son los de la
cuenta gratis de Backblaze B2, que solo tiene topes diarios, que el proveedor hace cumplir.

Ni las claves ni la URL de la base aparecen en el log, tampoco cuando la base no contesta.

### La base: Neon

Una base Postgres gratis que **se despierta sola**: Neon suspende la base sin uso y la despierta con la próxima consulta
(Supabase gratis, en cambio, se pausa hasta que alguien la despierte a mano). El sitio lee todo al arrancar y lo tiene en
memoria, así que casi no la consulta.

1. Crear un proyecto en [neon.tech](https://neon.tech) (región cerca de la de Render).
2. En *Connection Details*, copiar la cadena de conexión (la directa o la del pooler: el sitio anda con las dos) y cargarla como `DATABASE_URL`.
   Tiene que terminar en `?sslmode=require`:
   `postgresql://<usuario>:<clave>@<host>.neon.tech/<base>?sslmode=require`

Las tablas se crean solas la primera vez.

### El almacenamiento de las piezas

Las emisoras de carpetas se comparten como **piezas**: cada tema, recodificado a Ogg Opus por la PC de su dueño, se sube a un
bucket S3 privado y los oyentes lo bajan de ahí. El audio **no pasa por el sitio**: el sitio lleva el índice (en memoria, y
en Postgres cada 10 minutos si cambió), reserva lugar, borra lo menos usado y firma links.

- **El bucket** (cómo crearlo en Backblaze B2, con su clave limitada y la regla de 7 días bajo `temas/`):
  [`docs/setup.md`](../docs/setup.md#51-montar-el-sitio-una-sola-vez). Los objetos son `temas/<cuenta>/<id>.opus`.
- **Qué firma el sitio.** Subida: solo a la PC que publica, para una pieza que reservó, con el tamaño y el tipo firmados y
  300 s de vida. Bajada: a cuentas con sesión, de piezas listas de emisoras publicadas, con 120 s de vida y hasta
  `PIEZAS_LINKS_HORA` por hora y cuenta. Una PC no quema la cuota: 100 reservas vigentes, 3 verificaciones por reserva y 300
  operaciones por hora.
- **El tope.** El sitio cuenta cada link firmado y cada pedido al bucket, por mes y por día UTC (`uso_piezas`). Al 80 % de
  cualquier tope, o de `PIEZAS_MAX_GB`, deja de firmar: las emisoras MP3 ajenas quedan *fuera del aire* y la web lo dice, y
  el resto del sitio sigue andando. El corte por un tope del día se levanta solo a las 00:00 UTC.
- **El uso** se ve en `GET /api/estado`, en `piezas`: `{usado, max, mes, dia, limites, cortado, aviso}`. `cortado` es el
  motivo del corte (o `null`).
- **`POST /admin/piezas/reanudar`** (con la clave de administración, ver «Administración») levanta un **corte manual**
  (que el sitio lee al arrancar de la clave `corte_piezas` de la tabla `ajustes`: hoy no hay ruta para fijarlo, se escribe
  ahí a mano) y contesta `{"cortado": motivo-o-null}`. No levanta un corte por tope
  del plan: ese se va solo cuando el mes o el día lo permiten, y la respuesta trae el motivo que sigue vigente. Sin
  clave, 401.

```fish
curl -s -X POST -H @$h https://<servicio>.onrender.com/admin/piezas/reanudar     # con el archivo de encabezados de «Administración»
```

### Las voces compartidas

Cada **corte** de una emisora publicada tiene una voz del DJ que fabrica una PC (la primera que lo reserva) y oyen todas. El
audio tampoco pasa por el sitio: el clip (Ogg Opus, hasta 512 KB) va al mismo bucket, en
`voces/<cuenta del dueño>/<hash de la emisora>/<corte>-<nonce de la reserva>.opus`, con un link de subida y otro de bajada. El árbitro es
`cassette_relay/voces.py`; los mensajes del control (`reservar_corte`, `subir_voz`, `voz_lista`, `pedir_voces`, `soltar_corte` y el empuje
`voz`) están en [`docs/arquitectura.md`](../docs/arquitectura.md#el-dj).

- **Reserva.** Una por receptor y emisora, 60 por hora y cuenta; vale 180 s o hasta 20 s antes del corte. Repetir el pedido
  con la reserva viva devuelve la misma sin extenderla. Solo el dueño puede reservar un corte `extra`.
- **Links.** Subida: 60 s de vida, `Content-Length` y `Content-Type` firmados, hasta 3 por reserva. Bajada: hasta 600 s.
- **Entrega.** `voz_lista` verifica con `HEAD` (3 veces como mucho por reserva); la PC tiene que entregar antes del `inicio_voz`.
- **Memoria y limpieza.** Las reservas, las voces y lo dicho hace poco viven en memoria: al reiniciar el sitio se pierden y
  se borra todo `voces/`. Una voz se borra 10 minutos después de su corte y cada 5 minutos se barren los huérfanos. Los
  objetos no necesitan regla de vencimiento en el bucket.
- **Cuotas.** Cuentan en las de las piezas: con el corte de las piezas (`cortado`) no se firma ni se verifica nada. Sin
  almacenamiento el sitio contesta `sin_voces`; el tope por minuto de cada PC (compartido con el de la agenda) contesta `muchas`.

## El tope del TURN

Cloudflare regala 1.000 GB de TURN por mes y cobra lo que pase, y su límite de gastos no cubre TURN. Para que **nunca
cobre** hay tres capas que no dependen unas de otras:

1. **El vigilante** ([`vigilante-turn/`](vigilante-turn/README.md)): un Worker de Cloudflare (plan gratis) que cada 5
   minutos lee los GB de TURN del mes de toda la cuenta y, a los 300, **borra la clave de TURN** (no se generan más credenciales;
   las ya dadas valen hasta vencer, como mucho 1 h) y avisa por ntfy. Anda aunque el sitio esté caído o tenga un bug. Su README tiene el
   despliegue, el token con permisos mínimos, la suscripción en la app ntfy y cómo rehabilitar TURN con una clave nueva.
2. **El contador del sitio**: cada PC informa por minuto los bytes que mandó por TURN y el sitio los suma por mes en la
   base; a `CF_TURN_TOPE_GB` (200) deja de dar credenciales TURN. Se ve en `/api/estado` (`turn: {usado, tope}`).
3. **Credenciales por cuenta**: 1 h de validez, 20 pedidos por hora y por cuenta. El secreto que tiene el sitio solo
   sirve para generar credenciales: no puede leer el consumo ni borrar la clave.

Como último aviso, **alertas de facturación por mail** en el panel de Cloudflare: *Manage Account → Billing →
Billable Usage → Notifications* (o *Notifications → Add → Usage Based Billing*), con un umbral de 1 USD.

## Probarlo en esta PC

Los comandos son de fish (la shell de esta PC). Las claves van por el entorno, así no quedan en la línea de comandos de
ningún proceso.

Con una base Postgres descartable en Docker (`scripts/postgres-de-prueba.sh` la levanta, o reusa, en
`127.0.0.1:55432` y muestra su DSN):

```fish
begin
    set -lx CODIGO_GRUPO 'un-codigo-de-prueba'
    set -lx ADMIN_PASSWORD 'una-clave-de-admin'
    set -lx DATABASE_URL (scripts/postgres-de-prueba.sh)
    cd relay; ../.venv/bin/python -m cassette_relay
end
```

Sin `DATABASE_URL` anda igual, en memoria. Con Docker:

```fish
docker build -t cassette-relay relay/
begin
    set -lx CODIGO_GRUPO 'un-codigo-de-prueba'
    set -lx ADMIN_PASSWORD 'una-clave-de-admin'
    docker run --rm -p 8080:8080 -e CODIGO_GRUPO -e ADMIN_PASSWORD cassette-relay
end
```

La página está en `http://127.0.0.1:8080/`; desde el teléfono en el wifi de casa, `http://<IP de esta PC>:8080/`.

## Publicarlo en Render (plan gratis)

Render construye la imagen directo desde GitHub con este `Dockerfile` y redespliega solo con cada push que toque
`relay/` en la rama de cada servicio: no hace falta Docker Hub ni *Manual Deploy*. Los dos servicios están declarados
en [`render.yaml`](../render.yaml), en la raíz del repo (un *Blueprint*):

| Servicio | Rama | Para qué |
|---|---|---|
| `cassette-fm` | `main` | producción: la radio estable |
| `cassette-fm-dev` | `cadenas-compartidas` | desarrollo ([`docs/prueba-sitio-dev.md`](../docs/prueba-sitio-dev.md)) |

Los dos son Docker, plan **Free**, región **Virginia**, con *Health Check Path* `/salud`. Los cambios a `relay/tests/`,
`relay/vigilante-turn/` y a los `.md` no redespliegan.

**Crearlo (una vez):**

1. Si había servicios armados con *Existing Image* (de cuando la imagen se publicaba en Docker Hub), anotá sus variables
   de *Environment* y **borralos**: Render no pasa un servicio de imagen a uno de repo, y el subdominio
   (`cassette-fm.onrender.com`) sale del nombre, así que el nombre tiene que quedar libre. El sitio queda fuera del aire
   unos minutos; las PCs se reconectan solas.
2. *New* → *Blueprint* → el repo `Matimed/Cassette-FM` (la primera vez, autorizar la app de Render en GitHub), rama
   `cadenas-compartidas` (la que tiene el `render.yaml`).
3. Render pide las claves (`sync: false`). En el de desarrollo: `CODIGO_GRUPO`, `ADMIN_PASSWORD`, `DATABASE_URL`,
   `S3_ACCESS_KEY_ID` y `S3_SECRET_ACCESS_KEY`. En el de producción, mientras `main` tenga el relay de la v0.1.0, son
   las de ese relay: `INGEST_TOKEN` y `MASTER_PASSWORD`. Nunca van en el archivo. No hace falta `PORT`.
4. *Apply*. El primer build tarda unos minutos; después, `curl -s https://<servicio>.onrender.com/salud` dice `ok`.

Las variables opcionales de la tabla de arriba (`CF_TURN_*`, `PIEZAS_*`, `LIMITE_TRAFICO_GB`…) se cargan a mano en
*Environment* del servicio. Cambiar algo del `render.yaml` (en la rama del Blueprint) se aplica solo al pushear.

**Cuidado con `main`.** Producción se actualiza con cada commit a `main` que toque `relay/`, y una PC y un sitio de
versiones de protocolo distintas no se hablan. Antes de fusionar en `main` un cambio de protocolo, poné *Auto-Deploy*
en *Off* en `cassette-fm` (o `autoDeployTrigger: off` en el `render.yaml`), actualizá las PCs y recién ahí desplegá.
Cuando `cadenas-compartidas` se fusione en `main`: pasá el Blueprint a la rama `main` (*Blueprint* → *Settings*) y
cambiá las claves de `cassette-fm` (en el `render.yaml` y en *Environment*) de `INGEST_TOKEN` y `MASTER_PASSWORD` a
`CODIGO_GRUPO`, `ADMIN_PASSWORD` y `DATABASE_URL`, con su base en Neon.

**Sin Blueprint**, cada servicio se crea igual a mano: *New* → *Web Service* → *Git Provider* → el repo, la rama,
*Language* Docker, *Root Directory* `relay`, *Dockerfile Path* `./Dockerfile`, *Docker Build Context* `.`,
*Auto-Deploy* *On Commit*, plan Free, *Health Check Path* `/salud` y las variables.

Para un sitio de otro grupo (otro repo, un fork), cambiá `repo`, los nombres y el bucket en el `render.yaml`.

## Qué esperar del plan gratis

- **Se duerme sin PCs conectadas.** Render apaga el servicio tras 15 min sin tráfico entrante. Con una PC conectada no
  pasa, porque el puente manda un `latido` cada 2 min. Si se durmió, el primero que abre la página lo despierta en
  alrededor de un minuto.
- **Corte a los 100 min.** Render corta un pedido HTTP a los 100 min, y el audio es un pedido HTTP. La página reabre
  el audio sola, con un hueco de 1 o 2 segundos.
- **5 GB de salida por mes.** Pasarse suspende todos los servicios gratis de la cuenta hasta fin de mes, así que el sitio
  cuenta todo lo que sirve (el audio a medida que sale; cada otra respuesta, con su cuerpo y unos 300 bytes de
  encabezados) y corta el audio al 95 % (`CORTE_TRAFICO`). El contador vive en la base: sobrevive a los reinicios.
- **Reinicios.** Cuentas, cadenas y logos están en la base; cada PC se reconecta sola y no vuelve a subir lo que no cambió.
  Si la base falla al guardar una cadena o una agenda, el sitio le corta el control a esa PC: reconecta y su bienvenida
  le dice lo que de verdad quedó guardado. Lo mismo si manda dos cadenas a menos de 10 s (la PC ya espera 11).
- **750 horas por mes**, justo para un servicio prendido todo el mes.

## Instalarla como app (Android)

Abrí `https://<servicio>.onrender.com/` en Chrome y, desde el menú ⋮ de la propia página, tocá *Instalar app* (también está en el
menú de Chrome). Queda con su ícono, sin la barra de Chrome y con
el splash oscuro; la reproducción sigue con la pantalla apagada y se maneja desde las notificaciones.

## Cuentas y credenciales

- **La PC** se registra con el código del grupo (`POST /api/registro`) y recibe un token que guarda ella; el sitio solo
  guarda su huella. Con ese token abre el control y el audio (`/casa/control`, `/casa/audio`), sube logos y maneja la
  cuenta (`/casa/…`). La primera PC de la cuenta es la que publica la cadena; las que se suman después son receptores.
- **La web** entra con un link de un solo uso que pide la PC (`POST /casa/link-web`), que vence a los 10 minutos. Abrir
  el link muestra una página con un botón *Entrar*; recién al tocarlo se gasta el link y queda la cookie de sesión por
  180 días. Así, la vista previa que arman las apps de mensajería (que abren el link solas) no lo quema ni se lleva la
  sesión. *Salir* anula en el sitio esa cookie y solo esa (las demás sesiones de la cuenta siguen): una copia que alguien
  se haya llevado deja de valer. La PC puede cerrar todas las sesiones de la cuenta.
- **Otra PC** (o una reinstalada) se suma con un link de un solo uso para asociar, que se pide desde la web
  (`POST /api/links/pc`) o desde la administración. Queda como receptor, salvo que la cuenta ya no tenga ninguna PC que
  publique (se perdió o se desasoció desde la web): entonces pasa a publicar ella.
- **Desasociar** una PC (desde la web, en *Tus PCs*) la corta en el acto. Si era la que publicaba y la cuenta tiene otras,
  publica una de ellas: la que se conectó por última vez (si el sitio no lo sabe, la última que se sumó). Esa PC se
  reconecta sola y su bienvenida le avisa que ahora publica.
- Después de 5 intentos fallidos en un minuto (código del grupo, links, clave de administración, todos juntos), esas
  tres puertas quedan bloqueadas un minuto, también con lo correcto. Las sesiones y los tokens ya emitidos siguen. Un
  pedido a `/admin/` sin `Authorization: Bearer` no cuenta (los bots que barren rutas no bloquean a nadie).

## Rutas

| Ruta | Quién | Qué hace |
|---|---|---|
| `POST /api/registro` `{codigo, usuario, nombre, pc}` | cualquiera | Cuenta nueva con su primera PC: 201 `{token, usuario, publica: true}`. |
| `POST /api/asociar` `{link, pc}` | cualquiera | Suma una PC con el link: 201 `{token, usuario, publica}` (`publica` es `true` solo si la cuenta no tenía ninguna PC que publique). |
| `GET /<usuario>` | cualquiera | La página de la web (`index.html`) abierta en la cadena de ese usuario (la web muestra solo esa cadena); 404 si no es un nombre de usuario válido. Las rutas del sitio (`/api/…`, `/casa/…`, `/web/…`, `/admin/…`, `/entrar/…`, `/salud`) tienen prioridad. |
| `GET /entrar/<link>` | cualquiera | La página con el botón *Entrar* (no gasta el link ni dice de quién es). |
| `POST /entrar` (formulario, campo `link`) | cualquiera | El botón: gasta el link, pone la cookie y manda a `/`; si el link no vale, a `/?entrar=vencido` (o `/?entrar=bloqueado`). Un formulario de otro sitio (`Origin` ajeno) recibe 403. |
| `POST /api/salir` | sesión | Anula esa sesión en el sitio (se anota la huella del cuerpo firmado de la cookie hasta que vence; las otras sesiones de la cuenta siguen) y le pide al navegador que la borre: 204. |
| `GET /api/estado` | sesión | `{usuario, nombre, aviso_publicadora, receptor, receptores, calidades, trafico, turn, piezas}` (`turn`: `{usado, tope}` en bytes de TURN del mes) (`aviso_publicadora`: el aviso vigente de la PC que publica cuando `receptor` es otra, o `null`) (`piezas` es `null` sin almacenamiento); con `?pc=<id>` el `receptor` es esa PC (de tu cuenta, en línea o no; 404 si no es tuya). La web guarda la elegida y la manda en todas sus llamadas. |
| `POST /api/sintonizar` `{usuario?, estacion}` | sesión | Orden al receptor elegido (o al de `?pc=<id>`, que tiene que ser de tu cuenta: si no, 404); también `/api/siguiente` y `/api/anterior`. `POST /api/locutor` `{muteado: bool}` (otro tipo da 400) le manda a esa PC la orden `locutor`: mutear o no las voces del locutor en esa radio (vale para todas sus emisoras; solo la cuenta, un invitado recibe 403), y el estado de la radio trae `locutor_muteado`. Sin `usuario` (o con el tuyo) es una emisora tuya; con el de otra cuenta, la receptora pide la emisora al sitio. 404 si ese usuario o esa emisora no existen en la cadena publicada; 503 sin receptor en línea. |
| `GET /api/origenes` | sesión | Las carpetas (`{id, nombre}`, nunca rutas) y voces (`{alias, idioma}`) que dijo la PC **que publica** de la cuenta; vacío si todavía no dijo; 503 si no está en línea. |
| `GET /invitado/<secreto>` | cualquiera | La página con el botón *Entrar* de una invitación (no la gasta ni dice de quién es; sin scripts, `no-store`). |
| `POST /invitado` (formulario, campo `secreto`) | cualquiera | El botón: si la invitación vale, pone la cookie `invitado` (firmada, `HttpOnly`; dura lo que le queda a la invitación; 30 días en las viejas sin vencimiento) y manda a `/`; si no, a `/?invitacion=vencida` (o `bloqueado`). Intentos fallidos cuentan para el bloqueo de los links. |
| `POST /api/invitaciones` `{nombre, control, duracion, pc?}` | sesión | Crea una invitación (`duracion`: `30m`, `3h`, `6h`, `12h`, `48h`; `nombre` de 1 a 40): 201 `{invitacion, link}`. 400 si algo no vale, 404 si `pc` no es de tu cuenta, 409 sin PC conocida o con 10 vigentes, 429 pasadas 20 por hora. |
| `GET /api/invitaciones` | sesión | `{invitaciones: [{id, nombre, control, vence_en, pc, pc_nombre, en_linea, oyentes}]}`; `oyentes` sale del campo `invitados` del último estado de la PC. |
| `DELETE /api/invitaciones/<id>` | sesión | Corta la invitación: invalida la cookie en el acto, revoca sus credenciales TURN y manda `cortar_invitacion` a su PC. 404 si no es de tu cuenta. |
| `GET /api/webrtc/ice` | sesión | `{iceServers}` para armar la conexión directa: STUN y, con la clave de Cloudflare, TURN con credenciales de 48 h (por cuenta, con `customIdentifier` = id de la cuenta; el sitio las guarda 24 h y pide como mucho 20 por hora y por cuenta, y pasado eso o el tope del mes da solo STUN; si Cloudflare no contesta, solo STUN y un warning sin la clave). |
| `POST /api/webrtc` `{sdp}` (`?pc=` opcional) | sesión | Audio directo de la PC al navegador: valida que `sdp` sea texto que empiece con `v=0` y de hasta 16 KB (400, 413) y se lo manda al receptor como la orden `webrtc {sdp, ice_servers}` (espera hasta 15 s); devuelve `{ok, sdp}` con la respuesta de la PC. 10 ofertas por minuto y por cuenta (429); 503 sin PC en línea; 409 con el texto de la PC si no puede (por ejemplo, sin aiortc). El sitio solo señaliza: el audio no pasa por él, y el SDP no se loguea. |
| `GET /api/webrtc/ice`, `POST /api/webrtc` | cookie de invitado | Lo mismo para un invitado, siempre contra la PC prestada (`?pc=` se ignora): `ice` da **solo TURN** (`{iceServers, politica: "relay"}`; 503 sin TURN o con la PC fuera de línea); la oferta se filtra con `solo_relevo` (sin candidatos `host`/`srflx`, con `c=`, `o=`, `rtcp`, `raddr` y el puerto del `m=` anonimizados; 400 si no queda relevo), llega a la PC como `webrtc {sdp, ice_servers, invitacion, vence_en?}` y la respuesta de la PC se filtra igual (502 si no trae relevo). 10 ofertas por minuto y por invitación. Con control también `/api/cadenas`, `/api/sintonizar`, `/api/siguiente`, `/api/anterior` y `/api/saltar`; siempre `/api/estado` (sin la lista de emisoras si no tiene control) y `/api/icono/…`. Todo lo demás da 403, y con la invitación cortada o vencida, 401 `{error: "la invitación terminó"}`. |
| `POST /api/emisoras` `{nombre, spotify \| carpeta, voz?, idioma?}` | sesión | Crea una emisora: valida la forma (nombre con lista blanca de caracteres, id de playlist de 22 sacado del link, id de carpeta de 16 hex; 400 si no) y manda `crear_emisora` a la PC que publica de la cuenta (nunca al receptor elegido); 10 por hora y por cuenta (429); 503 sin esa PC en línea; 409 con el texto fijo de la PC si la rechaza. 200 quiere decir «aceptada»: el resultado llega por el `aviso` del estado. |
| `GET /api/cadenas` | sesión | Con `ETag`/`If-None-Match` (304 si no cambió). `{cadenas: [{usuario, nombre, emisoras: [{nombre, icono, oyentes: [{usuario, nombre}]}]}]}`: las cadenas de todos, la tuya primero, con el logo (`icono` es una ruta `/api/icono/…?v=`) y quién escucha cada emisora, sin contarte a vos. |
| `GET /api/presencia` | sesión | `{escuchando: [{usuario, nombre, sintonia: {usuario, emisora}}]}`: quién escucha qué (una vez por cuenta, sin quien pregunta). Con `ETag`/`If-None-Match`: 304 si no cambió. |
| `GET /api/escuchar?calidad=64` | sesión | El MP3 en vivo del receptor (32, 64, 96 o 160 kbps). 503 si se terminó el tráfico del mes. |
| `GET /api/icono/<usuario>/<emisora>?v=<versión>` | sesión o token de la PC | El logo publicado de una emisora de cualquier cadena (la PC los baja con su token para las ajenas). |
| `POST /api/links/pc` | sesión | `{url}` para asociar otra PC a la cuenta. |
| `DELETE /api/pcs/<id>` | sesión | Desasocia una PC de la cuenta (se corta en el acto); si publicaba, otra de la cuenta pasa a publicar. |
| `POST /casa/link-web` | token de la PC | `{url}` para entrar a la web. |
| `GET /casa/cuenta` | token de la PC | `{usuario, nombre, pc, publica, pcs}`. |
| `POST /casa/cerrar-sesiones` | token de la PC | Cierra todas las sesiones de la web de la cuenta y corta todas sus invitaciones (avisándole a cada PC). |
| `DELETE /casa/cuenta` | token de la PC | Borra la cuenta con lo que publicó y corta sus PCs. |
| `GET /admin/cuentas` | administración | `[{usuario, nombre, pcs}]`. |
| `DELETE /admin/cuentas/<usuario>` | administración | Borra una cuenta. |
| `POST /admin/cuentas/<usuario>/link-pc` | administración | `{url}` para asociar una PC nueva a esa cuenta. |
| `POST /admin/piezas/reanudar` | administración | Levanta un corte manual de las piezas: `{cortado}` con el motivo que sigue vigente, o `null`. 404 si el sitio no tiene piezas. |
| `GET /salud` | cualquiera | `ok`. |

**Invitaciones (protocolo 6).** La PC avisa `protocolo: 6` en el `hola`. El sitio es la autoridad: las invitaciones viven en la base
(con la huella SHA-256 del secreto, que no se guarda) y la PC solo marca conexiones, aplica el cupo y obedece. Mensajes nuevos:

| Dirección | Mensaje | Efecto |
|---|---|---|
| sitio → PC | `webrtc {id, sdp, ice_servers, invitacion?, vence_en?}` | `invitacion` (id entero) y `vence_en` (segundos) solo si la oferta es de un invitado; sin `vence_en` es una invitación vieja sin vencimiento (las nuevas duran a lo sumo 48 h). La PC arma la conexión con `iceTransportPolicy=relay` y falla si no consigue relevo; con el cupo de invitados lleno contesta un error fijo sin sacar a nadie. |
| sitio → PC | `cortar_invitacion {id}` | cierra todas las conexiones de esa invitación. Se atiende en el hilo que lee el control, sin esperar a la cola de órdenes ni al lock de la fuente. |
| sitio → PC | `invitaciones_vigentes {ids}` | justo después de la bienvenida (y de nuevo al reconectar): la PC cierra las conexiones de invitados que no estén en la lista (las de la cuenta no se tocan). Mismo hilo que `cortar_invitacion`. |
| sitio → PC | `sintonizar {…, invitacion?}` | `invitacion` es el nombre (1 a 40) de la invitación con control que cambió de emisora: la PC deja el aviso «<nombre> puso <emisora>» solo si la orden se cumplió. |
| PC → sitio | `estado {…, invitados: {"<id>": n}}` | las conexiones de invitados por invitación (vacío sin WebRTC); un cambio de quién o cuántos manda un estado nuevo. Es lo que alimenta los `oyentes` de `GET /api/invitaciones`. |

**TURN de invitados.** Cada invitación pide a Cloudflare sus propias credenciales, que viven **lo que le queda a la invitación** (48 h si
no vence); el sitio las reusa hasta **24 h** o hasta que vencen (en
`GET /api/webrtc/ice`, en `POST /api/webrtc` y en los reintentos de la web, para no gastar los 20 pedidos por hora) y las **revoca**
al cortar o vencer la invitación. Las credenciales compartidas de la cuenta nunca llegan a un invitado. El tráfico de los invitados
cuenta para el tope del TURN como el de las cuentas. No pueden durar menos que la escucha: Cloudflare no deja renovar la
reserva TURN con credenciales vencidas, y con 900 s el audio de un invitado se cortaba a los ~17 min (visto el 10/12/2026).

El *receptor elegido* es, entre las PCs de la cuenta conectadas, la que tiene oyentes de la web; si ninguna, la que dice
tener oyentes en su último estado (la PC lo manda cuando cambian); si no, la última que se conectó.
Los pedidos JSON van con `Content-Type: application/json` y hasta 4 KB.

**Emisoras de otras cadenas.** Las órdenes solo van a los receptores de la cuenta de la sesión: nadie le cambia la emisora a
otra cuenta. Por el control (`/casa/control`) el sitio contesta `pedir_emisora` con el catálogo, la agenda y el desfase de
reloj del dueño; empuja `agenda_ajena` y `emisora_quitada` solo a las PCs sintonizadas en esa emisora y reparte el
`directorio` y la `presencia` a todas, a lo sumo una vez por segundo y solo si cambiaron (el tráfico cuenta). Los mensajes
están en [`docs/arquitectura.md`](../docs/arquitectura.md#escuchar-por-la-red), junto con los de las piezas (`oyentes_mp3`,
`reservar_pieza`, `pedir_piezas`…).

## Administración

Con la clave de `ADMIN_PASSWORD` en el encabezado. Para no dejarla en el historial ni en la línea de comandos, se lee
con `read -s` y va por un archivo temporal de encabezados de curl:

```fish
read -s -P 'clave de administración: ' clave
set h (mktemp)    # ya nace con modo 600
printf 'Authorization: Bearer %s\n' $clave > $h; set -e clave

# las cuentas, con sus PCs
curl -s -H @$h https://<servicio>.onrender.com/admin/cuentas

# borrar una cuenta (un usuario malintencionado, o una perdida sin sesión en ningún lado)
curl -s -X DELETE -H @$h https://<servicio>.onrender.com/admin/cuentas/<usuario>

# link para asociar una PC nueva a una cuenta cuyo dueño ya no tiene ninguna sesión
curl -s -X POST -H @$h https://<servicio>.onrender.com/admin/cuentas/<usuario>/link-pc

rm $h
```

Una clave equivocada cuenta como intento fallido (ver «Cuentas y credenciales»): tras el quinto, 429 por un minuto.

## Tests

Corren con el pytest del repo:

```fish
.venv/bin/pytest relay/tests
```

La lógica de la web está aparte, en `web/social.js` (un módulo sin DOM que `index.html` importa), y se prueba con
`node --test relay/web/tests/`; el pytest de arriba también la corre (si hay `node`) y revisa que el script de
`index.html` compile.

Los del almacén y del arranque con base también corren contra Postgres si está `CASSETTE_TEST_PG`:

```fish
env CASSETTE_TEST_PG=(scripts/postgres-de-prueba.sh) .venv/bin/pytest relay/tests
```
