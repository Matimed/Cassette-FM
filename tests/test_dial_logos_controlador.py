"""El controlador del dial de logos (`dial_logos.Dial`): la clase `Dial` de applet.js, sin GTK. Se prueba con una radio
falsa (responde en el acto, salvo las rutas que se retienen) y temporizadores que se disparan a mano."""
import pytest

from cassette_fm import dial_logos as L

CADENAS = [
    {"usuario": "yo", "nombre": "Yo", "emisoras": [{"nombre": "Rock", "icono": None, "oyentes": []},
                                                   {"nombre": "Jazz", "icono": None, "oyentes": []},
                                                   {"nombre": "Tango", "icono": None, "oyentes": []}]},
    {"usuario": "juan", "nombre": "Juan", "emisoras": [
        {"nombre": "Cumbia", "icono": None, "oyentes": []},
        {"nombre": "Rock", "icono": None, "oyentes": [{"usuario": "ana", "nombre": "Ana"}]}]},
]
SONANDO = {"encendida": True, "monitor_local": True, "estacion": "Rock", "usuario": None, "pista": "Tema 1",
           "volumen": 60, "estaciones": ["Rock", "Jazz", "Tango"], "iconos": {}}


class Radio:
    """La API falsa: `respuestas[ruta]` es (código, datos) o una función del cuerpo que lo devuelve."""

    def __init__(self, respuestas):
        self.respuestas = dict(respuestas)
        self.pedidos = []
        self.retener = set()
        self.retenidos = []
        self.timers = []
        self.eventos = []

    def pedir(self, metodo, ruta, cuerpo, al_responder):
        self.pedidos.append((metodo, ruta, cuerpo))
        if ruta in self.retener:
            self.retenidos.append((ruta, cuerpo, al_responder))
            return
        al_responder(*self._respuesta(ruta, cuerpo))

    def _respuesta(self, ruta, cuerpo):
        r = self.respuestas.get(ruta, (404, {"error": "no existe"}))
        return r(cuerpo) if callable(r) else r

    def soltar(self, respuesta=None):
        ruta, cuerpo, al_responder = self.retenidos.pop(0)
        al_responder(*(respuesta or self._respuesta(ruta, cuerpo)))

    def programar(self, ms, funcion):
        marca = [ms, funcion, True]
        self.timers.append(marca)
        return marca

    def cancelar(self, marca):
        marca[2] = False

    def activos(self):
        return [(ms, f) for ms, f, activo in self.timers if activo]

    def disparar(self, ms):
        """Dispara el timer activo de `ms` (el último que se programó con esa espera)."""
        marca = next(m for m in reversed(self.timers) if m[2] and m[0] == ms)
        marca[2] = False
        marca[1]()

    def rutas(self):
        return [r for _, r, _ in self.pedidos]


def _dial(radio):
    return L.Dial(radio.pedir, radio.programar, radio.cancelar,
                  lambda evento, datos: radio.eventos.append((evento, datos)))


def _sintonia(radio):
    """El último pedido de sintonía (después de cada uno, la vigilia pide /estado)."""
    return [p for p in radio.pedidos if p[1] in ("/sintonizar", "/api/sintonizar")][-1]


def _cierre(radio, dial):
    return [ms for ms, f in radio.activos() if f == dial.cerrar]


@pytest.fixture
def radio():
    return Radio({"/estado": (200, SONANDO), "/api/cadenas": (200, {"cadenas": CADENAS}),
                  "/sintonizar": lambda c: (200, {**SONANDO, "estacion": c["estacion"]}),
                  "/api/sintonizar": lambda c: (200, {**SONANDO, "estacion": c["estacion"], "usuario": c["usuario"]}),
                  "/volumen": lambda c: (200, {**SONANDO, "volumen": c["valor"]}),
                  "/alternar": (200, {**SONANDO, "monitor_local": False}),
                  "/saltar": (200, {**SONANDO, "pista": "Tema 2"}),
                  "/encender": (200, {**SONANDO, "pista": None})})


def test_abrir_con_la_radio_sonando_empieza_en_lo_que_suena(radio):
    dial = _dial(radio)
    dial.abrir()
    assert radio.rutas() == ["/estado", "/api/cadenas"]
    assert (dial.i, dial.actual) == (0, "Rock")
    assert dial.textos() == ("Tu cadena", "Rock", L.barra_volumen(60))
    assert dial.fila() == [("Tango", -1), ("Rock", 0), ("Jazz", 1)]
    assert _cierre(radio, dial) == [L.CIERRE_MS]


def test_la_emisora_que_suena_fuera_del_aire_lo_dice_en_los_textos(radio):
    radio.respuestas["/estado"] = (200, {**SONANDO, "fuera_del_aire": True})
    dial = _dial(radio)
    dial.abrir()
    assert dial.textos()[1] == "Rock · fuera del aire"
    assert L.FUERA_DEL_AIRE == "fuera del aire"
    dial.estado = {**dial.estado, "fuera_del_aire": False}
    assert dial.textos()[1] == "Rock"


def test_abrir_en_la_cadena_ajena_que_suena(radio):
    radio.respuestas["/estado"] = (200, {**SONANDO, "estacion": "Rock", "usuario": "juan"})
    dial = _dial(radio)
    dial.abrir()
    assert (dial.i, dial.actual) == (1, "Rock")
    assert dial.textos()[0] == "Cadena de Juan"


def test_abrir_apagada_la_prende_y_vigila_la_musica(radio):
    radio.respuestas["/estado"] = (200, {**SONANDO, "encendida": False, "pista": None})
    dial = _dial(radio)
    dial.abrir()
    assert radio.rutas() == ["/estado", "/encender", "/api/cadenas", "/estado"]
    assert _cierre(radio, dial) == [L.ESPERA_MAX_MS]            # sintonizando: espera la música
    radio.respuestas["/estado"] = (200, {**SONANDO, "pista": "Tema 2"})
    radio.disparar(L.VIGILIA_MS)                                 # la vigilia vuelve a mirar: ya suena
    assert _cierre(radio, dial) == [L.CIERRE_MS]


def test_abrir_muteada_aca_tambien_la_prende(radio):
    radio.respuestas["/estado"] = (200, {**SONANDO, "monitor_local": False})
    _dial(radio).abrir()
    assert "/encender" in radio.rutas()


def test_abrir_sin_radio_avisa_y_cierra(radio):
    radio.respuestas["/estado"] = (0, None)
    dial = _dial(radio)
    dial.abrir()
    assert dial.textos() == (None, "cassette-fm no responde", " ")
    assert _cierre(radio, dial) == [L.AVISO_MS]
    radio.disparar(L.AVISO_MS)
    assert dial.cerrado and ("cerrar", {}) in radio.eventos


def test_al_abrir_muestra_puntos_suspensivos_mientras_espera(radio):
    radio.retener.add("/estado")
    dial = _dial(radio)
    dial.abrir()
    assert dial.textos() == (None, "…", " ")
    assert _cierre(radio, dial) == [L.CIERRE_MS]                 # pase lo que pase, se cierra solo


def test_sin_cadenas_usa_el_estado(radio):
    radio.respuestas["/api/cadenas"] = (0, None)
    dial = _dial(radio)
    dial.abrir()
    assert [c["usuario"] for c in dial.cadenas] == [""]
    assert dial.actual == "Rock" and dial.textos()[0] is None       # una sola cadena: sin rótulo
    dial.mover(+1)
    assert _sintonia(radio) == ("POST", "/sintonizar", {"estacion": "Jazz"})


def test_cadena_propia_vacia(radio):
    radio.respuestas["/api/cadenas"] = (200, {"cadenas": [{"usuario": "yo", "nombre": "Yo", "emisoras": []}]})
    radio.respuestas["/estado"] = (200, {**SONANDO, "estaciones": []})
    dial = _dial(radio)
    dial.abrir()
    assert dial.actual is None and dial.fila() == []
    dial.mover(+1)
    dial.cambiar_cadena(+1)
    assert radio.rutas() == ["/estado", "/api/cadenas"]


def test_mover_sintoniza_en_el_acto(radio):
    dial = _dial(radio)
    dial.abrir()
    radio.retener.add("/sintonizar")
    dial.tecla("Right")
    assert dial.actual == "Jazz"                                  # la tira se mueve antes de que responda
    assert radio.pedidos[-1] == ("POST", "/sintonizar", {"estacion": "Jazz"})
    assert ("fila", {"animado": True}) in radio.eventos
    radio.soltar()
    dial.tecla("Down")                                            # la cadena de Juan: la que tiene oyentes
    assert (dial.i, dial.actual) == (1, "Rock")
    assert _sintonia(radio) == ("POST", "/api/sintonizar", {"usuario": "juan", "estacion": "Rock"})


def test_flechas_seguidas_un_pedido_por_vez(radio):
    dial = _dial(radio)
    dial.abrir()
    radio.retener.add("/sintonizar")
    for _ in range(3):
        dial.mover(+1)
    assert dial.actual == "Rock"                                  # Jazz, Tango, Rock (dio la vuelta)
    sintonias = [p for p in radio.pedidos if p[1] == "/sintonizar"]
    assert sintonias == [("POST", "/sintonizar", {"estacion": "Jazz"})]
    radio.soltar()
    sintonias = [p for p in radio.pedidos if p[1] == "/sintonizar"]
    assert sintonias[-1] == ("POST", "/sintonizar", {"estacion": "Rock"}) and len(sintonias) == 2


def test_error_de_un_pedido_viejo_no_se_muestra(radio):
    dial = _dial(radio)
    dial.abrir()
    radio.retener.add("/sintonizar")
    dial.mover(+1)                                                # pedido 1 (Jazz)
    dial.mover(+1)                                                # pedido 2 (Tango), en espera
    radio.soltar((503, {"error": "el sitio no responde"}))        # falla el 1: ya se pidió otra
    assert dial.textos()[1] == "Tango"


def test_error_al_sintonizar_avisa_sin_cerrar(radio):
    radio.respuestas["/sintonizar"] = (404, {"error": "no existe esa emisora"})
    dial = _dial(radio)
    dial.abrir()
    dial.mover(+1)
    assert dial.textos() == (None, "no existe esa emisora", " ") and not dial.cerrado
    radio.disparar(L.AVISO_MS)
    assert dial.textos()[1] == "Jazz" and not dial.cerrado


def test_cambiar_cadena_recuerda_la_emisora(radio):
    dial = _dial(radio)
    dial.abrir()
    dial.mover(+1)                                                # Jazz en la propia
    dial.cambiar_cadena(+1)
    assert ("cadena", {"vieja": 0, "nueva": 1, "paso": 1}) in radio.eventos
    dial.mover(-1)                                                # Cumbia en la de Juan
    dial.cambiar_cadena(-1)
    assert (dial.i, dial.actual) == (0, "Jazz")
    dial.cambiar_cadena(+1)
    assert (dial.i, dial.actual) == (1, "Cumbia")


def test_con_una_sola_cadena_arriba_y_abajo_no_hacen_nada(radio):
    radio.respuestas["/api/cadenas"] = (200, {"cadenas": CADENAS[:1]})
    dial = _dial(radio)
    dial.abrir()
    dial.tecla("Down")
    assert dial.i == 0 and radio.rutas() == ["/estado", "/api/cadenas"]


def test_volumen_y_muteada(radio):
    dial = _dial(radio)
    dial.abrir()
    dial.tecla("plus")
    assert radio.pedidos[-1] == ("POST", "/volumen", {"valor": 65})
    assert dial.textos()[2] == L.barra_volumen(65)
    dial.alternar()                                               # la respuesta trae monitor_local: false
    assert dial.textos()[2] == "Muteada"
    dial.tecla("plus")                                            # subir la desmutea
    assert dial.textos()[2] == L.barra_volumen(70)
    for _ in range(20):
        dial.cambiar_volumen(-L.PASO_VOLUMEN)
    assert dial.textos()[2] == "Apagada" and radio.pedidos[-1] == ("POST", "/volumen", {"valor": 0})


def test_alternar_de_a_uno(radio):
    dial = _dial(radio)
    dial.abrir()
    radio.retener.add("/alternar")
    dial.tecla("space")
    dial.tecla("space")
    assert radio.rutas().count("/alternar") == 1
    radio.soltar()
    dial.tecla("space")
    assert radio.rutas().count("/alternar") == 2


def test_saltar_con_la_s_no_cierra_y_muestra_el_tema_nuevo(radio):
    dial = _dial(radio)
    dial.abrir()
    antes = len(radio.eventos)
    dial.tecla("s")
    assert radio.pedidos[-1] == ("POST", "/saltar", None)
    assert dial.estado["pista"] == "Tema 2" and not dial.cerrado
    assert ("textos", {}) in radio.eventos[antes:]
    assert _cierre(radio, dial) == [L.CIERRE_MS]                # el cierre se reinicia, no se cierra


def test_saltar_de_a_uno(radio):
    dial = _dial(radio)
    dial.abrir()
    radio.retener.add("/saltar")
    dial.tecla("s")
    dial.tecla("s")
    assert radio.rutas().count("/saltar") == 1
    radio.soltar()
    dial.tecla("s")
    assert radio.rutas().count("/saltar") == 2


def test_saltar_sin_nada_sonando_no_pide(radio):
    dial = _dial(radio)
    dial.abrir()
    dial.estado = {**dial.estado, "encendida": False}
    dial.tecla("s")
    assert "/saltar" not in radio.rutas()


def test_saltar_si_no_responde_avisa_y_cierra(radio):
    radio.respuestas["/saltar"] = (0, None)
    dial = _dial(radio)
    dial.abrir()
    dial.tecla("s")
    assert dial.aviso == "cassette-fm no responde"


def test_cierre_a_los_8_segundos_sin_tocar_nada(radio):
    dial = _dial(radio)
    dial.abrir()
    radio.retener.add("/estado")
    radio.respuestas["/estado"] = (200, {**SONANDO, "estacion": "Jazz", "pista": "Otro"})
    dial.mover(+1)                                                # sintoniza y la vigilia pregunta si ya suena
    assert _cierre(radio, dial) == [L.ESPERA_MAX_MS]              # mientras tanto, espera hasta 12 s
    radio.soltar()                                                # ya suena: el cierre vuelve a contar 8 s
    assert _cierre(radio, dial) == [L.CIERRE_MS] and not dial.cerrado
    radio.disparar(L.CIERRE_MS)
    assert dial.cerrado


def test_escape_y_enter_cierran(radio):
    for tecla in ("Escape", "Return", "KP_Enter"):
        dial = _dial(radio)
        dial.abrir()
        dial.tecla(tecla)
        assert dial.cerrado, tecla
        assert all(not activo for _, _, activo in radio.timers)   # no queda nada programado


def test_clic_en_un_logo_de_la_cadena_que_se_ve(radio):
    dial = _dial(radio)
    dial.abrir()
    dial.clic_en_logo(1, "Cumbia")                                # otra cadena: no
    assert dial.actual == "Rock"
    dial.clic_en_logo(0, "Tango")
    assert dial.actual == "Tango" and _sintonia(radio) == ("POST", "/sintonizar", {"estacion": "Tango"})


def test_elegir_la_que_ya_suena_no_vuelve_a_pedirla(radio):
    dial = _dial(radio)
    dial.abrir()
    dial.elegir("Rock")
    assert radio.rutas() == ["/estado", "/api/cadenas"]


# --- emisoras que esta PC no puede tocar (Spotify sin Premium) ---

SIN_PREMIUM = [
    {"usuario": "yo", "nombre": "Yo", "emisoras": [
        {"nombre": "Rock", "tipo": "mp3", "disponible": True, "icono": None, "oyentes": []},
        {"nombre": "Pop", "tipo": "spotify", "disponible": False, "icono": None, "oyentes": []},
        {"nombre": "Jazz", "tipo": "mp3", "disponible": True, "icono": None, "oyentes": []}]},
    {"usuario": "juan", "nombre": "Juan", "emisoras": [
        {"nombre": "Lista", "tipo": "spotify", "disponible": False, "icono": None, "oyentes": []}]},
]


@pytest.fixture
def radio_sin_premium(radio):
    radio.respuestas["/api/cadenas"] = (200, {"cadenas": SIN_PREMIUM})
    return radio


def test_elegir_una_no_disponible_la_muestra_con_el_aviso_y_no_sintoniza(radio_sin_premium):
    radio = radio_sin_premium
    dial = _dial(radio)
    dial.abrir()
    dial.mover(+1)                                      # Rock -> Pop (Spotify sin Premium)
    assert dial.actual == "Pop"
    assert "/sintonizar" not in radio.rutas()
    assert dial.textos()[1:] == ("Pop", L.SOLO_PREMIUM)
    assert ("fila", {"animado": True}) in radio.eventos
    assert dial.actual_disponible() is False
    dial.mover(+1)                                      # Pop -> Jazz: esta sí se sintoniza
    assert _sintonia(radio)[2] == {"estacion": "Jazz"}
    assert dial.textos()[2] == L.barra_volumen(60)


def test_clic_en_una_no_disponible_no_sintoniza(radio_sin_premium):
    radio = radio_sin_premium
    dial = _dial(radio)
    dial.abrir()
    dial.clic_en_logo(0, "Pop")
    assert dial.actual == "Pop" and "/sintonizar" not in radio.rutas()


def test_enter_sobre_una_no_disponible_avisa_sin_cerrar_ni_sintonizar(radio_sin_premium):
    radio = radio_sin_premium
    dial = _dial(radio)
    dial.abrir()
    dial.mover(+1)
    dial.tecla("Return")
    assert not dial.cerrado
    assert dial.textos() == (None, L.SOLO_PREMIUM, " ")
    assert "/sintonizar" not in radio.rutas()
    radio.disparar(L.AVISO_MS)                          # el aviso se va solo
    assert dial.textos()[1] == "Pop"
    dial.tecla("KP_Enter")
    assert not dial.cerrado
    dial.tecla("Escape")                                # Escape cierra siempre
    assert dial.cerrado


def test_enter_sobre_una_disponible_cierra(radio_sin_premium):
    dial = _dial(radio_sin_premium)
    dial.abrir()
    dial.tecla("Return")
    assert dial.cerrado


def test_cambiar_a_una_cadena_cuya_emisora_no_esta_disponible_no_sintoniza(radio_sin_premium):
    radio = radio_sin_premium
    dial = _dial(radio)
    dial.abrir()
    dial.cambiar_cadena(+1)
    assert (dial.i, dial.actual) == (1, "Lista")
    assert "/api/sintonizar" not in radio.rutas()
    assert dial.textos()[0:3] == ("Cadena de Juan", "Lista", L.SOLO_PREMIUM)


def test_sin_el_campo_disponible_todas_se_sintonizan(radio):
    dial = _dial(radio)
    dial.abrir()
    assert dial.actual_disponible() is True
    dial.mover(+1)
    assert _sintonia(radio)[2] == {"estacion": "Jazz"}
