import { test } from "node:test";
import assert from "node:assert/strict";

import vigilante, { revisar } from "../src/vigilante.js";

const GB = 1e9;
const TOKEN = "token-super-secreto-123";
const TEMA = "tema-ntfy-secreto-456";
const CLAVE = "a".repeat(32);

function entorno(extra = {}) {
  return {
    CUENTA_ID: "cuenta123",
    CLAVE_TURN_ID: CLAVE,
    TOPE_GB: "300",
    CF_API_TOKEN: TOKEN,
    NTFY_TEMA: TEMA,
    ...extra,
  };
}

function json(cuerpo, status = 200) {
  return new Response(JSON.stringify(cuerpo), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function respuestaGraphql(bytes) {
  return json({
    data: {
      viewer: {
        accounts: [{ callsTurnUsageAdaptiveGroups: [{ sum: { egressBytes: bytes } }] }],
      },
    },
    errors: null,
  });
}

// Fetch falso: registra los pedidos y contesta según la URL y el método.
function falso({ graphql, borrado, aviso, lista } = {}) {
  const pedidos = [];
  async function fetch(url, opciones = {}) {
    const pedido = {
      url: String(url),
      metodo: opciones.method ?? "GET",
      headers: opciones.headers ?? {},
      cuerpo: opciones.body ?? null,
    };
    pedidos.push(pedido);
    if (pedido.url.endsWith("/client/v4/graphql")) {
      return graphql instanceof Function ? graphql(pedido) : graphql;
    }
    if (pedido.url.endsWith("/calls/turn_keys")) {
      const respuesta = lista ?? json({ success: true, errors: [], messages: [], result: [] });
      return respuesta instanceof Function ? respuesta(pedido) : respuesta;
    }
    if (pedido.url.includes("/calls/turn_keys/")) {
      return borrado instanceof Function ? borrado(pedido) : borrado;
    }
    if (pedido.url.startsWith("https://ntfy.sh/")) {
      return aviso ?? new Response("ok");
    }
    throw new Error(`URL inesperada: ${pedido.url}`);
  }
  fetch.pedidos = pedidos;
  fetch.de = (fragmento) => pedidos.filter((p) => p.url.includes(fragmento));
  fetch.borrados = () => pedidos.filter((p) => p.metodo === "DELETE");
  return fetch;
}

const ahora = (s) => new Date(s);

test("debajo del tope no hace nada", async () => {
  const f = falso({ graphql: respuestaGraphql(299 * GB) });
  const r = await revisar(entorno(), ahora("2026-12-07T10:02:00Z"), f);
  assert.deepEqual(r, { usado: 299 * GB, tope: 300 * GB, accion: "nada" });
  assert.equal(f.borrados().length, 0);
  assert.equal(f.de("ntfy.sh").length, 0);
});

test("en el tope exacto borra la clave y avisa", async () => {
  const f = falso({
    graphql: respuestaGraphql(300 * GB),
    borrado: json({ success: true, errors: [], messages: [], result: { uid: CLAVE } }),
  });
  const r = await revisar(entorno(), ahora("2026-12-07T10:02:00Z"), f);
  assert.deepEqual(r, { usado: 300 * GB, tope: 300 * GB, accion: "cortada" });

  const borrados = f.de("turn_keys");
  assert.equal(borrados.length, 1);
  assert.equal(borrados[0].metodo, "DELETE");
  assert.equal(
    borrados[0].url,
    `https://api.cloudflare.com/client/v4/accounts/cuenta123/calls/turn_keys/${CLAVE}`,
  );

  const avisos = f.de("ntfy.sh");
  assert.equal(avisos.length, 1);
  assert.equal(avisos[0].metodo, "POST");
  assert.equal(avisos[0].url, `https://ntfy.sh/${TEMA}`);
  assert.match(avisos[0].cuerpo, /300/);
  assert.match(avisos[0].headers.Priority, /high|urgent|[45]/);
  assert.ok(avisos[0].headers.Title);
});

test("sobre el tope también corta", async () => {
  const f = falso({
    graphql: respuestaGraphql(450.5 * GB),
    borrado: json({ success: true, errors: [], messages: [], result: {} }),
  });
  const r = await revisar(entorno(), ahora("2026-12-07T10:02:00Z"), f);
  assert.equal(r.accion, "cortada");
  assert.match(f.de("ntfy.sh")[0].cuerpo, /450[.,]5/);
});

test("con 404 la clave ya estaba cortada y no avisa", async () => {
  const f = falso({
    graphql: respuestaGraphql(350 * GB),
    borrado: json({ success: false, errors: [{ code: 10404, message: "no existe" }] }, 404),
  });
  const r = await revisar(entorno(), ahora("2026-12-07T10:02:00Z"), f);
  assert.deepEqual(r, { usado: 350 * GB, tope: 300 * GB, accion: "ya_cortada" });
  assert.equal(f.de("ntfy.sh").length, 0);
});

test("DELETE con otro error: acción error, y avisa solo en la primera corrida de la hora", async () => {
  const borrado = json({ success: false, errors: [{ code: 1000, message: "x" }] }, 500);
  const f1 = falso({ graphql: respuestaGraphql(350 * GB), borrado });
  const r1 = await revisar(entorno(), ahora("2026-12-07T10:03:00Z"), f1);
  assert.equal(r1.accion, "error");
  assert.equal(f1.de("ntfy.sh").length, 1);

  const f2 = falso({ graphql: respuestaGraphql(350 * GB), borrado });
  const r2 = await revisar(entorno(), ahora("2026-12-07T10:07:00Z"), f2);
  assert.equal(r2.accion, "error");
  assert.equal(f2.de("ntfy.sh").length, 0);
});

test("error de GraphQL en el minuto 3 avisa y en el minuto 7 no", async () => {
  const conError = () =>
    json({ data: null, errors: [{ message: "no autorizado", extensions: { code: "authz" } }] });

  const f3 = falso({ graphql: conError });
  const r3 = await revisar(entorno(), ahora("2026-12-07T10:03:00Z"), f3);
  assert.equal(r3.accion, "error");
  assert.equal(f3.de("ntfy.sh").length, 1);
  assert.equal(f3.de("turn_keys").length, 0);

  const f7 = falso({ graphql: conError });
  const r7 = await revisar(entorno(), ahora("2026-12-07T10:07:00Z"), f7);
  assert.equal(r7.accion, "error");
  assert.equal(f7.de("ntfy.sh").length, 0);
});

test("status no 2xx de GraphQL es error", async () => {
  const f = falso({ graphql: new Response("boom", { status: 502 }) });
  const r = await revisar(entorno(), ahora("2026-12-07T10:01:00Z"), f);
  assert.equal(r.accion, "error");
  assert.equal(f.borrados().length, 0);
  assert.equal(f.de("ntfy.sh").length, 1);
});

test("si fetch tira una excepción es error y no se propaga", async () => {
  const f = falso({
    graphql: () => {
      throw new Error("red caída");
    },
  });
  const r = await revisar(entorno(), ahora("2026-12-07T10:01:00Z"), f);
  assert.equal(r.accion, "error");
});

test("respuesta de GraphQL sin datos de cuenta es error, no cero", async () => {
  const f = falso({ graphql: json({ data: { viewer: { accounts: [] } }, errors: null }) });
  const r = await revisar(entorno(), ahora("2026-12-07T10:01:00Z"), f);
  assert.equal(r.accion, "error");
  assert.equal(f.borrados().length, 0);
});

test("sin grupos de uso (mes sin tráfico) cuenta cero", async () => {
  const f = falso({
    graphql: json({
      data: { viewer: { accounts: [{ callsTurnUsageAdaptiveGroups: [] }] } },
      errors: null,
    }),
  });
  const r = await revisar(entorno(), ahora("2026-12-07T10:02:00Z"), f);
  assert.deepEqual(r, { usado: 0, tope: 300 * GB, accion: "nada" });
});

test("el token va solo en Authorization y nunca en los cuerpos ni en el aviso", async () => {
  const f = falso({
    graphql: respuestaGraphql(300 * GB),
    borrado: json({ success: true, errors: [], messages: [], result: {} }),
  });
  await revisar(entorno(), ahora("2026-12-07T10:02:00Z"), f);

  for (const p of f.pedidos) {
    assert.ok(!String(p.cuerpo ?? "").includes(TOKEN), `token en el cuerpo de ${p.url}`);
    if (p.url.startsWith("https://api.cloudflare.com/")) {
      assert.equal(p.headers.Authorization, `Bearer ${TOKEN}`);
    } else {
      assert.ok(!JSON.stringify(p.headers).includes(TOKEN), "token en headers del aviso");
      assert.equal(p.headers.Authorization, undefined);
    }
  }
  // El tema de ntfy tampoco va en el texto del aviso ni en las llamadas a Cloudflare.
  for (const p of f.pedidos) {
    assert.ok(!String(p.cuerpo ?? "").includes(TEMA));
    if (!p.url.startsWith("https://ntfy.sh/")) assert.ok(!p.url.includes(TEMA));
  }
});

test("el aviso de error no revela el token ni el tema", async () => {
  const f = falso({
    graphql: json({ errors: [{ message: `mal ${TOKEN}` }] }, 400),
  });
  await revisar(entorno(), ahora("2026-12-07T10:01:00Z"), f);
  const aviso = f.de("ntfy.sh")[0];
  assert.ok(aviso);
  assert.ok(!aviso.cuerpo.includes(TOKEN));
  assert.ok(!aviso.cuerpo.includes(TEMA));
});

test("el filtro de fechas arranca el día 1 del mes en UTC", async () => {
  const f = falso({ graphql: respuestaGraphql(1 * GB) });
  await revisar(entorno(), ahora("2026-12-07T10:02:00Z"), f);
  const consulta = JSON.parse(f.de("/graphql")[0].cuerpo);
  assert.equal(consulta.variables.accountId, "cuenta123");
  assert.equal(consulta.variables.desde, "2026-12-01");
  assert.equal(consulta.variables.hasta, "2026-12-07");
  assert.match(consulta.query, /callsTurnUsageAdaptiveGroups/);
  assert.match(consulta.query, /date_geq: \$desde/);
  assert.match(consulta.query, /date_leq: \$hasta/);
  assert.match(consulta.query, /egressBytes/);
});

test("el mes se calcula en UTC aunque la hora local sea del mes anterior", async () => {
  const f = falso({ graphql: respuestaGraphql(0) });
  // 1/1 a las 00:10 UTC: ya es enero para Cloudflare.
  await revisar(entorno(), ahora("2027-01-01T00:10:00Z"), f);
  let v = JSON.parse(f.de("/graphql")[0].cuerpo).variables;
  assert.equal(v.desde, "2027-01-01");
  assert.equal(v.hasta, "2027-01-01");

  // 31/12 a las 23:55 UTC: sigue siendo diciembre.
  const g = falso({ graphql: respuestaGraphql(0) });
  await revisar(entorno(), ahora("2026-12-31T23:55:00Z"), g);
  v = JSON.parse(g.de("/graphql")[0].cuerpo).variables;
  assert.equal(v.desde, "2026-12-01");
  assert.equal(v.hasta, "2026-12-31");
});

test("configuración faltante es error sin tocar la clave", async () => {
  for (const extra of [{ CLAVE_TURN_ID: "" }, { CF_API_TOKEN: "" }, { CUENTA_ID: "" }]) {
    const f = falso({ graphql: respuestaGraphql(999 * GB) });
    const r = await revisar(entorno(extra), ahora("2026-12-07T10:01:00Z"), f);
    assert.equal(r.accion, "error", JSON.stringify(extra));
    assert.equal(f.borrados().length, 0);
  }
});

test("TOPE_GB inválido no desactiva el corte: usa 300 y avisa", async () => {
  const invalidos = ["abc", "0", "-5", "", "  ", "Infinity", "NaN", "1001", "300GB", undefined];
  for (const TOPE_GB of invalidos) {
    const f = falso({
      graphql: respuestaGraphql(350 * GB),
      borrado: json({ success: true, errors: [], messages: [], result: {} }),
    });
    const r = await revisar(entorno({ TOPE_GB }), ahora("2026-12-07T10:01:00Z"), f);
    assert.deepEqual(r, { usado: 350 * GB, tope: 300 * GB, accion: "cortada" }, String(TOPE_GB));
    assert.equal(f.borrados().length, 1);
    const avisos = f.de("ntfy.sh").map((p) => p.cuerpo).join("\n");
    assert.match(avisos, /TOPE_GB/, String(TOPE_GB));
  }
});

test("TOPE_GB inválido, bajo el tope por defecto: avisa solo en la primera corrida de la hora", async () => {
  const f1 = falso({ graphql: respuestaGraphql(10 * GB) });
  const r1 = await revisar(entorno({ TOPE_GB: "abc" }), ahora("2026-12-07T10:00:00Z"), f1);
  assert.equal(r1.accion, "nada");
  assert.equal(f1.de("ntfy.sh").length, 1);
  assert.match(f1.de("ntfy.sh")[0].cuerpo, /TOPE_GB/);

  const f2 = falso({ graphql: respuestaGraphql(10 * GB) });
  await revisar(entorno({ TOPE_GB: "abc" }), ahora("2026-12-07T10:05:00Z"), f2);
  assert.equal(f2.de("ntfy.sh").length, 0);
});

test("TOPE_GB bajo (0.001) es válido, para la prueba de punta a punta", async () => {
  const f = falso({
    graphql: respuestaGraphql(0.002 * GB),
    borrado: json({ success: true, errors: [], messages: [], result: {} }),
  });
  const r = await revisar(entorno({ TOPE_GB: "0.001" }), ahora("2026-12-07T10:01:00Z"), f);
  assert.equal(r.tope, 0.001 * GB);
  assert.equal(r.accion, "cortada");
});

test("un egressBytes null o que no es número es error, no cero", async () => {
  for (const sum of [{ egressBytes: null }, { egressBytes: "mucho" }, {}, null, { egressBytes: -1 }]) {
    const f = falso({
      graphql: json({
        data: { viewer: { accounts: [{ callsTurnUsageAdaptiveGroups: [{ sum }] }] } },
        errors: null,
      }),
    });
    const r = await revisar(entorno(), ahora("2026-12-07T10:03:00Z"), f);
    assert.equal(r.accion, "error", JSON.stringify(sum));
    assert.equal(f.de("ntfy.sh").length, 1);
  }
});

test("suma todos los grupos que devuelva Cloudflare, no solo el primero", async () => {
  const f = falso({
    graphql: json({
      data: {
        viewer: {
          accounts: [
            {
              callsTurnUsageAdaptiveGroups: [
                { sum: { egressBytes: 200 * GB } },
                { sum: { egressBytes: "150000000000" } },
              ],
            },
          ],
        },
      },
      errors: null,
    }),
    borrado: json({ success: true, errors: [], messages: [], result: {} }),
  });
  const r = await revisar(entorno(), ahora("2026-12-07T10:02:00Z"), f);
  assert.equal(r.usado, 350 * GB);
  assert.equal(r.accion, "cortada");
  const { query } = JSON.parse(f.de("/graphql")[0].cuerpo);
  assert.ok(Number(/limit:\s*(\d+)/.exec(query)[1]) >= 31);
});

test("un 404 con otras claves TURN en la cuenta es error: el id está desactualizado", async () => {
  const f = falso({
    graphql: respuestaGraphql(350 * GB),
    borrado: json({ success: false, errors: [{ code: 10404, message: "no existe" }] }, 404),
    lista: json({ success: true, errors: [], messages: [], result: [{ uid: "b".repeat(32) }] }),
  });
  const r = await revisar(entorno(), ahora("2026-12-07T10:03:00Z"), f);
  assert.equal(r.accion, "error");
  assert.equal(f.de("ntfy.sh").length, 1);
  assert.match(f.de("ntfy.sh")[0].cuerpo, /CLAVE_TURN_ID/);
});

test("un 404 y no poder listar las claves es error, no ya_cortada", async () => {
  for (const lista of [
    json({ success: false, errors: [{ code: 10000, message: "x" }] }, 403),
    json({ success: true, result: "raro" }),
  ]) {
    const f = falso({
      graphql: respuestaGraphql(350 * GB),
      borrado: json({ success: false, errors: [{ code: 10404, message: "no existe" }] }, 404),
      lista,
    });
    const r = await revisar(entorno(), ahora("2026-12-07T10:03:00Z"), f);
    assert.equal(r.accion, "error");
  }
});

test("sin NTFY_TEMA corta igual y no falla", async () => {
  const f = falso({
    graphql: respuestaGraphql(300 * GB),
    borrado: json({ success: true, errors: [], messages: [], result: {} }),
  });
  const r = await revisar(entorno({ NTFY_TEMA: "" }), ahora("2026-12-07T10:02:00Z"), f);
  assert.equal(r.accion, "cortada");
  assert.equal(f.de("ntfy.sh").length, 0);
});

test("si el aviso falla, la acción sigue siendo cortada", async () => {
  const f = falso({
    graphql: respuestaGraphql(300 * GB),
    borrado: json({ success: true, errors: [], messages: [], result: {} }),
    aviso: new Response("no", { status: 500 }),
  });
  const r = await revisar(entorno(), ahora("2026-12-07T10:02:00Z"), f);
  assert.equal(r.accion, "cortada");
});

test("scheduled corre revisar con waitUntil", async () => {
  const llamadas = [];
  const original = globalThis.fetch;
  globalThis.fetch = falso({ graphql: respuestaGraphql(1 * GB) });
  try {
    const ctx = { waitUntil: (p) => llamadas.push(p) };
    vigilante.scheduled({ scheduledTime: Date.parse("2026-12-07T10:00:00Z") }, entorno(), ctx);
    assert.equal(llamadas.length, 1);
    const r = await llamadas[0];
    assert.equal(r.accion, "nada");
  } finally {
    globalThis.fetch = original;
  }
});

test("los encabezados de todos los avisos son ASCII (un Worker puede rechazar o romper los que no)", async () => {
  const casos = [
    // corte
    [entorno(), falso({ graphql: respuestaGraphql(350 * GB), borrado: json({ success: true, result: {} }) })],
    // configuración mala (TOPE_GB roto)
    [entorno({ TOPE_GB: "abc" }), falso({ graphql: respuestaGraphql(1 * GB) })],
    // problemas al consultar
    [entorno(), falso({ graphql: json({}, 500) })],
  ];
  for (const [env, f] of casos) {
    await revisar(env, ahora("2026-12-07T10:00:00Z"), f);
    const avisos = f.de("ntfy.sh");
    assert.ok(avisos.length > 0);
    for (const aviso of avisos) {
      for (const [nombre, valor] of Object.entries(aviso.headers)) {
        assert.match(String(valor), /^[\x20-\x7e]*$/, `${nombre}: ${valor}`);
      }
    }
  }
});
