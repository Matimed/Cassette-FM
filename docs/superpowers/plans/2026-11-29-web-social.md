# La web social (plan 3 de 4) — plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** que la web del sitio sea el dial social del spec: "Ahora" (quién escucha qué, con un toque para ir ahí), todas
las cadenas con sus emisoras y quién está en cada una, la página de una cadena (`/<usuario>`), sintonizar desde ahí
cualquier emisora en tu receptor, elegir cuál de tus PCs es tu receptor, ver el uso de tráfico del mes y por qué una
emisora no suena; y cerrar lo diferido del plan 2 sobre el tráfico hacia las PCs.

**Architecture:** el sitio cuenta también lo que manda a las PCs por el control, pone un tope en bytes a las respuestas de
`pedir_emisora` y deja de avisar cambios a quien no los necesita; su API suma `?pc=` en `/api/estado`, ETag en
`/api/cadenas`, la página en `/<usuario>` y el `aviso` normalizado del estado. La PC suma al estado de la radio el último
aviso de falla. La web separa la lógica pura (un módulo ES, `relay/web/social.js`, probado con `node --test`) del armado
del DOM en `index.html`, que sigue el diseño visual de hoy.

**Tech Stack:** Python 3.12, aiohttp 3.14.5 (sitio), JavaScript sin dependencias (ES modules), Node 18 (`node --test`),
pytest.

**Spec:** [`docs/superpowers/specs/2026-11-26-plataforma-social-design.md`](../specs/2026-11-26-plataforma-social-design.md)
(§5 la web, §6 presencia, §7 tráfico). Sobre los planes 1 ([plan](2026-11-27-sitio-central-y-publicacion.md)) y 2
([plan](2026-11-29-receptor-emisoras-ajenas.md)). Bean: CASSETTE-FM-ch52 (incluye lo diferido "antes del plan 3").

## Global Constraints

- Rama `cadenas-compartidas`; commits en español, terminados en `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- TDD con RED real (correr los tests nuevos contra el código viejo y pegar la falla). Python con `.venv/bin/pytest -q`
  desde la raíz del worktree (incluye `relay/tests`); JS con `node --test relay/web/tests/`.
- `relay/` no importa nada de `cassette_fm`.
- Una emisora se identifica por (usuario, nombre); en JSON `{"usuario", "emisora"}` (o `{"usuario", "estacion"}` en
  `POST /api/sintonizar`, como ya está).
- **La presencia muestra a los demás, nunca a vos mismo** (la API ya te saca; la web no te agrega).
- **Nadie cambia la emisora de otro**: la web solo manda órdenes al receptor de tu cuenta.
- Si tu PC está apagada o desconectada, la web lo dice y no se puede escuchar ni sintonizar (no hay música sin receptor).
- Tráfico (Render, 5 GB/mes, `_GB = 1_000_000_000`): todo lo que sale cuenta, también los mensajes del control a las
  PCs. La web consulta solo a la vista: cada 3 s la presencia y cada 15 s las cadenas, las dos con `If-None-Match` (un 304
  no trae cuerpo); en segundo plano no consulta nada salvo el `/api/estado` de cada 15 s que ya existe mientras se escucha.
- Uso del mes visible para todos; aviso desde el 80 % (`aviso` del tráfico) y, desde el 95 % (`cortado`), el texto
  **"Se terminó el audio de este mes: la radio sigue sonando en tu PC"**.
- El diseño visual sigue el de la web actual (`relay/web/index.html`: colores, tipografía, botones redondos, el dial de
  logos); el boceto del spec §5 es solo la estructura.
- La calidad por defecto del audio en la web sigue en 96 kbps (decisión del plan: con el uso del mes a la vista, bajar
  la calidad la elige cada uno en el menú).
- Textos al usuario en español rioplatense; errores de la API como `{"error": "…"}`. Tokens nunca en logs, URLs ni errores.

## Review Focus

- **Tu PC desconectada mientras mirás las cadenas**: tocar una emisora no manda nada, dice "tu PC no está conectada" y el
  botón de escuchar queda deshabilitado; al volver la PC, todo se habilita solo (Task 4:
  `test_receptor_desconectado_no_deja_sintonizar` sobre `puedeSintonizar`).
- **Una cadena que no existe o un usuario raro en la ruta** (`/Juan`, `/api2`, `/a`, `/juan/rock`): la página no se rompe;
  `/<usuario>` con forma válida muestra "esa cadena no existe" si no está en `/api/cadenas`; lo demás da 404 del sitio
  (Task 2: `test_pagina_de_cadena_solo_con_usuario_valido`; Task 4: `test_cadena_de_ruta`).
- **La misma emisora con el mismo nombre en dos cadenas** ("Rock" tuyo y "Rock" de Juan): el dial marca la que suena
  según `usuario` + `estacion`, no solo por nombre, y tocar el "Rock" de Juan manda `usuario: "juan"` (Task 4:
  `test_emisoras_del_dial_de_la_cadena_que_suena`, `test_misma_emisora_en_dos_cadenas`).
- **Una PC que falla en bucle** (Soloist sin emparejar: cada emisora "no pudo sonar"): la web muestra el motivo una vez por
  aviso, no repite el mismo aviso en cada consulta y lo deja de mostrar a los 120 s (Task 3:
  `test_aviso_vence_a_los_120_s`; Task 4: `test_aviso_nuevo_solo_una_vez`).
- **Una PC que pide emisoras enormes una y otra vez** (catálogos de 10 000 temas): al pasar el tope de bytes por hora se
  le contesta con error sin mandarle el catálogo, y las demás PCs no se enteran (Task 1:
  `test_tope_de_bytes_de_emisora_por_pc`).

---

### Task 1: El tráfico hacia las PCs en el sitio

**Files:**
- Modify: `relay/cassette_relay/receptores.py`, `relay/cassette_relay/config.py`, `relay/cassette_relay/app.py`
- Test: `relay/tests/test_relay_receptores.py`

**Interfaces:**
- Produces: `Receptores(ajustes, cuentas, cadenas, reloj=time.monotonic, contar: Callable[[int], None] = lambda n: None)`;
  `Ajustes.max_bytes_emisora_hora: int = 30_000_000`.

- [ ] **Step 1: Tests**
  - `test_el_control_cuenta_lo_que_manda`: con `contar` falso que acumula, cada mensaje mandado por `_Control` suma
    `len(json.dumps(m, ensure_ascii=False).encode()) + 6`; en `app.py` el `contar` es `trafico.sumar` (un test de
    `crear_app` que verifica que el uso del mes sube después de una `bienvenida`).
  - `test_tope_de_bytes_de_emisora_por_pc`: con `max_bytes_emisora_hora` chico, respuestas `emisora` ok hasta pasar el tope
    en una ventana deslizante de 3600 s (reloj inyectado); la siguiente se contesta
    `{"tipo":"emisora","id":…,"ok":False,"error":"demasiados pedidos de emisoras: probá en un rato"}` sin catálogo; otra
    PC sigue pudiendo pedir; pasada la hora, se puede de nuevo. Lo que cuenta es el largo del mensaje serializado.
  - `test_no_avisa_agenda_a_la_radio_apagada`: un receptor sintonizado en una ajena con `encendida: False` en su estado no
    recibe `agenda_ajena` ni `emisora` sin id; cuando su estado pasa a `encendida: True`, recibe en ese momento la
    agenda (si su versión cambió desde la servida) y el catálogo (`emisora` sin id, si cambió desde el servido).
    `emisora_quitada` sí le llega apagada.
  - `test_otra_pc_de_la_cuenta_con_su_copia_no_recibe_avisos`: una PC de la misma cuenta del dueño, sintonizada en esa
    emisora sin haberla pedido (`servida` vacía: la toca de su copia local), no recibe `agenda_ajena` ni `emisora`; una
    que sí la pidió (no publica) los recibe.
- [ ] **Step 2: Correr y ver la falla (RED)**
- [ ] **Step 3: Implementar.** `_Control.__init__(ws, desde, contar)` cuenta en `_enviar` después de cada `send_str`
  exitoso. El tope por bytes va junto al tope por cantidad que ya existe (deque por `Receptor`, sobrevive reconexiones).
  "Apagada" = `estado.get("encendida") is False`. Lo pendiente al encender reutiliza `agenda_al_sintonizar` (llamarla
  también cuando `encendida` pasa de no-True a True), extendida para mandar `emisora` sin id si el catálogo de
  `mensaje_emisora` difiere del de `servida`.
- [ ] **Step 4: Suite completa en verde**
- [ ] **Step 5: Commit** — `Sitio: cuenta lo que manda a las PCs, tope en bytes de emisoras y menos avisos de más`

### Task 2: La API del sitio para la web

**Files:**
- Modify: `relay/cassette_relay/api.py`, `relay/cassette_relay/app.py`, `relay/cassette_relay/receptores.py`
- Test: `relay/tests/test_relay_api.py`, `relay/tests/test_relay_receptores.py`

**Interfaces:**
- Produces: `GET /api/estado?pc=<id>` (la de esa PC de la cuenta, en línea o no; 404 "esa PC no es de tu cuenta"; 400 con
  `pc` no numérico); `GET /api/cadenas` con `ETag`/`304` como `/api/presencia`; `GET /{usuario}` → `index.html`;
  `aviso_valido(valor) -> dict | None` en `receptores.py`; el `estado` del receptor guarda `aviso` normalizado.

- [ ] **Step 1: Tests**
  - `test_estado_de_la_pc_elegida`: dos PCs de la cuenta en línea; sin `pc` devuelve la elegida (como hoy); con `?pc=` la
    otra (`receptor.pc` es esa); con una PC de otra cuenta, 404; con `?pc=x`, 400. La lista `receptores` no cambia.
  - `test_cadenas_con_etag`: misma forma que hoy más `ETag` (16 hex del SHA-256 del cuerpo) y `Cache-Control: no-cache`;
    con `If-None-Match` igual, 304 sin cuerpo; cuando alguien empieza a escuchar, el ETag cambia.
  - `test_pagina_de_cadena_solo_con_usuario_valido`: `GET /juan` y `GET /juan-2` → 200 con el `index.html` (y
    `Cache-Control: no-cache`, como `/`), exista o no la cuenta; `GET /Juan`, `/a`, `/api2/x`, `/juan/rock`, y cada nombre
    de `RESERVADOS` que no tenga ya su ruta → 404. Las rutas que ya existen (`/salud`, `/sw.js`, `/web/...`, `/entrar/...`)
    siguen igual.
  - `test_aviso_del_estado_normalizado`: un estado con `aviso: {"id": 4, "emisora": "Rock", "texto": "no pudo sonar",
    "hace": 3}` llega igual a `/api/estado`; con texto de más de 200, emisora de más de 100, `id` o `hace` negativos o no
    enteros/numéricos (o `bool`), o forma rara, queda `aviso: None`.
- [ ] **Step 2: RED**
- [ ] **Step 3: Implementar.** La página de cadena se registra **al final** (después de `/web` y de todas las rutas de la
  API) como `/{usuario}` y valida con la misma regla que `cuentas.usuario_valido` (forma + no reservado). El ETag reusa la
  función de `/api/presencia`.
- [ ] **Step 4: Suite completa en verde**
- [ ] **Step 5: Commit** — `Sitio: estado por PC, ETag de cadenas, página de cada cadena y aviso del receptor`

### Task 3: El último aviso de falla en el estado de la radio (PC)

**Files:**
- Modify: `src/cassette_fm/radio.py`, `src/cassette_fm/lan_server.py`
- Test: `tests/test_radio.py`, `tests/test_lan_server.py`, `tests/test_puente_sitio.py`

**Interfaces:**
- Produces: `Radio.estado()["aviso"]`: `{"id": int, "emisora": str, "texto": str, "hace": int}` (`id` sube de a uno con
  cada aviso nuevo de esta radio; `hace` en segundos, redondeado) o `None`;
  `"aviso"` en `_CAMPOS` de `lan_server.py` (así viaja en `/status`, en `mensaje_estado` y llega al sitio).

- [ ] **Step 1: Tests**
  - `test_falla_deja_un_aviso_en_el_estado`: cuando una emisora falla (`_al_fallar`, las tres ramas: se pasó a otra,
    reiniciando, sin más) y cuando se quita una ajena que sonaba, `estado()["aviso"]` trae la emisora y el mismo texto
    que la notificación de escritorio; la notificación de "tema nuevo" (`_avisar(estacion, pista.titulo)`) **no** deja
    aviso.
  - `test_aviso_vence_a_los_120_s`: con reloj inyectado, a los 119 s sigue; a los 120 s es `None`. Dos fallas seguidas
    dan `id` distintos; consultar el estado dos veces da el mismo `id`.
  - `test_aviso_cambia_el_estado`: dejar un aviso dispara el aviso de cambio de la radio (el puente manda estado nuevo).
  - `test_status_lan_y_mensaje_estado_llevan_el_aviso`.
- [ ] **Step 2: RED**
- [ ] **Step 3: Implementar** con un método privado `_dejar_aviso(emisora, texto)` que llaman las ramas de falla además de
  la notificación (con o sin `avisar` configurado); el reloj es el monotónico que ya usa la radio (inyectable).
- [ ] **Step 4: Suite completa en verde**
- [ ] **Step 5: Commit** — `Radio: el último aviso de falla viaja en el estado`

### Task 4: La lógica de la web, aparte y probada

**Files:**
- Create: `relay/web/social.js` (módulo ES, sin dependencias, sin tocar el DOM), `relay/web/tests/social.test.mjs`,
  `relay/tests/test_relay_web_js.py` (corre `node --test relay/web/tests/`; `pytest.skip` si no hay `node`)

**Interfaces (exportadas por `social.js`):**
- `cadenaDeRuta(pathname: string) -> string | null` — `"/juan"`, `"/juan/"` → `"juan"`; `"/"` y todo lo que no cumpla
  `^[a-z0-9](?:[a-z0-9-]{1,30}[a-z0-9])$` o sea reservado (`api casa admin web entrar asociar salud`) → `null`.
- `filasAhora(presencia, cadenas, propio) -> [{usuario, nombre, emisora, cadena, deMiCadena}]` — una por entrada de
  `presencia.escuchando` (sin la propia, por si acaso), `cadena` = nombre para mostrar de la cadena dueña (de
  `cadenas`), `deMiCadena` = `sintonia.usuario === propio`; ordenadas por `nombre`.
- `rotuloCadena(fila) -> string` — `"(tu cadena)"` o `"(cadena de <cadena>)"`.
- `emisorasDelDial(estado, cadenas, propio) -> {usuario: string, emisoras: [{nombre, icono}]}` — la cadena de lo que
  suena: `estado.receptor.radio.usuario || propio`. La propia: `radio.estaciones` en ese orden (incluye las de carpetas),
  ícono de la entrada propia de `cadenas` por nombre, o `null`. Una ajena: sus emisoras de `cadenas` (vacía si no está).
- `esLaQueSuena(radio, usuario, emisora, propio) -> boolean` — compara `(radio.usuario || propio, radio.estacion)`.
- `puedeSintonizar(estado) -> {ok: boolean, motivo: string | null}` — sin `receptor` o `receptor.en_linea` falso:
  `{ok: false, motivo: "tu PC no está conectada"}`.
- `textoOyentes(oyentes) -> string` — `"🎧 Juan, Caro"` (por `nombre`) o `"—"`.
- `textoTrafico(trafico) -> {texto, nivel}` — `"Audio del mes: 1,2 de 5 GB (24 %)"` (GB = 10^9, una decimal con coma, el
  límite sin decimales si es entero, porcentaje redondeado); `nivel` `"ok" | "aviso" | "cortado"` según `trafico.aviso` y
  `trafico.cortado`; con `cortado`, `texto` = `"Se terminó el audio de este mes: la radio sigue sonando en tu PC"`.
- `avisoNuevo(aviso, ultimoMostrado, pc) -> {texto: string | null, clave: string | null}` — `clave` = `pc + ":" + aviso.id`
  (`null` sin aviso); `texto` = `"<emisora>: <texto>"` solo si `clave` no es `null` y es distinta de `ultimoMostrado`.
  La primera consulta de la página no muestra avisos de más de 30 s (`hace > 30` → `texto: null`, pero devuelve la clave).
- `conPc(ruta, pc) -> string` — agrega `pc=<pc>` con `?` o `&`; con `pc` `null` devuelve `ruta`.

- [ ] **Step 1: Tests en `social.test.mjs`** (`node:test` + `node:assert/strict`), uno por función, con los nombres:
  `test_cadena_de_ruta`, `test_filas_ahora`, `test_rotulo_cadena`, `test_emisoras_del_dial_de_la_cadena_que_suena`,
  `test_misma_emisora_en_dos_cadenas` (el "Rock" propio y el de Juan: `esLaQueSuena` distingue), `test_receptor_desconectado_no_deja_sintonizar`,
  `test_texto_oyentes`, `test_texto_trafico` (1_234_000_000 de 5_000_000_000 → `"Audio del mes: 1,2 de 5 GB (25 %)"`;
  aviso; cortado), `test_aviso_nuevo_solo_una_vez` (mismo `id` consultado otra vez → `texto: null`; otro `id` → texto; aviso
  viejo en la primera consulta → sin texto), `test_con_pc`. Y el wrapper de pytest.
- [ ] **Step 2: RED** (`node --test relay/web/tests/` falla porque no existe el módulo)
- [ ] **Step 3: Implementar `social.js`**
- [ ] **Step 4: Verde** (node y la suite de pytest)
- [ ] **Step 5: Commit** — `Web: la lógica del dial social en un módulo probado`

### Task 5: Las pantallas de la web social

**Files:**
- Modify: `relay/web/index.html` (el `<script>` pasa a `type="module"` e importa `/web/social.js`; HTML y estilos nuevos)
- Modify: `docs/uso.md` (la web), `docs/prueba-sitio-dev.md` (parte F: probar la web social), `relay/README.md` (rutas)
- Test: `relay/tests/test_relay_web_js.py` (suma un chequeo de sintaxis: extraer el `<script type="module">` de
  `index.html` a un archivo temporal `.mjs` y correr `node --check` sobre él)

**Interfaces:**
- Consumes: todo lo de Task 4; `/api/estado?pc=`, `/api/cadenas` y `/api/presencia` con ETag, `POST /api/sintonizar
  {usuario, estacion}` (con `?pc=`), `/api/siguiente`, `/api/anterior`, `/api/escuchar?pc=…&calidad=…`.

Qué tiene que hacer (el implementador arma el DOM siguiendo los patrones de `index.html`: `$()`, `boton()`, firmas para
no repintar sin cambios):

- **Inicio**, debajo de la barra del dial: una sección **"Ahora"** (`filasAhora` + `rotuloCadena`, cada fila con un botón
  "ir ahí" que sintoniza esa emisora en tu receptor) y, debajo, **todas las cadenas** (la tuya primero, como viene de
  `/api/cadenas`), cada una con sus emisoras: logo (o `sinLogo`), nombre y `textoOyentes`; tocar una emisora la sintoniza.
  "Ahora" vacía: "Nadie está escuchando ahora".
- **La página de una cadena** (`cadenaDeRuta(location.pathname)` no nulo): la misma vista, solo esa cadena, con un link
  "← todas las cadenas" a `/`; si no está en `/api/cadenas`: "Esa cadena no existe". Sin sesión, `/juan` muestra la
  pantalla de entrar como `/`.
- **El dial** muestra `emisorasDelDial`: la cadena de lo que suena (rotulada con su nombre cuando no es la tuya);
  arrastrar/elegir una emisora manda `POST /api/sintonizar` con `usuario` de esa cadena; siguiente/anterior como hoy.
  El logo resaltado es `esLaQueSuena`.
- **Tu receptor**: en "Tus PCs", tocar una PC en línea la elige como receptor de este navegador (`localStorage` `"pc"`);
  todas las llamadas pasan por `conPc(…)`; "la que escuchás" marca la elegida; si la guardada desaparece de la cuenta se
  olvida y vuelve a la del sitio.
- **Sin receptor** (`puedeSintonizar` no ok): tocar una emisora o "ir ahí" no manda nada y muestra el motivo con
  `aviso()`; escuchar queda deshabilitado (como hoy con la PC fuera de línea).
- **Tráfico**: en el menú ⋮, una línea con `textoTrafico`; con nivel `"aviso"` o `"cortado"` además una franja visible
  arriba del dial con ese texto.
- **Por qué no suena**: en cada `/api/estado`, `avisoNuevo(radio.aviso, ultimo, receptor.pc)`; si trae texto, `aviso()` con
  él; se guarda la clave.
- **Consultas**: presencia cada 3 s y cadenas cada 15 s, solo con la página visible y sesión, con `If-None-Match` (guardar
  el ETag y el último cuerpo); un 304 no repinta. `/api/estado` sigue como hoy.

- [ ] **Step 1: Test de sintaxis** del script del `index.html` (falla hoy: el script no es módulo ni importa `social.js`)
- [ ] **Step 2: RED**
- [ ] **Step 3: Implementar** el HTML, los estilos y el cableado; docs
- [ ] **Step 4: Verificación**
  - `node --test relay/web/tests/` y `.venv/bin/pytest -q` en verde.
  - Humo en navegador: levantar el sitio en memoria (`cd relay && ../.venv/bin/python -m cassette_relay` con
    `CODIGO_GRUPO=prueba ADMIN_PASSWORD=prueba PORT=8799`, sin `DATABASE_URL`) y abrir `http://127.0.0.1:8799/` y
    `http://127.0.0.1:8799/juan` con `chromium --headless=new --disable-gpu --screenshot=<scratchpad>/web.png
    --window-size=420,900 <url>`: sin sesión tiene que verse la pantalla de entrar en las dos; adjuntar en el reporte las
    rutas de las capturas. (La prueba con sesión y datos reales es la parte F en el sitio de desarrollo.)
- [ ] **Step 5: Commit** — `Web: Ahora, cadenas, página de cada cadena, elegir receptor, tráfico y avisos`
