# Invitaciones (prestar tu receptor por WebRTC): plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** que alguien sin cuenta escuche, por un link de invitación, el receptor de una cuenta por WebRTC (con o sin control), y que el dueño vea y corte sus invitaciones desde un centro de conexiones.

**Architecture:** el sitio (`relay/`) es la autoridad: guarda las invitaciones, valida al invitado con una cookie propia, le da credenciales TURN propias y le pasa a la PC la señalización marcada con la invitación; al cortar o vencer, avisa a la PC y revoca las credenciales. La PC (`src/cassette_fm/`) marca cada conexión WebRTC con su invitación, aplica el cupo de invitados, responde solo con candidatos de relevo y obedece los cortes. La web suma un modo invitado y el centro de conexiones.

**Tech Stack:** Python 3 (aiohttp, asyncpg, aiortc), JavaScript sin framework (`relay/web`), pytest y `node --test`.

**Spec:** [`docs/superpowers/specs/2026-12-07-invitaciones-design.md`](../specs/2026-12-07-invitaciones-design.md). Bean: CASSETTE-FM-8u4q. Rama `cadenas-compartidas` (worktree `.worktrees/cadenas-compartidas`).

## Global Constraints

- Duraciones válidas, con estas claves exactas: `"30m"` (1800 s), `"3h"` (10800 s), `"6h"` (21600 s), `"12h"` (43200 s) y `"sin_limite"` (no vence; solo se corta a mano). Cualquier otra es 400.
- Nombre de la invitación: texto de 1 a 40 caracteres (se recortan los espacios de los extremos).
- Hasta **10 invitaciones vigentes por cuenta** y hasta **20 creadas por hora por cuenta**.
- Cupo de invitados por PC: `invitados_max` en `config.toml`, **3 por defecto**, entero de 0 a 10. Las conexiones de la cuenta siguen con su tope de 4 (la quinta saca a la más vieja **de la cuenta**). Un invitado de más se rechaza con el texto fijo `"la radio no tiene lugar para más invitados"`, sin sacar a nadie.
- El secreto del link: `secrets.token_urlsafe(24)` (192 bits). El sitio guarda solo su huella SHA-256 (`cuentas._huella`). Nunca se loguean el secreto, los SDP ni las credenciales TURN.
- Credenciales TURN de invitado: TTL de **900 s**, `customIdentifier` `"inv-<id>"`, solo URLs `turn:`/`turns:` (sin STUN), nunca la caché compartida de las cuentas.
- Los invitados nunca caen al stream MP3 del relay (`/api/escuchar` les da 403).
- Reintento de la web del invitado: espera de 2 s, 5 s, 15 s y después cada 30 s, mientras la invitación valga.
- Aviso en iOS para invitados, texto exacto: `"En iPhone, con la pantalla bloqueada, puede cortarse."`
- Con invitados colgados, la presencia muestra al dueño escuchando: las conexiones de invitados **siguen sumando** en `oyentes` (no se separan).
- Protocolo del puente: pasa de 5 a **6** en `relay/cassette_relay/config.py` y `src/cassette_fm/puente_sitio.py` (sin compatibilidad con PCs viejas, como en las entregas anteriores).
- TDD; commits en español con el prefijo del área (`Sitio:`, `PC:`, `Web:`, `Docs:`) y la línea `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. El relay no importa nada de `cassette_fm`.
- El worktree puede tener cambios de otro trabajo sin commitear: cada commit nombra solo sus archivos (`git commit -- <rutas>`), nunca `-a` ni `add -A`.
- Suites: `uv run pytest -q` y `node --test applet/tests relay/web/tests`.

## Review Focus

1. **El dueño abre su propio link de invitación en un navegador donde ya tiene sesión:** no pierde la sesión ni pasa a ser invitado. `POST /invitado` con cookie de sesión válida redirige a `/` sin poner la cookie de invitado (test en la Tarea 4).
2. **Un invitado manda `?pc=` de otra PC del dueño:** se ignora; todo va a la PC de la invitación (test en la Tarea 5).
3. **La invitación vence con la PC desconectada del sitio:** el aviso de corte no llega, pero la PC cierra sola a los `vence_en` segundos, y al reconectarse la lista de vigentes limpia lo que quede (tests en las Tareas 6 y 7).
4. **Se desasocia la PC prestada o se borra la cuenta:** sus invitaciones quedan cortadas y las cookies de invitado dejan de valer (test en la Tarea 2).
5. **Alguien prueba secretos al azar en `/invitado`:** cada secreto que no sirve cuenta como fallo en `cuentas.intentos` y, bloqueado, la respuesta es la de bloqueo aunque el secreto sea bueno (test en la Tarea 4).

---

### Task 1: Las invitaciones en el almacén

**Files:**
- Modify: `relay/cassette_relay/almacen.py` (dataclass `Invitacion`, métodos del `Protocol` y de `AlmacenMemoria`)
- Modify: `relay/cassette_relay/almacen_pg.py` (tabla `invitaciones` en `_ESQUEMA` y los métodos)
- Test: `relay/tests/test_relay_almacen.py` (con el fixture `almacen` de memoria y Postgres)

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Invitacion: id: int; cuenta_id: int; pc_id: int; nombre: str; control: bool; creada: float; vence: float | None; cortada: float | None` con `def vigente(self, ahora: float) -> bool` (no cortada y `vence is None or ahora < vence`).
  - `Almacen.guardar_invitacion(cuenta_id: int, pc_id: int, nombre: str, control: bool, huella: str, creada: float, vence: float | None) -> Invitacion`
  - `Almacen.invitaciones() -> list[tuple[Invitacion, str]]` (cada una con su huella; incluye las cortadas y vencidas de las últimas 24 h, nada más viejo).
  - `Almacen.cortar_invitacion(invitacion_id: int, cuando: float) -> None` (si ya estaba cortada, no cambia la fecha).
  - `borrar_cuenta` y `borrar_pc` borran en cascada sus invitaciones.

- [ ] **Step 1: Tests de contrato que fallan** en `test_relay_almacen.py`:
  - `test_invitacion_se_guarda_y_se_lista`: guardar una con `vence=None` y otra con `vence=ahora+1800`; `invitaciones()` devuelve las dos con sus huellas y campos tal cual; `id` distintos.
  - `test_cortar_invitacion_guarda_el_instante_una_vez`: cortar en `t1` y otra vez en `t2`; queda `cortada == t1`.
  - `test_invitaciones_se_borran_con_la_cuenta_y_con_la_pc`: `borrar_pc(pc)` saca las de esa PC; `borrar_cuenta` saca las demás.
  - `test_invitaciones_viejas_no_se_listan`: una cortada hace más de 24 h no aparece.
  - `test_invitacion_vigente`: `Invitacion(...).vigente(ahora)` es falso con `cortada` puesta o con `vence <= ahora`, y verdadero con `vence=None`.
- [ ] **Step 2:** `uv run pytest relay/tests/test_relay_almacen.py -q -k invitacion` → FAIL (`Invitacion` no existe).
- [ ] **Step 3:** Implementar en memoria y en Postgres: tabla `invitaciones (id BIGSERIAL PRIMARY KEY, cuenta_id BIGINT REFERENCES cuentas ON DELETE CASCADE, pc_id BIGINT REFERENCES pcs ON DELETE CASCADE, nombre TEXT, control BOOLEAN, huella TEXT UNIQUE, creada DOUBLE PRECISION, vence DOUBLE PRECISION NULL, cortada DOUBLE PRECISION NULL)`, siguiendo el estilo de `links`.
- [ ] **Step 4:** La misma corrida → PASS (con y sin Postgres local, como el resto del archivo).
- [ ] **Step 5:** Commit `Sitio: invitaciones en el almacén`.

### Task 2: La lógica de invitaciones del sitio

**Files:**
- Create: `relay/cassette_relay/invitaciones.py`
- Modify: `relay/cassette_relay/cuentas.py` (exponer `def firma(self, texto: str) -> str`, el `_firma` actual)
- Modify: `relay/cassette_relay/app.py` (crear `Invitaciones`, `await cargar()`, guardarla en `app[INVITACIONES]`, tarea que llama `revisar_vencidas()` cada 15 s, y conectarla a `cuentas.escuchar_bajas`)
- Test: `relay/tests/test_relay_invitaciones.py`

**Interfaces:**
- Consumes: Task 1 (`Invitacion`, métodos del almacén); `Cuentas.cuenta`, `Cuentas.pcs_de`, `Cuentas.intentos`, `Cuentas.escuchar_bajas`, `Cuentas.firma`; `emisoras_nuevas.TopePorHora`.
- Produces:
  - `DURACIONES: dict[str, int | None]` con los valores de Global Constraints; `MAX_VIGENTES = 10`; `CREADAS_POR_HORA = 20`; `MAX_NOMBRE = 40`.
  - `class Invitaciones(almacen, cuentas, reloj=time.time)` con:
    - `async cargar() -> None`
    - `async crear(cuenta_id: int, pc_id: int, nombre: str, control: bool, duracion: str) -> tuple[Invitacion, str]`: devuelve el secreto. Errores con `ErrorCuenta`: 400 (nombre o duración inválidos), 404 (la PC no es de la cuenta), 409 (ya hay 10 vigentes), 429 (tope por hora).
    - `de_secreto(secreto: str) -> Invitacion | None`: vigente o None. Un secreto que no sirve llama a `cuentas.intentos.fallo()`; con `intentos.bloqueado()` devuelve None sin mirar.
    - `vigente(invitacion_id: int) -> Invitacion | None`
    - `vigentes_de_cuenta(cuenta_id: int) -> list[Invitacion]` (las más nuevas primero) y `vigentes_de_pc(pc_id: int) -> list[Invitacion]`
    - `async cortar(cuenta_id: int, invitacion_id: int) -> bool`: False si no es de esa cuenta o ya no está vigente.
    - `cookie(inv: Invitacion) -> str` con la forma `"<id>.<firma>"` (`firma = cuentas.firma(f"inv.{id}")`) y `de_cookie(valor: str | None) -> Invitacion | None` (firma válida **y** `vigente(id)`).
    - `escuchar_cortes(funcion: Callable[[Invitacion], None]) -> None`: se llama una vez por invitación que deja de valer, sea por `cortar`, por vencer (`revisar_vencidas`) o por la baja de su PC o cuenta.
    - `revisar_vencidas() -> None`
  - `INVITACIONES = web.AppKey("invitaciones", Invitaciones)`

- [ ] **Step 1: Tests que fallan** (con `AlmacenMemoria` y un reloj falso):
  - `test_crear_devuelve_un_secreto_que_lleva_a_la_invitacion`: `de_secreto(secreto)` da la invitación; `nombre`, `control`, `pc_id` y `vence == ahora + 10800` para `"3h"`; `"sin_limite"` da `vence is None`.
  - `test_crear_rechaza_duracion_nombre_y_pc_ajena`: `"1h"` → 400; `""` y 41 caracteres → 400; una PC de otra cuenta → 404.
  - `test_tope_de_vigentes_y_por_hora`: la 11.ª vigente → 409; cortar una deja crear otra; la 21.ª creada en la hora → 429.
  - `test_secreto_que_no_sirve_cuenta_como_fallo`: un secreto inventado da None y suma un fallo en `intentos`; con `intentos` bloqueado, el secreto bueno también da None.
  - `test_vence_y_avisa_una_vez`: avanzar el reloj más allá de `vence`, `revisar_vencidas()` dos veces → el oyente de `escuchar_cortes` recibe esa invitación una sola vez; `de_secreto` y `de_cookie` dan None.
  - `test_cortar_solo_la_propia`: `cortar(otra_cuenta, id)` → False y sigue vigente; `cortar(dueña, id)` → True, avisa el corte y `de_cookie(cookie)` da None.
  - `test_cookie_con_firma_rota_no_vale`: cambiar un carácter de la firma o el id → None.
  - `test_baja_de_la_pc_corta_sus_invitaciones`: el aviso de `escuchar_bajas({pc_id})` corta las de esa PC (y avisa los cortes); la de otra PC de la misma cuenta sigue.
  - `test_cargar_recupera_las_vigentes`: crear, armar otra `Invitaciones` sobre el mismo almacén, `cargar()`, y `de_secreto` sigue andando.
- [ ] **Step 2:** `uv run pytest relay/tests/test_relay_invitaciones.py -q` → FAIL (no existe el módulo).
- [ ] **Step 3:** Implementar `invitaciones.py` con copia en memoria (por id y por huella), como `Cuentas`; el cálculo del corte por vencimiento es `not inv.vigente(reloj())`. Conectar en `app.py`.
- [ ] **Step 4:** La misma corrida → PASS; `uv run pytest relay/tests -q` sigue verde.
- [ ] **Step 5:** Commit `Sitio: invitaciones con secreto, cookie, topes y vencimiento`.

### Task 3: Credenciales TURN propias por invitado

**Files:**
- Modify: `relay/cassette_relay/turn.py`
- Test: `relay/tests/test_relay_turn.py` (con el Cloudflare falso que ya usa el archivo)

**Interfaces:**
- Produces:
  - `TTL_INVITADO = 900`
  - `async Turn.ice_servers_invitado(invitacion_id: int) -> list[dict] | None`: pide credenciales de vida corta con `{"ttl": 900, "customIdentifier": f"inv-{invitacion_id}"}`, devuelve solo los servidores con URLs `turn:`/`turns:`, anota cada `username` bajo la invitación y las reusa 600 s por invitación (`CACHE_INVITADO`; `revocar_invitacion` borra la caché), así el ice, la oferta y los reintentos no agotan el tope. Devuelve None sin TURN configurado, con `contador.agotado()`, con el tope de `PEDIDOS_POR_HORA` agotado para la clave `f"inv-{id}"`, o si Cloudflare falla (nunca cae a STUN).
  - `async Turn.revocar_invitacion(invitacion_id: int) -> None`: por cada `username` anotado, `POST {base}/v1/turn/keys/{clave_id}/credentials/{username}/revoke` con el mismo `Authorization`; olvida los anotados; un error se loguea con el tipo nomás y no se propaga. **El constructor verifica la ruta en la documentación de Cloudflare Realtime TURN antes de escribirla**; si no existe una forma de revocar una credencial, el método solo olvida los anotados (la vida de 900 s es la defensa) y lo deja escrito en el docstring.

- [ ] **Step 1: Tests que fallan:**
  - `test_invitado_recibe_credenciales_propias_sin_stun`: el pedido a Cloudflare lleva `ttl == 900` y `customIdentifier == "inv-7"`; la respuesta no tiene URLs `stun:`; dos pedidos seguidos llaman dos veces a Cloudflare.
  - `test_invitado_sin_turn_da_none`: sin clave → None; con `contador.agotado()` → None; con Cloudflare contestando 500 → None.
  - `test_tope_por_invitacion`: el pedido 21 de la misma invitación en una hora → None sin llamar; otra invitación sigue pudiendo.
  - `test_revocar_invitacion_revoca_lo_dado`: después de dos pedidos, `revocar_invitacion(7)` hace un pedido de revocación por cada `username` entregado, y un segundo `revocar_invitacion(7)` no hace ninguno.
  - `test_las_cuentas_no_cambian`: `ice_servers(cuenta_id)` sigue con su caché y su STUN.
- [ ] **Step 2:** `uv run pytest relay/tests/test_relay_turn.py -q` → FAIL.
- [ ] **Step 3:** Implementar, reusando `_servidores` para validar y generalizando `_pedir` con el TTL y el identificador como parámetros.
- [ ] **Step 4:** → PASS.
- [ ] **Step 5:** Commit `Sitio: credenciales TURN propias y revocables para invitados`.

### Task 4: API del dueño y entrada del invitado

**Files:**
- Modify: `relay/cassette_relay/api.py`
- Test: `relay/tests/test_relay_invitaciones_api.py` (con `RelayEnHilo`, `registrar`, `entrar`, `pc_en_linea` de `ayudas_relay.py`)

**Interfaces:**
- Consumes: Task 2 (`app[INVITACIONES]`), Task 3 (`Turn.revocar_invitacion`).
- Produces (rutas):
  - `POST /api/invitaciones` `{nombre, control: bool, duracion, pc?: int}` (sin `pc`, la PC elegida de la cuenta; sin ninguna en línea ni conocida, 409) → 201 `{"invitacion": <fila>, "link": "<esquema>://<host>/invitado/<secreto>"}`. Los errores de `crear` salen con su status.
  - `GET /api/invitaciones` → `{"invitaciones": [<fila>, ...]}`, donde `<fila>` es `{"id", "nombre", "control", "vence_en": segundos restantes o null, "pc": id, "pc_nombre", "en_linea": bool, "oyentes": int}`. En esta tarea `oyentes` es siempre 0: la Task 6 agrega `Receptor.invitados` y lo llena.
  - `DELETE /api/invitaciones/{id}` → 200 `{"ok": true}`, o 404 si no es de la cuenta o ya no vale.
  - `GET /invitado/{secreto}`: página como `_PAGINA_ENTRAR` (mismos encabezados `_ENCABEZADOS_ENTRAR`), con el texto "Te invitaron a escuchar una radio de cassette-fm." y un formulario `POST /invitado` con el secreto oculto. No valida el secreto (eso pasa en el POST).
  - `POST /invitado` (formulario, mismas defensas de `Origin`, tipo y tamaño que `entrar`): con cookie de sesión válida → 303 a `/` sin tocar nada; bloqueado → 303 a `/?invitacion=bloqueado`; secreto que no sirve → 303 a `/?invitacion=vencida`; si sirve → cookie `invitado` (httponly, `SameSite=Lax`, secure como la de sesión, `max_age` igual a lo que le queda a la invitación, o 30 días si es sin límite) y 303 a `/`.
  - Al cortar (por la API o por cualquier causa de `escuchar_cortes`), el sitio llama a `Turn.revocar_invitacion(id)` en una tarea.
  - `"invitado"` se agrega a `RESERVADOS` en `cuentas.py`.

- [ ] **Step 1: Tests que fallan:**
  - `test_crear_listar_y_cortar`: crear con `duracion "6h"` → 201 con `link` que termina en `/invitado/<algo>`; `GET` la lista con `vence_en` cerca de 21600 y `en_linea` verdadero; `DELETE` → 200 y la lista queda vacía; `DELETE` otra vez → 404.
  - `test_la_lista_es_solo_de_la_cuenta`: otra cuenta no ve ni puede cortar la invitación (404).
  - `test_entrar_como_invitado_pone_la_cookie`: `GET /invitado/<secreto>` → 200 con `Content-Security-Policy` y sin el secreto en ningún encabezado; `POST /invitado` → 303 a `/` con la cookie `invitado`.
  - `test_link_vencido_o_inventado`: → 303 a `/?invitacion=vencida`; con `Origin` de otro sitio → 403.
  - `test_secretos_al_azar_bloquean` (Review Focus 5): tantos secretos malos como hagan falta para bloquear `intentos` → el siguiente, aunque sea bueno, va a `/?invitacion=bloqueado`.
  - `test_el_dueno_con_sesion_no_pasa_a_invitado` (Review Focus 1): `POST /invitado` con la cookie de sesión → 303 a `/` sin `Set-Cookie` de `invitado`.
  - `test_cortar_revoca_el_turn`: con un `Turn` falso en `app[TURN]`, `DELETE` termina llamando a `revocar_invitacion(id)`.
- [ ] **Step 2:** `uv run pytest relay/tests/test_relay_invitaciones_api.py -q` → FAIL.
- [ ] **Step 3:** Implementar las rutas en `Api.__init__`/`montar` siguiendo el estilo de `entrar` y `link_pc`.
- [ ] **Step 4:** → PASS; suite del relay verde.
- [ ] **Step 5:** Commit `Sitio: invitar, listar y cortar invitaciones, y entrar como invitado`.

### Task 5: Qué puede hacer un invitado

**Files:**
- Modify: `relay/cassette_relay/api.py` (`_middleware`, `_receptor`, `estado`, `sintonizar`, `escuchar`, `presencia`)
- Test: `relay/tests/test_relay_invitaciones_api.py`

**Interfaces:**
- Consumes: Task 2 (`Invitaciones.de_cookie`), Task 4.
- Produces:
  - `INVITACION = web.RequestKey("invitacion", Invitacion)`.
  - En `_middleware`, para `/api/…`: si la cookie de sesión vale, todo sigue como hoy (la sesión gana). Si no, y la cookie `invitado` vale: `request[CUENTA]` = la cuenta dueña y `request[INVITACION]` = la invitación, **solo** para estas rutas: `GET /api/estado`, `GET /api/webrtc/ice`, `POST /api/webrtc`, `GET /api/icono/…`, y con `control` además `GET /api/cadenas`, `POST /api/sintonizar`, `/api/siguiente`, `/api/anterior` y `/api/saltar`. Cualquier otra `/api/…` → 403 `{"error": "una invitación no permite esto"}`. Una cookie `invitado` vencida o cortada → 401 `{"error": "la invitación terminó"}`.
  - `_receptor(request)`: con `INVITACION`, siempre el receptor de `inv.pc_id` (en línea o None), ignorando `?pc=`.
  - `GET /api/estado` de invitado: `{"invitado": {"nombre": inv.nombre, "dueno": cuenta.nombre, "usuario": cuenta.usuario, "control": bool, "vence_en": segundos o null}, "receptor": null o {"pc", "nombre", "en_linea", "visto_hace", "radio"}}`, sin `receptores`, `trafico`, `turn`, `piezas` ni `aviso_publicadora`.
  - `POST /api/sintonizar` de invitado con control: la orden lleva además `invitacion: inv.nombre` (la PC lo usa para el aviso, Task 8).

- [ ] **Step 1: Tests que fallan:**
  - `test_invitado_sin_control_solo_escucha`: con cookie `invitado` de una invitación sin control, `GET /api/estado` → 200 con `invitado.control == false` y sin `receptores`; `POST /api/sintonizar`, `GET /api/cadenas`, `GET /api/escuchar`, `POST /api/invitaciones`, `GET /api/invitaciones`, `POST /api/links/pc` y `GET /api/presencia` → 403.
  - `test_invitado_con_control_cambia_de_emisora`: `POST /api/sintonizar` → la PC falsa recibe `sintonizar` con `usuario` del dueño e `invitacion` con el nombre de la invitación; `GET /api/cadenas` → 200.
  - `test_invitado_ignora_pc_pedida` (Review Focus 2): con dos PCs en línea en la cuenta, `POST /api/sintonizar?pc=<la otra>` del invitado llega a la PC de la invitación.
  - `test_invitacion_cortada_corta_al_invitado`: cortar y el siguiente `GET /api/estado` del invitado → 401 con `"la invitación terminó"`.
  - `test_la_sesion_gana_sobre_la_invitacion`: con las dos cookies, `GET /api/estado` devuelve el estado completo de la cuenta.
- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** Implementar.
- [ ] **Step 4:** → PASS; suite del relay verde.
- [ ] **Step 5:** Commit `Sitio: lo que puede hacer un invitado, con y sin control`.

### Task 6: WebRTC de invitados en el sitio y su protocolo con la PC

**Files:**
- Modify: `relay/cassette_relay/api.py` (`webrtc_ice`, `webrtc`)
- Modify: `relay/cassette_relay/receptores.py` (estado `invitados`, `invitaciones_vigentes` en la bienvenida, `cortar_invitacion`)
- Modify: `relay/cassette_relay/invitaciones.py` (`solo_relevo`)
- Modify: `relay/cassette_relay/app.py` (conectar los cortes con los receptores)
- Test: `relay/tests/test_relay_invitaciones_api.py`, `relay/tests/test_relay_receptores.py`, `relay/tests/test_relay_invitaciones.py`

**Interfaces:**
- Consumes: Tasks 2–5.
- Produces:
  - `invitaciones.solo_relevo(sdp: str) -> str | None`: el SDP sin las líneas `a=candidate:` que no sean `typ relay` (y sin `a=end-of-candidates` repetidas); None si no queda ningún candidato de relevo.
  - `GET /api/webrtc/ice` de invitado: `{"iceServers": await turn.ice_servers_invitado(inv.id), "politica": "relay"}`; con None → 503 `{"error": "la radio no acepta invitados en este momento"}`. Para las cuentas, la respuesta suma `"politica": "all"`.
  - `POST /api/webrtc` de invitado: tope de 10 ofertas por minuto con la clave `f"inv-{id}"` (el `TopePorHora` de ofertas acepta claves de texto); credenciales de `ice_servers_invitado` (las mismas que el ice, cacheadas 600 s; None → 503 igual que arriba); orden `webrtc` con `sdp`, `ice_servers`, `invitacion: inv.id` y `vence_en` (segundos que le quedan, o ausente si es sin límite); la respuesta de la PC pasa por `solo_relevo` antes de salir (None → 502 `{"error": "la radio no pudo conectarse por TURN"}`).
  - Mensajes nuevos del sitio a la PC (protocolo 6): `cortar_invitacion {id}` y, en `_hola` justo después de la `bienvenida`, `invitaciones_vigentes {ids: [int, ...]}` con las vigentes de esa PC.
  - Del estado de la PC, el campo `invitados`: objeto `{"<id>": cantidad}`; se acepta con hasta 10 claves de dígitos y valores enteros de 0 a 10; si no cumple, `{}`. Lo expone `Receptor.invitados -> dict[int, int]`.
  - `Receptores.cortar_invitacion(inv: Invitacion) -> None`: manda `cortar_invitacion` al receptor de `inv.pc_id` si está en línea. `app.py` lo engancha a `escuchar_cortes`.

- [ ] **Step 1: Tests que fallan:**
  - `test_solo_relevo`: un SDP con candidatos `host`, `srflx` y `relay` queda con el `relay` nomás; sin `relay` → None; el resto de las líneas no cambia.
  - `test_ice_de_invitado_solo_turn` y `test_ice_de_invitado_sin_turn_da_503` (con el `Turn` falso).
  - `test_oferta_de_invitado_llega_marcada_y_sale_filtrada`: la PC falsa recibe `webrtc` con `invitacion == id` y `vence_en` cerca de lo que queda; contesta un SDP con candidatos `host` y `relay`; el invitado recibe solo el `relay`.
  - `test_respuesta_sin_relevo_da_502`.
  - `test_sin_limite_no_manda_vence_en`.
  - `test_bienvenida_trae_las_vigentes_de_esa_pc` y `test_cortar_manda_cortar_invitacion` (en `test_relay_receptores.py`, con `recibir_tipo`).
  - `test_estado_invitados_se_valida`: `{"3": 2}` queda `{3: 2}`; `{"x": 1}`, `{"3": 99}` y 11 claves dan `{}`; `GET /api/invitaciones` muestra `oyentes == 2`.
- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** Implementar.
- [ ] **Step 4:** → PASS; suite del relay verde.
- [ ] **Step 5:** Commit `Sitio: WebRTC de invitados solo por TURN, cortes y vigentes hacia la PC`.

### Task 7: La PC marca las conexiones de invitados

**Files:**
- Modify: `src/cassette_fm/webrtc_pc.py`
- Test: `tests/test_webrtc_pc.py` (las pruebas con aiortc real se saltan sin aiortc, como las que ya hay)

**Interfaces:**
- Consumes: el mensaje `webrtc` de la Task 6 (`invitacion`, `vence_en`).
- Produces:
  - `MAX_INVITADOS = 3`; `ReceptorWebRTC(..., max_invitados: int = MAX_INVITADOS)`.
  - `responder(sdp, ice_servers=None, timeout=10.0, invitacion: int | None = None, vence_en: float | None = None) -> str`. Con `invitacion`:
    - cupo aparte: si ya hay `max_invitados` conexiones de invitados, `ErrorWebRTC("la radio no tiene lugar para más invitados")` sin cerrar ninguna;
    - la respuesta sale por `solo_relevo_pc(sdp) -> str | None` (misma regla que en el sitio, copiada acá porque el relay y la PC no se importan); sin candidato de relevo, `ErrorWebRTC("no se pudo armar la conexión por TURN")`;
    - con `vence_en`, la conexión se cierra sola a los `vence_en` segundos.
  - La quinta conexión **de la cuenta** saca a la más vieja de la cuenta; nunca a un invitado, y un invitado nunca saca a nadie.
  - `cortar_invitacion(invitacion_id: int) -> None` y `conservar_invitaciones(ids: set[int]) -> None` (cierra las de invitados cuyo id no esté), seguros desde cualquier hilo.
  - `invitados() -> dict[int, int]` (conexiones abiertas por invitación).
  - `cantidad_oyentes()` sigue contando **todas** (decisión del usuario: la presencia muestra al dueño).

- [ ] **Step 1: Tests que fallan** (con el negociador falso que ya usan las pruebas sin aiortc, o inyectando conexiones en el registro):
  - `test_cupo_de_invitados_rechaza_sin_sacar`: con `max_invitados=2`, la tercera oferta de invitado da el error exacto y las dos siguen.
  - `test_la_cuenta_no_saca_invitados`: 4 de la cuenta y 2 de invitados; la quinta de la cuenta cierra la más vieja de la cuenta, y los invitados siguen.
  - `test_cortar_invitacion_cierra_solo_las_suyas` y `test_conservar_invitaciones_cierra_las_demas` (Review Focus 3).
  - `test_vence_en_cierra_sola` (Review Focus 3): con `vence_en=0.2`, la conexión se cierra sin ninguna orden.
  - `test_invitados_por_id`: `invitados() == {7: 2, 9: 1}` y `cantidad_oyentes()` cuenta también las de la cuenta.
  - `test_solo_relevo_pc` (mismos casos que `test_solo_relevo` del sitio) y `test_invitado_sin_relevo_falla`.
- [ ] **Step 2:** `uv run pytest tests/test_webrtc_pc.py -q` → FAIL.
- [ ] **Step 3:** Implementar: `_Conexion` suma `invitacion: int | None`; `_registrar` aplica los dos cupos; las órdenes de corte entran al loop con `asyncio.run_coroutine_threadsafe`.
- [ ] **Step 4:** → PASS.
- [ ] **Step 5:** Commit `PC: conexiones WebRTC de invitados con cupo, cortes y solo relevo`.

### Task 8: El puente de la PC, la config y el protocolo 6

**Files:**
- Modify: `src/cassette_fm/puente_sitio.py` (`PROTOCOLO = 6`, `_webrtc_responder`, mensajes nuevos, `mensaje_estado`, aviso de invitado al sintonizar)
- Modify: `relay/cassette_relay/config.py` (`PROTOCOLO = 6`)
- Modify: `src/cassette_fm/config.py` (`invitados_max: int = 3`, de 0 a 10)
- Modify: `src/cassette_fm/servicio.py` (pasar `max_invitados=config.invitados_max` a `ReceptorWebRTC`)
- Modify: `docs/configuracion.md` (fila de `invitados_max`)
- Test: `tests/test_puente_sitio.py`, `tests/test_config.py`

**Interfaces:**
- Consumes: Task 7.
- Produces:
  - `_webrtc_responder` pasa `invitacion` (entero ≥ 1, si no se ignora la oferta con `{"ok": false, "error": "oferta inválida"}`) y `vence_en` (número finito > 0 o ausente) a `webrtc.responder`.
  - `cortar_invitacion {id}` → `webrtc.cortar_invitacion(id)`; `invitaciones_vigentes {ids}` → `webrtc.conservar_invitaciones(set(ids))`; los dos se atienden en el hilo de órdenes; ids que no son enteros se descartan.
  - `mensaje_estado(...)` suma `"invitados": {str(id): n}` desde `webrtc.invitados()` (objeto vacío sin WebRTC).
  - Una orden `sintonizar` con `invitacion` (texto de 1 a 40) deja, después de sintonizar, `radio.dejar_aviso(emisora, f"{invitacion} puso {emisora}")`.
  - `invitados_max` en `config.toml`: fuera de 0–10 o no entero → `ErrorConfig`.

- [ ] **Step 1: Tests que fallan:**
  - `test_webrtc_de_invitado_pasa_la_marca`: con un `webrtc` falso, la orden con `invitacion: 7, vence_en: 60` llega a `responder(..., invitacion=7, vence_en=60)`; con `invitacion: "x"` contesta `ok: false`.
  - `test_cortar_y_vigentes_llegan_al_webrtc`.
  - `test_estado_lleva_invitados`: `{"7": 2}` en el mensaje de estado.
  - `test_sintonizar_de_invitado_deja_aviso`: el aviso dice `"Asado del sábado puso Rock"`.
  - `test_invitados_max` en `tests/test_config.py`: 3 por defecto, 0 y 10 valen, 11, -1 y `"3"` dan `ErrorConfig`.
  - Los tests del relay y de la PC que verifican el protocolo pasan con 6 (`uv run pytest -q -k protocolo`).
- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** Implementar y sumar la fila en `docs/configuracion.md`: "`invitados_max` | `3` | de 0 a 10. Cuántos invitados (gente sin cuenta con un link tuyo) pueden escuchar a la vez esta PC por WebRTC. Tus aparatos tienen su lugar aparte".
- [ ] **Step 4:** `uv run pytest -q` → PASS entera.
- [ ] **Step 5:** Commit `PC: invitados en el puente, invitados_max y protocolo 6`.

### Task 9: La web del invitado

**Files:**
- Modify: `relay/web/social.js`
- Modify: `relay/web/index.html`
- Test: `relay/web/tests/social.test.mjs`

**Interfaces:**
- Consumes: Tasks 5 y 6 (`estado.invitado`, `politica` en `/api/webrtc/ice`).
- Produces (en `social.js`):
  - `usarWebrtc(radio, navegador, enIos = WEBRTC_EN_IOS, invitado = false)`: con `invitado`, iOS no lo impide.
  - `ESPERAS_REINTENTO = [2000, 5000, 15000, 30000]` y `esperaReintento(intento: number) -> number` (desde el cuarto, siempre 30000).
  - `textoVence(segundos: number | null) -> string`: `null` → `"sin límite"`; menos de una hora → `"vence en N min"`; si no → `"vence en N h"` (redondeando hacia arriba).
  - `AVISO_IOS_INVITADO = "En iPhone, con la pantalla bloqueada, puede cortarse."`
- En `index.html`, si `estado.invitado` existe:
  - cartel arriba: `"Radio de <dueno> · <textoVence>"`;
  - sin `control`: solo emisora que suena, play/pausa y volumen (local); con `control`: también el dial y saltar;
  - nada de crear emisoras, pedidos, PCs, centro de conexiones ni stream MP3;
  - `RTCPeerConnection({ iceServers, iceTransportPolicy: "relay" })` cuando `politica === "relay"`;
  - si lo directo no conecta o se cae, en vez de `caerAlStream()` muestra `"Reconectando con la radio de <dueno>…"` y reintenta con `esperaReintento`;
  - un 401 de cualquier pedido muestra `"La invitación terminó."` y deja de reintentar;
  - en iOS muestra `AVISO_IOS_INVITADO`.
  - `?invitacion=vencida` y `?invitacion=bloqueado` muestran "Ese link de invitación ya no vale." y "Demasiados intentos: probá de nuevo en un rato.".

- [ ] **Step 1: Tests que fallan** en `social.test.mjs`: `usarWebrtc` con iOS e `invitado` verdadero → true (y falso sin `invitado`); `esperaReintento(0..5)` → 2000, 5000, 15000, 30000, 30000, 30000; `textoVence(null)`, `textoVence(1800)` → `"vence en 30 min"`, `textoVence(10000)` → `"vence en 3 h"`.
- [ ] **Step 2:** `node --test relay/web/tests` → FAIL.
- [ ] **Step 3:** Implementar `social.js` y el modo invitado de `index.html`. Todo lo que viene del sitio se pinta con `textContent` (el test `test_la_web_nunca_pinta_con_innerhtml_lo_que_viene_de_la_pc` lo vigila).
- [ ] **Step 4:** `node --test relay/web/tests` y `uv run pytest relay/tests/test_relay_web_js.py -q` → PASS.
- [ ] **Step 5:** Commit `Web: modo invitado, solo por WebRTC, con reconexión y aviso en iOS`.

### Task 10: El centro de conexiones

**Files:**
- Modify: `relay/web/index.html`
- Modify: `relay/web/social.js`
- Test: `relay/web/tests/social.test.mjs`

**Interfaces:**
- Consumes: Task 4 (`/api/invitaciones`), `textoVence` (Task 9).
- Produces:
  - `DURACIONES_INVITACION = [["30m", "30 min"], ["3h", "3 h"], ["6h", "6 h"], ["12h", "12 h"], ["sin_limite", "Sin límite"]]`.
  - `filaInvitacion(fila) -> {nombre, control: "control" | "solo oír", vence: textoVence(fila.vence_en), oyentes: "N oyente(s)" | "PC fuera de línea"}` (con `en_linea` falso, "PC fuera de línea").
  - `cuerpoInvitacion({nombre, control, duracion, pc}) -> object | {error}`: recorta el nombre; vacío o de más de 40 → `{error: "el nombre va de 1 a 40 letras"}`.
- En `index.html`, una vista "Conexiones" (entrada en el menú, solo con sesión de cuenta) con:
  - la lista (`GET /api/invitaciones`, refrescada cada 10 s mientras está abierta);
  - "+ Invitar": nombre, control sí/no, duración y PC (solo si hay más de una);
  - al crear, el link **una vez**, con "Copiar" y, si existe `navigator.share`, "Compartir"; al cerrar ya no se muestra;
  - "Cortar" con confirmación ("¿Cortar «<nombre>»? Quien esté escuchando se desconecta.") → `DELETE`.

- [ ] **Step 1: Tests que fallan:** `filaInvitacion` con control y sin límite, con 1 y 2 oyentes ("1 oyente", "2 oyentes") y con la PC fuera de línea; `cuerpoInvitacion` con nombre de 41 letras y con espacios alrededor.
- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** Implementar, con `textContent` para todo lo que viene del sitio.
- [ ] **Step 4:** `node --test relay/web/tests` y la suite de la web en pytest → PASS.
- [ ] **Step 5:** Commit `Web: centro de conexiones para invitar, ver y cortar`.

### Task 11: Punta a punta y documentación

**Files:**
- Test: `relay/tests/test_relay_invitaciones_punta_a_punta.py`
- Modify: `docs/uso.md`, `docs/arquitectura.md`, `relay/README.md` (protocolo 6 y mensajes nuevos), `docs/project-context.md` (una línea con el enlace al diseño), `.beans/CASSETTE-FM-8u4q*.md` (estado)

**Interfaces:**
- Consumes: todo lo anterior.

- [ ] **Step 1: Test punta a punta que falla**, con el relay en hilo y el puente real de la PC con un `webrtc` falso (como `test_relay_ajenas_punta_a_punta.py`): la cuenta crea una invitación con control → un cliente sin sesión abre el link y entra → `GET /api/webrtc/ice` da solo TURN → `POST /api/webrtc` llega al `webrtc` falso con `invitacion` → el estado de la PC informa `{"<id>": 1}` y `GET /api/invitaciones` muestra 1 oyente → el invitado sintoniza y la PC deja el aviso → el dueño corta → el `webrtc` falso recibe `cortar_invitacion` y el invitado recibe 401.
- [ ] **Step 2:** `uv run pytest relay/tests/test_relay_invitaciones_punta_a_punta.py -q` → FAIL hasta que esté todo enganchado; arreglar lo que falte (en el módulo que corresponda, con su test).
- [ ] **Step 3:** Documentar: en `docs/uso.md`, cómo invitar, los tipos y duraciones, el cupo y que los invitados no tienen respaldo por MP3; en `docs/arquitectura.md`, la decisión (el sitio como autoridad, TURN obligatorio y doble para invitados, credenciales propias); en `relay/README.md`, los mensajes `cortar_invitacion`, `invitaciones_vigentes`, el campo `invitados` y el protocolo 6.
- [ ] **Step 4:** `uv run pytest -q` y `node --test applet/tests relay/web/tests` → PASS enteras.
- [ ] **Step 5:** Commit `Invitaciones: punta a punta y documentación`. El bean CASSETTE-FM-8u4q queda `in-progress` con la prueba real pendiente anotada en su cuerpo (Step 6).
- [ ] **Step 6 (prueba real del usuario, en paralelo, sin frenar lo demás):** con el sitio desplegado, un celular Android y un iPhone abren un link de invitación con datos móviles (fuera de la Wi-Fi de la casa), escuchan, bloquean la pantalla, y el dueño corta desde el centro de conexiones. Cuando el usuario cuente cómo anduvo (sobre todo iOS), se anota en el bean y se cierra.

## Ejecución

Según la preferencia del usuario para este proyecto: un subagente Sonnet por grupo (TDD, un commit por tarea), un revisor Sonnet por grupo y un revisor Opus al final sobre toda la rama.

1. Sitio, base: Tasks 1–3.
2. Sitio, API: Tasks 4–6.
3. PC: Tasks 7–8.
4. Web: Tasks 9–10.
5. Punta a punta y docs: Task 11.
