# DJ compartido y pedidos del público (CASSETTE-FM-svb2)

Diseño acordado con el usuario el 06/12/2026 (brainstorming). Se construye en **dos etapas**: primero los pedidos del
público (la agenda pasa a tener un árbitro en el sitio), después las voces compartidas, que se apoyan en eso.

## Intención

Hoy el DJ es privado de cada PC: solo habla en tus emisoras propias, cada PC sortea por su cuenta cuándo y dónde, y las
emisoras de otras cadenas suenan sin voces. Los pedidos que hacés en una emisora ajena son solo para vos.

Lo que el usuario quiere:
- **Una sola voz para todos** (decisión A): cada corte de una emisora tiene una sola intervención, que oyen todos sus
  oyentes, el dueño incluido. La fabrica **una sola vez** el receptor de cualquiera que la esté escuchando (gana el primero
  que reserva) y la usan todos. Así hay voces también en las emisoras ajenas y en las de un dueño con la PC apagada.
- **La voz es la de la emisora; la redacción, la de quien fabrica** (plantillas o LLM, según su modo).
- **Pedidos del público:** una opción por emisora, «Acepta peticiones del público», **activa por defecto**. Activa: el
  pedido de cualquier oyente cambia la agenda para todos y el DJ lo anuncia para todos. Desactivada: el pedido es solo para
  quien lo hizo (como hoy).

## Objetivos, no objetivos y anti-objetivos

**Objetivos**
- Etapa 1: pedidos del público en emisoras de Spotify, con el sitio como árbitro de la agenda compartida.
- Etapa 2: voces compartidas en todas las emisoras (Spotify y carpetas, propias y ajenas).
- Quien no tiene el DJ instalado igual oye las voces que fabricaron otros.

**No objetivos**
- Pedidos en emisoras de carpetas (CASSETTE-FM-5vpx, después de hpwa).
- Voces en el navegador sin receptor (CASSETTE-FM-hpwa, que va a usar los clips de R2 de este diseño).
- Respaldos para un sitio sin R2 o sin base: esta rama siempre corre contra el servidor central del usuario, que tiene todo
  configurado (memoria del proyecto). Su falta es un error de configuración, no un modo.
- Moderar lo que redacta el LLM de otro: es un grupo de amigos.

**Anti-objetivos** (aunque ande, sería un fracaso):
- Que dos oyentes de la misma emisora oigan voces distintas en el mismo corte, o una voz encima de otra.
- Que la radio local suene peor: más latencia al sintonizar, cortes, o el DJ hablando sobre el tema equivocado.
- Que un oyente pueda llenar la emisora de otro de pedidos.

## Lo decidido

1. **La config del DJ es del dueño de la emisora**, publicada en su cadena: voz, idioma, velocidad, personalidad, nombre del
   DJ (si lo hay), frecuencia, posición de la voz (`posicion_voz` y sus fracciones), duración máxima. Quien fabrica la sigue
   y redacta con su modo. La ganancia y el ducking son de quien escucha (como hoy).
2. **Quién fabrica:** cualquier oyente de la emisora con el DJ configurado (`[dj] url`) y esa voz disponible en su servicio
   DJ. Si nadie la tiene, el corte va sin voz. Gana el primero que reserva; si no entrega a tiempo, la reserva vence y la
   puede tomar otro.
3. **Opción para no fabricar para otros:** `[dj] fabricar_para_otros = true` por defecto. En `false`, la PC solo fabrica
   para sus emisoras propias (y sigue oyendo las voces de todas).
4. **Clima:** el de la ubicación del dueño, publicada redondeada a ~10 km (1 decimal de latitud y longitud).
5. **Lo dicho hace poco** (`recientes`) lo guarda el sitio por emisora; quien reserva lo recibe y al entregar dice qué usó.
6. **Pedidos:**
   - La opción `peticiones_publico` (por emisora, `true` por defecto) se elige en todos los lugares donde se crea una
     emisora (CLI `cassette nueva`, asistente, applet, `nueva_gtk`/Wayland y web) y se guarda en `estaciones.json`. Se suma
     un comando para cambiarla (`cassette peticiones <emisora> si|no`). Se publica en la cadena.
   - Activa: un pedido de un oyente va al sitio, que lo agrega a la agenda de la emisora y la reparte a todos, la PC del
     dueño incluida (que lo guarda como uno propio). Anda con el dueño apagado.
   - Tope: **un pedido pendiente por oyente y por emisora**. El dueño no tiene tope.
   - Desactivada: el pedido de un oyente es solo suyo (como hoy). Mientras su agenda difiere de la compartida, esa PC **no
     toca los clips compartidos** de esa emisora y no se anuncia.
   - El anuncio del pedido lo fabrica cualquier oyente con DJ que lo reserve primero (decidido por el usuario: sin prioridad
     para quien pidió). Puede nombrar a quien pidió («un pedido de Juan»).
   - Solo emisoras de Spotify en esta entrega.
7. **Formas elegidas** (ver Enfoques): el plan de cortes se **calcula igual en todas las PCs** y los clips viajan por **R2**.

## Enfoques considerados

**Quién decide en qué cortes habla el DJ y dónde cae la voz**
- **Calculado (elegido).** Una función determinista de la agenda compartida, la config publicada del dueño y una semilla
  fija por emisora y corte (como `agenda._mezcla`). Todas las PCs llegan al mismo plan sin hablarse; el sitio solo registra
  quién fabrica cada corte. Un cambio de agenda (pedido, salto) recalcula el plan igual en todos.
- Lo decide quien reserva y lo publica: más mensajes y más estado en el sitio, y carreras al cambiar la agenda.

**Por dónde viaja el clip** (~50 KB, Opus)
- **R2 como las piezas (elegido).** Subida y bajada con links firmados por el sitio, vida corta, topes de las piezas. Sin
  tráfico de Render, y el navegador (hpwa) lo puede bajar directo.
- Por el WebSocket del sitio, guardado en memoria: cada clip por Render para cada oyente (tope de 5 GB/mes) y un camino nuevo.

**Pedidos:** una sola forma razonable: el sitio como árbitro de la agenda compartida.

## Cómo (lo que el diseño fija)

### Etapa 1 — La agenda compartida con árbitro en el sitio

- Hoy la agenda (`{"version", "corrimiento", "pedidos"}`, `publicacion.agendas`) la publica **solo la PC del dueño**, como
  estado completo, y el sitio la reparte (`agenda_ajena`). Eso no admite cambios de otros: la PC del dueño pisaría un pedido
  ajeno con su próxima versión.
- **El sitio pasa a ser la autoridad de la agenda de cada emisora publicada.** Las PCs le mandan **operaciones**, no la
  agenda entera (`pedido_encolado`, `pedido_sacado`, `pedido_empezo`, `saltar`; ver «Decisiones mías»). El sitio las aplica en orden (las mismas funciones puras de `agenda.py`, duplicadas en el relay
  como ya se duplica la forma), sube la versión y reparte la agenda nueva a todos los que la escuchan **y a la PC del dueño**,
  que la toma como propia (reemplaza su `estado.agendas[emisora]`).
- **Plegado:** en una agenda compartida los pedidos se pliegan por su duración nominal (`plegar_vencidos`), no por lo que
  midió una PC. El desfase de cada receptor lo absorbe la tolerancia de resincronización que ya existe.
- **Con el dueño desconectado del sitio,** su PC sigue con su agenda local; al reconectar, manda sus operaciones pendientes y
  después toma la versión del sitio (que manda). Las emisoras no publicadas siguen 100 % locales, como hoy.
- **Pedidos de oyentes:** el receptor que detecta que empezó un pedido en una emisora ajena (lo de hoy en
  `ReproductorSpotify` → `con_pedido`) mira `peticiones_publico` en la cadena: activa → manda las operaciones al sitio
  (que aplica el tope de uno pendiente por oyente; si lo rechaza, queda solo local, como desactivada); desactivada → como hoy.
- `saltar` (etcf) en una emisora propia compartida pasa a ser una operación más.

### Etapa 2 — Voces compartidas

- **Plan de cortes calculado:** `plan_de_cortes(estacion, config_publicada, desde, hasta) -> [Corte]`, determinista. Cada
  `Corte` dice el tema destino (por su inicio absoluto en la agenda), la posición (`inicio`/`entre`/`final`, sorteada con la
  semilla del corte) y si lleva voz. La frecuencia se respeta caminando las transiciones de la agenda desde un ancla
  determinista (por ejemplo, ventanas de una hora con su propia semilla), para que el costo no dependa de cuánto hace que
  existe la emisora. Lo que hoy depende de la historia local (`Ultima`) sale de esta función.
- **Reserva:** cada receptor con DJ, al acercarse un corte del plan (`margen_minutos` antes), pide al sitio
  `reservar_corte {usuario, emisora, corte}`. El sitio contesta `{ok, recientes, vence}` al primero y `ocupado` a los demás.
  La reserva vence si no hay entrega antes de `vence` (el corte menos un margen); entonces la puede tomar otro.
- **Fabricar:** quien reservó arma el pedido al servicio DJ como hoy (`armar_pedido`) con la config publicada del dueño, los
  `recientes` del sitio y la ubicación publicada del dueño (el servicio DJ acepta latitud y longitud por pedido). Con la
  duración real del clip calcula `inicio_voz` (`inicio_de_la_voz`, con la semilla del corte).
- **Publicar:** sube el clip (Opus) con un link firmado a `voces/<cuenta_dueño>/<id>.opus` y manda
  `voz_lista {usuario, emisora, corte, inicio_voz, duracion, usados}`. El sitio la registra, guarda los `recientes`, y
  reparte `voz {...clave}` a todos los que escuchan esa emisora. Quien sintoniza después recibe las voces vigentes de la
  emisora con la respuesta de `emisora`.
- **Tocar:** cada receptor baja el clip con un link firmado (como una pieza) antes de `inicio_voz` y el `Locutor` lo toca con
  el ducking de hoy. Si la agenda local cambió y el corte ya no existe o no coincide, no se toca (lo de hoy: el planificador
  descarta lo reservado si cambia la agenda).
- **Limpieza:** el sitio borra los clips unos minutos después de su corte.
- **El DJ local actual** (planificador, registro, `pedir_ahora`) pasa a trabajar sobre este esquema para las emisoras
  publicadas. Las no publicadas siguen como hoy. `cassette dj ahora` en una publicada crea un corte extra reservado
  explícitamente y compartido.

## Decisiones mías (de la revisión del diseño; a confirmar al leer)

1. **Operaciones del sitio sobre la agenda:** `pedido_encolado {emisora, tema, de}`, `pedido_sacado {emisora, id}`,
   `pedido_empezo {emisora, id, inicio}` (con el inicio real que vio quien lo hace sonar) y `saltar {emisora, en}`.
   «Pendiente» (para el tope de uno por oyente) = sin terminar (suena o espera). Tope de duración por pedido: **10 minutos**
   (un tema más largo no se acepta como pedido del público). El `plegar` por lo que midió una PC queda solo como ajuste
   local; en la agenda compartida el pedido dura lo nominal, salvo que alguien lo corte con `saltar`.
2. **El anuncio del pedido** («ahora un pedido de Juan») es un **corte extra** fuera del plan calculado, justo antes del
   pedido. Lo reserva cualquier oyente con DJ, como cualquier otro corte (sin prioridad para quien pidió). Los
   cortes del plan que caen demasiado cerca de ese corte extra se descartan de forma determinista (todas las PCs descartan
   los mismos).
3. **Sin convivencia de versiones:** se sube `PROTOCOLO` y el despliegue es coordinado. La radio estable (v0.1.0, en
   `main`) no habla con el sitio, así que no hay receptores viejos conectados que cuidar.
4. **Dueño desconectado del sitio:** sus emisoras usan el DJ privado de hoy mientras dure. Quien fabrica una voz compartida
   toca su copia local (no la baja de R2), pero la publica igual para los demás.
5. **Un oyente que corta su propio pedido** manda un `saltar` como cualquiera; si nadie lo corta, el pedido dura lo nominal.

## Restricciones

- El sitio sigue siendo solo coordinación: no fabrica voces ni toca audio.
- Los topes de R2 (operaciones y salida) son los de las piezas: las voces suman a ese mismo contador.
- Seguridad como en v040: todo lo que llega de una PC se valida en el sitio (tamaños, tipos, que la emisora exista y la
  escuche quien reserva o pide), y nada de un oyente llega a otra PC sin pasar por esa validación. La redacción viaja como
  audio, no como texto que otra PC interprete.
- La config publicada del DJ se valida y se recorta como hoy `dj.voz`/`dj.idioma` en `publicacion`.

## Lo que queda para quien construye

- Los nombres exactos de los mensajes y de las tablas, y la forma de guardar en Postgres la agenda con autoridad en el sitio.
- El ancla y el tamaño de ventana del plan calculado.
- Los márgenes (cuánto antes se reserva, cuándo vence una reserva, cuánto vive un clip).
- Cómo migra una PC con agendas locales de emisoras ya publicadas al pasar a la autoridad del sitio (la primera versión del
  sitio sale de lo que publicó la PC).
- Los textos de la UI de la opción de pedidos.
