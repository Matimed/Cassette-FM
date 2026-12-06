#!/usr/bin/env python3
"""El dial de logos fuera de Cinnamon, en GTK3: la misma tira estilo GTA 4 del applet (applet.js, clase `Dial`), dibujada
con cairo. Lo lanza `cassette dial --ventana` con el **Python del sistema** (PyGObject no va en el .venv):

    python3 dial_gtk.py [--puerto N] [--en-ventana]       el dial, contra la API local
    python3 dial_gtk.py --captura ARCHIVO.png [--logos DIR]  dibuja una tira de muestra en un PNG, sin ventanas

Con gtk-layer-shell (Hyprland, Sway, KDE…) va por encima de todo, en toda la pantalla y con el teclado tomado, como el
fondo transparente del applet; sin él (GNOME, X11) es una ventana sin bordes, transparente y siempre encima, que se
cierra al perder el foco. Sale con 3 si este Python no tiene GTK3 + cairo (`cassette` abre entonces el de la terminal).

La lógica (qué se ve, qué se pide, cuándo se cierra) está en `dial_logos`; acá, el dibujo, las animaciones, los pedidos
HTTP (en hilos: GTK nunca espera a la radio ni al sitio) y los logos. Compatible con Python 3.10."""
from __future__ import annotations

import argparse
import json
import math
import os
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from cassette_fm import dial_logos as L          # noqa: E402
from cassette_fm import ventana_dial             # noqa: E402

GENERICO = Path(__file__).resolve().parents[2] / "applet" / "cassette-fm@cassette-fm" / "generico.png"
SIN_GTK = 3
ESPACIO_TEXTOS = 10             # entre la fila y el recuadro (el spacing de la tira del applet)
ALTO_VENTANA = 330              # sin layer-shell: la fila, el recuadro y un poco de aire
FUENTE_POR_DEFECTO = "Sans 10"

# Los módulos de gi, que se cargan al arrancar (así este archivo se importa aunque no haya GTK).
gi = Gtk = Gdk = GdkPixbuf = GLib = Pango = PangoCairo = GtkLayerShell = cairo = None


def _cargar(con_gtk: bool) -> None:
    """Carga PyGObject. Sin GTK (--captura) alcanza con cairo, Pango, Gdk (sin pantalla) y GdkPixbuf. ImportError o
    ValueError si falta algo."""
    global gi, Gtk, Gdk, GdkPixbuf, GLib, Pango, PangoCairo, GtkLayerShell, cairo
    if os.environ.get("CASSETTE_DIAL_SIN_GTK"):         # para las pruebas: como si no hubiera GTK
        raise ImportError("CASSETTE_DIAL_SIN_GTK")
    import gi as _gi
    gi = _gi
    gi.require_foreign("cairo")
    for nombre, version in (("Gdk", "3.0"), ("GdkPixbuf", "2.0"), ("Pango", "1.0"), ("PangoCairo", "1.0")):
        gi.require_version(nombre, version)
    import cairo as _cairo
    from gi.repository import Gdk as _gdk, GdkPixbuf as _pix, GLib as _glib, Pango as _pango, PangoCairo as _pc
    cairo, Gdk, GdkPixbuf, GLib, Pango, PangoCairo = _cairo, _gdk, _pix, _glib, _pango, _pc
    if not con_gtk:
        return
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk as _gtk
    Gtk = _gtk
    try:
        gi.require_version("GtkLayerShell", "0.1")
        from gi.repository import GtkLayerShell as _ls
        GtkLayerShell = _ls
    except (ValueError, ImportError):
        GtkLayerShell = None


# --- animaciones ---

class Anim:
    """Un valor que va hacia su destino con ease-out-quad (como `ease()` de Clutter)."""

    def __init__(self, valor: float):
        self.desde = self.hasta = valor
        self.t0 = 0.0
        self.ms = 0

    def ir(self, destino: float, ms: int, ahora: float) -> None:
        self.desde = self.valor(ahora)
        self.hasta = destino
        self.t0 = ahora
        self.ms = ms

    def poner(self, valor: float) -> None:
        self.desde = self.hasta = valor
        self.ms = 0

    def valor(self, ahora: float) -> float:
        if self.ms <= 0:
            return self.hasta
        t = (ahora - self.t0) * 1000 / self.ms
        return self.hasta if t >= 1 else self.desde + (self.hasta - self.desde) * L.ease_out_quad(t)

    def anda(self, ahora: float) -> bool:
        return self.ms > 0 and (ahora - self.t0) * 1000 < self.ms


class LogoAnim:
    """Un logo de una tira y su renglón de oyentes (x del centro, escala, opacidad, y del renglón)."""

    def __init__(self):
        self.cx = Anim(0)
        self.escala = Anim(1)
        self.opacidad = Anim(0)
        self.rotulo_y = Anim(0)
        self.desplazamiento: int | None = None      # el lugar en la fila (None: no se ve)

    def anims(self):
        return (self.cx, self.escala, self.opacidad, self.rotulo_y)


class Escena:
    """Lo que se dibuja: la posición animada de cada logo de cada tira, la tira que se ve (y la que se va, mientras se
    desliza) y la opacidad de todo (aparece y desaparece con un fundido). La rellena `ubicar`, como `_ubicar` del applet."""

    def __init__(self, dial: L.Dial):
        self.dial = dial
        self.logos: dict[tuple[int, str], LogoAnim] = {}
        self.filas_y: dict[int, Anim] = {}          # i → desplazamiento vertical de esa tira (el rodillo)
        self.visibles: set[int] = set()
        self.opacidad = Anim(0)
        self.saliendo: dict[int, float] = {}       # i → cuándo termina de irse

    def _logo(self, i: int, nombre: str) -> LogoAnim:
        return self.logos.setdefault((i, nombre), LogoAnim())

    def ubicar(self, animado: bool, ahora: float) -> None:
        """Lleva cada logo de la tira actual a su lugar; los que dan la vuelta aparecen sin cruzar la fila."""
        i = self.dial.i
        if not self.dial.cadenas:
            return
        nuevos = dict(self.dial.fila(i))
        mitad = L.ANCHO_FILA / 2
        for e in self.dial.cadenas[i].get("emisoras") or []:
            logo = self._logo(i, e["nombre"])
            antes = logo.desplazamiento
            d = nuevos.get(e["nombre"])
            visible = d is not None
            opacidad = 0.0 if not visible else (1.0 if d == 0 else 210 / 255)
            cx = mitad + L.centro(d if visible else 0)
            escala = 1.0 if d == 0 else L.CHICO / L.GRANDE
            rotulo_y = 0.0 if d == 0 or not visible else (L.GRANDE - L.CHICO) / 2
            salta = antes is None or not visible or abs(antes - d) > 1
            if not animado or salta:
                logo.cx.poner(cx)
                logo.escala.poner(escala)
                logo.rotulo_y.poner(rotulo_y)
                if animado and visible:
                    logo.opacidad.poner(0)
                    logo.opacidad.ir(opacidad, L.ANIMACION_MS, ahora)
                else:
                    logo.opacidad.poner(opacidad)
            else:
                logo.cx.ir(cx, L.ANIMACION_MS, ahora)
                logo.escala.ir(escala, L.ANIMACION_MS, ahora)
                logo.rotulo_y.ir(rotulo_y, L.ANIMACION_MS, ahora)
                logo.opacidad.ir(opacidad, L.ANIMACION_MS, ahora)
            logo.desplazamiento = d
        self.visibles.add(i)
        self.filas_y.setdefault(i, Anim(0))

    def cambiar_cadena(self, vieja: int, nueva: int, paso: int, ahora: float) -> None:
        """La tira nueva entra deslizándose (desde abajo con ▼) y la vieja sale; si una se estaba yendo, vuelve desde
        donde está."""
        y_nueva = self.filas_y.setdefault(nueva, Anim(paso * L.ALTO_FILA))
        if nueva not in self.visibles:
            y_nueva.poner(paso * L.ALTO_FILA)
            self.visibles.add(nueva)
        self.saliendo.pop(nueva, None)
        y_nueva.ir(0, L.RODILLO_MS, ahora)
        self.filas_y.setdefault(vieja, Anim(0)).ir(-paso * L.ALTO_FILA, L.RODILLO_MS, ahora)
        self.saliendo[vieja] = ahora + L.RODILLO_MS / 1000

    def avanzar(self, ahora: float) -> bool:
        """Oculta las tiras que terminaron de irse; True si algo sigue moviéndose."""
        for i, fin in list(self.saliendo.items()):
            if ahora >= fin:
                del self.saliendo[i]
                if i != self.dial.i:
                    self.visibles.discard(i)
        anims = [self.opacidad, *self.filas_y.values()]
        anims += [a for logo in self.logos.values() for a in logo.anims()]
        return bool(self.saliendo) or any(a.anda(ahora) for a in anims)


# --- el dibujo ---

def _smoothstep(e0: float, e1: float, x: float) -> float:
    t = min(1.0, max(0.0, (x - e0) / (e1 - e0)))
    return t * t * (3 - 2 * t)


def _desvanecido(x0: float):
    """La máscara de la fila: alfa 0 en los bordes y entero en el centro (el shader del applet)."""
    degradado = cairo.LinearGradient(x0, 0, x0 + L.ANCHO_FILA, 0)
    for k in range(41):
        s = k / 40
        degradado.add_color_stop_rgba(s, 0, 0, 0, _smoothstep(0, 0.38, s) * _smoothstep(1, 0.62, s))
    return degradado


def _rectangulo_redondeado(cr, x: float, y: float, ancho: float, alto: float, radio: float) -> None:
    cr.new_sub_path()
    cr.arc(x + ancho - radio, y + radio, radio, -math.pi / 2, 0)
    cr.arc(x + ancho - radio, y + alto - radio, radio, 0, math.pi / 2)
    cr.arc(x + radio, y + alto - radio, radio, math.pi / 2, math.pi)
    cr.arc(x + radio, y + radio, radio, math.pi, 3 * math.pi / 2)
    cr.close_path()


class Dibujo:
    """Dibuja la escena con cairo y Pango: la fila (con los logos, sus oyentes y el desvanecido) y el recuadro de textos."""

    def __init__(self, fuente: str, logo_de, factor: int = 1):
        self.fuente = Pango.FontDescription.from_string(fuente)
        self.base = self.fuente.get_size() / Pango.SCALE or 10
        self.logo_de = logo_de                      # (i, nombre) → un GdkPixbuf ya escalado a GRANDE·factor
        self.factor = factor
        self._grises: dict[int, tuple] = {}         # id(pixbuf) → (pixbuf, su versión en grises): se arma una sola vez

    def _en_gris(self, pixbuf):
        """El logo sin color, para las emisoras que esta PC no puede tocar (Spotify sin Premium)."""
        hecho = self._grises.get(id(pixbuf))
        if hecho is None or hecho[0] is not pixbuf:        # (guarda el original: así su id no se reusa)
            gris = pixbuf.copy()
            pixbuf.saturate_and_pixelate(gris, 0.0, False)
            hecho = self._grises[id(pixbuf)] = (pixbuf, gris)
        return hecho[1]

    def _layout(self, cr, texto: str, em: float, negrita: bool, ancho: float, ajustar: bool = False):
        layout = PangoCairo.create_layout(cr)
        # sobre un fondo transparente, el suavizado subpíxel deja bordes de color: en grises
        opciones = cairo.FontOptions()
        opciones.set_antialias(cairo.ANTIALIAS_GRAY)
        opciones.set_hint_style(cairo.HINT_STYLE_SLIGHT)
        PangoCairo.context_set_font_options(layout.get_context(), opciones)
        layout.context_changed()
        fuente = self.fuente.copy()
        fuente.set_size(int(self.base * em * Pango.SCALE))
        if negrita:
            fuente.set_weight(Pango.Weight.BOLD)
        layout.set_font_description(fuente)
        layout.set_text(texto, -1)
        layout.set_width(int(ancho * Pango.SCALE))
        layout.set_alignment(Pango.Alignment.CENTER)
        if ajustar:                                 # un texto largo (SOLO_PREMIUM) baja de renglón en vez de cortarse
            layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        else:
            layout.set_ellipsize(Pango.EllipsizeMode.END)
        return layout

    def _texto(self, cr, layout, x: float, y: float, alfa: float, gris: bool = False) -> float:
        tono = 0.533 if gris else 1.0                # #888, como el nombre de las no disponibles en el applet
        cr.set_source_rgba(tono, tono, tono, alfa)
        cr.move_to(x, y)
        PangoCairo.show_layout(cr, layout)
        return layout.get_pixel_size()[1]

    def zonas(self, ancho_total: float, arriba: float) -> tuple[tuple, tuple]:
        """(la fila, el recuadro) como (x, y, ancho, alto): para dibujar y para saber si un clic cayó afuera."""
        x0 = (ancho_total - L.ANCHO_FILA) / 2
        fila = (x0, arriba, L.ANCHO_FILA, L.ALTO_FILA)
        recuadro = ((ancho_total - L.ANCHO_TEXTOS) / 2, arriba + L.ALTO_FILA + ESPACIO_TEXTOS, L.ANCHO_TEXTOS,
                    getattr(self, "_alto_recuadro", 100))
        return fila, recuadro

    def dibujar(self, cr, escena: Escena, ancho_total: float, arriba: float, ahora: float) -> None:
        cr.save()
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.restore()
        opacidad = escena.opacidad.valor(ahora)
        if opacidad <= 0:
            return
        cr.push_group()
        self._fila(cr, escena, ancho_total, arriba, ahora)
        self._recuadro(cr, escena.dial, ancho_total, arriba)
        cr.pop_group_to_source()
        cr.paint_with_alpha(opacidad)

    def _fila(self, cr, escena: Escena, ancho_total: float, arriba: float, ahora: float) -> None:
        (x0, y0, ancho, alto), _ = self.zonas(ancho_total, arriba)
        cr.save()
        cr.rectangle(x0, y0, ancho, alto)
        cr.clip()
        cr.push_group()
        for i in sorted(escena.visibles):
            dy = escena.filas_y.get(i, Anim(0)).valor(ahora)
            if abs(dy) >= alto or i >= len(escena.dial.cadenas):
                continue
            for e in escena.dial.cadenas[i].get("emisoras") or []:
                logo = escena.logos.get((i, e["nombre"]))
                if logo is None or logo.opacidad.valor(ahora) <= 0.01:
                    continue
                self._logo(cr, i, e, logo, x0, y0 + dy, ahora)
        cr.pop_group_to_source()
        cr.mask(_desvanecido(x0))
        cr.restore()

    def _logo(self, cr, i: int, emisora: dict, logo: LogoAnim, x0: float, y0: float, ahora: float) -> None:
        cx = x0 + logo.cx.valor(ahora)
        escala = logo.escala.valor(ahora)
        opacidad = logo.opacidad.valor(ahora)
        pixbuf = self.logo_de(i, emisora["nombre"])
        if pixbuf is not None and not L.disponible(emisora):
            pixbuf = self._en_gris(pixbuf)
        cy = y0 + L.OYENTES_ALTO + L.GRANDE / 2
        cr.save()
        cr.translate(cx, cy)
        if pixbuf is not None:
            s = escala / self.factor
            cr.scale(s, s)
            Gdk.cairo_set_source_pixbuf(cr, pixbuf, -pixbuf.get_width() / 2, -pixbuf.get_height() / 2)
            cr.get_source().set_filter(cairo.FILTER_GOOD)
            cr.paint_with_alpha(opacidad)
        else:                                       # sin el genérico: un círculo gris
            cr.arc(0, 0, L.GRANDE / 2 * escala * 0.9, 0, 2 * math.pi)
            cr.set_source_rgba(0.45, 0.45, 0.5, opacidad)
            cr.fill()
        cr.restore()
        rotulo = L.rotulo_oyentes(emisora.get("oyentes"))
        if rotulo:
            layout = self._layout(cr, rotulo, 0.9, False, L.PASO)
            self._texto(cr, layout, cx - L.PASO / 2, y0 + logo.rotulo_y.valor(ahora), 0.85 * opacidad)

    def _recuadro(self, cr, dial: L.Dial, ancho_total: float, arriba: float) -> None:
        cadena, nombre, ayuda = dial.textos()
        interior = L.ANCHO_TEXTOS - 48
        renglones = []
        # la emisora elegida que no se puede tocar lleva el nombre en gris (y SOLO_PREMIUM abajo, ver Dial.textos)
        gris = dial.aviso is None and not dial.actual_disponible()

        def renglon(texto: str, em: float, negrita: bool, alfa: float, de_gris: bool = False) -> None:
            largo = texto == L.SOLO_PREMIUM                  # no entra en una línea al tamaño de los demás
            layout = self._layout(cr, texto, min(em, 1.0) if largo else em, negrita and not largo, interior, largo)
            renglones.append((layout, alfa, de_gris))

        if cadena is not None:
            renglon(cadena, 1.05, False, 0.7)
        renglon(nombre, 1.5, True, 1.0, gris)
        renglon(ayuda, 1.25, False, 0.8)
        alto = 20 + sum(l.get_pixel_size()[1] for l, _, _ in renglones) + 4 * (len(renglones) - 1)
        self._alto_recuadro = alto
        _, (x, y, ancho, _) = self.zonas(ancho_total, arriba)
        _rectangulo_redondeado(cr, x, y, ancho, alto, 18)
        cr.set_source_rgba(20 / 255, 20 / 255, 26 / 255, 0.6)
        cr.fill()
        y += 10
        for layout, alfa, de_gris in renglones:
            y += self._texto(cr, layout, x + 24, y, alfa, de_gris) + 4


# --- los logos ---

def _escalar(pixbuf, lado: int):
    """Entra en un cuadrado de `lado` sin deformarse (como St.Icon)."""
    ancho, alto = pixbuf.get_width(), pixbuf.get_height()
    k = lado / max(ancho, alto)
    return pixbuf.scale_simple(max(1, round(ancho * k)), max(1, round(alto * k)), GdkPixbuf.InterpType.BILINEAR)


def pixbuf_de_bytes(datos: bytes, lado: int):
    """El logo de unos bytes, o None si no es una imagen."""
    try:
        cargador = GdkPixbuf.PixbufLoader()
        cargador.write(datos)
        cargador.close()
        pixbuf = cargador.get_pixbuf()
    except Exception:                               # GLib.Error: no es una imagen que GdkPixbuf entienda
        return None
    return _escalar(pixbuf, lado) if pixbuf is not None else None


def pixbuf_de_archivo(ruta: str | os.PathLike, lado: int):
    try:
        return pixbuf_de_bytes(Path(ruta).read_bytes(), lado)
    except OSError:
        return None


class Logos:
    """Los logos de las cadenas: se cargan en hilos (los de otras cadenas pueden tardar: la radio los baja del sitio) y,
    mientras tanto o si fallan, se ve el genérico."""

    def __init__(self, lado: int, bajar, al_llegar):
        self.lado = lado
        self._bajar = bajar                         # ruta de la API → bytes o None
        self._al_llegar = al_llegar                 # se llama en el hilo de GTK cuando llega uno
        self._cargados: dict[tuple[int, str], object] = {}
        self.generico = pixbuf_de_archivo(GENERICO, lado)

    def de(self, i: int, nombre: str):
        return self._cargados.get((i, nombre)) or self.generico

    def pedir(self, cadenas: list[dict], iconos_estado: dict) -> None:
        for i, cadena in enumerate(cadenas):
            for e in cadena.get("emisoras") or []:
                fuente = L.fuente_logo(cadenas, i, e, iconos_estado)
                if fuente is not None and (i, e["nombre"]) not in self._cargados:
                    threading.Thread(target=self._cargar, args=(i, e["nombre"], fuente), daemon=True).start()

    def _cargar(self, i: int, nombre: str, fuente: tuple[str, str]) -> None:
        tipo, donde = fuente
        if tipo == "archivo":
            pixbuf = pixbuf_de_archivo(donde, self.lado)
        else:
            datos = self._bajar(donde)
            pixbuf = pixbuf_de_bytes(datos, self.lado) if datos else None
        if pixbuf is not None:
            GLib.idle_add(self._llego, i, nombre, pixbuf)

    def _llego(self, i: int, nombre: str, pixbuf) -> bool:
        self._cargados[(i, nombre)] = pixbuf
        self._al_llegar()
        return False


# --- la API local ---

class Api:
    """Los pedidos a la radio, en hilos; la respuesta vuelve al hilo de GTK. Código 0: no respondió."""

    def __init__(self, puerto: int):
        self.base = f"http://127.0.0.1:{puerto}"

    def _abrir(self, metodo: str, ruta: str, cuerpo: dict | None) -> tuple[int, bytes]:
        datos = json.dumps(cuerpo).encode() if cuerpo is not None else (b"" if metodo == "POST" else None)
        pedido = urllib.request.Request(self.base + ruta, data=datos, method=metodo,
                                        headers={"Content-Type": "application/json"})
        espera = 20 if ruta == "/api/sintonizar" else 3     # sintonizar una ajena va al sitio y vuelve
        try:
            with urllib.request.urlopen(pedido, timeout=espera) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def pedir(self, metodo: str, ruta: str, cuerpo: dict | None, al_responder) -> None:
        def en_un_hilo() -> None:
            try:
                codigo, crudo = self._abrir(metodo, ruta, cuerpo)
                datos = json.loads(crudo) if crudo else None
            except Exception:                       # caída, timeout, respuesta que no es JSON
                codigo, datos = 0, None
            GLib.idle_add(lambda: al_responder(codigo, datos if isinstance(datos, dict) else None) and False)

        threading.Thread(target=en_un_hilo, daemon=True).start()

    def bajar(self, ruta: str) -> bytes | None:
        try:
            codigo, crudo = self._abrir("GET", ruta, None)
        except Exception:
            return None
        return crudo if codigo == 200 else None


# --- la ventana ---

class Ventana:
    def __init__(self, puerto: int):
        GLib.set_prgname(ventana_dial.CLASE)        # el app-id en Wayland (y la clase en X11): la regla de Hyprland
        self.api = Api(puerto)
        self.ventana = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        self.ventana.set_title("cassette-fm")
        self.ventana.set_app_paintable(True)
        visual = self.ventana.get_screen().get_rgba_visual()
        if visual is not None:
            self.ventana.set_visual(visual)
        self.capa = GtkLayerShell is not None and _layer_shell_anda()
        self.factor = 1
        self.dial = L.Dial(self.api.pedir, self._programar, self._cancelar, self._al_cambiar)
        self.escena = Escena(self.dial)
        self.logos = Logos(L.GRANDE * self._factor_inicial(), self.api.bajar, self._redibujar)
        configuracion = Gtk.Settings.get_default()
        fuente = configuracion.get_property("gtk-font-name") if configuracion else None
        self.dibujo = Dibujo(fuente or FUENTE_POR_DEFECTO, self.logos.de, self._factor_inicial())
        self.area = Gtk.DrawingArea()
        self.area.connect("draw", self._dibujar)
        self.ventana.add(self.area)
        self.ventana.add_events(Gdk.EventMask.KEY_PRESS_MASK | Gdk.EventMask.BUTTON_PRESS_MASK
                                | Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.ventana.connect("key-press-event", self._tecla)
        self.ventana.connect("button-press-event", self._clic)
        self.ventana.connect("scroll-event", self._rueda)
        self._rueda_acumulada = 0.0
        self._cerrando = False
        self._tick = None
        if self.capa:
            self._como_capa()
        else:
            self._como_ventana()

    def _factor_inicial(self) -> int:
        try:
            return max(1, Gdk.Display.get_default().get_monitor(0).get_scale_factor())
        except Exception:
            return 1

    def _como_capa(self) -> None:
        """Toda la pantalla, por encima de todo, con el teclado: el fondo transparente del applet."""
        GtkLayerShell.init_for_window(self.ventana)
        GtkLayerShell.set_namespace(self.ventana, "cassette-fm-dial")
        GtkLayerShell.set_layer(self.ventana, GtkLayerShell.Layer.OVERLAY)
        for borde in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.BOTTOM, GtkLayerShell.Edge.LEFT,
                      GtkLayerShell.Edge.RIGHT):
            GtkLayerShell.set_anchor(self.ventana, borde, True)
        GtkLayerShell.set_exclusive_zone(self.ventana, -1)
        if hasattr(GtkLayerShell, "set_keyboard_mode"):
            GtkLayerShell.set_keyboard_mode(self.ventana, GtkLayerShell.KeyboardMode.EXCLUSIVE)
        else:
            GtkLayerShell.set_keyboard_interactivity(self.ventana, True)

    def _como_ventana(self) -> None:
        """Sin layer-shell: una ventana del tamaño de la tira, sin bordes y siempre encima; perder el foco es el clic
        afuera."""
        self.ventana.set_decorated(False)
        self.ventana.set_keep_above(True)
        self.ventana.set_skip_taskbar_hint(True)
        self.ventana.set_skip_pager_hint(True)
        self.ventana.set_default_size(int(L.ANCHO_FILA), ALTO_VENTANA)
        self.ventana.connect("focus-out-event", lambda *_: self.dial.cerrar())
        pantalla = Gdk.Display.get_default()
        monitor = pantalla.get_primary_monitor() or pantalla.get_monitor(0) if pantalla else None
        if monitor is not None:                     # en X11 se ubica arriba al centro; en Wayland decide el compositor
            g = monitor.get_geometry()
            self.ventana.move(g.x + int((g.width - L.ANCHO_FILA) / 2), g.y + int(g.height * L.ALTURA))

    def abrir(self) -> None:
        self.ventana.show_all()
        self.ventana.present()
        self.escena.opacidad.ir(1, L.ANIMACION_MS, time.monotonic())
        self._animar()
        self.dial.abrir()

    # --- la escena ---

    def _arriba(self) -> float:
        return round(self.area.get_allocated_height() * L.ALTURA) if self.capa else 0

    def _dibujar(self, area, cr) -> bool:
        self.dibujo.dibujar(cr, self.escena, area.get_allocated_width(), self._arriba(), time.monotonic())
        return False

    def _redibujar(self) -> None:
        self.area.queue_draw()

    def _animar(self) -> None:
        if self._tick is None:
            self._tick = self.area.add_tick_callback(self._al_tick)

    def _al_tick(self, *_) -> bool:
        self.area.queue_draw()
        if self.escena.avanzar(time.monotonic()):
            return True
        self._tick = None
        if self._cerrando:
            Gtk.main_quit()
        return False

    def _al_cambiar(self, evento: str, datos: dict) -> None:
        ahora = time.monotonic()
        if evento == "logos":
            self.logos.pedir(self.dial.cadenas, (self.dial.estado or {}).get("iconos") or {})
        elif evento == "cadena":
            self.escena.cambiar_cadena(datos["vieja"], datos["nueva"], datos["paso"], ahora)
        elif evento == "fila":
            self.escena.ubicar(datos["animado"], ahora)
        elif evento == "cerrar":
            self._cerrando = True
            self.escena.opacidad.ir(0, L.ANIMACION_MS, ahora)
        self._animar()
        self._redibujar()

    # --- temporizadores ---

    def _programar(self, ms: int, funcion):
        marca = {"vivo": True}

        def disparar() -> bool:
            marca["vivo"] = False
            funcion()
            return False

        marca["id"] = GLib.timeout_add(ms, disparar)
        return marca

    def _cancelar(self, marca) -> None:
        if marca["vivo"]:
            marca["vivo"] = False
            GLib.source_remove(marca["id"])

    # --- teclado y mouse ---

    def _tecla(self, _ventana, evento) -> bool:
        self.dial.tecla(Gdk.keyval_name(evento.keyval))
        return True

    def _clic(self, _ventana, evento) -> bool:
        fila, recuadro = self.dibujo.zonas(self.area.get_allocated_width(), self._arriba())
        x, y = evento.x, evento.y
        adentro = lambda z: z[0] <= x <= z[0] + z[2] and z[1] <= y <= z[1] + z[3]      # noqa: E731
        if not (adentro(fila) or adentro(recuadro)):
            self.dial.cerrar()                      # un clic afuera de la tira cierra el dial
            return True
        if adentro(fila) and self.dial.cadenas:
            # el logo que está en ese lugar (de la tira que se ve)
            ahora = time.monotonic()
            for nombre, _d in self.dial.fila():
                logo = self.escena.logos.get((self.dial.i, nombre))
                if logo is None:
                    continue
                cx = fila[0] + logo.cx.valor(ahora)
                medio = L.GRANDE * logo.escala.valor(ahora) / 2
                cy = fila[1] + L.OYENTES_ALTO + L.GRANDE / 2
                if abs(x - cx) <= medio and abs(y - cy) <= medio:
                    self.dial.clic_en_logo(self.dial.i, nombre)
                    break
        return True

    def _rueda(self, _ventana, evento) -> bool:
        if evento.direction == Gdk.ScrollDirection.UP:
            self.dial.mover(-1)
        elif evento.direction == Gdk.ScrollDirection.DOWN:
            self.dial.mover(+1)
        elif evento.direction == Gdk.ScrollDirection.SMOOTH:
            _, _dx, dy = evento.get_scroll_deltas()
            self._rueda_acumulada += dy
            while abs(self._rueda_acumulada) >= 1:
                paso = 1 if self._rueda_acumulada > 0 else -1
                self._rueda_acumulada -= paso
                self.dial.mover(paso)
        return True


def _layer_shell_anda() -> bool:
    try:
        return bool(GtkLayerShell.is_supported())
    except AttributeError:                          # versiones viejas: sin is_supported, solo en Wayland
        return os.environ.get("XDG_SESSION_TYPE") == "wayland"


# --- el PID (para que el atajo cierre el dial abierto) ---

def _registrar_pid() -> Path | None:
    archivo = ventana_dial.ruta_pid(os.environ.get("XDG_RUNTIME_DIR"))
    try:
        archivo.parent.mkdir(parents=True, exist_ok=True)
        archivo.write_text(f"{os.getpid()}\n")
        return archivo
    except OSError:
        return None


def _borrar_pid(archivo: Path | None) -> None:
    try:
        if archivo is not None and archivo.read_text().strip() == str(os.getpid()):
            archivo.unlink()
    except OSError:
        pass


# --- la captura (pruebas y para mirar el dibujo sin Wayland) ---

MUESTRA = [{"usuario": "yo", "nombre": "Yo", "emisoras": [
    {"nombre": n, "icono": None, "oyentes": [{"usuario": "ana", "nombre": "Ana"}] if n == "Dos" else [],
     "disponible": n != "Dos"}              # "Dos" es de Spotify y esta PC no puede tocarla: en gris
    for n in ("Uno", "Dos", "Tres", "Cuatro", "Cinco", "Seis", "Siete")]},
    {"usuario": "juan", "nombre": "Juan", "emisoras": [{"nombre": "Cumbia", "icono": None, "oyentes": []}]}]


def capturar(salida: Path, logos_dir: Path | None) -> int:
    estado = {"encendida": True, "monitor_local": True, "estacion": "Uno", "usuario": None, "pista": "Tema",
              "volumen": 60, "iconos": {}}
    respuestas = {"/estado": estado, "/api/cadenas": {"cadenas": MUESTRA}}
    dial = L.Dial(lambda metodo, ruta, cuerpo, al: al(200, respuestas.get(ruta, estado)),
                  lambda ms, f: None, lambda marca: None)
    escena = Escena(dial)
    dial._al_cambiar = lambda evento, datos: escena.ubicar(False, 0) if evento == "fila" else None
    dial.abrir()
    escena.opacidad.poner(1)
    generico = pixbuf_de_archivo(GENERICO, L.GRANDE)

    def logo_de(i: int, nombre: str):
        propio = pixbuf_de_archivo(logos_dir / f"{nombre}.png", L.GRANDE) if logos_dir else None
        return propio or generico

    dibujo = Dibujo(FUENTE_POR_DEFECTO, logo_de)
    alto = int(L.ALTO_FILA + ESPACIO_TEXTOS + 120)
    superficie = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(L.ANCHO_FILA), alto)
    dibujo.dibujar(cairo.Context(superficie), escena, L.ANCHO_FILA, 0, 0)
    superficie.write_to_png(str(salida))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dial_gtk.py", description="el dial de logos de cassette-fm (GTK3)")
    parser.add_argument("--puerto", type=int, default=7710)
    parser.add_argument("--en-ventana", action="store_true", help="guarda el PID para que el atajo lo cierre")
    parser.add_argument("--captura", type=Path, help="dibuja una tira de muestra en este PNG y sale")
    parser.add_argument("--logos", type=Path, help="con --captura: carpeta con <emisora>.png")
    args = parser.parse_args(argv)
    try:
        _cargar(con_gtk=args.captura is None)
    except (ImportError, ValueError) as e:
        print(f"este Python no puede abrir el dial de logos (falta GTK3 o cairo: {e})", file=sys.stderr)
        return SIN_GTK
    if args.captura is not None:
        return capturar(args.captura, args.logos)
    if not Gtk.init_check(sys.argv[:1])[0]:
        print("no hay pantalla para abrir el dial", file=sys.stderr)
        return SIN_GTK
    archivo = _registrar_pid() if args.en_ventana else None
    ventana = Ventana(args.puerto)
    for senal in (signal.SIGTERM, signal.SIGINT):    # el atajo lo cierra con SIGTERM: sale con el fundido
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, senal, lambda *_: (ventana.dial.cerrar(), True)[1])
    ventana.abrir()
    try:
        Gtk.main()
    finally:
        _borrar_pid(archivo)
    return 0


if __name__ == "__main__":
    sys.exit(main())
