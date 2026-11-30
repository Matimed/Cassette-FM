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
    assert d.tecla(ord("x")) is None


def test_dial_esta_en_la_cli():
    import pytest
    from cassette_fm.cli import main
    with pytest.raises(SystemExit) as e:
        main(["dial", "--help"])
    assert e.value.code == 0
