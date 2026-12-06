"""`cassette wayland`: suma el módulo a Waybar y, en una sesión de Hyprland, el atajo del dial y la ventana flotante.
Solo se toca lo que existe, con copia de Waybar y deshaciendo lo de Hyprland si la configuración da error."""
import json

import pytest

from cassette_fm import integracion_wayland as iw
from cassette_fm.cli import main

C = "/home/ana/.local/bin/cassette"

# La configuración de Waybar de Omarchy (resumida): un caso real, sin comentarios.
WAYBAR_OMARCHY = """{
  "reload_style_on_change": true,
  "layer": "top",
  "modules-left": ["custom/omarchy", "hyprland/workspaces"],
  "modules-right": [
    "group/tray-expander",
    "bluetooth",
    "battery"
  ],
  "hyprland/workspaces": {
    "on-click": "activate"
  }
}
"""


# --- Hyprland: versión, atajo y textos ---

def test_version():
    assert iw.version('{"tag": "v0.53.1-b1", "version": ""}') == (0, 53)
    assert iw.version('{"version": "0.52.2"}') == (0, 52)
    assert iw.version("basura") is None and iw.version('{"tag": "sin numero"}') is None


def test_atajo_libre():
    assert iw.atajo_libre([{"modmask": 64, "key": "R", "arg": "x"}])
    assert not iw.atajo_libre([{"modmask": 72, "key": "r", "arg": "omarchy-algo"}])
    assert iw.atajo_libre([{"modmask": 72, "key": "R", "arg": f"{C} dial --ventana"}])        # el nuestro, de antes
    assert iw.atajo_libre([])


def test_conf_hyprlang_nueva():
    texto = iw.conf_hyprlang("/home/a b/cassette", True, True)
    assert "bindd = SUPER ALT, R, cassette-fm: dial, exec, '/home/a b/cassette' dial --ventana" in texto
    assert r"windowrule = float on, match:class ^(cassette-fm\.dial)$" in texto
    assert r"windowrule = center on, match:class ^(cassette-fm\.dial)$" in texto
    assert r"windowrule = size 875 600, match:class ^(cassette-fm\.dial)$" in texto


def test_conf_hyprlang_vieja():
    texto = iw.conf_hyprlang(C, False, True)
    assert f"bind = SUPER ALT, R, exec, {C} dial --ventana" in texto
    assert r"windowrulev2 = float, class:^(cassette-fm\.dial)$" in texto
    assert r"windowrulev2 = size 875 600, class:^(cassette-fm\.dial)$" in texto
    assert "match:" not in texto


def test_conf_lua():
    texto = iw.conf_lua('/home/a "b"/cassette', True)
    assert 'hl.bind("SUPER + ALT + R", hl.dsp.exec_cmd("\'/home/a \\"b\\"/cassette\' dial --ventana"))' in texto
    assert 'hl.window_rule({' in texto and 'class = "^(cassette-fm\\\\.dial)$"' in texto
    assert "float  = true" in texto and "center = true" in texto and 'size   = "875 600"' in texto


def test_con_el_atajo_ocupado_queda_comentado():
    hyprlang = iw.conf_hyprlang(C, True, False)
    assert "\n# bindd = SUPER ALT, R" in hyprlang and "ocupado" in hyprlang
    lua = iw.conf_lua(C, False)
    assert '\n-- hl.bind("SUPER + ALT + R"' in lua and "ocupado" in lua


def test_incluir_una_sola_vez():
    una = iw.incluir("monitor = ,auto", "source = /h/cassette-fm.conf")
    assert una == "monitor = ,auto\nsource = /h/cassette-fm.conf\n"
    assert iw.incluir(una, "source = /h/cassette-fm.conf") == una
    assert iw.incluir("", 'require("cassette_fm")') == 'require("cassette_fm")\n'


# --- Waybar ---

def test_agregar_modulo_waybar_al_principio_respetando_el_formato():
    nuevo = iw.agregar_modulo_waybar(WAYBAR_OMARCHY, {"exec": "x"})
    datos = json.loads(nuevo)
    assert datos["modules-right"] == ["custom/cassette-fm", "group/tray-expander", "bluetooth", "battery"]
    assert datos["custom/cassette-fm"] == {"exec": "x"}
    assert '"modules-right": [\n    "custom/cassette-fm",\n    "group/tray-expander",' in nuevo
    assert iw.agregar_modulo_waybar(nuevo, {"exec": "x"}) == nuevo


def test_agregar_modulo_waybar_con_comentarios_y_urls():
    texto = ('// mi barra\n{\n  /* arriba */ "layer": "top",\n  "custom/web": {"on-click": "xdg-open https://x.y"},\n'
             '  // "modules-right": ["comentado"],\n  "modules-right": ["cpu"]\n}\n')
    nuevo = iw.agregar_modulo_waybar(texto, {})
    datos = json.loads(iw._sin_comentarios(nuevo))
    assert datos["modules-right"] == ["custom/cassette-fm", "cpu"]
    assert datos["custom/web"]["on-click"] == "xdg-open https://x.y"
    assert "// mi barra" in nuevo and '// "modules-right": ["comentado"],' in nuevo


def test_agregar_modulo_waybar_lista_vacia():
    nuevo = iw.agregar_modulo_waybar('{"modules-right": []}', {})
    assert json.loads(nuevo)["modules-right"] == ["custom/cassette-fm"]


def test_agregar_modulo_waybar_no_reconoce():
    assert iw.agregar_modulo_waybar('[{"modules-right": []}]', {}) is None        # varias barras
    assert iw.agregar_modulo_waybar('{"layer": "top"}', {}) is None               # sin modules-right
    assert iw.agregar_modulo_waybar('{"modules-right": [],}', {}) is None         # no se entiende


def test_modulo_waybar_escapa_y_cita_rutas():
    m = iw.modulo_waybar("/home/a b/cassette")
    assert m["escape"] is True and m["return-type"] == "json" and m["format"] == "{}" and "interval" not in m
    assert m["exec"] == "'/home/a b/cassette' waybar"
    assert m["on-click"] == "'/home/a b/cassette' dial --ventana"
    assert m["on-click-right"] == "'/home/a b/cassette' toggle"
    assert m["on-click-middle"] == "'/home/a b/cassette' nueva --ventana"        # la ventana de emisora nueva
    assert m["on-scroll-up"] == "'/home/a b/cassette' next" and m["on-scroll-down"] == "'/home/a b/cassette' prev"
    assert m["smooth-scrolling-threshold"] > 0
    assert m["restart-interval"] == 5          # si el proceso se muere igual, Waybar lo vuelve a lanzar


def test_agregar_css_una_sola_vez():
    css = iw.agregar_css("* { color: red; }")
    assert css.startswith("* { color: red; }\n") and "#custom-cassette-fm" in css and ".apagada" in css
    assert iw.agregar_css(css) == css


# --- la instalación ---

class Hyprctl:
    """`correr` falso: responde a hyprctl como una sesión de Hyprland y anota lo que se le pide."""

    def __init__(self, version='{"tag": "v0.54.0"}', binds="[]", errores_despues=None):
        self.llamadas = []
        self.version = version
        self.binds = binds
        self.errores_despues = errores_despues or []
        self.recargas = 0

    def __call__(self, argv):
        self.llamadas.append(argv)
        if argv[:2] == ["hyprctl", "version"]:
            return 0, self.version
        if argv[:2] == ["hyprctl", "binds"]:
            return 0, self.binds
        if argv[:2] == ["hyprctl", "reload"]:
            self.recargas += 1
            return 0, "ok"
        if argv[:2] == ["hyprctl", "configerrors"]:
            # los errores nuevos aparecen solo con nuestra configuración cargada (la primera recarga)
            return 0, json.dumps(self.errores_despues if self.recargas == 1 else [])
        return 0, ""


HYPR = {"HYPRLAND_INSTANCE_SIGNATURE": "abc"}


@pytest.fixture
def config(tmp_path):
    (tmp_path / "waybar").mkdir()
    (tmp_path / "waybar" / "config.jsonc").write_text(WAYBAR_OMARCHY)
    (tmp_path / "waybar" / "style.css").write_text("* { font-size: 12px; }\n")
    (tmp_path / "hypr").mkdir()
    (tmp_path / "hypr" / "hyprland.conf").write_text("monitor = ,auto\n")
    return tmp_path


def _archivos(carpeta):
    return {p.relative_to(carpeta): p.read_text() for p in sorted(carpeta.rglob("*")) if p.is_file()}


def test_instalar_escribe_todo_y_recarga(config):
    hyprctl = Hyprctl()
    mensajes = iw.instalar(C, config, HYPR, hyprctl)
    assert "custom/cassette-fm" in json.loads((config / "waybar" / "config.jsonc").read_text())
    assert (config / "waybar" / "config.jsonc.cassette-fm.bak").read_text() == WAYBAR_OMARCHY
    assert "#custom-cassette-fm" in (config / "waybar" / "style.css").read_text()
    propio = config / "hypr" / "cassette-fm.conf"
    assert "windowrule = float on, match:class" in propio.read_text()
    assert (config / "hypr" / "hyprland.conf").read_text() == f"monitor = ,auto\nsource = {propio}\n"
    assert ["pkill", "-SIGUSR2", "-x", "waybar"] in hyprctl.llamadas
    assert ["hyprctl", "reload"] in hyprctl.llamadas
    assert any("Super+Alt+R" in m for m in mensajes)


def test_instalar_con_hyprland_viejo(config):
    iw.instalar(C, config, HYPR, Hyprctl(version='{"tag": "v0.48.1"}'))
    assert "windowrulev2 = float" in (config / "hypr" / "cassette-fm.conf").read_text()


def test_instalar_con_lua(config):
    (config / "hypr" / "hyprland.lua").write_text('hl.monitor({ output = "" })\n')
    iw.instalar(C, config, HYPR, Hyprctl(version='{"tag": "v0.56.0"}'))
    assert (config / "hypr" / "hyprland.lua").read_text().endswith('\nrequire("cassette_fm")\n')
    assert "hl.window_rule" in (config / "hypr" / "cassette_fm.lua").read_text()
    assert (config / "hypr" / "hyprland.conf").read_text() == "monitor = ,auto\n"     # el .conf no se usa: no se toca
    assert not (config / "hypr" / "cassette-fm.conf").exists()


def test_instalar_con_el_atajo_ocupado(config):
    mensajes = iw.instalar(C, config, HYPR, Hyprctl(binds='[{"modmask": 72, "key": "R", "arg": "otra-cosa"}]'))
    assert "\n# bindd = SUPER ALT, R" in (config / "hypr" / "cassette-fm.conf").read_text()
    assert any("ocupado" in m for m in mensajes)


def test_instalar_es_idempotente(config):
    iw.instalar(C, config, HYPR, Hyprctl())
    antes = _archivos(config)
    hyprctl = Hyprctl()
    iw.instalar(C, config, HYPR, hyprctl)
    assert _archivos(config) == antes
    assert ["pkill", "-SIGUSR2", "-x", "waybar"] not in hyprctl.llamadas and hyprctl.recargas == 0


def test_instalar_deshace_si_hyprland_da_error(config):
    hyprctl = Hyprctl(errores_despues=["config error in cassette-fm.conf: invalid field float"])
    mensajes = iw.instalar(C, config, HYPR, hyprctl)
    assert (config / "hypr" / "hyprland.conf").read_text() == "monitor = ,auto\n"
    assert not (config / "hypr" / "cassette-fm.conf").exists()
    assert hyprctl.recargas == 2                         # la de prueba y la que vuelve a como estaba
    assert any("invalid field float" in m and "bindd = SUPER ALT, R" in m for m in mensajes)


def test_un_error_que_ya_estaba_no_cuenta(config):
    class ConError(Hyprctl):
        def __call__(self, argv):
            if argv[:2] == ["hyprctl", "configerrors"]:
                self.llamadas.append(argv)
                return 0, json.dumps(["error viejo del usuario"])
            return super().__call__(argv)
    iw.instalar(C, config, HYPR, ConError())
    assert (config / "hypr" / "cassette-fm.conf").exists()


def test_instalar_fuera_de_hyprland_no_toca_hypr(config):
    hyprctl = Hyprctl()
    mensajes = iw.instalar(C, config, {}, hyprctl)
    assert (config / "hypr" / "hyprland.conf").read_text() == "monitor = ,auto\n"
    assert not (config / "hypr" / "cassette-fm.conf").exists()
    assert not any(a[0] == "hyprctl" for a in hyprctl.llamadas)
    assert any("sesión de Hyprland" in m for m in mensajes)


def test_instalar_sin_waybar_ni_hyprland(tmp_path):
    mensajes = iw.instalar(C, tmp_path, {}, Hyprctl())
    assert _archivos(tmp_path) == {}
    assert any("Waybar" in m and "custom/cassette-fm" in m for m in mensajes)
    assert not any("Hyprland" in m for m in mensajes)         # en Sway o GNOME no hace falta hablar de Hyprland


def test_instalar_con_waybar_no_reconocido_muestra_que_pegar(config):
    (config / "waybar" / "config.jsonc").write_text('[{"modules-right": []}]')
    mensajes = iw.instalar(C, config, {}, Hyprctl())
    assert (config / "waybar" / "config.jsonc").read_text() == '[{"modules-right": []}]'
    assert not (config / "waybar" / "config.jsonc.cassette-fm.bak").exists()
    assert any('"custom/cassette-fm"' in m and "waybar" in m for m in mensajes)


def test_wayland_esta_en_la_cli():
    with pytest.raises(SystemExit) as e:
        main(["wayland", "--help"])
    assert e.value.code == 0


def test_instalar_con_un_modulo_de_antes_avisa_que_falta_el_clic_del_medio(config):
    viejo = {k: v for k, v in iw.modulo_waybar(C).items() if k != "on-click-middle"}
    texto = json.dumps({iw.MODULO: viejo, "modules-right": [iw.MODULO]})
    (config / "waybar" / "config.jsonc").write_text(texto)
    mensajes = iw.instalar(C, config, {}, Hyprctl())
    assert (config / "waybar" / "config.jsonc").read_text() == texto          # no se toca: se avisa qué sumar
    assert any("on-click-middle" in m and "nueva" in m for m in mensajes)


def test_instalar_con_el_modulo_al_dia_no_avisa_nada_de_mas(config):
    texto = json.dumps({iw.MODULO: iw.modulo_waybar(C), "modules-right": [iw.MODULO]})
    (config / "waybar" / "config.jsonc").write_text(texto)
    mensajes = iw.instalar(C, config, {}, Hyprctl())
    assert not any("on-click-middle" in m for m in mensajes)
