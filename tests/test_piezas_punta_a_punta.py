"""La cadena MP3 de punta a punta, sin red ni almacenamiento reales: el sitio de verdad (`RelayEnHilo`, de los tests del
relay) con un almacenamiento que guarda por HTTP lo que se le sube, dos PCs con su `PuenteSitio` (el dueño de una emisora de
carpeta y un oyente de otra cuenta), la ventana del dueño y la bajada del oyente de verdad, y un mpv falso en el oyente.

El dueño recodifica con una copia (no hay GStreamer en juego): lo que importa es el camino de los ids, los links y los
bytes, y el segundo de la agenda en que entra el oyente."""
import json
import shutil
import sys
import time
from itertools import islice
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "relay" / "tests"))      # `ayudas_relay`

from ayudas_relay import AJUSTES_RAPIDOS, CADENAS, CUENTAS, RelayEnHilo, S3Falso, esperar, registrar  # noqa: E402
from cassette_fm import piezas  # noqa: E402
from cassette_fm.agenda import secuencia  # noqa: E402
from cassette_fm.ajenas import Ajenas  # noqa: E402
from cassette_fm.bajada_piezas import BajadaPiezas  # noqa: E402
from cassette_fm.biblioteca import escanear_carpetas  # noqa: E402
from cassette_fm.config import ConfigDJ, Estado  # noqa: E402
from cassette_fm.puente_sitio import Espera, PuenteSitio  # noqa: E402
from cassette_fm.radio import Radio  # noqa: E402
from cassette_fm.reproductor import Reproductor  # noqa: E402
from cassette_fm.reproductores import Reproductores  # noqa: E402
from cassette_fm.ventana_piezas import VentanaPiezas  # noqa: E402

ESTATICA = Path("/tmp/estatica-de-prueba.wav")
SEGUNDOS = 30                                  # por tema: el test dura menos que un tema
NOMBRES = [f"Secretisimo-{i}.mp3" for i in range(4)]


class AlmacenPorHttp(S3Falso):
    """El `S3Falso` del relay con links reales a un servidor HTTP de prueba: el PUT guarda el cuerpo y el GET lo devuelve."""

    def __init__(self, http):
        super().__init__()
        self.http = http
        self.guardado: dict[str, bytes] = {}
        http.responder("/temas/", self._atender)

    def _atender(self, ruta):
        clave = ruta.split("?")[0].lstrip("/")
        if "firma=sube" in ruta:
            cuerpo = next(c for r, c in reversed(self.http.cuerpos) if r == ruta)
            self.guardado[clave] = cuerpo
            self.objetos[clave] = len(cuerpo)
            return 200, b""
        if clave not in self.guardado:
            return 404, b""
        return 200, self.guardado[clave]

    def url_subida(self, clave, tamano, vence=300):
        self.subidas.append((clave, tamano))
        return (f"{self.http.url}/{clave}?firma=sube", {"Content-Length": str(tamano), "Content-Type": "audio/ogg"})

    def url_bajada(self, clave, vence=120):
        self.bajadas.append(clave)
        return f"{self.http.url}/{clave}?firma=baja"


class Espia:
    """Una conexión de control que anota todo lo que pasa por ella."""

    def __init__(self, ws, registro):
        self._ws, self._registro = ws, registro

    def send(self, mensaje, *a, **kw):
        self._registro.append(mensaje if isinstance(mensaje, str) else bytes(mensaje).decode("utf-8", "replace"))
        return self._ws.send(mensaje, *a, **kw)

    def recv(self, *a, **kw):
        mensaje = self._ws.recv(*a, **kw)
        self._registro.append(mensaje if isinstance(mensaje, str) else bytes(mensaje).decode("utf-8", "replace"))
        return mensaje

    def __getattr__(self, nombre):
        return getattr(self._ws, nombre)


class MpvFalso:
    def __init__(self):
        self.comandos = []
        self.al_evento = self.al_perder = None
        self.generacion = 0
        self._ids = 0

    def asegurar(self): pass
    def vivo(self): return True

    def comando(self, *args, **nombrados):
        self.comandos.append((args, nombrados))
        if args[0] == "loadfile":
            self._ids += 1
            return {"playlist_entry_id": self._ids}
        return None


class ReproductorMudo:
    """El reproductor de la radio del dueño: no suena nada, solo cumple la interfaz."""
    pista_actual = al_cambiar_pista = al_fallar = al_cambiar_agenda = al_encolado = al_desencolado = None

    def sintonizar(self, *a, **kw): pass
    def detener(self): pass
    def volumen(self, v): return v
    def posicion(self): return None
    def actualizar(self, e): pass
    def reacomodar(self, *a, **kw): pass
    def marcar_compartida(self, e): pass
    def atenuar(self, *a, **kw): pass
    def pieza_lista(self): pass


def dj_de(nombre):
    return ConfigDJ(voz="ef_dora", idioma="es")


class EsperaCorta(Espera):
    def __init__(self):
        super().__init__(minimo=0.05, maximo=0.05, azar=lambda: 1.0)


@pytest.fixture
def almacen(servidor_http):
    return AlmacenPorHttp(servidor_http)


@pytest.fixture
def relay(almacen):
    r = RelayEnHilo(**AJUSTES_RAPIDOS, s3=almacen, entre_difusiones=0.05)
    yield r
    r.cerrar()


def test_el_oyente_toca_la_pieza_que_sube_el_dueno_en_el_segundo_de_la_agenda(relay, almacen, tmp_path, crear_mp3):
    cerrables, trafico = [], []

    def conectar_espiando(*a, **kw):
        from websockets.sync.client import connect
        return Espia(connect(*a, **kw), trafico)

    # --- el dueño: una emisora de carpeta con 4 mp3, la radio, el puente y la ventana ---
    musica = tmp_path / "Mi Música Privada" / "Rock"
    for nombre in NOMBRES:
        crear_mp3(musica / nombre, segundos=SEGUNDOS)
    secreto = piezas.leer_secreto(tmp_path / "piezas.secreto")
    radio_dueno = Radio(ReproductorMudo(), escanear_carpetas([("Rock", musica)]), Estado(),
                        guardar=lambda e: None, escanear=lambda: escanear_carpetas([("Rock", musica)]))
    token_dueno = registrar(relay, "ana")
    puente_dueno = PuenteSitio(radio_dueno, None, relay.url, lambda: token_dueno, True, dj_de, usuario="ana",
                               secreto=secreto, espera=EsperaCorta(), intervalo_publicacion=0.1, entre_cadenas=0.3,
                               conectar=conectar_espiando)
    radio_dueno.publicada = puente_dueno.publica_emisora

    def copiar(origen, destino, parar=None, **kw):
        shutil.copyfile(origen, destino)
        return Path(destino).stat().st_size

    ventana = VentanaPiezas(radio_dueno, lambda m, r, timeout=10.0: puente_dueno.consultar(m, r, timeout), secreto,
                            tmp_path / "subida", 3, 1_000_000, recodificar=copiar)
    puente_dueno.al_oyentes_mp3 = ventana.al_oyentes
    cerrables += [ventana.cerrar, puente_dueno.cerrar]
    ventana.iniciar()
    puente_dueno.iniciar()
    cuenta_dueno = relay.en_loop(lambda: relay.app[CUENTAS].por_usuario("ana").id)
    try:
        # el sitio tiene la cadena del dueño: ids, nunca rutas
        assert esperar(lambda: relay.en_loop(lambda: len(relay.app[CADENAS].ids_de(cuenta_dueno, "Rock"))) == 4, 10)

        # --- el oyente: otra cuenta, sin música propia ---
        token_oyente = registrar(relay, "beto")
        mpv = MpvFalso()
        instantes = []                                      # las horas con que el reproductor eligió el segundo
        reproductor = Reproductor(mpv, reloj=lambda: instantes.append(time.time()) or instantes[-1], estatica=ESTATICA)
        radio_oyente = Radio(Reproductores(reproductor, None, ESTATICA), [], Estado(volumen=50),
                             guardar=lambda e: None, escanear=lambda: [])
        puente_oyente = PuenteSitio(radio_oyente, None, relay.url, lambda: token_oyente, False, dj_de, usuario="beto",
                                    espera=EsperaCorta(), intervalo_publicacion=0.1, entre_cadenas=0.3,
                                    conectar=conectar_espiando)
        bajada = BajadaPiezas(lambda m, r, timeout=10.0: puente_oyente.consultar(m, r, timeout), tmp_path / "cache",
                              10**9, radio_oyente.pieza_lista, radio_oyente.poner_fuera_del_aire)
        ajenas = Ajenas(radio_oyente, puente_oyente.pedir_emisora, lambda: "beto", lambda: puente_oyente.desfase_reloj,
                        carpeta_piezas=tmp_path / "cache", bajada=bajada)
        puente_oyente.al_mensaje = ajenas.al_mensaje
        puente_oyente.al_piezas = bajada.al_empuje
        puente_oyente.ajenas = ajenas
        cerrables += [bajada.cerrar, puente_oyente.cerrar]
        bajada.iniciar()
        puente_oyente.iniciar()
        assert esperar(lambda: puente_oyente.info()["conectado"], 10)

        # sintoniza la emisora del dueño: suena la estática hasta que llegue la pieza
        ajenas.sintonizar("ana", "Rock")
        assert any(c[0][0] == "loadfile" and c[1].get("url") == str(ESTATICA) for c in mpv.comandos)

        def tocando():
            return [c for c in mpv.comandos if c[0][0] == "loadfile" and c[1].get("flags") == "replace"
                    and c[1]["url"] != str(ESTATICA)]

        assert esperar(lambda: bool(tocando()), 20), "la pieza no llegó al oyente"
        carga = tocando()[-1]
        t = instantes[-1]                                   # la hora con la que se eligió ese segundo

        # la pieza está en disco con los mismos bytes que el tema del dueño
        archivo = Path(carga[1]["url"])
        assert archivo.parent == tmp_path / "cache" and archivo.suffix == ".opus"
        # las piezas siguientes pueden estar bajando todavía: un .tmp en curso vale, uno colgado no
        assert esperar(lambda: not list(archivo.parent.glob("*.tmp")), 10)
        dueno_ahora = escanear_carpetas([("Rock", musica)])[0]
        pista_dueno, desde_dueno = next(secuencia(dueno_ahora, t))
        assert archivo.read_bytes() == pista_dueno.ruta.read_bytes()
        # y entra en el segundo de la agenda del dueño (±0,5 s)
        assert float(carga[1]["options"]["start"]) == pytest.approx(desde_dueno, abs=0.5)
        assert archivo.name.endswith(f"-{piezas.id_de(secreto, pista_dueno.ruta)}.opus")

        # el oyente no oye "fuera del aire", y el sitio guardó la pieza bajo la cuenta del dueño
        assert radio_oyente.estado()["fuera_del_aire"] is False
        assert any(k.startswith(f"temas/{cuenta_dueno}/") and k.endswith(".opus") for k in almacen.guardado)
    finally:
        for cerrar in reversed(cerrables):
            cerrar()

    # en todo el tráfico del control no hay rutas ni nombres de archivo del dueño
    texto = "\n".join(trafico)
    assert trafico and "Secretisimo" not in texto and "Mi Música Privada" not in texto and str(tmp_path) not in texto
    assert any(json.loads(m).get("tipo") == "cadena" for m in trafico if m.startswith("{"))
