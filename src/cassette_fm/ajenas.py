"""Las emisoras de otras cadenas en esta PC: arma una `Estacion` con el catálogo y la agenda que manda el sitio central
y se la da a la `Radio`, y mantiene al día lo que el sitio avisa (agenda nueva, emisora quitada, directorio y presencia).

Una emisora se identifica por (usuario, nombre). Las de otras cadenas suenan sin DJ y sin planificador."""
import hashlib
import logging
import math
import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

from cassette_fm.biblioteca import Estacion, Pedido, Pista
from cassette_fm.reproductores import SOLO_PREMIUM, SpotifyNoConfigurado

_log = logging.getLogger("cassette_fm")
_MAX_CATALOGOS = 4        # catálogos de ajenas que se recuerdan (la sintonizada y alguna recién dejada)

SIN_SITIO = "no hay conexión con el sitio central"
NO_EXISTE = "esa emisora no existe"      # lo que contesta el sitio por una emisora que no está en la cadena


class SinSitio(Exception):
    """No hay conexión con el sitio central (o no contestó a tiempo)."""

    def __init__(self, mensaje: str = SIN_SITIO):
        super().__init__(mensaje)


class SinSpotify(Exception):
    """Una emisora de Spotify y esta PC no puede tocar Spotify (sin configurar o sin cuenta Premium)."""

    def __init__(self, mensaje: str = SOLO_PREMIUM):
        super().__init__(mensaje)


class EmisoraAjenaInexistente(Exception):
    """El sitio no tiene esa emisora en la cadena de ese usuario."""


def _numero(valor) -> float:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor):
        raise ValueError(f"número inválido: {valor!r}")
    return float(valor)


def _pista(d: dict) -> Pista:
    if not isinstance(d, dict) or not isinstance(d.get("uri"), str) or not d["uri"]:
        raise ValueError("tema sin URI")
    duracion = _numero(d.get("duracion"))
    if duracion <= 0:
        raise ValueError("tema sin duración")
    titulo = d.get("titulo")
    texto = lambda campo: d.get(campo) if isinstance(d.get(campo), str) else None
    return Pista(ruta=None, duracion=duracion, titulo=titulo if isinstance(titulo, str) else "", fuente="spotify",
                 artista=texto("artista"), cancion=texto("cancion"), album=texto("album"), isrc=texto("isrc"),
                 uri=d["uri"])


_ID_PIEZA = re.compile(r"[0-9a-f]{32}")


def _pista_mp3(d: dict, carpeta: Path, usuario: str) -> Pista:
    """Un tema de una emisora MP3 ajena: la pieza vive en la caché local, en un archivo cuyo nombre sale de un hash del
    usuario y del id (que es de 32 hexadecimales: nada de lo que manda el sitio forma parte de una ruta)."""
    if not isinstance(d, dict) or not isinstance(d.get("id"), str) or not _ID_PIEZA.fullmatch(d["id"]):
        raise ValueError("tema sin un id válido")
    duracion = _numero(d.get("duracion"))
    if duracion <= 0:
        raise ValueError("tema sin duración")
    titulo = d.get("titulo")
    texto = lambda campo: d.get(campo) if isinstance(d.get(campo), str) else None
    dueno = hashlib.sha256(usuario.encode("utf-8")).hexdigest()[:16]
    return Pista(ruta=carpeta / f"{dueno}-{d['id']}.opus", duracion=duracion,
                 titulo=titulo if isinstance(titulo, str) else "", fuente="pieza", artista=texto("artista"),
                 cancion=texto("cancion"), album=texto("album"), isrc=texto("isrc"), id_pieza=d["id"])


def estacion_de(nombre: str, catalogo: dict, agenda: dict | None, carpeta_piezas: Path | None = None,
                usuario: str = "") -> Estacion:
    """La emisora que el sitio describe: una pista por tema (en orden), con el corrimiento y los pedidos de la agenda (si
    hay). Una de Spotify trae una URI por tema; una MP3 (`"tipo": "mp3"`) un id, y sus pistas apuntan a archivos de
    `carpeta_piezas` (con la agenda en el orden del dueño: `orden_fijo`). `ValueError` si no hay temas o lo que llegó no
    tiene la forma esperada."""
    temas = catalogo.get("temas") if isinstance(catalogo, dict) else None
    if not isinstance(temas, list) or not temas:
        raise ValueError("la emisora no tiene temas")
    if catalogo.get("tipo") == "mp3":
        if carpeta_piezas is None:
            raise ValueError("no hay dónde guardar las piezas")
        if agenda is not None and not isinstance(agenda, dict):
            raise ValueError("agenda inválida")
        corrimiento = _numero((agenda or {}).get("corrimiento", 0.0))
        return Estacion(nombre, tuple(_pista_mp3(t, Path(carpeta_piezas), usuario) for t in temas), fuente="pieza",
                        corrimiento=corrimiento, orden_fijo=True)
    pistas = tuple(_pista(t) for t in temas)
    corrimiento, pedidos = agenda_del_sitio(agenda) if agenda is not None else (0.0, ())
    return Estacion(nombre, pistas, fuente="spotify", corrimiento=corrimiento, pedidos=pedidos,
                    peticiones=catalogo.get("peticiones", True) is not False)


def agenda_del_sitio(agenda: dict) -> tuple[float, tuple[Pedido, ...]]:
    """El corrimiento y los pedidos (en orden, con su `id` y su `de` si los trae) de una agenda como la guarda y la manda el
    sitio. `ValueError` si no tiene la forma esperada."""
    if not isinstance(agenda, dict):
        raise ValueError("agenda inválida")
    corrimiento = _numero(agenda.get("corrimiento", 0.0))
    lista = agenda.get("pedidos") or []
    if not isinstance(lista, list):
        raise ValueError("pedidos inválidos")
    texto = lambda p, campo: p.get(campo) if isinstance(p.get(campo), str) and p[campo] else None
    pedidos = sorted((Pedido(_pista(p["tema"]), _numero(p["inicio"]), texto(p, "id"), texto(p, "de")) for p in lista
                      if isinstance(p, dict) and "tema" in p and "inicio" in p), key=lambda p: p.inicio)
    return corrimiento, tuple(pedidos)


class Ajenas:
    """`pedir(usuario, nombre)`: le pide al sitio la emisora (el `emisora` completo, con `ok`). `propio()`: el usuario
    de la cuenta de esta PC. `desfase()`: hora del sitio − hora de esta PC (None si no se midió)."""

    def __init__(self, radio, pedir: Callable[[str, str], dict], propio: Callable[[], str | None],
                 desfase: Callable[[], float | None],
                 bajar_icono: Callable[[str, str, str], tuple[str, bytes] | None] | None = None,
                 carpeta_piezas: Path | None = None, bajada=None):
        self._radio = radio
        self._carpeta_piezas = carpeta_piezas
        self._bajada = bajada          # `BajadaPiezas`: baja las piezas de la emisora MP3 ajena que suena
        if bajada is not None:
            radio.escuchar_cambios(self._seguir_bajada)
        self._bajar_icono = bajar_icono
        self._pedir = pedir
        self._propio = propio
        self._desfase = desfase
        self._lock = threading.Lock()
        self._directorio: list[dict] | None = None
        self._presencia: list[dict] | None = None
        # los catálogos de las ajenas sintonizadas (por (usuario, emisora), los últimos pocos): la agenda que el sitio
        # empuja no lo trae. Por clave: el aviso de una emisora que ya no suena no pisa el de la que se sintoniza.
        self._catalogos: dict[tuple[str, str], dict] = {}
        # las voces compartidas (las enchufa el servicio al `DJCompartido`): un empuje `voz` del sitio y las voces vigentes que
        # trae la respuesta `emisora` al sintonizar o resincronizar
        self.al_voz: Callable[[dict], None] | None = None
        self.al_voces: Callable[[str, str, list], None] | None = None

    def bajar_icono(self, usuario: str, nombre: str, version: str) -> tuple[str, bytes] | None:
        """El logo de una emisora de otra cadena, del sitio (`(tipo, bytes)`), o None."""
        return self._bajar_icono(usuario, nombre, version) if self._bajar_icono is not None else None

    # --- lo que el sitio manda ---

    def directorio(self) -> list[dict] | None:
        with self._lock:
            return self._directorio

    def presencia(self) -> list[dict] | None:
        with self._lock:
            return self._presencia

    def sin_control(self) -> None:
        """Se cortó el control con el sitio: la presencia que quedó ya no vale (sin conexión no llegan los cambios y
        figuraría gente escuchando para siempre). El directorio se conserva: `rotar` lo usa."""
        with self._lock:
            self._presencia = None

    def dj_publicado(self, usuario: str, nombre: str) -> dict | None:
        """El `dj` que el dueño publicó para esa emisora (el del catálogo guardado, de la sintonizada o recién dejada):
        la config con la que se fabrica su voz (ver `dj_publicado.config_de`). None si no se sabe."""
        with self._lock:
            catalogo = self._catalogos.get((usuario, nombre))
        dj = catalogo.get("dj") if isinstance(catalogo, dict) else None
        return dj if isinstance(dj, dict) else None

    def _guardar_catalogo(self, usuario: str, nombre: str, catalogo: dict) -> None:
        with self._lock:
            self._catalogos.pop((usuario, nombre), None)
            self._catalogos[(usuario, nombre)] = catalogo
            while len(self._catalogos) > _MAX_CATALOGOS:
                del self._catalogos[next(iter(self._catalogos))]

    def al_mensaje(self, mensaje: dict) -> None:
        tipo = mensaje.get("tipo")
        if tipo == "directorio":
            if isinstance(mensaje.get("cadenas"), list):
                with self._lock:
                    self._directorio = mensaje["cadenas"]
        elif tipo == "presencia":
            if isinstance(mensaje.get("escuchando"), list):
                with self._lock:
                    self._presencia = mensaje["escuchando"]
        elif tipo == "voz":                    # la voz de un corte de la emisora que suena (la valida el DJ compartido)
            if self.al_voz is not None:
                self.al_voz(mensaje)
        elif tipo == "agenda_propia":          # la agenda de una emisora de esta cuenta, como la dejó el sitio
            nombre, agenda = mensaje.get("emisora"), mensaje.get("agenda")
            if isinstance(nombre, str) and isinstance(agenda, dict):
                try:
                    agenda_del_sitio(agenda)      # que tenga la forma: la radio no recibe basura
                except (ValueError, KeyError, TypeError) as e:
                    _log.warning("el sitio mandó la agenda de %r y no se entiende (%s); se ignora", nombre[:40], e)
                    return
                self._radio.actualizar_propia(nombre, agenda)
        elif tipo in ("agenda_ajena", "emisora", "emisora_quitada"):
            usuario, nombre = mensaje.get("usuario"), mensaje.get("emisora")
            if not isinstance(usuario, str) or not isinstance(nombre, str):
                return
            if self._radio.sintonia() != (usuario, nombre):        # solo la sintonizada (o recordada)
                return
            if tipo == "emisora_quitada":
                with self._lock:
                    self._catalogos.pop((usuario, nombre), None)
                self._radio.quitar_ajena(usuario, nombre)
            else:
                self._actualizar(tipo, usuario, nombre, mensaje)

    def _actualizar(self, tipo: str, usuario: str, nombre: str, mensaje: dict) -> None:
        if tipo == "emisora":
            catalogo = mensaje.get("catalogo")
        else:
            with self._lock:
                catalogo = self._catalogos.get((usuario, nombre))
            if catalogo is None:
                return
        try:
            estacion = estacion_de(nombre, catalogo, mensaje.get("agenda"), self._carpeta_piezas, usuario)
        except (ValueError, KeyError, TypeError) as e:
            _log.warning("el sitio mandó una emisora de %s que no se entiende (%s); se ignora", usuario, e)
            return
        self._guardar_catalogo(usuario, nombre, catalogo)
        self._radio.actualizar_ajena(usuario, estacion)
        self._seguir_bajada()

    def _seguir_bajada(self) -> None:
        """La bajada de piezas sigue a la emisora MP3 ajena que suena y se detiene con cualquier otra cosa (otra emisora,
        una propia, la radio apagada). Es idempotente: la radio lo avisa en cada cambio."""
        if self._bajada is None:
            return
        ajena = self._radio.ajena_sonando()
        if ajena is None or ajena[1].fuente != "pieza":
            self._bajada.dejar()
        else:
            self._bajada.seguir(ajena[0], ajena[1], ajena[2])

    # --- sintonizar ---

    def sintonizar(self, usuario: str | None, nombre: str, oir_aca: bool = True, timeout: float | None = None) -> None:
        """Una emisora propia (con `usuario` None, o el de esta cuenta y que esta PC la tenga) va directo a la radio; las
        demás se piden al sitio (esperando su respuesta `timeout` segundos, o lo de siempre). `SinSitio` si no hay
        conexión (la radio no cambia); `SinSpotify` si esta PC no tiene Spotify."""
        if usuario is None or (usuario == self._propio() and nombre in [e.nombre for e in self._radio.estaciones()]):
            try:
                self._radio.sintonizar(nombre, oir_aca)
            except SpotifyNoConfigurado:
                raise SinSpotify() from None
            return
        if self._tipo_en_directorio(usuario, nombre) == "spotify" and not self._puede_spotify():
            raise SinSpotify()             # sin pedirle nada al sitio
        respuesta = self._pedir(usuario, nombre) if timeout is None else self._pedir(usuario, nombre, timeout=timeout)
        if not respuesta.get("ok"):
            error = respuesta.get("error")
            raise EmisoraAjenaInexistente(error if isinstance(error, str) and error else NO_EXISTE)
        estacion, ajuste = self._de_la_respuesta(usuario, nombre, respuesta)
        self._guardar_catalogo(usuario, nombre, respuesta["catalogo"])
        try:
            self._radio.sintonizar_ajena(usuario, estacion, ajuste_reloj=ajuste, oir_aca=oir_aca)
        except SpotifyNoConfigurado:
            raise SinSpotify() from None
        self._pasar_voces(usuario, nombre, respuesta)
        self._seguir_bajada()

    def _puede_spotify(self) -> bool:
        return bool(self._radio.estado().get("spotify", True))

    def _tipo_en_directorio(self, usuario: str, nombre: str) -> str | None:
        """El `tipo` ("spotify" o "mp3") que el directorio dice de esa emisora; None si no está o no lo dice."""
        for c in self.directorio() or []:
            if isinstance(c, dict) and c.get("usuario") == usuario:
                for e in c.get("emisoras") or []:
                    if isinstance(e, dict) and e.get("nombre") == nombre:
                        return e.get("tipo")
        return None

    def _de_la_respuesta(self, usuario: str, nombre: str, respuesta: dict) -> tuple[Estacion, float]:
        """La emisora y el ajuste del reloj de una respuesta `emisora` con `ok`: la agenda es del sitio y está en su reloj (el
        dueño también la toma así: `Radio.actualizar_propia`), así que se suena con el desfase de esta PC respecto del sitio,
        sin tener en cuenta el de la PC del dueño."""
        try:
            estacion = estacion_de(nombre, respuesta.get("catalogo"), respuesta.get("agenda"), self._carpeta_piezas,
                                   usuario)
            ajuste = _numero(self._desfase() or 0.0)
        except (ValueError, KeyError, TypeError) as e:
            _log.warning("el sitio mandó la emisora %r de %s y no se entiende (%s)", nombre, usuario, e)
            raise EmisoraAjenaInexistente("esa emisora no tiene temas que se puedan escuchar") from None
        return estacion, ajuste

    def resincronizar(self) -> None:
        """Tras reconectar con el sitio: si suena una emisora de otra cadena, se la vuelve a pedir (una vez) por lo que
        cambió mientras no había control. Con la respuesta se actualizan la agenda, el catálogo y el ajuste del reloj; si
        la emisora ya no existe se quita (la radio se apaga con su aviso); cualquier otro fallo no hace nada."""
        actual = self._radio.sintonia()
        if actual is None or actual[0] is None:
            return
        usuario, nombre = actual
        try:
            respuesta = self._pedir(usuario, nombre)
        except SinSitio:
            return
        if not respuesta.get("ok"):
            if respuesta.get("error") == NO_EXISTE:
                with self._lock:
                    self._catalogos.pop((usuario, nombre), None)
                self._radio.quitar_ajena(usuario, nombre)
            return
        try:
            estacion, ajuste = self._de_la_respuesta(usuario, nombre, respuesta)
        except EmisoraAjenaInexistente:
            return
        if self._radio.sintonia() != (usuario, nombre):          # cambió de emisora mientras se esperaba
            return
        self._guardar_catalogo(usuario, nombre, respuesta["catalogo"])
        self._radio.actualizar_ajena(usuario, estacion, ajuste_reloj=ajuste)
        self._pasar_voces(usuario, nombre, respuesta)
        self._seguir_bajada()

    def _pasar_voces(self, usuario: str, nombre: str, respuesta: dict) -> None:
        """Las voces vigentes de la emisora que trae su `emisora` (ya con la emisora sintonizada en la radio)."""
        voces = respuesta.get("voces")
        if self.al_voces is not None and isinstance(voces, list) and voces:
            self.al_voces(usuario, nombre, voces)

    def rotar(self, paso: int, oir_aca: bool) -> None:
        """La emisora siguiente (paso +1) o anterior (-1) de la cadena de la ajena sintonizada, dando la vuelta."""
        actual = self._radio.sintonia()
        directorio = self.directorio()
        if actual is None or actual[0] is None:
            raise EmisoraAjenaInexistente("no hay una emisora de otra cadena sintonizada")
        if directorio is None:
            raise SinSitio()
        usuario, nombre = actual
        emisoras = next(([e for e in c.get("emisoras") or [] if isinstance(e, dict) and "nombre" in e]
                         for c in directorio if isinstance(c, dict) and c.get("usuario") == usuario), [])
        nombres = [e["nombre"] for e in emisoras]
        if nombre not in nombres:
            raise EmisoraAjenaInexistente("esa emisora ya no está en la cadena")
        sin_spotify = {e["nombre"] for e in emisoras if e.get("tipo") == "spotify"} if not self._puede_spotify() else set()
        i, n = nombres.index(nombre), len(nombres)
        # las de Spotify sin Premium se saltean; si no queda ninguna (ni la actual, que cierra la vuelta), no hay a dónde ir
        destino = next((nombres[(i + paso * k) % n] for k in range(1, n + 1)
                        if nombres[(i + paso * k) % n] not in sin_spotify), None)
        if destino is None:
            raise SinSpotify()
        self.sintonizar(usuario, destino, oir_aca)


_EXTENSIONES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}
_ESPERA_SIN_LOGO = 60.0          # tras un fallo al bajar un logo, cuánto se espera para volver a intentar


def version_segura(version: str) -> str:
    """La versión de un logo (la manda el sitio) apta para un nombre de archivo o un encabezado: sin saltos ni barras."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", version)[:48]


class IconosAjenos:
    """La caché en disco de los logos de las emisoras de otras cadenas. `bajar(usuario, nombre, versión)` devuelve
    `(tipo, bytes)` o None. Cada logo se baja una sola vez por versión: el archivo es `<sha256 de usuario/nombre>-<versión>`
    más la extensión de su tipo (al llegar una versión nueva se borra la vieja). Un fallo se recuerda un minuto, para que
    un logo que no está no le pegue al sitio en cada pedido."""

    def __init__(self, carpeta: Path, bajar: Callable[[str, str, str], tuple[str, bytes] | None],
                 reloj: Callable[[], float] = time.monotonic):
        self._carpeta = Path(carpeta)
        self._bajar = bajar
        self._reloj = reloj
        self._lock = threading.Lock()          # solo `_fallos` y `_candados`: nunca se sostiene mientras se baja
        self._fallos: dict[tuple[str, str, str], float] = {}
        self._candados: dict[tuple[str, str, str], threading.Lock] = {}      # uno por logo que se está bajando

    def _en_cache(self, base: str, sufijo: str) -> Path | None:
        try:
            for archivo in sorted(self._carpeta.glob(f"{base}{sufijo}.*")):
                if archivo.suffix in _EXTENSIONES.values():
                    return archivo
        except OSError:
            pass
        return None

    def ruta(self, usuario: str, nombre: str, version: str) -> Path | None:
        """El archivo del logo (bajándolo si hace falta) o None. Un acierto de caché no espera a nadie; las bajadas se
        serializan por logo, así una lenta no frena a los demás pedidos."""
        base = hashlib.sha256(f"{usuario}/{nombre}".encode()).hexdigest()
        sufijo = "-" + version_segura(version)
        archivo = self._en_cache(base, sufijo)
        if archivo is not None:
            return archivo
        clave = (usuario, nombre, version)
        with self._lock:
            if self._reciente_fallo(clave):
                return None
            candado = self._candados.setdefault(clave, threading.Lock())
        try:
            with candado:
                archivo = self._en_cache(base, sufijo)            # otro pedido del mismo logo ya lo bajó
                if archivo is not None:
                    return archivo
                with self._lock:
                    if self._reciente_fallo(clave):
                        return None
                return self._bajar_y_guardar(clave, base, sufijo)
        finally:
            with self._lock:
                self._candados.pop(clave, None)

    def _reciente_fallo(self, clave: tuple[str, str, str]) -> bool:
        """Con `self._lock` tomado."""
        desde = self._fallos.get(clave)
        if desde is None:
            return False
        if self._reloj() < desde + _ESPERA_SIN_LOGO:
            return True
        del self._fallos[clave]
        return False

    def _bajar_y_guardar(self, clave: tuple[str, str, str], base: str, sufijo: str) -> Path | None:
        usuario, nombre, version = clave
        try:
            bajado = self._bajar(usuario, nombre, version)
            extension = _EXTENSIONES.get(bajado[0]) if bajado else None
            if extension is None:
                raise ValueError("sin logo")
            destino = self._carpeta / f"{base}{sufijo}{extension}"
            self._carpeta.mkdir(parents=True, exist_ok=True)
            temporal = destino.with_name(destino.name + ".tmp")
            temporal.write_bytes(bajado[1])
            os.replace(temporal, destino)
        except Exception as e:
            if not isinstance(e, ValueError):
                _log.warning("no se pudo bajar el logo de una emisora de otra cadena: %s", type(e).__name__)
            with self._lock:
                self._fallos[clave] = self._reloj()
            return None
        for vieja in self._carpeta.glob(f"{base}-*"):
            if vieja != destino:
                vieja.unlink(missing_ok=True)
        return destino
