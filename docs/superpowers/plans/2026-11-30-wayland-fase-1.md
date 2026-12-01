# Wayland, fase 1 (Waybar y el dial de la terminal) — plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Objetivo:** que en cualquier escritorio Wayland se pueda abrir el dial en una ventana (`cassette dial --ventana`), y
que, si están, Waybar tenga el módulo con la emisora que suena y Hyprland el atajo Super+Alt+R con la ventana
flotante. La instalación es `cassette wayland`, y `instalar.sh` la ofrece.

**Arquitectura:** tres módulos de Python, cada uno con su lógica pura probada y una capa fina en `cli.py`:

- `waybar.py`: la línea JSON del módulo, los glifos y el bucle.
- `ventana_dial.py`: con qué terminal se abre el dial y el PID del dial abierto.
- `integracion_wayland.py`: los textos para Hyprland (Lua y hyprlang), la edición de `config.jsonc` y `style.css`, y la
  instalación con su verificación.

**Stack:** Python 3.12, solo la biblioteca estándar, pytest y bash.

**Diseño:** [`docs/superpowers/specs/2026-11-30-wayland-fase-1-design.md`](../specs/2026-11-30-wayland-fase-1-design.md)

## Restricciones globales

- **Solo se asume Wayland.** Waybar, Hyprland, Nerd Fonts, `xdg-terminal-exec` y `notify-send` se usan si están; si
  faltan, nada falla.
- La clase o app-id de la ventana es `cassette-fm.dial` (`ventana_dial.CLASE`).
- El atajo es Super+Alt+R: `modmask` 72 (SUPER 64 + ALT 8) y tecla `R`.
- La ventana es flotante, centrada y de 875×600.
- Las reglas de Hyprland van en tres sintaxis:
  - Lua (si existe `hypr/hyprland.lua`);
  - hyprlang desde la 0.53: `windowrule = float on, match:class …`;
  - hyprlang anterior: `windowrulev2 = float, class:…`. Si no se sabe la versión, va la de la 0.53.
- En las configuraciones generadas, los comandos llevan la ruta absoluta de `cassette`, citada con `shlex.quote`.
- La radio se consulta en `GET /estado` cada 1 s, con un timeout de 2 s. La animación va a un cuadro cada 90 ms.
- Copia de resguardo de Waybar: `<config>.cassette-fm.bak`. Si no se reconoce la estructura, el archivo no se toca.
- Mensajes, comentarios y commits en español rioplatense. Cada commit termina con
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Pruebas: `.venv/bin/pytest -q`.

## Lo que más hay que revisar

1. **La radio se cae o se reinicia mientras corre el módulo.** El módulo pasa a "no responde" y vuelve solo. Lo prueba
   la tarea 1 (`test_correr_sobrevive_a_la_radio_caida`).
2. **Waybar se recarga y cierra la tubería.** El proceso sale con 0, sin traceback. Lo prueba la tarea 1
   (`test_correr_sale_si_waybar_cierra`).
3. **Un sistema sin Nerd Font ni Braille.** Nunca se ve un cuadrado. Lo prueba la tarea 1 (`test_glifos_*`).
4. **Un PID guardado que ya es de otro proceso.** No se mata nada ajeno. Lo prueba la tarea 2
   (`test_pid_ajeno_no_cuenta`).
5. **Hyprland rechaza lo que se escribió**, por ejemplo porque cambió la sintaxis. Se deshace todo. Lo prueba la tarea 3
   (`test_instalar_deshace_si_hyprland_da_error`).

---

### Task 1 (tarea 1): `cassette waybar`

**Archivos:** crear `src/cassette_fm/waybar.py` y `tests/test_waybar.py`; modificar `src/cassette_fm/cli.py`.

**Interfaces que produce:**
- `@dataclass(frozen=True) Glifos(casete: str, braille: bool)`;
- `elegir_glifos(familias: Callable[[int], list[str]]) -> Glifos`, donde `familias(codigo)` devuelve las familias de
  fuente que tienen ese carácter;
- `familias_fc(codigo: int) -> list[str]`, que corre `fc-list ':charset=<hex>' family` y devuelve `[]` si falla;
- `alturas(ms, columnas=4, filas=4) -> list[int]` y `barritas(ms) -> str`;
- `modulo(estado: dict | None, ms: float = 0, glifos: Glifos = GLIFOS_COMPLETOS) -> dict`;
- `correr(leer, escribir, dormir=time.sleep, ahora=time.monotonic, glifos=GLIFOS_COMPLETOS, vueltas=None) -> int`;
- las constantes `CUADRO = 0.09`, `CONSULTA = 1.0`, `CASETE_NERD = "\U000F09D4"`, `CASETE_EMOJI = "\U0001F4FC"` y
  `CASETE_TEXTO = "casete"`;
- las clases `sonando`, `muda`, `apagada` y `caida`.

- [x] **Paso 1: las pruebas.** Cubren:
  - `alturas` igual a `puntos.js`: `[3,4,1,3]`, `[3,3,2,3]` y `[3,2,3,3]` en 0, 90 y 50000 ms;
  - `barritas(0) == "⣾⣰"`;
  - el texto, el tooltip y la clase en cada estado;
  - la elección de glifos con Nerd, con Unifont CSUR (no vale), con emoji y sin nada;
  - sin Braille, al sonar va solo el nombre;
  - el bucle con un reloj falso: consulta cada segundo, anima cada cuadro, sobrevive a la caída y sale con
    `BrokenPipe`;
  - `waybar --help`.
- [x] **Paso 2:** ver que fallan.
- [x] **Paso 3: la implementación.**
  - `alturas` es el de `puntos.js`, redondeando con `math.floor(x + 0.5)`.
  - Braille: los bits de cada columna, desde abajo, son `[0x40, 0x04, 0x02, 0x01]` para la izquierda y
    `[0x80, 0x20, 0x10, 0x08]` para la derecha.
  - Glifos: casete Nerd si alguna familia con "Nerd" tiene U+F09D4; si no, emoji si alguna fuente tiene U+1F4FC; si no,
    texto. Braille si alguna fuente tiene U+28FF.
  - CLI: `cassette waybar` calcula los glifos una vez y entra en el bucle. `leer` atrapa `_ErrorCli` y devuelve `None`.
- [x] **Paso 4:** ver que pasan.
- [x] **Paso 5:** commit.

### Task 2 (tarea 2): `cassette dial --ventana` y `--en-ventana`

**Archivos:** crear `src/cassette_fm/ventana_dial.py` y `tests/test_ventana_dial.py`; modificar
`src/cassette_fm/dial_terminal.py`, `src/cassette_fm/cli.py` y `tests/test_dial_terminal.py`.

**Interfaces que produce:**
- `CLASE`;
- `comando_terminal(dial: list[str], quien: Callable[[str], str | None], terminal: str | None) -> list[str] | None`;
- `ruta_pid(runtime: str | None) -> Path`;
- `dial_abierto(texto_pid: str | None, cmdline: Callable[[int], bytes | None]) -> int | None`, que devuelve el PID a
  cerrar;
- `dial_terminal.correr(…, cerrar_al_elegir: bool = False)`.

- [x] **Paso 1: las pruebas.**
  - El orden de las terminales: `$TERMINAL` (conocida o no), después `xdg-terminal-exec`, después la lista.
  - Las plantillas de cada terminal; sin ninguna, `None`.
  - `dial_abierto`: un PID vivo y nuestro, un PID ajeno, un PID muerto, basura y sin archivo.
  - El dial con curses falso: con `cerrar_al_elegir`, Enter sintoniza y sale.
  - La CLI: abre sin atarse; cierra el abierto con SIGTERM; con la radio caída avisa por `notify-send` y no abre; sin
    terminal lo dice.
- [x] **Paso 2:** ver que fallan.
- [x] **Paso 3: la implementación.**
  - Plantillas:

    | Terminal | Comando |
    |---|---|
    | foot | `--app-id=CLASE` |
    | kitty | `--class CLASE` |
    | alacritty | `--class CLASE -e` |
    | ghostty | `--class=CLASE -e` |
    | wezterm | `start --class CLASE --` |
    | konsole | `-e` |
    | gnome-terminal | `--` |
    | xdg-terminal-exec | `--app-id=CLASE` |
    | otra (por `$TERMINAL`) | `-e` |

  - Con `--en-ventana`, el dial escribe su PID, atiende SIGTERM con `sys.exit(0)` y borra el archivo al salir.
- [x] **Paso 4:** ver que pasan.
- [x] **Paso 5:** commit.

### Task 3 (tarea 3): `cassette wayland`

**Archivos:** crear `src/cassette_fm/integracion_wayland.py` y `tests/test_integracion_wayland.py`; modificar
`src/cassette_fm/cli.py`.

**Interfaces que produce:**
- `version(texto) -> tuple[int, int] | None`;
- `atajo_libre(binds) -> bool`, que ignora los binds cuyo `arg` contiene `cassette`;
- `conf_hyprlang(cassette, sintaxis_nueva, libre) -> str`;
- `conf_lua(cassette, libre) -> str`;
- `incluir(texto, linea) -> str`, idempotente;
- `modulo_waybar(cassette) -> dict`;
- `agregar_modulo_waybar(texto, definicion) -> str | None`;
- `agregar_css(texto) -> str`;
- `instalar(cassette, config_dir, entorno, correr) -> list[str]`.

- [x] **Paso 1: las pruebas.**
  - Las tres sintaxis, el atajo ocupado y las comillas de Lua.
  - Las líneas de inclusión.
  - El JSONC: inserción, comentarios, una URL con `//`, una lista vacía, un archivo que no se reconoce e idempotencia.
  - `instalar`:
    - con todo (hyprlang y Lua);
    - idempotente;
    - sin Hyprland (sin la variable, no toca `hypr/`);
    - sin Waybar;
    - con un error de Hyprland: se deshace.
- [x] **Paso 2:** ver que fallan.
- [x] **Paso 3: la implementación.** La verificación es `hyprctl reload` seguido de `hyprctl configerrors -j`. Si
  algún error contiene `cassette-fm`, se restauran los textos originales, se borra nuestro archivo y se recarga.
- [x] **Paso 4:** ver que pasan.
- [x] **Paso 5:** commit.

### Task 4 (tarea 4): el instalador y el asistente

**Archivos:** crear `scripts/instalar-wayland.sh`; modificar `instalar.sh` y `src/cassette_fm/asistente.py`; pruebas en
`tests/test_scripts_instalacion.py`, `tests/test_instalador_sh.py` y `tests/test_asistente.py`.

- [x] **Paso 1: las pruebas.**
  - El script pide la radio y corre `cassette wayland`.
  - `instalar.sh` pregunta solo en Wayland y no en Cinnamon: con Enter corre el script y con "n" no.
  - El cierre del asistente en Wayland con Hyprland integrado, y sin integrar.
- [x] **Paso 2:** ver que fallan. **Paso 3:** implementar. **Paso 4:** ver que pasan. **Paso 5:** commit.

### Task 5 (tarea 5): documentación y prueba a mano

- [x] **Documentación:** `docs/setup.md`, `docs/uso.md`, `docs/project-context.md` y el bean.
- [x] **Prueba a mano en esta PC:**
  - `cassette waybar` contra un servicio de prueba;
  - `cassette dial --ventana` (abre y la segunda vez cierra);
  - `cassette wayland` con un `XDG_CONFIG_HOME` temporal y la configuración de Waybar de Omarchy como caso real.
- [x] **Commit.**
