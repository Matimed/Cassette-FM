# Prueba en real del sitio central (versión de desarrollo)

Para levantar la rama `cadenas-compartidas` **al lado** de la radio que usás todos los días, sin tocarla:

- La radio de siempre corre desde `~/.local/share/cassette-fm/estable/` (copia de `main`, `v0.1.0`) y sigue conectada al
  relay de siempre, `cassette-fm.onrender.com` con la imagen `matimed/cassette-relay:latest`. **No se toca.**
- La de desarrollo usa un sitio aparte en Render (imagen `matimed/cassette-relay:dev`, ya publicada) con su base en Neon, y
  en esta PC una instancia aparte (sus carpetas, puerto 7711 y su propio Soloist), que se arma en la parte C.

Las claves del sitio de desarrollo ya están generadas en `~/.config/cassette-fm-dev/sitio-dev.env` (permisos 600):
`CODIGO_GRUPO` y `ADMIN_PASSWORD`. Mirálas con `cat ~/.config/cassette-fm-dev/sitio-dev.env` cuando las tengas que pegar.

## A. La base en Neon (5 minutos)

1. Entrá a <https://neon.tech> y creá una cuenta (sirve con GitHub).
2. *Create project*: nombre `cassette-fm-dev`, Postgres 16 o 17, región **AWS US East (N. Virginia)** (es la más cercana a
   la región de Render que elijas en B; si elegís otra región en Render, elegí la equivalente acá).
3. En el panel del proyecto, *Connect* (o *Connection details*): elegí la base `neondb`, el rol que viene por defecto y
   **desactivá "Connection pooling"** (la conexión directa, sin `-pooler` en el host). Copiá la *connection string*: es del
   tipo `postgresql://usuario:clave@ep-algo-123.us-east-1.aws.neon.tech/neondb?sslmode=require`.
   - Si la ves sin `?sslmode=require` al final, agregáselo.
   - Esa cadena **es una clave**: no la pegues en ningún chat ni archivo del repo.

El sitio crea sus tablas solo al arrancar la primera vez.

## B. El servicio en Render (10 minutos)

1. En <https://dashboard.render.com>: *New* → *Web Service* → *Existing Image*.
2. Imagen: `docker.io/matimed/cassette-relay:dev`.
3. Nombre: `cassette-fm-dev` (la dirección va a ser `https://cassette-fm-dev.onrender.com`, o parecida si el nombre ya
   está tomado: anotá la que te dé).
4. Región: **Virginia (US East)**. Plan: **Free**.
5. *Environment Variables* (Add from .env → pegá; o una por una):
   - `CODIGO_GRUPO` = el de `sitio-dev.env`
   - `ADMIN_PASSWORD` = el de `sitio-dev.env`
   - `DATABASE_URL` = la cadena de Neon de la parte A
   - (opcional) `LIMITE_TRAFICO_GB` = `5` — es el valor por defecto; el corte es al 95 %.
   - **No** cargues `PORT`: Render la pone solo.
6. *Advanced* → *Health Check Path*: `/salud`.
7. *Create Web Service* y esperá el primer despliegue (1–3 minutos).

**Comprobar que anda:**

```fish
curl -s https://cassette-fm-dev.onrender.com/salud            # tiene que decir: ok
```

y en el log del servicio (pestaña *Logs* en Render) no tiene que aparecer "sin DATABASE_URL" (si aparece, la variable no
quedó cargada y todo estaría en memoria).

**Para la administración** (listar o borrar cuentas) desde esta PC, sin escribir la clave a mano:

```fish
set -x CASSETTE_ADMIN (grep ^ADMIN_PASSWORD ~/.config/cassette-fm-dev/sitio-dev.env | cut -d= -f2)
cassette-dev admin https://cassette-fm-dev.onrender.com listar
set -e CASSETTE_ADMIN
```

(`cassette-dev` existe desde la parte C; antes, el mismo comando funciona con
`~/Documentos/Proyectos/cassette-fm/.worktrees/cadenas-compartidas/.venv/bin/cassette`).

**Cuando cambie el código del sitio:** `docker build -t matimed/cassette-relay:dev relay/ && docker push
matimed/cassette-relay:dev` desde el worktree, y en Render *Manual Deploy* → *Deploy latest reference*. Nunca
`:latest` mientras conviva con la radio de siempre.

## C. La instancia de desarrollo en esta PC

Ya está armada (27/11): carpetas en `~/.local/share/cassette-fm/dev/` (copia de tus emisoras, logos y la API key de
Soloist; config sin `[nube]`, con `puerto = 7711`, `bus_nombre = "radio_dev"`, `mpris = false`, `[lan]` apagada y Soloist en
el 9788 como "cassette-fm dev"), las unidades `cassette-fm-dev` y `cassette-soloist-dev` (sin habilitar: no arrancan solas
al prender la PC) y el comando `cassette-dev`, que es `cassette` apuntando a todo eso. `cassette-dev start`/`stop` solo
tocan las dos unidades de desarrollo, nunca la radio de siempre, el DJ ni Ollama.

| | Radio de siempre | Desarrollo |
|---|---|---|
| Código | `~/.local/share/cassette-fm/estable` | el worktree `.worktrees/cadenas-compartidas` |
| Datos | `~/.config/cassette-fm`, `~/.local/state/cassette-fm`, `~/.cache/cassette-fm` | `~/.local/share/cassette-fm/dev/{config,estado,cache}` |
| Servicios | `cassette-fm`, `cassette-soloist`, `cassette-dj` | `cassette-fm-dev`, `cassette-soloist-dev` (comparte el DJ) |
| API local | 127.0.0.1:7710 | 127.0.0.1:7711 |
| Soloist | dispositivo "cassette-fm", 9787 | dispositivo "cassette-fm dev", 9788 |
| Sink de audio | `radio_virtual` | `radio_dev` |
| MPRIS y teclas | sí | no |
| Comando | `cassette` | `cassette-dev` |
| Sitio | `cassette-fm.onrender.com` (protocolo viejo) | `cassette-fm-dev.onrender.com` |

Lo que falta te toca a vos (piden tu celular o tu navegador), en este orden:

1. **Emparejar el Soloist de desarrollo** (una sola vez). Abrí Spotify en el celular, en la misma Wi-Fi, y corré:

   ```fish
   ~/.local/share/cassette-fm/soloist/bin/soloist -n "cassette-fm dev" \
       -k (cat ~/.local/share/cassette-fm/dev/config/cassette-fm/soloist.key) \
       -D ~/.local/share/cassette-fm/dev/soloist/datos -C ~/.local/share/cassette-fm/dev/cache/cassette-fm/soloist --pair
   ```

   (Con la unidad `cassette-soloist-dev` detenida: comparten la carpeta de datos.) Tocá el ícono de dispositivos y elegí
   **«cassette-fm dev»**; termina solo con «pairing complete, credentials stored». Quedó bien si existe
   `~/.local/share/cassette-fm/dev/soloist/datos/settings`; si no, la radio salta de emisora en emisora sin sonar y el
   log de Soloist dice «waiting for login».

   **Si no aparece en el celular:** con las redes de Docker levantadas, Soloist se anuncia con la IP de un puente de
   Docker (172.x) en vez de la de la LAN, y el celular no llega. Emparejá desde el **Spotify de escritorio de esta PC**,
   que sí llega a esa IP. (Lo mismo vale si algún día hay que volver a emparejar la radio de siempre.)
2. **Darle permiso de Spotify** a la instancia de desarrollo (se abre el navegador; su token es propio):

   ```fish
   cassette-dev spotify login
   ```

3. **Levantarla**: `cassette-dev start`, y `cassette-dev list` tiene que mostrar tus emisoras.
4. **Con el sitio de la parte B andando, registrarla**:

   ```fish
   cassette-dev registrar https://cassette-fm-dev.onrender.com
   systemctl --user restart cassette-fm-dev
   ```

   Te pide el código del grupo (el de `sitio-dev.env`) y tu nombre de usuario para el sitio.

**Ojo:** las dos instancias usan tu misma cuenta de Spotify, que suena en un dispositivo a la vez. Cuando sintonices en la
de desarrollo, la de siempre se calla y avisa, y al revés. Pueden estar levantadas las dos, no sonando las dos. Para
escuchar la de desarrollo en esta PC: `cassette-dev on` (su volumen es aparte: `cassette-dev vol 50`).

## D. La prueba

1. `cassette-dev cuenta` → conectado, publica.
2. `cassette-dev web` → abrí el link en el celular (o escaneá el QR) y tocá **Entrar**.
3. En la web: tu PC en línea, tus emisoras de Spotify; elegí una y escuchala (la de siempre se va a callar).
4. Cambiá de emisora desde la web y desde `cassette-dev next`.
5. *Manual Deploy* → *Restart service* en Render: al volver, la cadena tiene que seguir ahí y la PC reconectarse sola.
6. (Opcional) recuperar la cuenta: desde la web, *Sumar una PC* → en la notebook `cassette registrar --link <link>`.
7. Mirá el uso de tráfico del mes después de un rato de escucha (`/api/estado` lo trae; la web lo va a mostrar en el
   plan 3) y comparalo con el *Bandwidth* del panel de Render.

## E. Emisoras de otras cadenas (con una segunda cuenta)

Para ver una emisora ajena hace falta otra cuenta con la cadena publicada. Se usa la notebook (o cualquier otra PC con
cassette-fm) y la instancia de desarrollo de esta PC, las dos contra `https://cassette-fm-dev.onrender.com`. Antes, subí a
Render la imagen `:dev` con el código nuevo (ver «Cuando cambie el código del sitio», arriba).

1. **Registrar la segunda cuenta.** En la notebook: `cassette registrar https://cassette-fm-dev.onrender.com` (usuario y
   nombre distintos; el código del grupo es el de `sitio-dev.env`), con alguna emisora de Spotify propia, y reiniciá su
   servicio.
   (Si preferís probar con esta PC como segunda cuenta, `cassette-dev registrar` con otro usuario solo sirve en una
   instancia sin cuenta; la de desarrollo ya tiene la tuya, así que lo más simple es la notebook.)
2. **Ver las cadenas.** En esta PC: `cassette-dev cadenas` → tu cadena primero y la de la otra cuenta después, con sus
   emisoras (los logos se bajan solos la primera vez).
3. **Sintonizar la de la otra cuenta.** `cassette-dev tune otra/Rock` (con el usuario y la emisora reales; `cassette-dev on` si
   querés oírla acá). Tiene que sonar el mismo tema que en la notebook, dentro de 1–2 s. Con las dos andando, pedile un tema
   al DJ o corré la agenda desde la notebook: en esta PC se reacomoda en menos de un segundo, sin cortar.
4. **Ver la presencia.** Con la sesión de la notebook (`cassette web` allá, abrir el link en el navegador y copiar la cookie
   `sesion`), desde cualquier lado:

   ```fish
   curl -s -H "Cookie: sesion=<la cookie>" https://cassette-fm-dev.onrender.com/api/presencia
   ```

   La cuenta de la notebook tiene que ver a la de esta PC escuchando su emisora (y esta no se ve a sí misma). Lo mismo con
   `/api/cadenas`: cada emisora lista a quienes la escuchan. Con `cassette-dev status` y `cassette-dev cadenas` se ve del
   otro lado.
5. **Que el dueño la borre.** En la notebook, `cassette borrar "Rock"`: la radio de esta PC se apaga con el aviso «la
   emisora ya no está en la cadena de …».
6. **Nadie manda en la radio ajena.** Un `curl -X POST -H "Cookie: …" "…/api/sintonizar?pc=<id de la PC de la otra cuenta>"`
   con tu sesión contesta 404 («esa PC no es de tu cuenta»).
7. (Opcional) cortar la conexión con el sitio (sin red un momento, o pausando el servicio en Render) con una ajena sonando: sigue con lo último
   que llegó; sintonizar otra ajena falla con «no hay conexión con el sitio central».

La cookie de sesión es una credencial: no la pegues en chats ni en el historial.

## Volver atrás

- Sitio de desarrollo: borrarlo en Render y el proyecto en Neon. No afecta a nada más.
- Instancia de desarrollo: `systemctl --user disable --now cassette-fm-dev cassette-soloist-dev` y borrar
  `~/.local/share/cassette-fm/dev`.
- La radio de siempre no cambia en ningún caso; su respaldo de antes de separarla está en
  `~/.local/share/cassette-fm/estable/respaldo/`.
