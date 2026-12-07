"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const L = require("../cassette-fm@cassette-fm/logic.js");

const encendida = { encendida: true, estacion: "Regueton 2000", pista: "Zion & Lennox - Ahora", volumen: 70 };
const apagada = { encendida: false, estacion: "Regueton 2000", pista: null, volumen: 70 };

test("etiqueta: nombre de la estación solo si está encendida y se pide mostrarla", () => {
  assert.equal(L.etiqueta(encendida, true), "Regueton 2000");
  assert.equal(L.etiqueta(apagada, true), "");
  assert.equal(L.etiqueta(encendida, false), "");
  assert.equal(L.etiqueta(null, true), "");
  assert.equal(L.etiqueta(undefined, true), "");
});

test("tooltip: encendida con pista", () => {
  assert.equal(L.tooltip(encendida), "Regueton 2000\nZion & Lennox - Ahora\nVolumen 70");
});

test("tooltip: encendida sin pista omite la línea", () => {
  assert.equal(L.tooltip({ ...encendida, pista: null }), "Regueton 2000\nVolumen 70");
});

test("tooltip: apagada", () => {
  assert.equal(L.tooltip(apagada), "Apagada · volumen 70");
});

test("tooltip: fuera del aire reemplaza a la pista", () => {
  assert.equal(L.tooltip({ ...encendida, fuera_del_aire: true }), "Regueton 2000\nfuera del aire\nVolumen 70");
  assert.equal(L.tooltip({ ...encendida, pista: null, fuera_del_aire: true }), "Regueton 2000\nfuera del aire\nVolumen 70");
  assert.equal(L.tooltip({ ...encendida, fuera_del_aire: false }), "Regueton 2000\nZion & Lennox - Ahora\nVolumen 70");
  assert.equal(L.tooltip({ ...apagada, fuera_del_aire: true }), "Apagada · volumen 70");     // apagada: no vale
  assert.equal(L.FUERA_DEL_AIRE, "fuera del aire");
});

test("nombreDelDial: la emisora que suena fuera del aire lo dice", () => {
  const e = { encendida: true, estacion: "Rock", usuario: "juan", fuera_del_aire: true };
  assert.equal(L.nombreDelDial("Rock", e, "yo", "juan"), "Rock · fuera del aire");
  assert.equal(L.nombreDelDial("Rock", e, "yo", "yo"), "Rock");                        // la "Rock" tuya no es esa
  assert.equal(L.nombreDelDial("Jazz", e, "yo", "juan"), "Jazz");
  assert.equal(L.nombreDelDial("Rock", { ...e, fuera_del_aire: false }, "yo", "juan"), "Rock");
  assert.equal(L.nombreDelDial("Rock", { ...e, encendida: false }, "yo", "juan"), "Rock");
  assert.equal(L.nombreDelDial(null, e, "yo", "juan"), "");
  assert.equal(L.nombreDelDial("Rock", null, "yo", "juan"), "Rock");
});

test("estadoRemoto: lleva fuera_del_aire de la radio", () => {
  const status = { codigo: 200, datos: { encendida: true, estacion: "Rock", pista: "T", estaciones: ["Rock"], fuente: "carpeta",
                                         segundo: 1, iconos: {}, fuera_del_aire: true } };
  assert.equal(L.estadoRemoto(status, { escuchando: true, volumen: 5 }, "h").fuera_del_aire, true);
  status.datos.fuera_del_aire = undefined;
  assert.equal(L.estadoRemoto(status, { escuchando: true, volumen: 5 }, "h").fuera_del_aire, false);
});

test("tooltip: servicio caído", () => {
  assert.equal(L.tooltip(null), "cassette-fm no responde");
  assert.equal(L.tooltip(undefined), "cassette-fm no responde");
});

test("accionDeRueda", () => {
  assert.equal(L.accionDeRueda("up"), "siguiente");
  assert.equal(L.accionDeRueda("down"), "anterior");
  assert.equal(L.accionDeRueda("left"), null);
  assert.equal(L.accionDeRueda(undefined), null);
});

test("crearLimitador deja pasar una acción por ventana, contada desde la última aceptada", () => {
  const ok = L.crearLimitador(150);
  assert.equal(ok(1000), true);
  assert.equal(ok(1100), false);
  assert.equal(ok(1160), true);
  assert.equal(ok(1200), false);
});

test("pedidoHttp: línea inicial y cabeceras", () => {
  const p = L.pedidoHttp("GET", "/estado");
  assert.ok(p.startsWith("GET /estado HTTP/1.0\r\n"));
  assert.ok(p.includes("Host: 127.0.0.1\r\n"));
  assert.ok(!p.includes("Content-Length"));
  assert.ok(p.endsWith("\r\n\r\n"));
});

test("pedidoHttp: Content-Length en bytes UTF-8, no en caracteres", () => {
  const cuerpo = { estacion: "Ñandú" };
  const json = JSON.stringify(cuerpo);
  const p = L.pedidoHttp("POST", "/sintonizar", cuerpo);
  assert.ok(p.startsWith("POST /sintonizar HTTP/1.0\r\n"));
  assert.ok(Buffer.byteLength(json) > json.length);
  assert.ok(p.includes(`Content-Length: ${Buffer.byteLength(json)}\r\n`));
  assert.ok(p.includes("Content-Type: application/json\r\n"));
  assert.ok(p.endsWith("\r\n\r\n" + json));
});

test("parsearRespuesta: 200 con JSON", () => {
  const r = L.parsearRespuesta('HTTP/1.0 200 OK\r\nContent-Type: application/json; charset=utf-8\r\n\r\n{"encendida":true}');
  assert.deepEqual(r, { codigo: 200, datos: { encendida: true } });
});

test("parsearRespuesta: error del servicio", () => {
  const r = L.parsearRespuesta('HTTP/1.0 409 Conflict\r\n\r\n{"error":"No hay estaciones"}');
  assert.equal(r.codigo, 409);
  assert.equal(r.datos.error, "No hay estaciones");
});

test("parsearRespuesta: basura, vacío o JSON cortado no lanzan", () => {
  const caido = { codigo: 0, datos: null };
  assert.deepEqual(L.parsearRespuesta(""), caido);
  assert.deepEqual(L.parsearRespuesta("basura"), caido);
  assert.deepEqual(L.parsearRespuesta(undefined), caido);
  assert.deepEqual(L.parsearRespuesta('HTTP/1.0 200 OK\r\n\r\n{"encendida":tr'), caido);
  assert.deepEqual(L.parsearRespuesta("HTTP/1.0 200 OK\r\n\r\n"), caido);
});

test("parsearRespuesta: acepta cuerpo con acentos", () => {
  const r = L.parsearRespuesta('HTTP/1.0 200 OK\r\n\r\n{"estacion":"Música Ñandú"}');
  assert.equal(r.datos.estacion, "Música Ñandú");
});

const VOCES = [
  { alias: "puck", voz: "am_puck", idioma: "en", emisoras: ["Happy Eighties"] },
  { alias: "emma", voz: "bf_emma", idioma: "en-gb", emisoras: [] },
  { alias: "dora", voz: "ef_dora", idioma: "es", emisoras: ["Sing", "Otra"] },
];

test("parsearVoces", () => {
  assert.deepEqual(L.parsearVoces(JSON.stringify(VOCES) + "\n"), VOCES);
  assert.equal(L.parsearVoces("usage: cassette [-h]"), null);
  assert.equal(L.parsearVoces('{"alias": "x"}'), null);
  assert.equal(L.parsearVoces('[{"alias": "x"}]'), null);
  assert.equal(L.parsearVoces(null), null);
});

test("vocesDelIdioma: en-gb cuenta como inglés; Cualquiera las muestra todas", () => {
  assert.deepEqual(L.vocesDelIdioma(VOCES, "en").map(v => v.alias), ["puck", "emma"]);
  assert.deepEqual(L.vocesDelIdioma(VOCES, "es").map(v => v.alias), ["dora"]);
  assert.equal(L.vocesDelIdioma(VOCES, "").length, 3);
});

test("etiquetaDeVoz", () => {
  assert.equal(L.etiquetaDeVoz(VOCES[1]), "emma");
  assert.equal(L.etiquetaDeVoz(VOCES[2]), "dora · Sing, Otra");
  assert.equal(L.etiquetaDeVoz(null), "Al azar");
});

test("elegir una voz con Cualquiera fija su idioma; con idioma elegido no lo cambia", () => {
  assert.deepEqual(L.elegirVoz({ idioma: "", voz: null }, VOCES[1]), { idioma: "en", voz: VOCES[1] });
  assert.deepEqual(L.elegirVoz({ idioma: "es", voz: null }, VOCES[2]), { idioma: "es", voz: VOCES[2] });
  assert.deepEqual(L.elegirVoz({ idioma: "es", voz: VOCES[2] }, null), { idioma: "es", voz: null });
});

test("cambiar a un idioma que la voz no habla la vuelve a Al azar", () => {
  assert.deepEqual(L.elegirIdioma({ idioma: "", voz: VOCES[2] }, "en"), { idioma: "en", voz: null });
  assert.deepEqual(L.elegirIdioma({ idioma: "en", voz: VOCES[1] }, "en"), { idioma: "en", voz: VOCES[1] });
  assert.deepEqual(L.elegirIdioma({ idioma: "es", voz: VOCES[2] }, ""), { idioma: "", voz: VOCES[2] });
});

test("faltante", () => {
  assert.equal(L.faltante("  ", "x"), "Falta el nombre");
  assert.equal(L.faltante("Sing", " "), "Falta la playlist o la carpeta");
  assert.equal(L.faltante("Sing", "x"), null);
  assert.equal(L.faltante("Sing", "/home/x/Música/Rock"), null);
});

test("argumentosNueva: cada dato es un argumento, sin shell; las opciones antes de -- y del nombre", () => {
  const link = "https://open.spotify.com/playlist/4iH?si=b5";
  assert.deepEqual(L.argumentosNueva("Sing «2»", link, { idioma: "", voz: null }), ["nueva", "--", "Sing «2»", link]);
  assert.deepEqual(L.argumentosNueva("S", link, { idioma: "es", voz: VOCES[2] }),
                   ["nueva", "--voz", "dora", "--idioma", "es", "--", "S", link]);
  assert.deepEqual(L.argumentosNueva("S", link, { idioma: "en", voz: null }), ["nueva", "--idioma", "en", "--", "S", link]);
  // un nombre que empieza con - no es una opción (con -h, cassette mostraría la ayuda y saldría con 0)
  assert.deepEqual(L.argumentosNueva("-h", link, { idioma: "", voz: null }), ["nueva", "--", "-h", link]);
});

test("argumentosNueva: sin peticiones del público suma --sin-peticiones antes de --", () => {
  const link = "https://open.spotify.com/playlist/4iH?si=b5";
  assert.deepEqual(L.argumentosNueva("S", link, { idioma: "", voz: null }, null, false),
                   ["nueva", "--sin-peticiones", "--", "S", link]);
  assert.deepEqual(L.argumentosNueva("S", link, { idioma: "", voz: null }, null, true), ["nueva", "--", "S", link]);
  assert.deepEqual(L.argumentosNueva("S", link, { idioma: "es", voz: VOCES[2] }, "/l.png", false),
                   ["nueva", "--voz", "dora", "--idioma", "es", "--icono=/l.png", "--sin-peticiones", "--", "S", link]);
});

test("mensajeDeError", () => {
  assert.equal(L.mensajeDeError(1, "", "la playlist está vacía\n"), "la playlist está vacía");
  assert.equal(L.mensajeDeError(1, "✓ Sing (3 temas)\nLa emisora quedó guardada…\n\n", ""), "La emisora quedó guardada…");
  assert.equal(L.mensajeDeError(2, "", ""), "cassette nueva terminó con error (código 2)");
});

test("argumentosMuestra: voz, su idioma y el nombre escrito", () => {
  assert.deepEqual(L.argumentosMuestra(VOCES[1], "  Sing 2 "),
                   ["muestra", "--voz=emma", "--idioma=en-gb", "--radio=Sing 2"]);
  // un nombre que empieza con - va pegado a su opción: argparse no lo toma como otra opción
  assert.deepEqual(L.argumentosMuestra(VOCES[2], "-h"), ["muestra", "--voz=dora", "--idioma=es", "--radio=-h"]);
});

test("botonMuestra", () => {
  assert.deepEqual(L.botonMuestra(null, "quieto"), { texto: "▶", activo: false });
  assert.deepEqual(L.botonMuestra(VOCES[2], "quieto"), { texto: "▶", activo: true });
  assert.deepEqual(L.botonMuestra(VOCES[2], "generando"), { texto: "…", activo: false });
  assert.deepEqual(L.botonMuestra(VOCES[2], "sonando"), { texto: "■", activo: true });
});

test("rutaDeMuestra", () => {
  assert.equal(L.rutaDeMuestra("/home/x/.cache/cassette-dj/muestras/ab.wav\n"), "/home/x/.cache/cassette-dj/muestras/ab.wav");
  assert.equal(L.rutaDeMuestra("algo raro"), null);
  assert.equal(L.rutaDeMuestra(""), null);
});

test("argumentosNueva con logo: --icono pegado, antes del --", () => {
  const link = "https://open.spotify.com/playlist/4iH?si=b5";
  assert.deepEqual(L.argumentosNueva("S", link, { idioma: "es", voz: VOCES[2] }, "/home/x/Mis imágenes/á.png"),
                   ["nueva", "--voz", "dora", "--idioma", "es", "--icono=/home/x/Mis imágenes/á.png", "--", "S", link]);
  assert.deepEqual(L.argumentosNueva("S", link, { idioma: "", voz: null }, null), ["nueva", "--", "S", link]);
});

test("argumentosExaminar y rutaElegida", () => {
  assert.deepEqual(L.argumentosExaminar(), ["--file-selection", "--title=Logo de la emisora",
                                            "--file-filter=Imágenes | *.png *.jpg *.jpeg *.svg *.PNG *.JPG *.JPEG *.SVG"]);
  assert.equal(L.rutaElegida(0, "/a/b c.png\n"), "/a/b c.png");
  assert.equal(L.rutaElegida(1, ""), null);
  assert.equal(L.rutaElegida(0, "\n"), null);
});

test("argumentosCarpeta: zenity elige una carpeta", () => {
  assert.deepEqual(L.argumentosCarpeta(), ["--file-selection", "--directory", "--title=Carpeta de la emisora"]);
  assert.equal(L.rutaElegida(0, "/home/x/Música/Rock\n"), "/home/x/Música/Rock");
});

test("argumentosNueva con una carpeta: la ruta va donde iba el link", () => {
  assert.deepEqual(L.argumentosNueva("Rock", "/home/x/Mi música/Rock", { idioma: "", voz: null }),
                   ["nueva", "--", "Rock", "/home/x/Mi música/Rock"]);
});

// --- el dial ---

const fila = (f) => f.map(e => e.nombre + ":" + e.desplazamiento).join(" ");

test("filaDial: con pocas, todas, la actual en 0 y la que sobra a la derecha", () => {
  assert.equal(fila(L.filaDial(["A", "B", "C"], "B")), "A:-1 B:0 C:1");
  assert.equal(fila(L.filaDial(["A", "B", "C", "D"], "A")), "D:-1 A:0 B:1 C:2");
  assert.equal(fila(L.filaDial(["A"], "A")), "A:0");
  assert.deepEqual(L.filaDial([], null), []);
});

test("filaDial: con más de 7, 3 a cada lado, circular", () => {
  const ocho = ["A", "B", "C", "D", "E", "F", "G", "H"];
  assert.equal(fila(L.filaDial(ocho, "A")), "F:-3 G:-2 H:-1 A:0 B:1 C:2 D:3");
  assert.equal(fila(L.filaDial(ocho, "H")), "E:-3 F:-2 G:-1 H:0 A:1 B:2 C:3");
});

test("filaDial: sin actual, la primera en el centro", () => {
  assert.equal(fila(L.filaDial(["A", "B", "C"], null)), "C:-1 A:0 B:1");
  assert.equal(fila(L.filaDial(["A", "B", "C"], "Borrada")), "C:-1 A:0 B:1");
});

test("teclaDial", () => {
  assert.equal(L.teclaDial("Left"), "anterior");
  assert.equal(L.teclaDial("Right"), "siguiente");
  assert.equal(L.teclaDial("Escape"), "cerrar");
  assert.equal(L.teclaDial("a"), null);
});

test("crearCola: uno a la vez, y al terminar solo el último que se pidió", () => {
  const enviados = [];
  const cola = L.crearCola((d) => enviados.push(d));
  cola.pedir(1); cola.pedir(2); cola.pedir(3);
  assert.deepEqual(enviados, [1]);
  cola.listo();
  assert.deepEqual(enviados, [1, 3]);
  cola.listo();
  assert.deepEqual(enviados, [1, 3]);
  cola.pedir(4);
  assert.deepEqual(enviados, [1, 3, 4]);
});

test("barraVolumen", () => {
  // un cuadrado por cada 5 %
  assert.equal(L.barraVolumen(60), "▮".repeat(12) + "▱".repeat(8) + " 60");
  assert.equal(L.barraVolumen(5), "▮" + "▱".repeat(19) + " 5");
  assert.equal(L.barraVolumen(100), "▮".repeat(20) + " 100");
  assert.equal(L.barraVolumen(0), "Apagada");
});

test("iconoDe", () => {
  assert.equal(L.iconoDe("Sing", { "Power F.M.": "/p.png" }, "/g.png"), "/g.png");
  assert.equal(L.iconoDe("Power F.M.", { "Power F.M.": "/p.png" }, "/g.png"), "/p.png");
  assert.equal(L.iconoDe("X", undefined, "/g.png"), "/g.png");
});

test("volumenTrasRespuesta: solo sintonizar con la radio apagada adopta el volumen de la radio", () => {
  assert.equal(L.volumenTrasRespuesta(0, 50, true), 50);     // ▶ con la radio apagada: prende en 50
  assert.equal(L.volumenTrasRespuesta(0, 5, false), 0);      // respuesta vieja de /volumen 5 con el 0 en camino
  assert.equal(L.volumenTrasRespuesta(30, 60, true), 30);    // lo local manda si no estaba en 0
});

test("teclaDial: la barra espaciadora alterna (mutea / desmutea)", () => {
  assert.equal(L.teclaDial("space"), "alternar");
});

test("muteada: apagada o con el monitor local silenciado", () => {
  assert.equal(L.muteada({ encendida: true }), false);
  assert.equal(L.muteada({ encendida: true, monitor_local: true }), false);
  assert.equal(L.muteada({ encendida: true, monitor_local: false }), true);
  assert.equal(L.muteada({ encendida: false }), true);
  assert.equal(L.muteada(null), true);
});

test("teclaDial: la s salta el tema", () => {
  assert.equal(L.teclaDial("s"), "saltar");
});

test("puedeSaltar: solo con la radio sonando en una emisora", () => {
  assert.equal(L.puedeSaltar({ encendida: true, estacion: "A" }), true);
  assert.equal(L.puedeSaltar({ encendida: false, estacion: "A" }), false);
  assert.equal(L.puedeSaltar({ encendida: true, estacion: null }), false);
  assert.equal(L.puedeSaltar(null), false);
});

test("teclaDial: Enter también cierra", () => {
  assert.equal(L.teclaDial("Return"), "cerrar");
});

// --- modo remoto ---

const status = { codigo: 200, datos: { encendida: true, estacion: "B", pista: "Artista - Tema", estaciones: ["A", "B", "C"],
                                       fuente: "spotify", segundo: 3.5, iconos: {} } };
const receptor = { escuchando: true, volumen: 5, error: null };

test("pedidoHttp: sin host ni clave queda igual que siempre", () => {
  assert.equal(L.pedidoHttp("GET", "/estado"), "GET /estado HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n");
});

test("pedidoHttp: con host y clave agrega Host y Authorization", () => {
  const p = L.pedidoHttp("POST", "/station/A", undefined, "100.104.222.41", "secreta");
  assert.equal(p, "POST /station/A HTTP/1.0\r\nHost: 100.104.222.41\r\nAuthorization: Bearer secreta\r\n\r\n");
});

test("parsearUrlServidor", () => {
  assert.deepEqual(L.parsearUrlServidor("http://100.104.222.41:8765"), { host: "100.104.222.41", puerto: 8765 });
  assert.deepEqual(L.parsearUrlServidor("http://100.104.222.41:9000/"), { host: "100.104.222.41", puerto: 9000 });
  assert.deepEqual(L.parsearUrlServidor(" http://mi-pc "), { host: "mi-pc", puerto: 8765 });
  for (const mala of ["https://x:8765", "100.1.1.1:8765", "", "http://", "http://a b:1", "http://x:99999", null, undefined])
    assert.equal(L.parsearUrlServidor(mala), null, String(mala));
});

test("idEstacion codifica para la URL", () => {
  assert.equal(L.idEstacion("Más Gasolina F.M."), "M%C3%A1s%20Gasolina%20F.M.");
  assert.equal(L.idEstacion("A/B"), "A%2FB");
  assert.equal(L.idEstacion("100%"), "100%25");
  assert.equal(L.idEstacion("¿Qué?"), "%C2%BFQu%C3%A9%3F");
});

test("planRemoto: estado y sintonía van al servidor", () => {
  assert.deepEqual(L.planRemoto("/estado", undefined, status.datos, receptor),
                   { destino: "servidor", metodo: "GET", ruta: "/status" });
  assert.deepEqual(L.planRemoto("/sintonizar", { estacion: "A/B" }, status.datos, receptor),
                   { destino: "servidor", metodo: "POST", ruta: "/station/A%2FB" });
  assert.deepEqual(L.planRemoto("/sintonizar", {}, status.datos, receptor), { destino: "ninguno" });
});

test("planRemoto: siguiente y anterior circulan con la lista", () => {
  const e = status.datos;                      // actual: B
  assert.equal(L.planRemoto("/siguiente", undefined, e, receptor).ruta, "/station/C");
  assert.equal(L.planRemoto("/anterior", undefined, e, receptor).ruta, "/station/A");
  assert.equal(L.planRemoto("/siguiente", undefined, { ...e, estacion: "C" }, receptor).ruta, "/station/A");
  assert.equal(L.planRemoto("/anterior", undefined, { ...e, estacion: "A" }, receptor).ruta, "/station/C");
  assert.equal(L.planRemoto("/siguiente", undefined, { ...e, estacion: "Borrada" }, receptor).ruta, "/station/A");
  assert.equal(L.planRemoto("/anterior", undefined, { ...e, estacion: "Borrada" }, receptor).ruta, "/station/C");
  assert.deepEqual(L.planRemoto("/siguiente", undefined, { estaciones: [] }, receptor), { destino: "ninguno" });
  assert.deepEqual(L.planRemoto("/siguiente", undefined, null, receptor), { destino: "ninguno" });
});

test("planRemoto: saltar va al servidor, sin cuerpo", () => {
  assert.deepEqual(L.planRemoto("/saltar", undefined, status.datos, receptor),
                   { destino: "servidor", metodo: "POST", ruta: "/saltar" });
  const nadie = { escuchando: false, volumen: 5, error: null };
  assert.equal(L.planRemoto("/saltar", undefined, { ...status.datos, oyentes: 0 }, nadie).despues, undefined);   // no prende nada
});

test("planRemoto: encendido y volumen van al receptor local", () => {
  const args = (ruta, cuerpo, r = receptor) => L.planRemoto(ruta, cuerpo, status.datos, r).argumentos;
  assert.equal(L.planRemoto("/alternar", undefined, status.datos, receptor).destino, "receptor");
  assert.deepEqual(args("/alternar"), ["off"]);
  assert.deepEqual(args("/alternar", undefined, { escuchando: false, volumen: 5 }), ["on"]);
  assert.deepEqual(args("/encender"), ["on"]);
  assert.deepEqual(args("/volumen", { delta: -10 }), ["volume", "0"]);
  assert.deepEqual(args("/volumen", { delta: 200 }), ["volume", "100"]);
  assert.deepEqual(args("/volumen", { valor: 40 }), ["volume", "40"]);
  assert.deepEqual(args("/volumen", { valor: 400 }), ["volume", "100"]);
  assert.deepEqual(L.planRemoto("/volumen", {}, status.datos, receptor), { destino: "ninguno" });
});

test("planRemoto: elegir emisora con cero oyentes y sin escuchar prende el receptor después", () => {
  const sin = { ...status.datos, oyentes: 0 };
  const nadie = { escuchando: false, volumen: 70, error: null };
  const planes = [L.planRemoto("/sintonizar", { estacion: "C" }, sin, nadie), L.planRemoto("/siguiente", undefined, sin, nadie),
                  L.planRemoto("/anterior", undefined, sin, nadie)];
  assert.deepEqual(planes.map((p) => p.ruta), ["/station/C", "/station/C", "/station/A"]);
  for (const p of planes) {
    assert.equal(p.destino, "servidor");
    assert.equal(p.metodo, "POST");
    assert.deepEqual(p.despues, ["on"]);
  }
});

test("planRemoto: con otros oyentes, ya escuchando o sin dato de oyentes no hay despues", () => {
  const nadie = { escuchando: false, volumen: 70, error: null };
  const casos = [L.planRemoto("/sintonizar", { estacion: "C" }, { ...status.datos, oyentes: 1 }, nadie),
                 L.planRemoto("/sintonizar", { estacion: "C" }, { ...status.datos, oyentes: 0 }, receptor),
                 L.planRemoto("/siguiente", undefined, status.datos, nadie),
                 L.planRemoto("/anterior", undefined, { ...status.datos, oyentes: 2 }, nadie)];
  for (const plan of casos) assert.equal("despues" in plan, false);
});

test("planRemoto: lo que edita o no existe no hace nada", () => {
  for (const r of ["/dj/modo", "/rescan", "/monitor", "/silenciar", "/apagar", "/otra"])
    assert.deepEqual(L.planRemoto(r, {}, status.datos, receptor), { destino: "ninguno" }, r);
});

test("estadoRemoto: lo local manda en encendido y volumen, lo demás es del servidor", () => {
  const e = L.estadoRemoto(status, receptor, "100.104.222.41");
  assert.equal(e.encendida, true);
  assert.equal(e.volumen, 5);
  assert.equal(e.estacion, "B");
  assert.deepEqual(e.estaciones, ["A", "B", "C"]);
  assert.equal(e.aviso, undefined);
});

test("estadoRemoto: la radio principal apagada se avisa solo si se está escuchando", () => {
  const apagadaLejos = { codigo: 200, datos: { ...status.datos, encendida: false } };
  assert.match(L.estadoRemoto(apagadaLejos, receptor, "h").aviso, /principal está apagada/);
  assert.equal(L.estadoRemoto(apagadaLejos, { escuchando: false, volumen: 5 }, "h").aviso, undefined);
});

test("estadoRemoto: clave rechazada, servidor inalcanzable y error del audio", () => {
  const sinClave = L.estadoRemoto({ codigo: 401, datos: { error: "no autorizado" } }, receptor, "100.1.1.1");
  assert.equal(sinClave.aviso, "clave rechazada");
  assert.deepEqual(sinClave.estaciones, []);
  const caido = L.estadoRemoto({ codigo: 0, datos: null }, receptor, "100.1.1.1");
  assert.equal(caido.aviso, "no alcanzo a la radio en 100.1.1.1");
  assert.deepEqual(caido.estaciones, []);
  const sinAudio = L.estadoRemoto(status, { escuchando: false, volumen: 5, error: "sin conexión" }, "h");
  assert.match(sinAudio.aviso, /audio: sin conexión/);
});

test("tooltip: agrega el aviso como última línea", () => {
  assert.equal(L.tooltip({ ...encendida, aviso: "clave rechazada" }),
               "Regueton 2000\nZion & Lennox - Ahora\nVolumen 70\nclave rechazada");
  assert.equal(L.tooltip({ ...apagada, aviso: "no alcanzo a la radio en h" }),
               "Apagada · volumen 70\nno alcanzo a la radio en h");
});

test("parsearReceptor: la salida de lan_receiver.py status --json", () => {
  assert.deepEqual(L.parsearReceptor('{"escuchando": true, "volumen": 40, "error": null}\n'),
                   { escuchando: true, volumen: 40, error: null });
  assert.deepEqual(L.parsearReceptor('{"escuchando": false, "volumen": 0, "error": "clave rechazada"}'),
                   { escuchando: false, volumen: 0, error: "clave rechazada" });
  for (const mala of ["", "no es json", "[]", '{"escuchando": "si"}', '{"escuchando": true}', null, undefined])
    assert.equal(L.parsearReceptor(mala), null, String(mala));
});

test("estadoRemoto: los logos locales reemplazan a las URLs y solo quedan los que el servidor sigue publicando", () => {
  const conLogos = { codigo: 200, datos: { ...status.datos, iconos: { A: "/icon/A?v=1", B: "/icon/B?v=1" } } };
  const locales = { A: "/cache/a.png", B: "/cache/b.png", Vieja: "/cache/v.png" };
  const e = L.estadoRemoto(conLogos, receptor, "h", locales);
  assert.deepEqual(e.iconos, { A: "/cache/a.png", B: "/cache/b.png" });
  assert.deepEqual(L.estadoRemoto(conLogos, receptor, "h").iconos, {});
  assert.deepEqual(L.estadoRemoto({ codigo: 0, datos: null }, receptor, "h", locales).iconos, {});
});

test("parsearIconos: la salida de lan_receiver.py icons", () => {
  assert.deepEqual(L.parsearIconos('{"A": "/cache/a.png"}\n'), { A: "/cache/a.png" });
  assert.deepEqual(L.parsearIconos("{}"), {});
  for (const mala of ["", "x", "[]", '{"A": 3}', "null", null, undefined]) assert.equal(L.parsearIconos(mala), null, String(mala));
});

test("musicaSonando: la emisora pedida ya tiene un tema distinto del que había", () => {
  const ya = { encendida: true, estacion: "B", pista: "Nuevo - Tema", volumen: 50 };
  const m = (e, estacion, antes) => L.musicaSonando(e, "yo", "yo", estacion, antes);
  assert.equal(m(ya, "B", "Viejo - Tema"), true);
  assert.equal(m({ ...ya, pista: "Viejo - Tema" }, "B", "Viejo - Tema"), false);   // sigue el tema viejo
  assert.equal(m({ ...ya, pista: null }, "B", "Viejo - Tema"), false);               // todavía carga
  assert.equal(m({ ...ya, estacion: "A" }, "B", "Viejo - Tema"), false);
  assert.equal(m({ ...ya, encendida: false }, "B", null), false);
  assert.equal(m(ya, "B", null), true);                                              // al abrir con la radio apagada
  assert.equal(m(null, "B", null), false);
});

test("receptorTrasVolumen: en 0 deja de escuchar y subir desde cerrado vuelve a escuchar", () => {
  const escuchando = { escuchando: true, volumen: 40, error: null };
  const cerrado = { escuchando: false, volumen: 0, error: null };
  assert.deepEqual(L.receptorTrasVolumen(escuchando, 0), { escuchando: false, volumen: 0, error: null });
  assert.deepEqual(L.receptorTrasVolumen(cerrado, 10), { escuchando: true, volumen: 10, error: null });
  assert.deepEqual(L.receptorTrasVolumen(escuchando, 60), { escuchando: true, volumen: 60, error: null });
  assert.equal(L.receptorTrasVolumen({ escuchando: false, volumen: 70, error: null }, 60).escuchando, false);
});

// --- Cadenas: el menú y el dial ---

const CADENAS = [
  { usuario: "yo", nombre: "Yo", emisoras: [{ nombre: "Rock", icono: "/api/icono/yo/Rock?v=1", oyentes: [] },
                                             { nombre: "Jazz", icono: null, oyentes: [] }] },
  { usuario: "juan", nombre: "Juan", emisoras: [{ nombre: "Rock", icono: null, oyentes: [{ usuario: "ana", nombre: "Ana" }] },
                                                 { nombre: "Cumbia", icono: "/api/icono/juan/Cumbia?v=z", oyentes: [] }] },
  { usuario: "eva", nombre: "Eva", emisoras: [] },
];

test("timeoutDe: sintonizar espera 20 s", () => {
  assert.equal(L.timeoutDe("/api/sintonizar"), 20000);
  assert.equal(L.timeoutDe("/estado"), 3000);
  assert.equal(L.TIMEOUT_MS, 3000);
  assert.equal(L.TIMEOUT_SINTONIZAR_MS, 20000);
});

test("claveEmisora: usuario/emisora", () => {
  assert.equal(L.claveEmisora("juan", "Rock"), "juan/Rock");
});

test("esLaQueSuena: misma emisora en dos cadenas", () => {
  const ajena = { encendida: true, estacion: "Rock", usuario: "juan" };
  assert.equal(L.esLaQueSuena(ajena, "yo", "juan", "Rock"), true);
  assert.equal(L.esLaQueSuena(ajena, "yo", "yo", "Rock"), false);
  const propia = { encendida: true, estacion: "Rock", usuario: null };
  assert.equal(L.esLaQueSuena(propia, "yo", "juan", "Rock"), false);
  assert.equal(L.esLaQueSuena(propia, "yo", "yo", "Rock"), true);
  const apagada2 = { ...ajena, encendida: false };
  assert.equal(L.esLaQueSuena(apagada2, "yo", "juan", "Rock"), false);
  assert.equal(L.esLaQueSuena({ ...propia, encendida: false }, "yo", "yo", "Rock"), false);
});

test("rotuloOyentes", () => {
  const o = (...n) => n.map((x) => ({ usuario: x.toLowerCase(), nombre: x }));
  assert.equal(L.rotuloOyentes([]), "");
  assert.equal(L.rotuloOyentes(o("Ana")), "Ana");
  assert.equal(L.rotuloOyentes(o("Ana", "Juan")), "Ana, Juan");
  assert.equal(L.rotuloOyentes(o("Ana", "Juan", "Eva", "Leo")), "Ana, Juan +2");
});

test("rotuloCadena", () => {
  assert.equal(L.rotuloCadena(CADENAS[0], 0), "Tu cadena");
  assert.equal(L.rotuloCadena(CADENAS[1], 1), "Cadena de Juan");
  assert.equal(L.rotuloCadena({ usuario: "sin", nombre: "", emisoras: [] }, 2), "Cadena de sin");
});

test("menuCadenas: marca la que suena solo en su cadena y muestra oyentes", () => {
  const estado = { encendida: true, estacion: "Rock", usuario: "juan" };
  const m = L.menuCadenas(CADENAS, estado);
  assert.equal(m.plano, false);
  assert.equal(m.cadenas[1].titulo, "▶ Cadena de Juan");
  assert.equal(m.cadenas[0].titulo, "    Tu cadena");
  assert.equal(m.cadenas[1].emisoras[0].texto, "▶ Rock  · Ana");
  assert.equal(m.cadenas[0].emisoras[0].texto, "    Rock");
  assert.equal(m.cadenas[1].emisoras[0].usuario, "juan");
  assert.equal(m.cadenas[1].emisoras[0].estacion, "Rock");
});

test("menuCadenas: cadena vacía", () => {
  const m = L.menuCadenas(CADENAS, null);
  assert.deepEqual(m.cadenas[2].emisoras, [{ texto: "    (sin emisoras)", usuario: null, estacion: null }]);
});

test("menuCadenas: una sola cadena es plana", () => {
  const m = L.menuCadenas([CADENAS[0]], { encendida: true, estacion: "Rock", usuario: null });
  assert.equal(m.plano, true);
  assert.equal(m.cadenas[0].emisoras[0].texto, "▶ Rock");
});

test("cadenasODeEstado: sin /api/cadenas usa el estado", () => {
  const una = L.cadenasODeEstado({ codigo: 404, datos: { error: "x" } }, { estaciones: ["A", "B"] });
  assert.deepEqual(una, [{ usuario: "", nombre: "", emisoras: [{ nombre: "A", icono: null, oyentes: [] },
                                                              { nombre: "B", icono: null, oyentes: [] }] }]);
  assert.equal(L.cadenasODeEstado({ codigo: 200, datos: { cadenas: CADENAS } }, null), CADENAS);
  const caida = L.cadenasODeEstado({ codigo: 0, datos: null }, null);
  assert.equal(caida.length, 1);
  assert.deepEqual(caida[0].emisoras, []);
  assert.equal(L.cadenasODeEstado({ codigo: 200, datos: { cadenas: [] } }, { estaciones: ["A"] })[0].emisoras.length, 1);
});

test("cadenasDelDial: saltea las ajenas vacías", () => {
  assert.deepEqual(L.cadenasDelDial(CADENAS).map((c) => c.usuario), ["yo", "juan"]);
  const vacia = [{ usuario: "yo", nombre: "Yo", emisoras: [] }, CADENAS[1]];
  assert.deepEqual(L.cadenasDelDial(vacia).map((c) => c.usuario), ["yo", "juan"]);
});

test("pasoCiclico: da toda la vuelta", () => {
  assert.equal(L.pasoCiclico(3, 2, +1), 0);
  assert.equal(L.pasoCiclico(3, 0, -1), 2);
  assert.equal(L.pasoCiclico(1, 0, +1), 0);
});

test("emisoraAlEntrar", () => {
  assert.equal(L.emisoraAlEntrar(CADENAS[1], "Cumbia"), "Cumbia");
  assert.equal(L.emisoraAlEntrar(CADENAS[1], "Nada"), "Rock");     // la que tiene oyentes
  assert.equal(L.emisoraAlEntrar(CADENAS[0], null), "Rock");
  assert.equal(L.emisoraAlEntrar(CADENAS[2], null), null);
});

test("dialInicial: abre en la cadena ajena que suena", () => {
  const c = L.cadenasDelDial(CADENAS);
  assert.deepEqual(L.dialInicial(c, { encendida: true, estacion: "Cumbia", usuario: "juan" }), { i: 1, emisora: "Cumbia" });
  assert.deepEqual(L.dialInicial(c, { encendida: true, estacion: "Jazz", usuario: null }), { i: 0, emisora: "Jazz" });
  assert.deepEqual(L.dialInicial(c, { encendida: true, estacion: "Rock", usuario: "nadie" }), { i: 0, emisora: "Rock" });
  assert.deepEqual(L.dialInicial(c, null), { i: 0, emisora: "Rock" });
});

test("dialInicial: si la cadena que suena no está, no centra en la propia la emisora que suena", () => {
  const c = L.cadenasDelDial(CADENAS);
  // "Jazz" es de la cadena de "nadie", no de la propia, aunque la propia tenga una con el mismo nombre
  assert.deepEqual(L.dialInicial(c, { encendida: true, estacion: "Jazz", usuario: "nadie" }), { i: 0, emisora: "Rock" });
});

test("pedidoSintonizar: sin usuario va por /sintonizar (anda con un servicio viejo) y con usuario por /api/sintonizar", () => {
  for (const sinUsuario of ["", null, undefined]) {
    assert.deepEqual(L.pedidoSintonizar(sinUsuario, "Jazz"), { ruta: "/sintonizar", cuerpo: { estacion: "Jazz" } });
  }
  assert.deepEqual(L.pedidoSintonizar("juan", "Cumbia"),
                   { ruta: "/api/sintonizar", cuerpo: { usuario: "juan", estacion: "Cumbia" } });
  assert.equal(L.timeoutDe("/sintonizar"), 3000);
});

test("teclaDial: ▲ ▼ cadena, + − y RePág/AvPág volumen", () => {
  assert.equal(L.teclaDial("Up"), "cadenaAnterior");
  assert.equal(L.teclaDial("Down"), "cadenaSiguiente");
  for (const t of ["plus", "KP_Add", "Page_Up"]) assert.equal(L.teclaDial(t), "subir", t);
  for (const t of ["minus", "KP_Subtract", "Page_Down"]) assert.equal(L.teclaDial(t), "bajar", t);
  assert.equal(L.teclaDial("Left"), "anterior");
  assert.equal(L.teclaDial("Right"), "siguiente");
  assert.equal(L.teclaDial("space"), "alternar");
});

test("musicaSonando: compara también la cadena", () => {
  const e = { encendida: true, estacion: "Rock", usuario: "juan", pista: "x" };
  assert.equal(L.musicaSonando(e, "yo", "juan", "Rock", null), true);
  assert.equal(L.musicaSonando(e, "yo", "yo", "Rock", null), false);
  assert.equal(L.musicaSonando(e, "yo", "juan", "Rock", "x"), false);
});

test("planRemoto: cadenas y sintonizar de otra cadena", () => {
  assert.deepEqual(L.planRemoto("/api/cadenas", undefined, status.datos, receptor),
                   { destino: "servidor", metodo: "GET", ruta: "/api/cadenas" });
  const cuerpo = { usuario: "juan", estacion: "Rock" };
  assert.deepEqual(L.planRemoto("/api/sintonizar", cuerpo, { ...status.datos, oyentes: 1 }, receptor),
                   { destino: "servidor", metodo: "POST", ruta: "/api/sintonizar", cuerpo });
  const nadie = { escuchando: false, volumen: 5, error: null };
  const plan = L.planRemoto("/api/sintonizar", cuerpo, { ...status.datos, oyentes: 0 }, nadie);
  assert.deepEqual(plan.despues, ["on"]);
  assert.deepEqual(L.planRemoto("/api/sintonizar", { usuario: 3, estacion: "Rock" }, status.datos, receptor),
                   { destino: "ninguno" });
  assert.deepEqual(L.planRemoto("/api/sintonizar", { usuario: "j" }, status.datos, receptor), { destino: "ninguno" });
});

test("estadoRemoto: lleva usuario (null si no viene)", () => {
  assert.equal(L.estadoRemoto(status, receptor, "h").usuario, null);
  const ajena = { codigo: 200, datos: { ...status.datos, usuario: "juan" } };
  assert.equal(L.estadoRemoto(ajena, receptor, "h").usuario, "juan");
});

test("firmaLogos y rutaLogo", () => {
  const firma = L.firmaLogos(CADENAS);
  assert.ok(firma.includes("Cumbia"));
  assert.ok(!firma.includes("/api/icono/yo/Rock?v=1"));
  assert.equal(L.rutaLogo(CADENAS, 1, "Cumbia", {}, { "juan/Cumbia": "/c/x.png" }, "g"), "/c/x.png");
  assert.equal(L.rutaLogo(CADENAS, 0, "Rock", { Rock: "/p/r.png" }, {}, "g"), "/p/r.png");
  assert.equal(L.rutaLogo(CADENAS, 1, "Rock", {}, {}, "g"), "g");
});

test("planRemoto: sintonizar de la cadena propia usa /station/ (servidor LAN viejo sin /api/sintonizar)", () => {
  const nadie = { escuchando: false, volumen: 5, error: null };
  for (const cuerpo of [{ usuario: "", estacion: "A/B" }, { estacion: "A/B" }, { usuario: null, estacion: "A/B" }]) {
    assert.deepEqual(L.planRemoto("/api/sintonizar", cuerpo, { ...status.datos, oyentes: 1 }, receptor),
                     { destino: "servidor", metodo: "POST", ruta: "/station/A%2FB" });
    assert.deepEqual(L.planRemoto("/api/sintonizar", cuerpo, { ...status.datos, oyentes: 0 }, nadie).despues, ["on"]);
  }
  // con un usuario no vacío sigue siendo /api/sintonizar
  assert.equal(L.planRemoto("/api/sintonizar", { usuario: "juan", estacion: "A" }, status.datos, receptor).ruta,
               "/api/sintonizar");
});

// --- emisoras que esta PC no puede tocar (Spotify sin Premium) ---

const SIN_PREMIUM = [
  { usuario: "yo", nombre: "Yo", emisoras: [
    { nombre: "Rock", tipo: "mp3", disponible: true, icono: null, oyentes: [] },
    { nombre: "Pop", tipo: "spotify", disponible: false, icono: null, oyentes: [] }] },
  { usuario: "juan", nombre: "Juan", emisoras: [
    { nombre: "Lista", tipo: "spotify", disponible: false, icono: null, oyentes: [{ usuario: "ana", nombre: "Ana" }] },
    { nombre: "Cumbia", tipo: "mp3", disponible: true, icono: null, oyentes: [] }] },
  { usuario: "eva", nombre: "Eva", emisoras: [
    { nombre: "Solo", tipo: "spotify", disponible: false, icono: null, oyentes: [] }] },
];

test("SOLO_PREMIUM dice lo mismo que la radio", () => {
  assert.equal(L.SOLO_PREMIUM, "Solo disponible con una cuenta de Spotify Premium");
});

test("disponible: ausente cuenta como disponible (radios viejas)", () => {
  assert.equal(L.disponible({ nombre: "A" }), true);
  assert.equal(L.disponible({ nombre: "A", disponible: true }), true);
  assert.equal(L.disponible({ nombre: "A", disponible: false }), false);
});

test("emisoraDisponible: busca por nombre en la cadena; la que no está cuenta como disponible", () => {
  assert.equal(L.emisoraDisponible(SIN_PREMIUM[0], "Pop"), false);
  assert.equal(L.emisoraDisponible(SIN_PREMIUM[0], "Rock"), true);
  assert.equal(L.emisoraDisponible(SIN_PREMIUM[0], "Nada"), true);
  assert.equal(L.emisoraDisponible(SIN_PREMIUM[0], null), true);
});

test("menuCadenas: cada emisora dice si está disponible", () => {
  const m = L.menuCadenas(SIN_PREMIUM, null);
  assert.deepEqual(m.cadenas[0].emisoras.map((e) => e.disponible), [true, false]);
  assert.deepEqual(m.cadenas[1].emisoras.map((e) => e.disponible), [false, true]);
  const vieja = L.menuCadenas(CADENAS, null);       // sin el campo: todas disponibles
  assert.ok(vieja.cadenas[0].emisoras.every((e) => e.disponible === true));
});

test("emisoraAlEntrar: prefiere una disponible", () => {
  assert.equal(L.emisoraAlEntrar(SIN_PREMIUM[1], null), "Cumbia");      // la de los oyentes no se puede tocar
  assert.equal(L.emisoraAlEntrar(SIN_PREMIUM[1], "Lista"), "Lista");    // la recordada se respeta
  assert.equal(L.emisoraAlEntrar(SIN_PREMIUM[2], null), "Solo");        // si no hay ninguna, la primera
  assert.equal(L.emisoraAlEntrar(SIN_PREMIUM[0], null), "Rock");
});

test("dialInicial: sin lo que suena, abre en una disponible", () => {
  const c = L.cadenasDelDial(SIN_PREMIUM);
  assert.deepEqual(L.dialInicial(c, { encendida: true, estacion: "Cumbia", usuario: "juan" }), { i: 1, emisora: "Cumbia" });
  assert.deepEqual(L.dialInicial(c, null), { i: 0, emisora: "Rock" });
});

test("ayudaDelDial: SOLO_PREMIUM si la elegida no está disponible; si no, el volumen", () => {
  assert.equal(L.ayudaDelDial(false, false, 50), L.SOLO_PREMIUM);
  assert.equal(L.ayudaDelDial(true, false, 50), L.barraVolumen(50));
  assert.equal(L.ayudaDelDial(true, true, 50), "Muteada");
  assert.equal(L.ayudaDelDial(true, true, 0), "Apagada");
});

test("esEnter: Enter y el Enter del teclado numérico", () => {
  assert.equal(L.esEnter("Return"), true);
  assert.equal(L.esEnter("KP_Enter"), true);
  assert.equal(L.esEnter("Escape"), false);
  assert.equal(L.esEnter(null), false);
});

// --- Reordenar emisoras ---

test("argumentosMover: el nombre va después de -- (uno que empieza con - no es una opción)", () => {
  assert.deepEqual(L.argumentosMover("-80s-", "arriba"), ["mover", "--", "-80s-", "arriba"]);
  assert.deepEqual(L.argumentosMover("Sing", "abajo"), ["mover", "--", "Sing", "abajo"]);
});

test("filasReordenar: la primera no sube y la última no baja", () => {
  assert.deepEqual(L.filasReordenar(["A", "B", "C"]), [
    { nombre: "A", sube: false, baja: true },
    { nombre: "B", sube: true, baja: true },
    { nombre: "C", sube: true, baja: false },
  ]);
  assert.deepEqual(L.filasReordenar(["A"]), [{ nombre: "A", sube: false, baja: false }]);
  assert.deepEqual(L.filasReordenar([]), []);
  assert.deepEqual(L.filasReordenar(null), []);
});

test("moverEmisora: la lista que queda tras subir o bajar una (sin tocar la original)", () => {
  const lista = ["A", "B", "C"];
  assert.deepEqual(L.moverEmisora(lista, "C", "arriba"), ["A", "C", "B"]);
  assert.deepEqual(L.moverEmisora(lista, "A", "abajo"), ["B", "A", "C"]);
  assert.deepEqual(lista, ["A", "B", "C"]);
});

test("moverEmisora: en el borde, o con un nombre que no está, deja la lista igual", () => {
  assert.deepEqual(L.moverEmisora(["A", "B"], "A", "arriba"), ["A", "B"]);
  assert.deepEqual(L.moverEmisora(["A", "B"], "B", "abajo"), ["A", "B"]);
  assert.deepEqual(L.moverEmisora(["A", "B"], "Z", "arriba"), ["A", "B"]);
});

test("emisorasPropias: los nombres de las emisoras de esta PC, en el orden de la radio", () => {
  assert.deepEqual(L.emisorasPropias({ estaciones: ["A", "B"] }), ["A", "B"]);
  assert.deepEqual(L.emisorasPropias(null), []);
  assert.deepEqual(L.emisorasPropias({}), []);
});
