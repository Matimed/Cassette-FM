// Applet de Cinnamon para cassette-fm: cliente liviano de la API local del servicio.
// Todo texto y todo detalle del protocolo HTTP viven en logic.js (probado con Node).
const Applet = imports.ui.applet;
const Main = imports.ui.main;
const ModalDialog = imports.ui.modalDialog;
const PopupMenu = imports.ui.popupMenu;
const Settings = imports.ui.settings;
const Mainloop = imports.mainloop;
const ByteArray = imports.byteArray;
const Clutter = imports.gi.Clutter;
const Gio = imports.gi.Gio;
const GLib = imports.gi.GLib;
const Pango = imports.gi.Pango;
const St = imports.gi.St;

const UUID = "cassette-fm@cassette-fm";
// El módulo del applet todavía no está registrado mientras se evalúa este archivo: se resuelve en main().
let AppletDir = null;

const INTERVALO_SEGUNDOS = 2;
const ESPERA_RUEDA_MS = 150;
const LIMITE_VOCES_SEGUNDOS = 30;
// `cassette nueva` espera el rescan de la radio hasta 120 s después de guardar: cortarlo antes la deja guardada sin avisar
const LIMITE_NUEVA_SEGUNDOS = 180;
const LIMITE_MUESTRA_SEGUNDOS = 60;         // la primera muestra espera que el servicio DJ cargue el modelo
const LIMITE_SONANDO_SEGUNDOS = 120;
const LIMITE_LOGOS_SEGUNDOS = 30;             // lan_receiver.py logos: baja los logos de las cadenas de los demás
const LIMITE_RECEPTOR_SEGUNDOS = 10;          // lan_receiver.py (modo remoto): prender, apagar, volumen, estado
const RESYNC_ESPERA_MS = 400;               // tras el último cambio de emisora, antes de volver a "en vivo"
const ICONOS_REINTENTO_MS = 30000;          // si bajar los logos falla, no se reintenta antes
const RECEPTOR_AL_DIA_MS = 10000;           // cada cuánto se le pregunta cómo está (se entera de que mpv murió)
const LIMITE_EXAMINAR_SEGUNDOS = 600;       // lo que tarda la persona en elegir la imagen
const BARRAS_COLUMNAS = 4;                  // las barritas de puntos del panel (suena la radio)
const BARRAS_FILAS = 4;
const BARRAS_CUADRO_MS = 90;                // cada cuánto se redibujan (≈ 11 cuadros por segundo)

class CassetteApplet extends Applet.TextIconApplet {
    constructor(metadata, orientation, panelHeight, instanceId) {
        super(orientation, panelHeight, instanceId);
        this.generico = metadata.path + "/generico.png";     // el logo de las emisoras que no tienen uno
        this.estado = null;
        this._firmaMenu = null;
        this._limitador = AppletDir.logic.crearLimitador(ESPERA_RUEDA_MS);
        this._sondeando = false;
        this._alSondear = [];

        // Apagada: el casete de la marca en blanco y sin fondo (branding/). Sonando, el ícono se cambia por las barritas de
        // puntos blancos, que suben y bajan, y al lado va el nombre de la emisora; si está muteada, solo el nombre.
        this.set_applet_icon_path(metadata.path + "/casete-panel.png");
        this._animacionBarras = 0;
        this._barrasT0 = Date.now();
        this._barras = new St.DrawingArea({ visible: false, reactive: false, y_align: Clutter.ActorAlign.CENTER });
        this._barras.set_style("margin: 0 4px;");
        this._barras.connect("repaint", (area) => this._dibujarBarras(area));
        this.actor.insert_child_above(this._barras, this._applet_icon_box);

        this.settings = new Settings.AppletSettings(this, metadata.uuid, instanceId);
        this.settings.bind("puerto", "puerto", () => this._sondear());
        // modo remoto: la radio está en otra PC; acá solo se escucha (lan_receiver.py) y se elige la emisora
        this._dirApplet = metadata.path;
        this._receptor = { escuchando: false, volumen: 70, error: null };
        this._receptorTs = 0;
        this._ultimoStatus = null;
        this._iconosLocales = {};       // {emisora: ruta local} de los logos que publicó la radio remota
        this._firmaIconos = null;
        this._iconosReintento = 0;
        this._resync = 0;               // temporizador del resync tras cambiar de emisora
        this._resincronizando = false;  // el receptor está reconectando
        this._cadenas = null;           // el último resultado de cadenasODeEstado (la propia primero)
        this._logosBajados = {};        // {"usuario/emisora": ruta local} de los logos de las cadenas de los demás
        this._firmaLogos = null;
        this._logosReintento = 0;
        this._generacionLogos = 0;      // para descartar lo que vuelve de una bajada anterior a un cambio de modo
        this._logosEnCurso = false;     // hay un `lan_receiver.py logos` corriendo: no se lanza otro encima
        this._logosPendiente = null;    // {cadenas, alListo} que llegaron mientras tanto: se bajan al terminar la actual
        this._quitado = false;          // el applet salió del panel: lo que vuelva después no toca nada
        this._firmaEstaciones = "[]";   // si cambian las emisoras propias, se piden de nuevo las cadenas
        this.settings.bind("is_remote", "is_remote", () => this._alCambiarRemoto());
        this.settings.bind("server_url", "server_url", () => this._alCambiarRemoto());
        this.settings.bind("server_token", "server_token", () => this._alCambiarRemoto());
        this.settings.bind("mostrar_estacion", "mostrar_estacion", () => this._aplicar(this.estado));
        this._dial = null;
        this._nombreAtajo = "cassette-fm-dial-" + instanceId;
        this.settings.bind("atajo_dial", "atajo_dial", () => this._registrarAtajo());
        this._registrarAtajo();

        this._seccionEstaciones = new PopupMenu.PopupMenuSection();
        this._applet_context_menu.addMenuItem(this._seccionEstaciones, 0);
        // Al abrir el menú se piden las cadenas: así se ve quién escucha qué en este momento.
        this._applet_context_menu.connect("open-state-changed", (menu, abierto) => {
            if (abierto) this._pedirCadenas();
        });

        // La clase base Applet de Cinnamon no atiende la rueda por su cuenta: se conecta la señal del actor.
        this.actor.connect("scroll-event", (actor, event) => this._alRueda(event));

        this._aplicar(null);
        this._sondear();
        this._pedirCadenas();
        this._temporizador = Mainloop.timeout_add_seconds(INTERVALO_SEGUNDOS, () => {
            this._sondear();
            return true;
        });
    }

    on_applet_clicked(event) {
        this._accion("/alternar");
    }

    _alRueda(event) {
        const direccion = event.get_scroll_direction();
        // Los touchpads emiten SMOOTH (con deltas): no se interpretan, se deja pasar el evento.
        if (direccion === Clutter.ScrollDirection.SMOOTH) return Clutter.EVENT_PROPAGATE;
        let nombre = null;
        if (direccion === Clutter.ScrollDirection.UP) nombre = "up";
        else if (direccion === Clutter.ScrollDirection.DOWN) nombre = "down";
        const accion = AppletDir.logic.accionDeRueda(nombre);
        if (accion === null) return Clutter.EVENT_PROPAGATE;
        if (this._limitador(Date.now())) this._accion("/" + accion);
        return Clutter.EVENT_STOP;
    }

    // El atajo del dial: lo abre, y si está abierto lo cierra (Cinnamon invoca los atajos aunque el dial tenga el
    // teclado tomado).
    _registrarAtajo() {
        Main.keybindingManager.addHotKey(this._nombreAtajo, this.atajo_dial, () => {
            if (this._dial) this._dial.cerrar();
            else this._dial = new Dial(this);
        });
    }

    on_applet_removed_from_panel() {
        this._quitado = true;
        if (this._animacionBarras) {
            Mainloop.source_remove(this._animacionBarras);
            this._animacionBarras = 0;
        }
        if (this._resync) Mainloop.source_remove(this._resync);
        if (this.is_remote) this._correrReceptor(["off"], () => {});     // no queda un mpv sonando sin dueño
        Main.keybindingManager.removeHotKey(this._nombreAtajo);
        if (this._dial) this._dial.cerrar();
        if (this._temporizador) {
            Mainloop.source_remove(this._temporizador);
            this._temporizador = 0;
        }
        this.settings.finalize();
    }

    _alCambiarRemoto() {
        const escuchaba = this._receptor.escuchando;
        this._receptorTs = 0;
        this._ultimoStatus = null;
        this._iconosLocales = {};
        this._firmaIconos = null;
        this._iconosReintento = 0;
        this._cadenas = null;
        this._logosBajados = {};
        this._firmaLogos = null;
        this._logosReintento = 0;
        this._generacionLogos++;
        this._firmaEstaciones = null;       // el próximo estado vuelve a pedir las cadenas
        this._firmaMenu = null;
        if (escuchaba) {
            // el receptor sigue sonando con la configuración vieja (otro servidor, o ya no es modo remoto): se corta y,
            // si sigue en modo remoto, se vuelve a prender con la nueva
            this._receptor = Object.assign({}, this._receptor, { escuchando: false });
            this._correrReceptor(["off"], () => {
                if (this._quitado) return;
                if (!this.is_remote || !AppletDir.logic.parsearUrlServidor(this.server_url)) return this._sondear();
                this._correrReceptor(["on"], (r) => {
                    if (this._quitado) return;
                    if (!r.error && r.codigo === 0) this._receptor = Object.assign({}, this._receptor, { escuchando: true });
                    this._sondear();
                });
            });
            return;
        }
        this._sondear();
    }

    // Pide /estado y lo aplica. `alTerminar` (opcional) corre cuando el estado ya está aplicado y es posterior a este
    // llamado: si ya había un pedido en vuelo (pudo salir antes del cambio que se quiere ver), se hace otro y recién
    // ese le avisa.
    _sondear(alTerminar) {
        if (alTerminar) this._alSondear.push(alTerminar);
        if (this._quitado || this._sondeando) return;
        this._sondeando = true;
        const esperando = this._alSondear;
        this._alSondear = [];
        this._pedir("GET", "/estado", undefined, (r) => {
            this._sondeando = false;
            if (this._quitado) return;
            this._aplicar(r.codigo === 200 ? r.datos : null);
            for (const f of esperando) f();
            if (this._alSondear.length > 0) this._sondear();
        });
    }

    _accion(ruta, cuerpo) {
        this._pedir("POST", ruta, cuerpo, (r) => {
            if (this._quitado) return;
            if (r.codigo === 200) {
                this._aplicar(r.datos);
            } else if (r.codigo === 0 && !this.is_remote && ruta === "/alternar") {
                // el servicio está detenido (`cassette stop`): el clic lo levanta y se pone a escuchar
                this._correr("cassette", ["on"], 60, () => this._sondear());
            } else {
                if (r.datos && r.datos.error) global.logWarning("cassette-fm: " + r.datos.error);
                this._sondear();
            }
        });
    }

    _aplicar(estado) {
        if (this._quitado) return;
        this.estado = estado;
        this.set_applet_label(AppletDir.logic.etiqueta(estado, this.mostrar_estacion));
        this.set_applet_tooltip(AppletDir.logic.tooltip(estado));
        this._ponerBarras(AppletDir.puntos.modo(estado));
        // si cambian las emisoras propias (una nueva, una borrada), la cadena propia del menú tiene que enterarse
        const firmaEstaciones = JSON.stringify((estado && estado.estaciones) || []);
        if (firmaEstaciones !== this._firmaEstaciones) {
            this._firmaEstaciones = firmaEstaciones;
            this._pedirCadenas();
        }
        this._reconstruirMenu();
    }

    // Las cadenas (la tuya primero) con sus emisoras y quién las escucha: GET /api/cadenas, o una sola armada con el
    // estado si no hay (sin cuenta, sin sitio, o un servicio viejo sin la ruta).
    _pedirCadenas(callback) {
        this._pedir("GET", "/api/cadenas", undefined, (r) => {
            if (this._quitado) return;
            this._cadenas = AppletDir.logic.cadenasODeEstado(r, this.estado);
            this._actualizarLogos(this._cadenas);
            this._reconstruirMenu();
            if (callback) callback(this._cadenas);
        });
    }

    // Sintonizar una emisora de la cadena `usuario` ("" o el tuyo: la propia). Una ajena tarda (va al sitio y vuelve con
    // el catálogo): _pedirHttp espera hasta 20 s. Si el dial está abierto, él muestra el error; si no, se avisa acá.
    _sintonizarEn(usuario, estacion, callback) {
        // la propia va por /sintonizar: anda también con un servicio local anterior a las cadenas (ver pedidoSintonizar)
        const pedido = AppletDir.logic.pedidoSintonizar(usuario, estacion);
        this._pedir("POST", pedido.ruta, pedido.cuerpo, (r) => {
            if (this._quitado) return;
            if (r.codigo === 200) {
                this._aplicar(r.datos);
            } else {
                // con el dial abierto el motivo lo muestra el dial; si ya se cerró (el pedido tarda hasta 20 s), acá
                if (!this._dial) Main.notify("cassette-fm", (r.datos && r.datos.error) || "cassette-fm no responde");
                if (r.codigo === 404) this._pedirCadenas();     // la emisora ya no existe: el menú se actualiza
                this._sondear();
            }
            if (callback) callback(r);
        });
    }

    // Baja los logos de las cadenas de los demás con `lan_receiver.py logos`, solo cuando cambia la lista (y, si falla,
    // no antes de ICONOS_REINTENTO_MS). En local le habla al servicio de esta PC (que los trae del sitio); en remoto, al
    // servidor de la LAN.
    _actualizarLogos(cadenas, alListo) {
        const firma = AppletDir.logic.firmaLogos(cadenas);
        if (firma === this._firmaLogos) {
            this._logosPendiente = null;        // se volvió a la lista que ya se está bajando (o ya está bajada)
            return;
        }
        if (Date.now() < this._logosReintento) return;
        if (firma === "[]") {
            this._firmaLogos = firma;           // lo que esté en curso se descarta al terminar (ya no es la firma vigente)
            this._logosPendiente = null;
            this._logosBajados = {};
            if (alListo) alListo();
            return;
        }
        // una sola bajada a la vez (todas limpian la misma caché): la última lista pedida espera a que termine la actual
        if (this._logosEnCurso) {
            this._logosPendiente = { cadenas: cadenas, alListo: alListo };
            return;
        }
        this._firmaLogos = firma;
        const entorno = this.is_remote
            ? { CASSETTE_LAN_URL: (this.server_url || "").trim(), CASSETTE_LAN_TOKEN: (this.server_token || "").trim() }
            : { CASSETTE_LAN_URL: "http://127.0.0.1:" + this.puerto };
        const generacion = this._generacionLogos;
        this._logosEnCurso = true;
        this._correr("python3", [this._dirApplet + "/lan_receiver.py", "logos"], LIMITE_LOGOS_SEGUNDOS, (r) => {
            this._logosEnCurso = false;
            if (this._quitado) return;
            const pendiente = this._logosPendiente;
            this._logosPendiente = null;
            // cambió el modo o la lista mientras se bajaban: lo que trae ya no vale
            if (generacion === this._generacionLogos && firma === this._firmaLogos) {
                const bajados = r.error || r.codigo !== 0 ? null : AppletDir.logic.parsearIconos(r.stdout);
                if (bajados === null) {
                    this._firmaLogos = null;
                    this._logosReintento = Date.now() + ICONOS_REINTENTO_MS;
                } else {
                    this._logosBajados = bajados;
                    if (this._dial) this._dial.logosListos();   // el dial abierto cambia los logos que estaban en el genérico
                    if (alListo) alListo();
                }
            }
            if (pendiente) this._actualizarLogos(pendiente.cadenas, pendiente.alListo);
        }, entorno);
    }

    // Apagada: el casete. Sonando: las barritas (y la animación corre solo mientras suena). Muteada: ni uno ni otro, solo el
    // nombre de la emisora (la etiqueta).
    _ponerBarras(modo) {
        const suena = modo === "suena";
        const tam = this.getPanelIconSize(St.IconType.FULLCOLOR);
        const medidas = AppletDir.puntos.medidas(tam, BARRAS_COLUMNAS, BARRAS_FILAS);
        this._medidasBarras = medidas;
        this._barras.set_size(Math.ceil(medidas.ancho), tam);
        this._applet_icon_box.visible = modo === "apagada";
        this._barras.visible = suena;
        if (suena && !this._animacionBarras) {
            this._animacionBarras = Mainloop.timeout_add(BARRAS_CUADRO_MS, () => {
                this._barras.queue_repaint();
                return true;
            });
        } else if (!suena && this._animacionBarras) {
            Mainloop.source_remove(this._animacionBarras);
            this._animacionBarras = 0;
        }
    }

    // Una grilla de puntos blancos: en cada columna, desde abajo, los que están prendidos en ese instante.
    _dibujarBarras(area) {
        const cr = area.get_context();
        const [ancho, alto] = area.get_surface_size();
        const m = this._medidasBarras;
        if (m) {
            const prendidos = AppletDir.puntos.alturas(Date.now() - this._barrasT0, BARRAS_COLUMNAS, BARRAS_FILAS);
            const paso = m.punto + m.hueco;
            const x0 = (ancho - m.ancho) / 2;
            const base = (alto + m.alto) / 2;
            for (let c = 0; c < BARRAS_COLUMNAS; c++) {
                cr.setSourceRGBA(1, 1, 1, 1);
                for (let f = 0; f < prendidos[c]; f++) {
                    cr.arc(x0 + c * paso + m.punto / 2, base - f * paso - m.punto / 2, m.punto / 2, 0, 2 * Math.PI);
                    cr.fill();
                }
            }
        }
        if (cr.$dispose) cr.$dispose();
    }

    _reconstruirMenu() {
        if (this._quitado) return;
        const estado = this.estado;
        const firma = estado ? JSON.stringify([estado.estaciones, estado.estacion, estado.encendida,
                                              estado.usuario || null, this.is_remote, this._cadenas]) : "";
        if (firma === this._firmaMenu) return;
        this._firmaMenu = firma;
        this._seccionEstaciones.removeAll();
        if (!estado) return;
        const menu = AppletDir.logic.menuCadenas(this._cadenas || AppletDir.logic.cadenasODeEstado({ codigo: 0, datos: null }, estado), estado);
        const entrada = (e) => {
            const item = new PopupMenu.PopupMenuItem(e.texto, { reactive: e.estacion !== null });
            if (e.estacion !== null && e.disponible === false) {
                // una de Spotify que esta PC no puede tocar (sin Premium): se ve en gris y avisa en vez de sintonizar
                item.label.style = "color: #888;";
                item.connect("activate", () => Main.notify("cassette-fm", AppletDir.logic.SOLO_PREMIUM));
            } else if (e.estacion !== null) {
                item.connect("activate", () => this._sintonizarEn(e.usuario, e.estacion));
            }
            return item;
        };
        if (menu.plano) {           // una sola cadena: las emisoras sueltas, como siempre
            for (const e of menu.cadenas[0].emisoras) if (e.estacion !== null) this._seccionEstaciones.addMenuItem(entrada(e));
        } else {
            for (const cadena of menu.cadenas) {
                const sub = new PopupMenu.PopupSubMenuMenuItem(cadena.titulo);
                for (const e of cadena.emisoras) sub.menu.addMenuItem(entrada(e));
                this._seccionEstaciones.addMenuItem(sub);
            }
        }
        if (AppletDir.logic.puedeSaltar(estado)) {      // debajo de las emisoras: corta el tema que suena
            const saltar = new PopupMenu.PopupMenuItem("Saltar tema");
            saltar.connect("activate", () => this._accion("/saltar"));
            this._seccionEstaciones.addMenuItem(saltar);
        }
        if (!this.is_remote) {      // en modo remoto no se edita nada: las emisoras son de la otra PC
            const nueva = new PopupMenu.PopupMenuItem("    Nueva emisora…");
            nueva.connect("activate", () => new DialogoEmisora(this).abrir());
            this._seccionEstaciones.addMenuItem(nueva);
            const reordenar = new PopupMenu.PopupMenuItem("    Ordenar y borrar emisoras…");
            reordenar.connect("activate", () => new DialogoReordenar(this).abrir());
            this._seccionEstaciones.addMenuItem(reordenar);
        }
        this._seccionEstaciones.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
    }

    // Al servicio local, o a la radio remota si `is_remote`.
    _pedir(metodo, ruta, cuerpo, callback) {
        if (this.is_remote) return this._pedirRemoto(metodo, ruta, cuerpo, callback);
        this._pedirHttp("127.0.0.1", this.puerto, null, metodo, ruta, cuerpo, callback);
    }

    // HTTP por un socket de GIO, todo asíncrono; cualquier error termina en callback({codigo: 0}).
    _pedirHttp(host, puerto, token, metodo, ruta, cuerpo, callback) {
        const cancelable = new Gio.Cancellable();
        let terminado = false;
        const terminar = (texto, vencio) => {
            if (terminado) return;
            terminado = true;
            if (!vencio) Mainloop.source_remove(vencimiento);
            try {
                callback(AppletDir.logic.parsearRespuesta(texto));
            } catch (e) {
                // si no, el catch de afuera se la traga sin rastro
                global.logError("cassette-fm: " + e + "\n" + e.stack);
            }
        };
        const vencimiento = Mainloop.timeout_add(AppletDir.logic.timeoutDe(ruta), () => {
            cancelable.cancel();
            terminar(null, true);
            return false;
        });
        try {
            new Gio.SocketClient().connect_to_host_async(host + ":" + puerto, 0, cancelable,
                (cliente, resultado) => {
                    try {
                        const conexion = cliente.connect_to_host_finish(resultado);
                        const entrada = conexion.get_input_stream();
                        const salida = new Gio.DataOutputStream({ base_stream: conexion.get_output_stream() });
                        salida.put_string(AppletDir.logic.pedidoHttp(metodo, ruta, cuerpo, host, token), cancelable);
                        salida.flush(cancelable);
                        const memoria = Gio.MemoryOutputStream.new_resizable();
                        memoria.splice_async(entrada,
                            Gio.OutputStreamSpliceFlags.CLOSE_SOURCE | Gio.OutputStreamSpliceFlags.CLOSE_TARGET,
                            GLib.PRIORITY_DEFAULT, cancelable, (flujo, res) => {
                                try {
                                    flujo.splice_finish(res);
                                    terminar(ByteArray.toString(ByteArray.fromGBytes(flujo.steal_as_bytes())));
                                } catch (e) {
                                    terminar(null);
                                }
                                conexion.close_async(GLib.PRIORITY_DEFAULT, null, null);
                            });
                    } catch (e) {
                        terminar(null);
                    }
                });
        } catch (e) {
            terminar(null);
        }
    }

    // --- modo remoto ---

    _estadoRemoto(status, host) {
        return AppletDir.logic.estadoRemoto(status, this._receptor, host, this._iconosLocales);
    }

    // lan_receiver.py en esta PC (la escucha: prender, apagar, volumen); la dirección y la clave van por el entorno.
    _correrReceptor(argumentos, callback) {
        const entorno = { CASSETTE_LAN_URL: (this.server_url || "").trim(), CASSETTE_LAN_TOKEN: (this.server_token || "").trim() };
        return this._correr("python3", [this._dirApplet + "/lan_receiver.py", ...argumentos],
                            LIMITE_RECEPTOR_SEGUNDOS, callback, entorno);
    }

    // Al cambiar de emisora se vuelve a "en vivo": el receptor reconecta el stream y descarta lo acumulado (un retraso
    // por cortes de red no se recupera solo). Es cuando un salto no se nota; la espera se reinicia si llega otro cambio.
    _resincronizar() {
        if (this._resync) Mainloop.source_remove(this._resync);
        this._resync = 0;
        if (!this._receptor.escuchando) return;
        this._resync = Mainloop.timeout_add(RESYNC_ESPERA_MS, () => {
            this._resync = 0;
            if (!this._receptor.escuchando) return false;
            this._resincronizando = true;
            this._correrReceptor(["resync"], () => { this._resincronizando = false; });
            return false;
        });
    }

    // Para el cierre del dial: ¿ya suena la música de `estacion`? En modo remoto, cuando terminó de sincronizar (no hay
    // un resync esperando ni en curso); en local, cuando el servicio ya informa un tema nuevo de esa emisora.
    // La emisora se identifica por (usuario, nombre): `propio` es el usuario de la cadena propia.
    _musicaSonando(propio, usuario, estacion, pistaAntes, callback) {
        if (this.is_remote) return callback(!this._resync && !this._resincronizando);
        this._pedir("GET", "/estado", undefined, (r) => {
            callback(r.codigo === 200
                     && AppletDir.logic.musicaSonando(r.datos, propio, usuario, estacion, pistaAntes));
        });
    }

    // Baja los logos con el receptor solo cuando cambia la lista que publica la radio (y, si falla, no antes de 30 s).
    _actualizarIconos(publicados) {
        const firma = JSON.stringify(publicados);
        if (firma === this._firmaIconos || Date.now() < this._iconosReintento) return;
        this._firmaIconos = firma;
        if (firma === "{}") {
            this._iconosLocales = {};
            return;
        }
        this._correrReceptor(["icons"], (r) => {
            const locales = r.error || r.codigo !== 0 ? null : AppletDir.logic.parsearIconos(r.stdout);
            if (locales === null) {
                this._firmaIconos = null;
                this._iconosReintento = Date.now() + ICONOS_REINTENTO_MS;
                return;
            }
            this._iconosLocales = locales;
            if (this._ultimoStatus) this._aplicar(this._estadoRemoto(this._ultimoStatus, this._hostRemoto()));
        });
    }

    _hostRemoto() {
        const servidor = AppletDir.logic.parsearUrlServidor(this.server_url);
        return servidor ? servidor.host : (this.server_url || "");
    }

    // Se entera de cómo está la escucha local (¿murió mpv?, ¿se cortó el stream?) cada tanto, no en cada sondeo.
    _receptorAlDia(callback) {
        if (Date.now() - this._receptorTs < RECEPTOR_AL_DIA_MS) return callback();
        this._correrReceptor(["status", "--json"], (r) => {
            const estado = r.error ? null : AppletDir.logic.parsearReceptor(r.stdout);
            if (estado) this._receptor = estado;
            this._receptorTs = Date.now();
            callback();
        });
    }

    // Traduce un pedido al servicio local a la radio remota (logic.planRemoto): la emisora y el estado son de la API de
    // la PC principal; el encendido y el volumen, del receptor de esta PC. Siempre responde 200 con un estado.
    _pedirRemoto(metodo, ruta, cuerpo, callback) {
        const servidor = AppletDir.logic.parsearUrlServidor(this.server_url);
        const host = servidor ? servidor.host : (this.server_url || "");
        const actualizar = (status) => {
            this._ultimoStatus = status;
            if (status.codigo === 200 && status.datos) this._actualizarIconos(status.datos.iconos || {});
            return this._estadoRemoto(status, host);
        };
        const responder = (status) => callback({ codigo: 200, datos: actualizar(status) });
        const ultimo = () => this._ultimoStatus || { codigo: 0, datos: null };
        if (!servidor) {
            const estado = this._estadoRemoto({ codigo: 0, datos: null }, host);
            estado.aviso = "falta la dirección de la radio (ajustes del applet)";
            return callback({ codigo: 200, datos: estado });
        }
        const estadoActual = this._ultimoStatus && this._ultimoStatus.datos ? this._ultimoStatus.datos : null;
        const plan = AppletDir.logic.planRemoto(ruta, cuerpo, estadoActual, this._receptor);
        if (plan.destino === "servidor") {
            const pedir = (m, r, despues) => this._pedirHttp(servidor.host, servidor.puerto, this.server_token, m, r,
                                                             m === "POST" ? plan.cuerpo : undefined, despues);
            if (plan.ruta === "/status") {
                this._receptorAlDia(() => pedir("GET", "/status", responder));
            } else if (plan.ruta === "/api/cadenas") {
                pedir("GET", "/api/cadenas", callback);     // tal cual llega ({codigo, datos}): no es un estado
            } else {
                pedir(plan.metodo, plan.ruta, (r) => {
                    if (plan.ruta === "/api/sintonizar" && r.codigo !== 200) {
                        // falló (una emisora que ya no existe, el sitio caído…): el applet recibe el {error} de la
                        // API y después se refresca el estado
                        callback(r);
                        pedir("GET", "/status", (status) => this._aplicar(actualizar(status)));
                    } else if (r.codigo === 404) {
                        // la lista cambió en la otra PC; se vuelve a pedir el estado y el menú se refresca
                        pedir("GET", "/status", responder);
                    } else if (r.codigo === 200 && plan.despues) {
                        // elegiste emisora cuando nadie escuchaba: ahora sí se abre el stream en esta PC
                        this._correrReceptor(plan.despues, (e) => {
                            if (!e.error && e.codigo === 0 && plan.despues[0] === "on")
                                this._receptor = Object.assign({}, this._receptor, { escuchando: true, error: null });
                            this._receptorTs = Date.now();
                            responder(r);
                        });
                    } else {
                        if (r.codigo === 200) this._resincronizar();
                        responder(r);
                    }
                });
            }
        } else if (plan.destino === "receptor") {
            this._correrReceptor(plan.argumentos, (r) => {
                if (r.error || r.codigo !== 0) {
                    return callback({ codigo: 500, datos: { error: r.error || (r.stderr || "").trim() || "lan_receiver.py falló" } });
                }
                if (plan.argumentos[0] === "on") this._receptor = Object.assign({}, this._receptor, { escuchando: true, error: null });
                else if (plan.argumentos[0] === "off") this._receptor = Object.assign({}, this._receptor, { escuchando: false });
                else if (plan.argumentos[0] === "volume") this._receptor = AppletDir.logic.receptorTrasVolumen(this._receptor, parseInt(r.stdout, 10));
                this._receptorTs = Date.now();
                responder(ultimo());
            });
        } else {
            responder(ultimo());
        }
    }

    // Corre `<programa> <argumentos>` sin shell y sin bloquear el panel; callback({codigo, stdout, stderr}) o
    // callback({error}) si no se encuentra, no arranca o pasa el límite (y entonces se lo corta). Devuelve el
    // proceso (para cortarlo con force_exit) o null si no arrancó.
    _correr(programa, argumentos, segundos, callback, entorno) {
        let ruta = GLib.find_program_in_path(programa);
        const local = GLib.get_home_dir() + "/.local/bin/" + programa;
        if (!ruta && GLib.file_test(local, GLib.FileTest.IS_EXECUTABLE)) ruta = local;
        if (!ruta) {
            callback({ error: "No encuentro el comando " + programa + " (¿está instalado?)" });
            return null;
        }
        let terminado = false;
        let vencimiento = 0;
        const terminar = (resultado) => {
            if (terminado) return;
            terminado = true;
            if (vencimiento) Mainloop.source_remove(vencimiento);
            callback(resultado);
        };
        let proceso;
        try {
            const banderas = Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE;
            if (entorno) {          // variables extra (la clave del modo remoto): no van por argumentos
                const lanzador = new Gio.SubprocessLauncher({ flags: banderas });
                for (const nombre of Object.keys(entorno)) lanzador.setenv(nombre, entorno[nombre], true);
                proceso = lanzador.spawnv([ruta, ...argumentos]);
            } else {
                proceso = Gio.Subprocess.new([ruta, ...argumentos], banderas);
            }
        } catch (e) {
            callback({ error: "No pude correr " + programa + ": " + e.message });
            return null;
        }
        vencimiento = Mainloop.timeout_add_seconds(segundos, () => {
            vencimiento = 0;
            proceso.force_exit();
            terminar({ error: programa + " tardó más de " + segundos + " s: se cortó" });
            return false;
        });
        proceso.communicate_utf8_async(null, null, (p, res) => {
            try {
                const [, stdout, stderr] = p.communicate_utf8_finish(res);
                terminar({ codigo: p.get_exit_status(), stdout: stdout, stderr: stderr });
            } catch (e) {
                terminar({ error: "No pude leer lo que contestó " + programa + ": " + e.message });
            }
        });
        return proceso;
    }
}

// El modal de "Nueva emisora…": nombre, origen (playlist de Spotify o carpeta de música), idioma y voz; crea la
// emisora con `cassette nueva`.
// Compone un ModalDialog en vez de heredarlo: una subclase GObject no se puede volver a registrar al recargar el applet.
class DialogoEmisora {
    constructor(applet) {
        this._applet = applet;
        this._voces = [];
        this._seleccion = { idioma: "", voz: null };
        this._cerrado = false;
        this._fase = "quieto";          // de la muestra de voz: quieto, generando o sonando
        this._muestra = 0;              // cuál es la muestra vigente: la respuesta de una ya cortada no cambia nada
        this._proceso = null;
        this._dialogo = new ModalDialog.ModalDialog({ destroyOnClose: true });
        const caja = this._dialogo.contentLayout;
        caja.set_style("width: 30em; spacing: 8px;");

        caja.add_child(new St.Label({ text: "Emisora nueva", style: "font-weight: bold; font-size: 1.2em;" }));
        const fila = (titulo, ...hijos) => {
            const caja = new St.BoxLayout({ style: "spacing: 6px;" });
            caja.add_child(new St.Label({ text: titulo, y_align: Clutter.ActorAlign.CENTER, style: "width: 4em;" }));
            for (const hijo of hijos) caja.add_child(hijo);
            return caja;
        };
        const campo = (pista) => new St.Entry({ style_class: "run-dialog-entry", hint_text: pista, can_focus: true,
                                               x_expand: true });
        this._nombre = campo("Synthwave F.M.");
        this._origen = campo("link de playlist de Spotify o carpeta");
        this._botonCarpeta = new St.Button({ label: "Carpeta…", style_class: "dialog-button", can_focus: true });
        this._botonCarpeta.connect("clicked", () => this._alElegirCarpeta());
        caja.add_child(fila("Nombre", this._nombre));
        caja.add_child(fila("Origen", this._origen, this._botonCarpeta));
        for (const campo of [this._nombre, this._origen]) campo.clutter_text.connect("activate", () => this._alEnter());

        const filaIdioma = fila("Idioma");
        this._botonesIdioma = [["", "Cualquiera"], ["es", "Español"], ["en", "Inglés"]].map(([idioma, texto]) => {
            const boton = new St.Button({ label: texto, style_class: "dialog-button", can_focus: true });
            boton.connect("clicked", () => this._alElegirIdioma(idioma));
            boton._texto = texto;
            boton._idioma = idioma;
            filaIdioma.add_child(boton);
            return boton;
        });
        caja.add_child(filaIdioma);

        this._botonVoz = new St.Button({ style_class: "dialog-button", can_focus: true, x_expand: true });
        this._botonVoz.connect("clicked", () => this._desplegar(!this._lista.visible));
        this._botonMuestra = new St.Button({ style_class: "dialog-button", can_focus: true });
        this._botonMuestra.connect("clicked", () => this._alMuestra());
        caja.add_child(fila("Voz", this._botonVoz, this._botonMuestra));

        // El desplegable: una lista con scroll dentro del diálogo (el combo de Cinnamon solo anda dentro de un menú).
        this._opciones = new St.BoxLayout({ vertical: true });
        this._lista = new St.ScrollView({ hscrollbar_policy: St.PolicyType.NEVER,
                                          vscrollbar_policy: St.PolicyType.AUTOMATIC,
                                          style: "max-height: 200px; margin-left: 4.5em;" });
        this._lista.add_actor(this._opciones);
        this._lista.hide();
        caja.add_child(this._lista);

        this._icono = null;             // la imagen elegida para el logo (null: el genérico)
        this._miniatura = new St.Icon({ icon_size: 48 });
        this._botonExaminar = new St.Button({ label: "Examinar…", style_class: "dialog-button", can_focus: true });
        this._botonExaminar.connect("clicked", () => this._alExaminar());
        this._botonQuitarLogo = new St.Button({ label: "Quitar", style_class: "dialog-button", can_focus: true });
        this._botonQuitarLogo.connect("clicked", () => {
            this._icono = null;
            this._refrescar();
        });
        caja.add_child(fila("Logo", this._miniatura, this._botonExaminar, this._botonQuitarLogo));

        // «Acepta peticiones del público»: marcada por defecto; sin marcar, `cassette nueva --sin-peticiones`.
        this._peticiones = true;
        this._botonPeticiones = new St.Button({ style_class: "dialog-button", can_focus: true, x_expand: true,
                                                x_align: St.Align.START });
        this._botonPeticiones.connect("clicked", () => {
            this._peticiones = !this._peticiones;
            this._refrescar();
        });
        caja.add_child(fila("", this._botonPeticiones));
        caja.add_child(new St.Label({ text: "Si está marcada, lo que encola un oyente suena para todos",
                                      style: "margin-left: 4.5em; font-size: 0.9em; color: #999;" }));

        this._error = new St.Label({ style: "color: #e66;" });
        this._error.clutter_text.line_wrap = true;
        this._error.hide();
        caja.add_child(this._error);

        this._cancelar = this._dialogo.addButton({ label: "Cancelar", action: () => this._cerrar(),
                                                   key: Clutter.KEY_Escape });
        this._crear = this._dialogo.addButton({ label: "Crear", action: () => this._alCrear(), default: true });
        this._dialogo.setInitialKeyFocus(this._nombre);
        this._refrescar();
    }

    abrir() {
        this._dialogo.open();
        this._applet._correr("cassette", ["voces", "--json"], LIMITE_VOCES_SEGUNDOS, (r) => {
            if (this._cerrado) return;
            const voces = r.error || r.codigo !== 0 ? null : AppletDir.logic.parsearVoces(r.stdout);
            if (voces === null) {
                const motivo = r.error || (r.codigo !== 0 ? AppletDir.logic.mensajeDeError(r.codigo, "", r.stderr)
                                                          : "cassette voces no contestó una lista de voces");
                this._mostrarError("No pude leer las voces: " + motivo);
                return;
            }
            this._voces = voces;
            this._refrescar();
        });
    }

    _cerrar() {
        this._cortarMuestra();
        this._cerrado = true;
        this._dialogo.close();
    }

    _alElegirIdioma(idioma) {
        const antes = this._seleccion.voz;
        this._seleccion = AppletDir.logic.elegirIdioma(this._seleccion, idioma);
        if (this._seleccion.voz !== antes) this._cortarMuestra();     // la voz volvió a "Al azar"
        this._refrescar();
    }

    _alElegirVoz(voz) {
        this._cortarMuestra();
        this._seleccion = AppletDir.logic.elegirVoz(this._seleccion, voz);
        this._desplegar(false);
        this._refrescar();
    }

    _desplegar(abierto) {
        if (abierto) this._lista.show();
        else this._lista.hide();
        this._refrescar();
    }

    _refrescar() {
        for (const boton of this._botonesIdioma) {
            const elegido = boton._idioma === this._seleccion.idioma;
            boton.label = (elegido ? "● " : "") + boton._texto;
            if (elegido) boton.add_style_pseudo_class("checked");
            else boton.remove_style_pseudo_class("checked");
        }
        this._botonVoz.label = AppletDir.logic.etiquetaDeVoz(this._seleccion.voz)
            + (this._lista.visible ? "  ▴" : "  ▾");
        this._opciones.destroy_all_children();
        for (const voz of [null, ...AppletDir.logic.vocesDelIdioma(this._voces, this._seleccion.idioma)]) {
            const opcion = new St.Button({ label: AppletDir.logic.etiquetaDeVoz(voz), x_align: St.Align.START,
                                           x_fill: false, track_hover: true, can_focus: true,
                                           style: "padding: 4px 8px;" });
            opcion.connect("notify::hover", () =>
                opcion.set_style("padding: 4px 8px;" + (opcion.hover ? " background-color: rgba(128,128,128,0.3);" : "")));
            opcion.connect("clicked", () => this._alElegirVoz(voz));
            this._opciones.add_child(opcion);
        }
        this._miniatura.gicon = Gio.FileIcon.new(Gio.File.new_for_path(this._icono || this._applet.generico));
        this._botonQuitarLogo.reactive = this._icono !== null;
        this._botonPeticiones.label = (this._peticiones ? "☑ " : "☐ ") + "Acepta peticiones del público";
        const muestra = AppletDir.logic.botonMuestra(this._seleccion.voz, this._fase);
        this._botonMuestra.label = muestra.texto;
        this._botonMuestra.reactive = muestra.activo;
    }

    // ▶: la voz elegida dice "Hola, soy … y estás escuchando <nombre>" (`cassette-dj muestra`, después mpv); ■ la corta.
    _alMuestra() {
        if (this._fase === "sonando") {
            this._cortarMuestra();
            return;
        }
        const voz = this._seleccion.voz;
        if (this._fase !== "quieto" || !voz) return;
        const n = ++this._muestra;
        this._error.hide();
        this._fase = "generando";
        this._refrescar();
        const argumentos = AppletDir.logic.argumentosMuestra(voz, this._nombre.get_text());
        this._proceso = this._applet._correr("cassette-dj", argumentos, LIMITE_MUESTRA_SEGUNDOS, (r) => {
            if (n !== this._muestra || this._cerrado) return;
            const ruta = r.error || r.codigo !== 0 ? null : AppletDir.logic.rutaDeMuestra(r.stdout);
            if (!ruta) {
                this._proceso = null;
                this._fase = "quieto";
                this._refrescar();
                const motivo = r.error || (r.codigo !== 0 ? AppletDir.logic.mensajeDeError(r.codigo, r.stdout, r.stderr)
                                                          : "cassette-dj no devolvió el audio");
                this._mostrarError("No pude reproducir la muestra: " + motivo);
                return;
            }
            this._fase = "sonando";
            this._refrescar();
            this._proceso = this._applet._correr("mpv", ["--no-video", "--really-quiet", ruta],
                                                 LIMITE_SONANDO_SEGUNDOS, (s) => {
                if (n !== this._muestra || this._cerrado) return;
                this._proceso = null;
                this._fase = "quieto";
                this._refrescar();
                if (s.error) this._mostrarError("No pude reproducir la muestra: " + s.error);
            });
        });
    }

    // "Examinar…" y "Carpeta…": zenity elige la imagen o la carpeta. Mientras está abierto, el modal suelta el teclado
    // y el mouse y se esconde (si no, la ventana de zenity queda tapada e inalcanzable); al cerrarse, vuelve.
    _elegirConZenity(argumentos, alElegir, errorAlAbrir) {
        this._cortarMuestra();
        this._dialogo.popModal();
        this._dialogo.hide();
        this._applet._correr("zenity", argumentos, LIMITE_EXAMINAR_SEGUNDOS, (r) => {
            if (this._cerrado) return;
            this._dialogo.show();
            this._dialogo.pushModal();
            const ruta = r.error ? null : AppletDir.logic.rutaElegida(r.codigo, r.stdout);
            if (ruta) alElegir(ruta);
            else if (r.error) this._mostrarError(errorAlAbrir + r.error);
            this._refrescar();
        });
    }

    _alExaminar() {
        this._elegirConZenity(AppletDir.logic.argumentosExaminar(), (ruta) => { this._icono = ruta; },
                              "No pude abrir el selector de imágenes: ");
    }

    _alElegirCarpeta() {
        this._elegirConZenity(AppletDir.logic.argumentosCarpeta(), (ruta) => { this._origen.set_text(ruta); },
                              "No pude abrir el selector de carpetas: ");
    }

    _cortarMuestra() {
        this._muestra++;
        if (this._proceso) this._proceso.force_exit();
        this._proceso = null;
        if (this._fase === "quieto") return;
        this._fase = "quieto";
        if (!this._cerrado) this._refrescar();
    }

    _mostrarError(texto) {
        this._error.text = texto;
        this._error.show();
    }

    // Mientras corre `cassette nueva` no se puede tocar nada: lo que se ve es lo que se está creando.
    _ocupado(si) {
        this._cortarMuestra();
        if (si && this._lista.visible) this._desplegar(false);
        this._crear.label = si ? "Creando…" : "Crear";
        // un botón no reactivo tampoco responde a su tecla (Enter, Escape): no hay doble `cassette nueva`
        this._crear.reactive = !si;
        this._cancelar.reactive = !si;
        for (const campo of [this._nombre, this._origen]) {
            campo.reactive = !si;
            campo.clutter_text.editable = !si;
        }
        for (const boton of [this._botonVoz, this._botonMuestra, this._botonExaminar, this._botonQuitarLogo,
                             this._botonPeticiones, this._botonCarpeta, ...this._botonesIdioma, ...this._opciones.get_children()])
            boton.reactive = !si;
        if (!si) this._refrescar();     // el ▶ vuelve a depender de la voz elegida
    }

    // Enter en un campo: el St.Entry se come la tecla y el "default" de Crear no se entera.
    _alEnter() {
        if (this._crear.reactive) this._alCrear();
    }

    _alCrear() {
        const nombre = this._nombre.get_text();
        const origen = this._origen.get_text();
        const falta = AppletDir.logic.faltante(nombre, origen);
        if (falta) {
            this._mostrarError(falta);
            return;
        }
        this._error.hide();
        this._ocupado(true);
        const argumentos = AppletDir.logic.argumentosNueva(nombre, origen, this._seleccion, this._icono,
                                                                  this._peticiones);
        this._applet._correr("cassette", argumentos, LIMITE_NUEVA_SEGUNDOS, (r) => {
            if (!r.error && r.codigo === 0) {
                this._cerrar();
                this._applet._sondear();
                return;
            }
            this._ocupado(false);
            this._mostrarError(r.error || AppletDir.logic.mensajeDeError(r.codigo, r.stdout, r.stderr));
        });
    }
}

// El modal de "Ordenar y borrar emisoras…": las emisoras propias (las de esta PC) con ▲, ▼ y ✕ en cada fila. ▲ y ▼ corren
// `cassette mover`; ✕ pide confirmar en la misma fila y corre `cassette borrar` (los dos reescriben estaciones.json y
// le piden a la radio que relea), y la lista se redibuja.
// Compone un ModalDialog en vez de heredarlo, igual que DialogoEmisora.
class DialogoReordenar {
    constructor(applet) {
        this._applet = applet;
        this._nombres = AppletDir.logic.emisorasPropias(applet.estado).slice();
        this._cerrado = false;
        this._ocupado = false;
        this._confirmando = null;           // la emisora cuya fila pregunta «¿Borrar?»
        this._dialogo = new ModalDialog.ModalDialog({ destroyOnClose: true });
        const caja = this._dialogo.contentLayout;
        caja.set_style("width: 24em; spacing: 8px;");
        caja.add_child(new St.Label({ text: "Ordenar y borrar emisoras", style: "font-weight: bold; font-size: 1.2em;" }));
        this._filas = new St.BoxLayout({ vertical: true, style: "spacing: 2px;" });
        const lista = new St.ScrollView({ hscrollbar_policy: St.PolicyType.NEVER,
                                          vscrollbar_policy: St.PolicyType.AUTOMATIC,
                                          style: "max-height: 22em;" });
        lista.add_actor(this._filas);
        caja.add_child(lista);
        this._error = new St.Label({ style: "color: #e66;" });
        this._error.clutter_text.line_wrap = true;
        this._error.hide();
        caja.add_child(this._error);
        this._dialogo.addButton({ label: "Cerrar", action: () => this._cerrar(), key: Clutter.KEY_Escape,
                                  default: true });
        this._refrescar();
    }

    abrir() {
        this._dialogo.open();
    }

    _cerrar() {
        this._cerrado = true;
        this._dialogo.close();
    }

    _refrescar() {
        this._filas.destroy_all_children();
        if (this._nombres.length === 0) {
            this._filas.add_child(new St.Label({ text: "No hay emisoras (¿la radio está corriendo?)" }));
            return;
        }
        const boton = (texto, activo, alClic) => {
            const b = new St.Button({ label: texto, style_class: "dialog-button", can_focus: true,
                                      reactive: activo && !this._ocupado });
            b.connect("clicked", alClic);
            return b;
        };
        for (const fila of AppletDir.logic.filasReordenar(this._nombres)) {
            const caja = new St.BoxLayout({ style: "spacing: 6px;" });
            if (fila.nombre === this._confirmando) {
                caja.add_child(new St.Label({ text: AppletDir.logic.textoConfirmarBorrado(fila.nombre), x_expand: true,
                                              style: "color: #e66;", y_align: Clutter.ActorAlign.CENTER }));
                caja.add_child(boton("Borrar", true, () => this._borrar(fila.nombre)));
                caja.add_child(boton("Cancelar", true, () => {
                    this._confirmando = null;
                    this._refrescar();
                }));
            } else {
                caja.add_child(new St.Label({ text: fila.nombre, x_expand: true, y_align: Clutter.ActorAlign.CENTER }));
                caja.add_child(boton("▲", fila.sube, () => this._mover(fila.nombre, "arriba")));
                caja.add_child(boton("▼", fila.baja, () => this._mover(fila.nombre, "abajo")));
                caja.add_child(boton("✕", true, () => {
                    this._confirmando = fila.nombre;
                    this._error.hide();
                    this._refrescar();
                }));
            }
            this._filas.add_child(caja);
        }
    }

    _mover(nombre, donde) {
        this._confirmando = null;
        this._correrCassette(AppletDir.logic.argumentosMover(nombre, donde));
    }

    _borrar(nombre) {
        this._confirmando = null;
        this._correrCassette(AppletDir.logic.argumentosBorrar(nombre));
    }

    // Mientras corre el comando (espera el rescan de la radio) y el applet relee el estado, los botones quedan
    // quietos: sin dos pedidos a la vez. La lista no se supone: sale de lo que la radio contesta, haya andado el comando
    // o no (falló, venció el límite, o la radio ordenó distinto de lo esperado).
    _correrCassette(argumentos) {
        if (this._ocupado) return;
        this._ocupado = true;
        this._error.hide();
        this._refrescar();
        this._applet._correr("cassette", argumentos, LIMITE_NUEVA_SEGUNDOS, (r) => {
            const fallo = (r.error || r.codigo !== 0)
                ? (r.error || AppletDir.logic.mensajeDeError(r.codigo, r.stdout, r.stderr)) : null;
            this._applet._sondear(() => {
                if (this._cerrado) return;
                this._ocupado = false;
                this._nombres = AppletDir.logic.emisorasPropias(this._applet.estado).slice();
                if (fallo) {
                    this._error.text = fallo;
                    this._error.show();
                }
                this._refrescar();
            });
        });
    }
}

// --- El dial: la tira de logos estilo GTA 4 (Super+Alt+Espacio) ---

const DIAL_GRANDE = 160;            // el logo de la emisora actual
const DIAL_CHICO = 96;              // los demás
const DIAL_PASO = 120;              // distancia entre los centros de los logos chicos
const DIAL_LADO = 3;                // logos a cada lado de la actual
const DIAL_ANIMACION_MS = 150;
const DIAL_RODILLO_MS = 220;        // lo que tarda en deslizarse la tira al cambiar de cadena
const DIAL_OYENTES_ALTO = 22;       // el renglón con quién más escucha, arriba de cada logo
const DIAL_CIERRE_MS = 8000;        // sin tocar nada, se cierra solo (cuenta desde que suena la música de la emisora)
const DIAL_ESPERA_MAX_MS = 12000;   // mientras sintoniza: lo más que espera la música antes de cerrarse igual
const DIAL_VIGILIA_MS = 300;        // cada cuánto mira si ya suena
const DIAL_AVISO_MS = 2000;         // lo que dura el aviso de "no responde"
const DIAL_PASO_VOLUMEN = 5;
const DIAL_ESCALA = 1;           // tamaño de todo el dial (logos, textos y recuadro); 1 = el diseño original
const DIAL_ALTURA = 0.08;           // el borde de arriba de la tira, en fracción del alto del monitor
const DIAL_ANCHO_TEXTOS = 350;      // ancho fijo del recuadro de los textos (centrado bajo la fila)

// El Clutter de Cinnamon no sabe dar el nombre de una tecla: los que entiende teclaDial, a mano.
function _nombreDeTecla(simbolo) {
    const nombres = { [Clutter.KEY_Left]: "Left", [Clutter.KEY_Right]: "Right", [Clutter.KEY_Up]: "Up",
                      [Clutter.KEY_Down]: "Down", [Clutter.KEY_Escape]: "Escape", [Clutter.KEY_Return]: "Return",
                      [Clutter.KEY_KP_Enter]: "Return", [Clutter.KEY_space]: "space",
                      [Clutter.KEY_s]: "s", [Clutter.KEY_S]: "s",       // saltar el tema
                      // el volumen: + − y RePág/AvPág
                      [Clutter.KEY_plus]: "plus", [Clutter.KEY_KP_Add]: "KP_Add", [Clutter.KEY_minus]: "minus",
                      [Clutter.KEY_KP_Subtract]: "KP_Subtract", [Clutter.KEY_Page_Up]: "Page_Up",
                      [Clutter.KEY_Page_Down]: "Page_Down", [Clutter.KEY_KP_Page_Up]: "Page_Up",
                      [Clutter.KEY_KP_Page_Down]: "Page_Down",
                      // teclado numérico: sin NumLock manda KP_Left/…; con NumLock, los dígitos 4/6/8/2
                      [Clutter.KEY_KP_Left]: "Left", [Clutter.KEY_KP_Right]: "Right", [Clutter.KEY_KP_Up]: "Up",
                      [Clutter.KEY_KP_Down]: "Down", [Clutter.KEY_KP_4]: "Left", [Clutter.KEY_KP_6]: "Right",
                      [Clutter.KEY_KP_8]: "Up", [Clutter.KEY_KP_2]: "Down" };
    return nombres[simbolo] || null;
}

// Centro (en x, relativo al centro de la fila) del logo con desplazamiento `d`.
function _centroDial(d) {
    if (d === 0) return 0;
    const primero = DIAL_GRANDE / 2 + DIAL_CHICO / 2 + 16;
    return Math.sign(d) * (primero + (Math.abs(d) - 1) * DIAL_PASO);
}

// La fila se desvanece hacia los dos costados (un degradado del alfa, de 0 en los bordes a entero en el centro).
function _difuminado() {
    const efecto = new Clutter.ShaderEffect({ shader_type: Clutter.ShaderType.FRAGMENT_SHADER });
    efecto.set_shader_source("uniform sampler2D tex;"
        + " void main() {"
        + "   vec4 c = texture2D(tex, cogl_tex_coord_in[0].st);"
        + "   float x = cogl_tex_coord_in[0].s;"
        + "   cogl_color_out = c * smoothstep(0.0, 0.38, x) * smoothstep(1.0, 0.62, x);"
        + " }");
    efecto.set_uniform_value("tex", 0);
    return efecto;
}

// Compone actores de St sobre Main.uiGroup: un fondo transparente que ocupa la pantalla (toma el teclado y cierra
// con un clic afuera) y la tira centrada a un tercio de alto del monitor principal.
class Dial {
    constructor(applet) {
        this._applet = applet;
        this._cerrado = false;
        this._estado = null;
        this._cadenas = [];             // las del dial (cadenasDelDial): la propia primero, de las demás las que tienen emisoras
        this._i = 0;                    // la cadena que se ve
        this._actual = null;            // la emisora centrada, de esa cadena
        this._numeroPedido = 0;         // número del último pedido de sintonía (para ignorar el error de uno viejo)
        this._numeroRespondido = 0;
        this._pedida = null;            // {usuario, estacion} lo último que se sintonizó (o con lo que se abrió)
        this._recordadas = new Map();   // usuario → la emisora elegida en esa cadena durante esta apertura
        this._filas = new Map();        // i → {actor, logos: Map(nombre → {logo, rotulo, gicon}), lugares: Map}
        this._avisoTimer = 0;
        this._volumen = 0;
        this._muteada = false;          // la radio está prendida pero no se oye en esta PC
        this._alternando = false;       // hay un pedido de mutear/desmutear en curso
        this._saltando = false;         // hay un pedido de saltar el tema en curso
        this._vencimiento = 0;
        this._sintonizando = false;     // se pidió una emisora y todavía no suena
        this._temaAntes = null;
        this._vigilia = 0;
        this._vigiliaTimer = 0;
        this._colaEmisora = AppletDir.logic.crearCola((destino) =>
            applet._sintonizarEn(destino.usuario, destino.estacion, (r) => {
                this._numeroRespondido = destino.numero;
                this._alResponder(r, this._colaEmisora, true);
            }));
        this._colaVolumen = AppletDir.logic.crearCola((valor) =>
            applet._pedir("POST", "/volumen", { valor: valor }, (r) => this._alResponder(r, this._colaVolumen, false)));

        const monitor = Main.layoutManager.primaryMonitor;
        this._fondo = new St.Widget({ reactive: true, x: monitor.x, y: monitor.y,
                                      width: monitor.width, height: monitor.height });
        // sin caja: los logos flotan y solo los textos llevan un recuadro semitransparente
        this._tira = new St.BoxLayout({ vertical: true, reactive: true, style: "spacing: 10px;" });
        // el rodillo: un marco fijo que muestra una sola tira (la de la cadena actual); al cambiar de cadena la tira
        // vieja sale y la nueva entra deslizándose en vertical
        this._fila = new St.Widget({ width: 2 * (_centroDial(DIAL_LADO) + DIAL_CHICO / 2),
                                     height: DIAL_GRANDE + DIAL_OYENTES_ALTO, clip_to_allocation: true });
        this._fila.add_effect(_difuminado());
        this._textos = new St.BoxLayout({ vertical: true, width: DIAL_ANCHO_TEXTOS, x_expand: true,
                                          x_align: Clutter.ActorAlign.CENTER,
                                          style: "background-color: rgba(20, 20, 26, 0.6); border-radius: 18px;"
                                                 + " padding: 10px 24px; spacing: 4px;" });
        // el nombre de la cadena, arriba del de la emisora (solo si hay más de una)
        this._cadena = new St.Label({ style: "font-size: 1.05em; color: rgba(255,255,255,0.7); text-align: center;",
                                      x_expand: true, visible: false });
        // a lo ancho de la tira y centrados: si no, se quedan con la medida del primer texto ("…")
        this._nombre = new St.Label({ style: "font-size: 1.5em; font-weight: bold; color: #fff; text-align: center;",
                                      x_expand: true });
        this._ayuda = new St.Label({ style: "font-size: 1.25em; color: rgba(255,255,255,0.8); text-align: center;",
                                     x_expand: true });
        for (const hijo of [this._cadena, this._nombre, this._ayuda]) this._textos.add_child(hijo);
        this._tira.add_child(this._fila);
        this._tira.add_child(this._textos);
        this._tira.set_pivot_point(0.5, 0);       // achica hacia el centro, sin mover el borde de arriba
        this._tira.set_scale(DIAL_ESCALA, DIAL_ESCALA);
        this._fondo.add_child(this._tira);
        this._fondo.opacity = 0;
        Main.uiGroup.add_child(this._fondo);

        this._fondo.connect("key-press-event", (actor, event) => this._alTecla(event));
        this._fondo.connect("button-press-event", (actor, event) => {
            if (event.get_source() === this._fondo) this.cerrar();
            return Clutter.EVENT_STOP;
        });
        this._tira.connect("scroll-event", (actor, event) => {
            const direccion = event.get_scroll_direction();
            if (direccion === Clutter.ScrollDirection.UP) this._mover(-1);
            else if (direccion === Clutter.ScrollDirection.DOWN) this._mover(+1);
            return Clutter.EVENT_STOP;
        });
        this._modal = Main.pushModal(this._fondo);
        this._fondo.grab_key_focus();
        this._mostrarAviso("…");
        this._fondo.ease({ opacity: 255, duration: DIAL_ANIMACION_MS, mode: Clutter.AnimationMode.EASE_OUT_QUAD });
        this._reiniciarCierre();        // antes de pedir nada: pase lo que pase, se cierra solo

        applet._pedir("GET", "/estado", undefined, (r) => {
            if (this._cerrado) return;
            if (r.codigo !== 200) return this._avisarYCerrar("cassette-fm no responde");
            // con el bus de audio la radio puede estar prendida pero silenciada (monitor_local: false)
            if (r.datos.encendida && r.datos.monitor_local !== false) return this._empezar(r.datos);
            // abrir el dial prende la radio (con el volumen en 0, la API la sube a 50)
            applet._pedir("POST", "/encender", undefined, (e) => {
                if (this._cerrado) return;
                if (e.codigo !== 200)
                    return this._avisarYCerrar(e.datos && e.datos.error ? e.datos.error : "cassette-fm no responde");
                applet._aplicar(e.datos);
                this._empezar(e.datos, () => {
                    // se prendió la radio: el cierre cuenta desde que suena la música
                    this._temaAntes = null;
                    this._sintonizando = true;
                    this._reiniciarCierre();
                    this._vigilarMusica(++this._vigilia);
                });
            });
        });
    }

    // `despues` corre cuando el dial ya tiene sus cadenas (se piden al sitio, y eso puede tardar).
    _empezar(estado, despues) {
        this._applet._pedirCadenas((cadenas) => {
            if (this._cerrado) return;
            this._cadenas = AppletDir.logic.cadenasDelDial(cadenas);
            const inicio = AppletDir.logic.dialInicial(this._cadenas, estado);
            this._estado = estado;
            this._i = inicio.i;
            this._actual = inicio.emisora;
            this._pedida = { usuario: this._cadenas[this._i].usuario, estacion: inicio.emisora };
            this._recordadas.set(this._cadenas[this._i].usuario, inicio.emisora);
            this._volumen = estado.volumen;
            const fila = this._filaDe(this._i);
            fila.actor.set_position(0, 0);
            fila.actor.show();
            this._ubicar(false);
            this._refrescarTextos();
            this._reiniciarCierre();
            if (despues) despues();
        });
    }

    // La tira de la cadena `i` (se arma la primera vez que se entra): una fila de logos, cada uno con un renglón
    // arriba que dice quién más escucha esa emisora.
    _filaDe(i) {
        if (this._filas.has(i)) return this._filas.get(i);
        const actor = new St.Widget({ width: this._fila.width, height: this._fila.height, visible: false });
        const logos = new Map();
        for (const e of this._cadenas[i].emisoras) {
            const gicon = this._gicon(i, e.nombre);
            const logo = new St.Icon({ gicon: gicon, icon_size: DIAL_GRANDE, reactive: true, opacity: 0 });
            if (!AppletDir.logic.disponible(e)) logo.add_effect(new Clutter.DesaturateEffect({ factor: 1.0 }));   // sin Premium: en gris
            logo.set_pivot_point(0.5, 0.5);
            logo.set_y(DIAL_OYENTES_ALTO);
            logo.connect("button-press-event", () => {
                if (this._i === i) this._elegir(e.nombre);
                return Clutter.EVENT_STOP;
            });
            // centrado sobre el logo, y se mueve con él; vacío si nadie más escucha
            const rotulo = new St.Label({ text: AppletDir.logic.rotuloOyentes(e.oyentes), width: DIAL_PASO, opacity: 0,
                                          style: "font-size: 0.9em; color: rgba(255,255,255,0.85); text-align: center;" });
            actor.add_child(logo);
            actor.add_child(rotulo);
            logos.set(e.nombre, { logo: logo, rotulo: rotulo, gicon: gicon });
        }
        const fila = { actor: actor, logos: logos, lugares: new Map() };
        this._fila.add_child(actor);
        this._filas.set(i, fila);
        return fila;
    }

    _gicon(i, nombre) {
        const ruta = AppletDir.logic.rutaLogo(this._cadenas, i, nombre, this._estado ? this._estado.iconos : {},
                                              this._applet._logosBajados, this._applet.generico);
        return Gio.FileIcon.new(Gio.File.new_for_path(ruta));
    }

    // Terminó de bajarse algún logo de las cadenas de los demás (o de las propias): se cambian los que seguían en el
    // genérico.
    logosListos() {
        if (this._cerrado || !this._estado) return;
        for (const [i, fila] of this._filas) {
            for (const [nombre, entrada] of fila.logos) {
                const nuevo = this._gicon(i, nombre);
                if (nuevo.equal(entrada.gicon)) continue;
                entrada.gicon = nuevo;
                entrada.logo.gicon = nuevo;
            }
        }
    }

    // Lleva cada logo de la tira actual a su lugar según la emisora actual; los que dan la vuelta (de un extremo al otro)
    // aparecen sin cruzar la fila.
    _ubicar(animado) {
        const fila = this._filas.get(this._i);
        const nombres = this._cadenas[this._i].emisoras.map((e) => e.nombre);
        const nuevos = new Map(AppletDir.logic.filaDial(nombres, this._actual, DIAL_LADO).map((e) => [e.nombre, e.desplazamiento]));
        const mitad = this._fila.width / 2;
        for (const [nombre, { logo, rotulo }] of fila.logos) {
            const antes = fila.lugares.get(nombre);
            const d = nuevos.get(nombre);
            const visible = d !== undefined;
            const opacidad = !visible ? 0 : d === 0 ? 255 : 210;
            const destino = {
                x: mitad + _centroDial(visible ? d : 0) - DIAL_GRANDE / 2,
                scale_x: d === 0 ? 1 : DIAL_CHICO / DIAL_GRANDE,
                scale_y: d === 0 ? 1 : DIAL_CHICO / DIAL_GRANDE,
                opacity: opacidad,
            };
            // el renglón de los oyentes queda pegado arriba del logo, que achicado se ve más abajo
            const destinoRotulo = {
                x: mitad + _centroDial(visible ? d : 0) - DIAL_PASO / 2,
                y: d === 0 || !visible ? 0 : (DIAL_GRANDE - DIAL_CHICO) / 2,
                opacity: opacidad,
            };
            const salta = antes === undefined || !visible || Math.abs(antes - d) > 1;
            logo.remove_all_transitions();
            rotulo.remove_all_transitions();
            if (!animado || salta) {
                logo.set_position(destino.x, DIAL_OYENTES_ALTO);
                logo.set_scale(destino.scale_x, destino.scale_y);
                rotulo.set_position(destinoRotulo.x, destinoRotulo.y);
                if (animado && visible) {
                    logo.opacity = 0;
                    rotulo.opacity = 0;
                    logo.ease({ opacity: destino.opacity, duration: DIAL_ANIMACION_MS,
                                mode: Clutter.AnimationMode.EASE_OUT_QUAD });
                    rotulo.ease({ opacity: destinoRotulo.opacity, duration: DIAL_ANIMACION_MS,
                                  mode: Clutter.AnimationMode.EASE_OUT_QUAD });
                } else {
                    logo.opacity = destino.opacity;
                    rotulo.opacity = destinoRotulo.opacity;
                }
            } else {
                const ease = { duration: DIAL_ANIMACION_MS, mode: Clutter.AnimationMode.EASE_OUT_QUAD };
                logo.ease(Object.assign({}, ease, destino));
                rotulo.ease(Object.assign({}, ease, destinoRotulo));
            }
            logo.reactive = visible;
        }
        fila.lugares = nuevos;
    }

    _refrescarTextos() {
        this._cadena.visible = this._cadenas.length > 1;
        if (this._cadena.visible) this._cadena.text = AppletDir.logic.rotuloCadena(this._cadenas[this._i], this._i);
        const cadena = this._cadenas[this._i];
        const disponible = AppletDir.logic.emisoraDisponible(cadena, this._actual);
        // "· fuera del aire" si no tiene audio; en gris si esta PC no la puede tocar (y SOLO_PREMIUM abajo)
        this._ponerTexto(this._nombre, AppletDir.logic.nombreDelDial(this._actual, this._estado, this._cadenas[0].usuario,
                                                                     cadena ? cadena.usuario : ""), !disponible);
        this._ponerTexto(this._ayuda, AppletDir.logic.ayudaDelDial(disponible, this._muteada, this._volumen), false);
        this._centrar();
    }

    // El texto de uno de los renglones de abajo: SOLO_PREMIUM no entra en una línea y baja de renglón; `gris`, el nombre
    // de una emisora que no se puede tocar.
    _ponerTexto(label, texto, gris) {
        const largo = texto === AppletDir.logic.SOLO_PREMIUM;
        const esNombre = label === this._nombre;
        label.style = "font-size: " + (largo ? "1em" : esNombre ? "1.5em" : "1.25em") + ";"
                      + (esNombre && !largo ? " font-weight: bold;" : "")
                      + " color: " + (gris ? "#888" : esNombre ? "#fff" : "rgba(255,255,255,0.8)") + "; text-align: center;";
        label.clutter_text.line_wrap = largo;
        label.clutter_text.line_wrap_mode = Pango.WrapMode.WORD_CHAR;
        label.clutter_text.ellipsize = largo ? Pango.EllipsizeMode.NONE : Pango.EllipsizeMode.END;
        label.text = texto;
    }

    _centrar() {
        this._tira.queue_relayout();
        const monitor = Main.layoutManager.primaryMonitor;
        const [, ancho] = this._tira.get_preferred_width(-1);
        const [, alto] = this._tira.get_preferred_height(ancho);
        this._tira.set_position(Math.round((monitor.width - ancho) / 2), Math.round(monitor.height * DIAL_ALTURA));
    }

    _mostrarAviso(texto) {
        this._cadena.visible = false;
        this._ponerTexto(this._nombre, texto, false);
        this._ponerTexto(this._ayuda, " ", false);
        this._centrar();
    }

    // Un aviso que se va solo a los DIAL_AVISO_MS (vuelven los textos de siempre), sin cerrar el dial.
    _avisoPasajero(texto) {
        this._mostrarAviso(texto);
        if (this._avisoTimer) Mainloop.source_remove(this._avisoTimer);
        this._avisoTimer = Mainloop.timeout_add(DIAL_AVISO_MS, () => {
            this._avisoTimer = 0;
            if (!this._cerrado) this._refrescarTextos();
            return false;
        });
        this._reiniciarCierre();
    }

    _avisarYCerrar(texto) {
        this._mostrarAviso(texto);
        this._reiniciarCierre(DIAL_AVISO_MS);
    }

    _reiniciarCierre(ms) {
        // sintonizando, el cierre espera a que suene la música (ver _vigilarMusica); si no, DIAL_CIERRE_MS sin tocar nada
        if (ms === undefined) ms = this._sintonizando ? DIAL_ESPERA_MAX_MS : DIAL_CIERRE_MS;
        if (this._vencimiento) Mainloop.source_remove(this._vencimiento);
        this._vencimiento = Mainloop.timeout_add(ms, () => {
            this._vencimiento = 0;
            this.cerrar();
            return false;
        });
    }

    _alTecla(event) {
        const tecla = _nombreDeTecla(event.get_key_symbol());
        const accion = AppletDir.logic.teclaDial(tecla);
        if (accion === "cerrar" && AppletDir.logic.esEnter(tecla) && this._estado && !this._actualDisponible())
            this._avisoPasajero(AppletDir.logic.SOLO_PREMIUM);      // Enter sobre una que no se puede tocar: el aviso, y no cierra
        else if (accion === "cerrar") this.cerrar();
        else if (accion === "anterior") this._mover(-1);
        else if (accion === "siguiente") this._mover(+1);
        else if (accion === "cadenaAnterior") this._cambiarCadena(-1);
        else if (accion === "cadenaSiguiente") this._cambiarCadena(+1);
        else if (accion === "subir") this._cambiarVolumen(+DIAL_PASO_VOLUMEN);
        else if (accion === "bajar") this._cambiarVolumen(-DIAL_PASO_VOLUMEN);
        else if (accion === "alternar") this._alternar();
        else if (accion === "saltar") this._saltar();
        return Clutter.EVENT_STOP;
    }

    // ¿Se puede sintonizar la emisora centrada? (las de Spotify sin Premium se ven pero no se tocan).
    _actualDisponible() {
        return AppletDir.logic.emisoraDisponible(this._cadenas[this._i], this._actual);
    }

    _mover(paso) {
        if (!this._estado) return;
        const nombres = this._cadenas[this._i].emisoras.map((e) => e.nombre);
        if (nombres.length === 0) return;
        const i = Math.max(0, nombres.indexOf(this._actual));
        this._elegir(nombres[AppletDir.logic.pasoCiclico(nombres.length, i, paso)]);
    }

    // ▲ ▼: la tira de la cadena siguiente (o anterior) entra deslizándose en vertical y la vieja sale; las cadenas dan toda
    // la vuelta, sin tope. Con una sola cadena no hace nada.
    _cambiarCadena(paso) {
        if (!this._estado || this._cadenas.length < 2) return;
        this._reiniciarCierre();
        const vieja = this._i;
        this._recordadas.set(this._cadenas[vieja].usuario, this._actual);
        const j = AppletDir.logic.pasoCiclico(this._cadenas.length, vieja, paso);
        const emisora = AppletDir.logic.emisoraAlEntrar(this._cadenas[j], this._recordadas.get(this._cadenas[j].usuario));
        const alto = this._fila.height;
        const filaVieja = this._filas.get(vieja);
        const filaNueva = this._filaDe(j);
        // si otra ▲ ▼ llega a mitad de camino, la tira que venía entrando sale desde donde está
        filaVieja.actor.remove_all_transitions();
        filaNueva.actor.remove_all_transitions();
        // la nueva empieza afuera (abajo con ▼, arriba con ▲); si todavía se estaba yendo, vuelve desde donde está
        if (!filaNueva.actor.visible) {
            filaNueva.actor.set_position(0, paso * alto);
            filaNueva.actor.show();
        }
        const modo = Clutter.AnimationMode.EASE_OUT_QUAD;
        filaNueva.actor.ease({ y: 0, duration: DIAL_RODILLO_MS, mode: modo });
        // la vieja se oculta al terminar, salvo que mientras tanto se haya vuelto a entrar a ella
        filaVieja.actor.ease({ y: -paso * alto, duration: DIAL_RODILLO_MS, mode: modo,
                               onComplete: () => { if (!this._cerrado && this._i !== vieja) filaVieja.actor.hide(); } });
        this._i = j;
        this._actual = emisora;
        this._ubicar(false);
        this._elegir(emisora);
    }

    // La tira se mueve en el acto; a la radio le llega de a un pedido (con la radio apagada, sintonizar la prende).
    _elegir(nombre) {
        if (!this._estado) return;
        this._reiniciarCierre();
        const usuario = this._cadenas[this._i].usuario;
        const propio = this._cadenas[0].usuario;
        const yaPedida = this._pedida && this._pedida.usuario === usuario && this._pedida.estacion === nombre;
        this._actual = nombre;
        if (nombre !== null) this._recordadas.set(usuario, nombre);
        if (nombre !== null && !this._actualDisponible()) {
            this._ubicar(true);         // se ve (con SOLO_PREMIUM abajo) pero no se sintoniza: la radio sigue con lo que sonaba
            this._refrescarTextos();
            return;
        }
        if (nombre === null || (yaPedida && AppletDir.logic.esLaQueSuena(this._estado, propio, usuario, nombre))) {
            this._ubicar(true);         // ya suena (o la cadena no tiene emisoras): solo se centra
            this._refrescarTextos();
            return;
        }
        this._pedida = { usuario: usuario, estacion: nombre };
        this._temaAntes = this._estado.pista || null;
        this._sintonizando = true;      // el cierre de DIAL_CIERRE_MS cuenta desde que suena la música, no desde que se pide
        this._reiniciarCierre();
        this._ubicar(true);
        this._refrescarTextos();
        this._colaEmisora.pedir({ usuario: usuario, estacion: nombre, numero: ++this._numeroPedido });
    }

    // Barra espaciadora: lo mismo que el clic en el applet o la tecla de pausa (mutea o desmutea). Un pedido a la vez:
    // alternar no es idempotente y dos seguidos se anularían.
    _alternar() {
        if (!this._estado) return;
        this._reiniciarCierre();
        if (this._alternando) return;
        this._alternando = true;
        this._applet._pedir("POST", "/alternar", undefined, (r) => {
            this._alternando = false;
            if (this._cerrado) return;
            if (r.codigo !== 200) return this._avisarYCerrar("cassette-fm no responde");
            this._aplicarEstado(r.datos);
            this._refrescarTextos();
        });
    }

    // Tecla s: corta el tema que suena y pasa al que sigue; el dial no se cierra. Un pedido a la vez (no es idempotente).
    _saltar() {
        if (!this._estado) return;
        this._reiniciarCierre();
        if (this._saltando) return;
        if (!AppletDir.logic.puedeSaltar(this._estado)) return this._avisoPasajero("No hay nada sonando");
        this._saltando = true;
        this._applet._pedir("POST", "/saltar", undefined, (r) => {
            this._saltando = false;
            if (this._cerrado) return;
            if (r.codigo !== 200) return this._avisarYCerrar((r.datos && r.datos.error) || "cassette-fm no responde");
            this._aplicarEstado(r.datos);
            this._refrescarTextos();
        });
    }

    _aplicarEstado(datos) {
        this._applet._aplicar(datos);
        this._estado = Object.assign({}, this._estado, datos, { iconos: this._estado.iconos });
        this._muteada = AppletDir.logic.muteada(datos);
    }

    _cambiarVolumen(delta) {
        if (!this._estado) return;
        this._reiniciarCierre();
        if (delta > 0) this._muteada = false;       // subir el volumen la desmutea (la API la prende)
        const nuevo = Math.max(0, Math.min(100, this._volumen + delta));
        if (nuevo === this._volumen) return;
        this._volumen = nuevo;          // en 0 la API silencia el monitor; subir desde 0 lo prende
        this._refrescarTextos();
        this._colaVolumen.pedir(nuevo);
    }

    _alResponder(r, cola, eraSintonizar) {
        cola.listo();
        if (this._cerrado) return;
        if (r.codigo !== 200) {
            if (eraSintonizar) this._avisarFalla(r);
            return;
        }
        this._aplicarEstado(r.datos);
        this._volumen = AppletDir.logic.volumenTrasRespuesta(this._volumen, r.datos.volumen, eraSintonizar);
        this._refrescarTextos();
        if (eraSintonizar) {
            // una ajena lenta puede haber gastado el cierre desde la elección: vuelve a contar desde que respondió
            this._reiniciarCierre();
            this._vigilarMusica(++this._vigilia);
        }
    }

    // No se pudo sintonizar (una emisora que ya no existe, el sitio caído…): se dice por qué, sin cerrar el dial, y deja
    // de esperar la música.
    _avisarFalla(r) {
        if (this._numeroRespondido !== this._numeroPedido) return;     // ya se pidió otra: el error del viejo no cuenta
        this._sintonizando = false;
        this._vigilia++;
        this._avisoPasajero((r.datos && r.datos.error) || "no pude sintonizarla");
    }

    // Mira cada tanto si ya suena la música de la emisora elegida; entonces sí empieza la cuenta del cierre (DIAL_CIERRE_MS). Cada nueva
    // elección (o el cierre del dial) cancela la vigilia anterior.
    _vigilarMusica(vigilia) {
        if (this._vigiliaTimer) Mainloop.source_remove(this._vigiliaTimer);
        this._vigiliaTimer = 0;
        if (this._cerrado || vigilia !== this._vigilia) return;
        // la última que se pidió: la centrada puede ser una que no se puede tocar (no se pidió)
        this._applet._musicaSonando(this._cadenas[0].usuario, this._pedida.usuario, this._pedida.estacion,
                                    this._temaAntes, (suena) => {
            if (this._cerrado || vigilia !== this._vigilia) return;
            if (suena) {
                this._sintonizando = false;
                this._reiniciarCierre();
            } else {
                this._vigiliaTimer = Mainloop.timeout_add(DIAL_VIGILIA_MS, () => {
                    this._vigiliaTimer = 0;
                    this._vigilarMusica(vigilia);
                    return false;
                });
            }
        });
    }

    cerrar() {
        if (this._cerrado) return;
        this._cerrado = true;
        if (this._vencimiento) Mainloop.source_remove(this._vencimiento);
        this._vencimiento = 0;
        if (this._vigiliaTimer) Mainloop.source_remove(this._vigiliaTimer);
        this._vigiliaTimer = 0;
        if (this._avisoTimer) Mainloop.source_remove(this._avisoTimer);
        this._avisoTimer = 0;
        if (this._modal) Main.popModal(this._fondo);
        this._modal = false;
        if (this._applet._dial === this) this._applet._dial = null;
        this._fondo.ease({ opacity: 0, duration: DIAL_ANIMACION_MS, mode: Clutter.AnimationMode.EASE_OUT_QUAD,
                           onComplete: () => this._fondo.destroy() });
    }
}

function main(metadata, orientation, panelHeight, instanceId) {
    AppletDir = imports.ui.appletManager.applets[UUID];
    return new CassetteApplet(metadata, orientation, panelHeight, instanceId);
}
