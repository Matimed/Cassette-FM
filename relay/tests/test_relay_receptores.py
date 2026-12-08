import asyncio
import dataclasses
import json
import logging
import time
import urllib.parse
from unittest.mock import ANY

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from ayudas_relay import agenda, cadena, emisora, tema
from cassette_relay.almacen import AlmacenMemoria, Invitacion
from cassette_relay.cadenas import Cadenas
from cassette_relay.config import Ajustes
from cassette_relay.cuentas import Cuentas
from cassette_relay.presencia import directorio, escuchando, version
from cassette_relay.receptores import MAX_LOGO, Receptores

CODIGO = "codigo-del-grupo"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
AJUSTES = Ajustes(codigo_grupo=CODIGO, clave_admin="admin-larga", gracia=0.2, espera_orden=0.5, vence_logo=0.4,
                  ping=5.0)


class CadenasFalsas:
    """Lo mínimo de las cadenas (Task 6) que usan los receptores."""

    def __init__(self):
        self.emisoras: dict[int, list[str]] = {}
        self.iconos: dict[tuple[int, str], tuple[str, str, bytes]] = {}
        self.cadena: dict[int, str] = {}

    def versiones(self, cuenta_id):
        return {"cadena": self.cadena.get(cuenta_id), "agendas": {}}

    def emisoras_de(self, cuenta_id):
        return []

    def catalogo_de(self, cuenta_id, nombre):
        return None

    def agenda_de(self, cuenta_id, nombre):
        return None

    def escuchar_cambios(self, funcion):
        pass

    def escuchar_quitadas(self, funcion):
        pass

    def nombres_de(self, cuenta_id):
        return list(self.emisoras.get(cuenta_id, []))

    def icono_version(self, cuenta_id, nombre):
        guardado = self.iconos.get((cuenta_id, nombre))
        return guardado[0] if guardado else None

    async def poner_icono(self, cuenta_id, nombre, version, tipo, datos):
        if nombre not in self.emisoras.get(cuenta_id, []):
            return False
        self.iconos[(cuenta_id, nombre)] = (version, tipo, datos)
        return True


class Mundo:
    """Cuentas con almacén en memoria, `Receptores` y un servidor aiohttp de verdad, todo en un mismo loop."""

    def __init__(self, fabrica_cadenas=None, ajustes=AJUSTES, reloj=time.monotonic, contar=None, contar_turn=None,
                 invitaciones=None):
        self.almacen = AlmacenMemoria()
        self.cuentas = Cuentas(self.almacen, ajustes)
        self.cadenas = fabrica_cadenas(self.almacen, self.cuentas) if fabrica_cadenas else CadenasFalsas()
        self.receptores = Receptores(ajustes, self.cuentas, self.cadenas, reloj, *([contar] if contar else []),
                                     **({"contar_turn": contar_turn} if contar_turn else {}),
                                     **({"invitaciones": invitaciones} if invitaciones else {}))
        app = web.Application()
        app.router.add_get("/casa/control", self.receptores.control)
        app.router.add_get("/casa/audio", self.receptores.audio)
        app.router.add_put("/casa/icono/{nombre:.+}", self.receptores.subir_icono)
        self.servidor = TestServer(app)
        self.sesion = aiohttp.ClientSession()

    async def abrir(self):
        await self.cuentas.cargar()
        await self.servidor.start_server()

    async def cerrar(self):
        await self.sesion.close()
        await self.receptores.cerrar()
        await self.servidor.close()

    async def cuenta(self, usuario="ana", nombre_pc="Notebook"):
        cuenta, pc, token = await self.cuentas.registrar(CODIGO, usuario, usuario.title(), nombre_pc)
        return cuenta, pc, token

    async def otra_pc(self, cuenta, nombre_pc="Celu"):
        link = await self.cuentas.link("pc", cuenta.id)
        _, pc, token = await self.cuentas.asociar(link, nombre_pc)
        return pc, token

    def url(self, ruta):
        return str(self.servidor.make_url(ruta))

    def conectar(self, ruta, token):
        return self.sesion.ws_connect(self.url(ruta), headers={"Authorization": f"Bearer {token}"})

    async def pc_en_linea(self, token, **estado):
        """Control abierto con hola y bienvenida/demanda ya recibidas; manda un primer estado si se lo piden."""
        ws = await self.conectar("/casa/control", token)
        await ws.send_json({"tipo": "hola", "protocolo": 6, "calidades": [64, 96, 160]})
        assert (await recibir(ws, "bienvenida"))["tipo"] == "bienvenida"
        await recibir(ws, "demanda")
        if estado:
            await ws.send_json(estado_pc(**estado))
        return ws

    def subir(self, nombre, token, datos=PNG, tipo="image/png", v="v1"):
        ruta = f"/casa/icono/{urllib.parse.quote(nombre, safe='')}?v={v}"
        headers = {"Content-Type": tipo, "Authorization": f"Bearer {token}"}
        return self.sesion.put(self.url(ruta), data=datos, headers=headers)


def estado_pc(seq=1, **extra):
    base = {"tipo": "estado", "seq": seq, "encendida": True, "estacion": "A", "pista": "Artista - Tema",
            "estaciones": ["A", "B"], "fuente": "local", "segundo": 12.5, "oyentes": 0, "iconos": {}}
    return {**base, **extra}


async def recibir(ws, tipo, timeout=2.0):
    fin = time.monotonic() + timeout
    while time.monotonic() < fin:
        try:
            mensaje = await ws.receive_json(timeout=max(0.01, fin - time.monotonic()))
        except (TimeoutError, TypeError):
            break
        if mensaje.get("tipo") == tipo:
            return mensaje
    raise AssertionError(f"no llegó un {tipo!r}")


async def esperar(condicion, timeout=2.0):
    fin = time.monotonic() + timeout
    while time.monotonic() < fin:
        if condicion():
            return True
        await asyncio.sleep(0.01)
    return False


async def se_cierra(ws, timeout=2.0):
    """True si el WebSocket termina (cierre o fin) dentro del plazo."""
    try:
        while True:
            m = await ws.receive(timeout=timeout)
            if m.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED,
                          aiohttp.WSMsgType.ERROR):
                return True
    except TimeoutError:
        return False


def correr(escenario, fabrica_cadenas=None, ajustes=AJUSTES, reloj=time.monotonic, contar=None, contar_turn=None,
           invitaciones=None):
    async def principal():
        m = Mundo(fabrica_cadenas, ajustes, reloj, contar, contar_turn, invitaciones)
        await m.abrir()
        try:
            return await escenario(m)
        finally:
            await m.cerrar()
    return asyncio.run(principal())


@pytest.mark.parametrize("ruta", ["/casa/control", "/casa/audio?calidad=96"])
@pytest.mark.parametrize("token", ["", "token-que-no-existe"])
def test_token_desconocido_401(ruta, token):
    async def escenario(m):
        await m.cuenta()
        with pytest.raises(aiohttp.WSServerHandshakeError) as e:
            await m.conectar(ruta, token)
        assert e.value.status == 401
    correr(escenario)


def test_hola_recibe_bienvenida_y_demanda():
    async def escenario(m):
        cuenta, _, token = await m.cuenta("ana")
        m.cadenas.cadena[cuenta.id] = "v7"
        antes = time.time()
        ws = await m.conectar("/casa/control", token)
        await ws.send_json({"tipo": "hola", "protocolo": 6, "calidades": [64, 96]})
        recibido = await ws.receive_json(timeout=2)
        assert recibido["tipo"] == "bienvenida"
        assert recibido["usuario"] == "ana" and recibido["publica"] is True
        assert recibido["cadena"] == "v7" and recibido["agendas"] == {}
        assert antes <= recibido["hora"] <= time.time()
        assert await ws.receive_json(timeout=2) == {"tipo": "demanda", "calidades": []}
    correr(escenario)


def test_turn_bytes_valido_se_suma_y_lo_que_no_cumple_se_ignora(caplog):
    sumado = []

    async def escenario(m):
        cuenta, _, token = await m.cuenta("ana")
        ws = await m.pc_en_linea(token)
        for valido in (1234, 0, 100_000_000):
            await ws.send_json({"tipo": "turn_bytes", "bytes": valido})
        for malo in (-1, 100_000_001, True, False, "500", 1.5, None, [5]):
            await ws.send_json({"tipo": "turn_bytes", "bytes": malo})
        await ws.send_json({"tipo": "turn_bytes"})
        await ws.send_json(estado_pc(seq=9, pista="fin"))           # el último mensaje: cuando se procesa, ya se vio todo
        assert await esperar(lambda: (m.receptores.de_cuenta(cuenta.id)[0].estado or {}).get("pista") == "fin")
    correr(escenario, contar_turn=sumado.append)
    assert sumado == [1234, 0, 100_000_000]
    assert "turn_bytes" in caplog.text            # los inválidos dejan un aviso (uno por minuto)


def test_bienvenida_sin_cadena_y_pc_no_publica():
    async def escenario(m):
        cuenta, _, _ = await m.cuenta()
        _, token = await m.otra_pc(cuenta)
        ws = await m.conectar("/casa/control", token)
        await ws.send_json({"tipo": "hola", "protocolo": 6, "calidades": [96]})
        recibido = await recibir(ws, "bienvenida")
        assert recibido["cadena"] is None and recibido["publica"] is False
    correr(escenario)


def test_protocolo_viejo_se_corta(caplog):
    caplog.set_level(logging.ERROR, logger="cassette_relay")

    async def escenario(m):
        _, _, token = await m.cuenta()
        ws = await m.conectar("/casa/control", token)
        await ws.send_json({"tipo": "hola", "protocolo": 1, "calidades": [96]})
        assert await se_cierra(ws)
        assert not any(r.en_linea for r in m.receptores.de_cuenta(1))
    correr(escenario)
    assert "otro protocolo" in caplog.text


def test_hola_con_protocolo_2_se_corta(caplog):
    caplog.set_level(logging.ERROR, logger="cassette_relay")

    async def escenario(m):
        _, _, token = await m.cuenta()
        ws = await m.conectar("/casa/control", token)
        await ws.send_json({"tipo": "hola", "protocolo": 2, "calidades": [96]})        # el de antes de las piezas
        assert await se_cierra(ws)
        assert not any(r.en_linea for r in m.receptores.de_cuenta(1))
    correr(escenario)
    assert "otro protocolo" in caplog.text


def test_hola_con_protocolo_5_se_corta(caplog):
    caplog.set_level(logging.ERROR, logger="cassette_relay")

    async def escenario(m):
        _, _, token = await m.cuenta()
        ws = await m.conectar("/casa/control", token)
        await ws.send_json({"tipo": "hola", "protocolo": 5, "calidades": [96]})        # el de antes de las invitaciones
        assert await se_cierra(ws)
        assert not any(r.en_linea for r in m.receptores.de_cuenta(1))
    correr(escenario)
    assert "otro protocolo" in caplog.text


def test_dos_pcs_de_la_misma_cuenta_son_dos_receptores():
    async def escenario(m):
        cuenta, pc1, token1 = await m.cuenta()
        pc2, token2 = await m.otra_pc(cuenta)
        ws1 = await m.pc_en_linea(token1, estacion="A")
        ws2 = await m.pc_en_linea(token2, estacion="B", seq=1)
        assert await esperar(lambda: all(r.estado for r in m.receptores.de_cuenta(cuenta.id)))
        por_pc = {r.pc.id: r for r in m.receptores.de_cuenta(cuenta.id)}
        assert set(por_pc) == {pc1.id, pc2.id}
        assert por_pc[pc1.id].estado["estacion"] == "A" and por_pc[pc2.id].estado["estacion"] == "B"
        assert por_pc[pc1.id].oyentes is not por_pc[pc2.id].oyentes
        assert all(r.en_linea for r in por_pc.values())
        assert m.receptores.de_cuenta(cuenta.id + 1) == []
        await ws1.close()
        await ws2.close()
    correr(escenario)


def test_estado_se_guarda_sin_tipo_ni_seq_y_descarta_seq_viejo():
    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        ws = await m.pc_en_linea(token, seq=2, estacion="B")
        await ws.send_json(estado_pc(seq=1, estacion="A"))
        await ws.send_json(estado_pc(seq="3", estacion="A"))
        await ws.send_str("{roto")
        await ws.send_json({"tipo": "latido"})
        await ws.send_bytes(b"binario en el control")
        await ws.send_json(estado_pc(seq=3, estacion="C"))
        (receptor,) = m.receptores.de_cuenta(cuenta.id)
        assert await esperar(lambda: receptor.estado and receptor.estado["estacion"] == "C")
        assert "tipo" not in receptor.estado and "seq" not in receptor.estado
        assert receptor.estado["pista"] == "Artista - Tema"
    correr(escenario)


def test_seq_vuelve_a_empezar_al_reconectar():
    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        ws = await m.pc_en_linea(token, seq=5, estacion="B")
        (receptor,) = m.receptores.de_cuenta(cuenta.id)
        assert await esperar(lambda: receptor.estado is not None)
        await ws.close()
        assert await esperar(lambda: not receptor.en_linea)
        assert receptor.estado["estacion"] == "B"                # el último estado queda aunque se haya ido
        await m.pc_en_linea(token, seq=1, estacion="C")
        assert await esperar(lambda: receptor.estado["estacion"] == "C")
    correr(escenario)


def test_tipo_desconocido_se_ignora_con_aviso(caplog):
    caplog.set_level(logging.WARNING, logger="cassette_relay")

    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        ws = await m.pc_en_linea(token)
        await ws.send_json({"tipo": "algo-nuevo"})
        await ws.send_json(estado_pc(seq=2, estacion="B"))
        (receptor,) = m.receptores.de_cuenta(cuenta.id)
        assert await esperar(lambda: receptor.estado and receptor.estado["estacion"] == "B")
    correr(escenario)
    assert "algo-nuevo" in caplog.text


def test_control_nuevo_reemplaza_al_viejo():
    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        viejo = await m.pc_en_linea(token)
        nuevo = await m.pc_en_linea(token)
        assert await se_cierra(viejo)
        (receptor,) = m.receptores.de_cuenta(cuenta.id)
        assert receptor.en_linea
        tarea = asyncio.create_task(receptor.orden("siguiente"))
        orden = await recibir(nuevo, "siguiente")
        await nuevo.send_json({"tipo": "resultado", "id": orden["id"], "ok": True})
        assert await tarea == (200, {"ok": True})
    correr(escenario)


def test_orden_llega_y_vuelve_su_resultado():
    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        ws = await m.pc_en_linea(token)
        (receptor,) = m.receptores.de_cuenta(cuenta.id)

        async def contestar(tipo, ok=True, error=None):
            orden = await recibir(ws, tipo)
            respuesta = {"tipo": "resultado", "id": orden["id"], "ok": ok}
            if error:
                respuesta["error"] = error
            await ws.send_json(respuesta)
            return orden

        pendiente = asyncio.create_task(contestar("sintonizar"))
        assert await receptor.orden("sintonizar", estacion="a/b?c") == (200, {"ok": True})
        orden = await pendiente
        assert orden["estacion"] == "a/b?c" and orden["id"]
        pendiente = asyncio.create_task(contestar("sintonizar", ok=False, error="esa emisora no existe"))
        assert await receptor.orden("sintonizar", estacion="Z") == (409, {"error": "esa emisora no existe"})
        await pendiente
        pendiente = asyncio.create_task(contestar("anterior"))
        assert await receptor.orden("anterior") == (200, {"ok": True})
        await pendiente
    correr(escenario)


def test_orden_sin_control_503_y_sin_respuesta_504():
    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        ws = await m.pc_en_linea(token)
        (receptor,) = m.receptores.de_cuenta(cuenta.id)
        inicio = time.monotonic()
        estado, cuerpo = await receptor.orden("siguiente")
        assert estado == 504 and "error" in cuerpo and 0.4 < time.monotonic() - inicio < 1.5
        await ws.close()
        assert await esperar(lambda: not receptor.en_linea)
        assert await receptor.orden("siguiente") == (503, {"error": "la radio está fuera de línea"})
    correr(escenario)


def test_orden_pendiente_y_control_caido():
    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        ws = await m.pc_en_linea(token)
        (receptor,) = m.receptores.de_cuenta(cuenta.id)
        tarea = asyncio.create_task(receptor.orden("anterior"))
        await recibir(ws, "anterior")
        inicio = time.monotonic()
        await ws.close()
        assert await tarea == (503, {"error": "la radio se desconectó"})
        assert time.monotonic() - inicio < 0.4
    correr(escenario)


@pytest.mark.parametrize("calidad", ["128", "abc", ""])
def test_audio_calidad_invalida(calidad):
    async def escenario(m):
        _, _, token = await m.cuenta()
        ws = await m.conectar(f"/casa/audio?calidad={calidad}", token)
        mensaje = await ws.receive(timeout=2)
        assert mensaje.type == aiohttp.WSMsgType.CLOSE and mensaje.data == 1008
    correr(escenario)


def test_audio_va_solo_a_los_oyentes_de_ese_receptor():
    async def escenario(m):
        cuenta, _, token1 = await m.cuenta()
        _, token2 = await m.otra_pc(cuenta)
        otra_cuenta, _, token3 = await m.cuenta("beto")
        audio1 = await m.conectar("/casa/audio?calidad=96", token1)
        await m.pc_en_linea(token1)
        await m.pc_en_linea(token2)
        await m.pc_en_linea(token3)
        r1, r2 = sorted(m.receptores.de_cuenta(cuenta.id), key=lambda r: r.pc.id)
        (r3,) = m.receptores.de_cuenta(otra_cuenta.id)
        propio = r1.oyentes.agregar(96, cuenta.id)
        ajeno_de_la_cuenta = r2.oyentes.agregar(96, cuenta.id)
        ajeno = r3.oyentes.agregar(96, otra_cuenta.id)
        otra_calidad = r1.oyentes.agregar(64, cuenta.id)
        await audio1.send_bytes(b"mp3")
        assert await propio.tomar(2) == b"mp3"
        assert await ajeno_de_la_cuenta.tomar(0.1) is None
        assert await ajeno.tomar(0.1) is None
        assert await otra_calidad.tomar(0.1) is None
    correr(escenario)


def test_audio_nuevo_reemplaza_al_viejo():
    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        viejo = await m.conectar("/casa/audio?calidad=96", token)
        nuevo = await m.conectar("/casa/audio?calidad=96", token)
        assert await se_cierra(viejo)
        (receptor,) = m.receptores.de_cuenta(cuenta.id)
        oyente = receptor.oyentes.agregar(96, cuenta.id)
        await nuevo.send_bytes(b"nuevo")
        assert await oyente.tomar(2) == b"nuevo"
    correr(escenario)


def test_demanda_al_primer_oyente_y_al_vencer_la_gracia():
    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        ws = await m.pc_en_linea(token)
        (receptor,) = m.receptores.de_cuenta(cuenta.id)
        oyente = receptor.oyentes.agregar(64, cuenta.id)
        assert await recibir(ws, "demanda") == {"tipo": "demanda", "calidades": [64]}
        receptor.oyentes.quitar(oyente)
        inicio = time.monotonic()
        assert await recibir(ws, "demanda") == {"tipo": "demanda", "calidades": []}
        assert time.monotonic() - inicio >= 0.15
    correr(escenario)


def test_hola_trae_la_demanda_vigente():
    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        ws = await m.pc_en_linea(token)
        (receptor,) = m.receptores.de_cuenta(cuenta.id)
        await ws.close()
        assert await esperar(lambda: not receptor.en_linea)
        receptor.oyentes.agregar(160, cuenta.id)
        ws2 = await m.conectar("/casa/control", token)
        await ws2.send_json({"tipo": "hola", "protocolo": 6, "calidades": [160]})
        assert await recibir(ws2, "demanda") == {"tipo": "demanda", "calidades": [160]}
    correr(escenario)


def test_elegido_prefiere_el_que_tiene_oyentes():
    async def escenario(m):
        cuenta, pc1, token1 = await m.cuenta()
        pc2, token2 = await m.otra_pc(cuenta)
        pc3, token3 = await m.otra_pc(cuenta, "Tablet")
        assert m.receptores.elegido(cuenta.id) is None
        ws1 = await m.pc_en_linea(token1, oyentes=2)
        ws2 = await m.pc_en_linea(token2, oyentes=0)
        ws3 = await m.pc_en_linea(token3, oyentes=2)
        por_pc = {r.pc.id: r for r in m.receptores.de_cuenta(cuenta.id)}
        assert await esperar(lambda: all(r.estado for r in por_pc.values()))
        assert m.receptores.elegido(cuenta.id).pc.id == pc3.id        # con oyentes, el último que se conectó
        await ws3.close()
        assert await esperar(lambda: not por_pc[pc3.id].en_linea)
        assert m.receptores.elegido(cuenta.id).pc.id == pc1.id
        await ws1.close()
        assert await esperar(lambda: not por_pc[pc1.id].en_linea)
        assert m.receptores.elegido(cuenta.id).pc.id == pc2.id        # sin oyentes, el único en línea
        await ws2.close()
        assert await esperar(lambda: not por_pc[pc2.id].en_linea)
        assert m.receptores.elegido(cuenta.id) is None
    correr(escenario)


def test_elegido_prefiere_el_que_tiene_oyentes_de_la_web_aunque_su_estado_sea_viejo():
    """Los oyentes que el sitio le reparte a una PC los sabe en el acto; los del estado pueden ser de hace un rato."""
    async def escenario(m):
        cuenta, pc1, token1 = await m.cuenta()
        pc2, token2 = await m.otra_pc(cuenta)
        ws1 = await m.pc_en_linea(token1, oyentes=0)
        ws2 = await m.pc_en_linea(token2, oyentes=3)                  # dijo tener oyentes (y es la última conectada)
        por_pc = {r.pc.id: r for r in m.receptores.de_cuenta(cuenta.id)}
        assert await esperar(lambda: all(r.estado for r in por_pc.values()))
        assert m.receptores.elegido(cuenta.id).pc.id == pc2.id
        oyente = por_pc[pc1.id].oyentes.agregar(160, cuenta.id)      # alguien escucha por la web a la primera
        assert m.receptores.elegido(cuenta.id).pc.id == pc1.id
        por_pc[pc1.id].oyentes.quitar(oyente)
        assert m.receptores.elegido(cuenta.id).pc.id == pc2.id
        await ws1.close()
        await ws2.close()
    correr(escenario)


def test_elegido_sin_oyentes_es_el_ultimo_conectado():
    async def escenario(m):
        cuenta, pc1, token1 = await m.cuenta()
        pc2, token2 = await m.otra_pc(cuenta)
        await m.pc_en_linea(token1, oyentes=0)
        await m.pc_en_linea(token2, oyentes="muchos")                 # un valor que no es un número no cuenta
        assert m.receptores.elegido(cuenta.id).pc.id == pc2.id
    correr(escenario)


def test_pc_borrada_se_desconecta():
    async def escenario(m):
        cuenta, pc2, token2 = await m.cuenta()
        pc1, token1 = await m.otra_pc(cuenta)          # se borra un receptor: la que publica sigue igual
        control = await m.pc_en_linea(token1)
        audio = await m.conectar("/casa/audio?calidad=96", token1)
        otro = await m.pc_en_linea(token2)
        por_pc = {r.pc.id: r for r in m.receptores.de_cuenta(cuenta.id)}
        oyente = por_pc[pc1.id].oyentes.agregar(96, cuenta.id)
        orden = asyncio.create_task(por_pc[pc1.id].orden("siguiente"))
        await recibir(control, "siguiente")
        await m.cuentas.borrar_pc(pc1.id)
        assert await orden == (503, {"error": "la radio se desconectó"})
        assert await se_cierra(control) and await se_cierra(audio)
        assert oyente.cerrado and await oyente.tomar(0.1) == b""
        assert [r.pc.id for r in m.receptores.de_cuenta(cuenta.id)] == [pc2.id]
        assert not otro.closed and por_pc[pc2.id].en_linea           # la otra PC sigue
        with pytest.raises(aiohttp.WSServerHandshakeError) as e:
            await m.conectar("/casa/control", token1)
        assert e.value.status == 401
    correr(escenario)


def test_borrar_la_que_publica_pasa_la_publicacion_a_la_ultima_conectada_y_la_reconecta():
    async def escenario(m):
        cuenta, pc1, token1 = await m.cuenta()
        pc2, token2 = await m.otra_pc(cuenta)
        pc3, token3 = await m.otra_pc(cuenta, "Tablet")               # la última que se sumó, pero nunca se conectó
        ws2 = await m.pc_en_linea(token2)
        await m.cuentas.borrar_pc(pc1.id)
        assert [p.id for p in m.cuentas.pcs_de(cuenta.id) if p.publica] == [pc2.id]
        assert await se_cierra(ws2)                                   # la PC reconecta y se entera por la bienvenida
        ws2 = await m.conectar("/casa/control", token2)
        await ws2.send_json({"tipo": "hola", "protocolo": 6, "calidades": [96]})
        assert (await recibir(ws2, "bienvenida"))["publica"] is True
        receptor = next(r for r in m.receptores.de_cuenta(cuenta.id) if r.pc.id == pc2.id)
        assert receptor.pc.publica is True
    correr(escenario)


def test_cuenta_borrada_corta_todas_sus_pcs():
    async def escenario(m):
        cuenta, _, token1 = await m.cuenta()
        _, token2 = await m.otra_pc(cuenta)
        ws1, ws2 = await m.pc_en_linea(token1), await m.pc_en_linea(token2)
        await m.cuentas.borrar(cuenta.id)
        assert await se_cierra(ws1) and await se_cierra(ws2)
        assert m.receptores.de_cuenta(cuenta.id) == [] and m.receptores.elegido(cuenta.id) is None
    correr(escenario)


# --- logos ---

def test_pide_cada_logo_una_vez_y_solo_los_de_la_cadena():
    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        m.cadenas.emisoras[cuenta.id] = ["Más Gasolina F.M.", "A"]
        ws = await m.pc_en_linea(token, iconos={"Más Gasolina F.M.": "v1", "Fuera": "v1"})
        assert await recibir(ws, "pedir_icono") == {"tipo": "pedir_icono", "estacion": "Más Gasolina F.M."}
        await ws.send_json(estado_pc(seq=2, iconos={"Más Gasolina F.M.": "v1", "Fuera": "v1"}))
        with pytest.raises(AssertionError):
            await recibir(ws, "pedir_icono", timeout=0.3)
    correr(escenario)


def test_no_pide_el_logo_que_las_cadenas_ya_tienen():
    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        m.cadenas.emisoras[cuenta.id] = ["A", "B"]
        m.cadenas.iconos[(cuenta.id, "A")] = ("v1", "image/png", PNG)
        ws = await m.pc_en_linea(token, iconos={"A": "v1", "B": "v1"})
        assert (await recibir(ws, "pedir_icono"))["estacion"] == "B"
        await ws.send_json(estado_pc(seq=2, iconos={"A": "v2"}))             # cambió la versión: se repide
        assert (await recibir(ws, "pedir_icono"))["estacion"] == "A"
    correr(escenario)


def test_pc_que_no_publica_no_recibe_pedidos_de_logo():
    async def escenario(m):
        cuenta, _, _ = await m.cuenta()
        m.cadenas.emisoras[cuenta.id] = ["A"]
        _, token = await m.otra_pc(cuenta)
        ws = await m.pc_en_linea(token, iconos={"A": "v1"})
        with pytest.raises(AssertionError):
            await recibir(ws, "pedir_icono", timeout=0.3)
    correr(escenario)


def test_logo_pendiente_vence_y_se_repide():
    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        m.cadenas.emisoras[cuenta.id] = ["A"]
        ws = await m.pc_en_linea(token, iconos={"A": "v1"})
        await recibir(ws, "pedir_icono")
        await asyncio.sleep(0.5)
        await ws.send_json(estado_pc(seq=2, iconos={"A": "v1"}))
        assert (await recibir(ws, "pedir_icono"))["estacion"] == "A"
    correr(escenario)


def test_logo_se_repide_al_reconectar():
    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        m.cadenas.emisoras[cuenta.id] = ["A"]
        ws = await m.pc_en_linea(token, iconos={"A": "v1"})
        await recibir(ws, "pedir_icono")
        await ws.close()
        ws2 = await m.pc_en_linea(token, iconos={"A": "v1"})
        assert (await recibir(ws2, "pedir_icono"))["estacion"] == "A"
    correr(escenario)


def test_subir_logo_se_guarda_en_las_cadenas_y_no_se_repide():
    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        nombre = "Más Gasolina F.M."
        m.cadenas.emisoras[cuenta.id] = [nombre, "a/b?c"]
        ws = await m.pc_en_linea(token, iconos={nombre: "v1"})
        await recibir(ws, "pedir_icono")
        async with m.subir(nombre, token) as r:
            assert r.status == 204
        assert m.cadenas.iconos[(cuenta.id, nombre)] == ("v1", "image/png", PNG)
        await ws.send_json(estado_pc(seq=2, iconos={nombre: "v1"}))
        with pytest.raises(AssertionError):
            await recibir(ws, "pedir_icono", timeout=0.3)
        async with m.subir("a/b?c", token, v="v9") as r:
            assert r.status == 204
        assert m.cadenas.iconos[(cuenta.id, "a/b?c")][0] == "v9"
    correr(escenario)


def test_logo_rechazado():
    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        m.cadenas.emisoras[cuenta.id] = ["A"]
        casos = [(dict(nombre="Z"), 400), (dict(nombre="A", tipo="image/svg+xml"), 415),
                 (dict(nombre="A", datos=b"x" * (MAX_LOGO + 1)), 413), (dict(nombre="A", datos=b""), 400)]
        for kw, esperado in casos:
            async with m.subir(token=token, **kw) as r:
                assert r.status == esperado, kw
        assert m.cadenas.iconos == {}
        async with m.subir("A", "otro-token") as r:
            assert r.status == 401
    correr(escenario)


def test_logo_de_pc_que_no_publica_403():
    async def escenario(m):
        cuenta, _, _ = await m.cuenta()
        m.cadenas.emisoras[cuenta.id] = ["A"]
        _, token = await m.otra_pc(cuenta)
        async with m.subir("A", token) as r:
            assert r.status == 403
        assert m.cadenas.iconos == {}
    correr(escenario)


def test_logo_que_las_cadenas_no_guardan_da_409():
    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        m.cadenas.emisoras[cuenta.id] = ["A"]
        m.cadenas.poner_icono = lambda *a: asyncio.sleep(0, False)
        async with m.subir("A", token) as r:
            assert r.status == 409
    correr(escenario)


def test_log_sin_tokens(caplog):
    caplog.set_level(logging.DEBUG, logger="cassette_relay")
    tokens = []

    async def escenario(m):
        cuenta, _, token = await m.cuenta()
        tokens.append(token)
        ws = await m.pc_en_linea(token, iconos={"A": "v1"})
        await ws.send_json({"tipo": "algo-nuevo"})
        with pytest.raises(aiohttp.WSServerHandshakeError):
            await m.conectar("/casa/control", "otro-token-secreto")
    correr(escenario)
    assert tokens[0] not in caplog.text and "otro-token-secreto" not in caplog.text


# --- emisoras de otras cadenas (pedirlas, sus cambios, directorio y presencia) ---

ENTRE = 0.4
AJUSTES_AJENAS = dataclasses.replace(AJUSTES, entre_difusiones=ENTRE)
MUCHOS = "demasiados pedidos: probá en un minuto"


def con_cadenas(almacen, cuentas):
    return Cadenas(almacen, lambda cuenta_id: cuentas.cuenta(cuenta_id) is not None)


def sintonia(usuario, emisora_):
    return {"usuario": usuario, "emisora": emisora_}


def receptor_de(m, token):
    pc = m.cuentas.pc_de_token(token)
    return next(r for r in m.receptores.de_cuenta(pc.cuenta_id) if r.pc.id == pc.id)


async def publicar(m, cuenta, *nombres, version_cadena="v1"):
    assert await m.cadenas.publicar(cuenta.id, cadena(version_cadena, *[emisora(n) for n in nombres]))


async def con_agenda(m, cuenta, *nombres):
    """Lo que hace la PC dueña al conectar: le deja al sitio la agenda (vacía) de cada emisora; sin ella no se opera."""
    for nombre in nombres or ("Rock",):
        assert await m.cadenas.agenda(cuenta.id, agenda(nombre, "a0", corrimiento=0.0, pedidos=[]))


async def sintonizada(m, token, usuario, emisora_, **extra):
    """La PC en línea, ya con una `sintonia` en el estado que el sitio recibió."""
    ws = await m.pc_en_linea(token, sintonia=sintonia(usuario, emisora_), **extra)
    r = receptor_de(m, token)
    assert await esperar(lambda: (r.estado or {}).get("sintonia") == sintonia(usuario, emisora_))
    return ws


async def saltar_del_dueno(m, cuenta, emisora_="Rock"):
    """Cambia la agenda como lo hace el sitio (una operación del dueño) y devuelve su versión nueva."""
    hecha = await m.cadenas.operar(cuenta.id, emisora_, {"op": "saltar", "usuario": cuenta.usuario, "emisora": emisora_,
                                                         "en": time.time()}, cuenta.usuario, True)
    assert isinstance(hecha, dict)
    return hecha["version"]


async def pedir(ws, usuario, emisora_, ident="p1"):
    await ws.send_json({"tipo": "pedir_emisora", "id": ident, "usuario": usuario, "emisora": emisora_})
    return await recibir(ws, "emisora")


async def no_llega(ws, *tipos, timeout=0.3):
    """Falla si en `timeout` llega un mensaje de alguno de esos tipos."""
    fin = time.monotonic() + timeout
    while time.monotonic() < fin:
        try:
            mensaje = await ws.receive_json(timeout=max(0.01, fin - time.monotonic()))
        except (TimeoutError, TypeError):
            return
        assert mensaje.get("tipo") not in tipos, mensaje


async def juntar(ws, tipo, durante):
    """Todos los mensajes de ese tipo que llegan en `durante` segundos."""
    fin = time.monotonic() + durante
    recibidos = []
    while time.monotonic() < fin:
        try:
            mensaje = await ws.receive_json(timeout=max(0.01, fin - time.monotonic()))
        except (TimeoutError, TypeError):
            break
        if mensaje.get("tipo") == tipo:
            recibidos.append((time.monotonic(), mensaje))
    return recibidos


def test_pedir_emisora_devuelve_catalogo_y_agenda():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock", "Jazz")
        assert await m.cadenas.agenda(ana.id, agenda("Rock", "a1"))
        ws_ana = await m.pc_en_linea(tok_ana, desfase_reloj=2.5)
        ws = await m.pc_en_linea(tok_beto)
        respuesta = await pedir(ws, "ana", "Rock")
        assert respuesta == {
            "tipo": "emisora", "id": "p1", "ok": True, "usuario": "ana", "emisora": "Rock",
            "catalogo": {"tipo": "spotify", "dj": {"voz": "es-AR-TomasNeural", "idioma": "es"}, "peticiones": True,
                         "temas": [tema()]},
            "agenda": {"version": m.cadenas.agenda_de(ana.id, "Rock")["version"], "corrimiento": 12.5,
                       "pedidos": [{"id": ANY, "inicio": 30, "tema": tema(), "de": None}]},
            "voces": []}
        sin_agenda = await pedir(ws, "ana", "Jazz", "p2")
        assert sin_agenda["id"] == "p2" and sin_agenda["ok"] is True and sin_agenda["agenda"] is None
        assert not ws_ana.closed
    correr(escenario, con_cadenas)


def test_pedir_emisora_con_el_dueno_desconectado():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        assert await m.cadenas.agenda(ana.id, agenda("Rock", "a1"))
        ws_ana = await m.pc_en_linea(tok_ana, desfase_reloj=1.5)
        ws = await m.pc_en_linea(tok_beto)
        await ws_ana.close()
        assert await esperar(lambda: not receptor_de(m, tok_ana).en_linea)
        respuesta = await pedir(ws, "ana", "Rock")
        assert respuesta["ok"] is True and respuesta["agenda"]["version"] == m.cadenas.agenda_de(ana.id, "Rock")["version"]
        assert "desfase_dueno" not in respuesta
    correr(escenario, con_cadenas)


def test_pedir_emisora_inexistente():
    async def escenario(m):
        ana, _, _ = await m.cuenta("ana")
        _, _, token = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        ws = await m.pc_en_linea(token)
        assert await pedir(ws, "ana", "Fantasma") == {"tipo": "emisora", "id": "p1", "ok": False,
                                                      "error": "esa emisora no existe"}
        assert (await pedir(ws, "nadie", "Rock", "p2"))["error"] == "esa emisora no existe"
        assert (await pedir(ws, "beto", "Rock", "p3"))["ok"] is False
    correr(escenario, con_cadenas)


def test_pedir_emisora_invalida_o_de_mas(caplog):
    caplog.set_level(logging.WARNING, logger="cassette_relay")
    ahora = [1000.0]

    async def escenario(m):
        ana, _, _ = await m.cuenta("ana")
        _, _, token = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        ws = await m.pc_en_linea(token)
        malos = [{"usuario": "ana", "emisora": "Rock"},                                # sin id
                 {"id": "", "usuario": "ana", "emisora": "Rock"},
                 {"id": "i" * 41, "usuario": "ana", "emisora": "Rock"},
                 {"id": 7, "usuario": "ana", "emisora": "Rock"},
                 {"id": "x", "usuario": 5, "emisora": "Rock"},
                 {"id": "x", "usuario": "ana", "emisora": "r" * 101},
                 {"id": "x", "usuario": "ana", "emisora": None},
                 {"id": "x", "usuario": "", "emisora": "Rock"}]
        for mal in malos:
            await ws.send_json({"tipo": "pedir_emisora", **mal})
        await no_llega(ws, "emisora")
        assert not ws.closed
        assert caplog.text.count("pedir_emisora inválido") == 1           # un aviso por minuto, no por mensaje
        for n in range(30):                                                  # los inválidos no gastaron el tope
            assert (await pedir(ws, "ana", "Rock", f"i{n}"))["ok"] is True
        de_mas = await pedir(ws, "ana", "Rock", "i30")
        assert de_mas == {"tipo": "emisora", "id": "i30", "ok": False, "error": MUCHOS}
        assert (await pedir(ws, "ana", "Rock", "i31"))["error"] == MUCHOS
        ahora[0] += 59
        assert (await pedir(ws, "ana", "Rock", "i32"))["error"] == MUCHOS
        ahora[0] += 2
        assert (await pedir(ws, "ana", "Rock", "i33"))["ok"] is True       # pasó el minuto
    correr(escenario, con_cadenas, reloj=lambda: ahora[0])


def test_el_tope_de_pedidos_es_por_pc():
    async def escenario(m):
        ana, _, _ = await m.cuenta("ana")
        _, _, tok_b = await m.cuenta("beto")
        _, _, tok_c = await m.cuenta("carla")
        await publicar(m, ana, "Rock")
        ws_b, ws_c = await m.pc_en_linea(tok_b), await m.pc_en_linea(tok_c)
        for n in range(31):
            await pedir(ws_b, "ana", "Rock", f"b{n}")
        assert (await pedir(ws_b, "ana", "Rock", "b31"))["error"] == MUCHOS
        assert (await pedir(ws_c, "ana", "Rock", "c0"))["ok"] is True
    correr(escenario, con_cadenas)


def test_agenda_nueva_a_los_sintonizados():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        _, _, tok_carla = await m.cuenta("carla")
        await publicar(m, ana, "Rock", "Jazz")
        ws_ana = await sintonizada(m, tok_ana, "ana", "Rock")            # la PC que publica, en su propia emisora
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock")
        ws_carla = await sintonizada(m, tok_carla, "ana", "Jazz")
        await ws_ana.send_json(agenda("Rock", "a2"))
        recibido = await recibir(ws_beto, "agenda_ajena")
        assert recibido == {"tipo": "agenda_ajena", "usuario": "ana", "emisora": "Rock",
                            "agenda": {"version": m.cadenas.agenda_de(ana.id, "Rock")["version"], "corrimiento": 12.5,
                                       "pedidos": [{"id": ANY, "inicio": 30, "tema": tema(), "de": None}]}}
        await no_llega(ws_carla, "agenda_ajena")
        await no_llega(ws_ana, "agenda_ajena")
    correr(escenario, con_cadenas)


def test_agenda_que_cambia_entre_el_pedido_y_el_estado_se_manda_al_sintonizar():
    """Entre la respuesta a `pedir_emisora` y el `estado` con la `sintonia` nueva el sitio no ve a la PC como
    sintonizada: la agenda que cambió en ese hueco se le manda cuando el estado llega."""
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        ws_ana = await m.pc_en_linea(tok_ana)
        await ws_ana.send_json(agenda("Rock", "a1"))
        ws_beto = await m.pc_en_linea(tok_beto)
        assert (await pedir(ws_beto, "ana", "Rock"))["agenda"]["version"] == m.cadenas.agenda_de(ana.id, "Rock")["version"]
        a2 = await saltar_del_dueno(m, ana)                          # beto todavía no figura sintonizado: no se le manda
        await no_llega(ws_beto, "agenda_ajena")
        await ws_beto.send_json(estado_pc(sintonia=sintonia("ana", "Rock")))
        recibido = await recibir(ws_beto, "agenda_ajena")
        assert recibido["usuario"] == "ana" and recibido["emisora"] == "Rock" and recibido["agenda"]["version"] == a2
        await ws_beto.send_json(estado_pc(seq=2, sintonia=sintonia("ana", "Rock"), oyentes=1))
        await no_llega(ws_beto, "agenda_ajena")                      # ya la tiene: no se repite
    correr(escenario, con_cadenas)


def test_estado_con_la_agenda_al_dia_no_manda_nada():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        ws_ana = await m.pc_en_linea(tok_ana)
        await ws_ana.send_json(agenda("Rock", "a1"))
        ws_beto = await m.pc_en_linea(tok_beto)
        await pedir(ws_beto, "ana", "Rock")
        await ws_beto.send_json(estado_pc(sintonia=sintonia("ana", "Rock")))
        await no_llega(ws_beto, "agenda_ajena")
    correr(escenario, con_cadenas)


def test_cadena_nueva_cambia_el_catalogo():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        _, _, tok_carla = await m.cuenta("carla")
        await publicar(m, ana, "Rock", "Jazz")
        ws_ana = await m.pc_en_linea(tok_ana, desfase_reloj=0.5)
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock")
        ws_carla = await sintonizada(m, tok_carla, "ana", "Jazz")
        await pedir(ws_beto, "ana", "Rock")
        await pedir(ws_carla, "ana", "Jazz")
        otro = tema("spotify:track:" + "b" * 22)
        await ws_ana.send_json(cadena("v2", emisora("Rock"), emisora("Jazz", temas=[tema(), otro])))
        nueva = await recibir(ws_carla, "emisora")
        assert nueva["ok"] is True and nueva["usuario"] == "ana" and nueva["emisora"] == "Jazz"
        assert nueva["catalogo"]["temas"] == [tema(), otro] and nueva["agenda"] is None
        assert "desfase_dueno" not in nueva and "id" not in nueva
        await no_llega(ws_beto, "emisora", "emisora_quitada")           # el catálogo de Rock no cambió
        await no_llega(ws_ana, "emisora", "emisora_quitada")
    correr(escenario, con_cadenas)


def test_emisora_quitada_a_los_sintonizados():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        _, _, tok_carla = await m.cuenta("carla")
        await publicar(m, ana, "Rock", "Jazz")
        ws_ana = await m.pc_en_linea(tok_ana)
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock")
        ws_carla = await sintonizada(m, tok_carla, "ana", "Jazz")
        await pedir(ws_beto, "ana", "Rock")
        await pedir(ws_carla, "ana", "Jazz")
        await ws_ana.send_json(cadena("v2", emisora("Jazz")))                 # Rock ya no está
        assert await recibir(ws_beto, "emisora_quitada") == {"tipo": "emisora_quitada", "usuario": "ana",
                                                             "emisora": "Rock"}
        await no_llega(ws_carla, "emisora_quitada", "emisora")
        await m.cuentas.borrar(ana.id)                                         # y ahora se borra la cuenta
        m.cadenas.olvidar(ana.id)
        assert await recibir(ws_carla, "emisora_quitada") == {"tipo": "emisora_quitada", "usuario": "ana",
                                                              "emisora": "Jazz"}
        await no_llega(ws_beto, "emisora_quitada")                             # a Beto ya se le había dicho
    correr(escenario, con_cadenas)


def test_emisora_quitada_sin_haberla_pedido_antes():
    """Tras un reinicio del sitio no queda memoria de lo que se le sirvió a cada PC: igual se le avisa."""
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        _, _, tok_carla = await m.cuenta("carla")
        await publicar(m, ana, "Rock", "Jazz")
        ws_ana = await m.pc_en_linea(tok_ana)
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock")              # sin `pedir_emisora`
        ws_carla = await sintonizada(m, tok_carla, "ana", "Jazz")
        await ws_ana.send_json(cadena("v2", emisora("Jazz")))
        assert await recibir(ws_beto, "emisora_quitada") == {"tipo": "emisora_quitada", "usuario": "ana",
                                                             "emisora": "Rock"}
        await no_llega(ws_carla, "emisora_quitada")
        await m.cuentas.borrar(ana.id)
        m.cadenas.olvidar(ana.id, "ana")
        assert (await recibir(ws_carla, "emisora_quitada"))["emisora"] == "Jazz"
    correr(escenario, con_cadenas)


def test_emisora_quitada_al_borrar_la_cuenta_sin_saber_el_usuario():
    async def escenario(m):
        ana, _, _ = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock")
        await m.cuentas.borrar(ana.id)
        m.cadenas.olvidar(ana.id)                                              # como lo llaman los tests viejos
        assert (await recibir(ws_beto, "emisora_quitada"))["usuario"] == "ana"
    correr(escenario, con_cadenas)


def test_presencia_sigue_al_oyente_de_la_web_cuando_se_va():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        ws_beto = await m.pc_en_linea(tok_beto)
        await recibir(ws_beto, "presencia")
        await asyncio.sleep(ENTRE)
        ws_ana = await sintonizada(m, tok_ana, "ana", "Rock", oyentes=0)
        oyente = receptor_de(m, tok_ana).oyentes.agregar(96, ana.id)
        assert (await recibir(ws_beto, "presencia"))["escuchando"][0]["usuario"] == "ana"
        await asyncio.sleep(ENTRE)
        receptor_de(m, tok_ana).oyentes.quitar(oyente)       # la gracia de la calidad dura 5 s: no hay que esperarla
        assert (await recibir(ws_beto, "presencia", timeout=1.5))["escuchando"] == []
        assert not ws_ana.closed
    correr(escenario, con_cadenas, dataclasses.replace(AJUSTES_AJENAS, gracia=5.0))


def test_orden_con_la_cuenta_ya_borrada_no_se_cae():
    async def escenario(m):
        cuenta, _, token = await m.cuenta("ana")
        await m.pc_en_linea(token)
        r = receptor_de(m, token)
        m.cuentas._cuentas.pop(cuenta.id)                    # la cuenta desaparece justo antes de la orden
        assert await r.orden("sintonizar", estacion="Rock") == (503, {"error": "la radio está fuera de línea"})
    correr(escenario, con_cadenas)


def test_sintonia_inexistente_no_reparte_nada():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        _, _, tok_carla = await m.cuenta("carla")
        await publicar(m, ana, "Rock")
        ws_ana = await m.pc_en_linea(tok_ana)
        await recibir(ws_ana, "presencia")                                      # la de la bienvenida
        ws_beto = await sintonizada(m, tok_beto, "nadie", "Rock", oyentes=3)
        ws_carla = await sintonizada(m, tok_carla, "ana", "Fantasma", oyentes=2)
        await ws_ana.send_json(agenda("Rock", "a2"))
        await ws_ana.send_json(cadena("v2", emisora("Rock"), emisora("Jazz")))
        m.cadenas.olvidar(999)
        for ws in (ws_beto, ws_carla):
            await no_llega(ws, "agenda_ajena", "emisora", "emisora_quitada")
        assert escuchando(m.cuentas, m.cadenas, m.receptores) == []
        assert (await juntar(ws_ana, "presencia", 0.3)) == []
    correr(escenario, con_cadenas, AJUSTES_AJENAS)


def test_directorio_y_presencia_tras_la_bienvenida():
    async def escenario(m):
        ana, _, _ = await m.cuenta("ana")
        _, _, token = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        ws = await m.conectar("/casa/control", token)
        await ws.send_json({"tipo": "hola", "protocolo": 6, "calidades": [96]})
        assert (await ws.receive_json(timeout=2))["tipo"] == "bienvenida"
        assert (await ws.receive_json(timeout=2))["tipo"] == "demanda"
        dir_ = await recibir(ws, "directorio")
        esperado = directorio(m.cuentas, m.cadenas)
        assert dir_["cadenas"] == esperado and dir_["version"] == version(esperado)
        assert [c["usuario"] for c in dir_["cadenas"]] == ["ana", "beto"]
        assert dir_["cadenas"][0]["emisoras"] == [{"nombre": "Rock", "icono": None, "tipo": "spotify"}]
        pres = await recibir(ws, "presencia")
        assert pres["escuchando"] == [] and pres["version"] == version([])
    correr(escenario, con_cadenas, AJUSTES_AJENAS)


def test_presencia_y_directorio_cambian_con_lo_que_pasa():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        ws_beto = await m.pc_en_linea(tok_beto)
        await recibir(ws_beto, "presencia")
        ws_ana = await sintonizada(m, tok_ana, "ana", "Rock", oyentes=1)
        pres = await recibir(ws_beto, "presencia")
        assert pres["escuchando"] == [{"usuario": "ana", "nombre": "Ana", "sintonia": sintonia("ana", "Rock")}]
        await asyncio.sleep(ENTRE)
        await ws_ana.send_json(cadena("v2", emisora("Rock"), emisora("Jazz")))
        nuevo = await recibir(ws_beto, "directorio")
        assert [e["nombre"] for e in nuevo["cadenas"][0]["emisoras"]] == ["Rock", "Jazz"]
        await asyncio.sleep(ENTRE)
        await ws_ana.close()                                                    # se va: ya no escucha nadie
        assert (await recibir(ws_beto, "presencia"))["escuchando"] == []
        await asyncio.sleep(ENTRE)
        await m.cuentas.borrar(ana.id)
        m.cadenas.olvidar(ana.id)
        assert [c["usuario"] for c in (await recibir(ws_beto, "directorio"))["cadenas"]] == ["beto"]
    correr(escenario, con_cadenas, AJUSTES_AJENAS)


def test_difusion_a_lo_sumo_una_por_segundo():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock", "Jazz", "Cafe", "Salsa")
        ws_beto = await m.pc_en_linea(tok_beto)
        await recibir(ws_beto, "presencia")                                    # la de la bienvenida
        await asyncio.sleep(ENTRE)
        ws_ana = await sintonizada(m, tok_ana, "ana", "Rock", oyentes=1)
        primera = await recibir(ws_beto, "presencia")
        assert primera["escuchando"][0]["sintonia"]["emisora"] == "Rock"
        for seq, nombre in enumerate(["Jazz", "Cafe", "Salsa"], start=2):    # tres cambios seguidos
            await ws_ana.send_json(estado_pc(seq=seq, sintonia=sintonia("ana", nombre), oyentes=1))
        recibidas = await juntar(ws_beto, "presencia", ENTRE * 3)
        assert len(recibidas) == 1
        assert recibidas[0][1]["escuchando"][0]["sintonia"]["emisora"] == "Salsa"
    correr(escenario, con_cadenas, AJUSTES_AJENAS)


def test_sin_cambios_no_se_repite():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        ws_beto = await m.pc_en_linea(tok_beto)
        await recibir(ws_beto, "presencia")
        ws_ana = await sintonizada(m, tok_ana, "ana", "Rock", oyentes=1)
        await recibir(ws_beto, "presencia")
        await ws_ana.send_json(estado_pc(seq=2, sintonia=sintonia("ana", "Rock"), oyentes=5))   # igual para la presencia
        await ws_ana.send_json(estado_pc(seq=3, sintonia=sintonia("ana", "Rock"), oyentes=1))
        assert await juntar(ws_beto, "presencia", ENTRE * 3) == []
        assert await juntar(ws_beto, "directorio", 0.1) == []
    correr(escenario, con_cadenas, AJUSTES_AJENAS)


def test_orden_sintonizar_lleva_usuario():
    async def escenario(m):
        _, _, token = await m.cuenta("ana")
        ws = await m.pc_en_linea(token)
        r = receptor_de(m, token)
        for campos, usuario in (({"estacion": "Rock"}, "ana"), ({"usuario": "beto", "estacion": "Jazz"}, "beto")):
            tarea = asyncio.create_task(r.orden("sintonizar", **campos))
            orden = await recibir(ws, "sintonizar")
            assert orden["usuario"] == usuario and orden["estacion"] == campos["estacion"]
            await ws.send_json({"tipo": "resultado", "id": orden["id"], "ok": True})
            assert await tarea == (200, {"ok": True})
    correr(escenario, con_cadenas)


@pytest.mark.parametrize("malo", ["x", float("nan"), float("inf"), 86400, -86400.5, True, None, [1], {"a": 1}])
def test_estado_desfase_invalido_se_ignora(malo):
    async def escenario(m):
        ana, _, token = await m.cuenta("ana")
        ws = await m.pc_en_linea(token, estacion="A")
        r = receptor_de(m, token)
        await ws.send_json(estado_pc(seq=2, desfase_reloj=malo, estacion="B"))
        assert await esperar(lambda: (r.estado or {}).get("estacion") == "B")        # el resto del estado sí vale
        assert r.estado.get("desfase_reloj") is None
        await ws.send_json(estado_pc(seq=3, desfase_reloj=-86399.5))
        assert await esperar(lambda: r.estado.get("desfase_reloj") == -86399.5)
    correr(escenario, con_cadenas)


def test_sintonia_con_forma_rara_se_guarda_vacia():
    async def escenario(m):
        _, _, token = await m.cuenta("ana")
        ws = await m.pc_en_linea(token, estacion="A")
        r = receptor_de(m, token)
        await ws.send_json(estado_pc(seq=2, sintonia={"usuario": 1, "emisora": "x" * 101}, estacion="B"))
        assert await esperar(lambda: (r.estado or {}).get("estacion") == "B")
        assert r.estado["sintonia"] is None
    correr(escenario, con_cadenas)


# --- el tráfico hacia las PCs: lo que se cuenta, el tope en bytes y los avisos que sobran ---

def test_el_control_cuenta_lo_que_manda():
    contado = []

    async def escenario(m):
        _, _, token = await m.cuenta("ana")
        ws = await m.conectar("/casa/control", token)
        await ws.send_json({"tipo": "hola", "protocolo": 6, "calidades": [64, 96, 160]})
        crudos = [(await ws.receive(timeout=2)).data for _ in range(4)]      # bienvenida, demanda, directorio, presencia
        esperado = [len(json.dumps(json.loads(c), ensure_ascii=False).encode()) + 6 for c in crudos]
        assert await esperar(lambda: len(contado) >= 4)
        assert contado[:4] == esperado
    correr(escenario, con_cadenas, contar=contado.append)


AJUSTES_BYTES = dataclasses.replace(AJUSTES, max_bytes_emisora_hora=900)


def _largo(mensaje):
    return len(json.dumps(mensaje, ensure_ascii=False).encode())


def test_tope_de_bytes_de_emisora_por_pc():
    ahora = [1000.0]
    TOPE = "demasiados pedidos de emisoras: probá en un rato"

    async def escenario(m):
        ana, _, _ = await m.cuenta("ana")
        _, _, tok_b = await m.cuenta("beto")
        _, _, tok_c = await m.cuenta("carla")
        await publicar(m, ana, "Rock")
        ws_b, ws_c = await m.pc_en_linea(tok_b), await m.pc_en_linea(tok_c)
        primera = await pedir(ws_b, "ana", "Rock", "p1")
        largo = _largo(primera)
        assert 300 < largo < 450                      # con tope 900: tres entran y ya pasó del tope
        for n in (2, 3):
            ahora[0] += 1
            assert (await pedir(ws_b, "ana", "Rock", f"p{n}"))["ok"] is True
        ahora[0] += 1
        assert await pedir(ws_b, "ana", "Rock", "p4") == {"tipo": "emisora", "id": "p4", "ok": False, "error": TOPE}
        assert (await pedir(ws_c, "ana", "Rock", "c1"))["ok"] is True       # otra PC sigue pudiendo
        ahora[0] += 3590                                                     # el primero todavía cuenta
        assert (await pedir(ws_b, "ana", "Rock", "p5"))["error"] == TOPE
        ahora[0] += 20                                                       # ya pasó la hora de los dos primeros
        assert (await pedir(ws_b, "ana", "Rock", "p6"))["ok"] is True
    correr(escenario, con_cadenas, ajustes=AJUSTES_BYTES, reloj=lambda: ahora[0])


def test_no_avisa_agenda_a_la_radio_apagada():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        _, _, tok_carla = await m.cuenta("carla")
        await publicar(m, ana, "Rock", "Jazz")
        ws_ana = await m.pc_en_linea(tok_ana)
        await ws_ana.send_json(agenda("Rock", "a1"))
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock", encendida=False)
        ws_carla = await sintonizada(m, tok_carla, "ana", "Jazz", encendida=False)
        assert (await pedir(ws_beto, "ana", "Rock"))["agenda"]["version"] == m.cadenas.agenda_de(ana.id, "Rock")["version"]
        a2 = await saltar_del_dueno(m, ana)
        otro = tema("spotify:track:" + "b" * 22)
        await ws_ana.send_json(cadena("v2", emisora("Rock", temas=[tema(), otro])))
        assert await esperar(lambda: len(m.cadenas.catalogo_de(ana.id, "Rock")["temas"]) == 2)
        await no_llega(ws_beto, "agenda_ajena", "emisora")                   # apagada: nada
        assert await esperar(lambda: m.cadenas.catalogo_de(ana.id, "Jazz") is None)
        assert (await recibir(ws_carla, "emisora_quitada"))["emisora"] == "Jazz"   # eso sí le llega apagada
        await ws_beto.send_json(estado_pc(seq=2, encendida=True, sintonia=sintonia("ana", "Rock")))
        nueva = await recibir(ws_beto, "emisora")
        assert "id" not in nueva and nueva["ok"] is True and nueva["catalogo"]["temas"] == [tema(), otro]
        assert nueva["agenda"]["version"] == a2                              # la agenda ya viaja en la emisora
        await no_llega(ws_beto, "agenda_ajena")                              # y no se manda otra vez aparte
        await ws_beto.send_json(estado_pc(seq=3, encendida=True, sintonia=sintonia("ana", "Rock"), oyentes=1))
        await no_llega(ws_beto, "agenda_ajena", "emisora")                   # ya está al día: no se repite
    correr(escenario, con_cadenas)


def test_apagada_y_prendida_sin_cambios_no_manda_nada():
    async def escenario(m):
        ana, _, _ = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock", encendida=False)
        await pedir(ws_beto, "ana", "Rock")
        await ws_beto.send_json(estado_pc(seq=2, encendida=True, sintonia=sintonia("ana", "Rock")))
        await no_llega(ws_beto, "agenda_ajena", "emisora")
    correr(escenario, con_cadenas)


def test_otra_pc_de_la_cuenta_con_su_copia_no_recibe_avisos():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, tok_copia = await m.otra_pc(ana, "Copia")
        _, tok_pidio = await m.otra_pc(ana, "Pidió")
        await publicar(m, ana, "Rock")
        ws_ana = await m.pc_en_linea(tok_ana)
        await ws_ana.send_json(agenda("Rock", "a1"))
        ws_copia = await sintonizada(m, tok_copia, "ana", "Rock")            # la toca de su copia local: sin pedirla
        ws_pidio = await sintonizada(m, tok_pidio, "ana", "Rock")
        assert (await pedir(ws_pidio, "ana", "Rock"))["agenda"]["version"] == m.cadenas.agenda_de(ana.id, "Rock")["version"]
        a2 = await saltar_del_dueno(m, ana)
        assert (await recibir(ws_pidio, "agenda_ajena"))["agenda"]["version"] == a2
        otro = tema("spotify:track:" + "b" * 22)
        await ws_ana.send_json(cadena("v2", emisora("Rock", temas=[tema(), otro])))
        assert (await recibir(ws_pidio, "emisora"))["catalogo"]["temas"] == [tema(), otro]
        await no_llega(ws_copia, "agenda_ajena", "emisora")
    correr(escenario, con_cadenas)


def test_aviso_valido():
    from cassette_relay.receptores import aviso_valido
    bueno = {"id": 4, "emisora": "Rock", "texto": "no pudo sonar", "hace": 3}
    assert aviso_valido(bueno) == bueno
    assert aviso_valido({**bueno, "hace": 0.5, "extra": 1}) == {**bueno, "hace": 0.5}
    assert aviso_valido({**bueno, "texto": "t" * 200, "emisora": "e" * 100}) is not None
    for malo in (None, [], "x", 3, {}, {**bueno, "texto": "t" * 201}, {**bueno, "emisora": "e" * 101},
                 {**bueno, "id": -1}, {**bueno, "hace": -0.1}, {**bueno, "id": 2.0}, {**bueno, "id": True},
                 {**bueno, "hace": False}, {**bueno, "hace": float("nan")}, {**bueno, "hace": float("inf")},
                 {**bueno, "texto": ""}, {**bueno, "emisora": None}, {"id": 4, "texto": "x", "hace": 1}):
        assert aviso_valido(malo) is None, malo


# --- la agenda con el sitio como árbitro (operaciones) ---

def operacion(ident, tipo, usuario="ana", emisora_="Rock", **campos):
    return {"tipo": "operacion", "id": ident, "op": tipo, "usuario": usuario, "emisora": emisora_, **campos}


async def operar(ws, ident, tipo, **campos):
    await ws.send_json(operacion(ident, tipo, **campos))
    return await recibir(ws, "operacion_hecha")


async def operar_y_ver(ws, ident, tipo, **campos):
    """La `operacion_hecha` y los demás mensajes que llegaron antes (el reparto de la agenda sale antes de la
    contestación)."""
    await ws.send_json(operacion(ident, tipo, **campos))
    antes = []
    while True:
        mensaje = await ws.receive_json(timeout=2)
        if mensaje.get("tipo") == "operacion_hecha":
            return mensaje, antes
        antes.append(mensaje)


def encolado(**campos):
    return {"tema": tema(), "inicio": time.time() + 300, **campos}


def test_oyente_sintonizado_encola_y_todos_reciben_agenda_ajena():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        _, _, tok_carla = await m.cuenta("carla")
        _, _, tok_dani = await m.cuenta("dani")
        await publicar(m, ana, "Rock", "Jazz")
        await con_agenda(m, ana, "Rock", "Jazz")
        ws_ana = await sintonizada(m, tok_ana, "ana", "Rock")
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock")
        ws_dani = await sintonizada(m, tok_dani, "ana", "Rock")
        ws_carla = await sintonizada(m, tok_carla, "ana", "Jazz")
        hecha, antes = await operar_y_ver(ws_beto, "o1", "pedido_encolado", **encolado())
        guardada = m.cadenas.agenda_de(ana.id, "Rock")
        assert hecha == {"tipo": "operacion_hecha", "id": "o1", "ok": True, "pedido": guardada["pedidos"][0]["id"]}
        # todos los oyentes (el que pidió también) reciben la agenda nueva; el dueño, la suya; otra emisora, nada
        ajena = {"tipo": "agenda_ajena", "usuario": "ana", "emisora": "Rock", "agenda": guardada}
        assert ajena in antes
        assert await recibir(ws_dani, "agenda_ajena") == ajena
        propia = await recibir(ws_ana, "agenda_propia")
        assert propia == {"tipo": "agenda_propia", "emisora": "Rock", "agenda": guardada}
        await no_llega(ws_ana, "agenda_ajena")
        await no_llega(ws_carla, "agenda_ajena", "agenda_propia")
    correr(escenario, con_cadenas)


def test_el_dueno_recibe_agenda_propia():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        await con_agenda(m, ana)
        ws_ana = await m.pc_en_linea(tok_ana, sintonia=sintonia("ana", "Jazz"))    # ni siquiera está en esa emisora
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock")
        await operar(ws_beto, "o1", "pedido_encolado", **encolado())
        propia = await recibir(ws_ana, "agenda_propia")
        assert propia["emisora"] == "Rock" and [p["de"] for p in propia["agenda"]["pedidos"]] == ["beto"]
        # lo que hace el propio dueño también le vuelve (la PC ignora la versión que ya tiene)
        hecha, antes = await operar_y_ver(ws_ana, "o2", "saltar", en=time.time())
        assert hecha == {"tipo": "operacion_hecha", "id": "o2", "ok": True}
        version = m.cadenas.agenda_de(ana.id, "Rock")["version"]
        assert [x["agenda"]["version"] for x in antes if x["tipo"] == "agenda_propia"] == [version]
    correr(escenario, con_cadenas)


def test_agenda_entera_de_la_pc_vuelve_al_dueno_con_los_ids_y_la_version_del_sitio():
    """La migración (el sitio no tenía agenda): se reparte a los oyentes y la PC que la mandó recibe `agenda_propia` con lo que
    el sitio guardó (ids nuevos, la versión de ese contenido), no la suya."""
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        ws_ana = await m.pc_en_linea(tok_ana)
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock")
        await ws_ana.send_json(agenda("Rock", "a1"))
        assert await esperar(lambda: m.cadenas.agenda_de(ana.id, "Rock") is not None)
        guardada = m.cadenas.agenda_de(ana.id, "Rock")
        assert (await recibir(ws_beto, "agenda_ajena"))["agenda"]["version"] == guardada["version"]
        propia = await recibir(ws_ana, "agenda_propia")
        assert propia["emisora"] == "Rock" and propia["agenda"] == guardada and guardada["version"] != "a1"
        assert all(p["id"] for p in propia["agenda"]["pedidos"])
    correr(escenario, con_cadenas)


def test_no_sintonizado_no_opera():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        _, _, tok_carla = await m.cuenta("carla")
        await publicar(m, ana, "Rock", "Jazz")
        await con_agenda(m, ana, "Rock", "Jazz")
        ws_beto = await sintonizada(m, tok_beto, "ana", "Jazz")                   # en otra emisora
        ws_carla = await m.pc_en_linea(tok_carla)                                # en ninguna
        for ws in (ws_beto, ws_carla):
            hecha = await operar(ws, "o1", "pedido_encolado", **encolado())
            assert hecha == {"tipo": "operacion_hecha", "id": "o1", "ok": False, "error": "no_sintonizado"}
        assert m.cadenas.agenda_de(ana.id, "Rock") == {"version": ANY, "corrimiento": 0.0, "pedidos": []}
    correr(escenario, con_cadenas)


def test_peticiones_cerradas_rechaza_al_oyente():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        assert await m.cadenas.publicar(ana.id, cadena("v1", emisora("Rock", peticiones=False)))
        await con_agenda(m, ana)
        ws_ana = await sintonizada(m, tok_ana, "ana", "Rock")
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock")
        hecha = await operar(ws_beto, "o1", "pedido_encolado", **encolado())
        assert hecha == {"tipo": "operacion_hecha", "id": "o1", "ok": False, "error": "cerrada"}
        assert m.cadenas.agenda_de(ana.id, "Rock")["pedidos"] == []
        assert (await operar(ws_ana, "o2", "pedido_encolado", **encolado()))["ok"] is True       # el dueño pide igual
    correr(escenario, con_cadenas)


def test_tope_de_un_pendiente_y_el_dueno_sin_tope():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        await con_agenda(m, ana)
        ws_ana = await sintonizada(m, tok_ana, "ana", "Rock")
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock")
        assert (await operar(ws_beto, "o1", "pedido_encolado", **encolado()))["ok"] is True
        segundo = await operar(ws_beto, "o2", "pedido_encolado", **encolado(inicio=time.time() + 900))
        assert segundo == {"tipo": "operacion_hecha", "id": "o2", "ok": False, "error": "tope"}
        for n in range(3):
            assert (await operar(ws_ana, f"d{n}", "pedido_encolado", **encolado(inicio=time.time() + 400 + n)))["ok"]
        assert len(m.cadenas.agenda_de(ana.id, "Rock")["pedidos"]) == 4
    correr(escenario, con_cadenas)


def test_sacar_y_empezar_un_pedido_por_su_id():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        await con_agenda(m, ana)
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock")
        ws_ana = await sintonizada(m, tok_ana, "ana", "Rock")
        inicio = time.time() + 20
        ident = (await operar(ws_beto, "o1", "pedido_encolado", **encolado(inicio=inicio)))["pedido"]
        hecha = await operar(ws_beto, "o2", "pedido_empezo", id=ident, inicio=inicio + 4)
        assert hecha["ok"] is True
        assert m.cadenas.agenda_de(ana.id, "Rock")["pedidos"][0]["inicio"] == inicio + 4
        lejano = (await operar(ws_ana, "l1", "pedido_encolado", **encolado(inicio=time.time() + 100)))["pedido"]
        assert (await operar(ws_beto, "l2", "pedido_empezo", id=lejano, inicio=time.time()))["error"] == "invalida"
        assert (await operar(ws_ana, "l3", "pedido_sacado", id=lejano))["ok"] is True
        assert (await operar(ws_beto, "o3", "pedido_sacado", id="no-existe"))["error"] == "no_existe"
        assert (await operar(ws_ana, "o4", "pedido_sacado", id=ident))["ok"] is True          # el dueño saca lo de otro
        assert m.cadenas.agenda_de(ana.id, "Rock")["pedidos"] == []
    correr(escenario, con_cadenas)


def test_saltar_de_un_oyente_no_vale_el_del_dueno_si():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        await con_agenda(m, ana)
        ws_ana = await sintonizada(m, tok_ana, "ana", "Rock")
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock")
        antes = m.cadenas.agenda_de(ana.id, "Rock")["version"]
        assert (await operar(ws_beto, "o1", "saltar", en=time.time())) == {
            "tipo": "operacion_hecha", "id": "o1", "ok": False, "error": "invalida"}
        assert m.cadenas.agenda_de(ana.id, "Rock")["version"] == antes
        assert (await operar(ws_ana, "o2", "saltar", en=time.time()))["ok"] is True
        assert m.cadenas.agenda_de(ana.id, "Rock")["version"] != antes
    correr(escenario, con_cadenas)


def test_de_lo_pone_el_sitio():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        await con_agenda(m, ana)
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock")
        hecha = await operar(ws_beto, "o1", "pedido_encolado", de="otro", **encolado())
        assert hecha["ok"] is True
        assert [p["de"] for p in m.cadenas.agenda_de(ana.id, "Rock")["pedidos"]] == ["beto"]
    correr(escenario, con_cadenas)


def test_operacion_mal_formada_o_de_algo_que_no_existe():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        await con_agenda(m, ana)
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock")
        mala = await operar(ws_beto, "o1", "pedido_encolado", tema=tema(uri="no"), inicio=1)
        assert mala == {"tipo": "operacion_hecha", "id": "o1", "ok": False, "error": "invalida"}
        assert (await operar(ws_beto, "o2", "borrar_todo"))["error"] == "invalida"
        assert (await operar(ws_beto, "o3", "saltar", usuario="nadie", en=1))["error"] == "no_existe"
        assert (await operar(ws_beto, "o4", "saltar", usuario="beto", en=1))["error"] == "no_existe"   # la suya no tiene
        # sin id de operación no hay a quién contestarle: se ignora y la conexión sigue
        await ws_beto.send_json({"tipo": "operacion", "op": "saltar", "usuario": "ana", "emisora": "Rock", "en": 1})
        await no_llega(ws_beto, "operacion_hecha")
        assert not ws_beto.closed
        assert m.cadenas.agenda_de(ana.id, "Rock")["pedidos"] == []
    correr(escenario, con_cadenas)


def test_operaciones_de_mas_dan_muchas():
    ahora = [1000.0]

    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        await publicar(m, ana, "Rock")
        await con_agenda(m, ana)
        ws = await sintonizada(m, tok_ana, "ana", "Rock")
        for n in range(30):
            assert (await operar(ws, f"o{n}", "saltar", en=time.time()))["ok"] is True
        de_mas = await operar(ws, "o30", "saltar", en=time.time())
        assert de_mas == {"tipo": "operacion_hecha", "id": "o30", "ok": False, "error": "muchas"}
        ahora[0] += 59
        assert (await operar(ws, "o31", "saltar", en=time.time()))["error"] == "muchas"
        ahora[0] += 2
        assert (await operar(ws, "o32", "saltar", en=time.time()))["ok"] is True       # pasó el minuto
    correr(escenario, con_cadenas, reloj=lambda: ahora[0])


def test_las_operaciones_invalidas_tambien_cuentan_para_el_tope():
    ahora = [1000.0]

    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        await publicar(m, ana, "Rock")
        await con_agenda(m, ana)
        ws = await sintonizada(m, tok_ana, "ana", "Rock")
        for n in range(30):
            assert (await operar(ws, f"o{n}", "borrar_todo"))["error"] == "invalida"
        de_mas = await operar(ws, "o30", "saltar", en=time.time())            # una buena, pero ya van 30 en el minuto
        assert de_mas == {"tipo": "operacion_hecha", "id": "o30", "ok": False, "error": "muchas"}
        assert (await operar(ws, "o31", "borrar_todo"))["error"] == "muchas"
        ahora[0] += 59.9
        assert (await operar(ws, "o32", "saltar", en=time.time()))["error"] == "muchas"
        ahora[0] += 0.1                                      # a los 60 s de la primera vuelven a valer (ventana deslizante)
        assert (await operar(ws, "o33", "saltar", en=time.time()))["ok"] is True
    correr(escenario, con_cadenas, reloj=lambda: ahora[0])


def test_oyente_de_otra_emisora_de_otro_dueno_no_opera_en_esta():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        carla, _, tok_carla = await m.cuenta("carla")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        await publicar(m, carla, "Rock")
        await con_agenda(m, ana)
        ws_beto = await sintonizada(m, tok_beto, "carla", "Rock")            # la Rock de Carla, no la de Ana
        hecha = await operar(ws_beto, "o1", "pedido_encolado", **encolado())
        assert hecha == {"tipo": "operacion_hecha", "id": "o1", "ok": False, "error": "no_sintonizado"}
        assert m.cadenas.agenda_de(ana.id, "Rock")["pedidos"] == []
    correr(escenario, con_cadenas)


def test_operar_antes_de_que_la_pc_duena_publique_la_agenda_da_sin_agenda():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        ws_ana = await sintonizada(m, tok_ana, "ana", "Rock")
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock")
        for ws, ident, tipo, campos in ((ws_beto, "o1", "pedido_encolado", encolado()),
                                        (ws_ana, "o2", "saltar", {"en": time.time()})):
            hecha = await operar(ws, ident, tipo, **campos)
            assert hecha == {"tipo": "operacion_hecha", "id": ident, "ok": False, "error": "sin_agenda"}
        assert m.cadenas.agenda_de(ana.id, "Rock") is None
        await ws_ana.send_json(agenda("Rock", "a1", pedidos=[]))               # la PC dueña la publica al conectar
        assert (await recibir(ws_beto, "agenda_ajena"))["agenda"]["version"] == m.cadenas.agenda_de(ana.id, "Rock")["version"]
        assert (await operar(ws_beto, "o3", "pedido_encolado", **encolado()))["ok"] is True
    correr(escenario, con_cadenas)


def test_el_tope_de_operaciones_es_por_receptor():
    async def escenario(m):
        ana, _, tok_ana = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        await publicar(m, ana, "Rock")
        await con_agenda(m, ana)
        ws_ana = await sintonizada(m, tok_ana, "ana", "Rock")
        ws_beto = await sintonizada(m, tok_beto, "ana", "Rock")
        for n in range(31):
            await operar(ws_beto, f"b{n}", "pedido_sacado", id="x")
        assert (await operar(ws_beto, "b31", "pedido_sacado", id="x"))["error"] == "muchas"
        assert (await operar(ws_ana, "a0", "saltar", en=time.time()))["ok"] is True
    correr(escenario, con_cadenas)


def test_protocolo_3_se_rechaza(caplog):
    caplog.set_level(logging.ERROR, logger="cassette_relay")

    async def escenario(m):
        _, _, token = await m.cuenta()
        ws = await m.conectar("/casa/control", token)
        await ws.send_json({"tipo": "hola", "protocolo": 3, "calidades": [96]})
        assert await se_cierra(ws)
        assert not any(r.en_linea for r in m.receptores.de_cuenta(1))
    correr(escenario)
    assert "otro protocolo" in caplog.text


def test_el_catalogo_que_se_sirve_dice_si_acepta_peticiones():
    async def escenario(m):
        ana, _, _ = await m.cuenta("ana")
        _, _, tok_beto = await m.cuenta("beto")
        assert await m.cadenas.publicar(ana.id, cadena("v1", emisora("Rock", peticiones=False), emisora("Jazz")))
        ws = await m.pc_en_linea(tok_beto)
        assert (await pedir(ws, "ana", "Rock"))["catalogo"]["peticiones"] is False
        assert (await pedir(ws, "ana", "Jazz", "p2"))["catalogo"]["peticiones"] is True
    correr(escenario, con_cadenas)


# --- invitaciones: vigentes al conectar, cortes y oyentes por invitación ---

class InvitacionesFalsas:
    def __init__(self):
        self.por_pc: dict[int, list[int]] = {}

    def vigentes_de_pc(self, pc_id):
        return [Invitacion(i, 1, pc_id, "x", False, 0.0, None, None) for i in self.por_pc.get(pc_id, [])]


def test_bienvenida_trae_las_vigentes_de_esa_pc():
    falsas = InvitacionesFalsas()

    async def escenario(m):
        cuenta, pc, token = await m.cuenta("ana")
        otra, token2 = await m.otra_pc(cuenta)
        falsas.por_pc = {pc.id: [3, 5], otra.id: [9]}
        ws = await m.conectar("/casa/control", token)
        await ws.send_json({"tipo": "hola", "protocolo": 6, "calidades": [64]})
        assert (await ws.receive_json(timeout=2))["tipo"] == "bienvenida"
        assert await ws.receive_json(timeout=2) == {"tipo": "invitaciones_vigentes", "ids": [3, 5]}    # justo después
        await recibir(ws, "demanda")
        ws2 = await m.conectar("/casa/control", token2)
        await ws2.send_json({"tipo": "hola", "protocolo": 6, "calidades": [64]})
        assert (await recibir(ws2, "invitaciones_vigentes"))["ids"] == [9]
        falsas.por_pc = {}
        ws3 = await m.conectar("/casa/control", token)
        await ws3.send_json({"tipo": "hola", "protocolo": 6, "calidades": [64]})
        assert (await recibir(ws3, "invitaciones_vigentes"))["ids"] == []        # la lista vacía también se manda
    correr(escenario, invitaciones=falsas)


def test_cortar_manda_cortar_invitacion():
    async def escenario(m):
        cuenta, pc, token = await m.cuenta("ana")
        otra, token2 = await m.otra_pc(cuenta)
        ws = await m.pc_en_linea(token)
        ws2 = await m.pc_en_linea(token2)
        inv = Invitacion(7, pc.cuenta_id, pc.id, "x", True, 0.0, None, None)
        m.receptores.cortar_invitacion(inv)
        assert await recibir(ws, "cortar_invitacion") == {"tipo": "cortar_invitacion", "id": 7}
        with pytest.raises(AssertionError):
            await recibir(ws2, "cortar_invitacion", timeout=0.2)         # solo la PC de la invitación
        await ws.close()
        receptor = next(r for r in m.receptores.de_cuenta(pc.cuenta_id) if r.pc.id == pc.id)
        assert await esperar(lambda: not receptor.en_linea)
        m.receptores.cortar_invitacion(inv)                              # con la PC fuera de línea no pasa nada
        m.receptores.cortar_invitacion(dataclasses.replace(inv, pc_id=9999))
    correr(escenario)


@pytest.mark.parametrize("crudo, esperado", [
    ({"3": 2}, {3: 2}), ({"3": 2, "12": 0, "40": 10}, {3: 2, 12: 0, 40: 10}), ({}, {}),
    ({"x": 1}, {}), ({"3": 99}, {}), ({"3": -1}, {}), ({"3": True}, {}), ({"3": 1.5}, {}), ({"-3": 1}, {}),
    ({"3 ": 1}, {}), ({"١": 1}, {}), ({"3": "2"}, {}), ({"9" * 30: 1}, {}),
    ({str(i): 1 for i in range(11)}, {}), ({str(i): 1 for i in range(10)}, {i: 1 for i in range(10)}),
    ([1, 2], {}), ("3", {}), (None, {}),
])
def test_estado_invitados_se_valida(crudo, esperado):
    async def escenario(m):
        _, pc, token = await m.cuenta("ana")
        ws = await m.pc_en_linea(token, invitados=crudo)
        receptor = m.receptores.de_cuenta(pc.cuenta_id)[0]
        assert await esperar(lambda: receptor.estado is not None)
        assert receptor.invitados == esperado
    correr(escenario)


def test_sin_estado_no_hay_invitados():
    async def escenario(m):
        _, pc, token = await m.cuenta("ana")
        await m.pc_en_linea(token)
        assert m.receptores.de_cuenta(pc.cuenta_id)[0].invitados == {}
    correr(escenario)
