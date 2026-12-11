import asyncio
import dataclasses

import pytest

from cassette_relay.almacen import AlmacenMemoria
from cassette_relay.config import Ajustes
from cassette_relay.cuentas import DURACION_SESION, Cuentas, ErrorCuenta, usuario_valido

CODIGO = "codigo-del-grupo"


class Mundo:
    """Un almacén en memoria, un reloj falso y un `Cuentas`, todo en un mismo loop."""

    def __init__(self):
        self.ahora = 1_000_000.0
        self.almacen = AlmacenMemoria()
        self.ajustes = Ajustes(codigo_grupo=CODIGO, clave_admin="admin-larga")
        self.cuentas = self.nuevas()

    def nuevas(self):
        return Cuentas(self.almacen, self.ajustes, reloj=lambda: self.ahora)

    async def registrar(self, usuario="ana", nombre="Ana", nombre_pc="Notebook", codigo=CODIGO):
        return await self.cuentas.registrar(codigo, usuario, nombre, nombre_pc)


def correr(escenario):
    async def principal():
        m = Mundo()
        await m.cuentas.cargar()
        return await escenario(m)
    return asyncio.run(principal())


async def _falla(corrutina, status):
    with pytest.raises(ErrorCuenta) as e:
        await corrutina
    assert e.value.status == status
    return e.value


def test_registro_con_codigo():
    async def escenario(m):
        cuenta, pc, token = await m.registrar("ana", "  Ana  ", " Notebook ")
        assert cuenta.usuario == "ana" and cuenta.nombre == "Ana"
        assert pc.cuenta_id == cuenta.id and pc.nombre == "Notebook" and pc.publica is True
        assert m.cuentas.cuenta(cuenta.id) == cuenta and m.cuentas.por_usuario("ana") == cuenta
        assert m.cuentas.pc_de_token(token) == pc and m.cuentas.pcs_de(cuenta.id) == [pc]
        assert m.cuentas.pc_de_token(token + "x") is None
        assert m.cuentas.pc_de_token("") is None and m.cuentas.pc_de_token(None) is None
        assert m.cuentas.pc_de_token("\ud800") is None            # surrogate suelto: sin error
        assert len(token) >= 43
    correr(escenario)


def test_codigo_incorrecto_cuenta_fallos_y_bloquea():
    async def escenario(m):
        for i in range(5):
            e = await _falla(m.registrar("ana", "Ana", "PC", codigo="mal"), 401)
            assert e.texto == "código del grupo incorrecto"
        await _falla(m.registrar("ana", "Ana", "PC"), 429)           # bloqueado aunque el código sea el bueno
        assert m.cuentas.por_usuario("ana") is None
        m.ahora += 60
        cuenta, _, _ = await m.registrar("ana", "Ana", "PC")
        assert cuenta.usuario == "ana"
    correr(escenario)


def test_codigo_con_basura_no_rompe():
    async def escenario(m):
        await _falla(m.registrar("\ud800", "Ana", "PC", codigo="\ud800"), 401)
        await _falla(m.registrar("ana", "Ana", "PC", codigo=None), 401)
    correr(escenario)


def test_usuarios_reservados_e_invalidos():
    async def escenario(m):
        for malo in ("Api", "api", "ab", "-juan", "juan-", "juan perez", "sw.js", "juan\n", "ñandú", "a" * 33, "",
                     "admin", "manifest.webmanifest", "favicon.ico"):
            assert not usuario_valido(malo), malo
            await _falla(m.registrar(malo, "Juan", "PC"), 400)
        await _falla(m.registrar(None, "Juan", "PC"), 400)
        for bueno in ("abc", "juan-perez", "a1b", "a" * 32, "123"):
            assert usuario_valido(bueno), bueno
        assert await m.almacen.cuentas() == []
        assert not m.cuentas.intentos.bloqueado()
    correr(escenario)


def test_nombres_invalidos():
    async def escenario(m):
        for nombre, nombre_pc in (("", "PC"), ("   ", "PC"), ("x" * 61, "PC"), ("Ana", ""), ("Ana", " "),
                                  ("Ana", "x" * 61), (None, "PC"), ("Ana", 5)):
            await _falla(m.registrar("ana", nombre, nombre_pc), 400)
        assert await m.almacen.cuentas() == []
        await m.registrar("ana", "x" * 60, "y" * 60)
    correr(escenario)


def test_usuario_tomado():
    async def escenario(m):
        await m.registrar("ana", "Ana", "PC")
        await _falla(m.registrar("ana", "Otra", "PC2"), 409)
        assert len(await m.almacen.cuentas()) == 1 and len(await m.almacen.pcs()) == 1
    correr(escenario)


def test_token_de_pc_se_guarda_solo_como_huella():
    async def escenario(m):
        _, pc, token = await m.registrar()
        [(_, huella)] = await m.almacen.pcs()
        assert huella != token and token not in huella and len(huella) == 64
        assert token not in repr(m.almacen.__dict__)
    correr(escenario)


def test_asociar_pc_con_link():
    async def escenario(m):
        cuenta, pc1, _ = await m.registrar()
        link = await m.cuentas.link("pc", cuenta.id)
        c2, pc2, token2 = await m.cuentas.asociar(link, " Escritorio ")
        assert c2 == cuenta and pc2.publica is False and pc2.nombre == "Escritorio" and pc2.id != pc1.id
        assert m.cuentas.pc_de_token(token2) == pc2
        assert {p.id for p in m.cuentas.pcs_de(cuenta.id)} == {pc1.id, pc2.id}
        assert link not in repr(m.almacen.__dict__)               # el link tampoco se guarda en claro
    correr(escenario)


def test_link_es_de_un_solo_uso():
    async def escenario(m):
        cuenta, _, _ = await m.registrar()
        link = await m.cuentas.link("pc", cuenta.id)
        await m.cuentas.asociar(link, "PC2")
        e = await _falla(m.cuentas.asociar(link, "PC3"), 401)
        assert e.texto == "el link no vale o ya venció"
        web = await m.cuentas.link("web", cuenta.id)
        assert await m.cuentas.entrar(web) == cuenta
        assert await m.cuentas.entrar(web) is None
    correr(escenario)


def test_link_vence_a_los_10_minutos():
    async def escenario(m):
        cuenta, _, _ = await m.registrar()
        link = await m.cuentas.link("pc", cuenta.id)
        m.ahora += 600
        await _falla(m.cuentas.asociar(link, "PC2"), 401)
        web = await m.cuentas.link("web", cuenta.id)
        m.ahora += 599
        assert await m.cuentas.entrar(web) == cuenta
    correr(escenario)


def test_link_web_no_sirve_para_asociar():
    async def escenario(m):
        cuenta, _, _ = await m.registrar()
        web = await m.cuentas.link("web", cuenta.id)
        await _falla(m.cuentas.asociar(web, "PC2"), 401)
        pc = await m.cuentas.link("pc", cuenta.id)
        assert await m.cuentas.entrar(pc) is None
        assert len(m.cuentas.pcs_de(cuenta.id)) == 1
    correr(escenario)


def test_link_de_cuenta_inexistente():
    async def escenario(m):
        await _falla(m.cuentas.link("web", 999), 404)
    correr(escenario)


def test_links_malos_cuentan_fallos_y_bloquean_incluso_a_los_buenos():
    async def escenario(m):
        cuenta, _, _ = await m.registrar()
        bueno = await m.cuentas.link("web", cuenta.id)
        for _ in range(4):
            assert await m.cuentas.entrar("malo") is None
        await _falla(m.cuentas.asociar("\ud800", "PC2"), 401)
        assert m.cuentas.intentos.bloqueado()
        assert await m.cuentas.entrar(bueno) is None
        await _falla(m.cuentas.asociar(bueno, "PC2"), 429)
        m.ahora += 60
        assert await m.cuentas.entrar(bueno) == cuenta            # el bloqueo no lo gastó
    correr(escenario)


def test_nombre_de_pc_invalido_no_gasta_el_link():
    async def escenario(m):
        cuenta, _, _ = await m.registrar()
        link = await m.cuentas.link("pc", cuenta.id)
        await _falla(m.cuentas.asociar(link, " "), 400)
        assert not m.cuentas.intentos.bloqueado()
        await m.cuentas.asociar(link, "PC2")
    correr(escenario)


def test_sesion_valida_180_dias():
    async def escenario(m):
        cuenta, _, _ = await m.registrar()
        valor = m.cuentas.sesion(cuenta)
        partes = valor.split(".")
        assert partes[0] == str(cuenta.id) and int(partes[2]) - int(partes[1]) == DURACION_SESION == 180 * 24 * 3600
        assert m.cuentas.cuenta_de_sesion(valor) == cuenta
        m.ahora += DURACION_SESION - 1
        assert m.cuentas.cuenta_de_sesion(valor) == cuenta
        m.ahora += 1
        assert m.cuentas.cuenta_de_sesion(valor) is None
    correr(escenario)


def test_sesion_falsificada_o_vencida():
    async def escenario(m):
        ana, _, _ = await m.registrar("ana", "Ana", "PC")
        beto, _, _ = await m.registrar("beto", "Beto", "PC")
        valor = m.cuentas.sesion(ana)
        i, e, v, f = valor.split(".")
        malas = [
            None, "", "x", "a.b.c.d", valor + "0", valor[:-1], valor.upper(), valor + ".x",
            f"{beto.id}.{e}.{v}.{f}",                       # firma de otra cuenta
            f"{i}.{e}.{int(v) + 1}.{f}",                    # vencimiento estirado
            f"{i}.{int(e) - 1}.{v}.{f}",
            f"0{i}.{e}.{v}.{f}",                            # ceros de más
            f"{i}.{e}.{v}.",
            f"{i}.{e}.{'9' * 40}.{f}",
            f"{i}.{e}.{v}.\ud800",
            f"٣.{e}.{v}.{f}",                               # dígitos no ASCII
        ]
        for mala in malas:
            assert m.cuentas.cuenta_de_sesion(mala) is None, mala
        otra = Mundo()                                      # otra llave: la cookie de acá no vale allá
        await otra.cuentas.cargar()
        await otra.registrar("ana", "Ana", "PC")
        assert otra.cuentas.cuenta_de_sesion(valor) is None
    correr(escenario)


def test_cerrar_sesiones_invalida_las_anteriores():
    async def escenario(m):
        cuenta, _, _ = await m.registrar()
        otra, _, _ = await m.registrar("beto", "Beto", "PC")
        vieja = m.cuentas.sesion(cuenta)
        de_otra = m.cuentas.sesion(otra)
        m.ahora += 5
        mismo_segundo = m.cuentas.sesion(cuenta)
        await m.cuentas.cerrar_sesiones(cuenta.id)
        assert m.cuentas.cuenta_de_sesion(vieja) is None
        assert m.cuentas.cuenta_de_sesion(mismo_segundo) is None        # emitida en el segundo del cierre
        assert m.cuentas.cuenta_de_sesion(de_otra) == otra
        nueva = m.cuentas.sesion(m.cuentas.cuenta(cuenta.id))
        assert m.cuentas.cuenta_de_sesion(nueva) is not None            # vale aunque sea el mismo segundo
        assert m.cuentas.cuenta_de_sesion(m.cuentas.sesion(cuenta)) is not None    # incluso con la `Cuenta` vieja
        m.ahora += 2
        assert m.cuentas.cuenta_de_sesion(m.cuentas.sesion(cuenta)) is not None
        assert m.cuentas.cuenta_de_sesion(vieja) is None
        assert [c.sesiones_desde for c in await m.almacen.cuentas() if c.id == cuenta.id] == [1_000_006]
    correr(escenario)


def test_cerrar_sesiones_lento_no_revive_una_cuenta_borrada_mientras_tanto():
    async def escenario(m):
        cuenta, _, token = await m.registrar()
        guardar, seguir = m.almacen.cerrar_sesiones, asyncio.Event()

        async def lento(*args):
            await seguir.wait()
            await guardar(*args)
        m.almacen.cerrar_sesiones = lento
        cerrando = asyncio.create_task(m.cuentas.cerrar_sesiones(cuenta.id))
        await asyncio.sleep(0)
        await m.cuentas.borrar(cuenta.id)
        seguir.set()
        await cerrando
        assert m.cuentas.cuenta(cuenta.id) is None and m.cuentas.todas() == []
        assert m.cuentas.cuenta_de_sesion(m.cuentas.sesion(cuenta)) is None
    correr(escenario)


def test_borrar_cuenta_avisa_sus_pcs():
    async def escenario(m):
        cuenta, pc1, tok1 = await m.registrar()
        link = await m.cuentas.link("pc", cuenta.id)
        _, pc2, tok2 = await m.cuentas.asociar(link, "PC2")
        otra, pc3, tok3 = await m.registrar("beto", "Beto", "PC")
        sesion, de_otra = m.cuentas.sesion(cuenta), m.cuentas.sesion(otra)
        web = await m.cuentas.link("web", cuenta.id)
        avisos = []
        m.cuentas.escuchar_bajas(lambda ids: avisos.append(ids))
        m.cuentas.escuchar_bajas(lambda ids: 1 / 0)               # un oyente roto no impide el resto
        m.cuentas.escuchar_bajas(lambda ids: avisos.append(ids))
        await m.cuentas.borrar(cuenta.id)
        assert avisos == [{pc1.id, pc2.id}, {pc1.id, pc2.id}]
        assert m.cuentas.pc_de_token(tok1) is None and m.cuentas.pc_de_token(tok2) is None
        assert m.cuentas.cuenta_de_sesion(sesion) is None
        assert m.cuentas.cuenta(cuenta.id) is None and m.cuentas.por_usuario("ana") is None
        assert m.cuentas.pcs_de(cuenta.id) == []
        assert await m.cuentas.entrar(web) is None
        assert m.cuentas.pc_de_token(tok3) == pc3 and m.cuentas.cuenta_de_sesion(de_otra) == otra
        assert [c.id for c in await m.almacen.cuentas()] == [otra.id]
        await m.registrar("ana", "Ana", "PC")                      # el usuario queda libre
        avisos.clear()
        await m.cuentas.borrar(cuenta.id)                          # ya no existe: sin avisos
        assert avisos == []
    correr(escenario)


def test_borrar_pc_avisa_solo_esa_pc():
    async def escenario(m):
        cuenta, pc1, tok1 = await m.registrar()
        link = await m.cuentas.link("pc", cuenta.id)
        _, pc2, tok2 = await m.cuentas.asociar(link, "PC2")
        avisos = []
        m.cuentas.escuchar_bajas(avisos.append)
        await m.cuentas.borrar_pc(pc2.id)
        assert avisos == [{pc2.id}]
        assert m.cuentas.pc_de_token(tok2) is None and m.cuentas.pc_de_token(tok1) == pc1
        assert m.cuentas.pcs_de(cuenta.id) == [pc1]
        await m.cuentas.borrar_pc(pc2.id)
        assert avisos == [{pc2.id}]
        assert [p.id for p, _ in await m.almacen.pcs()] == [pc1.id]
    correr(escenario)


def test_cerrar_sesion_anula_solo_esa_cookie():
    async def escenario(m):
        cuenta, _, _ = await m.registrar()
        otra, _, _ = await m.registrar("beto", "Beto", "PC")
        celular = m.cuentas.sesion(cuenta)
        de_beto = m.cuentas.sesion(otra)
        m.ahora += 5
        notebook = m.cuentas.sesion(cuenta)                    # otro segundo: otro cuerpo, otra firma
        assert await m.cuentas.cerrar_sesion(celular) is True
        assert m.cuentas.cuenta_de_sesion(celular) is None
        assert m.cuentas.cuenta_de_sesion(notebook) == cuenta
        assert m.cuentas.cuenta_de_sesion(de_beto) == otra
        assert await m.cuentas.cerrar_sesion(celular) is False  # ya no vale: no hay nada que cerrar
    correr(escenario)


def test_cerrar_sesion_sobrevive_a_recargar():
    async def escenario(m):
        cuenta, _, _ = await m.registrar()
        celular = m.cuentas.sesion(cuenta)
        m.ahora += 5
        notebook = m.cuentas.sesion(cuenta)
        await m.cuentas.cerrar_sesion(celular)
        nuevas = m.nuevas()
        await nuevas.cargar()
        assert nuevas.cuenta_de_sesion(celular) is None
        assert nuevas.cuenta_de_sesion(notebook) == cuenta
    correr(escenario)


def test_cerrar_sesion_con_cookie_invalida_no_hace_nada():
    async def escenario(m):
        cuenta, _, _ = await m.registrar()
        valor = m.cuentas.sesion(cuenta)
        i, e, v, f = valor.split(".")
        for mala in (None, "", "x", f"{i}.{e}.{v}.{'0' * 64}", f"{i}.{e}.{int(v) + 1}.{f}"):
            assert await m.cuentas.cerrar_sesion(mala) is False, mala
        assert await m.almacen.sesiones_cerradas(m.ahora) == {}
        assert m.cuentas.cuenta_de_sesion(valor) == cuenta
        m.ahora += DURACION_SESION
        assert await m.cuentas.cerrar_sesion(valor) is False    # vencida: tampoco se anota
        assert await m.almacen.sesiones_cerradas(m.ahora) == {}
    correr(escenario)


def test_cerrar_sesion_misma_cuenta_en_el_mismo_segundo_comparte_cuerpo():
    """Dos cookies de la misma cuenta emitidas en el mismo segundo son idénticas: salir de una anula la otra (el lado seguro)."""
    async def escenario(m):
        cuenta, _, _ = await m.registrar()
        una, otra = m.cuentas.sesion(cuenta), m.cuentas.sesion(cuenta)
        assert una == otra
        await m.cuentas.cerrar_sesion(una)
        assert m.cuentas.cuenta_de_sesion(otra) is None
    correr(escenario)


def test_cerrar_sesion_limpia_las_vencidas_del_almacen():
    async def escenario(m):
        cuenta, _, _ = await m.registrar()
        vieja = m.cuentas.sesion(cuenta)
        await m.cuentas.cerrar_sesion(vieja)
        assert len(await m.almacen.sesiones_cerradas(m.ahora)) == 1
        m.ahora += DURACION_SESION + 10                         # la vieja venció
        nueva = m.cuentas.sesion(cuenta)
        await m.cuentas.cerrar_sesion(nueva)
        assert list(m.almacen._sesiones_cerradas.values()) == [int(m.ahora) + DURACION_SESION]    # la vencida ya no está
        nuevas = m.nuevas()
        await nuevas.cargar()
        assert nuevas.cuenta_de_sesion(nueva) is None
    correr(escenario)


def test_cerrar_sesion_si_el_almacen_falla_igual_queda_anulada_en_memoria(caplog):
    async def escenario(m):
        cuenta, _, _ = await m.registrar()
        valor = m.cuentas.sesion(cuenta)

        async def falla(*args):
            raise OSError("se cayó la base")
        m.almacen.cerrar_sesion = falla
        assert await m.cuentas.cerrar_sesion(valor) is True     # no se le devuelve el error a quien sale
        assert m.cuentas.cuenta_de_sesion(valor) is None
    correr(escenario)
    assert "se cayó la base" in caplog.text


def test_cargar_desde_el_almacen():
    async def escenario(m):
        cuenta, pc, token = await m.registrar()
        await m.cuentas.cerrar_sesiones(cuenta.id)
        m.ahora += 3
        valor = m.cuentas.sesion(m.cuentas.cuenta(cuenta.id))
        nuevas = m.nuevas()
        await nuevas.cargar()
        assert nuevas.pc_de_token(token) == pc and nuevas.pc_de_token("otro") is None
        assert nuevas.por_usuario("ana") == dataclasses.replace(cuenta, sesiones_desde=1_000_001)
        assert nuevas.cuenta_de_sesion(valor).id == cuenta.id
        assert nuevas.pcs_de(cuenta.id) == [pc]
        assert nuevas.cuenta_de_sesion(m.cuentas.sesion(cuenta)) is not None
    correr(escenario)


class AlmacenLento(AlmacenMemoria):
    """Como Postgres con pool: el INSERT de la PC ya está hecho pero la respuesta llega después."""

    def __init__(self):
        super().__init__()
        self.insertada = asyncio.Event()
        self.seguir = asyncio.Event()

    async def agregar_pc(self, *args):
        pc = await super().agregar_pc(*args)
        self.insertada.set()
        await self.seguir.wait()
        return pc


def test_borrar_mientras_se_asocia_una_pc_no_deja_viva_su_token():
    async def escenario(m):
        m.almacen = AlmacenLento()
        m.cuentas = m.nuevas()
        await m.cuentas.cargar()
        m.almacen.seguir.set()                                     # el registro no se demora
        cuenta, pc1, _ = await m.registrar()
        m.almacen.seguir.clear()
        m.almacen.insertada.clear()                                # la del registro ya pasó
        link = await m.cuentas.link("pc", cuenta.id)
        avisos = []
        m.cuentas.escuchar_bajas(avisos.append)
        asociando = asyncio.create_task(m.cuentas.asociar(link, "PC2"))
        await m.almacen.insertada.wait()
        await m.cuentas.borrar(cuenta.id)                          # el DELETE entra entre el INSERT y su respuesta
        m.almacen.seguir.set()
        with pytest.raises(ErrorCuenta) as e:
            await asociando
        assert e.value.status == 401 and e.value.texto == "la cuenta ya no existe"
        assert m.cuentas.cuenta(cuenta.id) is None and m.cuentas.por_usuario("ana") is None
        assert m.cuentas._pcs == {} and m.cuentas._por_huella == {} and m.cuentas._huellas == {}
        assert await m.almacen.pcs() == [] and await m.almacen.cuentas() == []
        assert avisos == [{pc1.id}]
    correr(escenario)


def test_si_el_almacen_falla_al_borrar_la_memoria_sigue_igual():
    async def escenario(m):
        cuenta, pc, token = await m.registrar()
        sesion = m.cuentas.sesion(cuenta)
        avisos = []
        m.cuentas.escuchar_bajas(avisos.append)

        async def roto(cuenta_id):
            raise RuntimeError("base caída")
        m.almacen.borrar_cuenta = roto
        with pytest.raises(RuntimeError):
            await m.cuentas.borrar(cuenta.id)
        assert avisos == []
        assert m.cuentas.pc_de_token(token) == pc and m.cuentas.cuenta_de_sesion(sesion) == cuenta
        assert m.cuentas.por_usuario("ana") == cuenta and m.cuentas.pcs_de(cuenta.id) == [pc]
    correr(escenario)


def test_asociar_con_una_pc_que_publica_no_publica():
    async def escenario(m):
        _, pc1, _ = await m.registrar()
        _, pc2, _ = await m.cuentas.asociar(await m.cuentas.link("pc", pc1.cuenta_id), "PC2")
        assert pc1.publica is True and pc2.publica is False
    correr(escenario)


def test_asociar_sin_ninguna_que_publique_recupera_la_publicacion():
    """Se perdió o se desasoció la PC que publicaba: la que se asocia después toma su lugar, así la cadena no queda
    congelada."""
    async def escenario(m):
        cuenta, pc1, _ = await m.registrar()
        await m.cuentas.borrar_pc(pc1.id)                          # era la única: no queda nadie que publique
        _, nueva, _ = await m.cuentas.asociar(await m.cuentas.link("pc", cuenta.id), "Nueva")
        assert nueva.publica is True
        _, otra, _ = await m.cuentas.asociar(await m.cuentas.link("pc", cuenta.id), "Otra")
        assert otra.publica is False
    correr(escenario)


async def _tres_pcs(m):
    """Una cuenta con la PC que publica y dos receptores (creados en ese orden)."""
    cuenta, pc1, _ = await m.registrar()
    _, pc2, _ = await m.cuentas.asociar(await m.cuentas.link("pc", cuenta.id), "PC2")
    _, pc3, _ = await m.cuentas.asociar(await m.cuentas.link("pc", cuenta.id), "PC3")
    return cuenta, pc1, pc2, pc3


def test_desasociar_la_que_publica_pasa_la_publicacion_a_la_ultima_que_se_conecto():
    async def escenario(m):
        cuenta, pc1, pc2, pc3 = await _tres_pcs(m)
        m.cuentas.consultar_conexiones(lambda pc_id: {pc2.id: 50.0, pc3.id: 10.0}.get(pc_id))
        avisos = []
        m.cuentas.escuchar_publica(avisos.append)
        await m.cuentas.borrar_pc(pc1.id)
        ahora = dataclasses.replace(pc2, publica=True)
        assert avisos == [ahora]
        assert m.cuentas.pcs_de(cuenta.id) == [ahora, pc3]
        assert sorted((p.id, p.publica) for p, _ in await m.almacen.pcs()) == [(pc2.id, True), (pc3.id, False)]
        nuevas = m.nuevas()                                        # y queda guardado
        await nuevas.cargar()
        assert nuevas.pcs_de(cuenta.id) == [ahora, pc3]
    correr(escenario)


def test_sin_saber_las_conexiones_publica_la_ultima_que_se_creo():
    async def escenario(m):
        cuenta, pc1, pc2, pc3 = await _tres_pcs(m)
        m.cuentas.consultar_conexiones(lambda pc_id: 99.0 if pc_id == pc2.id else None)
        await m.cuentas.borrar_pc(pc2.id)                          # un receptor: no cambia nada
        assert [p.publica for p in m.cuentas.pcs_de(cuenta.id)] == [True, False]
        m.cuentas.consultar_conexiones(lambda pc_id: None)
        await m.cuentas.borrar_pc(pc1.id)
        assert m.cuentas.pcs_de(cuenta.id) == [dataclasses.replace(pc3, publica=True)]
    correr(escenario)


def test_si_no_se_puede_guardar_la_que_publica_queda_sin_publicar_y_la_proxima_asociada_publica(caplog):
    async def escenario(m):
        cuenta, pc1, pc2, _ = await _tres_pcs(m)

        async def roto(pc_id, publica):
            raise RuntimeError("base caída")
        m.almacen.poner_publica = roto
        avisos = []
        m.cuentas.escuchar_publica(avisos.append)
        await m.cuentas.borrar_pc(pc1.id)                          # la PC se desasoció igual
        assert avisos == [] and not any(p.publica for p in m.cuentas.pcs_de(cuenta.id))
        assert "base caída" in caplog.text
        _, nueva, _ = await m.cuentas.asociar(await m.cuentas.link("pc", cuenta.id), "Nueva")
        assert nueva.publica is True
    correr(escenario)


def test_dos_bajas_a_la_vez_dejan_a_la_que_queda_publicando():
    """Se borra la que publica y, mientras se guarda, también la elegida para heredar: publica la que queda."""
    async def escenario(m):
        cuenta, pc1, pc2, pc3 = await _tres_pcs(m)
        borrar = m.almacen.borrar_pc

        async def borrar_lento(pc_id):
            await asyncio.sleep(0.01)
            await borrar(pc_id)
        m.almacen.borrar_pc = borrar_lento
        await asyncio.gather(m.cuentas.borrar_pc(pc1.id), m.cuentas.borrar_pc(pc3.id))
        assert m.cuentas.pcs_de(cuenta.id) == [dataclasses.replace(pc2, publica=True)]
        assert [(p.id, p.publica) for p, _ in await m.almacen.pcs()] == [(pc2.id, True)]
    correr(escenario)


def test_dos_asociaciones_a_la_vez_publica_una_sola():
    async def escenario(m):
        cuenta, pc1, _ = await m.registrar()
        await m.cuentas.borrar_pc(pc1.id)
        links = [await m.cuentas.link("pc", cuenta.id) for _ in range(2)]
        guardar = m.almacen.agregar_pc

        async def guardar_lento(*args):      # como una base de verdad: guardar la PC deja correr a la otra
            await asyncio.sleep(0.01)
            return await guardar(*args)
        m.almacen.agregar_pc = guardar_lento
        resultados = await asyncio.gather(*(m.cuentas.asociar(link, f"PC{i}") for i, link in enumerate(links)))
        assert sorted(pc.publica for _, pc, _ in resultados) == [False, True]
    correr(escenario)
