"""Las voces compartidas del sitio: la reserva de cada corte, el clip en el almacenamiento y su limpieza (`voces.py`),
con un `S3Falso` y un reloj a mano."""
import asyncio
import calendar
import json
import time

import pytest

from ayudas_relay import (AJUSTES_RAPIDOS, CADENAS, CUENTAS, PIEZAS, URI, RelayEnHilo, S3Falso, cadena, emisora, esperar,
                          estado, pc_en_linea, recibir_tipo, registrar, tema)
from cassette_relay.config import Ajustes
from cassette_relay.piezas import Piezas
from cassette_relay.voces import MAX_BYTES, RESERVAS_HORA, Voces

T0 = float(calendar.timegm((2026, 12, 15, 12, 0, 0)))
CORTE, OTRO = "a" * 16, "b" * 16
CLAVE = f"voces/1/{CORTE}.opus"


class Reloj:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


def armar(**ajustes):
    s3, reloj = S3Falso(), Reloj()
    piezas = Piezas(s3, Ajustes(codigo_grupo="x" * 8, clave_admin="y" * 8, **ajustes), reloj=reloj)
    return Voces(s3, piezas, reloj), piezas, s3, reloj


def correr(escenario, **ajustes):
    async def principal():
        return await escenario(*armar(**ajustes))
    return asyncio.run(principal())


def reservar(voces, reloj, corte=CORTE, inicio=None, quien=10, **campos):
    return voces.reservar(1, "Rock", corte, reloj.t + 300 if inicio is None else inicio, quien, **campos)


def test_primero_reserva_segundo_ocupado():
    async def escenario(voces, piezas, s3, reloj):
        a = reservar(voces, reloj, quien=10, receptor=100)
        assert a["ok"] is True and a["recientes"] == []
        assert a["vence"] == T0 + 180                              # min(ahora + 180, inicio_tema - 20 = ahora + 280)
        assert a["subida"] == {"url": f"https://s3.falso/{CLAVE}?firma=sube&vence=180",
                               "encabezados": {"Content-Type": "audio/ogg"}}
        assert s3.subidas == [(CLAVE, None)]
        assert reservar(voces, reloj, quien=11, receptor=200) == {"ok": False, "estado": "ocupado", "hasta": T0 + 180}
        assert len(s3.subidas) == 1                                # al segundo no se le firmó nada
        assert piezas.uso_del_mes()["clase_a"] == 1
    correr(escenario)


def test_el_mismo_receptor_que_reintenta_recibe_otro_link_de_su_reserva():
    async def escenario(voces, piezas, s3, reloj):
        a = reservar(voces, reloj, quien=10, receptor=100)
        b = reservar(voces, reloj, quien=10, receptor=100)
        assert b["ok"] is True and b["vence"] == a["vence"]
    correr(escenario)


def test_vence_antes_del_corte():
    async def escenario(voces, piezas, s3, reloj):
        a = reservar(voces, reloj, inicio=T0 + 100)                # faltan 100 s: vence 20 s antes del corte
        assert a["vence"] == T0 + 80
        assert a["subida"]["url"].endswith("vence=80")
        assert reservar(voces, reloj, corte=OTRO, inicio=T0 + 20) == {"ok": False, "estado": "tarde"}
        assert reservar(voces, reloj, corte=OTRO, inicio=T0 - 5) == {"ok": False, "estado": "tarde"}
    correr(escenario)


def test_reserva_vencida_la_toma_otro():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        reloj.t += 181
        b = reservar(voces, reloj, inicio=T0 + 400, quien=11, receptor=200)
        assert b["ok"] is True and b["vence"] == reloj.t + 180
        # y el primero, ahora, ya no es el dueño de la reserva
        assert await voces.lista(1, "Rock", CORTE, 10, T0 + 305, 5.0, [], receptor=100) is None
    correr(escenario)


def test_lista_sin_objeto_no_reparte():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        assert await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 5.0, ["clima"], receptor=100) is None
        assert voces.vigentes(1, "Rock") == []
        assert s3.heads == 1 and piezas.uso_del_mes()["clase_b"] == 1
        s3.subir(CLAVE, 5000)                                      # sube después y vuelve a avisar: ahora sí
        voz = await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 5.0, ["clima"], receptor=100)
        assert voz is not None
    correr(escenario)


def test_lista_de_quien_no_reservo_no_vale():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 5000)
        assert await voces.lista(1, "Rock", CORTE, 11, T0 + 300, 5.0, [], receptor=200) is None
        assert await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 5.0, [], receptor=999) is None
        assert await voces.lista(1, "Rock", OTRO, 10, T0 + 300, 5.0, [], receptor=100) is None   # otra reserva
        assert await voces.lista(2, "Rock", CORTE, 10, T0 + 300, 5.0, [], receptor=100) is None   # otra cuenta
        assert s3.heads == 0                                       # nada de eso gastó una verificación
    correr(escenario)


def test_clip_de_mas_de_512k_no_vale():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, MAX_BYTES + 1)
        assert await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 5.0, [], receptor=100) is None
        assert CLAVE in s3.borradas and CLAVE not in s3.objetos     # no queda en el bucket
        assert voces.vigentes(1, "Rock") == []
        # y la reserva se perdió: otro puede tomar el corte enseguida
        assert reservar(voces, reloj, quien=11, receptor=200)["ok"] is True
    correr(escenario)


def test_clip_de_justo_512k_vale():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, MAX_BYTES)
        assert await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 5.0, [], receptor=100) is not None
    correr(escenario)


def test_las_verificaciones_de_una_reserva_son_tres():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        for _ in range(5):
            assert await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 5.0, [], receptor=100) is None
        assert s3.heads == 3
    correr(escenario)


def test_una_voz_lejos_de_su_corte_no_vale():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        for inicio_voz in (T0 + 300 - 121, T0 + 300 + 31, T0 + 5, T0 + 9999):
            assert await voces.lista(1, "Rock", CORTE, 10, inicio_voz, 3.0, [], receptor=100) is None
        assert s3.heads == 0
        assert await voces.lista(1, "Rock", CORTE, 10, T0 + 300 - 120, 3.0, [], receptor=100) is not None
    correr(escenario)


def test_lista_guarda_la_voz_y_los_recientes():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100, destino="spotify:track:" + "a" * 22)
        s3.subir(CLAVE, 4000)
        voz = await voces.lista(1, "Rock", CORTE, 10, T0 + 305.5, 6.25, ["cancion", "clima"], receptor=100,
                                recientes_cantidad=3)
        assert voz == {"corte": CORTE, "inicio_tema": T0 + 300, "inicio_voz": T0 + 305.5, "duracion": 6.25,
                       "destino": "spotify:track:" + "a" * 22, "clave": CLAVE}
        assert voces.vigentes(1, "Rock") == [voz]
        assert voces.vigentes(1, "Jazz") == [] and voces.vigentes(2, "Rock") == []
        assert reservar(voces, reloj, quien=11, receptor=200) == {"ok": False, "estado": "lista"}
        # los recientes se guardan por emisora, recortados a `recientes_cantidad`, y los recibe quien reserva después
        s3.subir(f"voces/1/{OTRO}.opus", 100)
        r = reservar(voces, reloj, corte=OTRO, inicio=T0 + 900, quien=11, receptor=200)
        assert r["recientes"] == ["cancion", "clima"]
        await voces.lista(1, "Rock", OTRO, 11, T0 + 905, 3.0, ["dato", "album"], receptor=200, recientes_cantidad=3)
        assert voces.recientes(1, "Rock") == ["clima", "dato", "album"]
        assert voces.recientes(1, "Jazz") == []
    correr(escenario)


def test_recientes_cantidad_cero_no_guarda_nada():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 3.0, ["clima"], receptor=100, recientes_cantidad=0)
        assert voces.recientes(1, "Rock") == []
    correr(escenario)


def test_una_reserva_a_la_vez_por_receptor_y_emisora():
    async def escenario(voces, piezas, s3, reloj):
        assert reservar(voces, reloj, quien=10, receptor=100)["ok"] is True
        otra = reservar(voces, reloj, corte=OTRO, inicio=T0 + 900, quien=10, receptor=100)
        assert otra == {"ok": False, "estado": "ocupado", "hasta": T0 + 180}     # espera a que se libere la primera
        # otro receptor, u otra emisora, sí pueden
        assert reservar(voces, reloj, corte=OTRO, inicio=T0 + 900, quien=10, receptor=101)["ok"] is True
        assert voces.reservar(1, "Jazz", "c" * 16, T0 + 900, 10, receptor=100)["ok"] is True
    correr(escenario)


def test_al_entregar_el_receptor_puede_reservar_otro_corte():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        assert await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 3.0, [], receptor=100) is not None
        assert reservar(voces, reloj, corte=OTRO, inicio=T0 + 900, quien=10, receptor=100)["ok"] is True
    correr(escenario)


def test_sesenta_reservas_por_hora_por_cuenta():
    async def escenario(voces, piezas, s3, reloj):
        for i in range(RESERVAS_HORA):
            r = voces.reservar(1, f"E{i}", f"{i:016x}", reloj.t + 300, 10, receptor=i)
            assert r["ok"] is True, i
        r = voces.reservar(1, "Otra", "f" * 16, reloj.t + 300, 10, receptor=999)
        assert r == {"ok": False, "estado": "limite"}
        assert voces.reservar(1, "Otra", "f" * 16, reloj.t + 300, 11, receptor=998)["ok"] is True    # otra cuenta
        reloj.t += 3601                                             # pasó la hora
        assert voces.reservar(1, "Otra", "f" * 16, reloj.t + 300, 10, receptor=999)["ok"] is True
    correr(escenario)


def test_el_sitio_no_se_confia_de_un_corte_que_no_es_de_16_hex():
    async def escenario(voces, piezas, s3, reloj):
        for mal in ("A" * 16, "a" * 15, "a" * 17, "../" + "a" * 13, "a" * 16 + "/", 5, None):
            with pytest.raises(ValueError):
                voces.reservar(1, "Rock", mal, reloj.t + 300, 10)
        with pytest.raises(ValueError):
            voces.bajada("voces/../1/x.opus")
        assert s3.subidas == []
    correr(escenario)


def test_el_mismo_corte_de_otra_emisora_no_pisa_la_voz():
    """La clave del objeto no lleva la emisora: dos emisoras del mismo dueño no pueden compartir un corte."""
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        otra = voces.reservar(1, "Jazz", CORTE, reloj.t + 300, 11, receptor=200)
        assert otra == {"ok": False, "estado": "ocupado", "hasta": T0 + 180}
        s3.subir(CLAVE, 100)
        await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 3.0, [], receptor=100)
        otra = voces.reservar(1, "Jazz", CORTE, reloj.t + 300, 11, receptor=200)
        assert otra == {"ok": False, "estado": "ocupado", "hasta": T0 + 300 + 600}
    correr(escenario)


def test_cortado_no_firma():
    async def escenario(voces, piezas, s3, reloj):
        piezas.cortar("a mano")
        assert reservar(voces, reloj) == {"ok": False, "estado": "cortado"}
        assert s3.subidas == [] and piezas.uso_del_mes()["clase_a"] == 0
        piezas.reanudar()
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        piezas.cortar("a mano")
        assert await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 3.0, [], receptor=100) is None
        assert s3.heads == 0                                        # ni se verifica
        piezas.reanudar()
        voz = await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 3.0, [], receptor=100)
        piezas.cortar("a mano")
        assert voces.bajada(voz["clave"]) is None and s3.bajadas == []
    correr(escenario)


def test_corte_automatico_por_el_uso_tambien_frena_las_voces():
    async def escenario(voces, piezas, s3, reloj):
        assert reservar(voces, reloj, quien=10, receptor=100)["ok"] is True          # clase A: 1 de 1 (80 %)
        assert reservar(voces, reloj, corte=OTRO, inicio=T0 + 900, quien=10, receptor=101) == {
            "ok": False, "estado": "cortado"}
    correr(escenario, piezas_limite_a=1)


def test_bajada_firma_con_vigencia_hasta_la_voz_y_cuenta():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        voz = await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 3.0, [], receptor=100)
        antes = piezas.uso_del_mes()
        url = voces.bajada(voz["clave"])
        assert url == f"https://s3.falso/{CLAVE}?firma=baja&vence=420"             # 300 + 120 s
        despues = piezas.uso_del_mes()
        assert despues["clase_b"] == antes["clase_b"] + 1 and despues["salida"] == antes["salida"] + 4000
        reloj.t += 290                                              # faltan 10 s para la voz
        assert voces.bajada(voz["clave"]).endswith("vence=130")
        reloj.t += 100                                              # la voz ya empezó: el link vale lo mínimo
        assert voces.bajada(voz["clave"]).endswith("vence=60")
        assert voces.bajada("voces/1/" + OTRO + ".opus") is None    # lo que no hay, no se firma
    correr(escenario)


def test_vigentes_deja_de_traer_la_voz_que_ya_termino():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 8.0, [], receptor=100)
        reloj.t = T0 + 307
        assert len(voces.vigentes(1, "Rock")) == 1
        reloj.t = T0 + 309
        assert voces.vigentes(1, "Rock") == []
    correr(escenario)


def test_limpieza_borra_a_los_10_minutos():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 3.0, [], receptor=100)
        reloj.t = T0 + 300 + 599
        await voces.barrer()
        assert CLAVE in s3.objetos and s3.borradas == []
        reloj.t = T0 + 300 + 601
        await voces.barrer()
        assert s3.borradas == [CLAVE] and CLAVE not in s3.objetos
        assert voces.bajada(CLAVE) is None
        assert reservar(voces, reloj, inicio=reloj.t + 300, quien=11, receptor=200)["ok"] is True   # el corte quedó libre
    correr(escenario)


def test_limpieza_borra_lo_que_subio_una_reserva_vencida():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)                                       # subió pero nunca avisó
        await voces.barrer()
        assert s3.borradas == []                                    # todavía vale
        reloj.t += 181
        await voces.barrer()
        assert s3.borradas == [CLAVE]
        await voces.barrer()
        assert s3.borradas == [CLAVE]                               # y no se vuelve a pedir
    correr(escenario)


def test_si_el_borrado_falla_se_reintenta_y_la_voz_sigue_contando():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 3.0, [], receptor=100)
        reloj.t = T0 + 1000
        s3.falla_al_borrar = True
        await voces.barrer()
        assert CLAVE in s3.objetos
        s3.falla_al_borrar = False
        await voces.barrer()
        assert CLAVE not in s3.objetos
    correr(escenario)


def test_al_arrancar_se_borra_todo_voces():
    async def escenario(voces, piezas, s3, reloj):
        s3.objetos.update({"voces/1/" + "1" * 16 + ".opus": 5, "voces/2/" + "2" * 16 + ".opus": 6, "temas/1/x.opus": 7})
        s3.modificados["voces/2/" + "2" * 16 + ".opus"] = reloj.t - 5
        reservar(voces, reloj, corte=OTRO, quien=10, receptor=100)
        s3.subir(f"voces/1/{OTRO}.opus", 100)                       # una reserva de ahora: se respeta
        s3.modificados["voces/1/" + "3" * 16 + ".opus"] = reloj.t + 5
        s3.objetos["voces/1/" + "3" * 16 + ".opus"] = 9             # subida mientras se limpiaba: se respeta
        await voces.borrar_todo()
        assert sorted(s3.objetos) == ["temas/1/x.opus", "voces/1/" + "3" * 16 + ".opus", f"voces/1/{OTRO}.opus"]
        assert piezas.uso_del_mes()["clase_c"] == 1                 # el listado cuenta
    correr(escenario)


def test_limpiar_borra_todo_y_despues_barre():
    async def escenario(voces, piezas, s3, reloj):
        s3.objetos["voces/1/" + "1" * 16 + ".opus"] = 5
        tarea = asyncio.create_task(voces.limpiar(cada=0.01))
        for _ in range(100):
            await asyncio.sleep(0.01)
            if not s3.objetos:
                break
        assert s3.objetos == {}
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 100)
        reloj.t += 200                                              # vence la reserva: lo barre el ciclo
        for _ in range(100):
            await asyncio.sleep(0.01)
            if CLAVE not in s3.objetos:
                break
        assert CLAVE not in s3.objetos
        tarea.cancel()
    correr(escenario)


def test_si_el_listado_falla_al_arrancar_se_reintenta_en_el_proximo_ciclo():
    async def escenario(voces, piezas, s3, reloj):
        s3.objetos["voces/1/" + "1" * 16 + ".opus"] = 5
        original = s3.listar

        async def roto(prefijo):
            raise ConnectionError("no contesta")
        s3.listar = roto
        tarea = asyncio.create_task(voces.limpiar(cada=0.01))
        await asyncio.sleep(0.05)
        assert s3.objetos                                           # sigue andando, no se cayó
        s3.listar = original
        for _ in range(100):
            await asyncio.sleep(0.01)
            if not s3.objetos:
                break
        assert s3.objetos == {}
        tarea.cancel()
    correr(escenario)


# --- el protocolo: los mensajes de las PCs con el sitio de verdad ---

ID = "0123456789abcdef"


def mandar(ws, mensaje):
    ws.send(json.dumps(mensaje))


def nada(ws, tipo, timeout=0.5):
    with pytest.raises(AssertionError):
        recibir_tipo(ws, tipo, timeout=timeout)


class Pc:
    def __init__(self, relay, token, **campos):
        self.relay, self.token, self.seq = relay, token, 1
        self.ws = pc_en_linea(relay, token, **campos)

    def sintonizar(self, usuario, emisora):
        self.seq += 1
        mandar(self.ws, estado(seq=self.seq, sintonia={"usuario": usuario, "emisora": emisora}))

    def apagar(self, usuario, emisora):
        self.seq += 1
        mandar(self.ws, estado(seq=self.seq, encendida=False, sintonia={"usuario": usuario, "emisora": emisora}))

    def recibir(self, tipo, timeout=3.0):
        return recibir_tipo(self.ws, tipo, timeout)

    def reservar(self, ident="1", usuario="ana", emisora="Rock", corte=None, **campos):
        corte = {"id": ID, "inicio_tema": time.time() + 300, **(corte or {})}
        mandar(self.ws, {"tipo": "reservar_corte", "id": ident, "usuario": usuario, "emisora": emisora, "corte": corte,
                         **campos})
        return self.recibir("corte_reservado")

    def voz_lista(self, usuario="ana", emisora="Rock", corte=ID, inicio_voz=None, duracion=6.5, usados=("clima",),
                  **campos):
        mandar(self.ws, {"tipo": "voz_lista", "usuario": usuario, "emisora": emisora, "corte": corte,
                         "inicio_voz": time.time() + 305 if inicio_voz is None else inicio_voz, "duracion": duracion,
                         "usados": list(usados) if isinstance(usados, tuple) else usados, **campos})


@pytest.fixture
def s3():
    return S3Falso()


@pytest.fixture
def relay(s3):
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3=s3, entre_difusiones=0.05)
    yield r
    r.cerrar()


@pytest.fixture
def mundo(relay):
    """Ana (publica Rock y Jazz), Beto, Ceci y Dani, cada uno con su PC."""
    ana = Pc(relay, registrar(relay, "ana"))
    mandar(ana.ws, cadena("v1", emisora("Rock"), emisora("Jazz")))
    assert esperar(lambda: relay.en_loop(lambda: relay.app[CADENAS].nombres_de(relay.app[CUENTAS].por_usuario("ana").id))
                   == ["Rock", "Jazz"])
    pcs = {"ana": ana, **{n: Pc(relay, registrar(relay, n)) for n in ("beto", "ceci", "dani")}}
    yield relay, pcs
    for pc in pcs.values():
        pc.ws.close()


def cuenta_id(relay, usuario):
    return relay.en_loop(lambda: relay.app[CUENTAS].por_usuario(usuario).id)


def clave_ana(relay, corte=ID):
    return f"voces/{cuenta_id(relay, 'ana')}/{corte}.opus"


def test_reservar_corte_contesta_con_el_link_de_subida(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    inicio = time.time() + 300
    r = pcs["beto"].reservar(ident="7", corte={"inicio_tema": inicio})
    clave = clave_ana(relay)
    assert r["id"] == "7" and r["ok"] is True and r["recientes"] == []
    assert time.time() + 100 < r["vence"] < time.time() + 181                # hora del sitio: ahora + 180
    assert r["subida"]["url"].startswith(f"https://s3.falso/{clave}?firma=sube&vence=")
    assert r["subida"]["encabezados"] == {"Content-Type": "audio/ogg"}
    assert s3.subidas == [(clave, None)]
    assert relay.en_loop(lambda: relay.app[PIEZAS].uso_del_mes()["clase_a"]) == 1


def test_primero_reserva_segundo_ocupado_por_el_protocolo(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["ceci"].sintonizar("ana", "Rock")
    primero = pcs["beto"].reservar()
    segundo = pcs["ceci"].reservar(ident="2")
    assert primero["ok"] is True
    assert segundo == {"tipo": "corte_reservado", "id": "2", "ok": False, "estado": "ocupado", "hasta": primero["vence"]}
    assert len(s3.subidas) == 1


def test_el_dueno_reserva_sin_estar_sintonizado(mundo):
    relay, pcs = mundo
    assert pcs["ana"].reservar()["ok"] is True


def test_no_sintonizado_no_reserva(mundo, s3):
    relay, pcs = mundo
    assert pcs["beto"].reservar() == {"tipo": "corte_reservado", "id": "1", "ok": False, "estado": "no_sintonizado"}
    pcs["beto"].sintonizar("ana", "Jazz")                               # otra emisora de la misma cadena
    assert pcs["beto"].reservar()["estado"] == "no_sintonizado"
    pcs["beto"].apagar("ana", "Rock")                                   # sintonizado pero con la radio apagada: igual figura
    assert s3.subidas == []


def test_extra_solo_del_dueno(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    assert pcs["beto"].reservar(corte={"extra": True}) == {"tipo": "corte_reservado", "id": "1", "ok": False,
                                                           "estado": "solo_dueno"}
    assert s3.subidas == []
    assert pcs["ana"].reservar(corte={"extra": True})["ok"] is True
    assert pcs["beto"].reservar(ident="3", corte={"extra": False})["estado"] == "ocupado"      # `false` es un corte común


@pytest.mark.parametrize("corte", [
    {"id": "A" * 16}, {"id": "a" * 15}, {"id": "../" + "a" * 13}, {"id": 5}, {"id": None},
    {"inicio_tema": float("nan")}, {"inicio_tema": "mañana"}, {"inicio_tema": None}, {"inicio_tema": True},
    {"inicio_tema": time.time() + 99999}, {"extra": "si"}])
def test_corte_invalido(mundo, s3, corte):
    relay, pcs = mundo
    r = pcs["ana"].reservar(corte=corte)
    assert r == {"tipo": "corte_reservado", "id": "1", "ok": False, "estado": "invalido"}
    assert s3.subidas == []


def test_corte_de_algo_que_no_existe(mundo, s3):
    relay, pcs = mundo
    assert pcs["ana"].reservar(emisora="Nada")["estado"] == "no_existe"
    assert pcs["ana"].reservar(usuario="nadie")["estado"] == "no_existe"
    assert s3.subidas == []


def test_reservar_corte_mal_formado_no_contesta(mundo):
    relay, pcs = mundo
    mandar(pcs["ana"].ws, {"tipo": "reservar_corte", "usuario": "ana", "emisora": "Rock"})            # sin id
    mandar(pcs["ana"].ws, {"tipo": "reservar_corte", "id": "x", "usuario": "ana", "emisora": "Rock", "corte": 5})
    assert pcs["ana"].recibir("corte_reservado")["estado"] == "invalido"


def test_un_corte_que_ya_pasó_llega_tarde(mundo):
    relay, pcs = mundo
    assert pcs["ana"].reservar(corte={"inicio_tema": time.time() - 10}) == {
        "tipo": "corte_reservado", "id": "1", "ok": False, "estado": "tarde"}
    assert pcs["ana"].reservar(ident="2", corte={"inicio_tema": time.time() + 10})["estado"] == "tarde"


def test_cortado_no_firma_por_el_protocolo(mundo, s3):
    relay, pcs = mundo
    relay.en_loop(lambda: relay.app[PIEZAS].cortar("a mano"))
    assert pcs["ana"].reservar() == {"tipo": "corte_reservado", "id": "1", "ok": False, "estado": "cortado"}
    assert s3.subidas == []


def test_muchas_reservas_por_minuto_de_una_pc():
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3=S3Falso(), max_operaciones_minuto=3)
    try:
        ana = Pc(r, registrar(r, "ana"))
        mandar(ana.ws, cadena("v1", emisora("Rock")))
        assert esperar(lambda: r.en_loop(lambda: r.app[CADENAS].nombres_de(r.app[CUENTAS].por_usuario("ana").id)) == ["Rock"])
        respuestas = [ana.reservar(ident=str(i), corte={"id": f"{i:016x}"}) for i in range(5)]
        assert [x.get("estado") for x in respuestas] == [None, "ocupado", "ocupado", "muchas", "muchas"]
        ana.ws.close()
    finally:
        r.cerrar()


def test_sin_almacenamiento_no_hay_voces():
    r = RelayEnHilo(**AJUSTES_RAPIDOS)
    try:
        ana = Pc(r, registrar(r, "ana"))
        assert ana.reservar() == {"tipo": "corte_reservado", "id": "1", "ok": False, "estado": "sin_voces"}
        ana.ws.close()
    finally:
        r.cerrar()


def entregar(relay, s3, pcs, quien="beto", tamano=4000, **campos):
    """`quien` reserva el corte, sube el clip y avisa."""
    r = pcs[quien].reservar()
    assert r["ok"] is True, r
    s3.subir(clave_ana(relay), tamano)
    pcs[quien].voz_lista(**campos)
    return r


def test_voz_se_reparte_a_sintonizados_y_dueno(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["ceci"].sintonizar("ana", "Rock")
    pcs["dani"].sintonizar("ana", "Jazz")                               # no oye esta emisora
    inicio_tema, inicio_voz = time.time() + 300, time.time() + 296
    r = pcs["beto"].reservar(corte={"inicio_tema": inicio_tema})
    assert r["ok"] is True
    s3.subir(clave_ana(relay), 4000)
    pcs["beto"].voz_lista(inicio_voz=inicio_voz, duracion=6.5, usados=["cancion", "clima"])
    esperada = {"tipo": "voz", "usuario": "ana", "emisora": "Rock", "corte": ID, "inicio_tema": inicio_tema,
                "inicio_voz": inicio_voz, "duracion": 6.5, "destino": URI}
    for quien in ("ceci", "ana"):                                       # el oyente y la PC del dueño, aunque no la sintonice
        voz = pcs[quien].recibir("voz")
        assert {k: v for k, v in voz.items() if k != "url"} == esperada
        assert voz["url"].startswith(f"https://s3.falso/{clave_ana(relay)}?firma=baja&vence=")
    nada(pcs["beto"].ws, "voz")                                         # quien la fabricó ya la tiene
    nada(pcs["dani"].ws, "voz")
    uso = relay.en_loop(lambda: relay.app[PIEZAS].uso_del_mes())
    assert uso["clase_b"] == 1 + 2 and uso["salida"] == 2 * 4000        # el HEAD y los dos links


def test_la_voz_no_va_a_quien_tiene_la_radio_apagada(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["ceci"].apagar("ana", "Rock")
    entregar(relay, s3, pcs)
    pcs["ana"].recibir("voz")
    nada(pcs["ceci"].ws, "voz")


def test_lista_sin_objeto_no_reparte_por_el_protocolo(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["ceci"].sintonizar("ana", "Rock")
    pcs["beto"].reservar()
    pcs["beto"].voz_lista()                                             # todavía no subió nada
    nada(pcs["ceci"].ws, "voz")
    s3.subir(clave_ana(relay), 4000)
    pcs["beto"].voz_lista()                                             # ahora sí
    assert pcs["ceci"].recibir("voz")["corte"] == ID


def test_clip_de_mas_de_512k_no_reparte(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["ceci"].sintonizar("ana", "Rock")
    entregar(relay, s3, pcs, tamano=512 * 1024 + 1)
    nada(pcs["ceci"].ws, "voz")
    assert s3.objetos == {}


def test_voz_lista_de_otra_pc_no_vale(mundo, s3):
    relay, pcs = mundo
    for n in ("beto", "ceci"):
        pcs[n].sintonizar("ana", "Rock")
    pcs["beto"].reservar()
    s3.subir(clave_ana(relay), 4000)
    pcs["ceci"].voz_lista()                                             # no reservó ella
    nada(pcs["ana"].ws, "voz")
    assert s3.heads == 0


@pytest.mark.parametrize("campos", [
    {"corte": "A" * 16}, {"corte": "../x"}, {"corte": 5}, {"inicio_voz": float("nan")}, {"inicio_voz": "ya"},
    {"inicio_voz": 5}, {"duracion": 0}, {"duracion": -1}, {"duracion": 500}, {"duracion": True}, {"usados": "clima"},
    {"usados": ["x"] * 21}, {"usados": [5]}, {"usados": ["x" * 41]}, {"usados": [""]}, {"usuario": 5}, {"emisora": None}])
def test_voz_lista_invalida_se_ignora(mundo, s3, campos):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["beto"].reservar()
    s3.subir(clave_ana(relay), 4000)
    pcs["beto"].voz_lista(**campos)
    nada(pcs["ana"].ws, "voz")
    assert s3.heads == 0


def test_los_usados_pasan_a_los_recientes_del_proximo_que_reserva(mundo, s3):
    relay, pcs = mundo
    for n in ("beto", "ceci"):
        pcs[n].sintonizar("ana", "Rock")
    entregar(relay, s3, pcs, usados=["cancion", "clima"])
    pcs["ana"].recibir("voz")
    otro = "f" * 16
    r = pcs["ceci"].reservar(ident="2", corte={"id": otro, "inicio_tema": time.time() + 900})
    assert r["recientes"] == ["cancion", "clima"]


def test_emisora_trae_voces_vigentes(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    inicio_tema = time.time() + 300
    pcs["beto"].reservar(corte={"inicio_tema": inicio_tema})
    s3.subir(clave_ana(relay), 4000)
    pcs["beto"].voz_lista(inicio_voz=inicio_tema - 4)
    pcs["ana"].recibir("voz")                                           # ya está registrada
    mandar(pcs["dani"].ws, {"tipo": "pedir_emisora", "id": "e1", "usuario": "ana", "emisora": "Rock"})
    emisora_ = pcs["dani"].recibir("emisora")
    assert [{k: v for k, v in voz.items() if k != "url"} for voz in emisora_["voces"]] == [
        {"corte": ID, "inicio_tema": inicio_tema, "inicio_voz": inicio_tema - 4, "duracion": 6.5, "destino": URI}]
    assert emisora_["voces"][0]["url"].startswith(f"https://s3.falso/{clave_ana(relay)}?firma=baja&vence=")
    mandar(pcs["dani"].ws, {"tipo": "pedir_emisora", "id": "e2", "usuario": "ana", "emisora": "Jazz"})
    assert pcs["dani"].recibir("emisora")["voces"] == []                # otra emisora: sin voces


def test_emisora_con_el_sitio_cortado_trae_las_voces_sin_link(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    entregar(relay, s3, pcs)
    pcs["ana"].recibir("voz")
    relay.en_loop(lambda: relay.app[PIEZAS].cortar("a mano"))
    mandar(pcs["dani"].ws, {"tipo": "pedir_emisora", "id": "e1", "usuario": "ana", "emisora": "Rock"})
    assert pcs["dani"].recibir("emisora")["voces"] == []
    assert len(s3.bajadas) == 1                                          # el de la entrega, y ninguno más


def test_destino_de_un_pedido_en_la_agenda(mundo, s3):
    """El destino sale de la agenda del sitio en `inicio_tema`: un corte de pedido apunta al tema pedido."""
    relay, pcs = mundo
    pedido = tema("spotify:track:" + "p" * 22, titulo="Otro - Pedido", artista="Otro", cancion="Pedido")
    inicio = time.time() + 300
    mandar(pcs["ana"].ws, {"tipo": "agenda", "emisora": "Rock", "version": "a1", "corrimiento": 0, "pedidos": []})
    mandar(pcs["ana"].ws, {"tipo": "operacion", "id": "o1", "op": "pedido_encolado", "usuario": "ana", "emisora": "Rock",
                           "tema": pedido, "inicio": inicio})
    assert pcs["ana"].recibir("operacion_hecha")["ok"] is True
    pcs["ana"].reservar(corte={"inicio_tema": inicio})
    s3.subir(clave_ana(relay), 4000)
    pcs["ana"].voz_lista(inicio_voz=inicio - 2)
    pcs["beto"].sintonizar("ana", "Rock")
    mandar(pcs["beto"].ws, {"tipo": "pedir_emisora", "id": "e1", "usuario": "ana", "emisora": "Rock"})
    assert pcs["beto"].recibir("emisora")["voces"][0]["destino"] == "spotify:track:" + "p" * 22


def test_las_voces_se_pierden_al_reiniciar_y_se_borran_de_r2():
    s3 = S3Falso()
    s3.objetos["voces/1/" + "9" * 16 + ".opus"] = 5000
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3=s3)
    try:
        assert esperar(lambda: not s3.objetos)
        assert r.en_loop(lambda: r.app[PIEZAS].uso_del_mes()["clase_c"]) >= 1
    finally:
        r.cerrar()
