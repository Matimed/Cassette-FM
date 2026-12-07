import hashlib
import json
import random
from pathlib import Path
from itertools import takewhile
from dataclasses import replace

import pytest

from cassette_fm.agenda import EPOCA, transiciones
from cassette_fm.biblioteca import Estacion, Pedido, Pista
from cassette_fm.config import ConfigDJ, Frecuencia
from cassette_fm import piezas, publicacion
from cassette_fm.ajenas import estacion_de
from cassette_fm.dj_publicado import config_de
from cassette_fm.plan_de_cortes import Corte, plan_de_cortes, semilla
from cassette_fm.publicacion import clave_publica
from cassette_relay.cadenas import validar_cadena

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


def test_un_pedido_sin_id_no_da_corte_extra_y_con_id_si():
    """Sin id el pedido es solo de una PC (un oyente con el sitio caído, una PC vieja): las otras no lo ven, así que
    un corte extra desfasaría a quien lo vea de quien no."""
    c = cfg()
    sin_id = emisora(pedidos=(Pedido(pista(99), W + 1000.0),))
    con_id = emisora(pedidos=(Pedido(pista(99), W + 1000.0, "p1", "juan"),))
    assert [x for x in plan(sin_id, c, W, W + 3600) if x.peticion == "antes"] == []
    [extra] = [x for x in plan(con_id, c, W, W + 3600) if x.peticion == "antes"]
    assert extra.de == "juan"


def test_un_pedido_sin_nombre_no_da_corte():
    sin = emisora(pedidos=(Pedido(pista(99, artista=None), W + 1000.0, "p1"),))
    assert [x for x in plan(sin, cfg(), W, W + 3600) if x.peticion == "antes"] == []


def test_extras_cercanos_se_queda_el_primero_en_cualquier_ventana():
    c = cfg(duracion_maxima_segundos=15, retraso_voz_segundos=1)           # umbral 32 s
    dos = (Pedido(pista(98), W + 1000.0, "pb", "ana"), Pedido(pista(99), W + 1012.0, "pa", "juan"))
    lejos = Pedido(pista(97), W + 1100.0, "pc", "luis")
    for orden in (dos, dos[::-1]):
        e = emisora(pedidos=orden + (lejos,))
        extras = [x for x in plan(e, c, W, W + 3600) if x.peticion == "antes"]
        assert [x.de for x in extras] == ["ana", "luis"]
        # el segundo cae en una ventana que no incluye al primero: sigue descartado
        parcial = plan(e, c, W + 1005, W + 3600)
        assert [x.de for x in parcial if x.peticion == "antes"] == ["luis"]


def test_extras_en_el_mismo_instante_elige_por_id():
    c = cfg()
    uno, otro = Pedido(pista(98), W + 1000.0, "pz", "ana"), Pedido(pista(99), W + 1000.0, "pa", "juan")
    for orden in ((uno, otro), (otro, uno)):
        extras = [x for x in plan(emisora(pedidos=orden), c, W, W + 3600) if x.peticion == "antes"]
        assert [x.de for x in extras] == ["juan"]


def test_una_transicion_justo_en_el_borde_de_la_ventana_cuenta_para_la_que_empieza():
    """Con duraciones enteras una transición cae exactamente en W: no se pierde ni se cuenta dos veces."""
    e = Estacion("Rock", tuple(pista(i, duracion=200.0) for i in range(12)), fuente="spotify")
    c = cfg(frecuencia=Frecuencia("temas", 1, 1))
    cortes = plan(e, c, W - 3600, W + 7200)
    inicios = [x.inicio_tema for x in cortes]
    assert W in inicios and W + 3600 in inicios
    assert inicios == [EPOCA + 200.0 * k for k in range(int((W - 3600 - EPOCA) / 200), int((W + 7200 - EPOCA) / 200))]
    assert plan(e, c, W, W + 3600)[0].inicio_tema == W
    # y es el mismo corte venga por la ventana que venga
    assert [x for x in plan(e, c, W, W + 7200) if x.inicio_tema == W] == [x for x in cortes if x.inicio_tema == W]


def test_el_id_sale_de_la_ventana_la_transicion_y_el_destino_no_del_instante():
    e, c = emisora(), cfg()
    antes = plan(e, c, W, W + 3600)
    x = antes[0]
    k = 1 + sum(1 for _, i in takewhile(lambda t: t[1] < x.inicio_tema, transiciones(e, W - 0.001)) if i >= W - 0.0005)
    esperado = hashlib.sha256(f"Rock\x00plan\x00{int(W)}\x00{k}\x00{x.destino.clave}".encode()).hexdigest()[:16]
    assert x.id == esperado and len(x.id) == 16


def test_un_corrimiento_chico_de_la_agenda_no_cambia_los_ids():
    e, c = emisora(), cfg()
    antes = plan(e, c, W, W + 3600)
    despues = plan(replace(e, corrimiento=3.0), c, W, W + 3600)
    assert len(antes) > 2
    assert [(x.id, x.posicion, x.destino) for x in antes][1:] == [(x.id, x.posicion, x.destino) for x in despues][1:len(antes)]
    assert all(abs(d.inicio_tema - a.inicio_tema - 3.0) < 1e-6 for a, d in zip(antes[1:], despues[1:]))


def test_un_pedido_que_empieza_unos_segundos_despues_deja_los_ids_de_los_cortes_siguientes():
    base = emisora()
    p1 = Pedido(pista(99), W + 1000, "p1", "juan")
    a = plan(replace(base, pedidos=(p1,)), cfg(), W, W + 3600)
    b = plan(replace(base, pedidos=(replace(p1, inicio=W + 1003),)), cfg(), W, W + 3600)
    assert [x.id for x in a] == [x.id for x in b]
    assert next(x for x in a if x.peticion).id == next(x for x in b if x.peticion).id


def test_dos_cortes_del_plan_de_la_misma_ventana_no_caen_a_menos_de_la_distancia_minima():
    # temas de 20 s y un corte cada tema: la distancia mínima (2 * (15 + 1) s) deja uno cada dos
    e = Estacion("Rock", tuple(pista(i, 20.0) for i in range(30)), fuente="spotify")
    c = cfg(frecuencia=Frecuencia("temas", 1, 1), duracion_maxima_segundos=15.0, retraso_voz_segundos=1.0)
    cortes = plan(e, c, W, W + 3600)
    assert cortes and all(b.inicio_tema - a.inicio_tema >= 32.0 for a, b in zip(cortes, cortes[1:]))
    assert len(cortes) < 3600 / 20           # sin la regla serían uno por tema


def test_el_borde_de_la_ventana_no_exige_distancia_con_el_corte_anterior():
    e = Estacion("Rock", tuple(pista(i, 16.0) for i in range(30)), fuente="spotify")
    c = cfg(frecuencia=Frecuencia("temas", 1, 1), duracion_maxima_segundos=15.0, retraso_voz_segundos=1.0)
    cortes = plan(e, c, W, W + 3 * 3600)
    cerca = [(a, b) for a, b in zip(cortes, cortes[1:]) if b.inicio_tema - a.inicio_tema < 32.0]
    assert cerca and all(b.inicio_tema % 3600 == (W % 3600) and a.inicio_tema < b.inicio_tema for a, b in cerca)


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
        "sys.path[:0] = ['tests', 'relay']\n"
        "from test_plan_de_cortes import W, cfg, emisora, plan\n"
        "print(json.dumps([[c.id, c.inicio_tema, c.posicion] for c in plan(emisora(), cfg(), W, W + 7200)]))\n")
    salidas = [subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True, check=True,
                              env={**os.environ, "PYTHONHASHSEED": semilla_hash}).stdout
               for semilla_hash in ("1", "999")]
    assert salidas[0] == salidas[1]
    assert json.loads(salidas[0]) == [[c.id, c.inicio_tema, c.posicion] for c in plan(emisora(), cfg(), W, W + 7200)]


# --- la identidad del corte es portable: el dueño y el oyente arman el mismo plan ---------------------------------

SECRETO = b"s" * 32


def _cadena_publicada(dueno: Estacion, config: ConfigDJ, secreto: bytes | None):
    """Lo que ve un oyente: la cadena que publica el dueño, tal como la valida el sitio y la guarda (JSON)."""
    cad = json.loads(json.dumps(publicacion.cadena([dueno], lambda n: config, secreto, (-34.61, -58.38))))
    [validada] = validar_cadena({"version": cad["version"], "emisoras": cad["emisoras"]})
    catalogo = json.loads(json.dumps(validada["catalogo"]))
    agenda = {"corrimiento": dueno.corrimiento, "pedidos": []}
    return catalogo, estacion_de(dueno.nombre, catalogo, agenda, Path("/tmp/piezas"), "dueno")


def _planes(dueno: Estacion, config: ConfigDJ, secreto: bytes | None):
    catalogo, oyente = _cadena_publicada(dueno, config, secreto)
    publicada = config_de(catalogo["dj"], ConfigDJ())
    return (plan_de_cortes(dueno, config, W, W + 7200, clave_publica(dueno, secreto)),
            plan_de_cortes(oyente, publicada, W, W + 7200))


def _mp3(i: int) -> Pista:
    return Pista(ruta=Path(f"/musica/{(i * 7) % 15}.mp3"), duracion=150.0 + 11 * i, titulo=f"A{i} - T{i}",
                 fuente="local", artista=f"A{i}", cancion=f"T{i}")


@pytest.mark.parametrize("tipo", ["spotify", "carpeta"])
def test_el_duenio_y_el_oyente_arman_el_mismo_plan_desde_la_cadena_publicada(tipo):
    config = cfg(frecuencia=Frecuencia("temas", 2, 4))
    if tipo == "spotify":
        dueno = Estacion("Rock", tuple(pista(i) for i in range(15)), fuente="spotify", corrimiento=12.5)
    else:
        dueno = Estacion("Musica", tuple(_mp3(i) for i in range(15)), fuente="carpeta", corrimiento=3.0)
    del_duenio, del_oyente = _planes(dueno, config, SECRETO if tipo == "carpeta" else None)
    assert len(del_duenio) > 5
    assert [(x.id, x.inicio_tema, x.posicion) for x in del_duenio] == [(x.id, x.inicio_tema, x.posicion)
                                                                      for x in del_oyente]
    assert [x.destino.cancion for x in del_duenio] == [x.destino.cancion for x in del_oyente]


def test_sin_clave_de_el_id_del_dueno_de_una_emisora_de_carpetas_no_coincide():
    """Lo que el arreglo evita: con la ruta local como clave los ids del dueño no serían los del oyente."""
    dueno = Estacion("Musica", tuple(_mp3(i) for i in range(15)), fuente="carpeta")
    _, oyente = _cadena_publicada(dueno, cfg(), SECRETO)
    mal = plan_de_cortes(dueno, cfg(), W, W + 3600)
    bien = plan_de_cortes(oyente, cfg(), W, W + 3600)
    assert {x.id for x in mal}.isdisjoint({x.id for x in bien})


def test_clave_publica():
    carpeta = Estacion("Musica", tuple(_mp3(i) for i in range(3)), fuente="carpeta")
    p = carpeta.pistas[0]
    assert clave_publica(carpeta, SECRETO)(p) == piezas.id_de(SECRETO, p.ruta)
    assert clave_publica(carpeta, None) is None                    # sin secreto no se publica
    assert clave_publica(emisora(), SECRETO) is None               # Spotify: la URI ya es la identidad
