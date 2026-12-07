import hashlib
import random
from itertools import takewhile
from dataclasses import replace

import pytest

from cassette_fm.agenda import EPOCA, transiciones
from cassette_fm.biblioteca import Estacion, Pedido, Pista
from cassette_fm.config import ConfigDJ, Frecuencia
from cassette_fm.plan_de_cortes import Corte, plan_de_cortes, semilla

W = EPOCA + 500 * 3600.0            # el comienzo de una ventana de una hora


def pista(n: int, duracion: float | None = None, **campos) -> Pista:
    datos = dict(ruta=None, duracion=duracion or 150.0 + 7 * n, titulo=f"A{n} - T{n}", fuente="spotify",
                 artista=f"A{n}", cancion=f"T{n}", uri=f"spotify:track:{n:022d}")
    return Pista(**(datos | campos))


def emisora(n: int = 12, nombre: str = "Rock", **campos) -> Estacion:
    return Estacion(nombre, tuple(pista(i) for i in range(n)), fuente="spotify", **campos)


def cfg(**campos) -> ConfigDJ:
    return ConfigDJ(**({"frecuencia": Frecuencia("temas", 2, 3), "posicion_voz": "mixto"} | campos))


def plan(estacion, config, desde, hasta):
    return plan_de_cortes(estacion, config, desde, hasta)


def test_semilla_es_estable_y_depende_de_las_partes():
    a = semilla("Rock", "ventana", W)
    b = semilla("Rock", "ventana", W)
    assert [a.random() for _ in range(3)] == [b.random() for _ in range(3)]
    assert semilla("Rock", "ventana", W).random() != semilla("Jazz", "ventana", W).random()
    assert semilla("Rock", "ventana", W).random() != semilla("Rock", "ventana", W + 3600).random()
    esperado = int.from_bytes(hashlib.sha256(f"Rock\x00ventana\x00{W}".encode()).digest()[:8], "big")
    assert semilla("Rock", "ventana", W).random() == random.Random(esperado).random()


def test_mismo_plan_desde_instantes_distintos():
    """Foco 2: una PC que sintonizó hace una hora y otra recién llegan a los mismos cortes en la misma ventana."""
    e, c = emisora(), cfg()
    vieja = plan(e, c, W + 10, W + 3600)
    nueva = plan(e, c, W + 3000, W + 3600)
    final = [x for x in vieja if x.inicio_tema >= W + 3000]
    assert nueva and nueva == final
    assert [x.id for x in nueva] == [x.id for x in final]
    # y desde una ventana vecina, o con un rango más corto por el final, también
    assert plan(e, c, W - 3000, W + 3600)[-len(nueva):] == nueva
    assert plan(e, c, W + 3000, W + 3300) == [x for x in nueva if x.inicio_tema < W + 3300]


def test_los_cortes_estan_en_la_ventana_y_ordenados():
    cortes = plan(emisora(), cfg(), W, W + 3 * 3600)
    assert cortes == sorted(cortes, key=lambda x: x.inicio_tema)
    assert all(W <= x.inicio_tema < W + 3 * 3600 for x in cortes)
    for x in cortes:                       # cada corte es una transición real de la agenda
        assert x.destino.clave in {p.clave for p in emisora().pistas}
        assert x.origen.clave != x.destino.clave


def test_respeta_frecuencia_en_temas():
    e = emisora()
    for minimo, maximo in ((2, 3), (4, 4), (1, 1)):
        c = cfg(frecuencia=Frecuencia("temas", minimo, maximo))
        cortes = plan(e, c, W, W + 3600)
        todas = [i for _, i in takewhile(lambda t: t[1] < W + 3600, transiciones(e, W))]
        posiciones = [todas.index(x.inicio_tema) + 1 for x in cortes]
        saltos = [posiciones[0]] + [b - a for a, b in zip(posiciones, posiciones[1:])]
        assert cortes and all(minimo <= s <= maximo for s in saltos), (minimo, maximo, saltos)


def test_el_primer_corte_de_cada_ventana_arranca_de_cero():
    e, c = emisora(), cfg(frecuencia=Frecuencia("temas", 3, 3))
    dos = plan(e, c, W, W + 7200)
    primera, segunda = (plan(e, c, W + k * 3600, W + (k + 1) * 3600) for k in (0, 1))
    assert dos == primera + segunda
    todas = [i for _, i in takewhile(lambda t: t[1] < W + 7200, transiciones(e, W + 3600))]
    assert segunda[0].inicio_tema == todas[2]            # la tercera transición de la ventana


def test_modo_minutos():
    e = emisora()
    c = cfg(frecuencia=Frecuencia("minutos", 10, 12))
    cortes = plan(e, c, W, W + 3600)
    assert 3 <= len(cortes) <= 6
    for anterior, x in zip(cortes, cortes[1:]):
        # el corte es la primera transición a partir del objetivo: entre 10 min y 12 min más el largo de un tema
        assert 10 * 60 <= x.inicio_tema - anterior.inicio_tema <= 12 * 60 + 400
    assert cortes[0].inicio_tema - W >= 10 * 60
    assert plan(e, c, W + 10, W + 3600)[-1] == cortes[-1]


def test_modo_minutos_y_temas_no_dan_lo_mismo():
    e = emisora()
    assert plan(e, cfg(frecuencia=Frecuencia("minutos", 10, 12)), W, W + 3600) != plan(e, cfg(), W, W + 3600)


def test_saltea_destino_sin_nombre():
    pistas = [pista(i) for i in range(12)]
    sin_nombre = {2, 5, 8}
    e = Estacion("Rock", tuple(replace(p, artista=None) if i in sin_nombre else p for i, p in enumerate(pistas)),
                 fuente="spotify")
    cortes = plan(e, cfg(frecuencia=Frecuencia("temas", 1, 1)), W, W + 3 * 3600)
    assert cortes and all(x.destino.artista and x.destino.cancion for x in cortes)
    # sin los nombres faltantes la frecuencia 1 daría un corte en cada transición: hay menos
    todas = plan(emisora(), cfg(frecuencia=Frecuencia("temas", 1, 1)), W, W + 3 * 3600)
    assert len(cortes) < len(todas)


def test_pedido_agrega_corte_antes_y_descarta_cercanos():
    e = emisora()
    c = cfg(frecuencia=Frecuencia("temas", 1, 1), duracion_maxima_segundos=15, retraso_voz_segundos=1)
    base = plan(e, c, W, W + 3600)
    elegido = base[3]
    cuanto = 2 * (15 + 1)
    pedido = Pedido(pista(99), elegido.inicio_tema + 5.0, "p1", "juan")        # a 5 s de un corte del plan
    con = plan(replace(e, pedidos=(pedido,)), c, W, W + 3600)
    extras = [x for x in con if x.peticion == "antes"]
    assert len(extras) == 1
    extra = extras[0]
    assert (extra.inicio_tema, extra.destino, extra.de) == (pedido.inicio, pedido.pista, "juan")
    assert extra.posicion in ("inicio", "entre", "final") and extra.origen is not None
    assert all(abs(x.inicio_tema - extra.inicio_tema) >= cuanto for x in con if x is not extra)
    assert elegido.id not in {x.id for x in con}                      # el cercano se descartó
    lejanos = [x for x in base if x.inicio_tema <= extra.inicio_tema - cuanto]     # lo de después se corre con el pedido
    assert [x.id for x in con if x.peticion is None] and {x.id for x in lejanos} <= {x.id for x in con}


def test_el_corte_de_un_pedido_es_igual_en_todas_las_pcs():
    e = emisora(pedidos=(Pedido(pista(99), W + 1000.0, "p1", "juan"),))
    c = cfg()
    uno = plan(e, c, W + 900, W + 1100)
    otro = plan(e, c, W, W + 3600)
    extra = next(x for x in uno if x.peticion == "antes")
    assert extra in otro and extra.id == next(x for x in otro if x.peticion == "antes").id


def test_corte_de_pedido_sin_id_usa_el_inicio_y_sin_nombre_no_hay_corte():
    c = cfg()
    e = emisora(pedidos=(Pedido(pista(99), W + 1000.0),))
    [extra] = [x for x in plan(e, c, W, W + 3600) if x.peticion == "antes"]
    assert extra.de is None
    sin = emisora(pedidos=(Pedido(pista(99, artista=None), W + 1000.0, "p1"),))
    assert [x for x in plan(sin, c, W, W + 3600) if x.peticion == "antes"] == []


def test_cambiar_la_agenda_cambia_los_ids():
    e, c = emisora(), cfg()
    antes = plan(e, c, W, W + 3600)
    despues = plan(replace(e, corrimiento=37.0), c, W, W + 3600)
    assert antes and despues and not ({x.id for x in antes} & {x.id for x in despues})
    # el id depende del tema destino y del corte (1 decimal)
    x = antes[0]
    esperado = hashlib.sha256(f"Rock\x00{round(x.inicio_tema, 1)}\x00{x.destino.clave}".encode()).hexdigest()[:16]
    assert x.id == esperado and len(x.id) == 16


def test_el_id_de_dos_emisoras_con_la_misma_musica_es_distinto():
    a = plan(emisora(nombre="Rock"), cfg(), W, W + 3600)
    b = plan(emisora(nombre="Pop"), cfg(), W, W + 3600)
    assert not ({x.id for x in a} & {x.id for x in b})


def test_orden_fijo_y_aleatorio():
    pistas = tuple(pista(i) for i in range(12))
    fija = Estacion("Rock", pistas[::-1], fuente="spotify", orden_fijo=True)
    mezclada = Estacion("Rock", pistas, fuente="spotify")
    dj = cfg(frecuencia=Frecuencia("temas", 1, 1))
    for e in (fija, mezclada):
        cortes = plan(e, dj, W, W + 3600)
        todas = [p.clave for p, _ in takewhile(lambda t: t[1] < W + 3600, transiciones(e, W))]
        assert cortes and [x.destino.clave for x in cortes] == todas[:len(cortes)]
    assert [x.destino.clave for x in plan(fija, dj, W, W + 3600)] != [x.destino.clave for x in plan(mezclada, dj, W, W + 3600)]


@pytest.mark.parametrize("posicion", ["inicio", "entre", "final"])
def test_posicion_fija_de_la_config(posicion):
    cortes = plan(emisora(), cfg(posicion_voz=posicion), W, W + 3600)
    assert cortes and {x.posicion for x in cortes} == {posicion}


def test_posicion_mixta_depende_de_la_semilla_del_corte():
    cortes = plan(emisora(), cfg(frecuencia=Frecuencia("temas", 1, 1)), W, W + 6 * 3600)
    assert {x.posicion for x in cortes} == {"inicio", "entre", "final"}
    assert [x.posicion for x in cortes] == [x.posicion for x in plan(
        emisora(), cfg(frecuencia=Frecuencia("temas", 1, 1)), W, W + 6 * 3600)]


def test_tope_de_200_cortes():
    chicas = Estacion("Rock", tuple(pista(i, 40.0) for i in range(30)), fuente="spotify")
    cortes = plan(chicas, cfg(frecuencia=Frecuencia("temas", 1, 1)), W, W + 20 * 3600)
    assert len(cortes) == 200 and cortes == sorted(cortes, key=lambda x: x.inicio_tema)


def test_rango_vacio_o_al_reves():
    assert plan(emisora(), cfg(), W + 100, W + 100) == []
    assert plan(emisora(), cfg(), W + 200, W + 100) == []


def test_el_corte_dice_su_origen():
    e = emisora()
    for x in plan(e, cfg(), W, W + 3600):
        assert x.origen == next(iter(transiciones_antes(e, x.inicio_tema)))


def transiciones_antes(e, inicio):
    from cassette_fm.agenda import secuencia
    yield next(secuencia(e, inicio - 0.001))[0]


def test_corte_es_inmutable():
    x = plan(emisora(), cfg(), W, W + 3600)[0]
    with pytest.raises(Exception):
        x.id = "otro"
    assert isinstance(x, Corte)


def test_mismo_plan_en_otro_proceso():
    """Nada depende de `hash()` ni del orden de un set: otro proceso (con otra semilla de hash) da lo mismo."""
    import json
    import os
    import subprocess
    import sys
    codigo = (
        "import json, sys\n"
        "sys.path.insert(0, 'tests')\n"
        "from test_plan_de_cortes import W, cfg, emisora, plan\n"
        "print(json.dumps([[c.id, c.inicio_tema, c.posicion] for c in plan(emisora(), cfg(), W, W + 7200)]))\n")
    salidas = [subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True, check=True,
                              env={**os.environ, "PYTHONHASHSEED": semilla_hash}).stdout
               for semilla_hash in ("1", "999")]
    assert salidas[0] == salidas[1]
    assert json.loads(salidas[0]) == [[c.id, c.inicio_tema, c.posicion] for c in plan(emisora(), cfg(), W, W + 7200)]
