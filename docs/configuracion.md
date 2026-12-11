# Configuración (referencia)

Dónde vive cada archivo y qué significa cada clave. Para el orden en que conviene tocarlas está
[`setup.md`](setup.md); las claves del DJ están en [`dj.md`](dj.md). **Todas las claves son opcionales**: sin ningún
archivo de configuración la radio funciona con los valores por defecto.

Después de tocar `config.toml` hay que reiniciar el servicio (`systemctl --user restart cassette-fm`). Después de tocar
`estaciones.json` alcanza con `cassette rescan`.

## Dónde vive cada cosa

Se respetan `XDG_CONFIG_HOME`, `XDG_STATE_HOME`, `XDG_CACHE_HOME` y `XDG_DATA_HOME`; abajo, los valores por defecto.

| Archivo | Qué es | Lo escribe |
|---|---|---|
| `~/.config/cassette-fm/config.toml` | ajustes de la radio (esta página) | vos |
| `~/.config/cassette-fm/estaciones.json` | las emisoras | vos, o `cassette nueva/borrar/renombrar/icono` y el applet |
| `~/.config/cassette-fm/iconos/` | logos de las emisoras | `cassette icono` |
| `~/.config/cassette-fm/soloist.key` | API key de Soloist (modo 600, **secreta**) | vos |
| `~/.config/cassette-fm/piezas.secreto` | el secreto con el que se calculan los ids de los temas publicados (modo 600, **secreto**; se crea solo) | la radio |
| `~/.config/cassette-fm/lan.token` | clave de oyente de la LAN (`cassette lan`) | la radio |
| `~/.config/cassette-fm/cuenta.json` | el sitio central, tu usuario y el número de esta PC (sin secretos) | `cassette registrar` |
| `~/.config/cassette-fm/cuenta.token` | la clave de esta PC en el sitio central (modo 600, **secreta**) | `cassette registrar` |
| `~/.config/cassette-dj/config.toml` | ajustes del servicio DJ | vos |
| `~/.config/cassette-dj/lexico.toml` | pronunciación de nombres propios | vos |
| `~/.config/systemd/user/cassette-*.service` | las unidades de los servicios | los instaladores |
| `~/.local/state/cassette-fm/estado.json` | última emisora, volumen, monitor y agendas de las peticiones | la radio |
| `~/.local/state/cassette-fm/spotify-token.json` | sesión de Spotify (se renueva sola) | `cassette spotify login` |
| `~/.local/state/cassette-fm/reinicio.json` | marcador del último reinicio automático | la radio |
| `~/.cache/cassette-fm/` | duraciones de los temas, `spotify.json` (temas e imagen de las playlists), `logos-playlists/` (el logo automático de las emisoras de Spotify sin `icono`), `piezas/` (los temas bajados de emisoras MP3 de otras cadenas, con tope y borrado de lo viejo) y `piezas-subida/` (el espacio de trabajo al recodificar los tuyos) | la radio |
| `~/.local/share/cassette-fm/soloist/` | el binario de Soloist y su sesión | `instalar-spotify.sh` |
| `~/.local/state/cassette-dj/guiones.jsonl` | todo lo que dijo el DJ (no se borra nunca) | el servicio DJ |
| `~/.local/state/cassette-dj/hechos.sqlite` | caché de clima y datos de MusicBrainz | el servicio DJ |
| `~/.local/state/cassette-dj/ensayos/` | registros de `scripts/herramientas/ensayo-dj.py` | el ensayo |
| `~/.local/share/cassette-dj/modelos/` | modelos de voz (Kokoro y `piper/`) | `cassette-dj modelos` |
| `~/.local/share/cassette-dj/ollama/` | modelos del LLM | `instalar-llm.sh` |

Las claves y la API key de Soloist son secretos: no las pongas en capturas, mensajes ni en el repositorio.

## `config.toml` de la radio

```toml
raiz_musica = "~/Música"   # solo para crear estaciones.json la primera vez
puerto = 7710              # la API de control escucha solo en 127.0.0.1
avisos = false             # true: notificación de escritorio con emisora y tema al cambiar
normalizar = true          # parejiza el volumen entre temas con una ganancia por tema (-14 LUFS)
ajuste_volumen_db = 0      # nivel de las emisoras locales frente a la voz del DJ y Spotify (-30 a 30 dB)
bus_audio = true           # todo el audio sale al sink virtual radio_virtual (ver arquitectura.md)
segundos_hasta_dormir = 60 # sin oyentes tanto tiempo, la radio se duerme sola
ventana_mp3 = 20           # cuántos temas por delante sube esta PC de una emisora de carpeta que otra PC escucha
subida_piezas_kbps = 4000  # tope de velocidad al subir esas piezas al sitio (kilobits por segundo)
cache_piezas_mb = 1024     # tope de la caché local de las piezas de emisoras MP3 de otras cadenas
invitados_max = 3          # cuántos invitados (con un link tuyo) escuchan a la vez esta PC por WebRTC
```

| Clave | Por defecto | Qué es |
|---|---|---|
| `raiz_musica` | `~/Música` | solo se usa para crear `estaciones.json` la primera vez, con sus subcarpetas |
| `puerto` | `7710` | puerto de la API de control (solo `127.0.0.1`) |
| `avisos` | `false` | notificación de escritorio al cambiar de emisora (el applet ya la muestra) |
| `normalizar` | `true` | parejiza el volumen de los temas **locales** llevando cada uno a -14 LUFS (con el pico real de -1 dBTP como techo). Cada tema se mide una sola vez con `ffmpeg` (o se usan sus tags ReplayGain), en segundo plano y a baja prioridad, y el resultado queda en `~/.cache/cassette-fm/duraciones.json`; hasta que se mide, el tema suena tal cual. `false` = sin ganancia. Ver [Normalización](#normalización-del-volumen) |
| `ajuste_volumen_db` | `0` | nivel de las emisoras locales frente a la voz del DJ y a Spotify |
| `bus_audio` | `true` | usa el bus virtual `radio_virtual`. Sin él no hay retransmisión por red ni sueño automático |
| `segundos_hasta_dormir` | `60` | tiempo sin oyentes antes de dormirse |
| `ventana_mp3` | `20` | de 1 a 100. Cuántos temas por delante (el que suena y los siguientes de la agenda, ≈ 1 h 20 con 20) sube esta PC al sitio de una emisora de carpeta **mientras otra PC la escucha**. Más ventana aguanta cortes de subida más largos pero sube más temas que quizá nadie oiga (~3 MB cada uno) |
| `subida_piezas_kbps` | `4000` | de 100 a 1 000 000. Tope de velocidad al subir una pieza, para que publicar no sature tu conexión. La recodificación va aparte, a baja prioridad de CPU |
| `cache_piezas_mb` | `1024` | de 50 a 100 000. Tope de la caché de `~/.cache/cassette-fm/piezas/`, donde se guardan los temas que bajás de emisoras MP3 de otras cadenas. Al pasarse se borra lo más viejo (nunca lo que suena ni lo que sigue) y lo que lleva más de 7 días sin usarse se borra siempre |
| `invitados_max` | `3` | de 0 a 10. Cuántos invitados (gente sin cuenta con un link tuyo) pueden escuchar a la vez esta PC por WebRTC. Tus aparatos tienen su lugar aparte |

Los tres niveles (emisoras locales, voz del DJ con `[dj] ganancia_voz_db` y Spotify con `[spotify] ajuste_volumen_db`) se
miden en el bus, antes del volumen del monitor, así que se pueden emparejar sin tocar el volumen de la radio. Con los
valores por defecto las locales quedan en -14 LUFS (`normalizar`), la voz ≈ 1,5 dB más abajo (≈ -15,5 LUFS) y Spotify a un nivel
que depende de la playlist: correr `calibrar-spotify.py` de nuevo si lo notás más fuerte que las locales (las locales
bajaron ≈ 2,5 dB al cambiar `dynaudnorm` por la ganancia por tema).
`scripts/herramientas/calibrar-spotify.py` propone el `ajuste_volumen_db` de Spotify.

### Normalización del volumen

Con `normalizar = true` ningún filtro actúa en vivo sobre el audio. Cada tema local tiene una **ganancia** propia:

- **Medición.** Un hilo de fondo (`normalizacion.py`, a `nice -n 19`, de a un tema por vez) mide con `ffmpeg -af ebur128=peak=true`
  la sonoridad integrada (LUFS) y el pico real (dBTP). Si el archivo trae `REPLAYGAIN_TRACK_GAIN`/`PEAK` se usan esos
  tags (referencia de -18 LUFS) y no se mide. Nunca frena el escaneo ni el arranque.
- **Caché.** El resultado (`lufs`, `pico`) se guarda en `duraciones.json` junto a la duración, tema por tema, y vale
  mientras no cambien el `mtime` ni el tamaño del archivo (si cambia, se vuelve a medir). Un tema que ffmpeg no puede
  medir queda marcado (`sin_ganancia`) y no se reintenta hasta que el archivo cambie. Sin `ffmpeg` instalado no se marca
  nada: los temas suenan sin ganancia y se miden solos cuando haya.
- **Reproducción.** Al cargar cada tema, la radio le pasa a mpv, como opción de ese archivo, `af=lavfi=[volume=XdB]` con
  `X = min(-14 - LUFS, -1 - pico)` (acotada entre -20 y +12 dB). La opción vale solo para ese archivo: no se acumula
  entre temas ni toca la estática, el pitido ni la voz del DJ (otro mpv). Un tema sin datos suena con ganancia 0.
- **Las piezas** (los temas de tus emisoras MP3 que se suben para quien escucha tu cadena) se recodifican ya con su
  ganancia: quien las escucha las oye parejas sin hacer nada. Si un tema todavía no estaba medido, se lo mide al armar la pieza.
- **Lo que no se normaliza:** Spotify.

### `[dj]`

Activa el DJ y lo conecta con su servicio. Todas las claves están en [`dj.md`](dj.md#parámetros-de-dj).

```toml
[dj]
activo = true
url = "http://127.0.0.1:7720"
```

`activo` quiere decir «**esta PC fabrica voces**». Con `activo = false` (lo que trae una instalación nueva) la PC no tiene
planificador ni le pide nada al servicio DJ, ni para sus emisoras ni para las de otros; pero el locutor está siempre armado,
así que **oye** las voces que fabrican otras PCs en las emisoras compartidas. Para no oír al locutor en una radio, usá la
casilla «Mutear locutor» del menú de la web (o `cassette locutor mutear`): no está en el `config.toml`, se recuerda en el
estado de esa PC.

### `[spotify]`

| Clave | Por defecto | Qué es |
|---|---|---|
| `activo` | `true` | `false`: las emisoras de Spotify se ignoran y Soloist no se usa |
| `client_id` | el del autor | el Client ID de la app de desarrollador de Spotify (conviene [la tuya](setup.md#21-tu-propia-app-de-desarrollador-de-spotify)) |
| `puerto_login` | `8888` | puerto del `redirect http://127.0.0.1:<puerto>/callback` del login |
| `ajuste_volumen_db` | `0` | para que Spotify suene tan fuerte como las emisoras locales |
| `nombre_dispositivo` | `cassette-fm` | nombre de Soloist como dispositivo de Spotify |
| `soloist_ws` | `ws://127.0.0.1:9787` | WebSocket local de Soloist |
| `soloist_bin` | `~/.local/share/cassette-fm/soloist/bin/soloist` | dónde está el binario |
| `uris_por_pedido` | `100` | temas que se le mandan a Spotify de una vez |
| `tolerancia_resync_segundos` | `3` | desfase con el reloj que hace re-sintonizar al empezar un tema |
| `timeout_segundos` | `10` | espera máxima por la Web API |

### `[lan]` (otra PC propia)

| Clave | Por defecto | Qué es |
|---|---|---|
| `activo` | `false` | sin esto no se abre ningún puerto |
| `puerto` | `8765` | |
| `escuchar` | `"auto"` | la IP de Tailscale si existe (si no, todas las interfaces) o una IP concreta |
| `max_oyentes` | `4` | |

### El sitio central (no hay sección en `config.toml`)

La conexión con el sitio no se configura acá: la fija `cassette registrar` en `cuenta.json` y `cuenta.token` (ver la tabla
de arriba y [`setup.md`](setup.md#5-escuchar-desde-cualquier-lado-opcional)). Sin esos archivos, la radio no se conecta a
nada. Una sección de la nube de una versión vieja en `config.toml` es un error: borrala y registrá la PC.

Las variables del sitio (`DATABASE_URL`, `CODIGO_GRUPO`, `ADMIN_PASSWORD`, `PORT`, las de tráfico y las del almacenamiento de
piezas, `S3_*` y `PIEZAS_*`) son del contenedor, no
de la PC: están en [`relay/README.md`](../relay/README.md#variables).

## `estaciones.json` (las emisoras)

Una lista en el orden en que se rotan:

```json
[
  {"nombre": "Lentos", "fuente": {"carpeta": "~/Música/Lentos"}, "dj": {"idioma": "es", "voz": "daniela"}},
  {"nombre": "Otra", "fuente": {"carpeta": "/media/disco/música/otra"}, "publicar": false},
  {"nombre": "Sing", "fuente": {"spotify": "https://open.spotify.com/playlist/<id>"}, "icono": "iconos/sing.png"}
]
```

| Campo | Qué es |
|---|---|
| `nombre` | cómo se llama la emisora (único; se busca sin importar mayúsculas) |
| `fuente` | una carpeta (`{"carpeta": …}`: ruta absoluta o con `~`, en cualquier lugar del disco) **o** una playlist de Spotify (`{"spotify": …}`: link o URI). Una emisora es una u otra, no se mezclan |
| `dj` | (opcional) pisa los ajustes de `[dj]` del `config.toml` solo para esta emisora: `voz`, `idioma`, `personalidad`, `velocidad`, `frecuencia`, `posicion_voz`… (ver [`dj.md`](dj.md)) |
| `icono` | (opcional) imagen PNG, JPG o SVG; ruta absoluta o relativa a `~/.config/cassette-fm/`. Sin él, una emisora de Spotify usa la imagen de su playlist (ver [Logos](uso.md#logos)) |
| `publicar` | (opcional, `true` por defecto) `false` deja una emisora de **carpeta** fuera de tu cadena en el sitio central: nadie más la ve ni la escucha. Las de Spotify se publican siempre. Ver [Emisoras de carpetas en la cadena](uso.md#emisoras-de-carpetas-en-la-cadena) |

- **Para agregar una**, sin editar el archivo: `cassette nueva "Rock Nacional" ~/Música/Rock` (una carpeta, con su ruta
  absoluta) o `cassette nueva "Sing" <link de la playlist>` (Spotify), o *Nueva emisora…* en el applet. Ver
  [Emisoras en `uso.md`](uso.md#emisoras).
- **La primera vez** el archivo se crea solo con las subcarpetas de `raiz_musica` y los `[dj.estaciones."X"]` que hubiera
  en el `config.toml`. Desde entonces `[dj.estaciones]` del `config.toml` se ignora (avisa una vez en el log).
- `cassette rescan` lo relee. Si quedó mal escrito, la radio sigue con las emisoras que tenía y el comando muestra el error
  con la línea. Si está mal escrito **al arrancar**, el servicio no levanta: el motivo se ve con
  `journalctl --user -u cassette-fm -n 20`.
- El **orden de los temas** de una emisora sale de su nombre y del contenido de su carpeta (o playlist): renombrarla, o
  cambiar lo que tiene, la hace «saltar» a otro punto.
