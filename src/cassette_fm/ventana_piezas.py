"""La ventana del dueño: mientras otra PC escucha una emisora de carpeta de esta, la PC mantiene en el almacenamiento del
sitio las piezas (los temas recodificados) del tema que suena y los que siguen en la agenda.

El sitio no calcula la agenda: la calcula esta PC (`agenda.secuencia`), la misma que usa el oyente. Un hilo (`piezas-ventana`)
hace todo el trabajo lento (consultar al sitio, recodificar, subir); `al_oyentes` y los avisos de la radio solo lo
despiertan, porque se llaman desde el hilo del control del puente o de la radio y no pueden esperar nada.

Lo único que sale hacia el sitio son ids de tema, tamaños y la subida del audio al link firmado: nunca una ruta ni un
nombre de archivo, y el log nombra la emisora, no el archivo."""
import logging
import threading
import time
from collections.abc import Callable, Iterable
from itertools import islice
from pathlib import Path

from cassette_fm import piezas
from cassette_fm.agenda import secuencia, transiciones
from cassette_fm.ajenas import SinSitio
from cassette_fm.subida_piezas import ErrorPieza, recodificar, subir

_log = logging.getLogger("cassette_fm")

_POR_CONSULTA = 100          # ids por `consultar_piezas`: lo máximo que acepta el sitio
_LISTA_VALE = 900.0          # s que se da por buena una pieza ya subida antes de volver a preguntarle al sitio
_ROTO_VALE = 1800.0          # s que un tema que no se pudo recodificar se deja en paz
_REINTENTO = 60.0            # s que un tema que el sitio no dejó subir se deja en paz (evita girar en falso)
_REINTENTOS = 3              # veces que se reintenta el tema que suena si su subida falló, por tema y por corte
_SIN_SITIO = 15.0            # s hasta reintentar cuando el control con el sitio está caído
_SIN_PIEZAS = 300.0          # s hasta reintentar cuando el sitio dice que no tiene almacenamiento
_HOLGURA = 0.2               # s de más al esperar un corte, para despertar ya del otro lado


def _motivo(e: Exception) -> str:
    """Por qué falló algo, para el log: el mensaje de un `ErrorPieza` (ya sin rutas ni links) o solo el tipo del resto (un
    `OSError` trae la ruta del archivo en su texto)."""
    return str(e) if isinstance(e, ErrorPieza) else type(e).__name__


class VentanaPiezas:
    """`radio`: las emisoras propias (`estaciones()`, `publicada(nombre)`, `escuchar_cambios(f)`). `consultar(mensaje,
    respuesta)`: `PuenteSitio.consultar`. `secreto`: el de los ids de los temas. `carpeta`: donde se recodifica (se
    vacía al iniciar). `ventana`: cuántos temas por delante; `kbps`: tope de velocidad de la subida. `ganancia_de(ruta)`:
    los dB de normalización del tema, que van en su pieza (None: sin normalizar)."""

    def __init__(self, radio, consultar: Callable[..., dict], secreto: bytes, carpeta: Path, ventana: int, kbps: int,
                 recodificar=recodificar, subir=subir, reloj: Callable[[], float] = time.time):
        self._radio = radio
        self._consultar = consultar
        self._secreto = secreto
        self._carpeta = Path(carpeta)
        self._ventana = ventana
        self._kbps = kbps
        self._recodificar = recodificar
        self._subir = subir
        self.ganancia_de: Callable[[Path], float] | None = None
        self._reloj = reloj
        self._lock = threading.Lock()
        self._oyentes: frozenset[str] = frozenset()
        self._cambio = False                       # cambiaron los oyentes desde que arrancó la pasada (bajo `_lock`)
        self._olvidar = False                      # se quedó sin oyentes: lo que se dio por subido se vuelve a preguntar
        self._despertar = threading.Event()
        self._parar = threading.Event()
        self._hilo: threading.Thread | None = None
        # solo el hilo de la ventana (o quien llame a `trabajar`, en los tests) toca lo que sigue
        self._listas: dict[str, float] = {}        # id -> hasta cuándo se da por subido
        self._quietos: dict[str, float] = {}       # id -> hasta cuándo no se intenta
        self._pausa_hasta = 0.0                    # sin lugar o sin firmar: no se vuelve a intentar antes del próximo corte
        self._avisado: set[str] = set()
        self._fallos: dict[tuple[str, float], int] = {}   # (id, corte) -> fallos transitorios (no los de "no recodifica")

    # --- ciclo de vida ---

    def iniciar(self) -> None:
        self._carpeta.mkdir(parents=True, exist_ok=True)
        for resto in self._carpeta.iterdir():
            if (resto.is_file() or resto.is_symlink()) and resto.name.endswith((".opus", ".opus.tmp", ".opus.src")):
                resto.unlink(missing_ok=True)
        self._radio.escuchar_cambios(self._despertar.set)     # un rescan o un cambio de tema: se revisa la ventana
        self._hilo = threading.Thread(target=self._bucle, daemon=True, name="piezas-ventana")
        self._hilo.start()

    def cerrar(self) -> None:
        self._parar.set()
        self._despertar.set()
        if self._hilo is not None:
            self._hilo.join(timeout=2.0)

    def al_oyentes(self, nombres: Iterable[str]) -> None:
        """Las emisoras propias que otra PC está escuchando (lo manda el sitio cada vez que cambia). No espera nada."""
        nombres = frozenset(nombres)
        with self._lock:
            if nombres == self._oyentes:
                return
            self._oyentes, self._cambio = nombres, True
            if not nombres:
                # también es lo que llega cuando se corta el control: el sitio pudo reiniciarse sin su índice
                self._olvidar = True
        self._despertar.set()

    # --- el hilo ---

    def _bucle(self) -> None:
        while not self._parar.is_set():
            self._despertar.clear()
            try:
                espera = self.trabajar()
            except Exception:
                _log.exception("ventana de piezas: error inesperado; se reintenta en 30 s")
                espera = 30.0
            if self._parar.is_set():
                return
            self._despertar.wait(espera)               # None: hasta que cambien los oyentes o la radio

    def _dormir(self, segundos: float) -> None:
        """La espera del tope de velocidad al subir: se corta si se está cerrando."""
        if self._parar.wait(segundos):
            raise ErrorPieza("la ventana se está cerrando")

    # --- una pasada ---

    def trabajar(self) -> float | None:
        """Una pasada: lo que falta subir de la ventana de cada emisora con oyentes. Devuelve en cuántos segundos hay que
        volver a llamarla (0: ya), o None si no hay nada que hacer hasta que cambien los oyentes."""
        ahora = self._reloj()
        with self._lock:
            oyentes, self._cambio = self._oyentes, False
            olvidar, self._olvidar = self._olvidar, False
        if olvidar:
            self._listas = {}
        candidatas = [e for e in self._radio.estaciones()
                      if e.nombre in oyentes and e.fuente == "carpeta" and e.publicar and e.pistas]
        emisoras = [e for e in candidatas if self._radio.publicada(e.nombre)]
        if not emisoras:
            # con oyentes pero todavía sin publicar (el aviso del sitio puede llegar antes que la cadena de esta PC, y
            # publicarla no despierta a la radio): se vuelve a mirar en un rato, en vez de esperar un cambio que no viene
            return _SIN_SITIO if candidatas else None
        corte = min(inicio for e in emisoras for _, inicio in islice(transiciones(e, ahora), 1))
        if ahora < self._pausa_hasta:
            return self._pausa_hasta - ahora + _HOLGURA
        try:
            if not self._pasada(emisoras, ahora, corte):
                return 0.0
        except SinSitio:
            _log.warning("ventana de piezas: el sitio no contesta; se reintenta en %d s", _SIN_SITIO)
            return _SIN_SITIO
        if self._parar.is_set():
            return None
        if self._reloj() < self._pausa_hasta:
            return self._pausa_hasta - self._reloj() + _HOLGURA
        espera = max(_HOLGURA, corte - self._reloj() + _HOLGURA)
        reintento = self._espera_de_reintento(emisoras, corte)
        return espera if reintento is None else min(espera, reintento)

    def _espera_de_reintento(self, emisoras, corte: float) -> float | None:
        """En cuántos segundos hay que volver por un tema que suena ahora (posición 0 de una emisora con oyentes), cuya
        subida falló por algo pasajero y espera a que venza su quietud: si no, la ventana dormiría hasta el próximo corte y
        el oyente tendría estática todo el tema. A lo sumo `_REINTENTOS` veces por tema y por corte. None si no hay."""
        ahora = self._reloj()
        self._fallos = {k: n for k, n in self._fallos.items() if k[1] == corte}      # lo de un corte anterior ya no vale
        esperas = []
        for e in emisoras:
            for pista, _ in islice(secuencia(e, ahora), 1):
                if pista.ruta is None or not piezas.publicable(pista.duracion):
                    continue
                id = piezas.id_de(self._secreto, pista.ruta)
                vence = self._quietos.get(id, 0.0)
                if vence > ahora and id not in self._listas and 1 <= self._fallos.get((id, corte), 0) <= _REINTENTOS:
                    esperas.append(vence - ahora + _HOLGURA)
        return min(esperas) if esperas else None

    def _fallo(self, id: str, corte: float) -> None:
        """Anota un fallo pasajero de la subida de `id` (el sitio no contestó, no la dejó subir o no la pudo verificar)."""
        self._fallos[(id, corte)] = self._fallos.get((id, corte), 0) + 1

    def _plan(self, emisoras, ahora: float) -> list[tuple[str, Path, str]]:
        """(emisora, ruta, id) de lo que hay que tener subido, en orden de trabajo: la posición 0 de cada emisora, después
        la 1 de cada una, etc. Sin repetir ids ni temas que no se suben (los de más de `MAX_DURACION`)."""
        puestos = []
        for orden, e in enumerate(emisoras):
            for posicion, (pista, _) in enumerate(islice(secuencia(e, ahora), self._ventana)):
                if pista.ruta is not None and piezas.publicable(pista.duracion):
                    puestos.append((posicion, orden, e.nombre, pista.ruta, piezas.id_de(self._secreto, pista.ruta)))
        puestos.sort(key=lambda p: p[:2])
        vistos, plan = set(), []
        for _, _, nombre, ruta, id in puestos:
            if id not in vistos:
                vistos.add(id)
                plan.append((nombre, ruta, id))
        return plan

    def _faltan(self, plan, ahora: float) -> list[tuple[str, Path, str]]:
        """Lo del plan que el sitio no tiene (se le pregunta por lo que no se sabe de antes, de a 100 ids)."""
        self._listas = {i: v for i, v in self._listas.items() if v > ahora}
        self._quietos = {i: v for i, v in self._quietos.items() if v > ahora}
        dudosos = [id for _, _, id in plan if id not in self._listas and id not in self._quietos]
        faltan = set()
        for i in range(0, len(dudosos), _POR_CONSULTA):
            lote = dudosos[i:i + _POR_CONSULTA]
            respuesta = self._consultar({"tipo": "consultar_piezas", "ids": lote}, "piezas_estado")
            estados = respuesta.get("estados")
            if not isinstance(estados, dict):
                self._sin_piezas(ahora)
                return []
            for id in lote:
                estado = estados.get(id)
                if estado == "lista":
                    self._listas[id] = ahora + _LISTA_VALE
                elif estado in ("falta", "reservada"):
                    # `reservada`: esta PC sube de a una, así que es una subida suya que falló o que cortó un reinicio;
                    # el sitio le da otro link sobre la misma reserva
                    faltan.add(id)
        return [p for p in plan if p[2] in faltan]

    def _pasada(self, emisoras, ahora: float, corte: float) -> bool:
        """False si hay que rehacer el plan sin esperar (cambiaron los oyentes o pasó un corte mientras se trabajaba)."""
        for nombre, ruta, id in self._faltan(self._plan(emisoras, ahora), ahora):
            if self._parar.is_set():
                return True
            with self._lock:
                cambio = self._cambio
            if cambio or self._reloj() >= corte:
                return False
            if self._subir_una(nombre, ruta, id, corte) == "pausa":
                return True
        return True

    def _ganancia(self, ruta: Path) -> float:
        if self.ganancia_de is None:
            return 0.0
        try:
            return float(self.ganancia_de(ruta))
        except Exception:
            _log.warning("no se pudo pedir la ganancia de un tema: su pieza sale sin normalizar", exc_info=True)
            return 0.0

    def _subir_una(self, nombre: str, ruta: Path, id: str, corte: float) -> str | None:
        """Recodifica, reserva y sube un tema. "pausa" si el sitio no tiene lugar ni firma (se espera al próximo corte)."""
        destino = self._carpeta / f"{id}.opus"
        try:
            try:
                self._carpeta.mkdir(parents=True, exist_ok=True)
                tamano = self._recodificar(ruta, destino, parar=self._parar, ganancia_db=self._ganancia(ruta))
            except (ErrorPieza, OSError) as e:
                if self._parar.is_set():
                    return None
                _log.warning("emisora %r: un tema no se pudo recodificar y se saltea (%s)", nombre, _motivo(e))
                self._quietos[id] = self._reloj() + _ROTO_VALE
                return None
            if self._parar.is_set():
                return None
            try:
                reserva = self._consultar({"tipo": "reservar_pieza", "pieza": id, "tamano": tamano}, "reserva")
            except SinSitio:
                # si el sitio no contesta justo a esta pieza (ignora la reserva), reintentar en 15 s la recodificaría
                # para siempre y trabaría el resto de la ventana: se la deja en paz un rato
                self._quietos[id] = self._reloj() + _REINTENTO
                self._fallo(id, corte)
                raise
            estado = reserva.get("estado")
            if estado == "sin_lugar" or estado == "cortado":
                self._pausa_hasta = corte
                if estado not in self._avisado:
                    self._avisado.add(estado)
                    _log.warning("el sitio no tiene lugar para más piezas: las emisoras MP3 esperan al próximo corte"
                                 if estado == "sin_lugar" else
                                 "el sitio dejó de firmar piezas (tope del plan gratuito): las emisoras MP3 esperan")
                return "pausa"
            if estado == "sin_piezas":
                self._sin_piezas(self._reloj())
                return "pausa"
            self._quietos[id] = self._reloj() + _REINTENTO         # si algo sale mal, no se insiste enseguida
            if estado != "subila":
                if estado != "ya_esta":
                    _log.warning("emisora %r: el sitio contestó algo inesperado a una reserva; se saltea", nombre)
                    self._fallo(id, corte)
                return None
            self._avisado.clear()
            try:
                self._subir(str(reserva["url"]), dict(reserva["encabezados"]), destino, self._kbps, dormir=self._dormir)
            except (ErrorPieza, OSError, KeyError, TypeError, ValueError) as e:
                if not self._parar.is_set():
                    _log.warning("emisora %r: un tema no se pudo subir y se saltea (%s)", nombre, _motivo(e))
                    self._fallo(id, corte)
                return None
            if self._consultar({"tipo": "pieza_subida", "pieza": id}, "pieza_verificada").get("ok") is True:
                self._listas[id] = self._reloj() + _LISTA_VALE
                self._quietos.pop(id, None)
            else:
                _log.warning("emisora %r: el sitio no pudo verificar una pieza subida", nombre)
                self._fallo(id, corte)
            return None
        finally:
            destino.unlink(missing_ok=True)
            destino.with_name(destino.name + ".tmp").unlink(missing_ok=True)

    def _sin_piezas(self, ahora: float) -> None:
        self._pausa_hasta = ahora + _SIN_PIEZAS
        if "sin_piezas" not in self._avisado:
            self._avisado.add("sin_piezas")
            _log.warning("el sitio no tiene almacenamiento de piezas: las emisoras de carpetas no se suben")
