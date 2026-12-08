"""La lógica de invitaciones del sitio: secreto, cookie, topes, vencimiento y cortes (con un reloj falso)."""
import asyncio
import time

import pytest

from cassette_relay.almacen import AlmacenMemoria, SinCuentaNiPc
from cassette_relay.app import CUENTAS
from cassette_relay.config import Ajustes
from cassette_relay.cuentas import Cuentas, ErrorCuenta
from cassette_relay.invitaciones import (CREADAS_POR_HORA, DURACIONES, INVITACIONES, MAX_NOMBRE, MAX_VIGENTES,
                                         Invitaciones, solo_relevo)

CODIGO = "codigo-del-grupo"


class Mundo:
    def __init__(self):
        self.ahora = 1_000_000.0
        self.almacen = AlmacenMemoria()
        self.cuentas = Cuentas(self.almacen, Ajustes(codigo_grupo=CODIGO, clave_admin="admin-larga"),
                               reloj=lambda: self.ahora)
        self.invitaciones = self.nueva()
        self.cortadas = []
        self.invitaciones.escuchar_cortes(self.cortadas.append)

    def nueva(self):
        return Invitaciones(self.almacen, self.cuentas, reloj=lambda: self.ahora)

    async def cuenta(self, usuario="ana"):
        cuenta, pc, _ = await self.cuentas.registrar(CODIGO, usuario, usuario.title(), "PC")
        return cuenta, pc


def correr(escenario):
    async def principal():
        m = Mundo()
        await m.cuentas.cargar()
        await m.invitaciones.cargar()
        return await escenario(m)
    return asyncio.run(principal())


async def _falla(corrutina, status):
    with pytest.raises(ErrorCuenta) as e:
        await corrutina
    assert e.value.status == status


def test_las_constantes_son_las_del_diseno():
    assert DURACIONES == {"30m": 1800, "3h": 10800, "6h": 21600, "12h": 43200, "sin_limite": None}
    assert (MAX_VIGENTES, CREADAS_POR_HORA, MAX_NOMBRE) == (10, 20, 40)


def test_crear_devuelve_un_secreto_que_lleva_a_la_invitacion():
    async def escenario(m):
        ana, pc = await m.cuenta()
        inv, secreto = await m.invitaciones.crear(ana.id, pc.id, "  Asado  ", True, "3h")
        assert len(secreto) >= 32
        assert m.invitaciones.de_secreto(secreto) == inv
        assert (inv.nombre, inv.control, inv.pc_id, inv.cuenta_id) == ("Asado", True, pc.id, ana.id)
        assert inv.creada == m.ahora and inv.vence == m.ahora + 10800 and inv.cortada is None
        libre, otro = await m.invitaciones.crear(ana.id, pc.id, "Lucía", False, "sin_limite")
        assert libre.vence is None and otro != secreto
        assert m.invitaciones.vigente(inv.id) == inv
        # el almacén guarda solo la huella: el secreto no está en ningún lado
        [(guardada, huella), _] = await m.almacen.invitaciones(m.ahora)
        assert guardada == inv and secreto not in huella and len(huella) == 64
    correr(escenario)


def test_crear_rechaza_duracion_nombre_y_pc_ajena():
    async def escenario(m):
        ana, pc_ana = await m.cuenta("ana")
        _, pc_beto = await m.cuenta("beto")
        await _falla(m.invitaciones.crear(ana.id, pc_ana.id, "x", False, "1h"), 400)
        await _falla(m.invitaciones.crear(ana.id, pc_ana.id, "x", False, ["3h"]), 400)
        await _falla(m.invitaciones.crear(ana.id, pc_ana.id, "", False, "3h"), 400)
        await _falla(m.invitaciones.crear(ana.id, pc_ana.id, "   ", False, "3h"), 400)
        await _falla(m.invitaciones.crear(ana.id, pc_ana.id, None, False, "3h"), 400)
        await _falla(m.invitaciones.crear(ana.id, pc_ana.id, "x" * 41, False, "3h"), 400)
        await _falla(m.invitaciones.crear(ana.id, pc_beto.id, "x", False, "3h"), 404)
        await _falla(m.invitaciones.crear(ana.id, 9999, "x", False, "3h"), 404)
        await m.invitaciones.crear(ana.id, pc_ana.id, "x" * 40, False, "3h")          # justo en el límite
    correr(escenario)


def test_tope_de_vigentes_y_por_hora():
    async def escenario(m):
        ana, pc = await m.cuenta()
        creadas = [await m.invitaciones.crear(ana.id, pc.id, f"i{n}", False, "sin_limite") for n in range(10)]
        await _falla(m.invitaciones.crear(ana.id, pc.id, "una más", False, "sin_limite"), 409)
        assert await m.invitaciones.cortar(ana.id, creadas[0][0].id)
        await m.invitaciones.crear(ana.id, pc.id, "otra", False, "sin_limite")        # cortar una deja crear otra
        # el tope por hora: 11 creadas hasta acá; con cortes de por medio se llega a las 20
        for n in range(9):
            [primera, *_] = m.invitaciones.vigentes_de_cuenta(ana.id)[::-1]
            await m.invitaciones.cortar(ana.id, primera.id)
            await m.invitaciones.crear(ana.id, pc.id, f"j{n}", False, "sin_limite")
        vigente = m.invitaciones.vigentes_de_cuenta(ana.id)[-1]
        await m.invitaciones.cortar(ana.id, vigente.id)
        await _falla(m.invitaciones.crear(ana.id, pc.id, "la 21", False, "sin_limite"), 429)
        m.ahora += 3600                                                         # pasada la hora, vuelve a poder
        await m.invitaciones.crear(ana.id, pc.id, "la 21", False, "sin_limite")
    correr(escenario)


def test_el_tope_de_vigentes_es_por_cuenta():
    async def escenario(m):
        ana, pc_ana = await m.cuenta("ana")
        beto, pc_beto = await m.cuenta("beto")
        for n in range(10):
            await m.invitaciones.crear(ana.id, pc_ana.id, f"i{n}", False, "sin_limite")
        await m.invitaciones.crear(beto.id, pc_beto.id, "de beto", False, "sin_limite")
    correr(escenario)


def test_crear_a_la_vez_no_pasa_del_tope():
    async def escenario(m):
        ana, pc = await m.cuenta()
        resultados = await asyncio.gather(
            *(m.invitaciones.crear(ana.id, pc.id, f"i{n}", False, "sin_limite") for n in range(12)),
            return_exceptions=True)
        assert sum(isinstance(r, tuple) for r in resultados) == 10
        assert all(isinstance(r, ErrorCuenta) and r.status == 409 for r in resultados if not isinstance(r, tuple))
        assert len(m.invitaciones.vigentes_de_cuenta(ana.id)) == 10
    correr(escenario)


def test_secreto_que_no_sirve_cuenta_como_fallo():
    async def escenario(m):
        ana, pc = await m.cuenta()
        _, bueno = await m.invitaciones.crear(ana.id, pc.id, "x", False, "3h")
        assert m.invitaciones.de_secreto(bueno) is not None            # uno bueno no suma fallos
        for malo in ("inventado", "", None, "\ud800"):                  # el surrogate suelto no da un error
            assert not m.cuentas.intentos.bloqueado()
            assert m.invitaciones.de_secreto(malo) is None
        assert not m.cuentas.intentos.bloqueado()                      # 4 fallos
        assert m.invitaciones.de_secreto("otro") is None               # el quinto bloquea
        assert m.cuentas.intentos.bloqueado()
    correr(escenario)


def test_con_el_limite_activo_el_secreto_bueno_tampoco_sirve():
    async def escenario(m):
        ana, pc = await m.cuenta()
        _, bueno = await m.invitaciones.crear(ana.id, pc.id, "x", False, "3h")
        for _ in range(5):
            m.cuentas.intentos.fallo()
        assert m.cuentas.intentos.bloqueado()
        assert m.invitaciones.de_secreto(bueno) is None
        m.ahora += 61                                                 # se levanta el bloqueo
        assert m.invitaciones.de_secreto(bueno) is not None
    correr(escenario)


def test_vence_y_avisa_una_vez():
    async def escenario(m):
        ana, pc = await m.cuenta()
        inv, secreto = await m.invitaciones.crear(ana.id, pc.id, "x", False, "30m")
        fija, secreto_fija = await m.invitaciones.crear(ana.id, pc.id, "fija", False, "sin_limite")
        cookie = m.invitaciones.cookie(inv)
        m.ahora += 1799
        m.invitaciones.revisar_vencidas()
        assert m.cortadas == [] and m.invitaciones.de_cookie(cookie) == inv
        m.ahora += 1
        assert m.invitaciones.de_cookie(cookie) is None          # vale al instante, antes de que corra la revisión
        m.invitaciones.revisar_vencidas()
        m.invitaciones.revisar_vencidas()
        assert m.cortadas == [inv]
        m.cuentas.intentos._fallos.clear()
        assert m.invitaciones.de_secreto(secreto) is None and m.invitaciones.vigente(inv.id) is None
        assert m.invitaciones.vigentes_de_cuenta(ana.id) == [fija]
        assert m.invitaciones.de_secreto(secreto_fija) == fija
    correr(escenario)


def test_cortar_solo_la_propia():
    async def escenario(m):
        ana, pc = await m.cuenta("ana")
        beto, _ = await m.cuenta("beto")
        inv, secreto = await m.invitaciones.crear(ana.id, pc.id, "x", True, "3h")
        cookie = m.invitaciones.cookie(inv)
        assert await m.invitaciones.cortar(beto.id, inv.id) is False
        assert m.invitaciones.vigente(inv.id) == inv and m.cortadas == []
        assert await m.invitaciones.cortar(ana.id, inv.id) is True
        assert m.cortadas == [inv]
        assert m.invitaciones.de_cookie(cookie) is None and m.invitaciones.de_secreto(secreto) is None
        assert await m.invitaciones.cortar(ana.id, inv.id) is False     # ya cortada
        assert await m.invitaciones.cortar(ana.id, 9999) is False
        assert m.cortadas == [inv]
        [(guardada, _)] = await m.almacen.invitaciones(m.ahora)
        assert guardada.cortada == m.ahora
    correr(escenario)


def test_cortar_a_la_vez_avisa_una_vez():
    async def escenario(m):
        ana, pc = await m.cuenta()
        inv, _ = await m.invitaciones.crear(ana.id, pc.id, "x", True, "3h")
        resultados = await asyncio.gather(m.invitaciones.cortar(ana.id, inv.id), m.invitaciones.cortar(ana.id, inv.id))
        assert sorted(resultados) == [False, True] and m.cortadas == [inv]
    correr(escenario)


def test_si_no_se_puede_guardar_el_corte_la_invitacion_sigue():
    async def escenario(m):
        ana, pc = await m.cuenta()
        inv, _ = await m.invitaciones.crear(ana.id, pc.id, "x", True, "3h")

        async def falla(*_):
            raise OSError("base caída")
        m.almacen.cortar_invitacion = falla
        with pytest.raises(OSError):
            await m.invitaciones.cortar(ana.id, inv.id)
        assert m.invitaciones.vigente(inv.id) == inv and m.cortadas == []       # coincide con lo guardado
    correr(escenario)


def test_cookie_con_firma_rota_no_vale():
    async def escenario(m):
        ana, pc = await m.cuenta()
        inv, _ = await m.invitaciones.crear(ana.id, pc.id, "x", False, "3h")
        otra, _ = await m.invitaciones.crear(ana.id, pc.id, "y", False, "3h")
        cookie = m.invitaciones.cookie(inv)
        ident, firma = cookie.split(".")
        assert ident == str(inv.id) and m.invitaciones.de_cookie(cookie) == inv
        cambiada = firma[:-1] + ("0" if firma[-1] != "0" else "1")
        assert m.invitaciones.de_cookie(f"{ident}.{cambiada}") is None
        assert m.invitaciones.de_cookie(f"{otra.id}.{firma}") is None          # la firma de otra
        for rara in (None, "", "x", "1", f"{ident}.", f".{firma}", f"0{ident}.{firma}", f"{ident}.{firma}.x",
                     f"+{ident}.{firma}", f"{ident}.\ud800", "٣." + firma):
            assert m.invitaciones.de_cookie(rara) is None, rara
    correr(escenario)


def test_baja_de_la_pc_corta_sus_invitaciones():
    async def escenario(m):
        ana, pc = await m.cuenta()
        _, trabajo, _ = await m.cuentas.asociar(await m.cuentas.link("pc", ana.id), "Trabajo")
        de_casa, secreto = await m.invitaciones.crear(ana.id, pc.id, "casa", False, "3h")
        de_trabajo, _ = await m.invitaciones.crear(ana.id, trabajo.id, "trabajo", False, "3h")
        await m.cuentas.borrar_pc(pc.id)                  # el aviso de baja de `Cuentas`
        assert m.cortadas == [de_casa]
        assert m.invitaciones.vigente(de_casa.id) is None and m.invitaciones.de_secreto(secreto) is None
        assert m.invitaciones.vigentes_de_pc(trabajo.id) == [de_trabajo]
        assert m.invitaciones.vigentes_de_pc(pc.id) == []
    correr(escenario)


def test_baja_de_la_cuenta_corta_todas_sus_invitaciones():
    async def escenario(m):
        ana, pc = await m.cuenta("ana")
        beto, pc_beto = await m.cuenta("beto")
        a, _ = await m.invitaciones.crear(ana.id, pc.id, "a", False, "3h")
        b, _ = await m.invitaciones.crear(beto.id, pc_beto.id, "b", False, "3h")
        await m.cuentas.borrar(ana.id)
        assert m.cortadas == [a] and m.invitaciones.vigente(a.id) is None and m.invitaciones.vigente(b.id) == b
        assert [i for i, _ in await m.almacen.invitaciones(m.ahora)] == [b]       # el almacén las borró en cascada
    correr(escenario)


def test_con_la_cuenta_ya_sacada_de_memoria_no_vale_ni_antes_del_aviso():
    async def escenario(m):
        ana, pc = await m.cuenta()
        inv, secreto = await m.invitaciones.crear(ana.id, pc.id, "a", False, "3h")
        m.cuentas._cuentas.pop(ana.id)             # `Cuentas.borrar` la saca antes de esperar al almacén
        assert m.invitaciones.vigente(inv.id) is None and m.invitaciones.de_secreto(secreto) is None
    correr(escenario)


def test_vigentes_de_cuenta_las_mas_nuevas_primero():
    async def escenario(m):
        ana, pc = await m.cuenta()
        a, _ = await m.invitaciones.crear(ana.id, pc.id, "a", False, "3h")
        b, _ = await m.invitaciones.crear(ana.id, pc.id, "b", False, "3h")
        assert m.invitaciones.vigentes_de_cuenta(ana.id) == [b, a]
        assert m.invitaciones.vigentes_de_cuenta(9999) == []
    correr(escenario)


def test_un_oyente_que_falla_no_frena_a_los_demas():
    async def escenario(m):
        ana, pc = await m.cuenta()
        recibidas = []

        def roto(inv):
            raise RuntimeError("rota")
        m.invitaciones.escuchar_cortes(roto)
        m.invitaciones.escuchar_cortes(recibidas.append)
        inv, _ = await m.invitaciones.crear(ana.id, pc.id, "a", False, "3h")
        await m.invitaciones.cortar(ana.id, inv.id)
        assert recibidas == [inv]
    correr(escenario)


def test_cargar_recupera_las_vigentes():
    async def escenario(m):
        ana, pc = await m.cuenta()
        inv, secreto = await m.invitaciones.crear(ana.id, pc.id, "x", True, "3h")
        cortada, _ = await m.invitaciones.crear(ana.id, pc.id, "cortada", True, "3h")
        vencida, _ = await m.invitaciones.crear(ana.id, pc.id, "vencida", True, "30m")
        await m.invitaciones.cortar(ana.id, cortada.id)
        m.ahora += 1801
        otra = m.nueva()
        await otra.cargar()
        assert otra.de_secreto(secreto) == inv
        assert otra.vigentes_de_cuenta(ana.id) == [inv]
        assert otra.vigente(vencida.id) is None and otra.vigente(cortada.id) is None
        assert otra.de_cookie(m.invitaciones.cookie(inv)) == inv
    correr(escenario)


def test_el_sitio_revisa_las_vencidas_solo_y_se_anota_en_las_bajas(monkeypatch):
    """`crear_app` arma `Invitaciones`, la carga y la revisa cada tanto sin ningún pedido de por medio."""
    from ayudas_relay import AJUSTES_RAPIDOS, RelayEnHilo, registrar
    monkeypatch.setattr("cassette_relay.app.REVISAR_INVITACIONES_CADA", 0.05)
    relay = RelayEnHilo(**AJUSTES_RAPIDOS)
    try:
        token = registrar(relay, "ana")
        invitaciones = relay.app[INVITACIONES]
        pc = relay.en_loop(lambda: relay.app[CUENTAS].pc_de_token(token))
        cortadas = []
        relay.en_loop(lambda: invitaciones.escuchar_cortes(cortadas.append))
        inv, _ = relay.en_loop(lambda: invitaciones.crear(pc.cuenta_id, pc.id, "x", False, "30m"))
        assert relay.en_loop(lambda: invitaciones.vigente(inv.id)) == inv
        relay.en_loop(lambda: setattr(invitaciones, "_reloj", lambda: time.time() + 3600))     # pasa una hora
        for _ in range(100):
            if cortadas:
                break
            time.sleep(0.02)
        assert cortadas == [inv]
    finally:
        relay.cerrar()


# --- arreglos de la revisión del grupo 1 ---

def test_crear_con_la_pc_desasociada_mientras_se_guarda_da_404_y_no_deja_nada():
    async def escenario(m):
        ana, pc = await m.cuenta()
        await m.cuentas.asociar(await m.cuentas.link("pc", ana.id), "segunda")      # la cuenta sigue con otra PC
        guardar = m.almacen.guardar_invitacion

        async def guardando(*args):
            invitacion = await guardar(*args)
            await m.cuentas.borrar_pc(pc.id)           # la desasocian con la invitación ya guardada
            return invitacion
        m.almacen.guardar_invitacion = guardando
        await _falla(m.invitaciones.crear(ana.id, pc.id, "x", False, "3h"), 404)
        assert m.invitaciones.vigentes_de_cuenta(ana.id) == []
        assert m.invitaciones.vigentes_de_pc(pc.id) == []
        assert await m.almacen.invitaciones(m.ahora) == []
    correr(escenario)


def test_crear_con_el_almacen_sin_la_pc_da_404():
    async def escenario(m):
        ana, pc = await m.cuenta()

        async def sin_pc(*args):
            raise SinCuentaNiPc()
        m.almacen.guardar_invitacion = sin_pc
        await _falla(m.invitaciones.crear(ana.id, pc.id, "x", False, "3h"), 404)
        assert m.invitaciones.vigentes_de_cuenta(ana.id) == []
    correr(escenario)


def test_cortar_cancelado_no_revive_y_el_almacen_termina_de_cortar():
    async def escenario(m):
        ana, pc = await m.cuenta()
        inv, secreto = await m.invitaciones.crear(ana.id, pc.id, "x", True, "3h")
        cortar = m.almacen.cortar_invitacion
        suelta = asyncio.Event()

        async def lento(*args):
            await suelta.wait()
            await cortar(*args)
        m.almacen.cortar_invitacion = lento
        tarea = asyncio.ensure_future(m.invitaciones.cortar(ana.id, inv.id))
        await asyncio.sleep(0.01)
        tarea.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarea
        assert m.invitaciones.de_secreto(secreto) is None and m.invitaciones.vigente(inv.id) is None
        assert m.cortadas == [inv]                       # la PC y el TURN se enteran igual
        suelta.set()
        await asyncio.sleep(0.01)
        [(guardada, _)] = await m.almacen.invitaciones(m.ahora)
        assert guardada.cortada == m.ahora               # el almacén lo terminó (la escritura está protegida)
    correr(escenario)


def test_cortar_que_falla_revive_solo_si_la_pc_sigue():
    async def escenario(m):
        ana, pc = await m.cuenta()
        inv, secreto = await m.invitaciones.crear(ana.id, pc.id, "x", True, "3h")

        async def falla(*args):
            raise ConnectionError("la base no contesta")
        m.almacen.cortar_invitacion = falla
        with pytest.raises(ConnectionError):
            await m.invitaciones.cortar(ana.id, inv.id)
        assert m.invitaciones.de_secreto(secreto) == inv       # sigue vigente en el almacén y en memoria
        assert m.cortadas == []

        async def falla_y_desasocia(*args):
            await m.cuentas.borrar_pc(pc.id)
            raise ConnectionError("la base no contesta")
        m.almacen.cortar_invitacion = falla_y_desasocia
        with pytest.raises(ConnectionError):
            await m.invitaciones.cortar(ana.id, inv.id)
        assert m.invitaciones.vigente(inv.id) is None          # su PC ya no es de la cuenta: no se revive
    correr(escenario)


# --- solo candidatos de relevo ---

def _sdp(*lineas):
    return "v=0\r\no=- 1 2 IN IP4 0.0.0.0\r\ns=-\r\nt=0 0\r\n" + "".join(l + "\r\n" for l in lineas)


HOST = "a=candidate:1 1 UDP 2130706431 192.168.1.20 50000 typ host"
SRFLX = "a=candidate:2 1 UDP 1694498815 203.0.113.7 50001 typ srflx raddr 192.168.1.20 rport 50000"
RELAY = "a=candidate:3 1 UDP 16777215 198.51.100.4 60000 typ relay raddr 0.0.0.0 rport 0"


def test_solo_relevo():
    entrada = _sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", "c=IN IP4 0.0.0.0", "a=sendonly", HOST, SRFLX, RELAY,
                   "a=end-of-candidates")
    esperada = _sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", "c=IN IP4 0.0.0.0", "a=sendonly", RELAY, "a=end-of-candidates")
    assert solo_relevo(entrada) == esperada
    assert solo_relevo(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", HOST, SRFLX)) is None
    assert solo_relevo(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", "a=sendonly")) is None


def test_solo_relevo_no_se_deja_enganar_por_el_texto():
    """Un candidato no es de relevo porque diga `typ relay` en cualquier lado: solo vale el tipo declarado."""
    engano = "a=candidate:1 1 UDP 2130706431 192.168.1.20 50000 typ host raddr typ relay"
    roto = "a=candidate:1 1 UDP 2130706431"
    otro = "a=candidate:1 1 UDP 1 198.51.100.4 6000 typ relayed"
    assert solo_relevo(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", engano, roto, otro)) is None
    assert solo_relevo(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", engano, RELAY)).count("a=candidate:") == 1
    assert "192.168.1.20" not in solo_relevo(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", engano, RELAY))


def test_solo_relevo_borra_las_direcciones_de_la_pc():
    """El `raddr` de un candidato de relevo y el `c=` son la dirección propia de la PC: no salen."""
    relay = "a=candidate:3 1 UDP 16777215 198.51.100.4 60000 typ relay raddr 192.168.1.20 rport 50000"
    salida = solo_relevo(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", "c=IN IP4 192.168.1.20", "a=rtcp:9 IN IP4 192.168.1.20",
                              relay))
    assert "192.168.1.20" not in salida and "50000" not in salida
    assert "c=IN IP4 0.0.0.0" in salida and "typ relay raddr 0.0.0.0 rport 0" in salida
    assert "198.51.100.4 60000 typ relay" in salida


def test_solo_relevo_una_sola_marca_de_fin_por_seccion():
    entrada = _sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", RELAY, "a=end-of-candidates", "a=end-of-candidates")
    assert solo_relevo(entrada).count("a=end-of-candidates") == 1


def test_solo_relevo_pone_el_puerto_del_m_en_9():
    """aiortc pone en el `m=` el puerto del primer candidato local (que puede ser de la PC): no sale."""
    salida = solo_relevo(_sdp("m=audio 54321 UDP/TLS/RTP/SAVPF 111", "c=IN IP4 0.0.0.0", RELAY))
    assert "m=audio 9 UDP/TLS/RTP/SAVPF 111" in salida and "54321" not in salida


def test_solo_relevo_no_deja_pasar_una_direccion_que_no_entiende():
    """Una línea de dirección con otra forma no se puede borrar con seguridad: el SDP entero se descarta."""
    for rara in ("c=IN  IP4 192.168.1.20", "c=IN IP4 192.168.1.20 ", "c=192.168.1.20", "o=- 1 2 IN IP4", "a=rtcp:9 IN IP4"):
        assert solo_relevo(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", rara, RELAY)) is None, rara
    assert solo_relevo(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", "a=rtcp:9", RELAY)) is not None      # sin dirección: bien


def test_solo_relevo_borra_el_raddr_donde_este():
    relay = "a=candidate:3 1 UDP 16777215 198.51.100.4 60000 typ relay tcptype passive raddr 192.168.1.20 rport 50000 generation 0"
    salida = solo_relevo(_sdp("m=audio 9 UDP/TLS/RTP/SAVPF 111", relay))
    assert "192.168.1.20" not in salida and "50000" not in salida and "raddr 0.0.0.0 rport 0 generation 0" in salida


def test_solo_relevo_con_una_pc_de_verdad_no_deja_su_ip():
    """El SDP que arma aiortc con un candidato `host` primero (el `c=` y el puerto del `m=` son de ese candidato)."""
    sdp = ("v=0\r\no=- 3 3 IN IP4 0.0.0.0\r\ns=-\r\nt=0 0\r\na=group:BUNDLE 0\r\n"
           "m=audio 51423 UDP/TLS/RTP/SAVPF 111\r\nc=IN IP4 192.168.1.20\r\na=sendonly\r\na=mid:0\r\n"
           "a=rtcp:9 IN IP4 0.0.0.0\r\na=ice-ufrag:abcd\r\na=ice-pwd:xxxxxxxxxxxxxxxxxxxxxxxx\r\n"
           "a=candidate:1 1 UDP 2130706431 192.168.1.20 51423 typ host\r\n"
           "a=candidate:2 1 UDP 1694498815 203.0.113.7 51424 typ srflx raddr 192.168.1.20 rport 51423\r\n"
           "a=candidate:3 1 UDP 16777215 198.51.100.4 60000 typ relay raddr 203.0.113.7 rport 51424\r\n"
           "a=end-of-candidates\r\n")
    salida = solo_relevo(sdp)
    for propio in ("192.168.1.20", "203.0.113.7", "51423", "51424"):
        assert propio not in salida, propio
