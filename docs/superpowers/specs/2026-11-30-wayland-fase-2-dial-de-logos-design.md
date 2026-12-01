# Control de escritorio para Wayland, fase 2: el dial de logos en GTK3 — diseño

Bean: CASSETTE-FM-cm0m. Rama `escritorio-wayland` (la fase 1 quedó en el tag `wayland-fase-1`).

## Intención

En la fase 1, fuera de Cinnamon el atajo y el clic del módulo de Waybar abren el dial **de la terminal**. El usuario
quiere que fuera de Cinnamon el dial sea **igual de estético que en X11**: la misma tira de logos estilo GTA 4 del applet
de Cinnamon. Se sigue asumiendo **solo Wayland** (y como mucho Hyprland): lo que haga falta se usa si está y, si no,
queda el dial de la terminal, sin romper nada.

## Objetivos

- **El mismo dial que el de Cinnamon** (`applet.js`, clase `Dial`), con la misma apariencia, los mismos tiempos y las
  mismas teclas:
  - **La tira de logos arriba de la pantalla**, al 8 % del alto y centrada:
    - el logo de la emisora actual en grande (160 px) y hasta 3 por lado en chico (96 px);
    - la fila es circular y se desvanece hacia los costados;
    - arriba de cada logo, quién más la escucha.
  - **Debajo, un recuadro semitransparente** con la cadena (si hay más de una), el nombre de la emisora y la barra de
    volumen (o "Muteada").
  - **Teclas:**
    - ← → (y la rueda) sintonizan en el acto, de a un pedido por vez;
    - ↑ ↓ cambian de cadena, con la tira deslizándose en vertical;
    - + − y RePág/AvPág cambian el volumen;
    - Espacio mutea o desmutea;
    - Esc o Enter cierran.
  - **Clics:** en un logo lo sintoniza; afuera de la tira cierra el dial.
  - **Al abrir:** si la radio no se oye en esta PC, la prende.
  - **Cierre:** se cierra solo a los 8 s sin tocar nada. Si se está sintonizando, cuenta desde que suena la música (como
    mucho 12 s). Si hay un error, lo muestra 2 s.
- **Se abre por encima de todo con layer-shell** (Hyprland, Sway, KDE, niri…). Sin layer-shell (por ejemplo en GNOME, o
  en X11) se abre como una ventana sin bordes y transparente.
- **Lo abren el mismo atajo y el mismo clic de la fase 1** (`cassette dial --ventana`), y apretarlo de nuevo lo cierra.
  Si el Python del sistema no tiene GTK3, se abre el dial de la terminal, como ahora.
- **`instalar.sh` instala lo que necesita** en una sesión Wayland que no sea Cinnamon: PyGObject, pycairo, GTK3 y
  gtk-layer-shell. Si esa instalación falla, sigue igual y queda el dial de la terminal.
- **Logos:** los de todas las cadenas salen de la API local. `/api/cadenas` da una dirección `/api/icono/<usuario>/<emisora>`
  para cada emisora, y la radio baja del sitio y guarda en caché los de otras cadenas (`IconosAjenos`). Sin cuenta, la
  cadena propia se arma con el estado y sus logos son las rutas locales de `/estado`.

## No objetivos

- Tocar el applet o el dial de Cinnamon.
- GTK4 / gtk4-layer-shell: el usuario eligió GTK3 porque gtk4-layer-shell no está en Mint 22 ni en Ubuntu 24.04 y, desde
  Python, hay que precargarla con `LD_PRELOAD`.
- El modo remoto del applet (otra PC por la LAN): este dial habla con la radio local.
- Un instalador para distros que no son de la familia de Debian ni de Arch: se documentan los paquetes.

## Anti-objetivos

- **Que no se parezca al de Cinnamon** (otras medidas, otros textos, otro comportamiento): es el pedido entero.
- **Que la falta de un paquete rompa la instalación o el atajo.** Sin GTK3 queda el dial de la terminal, y si falla la
  instalación de los paquetes del dial, el instalador sigue.
- **Que la interfaz se trabe esperando a la radio o al sitio.** Los pedidos HTTP van en hilos, nunca en el hilo de GTK.
- **Que meta dependencias en el `.venv` del proyecto** (PyGObject no se compila con pip).

## Enfoques considerados

1. **GTK3 + gtk-layer-shell, dibujado con cairo (elegido por el usuario).** Llega a casi todas las distros (Arch,
   Debian 12, Ubuntu 22.04 en adelante, Fedora) y, desde Python, no necesita trucos. Como la tira se dibuja entera a
   mano (logos, desvanecido, recuadro, animaciones), queda igual que en Cinnamon sin depender del tema de GTK.
2. **GTK4 + gtk4-layer-shell.** Es la versión actual de GTK, pero esa biblioteca no está en Mint 22 ni en Ubuntu 24.04,
   y desde Python pide `LD_PRELOAD`. Descartado por el usuario.
3. *(Descartado)* **Un widget de eww/AGS.** Es otra dependencia que el amigo tendría que tener y configurar, y no se
   puede probar con pytest.

## Diseño

### Las piezas

- **`src/cassette_fm/dial_logos.py`: la lógica pura, sin GTK.** Usa solo la biblioteca estándar, para que la puedan
  importar tanto el `.venv` (las pruebas) como el Python del sistema (el dial). Lleva:
  - las funciones del dial que hoy están en `logic.js`, pasadas a Python con los mismos casos de prueba que
    `applet/tests/logic.test.js`: `fila_dial`, `tecla_dial` (con los nombres de tecla de GDK, incluido el teclado
    numérico), `cadenas_del_dial`, `paso_ciclico`, `emisora_al_entrar`, `dial_inicial`, `es_la_que_suena`,
    `musica_sonando`, `rotulo_cadena`, `rotulo_oyentes`, `barra_volumen`, `muteada`, `volumen_tras_respuesta`,
    `pedido_sintonizar` y `cadenas_o_de_estado`;
  - la cola de pedidos (uno por vez; al terminar, solo el último que llegó mientras tanto);
  - la geometría: `centro(d)`, el desplazamiento de cada logo, el tamaño de la fila y los tiempos;
  - **el controlador `Dial`**, la máquina de estados de la clase `Dial` de `applet.js`. Recibe con qué hacer pedidos
    (`pedir(metodo, ruta, cuerpo, al_responder)`), con qué programar timers y el reloj, y expone qué hay que mostrar:
    la cadena, la emisora actual, los logos con su desplazamiento, los textos y si hay que cerrar.
  `dial_logos.py`, `dial_gtk.py` y `ventana_dial.py` (que el dial de GTK importa para el archivo del PID) tienen que
  andar con el Python del sistema. Ese Python puede ser más viejo que el 3.12 del `.venv` (por ejemplo, el 3.11 de
  Debian 12), así que se escriben compatibles con Python 3.10: nada de la sintaxis `type`, ni genéricos PEP 695.
- **`src/cassette_fm/dial_gtk.py`: la ventana.** Lo corre el **Python del sistema** (`python3 dial_gtk.py --puerto N
  --en-ventana`) y agrega `src/` al `sys.path` para importar `cassette_fm.dial_logos`. Se encarga de:
  - abrir la ventana con layer-shell o sin él (ver más abajo);
  - dibujar con cairo y Pango;
  - las animaciones, con un tick de GTK;
  - hacer los pedidos HTTP en hilos (`urllib`, con un timeout de 3 s, o de 20 s para `/api/sintonizar`), devolviendo
    las respuestas al hilo de GTK con `GLib.idle_add`;
  - cargar los logos (`GdkPixbuf.PixbufLoader` con los bytes de `/api/icono/…`, o el archivo local del estado). Si no
    hay logo, usa el genérico de `applet/cassette-fm@cassette-fm/generico.png`;
  - guardar su PID en el mismo archivo que la fase 1 y cerrarse limpio con SIGTERM (`GLib.unix_signal_add`).

  Además, `--captura ARCHIVO.png` dibuja una escena de prueba en una superficie de cairo sin abrir ninguna ventana. Sirve
  para las pruebas y para revisar el aspecto sin Wayland.
- **`ventana_dial.py` y `cli.py` (`cassette dial --ventana`):** antes de abrir la terminal, busca un Python del sistema
  con GTK3 y cairo. Prueba `/usr/bin/python3` y el `python3` del PATH, salteando el del `.venv`, con
  `python3 -c "import gi; gi.require_version('Gtk', '3.0'); gi.require_foreign('cairo'); from gi.repository import Gtk"`,
  que tarda unos 135 ms.
  - Si encuentra uno, lanza `dial_gtk.py` con ese Python, sin atarse.
  - Si no, abre el dial de la terminal, como en la fase 1.
  - `dial_abierto` también reconoce al dial de GTK (`dial_gtk.py` y `--en-ventana` en su línea de comando), así el atajo
    lo cierra.
  - La comprobación de que la radio responde y el aviso con `notify-send` siguen igual.

### La ventana

- **Con layer-shell** (el typelib `GtkLayerShell 0.1` está y `GtkLayerShell.is_supported()` da verdadero):
  - una superficie de la capa OVERLAY, anclada a los cuatro bordes, con `exclusive_zone = -1` y el teclado en modo
    exclusivo;
  - toda la pantalla, transparente, con la tira al 8 % del alto (como el fondo transparente del applet, que toma el
    teclado y cierra con un clic afuera);
  - la abre en el monitor que elija el compositor.
- **Sin layer-shell:**
  - una ventana sin bordes, transparente si hay compositor (visual RGBA) y siempre encima;
  - del tamaño de la tira, con `GLib.set_prgname("cassette-fm.dial")` para que la regla de Hyprland de la fase 1 la
    reconozca;
  - en X11 se ubica arriba al centro; en Wayland, donde la ponga el compositor;
  - se cierra si pierde el foco, que hace las veces del clic afuera.
- **Aparece y desaparece con un fundido de 150 ms**, como el applet.

### El dibujo (las medidas de `applet.js`)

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

- **La fila:**
  - mide 864 × 182: `2·(centro(3) + CHICO/2)` de ancho y `GRANDE + OYENTES_ALTO` de alto;
  - `centro(d) = signo(d)·(GRANDE/2 + CHICO/2 + 16 + (|d|−1)·PASO)`;
  - el desvanecido del alfa es `smoothstep(0, 0.38, x)·smoothstep(1, 0.62, x)`. Se dibuja la fila en un grupo de cairo
    y se aplica como máscara un degradado lineal con paradas calculadas de esa curva.
- **Cada logo:**
  - se escala para entrar en un cuadrado de 160 sin deformarse (como `St.Icon`) y se achica a 96/160 cuando no está en
    el centro;
  - la opacidad es 255 en el centro, 210 a los costados y 0 fuera de la fila;
  - mientras cambia de lugar, la posición, la escala y la opacidad se interpolan con `ease-out-quad` en 150 ms. Los que
    dan la vuelta (de un extremo al otro) aparecen con un fundido en vez de cruzar la fila;
  - el renglón de los oyentes tiene 120 de ancho, está centrado sobre el logo, en 0.9 em y con 85 % de blanco; queda en
    y = 0 sobre el logo del centro y en y = 32 sobre los chicos.
- **Cambio de cadena:** la tira vieja sale y la nueva entra en vertical en 220 ms (hacia abajo con ↓). Si llega otra
  flecha a mitad de camino, la animación sale desde donde está.
- **El recuadro de textos:**
  - mide 350 de ancho y está centrado 10 px debajo de la fila;
  - fondo `rgba(20, 20, 26, 0.6)`, radio 18, relleno de 10/24 y 4 px entre renglones;
  - los renglones: la cadena en 1.05 em y 70 % de blanco; la emisora en 1.5 em, negrita y blanca; la ayuda en 1.25 em y
    80 % de blanco;
  - la fuente es la de GTK por defecto.
- **HiDPI:** se dibuja con el factor de escala del monitor, así los logos se ven nítidos.

### El comportamiento (la clase `Dial` de `applet.js`, igual)

- **Al abrir:** muestra "…" y arranca la cuenta del cierre. Pide `GET /estado`.
  - Si no responde: "cassette-fm no responde" y se cierra a los 2 s.
  - Si la radio está prendida y se oye acá: empieza.
  - Si no: `POST /encender` y empieza en modo sintonizando, vigilando que suene la música (`musica_sonando`, cada 300 ms
    con `GET /estado`).
- **Al empezar:** pide `GET /api/cadenas` (si falla, usa una sola cadena armada con el estado), `cadenas_del_dial` y
  `dial_inicial`.
- **Al elegir una emisora:** la tira se mueve en el acto y el pedido va a la cola de emisoras. Las propias van por
  `/sintonizar`, las de otras cadenas por `/api/sintonizar`, y cada pedido lleva un número para ignorar el error de uno
  viejo.
  - Si responde bien: aplica el estado (`volumen_tras_respuesta`), reinicia la cuenta y vigila la música.
  - Si falla: muestra el error 2 s sin cerrar el dial.
- **El volumen:** va a su propia cola (`POST /volumen {valor}`). Subirlo desmutea.
- **Espacio:** `POST /alternar`, de a uno por vez.
- **Al entrar a una cadena:** se recuerda la emisora elegida en cada cadena durante esa apertura
  (`emisora_al_entrar`).

### La instalación

- **Los paquetes**, en `scripts/lib/instalador.sh` (`paquetes_dial_de FAMILIA`):

  | Familia | Paquetes |
  |---|---|
  | apt | `python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-gtklayershell-0.1` |
  | pacman | `python-gobject python-cairo gtk3 gtk-layer-shell` |

- **`instalar.sh`:** en una sesión Wayland que no sea Cinnamon, junto con la pregunta de la fase 1, instala los que
  falten en un paso aparte. Avisa antes qué va a instalar (con `sudo`) y para qué. Si falla, avisa y sigue: queda el dial
  de la terminal.
- **`docs/setup.md`:** los paquetes para hacerlo a mano en otras distros.

## Pruebas

- **pytest, en el `.venv`:**
  - todo `dial_logos.py`, con los casos de `logic.test.js` que correspondan;
  - el controlador `Dial`, con un `pedir` y un reloj falsos: abrir, prender, empezar, moverse, cambiar de cadena, la
    cola, una falla, el cierre a los 8 s, la vigilia de la música y el volumen;
  - el lanzador: con Python+GTK se abre el dial de GTK; sin él, la terminal; `dial_abierto` reconoce al dial de GTK;
  - el instalador: los paquetes según la familia; que pregunta e instala solo en Wayland fuera de Cinnamon; que si
    falla, sigue.
- **El dibujo:** una prueba que corre `/usr/bin/python3 dial_gtk.py --captura` (se saltea si no hay GTK3 en el sistema)
  y revisa la imagen: el tamaño, el logo del centro opaco, los costados desvanecidos y el recuadro de textos. Las mismas
  capturas sirven para comparar a ojo con el dial de Cinnamon.
- **A mano en esta PC (X11):** el dial como ventana común contra una radio falsa, con logos de prueba; las teclas, las
  animaciones, el cierre y el atajo que lo cierra.
- **La prueba real:** la versión con layer-shell, en el equipo del amigo (Arch + Hyprland).

## Lo que queda al implementador

- El tamaño de la fuente base (el `em`): la de GTK por defecto.
- Cuántas paradas tiene el degradado del desvanecido.
- Cómo se ve el logo genérico si falta el archivo: un círculo gris.
- Los detalles del tick de la animación (`add_tick_callback`).
