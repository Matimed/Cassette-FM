// Vigilante del TURN de Cloudflare para Cassette FM.
//
// Corre cada 5 minutos (cron). Suma los bytes que el TURN de toda la cuenta
// mandó en el mes en curso (UTC). Si llega a TOPE_GB, borra la clave TURN, que
// corta el tráfico y la facturación al instante, y avisa por ntfy.sh.
//
// Sin estado: no guarda nada entre corridas. Por eso avisa solo cuando el
// borrado tiene éxito (una vez), y los errores, como mucho una vez por hora.

const API = "https://api.cloudflare.com/client/v4";
const NTFY = "https://ntfy.sh";
// Cloudflare cuenta en GB decimales (1 GB = 10^9 bytes).
const BYTES_POR_GB = 1e9;

const CONSULTA = `
query usoTurnDelMes($accountId: String!, $desde: Date!, $hasta: Date!) {
  viewer {
    accounts(filter: { accountTag: $accountId }) {
      callsTurnUsageAdaptiveGroups(
        limit: 1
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
  return grupos.reduce((total, g) => total + (Number(g?.sum?.egressBytes) || 0), 0);
}

async function borrarClave(env, fetch) {
  const respuesta = await fetch(
    `${API}/accounts/${encodeURIComponent(env.CUENTA_ID)}/calls/turn_keys/${encodeURIComponent(env.CLAVE_TURN_ID)}`,
    { method: "DELETE", headers: cabecerasCloudflare(env) },
  );
  if (respuesta.status === 404) return "ya_cortada";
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
    });
    if (!respuesta.ok) console.warn(`vigilante-turn: ntfy contestó ${respuesta.status}`);
  } catch {
    console.warn("vigilante-turn: no se pudo avisar por ntfy");
  }
}

function leerTope(env) {
  const gbs = Number(env.TOPE_GB);
  if (!Number.isFinite(gbs) || gbs <= 0) throw new Error("TOPE_GB inválido");
  return gbs * BYTES_POR_GB;
}

function exigirConfiguracion(env) {
  for (const nombre of ["CUENTA_ID", "CLAVE_TURN_ID", "CF_API_TOKEN"]) {
    if (!env[nombre]) throw new Error(`falta ${nombre}`);
  }
}

export async function revisar(env, ahora, fetch) {
  let tope = 0;
  let usado = 0;
  try {
    exigirConfiguracion(env);
    tope = leerTope(env);
    usado = await consultarUso(env, ahora, fetch);

    if (usado < tope) return { usado, tope, accion: "nada" };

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
    return { usado, tope, accion };
  } catch (error) {
    // error.message solo trae códigos y estados armados arriba, sin secretos.
    console.error(`vigilante-turn: ${error.message}`);
    // Sin estado, para no avisar cada 5 minutos: solo en la primera corrida de la hora.
    if (ahora.getUTCMinutes() < 5) {
      await avisar(
        env,
        fetch,
        "Vigilante TURN con problemas",
        `El vigilante del TURN no pudo revisar o cortar el consumo: ${error.message}. ` +
          "Mientras no ande, el tope de Cloudflare no está protegido por esta capa.",
      );
    }
    return { usado, tope, accion: "error" };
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
