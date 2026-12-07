"""El contador de los bytes que pasan por el TURN de Cloudflare, por mes: con la base en memoria (que puede fallar a
pedido) y un reloj a mano."""
import asyncio
import calendar
import logging

from cassette_relay.almacen import AlmacenMemoria
from cassette_relay.contador_turn import ContadorTurn

TOPE = 1000


def _t(año, mes, dia=15):
    return float(calendar.timegm((año, mes, dia, 12, 0, 0)))


class AlmacenContado(AlmacenMemoria):
    """Lleva la cuenta de lo que se suma y puede fallar a pedido (`fallas_sumar`, `fallas_leer`)."""

    def __init__(self):
        super().__init__()
        self.sumas: list[tuple[str, int]] = []
        self.fallas_sumar = 0
        self.fallas_leer = 0

    async def sumar_trafico(self, mes, bytes_):
        if self.fallas_sumar:
            self.fallas_sumar -= 1
            raise ConnectionError("postgres://usuario:secreta@host/base")
        self.sumas.append((mes, bytes_))
        return await super().sumar_trafico(mes, bytes_)

    async def trafico(self, mes):
        if self.fallas_leer:
            self.fallas_leer -= 1
            raise ConnectionError("postgres://usuario:secreta@host/base")
        return await super().trafico(mes)


def _armar(ahora=None):
    ahora = ahora if ahora is not None else [_t(2026, 11)]
    almacen = AlmacenContado()
    return ContadorTurn(almacen, TOPE, reloj=lambda: ahora[0]), almacen, ahora


def test_suma_y_agota_en_el_tope_exacto():
    async def principal():
        c, almacen, _ = _armar()
        assert c.estado() == {"usado": 0, "tope": TOPE} and not c.agotado()
        c.sumar(TOPE - 1)
        assert c.estado()["usado"] == TOPE - 1 and not c.agotado()
        c.sumar(1)
        assert c.agotado()
        await c.guardar()
        assert await almacen.trafico("turn:2026-11") == TOPE        # la clave del mes, aparte de la del tráfico del sitio
        assert await almacen.trafico("2026-11") == 0
        assert c.agotado()
    asyncio.run(principal())


def test_sumar_cero_o_negativo_no_hace_nada():
    async def principal():
        c, almacen, _ = _armar()
        c.sumar(0)
        c.sumar(-5)
        await asyncio.sleep(0.01)
        assert c.estado()["usado"] == 0 and almacen.sumas == []
    asyncio.run(principal())


def test_sumar_guarda_en_una_tarea_aparte():
    async def principal():
        c, almacen, _ = _armar()
        c.sumar(10)
        assert almacen.sumas == []                      # sumar no espera a la base
        await asyncio.sleep(0.01)
        assert almacen.sumas == [("turn:2026-11", 10)]
        assert c.estado()["usado"] == 10
    asyncio.run(principal())


def test_cambio_de_mes_vuelve_a_cero_sin_reiniciar():
    async def principal():
        c, almacen, ahora = _armar([_t(2026, 11, 30)])
        c.sumar(TOPE)
        await c.guardar()
        assert c.agotado()
        ahora[0] = _t(2026, 12, 1)
        assert not c.agotado() and c.estado()["usado"] == 0
        c.sumar(7)
        await c.guardar()
        assert await almacen.trafico("turn:2026-12") == 7 and await almacen.trafico("turn:2026-11") == TOPE
        assert c.estado()["usado"] == 7
    asyncio.run(principal())


def test_el_mes_cambia_en_utc():
    async def principal():
        c, _, ahora = _armar([float(calendar.timegm((2026, 11, 30, 23, 59, 59)))])
        c.sumar(TOPE)
        assert c.agotado()
        ahora[0] += 1                                    # 00:00:00 UTC del 1 de diciembre
        assert not c.agotado()
    asyncio.run(principal())


def test_si_la_base_falla_no_se_pierde_nada_y_se_reintenta(caplog):
    caplog.set_level(logging.DEBUG)

    async def principal():
        c, almacen, _ = _armar()
        almacen.fallas_sumar = 2
        c.sumar(300)
        await asyncio.sleep(0.01)
        assert almacen.sumas == [] and c.estado()["usado"] == 300      # en memoria no baja
        c.sumar(400)
        await asyncio.sleep(0.01)
        assert almacen.sumas == [] and c.estado()["usado"] == 700
        c.sumar(100)                                                    # la tercera sí entra, con todo lo pendiente
        await asyncio.sleep(0.01)
        assert almacen.sumas == [("turn:2026-11", 800)]
        assert c.estado()["usado"] == 800
        assert await almacen.trafico("turn:2026-11") == 800
    asyncio.run(principal())
    texto = caplog.text
    assert "secreta" not in texto and "postgres://" not in texto


def test_la_base_caida_igual_corta_al_tope():
    async def principal():
        c, almacen, _ = _armar()
        almacen.fallas_sumar = 99
        c.sumar(TOPE)
        await asyncio.sleep(0.01)
        assert c.agotado()
    asyncio.run(principal())


def test_cargar_toma_el_maximo():
    async def principal():
        c, almacen, _ = _armar()
        await almacen.sumar_trafico("turn:2026-11", 600)
        c.sumar(50)                                      # contado antes de cargar
        await c.cargar()
        assert c.estado()["usado"] == 650                # lo de la base más lo pendiente
        await c.cargar()                                 # cargar de nuevo no duplica ni baja
        assert c.estado()["usado"] == 650
        await almacen.sumar_trafico("turn:2026-11", 100)
        await c.cargar()
        assert c.estado()["usado"] == 750
    asyncio.run(principal())


def test_cargar_con_la_base_caida_arranca_en_cero_y_no_lanza(caplog):
    async def principal():
        c, almacen, _ = _armar()
        almacen.fallas_leer = 1
        await c.cargar()
        assert c.estado()["usado"] == 0
    asyncio.run(principal())
    assert "secreta" not in caplog.text


def test_al_apagar_guardar_deja_todo_en_la_base():
    async def principal():
        c, almacen, _ = _armar()
        c.sumar(5)
        c.sumar(6)
        await c.guardar()
        assert await almacen.trafico("turn:2026-11") == 11
    asyncio.run(principal())


def test_lo_sumado_durante_un_guardado_se_guarda_solo_sin_otra_suma():
    async def principal():
        c, almacen, _ = _armar()
        suelta = asyncio.Event()
        original = almacen.sumar_trafico

        async def lenta(mes, bytes_):
            await suelta.wait()
            return await original(mes, bytes_)
        almacen.sumar_trafico = lenta
        c.sumar(10)
        await asyncio.sleep(0)          # el guardado arranca y queda esperando a la base
        c.sumar(5)                      # entra mientras el guardado está en curso
        suelta.set()
        await asyncio.wait_for(c._tarea, 2)
        assert await almacen.trafico("turn:2026-11") == 15
    asyncio.run(principal())
