---
# CASSETTE-FM-eyw1
title: Normalizar el volumen al escanear (en vez de dynaudnorm en vivo)
status: completed
type: task
priority: normal
created_at: 2026-11-14T05:25:16Z
updated_at: 2026-12-10T23:41:37Z
---

dynaudnorm en vivo (por CPU, en mpv) a veces mete artefactos raros. Opción 2 de la discusión original: calcular la ganancia de cada tema al escanear la biblioteca (ReplayGain/loudnorm de pasada única o dos pasadas), guardarla en la caché de duraciones.json y aplicarla por tema con mpv (replaygain-fallback / af volume) sin filtro en vivo. Afecta biblioteca.py (caché), reproductor.py/mpv.py y la voz del DJ, que hoy se ajusta con ganancia_voz_db contra la música normalizada. Pedido del usuario el 14/11.

## Implementación (7/12)

- `normalizacion.py`: hilo de fondo (`nice -n 19`, de a un tema) mide con ffmpeg `ebur128=peak=true` (o toma tags ReplayGain) y guarda `lufs`/`pico` (o `sin_ganancia`) en la caché `duraciones.json` bajo un lock compartido con el escaneo. El reproductor pasa `af=lavfi=[volume=XdB]` como opción por archivo del `loadfile` (mpv 0.37 no tiene `volume-gain`; verificado que la opción se suelta al cambiar de archivo). `dynaudnorm` eliminado; `ganancia_voz_db` por defecto 10 → 7,5 (medido: música con dynaudnorm ≈ -11,4 LUFS contra -14 ahora; la voz con 10 dB ≈ -12,9 LUFS).
- Se agregó `ffmpeg` a los paquetes de `instalar.sh` (en esta PC no estaba instalado: sin él nada se mide).
- **Piezas de emisoras MP3 ajenas: suenan sin normalizar.** `relay/cassette_relay/cadenas.py:_tema` arma el tema con una lista cerrada de campos y descarta cualquier extra, así que llevar la ganancia del dueño en el catálogo requiere tocar el sitio. Pendiente aparte si se quiere (campo `ganancia_db` por tema en el catálogo y en `ajenas._pista_mp3`).



Implementado el 07/12/2026 (3e56742, e0f98bd, 79d5b50; revisión en 970eb4a). Falta del usuario: instalar ffmpeg (`sudo apt install ffmpeg`, sin él no se mide nada) y escuchar: que los temas queden parejos, que la voz del DJ (7,5 dB por defecto; tu config tiene 8) no quede baja, y que el cambio de filtro por tema no meta un corte en el paso de un tema a otro (gapless no verificado con mpv real).



## Hallazgo en la prueba real (10/12/2026)

Escuchando desde la notebook una emisora MP3 compartida, un tema sonó bastante más fuerte que los demás: la ganancia por tema
solo se aplica a `fuente == "local"` (reproductor.py `_opciones`), y el oyente de una cadena MP3 toca **piezas** (Opus que
recodifica la PC dueña, subida_piezas.py `comando_opus`), que no llevan ninguna. Antes lo tapaba `dynaudnorm`, que eyw1 sacó.

Arreglo acordado: aplicar la ganancia al recodificar la pieza en la PC dueña (un `volume` en el pipeline de GStreamer con los dB
del tema; si todavía no está medido, medirlo en ese momento). Sin cambios de protocolo ni del lado del oyente; las piezas ya
subidas siguen sin normalizar hasta que el sitio las descarte. Medir del lado del oyente se descartó: la pieza muchas veces
empieza a sonar mientras se baja.



## Prueba real (10/12/2026): cerrada

- 99 temas medidos, ninguno fallido. El usuario escuchó la emisora parejo (en su PC y, tras el arreglo de las piezas, en la notebook).
- Voz del DJ con la cadena de la radio (compresor + 7,5 dB + limitador): las 4 voces fabricadas miden -15 LUFS, contra -14 de los temas.
- Arreglo de las piezas en 2d0568b (la ganancia va en la recodificación; verificado con GStreamer real: -6 dB da -7,5 → -13,5 LUFS).
