---
# CASSETTE-FM-v040
title: Crear emisoras desde Wayland y desde la web (carpetas solo de las raíces de música)
status: completed
type: feature
priority: normal
created_at: 2026-12-06T22:19:25Z
updated_at: 2026-12-06T23:24:50Z
parent: CASSETTE-FM-k960
blocked_by:
    - CASSETTE-FM-srr5
---

Segunda fase de CASSETTE-FM-srr5: hoy solo `cassette nueva` y el applet de Cinnamon crean emisoras. Falta Wayland y la web.

**Wayland:** una ventana GTK3, como `dial_gtk`, que abre `cassette nueva --ventana` o el menú del módulo de Waybar.
- Campos: nombre, origen (link de playlist o carpeta, con un selector de carpetas), idioma, voz y logo.
- Por dentro, lo mismo que `cassette nueva`.

**Web:** solo el dueño de la cuenta crea emisoras en su PC; quienes escuchan su cadena, no.
- **Spotify:** se manda el link de la playlist.
- **Carpeta:** la web NUNCA manda una ruta escrita.
  - La PC publica la lista de subcarpetas con música de sus raíces de música (`~/Música` y las que se configuren) que todavía no son una emisora. La web solo deja elegir una de esa lista.
  - La PC vuelve a validar que la elegida esté dentro de una raíz, con la ruta resuelta y sin seguir symlinks hacia afuera, antes de crear nada.

**Seguridad (prioridad del usuario, 06/12/2026):** tiene que ser imposible una inyección de texto o cualquier cosa parecida que abra una vulnerabilidad en la PC que publica.
- **Datos, no comandos:** todo lo que llega del sitio se trata como dato. Nunca shell, ni `eval`, ni rutas o argumentos armados con texto del pedido. Si hay subprocesos, van con lista de argumentos y sin `shell=True`.
- **Validación estricta:**
  - **nombre:** largo máximo y sin caracteres de control ni separadores de ruta en lo que termine siendo un archivo;
  - **link:** solo lo que acepta `playlist_de`;
  - **voz e idioma:** de la lista de la PC;
  - **carpeta:** un identificador de la lista publicada, no una ruta;
  - **logo:** no se acepta una ruta. En todo caso, una imagen subida con tope de tamaño y tipo verificado.
- **Topes:** límite de pedidos de creación por hora y aviso en la PC de cada emisora creada desde la web.
- **Tests:** tests adversariales con nombres y links maliciosos (`..`, `/`, `$(...)`, `;`, NUL, unicode raro, rutas absolutas, symlinks que salen de la raíz) y revisión de seguridad antes de cerrar.



**Decisión del usuario (06/12/2026), publicación:** las emisoras creadas desde la web se publican solas en la cadena (opción B). La web es sobre todo para emisoras públicas.
- **El riesgo que se acepta:** una sesión robada podría publicar una carpeta de `~/Música` que el dueño no quería compartir.
- **Lo que lo acota:**
  - el aviso de escritorio en la PC por cada creación;
  - el tope de 10 por hora;
  - que con Spotify solo sirven las playlists propias o colaborativas del dueño, cuyo id no viaja al sitio.

Lo propuso la revisión de seguridad (MEDIA 3); la alternativa A era que nacieran sin publicar.



## Hecho (06/12/2026)

Plan: `docs/superpowers/plans/2026-12-06-emisoras-desde-wayland-y-web.md`.
- **Wayland** (0236cb9, fc978cc y 77a8bb4): `nueva_gtk.py` y `cassette nueva --ventana`, que se abre también con el clic del medio en Waybar.
- **Web** (10c07dd..7b8b284):
  - la PC publica `origenes` (ids de carpetas y voces);
  - la orden `crear_emisora` se valida en la PC;
  - el sitio suma `GET /api/origenes`, `POST /api/emisoras` y un tope de 10 por hora;
  - la web tiene el panel «Nueva emisora…».
- **Revisión de seguridad (Opus):** sin hallazgos críticos ni altos. Arreglos 6131ad5..9cdbdc3:
  - tope de 30 intentos por minuto en la PC, que cuenta también los rechazados, con caché de las carpetas libres y tope de entradas al buscar música;
  - `--` en `notify-send` y markup escapado, un problema que venía de antes;
  - nombres en NFKC, sin invisibles de Unicode y con duplicados comparados en NFKC;
  - `flock` y temporal único al escribir `estaciones.json`.
- **Suites:** 4547, relay 867 y node 111.

**Falta la prueba real con el sitio desplegado:** se hace con el push y el deploy finales (ver CASSETTE-FM-ch52).
