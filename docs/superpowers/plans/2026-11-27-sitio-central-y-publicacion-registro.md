# Registro de la ejecución del plan 1 (sitio central y publicación)

Decisiones tomadas durante la ejecución ("Ruling") y detalles menores que quedaron pendientes, por tarea.
Copia del ledger de ejecución (27/11/2026); el resto de la historia está en git.

## Rulings

- Ruling 1: T1 deja `MAESTRA` en config.py; la borra T5 junto con su último uso (oyentes.py) — evita romper oyentes en T1 — costo nulo.
- Ruling 2: entre T1 y T8 los tests viejos del relay (test_relay_api, test_relay_casa, test_relay_acceso, test_relay_punta_a_punta, test_relay_main, test_relay_oyentes hasta T5) y los que dependen de ellos pueden quedar en rojo: cada tarea corre sus tests nuevos + `pytest tests -q` (lo que no es del relay) y reporta qué archivos viejos siguen rojos; T8 deja `relay/tests` entero en verde y T11 todo el repo — el plan reescribe el relay entero y mantenerlo verde paso a paso duplicaría código — si es incorrecto: más trabajo en T8.
- Ruling 3: T9 también saca de servicio.py `iniciar_nube` y el import de `claves` (el servicio queda sin puente hasta T10, que agrega `iniciar_sitio`); `puente_nube.py` queda sin uso hasta que T10 lo reemplaza — así ninguna tarea deja el servicio sin arrancar — costo: entre T9 y T10 no hay puente (rama sin usar en vivo).
- Ruling 4: en T10, los tests contra el relay real van en `relay/tests/test_relay_puente_sitio.py` (relay/tests puede importar cassette_fm y ayudas_relay, como hoy test_relay_punta_a_punta); `tests/test_puente_sitio.py` sale de adaptar `tests/test_puente_nube.py` (RelayFalso al protocolo 2, sin claves) para no perder la cobertura de reconexión, espera y audio trabado — el plan decía borrar ese test — costo: algo más de trabajo en T10.

## Progreso
Archivos: restricciones-globales.md (para revisores), contexto-comun.md (para implementadores).
Task 1: complete (commits 19abf29..a1cf16d, review clean; minors: _clave sin strip (igual que antes), nan/inf sin test, mensaje "razonable" vago)
- Ruling 5: el trailer Co-Authored-By de cada commit es el que indica el recordatorio de atribución del propio agente (Sonnet en implementadores) — es la atribución correcta de quién lo escribió — costo nulo. contexto-comun.md actualizado.
Task 2: complete (commits a1cf16d..125966d, review clean; minors llevados a la Task 3 por Ruling 6)
- Ruling 6: contrato del almacén para la Task 3: (a) guardar_agenda/guardar_icono de una emisora que no está en la cadena no hacen nada, documentado en el Protocol y con test de contrato; (b) cuenta inexistente en agregar_pc/guardar_link es precondición de quien llama (Cuentas la garantiza), sin test; (c) nombres repetidos en reemplazar_cadena: precondición (Cadenas valida en T6); (d) AlmacenMemoria devuelve copias (deepcopy) de catalogo/agenda como hará Postgres; (e) anotar tipos en AlmacenMemoria — evita que memoria y Postgres diverjan — costo: unos minutos en T3.
- Ruling 7: emisoras() conserva el orden de la cadena (columna posicion en Postgres) — el dial y la web muestran el orden del dueño — costo: una columna. Implementer reanudado para el arreglo antes de revisión.
Task 3: complete (commits 125966d..547712e, review clean). Minors abiertos para la ola final: _vaciar_postgres sin guarda de DSN de prueba; docstring de links (PK solo huella en PG); pcs.huella UNIQUE como precondición; test de contrato de concurrencia de usar_link.
- Task 4: review → Needs fixes (1 Important: carrera asociar/borrar deja token de PC vivo en caché).
- Task 4: minor (deferred): _llave vacía antes de cargar() permite firmar con b"" (hacer que falle).
- Task 4: minor (deferred): compare_digest inútil en pc_de_token (comentario engañoso).
- Task 4: minor (deferred): tests de link web en asociar no se gasta y cookie inválida no suma fallos.
- Task 4: minor (deferred): TDD no estricto (RED solo por ImportError).
- Task 4: Ruling 8 (plan-mandated, minor 5): un solo Intentos global para registro, links y admin (lo pide el spec: "el mismo límite de intentos que hoy"). Un anónimo puede bloquear registros/links/admin de a 1 min repetidamente, pero nunca sesiones ni tokens de PC ya emitidos — sitio para un grupo de amigos — costo si es incorrecto: separar por tipo o por IP más adelante.
Task 4: fix round 1/5 (1 addressed, 0 open — carrera asociar/borrar; commits 0ee69a9..96c7ae8)
Task 4: complete (commits 547712e..96c7ae8, review clean after 1 fix round)
- Task 4: minor (deferred, out-of-scope del re-review): cerrar_sesiones puede reflotar en caché una cuenta borrada en medio (mirar cuenta_id in _cuentas tras el await); link() con borrar concurrente → FK como 500; rollback de borrar con borrar_pc concurrente; cancelación tras DELETE restaura cuenta.
- Task 5: review → Needs fixes (1 Important: receptores desconectados quedan en el registro).
- Task 5: Ruling 9 (hallazgo en conflicto con el plan): los receptores desconectados SE QUEDAN en el registro con su último estado — la Task 8 devuelve `receptor {en_linea, visto_hace, radio}` y la web muestra lo último que sonó, como hoy el relay; la memoria está acotada por las PCs registradas (un grupo de amigos), y bajas/borrar_pc sí los sacan; los oyentes de un receptor caído los corta /api/escuchar a los `sin_audio` 20 s, como hoy — el pedido de "sacarlos del registro" salió de un riesgo que nombré yo al revisor, no del plan — costo si es incorrecto: unos KB por PC registrada.
- Task 5: minor (deferred): la conexión de control nueva reemplaza a la vieja antes del hola (hueco de 503 y conexión buena cerrada si la nueva no saluda) — heredado de casa.py.
- Task 5: minor (deferred): create_task sin guardar referencia (receptores.py:157, :249); cerrar en serie (usar gather); cola de salida sin límite (heredado).
- Task 5: minor (deferred): cierre sin log en _hola cuando la cuenta ya no existe; sin test para mensajes antes del hola, re-verificación del token tras prepare, límite de 4 MB, PUT de logo de otra cuenta; test frágil de_cuenta(1); estado["oyentes"] viejo cuenta en elegido entre hola y el primer estado.
- Task 5: minor (deferred): TDD no estricto.
Task 5: complete (commits 96c7ae8..8865785, 1 finding ruled por conflicto con el plan (Ruling 9), minors deferred)
- Ruling 10: `artista` puede ser null en los temas publicados (CatalogoSpotify lo deja en None si el tema no trae artistas; rechazarlo tiraría la cadena entera); `titulo` sigue obligatorio — costo nulo.
- Para T8 (llevar en el dispatch): crear `Cadenas(almacen, lambda i: cuentas.cuenta(i) is not None)` y llamar `cadenas.olvidar(id)` después de `await cuentas.borrar(id)` (en DELETE /casa/cuenta y DELETE /admin/cuentas/<usuario>).
- Task 6: review → Needs fixes (1 Important: OverflowError con enteros enormes en _numero).
- Ruling 11: el mensaje máximo del control pasa de 4 a 16 MiB (≈ 80 000 temas en total por cadena; 512 MB de Render alcanzan); se mantienen los topes por emisora (100 × 10 000) y la PC (Task 10) avisa con un error claro si su mensaje `cadena` pasa de 16 MiB — 4 MiB alcanzaba para ~20 000 temas, poco para playlists grandes — costo: algo más de RAM por un mensaje grande. Va en la ronda de arreglos de la Task 6.
- Task 6: minor (deferred): emisoras_de/icono sin copia; un Lock por cuenta_id consultado; sin tope global de temas en memoria (lo frena el tamaño del mensaje).
Task 6: fix round 1/5 (2 addressed, 0 open — OverflowError en _numero, control 16 MiB; commits 0dd22a4..340901b)
Task 6: complete (commits 8865785..340901b, review clean after 1 fix round)
- Task 6: minor (deferred): comentario de _MAX_MENSAJE sugiere que 100×10 000 temas caben en 16 MiB (no caben; el tope efectivo es el tamaño del mensaje).
- Task 7: Ruling 12 (Important de proceso: TDD sin RED real, repetido en T4–T7): no se arregla retroactivamente; el código está aprobado y los riesgos verificados por lectura; desde la T8 el dispatch exige RED real (correr los tests nuevos contra el código viejo o un stub y pegar la falla) — costo si es incorrecto: tests que no fallan por la razón correcta, mitigado por las revisiones.
- Task 7: minor (deferred): test de cambio de mes con guardado en vuelo; log.exception por chunk ante entrada no entera; cargar() sin Lock (documentar); mensaje info cosmético; guardado por tiempo solo dentro de sumar (T8 debe llamar guardar() al apagar).
Task 7: complete (commits 340901b..c6f4d35, review clean; TDD ruled)
- Task 8: review → Needs fixes (1 Important: asserts de "corta en el acto" que no pueden fallar: pytest.raises(Exception) y read() que termina por sin_audio).
- Ruling 13 (hueco entre tareas, ⚠️ del revisor): `asociar` crea la PC con publica=True si la cuenta no tiene ninguna PC que publique (recuperar la cuenta tras perder la PC que publicaba, o tras desasociarla, no deja la cadena congelada); si ya hay una que publica, publica=False como hasta ahora — el spec dice "una sola PC publica" y "recuperar la cuenta en una PC nueva" — costo: ninguno.
- Ruling 14 (minor 1 del revisor, efecto real de disponibilidad): en /admin/*, solo cuenta como fallo un pedido que trae `Authorization: Bearer`; sin encabezado, 401 sin sumar (los bots que escanean /admin no bloquean registro y links) — no debilita la fuerza bruta — costo nulo.
- Ruling 15 (minor 4 del revisor, plan-mandated GET): GET /entrar/<link> ya NO gasta el link: devuelve una página mínima ("Entrar a cassette-fm como <nombre>"? no: sin revelar la cuenta) con un botón que hace POST /entrar con el token en el cuerpo (form urlencoded, sin JS obligatorio); el POST gasta el link, pone la cookie y redirige 303 a / (o a /?entrar=vencido|bloqueado). Las vistas previas de apps de mensajería hacen GET y no gastan el link ni reciben la sesión — costo: un toque más al entrar.
- Task 8: minor (deferred): README crea /tmp/admin.h con umask por defecto; HEAD /api/icono suma tráfico sin cuerpo; bloque _pc/401 repetido 4 veces; AppKey("almacen", object); cerrar-sesiones no corta audios ya abiertos.
- Para T11 (llevar en el dispatch): recuperar los chequeos de la página borrados con test_relay_api viejo (manifest con colores e íconos, menú de instalar, ahorro de datos, empezarEstatica, Cache-Control no-cache de /sw.js) además del punta a punta.
- Ruling 16: se mantiene el chequeo de Origin en POST /entrar (403 si es de otro sitio o null; sin Origin se acepta) — evita login CSRF — costo nulo.
Task 8: fix round 1/5 (3 addressed, 2 open — Ruling 15/16: no-referrer en la página hace que el navegador mande Origin null y el POST da 403; commits 8a4d340..abebafe)
Task 8: fix round 2/5 (2 addressed, 0 open — Referrer-Policy same-origin en la página de entrar, verificado en Chrome real; commits abebafe..278ffed)
Task 8: complete (commits c6f4d35..278ffed, review clean after 2 fix rounds)
- Para T10: `cassette cuenta` lee el estado del puente de /estado["sitio"] (conectado, error): el extra_estado debe darlo.
- Para T11: docs todavía mencionan cassette nube/claves (project-context, arquitectura, configuracion, setup).
- Task 9: review → Needs fixes (1 Important: OSError al guardar tras un alta exitosa deja cuenta huérfana y traceback).
- Ruling 18 (minor 2, seguridad): las llamadas al sitio no siguen redirecciones (urllib reenvía Authorization) — un redirect se reporta como ErrorCuenta — costo nulo. Va en la ronda 1.
- Ruling 19 (minor 3, seguridad): `cassette web` pasa el link a qrencode por stdin, no por argv (se vería en ps) — costo nulo. Va en la ronda 1.
- Task 9: minor (deferred): tests de bypass localhost.evil.com / 127.0.0.1@evil; ramas de GET /casa/cuenta fallido y JSON malformado; HTTPException que no es OSError escapa; error del sitio con caracteres de control; duplicación _registrar/_sin_cuenta_previa y _confirmar/_borrar; KeyError si /casa/cuenta trae algo raro; directorio padre con umask por defecto.
Task 9: fix round 1/5 (3 addressed, 0 open — OSError tras alta, sin redirecciones, QR por stdin; commits 2af35d3..6e9bcf3)
Task 9: complete (commits 278ffed..6e9bcf3, review clean after 1 fix round). Verificado: .venv del worktree importa src del worktree (el re-revisor usó otro python).
- Task 9: minor (deferred): http.client.HTTPException no capturada en cuenta._llamar; DELETE de limpieza con cuerpo no JSON dice que la cuenta quedó.
- Para T10: subir_icono del puente nuevo con el abridor sin redirecciones (Ruling 18).
- Task 10: el implementer se cortó por el límite de uso (5 h) sin cambios; reanudado el 27/11 10:10.
- Ruling 20: se aceptan las tres interpretaciones de la T10: una emisora con nombre vacío o de más de 100 caracteres no se publica (aviso una vez) en vez de recortarle el nombre — el nombre es su identidad (agenda, logo, sintonizar); revisión de publicación con cada cambio de la radio y cada 5 s como máximo; `publica` lo decide la bienvenida del sitio — costo nulo.
Task 10: complete (commits 6e9bcf3..e39744c, review clean)
- Task 11: minor (deferred): backticks literales en textos de la página; mostrar(false)/sinAcceso no vacían #url-pc; caplog sin set_level(DEBUG) en el chequeo del token; tests de página por subcadenas (sin test de navegador).
Task 11: complete (commits e39744c..a6e3ad7, review clean)
- Final review: With fixes (3 Important: desasociar PC sin interfaz y publica que no pasa; contador de tráfico subcuenta (estado cada 3 s); elegido con oyentes viejos).
- Ruling 21: logos de emisoras de carpetas no se ven en la web propia (el sitio guarda solo los de la cadena, como el plan): se acepta y se documenta — el foco es Spotify — costo: iniciales en vez de logo para esas emisoras en la web.
- Ruling 22: tope de frecuencia de publicación: una `cadena` que llega a menos de 10 s de la anterior aceptada de la misma PC cierra el control con un aviso (la PC reconecta con su espera y la bienvenida resincroniza) — un miembro malintencionado no satura la base — costo: una reconexión si una PC legítima cambia mucho seguido.
- Final fix wave: un solo fixer (opus) con la lista completa.
- Final fix wave: DONE_WITH_CONCERNS a6e3ad7..6c6cddd (16 commits; 2918 passed + 16 skipped; PG 334). Extras: PC espera 11 s entre cadenas; logger propio de websockets en INFO (filtraba el Bearer en DEBUG); tests de log leen todas las fases.
- Final re-review: all 16 addressed; parked minor: _ultima_cadena se marca tras el await de guardar (un corte de más posible si la base tarda > 1 s con dos rescans seguidos; se arregla solo). Ruling: parked — real pero se autocorrige y no lo usa nada aguas abajo — costo: una reconexión de más en un caso raro.
