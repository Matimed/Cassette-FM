import json
import random

import pytest

from cassette_fm.config import Config, ErrorConfig, Rutas
from cassette_fm.emisora_nueva import (Eleccion, buscar, chequear_nombre, contar_temas, copiar_icono, describir,
                                       elegir_voz, emisora_con_carpeta, escribir, guardar, idioma_de_voz, leer_crudo,
                                       origen_de, voces_disponibles, voces_en_uso)
from cassette_fm import emisora_nueva

ALIAS = {"puck": "am_puck", "sarah": "af_sarah", "dora": "ef_dora", "daniela": "piper:es_AR-daniela-high",
         "alex_santa": "em_alex+em_santa", "emma": "bf_emma", "siwis": "ff_siwis"}


@pytest.mark.parametrize("voz,idioma", [
    ("am_puck", "en"), ("af_sarah", "en"), ("bf_emma", "en-gb"), ("ef_dora", "es"), ("em_alex+em_santa", "es"),
    ("piper:es_AR-daniela-high", "es"), ("piper:en_GB-alba-medium", "en-gb"), ("piper:en_US-amy-low", "en"),
    ("ff_siwis", None), ("raro", None)])
def test_idioma_de_voz(voz, idioma):
    assert idioma_de_voz(voz) == idioma


def test_elige_un_alias_libre_al_azar():
    vistas = {elegir_voz(ALIAS, ["puck", "dora", "daniela", "alex_santa"], azar=random.Random(s)).voz
              for s in range(20)}
    assert vistas == {"sarah", "emma"}
    assert elegir_voz(ALIAS, ["puck"], azar=random.Random(1)).repetida is False


def test_filtra_por_idioma():
    e = elegir_voz(ALIAS, ["dora"], idioma="es", azar=random.Random(1))
    assert e.voz in {"daniela", "alex_santa"} and e.idioma == "es" and not e.repetida


def test_en_ingles_acepta_en_gb():
    assert elegir_voz(ALIAS, ["puck", "sarah"], idioma="en") == Eleccion("emma", "en-gb", False)


def test_todas_en_uso_repite_la_menos_usada():
    en_uso = ["puck", "puck", "emma", "emma", "sarah"]
    assert elegir_voz(ALIAS, en_uso, idioma="en") == Eleccion("sarah", "en", True)


def test_voz_elegida_da_su_idioma():
    assert elegir_voz(ALIAS, ["dora"], voz="dora") == Eleccion("dora", "es", False)


def test_voz_cruda_sin_alias():
    assert elegir_voz(ALIAS, [], voz="am_onyx") == Eleccion("am_onyx", "en", False)


def test_voz_que_no_coincide_con_el_idioma_es_error():
    with pytest.raises(ErrorConfig, match="dora"):
        elegir_voz(ALIAS, [], idioma="en", voz="dora")


@pytest.mark.parametrize("voz", ["siwis", "nadie"])
def test_voz_inexistente_o_de_otro_idioma_es_error(voz):
    with pytest.raises(ErrorConfig, match="sarah"):         # el error lista los alias que sirven
        elegir_voz(ALIAS, [], voz=voz)


def test_sin_alias_es_error():
    with pytest.raises(ErrorConfig, match=r"\[voces\]"):
        elegir_voz({}, [])


@pytest.mark.parametrize("contenido", ["{", "{}", None])
def test_leer_crudo_roto_o_inexistente_es_error(tmp_path, contenido):
    archivo = tmp_path / "estaciones.json"
    if contenido is not None:
        archivo.write_text(contenido)
    with pytest.raises(ErrorConfig, match="estaciones.json"):
        leer_crudo(archivo)


def test_chequear_nombre_repetido_con_formas_de_compatibilidad_ni_ancho_completo():
    emisoras = [{"nombre": "Rock"}, {"nombre": "Ｊａｚｚ"}]
    for repetido in ("\uff32\uff4f\uff43\uff4b", "ROCK", "Jazz", "ｊａｚｚ", "Rock "):
        with pytest.raises(ErrorConfig):
            chequear_nombre(emisoras, repetido)
    assert chequear_nombre(emisoras, "Rocky") == "Rocky"


def test_chequear_nombre_repetido_sin_mayusculas_ni_espacios():
    emisoras = [{"nombre": "Happy Eighties"}]
    with pytest.raises(ErrorConfig, match="Happy Eighties"):
        chequear_nombre(emisoras, " happy eighties ")
    with pytest.raises(ErrorConfig):
        chequear_nombre(emisoras, "   ")
    assert chequear_nombre(emisoras, "  Nueva  ") == "Nueva"


def test_voces_en_uso():
    emisoras = [{"nombre": "A", "dj": {"voz": "puck"}}, {"nombre": "B"}, {"nombre": "C", "dj": {"idioma": "es"}}]
    assert voces_en_uso(emisoras) == ["puck"]


def test_voces_disponibles_con_idioma_y_emisoras_que_las_usan():
    emisoras = [{"nombre": " Sing ", "dj": {"voz": "dora"}}, {"nombre": "Otra", "dj": {"voz": "dora"}},
                {"nombre": "Sin DJ"}]
    assert voces_disponibles(ALIAS, emisoras) == [
        {"alias": "puck", "voz": "am_puck", "idioma": "en", "emisoras": []},
        {"alias": "sarah", "voz": "af_sarah", "idioma": "en", "emisoras": []},
        {"alias": "dora", "voz": "ef_dora", "idioma": "es", "emisoras": ["Sing", "Otra"]},
        {"alias": "daniela", "voz": "piper:es_AR-daniela-high", "idioma": "es", "emisoras": []},
        {"alias": "alex_santa", "voz": "em_alex+em_santa", "idioma": "es", "emisoras": []},
        {"alias": "emma", "voz": "bf_emma", "idioma": "en-gb", "emisoras": []}]     # siwis (francés) no sirve


def test_guardar_agrega_al_final_y_es_json_legible(tmp_path):
    archivo = tmp_path / "estaciones.json"
    viejas = [{"nombre": "Más Gasolina F.M.", "fuente": {"spotify": "x"}}]
    archivo.write_text(json.dumps(viejas))
    nueva = {"nombre": "Nueva", "fuente": {"spotify": "y"}, "dj": {"idioma": "es", "voz": "dora"}}
    guardar(archivo, leer_crudo(archivo), nueva)
    texto = archivo.read_text(encoding="utf-8")
    assert json.loads(texto) == viejas + [nueva] and "Más" in texto and texto.endswith("\n")
    assert not list(tmp_path.glob("*.tmp"))


def test_buscar_sin_mayusculas_ni_espacios():
    emisoras = [{"nombre": "Happy Eighties"}, {"nombre": " Más Gasolina F.M. "}]
    assert buscar(emisoras, "  más gasolina f.m.") == 1
    with pytest.raises(ErrorConfig, match="Happy Eighties"):
        buscar(emisoras, "Sing")


def test_describir():
    assert describir({"fuente": {"spotify": "x"}}) == "Spotify"
    assert describir({"fuente": {"carpeta": "/m/Rock"}}) == "carpeta /m/Rock"
    assert describir({}) == "fuente desconocida"


def test_escribir_la_lista_tal_cual(tmp_path):
    archivo = tmp_path / "estaciones.json"
    escribir(archivo, [{"nombre": "Más"}])
    assert json.loads(archivo.read_text(encoding="utf-8")) == [{"nombre": "Más"}] and "Más" in archivo.read_text()


def test_copiar_icono_copia_reusa_y_numera(tmp_path):
    base = tmp_path / "cfg"
    a = tmp_path / "descargas" / "Power.PNG"
    a.parent.mkdir()
    a.write_bytes(b"uno")
    assert copiar_icono(a, base) == "iconos/Power.PNG"
    assert (base / "iconos" / "Power.PNG").read_bytes() == b"uno"
    assert copiar_icono(a, base) == "iconos/Power.PNG"              # mismo contenido: se reusa
    otro = tmp_path / "otra" / "Power.PNG"
    otro.parent.mkdir()
    otro.write_bytes(b"dos")
    assert copiar_icono(otro, base) == "iconos/Power-2.PNG"
    assert copiar_icono(otro, base) == "iconos/Power-2.PNG"
    assert sorted(p.name for p in (base / "iconos").iterdir()) == ["Power-2.PNG", "Power.PNG"]


def test_copiar_icono_que_ya_esta_adentro_no_copia(tmp_path):
    base = tmp_path / "cfg"
    adentro = base / "iconos" / "sub" / "x.svg"
    adentro.parent.mkdir(parents=True)
    adentro.write_text("<svg/>")
    assert copiar_icono(adentro, base) == "iconos/sub/x.svg"
    assert list((base / "iconos").iterdir()) == [base / "iconos" / "sub"]


@pytest.mark.parametrize("nombre,crear", [("x.gif", True), ("falta.png", False)])
def test_copiar_icono_rechaza_lo_que_no_sirve(tmp_path, nombre, crear):
    origen = tmp_path / nombre
    if crear:
        origen.write_bytes(b"x")
    with pytest.raises(ErrorConfig):
        copiar_icono(origen, tmp_path / "cfg")


# --- origen de la emisora: playlist de Spotify o carpeta ---

LINK = "https://open.spotify.com/playlist/4iHcTVQbU4QvIJV5Xao0fs?si=abc"


def _carpeta_con_musica(base, *partes):
    carpeta = base.joinpath(*partes)
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / "uno.mp3").write_bytes(b"x")
    return carpeta


def test_origen_de_un_link_o_una_uri_es_spotify_y_conserva_el_texto():
    assert origen_de(LINK) == ("spotify", LINK)
    uri = "spotify:playlist:4iHcTVQbU4QvIJV5Xao0fs"
    assert origen_de(uri) == ("spotify", uri)


def test_origen_de_una_carpeta_da_la_ruta_absoluta(tmp_path):
    carpeta = _carpeta_con_musica(tmp_path, "Rock")
    assert origen_de(str(carpeta)) == ("carpeta", str(carpeta))
    assert origen_de(f"  {carpeta}  ") == ("carpeta", str(carpeta))


def test_origen_de_una_carpeta_con_tilde_la_expande(tmp_path, monkeypatch):
    _carpeta_con_musica(tmp_path, "Música", "Rock")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert origen_de("~/Música/Rock") == ("carpeta", str(tmp_path / "Música" / "Rock"))


def test_origen_de_una_ruta_relativa_la_guarda_absoluta(tmp_path, monkeypatch):
    carpeta = _carpeta_con_musica(tmp_path, "Rock")
    monkeypatch.chdir(tmp_path)
    assert origen_de("Rock") == ("carpeta", str(carpeta))


def test_origen_de_la_musica_puede_estar_en_una_subcarpeta(tmp_path):
    carpeta = tmp_path / "Rock"
    _carpeta_con_musica(carpeta, "Disco 1")
    assert origen_de(str(carpeta)) == ("carpeta", str(carpeta))


@pytest.mark.parametrize("texto", ["/no/existe/para/nada", "https://open.spotify.com/album/4iHcTVQbU4QvIJV5Xao0fs"])
def test_origen_de_algo_que_no_es_ni_playlist_ni_carpeta_es_error(texto):
    with pytest.raises(ErrorConfig, match=f"«{texto}» no es el link de una playlist de Spotify ni una carpeta"):
        origen_de(texto)


@pytest.mark.parametrize("texto", ["", "   ", "\n"])
def test_origen_de_vacio_es_error_y_no_la_carpeta_actual(texto, tmp_path, monkeypatch):
    _carpeta_con_musica(tmp_path, "Disco")
    monkeypatch.chdir(tmp_path)                  # aunque donde se corre tenga música
    with pytest.raises(ErrorConfig, match="falta la playlist o la carpeta"):
        origen_de(texto)


def test_origen_de_un_archivo_no_es_una_carpeta(tmp_path):
    archivo = tmp_path / "tema.mp3"
    archivo.write_bytes(b"x")
    with pytest.raises(ErrorConfig, match="ni una carpeta"):
        origen_de(str(archivo))


def test_origen_de_una_carpeta_sin_musica_es_error(tmp_path):
    (tmp_path / "Fotos").mkdir()
    (tmp_path / "Fotos" / "a.jpg").write_bytes(b"x")
    (tmp_path / "Fotos" / ".oculto.mp3").write_bytes(b"x")
    with pytest.raises(ErrorConfig, match="no tiene música \\(mp3, flac, ogg o m4a\\)"):
        origen_de(str(tmp_path / "Fotos"))


def test_contar_temas_cuenta_los_de_audio_con_subcarpetas(tmp_path):
    carpeta = _carpeta_con_musica(tmp_path, "Rock")
    _carpeta_con_musica(carpeta, "Disco 2")
    (carpeta / "dos.FLAC").write_bytes(b"x")
    (carpeta / "tapa.jpg").write_bytes(b"x")
    assert contar_temas(carpeta) == 3


def test_emisora_con_carpeta_encuentra_la_que_ya_la_usa(tmp_path):
    carpeta = _carpeta_con_musica(tmp_path, "Rock")
    emisoras = [{"nombre": "Spot", "fuente": {"spotify": "x"}},
                {"nombre": " Vieja ", "fuente": {"carpeta": str(carpeta)}}]
    assert emisora_con_carpeta(emisoras, str(carpeta)) == "Vieja"
    assert emisora_con_carpeta(emisoras, str(tmp_path / "otra")) is None


# --- crear: lo que comparten `cassette nueva` y las órdenes del sitio ---

def _entorno_crear(tmp_path, monkeypatch, voces='puck = "am_puck"\nsarah = "af_sarah"\n'):
    rutas = Rutas(tmp_path / "c.toml", tmp_path / "s" / "e.json", tmp_path / "ca" / "d.json", tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    if voces is not None:
        (tmp_path / "xdg" / "cassette-dj").mkdir(parents=True)
        (tmp_path / "xdg" / "cassette-dj" / "config.toml").write_text(f"[voces]\n{voces}")
    return rutas, Config()


def test_crear_de_una_carpeta_la_guarda_y_cuenta_lo_que_hizo(tmp_path, monkeypatch):
    rutas, cfg = _entorno_crear(tmp_path, monkeypatch)
    carpeta = _carpeta_con_musica(tmp_path, "Rock")
    creada = emisora_nueva.crear(rutas, cfg, "  Rock  ", str(carpeta), voz="puck")
    assert creada == emisora_nueva.Creada("Rock", "carpeta", 1, Eleccion("puck", "en", False), None)
    assert json.loads(rutas.emisoras.read_text()) == [
        {"nombre": "Rock", "fuente": {"carpeta": str(carpeta)}, "dj": {"idioma": "en", "voz": "puck"}}]


def test_crear_con_peticiones_activadas_no_escribe_el_campo(tmp_path, monkeypatch):
    rutas, cfg = _entorno_crear(tmp_path, monkeypatch)
    emisora_nueva.crear(rutas, cfg, "Rock", str(_carpeta_con_musica(tmp_path, "Rock")))
    assert "peticiones" not in json.loads(rutas.emisoras.read_text())[0]


def test_crear_sin_peticiones_escribe_false(tmp_path, monkeypatch):
    from cassette_fm.emisoras import leer_emisoras
    rutas, cfg = _entorno_crear(tmp_path, monkeypatch)
    emisora_nueva.crear(rutas, cfg, "Rock", str(_carpeta_con_musica(tmp_path, "Rock")), peticiones=False)
    assert json.loads(rutas.emisoras.read_text())[0]["peticiones"] is False
    assert [e.peticiones for e in leer_emisoras(rutas.emisoras, cfg.dj)] == [False]


def test_crear_avisa_la_carpeta_que_ya_usa_otra_emisora_y_la_crea_igual(tmp_path, monkeypatch):
    rutas, cfg = _entorno_crear(tmp_path, monkeypatch)
    carpeta = _carpeta_con_musica(tmp_path, "Rock")
    emisora_nueva.crear(rutas, cfg, "Uno", str(carpeta))
    creada = emisora_nueva.crear(rutas, cfg, "Dos", str(carpeta))
    assert creada.compartida == "Uno" and len(json.loads(rutas.emisoras.read_text())) == 2


def test_crear_sin_voces_instaladas_va_sin_dj(tmp_path, monkeypatch):
    rutas, cfg = _entorno_crear(tmp_path, monkeypatch, voces=None)
    creada = emisora_nueva.crear(rutas, cfg, "Rock", str(_carpeta_con_musica(tmp_path, "Rock")))
    assert creada.eleccion is None and "dj" not in json.loads(rutas.emisoras.read_text())[0]


def test_crear_de_una_playlist_lee_sus_temas_y_guarda_el_texto_del_origen(tmp_path, monkeypatch):
    from cassette_fm import servicio

    class Catalogo:
        def pistas(self, id_):
            assert id_ == "4iHcTVQbU4QvIJV5Xao0fs"
            return ["a", "b", "c"]
    monkeypatch.setattr(servicio, "catalogo_spotify", lambda cfg, rutas: Catalogo())
    rutas, cfg = _entorno_crear(tmp_path, monkeypatch)
    creada = emisora_nueva.crear(rutas, cfg, "Synth", "spotify:playlist:4iHcTVQbU4QvIJV5Xao0fs")
    assert creada.tipo == "spotify" and creada.temas == 3
    assert json.loads(rutas.emisoras.read_text())[0]["fuente"] == {"spotify": "spotify:playlist:4iHcTVQbU4QvIJV5Xao0fs"}


def test_crear_playlist_vacia_no_escribe(tmp_path, monkeypatch):
    from cassette_fm import servicio
    monkeypatch.setattr(servicio, "catalogo_spotify", lambda cfg, rutas: type("C", (), {"pistas": lambda s, i: []})())
    rutas, cfg = _entorno_crear(tmp_path, monkeypatch)
    with pytest.raises(ErrorConfig, match="vacía"):
        emisora_nueva.crear(rutas, cfg, "Synth", "spotify:playlist:4iHcTVQbU4QvIJV5Xao0fs")
    assert not rutas.emisoras.exists()


@pytest.mark.parametrize("nombre,origen,voz", [("", "CARPETA", None), ("Rock", "/no/existe", None),
                                               ("Rock", "CARPETA", "nadie")])
def test_crear_con_error_no_escribe_nada(tmp_path, monkeypatch, nombre, origen, voz):
    rutas, cfg = _entorno_crear(tmp_path, monkeypatch)
    carpeta = _carpeta_con_musica(tmp_path, "Rock")
    with pytest.raises(ErrorConfig):
        emisora_nueva.crear(rutas, cfg, nombre, str(carpeta) if origen == "CARPETA" else origen, voz=voz)
    assert not rutas.emisoras.exists()


# --- escribir sin pisarse: lock de estaciones.json y temporal único ---

def _lock_tomado(archivo) -> bool:
    """¿Hay alguien con el lock de `archivo` (otro descriptor lo ve ocupado)?"""
    import fcntl
    import os
    fd = os.open(archivo.with_name(archivo.name + ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(fd)
    return False


def test_dos_hilos_creando_emisoras_distintas_a_la_vez_quedan_las_dos(tmp_path, monkeypatch):
    import threading
    import time
    rutas, cfg = _entorno_crear(tmp_path, monkeypatch, voces=None)
    rutas.emisoras.parent.mkdir(parents=True, exist_ok=True)
    rutas.emisoras.write_text("[]")
    carpetas = {n: _carpeta_con_musica(tmp_path, n) for n in ("Uno", "Dos", "Tres")}
    original = emisora_nueva.chequear_nombre

    def lento(*a, **k):                  # entre leer y escribir pasa tiempo de sobra para que el otro hilo se cuele
        r = original(*a, **k)
        time.sleep(0.2)
        return r
    monkeypatch.setattr(emisora_nueva, "chequear_nombre", lento)
    errores = []

    def crear(nombre):
        try:
            emisora_nueva.crear(rutas, cfg, nombre, str(carpetas[nombre]))
        except Exception as e:           # noqa: BLE001
            errores.append(e)
    hilos = [threading.Thread(target=crear, args=(n,)) for n in carpetas]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(30)
    assert errores == []
    assert sorted(e["nombre"] for e in json.loads(rutas.emisoras.read_text())) == ["Dos", "Tres", "Uno"]


def test_escribir_no_usa_un_tmp_de_nombre_fijo_y_no_deja_restos_si_falla(tmp_path):
    archivo = tmp_path / "e.json"
    ajeno = tmp_path / "e.json.tmp"
    ajeno.write_text("de otro")                      # un temporal de nombre fijo se lo pisaría
    escribir(archivo, [{"nombre": "A"}])
    assert ajeno.read_text() == "de otro" and json.loads(archivo.read_text()) == [{"nombre": "A"}]
    with pytest.raises(TypeError):
        escribir(archivo, [{"nombre": object()}])    # no se puede serializar: el original queda y no sobra nada
    assert json.loads(archivo.read_text()) == [{"nombre": "A"}]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["e.json", "e.json.tmp"]


def test_escribir_deja_el_archivo_con_los_permisos_de_siempre(tmp_path):
    import os
    import stat
    archivo = tmp_path / "e.json"
    archivo.write_text("[]")
    os.chmod(archivo, 0o640)
    escribir(archivo, [])
    assert stat.S_IMODE(archivo.stat().st_mode) == 0o640


def test_crear_toma_el_lock_hasta_escribir_y_lo_suelta_aunque_falle(tmp_path, monkeypatch):
    rutas, cfg = _entorno_crear(tmp_path, monkeypatch, voces=None)
    rutas.emisoras.parent.mkdir(parents=True, exist_ok=True)
    rutas.emisoras.write_text("[]")
    visto = []
    original = emisora_nueva.escribir
    monkeypatch.setattr(emisora_nueva, "escribir", lambda a, e: (visto.append(_lock_tomado(a)), original(a, e)))
    emisora_nueva.crear(rutas, cfg, "Rock", str(_carpeta_con_musica(tmp_path, "Rock")))
    assert visto == [True] and not _lock_tomado(rutas.emisoras)
    with pytest.raises(ErrorConfig):                  # un nombre repetido falla dentro del lock
        emisora_nueva.crear(rutas, cfg, "Rock", str(_carpeta_con_musica(tmp_path, "Otra")))
    assert not _lock_tomado(rutas.emisoras)


@pytest.mark.parametrize("donde,i,n,esperado", [
    ("arriba", 2, 3, 1), ("abajo", 0, 3, 1), ("arriba", 0, 3, 0), ("abajo", 2, 3, 2),
    (" ARRIBA ", 1, 3, 0), ("1", 2, 3, 0), ("3", 0, 3, 2), ("2", 1, 3, 1)])
def test_destino_de_mover(donde, i, n, esperado):
    assert emisora_nueva.destino_de_mover(donde, i, n) == esperado


@pytest.mark.parametrize("donde", ["0", "4", "-1", "mitad", "", "1.5"])
def test_destino_de_mover_invalido_dice_que_se_puede(donde):
    with pytest.raises(ErrorConfig, match="arriba, abajo o una posición de 1 a 3"):
        emisora_nueva.destino_de_mover(donde, 0, 3)


def test_mover_a_cambia_solo_el_orden():
    lista = [{"nombre": "a"}, {"nombre": "b", "icono": "x.png"}, {"nombre": "c"}]
    assert emisora_nueva.mover_a(lista, 0, 2) == [lista[1], lista[2], lista[0]]
    assert emisora_nueva.mover_a(lista, 2, 0) == [lista[2], lista[0], lista[1]]
    assert lista[0]["nombre"] == "a"       # no toca la original


def _lista(*nombres):
    return [{"nombre": n} for n in nombres]


@pytest.mark.parametrize("nombres,visibles,nombre,donde,esperado", [
    # sin visibles conocidas: cuenta sobre el archivo, como destino_de_mover
    (("A", "X", "B"), None, "B", "arriba", (1, 1, 3)),
    # X oculta: B arriba se pone justo antes de la visible anterior (A), no entre A y X
    (("A", "X", "B"), ("A", "B"), "B", "arriba", (0, 0, 2)),
    # A abajo pasa a B: queda después de la visible siguiente
    (("A", "X", "B"), ("A", "B"), "A", "abajo", (2, 1, 2)),
    # posición N entre las visibles
    (("A", "X", "B", "C"), ("A", "B", "C"), "C", "2", (2, 1, 3)),
    (("A", "X", "B", "C"), ("A", "B", "C"), "A", "3", (3, 2, 3)),
    (("A", "X", "B", "C"), ("A", "B", "C"), "C", "1", (0, 0, 3)),
    # ya está: el destino es donde está
    (("A", "X", "B"), ("A", "B"), "A", "arriba", (0, 0, 2)),
    (("A", "X", "B"), ("A", "B"), "B", "abajo", (2, 1, 2)),
    # la emisora a mover está oculta: se cuenta sobre el archivo
    (("A", "X", "B"), ("A", "B"), "X", "arriba", (0, 0, 3)),
    # nombres con mayúsculas y espacios distintos
    (("A", "X", "B"), (" a ", "b"), "B", "arriba", (0, 0, 2)),
])
def test_destino_de_mover_visible(nombres, visibles, nombre, donde, esperado):
    emisoras = _lista(*nombres)
    i = emisora_nueva.buscar(emisoras, nombre)
    assert emisora_nueva.destino_de_mover_visible(donde, i, emisoras, visibles) == esperado


def test_destino_de_mover_visible_aplicado_deja_las_ocultas_en_su_lugar_relativo():
    emisoras = _lista("A", "X", "B")
    destino, _, _ = emisora_nueva.destino_de_mover_visible("arriba", 2, emisoras, ["A", "B"])
    assert [e["nombre"] for e in emisora_nueva.mover_a(emisoras, 2, destino)] == ["B", "A", "X"]
    destino, _, _ = emisora_nueva.destino_de_mover_visible("abajo", 0, emisoras, ["A", "B"])
    assert [e["nombre"] for e in emisora_nueva.mover_a(emisoras, 0, destino)] == ["X", "B", "A"]


def test_destino_de_mover_visible_posicion_fuera_de_las_visibles_es_error():
    with pytest.raises(ErrorConfig, match="de 1 a 2"):
        emisora_nueva.destino_de_mover_visible("3", 0, _lista("A", "X", "B"), ["A", "B"])


def test_destino_de_mover_visible_ignora_visibles_que_no_estan_en_el_archivo():
    emisoras = _lista("A", "B")
    assert emisora_nueva.destino_de_mover_visible("arriba", 1, emisoras, ["A", "B", "Fantasma"]) == (0, 0, 2)
