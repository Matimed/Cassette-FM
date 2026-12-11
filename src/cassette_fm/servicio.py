import logging
import signal
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from cassette_fm.ajenas import Ajenas, IconosAjenos
from cassette_fm.api import crear_servidor
from cassette_fm.audio_router import AudioRouter, AudioRouterError
from cassette_fm.avisos import Notificador
from cassette_fm.bajada_piezas import BajadaPiezas
from cassette_fm.capacidad_spotify import CapacidadSpotify
from cassette_fm.cliente_dj import ClienteDJ
from cassette_fm.dj_compartido import DJCompartido
from cassette_fm.dj_publicado import UbicacionDelDJ, zona_local
from cassette_fm.config import Config, ConfigDJ, Rutas, cargar_estado, guardar_estado
from cassette_fm.emisora_web import CreadorWeb
from cassette_fm.emisoras import Catalogo
from cassette_fm.intervenciones import RegistroIntervenciones
from cassette_fm import cuenta, lan_acceso, origenes_web, piezas, recuperacion
from cassette_fm.lan_server import crear_servidor_lan
from cassette_fm.lan_stream import FUENTE_ESTATICA, FUENTE_MONITOR, Difusor, Difusores
from cassette_fm.webrtc_pc import ReceptorWebRTC
from cassette_fm.locutor import Locutor
from cassette_fm.logos_playlists import LogosPlaylists
from cassette_fm.mpris import ServicioMpris
from cassette_fm.mpv import ClienteMpv
from cassette_fm.planificador import Planificador
from cassette_fm.radio import Radio
from cassette_fm.clips import generar_estatica, generar_pitido
from cassette_fm.normalizacion import Normalizador
from cassette_fm.reproductor import Reproductor
from cassette_fm.reproductores import Reproductores
from cassette_fm.ventana_piezas import VentanaPiezas
from cassette_fm.vigilante import Vigilante


_log = logging.getLogger("cassette_fm")


def argumentos_voz(dj, extra: Sequence[str] = ()) -> list[str]:
    """Argumentos del mpv de la voz: compresor + ganancia + limitador, para que se oiga a la par de la música."""
    args = list(extra)
    if dj.ganancia_voz_db > 0:
        args.append(f"--af=lavfi=[acompressor=threshold=-26dB:ratio=3:attack=5:release=80:makeup=2,"
                    f"volume={dj.ganancia_voz_db:g}dB,alimiter=limit=0.95]")
    return args


def cliente_spotify(config: Config, rutas: Rutas):
    """Un solo cliente (y una sola sesión) de Spotify para el catálogo y el reproductor."""
    from cassette_fm.spotify.api import ClienteSpotify
    from cassette_fm.spotify.sesion import Sesion
    return ClienteSpotify(Sesion(rutas.spotify_token, config.spotify), config.spotify)


def catalogo_spotify(config: Config, rutas: Rutas, cliente=None):
    from cassette_fm.spotify.catalogo import CatalogoSpotify
    return CatalogoSpotify(cliente or cliente_spotify(config, rutas), rutas.spotify_cache)


def reproductor_spotify(config: Config, rutas: Rutas, cliente):
    """El reproductor de Spotify con su WebSocket de Soloist (que se conecta en segundo plano)."""
    from cassette_fm.reproductor_spotify import ReproductorSpotify
    from cassette_fm.spotify.control import ControlSpotify
    from cassette_fm.spotify.soloist import ClienteSoloist
    c = config.spotify
    rep: list = []
    soloist = ClienteSoloist(c.soloist_ws, al_evento=lambda e: rep[0].manejar_evento(e) if rep else None,
                             al_desconectar=lambda: rep[0].soloist_desconectado() if rep else None,
                             al_reconectar=lambda: rep[0].soloist_reconectado() if rep else None)
    rep.append(ReproductorSpotify(ControlSpotify(cliente, c.nombre_dispositivo), soloist,
                                  uris_por_pedido=c.uris_por_pedido, ajuste_volumen_db=c.ajuste_volumen_db,
                                  tolerancia_resync_segundos=c.tolerancia_resync_segundos))
    soloist.iniciar()
    return rep[0], soloist


def iniciar_lan(config: Config, rutas: Rutas, radio, router, difusores: Difusores | None = None,
                crear_difusor=Difusor, ip_ts=None,
                tailscale_instalado=None, intervalo_reintento: float = 30.0,
                intervalo_revision: float = 1.0, ajenas=None, propio=None,
                iconos_ajenos=None) -> Callable[[], None] | None:
    """Levanta el servidor de la radio por la red (`[lan] activo`). Devuelve la función que lo cierra, o None si no
    corresponde (apagado o sin bus de audio). Si la IP de Tailscale todavía no está o el puerto no se puede abrir,
    reintenta en segundo plano en vez de caerse. `ajenas`, `propio` e `iconos_ajenos`: las cadenas del sitio (ver
    `crear_servidor_lan`)."""
    lan = config.lan
    if not lan.activo:
        return None
    if router is None:
        _log.error("[lan] necesita el bus de audio: el servidor de la red no se abre (poné `bus_audio = true`)")
        return None
    lan_acceso.leer_o_crear_token(rutas.lan_token)          # crea el archivo si falta
    propios = difusores is None          # sin registro compartido (tests): la LAN crea, revisa y cierra el suyo
    if propios:
        difusores = Difusores(lambda: FUENTE_MONITOR if radio.encendida else FUENTE_ESTATICA, crear=crear_difusor,
                              max_oyentes=lan.max_oyentes)
    difusor = difusores.de(160)
    token = lan_acceso.TokenVivo(rutas.lan_token, al_cambiar=difusor.cortar_oyentes)
    token()
    parar = threading.Event()
    actual: list = []
    direccion = lambda: lan_acceso.direccion_de_escucha(
        lan.escuchar, ip_ts or lan_acceso.ip_tailscale, tailscale_instalado or lan_acceso.tailscale_instalado)

    def servir_lan():
        while not parar.is_set():
            host = direccion()
            if host is None:
                _log.info("la radio por la red espera la IP de Tailscale")
            else:
                try:
                    servidor = crear_servidor_lan(radio, difusor, token, host, lan.puerto, ajenas=ajenas, propio=propio,
                                                  iconos_ajenos=iconos_ajenos)
                except OSError as e:
                    _log.warning("la radio por la red no pudo abrir %s:%d (%s); se reintenta", host, lan.puerto, e)
                else:
                    actual.append(servidor)
                    _log.info("la radio por la red escucha en %s:%d", host, lan.puerto)
                    servidor.serve_forever(poll_interval=0.05)
                    return
            parar.wait(intervalo_reintento)

    def revisar():
        while not parar.wait(intervalo_revision):
            try:
                token()                       # una clave regenerada corta a los oyentes en un segundo
                if propios:
                    difusores.revisar_fuente()
            except Exception:
                _log.exception("error al revisar el stream de la red")

    threading.Thread(target=servir_lan, daemon=True, name="lan-servidor").start()
    threading.Thread(target=revisar, daemon=True, name="lan-revision").start()

    def cerrar() -> None:
        parar.set()
        for servidor in actual:
            servidor.shutdown()
            servidor.server_close()
        if propios:
            difusores.cerrar()

    return cerrar


def iniciar_sitio(config: Config, rutas: Rutas, radio, router, difusores, dj_de: Callable[[str], ConfigDJ],
                  crear_puente=None, webrtc=None, compartido=None,
                  ganancia_de: Callable[[Path], float] | None = None) -> tuple[Callable[[], None], Callable[[], dict], Ajenas] | None:
    """Conecta con el sitio central si esta PC tiene cuenta (`cassette registrar`). Devuelve (cerrar, info, ajenas), o
    None si no corresponde (sin cuenta, con la cuenta rota o sin bus de audio). Una cuenta nueva o borrada rige al reiniciar.
    `compartido`: el `DJCompartido` (voces compartidas en las emisoras publicadas) a conectar con este puente; None sin DJ.
    `ganancia_de(ruta)`: la normalización de cada tema, que va en su pieza (None: sin normalizar)."""
    try:
        leida = cuenta.leer(rutas)
    except cuenta.ErrorCuenta as e:
        _log.error("la cuenta del sitio central no se puede leer (%s): el puente al sitio no arranca", e)
        return None
    if leida is None:
        return None
    if router is None or difusores is None:
        _log.error("el puente al sitio central necesita el bus de audio: no arranca (poné `bus_audio = true`)")
        return None
    local, token = leida
    if crear_puente is None:
        from cassette_fm.puente_sitio import PuenteSitio
        crear_puente = PuenteSitio
    try:
        secreto = piezas.leer_secreto(rutas.secreto_piezas)
    except OSError as e:
        _log.error("no se puede leer ni crear %s (%s): las emisoras de carpetas no se publican", rutas.secreto_piezas, e)
        secreto = None
    puente = crear_puente(radio, difusores, local.sitio, lambda: token, local.publica, dj_de, usuario=local.usuario,
                          secreto=secreto)
    # las piezas de las emisoras MP3 de otras cadenas, a una caché local; la radio toca cada una cuando llega
    carpeta_piezas = rutas.cache.parent / "piezas"
    bajada = BajadaPiezas(lambda mensaje, respuesta, timeout=10.0: puente.consultar(mensaje, respuesta, timeout),
                          carpeta_piezas, config.cache_piezas_mb * 1024 * 1024, lambda: radio.pieza_lista(),
                          lambda fuera: radio.poner_fuera_del_aire(fuera), runtime=rutas.runtime,
                          al_corte=lambda pista, fifo, inicio: radio.corte_listo(pista, fifo, inicio),
                          al_corte_fallido=lambda pista, fifo: radio.corte_fallido(pista, fifo))
    # las emisoras de otras cadenas: antes de iniciar, para no perderse nada de lo que el sitio mande al conectar
    ajenas = Ajenas(radio, puente.pedir_emisora, lambda: puente.info()["usuario"], lambda: puente.desfase_reloj,
                    bajar_icono=lambda usuario, nombre, version: puente.bajar_icono(usuario, nombre, version),
                    carpeta_piezas=carpeta_piezas, bajada=bajada)
    puente.al_mensaje = ajenas.al_mensaje
    # crear emisoras desde la web: la PC que publica dice qué carpetas y voces ofrece, y valida y ejecuta las órdenes. La
    # notificación de escritorio sale siempre (aunque `avisos = false`): el dueño se entera de lo que pidió la web
    creador = CreadorWeb(config, rutas, radio, Notificador())
    puente.creador = creador
    puente.webrtc = webrtc               # el audio por WebRTC (orden `webrtc`); sin él la orden contesta que no hay
    puente.origenes = lambda: origenes_web.mensaje_origenes(config, rutas)
    creador.iniciar()
    puente.al_piezas = bajada.al_empuje
    bajada.iniciar()
    puente.ajenas = ajenas
    puente.ubicacion = UbicacionDelDJ(ClienteDJ(config.dj.url, config.dj.timeout_http_segundos)
                                      if config.dj.url else None)       # el clima de las voces compartidas
    puente.zona = zona_local                                           # la hora que dicen las voces compartidas
    radio.publicada = puente.publica_emisora
    radio.operar_agenda = puente.operar          # la agenda de lo compartido la lleva el sitio
    radio.usuario = puente.usuario
    radio.desfase_sitio = lambda: puente.desfase_reloj      # la agenda compartida está en el reloj del sitio
    radio.rotar_ajena = ajenas.rotar
    # quién habla: el DJ compartido en lo publicado (con el puente conectado) y el planificador en el resto
    radio.sitio_conectado = puente.conectado
    # el dueño habla con el `dj` de la última cadena que el sitio aceptó (el que tienen los oyentes), no con su config local
    radio.dj_publicado = lambda usuario, nombre: (
        puente.dj_enviado(nombre) if usuario is None else ajenas.dj_publicado(usuario, nombre))
    def _al_conexion(conectado: bool) -> None:
        radio.reelegir_dj()
        if conectado and compartido is not None:
            compartido.al_conectar()         # las voces vigentes de la emisora propia que suena se piden de nuevo

    puente.al_conexion = _al_conexion
    if compartido is not None:
        compartido.conectar_puente(puente, secreto)
        ajenas.al_voz = compartido.al_voz
        ajenas.al_voces = compartido.al_voces
    ventana = None
    if secreto is not None:
        # sube los próximos temas de las emisoras de carpetas mientras otra PC las escucha; si esta PC no publica (o el
        # sitio no tiene piezas) `radio.publicada` da falso para todas y no hay nada que subir
        ventana = VentanaPiezas(radio, lambda mensaje, respuesta, timeout=10.0: puente.consultar(mensaje, respuesta, timeout),
                                secreto, rutas.cache.parent / "piezas-subida", config.ventana_mp3,
                                config.subida_piezas_kbps)
        puente.al_oyentes_mp3 = ventana.al_oyentes
        ventana.ganancia_de = ganancia_de
        ventana.iniciar()
    puente.iniciar()
    _log.info("puente al sitio central %s (cuenta «%s»%s)", local.sitio, local.usuario,
              ", publica las emisoras" if local.publica else "")

    def info() -> dict:
        datos = puente.info()
        return {clave: datos[clave] for clave in ("conectado", "conectado_hace", "error", "subiendo", "usuario",
                                                   "publica", "piezas")}

    def cerrar() -> None:
        if ventana is not None:
            ventana.cerrar()               # antes que el puente: sus consultas van por él
        bajada.cerrar()
        puente.cerrar()
        creador.cerrar()

    return cerrar, info, ajenas


def preparar_recuperacion(radio, rutas: Rutas, soloist) -> threading.Thread | None:
    """El último recurso de la radio cuando una emisora no logra sonar (reiniciar el servicio en vez de apagarse) y, si este
    arranque es el de ese reinicio, el hilo que retoma la emisora en cuanto Soloist se conecta."""
    radio.ultimo_recurso = lambda estacion, motivo: (recuperacion.merece_reinicio(estacion, motivo)
                                                      and recuperacion.pedir_reinicio(rutas.reinicio, estacion.nombre, motivo))
    if recuperacion.a_retomar(rutas.reinicio) is None:
        return None
    hilo = threading.Thread(target=recuperacion.retomar, daemon=True, name="retomar-tras-reinicio",
                            args=(rutas.reinicio, radio, lambda: soloist is None or soloist.conectado))
    hilo.start()
    return hilo


def servir(config: Config, rutas: Rutas, avisar: Callable[[str, str], None] | None = None,
           parar: threading.Event | None = None, extra_args_mpv: Sequence[str] = (),
           bus_mpris: str | None = None) -> None:
    """Arma la radio y sirve la API hasta SIGTERM/SIGINT o hasta que se setee `parar`.

    `bus_mpris`: dirección del bus donde anunciarse por MPRIS (None = el bus de sesión)."""
    parar = parar or threading.Event()
    if avisar is None and config.avisos:
        avisar = Notificador()
    if threading.current_thread() is threading.main_thread():
        for senal in (signal.SIGTERM, signal.SIGINT):
            signal.signal(senal, lambda *_: parar.set())

    cliente = cliente_spotify(config, rutas) if config.spotify.activo else None
    catalogo = Catalogo(config, rutas, spotify=catalogo_spotify(config, rutas, cliente) if cliente else None,
                        reproduce_spotify=config.spotify.activo,
                        logos=LogosPlaylists(rutas.logos_playlists) if cliente else None)
    escanear = catalogo.escanear
    # `normalizar`: cada tema local lleva su ganancia, medida una vez en segundo plano (sin filtro en vivo en mpv)
    normalizador = Normalizador(rutas.cache) if config.normalizar else None
    if normalizador is not None:
        escanear_biblioteca = escanear

        def escanear():
            estaciones = escanear_biblioteca()
            normalizador.ver(estaciones)
            return estaciones

    router = env_audio = None
    if config.bus_audio:
        try:
            router = AudioRouter(sink=config.bus_nombre)
            router.create_bus()
            env_audio = router.env()
            # mpv en PipeWire usa por defecto su salida nativa, que ignora PULSE_SINK; los args del usuario van después
            extra_args_mpv = ["--ao=pulse", *extra_args_mpv]
        except AudioRouterError as e:
            _log.error("no se pudo crear el bus de audio (%s); la radio suena sin él. Si no lo necesitás, poné "
                       "`bus_audio = false` en config.toml (y corré scripts/bus-audio.sh quitar)", e)
            router = env_audio = None

    estado = cargar_estado(rutas.estado)
    if recuperacion.a_retomar(rutas.reinicio) is None:
        estado.monitor_local = False       # el servicio arranca sin oyente local; solo el reinicio de recuperación lo conserva
    mpv = ClienteMpv(rutas.runtime / "mpv.sock", extra_args=list(extra_args_mpv), env=env_audio)
    estaciones = escanear()
    _log.info("%d estaciones (de %s)", len(estaciones), rutas.emisoras)
    spotify = soloist = None
    if cliente is not None:
        spotify, soloist = reproductor_spotify(config, rutas, cliente)
    # la estática tapa el arranque de una emisora de Spotify y la espera de cada pieza de una emisora MP3 ajena
    estatica = generar_estatica(rutas.runtime / "estatica.wav")
    reproductor = Reproductores(Reproductor(mpv, ajuste_volumen_db=config.ajuste_volumen_db, estatica=estatica,
                                           pitido=generar_pitido(rutas.runtime / "pitido.wav"),
                                           ganancia_de=normalizador.ganancia if normalizador is not None else None),
                                spotify, estatica if cliente is not None else None)
    planificador = None
    # el segundo mpv (la voz) no arranca hasta el primer clip y no lleva la ganancia de los temas. Con `[dj] activo = false` esta
    # PC no fabrica voces, pero las que fabrican otros (las emisoras compartidas) igual se oyen: locutor y DJ compartido siempre
    voz = ClienteMpv(rutas.runtime / "voz.sock", extra_args=argumentos_voz(config.dj, extra_args_mpv), env=env_audio)
    registro = RegistroIntervenciones(rutas.intervenciones, rutas.clips,
                                      gracia_segundos=config.dj.tolerancia_desfase_segundos)
    compartido = None
    # en las emisoras publicadas habla el DJ compartido, con la config que publicó el dueño (el locutor la pide a él)
    locutor = Locutor(voz, reproductor, registro,
                      lambda clave: compartido.config(clave) if compartido is not None else catalogo.configuracion_dj(clave))
    # sin `url` (o con el DJ apagado) no hay cliente: no se fabrica nada, ni para sí ni para otros
    cliente_dj = ClienteDJ(config.dj.url, config.dj.timeout_http_segundos) if config.dj.activo and config.dj.url else None
    compartido = DJCompartido(cliente_dj, locutor, None, catalogo.configuracion_dj, rutas,
                              fabricar_para_otros=config.dj.fabricar_para_otros)
    extra_radio = dict(dj=locutor, configuracion_dj=catalogo.configuracion_dj,
                       dir_clips=rutas.clips, dj_compartido=compartido, fabrica_dj=config.dj.activo)
    if cliente_dj is not None:
        planificador = Planificador(ClienteDJ(config.dj.url, config.dj.timeout_http_segundos), locutor,
                                    registro, catalogo.configuracion_dj,
                                    rutas.planificador, rutas.clips,
                                    gracia_segundos=config.dj.tolerancia_desfase_segundos)
        extra_radio["planificador"] = planificador
    # si esta PC puede tocar Spotify (Soloist y cuenta Premium): las emisoras de Spotify se ven pero no suenan sin eso
    capacidad = CapacidadSpotify(config.spotify, cliente)
    radio = Radio(reproductor, estaciones, estado,
                  guardar=lambda e: guardar_estado(rutas.estado, e),
                  escanear=escanear, avisar=avisar, iconos=catalogo.iconos, router=router,
                  puede_spotify=capacidad.puede, **extra_radio)
    capacidad.al_cambiar = radio.spotify_cambio
    if cliente is not None:
        capacidad.arrancar(parar)
    # teclas multimedia y botones del parlante; sin bus de sesión la radio anda igual. La instancia de desarrollo
    # (`mpris = false`) no se anuncia, así no le saca las teclas a la de siempre
    mpris = None
    if config.mpris:
        mpris = ServicioMpris(radio, direccion=bus_mpris)
        radio.al_cambiar = mpris.cambio
        mpris.iniciar()
    preparar_recuperacion(radio, rutas, soloist)
    if planificador is not None:
        planificador.iniciar()
        _log.info("planificador del DJ activo (servicio en %s)", config.dj.url)
    difusores = None
    if router is not None and (config.lan.activo or rutas.cuenta.exists()):
        # un codificador por calidad, compartido por la LAN y el sitio central
        difusores = Difusores(lambda: FUENTE_MONITOR if radio.encendida else FUENTE_ESTATICA,
                              max_oyentes=config.lan.max_oyentes, al_conectarse=radio.despertar_para_red,
                              dispositivo=f"{router.sink}.monitor")
    # el audio por WebRTC (la web de la cuenta escucha directo de esta PC): un solo GStreamer de PCM compartido, que cuenta
    # como oyentes de la red igual que los difusores. aiortc es opcional: sin él anuncia `webrtc: false`
    webrtc = None
    if difusores is not None and rutas.cuenta.exists():
        webrtc = ReceptorWebRTC(lambda: FUENTE_MONITOR if radio.encendida else FUENTE_ESTATICA,
                                dispositivo=f"{router.sink}.monitor", al_conectarse=radio.despertar_para_red,
                                max_invitados=config.invitados_max)
        radio.webrtc = lambda: webrtc.disponible
    if difusores is not None:
        radio.oyentes_red = lambda: difusores.total_oyentes() + (webrtc.cantidad_oyentes() if webrtc is not None else 0)
    try:
        sitio = iniciar_sitio(config, rutas, radio, router, difusores, catalogo.configuracion_dj, webrtc=webrtc,
                              **({"compartido": compartido} if compartido is not None else {}),
                              **({"ganancia_de": normalizador.ganancia_de_pieza} if normalizador is not None else {}))
    except Exception:
        _log.exception("el puente al sitio central no arrancó; la radio local sigue andando")
        sitio = None
    if compartido is not None and sitio is not None:
        compartido.iniciar()
    ajenas = sitio[2] if sitio is not None else None
    propio = (lambda: sitio[1]()["usuario"]) if sitio is not None else None
    iconos_ajenos = IconosAjenos(rutas.cache.parent / "iconos-ajenos", ajenas.bajar_icono) if ajenas is not None else None
    # el sitio arranca antes que la LAN: la LAN ofrece sus cadenas
    try:
        cerrar_lan = iniciar_lan(config, rutas, radio, router, difusores=difusores, ajenas=ajenas, propio=propio,
                                 iconos_ajenos=iconos_ajenos)
    except Exception:
        _log.exception("la radio por la red no arrancó; la radio local sigue andando")
        cerrar_lan = None
    parar_difusores = threading.Event()
    if difusores is not None:
        def revisar_difusores():
            while not parar_difusores.wait(1.0):
                try:
                    difusores.revisar_fuente()
                    if webrtc is not None:
                        webrtc.revisar_fuente()
                except Exception:
                    _log.exception("error al revisar el stream de la red")

        threading.Thread(target=revisar_difusores, daemon=True, name="difusores-revision").start()
    vigilante = None
    if router is not None:            # sin bus no hay cómo contar oyentes: no hay sueño automático
        vigilante = Vigilante(radio, config.segundos_hasta_dormir)
        vigilante.iniciar()
        _log.info("la radio se duerme sola tras %g s sin oyentes", config.segundos_hasta_dormir)
    servidor = crear_servidor(radio, "127.0.0.1", config.puerto, emisoras=rutas.emisoras,
                              extra_estado=(lambda: {"sitio": sitio[1]()}) if sitio is not None else None,
                              ajenas=ajenas, propio=propio, iconos_ajenos=iconos_ajenos)
    hilo = threading.Thread(target=lambda: servidor.serve_forever(poll_interval=0.05), daemon=True)
    hilo.start()
    _log.info("escuchando en 127.0.0.1:%d", servidor.server_address[1])
    try:
        parar.wait()
    finally:
        pasos = [paso for paso in (sitio[0] if sitio is not None else None, cerrar_lan) if paso is not None]
        if difusores is not None:               # después del sitio y la LAN, que son sus oyentes
            pasos.append(lambda: (parar_difusores.set(), difusores.cerrar()))
        if webrtc is not None:
            pasos.append(webrtc.cerrar)
        pasos += [servidor.shutdown, servidor.server_close] + ([mpris.cerrar] if mpris else [])
        if vigilante is not None:
            pasos.append(vigilante.cerrar)        # antes de apagar la radio: que no la duerma él mientras se cierra
        if compartido is not None and sitio is not None:
            pasos.append(compartido.cerrar)       # antes de apagar la radio y de cerrar el locutor y mpv
        if planificador is not None:
            pasos.append(planificador.cerrar)     # antes de apagar la radio y de cerrar el locutor y mpv
        pasos.append(radio.apagar)
        if normalizador is not None:
            pasos.append(normalizador.detener)
        if locutor is not None:
            pasos.append(locutor.cerrar)
        if soloist is not None:
            pasos.append(soloist.cerrar)
        pasos.append(mpv.cerrar)
        if router is not None:
            pasos.append(router.close)     # al final: con el bus ya vacío
        for paso in pasos:
            try:
                paso()
            except Exception:
                _log.exception("error al apagar (%s)", getattr(paso, "__qualname__", paso))
