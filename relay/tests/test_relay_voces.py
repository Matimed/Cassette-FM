"""Las voces compartidas del sitio: la reserva de cada corte, el clip en el almacenamiento y su limpieza (`voces.py`),
con un `S3Falso` y un reloj a mano."""
import asyncio
import calendar
import hashlib
import json
import logging
import time

import pytest

from ayudas_relay import (AJUSTES_RAPIDOS, CADENAS, CUENTAS, PIEZAS, URI, RelayEnHilo, S3Falso, cadena, emisora, esperar,
                          estado, pc_en_linea, recibir_tipo, registrar, tema)
from cassette_relay.app import VOCES
from cassette_relay.config import Ajustes
from cassette_relay.piezas import Piezas
from cassette_relay.voces import (HUERFANOS, MAX_BYTES, MAX_SUBIDAS, MAX_VERIFICACIONES, RESERVAS_HORA, Voces, clave_de)

T0 = float(calendar.timegm((2026, 12, 15, 12, 0, 0)))
CORTE, OTRO = "a" * 16, "b" * 16
HASH_ROCK = hashlib.sha256(b"Rock").hexdigest()[:16]
NONCE = "0badc0de"
CLAVE = f"voces/1/{HASH_ROCK}/{CORTE}-{NONCE}.opus"


class Reloj:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


class S3Lento(S3Falso):
    """Un almacenamiento que se puede frenar: `frena_head`, `frena_borrar` y `frena_listar` son eventos (sin poner, el
    pedido espera) y `cuelga_borrar` lo deja colgado para siempre."""

    def __init__(self):
        super().__init__()
        self.frena_head = self.frena_borrar = self.frena_listar = None
        self.cuelga_borrar = False
        self.pedidos_de_borrado: list[str] = []

    async def head(self, clave):
        self.heads += 1
        if self.frena_head is not None:
            await self.frena_head.wait()
        return self.objetos.get(clave)

    async def borrar(self, clave):
        self.pedidos_de_borrado.append(clave)
        if self.cuelga_borrar:
            await asyncio.Event().wait()
        if self.frena_borrar is not None:
            await self.frena_borrar.wait()
        await super().borrar(clave)

    async def listar(self, prefijo):
        if self.frena_listar is not None:
            antes = await super().listar(prefijo)
            await self.frena_listar.wait()
            return antes
        return await super().listar(prefijo)


def armar(s3=None, timeout=None, **ajustes):
    s3, reloj = s3 or S3Falso(), Reloj()
    piezas = Piezas(s3, Ajustes(codigo_grupo="x" * 8, clave_admin="y" * 8, **ajustes), reloj=reloj)
    return Voces(s3, piezas, reloj, nonce=lambda: NONCE, **({"timeout": timeout} if timeout else {})), piezas, s3, reloj


def correr(escenario, s3=None, timeout=None, **ajustes):
    async def principal():
        return await escenario(*armar(s3, timeout, **ajustes))
    return asyncio.run(principal())


def reservar(voces, reloj, corte=CORTE, inicio=None, quien=10, **campos):
    return voces.reservar(1, "Rock", corte, reloj.t + 300 if inicio is None else inicio, quien, **campos)


def subir(voces, corte=CORTE, tamano=4000, quien=10, receptor=100, emisora="Rock"):
    return voces.subir(1, emisora, corte, quien, tamano, receptor=receptor)


async def lista(voces, *args, **campos):
    """La voz que devolvió `Voces.lista` (None si no se registró ahora)."""
    return (await voces.lista(*args, **campos))[1]


async def estado_de(voces, *args, **campos):
    return (await voces.lista(*args, **campos))[0]


def test_la_clave_lleva_la_cuenta_el_hash_de_la_emisora_y_el_corte():
    assert clave_de(1, "Rock", CORTE, NONCE) == CLAVE
    assert clave_de(1, "Jazz", CORTE, NONCE) != CLAVE and clave_de(2, "Rock", CORTE, NONCE) != CLAVE
    assert clave_de(1, "Rock", OTRO, NONCE) != CLAVE
    assert clave_de(1, "ñandú/../x \ud800", CORTE, NONCE).count("/") == 3         # el nombre nunca arma el camino
    for mal in ("A" * 16, "a" * 15, "../" + "a" * 13, 5, None):
        with pytest.raises(ValueError):
            clave_de(1, "Rock", mal, NONCE)
    with pytest.raises(ValueError):
        clave_de(1, 5, CORTE, NONCE)


def test_primero_reserva_segundo_ocupado():
    async def escenario(voces, piezas, s3, reloj):
        a = reservar(voces, reloj, quien=10, receptor=100)
        assert a == {"ok": True, "recientes": [], "vence": T0 + 180}    # min(ahora + 180, inicio_tema - 20 = ahora + 280)
        assert reservar(voces, reloj, quien=11, receptor=200) == {"ok": False, "estado": "ocupado", "hasta": T0 + 180}
        assert s3.subidas == [] and piezas.uso_del_mes()["clase_a"] == 0     # reservar no firma nada
    correr(escenario)


def test_vence_antes_del_corte():
    async def escenario(voces, piezas, s3, reloj):
        a = reservar(voces, reloj, inicio=T0 + 100)                # faltan 100 s: vence 20 s antes del corte
        assert a["vence"] == T0 + 80
        assert reservar(voces, reloj, corte=OTRO, inicio=T0 + 20) == {"ok": False, "estado": "tarde"}
        assert reservar(voces, reloj, corte=OTRO, inicio=T0 - 5) == {"ok": False, "estado": "tarde"}
    correr(escenario)


def test_pasado_vence_no_se_entrega_aunque_falte_para_la_voz():
    """La PC reserva a 60 s del corte: vence en el corte − 20 s. A 15 s del corte faltan 16 s para una voz «inicio» (que empieza
    en corte + 1), pero el sitio ya no acepta nada: hay que entregar antes de `vence` **y** antes de `inicio_voz`."""
    async def escenario(voces, piezas, s3, reloj):
        corte = reloj.t + 60
        r = voces.reservar(1, "Rock", CORTE, corte, 10, receptor=100)
        assert r["ok"] and r["vence"] == corte - 20
        reloj.t = corte - 21
        assert subir(voces, tamano=1000)["ok"]                      # antes de `vence`, sí
        reloj.t = corte - 15
        assert subir(voces, tamano=1000) == {"ok": False, "estado": "vencida"}
        s3.subir(CLAVE, 1000)
        assert await estado_de(voces, 1, "Rock", CORTE, 10, corte + 1, 6.0, [], receptor=100) == "vencida"
    correr(escenario)


# --- el nonce de cada reserva ---

def test_cada_reserva_tiene_su_clave_con_un_nonce_nuevo():
    async def escenario(voces, piezas, s3, reloj):
        nonces = iter(["00000001", "00000002"])
        voces._nonce = lambda: next(nonces)
        a = reservar(voces, reloj, quien=10, receptor=100)
        assert a["ok"] and subir(voces)["subida"]["url"].startswith(f"https://s3.falso/{clave_de(1, 'Rock', CORTE, '00000001')}?")
        reloj.t += 181                                               # vence sin entrega: la toma otro, con otra clave
        b = reservar(voces, reloj, inicio=T0 + 600, quien=11, receptor=200)
        assert b["ok"]
        assert subir(voces, quien=11, receptor=200)["subida"]["url"].startswith(
            f"https://s3.falso/{clave_de(1, 'Rock', CORTE, '00000002')}?")
    correr(escenario)


def test_el_put_tardio_de_una_reserva_vieja_no_pisa_el_clip_de_la_nueva():
    async def escenario(voces, piezas, s3, reloj):
        nonces = iter(["00000001", "00000002"])
        voces._nonce = lambda: next(nonces)
        vieja, nueva = clave_de(1, "Rock", CORTE, "00000001"), clave_de(1, "Rock", CORTE, "00000002")
        reservar(voces, reloj, quien=10, receptor=100)
        subir(voces)
        reloj.t += 181
        reservar(voces, reloj, inicio=T0 + 600, quien=11, receptor=200)
        subir(voces, quien=11, receptor=200)
        s3.subir(nueva, 3000)                                        # la PC nueva sube su clip y avisa
        voz = await lista(voces, 1, "Rock", CORTE, 11, T0 + 600, 3.0, [], receptor=200)
        assert voz["clave"] == nueva
        s3.subir(vieja, 4000)                                        # el PUT tardío de la PC vieja: otro objeto
        assert s3.objetos[nueva] == 3000 and s3.objetos[vieja] == 4000
        assert [v["clave"] for v in voces.vigentes(1, "Rock")] == [nueva]
        # el barrido de huérfanos borra el viejo (no es de ninguna reserva ni voz) y deja el de la voz
        reloj.t += 120
        await voces.barrer_huerfanos()
        assert vieja not in s3.objetos and s3.objetos[nueva] == 3000
        # la bajada y la limpieza usan la clave guardada
        assert voces.bajada(nueva) is not None and voces.bajada(vieja) is None
    correr(escenario)


def test_la_clave_pide_un_nonce_de_8_hex():
    for mal in ("", "0badc0d", "0badc0dee", "0BADC0DE", None, 5):
        with pytest.raises(ValueError):
            clave_de(1, "Rock", CORTE, mal)


# --- renovar ---

def test_la_misma_pc_que_vuelve_a_pedir_recibe_su_reserva_sin_extenderla():
    async def escenario(voces, piezas, s3, reloj):
        primera = reservar(voces, reloj, quien=10, receptor=100, destino="spotify:track:" + "a" * 22)
        reloj.t = T0 + 100
        # el reintento trae otro `inicio_tema` y otro `destino`: se queda con los de la primera
        otra = reservar(voces, reloj, inicio=T0 + 5000, quien=10, receptor=100, destino="otro")
        assert otra == primera and otra["vence"] == T0 + 180
        assert len(voces._reservas) == 1
        s3.subir(CLAVE, 4000)
        subir(voces)
        voz = await lista(voces, 1, "Rock", CORTE, 10, T0 + 300, 3.0, [], receptor=100)
        assert voz["inicio_tema"] == T0 + 300 and voz["destino"] == "spotify:track:" + "a" * 22
    correr(escenario)


def test_una_reserva_no_se_mantiene_mas_alla_del_primer_vence():
    async def escenario(voces, piezas, s3, reloj):
        primera = reservar(voces, reloj, inicio=T0 + 2000, quien=10, receptor=100)
        for t in (T0 + 60, T0 + 120, T0 + 179):
            reloj.t = t
            assert reservar(voces, reloj, inicio=T0 + 2000, quien=10, receptor=100)["vence"] == primera["vence"] == T0 + 180
        reloj.t = T0 + 180                                         # ya venció: lo que sigue es una reserva nueva
        nueva = reservar(voces, reloj, inicio=T0 + 2000, quien=10, receptor=100)
        assert nueva["vence"] == T0 + 360
        assert len(voces._horas[10]) == 2                           # las renovaciones no gastan el tope por hora
        # mientras valía, otra PC no podía tomarla: ni renovándola la otra
        assert reservar(voces, reloj, quien=11, receptor=200) == {"ok": False, "estado": "ocupado", "hasta": T0 + 360}
    correr(escenario)


def test_reserva_vencida_la_toma_otro():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        reloj.t += 181
        b = reservar(voces, reloj, inicio=T0 + 400, quien=11, receptor=200)
        assert b["ok"] is True and b["vence"] == reloj.t + 180
        # y el primero, ahora, ya no es el dueño de la reserva
        assert await estado_de(voces, 1, "Rock", CORTE, 10, T0 + 305, 5.0, [], receptor=100) == "vencida"
    correr(escenario)


# --- subir ---

def test_subir_firma_el_tamano_y_el_tipo_por_60_s_y_cuenta_una_clase_a():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        assert subir(voces, tamano=5000) == {"ok": True, "subida": {
            "url": f"https://s3.falso/{CLAVE}?firma=sube&vence=60",
            "encabezados": {"Content-Length": "5000", "Content-Type": "audio/ogg"}}}
        assert s3.subidas == [(CLAVE, 5000)] and piezas.uso_del_mes()["clase_a"] == 1
        assert subir(voces, tamano=MAX_BYTES)["ok"] is True          # justo 512 KB vale
    correr(escenario)


def test_subir_sin_reserva_viva_de_esa_pc_es_vencida():
    async def escenario(voces, piezas, s3, reloj):
        vencida = {"ok": False, "estado": "vencida"}
        assert subir(voces) == vencida                                # nunca reservó
        reservar(voces, reloj, quien=10, receptor=100)
        assert subir(voces, quien=11, receptor=200) == vencida        # es de otra PC
        assert subir(voces, receptor=999) == vencida                  # misma cuenta, otra PC
        assert subir(voces, corte=OTRO) == vencida                    # otro corte
        assert subir(voces, emisora="Jazz") == vencida                # otra emisora
        assert voces.subir(2, "Rock", CORTE, 10, 4000, receptor=100) == vencida     # otra cuenta
        reloj.t += 180
        assert subir(voces) == vencida                                # venció
        assert s3.subidas == [] and piezas.uso_del_mes()["clase_a"] == 0
    correr(escenario)


@pytest.mark.parametrize("tamano", [0, -1, MAX_BYTES + 1, 10 ** 9, True, 5.0, "5000", None])
def test_subir_con_un_tamano_que_no_vale_es_invalida(tamano):
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        assert subir(voces, tamano=tamano) == {"ok": False, "estado": "invalida"}
        assert s3.subidas == [] and piezas.uso_del_mes()["clase_a"] == 0
        assert voces._reservas[(1, "Rock", CORTE)].subidas == 0         # y no gastó un link
    correr(escenario)


def test_subir_con_el_sitio_cortado_no_firma():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        piezas.cortar("a mano")
        assert subir(voces) == {"ok": False, "estado": "cortado"}
        assert s3.subidas == []
        piezas.reanudar()
        assert subir(voces)["ok"] is True
    correr(escenario)


def test_como_mucho_tres_links_de_subida_por_reserva():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        assert [subir(voces)["ok"] for _ in range(MAX_SUBIDAS)] == [True] * 3
        assert subir(voces) == {"ok": False, "estado": "muchas"}
        assert len(s3.subidas) == 3 and piezas.uso_del_mes()["clase_a"] == 3
        # una reserva nueva (la anterior venció) tiene sus tres
        reloj.t += 181
        reservar(voces, reloj, quien=10, receptor=100)
        assert subir(voces)["ok"] is True
    correr(escenario)


# --- lista ---

def test_lista_sin_objeto_no_reparte():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        assert await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 5.0, ["clima"], receptor=100) == ("no_llego", None)
        assert voces.vigentes(1, "Rock") == []
        assert s3.heads == 1 and piezas.uso_del_mes()["clase_b"] == 1
        s3.subir(CLAVE, 5000)                                      # sube después y vuelve a avisar: ahora sí
        estado, voz = await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 5.0, ["clima"], receptor=100)
        assert estado == "ok" and voz is not None
    correr(escenario)


def test_lista_de_quien_no_reservo_no_vale():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 5000)
        for args, campos in [((11,), {"receptor": 200}), ((10,), {"receptor": 999})]:     # otra cuenta, otra PC
            assert await voces.lista(1, "Rock", CORTE, *args, T0 + 300, 5.0, [], **campos) == ("vencida", None)
        assert await estado_de(voces, 1, "Rock", OTRO, 10, T0 + 300, 5.0, [], receptor=100) == "vencida"   # otra reserva
        assert await estado_de(voces, 2, "Rock", CORTE, 10, T0 + 300, 5.0, [], receptor=100) == "vencida"  # otra cuenta
        assert await estado_de(voces, 1, "Jazz", CORTE, 10, T0 + 300, 5.0, [], receptor=100) == "vencida"  # otra emisora
        assert s3.heads == 0                                       # nada de eso gastó una verificación
    correr(escenario)


def test_clip_de_mas_de_512k_no_vale():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, MAX_BYTES + 1)
        assert await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 5.0, [], receptor=100) == ("invalida", None)
        assert CLAVE in s3.borradas and CLAVE not in s3.objetos     # no queda en el bucket
        assert voces.vigentes(1, "Rock") == []
        # y la reserva se perdió: otro puede tomar el corte enseguida
        assert reservar(voces, reloj, quien=11, receptor=200)["ok"] is True
    correr(escenario)


def test_clip_de_justo_512k_vale():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, MAX_BYTES)
        assert await lista(voces, 1, "Rock", CORTE, 10, T0 + 300, 5.0, [], receptor=100) is not None
    correr(escenario)


def test_las_verificaciones_de_una_reserva_son_tres():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        estados = [await estado_de(voces, 1, "Rock", CORTE, 10, T0 + 300, 5.0, [], receptor=100) for _ in range(5)]
        assert estados == ["no_llego"] * MAX_VERIFICACIONES + ["tope"] * 2
        assert s3.heads == 3
    correr(escenario)


def test_un_head_que_falla_por_el_almacenamiento_no_gasta_una_verificacion():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        original = s3.head

        async def roto(clave):
            raise ConnectionError("no contesta")
        s3.head = roto
        for _ in range(MAX_VERIFICACIONES + 2):
            assert await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 5.0, [], receptor=100) == ("no_llego", None)
        assert voces._reservas[(1, "Rock", CORTE)].verificaciones == 0
        s3.head = original
        assert await estado_de(voces, 1, "Rock", CORTE, 10, T0 + 300, 5.0, [], receptor=100) == "ok"
    correr(escenario)


def test_un_head_colgado_se_corta_por_el_timeout():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.frena_head = asyncio.Event()
        assert await asyncio.wait_for(voces.lista(1, "Rock", CORTE, 10, T0 + 300, 5.0, [], receptor=100), 2) == (
            "no_llego", None)
        assert voces._reservas[(1, "Rock", CORTE)].verificaciones == 0
    correr(escenario, S3Lento(), timeout=0.05)


def test_una_voz_lejos_de_su_corte_no_vale():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        for inicio_voz in (T0 + 300 - 121, T0 + 300 + 31, T0 + 5, T0 + 9999):
            assert await voces.lista(1, "Rock", CORTE, 10, inicio_voz, 3.0, [], receptor=100) == ("invalida", None)
        assert s3.heads == 0
        assert await lista(voces, 1, "Rock", CORTE, 10, T0 + 300 - 120, 3.0, [], receptor=100) is not None
    correr(escenario)


def test_lista_guarda_la_voz_y_los_recientes():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100, destino="spotify:track:" + "a" * 22)
        s3.subir(CLAVE, 4000)
        voz = await lista(voces, 1, "Rock", CORTE, 10, T0 + 305.5, 6.25, ["cancion", "clima"], receptor=100,
                          recientes_cantidad=3)
        assert voz == {"corte": CORTE, "inicio_tema": T0 + 300, "inicio_voz": T0 + 305.5, "duracion": 6.25,
                       "destino": "spotify:track:" + "a" * 22, "clave": CLAVE}
        assert voces.vigentes(1, "Rock") == [voz]
        assert voces.vigentes(1, "Jazz") == [] and voces.vigentes(2, "Rock") == []
        assert reservar(voces, reloj, quien=11, receptor=200) == {"ok": False, "estado": "lista"}
        # los recientes se guardan por emisora, recortados a `recientes_cantidad`, y los recibe quien reserva después
        s3.subir(clave_de(1, "Rock", OTRO, NONCE), 100)
        r = reservar(voces, reloj, corte=OTRO, inicio=T0 + 900, quien=11, receptor=200)
        assert r["recientes"] == ["cancion", "clima"]
        await voces.lista(1, "Rock", OTRO, 11, T0 + 905, 3.0, ["dato", "album"], receptor=200, recientes_cantidad=3)
        assert voces.recientes(1, "Rock") == ["clima", "dato", "album"]
        assert voces.recientes(1, "Jazz") == []
    correr(escenario)


def test_una_lista_repetida_de_una_voz_ya_registrada_contesta_ok_sin_duplicar_los_recientes():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        primera = await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 3.0, ["clima"], receptor=100)
        assert primera[0] == "ok" and primera[1] is not None
        heads = s3.heads
        assert await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 3.0, ["clima"], receptor=100) == ("ok", None)
        assert voces.recientes(1, "Rock") == ["clima"] and s3.heads == heads and len(voces.vigentes(1, "Rock")) == 1
        # pero a otra PC no le toca contestar nada
        assert await voces.lista(1, "Rock", CORTE, 11, T0 + 300, 3.0, [], receptor=200) == ("vencida", None)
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
        assert await lista(voces, 1, "Rock", CORTE, 10, T0 + 300, 3.0, [], receptor=100) is not None
        assert reservar(voces, reloj, corte=OTRO, inicio=T0 + 900, quien=10, receptor=100)["ok"] is True
    correr(escenario)


def test_sesenta_reservas_por_hora_por_cuenta_sin_importar_la_emisora():
    async def escenario(voces, piezas, s3, reloj):
        for i in range(RESERVAS_HORA):
            r = voces.reservar(1, f"E{i % 3}", f"{i:016x}", reloj.t + 300, 10, receptor=i)       # tres emisoras
            assert r["ok"] is True, i
            voces.reservar(1, f"E{i % 3}", f"{i:016x}", reloj.t + 300, 10, receptor=i)           # renovar no cuenta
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
                voces.subir(1, "Rock", mal, 10, 100)
        for mal in ("voces/../1/x.opus", f"voces/1/{CORTE}.opus", f"voces/1/{HASH_ROCK}/{CORTE}.opus/x"):
            with pytest.raises(ValueError):
                voces.bajada(mal)
        assert s3.subidas == []
    correr(escenario)


def test_el_mismo_corte_de_otra_emisora_del_mismo_dueno_no_se_bloquea():
    """La clave del objeto y los registros llevan la emisora: el id de otra emisora no bloquea a esta."""
    async def escenario(voces, piezas, s3, reloj):
        assert reservar(voces, reloj, quien=10, receptor=100)["ok"] is True
        jazz = voces.reservar(1, "Jazz", CORTE, reloj.t + 300, 11, receptor=200)
        assert jazz["ok"] is True
        s3.subir(CLAVE, 100)
        s3.subir(clave_de(1, "Jazz", CORTE, NONCE), 100)
        assert await lista(voces, 1, "Rock", CORTE, 10, T0 + 300, 3.0, [], receptor=100) is not None
        # ya hay una voz de Rock con ese id, y Jazz sigue con su reserva
        assert voces.reservar(1, "Jazz", CORTE, reloj.t + 300, 11, receptor=200)["ok"] is True
        assert reservar(voces, reloj, quien=12, receptor=300) == {"ok": False, "estado": "lista"}
        voz_jazz = await lista(voces, 1, "Jazz", CORTE, 11, T0 + 300, 3.0, [], receptor=200)
        assert voz_jazz["clave"] == clave_de(1, "Jazz", CORTE, NONCE) != CLAVE
        assert [v["clave"] for v in voces.vigentes(1, "Rock")] == [CLAVE]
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
        assert await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 3.0, [], receptor=100) == ("no_llego", None)
        assert s3.heads == 0                                        # ni se verifica
        piezas.reanudar()
        voz = await lista(voces, 1, "Rock", CORTE, 10, T0 + 300, 3.0, [], receptor=100)
        piezas.cortar("a mano")
        assert voces.bajada(voz["clave"]) is None and s3.bajadas == []
    correr(escenario)


def test_corte_automatico_por_el_uso_tambien_frena_las_voces():
    async def escenario(voces, piezas, s3, reloj):
        assert reservar(voces, reloj, quien=10, receptor=100)["ok"] is True
        assert subir(voces)["ok"] is True                           # clase A: 1 de 1 (80 %)
        assert reservar(voces, reloj, corte=OTRO, inicio=T0 + 900, quien=10, receptor=101) == {
            "ok": False, "estado": "cortado"}
    correr(escenario, piezas_limite_a=1)


def test_bajada_firma_con_vigencia_hasta_la_voz_y_cuenta():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        voz = await lista(voces, 1, "Rock", CORTE, 10, T0 + 300, 3.0, [], receptor=100)
        antes = piezas.uso_del_mes()
        url = voces.bajada(voz["clave"])
        assert url == f"https://s3.falso/{CLAVE}?firma=baja&vence=420"             # 300 + 120 s
        despues = piezas.uso_del_mes()
        assert despues["clase_b"] == antes["clase_b"] + 1 and despues["salida"] == antes["salida"] + 4000
        reloj.t += 290                                              # faltan 10 s para la voz
        assert voces.bajada(voz["clave"]).endswith("vence=130")
        reloj.t += 100                                              # la voz ya empezó: el link vale lo mínimo
        assert voces.bajada(voz["clave"]).endswith("vence=60")
        assert voces.bajada(clave_de(1, "Rock", OTRO, NONCE)) is None      # lo que no hay, no se firma
    correr(escenario)


def test_la_bajada_vale_600_s_como_mucho():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, inicio=T0 + 3000, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        voz = await lista(voces, 1, "Rock", CORTE, 10, T0 + 2900, 3.0, [], receptor=100)   # empieza dentro de 48 minutos
        assert voces.bajada(voz["clave"]).endswith("vence=600")
        reloj.t = T0 + 2300                                          # faltan 600 s: 720 s con el margen, techo igual
        assert voces.bajada(voz["clave"]).endswith("vence=600")
        reloj.t = T0 + 2500                                          # faltan 400 s: 520 s
        assert voces.bajada(voz["clave"]).endswith("vence=520")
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


# --- soltar ---

def test_soltar_borra_la_reserva_y_lo_que_subio():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        subir(voces)
        s3.subir(CLAVE, 4000)
        await voces.soltar(1, "Rock", CORTE, 11, receptor=200)           # no es suya: no pasa nada
        await voces.soltar(1, "Rock", CORTE, 10, receptor=999)
        assert s3.borradas == [] and reservar(voces, reloj, quien=10, receptor=100)["ok"] is True
        await voces.soltar(1, "Rock", CORTE, 10, receptor=100)
        assert s3.borradas == [CLAVE] and CLAVE not in s3.objetos
        assert reservar(voces, reloj, quien=11, receptor=200)["ok"] is True     # el corte quedó libre
        await voces.soltar(1, "Rock", OTRO, 10, receptor=100)              # lo que no hay, no falla
    correr(escenario)


def test_soltar_sin_haber_firmado_una_subida_no_pide_el_borrado():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        await voces.soltar(1, "Rock", CORTE, 10, receptor=100)
        assert s3.borradas == [] and voces._reservas == {}
    correr(escenario, S3Lento())


def test_soltar_no_toca_una_voz_ya_registrada():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 3.0, [], receptor=100)
        await voces.soltar(1, "Rock", CORTE, 10, receptor=100)
        await voces.soltar_de(100)
        assert s3.borradas == [] and len(voces.vigentes(1, "Rock")) == 1
    correr(escenario)


def test_soltar_de_suelta_todas_las_reservas_de_la_pc_o_las_de_una_emisora():
    async def escenario(voces, piezas, s3, reloj):
        voces.reservar(1, "Rock", CORTE, reloj.t + 300, 10, receptor=100)
        voces.reservar(1, "Jazz", CORTE, reloj.t + 300, 10, receptor=100)
        voces.reservar(1, "Pop", OTRO, reloj.t + 300, 10, receptor=100)
        voces.reservar(1, "Rock", OTRO, reloj.t + 300, 11, receptor=200)
        voces.subir(1, "Jazz", CORTE, 10, 100, receptor=100)
        s3.subir(clave_de(1, "Jazz", CORTE, NONCE), 100)
        await voces.soltar_de(100, 1, "Jazz")
        assert sorted(voces._reservas) == [(1, "Pop", OTRO), (1, "Rock", CORTE), (1, "Rock", OTRO)]
        assert s3.borradas == [clave_de(1, "Jazz", CORTE, NONCE)]
        await voces.soltar_de(100)
        assert list(voces._reservas) == [(1, "Rock", OTRO)]              # la de otra PC queda
        assert s3.borradas == [clave_de(1, "Jazz", CORTE, NONCE)]               # nadie había subido las demás
    correr(escenario)


# --- la limpieza ---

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


def vencidas_con_objeto(voces, s3, reloj, cuantas=3):
    """`cuantas` reservas ya vencidas, cada una con su objeto subido."""
    for i in range(cuantas):
        corte = f"{i:016x}"
        voces.reservar(1, "Rock", corte, reloj.t + 300, 10, receptor=i)
        s3.subir(clave_de(1, "Rock", corte, NONCE), 100)
    reloj.t += 181


def test_un_borrado_colgado_no_traba_el_barrido(caplog):
    async def escenario(voces, piezas, s3, reloj):
        vencidas_con_objeto(voces, s3, reloj)
        s3.cuelga_borrar = True
        with caplog.at_level(logging.WARNING, logger="cassette_relay.voces"):
            await asyncio.wait_for(voces.barrer(), 5)
        assert len(s3.pedidos_de_borrado) == 3                      # lo intentó con cada una
        assert len(voces._reservas) == 3                            # y quedan para la próxima
        assert len([r for r in caplog.records if "no se pudo borrar" in r.getMessage()]) == 3
        assert "TimeoutError" in caplog.text
        s3.cuelga_borrar = False
        await voces.barrer()
        assert voces._reservas == {} and s3.objetos == {}
    correr(escenario, S3Lento(), timeout=0.05)


def test_un_borrado_colgado_no_traba_borrar_todo_ni_el_barrido_de_huerfanos():
    async def escenario(voces, piezas, s3, reloj):
        for i in range(3):
            s3.objetos[f"voces/1/{'0' * 16}/{i:016x}.opus"] = 5
        s3.cuelga_borrar = True
        await asyncio.wait_for(voces.borrar_todo(), 5)
        await asyncio.wait_for(voces.barrer_huerfanos(), 5)
        assert len(s3.pedidos_de_borrado) == 6 and len(s3.objetos) == 3
    correr(escenario, S3Lento(), timeout=0.05)


def test_un_listado_colgado_hace_fallar_el_barrido_y_se_reintenta():
    async def escenario(voces, piezas, s3, reloj):
        s3.frena_listar = asyncio.Event()
        for barrido in (voces.borrar_todo(), voces.barrer_huerfanos()):
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(barrido, 5)
    correr(escenario, S3Lento(), timeout=0.05)


def test_al_arrancar_se_borra_todo_voces():
    async def escenario(voces, piezas, s3, reloj):
        viejo, de_otra_cuenta = f"voces/1/{'1' * 16}/{'1' * 16}.opus", f"voces/2/{'2' * 16}/{'2' * 16}.opus"
        nuevo = f"voces/1/{'3' * 16}/{'3' * 16}.opus"
        s3.objetos.update({viejo: 5, de_otra_cuenta: 6, "temas/1/x.opus": 7})
        s3.modificados[de_otra_cuenta] = reloj.t - 5
        reservar(voces, reloj, corte=OTRO, quien=10, receptor=100)
        s3.subir(clave_de(1, "Rock", OTRO, NONCE), 100)                    # una reserva de ahora: se respeta
        s3.modificados[nuevo] = reloj.t + 5
        s3.objetos[nuevo] = 9                                       # subida mientras se limpiaba: se respeta
        await voces.borrar_todo()
        assert sorted(s3.objetos) == sorted(["temas/1/x.opus", nuevo, clave_de(1, "Rock", OTRO, NONCE)])
        assert piezas.uso_del_mes()["clase_c"] == 1                 # el listado cuenta
    correr(escenario)


def test_limpiar_borra_todo_y_despues_barre():
    async def escenario(voces, piezas, s3, reloj):
        s3.objetos["voces/1/" + "0" * 16 + "/" + "1" * 16 + ".opus"] = 5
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
        s3.objetos["voces/1/" + "0" * 16 + "/" + "1" * 16 + ".opus"] = 5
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


# --- los huérfanos ---

def test_un_objeto_que_sube_despues_de_borrada_su_reserva_se_borra_en_un_ciclo_posterior():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        subir(voces)
        reloj.t += 181
        await voces.barrer()                                        # la reserva vencida se borra y nada había subido
        assert voces._reservas == {}
        s3.borradas.clear()
        s3.subir(CLAVE, 4000)                                       # y la PC sube igual, con su link todavía vivo
        s3.modificados[CLAVE] = reloj.t
        await voces.barrer()
        await voces.barrer_huerfanos()
        assert CLAVE in s3.objetos                                  # recién subido: puede estar subiéndose todavía
        reloj.t += 59
        await voces.barrer_huerfanos()
        assert CLAVE in s3.objetos
        reloj.t += 2
        await voces.barrer_huerfanos()
        assert CLAVE not in s3.objetos and s3.borradas == [CLAVE]
        assert piezas.uso_del_mes()["clase_c"] == 3                 # cada listado cuenta
    correr(escenario)


def test_el_barrido_de_huerfanos_respeta_reservas_vigentes_y_voces():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        registrada = clave_de(1, "Rock", OTRO, NONCE)
        voces.reservar(1, "Rock", OTRO, reloj.t + 300, 11, receptor=200)
        s3.subir(registrada, 100)
        await voces.lista(1, "Rock", OTRO, 11, T0 + 300, 3.0, [], receptor=200)
        ajeno = f"voces/9/{'0' * 16}/{'c' * 16}.opus"
        s3.objetos[ajeno] = 10                                      # de nadie, viejísimo (sin fecha)
        await voces.barrer_huerfanos()
        assert s3.borradas == [ajeno]
        assert CLAVE in s3.objetos and registrada in s3.objetos
        reloj.t += 181                                              # vence la reserva: ahora el objeto es de nadie
        await voces.barrer_huerfanos()
        assert CLAVE not in s3.objetos and registrada in s3.objetos
    correr(escenario)


def test_el_barrido_de_huerfanos_mira_la_pertenencia_despues_de_esperar_el_listado():
    async def escenario(voces, piezas, s3, reloj):
        s3.objetos[CLAVE] = 100                                     # viejo y de nadie... cuando se lista
        s3.frena_listar = asyncio.Event()
        barrido = asyncio.create_task(voces.barrer_huerfanos())
        await asyncio.sleep(0.01)
        reservar(voces, reloj, quien=10, receptor=100)             # mientras tanto, alguien lo reserva
        s3.frena_listar.set()
        await barrido
        assert CLAVE in s3.objetos and s3.pedidos_de_borrado == []
    correr(escenario, S3Lento())


def test_limpiar_barre_huerfanos_cada_cinco_minutos():
    async def escenario(voces, piezas, s3, reloj):
        assert HUERFANOS == 300
        tarea = asyncio.create_task(voces.limpiar(cada=0.01))
        await asyncio.sleep(0.05)
        s3.objetos[CLAVE] = 100                                     # aparece después de arrancar, de nadie
        s3.modificados[CLAVE] = reloj.t - 1000
        await asyncio.sleep(0.05)
        assert CLAVE in s3.objetos                                  # todavía no toca el barrido
        reloj.t += 301
        for _ in range(100):
            await asyncio.sleep(0.01)
            if CLAVE not in s3.objetos:
                break
        assert CLAVE not in s3.objetos
        tarea.cancel()
    correr(escenario)


# --- la carrera entre `lista` y `barrer` ---

def test_lista_cuya_reserva_vence_durante_el_head_no_registra_una_voz_que_se_borra():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        reloj.t = T0 + 170
        s3.frena_head = asyncio.Event()
        entrega = asyncio.create_task(voces.lista(1, "Rock", CORTE, 10, T0 + 300, 3.0, [], receptor=100))
        await asyncio.sleep(0.01)                                   # el HEAD está en el aire
        reloj.t = T0 + 181                                          # la reserva venció
        s3.frena_borrar = asyncio.Event()
        barrido = asyncio.create_task(voces.barrer())               # empieza a borrar el objeto y espera
        await asyncio.sleep(0.01)
        s3.frena_head.set()                                         # el HEAD todavía lo veía
        assert await entrega == ("vencida", None)
        s3.frena_borrar.set()
        await barrido
        assert CLAVE not in s3.objetos and s3.borradas == [CLAVE]
        assert voces.vigentes(1, "Rock") == [] and voces._voces == {} and voces._reservas == {}
        assert voces.bajada(CLAVE) is None
    correr(escenario, S3Lento())


def test_lista_de_una_reserva_vencida_no_pregunta_ni_registra():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        reloj.t = T0 + 181
        s3.frena_borrar = asyncio.Event()
        barrido = asyncio.create_task(voces.barrer())
        await asyncio.sleep(0.01)                                   # `barrer` está borrando el objeto
        assert await voces.lista(1, "Rock", CORTE, 10, T0 + 300, 3.0, [], receptor=100) == ("vencida", None)
        assert s3.heads == 0
        s3.frena_borrar.set()
        await barrido
        assert voces.vigentes(1, "Rock") == [] and voces._voces == {}
    correr(escenario, S3Lento())


def test_dos_listas_a_la_vez_registran_una_sola_voz():
    async def escenario(voces, piezas, s3, reloj):
        reservar(voces, reloj, quien=10, receptor=100)
        s3.subir(CLAVE, 4000)
        s3.frena_head = asyncio.Event()
        a = asyncio.create_task(voces.lista(1, "Rock", CORTE, 10, T0 + 300, 3.0, ["x"], receptor=100))
        b = asyncio.create_task(voces.lista(1, "Rock", CORTE, 10, T0 + 300, 3.0, ["x"], receptor=100))
        await asyncio.sleep(0.01)
        s3.frena_head.set()
        resultados = sorted([await a, await b], key=lambda r: r[1] is None)
        assert resultados[0][0] == "ok" and resultados[0][1] is not None and resultados[1] == ("ok", None)
        assert voces.recientes(1, "Rock") == ["x"]
    correr(escenario, S3Lento())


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

    def subir(self, ident="s1", usuario="ana", emisora="Rock", corte=ID, tamano=4000, **campos):
        mandar(self.ws, {"tipo": "subir_voz", "id": ident, "usuario": usuario, "emisora": emisora, "corte": corte,
                         "tamano": tamano, **campos})
        return self.recibir("voz_subida")

    def voz_lista(self, ident="v1", usuario="ana", emisora="Rock", corte=ID, inicio_voz=None, duracion=6.5,
                  usados=("clima",), **campos):
        """Avisa que subió la voz y devuelve la respuesta del sitio (`voz_registrada`)."""
        mandar(self.ws, {"tipo": "voz_lista", "id": ident, "usuario": usuario, "emisora": emisora, "corte": corte,
                         "inicio_voz": time.time() + 305 if inicio_voz is None else inicio_voz, "duracion": duracion,
                         "usados": list(usados) if isinstance(usados, tuple) else usados, **campos})
        return self.recibir("voz_registrada")

    def soltar(self, usuario="ana", emisora="Rock", corte=ID):
        mandar(self.ws, {"tipo": "soltar_corte", "usuario": usuario, "emisora": emisora, "corte": corte})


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


def clave_ana(relay, corte=ID, emisora="Rock"):
    """La clave del objeto de la reserva (o de la voz) de ese corte: lleva el nonce que le puso el sitio a la reserva."""
    def buscar():
        llave = (cuenta_id_ana, emisora, corte)
        voces = relay.app[VOCES]
        return (voces._reservas.get(llave) or voces._voces[llave]).clave
    cuenta_id_ana = cuenta_id(relay, "ana")
    return relay.en_loop(buscar)


def reservas(relay):
    return relay.en_loop(lambda: list(relay.app[VOCES]._reservas))


def test_reservar_corte_contesta_sin_link_de_subida(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    inicio = time.time() + 300
    r = pcs["beto"].reservar(ident="7", corte={"inicio_tema": inicio})
    assert r["id"] == "7" and r["ok"] is True and r["recientes"] == []
    assert time.time() + 100 < r["vence"] < time.time() + 181                # hora del sitio: ahora + 180
    assert set(r) == {"tipo", "id", "ok", "recientes", "vence"}               # sin `subida`: se pide con `subir_voz`
    assert s3.subidas == [] and relay.en_loop(lambda: relay.app[PIEZAS].uso_del_mes()["clase_a"]) == 0


def test_reservar_otra_vez_devuelve_la_misma_reserva(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    primera = pcs["beto"].reservar(ident="1")
    segunda = pcs["beto"].reservar(ident="2", corte={"inicio_tema": time.time() + 3000})
    assert segunda == {**primera, "id": "2"}
    assert len(reservas(relay)) == 1


def test_subir_voz_contesta_con_el_link_de_subida(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["beto"].reservar()
    r = pcs["beto"].subir(ident="9", tamano=5000)
    clave = clave_ana(relay)
    assert r == {"tipo": "voz_subida", "id": "9", "ok": True, "subida": {
        "url": f"https://s3.falso/{clave}?firma=sube&vence=60",
        "encabezados": {"Content-Length": "5000", "Content-Type": "audio/ogg"}}}
    assert s3.subidas == [(clave, 5000)]
    assert relay.en_loop(lambda: relay.app[PIEZAS].uso_del_mes()["clase_a"]) == 1


def test_subir_voz_estados(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["ceci"].sintonizar("ana", "Rock")
    assert pcs["beto"].subir() == {"tipo": "voz_subida", "id": "s1", "ok": False, "estado": "vencida"}   # sin reserva
    pcs["beto"].reservar()
    assert pcs["ceci"].subir()["estado"] == "vencida"                                  # la reserva es de Beto
    for tamano in (0, -5, 512 * 1024 + 1, True, "5", None, 1.5):
        assert pcs["beto"].subir(tamano=tamano)["estado"] == "invalida", tamano
    for malo in ({"corte": "A" * 16}, {"corte": 5}, {"usuario": 5}, {"emisora": None}, {"emisora": "x" * 101}):
        assert pcs["beto"].subir(**malo)["estado"] == "invalida", malo
    assert s3.subidas == []
    relay.en_loop(lambda: relay.app[PIEZAS].cortar("a mano"))
    assert pcs["beto"].subir()["estado"] == "cortado"
    relay.en_loop(lambda: relay.app[PIEZAS].reanudar())
    assert [pcs["beto"].subir(ident=str(i))["ok"] for i in range(4)] == [True, True, True, False]
    assert pcs["beto"].subir()["estado"] == "muchas"
    assert len(s3.subidas) == 3


def test_subir_voz_sin_id_no_contesta_y_sin_almacenamiento_dice_sin_voces(mundo):
    relay, pcs = mundo
    mandar(pcs["ana"].ws, {"tipo": "subir_voz", "usuario": "ana", "emisora": "Rock", "corte": ID, "tamano": 5})
    mandar(pcs["ana"].ws, {"tipo": "subir_voz", "id": "x", "usuario": "ana", "emisora": "Rock", "corte": ID, "tamano": 5})
    assert pcs["ana"].recibir("voz_subida")["id"] == "x"                  # la de antes se ignoró
    r = RelayEnHilo(**AJUSTES_RAPIDOS)
    try:
        ana = Pc(r, registrar(r, "ana"))
        assert ana.subir() == {"tipo": "voz_subida", "id": "s1", "ok": False, "estado": "sin_voces"}
        assert ana.voz_lista() == {"tipo": "voz_registrada", "id": "v1", "ok": False, "estado": "sin_voces"}
        ana.ws.close()
    finally:
        r.cerrar()


def test_primero_reserva_segundo_ocupado_por_el_protocolo(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["ceci"].sintonizar("ana", "Rock")
    primero = pcs["beto"].reservar()
    segundo = pcs["ceci"].reservar(ident="2")
    assert primero["ok"] is True
    assert segundo == {"tipo": "corte_reservado", "id": "2", "ok": False, "estado": "ocupado", "hasta": primero["vence"]}
    assert len(reservas(relay)) == 1


def test_el_dueno_reserva_sin_estar_sintonizado(mundo):
    relay, pcs = mundo
    assert pcs["ana"].reservar()["ok"] is True


def test_no_sintonizado_no_reserva(mundo, s3):
    relay, pcs = mundo
    assert pcs["beto"].reservar() == {"tipo": "corte_reservado", "id": "1", "ok": False, "estado": "no_sintonizado"}
    pcs["beto"].sintonizar("ana", "Jazz")                               # otra emisora de la misma cadena
    assert pcs["beto"].reservar()["estado"] == "no_sintonizado"
    pcs["beto"].apagar("ana", "Rock")                                   # sintonizado pero con la radio apagada: igual figura
    assert reservas(relay) == []


def test_una_emisora_sin_dj_no_tiene_voces(mundo, s3):
    """El validador de la cadena exige el `dj`, pero un catálogo guardado sin él (de antes) no tiene voces."""
    relay, pcs = mundo
    cadenas = relay.app[CADENAS]
    original = cadenas.catalogo_de

    def sin_dj_en_rock(cuenta_id, nombre):
        catalogo = original(cuenta_id, nombre)
        return {k: v for k, v in catalogo.items() if k != "dj"} if nombre == "Rock" and catalogo else catalogo
    cadenas.catalogo_de = sin_dj_en_rock
    pcs["beto"].sintonizar("ana", "Rock")
    assert pcs["ana"].reservar() == {"tipo": "corte_reservado", "id": "1", "ok": False, "estado": "sin_dj"}
    assert pcs["beto"].reservar(ident="2")["estado"] == "sin_dj"
    assert pcs["ana"].reservar(ident="3", emisora="Jazz")["ok"] is True       # las otras siguen
    assert len(reservas(relay)) == 1


def test_extra_solo_del_dueno(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    assert pcs["beto"].reservar(corte={"extra": True}) == {"tipo": "corte_reservado", "id": "1", "ok": False,
                                                           "estado": "solo_dueno"}
    assert reservas(relay) == []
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
    assert reservas(relay) == []


def test_corte_de_algo_que_no_existe(mundo, s3):
    relay, pcs = mundo
    assert pcs["ana"].reservar(emisora="Nada")["estado"] == "no_existe"
    assert pcs["ana"].reservar(usuario="nadie")["estado"] == "no_existe"
    assert reservas(relay) == []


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


def test_muchos_pedidos_de_voces_por_minuto_de_una_pc():
    """Reservar, subir, avisar y soltar cuentan juntos en un tope por minuto aparte del de la agenda (mismo límite)."""
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3=S3Falso(), max_operaciones_minuto=3)
    try:
        ana = Pc(r, registrar(r, "ana"))
        mandar(ana.ws, cadena("v1", emisora("Rock")))
        assert esperar(lambda: r.en_loop(lambda: r.app[CADENAS].nombres_de(r.app[CUENTAS].por_usuario("ana").id)) == ["Rock"])
        respuestas = [ana.reservar(ident=str(i), corte={"id": f"{i:016x}"}) for i in range(3)]
        assert [x.get("estado") for x in respuestas] == [None, "ocupado", "ocupado"]
        assert ana.reservar(ident="3")["estado"] == "muchas"
        assert ana.subir()["estado"] == "muchas"
        assert ana.voz_lista()["estado"] == "muchas"
        ana.ws.close()
    finally:
        r.cerrar()


def test_el_tope_de_voces_es_aparte_del_de_la_agenda():
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3=S3Falso(), max_operaciones_minuto=2)
    try:
        ana = Pc(r, registrar(r, "ana"))
        mandar(ana.ws, cadena("v1", emisora("Rock")))
        assert esperar(lambda: r.en_loop(lambda: r.app[CADENAS].nombres_de(r.app[CUENTAS].por_usuario("ana").id)) == ["Rock"])
        for i in range(2):                                              # gasta el tope de la agenda
            mandar(ana.ws, {"tipo": "operacion", "id": f"o{i}", "op": "saltar", "usuario": "ana", "emisora": "Rock",
                            "en": time.time()})
            ana.recibir("operacion_hecha")
        assert ana.reservar()["ok"] is True                             # y las voces siguen con el suyo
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
    """`quien` reserva el corte, pide el link, sube el clip y avisa. Devuelve la respuesta a su `voz_lista`."""
    r = pcs[quien].reservar()
    assert r["ok"] is True, r
    assert pcs[quien].subir(tamano=tamano)["ok"] is True
    s3.subir(clave_ana(relay), tamano)
    return pcs[quien].voz_lista(**campos)


def test_voz_se_reparte_a_sintonizados_y_dueno(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["ceci"].sintonizar("ana", "Rock")
    pcs["dani"].sintonizar("ana", "Jazz")                               # no oye esta emisora
    inicio_tema, inicio_voz = time.time() + 300, time.time() + 296
    r = pcs["beto"].reservar(corte={"inicio_tema": inicio_tema})
    assert r["ok"] is True
    assert pcs["beto"].subir(tamano=4000)["ok"] is True
    s3.subir(clave_ana(relay), 4000)
    registrada = pcs["beto"].voz_lista(ident="v7", inicio_voz=inicio_voz, duracion=6.5, usados=["cancion", "clima"])
    assert registrada == {"tipo": "voz_registrada", "id": "v7", "ok": True, "estado": "ok"}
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


def pedir_voces(pc, ident="p1", usuario="ana", emisora="Rock", **campos):
    mandar(pc.ws, {"tipo": "pedir_voces", "id": ident, "usuario": usuario, "emisora": emisora, **campos})
    return pc.recibir("voces")


def test_pedir_voces_trae_las_vigentes_con_su_link_al_oyente_y_al_dueno(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["ceci"].sintonizar("ana", "Rock")
    assert pedir_voces(pcs["ceci"]) == {"tipo": "voces", "id": "p1", "ok": True, "estado": "ok", "voces": []}
    inicio_tema = time.time() + 300
    r = pcs["beto"].reservar(corte={"inicio_tema": inicio_tema})
    assert r["ok"] is True and pcs["beto"].subir(tamano=4000)["ok"] is True
    s3.subir(clave_ana(relay), 4000)
    assert pcs["beto"].voz_lista(inicio_voz=inicio_tema - 4, duracion=6.5)["ok"] is True
    for quien in ("ceci", "ana"):                        # el sintonizado y el dueño (que no la sintoniza)
        r = pedir_voces(pcs[quien], ident="p2")
        assert r["ok"] is True and r["id"] == "p2" and len(r["voces"]) == 1
        voz = r["voces"][0]
        assert (voz["corte"], voz["inicio_tema"], voz["duracion"], voz["destino"]) == (ID, inicio_tema, 6.5, URI)
        assert voz["url"].startswith(f"https://s3.falso/{clave_ana(relay)}?firma=baja&vence=")


def test_pedir_voces_de_quien_no_esta_sintonizado_ni_es_el_dueno_no_vale(mundo, s3):
    relay, pcs = mundo
    pcs["dani"].sintonizar("ana", "Jazz")
    assert pedir_voces(pcs["dani"]) == {"tipo": "voces", "id": "p1", "ok": False, "estado": "no_sintonizado"}
    assert pedir_voces(pcs["ana"], emisora="Nada")["estado"] == "no_existe"
    assert pedir_voces(pcs["ana"], usuario="nadie")["estado"] == "no_existe"
    assert pedir_voces(pcs["ana"], emisora=5)["estado"] == "invalido"


def test_pedir_voces_sin_id_no_contesta_y_sin_almacenamiento_dice_sin_voces(mundo):
    relay, pcs = mundo
    mandar(pcs["ana"].ws, {"tipo": "pedir_voces", "usuario": "ana", "emisora": "Rock"})
    mandar(pcs["ana"].ws, {"tipo": "pedir_voces", "id": "x", "usuario": "ana", "emisora": "Rock"})
    assert pcs["ana"].recibir("voces")["id"] == "x"
    r = RelayEnHilo(**AJUSTES_RAPIDOS)
    try:
        ana = Pc(r, registrar(r, "ana"))
        assert pedir_voces(ana) == {"tipo": "voces", "id": "p1", "ok": False, "estado": "sin_voces"}
        ana.ws.close()
    finally:
        r.cerrar()


def test_pedir_voces_cuenta_para_el_tope_de_voces():
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3=S3Falso(), max_operaciones_minuto=2)
    try:
        ana = Pc(r, registrar(r, "ana"))
        mandar(ana.ws, cadena("v1", emisora("Rock")))
        assert esperar(lambda: r.en_loop(lambda: r.app[CADENAS].nombres_de(r.app[CUENTAS].por_usuario("ana").id)) == ["Rock"])
        assert [pedir_voces(ana, ident=str(i))["ok"] for i in range(2)] == [True, True]
        assert pedir_voces(ana, ident="3")["estado"] == "muchas"
        ana.ws.close()
    finally:
        r.cerrar()


def test_voz_lista_repetida_contesta_ok_sin_repartir_ni_duplicar_recientes(mundo, s3):
    relay, pcs = mundo
    for n in ("beto", "ceci"):
        pcs[n].sintonizar("ana", "Rock")
    assert entregar(relay, s3, pcs, usados=["cancion", "clima"])["estado"] == "ok"
    pcs["ceci"].recibir("voz")
    pcs["ana"].recibir("voz")
    assert pcs["beto"].voz_lista(ident="v2", usados=["cancion", "clima"]) == {
        "tipo": "voz_registrada", "id": "v2", "ok": True, "estado": "ok"}
    nada(pcs["ceci"].ws, "voz")
    r = pcs["ceci"].reservar(ident="2", corte={"id": "f" * 16, "inicio_tema": time.time() + 900})
    assert r["recientes"] == ["cancion", "clima"]
    assert pcs["ceci"].voz_lista(ident="v3")["estado"] == "vencida"      # otra PC no tiene por qué saberlo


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
    assert pcs["beto"].voz_lista() == {"tipo": "voz_registrada", "id": "v1", "ok": False, "estado": "no_llego"}
    nada(pcs["ceci"].ws, "voz")
    s3.subir(clave_ana(relay), 4000)
    assert pcs["beto"].voz_lista(ident="v2")["ok"] is True                # ahora sí
    assert pcs["ceci"].recibir("voz")["corte"] == ID


def test_tres_verificaciones_y_despues_tope(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["beto"].reservar()
    assert [pcs["beto"].voz_lista(ident=str(i))["estado"] for i in range(5)] == ["no_llego"] * 3 + ["tope"] * 2
    assert s3.heads == 3


def test_clip_de_mas_de_512k_no_reparte(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["ceci"].sintonizar("ana", "Rock")
    pcs["beto"].reservar()
    s3.subir(clave_ana(relay), 512 * 1024 + 1)                          # subió más de lo que dijo (o no pidió el link)
    assert pcs["beto"].voz_lista() == {"tipo": "voz_registrada", "id": "v1", "ok": False, "estado": "invalida"}
    nada(pcs["ceci"].ws, "voz")
    assert s3.objetos == {}


def test_voz_lista_de_otra_pc_no_vale(mundo, s3):
    relay, pcs = mundo
    for n in ("beto", "ceci"):
        pcs[n].sintonizar("ana", "Rock")
    pcs["beto"].reservar()
    s3.subir(clave_ana(relay), 4000)
    assert pcs["ceci"].voz_lista()["estado"] == "vencida"               # no reservó ella
    nada(pcs["ana"].ws, "voz")
    assert s3.heads == 0


@pytest.mark.parametrize("campos", [
    {"corte": "A" * 16}, {"corte": "../x"}, {"corte": 5}, {"inicio_voz": float("nan")}, {"inicio_voz": "ya"},
    {"duracion": 0}, {"duracion": -1}, {"duracion": 500}, {"duracion": True}, {"usados": "clima"},
    {"usados": ["x"] * 21}, {"usados": [5]}, {"usados": ["x" * 41]}, {"usados": [""]}, {"usuario": 5}, {"emisora": None}])
def test_voz_lista_invalida(mundo, s3, campos):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["beto"].reservar()
    s3.subir(clave_ana(relay), 4000)
    assert pcs["beto"].voz_lista(**campos) == {"tipo": "voz_registrada", "id": "v1", "ok": False, "estado": "invalida"}
    nada(pcs["ana"].ws, "voz")
    assert s3.heads == 0


def test_voz_lista_con_el_inicio_lejos_del_corte_es_invalida(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["beto"].reservar()
    s3.subir(clave_ana(relay), 4000)
    assert pcs["beto"].voz_lista(inicio_voz=5)["estado"] == "invalida"
    assert s3.heads == 0


def test_voz_lista_sin_id_no_contesta(mundo, s3):
    relay, pcs = mundo
    pcs["ana"].reservar()
    mandar(pcs["ana"].ws, {"tipo": "voz_lista", "usuario": "ana", "emisora": "Rock", "corte": ID,
                           "inicio_voz": time.time() + 305, "duracion": 5, "usados": []})
    assert pcs["ana"].voz_lista(ident="x")["id"] == "x"                  # y la de antes no dejó una respuesta suelta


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
    assert pcs["beto"].voz_lista(inicio_voz=inicio_tema - 4)["ok"] is True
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
    assert pcs["ana"].voz_lista(inicio_voz=inicio - 2)["ok"] is True
    pcs["beto"].sintonizar("ana", "Rock")
    mandar(pcs["beto"].ws, {"tipo": "pedir_emisora", "id": "e1", "usuario": "ana", "emisora": "Rock"})
    assert pcs["beto"].recibir("emisora")["voces"][0]["destino"] == "spotify:track:" + "p" * 22


def test_la_misma_id_en_dos_emisoras_del_dueno_son_dos_cortes(mundo, s3):
    relay, pcs = mundo
    assert pcs["ana"].reservar(emisora="Rock")["ok"] is True
    assert pcs["ana"].reservar(ident="2", emisora="Jazz")["ok"] is True
    assert pcs["beto"].reservar(ident="3", emisora="Jazz")["estado"] == "no_sintonizado"
    assert len(reservas(relay)) == 2 and clave_ana(relay) != clave_ana(relay, emisora="Jazz")


# --- soltar una reserva ---

def test_soltar_corte_libera_la_reserva_y_borra_lo_subido(mundo, s3):
    relay, pcs = mundo
    for n in ("beto", "ceci"):
        pcs[n].sintonizar("ana", "Rock")
    pcs["beto"].reservar()
    assert pcs["beto"].subir()["ok"] is True
    s3.subir(clave_ana(relay), 4000)
    pcs["ceci"].soltar()                                                # no es suya: no pasa nada
    assert pcs["ceci"].reservar(ident="2")["estado"] == "ocupado"
    pcs["beto"].soltar()                                                # sin respuesta
    assert esperar(lambda: s3.objetos == {} and reservas(relay) == [])
    assert pcs["ceci"].reservar(ident="3")["ok"] is True
    nada(pcs["beto"].ws, "corte_reservado")


def test_soltar_corte_mal_formado_se_ignora(mundo, s3):
    relay, pcs = mundo
    pcs["ana"].reservar()
    pcs["ana"].soltar(corte="A" * 16)
    pcs["ana"].soltar(usuario=5)
    pcs["ana"].soltar(emisora="Nada")
    mandar(pcs["ana"].ws, {"tipo": "soltar_corte"})
    assert pcs["ana"].reservar(ident="2")["ok"] is True                 # sigue siendo suya
    assert len(reservas(relay)) == 1


def test_al_desconectarse_la_pc_se_sueltan_todas_sus_reservas(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["ceci"].sintonizar("ana", "Rock")
    pcs["beto"].reservar()
    pcs["beto"].subir()
    s3.subir(clave_ana(relay), 4000)
    assert pcs["ana"].reservar(ident="2", emisora="Jazz")["ok"] is True
    pcs["beto"].ws.close()
    assert esperar(lambda: s3.objetos == {} and len(reservas(relay)) == 1)
    assert pcs["ceci"].reservar(ident="3")["ok"] is True


def test_al_cambiar_de_emisora_se_sueltan_las_reservas_de_la_anterior(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["beto"].reservar()
    pcs["beto"].subir()
    s3.subir(clave_ana(relay), 4000)
    pcs["beto"].sintonizar("ana", "Jazz")
    assert esperar(lambda: s3.objetos == {} and reservas(relay) == [])
    assert pcs["ceci"].reservar(ident="2")["estado"] == "no_sintonizado"
    pcs["ceci"].sintonizar("ana", "Rock")
    assert pcs["ceci"].reservar(ident="3")["ok"] is True


def test_un_estado_que_no_cambia_la_sintonia_no_suelta_nada(mundo, s3):
    relay, pcs = mundo
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["beto"].reservar()
    pcs["beto"].sintonizar("ana", "Rock")
    pcs["beto"].apagar("ana", "Rock")
    time.sleep(0.2)
    assert len(reservas(relay)) == 1


def test_las_voces_se_pierden_al_reiniciar_y_se_borran_de_r2():
    s3 = S3Falso()
    s3.objetos["voces/1/" + "0" * 16 + "/" + "9" * 16 + ".opus"] = 5000
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3=s3)
    try:
        assert esperar(lambda: not s3.objetos)
        assert r.en_loop(lambda: r.app[PIEZAS].uso_del_mes()["clase_c"]) >= 1
    finally:
        r.cerrar()
