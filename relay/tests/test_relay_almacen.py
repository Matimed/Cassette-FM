"""Tests de contrato del almacén: los corre cada implementación (memoria y Postgres)."""
import asyncio
import dataclasses
import os
import time
import urllib.parse

import asyncpg
import pytest

from cassette_relay.almacen import AlmacenMemoria, Invitacion, SinCuentaNiPc
from cassette_relay.almacen_pg import AlmacenPostgres
from cassette_relay.piezas import Pieza

TABLAS = ["uso_piezas", "piezas", "trafico", "ajustes", "versiones_cadena", "emisoras", "invitaciones", "links", "pcs",
          "cuentas", "sesiones_cerradas"]


async def _vaciar_postgres(dsn):
    """Borra las tablas para que cada test arranque con una base vacía. Solo en una base de esta misma PC (la del
    contenedor de prueba): nunca contra otra, por más que CASSETTE_TEST_PG la nombre."""
    try:
        host = urllib.parse.urlsplit(dsn).hostname
    except ValueError:
        host = None
    if host not in ("127.0.0.1", "localhost"):
        pytest.fail("CASSETTE_TEST_PG tiene que ser una base de esta PC (127.0.0.1 o localhost): los tests borran "
                    "sus tablas", pytrace=False)
    conexion = await asyncpg.connect(dsn, statement_cache_size=0)
    try:
        await conexion.execute("DROP TABLE IF EXISTS " + ", ".join(TABLAS) + " CASCADE")
    finally:
        await conexion.close()



@pytest.mark.parametrize("dsn", ["postgresql://u:p@db.example.com:5432/base", "postgresql://u:p@10.0.0.5/base",
                                 "postgresql:///base", "no-es-una-url"])
def test_vaciar_postgres_se_niega_fuera_de_esta_pc(dsn):
    """Borra tablas: con un CASSETTE_TEST_PG mal puesto (la base de verdad) no puede hacer nada."""
    with pytest.raises(pytest.fail.Exception, match="CASSETTE_TEST_PG"):
        asyncio.run(_vaciar_postgres(dsn))

@pytest.fixture(params=["memoria", "postgres"])
def almacen(request):
    """`almacen(escenario)` abre un almacén vacío en un loop nuevo, corre `escenario(almacen)` y lo cierra."""
    dsn = os.environ.get("CASSETTE_TEST_PG")
    if request.param == "postgres" and not dsn:
        pytest.skip("sin CASSETTE_TEST_PG: correr scripts/postgres-de-prueba.sh")

    async def abrir():
        if request.param == "memoria":
            return AlmacenMemoria()
        await _vaciar_postgres(dsn)
        return await AlmacenPostgres.conectar(dsn)

    def correr(escenario):
        async def principal():
            alm = await abrir()
            try:
                return await escenario(alm)
            finally:
                await alm.cerrar()
        return asyncio.run(principal())
    return correr


def test_cuenta_unica_por_usuario(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        assert ana is not None and ana.usuario == "ana" and ana.nombre == "Ana" and ana.sesiones_desde == 0
        assert await a.crear_cuenta("ana", "Otra Ana") is None
        beto = await a.crear_cuenta("beto", "Beto")
        assert beto is not None and beto.id != ana.id
        assert await a.cuentas() == [ana, beto]
    almacen(escenario)


def test_cerrar_sesiones_marca_el_instante(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        await a.cerrar_sesiones(ana.id, 1234)
        assert (await a.cuentas())[0].sesiones_desde == 1234
    almacen(escenario)


def test_sesiones_cerradas_se_guardan_y_las_vencidas_se_borran(almacen):
    async def escenario(a):
        assert await a.sesiones_cerradas(100.0) == {}
        await a.cerrar_sesion("h-vigente", 500.0)
        await a.cerrar_sesion("h-corta", 150.0)
        await a.cerrar_sesion("h-vigente", 500.0)                   # anotar dos veces la misma no falla ni duplica
        assert await a.sesiones_cerradas(100.0) == {"h-vigente": 500.0, "h-corta": 150.0}
        assert await a.sesiones_cerradas(150.0) == {"h-vigente": 500.0}      # vence en el instante: ya no vale
        assert await a.sesiones_cerradas(100.0) == {"h-vigente": 500.0}      # y se borró
    almacen(escenario)


def test_sesiones_cerradas_sobreviven_a_reconectar():
    dsn = os.environ.get("CASSETTE_TEST_PG")
    if not dsn:
        pytest.skip("sin CASSETTE_TEST_PG: correr scripts/postgres-de-prueba.sh")

    async def escenario():
        await _vaciar_postgres(dsn)
        a = await AlmacenPostgres.conectar(dsn)
        await a.cerrar_sesion("h1", 500.0)
        await a.cerrar()
        a = await AlmacenPostgres.conectar(dsn)
        try:
            assert await a.sesiones_cerradas(100.0) == {"h1": 500.0}
        finally:
            await a.cerrar()
    asyncio.run(escenario())


def test_borrar_cuenta_borra_todo_lo_suyo(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        beto = await a.crear_cuenta("beto", "Beto")
        for c in (ana, beto):
            await a.agregar_pc(c.id, f"pc de {c.usuario}", f"huella-{c.usuario}", True)
            await a.guardar_link(f"link-{c.usuario}", "pc", c.id, 100.0)
            await a.reemplazar_cadena(c.id, "v1", [{"nombre": f"radio {c.usuario}", "catalogo": {"a": 1}}])
        await a.borrar_cuenta(ana.id)
        assert await a.cuentas() == [beto]
        assert [p.nombre for p, _ in await a.pcs()] == ["pc de beto"]
        assert [e.nombre for e in await a.emisoras()] == ["radio beto"]
        assert await a.version_cadena(ana.id) is None
        assert await a.usar_link("link-ana", "pc", 50.0) is None
        assert await a.usar_link("link-beto", "pc", 50.0) == beto.id
        await a.borrar_cuenta(ana.id)     # borrar una cuenta que ya no está no rompe
    almacen(escenario)


def test_pcs_con_su_huella(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        casa = await a.agregar_pc(ana.id, "casa", "h1", False)
        trabajo = await a.agregar_pc(ana.id, "trabajo", "h2", True)
        assert casa.id != trabajo.id and casa.cuenta_id == ana.id
        assert casa.nombre == "casa" and casa.publica is False and trabajo.publica is True
        assert await a.pcs() == [(casa, "h1"), (trabajo, "h2")]
        await a.borrar_pc(casa.id)
        assert await a.pcs() == [(trabajo, "h2")]
    almacen(escenario)


def test_poner_publica(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        casa = await a.agregar_pc(ana.id, "casa", "h1", True)
        trabajo = await a.agregar_pc(ana.id, "trabajo", "h2", False)
        await a.poner_publica(trabajo.id, True)
        await a.poner_publica(casa.id, False)
        await a.poner_publica(9999, True)                          # una que no existe: nada
        assert await a.pcs() == [(dataclasses.replace(casa, publica=False), "h1"),
                                 (dataclasses.replace(trabajo, publica=True), "h2")]
    almacen(escenario)


def test_link_se_usa_una_vez(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        await a.guardar_link("h", "pc", ana.id, 100.0)
        assert await a.usar_link("h", "pc", 50.0) == ana.id
        assert await a.usar_link("h", "pc", 50.0) is None
    almacen(escenario)


def test_link_vencido_o_de_otro_tipo(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        await a.guardar_link("h", "pc", ana.id, 100.0)
        assert await a.usar_link("h", "sesion", 50.0) is None      # de otro tipo
        assert await a.usar_link("h", "pc", 150.0) is None         # vencido
        assert await a.usar_link("h", "pc", 50.0) is None          # el vencido se descartó
        await a.guardar_link("h", "pc", ana.id, 100.0)
        assert await a.usar_link("h", "pc", 50.0) == ana.id        # el de otro tipo no lo gastó
    almacen(escenario)


def test_reemplazar_cadena_conserva_agenda_e_icono_de_las_que_siguen(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        beto = await a.crear_cuenta("beto", "Beto")
        await a.reemplazar_cadena(beto.id, "vb", [{"nombre": "jazz", "catalogo": {"b": 1}}])
        await a.reemplazar_cadena(ana.id, "v1", [
            {"nombre": "rock", "catalogo": {"pistas": [1]}},
            {"nombre": "tango", "catalogo": {"pistas": [2]}},
        ])
        assert await a.version_cadena(ana.id) == "v1"
        await a.guardar_agenda(ana.id, "rock", {"lunes": "mañana"}, "ag1")
        await a.guardar_icono(ana.id, "rock", "ic1", "image/png", b"\x89PNG")
        await a.guardar_agenda(ana.id, "tango", {"lunes": "tarde"}, "ag2")

        await a.reemplazar_cadena(ana.id, "v2", [
            {"nombre": "rock", "catalogo": {"pistas": [1, 3]}},
            {"nombre": "folklore", "catalogo": {"pistas": [4]}},
        ])
        assert await a.version_cadena(ana.id) == "v2"
        suyas = {e.nombre: e for e in await a.emisoras() if e.cuenta_id == ana.id}
        assert set(suyas) == {"rock", "folklore"}                  # tango ya no está
        rock = suyas["rock"]
        assert rock.catalogo == {"pistas": [1, 3]} and rock.version == "v2"
        assert rock.agenda == {"lunes": "mañana"} and rock.agenda_version == "ag1"
        assert rock.icono == ("ic1", "image/png", b"\x89PNG")
        folklore = suyas["folklore"]
        assert folklore.agenda is None and folklore.agenda_version is None and folklore.icono is None
        # las de otra cuenta no se tocan
        assert await a.version_cadena(beto.id) == "vb"
        assert [e.nombre for e in await a.emisoras() if e.cuenta_id == beto.id] == ["jazz"]
    almacen(escenario)


def test_reemplazar_cadena_descarta_la_agenda_de_una_emisora_que_cambia_de_tipo(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        spotify, mp3 = {"tipo": "spotify", "temas": []}, {"tipo": "mp3", "temas": []}
        await a.reemplazar_cadena(ana.id, "v1", [
            {"nombre": "rock", "catalogo": spotify}, {"nombre": "jazz", "catalogo": spotify},
            {"nombre": "viejo", "catalogo": {"temas": []}}])           # un catálogo de antes de los tipos es de Spotify
        for n in ("rock", "jazz", "viejo"):
            await a.guardar_agenda(ana.id, n, {"corrimiento": 3.0, "pedidos": []}, "ag-" + n)
        await a.guardar_icono(ana.id, "rock", "ic1", "image/png", b"\x89PNG")
        await a.reemplazar_cadena(ana.id, "v2", [
            {"nombre": "rock", "catalogo": mp3},                        # spotify -> mp3: pierde la agenda, no el logo
            {"nombre": "jazz", "catalogo": spotify},                    # igual: conserva
            {"nombre": "viejo", "catalogo": spotify}])                  # sin tipo -> spotify: es el mismo
        suyas = {e.nombre: e for e in await a.emisoras()}
        assert suyas["rock"].agenda is None and suyas["rock"].agenda_version is None
        assert suyas["rock"].icono == ("ic1", "image/png", b"\x89PNG")
        assert suyas["jazz"].agenda == {"corrimiento": 3.0, "pedidos": []} and suyas["jazz"].agenda_version == "ag-jazz"
        assert suyas["viejo"].agenda_version == "ag-viejo"
        await a.guardar_agenda(ana.id, "rock", {"corrimiento": 1.0, "pedidos": []}, "ag2")
        await a.reemplazar_cadena(ana.id, "v3", [{"nombre": "rock", "catalogo": spotify}])      # y de vuelta
        [rock] = await a.emisoras()
        assert rock.agenda is None and rock.agenda_version is None
    almacen(escenario)


def test_version_cadena_sin_cadena(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        assert await a.version_cadena(ana.id) is None
    almacen(escenario)


def test_llave_sesiones_estable(almacen):
    async def escenario(a):
        llave = await a.llave_sesiones()
        assert isinstance(llave, bytes) and len(llave) == 32
        assert await a.llave_sesiones() == llave
    almacen(escenario)


def test_trafico_suma_por_mes(almacen):
    async def escenario(a):
        assert await a.trafico("2026-11") == 0
        assert await a.sumar_trafico("2026-11", 100) == 100
        assert await a.sumar_trafico("2026-11", 50) == 150
        assert await a.sumar_trafico("2026-12", 7) == 7
        assert await a.trafico("2026-11") == 150
        assert await a.trafico("2026-12") == 7
    almacen(escenario)


def test_agenda_o_icono_de_una_emisora_que_no_esta_no_hacen_nada(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        await a.reemplazar_cadena(ana.id, "v1", [{"nombre": "rock", "catalogo": {}}])
        await a.guardar_agenda(ana.id, "tango", {"x": 1}, "ag1")
        await a.guardar_icono(ana.id, "tango", "ic1", "image/png", b"png")
        await a.guardar_agenda(999, "rock", {"x": 1}, "ag1")       # tampoco aparece por una cuenta ajena
        assert [e.nombre for e in await a.emisoras()] == ["rock"]
        rock = (await a.emisoras())[0]
        assert rock.agenda is None and rock.icono is None
    almacen(escenario)


def test_el_almacen_guarda_y_devuelve_copias(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        catalogo = {"pistas": [1]}
        agenda = {"lunes": ["mañana"]}
        await a.reemplazar_cadena(ana.id, "v1", [{"nombre": "rock", "catalogo": catalogo}])
        await a.guardar_agenda(ana.id, "rock", agenda, "ag1")
        catalogo["pistas"].append(2)                              # mutar lo que se pasó no cambia lo guardado
        agenda["lunes"].append("tarde")
        rock = (await a.emisoras())[0]
        assert rock.catalogo == {"pistas": [1]} and rock.agenda == {"lunes": ["mañana"]}
        rock.catalogo["pistas"].append(3)                         # ni mutar lo que se devolvió
        rock.agenda["lunes"].append("noche")
        rock = (await a.emisoras())[0]
        assert rock.catalogo == {"pistas": [1]} and rock.agenda == {"lunes": ["mañana"]}
    almacen(escenario)


def test_reconectar_conserva_los_datos():
    dsn = os.environ.get("CASSETTE_TEST_PG")
    if not dsn:
        pytest.skip("sin CASSETTE_TEST_PG: correr scripts/postgres-de-prueba.sh")

    async def principal():
        await _vaciar_postgres(dsn)
        a = await AlmacenPostgres.conectar(dsn)
        try:
            ana = await a.crear_cuenta("ana", "Ana")
            await a.reemplazar_cadena(ana.id, "v1", [{"nombre": "rock", "catalogo": {"pistas": [1]}}])
            await a.guardar_icono(ana.id, "rock", "ic1", "image/png", b"\x89PNG")
            llave = await a.llave_sesiones()
            await a.sumar_trafico("2026-11", 42)
        finally:
            await a.cerrar()
        b = await AlmacenPostgres.conectar(dsn)         # volver a conectar no pisa las tablas existentes
        try:
            assert await b.cuentas() == [ana]
            assert (await b.emisoras())[0].icono == ("ic1", "image/png", b"\x89PNG")
            assert await b.version_cadena(ana.id) == "v1"
            assert await b.llave_sesiones() == llave
            assert await b.trafico("2026-11") == 42
        finally:
            await b.cerrar()
    asyncio.run(principal())


def test_las_emisoras_vuelven_en_el_orden_de_la_cadena(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        await a.reemplazar_cadena(ana.id, "v1", [{"nombre": n, "catalogo": {}} for n in ("C", "A", "B")])
        assert [e.nombre for e in await a.emisoras() if e.cuenta_id == ana.id] == ["C", "A", "B"]
        await a.reemplazar_cadena(ana.id, "v2", [{"nombre": n, "catalogo": {}} for n in ("B", "C")])
        assert [e.nombre for e in await a.emisoras() if e.cuenta_id == ana.id] == ["B", "C"]
    almacen(escenario)


# --- piezas, uso del almacenamiento y corte ---

def test_piezas_se_guardan_se_pisan_y_se_borran(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        beto = await a.crear_cuenta("beto", "Beto")
        assert await a.piezas() == []
        p1 = Pieza(ana.id, "a" * 32, 1000, "lista", 10.5, 20.5, None)
        p2 = Pieza(ana.id, "b" * 32, 2000, "lista", 11.5, 21.5, None)
        p3 = Pieza(beto.id, "a" * 32, 3000, "lista", 12.5, 22.5, None)
        await a.guardar_piezas([p3, p2, p1], [])
        assert await a.piezas() == [p1, p2, p3]                                 # por cuenta e id
        p1b = dataclasses.replace(p1, uso=99.5)
        await a.guardar_piezas([p1b], [(ana.id, "b" * 32), (ana.id, "no-existe"), (9999, "x")])
        assert await a.piezas() == [p1b, p3]
        await a.guardar_piezas([], [])                                           # nada: no rompe
        assert await a.piezas() == [p1b, p3]
    almacen(escenario)


def test_piezas_se_van_con_la_cuenta(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        beto = await a.crear_cuenta("beto", "Beto")
        await a.guardar_piezas([Pieza(ana.id, "a" * 32, 1, "lista", 1.0, 1.0, None),
                                Pieza(beto.id, "a" * 32, 1, "lista", 1.0, 1.0, None)], [])
        await a.borrar_cuenta(ana.id)
        assert [p.cuenta_id for p in await a.piezas()] == [beto.id]
    almacen(escenario)


def test_uso_de_piezas_suma_por_mes_y_rubro(almacen):
    async def escenario(a):
        assert await a.uso("2026-12") == {}
        await a.sumar_uso("2026-12", "clase_b", 5)
        await a.sumar_uso("2026-12", "clase_b", 7)
        await a.sumar_uso("2026-12", "salida", 1_000_000_000_000)                 # no entra en 32 bits
        await a.sumar_uso("2027-01", "clase_b", 1)
        assert await a.uso("2026-12") == {"clase_b": 12, "salida": 1_000_000_000_000}
        assert await a.uso("2027-01") == {"clase_b": 1}
    almacen(escenario)


def test_corte_de_piezas(almacen):
    async def escenario(a):
        assert await a.corte_piezas() is None
        await a.poner_corte_piezas("el uso real pasó el 90 % (ñandú)")
        assert await a.corte_piezas() == "el uso real pasó el 90 % (ñandú)"
        await a.poner_corte_piezas("otro")
        assert await a.corte_piezas() == "otro"
        await a.poner_corte_piezas(None)
        assert await a.corte_piezas() is None
        await a.poner_corte_piezas(None)                                           # levantar un corte que no hay
    almacen(escenario)


def test_piezas_sobreviven_a_reconectar():
    dsn = os.environ.get("CASSETTE_TEST_PG")
    if not dsn:
        pytest.skip("sin CASSETTE_TEST_PG: correr scripts/postgres-de-prueba.sh")

    async def principal():
        await _vaciar_postgres(dsn)
        a = await AlmacenPostgres.conectar(dsn)
        try:
            ana = await a.crear_cuenta("ana", "Ana")
            await a.guardar_piezas([Pieza(ana.id, "a" * 32, 5, "lista", 1.5, 2.5, None)], [])
            await a.sumar_uso("2026-12", "clase_a", 3)
            await a.poner_corte_piezas("corte")
        finally:
            await a.cerrar()
        b = await AlmacenPostgres.conectar(dsn)
        try:
            assert await b.piezas() == [Pieza(ana.id, "a" * 32, 5, "lista", 1.5, 2.5, None)]
            assert await b.uso("2026-12") == {"clase_a": 3} and await b.corte_piezas() == "corte"
        finally:
            await b.cerrar()
    asyncio.run(principal())


def test_guardar_piezas_es_atomico_en_postgres():
    """Si una pieza de la tanda no se puede guardar (su cuenta no existe), no queda guardada ninguna de la tanda, ni se
    borra nada de lo que había."""
    dsn = os.environ.get("CASSETTE_TEST_PG")
    if not dsn:
        pytest.skip("sin CASSETTE_TEST_PG: correr scripts/postgres-de-prueba.sh")

    async def principal():
        await _vaciar_postgres(dsn)
        a = await AlmacenPostgres.conectar(dsn)
        try:
            ana = await a.crear_cuenta("ana", "Ana")
            vieja = Pieza(ana.id, "a" * 32, 5, "lista", 1.5, 2.5, None)
            await a.guardar_piezas([vieja], [])
            with pytest.raises(Exception):
                await a.guardar_piezas([Pieza(ana.id, "b" * 32, 7, "lista", 1.0, 1.0, None),
                                        Pieza(9999, "c" * 32, 7, "lista", 1.0, 1.0, None)], [(ana.id, "a" * 32)])
            assert await a.piezas() == [vieja]
        finally:
            await a.cerrar()
    asyncio.run(principal())


def test_invitacion_se_guarda_y_se_lista(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        pc = await a.agregar_pc(ana.id, "casa", "h1", True)
        ahora = time.time()
        fija = await a.guardar_invitacion(ana.id, pc.id, "Lucía", False, "huella-a", ahora, None)
        temporal = await a.guardar_invitacion(ana.id, pc.id, "Asado", True, "huella-b", ahora, ahora + 1800)
        assert fija.id != temporal.id
        assert fija == Invitacion(fija.id, ana.id, pc.id, "Lucía", False, ahora, None, None)
        assert temporal == Invitacion(temporal.id, ana.id, pc.id, "Asado", True, ahora, ahora + 1800, None)
        assert await a.invitaciones() == [(fija, "huella-a"), (temporal, "huella-b")]
    almacen(escenario)


def test_guardar_invitacion_sin_cuenta_o_pc_lo_dice(almacen):
    """Con la cuenta o la PC ya borradas (o la PC de otra cuenta) no se guarda nada y el error es el mismo en los dos
    almacenes."""
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        beto = await a.crear_cuenta("beto", "Beto")
        pc = await a.agregar_pc(ana.id, "casa", "h1", True)
        pc_beto = await a.agregar_pc(beto.id, "casa", "h2", True)
        ahora = time.time()
        for cuenta_id, pc_id in ((ana.id, 9999), (9999, pc.id), (ana.id, pc_beto.id)):
            with pytest.raises(SinCuentaNiPc):
                await a.guardar_invitacion(cuenta_id, pc_id, "x", False, "hu-x", ahora, None)
        await a.borrar_pc(pc.id)
        with pytest.raises(SinCuentaNiPc):
            await a.guardar_invitacion(ana.id, pc.id, "x", False, "hu-x", ahora, None)
        assert await a.invitaciones() == []
    almacen(escenario)


def test_cortar_invitacion_guarda_el_instante_una_vez(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        pc = await a.agregar_pc(ana.id, "casa", "h1", True)
        ahora = time.time()
        inv = await a.guardar_invitacion(ana.id, pc.id, "Lucía", False, "huella-a", ahora, None)
        await a.cortar_invitacion(inv.id, ahora + 10)
        await a.cortar_invitacion(inv.id, ahora + 20)
        await a.cortar_invitacion(9999, ahora)                    # una que no existe: nada
        [(guardada, _)] = await a.invitaciones()
        assert guardada.cortada == ahora + 10
        assert guardada == dataclasses.replace(inv, cortada=ahora + 10)
    almacen(escenario)


def test_invitaciones_se_borran_con_la_cuenta_y_con_la_pc(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        beto = await a.crear_cuenta("beto", "Beto")
        casa = await a.agregar_pc(ana.id, "casa", "h1", True)
        trabajo = await a.agregar_pc(ana.id, "trabajo", "h2", False)
        pc_beto = await a.agregar_pc(beto.id, "pc", "h3", True)
        ahora = time.time()
        await a.guardar_invitacion(ana.id, casa.id, "de casa", False, "hu-1", ahora, None)
        de_trabajo = await a.guardar_invitacion(ana.id, trabajo.id, "de trabajo", False, "hu-2", ahora, None)
        de_beto = await a.guardar_invitacion(beto.id, pc_beto.id, "de beto", False, "hu-3", ahora, None)
        await a.borrar_pc(casa.id)
        assert [i.nombre for i, _ in await a.invitaciones()] == ["de trabajo", "de beto"]
        await a.borrar_cuenta(ana.id)
        assert await a.invitaciones() == [(de_beto, "hu-3")]
        assert de_trabajo.id != de_beto.id
    almacen(escenario)


def test_invitaciones_viejas_no_se_listan(almacen):
    async def escenario(a):
        ana = await a.crear_cuenta("ana", "Ana")
        pc = await a.agregar_pc(ana.id, "casa", "h1", True)
        ahora = time.time()
        vieja = await a.guardar_invitacion(ana.id, pc.id, "cortada vieja", False, "hu-1", ahora - 90000, None)
        await a.cortar_invitacion(vieja.id, ahora - 25 * 3600)
        vencida = await a.guardar_invitacion(ana.id, pc.id, "vencida vieja", False, "hu-2", ahora - 90000,
                                             ahora - 26 * 3600)
        reciente = await a.guardar_invitacion(ana.id, pc.id, "cortada hace poco", False, "hu-3", ahora - 90000, None)
        await a.cortar_invitacion(reciente.id, ahora - 3600)
        sin_limite = await a.guardar_invitacion(ana.id, pc.id, "sin límite", False, "hu-4", ahora - 90000, None)
        assert [i.nombre for i, _ in await a.invitaciones()] == ["cortada hace poco", "sin límite"]
        assert vencida.id != sin_limite.id
        # con otro reloj (los tests de la lógica usan uno falso) el corte de 24 h se cuenta desde ahí
        assert len(await a.invitaciones(ahora - 90000 + 3600)) == 4
    almacen(escenario)


def test_invitacion_vigente():
    base = Invitacion(1, 1, 1, "x", False, 100.0, None, None)
    assert base.vigente(10_000_000.0)                                   # sin límite: no vence
    assert not Invitacion(1, 1, 1, "x", False, 100.0, None, 150.0).vigente(120.0)      # cortada
    con_vence = Invitacion(1, 1, 1, "x", False, 100.0, 200.0, None)
    assert con_vence.vigente(199.9)
    assert not con_vence.vigente(200.0) and not con_vence.vigente(300.0)
