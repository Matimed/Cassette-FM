// Lógica pura del applet de cassette-fm: sin dependencias de Cinnamon, así se prueba con Node.
// En Cinnamon se usa como `AppletDir.logic.<función>`; en Node, con require().

// Lo que se ve en lugar de la pista cuando la emisora es de otra cadena y no tiene audio (el mismo texto en el dial, la
// terminal y la web).
const FUERA_DEL_AIRE = "fuera del aire";

// Lo que se avisa al querer sintonizar una emisora de Spotify en una PC que no puede tocarla (sin Premium): el mismo
// texto que la radio, la terminal, el dial de logos y la web.
const SOLO_PREMIUM = "Solo disponible con una cuenta de Spotify Premium";

// ¿Se puede sintonizar la emisora? La radio dice `disponible: false` solo en las que esta PC no puede tocar; en una
// radio vieja el campo no está y vale como disponible.
function disponible(emisora) {
    return !emisora || emisora.disponible !== false;
}

// ¿Está disponible la emisora `nombre` de la cadena? Una que no está en la cadena (o null) cuenta como disponible.
function emisoraDisponible(cadena, nombre) {
    const e = ((cadena && cadena.emisoras) || []).find((x) => x.nombre === nombre);
    return disponible(e);
}

function etiqueta(estado, mostrarEstacion) {
    if (!estado || !estado.encendida || !mostrarEstacion) return "";
    return estado.estacion || "";
}

function tooltip(estado) {
    if (!estado) return "cassette-fm no responde";
    let lineas;
    if (!estado.encendida) {
        lineas = ["Apagada · volumen " + estado.volumen];
    } else {
        lineas = [estado.estacion];
        if (estado.fuera_del_aire) lineas.push(FUERA_DEL_AIRE);
        else if (estado.pista) lineas.push(estado.pista);
        lineas.push("Volumen " + estado.volumen);
    }
    if (estado.aviso) lineas.push(estado.aviso);     // modo remoto: por qué no hay radio o no se oye
    return lineas.join("\n");
}

function accionDeRueda(direccion) {
    if (direccion === "up") return "siguiente";
    if (direccion === "down") return "anterior";
    return null;
}

// Devuelve ahoraMs => bool: true si pasaron esperaMs desde la última vez que devolvió true.
function crearLimitador(esperaMs) {
    let ultimo = -Infinity;
    return function (ahoraMs) {
        if (ahoraMs - ultimo < esperaMs) return false;
        ultimo = ahoraMs;
        return true;
    };
}

function _bytesUtf8(texto) {
    return unescape(encodeURIComponent(texto)).length;
}

const TIMEOUT_MS = 3000;
// Sintonizar una emisora ajena va al sitio y vuelve con el catálogo: tarda más que los demás pedidos.
const TIMEOUT_SINTONIZAR_MS = 20000;

function timeoutDe(ruta) {
    return ruta === "/api/sintonizar" ? TIMEOUT_SINTONIZAR_MS : TIMEOUT_MS;
}

function pedidoHttp(metodo, ruta, cuerpo, host, token) {
    let cabeceras = metodo + " " + ruta + " HTTP/1.0\r\nHost: " + (host || "127.0.0.1") + "\r\n";
    if (token) cabeceras += "Authorization: Bearer " + token + "\r\n";
    let json = "";
    if (cuerpo !== undefined) {
        json = JSON.stringify(cuerpo);
        cabeceras += "Content-Type: application/json\r\nContent-Length: " + _bytesUtf8(json) + "\r\n";
    }
    return cabeceras + "\r\n" + json;
}

// {codigo, datos}; cualquier cosa que no sea una respuesta HTTP con cuerpo JSON válido => {0, null}.
function parsearRespuesta(texto) {
    const caido = { codigo: 0, datos: null };
    if (typeof texto !== "string") return caido;
    const corte = texto.indexOf("\r\n\r\n");
    if (corte < 0) return caido;
    const estado = /^HTTP\/\d\.\d (\d{3})/.exec(texto);
    if (!estado) return caido;
    try {
        return { codigo: parseInt(estado[1], 10), datos: JSON.parse(texto.slice(corte + 4)) };
    } catch (e) {
        return caido;
    }
}

// --- Modal de emisora nueva: corre `cassette voces --json` y `cassette nueva …` ---

// La salida de `cassette voces --json`: [{alias, voz, idioma, emisoras}]; cualquier otra cosa => null.
function parsearVoces(texto) {
    if (typeof texto !== "string") return null;
    let voces;
    try {
        voces = JSON.parse(texto);
    } catch (e) {
        return null;
    }
    if (!Array.isArray(voces)) return null;
    const valida = (v) => v !== null && typeof v === "object" && typeof v.alias === "string"
        && typeof v.idioma === "string" && Array.isArray(v.emisoras);
    return voces.every(valida) ? voces : null;
}

// "es" o "en" ("en-gb" habla inglés); "" si no es ninguno.
function idiomaBase(idioma) {
    const base = typeof idioma === "string" ? idioma.split("-")[0] : "";
    return base === "es" || base === "en" ? base : "";
}

function vocesDelIdioma(voces, idioma) {
    if (idioma === "") return voces;
    return voces.filter((v) => idiomaBase(v.idioma) === idioma);
}

function etiquetaDeVoz(voz) {
    if (!voz) return "Al azar";
    return voz.emisoras.length ? voz.alias + " · " + voz.emisoras.join(", ") : voz.alias;
}

// La selección del modal es {idioma: "" | "es" | "en", voz: una de las voces o null (al azar)}.
function elegirVoz(seleccion, voz) {
    const idioma = seleccion.idioma === "" && voz ? idiomaBase(voz.idioma) : seleccion.idioma;
    return { idioma: idioma, voz: voz };
}

function elegirIdioma(seleccion, idioma) {
    const habla = !seleccion.voz || idioma === "" || idiomaBase(seleccion.voz.idioma) === idioma;
    return { idioma: idioma, voz: habla ? seleccion.voz : null };
}

function faltante(nombre, origen) {
    if (!nombre.trim()) return "Falta el nombre";
    if (!origen.trim()) return "Falta la playlist o la carpeta";
    return null;
}

// Los argumentos de `cassette nueva`, uno por elemento: el proceso se lanza sin shell. Las opciones van antes de
// "--" para que un nombre que empieza con "-" no se tome como opción. El origen es el link de una playlist de
// Spotify o la ruta de una carpeta con música: `cassette nueva` distingue cuál es.
function argumentosNueva(nombre, origen, seleccion, icono, peticiones = true) {
    const args = ["nueva"];
    if (seleccion.voz) args.push("--voz", seleccion.voz.alias);
    if (seleccion.idioma !== "") args.push("--idioma", seleccion.idioma);
    if (icono) args.push("--icono=" + icono);
    if (!peticiones) args.push("--sin-peticiones");
    return args.concat(["--", nombre, origen]);
}

// "Carpeta…" del origen: zenity elige la carpeta con la música de la emisora (su ruta sale por `rutaElegida`).
function argumentosCarpeta() {
    return ["--file-selection", "--directory", "--title=Carpeta de la emisora"];
}

// "Examinar…" del logo: zenity elige la imagen (el filtro distingue mayúsculas).
function argumentosExaminar() {
    return ["--file-selection", "--title=Logo de la emisora",
            "--file-filter=Imágenes | *.png *.jpg *.jpeg *.svg *.PNG *.JPG *.JPEG *.SVG"];
}

// La ruta que eligió zenity, o null si se canceló (sale con 1) o no dijo nada.
function rutaElegida(codigo, stdout) {
    if (codigo !== 0) return null;
    const ruta = (stdout || "").replace(/\n+$/, "");
    return ruta.trim() ? ruta : null;
}

function mensajeDeError(codigo, stdout, stderr) {
    const error = (stderr || "").trim();
    if (error) return error;
    const lineas = (stdout || "").split("\n").map((l) => l.trim()).filter((l) => l);
    if (lineas.length) return lineas[lineas.length - 1];
    return "cassette nueva terminó con error (código " + codigo + ")";
}

// --- Reordenar emisoras: "Reordenar emisoras…" corre `cassette mover` con ▲ y ▼ ---

// Las emisoras propias (las de esta PC), en el orden de la radio.
function emisorasPropias(estado) {
    return estado && Array.isArray(estado.estaciones) ? estado.estaciones : [];
}

// Los argumentos de `cassette mover`; el nombre va después de "--" para que uno que empieza con "-" no sea una opción.
// `donde` es "arriba" o "abajo".
function argumentosMover(nombre, donde) {
    return ["mover", "--", nombre, donde];
}

// Una fila por emisora; la primera no puede subir ni la última bajar.
function filasReordenar(nombres) {
    const lista = nombres || [];
    return lista.map((nombre, i) => ({ nombre: nombre, sube: i > 0, baja: i < lista.length - 1 }));
}

// La lista como queda tras `cassette mover` (para que el diálogo se vea al toque); una lista nueva.
function moverEmisora(nombres, nombre, donde) {
    const lista = nombres.slice();
    const i = lista.indexOf(nombre);
    const j = donde === "arriba" ? i - 1 : i + 1;
    if (i < 0 || j < 0 || j >= lista.length) return lista;
    [lista[i], lista[j]] = [lista[j], lista[i]];
    return lista;
}

// --- Muestra de voz: ▶ al lado de la voz corre `cassette-dj muestra` y reproduce el WAV ---

// Cada valor pegado a su opción (--radio=-h): un nombre que empieza con "-" no se toma como otra opción.
function argumentosMuestra(voz, nombre) {
    return ["muestra", "--voz=" + voz.alias, "--idioma=" + voz.idioma, "--radio=" + nombre.trim()];
}

// fase: "quieto" | "generando" | "sonando"; sin voz elegida (al azar) no hay muestra.
function botonMuestra(voz, fase) {
    if (!voz) return { texto: "▶", activo: false };
    if (fase === "generando") return { texto: "…", activo: false };
    if (fase === "sonando") return { texto: "■", activo: true };
    return { texto: "▶", activo: true };
}

function rutaDeMuestra(stdout) {
    const lineas = (stdout || "").split("\n").map((l) => l.trim()).filter((l) => l);
    const ultima = lineas.length ? lineas[lineas.length - 1] : "";
    return ultima.endsWith(".wav") ? ultima : null;
}

// --- El dial: la tira de logos que se abre con su atajo ---

// Los logos que se ven, de izquierda a derecha: {nombre, desplazamiento} con la actual en 0. La fila es circular
// (como ◀ ▶); con más de 2*lado+1 emisoras se ven `lado` a cada lado; con menos, todas (la que sobra, a la derecha).
function filaDial(estaciones, actual, lado = 3) {
    const n = estaciones.length;
    if (n === 0) return [];
    const i = Math.max(0, estaciones.indexOf(actual));
    const izquierda = n > 2 * lado + 1 ? lado : Math.floor((n - 1) / 2);
    const derecha = n > 2 * lado + 1 ? lado : n - 1 - izquierda;
    const fila = [];
    for (let d = -izquierda; d <= derecha; d++)
        fila.push({ nombre: estaciones[((i + d) % n + n) % n], desplazamiento: d });
    return fila;
}

// El renglón de abajo del dial: SOLO_PREMIUM si la emisora elegida no se puede tocar; si no, el volumen.
function ayudaDelDial(disponibleLaElegida, muteadaLocal, volumen) {
    if (!disponibleLaElegida) return SOLO_PREMIUM;
    return muteadaLocal && volumen > 0 ? "Muteada" : barraVolumen(volumen);
}

// ▲ ▼ cambian de cadena; el volumen es + − y RePág/AvPág.
const _TECLAS_DIAL = { Left: "anterior", Right: "siguiente", Up: "cadenaAnterior", Down: "cadenaSiguiente",
                      plus: "subir", KP_Add: "subir", Page_Up: "subir",
                      minus: "bajar", KP_Subtract: "bajar", Page_Down: "bajar",
                      Escape: "cerrar", Return: "cerrar", space: "alternar", s: "saltar" };

function teclaDial(nombreTecla) {
    return _TECLAS_DIAL[nombreTecla] || null;
}

// Saltar el tema que suena: solo con la radio prendida y una emisora (el ítem del menú y la tecla s del dial).
function puedeSaltar(estado) {
    return !!estado && !!estado.encendida && !!estado.estacion;
}

// Enter cierra el dial, salvo sobre una emisora que no se puede tocar: ahí muestra el aviso (Escape cierra siempre).
function esEnter(nombreTecla) {
    return nombreTecla === "Return" || nombreTecla === "KP_Enter";
}

// ¿Se oye la radio en esta PC? Apagada, o con el bus de audio y el monitor local silenciado, no.
function muteada(estado) {
    return !estado || !estado.encendida || estado.monitor_local === false;
}

// Pedidos a la radio de a uno: si llega otro mientras uno está en curso, al terminar se manda solo el último
// (cinco ▶ seguidos no encolan cinco cambios). `listo()` se llama cuando vuelve la respuesta.
function crearCola(enviar) {
    let enCurso = false;
    let pendiente;
    let hayPendiente = false;
    return {
        pedir(destino) {
            if (enCurso) {
                pendiente = destino;
                hayPendiente = true;
                return;
            }
            enCurso = true;
            enviar(destino);
        },
        listo() {
            enCurso = false;
            if (!hayPendiente) return;
            hayPendiente = false;
            this.pedir(pendiente);
        },
    };
}

function barraVolumen(v) {
    if (v === 0) return "Apagada";
    const llenas = Math.round(v / 5);          // un cuadrado por cada 5 %
    return "▮".repeat(llenas) + "▱".repeat(20 - llenas) + " " + v;
}

// --- modo remoto: la radio está en otra PC (lan_server.py) y acá solo se escucha ---

const PUERTO_REMOTO = 8765;

// "http://100.104.222.41:8765" => {host, puerto}; solo http, y null con cualquier otra cosa.
function parsearUrlServidor(url) {
    if (typeof url !== "string") return null;
    const m = /^http:\/\/([^\/:\s]+)(?::(\d{1,5}))?\/?$/.exec(url.trim());
    if (!m) return null;
    const puerto = m[2] === undefined ? PUERTO_REMOTO : parseInt(m[2], 10);
    return puerto >= 1 && puerto <= 65535 ? { host: m[1], puerto: puerto } : null;
}

function idEstacion(nombre) {
    return encodeURIComponent(nombre);
}

function _acotar(n) {
    return Math.max(0, Math.min(100, Math.round(n)));
}

// Qué hacer con un pedido que el applet haría a su servicio local, cuando la radio es remota:
// {destino: "servidor", metodo, ruta} (la API de la PC principal), {destino: "receptor", argumentos} (lan_receiver.py
// en esta PC) o {destino: "ninguno"}. El encendido y el volumen son de esta PC; la emisora es de la principal.
function planRemoto(ruta, cuerpo, estado, receptor) {
    receptor = receptor || { escuchando: false, volumen: 70 };
    const emisoras = estado && Array.isArray(estado.estaciones) ? estado.estaciones : [];
    // Elegir emisora cuando nadie escucha te vuelve el primer oyente: el receptor de esta PC se prende después del pedido
    // (la gracia de la radio cubre ese tiempo). Con otro oyente, o si ya escuchás, solo cambia la emisora.
    const nadieEscucha = !!estado && estado.oyentes === 0 && receptor.escuchando === false;
    const pedirEmisora = (nombre) => {
        const plan = { destino: "servidor", metodo: "POST", ruta: "/station/" + idEstacion(nombre) };
        if (nadieEscucha) plan.despues = ["on"];
        return plan;
    };
    const hacia = (paso) => {
        if (emisoras.length === 0) return { destino: "ninguno" };
        const actual = emisoras.indexOf(estado.estacion);
        const destino = actual < 0 ? (paso > 0 ? 0 : emisoras.length - 1)
                                   : (actual + paso + emisoras.length) % emisoras.length;
        return pedirEmisora(emisoras[destino]);
    };
    switch (ruta) {
    case "/estado":
        return { destino: "servidor", metodo: "GET", ruta: "/status" };
    case "/api/cadenas":
        return { destino: "servidor", metodo: "GET", ruta: "/api/cadenas" };
    case "/api/sintonizar": {
        if (!cuerpo || typeof cuerpo.estacion !== "string") return { destino: "ninguno" };
        const usuario = cuerpo.usuario === undefined || cuerpo.usuario === null ? "" : cuerpo.usuario;
        if (typeof usuario !== "string") return { destino: "ninguno" };
        // la cadena propia va por /station/: así anda también con un servidor de la LAN anterior a las cadenas
        if (usuario === "") return pedirEmisora(cuerpo.estacion);
        const plan = { destino: "servidor", metodo: "POST", ruta: "/api/sintonizar",
                       cuerpo: { usuario: usuario, estacion: cuerpo.estacion } };
        if (nadieEscucha) plan.despues = ["on"];
        return plan;
    }
    case "/sintonizar":
        if (!cuerpo || typeof cuerpo.estacion !== "string") return { destino: "ninguno" };
        return pedirEmisora(cuerpo.estacion);
    case "/siguiente":
        return hacia(+1);
    case "/anterior":
        return hacia(-1);
    case "/saltar":
        return { destino: "servidor", metodo: "POST", ruta: "/saltar" };
    case "/alternar":
        return { destino: "receptor", argumentos: [receptor.escuchando ? "off" : "on"] };
    case "/encender":
        return { destino: "receptor", argumentos: ["on"] };
    case "/volumen": {
        if (!cuerpo) return { destino: "ninguno" };
        let nuevo;
        if (typeof cuerpo.valor === "number") nuevo = cuerpo.valor;
        else if (typeof cuerpo.delta === "number") nuevo = receptor.volumen + cuerpo.delta;
        else return { destino: "ninguno" };
        return { destino: "receptor", argumentos: ["volume", String(_acotar(nuevo))] };
    }
    default:
        return { destino: "ninguno" };
    }
}

// El estado que el applet muestra en modo remoto: lo de la radio sale del servidor ({codigo, datos} de /status), el
// encendido y el volumen del receptor local ({escuchando, volumen, error}); `aviso` dice por qué algo no anda.
function estadoRemoto(status, receptor, host, iconosLocales) {
    const base = { encendida: !!receptor.escuchando, volumen: receptor.volumen, estacion: null, pista: null,
                   estaciones: [], fuente: null, segundo: null, iconos: {} };
    if (!status || status.codigo === 0 || !status.datos) {
        return Object.assign(base, { aviso: "no alcanzo a la radio en " + host });
    }
    if (status.codigo === 401 || status.codigo === 403) return Object.assign(base, { aviso: "clave rechazada" });
    if (status.codigo !== 200) return Object.assign(base, { aviso: "la radio en " + host + " respondió " + status.codigo });
    const d = status.datos;
    const estado = Object.assign(base, { estacion: d.estacion, pista: d.pista, estaciones: d.estaciones || [],
                                         fuente: d.fuente, segundo: d.segundo, iconos: {},
                                         usuario: d.usuario || null, fuera_del_aire: d.fuera_del_aire === true });
    // los logos ya bajados a esta PC (lan_receiver.py icons), solo los que el servidor sigue publicando
    for (const nombre of Object.keys(d.iconos || {})) {
        if (iconosLocales && iconosLocales[nombre]) estado.iconos[nombre] = iconosLocales[nombre];
    }
    if (receptor.error) estado.aviso = "audio: " + receptor.error;
    else if (!d.encendida && receptor.escuchando) estado.aviso = "la radio principal está apagada";
    return estado;
}

// El receptor tras un `volume N`: en 0 se cierra el stream (deja de escuchar) y subir con el stream cerrado lo reabre.
function receptorTrasVolumen(receptor, nuevo) {
    const escuchando = nuevo === 0 ? false : (receptor.escuchando || nuevo > receptor.volumen);
    return Object.assign({}, receptor, { escuchando: escuchando, volumen: nuevo });
}

// La salida de `lan_receiver.py icons` => {emisora: ruta local}, o null si no se entiende.
function parsearIconos(texto) {
    if (typeof texto !== "string") return null;
    try {
        const d = JSON.parse(texto);
        if (!d || typeof d !== "object" || Array.isArray(d)) return null;
        for (const nombre of Object.keys(d)) if (typeof d[nombre] !== "string") return null;
        return d;
    } catch (e) {
        return null;
    }
}

// La salida de `lan_receiver.py status --json` => {escuchando, volumen, error}, o null si no se entiende.
function parsearReceptor(texto) {
    if (typeof texto !== "string") return null;
    try {
        const d = JSON.parse(texto);
        if (!d || typeof d.escuchando !== "boolean" || typeof d.volumen !== "number") return null;
        return { escuchando: d.escuchando, volumen: d.volumen, error: typeof d.error === "string" ? d.error : null };
    } catch (e) {
        return null;
    }
}

// ¿Ya suena música de la emisora pedida (de la cadena `usuario`)? (el cierre del dial cuenta desde ahí). `pistaAntes` es
// el tema que había al pedirla: mientras siga ese, todavía no cambió (null: se abrió con la radio apagada, alcanza con
// que haya tema).
function musicaSonando(estado, propio, usuario, estacion, pistaAntes) {
    if (!esLaQueSuena(estado, propio, usuario, estacion) || !estado.pista) return false;
    return pistaAntes === null || pistaAntes === undefined || estado.pista !== pistaAntes;
}

// --- Cadenas: el menú y el dial ---

// La clave con la que lan_receiver.py logos nombra el logo de una emisora ajena.
function claveEmisora(usuario, emisora) {
    return usuario + "/" + emisora;
}

// Las cadenas que se muestran: las de /api/cadenas, o una sola (la propia, sin cuenta) armada con el estado cuando no
// hay cadenas (servicio viejo sin la ruta, sin sitio, o caído).
function cadenasODeEstado(respuesta, estado) {
    if (respuesta && respuesta.codigo === 200 && respuesta.datos && Array.isArray(respuesta.datos.cadenas)
        && respuesta.datos.cadenas.length > 0) return respuesta.datos.cadenas;
    const nombres = estado && Array.isArray(estado.estaciones) ? estado.estaciones : [];
    return [{ usuario: "", nombre: "", emisoras: nombres.map((n) => ({ nombre: n, icono: null, oyentes: [] })) }];
}

// ¿Es esta (usuario, emisora) la que suena? `propio` es el usuario de la cadena propia (cadenas[0].usuario).
function esLaQueSuena(estado, propio, usuario, emisora) {
    return !!estado && !!estado.encendida && estado.estacion === emisora && (estado.usuario || propio) === usuario;
}

// El nombre de la emisora centrada en el dial; si es la que suena y está fuera del aire, lo dice al lado.
function nombreDelDial(actual, estado, propio, usuario) {
    if (!actual) return "";
    return estado && estado.fuera_del_aire && esLaQueSuena(estado, propio, usuario, actual) ? actual + " · " + FUERA_DEL_AIRE : actual;
}

function rotuloCadena(cadena, i) {
    return i === 0 ? "Tu cadena" : "Cadena de " + (cadena.nombre || cadena.usuario);
}

// Quién más escucha: "Juan", "Juan, Ana" o "Juan, Ana +1".
function rotuloOyentes(oyentes) {
    const nombres = (oyentes || []).map((o) => o.nombre);
    if (nombres.length <= 2) return nombres.join(", ");
    return nombres.slice(0, 2).join(", ") + " +" + (nombres.length - 2);
}

function menuCadenas(cadenas, estado) {
    const propio = cadenas.length ? cadenas[0].usuario : "";
    const marca = (suena) => (suena ? "▶ " : "    ");
    return {
        plano: cadenas.length <= 1,
        cadenas: cadenas.map((cadena, i) => {
            const suena = (e) => esLaQueSuena(estado, propio, cadena.usuario, e.nombre);
            const emisoras = cadena.emisoras.map((e) => {
                const oyentes = rotuloOyentes(e.oyentes);
                return { texto: marca(suena(e)) + e.nombre + (oyentes ? "  · " + oyentes : ""),
                         usuario: cadena.usuario, estacion: e.nombre, disponible: disponible(e) };
            });
            return {
                titulo: marca(cadena.emisoras.some(suena)) + rotuloCadena(cadena, i),
                emisoras: emisoras.length ? emisoras
                                          : [{ texto: "    (sin emisoras)", usuario: null, estacion: null }],
            };
        }),
    };
}

// Las cadenas por las que se cicla en el dial: la propia siempre, y de las demás solo las que tienen emisoras.
function cadenasDelDial(cadenas) {
    return cadenas.filter((c, i) => i === 0 || c.emisoras.length > 0);
}

function pasoCiclico(n, i, paso) {
    return ((i + paso) % n + n) % n;
}

// La emisora en la que cae el dial al entrar a una cadena: la recordada, si no la primera con oyentes, si no la primera;
// de las dos últimas, las que se pueden tocar antes que las que no (si no hay ninguna, la primera igual).
function emisoraAlEntrar(cadena, recordada) {
    const nombres = cadena.emisoras.map((e) => e.nombre);
    if (recordada !== null && recordada !== undefined && nombres.includes(recordada)) return recordada;
    const tocables = cadena.emisoras.filter(disponible);
    const candidatas = tocables.length ? tocables : cadena.emisoras;
    const conOyentes = candidatas.find((e) => e.oyentes && e.oyentes.length > 0);
    if (conOyentes) return conOyentes.nombre;
    return candidatas.length ? candidatas[0].nombre : null;
}

// El pedido para sintonizar una emisora: la propia (sin usuario) va por /sintonizar, que entiende cualquier servicio
// local (también uno anterior a las cadenas); la de otra cadena, por /api/sintonizar.
function pedidoSintonizar(usuario, estacion) {
    if (usuario === undefined || usuario === null || usuario === "") return { ruta: "/sintonizar", cuerpo: { estacion: estacion } };
    return { ruta: "/api/sintonizar", cuerpo: { usuario: usuario, estacion: estacion } };
}

// {i, emisora}: la cadena de lo que suena (o la propia) y la emisora sintonizada en ella.
function dialInicial(cadenas, estado) {
    const usuario = (estado && estado.usuario) || cadenas[0].usuario;
    const encontrada = cadenas.findIndex((c) => c.usuario === usuario);
    const i = encontrada < 0 ? 0 : encontrada;
    // lo que suena solo cuenta si se encontró su cadena: si no, un nombre igual en la propia sería otra emisora
    const suena = encontrada < 0 ? null : estado && estado.estacion;
    const esta = suena && cadenas[i].emisoras.some((e) => e.nombre === suena);
    return { i: i, emisora: esta ? suena : emisoraAlEntrar(cadenas[i], null) };
}

// Cambia solo si cambia algún logo ajeno: entonces el applet vuelve a correr `lan_receiver.py logos`.
function firmaLogos(cadenas) {
    const logos = [];
    cadenas.slice(1).forEach((c) => c.emisoras.forEach((e) => {
        if (e.icono) logos.push([c.usuario, e.nombre, e.icono]);
    }));
    return JSON.stringify(logos);
}

// El logo de una emisora del dial: los propios salen de `iconosPropios`, los ajenos de los ya `bajados`.
function rutaLogo(cadenas, i, emisora, iconosPropios, bajados, generico) {
    const ruta = i === 0 ? (iconosPropios || {})[emisora] : (bajados || {})[claveEmisora(cadenas[i].usuario, emisora)];
    return ruta || generico;
}

function iconoDe(nombre, iconos, generico) {
    return (iconos && iconos[nombre]) || generico;
}

// El volumen que muestra el dial después de una respuesta de la radio: lo local manda (las teclas van adelante de
// las respuestas), salvo que sintonizar haya prendido la radio que estaba en 0 (la API la sube a 50).
function volumenTrasRespuesta(local, delServidor, eraSintonizar) {
    return eraSintonizar && local === 0 ? delServidor : local;
}

if (typeof module !== "undefined") {
    module.exports = {
        etiqueta, tooltip, accionDeRueda, crearLimitador, pedidoHttp, parsearRespuesta,
        parsearVoces, idiomaBase, vocesDelIdioma, etiquetaDeVoz, elegirVoz, elegirIdioma, faltante, argumentosNueva,
        mensajeDeError, argumentosMuestra, botonMuestra, rutaDeMuestra, argumentosExaminar, argumentosCarpeta, rutaElegida,
        SOLO_PREMIUM, disponible, emisoraDisponible, ayudaDelDial, esEnter,
        filaDial, teclaDial, puedeSaltar, muteada, crearCola, barraVolumen, iconoDe, volumenTrasRespuesta, receptorTrasVolumen,
        parsearUrlServidor, idEstacion, planRemoto, estadoRemoto, parsearReceptor, parsearIconos, musicaSonando,
        TIMEOUT_MS, TIMEOUT_SINTONIZAR_MS, timeoutDe, claveEmisora, cadenasODeEstado, esLaQueSuena, rotuloCadena,
        rotuloOyentes, nombreDelDial, FUERA_DEL_AIRE, menuCadenas, cadenasDelDial, pasoCiclico, emisoraAlEntrar, dialInicial, pedidoSintonizar, firmaLogos, rutaLogo,
        emisorasPropias, argumentosMover, filasReordenar, moverEmisora,
    };
}
