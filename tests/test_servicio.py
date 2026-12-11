import json
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request

import pytest

from cassette_fm import cli, servicio
from cassette_fm.config import Config, Rutas, cargar_estado
from cassette_fm.servicio import servir


def puerto_libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def llamar(puerto, metodo, ruta, cuerpo=None):
    datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{puerto}{ruta}", data=datos, method=metodo)
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read())


def esperar_servicio(puerto):
    fin = time.monotonic() + 5
    while time.monotonic() < fin:
        try:
            return llamar(puerto, "GET", "/estado")
        except OSError:
            time.sleep(0.05)
    raise AssertionError("el servicio no arrancó")


def test_servir_de_punta_a_punta(tmp_path, dir_corto, crear_mp3):
    musica = tmp_path / "musica"
    crear_mp3(musica / "A" / "a.mp3", 30, titulo="Tema A")
    crear_mp3(musica / "B" / "b.mp3", 30, titulo="Tema B")
    rutas = Rutas(config=tmp_path / "config.toml", estado=tmp_path / "st" / "estado.json",
                  cache=tmp_path / "cache" / "d.json", runtime=dir_corto)
    puerto = puerto_libre()
    parar = threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(
        config=Config(raiz_musica=musica, puerto=puerto, avisos=False), rutas=rutas,
        parar=parar, extra_args_mpv=["--ao=null"]), daemon=True)
    hilo.start()
    try:
        estado = esperar_servicio(puerto)
        assert estado["encendida"] is False  # arranca en silencio
        assert estado["estaciones"] == ["A", "B"]
        assert llamar(puerto, "POST", "/encender")["estacion"] == "A"
        e = llamar(puerto, "POST", "/siguiente")
        assert e["estacion"] == "B" and e["encendida"] is True
        assert json.loads(rutas.estado.read_text())["estacion"] == "B"
    finally:
        parar.set()
        hilo.join(3)
    assert not hilo.is_alive()
    assert subprocess.run(["pgrep", "-f", str(dir_corto / "mpv.sock")],
                          capture_output=True).returncode == 1


def test_servir_con_biblioteca_vacia_arranca(tmp_path, dir_corto):
    rutas = Rutas(config=tmp_path / "c.toml", estado=tmp_path / "e.json",
                  cache=tmp_path / "d.json", runtime=dir_corto)
    puerto = puerto_libre()
    parar = threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(
        config=Config(raiz_musica=tmp_path / "no-existe", puerto=puerto), rutas=rutas,
        parar=parar, extra_args_mpv=["--ao=null"]), daemon=True)
    hilo.start()
    try:
        assert esperar_servicio(puerto)["estaciones"] == []
        req = urllib.request.Request(f"http://127.0.0.1:{puerto}/encender", data=b"", method="POST")
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req)
        assert exc.value.code == 409
        assert str(rutas.emisoras) in json.loads(exc.value.read())["error"]
    finally:
        parar.set()
        hilo.join(3)


def test_cli_serve_llama_a_servir(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    llamadas = []
    monkeypatch.setattr(servicio, "servir", lambda config, rutas, **kw: llamadas.append((config, rutas)))
    assert cli.main(["serve"]) == 0
    assert len(llamadas) == 1 and llamadas[0][0] == Config()


def test_cli_serve_respeta_puerto(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    llamadas = []
    monkeypatch.setattr(servicio, "servir", lambda config, rutas, **kw: llamadas.append(config))
    assert cli.main(["serve", "--puerto", "7999"]) == 0
    assert llamadas[0].puerto == 7999


def test_apagado_cierra_mpv_aunque_apagar_falle(tmp_path, dir_corto, monkeypatch):
    cerrado = []
    real_mpv, real_radio = servicio.ClienteMpv, servicio.Radio

    class MpvEspia(real_mpv):
        def cerrar(self):
            cerrado.append(1)
            super().cerrar()

    class RadioRota(real_radio):
        def apagar(self):
            raise RuntimeError("falla al apagar")

    monkeypatch.setattr(servicio, "ClienteMpv", MpvEspia)
    monkeypatch.setattr(servicio, "Radio", RadioRota)
    parar = threading.Event()
    parar.set()
    rutas = Rutas(tmp_path / "c.toml", tmp_path / "e.json", tmp_path / "d.json", dir_corto)
    servir(Config(raiz_musica=tmp_path / "x", puerto=0), rutas, parar=parar,
           extra_args_mpv=["--ao=null"])
    assert cerrado == [1, 1]        # el de la música y el de la voz del locutor (siempre armado)


def test_servir_loguea_el_arranque(tmp_path, dir_corto, caplog):
    import logging
    caplog.set_level(logging.INFO, logger="cassette_fm")
    parar = threading.Event()
    parar.set()
    rutas = Rutas(tmp_path / "c.toml", tmp_path / "e.json", tmp_path / "d.json", dir_corto)
    servir(Config(raiz_musica=tmp_path / "x", puerto=0), rutas, parar=parar,
           extra_args_mpv=["--ao=null"])
    assert "0 estaciones" in caplog.text


def _correr_un_instante(tmp_path, dir_corto, **cfg):
    parar = threading.Event()
    parar.set()
    rutas = Rutas(tmp_path / "c.toml", tmp_path / "st" / "estado.json", tmp_path / "ca" / "d.json", dir_corto)
    servir(Config(raiz_musica=tmp_path / "x", puerto=0, avisos=False, **cfg), rutas, parar=parar,
           extra_args_mpv=["--ao=null"])
    return rutas


def test_con_el_dj_apagado_no_queda_ningun_mpv_de_voz(tmp_path, dir_corto):
    _correr_un_instante(tmp_path, dir_corto)
    assert subprocess.run(["pgrep", "-f", str(dir_corto / "voz.sock")], capture_output=True).returncode == 1


@pytest.mark.parametrize("url", ["", "http://127.0.0.1:1"])
def test_con_el_dj_apagado_igual_se_arma_el_locutor_y_el_dj_compartido_sin_cliente(tmp_path, dir_corto, monkeypatch, url):
    """`[dj] activo = false` es «esta PC no fabrica voces», no «no oye las de otros»: el locutor y el DJ compartido siguen,
    pero el compartido sin cliente (ni para sí ni para otros) y sin el planificador de esta PC."""
    from cassette_fm.config import ConfigDJ
    creados = []
    real = servicio.DJCompartido

    class CompartidoEspia(real):
        def __init__(self, cliente, *a, **kw):
            creados.append(cliente)
            super().__init__(cliente, *a, **kw)

    monkeypatch.setattr(servicio, "DJCompartido", CompartidoEspia)
    puerto = puerto_libre()
    _, parar, hilo = _arrancar(tmp_path, dir_corto, Config(raiz_musica=tmp_path / "x", puerto=puerto, avisos=False,
                                                          dj=ConfigDJ(activo=False, url=url)))
    try:
        esperar_servicio(puerto)
        assert creados == [None]
        dj = llamar(puerto, "GET", "/dj")
        assert dj["activo"] is False and dj["planificador"] is None and "compartido" in dj
        assert "planificador-dj" not in _nombres_de_hilos()
    finally:
        parar.set()
        hilo.join(5)


def test_con_el_dj_activo_y_url_el_dj_compartido_lleva_cliente(tmp_path, dir_corto, monkeypatch):
    from cassette_fm.config import ConfigDJ
    creados = []
    real = servicio.DJCompartido

    class CompartidoEspia(real):
        def __init__(self, cliente, *a, **kw):
            creados.append(cliente)
            super().__init__(cliente, *a, **kw)

    monkeypatch.setattr(servicio, "DJCompartido", CompartidoEspia)
    puerto = puerto_libre()
    _, parar, hilo = _arrancar(tmp_path, dir_corto, Config(raiz_musica=tmp_path / "x", puerto=puerto, avisos=False,
                                                          dj=ConfigDJ(activo=True, url=f"http://127.0.0.1:{puerto_libre()}")))
    try:
        esperar_servicio(puerto)
        assert len(creados) == 1 and creados[0] is not None
    finally:
        parar.set()
        hilo.join(5)


def test_el_locutor_muteado_se_recuerda_entre_arranques_aun_con_el_dj_apagado(tmp_path, dir_corto):
    puerto = puerto_libre()
    rutas, parar, hilo = _arrancar(tmp_path, dir_corto, Config(raiz_musica=tmp_path / "x", puerto=puerto, avisos=False))
    try:
        assert esperar_servicio(puerto)["locutor_muteado"] is False
        assert llamar(puerto, "POST", "/locutor", {"muteado": True})["locutor_muteado"] is True
    finally:
        parar.set()
        hilo.join(5)
    assert cargar_estado(rutas.estado).locutor_muteado is True
    puerto = puerto_libre()
    parar = threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(
        config=Config(raiz_musica=tmp_path / "x", puerto=puerto, avisos=False), rutas=rutas, parar=parar,
        extra_args_mpv=["--ao=null"]), daemon=True)
    hilo.start()
    try:
        assert esperar_servicio(puerto)["locutor_muteado"] is True
    finally:
        parar.set()
        hilo.join(5)


def test_con_el_dj_activo_cierra_sin_dejar_ningun_mpv(tmp_path, dir_corto):
    from cassette_fm.config import ConfigDJ
    _correr_un_instante(tmp_path, dir_corto, dj=ConfigDJ(activo=True))
    for socket_ in ("mpv.sock", "voz.sock"):
        assert subprocess.run(["pgrep", "-f", str(dir_corto / socket_)], capture_output=True).returncode == 1


def test_con_el_dj_activo_el_registro_se_carga_del_disco(tmp_path, dir_corto, crear_wav):
    from cassette_fm.config import ConfigDJ
    rutas = Rutas(tmp_path / "c.toml", tmp_path / "st" / "estado.json", tmp_path / "ca" / "d.json", dir_corto)
    audio = crear_wav(rutas.clips / "k.wav", 3.0)
    rutas.intervenciones.parent.mkdir(parents=True)
    rutas.intervenciones.write_text(json.dumps([{
        "id": "k", "estacion": "E", "inicio": time.time() + 600, "duracion": 3.0,
        "audio": str(audio), "texto": "guardada antes del reinicio", "pista_destino": "/m/t.mp3"}]))
    puerto = puerto_libre()
    parar = threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(
        config=Config(raiz_musica=tmp_path / "x", puerto=puerto, avisos=False, dj=ConfigDJ(activo=True)),
        rutas=rutas, parar=parar, extra_args_mpv=["--ao=null"]), daemon=True)
    hilo.start()
    try:
        esperar_servicio(puerto)
        (item,) = llamar(puerto, "GET", "/dj")["intervenciones"]
        assert item["texto"] == "guardada antes del reinicio" and item["estacion"] == "E"
    finally:
        parar.set()
        hilo.join(5)


def test_dj_de_punta_a_punta(tmp_path, dir_corto, crear_mp3, crear_wav):
    from cassette_fm.config import ConfigDJ
    musica = tmp_path / "musica"
    for n in range(3):
        crear_mp3(musica / "A" / f"t{n}.mp3", 3, titulo=f"Tema {n}")
    clip = crear_wav(tmp_path / "voz.wav", 3.0)
    rutas = Rutas(config=tmp_path / "config.toml", estado=tmp_path / "st" / "estado.json",
                  cache=tmp_path / "cache" / "d.json", runtime=dir_corto)
    puerto = puerto_libre()
    dj = ConfigDJ(activo=True, retraso_voz_segundos=0.1, rampa_bajada_segundos=0.05, rampa_subida_segundos=0.05)
    parar = threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(
        config=Config(raiz_musica=musica, puerto=puerto, avisos=False, dj=dj), rutas=rutas,
        parar=parar, extra_args_mpv=["--ao=null"]), daemon=True)
    hilo.start()
    try:
        assert esperar_servicio(puerto)["encendida"] is False
        assert llamar(puerto, "POST", "/encender")["estacion"] == "A"
        r = llamar(puerto, "POST", "/dj/probar", {"audio": str(clip), "en_segundos": 1})
        assert r["estacion"] == "A" and r["duracion"] == pytest.approx(3.0, abs=0.1)
        estado = llamar(puerto, "GET", "/dj")
        assert estado["activo"] is True and len(estado["intervenciones"]) == 1
        habló = False
        fin = time.monotonic() + 12
        while time.monotonic() < fin:
            hablando = llamar(puerto, "GET", "/dj")["hablando"]
            habló = habló or hablando
            if habló and not hablando:
                break
            time.sleep(0.05)
        assert habló, "la voz nunca empezó"
        assert llamar(puerto, "GET", "/dj")["hablando"] is False, "la voz no terminó"
    finally:
        parar.set()
        hilo.join(5)
    assert not hilo.is_alive()
    assert subprocess.run(["pgrep", "-f", str(dir_corto / "voz.sock")], capture_output=True).returncode == 1


def test_dj_apagado_responde_estado_y_409_al_probar(tmp_path, dir_corto):
    rutas = Rutas(tmp_path / "c.toml", tmp_path / "e.json", tmp_path / "d.json", dir_corto)
    puerto = puerto_libre()
    parar = threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(
        config=Config(raiz_musica=tmp_path / "x", puerto=puerto, avisos=False), rutas=rutas,
        parar=parar, extra_args_mpv=["--ao=null"]), daemon=True)
    hilo.start()
    try:
        esperar_servicio(puerto)
        assert llamar(puerto, "GET", "/dj")["activo"] is False
        req = urllib.request.Request(f"http://127.0.0.1:{puerto}/dj/probar", data=b"", method="POST")
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req)
        assert exc.value.code == 409
    finally:
        parar.set()
        hilo.join(5)


# --- planificador del DJ ---

def _arrancar(tmp_path, dir_corto, config):
    rutas = Rutas(config=tmp_path / "config.toml", estado=tmp_path / "st" / "estado.json",
                  cache=tmp_path / "cache" / "d.json", runtime=dir_corto)
    parar = threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(config=config, rutas=rutas, parar=parar,
                                                        extra_args_mpv=["--ao=null"]), daemon=True)
    hilo.start()
    return rutas, parar, hilo


def _nombres_de_hilos():
    return {t.name for t in threading.enumerate()}


def test_con_dj_activo_sin_url_no_hay_planificador(tmp_path, dir_corto):
    from cassette_fm.config import ConfigDJ
    puerto = puerto_libre()
    _, parar, hilo = _arrancar(tmp_path, dir_corto,
                               Config(raiz_musica=tmp_path / "x", puerto=puerto, avisos=False,
                                      dj=ConfigDJ(activo=True)))
    try:
        esperar_servicio(puerto)
        assert llamar(puerto, "GET", "/dj")["planificador"] is None
        assert "planificador-dj" not in _nombres_de_hilos()
        req = urllib.request.Request(f"http://127.0.0.1:{puerto}/dj/pedir", data=b"", method="POST")
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req)
        assert exc.value.code == 409
    finally:
        parar.set()
        hilo.join(5)


def test_con_url_se_crea_el_planificador_y_se_cierra_limpio(tmp_path, dir_corto):
    from cassette_fm.config import ConfigDJ
    puerto = puerto_libre()
    antes = _nombres_de_hilos()
    _, parar, hilo = _arrancar(tmp_path, dir_corto,
                               Config(raiz_musica=tmp_path / "x", puerto=puerto, avisos=False,
                                      dj=ConfigDJ(activo=True, url=f"http://127.0.0.1:{puerto_libre()}")))
    try:
        esperar_servicio(puerto)
        assert llamar(puerto, "GET", "/dj")["planificador"]["servicio"] == "ok"
        assert "planificador-dj" in _nombres_de_hilos()
    finally:
        parar.set()
        hilo.join(5)
    assert not hilo.is_alive()
    assert "planificador-dj" not in _nombres_de_hilos()
    for socket_ in ("mpv.sock", "voz.sock"):
        assert subprocess.run(["pgrep", "-f", str(dir_corto / socket_)], capture_output=True).returncode == 1


def test_dj_de_punta_a_punta_con_el_servicio_real(tmp_path, dir_corto, crear_mp3, servicio_dj):
    from dataclasses import replace
    from cassette_fm.config import ConfigDJ, Frecuencia
    svc = servicio_dj(duracion=3.0)
    musica = tmp_path / "musica"
    for n in range(3):
        crear_mp3(musica / "A" / f"t{n}.mp3", 3, titulo=f"Tema {n}", artista=f"Artista {n}")
    puerto = puerto_libre()
    dj = ConfigDJ(activo=True, url=svc.url, margen_minutos=0.02, retraso_voz_segundos=0.1,
                  rampa_bajada_segundos=0.05, rampa_subida_segundos=0.05, frecuencia=Frecuencia("temas", 1, 1),
                  posicion_voz="inicio")      # con temas de 3 s un clip no cabe antes del corte: esta prueba es del recorrido
    rutas, parar, hilo = _arrancar(tmp_path, dir_corto,
                                   Config(raiz_musica=musica, puerto=puerto, avisos=False, dj=dj))
    try:
        assert esperar_servicio(puerto)["encendida"] is False
        assert llamar(puerto, "POST", "/encender")["estacion"] == "A"
        intervencion = None
        fin = time.monotonic() + 20
        while time.monotonic() < fin and intervencion is None:
            lista = llamar(puerto, "GET", "/dj")["intervenciones"]
            intervencion = lista[0] if lista else None
            time.sleep(0.05)
        assert intervencion is not None, "el DJ nunca reservó una intervención"
        assert intervencion["estacion"] == "A" and intervencion["texto"] and intervencion["texto"] != "(clip de prueba)"
        hablo = False
        fin = time.monotonic() + 25
        while time.monotonic() < fin:
            hablando = llamar(puerto, "GET", "/dj")["hablando"]
            hablo = hablo or hablando
            if hablo and not hablando:
                break
            time.sleep(0.05)
        assert hablo, "la voz nunca empezó"
        assert llamar(puerto, "GET", "/dj")["hablando"] is False
        guiones = svc.guiones.ultimos(10)
        assert guiones and all(g["fuente"] == "plantilla" for g in guiones)
    finally:
        parar.set()
        hilo.join(8)
    assert not hilo.is_alive()
    for socket_ in ("mpv.sock", "voz.sock"):
        assert subprocess.run(["pgrep", "-f", str(dir_corto / socket_)], capture_output=True).returncode == 1


def test_el_servicio_dj_caido_no_afecta_a_la_radio(tmp_path, dir_corto, crear_mp3):
    from cassette_fm.config import ConfigDJ, Frecuencia
    musica = tmp_path / "musica"
    for estacion in "AB":
        for n in range(3):
            crear_mp3(musica / estacion / f"t{n}.mp3", 30, titulo=f"Tema {n}", artista=f"Artista {n}")
    puerto = puerto_libre()
    dj = ConfigDJ(activo=True, url=f"http://127.0.0.1:{puerto_libre()}", margen_minutos=0.0,
                  espera_reintento_segundos=0.1, espera_reintento_maxima_segundos=0.2, timeout_http_segundos=0.5,
                  frecuencia=Frecuencia("temas", 1, 1))
    _, parar, hilo = _arrancar(tmp_path, dir_corto, Config(raiz_musica=musica, puerto=puerto, avisos=False, dj=dj))
    try:
        esperar_servicio(puerto)
        assert llamar(puerto, "POST", "/encender")["encendida"] is True
        assert llamar(puerto, "POST", "/siguiente")["estacion"] == "B"
        fin = time.monotonic() + 8
        while time.monotonic() < fin and llamar(puerto, "GET", "/dj")["planificador"]["servicio"] != "no responde":
            time.sleep(0.1)
        plan = llamar(puerto, "GET", "/dj")["planificador"]
        assert plan["servicio"] == "no responde" and "no responde" in plan["error"]
        assert llamar(puerto, "POST", "/anterior")["estacion"] == "A"
    finally:
        parar.set()
        hilo.join(8)
    assert not hilo.is_alive()


def test_la_voz_lleva_compresor_y_ganancia_configurables():
    from cassette_fm.config import ConfigDJ
    args = servicio.argumentos_voz(ConfigDJ(ganancia_voz_db=12), ["--ao=null"])
    assert args[0] == "--ao=null"
    filtro = next(a for a in args if a.startswith("--af="))
    assert "volume=12dB" in filtro and "acompressor" in filtro and "alimiter" in filtro
    assert not any(a.startswith("--af=") for a in servicio.argumentos_voz(ConfigDJ(ganancia_voz_db=0), []))


def test_servir_migra_y_usa_el_json(tmp_path, dir_corto, crear_mp3):
    musica = tmp_path / "musica"
    crear_mp3(musica / "A" / "a.mp3", 30, titulo="Tema A")
    crear_mp3(musica / "B" / "b.mp3", 30, titulo="Tema B")
    crear_mp3(tmp_path / "afuera" / "c.mp3", 30, titulo="Tema C")
    rutas = Rutas(config=tmp_path / "cfg" / "config.toml", estado=tmp_path / "st" / "estado.json",
                  cache=tmp_path / "cache" / "d.json", runtime=dir_corto)
    puerto = puerto_libre()
    parar = threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(
        config=Config(raiz_musica=musica, puerto=puerto, avisos=False), rutas=rutas,
        parar=parar, extra_args_mpv=["--ao=null"]), daemon=True)
    hilo.start()
    try:
        assert esperar_servicio(puerto)["estaciones"] == ["A", "B"]
        assert [e["nombre"] for e in json.loads(rutas.emisoras.read_text())] == ["A", "B"]
        rutas.emisoras.write_text(json.dumps([
            {"nombre": "B", "fuente": {"carpeta": str(musica / "B")}},
            {"nombre": "A", "fuente": {"carpeta": str(musica / "A")}},
            {"nombre": "Afuera", "fuente": {"carpeta": str(tmp_path / "afuera")}}]))
        assert llamar(puerto, "POST", "/rescan")["estaciones"] == ["B", "A", "Afuera"]
        rutas.emisoras.write_text("[{")
        req = urllib.request.Request(f"http://127.0.0.1:{puerto}/rescan", method="POST")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        assert e.value.code == 400
        assert llamar(puerto, "GET", "/estado")["estaciones"] == ["B", "A", "Afuera"]
    finally:
        parar.set()
        hilo.join(3)


def _hilos_soloist():
    return [t for t in threading.enumerate() if t.name == "soloist-ws" and t.is_alive()]


def _servir_en_hilo(config, rutas):
    parar = threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(config=config, rutas=rutas, parar=parar,
                                                       extra_args_mpv=["--ao=null"]), daemon=True)
    hilo.start()
    esperar_servicio(config.puerto)
    return parar, hilo


def test_servir_sin_spotify_no_arranca_soloist(tmp_path, dir_corto):
    from cassette_fm.config import ConfigSpotify
    rutas = Rutas(tmp_path / "c.toml", tmp_path / "e.json", tmp_path / "d.json", dir_corto)
    config = Config(raiz_musica=tmp_path / "nada", puerto=puerto_libre(), avisos=False,
                    spotify=ConfigSpotify(activo=False))
    parar, hilo = _servir_en_hilo(config, rutas)
    try:
        assert _hilos_soloist() == []
    finally:
        parar.set()
        hilo.join(3)


def test_servir_con_spotify_conecta_a_soloist_y_lo_cierra(tmp_path, dir_corto):
    from websockets.sync.server import serve
    from cassette_fm.config import ConfigSpotify
    conectado = threading.Event()

    def atender(ws):
        conectado.set()
        for _ in ws:
            pass
    puerto_ws = puerto_libre()
    servidor_ws = serve(atender, "127.0.0.1", puerto_ws)
    threading.Thread(target=servidor_ws.serve_forever, daemon=True).start()
    rutas = Rutas(tmp_path / "c.toml", tmp_path / "e.json", tmp_path / "d.json", dir_corto)
    config = Config(raiz_musica=tmp_path / "nada", puerto=puerto_libre(), avisos=False,
                    spotify=ConfigSpotify(soloist_ws=f"ws://127.0.0.1:{puerto_ws}", api_url="http://127.0.0.1:9/v1"))
    parar, hilo = _servir_en_hilo(config, rutas)
    try:
        assert conectado.wait(5) and (dir_corto / "estatica.wav").exists()
    finally:
        parar.set()
        hilo.join(5)
        servidor_ws.shutdown()
    assert not hilo.is_alive()
    fin = time.monotonic() + 3
    while _hilos_soloist() and time.monotonic() < fin:
        time.sleep(0.05)
    assert _hilos_soloist() == []


def _mpris_next(direccion):
    import asyncio
    from dbus_fast import Message, MessageType
    from dbus_fast.aio import MessageBus

    async def llamar_next():
        bus = await MessageBus(bus_address=direccion).connect()
        try:
            r = await bus.call(Message(destination="org.mpris.MediaPlayer2.cassette_fm",
                                       path="/org/mpris/MediaPlayer2", interface="org.mpris.MediaPlayer2.Player",
                                       member="Next"))
            assert r.message_type == MessageType.METHOD_RETURN, r.body
        finally:
            bus.disconnect()
    asyncio.run(llamar_next())


def test_servir_publica_mpris_y_next_cambia_de_emisora(tmp_path, dir_corto, crear_mp3, bus_privado):
    musica = tmp_path / "musica"
    crear_mp3(musica / "A" / "a.mp3", 30, titulo="Tema A")
    crear_mp3(musica / "B" / "b.mp3", 30, titulo="Tema B")
    rutas = Rutas(config=tmp_path / "config.toml", estado=tmp_path / "st" / "estado.json",
                  cache=tmp_path / "cache" / "d.json", runtime=dir_corto)
    puerto = puerto_libre()
    parar = threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(
        config=Config(raiz_musica=musica, puerto=puerto, avisos=False), rutas=rutas,
        parar=parar, extra_args_mpv=["--ao=null"], bus_mpris=bus_privado), daemon=True)
    hilo.start()
    try:
        esperar_servicio(puerto)
        assert llamar(puerto, "POST", "/encender")["estacion"] == "A"
        _mpris_next(bus_privado)
        fin = time.monotonic() + 3
        while llamar(puerto, "GET", "/estado")["estacion"] != "B" and time.monotonic() < fin:
            time.sleep(0.05)
        assert llamar(puerto, "GET", "/estado")["estacion"] == "B"
    finally:
        parar.set()
        hilo.join(5)
    assert not hilo.is_alive()
    assert not any(t.name == "mpris" and t.is_alive() for t in threading.enumerate())


def test_servir_sin_bus_igual_arranca(tmp_path, dir_corto, caplog):
    rutas = Rutas(config=tmp_path / "c.toml", estado=tmp_path / "e.json",
                  cache=tmp_path / "d.json", runtime=dir_corto)
    puerto = puerto_libre()
    parar = threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(
        config=Config(raiz_musica=tmp_path / "x", puerto=puerto, avisos=False), rutas=rutas,
        parar=parar, extra_args_mpv=["--ao=null"], bus_mpris=f"unix:path={tmp_path}/no-hay"), daemon=True)
    with caplog.at_level("WARNING", logger="cassette_fm"):
        hilo.start()
        try:
            assert esperar_servicio(puerto)["encendida"] is False
            assert "MPRIS" in caplog.text
        finally:
            parar.set()
            hilo.join(5)
    assert not hilo.is_alive()


class RouterDeServicioFalso:
    instancias = []

    def __init__(self, sink="radio_virtual"):
        self.sink = sink
        self.llamadas = []
        self.local_monitor_enabled = False
        RouterDeServicioFalso.instancias.append(self)

    def create_bus(self): self.llamadas.append("bus")
    def env(self): return {"PULSE_SINK": "radio_virtual"}
    def set_local_volume(self, p): self.llamadas.append(f"vol {p}")
    def enable_local_monitor(self): self.local_monitor_enabled = True; self.llamadas.append("on")
    def disable_local_monitor(self): self.local_monitor_enabled = False; self.llamadas.append("off")
    def close(self): self.llamadas.append("close")


def test_servir_con_bus_de_audio_crea_el_bus_expone_el_monitor_y_lo_cierra(tmp_path, dir_corto, crear_mp3, monkeypatch):
    RouterDeServicioFalso.instancias.clear()
    monkeypatch.setattr(servicio, "AudioRouter", RouterDeServicioFalso)
    musica = tmp_path / "musica"
    crear_mp3(musica / "A" / "a.mp3", 30, titulo="Tema A")
    rutas = Rutas(config=tmp_path / "config.toml", estado=tmp_path / "st" / "estado.json",
                  cache=tmp_path / "cache" / "d.json", runtime=dir_corto)
    puerto = puerto_libre()
    parar = threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(
        config=Config(raiz_musica=musica, puerto=puerto, avisos=False, bus_audio=True), rutas=rutas,
        parar=parar, extra_args_mpv=["--ao=null"]), daemon=True)
    hilo.start()
    try:
        assert esperar_servicio(puerto)["monitor_local"] is False        # arranca sin oyente local
        assert llamar(puerto, "POST", "/monitor", {"activo": True})["monitor_local"] is True
        assert json.loads(rutas.estado.read_text())["monitor_local"] is True
        assert llamar(puerto, "POST", "/monitor", {"activo": False})["monitor_local"] is False
        assert json.loads(rutas.estado.read_text())["monitor_local"] is False
    finally:
        parar.set()
        hilo.join(3)
    (router,) = RouterDeServicioFalso.instancias
    assert router.llamadas[0] == "bus" and router.llamadas[-1] == "close"


def test_servir_sin_pactl_arranca_igual_sin_bus(tmp_path, dir_corto, crear_mp3, monkeypatch, caplog):
    from cassette_fm.audio_router import AudioRouterError

    class SinPactl(RouterDeServicioFalso):
        def create_bus(self): raise AudioRouterError("no se encontró `pactl`")

    monkeypatch.setattr(servicio, "AudioRouter", SinPactl)
    musica = tmp_path / "musica"
    crear_mp3(musica / "A" / "a.mp3", 30, titulo="Tema A")
    rutas = Rutas(config=tmp_path / "config.toml", estado=tmp_path / "st" / "estado.json",
                  cache=tmp_path / "cache" / "d.json", runtime=dir_corto)
    puerto = puerto_libre()
    parar = threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(
        config=Config(raiz_musica=musica, puerto=puerto, avisos=False, bus_audio=True), rutas=rutas,
        parar=parar, extra_args_mpv=["--ao=null"]), daemon=True)
    hilo.start()
    try:
        assert "monitor_local" not in esperar_servicio(puerto)
        assert "bus_audio = false" in caplog.text      # el error recomienda cómo apagarlo
    finally:
        parar.set()
        hilo.join(3)


def test_servir_de_desarrollo_usa_su_bus_y_no_se_anuncia_por_mpris(tmp_path, dir_corto, crear_mp3, monkeypatch):
    """La instancia de desarrollo convive con la de siempre: otro sink y sin MPRIS ni teclas multimedia."""
    RouterDeServicioFalso.instancias.clear()
    monkeypatch.setattr(servicio, "AudioRouter", RouterDeServicioFalso)

    class MprisProhibido:
        def __init__(self, *a, **kw):
            raise AssertionError("con mpris = false no se crea el servicio MPRIS")

    monkeypatch.setattr(servicio, "ServicioMpris", MprisProhibido)
    musica = tmp_path / "musica"
    crear_mp3(musica / "A" / "a.mp3", 30, titulo="Tema A")
    rutas = Rutas(config=tmp_path / "config.toml", estado=tmp_path / "st" / "estado.json",
                  cache=tmp_path / "cache" / "d.json", runtime=dir_corto)
    puerto = puerto_libre()
    parar = threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(
        config=Config(raiz_musica=musica, puerto=puerto, avisos=False, bus_audio=True, bus_nombre="radio_dev",
                      mpris=False), rutas=rutas, parar=parar, extra_args_mpv=["--ao=null"]), daemon=True)
    hilo.start()
    try:
        assert esperar_servicio(puerto)["estaciones"] == ["A"]
    finally:
        parar.set()
        hilo.join(3)
    assert not hilo.is_alive()
    (router,) = RouterDeServicioFalso.instancias
    assert router.sink == "radio_dev"


# --- radio por la LAN ---

class DifusorDeServicioFalso:
    def __init__(self):
        self.revisiones = 0
        self.cerrado = False

    def revisar_fuente(self): self.revisiones += 1
    def suscribir(self): raise AssertionError("no se usa")
    def desuscribir(self, cola): pass
    def cerrar(self): self.cerrado = True
    def cortar_oyentes(self): self.cortados = getattr(self, "cortados", 0) + 1


class RadioDeLan:
    encendida = True

    def estado(self): return {"encendida": True, "estacion": "A", "estaciones": ["A"]}
    def estaciones(self): return []
    def escuchar_cambios(self, funcion): pass
    def publicada(self, nombre): return False
    def pieza_lista(self): self.piezas_listas = getattr(self, "piezas_listas", 0) + 1
    def poner_fuera_del_aire(self, valor): self.fuera = valor
    def corte_listo(self, pista, fifo, inicio): self.cortes = getattr(self, "cortes", []) + [(pista, fifo, inicio)]
    def corte_fallido(self, pista, fifo): self.cortes_fallidos = getattr(self, "cortes_fallidos", []) + [(pista, fifo)]


def _rutas_lan(tmp_path):
    return Rutas(config=tmp_path / "c" / "config.toml", estado=tmp_path / "e.json", cache=tmp_path / "d.json",
                 runtime=tmp_path)


def _http(puerto, ruta="/status", token=None):
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", puerto, timeout=3)
    c.request("GET", ruta, headers={"Authorization": f"Bearer {token}"} if token else {})
    r = c.getresponse()
    r.read()
    c.close()
    return r.status


def _lan(puerto, **kw):
    from cassette_fm.config import ConfigLan
    return Config(bus_audio=True, lan=ConfigLan(activo=True, puerto=puerto, escuchar=kw.pop("escuchar", "127.0.0.1"), **kw))


def test_lan_apagado_no_abre_ningun_puerto(tmp_path):
    assert servicio.iniciar_lan(Config(), _rutas_lan(tmp_path), RadioDeLan(), object()) is None


def test_lan_con_bus_arranca_en_el_puerto_y_exige_la_clave(tmp_path):
    rutas, puerto, difusor = _rutas_lan(tmp_path), puerto_libre(), DifusorDeServicioFalso()
    cerrar = servicio.iniciar_lan(_lan(puerto), rutas, RadioDeLan(), object(), crear_difusor=lambda *a, **k: difusor)
    try:
        assert esperar(lambda: _intentar(lambda: _http(puerto)) == 401)
        token = rutas.lan_token.read_text().strip()
        assert _http(puerto, token=token) == 200
        assert esperar(lambda: difusor.revisiones >= 1, 3)
    finally:
        cerrar()
    assert difusor.cerrado
    with pytest.raises(OSError):
        _http(puerto)


def _intentar(f):
    try:
        return f()
    except OSError:
        return None


def esperar(condicion, timeout=3.0):
    fin = time.monotonic() + timeout
    while time.monotonic() < fin:
        if condicion():
            return True
        time.sleep(0.02)
    return False


def test_lan_usa_el_difusor_160_del_registro_y_no_lo_cierra(tmp_path):
    class Registro:
        def __init__(self):
            self.pedidos, self.cerrado, self.difusor = [], False, DifusorDeServicioFalso()

        def de(self, kbps):
            self.pedidos.append(kbps)
            return self.difusor

        def revisar_fuente(self): pass
        def cortar_oyentes(self): pass
        def cerrar(self): self.cerrado = True

    registro, puerto = Registro(), puerto_libre()
    cerrar = servicio.iniciar_lan(_lan(puerto), _rutas_lan(tmp_path), RadioDeLan(), object(), difusores=registro)
    try:
        assert esperar(lambda: _intentar(lambda: _http(puerto)) == 401)
    finally:
        cerrar()
    assert set(registro.pedidos) == {160} and not registro.cerrado and not registro.difusor.cerrado


def test_lan_sin_bus_no_abre_el_puerto_y_deja_el_error_en_el_log(tmp_path, caplog):
    puerto = puerto_libre()
    assert servicio.iniciar_lan(_lan(puerto), _rutas_lan(tmp_path), RadioDeLan(), None) is None
    assert "bus_audio" in caplog.text and _intentar(lambda: _http(puerto)) is None


def test_si_la_ip_de_tailscale_aparece_despues_el_servidor_reintenta(tmp_path):
    puerto, difusor, llamadas = puerto_libre(), DifusorDeServicioFalso(), []

    def ip_ts():
        llamadas.append(1)
        return "127.0.0.1" if len(llamadas) > 3 else None

    cerrar = servicio.iniciar_lan(_lan(puerto, escuchar="auto"), _rutas_lan(tmp_path), RadioDeLan(), object(),
                                  crear_difusor=lambda *a, **k: difusor, ip_ts=ip_ts, tailscale_instalado=lambda: True,
                                  intervalo_reintento=0.05)
    try:
        assert esperar(lambda: _intentar(lambda: _http(puerto)) == 401)
        assert len(llamadas) > 3
    finally:
        cerrar()


def test_el_bind_que_falla_reintenta_en_vez_de_caerse(tmp_path):
    import socket as _s
    puerto, difusor = puerto_libre(), DifusorDeServicioFalso()
    ocupado = _s.socket()
    ocupado.bind(("127.0.0.1", puerto))
    ocupado.listen()
    cerrar = servicio.iniciar_lan(_lan(puerto), _rutas_lan(tmp_path), RadioDeLan(), object(),
                                  crear_difusor=lambda *a, **k: difusor, intervalo_reintento=0.05)
    try:
        time.sleep(0.3)
        ocupado.close()
        assert esperar(lambda: _intentar(lambda: _http(puerto)) == 401)
    finally:
        cerrar()


def test_regenerar_la_clave_rige_sin_reiniciar_y_corta_a_los_oyentes(tmp_path):
    from cassette_fm import lan_acceso
    rutas, puerto, difusor = _rutas_lan(tmp_path), puerto_libre(), DifusorDeServicioFalso()
    cerrar = servicio.iniciar_lan(_lan(puerto), rutas, RadioDeLan(), object(), crear_difusor=lambda *a, **k: difusor,
                                  intervalo_revision=0.05)
    try:
        vieja = rutas.lan_token.read_text().strip()
        assert esperar(lambda: _intentar(lambda: _http(puerto, token=vieja)) == 200)
        nueva = lan_acceso.regenerar_token(rutas.lan_token)
        assert esperar(lambda: _intentar(lambda: _http(puerto, token=nueva)) == 200)
        assert _http(puerto, token=vieja) == 401
        assert esperar(lambda: getattr(difusor, "cortados", 0) >= 1)
    finally:
        cerrar()


def test_lan_con_las_cadenas_del_sitio(tmp_path):
    import http.client
    import json

    class AjenasFalsas:
        def directorio(self):
            return [{"usuario": "juan", "nombre": "Juan", "emisoras": [{"nombre": "Rock", "icono": None}]}]

        def presencia(self):
            return []

    rutas, puerto = _rutas_lan(tmp_path), puerto_libre()
    cerrar = servicio.iniciar_lan(_lan(puerto), rutas, RadioDeLan(), object(), crear_difusor=lambda *a, **k: DifusorDeServicioFalso(),
                                  ajenas=AjenasFalsas(), propio="ana", iconos_ajenos=None)
    try:
        assert esperar(lambda: _intentar(lambda: _http(puerto)) == 401)
        c = http.client.HTTPConnection("127.0.0.1", puerto, timeout=3)
        c.request("GET", "/api/cadenas", headers={"Authorization": f"Bearer {rutas.lan_token.read_text().strip()}"})
        r = c.getresponse()
        cadenas = json.loads(r.read())["cadenas"]
        c.close()
        assert r.status == 200 and [x["usuario"] for x in cadenas] == ["ana", "juan"]
    finally:
        cerrar()


def test_servir_arranca_el_sitio_antes_que_la_lan_y_se_la_pasa(tmp_path, dir_corto, crear_mp3, monkeypatch):
    orden, recibido = [], {}
    class AjenasFalsas:
        def bajar_icono(self, usuario, nombre, version): return None

    ajenas = AjenasFalsas()

    def iniciar_sitio(config, rutas, radio, router, difusores, dj_de, crear_puente=None, webrtc=None, ganancia_de=None,
                     compartido=None):
        orden.append("sitio")
        recibido["ganancia_de"] = ganancia_de
        return (lambda: None), (lambda: {"usuario": "ana"}), ajenas

    def iniciar_lan(config, rutas, radio, router, difusores=None, **kw):
        orden.append("lan")
        recibido.update(kw)

    monkeypatch.setattr(servicio, "iniciar_sitio", iniciar_sitio)
    monkeypatch.setattr(servicio, "iniciar_lan", iniciar_lan)
    puerto, parar, hilo = _servir_con_musica(tmp_path, dir_corto, crear_mp3)
    try:
        esperar_servicio(puerto)
    finally:
        parar.set()
        hilo.join(3)
    assert orden == ["sitio", "lan"]
    # la normalización de cada tema va en su pieza: el sitio recibe la del normalizador (que mide si falta)
    assert getattr(recibido["ganancia_de"], "__name__", None) == "ganancia_de_pieza"
    assert recibido["ajenas"] is ajenas and recibido["propio"]() == "ana"
    assert recibido["iconos_ajenos"] is not None


def test_si_iniciar_lan_falla_el_servicio_local_sigue_andando(tmp_path, dir_corto, crear_mp3, monkeypatch):
    def explota(*a, **k):
        raise PermissionError("no se puede escribir lan.token")

    monkeypatch.setattr(servicio, "iniciar_lan", explota)
    musica = tmp_path / "musica"
    crear_mp3(musica / "A" / "a.mp3", 30, titulo="Tema A")
    rutas = Rutas(config=tmp_path / "config.toml", estado=tmp_path / "st" / "estado.json",
                  cache=tmp_path / "cache" / "d.json", runtime=dir_corto)
    puerto, parar = puerto_libre(), threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(
        config=Config(raiz_musica=musica, puerto=puerto, avisos=False), rutas=rutas, parar=parar,
        extra_args_mpv=["--ao=null"]), daemon=True)
    hilo.start()
    try:
        assert esperar_servicio(puerto)["estaciones"] == ["A"]
    finally:
        parar.set()
        hilo.join(3)


# --- último recurso: reiniciar el servicio y retomar la emisora ---

class RadioFalsaRecuperacion:
    def __init__(self):
        self.ultimo_recurso = None
        self.sintonizadas = []

    def sintonizar(self, nombre, oir_aca=True):
        self.sintonizadas.append((nombre, oir_aca))


def _rutas(tmp_path):
    return Rutas(config=tmp_path / "config.toml", estado=tmp_path / "st" / "estado.json",
                 cache=tmp_path / "cache" / "d.json", runtime=tmp_path / "rt")


def test_preparar_recuperacion_conecta_el_ultimo_recurso_de_la_radio(tmp_path, monkeypatch):
    from cassette_fm import recuperacion
    from cassette_fm.biblioteca import Estacion
    pedidos = []
    monkeypatch.setattr(recuperacion, "pedir_reinicio", lambda ruta, estacion, motivo, **kw: pedidos.append((ruta, estacion, motivo)) or True)
    rutas, radio = _rutas(tmp_path), RadioFalsaRecuperacion()
    assert servicio.preparar_recuperacion(radio, rutas, soloist=None) is None        # sin marcador no hay nada que retomar
    assert radio.ultimo_recurso(Estacion("Power", (), fuente="spotify"), "no suena") is True
    assert pedidos == [(rutas.reinicio, "Power", "no suena")]
    assert not radio.ultimo_recurso(Estacion("Carpeta", (), fuente="carpeta"), "sin temas")     # reiniciar no lo arregla
    assert len(pedidos) == 1


def test_preparar_recuperacion_retoma_la_emisora_cuando_soloist_esta_listo(tmp_path):
    from cassette_fm import recuperacion
    rutas, radio = _rutas(tmp_path), RadioFalsaRecuperacion()
    assert recuperacion.pedir_reinicio(rutas.reinicio, "Power F.M.", "no suena", bajo_systemd=lambda: True, reiniciar=lambda: None)
    soloist = type("S", (), {"conectado": True})()
    hilo = servicio.preparar_recuperacion(radio, rutas, soloist)
    hilo.join(5)
    assert radio.sintonizadas == [("Power F.M.", False)]
    assert servicio.preparar_recuperacion(RadioFalsaRecuperacion(), rutas, soloist) is None       # una sola vez


def test_servir_retoma_la_emisora_tras_un_reinicio_por_falla(tmp_path, dir_corto, crear_mp3):
    from cassette_fm import recuperacion
    musica = tmp_path / "musica"
    crear_mp3(musica / "A" / "a.mp3", 30, titulo="Tema A")
    crear_mp3(musica / "B" / "b.mp3", 30, titulo="Tema B")
    rutas = Rutas(config=tmp_path / "config.toml", estado=tmp_path / "st" / "estado.json",
                  cache=tmp_path / "cache" / "d.json", runtime=dir_corto)
    recuperacion.pedir_reinicio(rutas.reinicio, "B", "no suena", bajo_systemd=lambda: True, reiniciar=lambda: None)
    puerto, parar = puerto_libre(), threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(
        config=Config(raiz_musica=musica, puerto=puerto, avisos=False), rutas=rutas,
        parar=parar, extra_args_mpv=["--ao=null"]), daemon=True)
    hilo.start()
    try:
        esperar_servicio(puerto)
        fin = time.monotonic() + 5
        estado = llamar(puerto, "GET", "/estado")
        while not estado["encendida"] and time.monotonic() < fin:
            time.sleep(0.05)
            estado = llamar(puerto, "GET", "/estado")
        assert estado["encendida"] is True and estado["estacion"] == "B"      # arrancó en silencio pero retomó la emisora
    finally:
        parar.set()
        hilo.join(10)


# --- radio por oyentes: el vigilante, el despertar por conexión y el arranque sin oyente local ---

def _servir_con_bus(tmp_path, dir_corto, crear_mp3, monkeypatch, estado_guardado=None, **cfg):
    RouterDeServicioFalso.instancias.clear()
    monkeypatch.setattr(servicio, "AudioRouter", RouterDeServicioFalso)
    musica = tmp_path / "musica"
    crear_mp3(musica / "A" / "a.mp3", 30, titulo="Tema A")
    rutas = Rutas(config=tmp_path / "config.toml", estado=tmp_path / "st" / "estado.json",
                  cache=tmp_path / "cache" / "d.json", runtime=dir_corto)
    if estado_guardado is not None:
        rutas.estado.parent.mkdir(parents=True, exist_ok=True)
        rutas.estado.write_text(json.dumps(estado_guardado))
    puerto = puerto_libre()
    parar = threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(
        config=Config(raiz_musica=musica, puerto=puerto, avisos=False, bus_audio=True, **cfg), rutas=rutas,
        parar=parar, extra_args_mpv=["--ao=null"]), daemon=True)
    hilo.start()
    return rutas, puerto, parar, hilo


def _esperar_estado(puerto, condicion, segundos=5.0):
    fin = time.monotonic() + segundos
    while time.monotonic() < fin:
        estado = llamar(puerto, "GET", "/estado")
        if condicion(estado):
            return estado
        time.sleep(0.05)
    raise AssertionError(f"el estado no llegó a lo esperado: {estado}")


def test_con_bus_la_radio_se_duerme_sola_sin_oyentes(tmp_path, dir_corto, crear_mp3, monkeypatch):
    _, puerto, parar, hilo = _servir_con_bus(tmp_path, dir_corto, crear_mp3, monkeypatch, segundos_hasta_dormir=0.3)
    try:
        esperar_servicio(puerto)
        assert "vigilante-oyentes" in _nombres_de_hilos()
        assert llamar(puerto, "POST", "/encender")["encendida"] is True
        llamar(puerto, "POST", "/silenciar")
        _esperar_estado(puerto, lambda e: e["encendida"] is False)
    finally:
        parar.set()
        hilo.join(3)


def test_con_bus_con_el_monitor_prendido_no_se_duerme(tmp_path, dir_corto, crear_mp3, monkeypatch):
    _, puerto, parar, hilo = _servir_con_bus(tmp_path, dir_corto, crear_mp3, monkeypatch, segundos_hasta_dormir=0.3)
    try:
        esperar_servicio(puerto)
        llamar(puerto, "POST", "/encender")
        time.sleep(1.5)                       # cinco veces la gracia
        assert llamar(puerto, "GET", "/estado")["encendida"] is True
    finally:
        parar.set()
        hilo.join(3)


def test_arranca_con_el_monitor_apagado_aunque_el_estado_guardado_lo_tenga_prendido(tmp_path, dir_corto, crear_mp3,
                                                                                    monkeypatch):
    _, puerto, parar, hilo = _servir_con_bus(tmp_path, dir_corto, crear_mp3, monkeypatch,
                                             estado_guardado={"monitor_local": True})
    try:
        assert esperar_servicio(puerto)["monitor_local"] is False
    finally:
        parar.set()
        hilo.join(3)


def test_tras_un_reinicio_de_recuperacion_conserva_el_monitor_guardado(tmp_path, dir_corto, crear_mp3, monkeypatch):
    rutas_previas = Rutas(config=tmp_path / "config.toml", estado=tmp_path / "st" / "estado.json",
                          cache=tmp_path / "cache" / "d.json", runtime=dir_corto)
    rutas_previas.estado.parent.mkdir(parents=True, exist_ok=True)
    rutas_previas.reinicio.write_text(json.dumps({"cuando": time.time(), "estacion": "A", "retomado": False}))
    _, puerto, parar, hilo = _servir_con_bus(tmp_path, dir_corto, crear_mp3, monkeypatch,
                                             estado_guardado={"monitor_local": True})
    try:
        assert esperar_servicio(puerto)["monitor_local"] is True
    finally:
        parar.set()
        hilo.join(3)


def test_sin_bus_no_hay_vigilante(tmp_path, dir_corto, crear_mp3):
    musica = tmp_path / "musica"
    crear_mp3(musica / "A" / "a.mp3", 30, titulo="Tema A")
    rutas, parar, hilo = _arrancar(tmp_path, dir_corto, Config(raiz_musica=musica, puerto=puerto_libre(), avisos=False,
                                                               bus_audio=False))
    try:
        time.sleep(0.5)
        assert "vigilante-oyentes" not in _nombres_de_hilos()
    finally:
        parar.set()
        hilo.join(3)


def test_los_difusores_despiertan_a_la_radio_y_su_conteo_llega_a_oyentes_red(tmp_path, dir_corto, crear_mp3,
                                                                             monkeypatch):
    from cassette_fm.config import ConfigLan

    class DifusorMudo:
        def cortar_oyentes(self): pass

    class RegistroFalso:
        ultimo = None
        total = 0

        def __init__(self, fuente, crear=None, **opciones):
            self.opciones = opciones
            RegistroFalso.ultimo = self

        def de(self, kbps): return DifusorMudo()
        def total_oyentes(self): return RegistroFalso.total
        def revisar_fuente(self): pass
        def cerrar(self): pass

    monkeypatch.setattr(servicio, "Difusores", RegistroFalso)
    musica = tmp_path / "musica"
    _, puerto, parar, hilo = _servir_con_bus(tmp_path, dir_corto, crear_mp3, monkeypatch,
                                             lan=ConfigLan(activo=True, puerto=puerto_libre(), escuchar="127.0.0.1"))
    try:
        assert esperar_servicio(puerto)["encendida"] is False
        RegistroFalso.total = 2
        assert llamar(puerto, "GET", "/estado")["oyentes_red"] == 2
        RegistroFalso.ultimo.opciones["al_conectarse"]()          # se conecta alguien a /stream: la radio despierta
        assert llamar(puerto, "GET", "/estado")["encendida"] is True
    finally:
        parar.set()
        hilo.join(3)


def test_el_webrtc_cuenta_como_oyentes_de_la_red_despierta_a_la_radio_y_se_revisa_y_cierra(tmp_path, dir_corto,
                                                                                          crear_mp3, monkeypatch):
    class DifusorMudo:
        def cortar_oyentes(self): pass

    class DifusoresFalsos:
        def __init__(self, fuente, crear=None, **opciones): pass
        def de(self, kbps): return DifusorMudo()
        def total_oyentes(self): return 1
        def revisar_fuente(self): pass
        def cerrar(self): pass

    class ReceptorFalso:
        ultimo = None

        def __init__(self, fuente_actual, dispositivo="", al_conectarse=None, **kw):
            self.fuente_actual, self.dispositivo, self.al_conectarse = fuente_actual, dispositivo, al_conectarse
            self.disponible, self.oyentes, self.revisiones, self.cerrado = True, 2, 0, False
            self.opciones = kw
            ReceptorFalso.ultimo = self

        def cantidad_oyentes(self): return self.oyentes
        def revisar_fuente(self): self.revisiones += 1
        def cerrar(self): self.cerrado = True

    recibido = {}

    def iniciar_sitio(config, rutas, radio, router, difusores, dj_de, crear_puente=None, webrtc=None, ganancia_de=None,
                     compartido=None):
        recibido["webrtc"] = webrtc

    monkeypatch.setattr(servicio, "Difusores", DifusoresFalsos)
    monkeypatch.setattr(servicio, "ReceptorWebRTC", ReceptorFalso)
    monkeypatch.setattr(servicio, "iniciar_sitio", iniciar_sitio)
    (tmp_path / "cuenta.json").write_text("{}")             # hay cuenta del sitio: ahí se ofrece el audio por WebRTC
    _, puerto, parar, hilo = _servir_con_bus(tmp_path, dir_corto, crear_mp3, monkeypatch)
    try:
        estado = esperar_servicio(puerto)
        receptor = ReceptorFalso.ultimo
        assert recibido["webrtc"] is receptor and receptor.dispositivo == "radio_virtual.monitor"
        assert receptor.opciones == {"max_invitados": 3}          # `invitados_max` de la config
        assert estado["webrtc"] is True and estado["oyentes_red"] == 3 and estado["encendida"] is False
        assert receptor.fuente_actual() == "estatica"
        receptor.al_conectarse()                                # se abre una conexión: la radio despierta
        assert llamar(puerto, "GET", "/estado")["encendida"] is True
        assert receptor.fuente_actual() == "monitor"
        assert _esperar_estado(puerto, lambda e: receptor.revisiones > 0)
        receptor.disponible = False
        assert llamar(puerto, "GET", "/estado")["webrtc"] is False
    finally:
        parar.set()
        hilo.join(3)
    assert ReceptorFalso.ultimo.cerrado


def test_sin_cuenta_del_sitio_no_hay_webrtc(tmp_path, dir_corto, crear_mp3, monkeypatch):
    creados = []
    monkeypatch.setattr(servicio, "ReceptorWebRTC", lambda *a, **k: creados.append(1))
    _, puerto, parar, hilo = _servir_con_bus(tmp_path, dir_corto, crear_mp3, monkeypatch)
    try:
        assert esperar_servicio(puerto)["webrtc"] is False
    finally:
        parar.set()
        hilo.join(3)
    assert creados == []


# --- puente al sitio central ---

class PuenteFalso:
    creados = []

    def __init__(self, radio, difusores, sitio, token, publica, dj_de, usuario=None, secreto=None):
        self.radio, self.difusores, self.sitio, self.token = radio, difusores, sitio, token
        self.publica, self.dj_de, self._usuario, self.secreto = publica, dj_de, usuario, secreto
        self.iniciado = self.cerrado = False
        PuenteFalso.creados.append(self)

    al_mensaje = ajenas = al_oyentes_mp3 = creador = origenes = al_conexion = None
    desfase_reloj = 1.5
    ubicacion = zona = None

    def conectado(self): return True
    consultas = []

    def consultar(self, mensaje, respuesta, timeout=10.0):
        PuenteFalso.consultas.append((mensaje, respuesta, timeout))
        return {"tipo": respuesta}

    def iniciar(self): self.iniciado = True
    def cerrar(self): self.cerrado = True
    def publica_emisora(self, nombre): return nombre == "Rock"
    def operar(self, op): self.operaciones = getattr(self, "operaciones", []) + [op]
    def usuario(self): return "ana"
    enviado = None

    def dj_enviado(self, nombre):
        if self.enviado is not None:
            return self.enviado
        from cassette_fm.dj_publicado import publicar_dj
        return publicar_dj(self.dj_de(nombre), None, None)

    def pedir_emisora(self, usuario, nombre, timeout=10.0): return {"ok": False, "error": "no"}
    def bajar_icono(self, usuario, nombre, version): return ("image/png", f"{usuario}/{nombre}/{version}".encode())

    def info(self):
        return {"conectado": True, "conectado_hace": 12.0, "error": None, "subiendo": [96], "usuario": "ana",
                "publica": True, "piezas": True, "otra": "cosa"}


def _con_cuenta(rutas, publica=True):
    from cassette_fm import cuenta
    cuenta._guardar(rutas, cuenta.CuentaLocal(sitio="https://radio.ejemplo.com", usuario="ana", pc=3, publica=publica),
                    "token-de-la-pc")


def _dj_de(nombre):
    from cassette_fm.config import ConfigDJ
    return ConfigDJ()


def test_sin_cuenta_no_hay_puente(tmp_path):
    PuenteFalso.creados.clear()
    antes = set(threading.enumerate())
    assert servicio.iniciar_sitio(Config(bus_audio=True), _rutas_lan(tmp_path), RadioDeLan(), object(), object(),
                                  _dj_de, crear_puente=PuenteFalso) is None
    assert PuenteFalso.creados == [] and set(threading.enumerate()) == antes


def test_con_cuenta_arranca_el_puente_y_cierra(tmp_path):
    PuenteFalso.creados.clear()
    rutas, radio, difusores = _rutas_lan(tmp_path), RadioDeLan(), object()
    _con_cuenta(rutas, publica=False)
    cerrar, info, ajenas = servicio.iniciar_sitio(Config(bus_audio=True), rutas, radio, object(), difusores, _dj_de,
                                                  crear_puente=PuenteFalso)
    p = PuenteFalso.creados[0]
    assert p.iniciado and p.radio is radio and p.difusores is difusores and p.dj_de is _dj_de
    assert (p.sitio, p.token(), p.publica, p._usuario) == ("https://radio.ejemplo.com", "token-de-la-pc", False, "ana")
    assert info() == {"conectado": True, "conectado_hace": 12.0, "error": None, "subiendo": [96], "usuario": "ana",
                      "publica": True, "piezas": True}
    cerrar()
    assert p.cerrado


def test_iniciar_sitio_le_pasa_al_puente_el_secreto_de_las_piezas(tmp_path):
    PuenteFalso.creados.clear()
    rutas = _rutas_lan(tmp_path)
    _con_cuenta(rutas)
    cerrar, _, _ = servicio.iniciar_sitio(Config(bus_audio=True), rutas, RadioDeLan(), object(), object(), _dj_de,
                                          crear_puente=PuenteFalso)
    assert rutas.secreto_piezas.read_bytes() == PuenteFalso.creados[0].secreto and len(PuenteFalso.creados[0].secreto) == 32
    cerrar()


def test_iniciar_sitio_conecta_el_creador_de_emisoras_de_la_web_y_lo_cierra(tmp_path, monkeypatch):
    from cassette_fm.emisora_web import CreadorWeb
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))        # sin el config de cassette-dj del usuario
    PuenteFalso.creados.clear()
    rutas = _rutas_lan(tmp_path)
    _con_cuenta(rutas)
    cerrar, _, _ = servicio.iniciar_sitio(Config(bus_audio=True, raiz_musica=tmp_path / "nada"), rutas, RadioDeLan(),
                                          object(), object(), _dj_de, crear_puente=PuenteFalso)
    p = PuenteFalso.creados[0]
    assert isinstance(p.creador, CreadorWeb) and p.origenes() == {"carpetas": [], "voces": []}
    hilo = p.creador._hilo
    assert hilo.is_alive()
    cerrar()
    assert not hilo.is_alive()


def _hilos_de_la_ventana():
    return [h for h in threading.enumerate() if h.name == "piezas-ventana" and h.is_alive()]


def test_iniciar_sitio_arranca_la_ventana_de_piezas_y_la_cierra(tmp_path):
    from cassette_fm.ventana_piezas import VentanaPiezas
    PuenteFalso.creados.clear()
    PuenteFalso.consultas.clear()
    rutas = _rutas_lan(tmp_path)
    _con_cuenta(rutas)
    cerrar, _, _ = servicio.iniciar_sitio(Config(bus_audio=True, ventana_mp3=7, subida_piezas_kbps=900), rutas,
                                          RadioDeLan(), object(), object(), _dj_de, crear_puente=PuenteFalso)
    try:
        p = PuenteFalso.creados[0]
        ventana = p.al_oyentes_mp3.__self__
        assert isinstance(ventana, VentanaPiezas) and p.al_oyentes_mp3 == ventana.al_oyentes
        assert (ventana._ventana, ventana._kbps, ventana._carpeta) == (7, 900, tmp_path / "piezas-subida")
        assert ventana._secreto == p.secreto and len(_hilos_de_la_ventana()) == 1
        ventana._consultar({"tipo": "consultar_piezas", "ids": []}, "piezas_estado")      # va al puente, con su `consultar`
        assert PuenteFalso.consultas[0][:2] == ({"tipo": "consultar_piezas", "ids": []}, "piezas_estado")
    finally:
        cerrar()
    assert _hilos_de_la_ventana() == []


def test_iniciar_sitio_sin_secreto_no_hay_ventana(tmp_path, monkeypatch):
    PuenteFalso.creados.clear()
    rutas = _rutas_lan(tmp_path)
    _con_cuenta(rutas)

    def sin_permisos(ruta):
        raise PermissionError("sin permisos")

    monkeypatch.setattr(servicio.piezas, "leer_secreto", sin_permisos)
    cerrar, _, _ = servicio.iniciar_sitio(Config(bus_audio=True), rutas, RadioDeLan(), object(), object(), _dj_de,
                                          crear_puente=PuenteFalso)
    assert PuenteFalso.creados[0].al_oyentes_mp3 is None and _hilos_de_la_ventana() == []
    cerrar()


def test_iniciar_sitio_conecta_ajenas(tmp_path):
    from cassette_fm.ajenas import Ajenas
    PuenteFalso.creados.clear()
    rutas, radio = _rutas_lan(tmp_path), RadioDeLan()
    _con_cuenta(rutas, publica=False)
    cerrar, info, ajenas = servicio.iniciar_sitio(Config(bus_audio=True), rutas, radio, object(), object(), _dj_de,
                                                  crear_puente=PuenteFalso)
    p = PuenteFalso.creados[0]
    assert isinstance(ajenas, Ajenas) and p.ajenas is ajenas and p.al_mensaje == ajenas.al_mensaje
    assert radio.publicada == p.publica_emisora and radio.rotar_ajena == ajenas.rotar
    radio.operar_agenda({"op": "saltar"})                  # la agenda compartida va al sitio por el puente
    assert p.operaciones == [{"op": "saltar"}] and radio.usuario == p.usuario and radio.usuario() == "ana"
    assert radio.desfase_sitio() == 1.5                    # la agenda compartida está en el reloj del sitio
    # propio y desfase salen del puente
    assert ajenas._propio() == "ana" and ajenas._desfase() == 1.5
    cerrar()


def test_ajenas_baja_los_iconos_por_el_puente(tmp_path):
    PuenteFalso.creados.clear()
    rutas = _rutas_lan(tmp_path)
    _con_cuenta(rutas, publica=False)
    cerrar, info, ajenas = servicio.iniciar_sitio(Config(bus_audio=True), rutas, RadioDeLan(), object(), object(),
                                                  _dj_de, crear_puente=PuenteFalso)
    assert ajenas.bajar_icono("juan", "Rock", "v1") == ("image/png", b"juan/Rock/v1")
    cerrar()


def test_el_servicio_sirve_las_cadenas_del_sitio(tmp_path, dir_corto, crear_mp3, monkeypatch):
    class AjenasFalsas:
        def directorio(self):
            return [{"usuario": "juan", "nombre": "Juan", "emisoras": [{"nombre": "Rock", "icono": None}]}]

        def presencia(self):
            return []

        def bajar_icono(self, usuario, nombre, version):
            return None

    def iniciar_sitio(config, rutas, radio, router, difusores, dj_de, crear_puente=None, webrtc=None, ganancia_de=None,
                     compartido=None):
        return (lambda: None), (lambda: {"usuario": "ana"}), AjenasFalsas()

    monkeypatch.setattr(servicio, "iniciar_sitio", iniciar_sitio)
    puerto, parar, hilo = _servir_con_musica(tmp_path, dir_corto, crear_mp3)
    try:
        esperar_servicio(puerto)
        cadenas = llamar(puerto, "GET", "/api/cadenas")["cadenas"]
        assert [c["usuario"] for c in cadenas] == ["ana", "juan"]
        assert [e["nombre"] for e in cadenas[0]["emisoras"]] == ["A"]
    finally:
        parar.set()
        hilo.join(3)


def test_cuenta_sin_bus_no_arranca(tmp_path, caplog):
    PuenteFalso.creados.clear()
    rutas = _rutas_lan(tmp_path)
    _con_cuenta(rutas)
    assert servicio.iniciar_sitio(Config(), rutas, RadioDeLan(), None, None, _dj_de, crear_puente=PuenteFalso) is None
    assert PuenteFalso.creados == [] and "bus_audio" in caplog.text


def test_cuenta_rota_no_arranca_y_lo_dice(tmp_path, caplog):
    PuenteFalso.creados.clear()
    rutas = _rutas_lan(tmp_path)
    _con_cuenta(rutas)
    rutas.cuenta.write_text("{roto")
    assert servicio.iniciar_sitio(Config(bus_audio=True), rutas, RadioDeLan(), object(), object(), _dj_de,
                                  crear_puente=PuenteFalso) is None
    assert PuenteFalso.creados == [] and "cassette registrar" in caplog.text
    assert "token-de-la-pc" not in caplog.text


def _servir_con_musica(tmp_path, dir_corto, crear_mp3):
    musica = tmp_path / "musica"
    crear_mp3(musica / "A" / "a.mp3", 30, titulo="Tema A")
    rutas = Rutas(config=tmp_path / "config.toml", estado=tmp_path / "st" / "estado.json",
                  cache=tmp_path / "cache" / "d.json", runtime=dir_corto)
    puerto, parar = puerto_libre(), threading.Event()
    hilo = threading.Thread(target=servir, kwargs=dict(
        config=Config(raiz_musica=musica, puerto=puerto, avisos=False), rutas=rutas, parar=parar,
        extra_args_mpv=["--ao=null"]), daemon=True)
    hilo.start()
    return puerto, parar, hilo


def test_estado_del_servicio_trae_el_sitio(tmp_path, dir_corto, crear_mp3, monkeypatch):
    llamadas, cerrados = [], []
    info = {"conectado": False, "conectado_hace": None, "error": "sin red", "subiendo": [], "usuario": "ana",
            "publica": True}

    def iniciar_sitio(config, rutas, radio, router, difusores, dj_de, crear_puente=None, webrtc=None, ganancia_de=None,
                     compartido=None):
        llamadas.append(dj_de)
        return (lambda: cerrados.append(1)), (lambda: info), None

    monkeypatch.setattr(servicio, "iniciar_sitio", iniciar_sitio)
    puerto, parar, hilo = _servir_con_musica(tmp_path, dir_corto, crear_mp3)
    try:
        assert esperar_servicio(puerto)["sitio"] == info
        assert callable(llamadas[0])
    finally:
        parar.set()
        hilo.join(3)
    assert cerrados == [1]


def test_si_iniciar_sitio_falla_el_servicio_local_sigue_andando(tmp_path, dir_corto, crear_mp3, monkeypatch):
    def explota(*a, **k):
        raise RuntimeError("se rompió el puente")

    monkeypatch.setattr(servicio, "iniciar_sitio", explota)
    puerto, parar, hilo = _servir_con_musica(tmp_path, dir_corto, crear_mp3)
    try:
        estado = esperar_servicio(puerto)
        assert estado["estaciones"] == ["A"] and "sitio" not in estado
    finally:
        parar.set()
        hilo.join(3)


def _hilos_de_la_bajada():
    return [h for h in threading.enumerate() if h.name == "piezas-bajada" and h.is_alive()]


def test_iniciar_sitio_arranca_la_bajada_de_piezas_y_la_cierra(tmp_path):
    from cassette_fm.bajada_piezas import BajadaPiezas
    PuenteFalso.creados.clear()
    PuenteFalso.consultas.clear()
    rutas = _rutas_lan(tmp_path)
    _con_cuenta(rutas)
    radio = RadioDeLan()
    cerrar, _, ajenas = servicio.iniciar_sitio(Config(bus_audio=True, cache_piezas_mb=77), rutas, radio, object(),
                                               object(), _dj_de, crear_puente=PuenteFalso)
    try:
        p = PuenteFalso.creados[0]
        bajada = p.al_piezas.__self__
        assert isinstance(bajada, BajadaPiezas) and p.al_piezas == bajada.al_empuje and ajenas._bajada is bajada
        assert (bajada._carpeta, bajada._tope) == (tmp_path / "piezas", 77 * 1024 * 1024)
        assert len(_hilos_de_la_bajada()) == 1
        bajada._al_lista()
        bajada._al_fuera_del_aire(True)
        assert radio.piezas_listas == 1 and radio.fuera is True
        assert bajada._runtime == rutas.runtime                                  # donde se crean los FIFO de las piezas en frío
        bajada._al_corte("pista", tmp_path / "fifo", 12.5)
        bajada._al_corte_fallido("pista", tmp_path / "fifo")
        assert radio.cortes == [("pista", tmp_path / "fifo", 12.5)] and radio.cortes_fallidos == [("pista", tmp_path / "fifo")]
        bajada._consultar({"tipo": "pedir_piezas", "ids": []}, "piezas")                  # va al puente
        assert PuenteFalso.consultas[0][:2] == ({"tipo": "pedir_piezas", "ids": []}, "piezas")
    finally:
        cerrar()
    assert _hilos_de_la_bajada() == []


class CapacidadEspia:
    """Reemplaza a `CapacidadSpotify` en el servicio: anota con qué se creó y cómo la usó."""
    ultima = None

    def __init__(self, config_spotify, cliente, *a, **kw):
        self.config_spotify, self.cliente = config_spotify, cliente
        self.al_cambiar = None
        self.arrancada_con = None
        self.disponible = False
        CapacidadEspia.ultima = self

    def puede(self):
        return self.disponible

    def arrancar(self, parar):
        self.arrancada_con = parar


def test_servir_conecta_la_capacidad_de_spotify_con_la_radio(tmp_path, dir_corto, monkeypatch):
    from cassette_fm.config import ConfigSpotify
    monkeypatch.setattr(servicio, "CapacidadSpotify", CapacidadEspia)
    rutas = Rutas(tmp_path / "c.toml", tmp_path / "e.json", tmp_path / "d.json", dir_corto)
    config = Config(raiz_musica=tmp_path / "nada", puerto=puerto_libre(), avisos=False,
                    spotify=ConfigSpotify(api_url="http://127.0.0.1:9/v1", soloist_ws="ws://127.0.0.1:9"))
    parar, hilo = _servir_en_hilo(config, rutas)
    try:
        capacidad = CapacidadEspia.ultima
        assert capacidad.config_spotify is config.spotify and capacidad.cliente is not None
        assert capacidad.arrancada_con is parar
        assert capacidad.al_cambiar.__name__ == "spotify_cambio"        # `Radio.spotify_cambio`
        assert llamar(config.puerto, "GET", "/estado")["spotify"] is False
        capacidad.disponible = True
        assert llamar(config.puerto, "GET", "/estado")["spotify"] is True
    finally:
        parar.set()
        hilo.join(5)


def test_servir_sin_spotify_activo_no_comprueba_la_cuenta(tmp_path, dir_corto, monkeypatch):
    from cassette_fm.config import ConfigSpotify
    monkeypatch.setattr(servicio, "CapacidadSpotify", CapacidadEspia)
    CapacidadEspia.ultima = None
    rutas = Rutas(tmp_path / "c.toml", tmp_path / "e.json", tmp_path / "d.json", dir_corto)
    config = Config(raiz_musica=tmp_path / "nada", puerto=puerto_libre(), avisos=False,
                    spotify=ConfigSpotify(activo=False))
    parar, hilo = _servir_en_hilo(config, rutas)
    try:
        assert CapacidadEspia.ultima.cliente is None and CapacidadEspia.ultima.arrancada_con is None
    finally:
        parar.set()
        hilo.join(5)


class CompartidoFalso:
    def __init__(self):
        self.puente = self.secreto = None
        self.iniciado = self.cerrado = False
        self.conectado = 0

    def conectar_puente(self, puente, secreto=None): self.puente, self.secreto = puente, secreto
    def al_conectar(self): self.conectado += 1
    def al_voz(self, usuario, emisora, voz): pass
    def al_voces(self, usuario, emisora, voces): pass


class RadioConDJ(RadioDeLan):
    def __init__(self):
        self.reelegidas = 0

    def reelegir_dj(self): self.reelegidas += 1


def test_iniciar_sitio_conecta_el_dj_compartido(tmp_path):
    PuenteFalso.creados.clear()
    rutas = _rutas_lan(tmp_path)
    _con_cuenta(rutas)
    radio, compartido = RadioConDJ(), CompartidoFalso()
    cerrar, _, ajenas = servicio.iniciar_sitio(Config(bus_audio=True), rutas, radio, object(), object(), _dj_de,
                                               crear_puente=PuenteFalso, compartido=compartido)
    p = PuenteFalso.creados[0]
    assert compartido.puente is p and compartido.secreto == p.secreto
    assert ajenas.al_voz == compartido.al_voz and ajenas.al_voces == compartido.al_voces
    assert radio.sitio_conectado == p.conectado
    p.al_conexion(True)                       # el puente se conecta o se cae: la radio reelige quién habla
    assert radio.reelegidas == 1 and compartido.conectado == 1    # y al conectar el dueño vuelve a pedir las voces
    p.al_conexion(False)
    assert radio.reelegidas == 2 and compartido.conectado == 1
    cerrar()


def test_iniciar_sitio_publica_el_dj_propio_y_pide_el_de_las_ajenas(tmp_path):
    PuenteFalso.creados.clear()
    rutas = _rutas_lan(tmp_path)
    _con_cuenta(rutas)
    radio = RadioConDJ()
    cerrar, _, ajenas = servicio.iniciar_sitio(Config(bus_audio=True), rutas, radio, object(), object(), _dj_de,
                                               crear_puente=PuenteFalso, compartido=CompartidoFalso())
    propio = radio.dj_publicado(None, "Rock")
    assert propio["voz"] == _dj_de("Rock").voz and "frecuencia" in propio
    assert radio.dj_publicado("juan", "Jazz") is None          # no se sabe: nunca llegó nada de esa cadena
    PuenteFalso.creados[0].enviado = {"voz": "la-que-tiene-el-sitio"}
    assert radio.dj_publicado(None, "Rock") == {"voz": "la-que-tiene-el-sitio"}      # el dueño usa lo que el sitio aceptó
    cerrar()


def test_iniciar_sitio_sin_compartido_no_toca_la_radio(tmp_path):
    PuenteFalso.creados.clear()
    rutas = _rutas_lan(tmp_path)
    _con_cuenta(rutas)
    radio = RadioConDJ()
    cerrar, _, _ = servicio.iniciar_sitio(Config(bus_audio=True), rutas, radio, object(), object(), _dj_de,
                                          crear_puente=PuenteFalso)
    PuenteFalso.creados[0].al_conexion(False)
    assert radio.reelegidas == 1              # reelige igual: sin compartido vuelve el planificador
    cerrar()


def test_sin_cuenta_el_dj_compartido_no_arranca_hilo(tmp_path, dir_corto):
    from cassette_fm.config import ConfigDJ
    puerto = puerto_libre()
    _, parar, hilo = _arrancar(tmp_path, dir_corto,
                               Config(raiz_musica=tmp_path / "x", puerto=puerto, avisos=False,
                                      dj=ConfigDJ(activo=True)))
    try:
        esperar_servicio(puerto)
        assert "dj-compartido" not in _nombres_de_hilos()
    finally:
        parar.set()
        hilo.join(5)
    assert not hilo.is_alive()


class NormalizadorEspia:
    creados = []

    def __init__(self, cache, *a, **k):
        self.cache, self.vistas, self.detenido = cache, [], False
        NormalizadorEspia.creados.append(self)

    def ver(self, estaciones):
        self.vistas.append([e.nombre for e in estaciones])

    def ganancia(self, pista):
        return 0.0

    def detener(self):
        self.detenido = True


def _servir_un_instante(tmp_path, dir_corto, crear_mp3, monkeypatch, **cfg):
    argumentos = []
    real_mpv = servicio.ClienteMpv

    class MpvEspia(real_mpv):
        def __init__(self, socket, extra_args=(), **k):
            argumentos.append((socket.name, list(extra_args)))
            super().__init__(socket, extra_args=extra_args, **k)

    NormalizadorEspia.creados = []
    monkeypatch.setattr(servicio, "ClienteMpv", MpvEspia)
    monkeypatch.setattr(servicio, "Normalizador", NormalizadorEspia)
    musica = tmp_path / "musica"
    crear_mp3(musica / "A" / "a.mp3", 30, titulo="Tema A")
    parar = threading.Event()
    parar.set()
    rutas = Rutas(tmp_path / "c.toml", tmp_path / "e.json", tmp_path / "cache" / "d.json", dir_corto)
    servir(Config(raiz_musica=musica, puerto=0, **cfg), rutas, parar=parar, extra_args_mpv=["--ao=null"])
    return argumentos, rutas


def test_normalizar_ya_no_pone_un_filtro_en_vivo_sino_un_normalizador_por_tema(tmp_path, dir_corto, crear_mp3,
                                                                              monkeypatch):
    argumentos, rutas = _servir_un_instante(tmp_path, dir_corto, crear_mp3, monkeypatch, normalizar=True)
    # el mpv de la música (el de la voz del DJ lleva su propio `--af` de ganancia)
    assert not any("dynaudnorm" in a or a.startswith("--af") for nombre, args in argumentos if nombre == "mpv.sock"
                   for a in args)
    (normalizador,) = NormalizadorEspia.creados
    assert normalizador.cache == rutas.cache
    assert normalizador.vistas == [["A"]]       # lo que dejó el primer escaneo
    assert normalizador.detenido


def test_con_normalizar_apagado_no_se_mide_nada(tmp_path, dir_corto, crear_mp3, monkeypatch):
    argumentos, _ = _servir_un_instante(tmp_path, dir_corto, crear_mp3, monkeypatch, normalizar=False)
    assert NormalizadorEspia.creados == []
    assert not any(a.startswith("--af") for nombre, args in argumentos if nombre == "mpv.sock" for a in args)
