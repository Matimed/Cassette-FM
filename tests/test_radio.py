from dataclasses import replace
from itertools import islice
import threading
import time
from pathlib import Path

import pytest

from cassette_fm.biblioteca import Estacion, Pista
from cassette_fm.config import Estado
from cassette_fm.audio_router import AudioRouterError
from cassette_fm.radio import BusInactivo, EstacionInexistente, Radio, SinEstaciones, agenda_de


class ReproductorFalso:
    def __init__(self):
        self.llamadas = []
        self.actualizadas = []
        self.pista_actual = None
        self.al_cambiar_pista = None
        self.al_fallar = None
        self.al_cambiar_agenda = None
        self.compartidas = []        # (emisora, compartida, ajuste_reloj) de cada sintonía
        self.enviadas = []           # la emisora tal como se mandó a sintonizar
        self.reacomodadas = []
        self.ajustes_reacomodados = []
        self.marcadas = []           # marcar_compartida: la emisora (o None) de cada llamada
        self.durante_sintonizar = None   # algo que pasa mientras el reproductor arranca (un evento de la emisora nueva)

    def sintonizar(self, estacion, compartida=False, ajuste_reloj=0.0):
        self.llamadas.append(("sintonizar", estacion.nombre))
        if self.durante_sintonizar is not None:
            self.durante_sintonizar()
        self.compartidas.append((estacion.nombre, compartida, ajuste_reloj))
        self.enviadas.append(estacion)

    def reacomodar(self, estacion, ajuste_reloj=None):
        self.reacomodadas.append(estacion)
        self.ajustes_reacomodados.append(ajuste_reloj)

    def marcar_compartida(self, estacion):
        self.marcadas.append(estacion.nombre if estacion else None)

    def detener(self):
        self.llamadas.append(("detener",))

    def volumen(self, valor):
        valor = max(0, min(100, valor))
        self.llamadas.append(("volumen", valor))
        return valor

    def posicion(self):
        return 12.34 if self.pista_actual else None

    def sintonizadas(self):
        return [l[1] for l in self.llamadas if l[0] == "sintonizar"]

    def actualizar(self, estacion):
        self.actualizadas.append(estacion)


def est(nombre, fuente="carpeta"):
    return Estacion(nombre, (Pista(Path(f"/m/{nombre}.mp3"), 100.0, f"tema de {nombre}"),), fuente=fuente)


def crear(nombres=("A", "B", "Regueton 2000"), estado=None, escanear=None, avisar=None, fuentes=None, **extra):
    rep = ReproductorFalso()
    guardados = []
    estado = estado or Estado()
    estaciones = [est(n, (fuentes or {}).get(n, "carpeta")) for n in nombres]
    radio = Radio(rep, estaciones, estado,
                  guardar=lambda e: guardados.append((e.estacion, e.volumen)),
                  escanear=escanear or (lambda: estaciones), avisar=avisar, **extra)
    return radio, rep, guardados, estado


def test_nace_apagada_y_aplica_volumen():
    radio, rep, _, _ = crear(estado=Estado(volumen=55))
    assert radio.encendida is False
    assert ("volumen", 55) in rep.llamadas
    assert rep.sintonizadas() == []


def test_encender_sin_estado_sintoniza_la_primera():
    radio, rep, _, _ = crear()
    radio.encender()
    assert rep.sintonizadas() == ["A"]
    assert radio.encendida


def test_encender_recuerda_la_ultima():
    radio, rep, _, _ = crear(estado=Estado(estacion="B"))
    radio.encender()
    assert rep.sintonizadas() == ["B"]


def test_siguiente_y_anterior_dan_la_vuelta():
    radio, rep, _, _ = crear(estado=Estado(estacion="Regueton 2000"))
    radio.siguiente()
    radio.anterior()
    radio.anterior()
    assert rep.sintonizadas() == ["A", "Regueton 2000", "B"]


def test_siguiente_y_anterior_sin_estacion_actual():
    radio, rep, _, _ = crear()
    radio.siguiente()
    radio2, rep2, _, _ = crear()
    radio2.anterior()
    assert rep.sintonizadas() == ["A"]
    assert rep2.sintonizadas() == ["Regueton 2000"]


def test_siguiente_estando_apagada_enciende():
    radio, rep, _, _ = crear(estado=Estado(estacion="A"))
    assert not radio.encendida
    radio.siguiente()
    assert radio.encendida and rep.sintonizadas() == ["B"]


def test_sintonizar_por_prefijo_y_sin_mayusculas():
    radio, rep, _, _ = crear()
    radio.sintonizar("reg")
    radio.sintonizar("REGUETON 2000")
    assert rep.sintonizadas() == ["Regueton 2000", "Regueton 2000"]


def test_sintonizar_enciende_y_acepta_acentos():
    radio, rep, _, _ = crear(nombres=("Música Ñandú", "Zeta"))
    radio.sintonizar("música ñandú")
    assert radio.encendida and rep.sintonizadas() == ["Música Ñandú"]


def test_sintonizar_inexistente_o_ambiguo():
    radio, _, _, _ = crear(nombres=("Rock", "Rap"))
    with pytest.raises(EstacionInexistente):
        radio.sintonizar("x")
    with pytest.raises(EstacionInexistente):
        radio.sintonizar("r")


def test_coincidencia_exacta_gana_al_prefijo():
    radio, rep, _, _ = crear(nombres=("Rock", "Rocker"))
    radio.sintonizar("rock")
    assert rep.sintonizadas() == ["Rock"]


def test_sin_estaciones():
    radio, _, _, _ = crear(nombres=())
    for accion in (radio.encender, radio.siguiente, radio.anterior):
        with pytest.raises(SinEstaciones):
            accion()
    assert radio.estado()["estaciones"] == []


def test_guarda_estado_al_sintonizar_y_al_cambiar_volumen():
    radio, _, guardados, _ = crear()
    radio.sintonizar("B")
    assert guardados[-1] == ("B", 70)
    radio.volumen(valor=40)
    assert guardados[-1] == ("B", 40)


def test_volumen_delta_y_valor():
    radio, _, _, _ = crear(estado=Estado(volumen=70))
    assert radio.volumen(delta=5) == 75
    assert radio.volumen(delta=-100) == 0
    assert radio.volumen(valor=30) == 30
    assert radio.volumen() == 30


def test_apagar_detiene():
    radio, rep, _, _ = crear()
    radio.encender()
    radio.apagar()
    assert not radio.encendida and rep.llamadas[-1] == ("detener",)
    radio.alternar()
    assert radio.encendida
    radio.alternar()
    assert not radio.encendida


def test_rescan_conserva_o_reubica():
    nuevas = [est("A"), est("B")]
    radio, rep, _, _ = crear(escanear=lambda: nuevas)
    radio.sintonizar("B")
    radio.rescan()
    assert rep.sintonizadas() == ["B"]  # sigue existiendo: no se interrumpe
    nuevas[:] = [est("A")]
    radio.rescan()
    assert rep.sintonizadas() == ["B", "A"]  # desapareció: pasa a la primera
    nuevas[:] = []
    radio.rescan()
    assert not radio.encendida and rep.llamadas[-1] == ("detener",)


def test_dejar_aviso_lo_lleva_el_estado_y_avisa_el_cambio_sin_notificar_de_escritorio():
    """Lo usa el creador de emisoras de la web: el resultado sale por el `aviso` del estado (lo muestra la web)."""
    avisos, cambios = [], []
    radio, *_ = crear(avisar=lambda e, t: avisos.append((e, t)))
    radio.al_cambiar = lambda: cambios.append(1)
    radio.dejar_aviso("Rock", "creada desde la web")
    aviso = radio.estado()["aviso"]
    assert (aviso["emisora"], aviso["texto"]) == ("Rock", "creada desde la web") and aviso["hace"] == 0
    assert cambios and avisos == []


def test_estado_dict():
    radio, rep, _, _ = crear(estado=Estado(estacion="A", volumen=60))
    assert radio.estado() == {"encendida": False, "estacion": "A", "pista": None,
                              "volumen": 60, "estaciones": ["A", "B", "Regueton 2000"],
                              "segundo": None, "fuente": None, "iconos": {}, "usuario": None, "aviso": None,
                              "fuera_del_aire": False, "pista_publica": None, "spotify": True, "webrtc": False,
                              "locutor_muteado": False}
    radio.encender()
    rep.pista_actual = est("A").pistas[0]
    assert radio.estado()["pista"] == "tema de A"
    assert radio.estado()["pista_publica"] == "tema de A"
    rep.pista_actual = Pista(Path("/m/A/grabación 03.mp3"), 100.0, "grabación 03")     # sin tags: el nombre del archivo
    assert radio.estado()["pista"] == "grabación 03"            # en esta PC se ve
    assert radio.estado()["pista_publica"] == "Sin título"      # lo que sale de la PC, no
    assert radio.estado()["segundo"] == 12.3
    assert radio.estado()["encendida"] is True


def test_avisa_al_cambiar_pista():
    avisos = []
    radio, rep, _, _ = crear(avisar=lambda e, t: avisos.append((e, t)))
    radio.sintonizar("A")
    rep.al_cambiar_pista(est("A").pistas[0], est("A"))
    assert avisos == [("A", "tema de A")]


def test_el_aviso_usa_la_estacion_del_evento_y_no_depende_de_encendida():
    avisos = []
    radio, rep, _, _ = crear(avisar=lambda e, t: avisos.append((e, t)))
    assert not radio.encendida
    rep.al_cambiar_pista(est("B").pistas[0], est("B"))
    assert avisos == [("B", "tema de B")]


def test_si_el_reproductor_falla_y_no_hay_otra_emisora_la_radio_se_apaga():
    radio, rep, _, _ = crear(nombres=("A",))
    radio.encender()
    rep.al_fallar(est("A"))
    assert not radio.encendida and rep.llamadas[-1] == ("detener",)


def test_si_una_emisora_falla_prueba_con_otra_antes_de_apagarse():
    avisos = []
    radio, rep, _, estado = crear(avisar=lambda e, t: avisos.append((e, t)))
    radio.encender()
    rep.al_fallar(est("A"), "Spotify no empezó a sonar en 10 s")
    assert radio.encendida and estado.estacion == "B" and rep.sintonizadas() == ["A", "B"]
    assert ("A", "Spotify no empezó a sonar en 10 s · se pasó a B") in avisos


def test_si_la_otra_tambien_falla_se_apaga_y_avisa():
    avisos = []
    radio, rep, _, _ = crear(avisar=lambda e, t: avisos.append((e, t)))
    radio.encender()
    rep.al_fallar(est("A"), "no suena")
    rep.al_fallar(est("B"), "tampoco")
    assert not radio.encendida and rep.sintonizadas() == ["A", "B"] and ("B", "tampoco") in avisos


def test_si_la_otra_emisora_suena_un_fallo_posterior_vuelve_a_probar_otra():
    radio, rep, _, estado = crear()
    radio.encender()
    rep.al_fallar(est("A"))
    rep.al_cambiar_pista(est("B").pistas[0], est("B"))      # B suena: el intento de rescate terminó bien
    rep.al_fallar(est("B"))
    assert radio.encendida and estado.estacion == "Regueton 2000"


def test_cambiar_de_emisora_a_mano_borra_el_intento_de_rescate():
    radio, rep, _, estado = crear(nombres=("A", "B", "C", "D"))
    radio.encender()
    rep.al_fallar(est("A"))                                 # pasa a B
    radio.sintonizar("C")                                   # el usuario elige otra
    rep.al_fallar(est("C"))
    assert radio.encendida and estado.estacion == "D"


def test_sin_otra_emisora_el_ultimo_recurso_reinicia_en_vez_de_apagar():
    avisos, pedidos = [], []
    radio, rep, _, _ = crear(nombres=("A",), avisar=lambda e, t: avisos.append((e, t)))
    radio.ultimo_recurso = lambda e, m: pedidos.append((e.nombre, m)) or True
    radio.encender()
    rep.al_fallar(est("A"), "Spotify no empezó a sonar en 10 s")
    assert pedidos == [("A", "Spotify no empezó a sonar en 10 s")]
    assert radio.encendida and ("detener",) not in rep.llamadas        # no se apaga: el servicio se reinicia y retoma
    assert ("A", "Spotify no empezó a sonar en 10 s · reiniciando el servicio") in avisos


def test_el_ultimo_recurso_llega_despues_de_probar_otra_emisora():
    pedidos = []
    radio, rep, _, estado = crear()
    radio.ultimo_recurso = lambda e, m: pedidos.append(e.nombre) or True
    radio.encender()
    rep.al_fallar(est("A"))                  # pasa a B: todavía no se reinicia nada
    assert pedidos == [] and estado.estacion == "B"
    rep.al_fallar(est("B"))                  # B tampoco: ahora sí
    assert pedidos == ["B"] and radio.encendida


def test_si_el_ultimo_recurso_no_reinicia_se_apaga():
    radio, rep, _, _ = crear(nombres=("A",))
    radio.ultimo_recurso = lambda e, m: False            # ya se reinició hace poco, o no corre bajo systemd
    radio.encender()
    rep.al_fallar(est("A"), "no suena")
    assert not radio.encendida and rep.llamadas[-1] == ("detener",)


def test_si_el_ultimo_recurso_se_rompe_se_apaga():
    def roto(e, m):
        raise RuntimeError("boom")
    radio, rep, _, _ = crear(nombres=("A",))
    radio.ultimo_recurso = roto
    radio.encender()
    rep.al_fallar(est("A"))
    assert not radio.encendida


def test_al_fallar_prefiere_una_emisora_de_otra_fuente():
    # si Spotify anda mal, pasar a otra emisora de Spotify casi seguro falla igual: se prefiere una local
    radio, rep, _, estado = crear(nombres=("A", "B", "C"), fuentes={"A": "spotify", "B": "spotify"})
    radio.encender()
    rep.al_fallar(est("A", "spotify"))
    assert radio.encendida and estado.estacion == "C"


def test_si_todas_son_de_la_misma_fuente_pasa_a_la_siguiente():
    radio, rep, _, estado = crear(nombres=("A", "B"), fuentes={"A": "spotify", "B": "spotify"})
    radio.encender()
    rep.al_fallar(est("A", "spotify"))
    assert radio.encendida and estado.estacion == "B"


def test_si_spotify_pasa_a_otro_dispositivo_se_apaga_sin_probar_otra_emisora():
    # el usuario se puso a escuchar Spotify por su cuenta (en la app de esta PC o en el celular): sintonizar otra emisora de
    # Spotify le volvería a sacar el control, y una de carpeta le sonaría encima. Tampoco se reinicia el servicio
    from cassette_fm.reproductor_spotify import OTRO_DISPOSITIVO
    avisos, pedidos = [], []
    radio, rep, _, estado = crear(nombres=("A", "B", "C"), fuentes={"A": "spotify", "B": "spotify"},
                                  avisar=lambda e, t: avisos.append((e, t)))
    radio.ultimo_recurso = lambda e, m: pedidos.append(e.nombre) or True
    radio.encender()
    rep.al_fallar(est("A", "spotify"), OTRO_DISPOSITIVO)
    assert not radio.encendida and rep.sintonizadas() == ["A"] and pedidos == []
    assert ("A", OTRO_DISPOSITIVO) in avisos


def test_si_spotify_pasa_a_otro_dispositivo_durante_un_rescate_tambien_se_apaga():
    from cassette_fm.reproductor_spotify import OTRO_DISPOSITIVO
    radio, rep, _, estado = crear(nombres=("A", "B", "C"), fuentes={"A": "spotify", "B": "spotify", "C": "spotify"})
    radio.encender()
    rep.al_fallar(est("A", "spotify"), "Spotify no empezó a sonar en 10 s")     # pasa a B
    rep.al_cambiar_pista(est("B", "spotify").pistas[0], est("B", "spotify"))    # B suena
    rep.al_fallar(est("B", "spotify"), OTRO_DISPOSITIVO)
    assert not radio.encendida and rep.sintonizadas() == ["A", "B"]


def test_un_aviso_de_falla_de_otra_estacion_no_apaga_la_actual():
    radio, rep, _, _ = crear()
    radio.sintonizar("B")
    rep.al_fallar(est("A"))   # la falla era de una estación que ya no suena
    assert radio.encendida and rep.sintonizadas() == ["B"]


def test_buscar_normaliza_unicode():
    import unicodedata
    nfd = unicodedata.normalize("NFD", "Música Ñandú")
    radio, rep, _, _ = crear(nombres=(nfd, "Zeta"))
    radio.sintonizar(unicodedata.normalize("NFC", "música ñandú"))
    assert rep.sintonizadas() == [nfd]


def test_rescan_no_bloquea_el_estado_mientras_escanea():
    liberar = threading.Event()
    entro = threading.Event()

    def lento():
        entro.set()
        liberar.wait(5)
        return [est("A")]

    radio, _, _, _ = crear(escanear=lento)
    hilo = threading.Thread(target=radio.rescan)
    hilo.start()
    assert entro.wait(2)
    resultado = []
    consulta = threading.Thread(target=lambda: resultado.append(radio.estado()))
    consulta.start()
    consulta.join(1)
    respondio_mientras_escaneaba = bool(resultado)
    liberar.set()
    hilo.join(2)
    assert respondio_mientras_escaneaba, "estado() quedó bloqueado por rescan"


def test_cambios_rapidos():
    radio, rep, _, _ = crear()
    hilos = [threading.Thread(target=radio.siguiente) for _ in range(10)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert len(rep.sintonizadas()) == 10
    assert rep.sintonizadas()[-1] == radio.estado()["estacion"]


def test_sintonizar_fallida_no_cambia_la_estacion_ni_enciende():
    radio, rep, guardados, estado = crear(estado=Estado(estacion="A"))

    def falla(estacion):
        raise RuntimeError("mpv")

    rep.sintonizar = falla
    with pytest.raises(RuntimeError):
        radio.sintonizar("B")
    assert estado.estacion == "A" and not radio.encendida
    assert guardados == []


def test_volumen_cero_apaga():
    radio, rep, _, _ = crear(estado=Estado(volumen=10))
    radio.encender()
    assert radio.volumen(delta=-10) == 0
    assert not radio.encendida and rep.llamadas[-1] == ("detener",)


def test_subir_volumen_enciende_la_estacion_guardada():
    radio, rep, _, _ = crear(estado=Estado(estacion="B", volumen=0))
    assert radio.volumen(delta=10) == 10
    assert radio.encendida and rep.sintonizadas() == ["B"]


def test_subir_volumen_enciende_la_primera_si_no_hay_guardada():
    radio, rep, _, _ = crear(estado=Estado(volumen=0))
    radio.volumen(delta=10)
    assert radio.encendida and rep.sintonizadas() == ["A"]


def test_apagar_conserva_el_volumen_y_subir_lo_suma():
    radio, rep, _, estado = crear(estado=Estado(volumen=70))
    radio.encender()
    radio.apagar()
    assert estado.volumen == 70
    assert radio.volumen(delta=10) == 80
    assert radio.encendida


def test_bajar_volumen_apagada_no_enciende():
    radio, rep, _, _ = crear(estado=Estado(volumen=50))
    assert radio.volumen(delta=-10) == 40
    assert not radio.encendida and rep.sintonizadas() == []


def test_bajar_en_cero_apagada_sigue_apagada():
    radio, rep, _, _ = crear(estado=Estado(volumen=0))
    assert radio.volumen(delta=-10) == 0
    assert not radio.encendida and rep.sintonizadas() == []


def test_encender_con_volumen_cero_sube_a_50():
    radio, rep, _, _ = crear(estado=Estado(volumen=0))
    rep.llamadas.clear()
    radio.encender()
    assert radio.volumen() == 50
    assert rep.llamadas.index(("volumen", 50)) < rep.llamadas.index(("sintonizar", "A"))


def test_rotar_con_volumen_cero_sube_a_50():
    radio, _, _, _ = crear(estado=Estado(volumen=0))
    radio.siguiente()
    assert radio.encendida and radio.volumen() == 50


def test_subir_sin_estaciones_guarda_el_volumen_y_falla():
    radio, _, _, _ = crear(nombres=(), estado=Estado(volumen=0))
    with pytest.raises(SinEstaciones):
        radio.volumen(delta=10)
    assert radio.volumen() == 10



# --- DJ (Etapa 3, parte 1) ---

import logging  # noqa: E402

from cassette_fm.agenda import EPOCA  # noqa: E402
from cassette_fm.config import ConfigDJ  # noqa: E402
from cassette_fm.radio import DJInactivo, RadioApagada  # noqa: E402


class LocutorFalso:
    def __init__(self):
        self.llamadas = []
        self.hablando = False
        self.muteado = False
        self.registrados = []
        self.fallas = 0

    def al_sintonizar(self, nombre):
        self.llamadas.append(("al_sintonizar", nombre))

    def silenciar(self, muteado):
        self.muteado = muteado
        self.llamadas.append(("silenciar", muteado))

    def detener(self):
        self.llamadas.append(("detener",))

    def volumen(self, valor):
        self.llamadas.append(("volumen", valor))

    def pista_iniciada(self, pista, nombre, desfase=0.0):
        self.llamadas.append(("pista_iniciada", pista, nombre, desfase))

    def descartar_estacion(self, estacion, desde=None):
        self.llamadas.append(("descartar_estacion", estacion))

    def registrar(self, i):
        if self.fallas:
            self.fallas -= 1
            raise ValueError("se superpone con otra intervención")
        self.registrados.append(i)

    def vigentes(self):
        return list(self.registrados)

    def vaciar(self, estacion=None):
        self.llamadas.append(("vaciar", estacion))
        quitadas = [i for i in self.registrados if estacion is None or i.estacion == estacion]
        self.registrados = [i for i in self.registrados if i not in quitadas]
        return quitadas, len(quitadas), getattr(self, "conservadas", 0)


def con_dj(tmp_path, cfg=None, **kw):
    loc = LocutorFalso()
    radio, rep, guardados, estado = crear(
        dj=loc, dir_clips=tmp_path / "clips", configuracion_dj=lambda n: cfg or ConfigDJ(activo=True),
        reloj=lambda: EPOCA + 10, **kw)
    loc.llamadas = rep.llamadas          # una sola línea de tiempo para comprobar el orden
    return radio, rep, loc


def test_sintonizar_avisa_al_locutor_despues_del_reproductor(tmp_path):
    radio, rep, loc = con_dj(tmp_path)
    radio.sintonizar("B")
    assert rep.llamadas.index(("sintonizar", "B")) < rep.llamadas.index(("al_sintonizar", "B"))


def test_apagar_detiene_al_locutor(tmp_path):
    radio, rep, loc = con_dj(tmp_path)
    radio.encender()
    radio.apagar()
    assert ("detener",) in rep.llamadas and rep.llamadas.count(("detener",)) >= 2   # reproductor y locutor


def test_el_volumen_llega_al_locutor_incluso_en_cero(tmp_path):
    radio, rep, loc = con_dj(tmp_path)
    radio.encender()
    radio.volumen(valor=40)
    radio.volumen(valor=0)
    assert ("volumen", 40) in rep.llamadas and rep.llamadas.count(("volumen", 0)) >= 2


def test_el_volumen_inicial_y_el_minimo_tambien_llegan_al_locutor(tmp_path):
    loc = LocutorFalso()
    crear(estado=Estado(volumen=55), dj=loc)
    assert ("volumen", 55) in loc.llamadas
    radio, rep, loc2 = con_dj(tmp_path, estado=Estado(volumen=0))
    radio.encender()
    assert ("volumen", 50) in rep.llamadas


def test_pista_iniciada_llega_al_locutor_con_el_nombre_de_la_estacion(tmp_path):
    radio, rep, loc = con_dj(tmp_path)
    radio.sintonizar("A")
    rep.al_cambiar_pista(est("A").pistas[0], est("A"))
    assert ("pista_iniciada", est("A").pistas[0], "A", 0.0) in rep.llamadas


def test_sin_locutor_todo_sigue_andando():
    radio, rep, _, _ = crear()
    radio.sintonizar("A")
    rep.al_cambiar_pista(est("A").pistas[0], est("A"))
    radio.volumen(valor=30)
    radio.apagar()
    assert radio.dj_estado() == {"activo": False, "hablando": False, "desfase_segundos": None,
                                 "intervenciones": [], "planificador": None}


def test_el_desfase_se_mide_menos_en_el_primer_tema_de_la_sintonia(tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger="cassette_fm")
    cfg = ConfigDJ(activo=True, desfase_aviso_segundos=2.0)
    radio, rep, loc = con_dj(tmp_path, cfg=cfg)
    radio.sintonizar("A")
    tema = est("A")
    rep.al_cambiar_pista(tema.pistas[0], tema)                 # el tema en el que se entró: no se mide
    assert radio.dj_estado()["desfase_segundos"] is None
    rep.al_cambiar_pista(tema.pistas[0], tema)                 # reloj = EPOCA + 10: la agenda ya contó 10 s
    assert radio.dj_estado()["desfase_segundos"] == pytest.approx(10.0)
    assert "desfase" in caplog.text


def _arranques(loc):
    return [llamada for llamada in loc.llamadas if llamada[0] == "pista_iniciada"]


def test_el_locutor_recibe_el_desfase_medido_en_cada_arranque(tmp_path):
    radio, rep, loc = con_dj(tmp_path)
    radio.sintonizar("A")
    tema = est("A")
    rep.al_cambiar_pista(tema.pistas[0], tema)                 # el tema en el que se entró: sale alineado, no se mide
    rep.al_cambiar_pista(tema.pistas[0], tema)                 # reloj = EPOCA + 10: la agenda ya contó 10 s
    primero, segundo = _arranques(loc)
    assert primero == ("pista_iniciada", tema.pistas[0], "A", 0.0)
    assert segundo[:3] == ("pista_iniciada", tema.pistas[0], "A") and segundo[3] == pytest.approx(10.0)
    assert segundo[3] == pytest.approx(radio.dj_estado()["desfase_segundos"])


def test_un_tema_que_no_esta_en_la_agenda_le_pasa_desfase_cero_al_locutor(tmp_path):
    radio, rep, loc = con_dj(tmp_path)
    radio.sintonizar("A")
    tema = est("A")
    rep.al_cambiar_pista(tema.pistas[0], tema)
    ajena = Pista(Path("/m/ajena.mp3"), 50.0, "ajena")
    rep.al_cambiar_pista(ajena, tema)                          # ni el actual ni el siguiente de la agenda
    assert _arranques(loc)[-1][3] == 0.0 and radio.dj_estado()["desfase_segundos"] is None


def test_mutear_el_locutor_lo_guarda_en_el_estado_y_avisa_al_locutor(tmp_path):
    radio, rep, loc = con_dj(tmp_path)
    cambios = []
    radio.escuchar_cambios(lambda: cambios.append(1))
    assert radio.estado()["locutor_muteado"] is False
    assert radio.mutear_locutor(True) is True
    assert radio.estado()["locutor_muteado"] is True
    assert ("silenciar", True) in loc.llamadas
    assert cambios                                    # el sitio se entera enseguida
    assert radio.mutear_locutor(False) is False
    assert radio.estado()["locutor_muteado"] is False and ("silenciar", False) in loc.llamadas


def test_mutear_el_locutor_persiste_el_estado():
    guardados = []
    estado = Estado()
    rep = ReproductorFalso()
    radio = Radio(rep, [est("A")], estado, guardar=lambda e: guardados.append(e.locutor_muteado),
                  escanear=lambda: [est("A")])
    radio.mutear_locutor(True)
    assert guardados == [True] and estado.locutor_muteado is True      # sin locutor igual se recuerda


def test_el_muteo_guardado_se_aplica_al_locutor_al_armar_la_radio(tmp_path):
    radio, rep, loc = con_dj(tmp_path, estado=Estado(locutor_muteado=True))
    assert radio.estado()["locutor_muteado"] is True and loc.muteado is True


def test_dj_estado_distingue_si_esta_pc_fabrica_voces(tmp_path):
    radio, _, loc = con_dj(tmp_path)
    assert radio.dj_estado()["activo"] is True
    radio, _, _ = con_dj(tmp_path, fabrica_dj=False)       # oye las voces compartidas pero no fabrica
    assert radio.dj_estado()["activo"] is False
    with pytest.raises(DJInactivo):
        radio.dj_probar()


def test_dj_probar_sin_dj_da_DJInactivo():
    radio, _, _, _ = crear()
    with pytest.raises(DJInactivo):
        radio.dj_probar()


def test_dj_probar_con_la_radio_apagada_da_RadioApagada(tmp_path):
    radio, _, _ = con_dj(tmp_path)
    with pytest.raises(RadioApagada):
        radio.dj_probar()


def test_dj_probar_registra_en_la_proxima_transicion_con_margen(tmp_path):
    radio, rep, loc = con_dj(tmp_path)
    radio.sintonizar("A")                                       # tema de 100 s; reloj = EPOCA + 10
    r = radio.dj_probar(en_segundos=20.0)
    i = loc.registrados[0]
    assert i.estacion == "A" and i.pista_destino == "/m/A.mp3"
    assert i.inicio == pytest.approx(EPOCA + 100 + 1.0)         # próximo tema + retraso_voz_segundos
    assert i.inicio >= EPOCA + 10 + 20
    assert i.duracion == pytest.approx(8.0, abs=0.1)
    assert i.audio.parent == tmp_path / "clips" and i.audio.exists()
    assert r["estacion"] == "A" and r["duracion"] == pytest.approx(i.duracion)


def test_dj_probar_respeta_el_margen_pedido(tmp_path):
    radio, rep, loc = con_dj(tmp_path)
    radio.sintonizar("A")
    radio.dj_probar(en_segundos=150.0)                          # el tema de EPOCA+100 ya no alcanza
    assert loc.registrados[0].inicio == pytest.approx(EPOCA + 200 + 1.0)


def test_dj_probar_salta_huecos_ocupados(tmp_path):
    radio, rep, loc = con_dj(tmp_path)
    radio.sintonizar("A")
    loc.fallas = 1
    radio.dj_probar(en_segundos=20.0)
    assert loc.registrados[0].inicio == pytest.approx(EPOCA + 200 + 1.0)
    assert len(list((tmp_path / "clips").iterdir())) == 1       # se reutiliza el mismo clip, no se copia de nuevo


def test_dj_probar_rechaza_audio_inexistente_o_demasiado_largo(tmp_path, crear_wav):
    radio, rep, loc = con_dj(tmp_path)
    radio.sintonizar("A")
    with pytest.raises(ValueError):
        radio.dj_probar(audio=tmp_path / "no-existe.wav")
    largo = crear_wav(tmp_path / "largo.wav", 20.0)
    with pytest.raises(ValueError):
        radio.dj_probar(audio=largo)
    assert loc.registrados == []
    assert not (tmp_path / "clips").exists() or list((tmp_path / "clips").iterdir()) == []


def test_dj_probar_usa_el_audio_dado(tmp_path, crear_wav):
    radio, rep, loc = con_dj(tmp_path)
    radio.sintonizar("A")
    mio = crear_wav(tmp_path / "mio.wav", 5.0)
    radio.dj_probar(audio=mio)
    assert loc.registrados[0].duracion == pytest.approx(5.0, abs=0.1)
    assert mio.exists()                                          # el original no se toca


def test_dj_estado_lista_las_intervenciones_vigentes(tmp_path):
    radio, rep, loc = con_dj(tmp_path)
    radio.sintonizar("A")
    radio.dj_probar(en_segundos=20.0)
    e = radio.dj_estado()
    assert e["activo"] is True and e["hablando"] is False
    (item,) = e["intervenciones"]
    assert item["estacion"] == "A" and item["texto"] == "(clip de prueba)"
    assert item["en_segundos"] == pytest.approx(91.0)            # (EPOCA+101) - (EPOCA+10)


# --- planificador del DJ ---

class PlanificadorFalso:
    def __init__(self, linea):
        self.linea = linea
        self.rescan_estado = None
        self.radio = None
        self.pedidos = []

    def al_sintonizar(self, estacion):
        self.linea.append(("planificador.al_sintonizar", estacion.nombre))

    def al_apagar(self):
        self.linea.append(("planificador.al_apagar",))

    def al_rescan(self, estaciones):
        self.linea.append(("planificador.al_rescan", [e.nombre for e in estaciones]))
        if self.radio is not None:        # desde otro hilo: si el lock de la radio estuviera tomado, se traba
            r = []
            h = threading.Thread(target=lambda: r.append(self.radio.estado()), daemon=True)
            h.start()
            h.join(1.0)
            self.rescan_estado = r[0] if r else "bloqueado"

    def modo(self, nuevo=None):
        self.modos = getattr(self, "modos", []) + [nuevo]
        return {"modo": nuevo or "plantillas"}

    def pedir_ahora(self, en_segundos):
        self.pedidos.append(en_segundos)
        return {"id": "x", "estacion": "A", "inicio": 1.0, "en_segundos": en_segundos}

    def limpiar(self, nombre=None):
        self.linea.append(("planificador.limpiar", nombre))
        return getattr(self, "cancela", False)

    def estado(self):
        return {"estacion": "A", "en_curso": None, "servicio": "ok", "error": None, "proximo_intento_en": None}


def crear_con_planificador(tmp_path, **kw):
    loc = LocutorFalso()
    plan = PlanificadorFalso(loc.llamadas)
    radio, rep, guardados, estado = crear(
        dj=loc, dir_clips=tmp_path / "clips", configuracion_dj=lambda n: ConfigDJ(activo=True),
        reloj=lambda: EPOCA + 10, planificador=plan, **kw)
    loc.llamadas = plan.linea = rep.llamadas
    plan.radio = radio
    return radio, rep, loc, plan


def test_sintonizar_avisa_al_planificador_despues_del_locutor(tmp_path):
    radio, rep, loc, plan = crear_con_planificador(tmp_path)
    radio.sintonizar("B")
    ll = rep.llamadas
    assert ll.index(("al_sintonizar", "B")) < ll.index(("planificador.al_sintonizar", "B"))


def test_apagar_avisa_al_planificador(tmp_path):
    radio, rep, loc, plan = crear_con_planificador(tmp_path)
    radio.encender()
    radio.apagar()
    assert ("planificador.al_apagar",) in rep.llamadas


def test_rescan_avisa_al_planificador_fuera_del_lock(tmp_path):
    radio, rep, loc, plan = crear_con_planificador(tmp_path)
    radio.encender()
    radio.rescan()
    assert ("planificador.al_rescan", ["A", "B", "Regueton 2000"]) in rep.llamadas
    assert isinstance(plan.rescan_estado, dict)       # no quedó bloqueado


def test_sin_planificador_todo_sigue_andando(tmp_path):
    radio, rep, loc = con_dj(tmp_path)
    radio.sintonizar("A")
    radio.rescan()
    radio.apagar()
    assert radio.dj_estado()["planificador"] is None


def test_dj_estado_incluye_el_planificador(tmp_path):
    radio, rep, loc, plan = crear_con_planificador(tmp_path)
    assert radio.dj_estado()["planificador"] == plan.estado()
    sin_dj, _, _, _ = crear()
    assert sin_dj.dj_estado()["planificador"] is None


def test_dj_pedir_sin_planificador_da_DJInactivo(tmp_path):
    from cassette_fm.radio import DJInactivo
    radio, rep, loc = con_dj(tmp_path)
    with pytest.raises(DJInactivo):
        radio.dj_pedir()
    sin_dj, _, _, _ = crear()
    with pytest.raises(DJInactivo):
        sin_dj.dj_pedir()


def test_dj_pedir_con_la_radio_apagada_da_RadioApagada(tmp_path):
    from cassette_fm.radio import RadioApagada
    radio, rep, loc, plan = crear_con_planificador(tmp_path)
    with pytest.raises(RadioApagada):
        radio.dj_pedir()
    assert plan.pedidos == []


def test_dj_pedir_delega_en_el_planificador(tmp_path):
    radio, rep, loc, plan = crear_con_planificador(tmp_path)
    radio.encender()
    assert radio.dj_pedir(45.0)["en_segundos"] == 45.0
    radio.dj_pedir()
    assert plan.pedidos == [45.0, 20.0]


def test_dj_modo_sin_planificador_da_DJInactivo(tmp_path):
    from cassette_fm.radio import DJInactivo
    radio, rep, loc = con_dj(tmp_path)
    with pytest.raises(DJInactivo):
        radio.dj_modo()
    sin_dj, _, _, _ = crear()
    with pytest.raises(DJInactivo):
        sin_dj.dj_modo("llm")


def test_dj_modo_delega(tmp_path):
    radio, rep, loc, plan = crear_con_planificador(tmp_path)
    assert radio.dj_modo() == {"modo": "plantillas"}
    assert radio.dj_modo("llm") == {"modo": "llm"}
    assert plan.modos == [None, "llm"]


def test_una_falla_con_motivo_sin_otra_emisora_apaga_y_avisa():
    avisos = []
    radio, rep, _, _ = crear(nombres=("A",), avisar=lambda e, t: avisos.append((e, t)))
    radio.encender()
    rep.al_fallar(est("A"), "Spotify se está escuchando en otro dispositivo")
    assert not radio.encendida and ("A", "Spotify se está escuchando en otro dispositivo") in avisos


def test_el_estado_dice_la_fuente():
    radio, _, _, _ = crear()
    assert radio.estado()["fuente"] is None
    radio.encender()
    assert radio.estado()["fuente"] == "carpeta"


def test_al_cambiar_se_llama_al_sintonizar_apagar_y_cambiar_de_tema():
    radio, rep, _, _ = crear()
    cambios = []
    radio.al_cambiar = lambda: cambios.append(radio.encendida)
    radio.siguiente()
    radio.apagar()
    rep.al_cambiar_pista(est("A").pistas[0], est("A"))
    assert cambios == [True, False, False]


def test_al_cambiar_que_falla_no_rompe_la_radio():
    radio, _, _, _ = crear()
    radio.al_cambiar = lambda: 1 / 0
    radio.encender()
    assert radio.encendida


def test_sonando_da_emisora_y_pista():
    radio, rep, _, _ = crear()
    assert radio.sonando() is None
    radio.sintonizar("B")
    rep.pista_actual = est("B").pistas[0]
    assert radio.sonando() == ("B", est("B").pistas[0])
    radio.apagar()
    assert radio.sonando() is None


# --- pedidos (etapa 7a) ---

from cassette_fm.agenda import EPOCA, secuencia
from cassette_fm.biblioteca import Pedido

PEDIDO = Pista(None, 180.0, "Queen - Pedido", fuente="spotify", artista="Queen", cancion="Pedido",
               uri="spotify:track:p")


def _agenda(corrimiento=0.0, pedidos=()):
    return {"corrimiento": corrimiento, "pedidos": [
        {"inicio": inicio, "uri": p.uri, "ruta": None, "duracion": p.duracion, "titulo": p.titulo,
         "artista": p.artista, "cancion": p.cancion, "album": p.album, "isrc": p.isrc} for p, inicio in pedidos]}


class PlanificadorDePedidos:
    def __init__(self):
        self.agendas = []
        self.agendas_completas = []
        self.encolados = []
        self.desencolados = []

    def al_sintonizar(self, estacion):
        pass

    def al_apagar(self):
        pass

    def al_rescan(self, estaciones):
        pass

    def al_cambiar_agenda(self, estacion, nuevo):
        self.agendas.append((estacion.nombre, nuevo))
        self.agendas_completas.append(estacion)

    def al_encolado(self, pista, estacion, fin_actual):
        self.encolados.append((pista, estacion.nombre, fin_actual))

    def al_desencolado(self, clave):
        self.desencolados.append(clave)

    def limpiar(self, nombre=None):
        return False


def _estacion(radio, nombre):
    return next(e for e in radio.estaciones() if e.nombre == nombre)


def test_al_crear_aplica_las_agendas_guardadas():
    ahora = EPOCA + 5000
    estado = Estado(agendas={"B": _agenda(30.0, [(PEDIDO, ahora - 10)])})
    radio, _, _, _ = crear(estado=estado, reloj=lambda: ahora)
    b = _estacion(radio, "B")
    assert b.corrimiento == 30.0 and b.pedidos == (Pedido(PEDIDO, ahora - 10),)
    assert _estacion(radio, "A").pedidos == ()


def test_pedidos_vencidos_se_pliegan_al_crear():
    ahora = EPOCA + 5000
    estado = Estado(agendas={"B": _agenda(0.0, [(PEDIDO, ahora - 500)])})
    radio, _, _, _ = crear(estado=estado, reloj=lambda: ahora)
    b = _estacion(radio, "B")
    assert b.pedidos == () and b.corrimiento == 180.0


def test_rescan_conserva_los_pedidos():
    ahora = EPOCA + 5000
    estado = Estado(agendas={"B": _agenda(0.0, [(PEDIDO, ahora - 10)])})
    radio, _, _, _ = crear(estado=estado, reloj=lambda: ahora)
    radio.rescan()
    assert _estacion(radio, "B").pedidos == (Pedido(PEDIDO, ahora - 10),)


def test_agendas_de_una_emisora_que_no_esta_no_rompen():
    estado = Estado(agendas={"Vieja": _agenda(10.0)})
    radio, _, _, estado = crear(estado=estado)
    radio.rescan()
    assert [e.corrimiento for e in radio.estaciones()] == [0.0, 0.0, 0.0]
    assert "Vieja" in estado.agendas          # se conserva por si vuelve


def test_al_cambiar_agenda_reemplaza_guarda_y_avisa():
    plan = PlanificadorDePedidos()
    radio, rep, guardados, estado = crear(planificador=plan)
    nueva = replace(_estacion(radio, "B"), pedidos=(Pedido(PEDIDO, EPOCA + 100),))
    rep.al_cambiar_agenda(nueva, nueva.pedidos[0])
    assert _estacion(radio, "B") == nueva
    assert estado.agendas["B"] == _agenda(0.0, [(PEDIDO, EPOCA + 100)])
    assert guardados
    assert plan.agendas == [("B", Pedido(PEDIDO, EPOCA + 100))]


def test_al_encolado_pasa_al_planificador():
    plan = PlanificadorDePedidos()
    radio, rep, _, _ = crear(planificador=plan)
    b = _estacion(radio, "B")
    rep.al_encolado(PEDIDO, b, 1234.0)
    assert plan.encolados == [(PEDIDO, "B", 1234.0)]


def test_desencolado_llega_al_planificador():
    plan = PlanificadorDePedidos()
    radio, rep, _, _ = crear(planificador=plan)
    rep.al_desencolado("spotify:track:x")
    assert plan.desencolados == ["spotify:track:x"]


def test_cambio_de_agenda_conserva_las_pistas_de_la_radio():
    plan = PlanificadorDePedidos()
    radio, rep, _, _ = crear(planificador=plan)
    b = _estacion(radio, "B")
    # el reproductor armó la agenda con las pistas de antes de un rescan
    vieja = replace(b, pistas=est("Vieja").pistas, corrimiento=10.0, pedidos=(Pedido(PEDIDO, EPOCA + 100),))
    rep.al_cambiar_agenda(vieja, vieja.pedidos[0])
    nueva = _estacion(radio, "B")
    assert nueva.pistas == b.pistas and nueva.corrimiento == 10.0 and nueva.pedidos == vieja.pedidos


def test_al_sintonizar_pliega_los_pedidos_vencidos():
    t = [EPOCA + 5000]
    estado = Estado(agendas={"B": _agenda(0.0, [(PEDIDO, EPOCA + 4990)])})
    radio, rep, _, estado = crear(estado=estado, reloj=lambda: t[0])
    t[0] = EPOCA + 5300
    radio.sintonizar("B")
    assert _estacion(radio, "B").pedidos == ()
    assert estado.agendas["B"]["corrimiento"] == 180.0


def test_reinicio_a_mitad_del_pedido_lo_retoma():
    ahora = EPOCA + 5000
    estado = Estado(estacion="B", agendas={"B": _agenda(0.0, [(PEDIDO, ahora - 42)])})
    radio, _, _, _ = crear(estado=estado, reloj=lambda: ahora)
    pista, desde = next(secuencia(_estacion(radio, "B"), ahora))
    assert pista == PEDIDO and desde == 42


def test_rescan_le_pasa_al_reproductor_la_emisora_que_suena():
    radio, rep, _, _ = crear()
    radio.rescan()
    assert rep.actualizadas == []                           # apagada: nada que actualizar
    radio.sintonizar("B")
    radio.rescan()
    assert rep.actualizadas == [_estacion(radio, "B")]


def test_estado_trae_los_iconos():
    radio, _, _, _ = crear(iconos=lambda: {"A": "/x.png"})
    assert radio.estado()["iconos"] == {"A": "/x.png"}
    sin, _, _, _ = crear()
    assert sin.estado()["iconos"] == {}


class RouterFalso:
    def __init__(self):
        self.volumenes = []
        self.local_monitor_enabled = False
        self.error = None

    def set_local_volume(self, percent):
        if self.error:
            raise self.error
        self.volumenes.append(percent)

    def enable_local_monitor(self):
        self.local_monitor_enabled = True

    def disable_local_monitor(self):
        self.local_monitor_enabled = False


def test_con_bus_el_volumen_de_la_radio_es_el_del_monitor_y_las_fuentes_quedan_al_100():
    router = RouterFalso()
    radio, rep, _, _ = crear(estado=Estado(volumen=55), router=router)
    assert router.volumenes == [55]
    assert rep.llamadas == [("volumen", 100)]
    assert radio.volumen(valor=30) == 30
    assert router.volumenes == [55, 30] and rep.llamadas[-1] == ("volumen", 100)
    assert radio.estado()["volumen"] == 30


def test_con_bus_el_volumen_se_acota_a_0_100():
    router = RouterFalso()
    radio, _, _, _ = crear(estado=Estado(volumen=70), router=router)
    assert radio.volumen(delta=500) == 100
    assert radio.volumen(delta=-500) == 0
    assert router.volumenes[-2:] == [100, 0]


def test_con_bus_volumen_0_solo_silencia_el_monitor_y_la_transmision_sigue():
    router = RouterFalso()
    radio, rep, _, _ = crear(estado=Estado(volumen=10), router=router)
    radio.encender()
    radio.volumen(valor=0)
    assert router.volumenes[-1] == 0 and router.local_monitor_enabled is False
    assert radio.encendida is True and ("detener",) not in rep.llamadas
    assert rep.llamadas[-1] == ("volumen", 100)          # las fuentes no se tocan


def test_con_bus_subir_el_volumen_desde_0_vuelve_a_prender_el_monitor_sin_resintonizar():
    router = RouterFalso()
    radio, rep, _, _ = crear(estado=Estado(volumen=10), router=router)
    radio.encender()
    radio.volumen(valor=0)
    radio.volumen(delta=15)
    assert router.local_monitor_enabled is True and radio.encendida is True
    assert rep.sintonizadas() == ["A"]


def test_con_bus_un_error_del_router_no_rompe_el_volumen_de_la_radio():
    router = RouterFalso()
    radio, _, guardados, estado = crear(estado=Estado(volumen=70), router=router)
    router.error = AudioRouterError("sin sink-input")
    assert radio.volumen(valor=20) == 20
    assert estado.volumen == 20


def test_sin_bus_el_estado_no_trae_monitor_y_el_volumen_va_a_las_fuentes():
    radio, rep, _, _ = crear(estado=Estado(volumen=55))
    assert "monitor_local" not in radio.estado()
    assert rep.llamadas == [("volumen", 55)]
    with pytest.raises(BusInactivo):
        radio.monitor(True)


def test_el_monitor_se_prende_y_apaga_y_se_recuerda():
    router = RouterFalso()
    radio, _, guardados, estado = crear(router=router, estado=Estado(monitor_local=False))
    assert radio.estado()["monitor_local"] is False and router.local_monitor_enabled is False
    assert radio.monitor(True) is True
    assert router.local_monitor_enabled and estado.monitor_local is True
    assert radio.estado()["monitor_local"] is True
    assert radio.monitor(False) is False and not router.local_monitor_enabled
    assert estado.monitor_local is False


def test_al_nacer_la_radio_respeta_el_monitor_guardado():
    router = RouterFalso()
    crear(router=router, estado=Estado(monitor_local=True))
    assert router.local_monitor_enabled is True
    router2 = RouterFalso()
    crear(router=router2, estado=Estado(monitor_local=False))
    assert router2.local_monitor_enabled is False


def test_con_bus_alternar_silencia_y_vuelve_sin_cortar_la_transmision():
    router = RouterFalso()
    radio, rep, _, estado = crear(router=router)
    radio.encender()
    radio.alternar()
    assert router.local_monitor_enabled is False and radio.encendida is True
    assert estado.monitor_local is False and ("detener",) not in rep.llamadas
    radio.alternar()
    assert router.local_monitor_enabled is True and rep.sintonizadas() == ["A"]


def test_con_bus_alternar_apagada_enciende_y_prende_el_monitor():
    router = RouterFalso()
    radio, rep, _, _ = crear(router=router, estado=Estado(monitor_local=False))
    radio.alternar()
    assert radio.encendida and router.local_monitor_enabled and rep.sintonizadas() == ["A"]


def test_con_bus_silenciar_deja_la_radio_prendida_y_sin_bus_la_apaga():
    router = RouterFalso()
    radio, rep, _, _ = crear(router=router)
    radio.encender()
    radio.silenciar()
    assert radio.encendida is True and router.local_monitor_enabled is False
    sin_bus, rep2, _, _ = crear()
    sin_bus.encender()
    sin_bus.silenciar()
    assert sin_bus.encendida is False and ("detener",) in rep2.llamadas


def test_con_bus_apagar_es_el_unico_que_corta_la_transmision():
    router = RouterFalso()
    radio, rep, _, _ = crear(router=router)
    radio.encender()
    radio.apagar()
    assert radio.encendida is False and ("detener",) in rep.llamadas


def test_con_bus_encender_con_el_monitor_apagado_solo_lo_prende():
    router = RouterFalso()
    radio, rep, _, _ = crear(router=router)
    radio.encender()
    radio.silenciar()
    radio.encender()
    assert router.local_monitor_enabled is True and rep.sintonizadas() == ["A"]


def test_con_bus_sintonizar_con_el_monitor_apagado_lo_prende():
    router = RouterFalso()
    radio, rep, _, _ = crear(router=router)
    radio.encender()
    radio.silenciar()
    radio.siguiente()
    assert router.local_monitor_enabled is True and rep.sintonizadas() == ["A", "B"]


def test_con_bus_prender_el_monitor_con_volumen_0_sube_a_50():
    router = RouterFalso()
    radio, _, _, estado = crear(router=router, estado=Estado(volumen=0, monitor_local=False))
    radio.alternar()
    assert estado.volumen == 50 and router.volumenes[-1] == 50


@pytest.mark.parametrize("encendida", [False, True])
@pytest.mark.parametrize("monitor", [False, True])
def test_sintonizar_sin_oir_aca_deja_el_monitor_como_estaba(encendida, monitor):
    router = RouterFalso()
    radio, rep, _, estado = crear(router=router, estado=Estado(monitor_local=monitor))
    if encendida:
        radio.encender()
        router.local_monitor_enabled, estado.monitor_local = monitor, monitor    # lo dejamos como está en la prueba
    radio.sintonizar("B", oir_aca=False)
    assert rep.sintonizadas()[-1] == "B" and radio.encendida is True
    assert router.local_monitor_enabled is monitor and estado.monitor_local is monitor


def test_sintonizar_sin_oir_aca_no_sube_el_volumen_en_0():
    router = RouterFalso()
    radio, _, _, estado = crear(router=router, estado=Estado(volumen=0, monitor_local=False))
    radio.sintonizar("B", oir_aca=False)
    assert estado.volumen == 0 and router.volumenes[-1] == 0


def test_sintonizar_normal_sigue_prendiendo_el_monitor():
    router = RouterFalso()
    radio, _, _, estado = crear(router=router, estado=Estado(monitor_local=False))
    radio.sintonizar("B")
    assert router.local_monitor_enabled is True and estado.monitor_local is True


# --- varios interesados y rotar desde la red ---

def test_varios_interesados_reciben_cada_cambio():
    radio, _, _, _ = crear()
    a, b, c = [], [], []
    radio.al_cambiar = lambda: a.append(1)
    radio.escuchar_cambios(lambda: b.append(1))
    radio.escuchar_cambios(lambda: c.append(1))
    radio.sintonizar("B")
    assert a and len(a) == len(b) == len(c)


def test_un_interesado_que_falla_no_frena_a_los_otros(caplog):
    radio, _, _, _ = crear()
    recibidos = []

    def explota():
        raise RuntimeError("x")

    radio.escuchar_cambios(explota)
    radio.escuchar_cambios(lambda: recibidos.append(1))
    radio.sintonizar("B")
    assert recibidos and "error al avisar" in caplog.text


@pytest.mark.parametrize("metodo, esperada", [("siguiente", "B"), ("anterior", "Regueton 2000")])
def test_rotar_desde_la_red_no_prende_el_monitor_ni_sube_el_volumen(metodo, esperada):
    router = RouterFalso()
    radio, rep, _, estado = crear(router=router, estado=Estado(estacion="A", volumen=0, monitor_local=False))
    getattr(radio, metodo)(oir_aca=False)
    assert rep.sintonizadas()[-1] == esperada and radio.encendida is True
    assert router.local_monitor_enabled is False and estado.monitor_local is False and estado.volumen == 0


# --- radio por oyentes: quién escucha, dormir, despertar y elegir emisora ---

def test_oyentes_cuenta_el_monitor_local_solo_con_la_radio_sonando():
    router = RouterFalso()
    radio, _, _, _ = crear(router=router, estado=Estado(monitor_local=True))
    assert router.local_monitor_enabled is True and radio.oyentes() == 0     # dormida: el monitor no cuenta
    radio.encender()
    assert radio.oyentes() == 1


def test_oyentes_suma_los_de_la_red():
    router = RouterFalso()
    radio, _, _, _ = crear(router=router, estado=Estado(monitor_local=False))
    radio.oyentes_red = lambda: 2
    radio.sintonizar("A", oir_aca=False)
    assert radio.oyentes() == 2
    radio.silenciar()
    radio.encender()                      # el monitor se prende: ahora también cuenta el local
    assert radio.oyentes() == 3


def test_sin_bus_oyentes_es_1_si_suena_y_0_si_no():
    radio, _, _, _ = crear()
    assert radio.oyentes() == 0
    radio.encender()
    assert radio.oyentes() == 1


def test_elegir_emisora_con_cero_oyentes_te_vuelve_oyente():
    router = RouterFalso()
    radio, rep, _, estado = crear(router=router, estado=Estado(volumen=0, monitor_local=False))
    radio.siguiente()
    assert router.local_monitor_enabled is True and estado.monitor_local is True and estado.volumen == 50
    assert radio.encendida is True


def test_elegir_emisora_en_la_gracia_te_vuelve_oyente():
    router = RouterFalso()
    radio, rep, _, estado = crear(router=router, estado=Estado(monitor_local=False))
    radio.sintonizar("A", oir_aca=False)      # encendida, pero sin nadie escuchando
    radio.sintonizar("B")
    assert router.local_monitor_enabled is True and estado.monitor_local is True


@pytest.mark.parametrize("pedido", ["siguiente", "anterior", "sintonizar"])
def test_elegir_emisora_con_otro_oyente_no_toca_el_monitor_ni_el_volumen(pedido):
    router = RouterFalso()
    radio, rep, _, estado = crear(router=router, estado=Estado(volumen=0, monitor_local=False))
    radio.oyentes_red = lambda: 1
    radio.sintonizar("A", oir_aca=False)
    if pedido == "sintonizar":
        radio.sintonizar("B")
    else:
        getattr(radio, pedido)()
    assert len(rep.sintonizadas()) == 2 and rep.sintonizadas()[-1] != "A"
    assert router.local_monitor_enabled is False and estado.monitor_local is False and estado.volumen == 0


def test_encender_con_la_radio_dormida_te_vuelve_oyente():
    router = RouterFalso()
    radio, _, _, estado = crear(router=router, estado=Estado(volumen=0, monitor_local=False))
    radio.encender()
    assert router.local_monitor_enabled is True and estado.volumen == 50


def test_dormir_detiene_y_apaga_solo_si_estaba_sonando():
    router = RouterFalso()
    radio, rep, _, _ = crear(router=router)
    radio.dormir()
    assert ("detener",) not in rep.llamadas
    radio.encender()
    radio.dormir()
    assert radio.encendida is False and rep.llamadas.count(("detener",)) == 1
    radio.dormir()
    assert rep.llamadas.count(("detener",)) == 1


def test_despertar_para_red_sintoniza_la_actual_sin_tocar_el_monitor():
    router = RouterFalso()
    radio, rep, _, estado = crear(router=router, estado=Estado(estacion="B", monitor_local=False))
    radio.despertar_para_red()
    assert rep.sintonizadas() == ["B"] and radio.encendida is True
    assert router.local_monitor_enabled is False and estado.monitor_local is False
    radio.despertar_para_red()            # ya suena: no re-sintoniza
    assert rep.sintonizadas() == ["B"]


def test_despertar_para_red_sin_emisoras_no_levanta():
    radio, rep, _, _ = crear(nombres=(), router=RouterFalso())
    radio.despertar_para_red()
    assert radio.encendida is False and rep.sintonizadas() == []


def test_monitor_true_con_la_radio_dormida_la_despierta():
    router = RouterFalso()
    radio, rep, _, _ = crear(router=router, estado=Estado(monitor_local=False))
    radio.monitor(True)
    assert radio.encendida is True and router.local_monitor_enabled is True and rep.sintonizadas() == ["A"]


def test_estado_trae_oyentes_solo_con_bus():
    router = RouterFalso()
    radio, _, _, _ = crear(router=router, estado=Estado(monitor_local=False))
    radio.oyentes_red = lambda: 2
    radio.sintonizar("A", oir_aca=False)
    estado = radio.estado()
    assert estado["oyentes"] == 2 and estado["oyentes_red"] == 2
    sin_bus, _, _, _ = crear()
    assert "oyentes" not in sin_bus.estado() and "oyentes_red" not in sin_bus.estado()


def test_sintonizar_marca_ultima_sintonia():
    radio, _, _, _ = crear(reloj=lambda: 123.0)
    assert radio.ultima_sintonia == 0.0
    radio.sintonizar("A")
    assert radio.ultima_sintonia == 123.0


# --- pase final de la revisión: dormir bajo el lock, despertar sin monitor, encender siempre escucha ---

def test_dormir_con_gracia_vuelve_a_mirar_bajo_el_lock():
    """El vigilante decide con datos que pueden haber cambiado: `dormir(gracia)` revisa de nuevo adentro de la radio."""
    t = [100.0]
    router = RouterFalso()
    radio, rep, _, _ = crear(router=router, estado=Estado(monitor_local=False), reloj=lambda: t[0])
    radio.sintonizar("A", oir_aca=False)                  # ultima_sintonia = 100
    radio.dormir(60.0)
    assert radio.encendida is True                        # eligieron emisora hace 0 s
    t[0] = 170.0
    radio.oyentes_red = lambda: 1                         # se conectó alguien justo antes de dormir
    radio.dormir(60.0)
    assert radio.encendida is True and ("detener",) not in rep.llamadas
    radio.oyentes_red = lambda: 0
    radio.dormir(60.0)
    assert radio.encendida is False and rep.llamadas.count(("detener",)) == 1


def test_despertar_para_red_deja_el_monitor_apagado_tras_un_apagado_por_falla():
    router = RouterFalso()
    radio, _, _, estado = crear(router=router)
    radio.encender()
    radio.apagar()                                        # como cuando una emisora falla: el monitor queda prendido
    assert router.local_monitor_enabled is True
    radio.despertar_para_red()
    assert radio.encendida is True and router.local_monitor_enabled is False and estado.monitor_local is False
    assert radio.oyentes() == 0


def test_encender_con_la_radio_apagada_escucha_aca_aunque_haya_oyentes_de_red():
    router = RouterFalso()
    radio, _, _, estado = crear(router=router, estado=Estado(volumen=0, monitor_local=False))
    radio.oyentes_red = lambda: 1
    radio.encender()
    assert router.local_monitor_enabled is True and estado.monitor_local is True and estado.volumen == 50


def test_monitor_true_con_la_radio_apagada_y_oyentes_de_red_escucha_aca():
    router = RouterFalso()
    radio, _, _, _ = crear(router=router, estado=Estado(monitor_local=False))
    radio.oyentes_red = lambda: 2
    radio.monitor(True)
    assert radio.encendida is True and router.local_monitor_enabled is True


# --- emisoras de otras cadenas ---

def _pedido_de(pista, inicio):
    return Pedido(pista, inicio)


def crear_con_ajenas(tmp_path, nombres=("Rock", "B"), **kw):
    loc = LocutorFalso()
    plan = PlanificadorDePedidos()
    avisos = []
    radio, rep, guardados, estado = crear(
        nombres=nombres, dj=loc, dir_clips=tmp_path / "clips", configuracion_dj=lambda n: ConfigDJ(activo=True),
        reloj=lambda: EPOCA + 10, planificador=plan, avisar=lambda e, t: avisos.append((e, t)), **kw)
    loc.llamadas = rep.llamadas
    radio.avisos = avisos
    return radio, rep, loc, plan, guardados, estado


def test_sintonizar_ajena_suena_compartida_con_ajuste(tmp_path):
    radio, rep, loc, plan, guardados, estado = crear_con_ajenas(tmp_path, fuentes={"Rock": "spotify"})
    radio.sintonizar("B")
    guardados.clear()
    radio.sintonizar_ajena("juan", est("Rock", "spotify"), ajuste_reloj=30.0)
    assert rep.compartidas[-1] == ("Rock", True, 30.0) and radio.encendida
    assert estado.estacion == "B" and estado.agendas == {}           # nada de la ajena queda en el Estado
    assert radio.sintonia() == ("juan", "Rock")


def test_rock_ajeno_no_toca_mi_rock(tmp_path):
    radio, rep, loc, plan, guardados, estado = crear_con_ajenas(tmp_path, fuentes={"Rock": "spotify"})
    radio.sintonizar("Rock")
    assert ("al_sintonizar", "Rock") in loc.llamadas
    loc.llamadas.clear()
    radio.sintonizar_ajena("juan", est("Rock", "spotify"), ajuste_reloj=5.0)
    assert ("al_sintonizar", None) in loc.llamadas and ("al_sintonizar", "Rock") not in loc.llamadas
    ajena = rep.enviadas[-1]
    rep.al_cambiar_agenda(replace(ajena, pedidos=(_pedido_de(PEDIDO, EPOCA + 20),)), _pedido_de(PEDIDO, EPOCA + 20))
    assert estado.agendas == {} and plan.agendas == [] and _estacion(radio, "Rock").pedidos == ()
    assert estado.estacion == "Rock"
    loc.llamadas.clear()
    radio.sintonizar("Rock")                                   # volver a la propia: suena su agenda, y habla el DJ
    assert rep.compartidas[-1] == ("Rock", False, 0.0) and rep.enviadas[-1].pedidos == ()
    assert ("al_sintonizar", "Rock") in loc.llamadas and radio.sintonia() == (None, "Rock")


def test_ajena_con_pedido_vencido_lo_pliega(tmp_path):
    radio, rep, loc, plan, guardados, estado = crear_con_ajenas(tmp_path)
    ahora = EPOCA + 10
    pedido = _pedido_de(PEDIDO, ahora - 165)                  # termina 15 s después de ahora: ya terminó para el dueño
    radio.sintonizar_ajena("juan", replace(est("Rock", "spotify"), pedidos=(pedido,)), ajuste_reloj=30.0)
    enviada = rep.enviadas[-1]
    assert enviada.pedidos == () and enviada.corrimiento == PEDIDO.duracion and estado.agendas == {}
    radio.sintonizar_ajena("juan", replace(est("Rock", "spotify"), pedidos=(pedido,)))     # con la hora propia, no
    assert rep.enviadas[-1].pedidos == (pedido,)


def test_actualizar_ajena_reacomoda_si_suena(tmp_path):
    radio, rep, *_ = crear_con_ajenas(tmp_path)
    radio.sintonizar_ajena("juan", est("Rock", "spotify"), ajuste_reloj=30.0)
    nueva = replace(est("Rock", "spotify"), corrimiento=12.0)
    radio.actualizar_ajena("juan", nueva)
    assert rep.reacomodadas == [nueva]
    pedido_vencido = _pedido_de(PEDIDO, EPOCA + 10 - 165)
    radio.actualizar_ajena("juan", replace(nueva, pedidos=(pedido_vencido,)))
    assert rep.reacomodadas[-1].pedidos == () and rep.reacomodadas[-1].corrimiento == 12.0 + PEDIDO.duracion


def test_actualizar_ajena_con_ajuste_nuevo_lo_toma(tmp_path):
    radio, rep, *_ = crear_con_ajenas(tmp_path)
    radio.sintonizar_ajena("juan", est("Rock", "spotify"), ajuste_reloj=30.0)
    pedido = _pedido_de(PEDIDO, EPOCA + 10 - 100)          # con ajuste 30 no terminó (termina +50); con 80 sí
    radio.actualizar_ajena("juan", replace(est("Rock", "spotify"), pedidos=(pedido,)), ajuste_reloj=80.0)
    assert rep.ajustes_reacomodados == [80.0] and rep.reacomodadas[-1].pedidos == ()
    radio.actualizar_ajena("juan", est("Rock", "spotify"))          # sin ajuste nuevo: conserva el de ahora (80)
    assert rep.ajustes_reacomodados == [80.0, None]
    assert radio._ajena[2] == 80.0


def test_evento_tardio_de_mi_rock_no_toca_la_copia_de_el_rock_de_juan(tmp_path):
    radio, rep, loc, plan, guardados, estado = crear_con_ajenas(tmp_path, fuentes={"Rock": "spotify"})
    radio.sintonizar("Rock")
    propia = _estacion(radio, "Rock")
    radio.sintonizar_ajena("juan", est("Rock", "spotify"), ajuste_reloj=5.0)     # mismo nombre y mismos temas, otro objeto
    pedido = _pedido_de(PEDIDO, EPOCA + 20)
    rep.al_cambiar_agenda(replace(propia, pedidos=(pedido,), corrimiento=9.0), pedido)   # el evento de "mi Rock", tardío
    assert radio._ajena[1].pedidos == () and radio._ajena[1].corrimiento == 0.0
    assert estado.agendas == {} and plan.agendas == []
    ajena = rep.enviadas[-1]                                                  # el de la ajena misma sí se aplica
    rep.al_cambiar_agenda(replace(ajena, pedidos=(pedido,)), pedido)
    assert radio._ajena[1].pedidos == (pedido,)


def test_actualizar_otra_ajena_no_hace_nada(tmp_path):
    radio, rep, *_ = crear_con_ajenas(tmp_path)
    radio.sintonizar_ajena("juan", est("Rock", "spotify"))
    radio.actualizar_ajena("ana", est("Rock", "spotify"))
    radio.actualizar_ajena("juan", est("Pop", "spotify"))
    assert rep.reacomodadas == [] and radio.sintonia() == ("juan", "Rock")


def test_quitar_ajena_apaga_con_aviso(tmp_path):
    radio, rep, loc, plan, guardados, estado = crear_con_ajenas(tmp_path)
    radio.sintonizar_ajena("juan", est("Rock", "spotify"))
    radio.quitar_ajena("ana", "Rock")                          # otra: no pasa nada
    assert radio.encendida
    radio.quitar_ajena("juan", "Rock")
    assert not radio.encendida and rep.llamadas[-1] == ("detener",)
    assert ("Rock", "la emisora ya no está en la cadena de juan") in radio.avisos
    assert radio.sintonia() is None                            # y la olvida: no hay propia a la que volver
    radio.encender()
    assert radio.sintonia() == (None, "Rock") and rep.compartidas[-1] == ("Rock", False, 0.0)


def test_ajena_que_falla_apaga_sin_probar_otra(tmp_path):
    radio, rep, loc, plan, guardados, estado = crear_con_ajenas(tmp_path)
    radio.ultimo_recurso = lambda e, m: pytest.fail("no se reinicia el servicio por una ajena")
    radio.sintonizar_ajena("juan", est("Rock", "spotify"))
    sintonias = len(rep.sintonizadas())
    rep.al_fallar(est("Rock", "spotify"), "Spotify no empezó a sonar en 10 s")
    assert not radio.encendida and len(rep.sintonizadas()) == sintonias
    assert ("Rock", "Spotify no empezó a sonar en 10 s") in radio.avisos


def test_siguiente_en_ajena_llama_a_rotar_ajena(tmp_path):
    radio, rep, *_ = crear_con_ajenas(tmp_path)
    pasos = []
    radio.rotar_ajena = lambda paso, oir_aca: pasos.append((paso, oir_aca))
    radio.sintonizar("B")
    radio.siguiente()                                          # con una propia, rotan las propias
    assert pasos == [] and rep.sintonizadas()[-1] == "Rock"
    radio.sintonizar_ajena("juan", est("Rock", "spotify"))
    sintonias = len(rep.sintonizadas())
    radio.siguiente(oir_aca=False)
    radio.anterior()
    assert pasos == [(1, False), (-1, True)] and len(rep.sintonizadas()) == sintonias


def test_despertar_para_red_y_encender_retoman_la_ajena(tmp_path):
    radio, rep, loc, plan, guardados, estado = crear_con_ajenas(tmp_path)
    radio.sintonizar_ajena("juan", est("Rock", "spotify"), ajuste_reloj=30.0)
    radio.dormir()
    assert not radio.encendida and radio.sintonia() == ("juan", "Rock")
    radio.despertar_para_red()
    assert radio.encendida and rep.compartidas[-1] == ("Rock", True, 30.0)
    radio.apagar()
    radio.encender()
    assert radio.encendida and rep.compartidas[-1] == ("Rock", True, 30.0) and estado.agendas == {}


def test_estado_con_ajena(tmp_path):
    radio, rep, *_ = crear_con_ajenas(tmp_path)
    radio.sintonizar("B")
    assert radio.estado()["usuario"] is None and radio.estado()["estacion"] == "B"
    radio.sintonizar_ajena("juan", est("Rock", "spotify"))
    e = radio.estado()
    assert e["usuario"] == "juan" and e["estacion"] == "Rock" and e["fuente"] == "spotify" and e["encendida"]


def test_propia_publicada_suena_compartida(tmp_path):
    radio, rep, *_ = crear_con_ajenas(tmp_path, fuentes={"Rock": "spotify"})
    radio.publicada = lambda nombre: nombre == "Rock"
    radio.sintonizar("Rock")
    radio.sintonizar("B")
    assert rep.compartidas == [("Rock", True, 0.0), ("B", False, 0.0)]


def test_rescan_no_toca_la_ajena(tmp_path):
    radio, rep, loc, plan, guardados, estado = crear_con_ajenas(tmp_path, nombres=("A", "B"))
    radio.sintonizar_ajena("juan", est("Zeta", "spotify"))      # su nombre no está entre las propias
    sintonias = len(rep.sintonizadas())
    radio.rescan()
    assert radio.encendida and len(rep.sintonizadas()) == sintonias and rep.actualizadas == []
    assert radio.sintonia() == ("juan", "Zeta")


def test_un_tema_en_una_ajena_no_va_al_dj(tmp_path):
    radio, rep, loc, plan, guardados, estado = crear_con_ajenas(tmp_path)
    radio.sintonizar_ajena("juan", est("Rock", "spotify"))
    rep.al_cambiar_pista(est("Rock").pistas[0], est("Rock"))
    assert not any(l[0] == "pista_iniciada" for l in loc.llamadas)
    with pytest.raises(DJInactivo):
        radio.dj_probar()


def test_sintonizar_una_propia_olvida_la_ajena(tmp_path):
    radio, rep, *_ = crear_con_ajenas(tmp_path)
    radio.sintonizar_ajena("juan", est("Rock", "spotify"))
    radio.sintonizar("B")
    assert radio.sintonia() == (None, "B") and radio.estado()["usuario"] is None
    radio.quitar_ajena("juan", "Rock")                          # ya no es la sintonizada: nada que apagar
    assert radio.encendida


def test_sintonia_sin_nada_es_none(tmp_path):
    radio, *_ = crear_con_ajenas(tmp_path)
    assert radio.sintonia() is None


def test_dj_pedir_con_una_ajena_da_DJInactivo(tmp_path):
    radio, rep, *_ = crear_con_ajenas(tmp_path)
    radio.sintonizar_ajena("juan", est("Rock", "spotify"))
    with pytest.raises(DJInactivo, match="propias"):
        radio.dj_pedir()


def test_dj_con_una_ajena_apagada_da_radio_apagada(tmp_path):
    radio, rep, *_ = crear_con_ajenas(tmp_path)
    radio.sintonizar_ajena("juan", est("Rock", "spotify"))
    radio.apagar()
    with pytest.raises(RadioApagada):
        radio.dj_pedir()
    with pytest.raises(RadioApagada):
        radio.dj_probar()


def test_la_ajena_ya_esta_cuando_el_reproductor_arranca(tmp_path):
    radio, rep, *_ = crear_con_ajenas(tmp_path)
    radio.sintonizar("B")
    vistas = []
    rep.durante_sintonizar = lambda: vistas.append(radio.sintonia())          # el primer evento de la emisora nueva
    radio.sintonizar_ajena("juan", est("Rock", "spotify"))
    assert vistas == [("juan", "Rock")]
    rep.durante_sintonizar = lambda: (_ for _ in ()).throw(RuntimeError("no suena"))
    with pytest.raises(RuntimeError):
        radio.sintonizar("B")
    assert radio.sintonia() == ("juan", "Rock")                                # una sintonía que falla no cambia nada


# --- republicada: lo publicado cambia con la emisora propia sonando ---

def test_republicada_marca_compartida_la_propia_que_sonaba(tmp_path):
    radio, rep, *_ = crear_con_ajenas(tmp_path, fuentes={"Rock": "spotify"})
    radio.sintonizar("Rock")                              # arranque: todavía no se publicó nada
    assert rep.compartidas[-1] == ("Rock", False, 0.0)
    radio.publicada = lambda nombre: nombre == "Rock"
    radio.republicada()
    assert rep.marcadas == ["Rock"] and len(rep.sintonizadas()) == 1      # sin volver a sintonizar


def test_republicada_con_la_emisora_sacada_de_la_cadena_vuelve_a_lo_de_hoy(tmp_path):
    radio, rep, *_ = crear_con_ajenas(tmp_path, fuentes={"Rock": "spotify"})
    radio.publicada = lambda nombre: nombre == "Rock"
    radio.sintonizar("Rock")
    radio.publicada = lambda nombre: False
    radio.republicada()
    assert rep.marcadas == [None]


def test_republicada_no_hace_nada_con_una_ajena_apagada_o_de_carpeta(tmp_path):
    radio, rep, *_ = crear_con_ajenas(tmp_path, fuentes={"Rock": "spotify"})
    radio.publicada = lambda nombre: True
    radio.republicada()                                    # apagada
    radio.sintonizar("B")
    radio.republicada()                                    # de carpeta
    radio.sintonizar_ajena("juan", est("Rock", "spotify"))
    radio.republicada()                                    # ajena
    assert rep.marcadas == []


def test_falla_se_pasa_a_otra_deja_un_aviso_en_el_estado():
    avisos = []
    radio, rep, _, _ = crear(avisar=lambda e, t: avisos.append((e, t)))
    radio.encender()
    rep.al_fallar(est("A"), "no suena")
    aviso = radio.estado()["aviso"]
    assert (aviso["emisora"], aviso["texto"]) == ("A", "no suena · se pasó a B")
    assert ("A", aviso["texto"]) in avisos


def test_falla_que_reinicia_el_servicio_deja_un_aviso_en_el_estado():
    avisos = []
    radio, rep, _, _ = crear(nombres=("A",), avisar=lambda e, t: avisos.append((e, t)))
    radio.ultimo_recurso = lambda e, m: True
    radio.encender()
    rep.al_fallar(est("A"), "no suena")
    aviso = radio.estado()["aviso"]
    assert (aviso["emisora"], aviso["texto"]) == ("A", "no suena · reiniciando el servicio")
    assert ("A", aviso["texto"]) in avisos


def test_falla_sin_mas_opciones_deja_un_aviso_en_el_estado():
    avisos = []
    radio, rep, _, _ = crear(nombres=("A",), avisar=lambda e, t: avisos.append((e, t)))
    radio.encender()
    rep.al_fallar(est("A"), "no suena")
    aviso = radio.estado()["aviso"]
    assert (aviso["emisora"], aviso["texto"]) == ("A", "no suena")
    assert ("A", "no suena") in avisos


def test_quitar_una_ajena_que_sonaba_deja_un_aviso_en_el_estado():
    avisos = []
    radio, rep, _, _ = crear(avisar=lambda e, t: avisos.append((e, t)))
    radio.sintonizar_ajena("juan", est("Rock", "spotify"))
    radio.quitar_ajena("juan", "Rock")
    aviso = radio.estado()["aviso"]
    assert (aviso["emisora"], aviso["texto"]) == ("Rock", "la emisora ya no está en la cadena de juan")
    assert ("Rock", aviso["texto"]) in avisos


def test_falla_deja_aviso_aunque_no_haya_notificacion_de_escritorio():
    radio, rep, _, _ = crear(nombres=("A",))
    radio.encender()
    rep.al_fallar(est("A"), "no suena")
    assert radio.estado()["aviso"]["texto"] == "no suena"


def test_el_aviso_de_tema_nuevo_no_deja_aviso():
    radio, rep, _, _ = crear()
    radio.sintonizar("A")
    rep.al_cambiar_pista(est("A").pistas[0], est("A"))
    assert radio.estado()["aviso"] is None


def test_aviso_vence_a_los_120_s():
    t = [1000.0]
    radio, rep, _, _ = crear(nombres=("A",), reloj=lambda: t[0])
    radio.encender()
    rep.al_fallar(est("A"), "no suena")
    t[0] = 1119.0
    assert radio.estado()["aviso"]["hace"] == 119
    t[0] = 1120.0
    assert radio.estado()["aviso"] is None


def test_dos_fallas_seguidas_dan_ids_distintos_y_consultar_no_cambia_el_id():
    radio, rep, _, _ = crear(nombres=("A",), reloj=lambda: 1000.0)
    radio.encender()
    rep.al_fallar(est("A"), "uno")
    primero = radio.estado()["aviso"]["id"]
    assert radio.estado()["aviso"]["id"] == primero
    radio.encender()
    rep.al_fallar(est("A"), "dos")
    assert radio.estado()["aviso"]["id"] != primero


def test_el_id_del_aviso_no_vuelve_a_empezar_tras_un_reinicio(monkeypatch):
    """El último recurso reinicia el servicio: la web ignora un aviso con id que ya vio, así que el contador
    arranca de la hora y no de 1."""
    monkeypatch.setattr(time, "time", lambda: 5_000_000.0)
    viejo, rep, _, _ = crear(nombres=("A",))
    viejo.encender()
    rep.al_fallar(est("A"), "uno")
    id_viejo = viejo.estado()["aviso"]["id"]
    monkeypatch.setattr(time, "time", lambda: 5_000_030.0)       # el servicio vuelve 30 s después
    nuevo, rep2, _, _ = crear(nombres=("A",))
    nuevo.encender()
    rep2.al_fallar(est("A"), "dos")
    assert nuevo.estado()["aviso"]["id"] > id_viejo


def test_dejar_un_aviso_dispara_el_aviso_de_cambio():
    radio, rep, _, _ = crear(nombres=("A",))
    vistos = []
    radio.escuchar_cambios(lambda: vistos.append(radio.estado()["aviso"]))
    radio.encender()
    rep.al_fallar(est("A"), "no suena")
    assert vistos[-1] is not None and vistos[-1]["texto"] == "no suena"


def test_rescan_avisa_el_cambio_fuera_del_lock():
    radio, _, _, _ = crear()
    avisos = []

    def avisar():
        # desde otro hilo: si el rescan todavía tuviera el lock de la radio, esto no terminaría
        hilo = threading.Thread(target=radio.estado)
        hilo.start()
        hilo.join(2)
        avisos.append(not hilo.is_alive())

    radio.escuchar_cambios(avisar)
    radio.rescan()
    assert avisos == [True]


def _con_ajena_pieza(radio, nombre="Ajena"):
    pistas = (Pista(Path("/c/a.opus"), 100.0, "a", fuente="pieza", id_pieza="a" * 32),)
    radio.sintonizar_ajena("juan", Estacion(nombre, pistas, fuente="pieza", orden_fijo=True))


def test_estado_de_la_radio_dice_fuera_del_aire():
    radio, _, _, _ = crear()
    radio.poner_fuera_del_aire(True)                    # apagada o con una propia: no vale
    assert radio.estado()["fuera_del_aire"] is False
    radio.sintonizar("A")
    radio.poner_fuera_del_aire(True)
    assert radio.estado()["fuera_del_aire"] is False    # emisora propia
    avisos = []
    radio.escuchar_cambios(lambda: avisos.append(1))
    _con_ajena_pieza(radio)
    assert radio.estado()["fuera_del_aire"] is False
    n = len(avisos)
    radio.poner_fuera_del_aire(True)
    assert radio.estado()["fuera_del_aire"] is True and len(avisos) == n + 1
    radio.poner_fuera_del_aire(True)                    # sin cambio no avisa
    assert len(avisos) == n + 1
    radio.poner_fuera_del_aire(False)
    assert radio.estado()["fuera_del_aire"] is False
    radio.poner_fuera_del_aire(True)
    radio.sintonizar("B")                               # al cambiar de emisora se apaga
    assert radio.estado()["fuera_del_aire"] is False
    _con_ajena_pieza(radio)
    radio.poner_fuera_del_aire(True)
    radio.apagar()
    assert radio.estado()["fuera_del_aire"] is False


def test_re_sintonizar_la_misma_ajena_conserva_el_fuera_del_aire():
    radio, _, _, _ = crear()
    _con_ajena_pieza(radio)
    radio.poner_fuera_del_aire(True)
    _con_ajena_pieza(radio)             # la misma emisora otra vez: la bajada de piezas no vuelve a avisar lo suyo
    assert radio.estado()["fuera_del_aire"] is True
    _con_ajena_pieza(radio, "Otra")     # otra emisora ajena: empieza de cero
    assert radio.estado()["fuera_del_aire"] is False


def test_el_fuera_del_aire_le_llega_al_reproductor_y_se_repite_al_re_sintonizar_la_misma():
    radio, rep, _, _ = crear()
    pasados = []
    rep.fuera_del_aire = pasados.append
    _con_ajena_pieza(radio)
    radio.poner_fuera_del_aire(True)
    assert pasados == [True]
    _con_ajena_pieza(radio)             # la misma: el reproductor lo olvidó al sintonizar, la radio se lo repite
    assert pasados == [True, True]
    radio.poner_fuera_del_aire(False)
    assert pasados == [True, True, False]
    _con_ajena_pieza(radio, "Otra")
    assert pasados == [True, True, False]


def test_ajena_sonando_solo_con_la_radio_prendida():
    radio, _, _, _ = crear()
    assert radio.ajena_sonando() is None
    _con_ajena_pieza(radio)
    assert radio.ajena_sonando()[0] == "juan" and radio.ajena_sonando()[1].nombre == "Ajena"
    radio.apagar()
    assert radio.ajena_sonando() is None
    radio.sintonizar("A")
    assert radio.ajena_sonando() is None


def test_los_cortes_de_piezas_en_frio_le_llegan_al_reproductor():
    radio, rep, _, _ = crear()
    rep.corte_listo = lambda pista, fifo, inicio: rep.llamadas.append(("corte_listo", pista, fifo, inicio))
    rep.corte_fallido = lambda pista, fifo: rep.llamadas.append(("corte_fallido", pista, fifo))
    radio.corte_listo("pista", "/fifo", 31.5)
    radio.corte_fallido("pista", "/fifo")
    assert rep.llamadas[-2:] == [("corte_listo", "pista", "/fifo", 31.5), ("corte_fallido", "pista", "/fifo")]


def test_pieza_lista_le_avisa_al_reproductor():
    radio, rep, _, _ = crear()
    rep.pieza_lista = lambda: rep.llamadas.append(("pieza_lista",))
    radio.pieza_lista()
    assert rep.llamadas[-1] == ("pieza_lista",)


# --- sin Spotify Premium ---

def crear_sin_premium(nombres=("A", "B", "C"), fuentes=None, puede=None, **kw):
    """`puede`: lista de un elemento (un bool) para cambiar la capacidad en medio del test."""
    puede = puede if puede is not None else [False]
    avisos = []
    radio, rep, guardados, estado = crear(nombres=nombres, fuentes=fuentes, puede_spotify=lambda: puede[0],
                                          avisar=lambda e, t: avisos.append((e, t)), **kw)
    radio.avisos = avisos
    return radio, rep, estado, puede


def test_estado_dice_si_puede_spotify():
    radio, *_ = crear()
    assert radio.estado()["spotify"] is True                     # sin saber: disponible
    radio, *_ = crear_sin_premium()
    assert radio.estado()["spotify"] is False


def test_sintonizar_una_de_spotify_sin_premium_no_toca_nada():
    from cassette_fm.reproductores import SOLO_PREMIUM, SpotifyNoConfigurado
    radio, rep, estado, _ = crear_sin_premium(fuentes={"B": "spotify"})
    radio.sintonizar("A")
    antes = len(rep.llamadas)
    with pytest.raises(SpotifyNoConfigurado, match=SOLO_PREMIUM):
        radio.sintonizar("B")
    assert len(rep.llamadas) == antes and estado.estacion == "A" and radio.sintonia() == (None, "A")


def test_sintonizar_ajena_de_spotify_sin_premium_falla():
    from cassette_fm.reproductores import SpotifyNoConfigurado
    radio, rep, estado, _ = crear_sin_premium()
    with pytest.raises(SpotifyNoConfigurado):
        radio.sintonizar_ajena("juan", est("Rock", "spotify"))
    assert rep.sintonizadas() == [] and not radio.encendida and radio.sintonia() is None
    radio.sintonizar_ajena("juan", est("Pop", "pieza"))          # una de carpetas anda igual
    assert radio.sintonia() == ("juan", "Pop")


def test_siguiente_y_anterior_saltean_las_de_spotify_sin_premium():
    radio, rep, estado, _ = crear_sin_premium(fuentes={"B": "spotify"})
    radio.sintonizar("A")
    radio.siguiente()
    assert rep.sintonizadas()[-1] == "C"
    radio.anterior()
    assert rep.sintonizadas()[-1] == "A"


def test_siguiente_sin_ninguna_disponible_da_solo_premium():
    from cassette_fm.reproductores import SOLO_PREMIUM, SpotifyNoConfigurado
    radio, rep, *_ = crear_sin_premium(nombres=("A", "B"), fuentes={"A": "spotify", "B": "spotify"})
    with pytest.raises(SpotifyNoConfigurado, match=SOLO_PREMIUM):
        radio.siguiente()
    assert rep.sintonizadas() == []


def test_con_premium_siguiente_no_saltea_nada():
    radio, rep, estado, puede = crear_sin_premium(fuentes={"B": "spotify"}, puede=[True])
    radio.sintonizar("A")
    radio.siguiente()
    assert rep.sintonizadas()[-1] == "B"


def test_encender_con_la_guardada_de_spotify_sin_premium_toma_la_primera_disponible():
    radio, rep, estado, _ = crear_sin_premium(fuentes={"A": "spotify", "B": "spotify"}, estado=Estado(estacion="A"))
    radio.encender()
    assert rep.sintonizadas() == ["C"] and radio.encendida


def test_encender_sin_ninguna_disponible_da_solo_premium():
    from cassette_fm.reproductores import SpotifyNoConfigurado
    radio, rep, *_ = crear_sin_premium(nombres=("A",), fuentes={"A": "spotify"})
    with pytest.raises(SpotifyNoConfigurado):
        radio.encender()
    assert not radio.encendida


def test_encender_retomando_una_ajena_de_spotify_sin_premium_falla():
    from cassette_fm.reproductores import SpotifyNoConfigurado
    puede = [True]
    radio, rep, estado, _ = crear_sin_premium(puede=puede)
    radio.sintonizar_ajena("juan", est("Rock", "spotify"))
    radio.dormir()
    puede[0] = False
    with pytest.raises(SpotifyNoConfigurado):
        radio.encender()
    assert not radio.encendida


def test_despertar_para_red_sin_premium_no_levanta_ni_enciende():
    radio, rep, *_ = crear_sin_premium(nombres=("A",), fuentes={"A": "spotify"})
    radio.despertar_para_red()
    assert not radio.encendida and rep.sintonizadas() == []


def test_despertar_para_red_con_una_ajena_de_spotify_sin_premium_no_levanta():
    puede = [True]
    radio, rep, estado, _ = crear_sin_premium(puede=puede)
    radio.sintonizar_ajena("juan", est("Rock", "spotify"))
    radio.dormir()
    puede[0] = False
    antes = len(rep.sintonizadas())
    radio.despertar_para_red()                    # no tiene que escapar la excepción (el stream la loguearía con traza)
    assert not radio.encendida and len(rep.sintonizadas()) == antes


def test_perder_premium_con_una_de_spotify_sonando_apaga_con_aviso():
    from cassette_fm.reproductores import SOLO_PREMIUM
    puede = [True]
    radio, rep, estado, _ = crear_sin_premium(fuentes={"A": "spotify"}, puede=puede)
    cambios = []
    radio.al_cambiar = lambda: cambios.append(1)
    radio.sintonizar("A")
    puede[0] = False
    cambios.clear()
    radio.spotify_cambio(False)
    assert not radio.encendida and rep.llamadas[-1] == ("detener",)
    aviso = radio.estado()["aviso"]
    assert (aviso["emisora"], aviso["texto"]) == ("A", SOLO_PREMIUM)
    assert ("A", SOLO_PREMIUM) in radio.avisos and cambios


def test_perder_premium_con_una_ajena_de_spotify_sonando_apaga_con_aviso():
    from cassette_fm.reproductores import SOLO_PREMIUM
    puede = [True]
    radio, rep, estado, _ = crear_sin_premium(puede=puede)
    radio.sintonizar_ajena("juan", est("Rock", "spotify"))
    puede[0] = False
    radio.spotify_cambio(False)
    assert not radio.encendida and ("Rock", SOLO_PREMIUM) in radio.avisos
    assert radio.sintonia() == ("juan", "Rock")


def test_perder_premium_con_una_de_carpetas_sonando_solo_avisa_el_cambio():
    puede = [True]
    radio, rep, estado, _ = crear_sin_premium(fuentes={"B": "spotify"}, puede=puede)
    cambios = []
    radio.al_cambiar = lambda: cambios.append(1)
    radio.sintonizar("A")
    cambios.clear()
    puede[0] = False
    radio.spotify_cambio(False)
    assert radio.encendida and radio.estado()["aviso"] is None and cambios and radio.avisos == []


def test_recuperar_premium_avisa_el_cambio_sin_tocar_la_radio():
    puede = [False]
    radio, rep, estado, _ = crear_sin_premium(puede=puede)
    cambios = []
    radio.al_cambiar = lambda: cambios.append(1)
    puede[0] = True
    radio.spotify_cambio(True)
    assert cambios and not radio.encendida
    assert radio.estado()["spotify"] is True


def test_la_alterna_tras_una_falla_no_es_una_de_spotify_sin_premium():
    radio, rep, estado, _ = crear_sin_premium(nombres=("A", "B", "C"), fuentes={"B": "spotify"})
    radio.sintonizar("A")
    rep.al_fallar(est("A"), "no suena")
    assert rep.sintonizadas()[-1] == "C"


def test_estado_dice_si_la_pc_puede_dar_audio_por_webrtc():
    radio, _, _, _ = crear()
    assert radio.estado()["webrtc"] is False
    radio.webrtc = lambda: True
    assert radio.estado()["webrtc"] is True


# --- saltar el tema que suena (etcf) ---

def _con_varios_temas(nombre, fuente="carpeta"):
    return Estacion(nombre, tuple(Pista(Path(f"/m/{nombre}{i}.mp3"), 100.0 + 10 * i, f"{nombre} {i}", fuente=fuente)
                                  for i in range(4)), fuente=fuente)


def crear_para_saltar(tmp_path, fuente="carpeta", reloj=lambda: EPOCA + 1000, publicada=False, **kw):
    loc = LocutorFalso()
    plan = PlanificadorDePedidos()
    rep = ReproductorFalso()
    estado = Estado()
    estaciones = [_con_varios_temas("Rock", fuente), _con_varios_temas("B")]
    radio = Radio(rep, estaciones, estado, guardar=lambda e: None, escanear=lambda: estaciones, dj=loc,
                  dir_clips=tmp_path / "clips", configuracion_dj=lambda n: ConfigDJ(activo=True), reloj=reloj,
                  planificador=plan, **kw)
    radio.publicada = lambda nombre: publicada
    loc.llamadas = rep.llamadas
    return radio, rep, loc, plan, estado


def _suena(radio, nombre, instante):
    return next(secuencia(_estacion(radio, nombre), instante))


def test_saltar_apagada_es_un_error(tmp_path):
    radio, *_ = crear_para_saltar(tmp_path)
    with pytest.raises(RadioApagada):
        radio.saltar()


def test_saltar_una_propia_avanza_la_agenda_y_re_sintoniza(tmp_path):
    radio, rep, loc, plan, estado = crear_para_saltar(tmp_path)
    radio.sintonizar("Rock")
    ahora = EPOCA + 1000
    siguiente = list(islice((p for p, _ in secuencia(_estacion(radio, "Rock"), ahora)), 2))[1]
    cambios = []
    radio.al_cambiar = lambda: cambios.append(1)
    rep.llamadas.clear()
    radio.saltar()
    pista, desde = _suena(radio, "Rock", ahora)
    assert pista == siguiente and desde == pytest.approx(0.0, abs=0.01)
    assert estado.agendas["Rock"]["corrimiento"] < 0                      # se guarda para que sobreviva a un reinicio
    assert rep.sintonizadas() == ["Rock"] and rep.enviadas[-1] == _estacion(radio, "Rock")
    assert rep.compartidas[-1] == ("Rock", False, 0.0)
    assert ("volumen", 50) not in rep.llamadas and ("detener",) not in rep.llamadas   # ni monitor ni volumen
    assert cambios and radio.encendida and radio.estado()["estacion"] == "Rock"
    assert plan.agendas[-1][0] == "Rock" and plan.agendas[-1][1] is None            # el DJ descarta lo reservado


def test_saltar_una_propia_compartida_se_re_sintoniza_como_compartida(tmp_path):
    radio, rep, loc, plan, estado = crear_para_saltar(tmp_path, fuente="spotify", publicada=True)
    radio.sintonizar("Rock")
    radio.saltar()
    assert rep.compartidas[-1] == ("Rock", True, 0.0)
    assert rep.enviadas[-1].corrimiento < 0 and rep.enviadas[-1] == _estacion(radio, "Rock")


def test_saltar_una_propia_de_spotify_no_compartida_se_re_sintoniza_sola(tmp_path):
    radio, rep, loc, plan, estado = crear_para_saltar(tmp_path, fuente="spotify")
    radio.sintonizar("Rock")
    radio.saltar()
    assert rep.compartidas[-1] == ("Rock", False, 0.0) and rep.enviadas[-1].corrimiento < 0


def test_saltar_corta_al_dj_si_esta_hablando(tmp_path):
    radio, rep, loc, plan, estado = crear_para_saltar(tmp_path)
    radio.sintonizar("Rock")
    radio.saltar()
    assert ("descartar_estacion", "Rock") not in loc.llamadas         # en silencio: lo reservado lo descarta el planificador
    loc.hablando = True
    radio.saltar()
    assert ("descartar_estacion", "Rock") in loc.llamadas


def test_saltar_con_un_pedido_sonando_lo_pliega(tmp_path):
    ahora = EPOCA + 1000
    radio, rep, loc, plan, estado = crear_para_saltar(tmp_path, fuente="spotify")
    radio.sintonizar("Rock")
    iba_a_sonar = next(secuencia(_estacion(radio, "Rock"), ahora))[0]
    rep.al_cambiar_agenda(replace(_estacion(radio, "Rock"), pedidos=(Pedido(PEDIDO, ahora - 30),)),
                          Pedido(PEDIDO, ahora - 30))
    assert next(secuencia(_estacion(radio, "Rock"), ahora))[0] == PEDIDO
    radio.saltar()
    nueva = _estacion(radio, "Rock")
    assert nueva.pedidos == () and nueva.corrimiento == pytest.approx(30.0)
    assert next(secuencia(nueva, ahora))[0] == iba_a_sonar
    assert rep.enviadas[-1] == nueva


def test_saltar_una_ajena_solo_cambia_la_copia_local(tmp_path):
    ahora = EPOCA + 1000
    radio, rep, loc, plan, estado = crear_para_saltar(tmp_path, fuente="spotify")
    radio.sintonizar("B")
    guardados = dict(estado.agendas)
    ajena = _con_varios_temas("Rock", "spotify")
    radio.sintonizar_ajena("juan", ajena, ajuste_reloj=30.0)
    siguiente = list(islice((p for p, _ in secuencia(ajena, ahora + 30)), 2))[1]
    avisos = len(plan.agendas)
    rep.llamadas.clear()
    radio.saltar()
    usuario, nueva, ajuste = radio.ajena_sonando()
    assert usuario == "juan" and ajuste == 30.0
    pista, desde = next(secuencia(nueva, ahora + 30))
    assert pista == siguiente and desde == pytest.approx(0.0, abs=0.01)
    assert rep.compartidas[-1] == ("Rock", True, 30.0) and rep.enviadas[-1] == nueva
    assert estado.agendas == guardados and estado.estacion == "B"          # nada se guarda ni sale de esta PC
    assert len(plan.agendas) == avisos and ("descartar_estacion", "Rock") not in loc.llamadas   # sin DJ en las ajenas


def test_saltar_una_ajena_sigue_siendo_la_ajena_recordada(tmp_path):
    radio, rep, loc, plan, estado = crear_para_saltar(tmp_path, fuente="spotify")
    radio.sintonizar_ajena("juan", _con_varios_temas("Rock", "spotify"), ajuste_reloj=0.0)
    radio.saltar()
    assert radio.sintonia() == ("juan", "Rock")


def test_saltar_con_la_sintonia_fallida_no_cambia_la_agenda(tmp_path):
    radio, rep, loc, plan, estado = crear_para_saltar(tmp_path)
    radio.sintonizar("Rock")
    antes, agendas = _estacion(radio, "Rock"), dict(estado.agendas)
    def explota(*a, **k):
        raise RuntimeError("mpv murió")
    rep.sintonizar = explota
    with pytest.raises(RuntimeError):
        radio.saltar()
    assert _estacion(radio, "Rock") == antes and estado.agendas == agendas


# --- emisoras compartidas: pedidos y saltos van al sitio (CASSETTE-FM-svb2) ---

def _tema_de(pista):
    return {"uri": pista.uri, "duracion": pista.duracion, "titulo": pista.titulo, "artista": pista.artista,
            "cancion": pista.cancion, "album": pista.album, "isrc": pista.isrc}


def _agenda_del_sitio(pedidos=(), corrimiento=0.0):
    """Lo que manda el sitio: `pedidos` = [(id, inicio, de)], todos del tema PEDIDO."""
    return {"version": "v", "corrimiento": corrimiento, "pedidos": [
        {"id": i, "inicio": inicio, "tema": _tema_de(PEDIDO), "de": de} for i, inicio, de in pedidos]}


def compartida(tmp_path, publicada=True, ajena=None, **kw):
    """Una radio con `Rock` de Spotify (propia publicada o, con `ajena`, la de juan) y las operaciones que sale a anotar."""
    radio, rep, loc, plan, guardados, estado = crear_con_ajenas(tmp_path, fuentes={"Rock": "spotify"}, **kw)
    radio.operaciones = []
    radio.operar_agenda = radio.operaciones.append
    radio.publicada = lambda nombre: publicada and nombre == "Rock"
    if ajena is None:
        radio.sintonizar("Rock")
    else:
        radio.sintonizar_ajena("juan", ajena)
    return radio, rep, plan, estado


def test_encolar_en_propia_compartida_manda_operacion(tmp_path):
    radio, rep, *_ = compartida(tmp_path)
    rep.al_encolado(PEDIDO, _estacion(radio, "Rock"), EPOCA + 50.0)
    assert radio.operaciones == [{"op": "pedido_encolado", "usuario": None, "emisora": "Rock",
                                  "tema": _tema_de(PEDIDO), "inicio": EPOCA + 50.0}]


def test_encolar_en_propia_no_publicada_queda_local(tmp_path):
    radio, rep, *_ = compartida(tmp_path, publicada=False)
    rep.al_encolado(PEDIDO, _estacion(radio, "Rock"), EPOCA + 50.0)
    assert radio.operaciones == []


def test_encolar_en_ajena_con_peticiones_manda_operacion(tmp_path):
    radio, rep, *_ = compartida(tmp_path, ajena=est("Rock", "spotify"))
    rep.al_encolado(PEDIDO, est("Rock", "spotify"), EPOCA + 50.0)
    assert radio.operaciones == [{"op": "pedido_encolado", "usuario": "juan", "emisora": "Rock",
                                  "tema": _tema_de(PEDIDO), "inicio": EPOCA + 50.0}]


def test_encolar_en_ajena_sin_peticiones_queda_local(tmp_path):
    radio, rep, *_ = compartida(tmp_path, ajena=replace(est("Rock", "spotify"), peticiones=False))
    rep.al_encolado(PEDIDO, est("Rock", "spotify"), EPOCA + 50.0)
    assert radio.operaciones == []


def test_encolar_en_una_de_carpeta_o_sin_sitio_queda_local(tmp_path):
    radio, rep, *_ = compartida(tmp_path, ajena=est("Rock", "carpeta"))
    rep.al_encolado(PEDIDO, est("Rock"), EPOCA + 50.0)
    sin_sitio, rep2, *_ = compartida(tmp_path)
    sin_sitio.operar_agenda = None
    rep2.al_encolado(PEDIDO, est("Rock"), EPOCA + 50.0)
    assert radio.operaciones == []


def test_desencolar_manda_pedido_sacado_con_el_id_del_pedido_propio(tmp_path):
    radio, rep, *_ = compartida(tmp_path)
    radio.usuario = lambda: "ana"
    radio.actualizar_propia("Rock", _agenda_del_sitio([("de-otro", EPOCA + 100, "pepe"), ("mio", EPOCA + 200, "ana")]))
    rep.al_desencolado(PEDIDO.uri)
    assert radio.operaciones == [{"op": "pedido_sacado", "usuario": None, "emisora": "Rock", "id": "mio"}]


def test_desencolar_sin_pedido_con_id_o_ya_empezado_no_manda_nada(tmp_path):
    radio, rep, *_ = compartida(tmp_path)
    radio.usuario = lambda: "ana"
    rep.al_desencolado(PEDIDO.uri)                                                  # el sitio no lo agendó
    radio.actualizar_propia("Rock", _agenda_del_sitio([("mio", EPOCA + 5, "ana")]))  # ya empezó (ahora es EPOCA + 10)
    rep.al_desencolado(PEDIDO.uri)
    assert radio.operaciones == []


def test_el_pedido_que_empieza_con_id_manda_pedido_empezo(tmp_path):
    radio, rep, *_ = compartida(tmp_path)
    base = _estacion(radio, "Rock")
    rep.al_cambiar_agenda(replace(base, pedidos=(Pedido(PEDIDO, EPOCA + 9.0, "mio", "ana"),)),
                          Pedido(PEDIDO, EPOCA + 9.0, "mio", "ana"))
    assert radio.operaciones == [{"op": "pedido_empezo", "usuario": None, "emisora": "Rock", "id": "mio",
                                  "inicio": EPOCA + 9.0}]


def test_el_pedido_que_empieza_sin_id_queda_solo_local(tmp_path):
    radio, rep, *_ = compartida(tmp_path)
    base = _estacion(radio, "Rock")
    rep.al_cambiar_agenda(replace(base, pedidos=(Pedido(PEDIDO, EPOCA + 9.0),)), Pedido(PEDIDO, EPOCA + 9.0))
    assert radio.operaciones == [] and _estacion(radio, "Rock").pedidos == (Pedido(PEDIDO, EPOCA + 9.0),)


def test_el_pedido_que_empieza_en_una_ajena_con_id_manda_pedido_empezo(tmp_path):
    ajena = est("Rock", "spotify")
    radio, rep, *_ = compartida(tmp_path, ajena=ajena)
    radio.usuario = lambda: "ana"
    pedido = Pedido(PEDIDO, EPOCA + 9.0, "mio", "ana")
    rep.al_cambiar_agenda(replace(ajena, pedidos=(pedido,)), pedido)
    assert radio.operaciones == [{"op": "pedido_empezo", "usuario": "juan", "emisora": "Rock", "id": "mio",
                                  "inicio": EPOCA + 9.0}]


def test_saltar_una_propia_compartida_manda_saltar(tmp_path):
    radio, rep, loc, plan, estado = crear_para_saltar(tmp_path, fuente="spotify", publicada=True)
    radio.operaciones = []
    radio.operar_agenda = radio.operaciones.append
    radio.sintonizar("Rock")
    radio.saltar()
    suena = _suena(radio, "Rock", EPOCA + 1000)[0]
    assert radio.operaciones == [{"op": "saltar", "usuario": None, "emisora": "Rock", "en": EPOCA + 1000,
                                  "destino": suena.clave}]                       # el tema que sigue: el sitio lo busca


def test_saltar_una_propia_no_compartida_o_una_ajena_no_manda_nada(tmp_path):
    radio, rep, loc, plan, estado = crear_para_saltar(tmp_path, fuente="spotify", publicada=False)
    radio.operaciones = []
    radio.operar_agenda = radio.operaciones.append
    radio.sintonizar("Rock")
    radio.saltar()
    radio.sintonizar_ajena("juan", _con_varios_temas("Rock", "spotify"))
    radio.saltar()
    assert radio.operaciones == []


def test_el_salteo_por_falla_de_soloist_de_una_propia_compartida_manda_saltar_con_el_tema_que_suena(tmp_path):
    radio, rep, *_ = compartida(tmp_path)
    rep.al_salto(_estacion(radio, "Rock"), EPOCA + 9.5, PEDIDO.uri)
    assert radio.operaciones == [{"op": "saltar", "usuario": None, "emisora": "Rock", "en": EPOCA + 9.5,
                                  "destino": PEDIDO.uri}]
    sin_tema = compartida(tmp_path)
    sin_tema[1].al_salto(_estacion(sin_tema[0], "Rock"), EPOCA + 9.5)
    assert sin_tema[0].operaciones == [{"op": "saltar", "usuario": None, "emisora": "Rock", "en": EPOCA + 9.5}]


def test_el_salteo_por_falla_en_una_ajena_o_sin_publicar_no_manda_nada(tmp_path):
    radio, rep, *_ = compartida(tmp_path, ajena=est("Rock", "spotify"))
    rep.al_salto(est("Rock", "spotify"), EPOCA + 9.5)
    sin, rep2, *_ = compartida(tmp_path, publicada=False)
    rep2.al_salto(_estacion(sin, "Rock"), EPOCA + 9.5)
    assert radio.operaciones == [] and sin.operaciones == []


# los rechazos del sitio

OP_ENCOLAR = {"op": "pedido_encolado", "usuario": "juan", "emisora": "Rock", "tema": _tema_de(PEDIDO), "inicio": EPOCA + 50}


@pytest.mark.parametrize("error,motivo", [
    ("tope", 'ya tenés un pedido sonando o en espera en "Rock"'),
    ("largo", "los pedidos del público duran hasta 10 minutos"),
    ("cerrada", "la emisora no acepta peticiones del público")])
def test_rechazo_tope_largo_o_cerrada_deja_aviso_y_queda_local(tmp_path, error, motivo):
    ajena = est("Rock", "spotify")
    radio, rep, *_ = compartida(tmp_path, ajena=ajena)
    radio.operacion_rechazada(OP_ENCOLAR, error)
    aviso = radio.estado()["aviso"]
    assert aviso["emisora"] == "Rock" and aviso["texto"] == f'Tu pedido en "Rock" suena solo para vos: {motivo}'
    # el pedido sigue sonando acá: empieza, y una agenda nueva del sitio (sin él) no lo borra
    local = Pedido(PEDIDO, EPOCA + 9.0)
    rep.al_cambiar_agenda(replace(ajena, pedidos=(local,)), local)
    radio.actualizar_ajena("juan", ajena)
    assert radio.ajena_sonando()[1].pedidos == (local,)


@pytest.mark.parametrize("error", ["invalida", "no_existe", "no_sintonizado", "lleno", "muchas", "sin_agenda"])
def test_el_resto_de_los_rechazos_es_generico_sin_aviso_pero_el_pedido_queda_local(tmp_path, error):
    ajena = est("Rock", "spotify")
    radio, rep, *_ = compartida(tmp_path, ajena=ajena)
    radio.operacion_rechazada(OP_ENCOLAR, error)
    assert radio.estado()["aviso"] is None
    local = Pedido(PEDIDO, EPOCA + 9.0)
    rep.al_cambiar_agenda(replace(ajena, pedidos=(local,)), local)
    radio.actualizar_ajena("juan", ajena)
    assert radio.ajena_sonando()[1].pedidos == (local,)


def test_rechazo_de_otra_cosa_que_un_encolado_no_marca_nada(tmp_path):
    radio, rep, *_ = compartida(tmp_path, ajena=est("Rock", "spotify"))
    radio.operacion_rechazada({"op": "pedido_sacado", "usuario": "juan", "emisora": "Rock", "id": "x"}, "tope")
    radio.operacion_rechazada({**OP_ENCOLAR, "emisora": "Otra"}, "lleno")
    assert radio.estado()["aviso"] is None


def test_un_pedido_local_sin_rechazo_se_reemplaza_por_lo_que_dice_el_sitio(tmp_path):
    """El del encolado que el sitio aceptó (pero todavía no se había visto en la agenda) no se duplica con el del sitio."""
    ajena = est("Rock", "spotify")
    radio, rep, *_ = compartida(tmp_path, ajena=ajena)
    local = Pedido(PEDIDO, EPOCA + 9.0)
    rep.al_cambiar_agenda(replace(ajena, pedidos=(local,)), local)
    del_sitio = replace(ajena, pedidos=(Pedido(PEDIDO, EPOCA + 9.5, "mio", "ana"),))
    radio.actualizar_ajena("juan", del_sitio)
    assert [p.id for p in radio.ajena_sonando()[1].pedidos] == ["mio"]


def test_una_ajena_sin_peticiones_conserva_sus_pedidos_locales_ante_la_agenda_del_sitio(tmp_path):
    ajena = replace(est("Rock", "spotify"), peticiones=False)
    radio, rep, *_ = compartida(tmp_path, ajena=ajena)
    local = Pedido(PEDIDO, EPOCA + 9.0)
    rep.al_cambiar_agenda(replace(ajena, pedidos=(local,)), local)
    radio.actualizar_ajena("juan", ajena)
    assert radio.ajena_sonando()[1].pedidos == (local,)


# la agenda del sitio de una propia (`agenda_propia`)

def test_actualizar_propia_toma_corrimiento_y_pedidos_los_guarda_y_reacomoda(tmp_path):
    radio, rep, plan, estado = compartida(tmp_path)
    radio.actualizar_propia("Rock", _agenda_del_sitio([("a", EPOCA + 100, "ana")], corrimiento=30.0))
    rock = _estacion(radio, "Rock")
    assert rock.corrimiento == 30.0 and [(p.id, p.de, p.inicio) for p in rock.pedidos] == [("a", "ana", EPOCA + 100)]
    assert estado.agendas["Rock"]["pedidos"][0]["id"] == "a" and estado.agendas["Rock"]["pedidos"][0]["de"] == "ana"
    assert rep.reacomodadas[-1] == rock and plan.agendas[-1] == ("Rock", None)


def test_agenda_propia_misma_lista_no_resintoniza(tmp_path):
    """Foco 3: el pedido que acaba de empezar acá (con su inicio real) y la agenda del sitio que todavía lo trae con el
    estimado: la agenda local no se corre ni se vuelve a pedir el play, y el eco de lo mismo no cambia nada."""
    radio, rep, plan, estado = compartida(tmp_path)
    base = _estacion(radio, "Rock")
    real = Pedido(PEDIDO, EPOCA + 5.0, "mio", "ana")
    rep.al_cambiar_agenda(replace(base, pedidos=(real,)), real)
    sintonias = len(rep.sintonizadas())
    radio.actualizar_propia("Rock", _agenda_del_sitio([("mio", EPOCA - 1.0, "ana")]))      # la estimación del sitio
    assert _estacion(radio, "Rock").pedidos[0].inicio == EPOCA + 5.0 and rep.reacomodadas == []
    reacomodadas = len(rep.reacomodadas)
    radio.actualizar_propia("Rock", _agenda_del_sitio([("mio", EPOCA - 1.0, "ana")]))      # el mismo mensaje otra vez
    assert len(rep.reacomodadas) == reacomodadas and len(rep.sintonizadas()) == sintonias


def test_actualizar_propia_de_una_emisora_que_no_suena_solo_la_guarda(tmp_path):
    radio, rep, plan, estado = compartida(tmp_path)
    radio.sintonizar("B")
    rep.reacomodadas.clear()
    radio.actualizar_propia("Rock", _agenda_del_sitio([("a", EPOCA + 100, "ana")]))
    assert _estacion(radio, "Rock").pedidos[0].id == "a" and rep.reacomodadas == []


def test_actualizar_propia_con_una_emisora_que_no_existe_no_cambia_nada(tmp_path):
    radio, rep, plan, estado = compartida(tmp_path)
    radio.actualizar_propia("Nada", _agenda_del_sitio([("a", EPOCA + 100, "ana")]))
    assert [e.nombre for e in radio.estaciones()] == ["Rock", "B"] and rep.reacomodadas == []
    assert all(e.pedidos == () for e in radio.estaciones())


def test_actualizar_propia_con_una_agenda_rota_no_la_toma(tmp_path):
    radio, rep, plan, estado = compartida(tmp_path)
    radio.actualizar_propia("Rock", {"corrimiento": "x", "pedidos": []})
    assert _estacion(radio, "Rock").corrimiento == 0.0 and rep.reacomodadas == []


def test_el_pedido_guarda_id_y_de_en_el_estado_y_los_lee_al_arrancar():
    ahora = EPOCA + 5000
    agenda = agenda_de(replace(est("B"), pedidos=(Pedido(PEDIDO, ahora - 10, "abc", "ana"), Pedido(PEDIDO, ahora - 5))))
    assert agenda["pedidos"][0]["id"] == "abc" and agenda["pedidos"][0]["de"] == "ana"
    assert "id" not in agenda["pedidos"][1] and "de" not in agenda["pedidos"][1]       # lo que no hay, no se escribe
    radio, _, _, _ = crear(estado=Estado(agendas={"B": agenda}), reloj=lambda: ahora)
    assert [(p.id, p.de) for p in _estacion(radio, "B").pedidos] == [("abc", "ana"), (None, None)]


# --- los arreglos de la revisión de los pedidos del público ---

def test_pedido_local_del_dueno_sin_id_sigue_sonando_ante_una_agenda_del_sitio_que_no_lo_tiene(tmp_path):
    """Hecho sin conexión (o rechazado por el sitio): el pedido suena, llega la agenda sin él y no se re-sintoniza."""
    radio, rep, plan, estado = compartida(tmp_path)
    base = _estacion(radio, "Rock")
    local = Pedido(PEDIDO, EPOCA + 5.0)
    rep.al_cambiar_agenda(replace(base, pedidos=(local,)), local)
    sintonias = len(rep.sintonizadas())
    radio.actualizar_propia("Rock", _agenda_del_sitio([], corrimiento=0.0))
    assert _estacion(radio, "Rock").pedidos == (local,)
    assert len(rep.sintonizadas()) == sintonias and all(e.pedidos == (local,) for e in rep.reacomodadas)
    radio.actualizar_propia("Rock", _agenda_del_sitio([("de-otro", EPOCA + 400, "pepe")], corrimiento=0.0))
    assert [(p.id, p.pista.clave) for p in _estacion(radio, "Rock").pedidos] == [(None, PEDIDO.clave),
                                                                               ("de-otro", PEDIDO.clave)]
    assert len(rep.sintonizadas()) == sintonias


def test_pedido_local_sin_id_que_ya_termino_no_se_conserva(tmp_path):
    radio, rep, plan, estado = compartida(tmp_path)
    base = _estacion(radio, "Rock")
    viejo = Pedido(PEDIDO, EPOCA - 500.0)                    # terminó hace rato (180 s)
    rep.al_cambiar_agenda(replace(base, pedidos=(viejo,)), viejo)
    radio.actualizar_propia("Rock", _agenda_del_sitio([], corrimiento=0.0))
    assert _estacion(radio, "Rock").pedidos == ()


def test_el_pedido_local_que_el_sitio_ya_agendo_no_se_duplica(tmp_path):
    radio, rep, *_ = compartida(tmp_path)
    base = _estacion(radio, "Rock")
    local = Pedido(PEDIDO, EPOCA + 5.0)
    rep.al_cambiar_agenda(replace(base, pedidos=(local,)), local)
    radio.actualizar_propia("Rock", _agenda_del_sitio([("mio", EPOCA + 6.0, "ana")]))
    assert [(p.id, p.inicio) for p in _estacion(radio, "Rock").pedidos] == [("mio", EPOCA + 5.0)]


def test_rechazo_de_un_pedido_del_dueno_deja_aviso_y_el_pedido_sigue_local(tmp_path):
    radio, rep, *_ = compartida(tmp_path)
    op = {**OP_ENCOLAR, "usuario": None}
    radio.operacion_rechazada(op, "invalida")
    aviso = radio.estado()["aviso"]
    assert aviso["emisora"] == "Rock" and aviso["texto"] == 'Tu pedido en "Rock" no llegó al sitio: suena solo en esta PC'
    local = Pedido(PEDIDO, EPOCA + 5.0)
    rep.al_cambiar_agenda(replace(_estacion(radio, "Rock"), pedidos=(local,)), local)
    radio.actualizar_propia("Rock", _agenda_del_sitio([]))
    assert _estacion(radio, "Rock").pedidos == (local,)


def test_rechazo_de_otra_operacion_del_dueno_no_deja_aviso(tmp_path):
    radio, *_ = compartida(tmp_path)
    radio.operacion_rechazada({"op": "saltar", "usuario": None, "emisora": "Rock", "en": EPOCA}, "invalida")
    assert radio.estado()["aviso"] is None


# relojes: la agenda del sitio está en su reloj

def test_las_operaciones_de_una_propia_salen_en_el_reloj_del_sitio(tmp_path):
    radio, rep, *_ = compartida(tmp_path)
    radio.desfase_sitio = lambda: 40.0
    rep.al_encolado(PEDIDO, _estacion(radio, "Rock"), EPOCA + 50.0)
    base = _estacion(radio, "Rock")
    rep.al_cambiar_agenda(replace(base, pedidos=(Pedido(PEDIDO, EPOCA + 9.0, "mio", "ana"),)),
                          Pedido(PEDIDO, EPOCA + 9.0, "mio", "ana"))
    rep.al_salto(base, EPOCA + 9.5)
    assert [(o["op"], o.get("inicio"), o.get("en")) for o in radio.operaciones] == [
        ("pedido_encolado", EPOCA + 90.0, None), ("pedido_empezo", EPOCA + 49.0, None), ("saltar", None, EPOCA + 49.5)]
    assert _estacion(radio, "Rock").pedidos[0].inicio == EPOCA + 9.0           # la copia local sigue en el reloj de la PC


def test_saltar_una_propia_compartida_manda_el_en_en_el_reloj_del_sitio(tmp_path):
    radio, rep, loc, plan, estado = crear_para_saltar(tmp_path, fuente="spotify", publicada=True)
    radio.operaciones = []
    radio.operar_agenda = radio.operaciones.append
    radio.desfase_sitio = lambda: 40.0
    radio.sintonizar("Rock")
    radio.saltar()
    assert [(o["op"], o["en"]) for o in radio.operaciones] == [("saltar", EPOCA + 1040)]


def test_las_operaciones_de_una_ajena_no_se_convierten_porque_ya_suenan_en_el_reloj_del_sitio(tmp_path):
    radio, rep, *_ = compartida(tmp_path, ajena=est("Rock", "spotify"))
    radio.desfase_sitio = lambda: 40.0
    rep.al_encolado(PEDIDO, est("Rock", "spotify"), EPOCA + 50.0)
    assert radio.operaciones[0]["inicio"] == EPOCA + 50.0


def test_la_agenda_del_sitio_se_pasa_al_reloj_de_la_pc(tmp_path):
    radio, rep, plan, estado = compartida(tmp_path)
    radio.desfase_sitio = lambda: 40.0
    radio.actualizar_propia("Rock", _agenda_del_sitio([("a", EPOCA + 140, "ana")], corrimiento=70.0))
    rock = _estacion(radio, "Rock")
    assert rock.corrimiento == 30.0 and rock.pedidos[0].inicio == EPOCA + 100.0


def test_la_agenda_del_sitio_con_el_desfase_ya_aplicado_no_cambia_nada_el_eco(tmp_path):
    radio, rep, plan, estado = compartida(tmp_path)
    radio.desfase_sitio = lambda: 40.0
    agenda = _agenda_del_sitio([("a", EPOCA + 140, "ana")], corrimiento=70.0)
    radio.actualizar_propia("Rock", agenda)
    reacomodadas = len(rep.reacomodadas)
    radio.actualizar_propia("Rock", agenda)
    assert len(rep.reacomodadas) == reacomodadas


# cortar un pedido desde la app

def test_cortar_un_pedido_propio_en_una_ajena_manda_saltar_con_el_tema_que_suena_ahora(tmp_path):
    radio, rep, *_ = compartida(tmp_path, ajena=est("Rock", "spotify"))
    radio.usuario = lambda: "ana"
    rep.al_corte_de_pedido(est("Rock", "spotify"), Pedido(PEDIDO, EPOCA + 1.0, "mio", "ana"), EPOCA + 40.0, "/m/Rock.mp3")
    assert radio.operaciones == [{"op": "saltar", "usuario": "juan", "emisora": "Rock", "en": EPOCA + 40.0,
                                  "destino": "/m/Rock.mp3"}]


def test_cortar_el_pedido_de_otro_o_uno_sin_id_en_una_ajena_no_manda_nada(tmp_path):
    radio, rep, *_ = compartida(tmp_path, ajena=est("Rock", "spotify"))
    radio.usuario = lambda: "ana"
    rep.al_corte_de_pedido(est("Rock", "spotify"), Pedido(PEDIDO, EPOCA + 1.0, "suyo", "pepe"), EPOCA + 40.0)
    rep.al_corte_de_pedido(est("Rock", "spotify"), Pedido(PEDIDO, EPOCA + 1.0, None, "ana"), EPOCA + 40.0)
    rep.al_corte_de_pedido(est("Otra", "spotify"), Pedido(PEDIDO, EPOCA + 1.0, "mio", "ana"), EPOCA + 40.0)
    assert radio.operaciones == []


def test_cortar_un_pedido_en_una_propia_compartida_manda_saltar_y_uno_local_no(tmp_path):
    radio, rep, *_ = compartida(tmp_path)
    radio.usuario = lambda: "ana"
    base = _estacion(radio, "Rock")
    rep.al_corte_de_pedido(base, Pedido(PEDIDO, EPOCA + 1.0, "de-otro", "pepe"), EPOCA + 40.0)
    rep.al_corte_de_pedido(base, Pedido(PEDIDO, EPOCA + 1.0), EPOCA + 41.0)
    assert radio.operaciones == [{"op": "saltar", "usuario": None, "emisora": "Rock", "en": EPOCA + 40.0}]


def test_cortar_un_pedido_sin_publicar_o_sin_peticiones_no_manda_nada(tmp_path):
    sin, rep, *_ = compartida(tmp_path, publicada=False)
    rep.al_corte_de_pedido(_estacion(sin, "Rock"), Pedido(PEDIDO, EPOCA + 1.0, "mio", "ana"), EPOCA + 40.0)
    cerrada = replace(est("Rock", "spotify"), peticiones=False)
    radio, rep2, *_ = compartida(tmp_path, ajena=cerrada)
    radio.usuario = lambda: "ana"
    rep2.al_corte_de_pedido(cerrada, Pedido(PEDIDO, EPOCA + 1.0, "mio", "ana"), EPOCA + 40.0)
    assert sin.operaciones == [] and radio.operaciones == []


# sacar de la cola un pedido que el sitio todavía no agendó

def test_pedido_sacado_sin_id_se_manda_cuando_llega_la_agenda_con_su_id(tmp_path):
    radio, rep, *_ = compartida(tmp_path)
    radio.usuario = lambda: "ana"
    rep.al_desencolado(PEDIDO.uri)                                            # el sitio todavía no lo agendó
    assert radio.operaciones == []
    radio.actualizar_propia("Rock", _agenda_del_sitio([("ajeno", EPOCA + 100, "pepe")]))
    assert radio.operaciones == []                                            # otro pedido del mismo tema no es el suyo
    radio.actualizar_propia("Rock", _agenda_del_sitio([("ajeno", EPOCA + 100, "pepe"), ("mio", EPOCA + 200, "ana")]))
    assert radio.operaciones == [{"op": "pedido_sacado", "usuario": None, "emisora": "Rock", "id": "mio"}]
    radio.actualizar_propia("Rock", _agenda_del_sitio([("mio", EPOCA + 200, "ana")], corrimiento=5.0))
    assert len(radio.operaciones) == 1                                        # una sola vez


def test_pedido_sacado_sin_id_en_una_ajena_tambien_espera_a_la_agenda(tmp_path):
    ajena = est("Rock", "spotify")
    radio, rep, *_ = compartida(tmp_path, ajena=ajena)
    radio.usuario = lambda: "ana"
    rep.al_desencolado(PEDIDO.uri)
    radio.actualizar_ajena("juan", replace(ajena, pedidos=(Pedido(PEDIDO, EPOCA + 200, "mio", "ana"),)))
    assert radio.operaciones == [{"op": "pedido_sacado", "usuario": "juan", "emisora": "Rock", "id": "mio"}]


def test_el_pedido_sacado_que_nadie_agendo_se_olvida_con_el_tiempo(tmp_path):
    radio, rep, *_ = compartida(tmp_path)
    radio.usuario = lambda: "ana"
    rep.al_desencolado(PEDIDO.uri)
    radio._reloj = lambda: EPOCA + 10 + 61                                     # pasó más de un minuto
    radio.actualizar_propia("Rock", _agenda_del_sitio([("mio", EPOCA + 300, "ana")]))
    assert radio.operaciones == []


# el inicio real de un pedido que empezó antes de que el sitio le diera un id

def test_pedido_empezo_tardio_si_el_inicio_real_difiere_en_mas_de_un_segundo(tmp_path):
    radio, rep, *_ = compartida(tmp_path)
    base = _estacion(radio, "Rock")
    local = Pedido(PEDIDO, EPOCA + 5.0)
    rep.al_cambiar_agenda(replace(base, pedidos=(local,)), local)            # empezó sin id: no sale nada
    assert radio.operaciones == []
    radio.actualizar_propia("Rock", _agenda_del_sitio([("mio", EPOCA - 1.0, "ana")]))
    assert radio.operaciones == [{"op": "pedido_empezo", "usuario": None, "emisora": "Rock", "id": "mio",
                                  "inicio": EPOCA + 5.0}]
    assert _estacion(radio, "Rock").pedidos[0].id == "mio"


def test_pedido_empezo_tardio_no_sale_si_la_diferencia_es_chica(tmp_path):
    radio, rep, *_ = compartida(tmp_path)
    local = Pedido(PEDIDO, EPOCA + 5.0)
    rep.al_cambiar_agenda(replace(_estacion(radio, "Rock"), pedidos=(local,)), local)
    radio.actualizar_propia("Rock", _agenda_del_sitio([("mio", EPOCA + 5.6, "ana")]))
    assert radio.operaciones == []


def test_pedido_empezo_tardio_en_una_ajena(tmp_path):
    ajena = est("Rock", "spotify")
    radio, rep, *_ = compartida(tmp_path, ajena=ajena)
    radio.usuario = lambda: "ana"
    local = Pedido(PEDIDO, EPOCA + 5.0)
    rep.al_cambiar_agenda(replace(ajena, pedidos=(local,)), local)
    radio.actualizar_ajena("juan", replace(ajena, pedidos=(Pedido(PEDIDO, EPOCA - 1.0, "mio", "ana"),)))
    assert radio.operaciones == [{"op": "pedido_empezo", "usuario": "juan", "emisora": "Rock", "id": "mio",
                                  "inicio": EPOCA + 5.0}]


def test_pedido_empezo_no_sale_si_el_inicio_real_difiere_en_menos_de_2_s_del_agendado(tmp_path):
    radio, rep, *_ = compartida(tmp_path)
    radio.actualizar_propia("Rock", _agenda_del_sitio([("mio", EPOCA + 9.0, "ana")]))
    rep.al_cambiar_agenda(replace(_estacion(radio, "Rock"), pedidos=(Pedido(PEDIDO, EPOCA + 10.5, "mio", "ana"),)),
                          Pedido(PEDIDO, EPOCA + 10.5, "mio", "ana"))
    assert radio.operaciones == []
    radio.actualizar_propia("Rock", _agenda_del_sitio([("mio", EPOCA + 9.0, "ana")]))
    rep.al_cambiar_agenda(replace(_estacion(radio, "Rock"), pedidos=(Pedido(PEDIDO, EPOCA + 11.0, "mio", "ana"),)),
                          Pedido(PEDIDO, EPOCA + 11.0, "mio", "ana"))
    assert [o["op"] for o in radio.operaciones] == ["pedido_empezo"]


def test_en_una_ajena_pedido_empezo_solo_del_pedido_propio(tmp_path):
    ajena = est("Rock", "spotify")
    radio, rep, *_ = compartida(tmp_path, ajena=ajena)
    radio.usuario = lambda: "ana"
    ajeno = Pedido(PEDIDO, EPOCA + 9.0, "de-pepe", "pepe")
    rep.al_cambiar_agenda(replace(ajena, pedidos=(ajeno,)), ajeno)
    assert radio.operaciones == []
    # y lo tardío: dos oyentes encolaron el mismo tema, cada uno corrige solo el suyo
    radio2, rep2, *_ = compartida(tmp_path, ajena=ajena)
    radio2.usuario = lambda: "ana"
    mio = Pedido(PEDIDO, EPOCA + 5.0)
    rep2.al_cambiar_agenda(replace(ajena, pedidos=(mio,)), mio)
    radio2.actualizar_ajena("juan", replace(ajena, pedidos=(Pedido(PEDIDO, EPOCA - 5.0, "de-pepe", "pepe"),)))
    assert radio2.operaciones == []


# emisoras de carpetas publicadas

def test_saltar_una_propia_de_carpetas_publicada_manda_saltar(tmp_path):
    radio, rep, loc, plan, estado = crear_para_saltar(tmp_path, fuente="carpeta", publicada=True)
    radio.operaciones = []
    radio.operar_agenda = radio.operaciones.append
    radio.sintonizar("Rock")
    radio.saltar()
    assert radio.operaciones == [{"op": "saltar", "usuario": None, "emisora": "Rock", "en": EPOCA + 1000}]


def test_saltar_una_propia_de_carpetas_sin_publicar_o_una_ajena_de_carpetas_no_manda_nada(tmp_path):
    radio, rep, loc, plan, estado = crear_para_saltar(tmp_path, fuente="carpeta", publicada=False)
    radio.operaciones = []
    radio.operar_agenda = radio.operaciones.append
    radio.sintonizar("Rock")
    radio.saltar()
    radio.sintonizar_ajena("juan", _con_varios_temas("Rock", "pieza"))
    radio.saltar()
    assert radio.operaciones == []


def test_actualizar_propia_toma_la_agenda_de_una_emisora_de_carpetas(tmp_path):
    radio, rep, plan, estado = compartida(tmp_path)
    radio.sintonizar("B")                                                      # B es de carpetas
    rep.reacomodadas.clear()
    radio.actualizar_propia("B", {"version": "v", "corrimiento": 30.0, "pedidos": []})
    assert _estacion(radio, "B").corrimiento == 30.0 and estado.agendas["B"]["corrimiento"] == 30.0
    assert rep.reacomodadas[-1].nombre == "B"


# la agenda del sitio que llega antes que la emisora

def test_agenda_del_sitio_de_una_emisora_que_la_radio_todavia_no_tiene_se_aplica_en_el_rescan():
    nuevas = [est("A")]
    radio, rep, _, estado = crear(nombres=("A",), escanear=lambda: nuevas, reloj=lambda: EPOCA + 10)
    radio.actualizar_propia("Rock", _agenda_del_sitio([("a", EPOCA + 100, "ana")], corrimiento=30.0))
    assert [e.nombre for e in radio.estaciones()] == ["A"]
    nuevas[:] = [est("A"), est("Rock", "spotify")]
    radio.rescan()
    rock = _estacion(radio, "Rock")
    assert rock.corrimiento == 30.0 and [p.id for p in rock.pedidos] == ["a"]
    radio.rescan()                                                             # y no se aplica de nuevo
    assert radio._agendas_pendientes == {}


def test_la_ultima_agenda_pendiente_pisa_a_la_anterior():
    nuevas = [est("A")]
    radio, rep, _, estado = crear(nombres=("A",), escanear=lambda: nuevas, reloj=lambda: EPOCA + 10)
    radio.actualizar_propia("Rock", _agenda_del_sitio([], corrimiento=30.0))
    radio.actualizar_propia("Rock", _agenda_del_sitio([], corrimiento=50.0))
    nuevas[:] = [est("A"), est("Rock", "spotify")]
    radio.rescan()
    assert _estacion(radio, "Rock").corrimiento == 50.0


# --- el DJ compartido (voces de una sola fábrica para todos los oyentes de una emisora publicada) ---

class DJCompartidoFalso:
    def __init__(self):
        self.llamadas = []
        self.agendas = []
        self.distinta = None
        self.pedidos = []

    def al_sintonizar(self, usuario, estacion, dj_publicado, propia):
        self.llamadas.append(("al_sintonizar", usuario, estacion.nombre, dj_publicado, propia))
        self.estacion = estacion

    def al_apagar(self):
        self.llamadas.append(("al_apagar",))

    def al_cambiar_agenda(self, estacion, usuario=None):
        self.agendas.append((estacion, usuario))

    def al_rescan(self, estaciones):
        self.llamadas.append(("al_rescan", [e.nombre for e in estaciones]))

    def agenda_local_distinta(self, valor, local=None):
        self.llamadas.append(("distinta", valor))
        self.distinta = valor
        self.local = local

    def pedir_ahora(self, en_segundos):
        self.pedidos.append(en_segundos)
        return {"id": "extra", "estacion": "Rock", "inicio": 1.0, "en_segundos": en_segundos, "tema": "t"}

    def olvidar_voces(self, clave=None):
        self.llamadas.append(("olvidar_voces", clave))
        return 2

    def estado(self):
        return {"emisora": "Rock", "en_curso": None}

    def tipos(self):
        return [l[0] for l in self.llamadas]


DJ_PUBLICADO = {"voz": "af_heart", "idioma": "es"}


def con_compartido(tmp_path, publicada=True, conectado=True, ajena=None, dj=DJ_PUBLICADO, **kw):
    comp = DJCompartidoFalso()
    radio, rep, loc, plan, guardados, estado = crear_con_ajenas(tmp_path, fuentes={"Rock": "spotify"},
                                                                dj_compartido=comp, **kw)
    radio.publicada = lambda nombre: publicada and nombre == "Rock"
    radio.sitio_conectado = lambda: conectado
    radio.usuario = lambda: "ana"
    radio.dj_publicado = lambda usuario, nombre: dj
    radio.operaciones = []
    radio.operar_agenda = radio.operaciones.append
    plan.sintonizados, plan.apagados = [], []
    plan.estado = lambda: {"estacion": None}
    plan.al_sintonizar = lambda estacion: plan.sintonizados.append(estacion.nombre)
    plan.al_apagar = lambda: plan.apagados.append(True)
    plan.cedidas = []
    plan.ceder = lambda nombre: (plan.cedidas.append(nombre), plan.apagados.append(True))
    if ajena is None:
        radio.sintonizar("Rock")
    else:
        radio.sintonizar_ajena("juan", ajena, ajuste_reloj=3.0)
    return radio, rep, loc, plan, comp


def test_propia_publicada_con_el_sitio_conectado_usa_el_dj_compartido(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path)
    assert comp.llamadas[0] == ("al_sintonizar", "ana", "Rock", DJ_PUBLICADO, True)
    assert plan.sintonizados == [] and plan.apagados == [True]                 # los dos nunca planifican la misma emisora
    assert ("al_sintonizar", "Rock") in loc.llamadas


def test_el_dueno_desconectado_usa_el_planificador_y_vuelve_al_compartido(tmp_path):
    """Con el dueño desconectado del sitio su propia vuelve al `Planificador`; al reconectar, al compartido."""
    estado = {"conectado": False}
    radio, rep, loc, plan, comp = con_compartido(tmp_path, conectado=False)
    assert plan.sintonizados == ["Rock"] and "al_sintonizar" not in comp.tipos()
    radio.sitio_conectado = lambda: True
    radio.reelegir_dj()
    assert comp.tipos().count("al_sintonizar") == 1 and plan.apagados == [True]
    radio._despues = lambda segundos, funcion: None
    radio.sitio_conectado = lambda: False
    radio.reelegir_dj()
    assert comp.tipos()[-1] != "al_apagar"                                      # 20 s de gracia: todavía habla el compartido
    radio._reloj = lambda: EPOCA + 40
    radio.reelegir_dj()
    assert plan.sintonizados == ["Rock", "Rock"] and comp.tipos()[-1] == "al_apagar"
    del estado


def test_al_cortarse_el_control_espera_20_segundos_antes_de_pasar_al_planificador(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path)
    reloj = {"t": EPOCA + 10}
    radio._reloj = lambda: reloj["t"]
    pendientes = []
    radio._despues = lambda segundos, funcion: pendientes.append((segundos, funcion))
    radio.sitio_conectado = lambda: False
    radio.reelegir_dj()                                                      # se corta el control
    assert plan.sintonizados == [] and "al_apagar" not in comp.tipos()
    assert [s for s, _ in pendientes] == [20.0]                              # se vuelve a evaluar al vencer la gracia
    reloj["t"] += 19.0
    radio.reelegir_dj()
    assert plan.sintonizados == [] and "al_apagar" not in comp.tipos()
    reloj["t"] += 1.5
    pendientes[0][1]()                                                       # vence la gracia
    assert plan.sintonizados == ["Rock"] and comp.tipos()[-1] == "al_apagar"


def test_si_el_control_vuelve_antes_de_los_20_segundos_no_cambia_nada(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path)
    reloj = {"t": EPOCA + 10}
    radio._reloj = lambda: reloj["t"]
    pendientes = []
    radio._despues = lambda segundos, funcion: pendientes.append((segundos, funcion))
    antes = list(comp.llamadas)
    radio.sitio_conectado = lambda: False
    radio.reelegir_dj()
    reloj["t"] += 10.0
    radio.sitio_conectado = lambda: True
    radio.reelegir_dj()
    reloj["t"] += 30.0
    pendientes[0][1]()                                                       # el temporizador viejo ya no encuentra nada que cambiar
    assert plan.sintonizados == [] and "al_apagar" not in comp.tipos()
    assert comp.llamadas[:len(antes)] == antes
    radio.sitio_conectado = lambda: False                                    # y un corte nuevo vuelve a tener sus 20 s
    radio.reelegir_dj()
    reloj["t"] += 5.0
    radio.reelegir_dj()
    assert plan.sintonizados == []


def test_reelegir_no_resintoniza_al_locutor(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path, conectado=False)
    antes = [l for l in loc.llamadas if l[0] == "al_sintonizar"]
    radio.sitio_conectado = lambda: True
    radio.reelegir_dj()
    assert [l for l in loc.llamadas if l[0] == "al_sintonizar"] == antes        # no corta la voz que esté sonando


def test_una_propia_no_publicada_o_sin_dj_publicado_usa_el_planificador(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path, publicada=False)
    assert plan.sintonizados == ["Rock"] and "al_sintonizar" not in comp.tipos()
    radio2, _, _, plan2, comp2 = con_compartido(tmp_path, dj=None)
    assert plan2.sintonizados == ["Rock"] and "al_sintonizar" not in comp2.tipos()


def test_una_ajena_con_dj_publicado_habla_con_su_clave_y_a_la_hora_del_sitio(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path, ajena=est("Rock", "spotify"))
    assert comp.llamadas[0] == ("al_sintonizar", "juan", "Rock", DJ_PUBLICADO, False)
    assert ("al_sintonizar", "juan/Rock") in loc.llamadas and plan.apagados
    pista = est("Rock", "spotify").pistas[0]
    rep.al_cambiar_pista(pista, est("Rock", "spotify"))
    iniciada = [l for l in loc.llamadas if l[0] == "pista_iniciada"]
    assert iniciada and iniciada[-1][2] == "juan/Rock"


def test_una_ajena_sin_dj_publicado_sigue_sin_voces(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path, ajena=est("Rock", "spotify"), dj=None)
    assert ("al_sintonizar", None) in loc.llamadas and "al_sintonizar" not in comp.tipos()


def test_la_agenda_cruda_de_una_ajena_llega_al_dj_compartido_antes_de_plegar(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path)
    cruda = replace(est("Rock", "spotify"), corrimiento=77.0, pedidos=(Pedido(PEDIDO, EPOCA - 900.0, "p", "juan"),))
    radio.sintonizar_ajena("juan", cruda, ajuste_reloj=3.0)
    assert comp.agendas[0] == (cruda, "juan")                                       # tal como llegó, sin plegar_vencidos
    nueva = replace(cruda, corrimiento=80.0)
    radio.actualizar_ajena("juan", nueva)
    assert comp.agendas[-1] == (nueva, "juan")


def test_la_agenda_de_una_propia_llega_cruda_y_en_la_hora_del_sitio(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path)
    radio.desfase_sitio = lambda: 5.0
    radio.actualizar_propia("Rock", _agenda_del_sitio([("a", EPOCA + 100, "ana")], corrimiento=30.0))
    cruda, usuario = comp.agendas[-1]
    assert usuario is None and cruda.nombre == "Rock" and cruda.corrimiento == 30.0
    assert [(p.id, p.inicio) for p in cruda.pedidos] == [("a", EPOCA + 100)]           # sin restarle el desfase


def test_sin_agenda_del_sitio_la_propia_se_cuenta_a_la_hora_del_sitio(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path)
    radio.desfase_sitio = lambda: 5.0
    radio.sintonizar("Rock")
    estacion = comp.estacion
    assert estacion.corrimiento == 5.0                                                  # la local, pasada a la hora del sitio


def test_un_pedido_local_sin_id_marca_la_agenda_como_distinta_y_al_terminar_vuelve(tmp_path):
    """Foco 4: un pedido propio que el sitio no aceptó: ni se reserva ni se toca hasta que la copia vuelva a coincidir."""
    tiempo = [EPOCA + 10.0]
    radio, rep, loc, plan, comp = con_compartido(tmp_path, ajena=est("Rock", "spotify"))
    radio._reloj = lambda: tiempo[0]
    solo_mio = Pedido(PEDIDO, EPOCA + 20.0)
    rep.al_cambiar_agenda(replace(radio.ajena_sonando()[1], pedidos=(solo_mio,)), solo_mio)
    assert comp.distinta is True
    tiempo[0] = EPOCA + 20.0 + PEDIDO.duracion + 100
    radio.actualizar_ajena("juan", est("Rock", "spotify"))
    assert comp.distinta is False


def test_la_copia_de_una_ajena_corrida_por_un_pedido_local_que_ya_termino_sigue_siendo_distinta(tmp_path):
    """Se pliega el pedido local en el corrimiento de la copia: ya no hay pedidos sin id en ella, pero tampoco coincide con la
    agenda del sitio. Deja de ser distinta cuando llega una `agenda_ajena` que reemplaza la copia."""
    tiempo = [EPOCA + 10.0]
    radio, rep, loc, plan, comp = con_compartido(tmp_path, ajena=est("Rock", "spotify"))
    radio._reloj = lambda: tiempo[0]
    base = radio.ajena_sonando()[1]
    rep.al_cambiar_agenda(replace(base, corrimiento=base.corrimiento + PEDIDO.duracion, pedidos=()), None)
    assert comp.distinta is True
    radio.actualizar_ajena("juan", est("Rock", "spotify"))
    assert comp.distinta is False
    assert radio.ajena_sonando()[1].corrimiento == 0.0                     # la copia es la del sitio otra vez


def test_la_copia_que_coincide_con_la_del_sitio_no_es_distinta(tmp_path):
    tiempo = [EPOCA + 10.0]
    sitio = replace(est("Rock", "spotify"), corrimiento=20.0, pedidos=(Pedido(PEDIDO, EPOCA + 500.0, "p1", "beto"),))
    radio, rep, loc, plan, comp = con_compartido(tmp_path, ajena=sitio)
    radio._reloj = lambda: tiempo[0]
    base = radio.ajena_sonando()[1]
    # el corrimiento se aparta menos de 1 s y el pedido empezó unos segundos antes de lo estimado: la misma agenda
    rep.al_cambiar_agenda(replace(base, corrimiento=20.9, pedidos=(Pedido(PEDIDO, EPOCA + 497.0, "p1", "beto"),)), None)
    assert comp.distinta is False
    rep.al_cambiar_agenda(replace(base, corrimiento=21.5), None)                      # más de 1 s
    assert comp.distinta is True
    rep.al_cambiar_agenda(replace(base, corrimiento=20.0, pedidos=()), None)          # le falta el pedido del sitio
    assert comp.distinta is True


def test_un_pedido_del_sitio_ya_vencido_se_pliega_igual_en_las_dos_agendas(tmp_path):
    tiempo = [EPOCA + 10.0]
    sitio = replace(est("Rock", "spotify"), pedidos=(Pedido(PEDIDO, EPOCA + 20.0, "p1", "beto"),))
    radio, rep, loc, plan, comp = con_compartido(tmp_path, ajena=sitio)
    radio._reloj = lambda: tiempo[0]
    base = radio.ajena_sonando()[1]
    tiempo[0] = EPOCA + 20.0 + PEDIDO.duracion + 1
    rep.al_cambiar_agenda(replace(base, corrimiento=PEDIDO.duracion, pedidos=()), None)   # la copia ya lo plegó (nominal)
    assert comp.distinta is False


def test_saltar_en_una_ajena_marca_la_agenda_como_distinta_hasta_la_proxima_del_sitio(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path, ajena=est("Rock", "spotify"))
    radio.saltar()
    assert comp.distinta is True
    radio.actualizar_ajena("juan", est("Rock", "spotify"))
    assert comp.distinta is False


def test_los_eventos_de_pedidos_no_van_al_planificador_si_habla_el_compartido(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path)
    rep.al_encolado(PEDIDO, _estacion(radio, "Rock"), EPOCA + 50.0)
    rep.al_desencolado(PEDIDO.clave)
    assert plan.encolados == [] and plan.desencolados == [] and plan.agendas == []
    radio.rescan()
    assert "al_rescan" in comp.tipos()


def test_apagar_avisa_al_dj_compartido(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path)
    radio.apagar()
    assert comp.tipos()[-1] == "al_apagar"
    radio.reelegir_dj()                                                   # apagada: no hace nada
    assert comp.tipos().count("al_sintonizar") == 1


def test_dj_pedir_en_una_compartida_delega_en_el_compartido(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path)
    assert radio.dj_pedir(en_segundos=30.0)["id"] == "extra" and comp.pedidos == [30.0]


def test_dj_pedir_en_una_ajena_compartida_da_el_error_claro(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path, ajena=est("Rock", "spotify"))
    with pytest.raises(DJInactivo, match="En una emisora ajena el DJ habla solo en sus cortes"):
        radio.dj_pedir()
    assert comp.pedidos == []


def test_dj_estado_incluye_el_compartido(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path)
    assert radio.dj_estado()["compartido"] == comp.estado()
    sin = crear_con_planificador(tmp_path)[0]
    assert "compartido" not in sin.dj_estado()


def test_al_pasar_al_compartido_el_planificador_cede_su_emisora_propia(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path)
    assert plan.cedidas == ["Rock"]
    radio2, _, _, plan2, comp2 = con_compartido(tmp_path, ajena=est("Rock", "spotify"))
    assert plan2.cedidas == [] and plan2.apagados                                      # una ajena no era del planificador


def test_el_dj_compartido_deja_sus_avisos_en_la_radio(tmp_path):
    radio, rep, loc, plan, comp = con_compartido(tmp_path)
    comp.avisar("Rock", 'No se pudo pedir el DJ ahora en "Rock"')
    assert radio.estado()["aviso"]["texto"] == 'No se pudo pedir el DJ ahora en "Rock"'


def test_un_catalogo_nuevo_de_la_ajena_le_lleva_el_dj_nuevo_al_compartido(tmp_path):
    """El dueño cambió su config (la frecuencia): el catálogo que llega con el `dj` nuevo lo toma el DJ compartido."""
    publicado = {"dj": DJ_PUBLICADO}
    radio, rep, loc, plan, comp = con_compartido(tmp_path, ajena=est("Rock", "spotify"))
    radio.dj_publicado = lambda usuario, nombre: publicado["dj"]
    nuevo = DJ_PUBLICADO | {"frecuencia": {"modo": "temas", "min": 7, "max": 8}}
    publicado["dj"] = nuevo
    radio.actualizar_ajena("juan", est("Rock", "spotify"))
    assert [l for l in comp.llamadas if l[0] == "al_sintonizar"][-1] == ("al_sintonizar", "juan", "Rock", nuevo, False)
    assert [l for l in loc.llamadas if l[0] == "al_sintonizar"] == [("al_sintonizar", "juan/Rock")]   # sin cortar la voz


def test_si_el_dueno_saca_su_dj_la_ajena_deja_de_tener_voces(tmp_path):
    publicado = {"dj": DJ_PUBLICADO}
    radio, rep, loc, plan, comp = con_compartido(tmp_path, ajena=est("Rock", "spotify"))
    radio.dj_publicado = lambda usuario, nombre: publicado["dj"]
    publicado["dj"] = None
    radio.actualizar_ajena("juan", est("Rock", "spotify"))
    assert comp.tipos()[-1] == "al_apagar"


def test_republicada_le_lleva_el_dj_nuevo_al_compartido_del_dueno(tmp_path):
    publicado = {"dj": DJ_PUBLICADO}
    radio, rep, loc, plan, comp = con_compartido(tmp_path)
    radio.dj_publicado = lambda usuario, nombre: publicado["dj"]
    nuevo = DJ_PUBLICADO | {"frecuencia": {"modo": "temas", "min": 7, "max": 8}}
    publicado["dj"] = nuevo
    radio.republicada()
    assert [l for l in comp.llamadas if l[0] == "al_sintonizar"][-1] == ("al_sintonizar", "ana", "Rock", nuevo, True)


def test_la_agenda_local_distinta_lleva_la_agenda_local_en_hora_del_sitio(tmp_path):
    tiempo = [EPOCA + 10.0]
    radio, rep, loc, plan, comp = con_compartido(tmp_path, ajena=est("Rock", "spotify"))
    radio._reloj = lambda: tiempo[0]
    solo_mio = Pedido(PEDIDO, EPOCA + 20.0)
    rep.al_cambiar_agenda(replace(radio.ajena_sonando()[1], pedidos=(solo_mio,)), solo_mio)
    assert comp.distinta is True and comp.local.pedidos == (solo_mio,) and comp.local.nombre == "Rock"


def test_dj_limpiar_sin_dj_da_DJInactivo():
    radio, _, _, _ = crear()
    with pytest.raises(DJInactivo):
        radio.dj_limpiar()


def test_dj_limpiar_cancela_el_pedido_y_vacia_el_locutor_en_ese_orden(tmp_path):
    radio, rep, loc, plan = crear_con_planificador(tmp_path)
    radio.sintonizar("A")
    radio.dj_probar(en_segundos=20.0)
    radio.dj_probar(en_segundos=150.0)
    plan.cancela = True
    rep.llamadas.clear()
    r = radio.dj_limpiar()
    assert [l for l in rep.llamadas if l[0] in ("planificador.limpiar", "vaciar")] == [
        ("planificador.limpiar", None), ("vaciar", None)]
    assert r == {"estacion": None, "intervenciones": 2, "clips": 2, "conservadas": 0, "pedido_cancelado": True}
    assert loc.registrados == []


def test_dj_limpiar_una_emisora_resuelve_el_nombre_como_sintonizar(tmp_path):
    radio, rep, loc, plan = crear_con_planificador(tmp_path)
    radio.sintonizar("A")
    radio.dj_probar(en_segundos=20.0)
    r = radio.dj_limpiar("regue")                # un prefijo único: «Regueton 2000»
    assert r["estacion"] == "Regueton 2000" and r["intervenciones"] == 0
    assert ("vaciar", "Regueton 2000") in rep.llamadas and ("planificador.limpiar", "Regueton 2000") in rep.llamadas
    assert len(loc.registrados) == 1             # la de A sigue


def test_dj_limpiar_emisora_inexistente_no_toca_nada(tmp_path):
    radio, rep, loc, plan = crear_con_planificador(tmp_path)
    with pytest.raises(EstacionInexistente):
        radio.dj_limpiar("Fantasma")
    assert not [l for l in rep.llamadas if l[0] in ("planificador.limpiar", "vaciar")]


def test_dj_limpiar_cuenta_tambien_los_archivos_de_voces_compartidas_y_las_conservadas(tmp_path):
    comp = DJCompartidoFalso()
    radio, rep, loc, plan, _, _ = crear_con_ajenas(tmp_path, fuentes={"Rock": "spotify"}, dj_compartido=comp)
    loc.conservadas = 1
    r = radio.dj_limpiar("Rock")
    assert ("olvidar_voces", "Rock") in comp.llamadas
    assert r["clips"] == 2 and r["conservadas"] == 1
