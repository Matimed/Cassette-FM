# Sitio central y publicación (plan 1 de 4) — plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** que el relay pase a ser el sitio central de varios usuarios: cuentas con registro desde la PC, varias PCs por
cuenta, sesión web por link de un solo uso, administrador, cadenas publicadas que sobreviven a un reinicio (Postgres),
audio de cada receptor hacia su dueño y corte de tráfico al 95 %; y que cada PC hable el protocolo 2 del puente.

**Architecture:** el relay (`relay/cassette_relay`, aiohttp) suma un *almacén* (interfaz con dos implementaciones:
memoria para tests y Postgres con `asyncpg` para producción), un servicio de *cuentas* (tokens de PC, links, sesiones
firmadas), un registro de *receptores* (una conexión de control y audio por PC, cada uno con sus `Oyentes`), las
*cadenas* publicadas y un contador de *tráfico*. Del lado de la PC, `cuenta.py` registra y guarda la cuenta,
`publicacion.py` arma lo que se publica y `puente_sitio.py` (el puente de hoy, en versión 2) lo manda. El modo de un
solo usuario (clave maestra, claves, `[nube]`) se borra sin migración.

**Tech Stack:** Python 3.12, aiohttp 3.14.5, asyncpg 0.30.0, websockets (cliente síncrono de la PC), pytest, Docker
(`postgres:16-alpine` para los tests de Postgres).

**Spec:** [`docs/superpowers/specs/2026-11-26-plataforma-social-design.md`](../specs/2026-11-26-plataforma-social-design.md)
(§1, §2, §3 y §7; de §5 solo lo mínimo para que la web siga andando). Bean: CASSETTE-FM-ch52.

**Los cuatro planes de la primera entrega:** 1) este; 2) el receptor: emisoras ajenas, presencia, salteos locales que no
corren la agenda compartida, API local con la forma del sitio y servidor LAN; 3) la web social (Ahora, cadenas, elegir
receptor, uso de tráfico); 4) applet y dial con cadenas. Al terminar este plan: cada uno se registra, publica su cadena,
entra a la web con un link y escucha y maneja **su** receptor como hoy; todavía no se sintonizan emisoras ajenas.

## Global Constraints

- Rama `cadenas-compartidas`; commits en español, terminados en `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- TDD: cada tarea empieza por el test que falla. Tests con `.venv/bin/pytest` (pytest.ini en `pyproject.toml` ya incluye
  `relay/tests` y `pythonpath = ["relay", "tests"]`).
- `relay/` no importa nada de `cassette_fm` (las constantes del protocolo se duplican).
- **Sin compatibilidad ni migración**: se borran `MASTER_PASSWORD`, `INGEST_TOKEN`, las claves (`claves.py`,
  `cassette claves`, `claves.json`), `[nube]`, `nube.token`, `cassette nube` y el protocolo 1, con sus tests.
- Código del grupo y clave de administración: **al menos 8 caracteres** (variables `CODIGO_GRUPO`, `ADMIN_PASSWORD`).
- Link de un solo uso: **vence a los 10 minutos** (600 s). Sesión web: **180 días** (`DURACION_SESION`, como hoy).
- Intentos fallidos (código del grupo, clave de administración, links): **5 en un minuto bloquean un minuto**, como hoy.
- Tráfico: límite por defecto **5 GB por mes** (5 000 000 000 bytes, mes calendario UTC), **corte al 95 %**, **aviso
  al 80 %**; límite y porcentajes configurables (`LIMITE_TRAFICO_GB`, `CORTE_TRAFICO`, `AVISO_TRAFICO`).
- Claves y tokens nunca en logs, URLs de la API ni mensajes de error; en disco de la PC con modo 600. El sitio guarda solo
  la huella SHA-256 de cada token de PC y de cada link.
- Mensajes de error al usuario en español, como `{"error": "…"}`.
- Solo se publican las emisoras de **Spotify**; una sola PC por cuenta publica (la primera que se registró).

## Review Focus

- **Reinicio del sitio con PCs conectadas**: al volver, cada PC se reconecta sola y el sitio ya tiene su cadena y
  agendas de la base; no se vuelve a subir lo que no cambió (Task 6: `test_reconexion_no_resube_lo_que_no_cambio`).
- **Una PC dada de baja o una cuenta borrada mientras está conectada**: su control y su audio se cortan en el acto y no
  puede volver a entrar (Task 5: `test_pc_borrada_se_desconecta`; Task 8: `test_borrar_cuenta_corta_sus_pcs`).
- **Nombres de usuario que chocan con rutas del sitio** (`api`, `casa`, `admin`, `web`, `entrar`, `asociar`, `salud`,
  `sw.js`…) y mayúsculas o espacios: se rechazan con un mensaje claro (Task 4: `test_usuarios_reservados_e_invalidos`).
- **Un link usado dos veces o vencido** (alguien reenvía el link del QR): el segundo uso falla sin romper la sesión del
  primero (Task 4: `test_link_es_de_un_solo_uso`, `test_link_vence_a_los_10_minutos`).
- **La base que tarda en despertar** (Neon suspendido): el sitio arranca igual y las escrituras de tráfico que fallan no
  cortan el audio ni se pierden del contador en memoria (Task 7: `test_falla_al_guardar_no_corta_ni_pierde_bytes`).

---

### Task 1: Configuración del sitio central

**Files:**
- Modify: `relay/cassette_relay/config.py`
- Test: `relay/tests/test_relay_config.py` (reescrito)

**Interfaces:**
- Produces: `Ajustes(codigo_grupo: str, clave_admin: str, base_datos: str | None = None, puerto: int = 8080,
  limite_trafico: int = 5_000_000_000, corte_trafico: float = 0.95, aviso_trafico: float = 0.80, vence_link: float = 600.0,
  gracia=10.0, cola_segundos=15.0, trabado=30.0, sin_audio=20.0, espera_orden=10.0, vence_logo=60.0, ping=20.0)`;
  `desde_entorno(env) -> Ajustes`; `PROTOCOLO = 2`; `CALIDADES = (32, 64, 96, 160)`; `ErrorConfig`. Se borra `MAESTRA`.

- [ ] **Step 1: Write the failing tests** — `test_lee_todo_del_entorno` (con `CODIGO_GRUPO`, `ADMIN_PASSWORD`,
  `DATABASE_URL`, `PORT=9000`, `LIMITE_TRAFICO_GB=7`, `CORTE_TRAFICO=0.9`, `AVISO_TRAFICO=0.7` → `limite_trafico ==
  7_000_000_000`, `corte_trafico == 0.9`…); `test_sin_base_de_datos_es_none`; `test_faltan_obligatorias`
  (`CODIGO_GRUPO` y `ADMIN_PASSWORD`, cada una con su mensaje, sin el valor); `test_claves_cortas` (7 caracteres →
  `ErrorConfig` que dice "al menos 8"); `test_porcentajes_invalidos` (`CORTE_TRAFICO=1.5`, `AVISO_TRAFICO=0.99` con corte
  0.95 → error: el aviso tiene que ser menor que el corte); `test_variables_viejas_no_existen` (`MASTER_PASSWORD` sola no
  alcanza).
- [ ] **Step 2: Run** `.venv/bin/pytest relay/tests/test_relay_config.py -v` → FAIL.
- [ ] **Step 3: Implement** `desde_entorno` con esas reglas (porcentajes entre 0 y 1, aviso < corte; GB enteros o con
  decimales).
- [ ] **Step 4: Run** → PASS (los demás tests del relay van a fallar hasta la Task 8: es esperado; correr solo este archivo).
- [ ] **Step 5: Commit** — "Relay: configuración del sitio central (código del grupo, administración, base y tráfico)".

### Task 2: El almacén (interfaz y memoria)

**Files:**
- Create: `relay/cassette_relay/almacen.py`
- Test: `relay/tests/test_relay_almacen.py` (tests de contrato, parametrizados por implementación)

**Interfaces:**
- Produces (todo `async` salvo los dataclasses):
  - `@dataclass(frozen=True) Cuenta(id: int, usuario: str, nombre: str, sesiones_desde: int)`
  - `@dataclass(frozen=True) Pc(id: int, cuenta_id: int, nombre: str, publica: bool)`
  - `@dataclass(frozen=True) EmisoraGuardada(cuenta_id: int, nombre: str, version: str, catalogo: dict,
    agenda: dict | None, agenda_version: str | None, icono: tuple[str, str, bytes] | None)` (icono = versión, tipo, bytes)
  - `class Almacen(Protocol)`: `crear_cuenta(usuario, nombre) -> Cuenta | None` (None si el usuario existe),
    `cuentas() -> list[Cuenta]`, `borrar_cuenta(cuenta_id)` (borra en cascada PCs, links y emisoras),
    `cerrar_sesiones(cuenta_id, desde: int)`, `agregar_pc(cuenta_id, nombre, huella, publica) -> Pc`, `pcs() -> list[tuple[Pc, str]]`
    (cada PC con su huella), `borrar_pc(pc_id)`, `guardar_link(huella, tipo, cuenta_id, vence: float)`,
    `usar_link(huella, tipo, ahora: float) -> int | None` (devuelve la cuenta y lo borra; vencido o de otro tipo → None),
    `reemplazar_cadena(cuenta_id, version, emisoras: list[dict])` (cada dict `{"nombre", "catalogo"}`: borra las que ya no
    están y conserva agenda e icono de las que siguen), `guardar_agenda(cuenta_id, nombre, agenda, version)`,
    `guardar_icono(cuenta_id, nombre, version, tipo, datos)`, `emisoras() -> list[EmisoraGuardada]`,
    `version_cadena(cuenta_id) -> str | None`, `llave_sesiones() -> bytes` (32 bytes al azar, creada la primera vez y
    siempre la misma después), `sumar_trafico(mes: str, bytes_: int) -> int` (total del mes), `trafico(mes) -> int`,
    `cerrar()`.
  - `class AlmacenMemoria` que la cumple.

- [ ] **Step 1: Write the failing tests** — fixture `almacen` parametrizada con `["memoria"]` (la Task 3 agrega
  `"postgres"`). Tests: `test_cuenta_unica_por_usuario`, `test_borrar_cuenta_borra_todo_lo_suyo`,
  `test_pcs_con_su_huella`, `test_link_se_usa_una_vez` (segundo `usar_link` → None), `test_link_vencido_o_de_otro_tipo`,
  `test_reemplazar_cadena_conserva_agenda_e_icono_de_las_que_siguen` y borra las que no,
  `test_llave_sesiones_estable`, `test_trafico_suma_por_mes`.
- [ ] **Step 2: Run** `.venv/bin/pytest relay/tests/test_relay_almacen.py -v` → FAIL.
- [ ] **Step 3: Implement** `almacen.py` (dicts en memoria, ids crecientes).
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — "Relay: almacén del sitio central (interfaz y versión en memoria)".

### Task 3: El almacén en Postgres

**Files:**
- Create: `relay/cassette_relay/almacen_pg.py`, `scripts/postgres-de-prueba.sh`
- Modify: `relay/requirements.txt` (agrega `asyncpg==0.30.0`), `pyproject.toml` (`dev` suma `asyncpg==0.30.0`),
  `relay/tests/test_relay_almacen.py` (la fixture suma `"postgres"`)

**Interfaces:**
- Consumes: el protocolo `Almacen` de la Task 2.
- Produces: `AlmacenPostgres.conectar(dsn: str) -> AlmacenPostgres` (classmethod async): crea el pool con
  `statement_cache_size=0` (anda detrás de cualquier pooler), `min_size=1`, `max_size=4`, y crea las tablas con
  `CREATE TABLE IF NOT EXISTS`: `cuentas(id bigserial pk, usuario text unique, nombre, sesiones_desde bigint)`,
  `pcs(id bigserial pk, cuenta_id → cuentas on delete cascade, nombre, huella text unique, publica bool)`,
  `links(huella text pk, tipo, cuenta_id → cuentas on delete cascade, vence double precision)`,
  `emisoras(cuenta_id → cuentas on delete cascade, nombre, version, catalogo jsonb, agenda jsonb, agenda_version,
  icono_version, icono_tipo, icono bytea, primary key (cuenta_id, nombre))`, `versiones_cadena(cuenta_id pk → cuentas
  on delete cascade, version)`, `ajustes(clave text pk, valor bytea)`, `trafico(mes text pk, bytes bigint)`.
- `scripts/postgres-de-prueba.sh`: levanta (o reusa) el contenedor `cassette-pg-test` con `postgres:16-alpine` en
  `127.0.0.1:55432` (usuario y clave `cassette`) e imprime el DSN `postgresql://cassette:cassette@127.0.0.1:55432/cassette`.

- [ ] **Step 1: Write the failing test** — la fixture con `"postgres"`: si no está `CASSETTE_TEST_PG` (el DSN), ese caso
  se saltea con `pytest.skip("sin CASSETTE_TEST_PG: correr scripts/postgres-de-prueba.sh")`; si está, borra las tablas
  antes de cada test. Más `test_reconectar_conserva_los_datos` (cerrar y volver a `conectar` con el mismo DSN).
- [ ] **Step 2: Run** `scripts/postgres-de-prueba.sh` y `CASSETTE_TEST_PG=… .venv/bin/pytest relay/tests/test_relay_almacen.py -v` → FAIL.
- [ ] **Step 3: Implement** `almacen_pg.py` (`usar_link` con `DELETE … RETURNING` dentro de una transacción; `sumar_trafico`
  con `INSERT … ON CONFLICT DO UPDATE … RETURNING`; `llave_sesiones` con `INSERT … ON CONFLICT DO NOTHING` y relectura).
- [ ] **Step 4: Run** el mismo comando → PASS en las dos implementaciones; sin la variable, pasan las de memoria y se
  saltean las de Postgres.
- [ ] **Step 5: Commit** — "Relay: almacén en Postgres (asyncpg) y base de prueba en Docker".

### Task 4: Cuentas, links y sesiones

**Files:**
- Create: `relay/cassette_relay/intentos.py`, `relay/cassette_relay/cuentas.py`
- Delete: `relay/cassette_relay/acceso.py`, `relay/tests/test_relay_acceso.py`
- Test: `relay/tests/test_relay_intentos.py`, `relay/tests/test_relay_cuentas.py`

**Interfaces:**
- Consumes: `Almacen`, `Cuenta`, `Pc` (Task 2); `Ajustes` (Task 1).
- Produces:
  - `Intentos(reloj=time.time, max_fallos=5, ventana=60.0, bloqueo=60.0)`: `bloqueado() -> bool`, `fallo() -> None`
    (la lógica de hoy de `Acceso.probar`, aparte). Uno compartido para registro, links y administración.
  - `usuario_valido(texto: str) -> bool`: `^[a-z0-9](?:[a-z0-9-]{1,30}[a-z0-9])$` (3 a 32) y no está en
    `RESERVADOS = {"api", "casa", "admin", "web", "entrar", "asociar", "salud", "favicon.ico", "manifest.webmanifest",
    "sw.js"}`.
  - `class ErrorCuenta(Exception)` con `.status: int` y `.texto: str`.
  - `Cuentas(almacen, ajustes, reloj=time.time)`, todo async salvo lo marcado:
    `cargar()` (cuentas, PCs con huella, llave de sesiones a memoria); `registrar(codigo, usuario, nombre, nombre_pc)
    -> tuple[Cuenta, Pc, str]` (el str es el token de la PC, `secrets.token_urlsafe(32)`; la PC nace con `publica=True`;
    código mal → `ErrorCuenta(401, "código del grupo incorrecto")` y cuenta un fallo; bloqueado → 429; usuario inválido →
    400; tomado → 409); `link(tipo: Literal["web", "pc"], cuenta_id) -> str` (token de 24 bytes, huella al almacén, vence
    en `ajustes.vence_link`); `asociar(token_link, nombre_pc) -> tuple[Cuenta, Pc, str]` (`publica=False`; link mal →
    `ErrorCuenta(401, "el link no vale o ya venció")` y cuenta un fallo); `entrar(token_link) -> Cuenta | None` (link
    tipo `"web"`); `pc_de_token(token) -> Pc | None` (sync, en memoria); `cuenta(cuenta_id) -> Cuenta | None` (sync);
    `por_usuario(usuario) -> Cuenta | None` (sync); `pcs_de(cuenta_id) -> list[Pc]` (sync); `sesion(cuenta) -> str` (sync:
    `f"{id}.{emitida}.{vence}.{firma}"`, HMAC-SHA256 con la llave del almacén); `cuenta_de_sesion(valor) -> Cuenta | None`
    (sync: firma, vencimiento y `emitida >= cuenta.sesiones_desde`); `cerrar_sesiones(cuenta_id)` (pone
    `sesiones_desde = ahora`); `borrar(cuenta_id)`; `borrar_pc(pc_id)`; `escuchar_bajas(funcion: Callable[[set[int]],
    None])` (sync: avisa los ids de PC que dejaron de valer, para cortarlas).

- [ ] **Step 1: Write the failing tests** (con `AlmacenMemoria` y un reloj falso): `test_registro_con_codigo`,
  `test_codigo_incorrecto_cuenta_fallos_y_bloquea` (5 fallos → el 6.º, aunque sea correcto, es 429; a los 60 s vuelve),
  `test_usuarios_reservados_e_invalidos` (`"Api"`, `"api"`, `"ab"`, `"-juan"`, `"juan perez"`, `"sw.js"` → 400),
  `test_usuario_tomado`, `test_token_de_pc_se_guarda_solo_como_huella` (el almacén no contiene el token),
  `test_asociar_pc_con_link` (`publica is False`), `test_link_es_de_un_solo_uso`, `test_link_vence_a_los_10_minutos`,
  `test_link_web_no_sirve_para_asociar`, `test_sesion_valida_180_dias`, `test_sesion_falsificada_o_vencida`,
  `test_cerrar_sesiones_invalida_las_anteriores` (y una nueva sí vale), `test_borrar_cuenta_avisa_sus_pcs`,
  `test_cargar_desde_el_almacen` (un `Cuentas` nuevo sobre el mismo almacén reconoce tokens y sesiones).
- [ ] **Step 2: Run** `.venv/bin/pytest relay/tests/test_relay_intentos.py relay/tests/test_relay_cuentas.py -v` → FAIL.
- [ ] **Step 3: Implement** `intentos.py` y `cuentas.py`; comparar huellas con `hmac.compare_digest`; `_bytes` con
  `surrogatepass` como hoy en `acceso.py`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — "Relay: cuentas con registro por código del grupo, PCs con token, links de un solo uso y sesiones".

### Task 5: Receptores (cada PC conectada)

**Files:**
- Create: `relay/cassette_relay/receptores.py` (sale de `casa.py`)
- Delete: `relay/cassette_relay/casa.py`, `relay/tests/test_relay_casa.py`
- Modify: `relay/cassette_relay/oyentes.py` (sin `MAESTRA` ni `cortar_fuera`; `Oyente.id` pasa a ser el id de la cuenta
  que escucha; suma `cortar_todos()`), `relay/tests/test_relay_oyentes.py`
- Test: `relay/tests/test_relay_receptores.py`

**Interfaces:**
- Consumes: `Cuentas.pc_de_token`, `Cuentas.escuchar_bajas` (Task 4); `Oyentes` de hoy; `PROTOCOLO`, `CALIDADES`.
- Produces:
  - `Receptor`: `pc: Pc`, `oyentes: Oyentes` (propios), `estado: dict | None`, `en_linea: bool`, `conectado_desde: float`,
    `async orden(tipo, **campos) -> tuple[int, dict]` (igual que `Casa.orden` hoy).
  - `Receptores(ajustes, cuentas, cadenas, reloj=time.monotonic)`; handlers aiohttp `control(request)`,
    `audio(request)`, `subir_icono(request)`; `de_cuenta(cuenta_id) -> list[Receptor]`; `elegido(cuenta_id) -> Receptor
    | None` (el que tiene `estado["oyentes"] > 0`; si no, el último que se conectó); `async cerrar()`.
  - **Protocolo 2, lado del sitio** (todo con `Authorization: Bearer <token de la PC>`; token desconocido → 401 antes del
    WebSocket):
    - PC → sitio: `hola {protocolo: 2, calidades}`; `estado {seq, encendida, estacion, pista, estaciones, fuente,
      segundo, oyentes, iconos: {emisora: versión}}`; `cadena {version, emisoras}` y `agenda {emisora, version,
      corrimiento, pedidos}` (Task 6); `resultado {id, ok, error?}`; `latido`.
    - sitio → PC: al `hola`, `bienvenida {usuario, publica, hora: <epoch float>, cadena: <versión guardada o null>,
      agendas: {emisora: versión}}` y enseguida `demanda {calidades}`; `pedir_icono {estacion}`; `sintonizar
      {id, estacion}`, `siguiente {id}`, `anterior {id}`. `hola` con otro protocolo → se cierra con un error en el log.
    - Control: una conexión vigente por PC (una nueva cierra la anterior); mensaje máximo **16 MB** (un catálogo grande).
    - Audio `GET /casa/audio?calidad=K`: reparte a los `oyentes` de **ese** receptor. (El tráfico se cuenta donde se
      escribe a cada oyente, en `/api/escuchar`: Task 8.)
    - `PUT /casa/icono/<emisora>?v=`: solo de la PC que publica y para emisoras de su cadena (Task 6 guarda).
    - PC dada de baja (`escuchar_bajas`): se cierran su control y su audio, y sus oyentes se cortan.

- [ ] **Step 1: Write the failing tests** (`RelayEnHilo` recién se adapta en la Task 8: acá, `aiohttp.test_utils.TestServer`
  con un `Receptores` armado a mano sobre `Cuentas` + `AlmacenMemoria`, y `cadenas` como doble simple):
  `test_token_desconocido_401`, `test_hola_recibe_bienvenida_y_demanda`, `test_protocolo_viejo_se_corta`,
  `test_dos_pcs_de_la_misma_cuenta_son_dos_receptores`, `test_control_nuevo_reemplaza_al_viejo`,
  `test_orden_llega_y_vuelve_su_resultado` (y 503 sin control, 504 sin respuesta),
  `test_audio_va_solo_a_los_oyentes_de_ese_receptor`, `test_elegido_prefiere_el_que_tiene_oyentes`,
  `test_pc_borrada_se_desconecta`.
- [ ] **Step 2: Run** `.venv/bin/pytest relay/tests/test_relay_receptores.py relay/tests/test_relay_oyentes.py -v` → FAIL.
- [ ] **Step 3: Implement** `receptores.py` reusando la lógica de `casa.py` (`_Control`, `_fallar_ordenes`, el pedido de
  logos con vencimiento) pero con un `Receptor` por PC.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — "Relay: receptores, una conexión por PC con sus oyentes (protocolo 2)".

### Task 6: Cadenas publicadas

**Files:**
- Create: `relay/cassette_relay/cadenas.py`
- Modify: `relay/cassette_relay/receptores.py` (pasa `cadena`, `agenda` y los logos a `Cadenas`)
- Test: `relay/tests/test_relay_cadenas.py`

**Interfaces:**
- Consumes: `Almacen` (`reemplazar_cadena`, `guardar_agenda`, `guardar_icono`, `emisoras`, `version_cadena`).
- Produces:
  - `validar_cadena(mensaje: dict) -> list[dict] | None`: `version` str no vacía; `emisoras` lista de hasta 100, nombres
    únicos (no vacíos, hasta 100 caracteres), cada una `{"nombre", "dj": {"voz": str, "idioma": str}, "temas": [...]}` con
    hasta 10 000 temas `{"uri": "spotify:track:…", "duracion": >0, "titulo", "artista", "cancion", "album", "isrc"}`
    (los tres últimos pueden ser null). Devuelve las emisoras como `{"nombre", "catalogo": {"dj", "temas"}}`.
  - `validar_agenda(mensaje) -> dict | None`: `emisora`, `version`, `corrimiento` (número), `pedidos` (lista de hasta 50
    `{"inicio": número, "tema": <tema como arriba>}`).
  - `Cadenas(almacen)`: `async cargar()`; `async publicar(cuenta_id, mensaje) -> bool`; `async agenda(cuenta_id, mensaje)
    -> bool` (de una emisora que está en la cadena); `async poner_icono(cuenta_id, nombre, version, tipo, datos) -> bool`;
    `versiones(cuenta_id) -> dict` (`{"cadena": str | None, "agendas": {emisora: versión}}`, para la `bienvenida`);
    `icono(cuenta_id, nombre) -> tuple[str, str, bytes] | None`; `emisoras_de(cuenta_id) -> list[EmisoraGuardada]`;
    `nombres_de(cuenta_id) -> list[str]`. Todo en memoria además de la base: leer no consulta Postgres.
  - En `Receptores`: `cadena` y `agenda` de una PC con `publica=False` se ignoran con un aviso en el log; un mensaje
    inválido se ignora con aviso y no corta la conexión.

- [ ] **Step 1: Write the failing tests**: `test_publicar_guarda_y_sobrevive_a_un_cargar_nuevo`,
  `test_cadena_invalida_no_toca_lo_guardado` (URI que no es de Spotify, 101 emisoras, nombre repetido, duración 0),
  `test_agenda_de_emisora_que_no_esta`, `test_icono_solo_de_emisoras_de_la_cadena`,
  `test_pc_que_no_publica_no_cambia_la_cadena` (por `Receptores`), `test_reconexion_no_resube_lo_que_no_cambio`
  (la `bienvenida` trae la versión guardada de la cadena y de cada agenda).
- [ ] **Step 2: Run** `.venv/bin/pytest relay/tests/test_relay_cadenas.py -v` → FAIL.
- [ ] **Step 3: Implement** `cadenas.py` y la conexión en `receptores.py`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — "Relay: cadenas publicadas, con agenda y logo de cada emisora guardados en la base".

### Task 7: Tráfico del mes y corte al 95 %

**Files:**
- Create: `relay/cassette_relay/trafico.py`
- Test: `relay/tests/test_relay_trafico.py`

**Interfaces:**
- Consumes: `Almacen.sumar_trafico`, `Almacen.trafico`; `Ajustes.limite_trafico`, `corte_trafico`, `aviso_trafico`.
- Produces: `Trafico(almacen, ajustes, reloj=time.time, guardar_cada_bytes=50_000_000, guardar_cada_segundos=60.0)`:
  `async cargar()`; `sumar(n: int) -> None` (sync, en memoria; si toca guardar, agenda la escritura sin esperarla);
  `async guardar()` (suma lo pendiente; si falla, lo deja pendiente y lo reintenta en la próxima); `cortado() -> bool`
  (`usado >= limite × corte`); `estado() -> dict` (`{"usado", "limite", "aviso": usado >= limite × aviso, "cortado"}`);
  el mes es `time.strftime("%Y-%m", time.gmtime(reloj()))` y al cambiar de mes el contador vuelve a 0.

- [ ] **Step 1: Write the failing tests**: `test_suma_y_guarda_por_lotes`, `test_aviso_al_80_y_corte_al_95` (con
  `limite_trafico=1000`), `test_cambio_de_mes_reinicia`, `test_cargar_retoma_el_mes`,
  `test_falla_al_guardar_no_corta_ni_pierde_bytes` (un almacén que falla una vez: `estado()["usado"]` no baja y el
  próximo `guardar()` manda todo).
- [ ] **Step 2: Run** `.venv/bin/pytest relay/tests/test_relay_trafico.py -v` → FAIL.
- [ ] **Step 3: Implement** `trafico.py`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — "Relay: contador de tráfico del mes con aviso al 80 % y corte al 95 %".

### Task 8: API del sitio, aplicación y despliegue

**Files:**
- Modify: `relay/cassette_relay/api.py` (reescrito), `relay/cassette_relay/app.py`, `relay/cassette_relay/__main__.py`,
  `relay/Dockerfile` (sin cambios de fondo; solo el comentario de las variables), `relay/README.md`
- Modify: `relay/tests/ayudas_relay.py` (`RelayEnHilo` con `CODIGO`, `ADMIN`, `AlmacenMemoria`; ayuda
  `registrar(relay, usuario, nombre_pc="pc") -> str` que devuelve el token), `relay/tests/test_relay_api.py` (reescrito),
  `relay/tests/test_relay_main.py`
- Test: los dos de arriba

**Interfaces:**
- Consumes: `Cuentas`, `Receptores`, `Cadenas`, `Trafico`, `Intentos`.
- Produces: `crear_app(ajustes, almacen, web_dir=None) -> web.Application` (carga cuentas, cadenas y tráfico en
  `on_startup`; guarda el tráfico y cierra el almacén en `on_shutdown`). `__main__`: con `DATABASE_URL`,
  `AlmacenPostgres.conectar`; sin ella, `AlmacenMemoria` y un aviso en el log ("sin DATABASE_URL: todo queda en memoria
  y se pierde al reiniciar"). Rutas:

| Ruta | Quién | Qué |
|---|---|---|
| `POST /api/registro` `{codigo, usuario, nombre, pc}` | cualquiera | 201 `{token, usuario, publica: true}`; 400/401/409/429 |
| `POST /api/asociar` `{link, pc}` | cualquiera | 201 `{token, usuario, publica: false}`; 401/429 |
| `GET /entrar/<link>` | cualquiera | link web válido → cookie `sesion` y 303 a `/`; si no, 303 a `/?entrar=vencido` |
| `POST /api/salir` | sesión | 204 y borra la cookie |
| `GET /api/estado` | sesión | `{usuario, nombre, receptor: {pc, nombre, en_linea, visto_hace, radio} \| null, receptores: [...], calidades, trafico: Trafico.estado()}` |
| `POST /api/sintonizar` `{estacion}`, `/api/siguiente`, `/api/anterior` | sesión | orden al receptor elegido (o `?pc=<id>`); 503 sin receptor en línea |
| `GET /api/escuchar?calidad=K` | sesión | MP3 del receptor elegido; **503 `{"error": "se terminó el audio de este mes"}` con el tráfico cortado**; cada escritura suma al `Trafico` |
| `GET /api/icono/<usuario>/<emisora>?v=` | sesión | logo publicado; cache inmutable con la versión, como hoy |
| `POST /api/links/pc` | sesión | `{url: "<sitio>/asociar/<token>"}` (para sumar o recuperar una PC) |
| `DELETE /api/pcs/<id>` | sesión | desasocia una PC de la cuenta (la corta en el acto) |
| `POST /casa/link-web` | token de PC | `{url: "<sitio>/entrar/<token>"}` |
| `GET /casa/cuenta` | token de PC | `{usuario, nombre, pc, publica, pcs: [{id, nombre, publica}]}` |
| `POST /casa/cerrar-sesiones` | token de PC | 204 |
| `DELETE /casa/cuenta` | token de PC | 204; borra la cuenta y corta sus PCs |
| `GET /admin/cuentas` | `Bearer ADMIN_PASSWORD` | `[{usuario, nombre, pcs}]` |
| `DELETE /admin/cuentas/<usuario>` | admin | 204 |
| `POST /admin/cuentas/<usuario>/link-pc` | admin | `{url}` |
| `GET /salud` | cualquiera | `ok` |

  `<sitio>` sale de `X-Forwarded-Proto` + `Host` del pedido. Las rutas `/api/` y `/casa/` y `/admin/` que no son de
  registro piden su credencial; los fallos de admin y de links cuentan en el mismo `Intentos`. Pedidos JSON con
  `Content-Type: application/json` y cuerpo de hasta 4 KB (como hoy). La cookie: `HttpOnly`, `SameSite=Lax`, `Path=/`,
  `Max-Age` de 180 días y `Secure` con HTTPS, como hoy.

- [ ] **Step 1: Write the failing tests** (`RelayEnHilo`): `test_registro_y_cuenta_desde_la_pc`,
  `test_entrar_por_link_pone_la_sesion`, `test_link_vencido_redirige_con_aviso`, `test_estado_sin_receptor`,
  `test_orden_va_al_receptor_elegido`, `test_escuchar_corta_con_el_trafico_cortado`,
  `test_escuchar_suma_trafico`, `test_sumar_pc_con_link_de_la_web`, `test_borrar_cuenta_corta_sus_pcs`,
  `test_admin_borra_y_emite_link` (y 401 con otra clave, 429 tras 5 fallos), `test_icono_por_usuario_y_emisora`,
  `test_sin_sesion_401`; en `test_relay_main.py`: `test_sin_database_url_avisa_y_usa_memoria`.
- [ ] **Step 2: Run** `.venv/bin/pytest relay/tests -v` → FAIL en los nuevos.
- [ ] **Step 3: Implement** `api.py`, `app.py`, `__main__.py`; actualizar `relay/README.md` (variables nuevas, Neon como
  base sugerida con su DSN y `?sslmode=require`, `scripts/postgres-de-prueba.sh` para probar en local, rutas de
  administración con `curl`).
- [ ] **Step 4: Run** `.venv/bin/pytest relay/tests -v` → PASS (todos los del relay).
- [ ] **Step 5: Commit** — "Relay: API del sitio central (registro, links, sesiones, receptor elegido, administración)".

### Task 9: La cuenta del lado de la PC

**Files:**
- Create: `src/cassette_fm/cuenta.py`
- Modify: `src/cassette_fm/config.py` (borra `ConfigNube`, `Config.nube`, `_leer_nube`, `Rutas.nube_token`,
  `Rutas.claves`; suma `Rutas.cuenta` → `cuenta.json` y `Rutas.cuenta_token` → `cuenta.token`, junto a `config.toml`;
  una tabla `[nube]` en `config.toml` da `ErrorConfig("… la sección [nube] ya no existe: registrá esta PC con
  `cassette registrar`")`), `src/cassette_fm/cli.py` (borra `nube` y `claves`; suma `registrar`, `web`, `cuenta`, `admin`)
- Delete: `src/cassette_fm/claves.py`, `tests/test_claves.py`
- Test: `tests/test_cuenta.py`, `tests/test_cli.py`, `tests/test_config.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) CuentaLocal(sitio: str, usuario: str, pc: int, publica: bool)`; `sitio` es
    `https://host[:puerto]` (o `http://` solo contra `localhost`/`127.0.0.1`).
  - `class ErrorCuenta(Exception)` (mensaje para el usuario, sin token).
  - `registrar(sitio, codigo, usuario, nombre, nombre_pc, rutas, pedir=urllib.request.urlopen) -> CuentaLocal`;
    `asociar(link: str, nombre_pc, rutas, pedir=…) -> CuentaLocal` (el link trae el sitio: `https://host/asociar/<token>`);
    `leer(rutas) -> tuple[CuentaLocal, str] | None` (cuenta y token); `pedir_link_web(rutas, pedir=…) -> str`;
    `cerrar_sesiones(rutas, pedir=…)`; `borrar(rutas, pedir=…)` (borra en el sitio y los dos archivos);
    `url_puente(sitio) -> str` (`https` → `wss`, `http` → `ws`). Archivos con modo 600 y escritura atómica (como
    `lan_acceso._escribir`). Errores HTTP del sitio → `ErrorCuenta` con el `error` del JSON.
  - CLI: `cassette registrar SITIO [--usuario U] [--nombre N] [--pc NOMBRE]` (pide el código del grupo con `getpass`; sin
    `--usuario`, lo pregunta; `--pc` por defecto el hostname) y `cassette registrar --link LINK [--pc NOMBRE]` (si la PC
    tiene emisoras de Spotify, avisa: "esta PC queda como receptor: sus emisoras no se publican"); `cassette web` (pide el
    link y lo muestra; si está `qrencode`, también el QR con `qrencode -t ANSIUTF8`); `cassette cuenta` (sitio, usuario,
    PCs, si esta publica y si el puente está conectado), `cassette cuenta --cerrar-sesiones`, `cassette cuenta --borrar`
    (pregunta antes, como `cassette borrar`); `cassette admin SITIO listar|borrar USUARIO|link USUARIO` (la clave con
    `getpass` o `CASSETTE_ADMIN`). Si ya hay una cuenta, `registrar` se niega y dice cómo borrarla.

- [ ] **Step 1: Write the failing tests** (con un `pedir` falso; nada de red): `test_registrar_guarda_cuenta_y_token_600`,
  `test_registrar_error_del_sitio` (409 → `ErrorCuenta("ese nombre de usuario ya está tomado")`),
  `test_asociar_desde_el_link`, `test_link_mal_formado`, `test_sitio_http_solo_local`, `test_borrar_borra_los_archivos`;
  en `test_cli.py`: `test_registrar_pide_el_codigo_sin_eco`, `test_registrar_con_cuenta_existente_se_niega`,
  `test_web_muestra_el_link`, `test_comandos_viejos_no_existen` (`nube`, `claves`); en `test_config.py`:
  `test_seccion_nube_da_error`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_cuenta.py tests/test_cli.py tests/test_config.py -v` → FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — "PC: cuenta del sitio central (registrar, asociar, link para la web, administración); se van la nube y las claves".

### Task 10: Publicación y puente del protocolo 2

**Files:**
- Create: `src/cassette_fm/publicacion.py`, `src/cassette_fm/puente_sitio.py` (sale de `puente_nube.py`)
- Delete: `src/cassette_fm/puente_nube.py`, `tests/test_puente_nube.py`
- Modify: `src/cassette_fm/servicio.py` (`iniciar_nube` → `iniciar_sitio`), `src/cassette_fm/api.py` (`extra_estado` con
  `"sitio"` en vez de `"nube"`)
- Test: `tests/test_publicacion.py`, `tests/test_puente_sitio.py`, `tests/test_servicio.py`

**Interfaces:**
- Consumes: `cuenta.leer`, `cuenta.url_puente` (Task 9); `Radio.estaciones()`, `Radio.estado()`, `agenda_de`
  (`radio.py`); `Catalogo.configuracion_dj(nombre)` y `Catalogo.iconos`; `version_logo`, `estado_publico` (`lan_server.py`).
- Produces:
  - `publicacion.cadena(estaciones: list[Estacion], dj_de: Callable[[str], ConfigDJ]) -> dict` → `{"version", "emisoras"}`
    con solo las de `fuente == "spotify"`, temas en el orden de la emisora (el que guarda `CatalogoSpotify`) y `"dj":
    {"voz", "idioma"}`; `version` = SHA-256 del JSON canónico (`sort_keys=True`) de `emisoras`.
  - `publicacion.agendas(estaciones) -> dict[str, dict]` → por emisora de Spotify `{"version", "corrimiento", "pedidos":
    [{"inicio", "tema"}]}` a partir de `agenda_de`, con la misma regla de versión.
  - `PuenteSitio(radio, difusores, sitio: str, token: Callable[[], str], publica: bool, dj_de, conectar=connect, …)`: el
    `PuenteNube` de hoy sin claves y con el protocolo 2 (Task 5): al recibir `bienvenida` guarda `hora - time.time()`
    como `desfase_reloj` (para el plan 2) y, si `publica`, manda `cadena` si su versión difiere de la que tiene el sitio y
    cada `agenda` cuya versión difiere; después, cada vez que cambian (revisándolas con cada cambio de la radio y como mucho
    cada 5 s). Una PC que no publica no manda ni `cadena` ni `agenda`. 401 → error "el sitio no reconoce esta PC:
    registrala con `cassette registrar`" y espera larga, como hoy. El `estado` **lleva `oyentes`** (hoy
    `mensaje_estado` lo saca; el sitio lo necesita para elegir el receptor y, en el plan 2, para la presencia).
    `info()` suma `usuario` y `publica`.
  - `servicio.iniciar_sitio(config, rutas, radio, router, difusores, dj_de, crear_puente=None) -> tuple[cerrar, info] |
    None`: arranca si hay cuenta (`cuenta.leer`) y bus de audio; sin cuenta no hace nada.

- [ ] **Step 1: Write the failing tests**: `test_cadena_solo_spotify_y_version_estable` (el mismo contenido da la misma
  versión; un tema distinto, otra), `test_agendas_con_pedidos`; en `test_puente_sitio.py` (contra el **relay real** en
  hilo, con `RelayEnHilo` importado de `relay/tests/ayudas_relay.py` como hoy hace `test_relay_punta_a_punta.py`):
  `test_publica_cadena_y_agendas_al_conectar`, `test_no_resube_lo_que_el_sitio_ya_tiene` (reconectar),
  `test_cambio_de_agenda_se_publica`, `test_pc_que_no_publica_no_manda_cadena`, `test_orden_del_sitio_sintoniza`,
  `test_audio_por_demanda` (como hoy), `test_token_rechazado_avisa`; en `test_servicio.py`: `test_sin_cuenta_no_hay_puente`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_publicacion.py tests/test_puente_sitio.py tests/test_servicio.py -v` → FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — "PC: publicación de la cadena y puente del protocolo 2 al sitio central".

### Task 11: Web mínima, punta a punta y documentación

**Files:**
- Modify: `relay/web/index.html` (sin formulario de clave: si `/api/estado` da 401, muestra "Entrá con el link que te da
  `cassette web` en tu PC"; con `?entrar=vencido`, "Ese link ya se usó o venció: pedí otro con `cassette web`"; en el
  menú, "Sumar una PC" muestra el link de `POST /api/links/pc` con un botón para copiarlo; sin receptor en línea, "Tu PC
  está apagada o desconectada"; con `trafico.cortado`, "Se terminó el audio de este mes"; los logos salen de
  `/api/icono/<usuario>/<emisora>`; desaparece todo lo de "clave solo para escuchar")
- Modify: `relay/tests/test_relay_punta_a_punta.py` (reescrito; los chequeos de la página van acá)
- Modify: `docs/setup.md`, `docs/uso.md`, `docs/configuracion.md`, `docs/arquitectura.md` (la sección "Nube: puente +
  relay" pasa a "El sitio central"), `docs/project-context.md` (una línea con el enlace a este plan y al diseño), `README.md`
  si menciona la nube o las claves
- Test: `relay/tests/test_relay_punta_a_punta.py`

**Interfaces:**
- Consumes: todo lo anterior.

- [ ] **Step 1: Write the failing test** `test_punta_a_punta_registro_publicacion_y_escucha`: relay real en hilo; una
  radio falsa con dos emisoras de Spotify y una de carpeta; `cuenta.registrar` contra el relay; `PuenteSitio` conectado;
  el sitio tiene la cadena con **dos** emisoras; `POST /casa/link-web` → `GET /entrar/<token>` da la cookie; con ella,
  `/api/estado` muestra el receptor en línea y `/api/sintonizar` cambia la emisora de la radio falsa; `/api/escuchar` trae
  bytes del difusor falso; se reinicia el relay sobre el **mismo** `AlmacenMemoria` y la cadena sigue ahí sin que la PC
  la vuelva a subir. Más `test_pagina_sin_formulario_de_clave` (el HTML no tiene `id="clave"` y sí el texto de
  `cassette web`).
- [ ] **Step 2: Run** `.venv/bin/pytest relay/tests/test_relay_punta_a_punta.py -v` → FAIL.
- [ ] **Step 3: Implement** los cambios de la página y la documentación (en `setup.md`: crear la base en Neon, cargar
  `DATABASE_URL`, `CODIGO_GRUPO` y `ADMIN_PASSWORD` en Render, y en cada PC `cassette registrar https://<sitio>`).
- [ ] **Step 4: Run** `.venv/bin/pytest -q` (todo el repo) → PASS, y con `CASSETTE_TEST_PG` también los de Postgres.
- [ ] **Step 5: Probar en real con el usuario**: desplegar en Render con una base de Neon, registrar esta PC, `cassette
  web` desde el celular, escuchar y cambiar de emisora; reiniciar el servicio de Render y ver que la cadena sigue.
- [ ] **Step 6: Commit** — "Sitio central: web sin claves, prueba punta a punta y documentación (plan 1)".
