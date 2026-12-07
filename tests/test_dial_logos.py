"""La lógica del dial de logos (fuera de Cinnamon): las funciones de applet/…/logic.js pasadas a Python, con los mismos
casos de applet/tests/logic.test.js."""
import re
from pathlib import Path

from cassette_fm import dial_logos as L

RAIZ = Path(__file__).resolve().parents[1]

CADENAS = [
    {"usuario": "yo", "nombre": "Yo", "emisoras": [{"nombre": "Rock", "icono": "/api/icono/yo/Rock?v=1", "oyentes": []},
                                                   {"nombre": "Jazz", "icono": None, "oyentes": []}]},
    {"usuario": "juan", "nombre": "Juan", "emisoras": [
        {"nombre": "Rock", "icono": None, "oyentes": [{"usuario": "ana", "nombre": "Ana"}]},
        {"nombre": "Cumbia", "icono": "/api/icono/juan/Cumbia?v=z", "oyentes": []}]},
    {"usuario": "eva", "nombre": "Eva", "emisoras": []},
]


def _fila(f):
    return " ".join(f"{nombre}:{d}" for nombre, d in f)


def test_centro_y_medidas_de_la_fila():
    assert L.centro(0) == 0 and L.centro(1) == 144 and L.centro(-1) == -144 and L.centro(-3) == -384
    assert L.ANCHO_FILA == 864 and L.ALTO_FILA == 182


def test_fila_dial_con_pocas():
    assert _fila(L.fila_dial(["A", "B", "C"], "B")) == "A:-1 B:0 C:1"
    assert _fila(L.fila_dial(["A", "B", "C", "D"], "A")) == "D:-1 A:0 B:1 C:2"
    assert _fila(L.fila_dial(["A"], "A")) == "A:0"
    assert L.fila_dial([], None) == []


def test_fila_dial_con_mas_de_7():
    ocho = ["A", "B", "C", "D", "E", "F", "G", "H"]
    assert _fila(L.fila_dial(ocho, "A")) == "F:-3 G:-2 H:-1 A:0 B:1 C:2 D:3"
    assert _fila(L.fila_dial(ocho, "H")) == "E:-3 F:-2 G:-1 H:0 A:1 B:2 C:3"


def test_fila_dial_sin_actual():
    assert _fila(L.fila_dial(["A", "B", "C"], None)) == "C:-1 A:0 B:1"
    assert _fila(L.fila_dial(["A", "B", "C"], "Borrada")) == "C:-1 A:0 B:1"


def test_tecla_dial():
    esperado = {"Left": "anterior", "Right": "siguiente", "Up": "cadenaAnterior", "Down": "cadenaSiguiente",
                "Escape": "cerrar", "Return": "cerrar", "space": "alternar", "s": "saltar"}
    for nombre, accion in esperado.items():
        assert L.tecla_dial(nombre) == accion, nombre
    for t in ("plus", "KP_Add", "Page_Up"):
        assert L.tecla_dial(t) == "subir", t
    for t in ("minus", "KP_Subtract", "Page_Down"):
        assert L.tecla_dial(t) == "bajar", t
    assert L.tecla_dial("a") is None and L.tecla_dial(None) is None


def test_puede_saltar_solo_con_la_radio_sonando_en_una_emisora():
    assert L.puede_saltar({"encendida": True, "estacion": "A"}) is True
    assert L.puede_saltar({"encendida": False, "estacion": "A"}) is False
    assert L.puede_saltar({"encendida": True, "estacion": None}) is False
    assert L.puede_saltar(None) is False


def test_teclas_de_gdk():
    assert L.tecla_dial("KP_Enter") == "cerrar"
    for t in ("Prior", "KP_Prior", "KP_Page_Up"):
        assert L.tecla_dial(t) == "subir", t
    for t in ("Next", "KP_Next", "KP_Page_Down"):
        assert L.tecla_dial(t) == "bajar", t
    assert L.tecla_dial("KP_4") == "anterior" and L.tecla_dial("KP_Left") == "anterior"
    assert L.tecla_dial("KP_6") == "siguiente" and L.tecla_dial("KP_8") == "cadenaAnterior"
    assert L.tecla_dial("KP_2") == "cadenaSiguiente" and L.tecla_dial("KP_Down") == "cadenaSiguiente"


def test_cola_uno_a_la_vez_y_al_terminar_solo_el_ultimo():
    enviados = []
    cola = L.Cola(enviados.append)
    cola.pedir(1)
    cola.pedir(2)
    cola.pedir(3)
    assert enviados == [1]
    cola.listo()
    assert enviados == [1, 3]
    cola.listo()
    assert enviados == [1, 3]
    cola.pedir(4)
    assert enviados == [1, 3, 4]


def test_barra_volumen():
    assert L.barra_volumen(60) == "▮" * 12 + "▱" * 8 + " 60"
    assert L.barra_volumen(5) == "▮" + "▱" * 19 + " 5"
    assert L.barra_volumen(100) == "▮" * 20 + " 100"
    assert L.barra_volumen(0) == "Apagada"


def test_volumen_tras_respuesta():
    assert L.volumen_tras_respuesta(0, 50, True) == 50
    assert L.volumen_tras_respuesta(0, 5, False) == 0
    assert L.volumen_tras_respuesta(30, 60, True) == 30


def test_muteada():
    assert L.muteada({"encendida": True}) is False
    assert L.muteada({"encendida": True, "monitor_local": True}) is False
    assert L.muteada({"encendida": True, "monitor_local": False}) is True
    assert L.muteada({"encendida": False}) is True
    assert L.muteada(None) is True


def test_musica_sonando():
    ya = {"encendida": True, "estacion": "B", "pista": "Nuevo - Tema", "volumen": 50}

    def m(e, estacion, antes):
        return L.musica_sonando(e, "yo", "yo", estacion, antes)
    assert m(ya, "B", "Viejo - Tema") is True
    assert m({**ya, "pista": "Viejo - Tema"}, "B", "Viejo - Tema") is False
    assert m({**ya, "pista": None}, "B", "Viejo - Tema") is False
    assert m({**ya, "estacion": "A"}, "B", "Viejo - Tema") is False
    assert m({**ya, "encendida": False}, "B", None) is False
    assert m(ya, "B", None) is True
    assert m(None, "B", None) is False


def test_musica_sonando_compara_la_cadena():
    e = {"encendida": True, "estacion": "Rock", "usuario": "juan", "pista": "x"}
    assert L.musica_sonando(e, "yo", "juan", "Rock", None) is True
    assert L.musica_sonando(e, "yo", "yo", "Rock", None) is False
    assert L.musica_sonando(e, "yo", "juan", "Rock", "x") is False


def test_es_la_que_suena():
    ajena = {"encendida": True, "estacion": "Rock", "usuario": "juan"}
    assert L.es_la_que_suena(ajena, "yo", "juan", "Rock") is True
    assert L.es_la_que_suena(ajena, "yo", "yo", "Rock") is False
    propia = {"encendida": True, "estacion": "Rock", "usuario": None}
    assert L.es_la_que_suena(propia, "yo", "juan", "Rock") is False
    assert L.es_la_que_suena(propia, "yo", "yo", "Rock") is True
    assert L.es_la_que_suena({**ajena, "encendida": False}, "yo", "juan", "Rock") is False


def test_rotulos():
    o = lambda *n: [{"usuario": x.lower(), "nombre": x} for x in n]        # noqa: E731
    assert L.rotulo_oyentes([]) == "" and L.rotulo_oyentes(None) == ""
    assert L.rotulo_oyentes(o("Ana")) == "Ana"
    assert L.rotulo_oyentes(o("Ana", "Juan")) == "Ana, Juan"
    assert L.rotulo_oyentes(o("Ana", "Juan", "Eva", "Leo")) == "Ana, Juan +2"
    assert L.rotulo_cadena(CADENAS[0], 0) == "Tu cadena"
    assert L.rotulo_cadena(CADENAS[1], 1) == "Cadena de Juan"
    assert L.rotulo_cadena({"usuario": "sin", "nombre": "", "emisoras": []}, 2) == "Cadena de sin"


def test_cadenas_o_de_estado():
    una = L.cadenas_o_de_estado(None, {"estaciones": ["A", "B"]})
    assert una == [{"usuario": "", "nombre": "", "emisoras": [{"nombre": "A", "icono": None, "oyentes": []},
                                                              {"nombre": "B", "icono": None, "oyentes": []}]}]
    assert L.cadenas_o_de_estado({"cadenas": CADENAS}, None) is CADENAS
    caida = L.cadenas_o_de_estado(None, None)
    assert len(caida) == 1 and caida[0]["emisoras"] == []
    assert len(L.cadenas_o_de_estado({"cadenas": []}, {"estaciones": ["A"]})[0]["emisoras"]) == 1


def test_cadenas_del_dial_y_paso_ciclico():
    assert [c["usuario"] for c in L.cadenas_del_dial(CADENAS)] == ["yo", "juan"]
    vacia = [{"usuario": "yo", "nombre": "Yo", "emisoras": []}, CADENAS[1]]
    assert [c["usuario"] for c in L.cadenas_del_dial(vacia)] == ["yo", "juan"]
    assert L.paso_ciclico(3, 2, +1) == 0 and L.paso_ciclico(3, 0, -1) == 2 and L.paso_ciclico(1, 0, +1) == 0


def test_emisora_al_entrar():
    assert L.emisora_al_entrar(CADENAS[1], "Cumbia") == "Cumbia"
    assert L.emisora_al_entrar(CADENAS[1], "Nada") == "Rock"          # la que tiene oyentes
    assert L.emisora_al_entrar(CADENAS[0], None) == "Rock"
    assert L.emisora_al_entrar(CADENAS[2], None) is None


def test_dial_inicial():
    c = L.cadenas_del_dial(CADENAS)
    assert L.dial_inicial(c, {"encendida": True, "estacion": "Cumbia", "usuario": "juan"}) == (1, "Cumbia")
    assert L.dial_inicial(c, {"encendida": True, "estacion": "Jazz", "usuario": None}) == (0, "Jazz")
    assert L.dial_inicial(c, {"encendida": True, "estacion": "Rock", "usuario": "nadie"}) == (0, "Rock")
    assert L.dial_inicial(c, None) == (0, "Rock")
    # "Jazz" de una cadena que no está: no se centra en la "Jazz" propia
    assert L.dial_inicial(c, {"encendida": True, "estacion": "Jazz", "usuario": "nadie"}) == (0, "Rock")


def test_pedido_sintonizar():
    for sin_usuario in ("", None):
        assert L.pedido_sintonizar(sin_usuario, "Jazz") == ("/sintonizar", {"estacion": "Jazz"})
    assert L.pedido_sintonizar("juan", "Cumbia") == ("/api/sintonizar", {"usuario": "juan", "estacion": "Cumbia"})


def test_fuente_logo():
    iconos = {"Rock": "/home/yo/.config/cassette-fm/iconos/rock.png"}
    assert L.fuente_logo(CADENAS, 0, CADENAS[0]["emisoras"][0], iconos) == ("archivo", iconos["Rock"])
    assert L.fuente_logo(CADENAS, 0, CADENAS[0]["emisoras"][0], {}) == ("url", "/api/icono/yo/Rock?v=1")
    assert L.fuente_logo(CADENAS, 1, CADENAS[1]["emisoras"][1], iconos) == ("url", "/api/icono/juan/Cumbia?v=z")
    assert L.fuente_logo(CADENAS, 1, CADENAS[1]["emisoras"][0], iconos) is None    # la "Rock" de Juan no es la propia
    assert L.fuente_logo(CADENAS, 0, CADENAS[0]["emisoras"][1], {}) is None


def test_ease_out_quad():
    assert L.ease_out_quad(0) == 0 and L.ease_out_quad(1) == 1 and L.ease_out_quad(0.5) == 0.75
    assert L.ease_out_quad(-1) == 0 and L.ease_out_quad(2) == 1


def test_fuera_del_aire_dice_lo_mismo_en_todas_las_puntas():
    """El applet (logic.js), la terminal, el dial de logos y la web muestran el mismo texto."""
    textos = []
    for ruta in ("applet/cassette-fm@cassette-fm/logic.js", "relay/web/social.js"):
        m = re.search(r'FUERA_DEL_AIRE = "([^"]+)"', (RAIZ / ruta).read_text(encoding="utf-8"))
        textos.append(m.group(1))
    assert textos == [L.FUERA_DEL_AIRE, L.FUERA_DEL_AIRE] == ["fuera del aire", "fuera del aire"]


SIN_PREMIUM = [
    {"usuario": "yo", "nombre": "Yo", "emisoras": [
        {"nombre": "Rock", "tipo": "mp3", "disponible": True, "icono": None, "oyentes": []},
        {"nombre": "Pop", "tipo": "spotify", "disponible": False, "icono": None, "oyentes": []}]},
    {"usuario": "juan", "nombre": "Juan", "emisoras": [
        {"nombre": "Lista", "tipo": "spotify", "disponible": False, "icono": None,
         "oyentes": [{"usuario": "ana", "nombre": "Ana"}]},
        {"nombre": "Cumbia", "tipo": "mp3", "disponible": True, "icono": None, "oyentes": []}]},
    {"usuario": "eva", "nombre": "Eva", "emisoras": [
        {"nombre": "Solo", "tipo": "spotify", "disponible": False, "icono": None, "oyentes": []}]},
]


def test_solo_premium_y_disponible():
    assert L.SOLO_PREMIUM == "Solo disponible con una cuenta de Spotify Premium"
    assert L.disponible({"nombre": "A"}) is True                  # ausente: radio vieja
    assert L.disponible({"nombre": "A", "disponible": True}) is True
    assert L.disponible({"nombre": "A", "disponible": False}) is False


def test_emisora_disponible():
    assert L.emisora_disponible(SIN_PREMIUM[0], "Pop") is False
    assert L.emisora_disponible(SIN_PREMIUM[0], "Rock") is True
    assert L.emisora_disponible(SIN_PREMIUM[0], "Nada") is True
    assert L.emisora_disponible(SIN_PREMIUM[0], None) is True


def test_emisora_al_entrar_prefiere_una_disponible():
    assert L.emisora_al_entrar(SIN_PREMIUM[1], None) == "Cumbia"      # la de los oyentes no se puede tocar
    assert L.emisora_al_entrar(SIN_PREMIUM[1], "Lista") == "Lista"    # la recordada se respeta
    assert L.emisora_al_entrar(SIN_PREMIUM[2], None) == "Solo"        # si no hay ninguna, la primera
    assert L.emisora_al_entrar(SIN_PREMIUM[0], None) == "Rock"


def test_dial_inicial_sin_lo_que_suena_abre_en_una_disponible():
    c = L.cadenas_del_dial(SIN_PREMIUM)
    assert L.dial_inicial(c, {"encendida": True, "estacion": "Cumbia", "usuario": "juan"}) == (1, "Cumbia")
    assert L.dial_inicial(c, None) == (0, "Rock")


def test_ayuda_del_dial():
    assert L.ayuda_del_dial(False, False, 50) == L.SOLO_PREMIUM
    assert L.ayuda_del_dial(True, False, 50) == L.barra_volumen(50)
    assert L.ayuda_del_dial(True, True, 50) == "Muteada"
    assert L.ayuda_del_dial(True, True, 0) == "Apagada"


def test_es_enter():
    assert L.es_enter("Return") and L.es_enter("KP_Enter")
    assert not L.es_enter("Escape") and not L.es_enter(None)


def test_solo_premium_dice_lo_mismo_en_el_applet():
    m = re.search(r'SOLO_PREMIUM = "([^"]+)"',
                  (RAIZ / "applet/cassette-fm@cassette-fm/logic.js").read_text(encoding="utf-8"))
    assert m.group(1) == L.SOLO_PREMIUM
