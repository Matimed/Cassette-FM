# DJ compartido y pedidos del público: plan de implementación (CASSETTE-FM-svb2)

> **Para quien ejecuta:** se hace por grupos con subagentes livianos (memoria `ejecucion-de-planes-liviana`): un Sonnet
> por grupo con TDD y un commit por tarea, un revisor Sonnet por grupo y un Opus al final sobre toda la rama. Los pasos
> usan casillas (`- [ ]`).

**Objetivo:** que el sitio sea el árbitro de la agenda de cada emisora publicada (pedidos del público, saltos) y que cada
corte del DJ tenga una sola voz, fabricada por un oyente y oída por todos.

**Arquitectura:** etapa 1: las PCs mandan **operaciones** sobre la agenda; el sitio las aplica con funciones puras
(duplicadas de `agenda.py`) y reparte la agenda nueva a todos, el dueño incluido. Etapa 2: un **plan de cortes**
determinista que todas las PCs calculan igual; el sitio reserva cada corte para el primero que lo pide, firma la subida
del clip a R2 y reparte la voz lista.

**Tecnologías:** Python 3.12 (PC y sitio, aiohttp), Postgres (Neon), R2 por S3 firmado (`relay/cassette_relay/s3.py`),
mpv para la voz, el servicio DJ (`src/cassette_fm/dj/`), JS sin dependencias en la web.

**Diseño:** [`docs/superpowers/specs/2026-12-06-dj-compartido-design.md`](../specs/2026-12-06-dj-compartido-design.md).
Leelo antes que el plan: el plan argumenta desde ahí.

## Restricciones globales

- `PROTOCOLO` pasa de 3 a **4** en `src/cassette_fm/puente_sitio.py` y `relay/cassette_relay/config.py`, juntos. Sin
  convivencia de versiones (el sitio rechaza el 3 como hoy rechaza cualquier otro).
- El sitio **siempre** tiene R2 y la base (memoria `sitio-central-siempre-configurado`): nada de caminos «sin R2».
- Solo emisoras de **Spotify** tienen pedidos (las MP3, en CASSETTE-FM-5vpx).
- Tope: **un pedido pendiente por oyente y por emisora** (pendiente = sin terminar: suena o espera); el dueño, sin tope.
- Tope de duración de un pedido del público: **600 s**. `MAX_PEDIDOS = 50` sigue.
- `peticiones_publico` por emisora, **`true` por defecto**; en `estaciones.json` la clave es `"peticiones"`; en la cadena
  publicada, `"peticiones": bool`.
- El `de` de un pedido lo pone **el sitio** con el usuario de la cuenta que manda la operación, nunca la PC.
- Clip de voz: Ogg Opus, **≤ 512 KB**, en `voces/<cuenta_id_del_dueño>/<corte_id>.opus`. Se borra **10 min** después del
  corte. Las voces suman a los contadores de operaciones y salida de `Piezas` y no se firman si `piezas.cortado`.
- Ubicación del dueño publicada con **1 decimal** (`round(x, 1)`).
- Lo que llega de una PC se valida en el sitio (tipos, largos, números finitos, que la emisora exista y que quien opera
  la esté escuchando o sea el dueño). Textos al usuario y docs en español rioplatense.

## Foco de la revisión

1. **El reproductor que Soloist saltea** (`ReproductorSpotify._saltear_hasta`) cambia el corrimiento a mano: en una
   emisora compartida tiene que mandar `saltar`, o la próxima agenda del sitio le devuelve el tema que no carga y entra
   en un bucle. Test en la tarea 4.
2. **Dos PCs que calculan el plan de cortes desde instantes distintos** (una sintonizó hace una hora, otra recién) tienen
   que llegar a los mismos cortes en la misma ventana. Test en la tarea 7.
3. **La agenda del sitio que llega mientras el dueño acaba de ver empezar un pedido localmente** no puede hacer que el
   tema se re-sintonice dos veces (estática doble): con la misma lista de temas, `reacomodar` no vuelve a pedir el play.
   Test en la tarea 4.
4. **Un oyente con `peticiones` desactivadas y un pedido local** no reserva cortes ni toca voces de esa emisora hasta
   que su copia vuelve a coincidir con la del sitio. Test en la tarea 10.
5. **Una voz que llega tarde** (después de su `inicio_voz` más `minimo_restante_segundos`) no se toca, y una que llega
   para un corte que la agenda local ya no tiene, tampoco. Test en la tarea 10.

---

## Etapa 1 — La agenda compartida con árbitro en el sitio

### Grupo A (sitio)

### Tarea 1: Operaciones sobre la agenda, puras, en el sitio

**Archivos:**
- Crear: `relay/cassette_relay/agenda_compartida.py`
- Modificar: `relay/cassette_relay/cadenas.py` (`validar_agenda`: pedidos con `id` y `de` opcionales)
- Test: `relay/tests/test_relay_agenda_compartida.py`

**Interfaces:**
- Produce: `aplicar(agenda: dict, op: dict, de: str, ahora: float, catalogo: dict, es_dueno: bool) -> dict | str` —
  agenda nueva `{"corrimiento", "pedidos": [{"id", "inicio", "tema", "de"}]}` o un texto de rechazo
  (`"tope"`, `"largo"`, `"lleno"`, `"no_existe"`, `"invalida"`). `ahora` es el reloj del sitio.
- Produce: `OPERACIONES = ("pedido_encolado", "pedido_sacado", "pedido_empezo", "saltar")` y
  `validar_operacion(mensaje: object) -> dict | None` (limpia: `{"op", "usuario", "emisora", ...}` según el tipo).

Las operaciones (las mismas reglas de `src/cassette_fm/agenda.py`, reescritas sobre la forma dict; necesitás `_base` y
`secuencia` para `saltar`: copiá las funciones de `agenda.py` que hagan falta y anotá arriba que se mantienen iguales):
- `pedido_encolado {tema, inicio}`: agrega `{"id": secrets.token_hex(8), "inicio", "tema", "de"}`. Primero
  `plegar_vencidos(ahora)`. Rechaza `"tope"` si no es el dueño y ya hay un pedido suyo sin terminar (`inicio + duración > ahora`); `"largo"` si
  `tema.duracion > 600` y no es el dueño; `"lleno"` con 50 pedidos; `"invalida"` si `inicio < ahora - 30` o
  `inicio > ahora + 3600`.
- `pedido_sacado {id}`: lo saca si es de `de` (o lo saca el dueño) y todavía no empezó (`inicio > ahora`).
- `pedido_empezo {id, inicio}`: corrige el `inicio` del pedido (|cambio| ≤ 120 s, si no `"invalida"`).
- `saltar {en}`: como `agenda.saltar` (`|en - ahora| ≤ 30`).
- En todas, los pedidos vencidos se pliegan por su duración **nominal**.

- [ ] **Paso 1: tests que fallan.** Entre otros: `test_encolado_agrega_con_id_y_de`,
  `test_segundo_pendiente_del_mismo_oyente_rechaza_tope`, `test_el_dueno_no_tiene_tope`,
  `test_pedido_de_601_segundos_rechaza_largo`, `test_sacar_ajeno_no_se_puede`, `test_empezo_corrige_inicio`,
  `test_saltar_da_lo_mismo_que_agenda_saltar` (misma emisora y mismo `ahora` armados en las dos formas; el siguiente tema
  y el corrimiento coinciden), `test_vencidos_se_pliegan_por_duracion_nominal`, `test_validar_operacion_rechaza_basura`
  (nan, bool por número, textos largos, `op` desconocida).
- [ ] **Paso 2:** `cd relay && python -m pytest tests/test_relay_agenda_compartida.py -q` → fallan.
- [ ] **Paso 3:** implementar.
- [ ] **Paso 4:** los tests pasan; `python -m pytest -q` de `relay/` entero en verde.
- [ ] **Paso 5:** commit «Sitio: operaciones puras sobre la agenda compartida».

### Tarea 2: El sitio como autoridad de la agenda

**Archivos:**
- Modificar: `relay/cassette_relay/cadenas.py` (`Cadenas.operar`), `relay/cassette_relay/receptores.py` (mensaje
  `operacion`, reparto al dueño), `relay/cassette_relay/config.py` (`PROTOCOLO = 4`)
- Test: `relay/tests/test_relay_cadenas.py`, `relay/tests/test_relay_receptores.py`,
  `relay/tests/test_relay_punta_a_punta.py`

**Interfaces:**
- Consume: `agenda_compartida.aplicar`, `validar_operacion` (tarea 1).
- Produce: `Cadenas.operar(cuenta_dueno: int, nombre: str, op: dict, de: str, es_dueno: bool) -> dict | str` (async:
  aplica con el lock de la cuenta, guarda con `guardar_agenda` y versión `version(contenido)`, avisa `"agenda"`).
- Mensajes nuevos de la PC: `{"tipo": "operacion", "id", "op", "usuario" (dueño), "emisora", ...campos}` → respuesta
  `{"tipo": "operacion_hecha", "id", "ok", "error"?, "pedido"?: id}`.
- Empuje nuevo al dueño: `{"tipo": "agenda_propia", "emisora", "agenda"}` (a todas sus PCs que publican, salvo la que
  originó si ya la tiene igual: mandarla igual es más simple, la PC ignora la misma versión).

Reglas:
- Quien opera tiene que ser el dueño o estar sintonizado en esa emisora (`sintonia_de(receptor) == (usuario, emisora)`).
- Si la emisora tiene `"peticiones": false` en su catálogo, un no dueño no puede encolar (`"cerrada"`); `saltar` de un no
  dueño no vale nunca en el sitio (un oyente salta solo su copia, como hoy).
- El mensaje `agenda` entero de la PC que publica solo se acepta si el sitio **no tiene** agenda de esa emisora
  (migración y emisoras nuevas); si tiene, se ignora con un aviso al log.
- Tope de operaciones: 30 por minuto por receptor (ventana deslizante, como `intentos.py`); pasado, `"muchas"`.
- `validar_cadena` acepta `"peticiones"` (bool, por defecto `true` si falta) y lo guarda en el catálogo.

- [ ] **Paso 1: tests que fallan:** `test_oyente_sintonizado_encola_y_todos_reciben_agenda_ajena`,
  `test_el_dueno_recibe_agenda_propia`, `test_no_sintonizado_no_opera`, `test_peticiones_cerradas_rechaza_al_oyente`,
  `test_agenda_entera_solo_si_el_sitio_no_tiene`, `test_operaciones_de_mas_dan_muchas`, `test_protocolo_3_se_rechaza`,
  `test_de_lo_pone_el_sitio` (el mensaje trae `de: "otro"` y se guarda el usuario real). Punta a punta: dos PCs falsas
  (dueño y oyente), el oyente encola y el dueño recibe `agenda_propia` con el pedido.
- [ ] **Paso 2:** fallan. **Paso 3:** implementar. **Paso 4:** `relay/` entero en verde.
- [ ] **Paso 5:** commit «Sitio: la agenda de las emisoras publicadas se cambia con operaciones».

### Grupo B (PC)

### Tarea 3: La opción «Acepta peticiones del público»

**Archivos:**
- Modificar: `src/cassette_fm/emisoras.py` (`_CAMPOS` suma `"peticiones"`; `DefEmisora.peticiones: bool = True`),
  `src/cassette_fm/biblioteca.py` (`Estacion.peticiones: bool = True`), `src/cassette_fm/publicacion.py` (la cadena
  publica `"peticiones"`), `src/cassette_fm/emisora_nueva.py` (`crear(..., peticiones: bool = True)`),
  `src/cassette_fm/cli.py` (`cassette nueva --sin-peticiones` y `cassette peticiones <emisora> si|no`),
  `src/cassette_fm/asistente.py`, `src/cassette_fm/nueva_gtk.py`, el applet (`applet/cassette-fm@cassette-fm/applet.js` y `logic.js`, el formulario de nueva emisora),
  `relay/cassette_relay/emisoras_nuevas.py` (`pedido_de_creacion` acepta `peticiones`), `relay/web/index.html` (casilla
  en el formulario de crear emisora), `src/cassette_fm/puente_sitio.py` (`_crear_emisora` la pasa).
- Test: los de cada módulo (`tests/test_emisoras.py`, `tests/test_publicacion.py`, `tests/test_cli.py`,
  `tests/test_emisora_nueva.py`, `relay/tests/test_relay_emisoras_nuevas.py`, `relay/web/tests/social.test.mjs`).

Texto de la UI: casilla «Acepta peticiones del público», marcada. Ayuda corta: «Si está marcada, lo que encola un oyente
suena para todos». `cassette peticiones` imprime «"<emisora>": peticiones del público activadas|desactivadas» y la radio
lo toma con el rescan como cualquier cambio de `estaciones.json`.

- [ ] **Paso 1:** tests que fallan (por defecto `true`; `"peticiones": "si"` es un `ErrorConfig`; la cadena publica el
  campo; el comando cambia el JSON; el formulario web manda el campo; `test_checkbox_marcado_por_defecto` en JS).
- [ ] **Pasos 2-4:** fallan, implementar, suites de Python y JS en verde.
- [ ] **Paso 5:** commit «Emisoras: opción para aceptar peticiones del público».

### Tarea 4: La PC manda operaciones y toma la agenda del sitio

**Archivos:**
- Modificar: `src/cassette_fm/puente_sitio.py` (`PROTOCOLO = 4`; `operar(op: dict) -> None` en cola, sin esperar;
  empuje `agenda_propia`; las agendas enteras solo para emisoras que el sitio no tiene en `bienvenida.agendas`),
  `src/cassette_fm/radio.py` (`actualizar_propia(nombre: str, agenda: dict) -> None`; los ganchos que hoy cambian la
  agenda de una compartida mandan la operación), `src/cassette_fm/reproductor_spotify.py` (`_saltear_hasta` avisa
  un salto), `src/cassette_fm/ajenas.py` (pedidos de una ajena con peticiones: operación en vez de solo la copia)
- Test: `tests/test_puente_sitio.py`, `tests/test_radio.py`, `tests/test_reproductor_spotify.py`, `tests/test_ajenas.py`

**Interfaces:**
- Consume: los mensajes de la tarea 2.
- Produce: `Radio.operar_agenda: Callable[[dict], None] | None` (lo enchufa `servicio.py` al `puente.operar`; None sin
  sitio). `Radio.actualizar_propia(nombre, agenda)`. Pedido local con id: `Pedido` suma `id: str | None = None` y
  `de: str | None = None` (`agenda_de` y `aplicar_agendas` los guardan y leen).

Cuándo sale cada operación (solo si la emisora es compartida: propia publicada, o ajena con `peticiones` y Spotify):
- `al_encolado(pista, estacion, fin_actual)` → `pedido_encolado {tema, inicio: fin_actual}` (el tema con la forma de
  `publicacion._tema`).
- `al_desencolado(clave)` → `pedido_sacado {id}` del pedido encolado con esa clave (el id vuelve en `operacion_hecha`).
- Un pedido que empieza (`con_pedido`) → `pedido_empezo {id, inicio}` si ya tiene id; si no (el encolado se rechazó o
  no llegó), queda solo local como hoy.
- `Radio.saltar` en una propia compartida y `_saltear_hasta` → `saltar {en}`. En una ajena, `saltar` sigue local.
- El `plegar` medido queda local; no sale.
- Rechazo `"tope"`, `"largo"` o `"cerrada"`: el pedido queda solo en la copia local (la emisora pasa a «agenda local
  distinta», ver la tarea 10) y se deja un aviso: «Tu pedido en "<emisora>" suena solo para vos: <motivo>».
- Sin conexión con el sitio: la cola guarda hasta 50 operaciones y las manda después de la `bienvenida`.
- `agenda_propia` / `agenda_ajena` de una versión que ya se tiene: se ignora. Una nueva reemplaza `corrimiento` y
  `pedidos` (propia: `_reemplazar` + `reacomodar`, sin re-sintonizar si la lista de URIs no cambia).

- [ ] **Paso 1: tests que fallan:** `test_encolar_en_propia_compartida_manda_operacion`,
  `test_encolar_en_ajena_con_peticiones_manda_operacion`, `test_encolar_en_ajena_sin_peticiones_queda_local`,
  `test_rechazo_tope_deja_aviso_y_queda_local`, `test_saltear_por_falla_de_soloist_manda_saltar` (Foco 1),
  `test_agenda_propia_misma_lista_no_resintoniza` (Foco 3), `test_operaciones_en_cola_salen_tras_la_bienvenida`,
  `test_no_manda_agenda_entera_si_el_sitio_la_tiene`, `test_pedido_guarda_id_y_de`.
- [ ] **Pasos 2-4:** fallan, implementar, `uv run pytest -q` entero en verde (borrar el `uv.lock` que genere).
- [ ] **Paso 5:** commit «Radio: pedidos y saltos de las emisoras compartidas van al sitio».

### Tarea 5: Docs de la etapa 1

- [ ] `docs/uso.md`: la opción de peticiones, `cassette peticiones`, qué pasa con un pedido en una emisora ajena (para
  todos o solo para vos) y el tope de uno pendiente. `docs/arquitectura.md`: el sitio como autoridad de la agenda y las
  cuatro operaciones. Commit «Docs: pedidos del público».

---

## Etapa 2 — Voces compartidas

### Grupo C (cálculo y servicio DJ)

### Tarea 6: La config del DJ publicada

**Archivos:**
- Modificar: `src/cassette_fm/publicacion.py`, `relay/cassette_relay/cadenas.py` (`_emisora` valida el `dj` nuevo),
  `src/cassette_fm/ajenas.py` (guarda el `dj` del catálogo)
- Crear: `src/cassette_fm/dj_publicado.py`
- Test: `tests/test_dj_publicado.py`, `tests/test_publicacion.py`, `relay/tests/test_relay_cadenas.py`

**Interfaces:**
- Produce: `publicar_dj(cfg: ConfigDJ, ubicacion: tuple[float, float] | None) -> dict` y
  `config_de(publicado: dict, local: ConfigDJ) -> ConfigDJ` (pisa sobre la local los campos publicados; lo de quien
  escucha — `ganancia_voz_db`, `nivel_musica_con_voz`, rampas, `url` — queda el local).

Campos de `"dj"` en la cadena: `voz`, `idioma` (como hoy), `velocidad` (número 0,5-2 o null), `personalidad` (≤ 300),
`frecuencia {modo: "temas"|"minutos", min, max}` (0 < min ≤ max ≤ 120), `posicion_voz`
(`inicio|entre|final|mixto`), `fraccion_entre_min/max` (0-1), `final_antes_min/max_segundos` (0-30),
`duracion_maxima_segundos` (1-60), `retraso_voz_segundos` (0-10), `margen_minutos` (1-30), `recientes_cantidad` (0-20),
`ubicacion` (`{"lat", "lon"}` con 1 decimal, o null). La ubicación sale del servicio DJ local (`GET /salud` suma
`"ubicacion"`; si no hay servicio DJ, null). El sitio rechaza la cadena si algo no cumple, como hoy.

- [ ] Tests (incluido `test_ubicacion_con_un_decimal` y `test_lo_de_quien_escucha_no_se_pisa`), implementar, suites en
  verde, commit «DJ: la config del DJ de cada emisora se publica».

### Tarea 7: El plan de cortes calculado

**Archivos:**
- Crear: `src/cassette_fm/plan_de_cortes.py`
- Test: `tests/test_plan_de_cortes.py`

**Interfaces:**
- Produce:
  ```python
  @dataclass(frozen=True)
  class Corte:
      id: str              # sha256(f"{emisora}\0{round(inicio_tema, 1)}\0{destino.clave}")[:16]
      inicio_tema: float   # el corte (epoch)
      destino: Pista
      origen: Pista
      posicion: str        # inicio | entre | final
      peticion: str | None = None   # "antes" en el corte extra de un pedido
      de: str | None = None         # quien pidió (corte de pedido)
  def plan_de_cortes(estacion: Estacion, cfg: ConfigDJ, desde: float, hasta: float) -> list[Corte]
  def semilla(emisora: str, *partes) -> random.Random   # sha256 como agenda._mezcla
  ```

Algoritmo (fijado acá para que todas las PCs coincidan):
- Ventanas de **3600 s** alineadas a `EPOCA` (`W = EPOCA + floor((t - EPOCA)/3600)*3600`). Cada ventana empieza su
  cadena de cortes de cero: `azar = semilla(nombre, "ventana", W)`.
- Modo `temas`: se recorren `transiciones(estacion, W)`; el primer corte cae en la transición número
  `azar.randint(min, max)`, y cada siguiente `azar.randint(min, max)` transiciones después. Modo `minutos`: objetivo
  `W + uniform(min, max)*60`, el corte es la primera transición ≥ objetivo; el siguiente objetivo, desde ese corte.
  Los cortes de una ventana son los que caen en `[W, W+3600)`.
- Se saltea una transición cuyo destino no tiene artista y canción (`_tiene_nombre`), pasando a la siguiente.
- `posicion = sortear_posicion(cfg, semilla(nombre, "pos", id))`.
- Corte extra por cada pedido de la agenda: en su `inicio`, con `peticion="antes"`, `de=pedido.de`, id
  `sha256(nombre, "pedido", pedido.id or inicio)`. Los cortes del plan a menos de
  `2 * (duracion_maxima_segundos + retraso_voz_segundos)` de un corte extra se descartan.
- Devuelve los cortes con `desde <= inicio_tema < hasta`, ordenados. Tope: 200 cortes.

- [ ] **Paso 1: tests que fallan:** `test_mismo_plan_desde_instantes_distintos` (Foco 2: `desde` = W+10 y W+3000 dan los
  mismos cortes en `[W+3000, W+3600)`), `test_respeta_frecuencia_en_temas`, `test_modo_minutos`,
  `test_pedido_agrega_corte_antes_y_descarta_cercanos`, `test_saltea_destino_sin_nombre`,
  `test_cambiar_la_agenda_cambia_los_ids`, `test_orden_fijo_y_aleatorio`.
- [ ] **Pasos 2-4**, commit «DJ: plan de cortes determinista».

### Tarea 8: El servicio DJ acepta ubicación y quién pidió

**Archivos:**
- Modificar: `src/cassette_fm/dj/pedido.py` (`Pedido.ubicacion: tuple[float, float] | None`, `Pedido.de: str | None`,
  ≤ 50 caracteres), `src/cassette_fm/dj/hechos/clima.py` (usa la ubicación del pedido si viene; caché por ubicación),
  `src/cassette_fm/dj/plantillas.py` y `src/cassette_fm/dj/redactor_llm.py` (con `peticion="antes"` y `de`, nombra a
  quien pidió: plantillas en es y en del estilo «Un pedido de {de}: …»), `src/cassette_fm/planificacion.py`
  (`armar_pedido(..., ubicacion=None, de=None)`), `src/cassette_fm/dj/servidor.py` (`GET /salud` suma `"ubicacion"` y
  `"voces"`)
- Test: `tests/dj/test_pedido.py`, `tests/dj/hechos/test_clima.py`, `tests/dj/test_plantillas.py`, `tests/test_planificacion.py`

- [ ] Tests (`test_clima_usa_la_ubicacion_del_pedido`, `test_pedido_nombra_a_quien_pidio`,
  `test_de_con_llaves_se_limpia` como los demás textos), implementar, suites en verde, commit
  «Servicio DJ: ubicación por pedido y nombre de quien pidió».

### Grupo D (sitio)

### Tarea 9: Reserva de cortes y voces en R2

**Archivos:**
- Crear: `relay/cassette_relay/voces.py`
- Modificar: `relay/cassette_relay/receptores.py` (mensajes), `relay/cassette_relay/piezas.py` (contar operaciones de
  voces: `contar_voz(rubro, n)` público sobre `_sumar`), `relay/cassette_relay/app.py` (arranca `Voces` y su limpieza)
- Test: `relay/tests/test_relay_voces.py`, `relay/tests/test_relay_receptores.py`

**Interfaces:**
- Produce `Voces(s3, piezas, reloj)`:
  - `reservar(cuenta_dueno, emisora, corte_id, inicio_tema, quien) -> dict`: `{"ok": True, "recientes": [...], "vence",
    "subida": {"url", "encabezados"}}` al primero; `{"ok": False, "estado": "ocupado", "hasta": vence}` si hay una
    reserva vigente de otro; `{"ok": False, "estado": "lista"}` si la voz ya está; `{"ok": False, "estado": "cortado"}`
    con `piezas.cortado`. `vence = min(ahora + 180, inicio_tema - 20)`; si eso es ≤ ahora, `"tarde"`.
  - `async lista(cuenta_dueno, emisora, corte_id, quien, inicio_voz, duracion, usados) -> dict | None`: verifica con
    `s3.head` que el objeto existe y pesa ≤ 512 KB, guarda la voz y los `recientes` (los últimos
    `recientes_cantidad` del dj publicado), y devuelve la voz para repartir.
  - `vigentes(cuenta_dueno, emisora) -> list[dict]` y `bajada(clave) -> str` (link con vigencia hasta
    `inicio_voz - ahora + 120`).
  - `async limpiar()`: cada 60 s borra las voces con `inicio_tema + 600 < ahora` y las reservas vencidas; al arrancar,
    `s3.listar("voces/")` y borra todo.
- Mensajes: `reservar_corte {id, usuario, emisora, corte: {id, inicio_tema, extra?}}` → `corte_reservado {id, ...}`;
  `voz_lista {usuario, emisora, corte, inicio_voz, duracion, usados}` → empuje
  `voz {usuario, emisora, corte, inicio_tema, inicio_voz, duracion, destino (uri), url}` a todos los sintonizados y a las
  PCs del dueño (cada uno con su link). La respuesta `emisora` suma `"voces": [...]` con las vigentes.
- Quien reserva tiene que estar sintonizado o ser el dueño; `extra: true` (lo de `cassette dj ahora`) solo el dueño.
  `corte.id` de 16 hex; `inicio_tema` finito y entre `ahora` y `ahora + 3600`. Una reserva por receptor a la vez por
  emisora; 60 reservas por hora por cuenta.

- [ ] **Paso 1: tests que fallan:** `test_primero_reserva_segundo_ocupado`, `test_reserva_vencida_la_toma_otro`,
  `test_lista_sin_objeto_no_reparte`, `test_clip_de_mas_de_512k_no_vale`, `test_voz_se_reparte_a_sintonizados_y_dueno`,
  `test_emisora_trae_voces_vigentes`, `test_limpieza_borra_a_los_10_minutos`, `test_cortado_no_firma`,
  `test_extra_solo_del_dueno`, `test_no_sintonizado_no_reserva`.
- [ ] **Pasos 2-4**, commit «Sitio: reserva de cortes y voces compartidas en R2».

### Grupo E (PC)

### Tarea 10: El DJ compartido en la PC

**Archivos:**
- Crear: `src/cassette_fm/dj_compartido.py`
- Modificar: `src/cassette_fm/puente_sitio.py` (`reservar_corte`, `voz_lista` con `consultar`; empuje `voz`),
  `src/cassette_fm/radio.py` (elige entre el `Planificador` de hoy y el `DJCompartido`), `src/cassette_fm/servicio.py`
  (lo arma), `src/cassette_fm/config.py` (`[dj] fabricar_para_otros = true`), `src/cassette_fm/subida_piezas.py`
  (reusar `recodificar` para WAV → Opus, 48 kbps mono)
- Test: `tests/test_dj_compartido.py`, `tests/test_radio.py`, `tests/test_puente_sitio.py`

**Interfaces:**
- Consume: `plan_de_cortes`, `Corte` (tarea 7), `config_de` (tarea 6), `armar_pedido(..., ubicacion, de)` (tarea 8),
  `inicio_de_la_voz`, `ClienteDJ`, `Locutor.registrar(Intervencion)`.
- Produce `DJCompartido(cliente: ClienteDJ | None, locutor, puente, cfg_local: Callable[[str], ConfigDJ], rutas, reloj,
  fabricar_para_otros: bool)` con `al_sintonizar(usuario: str, estacion: Estacion, dj_publicado: dict, propia: bool)`,
  `al_cambiar_agenda(estacion)`, `al_voz(mensaje: dict)`, `agenda_local_distinta(valor: bool)`, `al_apagar()`,
  `paso()` (el hilo cada 5 s), `estado() -> dict`.

Reglas de la revisión del grupo C (obligatorias, para que todas las PCs coincidan):
- El plan se calcula con la **agenda cruda del sitio** (`corrimiento` y pedidos tal como llegaron, sin `plegar_vencidos`,
  sin `conservar_inicios` ni pedidos locales) y en **la hora del sitio**. Guardá esa agenda aparte por emisora; la que
  suena localmente puede estar convertida o retocada. Los instantes se pasan a la hora local recién para tocar.
- El dueño de una emisora de carpetas llama a `plan_de_cortes` con la `clave_de` portable (el id publicado de la pieza);
  el oyente y Spotify, sin ella.
- Al tocar una voz ajena se usa `inicio_voz - inicio_tema` del mensaje sobre el corte propio, no el `inicio_voz` absoluto.
- Las `voces` de `GET /salud` se cachean; un timeout no es «no tengo la voz».

Comportamiento:
- Corre para la emisora que suena si es compartida (propia publicada con el puente conectado, o ajena). Si no, el
  `Planificador` de hoy, sin cambios. Con el dueño desconectado del sitio, su propia vuelve al `Planificador`.
- Cada `paso`: el plan de `[ahora, ahora + margen_minutos*60]`; por cada corte sin voz ni reserva propia, si hay
  `cliente`, la voz publicada está en `GET /salud` → `voces` y (`propia` o `fabricar_para_otros`), pide
  `reservar_corte`. `"ocupado"`: vuelve a probar después de `hasta`.
- Con la reserva: `armar_pedido` con la config publicada (`config_de`), los `recientes` del sitio, la `ubicacion`
  publicada y `peticion`/`de` del corte; espera el clip como `Planificador._avanzar`; lo recodifica a Opus; calcula
  `inicio_voz` con `inicio_de_la_voz(corte.posicion, …, semilla(nombre, "voz", corte.id))`; sube con el link (PUT con
  los encabezados firmados) y manda `voz_lista`. Toca su copia local sin esperar el empuje.
- `al_voz`: si el corte está en el plan local vigente (mismo id) y `inicio_voz + minimo_restante_segundos > ahora`, baja
  el clip a `rutas.runtime / "voces"` y registra una `Intervencion` (`pista_destino = destino.clave`, `corte`,
  `posicion`, `peticion`). Si no, lo ignora (Foco 5).
- `agenda_local_distinta(True)` (pedido rechazado o emisora sin peticiones con pedido local): no reserva ni toca voces de
  esa emisora hasta `False` (Foco 4).
- `cassette dj ahora` en una compartida: un corte extra en la próxima transición, reservado con `extra: true` si es el
  dueño; en una ajena, el error «En una emisora ajena el DJ habla solo en sus cortes».
- Al cambiar la agenda: los cortes cuyo id ya no está en el plan se descartan (`locutor.descartar_estacion` con
  `desde`, como hoy).
- Archivos de voces viejos (más de 15 min) se borran en cada `paso`.

- [ ] **Paso 1: tests que fallan** (con cliente DJ, puente y reloj falsos): `test_reserva_y_publica_un_corte`,
  `test_ocupado_reintenta_al_vencer`, `test_sin_la_voz_no_reserva`, `test_fabricar_para_otros_false_solo_propias`,
  `test_voz_ajena_se_baja_y_se_registra`, `test_voz_tarde_no_suena` (Foco 5), `test_voz_de_corte_que_ya_no_esta`
  (Foco 5), `test_agenda_local_distinta_no_reserva_ni_toca` (Foco 4), `test_dueno_desconectado_usa_planificador`,
  `test_corte_de_pedido_nombra_a_quien_pidio`, `test_sin_cliente_dj_igual_oye_voces`.
- [ ] **Pasos 2-4:** suite entera en verde.
- [ ] **Paso 5:** commit «DJ: voces compartidas en las emisoras publicadas».

### Tarea 11: Docs de la etapa 2 y cierre

- [ ] `docs/uso.md` (voces en emisoras ajenas, `fabricar_para_otros`, qué hace `cassette dj ahora` en una compartida),
  `docs/arquitectura.md` (plan de cortes, reserva y R2), `docs/project-context.md` (estado), `relay/README.md`
  (`voces/` en R2). Commit «Docs: DJ compartido».
- [ ] Cerrar el bean `CASSETTE-FM-svb2` con un resumen y lo que queda de prueba real (dos PCs reales y el sitio dev).
