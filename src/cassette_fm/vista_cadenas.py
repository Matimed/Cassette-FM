"""Las cadenas, la presencia y los íconos como los muestra la API del sitio central (`/api/cadenas`, `/api/presencia`,
`/api/icono/<usuario>/<emisora>`), armados con lo que tiene esta PC: la radio (la cadena propia, con todas sus emisoras,
también las de carpetas) y lo que el sitio le mandó (`Ajenas`: el directorio y la presencia). La usan la API local y el
servidor de la LAN, así la web, el CLI y el applet hablan igual con cualquiera de los tres.

`relay/` no se importa desde acá: la forma se duplica a propósito."""
import hashlib
import json
import urllib.parse
from pathlib import Path

from cassette_fm.ajenas import version_segura


def _texto(valor) -> bool:
    return isinstance(valor, str) and bool(valor)


def url_icono(usuario: str, emisora: str, version: str) -> str:
    return (f"/api/icono/{urllib.parse.quote(usuario, safe='')}/{urllib.parse.quote(emisora, safe='')}"
            f"?v={urllib.parse.quote(version, safe='')}")


def _version_logo(ruta: Path) -> str | None:
    from cassette_fm.lan_server import version_logo       # acá, para no importarse en círculo (la LAN usa este módulo)
    return version_logo(ruta)


def _directorio(ajenas) -> list[dict]:
    crudo = ajenas.directorio() if ajenas is not None else None
    return [c for c in crudo or [] if isinstance(c, dict) and _texto(c.get("usuario")) and _texto(c.get("nombre"))]


def _escuchando(ajenas, propio: str | None) -> list[dict]:
    """La presencia sin la cuenta propia ni entradas mal formadas."""
    crudo = ajenas.presencia() if ajenas is not None else None
    resultado = []
    for e in crudo or []:
        if not isinstance(e, dict) or not _texto(e.get("usuario")) or e["usuario"] == propio:
            continue
        s = e.get("sintonia")
        if isinstance(s, dict) and _texto(s.get("usuario")) and _texto(s.get("emisora")):
            resultado.append(e)
    return resultado


def presencia(ajenas, propio: str | None) -> dict:
    """`{"escuchando": [...]}`: quién escucha qué, sin la cuenta propia."""
    return {"escuchando": _escuchando(ajenas, propio)}


def _tipo(valor) -> str:
    """"spotify" o "mp3" (lo que no se entiende, o un directorio viejo que no lo dice, cuenta como "mp3")."""
    return "spotify" if valor == "spotify" else "mp3"


def cadenas(radio, ajenas, propio: str | None) -> dict:
    """La cadena propia primero (todas las emisoras de la radio; `usuario` es el propio o "" sin cuenta) y después las
    del directorio. `oyentes`: de la presencia, sin la cuenta propia. `tipo` ("spotify" | "mp3") y `disponible`: una
    emisora de Spotify no está disponible si esta PC no puede tocar Spotify (`radio.estado()["spotify"]`)."""
    yo = propio or ""
    oyentes: dict[tuple[str, str], list[dict]] = {}
    for e in _escuchando(ajenas, propio):
        s = e["sintonia"]
        oyentes.setdefault((s["usuario"], s["emisora"]), []).append(
            {"usuario": e["usuario"], "nombre": e["nombre"] if isinstance(e.get("nombre"), str) else e["usuario"]})
    directorio = _directorio(ajenas)
    nombre = next((c["nombre"] for c in directorio if c["usuario"] == propio), yo)
    estado = radio.estado()
    iconos = estado.get("iconos") or {}
    puede_spotify = estado.get("spotify", True)
    emisoras = []
    for e in radio.estaciones():
        ruta = iconos.get(e.nombre)
        version = _version_logo(Path(ruta)) if ruta else None
        tipo = _tipo(e.fuente)
        emisoras.append({"nombre": e.nombre, "icono": url_icono(yo, e.nombre, version) if version else None,
                         "oyentes": oyentes.get((yo, e.nombre), []), "tipo": tipo,
                         "disponible": tipo != "spotify" or bool(puede_spotify)})
    resultado = [{"usuario": yo, "nombre": nombre, "emisoras": emisoras}]
    for c in directorio:
        if c["usuario"] == propio:
            continue
        emisoras = []
        for e in c.get("emisoras") or []:
            if not isinstance(e, dict) or not _texto(e.get("nombre")):
                continue
            version = e.get("icono")
            tipo = _tipo(e.get("tipo"))
            emisoras.append({"nombre": e["nombre"],
                             "icono": url_icono(c["usuario"], e["nombre"], version) if _texto(version) else None,
                             "oyentes": oyentes.get((c["usuario"], e["nombre"]), []), "tipo": tipo,
                             "disponible": tipo != "spotify" or bool(puede_spotify)})
        resultado.append({"usuario": c["usuario"], "nombre": c["nombre"], "emisoras": emisoras})
    return {"cadenas": resultado}


def etag(cuerpo: dict) -> str:
    """El mismo del sitio: los primeros 16 hex del SHA-256 del JSON, entre comillas."""
    return '"' + hashlib.sha256(json.dumps(cuerpo, ensure_ascii=False).encode()).hexdigest()[:16] + '"'


def coincide(si_no_coincide: str | None, etiqueta: str) -> bool:
    """Si alguna de las etiquetas de `If-None-Match` es `etiqueta` (el pedido ya tiene lo vigente)."""
    return etiqueta in [v.strip().removeprefix("W/") for v in (si_no_coincide or "").split(",")]


def partir_ruta_icono(ruta: str, prefijo: str = "/api/icono/") -> tuple[str, str] | None:
    """`(usuario, emisora)` de `/api/icono/<usuario>/<emisora>[?v=…]`. Se parte la ruta cruda antes de decodificar: la
    emisora puede traer `/` y `?` codificados."""
    crudo = ruta.split("?", 1)[0]
    if not crudo.startswith(prefijo):
        return None
    usuario, barra, nombre = crudo[len(prefijo):].partition("/")
    if not barra or not nombre:
        return None
    return urllib.parse.unquote(usuario), urllib.parse.unquote(nombre)


def icono(radio, ajenas, iconos_ajenos, propio: str | None, usuario: str, nombre: str) -> tuple[str, str, bytes] | None:
    """`(versión, tipo, bytes)` del logo de la emisora: el de una propia sale del archivo de la radio (elegida por
    nombre: el cliente nunca pone una ruta); el de una ajena, de `IconosAjenos`, con la versión que dice el directorio
    (no la que pide el cliente). None si no hay."""
    from cassette_fm.lan_server import TIPOS_IMAGEN
    if usuario == (propio or ""):
        ruta = (radio.estado().get("iconos") or {}).get(nombre)
        version = _version_logo(Path(ruta)) if ruta else None
        if version is None:
            return None
        archivo = Path(ruta)
    else:
        if iconos_ajenos is None:
            return None
        version = next((e.get("icono") for c in _directorio(ajenas) if c["usuario"] == usuario
                        for e in c.get("emisoras") or [] if isinstance(e, dict) and e.get("nombre") == nombre), None)
        if not _texto(version):
            return None
        archivo = iconos_ajenos.ruta(usuario, nombre, version)
        if archivo is None:
            return None
        version = version_segura(version)             # va al `ETag`: lo manda el sitio
    tipo = TIPOS_IMAGEN.get(archivo.suffix.lower())
    try:
        datos = archivo.read_bytes()
    except OSError:
        return None
    return (version, tipo, datos) if tipo else None
