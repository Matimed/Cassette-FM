# Control de escritorio para Wayland, fase 1: Waybar y el dial de la terminal — diseño

Bean: CASSETTE-FM-cm0m. Rama `escritorio-wayland`, sale de `cadenas-compartidas`.

## Intención

El applet y el dial de logos son de Cinnamon (X11). En Wayland solo quedan la CLI, la web y las teclas multimedia por
MPRIS. El caso real es un amigo de la plataforma con Arch, Hyprland y Omarchy (30/11). Se busca darle lo esencial del
applet: ver qué suena, elegir emisoras de todas las cadenas viendo quién escucha y abrir un dial con un atajo.

El usuario lo pidió **en dos fases**:

1. **Esta:** un módulo de Waybar más el dial de la terminal (`cassette dial`) en una ventana flotante.
2. **Cuando la 1 ande:** una tira de logos propia (GTK4 + gtk4-layer-shell) para que se vea igual de bien que en X11.

## Objetivos

- En la barra de Waybar se ve la emisora que suena. Al pasar el mouse se ven el tema, el volumen y los oyentes.
- Desde el módulo:
  - clic abre el dial;
  - la rueda cambia de emisora;
  - clic derecho escucha o para (`cassette toggle`).
- Un atajo de Hyprland abre el dial flotante y centrado; apretarlo otra vez lo cierra.
- En la ventana, el dial es el mismo `cassette dial`: cadenas, emisoras, ▶ en la que suena y oyentes. Las teclas son
  ↑ ↓ emisora, ← → cadena, + − volumen, Espacio escuchar o parar, y q o Esc salir.
- `instalar.sh` lo ofrece cuando detecta Hyprland, igual que hoy instala el applet en Cinnamon.

## No objetivos

- **La tira de logos.** Queda para la fase 2.
- **Atajos de siguiente, anterior y volumen.** En Hyprland ya andan las teclas multimedia por MPRIS, y en Omarchy
  Super+Alt+flechas mueve ventanas entre grupos.
- **Instalación automática en Sway, GNOME y KDE.** La documentación explica cómo atar `cassette dial --ventana` a un
  atajo y, en Sway, cómo pegar el módulo de Waybar.
- **Un menú desplegable en Waybar.** Sus módulos custom no tienen un menú dinámico cómodo; el menú por cadenas es el
  dial.

## Anti-objetivos

- Que el atajo pise uno que el usuario ya tiene. Omarchy ya usa Super+Alt+Espacio (su menú) y Super+Alt+flechas.
- Que rompa la configuración de Hyprland o de Waybar del usuario. Antes de tocar `config.jsonc` se hace una copia; si
  la estructura del archivo no se reconoce, no se toca y se muestra qué pegar a mano.
- Que la barra lance un proceso de Python por segundo.

## Enfoques considerados

1. **Waybar más el dial de la terminal (elegido para la fase 1).** Reutiliza `cassette dial`, no agrega dependencias y es
   chico. No tiene logos.
2. **Lo anterior más una tira de logos con GTK4 y gtk4-layer-shell.** Se parece al dial de Cinnamon, pero suma
   dependencias en Arch y no se puede ver andar en esta PC (X11). El usuario lo eligió como **fase 2**, cuando la 1 ande.
3. *(Descartado)* **Un ícono de bandeja (StatusNotifierItem con DBusMenu).** Andaría en Waybar, KDE y GNOME con
   extensión, pero armar el menú por D-Bus es mucho trabajo para lo que suma frente al dial.

## Diseño

### `cassette waybar`: el módulo

- Es un proceso que no termina: Waybar lo corre con `exec` y `"return-type": "json"`, sin `interval`.
- Cada 1 s pide `GET /estado` a la API local (127.0.0.1:7710) y escribe una línea JSON solo cuando el contenido cambia.
  El formato es `{"text", "tooltip", "class"}` y lleva `flush` después de cada línea.
- `text` (el ícono va en el texto, como en el applet; el `format` del módulo es `{}`):
  - **Suena y se oye:** las barritas de puntos del applet, que suben y bajan, seguidas del nombre de la emisora (si es
    ajena, `Emisora · @usuario`). Son la misma grilla de 4×4 puntos con el mismo movimiento (`alturas` de `puntos.js`
    pasado a Python), dibujada con dos caracteres Braille (cada uno es una grilla de 2×4 puntos). Mientras suena, el
    proceso escribe un cuadro cada 90 ms, el mismo ritmo que el applet. La consulta a `/estado` sigue siendo cada 1 s.
  - **Suena pero no se oye en esta PC:** solo el nombre, sin barritas, como el applet.
  - **Apagada o dormida:** solo el casete, el glifo `md-cassette` (U+F09D4) de Nerd Fonts, que Omarchy trae. No es el
    PNG del applet, pero es la misma idea. Mostrar el PNG exacto pediría un segundo módulo de Waybar de tipo `image`;
    no vale la pena.
  - **El servicio no responde:** el casete, atenuado por la clase `caida`.
- `class`:
  - `sonando`;
  - `muda`: encendida, pero no se oye en esta PC (`monitor_local` en `false`);
  - `apagada`;
  - `caida`: el servicio no responde. En ese caso el tooltip dice "cassette-fm no responde" y el proceso sigue
    reintentando, sin morirse.
- `tooltip`: el mismo contenido que el del applet. Encendida muestra la emisora, el tema, el volumen y los oyentes; apagada
  muestra "Apagada · volumen N"; si hay aviso, lo agrega.
- La lógica que arma la línea es una función pura, con pruebas. El bucle y la llamada HTTP quedan aparte.

### `cassette dial --ventana`: el dial en una terminal flotante

- Abre una terminal nueva que corre `cassette dial` con la clase o app-id **`cassette-fm.dial`**.
- Para elegir la terminal:
  1. `xdg-terminal-exec --app-id=cassette-fm.dial …`, que es lo que usa Omarchy;
  2. si no está, `$TERMINAL` o la primera que encuentre de una lista corta, cada una con su opción de clase: foot
     (`--app-id`), kitty, alacritty y ghostty (`--class`), y gnome-terminal y konsole como último recurso, sin clase.
- En Hyprland, si ya hay una ventana `cassette-fm.dial` abierta, la cierra en lugar de abrir otra. Así el atajo funciona
  como el del dial de Cinnamon. Lo averigua con `hyprctl clients -j`.
- **Mi decisión:** en la ventana, Enter sintoniza y **cierra** el dial, como en Cinnamon. Si da error, queda abierto
  mostrándolo. En la terminal común (`cassette dial` sin `--ventana`), Enter sigue dejando la lista abierta.
- Armar la línea de comando a partir de las terminales disponibles es una función pura, con pruebas.

### `cassette hyprland`: la instalación en Hyprland y Waybar

- **Hyprland:**
  - Escribe `~/.config/hypr/cassette-fm.conf` con el atajo y las reglas de la ventana: flotante, centrada y de 875×600,
    el mismo tamaño que usa Omarchy para sus ventanas de terminal.
  - Agrega `source = ~/.config/hypr/cassette-fm.conf` a `hyprland.conf` si no está. Es idempotente.
  - Los comandos van con la **ruta absoluta** de `cassette`, porque Waybar y Hyprland no siempre tienen `~/.local/bin`
    en el PATH.
- **El atajo (mi decisión): Super+Alt+R**, de "radio". Antes de escribirlo se revisa en `hyprctl binds -j` que esté
  libre. Si está ocupado, se avisa y se deja comentado en `cassette-fm.conf` para que el usuario elija otra tecla.
- **Sintaxis de las reglas de ventana:** desde Hyprland 0.53 son `windowrule = float on, match:class …` (la que usa
  Omarchy hoy). Las versiones anteriores usan `windowrulev2`. Se elige según `hyprctl version`.
- **Waybar (mi decisión: automático con copia de resguardo):**
  - Si `~/.config/waybar/config.jsonc` (o `config`) es un único objeto con `"modules-right": [`, agrega
    `"custom/cassette-fm"` al principio de esa lista y la definición del módulo al principio del objeto.
  - La definición del módulo lleva:
    - `exec`, `return-type`, `max-length` y `"format": "{}"` (el ícono ya viene en el texto);
    - `on-click` (`dial --ventana`) y `on-click-right` (`toggle`);
    - `on-scroll-up` y `on-scroll-down` (`next` y `prev`);
    - `smooth-scrolling-threshold`, para que un giro no salte varias emisoras.
  - Antes deja una copia en `config.jsonc.cassette-fm.bak` y después recarga Waybar con `SIGUSR2`.
  - Si ya tiene el módulo, no hace nada. Si no reconoce la estructura (por ejemplo, una lista de barras), no toca el
    archivo y muestra el bloque para pegar.
- **`instalar.sh`:** si detecta Hyprland (`HYPRLAND_INSTANCE_SIGNATURE`, o `XDG_CURRENT_DESKTOP` con "Hyprland"),
  pregunta si integra cassette-fm con Hyprland y Waybar, y corre `scripts/instalar-hyprland.sh`, que llama a
  `cassette hyprland`.
- **Asistente:** en el cierre de `cassette setup`, con Hyprland dice que el dial se abre con Super+Alt+R y desde el
  módulo de la barra.

### Documentación

- `docs/setup.md`: la sección de Hyprland, más Sway, GNOME y KDE a mano.
- `docs/uso.md`: el módulo y `dial --ventana`.
- `docs/project-context.md`: una línea con el enlace a este diseño.

## Pruebas

- **Unitarias (funciones puras):**
  - la línea JSON del módulo en cada estado: sonando, ajena, muda, apagada y caída;
  - el comando de la terminal con cada combinación de terminales disponibles;
  - el texto de `cassette-fm.conf` en las dos sintaxis y con el atajo ocupado;
  - la edición de `config.jsonc`: la inserción, la idempotencia, un archivo con comentarios, una estructura no
    reconocida y la copia de resguardo.
- **A mano en esta PC:** `cassette waybar` contra el servicio real, cambiando de emisora y apagando la radio, y
  `cassette dial --ventana` en Cinnamon (abre kitty).
- **La prueba real:** en el Omarchy del amigo.

## Fase 2 (después, aparte)

Una tira de logos con GTK4 y gtk4-layer-shell que reemplace lo que abren el atajo y el clic del módulo. El módulo de
Waybar y `cassette hyprland` se mantienen; solo cambia el comando que se lanza.

## Lo que queda al implementador

- Cuánto se recorta el nombre (`max-length`, que cuenta también las barritas).
- Verificar contra la wiki de Hyprland la sintaxis de `bindd` y de las reglas de ventana en las dos versiones.
