# Wayland, fase 2 (el dial de logos en GTK3) — plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Objetivo:** que `cassette dial --ventana` abra, fuera de Cinnamon, el mismo dial de logos del applet, dibujado en GTK3
(con gtk-layer-shell si está), y que `instalar.sh` instale lo que hace falta.

**Arquitectura:**
- `dial_logos.py` es la lógica pura: lo que hoy está en `logic.js` y el controlador `Dial` de `applet.js`, sin GTK.
- `dial_gtk.py` es la ventana: dibuja con cairo y Pango, anima, hace los pedidos HTTP en hilos y carga los logos. Lo
  corre el Python del sistema.
- `cassette dial --ventana` usa el dial de GTK si el Python del sistema lo puede correr y, si no, el de la terminal.

**Stack:** Python ≥ 3.10 (el del sistema) con PyGObject, pycairo, GTK 3 y GtkLayerShell 0.1 (opcional); pytest en el
`.venv`; bash.

**Diseño:** [`docs/superpowers/specs/2026-11-30-wayland-fase-2-dial-de-logos-design.md`](../specs/2026-11-30-wayland-fase-2-dial-de-logos-design.md)

## Restricciones globales

- `dial_logos.py`, `dial_gtk.py` y `ventana_dial.py` tienen que ser compatibles con Python 3.10 y usar solo la
  biblioteca estándar, salvo `gi` y `cairo` en `dial_gtk.py`.
- Las constantes de `applet.js`, con los mismos valores:

  | Constante | Valor |
  |---|---|
  | `GRANDE` | 160 |
  | `CHICO` | 96 |
  | `PASO` | 120 |
  | `LADO` | 3 |
  | `ANIMACION_MS` | 150 |
  | `RODILLO_MS` | 220 |
  | `OYENTES_ALTO` | 22 |
  | `CIERRE_MS` | 8000 |
  | `ESPERA_MAX_MS` | 12000 |
  | `VIGILIA_MS` | 300 |
  | `AVISO_MS` | 2000 |
  | `PASO_VOLUMEN` | 5 |
  | `ALTURA` | 0.08 |
  | `ANCHO_TEXTOS` | 350 |

- Los timeouts de los pedidos son de 3 s, y de 20 s para `/api/sintonizar`.
- El dial de GTK guarda su PID en `ventana_dial.ruta_pid(...)` y lleva `--en-ventana` en su línea de comando.
- Los paquetes son, en apt, `python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-gtklayershell-0.1` y, en pacman,
  `python-gobject python-cairo gtk3 gtk-layer-shell`.
- El applet de Cinnamon no se toca.
- Mensajes, comentarios y commits en español rioplatense. Cada commit termina con
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Lo que más hay que revisar

1. **La radio no responde al abrir:** muestra "cassette-fm no responde" y se cierra a los 2 s, sin colgarse. Lo prueba
   la tarea 2 (`test_abrir_sin_radio_avisa_y_cierra`).
2. **Varias flechas seguidas mientras el sitio tarda:** viaja un solo pedido a la vez y el error de uno viejo se ignora.
   Lo prueba la tarea 2 (`test_flechas_seguidas_un_pedido_por_vez` y `test_error_de_un_pedido_viejo_no_se_muestra`).
3. **Una cadena sin emisoras o sin cuenta:** la tira no se rompe (en una cadena vacía, `actual` es `None`). Lo prueba la
   tarea 2 (`test_sin_cadenas_usa_el_estado`).
4. **Un Python del sistema sin GTK3, o el `.venv` primero en el PATH:** se abre el dial de la terminal. Lo prueba la
   tarea 4 (`test_ventana_sin_gtk_abre_la_terminal`).
5. **Un logo que no baja o no es una imagen:** queda el genérico, sin error. Lo prueba la tarea 3
   (`test_captura_con_logo_roto`).

---

### Task 1: `dial_logos.py`, las funciones puras

**Archivos:** crear `src/cassette_fm/dial_logos.py` y `tests/test_dial_logos.py`.

**Interfaces que produce:**
- las constantes de arriba;
- `centro(d: int) -> float`;
- `ANCHO_FILA = 2 * (centro(LADO) + CHICO / 2)` y `ALTO_FILA = GRANDE + OYENTES_ALTO`;
- `fila_dial(estaciones: list[str], actual: str | None, lado: int = LADO) -> list[tuple[str, int]]`;
- `tecla_dial(nombre: str | None) -> str | None`, que devuelve `anterior`, `siguiente`, `cadenaAnterior`,
  `cadenaSiguiente`, `subir`, `bajar`, `cerrar` o `alternar`;
- `muteada(estado) -> bool`;
- `barra_volumen(v: int) -> str`;
- `volumen_tras_respuesta(local, del_servidor, era_sintonizar) -> int`;
- `es_la_que_suena(estado, propio, usuario, emisora) -> bool`;
- `musica_sonando(estado, propio, usuario, estacion, pista_antes) -> bool`;
- `rotulo_cadena(cadena, i) -> str`;
- `rotulo_oyentes(oyentes) -> str`;
- `cadenas_o_de_estado(respuesta: dict | None, estado: dict | None) -> list[dict]`;
- `cadenas_del_dial(cadenas) -> list[dict]`;
- `paso_ciclico(n, i, paso) -> int`;
- `emisora_al_entrar(cadena, recordada) -> str | None`;
- `dial_inicial(cadenas, estado) -> tuple[int, str | None]`;
- `pedido_sintonizar(usuario, estacion) -> tuple[str, dict]`;
- `fuente_logo(cadenas, i, emisora: dict, iconos_estado: dict) -> tuple[str, str] | None`, que devuelve
  `("archivo", ruta)` o `("url", ruta_api)`;
- `class Cola(enviar: Callable[[object], None])` con `pedir(destino)` y `listo()`;
- `ease_out_quad(t: float) -> float`.

- [ ] **Paso 1: las pruebas**, pasadas de `applet/tests/logic.test.js` (filaDial, teclaDial, crearCola, barraVolumen,
  volumenTrasRespuesta, muteada, musicaSonando, esLaQueSuena, rotuloOyentes, rotuloCadena, cadenasODeEstado,
  cadenasDelDial, emisoraAlEntrar, dialInicial), con los mismos valores. Se agregan:
  - `test_centro_y_medidas_de_la_fila`: `centro(0) == 0`, `centro(1) == 144`, `centro(-3) == -384`,
    `ANCHO_FILA == 864` y `ALTO_FILA == 182`;
  - `test_teclas_de_gdk`: `KP_Enter`/`Return` cierran; `Prior`/`Page_Up`/`KP_Prior` suben; `Next`/`Page_Down`/`KP_Next`
    bajan; `KP_4`/`KP_Left` van a la anterior; `KP_8` va a la cadena anterior; una tecla desconocida da `None`;
  - `test_fuente_logo`: la propia con un archivo en el estado va por archivo; una ajena con `icono` va por url; sin nada,
    `None`.
- [ ] **Paso 2:** ver que fallan.
- [ ] **Paso 3:** implementar; las funciones son las de `logic.js`, línea por línea.
- [ ] **Paso 4:** ver que pasan.
- [ ] **Paso 5:** commit.

### Task 2: el controlador `Dial`

**Archivos:** modificar `src/cassette_fm/dial_logos.py`; crear `tests/test_dial_logos_controlador.py`.

**Interfaces:**
- Consume lo de la tarea 1.
- Produce:
  - `class Dial(pedir, programar, cancelar, al_cambiar)`:
    - `pedir(metodo: str, ruta: str, cuerpo: dict | None, al_responder: Callable[[int, dict | None], None]) -> None`
      (código 0: no respondió);
    - `programar(ms: int, funcion) -> object` y `cancelar(marca) -> None`;
    - `al_cambiar(evento: str, datos: dict) -> None`, con los eventos `"fila"` (`{"animado": bool}`), `"cadena"`
      (`{"vieja": int, "nueva": int, "paso": int}`), `"textos"` (`{}`), `"logos"` (`{}`, cambiaron las cadenas) y
      `"cerrar"` (`{}`);
  - los atributos de lectura `cerrado`, `cadenas`, `i`, `actual` y `estado`;
  - los métodos:
    - `abrir()`, `tecla(nombre_gdk)`, `mover(paso)`, `cambiar_cadena(paso)`, `elegir(nombre)`, `alternar()`,
      `cambiar_volumen(delta)`, `clic_en_logo(i, nombre)` y `cerrar()`;
    - `textos() -> tuple[str | None, str, str]`, que es (la cadena o `None`, el nombre o el aviso, la ayuda);
    - `fila(i) -> list[tuple[str, int]]`, la `fila_dial` de la cadena `i` con su emisora (la actual si `i == self.i`).

- [ ] **Paso 1: las pruebas**, con `pedir` y temporizadores falsos: un diccionario de rutas a respuestas y una lista de
  timers que se disparan a mano.
  - `test_abrir_con_la_radio_sonando_empieza_en_lo_que_suena`;
  - `test_abrir_apagada_la_prende_y_vigila_la_musica`: después de `/encender`, el cierre es a los 12 s, y cuando
    `/estado` trae otro tema, pasa a 8 s;
  - `test_abrir_sin_radio_avisa_y_cierra`: aviso "cassette-fm no responde" y cierre a los 2 s;
  - `test_sin_cadenas_usa_el_estado`;
  - `test_mover_sintoniza_en_el_acto`: `actual` cambia antes de la respuesta; la propia va por `/sintonizar` y la ajena
    por `/api/sintonizar`;
  - `test_flechas_seguidas_un_pedido_por_vez`: tres → seguidas mandan un pedido y, al responder, solo el último;
  - `test_error_de_un_pedido_viejo_no_se_muestra`;
  - `test_error_al_sintonizar_avisa_sin_cerrar`: muestra el error 2 s y después vuelve el nombre;
  - `test_cambiar_cadena_recuerda_la_emisora`;
  - `test_volumen_y_muteada`: + manda `POST /volumen {"valor": v+5}`; en 0 la ayuda es la barra "Apagada"; con
    `monitor_local` en false y volumen > 0, "Muteada";
  - `test_alternar_de_a_uno`;
  - `test_cierre_a_los_8_segundos_sin_tocar_nada`;
  - `test_escape_y_enter_cierran`.
- [ ] **Paso 2:** ver que fallan.
- [ ] **Paso 3:** implementar como la clase `Dial` de `applet.js`, con los mismos tiempos y ramas.
- [ ] **Paso 4:** ver que pasan.
- [ ] **Paso 5:** commit.

### Task 3: `dial_gtk.py`, la ventana y el dibujo

**Archivos:** crear `src/cassette_fm/dial_gtk.py` y `tests/test_dial_gtk.py`.

**Interfaces:**
- Consume `dial_logos` (tarea 1 y 2) y `ventana_dial.ruta_pid`.
- Produce la línea de comando `python3 dial_gtk.py [--puerto N] [--en-ventana] [--captura ARCHIVO.png]`:
  - sale con 0 al cerrarse;
  - sale con 3 si no hay GTK3 (`ImportError` o `ValueError` de `gi.require_version`).

- [ ] **Paso 1: las pruebas** (se saltean si `/usr/bin/python3` no tiene GTK3 + cairo):
  - `test_captura_dibuja_el_dial`: la imagen mide 864 de ancho; en el centro del logo grande el alfa es > 200; en el
    borde izquierdo de la fila es < 30; el recuadro de textos (debajo, al centro) es oscuro y semitransparente;
  - `test_captura_con_logo_roto`: un logo con bytes que no son imagen termina con código 0 y dibuja el genérico;
  - `test_sin_gtk_sale_con_3`: con un `sys.path` que rompe `gi` (variable de entorno de prueba
    `CASSETTE_DIAL_SIN_GTK=1`), sale con 3.
- [ ] **Paso 2:** ver que fallan.
- [ ] **Paso 3: la implementación.**
  - La vista anima posiciones, escalas y opacidades con `ease_out_quad` durante `ANIMACION_MS`, y el rodillo durante
    `RODILLO_MS`, con `add_tick_callback`.
  - El dibujo: la fila en un grupo de cairo, con la máscara de un degradado lineal con paradas de
    `smoothstep(0, .38, x)·smoothstep(1, .62, x)`; el recuadro y los textos con PangoCairo.
  - **La ventana con layer-shell:** OVERLAY, los 4 bordes, `exclusive_zone` -1 y teclado exclusivo.
  - **La ventana sin layer-shell:** sin bordes, RGBA, siempre encima, `set_prgname("cassette-fm.dial")`, y se cierra al
    perder el foco.
  - Los pedidos en hilos, con `GLib.idle_add`.
  - Los logos por `/api/icono` o por archivo, con `PixbufLoader`; si falla, el genérico (o un círculo gris).
  - El PID en `ruta_pid` y SIGTERM con `GLib.unix_signal_add`.
- [ ] **Paso 4:** ver que pasan, y mirar las capturas.
- [ ] **Paso 5:** commit.

### Task 4: `cassette dial --ventana` elige el dial de GTK

**Archivos:** modificar `src/cassette_fm/ventana_dial.py`, `src/cassette_fm/cli.py` y `tests/test_ventana_dial.py`.

**Interfaces que produce:**
- `pythons_del_sistema(quien, venv: str) -> list[str]`: `/usr/bin/python3` (si existe) y el `python3` del PATH, salvo
  que esté dentro de `venv`;
- `PRUEBA_GTK` (el código de la prueba);
- `comando_dial_gtk(python: str, script: str, puerto: int | None) -> list[str]`;
- `dial_abierto` también acepta `dial_gtk.py` + `--en-ventana`.

- [ ] **Paso 1: las pruebas:**
  - `test_ventana_con_gtk_abre_el_dial_de_logos`;
  - `test_ventana_sin_gtk_abre_la_terminal`, que incluye el caso de un Python del `.venv` primero en el PATH;
  - `test_dial_abierto_reconoce_el_de_gtk`;
  - `test_pythons_del_sistema`.
- [ ] **Paso 2:** ver que fallan.
- [ ] **Paso 3: la implementación.** En `_dial_en_ventana`, después de comprobar la radio, se prueba cada Python con
  `subprocess.run([python, "-c", PRUEBA_GTK], timeout=5)`. Con el primero que dé 0 se lanza
  `comando_dial_gtk(…)`, sin atarse; si ninguno, la terminal.
- [ ] **Paso 4:** ver que pasan.
- [ ] **Paso 5:** commit.

### Task 5: la instalación de los paquetes

**Archivos:** modificar `scripts/lib/instalador.sh`, `instalar.sh`, `tests/test_instalador_sh.py` y `docs/setup.md`.

- [ ] **Paso 1: las pruebas:**
  - `test_paquetes_del_dial`: `paquetes_dial_de apt` y `paquetes_dial_de pacman` dan los de las restricciones;
  - `test_instalar_sh_en_wayland_instala_los_paquetes_del_dial`: con Enter instala con `sudo` los que falten, después de
    la radio y antes de `instalar-wayland`;
  - `test_instalar_sh_si_fallan_los_paquetes_del_dial_sigue`;
  - en Cinnamon o en X11, no.
- [ ] **Paso 2:** ver que fallan. **Paso 3:** implementar. **Paso 4:** ver que pasan. **Paso 5:** commit.

### Task 6: documentación y prueba a mano

- [ ] `docs/setup.md` (1.5), `docs/uso.md` (Waybar y Hyprland), `docs/project-context.md` y el bean.
- [ ] **A mano en X11:** el dial de GTK como ventana, contra la radio falsa con dos cadenas y logos; las teclas, las
  animaciones, el cierre, el atajo que lo cierra y las capturas.
- [ ] **Commit.**
