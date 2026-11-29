# El receptor: emisoras ajenas y presencia (plan 2 de 4) — plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** que cada PC pueda sintonizar cualquier emisora de cualquier cadena con su propia cuenta de Spotify y en el mismo
segundo que su dueño, que el sitio sepa y reparta quién escucha qué, y que la API local, la CLI y el servidor LAN
ofrezcan cadenas, presencia y emisoras ajenas con la misma forma que el sitio.

**Architecture:** el sitio suma al protocolo 2 los mensajes para pedir una emisora ajena (catálogo y agenda), avisar sus
cambios a quien la tiene sintonizada y repartir el directorio de cadenas y la presencia; y a su API web, `/api/cadenas`,
`/api/presencia` y `/api/sintonizar` con usuario. En la PC, un módulo nuevo (`ajenas.py`) arma la `Estacion` ajena con
lo que da el sitio y se la pasa a la `Radio`, que la toca con el mismo reproductor de Spotify sin DJ y sin guardar nada de
ella en `Estado`; el reproductor trata los salteos de las emisoras compartidas como locales y transitorios. La API local y
el servidor LAN arman la misma vista de cadenas con un módulo común (`vista_cadenas.py`).

**Tech Stack:** Python 3.12, aiohttp 3.14.5 (sitio), websockets (cliente síncrono de la PC), pytest.

**Spec:** [`docs/superpowers/specs/2026-11-26-plataforma-social-design.md`](../specs/2026-11-26-plataforma-social-design.md)
(§3 estado del receptor, §4, §6 y §8 salvo el dial y el applet; de §5, solo la API que la web va a usar en el plan 3).
Sobre lo hecho en el plan 1 ([plan](2026-11-27-sitio-central-y-publicacion.md), [registro](2026-11-27-sitio-central-y-publicacion-registro.md)).
Bean: CASSETTE-FM-ch52.

**Los cuatro planes:** 1) sitio central y publicación (hecho, probado en real el 29/11); 2) este; 3) la web social (Ahora,
cadenas, elegir receptor, uso de tráfico, mostrar por qué una emisora no suena); 4) applet y dial con cadenas. Al
terminar este plan: desde la web (con la API, todavía sin pantallas nuevas), la CLI o la LAN se sintoniza la emisora de
otro, suena en tu PC con tu cuenta y en el mismo segundo que la de él, y el sitio y tu PC saben quién escucha qué.

## Global Constraints

- Rama `cadenas-compartidas`; commits en español, terminados en `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- TDD con RED real: cada tarea corre sus tests nuevos contra el código viejo y pega la falla antes de implementar (Ruling 12
  del plan 1). Tests con `.venv/bin/pytest`; el relay con `relay/tests`.
- `relay/` no importa nada de `cassette_fm` (las constantes y la forma de los mensajes se duplican).
- **Una emisora se identifica por (usuario, nombre)**. En JSON: `{"usuario": "<usuario>", "emisora": "<nombre>"}`. En
  texto (CLI): `usuario/emisora`, partido en la **primera** `/` (los usuarios no tienen `/`). La semilla de la agenda
  sigue siendo el nombre de la emisora.
- **Emisoras ajenas sin voces del DJ** y sin planificador: el DJ solo trabaja emisoras propias.
- **Pedidos en una emisora ajena: solo para vos.** Corren la agenda de esa emisora en la memoria de tu receptor; no se
  publican, no se guardan en `Estado` y se pierden al volver a sintonizarla.
- **Salteos por temas que Soloist no logra cargar**, en emisoras publicadas (las propias de una PC que publica) y ajenas:
  **locales y transitorios** — no corren la agenda compartida, y en el próximo corte de la agenda compartida el receptor
  se reengancha con ella. En emisoras de carpetas y de Spotify no publicadas, el comportamiento de hoy.
- **Escuchando** = el receptor está sintonizado en una emisora **publicada** y tiene al menos un oyente (`oyentes > 0` en
  su estado, o un oyente de la web en el sitio). Una cuenta figura **una vez**, con la emisora de su receptor que tenga
  oyentes. **Nunca te mostrás a vos mismo**: la API del sitio y la local sacan la cuenta de quien pregunta.
- **Nadie cambia la emisora de otro**: el sitio solo le manda órdenes a los receptores de la cuenta de la sesión.
- En la presencia, cada entrada es `{"usuario", "nombre", "sintonia": {"usuario", "emisora"}}`: quién escucha (su
  usuario y nombre para mostrar) y qué emisora, con la misma forma que la `sintonia` del estado del receptor.
- Objetivo de sincronía: **dos receptores de la misma emisora suenan dentro de 1–2 s**.
- Tráfico (Render, 5 GB/mes): lo que el sitio manda a las PCs también cuenta. El directorio y la presencia se reparten
  **a lo sumo una vez por segundo** y solo si cambiaron; los cambios de agenda, solo a los receptores sintonizados en esa
  emisora; el catálogo, solo cuando se pide o cuando cambió.
- Las emisoras propias suenan **igual que hoy** (sintonía, DJ, volumen, sueño): ninguna tarea cambia su comportamiento
  salvo los salteos de las publicadas (arriba).
- Tokens nunca en logs, URLs ni errores. Errores al usuario en español, como `{"error": "…"}`.

## Review Focus

- **El dueño borra o renombra la emisora que alguien está escuchando** (o borra su cuenta): la radio de ese oyente se
  apaga con un aviso claro ("la emisora … ya no está en la cadena de …"), sin seguir tocando una emisora fantasma ni
  romperse (Task 2: `test_emisora_quitada_a_los_sintonizados`; Task 6: `test_emisora_quitada_apaga_la_radio`).
- **El dueño con la PC apagada**: su emisora se sigue sintonizando con lo último publicado, y los pedidos que estaban en
  curso se pliegan solos (Task 2: `test_pedir_emisora_con_el_dueno_desconectado`; Task 5:
  `test_ajena_con_pedido_vencido_lo_pliega`).
- **El mismo nombre en tu cadena y en otra** ("mi Rock" y "el Rock de Juan"): un pedido en la ajena no toca tu agenda,
  tu DJ no habla encima de la ajena y volver a tu Rock suena tu agenda (Task 5: `test_rock_ajeno_no_toca_mi_rock`).
- **Se corta la conexión con el sitio mientras suena una ajena**: sigue sonando con lo último que llegó; sintonizar otra
  ajena falla en el acto con "no hay conexión con el sitio central" y las propias andan igual (Task 6:
  `test_sin_sitio_la_ajena_sigue_y_otra_falla`).
- **Una PC con errores o malintencionada** manda `pedir_emisora` sin parar, con campos raros o un estado con una
  `sintonia` que no existe: se contesta con error o se ignora, con tope por minuto, sin afectar a las demás PCs (Task 2:
  `test_pedir_emisora_invalida_o_de_mas`, `test_sintonia_inexistente_no_reparte_nada`).

---

### Task 1: Directorio y presencia en el sitio

**Files:**
- Create: `relay/cassette_relay/presencia.py`
- Test: `relay/tests/test_relay_presencia.py`

**Interfaces:**
- Consumes: `Cuentas.todas()`, `Cuentas.por_usuario(usuario)`, `Cadenas.emisoras_de(cuenta_id)` (con
  `EmisoraGuardada.icono = (versión, tipo, bytes) | None`), `Receptores.de_cuenta(cuenta_id)`, `Receptor.en_linea`,
  `Receptor.estado`, `Receptor.oyentes.hay_alguno()`.
- Produces:
  - `version(contenido) -> str`: SHA-256 del JSON canónico (igual que `publicacion.version` de la PC).
  - `directorio(cuentas: Cuentas, cadenas: Cadenas) -> list[dict]`:
    `[{"usuario", "nombre", "emisoras": [{"nombre", "icono": <versión del logo> | None}]}]`, todas las cuentas
    ordenadas por `usuario`, las emisoras en el orden de la cadena (una cuenta sin cadena va con `"emisoras": []`).
  - `sintonia_de(receptor: Receptor) -> tuple[str, str] | None`: la `sintonia` del último estado si es
    `{"usuario": str, "emisora": str}` con cada texto de 1 a 100 caracteres; si no, None.
  - `escuchando(cuentas: Cuentas, cadenas: Cadenas, receptores: Receptores) -> list[dict]`:
    `[{"usuario", "nombre", "sintonia": {"usuario", "emisora"}}]` (quién escucha y qué) ordenado por `usuario`; una entrada por cuenta, con el
    primero de sus receptores en línea (mismo orden que `Receptores.elegido`) que tenga oyentes (web o `oyentes > 0` en
    su estado) y una `sintonia` que exista en la cadena guardada de su dueño.

- [ ] **Step 1: Write the failing tests** — `test_directorio_todas_las_cuentas_en_orden` (dos cuentas, la de "zeta"
  primero creada: sale "ana" antes; emisoras en el orden publicado; `icono` es la versión o None);
  `test_escuchando_solo_con_oyentes` (receptor con `sintonia` válida y `oyentes: 0` no figura; con `oyentes: 1`, sí);
  `test_escuchando_por_oyente_de_la_web` (`oyentes: 0` pero un oyente agregado en el sitio: figura);
  `test_escuchando_emisora_inexistente_no_figura` (`sintonia` a una emisora que no está en la cadena del dueño, o a un
  usuario que no existe); `test_escuchando_una_vez_por_cuenta` (dos receptores de la misma cuenta con oyentes en
  emisoras distintas: sale el del orden de `elegido`); `test_sintonia_de_rechaza_formas_raras` (`None`, lista,
  textos vacíos, de 101 caracteres, números); `test_version_estable` (mismo contenido con otro orden de claves → misma
  versión).
- [ ] **Step 2: Run** `.venv/bin/pytest relay/tests/test_relay_presencia.py -v` → FAIL (no existe el módulo).
- [ ] **Step 3: Implement** `relay/cassette_relay/presencia.py` con las funciones de arriba (sin estado propio: lee de los
  otros servicios).
- [ ] **Step 4: Run** los tests del paso 1 y `.venv/bin/pytest relay/tests -q` → PASS.
- [ ] **Step 5: Commit** — `git commit -m "Sitio: directorio de cadenas y presencia calculados de los receptores"`.

### Task 2: El protocolo de las emisoras ajenas en el sitio

**Files:**
- Modify: `relay/cassette_relay/receptores.py`, `relay/cassette_relay/cadenas.py`, `relay/cassette_relay/config.py`,
  `relay/cassette_relay/app.py`
- Test: `relay/tests/test_relay_receptores.py`, `relay/tests/test_relay_cadenas.py`

**Interfaces:**
- Consumes: Task 1 (`directorio`, `escuchando`, `version`, `sintonia_de`).
- Produces (mensajes nuevos del protocolo 2; el `id` es un texto de 1 a 40 caracteres):
  - PC → sitio `estado` suma `"sintonia": {"usuario", "emisora"} | null` y `"desfase_reloj": float | null` (hora del
    sitio − hora de la PC). Se aceptan solo números finitos con `|x| < 86400`.
  - PC → sitio `{"tipo": "pedir_emisora", "id", "usuario", "emisora"}` → sitio → PC
    `{"tipo": "emisora", "id", "ok": true, "usuario", "emisora", "catalogo": {"dj", "temas"},
    "agenda": {"version", "corrimiento", "pedidos"} | null, "desfase_dueno": float | null}` o
    `{"tipo": "emisora", "id", "ok": false, "error": "esa emisora no existe" | "demasiados pedidos: probá en un minuto"}`.
    `desfase_dueno`: el `desfase_reloj` del último estado de algún receptor del dueño (el que publica primero), o null.
    Tope: **30 `pedir_emisora` por minuto por PC**; los de más se contestan con el error de "demasiados pedidos".
  - Sitio → PC, sin `id`, a cada receptor en línea cuya `sintonia` sea esa emisora (salvo la PC que la publicó):
    `{"tipo": "agenda_ajena", "usuario", "emisora", "agenda"}` cuando el dueño publica una agenda nueva;
    `{"tipo": "emisora", "usuario", "emisora", "ok": true, "catalogo", "agenda", "desfase_dueno"}` cuando una cadena nueva
    le cambia el catálogo; `{"tipo": "emisora_quitada", "usuario", "emisora"}` cuando ya no está en la cadena o se borró
    la cuenta.
  - Sitio → cada PC en línea: `{"tipo": "directorio", "version", "cadenas": <directorio()>}` y
    `{"tipo": "presencia", "version", "escuchando": <escuchando()>}` (con la cuenta propia: la PC la saca). Los dos van
    después de la `bienvenida` y, desde entonces, a lo sumo uno de cada tipo por `Ajustes.entre_difusiones` (1,0 s), solo
    si su versión cambió desde lo último que se le mandó a esa PC.
  - La orden `sintonizar` lleva siempre `"usuario"`: `{"tipo": "sintonizar", "id", "usuario", "estacion"}`.
  - `Receptores.marcar_cambio() -> None` (programa la próxima difusión); `Receptores.desfase_de(cuenta_id) -> float | None`.
  - `Cadenas.escuchar_cambios(funcion: Callable[[int, str, str | None], None])`: se llama con `(cuenta_id, "agenda",
    nombre)` tras guardar una agenda, `(cuenta_id, "cadena", None)` tras guardar una cadena, `(cuenta_id, "icono",
    nombre)` tras guardar un logo y `(cuenta_id, "olvidada", None)` en `olvidar`. `Cadenas.catalogo_de(cuenta_id,
    nombre) -> dict | None` y `Cadenas.agenda_de(cuenta_id, nombre) -> dict | None` (con su `version`).
  - `Ajustes` suma `entre_difusiones: float = 1.0` y `max_pedidos_emisora: int = 30` (no se leen del entorno).

- [ ] **Step 1: Write the failing tests** (con el `RelayFalso`/clientes de prueba que ya usa `test_relay_receptores.py`):
  `test_pedir_emisora_devuelve_catalogo_y_agenda`; `test_pedir_emisora_con_el_dueno_desconectado` (el dueño publicó y
  se fue: igual se contesta, con `desfase_dueno` del último estado); `test_pedir_emisora_inexistente`;
  `test_pedir_emisora_invalida_o_de_mas` (sin id, usuario no texto, emisora de 101 caracteres: se ignora con aviso; el
  pedido 31 del minuto: error de "demasiados pedidos"; al minuto siguiente vuelve a andar con un reloj falso);
  `test_agenda_nueva_a_los_sintonizados` (B con `sintonia` a la emisora de A recibe `agenda_ajena`; C sintonizado en otra
  no; la PC de A que la publicó no); `test_cadena_nueva_cambia_el_catalogo` (solo si el catálogo de esa emisora cambió);
  `test_emisora_quitada_a_los_sintonizados` (republicada sin esa emisora, y al borrar la cuenta);
  `test_sintonia_inexistente_no_reparte_nada`; `test_directorio_y_presencia_tras_la_bienvenida`;
  `test_difusion_a_lo_sumo_una_por_segundo` (tres cambios de estado seguidos → un solo `presencia`, con
  `entre_difusiones` chico en el test); `test_sin_cambios_no_se_repite` (otro estado igual no manda otra presencia);
  `test_orden_sintonizar_lleva_usuario`; `test_estado_desfase_invalido_se_ignora`. En `test_relay_cadenas.py`:
  `test_escuchar_cambios_avisa_cada_escritura` y `test_catalogo_y_agenda_de`.
- [ ] **Step 2: Run** `.venv/bin/pytest relay/tests/test_relay_receptores.py relay/tests/test_relay_cadenas.py -v` → FAIL.
- [ ] **Step 3: Implement.** En `Receptor`: atender `pedir_emisora` con el tope por minuto (una ventana de 60 s con el
  `reloj` inyectado); llamar a `marcar_cambio` cuando llega un estado con otra `sintonia`, otros `oyentes` u otro
  `desfase_reloj`, cuando cambia la demanda de calidades (es cuando aparece o se va el primer oyente de la web), al
  saludar y al desconectarse. En `Receptores`: la difusión con una sola tarea pendiente a la vez (guardada con
  `_seguir`), y el reparto de `agenda_ajena`/`emisora`/`emisora_quitada` desde `Cadenas.escuchar_cambios` (el reparto
  por catálogo compara el `catalogo` guardado antes y después; pasa como mucho una vez cada 10 s por cuenta, por el tope
  de cadenas). `crear_app` conecta `cadenas.escuchar_cambios` con `receptores` y llama a `marcar_cambio` al olvidar una
  cuenta.
- [ ] **Step 4: Run** los tests del paso 1 y `.venv/bin/pytest relay/tests -q` → PASS.
- [ ] **Step 5: Commit** — `git commit -m "Sitio: pedir emisoras ajenas, avisar sus cambios y repartir directorio y presencia"`.

### Task 3: La API web de cadenas, presencia y sintonía ajena

**Files:**
- Modify: `relay/cassette_relay/api.py`
- Test: `relay/tests/test_relay_api.py`

**Interfaces:**
- Consumes: Task 1 (`directorio`, `escuchando`), Task 2 (orden `sintonizar` con `usuario`).
- Produces (la forma que copian la API local y la LAN en las Tasks 7 y 8):
  - `GET /api/cadenas` → `{"cadenas": [{"usuario", "nombre", "emisoras": [{"nombre", "icono", "oyentes":
    [{"usuario", "nombre"}]}]}]}`: la cadena de la sesión primero y después las demás por `usuario`; `icono` es
    `"/api/icono/<usuario>/<emisora>?v=<versión>"` (ambos con `urllib.parse.quote(…, safe='')`) o null; `oyentes` sin la
    cuenta de la sesión.
  - `GET /api/presencia` → `{"escuchando": [...]}` sin la cuenta de la sesión, con `ETag: "<16 primeros hex del
    SHA-256 del cuerpo>"` y `Cache-Control: no-cache`; con `If-None-Match` igual, `304` sin cuerpo.
  - `POST /api/sintonizar {"usuario"?: str, "estacion": str}`: sin `usuario`, la cadena propia; usuario que no existe →
    404 `"ese usuario no existe"`; emisora que no está en esa cadena → 404 `"esa emisora no existe"`; si no, la orden al
    receptor elegido (o al de `?pc=`), como hoy.
  - `GET /api/icono/<usuario>/<emisora>` acepta también `Authorization: Bearer <token de PC>` (sin cookie): la PC baja
    los logos de las cadenas ajenas.

- [ ] **Step 1: Write the failing tests** — `test_cadenas_propia_primero_y_sin_mi_presencia`;
  `test_cadenas_icono_con_version_y_nombres_codificados` (emisora con `/` y `?`); `test_presencia_sin_la_propia`;
  `test_presencia_etag_y_304`; `test_presencia_cambia_el_etag`; `test_sintonizar_ajena_manda_la_orden_con_usuario`;
  `test_sintonizar_sin_usuario_es_la_propia`; `test_sintonizar_usuario_o_emisora_inexistente`;
  `test_icono_con_token_de_pc`; `test_cadenas_y_presencia_piden_sesion` (401 sin cookie; un token de PC no sirve para
  `/api/cadenas`).
- [ ] **Step 2: Run** `.venv/bin/pytest relay/tests/test_relay_api.py -v` → FAIL.
- [ ] **Step 3: Implement** las rutas en `Api.rutas`; en el middleware, para `GET /api/icono/` sin sesión, probar el
  token de PC (`Cuentas.pc_de_token`) y poner su cuenta en `request[CUENTA]`.
- [ ] **Step 4: Run** los tests del paso 1 y `.venv/bin/pytest relay/tests -q` → PASS.
- [ ] **Step 5: Commit** — `git commit -m "Sitio: API de cadenas, presencia y sintonizar emisoras de otras cadenas"`.

### Task 4: El reproductor de Spotify con emisoras compartidas

**Files:**
- Modify: `src/cassette_fm/reproductor_spotify.py`, `src/cassette_fm/reproductores.py`
- Test: `tests/test_reproductor_spotify.py`, `tests/test_reproductores.py`

**Interfaces:**
- Produces:
  - `ReproductorSpotify.sintonizar(estacion: Estacion, compartida: bool = False, ajuste_reloj: float = 0.0) -> None` y
    `Reproductores.sintonizar(estacion, compartida=False, ajuste_reloj=0.0)` (al de mpv no le pasa nada de eso).
    `ajuste_reloj` se suma al reloj **en todo** lo que el reproductor mide con él mientras dure esa sintonía (agenda,
    pedidos, salteos, esperas): la emisora suena según la hora del dueño.
  - `ReproductorSpotify.reacomodar(estacion: Estacion) -> None` y `Reproductores.reacomodar(estacion)`: la emisora
    compartida que suena cambió de agenda o de catálogo (llega del sitio). Toma la nueva; si lo que tiene que sonar ahora
    según ella es el tema que suena y su desfase está dentro de `tolerancia_resync_segundos`, no corta; si no,
    re-sintoniza (`_resintonizar`). Con otra emisora sonando, no hace nada.
  - Salteo en una sintonía `compartida` (el caso de `_saltear_hasta`): **no** llama a `al_cambiar_agenda`; corre la
    agenda solo en la copia local y programa el **reenganche** para el próximo corte de la agenda compartida (el fin del
    tema salteado según ella: `next(transiciones(compartida, ahora))[1]`), con el `temporizador` inyectado. Al
    reengancharse, si sigue la misma sintonía, vuelve a la agenda compartida y re-sintoniza (con un `_log.info`). Un
    `reacomodar` antes del reenganche lo cancela (la agenda nueva ya es la compartida). Sin `compartida`, igual que hoy.

- [ ] **Step 1: Write the failing tests** — `test_ajuste_reloj_corre_la_agenda` (con `ajuste_reloj=30`, la lista que
  se manda es la de `secuencia(estacion, reloj() + 30)`); `test_salteo_compartido_no_corre_la_agenda` (no hay
  `al_cambiar_agenda`; lo que suena se acepta, sin re-sintonizar en bucle); `test_salteo_compartido_se_reengancha_en_el_corte`
  (el temporizador falso se programó para el fin del tema salteado; al dispararlo, el play nuevo sale con la agenda
  compartida); `test_reenganche_de_otra_sintonia_no_hace_nada`; `test_salteo_no_compartido_igual_que_hoy` (el test de
  hoy de `_saltear_hasta`, que sigue avisando `al_cambiar_agenda`); `test_reacomodar_sin_cortar_si_el_tema_sigue`
  (cambia el corrimiento de un tema que todavía no empezó: no hay play nuevo); `test_reacomodar_resintoniza_si_cambia_el_tema`
  (un pedido nuevo del dueño en curso); `test_reacomodar_cancela_el_reenganche`; `test_reacomodar_otra_emisora_no_hace_nada`.
  En `test_reproductores.py`: `test_sintonizar_pasa_compartida_y_ajuste` y `test_reacomodar_solo_con_spotify_activo`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_reproductor_spotify.py tests/test_reproductores.py -v` → FAIL.
- [ ] **Step 3: Implement.** Un `_ahora()` (`self._reloj() + self._ajuste`) en lugar de `self._reloj()` en todo el
  reproductor; la sintonía guarda `compartida`, `ajuste` y la copia de la agenda compartida, y `_resintonizar` y
  `actualizar` los conservan.
- [ ] **Step 4: Run** los tests del paso 1 y `.venv/bin/pytest tests -q` → PASS.
- [ ] **Step 5: Commit** — `git commit -m "Reproductor: emisoras compartidas con salteos locales, reloj del dueño y reacomodo"`.

### Task 5: La radio con emisoras ajenas

**Files:**
- Modify: `src/cassette_fm/radio.py`, `src/cassette_fm/locutor.py`
- Test: `tests/test_radio.py`, `tests/test_locutor.py`

**Interfaces:**
- Consumes: Task 4 (`Reproductores.sintonizar(…, compartida, ajuste_reloj)`, `reacomodar`).
- Produces:
  - `Radio.sintonizar_ajena(usuario: str, estacion: Estacion, ajuste_reloj: float = 0.0, oir_aca: bool = True) -> None`:
    como `sintonizar` (monitor, volumen, oyentes, `ultima_sintonia`, avisos), pero **no** toca `Estado.estacion` ni
    `Estado.agendas`, no llama a `planificador.al_sintonizar` (llama a `planificador.al_apagar()`) y al locutor le pasa
    `al_sintonizar(None)`. La sintoniza con `compartida=True` y el ajuste. Pliega los pedidos vencidos con la hora del
    dueño (`reloj() + ajuste_reloj`).
  - `Radio.actualizar_ajena(usuario: str, estacion: Estacion) -> None`: si es la ajena sintonizada o recordada (mismo
    usuario y nombre), la reemplaza; si suena, `reproductor.reacomodar(estacion plegada)`. Si no, nada.
  - `Radio.quitar_ajena(usuario: str, nombre: str) -> None`: si es esa, la olvida y, si sonaba, apaga la radio con el
    aviso `"la emisora ya no está en la cadena de <usuario>"`.
  - `Radio.sintonia() -> tuple[str | None, str] | None`: `(None, nombre)` propia, `(usuario, nombre)` ajena (sintonizada o
    recordada), None si nunca hubo. `Radio.estado()` suma `"usuario": <usuario> | None` y, con una ajena, `"estacion"`
    es su nombre y `"fuente"` es `"spotify"`.
  - Atributos que conecta el servicio: `Radio.publicada: Callable[[str], bool]` (por defecto, siempre False: las propias
    de Spotify publicadas se sintonizan con `compartida=True`) y `Radio.rotar_ajena: Callable[[int, bool], None] | None`
    (`siguiente`/`anterior` con una ajena sintonizada lo llaman con `+1`/`-1` y `oir_aca`; sin él, rotan las propias).
  - `Locutor.al_sintonizar(None)`: no queda ninguna emisora sintonizada (no habla nada hasta la próxima).
  - Reglas: un pedido que el reproductor avisa en una ajena (`al_cambiar_agenda`) solo actualiza la ajena en memoria; un
    tema que empieza en una ajena no llama a `dj.pista_iniciada`; una ajena que falla (`al_fallar`) apaga la radio con el
    aviso (sin probar otra ni reiniciar el servicio); el rescan no la toca; `encender` y `despertar_para_red` retoman la
    ajena recordada; sintonizar una propia la olvida. Nada de la ajena sobrevive a un reinicio del servicio.

- [ ] **Step 1: Write the failing tests** — `test_sintonizar_ajena_suena_compartida_con_ajuste`;
  `test_rock_ajeno_no_toca_mi_rock` (propia y ajena llamadas "Rock": un pedido en la ajena no cambia
  `Estado.agendas["Rock"]` ni lo que se guarda; el locutor recibió `al_sintonizar(None)`; volver a la propia la sintoniza
  con su agenda); `test_ajena_con_pedido_vencido_lo_pliega`; `test_actualizar_ajena_reacomoda_si_suena`;
  `test_actualizar_otra_ajena_no_hace_nada`; `test_quitar_ajena_apaga_con_aviso`; `test_ajena_que_falla_apaga_sin_probar_otra`;
  `test_siguiente_en_ajena_llama_a_rotar_ajena`; `test_despertar_para_red_retoma_la_ajena`; `test_estado_con_ajena`
  (`usuario`, `estacion`, `fuente`); `test_propia_publicada_suena_compartida` (`publicada` devuelve True para ella);
  `test_rescan_no_toca_la_ajena`. En `test_locutor.py`: `test_al_sintonizar_none_no_habla`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_radio.py tests/test_locutor.py -v` → FAIL.
- [ ] **Step 3: Implement** con un `_sintonizar` común que reciba la emisora y, si es ajena, su usuario y ajuste (la
  ajena vive en `self._ajena: tuple[str, Estacion, float] | None`).
- [ ] **Step 4: Run** los tests del paso 1 y `.venv/bin/pytest tests -q` → PASS.
- [ ] **Step 5: Commit** — `git commit -m "Radio: sintonizar emisoras de otras cadenas sin DJ ni tocar las propias"`.

### Task 6: Las emisoras ajenas en la PC: `ajenas.py` y el puente

**Files:**
- Create: `src/cassette_fm/ajenas.py`
- Modify: `src/cassette_fm/puente_sitio.py`, `src/cassette_fm/servicio.py`
- Test: `tests/test_ajenas.py`, `tests/test_puente_sitio.py`, `tests/test_servicio.py`

**Interfaces:**
- Consumes: Task 2 (mensajes), Task 5 (`Radio.sintonizar_ajena`, `actualizar_ajena`, `quitar_ajena`, `publicada`,
  `rotar_ajena`, `sintonia`).
- Produces:
  - `ajenas.estacion_de(nombre: str, catalogo: dict, agenda: dict | None) -> Estacion` (fuente `"spotify"`, una `Pista`
    por tema con `ruta=None`, `fuente="spotify"` y los campos del tema; corrimiento y pedidos de la agenda). `ValueError`
    si no hay temas.
  - `class SinSitio(Exception)` ("no hay conexión con el sitio central") y `class EmisoraAjenaInexistente(Exception)`.
  - `class Ajenas(radio, pedir: Callable[[str, str], dict], propio: Callable[[], str | None], desfase:
    Callable[[], float | None])`:
    - `al_mensaje(mensaje: dict) -> None`: guarda `directorio` y `presencia`; con `agenda_ajena` o `emisora` sin `id`,
      arma la emisora y llama a `radio.actualizar_ajena`; con `emisora_quitada`, `radio.quitar_ajena`. Lo de otra emisora
      que la sintonizada o recordada se ignora.
    - `directorio() -> list[dict] | None`, `presencia() -> list[dict] | None` (lo último que mandó el sitio).
    - `sintonizar(usuario: str | None, nombre: str, oir_aca: bool = True) -> None`: con `usuario` None, o el propio y
      la emisora está en la radio, `radio.sintonizar(nombre, oir_aca)`; si no (otra cadena, o la propia desde una PC de
      la cuenta que no publica: §2 del diseño), `pedir` → `estacion_de` → `radio.sintonizar_ajena(usuario, estacion,
      ajuste_reloj=(desfase() or 0) − (desfase_dueno or 0), oir_aca)`. Un `ok: false` → `EmisoraAjenaInexistente` con
      el error del sitio.
    - `rotar(paso: int, oir_aca: bool) -> None`: la emisora siguiente o anterior de la cadena de la ajena sintonizada,
      según el directorio, dando la vuelta.
  - `PuenteSitio.pedir_emisora(usuario: str, nombre: str, timeout: float = 10.0) -> dict`: manda `pedir_emisora` con un
    id nuevo por el control y espera su `emisora`; `SinSitio` si no hay control o no contesta a tiempo. Se puede llamar
    desde cualquier hilo menos el del control.
  - `PuenteSitio.al_mensaje: Callable[[dict], None] | None`: le pasa `directorio`, `presencia`, `agenda_ajena`,
    `emisora` sin id y `emisora_quitada`.
  - `PuenteSitio.ajenas: Ajenas | None`: la orden `sintonizar` con un `usuario` que no es el propio va a
    `ajenas.sintonizar(usuario, estacion, oir_aca=False)` (`EmisoraAjenaInexistente` → `"esa emisora no existe"`;
    `SinSitio` → `"no hay conexión con el sitio central"`).
  - `PuenteSitio.publica_emisora(nombre: str) -> bool`: esta PC publica y `nombre` está en la última cadena que se
    publicó.
  - `mensaje_estado(estado: dict, seq: int, propio: str | None = None, desfase: float | None = None) -> dict` suma
    `"sintonia"` (`{"usuario": estado["usuario"] or propio, "emisora": estado["estacion"]}` si hay emisora y usuario; si
    no, null) y `"desfase_reloj"`.
  - El desfase de reloj se mide con la ida y vuelta: `hora − (antes_del_hola + al_llegar_la_bienvenida) / 2`, con
    `time.time()`.
  - `servicio.iniciar_sitio` crea `Ajenas`, conecta `puente.al_mensaje`, `puente.ajenas`, `radio.publicada =
    puente.publica_emisora` y `radio.rotar_ajena = ajenas.rotar`, y devuelve `(cerrar, info, ajenas)`.

- [ ] **Step 1: Write the failing tests** — en `test_ajenas.py`: `test_estacion_de_arma_las_pistas`,
  `test_estacion_de_sin_temas`, `test_sintonizar_ajena_con_ajuste_de_reloj` (desfase propio 2, del dueño −1 → ajuste
  3), `test_sintonizar_propia_va_a_la_radio`, `test_propia_desde_una_pc_que_no_publica_va_al_sitio`, `test_sintonizar_inexistente`, `test_sin_sitio_la_ajena_sigue_y_otra_falla`
  (`pedir` levanta `SinSitio`: la excepción sale y la radio no cambió), `test_agenda_ajena_actualiza_la_sintonizada`,
  `test_agenda_de_otra_se_ignora`, `test_emisora_quitada_apaga_la_radio`, `test_rotar_da_la_vuelta_en_la_cadena`. En
  `test_puente_sitio.py` (con su `RelayFalso`): `test_pedir_emisora_ida_y_vuelta`, `test_pedir_emisora_sin_control`,
  `test_pedir_emisora_sin_respuesta_a_tiempo`, `test_estado_lleva_sintonia_y_desfase`,
  `test_desfase_con_ida_y_vuelta`, `test_orden_sintonizar_ajena`, `test_orden_sintonizar_ajena_inexistente`,
  `test_mensajes_al_mensaje`, `test_publica_emisora`. En `test_servicio.py`: `test_iniciar_sitio_conecta_ajenas`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_ajenas.py tests/test_puente_sitio.py tests/test_servicio.py -v` → FAIL.
- [ ] **Step 3: Implement.** Las respuestas `emisora` con `id` se entregan a quien espera con un `threading.Event` por id
  (bajo el `_lock` del puente); un id que nadie espera se ignora.
- [ ] **Step 4: Run** los tests del paso 1 y `.venv/bin/pytest tests -q` → PASS.
- [ ] **Step 5: Commit** — `git commit -m "PC: sintonizar emisoras de otras cadenas desde el sitio, con su agenda al día"`.

### Task 7: La API local y la CLI con la forma del sitio

**Files:**
- Create: `src/cassette_fm/vista_cadenas.py`
- Modify: `src/cassette_fm/api.py`, `src/cassette_fm/ajenas.py`, `src/cassette_fm/puente_sitio.py`,
  `src/cassette_fm/servicio.py`, `src/cassette_fm/cli.py`
- Test: `tests/test_vista_cadenas.py`, `tests/test_api.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: Task 3 (la forma), Task 6 (`Ajenas`).
- Produces:
  - `vista_cadenas.cadenas(radio, ajenas: Ajenas | None, propio: str | None) -> dict`: la forma de `GET /api/cadenas`
    del sitio. La cadena propia primero, con **todas** las emisoras de la radio (también las de carpetas: son de esta
    PC) y `usuario` = el propio (o `""` sin cuenta), `nombre` del directorio (o el usuario); después las del directorio
    menos la propia. `oyentes` de la presencia, sin la cuenta propia. `icono`: `"/api/icono/<usuario>/<emisora>?v=<versión>"`
    (de la propia, con `version_logo` del archivo; de las ajenas, la del directorio) o null.
  - `vista_cadenas.presencia(ajenas, propio) -> dict`: `{"escuchando": [...]}` sin la cuenta propia.
  - `vista_cadenas.etag(cuerpo: dict) -> str`: igual que el del sitio.
  - `class IconosAjenos(carpeta: Path, bajar: Callable[[str, str, str], tuple[str, bytes] | None])` en `ajenas.py`:
    `ruta(usuario, nombre, version) -> Path | None`, con caché en `rutas.cache / "iconos-ajenos"` (nombre del archivo:
    SHA-256 de `usuario/nombre` + `-<versión>` + extensión del tipo); baja una sola vez por versión.
  - `PuenteSitio.bajar_icono(usuario: str, nombre: str, version: str) -> tuple[str, bytes] | None`: `GET
    /api/icono/<u>/<e>?v=` con el token de la PC, sin seguir redirecciones (`_abrir_sin_redireccion`), máximo 4 MiB.
  - API local (`crear_servidor(…, ajenas=None, propio=None, iconos_ajenos=None)`): `GET /api/cadenas`, `GET
    /api/presencia` (con `ETag` y 304), `POST /api/sintonizar {"usuario"?, "estacion"}` (responde el `estado` como
    `/sintonizar`; `SinSitio` → 503 `"no hay conexión con el sitio central"`; inexistente → 404) y `GET
    /api/icono/<usuario>/<emisora>` (la propia, del archivo; la ajena, de `IconosAjenos`). Las rutas de hoy no cambian.
  - CLI: `cassette tune <texto>`: si `texto` tiene `/` y lo que va antes es el `usuario` de una cadena ajena de `GET
    /api/cadenas`, sintoniza esa (`POST /api/sintonizar`); si no, la propia como hoy. `cassette cadenas`: cada cadena
    con sus emisoras, un `▶` en la que suena y quién más la escucha (`🎧 Caro, Juan`).

- [ ] **Step 1: Write the failing tests** — `test_vista_propia_primero_con_carpetas`, `test_vista_sin_cuenta`,
  `test_vista_sin_mi_presencia`, `test_vista_icono_propio_y_ajeno`; en `test_api.py`: `test_api_cadenas_y_presencia`,
  `test_api_presencia_304`, `test_api_sintonizar_ajena`, `test_api_sintonizar_sin_sitio_503`,
  `test_api_icono_ajeno_con_cache` (`bajar` se llama una vez para dos pedidos); en `test_cli.py`:
  `test_tune_usuario_barra_emisora`, `test_tune_con_barra_propia` (una emisora propia "AC/DC" sigue andando),
  `test_cadenas_lista_y_presencia`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_vista_cadenas.py tests/test_api.py tests/test_cli.py -v` → FAIL.
- [ ] **Step 3: Implement**; el servicio le pasa a `crear_servidor` lo que devuelve `iniciar_sitio` y el usuario de la
  cuenta.
- [ ] **Step 4: Run** los tests del paso 1 y `.venv/bin/pytest tests -q` → PASS.
- [ ] **Step 5: Commit** — `git commit -m "API local y CLI: cadenas, presencia y emisoras ajenas con la forma del sitio"`.

### Task 8: El servidor LAN con cadenas

**Files:**
- Modify: `src/cassette_fm/lan_server.py`, `src/cassette_fm/servicio.py`
- Test: `tests/test_lan_server.py`

**Interfaces:**
- Consumes: Task 7 (`vista_cadenas`, `IconosAjenos`), Task 6 (`Ajenas`).
- Produces: `crear_servidor_lan(radio, difusor, token, host, puerto, ajenas=None, propio=None, iconos_ajenos=None)`
  suma, con la misma clave de oyente: `GET /api/cadenas`, `GET /api/presencia` (con ETag y 304), `POST /api/sintonizar`
  (con `oir_aca=False`, como `/station/`) y `GET /api/icono/<usuario>/<emisora>`. En las de cadenas, los íconos son
  rutas de este servidor (`/api/icono/…`), nunca rutas de archivos de la PC. Lo de hoy (`/status`, `/station/`,
  `/stream`, `/icon/`) no cambia.

- [ ] **Step 1: Write the failing tests** — `test_lan_cadenas_con_clave` (401 sin clave), `test_lan_presencia_304`,
  `test_lan_sintonizar_ajena_sin_tocar_el_monitor`, `test_lan_icono_ajeno`, `test_lan_sin_cuenta_solo_la_propia`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_lan_server.py -v` → FAIL.
- [ ] **Step 3: Implement**; `iniciar_lan` recibe `ajenas`, `propio` e `iconos_ajenos` del servicio (el sitio arranca
  antes que la LAN: reordenar en `servir` si hace falta, sin cambiar qué arranca).
- [ ] **Step 4: Run** los tests del paso 1 y `.venv/bin/pytest tests -q` → PASS.
- [ ] **Step 5: Commit** — `git commit -m "LAN: cadenas, presencia y emisoras ajenas para el applet remoto"`.

### Task 9: Punta a punta y documentación

**Files:**
- Create: `relay/tests/test_relay_ajenas_punta_a_punta.py`
- Modify: `docs/arquitectura.md`, `docs/uso.md`, `relay/README.md`, `docs/prueba-sitio-dev.md`

**Interfaces:**
- Consumes: todo lo anterior. Los tests contra el relay real siguen el patrón de `relay/tests/test_relay_puente_sitio.py`
  (relay con almacén en memoria y `PuenteSitio` de verdad; `relay/tests` puede importar `cassette_fm`).

- [ ] **Step 1: Write the tests** — `test_b_escucha_la_emisora_de_a` (A publica "Rock"; con la sesión de B, `POST
  /api/sintonizar {"usuario": "a", "estacion": "Rock"}` → la radio de B recibe `sintonizar_ajena` con los temas de A);
  `test_cambio_de_agenda_de_a_llega_a_b` (A publica una agenda nueva → B recibe `actualizar_ajena` en menos de 2 s);
  `test_presencia_de_b_la_ve_a_no_b` (el estado de B con oyentes → `/api/presencia` de A lo lista y el de B no; la PC de A
  recibe `presencia` con B); `test_a_borra_rock_y_b_se_apaga`; `test_b_no_puede_cambiarle_la_emisora_a_a` (no hay
  ninguna ruta que mande órdenes a un receptor de otra cuenta: `?pc=<id de A>` con la sesión de B → 404).
- [ ] **Step 2: Run** `.venv/bin/pytest relay/tests/test_relay_ajenas_punta_a_punta.py -v`; lo que falle es un hueco
  entre tareas: arreglarlo en el módulo que corresponda, con su test unitario.
- [ ] **Step 3: Documentar**: en `arquitectura.md`, los mensajes nuevos del protocolo 2 y cómo suena una emisora ajena
  (reloj del dueño, salteos locales, sin DJ); en `uso.md`, `cassette tune usuario/emisora` y `cassette cadenas`; en
  `relay/README.md`, las rutas nuevas de la API; en `prueba-sitio-dev.md`, una parte E para probar con una segunda
  cuenta (registrar otra PC o la notebook con `cassette-dev registrar`, sintonizar la emisora de la otra cuenta y ver la
  presencia con `curl` a `/api/presencia`).
- [ ] **Step 4: Run** `.venv/bin/pytest -q` (todo el repo) → PASS, salvo
  `tests/test_servicio.py::test_servir_retoma_la_emisora_tras_un_reinicio_por_falla`, que falla también en `main` desde
  el 27/11 (ambiental, ver el registro del plan 1); si esta tarea la arregla de paso, mejor.
- [ ] **Step 5: Commit** — `git commit -m "Emisoras ajenas: prueba de punta a punta y documentación"`.
