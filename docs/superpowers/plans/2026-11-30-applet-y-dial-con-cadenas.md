# El applet y el dial con cadenas (plan 4 de 4) — plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** que desde el escritorio se vean las cadenas de todos y se sintonicen sus emisoras sin abrir la web: el menú del
applet muestra una entrada por cadena, con sus emisoras en un submenú. El dial pasa de cadena con ▲ ▼, y las tiras se
deslizan como un rodillo que da toda la vuelta. Sobre cada logo se ve quién más escucha esa emisora. Todo esto funciona
igual en modo remoto, contra la radio de otra PC por la LAN.

**Architecture:** el applet sigue hablando solo con el servicio local, o con el servidor de la LAN en modo remoto. El
plan 2 ya dejó en los dos las rutas `/api/cadenas`, `/api/presencia`, `/api/sintonizar` y `/api/icono/…`, con la forma del
sitio. Este plan hace tres cosas:

- **Servidor de la LAN.** Suma `usuario` a su `/status`.
- **Ayudante del applet.** `lan_receiver.py` aprende a bajar a una caché los logos de las otras cadenas, y sirve tanto en
  modo local como en remoto.
- **Lógica nueva del applet.** Va en `logic.js`, que es pura y se prueba con `node --test`: el menú por cadenas, la cadena
  y la emisora con que abre el dial, el ciclo de cadenas, los rótulos, las teclas, el tiempo de espera de sintonizar y el
  plan remoto.

`applet.js` solo arma los actores de Cinnamon con esa lógica.

**Tech Stack:** Python 3.12 (stdlib), GJS/Cinnamon (St, Clutter, PopupMenu), JavaScript sin dependencias
(`node --test`), pytest.

**Spec:** [`docs/superpowers/specs/2026-11-26-plataforma-social-design.md`](../specs/2026-11-26-plataforma-social-design.md)
(§8). Sobre los planes 2 ([plan](2026-11-29-receptor-emisoras-ajenas.md)) y 3 ([plan](2026-11-29-web-social.md)).
Bean: CASSETTE-FM-ch52 (incluye lo diferido "Plan 4: `/status` de la LAN sin `usuario`").

## Global Constraints

- Rama `cadenas-compartidas`. Commits en español, terminados en `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
  Se agregan rutas explícitas, nunca `git add -A`.
- TDD con RED real: correr los tests nuevos contra el código viejo y pegar la falla.
  - Python: `.venv/bin/pytest -q` desde la raíz del worktree.
  - JS: `node --test applet/tests/`.
  - Sintaxis del applet: `tests/test_applet_estructura.py` (corre `node --check`).
- `logic.js` no usa nada de Cinnamon. Todo texto al usuario y toda decisión que se pueda probar van ahí, y `applet.js`
  solo usa funciones que `logic.js` exporta (lo controla `test_el_applet_solo_usa_funciones_que_logic_exporta`).
- Una emisora se identifica por (usuario, nombre). `POST /api/sintonizar` recibe `{"usuario", "estacion"}`.
  - La cadena propia es **siempre la primera** de `/api/cadenas`.
  - Su `usuario` es el de la cuenta, o `""` si no hay cuenta.
  - En `/estado` y `/status`, `usuario` es el dueño de la emisora ajena que suena; si suena una propia, es `null`.
- **La presencia muestra a los demás, nunca a vos mismo.** La API ya te saca, y el applet no te agrega.
- Sintonizar una emisora ajena tarda: va al sitio y vuelve con el catálogo. El pedido `POST /api/sintonizar` espera hasta
  **20 000 ms**; los demás pedidos siguen con 3000 ms.
- El dial, decisiones del usuario en el spec §8:
  - Se ve una sola tira, del mismo tamaño que hoy.
  - ▲ ▼ cambian de cadena: la tira vieja sale y la nueva entra deslizándose en vertical. ▼ va a la cadena siguiente: la
    nueva entra desde abajo y la vieja sale hacia arriba; ▲ hace lo contrario.
  - Las cadenas dan toda la vuelta en el mismo sentido, sin tope ni rebote.
  - El volumen pasa a **+ −**, y también a **RePág** (sube) y **AvPág** (baja).
  - Se abre en la cadena de lo que suena y sintonizado en eso. El nombre de la cadena se ve junto a la tira.
  - Sobre cada logo, quién más escucha esa emisora.
  - Espacio mutea, el cierre es a los 8 s y hay estática al cambiar: todo eso no cambia.
- El menú del applet muestra cadenas, no emisoras: cada cadena, empezando por la tuya, es un submenú con sus emisoras.
  - Con una sola cadena (sin cuenta o sin sitio), el menú queda como hoy: las emisoras sueltas.
  - "Nueva emisora…" sigue en modo local, al final de la lista.
- No tocar la radio estable (`~/.local/share/cassette-fm/estable`, unidades `cassette-fm`, `cassette-dj`,
  `cassette-soloist`) ni el applet instalado en `~/.local/share/cinnamon/applets/`. La prueba real con el applet es manual
  y la describe la parte G de `docs/prueba-sitio-dev.md` (Task 5).

## Review Focus

- **Una emisora ajena que tarda en responder** (el sitio despertando, o el dueño con muchos temas): el menú y el dial no
  la dan por fallida a los 3 s. Esperan hasta 20 s, y si falla muestran el motivo que dio la API, por ejemplo "esa emisora
  ya no existe". Lo prueban `test("timeoutDe: sintonizar espera 20 s")` en Task 2 y el aviso del error en Task 4.
- **La misma emisora con el mismo nombre en dos cadenas** ("Rock" tuyo y "Rock" de Juan): el ▶ del menú y el dial marcan
  solo la de la cadena que suena, y el dial abre en esa cadena. Lo prueban, en Task 2,
  `test("esLaQueSuena: misma emisora en dos cadenas")` y `test("dialInicial: abre en la cadena ajena que suena")`.
- **Sin cuenta o sin sitio** (solo la cadena propia, con `usuario: ""`), o un servicio viejo sin `/api/cadenas` (404):
  - el menú queda plano, como hoy;
  - el dial arma una sola cadena con las emisoras del estado;
  - ▲ ▼ no hacen nada (no se desliza la misma tira).

  Lo prueban `test("menuCadenas: una sola cadena es plana")` y `test("cadenasODeEstado: sin /api/cadenas usa el estado")`
  en Task 2.
- **Una cadena sin emisoras** (alguien que todavía no publicó nada): el menú la muestra con "(sin emisoras)", y el dial la
  saltea al ciclar, porque no hay nada que centrar. Lo prueban `test("cadenasDelDial: saltea las ajenas vacías")` y
  `test("menuCadenas: cadena vacía")` en Task 2.
- **Modo remoto, la otra PC con un servidor de la LAN anterior a este plan:**
  - `/status` no trae `usuario`, y se toma como emisora propia;
  - `/api/cadenas` da 404, y se usa el estado;
  - nada se rompe.

  Lo prueban `test("estadoRemoto: lleva usuario (null si no viene)")` y el test de `cadenasODeEstado` de la línea anterior,
  en Task 2.

---

### Task 1: `usuario` en el `/status` de la LAN y los logos de las cadenas en `lan_receiver.py`

**Files:**
- Modify: `src/cassette_fm/lan_server.py`. Agrega `status_lan`, y los tres lugares que responden
  `estado_publico(estado, iconos_publicos(...))` pasan a usarla.
- Modify: `applet/cassette-fm@cassette-fm/lan_receiver.py`. Agrega el subcomando `logos`.
- Test: `tests/test_lan_server.py`, `tests/test_lan_receiver.py`

**Interfaces:**
- Produces:
  - `status_lan(estado: dict) -> dict` en `lan_server.py`: `estado_publico(estado, iconos_publicos(estado.get("iconos")
    or {})) | {"usuario": estado.get("usuario")}`. `estado_publico` y `_CAMPOS` **no cambian**, porque los usa también el
    mensaje `estado` del puente al sitio, que ya manda la `sintonia`.
  - `python3 lan_receiver.py logos`, con el entorno `CASSETTE_LAN_URL` (obligatorio, `http://host:puerto`) y
    `CASSETTE_LAN_TOKEN` (opcional; sin él, el pedido va sin `Authorization`, que es lo que pasa contra la API local en
    `127.0.0.1`).
    - Pide `/api/cadenas` y baja los logos de todas las cadenas **menos la primera** (la propia, cuyos logos el applet ya
      tiene por `estado.iconos`).
    - Imprime en stdout un JSON `{"<usuario>/<emisora>": "<ruta local>"}`.
    - Sale con 0, o con 1 y el motivo en stderr si no pudo consultar `/api/cadenas`.
    - La caché es `CASSETTE_LOGOS_CACHE` o `$XDG_CACHE_HOME/cassette-fm/logos-cadenas` (por defecto
      `~/.cache/cassette-fm/logos-cadenas`).
    - El archivo se llama `sha1(usuario + "/" + emisora)[:16] + "-" + versión + extensión`, con la versión sacada del
      `?v=` de la URL del ícono y saneada igual que en `_icons`.
    - Borra las versiones viejas y los logos que ya no se publican, igual que `_icons`.
    - Las emisoras con `icono: null` no entran al mapa.
  - Para el pedido sin token, `_pedir(url, token, ruta)` manda `Authorization` solo si `token` no está vacío. `_icons`,
    que es el único otro que lo llama, sigue exigiendo token por `_credenciales`.

- [ ] **Step 1: Write the failing tests**

  En `tests/test_lan_server.py`, con el fixture `servidor` que ya existe (su radio falsa devuelve `estado()`; agregarle
  `"usuario": None` en la línea 27 y un atributo para cambiarlo):
  - `test_status_lleva_el_usuario_de_la_emisora_ajena`: con el estado `usuario = "juan"`, `GET /status` →
    `cuerpo["usuario"] == "juan"`. Con la propia → `cuerpo["usuario"] is None`.
  - `test_status_trae_solo_los_campos_publicos` (línea 115): el conjunto esperado suma `"usuario"`.
  - `test_station_responde_con_usuario`: la respuesta de `POST /station/<id>` también trae la clave `usuario`.
  - `test_el_estado_al_sitio_no_cambia`: `estado_publico({...})` no tiene `"usuario"`. Así se prueba que el puente sigue
    igual.

  En `tests/test_lan_receiver.py`, con un `http.server` en un hilo (seguir el patrón del fixture `servidor` de ese
  archivo):
  - **`test_logos_baja_los_de_las_otras_cadenas_sin_token`**
    - El servidor responde a `/api/cadenas` con:
      - la cadena 0 `{"usuario": "yo", "emisoras": [{"nombre": "Mia", "icono": "/api/icono/yo/Mia?v=1"}]}`;
      - la cadena 1 `{"usuario": "juan", "emisoras": [{"nombre": "Rock/Pop", "icono": "/api/icono/juan/Rock%2FPop?v=ab"},
        {"nombre": "Sin", "icono": null}]}`.
    - Las rutas `/api/icono/juan/...` devuelven `image/png`.
    - Entorno: `CASSETTE_LAN_URL`, sin `CASSETTE_LAN_TOKEN`, y `CASSETTE_LOGOS_CACHE=tmp_path/"c"`.
    - Se espera:
      - `main(["logos"], env) == 0`;
      - el JSON impreso tiene solo la clave `"juan/Rock/Pop"`, y su archivo existe y termina en `-ab.png`;
      - ningún pedido llevó `Authorization`;
      - no se pidió el logo de `yo`.
  - `test_logos_con_token_lo_manda`: con `CASSETTE_LAN_TOKEN=t`, los pedidos llevan `Authorization: Bearer t`.
  - `test_logos_borra_versiones_y_emisoras_viejas`:
    - una segunda corrida con `?v=cd` deja un solo archivo, el `-cd.png`;
    - una tercera, sin esa emisora, deja la caché vacía.
  - `test_logos_sin_servidor_sale_con_1`: con la URL a un puerto cerrado, sale con 1 y el motivo va a stderr.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_lan_server.py tests/test_lan_receiver.py -q`. Se espera que fallen los
  tests nuevos: no hay clave `usuario` y el subcomando `logos` no existe.

- [ ] **Step 3: Implement** `status_lan` y `logos`, con lo que fija el bloque Interfaces. `_logos(env)` reutiliza
  `_EXTENSIONES`, el saneo de la versión, la escritura atómica (`.tmp` y `os.replace`) y la limpieza de `_icons`. Si sale
  natural, la parte común se extrae a una función.

- [ ] **Step 4: Run** `.venv/bin/pytest tests/test_lan_server.py tests/test_lan_receiver.py tests/test_puente_sitio.py -q`.
  Se espera que pasen todos.

- [ ] **Step 5: Commit**
  ```bash
  git add src/cassette_fm/lan_server.py applet/cassette-fm@cassette-fm/lan_receiver.py tests/test_lan_server.py tests/test_lan_receiver.py
  git commit -m "LAN: el /status dice de quién es la emisora que suena y el receptor baja los logos de las cadenas"
  ```

---

### Task 2: la lógica de las cadenas en `logic.js`

**Files:**
- Modify: `applet/cassette-fm@cassette-fm/logic.js`. Las funciones nuevas van exportadas en `module.exports`.
- Test: `applet/tests/logic.test.js`

**Interfaces:**
- Consumes: la forma de `/api/cadenas`:
  `{cadenas: [{usuario, nombre, emisoras: [{nombre, icono, oyentes: [{usuario, nombre}]}]}]}`.
- Produces (los usan las tasks 3 y 4):
  - `TIMEOUT_MS = 3000`, `TIMEOUT_SINTONIZAR_MS = 20000` y `timeoutDe(ruta: string) -> number`, que vale 20000 para
    `"/api/sintonizar"` y 3000 para todo lo demás.
  - `claveEmisora(usuario, emisora) -> string`: `usuario + "/" + emisora`. Es la clave que usa `lan_receiver.py logos`.
  - `cadenasODeEstado(respuesta: {codigo, datos}, estado) -> cadenas[]`:
    - con `codigo === 200` y `datos.cadenas`, un array no vacío, devuelve `datos.cadenas`;
    - si no, devuelve una sola cadena: `[{usuario: "", nombre: "", emisoras: estado.estaciones.map((n) => ({nombre: n,
      icono: null, oyentes: []}))}]` (con `estado` null, `emisoras: []`).
  - `esLaQueSuena(estado, propio, usuario, emisora) -> bool`: `estado.encendida && estado.estacion === emisora &&
    (estado.usuario || propio) === usuario`. `propio` es `cadenas[0].usuario`.
  - `rotuloCadena(cadena, i) -> string`: `"Tu cadena"` si `i === 0`; si no, `"Cadena de " + cadena.nombre` (o
    `cadena.usuario` si `nombre` está vacío).
  - `rotuloOyentes(oyentes) -> string`: muestra el `nombre` de cada oyente.
    - Sin oyentes: `""`.
    - Uno: `"Juan"`.
    - Dos: `"Juan, Ana"`.
    - Tres o más: `"Juan, Ana +1"` (+N son los que no entran).
  - `menuCadenas(cadenas, estado) -> {plano: bool, cadenas: [{titulo, emisoras: [{texto, usuario, estacion}]}]}`:
    - `plano` vale `cadenas.length <= 1`.
    - El `titulo` es `"▶ "` si en esa cadena está la que suena, o `"    "` si no, más `rotuloCadena`.
    - El `texto` de cada emisora es `"▶ "` o `"    "`, más el nombre, más `"  · " + rotuloOyentes` cuando hay oyentes.
    - Una cadena sin emisoras lleva una sola entrada `{texto: "    (sin emisoras)", usuario: null, estacion: null}`;
      el applet no la conecta a nada.
  - `cadenasDelDial(cadenas) -> cadenas[]`: la propia siempre, y de las demás solo las que tienen emisoras.
  - `pasoCiclico(n, i, paso) -> number`: `((i + paso) % n + n) % n`.
  - `emisoraAlEntrar(cadena, recordada) -> string | null`, en este orden:
    1. `recordada`, si sigue en la cadena;
    2. si no, la primera que tiene oyentes;
    3. si no, la primera;
    4. `null`, si la cadena está vacía.
  - `dialInicial(cadenas, estado) -> {i, emisora}`: la cadena que suena es `estado.usuario || cadenas[0].usuario`.
    - Se busca su índice; si no está, `i = 0`.
    - `emisora` es `estado.estacion` si está en esa cadena; si no, `emisoraAlEntrar(cadenas[i], null)`.
  - `teclaDial(nombre)`:
    - `Up` → `"cadenaAnterior"`, `Down` → `"cadenaSiguiente"`;
    - `plus`, `KP_Add` y `Page_Up` → `"subir"`;
    - `minus`, `KP_Subtract` y `Page_Down` → `"bajar"`;
    - las demás teclas, como hoy.
  - `musicaSonando(estado, propio, usuario, estacion, pistaAntes) -> bool`: **la firma cambia**. Vale
    `esLaQueSuena(...) && !!estado.pista`, con la misma regla de `pistaAntes` que hoy.
  - `planRemoto(ruta, cuerpo, estado, receptor)` suma dos casos:
    - `"/api/cadenas"` → `{destino: "servidor", metodo: "GET", ruta: "/api/cadenas"}`.
    - `"/api/sintonizar"`:
      - Con `cuerpo.estacion` string y `cuerpo.usuario` string o ausente, da `{destino: "servidor", metodo: "POST",
        ruta: "/api/sintonizar", cuerpo: {usuario, estacion}}`.
      - Si nadie escucha, suma `despues: ["on"]` (la misma regla que `pedirEmisora`).
      - Si el cuerpo no cumple eso, `{destino: "ninguno"}`.
  - `estadoRemoto(...)` suma `usuario: d.usuario || null` al estado que arma con un `/status` 200.
  - `firmaLogos(cadenas) -> string`: el JSON de `[usuario, nombre, icono]` de las emisoras con ícono de las cadenas
    `1..n`. El applet vuelve a correr `lan_receiver.py logos` solo cuando cambia.
  - `rutaLogo(cadenas, i, emisora, iconosPropios, bajados, generico) -> string`: con `i === 0`, `iconosPropios[emisora]`;
    si no, `bajados[claveEmisora(cadenas[i].usuario, emisora)]`. Si no hay ninguno, `generico`.

- [ ] **Step 1: Write the failing tests** en `applet/tests/logic.test.js`. Usar estos datos de prueba:
  ```js
  const CADENAS = [
    { usuario: "yo", nombre: "Yo", emisoras: [{ nombre: "Rock", icono: "/api/icono/yo/Rock?v=1", oyentes: [] },
                                               { nombre: "Jazz", icono: null, oyentes: [] }] },
    { usuario: "juan", nombre: "Juan", emisoras: [{ nombre: "Rock", icono: null, oyentes: [{ usuario: "ana", nombre: "Ana" }] },
                                                   { nombre: "Cumbia", icono: "/api/icono/juan/Cumbia?v=z", oyentes: [] }] },
    { usuario: "eva", nombre: "Eva", emisoras: [] },
  ];
  ```
  Tests y aserciones:
  - **`timeoutDe`**
    - `test("timeoutDe: sintonizar espera 20 s")`: `timeoutDe("/api/sintonizar") === 20000` y
      `timeoutDe("/estado") === 3000`.
  - **`esLaQueSuena`**
    - `test("esLaQueSuena: misma emisora en dos cadenas")`:
      - Con `{encendida: true, estacion: "Rock", usuario: "juan"}` y propio `"yo"`: `("juan", "Rock")` es true y
        `("yo", "Rock")` es false.
      - Con `usuario: null`: es al revés.
      - Con `encendida: false`: siempre false.
  - **`rotuloOyentes` y `rotuloCadena`**
    - `test("rotuloOyentes")`: `[]` da `""`; uno da `"Ana"`; dos dan `"Ana, Juan"`; cuatro dan `"Ana, Juan +2"`.
    - `test("rotuloCadena")`: `(CADENAS[0], 0)` da `"Tu cadena"` y `(CADENAS[1], 1)` da `"Cadena de Juan"`.
  - **`menuCadenas`**
    - `test("menuCadenas: marca la que suena solo en su cadena y muestra oyentes")`, con lo que suena `{encendida: true,
      estacion: "Rock", usuario: "juan"}`:
      - el `titulo` de la cadena 1 es `"▶ Cadena de Juan"`, y el de la 0 es `"    Tu cadena"`;
      - el texto del Rock de Juan es `"▶ Rock  · Ana"`;
      - el del Rock propio es `"    Rock"`;
      - el `usuario`/`estacion` del Rock de Juan es `"juan"`/`"Rock"`.
    - `test("menuCadenas: cadena vacía")`: la cadena 2 tiene una sola entrada, `"    (sin emisoras)"` y `estacion: null`.
    - `test("menuCadenas: una sola cadena es plana")`: `menuCadenas([CADENAS[0]], estado).plano === true`.
  - **`cadenasODeEstado`**
    - `test("cadenasODeEstado: sin /api/cadenas usa el estado")`:
      - `({codigo: 404, datos: {error: "x"}}, {estaciones: ["A", "B"]})` da una sola cadena con `usuario: ""` y las
        emisoras A y B;
      - `({codigo: 200, datos: {cadenas: CADENAS}}, …)` da `CADENAS`;
      - `({codigo: 0, datos: null}, null)` da una sola cadena con `emisoras: []`.
  - **`cadenasDelDial` y `pasoCiclico`**
    - `test("cadenasDelDial: saltea las ajenas vacías")`: quedan `["yo", "juan"]`; una cadena propia vacía no se saltea.
    - `test("pasoCiclico: da toda la vuelta")`: `(3, 2, +1) === 0`, `(3, 0, -1) === 2` y `(1, 0, +1) === 0`.
  - **`emisoraAlEntrar` y `dialInicial`**
    - `test("emisoraAlEntrar")`:
      - `(CADENAS[1], "Cumbia")` da `"Cumbia"`;
      - `(CADENAS[1], "Nada")` da `"Rock"`, que tiene oyentes;
      - `(CADENAS[0], null)` da `"Rock"`;
      - `(CADENAS[2], null)` da `null`.
    - `test("dialInicial: abre en la cadena ajena que suena")`:
      - `{encendida: true, estacion: "Cumbia", usuario: "juan"}` da `{i: 1, emisora: "Cumbia"}`;
      - con `usuario: null, estacion: "Jazz"` da `{i: 0, emisora: "Jazz"}`;
      - con `usuario: "nadie"` da `{i: 0, emisora: "Rock"}`.
  - **`teclaDial`**
    - `test("teclaDial: ▲ ▼ cadena, + − y RePág/AvPág volumen")`: además, `Left` y `Right` no cambian, y `space` sigue
      siendo `"alternar"`. Hay que actualizar el test `teclaDial` existente (líneas 210-216), porque `Up` y `Down` cambian.
  - **`musicaSonando`**
    - `test("musicaSonando: compara también la cadena")`: con `{encendida: true, estacion: "Rock", usuario: "juan",
      pista: "x"}`:
      - `(e, "yo", "juan", "Rock", null)` es true;
      - `(e, "yo", "yo", "Rock", null)` es false;
      - con `pistaAntes` igual a `"x"`, es false.

      Además, se adaptan los tests existentes de `musicaSonando` a la firma nueva.
  - **`planRemoto` y `estadoRemoto`**
    - `test("planRemoto: cadenas y sintonizar de otra cadena")`:
      - `"/api/cadenas"` da `{destino: "servidor", metodo: "GET", ruta: "/api/cadenas"}`;
      - `"/api/sintonizar"` con `{usuario: "juan", estacion: "Rock"}` y oyentes 1 da el plan POST con ese `cuerpo` y sin
        `despues`;
      - con `oyentes: 0` y receptor sin escuchar, `despues` es `["on"]`;
      - `{usuario: 3, estacion: "Rock"}` da `{destino: "ninguno"}`.
    - `test("estadoRemoto: lleva usuario (null si no viene)")`.
  - **`firmaLogos` y `rutaLogo`**
    - `test("firmaLogos y rutaLogo")`:
      - `firmaLogos(CADENAS)` incluye `"Cumbia"` y no incluye `"/api/icono/yo/Rock?v=1"`;
      - `rutaLogo(CADENAS, 1, "Cumbia", {}, {"juan/Cumbia": "/c/x.png"}, "g")` da `"/c/x.png"`;
      - `rutaLogo(CADENAS, 0, "Rock", {Rock: "/p/r.png"}, {}, "g")` da `"/p/r.png"`;
      - sin datos, da `"g"`.

- [ ] **Step 2: Run** `node --test applet/tests/`. Se espera que fallen los tests nuevos: las funciones no están
  exportadas, y `teclaDial("Up")` todavía da `"subir"`.

- [ ] **Step 3: Implement** cada función con la firma del bloque Interfaces, en una sección nueva de `logic.js`
  ("// --- Cadenas: el menú y el dial ---"). Hay que cambiar `_TECLAS_DIAL`, `musicaSonando`, `planRemoto` y
  `estadoRemoto`.

- [ ] **Step 4: Run** `node --test applet/tests/`. Se espera que pasen todos.

- [ ] **Step 5: Commit**
  ```bash
  git add applet/cassette-fm@cassette-fm/logic.js applet/tests/logic.test.js
  git commit -m "Applet: lógica de las cadenas para el menú y el dial"
  ```

---

### Task 3: el menú por cadenas, los logos y el sintonizar lento en `applet.js`

**Files:**
- Modify: `applet/cassette-fm@cassette-fm/applet.js` (la clase `CassetteApplet`)
- Test: `tests/test_applet_estructura.py`

**Interfaces:**
- Consumes (de Task 2): `timeoutDe`, `cadenasODeEstado`, `menuCadenas`, `firmaLogos`, `planRemoto`. De Task 1:
  `lan_receiver.py logos`.
- Produces (los usa Task 4):
  - `this._cadenas`: un array, el último resultado de `cadenasODeEstado`.
  - `this._logosBajados`: `{clave: ruta}`.
  - `_pedirCadenas(callback(cadenas))`: `GET /api/cadenas` por `_pedir`, más `cadenasODeEstado` con `this.estado`. Guarda
    `this._cadenas`, dispara `_actualizarLogos` y reconstruye el menú.
  - `_actualizarLogos(cadenas, alListo?)`: corre `lan_receiver.py logos` solo si cambió `firmaLogos`.
    - En modo local, con `CASSETTE_LAN_URL=http://127.0.0.1:<puerto>` y sin token.
    - En remoto, con `server_url` y `server_token`.
    - Si falla, no reintenta antes de `ICONOS_REINTENTO_MS`.
    - Al terminar, guarda `this._logosBajados` y llama a `alListo`.
  - `_sintonizarEn(usuario, estacion, callback?)`: `POST /api/sintonizar {usuario, estacion}`. Si sale bien, `_aplicar`.
    Si falla, `Main.notify("cassette-fm", r.datos && r.datos.error || "cassette-fm no responde")`. En los dos casos
    llama al callback con `r`.

- [ ] **Step 1: Write the failing tests** en `tests/test_applet_estructura.py`, siguiendo el estilo de los que ya hay (leen
  `applet.js` como texto):
  - `test_el_pedido_http_usa_el_timeout_de_la_logica`: `"timeoutDe("` aparece en `applet.js`, y `TIMEOUT_MS` ya no está
    definido ahí.
  - `test_el_menu_arma_submenus_por_cadena`: aparecen `PopupSubMenuMenuItem`, `menuCadenas(` y `"/api/sintonizar"`.
  - `test_el_menu_pide_las_cadenas_al_abrirse`: aparecen `"open-state-changed"` y `_pedirCadenas(`.
  - `test_los_logos_de_las_cadenas_los_baja_el_receptor`: aparece `"logos"` en una llamada a `_correr…` y
    `CASSETTE_LAN_URL`.
  - `test_el_remoto_manda_el_cuerpo_y_devuelve_las_cadenas_crudas`: en `_pedirRemoto` aparece `plan.cuerpo`, y la rama
    de `"/api/cadenas"` no pasa por `responder`. La forma de chequearlo la elige el implementador: por ejemplo, una regex
    sobre el cuerpo de la función.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_applet_estructura.py -q`. Se espera que fallen los tests nuevos.

- [ ] **Step 3: Implement**
  - **El pedido HTTP:** `_pedirHttp` toma el vencimiento de `AppletDir.logic.timeoutDe(ruta)`, y la constante
    `TIMEOUT_MS` sale de `applet.js`.
  - **`_pedirRemoto`:**
    - El `pedir` interno recibe un cuerpo, y se manda `plan.cuerpo`.
    - Para `plan.ruta === "/api/cadenas"`, se devuelve `callback(r)` tal cual llega, sin `responder`.
    - `"/api/sintonizar"` sigue el mismo camino que `/station/`: el 404 vuelve a pedir el estado, y si hay `despues`,
      prende el receptor.
    - El 404 de `/api/sintonizar` trae `{error}`. Hay que llamar al callback con la respuesta del 404 y **después**
      refrescar el estado, así `_sintonizarEn` puede avisar el motivo.
  - **El menú:**
    - `_reconstruirMenu` arma con `menuCadenas(this._cadenas || cadenasODeEstado({codigo: 0}, estado), estado)`.
      - Si es `plano`, hace `PopupMenuItem` sueltos, como hoy.
      - Si no, un `PopupMenu.PopupSubMenuMenuItem(titulo)` por cadena, con un `PopupMenuItem` por emisora en su `.menu`.
      - Las entradas con `estacion` conectan `activate` a `_sintonizarEn(usuario, estacion)`.
      - "Nueva emisora…" queda al final si `!this.is_remote`.
    - La firma del menú suma `JSON.stringify(this._cadenas)` y `estado.usuario`.
    - En el constructor, `this._applet_context_menu.connect("open-state-changed", (m, abierto) => { if (abierto)
      this._pedirCadenas(); })` y un `_pedirCadenas()` inicial.
    - `_alCambiarRemoto` limpia `_cadenas`, `_logosBajados` y la firma de los logos.

- [ ] **Step 4: Run**
  - `.venv/bin/pytest tests/test_applet_estructura.py -q && node --test applet/tests/`. Se espera que pase todo.
  - `node --check applet/cassette-fm@cassette-fm/applet.js`.

- [ ] **Step 5: Commit**
  ```bash
  git add applet/cassette-fm@cassette-fm/applet.js tests/test_applet_estructura.py
  git commit -m "Applet: el menú muestra cadenas con sus emisoras y espera lo que tarda una emisora ajena"
  ```

---

### Task 4: el dial con cadenas (rodillo, nombre de la cadena y oyentes)

**Files:**
- Modify: `applet/cassette-fm@cassette-fm/applet.js` (la clase `Dial`, `_nombreDeTecla`, las constantes `DIAL_*` y
  `_musicaSonando` de `CassetteApplet`)
- Test: `tests/test_applet_estructura.py`

**Interfaces:**
- Consumes: de Task 2, `cadenasDelDial`, `dialInicial`, `pasoCiclico`, `emisoraAlEntrar`, `rotuloCadena`,
  `rotuloOyentes`, `filaDial`, `rutaLogo`, `teclaDial`, `musicaSonando`, `esLaQueSuena` y `crearCola`. De Task 3,
  `_pedirCadenas`, `_sintonizarEn`, `_actualizarLogos` y `_logosBajados`.
- Produces: `CassetteApplet._musicaSonando(propio, usuario, estacion, pistaAntes, callback)`. La firma cambia, y en modo
  local llama a `logic.musicaSonando` con los parámetros nuevos.

- [ ] **Step 1: Write the failing tests** en `tests/test_applet_estructura.py`:
  - `test_el_dial_cambia_de_cadena_con_las_flechas_verticales`: aparecen `"cadenaSiguiente"`, `"cadenaAnterior"`,
    `pasoCiclico(` y `dialInicial(`.
  - `test_el_dial_entiende_mas_menos_y_repag_avpag`: `_nombreDeTecla` mapea `KEY_plus`, `KEY_minus`, `KEY_KP_Add`,
    `KEY_KP_Subtract`, `KEY_Page_Up` y `KEY_Page_Down`.
  - `test_el_dial_muestra_cadena_y_oyentes`: aparecen `rotuloCadena(` y `rotuloOyentes(`.
  - `test_el_dial_sintoniza_con_usuario`: la cola de emisora llama a `"/api/sintonizar"`, y `"/sintonizar"` ya no aparece
    en la clase `Dial`.
  - `test_el_dial_no_usa_keyval_name`, que ya existe: sigue pasando.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_applet_estructura.py -q`. Se espera que fallen los tests nuevos.

- [ ] **Step 3: Implement**, con estas decisiones:
  - **Datos al abrir:**
    - Tras el `GET /estado` (y el `/encender` si hace falta), se llama a `applet._pedirCadenas`, y con
      `cadenasDelDial(...)` se arma `this._cadenas`.
    - `dialInicial` da la cadena y la emisora con que abre.
    - `this._recordadas` es un `Map(usuario → emisora)`, con la elegida en cada cadena durante esta apertura.
  - **Una fila por cadena:**
    - Es un `St.Widget` con el ancho de la fila de hoy y alto `DIAL_GRANDE + DIAL_OYENTES_ALTO`; la nueva constante
      `DIAL_OYENTES_ALTO` vale 22.
    - Cada emisora tiene su logo (`rutaLogo`), y arriba del logo un `St.Label` chico con `rotuloOyentes(e.oyentes)`.
      - El label va centrado sobre el logo, con `font-size: 0.9em` y color `rgba(255,255,255,0.85)`.
      - Está vacío si no hay oyentes.
      - Se mueve con su logo.
    - Las filas se crean al entrar a cada cadena y se guardan en un `Map(i → fila)`.
    - `_ubicar` trabaja sobre la fila actual, con `filaDial(nombres, actual, DIAL_LADO)`.
  - **El rodillo:**
    - Un contenedor fijo (`clip_to_allocation: true`, con el `_difuminado()` de hoy) muestra una sola fila.
    - `_cambiarCadena(paso)`:
      - Con `this._cadenas.length < 2`, no hace nada.
      - Si no, toma `j = pasoCiclico(n, i, paso)` y `emisora = emisoraAlEntrar(cadenas[j], recordadas.get(usuario))`.
      - La fila nueva empieza en `y = paso * alto` y la vieja termina en `y = -paso * alto`. Las dos usan `ease`, con la
        nueva constante `DIAL_RODILLO_MS = 220` y `EASE_OUT_QUAD`, y la vieja se oculta al terminar.
      - Al final, `_elegir(emisora)`.
    - Si llega otra ▲ ▼ antes de que termine, se hace `remove_all_transitions` y se encadena desde donde está. Nunca deben
      quedar dos filas visibles quietas.
  - **Los textos:**
    - Arriba del nombre de la emisora va un `St.Label` con `rotuloCadena(cadena, i)`, con
      `font-size: 1.05em; color: rgba(255,255,255,0.7)`.
    - El nombre de la emisora y el volumen quedan como hoy.
  - **Sintonizar:**
    - La cola de emisora recibe `{usuario, estacion}` y llama a `applet._sintonizarEn`.
    - `_alResponder` con un código distinto de 200 muestra en `_nombre` el error de la respuesta, o "no pude
      sintonizarla", durante `DIAL_AVISO_MS`. No cierra el dial: vuelve a contar `DIAL_CIERRE_MS` y deja de sintonizar.
    - `_elegir` compara `(usuario, nombre)` con lo que suena usando `esLaQueSuena`.
    - `_vigilarMusica` le pasa `propio = this._cadenas[0].usuario` y el usuario de la cadena actual a
      `applet._musicaSonando`.
  - **Teclas:**
    - `_alTecla` manda `cadenaAnterior` a `_cambiarCadena(-1)` y `cadenaSiguiente` a `_cambiarCadena(+1)`.
    - La rueda del mouse sigue moviendo la emisora.
  - **Los logos:**
    - Si `applet._actualizarLogos` termina con el dial abierto, se cambia el `gicon` de los logos que estaban en el
      genérico.

- [ ] **Step 4: Run**
  - `.venv/bin/pytest tests/test_applet_estructura.py -q && node --test applet/tests/ && node --check
    applet/cassette-fm@cassette-fm/applet.js`. Se espera que pase todo.
  - Después, `.venv/bin/pytest -q`, que no debe tener fallas nuevas. Fallas conocidas que pueden aparecer por momentos:
    `test_dj_de_punta_a_punta`, `test_servir_retoma_la_emisora_tras_un_reinicio_por_falla`,
    `test_empuje_mas_viejo_que_la_respuesta_no_se_aplica` y `test_el_hilo_arranca_y_se_detiene_sin_dejar_hilos`.

- [ ] **Step 5: Commit**
  ```bash
  git add applet/cassette-fm@cassette-fm/applet.js tests/test_applet_estructura.py
  git commit -m "Dial: una tira por cadena que rueda en vertical, con el nombre de la cadena y quién más escucha"
  ```

---

### Task 5: documentación y prueba manual

**Files:**
- Modify:
  - `docs/uso.md`: el menú por cadenas, las teclas nuevas del dial y el modo remoto con cadenas.
  - `docs/arquitectura.md`: `lan_receiver.py logos` y `usuario` en `/status`.
  - `docs/prueba-sitio-dev.md`: la parte G nueva.

- [ ] **Step 1:** en `docs/uso.md`, en la sección del applet y el dial:
  - las teclas: ◀ ▶ emisora, ▲ ▼ cadena, + − o RePág/AvPág volumen, Espacio mutea;
  - el menú por cadenas;
  - quién más escucha, sobre los logos;
  - con una sola cadena, todo queda como antes.

  En `docs/arquitectura.md`: el subcomando `logos` (la caché `~/.cache/cassette-fm/logos-cadenas`) y `usuario` en el
  `/status` de la LAN.
- [ ] **Step 2:** en `docs/prueba-sitio-dev.md`, la parte "G. El applet y el dial con cadenas", que se hace con la
  segunda cuenta:
  1. Copia de seguridad del applet instalado: `cp -a ~/.local/share/cinnamon/applets/cassette-fm@cassette-fm
     ~/cassette-applet-estable.bak`.
  2. Copiar `applet/cassette-fm@cassette-fm/` de la rama encima del instalado y recargar el applet: en Configuración
     del sistema → Applets, quitarlo y volverlo a agregar, o reiniciar Cinnamon con Alt+F2 y `r`.
     - Sin la segunda cuenta ya se puede probar lo de la cadena propia: las teclas, + − y el menú plano.
     - Lo de las otras cadenas necesita la segunda cuenta.
  3. Poner el puerto `7711` en los ajustes del applet.
  4. Probar:
     - el menú con las dos cadenas;
     - sintonizar la emisora de la otra cuenta;
     - el dial con ▲ ▼ (dar la vuelta);
     - + −;
     - ver a la otra cuenta sobre el logo.
  5. Volver atrás: restaurar la copia, puerto `7710`, y recargar.
- [ ] **Step 3: Commit**
  ```bash
  git add docs/uso.md docs/arquitectura.md docs/prueba-sitio-dev.md
  git commit -m "Docs: el applet y el dial con cadenas, y su prueba con la instancia de desarrollo"
  ```
