"""Las cadenas publicadas: lo que cada PC le cuenta al sitio de sus emisoras (catálogo, agenda y logo).

La PC es la única fuente, pero el sitio no se fía de ella: `validar_cadena` y `validar_agenda` revisan todo lo que
llega (tipos, largos, números finitos, URIs de Spotify) y devuelven una copia con solo las claves conocidas, o None.

`Cadenas` guarda además todo en memoria (leer no consulta la base) y lo mantiene igual que el almacén: cada cambio va
primero a la base y recién si salió bien, a la memoria."""
import asyncio
import dataclasses
import logging
import math
import re
import time
from collections.abc import Callable

from .almacen import Almacen, EmisoraGuardada, tipo_del_catalogo

_log = logging.getLogger("cassette_relay.cadenas")

MAX_EMISORAS = 100
MAX_TEMAS = 10_000
MAX_PEDIDOS = 50
_MAX_NOMBRE = 100
_MAX_TEXTO = 300             # titulo, artista, cancion y album
_MAX_ISRC = 20
_MAX_DJ = 50                 # voz e idioma
_MAX_VERSION = 200
_MAX_ID = 40                 # el id de un pedido de la agenda
_MAX_DURACION = 86_400       # s: un tema de más de un día no existe
_URI = re.compile(r"spotify:track:[A-Za-z0-9]{22}")
_ID = re.compile(r"[0-9a-f]{32}")           # el id de un tema MP3: HMAC de la ruta, recortado
TIPOS = ("spotify", "mp3")


def _texto(valor: object, maximo: int, *, vacio: bool = True, nulo: bool = False) -> bool:
    if valor is None:
        return nulo
    return isinstance(valor, str) and len(valor) <= maximo and (vacio or bool(valor))


def _numero(valor: object) -> bool:
    """Un número de verdad: ni bool, ni nan, ni infinito."""
    if not isinstance(valor, (int, float)) or isinstance(valor, bool):
        return False
    try:
        return math.isfinite(valor)
    except OverflowError:                  # un entero tan grande que no entra en un float
        return False


def _tema(t: object, tipo: str = "spotify") -> dict | None:
    """Un tema de Spotify (con `uri`) o de una emisora de carpetas (con `id`, nunca con `uri`)."""
    if not isinstance(t, dict):
        return None
    clave, patron, otra = ("uri", _URI, "id") if tipo == "spotify" else ("id", _ID, "uri")
    ident, duracion = t.get(clave), t.get("duracion")
    if (not (isinstance(ident, str) and patron.fullmatch(ident)) or otra in t
            or not _numero(duracion) or not 0 < duracion <= _MAX_DURACION):
        return None
    # el artista también puede faltar: `CatalogoSpotify` lo deja en None si la pista no trae artistas
    if (not _texto(t.get("titulo"), _MAX_TEXTO) or not _texto(t.get("artista"), _MAX_TEXTO, nulo=True)
            or not _texto(t.get("cancion"), _MAX_TEXTO, nulo=True) or not _texto(t.get("album"), _MAX_TEXTO, nulo=True)
            or not _texto(t.get("isrc"), _MAX_ISRC, nulo=True)):
        return None
    return {clave: ident, "duracion": duracion, "titulo": t["titulo"], "artista": t.get("artista"),
            "cancion": t.get("cancion"), "album": t.get("album"), "isrc": t.get("isrc")}


_MAX_PERSONALIDAD = 300
_POSICIONES = ("inicio", "entre", "final", "mixto")
# las mismas reglas que el servicio DJ (`dj/pedido.py`, `IDIOMAS` y `_VOZ`): lo que no cumple falla en cada pedido
_IDIOMAS = ("es", "en", "en-us", "en-gb")
_VOZ = re.compile(r"[A-Za-z0-9_+.:-]+")
_MAX_ZONA = 64
_ZONA = re.compile(r"[A-Za-z0-9_+/-]+")        # un nombre IANA (America/Argentina/Buenos_Aires, Etc/GMT+3)
# el DJ publicado: campo -> (mínimo, máximo) de los números sueltos (los mismos que acota la PC en `dj_publicado.py`)
_DJ_NUMEROS = {
    "fraccion_entre_min": (0, 1), "fraccion_entre_max": (0, 1), "final_antes_min_segundos": (0, 30),
    "final_antes_max_segundos": (0, 30), "duracion_maxima_segundos": (1, 60), "retraso_voz_segundos": (0, 10),
    "margen_minutos": (1, 30),
}


def _en_rango(valor: object, minimo: float, maximo: float) -> bool:
    return _numero(valor) and minimo <= valor <= maximo


def _dj(dj: dict) -> dict | None:
    """`{"voz", "idioma", ...}` limpio, o None. `voz` e `idioma` son obligatorios; el resto de lo que decide el dueño
    (velocidad, personalidad, frecuencia, posición de la voz, duración máxima, márgenes, ubicación redondeada a 1
    decimal) se valida si viene y no se inventa si falta."""
    if (not _texto(dj.get("voz"), _MAX_DJ, vacio=False) or not _VOZ.fullmatch(dj["voz"])
            or dj.get("idioma") not in _IDIOMAS):
        return None
    limpio = {"voz": dj["voz"], "idioma": dj["idioma"]}
    if "velocidad" in dj:
        v = dj["velocidad"]
        if v is not None and not _en_rango(v, 0.5, 2):
            return None
        limpio["velocidad"] = v
    if "personalidad" in dj:
        if not _texto(dj["personalidad"], _MAX_PERSONALIDAD):
            return None
        limpio["personalidad"] = dj["personalidad"]
    if "frecuencia" in dj:
        f = dj["frecuencia"]
        if (not isinstance(f, dict) or f.get("modo") not in ("temas", "minutos") or not _numero(f.get("min"))
                or not _numero(f.get("max")) or not 0 < f["min"] <= f["max"] <= 120):
            return None
        limpio["frecuencia"] = {"modo": f["modo"], "min": f["min"], "max": f["max"]}
    if "posicion_voz" in dj:
        if dj["posicion_voz"] not in _POSICIONES:
            return None
        limpio["posicion_voz"] = dj["posicion_voz"]
    for campo, (minimo, maximo) in _DJ_NUMEROS.items():
        if campo in dj:
            if not _en_rango(dj[campo], minimo, maximo):
                return None
            limpio[campo] = dj[campo]
    if "recientes_cantidad" in dj:
        n = dj["recientes_cantidad"]
        if not isinstance(n, int) or isinstance(n, bool) or not 0 <= n <= 20:
            return None
        limpio["recientes_cantidad"] = n
    for minimo, maximo in (("fraccion_entre_min", "fraccion_entre_max"),
                           ("final_antes_min_segundos", "final_antes_max_segundos")):
        if minimo in limpio and maximo in limpio and limpio[minimo] > limpio[maximo]:
            return None
    if "zona" in dj:
        z = dj["zona"]
        if z is not None and not (isinstance(z, str) and len(z) <= _MAX_ZONA and _ZONA.fullmatch(z)):
            return None
        limpio["zona"] = z
    if "ubicacion" in dj:
        u = dj["ubicacion"]
        if u is not None:
            if (not isinstance(u, dict) or not _en_rango(u.get("lat"), -90, 90) or not _en_rango(u.get("lon"), -180, 180)
                    or round(u["lat"], 1) != u["lat"] or round(u["lon"], 1) != u["lon"]):
                return None
            u = {"lat": u["lat"], "lon": u["lon"]}
        limpio["ubicacion"] = u
    return limpio


def _emisora(e: object) -> dict | None:
    if not isinstance(e, dict) or not _texto(e.get("nombre"), _MAX_NOMBRE, vacio=False):
        return None
    tipo, dj, temas = e.get("tipo"), e.get("dj"), e.get("temas")
    if tipo not in TIPOS or not isinstance(dj, dict) or (dj := _dj(dj)) is None:
        return None
    if not isinstance(temas, list) or len(temas) > MAX_TEMAS:
        return None
    limpios = [_tema(t, tipo) for t in temas]
    if None in limpios or (tipo == "mp3" and len({t["id"] for t in limpios}) != len(limpios)):
        return None
    peticiones = e.get("peticiones", True)           # si falta, acepta (como la opción de la PC)
    if not isinstance(peticiones, bool):
        return None
    return {"nombre": e["nombre"],
            "catalogo": {"tipo": tipo, "dj": dj, "peticiones": peticiones,
                         "temas": limpios}}


def validar_cadena(mensaje: object) -> list[dict] | None:
    """Las emisoras como `{"nombre", "catalogo": {"tipo", "dj", "peticiones", "temas"}}` (lo que guarda el almacén), o
    None si algo no cumple. Cada emisora dice su `tipo` (`"spotify"` con temas por URI, `"mp3"` con temas por id de 32
    hex; sin tipo no vale: protocolo 3) y puede decir `peticiones` (bool: si acepta pedidos del público; si falta,
    `true`). Su `dj` lleva lo que decide el dueño para las voces compartidas (ver `_dj`). Una cadena sin emisoras es válida: es lo que queda cuando se borran todas."""
    if not isinstance(mensaje, dict) or not _texto(mensaje.get("version"), _MAX_VERSION, vacio=False):
        return None
    emisoras = mensaje.get("emisoras")
    if not isinstance(emisoras, list) or len(emisoras) > MAX_EMISORAS:
        return None
    limpias = [_emisora(e) for e in emisoras]
    if None in limpias or len({e["nombre"] for e in limpias}) != len(limpias):
        return None
    return limpias


def validar_agenda(mensaje: object) -> dict | None:
    """`{"emisora", "version", "corrimiento", "pedidos"}` limpio, o None. Cada pedido puede traer su `id` y quién lo pidió
    (`de`): los que pone el sitio al ser el árbitro de la agenda; una PC vieja los manda sin ellos."""
    if (not isinstance(mensaje, dict) or not _texto(mensaje.get("emisora"), _MAX_NOMBRE, vacio=False)
            or not _texto(mensaje.get("version"), _MAX_VERSION, vacio=False) or not _numero(mensaje.get("corrimiento"))):
        return None
    pedidos = mensaje.get("pedidos")
    if not isinstance(pedidos, list) or len(pedidos) > MAX_PEDIDOS:
        return None
    limpios = []
    for p in pedidos:
        tema = _tema(p.get("tema")) if isinstance(p, dict) else None
        if tema is None or not _numero(p.get("inicio")):
            return None
        if ("id" in p and not _texto(p["id"], _MAX_ID, vacio=False)) or ("de" in p and not _texto(p["de"], _MAX_NOMBRE, nulo=True)):
            return None
        limpios.append({"inicio": p["inicio"], "tema": tema, **{c: p[c] for c in ("id", "de") if c in p}})
    return {"emisora": mensaje["emisora"], "version": mensaje["version"], "corrimiento": mensaje["corrimiento"],
            "pedidos": limpios}


class Cadenas:
    """Las cadenas de todas las cuentas, en memoria y en el almacén.

    `cuenta_existe(cuenta_id)` dice si la cuenta sigue viva (se la pasa quien arma el sitio, con `Cuentas.cuenta`):
    después de cada `await` al almacén se vuelve a mirar, para que una cuenta que se borró mientras se publicaba no
    reaparezca en la memoria. Quien borra una cuenta tiene que llamar a `olvidar` después de `Cuentas.borrar`.

    Las escrituras de una misma cuenta van de a una (un lock por cuenta), así la memoria queda en el mismo orden
    que la base. Lo que devuelven `emisoras_de` y `icono` es lo guardado en memoria: no se modifica."""

    def __init__(self, almacen: Almacen, cuenta_existe: Callable[[int], bool] | None = None,
                 reloj: Callable[[], float] = time.time):
        self._almacen = almacen
        self._reloj = reloj                      # la hora (epoch) del sitio: con la que se aplican las operaciones
        self._existe = cuenta_existe or (lambda cuenta_id: True)
        self._versiones: dict[int, str] = {}
        self._emisoras: dict[int, dict[str, EmisoraGuardada]] = {}      # cuenta -> nombre -> emisora, en orden
        self._locks: dict[int, asyncio.Lock] = {}
        self._ids_mp3: dict[int, tuple[dict, frozenset[str]]] = {}      # cuenta -> (las emisoras de las que sale, ids)
        self._oyentes: list[Callable[[int, str, str | None], None]] = []
        self._oyentes_de_quitadas: list[Callable[[int, list[str], str | None], None]] = []

    async def cargar(self) -> None:
        """Trae todo de la base (al arrancar el sitio)."""
        versiones: dict[int, str] = {}
        for cuenta in await self._almacen.cuentas():
            version = await self._almacen.version_cadena(cuenta.id)
            if version is not None:
                versiones[cuenta.id] = version
        emisoras: dict[int, dict[str, EmisoraGuardada]] = {}
        for e in await self._almacen.emisoras():
            emisoras.setdefault(e.cuenta_id, {})[e.nombre] = e
        self._versiones, self._emisoras = versiones, emisoras

    def olvidar(self, cuenta_id: int, usuario: str | None = None) -> None:
        """Saca a la cuenta de la memoria (se borró). `usuario` es el de la cuenta, para decirle a quien escuchaba una
        de sus emisoras que ya no está (la cuenta ya no se puede consultar)."""
        self._versiones.pop(cuenta_id, None)
        nombres = list(self._emisoras.pop(cuenta_id, {}))
        self._locks.pop(cuenta_id, None)
        self._ids_mp3.pop(cuenta_id, None)
        self._avisar(cuenta_id, "olvidada", None)
        if nombres:
            self._avisar_quitadas(cuenta_id, nombres, usuario)

    def escuchar_quitadas(self, funcion: Callable[[int, list[str], str | None], None]) -> None:
        """`funcion(cuenta_id, nombres, usuario)` se llama cuando emisoras de una cadena guardada dejan de estar: al
        publicar una cadena sin algunas de las que había (guardadas en memoria o cargadas de la base al arrancar) y al
        olvidar una cuenta (con su `usuario` si se lo pasaron, si no None)."""
        self._oyentes_de_quitadas.append(funcion)

    def _avisar_quitadas(self, cuenta_id: int, nombres: list[str], usuario: str | None) -> None:
        for funcion in self._oyentes_de_quitadas:
            try:
                funcion(cuenta_id, list(nombres), usuario)
            except Exception:
                _log.exception("falló un aviso de emisoras quitadas")

    def escuchar_cambios(self, funcion: Callable[[int, str, str | None], None]) -> None:
        """`funcion(cuenta_id, qué, emisora)` se llama después de cada escritura que se guardó: `"agenda"` y `"icono"`
        con el nombre de la emisora, `"cadena"` (se reemplazó la cadena) y `"olvidada"` (se borró la cuenta) sin
        nombre. Corre en el mismo hilo de quien escribe: tiene que ser rápida y no esperar nada."""
        self._oyentes.append(funcion)

    def _avisar(self, cuenta_id: int, que: str, nombre: str | None) -> None:
        for funcion in self._oyentes:
            try:
                funcion(cuenta_id, que, nombre)
            except Exception:
                _log.exception("falló un aviso de cambio en las cadenas")

    # --- lectura (solo memoria) ---

    def versiones(self, cuenta_id: int) -> dict:
        """`{"cadena": versión o None, "agendas": {emisora: versión}}`: lo que va en la `bienvenida`."""
        return {"cadena": self._versiones.get(cuenta_id),
                "agendas": {e.nombre: e.agenda_version for e in self.emisoras_de(cuenta_id)
                            if e.agenda_version is not None}}

    def emisoras_de(self, cuenta_id: int) -> list[EmisoraGuardada]:
        return list(self._emisoras.get(cuenta_id, {}).values())

    def nombres_de(self, cuenta_id: int) -> list[str]:
        return list(self._emisoras.get(cuenta_id, {}))

    def tipo_de(self, cuenta_id: int, nombre: str) -> str | None:
        """`"spotify"` o `"mp3"`; None si la emisora no está. Un catálogo guardado antes de los tipos es de Spotify."""
        catalogo = self.catalogo_de(cuenta_id, nombre)
        return None if catalogo is None else tipo_del_catalogo(catalogo)

    def ids_de(self, cuenta_id: int, nombre: str) -> frozenset[str]:
        """Los ids de los temas de una emisora MP3 guardada; vacío si no está o no es MP3."""
        catalogo = self.catalogo_de(cuenta_id, nombre)
        if catalogo is None or catalogo.get("tipo") != "mp3":
            return frozenset()
        return frozenset(t["id"] for t in catalogo["temas"])

    def ids_mp3_de(self, cuenta_id: int) -> frozenset[str]:
        """Los ids de los temas de todas las emisoras MP3 guardadas de la cuenta (lo que su PC puede subir). Se arma una
        vez por cadena guardada: publicar una cadena nueva reemplaza el dict de emisoras y con él la memoria."""
        por_nombre = self._emisoras.get(cuenta_id)
        if not por_nombre:
            return frozenset()
        guardado = self._ids_mp3.get(cuenta_id)
        if guardado is None or guardado[0] is not por_nombre:
            ids = frozenset(t["id"] for e in por_nombre.values() if tipo_del_catalogo(e.catalogo) == "mp3"
                            for t in e.catalogo["temas"])
            guardado = self._ids_mp3[cuenta_id] = (por_nombre, ids)
        return guardado[1]

    def catalogo_de(self, cuenta_id: int, nombre: str) -> dict | None:
        """`{"tipo", "dj", "peticiones", "temas"}` de la emisora guardada (no se modifica); None si no está. Un catálogo
        guardado antes de las peticiones no trae la clave: acepta."""
        emisora = self._emisoras.get(cuenta_id, {}).get(nombre)
        return emisora.catalogo if emisora is not None else None

    def agenda_de(self, cuenta_id: int, nombre: str) -> dict | None:
        """`{"version", "corrimiento", "pedidos"}` de la última agenda guardada; None si la emisora no tiene."""
        emisora = self._emisoras.get(cuenta_id, {}).get(nombre)
        if emisora is None or emisora.agenda is None:
            return None
        return {"version": emisora.agenda_version, **emisora.agenda}

    def icono(self, cuenta_id: int, nombre: str) -> tuple[str, str, bytes] | None:
        emisora = self._emisoras.get(cuenta_id, {}).get(nombre)
        return emisora.icono if emisora is not None else None

    def icono_version(self, cuenta_id: int, nombre: str) -> str | None:
        icono = self.icono(cuenta_id, nombre)
        return icono[0] if icono is not None else None

    # --- escritura ---

    def _lock(self, cuenta_id: int) -> asyncio.Lock:
        return self._locks.setdefault(cuenta_id, asyncio.Lock())

    async def publicar(self, cuenta_id: int, mensaje: object) -> bool:
        """Reemplaza la cadena de la cuenta. False si el mensaje no vale o la cuenta ya no existe (no se toca nada)."""
        emisoras = validar_cadena(mensaje)
        if emisoras is None or not self._existe(cuenta_id):
            return False
        version = mensaje["version"]
        async with self._lock(cuenta_id):
            if not await self._escribir(cuenta_id, self._almacen.reemplazar_cadena(cuenta_id, version, emisoras)):
                return False
            previas = self._emisoras.get(cuenta_id, {})
            nuevas = {}
            for e in emisoras:
                vieja = previas.get(e["nombre"])
                if vieja is not None and tipo_del_catalogo(vieja.catalogo) != tipo_del_catalogo(e["catalogo"]):
                    vieja = dataclasses.replace(vieja, agenda=None, agenda_version=None)   # otro tipo: otra agenda
                nuevas[e["nombre"]] = EmisoraGuardada(
                    cuenta_id, e["nombre"], version, e["catalogo"],
                    vieja.agenda if vieja else None, vieja.agenda_version if vieja else None,
                    vieja.icono if vieja else None)
            self._emisoras[cuenta_id] = nuevas
            self._versiones[cuenta_id] = version
            self._avisar(cuenta_id, "cadena", None)
            quitadas = [n for n in previas if n not in nuevas]
            if quitadas:
                self._avisar_quitadas(cuenta_id, quitadas, None)
        return True

    async def agenda(self, cuenta_id: int, mensaje: object) -> bool:
        """Guarda la agenda entera de una emisora de la cadena, **solo si el sitio todavía no tiene una**: es la migración
        de una PC con agendas locales y la de una emisora nueva. Desde ahí el sitio es el árbitro y la agenda cambia con
        `operar`: una agenda entera de más se ignora con un aviso al log. Los pedidos que trae pierden el `de` (la PC no
        dice quién pidió: queda None) y reciben ids nuevos, no los suyos, y la versión se recalcula con lo que se guarda (no se
        toma la de la PC: su contenido ya es otro). False si no vale, si la emisora no está o si no se guardó por eso."""
        # esos módulos importan este: se traen al usarlos
        from .agenda_compartida import _id_nuevo
        from .presencia import version
        limpia = validar_agenda(mensaje)
        if limpia is None:
            return False
        nombre = limpia["emisora"]
        pedidos = [{"id": _id_nuevo(), "inicio": p["inicio"], "tema": p["tema"], "de": None} for p in limpia["pedidos"]]
        agenda = {"corrimiento": limpia["corrimiento"], "pedidos": pedidos}
        agenda_version = version(agenda)
        async with self._lock(cuenta_id):
            if not self._existe(cuenta_id) or nombre not in self._emisoras.get(cuenta_id, {}):
                return False
            if limpia["pedidos"] and self.tipo_de(cuenta_id, nombre) == "mp3":      # las de carpetas no tienen pedidos
                return False
            if self._emisoras[cuenta_id][nombre].agenda is not None:
                _log.warning("cuenta %d: la agenda de %r ya la tiene el sitio; la entera de la PC se ignora (se cambia "
                             "con operaciones)", cuenta_id, nombre)
                return False
            if not await self._escribir(
                    cuenta_id, self._almacen.guardar_agenda(cuenta_id, nombre, agenda, agenda_version)):
                return False
            self._reemplazar(cuenta_id, nombre, agenda=agenda, agenda_version=agenda_version)
            self._avisar(cuenta_id, "agenda", nombre)
        return True

    async def operar(self, cuenta_dueno: int, nombre: str, op: dict, de: str, es_dueno: bool) -> dict | str:
        """Aplica una operación (la limpia de `validar_operacion`) de parte de `de` sobre la agenda de la emisora
        `nombre` de la cuenta `cuenta_dueno`, con la hora del sitio. Con el lock de la cuenta guarda la agenda nueva
        (con la versión de su contenido) y avisa `"agenda"`. Devuelve la agenda guardada (`{"version", "corrimiento",
        "pedidos"}`, y con `pedido_encolado` también `"pedido"`, el id del pedido nuevo) o el motivo del rechazo
        (ver `agenda_compartida.aplicar`). Además de esos, `"no_existe"` (la emisora no está), `"sin_agenda"` (el sitio
        todavía no tiene la de la emisora: la PC dueña la publica entera al conectar, y hasta entonces no se opera) y
        `"cerrada"` (la emisora no acepta pedidos y quien pide no es el dueño; se mira acá, con el catálogo actual). El
        `saltar` de quien no es el dueño solo vale para cortar un pedido suyo que suena (lo decide
        `agenda_compartida.aplicar`); en cualquier otro caso un oyente salta solo su copia."""
        # los módulos de acá abajo importan este: se traen al usarlos
        from .agenda_compartida import aplicar
        from .presencia import version
        async with self._lock(cuenta_dueno):
            catalogo = self.catalogo_de(cuenta_dueno, nombre)
            if not self._existe(cuenta_dueno) or catalogo is None:
                return "no_existe"
            if op.get("op") == "pedido_encolado" and not es_dueno and catalogo.get("peticiones", True) is False:
                return "cerrada"
            actual = self.agenda_de(cuenta_dueno, nombre)
            if actual is None:
                return "sin_agenda"
            nueva = aplicar(actual, op, de, self._reloj(), catalogo, es_dueno)
            if isinstance(nueva, str):
                return nueva
            pedido = nueva.pop("pedido", None)
            agenda_version = version(nueva)
            if not await self._escribir(
                    cuenta_dueno, self._almacen.guardar_agenda(cuenta_dueno, nombre, nueva, agenda_version)):
                return "no_existe"
            self._reemplazar(cuenta_dueno, nombre, agenda=nueva, agenda_version=agenda_version)
            self._avisar(cuenta_dueno, "agenda", nombre)
            return {"version": agenda_version, **nueva, **({"pedido": pedido} if pedido else {})}

    async def poner_icono(self, cuenta_id: int, nombre: str, version: str, tipo: str, datos: bytes) -> bool:
        """Guarda el logo de una emisora de la cadena. False si la emisora no está (o la cuenta ya no existe)."""
        async with self._lock(cuenta_id):
            if not self._existe(cuenta_id) or nombre not in self._emisoras.get(cuenta_id, {}):
                return False
            if not await self._escribir(cuenta_id, self._almacen.guardar_icono(cuenta_id, nombre, version, tipo, datos)):
                return False
            self._reemplazar(cuenta_id, nombre, icono=(version, tipo, datos))
            self._avisar(cuenta_id, "icono", nombre)
        return True

    async def _escribir(self, cuenta_id: int, escritura) -> bool:
        """Espera la escritura en el almacén. False si, mientras tanto, la cuenta dejó de existir (no hay que tocar la
        memoria); si falló por otra cosa, el error sigue su camino."""
        try:
            await escritura
        except Exception:
            if not self._existe(cuenta_id):          # la base la rechazó porque ya no está
                return False
            raise
        return self._existe(cuenta_id)

    def _reemplazar(self, cuenta_id: int, nombre: str, **campos) -> None:
        por_nombre = self._emisoras.get(cuenta_id, {})
        if nombre in por_nombre:
            por_nombre[nombre] = dataclasses.replace(por_nombre[nombre], **campos)
