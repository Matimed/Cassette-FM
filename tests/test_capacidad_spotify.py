import threading
from pathlib import Path

from cassette_fm.capacidad_spotify import CapacidadSpotify
from cassette_fm.config import ConfigSpotify
from cassette_fm.spotify.api import ErrorSpotify


class ClienteFalso:
    def __init__(self, respuesta=None, error=None):
        self.respuesta = respuesta if respuesta is not None else {"product": "premium"}
        self.error = error
        self.pedidos = []

    def get(self, ruta, params=None):
        self.pedidos.append(ruta)
        if self.error is not None:
            raise self.error
        return self.respuesta


def crear(cliente=None, activo=True, soloist=True):
    config = ConfigSpotify(activo=activo, soloist_bin=Path("/x/soloist"))
    cap = CapacidadSpotify(config, cliente, existe=lambda ruta: soloist)
    cambios = []
    cap.al_cambiar = cambios.append
    return cap, cambios


def test_sin_saber_el_producto_se_da_por_disponible():
    cap, _ = crear(ClienteFalso())
    assert cap.puede() is True


def test_spotify_inactivo_no_puede_ni_pide_nada():
    cliente = ClienteFalso()
    cap, cambios = crear(cliente, activo=False)
    cap.comprobar()
    assert cap.puede() is False and cliente.pedidos == [] and cambios == []


def test_sin_soloist_no_puede():
    cap, _ = crear(ClienteFalso(), soloist=False)
    assert cap.puede() is False


def test_sin_cliente_solo_cuenta_la_config():
    cap, _ = crear(None)
    cap.comprobar()
    assert cap.puede() is True


def test_cuenta_premium_puede_y_no_avisa_cambio():
    cliente = ClienteFalso({"product": "premium"})
    cap, cambios = crear(cliente)
    cap.comprobar()
    assert cap.puede() is True and cliente.pedidos == ["/me"] and cambios == []


def test_cuenta_free_no_puede_y_avisa_el_cambio():
    cap, cambios = crear(ClienteFalso({"product": "free"}))
    cap.comprobar()
    assert cap.puede() is False and cambios == [False]


def test_error_de_red_conserva_el_valor_anterior():
    cliente = ClienteFalso({"product": "free"})
    cap, cambios = crear(cliente)
    cap.comprobar()
    cliente.error = ErrorSpotify("sin red")
    cap.comprobar()
    assert cap.puede() is False and cambios == [False]
    cap2, cambios2 = crear(ClienteFalso(error=ErrorSpotify("sin red")))
    cap2.comprobar()
    assert cap2.puede() is True and cambios2 == []          # sin saber: disponible


def test_respuesta_sin_producto_no_cambia_nada():
    cap, cambios = crear(ClienteFalso({"id": "x"}))
    cap.comprobar()
    assert cap.puede() is True and cambios == []


def test_al_cambiar_solo_cuando_cambia():
    cliente = ClienteFalso({"product": "free"})
    cap, cambios = crear(cliente)
    cap.comprobar()
    cap.comprobar()
    cliente.respuesta = {"product": "premium"}
    cap.comprobar()
    cap.comprobar()
    assert cambios == [False, True]


def test_arrancar_comprueba_al_arrancar_y_para_con_el_evento():
    cliente = ClienteFalso({"product": "free"})
    cap, cambios = crear(cliente)
    parar = threading.Event()
    listo = threading.Event()
    cap.al_cambiar = lambda puede: (cambios.append(puede), listo.set())
    hilo = cap.arrancar(parar)
    assert listo.wait(5) and cambios == [False]
    parar.set()
    hilo.join(5)
    assert not hilo.is_alive()


def test_arrancar_sin_saber_el_producto_reintenta_pronto(monkeypatch):
    from cassette_fm import capacidad_spotify
    monkeypatch.setattr(capacidad_spotify, "_REINTENTO", 0.01)       # `_CADA` sigue siendo 6 h
    cliente = ClienteFalso({"product": "free"}, error=ErrorSpotify("sin red al arrancar"))
    cap, cambios = crear(cliente)
    parar = threading.Event()
    listo = threading.Event()
    cap.al_cambiar = lambda puede: (cambios.append(puede), listo.set())
    hilo = cap.arrancar(parar)
    cliente.error = None                                              # vuelve la red
    assert listo.wait(5) and cambios == [False]
    parar.set()
    hilo.join(5)
    assert not hilo.is_alive()


def test_arrancar_con_respuesta_sin_producto_no_reintenta_cada_5_min(monkeypatch):
    # un token sin `user-read-private`: `/me` contesta sin `product`; no es un corte de red, no se reintenta pronto
    from cassette_fm import capacidad_spotify
    monkeypatch.setattr(capacidad_spotify, "_REINTENTO", 0.01)
    monkeypatch.setattr(capacidad_spotify, "_CADA", 60)
    cliente = ClienteFalso({"id": "x"})
    cap, _ = crear(cliente)
    parar = threading.Event()
    hilo = cap.arrancar(parar)
    parar.wait(0.3)
    parar.set()
    hilo.join(5)
    assert cliente.pedidos == ["/me"] and cap.puede() is True
