import argparse
import getpass
import http.client
import dataclasses
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import cassette_fm
from cassette_fm import __version__, applet, atajos, config
from cassette_fm.avisos import escapar_markup
from cassette_fm.dial_logos import FUERA_DEL_AIRE

# `on` es "escuchar acá" y `mute` "dejar de escuchar acá": la radio se duerme sola sin oyentes; el apagado de verdad es `stop`
ACCIONES = {"next": "siguiente", "prev": "anterior", "on": "encender",
            "toggle": "alternar", "mute": "silenciar", "rescan": "rescan",
            "saltar": "saltar", "skip": "saltar"}      # saltar corta el tema que suena; `skip` es su alias
UNIDADES_ARRANQUE = ("cassette-dj", "cassette-fm", "cassette-soloist")    # el orden de `start`; `stop` va al revés
CONTENEDOR_LLM = "cassette-ollama"


class _ErrorCli(Exception):
    pass


class _ServicioCaido(_ErrorCli):
    """El servicio no está corriendo (nadie escucha en el puerto)."""


def _linea_estado(estado: dict) -> str:
    vol = f"(vol {estado['volumen']})"
    if not estado["encendida"]:
        return f"⏹ {'dormida' if 'oyentes' in estado else 'apagada'} {vol}"       # sin bus no se cuentan oyentes
    if estado.get("fuera_del_aire"):
        pista = f" — {FUERA_DEL_AIRE}"           # una emisora ajena sin piezas: en lugar de la pista
    else:
        pista = f" — {estado['pista']}" if estado.get("pista") else ""
    fuente = " · Spotify" if estado.get("fuente") == "spotify" else ""
    oyentes = ""
    if "oyentes" in estado:
        oyentes = f" · {estado['oyentes']} oyente{'' if estado['oyentes'] == 1 else 's'}"
    return f"▶ {estado['estacion']}{fuente}{pista} {vol}{oyentes}"


def _llamar(puerto: int, metodo: str, ruta: str, cuerpo: dict | None = None, timeout: float = 10):
    datos = json.dumps(cuerpo).encode("utf-8") if cuerpo is not None else (
        b"" if metodo == "POST" else None)
    req = urllib.request.Request(f"http://127.0.0.1:{puerto}{ruta}", data=datos, method=metodo,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            mensaje = json.loads(e.read())["error"]
        except (ValueError, KeyError):
            mensaje = f"error {e.code}"
        raise _ErrorCli(mensaje)
    except urllib.error.URLError as e:
        if isinstance(e.reason, (ConnectionRefusedError, FileNotFoundError)):
            raise _ServicioCaido("cassette-fm no está corriendo. Arrancalo con: cassette start "
                                 "(o `cassette on`, que además se pone a escuchar)")
        raise _ErrorCli(f"no se pudo hablar con cassette-fm: {e.reason}")
    except (ConnectionError, TimeoutError, http.client.HTTPException):
        raise _ErrorCli("el servicio cortó la conexión sin responder "
                        "(mirá: journalctl --user -u cassette-fm -e)")


def _ejecutar_comando(argv: list[str]) -> tuple[int, str]:
    """Corre un comando sin shell y devuelve (código, salida). La salida nunca se imprime: la unidad de Soloist lleva su
    clave en el `ExecStart` y no tiene que aparecer en pantalla."""
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return 127, ""
    return r.returncode, r.stdout


def _unidad_instalada(unidad: str, ejecutar) -> bool:
    codigo, salida = ejecutar(["systemctl", "--user", "show", "-p", "LoadState", "--value", unidad])
    return codigo == 0 and salida.strip() == "loaded"


def _paso_unidad(unidad: str, accion: str, participio: str, ejecutar) -> bool:
    """Una unidad de systemd: True si anduvo o no hace falta, False si falló."""
    if not _unidad_instalada(unidad, ejecutar):
        print(f"· {unidad}: no instalada")
        return True
    codigo, _ = ejecutar(["systemctl", "--user", accion, unidad])
    print(f"✓ {unidad} {participio}" if codigo == 0 else f"✗ {unidad}: no se pudo {accion}")
    return codigo == 0


def _paso_contenedor(accion: str, participio: str, ejecutar) -> bool:
    codigo, _ = ejecutar(["docker", "inspect", "-f", "{{.Name}}", CONTENEDOR_LLM])
    if codigo != 0:
        print(f"· {CONTENEDOR_LLM}: no está (o docker no responde)")
        return True
    codigo, _ = ejecutar(["docker", accion, CONTENEDOR_LLM])
    print(f"✓ {CONTENEDOR_LLM} {participio}" if codigo == 0 else f"✗ {CONTENEDOR_LLM}: no se pudo {accion}")
    return codigo == 0


def _unidades() -> tuple[str, ...]:
    """Las unidades de esta instancia, en el orden de `start`. La de desarrollo maneja solo la radio y su Soloist: el DJ y
    Ollama son de la de siempre y los comparte."""
    if config.instancia():
        return (config.unidad("cassette-fm"), config.unidad("cassette-soloist"))
    return UNIDADES_ARRANQUE


def detener_servicios(ejecutar=_ejecutar_comando) -> int:
    """El apagado definitivo: Soloist, la radio, el DJ y el contenedor de Ollama. Lo que no existe se saltea."""
    resultados = [_paso_unidad(u, "stop", "detenida", ejecutar) for u in reversed(_unidades())]
    if not config.instancia():
        resultados.append(_paso_contenedor("stop", "detenido", ejecutar))
    return 0 if all(resultados) else 1


def levantar_servicios(ejecutar=_ejecutar_comando) -> int:
    """Lo inverso de `detener_servicios`. No espera al DJ: la radio arranca y el DJ se suma cuando termina de cargar."""
    resultados = [] if config.instancia() else [_paso_contenedor("start", "levantado", ejecutar)]
    resultados += [_paso_unidad(u, "start", "levantada", ejecutar) for u in _unidades()]
    return 0 if all(resultados) else 1


def _esperar_servicio(puerto: int, segundos: float = 30.0) -> bool:
    fin = time.monotonic() + segundos
    while time.monotonic() < fin:
        try:
            _llamar(puerto, "GET", "/estado", timeout=2)
            return True
        except _ErrorCli:
            time.sleep(0.5)
    return False


def _armar_parser() -> argparse.ArgumentParser:
    comun = argparse.ArgumentParser(add_help=False)
    comun.add_argument("--puerto", type=int, default=argparse.SUPPRESS,
                       help="puerto del servicio (por defecto, el de config.toml)")
    parser = argparse.ArgumentParser(prog="cassette", parents=[comun])
    parser.add_argument("--version", action="store_true")
    sub = parser.add_subparsers(dest="comando")
    sub.add_parser("serve", parents=[comun], help="levanta el servicio")
    sub.add_parser("stop", help="apaga todo (radio, Soloist, DJ y Ollama) y libera la memoria: el apagado definitivo")
    sub.add_parser("start", help="levanta todo lo que apagó `cassette stop`")
    sub.add_parser("atajos", help="registra los atajos de teclado en Cinnamon")
    sub.add_parser("applet", help="instala el applet del panel de Cinnamon")
    sub.add_parser("wayland", help="integra cassette-fm con Waybar (el módulo de la barra) y, en Hyprland, el atajo "
                                   "Super+Alt+R del dial; solo toca lo que encuentra")
    for nombre in ACCIONES:
        if nombre != "skip":
            sub.add_parser(nombre, aliases=["skip"] if nombre == "saltar" else [], parents=[comun])
    sub.add_parser("status", parents=[comun], help="qué está sonando")
    sub.add_parser("list", parents=[comun], help="lista las estaciones")
    tune = sub.add_parser("tune", parents=[comun], help="sintoniza una estación")
    tune.add_argument("nombre", nargs="+")
    sub.add_parser("cadenas", parents=[comun], help="las cadenas (la tuya y las de otros) con sus emisoras y quién las "
                                                    "escucha; `cassette tune usuario/emisora` sintoniza una ajena")
    dial = sub.add_parser("dial", aliases=["sintonizar"], parents=[comun],
                          help="el dial en la terminal (también `cassette sintonizar`): las cadenas con sus emisoras; "
                               "↑↓ emisora, ←→ cadena, Enter sintoniza, +− volumen, Espacio escuchar/parar, q sale")
    dial.add_argument("--ventana", action="store_true",
                      help="lo abre en una terminal nueva (para un atajo o el clic de Waybar); si ya está abierto, lo cierra")
    dial.add_argument("--en-ventana", action="store_true",
                      help="el dial que abre --ventana: Enter sintoniza y cierra")
    sub.add_parser("waybar", parents=[comun],
                   help="el módulo de Waybar: escribe una línea JSON cada vez que cambia lo que suena (lo corre Waybar)")
    vol = sub.add_parser("vol", parents=[comun], help="volumen: N, +N o -N")
    vol.add_argument("valor")
    locutor = sub.add_parser("locutor", parents=[comun],
                             help="mutea o desmutea las voces del locutor en esta radio (se recuerda al reiniciar)")
    locutor.add_argument("accion", choices=["mutear", "desmutear"])
    nueva = sub.add_parser("nueva", parents=[comun],
                           help="crea una emisora con una playlist de Spotify o una carpeta de música y la sintoniza")
    nueva.add_argument("nombre", nargs="?", help="el nombre de la emisora (entre comillas si tiene espacios)")
    nueva.add_argument("origen", nargs="?", help="el link o la URI de una playlist de Spotify, o la ruta de una "
                                                 "carpeta con música")
    nueva.add_argument("--voz", help="un alias de [voces] de cassette-dj (por defecto, uno libre al azar)")
    nueva.add_argument("--idioma", choices=["es", "en"], help="el idioma del DJ (por defecto, el de la voz)")
    nueva.add_argument("--icono", help="una imagen PNG, JPG o SVG para el logo (se copia a la carpeta de la config)")
    nueva.add_argument("--sin-peticiones", action="store_true",
                       help="que la emisora no acepte peticiones del público (lo que encola un oyente suena solo para él)")
    nueva.add_argument("--ventana", action="store_true",
                       help="abre la ventana para crearla (para un atajo o el clic del medio de Waybar; hace falta "
                            "GTK3 en el Python del sistema); el nombre y el origen se piden ahí")
    borrar = sub.add_parser("borrar", parents=[comun], help="saca una emisora de estaciones.json (pregunta antes)")
    borrar.add_argument("nombre", help="el nombre de la emisora (sin importar mayúsculas)")
    borrar.add_argument("--si", action="store_true", help="no preguntar")
    renombrar = sub.add_parser("renombrar", parents=[comun], help="le cambia el nombre a una emisora")
    renombrar.add_argument("nombre", help="el nombre actual (sin importar mayúsculas)")
    renombrar.add_argument("nuevo", help="el nombre nuevo")
    mover = sub.add_parser("mover", parents=[comun], help="cambia el orden de una emisora (en el dial y en el menú)")
    mover.add_argument("nombre", help="el nombre de la emisora (sin importar mayúsculas)")
    mover.add_argument("donde", help="arriba (una más cerca de la primera), abajo, o la posición que va a ocupar (1 es la primera)")
    icono = sub.add_parser("icono", parents=[comun], help="le pone o le saca el logo a una emisora")
    icono.add_argument("nombre", help="el nombre de la emisora (sin importar mayúsculas)")
    icono.add_argument("ruta", nargs="?", help="una imagen PNG, JPG o SVG (se copia a la carpeta de la config)")
    icono.add_argument("--quitar", action="store_true", help="sacarle el logo puesto a mano (el archivo no se borra; "
                       "una de Spotify vuelve a usar la imagen de su playlist)")
    peticiones = sub.add_parser("peticiones", parents=[comun],
                                help="activa o desactiva las peticiones del público en una emisora")
    peticiones.add_argument("nombre", help="el nombre de la emisora (sin importar mayúsculas)")
    peticiones.add_argument("valor", choices=["si", "no"], help="si: lo que encola un oyente suena para todos; "
                                                                "no: suena solo para él")
    voces = sub.add_parser("voces", help="las voces con alias que puede usar una emisora nueva")
    voces.add_argument("--json", action="store_true", help="en JSON (para el applet)")
    lan = sub.add_parser("lan", help="la radio por la red: dirección y clave para otra PC (o `regenerar` la clave)")
    lan.add_argument("accion", nargs="?", choices=["regenerar"])
    registrar = sub.add_parser("registrar", help="registra esta PC en el sitio central: una cuenta nueva (pide el "
                                                 "código del grupo) o, con --link, una que ya existe")
    registrar.add_argument("sitio", nargs="?", help="el sitio, p. ej. radio.ejemplo.com (https)")
    registrar.add_argument("--link", help="el link de la web para sumar esta PC a una cuenta que ya existe "
                                          "(https://sitio/asociar/…)")
    registrar.add_argument("--usuario", help="el nombre de usuario de la cuenta nueva (3 a 32 letras minúsculas, "
                                             "números o guiones)")
    registrar.add_argument("--nombre", help="tu nombre, el que se ve en la web")
    registrar.add_argument("--pc", help="cómo se llama esta PC en el sitio (por defecto, el hostname)")
    sub.add_parser("setup", help="te guía para dejar todo andando: Spotify, tu primera emisora y tu cadena en el sitio")
    sub.add_parser("web", help="te da el link para entrar a la web del sitio (y su QR si está qrencode)")
    cuenta = sub.add_parser("cuenta", parents=[comun], help="la cuenta de esta PC: sitio, usuario, PCs y el puente")
    cuenta.add_argument("--cerrar-sesiones", action="store_true",
                        help="cierra todas las sesiones de la web y corta las invitaciones")
    cuenta.add_argument("--borrar", action="store_true",
                        help="borra la cuenta del sitio, con todo lo que publicó (pregunta antes)")
    cuenta.add_argument("--si", action="store_true", help="con --borrar, no preguntar")
    admin = sub.add_parser("admin", help="administra las cuentas de un sitio (la clave en CASSETTE_ADMIN o por "
                                         "pregunta, sin eco)")
    admin.add_argument("sitio")
    admin.add_argument("accion", choices=["listar", "borrar", "link"])
    admin.add_argument("usuario", nargs="?", help="la cuenta (para borrar y link)")
    spotify = sub.add_parser("spotify", help="Spotify como fuente de emisoras: sesión y estado")
    spotify_sub = spotify.add_subparsers(dest="accion", required=True)
    spotify_sub.add_parser("login", help="abre el navegador para darle permiso a cassette-fm en tu cuenta")
    spotify_sub.add_parser("estado", help="la sesión de Spotify y los temas de cada emisora de Spotify")
    dj = sub.add_parser("dj", help="el DJ: ver el estado, probar un clip o pedir una intervención")
    dj_sub = dj.add_subparsers(dest="accion", required=True)
    dj_sub.add_parser("estado", parents=[comun], help="qué tiene programado el DJ")
    probar = dj_sub.add_parser("probar", parents=[comun], help="registra un clip de prueba en el próximo hueco")
    probar.add_argument("--audio", help="audio a usar (por defecto, un clip de tonos)")
    probar.add_argument("--en", type=float, default=20.0, help="segundos mínimos de antelación (20)")
    pedir = dj_sub.add_parser("pedir", parents=[comun],
                              help="le pide una intervención real al servicio DJ para el próximo hueco")
    pedir.add_argument("--en", type=float, default=20.0, help="segundos mínimos de antelación (20)")
    limpiar = dj_sub.add_parser("limpiar", parents=[comun],
                                help="vacía las intervenciones reservadas del DJ (todas o las de una emisora), borra sus clips "
                                     "y cancela el pedido en curso, sin parar la radio")
    limpiar.add_argument("emisora", nargs="*", help="solo las de esta emisora (por defecto, todas)")
    modo = dj_sub.add_parser("modo", parents=[comun],
                             help="muestra o cambia cómo redacta el DJ: plantillas (por defecto), llm o "
                                  "apagado (la radio sigue sin locutor)")
    modo.add_argument("nuevo", nargs="?", choices=["plantillas", "llm", "apagado"])
    return parser


def _imprimir_planificador(p) -> None:
    if not p:
        return
    if p.get("apagado"):
        print("locutor apagado (para prenderlo: cassette dj modo plantillas o llm)")
        return
    if p["servicio"] == "ok":
        print("servicio DJ: ok")
    else:
        espera = f" · reintento en {p['proximo_intento_en']:.0f} s" if p.get("proximo_intento_en") else ""
        print(f"servicio DJ: no responde ({p['error']}){espera}")
    if p.get("en_curso"):
        print(f"pedido en curso: {p['en_curso']['estacion']} ({p['en_curso']['estado']})")


def _ejecutar_dj(args, puerto: int) -> None:
    if args.accion == "estado":
        e = _llamar(puerto, "GET", "/dj")
        if not e["activo"]:
            print("DJ apagado")
            return
        desfase = f"{e['desfase_segundos']:.1f} s" if e["desfase_segundos"] is not None else "—"
        print(f"DJ activo · habla: {'sí' if e['hablando'] else 'no'} · desfase: {desfase}")
        for i in e["intervenciones"]:
            print(f"  {i['estacion']} · en {i['en_segundos']:.0f} s · {i['duracion']:.1f} s · {i['texto']}")
        _imprimir_planificador(e.get("planificador"))
    elif args.accion == "modo":
        r = _llamar(puerto, "GET" if args.nuevo is None else "POST", "/dj/modo",
                    None if args.nuevo is None else {"modo": args.nuevo})
        extra = ""
        if args.nuevo == "llm":
            extra = {"ok": " (el LLM responde)",
                     "falta el modelo": " (¡el modelo no está descargado! corré scripts/instalar-llm.sh; hasta "
                                        "entonces las frases salen por plantillas)"}.get(
                r.get("llm"), " (¡el LLM no responde! las frases van a salir por plantillas hasta que arranque Ollama)")
        print(f"Modo del DJ: {r['modo']}{extra}.")
        if r["modo"] == "llm":
            print("(vuelve a plantillas al reiniciar el servicio DJ)")
        elif r["modo"] == "apagado":
            print("La radio sigue sin locutor y no le pide nada al servicio DJ, que suelta la voz y el LLM de la "
                  "memoria en unos minutos. Queda así aunque reinicies; para prenderlo: cassette dj modo plantillas "
                  "(o llm).")
    elif args.accion == "pedir":
        r = _llamar(puerto, "POST", "/dj/pedir", {"en_segundos": args.en})
        print(f"Se le pidió una intervención al servicio DJ para «{r['tema']}» en {r['estacion']}: "
              f"va a hablar en {r['en_segundos']:.0f} s si está lista a tiempo.")
    else:
        audio = str(Path(args.audio).resolve()) if args.audio else None
        cuerpo = {"en_segundos": args.en}
        if audio:
            cuerpo["audio"] = audio
        r = _llamar(puerto, "POST", "/dj/probar", cuerpo)
        tema = Path(r["pista_destino"]).stem
        print(f"El DJ va a hablar en {r['en_segundos']:.0f} s, justo después de que arranque «{tema}» "
              f"en {r['estacion']}.")


def _plural(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def _resumen_limpieza(r: dict) -> str:
    cantidad = (f"{_plural(r['intervenciones'], 'intervención', 'intervenciones')} y "
                f"{_plural(r['clips'], 'clip', 'clips')}")
    verbo = "Se limpió" if r["intervenciones"] == 1 else "Se limpiaron"
    donde = f"de «{r['estacion']}»" if r.get("estacion") else "de todas las emisoras"
    texto = f"{verbo} {cantidad} {donde}."
    if r.get("conservadas"):
        texto += " Se dejó la que está sonando ahora."
    if r.get("pedido_cancelado"):
        texto += " Se canceló el pedido en curso del planificador."
    return texto


def _limpiar_sin_radio(rutas, texto: str | None) -> dict:
    """`cassette dj limpiar` con la radio apagada: vacía `intervenciones.json`, borra sus clips (y los de las voces compartidas
    en `runtime/voces`) y descarta el pedido en curso guardado del planificador. `_ErrorCli` si la emisora no existe."""
    from cassette_fm import emisora_nueva
    from cassette_fm.intervenciones import RegistroIntervenciones
    registro = RegistroIntervenciones(rutas.intervenciones, rutas.clips)
    nombre = None
    if texto:
        try:
            conocidas = [e.get("nombre").strip() for e in emisora_nueva.leer_crudo(rutas.emisoras)
                         if isinstance(e, dict) and isinstance(e.get("nombre"), str)]
        except config.ErrorConfig:
            conocidas = []
        conocidas += [i.estacion for i in registro.todas() if i.estacion not in conocidas]     # también las de otras cadenas
        buscado = emisora_nueva._normalizar(texto.strip())          # como la radio: el nombre exacto o un prefijo único
        exactas = [c for c in conocidas if emisora_nueva._normalizar(c) == buscado]
        prefijo = [c for c in conocidas if emisora_nueva._normalizar(c).startswith(buscado)]
        if exactas:
            nombre = exactas[0]
        elif len(prefijo) == 1:
            nombre = prefijo[0]
        else:
            hay = ", ".join(conocidas) or "ninguna"
            raise _ErrorCli(f"la emisora «{texto}» es ambigua (hay: {hay})" if prefijo
                            else f"no hay ninguna emisora que se llame «{texto}» (hay: {hay})")
    quitadas, clips = registro.vaciar(nombre, carpetas_extra=(rutas.runtime / "voces",))
    return {"estacion": nombre, "intervenciones": len(quitadas), "clips": clips, "conservadas": 0,
            "pedido_cancelado": _descartar_pedido_guardado(rutas.planificador, nombre)}


def _descartar_pedido_guardado(archivo: Path, nombre: str | None) -> bool:
    """Saca de `planificador.json` el `en_curso` (si es de `nombre`, o de cualquiera sin nombre) y la `ultima` intervención
    de esa emisora (o de todas), como hace el planificador con la radio andando; no toca nada más. True si había un
    pedido en curso."""
    try:
        datos = json.loads(archivo.read_text(encoding="utf-8"))
        if not isinstance(datos, dict):
            return False
        en_curso = datos.get("en_curso")
        hay_pedido = isinstance(en_curso, dict) and (nombre is None or en_curso.get("estacion") == nombre)
        ultima = datos.get("ultima")
        if isinstance(ultima, dict):
            datos["ultima"] = {} if nombre is None else {n: v for n, v in ultima.items() if n != nombre}
        if hay_pedido:
            datos["en_curso"] = None
        elif datos.get("ultima") == ultima:
            return False
        tmp = archivo.with_suffix(archivo.suffix + ".tmp")
        tmp.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, archivo)
        return hay_pedido
    except (OSError, ValueError):
        return False


def _dj_limpiar(args, rutas, puerto: int) -> int:
    texto = " ".join(args.emisora).strip() or None
    try:
        try:
            r = _llamar(puerto, "POST", "/dj/limpiar", {"estacion": texto} if texto else {})
            print(_resumen_limpieza(r))
        except _ServicioCaido:
            r = _limpiar_sin_radio(rutas, texto)
            print("La radio no está corriendo: se limpiaron directamente el archivo de intervenciones y los clips.")
            print(_resumen_limpieza(r))
    except _ErrorCli as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def _emisora_de_otra_cadena(puerto: int, texto: str) -> tuple[str, str] | None:
    """`(usuario, emisora)` si `texto` es `usuario/emisora` de una cadena ajena (la primera `/` separa) listada en
    `/api/cadenas` (la propia también, con el prefijo de mi usuario); None si es una emisora de esta PC (también una que
    tenga `/` en el nombre, como «AC/DC») o el servicio no sabe de cadenas."""
    usuario, barra, emisora = texto.partition("/")
    if not barra or not emisora:
        return None
    try:
        cadenas = _llamar(puerto, "GET", "/api/cadenas").get("cadenas") or []
    except _ServicioCaido:
        raise
    except (_ErrorCli, AttributeError):
        return None
    if cadenas and any(e.get("nombre") == texto for e in cadenas[0].get("emisoras") or []):
        return None                       # la primera es la propia: esta emisora es mía
    # también el usuario propio: la emisora puede ser de mi cuenta y de otra PC (el servicio la resuelve acá si esta PC
    # la tiene y por el sitio si no; la entrada propia de `/api/cadenas` solo lista lo que hay en esta PC)
    if usuario and any(c.get("usuario") == usuario for c in cadenas):
        return usuario, emisora
    return None


def _imprimir_cadenas(datos: dict, estado: dict, color: bool | None = None) -> None:
    """Cada cadena con sus emisoras: `▶` en la que suena y `🎧` quién más la escucha. Las que esta PC no puede tocar
    (`disponible` en false: Spotify sin Premium) llevan el aviso y, en una terminal, van en gris."""
    color = sys.stdout.isatty() if color is None else color
    sonando = (estado.get("usuario"), estado.get("estacion")) if estado.get("encendida") else None
    for i, cadena in enumerate(datos.get("cadenas") or []):
        propia = i == 0
        nombre = cadena.get("nombre") or cadena.get("usuario") or ""
        usuario = cadena.get("usuario") or ""
        print(f"{nombre} (@{usuario})" if usuario and usuario != nombre else (nombre or "esta PC"))
        for e in cadena.get("emisoras") or []:
            suena = sonando is not None and e["nombre"] == sonando[1] and (
                sonando[0] is None if propia else sonando[0] == usuario)
            oyentes = ", ".join(o.get("nombre") or o.get("usuario") or "" for o in e.get("oyentes") or [])
            linea = f"  {'▶' if suena else ' '} {e['nombre']}{f'  🎧 {oyentes}' if oyentes else ''}"
            if e.get("disponible") is False:
                linea += "  (solo con Spotify Premium)"
                if color:
                    linea = f"\033[2m{linea}\033[0m"
            print(linea)


def _modulo_waybar(puerto: int) -> None:
    """`cassette waybar`: no termina (Waybar lo corre y lee su salida). Si la radio no responde, el módulo lo muestra y
    sigue intentando."""
    from cassette_fm import waybar

    def leer() -> dict | None:
        # cualquier respuesta rara (otra cosa en el puerto) cuenta como "no responde": el módulo no se muere
        try:
            estado = _llamar(puerto, "GET", "/estado", timeout=2)
        except (_ErrorCli, ValueError, OSError):
            return None
        return estado if isinstance(estado, dict) else None

    try:
        waybar.correr(leer, lambda linea: print(linea, flush=True), glifos=waybar.elegir_glifos(waybar.familias_fc))
    except KeyboardInterrupt:
        pass


def _avisar_en_el_escritorio(mensaje: str) -> None:
    """Una notificación (si hay `notify-send`): `--ventana` lo lanza un atajo o un clic, y nadie ve la terminal."""
    notificar = shutil.which("notify-send")
    if notificar:
        try:
            subprocess.run([notificar, "--", "cassette-fm", escapar_markup(mensaje)], timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass


def _python_con_gtk() -> str | None:
    """El primer Python del sistema que puede abrir una ventana GTK3 (PyGObject no va en el .venv), o None."""
    from cassette_fm import ventana_dial
    for python in ventana_dial.pythons_del_sistema(shutil.which, sys.prefix):
        try:
            con_gtk = subprocess.run([python, "-c", ventana_dial.PRUEBA_GTK], capture_output=True,
                                     timeout=5).returncode == 0
        except (OSError, subprocess.SubprocessError):
            con_gtk = False
        if con_gtk:
            return python
    return None


def _nueva_en_ventana() -> int:
    """`cassette nueva --ventana`: abre la ventana de emisora nueva (nueva_gtk.py, con el Python del sistema) sin
    atarse; ella corre después `cassette nueva` con lo que se complete. Sin GTK3 avisa en el escritorio (lo lanza un
    atajo o un clic: nadie ve la terminal) que se use `cassette nueva` desde una terminal."""
    from cassette_fm import nueva_ventana
    python = _python_con_gtk()
    if python is None:
        mensaje = "no hay GTK3 para abrir la ventana de emisora nueva: usá `cassette nueva` desde una terminal"
        _avisar_en_el_escritorio(mensaje)
        print(mensaje, file=sys.stderr)
        return 1
    script = Path(__file__).resolve().parent / "nueva_gtk.py"
    cassette = shutil.which("cassette") or os.path.abspath(sys.argv[0])
    subprocess.Popen(nueva_ventana.comando_nueva_gtk(python, str(script), cassette), start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return 0


def _dial_en_ventana(args, puerto: int) -> None:
    """`cassette dial --ventana`: si el dial de la ventana ya está abierto lo cierra (como el atajo del dial de
    Cinnamon); si no, abre el dial de logos (dial_gtk.py, con el Python del sistema si tiene GTK3) o, si no se puede,
    una terminal nueva con `cassette dial --en-ventana`; en los dos casos sin atarse."""
    import signal
    from cassette_fm import ventana_dial
    archivo = ventana_dial.ruta_pid(os.environ.get("XDG_RUNTIME_DIR"))
    try:
        texto = archivo.read_text()
    except OSError:
        texto = None
    abierto = ventana_dial.dial_abierto(texto, ventana_dial.leer_cmdline)
    if abierto is not None:
        try:
            os.kill(abierto, signal.SIGTERM)
        except OSError:
            pass
        return
    try:
        _llamar(puerto, "GET", "/estado", timeout=3)
    except _ErrorCli as e:
        _avisar_en_el_escritorio(str(e))
        raise
    # el dial de logos (GTK3) si el Python del sistema lo puede correr; si no, el de la terminal
    script = Path(__file__).resolve().parent / "dial_gtk.py"
    python = _python_con_gtk()
    if python:
        subprocess.Popen(ventana_dial.comando_dial_gtk(python, str(script), puerto), start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    dial = [shutil.which("cassette") or os.path.abspath(sys.argv[0]), "dial", "--en-ventana"]
    if hasattr(args, "puerto"):
        dial += ["--puerto", str(args.puerto)]
    argv = ventana_dial.comando_terminal(dial, shutil.which, os.environ.get("TERMINAL"))
    if argv is None:
        mensaje = "no encontré una terminal para abrir el dial: abrí una y corré `cassette dial`"
        _avisar_en_el_escritorio(mensaje)
        raise _ErrorCli(mensaje)
    subprocess.Popen(argv, start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


def _registrar_dial_en_ventana() -> Path:
    """El dial de la ventana deja su PID (para que `--ventana` lo cierre) y sale limpio con SIGTERM: curses devuelve la
    terminal a su estado y la ventana se cierra porque su comando terminó."""
    import signal
    from cassette_fm import ventana_dial
    archivo = ventana_dial.ruta_pid(os.environ.get("XDG_RUNTIME_DIR"))
    try:
        archivo.parent.mkdir(parents=True, exist_ok=True)
        archivo.write_text(f"{os.getpid()}\n")
    except OSError:
        pass                                            # sin el archivo, el atajo abre otro en vez de cerrar este
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    return archivo


def _borrar_dial_en_ventana(archivo: Path) -> None:
    try:
        if archivo.read_text().strip() == str(os.getpid()):        # no borrar el de otro dial que se abrió después
            archivo.unlink()
    except OSError:
        pass


def _ejecutar(args, puerto: int) -> None:
    if args.comando == "status":
        print(_linea_estado(_llamar(puerto, "GET", "/estado")))
    elif args.comando == "list":
        estado = _llamar(puerto, "GET", "/estado")
        for e in _llamar(puerto, "GET", "/estaciones"):
            actual = estado["encendida"] and e["nombre"] == estado["estacion"]
            print(f"{'▶' if actual else ' '} {e['nombre']} ({e['pistas']} temas)")
    elif args.comando == "tune":
        texto = " ".join(args.nombre)
        ajena = _emisora_de_otra_cadena(puerto, texto)
        if ajena is not None:
            # el servicio espera hasta 10 s la respuesta del sitio: que su 503 llegue antes que el timeout del cliente
            print(_linea_estado(_llamar(puerto, "POST", "/api/sintonizar",
                                        {"usuario": ajena[0], "estacion": ajena[1]}, timeout=20)))
        else:
            print(_linea_estado(_llamar(puerto, "POST", "/sintonizar", {"estacion": texto})))
    elif args.comando in ("dial", "sintonizar") and args.ventana:
        _dial_en_ventana(args, puerto)
    elif args.comando in ("dial", "sintonizar"):
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise _ErrorCli("`cassette dial` necesita una terminal")
        from cassette_fm import dial_terminal
        _llamar(puerto, "GET", "/estado")               # si el servicio no corre, el error de siempre antes de la pantalla
        archivo_pid = _registrar_dial_en_ventana() if args.en_ventana else None
        try:
            dial_terminal.correr(
                lambda metodo, ruta, cuerpo=None, timeout=10: _llamar(puerto, metodo, ruta, cuerpo, timeout),
                _linea_estado, _ErrorCli, cerrar_al_elegir=args.en_ventana)
        finally:
            if archivo_pid is not None:
                _borrar_dial_en_ventana(archivo_pid)
    elif args.comando == "cadenas":
        _imprimir_cadenas(_llamar(puerto, "GET", "/api/cadenas"), _llamar(puerto, "GET", "/estado"))
    elif args.comando == "waybar":
        _modulo_waybar(puerto)
    elif args.comando == "dj":
        _ejecutar_dj(args, puerto)
    elif args.comando == "locutor":
        mutear = args.accion == "mutear"
        _llamar(puerto, "POST", "/locutor", {"muteado": mutear})
        print("Locutor muteado." if mutear else "Locutor activado.")
    elif args.comando == "vol":
        v = args.valor
        try:
            cuerpo = {"delta": int(v)} if v[0] in "+-" else {"valor": int(v)}
        except ValueError:
            raise _ErrorCli(f"volumen inválido: {v!r} (usá N, +N o -N)")
        print(_linea_estado(_llamar(puerto, "POST", "/volumen", cuerpo)))
    else:
        # el rescan relee carpetas y playlists de Spotify (cada una con su timeout): espera bastante más
        espera = 120 if args.comando == "rescan" else 10
        print(_linea_estado(_llamar(puerto, "POST", f"/{ACCIONES[args.comando]}", timeout=espera)))


def _instalar_atajos() -> int:
    ejecutable = shutil.which("cassette")
    if ejecutable is None:
        print("instalá cassette en el PATH primero (scripts/instalar-radio.sh)", file=sys.stderr)
        return 1
    try:
        for mensaje in atajos.instalar(ejecutable, atajos.gsettings):
            print(mensaje)
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"no se pudo configurar Cinnamon con gsettings: {e}", file=sys.stderr)
        return 1
    return 0


def _integrar_wayland() -> int:
    ejecutable = shutil.which("cassette")
    if ejecutable is None:
        print("instalá cassette en el PATH primero (scripts/instalar-radio.sh)", file=sys.stderr)
        return 1
    from cassette_fm import integracion_wayland
    config_dir = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    try:
        mensajes = integracion_wayland.instalar(ejecutable, config_dir, dict(os.environ), _ejecutar_comando)
    except OSError as e:
        print(f"no se pudo escribir la configuración: {e}", file=sys.stderr)
        return 1
    for mensaje in mensajes:
        print(mensaje)
    print("En cualquier escritorio, `cassette dial --ventana` abre el dial (y lo cierra si ya está abierto): "
          "podés atarlo a un atajo.")
    return 0


def _origen_applet() -> Path:
    return Path(__file__).resolve().parents[2] / "applet" / applet.UUID


def _instalar_applet() -> int:
    origen = _origen_applet()
    if not origen.is_dir():
        print(f"no se encuentra el applet en {origen}: corré cassette desde una instalación "
              "en modo editable del repo (scripts/instalar-radio.sh)", file=sys.stderr)
        return 1
    datos = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    try:
        for mensaje in applet.instalar(origen, datos / "cinnamon" / "applets", atajos.gsettings):
            print(mensaje)
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"no se pudo instalar el applet: {e}", file=sys.stderr)
        return 1
    return 0


def _lan(args, cfg, rutas) -> int:
    from cassette_fm import lan_acceso
    token = (lan_acceso.regenerar_token(rutas.lan_token) if args.accion == "regenerar"
             else lan_acceso.leer_o_crear_token(rutas.lan_token))
    if args.accion == "regenerar":
        print("Clave nueva: rige enseguida y corta a los oyentes conectados (la vieja ya no sirve).")
    elif not cfg.lan.activo:
        print("La radio por la red está apagada: poné `activo = true` en la sección [lan] de config.toml y "
              "reiniciá el servicio.")
    direccion = lan_acceso.direccion_para_mostrar(cfg.lan.escuchar)
    print(f"Dirección: http://{direccion}:{cfg.lan.puerto}")
    print(f"Clave:     {token}")
    return 0


def _preguntar(texto: str) -> str:
    try:
        return input(texto).strip()
    except EOFError:
        return ""


def _confirmar(pregunta: str, si: bool, sin_preguntar: str) -> bool:
    """Una acción destructiva: pregunta (s/N), salvo con --si; sin terminal exige --si."""
    if si:
        return True
    if not sys.stdin.isatty():
        print(sin_preguntar, file=sys.stderr)
        return False
    if _preguntar(pregunta + " (s/N) ").casefold() not in _SI:
        print("No se borró nada.")
        return False
    return True


def _tiene_emisoras_de_spotify(rutas) -> bool:
    from cassette_fm import emisora_nueva
    try:
        emisoras = emisora_nueva.leer_crudo(rutas.emisoras) if rutas.emisoras.exists() else []
    except config.ErrorConfig:
        return False
    return any(isinstance(e.get("fuente"), dict) and "spotify" in e["fuente"] for e in emisoras)


def _registrar(args, rutas, aconsejar_reinicio: bool = True) -> int:
    from cassette_fm import cuenta
    try:
        if cuenta.leer(rutas) is not None:
            raise cuenta.ErrorCuenta("esta PC ya tiene una cuenta: para registrarla de nuevo, primero "
                                     "`cassette cuenta --borrar`")
        nombre_pc = args.pc or socket.gethostname()
        if args.link:
            c = cuenta.asociar(args.link, nombre_pc, rutas)
        elif args.sitio:
            usuario = (args.usuario or _preguntar("Usuario para la cuenta (letras minúsculas, números o guiones): ")).lower()
            if not usuario:
                raise cuenta.ErrorCuenta("hace falta un usuario")
            nombre = args.nombre or _preguntar(f"Tu nombre, el que se ve en la web [{usuario}]: ") or usuario
            codigo = getpass.getpass("Código del grupo: ")
            c = cuenta.registrar(args.sitio, codigo, usuario, nombre, nombre_pc, rutas)
        else:
            raise cuenta.ErrorCuenta("decime el sitio (`cassette registrar radio.ejemplo.com`) o el link de la web "
                                     "(`cassette registrar --link https://…/asociar/…`)")
    except cuenta.ErrorCuenta as e:
        print(e, file=sys.stderr)
        return 1
    print(f"✓ Esta PC quedó en la cuenta «{c.usuario}» de {c.sitio}.")
    if c.publica:
        print("Publica las emisoras de Spotify de la cuenta.")
    elif _tiene_emisoras_de_spotify(rutas):
        print("Ojo: esta PC queda como receptor: sus emisoras no se publican (las publica otra PC de la cuenta).")
    # el servicio que ya corre leyó la cuenta (o su falta) al arrancar: el puente al sitio recién conecta al reiniciarlo
    if aconsejar_reinicio:
        print(f"Reiniciá el servicio para que se conecte al sitio: `systemctl --user restart {config.unidad('cassette-fm')}`.")
    print("Para entrar a la web: `cassette web`.")
    return 0


def _setup(cfg, rutas, puerto: int) -> int:
    from cassette_fm import asistente

    def leer(texto: str, secreto: bool = False) -> str:
        try:
            return (getpass.getpass(texto) if secreto else input(texto)).strip()
        except EOFError:        # sin terminal no hay cómo seguir: se corta como con Ctrl+C, en vez de repreguntar
            raise KeyboardInterrupt from None

    def abrir(url: str) -> None:
        try:
            subprocess.Popen(["xdg-open", url], start_new_session=True, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        except OSError:
            pass
        print(f"Si no se abrió, copiá: {url}")

    def despertar(sitio: str) -> bool:
        """Un GET al sitio (Render duerme los servicios gratis y tardan en arrancar): cualquier respuesta HTTP, aun un
        404, quiere decir que despertó."""
        try:
            urllib.request.urlopen(sitio.rstrip("/") + "/", timeout=90).close()
        except urllib.error.HTTPError:
            return True
        except (urllib.error.URLError, OSError, http.client.HTTPException):
            return False
        return True

    def nueva(nombre: str, link: str) -> int:
        try:        # el paso del Client ID acaba de escribir config.toml: la emisora se crea con lo que quedó
            cfg_actual = config.cargar_config(rutas.config)
        except config.ErrorConfig:
            cfg_actual = cfg
        return _nueva(argparse.Namespace(nombre=nombre, origen=link, voz=None, idioma=None, icono=None),
                      cfg_actual, rutas, puerto)

    def estado() -> dict | None:
        try:
            return _llamar(puerto, "GET", "/estado")
        except _ErrorCli:
            return None

    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    entorno = asistente.Entorno(
        rutas=rutas, puerto=puerto, repo=Path(cassette_fm.__file__).resolve().parents[2],
        unidades=config_home / "systemd" / "user",
        preguntar=leer, preguntar_secreto=lambda texto: leer(texto, secreto=True), abrir=abrir,
        correr=subprocess.call, estado=estado,
        nueva=nueva, despertar=despertar,
        registrar=lambda sitio, link: _registrar(argparse.Namespace(sitio=sitio, link=link, usuario=None,
                                                                    nombre=None, pc=None), rutas,
                                                 aconsejar_reinicio=False))
    try:
        return asistente.correr_asistente(entorno)
    except KeyboardInterrupt:
        print("\nCortado: volvé a correr `cassette setup` para seguir desde acá")
        return 130


def _web(rutas) -> int:
    from cassette_fm import cuenta
    try:
        url = cuenta.pedir_link_web(rutas)
    except cuenta.ErrorCuenta as e:
        print(e, file=sys.stderr)
        return 1
    print("Abrí este link para entrar a la web (sirve una sola vez y vence en 10 minutos):")
    print(f"    {url}")
    if shutil.which("qrencode"):
        subprocess.run(["qrencode", "-t", "ANSIUTF8"], input=url, text=True, check=False)   # por stdin: en argv se vería en `ps`
    return 0


def _estado_del_puente(puerto: int) -> str:
    try:
        sitio = _llamar(puerto, "GET", "/estado").get("sitio")
    except _ServicioCaido:
        return "? (la radio no está corriendo)"
    except _ErrorCli as e:
        return f"? ({e})"
    if sitio is None:
        return "el servicio corre sin el puente (reinicialo para que se conecte)"
    if sitio.get("conectado"):
        if sitio.get("piezas"):
            return "conectado (el sitio guarda las piezas de las emisoras de carpetas)"
        return "conectado (el sitio no tiene almacenamiento de piezas: las emisoras de carpetas no se comparten)"
    return "sin conexión con el sitio (se reintenta solo)" + (f": {sitio['error']}" if sitio.get("error") else "")


def _cuenta(args, rutas, puerto: int) -> int:
    from cassette_fm import cuenta
    try:
        if args.cerrar_sesiones:
            cuenta.cerrar_sesiones(rutas)
            print("Se cerraron todas las sesiones de la web; para volver a entrar, `cassette web`.")
            return 0
        if args.borrar:
            local = cuenta.leer(rutas)
            if local is None:
                raise cuenta.ErrorCuenta("esta PC no tiene cuenta")
            if not _confirmar(f"¿Borro la cuenta «{local[0].usuario}» del sitio, con todo lo que publicó? "
                              f"Se corta la web y todas sus PCs.", args.si,
                              "para borrar la cuenta sin preguntar, agregá --si"):
                return 1
            cuenta.borrar(rutas)
            print(f"✗ La cuenta «{local[0].usuario}» ya no existe.")
            return 0
        local = cuenta.leer(rutas)
        if local is None:
            raise cuenta.ErrorCuenta("esta PC no tiene cuenta: registrala con `cassette registrar SITIO` o con "
                                     "`cassette registrar --link LINK`")
        c = local[0]
        print(f"Sitio:     {c.sitio}")
        print(f"Usuario:   {c.usuario}")
        try:
            datos = cuenta.datos(rutas)
        except cuenta.ErrorCuenta as e:
            print(f"PCs:       ? ({e})")
        else:
            propia = datos.get("pc")
            print(f"PCs:       {len(datos.get('pcs', []))}")
            for p in datos.get("pcs", []):
                print(f"  {p['nombre']}{' (esta)' if p['id'] == propia else ''} · "
                      f"{'publica' if p['publica'] else 'receptor'}")
        print(f"Puente:    {_estado_del_puente(puerto)}")
    except cuenta.ErrorCuenta as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def _admin(args, parser) -> int:
    from cassette_fm import cuenta
    if args.accion != "listar" and not args.usuario:
        parser.error(f"`admin {args.accion}` necesita el usuario de la cuenta")
    clave = os.environ.get("CASSETTE_ADMIN") or getpass.getpass("Clave de administración: ")
    try:
        if args.accion == "listar":
            lista = cuenta.admin_listar(args.sitio, clave)
            if not lista:
                print("No hay cuentas.")
            for c in lista:
                pcs = ", ".join(f"{p['nombre']}{' (publica)' if p['publica'] else ''}" for p in c["pcs"]) or "sin PCs"
                print(f"{c['usuario']:<24} {c['nombre']:<24} {pcs}")
        elif args.accion == "borrar":
            cuenta.admin_borrar(args.sitio, clave, args.usuario)
            print(f"✗ La cuenta «{args.usuario}» ya no existe.")
        else:
            print("Link para asociar una PC nueva (sirve una sola vez; en esa PC: `cassette registrar --link …`):")
            print(f"    {cuenta.admin_link(args.sitio, clave, args.usuario)}")
    except cuenta.ErrorCuenta as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def _duracion(segundos: float) -> str:
    if segundos < 60:
        return f"{int(segundos)} s"
    if segundos < 3600:
        return f"{int(segundos // 60)} min"
    return f"{int(segundos // 3600)} h {int(segundos % 3600 // 60)} min"


def _spotify(args, cfg, rutas) -> int:
    from cassette_fm.spotify import sesion
    s = sesion.Sesion(rutas.spotify_token, cfg.spotify)
    try:
        if args.accion == "login":
            print("Se abre el navegador: aceptá los permisos de cassette-fm y volvé acá.")
            sesion.login(s, cfg.spotify)
            print("Listo: sesión de Spotify guardada.")
        elif args.accion == "estado":
            return _spotify_estado(cfg, rutas, s)
    except sesion.ErrorSesion as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def _hoy():
    import datetime
    return datetime.date.today()


def _estado_soloist(c) -> None:
    """Soloist: si responde, si tiene sesión y si es el dispositivo activo; y cuánto le queda al build (90 días)."""
    import datetime
    import re
    import subprocess
    import threading
    from cassette_fm.spotify.api import ErrorSpotify
    from cassette_fm.spotify.soloist import ClienteSoloist
    auth: dict = {}
    llego = threading.Event()

    def evento(e):
        if e.get("type") == "auth_state":
            auth.update(e)
            llego.set()
    cliente = ClienteSoloist(c.soloist_ws, al_evento=evento)
    try:
        cliente.conectar(2)
        cliente.comando("get_auth_state")
        if llego.wait(2):
            si = lambda v: "sí" if v else "no"      # noqa: E731
            print(f"Soloist: corriendo · sesión: {si(auth.get('logged_in'))} · activo: {si(auth.get('is_active'))}")
        else:
            print("Soloist: corriendo, pero no contestó el estado de la sesión")
    except ErrorSpotify as e:
        print(f"Soloist: no responde ({e}) — journalctl --user -u cassette-soloist -e")
    finally:
        cliente.cerrar()
    try:
        version = subprocess.run([str(c.soloist_bin), "--version"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        print(f"Soloist: no está instalado en {c.soloist_bin} (scripts/instalar-spotify.sh)")
        return
    m = re.search(r"\((\d{8})\)", version)
    if not m:
        return
    vence = datetime.datetime.strptime(m.group(1), "%Y%m%d").date() + datetime.timedelta(days=90)
    dias = (vence - _hoy()).days
    if dias < 14:
        print(f"⚠ Soloist vence en {dias} días: corré scripts/actualizar-soloist.sh")
    else:
        print(f"Soloist build {m.group(1)}: vence en {dias} días")


def _spotify_estado(cfg, rutas, s) -> int:
    from cassette_fm import emisoras, servicio
    from cassette_fm.spotify.api import ClienteSpotify, ErrorSpotify
    _estado_soloist(cfg.spotify)
    try:
        yo = ClienteSpotify(s, cfg.spotify).get("/me")
    except ErrorSpotify as e:
        print(f"Sesión de Spotify: {e}", file=sys.stderr)
        return 1
    print(f"Sesión de Spotify: {yo.get('display_name') or yo.get('id', '?')} ({yo.get('product', '?')})")
    try:
        definidas = emisoras.leer_emisoras(rutas.emisoras, cfg.dj) if rutas.emisoras.exists() else []
    except config.ErrorConfig as e:
        print(e, file=sys.stderr)
        return 1
    catalogo = servicio.catalogo_spotify(cfg, rutas)
    for e in (e for e in definidas if e.fuente.tipo == "spotify"):
        try:
            n = len(catalogo.pistas(e.fuente.valor))
            print(f"«{e.nombre}»: {n} temas (playlist «{catalogo.nombre(e.fuente.valor) or e.fuente.valor}»)")
        except ErrorSpotify as error:
            print(f"«{e.nombre}»: {error}")
    return 0


def _nueva(args, cfg, rutas, puerto: int) -> int:
    """Crea la emisora (`emisora_nueva.crear` valida todo antes de escribir), le pide a la radio que relea y la
    sintoniza."""
    from cassette_fm import emisora_nueva
    from cassette_fm.spotify.api import ErrorSpotify
    try:
        creada = emisora_nueva.crear(rutas, cfg, args.nombre, args.origen, args.voz, args.idioma, args.icono,
                                     not getattr(args, "sin_peticiones", False))
    except (config.ErrorConfig, ErrorSpotify) as e:
        print(e, file=sys.stderr)
        return 1
    nombre, temas, eleccion, compartida = creada.nombre, creada.temas, creada.eleccion, creada.compartida
    if eleccion is None:
        print(f"✓ {nombre} ({temas} temas) · sin DJ (no hay voces instaladas)")
    else:
        repetida = " (otra emisora ya usa esta voz: no quedaban libres)" if eleccion.repetida else ""
        print(f"✓ {nombre} ({temas} temas) · DJ: {eleccion.voz} ({eleccion.idioma}){repetida}")
    if compartida:
        print(f"Ojo: la emisora «{compartida}» ya usa esta carpeta; se creó igual.")
    try:
        _llamar(puerto, "POST", "/rescan", timeout=120)
    except _ServicioCaido as e:
        print(f"La emisora quedó guardada y aparece cuando arranque la radio ({e})")
        return 0
    except _ErrorCli as e:
        print(f"La emisora quedó guardada, pero la radio no pudo releer las emisoras: {e}", file=sys.stderr)
        return 1
    try:
        print(_linea_estado(_llamar(puerto, "POST", "/sintonizar", {"estacion": nombre})))
    except _ErrorCli as e:
        print(f"La emisora quedó guardada, pero la radio no la pudo sintonizar: {e}", file=sys.stderr)
        return 1
    return 0


_SI = ("s", "si", "sí", "y", "yes")


def _borrar(args, rutas, puerto: int) -> int:
    """Saca una emisora de `estaciones.json` (preguntando antes, salvo con --si) y le pide a la radio que relea."""
    from cassette_fm import emisora_nueva
    try:
        emisoras = emisora_nueva.leer_crudo(rutas.emisoras)
        i = emisora_nueva.buscar(emisoras, args.nombre)
    except config.ErrorConfig as e:
        print(e, file=sys.stderr)
        return 1
    nombre = emisoras[i]["nombre"].strip()
    if not args.si:
        if not sys.stdin.isatty():
            print(f"para borrar «{nombre}» sin preguntar, agregá --si", file=sys.stderr)
            return 1
        try:
            respuesta = input(f"¿Borro «{nombre}» ({emisora_nueva.describir(emisoras[i])})? (s/N) ")
        except EOFError:
            respuesta = ""
        if respuesta.strip().casefold() not in _SI:
            print("No se borró nada.")
            return 1
    try:
        with emisora_nueva.bloqueado(rutas.emisoras):       # se vuelve a leer: durante la pregunta pudo cambiar
            emisoras = emisora_nueva.leer_crudo(rutas.emisoras)
            i = emisora_nueva.buscar(emisoras, nombre)
            emisora_nueva.escribir(rutas.emisoras, emisoras[:i] + emisoras[i + 1:])
    except config.ErrorConfig as e:
        print(e, file=sys.stderr)
        return 1
    print(f"✗ {nombre} · ya no está en estaciones.json")
    try:
        print(_linea_estado(_llamar(puerto, "POST", "/rescan", timeout=120)))
    except _ServicioCaido:
        print("La radio no está corriendo: el cambio se ve al prenderla.")
    except _ErrorCli as e:
        print(f"La emisora quedó borrada, pero la radio no pudo releer las emisoras: {e}", file=sys.stderr)
        return 1
    return 0


def _icono(args, rutas, puerto: int) -> int:
    """Le pone (copiando la imagen a `iconos/`) o le saca el logo a una emisora; nunca borra archivos de `iconos/`
    (otra emisora puede usar el mismo)."""
    from cassette_fm import emisora_nueva
    if bool(args.ruta) == args.quitar:
        print("indicá la imagen o --quitar (una de las dos)", file=sys.stderr)
        return 1
    try:
        with emisora_nueva.bloqueado(rutas.emisoras):
            emisoras = emisora_nueva.leer_crudo(rutas.emisoras)
            i = emisora_nueva.buscar(emisoras, args.nombre)
            relativa = None if args.quitar else emisora_nueva.copiar_icono(Path(args.ruta), rutas.emisoras.parent)
            emisora = {k: v for k, v in emisoras[i].items() if k != "icono"}
            if relativa:
                emisora["icono"] = relativa
            emisoras[i] = emisora
            emisora_nueva.escribir(rutas.emisoras, emisoras)
    except config.ErrorConfig as e:
        print(e, file=sys.stderr)
        return 1
    de_spotify = isinstance(emisora.get("fuente"), dict) and "spotify" in emisora["fuente"]
    sin_manual = "el de su playlist de Spotify (si tiene imagen)" if de_spotify else "sin logo"
    print(f"🖼 {emisora['nombre'].strip()} · {relativa or sin_manual}")
    try:
        _llamar(puerto, "POST", "/rescan", timeout=120)
    except _ServicioCaido:
        print("La radio no está corriendo: el cambio se ve al prenderla.")
    except _ErrorCli as e:
        print(f"El logo quedó guardado, pero la radio no pudo releer las emisoras: {e}", file=sys.stderr)
        return 1
    return 0


def _peticiones(args, rutas, puerto: int) -> int:
    """Activa o desactiva las peticiones del público de una emisora (`"peticiones"` en `estaciones.json`); la radio lo
    toma con el rescan como cualquier otro cambio del archivo."""
    from cassette_fm import emisora_nueva
    activadas = args.valor == "si"
    try:
        with emisora_nueva.bloqueado(rutas.emisoras):
            emisoras = emisora_nueva.leer_crudo(rutas.emisoras)
            i = emisora_nueva.buscar(emisoras, args.nombre)
            emisoras[i] = dict(emisoras[i], peticiones=activadas)
            emisora_nueva.escribir(rutas.emisoras, emisoras)
    except config.ErrorConfig as e:
        print(e, file=sys.stderr)
        return 1
    print(f'"{emisoras[i]["nombre"].strip()}": peticiones del público {"activadas" if activadas else "desactivadas"}')
    try:
        _llamar(puerto, "POST", "/rescan", timeout=120)
    except _ServicioCaido:
        print("La radio no está corriendo: el cambio se ve al prenderla.")
    except _ErrorCli as e:
        print(f"El cambio quedó guardado, pero la radio no pudo releer las emisoras: {e}", file=sys.stderr)
        return 1
    return 0


def _renombrar(args, rutas, puerto: int) -> int:
    """Le cambia el nombre a una emisora; si sonaba, la radio la vuelve a sintonizar con el nombre nuevo (el orden de
    los temas sale del nombre: queda en otro punto, como una emisora nueva)."""
    from cassette_fm import emisora_nueva
    try:
        emisoras = emisora_nueva.leer_crudo(rutas.emisoras)
        i = emisora_nueva.buscar(emisoras, args.nombre)
        nuevo = emisora_nueva.chequear_nombre(emisoras[:i] + emisoras[i + 1:], args.nuevo)
    except config.ErrorConfig as e:
        print(e, file=sys.stderr)
        return 1
    viejo = emisoras[i]["nombre"].strip()
    if nuevo == viejo:
        print(f"«{viejo}» ya se llama así.")
        return 0
    try:
        antes = _llamar(puerto, "GET", "/estado")
    except _ServicioCaido:
        antes = None
    except _ErrorCli as e:
        print(e, file=sys.stderr)
        return 1
    try:
        with emisora_nueva.bloqueado(rutas.emisoras):       # se vuelve a leer: entre la primera lectura y ahora pudo cambiar
            emisoras = emisora_nueva.leer_crudo(rutas.emisoras)
            i = emisora_nueva.buscar(emisoras, args.nombre)
            nuevo = emisora_nueva.chequear_nombre(emisoras[:i] + emisoras[i + 1:], args.nuevo)
            emisoras[i] = dict(emisoras[i], nombre=nuevo)
            emisora_nueva.escribir(rutas.emisoras, emisoras)
    except config.ErrorConfig as e:
        print(e, file=sys.stderr)
        return 1
    print(f"✎ {viejo} → {nuevo}")
    if antes is None:
        print("La radio no está corriendo: el cambio se ve al prenderla.")
        return 0
    try:
        estado = _llamar(puerto, "POST", "/rescan", timeout=120)
        if antes.get("encendida") and antes.get("estacion") == viejo:     # el rescan sola la mandaría a la primera
            estado = _llamar(puerto, "POST", "/sintonizar", {"estacion": nuevo})
    except _ErrorCli as e:
        print(f"El nombre quedó cambiado, pero la radio no pudo releer las emisoras: {e}", file=sys.stderr)
        return 1
    print(_linea_estado(estado))
    return 0


def _emisoras_visibles(puerto: int) -> list[str] | None:
    """Los nombres de las emisoras que la radio tiene cargadas (`GET /estaciones`), o None si no contesta: con una
    emisora de Spotify sin red, una playlist vacía o una carpeta sin audio, la radio muestra menos que el archivo."""
    try:
        respuesta = _llamar(puerto, "GET", "/estaciones")
    except (_ServicioCaido, _ErrorCli):
        return None
    if not isinstance(respuesta, list) or not all(isinstance(e, dict) and isinstance(e.get("nombre"), str) for e in respuesta):
        return None
    return [e["nombre"] for e in respuesta]


def _mover(args, rutas, puerto: int) -> int:
    """Cambia el lugar de una emisora en `estaciones.json` (lo demás del archivo queda igual) y le pide a la radio que
    relea: el dial, el applet y la cadena publicada toman el orden nuevo. `arriba`, `abajo` y la posición cuentan sobre las
    emisoras que la radio muestra (si no contesta, sobre el archivo). Si ya está donde se pide, no toca nada."""
    from cassette_fm import emisora_nueva
    visibles = _emisoras_visibles(puerto)
    try:
        emisoras = emisora_nueva.leer_crudo(rutas.emisoras)
        i = emisora_nueva.buscar(emisoras, args.nombre)
        nombre = emisoras[i]["nombre"].strip()
        destino, posicion, cantidad = emisora_nueva.destino_de_mover_visible(args.donde, i, emisoras, visibles)
        if destino == i:
            if args.donde.strip().casefold() == "arriba":
                print(f"«{nombre}» ya es la primera.")
            elif args.donde.strip().casefold() == "abajo":
                print(f"«{nombre}» ya es la última.")
            else:
                print(f"«{nombre}» ya está en la posición {posicion + 1}.")
            return 0
        with emisora_nueva.bloqueado(rutas.emisoras):       # se vuelve a leer: entre la primera lectura y ahora pudo cambiar
            emisoras = emisora_nueva.leer_crudo(rutas.emisoras)
            i = emisora_nueva.buscar(emisoras, nombre)
            destino, posicion, cantidad = emisora_nueva.destino_de_mover_visible(args.donde, i, emisoras, visibles)
            emisora_nueva.escribir(rutas.emisoras, emisora_nueva.mover_a(emisoras, i, destino))
    except config.ErrorConfig as e:
        print(e, file=sys.stderr)
        return 1
    print(f"↕ {nombre} · posición {posicion + 1} de {cantidad}")
    try:
        print(_linea_estado(_llamar(puerto, "POST", "/rescan", timeout=120)))
    except _ServicioCaido:
        print("La radio no está corriendo: el cambio se ve al prenderla.")
    except _ErrorCli as e:
        print(f"La emisora quedó movida, pero la radio no pudo releer las emisoras: {e}", file=sys.stderr)
        return 1
    return 0


def _voces(args, rutas) -> int:
    from cassette_fm import emisora_nueva
    from cassette_fm.dj.config import cargar_config_dj, rutas_dj
    try:
        definidas = emisora_nueva.leer_crudo(rutas.emisoras) if rutas.emisoras.exists() else []
        archivo_dj = rutas_dj().config
        alias = cargar_config_dj(archivo_dj).voces if archivo_dj.exists() else {}
    except config.ErrorConfig as e:
        print(e, file=sys.stderr)
        return 1
    voces = emisora_nueva.voces_disponibles(alias, definidas)
    if args.json:
        print(json.dumps(voces, ensure_ascii=False))
        return 0
    if not voces:
        print("no hay voces con alias: se definen en [voces] del config de cassette-dj (cassette-dj voces las lista)")
    for v in voces:
        print(f"{v['alias']:<12} {v['voz']:<28} {v['idioma']:<6} {', '.join(v['emisoras'])}".rstrip())
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _armar_parser()
    args = parser.parse_args(argv)
    if args.version:
        print(__version__)
        return 0
    if args.comando is None:
        parser.print_help()
        return 0
    if args.comando == "stop":
        return detener_servicios()
    if args.comando == "start":
        return levantar_servicios()
    if args.comando == "atajos":
        return _instalar_atajos()
    if args.comando == "applet":
        return _instalar_applet()
    if args.comando == "wayland":
        return _integrar_wayland()
    if args.comando == "nueva" and args.ventana:        # la ventana pide el resto: no hace falta ni la config
        return _nueva_en_ventana()
    if args.comando == "nueva" and (args.nombre is None or args.origen is None):
        parser.error("faltan el nombre y el origen de la emisora (o usá --ventana)")
    rutas = config.rutas()
    # los comandos de la cuenta andan aunque config.toml todavía tenga la sección [nube] vieja (que pide registrar la PC)
    if args.comando == "registrar":
        return _registrar(args, rutas)
    if args.comando == "web":
        return _web(rutas)
    if args.comando == "admin":
        return _admin(args, parser)
    try:
        cfg = config.cargar_config(rutas.config)
    except config.ErrorConfig as e:
        if args.comando not in ("cuenta", "setup"):
            print(e, file=sys.stderr)
            return 1
        if args.comando == "setup":
            print(e, file=sys.stderr)        # sigue: el asistente justamente puede arreglar el Client ID
        cfg = config.Config()
    if args.comando == "setup":
        return _setup(cfg, rutas, getattr(args, "puerto", cfg.puerto))
    if args.comando == "cuenta":
        return _cuenta(args, rutas, getattr(args, "puerto", cfg.puerto))
    if args.comando == "spotify":
        return _spotify(args, cfg, rutas)
    if args.comando == "lan":
        return _lan(args, cfg, rutas)
    if args.comando == "serve":
        from cassette_fm import servicio
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
        if hasattr(args, "puerto"):
            cfg = dataclasses.replace(cfg, puerto=args.puerto)
        try:
            servicio.servir(cfg, rutas)
        except config.ErrorConfig as e:
            print(e, file=sys.stderr)
            return 1
        return 0
    if args.comando == "nueva":
        return _nueva(args, cfg, rutas, getattr(args, "puerto", cfg.puerto))
    if args.comando == "voces":
        return _voces(args, rutas)
    if args.comando == "borrar":
        return _borrar(args, rutas, getattr(args, "puerto", cfg.puerto))
    if args.comando == "mover":
        return _mover(args, rutas, getattr(args, "puerto", cfg.puerto))
    if args.comando == "icono":
        return _icono(args, rutas, getattr(args, "puerto", cfg.puerto))
    if args.comando == "peticiones":
        return _peticiones(args, rutas, getattr(args, "puerto", cfg.puerto))
    if args.comando == "renombrar":
        return _renombrar(args, rutas, getattr(args, "puerto", cfg.puerto))
    puerto = getattr(args, "puerto", cfg.puerto)
    if args.comando == "dj" and args.accion == "limpiar":
        return _dj_limpiar(args, rutas, puerto)
    try:
        try:
            _ejecutar(args, puerto)
        except _ServicioCaido:
            if args.comando != "on":
                raise
            # con el servicio detenido, `on` lo levanta y recién ahí se pone a escuchar
            levantar_servicios()
            if not _esperar_servicio(puerto):
                raise
            _ejecutar(args, puerto)
    except _ErrorCli as e:
        print(e, file=sys.stderr)
        return 1
    return 0
