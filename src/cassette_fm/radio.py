import logging
import math
import shutil
import threading
import time
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import replace
from itertools import islice
from pathlib import Path

import mutagen

from cassette_fm.audio_router import AudioRouterError
from cassette_fm.agenda import (CORRECCION_MINIMA_SEGUNDOS, conservar_inicios, desfase, inicios_por_corregir,
                                plegar_vencidos, saltar as saltar_agenda, secuencia, transiciones)
from cassette_fm.ajenas import agenda_del_sitio
from cassette_fm.biblioteca import Estacion, Pedido, Pista
from cassette_fm.clips import generar_clip_de_prueba
from cassette_fm.piezas import titulo_publico
from cassette_fm.reproductor_spotify import OTRO_DISPOSITIVO
from cassette_fm.reproductores import SOLO_PREMIUM, SpotifyNoConfigurado
from cassette_fm.config import ConfigDJ, Estado
from cassette_fm.dj_compartido import AJENA, clave_de_voz
from cassette_fm.intervenciones import Intervencion

_log = logging.getLogger("cassette_fm")


DURACION_AVISO = 120  # s: cuánto dura el último aviso de falla en el estado (y en el sitio)
VOLUMEN_MINIMO = 50   # con el volumen en 0 la radio está apagada; al encender se parte de acá


def agenda_de(estacion: Estacion) -> dict:
    """Lo que se guarda en `Estado.agendas` de una emisora (el `id` y el `de` de un pedido solo si los tiene: los pone el
    sitio en las emisoras compartidas)."""
    return {"corrimiento": estacion.corrimiento, "pedidos": [
        {"inicio": p.inicio, "uri": p.pista.uri, "ruta": str(p.pista.ruta) if p.pista.ruta else None,
         "duracion": p.pista.duracion, "titulo": p.pista.titulo, "artista": p.pista.artista,
         "cancion": p.pista.cancion, "album": p.pista.album, "isrc": p.pista.isrc,
         **({"id": p.id} if p.id else {}), **({"de": p.de} if p.de else {})} for p in estacion.pedidos]}


def _pedido(d: dict, fuente: str) -> Pedido:
    pista = Pista(ruta=Path(d["ruta"]) if d.get("ruta") else None, duracion=float(d["duracion"]),
                  titulo=d["titulo"], fuente="spotify" if d.get("uri") else fuente, artista=d.get("artista"),
                  cancion=d.get("cancion"), album=d.get("album"), isrc=d.get("isrc"), uri=d.get("uri"))
    texto = lambda campo: d[campo] if isinstance(d.get(campo), str) and d[campo] else None
    return Pedido(pista, float(d["inicio"]), texto("id"), texto("de"))


def _tema_de(pista: Pista) -> dict:
    """El tema de un pedido como se lo cuenta al sitio (`publicacion` lo recorta y lo valida)."""
    return {"uri": pista.uri, "duracion": pista.duracion, "titulo": pista.titulo, "artista": pista.artista,
            "cancion": pista.cancion, "album": pista.album, "isrc": pista.isrc}


def _difiere_del_sitio(copia: Estacion, sitio: Estacion, ahora: float) -> bool:
    """¿La copia local de una ajena (`copia`) y la última agenda del sitio (`sitio`), en el mismo reloj, no son la misma agenda?
    Después de plegar los vencidos de las dos con la misma regla (la duración nominal): difieren si los pedidos no son los
    mismos (por `id` y tema: el inicio real que vio esta PC puede apartarse unos segundos; uno sin `id` es solo de esta PC) o si
    el corrimiento se aparta más de `TOLERANCIA_CORRIMIENTO` s."""
    copia, sitio = plegar_vencidos(copia, ahora), plegar_vencidos(sitio, ahora)
    if abs(copia.corrimiento - sitio.corrimiento) > TOLERANCIA_CORRIMIENTO:
        return True
    return (sorted((p.id or "", p.pista.clave) for p in copia.pedidos) != sorted((p.id or "", p.pista.clave) for p in sitio.pedidos)
            or any(p.id is None for p in copia.pedidos))


def _firma(estacion: Estacion) -> tuple:
    """Lo que hace distinta a una agenda de otra (para no tocar nada si el sitio repite lo que ya se tiene)."""
    return (round(estacion.corrimiento, 3),
            tuple((p.id, p.pista.clave, round(p.inicio, 3)) for p in estacion.pedidos))


# por qué un pedido se queda solo en la copia local (lo explica el aviso); los demás rechazos son un error genérico
_MOTIVOS_DE_RECHAZO = {
    "tope": 'ya tenés un pedido sonando o en espera en "{emisora}"',
    "largo": "los pedidos del público duran hasta 10 minutos",
    "cerrada": "la emisora no acepta peticiones del público"}
_MAX_RECHAZADOS = 50
_VIDA_SACADO = 60.0            # s: cuánto se espera a que el sitio agende un pedido que se sacó de la cola sin que tuviera id
TOLERANCIA_CORRIMIENTO = 1.0
GRACIA_SIN_SITIO = 20.0       # segundos sin control con el sitio antes de que una propia pase del DJ compartido al planificador   # s: cuánto puede apartarse el corrimiento de la copia de una ajena del de la agenda del sitio
_MAX_PENDIENTES = 100          # agendas del sitio de emisoras que la radio todavía no tiene (por nombre)


def aplicar_agendas(estaciones: list[Estacion], agendas: dict, ahora: float) -> list[Estacion]:
    """Pone a cada emisora el corrimiento y los pedidos guardados (por nombre) y pliega los que ya vencieron."""
    resultado = []
    for e in estaciones:
        a = agendas.get(e.nombre)
        if a is not None:
            try:
                e = replace(e, corrimiento=float(a["corrimiento"]),
                            pedidos=tuple(sorted((_pedido(d, e.fuente) for d in a.get("pedidos", [])),
                                                 key=lambda p: p.inicio)))
            except (KeyError, TypeError, ValueError):
                _log.warning("los pedidos guardados de %r no se pueden leer: se ignoran", e.nombre)
            e = plegar_vencidos(e, ahora)
        resultado.append(e)
    return resultado


def _normalizar(nombre: str) -> str:
    return unicodedata.normalize("NFC", nombre).casefold()


class EstacionInexistente(Exception):
    pass


class SinEstaciones(Exception):
    pass


class DJInactivo(Exception):
    """El DJ está apagado en la configuración."""


class BusInactivo(Exception):
    """El bus de audio virtual está apagado en la configuración (`bus_audio`)."""


class RadioApagada(Exception):
    """No hay una estación sintonizada."""


class Radio:
    def __init__(self, reproductor, estaciones: list[Estacion], estado: Estado,
                 guardar: Callable[[Estado], None], escanear: Callable[[], list[Estacion]],
                 avisar: Callable[[str, str], None] | None = None, dj=None,
                 configuracion_dj: Callable[[str], ConfigDJ] | None = None, dir_clips: Path | None = None,
                 reloj: Callable[[], float] = time.time, planificador=None,
                 iconos: Callable[[], dict[str, str]] | None = None, router=None,
                 puede_spotify: Callable[[], bool] = lambda: True, dj_compartido=None,
                 fabrica_dj: bool = True):
        self._puede_spotify = puede_spotify     # si esta PC puede tocar Spotify (cuenta Premium y Soloist)
        self._iconos = iconos
        self._router = router
        self._dj = dj
        # false (`[dj] activo = false`): esta PC no fabrica voces, pero el locutor y el DJ compartido igual tocan las que llegan
        self._fabrica_dj = fabrica_dj
        self._planificador = planificador
        # el DJ de las emisoras compartidas (ver dj_compartido.py): habla en las publicadas (con el sitio conectado) y en las de
        # otras cadenas; el planificador, en el resto. Nunca los dos en la misma emisora
        self._compartido = dj_compartido
        if dj_compartido is not None:
            dj_compartido.avisar = self.dejar_aviso      # lo que no pudo hacer (`cassette dj ahora`) queda como aviso
        self._configuracion_dj = configuracion_dj or (lambda nombre: ConfigDJ())
        self._dir_clips = Path(dir_clips) if dir_clips is not None else None
        self._reloj = reloj
        self._lock_dj = threading.Lock()
        self._primera_pista = False       # el primer tema tras sintonizar se empieza a mitad de camino
        self._desfase: float | None = None
        self._reproductor = reproductor
        self._estado = estado
        self._estaciones = aplicar_agendas(list(estaciones), estado.agendas, reloj())
        self._guardar = guardar
        self._escanear = escanear
        self._avisar = avisar
        self._lock = threading.RLock()
        self.encendida = False
        # cuántas conexiones de audio hay por la red (LAN y sitio central): lo conecta el servicio a los `Difusores`
        self.oyentes_red: Callable[[], int] = lambda: 0
        # si esta PC puede dar el audio por WebRTC (aiortc instalado): lo conecta el servicio; la web solo lo intenta si es true
        self.webrtc: Callable[[], bool] = lambda: False
        self.ultima_sintonia = 0.0        # cuándo se eligió emisora por última vez: el vigilante no duerme en esa gracia
        # la emisora de otra cadena sintonizada (o recordada si la radio se durmió): (usuario, emisora, ajuste del reloj).
        # Solo vive acá: no se guarda en `Estado` ni sobrevive a un reinicio. Sintonizar una propia la olvida.
        self._ajena: tuple[str, Estacion, float] | None = None
        # una emisora MP3 ajena sin su pieza porque el dueño no está (lo avisa la bajada de piezas): suena la estática
        self._fuera_del_aire = False
        # si una emisora propia (de Spotify) está publicada: suena como compartida (los salteos son locales)
        self.publicada: Callable[[str], bool] = lambda nombre: False
        # las operaciones sobre la agenda de una emisora compartida (el sitio es el árbitro: ver puente_sitio.py): lo conecta
        # el servicio; sin sitio (None) los pedidos y los saltos quedan en la agenda local
        self.operar_agenda: Callable[[dict], None] | None = None
        # el usuario de la cuenta de esta PC (lo conecta el servicio): quién figura como `de` en los pedidos que pidió
        self.usuario: Callable[[], str | None] = lambda: None
        # pedidos que el sitio no aceptó de esta PC en emisoras ajenas: (dueño, emisora, tema) siguen sonando solo acá
        self._rechazados: set[tuple[str, str, str]] = set()
        # hora del sitio − hora de esta PC (lo conecta el servicio): la agenda compartida está en el reloj del sitio, y a las
        # operaciones de una emisora propia hay que pasarles lo que sale de este reloj
        self.desfase_sitio: Callable[[], float | None] = lambda: None
        # lo que se sacó de la cola de la app antes de que el sitio tuviera el id del pedido: (dueño o None, emisora) ->
        # {tema: cuándo}; cuando llega la agenda con ese pedido se le manda `pedido_sacado`
        self._sacados: dict[tuple[str | None, str], dict[str, float]] = {}
        # lo conectan el servicio y el puente: si hay control con el sitio, y el `dj` que publicó el dueño de una emisora
        # (None para una propia que no se publica, o una ajena que no lo trae)
        self.sitio_conectado: Callable[[], bool] = lambda: False
        self.dj_publicado: Callable[[str | None, str], dict | None] = lambda usuario, nombre: None
        # con qué nombre conoce el locutor a la emisora que habla el DJ compartido (None: habla el planificador o nadie)
        self._clave_compartida: str | None = None
        # desde cuándo no hay control con el sitio mientras habla el DJ compartido en una propia (None: hay control, o no hablaba):
        # un corte corto no pasa la emisora al planificador, se esperan `GRACIA_SIN_SITIO` segundos (`_sitio_vigente`)
        self._sin_sitio_desde: float | None = None
        self._despues: Callable[[float, Callable[[], None]], None] = self._temporizar
        self._salto_local = False         # saltó solo la copia de una ajena: su agenda ya no es la del sitio hasta la próxima
        # la última agenda que mandó el sitio para la ajena sintonizada (en el reloj del sitio), ((dueño, emisora), emisora): con ella
        # se compara la copia local para saber si difieren (`_revisar_distinta`)
        self._agenda_del_sitio: tuple[tuple[str, str], Estacion] | None = None
        # la agenda de una emisora propia que llegó antes que la emisora (por nombre): se aplica en el próximo rescan
        self._agendas_pendientes: dict[str, dict] = {}
        # lo conecta el servicio: (+1/-1, oir_aca) rota por las emisoras de las cadenas; sin él, siguiente/anterior
        # con una ajena sintonizada rotan las propias
        self.rotar_ajena: Callable[[int, bool], None] | None = None
        # el último aviso de falla (id, emisora, texto, cuándo) y el contador de ids: viaja en `estado()` 120 s
        self._aviso: tuple[int, str, str, float] | None = None
        self._avisos_dejados = int(time.time())     # no vuelve a 1 al reiniciar el servicio: la web ignora ids ya vistos
        self._probando_otra = False       # una emisora falló y se pasó a otra: si esta también falla, ya no se prueba otra
        # el último recurso antes de apagar cuando no hay otra emisora que probar: (emisora, motivo) -> True si pidió reiniciar
        # el servicio (la radio no se apaga: se retoma al volver); False o None: se apaga
        self.ultimo_recurso: Callable[[Estacion, str | None], bool] | None = None
        # avisa cada cambio de emisora, de tema o de prendida/apagada; puede llegar con el lock tomado: no bloquear
        self.al_cambiar: Callable[[], None] | None = None
        self._interesados: list[Callable[[], None]] = []     # además de al_cambiar (MPRIS): el puente al sitio central
        reproductor.al_cambiar_pista = self._al_cambiar_pista
        reproductor.al_fallar = self._al_fallar
        reproductor.al_cambiar_agenda = self._al_cambiar_agenda
        reproductor.al_encolado = self._al_encolado
        reproductor.al_desencolado = self._al_desencolado
        reproductor.al_salto = self._al_salto
        reproductor.al_corte_de_pedido = self._al_corte_de_pedido
        self._poner_volumen(estado.volumen)
        if dj is not None and estado.locutor_muteado:
            dj.silenciar(True)             # el muteo sobrevive al reinicio
        if router is not None:
            try:
                self._aplicar_monitor(estado.monitor_local)
            except AudioRouterError as e:      # sin pactl la radio anda igual, solo que sin monitor
                _log.warning("no se pudo prender el monitor local: %s", e)

    def estaciones(self) -> list[Estacion]:
        with self._lock:
            return list(self._estaciones)

    def sintonizar(self, nombre: str, oir_aca: bool = True) -> None:
        """`oir_aca=False` (pedidos desde la red): la radio se enciende y cambia de emisora, pero el monitor local y
        el volumen de esta PC quedan como estaban."""
        with self._lock:
            self._sintonizar(self._buscar(nombre), oir_aca)

    def sintonizar_ajena(self, usuario: str, estacion: Estacion, ajuste_reloj: float = 0.0,
                         oir_aca: bool = True) -> None:
        """Sintoniza la emisora `estacion` de la cadena de `usuario`, que suena según la hora de su dueño
        (`ajuste_reloj` se suma al reloj). No toca `Estado.estacion` ni `Estado.agendas`; su DJ es el compartido (si el dueño
        publicó el suyo) y no el planificador."""
        with self._lock:
            if self._compartido is not None:      # la agenda tal como llegó (antes de plegarla): de ahí sale el plan de cortes
                self._compartido.al_cambiar_agenda(estacion, usuario)
            self._agenda_del_sitio = ((usuario, estacion.nombre), estacion)
            self._sintonizar(estacion, oir_aca, ajena=(usuario, ajuste_reloj))

    def actualizar_ajena(self, usuario: str, estacion: Estacion, ajuste_reloj: float | None = None) -> None:
        """La emisora ajena cambió de agenda o de catálogo en el sitio: si es la sintonizada (o recordada), la toma.
        `ajuste_reloj`: el ajuste nuevo del reloj (al reconectar con el sitio se vuelven a medir los desfases); sin él,
        se conserva el de la sintonía."""
        operaciones: list[dict] = []
        with self._lock:
            if not self._es_la_ajena(usuario, estacion.nombre):
                return
            if self._compartido is not None:
                self._compartido.al_cambiar_agenda(estacion, usuario)
            self._agenda_del_sitio = ((usuario, estacion.nombre), estacion)
            self._salto_local = False         # la agenda del sitio reemplaza el salto de la copia local
            ajuste = self._ajena[2] if ajuste_reloj is None else ajuste_reloj
            ahora = self._reloj() + ajuste
            local = self._ajena[1]
            operaciones = self._operaciones_tardias(estacion, local, ahora, usuario)
            plegada = plegar_vencidos(self._con_locales(usuario, estacion, local, ahora), ahora)
            operaciones += self._sacados_por_mandar(usuario, plegada, ahora)
            self._ajena = (usuario, plegada, ajuste)
            if self.encendida and self._compartido is not None and (
                    self._clave_compartida is not None or isinstance(self.dj_publicado(usuario, estacion.nombre), dict)):
                # el catálogo trae el `dj` del dueño (puede haber cambiado, aparecido o desaparecido): el compartido lo toma
                self._elegir_dj(plegada, (usuario, ajuste), resintonizar_locutor=False)
            if self.encendida:
                if ajuste_reloj is None:
                    self._reproductor.reacomodar(plegada)
                else:
                    self._reproductor.reacomodar(plegada, ajuste_reloj=ajuste)
            destino = (usuario, plegada) if operaciones and self._compartida_para_operar() is not None else None
            self._revisar_distinta()
        if destino is not None:
            for op in operaciones:
                self._operar(op, destino)

    def _con_locales(self, usuario: str | None, nueva: Estacion, local: Estacion, ahora: float) -> Estacion:
        """Con el lock tomado: la agenda que mandó el sitio para la emisora sonando, sin perder lo que ya pasó acá (`usuario`
        es el dueño de una ajena, o None en una propia). El inicio real de un pedido que esta PC vio empezar vale más que el
        estimado del sitio, y un pedido que quedó solo local (sin conexión, el sitio lo rechazó, o la emisora no acepta
        peticiones) sigue en la agenda mientras suena o está por sonar."""
        nueva = conservar_inicios(nueva, local, ahora)
        suyos = [p for p in local.pedidos
                 if p.id is None and p.inicio + p.pista.duracion > ahora
                 and (usuario is None or not nueva.peticiones
                      or (usuario, nueva.nombre, p.pista.clave) in self._rechazados)
                 and not any(q.pista.clave == p.pista.clave and abs(q.inicio - p.inicio) <= 120 for q in nueva.pedidos)]
        if not suyos:
            return nueva
        return replace(nueva, pedidos=tuple(sorted(nueva.pedidos + tuple(suyos), key=lambda p: p.inicio)))

    def _operaciones_tardias(self, nueva: Estacion, local: Estacion, ahora: float, usuario: str | None = None) -> list[dict]:
        """Con el lock tomado: un `pedido_empezo` por cada pedido que esta PC vio empezar antes de que el sitio le diera un
        id y cuyo inicio real se aparta `CORRECCION_MINIMA_SEGUNDOS` o más del que estimó el sitio (ver `inicios_por_corregir`).
        En una ajena (`usuario` es el dueño) solo los que pidió esta cuenta: el sitio no acepta la corrección de otro, y si dos
        oyentes encolaron el mismo tema cada uno corrige el suyo."""
        mio = self.usuario()
        return [{"op": "pedido_empezo", "id": p.id, "inicio": p.inicio} for p in inicios_por_corregir(nueva, local, ahora)
                if usuario is None or (mio is not None and p.de == mio)]

    def _corrige_el_inicio(self, previos: tuple[Pedido, ...], nuevo: Pedido, ajena: bool) -> bool:
        """Con el lock tomado: ¿vale avisarle al sitio el inicio real de `nuevo` (el pedido que acaba de empezar)? No si en una
        ajena lo pidió otro, ni si el agendado (`previos`, la agenda de antes) está a menos de `CORRECCION_MINIMA_SEGUNDOS`."""
        if nuevo.id is None or (ajena and (self.usuario() is None or nuevo.de != self.usuario())):
            return False
        previo = next((p for p in previos if p.id == nuevo.id), None)
        return previo is None or abs(nuevo.inicio - previo.inicio) >= CORRECCION_MINIMA_SEGUNDOS

    def _sacados_por_mandar(self, usuario: str | None, estacion: Estacion, ahora: float) -> list[dict]:
        """Con el lock tomado: un `pedido_sacado` por cada tema que el usuario sacó de la cola de la app antes de que el sitio
        tuviera el id de su pedido, si la agenda (en el reloj de `ahora`) ya lo trae como suyo y todavía no empezó."""
        pendientes = self._sacados.get((usuario, estacion.nombre))
        if not pendientes:
            return []
        mio = self.usuario()
        for clave, cuando in list(pendientes.items()):
            if self._reloj() - cuando > _VIDA_SACADO:
                del pendientes[clave]
        operaciones = []
        for p in estacion.pedidos:
            if p.id and p.pista.clave in pendientes and p.inicio > ahora and (mio is None or p.de == mio):
                operaciones.append({"op": "pedido_sacado", "id": p.id})
                del pendientes[p.pista.clave]
        if not pendientes:
            del self._sacados[(usuario, estacion.nombre)]
        return operaciones

    def actualizar_propia(self, nombre: str, agenda: dict) -> None:
        """El sitio (que es el árbitro de la agenda de una emisora publicada) mandó la de una emisora de esta cuenta, en su
        reloj: la pasa al de esta PC, toma el corrimiento y los pedidos, los guarda y, si es la que suena, la reacomoda sin
        re-sintonizar lo que sigue valiendo. Lo que ya se tiene (el eco de una operación propia) no cambia nada, y un
        pedido que solo conoce esta PC se conserva mientras suena o está por sonar. Si la radio todavía no tiene la emisora
        (arrancó antes que el rescan), la agenda espera al próximo."""
        try:
            corrimiento, pedidos = agenda_del_sitio(agenda)
        except (ValueError, KeyError, TypeError) as e:
            _log.warning("el sitio mandó la agenda de %r y no se entiende (%s); se ignora", nombre[:40], e)
            return
        operaciones: list[dict] = []
        with self._lock:
            suya = next((e for e in self._estaciones if e.nombre == nombre), None)
            if suya is None:
                if nombre in self._agendas_pendientes or len(self._agendas_pendientes) < _MAX_PENDIENTES:
                    self._agendas_pendientes[nombre] = agenda
                return
            self._agendas_pendientes.pop(nombre, None)
            if suya.fuente not in ("spotify", "carpeta"):
                return
            desfase_sitio = self._desfase_del_sitio()
            ahora = self._reloj()
            if self._compartido is not None:      # la agenda cruda, en la hora del sitio: de ahí sale el plan de cortes
                self._compartido.al_cambiar_agenda(replace(suya, corrimiento=corrimiento, pedidos=pedidos), None)
            del_sitio = replace(suya, corrimiento=corrimiento - desfase_sitio,
                                pedidos=tuple(replace(p, inicio=p.inicio - desfase_sitio) for p in pedidos))
            operaciones = self._operaciones_tardias(del_sitio, suya, ahora)
            nueva = plegar_vencidos(self._con_locales(None, del_sitio, suya, ahora), ahora)
            operaciones += self._sacados_por_mandar(None, nueva, ahora)
            destino = None
            if operaciones:
                compartida = self._compartida_para_operar()
                destino = compartida if compartida is not None and compartida[1].nombre == nombre else None
            cambio = _firma(nueva) != _firma(suya)
            suena = False
            if cambio:
                self._reemplazar(nueva)
                suena = self.encendida and self._ajena is None and self._estado.estacion == nombre
                if suena:
                    self._reproductor.reacomodar(nueva)
            self._revisar_distinta()
        if destino is not None:
            for op in operaciones:
                self._operar(op, destino)
        if not cambio:
            return
        if suena and self._planificador_activo():      # fuera del lock, como `_al_cambiar_agenda`
            self._planificador.al_cambiar_agenda(nueva, None)
        self._avisar_cambio()

    def _desfase_del_sitio(self) -> float:
        """Hora del sitio − hora de esta PC (0 si no se midió)."""
        try:
            valor = self.desfase_sitio()
        except Exception:
            return 0.0
        return float(valor) if isinstance(valor, (int, float)) and not isinstance(valor, bool) and math.isfinite(valor) else 0.0

    def republicada(self) -> None:
        """Lo que se publica de esta PC cambió (arranque, emisora agregada o sacada de la cadena): la emisora propia que
        suena pasa a ser compartida (o deja de serlo) sin cortar el tema."""
        self.reelegir_dj()
        with self._lock:
            if self._ajena is not None or not self.encendida or self._estado.estacion is None:
                return
            estacion = next((e for e in self._estaciones if e.nombre == self._estado.estacion), None)
            if estacion is None or estacion.fuente != "spotify":
                return
            self._reproductor.marcar_compartida(estacion if self.publicada(estacion.nombre) else None)

    def quitar_ajena(self, usuario: str, nombre: str) -> None:
        """El dueño la sacó de su cadena: se olvida y, si sonaba, la radio se apaga con un aviso."""
        with self._lock:
            if not self._es_la_ajena(usuario, nombre):
                return
            sonaba = self.encendida
            suya = self._ajena[1].nombre
            self._ajena = None
            texto = f"la emisora ya no está en la cadena de {usuario}"
            if sonaba:
                self._apagar()
                self._dejar_aviso(suya, texto)
        if sonaba and self._avisar is not None:
            self._avisar(suya, texto)

    def sintonia(self) -> tuple[str | None, str] | None:
        """(None, nombre) si la emisora es propia, (usuario, nombre) si es ajena (sintonizada o recordada); None si
        nunca hubo una."""
        with self._lock:
            if self._ajena is not None:
                return self._ajena[0], self._ajena[1].nombre
            return (None, self._estado.estacion) if self._estado.estacion is not None else None

    def ajena_sonando(self) -> tuple[str, Estacion, float] | None:
        """(usuario, emisora, ajuste del reloj) de la emisora de otra cadena que suena ahora; None si la radio está
        apagada o suena una propia."""
        with self._lock:
            return self._ajena if self.encendida else None

    def pieza_lista(self) -> None:
        """Llegó una pieza a la caché de la ajena MP3 que suena: si estaba esperándola, entra."""
        self._reproductor.pieza_lista()

    def corte_listo(self, pista, fifo, inicio: float) -> None:
        """La bajada de piezas tiene un corte de la pieza del tema actual de la ajena MP3 que suena (la sintonía en frío) para
        tocar por `fifo`, que arranca en el segundo `inicio` del tema: si la radio esperaba esa pieza con la estática, entra."""
        self._reproductor.corte_listo(pista, fifo, inicio)

    def corte_fallido(self, pista, fifo) -> None:
        """El corte que tocaba por `fifo` se cortó antes de tiempo: si es lo que suena, la radio vuelve a la estática hasta
        que haya otra pieza."""
        self._reproductor.corte_fallido(pista, fifo)

    def poner_fuera_del_aire(self, valor: bool) -> None:
        """La bajada de piezas avisa que la emisora MP3 ajena que suena está fuera del aire (su dueño no está y falta la
        pieza del tema actual) o que volvió. Solo vale con una ajena prendida."""
        with self._lock:
            valor = valor and self._ajena is not None and self.encendida
            if valor == self._fuera_del_aire:
                return
            self._fuera_del_aire = valor
            self._pasar_fuera_del_aire(valor)
        self._avisar_cambio()

    def _pasar_fuera_del_aire(self, valor: bool) -> None:
        """El reproductor toca el pitido en vez de la estática mientras la ajena está fuera del aire."""
        fuera = getattr(self._reproductor, "fuera_del_aire", None)
        if fuera is not None:
            fuera(valor)

    def _es_la_ajena(self, usuario: str, nombre: str) -> bool:
        return self._ajena is not None and self._ajena[0] == usuario and self._ajena[1].nombre == nombre

    def escuchar_cambios(self, funcion: Callable[[], None]) -> None:
        self._interesados.append(funcion)

    def siguiente(self, oir_aca: bool = True) -> None:
        self._rotar(+1, oir_aca)

    def anterior(self, oir_aca: bool = True) -> None:
        self._rotar(-1, oir_aca)

    def saltar(self, oir_aca: bool = True) -> None:
        """Corta el tema que suena y pasa al que sigue en la agenda. En una propia (compartida o no) la agenda de todos
        sus oyentes se adelanta y se guarda; en una ajena solo corre la copia local, como un pedido. Se vuelve a
        sintonizar con la agenda nueva (en Spotify suena un segundo de estática), sin tocar el monitor ni el volumen:
        `oir_aca` está por simetría con `siguiente`."""
        cortar_voz = None
        operacion = None
        with self._lock:
            if not self.encendida or (self._ajena is None and self._estado.estacion is None):
                raise RadioApagada("no hay una estación sintonizada")
            if self._ajena is not None:
                usuario, vieja, ajuste = self._ajena
                nueva = saltar_agenda(vieja, self._reloj() + ajuste)
                self._ajena = (usuario, nueva, ajuste)
                salto_anterior, self._salto_local = self._salto_local, True
            else:
                vieja = next((e for e in self._estaciones if e.nombre == self._estado.estacion), None)
                if vieja is None:
                    raise RadioApagada("no hay una estación sintonizada")
                ajuste = 0.0
                en = self._reloj()
                nueva = saltar_agenda(vieja, en)
                self._reemplazar(nueva)
            self._primera_pista = True        # el tema que empieza sale alineado con el reloj: sin desfase que medir
            try:
                self._tocar(nueva, self._ajena is not None, ajuste)
            except Exception:
                if self._ajena is not None:
                    self._ajena = (usuario, vieja, ajuste)
                    self._salto_local = salto_anterior
                else:
                    self._reemplazar(vieja)
                raise
            if self._fuera_del_aire:          # el reproductor lo olvidó al sintonizar
                self._pasar_fuera_del_aire(True)
            propia = self._ajena is None
            if (propia and self._clave_compartida is None and self._dj is not None
                    and self._dj.hablando):       # con el compartido, la agenda del sitio saca lo que ya no vale
                cortar_voz = nueva.nombre
            if propia and (destino := self._compartida_para_operar()) is not None:
                operacion = (self._saltar_a(en, next(secuencia(nueva, en))[0].clave, nueva), destino)
            self._revisar_distinta()
        if propia and self._planificador_activo():     # fuera del lock, como `_al_cambiar_agenda`
            self._planificador.al_cambiar_agenda(nueva, None)
        if cortar_voz is not None:
            self._dj.descartar_estacion(cortar_voz)
        if operacion is not None:
            self._operar(*operacion)
        self._avisar_cambio()

    def encender(self) -> None:
        with self._lock:
            if self._ajena is None:
                self._requerir_estaciones()
            if self._router is not None and self.encendida:
                self._escuchar()          # ya transmite al bus: solo se vuelve a oír, sin re-sintonizar
                return
            if self._ajena is not None:
                self._retomar_ajena(escuchar_aca=True)
                return
            self._sintonizar(self._primera_a_tocar(), escuchar_aca=True)

    def apagar(self) -> None:
        with self._lock:
            self._apagar()

    def oyentes(self) -> int:
        """Cuántos oyentes tiene la radio: el monitor de esta PC (solo si la radio suena) más las conexiones de audio de la
        red. Sin bus no se puede contar: suena = 1, dormida = 0."""
        with self._lock:
            if self._router is None:
                return 1 if self.encendida else 0
            local = 1 if self.encendida and self._router.local_monitor_enabled else 0
            return local + self.oyentes_red()

    def dormir(self, gracia_segundos: float | None = None) -> None:
        """Sin oyentes la radio se detiene sola (lo llama el vigilante). No es un apagado que pueda pedir una interfaz.
        Con `gracia_segundos` vuelve a mirar bajo su lock: si entre la decisión del vigilante y acá se conectó alguien o
        eligieron emisora hace menos de la gracia, no se duerme."""
        with self._lock:
            if not self.encendida:
                return
            if gracia_segundos is not None and (
                    self.oyentes() > 0 or self._reloj() - self.ultima_sintonia < gracia_segundos):
                return
            _log.info("sin oyentes: la radio se duerme")
            self._apagar()

    def despertar_para_red(self) -> None:
        """Se conectó un oyente de la red con la radio dormida: suena la emisora de la última vez (o la primera) sin tocar el
        monitor ni el volumen de esta PC. Sin emisoras no hace nada."""
        with self._lock:
            if self.encendida:
                return
            if not self._estaciones and self._ajena is None:
                _log.info("se conectó un oyente pero no hay emisoras que sintonizar")
                return
            if self._router is not None and self._router.local_monitor_enabled:
                self._poner_monitor(False)     # tras un apagado por falla el monitor pudo quedar prendido: un teléfono no hace sonar esta PC
            try:
                if self._ajena is not None:
                    self._retomar_ajena(oir_aca=False)
                    return
                inicial = self._primera_a_tocar()
                self._sintonizar(inicial, oir_aca=False)
            except SpotifyNoConfigurado:
                _log.info("se conectó un oyente pero la emisora a sonar necesita Spotify Premium")

    def alternar(self) -> None:
        """Play/pausa. Con el bus, "pausa" es silenciar el monitor: la transmisión sigue (ver `apagar`)."""
        with self._lock:
            if not self.encendida:
                self.encender()
            elif self._router is None:
                self._apagar()
            elif self._router.local_monitor_enabled:
                self._poner_monitor(False)
            else:
                self._escuchar()

    def silenciar(self) -> None:
        """Dejar de oír la radio en esta PC. Sin bus no hay otra forma de callarla que apagarla; con bus la
        transmisión sigue y solo `apagar` la corta."""
        with self._lock:
            if self._router is None:
                self._apagar()
            else:
                self._poner_monitor(False)

    def volumen(self, valor: int | None = None, delta: int | None = None) -> int:
        with self._lock:
            if valor is None and delta is None:
                return self._estado.volumen
            previo = self._estado.volumen
            nuevo = valor if valor is not None else previo + delta
            self._estado.volumen = self._poner_volumen(nuevo)
            self._guardar(self._estado)
            if self._router is not None:
                # volumen 0 = silenciar el monitor (la transmisión sigue); subirlo desde el silencio lo prende
                if self._estado.volumen == 0:
                    self._poner_monitor(False)
                elif self._estado.volumen > previo:
                    self.encender()
                return self._estado.volumen
            # volumen 0 = mutear = apagada; subir el volumen estando apagada enciende
            if self._estado.volumen == 0:
                if self.encendida:
                    self._apagar()
            elif not self.encendida and self._estado.volumen > previo:
                self.encender()
            return self._estado.volumen

    def monitor(self, activo: bool) -> bool:
        """Prende o apaga la escucha en los parlantes de esta PC (el bus sigue sonando para otros)."""
        with self._lock:
            if self._router is None:
                raise BusInactivo("el bus de audio está apagado: poné `bus_audio = true` en config.toml")
            if activo and not self.encendida:
                self.encender()                # dormida: escuchar es despertarla
            elif activo:
                self._escuchar()
            else:
                self._poner_monitor(False)
            return activo

    def mutear_locutor(self, muteado: bool) -> bool:
        """Mutear (o no) las voces del locutor en esta radio (todas sus emisoras): se recuerda en el estado y, si estaba hablando,
        la voz se corta. Las voces siguen registrándose y agendándose, así que al desmutear vuelve a hablar en la siguiente."""
        muteado = bool(muteado)
        with self._lock:
            self._estado.locutor_muteado = muteado
            self._guardar(self._estado)
        if self._dj is not None:
            self._dj.silenciar(muteado)
        self._avisar_cambio()
        return muteado

    def _retomar_ajena(self, oir_aca: bool = True, escuchar_aca: bool = False) -> None:
        """Con el lock tomado: vuelve a sintonizar la ajena recordada."""
        usuario, estacion, ajuste = self._ajena
        self._sintonizar(estacion, oir_aca, escuchar_aca=escuchar_aca, ajena=(usuario, ajuste))

    def rescan(self) -> None:
        nuevas = list(self._escanear())   # fuera del lock: puede tardar con bibliotecas grandes
        with self._lock:
            nuevas = aplicar_agendas(nuevas, self._estado.agendas, self._reloj())
            self._estaciones = nuevas
            actual = self._indice_actual()
            if self._ajena is not None:
                pass                              # suena una ajena: el rescan de las propias no la toca
            elif self.encendida and actual is None:
                primera = next((e for e in self._estaciones if self._disponible(e)), None)
                if primera is not None:
                    self._sintonizar(primera)
                else:
                    self._apagar()
            elif self.encendida:
                self._reproductor.actualizar(self._estaciones[actual])   # sus pistas nuevas (Spotify)
        if self._planificador_activo():   # fuera del lock: no tiene por qué frenar a la radio
            self._planificador.al_rescan(nuevas)
        if self._clave_compartida is not None and self._ajena is None:
            self._compartido.al_rescan(nuevas)
        with self._lock:
            esperando = [n for n in self._agendas_pendientes if any(e.nombre == n for e in self._estaciones)]
            agendas = [(n, self._agendas_pendientes[n]) for n in esperando]
        for nombre, agenda in agendas:        # las agendas del sitio que llegaron antes que su emisora
            self.actualizar_propia(nombre, agenda)
        self._avisar_cambio()    # una agenda que cambió (y la ventana de piezas del dueño) no esperan al próximo corte

    def estado(self) -> dict:
        with self._lock:
            pista = self._reproductor.pista_actual
            segundo = self._reproductor.posicion() if self.encendida and pista else None
            return {
                "encendida": self.encendida,
                "estacion": self._ajena[1].nombre if self._ajena is not None else self._estado.estacion,
                "usuario": self._ajena[0] if self._ajena is not None else None,
                "pista": pista.titulo if self.encendida and pista else None,
                "pista_publica": titulo_publico(pista) if self.encendida and pista else None,   # lo que ve el sitio
                "volumen": self._estado.volumen,
                "estaciones": [e.nombre for e in self._estaciones],
                "fuente": self._fuente_actual() if self.encendida else None,
                "segundo": round(segundo, 1) if segundo is not None else None,
                "iconos": self._iconos() if self._iconos is not None else {},
                "aviso": self._aviso_vigente(),
                "fuera_del_aire": self._fuera_del_aire and self.encendida and self._ajena is not None,
                "spotify": bool(self._puede_spotify()),
                "webrtc": bool(self.webrtc()),
                "locutor_muteado": self._estado.locutor_muteado,
            } | ({"monitor_local": self._router.local_monitor_enabled, "oyentes": self.oyentes(),
                  "oyentes_red": self.oyentes_red()} if self._router is not None else {})

    def sonando(self) -> tuple[str, Pista] | None:
        """(emisora, pista) de lo que está sonando, o None si está apagada o todavía sin tema."""
        with self._lock:
            pista = self._reproductor.pista_actual
            if not self.encendida or pista is None:
                return None
            return (self._ajena[1].nombre if self._ajena is not None else self._estado.estacion), pista

    def dejar_aviso(self, emisora: str, texto: str) -> None:
        """Un aviso que no viene de una falla de la radio (una emisora creada desde la web): sale en `estado()` igual."""
        with self._lock:
            self._dejar_aviso(emisora, texto)

    def _dejar_aviso(self, emisora: str, texto: str) -> None:
        """El último aviso de falla de la radio: `estado()` lo lleva durante `DURACION_AVISO` s. Avisa el cambio."""
        self._avisos_dejados += 1
        self._aviso = (self._avisos_dejados, emisora, texto, self._reloj())
        self._avisar_cambio()

    def _aviso_vigente(self) -> dict | None:
        if self._aviso is None:
            return None
        id_, emisora, texto, cuando = self._aviso
        hace = self._reloj() - cuando
        if hace >= DURACION_AVISO:
            return None
        return {"id": id_, "emisora": emisora, "texto": texto, "hace": round(hace)}

    def _avisar_cambio(self) -> None:
        for funcion in ([self.al_cambiar] if self.al_cambiar is not None else []) + list(self._interesados):
            try:
                funcion()
            except Exception:
                _log.exception("error al avisar un cambio de la radio")

    def _fuente_actual(self) -> str | None:
        if self._ajena is not None:
            return self._ajena[1].fuente
        i = self._indice_actual()
        return self._estaciones[i].fuente if i is not None else None

    def _requerir_propia(self) -> None:
        if self._ajena is not None:
            raise DJInactivo("el DJ solo trabaja las emisoras propias")

    def _requerir_estaciones(self) -> None:
        if not self._estaciones:
            raise SinEstaciones("no hay estaciones")

    def _indice_actual(self) -> int | None:
        for i, e in enumerate(self._estaciones):
            if e.nombre == self._estado.estacion:
                return i
        return None

    def _buscar(self, nombre: str) -> Estacion:
        buscado = _normalizar(nombre)
        exactas = [e for e in self._estaciones if _normalizar(e.nombre) == buscado]
        if exactas:
            return exactas[0]
        prefijo = [e for e in self._estaciones if _normalizar(e.nombre).startswith(buscado)]
        if len(prefijo) == 1:
            return prefijo[0]
        motivo = "es ambigua" if prefijo else "no existe"
        raise EstacionInexistente(f"la estación {nombre!r} {motivo}")

    def _disponible(self, estacion: Estacion) -> bool:
        """Una emisora de Spotify solo suena si esta PC puede tocar Spotify."""
        return estacion.fuente != "spotify" or bool(self._puede_spotify())

    def _primera_a_tocar(self) -> Estacion:
        """Con el lock tomado: la emisora con la que se enciende (la última, o la primera) si se puede tocar; si no, la
        primera que sí. `SpotifyNoConfigurado` si no hay ninguna."""
        actual = self._indice_actual()
        elegida = self._estaciones[0 if actual is None else actual]
        if self._disponible(elegida):
            return elegida
        return self._primera_disponible(self._estaciones)

    def _primera_disponible(self, estaciones) -> Estacion:
        for e in estaciones:
            if self._disponible(e):
                return e
        raise SpotifyNoConfigurado()

    def spotify_cambio(self, puede: bool) -> None:
        """`puede_spotify` cambió (la cuenta ganó o perdió Premium). Si dejó de poder y suena una emisora de Spotify
        (propia o ajena), la radio se apaga con el aviso `SOLO_PREMIUM`. El estado cambió en cualquier caso."""
        apagada = None
        with self._lock:
            if not puede and self.encendida and self._fuente_actual() == "spotify":
                apagada = self._ajena[1].nombre if self._ajena is not None else self._estado.estacion
                self._apagar()
                self._dejar_aviso(apagada, SOLO_PREMIUM)
        if apagada is None:
            self._avisar_cambio()
        elif self._avisar is not None:
            self._avisar(apagada, SOLO_PREMIUM)

    def _rotar(self, paso: int, oir_aca: bool = True) -> None:
        rotar = self.rotar_ajena
        if rotar is not None and self._ajena is not None:
            rotar(paso, oir_aca)         # fuera del lock: puede pedirle emisoras al sitio
            return
        with self._lock:
            self._requerir_estaciones()
            actual = self._indice_actual()
            n = len(self._estaciones)
            if actual is None:
                candidatas = range(n) if paso > 0 else range(n - 1, -1, -1)
            else:
                candidatas = [(actual + paso * k) % n for k in range(1, n + 1)]
            # las de Spotify sin Premium se saltean (la actual, al final: si es la única que se puede, se re-sintoniza)
            destino = self._primera_disponible([self._estaciones[i] for i in candidatas])
            self._sintonizar(destino, oir_aca)

    def _sintonizar(self, estacion: Estacion, oir_aca: bool = True, por_falla: bool = False,
                    escuchar_aca: bool = False, ajena: tuple[str, float] | None = None) -> None:
        """`escuchar_aca`: un pedido explícito de oír en esta PC (encender, dial, subir el volumen): vale aunque haya otros.
        `ajena` = (usuario, ajuste del reloj): la emisora es de otra cadena; no pasa por `Estado`, ni por el DJ."""
        if not self._disponible(estacion):
            raise SpotifyNoConfigurado()            # antes de tocar nada
        # quien elige emisora cuando nadie escucha pasa a ser el primer oyente; con otro oyente solo cambia la emisora
        ser_oyente = oir_aca and (escuchar_aca or self._router is None or self.oyentes() == 0)
        if ser_oyente and self._estado.volumen == 0:
            self._estado.volumen = self._poner_volumen(VOLUMEN_MINIMO)
        ajuste = ajena[1] if ajena is not None else 0.0
        plegada = plegar_vencidos(estacion, self._reloj() + ajuste)   # la lista que se manda empieza donde corresponde
        if plegada is not estacion:
            if ajena is None:
                self._reemplazar(plegada)
            estacion = plegada
        anterior, anterior_ajena = self._estado.estacion, self._ajena
        if ajena is None:
            self._estado.estacion = estacion.nombre
        # antes de que suene: el primer evento de la emisora nueva ya se encamina como ajena (o propia)
        self._ajena = (ajena[0], estacion, ajuste) if ajena is not None else None
        self._primera_pista = True
        misma = (ajena is not None and anterior_ajena is not None and anterior_ajena[0] == ajena[0]
                 and anterior_ajena[1].nombre == estacion.nombre)
        if not misma:       # re-sintonizar la misma ajena no se lo avisa de nuevo a la bajada: el aviso sigue valiendo
            self._fuera_del_aire = False
        try:
            self._tocar(estacion, ajena is not None, ajuste)
        except Exception:
            self._estado.estacion, self._ajena = anterior, anterior_ajena
            raise
        if self._fuera_del_aire:            # la misma ajena, todavía fuera del aire: el reproductor lo olvidó al sintonizar
            self._pasar_fuera_del_aire(True)
        if self._router is not None and ser_oyente:
            self._estado.monitor_local = self._prender_monitor()
        self._guardar(self._estado)
        self.encendida = True
        self.ultima_sintonia = self._reloj()
        self._probando_otra = por_falla
        self._salto_local = False
        self._elegir_dj(estacion, ajena)
        self._avisar_cambio()

    def _elegir_dj(self, estacion: Estacion, ajena: tuple[str, float] | None, resintonizar_locutor: bool = True) -> None:
        """Con el lock tomado: quién habla en la emisora que suena. Si es de otra cadena (con el `dj` que publicó el dueño) o es
        una propia publicada con el sitio conectado, el DJ compartido; si no, el planificador en las propias y nadie en las
        ajenas. Nunca los dos en la misma emisora."""
        mi_usuario = self.usuario()
        usuario = ajena[0] if ajena is not None else mi_usuario
        dj = None
        if self._compartido is not None and self._dj is not None and usuario is not None:
            if ajena is not None or (self._sitio_vigente() and self.publicada(estacion.nombre)):
                dj = self.dj_publicado(ajena[0] if ajena is not None else None, estacion.nombre)
        compartida = isinstance(dj, dict)
        clave = clave_de_voz(ajena[0] if ajena is not None else None, estacion.nombre) if compartida else None
        self._clave_compartida = clave
        if self._dj is not None and resintonizar_locutor:
            self._dj.al_sintonizar(clave if compartida else (estacion.nombre if ajena is None else None))
        if compartida:
            if self._planificador is not None:
                if ajena is None:
                    self._planificador.ceder(estacion.nombre)    # lo suyo para esta emisora ya no vale (el compartido habla)
                else:
                    self._planificador.al_apagar()
            self._compartido.al_sintonizar(usuario, self._en_hora_del_sitio(estacion, ajena), dj, ajena is None)
            self._revisar_distinta()
            return
        if self._compartido is not None:
            self._compartido.al_apagar()
        if self._planificador is not None:
            if ajena is None:
                self._planificador.al_sintonizar(estacion)
            else:
                self._planificador.al_apagar()       # sin el `dj` del dueño no hay voces en una ajena

    def _en_hora_del_sitio(self, estacion: Estacion, ajena) -> Estacion:
        """La agenda de `estacion` en el reloj del sitio, solo con los pedidos que el sitio conoce (con `id`): lo que el DJ
        compartido usa si todavía no recibió la agenda cruda. La de una ajena ya está en esa hora."""
        if ajena is not None:
            return estacion
        d = self._desfase_del_sitio()
        return replace(estacion, corrimiento=estacion.corrimiento + d,
                       pedidos=tuple(replace(p, inicio=p.inicio + d) for p in estacion.pedidos if p.id))

    @staticmethod
    def _temporizar(segundos: float, funcion: Callable[[], None]) -> None:
        temporizador = threading.Timer(segundos, funcion)
        temporizador.daemon = True
        temporizador.start()

    def _sitio_vigente(self) -> bool:
        """Con el lock tomado: si el control con el sitio cuenta como vigente. Un corte no pasa de inmediato del DJ compartido al
        planificador: durante `GRACIA_SIN_SITIO` segundos se sigue como si estuviera conectado (y se vuelve a evaluar al vencer);
        si reconecta antes, no cambia nada."""
        if self.sitio_conectado():
            self._sin_sitio_desde = None
            return True
        ahora = self._reloj()
        if self._sin_sitio_desde is None:
            if self._clave_compartida is None or self._ajena is not None:
                return False                      # no hablaba el compartido en una propia: no hay nada que sostener
            self._sin_sitio_desde = ahora
            self._despues(GRACIA_SIN_SITIO, self.reelegir_dj)
        return ahora - self._sin_sitio_desde < GRACIA_SIN_SITIO

    def reelegir_dj(self) -> None:
        """Cambió si hay control con el sitio o qué emisoras se publican: la emisora que suena pasa del planificador al DJ
        compartido (o al revés) sin cortar la voz que esté sonando."""
        with self._lock:
            if self._compartido is None or not self.encendida:
                return
            if self._ajena is not None:
                usuario, estacion, ajuste = self._ajena
                self._elegir_dj(estacion, (usuario, ajuste), resintonizar_locutor=False)
                return
            estacion = next((e for e in self._estaciones if e.nombre == self._estado.estacion), None)
            if estacion is not None:
                self._elegir_dj(estacion, None, resintonizar_locutor=False)

    def _planificador_activo(self) -> bool:
        """El planificador es quien habla en lo que suena (no el DJ compartido)."""
        return self._planificador is not None and self._clave_compartida is None

    def _revisar_distinta(self) -> None:
        """Con el lock tomado: si lo que suena es compartido, le dice al DJ compartido si la agenda de esta PC difiere de la del
        sitio (un pedido que solo conoce esta PC, o un salto de la copia de una ajena): mientras difiera no reserva ni toca
        voces de esa emisora. En una ajena, además, se compara la copia con la última agenda del sitio (`_difiere_del_sitio`):
        una copia corrida por un pedido local que ya terminó (se plegó en su corrimiento) sigue siendo distinta hasta que llega
        una `agenda_ajena` que reemplaza la copia."""
        if self._clave_compartida is None or self._compartido is None:
            return
        if self._ajena is not None:
            _, estacion, ajuste = self._ajena
        else:
            ajuste = 0.0
            estacion = next((e for e in self._estaciones if e.nombre == self._estado.estacion), None)
        if estacion is None:
            return
        ahora = self._reloj() + ajuste
        distinta = (self._ajena is not None and self._salto_local) or any(
            p.id is None and p.inicio + p.pista.duracion > ahora for p in estacion.pedidos)
        if not distinta and self._ajena is not None:
            sitio = self._agenda_del_sitio
            distinta = (sitio is not None and sitio[0] == (self._ajena[0], estacion.nombre)
                        and _difiere_del_sitio(estacion, sitio[1], ahora))
        # con la agenda local (en hora del sitio) el compartido no corta la voz que ya suena si su corte sigue en ella
        local = None
        if distinta:
            d = self._desfase_del_sitio() if self._ajena is None else 0.0
            local = replace(estacion, corrimiento=estacion.corrimiento + d,
                            pedidos=tuple(replace(p, inicio=p.inicio + d) for p in estacion.pedidos))
        self._compartido.agenda_local_distinta(distinta, local)

    def _tocar(self, estacion: Estacion, ajena: bool, ajuste: float) -> None:
        """Con el lock tomado: le manda la emisora al reproductor (compartida si es ajena o está publicada)."""
        if ajena or bool(self.publicada(estacion.nombre)):
            self._reproductor.sintonizar(estacion, compartida=True, ajuste_reloj=ajuste)
        else:
            self._reproductor.sintonizar(estacion)

    def _aplicar_monitor(self, activo: bool) -> None:
        if activo:
            self._router.enable_local_monitor()
        else:
            self._router.disable_local_monitor()

    def _prender_monitor(self) -> bool:
        """Prende el monitor (con volumen 0 parte de VOLUMEN_MINIMO); True si quedó prendido."""
        if self._estado.volumen == 0:
            self._estado.volumen = self._poner_volumen(VOLUMEN_MINIMO)
        try:
            self._router.enable_local_monitor()
        except AudioRouterError as e:
            _log.warning("no se pudo prender el monitor local: %s", e)
        return self._router.local_monitor_enabled

    def _escuchar(self) -> None:
        self._estado.monitor_local = self._prender_monitor()
        self._guardar(self._estado)
        self._avisar_cambio()

    def _poner_monitor(self, activo: bool) -> None:
        self._aplicar_monitor(activo)
        self._estado.monitor_local = activo
        self._guardar(self._estado)
        self._avisar_cambio()

    def _poner_volumen(self, valor: int) -> int:
        if self._router is None:
            valor = fuente = self._reproductor.volumen(valor)
        else:
            # el volumen de la radio es el del monitor local: la señal del bus (y la de otros oyentes) no cambia, así
            # que las fuentes y la voz quedan al 100 % (el ducking y la calibración siguen en ellas)
            valor, fuente = max(0, min(100, int(valor))), 100
            self._reproductor.volumen(fuente)
            try:
                self._router.set_local_volume(valor)
            except AudioRouterError as e:
                _log.warning("no se pudo ajustar el volumen del monitor local: %s", e)
        if self._dj is not None:
            self._dj.volumen(fuente)
        return valor

    def _apagar(self) -> None:
        self._reproductor.detener()
        self.encendida = False
        self._fuera_del_aire = False
        self._probando_otra = False
        if self._dj is not None:
            self._dj.detener()
        if self._planificador is not None:
            self._planificador.al_apagar()
        if self._compartido is not None:
            self._compartido.al_apagar()
        self._clave_compartida = None
        self._avisar_cambio()

    def _al_cambiar_pista(self, pista, estacion) -> None:
        if estacion is not None and self._ajena is None and estacion.nombre == self._estado.estacion:
            self._probando_otra = False       # la emisora suena: el rescate terminó bien
        if self._avisar is not None and estacion is not None:
            self._avisar(estacion.nombre, pista.titulo)
        if self._dj is not None and estacion is not None:
            if self._ajena is None:
                desfase = self._medir_desfase(pista, estacion)
                self._dj.pista_iniciada(pista, estacion.nombre, desfase)
            elif self._clave_compartida is not None and estacion.nombre == self._ajena[1].nombre:
                desfase = self._medir_desfase(pista, estacion)
                self._dj.pista_iniciada(pista, self._clave_compartida, desfase)
        if self._clave_compartida is not None and self._ajena is not None:
            with self._lock:      # un pedido pudo vencer por su duración nominal: la copia local tal vez ya coincide con el sitio
                self._revisar_distinta()
        self._avisar_cambio()

    def _reemplazar(self, estacion: Estacion) -> None:
        """Con el lock tomado: la agenda de la emisora cambió (pedidos): se reemplaza y se guarda."""
        self._estaciones = [estacion if e.nombre == estacion.nombre else e for e in self._estaciones]
        if estacion.corrimiento or estacion.pedidos:
            self._estado.agendas[estacion.nombre] = agenda_de(estacion)
        else:
            self._estado.agendas.pop(estacion.nombre, None)
        self._guardar(self._estado)

    def _al_cambiar_agenda(self, estacion: Estacion, nuevo: Pedido | None) -> None:
        """El reproductor vio empezar un pedido (`nuevo`) o terminar los que había. Las pistas son de la radio (un
        rescan pudo cambiarlas mientras tanto); del reproductor se toman el corrimiento y los pedidos."""
        operacion = None
        with self._lock:
            if self._ajena is not None:        # un pedido en una ajena corre solo su copia en memoria
                usuario, suya, ajuste = self._ajena
                # `pistas` es el mismo objeto en la copia de la ajena y en lo que el reproductor deriva de ella; el
                # evento tardío de una propia del mismo nombre ("mi Rock") trae las pistas de la propia
                if estacion.nombre == suya.nombre and estacion.pistas is suya.pistas:
                    previos = suya.pedidos
                    self._ajena = (usuario, replace(suya, corrimiento=estacion.corrimiento,
                                                    pedidos=estacion.pedidos), ajuste)
                    if (nuevo is not None and self._corrige_el_inicio(previos, nuevo, True)
                            and (destino := self._compartida_para_operar())):
                        operacion = ({"op": "pedido_empezo", "id": nuevo.id, "inicio": nuevo.inicio}, destino)
                    self._revisar_distinta()
            else:
                suya = next((e for e in self._estaciones if e.nombre == estacion.nombre), None)
                previos = suya.pedidos if suya is not None else ()
                if suya is not None:
                    estacion = replace(suya, corrimiento=estacion.corrimiento, pedidos=estacion.pedidos)
                self._reemplazar(estacion)
                if (nuevo is not None and self._corrige_el_inicio(previos, nuevo, False)
                        and (destino := self._compartida_para_operar())
                        and destino[1].nombre == estacion.nombre):
                    operacion = ({"op": "pedido_empezo", "id": nuevo.id, "inicio": nuevo.inicio}, destino)
                self._revisar_distinta()
        if operacion is not None:
            self._operar(*operacion)
        if self._ajena is None and self._planificador_activo():      # fuera del lock, como al_rescan
            self._planificador.al_cambiar_agenda(estacion, nuevo)

    # --- agenda compartida: lo que sale hacia el sitio ---

    def _compartida_para_operar(self) -> tuple[str | None, Estacion] | None:
        """Con el lock tomado: `(dueño o None si es de esta cuenta, la emisora con su agenda)` si lo que suena comparte su
        agenda con el sitio y hay por dónde mandarle operaciones: una propia publicada (de Spotify o de carpetas: las de
        carpetas solo saltan), o una ajena de Spotify que acepta peticiones. Si no, None: los pedidos y los saltos se quedan
        en la agenda de esta PC."""
        if self.operar_agenda is None or not self.encendida:
            return None
        if self._ajena is not None:
            usuario, estacion, _ = self._ajena
            return (usuario, estacion) if estacion.fuente == "spotify" and estacion.peticiones else None
        estacion = next((e for e in self._estaciones if e.nombre == self._estado.estacion), None)
        if estacion is None or estacion.fuente not in ("spotify", "carpeta") or not self.publicada(estacion.nombre):
            return None
        return None, estacion

    def _operar(self, op: dict, destino: tuple[str | None, Estacion]) -> None:
        """Le pasa la operación al sitio (por el puente, que la encola y no espera): `usuario` es el dueño de la emisora (None:
        el de esta cuenta, lo completa el puente). Los instantes (`inicio`, `en`) van en el reloj del sitio: los de una
        ajena ya lo están (suena con el ajuste de ese reloj) y los de una propia se pasan con el desfase. Fuera del lock de la
        radio."""
        usuario, estacion = destino
        if usuario is None:
            desfase_sitio = self._desfase_del_sitio()
            op = {**op, **{campo: op[campo] + desfase_sitio for campo in ("inicio", "en") if campo in op}}
        try:
            self.operar_agenda({**op, "usuario": usuario, "emisora": estacion.nombre})
        except Exception:
            _log.exception("no se pudo mandar al sitio la operación %r de %r", op.get("op"), estacion.nombre)

    def operacion_rechazada(self, op: dict, error: str) -> None:
        """El sitio no hizo una operación nuestra. Un pedido encolado en una emisora ajena sigue sonando solo para esta PC (la
        agenda del sitio no lo borra) y, si el motivo es de los que se le explican a la persona (`tope`, `largo`,
        `cerrada`), se le deja un aviso; el resto es un error genérico que solo queda en el log. Uno del dueño en su propia
        emisora (`usuario` None) también queda solo en esta PC, sea cual sea el motivo."""
        _log.info("el sitio rechazó %r de %r: %s", op.get("op"), str(op.get("emisora"))[:40], error)
        usuario, emisora, tema = op.get("usuario"), op.get("emisora"), op.get("tema")
        if op.get("op") != "pedido_encolado" or not isinstance(emisora, str) or not isinstance(tema, dict):
            return
        with self._lock:
            self._revisar_distinta()
            if usuario is not None and isinstance(tema.get("uri"), str):
                if len(self._rechazados) >= _MAX_RECHAZADOS:
                    self._rechazados.clear()
                self._rechazados.add((usuario, emisora, tema["uri"]))
            if usuario is None:
                self._dejar_aviso(emisora, f'Tu pedido en "{emisora}" no llegó al sitio: suena solo en esta PC')
                return
            motivo = _MOTIVOS_DE_RECHAZO.get(error)
            if motivo is not None:
                self._dejar_aviso(emisora, f'Tu pedido en "{emisora}" suena solo para vos: {motivo.format(emisora=emisora)}')

    def _al_encolado(self, pista: Pista, estacion: Estacion, fin_actual: float) -> None:
        """Encolaron un tema que va a sonar cuando termine el actual (`fin_actual`, epoch)."""
        if self._planificador_activo() and self._ajena is None:
            self._planificador.al_encolado(pista, estacion, fin_actual)
        with self._lock:
            destino = self._compartida_para_operar()
        if destino is not None:
            self._operar({"op": "pedido_encolado", "tema": _tema_de(pista), "inicio": fin_actual}, destino)

    def _al_desencolado(self, clave: str) -> None:
        """Sacaron de la cola de la app el tema encolado que iba a sonar."""
        if self._planificador_activo() and self._ajena is None:
            self._planificador.al_desencolado(clave)
        with self._lock:
            destino = self._compartida_para_operar()
            if destino is None:
                return
            ahora = self._reloj() + (self._ajena[2] if self._ajena is not None else 0.0)
            mio = self.usuario()
            pedido = next((p for p in destino[1].pedidos if p.id and p.pista.clave == clave and p.inicio > ahora
                           and (mio is None or p.de == mio)), None)
            if pedido is None:
                # el sitio todavía no agendó el pedido (o no lo tiene su id): cuando llegue la agenda con él se lo saca
                if len(self._sacados) >= _MAX_PENDIENTES:
                    self._sacados.clear()
                self._sacados.setdefault((destino[0], destino[1].nombre), {})[clave] = self._reloj()
        if pedido is not None:
            self._operar({"op": "pedido_sacado", "id": pedido.id}, destino)

    def _al_salto(self, estacion: Estacion, en: float, tema: str | None = None) -> None:
        """Soloist no pudo cargar un tema y pasó al siguiente (la agenda local se corrió para que lo que suena empiece ya). En
        una propia compartida eso lo tiene que saber el sitio: si no, la próxima agenda que reparta le devolvería el tema que
        no carga y la radio entraría en un bucle. En una ajena es solo de esta PC. `tema` es la clave del que suena ahora: el
        sitio, si no es el que le sigue a su salto, saltea hasta encontrarlo."""
        with self._lock:
            destino = self._compartida_para_operar()
            if destino is None or self._ajena is not None or destino[1].nombre != estacion.nombre:
                return
        self._operar(self._saltar_a(en, tema, destino[1]), destino)

    @staticmethod
    def _saltar_a(en: float, tema: str | None, estacion: Estacion) -> dict:
        """La operación `saltar` en `en`, con el tema que se espera que siga si la emisora es de Spotify (en una de carpetas la
        clave local no es la que conoce el sitio)."""
        return {"op": "saltar", "en": en, **({"destino": tema} if tema and estacion.fuente == "spotify" else {})}

    def _al_corte_de_pedido(self, estacion: Estacion, pedido: Pedido, en: float, tema: str | None = None) -> None:
        """Cortaron desde la app de Spotify un pedido que sonaba, antes de su final: el sitio tiene que enterarse (si no, su
        agenda lo seguiría contando hasta el final y la próxima que reparta lo volvería a poner). En una propia vale cualquier
        pedido que el sitio tenga; en una ajena, solo uno propio (el sitio no acepta otro de un oyente). Un pedido que el sitio
        no tiene (sin id) es solo de esta PC: no hay nada que cortar allá."""
        with self._lock:
            destino = self._compartida_para_operar()
            if destino is None or destino[1].nombre != estacion.nombre or pedido.id is None:
                return
            if destino[0] is not None:
                mio = self.usuario()
                if mio is None or pedido.de != mio:
                    return
        self._operar(self._saltar_a(en, tema, destino[1]), destino)

    def _medir_desfase(self, pista, estacion) -> float:
        """Mide cuánto va la música real respecto del reloj al empezar `pista` y se lo devuelve al locutor (0 si no se
        puede medir: el primer tema tras sintonizar sale alineado con el reloj, o el tema no está en la agenda)."""
        with self._lock_dj:
            if self._primera_pista:
                self._primera_pista = False
                return 0.0
            ajuste = self._ajena[2] if self._ajena is not None else 0.0      # una ajena está en el reloj del sitio
            valor = desfase(estacion, pista, self._reloj() + ajuste)
            self._desfase = valor
        umbral = self._configuracion_dj(estacion.nombre).desfase_aviso_segundos
        if valor is not None and abs(valor) > umbral:
            _log.warning("desfase de %.1f s entre la música real y el reloj en %r", valor, estacion.nombre)
        return valor if valor is not None else 0.0

    def dj_estado(self) -> dict:
        if self._dj is None:
            return {"activo": False, "hablando": False, "desfase_segundos": None, "intervenciones": [],
                    "planificador": None}
        ahora = self._reloj()
        return {
            "activo": self._fabrica_dj,
            "hablando": self._dj.hablando,
            "desfase_segundos": self._desfase,
            "intervenciones": [
                {"estacion": i.estacion, "inicio": i.inicio, "duracion": i.duracion, "texto": i.texto,
                 "en_segundos": round(i.inicio - ahora, 1)}
                for i in self._dj.vigentes()],
            "planificador": self._planificador.estado() if self._planificador is not None else None,
        } | ({"compartido": self._compartido.estado()} if self._compartido is not None else {})

    def dj_pedir(self, en_segundos: float = 20.0) -> dict:
        """Le pide una intervención de verdad al servicio DJ para el primer tema que arranque dentro de
        `en_segundos` o más, sin esperar a la frecuencia."""
        if self._compartido is not None:
            with self._lock:
                compartida = self.encendida and self._clave_compartida is not None
                if compartida and self._ajena is not None:
                    raise DJInactivo(AJENA)
            if compartida:       # un corte extra, reservado en el sitio (solo el dueño)
                return self._compartido.pedir_ahora(en_segundos)
        if self._planificador is None:
            raise DJInactivo("el DJ no está activo o no tiene la url del servicio")
        with self._lock:
            if not self.encendida or (self._ajena is None and self._estado.estacion is None):
                raise RadioApagada("no hay una estación sintonizada")
            self._requerir_propia()
        return self._planificador.pedir_ahora(en_segundos)

    def dj_limpiar(self, estacion: str | None = None) -> dict:
        """Vacía las intervenciones reservadas del DJ (todas, o las de `estacion`), borra sus clips y cancela el pedido en
        curso del planificador (también en el servicio DJ), sin parar la radio. No toca la que está sonando. Las voces
        compartidas bajadas de esas emisoras también se olvidan (si el sitio las reenvía, entran por el flujo de siempre).
        `EstacionInexistente` si `estacion` no existe."""
        if self._dj is None:
            raise DJInactivo("el DJ está apagado")
        with self._lock:
            nombre = self._buscar(estacion).nombre if estacion else None
        # primero lo que está por llegar (el pedido en curso), después lo reservado y por último los archivos compartidos
        cancelado = self._planificador.limpiar(nombre) if self._planificador is not None else False
        quitadas, clips, conservadas = self._dj.vaciar(nombre)
        if self._compartido is not None:
            clips += self._compartido.olvidar_voces(nombre)
        return {"estacion": nombre, "intervenciones": len(quitadas), "clips": clips, "conservadas": conservadas,
                "pedido_cancelado": bool(cancelado)}

    def dj_modo(self, nuevo: str | None = None) -> dict:
        """Muestra o cambia cómo redacta el servicio DJ (plantillas | llm)."""
        if self._planificador is None:
            raise DJInactivo("el DJ no está activo o no tiene la url del servicio")
        return self._planificador.modo(nuevo)

    def dj_probar(self, audio: Path | None = None, en_segundos: float = 20.0) -> dict:
        """Registra una intervención de prueba en la próxima transición de la estación sintonizada."""
        if self._dj is None or not self._fabrica_dj:
            raise DJInactivo("el DJ está apagado")
        with self._lock:
            if not self.encendida or (self._ajena is None and self._estado.estacion is None):
                raise RadioApagada("no hay una estación sintonizada")
            self._requerir_propia()
            estacion = next((e for e in self._estaciones if e.nombre == self._estado.estacion), None)
            if estacion is None:
                raise RadioApagada("no hay una estación sintonizada")
            cfg = self._configuracion_dj(estacion.nombre)
            origen = Path(audio) if audio else None
            if origen is not None and not origen.is_file():
                raise ValueError(f"no existe el audio {origen}")
            self._dir_clips.mkdir(parents=True, exist_ok=True)
            clip = self._dir_clips / f"{uuid.uuid4().hex}{(origen.suffix if origen else '.wav')}"
            try:
                if origen is not None:
                    shutil.copyfile(origen, clip)
                else:
                    generar_clip_de_prueba(clip, 8.0)
                info = mutagen.File(clip)
                if info is None or not info.info.length:
                    raise ValueError(f"no se puede leer el audio {origen or clip}")
                duracion = float(info.info.length)
                if duracion > cfg.duracion_maxima_segundos:
                    raise ValueError(f"el clip dura {duracion:.1f} s y el máximo es "
                                     f"{cfg.duracion_maxima_segundos:g} s")
                ahora = self._reloj()
                for pista, inicio_tema in islice(transiciones(estacion, ahora), 20):
                    inicio = inicio_tema + cfg.retraso_voz_segundos
                    if inicio < ahora + en_segundos:
                        continue
                    try:
                        self._dj.registrar(Intervencion(uuid.uuid4().hex, estacion.nombre, inicio, duracion,
                                                        clip, "(clip de prueba)", pista.clave))
                    except ValueError:
                        continue     # ese hueco ya está ocupado
                    return {"estacion": estacion.nombre, "inicio": inicio, "duracion": duracion,
                            "pista_destino": pista.clave, "en_segundos": round(inicio - ahora, 1)}
                raise ValueError("no hay un hueco libre en las próximas transiciones")
            except BaseException:
                clip.unlink(missing_ok=True)
                raise

    def _al_fallar(self, estacion, motivo: str | None = None) -> None:
        """Una emisora no puede sonar. En vez de apagar la radio: 1) se prueba con otra emisora (una sola vez seguida);
        2) si no hay otra, o también falla, el último recurso (reiniciar el servicio); 3) recién si eso no se puede, se apaga.
        Si Spotify pasó a otro dispositivo no es una falla que rescatar: el usuario lo tomó, y sintonizar otra emisora de
        Spotify se lo volvería a sacar (y una de carpeta le sonaría encima). La radio se apaga y avisa."""
        with self._lock:
            if self._ajena is not None:
                # una ajena que falla no prueba otra ni reinicia el servicio: la radio se apaga con el aviso
                if not (self.encendida and estacion.nombre == self._ajena[1].nombre):
                    return
                self._apagar()
                alterna = None
                reinicia = False
            else:
                # el aviso llega con la estación que falló: si el usuario ya cambió, no se la toca
                if not (self.encendida and self._estado.estacion == estacion.nombre):
                    return
                cedida = motivo == OTRO_DISPOSITIVO
                alterna = None if self._probando_otra or cedida else self._alterna_de(estacion)
                if alterna is not None:
                    try:
                        self._sintonizar(alterna, oir_aca=False, por_falla=True)    # sin tocar el monitor ni el volumen
                    except Exception:
                        _log.exception("no se pudo pasar a la emisora %r tras fallar %r", alterna.nombre,
                                       estacion.nombre)
                        alterna = None
                reinicia = False
                if alterna is None:
                    reinicia = not cedida and self._pedir_ultimo_recurso(estacion, motivo)
                    if not reinicia:
                        self._apagar()
        if alterna is not None:
            texto = f"{motivo or 'no pudo sonar'} · se pasó a {alterna.nombre}"
        elif reinicia:
            texto = f"{motivo or 'no pudo sonar'} · reiniciando el servicio"
        else:
            texto = motivo or "no pudo sonar"
        with self._lock:
            self._dejar_aviso(estacion.nombre, texto)
        if self._avisar is None:
            return
        if alterna is not None or reinicia or motivo or self._ajena is not None:
            self._avisar(estacion.nombre, texto)

    def _pedir_ultimo_recurso(self, estacion, motivo: str | None) -> bool:
        if self.ultimo_recurso is None:
            return False
        try:
            return bool(self.ultimo_recurso(estacion, motivo))
        except Exception:
            _log.exception("el último recurso para %r falló", estacion.nombre)
            return False

    def _alterna_de(self, fallida) -> Estacion | None:
        """La emisora a probar cuando falla `fallida`: la siguiente de otra fuente (si Spotify anda mal, otra de Spotify casi
        seguro falla igual) o, si no hay, la siguiente."""
        nombres = [e.nombre for e in self._estaciones]
        if fallida.nombre not in nombres:
            return None
        i = nombres.index(fallida.nombre)
        otras = [self._estaciones[(i + k) % len(nombres)] for k in range(1, len(nombres))]
        otras = [e for e in otras if self._disponible(e)]
        distintas = [e for e in otras if e.fuente != fallida.fuente]
        return (distintas or otras or [None])[0]
