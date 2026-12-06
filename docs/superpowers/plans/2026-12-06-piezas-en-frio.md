# La pieza en frío suena mientras se baja (CASSETTE-FM-lxhm)

**Objetivo:** al sintonizar una emisora MP3 ajena cuya pieza actual no está en la caché, que suene en 1–3 s en vez de
esperar la pieza entera (87 s con 39 KB/s en la prueba real). La evaluación y los experimentos están en el bean
CASSETTE-FM-lxhm. Ya está verificado que los links firmados de B2 aceptan `Range` y contestan 206 con los bytes exactos, y
que el mismo link sirve para dos GET dentro de sus 120 s.

**Arquitectura en una línea:** solo para la pieza **actual** que falta, `BajadaPiezas` hace un «arranque»:
1. un GET con `Range: bytes=0-16383` para el encabezado Ogg (OpusHead y OpusTags; en las piezas reales ocupa 259 bytes);
2. un GET con `Range` desde un byte estimado poco antes del segundo de la agenda hasta el final, escrito a un temporal;
3. un hilo copia el encabezado y las páginas desde la del segundo de la agenda a un FIFO;
4. el Reproductor le hace `loadfile` a ese FIFO.

ffmpeg no busca el final en un FIFO (en el `.tmp` sí, y se traba: ver el bean). El corte **no** entra en la caché. Las
piezas siguientes se siguen bajando enteras, como hoy.

## Reglas que valen para todas las tareas

- TDD y un commit por tarea, en español, terminando con
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` (o el modelo que corresponda).
- Correr los tests con `.venv/bin/python -m pytest -q` del worktree (no el `python` del PATH) y los del relay con
  `.venv/bin/python -m pytest -q relay/tests`.
- **Seguridad:** nunca loguear links firmados ni rutas de música, igual que `bajada_piezas.py`.
- No tocar `:latest`, la radio estable ni nada fuera del worktree.

## Tarea 1 — `src/cassette_fm/ogg.py` (puro, sin E/S)

Funciones chicas sobre `bytes`, con tests en `tests/test_ogg.py` armando páginas sintéticas (más un test con una pieza
real chica, generada en el test con `subida_piezas.comando_opus` si hay GStreamer; si no hay, `skip`).

- `paginas(datos) -> Iterator[Pagina]`: `Pagina(inicio, fin, granulo, serie)` de cada página completa desde el principio
  de `datos`. Corta en la primera incompleta y lanza `ErrorOgg` si no empieza con `OggS`.
- `fin_encabezado(datos) -> int | None`: el byte donde terminan las dos primeras páginas. Verifica que la primera traiga
  `OpusHead`. Devuelve None si todavía no están completas.
- `pre_skip(datos) -> int`: del OpusHead.
- `sincronizar(datos) -> int | None`: el primer `OggS` cuya cabecera sea válida (versión 0 y largo coherente), para
  empezar a leer desde un byte cualquiera.
- `segundo_final(pagina, pre_skip) -> float`: `(granulo - pre_skip) / 48000`. Las páginas con `granulo == -1` no
  terminan ningún paquete: se saltean al buscar.

## Tarea 2 — El arranque en `BajadaPiezas`

**Cuándo:** en `trabajar`, cuando la pieza de `actual` no está en disco, el sitio la entrega `lista` con url y quedan
más de `_MIN_ARRANQUE = 10.0` s del tema. Si no, sigue como hoy.

**El pedido:** se le manda al sitio con `"arranque": [id]` además de `ids` (ver la tarea 4).

**`_arrancar(pista, url, tamano, emisora, generacion)`:**
1. **Encabezado:** GET `bytes=0-16383`. Pide 206 y que `ogg.fin_encabezado` lo encuentre; si no, cae a la bajada
   entera de hoy.
2. **Desde dónde:** `desde = max(fin_encabezado, int(tamano * (seg_objetivo / pista.duracion) - 0.03 * tamano))`.
   `seg_objetivo` es el segundo de la agenda ahora más 3 s.
3. **El resto:** GET `bytes=<desde>-` a un temporal `<id>.corte.tmp` en la carpeta de la caché. `iniciar` ya borra los
   `*.tmp`; el temporal se borra siempre al terminar.
4. **La primera página:** con `ogg.sincronizar` sobre lo recibido. Si su `segundo_final` ya pasó el segundo de la agenda
   en más de 2 s (la estimación VBR se pasó), se aborta y se cae a la bajada entera. No hay tercer GET.
5. **El alimentador:** un hilo `piezas-corte` crea el FIFO (`os.mkfifo`) en una carpeta privada (modo 700) del runtime de
   la radio: el `rutas.runtime` que ya usa `mpv.sock`, pasado al constructor. Avisa
   `al_corte(pista, fifo, inicio_segundos)` y, al abrir el FIFO para escribir (bloquea hasta que mpv lo abre, con
   timeout de 10 s), escribe:
   - el encabezado;
   - las páginas del temporal desde la que termina después del segundo de la agenda **en ese instante**, salteando las
     anteriores;
   - después, lo que vaya llegando. Espera nuevos bytes con un `threading.Event` o un sondeo de 50 ms. `BrokenPipeError`
     quiere decir que mpv lo dejó, y no es un error.

   `inicio_segundos` es el `segundo_final` de la página anterior a la primera escrita, o sea el segundo real del primer
   audio. Al terminar o fallar, cierra el FIFO, lo borra y borra el temporal.
6. **La bajada del resto:** sigue en el hilo de `BajadaPiezas`, como `_bajar_una`, abortando con el mismo chequeo de
   generación y de `_parar`. La pieza **no** se marca en disco. Si falla, avisa `al_corte_fallido(pista)`. Las piezas
   siguientes se piden y bajan después, en la misma pasada.
7. **Backoff:** igual que hoy. Para `_entregas` y `_proximo`, un arranque cuenta como un link entregado.

**Tests** en `tests/test_bajada_piezas.py`, con un `bajar` falso que entiende `Range` y sirve una pieza sintética (o la
del test de ogg):
- el arranque pide exactamente 2 rangos;
- lo que sale por el FIFO es el encabezado más páginas que empiezan en la del segundo de la agenda;
- el corte no queda en la caché y no quedan restos (`*.tmp`, FIFO);
- con la estimación pasada, o con un 200 en vez de 206, cae a la bajada entera;
- cambiar de emisora en medio corta todo;
- con menos de 10 s del tema no hay arranque.

## Tarea 3 — El Reproductor toca el corte

- **`corte_listo(pista, fifo, inicio)`:** si `esperando` y `pista` es la actual de la agenda (por `clave`/`id_pieza`),
  cancela la espera y hace `loadfile <fifo> replace`, sin `start`. Registra la entrada con `inicio` como desfase de
  posición, llama a `al_cambiar_pista` como en `_sintonizar` y encola las siguientes con `_encolar`, que las deja
  pendientes si faltan, igual que hoy. Si no corresponde, no hace nada (el alimentador se cierra solo por timeout).
- **`posicion()`:** suma el desfase de la entrada que suena (0 en las demás). Así `reacomodar`, el dial, MPRIS y la radio
  ven el segundo real del tema. Hace falta saber qué entrada suena: usar `playlist-playing-pos` o el `playlist_entry_id`
  de los eventos, lo que ya use la clase para `pista_actual`.
- **`corte_fallido(pista)`:** si esa entrada es la que suena, `_sintonizar(self._estacion)`, que con la pieza fuera de
  la caché vuelve a la estática hasta el final del tema. También cubre el EOF temprano.
- **El EOF normal del FIFO:** pasa a la entrada encolada como cualquier fin de pista. `_pieza_rota` con una entrada de
  corte no borra nada: la ruta de la pista no existe y `unlink(missing_ok=True)` ya lo tolera.
- **Tests** con el mpv falso de los tests del Reproductor: posición con desfase, `reacomodar` no resintoniza con un corte
  sonando en sincronía, un corte que no corresponde se ignora, el fallo vuelve a la estática.

## Tarea 4 — El sitio cuenta el GET extra

- **En el relay:** en `pedir_piezas`, el campo opcional `arranque` es una lista de ids, a lo sumo 1, que tiene que estar
  dentro de `ids`. Cada id de `arranque` que sale con link suma **una clase B más** en `Piezas` (`_sumar("clase_b", 1)`)
  y entra en la cuenta del tope de links por hora como uno más. La bajada (`salida`) sigue contando el tamaño entero una
  vez. Un `arranque` mal formado se ignora sin romper el pedido. Tests en `relay/tests/`.
- **En la PC:** se manda `"arranque"` solo con el id de la pieza actual cuando se va a hacer el arranque.
- **Compatibilidad:** un sitio viejo ignora el campo (cuenta una clase B de menos). No cambia `PROTOCOLO`. Documentarlo
  en el docstring del protocolo de `puente_sitio.py` y en el de `receptores.py`.

## Tarea 5 — El cableado y los docs

- **`servicio.py`/`radio.py`:** pasar `rutas.runtime`, conectar `al_corte → reproductor.corte_listo` y
  `al_corte_fallido → reproductor.corte_fallido`. Ver cómo se conectan hoy `al_lista → pieza_lista`, seguramente a través
  de `Reproductores`, y hacerlo igual, sin bloquear el hilo de la bajada: el Reproductor toma su lock. **Ojo:**
  `al_corte` se llama desde el hilo alimentador antes de abrir el FIFO para escribir. Si el Reproductor no le hace
  `loadfile`, el `open` del alimentador vence a los 10 s y se limpia.
- **Docs:** `docs/arquitectura.md` (la bajada del oyente: el arranque) y `docs/prueba-sitio-dev.md` sección H paso 1 (lo
  esperado pasa a ser «unos segundos»).
- **Suite completa:** `.venv/bin/python -m pytest -q`, `.venv/bin/python -m pytest -q relay/tests` y
  `node --test relay/web/tests applet/tests`.

## Tarea 6 — Prueba real (la hace el coordinador, no el subagente)

1. **Copia a la notebook:** el código del worktree, a `~/.local/share/cassette-fm-prueba/codigo` con `git archive`, y
   `pip install -e`.
2. **Caché en frío:** vaciar la caché de piezas de la notebook.
3. **Sintonizar y medir:** sintonizar «Happy Eighties MP3» y medir el tiempo hasta que deja la estática.
4. **Desfase:** contra esta PC, como en la sección H.
5. **Contadores:** del sitio, en `/api/estado`.

El relay nuevo necesita la imagen `:dev` en Render: pedir OK al usuario antes del push y del deploy.
