"""De punta a punta: la PC se registra y publica su cadena en el sitio de verdad (en un hilo), la web entra con el link y
escucha, y el sitio reiniciado sobre el mismo almacén no pierde nada. Más lo que se promete de la página
(`relay/web/index.html`): sin clave, instalable como app y con sus mensajes."""
import http.client
import json
import logging
import time
import urllib.parse

import pytest

from ayudas_relay import (AJUSTES_RAPIDOS, CADENAS, CODIGO, CUENTAS, RECEPTORES, RelayEnHilo, abrir_link, agenda, cadena, cookie_de,
                          emisora, esperar, pc_en_linea, recibir_tipo, registrar, tema)
from cassette_fm import cuenta
from cassette_fm.config import Rutas
from cassette_fm.puente_sitio import PuenteSitio
from test_puente_sitio import Codificadores
from test_relay_puente_sitio import EsperaCorta, RadioFalsa, dj_de


def _puente(relay, rutas, radio, **kw):
    """El puente de esta PC, armado como `servicio.iniciar_sitio` con lo que guardó `cuenta.registrar`."""
    local, token = cuenta.leer(rutas)
    p = PuenteSitio(radio, kw.pop("difusores", None), relay.url, lambda: token, local.publica, dj_de,
                    espera=EsperaCorta(), intervalo_publicacion=0.1, entre_cadenas=0.3, usuario=local.usuario,
                    **kw)
    p.iniciar()
    return p


def _receptor_en_linea(relay, usuario):
    cuenta_id = relay.en_loop(lambda: relay.app[CUENTAS].por_usuario(usuario).id)
    return any(r.en_linea and r.estado is not None for r in relay.en_loop(lambda: relay.app[RECEPTORES].de_cuenta(cuenta_id)))


def test_punta_a_punta_registro_publicacion_y_escucha(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)          # que el token no aparezca ni en lo que se registra solo en modo debug
    rutas = Rutas(config=tmp_path / "config.toml", estado=tmp_path / "estado.json", cache=tmp_path / "cache.json",
                  runtime=tmp_path / "run")
    relay = RelayEnHilo(**AJUSTES_RAPIDOS)
    relay2 = puente = puente2 = None
    try:
        # la PC se registra en el sitio (alta con el código del grupo) y conecta su puente
        local = cuenta.registrar(relay.url, CODIGO, "ana", "Ana", "escritorio", rutas)
        assert local.usuario == "ana" and local.publica
        token = cuenta.leer(rutas)[1]
        radio, gst = RadioFalsa(), Codificadores()
        puente = _puente(relay, rutas, radio, difusores=gst.registro())
        cuenta_id = relay.en_loop(lambda: relay.app[CUENTAS].por_usuario("ana").id)
        assert esperar(lambda: relay.en_loop(lambda: relay.app[CADENAS].nombres_de(cuenta_id)) == ["Rock", "Más Jazz"])
        assert esperar(lambda: _receptor_en_linea(relay, "ana"))          # la de carpeta no se publica: son dos

        # la PC pide el link, el navegador lo abre (la página con su botón) y queda con la cookie
        link = cuenta.pedir_link_web(rutas)
        token_link = urllib.parse.urlsplit(link).path.rsplit("/", 1)[1]
        assert link == f"{relay.url}/entrar/{token_link}"
        status, headers, cuerpo = relay.pedir("GET", f"/entrar/{token_link}")
        assert status == 200 and token_link.encode() in cuerpo
        status, headers, _ = abrir_link(relay, token_link)
        assert status == 303 and headers["Location"] == "/"
        sesion = {"Cookie": cookie_de(headers)}
        assert abrir_link(relay, token_link)[1]["Location"] == "/?entrar=vencido"     # el link sirvió una sola vez

        # la web ve el receptor en línea y manda al dial de la radio
        status, _, cuerpo = relay.pedir("GET", "/api/estado", headers=sesion)
        estado = json.loads(cuerpo)
        assert status == 200 and estado["usuario"] == "ana" and estado["nombre"] == "Ana"
        assert estado["receptor"]["nombre"] == "escritorio" and estado["receptor"]["en_linea"]
        assert estado["receptor"]["radio"]["estaciones"] == ["Rock", "Carpeta", "Más Jazz"]
        assert [(r["nombre"], r["en_linea"]) for r in estado["receptores"]] == [("escritorio", True)]
        status, _, cuerpo = relay.pedir("POST", "/api/sintonizar", {"estacion": "Más Jazz"}, sesion)
        assert (status, json.loads(cuerpo)) == (200, {"ok": True})
        assert radio.ordenes == [("sintonizar", "Más Jazz", False)]
        assert esperar(lambda: json.loads(relay.pedir("GET", "/api/estado", headers=sesion)[2])
                       ["receptor"]["radio"]["estacion"] == "Más Jazz")

        # y escucha el audio que sube el difusor de la PC
        conexion = http.client.HTTPConnection("127.0.0.1", relay.puerto, timeout=5)
        conexion.request("GET", "/api/escuchar?calidad=64", headers=sesion)
        r = conexion.getresponse()
        try:
            assert r.status == 200 and r.headers["Content-Type"] == "audio/mpeg"
            assert esperar(lambda: bool(gst.de(64)))
            gst.de(64)[0].emitir(b"x" * 1000)
            assert r.read(1000) == b"x" * 1000
        finally:
            conexion.close()

        # el sitio se reinicia sobre el mismo almacén: la cadena sigue y la PC no la vuelve a subir
        puente.cerrar()
        puente = None
        almacen = relay.almacen
        relay.cerrar()
        relay = None
        relay2 = RelayEnHilo(almacen=almacen, **AJUSTES_RAPIDOS)
        assert relay2.en_loop(lambda: relay2.app[CADENAS].nombres_de(cuenta_id)) == ["Rock", "Más Jazz"]
        subidas = []
        original = relay2.app[CADENAS].publicar

        async def contada(cuenta_id, mensaje):
            subidas.append(mensaje)
            return await original(cuenta_id, mensaje)

        relay2.app[CADENAS].publicar = contada
        puente2 = _puente(relay2, rutas, RadioFalsa())
        assert esperar(lambda: _receptor_en_linea(relay2, "ana"))
        assert esperar(lambda: relay2.en_loop(lambda: relay2.app[CADENAS].versiones(cuenta_id))["cadena"] is not None)
        assert subidas == []
        assert relay2.en_loop(lambda: relay2.app[CADENAS].nombres_de(cuenta_id)) == ["Rock", "Más Jazz"]
    finally:
        for p in (puente, puente2):
            if p is not None:
                p.cerrar()
        for r in (relay, relay2):
            if r is not None:
                r.cerrar()
    assert token not in caplog.text


# --- la página ---

@pytest.fixture(scope="module")
def pagina():
    relay = RelayEnHilo(**AJUSTES_RAPIDOS)
    try:
        status, headers, cuerpo = relay.pedir("GET", "/")
        assert status == 200 and headers["Content-Type"].startswith("text/html")
        yield cuerpo.decode()
    finally:
        relay.cerrar()


def test_pagina_sin_formulario_de_clave(pagina):
    assert 'id="clave"' not in pagina and "/api/entrar" not in pagina and "<form" not in pagina
    assert "Entrá con el link que te da <code>cassette web</code> en tu PC" in pagina
    assert "solo para escuchar" not in pagina and "solo escucha" not in pagina and "permiso" not in pagina


def test_pagina_avisa_del_link_vencido_y_del_bloqueo(pagina):
    assert "Ese link ya se usó o venció: pedí otro en tu PC con cassette web" in pagina
    assert "Demasiados intentos: probá de nuevo en un minuto" in pagina
    assert "?entrar=" not in pagina and 'get("entrar")' in pagina and '"vencido"' in pagina and '"bloqueado"' in pagina


def test_pagina_no_muestra_comillas_invertidas(pagina):
    """Lo que lee la persona no lleva el `formato` de la terminal: en el HTML va <code>, y en los textos, nada."""
    html = pagina[:pagina.index("<script")]
    assert "`" not in html
    mensajes = pagina[pagina.index("const MENSAJES_ENTRAR"):].split("\n", 1)[0]
    assert "`" not in mensajes


def test_pagina_sin_receptor_ni_audio_del_mes(pagina):
    assert "Tu PC está apagada o desconectada" in pagina
    assert "Se terminó el audio de este mes" in pagina and "trafico.cortado" in pagina


def test_pagina_usa_el_estado_de_la_cuenta_y_los_logos_del_sitio(pagina):
    assert "e.receptor" in pagina and "e.receptores" in pagina and "e.usuario" in pagina
    assert "/api/icono/" in pagina and "/api/estado" in pagina and "/api/escuchar" in pagina


def test_pagina_sumar_una_pc(pagina):
    assert "Sumar una PC" in pagina and "/api/links/pc" in pagina
    assert 'id="url-pc"' in pagina and 'id="copiar-pc"' in pagina
    assert "navigator.clipboard" in pagina and ".select()" in pagina            # el portapapeles, o elegir el texto
    assert "cassette registrar --link" in pagina


def test_al_perder_la_sesion_no_queda_el_link_para_sumar_una_pc(pagina):
    """Salir (o que venza la sesión) cierra el cuadro y borra el link: no queda en la página para el que venga."""
    mostrar = pagina[pagina.index("function mostrar("):pagina.index("async function salir(")]
    afuera = mostrar[mostrar.index("if (!adentro)"):mostrar.index("else")]
    assert "cerrarSumar()" in afuera
    assert 'function cerrarSumar() { $("sumar").hidden = true; $("url-pc").value = ""; }' in pagina


def test_pagina_muestra_las_pcs_de_la_cuenta(pagina):
    assert 'id="pcs"' in pagina and "Tus PCs" in pagina


def test_pagina_desasocia_una_pc_con_confirmacion_en_la_pagina(pagina):
    assert '"DELETE", "/api/pcs/"' in pagina and "Desasociar" in pagina and "Sí, desasociar" in pagina
    assert "confirm(" not in pagina                     # la confirmación es de la página, no un diálogo del navegador
    js = pagina[pagina.index("function pintarPcs"):pagina.index("$(\"menu-btn\").onclick")]
    assert "innerHTML" not in js and "textContent" in js       # el nombre de la PC lo eligió alguien: nunca como HTML


def test_pagina_pide_el_estado_menos_seguido_en_segundo_plano(pagina):
    assert "document.hidden && Date.now() - ultimoEstado < 15000" in pagina and "}, 3000);" in pagina


def test_iconos_de_la_pagina_son_publicos(relay):
    for ruta in ["/web/favicon-32.png", "/web/apple-touch-icon.png", "/web/casete-color.png", "/favicon.ico"]:
        status, headers, cuerpo = relay.pedir("GET", ruta)
        assert status == 200 and headers["Content-Type"].startswith("image/png") and cuerpo[:4] == b"\x89PNG", ruta
    pagina = relay.pedir("GET", "/")[2]
    assert b'href="/web/favicon-32.png"' in pagina and b'href="/web/apple-touch-icon.png"' in pagina


def test_manifest_para_instalar_como_app(relay):
    status, headers, cuerpo = relay.pedir("GET", "/manifest.webmanifest")
    assert status == 200 and headers["Content-Type"].startswith("application/manifest+json")
    m = json.loads(cuerpo)
    assert m["display"] == "standalone" and m["start_url"] == "/" and m["scope"] == "/"
    assert m["name"] and m["short_name"]
    assert m["background_color"] == m["theme_color"] == "#0e0e13"          # el splash y la barra, oscuros como el ícono
    tamanos = {(i["sizes"], i.get("purpose", "any")) for i in m["icons"]}
    assert {("192x192", "any"), ("512x512", "any"), ("512x512", "maskable")} <= tamanos
    for icono in m["icons"]:                                                # todos los íconos existen, sin iniciar sesión
        status, headers, cuerpo = relay.pedir("GET", icono["src"])
        assert status == 200 and headers["Content-Type"].startswith("image/png") and cuerpo[:4] == b"\x89PNG", icono["src"]
    pagina = relay.pedir("GET", "/")[2]
    assert b'rel="manifest" href="/manifest.webmanifest"' in pagina and b'serviceWorker.register("/sw.js")' in pagina


def test_pagina_ofrece_la_calidad_de_ahorro_de_datos(pagina):
    assert '32: "Ahorro de datos' in pagina and '64: "Baja' in pagina
    assert '["32", "64", "96", "160"]' in pagina and "[32, 64, 96, 160]" in pagina


def test_menu_ofrece_instalar_la_app_solo_si_chrome_la_ofrece(pagina):
    assert 'id="bloque-instalar" hidden' in pagina            # escondido hasta que Chrome avise que se puede instalar
    assert "beforeinstallprompt" in pagina and "appinstalled" in pagina and ".prompt()" in pagina


def test_service_worker_minimo_en_la_raiz(relay):
    status, headers, cuerpo = relay.pedir("GET", "/sw.js")
    assert status == 200 and "javascript" in headers["Content-Type"] and headers["Cache-Control"] == "no-cache"
    assert b"respondWith" not in cuerpo       # no intercepta nada: el audio en vivo no puede pasar por un service worker


def test_pagina_tapa_el_silencio_del_cambio_con_estatica(pagina):
    assert "empezarEstatica" in pagina and "pararEstatica" in pagina and "esperandoAudio" in pagina


def test_punta_a_punta_el_oyente_encola_y_el_dueno_recibe_la_agenda(relay):
    """Dos PCs falsas: Ana (dueña, publica Rock) y Beto (oyente). Beto encola un pedido por el control del sitio y Ana
    recibe `agenda_propia` con el pedido, ya con su id y su `de`; Beto, la `agenda_ajena`."""
    tok_ana, tok_beto = registrar(relay, "ana"), registrar(relay, "beto")
    ws_ana = pc_en_linea(relay, tok_ana, estacion="Rock")
    ws_ana.send(json.dumps(cadena("v1", emisora("Rock"))))
    cuenta_ana = relay.en_loop(lambda: relay.app[CUENTAS].por_usuario("ana").id)
    assert esperar(lambda: relay.en_loop(lambda: relay.app[CADENAS].nombres_de(cuenta_ana)) == ["Rock"])
    ws_ana.send(json.dumps(agenda("Rock", "a0", corrimiento=0.0, pedidos=[])))        # la PC dueña la publica al conectar
    assert esperar(lambda: relay.en_loop(lambda: relay.app[CADENAS].agenda_de(cuenta_ana, "Rock")) is not None)
    migrada = recibir_tipo(ws_ana, "agenda_propia")           # la PC que la mandó recibe lo que el sitio guardó
    assert migrada["agenda"]["pedidos"] == [] and migrada["agenda"]["version"] != "a0"
    ws_beto = pc_en_linea(relay, tok_beto, sintonia={"usuario": "ana", "emisora": "Rock"})
    try:
        inicio = time.time() + 300
        ws_beto.send(json.dumps({"tipo": "operacion", "id": "o1", "op": "pedido_encolado", "usuario": "ana",
                                 "emisora": "Rock", "tema": tema(), "inicio": inicio, "de": "ana"}))
        propia = recibir_tipo(ws_ana, "agenda_propia")
        assert propia["emisora"] == "Rock"
        ajena = recibir_tipo(ws_beto, "agenda_ajena")           # (el reparto sale antes que la contestación)
        assert ajena["agenda"] == propia["agenda"] and ajena["usuario"] == "ana"
        hecha = recibir_tipo(ws_beto, "operacion_hecha")
        assert hecha["ok"] is True and hecha["id"] == "o1" and len(hecha["pedido"]) == 16
        assert propia["agenda"]["pedidos"] == [{"id": hecha["pedido"], "inicio": inicio, "tema": tema(), "de": "beto"}]
        # el tope: un segundo pedido pendiente de Beto se rechaza y no cambia la agenda
        ws_beto.send(json.dumps({"tipo": "operacion", "id": "o2", "op": "pedido_encolado", "usuario": "ana",
                                 "emisora": "Rock", "tema": tema(), "inicio": inicio + 400}))
        assert recibir_tipo(ws_beto, "operacion_hecha")["error"] == "tope"
        assert relay.en_loop(lambda: relay.app[CADENAS].agenda_de(cuenta_ana, "Rock"))["version"] == propia["agenda"]["version"]
    finally:
        ws_ana.close()
        ws_beto.close()
