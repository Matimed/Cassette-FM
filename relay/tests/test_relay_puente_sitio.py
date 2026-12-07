"""El puente de la PC (`cassette_fm.puente_sitio`) contra el sitio de verdad, en un hilo: publicación de la cadena y
las agendas, órdenes, audio por demanda, logos y token rechazado."""
import dataclasses
import http.client
import json
import logging
import threading
import time
import urllib.parse

import pytest

from ayudas_relay import ADMIN, CADENAS, CUENTAS, RECEPTORES, bearer, entrar, esperar, registrar, todo_el_log
from cassette_fm.biblioteca import Estacion, Pedido, Pista
from cassette_fm.config import ConfigDJ
from cassette_fm.puente_sitio import Espera, PuenteSitio
from test_puente_sitio import Codificadores


def tema(n: int, **campos) -> Pista:
    datos = dict(ruta=None, duracion=200.0 + n, titulo=f"Artista - Tema {n}", fuente="spotify", artista="Artista",
                 cancion=f"Tema {n}", album="Disco", isrc=None, uri=f"spotify:track:{n:022d}")
    return Pista(**(datos | campos))


class RadioFalsa:
    """Dos emisoras de Spotify y una de carpeta; las estaciones se pueden reemplazar sin avisar (como un rescan)."""

    def __init__(self, iconos=None):
        self.lista = [Estacion("Rock", (tema(1), tema(2)), fuente="spotify"),
                      Estacion("Carpeta", (Pista(ruta=None, duracion=10.0, titulo="local"),)),
                      Estacion("Más Jazz", (tema(3),), fuente="spotify")]
        self.datos = {"encendida": True, "estacion": "Rock", "pista": "Artista - Tema 1", "volumen": 40,
                      "estaciones": [e.nombre for e in self.lista], "fuente": "spotify", "segundo": 3.0,
                      "iconos": iconos or {}, "monitor_local": False, "oyentes": 2, "oyentes_red": 2}
        self.ordenes = []
        self._interesados = []

    def estado(self):
        return dict(self.datos)

    def estaciones(self):
        return list(self.lista)

    def oyentes(self):
        return self.datos["oyentes"]

    def escuchar_cambios(self, funcion):
        self._interesados.append(funcion)

    def cambiar(self, **campos):
        self.datos.update(campos)
        for f in self._interesados:
            f()

    def sintonizar(self, nombre, oir_aca=True):
        self.ordenes.append(("sintonizar", nombre, oir_aca))
        self.cambiar(estacion=nombre)

    def siguiente(self, oir_aca=True):
        self.ordenes.append(("siguiente", oir_aca))

    def anterior(self, oir_aca=True):
        self.ordenes.append(("anterior", oir_aca))

    def saltar(self, oir_aca=True):
        self.ordenes.append(("saltar", oir_aca))


def dj_de(nombre):
    return ConfigDJ(voz="ef_dora", idioma="es")


class EsperaCorta(Espera):
    def __init__(self):
        super().__init__(minimo=0.05, maximo=0.05, azar=lambda: 1.0)


@pytest.fixture
def puente(relay, caplog):
    caplog.set_level(logging.DEBUG)          # todo: el puente, el sitio y las bibliotecas
    creados, tokens = [], []

    def crear(token, radio=None, publica=True, **kw):
        tokens.append(token)
        kw.setdefault("espera", EsperaCorta())
        kw.setdefault("intervalo_publicacion", 0.1)
        kw.setdefault("entre_cadenas", 0.3)          # más que el `entre_cadenas` del sitio de prueba
        p = PuenteSitio(radio or RadioFalsa(), kw.pop("difusores", None), relay.url, lambda: token, publica, dj_de,
                        **kw)
        creados.append(p)
        p.iniciar()
        return p

    yield crear
    for p in creados:
        p.cerrar()
    texto = todo_el_log(caplog)
    for token in tokens:
        assert token not in texto


def _cuenta_id(relay, token):
    return relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token)).cuenta_id


def _receptor(relay, token):
    pc = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token))
    return next((r for r in relay.en_loop(lambda: relay.app[RECEPTORES].de_cuenta(pc.cuenta_id)) if r.pc.id == pc.id),
                None)


def _con_estado(relay, token):
    return esperar(lambda: (r := _receptor(relay, token)) is not None and r.en_linea and r.estado is not None)


def _emisoras(relay, cuenta_id):
    return relay.en_loop(lambda: relay.app[CADENAS].emisoras_de(cuenta_id))


def _publicadas(relay, cuenta_id, cuantas):
    """Espera a que el sitio tenga `cuantas` emisoras, todas con su agenda."""
    return esperar(lambda: len(e := _emisoras(relay, cuenta_id)) == cuantas and all(x.agenda is not None for x in e))


def _contar(relay, metodo):
    """Cuenta las llamadas a `Cadenas.<metodo>` (lo que llega de la PC), sin cambiar lo que hace."""
    cadenas = relay.app[CADENAS]
    original, llamadas = getattr(cadenas, metodo), []

    async def contado(cuenta_id, mensaje):
        llamadas.append(mensaje)
        return await original(cuenta_id, mensaje)

    setattr(cadenas, metodo, contado)
    return llamadas


def test_publica_cadena_y_agendas_al_conectar(relay, puente):
    token = registrar(relay, "ana")
    cuenta_id = _cuenta_id(relay, token)
    radio = RadioFalsa()
    radio.lista[0] = dataclasses.replace(radio.lista[0], corrimiento=12.5,
                                         pedidos=(Pedido(tema(9), 1_800_000_000.0),))
    p = puente(token, radio)
    assert _publicadas(relay, cuenta_id, 2)
    rock, jazz = _emisoras(relay, cuenta_id)
    assert (rock.nombre, jazz.nombre) == ("Rock", "Más Jazz")                # la de carpeta no se publica
    assert [t["uri"] for t in rock.catalogo["temas"]] == [tema(1).uri, tema(2).uri]
    assert rock.catalogo["dj"]["voz"] == "ef_dora" and rock.catalogo["dj"]["idioma"] == "es"
    assert rock.catalogo["dj"]["frecuencia"] == {"modo": "temas", "min": 2.0, "max": 3.0}      # lo que decide el dueño
    assert rock.catalogo["dj"]["ubicacion"] is None
    assert rock.agenda["corrimiento"] == pytest.approx(12.5, abs=1.0)           # más el desfase del reloj
    # el sitio le pone id nuevo a cada pedido y no sabe quién lo pidió (la PC no lo dice)
    [pedido] = rock.agenda["pedidos"]            # en el reloj del sitio: el de la PC más el desfase que midió la bienvenida
    assert pedido["inicio"] == pytest.approx(1_800_000_000.0, abs=1.0) and (pedido["de"], len(pedido["id"])) == (None, 16)
    assert rock.agenda["pedidos"][0]["tema"] == {
        "uri": tema(9).uri, "duracion": 209.0, "titulo": "Artista - Tema 9", "artista": "Artista", "cancion": "Tema 9",
        "album": "Disco", "isrc": None}
    assert jazz.agenda["pedidos"] == [] and jazz.agenda["corrimiento"] == pytest.approx(0.0, abs=1.0)
    assert _con_estado(relay, token) and _receptor(relay, token).estado["oyentes"] == 2
    assert p.info()["usuario"] == "ana" and p.info()["publica"] is True and p.info()["conectado"]


def test_no_resube_lo_que_el_sitio_ya_tiene(relay, puente):
    token = registrar(relay, "ana")
    cuenta_id = _cuenta_id(relay, token)
    cadenas, agendas = _contar(relay, "publicar"), _contar(relay, "agenda")
    p = puente(token)
    assert esperar(lambda: len(agendas) == 2) and len(cadenas) == 1
    assert _publicadas(relay, cuenta_id, 2)
    conectado_desde = _receptor(relay, token).conectado_desde
    p.reconectar()
    assert esperar(lambda: _receptor(relay, token).conectado_desde != conectado_desde and _con_estado(relay, token))
    threading.Event().wait(0.5)                     # varias revisiones de la publicación
    assert len(cadenas) == 1 and len(agendas) == 2


def test_cambio_de_cadena_se_publica_y_sube_el_logo_nuevo(relay, puente, tmp_path):
    token = registrar(relay, "ana")
    cuenta_id = _cuenta_id(relay, token)
    logo = tmp_path / "pop.png"
    logo.write_bytes(b"\x89PNG-pop")
    radio = RadioFalsa(iconos={"Pop": str(logo)})
    puente(token, radio)
    assert esperar(lambda: [e.nombre for e in _emisoras(relay, cuenta_id)] == ["Rock", "Más Jazz"])
    radio.lista = radio.lista + [Estacion("Pop", (tema(5),), fuente="spotify")]        # un rescan, sin avisar
    assert esperar(lambda: [e.nombre for e in _emisoras(relay, cuenta_id)] == ["Rock", "Más Jazz", "Pop"])
    assert esperar(lambda: relay.en_loop(lambda: relay.app[CADENAS].icono(cuenta_id, "Pop")) is not None)
    version, tipo, datos = relay.en_loop(lambda: relay.app[CADENAS].icono(cuenta_id, "Pop"))
    assert (tipo, datos) == ("image/png", b"\x89PNG-pop")
    assert esperar(lambda: _emisoras(relay, cuenta_id)[2].agenda is not None)


def test_el_cambio_de_agenda_de_la_pc_no_pisa_la_del_sitio(relay, puente):
    """Una vez que el sitio tiene la agenda de una emisora (la que la PC publicó al conectar), él es el árbitro: la agenda
    entera que la PC siga mandando se ignora (los cambios son operaciones)."""
    token = registrar(relay, "ana")
    cuenta_id = _cuenta_id(relay, token)
    radio = RadioFalsa()
    puente(token, radio)
    assert _publicadas(relay, cuenta_id, 2)
    antes = _emisoras(relay, cuenta_id)[1].agenda
    radio.lista[2] = dataclasses.replace(radio.lista[2], corrimiento=-30.0,
                                         pedidos=(Pedido(tema(7), 1_800_000_500.0),))
    radio.cambiar(pista="otro tema")                # empezó un pedido: cambia el tema y la agenda
    time.sleep(0.6)                                  # lo que tarda la PC en publicarla (intervalo de prueba: 0,1 s)
    assert _emisoras(relay, cuenta_id)[1].agenda == antes


class RadioQueTomaAgendas(RadioFalsa):
    def __init__(self):
        super().__init__()
        self.tomadas, self.rechazadas = {}, []

    def actualizar_propia(self, nombre, agenda):
        self.tomadas[nombre] = agenda

    def operacion_rechazada(self, op, error):
        self.rechazadas.append((op["op"], error))


def test_la_bienvenida_le_da_a_la_pc_que_publica_las_agendas_de_sus_emisoras_sin_pedirlas(relay, puente):
    token = registrar(relay, "ana")
    cuenta_id = _cuenta_id(relay, token)
    p = puente(token)
    assert _publicadas(relay, cuenta_id, 2)
    p.cerrar()
    asegurado = relay.en_loop(lambda: {e.nombre: e.agenda_version for e in relay.app[CADENAS].emisoras_de(cuenta_id)})
    radio = RadioQueTomaAgendas()
    radio.lista = [radio.lista[0], radio.lista[2]]
    otra = puente(token, radio)
    assert esperar(lambda: set(radio.tomadas) == {"Rock", "Más Jazz"})
    assert {n: a["version"] for n, a in radio.tomadas.items()} == asegurado
    assert otra.info()["conectado"]


def test_el_sitio_acepta_las_operaciones_aunque_el_reloj_de_la_pc_atrase_40_segundos(relay, puente):
    """La PC manda `en` en el reloj del sitio (el suyo más el desfase de la bienvenida): con 40 s de atraso, el sitio lo acepta."""
    token = registrar(relay, "ana")
    cuenta_id = _cuenta_id(relay, token)
    radio = RadioQueTomaAgendas()
    p = puente(token, radio, hora=lambda: time.time() - 40.0)
    assert _publicadas(relay, cuenta_id, 2)
    assert esperar(lambda: p.desfase_reloj is not None and 39.0 < p.desfase_reloj < 41.0)
    antes = relay.en_loop(lambda: relay.app[CADENAS].agenda_de(cuenta_id, "Rock"))
    reloj_pc = time.time() - 40.0
    p.operar({"op": "saltar", "usuario": None, "emisora": "Rock", "en": reloj_pc + p.desfase_reloj})
    assert esperar(lambda: relay.en_loop(lambda: relay.app[CADENAS].agenda_de(cuenta_id, "Rock")) != antes)
    assert radio.rechazadas == []
    p.operar({"op": "saltar", "usuario": None, "emisora": "Rock", "en": reloj_pc})      # sin convertir: 40 s afuera
    assert esperar(lambda: radio.rechazadas == [("saltar", "invalida")])


def test_pc_que_no_publica_no_manda_cadena(relay, puente, caplog):
    registrar(relay, "ana")
    status, _, cuerpo = relay.pedir("POST", "/admin/cuentas/ana/link-pc", headers=bearer(ADMIN))
    assert status == 200, cuerpo
    link = urllib.parse.urlsplit(json.loads(cuerpo)["url"]).path.rsplit("/", 1)[1]
    status, _, cuerpo = relay.pedir("POST", "/api/asociar", {"link": link, "pc": "notebook"})
    assert status == 201 and json.loads(cuerpo)["publica"] is False
    token = json.loads(cuerpo)["token"]
    cadenas, agendas = _contar(relay, "publicar"), _contar(relay, "agenda")
    p = puente(token, publica=False)
    assert _con_estado(relay, token)
    threading.Event().wait(0.4)
    assert cadenas == [] and agendas == [] and "no publica" not in caplog.text
    cuenta_id = _cuenta_id(relay, token)
    assert relay.en_loop(lambda: relay.app[CADENAS].versiones(cuenta_id))["cadena"] is None
    assert p.info()["publica"] is False


def _asociar_por_la_web(relay, sesion, nombre_pc):
    status, _, cuerpo = relay.pedir("POST", "/api/links/pc", {}, sesion)
    assert status == 200, cuerpo
    link = urllib.parse.urlsplit(json.loads(cuerpo)["url"]).path.rsplit("/", 1)[1]
    status, _, cuerpo = relay.pedir("POST", "/api/asociar", {"link": link, "pc": nombre_pc})
    assert status == 201, cuerpo
    return json.loads(cuerpo)


def test_reinstalar_asociando_antes_de_desvincular_la_vieja_pasa_a_publicar(relay, puente):
    """La PC reinstalada se asocia (como receptor, porque la vieja sigue en la cuenta) y después se desvincula la vieja
    desde la web: la nueva se entera (el sitio le corta el control y la bienvenida le dice que publica) y publica."""
    token_vieja = registrar(relay, "ana", "vieja")
    sesion = entrar(relay, token_vieja)
    cuenta_id = _cuenta_id(relay, token_vieja)
    nueva = _asociar_por_la_web(relay, sesion, "nueva")
    assert nueva["publica"] is False
    p = puente(nueva["token"], publica=False)
    assert _con_estado(relay, nueva["token"])
    pc_vieja = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token_vieja)).id
    assert relay.pedir("DELETE", f"/api/pcs/{pc_vieja}", headers=sesion)[0] == 204
    assert _publicadas(relay, cuenta_id, 2)
    assert p.info()["publica"] is True
    estado = json.loads(relay.pedir("GET", "/api/estado", headers=sesion)[2])
    assert [(r["nombre"], r["publica"]) for r in estado["receptores"]] == [("nueva", True)]


def test_reinstalar_desvinculando_antes_la_vieja_la_nueva_publica(relay, puente):
    token_vieja = registrar(relay, "ana", "vieja")
    sesion = entrar(relay, token_vieja)
    cuenta_id = _cuenta_id(relay, token_vieja)
    pc_vieja = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token_vieja)).id
    assert relay.pedir("DELETE", f"/api/pcs/{pc_vieja}", headers=sesion)[0] == 204
    nueva = _asociar_por_la_web(relay, sesion, "nueva")
    assert nueva["publica"] is True
    p = puente(nueva["token"], publica=True)
    assert _publicadas(relay, cuenta_id, 2)
    assert p.info()["publica"] is True


def test_orden_del_sitio_sintoniza(relay, puente):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    radio = RadioFalsa()
    puente(token, radio)
    assert _con_estado(relay, token)
    status, _, cuerpo = relay.pedir("POST", "/api/sintonizar", {"estacion": "Más Jazz"}, sesion)
    assert (status, json.loads(cuerpo)) == (200, {"ok": True})
    assert radio.ordenes == [("sintonizar", "Más Jazz", False)]
    assert esperar(lambda: _receptor(relay, token).estado["estacion"] == "Más Jazz")
    status, _, cuerpo = relay.pedir("POST", "/api/sintonizar", {"estacion": "No existe"}, sesion)
    assert (status, json.loads(cuerpo)) == (409, {"error": "esa emisora no existe"})


def test_audio_por_demanda(relay, puente):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    gst = Codificadores()
    p = puente(token, difusores=gst.registro())
    assert _con_estado(relay, token)
    conexion = http.client.HTTPConnection("127.0.0.1", relay.puerto, timeout=5)
    conexion.request("GET", "/api/escuchar?calidad=64", headers=sesion)
    r = conexion.getresponse()
    try:
        assert r.status == 200
        assert esperar(lambda: p.info()["subiendo"] == [64] and gst.de(64))
        gst.de(64)[0].emitir(b"x" * 1000)
        assert r.read(1000) == b"x" * 1000
    finally:
        conexion.close()
    assert esperar(lambda: p.info()["subiendo"] == [], 3)          # sin oyentes, vencida la gracia, deja de subir


def test_token_rechazado_avisa(relay, puente, caplog):
    p = puente("un-token-que-el-sitio-no-conoce", espera_401=60)
    assert esperar(lambda: p.info()["error"] is not None)
    assert p.info()["error"] == "el sitio no reconoce esta PC: registrala con `cassette registrar`"
    assert not p.info()["conectado"] and "no reconoce esta PC" in caplog.text


def test_reconexion_sin_cambios_vuelve_a_tomar_la_agenda_del_sitio(relay, puente):
    """El dueño pierde el control; mientras tanto puede haber saltado solo localmente (la operación se descarta). Al volver, la
    bienvenida trae la misma versión de la agenda: la PC la toma igual (no es «lo que ya tiene»), y el desfase del reloj es el
    nuevo."""
    token = registrar(relay, "ana")
    cuenta_id = _cuenta_id(relay, token)
    radio = RadioQueTomaAgendas()
    p = puente(token, radio)
    assert _publicadas(relay, cuenta_id, 2)
    radio.tomadas.clear()
    r = _receptor(relay, token)
    relay.en_loop(lambda: r.cortar_control())
    assert esperar(lambda: not p.conectado())
    assert esperar(lambda: p.conectado())
    assert esperar(lambda: "Rock" in radio.tomadas), "la bienvenida trae la agenda del sitio pero la PC no la vuelve a aplicar"
