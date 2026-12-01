"""El dial de logos fuera de Cinnamon: la lógica, sin GTK. Son las funciones de `applet/cassette-fm@cassette-fm/logic.js`
y la clase `Dial` de `applet.js` pasadas a Python, con los mismos valores, para que el dial de `dial_gtk.py` se comporte
igual que el de Cinnamon.

Lo importan el `.venv` (las pruebas) y el Python del sistema (el dial de GTK), que puede ser más viejo: solo la
biblioteca estándar y nada posterior a Python 3.10."""
from __future__ import annotations

from typing import Callable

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
    "space": "alternar",
}


def tecla_dial(nombre: str | None) -> str | None:
    return _TECLAS.get(nombre) if nombre else None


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
    """La recordada; si no, la primera con oyentes; si no, la primera."""
    nombres = [e["nombre"] for e in cadena.get("emisoras") or []]
    if recordada is not None and recordada in nombres:
        return recordada
    con_oyentes = next((e["nombre"] for e in cadena.get("emisoras") or [] if e.get("oyentes")), None)
    if con_oyentes is not None:
        return con_oyentes
    return nombres[0] if nombres else None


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
