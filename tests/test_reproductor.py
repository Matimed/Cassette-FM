import time
from itertools import islice
from pathlib import Path

import pytest

from cassette_fm.agenda import EPOCA, secuencia
from cassette_fm.biblioteca import Estacion, Pista
from cassette_fm.mpv import ClienteMpv
from cassette_fm.reproductor import Reproductor


class MpvFalso:
    def __init__(self):
        self.comandos = []
        self.al_evento = None
        self.al_perder = None
        self.generacion = 0
        self._ids = 0

    def asegurar(self):
        pass

    def vivo(self):
        return True

    def comando(self, *args, **nombrados):
        self.comandos.append((args, nombrados))
        if args[0] == "loadfile":
            self._ids += 1
            return {"playlist_entry_id": self._ids}
        return None


def estacion(n=4, nombre="E"):
    return Estacion(nombre, tuple(
        Pista(Path(f"/m/{i}.mp3"), 100 + i, f"t{i}") for i in range(n)))


T = EPOCA + 30
E = estacion()
S = list(islice(secuencia(E, T), 5))


@pytest.fixture
def mpv():
    return MpvFalso()


@pytest.fixture
def rep(mpv):
    return Reproductor(mpv, reloj=lambda: T)


def test_sintonizar_carga_con_desplazamiento_y_encola(rep, mpv):
    rep.sintonizar(E)
    (p0, desde) = S[0]
    assert mpv.comandos == [
        (("loadfile",), {"url": str(p0.ruta), "flags": "replace",
                         "options": {"start": f"{desde:.3f}"}}),
        (("loadfile",), {"url": str(S[1][0].ruta), "flags": "append"}),
        (("loadfile",), {"url": str(S[2][0].ruta), "flags": "append"}),
    ]


def test_start_file_fija_pista_actual_y_file_loaded_avisa(rep, mpv):
    avisos = []
    rep.al_cambiar_pista = lambda p, e: avisos.append((p, e.nombre))
    rep.sintonizar(E)
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 1})
    assert rep.pista_actual == S[0][0]
    assert avisos == []
    rep.manejar_evento({"event": "file-loaded"})
    assert avisos == [(S[0][0], "E")]


def test_start_file_siguiente_rota_la_cola(rep, mpv):
    rep.sintonizar(E)
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 1})
    mpv.comandos.clear()
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 2})
    assert rep.pista_actual == S[1][0]
    assert mpv.comandos == [
        (("playlist-remove", 0), {}),
        (("loadfile",), {"url": str(S[3][0].ruta), "flags": "append"}),
    ]


def test_eventos_de_sintonizacion_vieja_se_ignoran(rep, mpv):
    rep.sintonizar(E)  # ids 1..3
    rep.sintonizar(estacion(4, "B"))  # ids 4..6
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 4})
    actual = rep.pista_actual
    mpv.comandos.clear()
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 2})
    assert rep.pista_actual == actual
    assert mpv.comandos == []


def test_volumen_se_recorta(rep, mpv):
    assert rep.volumen(150) == 100
    assert rep.volumen(-5) == 0
    assert mpv.comandos == [(("set_property", "volume", 100), {}),
                            (("set_property", "volume", 0), {})]


def test_detener(rep, mpv):
    rep.sintonizar(E)
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 1})
    mpv.comandos.clear()
    rep.detener()
    assert mpv.comandos == [(("stop",), {})]
    assert rep.pista_actual is None
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 2})
    assert rep.pista_actual is None


def test_relanzamiento_restaura_volumen_y_estacion(rep, mpv):
    rep.sintonizar(E)
    rep.volumen(60)
    mpv.comandos.clear()
    mpv.generacion += 1  # mpv se relanzó
    rep.asegurar()
    assert mpv.comandos[0] == (("set_property", "volume", 60), {})
    assert mpv.comandos[1][1]["flags"] == "replace"
    assert mpv.comandos[1][1]["url"] == str(S[0][0].ruta)
    mpv.comandos.clear()
    rep.asegurar()  # ya restaurado: no repite
    assert mpv.comandos == []


def test_sintonizar_tras_relanzamiento_no_carga_dos_veces(rep, mpv):
    rep.sintonizar(E)
    rep.volumen(60)
    mpv.comandos.clear()
    mpv.generacion += 1
    rep.sintonizar(estacion(3, "B"))
    cargas = [c for c in mpv.comandos if c[0][0] == "loadfile" and c[1]["flags"] == "replace"]
    assert len(cargas) == 1
    assert (("set_property", "volume", 60), {}) in mpv.comandos


def test_volumen_tras_relanzamiento_restaura_estacion_y_aplica_el_nuevo(rep, mpv):
    rep.sintonizar(E)
    mpv.comandos.clear()
    mpv.generacion += 1
    rep.volumen(50)
    assert any(c[0][0] == "loadfile" and c[1]["flags"] == "replace" for c in mpv.comandos)
    assert mpv.comandos[-1] == (("set_property", "volume", 50), {})


def test_detener_olvida_la_estacion_para_el_relanzamiento(rep, mpv):
    rep.sintonizar(E)
    rep.detener()
    mpv.comandos.clear()
    mpv.generacion += 1
    rep.asegurar()
    assert not any(c[0][0] == "loadfile" for c in mpv.comandos)


def test_posicion_pregunta_a_mpv_solo_si_hay_pista(rep, mpv):
    assert rep.posicion() is None
    rep.sintonizar(E)
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 1})
    mpv.comando = lambda *a, **k: 12.5 if a[:2] == ("get_property", "time-pos") else {"playlist_entry_id": 1}
    mpv.vivo = lambda: True
    assert rep.posicion() == 12.5
    mpv.vivo = lambda: False
    assert rep.posicion() is None


def _fallo(rep, id_):
    rep.manejar_evento({"event": "end-file", "reason": "error", "playlist_entry_id": id_})


def test_demasiados_errores_seguidos_detienen_y_avisan(rep, mpv):
    caidas = []
    rep.al_fallar = lambda e: caidas.append(e.nombre)
    rep.sintonizar(E)  # ids 1..3
    mpv.comandos.clear()
    for _ in range(Reproductor.MAX_FALLOS - 1):
        _fallo(rep, 1)
    assert caidas == [] and (("stop",), {}) not in mpv.comandos
    _fallo(rep, 1)
    assert caidas == ["E"] and (("stop",), {}) in mpv.comandos
    assert rep.pista_actual is None


def test_cargar_bien_reinicia_la_cuenta_de_errores(rep, mpv):
    caidas = []
    rep.al_fallar = lambda e: caidas.append(e.nombre)
    rep.sintonizar(E)
    for _ in range(Reproductor.MAX_FALLOS - 1):
        _fallo(rep, 1)
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 1})
    rep.manejar_evento({"event": "file-loaded"})
    for _ in range(Reproductor.MAX_FALLOS - 1):
        _fallo(rep, 1)
    assert caidas == []


def _con_mpv(mpv, idle, playlist=()):
    """El mpv falso responde idle-active y la playlist actual (lista de {"id": n})."""
    original = mpv.comando

    def comando(*args, **kw):
        if args[:2] == ("get_property", "idle-active"):
            mpv.comandos.append((args, kw))
            return idle
        if args[:2] == ("get_property", "playlist"):
            mpv.comandos.append((args, kw))
            return [{"id": i} for i in playlist]
        return original(*args, **kw)

    mpv.comando = comando


def test_idle_con_todos_los_temas_fallidos_detiene_y_avisa(rep, mpv):
    caidas = []
    rep.al_fallar = lambda e: caidas.append(e.nombre)
    rep.sintonizar(E)  # ids 1..3
    for i in (1, 2, 3):
        _fallo(rep, i)
    _con_mpv(mpv, idle=True, playlist=(1, 2, 3))
    rep.manejar_evento({"event": "idle"})
    assert caidas == ["E"] and (("stop",), {}) in mpv.comandos
    assert rep.pista_actual is None


def test_idle_con_temas_buenos_pendientes_sigue_con_el_primero_sano(rep, mpv):
    caidas = []
    rep.al_fallar = lambda e: caidas.append(e.nombre)
    rep.sintonizar(E)  # ids 1..3
    _fallo(rep, 1)     # el primero no cargó
    _con_mpv(mpv, idle=True, playlist=(1, 2, 3))
    mpv.comandos.clear()
    rep.manejar_evento({"event": "idle"})
    assert caidas == []
    assert (("playlist-play-index", 1), {}) in mpv.comandos
    assert (("stop",), {}) not in mpv.comandos


def test_idle_falso_con_mpv_sonando_se_ignora(rep, mpv):
    caidas = []
    rep.al_fallar = lambda e: caidas.append(e.nombre)
    rep.sintonizar(E)
    _con_mpv(mpv, idle=False)
    mpv.comandos.clear()
    rep.manejar_evento({"event": "idle"})
    assert caidas == [] and (("stop",), {}) not in mpv.comandos


def test_idle_sin_estacion_sintonizada_se_ignora(rep, mpv):
    caidas = []
    rep.al_fallar = lambda e: caidas.append(e.nombre)
    _con_mpv(mpv, idle=True)
    rep.manejar_evento({"event": "idle"})
    assert caidas == []


def _volumenes(mpv):
    return [c[0][2] for c in mpv.comandos if c[0][:2] == ("set_property", "volume")]


def test_atenuar_sin_rampa_aplica_el_volumen_por_el_factor(rep, mpv):
    rep.volumen(80)
    rep.atenuar(0.35, 0)
    assert _volumenes(mpv)[-1] == pytest.approx(28.0)


def test_ajuste_de_volumen_en_db_escala_el_volumen_de_mpv_con_la_curva_cubica(mpv):
    rep = Reproductor(mpv, reloj=lambda: T, ajuste_volumen_db=-6.0)
    rep.volumen(100)
    assert _volumenes(mpv)[-1] == pytest.approx(100 * 10 ** (-6 / 60))
    rep.atenuar(0.5, 0)
    assert _volumenes(mpv)[-1] == pytest.approx(50 * 10 ** (-6 / 60))


def test_sin_ajuste_el_volumen_de_mpv_es_el_pedido(rep, mpv):
    rep.volumen(80)
    assert _volumenes(mpv)[-1] == pytest.approx(80.0)


def test_atenuar_con_rampa_baja_en_pasos_y_llega_al_valor(rep, mpv):
    rep.volumen(80)
    mpv.comandos.clear()
    rep.atenuar(0.5, 0.2)
    fin = time.monotonic() + 1.0
    while time.monotonic() < fin and (not _volumenes(mpv) or _volumenes(mpv)[-1] != pytest.approx(40.0)):
        time.sleep(0.02)
    v = _volumenes(mpv)
    assert len(v) > 2
    assert all(b <= a + 1e-9 for a, b in zip(v, v[1:]))
    assert v[-1] == pytest.approx(40.0)


def test_volumen_durante_la_atenuacion_respeta_el_factor(rep, mpv):
    rep.volumen(80)
    rep.atenuar(0.35, 0)
    rep.volumen(60)
    assert _volumenes(mpv)[-1] == pytest.approx(21.0)
    rep.atenuar(1.0, 0)
    assert _volumenes(mpv)[-1] == pytest.approx(60.0)


def test_restaurar_devuelve_el_volumen_del_usuario(rep, mpv):
    rep.volumen(70)
    rep.atenuar(0.35, 0)
    rep.atenuar(1.0, 0)
    assert _volumenes(mpv)[-1] == pytest.approx(70.0)


def test_una_rampa_nueva_reemplaza_a_la_anterior(rep, mpv):
    rep.volumen(80)
    rep.atenuar(0.2, 0.5)
    rep.atenuar(1.0, 0)
    time.sleep(0.7)
    assert _volumenes(mpv)[-1] == pytest.approx(80.0)


def test_volumen_cero_con_atenuacion_es_cero(rep, mpv):
    rep.volumen(0)
    rep.atenuar(0.35, 0)
    assert _volumenes(mpv)[-1] == pytest.approx(0.0)


def test_una_rampa_que_encuentra_mpv_caido_deja_el_factor_en_el_destino(rep, mpv):
    """Review: no dejar la música bajada a medias si la rampa se corta."""
    rep.volumen(80)
    rep.atenuar(0.5, 0)
    mpv.vivo = lambda: False
    rep.atenuar(1.0, 0.2)
    time.sleep(0.4)
    mpv.vivo = lambda: True
    rep.volumen(80)
    assert _volumenes(mpv)[-1] == pytest.approx(80.0)


def test_relanzamiento_reaplica_el_volumen_efectivo(rep, mpv):
    rep.volumen(80)
    rep.atenuar(0.5, 0)
    mpv.generacion += 1
    rep.asegurar()
    assert _volumenes(mpv)[-1] == pytest.approx(40.0)


# --- integración con mpv real ---

def esperar(condicion, timeout):
    fin = time.monotonic() + timeout
    while time.monotonic() < fin:
        if condicion():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def mpv_real(dir_corto):
    cliente = ClienteMpv(dir_corto / "mpv.sock", extra_args=["--ao=null"])
    cliente.iniciar()
    yield cliente
    cliente.cerrar()


def _estacion_real(crear_mp3, tmp_path, n, segundos=2):
    pistas = []
    for i in range(n):
        r = crear_mp3(tmp_path / f"{i}.mp3", segundos)
        pistas.append(Pista(r, float(segundos), f"t{i}"))
    return Estacion("R", tuple(pistas))


def test_integracion_entra_a_mitad_y_avanza(mpv_real, crear_mp3, tmp_path):
    e = _estacion_real(crear_mp3, tmp_path, 3)
    reloj = lambda: EPOCA + 1.5
    esperadas = [p for p, _ in islice(secuencia(e, reloj()), 3)]
    rep = Reproductor(mpv_real, reloj=reloj)
    vistas = []
    rep.al_cambiar_pista = lambda p, e: vistas.append(p)
    rep.sintonizar(e)
    assert esperar(lambda: len(vistas) >= 2, 5)
    assert vistas[0] == esperadas[0]
    assert vistas[1] == esperadas[1]


def test_integracion_salta_archivo_borrado(mpv_real, crear_mp3, tmp_path):
    e = _estacion_real(crear_mp3, tmp_path, 4)
    reloj = lambda: EPOCA + 0.5
    s = [p for p, _ in islice(secuencia(e, reloj()), 4)]
    rep = Reproductor(mpv_real, reloj=reloj)
    vistas = []
    rep.al_cambiar_pista = lambda p, e: vistas.append(p)
    rep.sintonizar(e)
    s[1].ruta.unlink()
    assert esperar(lambda: s[2] in vistas, 8)
    assert s[1] not in vistas


def test_integracion_mpv_muerto_restaura_volumen_y_playlist(mpv_real, crear_mp3, tmp_path):
    import os, signal
    e = _estacion_real(crear_mp3, tmp_path, 3, segundos=30)
    rep = Reproductor(mpv_real, reloj=lambda: EPOCA + 1)
    vistas = []
    rep.al_cambiar_pista = lambda p, e: vistas.append(p)
    rep.volumen(70)
    rep.sintonizar(e)
    assert esperar(lambda: len(vistas) == 1, 5)
    os.kill(mpv_real._proceso.pid, signal.SIGKILL)
    assert esperar(lambda: len(vistas) == 2, 8)  # se resintonizó solo, sin ningún comando
    assert mpv_real.comando("get_property", "volume") == 70


def test_integracion_estacion_sin_archivos_termina_parando(mpv_real, crear_mp3, tmp_path):
    e = _estacion_real(crear_mp3, tmp_path, 3)
    for p in e.pistas:
        p.ruta.unlink()
    rep = Reproductor(mpv_real, reloj=lambda: EPOCA + 1)
    caidas = []
    rep.al_fallar = lambda e: caidas.append(e.nombre)
    rep.sintonizar(e)
    assert esperar(lambda: caidas, 8)
    assert rep.pista_actual is None


def test_integracion_primer_archivo_roto_sigue_con_el_siguiente(mpv_real, crear_mp3, tmp_path):
    e = _estacion_real(crear_mp3, tmp_path, 4)
    reloj = lambda: EPOCA + 0.5
    s = [p for p, _ in islice(secuencia(e, reloj()), 4)]
    s[0].ruta.unlink()   # falla el primero, justo el que se carga con `replace`
    rep = Reproductor(mpv_real, reloj=reloj)
    vistas, caidas = [], []
    rep.al_cambiar_pista = lambda p, est: vistas.append(p)
    rep.al_fallar = lambda est: caidas.append(1)
    rep.sintonizar(e)
    assert esperar(lambda: s[1] in vistas, 8)
    assert caidas == []


def test_integracion_una_rampa_en_curso_no_relanza_mpv_tras_cerrar(dir_corto):
    """Review: cerrar el servicio durante una rampa no puede dejar un mpv de música huérfano."""
    import subprocess
    cliente = ClienteMpv(dir_corto / "m.sock", extra_args=["--ao=null"])
    cliente.iniciar()
    rep = Reproductor(cliente)
    rep.volumen(80)
    rep.atenuar(0.3, 0)
    rep.atenuar(1.0, 0.8)           # rampa de subida en curso
    time.sleep(0.1)
    cliente.cerrar()
    time.sleep(1.3)                 # la rampa seguía hasta ~0,8 s: antes relanzaba mpv
    assert subprocess.run(["pgrep", "-f", str(dir_corto / "m.sock")], capture_output=True).returncode == 1


def test_estatica_en_bucle_y_al_sacarla_para(mpv):
    rep = Reproductor(mpv, reloj=lambda: T)
    rep.sintonizar(E)
    mpv.comandos.clear()
    rep.estatica(Path("/tmp/estatica.wav"))
    assert mpv.comandos == [(("loadfile",), {"url": "/tmp/estatica.wav", "flags": "replace",
                                             "options": {"loop-file": "inf"}})]   # solo para ese archivo
    assert rep.pista_actual is None
    rep.manejar_evento({"event": "file-loaded"})        # el clip de estática no es un tema de la emisora
    mpv.comandos.clear()
    rep.estatica(None)
    assert mpv.comandos == [(("stop",), {})]


# --- emisoras MP3 ajenas: cada pieza espera con la estática ---

ESTATICA = Path("/tmp/estatica.wav")


def _estatica_cargada():
    return (("loadfile",), {"url": str(ESTATICA), "flags": "replace", "options": {"loop-file": "inf"}})


def estacion_pieza(tmp_path, n=4):
    e = Estacion("P", tuple(Pista(tmp_path / f"{i}.opus", 100 + i, f"t{i}", fuente="pieza", id_pieza=f"{i:032x}")
                            for i in range(n)), fuente="pieza", orden_fijo=True)
    return e, list(islice(secuencia(e, T), 6))


def hay(pista):
    pista.ruta.write_bytes(b"x")


def desde_de(comando):
    return float(comando[1]["options"]["start"])


def con_reloj(mpv, reloj, **kw):
    return Reproductor(mpv, reloj=lambda: reloj[0], estatica=ESTATICA, **kw)


def test_pieza_que_falta_toca_estatica_y_no_falla(mpv, tmp_path):
    e, s = estacion_pieza(tmp_path)
    caidas = []
    rep = con_reloj(mpv, [T])
    rep.al_fallar = lambda est: caidas.append(est.nombre)
    rep.sintonizar(e)
    assert mpv.comandos == [_estatica_cargada()]
    assert rep.esperando and rep.pista_actual is None
    _con_mpv(mpv, idle=True)
    mpv.comandos.clear()
    rep.manejar_evento({"event": "idle"})        # esperando con la estática: un idle no cambia nada
    assert caidas == [] and mpv.comandos == [(("get_property", "idle-active"), {})]
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 99})   # la estática no es un tema
    assert rep.pista_actual is None


def test_pieza_lista_entra_en_el_segundo_de_la_agenda(mpv, tmp_path):
    e, s = estacion_pieza(tmp_path)
    reloj = [T]
    rep = con_reloj(mpv, reloj)
    rep.sintonizar(e)
    hay(s[0][0])
    reloj[0] = T + 7
    mpv.comandos.clear()
    rep.pieza_lista()
    assert not rep.esperando
    primero = mpv.comandos[0]
    assert primero[0] == ("loadfile",) and primero[1]["url"] == str(s[0][0].ruta) and primero[1]["flags"] == "replace"
    assert desde_de(primero) == pytest.approx(s[0][1] + 7, abs=0.01)


def test_la_cola_se_corta_en_la_primera_pieza_que_falta(mpv, tmp_path):
    e, s = estacion_pieza(tmp_path)
    hay(s[0][0])
    rep = con_reloj(mpv, [T])
    rep.sintonizar(e)
    assert [c[0] for c in mpv.comandos] == [("loadfile",)]              # nada detrás de la que falta
    assert not rep.esperando
    hay(s[1][0])                                                        # la 2 sí, la 3 no
    mpv.comandos.clear()
    rep.pieza_lista()
    assert [c[1]["url"] for c in mpv.comandos] == [str(s[1][0].ruta)]


def test_pieza_lista_completa_la_cola(mpv, tmp_path):
    e, s = estacion_pieza(tmp_path)
    hay(s[0][0])
    rep = con_reloj(mpv, [T])
    rep.sintonizar(e)
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 1})
    hay(s[1][0])
    hay(s[2][0])
    mpv.comandos.clear()
    rep.pieza_lista()
    assert mpv.comandos == [(("loadfile",), {"url": str(s[1][0].ruta), "flags": "append"}),
                            (("loadfile",), {"url": str(s[2][0].ruta), "flags": "append"})]
    mpv.comandos.clear()
    rep.pieza_lista()                                                   # ya está completa: no repite
    assert mpv.comandos == []
    mpv.comandos.clear()
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 2})   # y rota como siempre
    assert rep.pista_actual == s[1][0]
    assert mpv.comandos == [(("playlist-remove", 0), {})]               # la 4 falta: no se encola


def test_idle_con_la_cola_cortada_espera_en_vez_de_fallar(mpv, tmp_path):
    e, s = estacion_pieza(tmp_path)
    hay(s[0][0])
    reloj = [T]
    rep = con_reloj(mpv, reloj)
    caidas = []
    rep.al_fallar = lambda est: caidas.append(est.nombre)
    rep.sintonizar(e)
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 1})
    reloj[0] = T + (s[0][0].duracion - s[0][1]) + 1                     # ya tocaría la siguiente, que falta
    _con_mpv(mpv, idle=True)
    mpv.comandos.clear()
    rep.manejar_evento({"event": "idle"})
    assert caidas == [] and rep.esperando and rep.pista_actual is None
    assert mpv.comandos[-1] == _estatica_cargada() and (("stop",), {}) not in mpv.comandos


def test_un_error_de_carga_de_una_pieza_nunca_llega_a_al_fallar(mpv, tmp_path):
    e, s = estacion_pieza(tmp_path)
    for p, _ in s[:3]:
        hay(p)
    caidas = []
    rep = con_reloj(mpv, [T])
    rep.al_fallar = lambda est: caidas.append(est.nombre)
    rep.sintonizar(e)
    for _ in range(Reproductor.MAX_FALLOS * 2):
        _fallo(rep, 1)
    assert caidas == []
    assert rep.esperando                       # la pieza rota se descartó (es una caché) y espera la bajada otra vez
    assert not s[0][0].ruta.exists()


def test_ajuste_reloj_corre_la_secuencia(mpv, tmp_path):
    e, s = estacion_pieza(tmp_path)
    ajustada = list(islice(secuencia(e, T + 400), 3))
    for p, _ in ajustada:
        hay(p)
    rep = con_reloj(mpv, [T])
    rep.sintonizar(e, ajuste_reloj=400.0)
    assert mpv.comandos[0][1]["url"] == str(ajustada[0][0].ruta)
    assert desde_de(mpv.comandos[0]) == pytest.approx(ajustada[0][1], abs=0.01)


def test_reacomodar_toma_el_ajuste_nuevo(mpv, tmp_path):
    e, s = estacion_pieza(tmp_path)
    ajustada = list(islice(secuencia(e, T + 400), 3))
    for p, _ in ajustada + s[:3]:
        hay(p)
    rep = con_reloj(mpv, [T])
    rep.sintonizar(e)
    mpv.comandos.clear()
    rep.reacomodar(e, ajuste_reloj=400.0)
    assert mpv.comandos[0][1]["url"] == str(ajustada[0][0].ruta)
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 4})    # los ids 1..3 eran de antes
    mpv.comandos.clear()
    rep.reacomodar(e)                                   # igual a lo que suena: no corta
    assert [c for c in mpv.comandos if c[0][0] == "loadfile"] == []


def test_emisora_local_sigue_igual(mpv):
    caidas = []
    rep = Reproductor(mpv, reloj=lambda: T, estatica=ESTATICA)
    rep.al_fallar = lambda e: caidas.append(e.nombre)
    rep.sintonizar(E)                    # /m/*.mp3 no existe: el camino de error de siempre
    assert not rep.esperando and _estatica_cargada() not in mpv.comandos
    for _ in range(Reproductor.MAX_FALLOS):
        _fallo(rep, 1)
    assert caidas == ["E"]


def test_la_espera_se_revisa_cuando_termina_el_tema_que_faltaba(mpv, tmp_path):
    e, s = estacion_pieza(tmp_path)
    for p, _ in s[1:4]:
        hay(p)                                                          # la actual falta; las que siguen están
    reloj = [T]
    rep = con_reloj(mpv, reloj)
    rep.sintonizar(e)
    assert rep.esperando and rep._espera is not None
    assert rep._espera.interval == pytest.approx(s[0][0].duracion - s[0][1] + 0.2, abs=0.01)
    reloj[0] = T + (s[0][0].duracion - s[0][1]) + 0.3                   # terminó el tema que no llegó
    mpv.comandos.clear()
    rep._vencio_espera(rep._espera_id)
    assert not rep.esperando
    assert mpv.comandos[0][1]["url"] == str(s[1][0].ruta) and mpv.comandos[0][1]["flags"] == "replace"
    assert rep._espera is None


def test_la_espera_vencida_de_antes_no_hace_nada_y_detener_la_cancela(mpv, tmp_path):
    e, s = estacion_pieza(tmp_path)
    rep = con_reloj(mpv, [T])
    rep.sintonizar(e)
    vieja = rep._espera_id
    hay(s[0][0])
    rep.pieza_lista()                                                   # entró: la espera de antes ya no vale
    mpv.comandos.clear()
    rep._vencio_espera(vieja)
    assert mpv.comandos == []
    rep.detener()
    assert rep._espera is None
    s[0][0].ruta.unlink()
    rep.sintonizar(e)
    pendiente = rep._espera
    assert pendiente is not None and rep.esperando
    rep.detener()
    assert rep._espera is None and not rep.esperando and pendiente.finished.is_set()


def test_una_pieza_rota_solo_descarta_archivos_de_pieza(mpv, tmp_path):
    musica = tmp_path / "musica.mp3"
    musica.write_bytes(b"x")
    e = Estacion("P", (Pista(musica, 100, "t", fuente="carpeta"),), fuente="pieza", orden_fijo=True)
    rep = con_reloj(mpv, [T])
    rep.sintonizar(e)
    _fallo(rep, 1)
    assert musica.exists()


# --- cortes: la pieza en frío suena por un FIFO mientras se baja (la bajada de piezas avisa con `corte_listo`) ---

FIFO = Path("/tmp/corte/pieza.fifo")


def _con_tiempo(mpv, tiempo):
    """El mpv falso contesta `time-pos` con `tiempo[0]` (None: todavía no hay)."""
    original = mpv.comando

    def comando(*args, **kw):
        if args[:2] == ("get_property", "time-pos"):
            return tiempo[0]
        return original(*args, **kw)

    mpv.comando = comando


def _esperando(mpv, tmp_path, reloj=None, **kw):
    e, s = estacion_pieza(tmp_path)
    rep = con_reloj(mpv, reloj or [T], **kw)
    rep.sintonizar(e)
    assert rep.esperando
    mpv.comandos.clear()
    return rep, e, s        # (la estática gastó el id 1 del mpv falso: el corte es el 2 y lo que se encola, el 3)


def test_corte_listo_toca_el_fifo_sin_start_y_encola_lo_que_hay(mpv, tmp_path):
    rep, e, s = _esperando(mpv, tmp_path)
    hay(s[1][0])                                                        # la siguiente ya está en la caché
    rep.corte_listo(s[0][0], FIFO, 31.5)
    assert not rep.esperando and rep._espera is None
    assert mpv.comandos == [(("loadfile",), {"url": str(FIFO), "flags": "replace"}),
                            (("loadfile",), {"url": str(s[1][0].ruta), "flags": "append"})]   # la tercera falta: cola cortada
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 2})
    assert rep.pista_actual == s[0][0]


def test_la_posicion_de_un_corte_suma_el_segundo_en_que_arranca(mpv, tmp_path):
    rep, e, s = _esperando(mpv, tmp_path)
    tiempo = [None]
    _con_tiempo(mpv, tiempo)
    rep.corte_listo(s[0][0], FIFO, 31.5)
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 2})
    assert rep.posicion() is None                                       # mpv todavía no tiene `time-pos`
    tiempo[0] = 2.0
    assert rep.posicion() == pytest.approx(33.5)


def test_reacomodar_no_resintoniza_con_un_corte_sonando_en_sincronia(mpv, tmp_path):
    rep, e, s = _esperando(mpv, tmp_path)
    tiempo = [0.3]
    _con_tiempo(mpv, tiempo)
    rep.corte_listo(s[0][0], FIFO, s[0][1])                             # arranca en el segundo de la agenda
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 2})
    mpv.comandos.clear()
    rep.reacomodar(e)
    assert [c for c in mpv.comandos if c[0][0] == "loadfile"] == []
    tiempo[0] = 40.0                                                    # y si se atrasara mucho, sí
    rep.reacomodar(e)
    assert [c for c in mpv.comandos if c[0][0] == "loadfile"] != []


def test_al_pasar_al_tema_siguiente_el_corte_deja_de_sumar(mpv, tmp_path):
    rep, e, s = _esperando(mpv, tmp_path)
    hay(s[1][0])
    tiempo = [1.0]
    _con_tiempo(mpv, tiempo)
    rep.corte_listo(s[0][0], FIFO, 31.5)
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 2})
    assert rep.posicion() == pytest.approx(32.5)
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 3})  # el FIFO se cerró y sigue la que estaba encolada
    assert rep.pista_actual == s[1][0] and rep.posicion() == pytest.approx(1.0)
    assert rep._desfases == {}


def test_un_corte_que_no_corresponde_se_ignora(mpv, tmp_path):
    rep, e, s = _esperando(mpv, tmp_path)
    rep.corte_listo(s[1][0], FIFO, 0.0)                                 # no es el tema de ahora
    assert mpv.comandos == [] and rep.esperando
    hay(s[0][0])
    rep.pieza_lista()                                                   # entró la pieza entera
    mpv.comandos.clear()
    rep.corte_listo(s[0][0], FIFO, 31.5)                                # ya no se espera: no hace falta
    assert mpv.comandos == []
    rep2 = con_reloj(mpv, [T])
    rep2.corte_listo(s[0][0], FIFO, 31.5)                               # sin emisora
    assert mpv.comandos == []


def test_un_corte_fallido_vuelve_a_la_estatica(mpv, tmp_path):
    rep, e, s = _esperando(mpv, tmp_path)
    caidas = []
    rep.al_fallar = lambda est: caidas.append(est.nombre)
    rep.corte_listo(s[0][0], FIFO, 31.5)
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 2})
    mpv.comandos.clear()
    rep.corte_fallido(s[0][0], FIFO)
    assert rep.esperando and rep.pista_actual is None and caidas == []
    assert mpv.comandos == [_estatica_cargada()]                        # la pieza sigue fuera de la caché
    assert rep._desfases == {}


def test_un_corte_fallido_que_no_suena_no_hace_nada(mpv, tmp_path):
    rep, e, s = _esperando(mpv, tmp_path)
    rep.corte_fallido(s[0][0], FIFO)                                          # nunca hubo corte
    assert mpv.comandos == []
    rep.corte_listo(s[0][0], FIFO, 31.5)                                # cargado, pero mpv todavía no empezó
    mpv.comandos.clear()
    rep.corte_fallido(s[0][0], FIFO)
    assert mpv.comandos == []


def test_un_error_de_carga_del_corte_no_borra_nada_y_vuelve_a_esperar(mpv, tmp_path):
    rep, e, s = _esperando(mpv, tmp_path)
    caidas = []
    rep.al_fallar = lambda est: caidas.append(est.nombre)
    rep.corte_listo(s[0][0], FIFO, 31.5)
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 2})
    _fallo(rep, 2)                                                      # su ruta no existe: no hay qué borrar
    assert rep.esperando and caidas == []


def test_el_fin_del_fifo_sin_nada_encolado_vuelve_a_esperar(mpv, tmp_path):
    rep, e, s = _esperando(mpv, tmp_path)
    rep.corte_listo(s[0][0], FIFO, 31.5)
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 2})
    _con_mpv(mpv, idle=True)
    mpv.comandos.clear()
    rep.manejar_evento({"event": "idle"})                               # el EOF temprano del FIFO
    assert rep.esperando and mpv.comandos[-1] == _estatica_cargada()


def test_el_aviso_de_un_corte_viejo_no_resintoniza(mpv, tmp_path):
    rep, e, s = _esperando(mpv, tmp_path)
    rep.corte_listo(s[0][0], FIFO, 31.5)
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 2})
    mpv.comandos.clear()
    rep.corte_fallido(s[0][0], Path("/tmp/corte-viejo/pieza.fifo"))     # de otro corte de la misma pieza (ya cortado)
    assert not rep.esperando and mpv.comandos == [] and rep.pista_actual == s[0][0]
    rep.corte_fallido(s[0][0], FIFO)                                    # el que suena, sí
    assert rep.esperando and mpv.comandos == [_estatica_cargada()]


def test_un_fallo_de_mpv_al_cargar_el_corte_deja_la_estatica_esperando(mpv, tmp_path):
    from cassette_fm.mpv import ErrorMpv
    rep, e, s = _esperando(mpv, tmp_path)
    original = mpv.comando

    def comando(*args, **kw):
        if args[0] == "loadfile" and kw.get("url") == str(FIFO):
            raise ErrorMpv("sin respuesta")
        return original(*args, **kw)
    mpv.comando = comando
    rep.corte_listo(s[0][0], FIFO, 31.5)
    assert rep.esperando and rep.pista_actual is None and rep._espera is not None and rep._fifos == {}
    assert mpv.comandos[-1] == _estatica_cargada()                      # la estática vuelve a sonar, con su timer
    mpv.comando = original
    hay(s[0][0])
    rep.pieza_lista()                                                   # y la pieza entera, al llegar, entra como siempre
    assert not rep.esperando


PITIDO = Path("/tmp/pitido.wav")


def _pitido_cargado():
    return (("loadfile",), {"url": str(PITIDO), "flags": "replace", "options": {"loop-file": "inf"}})


def test_fuera_del_aire_cambia_la_estatica_por_el_pitido_mientras_espera(mpv, tmp_path):
    e, _ = estacion_pieza(tmp_path)
    rep = con_reloj(mpv, [T], pitido=PITIDO)
    rep.sintonizar(e)
    assert mpv.comandos == [_estatica_cargada()]
    _con_mpv(mpv, idle=True)
    mpv.comandos.clear()
    rep.fuera_del_aire(True)
    assert mpv.comandos == [_pitido_cargado()]
    rep.fuera_del_aire(True)                    # sin cambio no recarga
    assert mpv.comandos == [_pitido_cargado()]
    rep.fuera_del_aire(False)                   # volvió el dueño: la pieza está por llegar
    assert mpv.comandos == [_pitido_cargado(), _estatica_cargada()]


def test_fuera_del_aire_sin_esperar_no_toca_nada_y_se_olvida_al_sintonizar(mpv, tmp_path):
    e, _ = estacion_pieza(tmp_path)
    for p in e.pistas:
        hay(p)
    rep = con_reloj(mpv, [T], pitido=PITIDO)
    rep.sintonizar(e)
    mpv.comandos.clear()
    rep.fuera_del_aire(True)                    # suena una pieza: nada que cambiar
    assert mpv.comandos == []
    for p in e.pistas:
        p.ruta.unlink()
    rep.sintonizar(e)                           # al sintonizar se olvida: la radio lo repite si sigue valiendo
    assert mpv.comandos[-1] == _estatica_cargada()


def test_fuera_del_aire_no_vale_para_una_emisora_que_no_es_de_piezas(mpv, tmp_path):
    rep = Reproductor(mpv, reloj=lambda: T, estatica=ESTATICA, pitido=PITIDO)
    rep.fuera_del_aire(True)
    assert mpv.comandos == []


# ---- ganancia por tema ----

def _ganancias(tabla):
    return lambda pista: tabla.get(str(pista.ruta), 0.0)


def test_cada_tema_local_se_carga_con_su_ganancia_por_archivo(mpv):
    tabla = {str(S[0][0].ruta): -3.5, str(S[1][0].ruta): 6.0}
    rep = Reproductor(mpv, reloj=lambda: T, ganancia_de=_ganancias(tabla))
    rep.sintonizar(E)
    (p0, desde) = S[0]
    assert mpv.comandos == [
        (("loadfile",), {"url": str(p0.ruta), "flags": "replace",
                         "options": {"start": f"{desde:.3f}", "af": "lavfi=[volume=-3.5dB]"}}),
        (("loadfile",), {"url": str(S[1][0].ruta), "flags": "append", "options": {"af": "lavfi=[volume=6dB]"}}),
        (("loadfile",), {"url": str(S[2][0].ruta), "flags": "append"}),      # sin datos: tal cual
    ]


def test_los_temas_que_se_encolan_despues_tambien_llevan_su_ganancia(mpv):
    tabla = {str(S[3][0].ruta): -2.0}
    rep = Reproductor(mpv, reloj=lambda: T, ganancia_de=_ganancias(tabla))
    rep.sintonizar(E)
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 1})
    mpv.comandos.clear()
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 2})
    assert mpv.comandos[-1] == (("loadfile",), {"url": str(S[3][0].ruta), "flags": "append",
                                               "options": {"af": "lavfi=[volume=-2dB]"}})


def test_la_ganancia_se_pide_al_cargar_no_al_sintonizar(mpv):
    tabla = {}
    rep = Reproductor(mpv, reloj=lambda: T, ganancia_de=_ganancias(tabla))
    rep.sintonizar(E)
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 1})
    tabla[str(S[3][0].ruta)] = 4.0      # el normalizador terminó de medirlo mientras sonaba otro
    rep.manejar_evento({"event": "start-file", "playlist_entry_id": 2})
    assert mpv.comandos[-1][1]["options"] == {"af": "lavfi=[volume=4dB]"}


def test_sin_ganancia_el_loadfile_queda_como_siempre(mpv):
    rep = Reproductor(mpv, reloj=lambda: T)
    rep.sintonizar(E)
    assert all("af" not in n.get("options", {}) for _, n in mpv.comandos)


def test_una_ganancia_cero_no_agrega_filtro(mpv):
    rep = Reproductor(mpv, reloj=lambda: T, ganancia_de=lambda p: 0.0)
    rep.sintonizar(E)
    assert all("af" not in n.get("options", {}) for _, n in mpv.comandos)


def test_si_pedir_la_ganancia_falla_el_tema_suena_igual(mpv):
    def rota(pista):
        raise RuntimeError("x")

    rep = Reproductor(mpv, reloj=lambda: T, ganancia_de=rota)
    rep.sintonizar(E)
    assert len(mpv.comandos) == 3


def test_la_estatica_no_lleva_ganancia(mpv, tmp_path):
    rep = Reproductor(mpv, reloj=lambda: T, ganancia_de=lambda p: 5.0)
    rep.estatica(tmp_path / "e.wav")
    assert mpv.comandos[-1][1]["options"] == {"loop-file": "inf"}


def test_las_piezas_ajenas_no_llevan_ganancia(mpv, tmp_path):
    piezas = Estacion("P", tuple(Pista(tmp_path / f"{i}.opus", 100, f"t{i}", fuente="pieza", id_pieza=f"{i:032x}")
                                 for i in range(3)), fuente="pieza")
    for p in piezas.pistas:
        p.ruta.write_bytes(b"x")
    rep = Reproductor(mpv, reloj=lambda: T, ganancia_de=lambda p: 5.0)
    rep.sintonizar(piezas)
    assert all("af" not in n.get("options", {}) for _, n in mpv.comandos)
