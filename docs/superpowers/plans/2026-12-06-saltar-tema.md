# Saltar el tema que suena (CASSETTE-FM-etcf)

**Objetivo:** un «saltar» que corta el tema que suena y pasa al siguiente de la agenda, desde la CLI, la API local, la
LAN, la web y el applet.

## Cómo cambia la agenda

Saltar en el instante `ahora` (`agenda.saltar(estacion, ahora) -> Estacion`, nuevo, en `src/cassette_fm/agenda.py`):
- Si suena un **pedido** (`p.inicio <= ahora < p.inicio + duración`): `plegar(estacion, ahora)`. El pedido se pliega con
  lo que alcanzó a sonar y la agenda sigue donde estaba.
- Si suena un **tema de la agenda**: con `actual, desde = next(secuencia(estacion, ahora))`, el `corrimiento` baja en
  `actual.duracion - desde` (lo que le faltaba). La agenda se adelanta y el tema siguiente empieza en `ahora`. Los pedidos
  futuros, anclados por su `inicio` absoluto, no se tocan.
- Antes, `plegar_vencidos(estacion, ahora)`.
- Tests: después de saltar, `next(secuencia(nueva, ahora))` es el tema que seguía, desde ~0 s. Con un pedido sonando,
  después de saltar suena lo que iba a sonar al terminar el pedido, desde 0 s. Saltar dos veces seguidas avanza dos
  temas. Con orden fijo y aleatorio. El corrimiento negativo funciona (`_base` con `instante - corrimiento`).

## La radio

`Radio.saltar(oir_aca: bool = True)`:
- Sin una emisora sonando: `RadioApagada`, como `siguiente`.
- **Propia:** `nueva = agenda.saltar(estacion, reloj())`, `_reemplazar(nueva)` (guarda la agenda y el puente la publica
  si es compartida, como un pedido) y se vuelve a sintonizar en el reproductor con la nueva (`_sintonizar` o el
  equivalente que no toque monitor ni volumen). Fuera del lock, `planificador.al_cambiar_agenda(nueva, None)`, que
  descarta las intervenciones reservadas del DJ para esa emisora. Si el DJ está hablando, se corta
  (`locutor.descartar_estacion` o lo que ya use el rescan).
- **Ajena:** solo la copia local (`self._ajena = (usuario, nueva, ajuste)`) y se re-sintoniza. Como un pedido en una
  ajena, no sale de esta PC. La bajada de piezas sigue a la nueva (`Ajenas._seguir_bajada` en el cambio).
- Se avisa el cambio (`_avisar_cambio`).
- Spotify: re-sintonizar es lo más simple (suena 1 s de estática). Verificar que funciona igual con una emisora
  compartida (`reacomodar`) y con una no compartida.

## Las interfaces

**Grupo 1 (PC):**
- API local: `POST /saltar` en `api.py`, con los mismos errores que `/siguiente` (409 apagada, etc.).
- LAN (`lan_server.py`): `POST /saltar`, con el mismo control de acceso que `/station/`.
- Puente: la orden `saltar` del sitio (como `siguiente`), en `puente_sitio.py`.
- CLI: `cassette saltar` (alias `skip`), que imprime el tema nuevo como `next`.
- MPRIS: `Next`/`Previous` hoy cambian de emisora y se quedan así (las teclas multimedia del parlante cambian de
  emisora). No se tocan.
- Tests de cada uno.

**Grupo 2 (sitio, web y applet):**
- Sitio: `POST /api/saltar` (con `?pc=`), que manda la orden `saltar` al receptor elegido, como `/api/siguiente`.
- Web: un botón «saltar tema» (ícono ⏭ de una sola barra, distinto de los de emisora) cerca del título del tema, solo
  visible si se está escuchando. Atajo de teclado `s`. Siempre `textContent`.
- Applet (`applet.js`/`logic.js`): un ítem «Saltar tema» en el menú, debajo de lo que suena, que llama a `POST /saltar`
  (local o de la LAN en modo remoto). Visible solo con la radio sonando.
- Dial de logos (applet `Dial` y `dial_logos.py`/`dial_gtk.py`) y dial de terminal: tecla `s` = saltar, sin cerrar el dial.
- Tests de cada uno.

## Docs

`docs/uso.md`: `cassette saltar` en la tabla de comandos, el botón de la web, la tecla `s` y que en una emisora propia
compartida el salto vale para todos sus oyentes y en una ajena solo para vos.
