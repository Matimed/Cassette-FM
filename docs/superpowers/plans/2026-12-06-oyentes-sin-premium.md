# Oyentes sin Spotify Premium (CASSETTE-FM-lc3r)

**Objetivo:** una PC que no puede tocar Spotify (sin `[spotify] activo`, sin Soloist o con una cuenta que no es Premium)
sigue viendo las emisoras de Spotify de todas las cadenas, pero deshabilitadas: el nombre en gris, el logo en blanco y
negro y el aviso «Solo disponible con una cuenta de Spotify Premium». No se pueden sintonizar. Así se ven en el applet,
los diales (logos, GTK/Wayland y terminal), la web y la CLI.

**Decisiones:**
- Una PC sin `[spotify] activo` ya ignora sus emisoras propias de Spotify (`Catalogo(reproduce_spotify=False)`). Eso no
  cambia. Una PC con Spotify activo y la cuenta no Premium sí las tiene: se ven deshabilitadas como las ajenas.
- Si Spotify deja de estar disponible (Premium vencido) con una emisora de Spotify sonando, la radio se apaga con el aviso
  de siempre (`_dejar_aviso` + `avisar`), con el texto `SOLO_PREMIUM`.
- Mientras no se sabe (arranque sin red, `/me` falla por la red), se da por disponible si la config y Soloist lo
  permiten: un corte de red no tiene que dejar todo en gris. Solo un `product` distinto de `"premium"` lo apaga.
- `siguiente`/`anterior` (propias y ajenas) saltean las emisoras no disponibles. Si ninguna lo está, el error es
  `SOLO_PREMIUM`.

**Texto único:** `SOLO_PREMIUM = "Solo disponible con una cuenta de Spotify Premium"` en `src/cassette_fm/ajenas.py`
(reemplaza a `SIN_SPOTIFY`, que se borra). La web y el applet usan el mismo texto.

**Forma nueva de `/api/cadenas`** (local, LAN y sitio): cada emisora suma `"tipo": "spotify" | "mp3"`. La local y la LAN
suman además `"disponible": bool` (`tipo != "spotify" or puede_spotify`). El sitio no sabe qué PC escucha: la web lo
calcula con `estado.receptor.radio.spotify`. Los clientes toman `disponible` ausente como `true` y `tipo` ausente como
`"mp3"`: así un sitio o una radio viejos se ven como hoy.

---

## Grupo 1 — Núcleo (Python)

1. **`src/cassette_fm/capacidad_spotify.py` (nuevo).** `class CapacidadSpotify(config_spotify, cliente, reloj=time.monotonic,
   existe=Path.exists)`:
   - `puede() -> bool`: `False` si `not activo` o si no existe `soloist_bin`; si no, el último `product` conocido
     (`None` = no se sabe → `True`).
   - `comprobar() -> None`: pide `/me` (si hay `cliente`), guarda `product == "premium"`; un `ErrorSpotify` de red deja el
     valor anterior. Si `puede()` cambió, llama a `al_cambiar(puede)`.
   - `arrancar(parar: threading.Event)`: hilo daemon que comprueba al arrancar y cada 6 h (`_CADA = 6 * 3600`).
   - Tests en `tests/test_capacidad_spotify.py` con un cliente falso: inactivo, sin Soloist, premium, free, error de red
     (conserva), `al_cambiar` solo al cambiar.
2. **`Radio`** (`src/cassette_fm/radio.py`): parámetro `puede_spotify: Callable[[], bool] = lambda: True`.
   - `estado()` suma `"spotify": self._puede_spotify()`.
   - `_sintonizar` de una `Estacion` con `fuente == "spotify"` y sin capacidad → `SpotifyNoConfigurado(SOLO_PREMIUM)`
     (antes de tocar nada). Cubre `sintonizar`, `sintonizar_ajena`, `encender` y `_retomar_ajena`.
   - `_rotar` saltea las propias de Spotify si no hay capacidad (si no queda ninguna, `SpotifyNoConfigurado`).
   - `encender` sin ajena: si la guardada es de Spotify y no hay capacidad, la primera disponible; si no hay, error.
   - `spotify_cambio(puede: bool)`: si quedó en `False` y suena una emisora de Spotify (propia o ajena), `_apagar()` +
     `_dejar_aviso(nombre, SOLO_PREMIUM)` y `avisar` fuera del lock (como `quitar_ajena`). Avisa el cambio de estado en
     cualquier caso (el `spotify` del estado cambió).
   - Tests en `tests/test_radio.py`.
3. **`SpotifyNoConfigurado`** (`reproductores.py`): su mensaje por defecto pasa a `SOLO_PREMIUM` (importar de un módulo
   sin ciclos: si `ajenas` importa `reproductores`, definir `SOLO_PREMIUM` en `reproductores.py` y reexportarlo desde
   `ajenas`).
4. **`Ajenas`** (`ajenas.py`):
   - `SinSpotify` con `SOLO_PREMIUM` por defecto.
   - `sintonizar`: también la rama de las propias atrapa `SpotifyNoConfigurado` → `SinSpotify`.
   - Antes de pedir una ajena al sitio: si el directorio dice `tipo == "spotify"` y la radio no puede (`radio.estado()
     ["spotify"]` o un `puede_spotify` inyectado), `SinSpotify` sin pedir nada.
   - `rotar` saltea las del directorio con `tipo == "spotify"` si no hay capacidad.
   - El `api.py`, el `lan_server.py` y el `puente_sitio.py` ya mapean `SinSpotify` (409 / respuesta con error): revisar
     que también lo hagan las rutas `next`/`prev`/`play` que llaman a la radio directo (si alguna no pasa por `Ajenas`,
     atrapar `SpotifyNoConfigurado` → 409 con el texto).
5. **Estado al sitio:** `"spotify"` entra en `_CAMPOS` de `lan_server.py` (así sale en `/status` y en el mensaje
   `estado` del puente).
6. **`vista_cadenas.cadenas(radio, ajenas, propio)`:** cada emisora suma `tipo` y `disponible`. Propias: `tipo` de
   `Estacion.fuente` (`"spotify"` o `"mp3"`). Ajenas: `tipo` del directorio si es `"spotify"`/`"mp3"`, si no `"mp3"`.
   `disponible = tipo != "spotify" or radio.estado().get("spotify", True)`. Tests en `tests/test_vista_cadenas.py`.
7. **`servicio.py`:** crea `CapacidadSpotify(config.spotify, cliente)`, la pasa a la `Radio` (`puede_spotify=capacidad.puede`),
   `capacidad.al_cambiar = radio.spotify_cambio`, y la arranca con el `parar` del servicio.
8. **CLI** (`cli.py`):
   - `cassette cadenas`: las emisoras con `disponible == False` llevan `  (solo con Spotify Premium)` y, si la salida es
     una terminal, en gris (`\033[2m…\033[0m`).
   - `cassette tune`/`sintonizar` a una no disponible: el 409 ya trae el texto; que se imprima tal cual, sin traza ni
     prefijo de error genérico. Verificarlo y ajustar si hace falta.

## Grupo 2 — Sitio y web

1. **`relay/cassette_relay/presencia.py` `directorio`:** cada emisora suma `"tipo": tipo_del_catalogo(e.catalogo)`.
   Revisar los tests que comparan el directorio entero.
2. **`api.py` `cadenas`:** cada emisora suma `"tipo": e["tipo"]`.
3. **`receptores.py` `_estado_nuevo`:** si viene `spotify`, se normaliza a `nuevo["spotify"] is not False` (cualquier
   otra cosa que `false` cuenta como sí: una PC vieja no lo manda y no tiene que verse sin Spotify).
4. **Web** (`relay/web/index.html` y `social.js`):
   - `social.js`: `disponible(emisora, radio)` → `emisora.disponible !== undefined ? emisora.disponible !== false :
     !(emisora.tipo === "spotify" && radio && radio.spotify === false)`; y la constante `SOLO_PREMIUM`. Tests en el
     archivo de tests de `social.js` que ya existe.
   - Lista de cadenas y dial: clase `no-disponible` (CSS: nombre `color` gris, `img { filter: grayscale(1); opacity: .6 }`).
     El `title` y una línea chica debajo del nombre con `SOLO_PREMIUM`.
   - Tocar una no disponible: `aviso(SOLO_PREMIUM)` y no se manda nada (`sintonizarEn` y el dial).
   - Al cambiar el estado del receptor (otra PC elegida o `spotify` cambió) se vuelve a pintar la lista.
   - Siempre `textContent`, nunca `innerHTML` con datos.

## Grupo 3 — Applet y diales

1. **Applet** (`applet/cassette-fm@cassette-fm/logic.js` y `applet.js`):
   - `logic.js`: `disponible(emisora)` (`emisora.disponible !== false`) y `SOLO_PREMIUM`; la rotación del dial y la lista
     saltean o marcan las no disponibles según lo que ya haga cada función. Tests en `applet/tests/logic.test.js`.
   - Menú: el ítem con el nombre en gris (estilo `color: #888`), el logo con un efecto de desaturación
     (`Clutter.DesaturateEffect`) y, al activarlo, `Main.notify`/el aviso que ya usa el applet con `SOLO_PREMIUM` en vez de
     sintonizar.
   - Dial de logos (clase `Dial`): el logo desaturado, el nombre gris y, si es la elegida, `SOLO_PREMIUM` en el rótulo;
     Enter sobre ella muestra el aviso y no sintoniza.
2. **`dial_logos.py`:** las mismas funciones que `logic.js` (`disponible`, `SOLO_PREMIUM`) y lo que decide qué pasa con
   Enter. Tests en `tests/test_dial_logos.py`.
3. **`dial_gtk.py`:** el logo en gris (pintarlo con cairo en escala de grises: `set_operator(HSL_SATURATION)` sobre el
   logo, o convertir el pixbuf con `saturate_and_pixelate(..., 0.0, False)`), el nombre gris y el aviso bajo el nombre
   de la elegida.
4. **`dial_terminal.py`:** el nombre con atributo `curses.A_DIM` y `(solo con Spotify Premium)` al lado; Enter muestra
   el aviso en la línea de estado.

## Grupo 4 — Asistente

1. **Paso nuevo `paso_premium` («Spotify Premium»)**, después de `paso_radio`:
   - `hecho`: hay `client_id` en la config o `[spotify] activo = false` está escrito.
   - `hacer`: «¿Tenés Spotify Premium? (S/n)». Sí → `True` (siguen los pasos de Spotify). No → escribe
     `activo = false` en `[spotify]` de `config.toml` (generalizar `_con_client_id`/`escribir_client_id` a
     `escribir_spotify(archivo, clave, valor)` con la misma verificación y vuelta atrás), dice «Sin Premium escuchás las
     emisoras de carpetas de todas las cadenas y armás las tuyas con tu música» y devuelve `True`.
2. `paso_client_id`, `paso_soloist` y `paso_spotify`: `hecho` también si Spotify está inactivo en la config.
3. `paso_emisora` con Spotify inactivo: el texto pide solo una carpeta (sin lo de las playlists). `_emisora_hecho` no
   cambia: con la cuenta hecha se saltea; sin cuenta se pregunta (y Enter lo deja para después). No contar las emisoras
   de `estaciones.json`: se llena solo con las subcarpetas de `~/Música`.
4. Intro de `correr_asistente`: «Spotify Premium (opcional: sin Premium escuchás las emisoras de carpetas de todas las
   cadenas y armás las tuyas con tu música).»
5. Tests en `tests/test_asistente.py`: sin Premium no se pide nada de Spotify, queda `activo = false` y la config se lee
   con `config.cargar`.

## Docs

- `docs/uso.md`: un párrafo «Sin Spotify Premium».
- `docs/arquitectura.md`: `spotify` en el estado, `tipo`/`disponible` en `/api/cadenas`, `CapacidadSpotify`.

## Verificación

- `uv run pytest -q` (o el comando de tests del repo), `node --test applet/tests` y los tests del relay.
- A mano en la notebook (instancia de prueba, apagarla al terminar): con `[spotify] activo = false`, `cassette cadenas`
  muestra las de Spotify marcadas y `cassette tune` a una de Spotify da el aviso.
