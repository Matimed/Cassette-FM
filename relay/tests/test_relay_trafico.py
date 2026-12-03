import asyncio
import calendar
import http.client
import json
import logging

from ayudas_relay import TRAFICO, casa, entrar, pc_en_linea, registrar
from cassette_relay.almacen import AlmacenMemoria
from cassette_relay.config import Ajustes
from cassette_relay.trafico import CABECERAS, Trafico

LIMITE = 1000


def _ajustes():
    return Ajustes(codigo_grupo="x" * 8, clave_admin="y" * 8, limite_trafico=LIMITE)


def _t(año, mes, dia=15):
    return float(calendar.timegm((año, mes, dia, 12, 0, 0)))


class AlmacenContado(AlmacenMemoria):
    """Cuenta los llamados y puede fallar a pedido (`fallas_sumar`, `fallas_leer`)."""

    def __init__(self):
        super().__init__()
        self.sumas: list[tuple[str, int]] = []
        self.fallas_sumar = 0
        self.fallas_leer = 0
        self.en_curso = 0
        self.max_en_curso = 0
        self.pausa = 0.0

    async def sumar_trafico(self, mes, bytes_):
        self.en_curso += 1
        self.max_en_curso = max(self.max_en_curso, self.en_curso)
        try:
            await asyncio.sleep(self.pausa)
            if self.fallas_sumar:
                self.fallas_sumar -= 1
                raise ConnectionError("postgres://usuario:secreta@host/base")
            self.sumas.append((mes, bytes_))
            return await super().sumar_trafico(mes, bytes_)
        finally:
            self.en_curso -= 1

    async def trafico(self, mes):
        if self.fallas_leer:
            self.fallas_leer -= 1
            raise ConnectionError("postgres://usuario:secreta@host/base")
        return await super().trafico(mes)


def _armar(ahora=None, **kw):
    ahora = ahora if ahora is not None else [_t(2026, 11)]
    almacen = AlmacenContado()
    return Trafico(almacen, _ajustes(), reloj=lambda: ahora[0], **kw), almacen, ahora


def test_suma_y_guarda_por_lotes():
    async def principal():
        t, almacen, _ = _armar(guardar_cada_bytes=100, guardar_cada_segundos=1e9)
        t.sumar(40)
        t.sumar(40)
        await asyncio.sleep(0.01)
        assert almacen.sumas == []                     # todavía no alcanza para un lote
        assert t.estado()["usado"] == 80
        t.sumar(30)
        await asyncio.sleep(0.01)
        assert almacen.sumas == [("2026-11", 110)]
        assert t.estado()["usado"] == 110
        t.sumar(5)
        await t.guardar()
        assert await almacen.trafico("2026-11") == 115
        assert t.estado()["usado"] == 115
    asyncio.run(principal())


def test_guarda_tambien_por_tiempo():
    async def principal():
        t, almacen, ahora = _armar(guardar_cada_bytes=10**9, guardar_cada_segundos=60.0)
        t.sumar(10)
        ahora[0] += 61
        t.sumar(10)
        await asyncio.sleep(0.01)
        assert almacen.sumas == [("2026-11", 20)]
    asyncio.run(principal())


def test_aviso_al_80_y_corte_al_95():
    t, _, _ = _armar()
    t.sumar(799)
    assert t.estado() == {"usado": 799, "limite": LIMITE, "aviso": False, "cortado": False}
    t.sumar(1)
    assert t.estado()["aviso"] and not t.estado()["cortado"] and not t.cortado()
    t.sumar(149)
    assert t.estado()["usado"] == 949 and not t.cortado()
    t.sumar(1)
    assert t.estado() == {"usado": 950, "limite": LIMITE, "aviso": True, "cortado": True}
    assert t.cortado()


def test_cambio_de_mes_reinicia():
    async def principal():
        t, almacen, ahora = _armar()
        t.sumar(960)
        assert t.cortado()
        ahora[0] = _t(2026, 12, 1)
        assert not t.cortado() and t.estado()["usado"] == 0
        t.sumar(7)
        await t.guardar()
        assert await almacen.trafico("2026-11") == 960       # lo del mes anterior se guarda en su mes
        assert await almacen.trafico("2026-12") == 7
        assert t.estado()["usado"] == 7
    asyncio.run(principal())


def test_bytes_pendientes_del_mes_anterior_no_pasan_al_nuevo():
    async def principal():
        t, almacen, ahora = _armar(guardar_cada_bytes=10**9, guardar_cada_segundos=1e9)
        t.sumar(100)
        ahora[0] = _t(2026, 12, 1)
        t.sumar(5)                      # cambió el mes: agenda el guardado de lo del mes anterior
        await asyncio.sleep(0.01)
        assert await almacen.trafico("2026-11") == 100        # los 100 quedan en noviembre, no pasan a diciembre
        assert await almacen.trafico("2026-12") == 5
        assert t.estado()["usado"] == 5
    asyncio.run(principal())


def test_cargar_retoma_el_mes():
    async def principal():
        t, almacen, _ = _armar()
        await almacen.sumar_trafico("2026-11", 700)
        await almacen.sumar_trafico("2026-10", 4000)
        await t.cargar()
        assert t.estado()["usado"] == 700
        t.sumar(100)
        assert t.estado()["usado"] == 800 and t.estado()["aviso"]
        await t.guardar()
        assert await almacen.trafico("2026-11") == 800
        assert t.estado()["usado"] == 800
    asyncio.run(principal())


def test_falla_al_guardar_no_corta_ni_pierde_bytes(caplog):
    async def principal():
        t, almacen, _ = _armar(guardar_cada_bytes=10, guardar_cada_segundos=1e9)
        almacen.fallas_sumar = 1
        t.sumar(100)
        await asyncio.sleep(0.01)                      # el guardado agendado falla
        assert almacen.sumas == []
        assert t.estado()["usado"] == 100              # no baja
        assert not t.cortado()
        t.sumar(50)
        assert t.estado()["usado"] == 150
        await t.guardar()                              # el siguiente manda todo
        assert almacen.sumas == [("2026-11", 150)]
        assert t.estado()["usado"] == 150
        assert await almacen.trafico("2026-11") == 150
    with caplog.at_level(logging.INFO):
        asyncio.run(principal())


def test_la_falla_se_registra_una_vez_por_racha_y_sin_secretos(caplog):
    async def principal():
        t, almacen, _ = _armar(guardar_cada_bytes=10**9, guardar_cada_segundos=1e9)
        almacen.fallas_sumar = 3
        t.sumar(10)
        for _ in range(3):
            await t.guardar()
        await t.guardar()                              # este anda
        almacen.fallas_sumar = 1
        t.sumar(10)
        await t.guardar()                              # racha nueva
    with caplog.at_level(logging.WARNING, logger="cassette_relay.trafico"):
        asyncio.run(principal())
    avisos = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(avisos) == 2
    assert "secreta" not in caplog.text and "postgres://" not in caplog.text


def test_cargar_que_falla_arranca_en_cero_y_reintenta_con_el_maximo(caplog):
    async def principal():
        t, almacen, _ = _armar(guardar_cada_bytes=10**9, guardar_cada_segundos=1e9)
        await almacen.sumar_trafico("2026-11", 700)
        almacen.fallas_leer = 1
        await t.cargar()                               # no revienta
        assert t.estado()["usado"] == 0
        t.sumar(50)
        assert t.estado()["usado"] == 50
        await t.guardar()                              # manda lo suyo y se entera de lo guardado
        assert await almacen.trafico("2026-11") == 750
        assert t.estado()["usado"] == 750
        # sin nada pendiente, también reintenta la lectura
        t2, almacen2, _ = _armar()
        await almacen2.sumar_trafico("2026-11", 300)
        almacen2.fallas_leer = 1
        await t2.cargar()
        await t2.guardar()                             # sin nada que mandar, reintenta la lectura
        assert t2.estado()["usado"] == 300
    with caplog.at_level(logging.WARNING, logger="cassette_relay.trafico"):
        asyncio.run(principal())
    assert "secreta" not in caplog.text


def test_un_solo_guardado_a_la_vez_y_guardar_espera_al_que_esta_en_curso():
    async def principal():
        t, almacen, _ = _armar(guardar_cada_bytes=10, guardar_cada_segundos=1e9)
        almacen.pausa = 0.05
        t.sumar(10)                                    # agenda un guardado que tarda
        await asyncio.sleep(0.01)
        for _ in range(5):
            t.sumar(10)                                # no agenda otro mientras hay uno en curso
        assert t.estado()["usado"] == 60
        await t.guardar()                              # espera al primero y guarda lo que quedó
        assert almacen.max_en_curso == 1
        assert await almacen.trafico("2026-11") == 60
        assert t.estado()["usado"] == 60
    asyncio.run(principal())


def test_sumar_no_falla_sin_loop_ni_con_valores_raros():
    t, _, _ = _armar(guardar_cada_bytes=1)
    t.sumar(10)                                        # toca guardar pero no hay loop
    t.sumar(0)
    t.sumar(-5)
    assert t.estado()["usado"] == 10


# --- lo que sirve el sitio de verdad: todas las respuestas cuentan ---

def _usado(relay):
    return relay.en_loop(lambda: relay.app[TRAFICO].estado()["usado"])


def test_cada_respuesta_cuenta_su_cuerpo_y_sus_encabezados(relay):
    for metodo, ruta, status in [("GET", "/api/estado", 401), ("GET", "/", 200), ("GET", "/web/favicon-32.png", 200),
                                 ("GET", "/no/existe", 404), ("GET", "/salud", 200)]:
        antes = _usado(relay)
        r = relay.pedir(metodo, ruta)
        assert r[0] == status and r[2], ruta
        assert _usado(relay) - antes == len(r[2]) + CABECERAS, ruta


def test_head_cuenta_solo_los_encabezados(relay):
    antes = _usado(relay)
    status, headers, cuerpo = relay.pedir("HEAD", "/")
    assert status == 200 and cuerpo == b"" and int(headers["Content-Length"]) > 0
    assert _usado(relay) - antes == CABECERAS


def test_el_audio_se_cuenta_una_sola_vez(relay):
    token = registrar(relay, "ana")
    sesion = entrar(relay, token)
    pc_en_linea(relay, token)
    audio = casa(relay, "/casa/audio?calidad=64", token)
    antes = _usado(relay)
    conexion = http.client.HTTPConnection("127.0.0.1", relay.puerto, timeout=5)
    conexion.request("GET", "/api/escuchar?calidad=64", headers=sesion)
    r = conexion.getresponse()
    try:
        assert r.status == 200
        for _ in range(3):
            audio.send(b"y" * 1000)
        assert r.read(3000) == b"y" * 3000
        demanda = len(json.dumps({"tipo": "demanda", "calidades": [64]}, ensure_ascii=False).encode()) + 6
        # lo escrito, más los encabezados del stream y la `demanda` que el sitio le manda a la PC por el control
        assert _usado(relay) - antes == 3000 + CABECERAS + demanda
    finally:
        conexion.close()
        audio.close()


def test_por_defecto_no_despierta_a_la_base_cada_minuto():
    """Neon se suspende a los 5 min sin uso: guardar cada minuto lo dejaría despierto mientras alguien escucha."""
    async def principal():
        t, almacen, ahora = _armar(guardar_cada_bytes=10**9)
        t.sumar(10)
        ahora[0] += 299                    # menos que la suspensión de Neon: no se guarda
        t.sumar(10)
        await asyncio.sleep(0.01)
        assert almacen.sumas == []
        ahora[0] += 302                    # pasaron los 600 s
        t.sumar(10)
        await asyncio.sleep(0.01)
        assert almacen.sumas == [("2026-11", 30)]
    asyncio.run(principal())
