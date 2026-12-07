#!/usr/bin/env python3
"""La ventana de emisora nueva fuera de Cinnamon, en GTK3: el mismo formulario del modal del applet (`DialogoEmisora` de
applet.js). Nombre, origen (un link de playlist de Spotify o una carpeta, con «Carpeta…»), idioma, voz, logo y si acepta peticiones del público; «Crear»
corre `cassette nueva` y, si sale bien, se cierra. Lo lanza `cassette nueva --ventana` con el **Python del sistema**
(PyGObject no va en el .venv):

    python3 nueva_gtk.py [--cassette RUTA]      la ventana
    python3 nueva_gtk.py --verificar            la arma sin mostrarla y escribe el comando que correría «Crear»

Sale con 3 si este Python no tiene GTK3 (o no hay pantalla). La lógica (voces por idioma, argumentos, error) está en
`nueva_ventana`; acá, los widgets y el hilo que corre `cassette` (GTK nunca espera a un subproceso). Compatible con
Python 3.10."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from cassette_fm import nueva_ventana as N       # noqa: E402

GENERICO = Path(__file__).resolve().parents[2] / "applet" / "cassette-fm@cassette-fm" / "generico.png"
SIN_GTK = 3
APP_ID = "cassette-fm.nueva"        # la clase (app-id) de la ventana: una regla del compositor la puede hacer flotar
LIMITE_VOCES_SEGUNDOS = 30          # los mismos límites que el applet
LIMITE_NUEVA_SEGUNDOS = 180
LADO_LOGO = 48
IDIOMAS = (("", "Cualquiera"), ("es", "Español"), ("en", "Inglés"))
IMAGENES = ("*.png", "*.jpg", "*.jpeg", "*.svg")

Gtk = GdkPixbuf = GLib = None


def _cargar() -> None:
    """Carga PyGObject. ImportError o ValueError si falta GTK3."""
    global Gtk, GdkPixbuf, GLib
    if os.environ.get("CASSETTE_NUEVA_SIN_GTK"):        # para las pruebas: como si no hubiera GTK
        raise ImportError("CASSETTE_NUEVA_SIN_GTK")
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import Gtk as _gtk, GdkPixbuf as _pix, GLib as _glib
    Gtk, GdkPixbuf, GLib = _gtk, _pix, _glib


def correr(argv: list[str], limite: int):
    """Corre un comando (lista de argumentos, sin shell) y devuelve (código, stdout, stderr); si no se puede lanzar o
    tarda de más, el código es None y el texto de error dice por qué."""
    try:
        r = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=limite)
    except subprocess.TimeoutExpired:
        return None, "", f"tardó más de {limite} s"
    except OSError as e:
        return None, "", f"no pude correr {os.path.basename(argv[0])}: {e.strerror or e}"
    return r.returncode, r.stdout, r.stderr


class Ventana:
    def __init__(self, cassette: str):
        self.cassette = cassette
        self.seleccion = N.Seleccion("", None)
        self.voces: list[dict] = []
        self._visibles: list[dict | None] = [None]      # lo que lista el combo de voces: «Al azar» y las del idioma
        self.icono: str | None = None                   # la imagen elegida para el logo (None: el genérico)
        self.ocupada = False
        self.cerrada = False
        self._refrescando = False

        v = self.ventana = Gtk.Window(title="Emisora nueva")
        v.set_default_size(480, -1)
        v.set_position(Gtk.WindowPosition.CENTER)
        v.set_resizable(False)
        v.set_border_width(14)
        v.connect("delete-event", self._al_cerrar_ventana)
        v.connect("destroy", lambda *_: setattr(self, "cerrada", True))
        v.connect("key-press-event", self._al_tecla)

        caja = self._caja = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        v.add(caja)
        titulo = Gtk.Label(xalign=0)
        titulo.set_markup("<b><big>Emisora nueva</big></b>")
        caja.pack_start(titulo, False, False, 0)

        grilla = Gtk.Grid(row_spacing=8, column_spacing=8)
        caja.pack_start(grilla, False, False, 0)

        def etiqueta(texto: str, fila: int) -> None:
            grilla.attach(Gtk.Label(label=texto, xalign=0), 0, fila, 1, 1)

        self.nombre = Gtk.Entry(hexpand=True, placeholder_text="Synthwave F.M.", activates_default=True)
        etiqueta("Nombre", 0)
        grilla.attach(self.nombre, 1, 0, 2, 1)

        self.origen = Gtk.Entry(hexpand=True, placeholder_text="link de playlist de Spotify o carpeta",
                                activates_default=True)
        self.boton_carpeta = Gtk.Button(label="Carpeta…")
        self.boton_carpeta.connect("clicked", lambda *_: self._al_elegir_carpeta())
        etiqueta("Origen", 1)
        grilla.attach(self.origen, 1, 1, 1, 1)
        grilla.attach(self.boton_carpeta, 2, 1, 1, 1)

        self.combo_idioma = Gtk.ComboBoxText()
        for _, texto in IDIOMAS:
            self.combo_idioma.append_text(texto)
        self.combo_idioma.set_active(0)
        self.combo_idioma.connect("changed", self._al_elegir_idioma)
        etiqueta("Idioma", 2)
        grilla.attach(self.combo_idioma, 1, 2, 2, 1)

        self.combo_voz = Gtk.ComboBoxText()
        self.combo_voz.connect("changed", self._al_elegir_voz)
        etiqueta("Voz", 3)
        grilla.attach(self.combo_voz, 1, 3, 2, 1)

        self.miniatura = Gtk.Image()
        self.boton_examinar = Gtk.Button(label="Examinar…")
        self.boton_examinar.connect("clicked", lambda *_: self._al_examinar())
        self.boton_quitar_logo = Gtk.Button(label="Quitar")
        self.boton_quitar_logo.connect("clicked", lambda *_: self._al_quitar_logo())
        logo = Gtk.Box(spacing=6)
        logo.pack_start(self.miniatura, False, False, 0)
        logo.pack_start(self.boton_examinar, False, False, 0)
        logo.pack_start(self.boton_quitar_logo, False, False, 0)
        etiqueta("Logo", 4)
        grilla.attach(logo, 1, 4, 2, 1)

        self.peticiones = Gtk.CheckButton(label="Acepta peticiones del público")
        self.peticiones.set_active(True)
        ayuda = Gtk.Label(label="Si está marcada, lo que encola un oyente suena para todos", xalign=0, wrap=True,
                          max_width_chars=48)
        ayuda.get_style_context().add_class("dim-label")
        grilla.attach(self.peticiones, 1, 5, 2, 1)
        grilla.attach(ayuda, 1, 6, 2, 1)

        self.error = Gtk.Label(xalign=0, wrap=True, selectable=True, max_width_chars=48, no_show_all=True)
        self.error.set_markup("")
        caja.pack_start(self.error, False, False, 0)

        botones = Gtk.Box(spacing=6, halign=Gtk.Align.END)
        self.boton_cancelar = Gtk.Button(label="Cancelar")
        self.boton_cancelar.connect("clicked", lambda *_: self.ventana.close())
        self.boton_crear = Gtk.Button(label="Crear")
        self.boton_crear.set_can_default(True)
        self.boton_crear.connect("clicked", lambda *_: self.crear())
        botones.pack_start(self.boton_cancelar, False, False, 0)
        botones.pack_start(self.boton_crear, False, False, 0)
        caja.pack_start(botones, False, False, 4)
        self.boton_crear.grab_default()
        self.nombre.grab_focus()
        self._refrescar()

    # --- el estado ---

    def poner_voces(self, voces: list[dict]) -> None:
        self.voces = voces
        self._refrescar()

    def _refrescar(self) -> None:
        """Lleva la selección a los combos (la voz sale de la lista según el idioma) y el logo a su miniatura."""
        self._refrescando = True
        try:
            self.combo_idioma.set_active([i for i, _ in IDIOMAS].index(self.seleccion.idioma))
            self._visibles = [None] + N.voces_del_idioma(self.voces, self.seleccion.idioma)
            self.combo_voz.remove_all()
            for voz in self._visibles:
                self.combo_voz.append_text(N.etiqueta_de_voz(voz))
            posiciones = [i for i, voz in enumerate(self._visibles) if voz is self.seleccion.voz]
            self.combo_voz.set_active(posiciones[0] if posiciones else 0)
        finally:
            self._refrescando = False
        self.boton_quitar_logo.set_sensitive(self.icono is not None and not self.ocupada)
        self.miniatura.set_from_pixbuf(self._pixbuf_del_logo())

    def _pixbuf_del_logo(self):
        for ruta in ([self.icono] if self.icono else []) + [str(GENERICO)]:
            try:
                return GdkPixbuf.Pixbuf.new_from_file_at_size(ruta, LADO_LOGO, LADO_LOGO)
            except GLib.Error:
                continue                    # una imagen que GTK no sabe dibujar (un SVG, por ejemplo) igual se manda
        return None

    def _al_elegir_idioma(self, combo) -> None:
        if self._refrescando or combo.get_active() < 0:
            return
        self.seleccion = N.elegir_idioma(self.seleccion, IDIOMAS[combo.get_active()][0])
        self._refrescar()

    def _al_elegir_voz(self, combo) -> None:
        if self._refrescando or combo.get_active() < 0:
            return
        self.seleccion = N.elegir_voz(self.seleccion, self._visibles[combo.get_active()])
        self._refrescar()

    def _mostrar_error(self, texto: str) -> None:
        self.error.set_markup(f'<span foreground="#e66">{GLib.markup_escape_text(texto)}</span>')
        self.error.show()

    # --- elegir una carpeta o una imagen ---

    def _elegir(self, titulo: str, accion, filtro=None) -> str | None:
        dialogo = Gtk.FileChooserDialog(title=titulo, parent=self.ventana, action=accion)
        dialogo.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, "Elegir", Gtk.ResponseType.ACCEPT)
        if filtro is not None:
            dialogo.add_filter(filtro)
        try:
            return dialogo.get_filename() if dialogo.run() == Gtk.ResponseType.ACCEPT else None
        finally:
            dialogo.destroy()

    def _al_elegir_carpeta(self) -> None:
        ruta = self._elegir("Carpeta de la emisora", Gtk.FileChooserAction.SELECT_FOLDER)
        if ruta:
            self.origen.set_text(ruta)

    def _al_examinar(self) -> None:
        filtro = Gtk.FileFilter()
        filtro.set_name("Imágenes")
        for patron in IMAGENES:                         # el filtro distingue mayúsculas
            filtro.add_pattern(patron)
            filtro.add_pattern(patron.upper())
        ruta = self._elegir("Logo de la emisora", Gtk.FileChooserAction.OPEN, filtro)
        if ruta:
            self.icono = ruta
            self._refrescar()

    def _al_quitar_logo(self) -> None:
        self.icono = None
        self._refrescar()

    # --- crear ---

    def armar(self) -> tuple[list[str] | None, str | None]:
        """El comando que correría «Crear», o el motivo por el que todavía no se puede."""
        nombre, origen = self.nombre.get_text(), self.origen.get_text()
        falta = N.faltante(nombre, origen)
        if falta:
            return None, falta
        return N.argumentos_nueva(self.cassette, nombre, origen, self.seleccion, self.icono,
                                  self.peticiones.get_active()), None

    def _poner_ocupada(self, si: bool) -> None:
        """Mientras corre `cassette nueva` no se puede tocar nada: lo que se ve es lo que se está creando."""
        self.ocupada = si
        self.boton_crear.set_label("Creando…" if si else "Crear")
        self._caja.set_sensitive(not si)
        if not si:
            self._refrescar()

    def crear(self) -> None:
        if self.ocupada:
            return
        argv, falta = self.armar()
        if argv is None:
            self._mostrar_error(falta or "")
            return
        self.error.hide()
        self._poner_ocupada(True)
        threading.Thread(target=self._crear_en_hilo, args=(argv,), daemon=True).start()

    def _crear_en_hilo(self, argv: list[str]) -> None:
        try:
            resultado = correr(argv, LIMITE_NUEVA_SEGUNDOS)
        except Exception as e:          # cualquier otra cosa: la ventana no puede quedar en «Creando…» para siempre
            resultado = (None, "", f"no se pudo crear: {e}")
        GLib.idle_add(self._termino, *resultado)

    def _termino(self, codigo, stdout: str, stderr: str) -> bool:
        if self.cerrada:
            return False
        if codigo == 0:
            self.ocupada = False
            self.ventana.close()
            return False
        self._poner_ocupada(False)
        self._mostrar_error(stderr.strip() if codigo is None else N.mensaje_de_error(codigo, stdout, stderr))
        return False

    # --- las voces ---

    def cargar_voces(self) -> None:
        threading.Thread(target=self._voces_en_hilo, daemon=True).start()

    def _voces_en_hilo(self) -> None:
        try:
            resultado = correr([self.cassette, "voces", "--json"], LIMITE_VOCES_SEGUNDOS)
        except Exception as e:
            resultado = (None, "", f"no se pudieron leer las voces: {e}")
        GLib.idle_add(self._llegaron_voces, *resultado)

    def _llegaron_voces(self, codigo, stdout: str, stderr: str) -> bool:
        if self.cerrada:
            return False
        voces = N.parsear_voces(stdout) if codigo == 0 else None
        if voces is not None:
            self.poner_voces(voces)
            return False
        if codigo is None:
            motivo = stderr.strip()
        elif codigo != 0:
            motivo = N.mensaje_de_error(codigo, "", stderr)
        else:
            motivo = "cassette voces no contestó una lista de voces"
        self._mostrar_error(f"No pude leer las voces: {motivo}")
        return False

    # --- cerrar ---

    def _al_cerrar_ventana(self, *_) -> bool:
        return self.ocupada                             # no se cierra a mitad de `cassette nueva`

    def _al_tecla(self, _ventana, evento) -> bool:
        if evento.keyval == 0xff1b and not self.ocupada:        # Escape
            self.ventana.close()
            return True
        return False


def verificar(cassette: str) -> int:
    """Arma la ventana sin mostrarla, la llena como lo haría una persona y escribe el comando de «Crear»."""
    ventana = Ventana(cassette)
    ventana.poner_voces([{"alias": "dora", "voz": "ef_dora", "idioma": "es", "emisoras": []},
                         {"alias": "puck", "voz": "am_puck", "idioma": "en-us", "emisoras": ["Rock"]}])
    sin_nombre = ventana.armar()
    ventana.nombre.set_text("Rock -x")
    ventana.origen.set_text("/música/Rock")
    ventana.combo_voz.set_active(1)                     # dora: el idioma pasa a Español
    ventana.icono = "/logos/rock.png"
    ventana._refrescar()
    por_defecto, argv = ventana.peticiones.get_active(), ventana.armar()[0]
    ventana.peticiones.set_active(False)
    print(json.dumps({"sin_nombre": sin_nombre, "argv": argv, "idioma": ventana.seleccion.idioma,
                      "peticiones_por_defecto": por_defecto, "argv_sin_peticiones": ventana.armar()[0],
                      "voces": [N.etiqueta_de_voz(v) for v in ventana._visibles]}))
    ventana.ventana.destroy()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nueva_gtk.py", description="la ventana de emisora nueva de cassette-fm (GTK3)")
    parser.add_argument("--cassette", help="el comando `cassette` que crea la emisora (por defecto, el del PATH)")
    parser.add_argument("--verificar", action="store_true",
                        help="arma la ventana sin mostrarla y escribe el comando de «Crear» (para las pruebas)")
    args = parser.parse_args(argv)
    try:
        _cargar()
    except (ImportError, ValueError) as e:
        print(f"este Python no puede abrir la ventana de emisora nueva (falta GTK3: {e})", file=sys.stderr)
        return SIN_GTK
    if not Gtk.init_check(sys.argv[:1])[0]:
        print("no hay pantalla para abrir la ventana de emisora nueva", file=sys.stderr)
        return SIN_GTK
    cassette = args.cassette or shutil.which("cassette") or "cassette"
    if args.verificar:
        return verificar(cassette)
    GLib.set_prgname(APP_ID)
    GLib.set_application_name("cassette-fm")
    ventana = Ventana(cassette)
    ventana.ventana.connect("destroy", Gtk.main_quit)
    ventana.ventana.show_all()
    ventana.error.hide()
    ventana.cargar_voces()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
