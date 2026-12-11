# Contexto del proyecto

> Punto de entrada. Si acabás de llegar al proyecto, o sos una sesión nueva de Claude Code,
> leé este documento entero antes de tocar nada.

## Objetivo

**cassette-fm** es una app para Linux Mint que convierte la biblioteca de música local en un conjunto
de **radios continuas**:

- Cada **emisora** está definida en `~/.config/cassette-fm/estaciones.json`: una carpeta de música (en cualquier
  ruta) o, desde la etapa 4, una playlist de Spotify. (Al principio era cada subcarpeta de `~/Música`.)
- Cada estación está "sonando" todo el tiempo, en orden aleatorio; al sintonizarla **se entra con el tema ya empezado**.
- Se cambia de estación como en una radio (o como en las radios de GTA, que inspiraron la idea).
- Etapa posterior: un **DJ con IA local** que habla entre temas (presentaciones, hora y clima de Buenos Aires).

## Estado

Etapas 1 a 4 hechas y probadas con el usuario (radio local, applet y atajos, DJ con plantillas y con LLM,
Spotify como fuente). La etapa 4 tiene emisoras en `~/.config/cassette-fm/estaciones.json`, catálogo de playlists
por la Web API y reproducción con **Spotify Soloist** (servicio `cassette-soloist`; el build vence cada 90 días y se
renueva con `scripts/actualizar-soloist.sh`). Diseño:
[`superpowers/specs/2026-11-14-etapa-4-spotify-design.md`](superpowers/specs/2026-11-14-etapa-4-spotify-design.md).
Los menores que quedaron pendientes de cada parte están en los mensajes de commit de sus revisiones finales.
Además la radio se anuncia por MPRIS y pide las teclas multimedia a Cinnamon (`GrabMediaPlayerKeys`), así los
botones de un parlante Bluetooth cambian de emisora:
[`superpowers/specs/2026-11-14-teclas-multimedia-design.md`](superpowers/specs/2026-11-14-teclas-multimedia-design.md).
Etapa 7a (adelantada): **peticiones por la cola de Spotify**: lo encolado desde la app suena como petición, el DJ
la anuncia (antes o después) y la agenda de la emisora se corre sin perder temas:
[`superpowers/specs/2026-11-15-peticiones-spotify-design.md`](superpowers/specs/2026-11-15-peticiones-spotify-design.md).
Probada con el usuario el 2026-11-15; el cierre (anuncio combinado de dos pedidos seguidos, anuncios que se
descartan al sacar de la cola o saltear) el 2026-11-16:
[`superpowers/specs/2026-11-15-peticiones-cierre-design.md`](superpowers/specs/2026-11-15-peticiones-cierre-design.md).
(De paso se arregló que la sintonía de Spotify arrancaba 2–8 s atrasada: la posición se calcula justo antes del
play.) El 2026-11-16 el cambio de emisora de Spotify bajó de ~1,8 s a ~0,45 s (shuffle y repeat por el WebSocket de
Soloist: [`superpowers/specs/2026-11-16-sintonia-spotify-rapida-design.md`](superpowers/specs/2026-11-16-sintonia-spotify-rapida-design.md)),
y desde la noche del 16/11 el primer tema sale directo por Soloist (~0,3–0,9 s aunque la Web API tarde 3–10 s:
[`superpowers/specs/2026-11-16-sintonia-local-design.md`](superpowers/specs/2026-11-16-sintonia-local-design.md)),
y la radio acepta los temas que Soloist no logra cargar y saltea, en vez de re-sintonizar en bucle (CASSETTE-FM-49ga,
probado en real: [`superpowers/specs/2026-11-16-soloist-saltea-temas-design.md`](superpowers/specs/2026-11-16-soloist-saltea-temas-design.md)).
La clave de Soloist sigue en la línea de comando (decisión de CASSETTE-FM-q2ry): nunca mostrar los argumentos del
proceso (`systemctl status`, `ps` con argumentos). `cassette nueva NOMBRE LINK` crea una emisora de Spotify con un DJ
de voz propia y la sintoniza ([`superpowers/specs/2026-11-16-emisora-nueva-design.md`](superpowers/specs/2026-11-16-emisora-nueva-design.md));
el applet tiene "Nueva emisora…", un modal que corre `cassette voces --json` y `cassette nueva`
([`superpowers/specs/2026-11-16-modal-emisora-nueva-design.md`](superpowers/specs/2026-11-16-modal-emisora-nueva-design.md)),
con ▶ para escuchar la voz elegida ("Hola, soy dora y estás escuchando…": `POST /muestra` del servicio DJ y
`cassette-dj muestra`; [`superpowers/specs/2026-11-16-muestra-de-voz-design.md`](superpowers/specs/2026-11-16-muestra-de-voz-design.md)).
`cassette borrar "nombre"` la saca, preguntando antes
([`superpowers/specs/2026-11-16-borrar-emisora-design.md`](superpowers/specs/2026-11-16-borrar-emisora-design.md)),
y `cassette renombrar "viejo" "nuevo"` le cambia el nombre (y con él el orden de los temas:
[`superpowers/specs/2026-11-16-renombrar-emisora-design.md`](superpowers/specs/2026-11-16-renombrar-emisora-design.md)).
Etapa 5 (CASSETTE-FM-qyz0): **el dial**, una tira de logos estilo GTA 4 que se abre con Super+Alt+Espacio desde el
applet, y logos por emisora (campo `"icono"` en `estaciones.json`, `cassette icono`; los del usuario viven en
`~/.config/cassette-fm/iconos/`, en el repo solo el genérico):
[`superpowers/specs/2026-11-16-dial-de-emisoras-design.md`](superpowers/specs/2026-11-16-dial-de-emisoras-design.md).
Etapa 6 (diseño aprobado el 2026-11-18, sin implementar): **radio en red**, escuchar las mismas emisoras desde otros
dispositivos con esta PC como servidor y clientes livianos; primero la notebook igual que esta PC (CASSETTE-FM-5as8,
prioridad) y después compartir con amigos (CASSETTE-FM-3m6b, diferible):
[`superpowers/specs/2026-11-18-radio-en-red-design.md`](superpowers/specs/2026-11-18-radio-en-red-design.md).
Bus de audio (CASSETTE-FM-r80e, 18/11): todo el audio sale al sink virtual `radio_virtual` y lo que se oye en esta PC es un
monitor local con volumen propio (el volumen de la radio es el del monitor; las fuentes quedan al 100 % salvo ducking y
calibración), base de la retransmisión por red; `bus_audio` en `config.toml` (por defecto `true`), `POST /monitor`,
interruptor en el applet y enrutado de Soloist al bus (cliente PipeWire nativo: `PIPEWIRE_NODE`, no `PULSE_SINK`; lo hace `scripts/instalar-spotify.sh` y `scripts/bus-audio.sh` lo activa o lo quita):
[`superpowers/specs/2026-11-18-bus-de-audio-design.md`](superpowers/specs/2026-11-18-bus-de-audio-design.md).
Radio por la LAN (CASSETTE-FM-u8ea, 18/11): una segunda PC propia escucha la misma transmisión con el mismo applet en modo remoto;
servidor `lan_server.py` (`[lan]`, apagado por defecto, escucha en la IP de Tailscale) con `/status`, `/station`, `/stream`
(MP3 del bus; con la radio dormida o apagada, un pitido grave) e `/icon`, clave Bearer (`cassette lan`) y receptor `lan_receiver.py` dentro de la
carpeta del applet: [`superpowers/specs/2026-11-18-radio-lan-design.md`](superpowers/specs/2026-11-18-radio-lan-design.md),
plan en [`superpowers/plans/2026-11-18-radio-lan.md`](superpowers/plans/2026-11-18-radio-lan.md).
Escucha desde cualquier dispositivo (19/11): la PC se conecta hacia afuera a un relay en la nube
(`relay/`, aiohttp en Docker para Render gratis) que reparte el audio MP3 de 32/64/96/160 kbps solo mientras alguien pide cada
calidad, y una web (el dial en el navegador y el celular, instalable en Android, en `relay/web`). Era de una sola persona, con
una clave maestra y claves de escucha; ese modelo lo reemplazó el sitio central (abajo), que borró sus claves, su protocolo y la
sección de la nube del `config.toml`. Diseños de entonces:
[`superpowers/specs/2026-11-19-puente-nube-design.md`](superpowers/specs/2026-11-19-puente-nube-design.md),
[`superpowers/specs/2026-11-19-relay-nube-design.md`](superpowers/specs/2026-11-19-relay-nube-design.md) y
[`superpowers/specs/2026-11-19-web-del-relay-design.md`](superpowers/specs/2026-11-19-web-del-relay-design.md).
Sitio central (27/11, plan 1 de la plataforma social, hecho en la rama `cadenas-compartidas`): el relay pasa a ser de varias
personas, con cuentas, Postgres (Neon) y publicación de las emisoras de Spotify de cada PC; la web entra por link de un solo uso
(`cassette web`) y las PCs se registran con `cassette registrar`; ver [`arquitectura.md`](arquitectura.md#escuchar-por-la-red),
el diseño [`superpowers/specs/2026-11-26-plataforma-social-design.md`](superpowers/specs/2026-11-26-plataforma-social-design.md)
y el plan [`superpowers/plans/2026-11-27-sitio-central-y-publicacion.md`](superpowers/plans/2026-11-27-sitio-central-y-publicacion.md).
Cadenas MP3 (01/12, CASSETTE-FM-iep1, hecho en la rama `cadenas-compartidas`, falta la prueba real): las emisoras de carpetas también se comparten, con el audio como piezas Opus en un bucket S3 (Backblaze B2) donde el sitio solo orquesta y firma, sin audio por Render; ver [`arquitectura.md`](arquitectura.md#escuchar-por-la-red), el diseño [`superpowers/specs/2026-12-01-cadenas-mp3-r2-design.md`](superpowers/specs/2026-12-01-cadenas-mp3-r2-design.md) y el plan [`superpowers/plans/2026-12-01-cadenas-mp3-r2.md`](superpowers/plans/2026-12-01-cadenas-mp3-r2.md).
DJ compartido (06-07/12, CASSETTE-FM-svb2, hecho en la rama `cadenas-compartidas`, falta la prueba real con dos PCs y el sitio dev): en las emisoras publicadas y en las de otras cadenas, cada corte entre dos temas tiene una sola voz del DJ, que fabrica la PC que la reserva primero en el sitio y oyen todas (el clip viaja por el mismo bucket que las piezas, `voces/`); `[dj] fabricar_para_otros` la apaga para las emisoras ajenas. Ver [`uso.md`](uso.md#las-voces-del-dj-en-las-emisoras-compartidas), [`arquitectura.md`](arquitectura.md#el-dj), el diseño [`superpowers/specs/2026-12-06-dj-compartido-design.md`](superpowers/specs/2026-12-06-dj-compartido-design.md) y el plan [`superpowers/plans/2026-12-06-dj-compartido.md`](superpowers/plans/2026-12-06-dj-compartido.md).
Las ideas que salieron de esa charla (voces del DJ por el mismo camino, WebRTC entre tu web y tu PC, emisoras MP3 en el
navegador) y los precios de R2, Neon y el TURN de Cloudflare: [`relevamiento/piezas-r2-y-webrtc.md`](relevamiento/piezas-r2-y-webrtc.md).
La voz del DJ habla sobre el empalme entre dos temas (20/11, CASSETTE-FM-qi26): se ancla al **corte**, no al arranque del
tema nuevo, y cae en `inicio`, `entre` o `final` (o `mixto`, al azar; `posicion_voz` en `[dj]` o en el `"dj"` de cada emisora)
con textos adaptados a cada posición: [`superpowers/specs/2026-11-20-voz-entre-temas-design.md`](superpowers/specs/2026-11-20-voz-entre-temas-design.md),
plan en [`superpowers/plans/2026-11-20-voz-entre-temas.md`](superpowers/plans/2026-11-20-voz-entre-temas.md). Sin crossfade todavía.
Radio por oyentes (20/11, CASSETTE-FM-ta67): la radio suena solo si alguien la escucha; esta PC es un oyente más (su
monitor local), igual que un `/stream` de la LAN o la nube. Sin oyentes durante `segundos_hasta_dormir` (60 s) el `Vigilante`
la duerme; abrir un stream o elegir emisora con cero oyentes la despierta (y te vuelve el primer oyente). Ya no existen
`/apagar` ni `cassette off`: dejar de escuchar en todos lados es apagarla, y `cassette stop`/`start` apagan y levantan todo
(radio, Soloist, DJ, Ollama): [`superpowers/specs/2026-11-20-radio-por-oyentes-design.md`](superpowers/specs/2026-11-20-radio-por-oyentes-design.md),
plan en [`superpowers/plans/2026-11-20-radio-por-oyentes.md`](superpowers/plans/2026-11-20-radio-por-oyentes.md).
Logo automático (30/11, CASSETTE-FM-ysc0): una emisora de Spotify sin `"icono"` usa la imagen de su playlist recortada en
círculo, en la caché (no en `estaciones.json`, así el manual siempre manda); ver [`uso.md`](uso.md#logos).
Wayland fase 1 (CASSETTE-FM-cm0m, 30/11, rama `escritorio-wayland`): fuera de Cinnamon, `cassette dial --ventana` (el dial de la
terminal en su ventana; el atajo lo abre y lo cierra), el módulo `cassette waybar` (las barritas del applet en Braille, el casete
apagado) y `cassette wayland`, que suma el módulo a Waybar y en Hyprland (Lua o hyprlang) el atajo Super+Alt+R, verificando con
`hyprctl configerrors` y deshaciendo si hay error. Solo asume Wayland: lo demás se usa si está.
[`superpowers/specs/2026-11-30-wayland-fase-1-design.md`](superpowers/specs/2026-11-30-wayland-fase-1-design.md). Fase 2 (30/11,
misma rama): el dial de logos del applet en GTK3 (`dial_gtk.py`, con el Python del sistema; gtk-layer-shell si está) que abre
`dial --ventana`; la lógica en `dial_logos.py` (logic.js y la clase `Dial` en Python); GTK3 y no GTK4 porque gtk4-layer-shell
no está en Mint 22/Ubuntu 24.04. [`superpowers/specs/2026-11-30-wayland-fase-2-dial-de-logos-design.md`](superpowers/specs/2026-11-30-wayland-fase-2-dial-de-logos-design.md).
Emisoras de carpeta desde `cassette nueva`, el asistente y el modal del applet (CASSETTE-FM-srr5, 06/12): el argumento es el link de una playlist o la ruta de una carpeta con música; ver [`uso.md`](uso.md#emisoras) y el plan [`superpowers/plans/2026-12-06-emisoras-de-carpeta.md`](superpowers/plans/2026-12-06-emisoras-de-carpeta.md).
Invitaciones (CASSETTE-FM-8u4q, 07/12, hecho en la rama `cadenas-compartidas`, falta la prueba real en Android e iPhone con datos móviles): prestar tu receptor a gente sin cuenta con un link, solo por WebRTC y TURN; ver [`uso.md`](uso.md#invitar-a-alguien-sin-cuenta) y el diseño [`superpowers/specs/2026-12-07-invitaciones-design.md`](superpowers/specs/2026-12-07-invitaciones-design.md).
Prender desde volumen 0 sube a 50. Ojo al tocar el applet: `ReloadXlet` recarga `applet.js` pero no `logic.js` (queda en caché hasta reiniciar Cinnamon).

## Documentación del proyecto

El README es la puerta de entrada y reparte el resto (20/11): [`setup.md`](setup.md) para instalar y configurar cada módulo en
orden, [`uso.md`](uso.md), [`dj.md`](dj.md), [`configuracion.md`](configuracion.md) y [`arquitectura.md`](arquitectura.md)
(decisiones técnicas). Este documento queda como bitácora de estado y decisiones: **al agregar una función, actualizá el
documento temático que corresponda** (no el README) y dejá acá, como mucho, una línea con el enlace al diseño.

## Relevamiento previo (leer antes de diseñar)

- [`relevamiento/radio-dj.md`](relevamiento/radio-dj.md) — evaluación de https://github.com/johncrash64/radio-dj,
  bugs encontrados, mediciones con un LLM local (Ollama), pruebas de voces TTS y voces elegidas por el usuario,
  y el enfoque propuesto ("reloj virtual" por estación, sin Icecast).
- Conversación original completa (transcript de Claude Code, JSONL):
  `~/.claude/projects/-home-matimed-Descargas-radio-dj/79cf7bf7-b9b8-4c9c-beaf-e557bfd2507c.jsonl`
- Material de la prueba fuera del repo (descartable): `~/Descargas/radio-dj/` (código de radio-dj, clips de voz).
  Imágenes y volúmenes de Docker: `radio-dj-test`, `radio-dj-kokoro`, `rdj-ollama` (modelo `qwen2.5:3b`), red `rdj-net`.
- [`relevamiento/hosting-sitio-central.md`](relevamiento/hosting-sitio-central.md) — dónde alojar el sitio central
  (26/11): Render por ahora (5 GB de tráfico por mes) y, cuando haga falta, OVHcloud VPS-1 (CASSETTE-FM-4iil).

## Decisiones tomadas

- Proyecto nuevo desde cero; radio-dj solo como referencia de ideas.
- Voz del DJ: **Kokoro** en inglés (una voz por estación, elegidas el 14/11) y **Piper `es_AR-daniela-high`**
  ("daniela") en español: es la locutora. Banco de voces del 16/11 con guiones reales: en español Daniela ganó a
  todas; después `ef_dora` (Kokoro), `es_MX-claude-high`, `es_MX-ald-medium` (Piper) y `alex_santa` (mezcla de
  Kokoro), que quedan como alias listos en `~/.config/cassette-dj/config.toml`.
- TTS pesados descartados (banco del 16/11, en este equipo): XTTS-v2 tarda ~2× la duración del audio y usa 4 GB;
  Qwen3-TTS 0.6B y Chatterbox multilingüe, 5–7× y 5,5–6 GB. Sin una mejora audible clara frente a Kokoro y Piper,
  no compensa.
- Hora y clima: Buenos Aires, Argentina.
- Primero la radio sin DJ; el DJ después.

## Equipo objetivo

Linux Mint, Ryzen 5 5600G (sin GPU dedicada, gráficos Vega integrados), 13 GB de RAM. Ya instalados: mpv, Docker,
Python 3, Node. No hay Ollama ni Go instalados en el sistema (en las pruebas corrieron en Docker).

## Gestión del trabajo

- Tareas en **Beans**, integrado en este repo (`.beans/`, prefijo `CASSETTE-FM-`).
  `beans list`, `beans show <id>`; para crear: `/beans:create <descripción>`.
- Git con remoto `github` (git@github.com:Matimed/Cassette-FM.git), rama `main`. Las versiones llevan tag `vX.Y.Z` (versionado semántico; la primera, `v0.1.0`, del 2026-11-26; la `v0.2.0`, del 2026-12-11, trae el sitio central) y su release en GitHub con notas.
- Render (sitio central): Blueprint en [`render.yaml`](../render.yaml); `cassette-fm` (producción) se despliega solo con cada
  push a `main` y `cassette-fm-dev` con cada push a `cadenas-compartidas`. Claves fuera del repo, en
  `~/.config/cassette-fm/sitio-prod.env` y `~/.config/cassette-fm-dev/sitio-dev.env` (modo 600).
