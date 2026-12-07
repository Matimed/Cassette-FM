"""Las operaciones sobre la agenda compartida: puras, con las mismas reglas que `src/cassette_fm/agenda.py` de la PC."""
import copy
import itertools
import math

import pytest

from ayudas_relay import emisora, tema
from cassette_fm import agenda as agenda_pc
from cassette_fm.biblioteca import Estacion, Pedido, Pista
from cassette_relay.agenda_compartida import EPOCA, OPERACIONES, aplicar, destino_en, validar_operacion
from cassette_relay.cadenas import MAX_PEDIDOS

AHORA = EPOCA + 100_000.0


def uri(n: int) -> str:
    return "spotify:track:" + f"{n:022d}"


def catalogo(duraciones=(200.0, 180.0, 240.0, 210.0)):
    return {"tipo": "spotify", "dj": {"voz": "v", "idioma": "es"},
            "temas": [tema(uri(i), duracion=d) for i, d in enumerate(duraciones)]}


def vacia():
    return {"corrimiento": 0.0, "pedidos": []}


def op(tipo, **campos):
    return {"op": tipo, "usuario": "ana", "emisora": "Rock", **campos}


def encolar(agenda, de="beto", inicio=AHORA + 300, duracion=200.0, es_dueno=False, ahora=AHORA, n=50):
    return aplicar(agenda, op("pedido_encolado", tema=tema(uri(n), duracion=duracion), inicio=inicio), de, ahora,
                   catalogo(), es_dueno)


def con_pedido(de="beto", inicio=AHORA + 300, duracion=200.0, ident="p1", n=50):
    return {"corrimiento": 0.0, "pedidos": [{"id": ident, "inicio": inicio, "tema": tema(uri(n), duracion=duracion),
                                             "de": de}]}


# --- pedido_encolado ---

def test_encolado_agrega_con_id_y_de():
    nueva = encolar(vacia())
    assert isinstance(nueva, dict) and set(nueva) == {"corrimiento", "pedidos", "pedido"}
    [p] = nueva["pedidos"]
    assert p["de"] == "beto" and p["inicio"] == AHORA + 300 and p["tema"] == tema(uri(50), duracion=200.0)
    assert len(p["id"]) == 16 and p["id"] == nueva["pedido"]
    otro = encolar(vacia(), de="carla")
    assert otro["pedido"] != nueva["pedido"]


def test_encolado_no_modifica_la_agenda_original():
    original = con_pedido(de="carla", inicio=AHORA + 500)
    copia = copy.deepcopy(original)
    nueva = encolar(original)
    assert original == copia and len(nueva["pedidos"]) == 2


def test_encolado_deja_los_pedidos_por_inicio():
    nueva = encolar(con_pedido(de="carla", inicio=AHORA + 900), inicio=AHORA + 300)
    assert [p["inicio"] for p in nueva["pedidos"]] == [AHORA + 300, AHORA + 900]


def test_segundo_pendiente_del_mismo_oyente_rechaza_tope():
    primera = encolar(vacia())
    assert encolar(primera, inicio=AHORA + 900) == "tope"
    # otro oyente sí puede, y uno cuyo pedido ya terminó también
    assert isinstance(encolar(primera, de="carla", inicio=AHORA + 900), dict)
    terminado = con_pedido(inicio=AHORA - 300)
    assert isinstance(encolar(terminado, inicio=AHORA + 900), dict)


def test_un_pedido_que_esta_sonando_cuenta_para_el_tope():
    sonando = con_pedido(inicio=AHORA - 1, duracion=200.0)
    assert encolar(sonando, inicio=AHORA + 900) == "tope"
    assert isinstance(encolar(sonando, de="carla", inicio=AHORA + 900), dict)
    casi_terminado = con_pedido(inicio=AHORA - 199, duracion=200.0)
    assert encolar(casi_terminado, inicio=AHORA + 900) == "tope"


def test_el_dueno_no_tiene_tope():
    agenda = vacia()
    for i in range(3):
        agenda = encolar(agenda, de="ana", es_dueno=True, inicio=AHORA + 100 * (i + 1), n=50 + i)
        assert isinstance(agenda, dict)
    assert len(agenda["pedidos"]) == 3


def test_pedido_de_601_segundos_rechaza_largo():
    assert encolar(vacia(), duracion=601.0) == "largo"
    assert isinstance(encolar(vacia(), duracion=600.0), dict)
    assert isinstance(encolar(vacia(), de="ana", duracion=601.0, es_dueno=True), dict)      # el dueño pide lo que quiera


def test_cincuenta_pedidos_dan_lleno():
    agenda = {"corrimiento": 0.0, "pedidos": [
        {"id": f"p{i}", "inicio": AHORA + 100 + i, "tema": tema(uri(50), duracion=1.0), "de": f"u{i}"}
        for i in range(MAX_PEDIDOS)]}
    assert encolar(agenda, de="nuevo") == "lleno"
    assert encolar(agenda, de="ana", es_dueno=True) == "lleno"


@pytest.mark.parametrize("inicio", [AHORA - 31, AHORA + 3601, math.nan, math.inf, "ya", True, None])
def test_inicio_fuera_de_rango_es_invalido(inicio):
    assert encolar(vacia(), inicio=inicio) == "invalida"


@pytest.mark.parametrize("inicio", [AHORA - 30, AHORA, AHORA + 3600])
def test_inicio_en_los_bordes_vale(inicio):
    assert isinstance(encolar(vacia(), inicio=inicio), dict)


def test_encolado_en_una_emisora_mp3_es_invalido():
    mp3 = {"tipo": "mp3", "dj": {"voz": "v", "idioma": "es"}, "temas": [{"id": "a" * 32, "duracion": 100.0}]}
    assert aplicar(vacia(), op("pedido_encolado", tema=tema(), inicio=AHORA + 5), "beto", AHORA, mp3, False) == "invalida"


# --- pedido_sacado ---

def test_sacar_el_propio():
    nueva = aplicar(con_pedido(), op("pedido_sacado", id="p1"), "beto", AHORA, catalogo(), False)
    assert nueva["pedidos"] == []


def test_sacar_ajeno_no_se_puede():
    assert aplicar(con_pedido(de="carla"), op("pedido_sacado", id="p1"), "beto", AHORA, catalogo(), False) == "invalida"
    # el dueño sí
    nueva = aplicar(con_pedido(de="carla"), op("pedido_sacado", id="p1"), "ana", AHORA, catalogo(), True)
    assert nueva["pedidos"] == []


def test_sacar_uno_que_ya_empezo_es_invalido():
    agenda = con_pedido(inicio=AHORA - 5)
    assert aplicar(agenda, op("pedido_sacado", id="p1"), "beto", AHORA, catalogo(), False) == "invalida"
    assert aplicar(agenda, op("pedido_sacado", id="p1"), "ana", AHORA, catalogo(), True) == "invalida"


def test_sacar_uno_que_no_existe():
    assert aplicar(con_pedido(), op("pedido_sacado", id="otro"), "beto", AHORA, catalogo(), False) == "no_existe"
    assert aplicar(vacia(), op("pedido_sacado", id="p1"), "beto", AHORA, catalogo(), False) == "no_existe"


# --- pedido_empezo ---

def test_empezo_corrige_inicio():
    agenda = con_pedido(inicio=AHORA + 5)
    nueva = aplicar(agenda, op("pedido_empezo", id="p1", inicio=AHORA + 9.5), "beto", AHORA, catalogo(), False)
    assert [p["inicio"] for p in nueva["pedidos"]] == [AHORA + 9.5] and nueva["pedidos"][0]["id"] == "p1"
    assert nueva["pedidos"][0]["de"] == "beto"


def test_empezo_no_corrige_mas_de_120_segundos():
    agenda = con_pedido(inicio=AHORA - 10)
    for inicio in (AHORA - 10 + 121, AHORA - 10 - 121):
        assert aplicar(agenda, op("pedido_empezo", id="p1", inicio=inicio), "beto", AHORA, catalogo(),
                       False) == "invalida"
    for inicio in (AHORA - 10 + 120, AHORA - 10 - 100):
        assert isinstance(aplicar(agenda, op("pedido_empezo", id="p1", inicio=inicio), "beto", AHORA, catalogo(),
                                  False), dict)


def test_empezo_tiene_que_ser_cerca_del_reloj_del_sitio():
    """Nadie va empujando un pedido de a 120 s: lo que "empezó" empezó cerca de ahora."""
    agenda = con_pedido(inicio=AHORA + 30)
    assert aplicar(agenda, op("pedido_empezo", id="p1", inicio=AHORA + 150), "beto", AHORA, catalogo(),
                   False) == "invalida"
    assert isinstance(aplicar(agenda, op("pedido_empezo", id="p1", inicio=AHORA + 120), "beto", AHORA, catalogo(),
                              False), dict)


def test_empezo_de_un_pedido_lejano_es_invalido():
    """Un pedido que no es inminente ni empezó no se puede mover (ni al pasado): a lo sumo 30 s antes de su hora."""
    lejano = con_pedido(inicio=AHORA + 100)
    assert aplicar(lejano, op("pedido_empezo", id="p1", inicio=AHORA), "beto", AHORA, catalogo(), False) == "invalida"
    inminente = con_pedido(inicio=AHORA + 30)
    assert isinstance(aplicar(inminente, op("pedido_empezo", id="p1", inicio=AHORA), "beto", AHORA, catalogo(), False),
                      dict)


def test_empezo_solo_vale_de_quien_pidio_o_del_dueno():
    agenda = con_pedido(de="beto", inicio=AHORA + 5)
    de_otro = aplicar(agenda, op("pedido_empezo", id="p1", inicio=AHORA + 9.5), "carla", AHORA, catalogo(), False)
    assert de_otro == "invalida"
    de_quien_pidio = aplicar(agenda, op("pedido_empezo", id="p1", inicio=AHORA + 9.5), "beto", AHORA, catalogo(), False)
    assert isinstance(de_quien_pidio, dict) and de_quien_pidio["pedidos"][0]["inicio"] == AHORA + 9.5
    del_dueno = aplicar(agenda, op("pedido_empezo", id="p1", inicio=AHORA + 9.5), "ana", AHORA, catalogo(), True)
    assert isinstance(del_dueno, dict) and del_dueno["pedidos"][0]["inicio"] == AHORA + 9.5


def test_empezo_de_uno_que_no_existe():
    assert aplicar(vacia(), op("pedido_empezo", id="p1", inicio=AHORA), "beto", AHORA, catalogo(), False) == "no_existe"


# --- saltar ---

def _estacion_pc(agenda: dict, duraciones=(200.0, 180.0, 240.0, 210.0)) -> Estacion:
    pistas = tuple(Pista(ruta=None, duracion=d, titulo=f"t{i}", fuente="spotify", uri=uri(i))
                   for i, d in enumerate(duraciones))
    pedidos = tuple(Pedido(Pista(ruta=None, duracion=p["tema"]["duracion"], titulo="x", fuente="spotify",
                                 uri=p["tema"]["uri"]), p["inicio"]) for p in agenda["pedidos"])
    return Estacion("Rock", pistas, fuente="spotify", corrimiento=agenda["corrimiento"], pedidos=pedidos)


def _primeros(estacion, instante, cuantos=4):
    return [(p.uri, round(d, 6)) for p, d in itertools.islice(agenda_pc.secuencia(estacion, instante), cuantos)]


@pytest.mark.parametrize("agenda", [
    vacia(),
    {"corrimiento": 37.5, "pedidos": []},
    {"corrimiento": -12.0, "pedidos": []},
    con_pedido(inicio=AHORA - 60, duracion=200.0),                      # un pedido que está sonando
    con_pedido(inicio=AHORA + 600, duracion=200.0),                     # uno futuro, que no se toca
    {"corrimiento": 5.0, "pedidos": [
        {"id": "a", "inicio": AHORA - 4000, "tema": tema(uri(50), duracion=100.0), "de": "x"},      # ya venció
        {"id": "b", "inicio": AHORA + 900, "tema": tema(uri(51), duracion=150.0), "de": "y"}]},
], ids=["vacia", "adelantada", "atrasada", "pedido-sonando", "pedido-futuro", "vencido-y-futuro"])
def test_saltar_da_lo_mismo_que_agenda_saltar(agenda):
    nueva = aplicar(agenda, op("saltar", en=AHORA), "ana", AHORA, catalogo(), True)
    assert isinstance(nueva, dict)
    pc = agenda_pc.saltar(_estacion_pc(agenda), AHORA)
    de_sitio = _estacion_pc({"corrimiento": nueva["corrimiento"], "pedidos": nueva["pedidos"]})
    for instante in (AHORA, AHORA + 1, AHORA + 250, AHORA + 1000):
        assert _primeros(de_sitio, instante) == _primeros(pc, instante), instante


def test_saltar_cambia_el_tema_que_suena():
    antes = next(agenda_pc.secuencia(_estacion_pc(vacia()), AHORA))
    nueva = aplicar(vacia(), op("saltar", en=AHORA), "ana", AHORA, catalogo(), True)
    despues = next(agenda_pc.secuencia(_estacion_pc(nueva), AHORA))
    siguiente_antes = list(zip(range(2), agenda_pc.secuencia(_estacion_pc(vacia()), AHORA)))[1][1]
    assert despues[0] == siguiente_antes[0] and despues[1] == 0.0 and despues[0] != antes[0]


def _suena(agenda, instante=AHORA):
    return next(agenda_pc.secuencia(_estacion_pc(agenda), instante))[0].uri


def test_saltar_con_destino_que_ya_es_el_que_sigue_hace_un_solo_salto():
    sin_destino = aplicar(vacia(), op("saltar", en=AHORA), "ana", AHORA, catalogo(), True)
    siguiente = _suena(sin_destino)
    con_destino = aplicar(vacia(), op("saltar", en=AHORA, destino=siguiente), "ana", AHORA, catalogo(), True)
    assert con_destino == sin_destino


DURACIONES_6 = (200.0, 180.0, 240.0, 210.0, 190.0, 220.0)


def _saltos_seguidos(cuantos=6):
    cat = catalogo(DURACIONES_6)
    saltos = [aplicar(vacia(), op("saltar", en=AHORA), "ana", AHORA, cat, True)]
    for _ in range(cuantos - 1):
        saltos.append(aplicar(saltos[-1], op("saltar", en=AHORA), "ana", AHORA, cat, True))
    return cat, saltos


@pytest.mark.parametrize("k", range(6))
def test_saltar_con_destino_saltea_hasta_tres_temas_mas_buscandolo(k):
    cat, saltos = _saltos_seguidos()
    destino = next(agenda_pc.secuencia(_estacion_pc(saltos[k], DURACIONES_6), AHORA))[0].uri
    suenan = [next(agenda_pc.secuencia(_estacion_pc(s, DURACIONES_6), AHORA))[0].uri for s in saltos]
    esperado = next((i for i in range(4) if suenan[i] == destino), 0)       # el primer salto + 3 extra; si no, el primero
    resultado = aplicar(vacia(), op("saltar", en=AHORA, destino=destino), "ana", AHORA, cat, True)
    assert resultado == saltos[esperado]
    if k <= 3:
        assert esperado <= k
    else:
        assert esperado == 0 or suenan[esperado] == destino              # más allá de lo que alcanza: el primer salto


def test_saltar_con_destino_que_no_aparece_se_queda_con_el_primer_salto():
    sin_destino = aplicar(vacia(), op("saltar", en=AHORA), "ana", AHORA, catalogo(), True)
    nada = aplicar(vacia(), op("saltar", en=AHORA, destino=uri(99)), "ana", AHORA, catalogo(), True)
    assert nada == sin_destino


def test_saltar_con_en_lejos_del_reloj_es_invalido():
    assert aplicar(vacia(), op("saltar", en=AHORA + 31), "ana", AHORA, catalogo(), True) == "invalida"
    assert aplicar(vacia(), op("saltar", en=AHORA - 31), "ana", AHORA, catalogo(), True) == "invalida"
    assert isinstance(aplicar(vacia(), op("saltar", en=AHORA - 30), "ana", AHORA, catalogo(), True), dict)


def test_saltar_sin_temas_en_el_catalogo_es_invalido():
    sin_temas = {"tipo": "spotify", "dj": {"voz": "v", "idioma": "es"}, "temas": []}
    assert aplicar(vacia(), op("saltar", en=AHORA), "ana", AHORA, sin_temas, True) == "invalida"


def _catalogo_mp3(duraciones=(200.0, 180.0, 240.0, 210.0)):
    """Los temas en un orden que no es el de sus ids: la agenda de una MP3 respeta el orden del dueño."""
    ids = ["f" * 32, "a" * 32, "c" * 32, "b" * 32]
    return {"tipo": "mp3", "dj": {"voz": "v", "idioma": "es"},
            "temas": [{"id": i, "duracion": d, "titulo": "t", "artista": None, "cancion": None, "album": None,
                       "isrc": None} for i, d in zip(ids, duraciones)]}


def _estacion_mp3_pc(corrimiento: float) -> Estacion:
    pistas = tuple(Pista(ruta=None, duracion=t["duracion"], titulo=t["id"], fuente="carpeta", uri=t["id"])
                   for t in _catalogo_mp3()["temas"])
    return Estacion("Rock", pistas, fuente="carpeta", corrimiento=corrimiento, orden_fijo=True)


def test_saltar_en_una_mp3_da_lo_mismo_que_agenda_saltar():
    nueva = aplicar({"corrimiento": 12.0, "pedidos": []}, op("saltar", en=AHORA), "ana", AHORA, _catalogo_mp3(), True)
    assert isinstance(nueva, dict) and nueva["pedidos"] == []
    pc = agenda_pc.saltar(_estacion_mp3_pc(12.0), AHORA)
    assert nueva["corrimiento"] == pc.corrimiento
    antes = next(agenda_pc.secuencia(_estacion_mp3_pc(12.0), AHORA))
    despues = next(agenda_pc.secuencia(_estacion_mp3_pc(nueva["corrimiento"]), AHORA))
    assert despues[0].uri != antes[0].uri and despues[1] == 0.0


def test_las_mp3_siguen_sin_pedidos():
    tema_mp3 = {**tema(), "id": "a" * 32}
    del tema_mp3["uri"]
    for operacion in (op("pedido_encolado", tema=tema_mp3, inicio=AHORA + 10), op("pedido_sacado", id="x"),
                      op("pedido_empezo", id="x", inicio=AHORA)):
        assert aplicar(vacia(), operacion, "ana", AHORA, _catalogo_mp3(), True) == "invalida"


# --- saltar de un oyente: solo cortar lo suyo ---

def test_oyente_corta_su_pedido_que_suena():
    agenda = con_pedido(de="beto", inicio=AHORA - 60, duracion=200.0)
    nueva = aplicar(agenda, op("saltar", en=AHORA), "beto", AHORA, catalogo(), False)
    assert isinstance(nueva, dict) and nueva["pedidos"] == []
    assert nueva["corrimiento"] == pytest.approx(60.0)             # el pedido se pliega con lo que sonó


def test_oyente_no_corta_el_pedido_de_otro_ni_la_agenda():
    ajeno = con_pedido(de="carla", inicio=AHORA - 60, duracion=200.0)
    assert aplicar(ajeno, op("saltar", en=AHORA), "beto", AHORA, catalogo(), False) == "invalida"
    assert aplicar(vacia(), op("saltar", en=AHORA), "beto", AHORA, catalogo(), False) == "invalida"
    futuro = con_pedido(de="beto", inicio=AHORA + 100, duracion=200.0)       # todavía no suena
    assert aplicar(futuro, op("saltar", en=AHORA), "beto", AHORA, catalogo(), False) == "invalida"
    vencido = con_pedido(de="beto", inicio=AHORA - 400, duracion=200.0)      # ya terminó
    assert aplicar(vencido, op("saltar", en=AHORA), "beto", AHORA, catalogo(), False) == "invalida"


def test_oyente_en_una_mp3_no_salta():
    assert aplicar({"corrimiento": 0.0, "pedidos": []}, op("saltar", en=AHORA), "beto", AHORA, _catalogo_mp3(),
                   False) == "invalida"


# --- plegado ---

def test_vencidos_se_pliegan_por_duracion_nominal():
    agenda = {"corrimiento": 10.0, "pedidos": [
        {"id": "a", "inicio": AHORA - 1000, "tema": tema(uri(50), duracion=200.0), "de": "x"},
        {"id": "b", "inicio": AHORA - 300, "tema": tema(uri(51), duracion=100.0), "de": "y"},
        {"id": "c", "inicio": AHORA + 50, "tema": tema(uri(52), duracion=100.0), "de": "z"}]}
    nueva = encolar(agenda, de="beto")
    assert nueva["corrimiento"] == 10.0 + 200.0 + 100.0
    assert [p["id"] for p in nueva["pedidos"] if p["id"] in ("a", "b", "c")] == ["c"]
    assert len(nueva["pedidos"]) == 2
    # y lo mismo con cualquier otra operación
    sacada = aplicar(agenda, op("pedido_sacado", id="c"), "z", AHORA, catalogo(), False)
    assert sacada["pedidos"] == [] and sacada["corrimiento"] == 310.0


def test_un_pedido_en_curso_no_se_pliega():
    agenda = con_pedido(inicio=AHORA - 50, duracion=200.0)
    nueva = encolar(agenda, de="carla")
    assert nueva["corrimiento"] == 0.0 and len(nueva["pedidos"]) == 2


def test_pedidos_sin_id_reciben_uno():
    agenda = {"corrimiento": 0.0, "pedidos": [{"inicio": AHORA + 300, "tema": tema(uri(50), duracion=200.0)}]}
    nueva = encolar(agenda, de="carla", inicio=AHORA + 900)
    assert all(len(p["id"]) == 16 for p in nueva["pedidos"])
    assert [p["de"] for p in nueva["pedidos"]] == [None, "carla"]


def test_operacion_desconocida_es_invalida():
    assert aplicar(vacia(), op("borrar_todo"), "ana", AHORA, catalogo(), True) == "invalida"


# --- validar_operacion ---

def test_validar_operacion_limpia_cada_tipo():
    sucio = {"op": "pedido_encolado", "usuario": "ana", "emisora": "Rock", "tema": {**tema(), "otro": 1},
             "inicio": 5, "de": "otro", "extra": 1}
    assert validar_operacion(sucio) == {"op": "pedido_encolado", "usuario": "ana", "emisora": "Rock", "tema": tema(),
                                        "inicio": 5}
    assert validar_operacion({"op": "pedido_sacado", "usuario": "ana", "emisora": "Rock", "id": "x", "de": "y"}) == {
        "op": "pedido_sacado", "usuario": "ana", "emisora": "Rock", "id": "x"}
    assert validar_operacion({"op": "pedido_empezo", "usuario": "ana", "emisora": "Rock", "id": "x", "inicio": 7.5}) == {
        "op": "pedido_empezo", "usuario": "ana", "emisora": "Rock", "id": "x", "inicio": 7.5}
    assert validar_operacion({"op": "saltar", "usuario": "ana", "emisora": "Rock", "en": 3}) == {
        "op": "saltar", "usuario": "ana", "emisora": "Rock", "en": 3}
    assert validar_operacion({"op": "saltar", "usuario": "ana", "emisora": "Rock", "en": 3, "destino": uri(2)}) == {
        "op": "saltar", "usuario": "ana", "emisora": "Rock", "en": 3, "destino": uri(2)}
    for destino in ("", "x" * 101, 5, None, ["a"]):               # un destino que no sirve se ignora: se salta sin buscar
        assert validar_operacion({"op": "saltar", "usuario": "ana", "emisora": "Rock", "en": 3, "destino": destino}) == {
            "op": "saltar", "usuario": "ana", "emisora": "Rock", "en": 3}


def test_las_operaciones_son_cuatro():
    assert OPERACIONES == ("pedido_encolado", "pedido_sacado", "pedido_empezo", "saltar")


BASE = {"usuario": "ana", "emisora": "Rock"}


@pytest.mark.parametrize("basura", [
    None, [], "saltar", 3,
    {**BASE},                                                                   # sin op
    {**BASE, "op": "borrar"},                                                   # op desconocida
    {**BASE, "op": 3},
    {"op": "saltar", "emisora": "Rock", "en": 1},                               # sin usuario
    {"op": "saltar", "usuario": "ana", "en": 1},                                # sin emisora
    {"op": "saltar", "usuario": "", "emisora": "Rock", "en": 1},
    {"op": "saltar", "usuario": "a" * 101, "emisora": "Rock", "en": 1},         # texto largo
    {"op": "saltar", "usuario": "ana", "emisora": "R" * 101, "en": 1},
    {"op": "saltar", "usuario": 3, "emisora": "Rock", "en": 1},
    {**BASE, "op": "saltar"},                                                   # sin en
    {**BASE, "op": "saltar", "en": math.nan},
    {**BASE, "op": "saltar", "en": math.inf},
    {**BASE, "op": "saltar", "en": True},                                       # un bool no es un número
    {**BASE, "op": "saltar", "en": "5"},
    {**BASE, "op": "pedido_encolado", "inicio": 5},                             # sin tema
    {**BASE, "op": "pedido_encolado", "tema": tema(), "inicio": math.nan},
    {**BASE, "op": "pedido_encolado", "tema": tema(), "inicio": False},
    {**BASE, "op": "pedido_encolado", "tema": tema(), "inicio": 10 ** 400},
    {**BASE, "op": "pedido_encolado", "tema": tema(uri="no es un uri"), "inicio": 5},
    {**BASE, "op": "pedido_encolado", "tema": tema(titulo="t" * 301), "inicio": 5},
    {**BASE, "op": "pedido_encolado", "tema": tema(duracion=math.nan), "inicio": 5},
    {**BASE, "op": "pedido_encolado", "tema": tema(duracion=True), "inicio": 5},
    {**BASE, "op": "pedido_sacado"},                                            # sin id
    {**BASE, "op": "pedido_sacado", "id": ""},
    {**BASE, "op": "pedido_sacado", "id": "i" * 41},
    {**BASE, "op": "pedido_sacado", "id": 7},
    {**BASE, "op": "pedido_empezo", "id": "x"},                                 # sin inicio
    {**BASE, "op": "pedido_empezo", "id": "x", "inicio": math.inf},
    {**BASE, "op": "pedido_empezo", "id": "x", "inicio": True},
    {**BASE, "op": "pedido_empezo", "inicio": 3},
])
def test_validar_operacion_rechaza_basura(basura):
    assert validar_operacion(basura) is None


# --- destino_en: el tema que suena en un instante ---

@pytest.mark.parametrize("agenda", [
    vacia(), {"corrimiento": 37.5, "pedidos": []}, con_pedido(inicio=AHORA - 60), con_pedido(inicio=AHORA + 600),
    {"corrimiento": 5.0, "pedidos": [
        {"id": "a", "inicio": AHORA - 4000, "tema": tema(uri(50), duracion=100.0), "de": "x"},
        {"id": "b", "inicio": AHORA + 900, "tema": tema(uri(51), duracion=150.0), "de": "y"}]},
], ids=["vacia", "adelantada", "pedido-sonando", "pedido-futuro", "vencido-y-futuro"])
def test_destino_en_da_lo_mismo_que_la_secuencia_de_la_pc(agenda):
    for instante in (AHORA, AHORA + 450.5, AHORA + 650.0, AHORA + 2000.3):
        esperado = _primeros(_estacion_pc(agenda), instante, 1)[0][0]
        assert destino_en("Rock", catalogo(), agenda, instante) == esperado


def test_destino_en_de_un_pedido_y_sin_agenda_ni_temas():
    agenda = con_pedido(inicio=AHORA + 600, n=77)
    assert destino_en("Rock", catalogo(), agenda, AHORA + 600.5) == uri(77)
    assert destino_en("Rock", catalogo(), None, AHORA) == destino_en("Rock", catalogo(), vacia(), AHORA)
    assert destino_en("Rock", {"tipo": "spotify", "temas": []}, vacia(), AHORA) is None
