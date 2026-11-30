# Instalador guiado: `instalar.sh` + `cassette setup` — diseño

## Intención

Un amigo que se suma al grupo hoy sigue un instructivo a mano: paquetes, clonar, scripts, crear la app de Spotify, editar
`config.toml`, guardar la clave de Soloist, emparejar, crear la emisora, registrarse. En la primera prueba real (30/11)
se trabó en pasos manuales y en dos errores del camino, que ya se arreglaron en 060e199. El usuario quiere que instalar sea
**un programita que te va guiando y hace solo lo que puede**: abre los links, escribe la configuración, corre los
scripts y, según la distro, instala los paquetes. **Para el usuario es transparente: solo corre `instalar.sh`.**

## Objetivos

- Una sola línea para empezar:
  `git clone -b cadenas-compartidas https://github.com/Matimed/Cassette-FM.git ~/cassette-fm && ~/cassette-fm/instalar.sh`
- Instala los paquetes del sistema según la distro: la familia de Debian (Mint, Ubuntu) con `apt`, y Arch con `pacman`.
- Lleva de punta a punta hasta tener **la radio andando, Spotify, la primera emisora y la cadena publicada** en el
  sitio.
- Hace solo todo lo automatizable. En lo que no se puede automatizar, abre el link en el navegador, dice exactamente qué
  hacer y espera el dato.
- **Se puede volver a correr.** Detecta qué ya está hecho y lo saltea, así que si se corta a la mitad se sigue desde
  ahí. `cassette setup` sirve también para completar una instalación existente.

## No objetivos

- **Las voces del DJ** (`instalar-dj.sh`). *Mi decisión:* en la primera versión no entran. Instalarlas no alcanza, porque
  `cassette nueva` necesita alias de voces definidos en el config de `cassette-dj`, y eso todavía es configuración a
  mano. Además, los amigos que solo publican no lo necesitan: desde 060e199 la emisora se crea sin DJ. Al final, el
  asistente menciona la guía para quien quiera voces.
- Distros fuera de la familia de Debian y de Arch: muestra la lista de paquetes y sigue, sin instalar nada.
- Usar la app de Spotify de otro: decisión del usuario, cada uno crea la suya.
- El modo remoto (la notebook que escucha otra PC por la LAN) y montar el sitio.
- Interfaz gráfica: es de terminal.

## Anti-objetivos

- Que pida la contraseña de `sudo` sin decir antes qué va a instalar y por qué.
- Que pise un `config.toml` existente o le borre algo. Solo agrega o cambia `client_id` en `[spotify]`.
- Que muestre o deje en un log la clave de Soloist, el código del grupo o los tokens. Respeta la regla del proyecto de
  no correr `systemctl status` ni `ps` con argumentos sobre Soloist.
- Que un paso fallido deje la instalación en un estado que el asistente no sepa retomar.

## Enfoques considerados

- **A. Un solo script bash** que encadena los scripts y hace las preguntas. Es lo más directo, pero la lógica
  delicada (qué está hecho, editar el TOML) queda en bash, sin tests.
- **B. Todo en `cassette setup`, en Python.** Tiene tests, pero `cassette` no existe antes de instalar, así que igual
  necesita un arranque.
- **C, elegido por el usuario: las dos partes.** Un `instalar.sh` corto en bash instala los paquetes según la distro,
  corre `scripts/instalar-radio.sh` (y `instalar-escritorio.sh` si hay Cinnamon) y le pasa la posta a
  `cassette setup`. Ese, en Python y con tests, hace la parte guiada.

## Diseño

### `instalar.sh` (raíz del repo, bash)

1. Detecta la distro por `/etc/os-release` (`ID` e `ID_LIKE`): `debian`, `ubuntu` o `linuxmint` usan apt, y `arch`
   pacman. Cualquier otra no instala paquetes.
2. Antes de pedir `sudo`, dice qué paquetes faltan y para qué. Instala solo los que faltan:
   - apt: `git python3-venv mpv pulseaudio-utils curl gstreamer1.0-tools gstreamer1.0-plugins-good xdg-utils`
   - pacman: `git python mpv libpulse curl gstreamer gst-plugins-base gst-plugins-good xdg-utils`, más
     `pipewire-pulse` si PipeWire corre y no hay servidor de PulseAudio.
3. **Comprueba GStreamer por elemento, no por nombre de paquete.** Con `gst-inspect-1.0` verifica `pulsesrc`,
   `lamemp3enc`, `audiotestsrc`, `audioconvert` y `audioresample`, que son los que usa el stream hacia la web.
   - Si falta alguno, reinstala los plugins de la distro (`gstreamer1.0-plugins-good` / `gst-plugins-good`), borra
     `~/.cache/gstreamer-1.0` y vuelve a comprobar.
   - Si sigue faltando, corta con el nombre del elemento.
   - Lo que pasó el 30/11 en Arch (Omarchy): la PC sonaba, pero a la web solo le llegaba estática, porque faltaban
     `pulsesrc` y `lamemp3enc`.
4. Comprueba que la PC sea x86_64 (si no, avisa que Spotify no va a andar) y que haya Python 3.12 o más nuevo (si no,
   dice cómo conseguirlo y corta).
5. Corre `scripts/instalar-radio.sh`. Si encuentra `gsettings` y una sesión de Cinnamon, corre también
   `scripts/instalar-escritorio.sh`.
6. Termina con `exec ~/.local/bin/cassette setup`, o con la ruta del venv si `~/.local/bin` no está en el PATH.
   Después de instalar, muestra cómo agregar `~/.local/bin` al PATH según la shell.

Es idempotente, igual que los scripts que llama.

### `cassette setup` (Python, subcomando de la CLI)

**Antes de empezar** dice qué va a hacer falta, para que nadie cree la app y después se trabe:
- Spotify **Premium**: Soloist y la Web API lo exigen, y en la plataforma cada uno escucha con su cuenta.
- Una playlist creada por él.
- El **código del grupo**, que le pasa quien lo invitó.

Pregunta "¿Seguimos? (S/n)". *Mi decisión:* sin Premium no hay camino que sirva (todo lo compartido es Spotify), así
que no se ofrece una variante sin Spotify.

Una lista de pasos. Cada uno sabe si ya está hecho, mirando archivos y la API local; si no lo está, lo hace o guía al
usuario para hacerlo. Muestra el avance ("Paso 3 de 6 · Spotify") y, al final, un resumen de qué quedó.

1. **La radio responde:** `GET /estado`. Si no responde, intenta `systemctl --user start cassette-fm` y espera.
2. **El Client ID de Spotify:** mira si `config.toml` tiene `[spotify] client_id` distinto del que trae el programa por
   defecto.
   - Si falta, abre `https://developer.spotify.com/dashboard` y explica en 3 líneas: crear una app con la Web API y
     poner como Redirect URI `http://127.0.0.1:8888/callback`, que el asistente muestra para copiar.
   - Pide el Client ID y lo valida: 32 hexadecimales.
   - Lo escribe en `config.toml`: crea el archivo si no existe, agrega `[spotify]` si no está o reemplaza la línea
     `client_id` dentro de esa sección. Después lo relee con `tomllib` y, si quedó inválido, vuelve atrás.
3. **La clave de Soloist:** mira `soloist.key`.
   - Si falta, abre `https://developer.spotify.com/dashboard/soloist`, pide la clave sin eco, la guarda con modo 600 y
     no la muestra nunca.
4. **Soloist, emparejar y el login:** corre `scripts/instalar-spotify.sh`, que ya baja Soloist, empareja, hace el login
   e instala el servicio, con la terminal heredada.
   - Antes avisa: "Abrí Spotify en el celular, en la misma Wi-Fi, y elegí «cassette-fm» en dispositivos".
   - Se saltea si ya hay token de Spotify (`spotify-token.json`) y el servicio de Soloist está instalado.
5. **La primera emisora:** si `estaciones.json` no tiene ninguna de Spotify, pide el link de una playlist propia
   (explica que tiene que estar creada por él) y un nombre, y corre lo mismo que `cassette nueva`.
   - Si falla (por ejemplo, una playlist ajena), muestra el motivo y vuelve a preguntar.
   - *Mi decisión:* con el link vacío se saltea ("la creás después con `cassette nueva`"). La PC igual se registra y
     queda como receptora: escucha las cadenas de los demás, que es lo que ya hace `registrar` con una PC sin
     emisoras.
6. **Publicar la cadena:** si no hay `cuenta.json`, pregunta "¿Ya tenés cuenta y te pasaron un link para sumar esta
   PC? (s/N)".
   - **Sí:** pide el link y hace lo mismo que `cassette registrar --link`.
   - **No:** hace el flujo de cuenta nueva de `cassette registrar`: usuario, nombre y código del grupo (sin eco; el
     texto recuerda que se lo pasa quien lo invitó), con el sitio por defecto, que está en una constante (hoy
     `https://cassette-fm-dev.onrender.com`).
   - **Si falla**, por un código incorrecto, un usuario tomado o un link vencido, muestra el motivo y vuelve a
     preguntar lo que corresponde.
   - **Si el sitio no responde**, avisa que puede estar despertando (hasta un minuto) y ofrece reintentar o dejarlo
     para después, con `cassette setup` de nuevo.
   - El paso queda **hecho** cuando existe `cuenta.json`. Después reinicia `cassette-fm` y espera hasta 90 s a que el
     puente conecte, con lo mismo que muestra `cassette cuenta`. Si no conecta, igual termina, con un aviso y el
     comando para mirarlo (`cassette cuenta`).

Al final:
- dice qué hacer: `cassette cadenas`, `cassette web` y, en Cinnamon, el atajo del dial;
- menciona la guía de voces del DJ.

**Abrir links:** con `xdg-open`, sin esperar. Si falla, imprime la URL para copiarla. El texto de cada paso dice qué
hacer en la página, así no hace falta leer otra guía.

**Ctrl+C** corta sin dejar nada a medias. Cada escritura es atómica, y al volver a correr se sigue desde el paso
pendiente.

### Documentación

- El README y `docs/setup.md` empiezan por la línea de `instalar.sh`. Lo manual queda como "qué hace por dentro" o "si
  preferís a mano".
- Los dos instructivos para amigos (Mint y Arch) se reducen a esa línea más el código del grupo.

## Lo que queda para el constructor

- Cómo detectar en bash cada paquete ya instalado (`dpkg -s` / `pacman -Qi`) y la lista exacta por distro (verificar
  los nombres de Arch).
- Cómo reutiliza `setup` el código de `nueva` y `registrar`: que la lógica quede en funciones que no dependan de
  `argparse`.
- Los textos de cada paso, en español rioplatense, cortos.
- Cómo se prueba `setup` con tests (pasos con dependencias inyectables: abrir links, `input`, `getpass`,
  `subprocess`).
