import test from "node:test";
import assert from "node:assert/strict";
import {
  cadenaDeRuta, filasAhora, rotuloCadena, emisorasDelDial, esLaQueSuena, puedeSintonizar,
  textoOyentes, textoTrafico, textoPiezas, textoPista, avisoNuevo, conPc, crearVigia,
} from "../social.js";

const CADENAS = {
  cadenas: [
    { usuario: "ana", nombre: "Ana", emisoras: [
      { nombre: "Rock", icono: "/api/icono/ana/Rock?v=1", oyentes: [] },
      { nombre: "Jazz", icono: null, oyentes: [{ usuario: "juan", nombre: "Juan" }] }] },
    { usuario: "juan", nombre: "Juan", emisoras: [
      { nombre: "Rock", icono: "/api/icono/juan/Rock?v=2", oyentes: [] },
      { nombre: "Cumbia", icono: null, oyentes: [] }] },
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
    emisoras: [{ nombre: "Rock", icono: "/api/icono/ana/Rock?v=1" }, { nombre: "Jazz", icono: null }, { nombre: "Carpeta", icono: null }],
  });
  const sinUsuario = { receptor: { radio: radioReal(null, "Rock", ["Jazz", "Rock"]) } };   // sin sintonía: la propia
  assert.equal(emisorasDelDial(sinUsuario, CADENAS, "ana").usuario, "ana");
  const ajena = { receptor: { radio: radioReal("juan", "Cumbia", ["Rock", "Jazz"]) } };   // la PC tiene tus emisoras en `estaciones`
  assert.deepEqual(emisorasDelDial(ajena, CADENAS, "ana"), {
    usuario: "juan",
    emisoras: [{ nombre: "Rock", icono: "/api/icono/juan/Rock?v=2" }, { nombre: "Cumbia", icono: null }],
  });
  const perdida = { receptor: { radio: radioReal("zeta", "X", []) } };
  assert.deepEqual(emisorasDelDial(perdida, CADENAS, "ana"), { usuario: "zeta", emisoras: [] });
  assert.deepEqual(emisorasDelDial({ receptor: null }, CADENAS, "ana"), { usuario: "ana", emisoras: [] });
  assert.deepEqual(emisorasDelDial(propia, null, "ana").emisoras.map((e) => e.nombre), ["Rock", "Jazz", "Carpeta"]);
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
