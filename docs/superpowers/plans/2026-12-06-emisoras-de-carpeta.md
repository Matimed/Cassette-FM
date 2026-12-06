# Crear emisoras de carpeta además de playlist (CASSETTE-FM-srr5)

**Objetivo:** que `cassette nueva`, el asistente (`cassette setup`) y el modal «Nueva emisora…» del applet creen
emisoras desde una **carpeta de música** igual que desde una playlist de Spotify, con la misma voz, el mismo idioma y el
mismo logo.

Hoy las emisoras de carpeta se agregan a mano en `estaciones.json` (`{"nombre": …, "fuente": {"carpeta": "/ruta/absoluta"}}`).
Ahora que se comparten en la cadena (CASSETTE-FM-iep1), crearlas tiene que ser igual de fácil.

Wayland (`cassette waybar`, los diales) y la web no tienen hoy forma de crear emisoras: no se agrega ninguna.

## Reglas

- TDD y un commit por tarea, en español, terminando con `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
- Tests: `.venv/bin/python -m pytest -q` del worktree y `node --test applet/tests relay/web/tests`.
- No tocar nada fuera del worktree ni la radio estable. No hacer push.

## Tarea 1 — `cassette nueva NOMBRE ORIGEN` (Python)

**El argumento:** el posicional `playlist` pasa a llamarse `origen`: «el link o la URI de una playlist de Spotify, o la
ruta de una carpeta con música». Se decide así:

- si `emisoras.playlist_de(origen)` lo reconoce, es Spotify, como hoy;
- si no, se toma como ruta (`expanduser`, y `resolve` para guardarla absoluta).
  - Si no existe o no es una carpeta, el error es `«X» no es el link de una playlist de Spotify ni una carpeta`.
  - Una carpeta sin ningún archivo de audio adentro, contando subcarpetas, da el error `«X» no tiene música (mp3, flac,
    ogg o m4a)`. Usar `biblioteca.EXTENSIONES` y cortar en el primer archivo que sirva, sin escanear todo.

**La función nueva:** la parte pura va en `emisora_nueva.py`, por ejemplo
`origen_de(texto) -> tuple[str, str]` que devuelve `("spotify", texto_original)` o `("carpeta", ruta_absoluta)`, con tests.

**Qué se guarda:**
- Una emisora de carpeta va con `"fuente": {"carpeta": "<ruta absoluta>"}` y el mismo `dj` e `icono` que una de Spotify.
- Si otra emisora ya usa la misma carpeta, no es un error: se avisa en la salida y se crea igual.
- **El mensaje:** `✓ Nombre (N temas) · DJ: …`. N sale de contar los archivos de audio, no del catálogo de Spotify.
- **Después:** igual que hoy, `/rescan` y `/sintonizar`.
- Si la carpeta está dentro de `~/Música`, la radio ya la conoce por ahí. Como la carpeta queda guardada como ruta
  absoluta, no se duplica nada.

**Textos que cambian:**
- la ayuda del subcomando: «crea una emisora con una playlist de Spotify o una carpeta de música y la sintoniza»;
- el docstring de `_nueva`;
- `emisora_nueva.py`.

**El asistente:** la función `nueva(nombre, link)` de `cli.py` y la llamada de `asistente.py` pasan `origen=` en vez de
`playlist=`.

**Tests** en `tests/test_cli*.py` y `tests/test_emisora_nueva.py`, siguiendo los que ya hay para `nueva`: carpeta válida,
carpeta sin música, ruta que no existe, `~` expandido, y que una playlist siga andando igual.

## Tarea 2 — El asistente acepta una carpeta

`_emisora_hacer` en `asistente.py` pide «Link de una playlist de Spotify o ruta de una carpeta con música (Enter para
hacerlo después)». El texto sobre las playlists que arma Spotify («Mix», «Descubrimiento semanal») se queda, porque
sigue valiendo para las playlists.

Mirá en el asistente si el paso de la emisora depende de que haya Spotify configurado. Si es así, que sin Spotify igual se
pueda crear una de carpeta, sin que cambie nada más del orden de los pasos.

Tests en `tests/test_asistente.py`.

## Tarea 3 — El modal del applet

En `applet/cassette-fm@cassette-fm/`:
- **La fila:** «Playlist» pasa a «Origen» (la etiqueta mide 4em: que entre). La pista del campo dice
  `link de playlist de Spotify o carpeta`.
- **El botón:** al lado, «Carpeta…» abre `zenity --file-selection --directory --title=Carpeta de la emisora` igual que
  «Examinar…» del logo (con `popModal`/`hide` y la vuelta) y escribe la ruta elegida en el campo.
- **`logic.js`:**
  - `argumentosCarpeta()`;
  - `faltante(nombre, origen)` dice «Falta la playlist o la carpeta»;
  - `argumentosNueva` no cambia de forma; el origen va donde iba el link.
  - Tests en `applet/tests/logic.test.js`.
- **`_ocupado`** también desactiva el botón nuevo.
- **El comentario** «El modal de "Nueva emisora…"…» se actualiza.

## Tarea 4 — Docs

`docs/uso.md`, `docs/setup.md` y `docs/configuracion.md`: donde dice que `cassette nueva` o el applet crean emisoras de
Spotify, contar que también crean emisoras de carpeta, con un ejemplo con ruta. Mirá también `README.md`. Agregá una línea
a `docs/project-context.md` si tiene una lista de funciones.

## Al terminar

Suite completa y node en verde, y un resumen de los commits.
