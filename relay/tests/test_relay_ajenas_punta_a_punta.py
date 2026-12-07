"""De punta a punta, emisoras de otras cadenas: dos cuentas en el sitio de verdad (en un hilo), cada una con su
`PuenteSitio` y sus `Ajenas` armados como `servicio.iniciar_sitio`. Beto sintoniza la emisora de Ana desde la API del
sitio y la oye con su agenda; la presencia, el cambio de agenda y el borrado de la emisora llegan donde tienen que llegar,
y nadie le manda órdenes al receptor de otra cuenta."""
import json
import threading
import time

import pytest

from ayudas_relay import CADENAS, CUENTAS, RECEPTORES, entrar, esperar, registrar, todo_el_log
from cassette_fm.ajenas import Ajenas
from cassette_fm.biblioteca import Estacion
from cassette_fm.puente_sitio import PuenteSitio
from test_relay_puente_sitio import EsperaCorta, RadioFalsa, dj_de, tema


class RadioConAjenas(RadioFalsa):
    """La `RadioFalsa` con lo que la radio de verdad le ofrece a `Ajenas`: sintonizar, actualizar y quitar una emisora de
    otra cadena (anota cada llamada) y decir qué sintonía tiene."""

    def __init__(self, propias=None):
        super().__init__()
        if propias is not None:
            self.lista = propias
            self.datos.update(estacion=propias[0].nombre, estaciones=[e.nombre for e in propias])
        self.datos["oyentes"] = 0
        self.ajena = None                  # (usuario, Estacion)
        self.llamadas = []
        self.publicada = lambda nombre: False

    def sintonia(self):
        if self.ajena is not None:
            return self.ajena[0], self.ajena[1].nombre
        return None, self.datos["estacion"]

    def sintonizar(self, nombre, oir_aca=True):
        self.ajena = None
        self.datos.pop("usuario", None)
        super().sintonizar(nombre, oir_aca)

    def sintonizar_ajena(self, usuario, estacion, ajuste_reloj=0.0, oir_aca=True):
        self.ajena = (usuario, estacion)
        self.llamadas.append(("sintonizar_ajena", usuario, estacion, ajuste_reloj))
        self.cambiar(estacion=estacion.nombre, usuario=usuario, encendida=True)

    def actualizar_ajena(self, usuario, estacion):
        if self.ajena is None or self.ajena[0] != usuario or self.ajena[1].nombre != estacion.nombre:
            return
        self.ajena = (usuario, estacion)
        self.llamadas.append(("actualizar_ajena", usuario, estacion))

    def quitar_ajena(self, usuario, nombre):
        if self.ajena is None or self.ajena[0] != usuario or self.ajena[1].nombre != nombre:
            return
        self.ajena = None
        self.llamadas.append(("quitar_ajena", usuario, nombre))
        self.datos.pop("usuario", None)
        self.cambiar(encendida=False)

    def republicada(self):
        pass

    def de(self, tipo):
        return [l for l in self.llamadas if l[0] == tipo]


def _rock(*temas, **campos):
    return Estacion("Rock", tuple(temas), fuente="spotify", **campos)


class Mundo:
    """El sitio, la cuenta de Ana (publica Rock y Jazz) y la de Beto (publica Pop), con sus PCs conectadas."""

    def __init__(self, relay, caplog):
        self.relay = relay
        self.caplog = caplog
        self.puentes, self.tokens, self.mensajes = [], [], {}

    def pc(self, usuario, radio):
        token = registrar(self.relay, usuario)
        self.tokens.append(token)
        mensajes = self.mensajes.setdefault(usuario, [])
        p = PuenteSitio(radio, None, self.relay.url, lambda: token, True, dj_de, espera=EsperaCorta(),
                        intervalo_publicacion=0.1, entre_cadenas=0.3, usuario=usuario)
        ajenas = Ajenas(radio, p.pedir_emisora, lambda: p.info()["usuario"], lambda: p.desfase_reloj)
        p.al_mensaje = lambda m, ajenas=ajenas, mensajes=mensajes: (mensajes.append(m), ajenas.al_mensaje(m))
        p.ajenas = ajenas
        radio.publicada = p.publica_emisora
        p.iniciar()
        self.puentes.append(p)
        cuenta_id = self.relay.en_loop(lambda: self.relay.app[CUENTAS].pc_de_token(token)).cuenta_id
        assert esperar(lambda: self._con_estado(cuenta_id)), f"la PC de {usuario} no llegó al sitio"
        assert esperar(lambda: self.relay.en_loop(lambda: self.relay.app[CADENAS].versiones(cuenta_id))["cadena"]
                       is not None)
        return p, entrar(self.relay, token), cuenta_id, ajenas

    def _con_estado(self, cuenta_id):
        return self.relay.en_loop(lambda: any(r.en_linea and r.estado is not None
                                              for r in self.relay.app[RECEPTORES].de_cuenta(cuenta_id)))

    def get(self, ruta, sesion):
        status, _, cuerpo = self.relay.pedir("GET", ruta, headers=sesion)
        return status, json.loads(cuerpo)

    def presencia(self, sesion):
        return self.get("/api/presencia", sesion)[1]["escuchando"]


@pytest.fixture
def mundo(relay, caplog):
    m = Mundo(relay, caplog)
    yield m
    for p in m.puentes:
        p.cerrar()
    texto = todo_el_log(caplog)
    for token in m.tokens:
        assert token not in texto


def _con_dos_cuentas(mundo):
    """Ana con Rock (2 temas, corrimiento 12.5) y Jazz; Beto con una propia. Devuelve lo de cada una."""
    radio_ana = RadioConAjenas([_rock(tema(1), tema(2), corrimiento=12.5),
                                Estacion("Jazz", (tema(3),), fuente="spotify")])
    radio_beto = RadioConAjenas([Estacion("Pop", (tema(7),), fuente="spotify")])
    ana = mundo.pc("ana", radio_ana)
    beto = mundo.pc("beto", radio_beto)
    return radio_ana, ana, radio_beto, beto


def _a_rock(mundo, sesion):
    return mundo.relay.pedir("POST", "/api/sintonizar", {"usuario": "ana", "estacion": "Rock"}, sesion)


def _beto_en_rock(mundo, radio_beto, sesion_beto):
    """Beto ya suena la de Ana y el sitio ya lo sabe (la `sintonia` de su último estado)."""
    assert esperar(lambda: radio_beto.de("sintonizar_ajena"))
    assert esperar(lambda: mundo.get("/api/estado", sesion_beto)[1]["receptor"]["radio"]["sintonia"]
                   == {"usuario": "ana", "emisora": "Rock"})


def test_b_escucha_la_emisora_de_a(mundo):
    radio_ana, ana, radio_beto, (_, sesion_beto, _, _) = _con_dos_cuentas(mundo)
    status, _, cuerpo = _a_rock(mundo, sesion_beto)
    assert (status, json.loads(cuerpo)) == (200, {"ok": True})
    assert esperar(lambda: radio_beto.de("sintonizar_ajena"))
    _, usuario, estacion, _ = radio_beto.de("sintonizar_ajena")[0]
    assert usuario == "ana" and estacion.nombre == "Rock"
    assert [t.uri for t in estacion.pistas] == [tema(1).uri, tema(2).uri] and estacion.corrimiento == pytest.approx(12.5, abs=1.0)
    assert radio_beto.sintonia() == ("ana", "Rock")
    assert radio_ana.llamadas == [] and radio_ana.ordenes == []            # la radio de Ana ni se enteró
    # el sitio ve a Beto sintonizado en la emisora de Ana
    _beto_en_rock(mundo, radio_beto, sesion_beto)


def test_cambio_de_agenda_de_a_llega_a_b(mundo):
    """El sitio es el árbitro de la agenda: un cambio (acá, un pedido de la dueña, como lo manda su PC) se reparte a Beto."""
    radio_ana, (_, _, cuenta_ana, _), radio_beto, (_, sesion_beto, _, _) = _con_dos_cuentas(mundo)
    assert _a_rock(mundo, sesion_beto)[0] == 200
    _beto_en_rock(mundo, radio_beto, sesion_beto)
    inicio = time.time() + 300
    hecha = mundo.relay.en_loop(lambda: mundo.relay.app[CADENAS].operar(
        cuenta_ana, "Rock", {"op": "pedido_encolado", "usuario": "ana", "emisora": "Rock",
                             "tema": {"uri": tema(9).uri, "duracion": tema(9).duracion, "titulo": "t", "artista": None,
                                      "cancion": None, "album": None, "isrc": None}, "inicio": inicio}, "ana", True))
    assert isinstance(hecha, dict)
    assert esperar(lambda: radio_beto.de("actualizar_ajena"), timeout=2.0)
    _, usuario, estacion = radio_beto.de("actualizar_ajena")[-1]
    assert usuario == "ana" and estacion.corrimiento == pytest.approx(12.5, abs=1.0)
    assert [(p.pista.uri, p.inicio) for p in estacion.pedidos] == [(tema(9).uri, inicio)]
    assert [t.uri for t in estacion.pistas] == [tema(1).uri, tema(2).uri]     # el catálogo no cambió


def test_presencia_de_b_la_ve_a_no_b(mundo):
    radio_ana, (_, sesion_ana, _, ajenas_ana), radio_beto, (_, sesion_beto, _, ajenas_beto) = _con_dos_cuentas(mundo)
    assert mundo.presencia(sesion_ana) == [] and mundo.presencia(sesion_beto) == []
    assert _a_rock(mundo, sesion_beto)[0] == 200
    assert esperar(lambda: radio_beto.de("sintonizar_ajena"))
    radio_beto.cambiar(oyentes=2)                   # alguien escucha en la radio de Beto
    esperado = [{"usuario": "beto", "nombre": "Beto", "sintonia": {"usuario": "ana", "emisora": "Rock"}}]
    assert esperar(lambda: mundo.presencia(sesion_ana) == esperado)
    assert mundo.presencia(sesion_beto) == []                              # nunca te mostrás a vos mismo
    # la PC de Ana recibe la presencia con Beto (a lo sumo una vez por segundo, solo si cambió)
    assert esperar(lambda: ajenas_ana.presencia() is not None
                   and [e["usuario"] for e in ajenas_ana.presencia()] == ["beto"], timeout=3.0)
    # en la lista de cadenas, Beto figura en la emisora de Ana para Ana y no para él
    rock = next(e for c in mundo.get("/api/cadenas", sesion_ana)[1]["cadenas"] if c["usuario"] == "ana"
                for e in c["emisoras"] if e["nombre"] == "Rock")
    assert rock["oyentes"] == [{"usuario": "beto", "nombre": "Beto"}]
    rock_beto = next(e for c in mundo.get("/api/cadenas", sesion_beto)[1]["cadenas"] if c["usuario"] == "ana"
                     for e in c["emisoras"] if e["nombre"] == "Rock")
    assert rock_beto["oyentes"] == []
    # sin oyentes, Beto deja de figurar
    radio_beto.cambiar(oyentes=0)
    assert esperar(lambda: mundo.presencia(sesion_ana) == [])


def test_a_borra_rock_y_b_se_apaga(mundo):
    radio_ana, _, radio_beto, (_, sesion_beto, _, _) = _con_dos_cuentas(mundo)
    assert _a_rock(mundo, sesion_beto)[0] == 200
    _beto_en_rock(mundo, radio_beto, sesion_beto)
    radio_ana.lista = [e for e in radio_ana.lista if e.nombre != "Rock"]       # un rescan, sin avisar
    assert esperar(lambda: radio_beto.de("quitar_ajena"), timeout=3.0)
    assert radio_beto.de("quitar_ajena")[0][1:] == ("ana", "Rock")
    assert radio_beto.datos["encendida"] is False and radio_beto.ajena is None
    # y sintonizarla de nuevo ya no se puede
    status, _, cuerpo = _a_rock(mundo, sesion_beto)
    assert status == 404 and "error" in json.loads(cuerpo)


def test_b_no_puede_cambiarle_la_emisora_a_a(mundo):
    radio_ana, (_, _, cuenta_ana, _), radio_beto, (_, sesion_beto, _, _) = _con_dos_cuentas(mundo)
    pc_ana = mundo.relay.en_loop(lambda: mundo.relay.app[CUENTAS].pcs_de(cuenta_ana))[0].id
    for ruta, cuerpo in (("/api/sintonizar", {"usuario": "ana", "estacion": "Rock"}), ("/api/siguiente", {}),
                         ("/api/anterior", {}), ("/api/saltar", {})):
        status, _, crudo = mundo.relay.pedir("POST", f"{ruta}?pc={pc_ana}", cuerpo, sesion_beto)
        assert status == 404 and json.loads(crudo) == {"error": "esa PC no es de tu cuenta"}, ruta
    threading.Event().wait(0.3)
    assert radio_ana.ordenes == [] and radio_ana.llamadas == []
