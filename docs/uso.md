# Uso diario

Cómo se maneja cassette-fm una vez instalado ([`setup.md`](setup.md)): comandos, applet, dial, atajos, emisoras y
Spotify. El DJ tiene su propio documento: [`dj.md`](dj.md).

## La idea en una línea

Todas las emisoras "están sonando" todo el tiempo, pero **la radio solo suena si alguien la escucha**. Esta PC es un
oyente más (su monitor local), igual que otra PC por la red o el teléfono por el sitio central. Cuando nadie escucha durante
un minuto, la radio se duerme sola; abrir un stream o elegir una emisora sin oyentes la despierta. No hay un "apagar":
dejar de escuchar en todos lados es apagarla, y `cassette stop` la baja del todo. En la web, pausar (también desde los controles del
teléfono o los auriculares) o bajar el volumen a 0 es dejar de escuchar: cierra el audio, y subirlo desde 0 lo reabre.

## Comandos

| Comando | Qué hace |
|---|---|
| `cassette on` / `mute` / `toggle` | empezar a escuchar acá, dejar de escuchar acá o alternar (al escuchar suena lo que corresponde *ahora*; si el servicio estaba detenido, `on` lo levanta) |
| `cassette next` / `prev` | emisora siguiente o anterior (en el orden de `estaciones.json`, con vuelta); si nadie escuchaba, te vuelve el primer oyente |
| `cassette saltar` (o `skip`) | corta el tema que suena y pasa al siguiente de la agenda. En una emisora tuya que compartís, el salto vale para todos sus oyentes (cambia su agenda, como un pedido); en una de otra cadena, solo para vos. Si el DJ tenía algo preparado para esa emisora, lo descarta. También: el botón «Saltar tema» de la web (o la tecla `s`), «Saltar tema» en el menú del applet y la tecla `s` en los diales |
| `cassette tune <nombre>` | sintoniza por nombre o por el comienzo (`cassette tune reg`); con `usuario/emisora` sintoniza una emisora de otra cadena (`cassette tune juan/Rock`, ver [Emisoras de otras cadenas](#emisoras-de-otras-cadenas)) |
| `cassette vol 70` / `+5` / `-5` | volumen; en 0 dejás de escuchar acá (como un mute) y subirlo vuelve a escuchar |
| `cassette status` | qué suena y cuántos oyentes tiene (`dormida` si nadie escucha) |
| `cassette list` | emisoras y cantidad de temas |
| `cassette cadenas` | tu cadena y las de los demás, con sus emisoras y quién escucha cada una (`▶` la que suena) |
| `cassette dial` (o `cassette sintonizar`) | **el comando para empezar**: lo mismo que `cassette cadenas`, pero para elegir: ↑ ↓ emisora, ← → cadena, Enter sintoniza (también una ajena) y prende la radio para oírla acá si no sonaba, + − volumen, Espacio escuchar/parar, s salta el tema, q sale. La lista se refresca sola cada 5 s |
| `cassette dial --ventana` | para un atajo o el clic del módulo de Waybar: abre el dial de logos (el del applet de Cinnamon, si el sistema tiene GTK3) o, si no, este mismo dial en su propia terminal, donde Enter sintoniza y la cierra; si ya está abierto, lo cierra (ver [Waybar y Hyprland](#waybar-y-hyprland)) |
| `cassette rescan` | vuelve a leer `estaciones.json` y la música de cada emisora |
| `cassette stop` / `start` | apaga o levanta todo (radio, Soloist, DJ y el contenedor de Ollama); `stop` libera la memoria, sobre todo la del DJ |
| `cassette serve` | levanta el servicio a mano (sin systemd) |
| `cassette locutor mutear` / `desmutear` | no oír (o volver a oír) las voces del locutor en esta radio; se recuerda al reiniciar y también se cambia desde la web (ver [`dj.md`](dj.md#mutear-al-locutor)) |
| `cassette dj limpiar [emisora]` | vacía las intervenciones reservadas del DJ (de todas las emisoras o de una), borra sus clips y cancela el pedido en curso, sin parar la radio (no toca la voz que está sonando; ver [`dj.md`](dj.md#limpiar-el-dj)) |

Los comandos de emisoras ([`nueva`, `borrar`, `renombrar`, `mover`, `icono`](#emisoras)), de Spotify
([`spotify login`, `spotify estado`](#spotify)), del DJ (`dj …`, ver [`dj.md`](dj.md)) y de acceso por red (`lan`,
ver [`setup.md`](setup.md#4-escuchar-desde-otra-pc-opcional); `registrar`, `web`, `cuenta` y `admin`, ver
[Escuchar en otro lado](#escuchar-en-otro-lado)) están en sus secciones.

## Applet de Cinnamon

Un ícono en el panel con el nombre de la emisora (vacío si la radio está dormida).

| Acción | Efecto |
|---|---|
| Rueda del mouse | hacia arriba, emisora siguiente; hacia abajo, la anterior (sin prender el sonido de esta PC si otro la está escuchando) |
| Clic izquierdo | escuchar o dejar de escuchar acá (con el servicio detenido, lo levanta) |
| Clic derecho | menú de cadenas y emisoras para elegir una (ver [El menú por cadenas](#el-menú-por-cadenas)), **Nueva emisora…** y **Ordenar y borrar emisoras…** |
| Pasar el mouse | tooltip con emisora, tema y volumen; si el servicio no está, dice que no responde |

En los ajustes del applet se cambia el puerto, si se muestra el nombre y el atajo del dial.

### El menú por cadenas

Con la PC registrada en el sitio, el clic derecho muestra **una entrada por cadena**, empezando por **Tu cadena**. Cada
una abre un submenú con sus emisoras:

- La que suena lleva ▶. Al lado de cada emisora aparece quién más la escucha, por ejemplo `Rock  · Ana, Juan +1` (nunca vos).
- Una cadena sin emisoras dice «(sin emisoras)».
- Elegir una emisora de tu cadena la sintoniza como siempre.
- Elegir una de otra cadena la pide al sitio, así que puede tardar unos segundos. Si no se puede (por ejemplo, el dueño la
  sacó o no hay conexión con el sitio central), aparece una notificación con el motivo.
- Con una sola cadena (sin cuenta o sin sitio), el menú es como antes: las emisoras sueltas.

En modo remoto (la radio de otra PC por la LAN o Tailscale, ver [Escuchar en otro lado](#escuchar-en-otro-lado)) el menú y el
dial muestran lo mismo: cadenas, oyentes y sintonizar de otras cadenas, a través del servidor de la LAN de esa PC.

**Nueva emisora…** abre un modal para crear una emisora, de Spotify o de carpeta: nombre, origen (el link de una playlist
o una carpeta con música, que se elige con *Carpeta…*), idioma, voz (con ▶ para escucharla) y logo (*Examinar…*).

**Ordenar y borrar emisoras…** (debajo de *Nueva emisora…*; no está en modo remoto) abre un modal con las emisoras de esta PC y
botones ▲, ▼ y ✕ en cada fila. ▲ y ▼ corren `cassette mover`; ✕ cambia la fila por «¿Borrar «X»? No se puede deshacer.» con
*Borrar* y *Cancelar*, y *Borrar* corre `cassette borrar --si` (saca la emisora de `estaciones.json`; sus canciones y su logo
no se tocan). Cuando la radio releyó, la lista se vuelve a armar con lo que ella contesta (también si el comando falló).
Mientras tanto los botones quedan quietos un instante; con la radio apagada la lista sale vacía.

### El dial

`Super+Alt+Espacio` abre una tira con los logos de las emisoras, la que suena agrandada en el centro:

| Tecla / gesto | Efecto |
|---|---|
| ◀ ▶ | cambia de emisora |
| ▲ ▼ | cambia de cadena (la tira rueda en vertical y da toda la vuelta) |
| + − o RePág / AvPág | volumen de a 5 (en 0 se apaga) |
| Barra espaciadora | mutea / desmutea (igual que el clic en el applet o la tecla de pausa) |
| Enter, Escape o el mismo atajo | lo cierra (también se cierra solo a los 8 s sin tocar nada) |
| Clic en un logo / rueda | sintoniza / cambia de emisora |

Si la radio estaba apagada, abrir el dial la prende. Las emisoras sin logo usan uno genérico (ver [Logos](#logos)).

El dial abre en la cadena de lo que suena:

- Arriba del nombre de la emisora aparece el **nombre de la cadena** (no se muestra si hay una sola).
- Sobre cada logo aparece quién más la escucha (nunca vos).
- Al pasar a otra cadena con ▲ ▼ se sintoniza enseguida la emisora centrada: la última que elegiste en esa cadena con el
  dial abierto; si no hay, la primera con oyentes; si no, la primera. Las cadenas de otros sin emisoras se saltean.
- Con una sola cadena (sin cuenta o sin sitio), todo queda como antes: sin nombre de cadena y solo las emisoras.

## Atajos de teclado

`cassette atajos` (ya lo hace `instalar-escritorio.sh`) registra estas teclas sin pisar las que ya uses ni las que cambies a mano:

| Tecla | Acción |
|---|---|
| `Super+Alt+→` / `Super+Alt+←` | emisora siguiente / anterior |
| `Super+Alt+↑` / `Super+Alt+↓` | volumen +10 / −10 (en 0 se apaga; subir lo enciende) |

El atajo del dial (`Super+Alt+Espacio`) se cambia en los ajustes del applet.

### Teclas multimedia y parlantes Bluetooth

Mientras corre el servicio, la radio se queda con las teclas multimedia (las del teclado y los botones de un parlante o
auriculares Bluetooth, que llegan como teclas) y aparece en el applet de sonido de Cinnamon con el tema, el artista y la
emisora:

| Tecla / botón | Acción |
|---|---|
| Siguiente (dos toques en un JBL) | emisora siguiente |
| Anterior (tres toques) | emisora anterior |
| Play/pausa (un toque) | prende o apaga la radio (al volver entra con el tema en curso) |

Mientras la radio corre, otros reproductores (un video en el navegador, por ejemplo) no reciben esas teclas: Cinnamon se
las da al último programa que las pidió.

## Waybar y Hyprland

Fuera de Cinnamon, en Wayland (lo instala `scripts/instalar-wayland.sh`, ver
[`setup.md`](setup.md#15-hyprland-sway-y-otros-escritorios-wayland)):

- **El módulo de Waybar** se ve como el ícono del applet: mientras suena y se oye, las barritas de puntos que suben y
  bajan y el nombre de la emisora (`Emisora · @usuario` si es de otra cadena); si suena pero no se oye en esta PC, solo
  el nombre; apagada, el casete (el de Nerd Fonts si tenés una; si no, 📼 o la palabra). Al pasar el mouse, el tema, el
  volumen y los oyentes.

  | En el módulo | Acción |
  |---|---|
  | Clic | abre o cierra el dial en una ventana |
  | Clic derecho | escuchar / parar (`cassette toggle`) |
  | Clic del medio | abre la ventana de **emisora nueva** (`cassette nueva --ventana`) |
  | Rueda | emisora siguiente / anterior |

  Las clases CSS (`sonando`, `muda`, `apagada`, `caida`) van en `#custom-cassette-fm` para cambiarle el estilo.
- **El dial** es el mismo de logos del applet ([El dial](#el-dial)): la tira arriba de la pantalla, ← → emisora, ↑ ↓
  cadena, + − volumen, Espacio mutea, Esc o Enter cierran, y se cierra solo a los 8 s. Con gtk-layer-shell va por encima
  de todo; en GNOME es una ventana sin bordes. Sin GTK3 en el sistema, se abre el dial de la terminal.
- **En Hyprland**, `Super+Alt+R` lo abre y lo cierra. En otro compositor, atale un atajo a `cassette dial --ventana`.
- **Emisora nueva**: `cassette nueva --ventana` abre una ventana GTK3, la misma del applet de Cinnamon: nombre, origen
  (el link de una playlist de Spotify o una carpeta, con «Carpeta…»), idioma, voz y logo. «Crear» corre `cassette nueva`
  y, si sale bien, se cierra; si no, muestra el error en la ventana. Como el dial, necesita GTK3 en el Python del
  sistema (si no, avisa en el escritorio que uses `cassette nueva` desde una terminal). Tiene la clase (app-id)
  `cassette-fm.nueva` (no es redimensionable, así que los compositores de mosaico suelen dejarla flotando; si el tuyo no,
  una regla con esa clase). Atale un atajo, o usá el clic del medio del módulo de Waybar (si ya tenías el módulo
  instalado, `cassette wayland` te avisa que le sumes `"on-click-middle": "cassette nueva --ventana"` a su bloque).

## Emisoras

Las emisoras viven en `~/.config/cassette-fm/estaciones.json`, una lista en el orden en que se rotan. Formato completo en
[`configuracion.md`](configuracion.md#estacionesjson-las-emisoras). Se manejan con comandos, sin editar el archivo:

| Comando | Qué hace |
|---|---|
| `cassette nueva "Synthwave F.M." <link o carpeta>` | crea una emisora de Spotify (con el link de una playlist tuya) o de carpeta (con su ruta), con un DJ de voz propia, y la sintoniza (ver abajo). `cassette nueva --ventana` abre la ventana para completarlo (Wayland) |
| `cassette borrar "sing"` | la saca de `estaciones.json`, preguntando antes (`--si` no pregunta); si sonaba, pasa a la primera. No toca la música ni la caché de Spotify |
| `cassette renombrar "sing" "Cantemos"` | le cambia el nombre (si sonaba, sigue en ella). El orden de los temas sale del nombre: después de renombrarla queda en otro punto de su lista |
| `cassette mover "sing" arriba` | cambia el lugar de una emisora en `estaciones.json` sin tocar el resto del archivo: `arriba` o `abajo` la corren un lugar, o un número la manda a esa posición (`cassette mover "sing" 1` la hace primera; 1 es la primera). Si ya está ahí (la primera hacia arriba, la última hacia abajo) no cambia nada y lo dice; una posición fuera de 1 a la cantidad de emisoras es un error. Si la radio contesta, `arriba`, `abajo` y la posición cuentan sobre las emisoras que ella muestra (las que no cargó —Spotify sin red, playlist vacía, carpeta sin audio— no ocupan lugar y quedan donde estaban lo mejor posible); si no contesta, sobre el archivo. La radio relee con el rescan: el dial, el applet y la cadena publicada toman el orden nuevo, y la que sonaba sigue sonando |
| `cassette icono "Power F.M." ~/Descargas/power.png` | le pone un logo (`--quitar` se lo saca) |
| `cassette peticiones "sing" no` | activa (`si`) o desactiva (`no`) que la emisora acepte peticiones del público: imprime «"sing": peticiones del público activadas\|desactivadas». La radio lo toma con el rescan, como cualquier cambio de `estaciones.json`. En `cassette nueva`, `--sin-peticiones` la crea cerrada |
| `cassette voces` | lista los alias de voz que puede usar una emisora nueva, con su idioma y las emisoras que ya los usan (`--json`, para el applet) |

El nombre de las emisoras se busca sin importar mayúsculas. También se puede editar `estaciones.json` a mano y aplicarlo
con `cassette rescan` (sin cortar la música). Si quedó mal escrito, la radio sigue con las emisoras que tenía y el
comando muestra el error con la línea; si está mal escrito **al arrancar**, el servicio no levanta
(`journalctl --user -u cassette-fm -n 20`).

**`cassette nueva`** agrega la emisora a `estaciones.json` con un alias de `[voces]` (de cassette-dj) que no use otra
emisora, al azar; el idioma sale de la voz. `--voz sarah` elige una, `--idioma es` pide una en español, `--icono` le
pone logo. Si la playlist no es tuya o está vacía, o la carpeta no existe o no tiene música (mp3, flac, ogg o m4a, también
en subcarpetas), no se guarda nada. Dos emisoras pueden usar la misma playlist o la misma carpeta: cada una va por otro
tema (el orden sale del nombre); con una carpeta repetida avisa y la crea igual.

```fish
cassette nueva "Synthwave F.M." https://open.spotify.com/playlist/4iHcTVQbU4QvIJV5Xao0fs
cassette nueva "Rock Nacional" ~/Música/Rock          # una carpeta: se guarda con su ruta absoluta
cassette nueva "Jazz" /media/disco/música/jazz --voz daniela
```

Si el argumento no es el link de una playlist, se toma como la ruta de una carpeta (con `~` o relativa a donde estás; en
el modal del applet, mejor *Carpeta…*, `~` o una ruta absoluta). Si esta PC publica tu cadena, la emisora de carpeta nueva
entra en ella como las demás (ver [Emisoras de carpetas en la cadena](#emisoras-de-carpetas-en-la-cadena)).

**Desde la web.** Con una PC que publica en línea, el menú ⋮ de la web (y, en la compu, el botón debajo del dial) tiene
**Nueva emisora…**: nombre, de dónde sale la música (el link de una playlist de Spotify o una carpeta de tu música),
idioma y voz del DJ. La web no puede mandar rutas ni comandos: la carpeta se elige de una lista que arma tu PC, y **solo
salen las subcarpetas de primer nivel de la raíz de música (`raiz_musica`, por defecto `~/Música`) que tienen música y
todavía no son una emisora**. El nombre admite letras, números, espacios y `. , ' - _ ( ) ! ? + :` (hasta 60 caracteres, sin
empezar con punto ni guion); para otro nombre o una ruta cualquiera, `cassette nueva` o la ventana. La emisora nueva no se
sintoniza sola. Se pueden crear hasta 10 por hora. El resultado aparece en el aviso de la web («Rock: creada desde la web»)
y en una notificación de escritorio de esa PC («Se creó la emisora Rock desde la web» o «No se pudo crear…»), así te enterás
aunque no hayas sido vos.

### Logos

Cada emisora puede tener un `"icono"` (PNG, JPG o SVG; ruta absoluta o relativa a `~/.config/cassette-fm/`).
`cassette icono` copia la imagen a `~/.config/cassette-fm/iconos/` y se la asigna. Sin logo (o si el archivo no está), el
applet y el dial usan uno genérico, que es el único que viene en el repositorio.

Una emisora de **Spotify** sin `"icono"` usa sola la **imagen de su playlist**, recortada en círculo con fondo
transparente (PNG de 512 px, como los logos propios). Se baja al crearla y se vuelve a mirar en cada rescan: si cambiás
la tapa de la playlist, el logo la sigue. Un logo puesto a mano (`cassette icono`, `cassette nueva --icono`, *Examinar…*
en el applet) siempre manda y nunca se pisa; `cassette icono … --quitar` vuelve a la imagen de la playlist. Si la playlist
no tiene imagen, queda el genérico. Es el mismo logo que ven el applet, el dial y la web (se publica al sitio).

## Spotify

Cómo se instala está en [`setup.md`](setup.md#2-emisoras-de-spotify-opcional). Una vez andando:

- `cassette spotify estado` muestra la cuenta y cuántos temas tiene cada emisora de Spotify, y avisa cuando al build de
  Soloist le quedan menos de 14 días. `cassette spotify login` vuelve a pedir el permiso en el navegador si hiciera falta.
- Una emisora de Spotify se comporta como una local: el mismo orden mezclado, se entra con el tema empezado y el DJ
  habla igual, con la música bajada. Spotify encadena los temas sin cortes.
- Al sintonizar suena un segundo de estática hasta que arranca la música. El primer tema sale directo por Soloist
  (~0,3 s) y la lista de los que siguen viaja en paralelo; si Spotify tarda (hay noches de 3–10 s), puede oírse un
  microcorte de una décima cuando llega.
- Los temas se guardan en `~/.cache/cassette-fm/spotify.json`: el `rescan` solo los vuelve a bajar si la playlist cambió,
  y si Spotify no responde usa los guardados.
- **Una sola cuenta, un solo dispositivo.** Premium reproduce en un dispositivo a la vez: si ponés Spotify en otro
  dispositivo (el celular), la radio se apaga y avisa. Y si sintonizás una emisora de Spotify, la radio toma el control
  de tu cuenta.
- A veces Soloist no logra cargar un tema (le pasa a algunos, de a ratos, aunque en la app suenen) y pasa al siguiente en
  menos de un segundo, o toca otra versión del tema. La radio lo acepta (en el log: «Soloist salteó …») y sigue desde lo
  que suena. Lo mismo si salteás rápido desde la app.
- Si una emisora no empieza a sonar, la radio se recupera sola (reintenta, cambia de emisora, reinicia el servicio con un
  freno de 10 minutos); el detalle está en [`arquitectura.md`](arquitectura.md#recuperación-cuando-spotify-no-arranca).

### Sin Spotify Premium

Sin Premium (o sin Soloist, o con `activo = false` en `[spotify]`) la radio anda igual con tus carpetas y con las
emisoras de carpetas de todas las cadenas. Las de Spotify se siguen viendo en el applet, los diales, la web y
`cassette cadenas`, pero en gris, con el logo en blanco y negro y el aviso «Solo disponible con una cuenta de Spotify
Premium»; elegirlas muestra ese aviso y no cambia nada, y «siguiente»/«anterior» las saltean. `cassette setup` pregunta
al principio si tenés Premium: si no, saltea todos los pasos de Spotify.

La radio pregunta a Spotify qué cuenta tenés al arrancar y cada 6 horas. Si Premium se vence con una emisora de Spotify
sonando, la radio se apaga con ese mismo aviso. Sin red no se da por perdida: cuenta lo último que supo.

### Peticiones

Mientras suena una emisora de Spotify, agregá un tema a la cola desde la app de Spotify (en la compu o el celular):
cuando termina el tema actual suena el tuyo y el DJ lo anuncia como **petición especial**.

- **Antes o después:** si quedan al menos `peticion_margen_segundos` (30 por defecto) del tema actual, el DJ lo presenta al
  arrancar («y ahora, una petición especial…»); si no llega, lo anuncia al terminar («eso fue una petición especial…»).
  Necesita que el tema tenga artista y título, y que el DJ esté activo.
- **La agenda se corre:** la emisora no pierde temas: mientras suena el pedido su agenda se detiene y después sigue con el
  tema que venía. Se corre lo que sonó de verdad: menos si lo salteás desde la app, y hasta 15 s más si Spotify tarda en
  pasar al siguiente (más que eso es una pausa, y la radio sigue siendo un reloj).
- **Pedidos seguidos:** varios encolados se encadenan. Si el segundo entra con tiempo, el DJ cierra el primero y presenta
  el segundo en un solo anuncio («eso fue una petición especial: …; y llega otra»). Si encolás dos con menos del margen,
  el primero queda sin mención.
- **Anuncios que ya no van:** si sacás un tema de la cola o salteás un pedido, su anuncio se descarta y no frena las
  intervenciones normales.
- Cuenta como petición todo lo que viene de la cola, aunque sea un tema de la playlist o justo el siguiente.
- Si cambiás de emisora (o reiniciás la radio) a mitad de un pedido y volvés, sigue el pedido en el segundo que
  corresponde. Los pedidos se guardan en `estado.json` (`agendas`).
- Encolar mientras habla el DJ no lo corta: solo se descarta lo que estaba previsto desde el pedido en adelante.
- Para ver qué manda Soloist al encolar: `.venv/bin/python scripts/herramientas/capturar-cola-soloist.py SALIDA.jsonl` (solo escucha;
  no cambia lo que suena).

## Escuchar en otro lado

- **Otra PC propia** (applet en modo remoto): [`setup.md`, paso 4](setup.md#4-escuchar-desde-otra-pc-opcional).
- **Teléfono, tablet o navegador** (el sitio central): [`setup.md`, paso 5](setup.md#5-escuchar-desde-cualquier-lado-opcional).

En los dos casos hay una sola transmisión: cambiar de emisora desde cualquier lado la cambia para todos, y cada
dispositivo tiene su propio volumen y su propia escucha.

### El sitio central

Si esta PC está registrada en un sitio, la radio se conecta sola al arrancar y publica tus emisoras (las de Spotify y las de carpetas). Los
comandos de la cuenta:

| Comando | Qué hace |
|---|---|
| `cassette registrar SITIO` | crea tu cuenta en el sitio (pide usuario, nombre y el código del grupo); esta PC publica tus emisoras |
| `cassette registrar --link LINK` | suma esta PC a una cuenta que ya existe, con el link que da la web (**Sumar una PC**) o el administrador |
| `cassette web` | te da el link para entrar a la web desde el celular o el navegador (un solo uso, vence en 10 minutos; con QR si hay `qrencode`) |
| `cassette cuenta` | el sitio, tu usuario, las PCs de la cuenta y si el puente está conectado; `--cerrar-sesiones` cierra todas las sesiones de la web y corta todas las invitaciones y `--borrar` borra la cuenta con todo lo que publicaste |
| `cassette admin SITIO listar\|borrar USUARIO\|link USUARIO` | para quien administra el sitio: ver cuentas, borrar una o emitir el link para asociar una PC (la clave de administración sale por pregunta o de `CASSETTE_ADMIN`) |

La web entra con ese link, sin contraseña. Muestra el dial con la emisora que suena en tu PC (se cambia tocando otro logo o
deslizando) y, a la vista, solo play, saltar tema y el volumen. Lo demás está en el menú de la ruedita (arriba a la derecha):
la calidad (incluida «Ahorro de datos»), **Instalar app**, el switch **Mutear locutor**, **Conexiones**, **Sumar una PC**,
**Nueva emisora…** (ver [Emisoras](#emisoras)), las PCs de tu cuenta (marca la que escuchás y deja **Desasociar** una, con
confirmación), lo que va del mes y **Salir**. Si tu PC está apagada o desconectada lo dice, y si se
acabó el tráfico del mes el audio se corta («Se terminó el audio de este mes») y lo demás sigue andando.

En el dial de la web cada emisora publicada lleva su logo (el `icono` de `estaciones.json` o, en las de Spotify, la imagen de
su playlist); la que no tiene aparece con sus iniciales. La web no reproduce las emisoras de carpetas de otros: las escucha
tu receptor (una PC con cassette-fm), y la web lo escucha a él.

**La web social.** Debajo del dial:

- **Ahora**: quién escucha qué en este momento (nunca vos), con la cadena de cada emisora («tu cadena» o «cadena de Juan»)
  y un botón **ir ahí** que la sintoniza en tu receptor.
- **Las cadenas**: la tuya primero y después las de los demás, con el logo de cada emisora y quién la escucha. Tocar una
  emisora la sintoniza; el título de cada cadena lleva a su página, `https://<sitio>/<usuario>`, que muestra solo esa
  cadena (con un link «← todas las cadenas»). Sin sesión, esa dirección muestra la pantalla de entrar.
- **El dial** muestra la cadena de lo que está sonando (con su nombre arriba cuando no es la tuya): arrastrar o elegir
  ahí sintoniza otra emisora de esa cadena. Una emisora con el mismo nombre en dos cadenas no se confunde: se
  distingue por la cadena.
- **Tu receptor**: si tenés más de una PC, en *Tus PCs* tocá una que esté en línea para que este navegador la use
  (queda guardada en el navegador, no en la cuenta). Si no elegís, el sitio usa la que suena. Sin ninguna PC en línea,
  la web lo dice y no se puede escuchar ni sintonizar. Ojo: si la PC que elegiste está apagada, la web dice «tu PC no
  está conectada» aunque tengas otra en línea; para usar la otra, tocala en *Tus PCs*.
- **Tráfico del mes**: en el menú ⋮ (en la compu, debajo de los controles) se ve cuánto audio se usó, por ejemplo
  «Audio del mes: 1,2 de 5 GB (25 %)». Desde el 80 % aparece además una franja arriba del dial, y desde el 95 % el audio
  se corta pero la radio sigue sonando en tu PC.
- **Por qué no suena**: si la PC no pudo cargar una emisora, la web muestra el aviso una sola vez («Rock: …»).
- **Piezas**: en el menú ⋮ (y debajo del dial) se ve cuánto del almacenamiento de las emisoras de carpetas se usó hoy, por
  ejemplo «Piezas de hoy: bajada 12 % del tope». Desde el 80 % de cualquier tope aparece una franja arriba del dial y el
  sitio deja de firmar bajadas hasta que el tope se renueve (ver «Fuera del aire»).

La presencia se consulta cada 3 s y las cadenas cada 15 s, solo con la página a la vista, y un 304 no trae cuerpo: dejar
la pestaña abierta en segundo plano no gasta tráfico del sitio (salvo el estado cada 15 s mientras se escucha).

### Invitar a alguien sin cuenta

Desde la web, **Conexiones** (en el menú ⋮ o debajo del dial) abre el centro de conexiones, donde le prestás tu receptor a alguien
que no tiene cuenta ni instaló nada. Elegís:

- un **nombre** para reconocer la invitación (1 a 40 caracteres, por ejemplo «Asado del sábado»);
- **control**: con él el invitado ve el dial (también las cadenas de los demás) y puede sintonizar, pasar al siguiente, volver
  al anterior y saltar; sin él solo escucha la emisora que suena (y no ve la lista de emisoras);
- la **duración**: 30 min, 3 h, 6 h, 12 h o 48 h (la más larga: el relevo de audio de un invitado no dura más que eso).

El sitio te da un link para compartir. Quien lo abre toca *Entrar* y escucha tu radio por WebRTC como si fueras vos, **aunque
cierres la página**; un mismo link sirve para varias personas hasta que vence o lo cortás. Cuando un invitado con control
cambia de emisora, tu PC deja un aviso («Asado del sábado puso Rock»). El centro de conexiones lista las invitaciones vigentes
con cuántos oyentes tiene cada una y cuándo vencen, y **Cortar** las termina en el acto (el invitado ve «la invitación
terminó»). Lo ves y lo cortás aunque tu PC esté apagada.

Límites y cosas a tener en cuenta:

- **Cupo:** `invitados_max` en `config.toml` (3 por defecto, de 0 a 10; ver [`configuracion.md`](configuracion.md)) invitados a la vez
  por PC. Es aparte del lugar de tus propios aparatos: un invitado nunca te lo saca. Un invitado de más ve un error y no desplaza a
  nadie. Hasta 10 invitaciones vigentes por cuenta.
- **Solo WebRTC, sin respaldo por MP3:** los invitados no caen al stream del sitio (se gastaría el tráfico del mes). Si no conecta,
  la web lo dice y reintenta sola mientras la invitación valga. En iPhone, con la pantalla bloqueada, el audio puede cortarse (la web
  avisa).
- **Nadie ve la IP de nadie:** el invitado solo recibe servidores TURN y arma la conexión solo con relevo, y tu PC también pasa por
  el relevo en esas conexiones. El costo es el doble de TURN por invitado (~90 MB por hora a 96 kbps), que cuenta para el tope del mes.
- Mientras haya invitados conectados tu radio no se duerme, y los invitados cuentan como oyentes: la presencia te muestra a vos escuchando
  esa emisora aunque no estés. Si usás Spotify en otro aparato, la radio se corta también para ellos.
- Con tu PC apagada el invitado ve la radio fuera de línea.

### Emisoras de otras cadenas

Con la PC registrada, además de tu cadena ves las de las demás cuentas del sitio y podés sintonizar sus emisoras:

```fish
cassette cadenas             # tu cadena primero, después las de los demás; 🎧 marca a quien escucha cada emisora
cassette dial                # la misma lista con un cursor: Enter sintoniza la marcada y la lista queda abierta
cassette tune juan/Rock      # la emisora «Rock» de la cadena de juan
```

`usuario/emisora` se parte en la **primera** `/` (los usuarios no tienen `/`). Una emisora tuya con una `/` en el nombre
(«AC/DC») sigue andando con `cassette tune AC/DC`. La API local lo ofrece también como `GET /api/cadenas`,
`GET /api/presencia` y `POST /api/sintonizar {"usuario", "estacion"}`.

- Suena **la agenda de su dueño** en tu receptor, con las voces del DJ si el dueño tiene DJ en esa emisora (ver «Las voces del
  DJ en las emisoras compartidas»): con el audio de tu Spotify si es una emisora de Spotify, o con las piezas que baja tu PC si
  es una de carpetas (ver abajo). Si el dueño pide un tema o corre la agenda,
  te llega solo. Tu volumen y tu escucha son tuyos.
- Si Soloist no puede cargar un tema, lo saltea solo en tu receptor y en el próximo corte te reenganchás con la agenda.
- Un pedido que hagas en una ajena de Spotify **suena para todos** los que la escuchan (y para su dueño) si la emisora acepta
  peticiones del público (la casilla «Acepta peticiones del público», marcada por defecto): tu PC se lo manda al sitio y
  el sitio lo agrega a la agenda de la emisora. Hay un tope de **un pedido sonando o en espera por persona** y por emisora (el
  tuyo cuenta hasta que termina de sonar), y el tema no puede durar más de 10 minutos. Si el sitio no lo acepta (el tope, un
  tema muy largo, o la emisora cerrada a peticiones), el pedido **suena solo para vos** y la radio te deja un aviso: «Tu
  pedido en "<emisora>" suena solo para vos: <motivo>» (con el tope: «ya tenés un pedido sonando o en espera en "<emisora>"»).
  En una emisora que no acepta peticiones, o sin conexión con el sitio, también queda solo para vos; ese pedido local se
  pierde al volver a sintonizarla. Si cortás desde la app de Spotify un pedido tuyo que suena, el corte vale para todos.
- Si el dueño la borra o la renombra, tu radio se apaga con un aviso. Sin conexión con el sitio, la que suena sigue y
  sintonizar otra ajena falla con «no hay conexión con el sitio central» (tus emisoras andan igual); al volver la conexión
  se pone al día sola. Para escuchar una ajena **de Spotify** hace falta Spotify con una cuenta Premium; para una de carpetas, no
  (ver «Sin Spotify Premium»).
- Nadie puede cambiarte la emisora, ni vos a nadie: cada cuenta maneja solo sus propios receptores.

#### Las voces del DJ en las emisoras compartidas

En una emisora publicada, cada **corte** entre dos temas tiene **una sola voz**, y la oyen todos los que la escuchan, el dueño
incluido. La fabrica quien la reserva primero en el sitio: su PC le pide el clip a *su* servicio DJ (`[dj] url`) con la
configuración que el dueño publicó para esa emisora (voz, idioma, personalidad, frecuencia…), lo sube al almacenamiento del
sitio y el sitio avisa a los demás, que lo bajan y lo tocan con el *ducking* de siempre. Un oyente que no tiene DJ (o no tiene
esa voz) igual oye las voces que fabrican otros.

- **Quién fabrica.** El dueño con su PC conectada, y cualquier oyente con el DJ activo (`[dj] activo = true` y `url`: con
  `activo = false` tu PC no fabrica nada, pero igual oye las voces de los demás) que tenga
  la voz de la emisora. Con `[dj] fabricar_para_otros = false` tu PC no reserva cortes de las emisoras de otras cadenas (solo
  toca lo que fabrican los demás); en las tuyas siempre fabrica, aunque estés solo o las oiga otro. Por defecto está en `true`.
- **Dónde hablan.** Solo en los cortes del plan de esa emisora, que es el mismo en todas las PCs (sale de la agenda del sitio y
  de la configuración publicada). Una voz que llega tarde, o de un corte que tu agenda no tiene, no se toca. Si tu copia de la
  agenda difiere de la del sitio (un pedido que solo conoce tu PC, o un salto en una ajena) tu PC ni reserva ni toca voces de
  esa emisora hasta que vuelva a coincidir.
- **Sin conexión con el sitio** (o con el dueño desconectado) vale lo de siempre: en tus emisoras habla el planificador local
  como antes, y en las ajenas suena lo que ya tenías bajado. Si el control se corta, tu PC espera 20 segundos antes de pasar
  al planificador: un corte corto no cambia nada.
- **Pedidos con poco tiempo.** Un pedido encolado cuando al tema que suena le queda menos de un minuto (aprox.) no lleva
  anuncio del DJ: la voz hay que reservarla y fabricarla antes del corte, y no alcanza el tiempo.
- **`cassette dj pedir`** en una emisora tuya publicada crea un **corte extra** que se reserva en el sitio y suena para todos.
  En una emisora ajena contesta «En una emisora ajena el DJ habla solo en sus cortes».
- **`cassette dj limpiar [EMISORA]`** también borra las voces compartidas ya bajadas (y suelta el corte que tu PC estaba
  fabricando) de esa emisora o de todas; las vuelve a traer el flujo normal si el sitio las reenvía (ver [`dj.md`](dj.md#limpiar-el-dj)).
- **Cuánto cuesta.** Las voces pesan hasta 512 KB y se borran del sitio a los pocos minutos; cuentan en la cuota del
  almacenamiento de las piezas (si el sitio la corta, no hay voces nuevas). El sitio tiene topes por cuenta (una reserva a la vez
  por emisora, 60 por hora): si te los frena tu PC espera y vuelve a probar, sin avisos.

### Peticiones del público en tus emisoras

En una emisora tuya **de Spotify** que publicás, lo que encole un oyente (desde su Spotify) suena para todos, igual que lo
que encolás vos. Se maneja por emisora con la casilla «Acepta peticiones del público» (formulario de la web y ventana de
emisora nueva) o con `cassette peticiones "<emisora>" si|no`; si la cerrás, los oyentes pueden encolar pero solo les suena
a ellos. Tus propios pedidos y tus saltos (`cassette saltar`, o el que hace la radio cuando Soloist no logra cargar un tema) también
pasan por el sitio, así que valen para todos los oyentes (también en tus emisoras de carpetas, que solo saltan). Si tu PC está
apagada, los pedidos del público quedan en la agenda del sitio y tu PC los toma al conectarse (el sitio se los manda con la
bienvenida). Un pedido tuyo que el sitio no recibió (lo hiciste sin conexión, o lo rechazó) suena igual en tu PC mientras
dura, y la radio te avisa: «Tu pedido en "<emisora>" no llegó al sitio: suena solo en esta PC».

### Emisoras de carpetas en la cadena

Las emisoras de carpetas de la PC que publica también entran en la cadena (si el sitio tiene almacenamiento de piezas:
`cassette cuenta` lo dice), y cualquiera del grupo las sintoniza con `cassette tune juan/Rock` o desde el dial, **sin
Spotify**. Para no publicar una, ponele `"publicar": false` en `estaciones.json` y `cassette rescan`.

**Si publicás.** No hay nada que hacer: mientras alguien más (otro usuario, u otra PC tuya) escuche una emisora tuya,
tu PC va recodificando y subiendo en segundo plano los próximos temas (el que suena y unos 20 por delante), a baja
prioridad de CPU y con tope de velocidad de subida. Tu PC tiene que estar prendida y conectada: si la apagás, la emisora
sigue sonando para los demás mientras queden piezas ya subidas y después pasa a *fuera del aire*. Tu propia radio no
cambia: seguís escuchando tus carpetas directo del disco, con el mismo orden de siempre. De tu PC solo sale audio de
temas de emisoras publicadas, y nunca una ruta ni un nombre de archivo (cada tema se identifica con un código que no deja
adivinar la ruta). Un tema de más de ~67 minutos no se sube. Los `.m4a` se recodifican con gst-libav (lo instala el
instalador).

**Si escuchás una ajena.** Tu PC baja a `~/.cache/cassette-fm/piezas/` el tema que suena y los dos siguientes y los toca
con su propio mpv, en el mismo segundo que el dueño (1–2 s de diferencia). Al sintonizar en frío suena la estática unos
segundos, mientras el dueño recodifica y sube el tema, y entra en el segundo justo cuando llega. La caché tiene tope
(`cache_piezas_mb`) y se vacía sola de lo que lleva más de 7 días.

**Fuera del aire.** Cuando la emisora ajena no tiene la pieza del tema que tiene que sonar, el applet, el dial (el de
logos y el de la terminal), `cassette status` y la tarjeta de la web muestran «fuera del aire» en lugar del tema, y en
vez de estática suena un pitido grave y suave cada 3 s (el mismo que se oye por la red con tu radio dormida: la
estática queda solo para «sintonizando»). Pasa cuando:

- la PC del dueño está apagada o desconectada y ya se acabaron las piezas subidas, o
- el sitio dejó de firmar bajadas, porque se llegó al 80 % de un tope diario del almacenamiento gratuito (se renueva a las
  00:00 UTC, las 21:00 de Buenos Aires) o a tu límite por hora de links.

Una emisora tuya nunca aparece fuera del aire. La radio reintenta sola (cada 30 s, y cada 5 min con un tope) y vuelve en
cuanto llega la pieza; no hace falta tocar nada. Con los topes del plan gratuito alcanzan unas 20 horas de escucha de
emisoras MP3 ajenas por día entre todo el grupo.

## Si algo falla

`journalctl --user -u cassette-fm -e` para el servicio; `Alt+F2`, escribir `lg`, pestaña *Errors* (Looking Glass) para el
applet. Más en [Problemas frecuentes](setup.md#problemas-frecuentes).
