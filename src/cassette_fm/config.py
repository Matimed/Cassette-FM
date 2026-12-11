import json
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path

from cassette_fm.posiciones import POSICIONES


class ErrorConfig(Exception):
    pass


@dataclass(frozen=True)
class Frecuencia:
    """Cada cuánto habla el DJ: entre `min` y `max` temas (o minutos) desde la última intervención."""
    modo: str = "temas"   # "temas" | "minutos"
    min: float = 2.0
    max: float = 3.0


@dataclass(frozen=True)
class ConfigDJ:
    """Parámetros del DJ; todos se pueden pisar por estación (`[dj.estaciones."X"]`)."""
    activo: bool = False   # false: esta PC no fabrica voces (ni planificador ni cliente del DJ) pero igual oye las de otros
    fabricar_para_otros: bool = True   # false: esta PC solo fabrica las voces de sus emisoras propias (las ajenas las oye igual)
    duracion_maxima_segundos: float = 15.0
    retraso_voz_segundos: float = 1.0
    nivel_musica_con_voz: float = 0.6   # en la escala del volumen de mpv (cúbica): 0.6 ≈ 13 dB más bajo
    rampa_bajada_segundos: float = 0.4
    rampa_subida_segundos: float = 1.0
    minimo_restante_segundos: float = 1.5
    tolerancia_desfase_segundos: float = 60.0
    desfase_aviso_segundos: float = 5.0
    margen_seguridad_voz_segundos: float = 2.0   # el temporizador que restaura la música espera esto de más
    url: str = ""   # servicio DJ (cassette-dj); vacío = la radio no planifica intervenciones
    margen_minutos: float = 6.0   # antes de esto no se agenda nada (da tiempo a generar el clip)
    frecuencia: Frecuencia = Frecuencia()
    voz: str = "af_heart"
    idioma: str = "en"
    personalidad: str = ""
    timeout_http_segundos: float = 10.0
    espera_reintento_segundos: float = 5.0   # primera espera tras un fallo del servicio
    espera_reintento_maxima_segundos: float = 300.0   # tope de la espera creciente
    espera_trabajo_maxima_segundos: float = 600.0   # un trabajo que tarda más que esto se cancela
    velocidad: float | None = None   # velocidad de la voz de la estación (0,5 a 2); None = la del servicio
    ganancia_voz_db: float = 7.5    # sube y comprime la voz de Kokoro (sale mucho más baja que la música, normalizada a -14 LUFS); 0 = sin filtro
    recientes_cantidad: int = 6   # cuántos ingredientes recordar por estación
    peticion_margen_segundos: float = 30.0   # con menos que esto hasta el pedido, se anuncia después (no antes)
    posicion_voz: str = "mixto"   # dónde cae la voz respecto del corte entre temas: inicio | entre | final | mixto (al azar)
    fraccion_entre_min: float = 0.3   # en "entre": qué parte del clip suena antes del corte (entre 0 y 1)
    fraccion_entre_max: float = 0.7
    final_antes_min_segundos: float = 0.0   # en "final": cuántos segundos antes del corte termina la voz
    final_antes_max_segundos: float = 2.0


@dataclass(frozen=True)
class ConfigSpotify:
    """La app de desarrollador de Spotify (PKCE, sin secreto) y adónde hablarle."""
    client_id: str = "c8f7703801e64bc890d65527fc620248"
    puerto_login: int = 8888        # redirect http://127.0.0.1:<puerto>/callback (registrado en la app)
    timeout_segundos: float = 10.0
    cuentas_url: str = "https://accounts.spotify.com"
    api_url: str = "https://api.spotify.com/v1"
    activo: bool = True                       # false: las emisoras de Spotify se ignoran y Soloist no se usa
    soloist_ws: str = "ws://127.0.0.1:9787"   # WebSocket local de Soloist (servicio cassette-soloist)
    soloist_bin: Path = Path.home() / ".local/share/cassette-fm/soloist/bin/soloist"
    nombre_dispositivo: str = "cassette-fm"   # nombre de Soloist como dispositivo de Spotify
    ajuste_volumen_db: float = 0.0            # para que Spotify suene tan fuerte como las locales (scripts/herramientas/calibrar-spotify.py)
    uris_por_pedido: int = 100                # temas que se le mandan a Spotify de una vez (no se usa la cola)
    tolerancia_resync_segundos: float = 3.0   # desfase con el reloj que hace re-sintonizar al empezar un tema


@dataclass(frozen=True)
class ConfigLan:
    """Escuchar la radio desde otra PC propia (lan_server.py): apagado por defecto."""
    activo: bool = False
    puerto: int = 8765
    escuchar: str = "auto"      # "auto" = la IP de Tailscale si existe, si no todas las interfaces; o una IP concreta
    max_oyentes: int = 4


@dataclass(frozen=True)
class Config:
    raiz_musica: Path = Path.home() / "Música"
    puerto: int = 7710
    avisos: bool = False                   # notificación al cambiar de emisora (el applet ya la muestra)
    bus_audio: bool = True                 # todo el audio sale a un sink virtual (radio_virtual); ver audio_router.py
    normalizar: bool = True   # ganancia por tema (medida una vez, en segundo plano): parejiza el volumen entre temas
    ajuste_volumen_db: float = 0.0   # nivel de las emisoras locales (y la estática) frente a la voz y Spotify, en el bus
    segundos_hasta_dormir: float = 60.0   # sin oyentes tanto tiempo, la radio se duerme sola (ver vigilante.py)
    bus_nombre: str = "radio_virtual"      # el sink del bus de audio; otro nombre deja convivir dos instancias
    mpris: bool = True                     # anunciarse por MPRIS y pedir las teclas multimedia (no en la de desarrollo)
    ventana_mp3: int = 20                  # cuántos temas por delante sube esta PC de una emisora de carpeta que otra PC escucha
    subida_piezas_kbps: int = 4000         # tope de velocidad al subir esas piezas al sitio (kilobits por segundo)
    cache_piezas_mb: int = 1024            # tope de la caché local de piezas de emisoras MP3 de otras PCs
    invitados_max: int = 3                 # invitados (sin cuenta, con un link tuyo) que escuchan a la vez por WebRTC
    dj: ConfigDJ = ConfigDJ()
    estaciones_dj: Mapping[str, ConfigDJ] = field(default_factory=dict)   # overrides ya fusionados
    spotify: ConfigSpotify = ConfigSpotify()
    lan: ConfigLan = ConfigLan()


def configuracion_dj(config: Config, estacion: str) -> ConfigDJ:
    return config.estaciones_dj.get(estacion, config.dj)


@dataclass
class Estado:
    estacion: str | None = None
    volumen: int = 70
    monitor_local: bool = True    # con el bus de audio: si la radio se escucha en los parlantes de esta PC
    locutor_muteado: bool = False   # no se oyen las voces del locutor en esta radio (lo cambia la web o `cassette locutor`)
    # por emisora: {"corrimiento": s, "pedidos": [{"inicio", "uri", "ruta", "duracion", "titulo", ...}]}
    agendas: dict[str, dict] = field(default_factory=dict)


def _es_numero(valor) -> bool:
    return isinstance(valor, (int, float)) and not isinstance(valor, bool) and valor == valor


def _agenda_valida(datos) -> bool:
    if not isinstance(datos, dict) or not _es_numero(datos.get("corrimiento")):
        return False
    pedidos = datos.get("pedidos", [])
    return isinstance(pedidos, list) and all(
        isinstance(p, dict) and _es_numero(p.get("inicio")) and _es_numero(p.get("duracion")) and p["duracion"] > 0
        and isinstance(p.get("titulo"), str) for p in pedidos)


@dataclass(frozen=True)
class Rutas:
    config: Path
    estado: Path
    cache: Path
    runtime: Path

    @property
    def emisoras(self) -> Path:
        return self.config.with_name("estaciones.json")

    @property
    def reinicio(self) -> Path:
        """El marcador del último reinicio por una emisora que no sonaba (ver recuperacion.py)."""
        return self.estado.with_name("reinicio.json")

    @property
    def spotify_token(self) -> Path:
        return self.estado.with_name("spotify-token.json")

    @property
    def spotify_cache(self) -> Path:
        return self.cache.with_name("spotify.json")

    @property
    def intervenciones(self) -> Path:
        return self.estado.parent / "intervenciones.json"

    @property
    def logos_playlists(self) -> Path:
        """Los logos automáticos de las emisoras de Spotify (la imagen de su playlist: ver logos_playlists.py)."""
        return self.cache.parent / "logos-playlists"

    @property
    def clips(self) -> Path:
        return self.cache.parent / "dj"

    @property
    def lan_token(self) -> Path:
        return self.config.with_name("lan.token")

    @property
    def cuenta(self) -> Path:
        """La cuenta del sitio central de esta PC (sitio, usuario, número de PC); sin secretos."""
        return self.config.with_name("cuenta.json")

    @property
    def cuenta_token(self) -> Path:
        """La clave de esta PC en el sitio central (modo 600)."""
        return self.config.with_name("cuenta.token")

    @property
    def secreto_piezas(self) -> Path:
        """El secreto local con el que se calculan los ids de los temas publicados (modo 600; ver piezas.py)."""
        return self.config.with_name("piezas.secreto")

    @property
    def planificador(self) -> Path:
        return self.estado.parent / "planificador.json"


def _xdg(variable: str, por_defecto: Path) -> Path:
    valor = os.environ.get(variable)
    return Path(valor) if valor else por_defecto


def instancia() -> str:
    """`CASSETTE_INSTANCIA=dev` deja correr una instancia de desarrollo al lado de la de siempre: sus sockets y sus
    unidades de systemd llevan ese sufijo (docs/prueba-sitio-dev.md). Vacía o sin definir: la de siempre ("")."""
    valor = os.environ.get("CASSETTE_INSTANCIA", "")
    if valor and not _NOMBRE_INSTANCIA.fullmatch(valor):
        raise ErrorConfig("CASSETTE_INSTANCIA tiene que ser de 1 a 20 minúsculas, números o '-' (p. ej. dev)")
    return valor


def unidad(nombre: str) -> str:
    """El nombre de una unidad de systemd propia de esta instancia (`cassette-fm` → `cassette-fm-dev`)."""
    sufijo = instancia()
    return f"{nombre}-{sufijo}" if sufijo else nombre


def rutas() -> Rutas:
    home = Path.home()
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    carpeta = unidad("cassette-fm")
    return Rutas(
        config=_xdg("XDG_CONFIG_HOME", home / ".config") / "cassette-fm" / "config.toml",
        estado=_xdg("XDG_STATE_HOME", home / ".local" / "state") / "cassette-fm" / "estado.json",
        cache=_xdg("XDG_CACHE_HOME", home / ".cache") / "cassette-fm" / "duraciones.json",
        runtime=(Path(runtime) / carpeta if runtime
                 else Path(f"/tmp/{carpeta}-{os.getuid()}")),
    )


_NOMBRE_BUS = re.compile(r"[A-Za-z0-9_-]{1,40}")
_NOMBRE_INSTANCIA = re.compile(r"[a-z0-9-]{1,20}")

_NOMBRE_TIPO = {str: "un texto", int: "un número entero", bool: "true o false"}


def cargar_config(archivo: Path) -> Config:
    try:
        with open(archivo, "rb") as f:
            datos = tomllib.load(f)
    except FileNotFoundError:
        return Config()
    except (tomllib.TOMLDecodeError, OSError) as e:
        raise ErrorConfig(f"{archivo}: {e}")
    tabla_dj = datos.pop("dj", None)
    spotify = _leer_spotify(archivo, datos.pop("spotify", None))
    lan = _leer_lan(archivo, datos.pop("lan", None))
    if "nube" in datos:
        raise ErrorConfig(f"{archivo}: la sección [nube] ya no existe: borrala de config.toml y registrá esta PC con `cassette registrar`")
    conocidas = {"raiz_musica", "puerto", "avisos", "normalizar", "bus_audio", "ajuste_volumen_db",
                 "segundos_hasta_dormir", "bus_nombre", "mpris", "ventana_mp3", "subida_piezas_kbps",
                 "cache_piezas_mb", "invitados_max"}
    datos = {k: v for k, v in datos.items() if k in conocidas}
    if "ajuste_volumen_db" in datos:
        datos["ajuste_volumen_db"] = _numero(archivo, "ajuste_volumen_db", datos["ajuste_volumen_db"])
        if not -30 <= datos["ajuste_volumen_db"] <= 30:
            raise ErrorConfig(f"{archivo}: 'ajuste_volumen_db' tiene que estar entre -30 y 30")
    if "segundos_hasta_dormir" in datos:
        datos["segundos_hasta_dormir"] = _numero(archivo, "segundos_hasta_dormir", datos["segundos_hasta_dormir"])
        if datos["segundos_hasta_dormir"] <= 0:
            raise ErrorConfig(f"{archivo}: 'segundos_hasta_dormir' tiene que ser mayor que 0")
    for clave, valor in datos.items():
        tipo = {"raiz_musica": str, "puerto": int, "avisos": bool, "normalizar": bool,
                "bus_audio": bool, "ajuste_volumen_db": float, "segundos_hasta_dormir": float,
                "bus_nombre": str, "mpris": bool, "ventana_mp3": int, "subida_piezas_kbps": int,
                "cache_piezas_mb": int, "invitados_max": int}[clave]
        if not isinstance(valor, tipo) or (tipo is int and isinstance(valor, bool)):
            raise ErrorConfig(f"{archivo}: '{clave}' tiene que ser {_NOMBRE_TIPO[tipo]}")
    for clave, minimo, maximo in (("ventana_mp3", 1, 100), ("subida_piezas_kbps", 100, 1_000_000),
                                  ("cache_piezas_mb", 50, 100_000), ("invitados_max", 0, 10)):
        if clave in datos and not minimo <= datos[clave] <= maximo:
            raise ErrorConfig(f"{archivo}: '{clave}' tiene que estar entre {minimo} y {maximo}")
    if "bus_nombre" in datos and not _NOMBRE_BUS.fullmatch(datos["bus_nombre"]):
        raise ErrorConfig(f"{archivo}: 'bus_nombre' tiene que ser de 1 a 40 letras, números, '_' o '-' (p. ej. \"radio_dev\")")
    if "puerto" in datos and not 1 <= datos["puerto"] <= 65535:
        raise ErrorConfig(f"{archivo}: 'puerto' tiene que estar entre 1 y 65535")
    if "raiz_musica" in datos:
        datos["raiz_musica"] = Path(datos["raiz_musica"]).expanduser()
    dj, por_estacion = _leer_dj(archivo, tabla_dj)
    return Config(**datos, dj=dj, estaciones_dj=por_estacion, spotify=spotify, lan=lan)


def _leer_lan(archivo: Path, tabla) -> ConfigLan:
    if tabla is None:
        return ConfigLan()
    if not isinstance(tabla, dict):
        raise ErrorConfig(f"{archivo}: 'lan' tiene que ser una tabla")
    campos = {}
    if "activo" in tabla:
        if not isinstance(tabla["activo"], bool):
            raise ErrorConfig(f"{archivo}: 'lan.activo' tiene que ser true o false")
        campos["activo"] = tabla["activo"]
    for clave, maximo in (("puerto", 65535), ("max_oyentes", 100)):
        if clave in tabla:
            valor = tabla[clave]
            if isinstance(valor, bool) or not isinstance(valor, int) or not 1 <= valor <= maximo:
                raise ErrorConfig(f"{archivo}: 'lan.{clave}' tiene que ser un número entero entre 1 y {maximo}")
            campos[clave] = valor
    if "escuchar" in tabla:
        valor = _texto(archivo, "lan.escuchar", tabla["escuchar"]).strip()
        if not valor:
            raise ErrorConfig(f"{archivo}: 'lan.escuchar' no puede quedar vacío (\"auto\" o una IP)")
        campos["escuchar"] = valor
    return ConfigLan(**campos)


def _leer_spotify(archivo: Path, tabla) -> "ConfigSpotify":
    if tabla is None:
        return ConfigSpotify()
    if not isinstance(tabla, dict):
        raise ErrorConfig(f"{archivo}: 'spotify' tiene que ser una tabla")
    campos = {}
    for clave in ("client_id", "cuentas_url", "api_url", "soloist_ws", "nombre_dispositivo", "soloist_bin"):
        if clave in tabla:
            valor = _texto(archivo, f"spotify.{clave}", tabla[clave]).strip()
            if not valor:
                raise ErrorConfig(f"{archivo}: 'spotify.{clave}' no puede quedar vacío")
            if clave in ("cuentas_url", "api_url") and not re.match(r"^https?://\S+$", valor):
                raise ErrorConfig(f"{archivo}: 'spotify.{clave}' tiene que empezar con http:// o https://")
            if clave == "soloist_ws" and not re.match(r"^ws://\S+$", valor):
                raise ErrorConfig(f"{archivo}: 'spotify.soloist_ws' tiene que empezar con ws://")
            campos[clave] = Path(valor).expanduser() if clave == "soloist_bin" else valor.rstrip("/")
    if "activo" in tabla:
        if not isinstance(tabla["activo"], bool):
            raise ErrorConfig(f"{archivo}: 'spotify.activo' tiene que ser true o false")
        campos["activo"] = tabla["activo"]
    if "ajuste_volumen_db" in tabla:
        valor = _numero(archivo, "spotify.ajuste_volumen_db", tabla["ajuste_volumen_db"])
        if not -30 <= valor <= 30:
            raise ErrorConfig(f"{archivo}: 'spotify.ajuste_volumen_db' tiene que estar entre -30 y 30")
        campos["ajuste_volumen_db"] = valor
    if "uris_por_pedido" in tabla:
        valor = tabla["uris_por_pedido"]
        if isinstance(valor, bool) or not isinstance(valor, int) or not 1 <= valor <= 500:
            raise ErrorConfig(f"{archivo}: 'spotify.uris_por_pedido' tiene que ser un entero entre 1 y 500")
        campos["uris_por_pedido"] = valor
    if "tolerancia_resync_segundos" in tabla:
        valor = _numero(archivo, "spotify.tolerancia_resync_segundos", tabla["tolerancia_resync_segundos"])
        if valor <= 0:
            raise ErrorConfig(f"{archivo}: 'spotify.tolerancia_resync_segundos' tiene que ser mayor que 0")
        campos["tolerancia_resync_segundos"] = valor
    if "puerto_login" in tabla:
        valor = tabla["puerto_login"]
        if isinstance(valor, bool) or not isinstance(valor, int) or not 1 <= valor <= 65535:
            raise ErrorConfig(f"{archivo}: 'spotify.puerto_login' tiene que ser un entero entre 1 y 65535")
        campos["puerto_login"] = valor
    if "timeout_segundos" in tabla:
        valor = _numero(archivo, "spotify.timeout_segundos", tabla["timeout_segundos"])
        if valor <= 0:
            raise ErrorConfig(f"{archivo}: 'spotify.timeout_segundos' tiene que ser mayor que 0")
        campos["timeout_segundos"] = valor
    return ConfigSpotify(**campos)


_CAMPOS_NUMERICOS_DJ = {c.name for c in fields(ConfigDJ)
                        if c.type in (float, "float") and c.name != "frecuencia"}
_POSITIVOS = {"peticion_margen_segundos", "duracion_maxima_segundos", "tolerancia_desfase_segundos", "desfase_aviso_segundos",
              "timeout_http_segundos", "espera_reintento_segundos", "espera_reintento_maxima_segundos",
              "espera_trabajo_maxima_segundos"}
_IDIOMAS = ("es", "en", "en-us", "en-gb")
_VOZ = re.compile(r"^[A-Za-z0-9_+.:-]+$")
_PERSONALIDAD_MAXIMA = 300


def _numero(archivo: Path, clave: str, valor) -> float:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        raise ErrorConfig(f"{archivo}: '{clave}' tiene que ser un número")
    return float(valor)


def _texto(archivo: Path, clave: str, valor) -> str:
    if not isinstance(valor, str):
        raise ErrorConfig(f"{archivo}: '{clave}' tiene que ser un texto")
    return valor


def _frecuencia(archivo: Path, base: Frecuencia, tabla, donde: str) -> Frecuencia:
    clave = f"{donde}frecuencia"
    if not isinstance(tabla, dict):
        raise ErrorConfig(f"{archivo}: '{clave}' tiene que ser una tabla (modo, min, max)")
    campos = {}
    if "modo" in tabla:
        modo = _texto(archivo, f"{clave}.modo", tabla["modo"])
        if modo not in ("temas", "minutos"):
            raise ErrorConfig(f"{archivo}: '{clave}.modo' tiene que ser \"temas\" o \"minutos\"")
        campos["modo"] = modo
    for nombre in ("min", "max"):
        if nombre in tabla:
            campos[nombre] = _numero(archivo, f"{clave}.{nombre}", tabla[nombre])
    f = replace(base, **campos)
    for nombre in ("min", "max"):
        if getattr(f, nombre) <= 0:
            raise ErrorConfig(f"{archivo}: '{clave}.{nombre}' tiene que ser mayor que 0")
        if f.modo == "temas" and (getattr(f, nombre) != int(getattr(f, nombre))):
            raise ErrorConfig(f"{archivo}: '{clave}.{nombre}' tiene que ser un número entero (cantidad de temas)")
    if f.min > f.max:
        raise ErrorConfig(f"{archivo}: '{clave}.min' no puede ser mayor que 'max'")
    return f


def campos_dj(archivo: Path, tabla: dict, donde: str, base: ConfigDJ) -> dict:
    campos = {}
    for clave, valor in tabla.items():
        nombre = f"{donde}{clave}"
        if clave in ("activo", "fabricar_para_otros"):
            if not isinstance(valor, bool):
                raise ErrorConfig(f"{archivo}: '{nombre}' tiene que ser true o false")
            campos[clave] = valor
        elif clave in _CAMPOS_NUMERICOS_DJ:
            valor = _numero(archivo, nombre, valor)
            if clave == "nivel_musica_con_voz" and not 0 < valor <= 1:
                raise ErrorConfig(f"{archivo}: '{nombre}' tiene que estar entre 0 (sin incluir) y 1")
            if clave == "ganancia_voz_db" and valor > 30:
                raise ErrorConfig(f"{archivo}: '{nombre}' no puede pasar de 30 dB")
            if clave in _POSITIVOS and valor <= 0:
                raise ErrorConfig(f"{archivo}: '{nombre}' tiene que ser mayor que 0")
            if valor < 0:
                raise ErrorConfig(f"{archivo}: '{nombre}' no puede ser negativo")
            campos[clave] = valor
        elif clave == "velocidad":
            valor = _numero(archivo, nombre, valor)
            if not 0.5 <= valor <= 2.0:
                raise ErrorConfig(f"{archivo}: '{nombre}' tiene que estar entre 0,5 y 2")
            campos[clave] = valor
        elif clave == "recientes_cantidad":
            if isinstance(valor, bool) or not isinstance(valor, int) or valor < 0:
                raise ErrorConfig(f"{archivo}: '{nombre}' tiene que ser un número entero, 0 o más")
            campos[clave] = valor
        elif clave == "url":
            valor = _texto(archivo, nombre, valor)
            if valor and not re.match(r"^https?://\S+$", valor):
                raise ErrorConfig(f"{archivo}: '{nombre}' tiene que empezar con http:// o https:// (o quedar vacía)")
            campos[clave] = valor
        elif clave == "voz":
            valor = _texto(archivo, nombre, valor)
            if not _VOZ.match(valor):
                raise ErrorConfig(f"{archivo}: '{nombre}' solo puede tener letras, números y _ + . : -")
            campos[clave] = valor
        elif clave == "idioma":
            valor = _texto(archivo, nombre, valor)
            if valor not in _IDIOMAS:
                raise ErrorConfig(f"{archivo}: '{nombre}' tiene que ser uno de: {', '.join(_IDIOMAS)}")
            campos[clave] = valor
        elif clave == "personalidad":
            valor = _texto(archivo, nombre, valor)
            if len(valor) > _PERSONALIDAD_MAXIMA:
                raise ErrorConfig(f"{archivo}: '{nombre}' admite hasta {_PERSONALIDAD_MAXIMA} caracteres")
            campos[clave] = valor
        elif clave == "posicion_voz":
            valor = _texto(archivo, nombre, valor)
            if valor not in ("mixto", *POSICIONES):
                raise ErrorConfig(f"{archivo}: '{nombre}' tiene que ser uno de: {', '.join(('mixto', *POSICIONES))}")
            campos[clave] = valor
        elif clave == "frecuencia":
            campos[clave] = _frecuencia(archivo, base.frecuencia, valor, donde)
        # el resto (palabras_maximas, claves de partes siguientes) se ignora
    for clave in ("fraccion_entre_min", "fraccion_entre_max"):
        if clave in campos and campos[clave] > 1:
            raise ErrorConfig(f"{archivo}: '{donde}{clave}' tiene que estar entre 0 y 1")
    if {"fraccion_entre_min", "fraccion_entre_max", "final_antes_min_segundos",
            "final_antes_max_segundos"} & campos.keys():
        f = replace(base, **campos)
        for desde, hasta in (("fraccion_entre_min", "fraccion_entre_max"),
                             ("final_antes_min_segundos", "final_antes_max_segundos")):
            if getattr(f, desde) > getattr(f, hasta):
                raise ErrorConfig(f"{archivo}: '{donde}{desde}' no puede superar a '{hasta}'")
    if {"espera_reintento_segundos", "espera_reintento_maxima_segundos"} & campos.keys():
        f = replace(base, **campos)
        if f.espera_reintento_segundos > f.espera_reintento_maxima_segundos:
            raise ErrorConfig(f"{archivo}: '{donde}espera_reintento_segundos' no puede superar "
                              f"'espera_reintento_maxima_segundos'")
    return campos


def _leer_dj(archivo: Path, tabla) -> tuple[ConfigDJ, dict[str, ConfigDJ]]:
    if tabla is None:
        return ConfigDJ(), {}
    if not isinstance(tabla, dict):
        raise ErrorConfig(f"{archivo}: 'dj' tiene que ser una tabla")
    estaciones = tabla.get("estaciones", {})
    if not isinstance(estaciones, dict):
        raise ErrorConfig(f"{archivo}: 'dj.estaciones' tiene que ser una tabla con una tabla por estación")
    general = replace(ConfigDJ(), **campos_dj(archivo, tabla, "dj.", ConfigDJ()))
    por_estacion = {}
    for nombre, t in estaciones.items():
        if not isinstance(t, dict):
            raise ErrorConfig(f"{archivo}: 'dj.estaciones.{nombre}' tiene que ser una tabla")
        por_estacion[nombre] = replace(general, **campos_dj(archivo, t, f"dj.estaciones.{nombre}.", general))
    return general, por_estacion


def cargar_estado(archivo: Path) -> Estado:
    try:
        datos = json.loads(Path(archivo).read_text(encoding="utf-8"))
        agendas = datos.get("agendas")
        agendas = {str(n): {"corrimiento": float(a["corrimiento"]), "pedidos": list(a.get("pedidos", []))}
                   for n, a in (agendas.items() if isinstance(agendas, dict) else ()) if _agenda_valida(a)}
        return Estado(estacion=datos.get("estacion"), volumen=int(datos.get("volumen", 70)),
                      monitor_local=datos.get("monitor_local", True) is not False,
                      locutor_muteado=datos.get("locutor_muteado", False) is True, agendas=agendas)
    except (OSError, ValueError, AttributeError, TypeError):
        return Estado()


def guardar_estado(archivo: Path, estado: Estado) -> None:
    archivo = Path(archivo)
    archivo.parent.mkdir(parents=True, exist_ok=True)
    tmp = archivo.with_suffix(archivo.suffix + ".tmp")
    tmp.write_text(json.dumps(asdict(estado), ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, archivo)
