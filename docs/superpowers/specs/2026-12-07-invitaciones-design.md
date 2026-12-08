# Invitaciones: prestar tu receptor por WebRTC — diseño

Fecha: 07/12/2026. Estado: **aprobado por el usuario el 07/12/2026** (pidió ejecutar el plan). Rama: `cadenas-compartidas`, dentro de la entrega en curso
(antes del merge a main, CASSETTE-FM-dmha).

Antecedentes: [plataforma social](2026-11-26-plataforma-social-design.md), escuchar tu receptor por WebRTC (CASSETTE-FM-ntqx,
plan `docs/superpowers/plans/2026-12-06-receptor-por-webrtc.md`), corte robusto del TURN (CASSETTE-FM-20wa).

## Intención

Hoy solo escucha quien tiene cuenta, y cada cuenta escucha su propio receptor. El usuario quiere que alguien **sin cuenta**
(un amigo que no instaló nada y no tiene Spotify) pueda escuchar la radio desde la web. La forma elegida: **prestar tu
receptor**. Le pasás un link y el invitado queda conectado a tu PC por WebRTC **como si fueras vos**, aunque vos cierres la
página. Sirve para compartir con amigos un rato o de forma fija, y según el momento dejarlos cambiar de emisora o que solo
vos tengas el control.

Surgió de una charla sobre cómo escuchar sin instalar nada (07/12). Las otras ideas de esa charla (red de conversión de temas
a piezas para oyentes gratis, playlists ajenas con Soloist opcional) quedan para la próxima iteración, en sus propias tareas.

## Decisiones del usuario (07/12)

- **Entrada por link de invitación** que genera alguien con cuenta. El sitio sigue cerrado: sin link vigente no entra nadie.
- **Prestar el receptor:** el invitado sigue conectado aunque el dueño cierre la página o deje de escuchar.
- **Al invitar se elige:**
  - **control** (cambiar de emisora, también a las de otras cadenas, y saltar) o **solo escuchar**;
  - **duración:** 30 min, 3 h, 6 h, 12 h o **sin límite** (esta última solo se corta a mano).
- Cada invitación tiene un **nombre** para que el dueño la identifique y puede tener **varios oyentes colgados**.
- Un **centro de conexiones** en la web del dueño lista las invitaciones abiertas, con cuántos oyentes tiene cada una, y
  permite **cortarlas a mano**.
- **Cupo de invitados por PC** (3 por defecto, configurable). El dueño y sus aparatos nunca pierden su lugar.
- Si el dueño usa su Spotify en otro aparato, la radio se corta también para los invitados: oyen el pitido de fuera de
  línea. Se acepta.

## Restricciones

- Lo que ya existe y se reusa:
  - la señalización WebRTC del sitio (`POST /api/webrtc`, `GET /api/webrtc/ice`, orden `webrtc` al receptor);
  - el `ReceptorWebRTC` de la PC: un solo GStreamer repartido a varias conexiones, cada conexión cuenta como oyente de la
    red y despierta la radio;
  - las sesiones por cookie firmada y los links con huella SHA-256 (`cuentas.py`);
  - la presencia y los avisos del receptor.
- El TURN de Cloudflare tiene que estar configurado y con el corte de 20wa hecho. El sitio central siempre lo tiene, así que
  no hay camino alternativo para cuando falta: sin TURN, la invitación da un error claro.
- Render gratis: 5 GB de salida por mes. Por eso **los invitados no caen al stream MP3 del relay**: solo WebRTC.
- La PC del dueño tiene que estar prendida; si no lo está, el invitado ve la radio fuera de línea.
- Desarrollo con TDD, commits en español. El relay no importa nada de `cassette_fm`.

## Objetivos, no objetivos, anti-objetivos

**Objetivos**

- Invitar desde la web con nombre, tipo de control y duración, y recibir un link para compartir.
- El invitado abre el link en cualquier navegador, sin cuenta, y escucha el receptor del dueño por WebRTC.
- Con control: el invitado ve el dial (todas las cadenas) y puede sintonizar y saltar como el dueño.
- El centro de conexiones: invitaciones vigentes, oyentes de cada una, vencimiento, y un botón para cortar.
- Al vencer o cortar, todos los oyentes de esa invitación se desconectan en el momento.

**No objetivos**

- Escuchar sin el receptor de alguien (eso es la red de conversión, en la próxima iteración).
- Que los invitados pidan temas, comenten o aparezcan con nombre propio.
- Cambiar una invitación ya creada (control o duración): se corta y se hace otra.
- Respaldo por el stream MP3 del relay para invitados.

**Anti-objetivos (sería un fracaso aunque "funcione")**

- Que un link vencido, cortado o adivinado deje escuchar o mandar órdenes.
- Que un invitado vea la IP del dueño, o el dueño (o cualquiera) la del invitado.
- Que un invitado le quite el lugar al dueño o a sus aparatos.
- Que un invitado sin control pueda cambiar algo de la radio, o que uno con control pueda invitar, configurar, ver el
  centro de conexiones, tocar el volumen de la PC o hacer algo en nombre de la cuenta fuera de la radio.
- Que las invitaciones abran un camino para pasarse del tope del TURN o para cargar el sitio o la PC sin límite.
- Que la radio del dueño suene distinta o peor para él por tener invitados.

## Enfoques considerados

- **El sitio es la autoridad de las invitaciones** (elegido). Las invitaciones viven en la base; el sitio valida al invitado,
  le da una cookie propia y le pasa a la PC la señalización marcada con la invitación; al cortar o vencer, le avisa a la PC.
  La PC solo marca conexiones, aplica el cupo y obedece. El centro de conexiones lee del sitio aunque la PC esté apagada.
- La PC como autoridad (genera y valida los links): con la PC apagada no se podría ver ni cortar nada, y duplica en la PC
  las sesiones que el sitio ya tiene. Descartado.
- Invitados por el stream MP3 del relay: más simple, pero gasta los 5 GB de Render y suma ~15 s de atraso. Descartado.

## Diseño

### 1. La invitación (sitio)

Una invitación guarda: `id`, cuenta dueña, PC prestada, `nombre` (1–40 caracteres), `control` (bool), `creada`,
`vence` (o nulo = sin límite), `cortada` (fecha o nulo) y la **huella** (SHA-256) del secreto del link. El secreto es al
azar de 192 bits o más, como los demás links; el sitio no lo guarda. Va en la base (Neon) junto a cuentas y sesiones, con
copia en memoria como el resto de `Cuentas`.

- **PC prestada:** la elegida de la cuenta al momento de invitar (o la que el dueño elija en el formulario si tiene más de
  una). *Mi decisión:* fija por invitación, así "prestar mi PC de casa" no cambia sola si mañana se elige otra.
- Duraciones válidas: 30 min, 3 h, 6 h, 12 h, sin límite. Otra cosa es 400.
- *Mi decisión:* hasta **10 invitaciones vigentes por cuenta** y un tope de creación por hora, como el de emisoras nuevas.
- El link es `/<algo>/<secreto>` con una página intermedia con botón, igual que `/entrar/<link>` (sin scripts, `no-store`,
  sin referrer hacia afuera). A diferencia de los links de entrada, **no se gasta**: vale para varios oyentes hasta que vence
  o se corta.

### 2. El invitado (sitio y web)

- Al tocar el botón, el sitio verifica la invitación (existe, no vencida, no cortada) y pone una **cookie de invitado**
  firmada, separada de la de sesión, que lleva el `id` de la invitación y dura como mucho hasta el vencimiento. Cada pedido
  revalida contra la invitación en memoria: cortarla invalida la cookie en el momento.
- La cookie de invitado **solo abre** estas rutas, siempre contra la PC prestada (nunca `?pc=`):
  - siempre: el estado de la radio, `GET /api/webrtc/ice`, `POST /api/webrtc`, los logos;
  - con control, además: `GET /api/cadenas`, sintonizar, siguiente, anterior y saltar.
  Todo lo demás (links, PCs, emisoras nuevas, salir de la cuenta, el centro de conexiones, presencia completa) da 403.
- Las órdenes de un invitado con control van a la PC como las del dueño (`usuario` = el dueño). *Mi decisión:* la PC
  muestra un aviso con el nombre de la invitación cuando un invitado cambia de emisora ("Asado del sábado puso X"), con el
  mecanismo de avisos que ya existe.
- Tope de ofertas WebRTC **por invitación** (como el de 10 por minuto por cuenta) y un tope global de invitados conectados
  por PC que coincide con el cupo de la PC.
- La web reusa `index.html` en **modo invitado**: sin control, la emisora que suena, el volumen (solo en su navegador) y el
  play; con control, además el dial. Sin centro de conexiones, sin crear emisoras, sin pedidos. Un cartel dice de quién es
  la radio y hasta cuándo vale la invitación.
- **iPhone y iPad** (decisión del usuario, revisión): hoy la web de la cuenta no usa WebRTC en iOS (`WEBRTC_EN_IOS = false` en
  `social.js`, falta probarlo con la pantalla bloqueada) y cae al stream MP3. Para invitados se **habilita WebRTC en iOS sin
  probar antes**, con un aviso visible: "en iPhone, con la pantalla bloqueada, puede cortarse". La web de la cuenta en iOS
  sigue como está (stream MP3).
- Si WebRTC no conecta, el invitado ve un error claro ("no se pudo conectar con la radio de X"), sin caer al stream MP3.
- Al vencer o cortar: la web del invitado recibe 401/403 en el próximo pedido y muestra "la invitación terminó".

### 3. La PC (`webrtc_pc.py`, `puente_sitio.py`)

- La orden `webrtc` lleva además `invitacion` (id, o ausente si es el dueño) y `vence` (instante, o ausente).
- Cada conexión queda **marcada** con su invitación. El cupo pasa a tener dos partes: las de la cuenta (como hoy, 4; la quinta
  saca a la más vieja **de la cuenta**) y las de invitados (`invitados_max`, 3 por defecto, en `config.toml`; una más se
  rechaza con un error fijo "la radio no tiene lugar para más invitados", sin sacar a nadie).
- **Cortes:** una orden nueva `cortar_invitacion {id}` cierra todas las conexiones con esa marca. Además la PC cierra sola las
  que llegan a su `vence` (por si el aviso del sitio no llega). Al reconectarse el puente, el sitio manda la lista de
  invitaciones vigentes de esa PC y la PC cierra las conexiones de invitados que no estén en la lista.
- El estado de la PC informa los oyentes **por invitación** (`{id: cantidad}`), para el centro de conexiones.
- Mientras haya invitados conectados la radio no se duerme (ya pasa: cada conexión es un oyente de la red), y un invitado que
  llega con la radio dormida la despierta en la última emisora.
- Los invitados **cuentan en los `oyentes` que la PC informa al sitio**, como hoy (decisión del usuario, revisión): lo que
  oyen sale de la cuenta de Spotify del dueño, así que la presencia muestra **al dueño** escuchando esa emisora aunque él no
  esté. Además la PC informa el detalle por invitación (`{id: cantidad}`) para el centro de conexiones.

### 4. Privacidad de las IPs (TURN obligatorio para invitados)

- A los invitados el sitio les da **solo servidores TURN** y la web arma la conexión con `iceTransportPolicy: "relay"`.
- Las respuestas SDP de la PC para una invitación salen **solo con candidatos de relevo**: la PC los filtra al armarlas y el
  sitio vuelve a filtrar antes de pasarlas al invitado (dos capas). Así ni el invitado ve la IP del dueño ni al revés.
- Como el invitado solo acepta relevo y la respuesta de la PC sale solo con relevo, **la PC también tiene que pasar por el
  TURN** en esas conexiones: `webrtc_pc.py` garantiza un candidato de relevo para las conexiones de invitados (si no lo
  consigue, la oferta falla con un error fijo) aunque después se filtre el SDP.
- *Mi decisión (revisión):* se acepta que cada invitado **gaste el doble de TURN** (las dos puntas pasan por Cloudflare). A
  96 kbps son ~45 MB por hora y por punta, ~90 MB por hora de invitado: el tope de 300 GB de 20wa da para ~3.300 horas de
  invitado por mes. El cupo de 3 por PC no cambia.
- **Orden respecto de 20wa** *(mi decisión, revisión)*: 20wa se hace **antes**, en la misma entrega, y este trabajo usa su
  interfaz: cómo saber si el corte está activo y un `ice_servers` que distinga "con TURN" de "solo STUN" (hoy cae a STUN sin
  avisar). Si no hay TURN o el corte está activo, `POST /api/webrtc` y `GET /api/webrtc/ice` de un invitado dan 503 con un
  texto claro.
- El tráfico de invitados cuenta para los topes de 20wa (el del vigilante y el del relay), igual que el de las cuentas.
- 20wa decía "credenciales solo para aparatos de la misma cuenta": pasa a ser **la cuenta o sus invitaciones vigentes**.
- **Credenciales de TURN por invitado** *(mi decisión, revisión)*: los invitados no reciben el juego compartido que se cachea
  para las cuentas. Cada invitación pide a Cloudflare credenciales propias **de vida corta** (15 min; alcanza para negociar, y una
  asignación ya armada sigue mientras se refresque), que el sitio **reusa 10 min** en el `GET /api/webrtc/ice`, el
  `POST /api/webrtc` y los reintentos de la web (así no agotan el tope de 20 pedidos por hora), y anota su usuario de TURN
  bajo la invitación. Al cortar o vencer, el sitio **revoca** en Cloudflare las de esa invitación. Así un link cortado o publicado no
  deja TURN gratis para otra cosa. El constructor verifica en la documentación de Cloudflare la API de revocación y cómo
  afecta a una asignación viva; si no se puede revocar, alcanza con la vida corta.
- **Reconexión del invitado** *(mi decisión, revisión)*: si la conexión se cae (la PC reinicia, cambia la red, vence algo), la
  web del invitado reintenta sola mientras la invitación valga, con espera creciente (2 s, 5 s, 15 s, después cada 30 s) y
  un cartel "reconectando con la radio de X". El tope de ofertas por invitación (10 por minuto) alcanza con esa espera.
  Con la invitación vencida o cortada (401/403) deja de reintentar.

### 5. El centro de conexiones (web del dueño)

Una vista nueva en la web, solo con sesión de cuenta.

```
Conexiones                                        [+ Invitar]
──────────────────────────────────────────────────────────────
Asado del sábado   control    vence en 4 h    2 oyentes  [Cortar]
Lucía              solo oír   sin límite      1 oyente   [Cortar]
```

- **Invitar:** nombre, control sí/no, duración (30 min, 3 h, 6 h, 12 h, sin límite) y, si hay más de una, la PC. Devuelve el
  link **una sola vez** con un botón para copiar o compartir (Web Share en el celular); después no se puede volver a ver.
- **La lista:** invitaciones vigentes, con nombre, control, vencimiento y oyentes conectados (de lo que informa la PC; con la
  PC fuera de línea, "PC fuera de línea"). Las vencidas desaparecen.
- **Cortar:** pide confirmación, marca la invitación como cortada, invalida las cookies y manda `cortar_invitacion` a la PC.

### 6. Presencia

Decisión del usuario (revisión): con invitados colgados, **el dueño aparece escuchando** la emisora que suena en su PC,
esté o no él escuchando: la música sale de su cuenta. Los invitados no aparecen con nombre propio ni como oyentes aparte; el
detalle de quién está colgado lo ve solo el dueño, en el centro de conexiones.

## Pruebas

- Sitio: crear, listar y cortar invitaciones; cookie de invitado con y sin control contra cada ruta (permitidas y 403);
  vencimiento y corte invalidan en el momento; link con secreto equivocado; topes de creación, de vigentes y de ofertas;
  sin TURN da 503; filtrado de candidatos en la respuesta; lista de vigentes al reconectarse la PC.
- PC: marcas por conexión, cupo de invitados que rechaza sin sacar a nadie, la quinta de la cuenta no saca a un invitado ni
  al revés, `cortar_invitacion`, corte por `vence`, limpieza al reconectar, oyentes por invitación en el estado, respuesta
  solo con candidatos de relevo.
- Web: modo invitado con y sin control (pruebas de `social.js`), formulario de invitar, lista y cortar.
- Punta a punta: un invitado real conecta por TURN, escucha, el dueño corta y se cae.
- A mano: el celular de un invitado con la pantalla bloqueada (Android e iOS; en iOS, para saber si el aviso alcanza o hay que cambiar algo).

## Lo que queda para quien construye

- Nombres de rutas, del campo en la base y de la cookie de invitado.
- Cómo se filtran los candidatos en la PC (`aiortc` puede no tener `iceTransportPolicy`; filtrar el SDP alcanza).
- El texto de los carteles y el diseño de la vista, siguiendo el estilo de la web actual.
- La forma del mensaje con la lista de invitaciones vigentes al reconectar.
