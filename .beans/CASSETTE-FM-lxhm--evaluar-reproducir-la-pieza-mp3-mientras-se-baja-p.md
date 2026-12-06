---
# CASSETTE-FM-lxhm
title: Evaluar reproducir la pieza MP3 mientras se baja, para no esperar la primera vez
status: in-progress
type: task
priority: normal
created_at: 2026-12-06T15:55:51Z
updated_at: 2026-12-06T18:08:43Z
parent: CASSETTE-FM-k960
---

En la prueba real de CASSETTE-FM-iep1 la notebook escuchó 87 s de estática al sintonizar en frío una emisora de carpeta ajena. La causa: con ~39 KB/s de internet, BajadaPiezas espera el archivo .opus entero (~3 MB) antes de dárselo a mpv. Opus a 96 kbps son 12 KB/s, así que bastaría con unos segundos de colchón. Evaluar si mpv puede tocar la pieza mientras se baja (el link firmado directo, el .tmp que va creciendo o un pipe), arrancando en el segundo de la agenda. Hay que cuidar tres cosas: que una bajada cortada no deje un archivo incompleto en la caché, que el seek al segundo de la agenda funcione sobre lo que todavía no llegó, y el costo en clase B y en bajada si mpv pide rangos.


## Evaluación (06/12/2026)

Los experimentos se hicieron en esta PC con mpv 0.37 y una pieza real del recodificador de 356 s y 4,3 MB, con una bajada simulada a 39 KB/s.

**1. Tocar el `.tmp` que crece (`appending://`): no sirve.** El demuxer Ogg de ffmpeg salta al final del archivo para calcular la duración. Como el final llega recién con la bajada completa, mpv se queda trabado sin sonar, aun arrancando en 0 y sin pedir ningún salto.

**2. Encabezado y páginas desde la agenda, por un FIFO: anda.**
- A mpv se le pasan las dos primeras páginas Ogg (OpusHead y OpusTags). Después van las páginas desde la que contiene el segundo de la agenda, que se ubica con la granule position de cada página.
- Todo entra por un FIFO con nombre, con `loadfile` a un mpv que ya está corriendo. Como el FIFO no se puede recorrer, ffmpeg no busca el final.
- Arranca al instante y queda 40 ms atrás de la agenda, sin deriva, durante 30 s. El audio es idéntico al original en ese punto (correlación 1,0).
- Al cerrarse el FIFO pasa solo a la pieza que sigue en la cola, sin hueco.

**Propuesta para la pieza del tema actual, solo en frío** (las siguientes se siguen bajando enteras y por adelantado):
1. **GET con `Range: bytes=0-16383`:** trae el encabezado.
2. **GET con `Range` desde el byte estimado de la agenda hasta el final.** La estimación es (segundo / duración) × tamaño, menos un ~3 % de margen por ser VBR. Del principio de lo recibido se descartan las páginas anteriores al segundo de la agenda en ese momento.
3. **Alimentar a mpv:** un hilo escribe ese GET en un archivo temporal a la velocidad de la red. Otro copia del temporal al FIFO a la velocidad de mpv, que bloquea; así la bajada no queda atada a la reproducción.
4. **El corte no entra en la caché**, porque es una pieza incompleta: se borra al terminar. Si el tema vuelve en otra vuelta de la agenda, se baja entero como cualquier otro.
5. **Si quedan menos de ~10 s del tema actual**, no se corta: suena la estática hasta la pieza siguiente, como hoy.

**Lo que se gana:**
- Hoy, en frío, se espera el tamaño de la pieza dividido por la velocidad de bajada: 87 s en la notebook.
- Con esto se espera solo la latencia de dos GET más la primera página, del orden de 1 a 3 s, con cualquier velocidad que supere los 12 KB/s.

**Lo que cuesta:**
- **Clase B:** 1 extra por sintonía en frío, porque son 2 GET en lugar de 1.
- **Bajada:** menos bytes que hoy, porque no se baja la parte del tema que ya pasó.
- **Contadores del sitio:** el sitio cuenta 1 de clase B por link, así que tendría que contar 2 cuando el pedido diga que es para arrancar. Sería un cambio chico en `pedir_piezas`, por ejemplo con `"arranque": true`, y en `Piezas`.

**Falta verificar:**
- Que el link firmado de B2 acepte `Range` y conteste 206. Es S3 estándar, pero no se pudo probar porque el servicio dev estaba parado.
- Qué hace el Reproductor si el FIFO se corta a la mitad: el EOF termina la pieza antes de tiempo, y debería seguir con la estática hasta la siguiente.
- Que la estimación del byte nunca se pase de la agenda. Si se pasa, hay que retroceder con un tercer GET o arrancar con la siguiente.

**Alternativa sin el GET del encabezado:** sintetizar OpusHead y OpusTags genéricos con el número de serie de las páginas recibidas, y la cantidad de canales sacada del byte TOC del primer paquete. Ahorra la clase B extra y el cambio de protocolo, pero es más frágil. Por ahora no.

Los experimentos (`experimento_pipe.py`, `fifo.py`) quedaron en el scratchpad de la sesión, fuera del repo.



## Limitaciones conocidas

- Un arranque fallido (la estimación del byte se pasó, o no se encontró el encabezado) cae a la bajada entera con el mismo link, que el sitio contó como dos GET: en ese caso raro son tres GET y se subcuenta una clase B.
- Un corte que se corta sin que falle la bajada (se resintoniza la misma ajena, o `reacomodar`) deja la estática hasta el próximo arranque de esa pieza: como mucho 30 s, con retroceso creciente si se repite.
