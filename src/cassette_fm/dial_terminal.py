"""`cassette dial` (o `cassette sintonizar`): el dial en la terminal. La misma lista que `cassette cadenas` (cada cadena con sus emisoras, `▶` en
la que suena y quién más la escucha), con un cursor: ↑ ↓ emisora, ← → cadena, Enter sintoniza (y prende la radio para oírla acá), + − volumen, Espacio
escuchar/parar, s salta el tema, q sale. La lógica (filas, cursor, pedidos) es pura; la pantalla es `curses`, de la biblioteca estándar."""
import curses
import locale
import time
from dataclasses import dataclass
from typing import Callable

from cassette_fm.dial_logos import FUERA_DEL_AIRE, SOLO_PREMIUM, disponible

REFRESCO_SEGUNDOS = 5.0
PASO_VOLUMEN = 5
SOLO_CON_PREMIUM = "(solo con Spotify Premium)"       # al lado del nombre de las que esta PC no puede tocar
AYUDA = "↑↓ emisora · ←→ cadena · Enter sintoniza · +− volumen · Espacio escuchar/parar · s saltar tema · q salir"


@dataclass(frozen=True)
class Fila:
    texto: str                  # el título de la cadena, o el nombre de la emisora
    cadena: int                 # el índice de la cadena (0 = la propia)
    usuario: str                # el de la cadena
    emisora: str | None = None  # None: es el título de una cadena
    suena: bool = False
    oyentes: str = ""
    fuera_del_aire: bool = False    # suena, pero es de otra cadena y no tiene audio
    disponible: bool = True         # False: es de Spotify y esta PC no la puede tocar (sin Premium)


def armar_filas(cadenas: list[dict], estado: dict) -> list[Fila]:
    """Un título por cadena y una fila por emisora, como `cassette cadenas`. La que suena: la propia con `usuario`
    null en el estado; una ajena, con el usuario de su cadena."""
    sonando = (estado.get("usuario"), estado.get("estacion")) if estado.get("encendida") else None
    filas = []
    for i, cadena in enumerate(cadenas):
        nombre = cadena.get("nombre") or cadena.get("usuario") or ""
        usuario = cadena.get("usuario") or ""
        titulo = f"{nombre} (@{usuario})" if usuario and usuario != nombre else (nombre or "esta PC")
        filas.append(Fila(titulo, i, usuario))
        for e in cadena.get("emisoras") or []:
            suena = sonando is not None and e.get("nombre") == sonando[1] and (
                sonando[0] is None if i == 0 else sonando[0] == usuario)
            oyentes = ", ".join(o.get("nombre") or o.get("usuario") or "" for o in e.get("oyentes") or [])
            filas.append(Fila(e["nombre"], i, usuario, e["nombre"], suena, oyentes,
                              suena and bool(estado.get("fuera_del_aire")), disponible(e)))
    return filas


def texto_de_fila(f: Fila) -> str:
    """Lo que se dibuja de una emisora: la marca de la que suena, el nombre, quién más la escucha y, si no tiene audio,
    que está fuera del aire o que hace falta Spotify Premium."""
    marca = "▶" if f.suena else " "
    oyentes = f"  🎧 {f.oyentes}" if f.oyentes else ""
    fuera = f"  · {FUERA_DEL_AIRE}" if f.fuera_del_aire else ""
    premium = f"  {SOLO_CON_PREMIUM}" if not f.disponible else ""
    return f"   {marca} {f.texto}{oyentes}{fuera}{premium}"


def _emisoras(filas: list[Fila]) -> list[int]:
    return [i for i, f in enumerate(filas) if f.emisora is not None]


def inicial(filas: list[Fila]) -> int:
    """La fila de lo que suena; si no suena nada, la primera emisora que se pueda tocar (o la primera, o 0 si no hay
    ninguna)."""
    emisoras = _emisoras(filas)
    tocables = [i for i in emisoras if filas[i].disponible]
    return next((i for i in emisoras if filas[i].suena), (tocables or emisoras or [0])[0])


def mover(filas: list[Fila], i: int, paso: int) -> int:
    """La emisora anterior o siguiente, salteando los títulos; da la vuelta."""
    emisoras = _emisoras(filas)
    if not emisoras:
        return i
    if i not in emisoras:
        return emisoras[0]
    return emisoras[(emisoras.index(i) + paso) % len(emisoras)]


def saltar_cadena(filas: list[Fila], i: int, paso: int) -> int:
    """La primera emisora de la cadena anterior o siguiente que tenga emisoras; da la vuelta."""
    emisoras = _emisoras(filas)
    if not emisoras:
        return i
    con_emisoras = sorted({filas[j].cadena for j in emisoras})
    actual = filas[i].cadena if i < len(filas) else con_emisoras[0]
    k = con_emisoras.index(actual) if actual in con_emisoras else 0
    destino = con_emisoras[(k + paso) % len(con_emisoras)]
    return next(j for j in emisoras if filas[j].cadena == destino)


def pedido_sintonizar(fila: Fila) -> tuple[str, dict, float]:
    """`(ruta, cuerpo, timeout)`: una propia va directo a la radio; una ajena pasa por el sitio (el servicio espera
    hasta 10 s su respuesta: el cliente espera más)."""
    if fila.cadena == 0:
        return "/sintonizar", {"estacion": fila.emisora}, 10
    return "/api/sintonizar", {"usuario": fila.usuario, "estacion": fila.emisora}, 20


def hay_que_prender(estado: dict) -> bool:
    """Si después de elegir la radio no se oye en esta PC: apagada, o sonando solo para otros (monitor local apagado).
    Sin bus de audio no hay `monitor_local`: si suena, se oye."""
    return not estado.get("encendida") or estado.get("monitor_local") is False


def elegir(fila: Fila, estado: dict, llamar: Callable) -> dict:
    """Enter: sintoniza la emisora marcada (salvo que ya sea la que suena) y, si así no se oye en esta PC, la prende
    para escuchar acá (`/encender` no vuelve a sintonizar si la radio ya suena). Devuelve el estado final. Una que no se
    puede tocar (Spotify sin Premium) no pide nada."""
    if not fila.disponible:
        return estado
    if not (fila.suena and estado.get("encendida")):
        ruta, cuerpo, espera = pedido_sintonizar(fila)
        estado = llamar("POST", ruta, cuerpo, timeout=espera)
    if hay_que_prender(estado):
        estado = llamar("POST", "/encender")
    return estado


_TECLAS = {curses.KEY_UP: "arriba", curses.KEY_DOWN: "abajo", curses.KEY_LEFT: "cadena_anterior",
           curses.KEY_RIGHT: "cadena_siguiente", curses.KEY_ENTER: "sintonizar", 10: "sintonizar",
           13: "sintonizar", ord("+"): "subir", ord("-"): "bajar", ord(" "): "alternar", ord("q"): "salir",
           ord("s"): "saltar_tema",
           27: "salir", ord("k"): "arriba", ord("j"): "abajo"}


def tecla(codigo: int) -> str | None:
    return _TECLAS.get(codigo)


# --- la pantalla ---

def _poner(ventana, y: int, texto: str, atributo: int = 0) -> None:
    alto, ancho = ventana.getmaxyx()
    if 0 <= y < alto:
        try:
            ventana.addnstr(y, 0, texto.ljust(ancho), ancho - 1, atributo)
        except curses.error:
            pass


def _dibujar(ventana, filas: list[Fila], cursor: int, desde: int, abajo: str) -> int:
    """Dibuja la lista desde la fila `desde` (corrida para que el cursor se vea) y devuelve el `desde` usado."""
    ventana.erase()
    alto, _ = ventana.getmaxyx()
    visibles = max(1, alto - 3)
    if cursor < desde:
        desde = cursor
    elif cursor >= desde + visibles:
        desde = cursor - visibles + 1
    for y, f in enumerate(filas[desde:desde + visibles]):
        i = desde + y
        if f.emisora is None:
            _poner(ventana, y, f" {f.texto}", curses.A_BOLD)
            continue
        atributo = (curses.A_REVERSE if i == cursor else 0) | (0 if f.disponible else curses.A_DIM)
        _poner(ventana, y, texto_de_fila(f), atributo)
    _poner(ventana, alto - 2, f" {abajo}")
    _poner(ventana, alto - 1, f" {AYUDA}", curses.A_DIM)
    ventana.refresh()
    return desde


def correr(llamar: Callable, linea_estado: Callable[[dict], str], error: type[Exception],
           cerrar_al_elegir: bool = False) -> int:
    """El bucle de `cassette dial`. `llamar(metodo, ruta, cuerpo=None, timeout=10)` habla con la API local; `error` es
    la excepción que lanza (su mensaje se muestra abajo). Con `cerrar_al_elegir` (el dial de `--ventana`), Enter
    sintoniza y cierra, como el dial de Cinnamon; si falla, queda abierto mostrando el error."""
    locale.setlocale(locale.LC_ALL, "")

    def leer() -> tuple[list[Fila], dict]:
        estado = llamar("GET", "/estado")
        return armar_filas(llamar("GET", "/api/cadenas").get("cadenas") or [], estado), estado

    def bucle(ventana) -> int:
        curses.curs_set(0)
        ventana.keypad(True)
        ventana.timeout(250)
        filas, estado = leer()
        cursor, desde = inicial(filas), 0
        abajo, ultimo = linea_estado(estado), time.monotonic()
        while True:
            desde = _dibujar(ventana, filas, cursor, desde, abajo)
            accion = tecla(ventana.getch())
            try:
                if accion == "salir":
                    return 0
                if accion in ("arriba", "abajo"):
                    cursor = mover(filas, cursor, -1 if accion == "arriba" else 1)
                elif accion in ("cadena_anterior", "cadena_siguiente"):
                    cursor = saltar_cadena(filas, cursor, -1 if accion == "cadena_anterior" else 1)
                elif accion == "sintonizar" and cursor < len(filas) and filas[cursor].emisora is not None \
                        and not filas[cursor].disponible:
                    abajo = SOLO_PREMIUM                # no se sintoniza ni se cierra: se avisa en la línea de estado
                elif accion == "sintonizar" and cursor < len(filas) and filas[cursor].emisora is not None:
                    _dibujar(ventana, filas, cursor, desde, f"sintonizando {filas[cursor].emisora}…")
                    estado = elegir(filas[cursor], estado, llamar)
                    if cerrar_al_elegir:
                        return 0
                    abajo = linea_estado(estado)
                    ultimo = 0.0                        # que la lista muestre enseguida la ▶ nueva
                elif accion in ("subir", "bajar"):
                    delta = PASO_VOLUMEN if accion == "subir" else -PASO_VOLUMEN
                    abajo = linea_estado(llamar("POST", "/volumen", {"delta": delta}))
                elif accion == "alternar":
                    abajo = linea_estado(llamar("POST", "/alternar"))
                elif accion == "saltar_tema":
                    abajo = linea_estado(llamar("POST", "/saltar"))
                if time.monotonic() - ultimo >= REFRESCO_SEGUNDOS:
                    marcada = (filas[cursor].usuario, filas[cursor].emisora) if cursor < len(filas) else None
                    filas, estado = leer()
                    cursor = next((i for i, f in enumerate(filas) if (f.usuario, f.emisora) == marcada),
                                  min(cursor, max(len(filas) - 1, 0)))
                    if accion != "sintonizar":
                        abajo = linea_estado(estado)
                    ultimo = time.monotonic()
            except error as e:
                abajo = f"⚠ {e}"
                ultimo = time.monotonic()

    try:
        return curses.wrapper(bucle)
    except KeyboardInterrupt:
        return 0
