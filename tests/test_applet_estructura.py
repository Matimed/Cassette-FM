import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
CARPETA = RAIZ / "applet" / "cassette-fm@cassette-fm"


def _js():
    return (CARPETA / "applet.js").read_text(encoding="utf-8")


def test_metadata_coincide_con_la_carpeta():
    meta = json.loads((CARPETA / "metadata.json").read_text(encoding="utf-8"))
    assert meta["uuid"] == "cassette-fm@cassette-fm" == CARPETA.name
    assert meta["max-instances"] == 1


def test_el_applet_solo_usa_funciones_que_logic_exporta():
    exportadas = set(re.findall(r"[\w]+", re.search(
        r"module\.exports\s*=\s*\{([^}]*)\}", (CARPETA / "logic.js").read_text(encoding="utf-8")).group(1)))
    usadas = set(re.findall(r"AppletDir\.logic\.(\w+)", _js()))
    assert usadas, "applet.js no usa logic.js"
    assert usadas <= exportadas, usadas - exportadas


def test_los_ajustes_del_schema_coinciden_con_los_que_el_applet_enlaza():
    schema = json.loads((CARPETA / "settings-schema.json").read_text(encoding="utf-8"))
    enlazados = set(re.findall(r'settings\.bind\("(\w+)"', _js()))
    assert enlazados == set(schema)
    assert schema["puerto"]["default"] == 7710
    assert schema["mostrar_estacion"]["default"] is True


@pytest.mark.skipif(shutil.which("node") is None, reason="node no está instalado")
def test_applet_js_tiene_sintaxis_valida():
    r = subprocess.run(["node", "--check", str(CARPETA / "applet.js")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_el_applet_no_duplica_la_logica_del_protocolo():
    js = _js()
    assert "HTTP/1.0" not in js and "Content-Length" not in js
    assert "JSON.parse" not in js


def test_la_rueda_se_conecta_a_la_senal_del_actor():
    js = _js()
    # la clase base Applet de Cinnamon 6.4 no llama a on_applet_scrolled: hay que conectar la señal
    assert "scroll-event" in js
    assert "on_applet_scrolled" not in js
    assert "Clutter.ScrollDirection.SMOOTH" in js and "EVENT_PROPAGATE" in js


def test_el_menu_tiene_nueva_emisora_y_corre_cassette_asincrono():
    js = _js()
    assert "Nueva emisora…" in js and "ModalDialog" in js
    assert "Gio.Subprocess" in js and "communicate_utf8_async" in js
    for sincronico in ("spawn_command_line_sync", "communicate_utf8(", ".wait(", "spawn_sync"):
        assert sincronico not in js, sincronico     # el panel nunca se congela


def test_el_modal_no_usa_el_combo_de_cinnamon():
    assert "PopupComboBoxMenuItem" not in _js()     # no funciona dentro de un ModalDialog


def test_el_limite_de_cassette_nueva_cubre_el_rescan_de_la_cli():
    # `cassette nueva` guarda la emisora y después espera el rescan: cortarlo antes la deja guardada sin avisar
    cli = (RAIZ / "src" / "cassette_fm" / "cli.py").read_text(encoding="utf-8")
    rescan = int(re.search(r'"/rescan", timeout=(\d+)', cli).group(1))
    limite = int(re.search(r"LIMITE_NUEVA_SEGUNDOS = (\d+)", _js()).group(1))
    assert limite >= rescan + 60, (limite, rescan)    # más la playlist, la sintonía y el arranque de Python
    assert "LIMITE_NUEVA_SEGUNDOS, (r)" in _js()


def test_enter_en_los_campos_crea():
    # el St.Entry se come el Return: el "default" del botón Crear no se entera
    assert len(re.findall(r'clutter_text\.connect\("activate"', _js())) >= 1
    assert "_alEnter" in _js() and "this._crear.reactive" in _js()


def test_mientras_crea_se_bloquea_todo_el_modal():
    js = _js()
    cuerpo = js[js.index("    _ocupado(si) {"):]
    cuerpo = cuerpo[:cuerpo.index("\n    }\n")]
    for widget in ("this._nombre", "this._origen", "this._botonCarpeta", "this._botonVoz", "this._botonesIdioma", "this._opciones",
                   "this._crear", "this._cancelar"):
        assert widget in cuerpo, widget


def test_el_modal_tiene_muestra_de_voz_y_la_corta():
    js = _js()
    assert "argumentosMuestra" in js and "botonMuestra" in js and "rutaDeMuestra" in js
    assert '"cassette-dj"' in js and '"mpv"' in js
    for donde in ("_cerrar()", "_alElegirVoz(voz)", "_alElegirIdioma(idioma)", "_ocupado(si)"):
        cuerpo = js[js.index("    " + donde + " {"):]
        assert "this._cortarMuestra()" in cuerpo[:cuerpo.index("\n    }\n")], donde


def test_el_modal_elige_el_logo_con_zenity_y_lo_bloquea_al_crear():
    js = _js()
    assert '"zenity"' in js and "argumentosExaminar" in js and "rutaElegida" in js
    cuerpo = js[js.index("    _ocupado(si) {"):]
    cuerpo = cuerpo[:cuerpo.index("\n    }\n")]
    assert "this._botonExaminar" in cuerpo and "this._botonQuitarLogo" in cuerpo


def test_el_modal_tiene_la_casilla_de_peticiones_marcada_y_la_bloquea_al_crear():
    js = _js()
    assert "Acepta peticiones del público" in js
    assert "Si está marcada, lo que encola un oyente suena para todos" in js
    assert "this._peticiones = true" in js                      # marcada por defecto
    assert re.search(r"this\._icono,\s+this\._peticiones\)", js)      # va a `argumentosNueva`
    assert "this._botonPeticiones" in _cuerpo(js, "_ocupado(si)")


def test_el_modal_elige_la_carpeta_con_zenity_igual_que_el_logo():
    js = _js()
    assert "argumentosCarpeta" in js
    for donde in ("_alExaminar()", "_alElegirCarpeta()"):
        assert "this._elegirConZenity(" in _cuerpo(js, donde), donde
    cuerpo = _cuerpo(js, "_elegirConZenity(argumentos, alElegir, errorAlAbrir)")
    assert "this._dialogo.popModal()" in cuerpo and "this._dialogo.hide()" in cuerpo
    assert "this._dialogo.show()" in cuerpo and "this._dialogo.pushModal()" in cuerpo


def _cuerpo(js, firma):
    cuerpo = js[js.index("    " + firma + " {"):]
    return cuerpo[:cuerpo.index("\n    }\n")]


def test_el_dial_tiene_su_atajo_y_lo_suelta_al_quitar_el_applet():
    schema = json.loads((CARPETA / "settings-schema.json").read_text(encoding="utf-8"))
    assert schema["atajo_dial"]["type"] == "keybinding" and schema["atajo_dial"]["default"] == "<Super><Alt>space"
    js = _js()
    assert "Main.keybindingManager.addHotKey(" in js
    quitar = _cuerpo(js, "on_applet_removed_from_panel()")
    assert "Main.keybindingManager.removeHotKey(" in quitar and "this._dial" in quitar


def test_el_dial_siempre_suelta_el_teclado_al_cerrarse():
    js = _js()
    assert js.count("Main.pushModal(") == js.count("Main.popModal(") == 1
    assert "Main.popModal(" in _cuerpo(js, "cerrar()")


def test_el_dial_usa_la_logica_probada():
    js = _js()
    for funcion in ("teclaDial", "filaDial", "crearCola", "ayudaDelDial", "rutaLogo", "cadenasDelDial", "esLaQueSuena"):
        assert f"AppletDir.logic.{funcion}(" in js, funcion


def test_el_dial_no_usa_keyval_name():
    # el Clutter de Cinnamon 6.4 no tiene keyval_name: cada tecla tiraba un TypeError y el dial no respondía
    assert "keyval_name" not in _js() and "Clutter.KEY_Escape" in _js()


def test_el_dial_arma_el_cierre_antes_de_pedir_el_estado():
    js = _js()
    constructor = js[js.index("class Dial {"):]
    constructor = constructor[:constructor.index("\n    }\n")]
    assert constructor.index("this._reiniciarCierre(") < constructor.index('applet._pedir("GET", "/estado"')


def test_pedir_no_se_traga_los_errores_del_callback():
    assert "global.logError(" in _cuerpo(_js(), "_pedirHttp(host, puerto, token, metodo, ruta, cuerpo, callback)")


def test_la_fila_del_dial_se_difumina_hacia_los_costados():
    js = _js()
    assert "Clutter.ShaderEffect" in js and "smoothstep" in js and "this._fila.add_effect(" in js


def test_el_dial_se_cierra_solo_a_los_8_s_y_con_enter():
    js = _js()
    assert "const DIAL_CIERRE_MS = 8000;" in js
    assert "Clutter.KEY_Return" in js and "Clutter.KEY_KP_Enter" in js


def test_el_dial_tiene_una_escala_y_muestra_solo_el_volumen():
    js = _js()
    assert re.search(r"const DIAL_ESCALA = [\d.]+;", js) and "this._tira.set_scale(DIAL_ESCALA, DIAL_ESCALA)" in js
    assert "◀ ▶ emisora" not in js       # sin la línea de ayuda: en ese renglón, solo el volumen



def test_la_barra_de_volumen_del_dial_se_lee_bien():
    js = _js()
    estilo = js[js.index("this._ayuda = new St.Label("):]
    estilo = estilo[:estilo.index("});")]
    assert "font-size: 1.25em" in estilo and "rgba(255,255,255,0.8)" in estilo


def test_el_dial_no_muestra_la_cancion():
    assert "this._pista" not in _js()


def test_el_applet_tiene_los_ajustes_del_modo_remoto():
    schema = json.loads((CARPETA / "settings-schema.json").read_text(encoding="utf-8"))
    assert schema["is_remote"]["type"] == "switch" and schema["is_remote"]["default"] is False
    assert schema["server_url"]["type"] == "entry" and schema["server_url"]["default"] == ""
    assert schema["server_token"]["type"] == "entry" and schema["server_token"]["default"] == ""


def test_el_receptor_viaja_con_el_applet_y_se_corre_con_python3_y_la_clave_por_entorno():
    js = _js()
    assert (CARPETA / "lan_receiver.py").is_file()
    assert "lan_receiver.py" in js and '"python3"' in js
    assert "setenv" in js and "CASSETTE_LAN_TOKEN" in js
    assert "--token" not in js and "Bearer" not in js          # la clave no va por argumentos ni se arma acá


def test_pedir_decide_entre_el_servicio_local_y_la_radio_remota():
    js = _js()
    cuerpo = js[js.index("    _pedir(metodo, ruta, cuerpo, callback) {"):]
    cuerpo = cuerpo[:cuerpo.index("\n    }\n")]
    assert "this.is_remote" in cuerpo and "_pedirRemoto" in cuerpo


def test_en_modo_remoto_no_se_ofrece_nueva_emisora():
    js = _js()
    menu = js[js.index("    _reconstruirMenu() {"):]
    menu = menu[:menu.index("\n    }\n")]
    assert "this.is_remote" in menu and "Nueva emisora…" in menu
    assert menu.index("this.is_remote") < menu.index("Nueva emisora…")


def test_en_modo_remoto_los_logos_se_bajan_con_el_receptor_cuando_cambia_la_lista_y_no_antes():
    js = _js()
    assert '"icons"' in js and "parsearIconos" in js and "_iconosLocales" in js
    cuerpo = js[js.index("    _actualizarIconos("):]
    cuerpo = cuerpo[:cuerpo.index("\n    }\n")]
    assert "_firmaIconos" in cuerpo and "_iconosReintento" in cuerpo    # solo si cambió, y sin martillar si falla


def test_al_cambiar_o_apagar_el_modo_remoto_se_corta_la_escucha_y_al_quitar_el_applet_tambien():
    js = _js()
    cambio = js[js.index("    _alCambiarRemoto() {"):]
    cambio = cambio[:cambio.index("\n    }\n")]
    assert '"off"' in cambio and "_receptor.escuchando" in cambio
    quitado = js[js.index("    on_applet_removed_from_panel() {"):]
    quitado = quitado[:quitado.index("\n    }\n")]
    assert "this.is_remote" in quitado and '"off"' in quitado


def test_el_dial_entiende_las_flechas_del_teclado_numerico():
    js = _js()
    cuerpo = js[js.index("function _nombreDeTecla"):]
    cuerpo = cuerpo[:cuerpo.index("\n}\n")]
    # con NumLock apagado el teclado numérico manda KP_Left/KP_Right/KP_Up/KP_Down; con NumLock prendido, 4/6/8/2
    for tecla, nombre in (("KP_Left", "Left"), ("KP_Right", "Right"), ("KP_Up", "Up"), ("KP_Down", "Down"),
                          ("KP_4", "Left"), ("KP_6", "Right"), ("KP_8", "Up"), ("KP_2", "Down")):
        assert re.search(rf'\[Clutter\.KEY_{tecla}\]: "{nombre}"', cuerpo), tecla


def test_al_cambiar_de_emisora_en_modo_remoto_se_vuelve_al_vivo_con_un_resync_con_espera():
    js = _js()
    assert '"resync"' in js and "_resincronizar" in js
    cuerpo = js[js.index("    _resincronizar() {"):]
    cuerpo = cuerpo[:cuerpo.index("\n    }\n")]
    # solo si se está escuchando, y con una espera que se reinicia si llega otro cambio (el dial pasa de a varias)
    assert "_receptor.escuchando" in cuerpo and "source_remove" in cuerpo and "timeout_add" in cuerpo
    pedir = js[js.index("    _pedirRemoto("):]
    pedir = pedir[:pedir.index("\n    }\n")]
    assert "_resincronizar()" in pedir


def test_el_cierre_del_dial_cuenta_desde_que_suena_la_musica_y_no_desde_que_se_pide():
    js = _js()
    assert "DIAL_ESPERA_MAX_MS" in js and "_vigilarMusica" in js and "_sintonizando" in js
    cierre = js[js.index("    _reiniciarCierre("):]
    cierre = cierre[:cierre.index("\n    }\n")]
    assert "_sintonizando" in cierre and "DIAL_ESPERA_MAX_MS" in cierre      # mientras sintoniza, una espera larga
    elegir = js[js.index("    _elegir(nombre) {"):]
    elegir = elegir[:elegir.index("\n    }\n")]
    assert "_sintonizando = true" in elegir
    responder = js[js.index("    _alResponder(r, cola, eraSintonizar) {"):]
    responder = responder[:responder.index("\n    }\n")]
    assert "_vigilarMusica(" in responder
    vigilar = js[js.index("    _vigilarMusica("):]
    vigilar = vigilar[:vigilar.index("\n    }\n")]
    assert "_sintonizando = false" in vigilar and "_reiniciarCierre()" in vigilar    # y entonces sí, los 3 s


def test_en_modo_remoto_la_musica_suena_cuando_termina_el_resync():
    js = _js()
    cuerpo = js[js.index("    _musicaSonando("):]
    cuerpo = cuerpo[:cuerpo.index("\n    }\n")]
    assert "this.is_remote" in cuerpo and "_resync" in cuerpo and "musicaSonando(" in cuerpo


def test_icono_del_applet_es_el_casete_blanco_y_las_barras_son_de_puntos():
    js = (CARPETA / "applet.js").read_text(encoding="utf-8")
    assert 'set_applet_icon_path(metadata.path + "/casete-panel.png")' in js and "audio-x-generic-symbolic" not in js
    for archivo in ("icon.png", "casete-panel.png"):
        assert (CARPETA / archivo).read_bytes()[:4] == b"\x89PNG"
    # con la radio prendida el ícono se cambia por las barras, que se dibujan con Cairo y se animan con un temporizador
    assert "AppletDir.puntos.modo(" in js and "AppletDir.puntos.alturas(" in js and "St.DrawingArea" in js
    assert "_animacionBarras" in js and js.count("Mainloop.source_remove(this._animacionBarras)") >= 2   # al apagar y al sacar el applet
    assert (CARPETA / "puntos.js").exists()


# --- radio por oyentes: sin "Apagar", el clic levanta el servicio caído y el modo remoto prende su receptor ---

def test_el_menu_ya_no_tiene_apagar():
    js = _js()
    assert '"/apagar"' not in js and 'PopupMenuItem("Apagar")' not in js


def test_el_clic_con_el_servicio_caido_corre_cassette_on():
    js = _js()
    cuerpo = js[js.index("    _accion(ruta, cuerpo) {"):]
    cuerpo = cuerpo[:cuerpo.index("\n    }\n")]
    assert '"/alternar"' in cuerpo and "r.codigo === 0" in cuerpo and "!this.is_remote" in cuerpo
    assert '"cassette"' in cuerpo and '["on"]' in cuerpo


def test_el_modo_remoto_corre_el_despues_del_plan():
    js = _js()
    cuerpo = js[js.index("    _pedirRemoto("):]
    cuerpo = cuerpo[:cuerpo.index("\n    }\n")]
    assert "plan.despues" in cuerpo and "_correrReceptor(plan.despues" in cuerpo


def test_el_modo_remoto_actualiza_escuchando_tras_un_volumen():
    js = _js()
    cuerpo = js[js.index("    _pedirRemoto("):]
    cuerpo = cuerpo[:cuerpo.index("\n    }\n")]
    assert "AppletDir.logic.receptorTrasVolumen(" in cuerpo


def _funcion(js, firma):
    """El cuerpo de un método de la clase (hasta el siguiente cierre a cuatro espacios)."""
    cuerpo = js[js.index(firma):]
    return cuerpo[:cuerpo.index("\n    }\n")]


def test_el_pedido_http_usa_el_timeout_de_la_logica():
    js = _js()
    assert "timeoutDe(" in js
    assert not re.search(r"\bTIMEOUT_MS\b", js)     # el vencimiento ya no es una constante fija del applet


def test_el_menu_arma_submenus_por_cadena():
    js = _js()
    assert "PopupSubMenuMenuItem" in js and "menuCadenas(" in js and '"/api/sintonizar"' in js
    menu = _funcion(js, "    _reconstruirMenu() {")
    assert "PopupSubMenuMenuItem" in menu and "menuCadenas(" in menu and "_sintonizarEn(" in menu


def test_el_menu_pide_las_cadenas_al_abrirse():
    js = _js()
    assert '"open-state-changed"' in js and "_pedirCadenas(" in js
    assert "_applet_context_menu.connect(\"open-state-changed\"" in js


def test_los_logos_de_las_cadenas_los_baja_el_receptor():
    js = _js()
    cuerpo = _funcion(js, "    _actualizarLogos(")
    assert '"logos"' in cuerpo and "CASSETTE_LAN_URL" in cuerpo and "firmaLogos(" in cuerpo
    assert "_logosReintento" in cuerpo and "ICONOS_REINTENTO_MS" in cuerpo      # sin martillar si falla
    assert "http://127.0.0.1:" in cuerpo                                         # en local, el servicio de esta PC


def test_el_remoto_manda_el_cuerpo_y_devuelve_las_cadenas_crudas():
    js = _js()
    cuerpo = _funcion(js, "    _pedirRemoto(")
    assert "plan.cuerpo" in cuerpo
    rama = cuerpo[cuerpo.index('plan.ruta === "/api/cadenas"'):]
    rama = rama[:rama.index("} else")]
    assert "callback" in rama and "responder" not in rama      # las cadenas vuelven tal cual, no como un estado
    # un sintonizar que falla vuelve al applet con su {error} y recién después se refresca el estado
    falla = cuerpo[cuerpo.index('plan.ruta === "/api/sintonizar"'):]
    assert falla.index("callback(r)") < falla.index('"/status"')


def _dial(js):
    return js[js.index("class Dial {"):]


def test_el_dial_cambia_de_cadena_con_las_flechas_verticales():
    js = _js()
    dial = _dial(js)
    assert '"cadenaSiguiente"' in dial and '"cadenaAnterior"' in dial
    assert "AppletDir.logic.pasoCiclico(" in dial and "AppletDir.logic.dialInicial(" in dial
    assert "AppletDir.logic.emisoraAlEntrar(" in dial and "AppletDir.logic.cadenasDelDial(" in dial
    # el rodillo: la tira nueva entra y la vieja sale deslizándose en vertical, con una transición corta
    assert re.search(r"const DIAL_RODILLO_MS = 220;", js) and re.search(r"const DIAL_OYENTES_ALTO = 22;", js)
    cuerpo = _funcion(js, "    _cambiarCadena(paso) {")
    assert "DIAL_RODILLO_MS" in cuerpo and "remove_all_transitions" in cuerpo and "this._cadenas.length < 2" in cuerpo
    assert "this._elegir(" in cuerpo


def test_el_dial_entiende_mas_menos_y_repag_avpag():
    js = _js()
    cuerpo = js[js.index("function _nombreDeTecla"):]
    cuerpo = cuerpo[:cuerpo.index("\n}\n")]
    for tecla, nombre in (("plus", "plus"), ("KP_Add", "KP_Add"), ("minus", "minus"), ("KP_Subtract", "KP_Subtract"),
                          ("Page_Up", "Page_Up"), ("Page_Down", "Page_Down")):
        assert re.search(rf'\[Clutter\.KEY_{tecla}\]: "{nombre}"', cuerpo), tecla


def test_el_dial_muestra_cadena_y_oyentes():
    dial = _dial(_js())
    assert "AppletDir.logic.rotuloCadena(" in dial and "AppletDir.logic.rotuloOyentes(" in dial
    assert "rgba(255,255,255,0.85)" in dial and "font-size: 1.05em" in dial


def test_el_dial_sintoniza_con_usuario():
    dial = _dial(_js())
    assert "applet._sintonizarEn(" in dial       # POST /api/sintonizar {usuario, estacion}, con el timeout largo
    assert '"/sintonizar"' not in dial
    assert "esLaQueSuena(" in _funcion(_js(), "    _elegir(nombre) {")


def test_el_dial_avisa_por_que_no_pudo_sintonizar_y_sigue_abierto():
    js = _js()
    responder = _funcion(js, "    _alResponder(r, cola, eraSintonizar) {")
    assert "_avisarFalla(r)" in responder and "this.cerrar()" not in responder and "_avisarYCerrar" not in responder
    falla = _funcion(js, "    _avisarFalla(r) {")
    assert "r.datos.error" in falla and "no pude sintonizarla" in falla and "_avisoPasajero(" in falla
    assert "_sintonizando = false" in falla                                       # deja de esperar la música
    pasajero = _funcion(js, "    _avisoPasajero(texto) {")
    assert "DIAL_AVISO_MS" in pasajero and "_reiniciarCierre()" in pasajero       # sigue abierto y el aviso se va solo


def test_la_musica_sonando_compara_tambien_la_cadena():
    js = _js()
    cuerpo = _funcion(js, "    _musicaSonando(")
    assert "_musicaSonando(propio, usuario, estacion, pistaAntes, callback)" in cuerpo
    assert "AppletDir.logic.musicaSonando(r.datos, propio, usuario, estacion, pistaAntes)" in cuerpo
    assert "_cadenas[0].usuario" in _funcion(js, "    _vigilarMusica(vigilia) {")


def test_el_dial_cambia_los_logos_cuando_terminan_de_bajarse():
    js = _js()
    assert "logosListos()" in _funcion(js, "    _actualizarLogos(")
    assert "    logosListos() {" in js


def test_sintonizar_avisa_si_falla_y_no_hay_dial_abierto():
    cuerpo = _funcion(_js(), "    _sintonizarEn(usuario, estacion, callback) {")
    assert "!this._dial" in cuerpo and "Main.notify(" in cuerpo
    assert "!callback" not in cuerpo      # con callback también: el dial pudo cerrarse antes de que vuelva el error


def test_el_get_de_refresco_remoto_no_manda_cuerpo():
    cuerpo = _funcion(_js(), "    _pedirRemoto(")
    assert 'm === "POST" ? plan.cuerpo : undefined' in cuerpo


def test_el_rodillo_no_toca_actores_destruidos_y_la_falla_vieja_se_ignora():
    js = _js()
    cuerpo = _funcion(js, "    _cambiarCadena(paso) {")
    assert "!this._cerrado && this._i !== vieja" in cuerpo
    falla = _funcion(js, "    _avisarFalla(r) {")
    assert "_numeroRespondido !== this._numeroPedido" in falla      # hay un pedido más nuevo: se ignora el error viejo


def test_sintonizar_usa_el_pedido_de_la_logica_para_que_ande_con_un_servicio_viejo():
    cuerpo = _funcion(_js(), "    _sintonizarEn(usuario, estacion, callback) {")
    assert "AppletDir.logic.pedidoSintonizar(" in cuerpo
    assert '"/api/sintonizar"' not in cuerpo


def test_al_responder_la_sintonia_el_dial_rearma_el_cierre():
    cuerpo = _funcion(_js(), "    _alResponder(r, cola, eraSintonizar) {")
    sintonia = cuerpo[cuerpo.index("if (eraSintonizar) {"):]
    assert "this._reiniciarCierre()" in sintonia and "_vigilarMusica(" in sintonia


def test_los_logos_no_se_bajan_superpuestos_y_lo_viejo_se_descarta():
    cuerpo = _funcion(_js(), "    _actualizarLogos(")
    assert "_logosEnCurso" in cuerpo and "_logosPendiente" in cuerpo
    assert "firma === this._firmaLogos" in cuerpo         # una respuesta de otra firma no pisa _logosBajados


def test_al_quitar_el_applet_lo_que_vuelve_despues_no_toca_nada():
    js = _js()
    assert "this._quitado = true" in _funcion(js, "    on_applet_removed_from_panel() {")
    for firma in ("    _aplicar(estado) {", "    _reconstruirMenu() {", "    _sondear(alTerminar) {", "    _pedirCadenas(callback) {",
                  "    _sintonizarEn(usuario, estacion, callback) {", "    _actualizarLogos(cadenas, alListo) {",
                  "    _accion(ruta, cuerpo) {"):
        assert "this._quitado" in _funcion(js, firma), firma


def test_los_comentarios_del_cierre_no_dicen_3_s():
    assert not re.search(r"\b3 s\b", _js())


def test_el_dial_y_el_menu_no_sintonizan_las_emisoras_sin_premium():
    js = _js()
    elegir = _funcion(js, "    _elegir(nombre) {")
    assert "_actualDisponible()" in elegir and elegir.index("_actualDisponible()") < elegir.index("this._colaEmisora.pedir")
    tecla = _funcion(js, "    _alTecla(event) {")
    assert "esEnter(" in tecla and "SOLO_PREMIUM" in tecla and "_avisoPasajero(" in tecla
    assert "DesaturateEffect" in _funcion(js, "    _filaDe(i) {")                 # el logo en gris
    assert "AppletDir.logic.SOLO_PREMIUM" in js and "Main.notify(" in js         # el aviso del menú
    musica = _funcion(js, "    _vigilarMusica(vigilia) {")
    assert "this._pedida" in musica                                              # vigila la pedida, no la centrada
