"""La bajada del oyente: mientras suena una emisora MP3 de otra cadena, esta PC mantiene en una caché local las piezas (los
temas recodificados que el dueño subió al almacenamiento del sitio) del tema que suena y los dos que siguen, y avisa
cuándo la emisora está fuera del aire (el dueño no está, o el sitio no firma más links: `limite`, `cortado`).

El sitio firma links de bajada de 120 s y cuenta cuántos entrega por hora; no hay empuje cuando el dueño vuelve si el sitio
contestó `fuera_del_aire`, así que esta clase reintenta sola: cada 30 s por pieza mientras la emisora siga sintonizada (y
cada 5 min si el sitio dice `limite` o `cortado`). Un hilo (`piezas-bajada`) hace todo el trabajo; `seguir`, `dejar` y
`al_empuje` solo lo despiertan, porque los llaman la radio y el control del puente y no pueden esperar nada.

Lo bajado se verifica por tamaño antes de renombrarlo a su nombre final, y nunca queda un `.tmp`. Los links están firmados:
el log no los nombra.

El arranque en frío: si la pieza del tema que suena falta (la primera vez que se sintoniza la emisora) y quedan más de 10 s
de ese tema, no se espera la pieza entera (con una red lenta son minutos de estática). Se piden con `Range` el encabezado
Ogg Opus y, en paralelo, el resto desde unos segundos antes del segundo de la agenda, y un hilo se los pasa a mpv por un
FIFO desde la página que corresponde a «ahora» (si la estimación cayó un poco después, espera a que la agenda llegue): el Reproductor toca ese corte (`al_corte`) mientras el resto se sigue bajando. El corte no
entra en la caché (es una pieza incompleta) y se borra al terminar; las piezas siguientes se bajan enteras, como siempre."""
import errno
import logging
import os
import re
import select
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from itertools import islice
from pathlib import Path

from cassette_fm import ogg, piezas
from cassette_fm.agenda import secuencia
from cassette_fm.ajenas import SinSitio
from cassette_fm.biblioteca import Estacion, Pista

_log = logging.getLogger("cassette_fm")

_NECESARIAS = 3          # el tema que suena y los dos que siguen
_MAX_PEDIDO = 5          # ids por `pedir_piezas`: lo que acepta el sitio
_ESPERA_PEDIDO = 30.0    # s entre dos pedidos de la misma pieza (el sitio entrega 240 links por hora y por cuenta)
_ESPERA_MAX = 600.0      # s: tope del retroceso de una pieza que se baja y falla (30, 60, 120... cada link entregado cuenta)
_ESPERA_LIMITE = 300.0   # s hasta volver a pedir cuando el sitio dice `limite` o `cortado` (o no tiene piezas)
_SIN_AUDIO = ("fuera_del_aire", "limite", "cortado")   # lo que contesta el sitio cuando la pieza del tema actual no va a llegar ya
_HOLGURA = 0.2           # s de más al esperar un corte, para despertar ya del otro lado
_MAX_ESPERA = 300.0
_SONDEO = 15.0           # s: lo más que se tarda en notar que una pieza de la caché ya no está (la descartó el Reproductor)
_AÑEJA = 7 * 86400.0     # s: una pieza que lleva más de esto en la caché (por `mtime`) se borra, la use quien la use
_BLOQUE = 64 * 1024
_TIMEOUT_BAJADA = 60.0
_MIN_ARRANQUE = 10.0     # s: con menos que esto del tema por delante no se corta: suena la estática hasta el que sigue
_ADELANTO = 3.0          # s: el byte de arranque se estima para este tanto después del segundo de la agenda...
_MARGEN_VBR = 0.03       # ...y se retrocede esta fracción del tamaño (la pieza es VBR: los bytes no son lineales en el tiempo)...
_MARGEN_MAX = 4.0        # ...pero no más que los bytes de estos segundos: cada segundo de margen hay que bajarlo antes de sonar
_PASADA = 15.0           # s: si la estimación cae más allá de «ahora» + esto, no se espera: se baja la pieza entera
_ENCABEZADO = 16 * 1024  # bytes del primer GET (OpusHead y OpusTags ocupan unos 260)
_LECTURA = 16 * 1024     # bytes que se leen por vez del GET del resto, para ver cuanto antes lo que llega
_HOLGURA_UBICAR = 256 * 1024   # bytes recibidos de más que el margen sin ubicar la página de arranque: no es una pieza normal
_ESPERA_FIFO = 10.0      # s que se espera a que mpv abra el FIFO
_SONDEO_CORTE = 0.05     # s entre dos miradas del alimentador a lo que se va bajando
_CONTENIDO = re.compile(r"bytes (\d+)-(\d+)/(\d+)")


def _abridor() -> urllib.request.OpenerDirector:
    """El abridor de las bajadas: solo `http` y `https`. `urlopen` también trae `FTPHandler`, `FileHandler` y `DataHandler`,
    y una redirección del link firmado podría llevar a otro esquema; sin esos handlers, abrirlo falla con `URLError`."""
    abridor = urllib.request.OpenerDirector()
    for handler in (urllib.request.ProxyHandler(), urllib.request.UnknownHandler(), urllib.request.HTTPHandler(),
                    urllib.request.HTTPSHandler(), urllib.request.HTTPDefaultErrorHandler(),
                    urllib.request.HTTPRedirectHandler(), urllib.request.HTTPErrorProcessor()):
        abridor.add_handler(handler)
    return abridor


class _ErrorBajada(Exception):
    """Una bajada que no sirve; el mensaje no trae links ni rutas."""


class _Cancelada(_ErrorBajada):
    """Se dejó la emisora o se está cerrando: no es una falla de la bajada."""


class _EnHilo:
    """Corre `funcion(*args)` en un hilo (`piezas-encabezado`) y guarda lo que devuelve o la excepción."""

    def __init__(self, funcion: Callable, *args):
        self._resultado, self._error = None, None
        self._hilo = threading.Thread(target=self._correr, args=(funcion, args), daemon=True, name="piezas-encabezado")
        self._hilo.start()

    def _correr(self, funcion: Callable, args: tuple) -> None:
        try:
            self._resultado = funcion(*args)
        except BaseException as e:
            self._error = e

    def resultado(self, vigente: Callable[[], None], timeout: float):
        """Espera a que termine (llamando a `vigente()` cada 0,1 s, que corta con una excepción) y devuelve lo que devolvió o
        lanza lo que lanzó; `_ErrorBajada` si no termina en `timeout` s."""
        limite = time.monotonic() + timeout
        while self._hilo.is_alive():
            vigente()
            if time.monotonic() >= limite:
                raise _ErrorBajada("el encabezado de la pieza no llegó a tiempo")
            self._hilo.join(0.1)
        if self._error is not None:
            raise self._error
        return self._resultado


class _Corte:
    """Lo que comparten el hilo de la bajada y el alimentador de un arranque: el temporal que crece, el encabezado y el
    punto del temporal desde donde se toca. Todo vive en `directorio` (privado, del runtime): el temporal, el FIFO y nada
    en la caché. `nuevos`: llegaron bytes; `terminado`: la bajada del resto está completa; `abortar`: hay que dejar de
    escribir ya (el alimentador cierra el FIFO y borra todo); `cortado`: se lo cortó antes de tiempo (cambió la emisora,
    falló la bajada o mpv lo dejó), a diferencia de un alimentador que termina porque ya entregó todo. `suena_hasta`: la hora
    (monotónica) en que termina el tema que suena por él: mpv lee el FIFO por adelantado, así que el alimentador termina
    varios segundos antes y el corte sigue sonando. `espera`: los segundos que faltan para que la agenda llegue a `inicio`
    (la página elegida empieza después de «ahora»): el alimentador avisa recién entonces, y mientras tanto sigue la estática."""

    def __init__(self, pista: Pista, directorio: Path, encabezado: bytes, desde: int, inicio: float, suena_hasta: float,
                 espera: float = 0.0):
        self.pista, self.directorio = pista, directorio
        self.espera = espera
        self.tmp, self.fifo = directorio / "resto.tmp", directorio / "pieza.fifo"
        self.suena_hasta = suena_hasta
        self.cortado = threading.Event()
        self.encabezado, self.desde, self.inicio = encabezado, desde, inicio
        self.nuevos = threading.Event()
        self.terminado = threading.Event()
        self.abortar = threading.Event()
        self.hilo: threading.Thread | None = None

    def cortar(self) -> None:
        self.cortado.set()
        self.abortar.set()


class BajadaPiezas:
    """`consultar(mensaje, respuesta)`: `PuenteSitio.consultar`. `carpeta`: la caché de piezas; `tope_bytes`: lo que puede
    pesar. `al_lista()`: llegó una pieza; `al_fuera_del_aire(bool)`: la pieza del tema actual falta y el dueño no está
    (True), o llegó o se dejó la emisora (False). `reloj`: la hora de esta PC; `monotonico`: la de los reintentos.

    El arranque en frío necesita `runtime` (donde se crean los FIFO, en una carpeta privada) y `al_corte(pista, fifo,
    inicio)`: hay un corte de la pieza del tema actual para tocar en `fifo`, que empieza en el segundo `inicio` del tema;
    `al_corte_fallido(pista, fifo)`: ese corte (el de ese `fifo`) se cortó antes de tiempo. Sin `runtime` o sin `al_corte` no hay arranque."""

    def __init__(self, consultar: Callable[..., dict], carpeta: Path, tope_bytes: int, al_lista: Callable[[], None],
                 al_fuera_del_aire: Callable[[bool], None], bajar=None,
                 reloj: Callable[[], float] = time.time, monotonico: Callable[[], float] = time.monotonic,
                 runtime: Path | None = None, al_corte: Callable[[Pista, Path, float], None] | None = None,
                 al_corte_fallido: Callable[[Pista, Path], None] | None = None):
        self._consultar = consultar
        self._carpeta = Path(carpeta)
        self._tope = tope_bytes
        self._al_lista = al_lista
        self._al_fuera_del_aire = al_fuera_del_aire
        self._bajar = bajar if bajar is not None else _abridor().open
        self._reloj = reloj
        self._monotonico = monotonico
        self._runtime = Path(runtime) if runtime is not None else None
        self._al_corte = al_corte
        self._al_corte_fallido = al_corte_fallido
        self._corte: _Corte | None = None          # el arranque en curso (bajo `_lock`)
        self._lock = threading.Lock()
        self._siguiendo: tuple[str, Estacion, float] | None = None     # (usuario, emisora, ajuste del reloj)
        self._generacion = 0                       # cambia con cada emisora nueva y al dejarla (bajo `_lock`)
        self._empujes: list[dict] = []             # piezas que el sitio empujó (bajo `_lock`)
        self._fuera = False                        # lo último que se avisó (bajo `_lock`)
        self._despertar = threading.Event()
        self._parar = threading.Event()
        self._hilo: threading.Thread | None = None
        # solo el hilo (o quien llame a `trabajar`, en los tests) toca lo que sigue
        self._proximo: dict[str, float] = {}       # id -> desde cuándo se puede volver a pedir
        self._estados: dict[str, str] = {}         # id -> lo último que contestó el sitio
        self._entregas: dict[str, int] = {}        # id -> links entregados cuya pieza todavía no probó servir
        self._vista = 0                            # la generación de lo anterior: con otra emisora se vacía

    # --- ciclo de vida ---

    def iniciar(self) -> None:
        try:
            self._carpeta.mkdir(parents=True, exist_ok=True)
            for resto in self._carpeta.glob("*.tmp"):
                resto.unlink(missing_ok=True)
        except OSError as e:
            _log.warning("no se pudo preparar la caché de piezas (%s)", type(e).__name__)
        if self._runtime is not None:            # los FIFO de los cortes que dejó una sesión que se cayó
            for resto in self._runtime.glob("corte-*"):
                shutil.rmtree(resto, ignore_errors=True)
        self._limpiar(set())             # lo que quedó de otra sesión (o de otro tope) no espera a que se siga una emisora
        self._hilo = threading.Thread(target=self._bucle, daemon=True, name="piezas-bajada")
        self._hilo.start()

    def cerrar(self) -> None:
        self._parar.set()
        self._despertar.set()
        corte = self._abortar_corte()
        if self._hilo is not None:
            self._hilo.join(timeout=2.0)
        if corte is not None and corte.hilo is not None:
            corte.hilo.join(timeout=2.0)

    def _abortar_corte(self) -> _Corte | None:
        """Corta el arranque en curso (si lo hay): el alimentador cierra el FIFO, que mpv ve como el fin de la pieza."""
        with self._lock:
            corte = self._corte
        if corte is not None:
            corte.cortar()
        return corte

    def _cortando(self, id: str) -> bool:
        """Si el arranque de la pieza `id` sigue sonando (hasta donde termina el tema, aunque el alimentador ya haya entregado
        todo a mpv) y nadie lo cortó: no se la vuelve a pedir ni se la espera."""
        with self._lock:
            corte = self._corte
        return (corte is not None and corte.pista.id_pieza == id and not corte.cortado.is_set()
                and self._monotonico() < corte.suena_hasta)

    # --- lo que le dicen la radio y el sitio (no esperan nada) ---

    def seguir(self, usuario: str, estacion: Estacion, ajuste: float) -> None:
        """Esta es la emisora MP3 ajena que suena. Con la misma de antes solo se actualiza (agenda, ajuste del reloj)."""
        with self._lock:
            igual = self._siguiendo is not None and self._siguiendo[0] == usuario and self._siguiendo[1].nombre == estacion.nombre
            self._siguiendo = (usuario, estacion, ajuste)
            if not igual:
                self._generacion += 1
                self._empujes = []
        if not igual:
            self._abortar_corte()
            self._avisar_fuera(False)
        self._despertar.set()

    def dejar(self) -> None:
        """Ya no suena una emisora MP3 ajena (otra emisora, una propia, o la radio apagada)."""
        with self._lock:
            if self._siguiendo is None:
                return
            self._siguiendo = None
            self._generacion += 1
            self._empujes = []
        self._abortar_corte()
        self._avisar_fuera(False)
        self._despertar.set()

    def al_empuje(self, mensaje: dict) -> None:
        """Un `piezas` sin `id` del sitio: piezas que se pidieron y quedaron listas (o `fuera_del_aire`)."""
        piezas_ = mensaje.get("piezas")
        if not isinstance(piezas_, list):
            return
        with self._lock:
            if (self._siguiendo is None or mensaje.get("usuario") != self._siguiendo[0]
                    or mensaje.get("emisora") != self._siguiendo[1].nombre):
                return
            self._empujes.extend(p for p in piezas_ if isinstance(p, dict))
        self._despertar.set()

    def _avisar_fuera(self, valor: bool) -> None:
        with self._lock:
            if valor == self._fuera:
                return
            self._fuera = valor
        try:
            self._al_fuera_del_aire(valor)
        except Exception:
            _log.exception("bajada de piezas: error al avisar que la emisora está fuera del aire")

    # --- el hilo ---

    def _bucle(self) -> None:
        while not self._parar.is_set():
            self._despertar.clear()
            try:
                espera = self.trabajar()
            except Exception:
                _log.exception("bajada de piezas: error inesperado; se reintenta en %d s", _ESPERA_PEDIDO)
                espera = _ESPERA_PEDIDO
            if self._parar.is_set():
                return
            self._despertar.wait(espera)             # None: hasta que haya una emisora que seguir

    def _necesarias(self, estacion: Estacion, instante: float) -> tuple[list[Pista], Pista, float]:
        """Las tres primeras piezas que se pueden subir (sin repetir) desde `instante`, el tema que suena y su segundo."""
        actual, desde = next(secuencia(estacion, instante))
        elegidas: list[Pista] = []
        for pista, _ in islice(secuencia(estacion, instante), max(20, 3 * _NECESARIAS)):
            if (pista.id_pieza and pista.ruta is not None and piezas.publicable(pista.duracion)
                    and all(pista.id_pieza != p.id_pieza for p in elegidas)):
                elegidas.append(pista)
                if len(elegidas) == _NECESARIAS:
                    break
        return elegidas, actual, desde

    @staticmethod
    def _en_disco(pista: Pista) -> bool:
        return pista.ruta is not None and pista.ruta.is_file()

    def trabajar(self) -> float | None:
        """Una pasada: pide lo que falta (sin pasar de un pedido cada 30 s por pieza), baja lo que el sitio entregó, avisa si
        la emisora está fuera del aire y recorta la caché. Devuelve en cuántos segundos hay que volver a llamarla, o None si
        no hay emisora que seguir."""
        with self._lock:
            siguiendo, generacion = self._siguiendo, self._generacion
            empujes, self._empujes = self._empujes, []
        if siguiendo is None:
            return None
        usuario, estacion, ajuste = siguiendo
        if generacion != self._vista:                  # otra emisora: lo recordado de la anterior no vale
            self._vista, self._proximo, self._estados, self._entregas = generacion, {}, {}, {}
        necesarias, actual, desde = self._necesarias(estacion, self._reloj() + ajuste)
        por_id = {p.id_pieza: p for p in necesarias}
        # el dueño subió en frío la pieza que suena y el sitio la empuja `lista`. Si el empuje trae `arranque: true` (el
        # sitio sabe que se pidió para tocarla en frío y ya contó los dos GET), se la arranca con ese mismo link. Si no (un
        # sitio viejo), ese link no se usa (bajaría la pieza entera y esperaría los minutos de siempre): se la vuelve a pedir
        # ya, con `arranque` (el sitio cuenta un link de más). En los dos casos primero la actual y después las demás piezas
        # empujadas, que se bajan enteras. Si el corte de la actual ya suena, su empuje sobra
        propios = [e for e in empujes if actual.id_pieza is not None and e.get("id") == actual.id_pieza
                   and e.get("estado") == "lista"]
        cortando = actual.id_pieza is not None and self._cortando(actual.id_pieza)
        puede = bool(propios) and self._arranca(actual, desde) and not cortando
        if propios and (puede or cortando):
            empujes = [e for e in empujes if not any(e is x for x in propios)]
        directas = [e for e in propios if e.get("arranque") is True] if puede else []
        if directas:
            self._aplicar(directas[:1], por_id, estacion.nombre, generacion, (actual.id_pieza, estacion, ajuste))
        elif puede:
            self._pedir([actual.id_pieza], usuario, estacion, ajuste, actual, desde, por_id, generacion)
        self._aplicar(empujes, por_id, estacion.nombre, generacion)
        ahora = self._monotonico()
        for p in necesarias:      # una pieza que sigue en la caché pasado su retroceso sirvió: el próximo fallo vuelve a empezar
            if self._entregas.get(p.id_pieza) and self._en_disco(p) and self._proximo.get(p.id_pieza, ahora) <= ahora:
                del self._entregas[p.id_pieza]
        pedir = [p.id_pieza for p in necesarias
                 if not self._en_disco(p) and not self._cortando(p.id_pieza)
                 and self._proximo.get(p.id_pieza, float("-inf")) <= ahora][:_MAX_PEDIDO]
        if pedir:
            self._pedir(pedir, usuario, estacion, ajuste, actual, desde, por_id, generacion)
        with self._lock:
            sigue = self._generacion == generacion
        if not sigue:
            return 0.0                                   # cambió la emisora mientras se trabajaba: otra pasada, con lo nuevo
        fuera = (actual.id_pieza in por_id and not self._en_disco(actual)
                 and self._estados.get(actual.id_pieza) in _SIN_AUDIO)
        self._avisar_fuera(fuera)
        self._limpiar({p.ruta for p in necesarias if p.ruta is not None} | ({actual.ruta} if actual.ruta else set()))
        faltan = [p for p in necesarias if not self._en_disco(p) and not self._cortando(p.id_pieza)]
        if faltan:
            ahora = self._monotonico()
            return max(_HOLGURA, min(self._proximo.get(p.id_pieza, ahora) for p in faltan) - ahora)
        return max(_HOLGURA, min(_MAX_ESPERA, _SONDEO, actual.duracion - desde + _HOLGURA))

    def _pedir(self, pedir: list[str], usuario: str, estacion: Estacion, ajuste: float, actual: Pista, desde: float,
               por_id: dict[str, Pista], generacion: int) -> None:
        """Un `pedir_piezas` de `pedir` (con `arranque` si entre ellas está la actual y vale arrancarla en frío) y baja lo que
        el sitio entregue."""
        ahora = self._monotonico()
        for id in pedir:
            self._proximo[id] = ahora + _ESPERA_PEDIDO
        pedido = {"tipo": "pedir_piezas", "usuario": usuario, "emisora": estacion.nombre, "ids": pedir}
        arranque = None
        if actual.id_pieza in pedir and self._arranca(actual, desde):
            # el sitio cuenta el GET de más del arranque (una clase B más y un link más de la cuota por hora)
            pedido["arranque"] = [actual.id_pieza]
            arranque = (actual.id_pieza, estacion, ajuste)
        try:
            respuesta = self._consultar(pedido, "piezas")
        except SinSitio:
            _log.warning("bajada de piezas: el sitio no contesta; se reintenta en %d s", _ESPERA_PEDIDO)
            return
        entradas = respuesta.get("piezas")
        if isinstance(entradas, list):
            self._aplicar([e for e in entradas if isinstance(e, dict)], por_id, estacion.nombre, generacion, arranque)
        else:
            # `sin_piezas` (el sitio no tiene almacenamiento) o algo que no se entiende: no se insiste enseguida
            for id in pedir:
                self._proximo[id] = ahora + _ESPERA_LIMITE

    def _arranca(self, actual: Pista, desde: float) -> bool:
        """Si vale arrancar en frío la pieza del tema actual: hay con qué tocarla y quedan más de 10 s del tema."""
        return (self._runtime is not None and self._al_corte is not None and actual.id_pieza is not None
                and actual.duracion - desde > _MIN_ARRANQUE and not self._en_disco(actual))

    def _aplicar(self, entradas: list[dict], por_id: dict[str, Pista], emisora: str, generacion: int,
                 arranque: tuple[str, Estacion, float] | None = None) -> None:
        """Lo que contestó el sitio (o empujó) por cada pieza: baja las listas y recuerda el resto. `arranque`: (id, emisora,
        ajuste del reloj) de la pieza que se pidió para arrancar en frío; solo esa se corta (el sitio ya contó su GET de
        más), las que llegan por un empuje se bajan enteras."""
        for e in entradas:
            id, estado = e.get("id"), e.get("estado")
            pista = por_id.get(id) if isinstance(id, str) else None
            if pista is None or not isinstance(estado, str):
                continue
            if estado == "lista":
                if not self._en_disco(pista):
                    # cada link entregado cuesta de la cuota por hora: una pieza que se baja y no sirve (la descarga falla o
                    # el Reproductor la descarta) espera el doble que la vez anterior, de 30 s hasta 10 min
                    entregas = self._entregas[id] = self._entregas.get(id, 0) + 1
                    self._proximo[id] = max(self._proximo.get(id, float("-inf")), self._monotonico()
                                            + min(_ESPERA_MAX, _ESPERA_PEDIDO * 2 ** (entregas - 1)))
                    if (arranque is not None and arranque[0] == id
                            and self._arrancar(pista, e.get("url"), e.get("tamano"), emisora, generacion, *arranque[1:])):
                        self._estados.pop(id, None)         # suena (o sonó) el corte: la pieza no entra en la caché
                    elif self._bajar_una(pista, e.get("url"), e.get("tamano"), emisora, generacion):
                        self._estados.pop(id, None)
                        try:
                            self._al_lista()
                        except Exception:
                            _log.exception("bajada de piezas: error al avisar que llegó una pieza")
                continue
            self._estados[id] = estado
            if estado in ("limite", "cortado"):
                self._proximo[id] = self._monotonico() + _ESPERA_LIMITE

    @staticmethod
    def _problema(url, tamano) -> str | None:
        """Por qué lo que anunció el sitio no sirve (para el log, sin el link); None si está bien."""
        if (not isinstance(url, str) or isinstance(tamano, bool) or not isinstance(tamano, int)
                or not 0 < tamano <= piezas.MAX_BYTES):
            return "el sitio mandó una pieza mal anunciada; se ignora"
        try:
            http = urllib.parse.urlsplit(url).scheme in ("http", "https")
        except ValueError:
            http = False
        return None if http else "el sitio mandó un link que no es http(s); se ignora"

    def _bajar_una(self, pista: Pista, url, tamano, emisora: str, generacion: int) -> bool:
        """Baja la pieza entera a un `.tmp`, verifica que pese lo anunciado y la renombra. Sin dejar restos."""
        problema = self._problema(url, tamano)
        if problema is not None:
            _log.warning("emisora %r: %s", emisora, problema)
            return False
        with self._lock:
            if self._generacion != generacion or self._parar.is_set():
                return False                           # ya no se sigue esa emisora: ni se abre la conexión
        destino = pista.ruta
        tmp = destino.with_name(destino.name + ".tmp")
        try:
            self._carpeta.mkdir(parents=True, exist_ok=True)
            total = 0
            with self._bajar(url, timeout=_TIMEOUT_BAJADA) as r, open(tmp, "wb") as f:
                while bloque := r.read(_BLOQUE):
                    total += len(bloque)
                    if total > tamano:
                        raise _ErrorBajada("la pieza es más grande de lo anunciado")
                    if self._parar.is_set():
                        raise _ErrorBajada("se está cerrando")
                    with self._lock:
                        if self._generacion != generacion:
                            raise _ErrorBajada("se dejó la emisora")
                    f.write(bloque)
            if total != tamano:
                raise _ErrorBajada(f"la pieza pesa {total} bytes y se anunciaron {tamano}")
            os.replace(tmp, destino)
            return True
        except Exception as e:
            _log.warning("emisora %r: no se pudo bajar una pieza (%s)", emisora, self._motivo(e))
            return False
        finally:
            tmp.unlink(missing_ok=True)

    # --- el arranque en frío ---

    def _segundo_de(self, estacion: Estacion, ajuste: float, pista: Pista) -> float | None:
        """El segundo de `pista` que marca la agenda ahora; None si ahora toca otro tema."""
        actual, desde = next(secuencia(estacion, self._reloj() + ajuste))
        return desde if actual.clave == pista.clave else None

    def _vigente(self, generacion: int) -> None:
        """`_Cancelada` si ya no se sigue la emisora o se está cerrando."""
        with self._lock:
            if self._generacion != generacion or self._parar.is_set():
                raise _Cancelada("se dejó la emisora o se está cerrando")

    def _pedir_rango(self, url: str, inicio: int, fin: int | None, tamano: int):
        """El GET de `bytes=inicio-fin` (hasta el final si `fin` es None) con la respuesta ya verificada: tiene que ser un
        206 que diga que son justo esos bytes de una pieza del tamaño anunciado. Hay que cerrarla (es un `with`)."""
        pedido = urllib.request.Request(url, headers={"Range": f"bytes={inicio}-{'' if fin is None else fin}"})
        respuesta = self._bajar(pedido, timeout=_TIMEOUT_BAJADA)
        try:
            contenido = _CONTENIDO.fullmatch(respuesta.headers.get("Content-Range") or "")
            if getattr(respuesta, "status", None) != 206 or contenido is None:
                raise _ErrorBajada("el sitio no atiende rangos")
            primero, ultimo, total = (int(g) for g in contenido.groups())
            esperado_ultimo = tamano - 1 if fin is None else min(fin, tamano - 1)
            if primero != inicio or ultimo != esperado_ultimo or total != tamano:
                raise _ErrorBajada("el rango que llegó no es el pedido")
        except BaseException:
            respuesta.close()
            raise
        return respuesta

    def _ubicar(self, datos: bytes, pre_skip: int, ahora: float, limite: int) -> tuple[int, float] | bool | None:
        """Mira lo recibido del resto de la pieza (`datos`, desde un byte cualquiera) y decide por dónde empezar a tocar:
        (byte donde empieza la página, segundo del tema en que arranca su audio) cuando ya llegó una página que termina
        después de `ahora` y otra anterior que da el segundo de inicio (que puede quedar después de `ahora` si la estimación
        se pasó un poco: el corte espera a la agenda); None si hace falta más; False si la estimación se pasó de largo (la
        primera página ya termina más de 15 s después de `ahora`) o no hay forma de ubicarse (se recibieron `limite` bytes
        sin dar con ella)."""
        raiz = ogg.sincronizar(datos)
        if raiz is None:
            return None if len(datos) < limite else False
        previa = None                    # (índice, segundo final) de la última página con paquete terminado
        todas = list(ogg.paginas(datos[raiz:]))
        for i, pagina in enumerate(todas):
            if pagina.granulo == -1:
                continue                 # ningún paquete termina en ella: no tiene segundo
            fin = ogg.segundo_final(pagina, pre_skip)
            if previa is None and fin > ahora + _PASADA:
                return False
            if previa is not None and fin > ahora:
                return raiz + todas[previa[0] + 1].inicio, previa[1]
            previa = (i, fin)
        return None if len(datos) < limite else False

    def _arrancar(self, pista: Pista, url, tamano, emisora: str, generacion: int, estacion: Estacion,
                  ajuste: float) -> bool:
        """El arranque en frío de la pieza del tema actual (ver la docstring del módulo). True si empezó a sonar un corte
        (la bajada de lo que falta sigue acá, sin entrar a la caché); False si no se pudo y hay que bajarla entera como
        siempre. Sin dejar restos ni nombrar el link en el log."""
        if self._problema(url, tamano) is not None:
            return False
        directorio = None
        corte = None
        try:
            self._vigente(generacion)
            segundo = self._segundo_de(estacion, ajuste, pista)
            if segundo is None or pista.duracion - segundo <= _MIN_ARRANQUE:
                raise _ErrorBajada("ya no hay tema por delante")
            # el encabezado se pide en paralelo con el resto: con una red lenta, cada GET tarda segundos en contestar
            encabezado = _EnHilo(self._leer_encabezado, url, tamano)
            objetivo = segundo + _ADELANTO
            margen = min(_MARGEN_VBR * tamano, _MARGEN_MAX * tamano / pista.duracion)
            desde = max(0, int(tamano * (objetivo / pista.duracion) - margen))     # las páginas del encabezado no se eligen
            if desde >= tamano:
                raise _ErrorBajada("el rango queda fuera de la pieza")
            self._runtime.mkdir(parents=True, exist_ok=True)
            directorio = Path(tempfile.mkdtemp(prefix="corte-", dir=self._runtime))      # privada (700): el temporal y el FIFO
            tmp = directorio / "resto.tmp"
            with self._pedir_rango(url, desde, None, tamano) as r, open(tmp, "wb", buffering=0) as f:
                cabecera, fin_cabecera, pre_skip = self._esperar_encabezado(encabezado, generacion)
                leer = getattr(r, "read1", None) or r.read
                recibido, esperado, recibidos = 0, tamano - desde, bytearray()
                while bloque := leer(_LECTURA):
                    recibido += len(bloque)
                    if recibido > esperado:
                        raise _ErrorBajada("la pieza es más grande de lo anunciado")
                    self._vigente(generacion)
                    f.write(bloque)
                    if corte is None:
                        recibidos += bloque
                        ahora = self._segundo_de(estacion, ajuste, pista)
                        ubicacion = (self._ubicar(bytes(recibidos), pre_skip, ahora, max(0, int(margen)) + _HOLGURA_UBICAR)
                                     if ahora is not None else False)
                        if ubicacion is False:
                            raise _ErrorBajada("el arranque estimado no sirve")
                        if ubicacion is not None:
                            corte = self._iniciar_corte(pista, directorio, cabecera[:fin_cabecera], *ubicacion, ahora)
                            recibidos = bytearray()
                    else:
                        if corte.abortar.is_set():
                            return True              # mpv dejó el corte (o se cambió de emisora): no se baja más
                        corte.nuevos.set()
                if corte is None:
                    raise _ErrorBajada("se acabó lo bajado sin llegar al segundo de la agenda")
                if recibido != esperado:
                    raise _ErrorBajada(f"la pieza pesa {recibido} bytes y se esperaban {esperado}")
                corte.terminado.set()
                corte.nuevos.set()
                self._entregas.pop(pista.id_pieza, None)      # se sirvió hasta el final: un resintonizado no espera de más
            return True
        except Exception as e:
            if corte is None:
                if not isinstance(e, _Cancelada):
                    _log.warning("emisora %r: no se pudo arrancar una pieza en frío (%s); se baja entera", emisora,
                                 self._motivo(e))
                return False
            corte.cortar()
            if not isinstance(e, _Cancelada):
                _log.warning("emisora %r: se cortó la bajada de una pieza que ya sonaba (%s)", emisora, self._motivo(e))
                self._avisar_corte_fallido(corte.pista, corte.fifo)
            return True
        finally:
            if corte is None and directorio is not None:
                shutil.rmtree(directorio, ignore_errors=True)    # con el corte en marcha es del alimentador, que lo borra

    def _leer_encabezado(self, url: str, tamano: int) -> bytes:
        """El primer GET del arranque: los primeros 16 KB de la pieza (una pieza más corta llega entera)."""
        with self._pedir_rango(url, 0, _ENCABEZADO - 1, tamano) as r:
            return r.read(_ENCABEZADO + 1)

    def _esperar_encabezado(self, encabezado: "_EnHilo", generacion: int) -> tuple[bytes, int, int]:
        """(lo recibido, dónde termina el encabezado, pre_skip), esperando el GET del encabezado si todavía no llegó."""
        cabecera = encabezado.resultado(lambda: self._vigente(generacion), _TIMEOUT_BAJADA)
        fin_cabecera = ogg.fin_encabezado(cabecera)
        if fin_cabecera is None or len(cabecera) > _ENCABEZADO:
            raise _ErrorBajada("no se encontró el encabezado de la pieza")
        return cabecera, fin_cabecera, ogg.pre_skip(cabecera)

    def _iniciar_corte(self, pista: Pista, directorio: Path, encabezado: bytes, desde: int, inicio: float,
                       ahora: float) -> _Corte:
        """Prepara el FIFO (en la carpeta privada del corte) y lanza el alimentador que se lo pasa a mpv. `ahora`: el segundo
        de la agenda; si el corte empieza después (la estimación se pasó un poco), el alimentador espera a que llegue."""
        corte = _Corte(pista, directorio, encabezado, desde, inicio,
                       self._monotonico() + max(0.0, pista.duracion - ahora), max(0.0, inicio - ahora))
        os.mkfifo(corte.fifo, 0o600)
        corte.hilo = threading.Thread(target=self._alimentar, args=(corte,), daemon=True, name="piezas-corte")
        with self._lock:
            anterior, self._corte = self._corte, corte
        if anterior is not None:
            anterior.cortar()
        corte.hilo.start()
        return corte

    def _avisar_corte_fallido(self, pista: Pista, fifo: Path) -> None:
        if self._al_corte_fallido is None:
            return
        try:
            self._al_corte_fallido(pista, fifo)
        except Exception:
            _log.exception("bajada de piezas: error al avisar que se cortó una pieza")

    def _alimentar(self, corte: _Corte) -> None:
        """El hilo `piezas-corte`: avisa que hay un corte, espera a que mpv abra el FIFO y le escribe el encabezado y, desde
        la página elegida, lo que va llegando del temporal. Al terminar (o fallar) cierra el FIFO y borra todo."""
        fd = None
        completo = False
        try:
            if corte.espera > 0 and corte.abortar.wait(corte.espera):
                return                             # se lo cortó antes de que la agenda llegara al corte
            self._al_corte(corte.pista, corte.fifo, corte.inicio)
            fd = self._abrir_fifo(corte.fifo, corte)
            if fd is None:
                if not corte.abortar.is_set():
                    _log.warning("emisora: mpv no abrió el corte de una pieza a tiempo")
                    corte.cortar()
                    self._avisar_corte_fallido(corte.pista, corte.fifo)
                return
            if not self._escribir(fd, corte.encabezado, corte):
                return
            with open(corte.tmp, "rb") as f:
                f.seek(corte.desde)
                while True:
                    terminado = corte.terminado.is_set()           # antes de leer: lo que se escribió ya está a la vista
                    datos = f.read(_BLOQUE)
                    if datos:
                        if not self._escribir(fd, datos, corte):
                            return
                        continue
                    if terminado:
                        completo = True            # le entregó todo a mpv: el corte sigue sonando hasta el final del tema
                        return
                    if corte.abortar.is_set():
                        return
                    corte.nuevos.wait(_SONDEO_CORTE)
                    corte.nuevos.clear()
        except BrokenPipeError:
            pass                                   # mpv dejó el FIFO (otra emisora, o se cerró): no es un error
        except Exception as e:
            _log.warning("emisora: falló el corte de una pieza (%s)", self._motivo(e))
            corte.cortar()
            self._avisar_corte_fallido(corte.pista, corte.fifo)
        finally:
            if completo:
                corte.abortar.set()
            else:
                corte.cortar()                     # la bajada del resto no sigue si nadie escucha
            if fd is not None:
                os.close(fd)
            shutil.rmtree(corte.directorio, ignore_errors=True)      # el temporal y el FIFO: nada queda del corte

    @staticmethod
    def _abrir_fifo(fifo: Path, corte: _Corte) -> int | None:
        """Abre el FIFO para escribir cuando mpv lo abra para leer (hasta 10 s; sin lector, `open` falla con ENXIO)."""
        limite = time.monotonic() + _ESPERA_FIFO
        while not corte.abortar.is_set() and time.monotonic() < limite:
            try:
                return os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
            except OSError as e:
                if e.errno != errno.ENXIO:
                    raise
            time.sleep(0.02)
        return None

    @staticmethod
    def _escribir(fd: int, datos: bytes, corte: _Corte) -> bool:
        """Escribe todo en el FIFO esperando a que mpv lea; False si hay que cortar antes. `BrokenPipeError` si mpv lo cerró."""
        vista = memoryview(datos)
        while vista:
            if corte.abortar.is_set():
                return False
            if not select.select([], [fd], [], 0.2)[1]:
                continue
            try:
                vista = vista[os.write(fd, vista):]
            except BlockingIOError:
                continue
        return True

    @staticmethod
    def _motivo(e: Exception) -> str:
        """Por qué falló, sin links (están firmados) ni rutas: el mensaje de lo propio, el código HTTP o el tipo del resto."""
        if isinstance(e, _ErrorBajada):
            return str(e)
        if isinstance(e, urllib.error.HTTPError):
            return f"HTTP {e.code}"
        return type(e).__name__

    def _limpiar(self, protegidas: set[Path]) -> None:
        """Borra lo que lleva más de 7 días en la caché y, si pasa del tope, lo más viejo (por `mtime`); nunca lo que suena
        ni lo que sigue."""
        try:
            limite = time.time() - _AÑEJA
            archivos = []
            for ruta in self._carpeta.glob("*.opus"):
                try:
                    st = ruta.stat()
                except OSError:
                    continue
                archivos.append((st.st_mtime, st.st_size, ruta))
            total = sum(a[1] for a in archivos)
            for mtime, tamano, ruta in sorted(archivos, key=lambda a: a[0]):
                if ruta in protegidas or (mtime > limite and total <= self._tope):
                    continue
                ruta.unlink(missing_ok=True)
                total -= tamano
        except OSError as e:
            _log.warning("no se pudo recortar la caché de piezas (%s)", type(e).__name__)
