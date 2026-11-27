import asyncio
import logging
import time
import urllib.parse

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from cassette_relay.almacen import AlmacenMemoria
from cassette_relay.config import Ajustes
from cassette_relay.cuentas import Cuentas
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

    def __init__(self, fabrica_cadenas=None, ajustes=AJUSTES):
        self.almacen = AlmacenMemoria()
        self.cuentas = Cuentas(self.almacen, ajustes)
        self.cadenas = fabrica_cadenas(self.almacen, self.cuentas) if fabrica_cadenas else CadenasFalsas()
        self.receptores = Receptores(ajustes, self.cuentas, self.cadenas)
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
        await ws.send_json({"tipo": "hola", "protocolo": 2, "calidades": [64, 96, 160]})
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


def correr(escenario, fabrica_cadenas=None, ajustes=AJUSTES):
    async def principal():
        m = Mundo(fabrica_cadenas, ajustes)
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
        await ws.send_json({"tipo": "hola", "protocolo": 2, "calidades": [64, 96]})
        recibido = await ws.receive_json(timeout=2)
        assert recibido["tipo"] == "bienvenida"
        assert recibido["usuario"] == "ana" and recibido["publica"] is True
        assert recibido["cadena"] == "v7" and recibido["agendas"] == {}
        assert antes <= recibido["hora"] <= time.time()
        assert await ws.receive_json(timeout=2) == {"tipo": "demanda", "calidades": []}
    correr(escenario)


def test_bienvenida_sin_cadena_y_pc_no_publica():
    async def escenario(m):
        cuenta, _, _ = await m.cuenta()
        _, token = await m.otra_pc(cuenta)
        ws = await m.conectar("/casa/control", token)
        await ws.send_json({"tipo": "hola", "protocolo": 2, "calidades": [96]})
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
        await ws2.send_json({"tipo": "hola", "protocolo": 2, "calidades": [160]})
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
        await ws2.send_json({"tipo": "hola", "protocolo": 2, "calidades": [96]})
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
