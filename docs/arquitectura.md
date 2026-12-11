# Arquitectura y decisiones técnicas

Cómo está armado cassette-fm y **por qué** se tomaron las decisiones que se tomaron. Para instalarlo, [`setup.md`](setup.md);
para usarlo, [`uso.md`](uso.md). Cada decisión importante tiene un documento de diseño con todo el detalle (alternativas,
mediciones, restricciones) en [`superpowers/specs/`](superpowers/specs/); acá está el resumen y el enlace.

## La intención

Convertir una biblioteca de música en un conjunto de **radios continuas**, como las de GTA: cada emisora «suena» todo el
tiempo, en orden aleatorio, y al sintonizarla **se entra con el tema ya empezado**. Se cambia de emisora como en una radio.
Es un proyecto personal y tiene que ser divertido de usar.

Lo que condiciona todo el diseño (son los *anti-objetivos*: cosas que lo harían fracasar aunque funcione):

- **Liviano.** Las emisoras que no se escuchan no consumen nada; la radio entera se duerme sola si nadie escucha; lo pesado
  (voz, LLM) es opcional y puede vivir en otra máquina.
- **Sin silencios.** Al sintonizar, la música arranca al instante. **El DJ nunca puede trabar la música**: si no está
  listo a tiempo, simplemente no habla.
- **Cambiar de emisora no puede ser engorroso**: de ahí el applet, el dial, los atajos y las teclas multimedia.
- **Cero datos inventados** en lo que dice el DJ.

## Vista general

```
                         ┌───────────────────────── esta PC ─────────────────────────┐
  applet / dial          │                                                           │
  atajos / teclas  ──────┼──►  cassette-fm  (servicio de usuario, Python)            │
  CLI `cassette`         │      ├─ agenda (reloj virtual): emisora + instante → tema │
                         │      ├─ reproductor local: mpv ──────────┐                │
                         │      ├─ reproductor Spotify ──► Soloist ─┤  (servicio)    │
                         │      ├─ locutor / planificador ◄─► cassette-dj (servicio)─┼─► LLM (Ollama, opcional)
                         │      ├─ API de control (127.0.0.1:7710)  ▼                │
                         │      ├─ vigilante de oyentes      bus de audio            │
                         │      └─ servidor LAN / puente al sitio  `radio_virtual`   │
                         │                                    │          │           │
                         └────────────────────────────────────┼──────────┼───────────┘
                                                              ▼          ▼
                                                   monitor local     MP3 (GStreamer)
                                                   (parlantes)       │           │
                                                                     ▼           ▼
                                                        otra PC (applet     sitio central ◄── teléfono,
                                                        remoto, LAN)        (Docker) ◄──────────── navegador
```

### Procesos y puertos

| Pieza | Qué es | Escucha en | Opcional |
|---|---|---|---|
| `cassette-fm` | la radio: agenda, reproductores, API de control, vigilante | `127.0.0.1:7710` | no |
| `mpv` | reproduce las emisoras locales (hijo de la radio, por socket IPC) | — | no |
| `cassette-soloist` | Spotify Soloist, el reproductor de Spotify | `127.0.0.1:9787` (WebSocket) | sí |
| `cassette-dj` | escribe y sintetiza las frases del DJ | `127.0.0.1:7720` | sí |
| `cassette-ollama` | el LLM local (contenedor Docker) | `127.0.0.1:11434` | sí |
| servidor LAN | audio y estado para otra PC propia | `8765` (solo con `[lan] activo`) | sí |
| puente al sitio central | conexión **saliente** al sitio; no abre puertos | — | sí |
| sitio central (`relay/`) | punto de encuentro en la nube (aiohttp en Docker, base Postgres) | `8080` (o el que ponga el hosting) | sí |

Fuera del servidor LAN y del sitio central, todo escucha solo en la propia máquina.

---

## Decisiones

### Un servicio local y clientes livianos

**Decisión:** un único servicio Python (la radio) con la agenda, el reproductor y una API de control; la CLI, el applet y
la web son clientes livianos. El DJ es un servicio aparte.

**Por qué:** se consideró separar *motor* y *reproductor* en dos procesos desde el principio (para poder mover cosas a otra
máquina) y se descartó: lo que se va a mover a otra máquina es el **DJ**, no el motor, así que el corte que importa es
**radio ↔ DJ**. Tampoco alcanzaba con una CLI sin servicio: el applet y el DJ necesitan un proceso vivo que sepa qué suena.
La agenda es un módulo puro y aislado, así que pasar a dos procesos más adelante sería exponerla por HTTP.

**La API de control es HTTP+JSON en `127.0.0.1`**, no D-Bus, porque es lo que se puede llevar a otros clientes o a otra
máquina. Diseño: [`2026-11-13-cassette-fm-design.md`](superpowers/specs/2026-11-13-cassette-fm-design.md).

### La agenda: un reloj virtual determinista

Es la pieza central. Es una **función pura**: `agenda(emisora, temas, instante) → (tema actual, segundo, siguientes)`.

- Hay una época fija común. La duración de un *ciclo* es la suma de las duraciones de los temas de la emisora, y el orden
  de cada ciclo es una mezcla aleatoria con semilla `hash(nombre, ciclo)` (con SHA-256, estable entre ejecuciones; el
  `hash()` de Python cambia por proceso).
- Por eso **todas las emisoras «están sonando» siempre sin gastar nada**: no hay nada corriendo, solo se calcula la agenda
  al sintonizar. Al sintonizar se entra en el segundo que corresponde, y dos oyentes de la misma emisora oyen lo mismo.
- Al empalmar dos ciclos se evita repetir un tema dos veces seguidas.
- El costo asumido: si cambia el contenido de la carpeta (o la playlist), o el nombre de la emisora, la agenda cambia y la
  emisora «salta».
- Las peticiones de Spotify y el DJ **no rompen la agenda**: la corren, pero la agenda sigue siendo una función del reloj.

### mpv como reproductor local

mpv como proceso hijo, en modo *idle* y sin video, controlado por **socket JSON IPC**. No depende de `libmpv`. Al sintonizar,
se carga el tema actual desde el segundo calculado y se encolan los siguientes, para que las transiciones sean sin cortes.

### Emisoras definidas en un JSON

Al principio cada subcarpeta de `~/Música` era una emisora. Con Spotify eso se quedaba corto: las emisoras pasaron a
definirse en `estaciones.json` con una **fuente** (carpeta en cualquier ruta, o playlist de Spotify) y los ajustes del DJ
de cada una. La primera vez el archivo se genera con lo que había, así que no se pierde nada. Todo lo construido (agenda,
DJ, planificador, rescan, CLI, applet) funciona igual con las dos fuentes.
Diseño: [`2026-11-14-etapa-4-spotify-design.md`](superpowers/specs/2026-11-14-etapa-4-spotify-design.md).

El logo de una emisora de Spotify sin `"icono"` sale de la imagen de su playlist (`logos_playlists.py`, con Pillow): la
URL viaja en el mismo pedido de metadatos del rescan (`fields=snapshot_id,name,images`) y queda en `spotify.json`; el PNG
recortado va a `~/.cache/cassette-fm/logos-playlists/<id>.png` con un `<id>.url` al lado, y solo se vuelve a bajar si
la URL cambió. Vive en la caché y no en `estaciones.json` a propósito: así el `"icono"` es siempre el manual y manda sin
que haga falta marcar cuál es cuál. Sin red se usa el que ya estaba, sin intentar bajarlo.

### Spotify con Soloist (y no con Chrome)

**Decisión:** las emisoras de Spotify suenan con **Spotify Soloist**, el cliente oficial sin interfaz.

**Por qué:** la alternativa (el Web Playback SDK dentro de un Chrome oculto) se midió y cuesta ~520–580 MB de RAM en
13–14 procesos y ~4 % de CPU; Soloist, ~41–51 MB en un proceso y ~1 % de CPU. En una PC de 13 GB que además puede correr un
LLM, la diferencia decide.

**Restricciones que condicionan el uso** (todas de Spotify, no nuestras):

- Cada build de Soloist **vence a los 90 días** (de ahí `scripts/actualizar-soloist.sh`) y pide una API key de
  desarrollador y emparejarse una vez.
- La Web API en modo desarrollo solo devuelve los temas de playlists **que el usuario creó o colabora**, y admite pocos
  usuarios por app (de ahí que cada uno cree la suya).
- Premium reproduce en **un dispositivo a la vez**: la radio toma el control de la cuenta y, si Spotify pasa a otro
  dispositivo, se apaga y avisa.
- Sin Premium Soloist no toca nada. `capacidad_spotify.py` (`CapacidadSpotify`) decide si la PC puede tocar Spotify:
  `[spotify] activo`, el binario de Soloist y el `product` de `/me` (al arrancar y cada 6 h; un error de red conserva lo
  último sabido, y sin dato se da por sí). `product` solo viene con el permiso `user-read-private`: una sesión de
  Spotify anterior a él no lo trae (se da por sí y el log pide `cassette spotify login`). La radio lo publica como `spotify` en su estado (sale al sitio y a la LAN),
  no sintoniza ni rota a emisoras de Spotify sin él (`SpotifyNoConfigurado`/`SinSpotify` → 409 con
  `SOLO_PREMIUM`) y, si se pierde con una sonando, se apaga con ese aviso. `/api/cadenas` lleva en cada emisora su
  `tipo` (`spotify`/`mp3`); la API local y la de la LAN suman `disponible`, y la web lo calcula con el `spotify` del
  receptor elegido.

**Cómo suena rápido.** El primer tema sale directo por Soloist (WebSocket local) en ~0,3–0,9 s mientras la lista de los que
siguen viaja en paralelo por la Web API (que a veces tarda 3–10 s); el cambio de emisora bajó de ~1,8 s a ~0,45 s. La
posición se calcula justo antes del `play`, porque antes la sintonía arrancaba 2–8 s atrasada.
Diseños: [sintonía rápida](superpowers/specs/2026-11-16-sintonia-spotify-rapida-design.md) y
[sintonía local](superpowers/specs/2026-11-16-sintonia-local-design.md).

**La clave de Soloist viaja en su línea de comandos** (decisión de la tarea CASSETTE-FM-q2ry), por eso nunca hay que mostrar
los argumentos de ese proceso (`systemctl status`, `ps` con argumentos).

#### Recuperación: cuando Spotify no arranca

Spotify o la red a veces tardan 10 s o más. La radio no se apaga de entrada, escala:

1. a los 10 s vuelve a pedir el `play`;
2. si sigue sin sonar, pasa a otra emisora (de otra fuente, si hay: otra de Spotify casi seguro falla igual) y avisa;
3. si esa también falla, o no hay otra, **reinicia el servicio** (con Soloist, que es lo que suele trabarse) y al volver retoma;
4. el reinicio tiene un freno: no se repite en 10 minutos, y ahí sí se apaga.

Si Spotify pasa a sonar en otro dispositivo (la app de esta misma PC o el celular: el usuario tomó su cuenta), no es una
falla que rescatar: la radio se apaga y avisa, sin pasar a otra emisora ni reiniciar. Pasar a otra de Spotify le volvería a
sacar el control (el `play` por Soloist se lleva la reproducción) y, si esa sonaba, el próximo cambio del usuario la hacía
saltar de nuevo, en un bucle que solo cortaba `cassette stop`.

El marcador queda en `~/.local/state/cassette-fm/reinicio.json`; el código está en `recuperacion.py`.

**Temas que Soloist no logra cargar.** A algunos temas Soloist los saltea en menos de un segundo, o toca otra edición del
disco. La radio lo acepta en vez de re-sintonizar en bucle: si cambia de tema a menos de 2 s del anterior, la agenda sigue
desde lo que suena. Diseño: [`2026-11-16-soloist-saltea-temas-design.md`](superpowers/specs/2026-11-16-soloist-saltea-temas-design.md).

### El DJ

**Un servicio aparte.** El DJ (datos, LLM y voz) corre en `cassette-dj`, en esta PC o en otra más modesta, cambiando solo
una dirección. Lo pesado va en un extra opcional del paquete (`[dj]`, `[piper]`) con su propio comando `cassette-dj`, para
no cargar la instalación básica. **No tiene autenticación**: es para una red de confianza.

**La música nunca espera.** Cada hueco del DJ vive **en la agenda de su emisora**: el planificador pide la frase con
antelación, la radio reserva el hueco y descarga el clip cuando está listo. Si no llega a tiempo, no suena. Como el hueco
está en la agenda, si cambiás de emisora mientras habla y volvés, entra a mitad de frase. La voz se ancla al **corte** entre
dos temas (`inicio`, `entre`, `final` o `mixto`).

**Qué dice y cómo se evita lo falso.**

- Cada frase combina de 1 a 3 *ingredientes* (el tema siempre; emisora, hora, momento del día, álbum, tema anterior, clima,
  dato), elegidos al azar con peso y penalizando lo dicho hace poco, para que no suene calcado.
- Los hechos salen de los tags, del reloj, del clima (open-meteo) o de MusicBrainz, y solo se usan si son coherentes (por
  ejemplo, ninguno si hay dos artistas con el mismo nombre).
- **El LLM redacta, nunca es la fuente de un hecho.** Su frase pasa por una verificación (año o cifra inventados, nombres que
  no están en los hechos, enlaces…) y, si no la pasa, sale la plantilla. Por defecto se usan solo plantillas.
- Todo lo dicho queda registrado (`guiones.jsonl`) con sus hechos y su fuente.

**Voces: Kokoro y Piper, no TTS pesados.** El banco de voces del 16/11 con guiones reales dejó a **Kokoro** (inglés y
mezclas) y **Piper** (`es_AR-daniela-high` ganó en español) como las elegidas. Se descartaron XTTS-v2 (~2× la duración del
audio para sintetizar y 4 GB de RAM), Qwen3-TTS 0.6B y Chatterbox multilingüe (5–7× y 5,5–6 GB): sin una mejora audible clara
frente a Kokoro y Piper, no compensan. Todo corre en CPU.
Relevamiento: [`relevamiento/radio-dj.md`](relevamiento/radio-dj.md) y
[`relevamiento/texto-para-voz.md`](relevamiento/texto-para-voz.md) (cómo preparar el texto para que la voz lo diga bien).

**El DJ compartido (emisoras publicadas).** En una emisora publicada el DJ no planifica solo: cada **corte** entre dos temas
tiene una voz que fabrica **una** PC y oyen todas. Qué DJ habla en cada emisora lo decide la radio y nunca son dos a la vez:
el `Planificador` (como siempre) en las propias sin publicar o con el puente caído, y el `DJCompartido`
(`dj_compartido.py`) en las publicadas con el sitio conectado y en las de otras cadenas.

`[dj] activo` es «esta PC fabrica voces», no «tiene locutor»: el servicio siempre arma el mpv de la voz, el registro de
intervenciones, el `Locutor` y el `DJCompartido`, y con `activo = false` el `DJCompartido` recibe cliente `None` (no reserva ni
fabrica nada, ni para sí ni para otros) y no hay `Planificador`; las voces que fabrican otros se oyen igual. Aparte, la PC
puede **mutear al locutor** (`Estado.locutor_muteado`, en `estado.json`; vale para todas sus emisoras): el `Locutor` no dispara
ninguna voz ni baja la música, pero sigue registrando y agendando; se cambia con `Radio.mutear_locutor`, desde la web
(`POST /api/locutor` del sitio, solo la cuenta → orden `locutor {muteado}` por el control; el estado de la PC lleva
`locutor_muteado`) o con `cassette locutor` (`POST /locutor` local).

- **El plan de cortes es determinista** (`plan_de_cortes.py`): sale de la agenda cruda del sitio, en hora del sitio, y de la
  configuración que el dueño publicó (el `dj` de su emisora, ver `dj_publicado.py`); los ids de los cortes se calculan con la
  clave de la emisora (`clave_publica` en las de carpetas), así que todas las PCs obtienen los mismos cortes y el sitio puede
  validarlos. Si la agenda local difiere de la del sitio (un pedido sin id, un salto en una ajena), `agenda_local_distinta`
  frena todo: ni se reserva ni se toca.
- **Reserva, fabricación y entrega** (el sitio, `relay/cassette_relay/voces.py`, es el árbitro): la PC elige el próximo corte con
  anticipo suficiente y manda `reservar_corte {id, usuario, emisora, corte:{id, inicio_tema, extra?}}`; el sitio contesta
  `corte_reservado {ok, recientes, vence}` o un rechazo (`ocupado` con `hasta`, `lista`, `cortado`, `tarde`, `limite`,
  `invalido`, `no_existe`, `no_sintonizado`, `solo_dueno`, `sin_dj`, `muchas`, `sin_voces`). Con la reserva, la PC arma el pedido
  con `armar_pedido` y la config publicada, se lo manda a su servicio DJ y recodifica el clip a **Opus mono de 48 kbps**
  (`subida_piezas.recodificar`). Pide el link con `subir_voz {…, tamano}` (60 s de vida, `Content-Length` y `Content-Type`
  firmados, hasta 512 KB y 3 links por reserva), lo sube con un PUT y avisa `voz_lista {…, inicio_voz, duracion, usados}`; el
  sitio verifica con un `HEAD` y contesta `voz_registrada {ok, estado}` (`no_llego` se repite a los 2 s, hasta 3 veces). Si la
  PC no va a entregar (el servicio DJ falló, el PUT falló, cambió la agenda, dejó la emisora) manda `soltar_corte` y otra toma el
  corte. La entrega tiene que ser **antes de `vence` y antes de `inicio_voz`** (pasado `vence`, que es 20 s antes del corte, el
  sitio ya no acepta nada): la PC no empieza a fabricar si a la reserva le quedan menos de 45 s (suelta el corte), y antes de
  cada paso (`subir_voz`, el PUT y cada `voz_lista`) vuelve a mirar que falten al menos 3 s para las dos cosas; si no, abandona
  y suelta el corte. `limite` frena todos los cortes
  300 s, como `sin_voces`. El dueño, que no recibe las voces en la respuesta `emisora` (la emisora es suya), las pide con
  `pedir_voces {id, usuario, emisora}` → `voces {id, ok, voces: [...]}` al sintonizar, al reconectar y cuando su agenda
  vuelve a coincidir con la del sitio.
- **Oír:** el sitio empuja `voz {usuario, emisora, corte, inicio_tema, inicio_voz, duracion, url}` a quien escucha la emisora (y
  las vigentes vienen en `voces` de la respuesta `emisora`); la PC baja el clip enseguida (el link vale hasta 600 s) y el
  `Locutor` lo toca en `inicio_voz − inicio_tema` sobre **su propio** corte, así que el desfase entre relojes no importa. Los
  clips viejos (más de 15 minutos, y que el locutor ya no tiene por tocar) se borran en cada paso. Las bajadas van en un hilo
  aparte (de a una, 15 s cada una). Los ganchos de la radio (`al_sintonizar`, `al_cambiar_agenda`, `agenda_local_distinta`…)
  solo encolan el evento: el hilo del DJ lo procesa en su próximo paso, así la radio nunca espera a `locutor.registrar` ni a
  mpv. Entre el `Planificador` y el DJ compartido de una misma emisora, el planificador cede (cancela su trabajo y quita solo lo
  suyo del locutor; las voces compartidas llevan el id `voz-…`) y el compartido, al irse, saca sus voces del locutor.
  Si se corta el control con el sitio, la radio espera `GRACIA_SIN_SITIO` (20 s) antes de pasar del compartido al planificador
  (si reconecta antes no cambia nada). El dueño arma su plan con el `dj` de la última cadena que el sitio aceptó
  (`PuenteSitio.dj_enviado`), no con su config local: así su plan es igual al de los oyentes aunque haya cambiado la config sin
  republicar.
- **El hilo:** `DJCompartido` es una máquina de estados con un `paso` cada 5 s en su propio hilo; la red va fuera de los locks y
  nunca bloquea la radio ni el websocket. Los mensajes viven en `PuenteSitio` (una sola capa) y los empujes entran por `Ajenas`.
- **`/salud` de `cassette-dj`** dice las voces que tiene la PC: se cachea, y un timeout no significa «no tengo la voz».
- **Una sola voz por corte y por emisora** vale para los extras de `cassette dj pedir` (solo el dueño, `extra: true`).

Diseño: [`2026-11-13-etapa-3-dj-design.md`](superpowers/specs/2026-11-13-etapa-3-dj-design.md),
[la voz entre temas](superpowers/specs/2026-11-20-voz-entre-temas-design.md) y
[el DJ compartido](superpowers/specs/2026-12-06-dj-compartido-design.md) (plan en
[`superpowers/plans/2026-12-06-dj-compartido.md`](superpowers/plans/2026-12-06-dj-compartido.md)).

### El bus de audio

**Decisión:** todo el audio (mpv, la voz del DJ, Soloist) sale a un sink virtual, `radio_virtual`, que *es* la señal de la
radio. Lo que se oye en esta PC es un **monitor local**: un `module-loopback` de `radio_virtual.monitor` a la salida
predeterminada, con volumen propio.

**Por qué:** es la base de retransmitir por la red. Cualquier retransmisión lee el mismo monitor y recibe la señal completa
(música y voz ya mezcladas), y **cada monitor tiene su propio volumen**. Como consecuencia, «el volumen de la radio» es el
del monitor; las fuentes quedan al 100 % salvo el *ducking* del DJ y la calibración de Spotify.

**Cómo llega el audio:** mpv va con `--ao=pulse` y `PULSE_SINK=radio_virtual` (en PipeWire la salida por defecto ignora
`PULSE_SINK`); Soloist es un cliente PipeWire nativo y se dirige con `PIPEWIRE_NODE=radio_virtual` desde un *drop-in* de su
unidad (lo instala `scripts/instalar-spotify.sh`; `scripts/bus-audio.sh` lo activa o lo quita). Todo se maneja con `pactl`, así que sirve en PulseAudio y en PipeWire.

**El loopback se carga una sola vez y queda cargado**: cada carga metía un chasquido a escala completa (~1 de cada 5), así que
silenciar es mutear el stream del loopback ya cargado, no descargarlo.

**Costos conocidos:** reiniciar `cassette-fm` reinicia Soloist (van atados con `PartOf`); un salto más en el camino (loopback
de 20 ms) y un punto más de falla; sin `pactl` el servicio arranca sin bus (con `bus_audio = false`).
Diseño: [`2026-11-18-bus-de-audio-design.md`](superpowers/specs/2026-11-18-bus-de-audio-design.md).

### La radio suena si alguien la escucha

**Decisión:** «encendida/apagada» deja de ser un interruptor; la radio es un servicio que **cualquier oyente despierta y que
se duerme sola sin oyentes**.

**Por qué:** antes esta PC era un oyente con más privilegios que los demás (la notebook, el teléfono) y la radio podía quedar
sonando para nadie, con Spotify gastando recursos. Ahora todas las interfaces siguen las mismas reglas.

- **Oyentes** = el monitor local (0 o 1) + las conexiones de audio abiertas (stream LAN y sitio central, todas las calidades).
- Sin oyentes durante `segundos_hasta_dormir` (60 s), el *vigilante* la duerme. Abrir un stream o elegir emisora con cero
  oyentes la despierta y te vuelve el primer oyente.
- Con otros oyentes, cambiar de emisora no toca el monitor ni el volumen de esta PC (la rueda del applet no prende el sonido de
  tu PC si la escuchan en el teléfono). Un simple `/status` no despierta la radio.
- Ya no hay `apagar`: dejar de escuchar en todos lados es apagarla; `cassette stop`/`start` bajan y levantan todos los
  servicios.
- Sin bus no se pueden contar oyentes: no hay sueño automático.

Diseño: [`2026-11-20-radio-por-oyentes-design.md`](superpowers/specs/2026-11-20-radio-por-oyentes-design.md).

### Escuchar por la red

El diseño original descartaba retransmitir audio por la red. Cambió con el bus: ahora hay **una sola transmisión** (la del
bus) y los demás dispositivos son oyentes de esa transmisión, no clientes con su propia cuenta de Spotify ni su propio backend
([`2026-11-18-radio-en-red-design.md`](superpowers/specs/2026-11-18-radio-en-red-design.md) compara los enfoques).

**LAN / Tailscale (otra PC propia)** ([diseño](superpowers/specs/2026-11-18-radio-lan-design.md)).

- `lan_server.py` publica **cuatro rutas y nada más**, todas con clave (`Authorization: Bearer …`): `GET /status`,
  `POST /station/{emisora}`, `GET /stream` (MP3 de 160 kbps; con la radio dormida o apagada, un pitido grave de 0,3 s cada 3 s, distinto de la estática de «sintonizando»; lo mismo suena en una emisora MP3 ajena fuera del aire) y `GET /icon/{emisora}`. La API
  de control completa sigue solo en `127.0.0.1`.
- El audio lo codifica **un solo** GStreamer (`lamemp3enc`) repartido a todos los oyentes, y solo mientras alguien escucha.
- `lan_receiver.py` (dentro de la carpeta del applet) es independiente: solo biblioteca estándar de Python y mpv, y no importa
  nada de `cassette_fm`. El applet tiene un modo remoto visualmente igual al local.
- El `/status` de la LAN suma `usuario`: el dueño de la emisora ajena que suena (`null` si es propia). El mensaje de estado
  al sitio no cambia.
- **Logos de las cadenas.** `lan_receiver.py logos` pide `/api/cadenas` y baja a `~/.cache/cassette-fm/logos-cadenas` (o
  `CASSETTE_LOGOS_CACHE`) los logos de todas las cadenas menos la propia; imprime un JSON `{"usuario/emisora": ruta}`. Usa
  `CASSETTE_LAN_URL` (obligatorio) y `CASSETTE_LAN_TOKEN` (opcional): sin token consulta la API local en `127.0.0.1`. El
  applet lo corre cuando cambian los logos publicados.
- Para ver las cadenas y sintonizar las ajenas por la LAN, el applet espera hasta 20 s el `POST /api/sintonizar` (las otras
  llamadas, 3 s), porque sintonizar una emisora de otra cadena pasa por el sitio.
- Va por HTTP sin cifrar: por Tailscale ya viaja cifrado; por la LAN, para una red de confianza. Escucha en la IP de
  Tailscale si existe. Sin `[lan] activo`, no se abre ningún puerto.

**El sitio central** ([diseño de la plataforma social](superpowers/specs/2026-11-26-plataforma-social-design.md),
[plan 1](superpowers/plans/2026-11-27-sitio-central-y-publicacion.md); reemplaza al relay de una sola persona y a su
sistema de claves).

- **Todo sale desde esta PC.** Detrás de un router sin puertos abiertos, el *puente* (`puente_sitio.py`) abre conexiones
  **salientes** al sitio y nada más; no se expone la IP ni se abre ningún puerto. Solo existe si la PC está registrada
  (`cassette registrar`), y una falla del puente nunca afecta a la radio local ni a la LAN.
- **Cuentas, sin contraseñas.** El sitio es de varias personas. La PC se registra con el **código del grupo**, recibe un
  token que guarda (`cuenta.token`, modo 600; el sitio solo guarda su huella) y con él abre el control y el audio. La web
  entra con un **link de un solo uso** que pide la PC (`cassette web`): abrirlo muestra una página con un botón *Entrar*,
  y recién al tocarlo se gasta el link y queda una cookie firmada de 180 días (así la vista previa de una app de mensajería
  no lo quema). *Salir* anula esa cookie en el sitio (guarda la huella de su cuerpo firmado hasta que vence), sin tocar las
  otras sesiones; «cerrar sesiones» corta todas las de la cuenta. Una cuenta puede tener varias PCs: **la primera publica** las emisoras, las demás son receptores, y se
  suman con otro link de un solo uso que da la web. El administrador del sitio (`ADMIN_PASSWORD`) borra cuentas y emite
  links de recuperación. Después de 5 intentos fallidos en un minuto, código, links y clave de administración quedan
  bloqueados un minuto.
- **Protocolo 3.** Un WebSocket de control permanente (`/casa/control`): la PC manda su estado (emisora sintonizada, tema,
  oyentes) y **publica su cadena**: las emisoras de Spotify de `estaciones.json` y las de carpetas (con `"publicar": false`
  una carpeta se queda afuera) con su catálogo, su agenda y su logo, cada una con una versión para no reenviar lo que no
  cambió. El número viaja en el `hola` y las dos puntas piden el mismo: el 3 sumó las piezas (abajo) y no es compatible con
  el 2, así que una PC y un sitio de versiones distintas no se hablan. Recibe órdenes (sintonizar, siguiente,
  anterior; nunca apagar ni cambiar el volumen de esta PC). Se reconecta sola y manda un `latido` cada 2 minutos para que
  el plan gratuito de Render no duerma el sitio.
- **Emisoras de otras cadenas** ([plan 2](superpowers/plans/2026-11-29-receptor-emisoras-ajenas.md)). Cada cuenta ve
  las cadenas de las demás y puede sintonizar sus emisoras. Una emisora se identifica por **(usuario, nombre)**: «mi Rock» y
  «el Rock de Juan» son dos emisoras. Mensajes que sumó la etapa de las cadenas ajenas (ya en el protocolo 2; todo por el mismo WebSocket de control):
  - *PC → sitio*: `pedir_emisora {id, usuario, emisora}` (el sitio contesta con ese `id`; tope de 30 por minuto y por PC,
    los de más reciben un error) y, en el `estado`, la `sintonia` (`{usuario, emisora}` de lo que suena, también la propia)
    y el `desfase_reloj` de la PC (hora del sitio − hora de la PC, medido por ida y vuelta).
  - *sitio → PC*: `emisora {id, ok, usuario, emisora, catalogo, agenda, voces}` (respuesta a `pedir_emisora`; sin
    `id`, el catálogo nuevo de la que ya sonaba), `agenda_ajena {usuario, emisora, agenda}` cuando el dueño cambia la
    agenda, y `emisora_quitada {usuario, emisora}` cuando el dueño la saca de su cadena (o borra la cuenta). El sitio solo
    manda estos a las PCs cuya última `sintonia` es esa emisora: nadie recibe agendas de lo que no escucha.
    `directorio {version, cadenas}` (quién tiene qué emisoras, con la versión de cada logo) y `presencia {version,
    escuchando}` (quién escucha qué) se reparten a todas las PCs, **a lo sumo una vez por segundo** y solo si cambiaron.
  - **Cómo suena una ajena.** La radio de quien escucha reproduce *la agenda del dueño* con **su propio receptor**: el
    sitio solo da el catálogo (temas en orden, de Spotify o de carpeta), el corrimiento y los pedidos, y no pasa audio
    (en las de carpeta, el audio viaja como piezas; ver abajo). Para que dos
    receptores suenen dentro de 1–2 s, la ajena corre con el **reloj del sitio**, en el que está toda agenda compartida: el
    ajuste es el `desfase_reloj` propio (hora del sitio − hora de esta PC, medido contra el sitio al conectar), así no hace falta
    que los relojes de las PCs coincidan ni saber el del dueño.
    Cuando el dueño pide un tema o corre la agenda, `agenda_ajena` llega en menos de un segundo y la radio se reacomoda sin
    cortar el tema. **Sin planificador**: las voces de una ajena las fabrican las PCs que la escuchan y las oyen todas (ver «El DJ
    compartido» en «El DJ»), pero el DJ local no le agenda nada. Si Soloist no logra cargar un
    tema, el **salteo es local y transitorio** (no corre la agenda compartida) y en el próximo corte de la agenda el
    receptor se reengancha con ella. Un pedido en una ajena sin peticiones del público (o rechazado por el sitio) corre solo
    en tu receptor: no se publica, no se guarda en `Estado`, y la agenda que llega del sitio no lo borra mientras suena.
  - **El tope del TURN** (protocolo 5, CASSETTE-FM-20wa). La PC informa cada 60 s `turn_bytes {bytes}`: los bytes que mandó
    por conexiones WebRTC cuyo par elegido tiene un candidato `relay` (el doble si lo son los dos; si no puede leer el par,
    cuenta de más), hasta 100 MB por mensaje. El sitio los suma por mes UTC en la base (`trafico`, mes `turn:AAAA-MM`) y a
    `CF_TURN_TOPE_GB` da solo STUN. Las credenciales TURN son por cuenta. Aparte, un Worker de Cloudflare borra la clave a
    los 300 GB reales (ver «El tope del TURN» en `relay/README.md`).
  - **Invitaciones: prestar el receptor a gente sin cuenta** (protocolo 6, CASSETTE-FM-8u4q; diseño:
    [`2026-12-07-invitaciones-design.md`](superpowers/specs/2026-12-07-invitaciones-design.md)). Decisiones:
    - **El sitio es la autoridad.** Las invitaciones (nombre, control, vencimiento y la huella SHA-256 del secreto, que no se guarda)
      viven en la base; el invitado entra con una cookie propia (`invitado`, firmada) que cada pedido revalida contra la
      invitación en memoria, así cortarla lo deja afuera en el acto y el centro de conexiones anda con la PC apagada. La cookie
      solo abre un puñado de rutas, siempre contra la PC prestada (nunca `?pc=`); el resto da 403. La PC solo marca conexiones,
      aplica el cupo y obedece.
    - **Dos cupos en la PC** (`webrtc_pc.py`): las conexiones de la cuenta (4, la quinta saca a la más vieja de la cuenta) y las de
      invitados (`invitados_max`, 3; una más se rechaza con un error fijo sin sacar a nadie, así que un invitado nunca le quita
      el lugar al dueño). El estado informa `invitados {id: cantidad}`, que el sitio muestra como oyentes de cada invitación.
    - **TURN obligatorio y doble.** Un invitado recibe solo servidores TURN y la web arma `iceTransportPolicy: "relay"`; el sitio
      filtra con `solo_relevo` la oferta del invitado (sin candidatos propios, con `c=`, `o=`, `rtcp`, `raddr` y el puerto del
      `m=` anonimizados) y la respuesta de la PC antes de pasarlas, y la PC arma esas conexiones con `iceTransportPolicy=relay`
      (nunca reúne candidatos `host` ni `srflx`) y falla si no consigue relevo. Nadie ve la IP de nadie, a costa de gastar el doble
      de TURN (las dos puntas pasan por Cloudflare). Sin TURN o con el corte del tope activo, un invitado recibe 503.
    - **Credenciales propias y revocables.** Cada invitación pide a Cloudflare las suyas, que viven lo que le queda a la
      invitación (48 h si no vence), el sitio las reusa hasta 24 h y las revoca al cortarla, para que un link publicado no deje TURN
      gratis para otra cosa. No pueden ser más cortas: Cloudflare no deja renovar el relevo con credenciales vencidas, y con 900 s
      de vida el audio de un invitado se cortaba a los ~17 min (visto el 10/12/2026). Las de las cuentas viven 48 h por lo mismo.
    - **Cortes sin esperas.** `cortar_invitacion {id}` e `invitaciones_vigentes {ids}` (que el sitio manda justo después de la
      bienvenida, para cerrar lo que quedó de antes) se atienden en el hilo que lee el control, sin esperar al lock de la fuente
      ni a la cola de órdenes, y la PC cierra por su cuenta lo que llega a su `vence_en`.
    - **Solo WebRTC.** Sin respaldo por el stream MP3 del sitio (gastaría los 5 GB del mes); la web del invitado reintenta con
      espera creciente mientras la invitación valga. Un invitado sin control no ve la lista de emisoras, y con control un
      cambio de emisora deja un aviso en la PC («<nombre> puso <emisora>»).
  - **El sitio es la autoridad de la agenda de lo publicado** (protocolo 4). Una PC no manda la agenda entera de una emisora
    que el sitio ya tiene (solo la primera vez, o una emisora nueva: las de carpetas con `pedidos: []`); manda
    **operaciones** `operacion {id, op, usuario, emisora, ...}` por el mismo control, tanto la PC dueña como una que escucha
    esa emisora: `pedido_encolado {tema, inicio}` (al encolar en la app de Spotify), `pedido_sacado {id}` (lo sacaron de la
    cola), `pedido_empezo {id, inicio}` (el pedido empezó a sonar; con |inicio − ahora| ≤ 120 s) y `saltar {en}` (el salto, también el
    que hace la radio cuando Soloist no carga un tema: si no, la próxima agenda del sitio devolvería el tema que falla). El
    sitio valida y aplica (un pedido sin terminar por persona, hasta 10 minutos, solo si la emisora acepta peticiones y quien opera
    la tiene sintonizada), guarda la agenda con ids de pedido y quién los hizo, y contesta `operacion_hecha {id, ok, error?}`.
    Después reparte la agenda: `agenda_ajena` a los oyentes y `agenda_propia {emisora, agenda}` a la PC que publica de la
    dueña. Las PC aplican una agenda nueva reacomodando la que suena sin re-sintonizar lo que sigue valiendo (si el pedido ya
    empezó localmente, se conserva su inicio, y el sitio se entera con `pedido_empezo` si difiere en más de 1 s). La agenda
    compartida está en el **reloj del sitio**: la PC dueña la pasa a su reloj al tomarla y las operaciones salen con `inicio` y
    `en` en el del sitio (con el desfase que mide la `bienvenida`); una ajena suena con ese mismo desfase como ajuste. Un
    oyente que no es el dueño solo puede `saltar` para cortar un pedido suyo que suena (lo que hace al cortarlo desde la app de
    Spotify), y las emisoras de carpetas aceptan `saltar` (no tienen pedidos). La PC encola hasta 50 operaciones sin conexión y
    las manda tras la `bienvenida`, descartando las que esperaron más de 25 s. La `bienvenida` de la PC que publica trae
    `agendas_propias {emisora: agenda completa con su versión}` (Spotify y MP3): la PC las aplica en el hilo del control, sin
    pedirlas, y una versión que ya aplicó no se aplica de nuevo. Un pedido que solo conoce la PC dueña (hecho sin conexión o
    rechazado) se conserva mientras suena o está por sonar.
  - **Casos borde.** Si el dueño borra o renombra la emisora, la radio de quien la escucha se apaga con un aviso («la
    emisora … ya no está en la cadena de …»). Con el dueño desconectado se sigue sintonizando con lo último publicado (los
    pedidos vencidos se pliegan solos). Si se corta la conexión con el sitio, la ajena sigue con lo último que llegó;
    sintonizar otra falla en el acto («no hay conexión con el sitio central») y las propias andan igual. Al reconectar,
    la PC vuelve a pedir (una vez) la emisora ajena que suena y se pone al día con lo que cambió mientras estuvo afuera
    (agenda, catálogo, desfases de reloj, o apagarse con el aviso si el dueño la borró); la presencia que había se
    descarta al perder el control. Sin Spotify configurado, sintonizar una ajena de Spotify falla con un 409 claro (una de carpetas no lo necesita).
  - **Presencia.** «Escuchando» es estar sintonizado en una emisora *publicada* con al menos un oyente (del receptor o de la
    web). Una cuenta figura una vez y nunca te mostrás a vos mismo. **Nadie cambia la emisora de otro**: el sitio solo manda
    órdenes a los receptores de la cuenta de la sesión (con `?pc=` de otra cuenta, 404).
  - Del lado de la PC: `ajenas.py` (directorio, presencia, sintonizar y reacomodar), `vista_cadenas.py` (las cadenas con la
    forma del sitio para la API local y la LAN, con el logo de cada emisora ajena bajado y cacheado) y `Radio.sintonizar_ajena`.
- **Cadenas MP3: las piezas** ([diseño](superpowers/specs/2026-12-01-cadenas-mp3-r2-design.md),
  [plan](superpowers/plans/2026-12-01-cadenas-mp3-r2.md), [relevamiento](relevamiento/piezas-r2-y-webrtc.md)). Las
  emisoras de carpetas se comparten sin copiar la biblioteca a la nube ni pasar audio por Render: el dueño sube a un bucket
  S3 privado **los próximos temas, recodificados, a medida que alguien los necesita**, y el sitio solo lleva las cuentas y
  firma links.
  - **El catálogo MP3.** Cada tema se publica con un **id** (HMAC-SHA256 de su ruta absoluta con un secreto local de la PC,
    `~/.config/cassette-fm/piezas.secreto`, modo 600; 32 hexadecimales), la duración y sus etiquetas: nunca la ruta ni el
    nombre del archivo. La emisora no se publica si tiene más de 10 000 temas o alguno sin duración válida (sacar un tema
    desfasaría al oyente en silencio) y, si el sitio no tiene almacenamiento, las de carpetas no se publican (la PC lo dice en
    el log y en `cassette cuenta`).
  - **El mismo orden en las dos puntas.** La agenda ordena los temas por `Pista.clave`, que en el dueño es la ruta y el
    oyente no tiene. El dueño publica los temas **ya en su orden base** y la emisora ajena se arma con `Estacion.orden_fijo`:
    la agenda toma ese orden sin reordenar por `clave`, y la duración del ciclo se suma con `math.fsum` (exacta e
    independiente del orden), así el ciclo da el mismo número en las dos puntas aunque las duraciones hayan hecho ida y
    vuelta por JSON. La emisora local del dueño no cambia de orden por publicarse.
  - **La pieza** es un tema recodificado a Ogg Opus 96 kbps estéreo (~2,9 MB por 4 min) con GStreamer (`opusenc`, y
    `avdec_aac` de gst-libav para los `.m4a`), a baja prioridad (`nice -n 19`), ya normalizado: el `volume` del pipeline lleva la ganancia del tema
    (`Normalizador.ganancia_de_pieza`, que lo mide en el momento si todavía no lo estaba), porque el oyente toca la pieza tal cual. Vive en el bucket como `temas/<cuenta>/<id>.opus`. Un tema de más de 4000 s (≈ 50 MB, el tope por pieza)
    va en el catálogo pero nunca se sube: el oyente oye estática durante él.
  - **La ventana** (`ventana_piezas.py`, en la PC dueña). El sitio le avisa (`oyentes_mp3`) qué emisoras suyas escucha algún
    receptor que no sea la propia PC que publica, aunque su radio local esté dormida. Mientras haya, un hilo calcula con la
    agenda el tema actual y los próximos `ventana_mp3` (20), consulta cuáles faltan, recodifica y sube **de a una** (la del
    tema actual primero) con tope de velocidad (`subida_piezas_kbps`). Se recalcula en cada corte de la agenda y cuando
    cambia el catálogo (un rescan); si la subida del tema que suena falla por algo pasajero, se reintenta cada 60 s (hasta 3
    veces por tema y por corte). Un tema que no se puede leer o recodificar se saltea con un aviso y se deja en paz 30 min.
    Recodifica antes de reservar para firmar el tamaño exacto.
  - **La bajada** (`bajada_piezas.py`, en la PC oyente). Para el tema que suena y los dos que siguen pide links al sitio (un
    pedido por pieza como mucho cada 30 s), baja cada pieza entera con un GET (sin `Range`) a una caché local
    (`~/.cache/cassette-fm/piezas`), verifica el tamaño anunciado antes de renombrarla y la toca con su propio mpv desde el
    segundo de la agenda. **El arranque en frío:** si lo que falta es la pieza del tema que suena y quedan más de 10 s de
    ese tema, no se espera a bajarla entera (con una red lenta son minutos de estática). Se piden con `Range` el
    encabezado Ogg Opus (los primeros 16 KB: OpusHead y OpusTags) y, en paralelo (con una red lenta cada GET tarda segundos
    en contestar), el resto desde un byte estimado cerca del segundo de la agenda (con un margen chico por ser VBR), con el
    mismo link; un hilo (`piezas-corte`) le pasa a mpv por
    un FIFO (en una carpeta 700 de `$XDG_RUNTIME_DIR/cassette-fm`) el encabezado y las páginas desde la que termina después
    de «ahora», y el Reproductor le hace `loadfile` al FIFO sin `start`: la posición real es `time-pos` más el segundo del
    tema en que arranca el corte. Si la estimación cayó un poco después de la agenda (hasta 15 s), el corte espera con la
    estática a que la agenda llegue a su primera página: pasarse cuesta esa espera, y quedarse corto, bajar el margen antes
    de sonar. Tarda del orden de 1 a 3 s con cualquier red que supere los 12 KB/s del Opus a 96 kbps.
    El corte no entra en la caché (es una pieza incompleta: se borra al terminar) y las piezas siguientes se bajan enteras
    y por adelantado, como siempre. Si el Range no se atiende (no es un 206 del tamaño anunciado), no se encuentra el
    encabezado o la estimación se pasó más de 15 s del segundo de la agenda, se baja entera; si el corte se corta a la mitad la radio
    vuelve a la estática hasta que termine el tema. Para el sitio el arranque son dos GET (el campo `arranque` del pedido: una
    clase B y un link de la cuota por hora más). Si la pieza actual estaba `pendiente` (el dueño la recodifica y sube en frío) y se había pedido con `arranque`, el
    sitio la empuja `lista` con `arranque: true` (y la cuenta como dos GET) y se arranca con ese link; un sitio viejo no lo
    marca, y entonces ese link no se usa: se la vuelve a pedir enseguida con `arranque`. El margen hacia atrás del byte de
    arranque es el 3 % del tamaño con tope de ~4 s de audio. Solo abre links `http(s)` y con un abridor que no sigue redirecciones a otros esquemas. Una pieza
    que se baja y falla espera el doble cada vez (30 s a 10 min). La caché se recorta al `cache_piezas_mb` (lo más viejo
    primero, nunca lo que suena ni lo que sigue) y borra lo que lleva más de 7 días. Mientras falta la pieza del tema actual
    (sintonía en frío) suena la estática hasta que llega el corte del arranque (unos segundos) o, si no se pudo arrancar,
    la pieza entera, y entra en el segundo justo; el sitio le avisa por el control apenas queda lista una que estaba
    pendiente.
  - **Fuera del aire.** Si falta la pieza del tema actual y el sitio contesta `fuera_del_aire` (la PC dueña está desconectada)
    o `limite`/`cortado` (el tope de abajo), la radio lo marca en su estado (`fuera_del_aire`, solo con una ajena sintonizada)
    y el applet, el dial y la web muestran «fuera del aire» en lugar de la pista. Se apaga cuando llega la pieza o se deja la
    emisora. Con la PC dueña apagada la emisora sigue sonando mientras haya piezas ya subidas.
  - **Los mensajes** (protocolo 3, por el mismo WebSocket de control; `id` es el de la conversación):

    | Dirección | Mensaje | Respuesta o efecto |
    |---|---|---|
    | sitio → PC | `bienvenida` con `piezas: bool` | la PC publica emisoras MP3 solo con `true` |
    | sitio → PC que publica | `oyentes_mp3 {emisoras}` | las emisoras MP3 suyas que escucha otro receptor; se manda al cambiar |
    | PC que publica → sitio | `consultar_piezas {id, ids}` (hasta 100) | `piezas_estado {id, estados}`: cada id `lista`, `reservada` o `falta` |
    | PC que publica → sitio | `reservar_pieza {id, pieza, tamano}` | `reserva {id, estado}`: `subila` (con `url` y `encabezados` del PUT; también sobre una reserva suya vigente del mismo tamaño, cuyo PUT falló), `ya_esta`, `sin_lugar` o `cortado` |
    | PC que publica → sitio | `pieza_subida {id, pieza}` | `pieza_verificada {id, ok}` tras un `HEAD` (existe y tiene el tamaño reservado) |
    | oyente → sitio | `pedir_piezas {id, usuario, emisora, ids, arranque?}` (hasta 5; `arranque` es `[id]`: la pieza que se toca en frío, que cuenta un GET de más) | `piezas {id, piezas}`: cada una `lista` (con `url` y `tamano`), `pendiente`, `fuera_del_aire`, `limite` o `cortado` |
    | sitio → oyente | `piezas {usuario, emisora, piezas}` sin `id` | empuje: las que estaban `pendiente` y quedaron listas, o `fuera_del_aire` si se desconectó la PC que publica |

    El sitio rechaza (sin firmar nada y con un aviso por minuto al log) los ids que no sean del catálogo MP3 publicado de
    esa cuenta, los tamaños que no sean enteros de 1 a 50 000 000, y `consultar_piezas`, `reservar_pieza` y `pieza_subida`
    de una PC que no publica; sin almacenamiento contesta `sin_piezas`. Un `pedir_piezas` nuevo olvida los pendientes del
    anterior.
  - **El sitio y el tope.** El índice de piezas (tamaño, estado, subida, último uso) vive en memoria y se guarda en
    Postgres cada 10 minutos si cambió (y al apagar), no por cada pedido, para no mantener despierto a Neon; al arrancar
    se carga y se reconcilia con el bucket (se borra lo huérfano, nunca lo modificado hace menos de 30 min). Antes de
    reservar, si no entra, borra lo menos usado (nunca lo reservado ni lo usado en los últimos 10 min); el total no pasa de
    `PIEZAS_MAX_GB` (9). Los links de subida valen 300 s y llevan firmados el tamaño y el tipo (`audio/ogg`); los de bajada,
    120 s, y solo para cuentas con sesión, de piezas listas de emisoras publicadas, con un tope de links por hora por cuenta
    (`PIEZAS_LINKS_HORA`, 240). Una PC no quema la cuota compartida: 100 reservas vigentes, 3 verificaciones por reserva y
    300 operaciones por hora. Al borrar una cuenta se borran sus piezas.
  - **El tope diario y el corte.** El sitio cuenta cada link firmado y cada pedido al bucket, por mes y **por día UTC**
    (rubros `dia:AAAA-MM-DD:rubro`, en la misma tabla `uso_piezas`), y al **80 %** de cualquier tope **deja de firmar** (el
    estado `cortado`) hasta que vuelva a haber margen: el diario a las 00:00 UTC, el mensual al mes siguiente. Un tope en 0
    no corta. Todo lo demás del sitio sigue andando; las emisoras MP3 ajenas quedan fuera del aire. Hay además un corte manual
    que dura hasta `POST /admin/piezas/reanudar`; el automático no se levanta a mano. Los topes que cuentan son los de la
    cuenta gratuita de B2 (abajo): 1 GB de bajada, 2 500 operaciones clase B (`GetObject`, `HeadObject`) y 2 500 clase C
    (`ListObjectsV2`) por día; la clase A (`PutObject`, `DeleteObject`) no tiene tope. Capacidad: ~1 GB por día son ~330
    temas, unas 20 horas de escucha por día entre todos los oyentes de emisoras MP3 ajenas. El uso se ve en `/api/estado` y
    en la web (en ámbar desde el 80 %).
  - **Por qué B2.** El sitio habla S3 (endpoint, bucket y claves por variables de entorno), así que el proveedor se cambia
    sin tocar código. Se eligió **Backblaze B2 sin tarjeta**: su cuenta gratis tiene topes diarios en US$ 0 que el proveedor
    hace cumplir, así que el costo cero lo garantiza B2 y no hay a quién cobrarle. R2 (el candidato original) tiene mejores
    números pero no topes duros y su activación probablemente pide tarjeta; el tope de la app es solo para que el corte sea
    prolijo (la web y el receptor dicen *fuera del aire* en vez de mostrar links que fallan con 403). Las credenciales viven
    solo en el sitio. La «revocación de la clave» del diseño se resolvió con dejar de firmar: con links de 120 y 300 s anula
    todo lo que circula en 5 minutos, sin poner en Render una credencial con poder sobre la cuenta del proveedor.
- **Crear emisoras desde la web** (CASSETTE-FM-v040). Dos mensajes nuevos del protocolo 3 (un sitio o una PC viejos los
  ignoran): `origenes` (de la PC que publica al sitio: `{carpetas: [{id, nombre}], voces: [{alias, idioma}]}`, al conectar
  y cuando cambian las emisoras) y la orden `crear_emisora` (del sitio a **esa** PC: `{id, nombre, spotify: <id de
  playlist>}` o `{id, nombre, carpeta: <id>, voz?, idioma?}`; contesta enseguida «aceptada» o un error de texto fijo, y el
  resultado llega por el `aviso` del estado y una notificación de escritorio). El sitio expone `GET /api/origenes` y `POST
  /api/emisoras` (10 por hora y por cuenta, 429 al pasarse; 503 si la PC que publica no está en línea).
  **Seguridad: lo que llega del sitio es dato hostil** (una sesión robada o un sitio comprometido pueden mandar cualquier
  cosa), y la defensa de verdad está en la PC (`emisora_web.py`), que valida de nuevo todo lo que el sitio ya validó
  (`relay/cassette_relay/emisoras_nuevas.py`, para no mandarle basura):
  - **La web nunca manda ni ve rutas.** De cada carpeta el sitio solo conoce el nombre y un id (`sha256` de la ruta
    resuelta). Al llegar el pedido la PC **recalcula la lista** (subcarpetas de primer nivel de `raiz_musica`, sin ocultas,
    con música, sin emisora, hasta 300), busca el id, vuelve a resolver la ruta (`resolve(strict=True)`) y exige que siga
    dentro de la raíz (un symlink que sale de ella, o la raíz misma, no sirven), que sea un directorio y que tenga música.
  - **De una playlist se acepta solo el id** (22 caracteres base62): el sitio lo extrae del link y la PC arma ella misma
    `spotify:playlist:<id>`; nunca guarda el texto recibido.
  - **El nombre es una lista blanca** (letras, marcas, dígitos, espacio y `. , ' ’ - _ ( ) ! ? + : ¡ ¿`; de 1 a 60, con
    alguna letra o número, sin empezar con `.` ni `-`, NFKC), no una lista de prohibidos: no pasan `/`, `\`, `$`, comillas
    inversas, `;`, `|`, `&`, `<`, `>`, controles ni caracteres de formato (`U+202E`, `U+200B`), ni los invisibles de Unicode
    (`Default_Ignorable_Code_Point`: `U+3164`, variaciones `U+FE0F`, etiquetas `U+E0100`…), ni más de dos marcas combinantes
    seguidas. Las tres copias de la regla (PC, relay y `social.js`) aceptan y rechazan lo mismo. Los duplicados se comparan con
    NFKC y `casefold` («Ｒｏｃｋ» choca con «Rock»). Además nunca es el nombre de un archivo ni de una opción de un comando.
  - **La voz** es uno de los alias que la PC misma publicó (no una voz cruda) y el **idioma** `es` o `en`.
  - **Tipos exactos y campos cerrados:** cada campo es `str` (nunca `bool`, número ni lista), uno y solo uno de `spotify` o
    `carpeta`, y un campo de más es error. Sin logo desde la web.
  - **Los errores son textos fijos** (nunca el eco de lo que mandó el sitio) y el log no lleva datos crudos del pedido,
    solo el nombre ya validado. El motivo que sube al aviso de la web tampoco lleva rutas ni detalles (están en el log local).
  - **Sin shell:** ningún camino pasa el texto del sitio a un subproceso; las rutas salen de la PC y la notificación lleva el
    nombre ya validado. La web pinta nombres de carpetas y alias con `textContent` y `option.text`, nunca con `innerHTML`.
  - **Topes:** 10 creaciones por hora en la PC (en memoria) además de las 10 por hora y por cuenta del sitio; la creación
    corre en un hilo, de a una. Aparte, un tope de **30 pedidos por minuto que cuenta también los rechazados** y se mira antes
    de tocar el disco (un sitio comprometido no puede ocupar el hilo de órdenes con rechazos que escanean carpetas); la lista
    de carpetas libres se cachea 30 s (la ruta elegida se vuelve a comprobar entera cada vez), `tiene_musica` se rinde a las
    5000 entradas, y el log cuenta cada rechazo a lo sumo una vez por minuto. La PC rechaza `crear_emisora` si no es la que
    publica según la bienvenida.
- **Lo publicado vive en Postgres** (Neon, que se despierta solo): cuentas, cadenas, logos, el contador de tráfico del
  mes y el índice de piezas con su uso. El sitio lo lee al arrancar y lo tiene en memoria, así casi no consulta la base. Si se reinicia, las cuentas y las
  cadenas siguen ahí y la PC se reconecta sin volver a subir lo que no cambió. En memoria queda lo que es del momento:
  las conexiones, el audio y las órdenes pendientes. Sin `DATABASE_URL` anda todo en memoria (para probar).
- **Sin gasto con nadie escuchando:** el audio sale solo mientras el sitio avisa que hay oyentes, con un WebSocket por
  calidad pedida (MP3 de 32, 64, 96 o 160 kbps; ~14, 29, 43 o 72 MB por hora; la de 32 es «ahorro de datos»: mono a
  22,05 kHz). Cada calidad se sube **una sola vez** aunque la escuchen varios de la cuenta.
- **El tráfico del mes se cuenta y se corta.** Render da 5 GB de salida por mes y pasarse suspende todos los servicios
  gratis de la cuenta. El sitio cuenta todo lo que sirve (el audio a medida que sale; cada otra respuesta, con su cuerpo
  y unos 300 bytes de encabezados) y **corta el audio al 95 %** (`CORTE_TRAFICO`): la web lo dice y todo lo demás sigue
  andando. La web pide el estado cada 3 s a la vista y cada 15 s en segundo plano.
- La web es `relay/web/index.html` (el dial en el navegador y el celular, instalable en Android; diseño en
  [`2026-11-19-web-del-relay-design.md`](superpowers/specs/2026-11-19-web-del-relay-design.md), adaptada a las cuentas). El
  sitio es un proyecto aparte en el mismo repositorio ([`relay/`](../relay/README.md)): aiohttp en Docker.

### Peticiones por la cola de Spotify

Lo que agregás a la cola desde la app de Spotify suena como **petición**: el DJ la anuncia (antes o después, según el tiempo
que quede) y la agenda de la emisora se corre sin perder temas. Se cuenta como petición todo lo que viene de la cola. Se
corre lo que sonó de verdad, así que la agenda sigue siendo un reloj. Diseños:
[peticiones](superpowers/specs/2026-11-15-peticiones-spotify-design.md) y
[cierre](superpowers/specs/2026-11-15-peticiones-cierre-design.md).

### Escritorio: applet, dial, atajos y teclas multimedia

El applet de Cinnamon y el dial son clientes de la API local. La radio se anuncia por **MPRIS** y pide a Cinnamon las
teclas multimedia (`GrabMediaPlayerKeys`), así los botones de un parlante Bluetooth, que llegan como teclas, cambian de
emisora. Cinnamon le da esas teclas al último programa que las pidió. Diseños:
[teclas multimedia](superpowers/specs/2026-11-14-teclas-multimedia-design.md) y
[el dial](superpowers/specs/2026-11-16-dial-de-emisoras-design.md).

---

## El código

```
src/cassette_fm/        la radio (paquete `cassette-fm`, comando `cassette`)
├─ agenda.py, biblioteca.py, emisoras.py     el reloj virtual, el escaneo de carpetas y estaciones.json
├─ logos_playlists.py                        el logo automático de las emisoras de Spotify (la tapa de la playlist)
├─ radio.py, servicio.py, api.py             el núcleo, el arranque y la API de control
├─ reproductor.py, mpv.py                    emisoras locales (mpv por IPC)
├─ reproductor_spotify.py, spotify/          emisoras de Spotify (Soloist y Web API)
├─ reproductores.py                          los dos reproductores detrás de una sola interfaz
├─ recuperacion.py                           qué hacer si una emisora de Spotify no suena
├─ locutor.py, planificador.py, cliente_dj.py  el DJ del lado de la radio (reservar huecos, pedir y reproducir clips)
├─ dj_compartido.py, plan_de_cortes.py, dj_publicado.py  el DJ de las emisoras publicadas: plan de cortes, reserva y entrega de voces
├─ audio_router.py, vigilante.py             el bus de audio y el sueño por falta de oyentes
├─ lan_*.py, puente_sitio.py, cuenta.py      escuchar por la red: LAN, el sitio central y la cuenta
├─ ajenas.py, vista_cadenas.py               emisoras de otras cadenas, directorio y presencia
├─ piezas.py, subida_piezas.py, ventana_piezas.py   cadenas MP3, el lado del dueño: ids, recodificar y subir, la ventana
├─ bajada_piezas.py                          cadenas MP3, el lado del oyente: baja las piezas a la caché local
├─ mpris.py, atajos.py, applet.py, avisos.py integración con Cinnamon
├─ cli.py, emisora_nueva.py                  el comando `cassette`
└─ dj/                                       el servicio DJ (paquete aparte, comando `cassette-dj`)
   ├─ servidor.py, produccion.py, cola.py       HTTP, producción de clips y cola de trabajos
   ├─ sintetizador.py, texto_voz.py             voz (Kokoro, Piper) y preparación del texto
   ├─ plantillas.py, selector.py, redactor_llm.py, llm.py   qué decir y cómo verificarlo
   └─ hechos/                                   clima, MusicBrainz, Wikipedia y su caché
applet/                 applet de Cinnamon (JavaScript) y lan_receiver.py
relay/                  el sitio central (aiohttp, Docker) y su web
packaging/              plantillas de las unidades systemd
scripts/                un instalador por componente, mantenimiento y herramientas (ver setup.md)
tests/, relay/tests/    pruebas (pytest; applet/tests con Node)
```

Las pruebas se corren con `.venv/bin/pytest`; el proyecto se desarrolló con TDD.

## Historia, planes y relevamiento

- [`superpowers/specs/`](superpowers/specs/): un documento de diseño por cada pieza (intención, objetivos, no objetivos,
  restricciones, alternativas, decisiones). El de arranque es
  [`2026-11-13-cassette-fm-design.md`](superpowers/specs/2026-11-13-cassette-fm-design.md).
- [`superpowers/plans/`](superpowers/plans/): el plan de implementación de cada uno.
- [`relevamiento/`](relevamiento/): la evaluación previa de otro proyecto de radio con DJ
  ([johncrash64/radio-dj](https://github.com/johncrash64/radio-dj)), las mediciones con un LLM local y las pruebas de voces.
- [`project-context.md`](project-context.md): estado del proyecto y bitácora de decisiones, pensada para quien (o qué
  sesión de Claude Code) retoma el trabajo.
