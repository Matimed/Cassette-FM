"""El almacenamiento S3 de las piezas (R2, Backblaze B2, Filebase…): firma SigV4 propia, sin boto3.

Firmar un link es una cuenta local (no sale nada a la red). `HEAD`, `DELETE` y `ListObjectsV2` van con el encabezado
`Authorization`, con el mismo derivado de clave. Estilo path: `<endpoint>/<bucket>/<clave>`. Ninguna credencial aparece
en un mensaje de error ni en el log."""
import calendar
import hashlib
import hmac
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from urllib.parse import parse_qsl, quote, unquote, urlsplit

import aiohttp
from yarl import URL

_ALGORITMO = "AWS4-HMAC-SHA256"
_SIN_CUERPO = hashlib.sha256(b"").hexdigest()
TIPO_PIEZA = "audio/ogg"


_FECHA = re.compile(r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(\.\d+)?(Z|[+-]00:?00)")


def _epoch(texto: str) -> float:
    """El `LastModified` de un listado (ISO 8601 en UTC) en segundos desde la época."""
    m = _FECHA.fullmatch(texto.strip())
    if m is None:
        raise ErrorS3("LIST contestó una fecha de modificación que no se entiende")
    try:
        return calendar.timegm(tuple(int(g) for g in m.groups()[:6])) + float(m.group(7) or 0)
    except (ValueError, OverflowError):
        raise ErrorS3("LIST contestó una fecha de modificación que no se entiende") from None


class ErrorS3(Exception):
    """El almacenamiento contestó con un error (el mensaje solo trae el método y el código)."""


def _hmac(clave: bytes, texto: str) -> bytes:
    return hmac.new(clave, texto.encode(), hashlib.sha256).digest()


def _firmante(secreto: str, fecha: str, region: str) -> bytes:
    k = _hmac(("AWS4" + secreto).encode(), fecha)
    return _hmac(_hmac(_hmac(k, region), "s3"), "aws4_request")


def _codificar(texto: str) -> str:
    return quote(texto, safe="-_.~")


def _camino(url_camino: str) -> str:
    """El camino canónico de S3: cada tramo codificado una sola vez (S3 no codifica dos veces)."""
    return quote(unquote(url_camino) or "/", safe="/")


def _query_canonica(pares: list[tuple[str, str]]) -> str:
    return "&".join(f"{k}={v}" for k, v in sorted((_codificar(k), _codificar(v)) for k, v in pares))


def _fechas(ahora: float) -> tuple[str, str]:
    t = time.gmtime(ahora)
    return time.strftime("%Y%m%dT%H%M%SZ", t), time.strftime("%Y%m%d", t)


def _firmar(metodo: str, camino: str, query: str, encabezados: dict[str, str], hash_cuerpo: str, region: str,
            secreto: str, momento: str, fecha: str) -> tuple[str, str]:
    """`(firma, encabezados firmados)` de un pedido canónico."""
    nombres = sorted(encabezados)
    canonicos = "".join(f"{n}:{encabezados[n].strip()}\n" for n in nombres)
    firmados = ";".join(nombres)
    pedido = "\n".join([metodo, camino, query, canonicos, firmados, hash_cuerpo])
    alcance = f"{fecha}/{region}/s3/aws4_request"
    a_firmar = "\n".join([_ALGORITMO, momento, alcance, hashlib.sha256(pedido.encode()).hexdigest()])
    return hmac.new(_firmante(secreto, fecha, region), a_firmar.encode(), hashlib.sha256).hexdigest(), firmados


def presignar(metodo: str, url: str, region: str, clave_id: str, secreto: str, ahora: float, vence: int,
              encabezados: dict[str, str] | None = None) -> str:
    """Un link firmado (SigV4 por query, servicio `s3`, `UNSIGNED-PAYLOAD`). Los `encabezados` quedan firmados: quien
    use el link tiene que mandarlos con esos mismos valores."""
    partes = urlsplit(url)
    momento, fecha = _fechas(ahora)
    firmar = {"host": partes.netloc, **{k.lower(): v for k, v in (encabezados or {}).items()}}
    pares = parse_qsl(partes.query, keep_blank_values=True)
    pares += [("X-Amz-Algorithm", _ALGORITMO),
              ("X-Amz-Credential", f"{clave_id}/{fecha}/{region}/s3/aws4_request"),
              ("X-Amz-Date", momento), ("X-Amz-Expires", str(vence)),
              ("X-Amz-SignedHeaders", ";".join(sorted(firmar)))]
    query = _query_canonica(pares)
    camino = _camino(partes.path)
    firma, _ = _firmar(metodo, camino, query, firmar, "UNSIGNED-PAYLOAD", region, secreto, momento, fecha)
    return f"{partes.scheme}://{partes.netloc}{camino}?{query}&X-Amz-Signature={firma}"


class S3:
    """Un bucket S3 en un endpoint. `sesion` es la `aiohttp.ClientSession` del sitio (se puede poner después, ya con el loop andando); `reloj` es
    el de la hora."""

    def __init__(self, endpoint: str, region: str, bucket: str, clave_id: str, secreto: str,
                 sesion: aiohttp.ClientSession | None, reloj: Callable[[], float] = time.time):
        self._endpoint = endpoint.rstrip("/")
        self._region = region
        self._bucket = bucket
        self._clave_id = clave_id
        self._secreto = secreto
        self.sesion = sesion
        self._reloj = reloj

    def _url(self, clave: str = "") -> str:
        return f"{self._endpoint}/{quote(self._bucket, safe='')}" + (f"/{quote(clave, safe='/')}" if clave else "")

    def url_subida(self, clave: str, tamano: int | None, vence: int = 300) -> tuple[str, dict[str, str]]:
        """El link para que la PC suba la pieza con un PUT y los encabezados que tiene que mandar (el tamaño y el tipo
        quedan firmados: con otro tamaño el almacenamiento lo rechaza). Con `tamano=None` solo se firma el tipo: es
        para lo que se reserva antes de saber cuánto pesa (las voces), y quien lo pide verifica el tamaño después."""
        encabezados = {"Content-Type": TIPO_PIEZA}
        if tamano is not None:
            encabezados = {"Content-Length": str(tamano), **encabezados}
        url = presignar("PUT", self._url(clave), self._region, self._clave_id, self._secreto, self._reloj(), vence,
                        encabezados)
        return url, encabezados

    def url_bajada(self, clave: str, vence: int = 120) -> str:
        return presignar("GET", self._url(clave), self._region, self._clave_id, self._secreto, self._reloj(), vence)

    async def _pedir(self, metodo: str, clave: str = "", query: list[tuple[str, str]] | None = None
                     ) -> aiohttp.ClientResponse:
        url = self._url(clave)
        partes = urlsplit(url)
        momento, fecha = _fechas(self._reloj())
        firmar = {"host": partes.netloc, "x-amz-content-sha256": _SIN_CUERPO, "x-amz-date": momento}
        canonica = _query_canonica(query or [])
        firma, firmados = _firmar(metodo, _camino(partes.path), canonica, firmar, _SIN_CUERPO, self._region,
                                  self._secreto, momento, fecha)
        autorizacion = (f"{_ALGORITMO} Credential={self._clave_id}/{fecha}/{self._region}/s3/aws4_request, "
                        f"SignedHeaders={firmados}, Signature={firma}")
        destino = URL(url + (f"?{canonica}" if canonica else ""), encoded=True)
        return await self.sesion.request(
            metodo, destino, headers={"x-amz-content-sha256": _SIN_CUERPO, "x-amz-date": momento,
                                      "Authorization": autorizacion})

    async def head(self, clave: str) -> int | None:
        """El tamaño del objeto, o None si no existe."""
        async with await self._pedir("HEAD", clave) as r:
            if r.status == 404:
                return None
            if r.status != 200:
                raise ErrorS3(f"HEAD falló con {r.status}")
            return int(r.headers.get("Content-Length", "0"))

    async def borrar(self, clave: str) -> None:
        async with await self._pedir("DELETE", clave) as r:
            if r.status not in (200, 204, 404):
                raise ErrorS3(f"DELETE falló con {r.status}")

    async def listar(self, prefijo: str) -> list[tuple[str, int, float]]:
        """`(clave, tamaño, modificado)` de todo lo que empieza con `prefijo` (ListObjectsV2, de a páginas); `modificado`
        es el `LastModified` en segundos desde la época. Sin una fecha que se entienda no se sabe cuán nuevo es un
        objeto, así que lanza `ErrorS3`."""
        salida: list[tuple[str, int, float]] = []
        token = None
        while True:
            query = [("list-type", "2"), ("prefix", prefijo)] + ([("continuation-token", token)] if token else [])
            async with await self._pedir("GET", "", query) as r:
                if r.status != 200:
                    raise ErrorS3(f"LIST falló con {r.status}")
                cuerpo = await r.read()
            try:
                raiz = ET.fromstring(cuerpo)
            except ET.ParseError:
                raise ErrorS3("LIST contestó algo que no es XML") from None
            token = None
            for hijo in raiz:
                nombre = hijo.tag.rsplit("}", 1)[-1]
                if nombre == "Contents":
                    campos = {c.tag.rsplit("}", 1)[-1]: (c.text or "") for c in hijo}
                    salida.append((campos["Key"], int(campos.get("Size", "0")), _epoch(campos.get("LastModified", ""))))
                elif nombre == "NextContinuationToken":
                    token = hijo.text or None
            if not token:
                return salida
