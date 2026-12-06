# Crear emisoras desde Wayland y desde la web (CASSETTE-FM-v040)

**Objetivo:** además de `cassette nueva` y el applet de Cinnamon (CASSETTE-FM-srr5), poder crear emisoras desde:
- **Wayland**, con una ventana GTK3;
- **la web del sitio**, solo el dueño de la cuenta y en la PC que publica.

**PRIORIDAD (pedido explícito del usuario):** tiene que ser imposible que un pedido desde la web, aunque venga de una
sesión robada o de un sitio comprometido, inyecte texto que termine en comandos, rutas o archivos arbitrarios de la PC que
publica. Todo lo que llega del sitio es **dato no confiable**. Ante la duda, rechazar.

## Reglas

- TDD y un commit por tarea, en español, terminando con `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
- Tests:
  - `.venv/bin/python -m pytest -q` (el núcleo);
  - `.venv/bin/python -m pytest -q relay/tests` (el sitio);
  - `node --test applet/tests relay/web/tests`.
- No tocar nada fuera del worktree, ni la radio estable ni sus servicios. Prohibido `systemctl status` o `ps` con
  argumentos sobre Soloist.
- No hacer push.
- Nunca `shell=True`, `os.system`, `eval` ni `exec`. Los subprocesos van siempre con lista de argumentos y `--` antes de
  los posicionales que vengan de afuera.
- En la web, el texto que viene de la PC (nombres de carpetas, alias de voces) se pinta con `textContent`, nunca con
  `innerHTML`: un nombre de carpeta puede traer `<img onerror=…>`.

## Grupo A — Wayland

### Tarea A1 — `nueva_gtk.py`

Una ventana GTK3, con el Python del sistema, igual que `dial_gtk.py`. Copiá su cabecera: `sys.path` y compatibilidad
con 3.10. Es el equivalente del modal del applet (`DialogoEmisora` en `applet/cassette-fm@cassette-fm/applet.js`).

**Campos:**
- nombre;
- origen: una entrada, más un botón «Carpeta…» con `Gtk.FileChooserDialog` en modo `SELECT_FOLDER`;
- idioma: Cualquiera, Español o Inglés;
- voz: un combo con «Al azar» y las de `cassette voces --json`, filtradas por idioma como en `logic.js`;
- logo: «Examinar…» con filtro de imágenes, y «Quitar».

Los botones son Cancelar y Crear.

**Al crear:**
- Corre `cassette nueva` en un hilo, con `subprocess.run([...], capture_output=True)` y lista de argumentos (opciones,
  después `--`, nombre y origen). Es la misma lista que `argumentosNueva` de `logic.js`.
- Mientras corre, la ventana queda bloqueada y el botón dice «Creando…».
- **Resultado:** si sale 0, se cierra. Si no, muestra el error, que es la última línea de stderr o de stdout, como
  `mensajeDeError`.
- Ponele la lógica pura a funciones testeables con el Python del venv, sin importar GTK: armar los argumentos, filtrar
  las voces y sacar el error. Puede ir en un módulo aparte, por ejemplo `nueva_ventana.py`.

**Sin GTK:** como `dial_gtk`, sale con 3 si el Python no tiene GTK3.

**Tests:** la lógica pura, y una prueba de estructura como `tests/test_applet_estructura.py`, si sirve.

### Tarea A2 — Lanzarla

- **El comando:** `cassette nueva --ventana`. Con `--ventana`, nombre y origen pasan a ser opcionales. Busca un Python
  del sistema con GTK3, con `ventana_dial.pythons_del_sistema` y `PRUEBA_GTK`, igual que `_dial` en `cli.py`, y lanza
  `nueva_gtk.py` desacoplado.
- **Sin GTK:** avisa en el escritorio (`_avisar_en_el_escritorio`) que use `cassette nueva` desde una terminal, y sale con
  1.
- **Waybar:** en `integracion_wayland.modulo_waybar`, `"on-click-middle"` abre `cassette nueva --ventana`. Actualizá los
  tests de la integración y `docs/uso.md`, en la parte de Wayland.

## Grupo B — Web

### Tarea B1 — El núcleo: crear una emisora sin la CLI

Hoy `_nueva` en `cli.py` valida, escribe `estaciones.json` y llama a la API local (`/rescan` y `/sintonizar`).

**Lo que se mueve:** la parte que valida y escribe pasa a `emisora_nueva.py`, en algo como
`crear(rutas, cfg, nombre, origen, voz=None, idioma=None, icono=None) -> Creada`, con lo que hoy se imprime (temas,
voz, si la voz está repetida, si la carpeta está repetida).

**La CLI:** `_nueva` la usa y sigue igual por fuera. Los tests de la CLI no cambian.

### Tarea B2 — La PC publica qué se puede crear (`origenes`)

Solo la PC que publica (`publica` de la `bienvenida`) manda, al conectarse y cuando cambian las emisoras (después de un
rescan), un mensaje nuevo:

```json
{"tipo": "origenes",
 "carpetas": [{"id": "<hex de 16>", "nombre": "Rock", "temas": 123}],
 "voces": [{"alias": "dora", "idioma": "es"}]}
```

**Las carpetas** se arman así:
- **Raíz:** las subcarpetas de primer nivel de `cfg.raiz_musica`, la única raíz por ahora. Sin ocultas.
- **Música:** solo las que tienen música, cortando en el primer archivo.
- **Libres:** solo las que todavía no son la carpeta de ninguna emisora, comparando rutas resueltas.
- **Tope:** como mucho 300, ordenadas por nombre.
- **Id:** `sha256(ruta_resuelta)[:16]`, o un HMAC con un secreto local. **El sitio nunca ve rutas**: solo el nombre de la
  carpeta y el id.
- **Nombres:** los que no se puedan mandar, porque no son UTF-8 válido, se saltean.
- **`temas`:** se puede omitir si contar tarda. Que no cuente una biblioteca enorme en cada rescan; lo de srr5 corta en el
  primero.

**Las voces** salen de `voces_disponibles` (alias e idioma). Si no hay cassette-dj, la lista va vacía.

**Dónde va:** en `puente_sitio.py`, con su docstring de protocolo, que sigue en `PROTOCOLO = 3`. Es un mensaje nuevo que
un sitio viejo ignora.

**Tests.**

### Tarea B3 — La PC ejecuta `crear_emisora`

Es una orden nueva en `PuenteSitio._ejecutar`. El sitio la manda solo a la PC que publica, pero la PC igual lo verifica:
si no publica, la rechaza.

**Campos:**

```json
{"tipo": "crear_emisora", "id": "…", "nombre": "…", "spotify": "<id de playlist>"}
{"tipo": "crear_emisora", "id": "…", "nombre": "…", "carpeta": "<id>", "voz": "<alias>?", "idioma": "es|en?"}
```

**Validación en la PC**, en una función pura con tests, que rechaza con `{"ok": false, "error": "…"}` y un texto fijo, sin
eco del dato:

- **tipos:** cada campo, del tipo exacto que corresponde: `str`, nunca `bool`, `int` ni listas. Campos de más, error. Uno y
  solo uno de `spotify` o `carpeta`.
- **`nombre`:**
  - se recorta y se normaliza en NFC;
  - largo de 1 a 60;
  - sin caracteres de control ni de formato (categorías Unicode `Cc`, `Cf`, `Cs`, `Co`, `Cn`);
  - sin `/` ni `\`, sin empezar con `.` ni `-`;
  - además, lo de `chequear_nombre` (que no exista).
- **`spotify`:** exactamente 22 caracteres base62 (`[0-9A-Za-z]{22}`). La PC arma ella misma `spotify:playlist:<id>`:
  nunca guarda el texto recibido.
- **`carpeta`:** 16 hex en minúscula. Se busca en una lista de carpetas **recalculada en el momento**, no en la que se
  mandó.
  - Si no está, «esa carpeta ya no está disponible».
  - La ruta encontrada se vuelve a resolver (`resolve(strict=True)`) y tiene que cumplir:
    - `ruta.is_relative_to(raiz.resolve())`, para que un symlink que sale de la raíz quede afuera;
    - ser un directorio;
    - tener música.
- **`voz`:** uno de los alias de `voces_disponibles`, o ausente. **`idioma`:** `es` o `en`, o ausente. Lo demás, como en
  `elegir_voz`.
- **Sin logo** en esta entrega: una de Spotify usa la imagen de su playlist, y una de carpeta, el genérico.
- **Tope local:** como mucho 10 creaciones por hora desde el sitio, en memoria, como defensa además del tope del sitio.

**Ejecución:**
- Lo rápido (la validación) se contesta enseguida, dentro de la espera de la orden del sitio: `{"ok": true}` quiere decir
  «aceptada».
- Lo lento (leer la playlist de Spotify con `crear`, el rescan de la radio) corre en un hilo aparte, de a uno por vez.
- **El resultado** se avisa por los dos lados:
  - **en esta PC**, con una notificación de escritorio: «Se creó la emisora X desde la web» o «No se pudo crear X desde la
    web: motivo». Así el dueño se entera aunque no haya sido él;
  - **en la web**, con el aviso del estado (`radio.aviso`, que ya pinta `avisoNuevo`), o con un campo equivalente si el
    aviso no sirve para esto.
- **Log:** sin datos crudos del pedido más allá del nombre ya validado.
- **El rescan:** el que ya usa la API local. Buscá cómo lo hace `api.py` (`/rescan`) y reusalo sin pasar por HTTP.

**Tests adversariales** (parametrizados):
- **nombres:**
  - `../x`, `a/b`, `a\b`, `.oculta`, `-opcion`;
  - `$(reboot)`, `` `id` ``, `;rm -rf ~`, `a\x00b`, `a\nb`;
  - `‮`, `​` y 61 caracteres;
  - `""`, `"   "`, `123` (no str), `true`, `["a"]`;
- **`spotify`:** links enteros, URIs y un id de 21 o 23;
- **`carpeta`:** rutas absolutas (`/etc`) o relativas, ids inexistentes y un symlink dentro de la raíz que apunta afuera
  (en `tmp_path`);
- **campos:** de más y los dos orígenes a la vez.

Cada uno termina en error, sin escribir `estaciones.json` y sin llamar a nada.

### Tarea B4 — El sitio

En `relay/cassette_relay/`:

- **Guardar `origenes`:** en memoria, por receptor. Solo de la PC que publica, como `_publicacion`. Validar la forma:
  - listas con tope: 300 carpetas, 100 voces;
  - `id` de 16 hex;
  - nombres de hasta 200 caracteres;
  - lo que no cumple, se descarta entero con un aviso.
- **`GET /api/origenes`**, de la sesión de la cuenta: `{"carpetas": [...], "voces": [...]}` de su PC que publica, o 503
  con «tu PC que publica no está en línea».
- **`POST /api/emisoras`**, de la sesión:
  - **Cuerpo:**
    - `{"nombre", "spotify": <link o URI o id>}` o `{"nombre", "carpeta": <id>}`;
    - más `voz` e `idioma`, opcionales.
  - **El link:** el sitio extrae el id de playlist con el mismo patrón que la PC, ya sea link, URI o id solo, y manda
    solo el id.
  - **Validación:** valida lo mismo que la PC, en forma y largo.
  - **Tope:** 10 por hora y por cuenta. Cuando se pasa, 429.
  - **Destino:** manda la orden **a la PC que publica** de la cuenta, no al receptor elegido. Si no está en línea, 503.
  - **Respuestas:** la de la orden; 200 quiere decir «creándose».
- **Protocolo:** documentar los dos mensajes en el docstring de `receptores.py`.
- **Tests** en `relay/tests/`: forma, topes, que solo vaya a la que publica, que otra cuenta no pueda, y que sin sesión
  sea 401.

### Tarea B5 — La web

En `relay/web/index.html` (y `social.js` lo puro, con tests):

- **Dónde:** una entrada «Nueva emisora…» en el menú ⋮, solo si hay PC que publica. Abre un panel o modal con:
  - nombre;
  - un selector de origen: «Playlist de Spotify», con una entrada para el link, o «Carpeta de tu música», con un
    `<select>` armado con `GET /api/origenes`;
  - idioma y voz, de la misma lista.
- **Texto de la PC:** todo con `textContent` y `option.text`, **nunca `innerHTML`**.
- **Errores:** si `/api/origenes` da 503, el panel dice que la PC que publica no está en línea y no deja crear: las dos
  opciones necesitan la PC.
- **Al crear:** POST y aviso «Creando X…». El resultado llega por el aviso del estado.
- **Pura** (en `social.js`, con tests): la validación local del nombre, igual a la del sitio, y armar el cuerpo del POST.

### Tarea B6 — Docs

- **`docs/uso.md`:** la web y Wayland crean emisoras, y en la web solo de las carpetas de la raíz de música.
- **`docs/arquitectura.md`:** los dos mensajes nuevos y la sección de seguridad: qué se valida en cada lado y por qué la
  web nunca manda rutas.
- **`docs/prueba-sitio-dev.md`:** un paso para probarlo.

## Al terminar

Las tres suites en verde. Un resumen con los commits, lo decidido fuera del plan y los números.
