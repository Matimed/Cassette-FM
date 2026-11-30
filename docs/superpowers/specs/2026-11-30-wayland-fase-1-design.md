# Control de escritorio para Wayland, fase 1: Waybar y el dial de la terminal — diseño

Bean: CASSETTE-FM-cm0m. Rama `escritorio-wayland`, sale de `cadenas-compartidas`.

## Intención

El applet y el dial de logos son de Cinnamon (X11). En Wayland solo quedan la CLI, la web y las teclas multimedia por
MPRIS. El caso que lo motivó es un amigo de la plataforma con Arch, Hyprland y Omarchy (30/11), pero **no se puede dar
por supuesto ese sistema**. Solo se asume Wayland y, como mucho, Hyprland. Lo que esté se aprovecha (Waybar, una Nerd
Font, `xdg-terminal-exec`); si algo no está, no se rompe nada: simplemente no se usa.

Se busca lo esencial del applet: ver qué suena, elegir emisoras de todas las cadenas viendo quién escucha y abrir un dial
con un atajo.

El usuario lo pidió **en dos fases**:

1. **Esta:** un módulo de Waybar más el dial de la terminal (`cassette dial`) en una ventana flotante.
2. **Cuando la 1 ande:** una tira de logos propia (GTK4 + gtk4-layer-shell) para que se vea igual de bien que en X11.

## Objetivos

- **Cualquier escritorio Wayland:** `cassette dial --ventana` abre el dial en una terminal nueva, y si ya está abierto lo
  cierra. Se ata a un atajo del escritorio.
- **Si usa Waybar:** un módulo con la emisora que suena, que se ve como el ícono del applet. Al pasar el mouse muestra
  el tema, el volumen y los oyentes. Clic abre el dial, la rueda cambia de emisora y el clic derecho escucha o para
  (`cassette toggle`).
- **Si es Hyprland:** el atajo Super+Alt+R abre o cierra el dial en una ventana flotante y centrada.
- Dentro de la ventana, el dial es el mismo `cassette dial`: cadenas, emisoras, ▶ en la que suena y oyentes. Las teclas
  son ↑ ↓ emisora, ← → cadena, + − volumen, Espacio escuchar o parar, y q o Esc salir.
- `instalar.sh` lo ofrece en una sesión Wayland que no sea Cinnamon.

## No objetivos

- **La tira de logos.** Queda para la fase 2.
- **Atajos de siguiente, anterior y volumen.** Ya andan las teclas multimedia por MPRIS, y muchas configuraciones (por
  ejemplo, Omarchy) usan Super+Alt+flechas.
- **Escribir la configuración de otros compositores** (Sway, niri, GNOME, KDE). La documentación explica cómo atar
  `cassette dial --ventana` a un atajo en cada uno.
- **Un menú desplegable en Waybar.** Sus módulos custom no tienen un menú dinámico cómodo; el menú por cadenas es el
  dial.

## Anti-objetivos

- Dar por supuesto algo de Omarchy: su terminal, sus fuentes, sus archivos o sus atajos.
- Que el atajo pise uno que el usuario ya tiene.
- **Dejar a Hyprland con errores de configuración.** Después de escribir, se recarga y se revisa
  `hyprctl configerrors`. Si alguno nombra nuestro archivo, se deshace todo y se muestra qué pegar a mano.
- Que rompa la configuración de Waybar. Antes de tocar `config.jsonc` se hace una copia; si la estructura del archivo
  no se reconoce, no se toca y se muestra qué pegar a mano.
- Mostrar un cuadrado en lugar de un ícono porque falta la fuente.
- Que la barra lance un proceso de Python por segundo.

## Enfoques considerados

1. **Waybar más el dial de la terminal (elegido para la fase 1).** Reutiliza `cassette dial`, no agrega dependencias y es
   chico. No tiene logos.
2. **Lo anterior más una tira de logos con GTK4 y gtk4-layer-shell.** Se parece al dial de Cinnamon, pero suma
   dependencias y no se puede ver andar en esta PC (X11). El usuario lo eligió como **fase 2**, cuando la 1 ande. De
   paso resuelve la ventana flotante en cualquier compositor con layer-shell, sin reglas de ventana.
3. *(Descartado)* **Un ícono de bandeja (StatusNotifierItem con DBusMenu).** Andaría en Waybar, KDE y GNOME con
   extensión, pero armar el menú por D-Bus es mucho trabajo para lo que suma frente al dial.

## Diseño

### `cassette waybar`: el módulo

- Es un proceso que no termina: Waybar lo corre con `exec` y `"return-type": "json"`, sin `interval`.
- Escribe una línea JSON (`{"text", "tooltip", "class"}`, con `flush`) **solo cuando el contenido cambia**:
  - pide `GET /estado` a la API local (127.0.0.1:7710) cada 1 s;
  - mientras suena, arma un cuadro nuevo de la animación cada 90 ms.
- `text` lleva el ícono, como el applet; el `format` del módulo es `{}`:
  - **Suena y se oye:** las barritas de puntos del applet, que suben y bajan, seguidas del nombre de la emisora (si es
    ajena, `Emisora · @usuario`). Son la misma grilla de 4×4 puntos con el mismo movimiento (`alturas` de `puntos.js`
    pasado a Python), dibujada con dos caracteres Braille (cada uno es una grilla de 2×4 puntos), al mismo ritmo que el
    applet.
  - **Suena pero no se oye en esta PC:** solo el nombre, sin barritas, como el applet.
  - **Apagada o dormida:** el casete.
  - **El servicio no responde:** el casete, atenuado por la clase `caida`.
- **Los glifos dependen de las fuentes instaladas.** Al arrancar, el proceso le pregunta a fontconfig (`fc-list`):
  - **Casete:** el glifo `md-cassette` (U+F09D4) si hay una fuente con "Nerd" en el nombre que lo tenga; si no, 📼
    (U+1F4FC) si hay una fuente con ese carácter; si no, la palabra `casete`. No vale cualquier fuente con U+F09D4,
    porque es un código de uso privado y Unifont CSUR, por ejemplo, tiene ahí otro dibujo.
  - **Barritas:** si no hay ninguna fuente con Braille, al sonar se muestra solo el nombre.
  - Sin `fc-list`, se toma como que no hay ninguna de las dos.
- `class`:
  - `sonando`;
  - `muda`: encendida, pero no se oye en esta PC (`monitor_local` en `false`);
  - `apagada`;
  - `caida`: el servicio no responde. En ese caso el tooltip dice "cassette-fm no responde" y el proceso sigue
    reintentando, sin morirse.
- `tooltip`: el mismo contenido que el del applet. Encendida muestra la emisora, el tema, el volumen y los oyentes;
  apagada muestra "Apagada · volumen N"; si hay aviso, lo agrega.

### `cassette dial --ventana`: el dial en una terminal

- **Si ya hay un dial abierto en ventana, lo cierra** en lugar de abrir otro, así el atajo funciona como el dial de
  Cinnamon. No depende del compositor:
  - el dial de la ventana guarda su PID en `$XDG_RUNTIME_DIR/cassette-fm/dial-ventana.pid`;
  - `--ventana` le manda SIGTERM si ese proceso sigue vivo y es nuestro dial (su `/proc/PID/cmdline` lo dice);
  - el dial atiende SIGTERM saliendo limpio, y la terminal se cierra porque su comando terminó.
- **Si no, abre una terminal nueva** que corre `cassette dial --en-ventana` y, cuando la terminal lo permite, le pone la
  clase o app-id `cassette-fm.dial` (las reglas de Hyprland la usan para que flote). Para elegir la terminal:
  1. `$TERMINAL`, si está definida;
  2. `xdg-terminal-exec --app-id=cassette-fm.dial …`, si está;
  3. la primera que encuentre de una lista corta, cada una con su opción de clase: foot (`--app-id`), kitty, alacritty,
     ghostty y wezterm (`--class`), y konsole y gnome-terminal como último recurso, sin clase.
  Sin clase, el dial abre igual, aunque en Hyprland no flota.
- Antes de abrir, comprueba que la radio responda. Si no responde, avisa con `notify-send` (si está) en vez de abrir una
  terminal que se cerraría enseguida.
- **`--en-ventana`:** Enter sintoniza y **cierra** el dial, como en Cinnamon. Si da error, queda abierto mostrándolo. En
  la terminal común (`cassette dial`), Enter sigue dejando la lista abierta.

### `cassette wayland`: la integración con Waybar y con Hyprland

Cada parte se hace solo si lo suyo está; si no, lo dice y sigue con la otra.

- **Waybar** (si existe `~/.config/waybar/config.jsonc` o `config`):
  - Si el archivo es un único objeto con una lista `modules-right`, agrega `"custom/cassette-fm"` al principio de esa
    lista y la definición del módulo al principio del objeto.
  - La definición del módulo lleva:
    - `exec`, `return-type`, `max-length`, `"format": "{}"` y `"escape": true`;
    - `on-click` (`dial --ventana`) y `on-click-right` (`toggle`);
    - `on-scroll-up` y `on-scroll-down` (`next` y `prev`);
    - `smooth-scrolling-threshold`, para que un giro no salte varias emisoras.
  - Antes deja una copia en `<config>.cassette-fm.bak`. Si existe `style.css`, le suma un bloque marcado que da margen
    al módulo y lo atenúa apagado o sin sonido. Después recarga Waybar con `SIGUSR2`.
  - Si ya tiene el módulo, no hace nada. Si no reconoce la estructura (por ejemplo, una lista de barras o un archivo que
    no se entiende), no toca el archivo y muestra el bloque para pegar.
  - Si no hay configuración de usuario de Waybar, no crea una: lo dice y muestra el bloque.
- **Hyprland** (solo dentro de una sesión de Hyprland, con `HYPRLAND_INSTANCE_SIGNATURE`; así se puede verificar). Hay
  tres maneras de escribirlo:
  - **Lua** (0.55 en adelante, si existe `~/.config/hypr/hyprland.lua`): escribe `~/.config/hypr/cassette-fm.lua` con
    `hl.bind("SUPER + ALT + R", hl.dsp.exec_cmd(…))` y
    `hl.window_rule({ name = "cassette-fm-dial", match = { class = … }, float = true, center = true, size = "875 600" })`,
    y agrega `require("cassette-fm")` a `hyprland.lua`.
  - **hyprlang** (si no hay `.lua` pero sí `hyprland.conf`): escribe `~/.config/hypr/cassette-fm.conf` y agrega
    `source = <ruta absoluta>` a `hyprland.conf`. La sintaxis de las reglas depende de `hyprctl version`:
    `windowrule = float on, match:class …` desde la 0.53, y `windowrulev2 = float, class:…` antes. Si no se sabe la
    versión, se usa la de la 0.53.
  - Los comandos van con la **ruta absoluta** de `cassette`, porque el compositor y Waybar no siempre tienen
    `~/.local/bin` en el PATH.
  - **Atajo: Super+Alt+R**, de "radio". Antes de escribirlo se revisa en `hyprctl binds -j` que esté libre. Si está
    ocupado, se avisa y se deja comentado, para que el usuario elija otra tecla.
  - **Verificación:** después de escribir se corre `hyprctl reload` y se lee `hyprctl configerrors -j`. Si algún error
    nombra `cassette-fm`, se restauran los archivos como estaban, se recarga otra vez y se muestra el bloque para
    adaptar a mano.
- **`instalar.sh`:** en una sesión Wayland (`XDG_SESSION_TYPE=wayland`) que no sea Cinnamon, pregunta si integra
  cassette-fm con el escritorio y corre `scripts/instalar-wayland.sh`, que llama a `cassette wayland`.
- **Asistente:** en el cierre de `cassette setup`, en Wayland:
  - si está el archivo de Hyprland, dice que el dial se abre con Super+Alt+R;
  - siempre menciona `cassette dial --ventana`;
  - si no se integró nada, nombra `scripts/instalar-wayland.sh`.

### Documentación

- `docs/setup.md`: la sección de Wayland, con Hyprland automático y Sway, niri, GNOME y KDE a mano.
- `docs/uso.md`: el módulo y `dial --ventana`.
- `docs/project-context.md`: una línea con el enlace a este diseño.

## Pruebas

- **Unitarias (funciones puras):**
  - la línea JSON del módulo en cada estado;
  - la animación, comparada con `puntos.js`;
  - la elección de glifos según las fuentes;
  - el comando de la terminal con cada combinación de terminales disponibles;
  - el PID del dial abierto, incluido un PID que ya es de otro proceso;
  - los textos de Hyprland en las tres sintaxis y con el atajo ocupado;
  - las líneas de inclusión;
  - la edición de `config.jsonc` y del CSS;
  - la instalación con todo, con nada y con un error de Hyprland que obliga a deshacer.
- **A mano en esta PC (Cinnamon, X11, sin la radio instalada):** `cassette waybar` contra un servicio de prueba,
  `cassette dial --ventana` (abre kitty y la segunda vez lo cierra) y `cassette wayland` con un `XDG_CONFIG_HOME`
  temporal.
- **La prueba real:** en el equipo del amigo.

## Fase 2 (después, aparte)

Una tira de logos con GTK4 y gtk4-layer-shell que reemplace lo que abren el atajo y el clic del módulo. El módulo de
Waybar y `cassette wayland` se mantienen; solo cambia el comando que se lanza.

## Lo que queda al implementador

- Cuánto se recorta el nombre (`max-length`, que cuenta también las barritas).
