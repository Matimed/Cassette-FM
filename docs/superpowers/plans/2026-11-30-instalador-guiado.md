# Instalador guiado — plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** que instalar cassette-fm sea correr `instalar.sh`. El script instala lo del sistema según la distro y le pasa
la posta a `cassette setup`, que guía paso a paso (abre links, escribe la configuración, corre los scripts) hasta tener
Spotify, la primera emisora y la cadena publicada.

**Architecture:** son dos partes.

- **`instalar.sh`:** en bash, en la raíz del repo, con sus funciones en `scripts/lib/instalador.sh` para poder probarlas.
  Detecta la distro, instala los paquetes que faltan, comprueba los elementos de GStreamer y corre
  `scripts/instalar-radio.sh` (y `instalar-escritorio.sh` si hay Cinnamon). Al final hace `exec cassette setup`.
- **`cassette setup`:** en Python (`src/cassette_fm/asistente.py`). Es una lista de pasos, y cada uno sabe si ya está
  hecho. Todo lo de afuera (preguntas, abrir links, procesos, la API local) entra por un `Entorno` inyectable.
  Reutiliza `cassette nueva` y `cassette registrar` tal cual están en `cli.py`.

**Tech Stack:** bash, Python 3.12 (stdlib: `tomllib`, `getpass`, `subprocess`), pytest.

**Spec:** [`docs/superpowers/specs/2026-11-30-instalador-guiado-design.md`](../specs/2026-11-30-instalador-guiado-design.md)

## Global Constraints

- **Rama y commits:**
  - Rama `cadenas-compartidas`.
  - Commits en español, terminados en `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
  - Solo rutas explícitas, nunca `git add -A`.
- **TDD con RED real:** correr los tests nuevos contra el código viejo y pegar la falla. Tests con
  `.venv/bin/pytest -q` desde la raíz del worktree.
- **Textos al usuario** en español rioplatense, cortos.
- **Secretos:** nunca se muestran ni se escriben en un log la clave de Soloist, el código del grupo ni los tokens. No se
  corre `systemctl status` ni `ps` con argumentos sobre Soloist.
- **`config.toml`:** nunca se pisa ni se le borra nada. Solo se agrega o cambia `client_id` dentro de `[spotify]`.
- **`sudo`:** antes de pedirlo se dice qué paquetes se instalan y para qué.
- **Paquetes:**
  - apt: `git python3-venv mpv pulseaudio-utils curl gstreamer1.0-tools gstreamer1.0-plugins-base
    gstreamer1.0-plugins-good xdg-utils`
  - pacman: `git python mpv libpulse curl gstreamer gst-plugins-base gst-plugins-good xdg-utils`, más
    `pipewire-pulse` si no está instalado `pulseaudio`.
- **Elementos de GStreamer que se comprueban:** `pulsesrc lamemp3enc audiotestsrc audioconvert audioresample`.
- **Constantes:**
  - sitio por defecto: `https://cassette-fm-dev.onrender.com`;
  - dashboard: `https://developer.spotify.com/dashboard`;
  - Soloist: `https://developer.spotify.com/dashboard/soloist`;
  - Redirect URI: `http://127.0.0.1:8888/callback`, armada con `ConfigSpotify().puerto_login`.
- **No objetivos:** las voces del DJ, el modo remoto y montar el sitio.
- **No tocar** la radio estable (`~/.local/share/cassette-fm/estable`, unidades `cassette-fm`, `cassette-dj` y
  `cassette-soloist` de esta PC), ni correr `instalar.sh` ni `cassette setup` de verdad en esta PC: se prueba con tests
  y dobles.

## Review Focus

- **Un `config.toml` que ya tiene cosas** (otras secciones, comentarios, `[spotify]` con o sin `client_id`, un
  `[spotify.algo]`): se cambia solo esa línea y todo lo demás queda igual, byte a byte. Lo prueba
  `test_escribir_client_id_conserva_el_resto` en Task 2.
- **Volver a correr con todo hecho:** no pregunta nada, no abre nada, no corre nada, y sale con 0. Lo prueba
  `test_todo_hecho_no_pregunta_nada` en Task 3.
- **La clave de Soloist** nunca pasa por `decir` y queda con modo 600. Lo prueba `test_la_clave_no_se_muestra` en
  Task 2.
- **El registro falla** (código malo, sitio dormido): muestra el motivo y ofrece reintentar. Si el usuario no quiere,
  termina con 1 y el aviso "volvé a correr `cassette setup`". Lo prueba `test_registro_fallido_reintenta_o_deja`
  en Task 3.
- **Falta un elemento de GStreamer después de instalar** (lo que pasó en Arch el 30/11): `instalar.sh` borra la caché
  de GStreamer, reinstala los plugins, vuelve a mirar y, si sigue faltando, corta nombrando el elemento. Lo prueban
  `test_elementos_gst_faltantes` y `test_familia_y_paquetes` en Task 1.

---

### Task 1: `instalar.sh` y sus funciones

**Files:**
- Create:
  - `instalar.sh` (raíz, ejecutable)
  - `scripts/lib/instalador.sh`
- Test: `tests/test_instalador_sh.py`

**Interfaces** (funciones bash de `scripts/lib/instalador.sh`; todas imprimen en stdout):
- `familia_distro [ARCHIVO_OS_RELEASE]`: imprime `apt`, `pacman` u `otra`.
  - Lee `ID` e `ID_LIKE`, por defecto de `/etc/os-release`.
  - `debian`, `ubuntu` o `linuxmint` en cualquiera de los dos da `apt`.
  - `arch` da `pacman`.
- `paquetes_de FAMILIA`: los paquetes de Global Constraints, uno por línea. Con `pacman`, suma `pipewire-pulse` si
  `pacman -Qi pulseaudio` falla.
- `paquetes_faltantes FAMILIA`: de `paquetes_de`, los que no están instalados (`dpkg -s` / `pacman -Qi`).
- `elementos_gst_faltantes`: de los cinco elementos, los que `gst-inspect-1.0 --exists` no encuentra, uno por línea.
- `plugins_gst_de FAMILIA`: `gstreamer1.0-plugins-base gstreamer1.0-plugins-good` /
  `gst-plugins-base gst-plugins-good`.

`instalar.sh` hace, en orden:

1. **Paquetes:** `familia_distro`.
   - Con `otra`, muestra la lista de apt como referencia y sigue sin instalar.
   - Si no, si hay faltantes, los lista con una línea de para qué ("la radio, el audio y el stream a la web") y corre
     `sudo apt install -y …` o `sudo pacman -S --needed --noconfirm …`.
2. **GStreamer:** `elementos_gst_faltantes`.
   - Si falta alguno: `rm -rf "${XDG_CACHE_HOME:-$HOME/.cache}/gstreamer-1.0"`, reinstala `plugins_gst_de`
     (`apt install --reinstall` o `pacman -S`) y vuelve a mirar.
   - Si sigue faltando, corta con exit 1 y "falta el elemento de GStreamer X: sin él la web no recibe el audio".
3. **Arquitectura:** si `uname -m` no es `x86_64`, avisa que Spotify (Soloist) no va a andar y sigue.
4. **La radio:** `scripts/instalar-radio.sh`, que ya comprueba Python 3.12. Si `XDG_CURRENT_DESKTOP` contiene
   `Cinnamon` y existe `gsettings`, corre también `scripts/instalar-escritorio.sh`.
5. **PATH:** si `~/.local/bin` no está en el PATH, muestra cómo agregarlo según `basename "$SHELL"`:
   - fish: `fish_add_path ~/.local/bin`;
   - bash o zsh: `export PATH="$HOME/.local/bin:$PATH"` en `~/.bashrc` / `~/.zshrc`.
6. **El asistente:** `exec "<repo>/.venv/bin/cassette" setup`.

- [ ] **Step 1: Write the failing tests** en `tests/test_instalador_sh.py`. Cada uno corre `bash -c 'source
  scripts/lib/instalador.sh; …'` con `subprocess.run` y un `PATH` de prueba con comandos falsos (scripts en `tmp_path`)
  delante del real:
  - **`test_familia_y_paquetes`:**
    - `familia_distro` con un os-release `ID=linuxmint\nID_LIKE="ubuntu debian"` da `apt`;
    - con `ID=arch`, `pacman`;
    - con `ID=cachyos\nID_LIKE=arch`, `pacman`;
    - con `ID=fedora`, `otra`;
    - `paquetes_de apt` incluye `gstreamer1.0-plugins-good` y `xdg-utils`;
    - `paquetes_de pacman`, con un `pacman` falso que falla para `-Qi pulseaudio`, incluye `pipewire-pulse`, y con uno
      que lo encuentra, no.
  - **`test_paquetes_faltantes`:** con un `dpkg` falso que da 0 solo para `mpv`, `paquetes_faltantes apt` no lista
    `mpv` y sí `curl`.
  - **`test_elementos_gst_faltantes`:** con un `gst-inspect-1.0` falso que da 1 para `pulsesrc` y `lamemp3enc`, la
    salida es exactamente esas dos líneas. Con uno que da 0 siempre, la salida es vacía.
  - **`test_instalar_sh_tiene_sintaxis_valida`:** `bash -n instalar.sh` y `bash -n scripts/lib/instalador.sh` salen
    con 0, e `instalar.sh` es ejecutable.
  - **`test_instalar_sh_termina_en_el_asistente`:** el texto de `instalar.sh` contiene `cassette" setup` en una línea
    `exec`, y `instalar-radio.sh` aparece antes que ella.
- [ ] **Step 2: Run** `.venv/bin/pytest -q tests/test_instalador_sh.py`. Se espera que falle: no existen los archivos.
- [ ] **Step 3: Implement** `scripts/lib/instalador.sh` e `instalar.sh` según el bloque Interfaces. Con `set -euo
  pipefail` en `instalar.sh`, pero no en la biblioteca, que se usa con `source`.
- [ ] **Step 4: Run** `.venv/bin/pytest -q tests/test_instalador_sh.py`. Se espera que pase.
- [ ] **Step 5: Commit** con `git add instalar.sh scripts/lib/instalador.sh tests/test_instalador_sh.py` y el mensaje
  "Instalador: instalar.sh instala los paquetes según la distro, comprueba GStreamer y sigue con cassette setup".

---

### Task 2: el asistente, primera parte (la configuración de Spotify)

**Files:**
- Create: `src/cassette_fm/asistente.py`
- Test: `tests/test_asistente.py`

**Interfaces** (Produces, en `asistente.py`):
- **Constantes:** `SITIO_POR_DEFECTO`, `URL_DASHBOARD`, `URL_SOLOIST`, con los valores de Global Constraints.
- **`redirect_uri() -> str`:** `f"http://127.0.0.1:{ConfigSpotify().puerto_login}/callback"`.
- **`@dataclass class Entorno`**, con estos campos:
  - `rutas: Rutas`
  - `puerto: int`
  - `repo: Path`: la raíz del proyecto.
  - `unidades: Path`: `~/.config/systemd/user`.
  - `preguntar: Callable[[str], str]`
  - `preguntar_secreto: Callable[[str], str]`
  - `abrir: Callable[[str], None]`
  - `correr: Callable[[list[str]], int]`: un proceso con la terminal heredada; devuelve el código de salida.
  - `estado: Callable[[], dict | None]`: `GET /estado` de la API local, o None si no responde.
  - `nueva: Callable[[str, str], int]`: `(nombre, link)` y el código de `cassette nueva`.
  - `registrar: Callable[[str | None, str | None], int]`: `(sitio, link)` y el código de `cassette registrar`.
  - `decir: Callable[[str], None] = print`
  - `dormir: Callable[[float], None] = time.sleep`
- **`client_id_valido(texto: str) -> bool`:** 32 caracteres hexadecimales, sin espacios alrededor.
- **`falta_client_id(archivo: Path) -> bool`:** es True si pasa cualquiera de estas cosas:
  - el archivo no existe;
  - no se puede leer con `tomllib`;
  - no tiene `spotify.client_id`;
  - `client_id` es igual a `ConfigSpotify().client_id`.
- **`escribir_client_id(archivo: Path, client_id: str) -> None`:**
  - Crea el archivo y su carpeta si no existen.
  - Si no hay una línea `[spotify]` exacta, agrega al final `\n[spotify]\nclient_id = "<id>"\n`.
  - Si la hay, reemplaza la línea `client_id = …` de esa sección (hasta el próximo encabezado `[`), o inserta una debajo
    del encabezado.
  - Escritura atómica (`.tmp` y `os.replace`).
  - Relee con `tomllib`. Si falla, restaura el contenido original y lanza `ErrorConfig`.
- **Los pasos:** `@dataclass class Paso: titulo: str; hecho: Callable[[Entorno], bool]; hacer: Callable[[Entorno],
  bool]`. `hacer` devuelve False si el usuario lo deja para después o no se pudo, y eso corta el asistente.
  - **`paso_radio`:**
    - Hecho si `estado()` no es None.
    - Si no, corre `systemctl --user start <config.unidad("cassette-fm")>` y espera hasta 20 s (`dormir(1)` entre
      intentos).
  - **`paso_client_id`:**
    - Hecho si `not falta_client_id(rutas.config)`.
    - Si no:
      - abre `URL_DASHBOARD`;
      - explica: crear una app con la Web API, Redirect URI `redirect_uri()`, copiar el Client ID;
      - pregunta hasta que `client_id_valido`;
      - `escribir_client_id`.
  - **`paso_soloist`:**
    - Hecho si `rutas.config.with_name("soloist.key")` existe y no está vacío.
    - Si no, abre `URL_SOLOIST`, pide la clave con `preguntar_secreto` hasta que no esté vacía y la guarda con modo 600
      (archivo creado con `os.open(…, 0o600)`). Nunca la muestra.

- [ ] **Step 1: Write the failing tests** en `tests/test_asistente.py`, con un `Entorno` de prueba. El fixture `ent`:
  - usa `config.Rutas` sobre `tmp_path`;
  - `preguntar` y `preguntar_secreto` sacan respuestas de listas;
  - `abrir`, `correr` y `decir` anotan en listas;
  - `estado` devuelve un dict configurable;
  - `dormir` no espera.

  Tests:
  - **`test_client_id_valido`:** `"c8f7703801e64bc890d65527fc620248"` es True; con 31 caracteres, con una `g`, o vacío,
    False.
  - **`test_falta_client_id`:** es True sin archivo, con `[spotify]` vacío y con el id por defecto. Es False con otro
    id válido.
  - **`test_escribir_client_id_conserva_el_resto`:**
    - El archivo:
      `'# mío\npuerto = 7711\n\n[spotify]\n# app\nclient_id = "viejo"\n\n[spotify.extra]\nx = 1\n\n[dj]\nactivo = true\n'`.
    - Después de escribir `"a"*32`, el contenido es el mismo con solo `client_id = "aaaa…"` cambiado.
    - Sin archivo, se crea con `[spotify]` y el id.
    - Con `[dj]` y sin `[spotify]`, se agrega `[spotify]` al final y `[dj]` queda igual.
  - **`test_paso_client_id_abre_el_dashboard_y_repregunta`:** con las respuestas `["no-sirve", "b"*32]`, abre
    `URL_DASHBOARD`, `decir` recibió algo que contiene `redirect_uri()` y el archivo quedó con `"b"*32`.
  - **`test_la_clave_no_se_muestra`:**
    - Con `preguntar_secreto` → `["", "CLAVE-SECRETA"]`, `soloist.key` contiene `CLAVE-SECRETA`.
    - `stat` da modo `0o600`.
    - Ninguna línea de `decir` contiene `CLAVE-SECRETA`.
    - Se abrió `URL_SOLOIST`.
  - **`test_paso_radio_la_levanta`:**
    - `estado` da None dos veces y después `{}`.
    - `correr` recibió `["systemctl", "--user", "start", config.unidad("cassette-fm")]`.
    - `hacer` da True.
    - Si nunca responde, da False.
- [ ] **Step 2: Run** `.venv/bin/pytest -q tests/test_asistente.py`. Se espera que falle: no existe el módulo.
- [ ] **Step 3: Implement** lo del bloque Interfaces.
- [ ] **Step 4: Run** `.venv/bin/pytest -q tests/test_asistente.py`. Se espera que pase.
- [ ] **Step 5: Commit** con `git add src/cassette_fm/asistente.py tests/test_asistente.py` y el mensaje "Asistente:
  la radio, el Client ID de Spotify y la clave de Soloist, guiados".

---

### Task 3: el asistente, segunda parte, y `cassette setup`

**Files:**
- Modify:
  - `src/cassette_fm/asistente.py`
  - `src/cassette_fm/cli.py` (subcomando `setup` y `_setup()`)
- Test:
  - `tests/test_asistente.py`
  - `tests/test_cli.py`

**Interfaces:**
- Consumes: todo lo de Task 2.
- Produces:
  - **`paso_spotify`:**
    - Hecho si existen `rutas.spotify_token` y `unidades / "cassette-soloist.service"`.
    - Si no, avisa "Abrí Spotify en el celular, en la misma Wi-Fi, y elegí «cassette-fm» en dispositivos" y corre
      `[str(repo / "scripts" / "instalar-spotify.sh")]`.
    - Con código distinto de 0, False.
  - **`paso_emisora`:**
    - Hecho si `cli._tiene_emisoras_de_spotify(rutas)`.
    - Si no, explica que la playlist tiene que estar creada por él y pide el link.
      - Vacío: "la creás después con `cassette nueva`" y True (se saltea).
      - Si no, pide un nombre (no vacío) y llama a `nueva(nombre, link)`. Con un código distinto de 0, vuelve a pedir
        el link.
  - **`paso_cuenta`:**
    - Hecho si `cuenta.leer(rutas) is not None`.
    - Si no, pregunta "¿Ya tenés cuenta y te pasaron un link para sumar esta PC? (s/N)".
      - Sí: pide el link y llama a `registrar(None, link)`.
      - No: avisa que el código del grupo se lo pasa quien lo invitó y llama a `registrar(SITIO_POR_DEFECTO, None)`.
    - Si el código es distinto de 0, pregunta "¿Probás de nuevo? (S/n)". Si no quiere, dice "Cuando quieras, volvé a
      correr `cassette setup`" y devuelve False.
    - Con 0:
      - corre `systemctl --user restart <unidad("cassette-fm")>`;
      - espera hasta 90 s, de a 3 s, a que `(estado() or {}).get("sitio", {}).get("conectado")`;
      - si no conecta, avisa que mire `cassette cuenta` y devuelve True igual.
  - **`PASOS`:** la lista `[paso_radio, paso_client_id, paso_soloist, paso_spotify, paso_emisora, paso_cuenta]`.
  - **`correr_asistente(e: Entorno) -> int`:**
    - Si todos los pasos están hechos, dice "Ya está todo instalado" más el cierre, y devuelve 0 sin preguntar nada.
    - Si no:
      1. Muestra los requisitos (Spotify Premium, una playlist creada por vos, el código del grupo que te pasa quien te
         invitó) y pregunta "¿Seguimos? (S/n)". Con "n", devuelve 1.
      2. Recorre los pasos mostrando "Paso i de 6 · titulo" y saltea los hechos.
      3. Si un `hacer` da False, devuelve 1.
      4. Al final, el cierre: `cassette cadenas`, `cassette web`, el atajo del dial si hay Cinnamon y que las voces del
         DJ están en `docs/setup.md`. Devuelve 0.
  - **`cli.py`:** el subcomando `setup` ("te guía para dejar todo andando: Spotify, tu primera emisora y tu cadena en el
    sitio"). `_setup(cfg, rutas, puerto) -> int` arma el `Entorno` real:
    - `input` y `getpass`;
    - `abrir` con `subprocess.Popen(["xdg-open", url])` y, si falla, imprime la URL;
    - `correr` con `subprocess.call`;
    - `estado` con `_llamar(puerto, "GET", "/estado")` y None ante `_ErrorCli`;
    - `nueva` con `_nueva(argparse.Namespace(nombre=…, playlist=…, voz=None, idioma=None, icono=None), cfg, rutas,
      puerto)`;
    - `registrar` con `_registrar(argparse.Namespace(sitio=…, link=…, usuario=None, nombre=None, pc=None), rutas)`;
    - `repo = Path(cassette_fm.__file__).resolve().parents[2]`;
    - `unidades` con `$XDG_CONFIG_HOME` o `~/.config`, más `systemd/user`.

    `KeyboardInterrupt` da 130 y "Cortado: volvé a correr `cassette setup` para seguir desde acá". `setup` corre aunque
    `config.toml` no exista o esté roto (con `config.Config()`), como hoy `cuenta`.

- [ ] **Step 1: Write the failing tests:**
  - **`test_todo_hecho_no_pregunta_nada`:**
    - Con todo hecho: estado `{}`, config con otro id, `soloist.key`, el token, la unidad, una emisora de Spotify en
      `estaciones.json` y `cuenta.json` (usar `cuenta.guardar` o el mismo formato que `tests/test_cuenta.py`).
    - `correr_asistente` devuelve 0, y las listas de preguntas, `abrir` y `correr` quedan vacías.
  - **`test_recorre_los_pasos_pendientes_en_orden`:**
    - Solo faltan la emisora y la cuenta.
    - Las respuestas son `["", "", "n"]`: seguir, saltear la emisora y "no tengo link".
    - `registrar` falso devuelve 0, y después `estado` da `{"sitio": {"conectado": True}}`.
    - Devuelve 0.
    - `registrar` recibió `(SITIO_POR_DEFECTO, None)`.
    - `correr` recibió el restart.
    - `decir` mostró "Paso 5 de 6" y "Paso 6 de 6".
  - **`test_emisora_fallida_vuelve_a_pedir`:** `nueva` devuelve 1 y después 0, y se la llamó dos veces con los datos de
    cada respuesta.
  - **`test_registro_fallido_reintenta_o_deja`:**
    - `registrar` devuelve 1 y el usuario responde "n" a "¿Probás de nuevo?". `paso_cuenta.hacer` da False y `decir`
      menciona `cassette setup`.
    - Con "s" y un segundo intento que da 0, da True.
  - **`test_registro_con_link`:** a "¿tenés link?" responde "s" y después el link. `registrar` recibe `(None, link)`.
  - **`test_puente_que_no_conecta_no_traba`:** `estado` nunca trae `conectado`. `hacer` da True, `decir` menciona
    `cassette cuenta` y no hubo más de 31 `dormir`.
  - **`test_spotify_corre_el_script`:** sin token, `correr` recibe la ruta de `instalar-spotify.sh` y el aviso de
    emparejar se dijo antes. Con código 1, da False.
  - **En `tests/test_cli.py`:**
    - `test_setup_esta_en_la_cli`: `main(["setup", "--help"])` sale con `SystemExit(0)`.
    - `test_setup_ctrl_c`: con `asistente.correr_asistente` reemplazado por una función que lanza `KeyboardInterrupt`,
      `main(["setup"])` devuelve 130.
- [ ] **Step 2: Run** `.venv/bin/pytest -q tests/test_asistente.py tests/test_cli.py -k "asistente or setup or todo_hecho
  or pasos or emisora_fallida or registro or puente or spotify_corre"`. Se espera que fallen.
- [ ] **Step 3: Implement** lo del bloque Interfaces.
- [ ] **Step 4: Run** `.venv/bin/pytest -q`. Se espera que pase la suite entera. Las flaky conocidas pueden fallar
  sueltas: `test_dj_de_punta_a_punta`, `test_servir_retoma_la_emisora_tras_un_reinicio_por_falla`,
  `test_empuje_mas_viejo_que_la_respuesta_no_se_aplica` y `test_el_hilo_arranca_y_se_detiene_sin_dejar_hilos`.
- [ ] **Step 5: Commit** con `git add src/cassette_fm/asistente.py src/cassette_fm/cli.py tests/test_asistente.py
  tests/test_cli.py` y el mensaje "Asistente: Spotify, la primera emisora y la cadena en el sitio; cassette setup".

---

### Task 4: documentación

**Files:**
- Modify: `README.md`, `docs/setup.md`

- [ ] **Step 1:**
  - **`README.md`:** la instalación empieza por la línea
    `git clone -b cadenas-compartidas https://github.com/Matimed/Cassette-FM.git ~/cassette-fm && ~/cassette-fm/instalar.sh`,
    con una oración que diga qué hace.
  - **`docs/setup.md`:** una sección nueva al principio, "Instalación rápida (recomendada)", con esa línea y:
    - qué hace cada parte: `instalar.sh` y `cassette setup`;
    - que se puede volver a correr;
    - las distros que soporta;
    - que las voces del DJ siguen a mano en la sección 3.

    El resto de la guía queda como "a mano, o qué hace por dentro".
- [ ] **Step 2: Commit** con `git add README.md docs/setup.md` y el mensaje "Docs: instalar con instalar.sh".
