import pytest

from cassette_fm.ajenas import Ajenas, EmisoraAjenaInexistente, SinSitio, SinSpotify, estacion_de
from cassette_fm.reproductores import SOLO_PREMIUM, SpotifyNoConfigurado
from cassette_fm.biblioteca import Estacion, Pedido, Pista

URI_1 = "spotify:track:" + "a" * 22
URI_2 = "spotify:track:" + "b" * 22
URI_3 = "spotify:track:" + "c" * 22


def tema(uri=URI_1, duracion=200.0, titulo="Ana - Uno", artista="Ana", cancion="Uno", album="Disco", isrc="ISRC1"):
    return {"uri": uri, "duracion": duracion, "titulo": titulo, "artista": artista, "cancion": cancion,
            "album": album, "isrc": isrc}


CATALOGO = {"dj": {"voz": "x", "idioma": "es"}, "temas": [tema(URI_1), tema(URI_2, 100.0, "Beto - Dos", "Beto", "Dos")]}
AGENDA = {"version": "v1", "corrimiento": 12.5, "pedidos": [{"inicio": 1000.0, "tema": tema(URI_3, 50.0, "C - Tres")}]}


def respuesta(nombre="Rock", catalogo=CATALOGO, agenda=AGENDA, desfase_dueno=None, **extra):
    return {"tipo": "emisora", "id": "x", "ok": True, "usuario": "juan", "emisora": nombre, "catalogo": catalogo,
            "agenda": agenda, "desfase_dueno": desfase_dueno, **extra}


class RadioFalsa:
    def __init__(self, propias=("Mi Rock",), sintonia=None):
        self.propias = list(propias)
        self.llamadas = []
        self._sintonia = sintonia
        self.spotify = True          # lo que dice `estado()["spotify"]`

    def estado(self):
        return {"spotify": self.spotify}

    def estaciones(self):
        return [Estacion(n, ()) for n in self.propias]

    def sintonia(self):
        return self._sintonia

    def sintonizar(self, nombre, oir_aca=True):
        self.llamadas.append(("sintonizar", nombre, oir_aca))
        self._sintonia = (None, nombre)

    def sintonizar_ajena(self, usuario, estacion, ajuste_reloj=0.0, oir_aca=True):
        self.llamadas.append(("sintonizar_ajena", usuario, estacion, ajuste_reloj, oir_aca))
        self._sintonia = (usuario, estacion.nombre)

    def actualizar_ajena(self, usuario, estacion, ajuste_reloj=None):
        self.llamadas.append(("actualizar_ajena", usuario, estacion) + ((ajuste_reloj,) if ajuste_reloj is not None else ()))

    def quitar_ajena(self, usuario, nombre):
        self.llamadas.append(("quitar_ajena", usuario, nombre))

    def actualizar_propia(self, nombre, agenda):
        self.llamadas.append(("actualizar_propia", nombre, agenda))


class Sitio:
    """El `pedir` de Ajenas: contesta lo que se le diga y anota lo pedido."""

    def __init__(self, *respuestas):
        self.respuestas = list(respuestas)
        self.pedidos = []

    def __call__(self, usuario, nombre, **kw):
        self.pedidos.append((usuario, nombre))
        self.opciones = kw
        r = self.respuestas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def armar(radio=None, sitio=None, propio="ana", desfase=0.0):
    radio = radio or RadioFalsa()
    sitio = sitio or Sitio()
    return Ajenas(radio, sitio, lambda: propio, lambda: desfase), radio, sitio


# --- estacion_de ---

def test_estacion_de_arma_las_pistas():
    e = estacion_de("Rock", CATALOGO, AGENDA)
    assert isinstance(e, Estacion) and e.nombre == "Rock" and e.fuente == "spotify"
    assert e.pistas == (
        Pista(ruta=None, duracion=200.0, titulo="Ana - Uno", fuente="spotify", artista="Ana", cancion="Uno",
              album="Disco", isrc="ISRC1", uri=URI_1),
        Pista(ruta=None, duracion=100.0, titulo="Beto - Dos", fuente="spotify", artista="Beto", cancion="Dos",
              album="Disco", isrc="ISRC1", uri=URI_2))
    assert e.corrimiento == 12.5
    assert e.pedidos == (Pedido(Pista(ruta=None, duracion=50.0, titulo="C - Tres", fuente="spotify", artista="Ana",
                                      cancion="Uno", album="Disco", isrc="ISRC1", uri=URI_3), 1000.0),)


def test_estacion_de_lleva_id_y_de_de_los_pedidos_y_si_acepta_peticiones():
    agenda = {"version": "v1", "corrimiento": 0.0, "pedidos": [
        {"id": "abc", "inicio": 1000.0, "tema": tema(URI_3, 50.0), "de": "ana"},
        {"inicio": 2000.0, "tema": tema(URI_1)}]}
    e = estacion_de("Rock", CATALOGO, agenda)
    assert [(p.id, p.de) for p in e.pedidos] == [("abc", "ana"), (None, None)] and e.peticiones is True
    assert estacion_de("Rock", {**CATALOGO, "peticiones": False}, None).peticiones is False
    assert estacion_de("Rock", {**CATALOGO, "peticiones": True}, None).peticiones is True
    agenda["pedidos"][0]["id"] = 7                                  # un id que no es un texto no vale
    assert estacion_de("Rock", CATALOGO, agenda).pedidos[0].id is None


def test_estacion_de_sin_agenda():
    e = estacion_de("Rock", CATALOGO, None)
    assert e.corrimiento == 0.0 and e.pedidos == ()


@pytest.mark.parametrize("catalogo", [{"temas": []}, {}, {"temas": "no"}, {"temas": [{"uri": URI_1}]}])
def test_estacion_de_sin_temas(catalogo):
    with pytest.raises(ValueError):
        estacion_de("Rock", catalogo, None)


# --- sintonizar ---

def test_sintonizar_ajena_con_ajuste_de_reloj():
    ajenas, radio, sitio = armar(sitio=Sitio(respuesta(desfase_dueno=-1.0)), desfase=2.0)
    ajenas.sintonizar("juan", "Rock", oir_aca=False)
    assert sitio.pedidos == [("juan", "Rock")]
    (_, usuario, estacion, ajuste, oir_aca), = radio.llamadas
    assert (usuario, estacion.nombre, ajuste, oir_aca) == ("juan", "Rock", 2.0, False)    # el reloj del sitio, no el del dueño
    assert estacion.corrimiento == 12.5


def test_sintonizar_ajena_sin_desfases_conocidos():
    ajenas, radio, _ = armar(sitio=Sitio(respuesta(desfase_dueno=None)))
    ajenas._desfase = lambda: None
    ajenas.sintonizar("juan", "Rock")
    assert radio.llamadas[0][3] == 0.0


def test_sintonizar_propia_va_a_la_radio():
    ajenas, radio, sitio = armar()
    ajenas.sintonizar(None, "Mi Rock", oir_aca=False)
    ajenas.sintonizar("ana", "Mi Rock")
    assert radio.llamadas == [("sintonizar", "Mi Rock", False), ("sintonizar", "Mi Rock", True)]
    assert sitio.pedidos == []


def test_propia_desde_una_pc_que_no_publica_va_al_sitio():
    # la emisora es de la cuenta pero esta PC no la tiene: se pide al sitio como cualquier otra
    ajenas, radio, sitio = armar(sitio=Sitio(respuesta("De otra PC")))
    ajenas.sintonizar("ana", "De otra PC")
    assert sitio.pedidos == [("ana", "De otra PC")]
    assert radio.llamadas[0][:2] == ("sintonizar_ajena", "ana")


def test_sintonizar_inexistente():
    ajenas, radio, _ = armar(sitio=Sitio({"tipo": "emisora", "id": "x", "ok": False, "error": "esa emisora no existe"}))
    with pytest.raises(EmisoraAjenaInexistente, match="esa emisora no existe"):
        ajenas.sintonizar("juan", "Nada")
    assert radio.llamadas == []


def test_sintonizar_con_catalogo_sin_temas_es_inexistente():
    ajenas, radio, _ = armar(sitio=Sitio(respuesta(catalogo={"dj": {}, "temas": []})))
    with pytest.raises(EmisoraAjenaInexistente):
        ajenas.sintonizar("juan", "Rock")
    assert radio.llamadas == []


def test_sin_sitio_la_ajena_sigue_y_otra_falla():
    radio = RadioFalsa(sintonia=("juan", "Rock"))
    ajenas, _, _ = armar(radio=radio, sitio=Sitio(SinSitio("no hay conexión con el sitio central")))
    with pytest.raises(SinSitio, match="no hay conexión con el sitio central"):
        ajenas.sintonizar("pedro", "Jazz")
    assert radio.llamadas == [] and radio.sintonia() == ("juan", "Rock")
    ajenas.sintonizar(None, "Mi Rock")                      # las propias andan igual
    assert radio.llamadas == [("sintonizar", "Mi Rock", True)]


def test_las_excepciones_son_las_pedidas():
    assert str(SinSitio()) == "no hay conexión con el sitio central" and issubclass(EmisoraAjenaInexistente, Exception)


# --- lo que el sitio avisa ---

def sintonizada(**kw):
    ajenas, radio, sitio = armar(sitio=Sitio(respuesta()), **kw)
    ajenas.sintonizar("juan", "Rock")
    radio.llamadas.clear()
    return ajenas, radio


def test_agenda_ajena_actualiza_la_sintonizada():
    ajenas, radio = sintonizada()
    nueva = {"version": "v2", "corrimiento": 30.0, "pedidos": []}
    ajenas.al_mensaje({"tipo": "agenda_ajena", "usuario": "juan", "emisora": "Rock", "agenda": nueva})
    (_, usuario, estacion), = radio.llamadas
    assert usuario == "juan" and estacion.nombre == "Rock" and estacion.corrimiento == 30.0 and estacion.pedidos == ()
    assert [p.uri for p in estacion.pistas] == [URI_1, URI_2]             # el catálogo de la sintonía


def test_emisora_sin_id_actualiza_catalogo_y_agenda():
    ajenas, radio = sintonizada()
    catalogo = {"dj": {}, "temas": [tema(URI_3, 70.0)]}
    ajenas.al_mensaje({**respuesta(catalogo=catalogo), "id": None})
    ajenas.al_mensaje({"tipo": "emisora", "ok": True, "usuario": "juan", "emisora": "Rock", "catalogo": catalogo,
                       "agenda": AGENDA, "desfase_dueno": 0.0})
    assert [c[2].pistas[0].uri for c in radio.llamadas] == [URI_3, URI_3]
    # lo siguiente de la agenda usa el catálogo nuevo
    ajenas.al_mensaje({"tipo": "agenda_ajena", "usuario": "juan", "emisora": "Rock", "agenda": AGENDA})
    assert [p.uri for p in radio.llamadas[-1][2].pistas] == [URI_3]


def test_agenda_propia_va_a_la_radio_sin_mirar_que_suene():
    ajenas, radio, _ = armar(radio=RadioFalsa(sintonia=(None, "Mi Rock")))
    agenda = {"version": "v2", "corrimiento": 3.0, "pedidos": []}
    ajenas.al_mensaje({"tipo": "agenda_propia", "emisora": "Mi Rock", "agenda": agenda})
    assert radio.llamadas == [("actualizar_propia", "Mi Rock", agenda)]


def test_agenda_propia_rota_no_rompe_ni_llega_a_la_radio():
    ajenas, radio, _ = armar()
    for mensaje in ({"tipo": "agenda_propia", "emisora": 3, "agenda": {}}, {"tipo": "agenda_propia", "emisora": "X"},
                    {"tipo": "agenda_propia", "emisora": "X", "agenda": "roto"}):
        ajenas.al_mensaje(mensaje)
    assert radio.llamadas == []


def test_agenda_de_otra_se_ignora():
    ajenas, radio = sintonizada()
    ajenas.al_mensaje({"tipo": "agenda_ajena", "usuario": "juan", "emisora": "Jazz", "agenda": AGENDA})
    ajenas.al_mensaje({"tipo": "agenda_ajena", "usuario": "pedro", "emisora": "Rock", "agenda": AGENDA})
    ajenas.al_mensaje({"tipo": "emisora_quitada", "usuario": "pedro", "emisora": "Rock"})
    assert radio.llamadas == []


def test_agenda_de_una_propia_se_ignora():
    ajenas, radio, _ = armar(radio=RadioFalsa(sintonia=(None, "Rock")))
    ajenas.al_mensaje({"tipo": "agenda_ajena", "usuario": "juan", "emisora": "Rock", "agenda": AGENDA})
    assert radio.llamadas == []


def test_emisora_quitada_apaga_la_radio():
    ajenas, radio = sintonizada()
    ajenas.al_mensaje({"tipo": "emisora_quitada", "usuario": "juan", "emisora": "Rock"})
    assert radio.llamadas == [("quitar_ajena", "juan", "Rock")]


def test_mensaje_roto_no_rompe():
    ajenas, radio = sintonizada()
    ajenas.al_mensaje({"tipo": "agenda_ajena", "usuario": "juan", "emisora": "Rock", "agenda": "roto"})
    ajenas.al_mensaje({"tipo": "agenda_ajena", "usuario": 3, "emisora": None})
    ajenas.al_mensaje({"tipo": "directorio", "cadenas": "no"})
    assert radio.llamadas == [] and ajenas.directorio() is None


def test_directorio_y_presencia():
    ajenas, _, _ = armar()
    assert ajenas.directorio() is None and ajenas.presencia() is None
    cadenas = [{"usuario": "juan", "nombre": "Juan", "emisoras": [{"nombre": "Rock", "icono": None}]}]
    quienes = [{"usuario": "juan", "nombre": "Juan", "sintonia": {"usuario": "ana", "emisora": "A"}}]
    ajenas.al_mensaje({"tipo": "directorio", "version": "d", "cadenas": cadenas})
    ajenas.al_mensaje({"tipo": "presencia", "version": "p", "escuchando": quienes})
    assert ajenas.directorio() == cadenas and ajenas.presencia() == quienes


# --- rotar ---

def directorio_de_prueba():
    return [{"usuario": "ana", "nombre": "Ana", "emisoras": []},
            {"usuario": "juan", "nombre": "Juan", "emisoras": [
                {"nombre": "Rock", "icono": None}, {"nombre": "Jazz", "icono": "v"}, {"nombre": "Pop", "icono": None}]}]


@pytest.mark.parametrize("paso, desde, hacia", [(+1, "Rock", "Jazz"), (+1, "Pop", "Rock"), (-1, "Rock", "Pop"),
                                               (-1, "Jazz", "Rock")])
def test_rotar_da_la_vuelta_en_la_cadena(paso, desde, hacia):
    radio = RadioFalsa(sintonia=("juan", desde))
    ajenas, _, sitio = armar(radio=radio, sitio=Sitio(respuesta(hacia)))
    ajenas.al_mensaje({"tipo": "directorio", "version": "d", "cadenas": directorio_de_prueba()})
    ajenas.rotar(paso, False)
    assert sitio.pedidos == [("juan", hacia)]
    assert radio.llamadas[0][1:3] == ("juan", radio.llamadas[0][2]) and radio.llamadas[0][2].nombre == hacia
    assert radio.llamadas[0][4] is False


def test_rotar_sin_directorio_es_sin_sitio():
    ajenas, radio, _ = armar(radio=RadioFalsa(sintonia=("juan", "Rock")))
    with pytest.raises(SinSitio):
        ajenas.rotar(+1, True)
    assert radio.llamadas == []


def test_rotar_con_la_emisora_fuera_del_directorio():
    ajenas, radio, _ = armar(radio=RadioFalsa(sintonia=("juan", "Fantasma")))
    ajenas.al_mensaje({"tipo": "directorio", "version": "d", "cadenas": directorio_de_prueba()})
    with pytest.raises(EmisoraAjenaInexistente):
        ajenas.rotar(+1, True)
    assert radio.llamadas == []


# --- IconosAjenos: la caché de los logos de otras cadenas ---

def _iconos(tmp_path, resultados, reloj=None):
    from cassette_fm.ajenas import IconosAjenos
    pedidos = []

    def bajar(usuario, nombre, version):
        pedidos.append((usuario, nombre, version))
        r = resultados(usuario, nombre, version) if callable(resultados) else resultados
        if isinstance(r, Exception):
            raise r
        return r

    return (IconosAjenos(tmp_path / "iconos-ajenos", bajar, **({"reloj": reloj} if reloj else {})), pedidos)


def test_iconos_ajenos_baja_una_vez_por_version(tmp_path):
    import hashlib
    iconos, pedidos = _iconos(tmp_path, ("image/png", b"\x89PNG1"))
    ruta = iconos.ruta("juan", "Rock", "v1")
    assert ruta.read_bytes() == b"\x89PNG1" and ruta.suffix == ".png"
    assert ruta.name == hashlib.sha256(b"juan/Rock").hexdigest() + "-v1.png"
    assert iconos.ruta("juan", "Rock", "v1") == ruta and pedidos == [("juan", "Rock", "v1")]
    # otra instancia (el servicio reiniciado) reusa el archivo
    otros, otros_pedidos = _iconos(tmp_path, ("image/png", b"x"))
    assert otros.ruta("juan", "Rock", "v1").read_bytes() == b"\x89PNG1" and otros_pedidos == []


def test_iconos_ajenos_version_nueva_baja_de_nuevo_y_limpia_la_vieja(tmp_path):
    iconos, pedidos = _iconos(tmp_path, ("image/jpeg", b"jpg"))
    vieja = iconos.ruta("juan", "Rock", "v1")
    nueva = iconos.ruta("juan", "Rock", "v2")
    assert nueva.suffix == ".jpg" and nueva != vieja and not vieja.exists()
    assert [p[2] for p in pedidos] == ["v1", "v2"]


def test_iconos_ajenos_sin_logo_no_insiste_enseguida(tmp_path):
    ahora = [100.0]
    iconos, pedidos = _iconos(tmp_path, None, reloj=lambda: ahora[0])
    assert iconos.ruta("juan", "Rock", "v1") is None and iconos.ruta("juan", "Rock", "v1") is None
    assert len(pedidos) == 1
    ahora[0] += 120
    iconos.ruta("juan", "Rock", "v1")
    assert len(pedidos) == 2


def test_iconos_ajenos_version_rara_no_escapa_de_la_carpeta(tmp_path):
    iconos, _ = _iconos(tmp_path, ("image/png", b"x"))
    ruta = iconos.ruta("../../juan", "../x", "../../v1")
    assert ruta.parent == tmp_path / "iconos-ajenos"


def test_iconos_ajenos_error_al_bajar_es_none(tmp_path):
    iconos, _ = _iconos(tmp_path, OSError("sin red"))
    assert iconos.ruta("juan", "Rock", "v1") is None


def test_iconos_ajenos_una_bajada_lenta_no_bloquea_un_acierto_de_cache(tmp_path):
    import threading
    from cassette_fm.ajenas import IconosAjenos
    en_curso, soltar = threading.Event(), threading.Event()

    def bajar(usuario, nombre, version):
        if nombre == "Lenta":
            en_curso.set()
            assert soltar.wait(5)
        return "image/png", b"\x89PNG-" + nombre.encode()

    iconos = IconosAjenos(tmp_path / "iconos-ajenos", bajar)
    rapida = iconos.ruta("juan", "Rapida", "v1")           # ya en la caché
    resultado = {}
    hilo = threading.Thread(target=lambda: resultado.update(ruta=iconos.ruta("juan", "Lenta", "v1")), daemon=True)
    hilo.start()
    assert en_curso.wait(5)
    # con la bajada de la otra en curso, un acierto de caché y otra bajada distinta siguen andando
    asegurado = []
    otro = threading.Thread(target=lambda: asegurado.append((iconos.ruta("juan", "Rapida", "v1"),
                                                             iconos.ruta("juan", "Otra", "v1"))), daemon=True)
    otro.start()
    otro.join(2)
    assert not otro.is_alive() and asegurado[0][0] == rapida and asegurado[0][1].read_bytes() == b"\x89PNG-Otra"
    soltar.set()
    hilo.join(5)
    assert resultado["ruta"].read_bytes() == b"\x89PNG-Lenta"


def test_iconos_ajenos_dos_pedidos_del_mismo_logo_bajan_una_vez(tmp_path):
    import threading
    from cassette_fm.ajenas import IconosAjenos
    en_curso, soltar, bajadas = threading.Event(), threading.Event(), []

    def bajar(usuario, nombre, version):
        bajadas.append(nombre)
        en_curso.set()
        assert soltar.wait(5)
        return "image/png", b"x"

    iconos = IconosAjenos(tmp_path / "iconos-ajenos", bajar)
    rutas = []
    hilos = [threading.Thread(target=lambda: rutas.append(iconos.ruta("juan", "Rock", "v1")), daemon=True)
             for _ in range(3)]
    for h in hilos:
        h.start()
    assert en_curso.wait(5)
    soltar.set()
    for h in hilos:
        h.join(5)
    assert bajadas == ["Rock"] and len(rutas) == 3 and len(set(rutas)) == 1


# --- final del plan 2: carreras, timeouts, presencia, Spotify, reconexión ---

def test_un_aviso_de_la_emisora_anterior_no_pisa_el_catalogo_de_la_que_se_sintoniza():
    """Un aviso de Jazz que pasó el filtro justo mientras se sintoniza Rock no deja a Rock sin su catálogo."""
    ajenas, radio, _ = armar(radio=RadioFalsa(sintonia=("juan", "Jazz")), sitio=Sitio(respuesta("Rock")))
    otro = {"dj": {}, "temas": [tema(URI_3, 70.0)]}

    def durante():
        ajenas.al_mensaje({"tipo": "emisora", "ok": True, "usuario": "juan", "emisora": "Jazz", "catalogo": otro,
                           "agenda": None})
        radio._sintonia = ("juan", "Rock")

    original = radio.sintonizar_ajena
    radio.sintonizar_ajena = lambda *a, **k: (durante(), original(*a, **k))
    ajenas.sintonizar("juan", "Rock")
    radio.llamadas.clear()
    ajenas.al_mensaje({"tipo": "agenda_ajena", "usuario": "juan", "emisora": "Rock", "agenda": AGENDA})
    (_, usuario, estacion), = radio.llamadas
    assert estacion.nombre == "Rock" and [p.uri for p in estacion.pistas] == [URI_1, URI_2]


def test_sintonizar_pasa_el_timeout_al_pedido():
    ajenas, _, sitio = armar(sitio=Sitio(respuesta()))
    ajenas.sintonizar("juan", "Rock", oir_aca=False, timeout=7.0)
    assert sitio.opciones == {"timeout": 7.0}
    ajenas, _, sitio = armar(sitio=Sitio(respuesta()))
    ajenas.sintonizar("juan", "Rock")
    assert sitio.opciones == {}


def test_sin_control_se_limpia_la_presencia_y_se_conserva_el_directorio():
    ajenas, _, _ = armar()
    cadenas = [{"usuario": "juan", "nombre": "Juan", "emisoras": []}]
    ajenas.al_mensaje({"tipo": "directorio", "version": "d", "cadenas": cadenas})
    ajenas.al_mensaje({"tipo": "presencia", "version": "p", "escuchando": [{"usuario": "juan"}]})
    ajenas.sin_control()
    assert ajenas.presencia() is None and ajenas.directorio() == cadenas


def test_sintonizar_una_ajena_sin_spotify_es_un_error_claro():
    ajenas, radio, _ = armar(sitio=Sitio(respuesta()))

    def sin_spotify(*a, **k):
        raise SpotifyNoConfigurado("la emisora 'Rock' es de Spotify y Spotify no está configurado")

    radio.sintonizar_ajena = sin_spotify
    with pytest.raises(SinSpotify, match=SOLO_PREMIUM):
        ajenas.sintonizar("juan", "Rock")
    assert issubclass(SpotifyNoConfigurado, ValueError)


def test_sintonizar_una_propia_de_spotify_sin_premium_es_sin_spotify():
    ajenas, radio, _ = armar()

    def sin_premium(*a, **k):
        raise SpotifyNoConfigurado()

    radio.sintonizar = sin_premium
    with pytest.raises(SinSpotify, match=SOLO_PREMIUM):
        ajenas.sintonizar(None, "Mi Rock")


def test_el_texto_unico_es_el_mismo_en_todos_lados():
    from cassette_fm import ajenas as modulo, reproductores
    assert modulo.SOLO_PREMIUM is reproductores.SOLO_PREMIUM
    assert SOLO_PREMIUM == "Solo disponible con una cuenta de Spotify Premium"
    assert not hasattr(modulo, "SIN_SPOTIFY")
    assert str(SinSpotify()) == str(SpotifyNoConfigurado()) == SOLO_PREMIUM


def directorio_con_tipos():
    return [{"usuario": "juan", "nombre": "Juan", "emisoras": [
        {"nombre": "Rock", "icono": None, "tipo": "spotify"}, {"nombre": "Jazz", "icono": None, "tipo": "mp3"},
        {"nombre": "Pop", "icono": None, "tipo": "spotify"}, {"nombre": "Folk", "icono": None}]}]


def test_sin_premium_no_pide_al_sitio_una_ajena_de_spotify():
    ajenas, radio, sitio = armar(sitio=Sitio(respuesta("Rock")))
    radio.spotify = False
    ajenas.al_mensaje({"tipo": "directorio", "version": "d", "cadenas": directorio_con_tipos()})
    with pytest.raises(SinSpotify, match=SOLO_PREMIUM):
        ajenas.sintonizar("juan", "Rock")
    assert sitio.pedidos == [] and radio.llamadas == []


def test_sin_premium_las_de_carpetas_y_las_sin_tipo_se_piden_igual():
    ajenas, radio, sitio = armar(sitio=Sitio(respuesta("Jazz"), respuesta("Folk")))
    radio.spotify = False
    ajenas.al_mensaje({"tipo": "directorio", "version": "d", "cadenas": directorio_con_tipos()})
    ajenas.sintonizar("juan", "Jazz")
    ajenas.sintonizar("juan", "Folk")
    assert sitio.pedidos == [("juan", "Jazz"), ("juan", "Folk")]


def test_con_premium_se_pide_la_de_spotify():
    ajenas, radio, sitio = armar(sitio=Sitio(respuesta("Rock")))
    ajenas.al_mensaje({"tipo": "directorio", "version": "d", "cadenas": directorio_con_tipos()})
    ajenas.sintonizar("juan", "Rock")
    assert sitio.pedidos == [("juan", "Rock")]


def test_rotar_sin_premium_saltea_las_de_spotify():
    radio = RadioFalsa(sintonia=("juan", "Folk"))
    radio.spotify = False
    ajenas, _, sitio = armar(radio=radio, sitio=Sitio(respuesta("Jazz")))
    ajenas.al_mensaje({"tipo": "directorio", "version": "d", "cadenas": directorio_con_tipos()})
    ajenas.rotar(+1, False)                     # Folk -> Rock (spotify) -> Jazz
    assert sitio.pedidos == [("juan", "Jazz")]
    radio._sintonia = ("juan", "Folk")
    ajenas2, _, sitio2 = armar(radio=radio, sitio=Sitio(respuesta("Jazz")))
    ajenas2.al_mensaje({"tipo": "directorio", "version": "d", "cadenas": directorio_con_tipos()})
    ajenas2.rotar(-1, False)                    # Folk -> Pop (spotify) -> Rock (spotify) -> Jazz
    assert sitio2.pedidos == [("juan", "Jazz")]


def test_rotar_sin_premium_y_sin_ninguna_disponible_da_solo_premium():
    radio = RadioFalsa(sintonia=("juan", "Rock"))
    radio.spotify = False
    ajenas, _, sitio = armar(radio=radio)
    ajenas.al_mensaje({"tipo": "directorio", "version": "d", "cadenas": [
        {"usuario": "juan", "nombre": "Juan", "emisoras": [
            {"nombre": "Rock", "icono": None, "tipo": "spotify"}, {"nombre": "Pop", "icono": None, "tipo": "spotify"}]}]})
    with pytest.raises(SinSpotify, match=SOLO_PREMIUM):
        ajenas.rotar(+1, True)
    assert sitio.pedidos == []


# --- resincronizar al reconectar ---

def test_resincronizar_aplica_la_agenda_y_el_ajuste_nuevos():
    nueva = {"version": "v9", "corrimiento": 99.0, "pedidos": []}
    ajenas, radio = sintonizada(desfase=2.0)
    ajenas._pedir.respuestas.append(respuesta(agenda=nueva, desfase_dueno=0.5))
    ajenas.resincronizar()
    (_, usuario, estacion, ajuste), = radio.llamadas
    assert usuario == "juan" and estacion.corrimiento == 99.0 and ajuste == 2.0


def test_resincronizar_con_la_emisora_borrada_la_quita():
    ajenas, radio = sintonizada()
    ajenas._pedir.respuestas.append({"tipo": "emisora", "id": "x", "ok": False, "error": "esa emisora no existe"})
    ajenas.resincronizar()
    assert radio.llamadas == [("quitar_ajena", "juan", "Rock")]


@pytest.mark.parametrize("contestacion", [{"tipo": "emisora", "id": "x", "ok": False, "error": "demasiados pedidos: probá en un minuto"},
                                          SinSitio()])
def test_resincronizar_con_otro_error_no_hace_nada(contestacion):
    ajenas, radio = sintonizada()
    ajenas._pedir.respuestas.append(contestacion)
    ajenas.resincronizar()
    assert radio.llamadas == []


def test_resincronizar_sin_ajena_no_pide_nada():
    for sintonia in (None, (None, "Mi Rock")):
        ajenas, radio, sitio = armar(radio=RadioFalsa(sintonia=sintonia))
        ajenas.resincronizar()
        assert sitio.pedidos == [] and radio.llamadas == []


# --- emisoras MP3 (piezas) ---

ID_1, ID_2, ID_3 = "a" * 32, "b" * 32, "c" * 32


def tema_mp3(id=ID_1, duracion=200.0, titulo="Uno"):
    return {"id": id, "duracion": duracion, "titulo": titulo, "artista": "Ana", "cancion": "Uno", "album": "Disco",
            "isrc": None}


CATALOGO_MP3 = {"tipo": "mp3", "dj": {"voz": "x", "idioma": "es"},
                "temas": [tema_mp3(ID_1), tema_mp3(ID_2, 100.0, "Dos"), tema_mp3(ID_3, 50.0, "Tres")]}


def test_estacion_de_mp3_arma_piezas_con_orden_fijo(tmp_path):
    e = estacion_de("Rock", CATALOGO_MP3, {"corrimiento": 5.0}, tmp_path, "juan")
    assert e.fuente == "pieza" and e.orden_fijo and e.corrimiento == 5.0 and e.pedidos == ()
    assert [p.id_pieza for p in e.pistas] == [ID_1, ID_2, ID_3]          # en el orden del catálogo
    assert [p.clave for p in e.pistas] == [ID_1, ID_2, ID_3]
    p = e.pistas[0]
    assert p.fuente == "pieza" and p.duracion == 200.0 and p.titulo == "Uno" and p.artista == "Ana"
    assert p.ruta.parent == tmp_path and p.ruta.name.endswith(f"-{ID_1}.opus") and p.ruta.suffix == ".opus"
    # un usuario distinto no comparte archivo con otro (los ids son por cuenta)
    otra = estacion_de("Rock", CATALOGO_MP3, None, tmp_path, "pepe")
    assert otra.pistas[0].ruta != p.ruta
    # el nombre no deja salir de la carpeta aunque el usuario tenga barras
    rara = estacion_de("Rock", CATALOGO_MP3, None, tmp_path, "../x/y")
    assert rara.pistas[0].ruta.parent == tmp_path


@pytest.mark.parametrize("malo", [{"id": "../../etc/passwd"}, {"id": "A" * 32}, {"id": "a" * 31}, {"id": 7}, {}])
def test_estacion_de_mp3_rechaza_ids_mal_formados(tmp_path, malo):
    catalogo = {**CATALOGO_MP3, "temas": [{**tema_mp3(), **malo}] if malo else [{k: v for k, v in tema_mp3().items() if k != "id"}]}
    with pytest.raises(ValueError):
        estacion_de("Rock", catalogo, None, tmp_path, "juan")


def test_estacion_de_mp3_sin_carpeta_no_se_puede():
    with pytest.raises(ValueError):
        estacion_de("Rock", CATALOGO_MP3, None)


def test_sintonizar_mp3_sin_spotify_anda(tmp_path):
    sitio = Sitio(respuesta(catalogo=CATALOGO_MP3, agenda={"corrimiento": 0.0}, desfase_dueno=2.0))
    ajenas = Ajenas(RadioFalsa(), sitio, lambda: "ana", lambda: 5.0, carpeta_piezas=tmp_path)
    ajenas.sintonizar("juan", "Rock")
    llamada = ajenas._radio.llamadas[0]
    assert llamada[0] == "sintonizar_ajena" and llamada[2].fuente == "pieza" and llamada[3] == 5.0


class RadioConCambios(RadioFalsa):
    """La radio falsa que avisa los cambios y dice si suena una ajena."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.interesados = []
        self.suena = None                       # (usuario, estacion, ajuste) o None

    def escuchar_cambios(self, funcion):
        self.interesados.append(funcion)

    def ajena_sonando(self):
        return self.suena

    def sintonizar_ajena(self, usuario, estacion, ajuste_reloj=0.0, oir_aca=True):
        super().sintonizar_ajena(usuario, estacion, ajuste_reloj, oir_aca)
        self.suena = (usuario, estacion, ajuste_reloj)
        for f in self.interesados:
            f()

    def actualizar_ajena(self, usuario, estacion, ajuste_reloj=None):
        super().actualizar_ajena(usuario, estacion, ajuste_reloj)
        self.suena = (usuario, estacion, self.suena[2] if ajuste_reloj is None else ajuste_reloj)


class BajadaFalsa:
    def __init__(self):
        self.llamadas = []

    def seguir(self, usuario, estacion, ajuste):
        self.llamadas.append(("seguir", usuario, estacion.nombre, ajuste))

    def dejar(self):
        self.llamadas.append(("dejar",))


def test_la_bajada_sigue_la_ajena_mp3_y_la_deja_al_cambiar_de_emisora(tmp_path):
    radio, bajada = RadioConCambios(), BajadaFalsa()
    sitio = Sitio(respuesta(catalogo=CATALOGO_MP3, agenda=None, desfase_dueno=None))
    ajenas = Ajenas(radio, sitio, lambda: "ana", lambda: 4.0, carpeta_piezas=tmp_path, bajada=bajada)
    ajenas.sintonizar("juan", "Rock")
    assert bajada.llamadas[-1] == ("seguir", "juan", "Rock", 4.0)
    radio.suena = None                                   # se apagó o cambió a una propia
    for f in radio.interesados:
        f()
    assert bajada.llamadas[-1] == ("dejar",)


def test_la_bajada_no_sigue_una_ajena_de_spotify(tmp_path):
    radio, bajada = RadioConCambios(), BajadaFalsa()
    ajenas = Ajenas(radio, Sitio(respuesta()), lambda: "ana", lambda: 0.0, carpeta_piezas=tmp_path, bajada=bajada)
    ajenas.sintonizar("juan", "Rock")
    assert ("seguir", "juan", "Rock", 0.0) not in bajada.llamadas and bajada.llamadas[-1] == ("dejar",)


def test_el_empuje_de_una_agenda_mp3_actualiza_la_bajada(tmp_path):
    radio, bajada = RadioConCambios(), BajadaFalsa()
    sitio = Sitio(respuesta(catalogo=CATALOGO_MP3, agenda=None))
    ajenas = Ajenas(radio, sitio, lambda: "ana", lambda: 4.0, carpeta_piezas=tmp_path, bajada=bajada)
    ajenas.sintonizar("juan", "Rock")
    bajada.llamadas.clear()
    ajenas.al_mensaje({"tipo": "agenda_ajena", "usuario": "juan", "emisora": "Rock", "agenda": {"corrimiento": 9.0}})
    assert radio.llamadas[-1][0] == "actualizar_ajena" and radio.llamadas[-1][2].corrimiento == 9.0
    assert bajada.llamadas == [("seguir", "juan", "Rock", 4.0)]


# --- el DJ publicado de la emisora ajena ---

def test_ajenas_guarda_el_dj_publicado_del_catalogo():
    dj = {"voz": "ef_dora", "idioma": "es", "personalidad": "cálido", "ubicacion": {"lat": -34.6, "lon": -58.4}}
    ajenas, _, _ = armar(sitio=Sitio(respuesta(catalogo={**CATALOGO, "dj": dj})))
    assert ajenas.dj_publicado("juan", "Rock") is None             # antes de sintonizar no se sabe
    ajenas.sintonizar("juan", "Rock")
    assert ajenas.dj_publicado("juan", "Rock") == dj
    assert ajenas.dj_publicado("juan", "Jazz") is None and ajenas.dj_publicado("otro", "Rock") is None


def test_ajenas_toma_el_dj_nuevo_con_el_catalogo_nuevo():
    ajenas, radio = sintonizada()
    ajenas.al_mensaje({**respuesta(catalogo={**CATALOGO, "dj": {"voz": "otra", "idioma": "en"}}), "id": None})
    assert ajenas.dj_publicado("juan", "Rock") == {"voz": "otra", "idioma": "en"}


def test_ajenas_dj_publicado_ignora_un_dj_roto():
    ajenas, _, _ = armar(sitio=Sitio(respuesta(catalogo={**CATALOGO, "dj": "roto"})))
    ajenas.sintonizar("juan", "Rock")
    assert ajenas.dj_publicado("juan", "Rock") is None


# --- voces compartidas ---

VOZ = {"tipo": "voz", "usuario": "juan", "emisora": "Rock", "corte": "ab" * 8, "inicio_tema": 10.0, "inicio_voz": 11.0,
       "duracion": 5.0, "destino": URI_1, "url": "https://x/y"}
UNA_VOZ = {"corte": "ab" * 8, "inicio_tema": 10.0, "inicio_voz": 11.0, "duracion": 5.0, "destino": URI_1, "url": "https://x/y"}


def test_el_empuje_voz_va_al_dj_compartido():
    ajenas, radio, _ = armar()
    recibidas = []
    ajenas.al_voz = recibidas.append
    ajenas.al_mensaje(VOZ)
    assert recibidas == [VOZ]


def test_el_empuje_voz_sin_dj_compartido_se_ignora():
    ajenas, radio, _ = armar()
    ajenas.al_mensaje(VOZ)                                  # sin enchufar: no falla
    assert radio.llamadas == []


def test_sintonizar_una_ajena_pasa_sus_voces_vigentes_despues_de_sintonizar():
    ajenas, radio, _ = armar(sitio=Sitio(respuesta(voces=[UNA_VOZ])))
    pasadas = []
    ajenas.al_voces = lambda usuario, nombre, voces: pasadas.append((usuario, nombre, voces, len(radio.llamadas)))
    ajenas.sintonizar("juan", "Rock")
    assert pasadas == [("juan", "Rock", [UNA_VOZ], 1)]      # después de sintonizar en la radio, que ya tiene la emisora


def test_resincronizar_pasa_las_voces_de_la_respuesta():
    ajenas, radio = sintonizada()
    pasadas = []
    ajenas.al_voces = lambda usuario, nombre, voces: pasadas.append((usuario, nombre, voces))
    ajenas._pedir.respuestas.append(respuesta(voces=[UNA_VOZ]))
    ajenas.resincronizar()
    assert pasadas == [("juan", "Rock", [UNA_VOZ])]


def test_una_respuesta_sin_voces_no_pasa_nada():
    ajenas, radio, _ = armar(sitio=Sitio(respuesta()))
    pasadas = []
    ajenas.al_voces = lambda *a: pasadas.append(a)
    ajenas.sintonizar("juan", "Rock")
    assert pasadas == []
