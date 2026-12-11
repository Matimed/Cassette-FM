import logging
import math
import threading
import time
from collections.abc import Callable

from cassette_fm.biblioteca import Pista
from cassette_fm.config import ConfigDJ
from cassette_fm.intervenciones import Intervencion, RegistroIntervenciones

_log = logging.getLogger("cassette_fm")


class Locutor:
    """Reproduce la voz del DJ en un segundo mpv y baja la música mientras habla.

    La voz se dispara por el inicio REAL de un tema (`pista_iniciada`): el del tema destino si la voz empieza después
    del corte, o el del tema de origen si empieza antes (con el desfase medido en ese arranque). El reloj solo sirve
    para entrar a mitad de frase cuando se sintoniza con la ventana ya abierta (`al_sintonizar`)."""

    def __init__(self, voz, musica, registro: RegistroIntervenciones,
                 configuracion: Callable[[str], ConfigDJ], reloj: Callable[[], float] = time.time):
        self._voz = voz
        self._musica = musica
        self._registro = registro
        self._configuracion = configuracion
        self._reloj = reloj
        self._lock = threading.Lock()
        self._sintonizada: str | None = None
        self._reproducidas: set[str] = set()     # ids ya reproducidos en esta sintonía
        self._sonadas: set[str] = set()          # ids que alguna vez sonaron (para avisar de las que vencen mudas)
        self._sesion = 0                         # invalida temporizadores de sintonías anteriores
        self._volumen: int | None = None
        self._hablando = False
        self._muteado = False                    # no dispara ninguna voz (el registro y las agendas siguen su curso)
        self._entrada: int | None = None         # id de la entrada de mpv que está sonando
        self._cfg_actual: ConfigDJ | None = None
        self._estacion_voz: str | None = None    # estación de la intervención que suena
        self._anclajes: list[tuple[threading.Timer, Intervencion]] = []   # las que esperan su momento para hablar
        self._actual: tuple[str, float] | None = None   # (clave del tema que suena, desfase medido al empezar)
        self._en_voz: Intervencion | None = None    # la que está sonando
        self._voz_id = 0
        self._t_seguridad: threading.Timer | None = None
        voz.al_evento = self._evento_voz

    @property
    def hablando(self) -> bool:
        return self._hablando

    @property
    def muteado(self) -> bool:
        return self._muteado

    def silenciar(self, muteado: bool) -> None:
        """Mutear es no oír las voces en esta PC: no se dispara ninguna (ni se toca el volumen de la música), pero siguen
        registrándose y agendándose (al desmutear vuelve a hablar en la siguiente). Si está hablando, corta la voz y devuelve
        la música."""
        with self._lock:
            self._muteado = bool(muteado)
            if self._muteado:
                self._cortar()

    def registrar(self, i: Intervencion) -> None:
        cfg = self._configuracion(i.estacion)
        if not (isinstance(i.duracion, (int, float)) and not isinstance(i.duracion, bool)
                and math.isfinite(i.duracion) and i.duracion > 0):
            raise ValueError(f"la duración del clip no es válida: {i.duracion!r}")
        if i.duracion > cfg.duracion_maxima_segundos:
            raise ValueError(f"el clip dura {i.duracion:.1f} s y el máximo es "
                             f"{cfg.duracion_maxima_segundos:g} s")
        with self._lock:
            self._registro.agregar(i)
            self._disparar_si_toca(i, cfg)

    def _disparar_si_toca(self, i: Intervencion, cfg: ConfigDJ) -> None:
        ahora = self._reloj()
        if self._sintonizada != i.estacion:
            return
        if i.inicio <= ahora < i.fin:
            self._hablar(i, ahora - i.inicio)
        elif (i.inicio > ahora and i.inicio < i.corte_estimado(cfg.retraso_voz_segundos)
                and self._actual is not None and self._actual[0] == i.pista_origen):
            # la voz empieza antes del corte y el tema de origen ya está sonando: nadie va a avisar su arranque
            self._anclar(i, i.inicio - (ahora - self._actual[1]), self._sesion)

    def reubicar(self, i: Intervencion) -> None:
        """La intervención `i.id` ya registrada se corrió unos segundos (el corte de una emisora compartida se corrió por un
        `pedido_empezo`): toma el `inicio` y el `corte` nuevos sin salir del registro ni cortar la voz que esté sonando. ValueError
        si no está registrada o si ahora se superpone con otra."""
        cfg = self._configuracion(i.estacion)
        with self._lock:
            vieja = next((x for x in self._registro.todas() if x.estacion == i.estacion and x.id == i.id), None)
            if vieja is None:
                raise ValueError("la intervención no está registrada")
            self._registro.reemplazar(vieja, i)
            if self._en_voz is vieja:
                self._en_voz = i             # suena: sigue sonando, el resto se mueve
                return
            quedan = []
            for t, x in self._anclajes:
                if x is vieja:
                    t.cancel()
                    if i.id not in self._sonadas:
                        self._reproducidas.discard(i.id)
                else:
                    quedan.append((t, x))
            self._anclajes = quedan
            if i.id not in self._sonadas:
                self._disparar_si_toca(i, cfg)

    def al_sintonizar(self, estacion: str | None) -> None:
        """Con `None` (una emisora de otra cadena) no queda ninguna sintonizada: no habla hasta la próxima."""
        with self._lock:
            self._sesion += 1
            self._cancelar_anclajes()
            self._actual = None
            self._cortar()
            self._reproducidas.clear()
            self._expirar()
            self._sintonizada = estacion
            if estacion is None:
                return
            ahora = self._reloj()
            activa = self._registro.activa(estacion, ahora)
            if activa is not None:
                self._hablar(activa, ahora - activa.inicio)
            # El tema en el que se entra viene empezado: si el reloj dice que la voz ya debía haber empezado
            # (sonó desde el segundo que correspondía, o ya no queda frase que valga), el `file-loaded` de ese
            # tema NO es el inicio real de nada y no debe dispararla de nuevo.
            for i in self._registro.candidatas(estacion):
                if i.inicio <= ahora:
                    self._reproducidas.add(i.id)

    def descartar_estacion(self, estacion: str, desde: float | None = None) -> None:
        """La agenda de la estación cambió: sus intervenciones ya no valen (y la voz en curso tampoco), salvo las
        que anuncian una petición: están ancladas a su tema, que sigue valiendo, y las voces del DJ compartido (de eso se ocupa
        él; esto es del planificador). Con `desde` (encolaron un pedido
        que empieza ahí) solo cambia lo que viene: la voz y el anclaje del tema actual siguen."""
        with self._lock:
            self._registro.quitar_estacion(estacion, salvo_peticiones=True, desde=desde, salvo_compartidas=True)
            if desde is not None:
                return
            self._cancelar_anclajes(estacion, salvo_peticiones=True)
            if self._hablando and self._estacion_voz == estacion and not (self._en_voz and self._en_voz.peticion):
                self._cortar()

    def quitar(self, estacion: str, ids: set[str]) -> None:
        """Quita las intervenciones `ids` de `estacion` (también un anuncio de petición, que `descartar_estacion` respeta): ya
        no valen (su corte dejó de estar en el plan de la emisora compartida) o no deben sonar por ahora. Corta la voz si
        es una de ellas."""
        with self._lock:
            for i in [i for i in self._registro.todas() if i.estacion == estacion and i.id in ids]:
                self._registro.quitar(i)
                quedan = []
                for t, x in self._anclajes:
                    if x is i:
                        t.cancel()
                    else:
                        quedan.append((t, x))
                self._anclajes = quedan
                if self._hablando and self._en_voz is i:
                    self._cortar()

    def vaciar(self, estacion: str | None = None) -> tuple[list[Intervencion], int, int]:
        """Quita todas las intervenciones reservadas (o las de `estacion`) y borra sus clips, sin cortar ni tocar la que está
        sonando ahora (queda hasta que termine y su clip también). Las voces compartidas salen del registro pero su archivo
        no se borra acá (es del DJ compartido). Devuelve las quitadas, cuántos clips se borraron y cuántas se conservaron
        (0 o 1: la que suena)."""
        with self._lock:
            sonando = self._en_voz if self._hablando else None
            conservada = (sonando is not None and (estacion is None or sonando.estacion == estacion)
                          and any(i is sonando for i in self._registro.todas()))
            quitadas, clips = self._registro.vaciar(estacion, conservar=sonando)
            quedan = []
            for t, x in self._anclajes:
                if any(x is i for i in quitadas):
                    t.cancel()
                else:
                    quedan.append((t, x))
            self._anclajes = quedan
            return quitadas, clips, int(conservada)

    def audios_registrados(self) -> set:
        """Los archivos de las intervenciones registradas (el DJ compartido no borra los que todavía suenan por venir)."""
        with self._lock:
            return {i.audio for i in self._registro.todas()}

    def pista_iniciada(self, pista: Pista, estacion: str, desfase: float = 0.0) -> None:
        """Empezó `pista` (de verdad, no por el reloj). `desfase`: cuánto va la música respecto del reloj de la agenda
        en este arranque (> 0: atrasada; 0 si no se conoce, p. ej. el primer tema tras sintonizar)."""
        with self._lock:
            if estacion != self._sintonizada:
                return
            cfg = self._configuracion(estacion)
            ahora = self._reloj()
            self._actual = (pista.clave, desfase)
            self._cancelar_anclajes()          # lo armado en un arranque anterior ya no vale (saltearon, cambió la agenda)
            sesion = self._sesion
            for i in self._registro.candidatas(estacion):
                if i.id in self._reproducidas:
                    continue
                corte = i.corte_estimado(cfg.retraso_voz_segundos)
                if i.inicio >= corte:        # la voz empieza después del corte: se ancla al tema destino
                    if pista.clave != i.pista_destino or abs(ahora - corte) > cfg.tolerancia_desfase_segundos:
                        continue
                    espera = i.inicio - corte
                else:                        # empieza antes: se ancla al tema de origen, con el desfase de su arranque
                    if pista.clave != i.pista_origen:
                        continue
                    espera = i.inicio - (ahora - desfase)
                    if not 0 <= espera <= pista.duracion + cfg.tolerancia_desfase_segundos:
                        continue             # el tema que arrancó no es el esperado
                self._anclar(i, espera, sesion)

    def vigentes(self) -> list[Intervencion]:
        with self._lock:
            self._expirar()
            ahora = self._reloj()
            return [i for i in self._registro.todas() if i.fin > ahora]

    def volumen(self, valor: int) -> None:
        with self._lock:
            self._volumen = valor
            if self._hablando:
                self._poner_volumen_de_la_voz()

    def detener(self) -> None:
        with self._lock:
            self._sesion += 1
            self._cancelar_anclajes()
            self._actual = None
            self._cortar()
            self._sintonizada = None
            self._reproducidas.clear()

    def cerrar(self) -> None:
        self.detener()
        self._voz.cerrar()

    # --- internos (con el lock tomado) ---

    def _expirar(self) -> None:
        for i in self._registro.limpiar():
            if i.id in self._sonadas:
                self._sonadas.discard(i.id)
            else:
                _log.warning("la intervención %s de %r venció sin sonar", i.id, i.estacion)

    def _anclar(self, i: Intervencion, espera: float, sesion: int) -> None:
        """Con el lock tomado: `i` habla dentro de `espera` segundos (queda marcada como reproducida para no
        dispararla dos veces en esta sintonía)."""
        self._reproducidas.add(i.id)
        t = threading.Timer(max(espera, 0.0), self._hablar_anclada, (i, sesion))
        t.daemon = True
        self._anclajes.append((t, i))
        t.start()

    def _hablar_anclada(self, i: Intervencion, sesion: int) -> None:
        with self._lock:
            vigente = any(x is i for _, x in self._anclajes)      # cancelado: el hilo ya había salido de la espera
            self._anclajes = [(t, x) for t, x in self._anclajes if x is not i]
            # un anclaje puede vivir minutos (voz que empieza antes del corte): si mientras tanto la intervención se
            # quitó del registro (cambió la agenda, encolaron un pedido, apagaron el DJ) ya no hay nada que decir
            if sesion == self._sesion and vigente and i in self._registro.todas():
                self._hablar(i, 0.0)

    def _hablar(self, i: Intervencion, desde: float) -> None:
        cfg = self._configuracion(i.estacion)
        if self._muteado:
            self._sonadas.add(i.id)      # callada a propósito: que al vencer no se avise como una voz perdida
            return
        if self._hablando or self._volumen == 0 or i.duracion - desde < cfg.minimo_restante_segundos:
            return
        self._reproducidas.add(i.id)
        self._sonadas.add(i.id)
        self._hablando = True
        self._cfg_actual = cfg
        self._estacion_voz = i.estacion
        self._en_voz = i
        try:
            self._musica.atenuar(cfg.nivel_musica_con_voz, cfg.rampa_bajada_segundos)
            self._poner_volumen_de_la_voz()
            resp = self._voz.comando("loadfile", url=str(i.audio), flags="replace",
                                     options={"start": f"{desde:.3f}"})
            self._entrada = (resp or {}).get("playlist_entry_id")
            self._voz_id += 1
            self._armar_seguridad(self._voz_id, (i.duracion - desde) + cfg.margen_seguridad_voz_segundos)
        except Exception:
            _log.exception("no se pudo reproducir la intervención %s", i.id)
            self._terminar()

    def _poner_volumen_de_la_voz(self) -> None:
        if self._volumen is not None:
            try:
                self._voz.comando("set_property", "volume", self._volumen)
            except Exception:
                _log.warning("no se pudo ajustar el volumen de la voz")

    def _terminar(self) -> None:
        """Fin de la voz (idempotente): devuelve la música a su nivel."""
        if not self._hablando:
            return
        self._hablando = False
        self._entrada = None
        if self._t_seguridad is not None:
            self._t_seguridad.cancel()
            self._t_seguridad = None
        rampa = self._cfg_actual.rampa_subida_segundos if self._cfg_actual else 0.0
        try:
            self._musica.atenuar(1.0, rampa)
        except Exception:
            _log.exception("no se pudo restaurar el volumen de la música")

    def _cortar(self) -> None:
        if self._hablando:
            try:
                self._voz.comando("stop")
            except Exception:
                _log.warning("no se pudo detener la voz")
            self._terminar()

    def _armar_seguridad(self, voz_id: int, segundos: float) -> None:
        if self._t_seguridad is not None:
            self._t_seguridad.cancel()
        self._t_seguridad = threading.Timer(segundos, self._seguridad, (voz_id,))
        self._t_seguridad.daemon = True
        self._t_seguridad.start()

    def _seguridad(self, voz_id: int) -> None:
        with self._lock:
            if voz_id == self._voz_id:
                self._terminar()

    def _cancelar_anclajes(self, estacion: str | None = None, salvo_peticiones: bool = False) -> None:
        """Cancela los temporizadores pendientes (los de `estacion`, o todos). Con `salvo_peticiones`, los de los
        anuncios de peticiones siguen: están anclados a su tema, que sigue valiendo."""
        quedan = []
        for t, i in self._anclajes:
            if (estacion is None or i.estacion == estacion) and not (salvo_peticiones and i.peticion):
                t.cancel()
            else:
                quedan.append((t, i))
        self._anclajes = quedan

    def _evento_voz(self, evento: dict) -> None:
        if evento.get("event") != "end-file":
            return
        with self._lock:
            # solo el fin de la entrada que suena: el de un clip cortado antes llega tarde y no vale
            if self._hablando and evento.get("playlist_entry_id") == self._entrada:
                self._terminar()
