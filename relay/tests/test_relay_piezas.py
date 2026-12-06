import asyncio
import calendar
import dataclasses
import json
import time

import pytest

from ayudas_relay import (ADMIN, AJUSTES_RAPIDOS, CUENTAS, PIEZAS, RelayEnHilo, S3Falso, bearer, entrar, esperar,
                          registrar)
from cassette_relay.almacen import AlmacenMemoria
from cassette_relay.config import Ajustes, ConfigS3
from cassette_relay.s3 import S3
from cassette_relay.piezas import MAX_BYTES, MAX_RESERVAS, MAX_VERIFICACIONES, OPERACIONES_HORA, Piezas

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
        r = await piezas.reservar(1, B, 3)
        assert r["estado"] == "subila"
        assert await piezas.reservar(1, B, 4) == {"estado": "ya_esta"}    # otro tamaño: la reserva vigente no cambia
        assert len(s3.subidas) == firmas + 1 and piezas.usado() == 6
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


@pytest.mark.parametrize("id", ["x", "../2/" + "a" * 27, "a" * 31, "A" * 32, "a" * 32 + "/", "a" * 32 + "\n", "", None, 5])
def test_un_id_mal_formado_no_firma_nada(id):
    async def escenario(piezas, s3, reloj):
        with pytest.raises(ValueError):
            await piezas.reservar(1, id, 4)
        assert s3.subidas == [] and piezas.usado() == 0 and not piezas.sucio
        assert piezas.bajada(2, 1, id)["estado"] == "falta" and s3.bajadas == []
    correr(escenario)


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


def test_subida_que_no_llego_no_libera_el_lugar_mientras_el_link_vale():
    async def escenario(piezas, s3, reloj):
        await piezas.reservar(1, A, 4)
        assert await piezas.subida(1, A) is False                   # nunca subió nada
        assert piezas.usado() == 4                                  # el link de 300 s sigue valiendo: sigue contando
        assert await piezas.subida(1, B) is False                   # ni reservó
    correr(escenario)


def test_avisar_la_subida_antes_de_subir_no_deja_subir_fuera_del_tope():
    """Con el link firmado todavía vigente, `pieza_subida` antes del PUT no puede soltar el lugar: la subida de después
    quedaría en el bucket sin que el índice la cuente."""
    async def escenario(piezas, s3, reloj):
        assert (await piezas.reservar(1, A, 6))["estado"] == "subila"
        assert await piezas.subida(1, A) is False
        assert (await piezas.reservar(1, B, 6))["estado"] == "sin_lugar"       # A sigue ocupando su lugar
        s3.subir(clave(1, A))                                       # el PUT llega, con el link todavía vigente
        assert piezas.usado() == 6 and s3.objetos == {clave(1, A): 6}
        reloj.t += 301                                              # el link ya venció: se suelta, borrando lo que haya
        assert (await piezas.reservar(1, B, 6))["estado"] == "subila"
        assert s3.borradas == [clave(1, A)] and clave(1, A) not in s3.objetos and piezas.usado() == 6
    correr(escenario)


def test_subida_con_otro_tamano_no_deja_a_otra_reserva_usar_el_lugar_mientras_se_borra():
    class Lento(S3Falso):
        def __init__(self):
            super().__init__()
            self.entro, self.sigue = asyncio.Event(), asyncio.Event()

        async def borrar(self, clave_):
            self.entro.set()
            await self.sigue.wait()
            raise ConnectionError("el almacenamiento no contesta")

    async def principal():
        s3, reloj = Lento(), Reloj()
        piezas = Piezas(s3, Ajustes(codigo_grupo="x" * 8, clave_admin="y" * 8, piezas_max_bytes=10), reloj=reloj)
        await piezas.reservar(1, A, 4)
        s3.subir(clave(1, A), tamano=5)
        verificando = asyncio.create_task(piezas.subida(1, A))
        await s3.entro.wait()                                       # borrando A (que sigue en el bucket con 5 bytes)
        reservando = asyncio.create_task(piezas.reservar(2, B, 6))
        await asyncio.sleep(0)
        s3.sigue.set()
        assert await verificando is False
        assert (await reservando)["estado"] == "sin_lugar"          # A no se pudo borrar y sigue contando: 5 + 6 > 10
        assert piezas.usado() == 5 <= 10
    asyncio.run(principal())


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


def test_la_bajada_con_arranque_cuenta_una_clase_b_y_un_link_mas():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 5)
        antes = piezas.uso_del_mes()["clase_b"]
        assert piezas.bajada(2, 1, A)["estado"] == "lista"
        assert piezas.uso_del_mes()["clase_b"] == antes + 1
        assert piezas.uso_del_dia()["clase_b"] == antes + 1
        assert piezas.bajada(2, 1, A, arranque=True)["estado"] == "lista"
        assert piezas.uso_del_mes()["clase_b"] == antes + 3             # dos GetObject más
        assert piezas.uso_del_dia()["clase_b"] == antes + 3
        assert piezas.uso_del_mes()["salida"] == 10                      # la salida cuenta el tamaño una vez por link
        assert len(piezas._links[2]) == 3                                # 1 + 2: el arranque entra de a dos en la cuota
        assert len(s3.bajadas) == 2                                      # pero se firmó un solo link por pedido
    correr(escenario, piezas_max_bytes=100, piezas_limite_b=10**6)


def test_un_arranque_sin_link_no_cuenta_nada():
    async def escenario(piezas, s3, reloj):
        assert piezas.bajada(2, 1, A, arranque=True) == {"estado": "falta"}
        await subir(piezas, s3, 1, A, 5)
        antes = piezas.uso_del_mes()["clase_b"]
        piezas.cortar("a mano")
        assert piezas.bajada(2, 1, A, arranque=True) == {"estado": "cortado"}
        assert piezas.uso_del_mes()["clase_b"] == antes
    correr(escenario, piezas_max_bytes=100, piezas_limite_b=10**6)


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
        assert piezas.uso_del_mes() == {"clase_a": 0, "clase_b": 0, "clase_c": 0, "salida": 0, "almacenamiento": 1}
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
        await piezas.borrar_cuenta(1)                               # no lanza
        assert piezas.usado() == 2                                  # sigue en el bucket: sigue contando para el tope
        s3.falla_al_borrar = False
        reloj.t += 901                                              # a los 900 s se reintenta antes de reservar
        assert (await piezas.reservar(2, B, 2))["estado"] == "subila"
        assert s3.borradas == [clave(1, A)] and piezas.usado() == 2
    correr(escenario, piezas_max_bytes=100)


def test_sucio_dice_si_hay_algo_que_guardar():
    async def escenario(piezas, s3, reloj):
        assert not piezas.sucio
        await piezas.reservar(1, A, 2)
        assert piezas.sucio
    correr(escenario)


# --- topes diarios de B2 ---

def test_dos_mil_links_de_bajada_en_el_dia_cortan_y_a_las_cero_utc_vuelve_a_firmar():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 1)                 # el head de la verificación es 1 de clase B
        for i in range(1998):
            assert piezas.bajada(2 + i, 1, A)["estado"] == "lista"
        assert piezas.uso_del_dia()["clase_b"] == 1999 and not piezas.cortado()
        assert piezas.bajada(5000, 1, A)["estado"] == "lista"       # el 2.000.º del día: 80 % de 2.500
        assert piezas.cortado() and piezas.bajada(5001, 1, A) == {"estado": "cortado"}
        assert "clase_b" in piezas.motivo_del_corte() and "día" in piezas.motivo_del_corte()
        assert piezas.motivo_del_corte().endswith("se levanta a las 00:00 UTC")      # lo que lee la web
        assert (await piezas.reservar(1, B, 1)) == {"estado": "cortado"}
        reloj.t = _t(2026, 12, 16, 0)                                # pasan las 00:00 UTC
        assert not piezas.cortado() and piezas.motivo_del_corte() is None
        assert piezas.uso_del_dia() == {"clase_b": 0, "clase_c": 0, "salida": 0}
        assert piezas.bajada(5001, 1, A)["estado"] == "lista"
        assert piezas.uso_del_mes()["clase_b"] == 2001               # el mes sigue sumando
    correr(escenario, piezas_max_bytes=100, piezas_links_hora=10**6, piezas_limite_b=0, piezas_limite_a=0)


def test_el_dia_se_corta_a_las_cero_utc_y_no_a_la_medianoche_local():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 1)
        reloj.t = _t(2026, 12, 15, 23) + 3599                        # 23:59:59 UTC
        for i in range(3):
            assert piezas.bajada(2 + i, 1, A)["estado"] == "lista"
        assert piezas.cortado()
        reloj.t += 1                                                 # 00:00:00 UTC del día siguiente
        assert not piezas.cortado()
    correr(escenario, piezas_max_bytes=100, piezas_limite_b_dia=5, piezas_limite_a=0, piezas_limite_b=0)


def test_ochocientos_megas_firmados_en_el_dia_cortan():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 50_000_000)
        for i in range(15):
            assert piezas.bajada(2 + i, 1, A)["estado"] == "lista"
        assert piezas.uso_del_dia()["salida"] == 750_000_000 and not piezas.cortado()
        assert piezas.bajada(20, 1, A)["estado"] == "lista"          # 800 MB: el 80 % de 1 GB
        assert piezas.uso_del_dia()["salida"] == 800_000_000
        assert piezas.cortado() and piezas.bajada(21, 1, A) == {"estado": "cortado"}
        reloj.t += 86400
        assert not piezas.cortado() and piezas.bajada(21, 1, A)["estado"] == "lista"
    correr(escenario, piezas_max_bytes=1_000_000_000, piezas_limite_a=0, piezas_limite_b=0)


def test_listar_cuenta_en_clase_c_y_no_en_clase_a():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 4)
        s3.objetos[clave(1, A)] = 4
        antes = piezas.uso_del_mes()["clase_a"]
        await piezas.reconciliar()
        assert piezas.uso_del_mes()["clase_a"] == antes
        assert piezas.uso_del_mes()["clase_c"] == 1 and piezas.uso_del_dia()["clase_c"] == 1
    correr(escenario, piezas_max_bytes=100)


def test_dos_mil_listados_de_clase_c_cortan_el_dia():
    async def escenario(piezas, s3, reloj):
        for _ in range(4):
            await piezas.reconciliar()
        assert piezas.cortado() and "clase_c" in piezas.motivo_del_corte()
        reloj.t += 86400
        assert not piezas.cortado()
    correr(escenario, piezas_max_bytes=100, piezas_limite_c_dia=5)


def test_el_dia_sobrevive_a_un_reinicio():
    async def escenario(piezas, s3, reloj, almacen):
        await subir(piezas, s3, 1, A, 4)
        for i in range(3):
            piezas.bajada(2 + i, 1, A)
        await piezas.guardar(almacen)
        assert (await almacen.uso("2026-12"))["dia:2026-12-15:clase_b"] == 4
        otra = Piezas(s3, piezas._ajustes, reloj=reloj)
        await otra.cargar(almacen)
        assert otra.uso_del_dia() == piezas.uso_del_dia() == {"clase_b": 4, "clase_c": 0, "salida": 12}
        assert otra.cortado()                                          # 4 de 5 es el 80 %
        await otra.guardar(almacen)                                    # lo recién cargado no se suma otra vez
        assert (await almacen.uso("2026-12"))["dia:2026-12-15:clase_b"] == 4
    con_almacen(escenario, piezas_max_bytes=100, piezas_limite_b_dia=5)


def test_un_limite_en_cero_nunca_corta():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 5)
        for i in range(30):
            assert piezas.bajada(2 + i, 1, A)["estado"] == "lista"
            await piezas.reconciliar()
        assert not piezas.cortado() and piezas.motivo_del_corte() is None
    correr(escenario, piezas_max_bytes=100, piezas_limite_a=0, piezas_limite_b=0, piezas_limite_salida=0,
           piezas_limite_b_dia=0, piezas_limite_c_dia=0, piezas_limite_salida_dia=0)


def test_el_corte_diario_no_es_el_manual():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 1)
        for i in range(3):
            piezas.bajada(2 + i, 1, A)
        assert piezas.cortado()
        piezas.reanudar()                                              # el manual no levanta el diario
        assert piezas.cortado()
        piezas.cortar("a mano")
        reloj.t += 86400
        assert piezas.cortado() and piezas.motivo_del_corte() == "a mano"   # y el diario no levanta el manual
    correr(escenario, piezas_max_bytes=100, piezas_limite_b_dia=5, piezas_limite_a=0, piezas_limite_b=0)


def test_estado_resume_el_uso_los_limites_y_el_corte():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 3)
        e = piezas.estado()
        assert e["usado"] == 3 and e["max"] == 100 and e["cortado"] is None
        assert e["mes"] == piezas.uso_del_mes() and e["dia"] == piezas.uso_del_dia()
        assert e["limites"] == {"mes": {"clase_a": None, "clase_b": None, "salida": None},
                                "dia": {"clase_b": 2500, "clase_c": 2500, "salida": 1_000_000_000}}
        assert e["aviso"] is False
        piezas.cortar("a mano")
        assert piezas.estado()["cortado"] == "a mano" and piezas.estado()["aviso"] is True
    correr(escenario, piezas_max_bytes=100, piezas_limite_a=0, piezas_limite_b=0)


# --- persistencia en el almacén y reconciliación con el bucket ---

class AlmacenContado(AlmacenMemoria):
    """Cuenta los llamados de las piezas y puede fallar a pedido."""

    def __init__(self):
        super().__init__()
        self.llamadas = 0
        self.fallas = 0
        self.falla_al_cargar = False

    async def guardar_piezas(self, piezas, borradas):
        self.llamadas += 1
        if self.fallas:
            self.fallas -= 1
            raise ConnectionError("postgres://usuario:secreta@host/base")
        await super().guardar_piezas(piezas, borradas)

    async def sumar_uso(self, mes, rubro, n):
        self.llamadas += 1
        await super().sumar_uso(mes, rubro, n)

    async def poner_corte_piezas(self, motivo):
        self.llamadas += 1
        await super().poner_corte_piezas(motivo)

    async def piezas(self):
        if self.falla_al_cargar:
            raise ConnectionError("postgres://usuario:secreta@host/base")
        return await super().piezas()


def _del_mes(uso):
    """Los contadores del mes, sin los del día (`dia:AAAA-MM-DD:rubro`) que se guardan en la misma tabla."""
    return {k: v for k, v in uso.items() if not k.startswith("dia:")}


def con_almacen(escenario, **ajustes):
    async def principal():
        piezas, s3, reloj = armar(**ajustes)
        almacen = AlmacenContado()
        await almacen.crear_cuenta("ana", "Ana")
        await almacen.crear_cuenta("beto", "Beto")
        return await escenario(piezas, s3, reloj, almacen)
    return asyncio.run(principal())


def test_guardar_no_toca_la_base_si_no_cambio_nada():
    async def escenario(piezas, s3, reloj, almacen):
        await piezas.guardar(almacen)
        assert almacen.llamadas == 0
        await subir(piezas, s3, 1, A, 4)
        assert piezas.sucio
        await piezas.guardar(almacen)
        assert almacen.llamadas > 0 and not piezas.sucio
        llamadas = almacen.llamadas
        await piezas.guardar(almacen)
        assert almacen.llamadas == llamadas
    con_almacen(escenario)


def test_lo_guardado_vuelve_al_cargar():
    async def escenario(piezas, s3, reloj, almacen):
        await subir(piezas, s3, 1, A, 4)
        await subir(piezas, s3, 2, B, 3)
        assert (await piezas.reservar(1, C, 2))["estado"] == "subila"          # las reservas no se guardan
        piezas.bajada(2, 1, A)
        piezas.cortar("a mano")
        await piezas.guardar(almacen)
        assert [(p.cuenta_id, p.id) for p in await almacen.piezas()] == [(1, A), (2, B)]
        otra = Piezas(s3, piezas._ajustes, reloj=reloj)
        await otra.cargar(almacen)
        assert otra.consultar(1, [A, B, C]) == {A: "lista", B: "falta", C: "falta"}
        assert otra.consultar(2, [B]) == {B: "lista"} and otra.usado() == 7
        assert otra.uso_del_mes() == {**piezas.uso_del_mes(), "almacenamiento": 7}      # sin la reserva
        assert otra.cortado() and otra.motivo_del_corte() == "a mano"
        assert not otra.sucio
        await otra.guardar(almacen)                           # lo recién cargado no se vuelve a sumar
        assert _del_mes(await almacen.uso("2026-12")) == {k: v for k, v in piezas.uso_del_mes().items()
                                                          if k != "almacenamiento" and v}
    con_almacen(escenario)


def test_guardar_manda_solo_lo_que_cambio_desde_el_ultimo_guardado():
    async def escenario(piezas, s3, reloj, almacen):
        await subir(piezas, s3, 1, A, 2)
        await piezas.guardar(almacen)
        reloj.t += 1000
        piezas.bajada(2, 1, A)
        await piezas.guardar(almacen)
        assert (await almacen.piezas())[0].uso == reloj.t
        reloj.t += 2000
        await piezas.reservar(1, B, 2)                         # una reserva sola suma clase A, pero no toca las piezas
        await piezas.guardar(almacen)
        assert _del_mes(await almacen.uso("2026-12")) == {"clase_a": 2, "clase_b": 2, "salida": 2}
        piezas.reanudar()
        await piezas.guardar(almacen)
        assert await almacen.corte_piezas() is None
    con_almacen(escenario)


def test_pieza_borrada_se_borra_de_la_base():
    async def escenario(piezas, s3, reloj, almacen):
        await subir(piezas, s3, 1, A, 8)
        await piezas.guardar(almacen)
        reloj.t += 5000
        assert (await piezas.reservar(1, B, 8))["estado"] == "subila"           # A se borró para hacer lugar
        await piezas.guardar(almacen)
        assert await almacen.piezas() == []
    con_almacen(escenario)


def test_si_la_base_falla_al_guardar_se_reintenta_con_todo():
    async def escenario(piezas, s3, reloj, almacen):
        await subir(piezas, s3, 1, A, 4)
        piezas.bajada(2, 1, A)
        almacen.fallas = 1
        await piezas.guardar(almacen)                          # no lanza
        assert piezas.sucio and await almacen.piezas() == []
        await piezas.guardar(almacen)
        assert not piezas.sucio and len(await almacen.piezas()) == 1
        assert (await almacen.uso("2026-12"))["clase_b"] == 2                  # ni de más ni de menos
    con_almacen(escenario)


def test_si_la_base_falla_al_cargar_arranca_vacio_y_avisa(caplog):
    async def escenario(piezas, s3, reloj, almacen):
        almacen.falla_al_cargar = True
        assert await piezas.cargar(almacen) is False           # no lanza: el sitio funciona con el índice vacío
        assert piezas.usado() == 0 and piezas.consultar(1, [A]) == {A: "falta"}
        almacen.falla_al_cargar = False
        assert await piezas.cargar(almacen) is True
        assert "secreta" not in caplog.text
    con_almacen(escenario)


def test_volver_a_cargar_no_pierde_lo_hecho_con_la_base_caida():
    async def escenario(piezas, s3, reloj, almacen):
        await subir(piezas, s3, 1, A, 4)
        await piezas.guardar(almacen)
        otra = Piezas(s3, piezas._ajustes, reloj=reloj)
        almacen.falla_al_cargar = True
        assert await otra.cargar(almacen) is False
        await subir(otra, s3, 2, B, 3)                         # el sitio siguió andando con el índice vacío
        otra.bajada(1, 2, B)
        almacen.falla_al_cargar = False
        assert await otra.cargar(almacen) is True
        assert otra.consultar(1, [A]) == {A: "lista"} and otra.consultar(2, [B]) == {B: "lista"}
        assert otra.usado() == 7
        assert otra.uso_del_mes()["clase_a"] == 2          # la reserva de A (en la base) y la de B
        await otra.guardar(almacen)
        assert sorted((p.cuenta_id, p.id) for p in await almacen.piezas()) == [(1, A), (2, B)]
        assert (await almacen.uso("2026-12"))["clase_b"] == 3   # 1 de antes (head de A) + 1 (head de B) + 1 (bajada)
    con_almacen(escenario)


def test_reconciliar_borra_huerfanos_y_olvida_perdidos():
    async def escenario(piezas, s3, reloj, almacen):
        await subir(piezas, s3, 1, A, 4)                       # en el índice y en el bucket
        await subir(piezas, s3, 1, B, 3)                       # en el índice, pero se perdió del bucket
        del s3.objetos[clave(1, B)]
        s3.objetos[clave(2, C)] = 5                            # en el bucket, no en el índice
        s3.objetos["temas/raro"] = 1                           # ni siquiera tiene la forma
        s3.objetos["otra/cosa"] = 1                            # fuera de temas/: no se toca
        await piezas.guardar(almacen)
        await piezas.reconciliar()
        assert sorted(s3.borradas) == ["temas/2/" + C + ".opus", "temas/raro"]
        assert s3.objetos == {clave(1, A): 4, "otra/cosa": 1}
        assert piezas.consultar(1, [A, B]) == {A: "lista", B: "falta"}
        assert piezas.usado() == 4
        await piezas.guardar(almacen)
        assert [p.id for p in await almacen.piezas()] == [A]
    con_almacen(escenario, piezas_max_bytes=100)


def test_reconciliar_no_borra_lo_modificado_hace_menos_de_30_minutos():
    async def escenario(piezas, s3, reloj, almacen):
        s3.objetos[clave(1, A)] = 4
        s3.objetos[clave(1, B)] = 4
        s3.modificados[clave(1, A)] = reloj.t - 29 * 60        # subido mientras el índice persistido estaba atrasado
        s3.modificados[clave(1, B)] = reloj.t - 31 * 60
        await piezas.reconciliar()
        assert s3.borradas == [clave(1, B)] and clave(1, A) in s3.objetos
        reloj.t += 2 * 60
        await piezas.reconciliar()
        assert s3.borradas == [clave(1, B), clave(1, A)] and s3.objetos == {}
    con_almacen(escenario)


def test_reconciliar_no_borra_lo_joven_aunque_el_reloj_del_proveedor_este_adelantado():
    async def escenario(piezas, s3, reloj, almacen):
        s3.objetos[clave(1, A)] = 4
        s3.modificados[clave(1, A)] = reloj.t + 3600           # el reloj del proveedor adelantado: sigue siendo joven
        await piezas.reconciliar()
        assert s3.borradas == []
    con_almacen(escenario)


def test_reconciliar_respeta_las_reservas_y_cuenta_las_paginas():
    async def escenario(piezas, s3, reloj, almacen):
        assert (await piezas.reservar(1, A, 4))["estado"] == "subila"
        s3.subir(clave(1, A))                                  # subió, todavía no avisó
        s3.objetos.update({clave(2, f"{i:032x}"): 1 for i in range(2500)})
        antes = piezas.uso_del_mes()["clase_c"]
        await piezas.reconciliar()
        assert clave(1, A) in s3.objetos and piezas.consultar(1, [A]) == {A: "reservada"}
        assert piezas.uso_del_mes()["clase_c"] - antes == 3    # 2501 objetos: 3 páginas de a mil
        assert len(s3.borradas) == 2500
    con_almacen(escenario, piezas_max_bytes=100)


def test_reconciliar_ajusta_el_tamano_al_del_bucket():
    async def escenario(piezas, s3, reloj, almacen):
        await subir(piezas, s3, 1, A, 4)
        s3.objetos[clave(1, A)] = 6
        await piezas.reconciliar()
        assert piezas.usado() == 6
    con_almacen(escenario)


def test_el_guardado_periodico_se_puede_cancelar():
    async def escenario(piezas, s3, reloj, almacen):
        piezas._ajustes = dataclasses.replace(piezas._ajustes, piezas_guardar_cada=0.02)
        tarea = asyncio.create_task(piezas.guardar_periodico(almacen))
        await subir(piezas, s3, 1, A, 4)
        for _ in range(100):
            if await almacen.piezas():
                break
            await asyncio.sleep(0.02)
        assert len(await almacen.piezas()) == 1
        tarea.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarea
    con_almacen(escenario)


def test_cancelar_a_mitad_de_un_guardado_no_pierde_lo_pendiente():
    async def escenario(piezas, s3, reloj, almacen):
        await subir(piezas, s3, 1, A, 4)
        lento = asyncio.Event()

        async def guardar_lento(piezas_, borradas):
            lento.set()
            await asyncio.sleep(10)
        almacen.guardar_piezas = guardar_lento
        tarea = asyncio.create_task(piezas.guardar(almacen))
        await lento.wait()
        tarea.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarea
        assert piezas.sucio
        del almacen.guardar_piezas
        await piezas.guardar(almacen)
        assert len(await almacen.piezas()) == 1
    con_almacen(escenario)


# --- el sitio: Piezas existe solo con almacenamiento, y se guarda y se limpia con la app ---

def _subir_en_el_sitio(r, cuenta_id, id, tamano):
    async def hacer():
        piezas = r.app[PIEZAS]
        assert (await piezas.reservar(cuenta_id, id, tamano))["estado"] == "subila"
        r.s3.subir(clave(cuenta_id, id))
        assert await piezas.subida(cuenta_id, id)
    r.en_loop(hacer)


def _cuenta_id(r, usuario):
    return r.en_loop(lambda: r.app[CUENTAS].por_usuario(usuario).id)


def test_sin_almacenamiento_el_sitio_no_tiene_piezas():
    r = RelayEnHilo(**AJUSTES_RAPIDOS)
    try:
        assert PIEZAS not in r.app
    finally:
        r.cerrar()


def test_con_almacenamiento_el_sitio_tiene_piezas_y_cierra_su_sesion():
    config = ConfigS3("http://127.0.0.1:9", "auto", "cubo", "id", "secreto")
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3_config=config)
    try:
        s3 = r.app[PIEZAS]._s3                                  # el S3 de verdad, con su sesión HTTP
        assert isinstance(s3, S3) and not s3.sesion.closed
    finally:
        r.cerrar()
    assert s3.sesion.closed


def test_el_sitio_guarda_el_indice_cada_tanda_y_al_apagar():
    s3 = S3Falso()
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3=s3, piezas_guardar_cada=0.05)
    try:
        registrar(r, "ana")
        ana = _cuenta_id(r, "ana")
        _subir_en_el_sitio(r, ana, A, 4)
        assert esperar(lambda: [p.id for p in r.en_loop(r.almacen.piezas)] == [A])        # la tarea periódica
    finally:
        r.cerrar()

    r2 = RelayEnHilo(**AJUSTES_RAPIDOS, s3=s3, almacen=r.almacen, piezas_guardar_cada=1000)   # un reinicio
    try:
        assert r2.en_loop(lambda: r2.app[PIEZAS].consultar(ana, [A])) == {A: "lista"}
        _subir_en_el_sitio(r2, ana, B, 3)                       # con la tanda de 1000 s, esto solo lo guarda el apagado
    finally:
        r2.cerrar()
    assert sorted(p.id for p in asyncio.run(r.almacen.piezas())) == [A, B]


def test_el_sitio_reconcilia_con_el_bucket_al_arrancar():
    s3 = S3Falso()
    s3.objetos[clave(7, C)] = 9                                  # un huérfano de antes
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3=s3)
    try:
        assert esperar(lambda: s3.objetos == {})
    finally:
        r.cerrar()


def test_con_la_base_caida_al_arrancar_no_se_reconcilia_hasta_que_vuelva():
    s3 = S3Falso()
    s3.objetos[clave(7, C)] = 9                                  # una pieza de antes, que el índice guardado conoce
    almacen = AlmacenContado()
    almacen.falla_al_cargar = True
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3=s3, almacen=almacen, piezas_reintento=0.1)
    try:
        assert r.pedir("GET", "/salud")[0] == 200                # el sitio funciona con el índice vacío
        time.sleep(0.5)                                          # varios reintentos con la base caída
        assert s3.listados == 0 and s3.borradas == [] and s3.objetos == {clave(7, C): 9}
        almacen.falla_al_cargar = False
        assert esperar(lambda: s3.listados > 0)                  # volvió: se carga y se reconcilia
        assert esperar(lambda: s3.objetos == {})                 # (el huérfano de verdad, como en un bucket sin índice)
    finally:
        r.cerrar()


def test_si_el_bucket_no_contesta_al_arrancar_el_sitio_arranca_igual(caplog):
    s3 = S3Falso()

    async def listar(prefijo):
        raise ConnectionError("https://clave:secreta@s3.falso")
    s3.listar = listar
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3=s3)
    try:
        assert r.pedir("GET", "/salud")[0] == 200
        assert esperar(lambda: "no se pudo reconciliar" in caplog.text)
    finally:
        r.cerrar()
    assert "secreta" not in caplog.text


def test_borrar_cuenta_desde_la_api_borra_sus_piezas():
    s3 = S3Falso()
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3=s3)
    try:
        token = registrar(r, "ana")
        registrar(r, "beto")
        ana, beto = _cuenta_id(r, "ana"), _cuenta_id(r, "beto")
        _subir_en_el_sitio(r, ana, A, 4)
        _subir_en_el_sitio(r, beto, A, 4)
        status, _, _ = r.pedir("DELETE", "/casa/cuenta", headers=bearer(token))
        assert status == 204
        assert s3.borradas == [clave(ana, A)] and clave(beto, A) in s3.objetos
        assert r.en_loop(lambda: r.app[PIEZAS].consultar(ana, [A])) == {A: "falta"}
        assert r.en_loop(lambda: r.app[PIEZAS].consultar(beto, [A])) == {A: "lista"}
    finally:
        r.cerrar()


def test_una_cuenta_no_pasa_de_100_reservas_vigentes():
    async def escenario(piezas, s3, reloj):
        for n in range(MAX_RESERVAS):
            assert (await piezas.reservar(1, f"{n:032x}", 1))["estado"] == "subila"
        assert await piezas.reservar(1, f"{MAX_RESERVAS:032x}", 1) == {"estado": "sin_lugar"}
        assert piezas.consultar(1, [f"{MAX_RESERVAS:032x}"]) == {f"{MAX_RESERVAS:032x}": "falta"}
        assert (await piezas.reservar(2, A, 1))["estado"] == "subila"          # el tope es por cuenta
        assert (await piezas.reservar(1, f"{0:032x}", 1))["estado"] == "subila"    # lo ya reservado no cuenta de nuevo
        s3.subir(clave(1, f"{0:032x}"))
        assert await piezas.subida(1, f"{0:032x}")                              # una lista ya no es una reserva
        assert (await piezas.reservar(1, f"{MAX_RESERVAS:032x}", 1))["estado"] == "subila"
    correr(escenario, piezas_max_bytes=10_000)


def test_una_reserva_admite_3_verificaciones_y_despues_no_hace_head():
    async def escenario(piezas, s3, reloj):
        assert MAX_VERIFICACIONES == 3
        await piezas.reservar(1, A, 4)                          # la PC avisa antes de subir: el objeto no está
        for _ in range(MAX_VERIFICACIONES):
            assert await piezas.subida(1, A) is False
        assert s3.heads == MAX_VERIFICACIONES
        s3.subir(clave(1, A))
        assert await piezas.subida(1, A) is False               # ya subió, pero se gastaron las verificaciones
        assert s3.heads == MAX_VERIFICACIONES                   # sin HEAD
        assert piezas.uso_del_mes()["clase_b"] == MAX_VERIFICACIONES
    correr(escenario)


def test_las_verificaciones_se_cuentan_por_reserva():
    async def escenario(piezas, s3, reloj):
        await piezas.reservar(1, A, 4)
        for _ in range(MAX_VERIFICACIONES):
            await piezas.subida(1, A)
        reloj.t += 901                                          # vence: la próxima reserva la borra y la reserva de nuevo
        assert (await piezas.reservar(1, A, 4))["estado"] == "subila"
        s3.subir(clave(1, A))
        assert await piezas.subida(1, A) is True                # la reserva nueva tiene sus 3 verificaciones
    correr(escenario)


def test_un_head_sin_la_reserva_vigente_no_gasta_verificaciones():
    async def escenario(piezas, s3, reloj):
        assert await piezas.subida(1, A) is False               # ni reservada
        assert s3.heads == 0
    correr(escenario)


def test_tope_de_operaciones_por_hora_en_reservas():
    async def escenario(piezas, s3, reloj):
        assert OPERACIONES_HORA == 300
        for n in range(OPERACIONES_HORA):
            reloj.t += 1
            assert (await piezas.reservar(1, f"{n:032x}", 1))["estado"] == "subila"
            await piezas._borrar(piezas._piezas[(1, f"{n:032x}")], reintentar=False)     # cicla: suelta el lugar
        reloj.t += 1
        firmas = len(s3.subidas)
        assert await piezas.reservar(1, A, 1) == {"estado": "sin_lugar"}
        assert len(s3.subidas) == firmas                        # no firmó
        assert (await piezas.reservar(2, A, 1))["estado"] == "subila"      # el tope es por cuenta
        reloj.t += 3600                                         # la ventana desliza
        assert (await piezas.reservar(1, A, 1))["estado"] == "subila"
    correr(escenario, piezas_max_bytes=10_000)


def test_tope_de_operaciones_por_hora_cuenta_reservas_y_verificaciones_juntas():
    async def escenario(piezas, s3, reloj):
        ids = [f"{n:032x}" for n in range(100)]
        for id in ids:
            assert (await piezas.reservar(1, id, 1))["estado"] == "subila"
        for _ in range(MAX_VERIFICACIONES):
            for id in ids[:66]:                                 # 100 + 198 = 298 operaciones
                await piezas.subida(1, id)
        assert s3.heads == 198
        reloj.t += 10
        await piezas.subida(1, ids[66])                         # la 299
        await piezas.subida(1, ids[66])                         # la 300
        heads = s3.heads
        assert await piezas.subida(1, ids[66]) is False         # pasado el tope: sin HEAD
        assert s3.heads == heads
        s3.subir(clave(1, ids[67]))
        assert await piezas.subida(1, ids[67]) is False
        assert s3.heads == heads
        reloj.t += 3600
        assert (await piezas.reservar(1, ids[67], 1))["estado"] == "subila"      # el tope vence con la ventana
        s3.subir(clave(1, ids[67]))
        assert await piezas.subida(1, ids[67]) is True
    correr(escenario, piezas_max_bytes=10_000)


# --- el corte manual y el uso a la vista ---

def test_reanudar_levanta_un_corte_manual_solo_con_la_clave_de_admin():
    s3 = S3Falso()
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3=s3)
    try:
        r.en_loop(lambda: r.app[PIEZAS].cortar("el proveedor avisó"))
        assert r.en_loop(lambda: r.app[PIEZAS].cortado())
        assert r.pedir("POST", "/admin/piezas/reanudar")[0] == 401
        assert r.pedir("POST", "/admin/piezas/reanudar", headers=bearer("otra-clave-larga"))[0] == 401
        assert r.en_loop(lambda: r.app[PIEZAS].cortado())
        estado, _, cuerpo = r.pedir("POST", "/admin/piezas/reanudar", headers=bearer(ADMIN))
        assert estado == 200 and json.loads(cuerpo) == {"cortado": None}
        assert not r.en_loop(lambda: r.app[PIEZAS].cortado())
    finally:
        r.cerrar()


def test_reanudar_no_levanta_un_corte_por_uso_y_lo_dice():
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3=S3Falso(), piezas_limite_c_dia=1)
    try:
        r.en_loop(lambda: r.app[PIEZAS].reconciliar())
        estado, _, cuerpo = r.pedir("POST", "/admin/piezas/reanudar", headers=bearer(ADMIN))
        assert estado == 200 and "clase_c" in json.loads(cuerpo)["cortado"]
    finally:
        r.cerrar()


def test_reanudar_sin_almacenamiento_es_404():
    r = RelayEnHilo(**AJUSTES_RAPIDOS)
    try:
        assert r.pedir("POST", "/admin/piezas/reanudar", headers=bearer(ADMIN))[0] == 404
    finally:
        r.cerrar()


def test_api_estado_trae_el_uso_de_las_piezas():
    s3 = S3Falso()
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3=s3, piezas_max_bytes=1000)
    try:
        sesion = entrar(r, registrar(r, "ana"))
        _subir_en_el_sitio(r, _cuenta_id(r, "ana"), A, 4)
        e = json.loads(r.pedir("GET", "/api/estado", headers=sesion)[2])
        p = e["piezas"]
        assert (p["usado"], p["max"], p["cortado"], p["aviso"]) == (4, 1000, None, False)
        assert p["mes"]["clase_a"] == 1 and p["dia"]["clase_b"] == 1
        assert p["limites"]["dia"] == {"clase_b": 2500, "clase_c": 2500, "salida": 1_000_000_000}
        r.en_loop(lambda: r.app[PIEZAS].cortar("a mano"))
        p = json.loads(r.pedir("GET", "/api/estado", headers=sesion)[2])["piezas"]
        assert p["cortado"] == "a mano" and p["aviso"] is True
    finally:
        r.cerrar()


def test_api_estado_sin_almacenamiento_no_trae_piezas():
    r = RelayEnHilo(**AJUSTES_RAPIDOS)
    try:
        sesion = entrar(r, registrar(r, "ana"))
        assert json.loads(r.pedir("GET", "/api/estado", headers=sesion)[2])["piezas"] is None
    finally:
        r.cerrar()


def test_sumar_lee_el_reloj_una_vez_y_no_pierde_la_cuenta_del_dia_en_el_cambio_de_mes():
    """Si el mes y el día se leyeran por separado, un conteo justo a las 00:00 UTC del 1.º quedaría con el día nuevo en
    la fila del mes viejo, y el día nuevo no lo vería (ni cortaría por él)."""
    class Escalon:
        """Da `antes` en la primera lectura y `despues` en las siguientes."""
        def __init__(self, antes, despues):
            self.t, self.antes, self.despues = None, antes, despues

        def __call__(self):
            if self.t is None:
                self.t = self.despues
                return self.antes
            return self.t

    medianoche = _t(2026, 12, 1, 0)
    reloj = Escalon(medianoche - 0.001, medianoche)
    piezas = Piezas(S3Falso(), Ajustes(codigo_grupo="x" * 8, clave_admin="y" * 8), reloj=reloj)
    piezas._sumar("clase_b", 1)
    reloj.t = medianoche - 0.001                                     # el 30/11: el conteo es de ese mes y de ese día
    assert piezas.uso_del_dia()["clase_b"] == 1 and piezas.uso_del_mes()["clase_b"] == 1


def test_con_el_corte_activo_la_subida_no_pregunta_al_almacenamiento():
    async def escenario(piezas, s3, reloj):
        await piezas.reservar(1, A, 4)
        s3.subir(clave(1, A))
        piezas.cortar("a mano")
        heads = s3.heads
        assert await piezas.subida(1, A) is False
        assert s3.heads == heads                                     # ni un HEAD (clase B) con el corte puesto
        assert piezas.usado() == 4                                   # sigue reservada: vence y se borra sola
        piezas.reanudar()
        assert await piezas.subida(1, A) is True                     # sin gastar una de sus verificaciones
    correr(escenario)


def test_el_corte_del_mes_dice_que_se_levanta_el_mes_que_viene():
    async def escenario(piezas, s3, reloj):
        await subir(piezas, s3, 1, A, 1)
        for i in range(3):
            piezas.bajada(2 + i, 1, A)
        assert piezas.cortado() and piezas.motivo_del_corte().endswith("se levanta el 1.º del mes que viene (UTC)")
    correr(escenario, piezas_max_bytes=100, piezas_limite_b=5, piezas_limite_b_dia=0)


def test_la_pc_que_no_pudo_subir_vuelve_a_reservar_y_recibe_otro_link():
    """Un PUT que falló (la red de la PC, un timeout) no deja la pieza trabada en `reservada` los 15 minutos de la
    reserva: la misma cuenta, con el mismo tamaño, recibe otro link sobre la misma reserva, sin ocupar más lugar."""
    async def escenario(piezas, s3, reloj):
        assert (await piezas.reservar(1, A, 4))["estado"] == "subila"
        reloj.t += 200
        r = await piezas.reservar(1, A, 4)
        assert r["estado"] == "subila" and len(s3.subidas) == 2 and piezas.usado() == 4
        assert piezas.uso_del_mes()["clase_a"] == 2
        reloj.t += 800                                              # la reserva se renovó con el link nuevo
        assert piezas.consultar(1, [A]) == {A: "reservada"}
        s3.subir(clave(1, A))
        assert await piezas.subida(1, A) is True
    correr(escenario)
