// La lógica del dial social, sin DOM: qué se muestra y cuándo. `index.html` la importa como módulo y los
// tests de `web/tests/` la prueban con `node --test`.

const RESERVADOS = new Set(["api", "casa", "admin", "web", "entrar", "asociar", "salud"]);
const USUARIO = /^[a-z0-9](?:[a-z0-9-]{1,30}[a-z0-9])$/;
const GB = 1_000_000_000;
const AVISO_VIEJO = 30;     // segundos: la primera consulta de la página no muestra lo que pasó antes de abrirla

/** `/juan` → "juan"; lo que no es una cadena (`/`, `/juan/` que el sitio no sirve, rutas del sitio, nombres inválidos) → null. */
export function cadenaDeRuta(pathname) {
  const m = /^\/([^/]+)$/.exec(pathname || "");
  return m && USUARIO.test(m[1]) && !RESERVADOS.has(m[1]) ? m[1] : null;
}

/** Quién escucha qué ahora, ordenado por nombre; sin la propia cuenta (la API ya no la manda, por si acaso). */
export function filasAhora(presencia, cadenas, propio) {
  const nombres = new Map(((cadenas && cadenas.cadenas) || []).map((c) => [c.usuario, c.nombre]));
  return ((presencia && presencia.escuchando) || [])
    .filter((e) => e.usuario !== propio)
    .map((e) => ({
      usuario: e.usuario, nombre: e.nombre, emisora: e.sintonia.emisora,
      cadena: nombres.get(e.sintonia.usuario) || e.sintonia.usuario, duenoUsuario: e.sintonia.usuario,
      deMiCadena: e.sintonia.usuario === propio,
    }))
    .sort((a, b) => a.nombre.localeCompare(b.nombre, "es"));
}

export const rotuloCadena = (fila) => (fila.deMiCadena ? "(tu cadena)" : "(cadena de " + fila.cadena + ")");

const cadenaDe = (cadenas, usuario) => ((cadenas && cadenas.cadenas) || []).find((c) => c.usuario === usuario) || null;

/** Las emisoras del dial: las de la cadena de lo que suena. La propia viene de la PC (con las de carpetas), la ajena del sitio. */
export function emisorasDelDial(estado, cadenas, propio) {
  const radio = (estado && estado.receptor && estado.receptor.radio) || null;
  const usuario = (radio && radio.usuario) || propio;
  if (usuario !== propio) {
    const c = cadenaDe(cadenas, usuario);
    return { usuario, emisoras: c ? c.emisoras.map((e) => ({ nombre: e.nombre, icono: e.icono || null, tipo: e.tipo || "mp3" })) : [] };
  }
  const mia = cadenaDe(cadenas, propio);
  const deMia = new Map((mia ? mia.emisoras : []).map((e) => [e.nombre, e]));
  return { usuario, emisoras: ((radio && radio.estaciones) || []).map((n) => {
    const e = deMia.get(n);
    return { nombre: n, icono: (e && e.icono) || null, tipo: (e && e.tipo) || "mp3" };
  }) };
}

export const SOLO_PREMIUM = "Solo disponible con una cuenta de Spotify Premium";     // el mismo texto que la PC, el applet y los diales

/** Si la PC elegida puede sintonizar la emisora. Una emisora que trae `disponible` (la PC) manda; el sitio no sabe qué PC
 * escucha: ahí se calcula con el `spotify` del receptor (`radio`). Lo que falta cuenta como disponible (PC o sitio viejos). */
export const disponible = (emisora, radio) =>
  emisora.disponible !== undefined ? emisora.disponible !== false
    : !(emisora.tipo === "spotify" && !!radio && radio.spotify === false);

/** La emisora es la que suena si coincide la cadena y el nombre (el "Rock" tuyo y el de Juan son distintos). */
export const esLaQueSuena = (radio, usuario, emisora, propio) =>
  !!radio && (radio.usuario || propio) === usuario && radio.estacion === emisora;

export function puedeSintonizar(estado) {
  return estado && estado.receptor && estado.receptor.en_linea
    ? { ok: true, motivo: null }
    : { ok: false, motivo: "tu PC no está conectada" };
}

export const textoOyentes = (oyentes) => (oyentes && oyentes.length ? "🎧 " + oyentes.map((o) => o.nombre).join(", ") : "—");

const coma = (n, decimales) => n.toFixed(decimales).replace(".", ",");

export function textoTrafico(trafico) {
  if (!trafico) return { texto: "", nivel: "ok" };
  if (trafico.cortado) return { texto: "Se terminó el audio de este mes: la radio sigue sonando en tu PC", nivel: "cortado" };
  const limite = trafico.limite / GB;
  const pct = trafico.limite > 0 ? Math.round((trafico.usado / trafico.limite) * 100) : 0;
  return {
    texto: `Audio del mes: ${coma(trafico.usado / GB, 1)} de ${coma(limite, Number.isInteger(limite) ? 0 : 1)} GB (${pct} %)`,
    nivel: trafico.aviso ? "aviso" : "ok",
  };
}

export const FUERA_DEL_AIRE = "fuera del aire";      // el mismo texto que el applet, el dial y la terminal

/** Lo que va en lugar del tema de la tarjeta del receptor: la emisora de otra cadena sin audio está fuera del aire. */
export const textoPista = (radio) => (radio && radio.fuera_del_aire ? FUERA_DEL_AIRE : (radio && radio.pista) || "");

const RUBROS_PIEZAS = { clase_a: "subidas", clase_b: "lecturas", clase_c: "listados", salida: "bajada" };
const AVISO_PIEZAS = 80;    // % de un tope a partir del cual se avisa (el sitio corta las firmas en el mismo punto)

/** El uso de las piezas (lo que el sitio firma del almacenamiento de las emisoras de carpetas): el rubro más usado de
 * los topes del día y del mes, en ámbar desde el 80 % y en rojo si el sitio dejó de firmar. */
export function textoPiezas(piezas) {
  if (!piezas) return { texto: "", nivel: "ok" };
  if (piezas.cortado) return { texto: "Piezas en pausa: " + piezas.cortado, nivel: "cortado" };
  let mejor = null;
  for (const [periodo, etiqueta] of [["dia", "Piezas de hoy"], ["mes", "Piezas del mes"]]) {
    const limites = (piezas.limites && piezas.limites[periodo]) || {}, uso = (piezas[periodo]) || {};
    for (const [rubro, limite] of Object.entries(limites)) {
      if (!(limite > 0)) continue;
      const pct = Math.floor(((uso[rubro] || 0) * 100) / limite);
      if (!mejor || pct > mejor.pct) mejor = { pct, rubro, etiqueta };
    }
  }
  if (!mejor) return { texto: "", nivel: "ok" };
  return { texto: `${mejor.etiqueta}: ${RUBROS_PIEZAS[mejor.rubro]} ${mejor.pct} % del tope`, nivel: mejor.pct >= AVISO_PIEZAS ? "aviso" : "ok" };
}

/** El aviso de por qué no suena una emisora se muestra una sola vez (por PC e id); lo viejo no, en la primera consulta. */
export function avisoNuevo(aviso, ultimoMostrado, pc) {
  if (!aviso) return { texto: null, clave: null };
  const clave = pc + ":" + aviso.id;
  const viejo = !ultimoMostrado && aviso.hace > AVISO_VIEJO;
  return { texto: clave !== ultimoMostrado && !viejo ? aviso.emisora + ": " + aviso.texto : null, clave };
}

export function conPc(ruta, pc) {
  return pc === null || pc === undefined ? ruta : ruta + (ruta.includes("?") ? "&" : "?") + "pc=" + encodeURIComponent(pc);
}

/** El vigía del audio: `mirar(tiempo, ahora, activo)` da true si, escuchando (`activo`), el `currentTime` del audio no
 * cambió en `umbral` ms. Pasa cuando el teléfono cambia de red (wifi a datos): la conexión vieja queda colgada sin dar
 * `error` ni `ended`, y el audio espera para siempre. Después de avisar vuelve a contar, así se reintenta mientras no
 * vuelva. `reiniciar(ahora)`: se reconectó por otro lado (empieza a contar de nuevo). */
export function crearVigia(umbral) {
  let ultimo = null, desde = 0;
  return {
    mirar(tiempo, ahora, activo) {
      if (!activo || tiempo !== ultimo) { ultimo = activo ? tiempo : null; desde = ahora; return false; }
      if (ahora - desde < umbral) return false;
      desde = ahora;
      return true;
    },
    reiniciar(ahora) { ultimo = null; desde = ahora; },
  };
}

/* ---------- crear una emisora desde la web ---------- */
// Lo mismo que valida el sitio y, otra vez, la PC (que es la que decide): acá solo se evita mandar lo que seguro se
// rechaza. Lo que viene de la PC (nombres de carpetas, alias de voces) se pinta siempre con textContent / option.text.
const NOMBRE_MAX = 60;
const NOMBRE_OK = /^[\p{L}\p{M}\p{Nd} .,'’\-_()!?+:¡¿]+$/u;
const PLAYLIST = /^(?:https?:\/\/open\.spotify\.com\/(?:intl-[a-z-]+\/)?playlist\/|spotify:playlist:)?([A-Za-z0-9]{22})(?:[?#].*)?$/;

// Los Default_Ignorable_Code_Point de Unicode (la misma lista que la PC): no se ven y sirven para nombres «iguales» o vacíos.
const IGNORABLES = /[\u00AD\u034F\u061C\u115F\u1160\u17B4\u17B5\u180B-\u180F\u200B-\u200F\u202A-\u202E\u2060-\u206F\u3164\uFE00-\uFE0F\uFEFF\uFFA0\uFFF0-\uFFF8\u{1BCA0}-\u{1BCA3}\u{1D173}-\u{1D17A}\u{E0000}-\u{E0FFF}]/u;
const MARCAS_SEGUIDAS = /\p{M}{3}/u;

/** El nombre normalizado (NFKC, sin espacios alrededor) o null: de 1 a 60 letras, números, espacios y `. , ' - _ ( ) ! ? + :`,
 * sin empezar con punto ni guion, con alguna letra o número, sin invisibles de Unicode y con no más de dos marcas
 * combinantes seguidas. La misma regla que la PC. */
export function nombreValido(texto) {
  if (typeof texto !== "string") return null;
  const normal = texto.normalize("NFKC");
  if (IGNORABLES.test(normal)) return null;          // antes de recortar: `trim` se come U+FEFF
  const nombre = normal.trim();
  const largo = [...nombre].length;
  if (largo < 1 || largo > NOMBRE_MAX || nombre[0] === "." || nombre[0] === "-") return null;
  if (MARCAS_SEGUIDAS.test(nombre)) return null;
  return NOMBRE_OK.test(nombre) && /[\p{L}\p{Nd}]/u.test(nombre) ? nombre : null;
}

/** El id (22 caracteres) de lo que pegó la persona: el link de la playlist, su URI o el id solo; null si no es ninguno. */
export function idDePlaylist(texto) {
  if (typeof texto !== "string" || texto.length > 300) return null;
  const m = PLAYLIST.exec(texto.trim());
  return m ? m[1] : null;
}

const baseDe = (idioma) => String(idioma).split("-")[0];

/** Las voces que hablan ese idioma (`""`: todas); `en-gb` cuenta como inglés. */
export const vocesDeIdioma = (voces, idioma) =>
  (voces || []).filter((v) => !idioma || baseDe(v.idioma) === idioma);

/** El cuerpo del `POST /api/emisoras` a partir de lo que tiene el formulario, o el error para mostrar. Con `voz` o `idioma`
 * vacíos no se mandan (la PC elige al azar). */
export function cuerpoNuevaEmisora({ nombre, origen, link, carpeta, voz, idioma }) {
  const limpio = nombreValido(nombre);
  if (limpio === null) return { ok: false, error: "El nombre va de 1 a 60 letras, números y espacios (y . , ' - _ ( ) ! ? + :), sin empezar con punto ni guion" };
  const cuerpo = { nombre: limpio };
  if (origen === "spotify") {
    const id = idDePlaylist(link);
    if (id === null) return { ok: false, error: "Pegá el link de una playlist de Spotify" };
    cuerpo.spotify = id;
  } else if (origen === "carpeta") {
    if (typeof carpeta !== "string" || !/^[0-9a-f]{16}$/.test(carpeta)) return { ok: false, error: "Elegí una carpeta" };
    cuerpo.carpeta = carpeta;
  } else return { ok: false, error: "Elegí de dónde sale la música" };
  if (idioma) cuerpo.idioma = idioma;
  if (voz) cuerpo.voz = voz;
  return { ok: true, cuerpo };
}

/** Si la cuenta tiene una PC que publica (la que crea las emisoras): el menú «Nueva emisora…» aparece solo entonces. */
export const hayPublicadora = (estado) => !!estado && (estado.receptores || []).some((r) => r.publica === true);

export const textoCreando = (nombre) => "Creando " + nombre + "…";
