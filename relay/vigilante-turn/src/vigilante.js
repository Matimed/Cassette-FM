// Vigilante del TURN de Cloudflare para Cassette FM.
//
// Corre cada 5 minutos (cron). Suma los bytes que el TURN de toda la cuenta
// mandó en el mes en curso (UTC). Si llega a TOPE_GB, borra la clave TURN (no se generan
// más credenciales; las ya dadas valen hasta vencer, como mucho 1 h) y avisa por ntfy.sh.
//
// Sin estado: no guarda nada entre corridas. Por eso avisa solo cuando el
// borrado tiene éxito (una vez), y los errores, como mucho una vez por hora.

const API = "https://api.cloudflare.com/client/v4";
const NTFY = "https://ntfy.sh";
// Cloudflare cuenta en GB decimales (1 GB = 10^9 bytes).
const BYTES_POR_GB = 1e9;
// Si TOPE_GB está mal escrito, el vigilante no se apaga: usa este valor y avisa.
const TOPE_POR_DEFECTO_GB = 300;
// Más que lo que Cloudflare regala por mes (1.000 GB) ya no protege nada.
const TOPE_MAXIMO_GB = 1000;

const CONSULTA = `
query usoTurnDelMes($accountId: String!, $desde: Date!, $hasta: Date!) {
  viewer {
    accounts(filter: { accountTag: $accountId }) {
      callsTurnUsageAdaptiveGroups(
        limit: 100
        filter: { date_geq: $desde, date_leq: $hasta }
      ) {
        sum {
          egressBytes
        }
      }
    }
  }
}`;

// Las fechas del filtro son de día (Date) y en UTC: del 1 del mes a hoy.
export function rangoDelMes(ahora) {
  const dia = ahora.toISOString().slice(0, 10);
  return { desde: `${dia.slice(0, 8)}01`, hasta: dia };
}

function gb(bytes) {
  return (bytes / BYTES_POR_GB).toFixed(1);
}

function cabecerasCloudflare(env) {
  return {
    Authorization: `Bearer ${env.CF_API_TOKEN}`,
    "Content-Type": "application/json",
  };
}

async function leerJson(respuesta) {
  try {
    return await respuesta.json();
  } catch {
    return null;
  }
}

// Solo códigos numéricos: nunca el texto de Cloudflare, para no filtrar nada.
function codigosDeError(cuerpo) {
  const errores = Array.isArray(cuerpo?.errors) ? cuerpo.errors : [];
  const codigos = errores
    .map((e) => e?.code ?? e?.extensions?.code)
    .filter((c) => typeof c === "number" || typeof c === "string")
    .map((c) => String(c).replace(/[^\w.-]/g, "").slice(0, 40));
  return codigos.length ? ` (códigos: ${codigos.join(", ")})` : "";
}

async function consultarUso(env, ahora, fetch) {
  const { desde, hasta } = rangoDelMes(ahora);
  const respuesta = await fetch(`${API}/graphql`, {
    method: "POST",
    headers: cabecerasCloudflare(env),
    body: JSON.stringify({
      query: CONSULTA,
      variables: { accountId: env.CUENTA_ID, desde, hasta },
    }),
  });
  const cuerpo = await leerJson(respuesta);
  if (!respuesta.ok) {
    throw new Error(`GraphQL contestó ${respuesta.status}${codigosDeError(cuerpo)}`);
  }
  if (Array.isArray(cuerpo?.errors) && cuerpo.errors.length > 0) {
    throw new Error(`GraphQL devolvió errores${codigosDeError(cuerpo)}`);
  }
  const cuentas = cuerpo?.data?.viewer?.accounts;
  if (!Array.isArray(cuentas) || cuentas.length === 0) {
    // Sin datos de la cuenta no es «cero uso»: es que algo no anda.
    throw new Error("GraphQL no devolvió datos de la cuenta (¿CUENTA_ID o permisos?)");
  }
  const grupos = cuentas[0]?.callsTurnUsageAdaptiveGroups;
  if (!Array.isArray(grupos)) {
    throw new Error("GraphQL no devolvió callsTurnUsageAdaptiveGroups");
  }
  // Un mes sin tráfico es [] (cero). Pero un grupo cuyo valor no es un número
  // no es «cero»: es una respuesta rara, y nunca la leemos como si no hubiera uso.
  let total = 0;
  for (const grupo of grupos) {
    const crudo = grupo?.sum?.egressBytes;
    const bytes = typeof crudo === "string" && crudo.trim() !== "" ? Number(crudo) : crudo;
    if (typeof bytes !== "number" || !Number.isFinite(bytes) || bytes < 0) {
      throw new Error("GraphQL devolvió un uso que no es un número");
    }
    total += bytes;
  }
  return total;
}

// Para distinguir «ya la cortamos» de «el id está mal»: si la cuenta todavía tiene
// claves TURN, un 404 no puede darse por «ya cortada».
async function hayClavesTurn(env, fetch) {
  const respuesta = await fetch(`${API}/accounts/${encodeURIComponent(env.CUENTA_ID)}/calls/turn_keys`, {
    headers: cabecerasCloudflare(env),
  });
  const cuerpo = await leerJson(respuesta);
  if (!respuesta.ok || cuerpo?.success === false || !Array.isArray(cuerpo?.result)) {
    throw new Error(
      `la clave no existe (404) y no se pudo listar las claves TURN (${respuesta.status}${codigosDeError(cuerpo)})`,
    );
  }
  return cuerpo.result.length > 0;
}

async function borrarClave(env, fetch) {
  const respuesta = await fetch(
    `${API}/accounts/${encodeURIComponent(env.CUENTA_ID)}/calls/turn_keys/${encodeURIComponent(env.CLAVE_TURN_ID)}`,
    { method: "DELETE", headers: cabecerasCloudflare(env) },
  );
  if (respuesta.status === 404) {
    if (await hayClavesTurn(env, fetch)) {
      throw new Error(
        "CLAVE_TURN_ID no existe pero la cuenta tiene otras claves TURN: ¿el id quedó desactualizado? " +
          "Si es así, la clave en uso no se está vigilando",
      );
    }
    return "ya_cortada";
  }
  const cuerpo = await leerJson(respuesta);
  if (!respuesta.ok || cuerpo?.success === false) {
    throw new Error(`DELETE contestó ${respuesta.status}${codigosDeError(cuerpo)}`);
  }
  return "cortada";
}

// El aviso nunca rompe la revisión: si ntfy falla, se registra y se sigue.
async function avisar(env, fetch, titulo, texto) {
  if (!env.NTFY_TEMA) {
    console.warn("vigilante-turn: falta NTFY_TEMA, no se puede avisar");
    return;
  }
  try {
    const respuesta = await fetch(`${NTFY}/${encodeURIComponent(env.NTFY_TEMA)}`, {
      method: "POST",
      // Los encabezados van en ASCII; lo que lleva tildes va en el cuerpo.
      headers: { Title: titulo, Priority: "high", Tags: "warning" },
      body: texto,
      // Un ntfy colgado no debe trabar la corrida.
      signal: AbortSignal.timeout(10_000),
    });
    if (!respuesta.ok) console.warn(`vigilante-turn: ntfy contestó ${respuesta.status}`);
  } catch {
    console.warn("vigilante-turn: no se pudo avisar por ntfy");
  }
}

// Nunca devuelve «sin tope»: un TOPE_GB roto cae al valor por defecto y se avisa.
function leerTope(env) {
  const texto = String(env.TOPE_GB ?? "").trim();
  const gbs = texto === "" ? NaN : Number(texto);
  if (Number.isFinite(gbs) && gbs > 0 && gbs <= TOPE_MAXIMO_GB) {
    return { tope: gbs * BYTES_POR_GB, problema: null };
  }
  return {
    tope: TOPE_POR_DEFECTO_GB * BYTES_POR_GB,
    problema: `TOPE_GB inválido (debe ser un número entre 0 y ${TOPE_MAXIMO_GB}): se usa ${TOPE_POR_DEFECTO_GB} GB`,
  };
}

// Sin estado, para no avisar cada 5 minutos: solo en la primera corrida de la hora.
async function avisarSiToca(env, fetch, ahora, titulo, texto) {
  if (ahora.getUTCMinutes() < 5) await avisar(env, fetch, titulo, texto);
}

function exigirConfiguracion(env) {
  for (const nombre of ["CUENTA_ID", "CLAVE_TURN_ID", "CF_API_TOKEN"]) {
    if (!env[nombre]) throw new Error(`falta ${nombre}`);
  }
}

export async function revisar(env, ahora, fetch) {
  const resultado = await revisarUso(env, ahora, fetch);
  // El aviso de configuración va al final: nada puede demorar el corte.
  if (resultado.problemaConfig) {
    console.error(`vigilante-turn: ${resultado.problemaConfig}`);
    await avisarSiToca(env, fetch, ahora, "Vigilante TURN: configuracion mala", resultado.problemaConfig);
  }
  const { problemaConfig, ...publico } = resultado;
  return publico;
}

async function revisarUso(env, ahora, fetch) {
  let tope = 0;
  let usado = 0;
  let problemaConfig = null;
  try {
    exigirConfiguracion(env);
    ({ tope, problema: problemaConfig } = leerTope(env));
    usado = await consultarUso(env, ahora, fetch);

    if (usado < tope) return { usado, tope, accion: "nada", problemaConfig };

    const accion = await borrarClave(env, fetch);
    if (accion === "cortada") {
      await avisar(
        env,
        fetch,
        "TURN de Cassette FM cortado",
        `Se borró la clave TURN de Cloudflare: el consumo del mes llegó a ${gb(usado)} GB ` +
          `(tope ${gb(tope)} GB). El audio directo por WebRTC cae al stream. ` +
          "Para volver a habilitarlo, creá una clave nueva y cargala en Render " +
          "(ver relay/vigilante-turn/README.md).",
      );
    }
    return { usado, tope, accion, problemaConfig };
  } catch (error) {
    // error.message solo trae códigos y estados armados arriba, sin secretos.
    console.error(`vigilante-turn: ${error.message}`);
    await avisarSiToca(
      env,
      fetch,
      ahora,
      "Vigilante TURN con problemas",
      `El vigilante del TURN no pudo revisar o cortar el consumo: ${error.message}. ` +
        "Mientras no ande, el tope de Cloudflare no está protegido por esta capa.",
    );
    return { usado, tope, accion: "error", problemaConfig };
  }
}

export default {
  scheduled(evento, env, ctx) {
    const ahora = new Date(evento?.scheduledTime ?? Date.now());
    const tarea = revisar(env, ahora, (...args) => fetch(...args)).then((resultado) => {
      console.log(
        `vigilante-turn: ${gb(resultado.usado)} GB de ${gb(resultado.tope)} GB, acción ${resultado.accion}`,
      );
      return resultado;
    });
    ctx.waitUntil(tarea);
    return tarea;
  },
};
