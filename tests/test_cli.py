import socket
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from cassette_fm.api import crear_servidor
from cassette_fm.cli import main
from cassette_fm.mpv import ErrorMpv
from cassette_fm.radio import EstacionInexistente


class RadioFalsa:
    def __init__(self):
        self.llamadas = []
        self.encendida = True
        self.error = None
        self.llm, self.modo_actual = "ok", "plantillas"
        self.dj = {"activo": False, "hablando": False, "desfase_segundos": None, "intervenciones": []}

    def _hacer(self, nombre, *args, **kw):
        self.llamadas.append((nombre, args, kw))
        if self.error:
            raise self.error

    def estado(self):
        return {"encendida": self.encendida, "estacion": "Regueton 2000",
                "pista": "Daddy Yankee - Gasolina" if self.encendida else None,
                "volumen": 70, "estaciones": ["Lentos", "Regueton 2000"]}

    def estaciones(self):
        return [SimpleNamespace(nombre="Lentos", pistas=(1,) * 37),
                SimpleNamespace(nombre="Regueton 2000", pistas=(1,) * 91)]

    def dj_estado(self):
        return self.dj

    def dj_probar(self, audio=None, en_segundos=20.0):
        self._hacer("dj_probar", audio=audio, en_segundos=en_segundos)
        return {"estacion": "Regueton 2000", "inicio": 1.0, "duracion": 8.0,
                "pista_destino": "/m/Daddy Yankee - Gasolina.mp3", "en_segundos": 24.6}

    def dj_modo(self, nuevo=None):
        self._hacer("dj_modo", nuevo=nuevo)
        if nuevo == "llm":
            return {"modo": "llm", "llm": self.llm}
        return {"modo": nuevo or self.modo_actual}

    def dj_pedir(self, en_segundos=20.0):
        self._hacer("dj_pedir", en_segundos=en_segundos)
        return {"id": "x", "estacion": "Regueton 2000", "inicio": 1.0, "en_segundos": 31.2,
                "tema": "Daddy Yankee - Gasolina"}

    def dj_limpiar(self, estacion=None):
        self._hacer("dj_limpiar", estacion=estacion)
        return {"estacion": estacion, "intervenciones": 3, "clips": 2, "conservadas": 0, "pedido_cancelado": False}

    def sintonizar(self, nombre): self._hacer("sintonizar", nombre)
    def siguiente(self): self._hacer("siguiente")
    def saltar(self): self._hacer("saltar")
    def anterior(self): self._hacer("anterior")
    def encender(self): self._hacer("encender")
    def apagar(self): self._hacer("apagar")
    def silenciar(self): self._hacer("silenciar")
    def alternar(self): self._hacer("alternar")
    def rescan(self): self._hacer("rescan")

    def mutear_locutor(self, muteado):
        self._hacer("mutear_locutor", muteado)
        return muteado

    def volumen(self, valor=None, delta=None):
        self._hacer("volumen", valor=valor, delta=delta)


@pytest.fixture
def servicio(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    radio = RadioFalsa()
    srv = crear_servidor(radio, "127.0.0.1", 0, emisoras=Path("/m/estaciones.json"))
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.02), daemon=True).start()
    srv.radio = radio
    srv.puerto = str(srv.server_address[1])
    yield srv
    srv.shutdown()
    srv.server_close()


def test_status_encendida(servicio, capsys):
    assert main(["status", "--puerto", servicio.puerto]) == 0
    assert capsys.readouterr().out.strip() == "▶ Regueton 2000 — Daddy Yankee - Gasolina (vol 70)"


def test_status_apagada(servicio, capsys):
    servicio.radio.encendida = False
    assert main(["status", "--puerto", servicio.puerto]) == 0
    assert capsys.readouterr().out.strip() == "⏹ apagada (vol 70)"


def test_puerto_antes_del_subcomando(servicio, capsys):
    assert main(["--puerto", servicio.puerto, "status"]) == 0


def test_puerto_sale_de_la_config(servicio, tmp_path, capsys):
    d = tmp_path / "cassette-fm"
    d.mkdir()
    (d / "config.toml").write_text(f"puerto = {servicio.puerto}\n")
    assert main(["status"]) == 0


def test_tune_con_espacios_sin_comillas(servicio):
    assert main(["tune", "Regueton", "2000", "--puerto", servicio.puerto]) == 0
    assert servicio.radio.llamadas == [("sintonizar", ("Regueton 2000",), {})]


def test_tune_con_acentos(servicio):
    assert main(["tune", "Música", "Ñandú", "--puerto", servicio.puerto]) == 0
    assert servicio.radio.llamadas == [("sintonizar", ("Música Ñandú",), {})]


@pytest.mark.parametrize("arg,esperado", [
    ("+5", {"valor": None, "delta": 5}),
    ("-5", {"valor": None, "delta": -5}),
    ("70", {"valor": 70, "delta": None}),
])
def test_vol_relativo_y_absoluto(servicio, arg, esperado):
    assert main(["vol", arg, "--puerto", servicio.puerto]) == 0
    assert servicio.radio.llamadas == [("volumen", (), esperado)]


@pytest.mark.parametrize("accion,muteado,texto", [("mutear", True, "Locutor muteado."),
                                                   ("desmutear", False, "Locutor activado.")])
def test_locutor_mutear_y_desmutear(servicio, capsys, accion, muteado, texto):
    assert main(["locutor", accion, "--puerto", servicio.puerto]) == 0
    assert servicio.radio.llamadas == [("mutear_locutor", (muteado,), {})]
    assert capsys.readouterr().out.strip() == texto


def test_list_marca_la_actual(servicio, capsys):
    assert main(["list", "--puerto", servicio.puerto]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "  Lentos (37 temas)", "▶ Regueton 2000 (91 temas)"]


@pytest.mark.parametrize("comando,ruta", [
    ("next", "siguiente"), ("prev", "anterior"), ("on", "encender"),
    ("toggle", "alternar"), ("mute", "silenciar"), ("rescan", "rescan"), ("saltar", "saltar"), ("skip", "saltar")])
def test_acciones(servicio, capsys, comando, ruta):
    assert main([comando, "--puerto", servicio.puerto]) == 0
    assert servicio.radio.llamadas == [(ruta, (), {})]
    assert "Regueton 2000" in capsys.readouterr().out


def test_servicio_caido(capsys):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        libre = s.getsockname()[1]
    assert main(["status", "--puerto", str(libre)]) == 1
    err = capsys.readouterr().err
    assert "cassette-fm no está corriendo" in err and "cassette start" in err


def test_error_de_api(servicio, capsys):
    servicio.radio.error = EstacionInexistente("la estación 'x' no existe")
    assert main(["tune", "x", "--puerto", servicio.puerto]) == 1
    assert "la estación 'x' no existe" in capsys.readouterr().err


def test_error_de_mpv_no_se_confunde_con_servicio_caido(servicio, capsys):
    servicio.radio.error = ErrorMpv("mpv no respondió a 'loadfile'")
    assert main(["next", "--puerto", servicio.puerto]) == 1
    err = capsys.readouterr().err
    assert "mpv no respondió" in err and "no está corriendo" not in err


def test_servicio_que_corta_sin_responder(capsys):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)

    def aceptar_y_cortar():
        c, _ = srv.accept()
        c.recv(4096)
        c.close()

    threading.Thread(target=aceptar_y_cortar, daemon=True).start()
    assert main(["status", "--puerto", str(srv.getsockname()[1])]) == 1
    err = capsys.readouterr().err
    srv.close()
    assert "no está corriendo" not in err and "cortó" in err


def test_config_invalida_da_mensaje_y_codigo_1(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "cassette-fm").mkdir()
    (tmp_path / "cassette-fm" / "config.toml").write_text('puerto = "x"\n')
    assert main(["status"]) == 1
    assert "config.toml" in capsys.readouterr().err


def test_dj_estado_apagado(servicio, capsys):
    assert main(["dj", "estado", "--puerto", servicio.puerto]) == 0
    assert capsys.readouterr().out.strip() == "DJ apagado"


def test_dj_estado_con_intervenciones(servicio, capsys):
    servicio.radio.dj = {"activo": True, "hablando": True, "desfase_segundos": 0.4, "intervenciones": [
        {"estacion": "Lentos", "inicio": 5.0, "duracion": 9.8, "texto": "(clip de prueba)", "en_segundos": 312.0}]}
    assert main(["dj", "estado", "--puerto", servicio.puerto]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "DJ activo · habla: sí · desfase: 0.4 s",
        "  Lentos · en 312 s · 9.8 s · (clip de prueba)"]


def test_dj_estado_sin_desfase_medido(servicio, capsys):
    servicio.radio.dj = {"activo": True, "hablando": False, "desfase_segundos": None, "intervenciones": []}
    main(["dj", "estado", "--puerto", servicio.puerto])
    assert capsys.readouterr().out.strip() == "DJ activo · habla: no · desfase: —"


def test_dj_probar_imprime_cuando_hablara(servicio, capsys):
    assert main(["dj", "probar", "--puerto", servicio.puerto]) == 0
    assert capsys.readouterr().out.strip() == (
        "El DJ va a hablar en 25 s, justo después de que arranque «Daddy Yankee - Gasolina» en Regueton 2000.")
    assert servicio.radio.llamadas == [("dj_probar", (), {"audio": None, "en_segundos": 20.0})]


def test_dj_probar_con_audio_manda_ruta_absoluta(servicio, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert main(["dj", "probar", "--audio", "clip.wav", "--en", "45", "--puerto", servicio.puerto]) == 0
    (llamada,) = servicio.radio.llamadas
    assert str(llamada[2]["audio"]) == str(tmp_path / "clip.wav") and llamada[2]["en_segundos"] == 45.0


def test_dj_probar_error_de_la_api_da_codigo_1(servicio, capsys):
    from cassette_fm.radio import DJInactivo
    servicio.radio.error = DJInactivo("apagado")
    assert main(["dj", "probar", "--puerto", servicio.puerto]) == 1
    assert "activo = true" in capsys.readouterr().err


def test_dj_pedir_imprime_cuando_hablara(servicio, capsys):
    assert main(["dj", "pedir", "--en", "30", "--puerto", servicio.puerto]) == 0
    assert capsys.readouterr().out.strip() == (
        "Se le pidió una intervención al servicio DJ para «Daddy Yankee - Gasolina» en Regueton 2000: "
        "va a hablar en 31 s si está lista a tiempo.")
    assert servicio.radio.llamadas == [("dj_pedir", (), {"en_segundos": 30.0})]


def test_dj_pedir_por_defecto_20_segundos(servicio):
    assert main(["dj", "pedir", "--puerto", servicio.puerto]) == 0
    assert servicio.radio.llamadas[0][2] == {"en_segundos": 20.0}


def test_dj_pedir_error_de_la_api_da_codigo_1(servicio, capsys):
    from cassette_fm.radio import DJInactivo
    servicio.radio.error = DJInactivo("sin planificador")
    assert main(["dj", "pedir", "--puerto", servicio.puerto]) == 1
    assert "url" in capsys.readouterr().err


def test_dj_estado_muestra_el_servicio_y_el_pedido_en_curso(servicio, capsys):
    servicio.radio.dj = {"activo": True, "hablando": False, "desfase_segundos": None, "intervenciones": [],
                         "planificador": {"estacion": "Lentos", "servicio": "no responde",
                                          "error": "el servicio DJ no responde en http://x",
                                          "proximo_intento_en": 12.4,
                                          "en_curso": {"id": "x", "estacion": "Lentos", "estado": "trabajando",
                                                       "en_segundos": 80.0}}}
    main(["dj", "estado", "--puerto", servicio.puerto])
    assert capsys.readouterr().out.splitlines() == [
        "DJ activo · habla: no · desfase: —",
        "servicio DJ: no responde (el servicio DJ no responde en http://x) · reintento en 12 s",
        "pedido en curso: Lentos (trabajando)"]
    servicio.radio.dj["planificador"].update(servicio="ok", error=None, proximo_intento_en=None, en_curso=None)
    main(["dj", "estado", "--puerto", servicio.puerto])
    assert capsys.readouterr().out.splitlines()[1:] == ["servicio DJ: ok"]


def test_dj_estado_sin_planificador_no_agrega_lineas(servicio, capsys):
    servicio.radio.dj = {"activo": True, "hablando": False, "desfase_segundos": None, "intervenciones": [],
                         "planificador": None}
    main(["dj", "estado", "--puerto", servicio.puerto])
    assert capsys.readouterr().out.splitlines() == ["DJ activo · habla: no · desfase: —"]


def test_dj_modo_imprime_el_estado(servicio, capsys):
    assert main(["dj", "modo", "--puerto", servicio.puerto]) == 0
    assert capsys.readouterr().out.strip() == "Modo del DJ: plantillas."
    servicio.radio.modo_actual = "llm"
    assert main(["dj", "modo", "--puerto", servicio.puerto]) == 0
    assert capsys.readouterr().out.splitlines() == ["Modo del DJ: llm.",
                                                    "(vuelve a plantillas al reiniciar el servicio DJ)"]


def test_dj_modo_llm_avisa_si_el_llm_responde_o_no(servicio, capsys):
    assert main(["dj", "modo", "llm", "--puerto", servicio.puerto]) == 0
    assert capsys.readouterr().out.splitlines() == ["Modo del DJ: llm (el LLM responde).",
                                                    "(vuelve a plantillas al reiniciar el servicio DJ)"]
    servicio.radio.llm = "no responde"
    assert main(["dj", "modo", "llm", "--puerto", servicio.puerto]) == 0
    assert "¡el LLM no responde!" in capsys.readouterr().out


def test_dj_modo_plantillas(servicio, capsys):
    assert main(["dj", "modo", "plantillas", "--puerto", servicio.puerto]) == 0
    assert capsys.readouterr().out.strip() == "Modo del DJ: plantillas."
    assert servicio.radio.llamadas[-1] == ("dj_modo", (), {"nuevo": "plantillas"})


def test_dj_modo_apagado_explica_como_prenderlo(servicio, capsys):
    assert main(["dj", "modo", "apagado", "--puerto", servicio.puerto]) == 0
    salida = capsys.readouterr().out
    assert salida.startswith("Modo del DJ: apagado.") and "cassette dj modo plantillas" in salida
    assert servicio.radio.llamadas[-1] == ("dj_modo", (), {"nuevo": "apagado"})


def test_dj_estado_con_el_dj_apagado_lo_dice(servicio, capsys):
    servicio.radio.dj = {"activo": True, "hablando": False, "desfase_segundos": None, "intervenciones": [],
                         "planificador": {"estacion": "Lentos", "servicio": "ok", "error": None, "apagado": True,
                                          "proximo_intento_en": None, "en_curso": None}}
    main(["dj", "estado", "--puerto", servicio.puerto])
    assert capsys.readouterr().out.splitlines()[1:] == [
        "locutor apagado (para prenderlo: cassette dj modo plantillas o llm)"]


def test_dj_modo_error_de_la_api_da_codigo_1(servicio, capsys):
    from cassette_fm.radio import DJInactivo
    servicio.radio.error = DJInactivo("sin planificador")
    assert main(["dj", "modo", "llm", "--puerto", servicio.puerto]) == 1
    assert "url" in capsys.readouterr().err


def test_dj_modo_argumento_invalido(servicio):
    with pytest.raises(SystemExit):
        main(["dj", "modo", "otro", "--puerto", servicio.puerto])


def test_dj_modo_llm_avisa_si_falta_el_modelo(servicio, capsys):
    servicio.radio.llm = "falta el modelo"
    assert main(["dj", "modo", "llm", "--puerto", servicio.puerto]) == 0
    salida = capsys.readouterr().out
    assert "no está descargado" in salida and "instalar-llm.sh" in salida


def test_serve_con_estaciones_json_roto_sale_con_1(tmp_path, monkeypatch, capsys):
    from cassette_fm import config, servicio
    from cassette_fm.config import ErrorConfig, Rutas
    monkeypatch.setattr(config, "rutas", lambda: Rutas(tmp_path / "c.toml", tmp_path / "e.json",
                                                         tmp_path / "d.json", tmp_path))

    def roto(*a, **k):
        raise ErrorConfig("/x/estaciones.json: línea 3, columna 1: Expecting value")
    monkeypatch.setattr(servicio, "servir", roto)
    assert main(["serve"]) == 1
    assert "estaciones.json: línea 3" in capsys.readouterr().err


def _rutas_tmp(monkeypatch, tmp_path):
    from cassette_fm import config
    from cassette_fm.config import Rutas
    r = Rutas(tmp_path / "c.toml", tmp_path / "s" / "e.json", tmp_path / "ca" / "d.json", tmp_path)
    monkeypatch.setattr(config, "rutas", lambda: r)
    return r


def test_spotify_login_ok(tmp_path, monkeypatch, capsys):
    from cassette_fm.spotify import sesion
    r = _rutas_tmp(monkeypatch, tmp_path)
    llamado = {}
    monkeypatch.setattr(sesion, "login", lambda s, cfg, **kw: llamado.update(archivo=s._archivo, cfg=cfg))
    assert main(["spotify", "login"]) == 0
    assert llamado["archivo"] == r.spotify_token and "Listo" in capsys.readouterr().out


def test_spotify_login_con_error_sale_con_1(tmp_path, monkeypatch, capsys):
    from cassette_fm.spotify import sesion
    _rutas_tmp(monkeypatch, tmp_path)

    def falla(*a, **kw):
        raise sesion.ErrorSesion("cancelaste el permiso en Spotify (access_denied)")
    monkeypatch.setattr(sesion, "login", falla)
    assert main(["spotify", "login"]) == 1
    assert "cancelaste" in capsys.readouterr().err


def test_spotify_estado_muestra_sesion_y_emisoras(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r = _rutas_tmp(monkeypatch, tmp_path)
    r.config.write_text(f'[spotify]\napi_url = "{servidor_http.url}/v1"\n')
    r.spotify_token.parent.mkdir(parents=True, exist_ok=True)
    r.spotify_token.write_text(_json.dumps({"access_token": "A", "refresh_token": "R", "expira": 9e18}))
    r.emisoras.write_text(_json.dumps([{"nombre": "Sing", "fuente": {"spotify": "spotify:playlist:4iHcTVQbU4QvIJV5Xao0fs"}},
                                       {"nombre": "Local", "fuente": {"carpeta": "/m"}}]))
    servidor_http.responder("/v1/me", {"display_name": "Matimed", "product": "premium"})
    servidor_http.responder("/v1/playlists/4iHcTVQbU4QvIJV5Xao0fs/items", {"items": [
        {"is_local": False, "item": {"type": "track", "uri": "spotify:track:44AyOl4qVkzS48vBsbNXaC", "name": "T",
                                     "duration_ms": 1000, "artists": [{"name": "A"}]}}], "next": None})
    servidor_http.responder("/v1/playlists/4iHcTVQbU4QvIJV5Xao0fs", {"snapshot_id": "S", "name": "Sing"})
    assert main(["spotify", "estado"]) == 0
    salida = capsys.readouterr().out
    assert "Matimed (premium)" in salida and "«Sing»: 1 temas (playlist «Sing»)" in salida and "Local" not in salida


def test_spotify_estado_sin_sesion_sale_con_1(tmp_path, monkeypatch, capsys):
    _rutas_tmp(monkeypatch, tmp_path)
    assert main(["spotify", "estado"]) == 1
    assert "cassette spotify login" in capsys.readouterr().err


def test_rescan_espera_mas_que_los_demas_comandos(monkeypatch):
    from cassette_fm import cli
    vistos = []
    monkeypatch.setattr(cli, "_llamar", lambda puerto, metodo, ruta, cuerpo=None, timeout=10: vistos.append(
        (ruta, timeout)) or {"encendida": False, "estacion": None, "volumen": 0, "estaciones": []})
    main(["rescan"])
    main(["next"])
    assert vistos[0] == ("/rescan", 120) and vistos[1][1] == 10


def test_status_muestra_spotify():
    from cassette_fm.cli import _linea_estado
    base = {"encendida": True, "estacion": "Sing", "pista": "A - T", "volumen": 70}
    assert "Spotify" in _linea_estado({**base, "fuente": "spotify"})
    assert "Spotify" not in _linea_estado({**base, "fuente": "carpeta"})


def _soloist_falso_ws(eventos):
    import json as _json
    import socket
    import threading
    from websockets.sync.server import serve

    def atender(ws):
        for crudo in ws:
            if _json.loads(crudo).get("command") == "get_auth_state":
                ws.send(_json.dumps(eventos))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        puerto = s.getsockname()[1]
    srv = serve(atender, "127.0.0.1", puerto)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"ws://127.0.0.1:{puerto}"


def _bin_falso(tmp_path, fecha="20261113"):
    b = tmp_path / "soloist"
    b.write_text(f"#!/bin/sh\necho 'soloist 1.3.10.71 build 1794592912 ({fecha}) (g19412df6ea) (linux/x86_64)'\n")
    b.chmod(0o755)
    return b


def test_spotify_estado_muestra_soloist_y_los_dias_que_le_quedan(tmp_path, monkeypatch, capsys):
    import datetime
    from cassette_fm import cli
    r = _rutas_tmp(monkeypatch, tmp_path)
    srv, url = _soloist_falso_ws({"type": "auth_state", "logged_in": True, "is_active": False,
                                  "device_name": "cassette-fm"})
    r.config.write_text(f'[spotify]\nsoloist_ws = "{url}"\nsoloist_bin = "{_bin_falso(tmp_path)}"\n')
    monkeypatch.setattr(cli, "_hoy", lambda: datetime.date(2026, 11, 14))
    try:
        main(["spotify", "estado"])
    finally:
        srv.shutdown()
    salida = capsys.readouterr().out
    assert "Soloist: corriendo · sesión: sí · activo: no" in salida
    assert "build 20261113: vence en 89 días" in salida and "⚠" not in salida


def test_spotify_estado_avisa_si_soloist_esta_por_vencer_o_no_responde(tmp_path, monkeypatch, capsys):
    import datetime
    from cassette_fm import cli
    r = _rutas_tmp(monkeypatch, tmp_path)
    r.config.write_text(f'[spotify]\nsoloist_ws = "ws://127.0.0.1:9"\nsoloist_bin = "{_bin_falso(tmp_path)}"\n')
    monkeypatch.setattr(cli, "_hoy", lambda: datetime.date(2027, 2, 1))
    main(["spotify", "estado"])
    salida = capsys.readouterr().out
    assert "Soloist: no responde" in salida
    assert "⚠ Soloist vence en 10 días" in salida and "actualizar-soloist.sh" in salida


def test_spotify_estado_sin_soloist_instalado(tmp_path, monkeypatch, capsys):
    r = _rutas_tmp(monkeypatch, tmp_path)
    r.config.write_text(f'[spotify]\nsoloist_ws = "ws://127.0.0.1:9"\nsoloist_bin = "{tmp_path / "no-esta"}"\n')
    main(["spotify", "estado"])
    assert "no está instalado" in capsys.readouterr().out


# --- cassette nueva ---

PLAYLIST_NUEVA = "https://open.spotify.com/playlist/4iHcTVQbU4QvIJV5Xao0fs?si=abc"
TEMA = {"is_local": False, "item": {"type": "track", "uri": "spotify:track:44AyOl4qVkzS48vBsbNXaC", "name": "T",
                                    "duration_ms": 200000, "artists": [{"name": "A"}]}}
HAPPY = [{"nombre": "Happy Eighties", "fuente": {"spotify": "spotify:playlist:63xdHPD31lRpaR31ZzRcgc"},
          "dj": {"idioma": "en", "voz": "puck"}}]


def _nueva(monkeypatch, tmp_path, servidor_http, items=(TEMA,), codigo=200, llamar=None):
    """Entorno de `cassette nueva`: config con la API falsa, sesión, una emisora (voz puck), alias puck y sarah, y
    el servicio reemplazado por `llamar` (por defecto anota las rutas)."""
    import json as _json
    from cassette_fm import cli
    r = _rutas_tmp(monkeypatch, tmp_path)
    r.config.write_text(f'[spotify]\napi_url = "{servidor_http.url}/v1"\n')
    r.spotify_token.parent.mkdir(parents=True, exist_ok=True)
    r.spotify_token.write_text(_json.dumps({"access_token": "A", "refresh_token": "R", "expira": 9e18}))
    r.emisoras.write_text(_json.dumps(HAPPY))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    (tmp_path / "xdg" / "cassette-dj").mkdir(parents=True)
    (tmp_path / "xdg" / "cassette-dj" / "config.toml").write_text('[voces]\npuck = "am_puck"\nsarah = "af_sarah"\n')
    servidor_http.responder("/v1/playlists/4iHcTVQbU4QvIJV5Xao0fs/items",
                            {"items": list(items), "next": None} if codigo == 200
                            else {"error": {"status": codigo, "message": "Forbidden"}}, codigo)
    servidor_http.responder("/v1/playlists/4iHcTVQbU4QvIJV5Xao0fs", {"snapshot_id": "S", "name": "Synth"})
    rutas = []

    def anotar(puerto, metodo, ruta, cuerpo=None, timeout=10):
        rutas.append((ruta, cuerpo))
        return {"encendida": True, "estacion": "Synthwave F.M.", "pista": None, "volumen": 60, "fuente": "spotify"}
    monkeypatch.setattr(cli, "_llamar", llamar or anotar)
    return r, rutas


def test_nueva_guarda_rescanea_y_sintoniza(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, rutas = _nueva(monkeypatch, tmp_path, servidor_http)
    assert main(["nueva", "Synthwave F.M.", PLAYLIST_NUEVA]) == 0
    assert _json.loads(r.emisoras.read_text())[-1] == {
        "nombre": "Synthwave F.M.", "fuente": {"spotify": PLAYLIST_NUEVA}, "dj": {"idioma": "en", "voz": "sarah"}}
    assert rutas == [("/rescan", None), ("/sintonizar", {"estacion": "Synthwave F.M."})]
    salida = capsys.readouterr().out
    assert "✓ Synthwave F.M. (1 temas) · DJ: sarah (en)" in salida and "▶ Synthwave F.M. · Spotify" in salida


def test_nueva_sin_estaciones_json_lo_crea(tmp_path, monkeypatch, capsys, servidor_http):
    """Sin carpetas en ~/Música la radio no crea `estaciones.json`: la primera emisora de Spotify lo crea."""
    import json as _json
    r, rutas = _nueva(monkeypatch, tmp_path, servidor_http)
    r.emisoras.unlink()
    assert main(["nueva", "Synthwave F.M.", PLAYLIST_NUEVA]) == 0
    guardadas = _json.loads(r.emisoras.read_text())
    assert [e["nombre"] for e in guardadas] == ["Synthwave F.M."]
    assert rutas[0] == ("/rescan", None)


def test_nueva_sin_voces_instaladas_crea_la_emisora_sin_dj(tmp_path, monkeypatch, capsys, servidor_http):
    """Sin cassette-dj (sin alias de voces) la emisora se crea igual, sin DJ."""
    import json as _json
    r, rutas = _nueva(monkeypatch, tmp_path, servidor_http)
    (tmp_path / "xdg" / "cassette-dj" / "config.toml").unlink()
    assert main(["nueva", "Synthwave F.M.", PLAYLIST_NUEVA]) == 0
    assert _json.loads(r.emisoras.read_text())[-1] == {"nombre": "Synthwave F.M.", "fuente": {"spotify": PLAYLIST_NUEVA}}
    assert "✓ Synthwave F.M. (1 temas) · sin DJ (no hay voces instaladas)" in capsys.readouterr().out


def test_nueva_sin_voces_pero_pidiendo_una_es_error(tmp_path, monkeypatch, capsys, servidor_http):
    r, rutas = _nueva(monkeypatch, tmp_path, servidor_http)
    (tmp_path / "xdg" / "cassette-dj" / "config.toml").unlink()
    antes = r.emisoras.read_text()
    assert main(["nueva", "--voz", "puck", "Synthwave F.M.", PLAYLIST_NUEVA]) == 1
    assert r.emisoras.read_text() == antes and rutas == []


def test_nueva_con_nombre_repetido_no_baja_nada(tmp_path, monkeypatch, capsys, servidor_http):
    r, rutas = _nueva(monkeypatch, tmp_path, servidor_http)
    antes = r.emisoras.read_text()
    assert main(["nueva", "happy eighties", PLAYLIST_NUEVA]) == 1
    assert "Happy Eighties" in capsys.readouterr().err
    assert servidor_http.pedidos == [] and rutas == [] and r.emisoras.read_text() == antes


def test_nueva_con_link_que_no_es_playlist(tmp_path, monkeypatch, capsys, servidor_http):
    _nueva(monkeypatch, tmp_path, servidor_http)
    assert main(["nueva", "X", "https://open.spotify.com/album/4iHcTVQbU4QvIJV5Xao0fs"]) == 1
    assert "playlist" in capsys.readouterr().err and servidor_http.pedidos == []


def _carpeta_de_musica(tmp_path, nombre="Rock", temas=2):
    carpeta = tmp_path / "musica" / nombre
    (carpeta / "Disco").mkdir(parents=True)
    for i in range(temas):
        (carpeta / ("Disco" if i % 2 else ".") / f"tema{i}.mp3").write_bytes(b"x")
    (carpeta / "tapa.jpg").write_bytes(b"x")
    return carpeta


def test_nueva_de_una_carpeta_la_guarda_con_su_ruta_y_no_toca_spotify(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, rutas = _nueva(monkeypatch, tmp_path, servidor_http)
    carpeta = _carpeta_de_musica(tmp_path)
    assert main(["nueva", "Rock Nacional", str(carpeta)]) == 0
    assert _json.loads(r.emisoras.read_text())[-1] == {
        "nombre": "Rock Nacional", "fuente": {"carpeta": str(carpeta)}, "dj": {"idioma": "en", "voz": "sarah"}}
    assert rutas == [("/rescan", None), ("/sintonizar", {"estacion": "Rock Nacional"})]
    assert "✓ Rock Nacional (2 temas) · DJ: sarah (en)" in capsys.readouterr().out
    assert servidor_http.pedidos == []


def test_nueva_de_una_carpeta_con_icono_y_voz(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, _ = _nueva(monkeypatch, tmp_path, servidor_http)
    logo = tmp_path / "logo.png"
    logo.write_bytes(b"png")
    assert main(["nueva", "Rock", str(_carpeta_de_musica(tmp_path)), "--voz", "puck", "--icono", str(logo)]) == 0
    guardada = _json.loads(r.emisoras.read_text())[-1]
    assert guardada["dj"] == {"idioma": "en", "voz": "puck"} and guardada["icono"] == "iconos/logo.png"


def test_nueva_sin_peticiones_las_desactiva(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, _ = _nueva(monkeypatch, tmp_path, servidor_http)
    assert main(["nueva", "Rock", str(_carpeta_de_musica(tmp_path)), "--sin-peticiones"]) == 0
    assert _json.loads(r.emisoras.read_text())[-1]["peticiones"] is False


def test_nueva_por_defecto_acepta_peticiones(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, _ = _nueva(monkeypatch, tmp_path, servidor_http)
    assert main(["nueva", "Rock", str(_carpeta_de_musica(tmp_path))]) == 0
    assert "peticiones" not in _json.loads(r.emisoras.read_text())[-1]


def test_peticiones_cambia_el_json_y_pide_el_rescan(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, rutas = _nueva(monkeypatch, tmp_path, servidor_http)
    assert main(["peticiones", "happy EIGHTIES", "no"]) == 0
    assert _json.loads(r.emisoras.read_text())[0]["peticiones"] is False
    assert rutas == [("/rescan", None)]
    assert '"Happy Eighties": peticiones del público desactivadas' in capsys.readouterr().out
    assert main(["peticiones", "Happy Eighties", "si"]) == 0
    assert _json.loads(r.emisoras.read_text())[0]["peticiones"] is True
    assert '"Happy Eighties": peticiones del público activadas' in capsys.readouterr().out
    assert _json.loads(r.emisoras.read_text())[0]["dj"] == {"idioma": "en", "voz": "puck"}      # lo demás no se toca


def test_peticiones_con_una_emisora_que_no_existe_o_un_valor_raro(tmp_path, monkeypatch, capsys, servidor_http):
    r, _ = _nueva(monkeypatch, tmp_path, servidor_http)
    antes = r.emisoras.read_text()
    assert main(["peticiones", "Nada", "no"]) == 1
    assert "no hay ninguna emisora" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["peticiones", "Happy Eighties", "quizás"])
    assert r.emisoras.read_text() == antes


def test_nueva_de_una_carpeta_con_tilde_la_guarda_absoluta(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, _ = _nueva(monkeypatch, tmp_path, servidor_http)
    carpeta = _carpeta_de_musica(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert main(["nueva", "Rock", "~/musica/Rock"]) == 0
    assert _json.loads(r.emisoras.read_text())[-1]["fuente"] == {"carpeta": str(carpeta)}


def test_nueva_de_una_carpeta_sin_musica_no_guarda(tmp_path, monkeypatch, capsys, servidor_http):
    r, rutas = _nueva(monkeypatch, tmp_path, servidor_http)
    antes = r.emisoras.read_text()
    vacia = tmp_path / "vacia"
    vacia.mkdir()
    assert main(["nueva", "X", str(vacia)]) == 1
    assert "no tiene música" in capsys.readouterr().err and r.emisoras.read_text() == antes and rutas == []


def test_nueva_de_una_ruta_que_no_existe_no_guarda(tmp_path, monkeypatch, capsys, servidor_http):
    r, rutas = _nueva(monkeypatch, tmp_path, servidor_http)
    antes = r.emisoras.read_text()
    assert main(["nueva", "X", str(tmp_path / "no-existe")]) == 1
    assert "ni una carpeta" in capsys.readouterr().err and r.emisoras.read_text() == antes and rutas == []


def test_nueva_de_una_carpeta_que_ya_usa_otra_emisora_avisa_y_la_crea(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, _ = _nueva(monkeypatch, tmp_path, servidor_http)
    carpeta = _carpeta_de_musica(tmp_path)
    r.emisoras.write_text(_json.dumps(HAPPY + [{"nombre": "Vieja", "fuente": {"carpeta": str(carpeta)}}]))
    assert main(["nueva", "Rock", str(carpeta)]) == 0
    assert "«Vieja» ya usa esta carpeta" in capsys.readouterr().out
    assert [e["nombre"] for e in _json.loads(r.emisoras.read_text())] == ["Happy Eighties", "Vieja", "Rock"]


def test_nueva_de_una_carpeta_sin_voces_instaladas_va_sin_dj(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, _ = _nueva(monkeypatch, tmp_path, servidor_http)
    (tmp_path / "xdg" / "cassette-dj" / "config.toml").write_text("")
    assert main(["nueva", "Rock", str(_carpeta_de_musica(tmp_path))]) == 0
    assert "dj" not in _json.loads(r.emisoras.read_text())[-1]
    assert "sin DJ" in capsys.readouterr().out


def test_nueva_con_playlist_ajena_no_guarda(tmp_path, monkeypatch, capsys, servidor_http):
    r, rutas = _nueva(monkeypatch, tmp_path, servidor_http, codigo=403)
    antes = r.emisoras.read_text()
    assert main(["nueva", "X", PLAYLIST_NUEVA]) == 1
    assert "no es tuya" in capsys.readouterr().err and r.emisoras.read_text() == antes and rutas == []


def test_nueva_con_playlist_vacia_no_guarda(tmp_path, monkeypatch, capsys, servidor_http):
    r, rutas = _nueva(monkeypatch, tmp_path, servidor_http, items=())
    antes = r.emisoras.read_text()
    assert main(["nueva", "X", PLAYLIST_NUEVA]) == 1
    assert "vacía" in capsys.readouterr().err and r.emisoras.read_text() == antes and rutas == []


def test_nueva_con_voz_e_idioma_que_no_coinciden(tmp_path, monkeypatch, capsys, servidor_http):
    r, _ = _nueva(monkeypatch, tmp_path, servidor_http)
    assert main(["nueva", "X", PLAYLIST_NUEVA, "--voz", "sarah", "--idioma", "es"]) == 1
    assert "sarah" in capsys.readouterr().err and servidor_http.pedidos == []


def test_nueva_con_el_servicio_caido_queda_guardada(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    from cassette_fm import cli

    def caido(*a, **kw):
        raise cli._ServicioCaido("cassette-fm no está corriendo. Arrancalo con: systemctl --user start cassette-fm")
    r, _ = _nueva(monkeypatch, tmp_path, servidor_http, llamar=caido)
    assert main(["nueva", "Synthwave F.M.", PLAYLIST_NUEVA]) == 0
    assert _json.loads(r.emisoras.read_text())[-1]["nombre"] == "Synthwave F.M."
    assert "cuando arranque" in capsys.readouterr().out


def test_nueva_que_la_radio_no_puede_sintonizar_lo_dice(tmp_path, monkeypatch, capsys, servidor_http):
    from cassette_fm import cli

    def sin_emisora(puerto, metodo, ruta, cuerpo=None, timeout=10):
        if ruta == "/sintonizar":
            raise cli._ErrorCli("no existe la estación «Synthwave F.M.»")
        return {}
    _nueva(monkeypatch, tmp_path, servidor_http, llamar=sin_emisora)
    assert main(["nueva", "Synthwave F.M.", PLAYLIST_NUEVA]) == 1
    salida = capsys.readouterr()
    assert "no existe la estación" in salida.err and "cuando arranque" not in salida.out + salida.err


def test_nueva_con_una_voz_cruda_mal_escrita_no_guarda(tmp_path, monkeypatch, capsys, servidor_http):
    r, rutas = _nueva(monkeypatch, tmp_path, servidor_http)
    antes = r.emisoras.read_text()
    assert main(["nueva", "X", PLAYLIST_NUEVA, "--voz", "af_sarah "]) == 1     # la radio no arrancaría con esto
    assert "voz" in capsys.readouterr().err
    assert servidor_http.pedidos == [] and rutas == [] and r.emisoras.read_text() == antes


def test_nueva_con_otra_emisora_invalida_no_baja_ni_guarda(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, rutas = _nueva(monkeypatch, tmp_path, servidor_http)
    r.emisoras.write_text(_json.dumps([{**HAPPY[0], "dj": {"idioma": "fr", "voz": "puck"}}]))
    antes = r.emisoras.read_text()
    assert main(["nueva", "X", PLAYLIST_NUEVA]) == 1
    assert "idioma" in capsys.readouterr().err
    assert servidor_http.pedidos == [] and rutas == [] and r.emisoras.read_text() == antes


def test_nueva_con_un_rescan_que_falla_lo_dice(tmp_path, monkeypatch, capsys, servidor_http):
    from cassette_fm import cli

    def rescan_roto(puerto, metodo, ruta, cuerpo=None, timeout=10):
        raise cli._ErrorCli("estaciones.json: algo anda mal")
    _nueva(monkeypatch, tmp_path, servidor_http, llamar=rescan_roto)
    assert main(["nueva", "Synthwave F.M.", PLAYLIST_NUEVA]) == 1
    salida = capsys.readouterr()
    assert "algo anda mal" in salida.err and "cuando arranque" not in salida.out + salida.err


def test_voces_json_para_el_applet(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    _nueva(monkeypatch, tmp_path, servidor_http)
    assert main(["voces", "--json"]) == 0
    assert _json.loads(capsys.readouterr().out) == [
        {"alias": "puck", "voz": "am_puck", "idioma": "en", "emisoras": ["Happy Eighties"]},
        {"alias": "sarah", "voz": "af_sarah", "idioma": "en", "emisoras": []}]


def test_voces_sin_estaciones_json_lista_igual(tmp_path, monkeypatch, capsys, servidor_http):
    r, _ = _nueva(monkeypatch, tmp_path, servidor_http)
    r.emisoras.unlink()
    assert main(["voces"]) == 0
    salida = capsys.readouterr().out
    assert "puck" in salida and "am_puck" in salida and "sarah" in salida


def test_voces_sin_alias_dice_donde_se_definen(tmp_path, monkeypatch, capsys, servidor_http):
    _nueva(monkeypatch, tmp_path, servidor_http)
    (tmp_path / "xdg" / "cassette-dj" / "config.toml").write_text("")
    assert main(["voces"]) == 0
    assert "[voces]" in capsys.readouterr().out


def test_voces_con_la_config_del_dj_rota_da_un_error_legible(tmp_path, monkeypatch, capsys, servidor_http):
    _nueva(monkeypatch, tmp_path, servidor_http)
    (tmp_path / "xdg" / "cassette-dj" / "config.toml").write_text("[voces\n")
    assert main(["voces", "--json"]) == 1
    error = capsys.readouterr().err
    assert "config.toml" in error and "Traceback" not in error


def test_nueva_con_un_nombre_que_empieza_con_guion_despues_de_doble_guion(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, _ = _nueva(monkeypatch, tmp_path, servidor_http)
    assert main(["nueva", "--voz", "sarah", "--", "-80s-", PLAYLIST_NUEVA]) == 0      # como lo llama el applet
    assert _json.loads(r.emisoras.read_text())[-1]["nombre"] == "-80s-"


SING = {"nombre": "Sing", "fuente": {"spotify": "x"}, "dj": {"idioma": "es", "voz": "dora"}}


def _borrar(monkeypatch, tmp_path, servidor_http, respuesta="s", terminal=True):
    import json as _json
    r, rutas = _nueva(monkeypatch, tmp_path, servidor_http)
    r.emisoras.write_text(_json.dumps(HAPPY + [SING], ensure_ascii=False))
    monkeypatch.setattr("sys.stdin.isatty", lambda: terminal)
    monkeypatch.setattr("builtins.input", lambda texto: print(texto, end="") or respuesta)
    return r, rutas


def test_borrar_pregunta_borra_y_rescanea(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, rutas = _borrar(monkeypatch, tmp_path, servidor_http, respuesta="S")
    assert main(["borrar", "  sing "]) == 0
    assert _json.loads(r.emisoras.read_text()) == HAPPY
    salida = capsys.readouterr().out
    assert "¿Borro «Sing» (Spotify)? (s/N)" in salida and "✗ Sing · ya no está en estaciones.json" in salida
    assert [ruta for ruta, _ in rutas] == ["/rescan"]


def test_borrar_con_otra_respuesta_no_borra(tmp_path, monkeypatch, capsys, servidor_http):
    r, rutas = _borrar(monkeypatch, tmp_path, servidor_http, respuesta="n")
    antes = r.emisoras.read_text()
    assert main(["borrar", "Sing"]) == 1
    assert r.emisoras.read_text() == antes and "No se borró nada." in capsys.readouterr().out and rutas == []


def test_borrar_sin_terminal_pide_si(tmp_path, monkeypatch, capsys, servidor_http):
    r, rutas = _borrar(monkeypatch, tmp_path, servidor_http, terminal=False)
    antes = r.emisoras.read_text()
    assert main(["borrar", "Sing"]) == 1
    assert "--si" in capsys.readouterr().err and r.emisoras.read_text() == antes and rutas == []


def test_borrar_con_si_no_pregunta_y_puede_dejar_la_lista_vacia(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, _ = _borrar(monkeypatch, tmp_path, servidor_http)

    def no_preguntes(texto):
        raise AssertionError("no tenía que preguntar")
    monkeypatch.setattr("builtins.input", no_preguntes)
    assert main(["borrar", "--si", "Sing"]) == 0 and main(["borrar", "--si", "happy eighties"]) == 0
    assert _json.loads(r.emisoras.read_text()) == []


def test_borrar_una_que_no_existe_lista_las_que_hay(tmp_path, monkeypatch, capsys, servidor_http):
    _borrar(monkeypatch, tmp_path, servidor_http)
    assert main(["borrar", "Nada"]) == 1
    assert "Happy Eighties" in capsys.readouterr().err


def test_borrar_con_la_radio_apagada_lo_dice(tmp_path, monkeypatch, capsys, servidor_http):
    from cassette_fm import cli
    _borrar(monkeypatch, tmp_path, servidor_http)

    def caido(*a, **k):
        raise cli._ServicioCaido("cassette-fm no está corriendo")
    monkeypatch.setattr(cli, "_llamar", caido)
    assert main(["borrar", "--si", "Sing"]) == 0
    assert "La radio no está corriendo: el cambio se ve al prenderla." in capsys.readouterr().out


def _renombrar(monkeypatch, tmp_path, servidor_http, sonando=None):
    import json as _json
    from cassette_fm import cli
    r, _ = _nueva(monkeypatch, tmp_path, servidor_http)
    r.emisoras.write_text(_json.dumps(HAPPY + [SING], ensure_ascii=False))
    rutas = []

    def llamar(puerto, metodo, ruta, cuerpo=None, timeout=10):
        rutas.append((ruta, cuerpo))
        estacion = cuerpo["estacion"] if ruta == "/sintonizar" else (sonando or "Happy Eighties")
        return {"encendida": True, "estacion": estacion, "pista": None, "volumen": 60, "fuente": "spotify"}
    monkeypatch.setattr(cli, "_llamar", llamar)
    return r, rutas


def test_renombrar_cambia_solo_el_nombre(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, rutas = _renombrar(monkeypatch, tmp_path, servidor_http)
    assert main(["renombrar", " SING ", "Cantemos"]) == 0
    assert _json.loads(r.emisoras.read_text()) == HAPPY + [dict(SING, nombre="Cantemos")]
    assert "✎ Sing → Cantemos" in capsys.readouterr().out
    assert [ruta for ruta, _ in rutas] == ["/estado", "/rescan"]


def test_renombrar_la_que_suena_la_vuelve_a_sintonizar(tmp_path, monkeypatch, capsys, servidor_http):
    _, rutas = _renombrar(monkeypatch, tmp_path, servidor_http, sonando="Sing")
    assert main(["renombrar", "sing", "Cantemos"]) == 0
    assert rutas[-1] == ("/sintonizar", {"estacion": "Cantemos"})
    assert [ruta for ruta, _ in rutas] == ["/estado", "/rescan", "/sintonizar"]
    assert "▶ Cantemos" in capsys.readouterr().out


def test_renombrar_solo_las_mayusculas(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, _ = _renombrar(monkeypatch, tmp_path, servidor_http)
    assert main(["renombrar", "sing", "SING"]) == 0
    assert _json.loads(r.emisoras.read_text())[-1]["nombre"] == "SING"


def test_renombrar_igual_no_toca_nada(tmp_path, monkeypatch, capsys, servidor_http):
    r, rutas = _renombrar(monkeypatch, tmp_path, servidor_http)
    antes = r.emisoras.read_text()
    assert main(["renombrar", "sing", " Sing "]) == 0
    assert "«Sing» ya se llama así." in capsys.readouterr().out and r.emisoras.read_text() == antes and rutas == []


def test_renombrar_a_un_nombre_de_otra_emisora(tmp_path, monkeypatch, capsys, servidor_http):
    r, rutas = _renombrar(monkeypatch, tmp_path, servidor_http)
    antes = r.emisoras.read_text()
    assert main(["renombrar", "Sing", "happy eighties"]) == 1
    assert "Happy Eighties" in capsys.readouterr().err and r.emisoras.read_text() == antes and rutas == []


def test_renombrar_a_un_nombre_vacio(tmp_path, monkeypatch, capsys, servidor_http):
    r, rutas = _renombrar(monkeypatch, tmp_path, servidor_http)
    antes = r.emisoras.read_text()
    assert main(["renombrar", "Sing", "  "]) == 1
    assert r.emisoras.read_text() == antes and rutas == []


def test_renombrar_una_que_no_existe(tmp_path, monkeypatch, capsys, servidor_http):
    _renombrar(monkeypatch, tmp_path, servidor_http)
    assert main(["renombrar", "Nada", "X"]) == 1
    assert "Happy Eighties" in capsys.readouterr().err


def test_renombrar_con_la_radio_apagada(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    from cassette_fm import cli
    r, _ = _renombrar(monkeypatch, tmp_path, servidor_http)

    def caido(*a, **k):
        raise cli._ServicioCaido("cassette-fm no está corriendo")
    monkeypatch.setattr(cli, "_llamar", caido)
    assert main(["renombrar", "Sing", "Cantemos"]) == 0
    assert _json.loads(r.emisoras.read_text())[-1]["nombre"] == "Cantemos"
    assert "La radio no está corriendo: el cambio se ve al prenderla." in capsys.readouterr().out


def test_nueva_con_icono_lo_copia_y_lo_guarda(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, _ = _nueva(monkeypatch, tmp_path, servidor_http)
    logo = tmp_path / "Mis imágenes" / "synth.png"
    logo.parent.mkdir()
    logo.write_bytes(b"png")
    assert main(["nueva", "--icono", str(logo), "Synthwave F.M.", PLAYLIST_NUEVA]) == 0
    assert _json.loads(r.emisoras.read_text())[-1]["icono"] == "iconos/synth.png"
    assert (r.emisoras.parent / "iconos" / "synth.png").read_bytes() == b"png"


def test_nueva_con_un_icono_que_no_existe_no_guarda(tmp_path, monkeypatch, capsys, servidor_http):
    r, _ = _nueva(monkeypatch, tmp_path, servidor_http)
    antes = r.emisoras.read_text()
    assert main(["nueva", "--icono", str(tmp_path / "no.png"), "Synthwave F.M.", PLAYLIST_NUEVA]) == 1
    assert r.emisoras.read_text() == antes


def test_icono_pone_y_quitar_saca_sin_borrar_el_archivo(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, rutas = _borrar(monkeypatch, tmp_path, servidor_http)
    logo = tmp_path / "power.png"
    logo.write_bytes(b"png")
    assert main(["icono", "sing", str(logo)]) == 0
    assert _json.loads(r.emisoras.read_text())[-1]["icono"] == "iconos/power.png"
    assert "🖼 Sing · iconos/power.png" in capsys.readouterr().out
    assert main(["icono", "SING", "--quitar"]) == 0
    assert "icono" not in _json.loads(r.emisoras.read_text())[-1]
    assert "🖼 Sing · el de su playlist de Spotify (si tiene imagen)" in capsys.readouterr().out
    assert (r.emisoras.parent / "iconos" / "power.png").exists()
    assert [ruta for ruta, _ in rutas] == ["/rescan", "/rescan"]


def test_quitar_el_logo_de_una_emisora_de_carpeta_la_deja_sin_logo(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, _ = _borrar(monkeypatch, tmp_path, servidor_http)
    r.emisoras.write_text(_json.dumps([{"nombre": "Local", "fuente": {"carpeta": "/m"}, "icono": "iconos/x.png"}]))
    assert main(["icono", "local", "--quitar"]) == 0
    assert "🖼 Local · sin logo" in capsys.readouterr().out


def test_icono_sin_ruta_ni_quitar_es_error(tmp_path, monkeypatch, capsys, servidor_http):
    _borrar(monkeypatch, tmp_path, servidor_http)
    assert main(["icono", "Sing"]) == 1
    assert "--quitar" in capsys.readouterr().err


def test_icono_de_una_emisora_que_no_existe(tmp_path, monkeypatch, capsys, servidor_http):
    _borrar(monkeypatch, tmp_path, servidor_http)
    assert main(["icono", "Nada", "--quitar"]) == 1
    assert "Happy Eighties" in capsys.readouterr().err


def test_icono_con_la_radio_apagada(tmp_path, monkeypatch, capsys, servidor_http):
    from cassette_fm import cli
    _borrar(monkeypatch, tmp_path, servidor_http)

    def caido(*a, **k):
        raise cli._ServicioCaido("cassette-fm no está corriendo")
    monkeypatch.setattr(cli, "_llamar", caido)
    assert main(["icono", "Sing", "--quitar"]) == 0
    assert "La radio no está corriendo: el cambio se ve al prenderla." in capsys.readouterr().out


def _rutas_lan(tmp_path, monkeypatch, toml=""):
    from cassette_fm import config
    from cassette_fm.config import Rutas
    r = Rutas(tmp_path / "c" / "config.toml", tmp_path / "e.json", tmp_path / "d.json", tmp_path)
    r.config.parent.mkdir(parents=True)
    r.config.write_text(toml)
    monkeypatch.setattr(config, "rutas", lambda: r)
    return r


def test_cassette_lan_muestra_la_direccion_y_crea_la_clave(tmp_path, monkeypatch, capsys):
    from cassette_fm import lan_acceso
    r = _rutas_lan(tmp_path, monkeypatch, "[lan]\nactivo = true\n")
    monkeypatch.setattr(lan_acceso, "ip_tailscale", lambda *a, **k: "100.104.222.41")
    assert main(["lan"]) == 0
    salida = capsys.readouterr().out
    token = r.lan_token.read_text().strip()
    assert "http://100.104.222.41:8765" in salida and token in salida


def test_cassette_lan_regenerar_cambia_la_clave(tmp_path, monkeypatch, capsys):
    r = _rutas_lan(tmp_path, monkeypatch, "[lan]\nactivo = true\n")
    main(["lan"])
    viejo = r.lan_token.read_text().strip()
    capsys.readouterr()
    assert main(["lan", "regenerar"]) == 0
    nuevo = r.lan_token.read_text().strip()
    assert nuevo != viejo and nuevo in capsys.readouterr().out


def test_cassette_lan_con_lan_apagado_avisa_como_activarlo_y_igual_muestra_los_datos(tmp_path, monkeypatch, capsys):
    _rutas_lan(tmp_path, monkeypatch)
    assert main(["lan"]) == 0
    salida = capsys.readouterr().out
    assert "[lan]" in salida and "activo = true" in salida and "http://" in salida


from cassette_fm import cli  # noqa: E402


# --- cassette registrar / web / cuenta / admin ---

def _cuenta_falsa(monkeypatch):
    """Cambia las llamadas de `cuenta` por registros; nada toca la red ni el disco."""
    from cassette_fm import cuenta
    from cassette_fm.cuenta import CuentaLocal
    llamadas = []
    resultado = CuentaLocal(sitio="https://radio.example.com", usuario="mati", pc=1, publica=True)

    def anotar(nombre, devuelve=None):
        def f(*a, **k):
            llamadas.append((nombre, a, k))
            return devuelve
        return f

    monkeypatch.setattr(cuenta, "registrar", anotar("registrar", resultado))
    monkeypatch.setattr(cuenta, "asociar", anotar("asociar", resultado))
    monkeypatch.setattr(cuenta, "pedir_link_web", anotar("pedir_link_web", "https://radio.example.com/entrar/zzz"))
    monkeypatch.setattr(cuenta, "cerrar_sesiones", anotar("cerrar_sesiones"))
    monkeypatch.setattr(cuenta, "borrar", anotar("borrar"))
    monkeypatch.setattr(cuenta, "admin_listar", anotar("admin_listar", [
        {"usuario": "mati", "nombre": "Mati", "pcs": [{"id": 1, "nombre": "notebook", "publica": True}]}]))
    monkeypatch.setattr(cuenta, "admin_borrar", anotar("admin_borrar"))
    monkeypatch.setattr(cuenta, "admin_link", anotar("admin_link", "https://radio.example.com/asociar/ttt"))
    return llamadas


def _escribir_cuenta(r, publica=True):
    from cassette_fm import cuenta
    from cassette_fm.cuenta import CuentaLocal
    cuenta._guardar(r, CuentaLocal("https://radio.example.com", "mati", 1, publica), "tok-de-la-pc")


def test_registrar_pide_el_codigo_sin_eco(tmp_path, monkeypatch, capsys):
    import getpass
    _rutas_lan(tmp_path, monkeypatch)
    llamadas = _cuenta_falsa(monkeypatch)
    pedidos = []
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": pedidos.append(prompt) or "codigo-del-grupo")
    assert main(["registrar", "radio.example.com", "--usuario", "mati", "--nombre", "Mati", "--pc", "notebook"]) == 0
    assert len(pedidos) == 1                                          # el código se pidió con getpass
    (nombre, args, _), = llamadas
    assert nombre == "registrar" and args[:5] == ("radio.example.com", "codigo-del-grupo", "mati", "Mati", "notebook")
    salida = capsys.readouterr()
    assert "codigo-del-grupo" not in salida.out + salida.err and "mati" in salida.out


def test_registrar_anda_aunque_config_toml_tenga_la_nube_vieja(tmp_path, monkeypatch):
    import getpass
    _rutas_lan(tmp_path, monkeypatch, '[nube]\nactivo = true\nurl = "wss://relay.ejemplo.com"\n')
    llamadas = _cuenta_falsa(monkeypatch)
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "codigo")
    assert main(["registrar", "https://radio.example.com", "--usuario", "mati", "--nombre", "Mati"]) == 0
    assert llamadas[0][0] == "registrar"


def test_registrar_sin_usuario_lo_pregunta(tmp_path, monkeypatch):
    import getpass
    _rutas_lan(tmp_path, monkeypatch)
    llamadas = _cuenta_falsa(monkeypatch)
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "codigo")
    monkeypatch.setattr("builtins.input", lambda prompt="": "Mati")
    assert main(["registrar", "https://radio.example.com"]) == 0
    assert llamadas[0][1][2] == "mati" and llamadas[0][1][3] == "Mati"     # usuario en minúsculas, nombre tal cual


def test_registrar_con_cuenta_existente_se_niega(tmp_path, monkeypatch, capsys):
    r = _rutas_lan(tmp_path, monkeypatch)
    _escribir_cuenta(r)
    llamadas = _cuenta_falsa(monkeypatch)
    assert main(["registrar", "https://radio.example.com", "--usuario", "mati"]) == 1
    assert "cassette cuenta --borrar" in capsys.readouterr().err
    assert llamadas == []


def test_registrar_con_link_avisa_si_queda_receptor_y_hay_spotify(tmp_path, monkeypatch, capsys):
    from cassette_fm import cuenta
    from cassette_fm.cuenta import CuentaLocal
    r = _rutas_lan(tmp_path, monkeypatch)
    r.emisoras.write_text('[{"nombre": "Pop", "fuente": {"spotify": "37i9dQZF1DXcBWIGoYBM5M"}}]')
    llamadas = _cuenta_falsa(monkeypatch)
    monkeypatch.setattr(cuenta, "asociar", lambda *a, **k: CuentaLocal("https://radio.example.com", "mati", 2, False))
    assert main(["registrar", "--link", "https://radio.example.com/asociar/abc", "--pc", "escritorio"]) == 0
    assert "esta PC queda como receptor: sus emisoras no se publican" in capsys.readouterr().out


def test_registrar_con_link_que_publica_no_avisa(tmp_path, monkeypatch, capsys):
    r = _rutas_lan(tmp_path, monkeypatch)
    r.emisoras.write_text('[{"nombre": "Pop", "fuente": {"spotify": "37i9dQZF1DXcBWIGoYBM5M"}}]')
    _cuenta_falsa(monkeypatch)                                         # devuelve publica=True
    assert main(["registrar", "--link", "https://radio.example.com/asociar/abc"]) == 0
    assert "receptor" not in capsys.readouterr().out


def test_registrar_con_link_receptor_sin_spotify_no_avisa(tmp_path, monkeypatch, capsys):
    from cassette_fm import cuenta
    from cassette_fm.cuenta import CuentaLocal
    _rutas_lan(tmp_path, monkeypatch)
    _cuenta_falsa(monkeypatch)
    monkeypatch.setattr(cuenta, "asociar", lambda *a, **k: CuentaLocal("https://radio.example.com", "mati", 2, False))
    assert main(["registrar", "--link", "https://radio.example.com/asociar/abc"]) == 0
    assert "queda como receptor" not in capsys.readouterr().out


@pytest.mark.parametrize("argumentos", [["registrar", "https://radio.example.com", "--usuario", "mati", "--nombre", "M"],
                                        ["registrar", "--link", "https://radio.example.com/asociar/abc"]])
def test_registrar_dice_que_hay_que_reiniciar_el_servicio(tmp_path, monkeypatch, capsys, argumentos):
    """El servicio que ya corre no ve la cuenta nueva hasta reiniciarse (no se reinicia solo: lo hace la persona)."""
    import getpass
    _rutas_lan(tmp_path, monkeypatch)
    _cuenta_falsa(monkeypatch)
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "codigo")
    assert main(argumentos) == 0
    assert "systemctl --user restart cassette-fm" in capsys.readouterr().out


def test_registrar_sin_sitio_ni_link_es_error(tmp_path, monkeypatch, capsys):
    _rutas_lan(tmp_path, monkeypatch)
    _cuenta_falsa(monkeypatch)
    assert main(["registrar"]) == 1
    assert "sitio" in capsys.readouterr().err


def test_registrar_error_del_sitio_sale_con_1(tmp_path, monkeypatch, capsys):
    import getpass
    from cassette_fm import cuenta
    _rutas_lan(tmp_path, monkeypatch)
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "codigo")

    def falla(*a, **k):
        raise cuenta.ErrorCuenta("código del grupo incorrecto")
    monkeypatch.setattr(cuenta, "registrar", falla)
    assert main(["registrar", "https://radio.example.com", "--usuario", "mati", "--nombre", "Mati"]) == 1
    assert "código del grupo incorrecto" in capsys.readouterr().err


def test_web_muestra_el_link(tmp_path, monkeypatch, capsys):
    r = _rutas_lan(tmp_path, monkeypatch)
    _escribir_cuenta(r)
    _cuenta_falsa(monkeypatch)
    monkeypatch.setattr("shutil.which", lambda nombre: None)
    assert main(["web"]) == 0
    assert "https://radio.example.com/entrar/zzz" in capsys.readouterr().out


def test_web_muestra_el_qr_si_hay_qrencode(tmp_path, monkeypatch, capsys):
    r = _rutas_lan(tmp_path, monkeypatch)
    _escribir_cuenta(r)
    _cuenta_falsa(monkeypatch)
    monkeypatch.setattr("shutil.which", lambda nombre: "/usr/bin/qrencode" if nombre == "qrencode" else None)
    corridos = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: corridos.append((cmd, k)) or SimpleNamespace(returncode=0))
    assert main(["web"]) == 0
    (cmd, kwargs), = corridos
    assert cmd == ["qrencode", "-t", "ANSIUTF8"]                      # el link no va en la línea de comandos (se vería en `ps`)
    assert kwargs["input"] == "https://radio.example.com/entrar/zzz" and kwargs["text"] is True


def test_web_sin_cuenta_dice_como_registrarse(tmp_path, monkeypatch, capsys):
    _rutas_lan(tmp_path, monkeypatch)
    assert main(["web"]) == 1
    assert "cassette registrar" in capsys.readouterr().err


def test_cuenta_muestra_sitio_usuario_pcs_y_puente(tmp_path, monkeypatch, capsys):
    from cassette_fm import cuenta
    r = _rutas_lan(tmp_path, monkeypatch)
    _escribir_cuenta(r)
    monkeypatch.setattr(cuenta, "datos", lambda *a, **k: {
        "usuario": "mati", "nombre": "Mati", "pc": 1, "publica": True,
        "pcs": [{"id": 1, "nombre": "notebook", "publica": True}, {"id": 2, "nombre": "escritorio", "publica": False}]})
    monkeypatch.setattr(cli, "_llamar", lambda *a, **k: {"sitio": {"conectado": True}})
    assert main(["cuenta"]) == 0
    salida = capsys.readouterr().out
    assert "https://radio.example.com" in salida and "mati" in salida
    assert "notebook" in salida and "escritorio" in salida and "publica" in salida and "conectado" in salida
    assert "tok-de-la-pc" not in salida


@pytest.mark.parametrize("piezas, texto", [(True, "guarda las piezas"), (False, "no tiene almacenamiento de piezas"),
                                           (None, "no tiene almacenamiento de piezas")])
def test_cuenta_dice_si_el_sitio_tiene_piezas(tmp_path, monkeypatch, capsys, piezas, texto):
    from cassette_fm import cuenta
    r = _rutas_lan(tmp_path, monkeypatch)
    _escribir_cuenta(r)
    monkeypatch.setattr(cuenta, "datos", lambda *a, **k: {"usuario": "mati", "nombre": "Mati", "pc": 1,
                                                          "publica": True, "pcs": []})
    sitio = {"conectado": True} if piezas is None else {"conectado": True, "piezas": piezas}
    monkeypatch.setattr(cli, "_llamar", lambda *a, **k: {"sitio": sitio})
    assert main(["cuenta"]) == 0
    assert texto in capsys.readouterr().out


def test_cuenta_con_la_radio_parada_lo_dice(tmp_path, monkeypatch, capsys):
    from cassette_fm import cuenta
    r = _rutas_lan(tmp_path, monkeypatch)
    _escribir_cuenta(r)
    monkeypatch.setattr(cuenta, "datos", lambda *a, **k: {"usuario": "mati", "nombre": "Mati", "pc": 1,
                                                          "publica": True, "pcs": []})

    def caido(*a, **k):
        raise cli._ServicioCaido("cassette-fm no está corriendo")
    monkeypatch.setattr(cli, "_llamar", caido)
    assert main(["cuenta"]) == 0
    assert "no está corriendo" in capsys.readouterr().out


def test_cuenta_sin_cuenta(tmp_path, monkeypatch, capsys):
    _rutas_lan(tmp_path, monkeypatch)
    assert main(["cuenta"]) == 1
    assert "cassette registrar" in capsys.readouterr().err


def test_cuenta_cerrar_sesiones(tmp_path, monkeypatch, capsys):
    r = _rutas_lan(tmp_path, monkeypatch)
    _escribir_cuenta(r)
    llamadas = _cuenta_falsa(monkeypatch)
    assert main(["cuenta", "--cerrar-sesiones"]) == 0
    assert [n for n, *_ in llamadas] == ["cerrar_sesiones"]


def test_cuenta_borrar_pregunta_y_responde_no(tmp_path, monkeypatch, capsys):
    r = _rutas_lan(tmp_path, monkeypatch)
    _escribir_cuenta(r)
    llamadas = _cuenta_falsa(monkeypatch)
    monkeypatch.setattr("sys.stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    assert main(["cuenta", "--borrar"]) == 1
    assert llamadas == []
    monkeypatch.setattr("builtins.input", lambda prompt="": "s")
    assert main(["cuenta", "--borrar"]) == 0
    assert [n for n, *_ in llamadas] == ["borrar"]


def test_cuenta_borrar_sin_terminal_exige_si(tmp_path, monkeypatch, capsys):
    r = _rutas_lan(tmp_path, monkeypatch)
    _escribir_cuenta(r)
    llamadas = _cuenta_falsa(monkeypatch)
    monkeypatch.setattr("sys.stdin", SimpleNamespace(isatty=lambda: False))
    assert main(["cuenta", "--borrar"]) == 1
    assert "--si" in capsys.readouterr().err and llamadas == []
    assert main(["cuenta", "--borrar", "--si"]) == 0


def test_admin_listar_usa_getpass_y_no_muestra_la_clave(tmp_path, monkeypatch, capsys):
    import getpass
    _rutas_lan(tmp_path, monkeypatch)
    llamadas = _cuenta_falsa(monkeypatch)
    monkeypatch.delenv("CASSETTE_ADMIN", raising=False)
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": "clave-admin")
    assert main(["admin", "radio.example.com", "listar"]) == 0
    assert llamadas[0][1][:2] == ("radio.example.com", "clave-admin")
    salida = capsys.readouterr()
    assert "mati" in salida.out and "notebook" in salida.out and "clave-admin" not in salida.out + salida.err


def test_admin_clave_por_variable_de_entorno(tmp_path, monkeypatch):
    import getpass
    _rutas_lan(tmp_path, monkeypatch)
    llamadas = _cuenta_falsa(monkeypatch)
    monkeypatch.setenv("CASSETTE_ADMIN", "clave-del-entorno")
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": pytest.fail("no tenía que preguntar"))
    assert main(["admin", "https://radio.example.com", "borrar", "mati"]) == 0
    assert llamadas[0][0] == "admin_borrar" and llamadas[0][1][1:3] == ("clave-del-entorno", "mati")


def test_admin_link_muestra_el_link(tmp_path, monkeypatch, capsys):
    _rutas_lan(tmp_path, monkeypatch)
    _cuenta_falsa(monkeypatch)
    monkeypatch.setenv("CASSETTE_ADMIN", "clave")
    assert main(["admin", "https://radio.example.com", "link", "mati"]) == 0
    assert "https://radio.example.com/asociar/ttt" in capsys.readouterr().out


def test_admin_borrar_y_link_piden_usuario(tmp_path, monkeypatch):
    _rutas_lan(tmp_path, monkeypatch)
    with pytest.raises(SystemExit):
        main(["admin", "https://radio.example.com", "borrar"])


@pytest.mark.parametrize("comando", ["nube", "claves"])
def test_comandos_viejos_no_existen(comando):
    with pytest.raises(SystemExit) as e:
        main([comando])
    assert e.value.code == 2


# --- radio por oyentes: sin `off`, con `stop` y `start`, `on` que levanta el servicio ---

def test_off_ya_no_es_un_comando():
    with pytest.raises(SystemExit) as e:
        main(["off"])
    assert e.value.code == 2


class Ejecutor:
    """Hace de `systemctl` y `docker`: registra cada comando y responde como se le configure."""

    def __init__(self, no_instaladas=(), sin_docker=False, fallan=(), salida=""):
        self.llamadas = []
        self.no_instaladas, self.sin_docker, self.fallan, self.salida = no_instaladas, sin_docker, fallan, salida

    def __call__(self, argv):
        self.llamadas.append(list(argv))
        if argv[0] == "docker":
            return (127, "") if self.sin_docker else (0, self.salida)
        if argv[2] == "show":
            return 0, ("not-found\n" if argv[-1] in self.no_instaladas else "loaded\n")
        return (1, "") if argv[-1] in self.fallan else (0, self.salida)

    def acciones(self):
        return [a for a in self.llamadas if a[:3] in (["systemctl", "--user", "stop"], ["systemctl", "--user", "start"])
                or a[:2] in (["docker", "stop"], ["docker", "start"])]


def test_stop_detiene_en_orden_y_saltea_lo_que_no_existe(capsys):
    from cassette_fm import cli
    ejecutor = Ejecutor(no_instaladas=("cassette-dj",))
    assert cli.detener_servicios(ejecutor) == 0
    assert ejecutor.acciones() == [["systemctl", "--user", "stop", "cassette-soloist"],
                                   ["systemctl", "--user", "stop", "cassette-fm"],
                                   ["docker", "stop", "cassette-ollama"]]
    assert "· cassette-dj: no instalada" in capsys.readouterr().out


def test_stop_devuelve_1_si_una_unidad_existente_falla(capsys):
    from cassette_fm import cli
    assert cli.detener_servicios(Ejecutor(fallan=("cassette-fm",))) == 1
    assert "✗ cassette-fm" in capsys.readouterr().out


def test_start_levanta_en_orden_inverso():
    from cassette_fm import cli
    ejecutor = Ejecutor()
    assert cli.levantar_servicios(ejecutor) == 0
    assert ejecutor.acciones() == [["docker", "start", "cassette-ollama"],
                                   ["systemctl", "--user", "start", "cassette-dj"],
                                   ["systemctl", "--user", "start", "cassette-fm"],
                                   ["systemctl", "--user", "start", "cassette-soloist"]]


def test_stop_sin_docker_no_falla(capsys):
    from cassette_fm import cli
    ejecutor = Ejecutor(sin_docker=True)
    assert cli.detener_servicios(ejecutor) == 0
    assert ["docker", "stop", "cassette-ollama"] not in ejecutor.llamadas
    assert "cassette-ollama" in capsys.readouterr().out


def test_stop_y_start_no_imprimen_la_salida_capturada(capsys):
    from cassette_fm import cli
    cli.detener_servicios(Ejecutor(salida="CLAVE-SECRETA"))
    cli.levantar_servicios(Ejecutor(salida="CLAVE-SECRETA"))
    capturado = capsys.readouterr()
    assert "CLAVE-SECRETA" not in capturado.out + capturado.err


def test_stop_y_start_son_comandos_que_no_necesitan_el_servicio(monkeypatch):
    from cassette_fm import cli
    monkeypatch.setattr(cli, "detener_servicios", lambda *a, **k: 0)
    monkeypatch.setattr(cli, "levantar_servicios", lambda *a, **k: 3)
    assert main(["stop"]) == 0
    assert main(["start"]) == 3


def _estado_sonando():
    return {"encendida": True, "estacion": "A", "pista": None, "volumen": 50, "estaciones": ["A"]}


def test_on_con_el_servicio_caido_lo_levanta_y_reintenta(monkeypatch, capsys):
    from cassette_fm import cli
    pedidos, arranques = [], []

    def llamar_falso(puerto, metodo, ruta, cuerpo=None, timeout=10):
        pedidos.append(ruta)
        if len(pedidos) == 1:
            raise cli._ServicioCaido("cassette-fm no está corriendo. Arrancalo con: cassette start")
        return _estado_sonando()

    monkeypatch.setattr(cli, "_llamar", llamar_falso)
    monkeypatch.setattr(cli, "levantar_servicios", lambda *a, **k: arranques.append(1) or 0)
    monkeypatch.setattr(cli, "_esperar_servicio", lambda puerto, segundos=30.0: True)
    assert main(["on", "--puerto", "1"]) == 0
    assert pedidos == ["/encender", "/encender"] and arranques == [1]
    assert "▶ A" in capsys.readouterr().out


def test_on_si_el_servicio_no_levanta_da_el_error_de_siempre(monkeypatch, capsys):
    from cassette_fm import cli

    def llamar_falso(*a, **k):
        raise cli._ServicioCaido("cassette-fm no está corriendo. Arrancalo con: cassette start")

    monkeypatch.setattr(cli, "_llamar", llamar_falso)
    monkeypatch.setattr(cli, "levantar_servicios", lambda *a, **k: 0)
    monkeypatch.setattr(cli, "_esperar_servicio", lambda puerto, segundos=30.0: False)
    assert main(["on", "--puerto", "1"]) == 1
    assert "cassette-fm no está corriendo" in capsys.readouterr().err


def test_los_otros_comandos_con_el_servicio_caido_no_lo_levantan(monkeypatch, capsys):
    from cassette_fm import cli
    arranques = []

    def llamar_falso(*a, **k):
        raise cli._ServicioCaido("cassette-fm no está corriendo. Arrancalo con: cassette start")

    monkeypatch.setattr(cli, "_llamar", llamar_falso)
    monkeypatch.setattr(cli, "levantar_servicios", lambda *a, **k: arranques.append(1) or 0)
    assert main(["next", "--puerto", "1"]) == 1 and arranques == []


def test_status_fuera_del_aire_reemplaza_la_pista():
    from cassette_fm.cli import _linea_estado
    sonando = {"encendida": True, "estacion": "A", "pista": "Artista - Tema", "volumen": 70, "fuente": "carpeta"}
    assert _linea_estado(sonando | {"fuera_del_aire": True}) == "▶ A — fuera del aire (vol 70)"
    assert _linea_estado(sonando | {"fuera_del_aire": False}) == "▶ A — Artista - Tema (vol 70)"
    assert "fuera del aire" not in _linea_estado({"encendida": False, "volumen": 70, "fuera_del_aire": True})


def test_status_con_oyentes_y_dormida():
    from cassette_fm.cli import _linea_estado
    assert _linea_estado({"encendida": False, "volumen": 70, "oyentes": 0}) == "⏹ dormida (vol 70)"
    assert _linea_estado({"encendida": False, "volumen": 70}) == "⏹ apagada (vol 70)"
    sonando = {"encendida": True, "estacion": "A", "pista": None, "volumen": 70, "fuente": "carpeta"}
    assert _linea_estado(sonando | {"oyentes": 2}).endswith("(vol 70) · 2 oyentes")
    assert _linea_estado(sonando | {"oyentes": 1}).endswith("(vol 70) · 1 oyente")
    assert "oyente" not in _linea_estado(sonando)


def test_stop_y_start_de_la_instancia_de_desarrollo_no_tocan_la_de_siempre(monkeypatch):
    """Con CASSETTE_INSTANCIA=dev solo se manejan sus unidades: ni la radio de siempre, ni el DJ ni Ollama compartidos."""
    from cassette_fm import cli
    monkeypatch.setenv("CASSETTE_INSTANCIA", "dev")
    ejecutor = Ejecutor()
    assert cli.detener_servicios(ejecutor) == 0
    assert cli.levantar_servicios(ejecutor) == 0
    assert ejecutor.acciones() == [["systemctl", "--user", "stop", "cassette-soloist-dev"],
                                   ["systemctl", "--user", "stop", "cassette-fm-dev"],
                                   ["systemctl", "--user", "start", "cassette-fm-dev"],
                                   ["systemctl", "--user", "start", "cassette-soloist-dev"]]


CADENAS = {"cadenas": [
    {"usuario": "ana", "nombre": "Ana", "emisoras": [
        {"nombre": "Lentos", "icono": None, "oyentes": []},
        {"nombre": "Regueton 2000", "icono": None, "oyentes": [{"usuario": "caro", "nombre": "Caro"}]},
        {"nombre": "AC/DC", "icono": None, "oyentes": []}]},
    {"usuario": "juan", "nombre": "Juan", "emisoras": [
        {"nombre": "Rock", "icono": None, "oyentes": [{"usuario": "caro", "nombre": "Caro"},
                                                        {"usuario": "luis", "nombre": "Luis"}]}]}]}


@pytest.fixture
def con_cadenas(servicio, monkeypatch):
    """El servicio de siempre pero con `/api/cadenas` y `/api/sintonizar` (la forma del sitio)."""
    from cassette_fm import cli
    llamadas = []
    original = cli._llamar

    def llamar(puerto, metodo, ruta, cuerpo=None, timeout=10):
        if ruta == "/api/cadenas":
            return CADENAS
        if ruta == "/api/sintonizar":
            servicio.timeouts.append(timeout)
            llamadas.append(cuerpo)
            return {"encendida": True, "estacion": cuerpo["estacion"], "pista": "Tema", "volumen": 70}
        return original(puerto, metodo, ruta, cuerpo, timeout)

    monkeypatch.setattr(cli, "_llamar", llamar)
    servicio.sintonizadas = llamadas
    servicio.timeouts = []
    return servicio


def test_tune_usuario_barra_emisora(con_cadenas, capsys):
    assert main(["tune", "juan/Rock", "--puerto", con_cadenas.puerto]) == 0
    assert con_cadenas.sintonizadas == [{"usuario": "juan", "estacion": "Rock"}]
    assert con_cadenas.timeouts == [20]         # el sitio puede tardar hasta 10 s en contestar: que el 503 llegue en español
    assert con_cadenas.radio.llamadas == []
    assert "Rock" in capsys.readouterr().out


def test_tune_con_barra_propia(con_cadenas):
    assert main(["tune", "AC/DC", "--puerto", con_cadenas.puerto]) == 0
    assert con_cadenas.sintonizadas == []
    assert con_cadenas.radio.llamadas == [("sintonizar", ("AC/DC",), {})]
    # un prefijo que no es usuario de nadie: la propia, con el nombre entero
    assert main(["tune", "Los", "Tigres/Rock", "--puerto", con_cadenas.puerto]) == 0
    assert con_cadenas.radio.llamadas[-1] == ("sintonizar", ("Los Tigres/Rock",), {})
    # mi propio usuario también vale como prefijo (la emisora puede estar en otra PC de mi cuenta): va por la API de las
    # cadenas, que la resuelve acá si esta PC la tiene y por el sitio si no
    llamadas = len(con_cadenas.radio.llamadas)
    assert main(["tune", "ana/Lentos", "--puerto", con_cadenas.puerto]) == 0
    assert main(["tune", "ana/De", "otra", "PC", "--puerto", con_cadenas.puerto]) == 0
    assert con_cadenas.sintonizadas == [{"usuario": "ana", "estacion": "Lentos"},
                                        {"usuario": "ana", "estacion": "De otra PC"}]
    assert len(con_cadenas.radio.llamadas) == llamadas


def test_tune_con_barra_sin_cadenas_en_el_servicio(servicio):
    # un servicio sin `/api/cadenas` (o sin sitio): como siempre
    assert main(["tune", "a/b", "--puerto", servicio.puerto]) == 0
    assert servicio.radio.llamadas == [("sintonizar", ("a/b",), {})]


def test_cadenas_lista_y_presencia(con_cadenas, capsys):
    assert main(["cadenas", "--puerto", con_cadenas.puerto]) == 0
    salida = capsys.readouterr().out
    assert "Ana" in salida and "Juan" in salida
    assert any("▶" in l and "Regueton 2000" in l for l in salida.splitlines())     # la que suena (propia)
    assert sum("▶" in l for l in salida.splitlines()) == 1
    assert any("Rock" in l and "🎧 Caro, Luis" in l for l in salida.splitlines())
    assert any("Regueton 2000" in l and "🎧 Caro" in l for l in salida.splitlines())
    assert not any("Lentos" in l and "🎧" in l for l in salida.splitlines())


CADENAS_SIN_PREMIUM = {"cadenas": [
    {"usuario": "ana", "nombre": "Ana", "emisoras": [
        {"nombre": "Lentos", "icono": None, "oyentes": [], "tipo": "mp3", "disponible": True},
        {"nombre": "Pop", "icono": None, "oyentes": [{"usuario": "caro", "nombre": "Caro"}], "tipo": "spotify",
         "disponible": False}]},
    {"usuario": "juan", "nombre": "Juan", "emisoras": [
        {"nombre": "Rock", "icono": None, "oyentes": [], "tipo": "spotify", "disponible": False},
        {"nombre": "Viejo", "icono": None, "oyentes": []}]}]}          # un servicio viejo no manda `disponible`


def test_cadenas_marca_las_no_disponibles(monkeypatch, servicio, capsys):
    from cassette_fm import cli
    original = cli._llamar
    monkeypatch.setattr(cli, "_llamar", lambda puerto, metodo, ruta, *a, **k: CADENAS_SIN_PREMIUM
                        if ruta == "/api/cadenas" else original(puerto, metodo, ruta, *a, **k))
    assert main(["cadenas", "--puerto", servicio.puerto]) == 0
    salida = capsys.readouterr().out
    lineas = salida.splitlines()
    assert "\033" not in salida                                     # sin terminal, sin colores
    marca = "  (solo con Spotify Premium)"
    assert [l for l in lineas if "Pop" in l] == [f"    Pop  🎧 Caro{marca}"]
    assert any("Rock" in l and l.endswith(marca) for l in lineas)
    assert not any("Lentos" in l and "Premium" in l for l in lineas)
    assert not any("Viejo" in l and "Premium" in l for l in lineas)


def test_imprimir_cadenas_en_gris_si_es_una_terminal(capsys):
    from cassette_fm.cli import _imprimir_cadenas
    _imprimir_cadenas(CADENAS_SIN_PREMIUM, {"encendida": False}, color=True)
    lineas = capsys.readouterr().out.splitlines()
    pop = next(l for l in lineas if "Pop" in l)
    assert pop.startswith("\033[2m") and pop.endswith("\033[0m") and "(solo con Spotify Premium)" in pop
    assert not any("\033" in l for l in lineas if "Lentos" in l or "Viejo" in l)
    _imprimir_cadenas(CADENAS_SIN_PREMIUM, {"encendida": False}, color=False)
    assert "\033" not in capsys.readouterr().out


def test_tune_a_una_de_spotify_sin_premium_imprime_solo_el_aviso(servicio, capsys):
    from cassette_fm.reproductores import SOLO_PREMIUM, SpotifyNoConfigurado
    servicio.radio.error = SpotifyNoConfigurado()
    assert main(["tune", "Lentos", "--puerto", servicio.puerto]) == 1
    captura = capsys.readouterr()
    assert captura.err == SOLO_PREMIUM + "\n" and captura.out == ""


def test_setup_esta_en_la_cli():
    with pytest.raises(SystemExit) as e:
        main(["setup", "--help"])
    assert e.value.code == 0


def test_setup_ctrl_c(tmp_path, monkeypatch, capsys):
    from cassette_fm import asistente
    _rutas_tmp(monkeypatch, tmp_path)

    def corta(entorno):
        raise KeyboardInterrupt
    monkeypatch.setattr(asistente, "correr_asistente", corta)
    assert main(["setup"]) == 130
    assert "cassette setup" in capsys.readouterr().out


def test_setup_anda_con_config_rota_y_arma_el_entorno_real(tmp_path, monkeypatch):
    from cassette_fm import asistente, config
    r = _rutas_tmp(monkeypatch, tmp_path)
    r.config.write_text("esto no es toml [")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    visto = {}

    def mira(entorno):
        visto["e"] = entorno
        return 0
    monkeypatch.setattr(asistente, "correr_asistente", mira)
    assert main(["setup"]) == 0
    e = visto["e"]
    assert e.rutas == r and e.unidades == tmp_path / "xdg" / "systemd" / "user"
    assert (e.repo / "scripts" / "instalar-spotify.sh").exists()
    assert e.puerto == config.Config().puerto


def _entorno_de_setup(monkeypatch, tmp_path):
    """Corre `cassette setup` con el asistente falso y devuelve (Entorno armado, código)."""
    from cassette_fm import asistente
    visto = {}

    def mira(entorno):
        visto["e"] = entorno
        return 0
    monkeypatch.setattr(asistente, "correr_asistente", mira)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    return visto


def test_setup_con_config_rota_muestra_el_error_y_sigue(tmp_path, monkeypatch, capsys):
    r = _rutas_tmp(monkeypatch, tmp_path)
    r.config.write_text("esto no es toml [")
    visto = _entorno_de_setup(monkeypatch, tmp_path)
    assert main(["setup"]) == 0
    assert "e" in visto
    assert str(r.config) in capsys.readouterr().err


def test_setup_recarga_la_config_para_crear_la_emisora(tmp_path, monkeypatch):
    from cassette_fm import cli
    r = _rutas_tmp(monkeypatch, tmp_path)
    visto = _entorno_de_setup(monkeypatch, tmp_path)
    assert main(["setup"]) == 0
    r.config.write_text('puerto = 7799\n[spotify]\nclient_id = "' + "a" * 32 + '"\n')    # lo que escribió el paso 2
    recibido = {}
    monkeypatch.setattr(cli, "_nueva", lambda args, cfg, rutas, puerto: recibido.update(cfg=cfg) or 0)
    assert visto["e"].nueva("Sing", "link") == 0
    assert recibido["cfg"].spotify.client_id == "a" * 32


def test_setup_abre_links_sin_atar_el_proceso_y_los_imprime_siempre(tmp_path, monkeypatch, capsys):
    _rutas_tmp(monkeypatch, tmp_path)
    visto = _entorno_de_setup(monkeypatch, tmp_path)
    assert main(["setup"]) == 0
    llamadas = []
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: llamadas.append((argv, kw)))
    visto["e"].abrir("https://developer.spotify.com/dashboard")
    argv, kw = llamadas[0]
    assert argv == ["xdg-open", "https://developer.spotify.com/dashboard"] and kw["start_new_session"] is True
    assert kw["stdout"] == subprocess.DEVNULL and kw["stderr"] == subprocess.DEVNULL
    assert "Si no se abrió, copiá: https://developer.spotify.com/dashboard" in capsys.readouterr().out


def test_setup_imprime_el_link_aunque_no_haya_xdg_open(tmp_path, monkeypatch, capsys):
    _rutas_tmp(monkeypatch, tmp_path)
    visto = _entorno_de_setup(monkeypatch, tmp_path)
    assert main(["setup"]) == 0

    def falla(*a, **k):
        raise FileNotFoundError("xdg-open")
    monkeypatch.setattr(subprocess, "Popen", falla)
    visto["e"].abrir("https://x.example")
    assert "Si no se abrió, copiá: https://x.example" in capsys.readouterr().out


def test_setup_despertar_cuenta_cualquier_respuesta_http(tmp_path, monkeypatch, servidor_http):
    _rutas_tmp(monkeypatch, tmp_path)
    visto = _entorno_de_setup(monkeypatch, tmp_path)
    assert main(["setup"]) == 0
    servidor_http.responder("/", {"error": "no"}, codigo=404)
    assert visto["e"].despertar(servidor_http.url) is True
    assert visto["e"].despertar("http://127.0.0.1:1") is False


def test_registrar_sin_aconsejar_el_reinicio(tmp_path, monkeypatch, capsys):
    from cassette_fm import cli, config
    _rutas_lan(tmp_path, monkeypatch)
    _cuenta_falsa(monkeypatch)
    args = SimpleNamespace(sitio=None, link="https://radio.example.com/asociar/abc", usuario=None, nombre=None, pc="pc")
    assert cli._registrar(args, config.rutas(), aconsejar_reinicio=False) == 0
    salida = capsys.readouterr().out
    assert "Reiniciá el servicio" not in salida and "cassette web" in salida
    assert cli._registrar(args, config.rutas()) == 0
    assert "Reiniciá el servicio" in capsys.readouterr().out


def _lock_tomado(archivo) -> bool:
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


def test_borrar_renombrar_e_icono_escriben_con_el_lock_de_estaciones_json(tmp_path, monkeypatch, capsys, servidor_http):
    from cassette_fm import emisora_nueva
    r, _ = _borrar(monkeypatch, tmp_path, servidor_http, respuesta="s")
    visto = []
    original = emisora_nueva.escribir
    monkeypatch.setattr(emisora_nueva, "escribir", lambda a, e: (visto.append(_lock_tomado(a)), original(a, e)))
    logo = tmp_path / "power.png"
    logo.write_bytes(b"png")
    assert main(["icono", "sing", str(logo)]) == 0
    assert main(["renombrar", "sing", "Cantemos"]) == 0
    assert main(["borrar", "cantemos"]) == 0
    assert visto == [True, True, True] and not _lock_tomado(r.emisoras)


# --- cassette dj limpiar ---

def test_dj_limpiar_todas_cuenta_lo_borrado(servicio, capsys):
    assert main(["dj", "limpiar", "--puerto", servicio.puerto]) == 0
    assert servicio.radio.llamadas == [("dj_limpiar", (), {"estacion": None})]
    assert capsys.readouterr().out.strip() == "Se limpiaron 3 intervenciones y 2 clips de todas las emisoras."


def test_dj_limpiar_una_emisora_con_espacios_sin_comillas(servicio, capsys):
    assert main(["dj", "limpiar", "Regueton", "2000", "--puerto", servicio.puerto]) == 0
    assert servicio.radio.llamadas == [("dj_limpiar", (), {"estacion": "Regueton 2000"})]
    assert "de «Regueton 2000»" in capsys.readouterr().out


def test_dj_limpiar_singular_y_avisa_de_lo_que_dejo(servicio, capsys, monkeypatch):
    monkeypatch.setattr(servicio.radio, "dj_limpiar", lambda estacion=None: {
        "estacion": None, "intervenciones": 1, "clips": 1, "conservadas": 1, "pedido_cancelado": True})
    assert main(["dj", "limpiar", "--puerto", servicio.puerto]) == 0
    salida = capsys.readouterr().out
    assert "Se limpió 1 intervención y 1 clip" in salida
    assert "la que está sonando" in salida and "pedido en curso" in salida


def test_dj_limpiar_emisora_inexistente_da_error_y_codigo_1(servicio, capsys):
    servicio.radio.error = EstacionInexistente("la estación 'X' no existe")
    assert main(["dj", "limpiar", "X", "--puerto", servicio.puerto]) == 1
    assert "no existe" in capsys.readouterr().err


def _con_intervenciones(monkeypatch, tmp_path):
    """Un registro en disco con una intervención de A y otra de B (clips en el directorio de clips), y la radio apagada."""
    import json as _json
    from cassette_fm.intervenciones import Intervencion, RegistroIntervenciones
    r = _rutas_tmp(monkeypatch, tmp_path)
    r.config.write_text("")
    r.emisoras.write_text(_json.dumps([{"nombre": "Alfa"}, {"nombre": "Beta"}]))
    r.clips.mkdir(parents=True)
    registro = RegistroIntervenciones(r.intervenciones, r.clips)
    clips = {}
    for nombre, inicio in (("Alfa", 4e9), ("Beta", 4e9 + 100)):
        clips[nombre] = r.clips / f"{nombre}.wav"
        clips[nombre].write_bytes(b"x")
        registro.agregar(Intervencion(f"id-{nombre}", nombre, inicio, 10.0, clips[nombre], "hola", "/m/t.mp3"))
    ajeno = r.clips / "otro-archivo.txt"
    ajeno.write_text("no es mio")
    return r, clips, ajeno


@pytest.fixture
def puerto_libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return str(s.getsockname()[1])


def test_dj_limpiar_sin_radio_limpia_el_archivo_y_los_clips_directamente(tmp_path, monkeypatch, capsys, puerto_libre):
    import json as _json
    r, clips, ajeno = _con_intervenciones(monkeypatch, tmp_path)
    assert main(["dj", "limpiar", "--puerto", puerto_libre]) == 0
    salida = capsys.readouterr().out
    assert "La radio no está corriendo" in salida and "2 intervenciones y 2 clips" in salida
    assert _json.loads(r.intervenciones.read_text()) == []
    assert not clips["Alfa"].exists() and not clips["Beta"].exists() and ajeno.exists()


def test_dj_limpiar_sin_radio_una_emisora_deja_las_otras(tmp_path, monkeypatch, capsys, puerto_libre):
    import json as _json
    r, clips, ajeno = _con_intervenciones(monkeypatch, tmp_path)
    assert main(["dj", "limpiar", "alfa", "--puerto", puerto_libre]) == 0
    assert "1 intervención y 1 clip de «Alfa»" in capsys.readouterr().out
    assert [i["estacion"] for i in _json.loads(r.intervenciones.read_text())] == ["Beta"]
    assert not clips["Alfa"].exists() and clips["Beta"].exists()


def test_dj_limpiar_sin_radio_emisora_inexistente_no_toca_nada(tmp_path, monkeypatch, capsys, puerto_libre):
    r, clips, _ = _con_intervenciones(monkeypatch, tmp_path)
    assert main(["dj", "limpiar", "Gamma", "--puerto", puerto_libre]) == 1
    assert "no hay ninguna emisora" in capsys.readouterr().err
    assert clips["Alfa"].exists() and clips["Beta"].exists()


def test_dj_limpiar_sin_radio_descarta_el_pedido_en_curso_guardado(tmp_path, monkeypatch, capsys, puerto_libre):
    import json as _json
    r, _, _ = _con_intervenciones(monkeypatch, tmp_path)
    r.planificador.write_text(_json.dumps({"ultima": {}, "recientes": {"Alfa": ["x"]}, "apagado": False,
                                           "en_curso": {"id": "a" * 32, "estacion": "Alfa"}}))
    assert main(["dj", "limpiar", "Beta", "--puerto", puerto_libre]) == 0
    assert _json.loads(r.planificador.read_text())["en_curso"] is not None        # era de otra emisora
    assert main(["dj", "limpiar", "Alfa", "--puerto", puerto_libre]) == 0
    guardado = _json.loads(r.planificador.read_text())
    assert guardado["en_curso"] is None and guardado["recientes"] == {"Alfa": ["x"]}
    assert "pedido en curso" in capsys.readouterr().out


def test_dj_limpiar_sin_radio_borra_tambien_las_voces_compartidas(tmp_path, monkeypatch, capsys, puerto_libre):
    from cassette_fm.intervenciones import Intervencion, RegistroIntervenciones
    r, clips, _ = _con_intervenciones(monkeypatch, tmp_path)
    voces = r.runtime / "voces"
    voces.mkdir()
    audio = voces / "0123456789abcdef.opus"
    audio.write_bytes(b"x")
    RegistroIntervenciones(r.intervenciones, r.clips).agregar(
        Intervencion("voz-0123456789abcdef", "Alfa", 4e9 + 500, 5.0, audio, "(voz compartida)", "/m/t.mp3"))
    sobrante = voces / "otra-cosa.opus"
    sobrante.write_bytes(b"x")
    assert main(["dj", "limpiar", "Alfa", "--puerto", puerto_libre]) == 0
    assert not audio.exists() and sobrante.exists()
    assert "2 intervenciones y 2 clips" in capsys.readouterr().out


OTRA = {"nombre": "Otra", "fuente": {"carpeta": "/musica/otra"}}


def _mover(monkeypatch, tmp_path, servidor_http, llamar=None, archivo=None, visibles=None):
    """`archivo`: lo que hay en estaciones.json (por defecto Happy, Sing, Otra); `visibles`: los nombres que la radio
    contesta en GET /estaciones (por defecto todas las del archivo). `rutas` anota solo los POST."""
    import json as _json
    from cassette_fm import cli
    r, _ = _nueva(monkeypatch, tmp_path, servidor_http)
    r.emisoras.write_text(_json.dumps(archivo or HAPPY + [SING, OTRA], ensure_ascii=False))
    rutas = []

    def respuesta(puerto, metodo, ruta, cuerpo=None, timeout=10):
        if metodo == "GET" and ruta == "/estaciones":
            nombres = visibles if visibles is not None else [e["nombre"] for e in _json.loads(r.emisoras.read_text())]
            return [{"nombre": n, "pistas": 10} for n in nombres]
        rutas.append((ruta, cuerpo))
        return {"encendida": True, "estacion": "Happy Eighties", "pista": None, "volumen": 60, "fuente": "spotify"}
    monkeypatch.setattr(cli, "_llamar", llamar or respuesta)
    return r, rutas


def _nombres(r):
    import json as _json
    return [e["nombre"] for e in _json.loads(r.emisoras.read_text())]


def test_mover_arriba_sube_una_y_rescanea(tmp_path, monkeypatch, capsys, servidor_http):
    import json as _json
    r, rutas = _mover(monkeypatch, tmp_path, servidor_http)
    assert main(["mover", " SING ", "arriba"]) == 0
    assert _json.loads(r.emisoras.read_text()) == [SING] + HAPPY + [OTRA]       # el resto de cada emisora, intacto
    assert "↕ Sing · posición 1 de 3" in capsys.readouterr().out
    assert [ruta for ruta, _ in rutas] == ["/rescan"]


def test_mover_abajo_baja_una(tmp_path, monkeypatch, capsys, servidor_http):
    r, _ = _mover(monkeypatch, tmp_path, servidor_http)
    assert main(["mover", "Happy Eighties", "abajo"]) == 0
    assert _nombres(r) == ["Sing", "Happy Eighties", "Otra"]


def test_mover_a_una_posicion(tmp_path, monkeypatch, capsys, servidor_http):
    r, _ = _mover(monkeypatch, tmp_path, servidor_http)
    assert main(["mover", "otra", "1"]) == 0
    assert _nombres(r) == ["Otra", "Happy Eighties", "Sing"]
    assert main(["mover", "otra", "3"]) == 0
    assert _nombres(r) == ["Happy Eighties", "Sing", "Otra"]


@pytest.mark.parametrize("emisora,donde,mensaje", [
    ("Happy Eighties", "arriba", "«Happy Eighties» ya es la primera"),
    ("Otra", "abajo", "«Otra» ya es la última"),
    ("Sing", "2", "«Sing» ya está en la posición 2")])
def test_mover_donde_ya_esta_no_cambia_nada_y_lo_dice(tmp_path, monkeypatch, capsys, servidor_http, emisora, donde, mensaje):
    r, rutas = _mover(monkeypatch, tmp_path, servidor_http)
    antes = r.emisoras.read_text()
    assert main(["mover", emisora, donde]) == 0
    assert mensaje in capsys.readouterr().out and r.emisoras.read_text() == antes and rutas == []


@pytest.mark.parametrize("donde", ["0", "4", "primera"])
def test_mover_a_una_posicion_fuera_de_rango_es_error(tmp_path, monkeypatch, capsys, servidor_http, donde):
    r, rutas = _mover(monkeypatch, tmp_path, servidor_http)
    antes = r.emisoras.read_text()
    assert main(["mover", "Sing", donde]) == 1
    assert "de 1 a 3" in capsys.readouterr().err and r.emisoras.read_text() == antes and rutas == []


def test_mover_una_que_no_existe_lista_las_que_hay(tmp_path, monkeypatch, capsys, servidor_http):
    _mover(monkeypatch, tmp_path, servidor_http)
    assert main(["mover", "Nada", "arriba"]) == 1
    assert "Happy Eighties" in capsys.readouterr().err


def test_mover_con_la_radio_apagada_lo_dice(tmp_path, monkeypatch, capsys, servidor_http):
    from cassette_fm import cli

    def caido(*a, **k):
        raise cli._ServicioCaido("cassette-fm no está corriendo")
    r, _ = _mover(monkeypatch, tmp_path, servidor_http, llamar=caido)
    assert main(["mover", "Sing", "arriba"]) == 0
    assert _nombres(r)[0] == "Sing"
    assert "La radio no está corriendo: el cambio se ve al prenderla." in capsys.readouterr().out


X_OCULTA = {"nombre": "Oculta", "fuente": {"spotify": "37i9dQZF1DX"}}


def test_mover_cuenta_sobre_las_visibles_si_la_radio_contesta(tmp_path, monkeypatch, capsys, servidor_http):
    r, rutas = _mover(monkeypatch, tmp_path, servidor_http, archivo=HAPPY + [X_OCULTA, SING],
                      visibles=["Happy Eighties", "Sing"])
    assert main(["mover", "Sing", "arriba"]) == 0
    assert _nombres(r) == ["Sing", "Happy Eighties", "Oculta"]            # antes quedaba [Happy, Sing, Oculta]: no se veía
    assert "↕ Sing · posición 1 de 2" in capsys.readouterr().out
    assert [ruta for ruta, _ in rutas] == ["/rescan"]


def test_mover_abajo_y_posicion_sobre_las_visibles(tmp_path, monkeypatch, capsys, servidor_http):
    r, _ = _mover(monkeypatch, tmp_path, servidor_http, archivo=HAPPY + [X_OCULTA, SING],
                  visibles=["Happy Eighties", "Sing"])
    assert main(["mover", "Happy Eighties", "abajo"]) == 0
    assert _nombres(r) == ["Oculta", "Sing", "Happy Eighties"]
    assert main(["mover", "Happy Eighties", "1"]) == 0
    assert _nombres(r) == ["Oculta", "Happy Eighties", "Sing"]
    assert main(["mover", "Happy Eighties", "3"]) == 1                     # solo hay 2 a la vista
    assert "de 1 a 2" in capsys.readouterr().err


def test_mover_la_ultima_visible_abajo_dice_que_ya_es_la_ultima(tmp_path, monkeypatch, capsys, servidor_http):
    r, rutas = _mover(monkeypatch, tmp_path, servidor_http, archivo=HAPPY + [SING, X_OCULTA],
                      visibles=["Happy Eighties", "Sing"])
    antes = r.emisoras.read_text()
    assert main(["mover", "Sing", "abajo"]) == 0
    assert "«Sing» ya es la última" in capsys.readouterr().out and r.emisoras.read_text() == antes and rutas == []


def test_mover_una_oculta_cuenta_sobre_el_archivo(tmp_path, monkeypatch, capsys, servidor_http):
    r, _ = _mover(monkeypatch, tmp_path, servidor_http, archivo=HAPPY + [X_OCULTA, SING],
                  visibles=["Happy Eighties", "Sing"])
    assert main(["mover", "Oculta", "arriba"]) == 0
    assert _nombres(r) == ["Oculta", "Happy Eighties", "Sing"]


def test_mover_con_una_respuesta_rara_de_estaciones_cuenta_sobre_el_archivo(tmp_path, monkeypatch, capsys, servidor_http):
    from cassette_fm import cli
    r, _ = _mover(monkeypatch, tmp_path, servidor_http, archivo=HAPPY + [X_OCULTA, SING])
    base = cli._llamar

    def raro(puerto, metodo, ruta, cuerpo=None, timeout=10):
        return {"error": "x"} if ruta == "/estaciones" else base(puerto, metodo, ruta, cuerpo, timeout)
    monkeypatch.setattr(cli, "_llamar", raro)
    assert main(["mover", "Sing", "arriba"]) == 0
    assert _nombres(r) == ["Happy Eighties", "Sing", "Oculta"]


def test_mover_con_un_rescan_que_falla_lo_dice(tmp_path, monkeypatch, capsys, servidor_http):
    from cassette_fm import cli

    def roto(*a, **k):
        raise cli._ErrorCli("no pude releer")
    r, _ = _mover(monkeypatch, tmp_path, servidor_http, llamar=roto)
    assert main(["mover", "Sing", "arriba"]) == 1
    assert _nombres(r)[0] == "Sing" and "quedó movida" in capsys.readouterr().err


def test_dj_limpiar_sin_radio_resuelve_un_prefijo_unico_como_la_radio(tmp_path, monkeypatch, capsys, puerto_libre):
    import json as _json
    r, clips, _ = _con_intervenciones(monkeypatch, tmp_path)
    assert main(["dj", "limpiar", "ALF", "--puerto", puerto_libre]) == 0
    assert "de «Alfa»" in capsys.readouterr().out
    assert [i["estacion"] for i in _json.loads(r.intervenciones.read_text())] == ["Beta"]


def test_dj_limpiar_sin_radio_prefijo_ambiguo_da_error_y_no_toca_nada(tmp_path, monkeypatch, capsys, puerto_libre):
    import json as _json
    r, clips, _ = _con_intervenciones(monkeypatch, tmp_path)
    r.emisoras.write_text(_json.dumps([{"nombre": "Alfa"}, {"nombre": "Alfonso"}, {"nombre": "Beta"}]))
    assert main(["dj", "limpiar", "al", "--puerto", puerto_libre]) == 1
    assert "ambigua" in capsys.readouterr().err
    assert clips["Alfa"].exists() and clips["Beta"].exists()


def test_dj_limpiar_sin_radio_olvida_la_ultima_intervencion_como_con_radio(tmp_path, monkeypatch, capsys, puerto_libre):
    import json as _json
    r, _, _ = _con_intervenciones(monkeypatch, tmp_path)
    r.planificador.write_text(_json.dumps({"ultima": {"Alfa": [1.0, 2.0], "Beta": [3.0, 4.0]}, "recientes": {},
                                           "apagado": False, "en_curso": None}))
    assert main(["dj", "limpiar", "Alfa", "--puerto", puerto_libre]) == 0
    assert _json.loads(r.planificador.read_text())["ultima"] == {"Beta": [3.0, 4.0]}
    assert main(["dj", "limpiar", "--puerto", puerto_libre]) == 0
    assert _json.loads(r.planificador.read_text())["ultima"] == {}
