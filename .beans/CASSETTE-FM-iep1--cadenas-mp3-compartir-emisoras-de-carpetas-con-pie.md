---
# CASSETTE-FM-iep1
title: 'Cadenas MP3: compartir emisoras de carpetas con piezas en B2'
status: completed
type: feature
priority: normal
created_at: 2026-12-01T14:55:17Z
updated_at: 2026-12-06T15:55:26Z
parent: CASSETTE-FM-k960
---

Las emisoras de carpetas también se publican: el dueño sube a demanda los próximos temas (Opus 96 kbps) a un bucket privado de Cloudflare R2 con links firmados por el sitio, y cada oyente los baja y los toca con su mpv en el segundo de la agenda. Render solo orquesta; el audio no pasa por él. Caché con tope (9 GB) y borrado de lo menos usado, índice en memoria persistido en Neon en tandas.
Diseño: docs/superpowers/specs/2026-12-01-cadenas-mp3-r2-design.md. Relevamiento (precios de R2 y Neon): docs/relevamiento/piezas-r2-y-webrtc.md.


Implementado con R2 cambiado por Backblaze B2 gratis (sin tarjeta; los topes diarios en US$ 0 los aplica B2): plan docs/superpowers/plans/2026-12-01-cadenas-mp3-r2.md.

## Prueba real (05-06/12/2026, sección H de docs/prueba-sitio-dev.md)

La PC (instancia dev) como dueña de «Happy Eighties MP3» (99 temas) y la notebook como oyente con la cuenta `notebook-prueba`, las dos contra cassette-fm-dev.onrender.com.

1. **Estática en frío: 87 s.** Todo se va en la bajada: el internet de la notebook da ~39 KB/s, igual contra Cloudflare que contra B2. Se espera la pieza entera antes de reproducirla.
2. **Desfase con el dueño: 0,38 s**, el mismo tema. Medido con la posición de mpv contra el reloj de cada punta, las dos sincronizadas por NTP.
3. **Dueño apagado:** la notebook siguió **80 min sin un corte** con los 20 temas de la ventana.
4. **«Fuera del aire»** al terminar el tema 20. Al prender el dueño volvió sola en ~90 s.
5. **Contadores** del día (UTC). Escuchó toda la noche: una vuelta completa de 99 temas, y después siguió desde la caché sin subir ni bajar nada.

   | | B2 | Sitio |
   |---|---|---|
   | Bajada | 300 MB | 317,8 MB |
   | Clase B | 203 | 206 |
   | Clase C | 11 | 1 |
   | Almacenamiento | 257 MB | 294 MB |

   - Lo contado en el sitio queda un poco por encima de B2, que es lo buscado.
   - El almacenamiento de B2 es un promedio del día.
   - La diferencia en clase C no está explicada. Una posibilidad, sin verificar: ver el bucket desde el panel de B2.
   - Hubo 6 bajadas cortadas por la conexión lenta, y todas se reintentaron solas.

**Queda abierto:**
- **Consumo:** la primera vuelta de una carpeta de 99 temas cuesta ~300 MB por oyente, casi un tercio del 1 GB diario de bajada gratis.
- **Neon:** verificar que se suspenda.
- **Mejoras:** se abrieron beans aparte para crear emisoras de carpeta desde el applet y los comandos, y para empezar a reproducir con la pieza a medio bajar.
