from cassette_fm import dial_terminal as d

CADENAS = [
    {"usuario": "yo", "nombre": "Yo", "emisoras": [
        {"nombre": "Rock", "oyentes": []},
        {"nombre": "Jazz", "oyentes": [{"usuario": "ana", "nombre": "Ana"}]}]},
    {"usuario": "eva", "nombre": "Eva", "emisoras": []},
    {"usuario": "juan", "nombre": "Juan", "emisoras": [
        {"nombre": "Rock", "oyentes": []},
        {"nombre": "Cumbia", "oyentes": []}]},
]


def _emisoras(filas):
    return [(f.usuario, f.emisora) for f in filas if f.emisora is not None]


def test_armar_filas_como_cassette_cadenas():
    filas = d.armar_filas(CADENAS, {"encendida": True, "estacion": "Rock", "usuario": "juan"})
    assert [f.texto for f in filas if f.emisora is None] == ["Yo (@yo)", "Eva (@eva)", "Juan (@juan)"]
    assert _emisoras(filas) == [("yo", "Rock"), ("yo", "Jazz"), ("juan", "Rock"), ("juan", "Cumbia")]
    suenan = [(f.usuario, f.emisora) for f in filas if f.suena]
    assert suenan == [("juan", "Rock")]                       # la misma emisora en dos cadenas: solo la de Juan
    jazz = next(f for f in filas if f.emisora == "Jazz")
    assert jazz.oyentes == "Ana"


def test_la_fila_que_suena_fuera_del_aire_lo_dice():
    filas = d.armar_filas(CADENAS, {"encendida": True, "estacion": "Rock", "usuario": "juan", "fuera_del_aire": True})
    assert [(f.usuario, f.emisora) for f in filas if f.fuera_del_aire] == [("juan", "Rock")]
    assert d.texto_de_fila(next(f for f in filas if f.fuera_del_aire)).endswith("fuera del aire")
    normales = d.armar_filas(CADENAS, {"encendida": True, "estacion": "Rock", "usuario": "juan"})
    assert not any(f.fuera_del_aire for f in normales)
    assert "fuera del aire" not in "".join(d.texto_de_fila(f) for f in normales)


def test_suena_la_propia_con_usuario_null():
    filas = d.armar_filas(CADENAS, {"encendida": True, "estacion": "Rock", "usuario": None})
    assert [(f.usuario, f.emisora) for f in filas if f.suena] == [("yo", "Rock")]
    apagada = d.armar_filas(CADENAS, {"encendida": False, "estacion": "Rock", "usuario": None})
    assert not any(f.suena for f in apagada)


def test_inicial_en_lo_que_suena_o_en_la_primera_emisora():
    filas = d.armar_filas(CADENAS, {"encendida": True, "estacion": "Cumbia", "usuario": "juan"})
    assert filas[d.inicial(filas)].emisora == "Cumbia"
    filas = d.armar_filas(CADENAS, {"encendida": False})
    assert filas[d.inicial(filas)].emisora == "Rock" and filas[d.inicial(filas)].usuario == "yo"


def test_mover_saltea_titulos_y_da_la_vuelta():
    filas = d.armar_filas(CADENAS, {"encendida": False})
    i = d.inicial(filas)                                       # Rock de yo
    i = d.mover(filas, i, +1)
    assert filas[i].emisora == "Jazz"
    i = d.mover(filas, i, +1)                                  # saltea "Eva" (vacía) y "Juan"
    assert (filas[i].usuario, filas[i].emisora) == ("juan", "Rock")
    i = d.mover(filas, d.mover(filas, i, +1), +1)              # después de Cumbia vuelve al principio
    assert (filas[i].usuario, filas[i].emisora) == ("yo", "Rock")
    assert (filas[d.mover(filas, i, -1)].usuario, filas[d.mover(filas, i, -1)].emisora) == ("juan", "Cumbia")


def test_saltar_cadena_va_a_la_primera_emisora_de_la_otra():
    filas = d.armar_filas(CADENAS, {"encendida": False})
    i = d.inicial(filas)
    i = d.saltar_cadena(filas, i, +1)                          # Eva no tiene emisoras: va a Juan
    assert (filas[i].usuario, filas[i].emisora) == ("juan", "Rock")
    i = d.saltar_cadena(filas, i, +1)                          # da la vuelta
    assert (filas[i].usuario, filas[i].emisora) == ("yo", "Rock")
    assert filas[d.saltar_cadena(filas, i, -1)].usuario == "juan"


def test_sin_emisoras_no_se_rompe():
    filas = d.armar_filas([{"usuario": "", "nombre": "", "emisoras": []}], {})
    assert d.inicial(filas) == 0 and d.mover(filas, 0, 1) == 0 and d.saltar_cadena(filas, 0, 1) == 0


def test_pedido_de_sintonia_propia_o_ajena():
    filas = d.armar_filas(CADENAS, {"encendida": False})
    propia = next(f for f in filas if f.usuario == "yo" and f.emisora == "Jazz")
    ajena = next(f for f in filas if f.usuario == "juan" and f.emisora == "Cumbia")
    assert d.pedido_sintonizar(propia) == ("/sintonizar", {"estacion": "Jazz"}, 10)
    assert d.pedido_sintonizar(ajena) == ("/api/sintonizar", {"usuario": "juan", "estacion": "Cumbia"}, 20)


def test_tecla():
    import curses
    assert d.tecla(curses.KEY_UP) == "arriba" and d.tecla(curses.KEY_DOWN) == "abajo"
    assert d.tecla(curses.KEY_LEFT) == "cadena_anterior" and d.tecla(curses.KEY_RIGHT) == "cadena_siguiente"
    assert d.tecla(10) == d.tecla(13) == d.tecla(curses.KEY_ENTER) == "sintonizar"
    assert d.tecla(ord("+")) == "subir" and d.tecla(ord("-")) == "bajar"
    assert d.tecla(ord(" ")) == "alternar" and d.tecla(ord("q")) == d.tecla(27) == "salir"
    assert d.tecla(ord("s")) == "saltar_tema"
    assert d.tecla(ord("x")) is None


def test_dial_esta_en_la_cli():
    import pytest
    from cassette_fm.cli import main
    with pytest.raises(SystemExit) as e:
        main(["dial", "--help"])
    assert e.value.code == 0


def test_hay_que_prender_para_oir_aca():
    assert d.hay_que_prender({"encendida": False})
    assert d.hay_que_prender({"encendida": True, "monitor_local": False})     # suena para otro, no acá
    assert not d.hay_que_prender({"encendida": True, "monitor_local": True})
    assert not d.hay_que_prender({"encendida": True})                          # sin bus de audio: si suena, se oye


def test_elegir_sintoniza_y_prende_si_hace_falta():
    filas = d.armar_filas(CADENAS, {"encendida": False})
    cumbia = next(f for f in filas if f.emisora == "Cumbia")
    pedidos = []

    def llamar(metodo, ruta, cuerpo=None, timeout=10):
        pedidos.append(ruta)
        return {"encendida": True, "monitor_local": ruta == "/encender"}
    assert d.elegir(cumbia, {"encendida": False}, llamar)["monitor_local"] is True
    assert pedidos == ["/api/sintonizar", "/encender"]


def test_elegir_la_que_ya_suena_solo_la_prende():
    estado = {"encendida": True, "estacion": "Cumbia", "usuario": "juan", "monitor_local": False}
    filas = d.armar_filas(CADENAS, estado)
    cumbia = next(f for f in filas if f.emisora == "Cumbia")
    pedidos = []

    def llamar(metodo, ruta, cuerpo=None, timeout=10):
        pedidos.append(ruta)
        return {**estado, "monitor_local": True}
    d.elegir(cumbia, estado, llamar)
    assert pedidos == ["/encender"]
    pedidos.clear()
    d.elegir(cumbia, {**estado, "monitor_local": True}, llamar)                # ya suena y se oye: nada
    assert pedidos == []


def test_sintonizar_es_el_mismo_dial():
    import pytest
    from cassette_fm.cli import main
    with pytest.raises(SystemExit) as e:
        main(["sintonizar", "--help"])
    assert e.value.code == 0


def test_dial_sin_terminal_lo_dice(capsys, monkeypatch):
    from cassette_fm import cli
    monkeypatch.setattr(cli, "_llamar", lambda *a, **k: {"encendida": False})
    assert cli.main(["sintonizar"]) == 1
    assert "terminal" in capsys.readouterr().err


# --- el bucle con una pantalla de curses falsa: `cerrar_al_elegir` (el dial de `--ventana`) ---

class PantallaFalsa:
    def __init__(self, teclas):
        self.teclas = list(teclas)

    def keypad(self, si):
        pass

    def timeout(self, ms):
        pass

    def getmaxyx(self):
        return (24, 80)

    def erase(self):
        pass

    def refresh(self):
        pass

    def addnstr(self, *args):
        pass

    def getch(self):
        return self.teclas.pop(0) if self.teclas else -1


def _correr_dial(monkeypatch, cerrar, falla=False):
    pantalla = PantallaFalsa([10, ord("q")])          # Enter y después q
    monkeypatch.setattr(d.curses, "wrapper", lambda funcion: funcion(pantalla))
    monkeypatch.setattr(d.curses, "curs_set", lambda n: None)
    pedidos = []

    def llamar(metodo, ruta, cuerpo=None, timeout=10):
        pedidos.append(ruta)
        if ruta == "/api/cadenas":
            return {"cadenas": CADENAS}
        if ruta == "/sintonizar":
            if falla:
                raise RuntimeError("no se pudo")
            return {"encendida": True, "monitor_local": True, "estacion": "Rock", "usuario": None}
        return {"encendida": False}
    codigo = d.correr(llamar, lambda estado: "", RuntimeError, cerrar_al_elegir=cerrar)
    return codigo, pantalla, pedidos


def test_la_s_salta_el_tema_sin_cerrar(monkeypatch):
    pantalla = PantallaFalsa([ord("s"), ord("q")])
    monkeypatch.setattr(d.curses, "wrapper", lambda funcion: funcion(pantalla))
    monkeypatch.setattr(d.curses, "curs_set", lambda n: None)
    pedidos = []

    def llamar(metodo, ruta, cuerpo=None, timeout=10):
        pedidos.append((metodo, ruta))
        return {"cadenas": CADENAS} if ruta == "/api/cadenas" else {"encendida": True, "estacion": "Rock"}
    assert d.correr(llamar, lambda estado: "", RuntimeError, cerrar_al_elegir=True) == 0
    assert ("POST", "/saltar") in pedidos and pantalla.teclas == []     # la s no cierra: siguió hasta la q


def test_en_ventana_enter_sintoniza_y_cierra(monkeypatch):
    codigo, pantalla, pedidos = _correr_dial(monkeypatch, cerrar=True)
    assert codigo == 0 and "/sintonizar" in pedidos
    assert pantalla.teclas == [ord("q")]                # no llegó a leer la q: ya había cerrado


def test_en_la_terminal_enter_deja_la_lista_abierta(monkeypatch):
    codigo, pantalla, pedidos = _correr_dial(monkeypatch, cerrar=False)
    assert codigo == 0 and "/sintonizar" in pedidos and pantalla.teclas == []


def test_en_ventana_si_falla_queda_abierto(monkeypatch):
    codigo, pantalla, _ = _correr_dial(monkeypatch, cerrar=True, falla=True)
    assert codigo == 0 and pantalla.teclas == []        # mostró el error y siguió hasta la q


# --- emisoras que esta PC no puede tocar (Spotify sin Premium) ---

SIN_PREMIUM = [
    {"usuario": "yo", "nombre": "Yo", "emisoras": [
        {"nombre": "Pop", "tipo": "spotify", "disponible": False, "oyentes": []},
        {"nombre": "Rock", "tipo": "mp3", "disponible": True, "oyentes": []}]},
]


def test_armar_filas_marca_las_no_disponibles():
    filas = d.armar_filas(SIN_PREMIUM, {"encendida": False})
    assert [(f.emisora, f.disponible) for f in filas if f.emisora] == [("Pop", False), ("Rock", True)]
    viejas = d.armar_filas(CADENAS, {"encendida": False})                    # sin el campo: disponibles
    assert all(f.disponible for f in viejas)


def test_texto_de_fila_dice_que_hace_falta_premium():
    filas = d.armar_filas(SIN_PREMIUM, {"encendida": False})
    assert d.texto_de_fila(filas[1]).endswith("(solo con Spotify Premium)")
    assert "Premium" not in d.texto_de_fila(filas[2])


def test_inicial_prefiere_una_disponible_si_no_suena_nada():
    filas = d.armar_filas(SIN_PREMIUM, {"encendida": False})
    assert filas[d.inicial(filas)].emisora == "Rock"
    solo = d.armar_filas([{"usuario": "yo", "nombre": "Yo", "emisoras": [
        {"nombre": "Pop", "disponible": False, "oyentes": []}]}], {"encendida": False})
    assert solo[d.inicial(solo)].emisora == "Pop"


def test_elegir_una_no_disponible_no_pide_nada():
    filas = d.armar_filas(SIN_PREMIUM, {"encendida": False})

    def llamar(*a, **k):
        raise AssertionError("no tendría que llamar a la radio")
    estado = {"encendida": False}
    assert d.elegir(filas[1], estado, llamar) is estado


def test_enter_sobre_una_no_disponible_avisa_en_la_linea_de_estado(monkeypatch):
    pantalla = PantallaFalsa([ord("j"), 10, ord("q")])    # arranca en Rock, j da la vuelta a Pop, Enter, q
    textos = []
    pantalla.addnstr = lambda y, x, texto, *a: textos.append(texto)
    monkeypatch.setattr(d.curses, "wrapper", lambda funcion: funcion(pantalla))
    monkeypatch.setattr(d.curses, "curs_set", lambda n: None)
    pedidos = []

    def llamar(metodo, ruta, cuerpo=None, timeout=10):
        pedidos.append(ruta)
        if ruta == "/api/cadenas":
            return {"cadenas": SIN_PREMIUM}
        return {"encendida": False}
    assert d.correr(llamar, lambda estado: "", RuntimeError, cerrar_al_elegir=True) == 0
    assert "/sintonizar" not in pedidos and pantalla.teclas == []     # no cerró: siguió hasta la q
    assert any("Solo disponible con una cuenta de Spotify Premium" in t for t in textos)
