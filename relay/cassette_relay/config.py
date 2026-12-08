"""Configuración del sitio central: todo por variables de entorno (Render las carga como secretos)."""
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

CALIDADES = (32, 64, 96, 160)      # kbps que sube la PC (protocolo del puente, versión 6)
PROTOCOLO = 6

_MIN_CLAVE = 8
_GB = 1_000_000_000


class ErrorConfig(Exception):
    """Falta una variable o tiene un valor inválido. El mensaje nunca incluye el valor."""


@dataclass(frozen=True)
class ConfigS3:
    """El almacenamiento S3 de las piezas. La clave y el secreto no salen de acá ni se muestran."""
    endpoint: str
    region: str
    bucket: str
    clave_id: str = field(repr=False)
    secreto: str = field(repr=False)


@dataclass(frozen=True)
class Ajustes:
    codigo_grupo: str             # lo que escribe quien se une al grupo para registrarse
    clave_admin: str              # la clave de la administración del sitio
    base_datos: str | None = None  # DATABASE_URL de Postgres; sin ella, el sitio no guarda nada
    puerto: int = 8080
    limite_trafico: int = 5_000_000_000  # bytes por mes que da el hosting
    corte_trafico: float = 0.95   # fracción del límite a partir de la cual se corta el audio
    aviso_trafico: float = 0.80   # fracción del límite a partir de la cual se avisa
    vence_link: float = 600.0     # s de validez de un link de un solo uso
    gracia: float = 10.0          # s que una calidad sigue pedida después de irse su último oyente
    cola_segundos: float = 15.0   # audio que se le guarda a cada oyente antes de saltar al vivo
    trabado: float = 30.0         # s que puede tardar una escritura a un oyente antes de cortarlo
    sin_audio: float = 20.0       # s sin audio para un oyente antes de cortarlo
    espera_orden: float = 10.0    # s que se espera el resultado de una orden
    espera_webrtc: float = 15.0   # s que se espera la respuesta de la PC a una oferta WebRTC (negocia candidatos)
    vence_logo: float = 60.0      # s hasta volver a pedir un logo que no llegó
    ping: float = 20.0            # ping de los WebSockets de la PC
    entre_cadenas: float = 10.0   # s mínimos entre dos cadenas de una misma PC: más seguido se le corta el control
    entre_difusiones: float = 1.0  # s mínimos entre dos repartos del directorio (y dos de la presencia) a las PCs
    max_pedidos_emisora: int = 30  # `pedir_emisora` por minuto y por PC; los de más se contestan con un error
    max_operaciones_minuto: int = 30  # operaciones sobre la agenda (`operacion`) por minuto y por PC; las de más, `muchas`
    max_bytes_emisora_hora: int = 30_000_000  # bytes de respuestas a `pedir_emisora` por hora y por PC
    cf_turn_key_id: str | None = None      # CF_TURN_KEY_ID: la clave de Cloudflare TURN; sin las dos, el audio directo usa solo STUN
    cf_turn_key_secret: str | None = field(default=None, repr=False)   # CF_TURN_KEY_SECRET: no sale del sitio ni se loguea
    cf_turn_tope_gb: int = 200             # CF_TURN_TOPE_GB: GB de TURN por mes a partir de los cuales el sitio da solo STUN
    s3: ConfigS3 | None = None    # el almacenamiento de las piezas; sin él, el sitio no ofrece piezas
    piezas_max_bytes: int = 9_000_000_000  # tope de lo que guarda el sitio en el bucket (PIEZAS_MAX_GB)
    piezas_links_hora: int = 240  # links de bajada por hora y por cuenta
    # Topes del plan gratuito, por mes y por día UTC. 0 (o None) = sin tope: nunca cortan. Con B2 los mensuales van en 0
    # (la cuenta gratis solo tiene topes diarios, que el proveedor hace cumplir); el sitio corta antes, al `piezas_corte`.
    piezas_limite_a: int = 0              # operaciones clase A por mes
    piezas_limite_b: int = 0              # operaciones clase B por mes
    piezas_limite_salida: int | None = None  # bytes de salida por mes (None o 0: sin límite)
    piezas_limite_b_dia: int = 2500       # operaciones clase B (`GetObject`, `HeadObject`) por día UTC
    piezas_limite_c_dia: int = 2500       # operaciones clase C (`ListObjectsV2`) por día UTC
    piezas_limite_salida_dia: int | None = 1_000_000_000  # bytes de bajada por día UTC (None o 0: sin límite)
    piezas_corte: float = 0.80    # fracción de cualquier rubro del plan a la que se deja de firmar
    piezas_guardar_cada: float = 600.0  # s entre dos guardados del índice en la base (si cambió)
    piezas_reintento: float = 300.0  # s entre dos intentos de cargar el índice de la base y reconciliarlo con el bucket


def _clave(env: Mapping[str, str], nombre: str, que_es: str) -> str:
    valor = env.get(nombre) or ""
    if not valor.strip():
        raise ErrorConfig(f"falta {nombre} ({que_es})")
    if len(valor) < _MIN_CLAVE:
        raise ErrorConfig(f"{nombre} tiene que tener al menos {_MIN_CLAVE} caracteres")
    return valor


def _numero(env: Mapping[str, str], nombre: str, por_defecto: str) -> float:
    try:
        return float((env.get(nombre) or por_defecto).strip())
    except ValueError:
        raise ErrorConfig(f"{nombre} tiene que ser un número") from None


def _fraccion(env: Mapping[str, str], nombre: str, por_defecto: str) -> float:
    valor = _numero(env, nombre, por_defecto)
    if not 0 < valor <= 1:
        raise ErrorConfig(f"{nombre} tiene que ser una fracción mayor que 0 y hasta 1 (0.95 es el 95 %)")
    return valor


_VARIABLES_S3 = ("S3_ENDPOINT", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY", "S3_BUCKET")


_HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?")


def _endpoint(crudo: str) -> str:
    """`https://host[:puerto]` en minúsculas y sin el `:443` (aiohttp no lo manda en el `Host`, y lo firmado tiene que
    ser lo mismo que llega). Sin `https://`, con camino, query, usuario o un puerto que no vale: `ErrorConfig` sin el
    valor."""
    malo = ErrorConfig("S3_ENDPOINT tiene que ser https://host (sin camino, ni usuario, ni query)")
    try:
        partes = urlsplit(crudo.strip())
        host, puerto = partes.hostname, partes.port
    except ValueError:
        raise malo from None
    if (partes.scheme != "https" or not host or partes.path not in ("", "/") or partes.query or partes.fragment
            or partes.username is not None or partes.password is not None or any(c.isspace() for c in host)
            or (puerto is not None and puerto == 0)):
        raise malo
    if ":" in host:
        host = f"[{host}]"
    elif not _HOST.fullmatch(host):                 # `\`, `%`, `,`, `;`... no son parte de un host: lo firmado no coincidiría
        raise malo
    return f"https://{host}" + (f":{puerto}" if puerto not in (None, 443) else "")


def _s3(env: Mapping[str, str]) -> ConfigS3 | None:
    valores = {n: (env.get(n) or "").strip() for n in _VARIABLES_S3}
    if not any(valores.values()):
        return None
    faltan = [n for n, v in valores.items() if not v]
    if faltan:
        raise ErrorConfig("el almacenamiento S3 pide las 4 variables juntas; falta " + ", ".join(faltan))
    return ConfigS3(endpoint=_endpoint(valores["S3_ENDPOINT"]), region=(env.get("S3_REGION") or "").strip() or "auto",
                    bucket=valores["S3_BUCKET"], clave_id=valores["S3_ACCESS_KEY_ID"],
                    secreto=valores["S3_SECRET_ACCESS_KEY"])


_CLAVE_TURN = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _turn(env: Mapping[str, str]) -> tuple[str | None, str | None]:
    """`(CF_TURN_KEY_ID, CF_TURN_KEY_SECRET)`: las dos o ninguna (sin ellas el audio directo usa solo STUN)."""
    clave = (env.get("CF_TURN_KEY_ID") or "").strip()
    secreto = (env.get("CF_TURN_KEY_SECRET") or "").strip()
    if not clave and not secreto:
        return None, None
    if not clave or not secreto:
        raise ErrorConfig("Cloudflare TURN pide CF_TURN_KEY_ID y CF_TURN_KEY_SECRET juntas")
    if not _CLAVE_TURN.fullmatch(clave):
        raise ErrorConfig("CF_TURN_KEY_ID tiene que ser el id de la clave de Cloudflare TURN (letras, números y guiones)")
    return clave, secreto


def _entero(env: Mapping[str, str], nombre: str, por_defecto: str) -> int:
    crudo = (env.get(nombre) or por_defecto).strip()
    try:
        valor = int(crudo)
    except ValueError:
        raise ErrorConfig(f"{nombre} tiene que ser un número entero mayor que 0") from None
    if valor <= 0:
        raise ErrorConfig(f"{nombre} tiene que ser un número entero mayor que 0")
    return valor


def _tope_turn(env: Mapping[str, str]) -> int:
    """`CF_TURN_TOPE_GB`: un entero de 1 a 1000 (el vigilante de Cloudflare corta antes de la franja gratis de 1000)."""
    crudo = (env.get("CF_TURN_TOPE_GB") or "200").strip()
    try:
        valor = int(crudo)
    except ValueError:
        raise ErrorConfig("CF_TURN_TOPE_GB tiene que ser un número entero de GB entre 1 y 1000") from None
    if not 1 <= valor <= 1000:
        raise ErrorConfig("CF_TURN_TOPE_GB tiene que ser un número entero de GB entre 1 y 1000")
    return valor


def _entero_o_cero(env: Mapping[str, str], nombre: str, por_defecto: str) -> int:
    """Un entero de 0 en adelante; 0 es "sin límite"."""
    crudo = (env.get(nombre) or por_defecto).strip()
    try:
        valor = int(crudo)
    except ValueError:
        raise ErrorConfig(f"{nombre} tiene que ser un número entero (0 es sin límite)") from None
    if valor < 0:
        raise ErrorConfig(f"{nombre} tiene que ser un número entero (0 es sin límite)")
    return valor


def _bytes_o_none(env: Mapping[str, str], nombre: str, por_defecto: str) -> int | None:
    """Un límite en GB (con decimales) pasado a bytes; 0 es "sin límite" (None)."""
    gb = _numero(env, nombre, por_defecto)
    if not 0 <= gb < 1e6:
        raise ErrorConfig(f"{nombre} tiene que ser un número de GB (0 es sin límite)")
    return round(gb * _GB) or None


def desde_entorno(env: Mapping[str, str]) -> Ajustes:
    codigo = _clave(env, "CODIGO_GRUPO", "el código que da acceso al grupo para registrarse")
    admin = _clave(env, "ADMIN_PASSWORD", "la clave de la administración del sitio")
    crudo = (env.get("PORT") or "8080").strip()
    try:
        puerto = int(crudo)
    except ValueError:
        raise ErrorConfig("PORT tiene que ser un número de puerto") from None
    if not 0 < puerto < 65536:
        raise ErrorConfig("PORT tiene que estar entre 1 y 65535")
    gb = _numero(env, "LIMITE_TRAFICO_GB", "5")
    if not 0 < gb < 1e6:
        raise ErrorConfig("LIMITE_TRAFICO_GB tiene que ser mayor que 0 (y razonable)")
    corte = _fraccion(env, "CORTE_TRAFICO", "0.95")
    aviso = _fraccion(env, "AVISO_TRAFICO", "0.80")
    if aviso >= corte:
        raise ErrorConfig("AVISO_TRAFICO tiene que ser menor que CORTE_TRAFICO")
    max_gb = _numero(env, "PIEZAS_MAX_GB", "9")
    if not 0 < max_gb < 1e6:
        raise ErrorConfig("PIEZAS_MAX_GB tiene que ser mayor que 0 (y razonable)")
    base = (env.get("DATABASE_URL") or "").strip() or None
    cf_clave, cf_secreto = _turn(env)
    return Ajustes(codigo_grupo=codigo, clave_admin=admin, base_datos=base, puerto=puerto,
                   cf_turn_key_id=cf_clave, cf_turn_key_secret=cf_secreto, cf_turn_tope_gb=_tope_turn(env),
                   limite_trafico=round(gb * _GB), corte_trafico=corte, aviso_trafico=aviso,
                   s3=_s3(env), piezas_max_bytes=round(max_gb * _GB),
                   piezas_links_hora=_entero(env, "PIEZAS_LINKS_HORA", "240"), piezas_limite_a=_entero_o_cero(env, "PIEZAS_LIMITE_A", "0"),
                   piezas_limite_b=_entero_o_cero(env, "PIEZAS_LIMITE_B", "0"),
                   piezas_limite_salida=_bytes_o_none(env, "PIEZAS_LIMITE_SALIDA_GB", "0"),
                   piezas_limite_b_dia=_entero_o_cero(env, "PIEZAS_LIMITE_B_DIA", "2500"),
                   piezas_limite_c_dia=_entero_o_cero(env, "PIEZAS_LIMITE_C_DIA", "2500"),
                   piezas_limite_salida_dia=_bytes_o_none(env, "PIEZAS_LIMITE_SALIDA_DIA_GB", "1"))
