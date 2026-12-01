import asyncio
import calendar

import pytest

from ayudas_relay import S3Falso
from cassette_relay.config import Ajustes
from cassette_relay.piezas import MAX_BYTES, Piezas

A, B, C = ("a" * 32), ("b" * 32), ("c" * 32)


def clave(cuenta, id):
    return f"temas/{cuenta}/{id}.opus"


def _t(año, mes, dia=15, hora=12):
    return float(calendar.timegm((año, mes, dia, hora, 0, 0)))


class Reloj:
    def __init__(self, t=_t(2026, 12)):
        self.t = t

    def __call__(self):
        return self.t


def armar(**ajustes):
    base = dict(codigo_grupo="x" * 8, clave_admin="y" * 8, piezas_max_bytes=10)
    s3, reloj = S3Falso(), Reloj()
    return Piezas(s3, Ajustes(**{**base, **ajustes}), reloj=reloj), s3, reloj


def correr(escenario, **ajustes):
    async def principal():
        piezas, s3, reloj = armar(**ajustes)
        return await escenario(piezas, s3, reloj)
    return asyncio.run(principal())


async def subir(piezas, s3, cuenta, id, tamano):
    """Reserva y sube de verdad (la PC y el sitio)."""
    r = await piezas.reservar(cuenta, id, tamano)
    assert r["estado"] == "subila", r
    s3.subir(clave(cuenta, id))
    assert await piezas.subida(cuenta, id)


def test_reservar_y_subir_deja_la_pieza_lista():
    async def escenario(piezas, s3, reloj):
        assert piezas.consultar(1, [A]) == {A: "falta"}
        r = await piezas.reservar(1, A, 4)
        assert r == {"estado": "subila", "url": f"https://s3.falso/temas/1/{A}.opus?firma=sube&vence=300",
                     "encabezados": {"Content-Length": "4", "Content-Type": "audio/ogg"}}
        assert piezas.consultar(1, [A]) == {A: "reservada"}
        assert piezas.usado() == 4
        s3.subir(clave(1, A))
        assert await piezas.subida(1, A) is True
        assert piezas.consultar(1, [A]) == {A: "lista"}
        assert piezas.usado() == 4
        b = piezas.bajada(2, 1, A)
        assert b == {"estado": "lista", "url": f"https://s3.falso/temas/1/{A}.opus?firma=baja&vence=120", "tamano": 4}
    correr(escenario)


def test_consultar_distingue_cuentas_e_ids():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 3)
        assert piezas.consultar(1, [A, B]) == {A: "lista", B: "falta"}
        assert piezas.consultar(2, [A]) == {A: "falta"}          # el mismo id de otra cuenta no es esta pieza
        assert piezas.bajada(2, 2, A) == {"estado": "falta"}
    correr(escenario)


def test_reservar_lo_que_ya_esta_da_ya_esta():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 3)
        firmas = len(s3.subidas)
        assert await piezas.reservar(1, A, 3) == {"estado": "ya_esta"}
        assert len(s3.subidas) == firmas                          # no firmó otro link
        r = await piezas.reservar(1, B, 3)                         # una reserva vigente tampoco se pide dos veces
        assert r["estado"] == "subila"
        assert await piezas.reservar(1, B, 3) == {"estado": "ya_esta"}
        assert len(s3.subidas) == firmas + 1
    correr(escenario)


def test_reserva_vencida_se_libera():
    async def escenario(piezas, s3, reloj):
        assert (await piezas.reservar(1, A, 8))["estado"] == "subila"
        assert (await piezas.reservar(1, B, 8))["estado"] == "sin_lugar"       # A está reservada y vigente
        s3.subir(clave(1, A))                                                   # subió pero nunca avisó
        reloj.t += 901
        assert piezas.consultar(1, [A]) == {A: "falta"}
        assert (await piezas.reservar(1, B, 8))["estado"] == "subila"           # la vencida hizo lugar
        assert clave(1, A) in s3.borradas and clave(1, A) not in s3.objetos     # y no queda lo que subió
        assert piezas.usado() == 8
        assert await piezas.subida(1, A) is False                               # avisar tarde no la resucita
    correr(escenario)


def test_reservar_hace_lugar_borrando_lo_menos_usado():
    async def escenario(piezas, s3, reloj):
        for i, id in enumerate((A, B, C)):
            reloj.t += 1000
            await subir(piezas, s3, 1, id, 3)
        reloj.t += 1000
        piezas.bajada(2, 1, A)                 # A se usó hace poco: ahora lo menos usado es B
        reloj.t += 1000
        assert piezas.usado() == 9
        r = await piezas.reservar(1, "d" * 32, 3)
        assert r["estado"] == "subila"
        assert s3.borradas == [clave(1, B)]
        assert piezas.consultar(1, [A, B, C]) == {A: "lista", B: "falta", C: "lista"}
        assert piezas.usado() == 9 and piezas.usado() <= 10
    correr(escenario)


def test_hace_lugar_borrando_varias_si_hace_falta():
    async def escenario(piezas, s3, reloj):
        for id in (A, B, C):
            reloj.t += 1000
            await subir(piezas, s3, 1, id, 3)
        reloj.t += 1000
        assert (await piezas.reservar(2, "d" * 32, 7))["estado"] == "subila"
        assert s3.borradas == [clave(1, A), clave(1, B)]
        assert piezas.usado() == 3 + 7
    correr(escenario)


def test_no_borra_reservadas_ni_firmadas_hace_menos_de_10_min():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, B, 4)                                    # lista
        reloj.t += 100
        assert (await piezas.reservar(1, A, 4))["estado"] == "subila"       # reservada (vence a los 900 s)
        reloj.t += 200
        piezas.bajada(2, 1, B)                                              # B se firmó para bajar a los 300 s
        reloj.t += 299
        assert (await piezas.reservar(1, C, 4))["estado"] == "sin_lugar"    # B hace 299 s, A reservada
        assert s3.borradas == [] and piezas.usado() <= 10
        assert piezas.consultar(1, [A, B]) == {A: "reservada", B: "lista"}
        reloj.t += 351                                                      # t0 + 950: B pasó los 10 min, A sigue
        assert (await piezas.reservar(1, C, 4))["estado"] == "subila"
        assert s3.borradas == [clave(1, B)]
        assert piezas.consultar(1, [A, B, C]) == {A: "reservada", B: "falta", C: "reservada"}
    correr(escenario)


def test_no_borra_nada_si_aun_borrando_todo_lo_posible_no_entra():
    async def escenario(piezas, s3, reloj):
        assert (await piezas.reservar(1, A, 8))["estado"] == "subila"       # reservada: intocable
        await subir(piezas, s3, 1, B, 1)
        reloj.t += 700
        assert (await piezas.reservar(1, C, 5))["estado"] == "sin_lugar"    # borrando B solo quedan 2: no entra
        assert s3.borradas == []                                            # y B no se borró para nada
        assert piezas.consultar(1, [B]) == {B: "lista"}
    correr(escenario)


def test_si_el_borrado_falla_no_se_reserva_ni_se_pierde_la_pieza():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 8)
        reloj.t += 5000
        s3.falla_al_borrar = True
        assert (await piezas.reservar(1, B, 8))["estado"] == "sin_lugar"
        assert piezas.consultar(1, [A, B]) == {A: "lista", B: "falta"}
        assert piezas.usado() == 8
        s3.falla_al_borrar = False
        assert (await piezas.reservar(1, B, 8))["estado"] == "subila"
    correr(escenario)


@pytest.mark.parametrize("tamano", [0, -1, MAX_BYTES + 1, 4.5, "4", None, True])
def test_tamano_mayor_que_50_mb_o_no_positivo_no_se_reserva(tamano):
    async def escenario(piezas, s3, reloj):
        with pytest.raises(ValueError):
            await piezas.reservar(1, A, tamano)
        assert s3.subidas == [] and piezas.usado() == 0
    correr(escenario, piezas_max_bytes=10 * MAX_BYTES)


def test_el_maximo_de_una_pieza_se_reserva():
    async def escenario(piezas, s3, reloj):
        assert (await piezas.reservar(1, A, MAX_BYTES))["estado"] == "subila"
    correr(escenario, piezas_max_bytes=MAX_BYTES)


def test_subida_con_otro_tamano_se_borra():
    async def escenario(piezas, s3, reloj):
        await piezas.reservar(1, A, 4)
        s3.subir(clave(1, A), tamano=5)
        assert await piezas.subida(1, A) is False
        assert s3.borradas == [clave(1, A)] and clave(1, A) not in s3.objetos
        assert piezas.consultar(1, [A]) == {A: "falta"} and piezas.usado() == 0
    correr(escenario)


def test_subida_que_no_llego_libera_la_reserva():
    async def escenario(piezas, s3, reloj):
        await piezas.reservar(1, A, 4)
        assert await piezas.subida(1, A) is False                   # nunca subió nada
        assert piezas.consultar(1, [A]) == {A: "falta"} and piezas.usado() == 0
        assert await piezas.subida(1, B) is False                   # ni reservó
    correr(escenario)


def test_subida_repetida_de_una_lista_sigue_siendo_ok():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 4)
        heads = s3.heads
        assert await piezas.subida(1, A) is True
        assert s3.heads == heads
    correr(escenario)


def test_al_80_por_ciento_de_clase_b_deja_de_firmar():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 1)         # el head de la verificación es 1 de clase B
        assert piezas.uso_del_mes()["clase_b"] == 1 and not piezas.cortado()
        for _ in range(6):
            assert piezas.bajada(2, 1, A)["estado"] == "lista"
        assert piezas.uso_del_mes()["clase_b"] == 7 and not piezas.cortado()
        assert piezas.bajada(2, 1, A)["estado"] == "lista"          # el 8.º llega al 80 % de 10: es el último
        assert piezas.cortado()
        assert piezas.bajada(2, 1, A) == {"estado": "cortado"}
        assert (await piezas.reservar(1, B, 1)) == {"estado": "cortado"}
        assert piezas.uso_del_mes()["clase_b"] == 8                 # y ya no suma
    correr(escenario, piezas_limite_b=10)


def test_al_80_por_ciento_de_clase_a_deja_de_firmar():
    async def escenario(piezas, s3, reloj):
        for i in range(4):
            assert (await piezas.reservar(1, f"{i:032x}", 1))["estado"] == "subila"
        assert piezas.uso_del_mes()["clase_a"] == 4 and piezas.cortado()
        assert (await piezas.reservar(1, B, 1)) == {"estado": "cortado"}
    correr(escenario, piezas_limite_a=5, piezas_max_bytes=100)


def test_la_salida_corta_solo_si_hay_limite():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 5)
        assert piezas.bajada(2, 1, A)["estado"] == "lista"
        assert piezas.uso_del_mes()["salida"] == 5 and not piezas.cortado()
        assert piezas.bajada(2, 1, A)["estado"] == "lista"          # 10 de 10 = más del 80 %
        assert piezas.cortado() and piezas.bajada(2, 1, A) == {"estado": "cortado"}
    correr(escenario, piezas_limite_salida=10, piezas_max_bytes=100)


def test_sin_limite_de_salida_no_corta_por_salida():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 5)
        for _ in range(50):
            assert piezas.bajada(2, 1, A)["estado"] == "lista"
        assert piezas.uso_del_mes()["salida"] == 250 and not piezas.cortado()
    correr(escenario, piezas_max_bytes=100, piezas_links_hora=1000)


def test_limite_de_links_por_hora_por_cuenta():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 1)
        for _ in range(240):
            assert piezas.bajada(2, 1, A)["estado"] == "lista"
        assert piezas.bajada(2, 1, A) == {"estado": "limite"}       # el 241.º
        assert piezas.bajada(3, 1, A)["estado"] == "lista"          # otra cuenta no tiene este problema
        assert len(s3.bajadas) == 241                               # y el que dio límite no se firmó
        reloj.t += 3601
        assert piezas.bajada(2, 1, A)["estado"] == "lista"
    correr(escenario, piezas_max_bytes=100, piezas_limite_b=10**6)


def test_el_limite_de_links_se_mide_en_una_ventana_deslizante():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 1)
        for _ in range(3):
            assert piezas.bajada(2, 1, A)["estado"] == "lista"
            reloj.t += 1000
        # el primero salió hace 3000 s: quedan 3 en la última hora... el 4.º entra recién cuando vence el primero
        assert piezas.bajada(2, 1, A) == {"estado": "limite"}
        reloj.t += 601
        assert piezas.bajada(2, 1, A)["estado"] == "lista"
    correr(escenario, piezas_max_bytes=100, piezas_links_hora=3, piezas_limite_b=10**6)


def test_cambio_de_mes_reinicia_contadores_pero_no_un_corte_manual():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 1)
        for _ in range(7):
            piezas.bajada(2, 1, A)
        assert piezas.cortado()                                     # por uso
        reloj.t = _t(2027, 1, 2)
        assert not piezas.cortado()
        assert piezas.uso_del_mes() == {"clase_a": 0, "clase_b": 0, "salida": 0, "almacenamiento": 1}
        assert piezas.bajada(2, 1, A)["estado"] == "lista"
        piezas.cortar("el proveedor dice que el uso real pasó el 90 %")
        assert piezas.cortado()
        reloj.t = _t(2027, 2, 2)
        assert piezas.cortado() and piezas.motivo_del_corte() == "el proveedor dice que el uso real pasó el 90 %"
        assert piezas.bajada(2, 1, A) == {"estado": "cortado"}
        assert (await piezas.reservar(1, B, 1)) == {"estado": "cortado"}
        piezas.reanudar()
        assert not piezas.cortado() and piezas.bajada(2, 1, A)["estado"] == "lista"
    correr(escenario, piezas_max_bytes=100, piezas_limite_b=10)


def test_borrar_cuenta_borra_sus_piezas():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 2)
        await subir(piezas, s3, 1, B, 2)
        await subir(piezas, s3, 2, A, 2)
        assert (await piezas.reservar(1, C, 2))["estado"] == "subila"           # una reservada también
        await piezas.borrar_cuenta(1)
        assert sorted(s3.borradas) == sorted(clave(1, i) for i in (A, B, C))
        assert piezas.consultar(1, [A, B, C]) == {A: "falta", B: "falta", C: "falta"}
        assert piezas.consultar(2, [A]) == {A: "lista"}
        assert piezas.usado() == 2 and clave(2, A) in s3.objetos
    correr(escenario, piezas_max_bytes=100)


def test_borrar_cuenta_sigue_aunque_el_almacenamiento_falle():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 2)
        s3.falla_al_borrar = True
        await piezas.borrar_cuenta(1)                               # no lanza: queda para la regla de 7 días
        assert piezas.consultar(1, [A]) == {A: "falta"} and piezas.usado() == 0
    correr(escenario, piezas_max_bytes=100)


def test_sucio_dice_si_hay_algo_que_guardar():
    async def escenario(piezas, s3, reloj):
        assert not piezas.sucio
        await piezas.reservar(1, A, 2)
        assert piezas.sucio
    correr(escenario)
