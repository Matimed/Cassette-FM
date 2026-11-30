import json

import pytest

from cassette_fm import waybar as w
from cassette_fm.cli import main

SONANDO = {"encendida": True, "estacion": "Rock", "usuario": None, "pista": "Tema", "volumen": 70,
           "monitor_local": True, "oyentes": 2, "aviso": None}


def test_alturas_como_el_applet():
    # los valores de applet/…/puntos.js (que redondea con el Math.round de JS, no con el round de Python)
    assert [w.alturas(ms) for ms in (0, 90, 50000)] == [[3, 4, 1, 3], [3, 3, 2, 3], [3, 2, 3, 3]]


def test_barritas_en_braille():
    assert w.barritas(0) == "⣾⣰"              # columnas 3 y 4 | 1 y 3, contando desde abajo
    assert len({w.barritas(ms) for ms in range(0, 2000, 90)}) > 3      # se mueven


def test_modulo_sonando_propia():
    m = w.modulo(SONANDO, 0)
    assert m == {"text": "⣾⣰ Rock", "tooltip": "Rock\nTema\nVolumen 70\n2 oyentes", "class": "sonando"}


def test_modulo_ajena_y_un_oyente():
    m = w.modulo({"encendida": True, "estacion": "Cumbia", "usuario": "juan", "pista": None, "volumen": 50,
                  "oyentes": 1})
    assert m["text"].endswith(" Cumbia · @juan")
    assert m["tooltip"] == "Cumbia · @juan\nVolumen 50\n1 oyente"


def test_modulo_muda_solo_el_nombre():
    m = w.modulo({**SONANDO, "monitor_local": False, "oyentes": 1})
    assert m["text"] == "Rock" and m["class"] == "muda"
    assert m["tooltip"] == "Rock\nTema\nVolumen 70\n1 oyente\nNo se oye en esta PC"


def test_modulo_sin_bus_no_inventa_oyentes():
    m = w.modulo({"encendida": True, "estacion": "Rock", "volumen": 70})
    assert m["tooltip"] == "Rock\nVolumen 70" and m["class"] == "sonando"


def test_modulo_sin_nombre_no_desaparece():
    assert w.modulo({"encendida": True, "estacion": None, "volumen": 70, "monitor_local": False})["text"] == "cassette-fm"


def test_modulo_apagada_es_el_casete():
    m = w.modulo({"encendida": False, "estacion": "Rock", "volumen": 40, "aviso": "sin red"})
    assert m == {"text": w.CASETE_NERD, "tooltip": "Apagada · volumen 40\nsin red", "class": "apagada"}


def test_modulo_caida():
    assert w.modulo(None) == {"text": w.CASETE_NERD, "tooltip": "cassette-fm no responde", "class": "caida"}


def test_modulo_con_otros_glifos():
    sin_nada = w.Glifos(casete=w.CASETE_TEXTO, braille=False)
    assert w.modulo(SONANDO, 0, sin_nada)["text"] == "Rock"          # sin Braille: solo el nombre
    assert w.modulo(None, 0, sin_nada)["text"] == "casete"


# --- los glifos según las fuentes instaladas ---

def _fuentes(por_codigo: dict[int, list[str]]):
    return lambda codigo: por_codigo.get(codigo, [])


def test_glifos_con_nerd_font_y_braille():
    familias = _fuentes({0xF09D4: ["JetBrainsMono Nerd Font"], 0x28FF: ["DejaVu Sans"]})
    assert w.elegir_glifos(familias) == w.Glifos(casete=w.CASETE_NERD, braille=True)


def test_glifos_unifont_csur_no_cuenta_como_casete():
    # U+F09D4 es de uso privado: Unifont CSUR tiene ahí otro dibujo
    familias = _fuentes({0xF09D4: ["Unifont CSUR"], 0x1F4FC: ["Noto Color Emoji"]})
    assert w.elegir_glifos(familias).casete == w.CASETE_EMOJI


def test_glifos_sin_ninguna_fuente():
    assert w.elegir_glifos(_fuentes({})) == w.Glifos(casete=w.CASETE_TEXTO, braille=False)


def test_familias_fc_sin_fc_list(monkeypatch):
    import subprocess

    def sin_fc_list(*a, **k):
        raise FileNotFoundError("fc-list")
    monkeypatch.setattr(subprocess, "run", sin_fc_list)
    assert w.familias_fc(0x28FF) == []


# --- el bucle, con un reloj falso ---

class Reloj:
    def __init__(self):
        self.t = 0.0
        self.esperas = []

    def ahora(self):
        return self.t

    def dormir(self, segundos):
        self.esperas.append(segundos)
        self.t += segundos


def test_apagada_consulta_cada_segundo_y_escribe_una_vez():
    reloj, leidas, escritas = Reloj(), [], []

    def leer():
        leidas.append(reloj.t)
        return {"encendida": False, "volumen": 1}
    assert w.correr(leer, escritas.append, reloj.dormir, reloj.ahora, vueltas=3) == 0
    assert len(leidas) == 3 and len(escritas) == 1 and reloj.esperas == [1.0, 1.0, 1.0]


def test_sonando_anima_cada_cuadro_y_consulta_cada_segundo():
    reloj, leidas, escritas = Reloj(), [], []

    def leer():
        leidas.append(reloj.t)
        return SONANDO
    w.correr(leer, escritas.append, reloj.dormir, reloj.ahora, vueltas=13)
    assert set(reloj.esperas) == {w.CUADRO}
    assert len(leidas) == 2                                  # t=0 y t≈1,08 (el cuadro 13)
    assert len(escritas) > 3                                 # las barritas cambian entre cuadros
    assert all(json.loads(l)["text"].endswith(" Rock") for l in escritas)


def test_correr_sobrevive_a_la_radio_caida():
    reloj, escritas = Reloj(), []
    estados = iter([None, {"encendida": False, "volumen": 1}])
    w.correr(lambda: next(estados), escritas.append, reloj.dormir, reloj.ahora, vueltas=2)
    assert [json.loads(l)["class"] for l in escritas] == ["caida", "apagada"]


def test_correr_sale_si_waybar_cierra():
    def escribir(_):
        raise BrokenPipeError
    assert w.correr(lambda: None, escribir, lambda s: None) == 0


def test_waybar_esta_en_la_cli():
    with pytest.raises(SystemExit) as e:
        main(["waybar", "--help"])
    assert e.value.code == 0


def test_waybar_en_la_cli_lee_el_estado_y_escribe(monkeypatch, capsys):
    from cassette_fm import cli
    pedidos = []

    def llamar(puerto, metodo, ruta, cuerpo=None, timeout=10):
        pedidos.append((metodo, ruta, timeout))
        raise cli._ServicioCaido("no corre")

    def correr(leer, escribir, **k):
        escribir(json.dumps(w.modulo(leer())))
        return 0
    monkeypatch.setattr(cli, "_llamar", llamar)
    monkeypatch.setattr(w, "correr", correr)
    monkeypatch.setattr(w, "familias_fc", lambda codigo: [])
    assert cli.main(["waybar", "--puerto", "1"]) == 0
    assert pedidos == [("GET", "/estado", 2)]
    assert json.loads(capsys.readouterr().out)["class"] == "caida"


@pytest.mark.parametrize("respuesta", [ValueError("no es JSON"), ["una", "lista"]])
def test_waybar_en_la_cli_sobrevive_a_una_respuesta_rara(monkeypatch, capsys, respuesta):
    # otra cosa escuchando en el puerto: el módulo lo muestra como "no responde" en vez de morirse
    from cassette_fm import cli

    def llamar(*a, **k):
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta

    def correr(leer, escribir, **k):
        escribir(json.dumps(w.modulo(leer())))
        return 0
    monkeypatch.setattr(cli, "_llamar", llamar)
    monkeypatch.setattr(w, "correr", correr)
    monkeypatch.setattr(w, "familias_fc", lambda codigo: [])
    assert cli.main(["waybar", "--puerto", "1"]) == 0
    assert json.loads(capsys.readouterr().out)["class"] == "caida"
