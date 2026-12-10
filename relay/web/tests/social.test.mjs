import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  cadenaDeRuta, filasAhora, rotuloCadena, emisorasDelDial, esLaQueSuena, puedeSintonizar, puedeSaltar,
  textoOyentes, disponible, SOLO_PREMIUM, textoTrafico, textoPiezas, textoPista, avisoNuevo, conPc, crearVigia,
  nombreValido, idDePlaylist, vocesDeIdioma, cuerpoNuevaEmisora, hayPublicadora, textoCreando,
  WEBRTC_EN_IOS, esIos, usarWebrtc, conStereo, esperarCandidatos, textoVia,
  ESPERAS_REINTENTO, esperaReintento, textoVence, AVISO_IOS_INVITADO,
  DURACIONES_INVITACION, filaInvitacion, cuerpoInvitacion,
} from "../social.js";

const CADENAS = {
  cadenas: [
    { usuario: "ana", nombre: "Ana", emisoras: [
      { nombre: "Rock", icono: "/api/icono/ana/Rock?v=1", tipo: "spotify", oyentes: [] },
      { nombre: "Jazz", icono: null, tipo: "mp3", oyentes: [{ usuario: "juan", nombre: "Juan" }] }] },
    { usuario: "juan", nombre: "Juan", emisoras: [
      { nombre: "Rock", icono: "/api/icono/juan/Rock?v=2", tipo: "spotify", oyentes: [] },
      { nombre: "Cumbia", icono: null, tipo: "mp3", oyentes: [] }] },
  ],
};

test("test_cadena_de_ruta", () => {
  assert.equal(cadenaDeRuta("/juan"), "juan");
  assert.equal(cadenaDeRuta("/juan/"), null);             // el sitio da 404 para esa ruta
  assert.equal(cadenaDeRuta("/ana-maria"), "ana-maria");
  assert.equal(cadenaDeRuta("/"), null);
  assert.equal(cadenaDeRuta(""), null);
  assert.equal(cadenaDeRuta("/a"), null);                 // muy corto
  assert.equal(cadenaDeRuta("/Juan"), null);              // mayúsculas
  assert.equal(cadenaDeRuta("/-juan"), null);
  assert.equal(cadenaDeRuta("/juan-"), null);
  assert.equal(cadenaDeRuta("/juan/otra"), null);
  assert.equal(cadenaDeRuta("/ab"), null);                // el mínimo son 3
  assert.equal(cadenaDeRuta("/" + "b".repeat(33)), null);   // demasiado largo
  assert.equal(cadenaDeRuta("/" + "b".repeat(32)), "b".repeat(32));
  for (const r of ["api", "casa", "admin", "web", "entrar", "asociar", "salud"]) assert.equal(cadenaDeRuta("/" + r), null, r);
});

test("test_filas_ahora", () => {
  const presencia = { escuchando: [
    { usuario: "juan", nombre: "Juan", sintonia: { usuario: "ana", emisora: "Jazz" } },
    { usuario: "caro", nombre: "Caro", sintonia: { usuario: "caro", emisora: "Tango" } },
    { usuario: "ana", nombre: "Ana", sintonia: { usuario: "ana", emisora: "Rock" } },       // la propia: no va
  ] };
  const cadenas = { cadenas: [...CADENAS.cadenas, { usuario: "caro", nombre: "Carolina", emisoras: [] }] };
  assert.deepEqual(filasAhora(presencia, cadenas, "ana"), [
    { usuario: "caro", nombre: "Caro", emisora: "Tango", cadena: "Carolina", duenoUsuario: "caro", deMiCadena: false },
    { usuario: "juan", nombre: "Juan", emisora: "Jazz", cadena: "Ana", duenoUsuario: "ana", deMiCadena: true },
  ]);
  assert.deepEqual(filasAhora({ escuchando: [] }, cadenas, "ana"), []);
  assert.deepEqual(filasAhora(null, null, "ana"), []);
  // una cadena que no está en la lista: se muestra el usuario
  const raro = { escuchando: [{ usuario: "juan", nombre: "Juan", sintonia: { usuario: "zeta", emisora: "X" } }] };
  assert.equal(filasAhora(raro, cadenas, "ana")[0].cadena, "zeta");
});

test("test_rotulo_cadena", () => {
  assert.equal(rotuloCadena({ deMiCadena: true, cadena: "Ana" }), "(tu cadena)");
  assert.equal(rotuloCadena({ deMiCadena: false, cadena: "Juan" }), "(cadena de Juan)");
});

// La forma real de `receptor.radio` en `/api/estado`: lo que manda la PC (`estacion`, `estaciones`, `sintonia` con la
// cadena y la emisora que suenan) más el `usuario` que le agrega el sitio, copiado de `sintonia.usuario` (null sin sintonía).
const radioReal = (usuario, estacion, estaciones) =>
  ({ encendida: true, estacion, estaciones, sintonia: usuario ? { usuario, emisora: estacion } : null, usuario: usuario || null });

test("test_emisoras_del_dial_de_la_cadena_que_suena", () => {
  const propia = { receptor: { radio: radioReal("ana", "Rock", ["Rock", "Jazz", "Carpeta"]) } };
  assert.deepEqual(emisorasDelDial(propia, CADENAS, "ana"), {
    usuario: "ana",
    emisoras: [{ nombre: "Rock", icono: "/api/icono/ana/Rock?v=1", tipo: "spotify" }, { nombre: "Jazz", icono: null, tipo: "mp3" },
               { nombre: "Carpeta", icono: null, tipo: "mp3" }],     // la que el sitio no conoce: de carpetas, siempre disponible
  });
  const sinUsuario = { receptor: { radio: radioReal(null, "Rock", ["Jazz", "Rock"]) } };   // sin sintonía: la propia
  assert.equal(emisorasDelDial(sinUsuario, CADENAS, "ana").usuario, "ana");
  const ajena = { receptor: { radio: radioReal("juan", "Cumbia", ["Rock", "Jazz"]) } };   // la PC tiene tus emisoras en `estaciones`
  assert.deepEqual(emisorasDelDial(ajena, CADENAS, "ana"), {
    usuario: "juan",
    emisoras: [{ nombre: "Rock", icono: "/api/icono/juan/Rock?v=2", tipo: "spotify" }, { nombre: "Cumbia", icono: null, tipo: "mp3" }],
  });
  const perdida = { receptor: { radio: radioReal("zeta", "X", []) } };
  assert.deepEqual(emisorasDelDial(perdida, CADENAS, "ana"), { usuario: "zeta", emisoras: [] });
  assert.deepEqual(emisorasDelDial({ receptor: null }, CADENAS, "ana"), { usuario: "ana", emisoras: [] });
  assert.deepEqual(emisorasDelDial(propia, null, "ana").emisoras.map((e) => e.nombre), ["Rock", "Jazz", "Carpeta"]);
});

test("test_emisora_disponible_segun_el_spotify_del_receptor", () => {
  assert.equal(SOLO_PREMIUM, "Solo disponible con una cuenta de Spotify Premium");
  const spotify = { nombre: "Rock", tipo: "spotify" }, carpeta = { nombre: "Jazz", tipo: "mp3" };
  assert.equal(disponible(spotify, { spotify: false }), false);
  assert.equal(disponible(spotify, { spotify: true }), true);
  assert.equal(disponible(carpeta, { spotify: false }), true);        // las de carpetas siempre
  assert.equal(disponible(spotify, {}), true);                         // una PC vieja no manda `spotify`: se ve como hoy
  assert.equal(disponible(spotify, null), true);                       // sin receptor no se sabe: disponible
  assert.equal(disponible({ nombre: "X" }, { spotify: false }), true);   // un sitio viejo no manda `tipo`: mp3
  assert.equal(disponible({ ...spotify, disponible: false }, { spotify: true }), false);   // lo que dice la emisora manda
  assert.equal(disponible({ ...spotify, disponible: true }, { spotify: false }), true);
});

test("test_misma_emisora_en_dos_cadenas", () => {
  const radio = radioReal("juan", "Rock", ["Rock"]);
  assert.equal(esLaQueSuena(radio, "juan", "Rock", "ana"), true);
  assert.equal(esLaQueSuena(radio, "ana", "Rock", "ana"), false);
  assert.equal(esLaQueSuena({ usuario: "", estacion: "Rock" }, "ana", "Rock", "ana"), true);
  assert.equal(esLaQueSuena({ estacion: "Rock" }, "juan", "Rock", "ana"), false);
  assert.equal(esLaQueSuena(null, "ana", "Rock", "ana"), false);
});

test("test_receptor_desconectado_no_deja_sintonizar", () => {
  assert.deepEqual(puedeSintonizar({ receptor: { en_linea: true } }), { ok: true, motivo: null });
  assert.deepEqual(puedeSintonizar({ receptor: { en_linea: false } }), { ok: false, motivo: "tu PC no está conectada" });
  assert.deepEqual(puedeSintonizar({ receptor: null }), { ok: false, motivo: "tu PC no está conectada" });
  assert.deepEqual(puedeSintonizar(null), { ok: false, motivo: "tu PC no está conectada" });
});

test("test_saltar_solo_con_la_radio_sonando_en_una_pc_conectada", () => {
  const estado = (en_linea, radio) => ({ receptor: { en_linea, radio } });
  assert.equal(puedeSaltar(estado(true, { estacion: "Rock", encendida: true }), true), true);
  assert.equal(puedeSaltar(estado(true, { estacion: "Rock", encendida: true }), false), false);   // sin escuchar no se ve
  assert.equal(puedeSaltar(estado(false, { estacion: "Rock", encendida: true }), true), false);
  assert.equal(puedeSaltar(estado(true, { estacion: "Rock", encendida: false }), true), false);
  assert.equal(puedeSaltar(estado(true, null), true), false);
  assert.equal(puedeSaltar(null, true), false);
});

test("test_texto_oyentes", () => {
  assert.equal(textoOyentes([{ usuario: "j", nombre: "Juan" }, { usuario: "c", nombre: "Caro" }]), "🎧 Juan, Caro");
  assert.equal(textoOyentes([]), "—");
  assert.equal(textoOyentes(undefined), "—");
});

test("test_texto_trafico", () => {
  const G = 1_000_000_000;
  assert.deepEqual(textoTrafico({ usado: 1_234_000_000, limite: 5 * G, aviso: false, cortado: false }),
    { texto: "Audio del mes: 1,2 de 5 GB (25 %)", nivel: "ok" });
  assert.deepEqual(textoTrafico({ usado: 4.1 * G, limite: 5 * G, aviso: true, cortado: false }),
    { texto: "Audio del mes: 4,1 de 5 GB (82 %)", nivel: "aviso" });
  assert.deepEqual(textoTrafico({ usado: 4.9 * G, limite: 5 * G, aviso: true, cortado: true }),
    { texto: "Se terminó el audio de este mes: la radio sigue sonando en tu PC", nivel: "cortado" });
  assert.equal(textoTrafico({ usado: 0, limite: 2.5 * G, aviso: false, cortado: false }).texto, "Audio del mes: 0,0 de 2,5 GB (0 %)");
  assert.deepEqual(textoTrafico(null), { texto: "", nivel: "ok" });
});

const PIEZAS = (dia, extra = {}) => ({
  usado: 0, max: 9 * 1_000_000_000, aviso: false, cortado: null,
  mes: { clase_a: 3, clase_b: 40, clase_c: 1, salida: 0, almacenamiento: 0 },
  dia: { clase_b: 0, clase_c: 0, salida: 0, ...dia },
  limites: { mes: { clase_a: null, clase_b: null, salida: null }, dia: { clase_b: 2500, clase_c: 2500, salida: 1_000_000_000 } },
  ...extra,
});

test("test_texto_piezas", () => {
  assert.deepEqual(textoPiezas(null), { texto: "", nivel: "ok" });
  assert.deepEqual(textoPiezas(undefined), { texto: "", nivel: "ok" });
  assert.deepEqual(textoPiezas(PIEZAS({ clase_b: 25 })), { texto: "Piezas de hoy: lecturas 1 % del tope", nivel: "ok" });
  // el rubro más usado del día manda
  assert.equal(textoPiezas(PIEZAS({ clase_b: 25, salida: 300_000_000 })).texto, "Piezas de hoy: bajada 30 % del tope");
  assert.equal(textoPiezas(PIEZAS({ clase_c: 1000 })).texto, "Piezas de hoy: listados 40 % del tope");
});

test("test_texto_piezas_avisa_al_80_por_ciento_de_cualquier_rubro", () => {
  assert.deepEqual(textoPiezas(PIEZAS({ clase_b: 2000 })), { texto: "Piezas de hoy: lecturas 80 % del tope", nivel: "aviso" });
  assert.deepEqual(textoPiezas(PIEZAS({ clase_b: 1999 })), { texto: "Piezas de hoy: lecturas 79 % del tope", nivel: "ok" });
  assert.equal(textoPiezas(PIEZAS({ salida: 800_000_000 })).nivel, "aviso");
  assert.equal(textoPiezas(PIEZAS({ clase_c: 2000 })).nivel, "aviso");
  const mensual = PIEZAS({}, { mes: { clase_a: 0, clase_b: 90, clase_c: 0, salida: 0 },
    limites: { mes: { clase_a: null, clase_b: 100, salida: null }, dia: { clase_b: null, clase_c: null, salida: null } } });
  assert.deepEqual(textoPiezas(mensual), { texto: "Piezas del mes: lecturas 90 % del tope", nivel: "aviso" });
});

test("test_texto_piezas_cortadas", () => {
  const t = textoPiezas(PIEZAS({ clase_b: 2000 }, { cortado: "el uso del día de clase_b llegó al 80 % del plan gratuito; se levanta a las 00:00 UTC", aviso: true }));
  assert.equal(t.nivel, "cortado");
  assert.match(t.texto, /^Piezas en pausa: el uso del día de clase_b/);
  assert.match(t.texto, /se levanta a las 00:00 UTC$/);
});

test("test_texto_piezas_sin_topes_no_muestra_nada", () => {
  const sin = PIEZAS({}, { limites: { mes: { clase_a: null, clase_b: null, salida: null }, dia: { clase_b: null, clase_c: null, salida: null } } });
  assert.deepEqual(textoPiezas(sin), { texto: "", nivel: "ok" });
});

test("test_texto_pista_fuera_del_aire", () => {
  assert.equal(textoPista({ pista: "Artista - Tema", fuera_del_aire: true }), "fuera del aire");
  assert.equal(textoPista({ pista: null, fuera_del_aire: true }), "fuera del aire");
  assert.equal(textoPista({ pista: "Artista - Tema", fuera_del_aire: false }), "Artista - Tema");
  assert.equal(textoPista({ pista: "Artista - Tema" }), "Artista - Tema");
  assert.equal(textoPista({ pista: null }), "");
  assert.equal(textoPista(null), "");
});

test("test_aviso_nuevo_solo_una_vez", () => {
  const a = { id: 7, emisora: "Rock", texto: "no hay audio", hace: 2 };
  const primera = avisoNuevo(a, null, "pc1");
  assert.deepEqual(primera, { texto: "Rock: no hay audio", clave: "pc1:7" });
  assert.deepEqual(avisoNuevo(a, primera.clave, "pc1"), { texto: null, clave: "pc1:7" });          // el mismo id: no otra vez
  assert.deepEqual(avisoNuevo({ ...a, id: 8 }, primera.clave, "pc1"), { texto: "Rock: no hay audio", clave: "pc1:8" });
  assert.equal(avisoNuevo(a, primera.clave, "pc2").texto, "Rock: no hay audio");                  // otra PC
  assert.deepEqual(avisoNuevo(a, "", "pc1"), { texto: "Rock: no hay audio", clave: "pc1:7" });
  assert.deepEqual(avisoNuevo(null, "pc1:7", "pc1"), { texto: null, clave: null });
  assert.deepEqual(avisoNuevo(undefined, null, "pc1"), { texto: null, clave: null });
  // la primera consulta de la página no muestra lo viejo, pero recuerda la clave
  assert.deepEqual(avisoNuevo({ ...a, hace: 31 }, null, "pc1"), { texto: null, clave: "pc1:7" });
  assert.equal(avisoNuevo({ ...a, hace: 30 }, null, "pc1").texto, "Rock: no hay audio");
  assert.equal(avisoNuevo({ ...a, hace: 90, id: 9 }, "pc1:7", "pc1").texto, "Rock: no hay audio");   // ya hubo una consulta: se muestra
});

test("test_con_pc", () => {
  assert.equal(conPc("/api/estado", "3"), "/api/estado?pc=3");
  assert.equal(conPc("/api/escuchar?calidad=96", "3"), "/api/escuchar?calidad=96&pc=3");
  assert.equal(conPc("/api/estado", null), "/api/estado");
  assert.equal(conPc("/api/estado", undefined), "/api/estado");
  assert.equal(conPc("/api/estado", "a b"), "/api/estado?pc=a%20b");
});

test("test_el_vigia_avisa_si_el_audio_no_avanza", () => {
  const v = crearVigia(8000);
  assert.equal(v.mirar(10.0, 0, true), false);
  assert.equal(v.mirar(12.0, 2000, true), false);       // avanza: suena
  assert.equal(v.mirar(12.0, 9000, true), false);       // quieto 7 s
  assert.equal(v.mirar(12.0, 10000, true), true);       // quieto 8 s: la conexión se colgó (p. ej. de wifi a datos)
  assert.equal(v.mirar(12.0, 11000, true), false);      // ya avisó: vuelve a contar desde ahí
  assert.equal(v.mirar(12.0, 18000, true), true);       // sigue sin volver: avisa de nuevo
});

test("test_el_vigia_cuenta_cualquier_cambio_y_se_calla_sin_escuchar", () => {
  const v = crearVigia(8000);
  v.mirar(50.0, 0, true);
  assert.equal(v.mirar(0.0, 7000, true), false);        // reabrir vuelve el tiempo a 0: es un cambio
  assert.equal(v.mirar(0.0, 14000, true), false);
  assert.equal(v.mirar(0.0, 15000, false), false);      // pausado o sin poder escuchar: no avisa...
  assert.equal(v.mirar(0.0, 30000, true), false);       // ...y al volver cuenta de cero
  assert.equal(v.mirar(0.0, 38000, true), true);
  v.reiniciar(38500);
  assert.equal(v.mirar(0.0, 45000, true), false);
});

// --- crear una emisora desde la web ---

const ID = "4iHcTVQbU4QvIJV5Xao0fs";

test("test_nombre_valido_acepta_lo_normal_y_normaliza", () => {
  assert.equal(nombreValido("  Rock Nacional "), "Rock Nacional");
  assert.equal(nombreValido("Café del Mar"), "Café del Mar");
  assert.equal(nombreValido("Radio 90.1 (en vivo)!"), "Radio 90.1 (en vivo)!");
  assert.equal(nombreValido("東京 FM"), "東京 FM");
  assert.equal(nombreValido("a".repeat(60)), "a".repeat(60));
  assert.equal(nombreValido("\uff32\uff4f\uff43\uff4b"), "Rock");        // NFKC: «Ｒｏｃｋ» ancho completo
  assert.notEqual(nombreValido("a\u0301\u0323 b"), null);                // dos marcas combinantes: pasa
  assert.equal(nombreValido("a\u00a0b"), "a b");                           // el espacio duro cae en un espacio
});

test("test_nombre_valido_rechaza_lo_peligroso", () => {
  const malos = ["../x", "a/b", "a\\b", ".oculta", "-opcion", "$(reboot)", "`id`", ";rm -rf ~", "a\u0000b", "a\nb", "a\tb",
    "‮", "ab‮cd", "​", "a b", "x".repeat(61), "", "   ", "...", "((", "a|b", "a&b",
    "<img src=x onerror=alert(1)>", "~/x", "🎸", "\ud800", 123, true, null, undefined, ["a"], {},
    "\u3164", "\uffa0", "Rock\ufe0f", "Rock\u034f", "R\u180bock", "Rock\u{e0100}", "Ro\u00adck", "Ro\u2060ck", "Ro\u115fck",
    "Ro\u1160ck", "Ro\u17b4ck", "Ro\u17b5ck", "Ro\u180fck", "Ro\u206fck", "\ufeffRock", "Rock\u{e0001}", "\u3164 ", "Rock\x85", "\x1fRock", "Rock\x1c",
    "a" + "\u0301".repeat(59), "x\u0302\u0303\u0301\u0300", "1\u0301\u0302\u0303", "\u0301\u0302\u0303 a"];
  for (const m of malos) assert.equal(nombreValido(m), null, JSON.stringify(m));
});

test("test_id_de_playlist_de_link_uri_o_id", () => {
  for (const t of [ID, `spotify:playlist:${ID}`, `https://open.spotify.com/playlist/${ID}`, `https://open.spotify.com/playlist/${ID}?si=abc`,
    `https://open.spotify.com/intl-es/playlist/${ID}`, `  ${ID}\n`]) assert.equal(idDePlaylist(t), ID, t);
  for (const t of [ID.slice(0, 21), ID + "x", `spotify:track:${ID}`, `https://evil.example/playlist/${ID}`, `x${ID}`, "", "x".repeat(400),
    ID.slice(0, 21) + "ñ", 5, null, [ID]]) assert.equal(idDePlaylist(t), null, String(t));
});

test("test_voces_de_idioma_filtra_y_cuenta_en_gb_como_ingles", () => {
  const voces = [{ alias: "dora", idioma: "es" }, { alias: "puck", idioma: "en" }, { alias: "emma", idioma: "en-gb" }];
  assert.deepEqual(vocesDeIdioma(voces, "").map((v) => v.alias), ["dora", "puck", "emma"]);
  assert.deepEqual(vocesDeIdioma(voces, "es").map((v) => v.alias), ["dora"]);
  assert.deepEqual(vocesDeIdioma(voces, "en").map((v) => v.alias), ["puck", "emma"]);
  assert.deepEqual(vocesDeIdioma(null, "es"), []);
});

test("test_cuerpo_de_una_playlist_manda_solo_el_id", () => {
  const r = cuerpoNuevaEmisora({ nombre: " Synth ", origen: "spotify", link: `https://open.spotify.com/playlist/${ID}?si=zz`, voz: "", idioma: "" });
  assert.deepEqual(r, { ok: true, cuerpo: { nombre: "Synth", spotify: ID } });
});

test("test_cuerpo_de_una_carpeta_con_voz_e_idioma", () => {
  const r = cuerpoNuevaEmisora({ nombre: "Rock", origen: "carpeta", carpeta: "0123456789abcdef", voz: "dora", idioma: "es" });
  assert.deepEqual(r, { ok: true, cuerpo: { nombre: "Rock", carpeta: "0123456789abcdef", idioma: "es", voz: "dora" } });
});

test("test_cuerpo_manda_peticiones_si_el_formulario_lo_dice", () => {
  const base = { nombre: "Rock", origen: "spotify", link: ID, voz: "", idioma: "" };
  assert.equal(cuerpoNuevaEmisora({ ...base, peticiones: false }).cuerpo.peticiones, false);
  assert.equal(cuerpoNuevaEmisora({ ...base, peticiones: true }).cuerpo.peticiones, true);
  assert.equal("peticiones" in cuerpoNuevaEmisora(base).cuerpo, false);
});

test("test_checkbox_marcado_por_defecto", () => {
  const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
  const casilla = html.match(/<input[^>]*id="nueva-peticiones"[^>]*>/);
  assert.ok(casilla, "falta la casilla de peticiones en el formulario");
  assert.match(casilla[0], /type="checkbox"/);
  assert.match(casilla[0], /\bchecked\b/);
  assert.match(html, /Acepta peticiones del público/);
  assert.match(html, /Si está marcada, lo que encola un oyente suena para todos/);
  assert.match(html, /\$\("nueva-peticiones"\)\.checked = true/);          // al abrir el formulario vuelve a estar marcada
});

test("test_cuerpo_con_errores_no_se_arma", () => {
  const malo = (campos) => cuerpoNuevaEmisora({ nombre: "Rock", origen: "spotify", link: ID, ...campos });
  assert.equal(malo({ nombre: "../x" }).ok, false);
  assert.equal(malo({ link: "https://ejemplo.com" }).ok, false);
  assert.equal(malo({ origen: "carpeta", carpeta: "/etc" }).ok, false);
  assert.equal(malo({ origen: "carpeta", carpeta: "" }).ok, false);
  assert.equal(malo({ origen: "otro" }).ok, false);
  for (const r of [malo({ nombre: "" }), malo({ link: "" })]) assert.match(r.error, /\S/);
});

test("test_hay_publicadora_y_texto_creando", () => {
  assert.equal(hayPublicadora({ receptores: [{ pc: 1, publica: false }, { pc: 2, publica: true }] }), true);
  assert.equal(hayPublicadora({ receptores: [{ pc: 1, publica: false }] }), false);
  assert.equal(hayPublicadora({ receptores: [] }), false);
  assert.equal(hayPublicadora(null), false);
  assert.equal(textoCreando("Rock"), "Creando Rock…");
});

/* ---------- audio directo por WebRTC ---------- */

const CHROME_ANDROID = { userAgent: "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36", platform: "Linux armv81", maxTouchPoints: 5, RTCPeerConnection: class {} };
const IPHONE = { userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 Version/18.1 Mobile/15E148 Safari/604.1", platform: "iPhone", maxTouchPoints: 5, RTCPeerConnection: class {} };
const IPAD_COMO_MAC = { userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/18.1 Safari/605.1.15", platform: "MacIntel", maxTouchPoints: 5, RTCPeerConnection: class {} };
const MAC = { userAgent: IPAD_COMO_MAC.userAgent, platform: "MacIntel", maxTouchPoints: 0, RTCPeerConnection: class {} };
const ESCRITORIO = { userAgent: "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0", platform: "Linux x86_64", maxTouchPoints: 0, RTCPeerConnection: class {} };

test("test_webrtc_en_ios_empieza_apagado", () => {
  assert.equal(WEBRTC_EN_IOS, false);
});

test("test_es_ios", () => {
  assert.equal(esIos(IPHONE), true);
  assert.equal(esIos({ ...IPHONE, userAgent: "Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X)", platform: "iPad" }), true);
  assert.equal(esIos({ ...IPHONE, userAgent: "Mozilla/5.0 (iPod touch; CPU iPhone OS 15_0 like Mac OS X)", platform: "iPod" }), true);
  assert.equal(esIos(IPAD_COMO_MAC), true);           // iPadOS se presenta como Mac, pero con pantalla táctil
  assert.equal(esIos(MAC), false);
  assert.equal(esIos(CHROME_ANDROID), false);
  assert.equal(esIos(ESCRITORIO), false);
  assert.equal(esIos({}), false);
  assert.equal(esIos(null), false);
});

test("test_usar_webrtc_pide_que_la_pc_lo_anuncie_y_que_el_navegador_pueda", () => {
  assert.equal(usarWebrtc({ webrtc: true }, CHROME_ANDROID), true);
  assert.equal(usarWebrtc({ webrtc: true }, ESCRITORIO), true);
  assert.equal(usarWebrtc({ webrtc: true }, MAC), true);
  assert.equal(usarWebrtc({ webrtc: false }, CHROME_ANDROID), false);
  assert.equal(usarWebrtc({}, CHROME_ANDROID), false);            // una PC vieja no lo anuncia
  assert.equal(usarWebrtc({ webrtc: "si" }, CHROME_ANDROID), false);
  assert.equal(usarWebrtc(null, CHROME_ANDROID), false);
  assert.equal(usarWebrtc(undefined, CHROME_ANDROID), false);
  assert.equal(usarWebrtc({ webrtc: true }, { ...CHROME_ANDROID, RTCPeerConnection: undefined }), false);
  assert.equal(usarWebrtc({ webrtc: true }, null), false);
});

test("test_usar_webrtc_en_ios_solo_con_la_constante", () => {
  assert.equal(usarWebrtc({ webrtc: true }, IPHONE), WEBRTC_EN_IOS);
  assert.equal(usarWebrtc({ webrtc: true }, IPAD_COMO_MAC), WEBRTC_EN_IOS);
  assert.equal(usarWebrtc({ webrtc: true }, IPHONE, true), true);          // el tercer parámetro es el valor de la constante
  assert.equal(usarWebrtc({ webrtc: false }, IPHONE, true), false);
  assert.equal(usarWebrtc({ webrtc: true }, IPHONE, false), false);
});

const SDP = (lineas) => lineas.join("\r\n") + "\r\n";
const CABECERA = ["v=0", "o=- 1 2 IN IP4 127.0.0.1", "s=-", "t=0 0", "m=audio 9 UDP/TLS/RTP/SAVPF 111 63 9", "c=IN IP4 0.0.0.0", "a=recvonly"];

test("test_con_stereo_agrega_a_la_linea_fmtp_de_opus", () => {
  const sdp = SDP([...CABECERA, "a=rtpmap:111 opus/48000/2", "a=fmtp:111 minptime=10;useinbandfec=1", "a=rtpmap:9 G722/8000"]);
  assert.equal(conStereo(sdp), SDP([...CABECERA, "a=rtpmap:111 opus/48000/2",
    "a=fmtp:111 minptime=10;useinbandfec=1;stereo=1;sprop-stereo=1", "a=rtpmap:9 G722/8000"]));
});

test("test_con_stereo_crea_la_linea_fmtp_si_no_hay", () => {
  const sdp = SDP([...CABECERA, "a=rtpmap:111 opus/48000/2", "a=rtpmap:9 G722/8000"]);
  assert.equal(conStereo(sdp), SDP([...CABECERA, "a=rtpmap:111 opus/48000/2", "a=fmtp:111 stereo=1;sprop-stereo=1",
    "a=rtpmap:9 G722/8000"]));
});

test("test_con_stereo_no_duplica_ni_pisa_lo_que_ya_dice", () => {
  const ya = SDP([...CABECERA, "a=rtpmap:111 opus/48000/2", "a=fmtp:111 minptime=10;stereo=1;sprop-stereo=1"]);
  assert.equal(conStereo(ya), ya);
  assert.equal(conStereo(conStereo(ya)), ya);
  const mono = SDP([...CABECERA, "a=rtpmap:111 opus/48000/2", "a=fmtp:111 stereo=0;sprop-stereo=0;useinbandfec=1"]);
  assert.equal(conStereo(mono), SDP([...CABECERA, "a=rtpmap:111 opus/48000/2", "a=fmtp:111 stereo=1;sprop-stereo=1;useinbandfec=1"]));
  const parcial = SDP([...CABECERA, "a=rtpmap:111 opus/48000/2", "a=fmtp:111 stereo=1"]);
  assert.equal(conStereo(parcial), SDP([...CABECERA, "a=rtpmap:111 opus/48000/2", "a=fmtp:111 stereo=1;sprop-stereo=1"]));
});

test("test_con_stereo_toma_el_payload_de_opus_sea_el_que_sea", () => {
  const sdp = SDP([...CABECERA, "a=rtpmap:63 OPUS/48000/2", "a=fmtp:111 otra=cosa", "a=fmtp:63 minptime=10"]);
  const r = conStereo(sdp);
  assert.ok(r.includes("a=fmtp:63 minptime=10;stereo=1;sprop-stereo=1\r\n"));
  assert.ok(r.includes("a=fmtp:111 otra=cosa\r\n"));            // el de otro códec no se toca
});

test("test_con_stereo_respeta_los_saltos_de_linea_y_lo_que_no_es_opus", () => {
  const con_lf = "v=0\na=rtpmap:111 opus/48000/2\na=fmtp:111 minptime=10\n";
  assert.equal(conStereo(con_lf), "v=0\na=rtpmap:111 opus/48000/2\na=fmtp:111 minptime=10;stereo=1;sprop-stereo=1\n");
  const sin_opus = SDP([...CABECERA, "a=rtpmap:9 G722/8000"]);
  assert.equal(conStereo(sin_opus), sin_opus);
  assert.equal(conStereo(""), "");
  assert.equal(conStereo(null), null);
});

/** Un `RTCPeerConnection` de mentira, con lo que usa `esperarCandidatos`. */
function conexionFalsa(estado = "gathering") {
  const oyentes = new Set();
  return {
    iceGatheringState: estado,
    addEventListener(tipo, f) { if (tipo === "icegatheringstatechange") oyentes.add(f); },
    removeEventListener(tipo, f) { oyentes.delete(f); },
    cambiar(nuevo) { this.iceGatheringState = nuevo; for (const f of [...oyentes]) f(); },
    oyentes: () => oyentes.size,
  };
}

test("test_esperar_candidatos_ya_completos", async () => {
  assert.equal(await esperarCandidatos(conexionFalsa("complete"), 50), "completos");
});

test("test_esperar_candidatos_hasta_que_se_completan", async () => {
  const pc = conexionFalsa();
  const espera = esperarCandidatos(pc, 5000);
  pc.cambiar("gathering");                       // cambios que no son el final no la terminan
  setTimeout(() => pc.cambiar("complete"), 10);
  assert.equal(await espera, "completos");
  assert.equal(pc.oyentes(), 0);                 // no deja oyentes colgados
});

test("test_esperar_candidatos_con_tope", async () => {
  const pc = conexionFalsa();
  const antes = Date.now();
  assert.equal(await esperarCandidatos(pc, 40), "tope");
  assert.ok(Date.now() - antes >= 35);
  assert.equal(pc.oyentes(), 0);
});

test("test_texto_via", () => {
  assert.deepEqual(textoVia("directo"), { texto: "directo", ayuda: "El audio llega directo desde tu PC" });
  assert.deepEqual(textoVia("sitio"), { texto: "por el sitio", ayuda: "El audio pasa por el sitio" });
  assert.deepEqual(textoVia("conectando"), { texto: "", ayuda: "" });
  assert.deepEqual(textoVia(null), { texto: "", ayuda: "" });
});

test("volumen en 0 cierra el audio y subirlo desde 0 lo reabre solo si se cerró por el volumen", async () => {
  const { accionPorVolumen, volumenAlEscuchar, VOLUMEN_MINIMO } = await import("../social.js");
  assert.equal(accionPorVolumen(30, 0, true, false), "cerrar");
  assert.equal(accionPorVolumen(0, 10, false, true), "abrir");
  assert.equal(accionPorVolumen(0, 10, false, false), null);        // estaba en pausa: subir el volumen no la saca
  assert.equal(accionPorVolumen(30, 40, true, false), null);
  assert.equal(accionPorVolumen(30, 0, false, false), null);        // ya no escuchaba
  assert.equal(accionPorVolumen(0, 0, false, true), null);
  assert.equal(volumenAlEscuchar(0), VOLUMEN_MINIMO);
  assert.equal(volumenAlEscuchar(20), 20);
});

test("una pausa de afuera se distingue de las de la propia página", async () => {
  const { esPausaDeAfuera } = await import("../social.js");
  assert.equal(esPausaDeAfuera({ escuchando: true, terminado: false, ahora: 10000, ultimaPropia: 1000 }), true);
  assert.equal(esPausaDeAfuera({ escuchando: true, terminado: false, ahora: 2000, ultimaPropia: 1000 }), false);
  assert.equal(esPausaDeAfuera({ escuchando: false, terminado: false, ahora: 10000, ultimaPropia: 1000 }), false);
  assert.equal(esPausaDeAfuera({ escuchando: true, terminado: true, ahora: 10000, ultimaPropia: 1000 }), false);
});

/* ---------- invitados ---------- */

test("test_usar_webrtc_con_invitado_no_lo_frena_ios", () => {
  assert.equal(usarWebrtc({ webrtc: true }, IPHONE, WEBRTC_EN_IOS, true), true);        // iOS no lo impide a un invitado
  assert.equal(usarWebrtc({ webrtc: true }, IPHONE, WEBRTC_EN_IOS, false), false);      // la cuenta sigue con el stream
  assert.equal(usarWebrtc({ webrtc: true }, IPHONE), false);
  assert.equal(usarWebrtc({ webrtc: false }, IPHONE, WEBRTC_EN_IOS, true), false);      // lo demás sigue valiendo
  assert.equal(usarWebrtc({ webrtc: true }, { ...IPHONE, RTCPeerConnection: undefined }, WEBRTC_EN_IOS, true), false);
  assert.equal(usarWebrtc({ webrtc: true }, CHROME_ANDROID, WEBRTC_EN_IOS, true), true);
  assert.equal(WEBRTC_EN_IOS, false);
});

test("test_espera_de_reintento", () => {
  assert.deepEqual(ESPERAS_REINTENTO, [2000, 5000, 15000, 30000]);
  assert.deepEqual([0, 1, 2, 3, 4, 5].map(esperaReintento), [2000, 5000, 15000, 30000, 30000, 30000]);
  assert.equal(esperaReintento(1000), 30000);
  assert.equal(esperaReintento(-1), 2000);
  assert.equal(esperaReintento(undefined), 2000);
});

test("test_texto_vence", () => {
  assert.equal(textoVence(null), "sin límite");
  assert.equal(textoVence(undefined), "sin límite");
  assert.equal(textoVence(1800), "vence en 30 min");
  assert.equal(textoVence(61), "vence en 2 min");
  assert.equal(textoVence(5), "vence en 1 min");
  assert.equal(textoVence(0), "vence en 1 min");
  assert.equal(textoVence(3599), "vence en 60 min");
  assert.equal(textoVence(3600), "vence en 1 h");
  assert.equal(textoVence(10000), "vence en 3 h");
  assert.equal(textoVence(43200), "vence en 12 h");
});

test("test_aviso_ios_del_invitado", () => {
  assert.equal(AVISO_IOS_INVITADO, "En iPhone, con la pantalla bloqueada, puede cortarse.");
});

test("el dial de un invitado sin control es solo la emisora que suena, y con control es el de siempre", () => {
  const sin = { invitado: { control: false, usuario: "ana" }, receptor: { radio: radioReal("juan", "Cumbia", undefined) } };
  assert.deepEqual(emisorasDelDial(sin, null, "ana"), {
    usuario: "juan", emisoras: [{ nombre: "Cumbia", icono: "/api/icono/juan/Cumbia", tipo: "mp3" }] });
  const propia = { invitado: { control: false, usuario: "ana" }, receptor: { radio: radioReal(null, "Rock & Roll/1", undefined) } };
  assert.equal(emisorasDelDial(propia, null, "ana").emisoras[0].icono, "/api/icono/ana/Rock%20%26%20Roll%2F1");
  const nada = { invitado: { control: false, usuario: "ana" }, receptor: null };
  assert.deepEqual(emisorasDelDial(nada, null, "ana"), { usuario: "ana", emisoras: [] });
  const con = { invitado: { control: true, usuario: "ana" }, receptor: { radio: radioReal("ana", "Rock", ["Rock", "Jazz"]) } };
  assert.deepEqual(emisorasDelDial(con, CADENAS, "ana").emisoras.map((e) => e.nombre), ["Rock", "Jazz"]);
});

test("un invitado sin control no salta; los motivos hablan de la radio y no de tu PC", () => {
  const radio = { estacion: "Rock", encendida: true };
  const est = (control) => ({ invitado: { control }, receptor: { en_linea: true, radio } });
  assert.equal(puedeSaltar(est(true), true), true);
  assert.equal(puedeSaltar(est(false), true), false);
  assert.deepEqual(puedeSintonizar({ invitado: { control: true }, receptor: { en_linea: false } }), { ok: false, motivo: "la radio no está conectada" });
  assert.deepEqual(puedeSintonizar({ invitado: { control: false }, receptor: null }), { ok: false, motivo: "la radio no está conectada" });
  assert.deepEqual(puedeSintonizar(est(false)), { ok: true, motivo: null });
});

test("el sitio reserva /invitado: no es una cadena", () => {
  assert.equal(cadenaDeRuta("/invitado"), null);
});

/* ---------- centro de conexiones ---------- */

test("test_duraciones_de_invitacion", () => {
  assert.deepEqual(DURACIONES_INVITACION, [["30m", "30 min"], ["3h", "3 h"], ["6h", "6 h"], ["12h", "12 h"], ["sin_limite", "Sin límite"]]);
});

test("test_fila_invitacion", () => {
  const base = { id: 4, nombre: "Asado del sábado", control: true, vence_en: null, pc: 1, pc_nombre: "casa", en_linea: true, oyentes: 2 };
  assert.deepEqual(filaInvitacion(base), { nombre: "Asado del sábado", control: "control", vence: "sin límite", oyentes: "2 oyentes" });
  assert.deepEqual(filaInvitacion({ ...base, control: false, vence_en: 14400, oyentes: 1 }),
    { nombre: "Asado del sábado", control: "solo oír", vence: "vence en 4 h", oyentes: "1 oyente" });
  assert.equal(filaInvitacion({ ...base, oyentes: 0 }).oyentes, "0 oyentes");
  assert.equal(filaInvitacion({ ...base, en_linea: false, oyentes: 0 }).oyentes, "PC fuera de línea");
  assert.equal(filaInvitacion({ ...base, en_linea: false, oyentes: 3 }).oyentes, "PC fuera de línea");
});

test("test_cuerpo_invitacion", () => {
  const ok = { nombre: "  Lucía  ", control: true, duracion: "3h" };
  assert.deepEqual(cuerpoInvitacion(ok), { nombre: "Lucía", control: true, duracion: "3h" });
  assert.deepEqual(cuerpoInvitacion({ ...ok, control: false, duracion: "sin_limite", pc: "2" }), { nombre: "Lucía", control: false, duracion: "sin_limite", pc: 2 });
  assert.equal("pc" in cuerpoInvitacion({ ...ok, pc: null }), false);
  assert.equal("pc" in cuerpoInvitacion({ ...ok, pc: "" }), false);
  const largo = "a".repeat(41);
  assert.deepEqual(cuerpoInvitacion({ ...ok, nombre: largo }), { error: "el nombre va de 1 a 40 letras" });
  assert.deepEqual(cuerpoInvitacion({ ...ok, nombre: "   " }), { error: "el nombre va de 1 a 40 letras" });
  assert.deepEqual(cuerpoInvitacion({ ...ok, nombre: undefined }), { error: "el nombre va de 1 a 40 letras" });
  assert.equal(cuerpoInvitacion({ ...ok, nombre: "a".repeat(40) }).nombre.length, 40);
  assert.equal(cuerpoInvitacion({ ...ok, nombre: "  " + largo.slice(1) + "  " }).error, undefined);     // 40 después de recortar
  assert.deepEqual(cuerpoInvitacion({ ...ok, duracion: "1h" }), { error: "elegí cuánto dura la invitación" });
  assert.equal(cuerpoInvitacion({ ...ok, control: undefined }).control, false);
});

test("test_wav_de_silencio_para_el_ancla", async () => {
  const { wavSilencio } = await import("../social.js");
  const wav = wavSilencio(10, 8000);
  const vista = new DataView(wav.buffer);
  const texto = (i) => String.fromCharCode(...wav.slice(i, i + 4));
  assert.equal(texto(0), "RIFF"); assert.equal(texto(8), "WAVE"); assert.equal(texto(12), "fmt "); assert.equal(texto(36), "data");
  assert.equal(vista.getUint32(4, true), wav.length - 8);
  assert.equal(vista.getUint16(20, true), 1);       // PCM
  assert.equal(vista.getUint16(22, true), 1);       // mono
  assert.equal(vista.getUint32(24, true), 8000);
  assert.equal(vista.getUint16(34, true), 8);       // 8 bits: el silencio es 128
  assert.equal(vista.getUint32(40, true), 80000);
  assert.equal(wav.length, 44 + 80000);
  assert.ok(wav.slice(44).every((b) => b === 128));
});
