# Wayland, fase 1 (Waybar y el dial de la terminal) — plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Objetivo:** en Hyprland, un módulo de Waybar con la emisora que suena y un atajo (Super+Alt+R) que abre `cassette dial`
en una terminal flotante, más la instalación (`cassette hyprland`) que ofrece `instalar.sh`.

**Arquitectura:** tres módulos de Python, cada uno con su lógica pura probada y una capa fina en `cli.py`:

- `waybar.py`: la línea JSON del módulo y el bucle que la escribe.
- `ventana_dial.py`: con qué terminal se abre el dial y si ya está abierto.
- `hyprland.py`: los textos de configuración, la edición de `hyprland.conf`, `config.jsonc` y `style.css`, y la
  instalación.

El dial de la ventana es `cassette dial` con `--cerrar`, que hace que Enter sintonice y cierre.

**Stack:** Python 3.12, solo la biblioteca estándar (`json`, `shlex`, `subprocess`, `curses`), pytest y bash.

**Diseño:** [`docs/superpowers/specs/2026-11-30-wayland-fase-1-design.md`](../specs/2026-11-30-wayland-fase-1-design.md)

## Restricciones globales

- La clase o app-id de la ventana es `cassette-fm.dial` (constante `CLASE` en `ventana_dial.py`).
- El atajo es Super+Alt+R: `modmask` 72 (SUPER 64 + ALT 8) y tecla `R`.
- La ventana es flotante, centrada y de 875×600.
- Desde Hyprland 0.53 las reglas se escriben `windowrule = float on, match:class …`; antes,
  `windowrulev2 = float, class:…`. Si no se sabe la versión, se usa la sintaxis nueva.
- En las configuraciones generadas, los comandos llevan la ruta absoluta de `cassette`, citada con `shlex.quote`.
- La radio se consulta en `GET /estado` de la API local, cada 1 s, con un timeout de 2 s.
- Copia de resguardo de Waybar: `<config>.cassette-fm.bak`. Si no se reconoce la estructura, el archivo no se toca.
- Idioma: español rioplatense en los mensajes, los comentarios, los nombres y los commits. Cada commit termina con
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Pruebas: `.venv/bin/pytest -q` desde la raíz del repo.

## Lo que más hay que revisar

1. **La radio se cae o se reinicia mientras Waybar corre el módulo.** El módulo pasa a "no responde" y vuelve solo,
   sin morirse. Lo prueba la tarea 1 (`test_correr_sobrevive_a_la_radio_caida`).
2. **Waybar se recarga y cierra la tubería.** `cassette waybar` sale con 0, sin traceback. Lo prueba la tarea 1
   (`test_correr_sale_si_waybar_cierra`).
3. **Un nombre con `&` o `<`.** Romperían el markup de Pango; el módulo lleva `"escape": true`. Lo prueba la tarea 3
   (`test_modulo_waybar_escapa_y_cita_rutas`).
4. **Clic en el módulo con la radio caída.** No se abre una terminal que se cierra enseguida: se avisa con
   `notify-send`. Lo prueba la tarea 2 (`test_ventana_con_la_radio_caida_avisa_y_no_abre`).
5. **Correr `cassette hyprland` dos veces.** No duplica el `source`, el módulo, el CSS ni la copia. Lo prueba la
   tarea 3 (`test_instalar_es_idempotente`).

---

### Tarea 1: `cassette waybar`, el módulo de la barra

**Archivos:**
- Crear: `src/cassette_fm/waybar.py`
- Modificar: `src/cassette_fm/cli.py` (parser junto a `cadenas` y `dial`, rama en `_ejecutar`)
- Prueba: `tests/test_waybar.py`

**Interfaces:**
- Produce:
  - `CASETE = "\U000F09D4"` (el glifo `md-cassette` de Nerd Fonts);
  - `alturas(ms: float, columnas: int = 4, filas: int = 4) -> list[int]`;
  - `barritas(ms: float) -> str`, dos caracteres Braille;
  - `modulo(estado: dict | None, ms: float = 0) -> dict`, con las claves `text`, `tooltip` y `class`;
  - `correr(leer: Callable[[], dict | None], escribir: Callable[[str], None], dormir: Callable[[float], None] = time.sleep, ahora: Callable[[], float] = time.monotonic, vueltas: int | None = None) -> int`;
  - las constantes `CUADRO = 0.09` y `CONSULTA = 1.0`.
- Las clases posibles son `sonando`, `muda`, `apagada` y `caida`. La tarea 3 las usa en el CSS.

- [ ] **Paso 1: escribir las pruebas que fallan**

```python
from cassette_fm import waybar as w
SONANDO = {"encendida": True, "estacion": "Rock", "usuario": None, "pista": "Tema", "volumen": 70,
           "monitor_local": True, "oyentes": 2, "aviso": None}

def test_alturas_como_el_applet():          # los valores de puntos.js (Math.round de JS, no el round de Python)
    assert [w.alturas(ms) for ms in (0, 90, 50000)] == [[3, 4, 1, 3], [3, 3, 2, 3], [3, 2, 3, 3]]

def test_barritas_en_braille():
    assert w.barritas(0) == "⣾⣰"             # columnas 3,4 | 1,3 desde abajo
    assert len({w.barritas(ms) for ms in range(0, 2000, 90)}) > 3   # se mueven

def test_modulo_sonando_propia():
    m = w.modulo(SONANDO, 0)
    assert m == {"text": "⣾⣰ Rock", "tooltip": "Rock\nTema\nVolumen 70\n2 oyentes", "class": "sonando"}

def test_modulo_ajena_y_un_oyente():
    m = w.modulo({"encendida": True, "estacion": "Cumbia", "usuario": "juan", "pista": None, "volumen": 50, "oyentes": 1})
    assert m["text"].endswith(" Cumbia · @juan") and m["tooltip"] == "Cumbia · @juan\nVolumen 50\n1 oyente"

def test_modulo_muda_solo_el_nombre():
    m = w.modulo({**SONANDO, "monitor_local": False, "oyentes": 1})
    assert m["text"] == "Rock" and m["class"] == "muda" and m["tooltip"].endswith("No se oye en esta PC")

def test_modulo_sin_bus_no_inventa_oyentes():
    m = w.modulo({"encendida": True, "estacion": "Rock", "volumen": 70})
    assert m["tooltip"] == "Rock\nVolumen 70" and m["class"] == "sonando"

def test_modulo_apagada_es_el_casete():
    m = w.modulo({"encendida": False, "estacion": "Rock", "volumen": 40, "aviso": "sin red"})
    assert m == {"text": w.CASETE, "tooltip": "Apagada · volumen 40\nsin red", "class": "apagada"}

def test_modulo_caida():
    assert w.modulo(None) == {"text": w.CASETE, "tooltip": "cassette-fm no responde", "class": "caida"}

class Reloj:
    def __init__(self): self.t = 0.0; self.esperas = []
    def ahora(self): return self.t
    def dormir(self, s): self.esperas.append(s); self.t += s

def test_apagada_consulta_cada_segundo_y_escribe_una_vez():
    reloj, leidas, escritas = Reloj(), [], []
    w.correr(lambda: leidas.append(1) or {"encendida": False, "volumen": 1}, escritas.append,
             reloj.dormir, reloj.ahora, vueltas=3)
    assert len(leidas) == 3 and len(escritas) == 1 and reloj.esperas == [1.0, 1.0, 1.0]

def test_sonando_anima_cada_cuadro_y_consulta_cada_segundo():
    reloj, leidas, escritas = Reloj(), [], []
    w.correr(lambda: leidas.append(1) or SONANDO, escritas.append, reloj.dormir, reloj.ahora, vueltas=13)
    assert set(reloj.esperas) == {w.CUADRO} and len(leidas) == 2     # t=0 y t≈1,08 (cuadro 13)
    assert len(escritas) > 3                                          # las barritas cambian entre cuadros

def test_correr_sobrevive_a_la_radio_caida():
    reloj, estados, escritas = Reloj(), iter([None, {"encendida": False, "volumen": 1}]), []
    w.correr(lambda: next(estados), escritas.append, reloj.dormir, reloj.ahora, vueltas=2)
    assert [json.loads(l)["class"] for l in escritas] == ["caida", "apagada"]

def test_correr_sale_si_waybar_cierra():
    def escribir(_):
        raise BrokenPipeError
    assert w.correr(lambda: None, escribir, lambda s: None) == 0

def test_waybar_esta_en_la_cli():
    with pytest.raises(SystemExit) as e:
        main(["waybar", "--help"])
    assert e.value.code == 0
```

- [ ] **Paso 2: correr las pruebas para ver que fallan**

Comando: `.venv/bin/pytest -q tests/test_waybar.py`. Se espera un FAIL por `ModuleNotFoundError: cassette_fm.waybar`.

- [ ] **Paso 3: implementar `modulo` y `correr` en `src/cassette_fm/waybar.py`**

- **`alturas`:** es `alturas` de `applet/cassette-fm@cassette-fm/puntos.js` pasado a Python, con los mismos `RITMOS`
  y fases. Para redondear como el `Math.round` de JS se usa `math.floor(x + 0.5)`.
- **`barritas`:** toma las cuatro columnas de `alturas(ms)` de a pares y arma un carácter Braille por par:
  `chr(0x2800 + bits)`. Los bits de cada columna, desde abajo, son `[0x40, 0x04, 0x02, 0x01]` para la izquierda y
  `[0x80, 0x20, 0x10, 0x08]` para la derecha.
- **`modulo`:**
  - El título es `estacion`; si `usuario` no es null, `f"{estacion} · @{usuario}"`. Si `estacion` viene vacía, el
    título es `"cassette-fm"`.
  - El texto según la clase:

    | Clase | Texto |
    |---|---|
    | `sonando` | `f"{barritas(ms)} {título}"` |
    | `muda` | el título |
    | `apagada` | `CASETE` |
    | `caida` | `CASETE` |

  - Encendida, las líneas del tooltip son, en este orden: el título, la pista si hay, `Volumen N`, los oyentes (solo si
    está la clave `oyentes`), `No se oye en esta PC` si `monitor_local is False`, y el aviso si hay.
  - Apagada, el tooltip es `Apagada · volumen N` más el aviso.
- **`correr`:**
  - En cada vuelta, si `ahora() >=` la próxima consulta, llama a `leer()` y programa la siguiente para `ahora() + CONSULTA`.
  - Arma `json.dumps(modulo(estado, ahora() * 1000), ensure_ascii=False)` y llama a `escribir` solo si la línea cambió.
  - Después duerme `CUADRO` si la clase es `sonando`, o lo que falta para la próxima consulta en los demás casos.
  - `vueltas=None` repite para siempre; un `BrokenPipeError` devuelve 0.
- **CLI:**
  - `sub.add_parser("waybar", parents=[comun], help="el módulo de Waybar: una línea JSON por cambio (lo corre Waybar)")`.
  - En `_ejecutar`, `waybar.correr(leer, escribir)`:
    - `leer` hace `_llamar(puerto, "GET", "/estado", timeout=2)` y atrapa `_ErrorCli` (devuelve `None`);
    - `escribir` hace `print(linea, flush=True)`.

- [ ] **Paso 4: correr las pruebas para ver que pasan**

Comando: `.venv/bin/pytest -q tests/test_waybar.py`. Se espera PASS.

- [ ] **Paso 5: commit**

`git add src/cassette_fm/waybar.py src/cassette_fm/cli.py tests/test_waybar.py` y
`git commit -m "CLI: cassette waybar, el módulo de la barra con la emisora que suena"`.

---

### Tarea 2: `cassette dial --ventana`, y `--cerrar`

**Archivos:**
- Crear: `src/cassette_fm/ventana_dial.py`
- Modificar: `src/cassette_fm/dial_terminal.py` (`correr` con `cerrar_al_elegir`)
- Modificar: `src/cassette_fm/cli.py` (opciones `--ventana` y `--cerrar` del subcomando `dial`/`sintonizar`, más
  `_dial_en_ventana`)
- Pruebas: `tests/test_ventana_dial.py` y `tests/test_dial_terminal.py`

**Interfaces:**
- Produce:
  - `CLASE = "cassette-fm.dial"`;
  - `comando_terminal(dial: list[str], quien: Callable[[str], str | None], terminal: str | None) -> list[str] | None`;
  - `dial_abierto(clientes: list[dict]) -> bool`;
  - `dial_terminal.correr(llamar, linea_estado, error, cerrar_al_elegir: bool = False) -> int`.
- La tarea 3 usa `CLASE` en las reglas de ventana y `dial --ventana` en el atajo y el clic.

- [ ] **Paso 1: escribir las pruebas que fallan**

```python
from cassette_fm import ventana_dial as v
DIAL = ["/bin/cassette", "dial", "--cerrar"]

def _hay(*nombres):
    return lambda n: f"/usr/bin/{n}" if n in nombres else None

def test_xdg_terminal_exec_primero():
    assert v.comando_terminal(DIAL, _hay("xdg-terminal-exec", "kitty"), "foot") == \
        ["/usr/bin/xdg-terminal-exec", "--app-id=cassette-fm.dial", *DIAL]

def test_terminal_de_la_variable_con_su_opcion_de_clase():
    assert v.comando_terminal(DIAL, _hay("foot", "kitty"), "foot") == ["/usr/bin/foot", "--app-id=cassette-fm.dial", *DIAL]
    assert v.comando_terminal(DIAL, _hay("raraterm"), "raraterm") == ["/usr/bin/raraterm", "-e", *DIAL]

def test_lista_conocida_en_orden():
    assert v.comando_terminal(DIAL, _hay("kitty", "alacritty"), None) == ["/usr/bin/kitty", "--class", "cassette-fm.dial", *DIAL]
    assert v.comando_terminal(DIAL, _hay("alacritty"), None) == ["/usr/bin/alacritty", "--class", "cassette-fm.dial", "-e", *DIAL]
    assert v.comando_terminal(DIAL, _hay("ghostty"), None) == ["/usr/bin/ghostty", "--class=cassette-fm.dial", "-e", *DIAL]
    assert v.comando_terminal(DIAL, _hay("gnome-terminal"), None) == ["/usr/bin/gnome-terminal", "--", *DIAL]
    assert v.comando_terminal(DIAL, _hay(), None) is None

def test_dial_abierto():
    assert v.dial_abierto([{"class": "firefox"}, {"class": "cassette-fm.dial"}])
    assert not v.dial_abierto([{"class": "firefox"}])
```

En `tests/test_dial_terminal.py`, una ventana de curses falsa. Hay que hacer `monkeypatch` de `curses.wrapper` (llama
a la función con la ventana falsa) y de `curses.curs_set`. Las teclas son `[10, ord("q")]`:
- con `cerrar_al_elegir=True`, `correr` devuelve 0 después del Enter, la `q` no se lee y se hizo el pedido de sintonía;
- con `False`, también se lee la `q`.

En `tests/test_ventana_dial.py`, las pruebas de la CLI se hacen con `monkeypatch` de `cli._llamar`, `shutil.which`,
`subprocess.Popen` y `subprocess.run`, y con `HYPRLAND_INSTANCE_SIGNATURE` puesta o sacada:
- `test_ventana_abre_la_terminal_sin_atarse`: se lanza `Popen` con el comando de `comando_terminal`, que termina en
  `dial --cerrar`, y con `start_new_session=True`.
- `test_ventana_en_hyprland_cierra_la_que_ya_esta`: `hyprctl clients -j` devuelve el dial; se corre
  `hyprctl dispatch closewindow class:^(cassette-fm\.dial)$` y no se lanza nada.
- `test_ventana_con_la_radio_caida_avisa_y_no_abre`: `_llamar` lanza `_ServicioCaido`. Se llama a `notify-send` con el
  mensaje, no se lanza la terminal y el comando devuelve 1.
- `test_ventana_sin_terminal_lo_dice`: devuelve 1 y el error dice que no encontró una terminal.

- [ ] **Paso 2: correr las pruebas para ver que fallan**

Comando: `.venv/bin/pytest -q tests/test_ventana_dial.py tests/test_dial_terminal.py`. Se espera un FAIL (no existe el
módulo, ni el parámetro `cerrar_al_elegir`).

- [ ] **Paso 3: implementar**

- **`comando_terminal`:** el orden de búsqueda es `xdg-terminal-exec`, después `terminal` (el `$TERMINAL`; si el nombre
  base es una terminal conocida, se usa su plantilla y si no, `[ruta, "-e", *dial]`), y después foot, kitty, alacritty,
  ghostty, wezterm, konsole y gnome-terminal. Las plantillas:

  | Terminal | Comando |
  |---|---|
  | foot | `--app-id=CLASE` |
  | kitty | `--class CLASE` |
  | alacritty | `--class CLASE -e` |
  | ghostty | `--class=CLASE -e` |
  | wezterm | `start --class CLASE --` |
  | konsole | `-e` |
  | gnome-terminal | `--` |

- **`dial_terminal.correr`:** si `cerrar_al_elegir` está activo y `elegir` no lanzó error, `return 0`. Si dio error,
  queda abierto con el `⚠`, como hoy.
- **CLI:** el subcomando `dial` gana `--ventana` (abre el dial en una terminal flotante; en Hyprland, si ya está
  abierto, lo cierra) y `--cerrar` (Enter sintoniza y cierra). `_dial_en_ventana(puerto, args) -> int` hace esto, en
  orden:
  1. en Hyprland (`HYPRLAND_INSTANCE_SIGNATURE`), `hyprctl clients -j`, y si `dial_abierto`, `closewindow` y return 0;
  2. `_llamar(puerto, "GET", "/estado")`. Si da `_ErrorCli`, corre `notify-send cassette-fm <mensaje>` (si existe),
     imprime el error y devuelve 1;
  3. el dial es `[shutil.which("cassette") or sys.argv[0], "dial", "--cerrar"]`, más `--puerto N` si vino en los
     argumentos;
  4. `comando_terminal(dial, shutil.which, os.environ.get("TERMINAL"))`. Si da `None`, el error es
     "no encontré una terminal: abrí `cassette dial` en una";
  5. `subprocess.Popen(argv, start_new_session=True, stdin/stdout/stderr=DEVNULL)` y return 0.

  `--ventana` se atiende **antes** de exigir una TTY.

- [ ] **Paso 4: correr las pruebas para ver que pasan**

Comando: `.venv/bin/pytest -q tests/test_ventana_dial.py tests/test_dial_terminal.py`. Se espera PASS.

- [ ] **Paso 5: commit**

`git commit -m "Dial en ventana: cassette dial --ventana lo abre en una terminal flotante (y en Hyprland la segunda vez lo cierra); --cerrar sale al elegir"`

---

### Tarea 3: `cassette hyprland`, la instalación en Hyprland y Waybar

**Archivos:**
- Crear: `src/cassette_fm/hyprland.py`
- Modificar: `src/cassette_fm/cli.py` (subcomando `hyprland` junto a `atajos` y `applet` en `main`, sin cargar la
  config)
- Prueba: `tests/test_hyprland.py`

**Interfaces:**
- Consume: `ventana_dial.CLASE`.
- Produce:
  - `version(texto: str) -> tuple[int, int] | None`, a partir de la salida de `hyprctl version -j`;
  - `atajo_libre(binds: list[dict]) -> bool`;
  - `conf(cassette: str, sintaxis_nueva: bool, libre: bool) -> str`;
  - `agregar_source(texto: str, ruta: str) -> str` (devuelve el mismo texto si ya estaba);
  - `modulo_waybar(cassette: str) -> dict`;
  - `agregar_modulo_waybar(texto: str, definicion: dict) -> str | None` (`None` si no reconoce la estructura; el mismo
    texto si ya estaba);
  - `agregar_css(texto: str) -> str`;
  - `instalar(cassette: str, config_dir: Path, correr: Callable[[list[str]], tuple[int, str]]) -> list[str]`, que
    devuelve los mensajes.

- [ ] **Paso 1: escribir las pruebas que fallan**

```python
from cassette_fm import hyprland as h

def test_version():
    assert h.version('{"tag": "v0.53.1-b1"}') == (0, 53)
    assert h.version('{"version": "0.52.2"}') == (0, 52)
    assert h.version("basura") is None

def test_atajo_libre():
    assert h.atajo_libre([{"modmask": 64, "key": "R", "arg": "x"}])
    assert not h.atajo_libre([{"modmask": 72, "key": "r", "arg": "omarchy-algo"}])
    assert h.atajo_libre([{"modmask": 72, "key": "R", "arg": "/x/cassette dial --ventana"}])   # el nuestro, de antes

def test_conf_sintaxis_nueva_y_vieja():
    nueva = h.conf("/home/a b/cassette", True, True)
    assert "bindd = SUPER ALT, R, cassette-fm: dial, exec, '/home/a b/cassette' dial --ventana" in nueva
    assert r"windowrule = float on, match:class ^(cassette-fm\.dial)$" in nueva
    assert r"windowrule = size 875 600, match:class ^(cassette-fm\.dial)$" in nueva
    vieja = h.conf("/x/cassette", False, True)
    assert r"windowrulev2 = center, class:^(cassette-fm\.dial)$" in vieja and "match:" not in vieja

def test_conf_con_el_atajo_ocupado_lo_deja_comentado():
    texto = h.conf("/x/cassette", True, False)
    assert "\n# bindd = SUPER ALT, R" in texto and "ocupad" in texto

def test_agregar_source_una_sola_vez():
    una = h.agregar_source("monitor = ,auto\n", "/h/.config/hypr/cassette-fm.conf")
    assert una.endswith("source = /h/.config/hypr/cassette-fm.conf\n")
    assert h.agregar_source(una, "/h/.config/hypr/cassette-fm.conf") == una

def test_agregar_modulo_waybar_al_principio():
    texto = '{\n  // barra\n  "layer": "top",\n  "modules-right": [\n    "cpu",\n    "battery"\n  ]\n}\n'
    nuevo = h.agregar_modulo_waybar(texto, {"exec": "x"})
    datos = json.loads(h._sin_comentarios(nuevo))
    assert datos["modules-right"] == ["custom/cassette-fm", "cpu", "battery"]
    assert datos["custom/cassette-fm"] == {"exec": "x"} and "// barra" in nuevo
    assert h.agregar_modulo_waybar(nuevo, {"exec": "x"}) == nuevo

def test_agregar_modulo_waybar_lista_vacia_y_comentario_con_url():
    texto = '{"on-click": "xdg-open https://x.y", "modules-right": []}'
    assert json.loads(h._sin_comentarios(h.agregar_modulo_waybar(texto, {})))["modules-right"] == ["custom/cassette-fm"]

def test_agregar_modulo_waybar_no_reconoce():
    assert h.agregar_modulo_waybar('[{"modules-right": []}]', {}) is None      # varias barras
    assert h.agregar_modulo_waybar('{"layer": "top"}', {}) is None              # sin modules-right
    assert h.agregar_modulo_waybar('{"a": 1,}', {}) is None                     # no se entiende

def test_modulo_waybar_escapa_y_cita_rutas():
    m = h.modulo_waybar("/home/a b/cassette")
    assert m["escape"] is True and m["return-type"] == "json" and "interval" not in m
    assert m["exec"] == "'/home/a b/cassette' waybar"
    assert m["on-click"] == "'/home/a b/cassette' dial --ventana"
    assert m["on-click-right"].endswith(" toggle") and m["on-scroll-up"].endswith(" next")

def test_agregar_css_una_sola_vez():
    css = h.agregar_css("* { color: red; }\n")
    assert "#custom-cassette-fm" in css and ".apagada" in css and h.agregar_css(css) == css
```

En `tests/test_hyprland.py` también va `instalar`, con un `config_dir` temporal y un `correr` falso que anota las
llamadas y responde a `hyprctl version -j` y `hyprctl binds -j`:
- `test_instalar_escribe_todo_y_recarga`: crea `hypr/cassette-fm.conf`, agrega el `source` a `hypr/hyprland.conf`,
  agrega el módulo a `waybar/config.jsonc` y el CSS a `waybar/style.css`, deja `config.jsonc.cassette-fm.bak` con el
  contenido original y corre `hyprctl reload` y `pkill -SIGUSR2 -x waybar`.
- `test_instalar_es_idempotente`: la segunda corrida no cambia ningún archivo y no vuelve a escribir la copia.
- `test_instalar_sin_hyprland_conf_ni_waybar_lo_dice`: no crea archivos y los mensajes dicen qué falta.
- `test_instalar_con_waybar_no_reconocido_muestra_que_pegar`: el archivo queda igual y el mensaje trae
  `"custom/cassette-fm"`.
- `test_hyprland_esta_en_la_cli`: `main(["hyprland", "--help"])` sale con 0.

- [ ] **Paso 2: correr las pruebas para ver que fallan**

Comando: `.venv/bin/pytest -q tests/test_hyprland.py`. Se espera un FAIL por `ModuleNotFoundError`.

- [ ] **Paso 3: implementar `src/cassette_fm/hyprland.py`**

- **`_sin_comentarios(texto)`:** recorre el texto respetando las comillas (y los escapes dentro de ellas) y saca los
  comentarios `//…` y `/*…*/`.
- **`agregar_modulo_waybar`:**
  1. Valida con `json.loads(_sin_comentarios(texto))`: tiene que dar un dict cuyo `modules-right` sea una lista. Si
     falla, `None`. Si ya está la clave `custom/cassette-fm`, devuelve el texto tal cual.
  2. Inserta con dos reemplazos de texto: `"custom/cassette-fm"` (con coma si la lista no estaba vacía) justo después del
     `[` de la única coincidencia de `"modules-right"\s*:\s*\[`, y la definición (`json.dumps` con indentación de 2 más
     una coma) justo después del primer `{`.
  3. Vuelve a validar. Si el resultado no parsea o no queda primero en `modules-right`, `None`.
- **`agregar_css`:** agrega, si falta el marcador `/* cassette-fm */`:

  ```css
  /* cassette-fm */
  #custom-cassette-fm { margin: 0 7.5px; }
  #custom-cassette-fm.apagada, #custom-cassette-fm.muda, #custom-cassette-fm.caida { opacity: 0.5; }
  ```

- **`modulo_waybar`:**
  - `exec`: `"<c> waybar"`;
  - `"return-type": "json"`, `"format": "{}"` (las barritas y el casete vienen en el texto), `"max-length": 30`,
    `"escape": true`, `"tooltip": true`;
  - `on-click`: `"<c> dial --ventana"`, `on-click-right`: `"<c> toggle"`, `on-scroll-up`: `"<c> next"`,
    `on-scroll-down`: `"<c> prev"`;
  - `"smooth-scrolling-threshold": 2`.

  Donde dice `<c>` va `shlex.quote(cassette)`.
- **`instalar`:**
  - **Hyprland:** si existe `config_dir/hypr/hyprland.conf`, consulta `hyprctl version -j` (si no se sabe la versión,
    sintaxis nueva) y `hyprctl binds -j` (si falla, toma el atajo como libre). Escribe `hypr/cassette-fm.conf`, agrega
    el `source` con la ruta absoluta y corre `hyprctl reload`. Si el atajo estaba ocupado, el mensaje lo dice.
  - **Waybar:** en `waybar/config.jsonc`, o si no en `waybar/config`, hace la copia `.cassette-fm.bak` solo cuando va a
    escribir, después escribe y corre `pkill -SIGUSR2 -x waybar`. Si no reconoce la estructura, el mensaje trae el bloque
    para pegar y la indicación de sumar `"custom/cassette-fm"` a `modules-right`.
  - **CSS:** se agrega a `waybar/style.css` si el archivo existe.
- **CLI:**
  - `sub.add_parser("hyprland", help="integra cassette-fm con Hyprland y Waybar: el dial con Super+Alt+R y el módulo de la barra")`;
  - en `main`, igual que `atajos`: `cassette` tiene que estar en el PATH. El `config_dir` es
    `$XDG_CONFIG_HOME` o `~/.config`, y el `correr` real usa `subprocess.run` con `capture_output` y un timeout de 10 s,
    y atrapa `OSError`.

- [ ] **Paso 4: correr las pruebas para ver que pasan**

Comando: `.venv/bin/pytest -q tests/test_hyprland.py`. Se espera PASS.

- [ ] **Paso 5: commit**

`git commit -m "CLI: cassette hyprland, el atajo del dial, la ventana flotante y el módulo de Waybar"`

---

### Tarea 4: el instalador y el asistente

**Archivos:**
- Crear: `scripts/instalar-hyprland.sh` (ejecutable, con `set -euo pipefail`)
- Modificar: `instalar.sh` (paso 4), `src/cassette_fm/asistente.py` (`_cierre`)
- Pruebas: `tests/test_scripts_instalacion.py`, `tests/test_instalador_sh.py` y `tests/test_asistente.py`

**Interfaces:**
- Consume: `cassette hyprland` (tarea 3).

- [ ] **Paso 1: escribir las pruebas que fallan**

- `test_scripts_instalacion.py`:
  - `test_hyprland_pide_la_radio_y_no_toca_nada_sin_ella`: devuelve distinto de 0, el error menciona `instalar-radio.sh`
    y no hay llamadas;
  - `test_hyprland_corre_cassette_hyprland`: con la radio, las llamadas son exactamente `["cassette hyprland"]`.
- `test_instalador_sh.py`:
  - `Instalacion` gana un `entorno_extra: dict` y una `entrada: str` (el stdin), y un `instalar-hyprland.sh` falso que
    anota `instalar-hyprland`;
  - `test_instalar_sh_en_hyprland_ofrece_integrarlo`: con `HYPRLAND_INSTANCE_SIGNATURE=x` y la entrada `"\n"`, en las
    líneas aparece `instalar-hyprland` antes de `cassette setup`. Con `"n\n"`, no aparece. Sin la variable, no se pregunta
    nada (no aparece `Hyprland` en stdout).
- `test_asistente.py`:
  - `test_el_cierre_en_hyprland_nombra_el_atajo_si_esta_instalado`: con `XDG_CURRENT_DESKTOP=Hyprland` y
    `hypr/cassette-fm.conf` en el directorio de config (el padre del de `rutas.config`), menciona `Super+Alt+R`. Sin el
    archivo, menciona `scripts/instalar-hyprland.sh`.

- [ ] **Paso 2: correr las pruebas para ver que fallan**

Comando: `.venv/bin/pytest -q tests/test_scripts_instalacion.py tests/test_instalador_sh.py tests/test_asistente.py`.
Se espera un FAIL en las pruebas nuevas.

- [ ] **Paso 3: implementar**

- **`instalar-hyprland.sh`:** igual que `instalar-escritorio.sh`: `requerir_radio`, `export PATH="$bin_dir:$PATH"` y
  `"$repo/.venv/bin/cassette" hyprland`.
- **`instalar.sh`, paso 4, después del `case` de Cinnamon:** si `HYPRLAND_INSTANCE_SIGNATURE` no está vacía o
  `XDG_CURRENT_DESKTOP` contiene `Hyprland`, pregunta
  `¿Integro cassette-fm con Hyprland y Waybar (el dial con Super+Alt+R y el módulo de la barra)? [S/n] ` con
  `read -r respuesta || respuesta=n`. Una respuesta que empieza con `n` o `N` saltea; cualquier otra corre el script.
- **`_cierre`:** se detecta Hyprland igual que en `instalar.sh`.
  - Si existe `<config_home>/hypr/cassette-fm.conf`: "El dial se abre con Super+Alt+R o con un clic en el módulo de
    cassette-fm de la barra."
  - Si no: "Para el dial con atajo y el módulo de Waybar: scripts/instalar-hyprland.sh."

- [ ] **Paso 4: correr las pruebas para ver que pasan**

El mismo comando del paso 2, más `.venv/bin/pytest -q` completo. Se espera PASS.

- [ ] **Paso 5: commit**

`git commit -m "Instalador: en Hyprland ofrece integrar cassette-fm con Hyprland y Waybar, y el asistente dice cómo abrir el dial"`

---

### Tarea 5: documentación y prueba a mano

**Archivos:**
- Modificar: `docs/setup.md`, `docs/uso.md`, `docs/project-context.md` y
  `.beans/CASSETTE-FM-cm0m--control-de-escritorio-para-wayland-hyprland-sway-g.md`

- [ ] **Paso 1: documentación**

- **`docs/setup.md`:**
  - el aviso "Sobre el entorno" pasa a decir que en Hyprland hay módulo de Waybar y dial en ventana;
  - en la tabla de 1.2, una fila para `scripts/instalar-hyprland.sh`;
  - una subsección **"1.5 Hyprland, Sway y otros escritorios Wayland"**:
    - qué hace `cassette hyprland`;
    - cómo cambiar el atajo si está ocupado;
    - en Sway, `bindsym $mod+Mod1+r exec cassette dial --ventana` y `for_window [app_id="cassette-fm.dial"] floating enable, resize set 875 600`,
      más pegar el módulo de Waybar;
    - en GNOME o KDE, un atajo propio que corra `cassette dial --ventana`.
- **`docs/uso.md`:**
  - en la tabla de comandos, `cassette dial --ventana`;
  - una sección "Waybar (Hyprland)": el texto, el tooltip, el clic, el clic derecho, la rueda y las clases CSS.
- **`docs/project-context.md`:** una línea con el enlace al diseño.
- **El bean:** una línea con lo hecho en la fase 1 y la fase 2 pendiente. Sigue en `in-progress` hasta la prueba del
  amigo.

- [ ] **Paso 2: prueba a mano en esta PC (Cinnamon, X11)**

- `~/.local/bin/cassette waybar` con la radio andando: salen líneas cada ~90 ms con las barritas moviéndose. Al cambiar
  de emisora (`cassette next`), el nombre cambia en ≤1 s; con `cassette mute`, queda solo el nombre y deja de escribir. Con `systemctl --user stop cassette-fm` sale la línea de `caida`, y al
  levantarla, vuelve. Se corta con Ctrl+C.
- `cassette dial --ventana`: se abre kitty con el dial; Enter sintoniza y se cierra.
- `XDG_CONFIG_HOME=$(mktemp -d)` con una copia del `config.jsonc` de Omarchy (sacada de GitHub) y un `hyprland.conf`
  vacío: `cassette hyprland` deja los archivos como se espera. En esta PC no hay `hyprctl`, así que usa la sintaxis
  nueva y toma el atajo como libre.

- [ ] **Paso 3: commit**

`git commit -m "Docs: Hyprland y Waybar (fase 1 de cm0m)"`
