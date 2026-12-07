"""El protocolo de las piezas en el sitio (mensajes del control): la ventana de oyentes de la PC que publica, las
reservas y subidas, y los links de bajada con su empuje. Con el sitio de verdad (`RelayEnHilo`), un `S3Falso` y las PCs
como WebSockets crudos (con el protocolo 4)."""
import dataclasses
import json
import time
import urllib.parse

import pytest

from ayudas_relay import (AJUSTES_RAPIDOS, CADENAS, CUENTAS, PIEZAS, RECEPTORES, RelayEnHilo, S3Falso, cadena, casa, emisora,
                          emisora_mp3, entrar, esperar, estado, pc_en_linea, recibir_tipo, registrar, tema_mp3)

A, B, C = "a" * 32, "b" * 32, "c" * 32
AJENO = "d" * 32                                            # un id bien formado que no es de ningún catálogo


def clave(cuenta, id):
    return f"temas/{cuenta}/{id}.opus"


@pytest.fixture
def s3():
    return S3Falso()


@pytest.fixture
def relay(s3):
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3=s3, entre_difusiones=0.05)
    yield r
    r.cerrar()


def mandar(ws, mensaje):
    ws.send(json.dumps(mensaje))


def nada(ws, tipo, timeout=0.5):
    """Afirma que no llega ningún mensaje de ese tipo en `timeout` s."""
    with pytest.raises(AssertionError):
        recibir_tipo(ws, tipo, timeout=timeout)


def en_linea(relay, usuario):
    cuenta = cuenta_id(relay, usuario)
    return relay.en_loop(lambda: any(r.en_linea for r in relay.app[RECEPTORES].de_cuenta(cuenta)))


def cuenta_id(relay, usuario):
    return relay.en_loop(lambda: relay.app[CUENTAS].por_usuario(usuario).id)


class Pc:
    """Una PC conectada: su WebSocket de control, su token y un contador de `seq` para el estado."""

    def __init__(self, relay, token, **campos):
        self.relay, self.token = relay, token
        self.seq = 1
        self.ws = pc_en_linea(relay, token, **campos)

    def estado(self, **campos):
        self.seq += 1
        mandar(self.ws, estado(seq=self.seq, **campos))

    def sintonizar(self, usuario, emisora, **extra):
        self.estado(sintonia={"usuario": usuario, "emisora": emisora}, **extra)

    def recibir(self, tipo, timeout=3.0):
        return recibir_tipo(self.ws, tipo, timeout)

    def preguntar(self, mensaje, respuesta, ident="1"):
        mandar(self.ws, {**mensaje, "id": ident})
        return self.recibir(respuesta)


def publicar(relay, pc, usuario, *emisoras):
    mandar(pc.ws, cadena("v1", *emisoras))
    ana = cuenta_id(relay, usuario)
    assert esperar(lambda: relay.en_loop(lambda: relay.app[CADENAS].nombres_de(ana)) == [e["nombre"] for e in emisoras])


@pytest.fixture
def mundo(relay):
    """Ana (publica Rock, con los temas A y B, y Jazz de Spotify) y Beto, que todavía no escucha nada."""
    ana = Pc(relay, registrar(relay, "ana"))
    publicar(relay, ana, "ana", emisora_mp3("Rock", temas=[tema_mp3(A), tema_mp3(B)]), emisora("Jazz"))
    beto = Pc(relay, registrar(relay, "beto"))
    yield relay, ana, beto
    for pc in (ana, beto):
        pc.ws.close()


def otra_pc_de(relay, usuario, token):
    """Una segunda PC de la cuenta (no publica): asociada con un link de la web."""
    sesion = entrar(relay, token)
    status, _, cuerpo = relay.pedir("POST", "/api/links/pc", {}, sesion)
    assert status == 200, cuerpo
    link = urllib.parse.urlsplit(json.loads(cuerpo)["url"]).path.rsplit("/", 1)[1]
    status, _, cuerpo = relay.pedir("POST", "/api/asociar", {"link": link, "pc": "segunda"})
    assert status in (200, 201), cuerpo
    return json.loads(cuerpo)["token"]


# --- bienvenida ---

def test_bienvenida_dice_si_hay_piezas(relay):
    token = registrar(relay, "ana")
    ws = casa(relay, token=token)
    mandar(ws, {"tipo": "hola", "protocolo": 4, "calidades": [64]})
    assert recibir_tipo(ws, "bienvenida")["piezas"] is True
    ws.close()


def test_bienvenida_sin_almacenamiento_dice_que_no_hay_piezas():
    r = RelayEnHilo(**AJUSTES_RAPIDOS)
    try:
        ws = casa(r, token=registrar(r, "ana"))
        mandar(ws, {"tipo": "hola", "protocolo": 4, "calidades": [64]})
        assert recibir_tipo(ws, "bienvenida")["piezas"] is False
        ws.close()
    finally:
        r.cerrar()


# --- la ventana de oyentes del dueño ---

def test_oyentes_mp3_al_sintonizar_otra_pc_y_al_dejarla(mundo):
    relay, ana, beto = mundo
    beto.sintonizar("ana", "Rock")
    assert ana.recibir("oyentes_mp3") == {"tipo": "oyentes_mp3", "emisoras": ["Rock"]}
    beto.sintonizar("ana", "Jazz")                           # una de Spotify no cuenta
    assert ana.recibir("oyentes_mp3")["emisoras"] == []
    beto.sintonizar("ana", "Rock")
    assert ana.recibir("oyentes_mp3")["emisoras"] == ["Rock"]
    beto.estado(encendida=False, sintonia={"usuario": "ana", "emisora": "Rock"})       # radio apagada: no escucha
    assert ana.recibir("oyentes_mp3")["emisoras"] == []


def test_oyentes_mp3_solo_manda_lo_que_cambia(mundo):
    relay, ana, beto = mundo
    nada(ana.ws, "oyentes_mp3", timeout=0.3)                  # sin oyentes no hay nada que contar
    beto.sintonizar("ana", "Rock")
    assert ana.recibir("oyentes_mp3")["emisoras"] == ["Rock"]
    beto.sintonizar("ana", "Rock", oyentes=3)                 # cambia el estado pero no el conjunto
    nada(ana.ws, "oyentes_mp3")


def test_oyentes_mp3_cuando_la_emisora_deja_de_ser_mp3(mundo):
    relay, ana, beto = mundo
    beto.sintonizar("ana", "Rock")
    assert ana.recibir("oyentes_mp3")["emisoras"] == ["Rock"]
    time.sleep(0.3)                                           # el sitio no acepta cadenas con menos de `entre_cadenas`
    mandar(ana.ws, cadena("v2", emisora("Rock"), emisora("Jazz")))        # Rock pasa a ser de Spotify
    assert ana.recibir("oyentes_mp3")["emisoras"] == []


def test_oyentes_mp3_al_irse_el_oyente(mundo):
    relay, ana, beto = mundo
    beto.sintonizar("ana", "Rock")
    assert ana.recibir("oyentes_mp3")["emisoras"] == ["Rock"]
    beto.ws.close()
    assert ana.recibir("oyentes_mp3")["emisoras"] == []


def test_la_pc_que_publica_reconecta_y_se_entera_de_los_oyentes_que_ya_habia(mundo):
    relay, ana, beto = mundo
    beto.sintonizar("ana", "Rock")
    assert ana.recibir("oyentes_mp3")["emisoras"] == ["Rock"]
    ana.ws.close()
    assert esperar(lambda: not en_linea(relay, "ana"))
    ana2 = Pc(relay, ana.token)                               # una conexión nueva no sabe nada: el sitio se lo repite
    try:
        assert ana2.recibir("oyentes_mp3")["emisoras"] == ["Rock"]
    finally:
        ana2.ws.close()


def test_el_oyente_que_reconecta_sigue_contando_sin_duplicarse(mundo):
    relay, ana, beto = mundo
    beto.sintonizar("ana", "Rock")
    assert ana.recibir("oyentes_mp3")["emisoras"] == ["Rock"]
    beto.ws.close()
    assert ana.recibir("oyentes_mp3")["emisoras"] == []
    beto2 = Pc(relay, beto.token)
    try:
        beto2.sintonizar("ana", "Rock")
        assert ana.recibir("oyentes_mp3")["emisoras"] == ["Rock"]
    finally:
        beto2.ws.close()


def test_otra_pc_de_la_misma_cuenta_cuenta_como_oyente(mundo):
    relay, ana, _ = mundo
    segunda = Pc(relay, otra_pc_de(relay, "ana", ana.token))
    try:
        segunda.sintonizar("ana", "Rock")
        assert ana.recibir("oyentes_mp3")["emisoras"] == ["Rock"]
        nada(segunda.ws, "oyentes_mp3")                       # a la que no publica no se le manda
    finally:
        segunda.ws.close()


def test_la_pc_que_publica_no_es_oyente_de_si_misma(mundo):
    relay, ana, _ = mundo
    ana.sintonizar("ana", "Rock")
    nada(ana.ws, "oyentes_mp3")


def test_sin_almacenamiento_no_se_manda_oyentes_mp3():
    r = RelayEnHilo(**AJUSTES_RAPIDOS, entre_difusiones=0.05)
    try:
        ana, beto = Pc(r, registrar(r, "ana")), Pc(r, registrar(r, "beto"))
        publicar(r, ana, "ana", emisora_mp3("Rock", temas=[tema_mp3(A)]))
        beto.sintonizar("ana", "Rock")
        nada(ana.ws, "oyentes_mp3")
        ana.ws.close(), beto.ws.close()
    finally:
        r.cerrar()


# --- consultar, reservar, subir ---

def test_consultar_piezas_dice_el_estado_de_cada_una(mundo, s3):
    relay, ana, _ = mundo
    assert ana.preguntar({"tipo": "consultar_piezas", "ids": [A, B]}, "piezas_estado") == {
        "tipo": "piezas_estado", "id": "1", "estados": {A: "falta", B: "falta"}}
    assert ana.preguntar({"tipo": "reservar_pieza", "pieza": A, "tamano": 4}, "reserva")["estado"] == "subila"
    assert ana.preguntar({"tipo": "consultar_piezas", "ids": [A, B]}, "piezas_estado", "2")["estados"] == {
        A: "reservada", B: "falta"}


def test_reservar_da_el_link_de_subida_y_pieza_subida_la_verifica(mundo, s3):
    relay, ana, _ = mundo
    r = ana.preguntar({"tipo": "reservar_pieza", "pieza": A, "tamano": 4}, "reserva", "r1")
    assert r == {"tipo": "reserva", "id": "r1", "estado": "subila",
                 "url": f"https://s3.falso/{clave(cuenta_id(relay, 'ana'), A)}?firma=sube&vence=300",
                 "encabezados": {"Content-Length": "4", "Content-Type": "audio/ogg"}}
    assert ana.preguntar({"tipo": "pieza_subida", "pieza": A}, "pieza_verificada") == {
        "tipo": "pieza_verificada", "id": "1", "ok": False}                  # todavía no subió nada
    s3.subir(clave(cuenta_id(relay, "ana"), A))
    assert ana.preguntar({"tipo": "pieza_subida", "pieza": A}, "pieza_verificada", "2") == {
        "tipo": "pieza_verificada", "id": "2", "ok": True}
    assert ana.preguntar({"tipo": "reservar_pieza", "pieza": A, "tamano": 4}, "reserva", "3")["estado"] == "ya_esta"


def test_reservar_con_el_bucket_cortado_o_sin_lugar(mundo, s3):
    relay, ana, _ = mundo
    relay.en_loop(lambda: relay.app[PIEZAS].cortar("a mano"))
    assert ana.preguntar({"tipo": "reservar_pieza", "pieza": A, "tamano": 4}, "reserva")["estado"] == "cortado"
    assert s3.subidas == []


@pytest.mark.parametrize("tamano", [0, -1, 50_000_001, 4.5, "4", True, None])
def test_reservar_con_un_tamano_invalido_se_ignora(mundo, s3, tamano):
    relay, ana, _ = mundo
    mandar(ana.ws, {"tipo": "reservar_pieza", "id": "1", "pieza": A, "tamano": tamano})
    nada(ana.ws, "reserva")
    assert s3.subidas == []


def test_el_tamano_maximo_se_acepta(mundo, s3):
    relay, ana, _ = mundo
    r = ana.preguntar({"tipo": "reservar_pieza", "pieza": A, "tamano": 50_000_000}, "reserva")
    assert r["estado"] in ("subila", "sin_lugar")


@pytest.mark.parametrize("pieza", [AJENO, "A" * 32, "a" * 31, "../" + "a" * 29, 7, None, ["a" * 32]])
def test_reservar_un_id_que_no_es_del_catalogo_se_ignora(mundo, s3, pieza):
    relay, ana, _ = mundo
    mandar(ana.ws, {"tipo": "reservar_pieza", "id": "1", "pieza": pieza, "tamano": 4})
    nada(ana.ws, "reserva")
    assert s3.subidas == []


def test_un_id_de_una_emisora_de_spotify_o_de_otra_cuenta_no_se_reserva(mundo, s3):
    relay, ana, beto = mundo
    publicar(relay, beto, "beto", emisora_mp3("Pop", temas=[tema_mp3(C)]))
    mandar(ana.ws, {"tipo": "reservar_pieza", "id": "1", "pieza": C, "tamano": 4})        # el id es de Beto
    nada(ana.ws, "reserva")
    assert s3.subidas == []
    assert beto.preguntar({"tipo": "reservar_pieza", "pieza": C, "tamano": 4}, "reserva")["estado"] == "subila"
    assert s3.subidas == [(clave(cuenta_id(relay, "beto"), C), 4)]


def test_consultar_con_un_id_ajeno_o_demasiados_se_ignora(mundo):
    relay, ana, _ = mundo
    mandar(ana.ws, {"tipo": "consultar_piezas", "id": "1", "ids": [A, AJENO]})
    mandar(ana.ws, {"tipo": "consultar_piezas", "id": "2", "ids": [A] * 101})
    mandar(ana.ws, {"tipo": "consultar_piezas", "id": "3", "ids": "no es una lista"})
    mandar(ana.ws, {"tipo": "consultar_piezas", "id": "4", "ids": [A, 3]})
    nada(ana.ws, "piezas_estado")
    assert ana.preguntar({"tipo": "consultar_piezas", "ids": [A] * 100}, "piezas_estado", "5")["estados"] == {A: "falta"}


def test_pieza_subida_de_un_id_ajeno_se_ignora(mundo):
    relay, ana, _ = mundo
    mandar(ana.ws, {"tipo": "pieza_subida", "id": "1", "pieza": AJENO})
    nada(ana.ws, "pieza_verificada")


def test_reservar_desde_una_pc_que_no_publica_se_ignora(mundo, s3):
    relay, ana, _ = mundo
    segunda = Pc(relay, otra_pc_de(relay, "ana", ana.token))
    try:
        for mensaje in ({"tipo": "reservar_pieza", "pieza": A, "tamano": 4}, {"tipo": "consultar_piezas", "ids": [A]},
                        {"tipo": "pieza_subida", "pieza": A}):
            mandar(segunda.ws, {**mensaje, "id": "1"})
        for respuesta in ("reserva", "piezas_estado", "pieza_verificada"):
            nada(segunda.ws, respuesta, timeout=0.2)
        assert s3.subidas == []
    finally:
        segunda.ws.close()


@pytest.mark.parametrize("ident", [None, "", 5, "x" * 41, ["1"]])
def test_sin_un_id_de_mensaje_valido_no_se_contesta(mundo, s3, ident):
    relay, ana, _ = mundo
    mandar(ana.ws, {"tipo": "reservar_pieza", "id": ident, "pieza": A, "tamano": 4})
    nada(ana.ws, "reserva", timeout=0.3)
    assert s3.subidas == []


def test_sin_piezas_todo_contesta_sin_piezas():
    r = RelayEnHilo(**AJUSTES_RAPIDOS, entre_difusiones=0.05)
    try:
        ana, beto = Pc(r, registrar(r, "ana")), Pc(r, registrar(r, "beto"))
        publicar(r, ana, "ana", emisora_mp3("Rock", temas=[tema_mp3(A)]))
        assert ana.preguntar({"tipo": "consultar_piezas", "ids": [A]}, "piezas_estado") == {
            "tipo": "piezas_estado", "id": "1", "estado": "sin_piezas"}
        assert ana.preguntar({"tipo": "reservar_pieza", "pieza": A, "tamano": 4}, "reserva")["estado"] == "sin_piezas"
        assert ana.preguntar({"tipo": "pieza_subida", "pieza": A}, "pieza_verificada")["estado"] == "sin_piezas"
        assert beto.preguntar({"tipo": "pedir_piezas", "usuario": "ana", "emisora": "Rock", "ids": [A]},
                              "piezas") == {"tipo": "piezas", "id": "1", "estado": "sin_piezas"}
        ana.ws.close(), beto.ws.close()
    finally:
        r.cerrar()


# --- el oyente pide piezas ---

def pedir(beto, ids, emisora="Rock", usuario="ana", ident="1"):
    return beto.preguntar({"tipo": "pedir_piezas", "usuario": usuario, "emisora": emisora, "ids": ids}, "piezas", ident)


def subir_pieza(relay, ana, s3, id, tamano=4):
    assert ana.preguntar({"tipo": "reservar_pieza", "pieza": id, "tamano": tamano}, "reserva")["estado"] == "subila"
    s3.subir(clave(cuenta_id(relay, "ana"), id))
    assert ana.preguntar({"tipo": "pieza_subida", "pieza": id}, "pieza_verificada", "v")["ok"] is True


def test_pedir_piezas_da_el_link_de_las_listas_y_pendiente_para_las_que_faltan(mundo, s3):
    relay, ana, beto = mundo
    subir_pieza(relay, ana, s3, A)
    r = pedir(beto, [A, B])
    assert r == {"tipo": "piezas", "id": "1", "piezas": [
        {"id": A, "estado": "lista", "tamano": 4,
         "url": f"https://s3.falso/{clave(cuenta_id(relay, 'ana'), A)}?firma=baja&vence=120"},
        {"id": B, "estado": "pendiente"}]}


def test_una_reservada_tampoco_esta_lista_y_es_pendiente(mundo):
    relay, ana, beto = mundo
    assert ana.preguntar({"tipo": "reservar_pieza", "pieza": A, "tamano": 4}, "reserva")["estado"] == "subila"
    assert pedir(beto, [A])["piezas"] == [{"id": A, "estado": "pendiente"}]


def test_reservar_subir_y_el_oyente_recibe_el_empuje(mundo, s3):
    relay, ana, beto = mundo
    assert pedir(beto, [A, B])["piezas"] == [{"id": A, "estado": "pendiente"}, {"id": B, "estado": "pendiente"}]
    subir_pieza(relay, ana, s3, A)
    empuje = beto.recibir("piezas")
    assert "id" not in empuje
    assert empuje == {"tipo": "piezas", "usuario": "ana", "emisora": "Rock", "piezas": [
        {"id": A, "estado": "lista", "tamano": 4,
         "url": f"https://s3.falso/{clave(cuenta_id(relay, 'ana'), A)}?firma=baja&vence=120"}]}
    subir_pieza(relay, ana, s3, B, 6)
    assert [p["id"] for p in beto.recibir("piezas")["piezas"]] == [B]
    nada(beto.ws, "piezas", timeout=0.3)                       # nada más: ya no queda pendiente


def test_el_empuje_va_solo_a_quien_la_pidio_y_una_vez(mundo, s3):
    relay, ana, beto = mundo
    otro = Pc(relay, registrar(relay, "otro"))
    try:
        assert pedir(beto, [A])["piezas"][0]["estado"] == "pendiente"
        subir_pieza(relay, ana, s3, A)
        assert beto.recibir("piezas")["piezas"][0]["id"] == A
        nada(otro.ws, "piezas", timeout=0.3)
        ana.preguntar({"tipo": "consultar_piezas", "ids": [A]}, "piezas_estado")
        nada(beto.ws, "piezas", timeout=0.3)
    finally:
        otro.ws.close()


def test_un_pedido_nuevo_reemplaza_los_pendientes_del_anterior(mundo, s3):
    relay, ana, beto = mundo
    pedir(beto, [A])
    pedir(beto, [B], ident="2")                                # ya no le interesa A
    subir_pieza(relay, ana, s3, A)
    nada(beto.ws, "piezas", timeout=0.3)
    subir_pieza(relay, ana, s3, B)
    assert [p["id"] for p in beto.recibir("piezas")["piezas"]] == [B]


def test_pedir_piezas_con_el_dueno_desconectado_da_fuera_del_aire(mundo, s3):
    relay, ana, beto = mundo
    subir_pieza(relay, ana, s3, A)
    ana.ws.close()
    assert esperar(lambda: not en_linea(relay, "ana"))
    r = pedir(beto, [A, B])["piezas"]
    assert r[0]["estado"] == "lista"                           # lo que ya está en el bucket se sigue sirviendo
    assert r[1] == {"id": B, "estado": "fuera_del_aire"}


def test_al_desconectarse_el_dueno_se_empuja_fuera_del_aire(mundo, s3):
    relay, ana, beto = mundo
    assert [p["estado"] for p in pedir(beto, [A, B])["piezas"]] == ["pendiente", "pendiente"]
    ana.ws.close()
    empuje = beto.recibir("piezas")
    assert empuje == {"tipo": "piezas", "usuario": "ana", "emisora": "Rock", "piezas": [
        {"id": A, "estado": "fuera_del_aire"}, {"id": B, "estado": "fuera_del_aire"}]}
    nada(beto.ws, "piezas", timeout=0.3)                       # y ya no quedan pendientes


def test_al_cambiar_de_sintonia_se_olvidan_los_pendientes(mundo, s3):
    relay, ana, beto = mundo
    beto.sintonizar("ana", "Rock")
    assert pedir(beto, [A])["piezas"][0]["estado"] == "pendiente"
    beto.sintonizar("ana", "Jazz")                           # pasó a otra emisora: ya no le interesa A
    time.sleep(0.2)
    subir_pieza(relay, ana, s3, A)
    nada(beto.ws, "piezas", timeout=0.3)
    assert s3.bajadas == []                                  # y no se le firmó nada


def test_al_apagar_la_radio_se_olvidan_los_pendientes(mundo, s3):
    relay, ana, beto = mundo
    beto.sintonizar("ana", "Rock")
    assert pedir(beto, [A])["piezas"][0]["estado"] == "pendiente"
    beto.estado(encendida=False, sintonia={"usuario": "ana", "emisora": "Rock"})
    time.sleep(0.2)
    subir_pieza(relay, ana, s3, A)
    nada(beto.ws, "piezas", timeout=0.3)
    assert s3.bajadas == []


def test_seguir_en_la_misma_sintonia_conserva_los_pendientes(mundo, s3):
    relay, ana, beto = mundo
    beto.sintonizar("ana", "Rock")
    assert pedir(beto, [A])["piezas"][0]["estado"] == "pendiente"
    beto.sintonizar("ana", "Rock", oyentes=1)                # otro estado, misma emisora
    time.sleep(0.2)
    subir_pieza(relay, ana, s3, A)
    assert beto.recibir("piezas")["piezas"][0]["id"] == A


def test_si_el_empuje_de_una_pieza_lista_lanza_se_loguea_y_la_pc_igual_recibe_su_respuesta(mundo, s3, caplog):
    relay, ana, beto = mundo

    def roto(cuenta_id, id):
        raise RuntimeError("falló el empuje")
    relay.en_loop(lambda: setattr(relay.app[RECEPTORES], "pieza_lista", roto))
    with caplog.at_level("ERROR", logger="cassette_relay.receptores"):
        subir_pieza(relay, ana, s3, A)                       # la PC recibe `ok: true` aunque el empuje falle
        assert esperar(lambda: any(r.exc_info and "falló el empuje" in str(r.exc_info[1]) for r in caplog.records))
    assert any("empujar" in r.getMessage() for r in caplog.records)


def test_al_dar_de_baja_la_pc_que_publica_se_empuja_fuera_del_aire(mundo, s3):
    relay, ana, beto = mundo
    assert [p["estado"] for p in pedir(beto, [A, B])["piezas"]] == ["pendiente", "pendiente"]
    sesion = entrar(relay, ana.token)
    pc_id = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(ana.token)).id
    assert relay.pedir("DELETE", f"/api/pcs/{pc_id}", headers=sesion)[0] == 204
    empuje = beto.recibir("piezas")
    assert empuje == {"tipo": "piezas", "usuario": "ana", "emisora": "Rock", "piezas": [
        {"id": A, "estado": "fuera_del_aire"}, {"id": B, "estado": "fuera_del_aire"}]}
    nada(beto.ws, "piezas", timeout=0.3)


@pytest.mark.parametrize("pedido", [
    {"usuario": "ana", "emisora": "Jazz", "ids": [A]},                      # emisora de Spotify
    {"usuario": "ana", "emisora": "No existe", "ids": [A]},
    {"usuario": "nadie", "emisora": "Rock", "ids": [A]},
    {"usuario": "ana", "emisora": "Rock", "ids": [AJENO]},                  # no es del catálogo de esa emisora
    {"usuario": "ana", "emisora": "Rock", "ids": [A, AJENO]},
    {"usuario": "ana", "emisora": "Rock", "ids": [A, B, A, B, A, B]},       # más de 5
    {"usuario": "ana", "emisora": "Rock", "ids": []},
    {"usuario": "ana", "emisora": "Rock", "ids": ["A" * 32]},
    {"usuario": "ana", "emisora": "Rock", "ids": [A, 5]},
    {"usuario": "ana", "emisora": "Rock", "ids": A},
    {"usuario": "ana", "emisora": "Rock"},
    {"usuario": 7, "emisora": "Rock", "ids": [A]},
    {"usuario": "ana", "emisora": ["Rock"], "ids": [A]},
])
def test_pedir_piezas_invalido_se_ignora_sin_firmar_nada(mundo, s3, pedido):
    relay, ana, beto = mundo
    subir_pieza(relay, ana, s3, A)
    mandar(beto.ws, {"tipo": "pedir_piezas", "id": "1", **pedido})
    nada(beto.ws, "piezas", timeout=0.3)
    assert s3.bajadas == []


def test_pedir_piezas_de_un_id_de_otra_emisora_de_la_misma_cuenta_se_ignora(mundo, s3):
    relay, ana, beto = mundo
    time.sleep(0.3)
    mandar(ana.ws, cadena("v2", emisora_mp3("Rock", temas=[tema_mp3(A)]), emisora_mp3("Pop", temas=[tema_mp3(B)])))
    id_ana = cuenta_id(relay, "ana")
    assert esperar(lambda: relay.en_loop(lambda: relay.app[CADENAS].ids_de(id_ana, "Pop")) == {B})
    mandar(beto.ws, {"tipo": "pedir_piezas", "id": "1", "usuario": "ana", "emisora": "Rock", "ids": [B]})
    nada(beto.ws, "piezas", timeout=0.3)
    assert s3.bajadas == []


def test_el_limite_de_links_por_hora_y_el_corte_llegan_al_oyente(mundo, s3):
    relay, ana, beto = mundo
    subir_pieza(relay, ana, s3, A)
    piezas = relay.app[PIEZAS]
    relay.en_loop(lambda: setattr(piezas, "_ajustes", dataclasses.replace(piezas._ajustes, piezas_links_hora=1)))
    assert pedir(beto, [A])["piezas"][0]["estado"] == "lista"
    assert pedir(beto, [A], ident="2")["piezas"] == [{"id": A, "estado": "limite"}]
    relay.en_loop(lambda: relay.app[PIEZAS].cortar("a mano"))
    assert pedir(beto, [A], ident="3")["piezas"] == [{"id": A, "estado": "cortado"}]


# --- el arranque en frío: el oyente baja la pieza con dos GET con `Range` (el sitio cuenta uno más) ---

def pedir_con(beto, ids, arranque, ident="1"):
    return beto.preguntar({"tipo": "pedir_piezas", "usuario": "ana", "emisora": "Rock", "ids": ids, "arranque": arranque},
                          "piezas", ident)


def clase_b(relay):
    return relay.en_loop(lambda: relay.app[PIEZAS].uso_del_mes()["clase_b"])


def test_pedir_piezas_con_arranque_cuenta_un_get_mas(mundo, s3):
    relay, ana, beto = mundo
    subir_pieza(relay, ana, s3, A)
    antes = clase_b(relay)
    assert pedir(beto, [A])["piezas"][0]["estado"] == "lista" and clase_b(relay) == antes + 1
    assert pedir_con(beto, [A], [A], ident="2")["piezas"][0]["estado"] == "lista"
    assert clase_b(relay) == antes + 1 + 2                              # el pedido con arranque suma dos


def test_el_arranque_solo_cuenta_el_de_la_pieza_que_sale_con_link(mundo, s3):
    relay, ana, beto = mundo
    subir_pieza(relay, ana, s3, A)
    antes = clase_b(relay)
    r = pedir_con(beto, [B, A], [B])                                    # B todavía no está: no hay link, no hay GET
    estados = [p["estado"] for p in r["piezas"]]
    assert estados == ["pendiente", "lista"] and clase_b(relay) == antes + 1


def test_el_arranque_entra_en_la_cuenta_de_links_por_hora(mundo, s3):
    relay, ana, beto = mundo
    subir_pieza(relay, ana, s3, A)
    piezas = relay.app[PIEZAS]
    relay.en_loop(lambda: setattr(piezas, "_ajustes", dataclasses.replace(piezas._ajustes, piezas_links_hora=2)))
    assert pedir_con(beto, [A], [A])["piezas"][0]["estado"] == "lista"  # un link, pero dos de la cuota
    assert pedir(beto, [A], ident="2")["piezas"] == [{"id": A, "estado": "limite"}]


@pytest.mark.parametrize("arranque", ["A", A, [A, A], [B], [AJENO], [5], [[A]], {"id": A}, True, 1, [], None])
def test_un_arranque_mal_formado_se_ignora_sin_romper_el_pedido(mundo, s3, arranque):
    relay, ana, beto = mundo
    subir_pieza(relay, ana, s3, A)
    antes = clase_b(relay)
    assert pedir_con(beto, [A], arranque)["piezas"][0]["estado"] == "lista"
    assert clase_b(relay) == antes + 1


def test_el_empuje_de_una_pieza_pedida_con_arranque_la_cuenta_como_arranque_y_lo_marca(mundo, s3):
    relay, ana, beto = mundo
    assert pedir_con(beto, [A, B], [A])["piezas"] == [{"id": A, "estado": "pendiente"}, {"id": B, "estado": "pendiente"}]
    antes = relay.en_loop(lambda: relay.app[PIEZAS].uso_del_mes())
    subir_pieza(relay, ana, s3, A)
    empuje = beto.recibir("piezas")["piezas"]
    assert empuje == [{"id": A, "estado": "lista", "tamano": 4, "arranque": True,
                       "url": f"https://s3.falso/{clave(cuenta_id(relay, 'ana'), A)}?firma=baja&vence=120"}]
    uso = relay.en_loop(lambda: relay.app[PIEZAS].uso_del_mes())
    assert uso["clase_b"] - antes["clase_b"] == 1 + 2                   # la verificación de la subida y los dos GET
    assert uso["salida"] - antes["salida"] == 4                         # el tamaño una sola vez
    beto_id = cuenta_id(relay, "beto")
    assert relay.en_loop(lambda: len(relay.app[PIEZAS]._links[beto_id])) == 2
    subir_pieza(relay, ana, s3, B, 6)                                   # la otra pendiente sigue empujándose, sin arranque
    assert beto.recibir("piezas")["piezas"][0].get("arranque") is None


def test_el_empuje_de_una_pieza_pedida_sin_arranque_no_lo_lleva_ni_cuenta_de_mas(mundo, s3):
    relay, ana, beto = mundo
    pedir(beto, [A])
    antes = relay.en_loop(lambda: relay.app[PIEZAS].uso_del_mes())
    subir_pieza(relay, ana, s3, A)
    assert "arranque" not in beto.recibir("piezas")["piezas"][0]
    uso = relay.en_loop(lambda: relay.app[PIEZAS].uso_del_mes())
    assert uso["clase_b"] - antes["clase_b"] == 1 + 1


def test_un_arranque_de_una_pieza_que_sale_con_link_no_deja_marca_de_pendiente(mundo, s3):
    relay, ana, beto = mundo
    subir_pieza(relay, ana, s3, A)
    assert pedir_con(beto, [A, B], [A])["piezas"][0] == {
        "id": A, "estado": "lista", "tamano": 4,
        "url": f"https://s3.falso/{clave(cuenta_id(relay, 'ana'), A)}?firma=baja&vence=120"}     # la respuesta directa, sin la marca
