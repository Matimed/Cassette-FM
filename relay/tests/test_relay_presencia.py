import json

import pytest

from cassette_relay.cadenas import Cadenas
from cassette_relay.presencia import directorio, escuchando, sintonia_de, version
from ayudas_relay import cadena, emisora, emisora_mp3
from test_relay_receptores import AJUSTES, PNG, Mundo, correr, esperar, estado_pc


def con_cadenas(almacen, cuentas):
    return Cadenas(almacen, lambda cuenta_id: cuentas.cuenta(cuenta_id) is not None)


async def publicar(m, cuenta, *nombres, version_cadena="v1"):
    assert await m.cadenas.publicar(cuenta.id, cadena(version_cadena, *[emisora(n) for n in nombres]))


async def en_linea(m, token, **estado):
    """La PC conectada con su estado ya recibido por el sitio."""
    ws = await m.pc_en_linea(token, **estado)
    m.__dict__.setdefault("conexiones", []).append(ws)       # que no se cierre al quedar sin dueño
    pc = m.cuentas.pc_de_token(token)
    receptor = next(r for r in m.receptores.de_cuenta(pc.cuenta_id) if r.pc.id == pc.id)
    assert await esperar(lambda: receptor.estado is not None)
    return ws, receptor


def sintonia(usuario, emisora_):
    return {"usuario": usuario, "emisora": emisora_}


def test_directorio_todas_las_cuentas_en_orden():
    async def escenario(m):
        zeta, _, _ = await m.cuenta("zeta")
        ana, _, _ = await m.cuenta("ana")
        await publicar(m, zeta, "Z1")
        await publicar(m, ana, "Rock", "Jazz")
        assert await m.cadenas.poner_icono(ana.id, "Jazz", "vJazz", "image/png", PNG)
        assert directorio(m.cuentas, m.cadenas) == [
            {"usuario": "ana", "nombre": "Ana", "emisoras": [{"nombre": "Rock", "icono": None, "tipo": "spotify"},
                                                             {"nombre": "Jazz", "icono": "vJazz", "tipo": "spotify"}]},
            {"usuario": "zeta", "nombre": "Zeta", "emisoras": [{"nombre": "Z1", "icono": None, "tipo": "spotify"}]}]
    correr(escenario, con_cadenas)


def test_directorio_trae_el_tipo_de_cada_emisora():
    async def escenario(m):
        ana, _, _ = await m.cuenta("ana")
        assert await m.cadenas.publicar(ana.id, cadena("v1", emisora("Rock"), emisora_mp3("Carpeta")))
        emisoras = directorio(m.cuentas, m.cadenas)[0]["emisoras"]
        assert [(e["nombre"], e["tipo"]) for e in emisoras] == [("Rock", "spotify"), ("Carpeta", "mp3")]
    correr(escenario, con_cadenas)


def test_directorio_cuenta_sin_cadena():
    async def escenario(m):
        await m.cuenta("ana")
        assert directorio(m.cuentas, m.cadenas) == [{"usuario": "ana", "nombre": "Ana", "emisoras": []}]
    correr(escenario, con_cadenas)


def test_escuchando_solo_con_oyentes():
    async def escenario(m):
        cuenta, _, token = await m.cuenta("ana")
        await publicar(m, cuenta, "Rock")
        ws, receptor = await en_linea(m, token, sintonia=sintonia("ana", "Rock"), oyentes=0)
        assert escuchando(m.cuentas, m.cadenas, m.receptores) == []
        await ws.send_json(estado_pc(seq=2, sintonia=sintonia("ana", "Rock"), oyentes=1))
        assert await esperar(lambda: receptor.estado["oyentes"] == 1)
        assert escuchando(m.cuentas, m.cadenas, m.receptores) == [
            {"usuario": "ana", "nombre": "Ana", "sintonia": sintonia("ana", "Rock")}]
    correr(escenario, con_cadenas)


def test_escuchando_por_oyente_de_la_web():
    async def escenario(m):
        cuenta, _, token = await m.cuenta("ana")
        await publicar(m, cuenta, "Rock")
        _, receptor = await en_linea(m, token, sintonia=sintonia("ana", "Rock"), oyentes=0)
        receptor.oyentes.agregar(96, cuenta.id)
        assert escuchando(m.cuentas, m.cadenas, m.receptores) == [
            {"usuario": "ana", "nombre": "Ana", "sintonia": sintonia("ana", "Rock")}]
    correr(escenario, con_cadenas)


def test_escuchando_emisora_inexistente_no_figura():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        beto, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        await en_linea(m, tok_ana, sintonia=sintonia("ana", "Fantasma"), oyentes=1)
        await en_linea(m, tok_beto, sintonia=sintonia("nadie", "Rock"), oyentes=1)
        assert escuchando(m.cuentas, m.cadenas, m.receptores) == []
    correr(escenario, con_cadenas)


def test_escuchando_sin_sintonia_o_fuera_de_linea_no_figura():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        beto, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        await en_linea(m, tok_ana, oyentes=3)                       # estado sin sintonia (una emisora propia no publicada)
        ws, _ = await en_linea(m, tok_beto, sintonia=sintonia("ana", "Rock"), oyentes=2)
        await ws.close()
        assert await esperar(lambda: not m.receptores.de_cuenta(beto.id)[0].en_linea)
        assert escuchando(m.cuentas, m.cadenas, m.receptores) == []
    correr(escenario, con_cadenas)


def test_escuchando_una_vez_por_cuenta():
    async def escenario(m):
        ana, _, tok1 = await m.cuenta("ana")
        _, tok2 = await m.otra_pc(ana)
        await publicar(m, ana, "Rock", "Jazz")
        await en_linea(m, tok1, sintonia=sintonia("ana", "Rock"), oyentes=1)
        await en_linea(m, tok2, sintonia=sintonia("ana", "Jazz"), oyentes=1)   # la última en conectarse es la elegida
        assert m.receptores.elegido(ana.id).pc.id == m.cuentas.pc_de_token(tok2).id
        assert escuchando(m.cuentas, m.cadenas, m.receptores) == [
            {"usuario": "ana", "nombre": "Ana", "sintonia": sintonia("ana", "Jazz")}]
    correr(escenario, con_cadenas)


def test_escuchando_ordenado_por_usuario():
    async def escenario(m):
        zeta, _, tz = await m.cuenta("zeta")
        ana, _, ta = await m.cuenta("ana")
        await publicar(m, zeta, "Z")
        await en_linea(m, tz, sintonia=sintonia("zeta", "Z"), oyentes=1)
        await en_linea(m, ta, sintonia=sintonia("zeta", "Z"), oyentes=1)
        assert [e["usuario"] for e in escuchando(m.cuentas, m.cadenas, m.receptores)] == ["ana", "zeta"]
    correr(escenario, con_cadenas)


@pytest.mark.parametrize("crudo", [None, [], "ana/Rock", 3, {}, {"usuario": "ana"}, {"emisora": "Rock"},
                                   {"usuario": "", "emisora": "Rock"}, {"usuario": "ana", "emisora": ""},
                                   {"usuario": "a" * 101, "emisora": "Rock"}, {"usuario": "ana", "emisora": "r" * 101},
                                   {"usuario": 1, "emisora": "Rock"}, {"usuario": "ana", "emisora": 2},
                                   {"usuario": None, "emisora": None}])
def test_sintonia_de_rechaza_formas_raras(crudo):
    async def escenario(m):
        _, _, token = await m.cuenta("ana")
        _, receptor = await en_linea(m, token, sintonia=crudo)
        assert sintonia_de(receptor) is None
    correr(escenario, con_cadenas)


def test_sintonia_de_valida():
    async def escenario(m):
        _, _, token = await m.cuenta("ana")
        _, receptor = await en_linea(m, token, sintonia={"usuario": "u" * 100, "emisora": "Rock", "extra": 1})
        assert sintonia_de(receptor) == ("u" * 100, "Rock")
        receptor.estado = None
        assert sintonia_de(receptor) is None
    correr(escenario, con_cadenas)


def test_version_estable():
    assert version({"a": 1, "b": [1, 2]}) == version(json.loads('{"b": [1, 2], "a": 1}'))
    assert version({"a": 1}) != version({"a": 2})
    assert version({"ñ": "é"}) == version({"ñ": "é"}) and len(version([])) == 64
