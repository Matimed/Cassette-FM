"""El dial de logos fuera de Cinnamon: la lógica, sin GTK. Son las funciones de `applet/cassette-fm@cassette-fm/logic.js`
y la clase `Dial` de `applet.js` pasadas a Python, con los mismos valores, para que el dial de `dial_gtk.py` se comporte
igual que el de Cinnamon.

Lo importan el `.venv` (las pruebas) y el Python del sistema (el dial de GTK), que puede ser más viejo: solo la
biblioteca estándar y nada posterior a Python 3.10."""
from __future__ import annotations

from typing import Callable

# Lo que se ve en lugar de la pista cuando la emisora es de otra cadena y no tiene audio: el mismo texto en el applet
# (logic.js), la terminal, este dial y la web.
FUERA_DEL_AIRE = "fuera del aire"

# Lo que se avisa al querer sintonizar una emisora de Spotify en una PC que no puede tocarla (sin Premium): el mismo
# texto que la radio, el applet (logic.js), la terminal y la web.
SOLO_PREMIUM = "Solo disponible con una cuenta de Spotify Premium"

# --- las medidas y los tiempos de applet.js ---

GRANDE = 160            # el logo de la emisora actual
CHICO = 96              # los demás
PASO = 120              # distancia entre los centros de los logos chicos
LADO = 3                # logos a cada lado de la actual
ANIMACION_MS = 150
RODILLO_MS = 220        # lo que tarda en deslizarse la tira al cambiar de cadena
OYENTES_ALTO = 22       # el renglón con quién más escucha, arriba de cada logo
CIERRE_MS = 8000        # sin tocar nada, se cierra solo (cuenta desde que suena la música de la emisora)
ESPERA_MAX_MS = 12000   # mientras sintoniza: lo más que espera la música antes de cerrarse igual
VIGILIA_MS = 300        # cada cuánto mira si ya suena
AVISO_MS = 2000         # lo que dura el aviso de "no responde"
PASO_VOLUMEN = 5
ALTURA = 0.08           # el borde de arriba de la tira, en fracción del alto del monitor
ANCHO_TEXTOS = 350      # ancho fijo del recuadro de los textos (centrado bajo la fila)


def centro(d: int) -> float:
    """Centro (en x, relativo al centro de la fila) del logo con desplazamiento `d`."""
    if d == 0:
        return 0
    primero = GRANDE / 2 + CHICO / 2 + 16
    return (1 if d > 0 else -1) * (primero + (abs(d) - 1) * PASO)


ANCHO_FILA = 2 * (centro(LADO) + CHICO / 2)
ALTO_FILA = GRANDE + OYENTES_ALTO


def ease_out_quad(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return 1 - (1 - t) * (1 - t)


# --- las funciones de logic.js ---

def fila_dial(estaciones: list[str], actual: str | None, lado: int = LADO) -> list[tuple[str, int]]:
    """Los logos que se ven, de izquierda a derecha: (nombre, desplazamiento) con la actual en 0. La fila es circular;
    con más de 2·lado+1 emisoras se ven `lado` a cada lado; con menos, todas (la que sobra, a la derecha)."""
    n = len(estaciones)
    if n == 0:
        return []
    i = estaciones.index(actual) if actual in estaciones else 0
    izquierda = lado if n > 2 * lado + 1 else (n - 1) // 2
    derecha = lado if n > 2 * lado + 1 else n - 1 - izquierda
    return [(estaciones[(i + d) % n], d) for d in range(-izquierda, derecha + 1)]


def disponible(emisora: dict | None) -> bool:
    """¿Se puede sintonizar? La radio dice `disponible: false` solo en las que esta PC no puede tocar; en una radio vieja
    el campo no está y vale como disponible."""
    return emisora is None or emisora.get("disponible") is not False


def emisora_disponible(cadena: dict | None, nombre: str | None) -> bool:
    """¿Está disponible la emisora `nombre` de la cadena? Una que no está en la cadena (o None) cuenta como disponible."""
    emisora = next((e for e in (cadena or {}).get("emisoras") or [] if e.get("nombre") == nombre), None)
    return disponible(emisora)


def ayuda_del_dial(disponible_la_elegida: bool, muteada_local: bool, volumen: int) -> str:
    """El renglón de abajo del dial: SOLO_PREMIUM si la emisora elegida no se puede tocar; si no, el volumen."""
    if not disponible_la_elegida:
        return SOLO_PREMIUM
    return "Muteada" if muteada_local and volumen > 0 else barra_volumen(volumen)


# Los nombres de GDK (Gdk.keyval_name): ▲ ▼ cambian de cadena; el volumen es + − y RePág/AvPág; el teclado numérico, con
# y sin NumLock.
_TECLAS = {
    "Left": "anterior", "KP_Left": "anterior", "KP_4": "anterior",
    "Right": "siguiente", "KP_Right": "siguiente", "KP_6": "siguiente",
    "Up": "cadenaAnterior", "KP_Up": "cadenaAnterior", "KP_8": "cadenaAnterior",
    "Down": "cadenaSiguiente", "KP_Down": "cadenaSiguiente", "KP_2": "cadenaSiguiente",
    "plus": "subir", "KP_Add": "subir", "Page_Up": "subir", "Prior": "subir", "KP_Page_Up": "subir", "KP_Prior": "subir",
    "minus": "bajar", "KP_Subtract": "bajar", "Page_Down": "bajar", "Next": "bajar", "KP_Page_Down": "bajar",
    "KP_Next": "bajar",
    "Escape": "cerrar", "Return": "cerrar", "KP_Enter": "cerrar",
    "space": "alternar", "s": "saltar", "S": "saltar",
}


def tecla_dial(nombre: str | None) -> str | None:
    return _TECLAS.get(nombre) if nombre else None


def puede_saltar(estado: dict | None) -> bool:
    """Saltar el tema que suena: solo con la radio prendida y una emisora (la tecla s del dial)."""
    return bool(estado and estado.get("encendida") and estado.get("estacion"))


def es_enter(nombre: str | None) -> bool:
    """Enter cierra el dial, salvo sobre una emisora que no se puede tocar: ahí muestra el aviso (Escape cierra siempre)."""
    return nombre in ("Return", "KP_Enter")


def muteada(estado: dict | None) -> bool:
    """¿No se oye la radio en esta PC? Apagada, o con el bus de audio y el monitor local silenciado."""
    return not estado or not estado.get("encendida") or estado.get("monitor_local") is False


class Cola:
    """Pedidos a la radio de a uno: si llega otro mientras uno está en curso, al terminar se manda solo el último (cinco
    ▶ seguidos no encolan cinco cambios). `listo()` se llama cuando vuelve la respuesta."""

    def __init__(self, enviar: Callable[[object], None]):
        self._enviar = enviar
        self._en_curso = False
        self._pendiente = None
        self._hay_pendiente = False

    def pedir(self, destino) -> None:
        if self._en_curso:
            self._pendiente = destino
            self._hay_pendiente = True
            return
        self._en_curso = True
        self._enviar(destino)

    def listo(self) -> None:
        self._en_curso = False
        if not self._hay_pendiente:
            return
        self._hay_pendiente = False
        self.pedir(self._pendiente)


def barra_volumen(v: int) -> str:
    if v == 0:
        return "Apagada"
    llenas = round(v / 5)           # un cuadrado por cada 5 %
    return "▮" * llenas + "▱" * (20 - llenas) + f" {v}"


def volumen_tras_respuesta(local: int, del_servidor: int, era_sintonizar: bool) -> int:
    """Lo local manda (las teclas van adelante de las respuestas), salvo que sintonizar haya prendido la radio que estaba
    en 0 (la API la sube a 50)."""
    return del_servidor if era_sintonizar and local == 0 else local


def es_la_que_suena(estado: dict | None, propio: str, usuario: str, emisora: str | None) -> bool:
    return (bool(estado) and bool(estado.get("encendida")) and estado.get("estacion") == emisora
            and (estado.get("usuario") or propio) == usuario)


def musica_sonando(estado: dict | None, propio: str, usuario: str, estacion: str | None,
                   pista_antes: str | None) -> bool:
    """La emisora pedida ya suena y con un tema distinto del que había."""
    if not es_la_que_suena(estado, propio, usuario, estacion) or not estado.get("pista"):
        return False
    return pista_antes is None or estado["pista"] != pista_antes


def rotulo_cadena(cadena: dict, i: int) -> str:
    return "Tu cadena" if i == 0 else "Cadena de " + (cadena.get("nombre") or cadena.get("usuario") or "")


def rotulo_oyentes(oyentes: list[dict] | None) -> str:
    """Quién más escucha: "Juan", "Juan, Ana" o "Juan, Ana +1"."""
    nombres = [o.get("nombre") or o.get("usuario") or "" for o in oyentes or []]
    if len(nombres) <= 2:
        return ", ".join(nombres)
    return ", ".join(nombres[:2]) + f" +{len(nombres) - 2}"


def cadenas_o_de_estado(respuesta: dict | None, estado: dict | None) -> list[dict]:
    """Las cadenas de `/api/cadenas` (su cuerpo, o None si falló) o, si no hay, una sola (la propia, sin cuenta) armada
    con el estado."""
    if respuesta and isinstance(respuesta.get("cadenas"), list) and respuesta["cadenas"]:
        return respuesta["cadenas"]
    nombres = estado.get("estaciones") if estado and isinstance(estado.get("estaciones"), list) else []
    return [{"usuario": "", "nombre": "", "emisoras": [{"nombre": n, "icono": None, "oyentes": []} for n in nombres]}]


def cadenas_del_dial(cadenas: list[dict]) -> list[dict]:
    """La propia siempre y, de las demás, solo las que tienen emisoras."""
    return [c for i, c in enumerate(cadenas) if i == 0 or c.get("emisoras")]


def paso_ciclico(n: int, i: int, paso: int) -> int:
    return (i + paso) % n


def emisora_al_entrar(cadena: dict, recordada: str | None) -> str | None:
    """La recordada; si no, la primera con oyentes; si no, la primera. De las dos últimas, las que se pueden tocar antes
    que las que no (si no hay ninguna, la primera igual)."""
    emisoras = cadena.get("emisoras") or []
    if recordada is not None and recordada in [e["nombre"] for e in emisoras]:
        return recordada
    candidatas = [e for e in emisoras if disponible(e)] or emisoras
    con_oyentes = next((e["nombre"] for e in candidatas if e.get("oyentes")), None)
    if con_oyentes is not None:
        return con_oyentes
    return candidatas[0]["nombre"] if candidatas else None


def dial_inicial(cadenas: list[dict], estado: dict | None) -> tuple[int, str | None]:
    """(cadena, emisora): la cadena de lo que suena (o la propia) y la emisora sintonizada en ella."""
    usuario = (estado or {}).get("usuario") or cadenas[0].get("usuario")
    encontrada = next((i for i, c in enumerate(cadenas) if c.get("usuario") == usuario), -1)
    i = max(encontrada, 0)
    # lo que suena solo cuenta si se encontró su cadena: si no, un nombre igual en la propia sería otra emisora
    suena = (estado or {}).get("estacion") if encontrada >= 0 else None
    if suena and any(e["nombre"] == suena for e in cadenas[i].get("emisoras") or []):
        return i, suena
    return i, emisora_al_entrar(cadenas[i], None)


def pedido_sintonizar(usuario: str | None, estacion: str) -> tuple[str, dict]:
    """La propia (sin usuario) va por /sintonizar, que entiende cualquier servicio local; la de otra cadena, por
    /api/sintonizar."""
    if not usuario:
        return "/sintonizar", {"estacion": estacion}
    return "/api/sintonizar", {"usuario": usuario, "estacion": estacion}


def fuente_logo(cadenas: list[dict], i: int, emisora: dict, iconos_estado: dict) -> tuple[str, str] | None:
    """De dónde sale el logo: los propios, del archivo que dice el estado (si no, de la API); los de las demás cadenas,
    de `/api/icono/…` (la radio los baja del sitio y los guarda). None: el genérico."""
    if i == 0 and (iconos_estado or {}).get(emisora["nombre"]):
        return "archivo", iconos_estado[emisora["nombre"]]
    if emisora.get("icono"):
        return "url", emisora["icono"]
    return None


# --- el controlador: la clase Dial de applet.js ---

Responder = Callable[[int, "dict | None"], None]


class Dial:
    """El dial, sin dibujo: qué cadena y qué emisora se ven, qué textos van abajo y cuándo se cierra; habla con la radio
    igual que el dial de Cinnamon.

    - `pedir(metodo, ruta, cuerpo, al_responder)`: un pedido a la API local; `al_responder(codigo, datos)` (código 0: no
      respondió) se llama en el mismo hilo que el dial.
    - `programar(ms, funcion) -> marca` y `cancelar(marca)`: los temporizadores.
    - `al_cambiar(evento, datos)`: avisa a la vista. `"fila"` ({"animado"}): la tira actual cambió de lugar; `"cadena"`
      ({"vieja", "nueva", "paso"}): se cambió de cadena (la tira se desliza); `"textos"`; `"logos"`: llegaron las
      cadenas; `"cerrar"`."""

    def __init__(self, pedir: Callable[[str, str, "dict | None", Responder], None],
                 programar: Callable[[int, Callable[[], None]], object], cancelar: Callable[[object], None],
                 al_cambiar: Callable[[str, dict], None] = lambda evento, datos: None):
        self._pedir = pedir
        self._programar = programar
        self._cancelar = cancelar
        self._al_cambiar = al_cambiar
        self.cerrado = False
        self.estado: dict | None = None
        self.cadenas: list[dict] = []
        self.i = 0                          # la cadena que se ve
        self.actual: str | None = None      # la emisora centrada, de esa cadena
        self.aviso: str | None = None       # lo que va en lugar del nombre ("…", un error)
        self.volumen = 0
        self._muteada = False               # la radio está prendida pero no se oye en esta PC
        self._numero_pedido = 0             # número del último pedido de sintonía (para ignorar el error de uno viejo)
        self._numero_respondido = 0
        self._pedida: tuple | None = None   # (usuario, emisora): lo último que se sintonizó (o con lo que se abrió)
        self._recordadas: dict = {}         # usuario → la emisora elegida en esa cadena durante esta apertura
        self._alternando = False
        self._saltando = False              # hay un pedido de saltar el tema en curso
        self._vencimiento = None
        self._sintonizando = False          # se pidió una emisora y todavía no suena
        self._tema_antes: str | None = None
        self._vigilia = 0
        self._vigilia_timer = None
        self._aviso_timer = None
        self._cola_emisora = Cola(self._enviar_emisora)
        self._cola_volumen = Cola(self._enviar_volumen)

    # --- lo que lee la vista ---

    def textos(self) -> tuple[str | None, str, str]:
        """(la cadena, o None si hay una sola; la emisora o el aviso; la barra de volumen o "Muteada")."""
        if self.aviso is not None:
            return None, self.aviso, " "
        cadena = rotulo_cadena(self.cadenas[self.i], self.i) if len(self.cadenas) > 1 else None
        return cadena, self._nombre_actual(), ayuda_del_dial(self.actual_disponible(), self._muteada, self.volumen)

    def actual_disponible(self) -> bool:
        """¿Se puede sintonizar la emisora centrada? (las de Spotify sin Premium se ven pero no se tocan)."""
        return bool(self.cadenas) and emisora_disponible(self.cadenas[self.i], self.actual)

    def _nombre_actual(self) -> str:
        """La emisora centrada; si es la que suena y está fuera del aire, lo dice al lado."""
        if not self.actual:
            return ""
        if (self.estado and self.estado.get("fuera_del_aire") and self.cadenas
                and es_la_que_suena(self.estado, self.cadenas[0].get("usuario"), self.cadenas[self.i].get("usuario"),
                                    self.actual)):
            return f"{self.actual} · {FUERA_DEL_AIRE}"
        return self.actual

    def fila(self, i: int | None = None) -> list[tuple[str, int]]:
        """Los logos que se ven de la cadena `i` (la actual si no se dice), con su desplazamiento."""
        i = self.i if i is None else i
        if not self.cadenas:
            return []
        cadena = self.cadenas[i]
        emisora = self.actual if i == self.i else self._recordadas.get(cadena.get("usuario"))
        return fila_dial([e["nombre"] for e in cadena.get("emisoras") or []], emisora)

    # --- abrir ---

    def abrir(self) -> None:
        self._mostrar_aviso("…")
        self._reiniciar_cierre()            # antes de pedir nada: pase lo que pase, se cierra solo

        def con_estado(codigo: int, datos: dict | None) -> None:
            if self.cerrado:
                return
            if codigo != 200 or not isinstance(datos, dict):
                return self._avisar_y_cerrar("cassette-fm no responde")
            if datos.get("encendida") and datos.get("monitor_local") is not False:
                return self._empezar(datos)
            # abrir el dial prende la radio (con el volumen en 0, la API la sube a 50)
            self._pedir("POST", "/encender", None, encendida)

        def encendida(codigo: int, datos: dict | None) -> None:
            if self.cerrado:
                return
            if codigo != 200 or not isinstance(datos, dict):
                return self._avisar_y_cerrar((datos or {}).get("error") or "cassette-fm no responde")
            self._empezar(datos, self._esperar_la_musica)

        self._pedir("GET", "/estado", None, con_estado)

    def _esperar_la_musica(self) -> None:
        """Se prendió la radio: el cierre cuenta desde que suena la música."""
        self._tema_antes = None
        self._sintonizando = True
        self._reiniciar_cierre()
        self._vigilia += 1
        self._vigilar_musica(self._vigilia)

    def _empezar(self, estado: dict, despues: Callable[[], None] | None = None) -> None:
        def con_cadenas(codigo: int, datos: dict | None) -> None:
            if self.cerrado:
                return
            self.cadenas = cadenas_del_dial(cadenas_o_de_estado(datos if codigo == 200 else None, estado))
            self.i, self.actual = dial_inicial(self.cadenas, estado)
            self.estado = estado
            self.aviso = None
            usuario = self.cadenas[self.i].get("usuario")
            self._pedida = (usuario, self.actual)
            self._recordadas[usuario] = self.actual
            self.volumen = estado.get("volumen") or 0
            self._muteada = muteada(estado)
            self._al_cambiar("logos", {})
            self._al_cambiar("fila", {"animado": False})
            self._al_cambiar("textos", {})
            self._reiniciar_cierre()
            if despues:
                despues()

        self._pedir("GET", "/api/cadenas", None, con_cadenas)

    # --- las teclas y los clics ---

    def tecla(self, nombre: str | None) -> None:
        accion = tecla_dial(nombre)
        if accion == "cerrar" and es_enter(nombre) and self.estado and not self.actual_disponible():
            self._reiniciar_cierre()
            self._aviso_pasajero(SOLO_PREMIUM)      # Enter sobre una que no se puede tocar: el aviso, y no cierra
        elif accion == "cerrar":
            self.cerrar()
        elif accion in ("anterior", "siguiente"):
            self.mover(-1 if accion == "anterior" else 1)
        elif accion in ("cadenaAnterior", "cadenaSiguiente"):
            self.cambiar_cadena(-1 if accion == "cadenaAnterior" else 1)
        elif accion in ("subir", "bajar"):
            self.cambiar_volumen(PASO_VOLUMEN if accion == "subir" else -PASO_VOLUMEN)
        elif accion == "alternar":
            self.alternar()
        elif accion == "saltar":
            self.saltar()

    def clic_en_logo(self, i: int, nombre: str) -> None:
        if i == self.i:
            self.elegir(nombre)

    def mover(self, paso: int) -> None:
        if not self.estado:
            return
        nombres = [e["nombre"] for e in self.cadenas[self.i].get("emisoras") or []]
        if not nombres:
            return
        i = nombres.index(self.actual) if self.actual in nombres else 0
        self.elegir(nombres[paso_ciclico(len(nombres), i, paso)])

    def cambiar_cadena(self, paso: int) -> None:
        """▲ ▼: la tira de la cadena siguiente (o anterior) entra deslizándose; las cadenas dan toda la vuelta."""
        if not self.estado or len(self.cadenas) < 2:
            return
        self._reiniciar_cierre()
        vieja = self.i
        self._recordadas[self.cadenas[vieja].get("usuario")] = self.actual
        nueva = paso_ciclico(len(self.cadenas), vieja, paso)
        emisora = emisora_al_entrar(self.cadenas[nueva], self._recordadas.get(self.cadenas[nueva].get("usuario")))
        self.i = nueva
        self.actual = emisora
        self._al_cambiar("cadena", {"vieja": vieja, "nueva": nueva, "paso": paso})
        self._al_cambiar("fila", {"animado": False})
        self.elegir(emisora)

    def elegir(self, nombre: str | None) -> None:
        """La tira se mueve en el acto; a la radio le llega de a un pedido (con la radio apagada, sintonizar la prende)."""
        if not self.estado:
            return
        self._reiniciar_cierre()
        usuario = self.cadenas[self.i].get("usuario")
        propio = self.cadenas[0].get("usuario")
        ya_pedida = self._pedida == (usuario, nombre)
        self.actual = nombre
        if nombre is not None:
            self._recordadas[usuario] = nombre
        if nombre is not None and not emisora_disponible(self.cadenas[self.i], nombre):
            # se ve (con SOLO_PREMIUM abajo) pero no se sintoniza: la radio sigue con lo que sonaba
            self._al_cambiar("fila", {"animado": True})
            self._al_cambiar("textos", {})
            return
        if nombre is None or (ya_pedida and es_la_que_suena(self.estado, propio, usuario, nombre)):
            self._al_cambiar("fila", {"animado": True})     # ya suena (o la cadena no tiene emisoras): solo se centra
            self._al_cambiar("textos", {})
            return
        self._pedida = (usuario, nombre)
        self._tema_antes = self.estado.get("pista")
        self._sintonizando = True       # el cierre cuenta desde que suena la música, no desde que se pide
        self._reiniciar_cierre()
        self._al_cambiar("fila", {"animado": True})
        self._al_cambiar("textos", {})
        self._numero_pedido += 1
        self._cola_emisora.pedir({"usuario": usuario, "estacion": nombre, "numero": self._numero_pedido})

    def alternar(self) -> None:
        """Espacio: mutea o desmutea. Un pedido a la vez: alternar no es idempotente y dos seguidos se anularían."""
        if not self.estado:
            return
        self._reiniciar_cierre()
        if self._alternando:
            return
        self._alternando = True

        def respuesta(codigo: int, datos: dict | None) -> None:
            self._alternando = False
            if self.cerrado:
                return
            if codigo != 200 or not isinstance(datos, dict):
                return self._avisar_y_cerrar("cassette-fm no responde")
            self._aplicar_estado(datos)
            self._al_cambiar("textos", {})

        self._pedir("POST", "/alternar", None, respuesta)

    def saltar(self) -> None:
        """Tecla s: corta el tema que suena y pasa al que sigue; el dial no se cierra. Un pedido a la vez (no es
        idempotente)."""
        if not self.estado:
            return
        self._reiniciar_cierre()
        if self._saltando:
            return
        if not puede_saltar(self.estado):
            return self._aviso_pasajero("No hay nada sonando")
        self._saltando = True

        def respuesta(codigo: int, datos: dict | None) -> None:
            self._saltando = False
            if self.cerrado:
                return
            if codigo != 200 or not isinstance(datos, dict):
                error = datos.get("error") if isinstance(datos, dict) else None
                return self._avisar_y_cerrar(error or "cassette-fm no responde")
            self._aplicar_estado(datos)
            self._al_cambiar("textos", {})

        self._pedir("POST", "/saltar", None, respuesta)

    def cambiar_volumen(self, delta: int) -> None:
        if not self.estado:
            return
        self._reiniciar_cierre()
        if delta > 0:
            self._muteada = False       # subir el volumen la desmutea (la API la prende)
        nuevo = max(0, min(100, self.volumen + delta))
        if nuevo == self.volumen:
            return
        self.volumen = nuevo            # en 0 la API silencia el monitor; subir desde 0 lo prende
        self._al_cambiar("textos", {})
        self._cola_volumen.pedir(nuevo)

    def cerrar(self) -> None:
        if self.cerrado:
            return
        self.cerrado = True
        for marca in (self._vencimiento, self._vigilia_timer, self._aviso_timer):
            if marca is not None:
                self._cancelar(marca)
        self._vencimiento = self._vigilia_timer = self._aviso_timer = None
        self._al_cambiar("cerrar", {})

    # --- los pedidos ---

    def _enviar_emisora(self, destino: dict) -> None:
        propio = self.cadenas[0].get("usuario")
        ruta, cuerpo = pedido_sintonizar(None if destino["usuario"] == propio else destino["usuario"],
                                         destino["estacion"])

        def respuesta(codigo: int, datos: dict | None) -> None:
            self._numero_respondido = destino["numero"]
            self._al_responder(codigo, datos, self._cola_emisora, True)

        self._pedir("POST", ruta, cuerpo, respuesta)

    def _enviar_volumen(self, valor: int) -> None:
        self._pedir("POST", "/volumen", {"valor": valor},
                    lambda codigo, datos: self._al_responder(codigo, datos, self._cola_volumen, False))

    def _al_responder(self, codigo: int, datos: dict | None, cola: Cola, era_sintonizar: bool) -> None:
        cola.listo()
        if self.cerrado:
            return
        if codigo != 200 or not isinstance(datos, dict):
            if era_sintonizar:
                self._avisar_falla(datos)
            return
        self._aplicar_estado(datos)
        self.volumen = volumen_tras_respuesta(self.volumen, datos.get("volumen", self.volumen), era_sintonizar)
        self._al_cambiar("textos", {})
        if era_sintonizar:
            # una ajena lenta puede haber gastado el cierre desde la elección: vuelve a contar desde que respondió
            self._reiniciar_cierre()
            self._vigilia += 1
            self._vigilar_musica(self._vigilia)

    def _aplicar_estado(self, datos: dict) -> None:
        self.estado = {**(self.estado or {}), **datos, "iconos": (self.estado or {}).get("iconos")}
        self._muteada = muteada(datos)

    # --- avisos, vigilia y cierre ---

    def _mostrar_aviso(self, texto: str) -> None:
        self.aviso = texto
        self._al_cambiar("textos", {})

    def _avisar_y_cerrar(self, texto: str) -> None:
        self._mostrar_aviso(texto)
        self._reiniciar_cierre(AVISO_MS)

    def _avisar_falla(self, datos: dict | None) -> None:
        """No se pudo sintonizar: se dice por qué, sin cerrar el dial, y deja de esperar la música."""
        if self._numero_respondido != self._numero_pedido:
            return                      # ya se pidió otra: el error del viejo no cuenta
        self._sintonizando = False
        self._vigilia += 1
        self._aviso_pasajero((datos or {}).get("error") or "no pude sintonizarla")

    def _aviso_pasajero(self, texto: str) -> None:
        """Dice algo en lugar del nombre durante AVISO_MS, sin cerrar el dial."""
        self._mostrar_aviso(texto)
        if self._aviso_timer is not None:
            self._cancelar(self._aviso_timer)

        def fin_del_aviso() -> None:
            self._aviso_timer = None
            if not self.cerrado:
                self.aviso = None
                self._al_cambiar("textos", {})

        self._aviso_timer = self._programar(AVISO_MS, fin_del_aviso)
        self._reiniciar_cierre()

    def _reiniciar_cierre(self, ms: int | None = None) -> None:
        # sintonizando, el cierre espera a que suene la música (ver _vigilar_musica); si no, CIERRE_MS sin tocar nada
        if ms is None:
            ms = ESPERA_MAX_MS if self._sintonizando else CIERRE_MS
        if self._vencimiento is not None:
            self._cancelar(self._vencimiento)
        self._vencimiento = self._programar(ms, self.cerrar)

    def _vigilar_musica(self, vigilia: int) -> None:
        """Mira cada tanto si ya suena la música de la emisora elegida; entonces empieza la cuenta del cierre."""
        if self._vigilia_timer is not None:
            self._cancelar(self._vigilia_timer)
        self._vigilia_timer = None
        if self.cerrado or vigilia != self._vigilia:
            return
        propio = self.cadenas[0].get("usuario")
        # la última que se pidió: la centrada puede ser una que no se puede tocar (no se pidió)
        usuario, actual = self._pedida

        def respuesta(codigo: int, datos: dict | None) -> None:
            if self.cerrado or vigilia != self._vigilia:
                return
            if codigo == 200 and musica_sonando(datos, propio, usuario, actual, self._tema_antes):
                self._sintonizando = False
                self._reiniciar_cierre()
                return

            def otra_vez() -> None:
                self._vigilia_timer = None
                self._vigilar_musica(vigilia)

            self._vigilia_timer = self._programar(VIGILIA_MS, otra_vez)

        self._pedir("GET", "/estado", None, respuesta)
