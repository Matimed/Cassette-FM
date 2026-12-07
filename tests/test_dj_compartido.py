import logging
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from cassette_fm.agenda import EPOCA
from cassette_fm.ajenas import SinSitio
from cassette_fm.biblioteca import Estacion, Pedido, Pista
from cassette_fm.cliente_dj import ErrorDJ
from cassette_fm.config import ConfigDJ, Frecuencia
from cassette_fm.dj_compartido import AJENA, DJCompartido, _ErrorVoz, clave_de_voz
from cassette_fm.dj_publicado import config_de, publicar_dj
from cassette_fm.plan_de_cortes import plan_de_cortes

W = EPOCA + 500 * 3600.0
DESFASE = 7.0                      # hora del sitio − hora de esta PC
LOCAL = ConfigDJ(frecuencia=Frecuencia("temas", 2, 3), posicion_voz="inicio", margen_minutos=6.0,
                 duracion_maxima_segundos=15.0, retraso_voz_segundos=1.0, minimo_restante_segundos=1.5)
DJ = publicar_dj(LOCAL, (-34.6, -58.4), "America/Argentina/Buenos_Aires")
CFG = config_de(DJ, LOCAL)
URL = "https://r2.ejemplo/voces/1/aaaa.opus?firma=SECRETO"


def pista(n: int) -> Pista:
    return Pista(ruta=None, duracion=150.0 + 7 * n, titulo=f"A{n} - T{n}", fuente="spotify", artista=f"A{n}",
                 cancion=f"T{n}", uri=f"spotify:track:{n:022d}")


def emisora(nombre="Rock", **campos) -> Estacion:
    return Estacion(nombre, tuple(pista(i) for i in range(12)), fuente="spotify", **campos)


class Reloj:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class ClienteFalso:
    def __init__(self):
        self.enviados, self.cancelados = [], []
        self.respuestas = {}
        self.error_enviar = self.error_salud = self.error_estado = None
        self.voces = ["af_heart", "em_santa"]
        self.llamadas_salud = 0

    def salud(self):
        self.llamadas_salud += 1
        if self.error_salud:
            raise self.error_salud
        return {"voces": self.voces}

    def enviar(self, pedido):
        if self.error_enviar:
            raise self.error_enviar
        self.enviados.append(pedido)
        return pedido["id"]

    def estado(self, id):
        if self.error_estado:
            raise self.error_estado
        return self.respuestas.get(id, {"estado": "trabajando"})

    def descargar_audio(self, id, destino):
        Path(destino).parent.mkdir(parents=True, exist_ok=True)
        Path(destino).write_bytes(b"RIFFwav")
        return destino

    def cancelar(self, id):
        self.cancelados.append(id)
        return True

    def listo(self, duracion=6.0, ingredientes=("uno", "dos")):
        self.respuestas[self.enviados[-1]["id"]] = {"estado": "listo", "duracion": duracion,
                                                    "ingredientes": list(ingredientes)}


class PuenteFalso:
    def __init__(self):
        self.desfase_reloj = DESFASE
        self.reservas, self.subidas, self.listas, self.soltados = [], [], [], []
        self.respuestas_reserva = []          # se consumen en orden; si no quedan, ok
        self.respuestas_lista = []
        self.respuesta_subida = {"ok": True, "subida": {"url": URL, "encabezados": {"Content-Length": "1000",
                                                                                     "Content-Type": "audio/ogg"}}}
        self.sin_sitio = False

    def reservar_corte(self, usuario, emisora, corte, inicio_tema, extra=False, timeout=10.0):
        if self.sin_sitio:
            raise SinSitio()
        self.reservas.append((usuario, emisora, corte, inicio_tema, extra))
        if self.respuestas_reserva:
            return self.respuestas_reserva.pop(0)
        return {"ok": True, "recientes": ["viejo"], "vence": inicio_tema - 20}

    def subir_voz(self, usuario, emisora, corte, tamano, timeout=10.0):
        self.subidas.append((usuario, emisora, corte, tamano))
        return self.respuesta_subida

    def voz_lista(self, usuario, emisora, corte, inicio_voz, duracion, usados, timeout=10.0):
        self.listas.append((usuario, emisora, corte, inicio_voz, duracion, usados))
        if self.respuestas_lista:
            r = self.respuestas_lista.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        return {"ok": True, "estado": "ok"}

    def soltar_corte(self, usuario, emisora, corte):
        self.soltados.append((usuario, emisora, corte))


class LocutorFalso:
    def __init__(self):
        self.registradas, self.quitadas = [], []
        self.error = None

    def registrar(self, i):
        if self.error:
            raise self.error
        self.registradas.append(i)

    def quitar(self, estacion, ids):
        self.quitadas.append((estacion, set(ids)))


class Mundo:
    def __init__(self, tmp_path, con_cliente=True, **kw):
        self.reloj = Reloj(W)
        self.cliente = ClienteFalso() if con_cliente else None
        self.puente = PuenteFalso()
        self.locutor = LocutorFalso()
        self.rutas = SimpleNamespace(runtime=tmp_path / "run")
        self.recodificados, self.subidos, self.bajados = [], [], []
        self.error_subir = None
        self.tamano = 1000
        self.dj = DJCompartido(self.cliente, self.locutor, self.puente, lambda clave: LOCAL, self.rutas, self.reloj,
                               recodificar_a=self._recodificar, bajar=self._bajar, subir=self._subir,
                               dormir=lambda s: None, **kw)

    def _recodificar(self, origen, destino, canales, kbps, timeout):
        self.recodificados.append((Path(origen).name, Path(destino).name, canales, kbps))
        Path(destino).write_bytes(b"O" * self.tamano)
        return self.tamano

    def _bajar(self, url, destino, limite):
        self.bajados.append((url, Path(destino), limite))
        Path(destino).parent.mkdir(parents=True, exist_ok=True)
        Path(destino).write_bytes(b"OggS")

    def _subir(self, url, encabezados, datos):
        if self.error_subir:
            raise self.error_subir
        self.subidos.append((url, dict(encabezados), len(datos)))

    @property
    def sitio(self):
        return self.reloj.t + DESFASE

    def sintonizar(self, estacion=None, propia=True, usuario="ana", dj=DJ):
        estacion = estacion or emisora()
        self.estacion = estacion
        self.dj.al_cambiar_agenda(estacion, None if propia else usuario)
        self.dj.al_sintonizar(usuario, estacion, dj, propia)
        return estacion

    def cortes(self, estacion=None, desde=None, hasta=None, cfg=CFG):
        return plan_de_cortes(estacion or self.estacion, cfg, desde or W, hasta or W + 3 * 3600)

    def antes_del_corte(self, corte, segundos=100.0):
        """La hora de esta PC a `segundos` (de la del sitio) antes del corte."""
        self.reloj.t = corte.inicio_tema - segundos - DESFASE


@pytest.fixture
def mundo(tmp_path):
    return Mundo(tmp_path)


def test_clave_de_voz():
    assert clave_de_voz(None, "Rock") == "Rock" and clave_de_voz("juan", "Rock") == "juan/Rock"


def test_reserva_y_publica_un_corte(mundo):
    e = mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    assert mundo.puente.reservas[0] == ("ana", "Rock", corte.id, corte.inicio_tema, False)
    pedido = mundo.cliente.enviados[0]
    assert pedido["voz"] == LOCAL.voz and pedido["recientes"] == ["viejo"]            # los recientes del sitio
    assert pedido["ubicacion"] == {"lat": -34.6, "lon": -58.4}                           # la publicada
    assert pedido["siguiente"]["artista"] == corte.destino.artista and pedido["posicion"] == "inicio"
    assert mundo.locutor.registradas == []                                              # todavía no hay clip
    mundo.cliente.listo(duracion=6.0, ingredientes=("uno", "dos"))
    mundo.dj.paso()
    assert mundo.recodificados == [(f"{corte.id}.wav", f"{corte.id}.opus", 1, 48)]       # Opus mono a 48 kbps
    assert mundo.puente.subidas == [("ana", "Rock", corte.id, 1000)]
    assert mundo.subidos == [(URL, {"Content-Length": "1000", "Content-Type": "audio/ogg"}, 1000)]
    inicio_voz = corte.inicio_tema + LOCAL.retraso_voz_segundos
    assert mundo.puente.listas == [("ana", "Rock", corte.id, inicio_voz, 6.0, ["uno", "dos"])]
    [i] = mundo.locutor.registradas
    assert (i.estacion, i.pista_destino, i.pista_origen, i.posicion) == ("Rock", corte.destino.clave, corte.origen.clave,
                                                                          "inicio")
    assert i.inicio == pytest.approx(inicio_voz - DESFASE) and i.corte == pytest.approx(corte.inicio_tema - DESFASE)
    assert i.duracion == 6.0 and i.audio.exists()
    reservas = len(mundo.puente.reservas)
    mundo.dj.paso()
    assert all(r[2] != corte.id for r in mundo.puente.reservas[reservas:])               # ya tiene su voz
    assert mundo.puente.soltados == []


def test_el_pedido_usa_la_zona_del_dueno_y_la_config_publicada(mundo):
    mundo.sintonizar(dj=DJ | {"voz": "em_santa", "personalidad": "Amable", "zona": "Asia/Tokyo"})
    mundo.cliente.voces = ["em_santa"]
    corte = mundo.cortes(cfg=config_de(DJ | {"voz": "em_santa", "personalidad": "Amable"}, LOCAL))[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    pedido = mundo.cliente.enviados[0]
    assert pedido["voz"] == "em_santa" and pedido["personalidad"] == "Amable"
    assert pedido["momento"].endswith("+09:00")


def test_ocupado_reintenta_al_vencer(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte, 300.0)
    mundo.puente.respuestas_reserva = [{"ok": False, "estado": "ocupado", "hasta": mundo.sitio + 60}]
    mundo.dj.paso()

    def veces():
        return sum(1 for r in mundo.puente.reservas if r[2] == corte.id)

    assert veces() == 1 and mundo.cliente.enviados == []
    mundo.reloj.t += 50
    mundo.dj.paso()
    assert veces() == 1                                                     # todavía ocupado
    mundo.reloj.t += 12
    mundo.dj.paso()
    assert veces() == 2 and len(mundo.cliente.enviados) == 1                # venció: lo toma


def test_ocupado_prueba_el_corte_siguiente(tmp_path):
    local = replace(LOCAL, frecuencia=Frecuencia("temas", 1, 1))              # un corte en cada transición
    m = Mundo(tmp_path)
    m.dj = DJCompartido(m.cliente, m.locutor, m.puente, lambda clave: local, m.rutas, m.reloj,
                        recodificar_a=m._recodificar, bajar=m._bajar, subir=m._subir, dormir=lambda s: None)
    dj = publicar_dj(local, None)
    m.sintonizar(dj=dj)
    a, b, *_ = m.cortes(cfg=config_de(dj, local))
    m.reloj.t = a.inicio_tema - 100 - DESFASE
    m.puente.respuestas_reserva = [{"ok": False, "estado": "ocupado", "hasta": m.sitio + 300}]
    m.dj.paso()
    assert [r[2] for r in m.puente.reservas] == [a.id, b.id]               # el primero ocupado: prueba el siguiente
    assert m.cliente.enviados[0]["siguiente"]["artista"] == b.destino.artista


def _veces(mundo, corte):
    return sum(1 for r in mundo.puente.reservas if r[2] == corte.id)


@pytest.mark.parametrize("estado", ["lista", "tarde", "invalido", "no_existe", "solo_dueno"])
def test_rechazos_definitivos_no_se_vuelven_a_probar(mundo, estado):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte, 340.0)
    mundo.puente.respuestas_reserva = [{"ok": False, "estado": estado}]
    mundo.dj.paso()
    mundo.reloj.t += 100
    mundo.dj.paso()
    assert _veces(mundo, corte) == 1


@pytest.mark.parametrize("estado, espera", [("no_sintonizado", 15), ("cortado", 60)])
def test_rechazos_de_espera_se_vuelven_a_probar_despues(mundo, estado, espera):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte, 340.0)
    mundo.puente.respuestas_reserva = [{"ok": False, "estado": estado}]
    mundo.dj.paso()
    mundo.reloj.t += espera - 1
    mundo.dj.paso()
    assert _veces(mundo, corte) == 1
    mundo.reloj.t += 2
    mundo.dj.paso()
    assert _veces(mundo, corte) == 2


@pytest.mark.parametrize("estado", ["limite", "sin_dj", "sin_voces"])
def test_rechazos_de_espera_larga_no_insisten_enseguida(mundo, estado):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte, 340.0)
    mundo.puente.respuestas_reserva = [{"ok": False, "estado": estado}]
    mundo.dj.paso()
    mundo.reloj.t += 100
    mundo.dj.paso()
    assert _veces(mundo, corte) == 1


def test_sin_conexion_con_el_sitio_no_reserva_y_vuelve_a_probar(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte, 300.0)
    mundo.puente.sin_sitio = True
    mundo.dj.paso()
    mundo.puente.sin_sitio = False
    mundo.reloj.t += 11
    mundo.dj.paso()
    assert [r[2] for r in mundo.puente.reservas][:1] == [corte.id]


def test_sin_la_voz_no_reserva(mundo):
    mundo.sintonizar()
    mundo.cliente.voces = ["otra_voz"]
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    assert mundo.puente.reservas == [] and mundo.cliente.enviados == []


def test_las_voces_de_salud_se_cachean_un_minuto(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte, 300.0)
    mundo.puente.respuestas_reserva = [{"ok": False, "estado": "cortado"}] * 5
    mundo.dj.paso()
    mundo.reloj.t += 30
    mundo.dj.paso()
    assert mundo.cliente.llamadas_salud == 1
    mundo.reloj.t += 61
    mundo.dj.paso()
    assert mundo.cliente.llamadas_salud == 2


def test_un_timeout_de_salud_no_es_no_tener_la_voz(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte, 300.0)
    mundo.cliente.error_salud = ErrorDJ("sin respuesta")
    mundo.dj.paso()
    assert mundo.puente.reservas == []                                      # no se sabe: no reserva...
    mundo.cliente.error_salud = None
    mundo.reloj.t += 11
    mundo.dj.paso()
    assert len(mundo.puente.reservas) == 1                                  # ...pero tampoco descarta el corte


def test_si_ya_se_sabia_la_voz_un_timeout_no_la_pierde(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte, 300.0)
    mundo.puente.respuestas_reserva = [{"ok": False, "estado": "cortado"}]
    mundo.dj.paso()                                                         # salud bien: la voz está
    mundo.cliente.error_salud = ErrorDJ("sin respuesta")
    mundo.reloj.t += 65                                                     # vence la caché y falla la consulta
    mundo.dj.paso()
    assert len(mundo.puente.reservas) == 2                                  # sigue sabiendo que la tiene


def test_fabricar_para_otros_false_solo_propias(tmp_path):
    m = Mundo(tmp_path, fabricar_para_otros=False)
    m.sintonizar(propia=False, usuario="juan")
    corte = m.cortes()[0]
    m.antes_del_corte(corte)
    m.dj.paso()
    assert m.puente.reservas == []
    m.sintonizar(propia=True, usuario="ana")
    m.dj.paso()
    assert len(m.puente.reservas) == 1


def test_una_ajena_fabrica_con_fabricar_para_otros(mundo):
    mundo.sintonizar(propia=False, usuario="juan")
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    assert mundo.puente.reservas[0][:3] == ("juan", "Rock", corte.id)
    mundo.cliente.listo()
    mundo.dj.paso()
    assert mundo.locutor.registradas[0].estacion == "juan/Rock"                         # el locutor la conoce así


def voz_de(c, usuario="ana", emisora="Rock", antes=0.0, inicio_voz=None, **campos):
    return {"tipo": "voz", "usuario": usuario, "emisora": emisora, "corte": c.id, "inicio_tema": c.inicio_tema + antes,
            "inicio_voz": inicio_voz if inicio_voz is not None else c.inicio_tema + 1.0 + antes, "duracion": 6.0,
            "destino": c.destino.uri, "url": URL} | campos


def test_voz_ajena_se_baja_y_se_registra(mundo):
    mundo.sintonizar(propia=False, usuario="juan")
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.al_voz(voz_de(corte, "juan", inicio_voz=corte.inicio_tema - 4.0))        # una voz que empieza antes del corte
    assert mundo.locutor.registradas == []                                            # se baja en el hilo del DJ
    mundo.dj.paso()
    [(url, destino, limite)] = mundo.bajados
    assert url == URL and destino == mundo.rutas.runtime / "voces" / f"{corte.id}.opus" and limite == 512 * 1024
    [i] = mundo.locutor.registradas
    # el inicio sale de `inicio_voz - inicio_tema` del mensaje sobre el corte propio, en la hora de esta PC
    assert i.inicio == pytest.approx(corte.inicio_tema - 4.0 - DESFASE)
    assert i.estacion == "juan/Rock" and i.pista_destino == corte.destino.clave and i.audio == destino


def test_la_hora_absoluta_del_mensaje_no_se_usa(mundo):
    """Si el emisor mide el tiempo con otro desfase, vale la distancia al corte, no el instante absoluto."""
    mundo.sintonizar(propia=False, usuario="juan")
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.al_voz(voz_de(corte, "juan", antes=0.3, inicio_voz=corte.inicio_tema + 0.3 + 2.5))
    mundo.dj.paso()
    assert mundo.locutor.registradas[0].inicio == pytest.approx(corte.inicio_tema + 2.5 - DESFASE)


def test_el_link_firmado_no_se_loguea(mundo, caplog):
    caplog.set_level(logging.DEBUG)
    mundo.sintonizar(propia=False, usuario="juan")
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.al_voz(voz_de(corte, "juan"))
    mundo.dj.paso()
    mundo.dj.al_voz(voz_de(corte, "juan", url="ftp://x"))
    mundo.dj.paso()
    assert "SECRETO" not in caplog.text and "r2.ejemplo" not in caplog.text


def test_voz_tarde_no_suena(mundo):
    """Foco 5: una voz que llega después de su `inicio_voz` más `minimo_restante_segundos` no se toca."""
    mundo.sintonizar(propia=False, usuario="juan")
    corte = mundo.cortes()[0]
    mundo.reloj.t = corte.inicio_tema + 1.0 + LOCAL.minimo_restante_segundos + 0.5 - DESFASE
    mundo.dj.al_voz(voz_de(corte, "juan"))
    mundo.dj.paso()
    assert mundo.bajados == [] and mundo.locutor.registradas == []
    mundo.reloj.t = corte.inicio_tema + 1.0 + LOCAL.minimo_restante_segundos - 0.5 - DESFASE      # todavía a tiempo
    mundo.dj.al_voz(voz_de(corte, "juan"))
    mundo.dj.paso()
    assert len(mundo.locutor.registradas) == 1


def test_voz_que_se_hace_tarde_mientras_se_baja_no_se_registra(mundo):
    mundo.sintonizar(propia=False, usuario="juan")
    corte = mundo.cortes()[0]
    mundo.reloj.t = corte.inicio_tema - 3 - DESFASE
    mundo.dj.al_voz(voz_de(corte, "juan"))

    def lenta(url, destino, limite):
        Path(destino).parent.mkdir(parents=True, exist_ok=True)
        Path(destino).write_bytes(b"x")
        mundo.reloj.t += 30

    mundo.dj._bajar = lenta
    mundo.dj.paso()
    assert mundo.locutor.registradas == []


def test_voz_de_corte_que_ya_no_esta(mundo):
    """Foco 5: una voz para un corte que la agenda local ya no tiene no se toca."""
    mundo.sintonizar(propia=False, usuario="juan")
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.al_voz(voz_de(corte, "juan", corte="f" * 16))
    mundo.dj.paso()
    assert mundo.bajados == [] and mundo.locutor.registradas == []
    # y una voz ya registrada se saca cuando cambia la agenda y su corte deja de existir
    mundo.dj.al_voz(voz_de(corte, "juan"))
    mundo.dj.paso()
    assert len(mundo.locutor.registradas) == 1
    mundo.dj.al_cambiar_agenda(replace(mundo.estacion, corrimiento=37.3), "juan")
    assert mundo.locutor.quitadas == [("juan/Rock", {f"voz-{corte.id}"})]


def test_voz_de_otra_emisora_o_mal_formada_se_ignora(mundo, caplog):
    mundo.sintonizar(propia=False, usuario="juan")
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    for m in (voz_de(corte, "otro"), voz_de(corte, "juan", emisora="Jazz"), voz_de(corte, "juan", duracion=0),
              voz_de(corte, "juan", duracion=float("nan")), voz_de(corte, "juan", corte="no-hex"),
              voz_de(corte, "juan", url=5), voz_de(corte, "juan", duracion=500.0), {"tipo": "voz"}):
        mundo.dj.al_voz(m)
    mundo.dj.paso()
    assert mundo.bajados == [] and mundo.locutor.registradas == []


def test_la_misma_voz_dos_veces_se_baja_una(mundo):
    mundo.sintonizar(propia=False, usuario="juan")
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.al_voz(voz_de(corte, "juan"))
    mundo.dj.al_voz(voz_de(corte, "juan"))
    mundo.dj.paso()
    mundo.dj.al_voz(voz_de(corte, "juan"))
    mundo.dj.paso()
    assert len(mundo.bajados) == 1 and len(mundo.locutor.registradas) == 1


def test_las_voces_de_la_respuesta_emisora_se_toman_como_empujes(mundo):
    mundo.sintonizar(propia=False, usuario="juan")
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    v = voz_de(corte, "juan")
    mundo.dj.al_voces("juan", "Rock", [{k: v[k] for k in ("corte", "inicio_tema", "inicio_voz", "duracion", "destino", "url")}])
    mundo.dj.paso()
    assert len(mundo.locutor.registradas) == 1


def test_agenda_local_distinta_no_reserva_ni_toca(mundo):
    """Foco 4: con la agenda local distinta de la del sitio no se reservan cortes ni se tocan voces de esa emisora."""
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.agenda_local_distinta(True)
    mundo.dj.al_voz(voz_de(corte))
    mundo.dj.paso()
    assert mundo.puente.reservas == [] and mundo.bajados == [] and mundo.locutor.registradas == []
    mundo.dj.agenda_local_distinta(False)
    mundo.dj.paso()
    assert len(mundo.puente.reservas) == 1


def test_agenda_local_distinta_saca_las_voces_y_las_devuelve_al_coincidir(mundo):
    mundo.sintonizar(propia=False, usuario="juan")
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.al_voz(voz_de(corte, "juan"))
    mundo.dj.paso()
    assert len(mundo.locutor.registradas) == 1
    mundo.dj.agenda_local_distinta(True)
    assert mundo.locutor.quitadas == [("juan/Rock", {f"voz-{corte.id}"})]
    mundo.dj.agenda_local_distinta(False)
    assert len(mundo.locutor.registradas) == 2                                         # vuelve a entregarse al locutor


def test_agenda_local_distinta_suelta_el_corte_en_curso(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    mundo.dj.agenda_local_distinta(True)
    mundo.dj.paso()
    assert mundo.puente.soltados == [("ana", "Rock", corte.id)] and mundo.cliente.cancelados == [mundo.cliente.enviados[0]["id"]]


def test_corte_de_pedido_nombra_a_quien_pidio(tmp_path):
    local = replace(LOCAL, frecuencia=Frecuencia("temas", 100, 100))      # sin cortes del plan en la hora: solo el del pedido
    m = Mundo(tmp_path)
    m.dj = DJCompartido(m.cliente, m.locutor, m.puente, lambda clave: local, m.rutas, m.reloj,
                        recodificar_a=m._recodificar, bajar=m._bajar, subir=m._subir, dormir=lambda s: None)
    e = emisora(pedidos=(Pedido(pista(99), W + 1000, "p1", "juan"),))
    m.sintonizar(e, dj=publicar_dj(local, None))
    m.reloj.t = W + 900 - DESFASE
    m.dj.paso()
    [(usuario, emisora_, corte_id, inicio, extra)] = m.puente.reservas
    assert (usuario, emisora_, inicio, extra) == ("ana", "Rock", W + 1000, False)
    pedido = m.cliente.enviados[0]
    assert pedido["peticion"] == "antes" and pedido["de"] == "juan" and pedido["siguiente"]["artista"] == "A99"
    m.cliente.listo()
    m.dj.paso()
    assert m.locutor.registradas[0].peticion == "antes"


def test_sin_cliente_dj_igual_oye_voces(tmp_path):
    m = Mundo(tmp_path, con_cliente=False)
    m.sintonizar(propia=False, usuario="juan")
    corte = m.cortes()[0]
    m.antes_del_corte(corte)
    m.dj.al_voz(voz_de(corte, "juan"))
    m.dj.paso()
    assert m.puente.reservas == [] and len(m.locutor.registradas) == 1


def test_falla_del_servicio_dj_suelta_el_corte_y_no_reintenta(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte, 300.0)
    mundo.cliente.error_enviar = ErrorDJ("caído")
    mundo.dj.paso()
    assert mundo.puente.soltados == [("ana", "Rock", corte.id)]
    mundo.reloj.t += 6
    mundo.dj.paso()
    assert sum(1 for r in mundo.puente.reservas if r[2] == corte.id) == 1            # no insiste enseguida


def test_error_del_servicio_dj_al_hacer_el_clip_suelta_el_corte(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte, 300.0)
    mundo.dj.paso()
    mundo.cliente.respuestas[mundo.cliente.enviados[0]["id"]] = {"estado": "error", "error": "x"}
    mundo.dj.paso()
    assert mundo.puente.soltados == [("ana", "Rock", corte.id)] and mundo.puente.subidas == []


def test_falla_del_put_suelta_el_corte_y_no_reintenta(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    mundo.cliente.listo()
    mundo.error_subir = _ErrorVoz("el almacenamiento contestó 403 a la subida")
    mundo.dj.paso()
    assert mundo.puente.listas == [] and mundo.locutor.registradas == []
    assert mundo.puente.soltados == [("ana", "Rock", corte.id)]
    assert len(mundo.puente.subidas) == 1                                              # pidió el link una sola vez


def test_sin_link_de_subida_suelta_el_corte(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    mundo.cliente.listo()
    mundo.puente.respuesta_subida = {"ok": False, "estado": "vencida"}
    mundo.dj.paso()
    assert mundo.subidos == [] and mundo.puente.soltados == [("ana", "Rock", corte.id)]


def test_clip_de_mas_de_512k_no_se_sube(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    mundo.cliente.listo()
    mundo.tamano = 512 * 1024 + 1
    mundo.dj.paso()
    assert mundo.puente.subidas == [] and mundo.puente.soltados == [("ana", "Rock", corte.id)]


def test_no_llego_se_reintenta_hasta_tres_veces(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    mundo.cliente.listo()
    mundo.puente.respuestas_lista = [{"ok": False, "estado": "no_llego"}, {"ok": False, "estado": "no_llego"},
                                     {"ok": True, "estado": "ok"}]
    mundo.dj.paso()
    assert len(mundo.puente.listas) == 3 and len(mundo.locutor.registradas) == 1 and mundo.puente.soltados == []


def test_no_llego_tres_veces_suelta_y_no_toca(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    mundo.cliente.listo()
    mundo.puente.respuestas_lista = [{"ok": False, "estado": "no_llego"}] * 3
    mundo.dj.paso()
    assert len(mundo.puente.listas) == 3 and mundo.locutor.registradas == []
    assert mundo.puente.soltados == [("ana", "Rock", corte.id)]


@pytest.mark.parametrize("estado", ["vencida", "invalida", "tope"])
def test_voz_registrada_que_no_vale_no_se_toca(mundo, estado):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    mundo.cliente.listo()
    mundo.puente.respuestas_lista = [{"ok": False, "estado": estado}]
    mundo.dj.paso()
    assert len(mundo.puente.listas) == 1 and mundo.locutor.registradas == []          # el sitio ya sabe: no se suelta


def test_voz_lista_sin_conexion_se_reintenta_y_despues_suelta(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    mundo.cliente.listo()
    mundo.puente.respuestas_lista = [SinSitio(), {"ok": True, "estado": "ok"}]
    mundo.dj.paso()
    assert len(mundo.locutor.registradas) == 1


def test_posicion_final_que_ya_no_llega_pasa_a_inicio(tmp_path):
    local = replace(LOCAL, posicion_voz="final", final_antes_min_segundos=0.0, final_antes_max_segundos=2.0)
    m = Mundo(tmp_path)
    m.dj = DJCompartido(m.cliente, m.locutor, m.puente, lambda clave: local, m.rutas, m.reloj,
                        recodificar_a=m._recodificar, bajar=m._bajar, subir=m._subir, dormir=lambda s: None)
    dj = publicar_dj(local, None)
    m.sintonizar(dj=dj)
    corte = m.cortes(cfg=config_de(dj, local))[0]
    m.antes_del_corte(corte, 40.0)
    m.dj.paso()
    m.cliente.listo(duracion=10.0)
    m.reloj.t += 36                                          # el clip llega a 4 s del corte: "final" ya no cabe
    m.dj.paso()
    [i] = m.locutor.registradas
    assert i.posicion == "inicio" and i.inicio == pytest.approx(corte.inicio_tema + 1.0 - DESFASE)


def test_clip_que_llega_cuando_su_corte_ya_pasó_se_descarta(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    mundo.cliente.listo()
    mundo.reloj.t = corte.inicio_tema + 5 - DESFASE
    mundo.dj.paso()
    assert mundo.puente.subidas == [] and mundo.puente.soltados == [("ana", "Rock", corte.id)]


def test_cambiar_de_emisora_suelta_la_reserva_y_cancela_el_pedido(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    pedido = mundo.cliente.enviados[0]["id"]
    mundo.dj.al_apagar()
    mundo.dj.paso()
    assert mundo.puente.soltados == [("ana", "Rock", corte.id)] and mundo.cliente.cancelados == [pedido]
    mundo.cliente.listo()
    mundo.dj.paso()
    assert mundo.puente.subidas == []


def test_el_cambio_de_agenda_suelta_el_corte_que_ya_no_esta(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    mundo.dj.al_cambiar_agenda(replace(mundo.estacion, corrimiento=37.3))
    mundo.dj.paso()
    assert ("ana", "Rock", corte.id) in mundo.puente.soltados


def test_el_plan_usa_la_agenda_cruda_del_sitio(mundo):
    """Foco: los cortes salen de la agenda tal como llegó, no de la que suena (con otros pedidos o corrimientos locales)."""
    cruda = mundo.sintonizar()
    cortes_del_sitio = mundo.cortes(cruda)
    # lo que suena localmente (otro corrimiento) se le pasa al sintonizar, pero el plan sigue siendo el de la cruda
    mundo.dj.al_sintonizar("ana", replace(cruda, corrimiento=500.0, pedidos=(Pedido(pista(5), W + 10),)), DJ, True)
    mundo.antes_del_corte(cortes_del_sitio[0])
    mundo.dj.paso()
    assert mundo.puente.reservas[0][2] == cortes_del_sitio[0].id


def test_el_dueno_de_una_emisora_de_carpetas_usa_el_id_publicado(tmp_path):
    from cassette_fm import piezas
    secreto = b"s" * 32
    pistas = tuple(Pista(Path(f"/m/{i:02d}.mp3"), 150.0 + 7 * i, f"A{i} - T{i}", artista=f"A{i}", cancion=f"T{i}")
                   for i in range(12))
    e = Estacion("Carpeta", pistas, fuente="carpeta")
    m = Mundo(tmp_path, secreto=secreto)
    m.sintonizar(e)
    from cassette_fm.publicacion import clave_publica
    esperado = plan_de_cortes(e, CFG, W, W + 3600, clave_publica(e, secreto))
    sin = plan_de_cortes(e, CFG, W, W + 3600)
    assert esperado[0].id != sin[0].id
    m.antes_del_corte(esperado[0])
    m.dj.paso()
    assert m.puente.reservas[0][2] == esperado[0].id


def test_dj_ahora_reserva_con_extra_true_y_su_voz_la_oyen_los_demas(mundo):
    mundo.sintonizar()
    r = mundo.dj.pedir_ahora(20.0)
    assert r["estacion"] == "Rock" and r["en_segundos"] >= 25 and "tema" in r
    mundo.dj.paso()
    [(usuario, emisora_, corte_id, inicio, extra)] = mundo.puente.reservas
    assert extra is True and inicio == pytest.approx(r["inicio"] + DESFASE)
    with pytest.raises(ValueError, match="ya hay un pedido"):
        mundo.dj.pedir_ahora(20.0)
    # otra PC que escucha la misma emisora acepta esa voz aunque su corte no esté en el plan
    otra = Mundo(mundo.rutas.runtime.parent / "otra")
    otra.sintonizar(propia=False, usuario="ana")
    otra.reloj.t = mundo.reloj.t
    pista_corte = mundo.cliente.enviados[0]["siguiente"]
    otra.dj.al_voz({"usuario": "ana", "emisora": "Rock", "corte": corte_id, "inicio_tema": inicio,
                    "inicio_voz": inicio + 1.0, "duracion": 5.0, "destino": "x", "url": URL})
    otra.dj.paso()
    assert pista_corte["artista"] and len(otra.locutor.registradas) == 1


def test_dj_ahora_en_una_ajena_da_el_error(mundo):
    mundo.sintonizar(propia=False, usuario="juan")
    with pytest.raises(ValueError, match="En una emisora ajena el DJ habla solo en sus cortes"):
        mundo.dj.pedir_ahora(20.0)
    assert "ajena" in AJENA


def test_dj_ahora_sin_servicio_dj(tmp_path):
    m = Mundo(tmp_path, con_cliente=False)
    m.sintonizar()
    with pytest.raises(ValueError, match="servicio"):
        m.dj.pedir_ahora(20.0)


def test_los_archivos_de_voces_viejos_se_borran_pero_no_los_que_suenan(mundo, tmp_path):
    import os
    mundo.sintonizar(propia=False, usuario="juan")
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.al_voz(voz_de(corte, "juan"))
    mundo.dj.paso()
    carpeta = mundo.rutas.runtime / "voces"
    viejo = carpeta / "viejo.wav"
    viejo.write_bytes(b"x")
    nuevo = carpeta / "nuevo.wav"
    nuevo.write_bytes(b"x")
    for a in (viejo, carpeta / f"{corte.id}.opus"):
        os.utime(a, (mundo.reloj.t - 3600, mundo.reloj.t - 3600))
    os.utime(nuevo, (mundo.reloj.t, mundo.reloj.t))
    mundo.dj.paso()
    assert not viejo.exists() and nuevo.exists() and (carpeta / f"{corte.id}.opus").exists()   # esa voz todavía va a sonar


def test_config_publicada_para_el_locutor(mundo):
    mundo.sintonizar(propia=False, usuario="juan", dj=DJ | {"duracion_maxima_segundos": 40.0})
    assert mundo.dj.config("juan/Rock").duracion_maxima_segundos == 40.0
    assert mundo.dj.config("otra").duracion_maxima_segundos == LOCAL.duracion_maxima_segundos


def test_el_hilo_corre_pasos_y_se_cierra(mundo):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    hecho = threading.Event()
    original = mundo.puente.reservar_corte

    def reservar(*a, **kw):
        hecho.set()
        return original(*a, **kw)

    mundo.puente.reservar_corte = reservar
    mundo.dj._intervalo = 0.02
    mundo.dj.iniciar()
    try:
        assert hecho.wait(3)
    finally:
        mundo.dj.cerrar()


def test_estado_dice_la_emisora_y_el_corte_en_curso(mundo):
    assert mundo.dj.estado()["emisora"] is None
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    e = mundo.dj.estado()
    assert e["emisora"] == "Rock" and e["en_curso"]["corte"] == corte.id and e["distinta"] is False


def test_sin_puente_no_reserva_ni_falla(tmp_path):
    m = Mundo(tmp_path)
    m.dj._puente = None                       # el puente se conecta después (`conectar_puente`)
    m.sintonizar()
    corte = m.cortes()[0]
    m.antes_del_corte(corte)
    m.dj.paso()
    assert m.puente.reservas == [] and m.cliente.enviados == []
    m.dj.al_apagar()


def test_conectar_puente_pasa_a_reservar(tmp_path):
    m = Mundo(tmp_path)
    puente, m.dj._puente = m.puente, None
    m.sintonizar()
    corte = m.cortes()[0]
    m.antes_del_corte(corte)
    m.dj.paso()
    assert puente.reservas == []
    m.dj.conectar_puente(puente, b"s" * 32)
    m.reloj.t += 11                           # sin sitio se reintenta a los 10 s
    m.dj.paso()
    assert puente.reservas and puente.reservas[0][2] == corte.id


@pytest.mark.parametrize("estado", ["muchas", "sin_voces"])
def test_tope_del_sitio_frena_todos_los_cortes_y_no_insiste_enseguida(tmp_path, estado):
    local = replace(LOCAL, frecuencia=Frecuencia("temas", 1, 1))
    m = Mundo(tmp_path)
    m.dj = DJCompartido(m.cliente, m.locutor, m.puente, lambda clave: local, m.rutas, m.reloj,
                        recodificar_a=m._recodificar, bajar=m._bajar, subir=m._subir, dormir=lambda s: None)
    dj = publicar_dj(local, None)
    m.sintonizar(dj=dj)
    a, b, *_ = m.cortes(cfg=config_de(dj, local))
    m.reloj.t = a.inicio_tema - 100 - DESFASE
    m.puente.respuestas_reserva = [{"ok": False, "estado": estado}]
    m.dj.paso()
    assert [r[2] for r in m.puente.reservas] == [a.id]                     # el tope es de la PC: no prueba el siguiente
    m.reloj.t += 20
    m.dj.paso()
    assert len(m.puente.reservas) == 1                                      # ni a los pocos segundos
    m.reloj.t += 400
    m.dj.paso()
    assert len(m.puente.reservas) >= 2                                      # más tarde vuelve a probar


@pytest.mark.parametrize("estado", ["muchas", "sin_voces"])
def test_voz_lista_con_tope_suelta_el_corte_y_no_registra(mundo, estado):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    mundo.cliente.listo()
    mundo.puente.respuestas_lista = [{"ok": False, "estado": estado}]
    mundo.dj.paso()
    assert mundo.locutor.registradas == [] and mundo.puente.soltados == [("ana", "Rock", corte.id)]


@pytest.mark.parametrize("estado", ["muchas", "sin_voces"])
def test_subir_voz_con_tope_suelta_el_corte(mundo, estado):
    mundo.sintonizar()
    corte = mundo.cortes()[0]
    mundo.antes_del_corte(corte)
    mundo.dj.paso()
    mundo.cliente.listo()
    mundo.puente.respuesta_subida = {"ok": False, "estado": estado}
    mundo.dj.paso()
    assert mundo.subidos == [] and mundo.puente.soltados == [("ana", "Rock", corte.id)]
