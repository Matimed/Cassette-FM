"""Tests de contrato del almacén: los corre cada implementación (hoy memoria; Postgres en la Task 3)."""
import asyncio

import pytest

from cassette_relay.almacen import AlmacenMemoria


@pytest.fixture(params=["memoria"])
def almacen(request):
    """`almacen(escenario)` abre un almacén vacío en un loop nuevo, corre `escenario(almacen)` y lo cierra."""
    async def abrir():
        if request.param == "memoria":
            return AlmacenMemoria()
        raise AssertionError(request.param)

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
