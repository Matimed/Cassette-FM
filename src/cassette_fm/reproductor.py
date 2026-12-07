import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path

from cassette_fm.agenda import secuencia
from cassette_fm.biblioteca import Estacion, Pista
from cassette_fm.mpv import ErrorMpv

_log = logging.getLogger("cassette_fm")


class Reproductor:
    """Alimenta a mpv con la secuencia de la agenda: pista actual + `cola` siguientes."""

    MAX_FALLOS = 10   # errores de carga seguidos antes de darse por vencido
    PASO_RAMPA = 0.05   # segundos entre pasos de una rampa de volumen

    pista_actual: Pista | None = None
    al_cambiar_pista: Callable[[Pista, Estacion], None] | None = None
    al_fallar: Callable[[Estacion], None] | None = None   # no hay forma de seguir sonando en esa estación
    # solo en las emisoras de piezas (`fuente == "pieza"`): la pieza que toca ahora no está en disco y suena la estática
    esperando: bool = False

    def __init__(self, mpv, reloj: Callable[[], float] = time.time, cola: int = 2, ajuste_volumen_db: float = 0.0,
                 estatica: Path | None = None, pitido: Path | None = None,
                 ganancia_de: Callable[[Pista], float] | None = None):
        self._mpv = mpv
        self._ganancia_de = ganancia_de   # dB que se le suman a cada tema local al cargarlo (None: ninguno)
        self._estatica = estatica       # lo que suena mientras falta una pieza
        self._pitido = pitido           # lo que suena en vez de la estática si la emisora está fuera del aire
        self._fuera_del_aire = False
        self._ajuste = 0.0              # segundos que se suman al reloj (la hora del dueño de una emisora ajena)
        self._espera_id = 0
        self._pendiente: Pista | None = None   # la que la cola no pudo encolar porque su pieza falta
        self._espera: threading.Timer | None = None   # despierta a la estática cuando termina el tema que esperaba
        self._reloj = reloj
        self._cola = cola
        self._lock = threading.Lock()
        self._secuencia = None
        self._pistas: dict[int, Pista] = {}
        self._ids: deque[int] = deque()
        self._primero: int | None = None
        # los cortes de piezas en frío (ver `corte_listo`): id de la entrada -> segundo del tema en que arranca su audio
        # (mpv cuenta desde 0 lo que le llega por el FIFO); `_sonando` es la entrada que empezó a sonar
        self._desfases: dict[int, float] = {}
        self._fifos: dict[int, Path] = {}         # id de la entrada de un corte -> su FIFO (para saber de cuál avisan)
        self._sonando: int | None = None
        self._avisada = True
        self._estacion: Estacion | None = None
        self._volumen: int | None = None
        self._ganancia = 10 ** (ajuste_volumen_db / 60)    # nivel frente a la voz y Spotify; curva cúbica, como la de mpv
        self._factor = 1.0          # atenuación vigente (la voz baja la música)
        self._rampa = 0             # identifica la rampa en curso; una nueva invalida a la anterior
        self._fallos = 0
        self._fallidos: set[int] = set()   # ids de entradas que no cargaron
        self._generacion = mpv.generacion
        self._mpv.al_evento = self.manejar_evento
        self._mpv.al_perder = self._al_perder_mpv

    def asegurar(self) -> None:
        """Si mpv se relanzó, reaplica el volumen y vuelve a sintonizar la estación."""
        with self._lock:
            self._asegurar()

    def sintonizar(self, estacion: Estacion, ajuste_reloj: float = 0.0) -> None:
        with self._lock:
            self._asegurar(restaurar_estacion=False)
            self._estacion = estacion
            self._ajuste = ajuste_reloj
            self._fuera_del_aire = False        # como la radio: al sintonizar se olvida (la bajada lo vuelve a avisar)
            self._sintonizar(estacion)

    def reacomodar(self, estacion: Estacion, ajuste_reloj: float | None = None) -> None:
        """La emisora ajena que suena cambió de agenda o de catálogo (y, si viene, el ajuste de su reloj): vuelve a
        sintonizar con lo nuevo, salvo que lo que suena sea lo que corresponde y la emisora siga igual."""
        with self._lock:
            if self._estacion is None or self._estacion.nombre != estacion.nombre:
                return
            if ajuste_reloj is not None:
                self._ajuste = ajuste_reloj
            actual, desde = next(secuencia(estacion, self._reloj() + self._ajuste))
            real = self.posicion()
            sigue = (not self.esperando and self.pista_actual is not None and actual.clave == self.pista_actual.clave
                     and estacion.pistas == self._estacion.pistas and (real is None or abs(desde - real) <= 2.0))
            self._estacion = estacion
            if not sigue:
                self._asegurar(restaurar_estacion=False)
                self._sintonizar(estacion)

    def pieza_lista(self) -> None:
        """Llegó una pieza a la caché: si la actual esperaba, entra en el segundo de la agenda; si no, completa la cola."""
        with self._lock:
            if not self._es_pieza() or not self._mpv.vivo():
                return
            if self.esperando:
                self._sintonizar(self._estacion)
            elif self._secuencia is not None:
                while len(self._ids) < self._cola + 1 and self._encolar():
                    pass

    def corte_listo(self, pista: Pista, fifo: Path, inicio: float) -> None:
        """La bajada de piezas tiene un corte de `pista` (el tema de ahora, que no está en la caché) para tocar por `fifo`:
        encabezado y páginas desde un poco antes del segundo de la agenda, y `inicio` es el segundo del tema en que arranca
        ese audio. Si la actual esperaba con la estática (y sigue siendo la que corresponde), entra por el FIFO sin `start`
        (mpv lo cuenta desde 0: la posición real es `time-pos + inicio`) y se encola lo que sigue; si no, no se hace nada
        y el alimentador se cierra solo al no abrirse el FIFO."""
        with self._lock:
            if not self._es_pieza() or not self.esperando or not self._mpv.vivo():
                return
            secuencia_ = secuencia(self._estacion, self._reloj() + self._ajuste)
            actual, desde = next(secuencia_)
            if actual.clave != pista.clave:
                return
            try:
                resp = self._mpv.comando("loadfile", url=str(fifo), flags="replace")
            except ErrorMpv:
                # sigue esperando: se vuelve a poner la estática (mpv pudo haberla soltado) con su timer, y el alimentador se
                # cierra solo al no abrirse el FIFO
                _log.warning("no se pudo cargar el corte de una pieza en mpv")
                self._cancelar_espera()
                try:
                    self._esperar(actual, desde)
                except ErrorMpv:
                    pass
                return
            self._cancelar_espera()
            self._fallos = 0
            self._fallidos = set()
            self._secuencia = secuencia_
            self._olvidar_entradas()
            self._ids = deque()
            self._pendiente = None
            self.pista_actual = None
            self.esperando = False
            self._primero = resp["playlist_entry_id"]
            self._registrar(self._primero, actual)
            self._desfases[self._primero] = inicio
            self._fifos[self._primero] = Path(fifo)
            for _ in range(self._cola):
                if not self._encolar():
                    break

    def corte_fallido(self, pista: Pista, fifo: Path) -> None:
        """El corte de `pista` que tocaba por `fifo` se cortó antes de tiempo (la bajada falló o mpv no llegó a abrir el
        FIFO). Si es justo lo que suena, se vuelve a sintonizar: con la pieza fuera de la caché, la estática hasta que
        termine el tema. El aviso de un corte viejo (o que nunca llegó a tocarse) no resintoniza."""
        with self._lock:
            if (not self._es_pieza() or self.pista_actual is None or self.pista_actual.clave != pista.clave
                    or self._fifos.get(self._sonando) != Path(fifo)):
                return
            self._sintonizar(self._estacion)

    def _olvidar_entradas(self) -> None:
        self._pistas = {}
        self._desfases = {}
        self._fifos = {}
        self._sonando = None

    def _opciones(self, pista: Pista, **base: str) -> dict:
        """Las opciones por archivo del `loadfile` de `pista`: las de `base` y, si es un tema local con ganancia, un filtro
        de volumen que vale solo para ese archivo (mpv lo suelta al terminar: no se acumula ni alcanza a la estática o a la voz)."""
        opciones = dict(base)
        ganancia = 0.0
        if self._ganancia_de is not None and pista.fuente == "local":
            try:
                ganancia = float(self._ganancia_de(pista))
            except Exception:
                _log.warning("no se pudo pedir la ganancia de %s", pista.ruta, exc_info=True)
        if abs(ganancia) >= 0.05:
            opciones["af"] = f"lavfi=[volume={round(ganancia, 1):g}dB]"
        return opciones

    def _es_pieza(self) -> bool:
        return self._estacion is not None and self._estacion.fuente == "pieza"

    @staticmethod
    def _disponible(pista: Pista) -> bool:
        return pista.ruta is not None and pista.ruta.is_file()

    def _esperar(self, pista: Pista, desde: float) -> None:
        """La pieza de ahora no está: suena la estática (en bucle) hasta que `pieza_lista` avise o termine el tema que
        tenía que sonar (entonces se mira de nuevo: la del tema siguiente puede estar ya en la caché, sin que nada avise)."""
        self.esperando = True
        self._olvidar_entradas()
        self._ids = deque()
        self._primero = None
        self._pendiente = None
        self.pista_actual = None
        self._tocar_espera()
        self._espera = threading.Timer(max(0.2, pista.duracion - desde + 0.2), self._vencio_espera, args=(self._espera_id,))
        self._espera.daemon = True
        self._espera.start()

    def _tocar_espera(self) -> None:
        """Mientras falta la pieza: el pitido si la emisora está fuera del aire (su dueño no está: no va a llegar pronto),
        la estática si no (está por llegar); sin ninguno de los dos, nada."""
        clip = self._pitido if self._fuera_del_aire and self._pitido is not None else self._estatica
        if clip is not None:
            self._mpv.comando("loadfile", url=str(clip), flags="replace", options={"loop-file": "inf"})
        else:
            self._mpv.comando("stop")

    def fuera_del_aire(self, valor: bool) -> None:
        """La emisora de piezas que suena pasó a fuera del aire (o volvió): si está esperando una pieza, cambia la
        estática por el pitido (o al revés). Se olvida al cambiar de emisora."""
        with self._lock:
            valor = bool(valor) and self._es_pieza()
            if valor == self._fuera_del_aire:
                return
            self._fuera_del_aire = valor
            if self.esperando and self._mpv.vivo():
                self._tocar_espera()

    def _vencio_espera(self, espera_id: int) -> None:
        with self._lock:
            if espera_id != self._espera_id or not self.esperando or not self._es_pieza() or not self._mpv.vivo():
                return
            self._sintonizar(self._estacion)

    def _cancelar_espera(self) -> None:
        self._espera_id += 1
        if self._espera is not None:
            self._espera.cancel()
            self._espera = None

    def _sintonizar(self, estacion: Estacion) -> None:
        self._cancelar_espera()
        self._fallos = 0
        self._fallidos = set()
        self._secuencia = secuencia(estacion, self._reloj() + self._ajuste)
        self._olvidar_entradas()
        self._ids = deque()
        self._pendiente = None
        self.pista_actual = None
        pista, desde = next(self._secuencia)
        if estacion.fuente == "pieza" and not self._disponible(pista):
            self._esperar(pista, desde)
            return
        self.esperando = False
        resp = self._mpv.comando("loadfile", url=str(pista.ruta), flags="replace",
                                 options=self._opciones(pista, start=f"{desde:.3f}"))
        self._primero = resp["playlist_entry_id"]
        self._registrar(self._primero, pista)
        for _ in range(self._cola):
            if not self._encolar():
                break

    def detener(self) -> None:
        with self._lock:
            self._detener()

    def estatica(self, ruta) -> None:
        """Con una ruta: deja la emisora y toca ese clip en bucle (la estática mientras suena otra fuente);
        con None: la corta."""
        with self._lock:
            self._asegurar(restaurar_estacion=False)
            self._detener(parar=ruta is None)        # el loadfile con "replace" ya reemplaza lo que suena
            if ruta is not None:
                # el bucle es opción de ese archivo: un `loop-file` global dejaría a la emisora local
                # repitiendo su primer tema
                self._mpv.comando("loadfile", url=str(ruta), flags="replace", options={"loop-file": "inf"})

    def _detener(self, parar: bool = True) -> None:
        self._cancelar_espera()
        self._fuera_del_aire = False
        self._estacion = None
        self._secuencia = None
        self.esperando = False
        self._pendiente = None
        self._olvidar_entradas()
        self._ids = deque()
        self._primero = None
        self.pista_actual = None
        if parar:
            self._mpv.comando("stop")

    def posicion(self) -> float | None:
        """Segundo de la pista que suena; no relanza mpv si está caído. Un corte de una pieza en frío arranca en 0 para mpv:
        se le suma el segundo del tema en que empieza."""
        if self.pista_actual is None or not self._mpv.vivo():
            return None
        try:
            tiempo = self._mpv.comando("get_property", "time-pos")
        except ErrorMpv:
            return None
        if tiempo is None:
            return None
        return tiempo + self._desfases.get(self._sonando, 0.0)

    def volumen(self, valor: int) -> int:
        valor = max(0, min(100, int(valor)))
        with self._lock:
            self._asegurar()
            self._volumen = valor
            self._aplicar_volumen()
        return valor

    def atenuar(self, factor: float, segundos: float = 0.0) -> None:
        """Lleva el volumen efectivo a `volumen_usuario * factor`, con una rampa lineal de `segundos`.

        Una rampa nueva reemplaza a la que esté en curso, partiendo del valor actual."""
        with self._lock:
            self._rampa += 1
            token, inicio = self._rampa, self._factor
            if segundos <= 0 or inicio == factor:
                self._factor = factor
                self._asegurar()
                self._aplicar_volumen()
                return
        threading.Thread(target=self._correr_rampa, args=(token, inicio, factor, segundos),
                         daemon=True, name="mpv-rampa").start()

    def _correr_rampa(self, token: int, inicio: float, fin: float, segundos: float) -> None:
        t0 = time.monotonic()
        while True:
            avance = (time.monotonic() - t0) / segundos
            ultimo = avance >= 1
            with self._lock:
                if token != self._rampa:
                    return
                if not self._mpv.vivo():
                    # mpv se cerró o se cayó: no se lo relanza desde acá (ya lo hará `_asegurar`) y el factor
                    # queda en su destino, no en un valor intermedio
                    self._factor = fin
                    return
                self._factor = fin if ultimo else inicio + (fin - inicio) * avance
                try:
                    self._aplicar_volumen()
                except ErrorMpv:
                    _log.warning("no se pudo aplicar la rampa de volumen")
                    self._factor = fin
                    return
            if ultimo:
                return
            time.sleep(self.PASO_RAMPA)

    def _aplicar_volumen(self) -> None:
        if self._volumen is not None:
            self._mpv.comando("set_property", "volume", self._volumen * self._factor * self._ganancia)

    def manejar_evento(self, evento: dict) -> None:
        avisar = None
        fallo = None
        with self._lock:
            tipo = evento.get("event")
            if tipo == "start-file":
                id_ = evento.get("playlist_entry_id")
                if id_ not in self._pistas:
                    return
                self.pista_actual = self._pistas[id_]
                self._sonando = id_
                self._avisada = False
                if self._primero is not None and id_ == self._primero:
                    self._primero = None
                else:
                    self._mpv.comando("playlist-remove", 0)
                    viejo = self._ids.popleft()
                    self._pistas.pop(viejo, None)
                    self._desfases.pop(viejo, None)
                    self._fifos.pop(viejo, None)
                    self._encolar()
            elif tipo == "file-loaded":
                self._fallos = 0
                if self.pista_actual and not self._avisada:
                    self._avisada = True
                    avisar = (self.pista_actual, self._estacion)
            elif tipo == "idle" and self._estacion is not None:
                # mpv se quedó sin playlist: si todos los temas encolados fallan, recorre la lista
                # más rápido de lo que la rotamos. Se confirma con mpv para no confundirlo con el
                # `idle` del arranque de un mpv recién relanzado.
                try:
                    ocioso = self._mpv.comando("get_property", "idle-active")
                except ErrorMpv:
                    ocioso = False
                if ocioso and self._es_pieza():
                    # la cola quedó cortada en una pieza que faltaba y se terminó lo que había: no es una falla.
                    # Con la estática ya sonando, el `idle` no dice nada nuevo.
                    if not self.esperando:
                        self._sintonizar(self._estacion)
                elif ocioso and not self._reanudar():
                    _log.error("mpv se quedó sin temas que reproducir en %r: se detiene",
                               self._estacion.nombre)
                    fallo = self._estacion
                    self._detener()
            elif (tipo == "end-file" and evento.get("reason") == "error"
                  and evento.get("playlist_entry_id") in self._pistas):
                if self._es_pieza():
                    self._pieza_rota(self._pistas[evento["playlist_entry_id"]])
                else:
                    self._fallos += 1
                    self._fallidos.add(evento["playlist_entry_id"])
                    if self._fallos >= self.MAX_FALLOS:
                        _log.error("%d errores de carga seguidos en %r: se detiene la reproducción",
                                   self._fallos, self._estacion.nombre if self._estacion else None)
                        fallo = self._estacion
                        self._detener()
        if avisar is not None and self.al_cambiar_pista is not None:
            self.al_cambiar_pista(*avisar)
        if fallo is not None and self.al_fallar is not None:
            self.al_fallar(fallo)

    def _pieza_rota(self, pista: Pista) -> None:
        """Una pieza que no carga (la sacó la limpieza de la caché, o llegó rota) nunca apaga la emisora ni llega a
        `al_fallar`: se descarta (el oyente la baja otra vez) y se sigue con lo que corresponda ahora, o con la estática."""
        _log.warning("una pieza de %r no se pudo reproducir: se descarta", self._estacion.nombre)
        if pista.fuente == "pieza" and pista.ruta is not None:     # nunca un archivo de música del usuario
            pista.ruta.unlink(missing_ok=True)
        self._sintonizar(self._estacion)

    def _reanudar(self) -> bool:
        """mpv quedó ocioso pero puede haber temas encolados que sí cargan (el primero falló antes
        de que llegaran los `append`): arranca el primero sano. False si no queda ninguno."""
        try:
            lista = self._mpv.comando("get_property", "playlist") or []
        except ErrorMpv:
            return False
        for indice, entrada in enumerate(lista):
            id_ = entrada.get("id")
            if id_ in self._pistas and id_ not in self._fallidos:
                self._mpv.comando("playlist-play-index", indice)
                return True
        return False

    def _asegurar(self, restaurar_estacion: bool = True) -> None:
        self._mpv.asegurar()
        if self._mpv.generacion == self._generacion:
            return
        self._generacion = self._mpv.generacion
        self._aplicar_volumen()
        if restaurar_estacion and self._estacion is not None:
            self._sintonizar(self._estacion)

    def _al_perder_mpv(self) -> None:
        threading.Thread(target=self.asegurar, daemon=True, name="mpv-restaurar").start()

    def _registrar(self, id_: int, pista: Pista) -> None:
        self._pistas[id_] = pista
        self._ids.append(id_)

    def _encolar(self) -> bool:
        """Encola el tema siguiente. False si es de una emisora de piezas y su pieza falta: la cola queda cortada ahí
        (`pieza_lista` la retoma)."""
        pista = self._pendiente
        if pista is None:
            pista, _ = next(self._secuencia)
        if self._es_pieza() and not self._disponible(pista):
            self._pendiente = pista
            return False
        self._pendiente = None
        opciones = self._opciones(pista)
        extra = {"options": opciones} if opciones else {}
        resp = self._mpv.comando("loadfile", url=str(pista.ruta), flags="append", **extra)
        self._registrar(resp["playlist_entry_id"], pista)
        return True
