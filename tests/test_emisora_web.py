"""`crear_emisora` desde el sitio: todo lo que llega es dato hostil. Cada pedido malo termina en un error de texto fijo,
sin escribir `estaciones.json` y sin llamar a nada (ni a Spotify, ni a `crear`, ni a la radio, ni a una notificación)."""
import json
import os
import re

import pytest

from cassette_fm import emisora_web
from cassette_fm.config import Config, Rutas
from cassette_fm.emisora_web import (CREACIONES_POR_HORA, INTENTOS_POR_MINUTO, CreadorWeb, Pedido, PedidoInvalido, nombre_valido,
                                     validar_pedido)
from cassette_fm.origenes_web import carpetas_libres, id_de_carpeta

ALIAS = {"puck": "am_puck", "dora": "ef_dora", "siwis": "ff_siwis"}
PLAYLIST = "4iHcTVQbU4QvIJV5Xao0fs"
ERRORES = {v for k, v in vars(emisora_web).items() if k.startswith("E_")}


def _con_musica(base, *partes):
    carpeta = base.joinpath(*partes)
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / "uno.mp3").write_bytes(b"x")
    return carpeta


@pytest.fixture
def mundo(tmp_path, monkeypatch):
    """Una raíz de música con `Rock`, una carpeta de afuera y los alias de cassette-dj; todo en tmp_path."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    (tmp_path / "xdg" / "cassette-dj").mkdir(parents=True)
    (tmp_path / "xdg" / "cassette-dj" / "config.toml").write_text(
        '[voces]\n' + "".join(f'{a} = "{v}"\n' for a, v in ALIAS.items()))
    raiz = tmp_path / "Musica"
    rock = _con_musica(raiz, "Rock")
    rutas = Rutas(tmp_path / "c.toml", tmp_path / "s" / "e.json", tmp_path / "ca" / "d.json", tmp_path)
    existentes = [{"nombre": "Vieja", "fuente": {"spotify": "spotify:playlist:63xdHPD31lRpaR31ZzRcgc"},
                   "dj": {"idioma": "en", "voz": "puck"}}]
    rutas.emisoras.write_text(json.dumps(existentes))

    class Mundo:
        pass
    m = Mundo()
    m.tmp, m.raiz, m.rock, m.rutas, m.cfg, m.existentes = tmp_path, raiz, rock, rutas, Config(raiz_musica=raiz), existentes
    m.id_rock = id_de_carpeta(rock.resolve())
    m.antes = rutas.emisoras.read_text()
    return m


def _pedido(**campos):
    return {"tipo": "crear_emisora", "id": "o1", "nombre": "Nueva", **campos}


def _validar(m, mensaje, carpetas=None):
    return validar_pedido(mensaje, m.existentes, ALIAS,
                          carpetas_libres(m.raiz, m.existentes) if carpetas is None else carpetas, m.raiz)


# --- el camino bueno ---

def test_una_playlist_se_acepta_y_la_pc_arma_el_texto(mundo):
    p = _validar(mundo, _pedido(spotify=PLAYLIST))
    assert p == Pedido("Nueva", f"spotify:playlist:{PLAYLIST}", None, None)


def test_una_carpeta_se_acepta_con_su_ruta_resuelta_y_voz_e_idioma(mundo):
    p = _validar(mundo, _pedido(carpeta=mundo.id_rock, voz="dora", idioma="es"))
    assert p == Pedido("Nueva", str(mundo.rock.resolve()), "dora", "es")


def test_el_nombre_se_normaliza_y_se_recorta():
    assert nombre_valido("  Cafe\u0301 del Mar  ") == "Café del Mar"
    assert nombre_valido("\uff32\uff4f\uff43\uff4b") == "Rock"            # NFKC: «Ｒｏｃｋ» ancho completo
    assert nombre_valido("a\u0301\u0323 b") is not None and nombre_valido("a" + "\u0301" * 2) is not None    # dos marcas: pasa
    assert nombre_valido("a\u00a0b") == "a b"                               # el espacio duro cae en un espacio
    assert nombre_valido("Rock 80's (en vivo)!") == "Rock 80's (en vivo)!"


# --- nombres hostiles ---

NOMBRES_MALOS = [
    "../x", "a/b", "a\\b", ".oculta", "-opcion", "--version",
    "$(reboot)", "`id`", ";rm -rf ~", "a\x00b", "a\nb", "a\tb", "a\rb",
    "\u202e", "ab\u202ecd", "\u200b", "ab\u200bcd", "a\ufeffb", "a\u2028b", "\ud800", "a\ue000b", "a\u0378b",
    "x" * 61, "", "   ", "\u200b ", "...", "((", "a|b", "a&b", "a<b>", "<img src=x onerror=alert(1)>", "a;b", "a\"b", "~/x",
    "a*b", "a=b", "a%b", "a{b}", "a[b]", "a#b", "a^b", "a@b", "a\\x", "🎸", "C:\\x",
    # invisibles (Default_Ignorable_Code_Point), marcas combinantes de más
    "\u3164", "\uffa0", "Rock\ufe0f", "Rock\u034f", "R\u180bock", "Rock\U000e0100", "Ro\u00adck", "Ro\u2060ck", "Ro\u115fck",
    "Ro\u1160ck", "Ro\u17b4ck", "Ro\u17b5ck", "Ro\u180fck", "Ro\u206fck", "\ufeffRock", "Rock\U000e0001", "\u3164 ", "Rock\x85", "\x1fRock", "Rock\x1c",
    "a" + "\u0301" * 59, "x\u0302\u0303\u0301\u0300", "1\u0301\u0302\u0303", "\u0301\u0302\u0303 a",
    123, True, False, None, ["a"], {"a": 1}, 1.5, b"a",
]


@pytest.mark.parametrize("nombre", NOMBRES_MALOS, ids=[repr(n)[:30] for n in NOMBRES_MALOS])
def test_nombres_malos_son_error_sin_tocar_nada(mundo, nombre):
    llamadas = []
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio=_RadioEspia(llamadas), notificar=lambda *a: llamadas.append(a),
                         crear=lambda *a, **k: llamadas.append(a))
    respuesta = creador.aceptar(_pedido(nombre=nombre, spotify=PLAYLIST))
    assert respuesta == {"ok": False, "error": emisora_web.E_NOMBRE}
    assert mundo.rutas.emisoras.read_text() == mundo.antes and llamadas == [] and creador._cola.empty()


def test_el_nombre_que_falta_es_error(mundo):
    mensaje = _pedido(spotify=PLAYLIST)
    del mensaje["nombre"]
    with pytest.raises(PedidoInvalido) as e:
        _validar(mundo, mensaje)
    assert e.value.args[0] == emisora_web.E_NOMBRE


def test_nombre_de_60_justos_pasa_y_de_61_no():
    assert nombre_valido("a" * 60) == "a" * 60 and nombre_valido("a" * 61) is None


@pytest.mark.parametrize("existente,pedido", [("Vieja", "vieja"), ("Vieja", " VIEJA "), ("Viéja", "Vie\u0301ja"),
                                              ("Vieja", "\uff36\uff49\uff45\uff4a\uff41")])      # «Ｖｉｅｊａ» ancho completo
def test_nombre_repetido_es_error_sin_eco(mundo, existente, pedido):
    mundo.existentes[0]["nombre"] = existente
    with pytest.raises(PedidoInvalido) as e:
        _validar(mundo, _pedido(nombre=pedido, spotify=PLAYLIST))
    assert e.value.args[0] == emisora_web.E_REPETIDA


# --- spotify ---

LINKS_MALOS = [
    f"https://open.spotify.com/playlist/{PLAYLIST}", f"spotify:playlist:{PLAYLIST}", f"{PLAYLIST}?si=abc",
    PLAYLIST + "\n", " " + PLAYLIST, PLAYLIST[:21], PLAYLIST + "x", PLAYLIST[:21] + "-", PLAYLIST[:21] + "ñ",
    "../" + PLAYLIST[:19], "$(reboot)" + PLAYLIST[:13], "", "x" * 1000, "٣" * 22, 123, True, [PLAYLIST], None,
    {"id": PLAYLIST},
]


@pytest.mark.parametrize("spotify", LINKS_MALOS, ids=[repr(n)[:30] for n in LINKS_MALOS])
def test_spotify_que_no_es_un_id_de_22_es_error_sin_tocar_nada(mundo, spotify):
    llamadas = []
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio=_RadioEspia(llamadas), notificar=lambda *a: llamadas.append(a),
                         crear=lambda *a, **k: llamadas.append(a))
    assert creador.aceptar(_pedido(spotify=spotify)) == {"ok": False, "error": emisora_web.E_PLAYLIST}
    assert mundo.rutas.emisoras.read_text() == mundo.antes and llamadas == [] and creador._cola.empty()


# --- carpeta ---

def _carpeta_mala(mundo, que):
    if que == "ruta absoluta":
        return "/etc"
    if que == "ruta relativa":
        return "../etc"
    if que == "ruta de la raíz":
        return str(mundo.raiz)
    if que == "ruta del rock":
        return str(mundo.rock)
    if que == "id inexistente":
        return "0" * 16
    if que == "mayúsculas":
        return mundo.id_rock.upper()
    if que == "17 hex":
        return mundo.id_rock + "0"
    if que == "15 hex":
        return mundo.id_rock[:15]
    if que == "con salto":
        return mundo.id_rock + "\n"
    if que == "no hex":
        return "g" * 16
    if que == "vacía":
        return ""
    return que


@pytest.mark.parametrize("que", ["ruta absoluta", "ruta relativa", "ruta de la raíz", "ruta del rock", "id inexistente",
                                 "mayúsculas", "17 hex", "15 hex", "con salto", "no hex", "vacía", 123, True, None,
                                 [1], {"a": 1}])
def test_carpeta_que_no_es_un_id_conocido_es_error_sin_tocar_nada(mundo, que):
    llamadas = []
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio=_RadioEspia(llamadas), notificar=lambda *a: llamadas.append(a),
                         crear=lambda *a, **k: llamadas.append(a))
    respuesta = creador.aceptar(_pedido(carpeta=_carpeta_mala(mundo, que)))
    assert respuesta == {"ok": False, "error": emisora_web.E_CARPETA}
    assert mundo.rutas.emisoras.read_text() == mundo.antes and llamadas == [] and creador._cola.empty()


def test_un_symlink_dentro_de_la_raiz_que_apunta_afuera_es_error(mundo):
    afuera = _con_musica(mundo.tmp, "afuera")
    (mundo.raiz / "Fuga").symlink_to(afuera)
    # la lista recalculada ya no lo ofrece...
    assert all(c.nombre != "Fuga" for c in carpetas_libres(mundo.raiz, []))
    # ...y aunque el id apuntara a él (una lista vieja, un bug), la ruta se vuelve a resolver y sale de la raíz
    trampa = [emisora_web.Carpeta("a" * 16, "Fuga", mundo.raiz / "Fuga")]
    with pytest.raises(PedidoInvalido) as e:
        _validar(mundo, _pedido(carpeta="a" * 16), carpetas=trampa)
    assert e.value.args[0] == emisora_web.E_CARPETA


def test_un_symlink_que_se_cambio_despues_de_la_lista_es_error(mundo):
    otra = _con_musica(mundo.raiz, "Otra")
    (mundo.raiz / "Atajo").symlink_to(otra)
    lista = carpetas_libres(mundo.raiz, [])
    atajo = next(c for c in lista if c.nombre == "Atajo")
    (mundo.raiz / "Atajo").unlink()
    (mundo.raiz / "Atajo").symlink_to(_con_musica(mundo.tmp, "afuera"))      # entre la lista y el pedido
    with pytest.raises(PedidoInvalido):
        _validar(mundo, _pedido(carpeta=atajo.id), carpetas=[emisora_web.Carpeta(atajo.id, "Atajo", mundo.raiz / "Atajo")])


def test_la_raiz_misma_no_es_una_carpeta_valida(mundo):
    trampa = [emisora_web.Carpeta("b" * 16, "Musica", mundo.raiz)]
    with pytest.raises(PedidoInvalido):
        _validar(mundo, _pedido(carpeta="b" * 16), carpetas=trampa)


def test_una_carpeta_que_se_quedo_sin_musica_es_error(mundo):
    (mundo.rock / "uno.mp3").unlink()
    trampa = [emisora_web.Carpeta(mundo.id_rock, "Rock", mundo.rock.resolve())]
    with pytest.raises(PedidoInvalido):
        _validar(mundo, _pedido(carpeta=mundo.id_rock), carpetas=trampa)


def test_una_carpeta_que_pasa_a_ser_de_una_emisora_ya_no_esta(mundo):
    mundo.existentes.append({"nombre": "Usa", "fuente": {"carpeta": str(mundo.rock)}})
    with pytest.raises(PedidoInvalido) as e:
        _validar(mundo, _pedido(carpeta=mundo.id_rock))
    assert e.value.args[0] == emisora_web.E_CARPETA


def test_la_lista_se_recalcula_en_cada_pedido(mundo):
    """Un id que valía antes y la carpeta ya no está (se borró o se movió): «esa carpeta ya no está disponible»."""
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio=_RadioEspia([]), crear=lambda *a, **k: None)
    assert creador.aceptar(_pedido(carpeta=mundo.id_rock)) == {"ok": True}
    (mundo.rock / "uno.mp3").unlink()
    assert creador.aceptar(_pedido(nombre="Otra", carpeta=mundo.id_rock)) == {"ok": False, "error": emisora_web.E_CARPETA}


# --- peticiones ---

def test_peticiones_por_defecto_activadas_y_se_puede_desactivar(mundo):
    assert _validar(mundo, _pedido(spotify=PLAYLIST)).peticiones is True
    assert _validar(mundo, _pedido(spotify=PLAYLIST, peticiones=False)).peticiones is False
    assert _validar(mundo, _pedido(spotify=PLAYLIST, peticiones=True)).peticiones is True


@pytest.mark.parametrize("valor", ["no", "false", 0, 1, None, [False]])
def test_peticiones_que_no_es_booleano_es_error(mundo, valor):
    with pytest.raises(PedidoInvalido) as e:
        _validar(mundo, _pedido(spotify=PLAYLIST, peticiones=valor))
    assert e.value.args[0] == emisora_web.E_PETICIONES


def test_el_creador_le_pasa_peticiones_a_crear(mundo):
    llamadas = []
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio=_RadioEspia([]),
                         crear=lambda *a, **k: llamadas.append((a, k)))
    creador.iniciar()
    try:
        assert creador.aceptar(_pedido(spotify=PLAYLIST, peticiones=False)) == {"ok": True}
        assert creador.esperar()
    finally:
        creador.cerrar()
    assert llamadas[0][1] == {"peticiones": False}


# --- campos ---

@pytest.mark.parametrize("extra", [{"icono": "/etc/passwd"}, {"ruta": "/etc"}, {"temas": 3}, {"fuente": {"carpeta": "/"}},
                                   {"dj": {"voz": "x"}}, {"publicar": False}, {"": 1}, {"nombre2": "x"}])
def test_campos_de_mas_es_error(mundo, extra):
    llamadas = []
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio=_RadioEspia(llamadas), crear=lambda *a, **k: llamadas.append(a))
    assert creador.aceptar(_pedido(spotify=PLAYLIST, **extra)) == {"ok": False, "error": emisora_web.E_FORMA}
    assert mundo.rutas.emisoras.read_text() == mundo.antes and llamadas == []


def test_los_dos_origenes_a_la_vez_o_ninguno_es_error(mundo):
    for campos in ({"spotify": PLAYLIST, "carpeta": mundo.id_rock}, {}):
        with pytest.raises(PedidoInvalido) as e:
            _validar(mundo, _pedido(**campos))
        assert e.value.args[0] == emisora_web.E_ORIGEN


@pytest.mark.parametrize("mensaje", [None, [], "crear", 3, {"tipo": "crear_emisora"}, {"nombre": "x", "spotify": PLAYLIST}])
def test_pedido_que_no_es_un_objeto_con_id_es_error(mundo, mensaje):
    with pytest.raises(PedidoInvalido) as e:
        _validar(mundo, mensaje)
    assert e.value.args[0] in ERRORES


@pytest.mark.parametrize("ident", [None, 1, True, "", "x" * 101, ["a"]])
def test_id_del_pedido_que_no_es_un_texto_acotado_es_error(mundo, ident):
    with pytest.raises(PedidoInvalido) as e:
        _validar(mundo, {**_pedido(spotify=PLAYLIST), "id": ident})
    assert e.value.args[0] == emisora_web.E_FORMA


# --- voz e idioma ---

@pytest.mark.parametrize("voz", ["am_puck", "ef_dora", "siwis", "nadie", "../x", "$(id)", "", None, 1, True, ["dora"],
                                 "piper:es_AR-daniela-high", "puck\n", "PUCK"])
def test_voz_que_no_es_un_alias_de_la_lista_es_error(mundo, voz):
    with pytest.raises(PedidoInvalido) as e:
        _validar(mundo, _pedido(carpeta=mundo.id_rock, voz=voz))
    assert e.value.args[0] == emisora_web.E_VOZ


@pytest.mark.parametrize("idioma", ["fr", "ES", "en-gb", "", "es\n", None, 1, True, ["es"], "../es"])
def test_idioma_que_no_es_es_o_en_es_error(mundo, idioma):
    with pytest.raises(PedidoInvalido) as e:
        _validar(mundo, _pedido(carpeta=mundo.id_rock, idioma=idioma))
    assert e.value.args[0] == emisora_web.E_IDIOMA


def test_voz_e_idioma_que_no_coinciden_es_error(mundo):
    with pytest.raises(PedidoInvalido) as e:
        _validar(mundo, _pedido(carpeta=mundo.id_rock, voz="dora", idioma="en"))
    assert e.value.args[0] == emisora_web.E_VOZ_IDIOMA


def test_idioma_sin_voz_con_voces_de_ese_idioma_pasa(mundo):
    assert _validar(mundo, _pedido(carpeta=mundo.id_rock, idioma="es")).idioma == "es"


def test_sin_cassette_dj_la_voz_es_error_y_el_idioma_solo_se_acepta(mundo, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(mundo.tmp / "otro"))
    sin_voces = {}
    mensaje = _pedido(carpeta=mundo.id_rock)
    carpetas = carpetas_libres(mundo.raiz, [])
    with pytest.raises(PedidoInvalido):
        validar_pedido({**mensaje, "voz": "dora"}, [], sin_voces, carpetas, mundo.raiz)
    assert validar_pedido({**mensaje, "idioma": "es"}, [], sin_voces, carpetas, mundo.raiz).voz is None


# --- los errores no repiten lo que mandó el sitio ---

def test_los_errores_son_siempre_textos_fijos_sin_eco(mundo):
    veneno = "VENENO-" + "z" * 10
    pedidos = [_pedido(nombre=veneno + "$", spotify=PLAYLIST), _pedido(spotify=veneno), _pedido(carpeta=veneno),
               _pedido(spotify=PLAYLIST, voz=veneno), _pedido(spotify=PLAYLIST, idioma=veneno),
               _pedido(spotify=PLAYLIST, **{veneno: 1}), {**_pedido(spotify=PLAYLIST), "id": veneno * 20},
               _pedido(spotify=PLAYLIST, carpeta=veneno), _pedido(nombre=veneno * 10, spotify=PLAYLIST)]
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio=_RadioEspia([]), crear=lambda *a, **k: None)
    for pedido in pedidos:
        respuesta = creador.aceptar(pedido)
        assert respuesta["ok"] is False and respuesta["error"] in ERRORES and "VENENO" not in json.dumps(respuesta)


def test_el_log_no_lleva_datos_crudos_del_pedido(mundo, caplog):
    caplog.set_level("DEBUG")
    veneno = "VENENO-" + "z" * 10
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio=_RadioEspia([]), crear=lambda *a, **k: None)
    creador.aceptar(_pedido(nombre=veneno + "$", spotify=veneno, carpeta=veneno, voz=veneno))
    creador.aceptar({**_pedido(spotify=veneno), "id": veneno})
    assert "VENENO" not in caplog.text


# --- el tope local ---

def test_a_lo_sumo_diez_creaciones_por_hora_desde_el_sitio(mundo):
    ahora = [0.0]
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio=_RadioEspia([]), crear=lambda *a, **k: None,
                         reloj=lambda: ahora[0])
    for i in range(CREACIONES_POR_HORA):
        assert creador.aceptar(_pedido(nombre=f"E{i}", spotify=PLAYLIST)) == {"ok": True}
    assert creador.aceptar(_pedido(nombre="Once", spotify=PLAYLIST)) == {"ok": False, "error": emisora_web.E_TOPE}
    ahora[0] = 3599.0
    assert creador.aceptar(_pedido(nombre="Once", spotify=PLAYLIST))["ok"] is False
    ahora[0] = 3600.0
    assert creador.aceptar(_pedido(nombre="Once", spotify=PLAYLIST)) == {"ok": True}


def test_los_rechazados_no_gastan_del_tope(mundo):
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio=_RadioEspia([]), crear=lambda *a, **k: None)
    for _ in range(20):
        assert creador.aceptar(_pedido(nombre="../x", spotify=PLAYLIST))["ok"] is False
    assert creador.aceptar(_pedido(spotify=PLAYLIST)) == {"ok": True}


def _contando_carpetas(monkeypatch):
    llamadas = []
    original = emisora_web.carpetas_libres

    def contada(*a, **k):
        llamadas.append(1)
        return original(*a, **k)
    monkeypatch.setattr(emisora_web, "carpetas_libres", contada)
    return llamadas


def test_los_rechazados_tambien_cuentan_para_el_tope_de_intentos_y_el_tope_no_toca_el_disco(mundo, monkeypatch):
    llamadas = _contando_carpetas(monkeypatch)
    ahora = [0.0]
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio=_RadioEspia([]), crear=lambda *a, **k: None,
                         reloj=lambda: ahora[0])
    malo = _pedido(carpeta="a" * 16)                       # un id que no existe: rechazado, pero tocó el disco
    for _ in range(INTENTOS_POR_MINUTO):
        assert creador.aceptar(malo) == {"ok": False, "error": emisora_web.E_CARPETA}
    pedidas = len(llamadas)
    for _ in range(200):                                    # pasado el tope: sin leer estaciones.json ni escanear
        assert creador.aceptar(malo) == {"ok": False, "error": emisora_web.E_TOPE}
    assert len(llamadas) == pedidas
    assert creador.aceptar(_pedido(spotify=PLAYLIST)) == {"ok": False, "error": emisora_web.E_TOPE}
    ahora[0] = 61.0                                         # vencida la ventana de un minuto, vuelve a atender
    assert creador.aceptar(_pedido(spotify=PLAYLIST)) == {"ok": True}


def test_el_tope_de_intentos_se_mira_antes_de_leer_las_emisoras(mundo, monkeypatch):
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio=_RadioEspia([]), crear=lambda *a, **k: None, reloj=lambda: 0.0,
                         intentos_por_minuto=2)
    creador.aceptar(_pedido(nombre="../x", spotify=PLAYLIST))
    creador.aceptar(_pedido(nombre="../x", spotify=PLAYLIST))

    def prohibido(*a, **k):
        raise AssertionError("tocó el disco")
    monkeypatch.setattr(emisora_web, "emisoras_definidas", prohibido)
    monkeypatch.setattr(emisora_web, "carpetas_libres", prohibido)
    assert creador.aceptar(_pedido(carpeta=mundo.id_rock)) == {"ok": False, "error": emisora_web.E_TOPE}


def test_la_lista_de_carpetas_se_cachea_y_se_vuelve_a_armar_al_vencer_o_cambiar_las_emisoras(mundo, monkeypatch):
    llamadas = _contando_carpetas(monkeypatch)
    ahora = [0.0]
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio=_RadioEspia([]), crear=lambda *a, **k: None,
                         reloj=lambda: ahora[0], por_hora=1000)
    for i in range(5):
        assert creador.aceptar(_pedido(nombre=f"N{i}", carpeta=mundo.id_rock)) == {"ok": True}
    assert len(llamadas) == 1                               # el rescan se evitó con la caché
    ahora[0] = 31.0
    creador.aceptar(_pedido(nombre="Otra", carpeta=mundo.id_rock))
    assert len(llamadas) == 2                               # venció
    mundo.rutas.emisoras.write_text(json.dumps([*mundo.existentes, {"nombre": "Usa", "fuente": {"carpeta": str(mundo.rock)}}]))
    assert creador.aceptar(_pedido(nombre="Otra2", carpeta=mundo.id_rock)) == {"ok": False, "error": emisora_web.E_CARPETA}
    assert len(llamadas) == 3                               # cambiaron las emisoras: la caché ya no vale


def test_con_la_lista_en_cache_la_ruta_elegida_se_vuelve_a_comprobar_siempre(mundo, monkeypatch):
    _contando_carpetas(monkeypatch)
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio=_RadioEspia([]), crear=lambda *a, **k: None, reloj=lambda: 0.0)
    assert creador.aceptar(_pedido(carpeta=mundo.id_rock)) == {"ok": True}
    (mundo.rock / "uno.mp3").unlink()                       # la lista cacheada todavía la tiene
    assert creador.aceptar(_pedido(nombre="Otra", carpeta=mundo.id_rock)) == {"ok": False, "error": emisora_web.E_CARPETA}
    mundo.rock.rename(mundo.raiz / "Movida")
    assert creador.aceptar(_pedido(nombre="Otra", carpeta=mundo.id_rock)) == {"ok": False, "error": emisora_web.E_CARPETA}


def test_los_rechazos_se_loguean_a_lo_sumo_una_vez_por_minuto(mundo, caplog):
    ahora = [0.0]
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio=_RadioEspia([]), crear=lambda *a, **k: None,
                         reloj=lambda: ahora[0])
    caplog.set_level("DEBUG")
    for _ in range(INTENTOS_POR_MINUTO + 20):               # los rechazos por nombre y los del tope
        creador.aceptar(_pedido(nombre="../x", spotify=PLAYLIST))
    avisos = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(avisos) <= 2                                 # uno por cada motivo (nombre, tope)
    assert len({r.getMessage() for r in avisos}) == len(avisos)
    ahora[0] = 61.0
    creador.aceptar(_pedido(nombre="../x", spotify=PLAYLIST))
    assert len([r for r in caplog.records if r.levelname == "WARNING"]) == len(avisos) + 1


# --- ejecutar ---

class _RadioEspia:
    def __init__(self, llamadas):
        self.llamadas = llamadas
        self.avisos = []

    def rescan(self):
        self.llamadas.append(("rescan",))

    def dejar_aviso(self, emisora, texto):
        self.avisos.append((emisora, texto))


def test_aceptada_crea_en_un_hilo_rescanea_y_avisa_por_los_dos_lados(mundo):
    llamadas, notificaciones = [], []

    def crear(rutas, cfg, nombre, origen, voz=None, idioma=None, icono=None, peticiones=True):
        llamadas.append(("crear", nombre, origen, voz, idioma, icono))
    radio = _RadioEspia(llamadas)
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio, lambda t, x: notificaciones.append((t, x)), crear=crear)
    creador.iniciar()
    try:
        assert creador.aceptar(_pedido(carpeta=mundo.id_rock, voz="dora", idioma="es")) == {"ok": True}
        assert creador.esperar()
    finally:
        creador.cerrar()
    assert llamadas == [("crear", "Nueva", str(mundo.rock.resolve()), "dora", "es", None), ("rescan",)]
    assert notificaciones == [("cassette-fm", "Se creó la emisora Nueva desde la web")]
    assert radio.avisos == [("Nueva", "creada desde la web")]


def test_de_a_una_por_vez_y_en_orden(mundo):
    orden, dentro = [], []

    def crear(rutas, cfg, nombre, origen, voz=None, idioma=None, icono=None, peticiones=True):
        dentro.append(1)
        assert len(dentro) == 1
        orden.append(nombre)
        dentro.pop()
    creador = CreadorWeb(mundo.cfg, mundo.rutas, _RadioEspia([]), crear=crear)
    creador.iniciar()
    try:
        for n in ("Uno", "Dos", "Tres"):
            assert creador.aceptar(_pedido(nombre=n, spotify=PLAYLIST)) == {"ok": True}
        assert creador.esperar()
    finally:
        creador.cerrar()
    assert orden == ["Uno", "Dos", "Tres"]


def _fallar_con(error):
    def crear(*a, **k):
        raise error
    return crear


@pytest.mark.parametrize("error,motivo", [
    ("spotify", "Spotify no dejó leer la playlist"),
    ("vacia", "la playlist está vacía"),
    ("config", "revisá el log de la radio"),
])
def test_si_la_creacion_falla_se_avisa_sin_detalles_ni_rutas(mundo, error, motivo):
    from cassette_fm.config import ErrorConfig
    from cassette_fm.emisora_nueva import ErrorPlaylistVacia
    from cassette_fm.spotify.api import ErrorSpotify
    falla = {"spotify": ErrorSpotify(f"403 en {mundo.tmp}/secreto"), "vacia": ErrorPlaylistVacia("vacía"),
             "config": ErrorConfig(f"«{mundo.tmp}/privado» no existe")}[error]
    notificaciones, llamadas = [], []
    radio = _RadioEspia(llamadas)
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio, lambda t, x: notificaciones.append(x), crear=_fallar_con(falla))
    creador.iniciar()
    try:
        creador.aceptar(_pedido(spotify=PLAYLIST))
        assert creador.esperar()
    finally:
        creador.cerrar()
    assert llamadas == []                                    # sin rescan
    assert notificaciones == [f"No se pudo crear Nueva desde la web: {motivo}"]
    assert radio.avisos == [("Nueva", f"no se pudo crear desde la web: {motivo}")]
    assert str(mundo.tmp) not in json.dumps(radio.avisos)


def test_un_error_inesperado_no_mata_el_hilo(mundo):
    creador = CreadorWeb(mundo.cfg, mundo.rutas, _RadioEspia([]), crear=_fallar_con(RuntimeError("boom")))
    creador.iniciar()
    try:
        creador.aceptar(_pedido(nombre="Uno", spotify=PLAYLIST))
        assert creador.esperar()
        assert creador._hilo.is_alive()
    finally:
        creador.cerrar()


def test_si_el_rescan_falla_se_avisa(mundo):
    class Rota(_RadioEspia):
        def rescan(self):
            raise RuntimeError("sin mpv")
    radio, notificaciones = Rota([]), []
    creador = CreadorWeb(mundo.cfg, mundo.rutas, radio, lambda t, x: notificaciones.append(x), crear=lambda *a, **k: None)
    creador.iniciar()
    try:
        creador.aceptar(_pedido(spotify=PLAYLIST))
        assert creador.esperar()
    finally:
        creador.cerrar()
    assert "se guardó, pero la radio no pudo releer" in notificaciones[0]


def test_con_estaciones_json_roto_no_se_acepta_nada(mundo):
    mundo.rutas.emisoras.write_text("{roto")
    creador = CreadorWeb(mundo.cfg, mundo.rutas, _RadioEspia([]), crear=lambda *a, **k: None)
    assert creador.aceptar(_pedido(spotify=PLAYLIST)) == {"ok": False, "error": emisora_web.E_EMISORAS}


def test_la_creacion_real_con_una_carpeta_escribe_solo_lo_validado(mundo):
    """De punta a punta con `emisora_nueva.crear`: lo que queda en estaciones.json lo armó la PC."""
    creador = CreadorWeb(mundo.cfg, mundo.rutas, _RadioEspia([]))
    creador.iniciar()
    try:
        assert creador.aceptar(_pedido(nombre="  Rock Pesado ", carpeta=mundo.id_rock, voz="dora")) == {"ok": True}
        assert creador.esperar()
    finally:
        creador.cerrar()
    guardada = json.loads(mundo.rutas.emisoras.read_text())[-1]
    assert guardada == {"nombre": "Rock Pesado", "fuente": {"carpeta": str(mundo.rock.resolve())},
                        "dj": {"idioma": "es", "voz": "dora"}}
    assert set(os.listdir(mundo.tmp)) >= {"estaciones.json"} and not (mundo.tmp / "iconos").exists()


# --- las reglas del nombre, una por una ---

def test_nombre_valido_solo_acepta_letras_numeros_espacio_y_unos_signos():
    permitidos = ["Rock", "Radio 90.1", "Año 80", "Ñandú", "Çà va", "東京 FM", "Rock-Pop", "mi_radio", "¡Hola!", "¿Qué?",
                  "Rock + Pop", "FM: Clásica", "Don't", "It’s"]
    assert all(nombre_valido(n) == n for n in permitidos)
    assert not re.search(r"[/\\$`;|&<>\"~*=%{}\[\]#^@]", "".join(n for n in permitidos if nombre_valido(n)))
