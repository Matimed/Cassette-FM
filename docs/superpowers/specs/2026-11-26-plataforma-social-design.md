# Plataforma social: un sitio central con las cadenas de todos — diseño

Fecha: 26/11/2026. Estado: **aprobado por el usuario el 27/11/2026**. Este documento describe la plataforma entera a grandes rasgos y la
**primera entrega** en detalle; las siguientes se diseñan aparte.

Antecedentes: [radio en red](2026-11-18-radio-en-red-design.md) (enfoque "cada cliente con su Spotify", cupo de Spotify),
[puente a la nube](2026-11-19-puente-nube-design.md), [relay](2026-11-19-relay-nube-design.md),
[claves](2026-11-19-claves-relay-design.md), [web del relay](2026-11-19-web-del-relay-design.md),
[radio por oyentes](2026-11-20-radio-por-oyentes-design.md). Hosting:
[`relevamiento/hosting-sitio-central.md`](../../relevamiento/hosting-sitio-central.md).

## Intención

Hoy cada usuario de cassette-fm que quiere escuchar su radio fuera de casa levanta **su propio relay** desde cero. Un
amigo del usuario lo hizo y le pasó una clave: el usuario pudo escuchar sus radios, pero solo **lo mismo que escuchaba el
amigo**, y cambiar de emisora era cambiársela a él.

El usuario quiere convertirlo en algo **social**: un solo sitio para el grupo de amigos, donde cada uno tiene su
**cadena** (todas sus emisoras) y se puede pasar por las cadenas de los demás, escuchar **con** alguien (la misma emisora,
en el mismo segundo) o escuchar **otra** emisora de su cadena sin molestarlo, todo desde la web, en cualquier dispositivo.

No es un producto ni algo para el público: es una app para divertirse con amigos. Las políticas de Spotify no preocupan
(uso personal); la regla que sí se respeta es la de Spotify Premium: **una cuenta suena en un dispositivo a la vez**. Por eso
cada oyente escucha con **su propia cuenta**: dos amigos con dos cuentas Premium pueden escuchar dos emisoras distintas de la
misma cadena a la vez.

## Decisiones del usuario (26/11)

- **Un sitio central** con una página por usuario: su cadena con todas sus emisoras; nadie levanta su propia web.
- **Solo Spotify** para lo compartido (lo de carpetas mp3 no es cómodo ni común). *Reabierto el 01/12: las emisoras de
  carpetas se comparten con piezas en R2, ver [cadenas MP3](2026-12-01-cadenas-mp3-r2-design.md).*
- **La web es la interfaz principal** (anda en cualquier dispositivo).
- **La música sale de la cuenta de cada oyente**; la programación (agenda, corrimientos, pedidos) y las voces del DJ son de la
  emisora y se comparten entre todos sus oyentes.
- **Cada usuario tiene el programa instalado y corriendo** (con Soloist) en su PC: es un costo asumible. Su PC es su
  **receptor** (enfoque A): sintoniza con su Soloist, mezcla en su bus, y desde el celular se escucha esa PC a través del
  sitio. La reproducción en el navegador (enfoque B) queda como **salida a futuro** para no depender de la instalación local.
- **Cada PC publica su propio catálogo**; no se muda la lógica de la agenda a la web. A la larga lo ideal sería crear las
  emisoras desde la web y no necesitar nada prendido para que otros escuchen; por ahora no.
- **Construcción: hacer crecer el relay actual** hasta que sea el sitio central (enfoque 1, abajo).
- **Primero la presencia** (ver quién escucha cada emisora). Después, comentarios tipo "vivo de Instagram" y pedidos de temas
  con el nombre de quien pidió, que el DJ anuncie.
- **Todos ven todas las cadenas** por ahora. Perfiles con *follow* (las cadenas de quien seguís, a mano) quedan para después.
- **Registro desde la instalación**, no por invitación: al instalar, la PC se registra y crea la cuenta nueva asociada a esa
  máquina.
- **Pedidos en una emisora ajena** (lo que encolás en tu Spotify mientras escuchás la de otro): suenan **solo para vos** (ver
  §6).
- **El DJ a demanda y compartido** (segunda entrega, idea del usuario): la voz de un corte la fabrica el receptor de quien
  está escuchando esa emisora, la publica, y cualquiera que la sintonice la usa; cada frase se fabrica una sola vez. La voz
  es de la emisora; cada uno redacta con su modo (plantillas o LLM).
- **El DJ sigue hablando encima de la música** con el ducking, como hoy.
- **Hosting: seguir en Render** (5 GB de tráfico por mes) y evaluar el pase a OVHcloud cuando ande o se agote el límite
  (CASSETTE-FM-4iil).

## Restricciones

- **Spotify, modo desarrollo:** 5 usuarios por app (desde 02/2026) y el dueño de la app con Premium. Cada usuario ya crea su
  propia app para Soloist, así que **cada uno usa su propio Client ID** y el cupo no es un problema. La Web API solo devuelve
  los temas de las playlists **que el usuario creó o colabora**: por eso el dueño de la emisora publica los temas (URI,
  duración y datos), y el oyente solo reproduce URIs.
- **Premium suena en un dispositivo por cuenta.** Si la misma cuenta suena en otro lado, la radio se apaga y avisa (como hoy).
- **La agenda es determinista**: `secuencia(estacion, instante)` depende del nombre de la emisora (semilla), sus temas, el
  corrimiento y los pedidos en curso. Dos receptores con esos mismos datos y relojes parecidos suenan en el mismo segundo.
  Las voces del DJ **no corren la agenda** (se superponen al corte); la corren los pedidos y los salteos.
- **El reproductor de Spotify ya toca cualquier emisora con URIs**: le da `play` a una lista de `uris` sacada de la agenda,
  sin contexto de playlist (`reproductor_spotify.py`).
- **Render gratis:** 512 MB de RAM, un puerto, sin disco (todo en memoria se pierde al reiniciar), se duerme a los 15 min sin
  pedidos ni mensajes entrantes (el `latido` del puente lo evita mientras haya una PC conectada), corta los pedidos HTTP a los
  100 min y **5 GB de tráfico saliente por mes**; al pasarse sin tarjeta suspende todos los servicios gratuitos hasta fin de
  mes. 5 GB son ~116 horas de escucha por mes a 96 kbps **para todo el grupo**. El Postgres gratuito de Render vence a los
  30 días (verificar), así que la base va afuera.
- **Desarrollo con TDD**, en la rama `cadenas-compartidas`, commits en español. El relay es un proyecto aparte en `relay/` que no importa nada
  de `cassette_fm`; sus tests corren con el pytest del repo y pueden conectar el puente real contra el relay.

## Objetivos, no objetivos, anti-objetivos

**Objetivos (de toda la plataforma)**

- Un sitio central con cuentas, una cadena por cuenta y todas las emisoras de Spotify de cada una.
- Escuchar cualquier emisora de cualquier cadena con la misma programación que su dueño, con tu propia cuenta, en paralelo
  con los demás.
- Ver quién está escuchando cada emisora ahora y caer en la misma con un toque.
- Las emisoras siguen disponibles aunque la PC de su dueño esté apagada.
- Más adelante: voces del DJ compartidas, comentarios, pedidos con nombre, perfiles con *follow*, reproducción en el
  navegador, crear emisoras desde la web.

**No objetivos de la primera entrega**

- Voces del DJ en emisoras ajenas (las emisoras ajenas suenan sin voces; las propias, con tu DJ como hoy).
- Comentarios, pedidos compartidos, perfiles con *follow*.
- Reproducir en el navegador sin receptor (enfoque B).
- Crear o editar emisoras desde la web.
- Publicar emisoras de carpetas mp3.
- Mudar el hosting.

**Anti-objetivos (sería un fracaso aunque "funcione")**

- Que escuchar la emisora de otro le cambie algo a él: su emisora, su volumen, su agenda o lo que suena en su PC.
- Que dos oyentes de la misma emisora queden desfasados en silencio (más allá de unos segundos) sin que nada lo corrija.
- Que una cuenta de Spotify o un token de un usuario pase por el sitio o quede guardado en él.
- Que el sitio quede abierto: que alguien que encuentre la URL pueda crear cuentas o escuchar sin estar registrado.
- Que la radio local de cada uno suene distinto o peor (latencia de sintonía, DJ, volumen, sueño por oyentes) por esto.
- Que la PC de un usuario caída, un mensaje roto o un usuario malintencionado del grupo tire el sitio o afecte a los demás.
- Pasarse del límite de tráfico de Render sin enterarse antes.

## Enfoques considerados

**Para la plataforma** (dónde suena la música de quien escucha):

- **A. Tu PC es tu receptor** (elegido para empezar). Reusa el reproductor de Spotify (~0,4 s de sintonía), el bus, el
  ducking, el puente y la web. Anda en cualquier dispositivo y con la pantalla bloqueada (es un stream MP3). Cuesta que la
  PC tiene que estar prendida, unos segundos de atraso por la cola del relay (hasta 15 s) y el tráfico del audio por el sitio.
- **B. Suena en el navegador** con el Web Playback SDK y las voces en la página. Casi no gasta tráfico del sitio y queda
  clavado en el mismo segundo, pero en iOS se corta con la pantalla bloqueada y hay que rehacer en JavaScript el reproductor,
  el ducking y la sintonía. Queda como salida a futuro; el sitio se diseña para poder servirlo (§3).
- C. La web maneja la app de Spotify del celular por Spotify Connect: las voces quedan separadas de la música y sintonizar
  tarda 3–10 s. Descartado.

**Para el sitio central:**

- **1. Hacer crecer el relay** (elegido): mismo aiohttp en Render, ahora de varios usuarios; cada PC se conecta con el
  puente, con el token de su cuenta; Postgres para lo que tiene que durar; presencia y audio en memoria. Reusa protocolo,
  web, despliegue y tests.
- 2. Supabase como sitio central (login, Postgres, presencia de tiempo real, almacenamiento): no transmite audio (A igual
  necesita un relay), obliga a rehacer el puente contra otra API y el plan gratis pausa el proyecto tras una semana sin uso.
  Descartado.
- 3. Cada PC con su relay y el sitio central como directorio de enlaces: no saca lo de "levantar una web cada uno".
  Descartado.

## Diseño de la primera entrega

### 1. El sitio central

El relay (`relay/`) pasa a ser **de varios usuarios**. El modo de un solo usuario (`INGEST_TOKEN`, `MASTER_PASSWORD`, claves
de solo escucha o completas, `cassette claves`) **se reemplaza** por las cuentas *(mi decisión: con cuentas, las claves por
emisora ya no tienen sentido, y mantener los dos modos duplica el relay)*. **Sin compatibilidad ni migración** (decisión
del usuario: casi no hay usuarios): el protocolo viejo, `[nube]`, `nube.token`, `cassette claves` y lo que dependa solo de
ellos se borran, y quien tenga una instalación vieja se registra de cero. El relay del amigo del usuario queda como está
hasta que él pase al sitio central.

Guarda en **Postgres** lo que tiene que sobrevivir a un reinicio: cuentas, sesiones (o la llave para firmarlas), el último
catálogo publicado de cada emisora con su logo, el último estado de la agenda de cada emisora y el contador de tráfico del
mes (§7). En **memoria**: las
conexiones de las PCs, la presencia, el audio y las órdenes pendientes.

*Mi decisión:* la base es un Postgres gratuito externo que **se despierte solo** (Neon, por ejemplo, suspende la base sin uso y
la despierta con la próxima consulta) y no uno que se pause hasta que alguien lo despierte a mano (Supabase gratis). Lo
publicado se lee de la base al arrancar y se tiene en memoria, así casi no hay consultas ni tráfico de base. El constructor
verifica los límites del plan gratuito elegido.

Configuración nueva del sitio: la dirección de la base y el **código del grupo** (variable de entorno, al menos 8
caracteres). Las rutas de la web son `/` (inicio) y `/<usuario>` (la cadena de alguien); con un dominio propio se podría
pasar a subdominios, pero en Render una ruta sale gratis *(mi decisión)*.

### 2. Cuentas, registro y entrar a la web

- **Registro desde la PC** (decisión del usuario). Un comando nuevo, que también corre el instalador: pide la dirección del
  sitio, el **código del grupo** y un **nombre de usuario** (el de la URL: minúsculas, números y guiones, único) y un nombre
  para mostrar. El sitio crea la cuenta y devuelve un **token de la cuenta** que la PC guarda como hoy `nube.token` (modo 600,
  nunca en logs ni en la línea de comandos). El código del grupo es *mi decisión*: sin él, cualquiera que encuentre la URL
  podría crear cuentas; es uno solo para todos, más liviano que invitar a cada uno. Cambiarlo no afecta a las cuentas
  existentes. Pedidos de registro fallidos cuentan para el mismo límite de intentos que hoy tiene la clave.
- **Varias PCs por cuenta** (decisión del usuario): la notebook puede ser **otro receptor de la misma cuenta**, con su propio
  Soloist, conectada al sitio desde cualquier red: genera el audio en local y casi no consume tráfico. Sigue valiendo la
  otra forma: la notebook con el applet en modo remoto escuchando a la PC por la LAN o Tailscale (§8). Reglas *(mis
  decisiones)*:
  - Se suma una PC a una cuenta con un **link de un solo uso para asociar una PC**, pedido desde una sesión de la web ya
    iniciada; el comando de registro lo acepta en vez de crear una cuenta nueva.
  - **Una sola PC publica la cadena**: la que tiene las emisoras (`estaciones.json`); las demás son receptores que tocan las
    emisoras de su propia cadena desde lo publicado, igual que una ajena. Si dos PCs de la misma cuenta tienen emisoras, el
    registro de la segunda lo avisa y la deja como receptor.
  - Los pedidos solo corren la agenda compartida desde la PC que publica; en las demás valen las reglas de una emisora
    ajena (§6).
  - Misma cuenta de Spotify = **suena en una PC a la vez**: sintonizar en una apaga la otra y avisa, como ya pasa hoy
    cuando Spotify pasa a otro dispositivo. Cada PC lleva un nombre de dispositivo de Spotify distinto.
  - La web muestra los receptores de tu cuenta y en cuál escuchás (por defecto el último que usaste); la presencia es por
    cuenta, con la emisora del receptor que tenga oyentes.
  - Esto reemplaza el enfoque de CASSETTE-FM-5as8 (notebook como cliente de esta PC por la red local).
- **Entrar a la web sin contraseña** *(mi decisión)*: la PC registrada da un **link de un solo uso** (y su QR en la terminal),
  que vence a los 10 minutos. Al abrirlo, el navegador queda con la sesión iniciada por 180 días (cookie firmada, como hoy).
  Desde la PC se pueden cerrar todas las sesiones de la cuenta.
- Un usuario puede borrar su cuenta desde su PC; se borran su cadena y lo publicado.
- **Recuperar la cuenta en una PC nueva** (reinstalar, perder el token) *(mi decisión)*: el mismo link para asociar una PC,
  pedido desde una sesión de la web ya iniciada (el celular, por ejemplo); desde la web también se desasocia la PC perdida.
  Con el código del grupo solo no se recupera nada: dejaría que cualquiera del grupo se quede con la cuenta de otro.
- **Administrador** *(mi decisión)*: el dueño del sitio, con una clave de administración por variable de entorno (como la
  maestra de hoy). Puede borrar una cuenta (un usuario malintencionado, o una perdida sin sesión en ningún lado) y emitir el
  link para asociar una PC nueva a una cuenta cuando su dueño ya no tiene ninguna sesión. Alcanza con comandos (por
  ejemplo, la misma CLI apuntando al sitio con esa clave); no hace falta una página de administración.

### 3. Lo que publica cada PC

El puente pasa a la **versión 2 del protocolo**, con el token de la cuenta. Cambia de forma incompatible y la versión 1 se
borra (todos actualizan el programa). Cada PC publica:

- **Su cadena:** las emisoras de **Spotify** de `estaciones.json` (las de carpetas no se publican *(mi decisión)*: nadie más
  puede reproducir esos archivos). Por emisora: nombre, logo, la voz y el nombre del DJ (para la segunda entrega) y los temas
  en el orden de la playlist con URI, duración, título, artista, canción, álbum e ISRC (lo que hoy guarda
  `CatalogoSpotify`). Lleva una **versión** (hash del contenido) para no reenviar lo que no cambió. Se publica al conectarse y
  cada vez que cambia (rescan, emisora nueva, borrada o renombrada).
- **La agenda en vivo** de cada emisora publicada: el corrimiento y los pedidos en curso (lo que hoy se guarda en
  `Estado.agendas`), cada vez que cambian, con su versión. La PC del dueño es la **única que cambia la agenda compartida** de
  sus emisoras, y solo la cambian sus **pedidos** (y los salteos explícitos, si llegan a existir: CASSETTE-FM-etcf). Los
  temas que el Soloist del dueño no logra cargar **no** corren la agenda compartida *(mi decisión: son un accidente de su
  cuenta o su PC, y si se publicaran adelantarían la emisora para todos, incluso para los que sí podían escucharlo)*; ver §4.
- **Su estado de receptor:** qué emisora tiene sintonizada (propia o ajena), si hay alguien escuchando (oyentes > 0) y qué
  suena; reemplaza el `estado` de hoy.

El sitio guarda la última versión de todo, así **las emisoras de alguien siguen sonando con su PC apagada**: la agenda queda
en el último corrimiento conocido y los pedidos que estaban en curso se terminan de plegar solos (la agenda los trata como ya
sonados). Lo publicado alcanza para que más adelante un navegador calcule la agenda sin receptor (enfoque B).

### 4. Sintonizar una emisora ajena

- Una emisora se identifica por **(usuario, nombre)**. La semilla de la agenda sigue siendo el nombre de la emisora, así el
  orden es el mismo en todos los receptores. Lo local que hoy se guarda por nombre (agendas, el desfase, el DJ) tiene que
  separar "mi Rock" del "Rock de Juan".
- El receptor arma la `Estacion` de la emisora ajena con el catálogo y la agenda que le da el sitio, y la toca con el mismo
  reproductor de Spotify, con su propia cuenta. Mientras está sintonizada, el sitio le manda cada cambio de agenda que
  publique el dueño, y el receptor se reacomoda como hoy cuando cambia la agenda de una emisora propia (sin cortar si el tema
  que suena no cambia).
- **Reloj:** el receptor compensa la diferencia entre su reloj y el del sitio (por ejemplo, con la hora del servidor en la
  respuesta al `hola`); el constructor decide cómo medirla. El objetivo es que dos receptores suenen dentro de 1–2 s.
- **Sin voces** en las emisoras ajenas en esta entrega: el planificador del DJ solo trabaja emisoras propias.
- **Temas que Soloist no logra cargar** (no disponibles en el país del oyente, por ejemplo), en cualquier receptor que toque
  una emisora publicada, **incluido el del dueño** *(mi decisión)*: como hoy (CASSETTE-FM-49ga), la radio acepta lo que suena
  en vez de re-sintonizar en bucle, pero el salto es **local y transitorio**: en el próximo corte de la agenda compartida
  el receptor se reengancha con ella. Así se queda adelantado como mucho un tema y nadie queda desfasado sin corrección.
  Para las emisoras de carpetas y las de Spotify no publicadas sigue rigiendo el comportamiento de hoy.
- El applet, el dial y la CLI también sintonizan emisoras ajenas (§8).

### 5. La web: el dial social

La web del relay (`relay/web`, el dial en el navegador y el celular, instalable en Android) pasa a tener:

- **Inicio: "Ahora"**, con quién escucha qué emisora en este momento y un toque para ir a la misma; debajo, **todas las
  cadenas** con sus emisoras y quién está en cada una.
- **La página de una cadena** (`/<usuario>`): sus emisoras con logo y quién las escucha.
- **Tu receptor:** elegir cualquier emisora de cualquier cadena le ordena a tu PC sintonizarla; siguiente y anterior, como
  hoy. Si tu PC está apagada o desconectada, la web lo dice y no se puede escuchar (en A no hay música sin receptor).
- **Escuchar** el audio de tu receptor desde el celular, como hoy (calidades, reconexión, salto al vivo).
- Nadie puede cambiarle la emisora a otro: cada uno manda solo sobre su receptor.

```
cassette-fm                                    Matías ▾
── Ahora ──────────────────────────────────────────────
  Juan     ▶ Rock Nacional (cadena de Juan)   [ir ahí]
  Caro     ▶ Jazz de noche (tu cadena)        [ir ahí]
── Cadena de Juan ─────────────────────────────────────
  [logo] Rock Nacional    🎧 Juan, Caro
  [logo] Cumbia 2000      —
  [logo] Indie            —
```

Como en el dial, la presencia muestra a los demás, no a vos mismo *(extendido del dial a la web, mi decisión)*.

El diseño visual sigue el de la web actual; el boceto es solo la estructura.

### 6. Presencia y pedidos

- **Escuchando** = tu receptor está sintonizado en una emisora **publicada** y tiene al menos un oyente (la misma regla con la
  que la radio decide dormirse). Si sintonizaste y te fuiste, a los 60 s (cuando la radio se duerme) dejás de figurar. En una
  emisora de carpetas no figurás *(mi decisión)*.
- La web se entera de los cambios de presencia **sin recargar**; cómo (WebSocket, eventos del servidor o consulta periódica
  barata) es del constructor, sin olvidar el tráfico de Render.
- **Pedidos en una emisora ajena** (decisión del usuario, opción 1): lo que encolás en tu Spotify suena como petición **solo
  para vos**. Tu receptor corre la agenda de esa emisora localmente y quedás desfasado del resto hasta que vuelvas a
  sintonizarla (o cambies de emisora y vuelvas), que te reengancha con la agenda compartida. Lo mismo para un salteo, si
  llega a existir (CASSETTE-FM-etcf). Nada de eso se publica.
- Los pedidos del dueño en sus propias emisoras corren la agenda compartida, se publican y los oyentes los escuchan (suena
  el tema pedido desde la cuenta de cada uno).

### 7. Tráfico

Con el audio pasando por el sitio, el tráfico es el límite real de Render (5 GB/mes; pasarse suspende todos los servicios
gratuitos de la cuenta hasta fin de mes). **Decisión del usuario:** el sitio **cuenta los bytes que sirve por mes** (el
contador se guarda en la base, así sobrevive a los reinicios) y **corta el audio al 95 %** del límite: la web dice que se
terminó el audio del mes y todo lo demás sigue andando (cadenas, presencia, sintonizar y escuchar en la propia PC). El límite
y el porcentaje son configurables (para cuando se cambie de hosting). *Mi decisión:* la web muestra a todos el uso del mes y
avisa al pasar el 80 %; la calidad por defecto del audio en la web es la de hoy y el constructor evalúa si conviene bajarla.
Escuchar desde el applet o el dial no pasa por el sitio (§8). Si el límite aprieta: audio de cada
receptor por Tailscale directo a sus dispositivos (ya existe `lan_server.py`; falta resolver HTTPS para una página HTTPS) o
el pase a OVHcloud (CASSETTE-FM-4iil).

### 8. El applet, el dial y la CLI conectados al sitio

**Decisión del usuario:** la web es el gestor principal, pero el applet y el dial también se conectan a ella: desde el
escritorio se ve la cadena de cualquiera y se sintonizan sus emisoras sin abrir la página, y escuchar en la PC no gasta
tráfico del sitio.

- *Mi decisión:* el applet y el dial siguen hablando **solo con el servicio local** (`127.0.0.1:7710`). El servicio, que ya
  está conectado al sitio por el puente, ofrece en su API local la lista de cadenas con sus emisoras, la presencia y
  sintonizar una emisora ajena. El applet no necesita clave ni conexión propia: la cuenta es de la PC. La CLI tiene lo
  mismo (por ejemplo, `cassette sintonizar "juan/Rock Nacional"`).
- Escuchando en la PC, el audio sale por su monitor local y no pasa por el sitio; la web queda para el celular y los
  dispositivos sin receptor.
- *Mi decisión:* el servidor LAN (`lan_server.py`) también ofrece la lista de cadenas y la presencia, y sintonizar emisoras
  ajenas, así la notebook con el applet en modo remoto ve lo mismo escuchando a la PC por la LAN o Tailscale, sin pasar por
  el sitio.
- **El dial con cadenas** (decisión del usuario, a partir de los bocetos del 26/11): **una tira por cadena**, pero se ve
  **solo la tira actual**, del mismo tamaño que hoy. Al cambiar de cadena, las tiras **se deslizan en vertical**, como un
  rodillo: la que se va sale y la nueva entra (elegido con el prototipo del 27/11; se descartó que la tira se alejara para
  mostrar las de alrededor). Las cadenas **dan toda la vuelta**, igual que las emisoras dentro de una tira: de la última se
  pasa a la primera deslizando en el mismo sentido, sin tope ni rebote (decisión del usuario). Se abre en tu cadena, sintonizada
  en lo que suena; el nombre de la cadena se ve junto a la tira *(mi decisión)*, y sobre cada logo, **quién más** la escucha:
  la presencia de los demás, nunca la tuya (decisión del usuario).
  Teclas, para probar: ◀ ▶ emisora, **▲ ▼ cadena** y el volumen pasa a **+ −** (o RePág y AvPág). **Si se hace raro** en
  el uso, el volumen vuelve a ▲ ▼ y la cadena se cambia con **Tab** o **Ctrl+Tab**, como pestañas del navegador. El resto
  del dial (Espacio mutea, cierre a los 8 s, estática al cambiar) no cambia.
- **El menú del applet muestra cadenas, no emisoras** (decisión del usuario, para que la lista no crezca): cada cadena,
  empezando por la tuya, es un submenú con sus emisoras.
- *Mi decisión, para preparar lo de "Hacia dónde va":* las rutas nuevas de la API local (cadenas, presencia, sintonizar una
  emisora de cualquier cadena) tienen la **misma forma** que las del sitio, así un cliente (el applet, el dial, la web)
  habla igual con su PC que con el sitio.

## Las entregas siguientes (a grandes rasgos)

2. **El DJ a demanda compartido** (idea del usuario; CASSETTE-FM-svb2, los clips irán por las piezas en R2 de las
   [cadenas MP3](2026-12-01-cadenas-mp3-r2-design.md)): reservar el corte en el sitio antes de fabricar (gana el primero), voz
   de la emisora y redacción de quien fabrica (para cubrir una emisora hay que tener su voz instalada), publicar el clip
   comprimido (Opus o MP3, ~50 KB), el sitio guarda lo dicho hace poco en cada emisora (el `recientes` de hoy) y borra los
   clips unos minutos después de su corte; el clima es el de la ciudad de la emisora. Cubre también las emisoras de un
   dueño con la PC apagada.
3. **Después**, en el orden que quiera el usuario: comentarios en vivo; pedidos compartidos con el nombre de quien pidió;
   perfiles con *follow*; reproducir en el navegador (B); crear emisoras desde la web.

## Hacia dónde va: servicios modulares (no es de la primera entrega)

Idea del usuario (27/11), para cuando sea pertinente: con la plataforma, distintos usuarios van a preferir instalaciones
distintas, así que los servicios se reagrupan según lo que hace cada uno, y cada máquina tiene los que quiera:

- **Publicador**: publica las emisoras de una cadena (lee las playlists y manda catálogo y agenda).
- **Generador de intervenciones**: el DJ a demanda, para cualquier emisora, local o remota (la segunda entrega ya va en
  esa dirección).
- **Procesador**: Soloist y el bus; hace sonar la música con la cuenta de Spotify de su dueño y genera el audio.
- **Dial / reproductor final**: lo que se ve y se oye (applet, dial, web); maneja un procesador y reproduce su audio.

Todos se hablan por **APIs comunes entre lo local y la web**. Así un amigo puede escuchar sin publicar emisoras, publicar
sin generar intervenciones, o escuchar y manejar el dial en una PC que no tiene nada más instalado. Lo único fijo por
usuario es **una cuenta de Spotify asociada**, y para escuchar y para publicar emisoras hace falta **al menos un procesador**
en alguna de sus máquinas. La primera entrega no separa los servicios, pero no debería trabar esta separación (ver la API
local con la forma del sitio, §8).

**Procesadores en el servidor** (idea del usuario, 27/11), otra salida para no depender de instalaciones locales: el sitio
te pide tu API key de Soloist y te levanta **una instancia de Soloist propia** en el servidor (una por usuario). También
podría hacerlo el dueño del sitio a mano: levantar, por ejemplo, cinco procesadores con las cuentas de sus amigos para que
ellos no instalen nada. Falta analizar el consumo (RAM y CPU por instancia, y el tráfico del audio), que puede ser excesivo.
Para que sea fácil, **el procesador tiene que poder instalarse limpio en Docker** cuando se separen los servicios.

## Qué queda para el constructor

- El protocolo exacto de la versión 2 (mensajes, cómo pide un receptor el catálogo de una emisora ajena, cómo se le avisan
  los cambios de agenda); los tests del protocolo viejo se reescriben o se borran.
- El esquema de la base y la biblioteca de Postgres (con `asyncpg`, ojo con los poolers que no aceptan *prepared statements*).
- Cómo se mide el desfase de reloj y cómo se mantiene la sincronía entre receptores.
- Cómo se entera la web de la presencia.
- Separar el estado local por (usuario, emisora) sin romper lo que ya guarda `Estado`.
- La documentación temática (`setup.md`, `uso.md`, `configuracion.md`, `arquitectura.md`, el README del relay).
