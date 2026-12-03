"""La bajada del oyente: mientras suena una emisora MP3 de otra cadena, esta PC mantiene en una caché local las piezas (los
temas recodificados que el dueño subió al almacenamiento del sitio) del tema que suena y los dos que siguen, y avisa
cuándo la emisora está fuera del aire (el dueño no está, o el sitio no firma más links: `limite`, `cortado`).

El sitio firma links de bajada de 120 s y cuenta cuántos entrega por hora; no hay empuje cuando el dueño vuelve si el sitio
contestó `fuera_del_aire`, así que esta clase reintenta sola: cada 30 s por pieza mientras la emisora siga sintonizada (y
cada 5 min si el sitio dice `limite` o `cortado`). Un hilo (`piezas-bajada`) hace todo el trabajo; `seguir`, `dejar` y
`al_empuje` solo lo despiertan, porque los llaman la radio y el control del puente y no pueden esperar nada.

Lo bajado se verifica por tamaño antes de renombrarlo a su nombre final, y nunca queda un `.tmp`. Los links están firmados:
el log no los nombra."""
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from itertools import islice
from pathlib import Path

from cassette_fm import piezas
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


class BajadaPiezas:
    """`consultar(mensaje, respuesta)`: `PuenteSitio.consultar`. `carpeta`: la caché de piezas; `tope_bytes`: lo que puede
    pesar. `al_lista()`: llegó una pieza; `al_fuera_del_aire(bool)`: la pieza del tema actual falta y el dueño no está
    (True), o llegó o se dejó la emisora (False). `reloj`: la hora de esta PC; `monotonico`: la de los reintentos."""

    def __init__(self, consultar: Callable[..., dict], carpeta: Path, tope_bytes: int, al_lista: Callable[[], None],
                 al_fuera_del_aire: Callable[[bool], None], bajar=None,
                 reloj: Callable[[], float] = time.time, monotonico: Callable[[], float] = time.monotonic):
        self._consultar = consultar
        self._carpeta = Path(carpeta)
        self._tope = tope_bytes
        self._al_lista = al_lista
        self._al_fuera_del_aire = al_fuera_del_aire
        self._bajar = bajar if bajar is not None else _abridor().open
        self._reloj = reloj
        self._monotonico = monotonico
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
        self._limpiar(set())             # lo que quedó de otra sesión (o de otro tope) no espera a que se siga una emisora
        self._hilo = threading.Thread(target=self._bucle, daemon=True, name="piezas-bajada")
        self._hilo.start()

    def cerrar(self) -> None:
        self._parar.set()
        self._despertar.set()
        if self._hilo is not None:
            self._hilo.join(timeout=2.0)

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
        self._aplicar(empujes, por_id, estacion.nombre, generacion)
        ahora = self._monotonico()
        for p in necesarias:      # una pieza que sigue en la caché pasado su retroceso sirvió: el próximo fallo vuelve a empezar
            if self._entregas.get(p.id_pieza) and self._en_disco(p) and self._proximo.get(p.id_pieza, ahora) <= ahora:
                del self._entregas[p.id_pieza]
        pedir = [p.id_pieza for p in necesarias
                 if not self._en_disco(p) and self._proximo.get(p.id_pieza, float("-inf")) <= ahora][:_MAX_PEDIDO]
        if pedir:
            for id in pedir:
                self._proximo[id] = ahora + _ESPERA_PEDIDO
            try:
                respuesta = self._consultar({"tipo": "pedir_piezas", "usuario": usuario, "emisora": estacion.nombre,
                                             "ids": pedir}, "piezas")
            except SinSitio:
                _log.warning("bajada de piezas: el sitio no contesta; se reintenta en %d s", _ESPERA_PEDIDO)
            else:
                entradas = respuesta.get("piezas")
                if isinstance(entradas, list):
                    self._aplicar([e for e in entradas if isinstance(e, dict)], por_id, estacion.nombre, generacion)
                else:
                    # `sin_piezas` (el sitio no tiene almacenamiento) o algo que no se entiende: no se insiste enseguida
                    for id in pedir:
                        self._proximo[id] = ahora + _ESPERA_LIMITE
        with self._lock:
            sigue = self._generacion == generacion
        if not sigue:
            return 0.0                                   # cambió la emisora mientras se trabajaba: otra pasada, con lo nuevo
        fuera = (actual.id_pieza in por_id and not self._en_disco(actual)
                 and self._estados.get(actual.id_pieza) in _SIN_AUDIO)
        self._avisar_fuera(fuera)
        self._limpiar({p.ruta for p in necesarias if p.ruta is not None} | ({actual.ruta} if actual.ruta else set()))
        faltan = [p for p in necesarias if not self._en_disco(p)]
        if faltan:
            ahora = self._monotonico()
            return max(_HOLGURA, min(self._proximo.get(p.id_pieza, ahora) for p in faltan) - ahora)
        return max(_HOLGURA, min(_MAX_ESPERA, _SONDEO, actual.duracion - desde + _HOLGURA))

    def _aplicar(self, entradas: list[dict], por_id: dict[str, Pista], emisora: str, generacion: int) -> None:
        """Lo que contestó el sitio (o empujó) por cada pieza: baja las listas y recuerda el resto."""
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
                    if self._bajar_una(pista, e.get("url"), e.get("tamano"), emisora, generacion):
                        self._estados.pop(id, None)
                        try:
                            self._al_lista()
                        except Exception:
                            _log.exception("bajada de piezas: error al avisar que llegó una pieza")
                continue
            self._estados[id] = estado
            if estado in ("limite", "cortado"):
                self._proximo[id] = self._monotonico() + _ESPERA_LIMITE

    def _bajar_una(self, pista: Pista, url, tamano, emisora: str, generacion: int) -> bool:
        """Baja la pieza entera a un `.tmp`, verifica que pese lo anunciado y la renombra. Sin dejar restos."""
        if (not isinstance(url, str) or isinstance(tamano, bool) or not isinstance(tamano, int)
                or not 0 < tamano <= piezas.MAX_BYTES):
            _log.warning("emisora %r: el sitio mandó una pieza mal anunciada; se ignora", emisora)
            return False
        with self._lock:
            if self._generacion != generacion or self._parar.is_set():
                return False                           # ya no se sigue esa emisora: ni se abre la conexión
        try:
            http = urllib.parse.urlsplit(url).scheme in ("http", "https")
        except ValueError:
            http = False
        if not http:
            _log.warning("emisora %r: el sitio mandó un link que no es http(s); se ignora", emisora)
            return False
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
