# Prueba en real del sitio central (versión de desarrollo)

Para levantar la rama `cadenas-compartidas` **al lado** de la radio que usás todos los días, sin tocarla:

> Desde el 11/12/2026 (`v0.2.0`) `cadenas-compartidas` está fusionada en `main`, y la radio estable y el sitio de
> producción ya usan el sitio central: esta convivencia con la v0.1.0 terminó. La instancia y el sitio de desarrollo
> siguen sirviendo para probar antes de pasar a `main`.

- La radio de siempre corre desde `~/.local/share/cassette-fm/estable/` (copia de `main`) y está conectada a
  `cassette-fm.onrender.com`, que Render construye desde `main`. **No se toca.**
- La de desarrollo usa un sitio aparte en Render (`cassette-fm-dev`, que Render construye desde `cadenas-compartidas`) con su base en Neon, y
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

El servicio `cassette-fm-dev` está declarado en el [`render.yaml`](../render.yaml) de la raíz (rama `cadenas-compartidas`,
región Virginia, plan Free, *Health Check Path* `/salud`). Se crea junto con el de producción desde el *Blueprint*, como
dice [`relay/README.md`](../relay/README.md#publicarlo-en-render-plan-gratis). Cuando Render pida las claves de
`cassette-fm-dev`:

- `CODIGO_GRUPO` y `ADMIN_PASSWORD` = los de `sitio-dev.env`
- `DATABASE_URL` = la cadena de Neon de la parte A
- `S3_ACCESS_KEY_ID` y `S3_SECRET_ACCESS_KEY` = la clave del bucket de la parte H (`S3_ENDPOINT`, `S3_REGION` y
  `S3_BUCKET` ya vienen en el `render.yaml`)

La dirección queda en `https://cassette-fm-dev.onrender.com`. El primer build tarda unos minutos.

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

**Cuando cambie el código del sitio:** alcanza con pushear `cadenas-compartidas` a GitHub; Render redespliega
`cassette-fm-dev` solo (si el push toca `relay/`). Nunca fusionar el sitio nuevo en `main` mientras conviva con la radio
de siempre: `main` redespliega producción.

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
7. Mirá el uso de tráfico del mes después de un rato de escucha (en el menú ⋮ de la web, o en `/api/estado`) y comparalo
   con el *Bandwidth* del panel de Render.

## E. Emisoras de otras cadenas (con una segunda cuenta)

Para ver una emisora ajena hace falta otra cuenta con la cadena publicada. Se usa la notebook (o cualquier otra PC con
cassette-fm) y la instancia de desarrollo de esta PC, las dos contra `https://cassette-fm-dev.onrender.com`. Antes, subí a
GitHub `cadenas-compartidas` con el código nuevo y esperá que Render termine el deploy (ver «Cuando cambie el código del sitio», arriba).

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

## F. La web social (con la segunda cuenta)

Con las dos cuentas de la parte E, la de la notebook publicando y las dos PCs conectadas. Abrí la web de esta PC en el
navegador (`cassette-dev web`) y tené a mano la de la notebook en otra ventana o en el celular.

1. **Ahora.** Con la notebook escuchando una emisora, en esta web tiene que aparecer «<nombre> escucha <emisora>» con el
   rótulo «(cadena de …)» o «(tu cadena)»; tu propio nombre no aparece nunca. Con nadie escuchando dice «Nadie está
   escuchando ahora». Se actualiza solo, a los 3 s.
2. **Las cadenas.** Debajo, tu cadena primero y la de la otra cuenta después, cada emisora con su logo (o sus iniciales) y
   los oyentes («🎧 …»). Que el logo de una emisora que cambiaste en la notebook se actualice a los 15 s.
3. **Sintonizar de otra cadena.** Tocá una emisora de la otra cadena (o **ir ahí** en *Ahora*): el dial pasa a mostrar la
   cadena de esa emisora, con «Cadena de …» arriba, y suena lo mismo que en la notebook. Elegir en el dial otra emisora de
   esa cadena sigue en ella; tocar una tuya vuelve a tu cadena. Si las dos cadenas tienen una emisora con el mismo nombre, el
   resaltado marca solo la de la cadena que suena.
4. **La página de una cadena.** Abrí `https://cassette-fm-dev.onrender.com/<usuario de la notebook>`: solo esa cadena y
   «← todas las cadenas». Con un usuario que no existe, «Esa cadena no existe». En una ventana sin sesión, la pantalla de
   entrar.
5. **Elegir receptor.** Con una segunda PC tuya en línea, en *Tus PCs* tocala: pasa a ser «la que escuchás», el dial y el
   audio son los de ella y la elección sobrevive a recargar la página. Desasociá esa PC desde otra ventana: al recargar
   la web vuelve sola a la del sitio.
6. **Sin receptor.** Apagá la PC (o `systemctl --user stop cassette-fm-dev`): la web dice que tu PC no está conectada,
   tocar una emisora o **ir ahí** muestra ese aviso sin mandar nada y el botón de escuchar queda apagado.
7. **Tráfico.** En el menú ⋮ (en la compu, debajo de los controles) la línea «Audio del mes: … GB (… %)». Con
   `LIMITE_TRAFICO_GB` bajo (por ejemplo 0.05) en el servicio de desarrollo se prueba el aviso (franja desde el 80 %) y el corte («Se terminó el
   audio de este mes: la radio sigue sonando en tu PC», desde el 95 %).
8. **Por qué no suena.** Con Spotify cerrado en esta PC, sintonizá una emisora de la otra cadena: la web muestra el aviso
   de la PC una sola vez, no cada 3 s.
9. **Segundo plano.** Con la pestaña oculta y sin escuchar, el panel de *Bandwidth* de Render no tiene que subir (la web no
   consulta nada); escuchando, solo el estado cada 15 s.
10. **Nueva emisora desde la web.** Con la PC de desarrollo publicando y en línea: en el menú ⋮ (o el botón debajo del dial)
   **Nueva emisora…**. Probá, con `cassette-dev` y sus carpetas de prueba (nunca la música de verdad), una carpeta de las
   que ofrece la lista y el link de una playlist tuya. Tiene que aparecer «Creando X…» y a los pocos segundos «X: creada
   desde la web» (más una notificación de escritorio de esta PC); `cassette-dev list` la muestra y **no** se sintoniza
   sola. Con la PC apagada el panel dice «Tu PC que publica no está en línea» y no deja crear. Un nombre con `/` o `$(…)`
   lo rechaza el panel, y por la API a mano (`curl` con la cookie) da 400 sin que le llegue nada a la PC. Pasadas 10 en la
   hora, 429.

## G. El applet y el dial con cadenas

Prueba en real del applet de la rama (menú por cadenas, dial con ▲ ▼ y oyentes sobre los logos). Hace falta la segunda
cuenta de la parte E; sin ella se prueba la cadena propia.

**Antes de empezar, dos cuidados:**

- El applet instalado apunta al puerto `7710`, que es la radio de siempre (la estable). Por eso el puerto `7711` se pone
  **antes** de instalar el applet de la rama: abrir el dial o el menú con el puerto equivocado prendería la estable.
- Con el puerto `7711` el applet sigue llamando al `cassette` de siempre (la CLI estable) para lo que no pasa por la API.
  Si la de desarrollo no responde, el clic en el panel corre `cassette on` y **levanta la estable**; y «Nueva emisora…»
  crea la emisora en la configuración estable. Por eso: tené `cassette-dev` levantada (`cassette-dev start`) durante toda
  la prueba y no uses «Nueva emisora…».

1. **Copia de seguridad** del applet instalado, con la fecha en el nombre (si ya existía una del mismo día, `cp -a`
   copiaría adentro y no la reemplaza: se frena):

   ```fish
   set respaldo ~/cassette-applet-estable-(date +%F).bak
   if test -e $respaldo
       echo "ya existe $respaldo: no sigas, borrala o cambiale el nombre"
   else
       cp -a ~/.local/share/cinnamon/applets/cassette-fm@cassette-fm $respaldo
   end
   ```

   Anotá el nombre (`ls -d ~/cassette-applet-estable-*.bak`): es el que se usa para volver atrás.

2. **Puerto `7711`** en los ajustes del applet que ya está instalado (el viejo), con `cassette-dev` levantada. Todavía no
   se instala nada de la rama.

3. **Instalar el applet de la rama** encima del instalado (desde el worktree) y recargarlo: en Configuración del sistema
   → Applets, quitarlo y volverlo a agregar, o reiniciar Cinnamon con `Alt+F2` y `r`. (Si lo quitás, el puerto vuelve a
   `7710` al agregarlo: revisalo.)

   ```fish
   cp -a applet/cassette-fm@cassette-fm/. ~/.local/share/cinnamon/applets/cassette-fm@cassette-fm/
   ```

4. **Probar:**
   - Sin la segunda cuenta ya se puede probar lo de la cadena propia: las teclas, + − y el menú plano. Lo de las otras
     cadenas necesita la segunda cuenta.
   - el menú con las dos cadenas (▶ en la que suena, oyentes al lado de cada emisora);
   - sintonizar la emisora de la otra cuenta desde el menú (puede tardar unos segundos);
   - sintonizar una propia desde «Tu cadena», con la cuenta: la ▶ se mueve y el dial abre en esa cadena;
   - el dial con ▲ ▼ (tiene que dar la vuelta por las cadenas);
   - + − (y RePág / AvPág) para el volumen, Espacio para mutear;
   - ver a la otra cuenta sobre el logo de su emisora (nunca a vos);
   - los logos de las cadenas ajenas, sin Cinnamon de por medio:

     ```fish
     CASSETTE_LAN_URL=http://127.0.0.1:7711 python3 applet/cassette-fm@cassette-fm/lan_receiver.py logos
     ls ~/.cache/cassette-fm/logos-cadenas
     ```

     (Imprime el mapa `{"usuario/emisora": ruta}` y la carpeta tiene un archivo por logo.)
   - la misma emisora con el mismo nombre en las dos cadenas: cada una se sintoniza en su cadena, sin confundirse;
   - un error: que la otra cuenta borre una emisora y elegirla con el dial abierto (el aviso sale en el dial) y con el
     dial cerrado, desde el menú (sale una notificación);
   - quitar el applet del panel con el dial abierto: no tiene que quedar nada colgado ni errores;
   - los errores de GJS: mirá Looking Glass (`Alt+F2`, `lg`, pestaña «Errors») o `~/.xsession-errors` mientras probás.

   **Lo que no se prueba acá:** el modo remoto (la radio de otra PC por la LAN). La instancia de desarrollo tiene la
   `[lan]` apagada; eso queda cubierto por los tests.

5. **Volver atrás:** restaurar la copia (la del paso 1), poner el puerto `7710` otra vez y recargar el applet.

   ```fish
   rm -rf ~/.local/share/cinnamon/applets/cassette-fm@cassette-fm
   cp -a ~/cassette-applet-estable-AAAA-MM-DD.bak ~/.local/share/cinnamon/applets/cassette-fm@cassette-fm
   ```

   (Con la fecha de tu copia.)

## H. Emisoras de carpetas (las piezas en Backblaze B2)

Para que las emisoras de carpetas se compartan, el sitio de desarrollo necesita el bucket de B2 (diseño en
[`2026-12-01-cadenas-mp3-r2-design.md`](superpowers/specs/2026-12-01-cadenas-mp3-r2-design.md); el bucket, la clave y la
regla de 7 días, en [`setup.md`](setup.md#51-montar-el-sitio-una-sola-vez)). **Lo que hay que cargar en Render** (servicio
`cassette-fm-dev` → *Environment*), sin escribir ningún valor secreto en el repo ni en un chat:

| Variable | Valor |
|---|---|
| `S3_ENDPOINT` | `https://s3.us-east-005.backblazeb2.com` |
| `S3_REGION` | `us-east-005` (la del endpoint: sin ella se firma con `auto`, y con B2 hay que poner la región real) |
| `S3_BUCKET` | `cassette-fm-piezas-dev` |
| `S3_ACCESS_KEY_ID` | el `keyID` de la clave limitada a ese bucket (lectura, escritura, listado y borrado) |
| `S3_SECRET_ACCESS_KEY` | la `applicationKey` de esa clave (B2 la muestra una sola vez: guardala en `~/.config/cassette-fm-dev/sitio-dev.env`, que ya es modo 600, y no en el repo) |
| `PIEZAS_LIMITE_B_DIA` | `2500` (clase B por día: lo que tiene la cuenta gratis) |
| `PIEZAS_LIMITE_C_DIA` | `2500` (clase C por día) |
| `PIEZAS_LIMITE_SALIDA_DIA_GB` | `1` (bajada por día) |
| `PIEZAS_LIMITE_A`, `PIEZAS_LIMITE_B`, `PIEZAS_LIMITE_SALIDA_GB` | `0` (sin tope mensual: B2 gratis no los tiene) |

Los cuatro últimos grupos son los valores por defecto de la imagen, así que no hace falta cargarlos salvo que quieras
cambiar un tope; las cinco `S3_*` sí: las tres primeras ya vienen en el [`render.yaml`](../render.yaml) y las dos claves se
cargan al crear el Blueprint (parte B). Si cambiás alguna después en *Environment*, Render reinicia el servicio solo.

**Comprobar que el sitio las ve.** En el log de Render no tiene que aparecer ningún error de configuración al arrancar, y
`cassette-dev cuenta` en esta PC tiene que decir «el sitio guarda las piezas de las emisoras de carpetas» (si dice que no
tiene almacenamiento, faltan las `S3_*` o están incompletas).

**La prueba.** Con la notebook como segunda cuenta (parte E) y una emisora de carpeta de esta PC:

1. En la notebook, `cassette tune <usuario de esta PC>/<emisora de carpeta>`. Al principio suena la estática; anotá cuántos
   segundos tarda en entrar el tema. Con la pieza ya subida tiene que ser cosa de unos segundos (el arranque en frío: la pieza
   suena mientras se baja, aunque la red sea lenta); si el dueño la tiene que recodificar y subir primero, suma ese tiempo.
   En `/api/estado` el pedido con arranque cuenta dos clase B.
2. Comparalo al oído con esta PC (`cassette-dev on`, misma emisora): tiene que haber 1–2 s de diferencia como mucho.
3. Cortá la red de esta PC 5 minutos: la notebook no tiene que notarlo (la ventana ya subió ~20 temas).
4. Apagá `cassette-fm-dev` en esta PC y esperá a que se acaben las piezas subidas: la notebook tiene que mostrar «fuera del
   aire» (applet, `cassette status`, la web).
5. Mirá `/api/estado` (campo `piezas`) o el menú ⋮ de la web, y comparalo con el panel de B2 (*Caps & Alerts*, *Reports*):
   las operaciones y la bajada tienen que cuadrar con lo contado.

## Volver atrás

- Sitio de desarrollo: borrarlo en Render y el proyecto en Neon (y, si ya no lo vas a usar, el bucket de B2 y su clave). No afecta a nada más.
- Instancia de desarrollo: `systemctl --user disable --now cassette-fm-dev cassette-soloist-dev` y borrar
  `~/.local/share/cassette-fm/dev`.
- La radio de siempre no cambia en ningún caso; su respaldo de antes de separarla está en
  `~/.local/share/cassette-fm/estable/respaldo/`.
