"""La lógica de la web (`web/social.js`, sin DOM) se prueba con `node --test`; acá se engancha a la suite de Python."""
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "web"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="sin node no se prueba la web")


def test_la_logica_de_la_web_pasa_sus_pruebas():
    r = subprocess.run(["node", "--test", str(WEB / "tests")], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1000:]


def test_el_script_de_la_pagina_es_un_modulo_valido(tmp_path):
    html = (WEB / "index.html").read_text(encoding="utf-8")
    partes = html.split('<script type="module">')
    assert len(partes) == 2, "index.html tiene que tener un único <script type=\"module\">"
    codigo = partes[1].split("</script>")[0]
    assert 'from "/web/social.js"' in codigo
    archivo = tmp_path / "pagina.mjs"
    archivo.write_text(codigo, encoding="utf-8")
    r = subprocess.run(["node", "--check", str(archivo)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-3000:]


def test_la_web_nunca_pinta_con_innerhtml_lo_que_viene_de_la_pc():
    """Un nombre de carpeta o un alias de voz puede traer `<img onerror=…>`: se pinta con `textContent` y `option.text`.
    El único `innerHTML` de la página es el del botón de tocar, con un texto fijo."""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    social = (WEB / "social.js").read_text(encoding="utf-8")
    usos = [linea.strip() for linea in html.splitlines() if "innerHTML" in linea or "insertAdjacentHTML" in linea
            or "outerHTML" in linea or "document.write" in linea]
    assert len(usos) == 1 and usos[0].startswith('$("tocar").innerHTML = `<svg class="i"><use href="#${escuchando'), usos
    assert not any(palabra in social for palabra in ("innerHTML", "insertAdjacentHTML", "outerHTML", "eval(", "new Function"))
    nueva = html[html.index("function opcion("):html.index("function cerrarNueva")]
    assert "o.text = texto" in nueva and "textContent" in nueva and "innerHTML" not in nueva


def test_la_pagina_arma_el_audio_directo_y_cae_al_stream():
    """El audio directo (WebRTC) no puede romper el stream ni pintar lo que viene de afuera con HTML."""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for pieza in ('"/api/webrtc/ice"', '"/api/webrtc"', 'direction: "recvonly"', "conStereo(oferta.sdp)", "esperarCandidatos(pc,",
                  "PLAZO_DIRECTO = 8000", "TOPE_CANDIDATOS = 3000", "usarWebrtc(radioDe()", "crearVigia(8000)", "function reconectar()"):
        assert pieza in html, pieza
    assert "WEBRTC_EN_IOS = false" in (WEB / "social.js").read_text(encoding="utf-8")
    # el vigía del stream no vigila lo directo
    assert 'via === "sitio" && !sinAudio' in html
    # el indicador se pinta con textContent
    assert '$("via-menu").textContent' in html and "innerHTML" not in html[html.index("function ponerVia"):html.index("function abrirStream")]
    # el service worker no cachea ni intercepta nada: la señalización y el audio no pasan por él
    sw = (WEB / "sw.js").read_text(encoding="utf-8")
    assert "caches" not in sw and "respondWith" not in sw


def test_el_modo_invitado_solo_va_por_webrtc_y_por_relevo_y_corta_con_el_401():
    """Un invitado nunca abre el stream del sitio (le da 403), arma la conexión solo por relevo, reintenta con un único
    temporizador y deja de hacerlo cuando el sitio dice que la invitación terminó. Nada de la invitación va a localStorage."""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert 'iceTransportPolicy: "relay"' in html
    abrir = html[html.index("function abrirStream()"):html.index("function cerrarStream()")]
    assert "if (invitado) return;" in abrir
    assert "if (invitado) { reconectarInvitado(); return; }" in html[html.index("function caerAlStream()"):html.index("async function abrirDirecto()")]
    assert "esperaReintento(intentoInv++)" in html and html.count("timerReintentoInv = setTimeout") == 1
    assert "clearTimeout(timerReintentoInv)" in html[html.index("function cerrarDirecto()"):html.index("// Lo directo no se pudo")]
    assert 'error === "la invitación terminó"' in html and "invitacionTermino" in html
    # lo del invitado se pinta con textContent y no se guarda: ni la invitación ni su link pasan por localStorage
    assert "innerHTML" not in html[html.index("function pintarInvitado()"):html.index("function iniciarSocial()")]
    assert not [l for l in html.splitlines() if "guardar(" in l and ("invitado" in l or "invitacion" in l.lower() or "link" in l.lower())]
    assert "invitado" in (WEB / "social.js").read_text(encoding="utf-8").split("RESERVADOS = new Set(")[1].split(")")[0]


def test_el_centro_de_conexiones_pinta_con_textcontent_y_no_guarda_el_link():
    """El nombre de una invitación lo escribió una persona: textContent. El link se ve una vez, en un campo de solo lectura, y
    se borra al cerrar; no va a localStorage, a la URL ni a un aviso. El refresco usa un único temporizador."""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    centro = html[html.index("/* ---------- conexiones: invitar, ver y cortar"):html.index("/* ---------- nueva emisora")]
    centro = "\n".join(l for l in centro.splitlines() if not l.lstrip().startswith("//"))
    assert "innerHTML" not in centro and "insertAdjacentHTML" not in centro
    assert "guardar(" not in centro and "localStorage" not in centro and "history." not in centro and "location" not in centro
    assert "aviso(" in centro and not [l for l in centro.splitlines() if "aviso(" in l and "link" in l.lower() and "copiado" not in l.lower() and "copialo" not in l.lower()]
    assert centro.count("timerConexiones = setTimeout") == 1 and "clearTimeout(timerConexiones)" in centro
    assert 'id="inv-link" type="text" readonly' in html
    assert '$("inv-link").value = ""' in centro
    assert "¿Cortar «" in centro and "Quien esté escuchando se desconecta." in centro


def test_el_link_de_la_invitacion_no_sobrevive_al_cerrar_ni_a_cambiar_de_vista_y_la_lista_no_se_pisa():
    """El link vive solo en la vista `link`: al pasar a otra vista se borra, y si el centro se cerró mientras se creaba la
    invitación no se muestra (quedaría en un campo oculto). Una respuesta vieja de la lista no pisa a una más nueva, y al
    terminar de ver el link la lista se pide de nuevo (la nueva puede no haber entrado si había un refresco en vuelo)."""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    centro = html[html.index("/* ---------- conexiones: invitar, ver y cortar"):html.index("/* ---------- nueva emisora")]
    ver = centro[centro.index("function verConexiones("):centro.index("function pintarConexiones(")]
    assert 'vista !== "link"' in ver and '$("inv-link").value = ""' in ver
    crear = centro[centro.index("async function crearInvitacion("):centro.index("async function copiarLinkInvitacion(")]
    assert '$("conexiones").hidden' in crear[:crear.index('$("inv-link").value = link')]
    cargar = centro[centro.index("async function cargarConexiones("):centro.index("// Se refresca cada 10 s")]
    assert "secuenciaLista" in cargar
    assert "cargarConexiones()" in centro[centro.index('$("inv-listo").onclick'):]


def test_el_switch_de_mutear_al_locutor_esta_en_el_menu_y_solo_es_de_la_cuenta():
    """El switch del menú (debajo de «Instalar app») manda `POST /api/locutor` a la PC mostrada, se oculta a los invitados y,
    si la PC lo rechaza, vuelve a lo que dice su estado."""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    menu = html[html.index('<div id="menu"'):html.index('<section id="entrar"')]
    assert ('<div id="bloque-locutor" hidden><label class="casilla switch" id="locutor-menu">Mutear locutor '
            '<input id="locutor-muteado" type="checkbox" role="switch"></label><hr></div>') in menu
    orden = [menu.index(f'id="{i}"') for i in ("bloque-instalar", "bloque-locutor", "conexiones-menu", "sumar-menu", "nueva-menu",
                                                 "pcs", "trafico-menu", "piezas-menu", "salir-menu")]
    assert orden == sorted(orden)
    assert 'import { puedeMutear, locutorMuteado, cuerpoLocutor } from "/web/locutor.js"' in html
    assert 'conPc("/api/locutor", pcDe())' in html
    assert "body.invitado #bloque-locutor" in html and "!invitado && puedeMutear(estado)" in html
    assert (WEB / "locutor.js").is_file()


def test_en_escritorio_solo_quedan_play_saltar_y_volumen():
    """Todo lo demás va en el menú de la ruedita; play en el centro exacto de la barra y saltar a su derecha."""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    barra = html[html.index('<div id="barra">'):html.index('<audio id="audio"')]
    assert barra.count("<button") == 2 and 'id="tocar"' in barra and 'id="saltar-barra"' in barra
    assert barra.index("<span></span>") < barra.index('id="tocar"') < barra.index('id="saltar-barra"')
    assert "grid-template-columns: 1fr auto 1fr" in html
    for ido in ("anterior", "siguiente", "cal-web", "via", "conexiones-btn", "sumar-btn", "nueva-btn", "salir", "trafico-pie", "piezas-pie"):
        assert f'id="{ido}"' not in html, ido
    assert 'href="#i-engranaje"' in html[html.index('<button id="menu-btn"'):]
