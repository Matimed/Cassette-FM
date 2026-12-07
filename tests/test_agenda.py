import json
import os
import subprocess
import sys
from itertools import islice
from pathlib import Path

import pytest

from cassette_fm.agenda import EPOCA, orden_ciclo, secuencia
from cassette_fm.biblioteca import Estacion, Pista


def estacion(duraciones, nombre="E"):
    return Estacion(nombre, tuple(
        Pista(Path(f"/m/{i}.mp3"), d, f"t{i}") for i, d in enumerate(duraciones)))


E = estacion([100, 200, 150, 120, 80])
L = sum(p.duracion for p in E.pistas)


def test_en_la_epoca_suena_la_primera_del_ciclo_0_desde_cero():
    pista, desde = next(secuencia(E, EPOCA))
    assert pista == orden_ciclo(E, 0)[0]
    assert desde == pytest.approx(0.0)


def test_desplazamiento_dentro_de_la_segunda_pista():
    o = orden_ciclo(E, 0)
    pista, desde = next(secuencia(E, EPOCA + o[0].duracion + 10))
    assert pista == o[1]
    assert desde == pytest.approx(10.0)


def test_ciclo_siguiente():
    pista, desde = next(secuencia(E, EPOCA + L + 5))
    assert pista == orden_ciclo(E, 1)[0]
    assert desde == pytest.approx(5.0)


def test_instante_anterior_a_la_epoca():
    ultima = orden_ciclo(E, -1)[-1]
    pista, desde = next(secuencia(E, EPOCA - 1))
    assert pista == ultima
    assert desde == pytest.approx(ultima.duracion - 1)


def test_siguientes_arrancan_en_cero_y_cruzan_ciclo():
    o0, o1, o2 = (orden_ciclo(E, k) for k in range(3))
    obtenido = list(islice(secuencia(E, EPOCA + L - 1), 7))
    esperado = [(o0[-1], o0[-1].duracion - 1)] + [(p, 0.0) for p in o1] + [(o2[0], 0.0)]
    assert [p for p, _ in obtenido] == [p for p, _ in esperado]
    assert [d for _, d in obtenido] == pytest.approx([d for _, d in esperado])


def test_orden_ciclo_es_permutacion():
    assert sorted(orden_ciclo(E, 7), key=lambda p: str(p.ruta)) == sorted(
        E.pistas, key=lambda p: str(p.ruta))


def test_independiente_del_orden_de_entrada():
    desordenada = Estacion(E.nombre, tuple(reversed(E.pistas)))
    assert orden_ciclo(desordenada, 3) == orden_ciclo(E, 3)


def test_determinista_entre_procesos():
    codigo = (
        "from pathlib import Path\n"
        "from cassette_fm.agenda import orden_ciclo\n"
        "from cassette_fm.biblioteca import Estacion, Pista\n"
        "e = Estacion('E', tuple(Pista(Path(f'/m/{i}.mp3'), d, f't{i}')"
        " for i, d in enumerate([100, 200, 150, 120, 80])))\n"
        "print([str(p.ruta) for p in orden_ciclo(e, 5)])\n"
    )
    esperado = str([str(p.ruta) for p in orden_ciclo(E, 5)])
    for semilla in ("1", "2"):
        out = subprocess.run([sys.executable, "-I", "-c", codigo], capture_output=True,
                             text=True, check=True, env={**os.environ, "PYTHONHASHSEED": semilla})
        assert out.stdout.strip() == esperado


@pytest.mark.parametrize("n", [2, 3, 5])
def test_no_repite_tema_en_el_borde_de_ciclo(n):
    e = estacion([60 + i for i in range(n)])
    for k in range(-50, 200):
        assert orden_ciclo(e, k)[-1] != orden_ciclo(e, k + 1)[0]


def test_estacion_de_una_pista():
    e = estacion([100])
    pista, desde = next(secuencia(e, EPOCA + 250))
    assert pista == e.pistas[0]
    assert desde == pytest.approx(50.0)
    assert [p for p, _ in islice(secuencia(e, EPOCA), 3)] == [e.pistas[0]] * 3


def test_estacion_vacia_da_error():
    with pytest.raises(ValueError):
        next(secuencia(Estacion("V", ()), EPOCA))


def test_el_desplazamiento_nunca_es_negativo_en_los_bordes():
    for duraciones in ([123.456, 78.9, 201.3], [100.1, 200.2, 150.3, 99.9, 80.7]):
        e = estacion(duraciones)
        total = sum(p.duracion for p in e.pistas)
        for k in range(1, 3000):
            _, desde = next(secuencia(e, EPOCA + k * total))
            assert desde >= 0.0


# --- transiciones y desfase (Etapa 3) ---

from cassette_fm.agenda import desfase, transiciones  # noqa: E402


def test_transiciones_son_posteriores_y_acumulan_duraciones():
    t = EPOCA + 123.0
    (p, d), (s1, _), (s2, _) = list(islice(secuencia(E, t), 3))
    (u1, ini1), (u2, ini2) = list(islice(transiciones(E, t), 2))
    assert u1 == s1 and u2 == s2
    assert ini1 == pytest.approx(t + (p.duracion - d))
    assert ini2 == pytest.approx(ini1 + s1.duracion)
    assert ini1 > t


def test_transiciones_cruzan_ciclos():
    inicios = [i for _, i in islice(transiciones(E, EPOCA + 5), 12)]
    assert all(b > a for a, b in zip(inicios, inicios[1:]))
    assert len(inicios) == 12


def _inicio_de(estacion, instante, n=0):
    return list(islice(transiciones(estacion, instante), n + 1))[n]


def test_desfase_en_el_inicio_exacto_es_cero():
    pista, inicio = _inicio_de(E, EPOCA + 40)
    assert desfase(E, pista, inicio) == pytest.approx(0.0, abs=1e-6)


def test_desfase_positivo_si_la_agenda_ya_avanzo():
    pista, inicio = _inicio_de(E, EPOCA + 40)
    assert desfase(E, pista, inicio + 3) == pytest.approx(3.0)


def test_desfase_negativo_si_la_real_va_adelantada():
    pista, inicio = _inicio_de(E, EPOCA + 40)
    assert desfase(E, pista, inicio - 2) == pytest.approx(-2.0)


def test_desfase_none_si_no_coincide():
    pista, inicio = _inicio_de(E, EPOCA + 40)
    actual = next(secuencia(E, inicio - 2))[0]
    siguiente2, _ = _inicio_de(E, EPOCA + 40, 1)
    otra = next(p for p in E.pistas if p not in (pista, actual))
    assert desfase(E, otra, inicio - 2) is None


def test_desfase_estacion_de_un_tema_elige_el_menor():
    e = estacion([100])
    assert desfase(e, e.pistas[0], EPOCA + 103) == pytest.approx(3.0)
    assert desfase(e, e.pistas[0], EPOCA + 97) == pytest.approx(-3.0)


# --- pedidos (etapa 7a) ---

from dataclasses import replace as _replace

from cassette_fm.agenda import (HOLGURA_PEDIDO_SEGUNDOS, con_pedido, corrimiento_total, desfase, plegar,
                                plegar_vencidos, transiciones)
from cassette_fm.biblioteca import Pedido

PEDIDO = Pista(None, 180.0, "Pedido", fuente="spotify", uri="spotify:track:pedido")
OTRO = Pista(None, 90.0, "Otro", fuente="spotify", uri="spotify:track:otro")
T0 = EPOCA + 10 * L + 3      # un instante cualquiera


def _borde(e, instante):
    """El epoch en que termina el tema que suena en `instante` (un borde, donde Spotify mete la cola)."""
    pista, desde = next(secuencia(e, instante))
    return instante + pista.duracion - desde


def _primeros(e, instante, n=4):
    return [(p.titulo, round(d, 3)) for p, d in islice(secuencia(e, instante), n)]


def test_sin_pedidos_ni_corrimiento_da_lo_mismo_que_antes():
    e = _replace(E, corrimiento=0.0, pedidos=())
    for t in (EPOCA, T0, T0 + 1234.5):
        assert _primeros(e, t, 8) == _primeros(E, t, 8)


def test_corrimiento_atrasa_la_agenda():
    e = _replace(E, corrimiento=30.0)
    assert _primeros(e, T0, 6) == _primeros(E, T0 - 30, 6)


def test_durante_un_pedido_suena_el_pedido_desde_su_segundo():
    b = _borde(E, T0)
    e = _replace(E, pedidos=(Pedido(PEDIDO, b),))
    pista, desde = next(secuencia(e, b + 42))
    assert pista == PEDIDO and desde == pytest.approx(42.0)


def test_despues_del_pedido_sigue_donde_estaba():
    b = _borde(E, T0)
    lo_que_tocaba = next(secuencia(E, b + 0.001))[0]
    e = _replace(E, pedidos=(Pedido(PEDIDO, b),))
    pista, desde = next(secuencia(e, b + PEDIDO.duracion))
    assert pista == lo_que_tocaba and desde == pytest.approx(0.0, abs=0.01)
    assert [p for p, _ in islice(secuencia(e, b + 1), 3)] == \
        [PEDIDO] + [p for p, _ in islice(secuencia(E, b + 0.001), 2)]


def test_volver_a_mitad_del_pedido_lo_retoma():
    b = _borde(E, T0)
    e = _replace(E, pedidos=(Pedido(PEDIDO, b),))
    pista, desde = next(secuencia(e, b + 100))
    assert pista == PEDIDO and desde == pytest.approx(100.0)


def test_antes_del_pedido_la_agenda_no_cambia():
    b = _borde(E, T0)
    e = _replace(E, pedidos=(Pedido(PEDIDO, b),))
    assert next(secuencia(e, T0)) == next(secuencia(E, T0))


def test_dos_pedidos_seguidos_se_encadenan():
    b = _borde(E, T0)
    e = _replace(E, pedidos=(Pedido(PEDIDO, b), Pedido(OTRO, b + PEDIDO.duracion)))
    siguiente = next(secuencia(E, b + 0.001))[0]
    assert [p for p, _ in islice(secuencia(e, b + 1), 3)] == [PEDIDO, OTRO, siguiente]
    pista, desde = next(secuencia(e, b + PEDIDO.duracion + 10))
    assert pista == OTRO and desde == pytest.approx(10.0)


def test_con_pedido_pliega_el_anterior_con_su_duracion_real():
    b = _borde(E, T0)
    e = con_pedido(E, PEDIDO, b)
    e = con_pedido(e, OTRO, b + 20)            # el primero se salteó a los 20 s
    assert e.corrimiento == pytest.approx(20.0)
    assert e.pedidos == (Pedido(OTRO, b + 20),)
    pista, desde = next(secuencia(e, b + 30))
    assert pista == OTRO and desde == pytest.approx(10.0)


def test_plegar_usa_la_duracion_real():
    b = _borde(E, T0)
    siguiente = next(secuencia(E, b + 0.001))[0]
    e = plegar(con_pedido(E, PEDIDO, b), b + 10)  # salteado a los 10 s: vuelve la agenda
    assert e.pedidos == () and e.corrimiento == pytest.approx(10.0)
    pista, desde = next(secuencia(e, b + 10))
    assert pista == siguiente and desde == pytest.approx(0.0, abs=0.01)


def test_plegar_absorbe_la_demora_de_spotify_hasta_una_holgura():
    b = _borde(E, T0)
    e = plegar(con_pedido(E, PEDIDO, b), b + PEDIDO.duracion + 5)    # cargar el tema siguiente tardó
    assert e.corrimiento == pytest.approx(PEDIDO.duracion + 5)
    e = plegar(con_pedido(E, PEDIDO, b), b + PEDIDO.duracion + 600)  # una pausa larga no corre toda la agenda
    assert e.corrimiento == pytest.approx(PEDIDO.duracion + HOLGURA_PEDIDO_SEGUNDOS)


def test_plegar_vencidos_usa_la_nominal():
    b = _borde(E, T0)
    e = con_pedido(E, PEDIDO, b)
    assert plegar_vencidos(e, b + 100) == e                     # todavía suena
    v = plegar_vencidos(e, b + PEDIDO.duracion + 1)
    assert v.pedidos == () and v.corrimiento == pytest.approx(PEDIDO.duracion)
    t = b + PEDIDO.duracion + 50
    assert _primeros(v, t) == _primeros(e, t)


def test_desfase_del_tema_que_sigue_al_pedido_es_cero():
    b = _borde(E, T0)
    e = con_pedido(E, PEDIDO, b)
    siguiente = next(secuencia(E, b + 0.001))[0]
    assert desfase(e, siguiente, b + PEDIDO.duracion) == pytest.approx(0.0, abs=0.01)
    assert desfase(e, PEDIDO, b + 0.5) == pytest.approx(0.5)


def test_transiciones_incluyen_el_pedido():
    b = _borde(E, T0)
    e = con_pedido(E, PEDIDO, b)
    siguiente = next(secuencia(E, b + 0.001))[0]
    t = list(islice(transiciones(e, b - 5), 2))
    assert t[0][0] == PEDIDO and t[0][1] == pytest.approx(b)
    assert t[1][0] == siguiente and t[1][1] == pytest.approx(b + PEDIDO.duracion)


def test_corrimiento_total_cuenta_los_pedidos_en_curso():
    e = _replace(E, corrimiento=12.0, pedidos=(Pedido(PEDIDO, T0), Pedido(OTRO, T0 + 180)))
    assert corrimiento_total(e) == pytest.approx(12.0 + 180 + 90)


def test_orden_fijo_da_la_misma_secuencia_que_el_dueno():
    # rutas cuyo orden alfabético difiere del de los ids, y duraciones sin representación exacta
    pistas = [Pista(ruta=Path(f"/m/{c}.mp3"), duracion=d, titulo=c)
              for c, d in [("b", 181.1), ("a", 203.37), ("d", 99.99), ("c", 240.0001), ("e", 3.3)]]
    dueno = Estacion("Rock", tuple(pistas))
    base = sorted(pistas, key=lambda p: p.clave)
    ids = ["ff", "00", "7a", "c3", "11"]              # otro orden si se ordenara por clave
    oyente = Estacion("Rock", tuple(Pista(ruta=None, duracion=json.loads(json.dumps(p.duracion)), titulo=p.titulo,
                                          fuente="pieza", id_pieza=i) for p, i in zip(base, ids)), orden_fijo=True)
    for t in (EPOCA + 1, EPOCA + 12_345.6, EPOCA + 9e6 + 0.5):
        a, b = islice(secuencia(dueno, t), 12), islice(secuencia(oyente, t), 12)
        assert [(p.titulo, round(s, 6)) for p, s in a] == [(p.titulo, round(s, 6)) for p, s in b]


def test_la_clave_de_una_pieza_es_su_id():
    assert Pista(ruta=None, duracion=1.0, titulo="x", fuente="pieza", id_pieza="ab" * 16).clave == "ab" * 16


def test_orden_fijo_no_cambia_la_emisora_local():
    # la salida de la versión anterior al cambio (calculada antes de tocar agenda.py) en tres instantes
    pistas = [Pista(ruta=Path(f"/m/{c}.mp3"), duracion=d, titulo=c)
              for c, d in [("b", 181.1), ("a", 203.37), ("d", 99.99), ("c", 240.0001), ("e", 3.3)]]
    e = Estacion("Rock", tuple(pistas))
    esperado = [
        (EPOCA + 1, [('a', 1.0), ('d', 0.0), ('b', 0.0), ('c', 0.0), ('e', 0.0), ('d', 0.0), ('e', 0.0), ('a', 0.0)]),
        (EPOCA + 12_345.6, [('d', 76.9683), ('e', 0.0), ('a', 0.0), ('e', 0.0), ('d', 0.0), ('c', 0.0), ('b', 0.0),
                            ('c', 0.0)]),
        (EPOCA + 9e6 + 0.5, [('c', 31.3434), ('e', 0.0), ('b', 0.0), ('a', 0.0), ('d', 0.0), ('c', 0.0), ('a', 0.0),
                             ('b', 0.0)]),
    ]
    for t, salida in esperado:
        assert [(p.titulo, round(s, 6)) for p, s in islice(secuencia(e, t), 8)] == salida


# --- saltar el tema que suena (etcf) ---

from cassette_fm.agenda import conservar_inicios, empezar_pedido, inicios_por_corregir, saltar  # noqa: E402


def _temas(e, instante, n=3):
    return [p for p, _ in islice(secuencia(e, instante), n)]


@pytest.mark.parametrize("fija", [False, True])
def test_saltar_pasa_al_tema_que_seguia_desde_cero(fija):
    e = _replace(E, orden_fijo=fija)
    ahora = T0
    actual, desde = next(secuencia(e, ahora))
    siguientes = _temas(e, ahora, 4)[1:]
    nueva = saltar(e, ahora)
    pista, d = next(secuencia(nueva, ahora))
    assert pista == siguientes[0] and d == pytest.approx(0.0, abs=0.01)
    assert _temas(nueva, ahora, 3) == siguientes
    assert nueva.pedidos == ()


@pytest.mark.parametrize("fija", [False, True])
def test_saltar_dos_veces_avanza_dos_temas(fija):
    e = _replace(E, orden_fijo=fija)
    esperados = _temas(e, T0, 3)
    dos = saltar(saltar(e, T0), T0 + 5)
    pista, d = next(secuencia(dos, T0 + 5))
    assert pista == esperados[2] and d == pytest.approx(0.0, abs=0.01)


def test_saltar_con_corrimiento_negativo_anda():
    e = _replace(E, corrimiento=-40.0)
    siguiente = _temas(e, T0, 2)[1]
    nueva = saltar(e, T0)
    assert nueva.corrimiento < -40.0
    assert next(secuencia(nueva, T0))[0] == siguiente


def test_saltar_en_el_ultimo_segundo_de_un_tema_apenas_corre_la_agenda():
    b = _borde(E, T0)
    nueva = saltar(E, b - 0.5)
    assert nueva.corrimiento == pytest.approx(-0.5)


def test_saltar_con_un_pedido_sonando_lo_pliega_y_vuelve_la_agenda():
    b = _borde(E, T0)
    e = con_pedido(E, PEDIDO, b)
    iba_a_sonar = next(secuencia(E, b + 0.001))[0]
    nueva = saltar(e, b + 30)
    assert nueva.pedidos == () and nueva.corrimiento == pytest.approx(30.0)
    pista, d = next(secuencia(nueva, b + 30))
    assert pista == iba_a_sonar and d == pytest.approx(0.0, abs=0.01)


def test_saltar_no_toca_los_pedidos_futuros():
    b = _borde(E, T0)
    futuro = Pedido(PEDIDO, b + 500)
    e = _replace(E, pedidos=(futuro,))
    nueva = saltar(e, T0)
    assert nueva.pedidos == (futuro,)
    assert nueva.corrimiento < 0


def test_saltar_pliega_antes_los_pedidos_vencidos():
    b = _borde(E, T0)
    e = con_pedido(E, PEDIDO, b)
    ahora = b + PEDIDO.duracion + 20            # el pedido ya terminó por la agenda; suena un tema de la agenda
    esperado = _temas(plegar_vencidos(e, ahora), ahora, 2)[1]
    nueva = saltar(e, ahora)
    assert nueva.pedidos == () and next(secuencia(nueva, ahora))[0] == esperado


# --- pedidos con id y de (los de las emisoras compartidas: los pone el sitio) ---

def test_el_pedido_nace_sin_id_ni_de():
    p = Pedido(PEDIDO, T0)
    assert p.id is None and p.de is None and Pedido(PEDIDO, T0, "abc", "juan").de == "juan"


def test_empezar_pedido_agendado_conserva_id_y_de_y_no_lo_duplica():
    b = _borde(E, T0)
    previo = Pedido(PEDIDO, b + 3.0, "abc", "juan")
    e = _replace(E, pedidos=(previo,))
    nueva = empezar_pedido(e, PEDIDO, b + 5.0, previo)
    assert nueva.pedidos == (Pedido(PEDIDO, b + 5.0, "abc", "juan"),) and nueva.corrimiento == 0.0


def test_empezar_pedido_agendado_pliega_los_anteriores_sin_plegarse_a_si_mismo():
    b = _borde(E, T0)
    viejo = Pedido(PEDIDO, b - 400.0, "uno", "ana")
    previo = Pedido(PEDIDO, b - 1.0, "dos", "juan")          # el sitio lo tenía un segundo antes de lo real
    e = _replace(E, pedidos=(viejo, previo))
    nueva = empezar_pedido(e, PEDIDO, b, previo)
    assert [p.id for p in nueva.pedidos] == ["dos"] and nueva.pedidos[0].inicio == b
    assert nueva.corrimiento > 0                              # el viejo se plegó


def test_conservar_inicios_deja_el_inicio_real_de_lo_que_ya_empezo_aca():
    local = _replace(E, pedidos=(Pedido(PEDIDO, T0 - 5.0, "abc", "juan"),))
    del_sitio = _replace(E, pedidos=(Pedido(PEDIDO, T0 - 9.0, "abc", "juan"),))     # la estimación del sitio
    assert conservar_inicios(del_sitio, local, T0).pedidos == local.pedidos


def test_conservar_inicios_reconoce_el_pedido_local_sin_id_por_su_tema_y_toma_el_id_del_sitio():
    local = _replace(E, pedidos=(Pedido(PEDIDO, T0 - 5.0),))
    del_sitio = _replace(E, pedidos=(Pedido(PEDIDO, T0 - 9.0, "abc", "juan"),))
    assert conservar_inicios(del_sitio, local, T0).pedidos == (Pedido(PEDIDO, T0 - 5.0, "abc", "juan"),)


def test_conservar_inicios_no_toca_lo_que_todavia_no_empezo_ni_lo_lejano():
    local = _replace(E, pedidos=(Pedido(PEDIDO, T0 + 20.0, "abc", "juan"), Pedido(PEDIDO, T0 - 1000.0, "xyz", "ana")))
    del_sitio = _replace(E, pedidos=(Pedido(PEDIDO, T0 + 30.0, "abc", "juan"), Pedido(PEDIDO, T0 - 500.0, "xyz", "ana")))
    assert conservar_inicios(del_sitio, local, T0).pedidos == del_sitio.pedidos


def test_inicios_por_corregir_da_el_pedido_local_sin_id_que_el_sitio_estimo_distinto():
    local = _replace(E, pedidos=(Pedido(PEDIDO, T0 - 5.0),))
    del_sitio = _replace(E, pedidos=(Pedido(PEDIDO, T0 - 9.0, "abc", "juan"),))
    assert inicios_por_corregir(del_sitio, local, T0) == [Pedido(PEDIDO, T0 - 5.0, "abc", "juan")]


def test_inicios_por_corregir_ignora_diferencias_de_un_segundo_o_menos_y_lo_que_ya_tiene_id():
    local = _replace(E, pedidos=(Pedido(PEDIDO, T0 - 5.0),))
    parecido = _replace(E, pedidos=(Pedido(PEDIDO, T0 - 5.8, "abc", "juan"),))
    assert inicios_por_corregir(parecido, local, T0) == []
    menos_de_2 = _replace(E, pedidos=(Pedido(PEDIDO, T0 - 6.9, "abc", "juan"),))
    assert inicios_por_corregir(menos_de_2, local, T0) == []
    dos = _replace(E, pedidos=(Pedido(PEDIDO, T0 - 7.0, "abc", "juan"),))
    assert inicios_por_corregir(dos, local, T0) == [Pedido(PEDIDO, T0 - 5.0, "abc", "juan")]
    con_id = _replace(E, pedidos=(Pedido(PEDIDO, T0 - 5.0, "abc", "juan"),))
    del_sitio = _replace(E, pedidos=(Pedido(PEDIDO, T0 - 9.0, "abc", "juan"),))
    assert inicios_por_corregir(del_sitio, con_id, T0) == []          # el sitio ya sabía de él: nada que decirle
    assert inicios_por_corregir(del_sitio, _replace(E), T0) == []
