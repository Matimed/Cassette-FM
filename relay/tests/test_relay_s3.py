import asyncio
import calendar
import hashlib
import hmac
import urllib.parse

import aiohttp
import pytest
from aiohttp import web

from cassette_relay.s3 import S3, ErrorS3, presignar

ID = "AKIAIOSFODNN7EXAMPLE"
SECRETO = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
AHORA = calendar.timegm((2013, 5, 24, 0, 0, 0))


def test_presignar_el_ejemplo_de_aws():
    # "Authenticating Requests: Using Query Parameters (AWS Signature Version 4)", ejemplo GET test.txt
    url = presignar("GET", "https://examplebucket.s3.amazonaws.com/test.txt", "us-east-1", ID, SECRETO,
                    ahora=AHORA, vence=86400)
    assert url.endswith("X-Amz-Signature=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404")
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert q["X-Amz-SignedHeaders"] == ["host"] and q["X-Amz-Expires"] == ["86400"]
    assert q["X-Amz-Credential"] == [f"{ID}/20130524/us-east-1/s3/aws4_request"]


def _s3(sesion=None, endpoint="https://s3.ejemplo.com", ahora=AHORA):
    return S3(endpoint, "auto", "cubo", ID, SECRETO, sesion, reloj=lambda: ahora)


def test_url_subida_firma_tamano_y_tipo():
    url, encabezados = _s3().url_subida("temas/1/abc.opus", 1234)
    assert encabezados == {"Content-Length": "1234", "Content-Type": "audio/ogg"}
    assert url.startswith("https://s3.ejemplo.com/cubo/temas/1/abc.opus?")
    assert "X-Amz-SignedHeaders=content-length%3Bcontent-type%3Bhost" in url
    assert "X-Amz-Expires=300" in url


def test_url_bajada_vence_a_los_120_s():
    url = _s3().url_bajada("temas/1/abc.opus")
    assert "X-Amz-Expires=120" in url and "X-Amz-SignedHeaders=host" in url


def test_clave_con_caracteres_raros_se_codifica():
    url = _s3().url_bajada("temas/1/a b+ñ?#.opus")
    camino = urllib.parse.urlsplit(url).path
    assert camino == "/cubo/temas/1/a%20b%2B%C3%B1%3F%23.opus"
    # firma distinta que la de otra clave
    assert url != _s3().url_bajada("temas/1/a b+n?#.opus")


def test_la_firma_cambia_con_el_tamano_y_con_la_clave_secreta():
    a, _ = _s3().url_subida("k", 10)
    b, _ = _s3().url_subida("k", 11)
    assert a != b
    otra = S3("https://s3.ejemplo.com", "auto", "cubo", ID, "otra" + SECRETO, None, reloj=lambda: AHORA)
    assert otra.url_bajada("k") != _s3().url_bajada("k")


def test_endpoint_con_barra_final_y_puerto():
    url = _s3(endpoint="http://127.0.0.1:9000/").url_bajada("k")
    assert url.startswith("http://127.0.0.1:9000/cubo/k?")


class ServidorS3:
    """Un S3 de mentira: guarda lo que se le pide y deja ver los pedidos."""

    def __init__(self):
        self.pedidos = []
        self.objetos = {"temas/1/a.opus": 10, "temas/1/b.opus": 20, "temas/2/c.opus": 30}
        self.modificados = {"temas/1/a.opus": "2026-12-01T12:00:00.000Z", "temas/1/b.opus": "2026-12-01T12:30:15.500Z",
                            "temas/2/c.opus": "2026-11-20T00:00:00+00:00"}

    async def manejar(self, request: web.Request) -> web.Response:
        self.pedidos.append((request.method, request.path_qs, request.headers.get("Authorization", "")))
        clave = request.path.removeprefix("/cubo/")
        if clave == "prohibido":
            return web.Response(status=403, text="<Error>no</Error>")
        if request.method == "HEAD":
            if clave in self.objetos:
                return web.Response(headers={"Content-Length": str(self.objetos[clave])})
            return web.Response(status=404)
        if request.method == "DELETE":
            self.objetos.pop(clave, None)
            return web.Response(status=204)
        if request.method == "GET" and request.path == "/cubo":
            prefijo = request.query.get("prefix", "")
            token = request.query.get("continuation-token")
            claves = sorted(k for k in self.objetos if k.startswith(prefijo))
            inicio = int(token) if token else 0
            pagina = claves[inicio:inicio + 2]
            sigue = inicio + 2 < len(claves)
            cuerpo = ('<?xml version="1.0" encoding="UTF-8"?><ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                      f"<IsTruncated>{'true' if sigue else 'false'}</IsTruncated>"
                      + (f"<NextContinuationToken>{inicio + 2}</NextContinuationToken>" if sigue else "")
                      + "".join(f"<Contents><Key>{k}</Key><LastModified>{self.modificados[k]}</LastModified>"
                                f"<Size>{self.objetos[k]}</Size></Contents>" for k in pagina)
                      + "</ListBucketResult>")
            return web.Response(text=cuerpo, content_type="application/xml")
        return web.Response(status=400)


def _con_servidor(escenario):
    async def principal():
        servidor = ServidorS3()
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", servidor.manejar)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        sitio = web.TCPSite(runner, "127.0.0.1", 0)
        await sitio.start()
        puerto = runner.addresses[0][1]
        async with aiohttp.ClientSession() as sesion:
            s3 = _s3(sesion, endpoint=f"http://127.0.0.1:{puerto}")
            try:
                return await escenario(s3, servidor)
            finally:
                await runner.cleanup()
    return asyncio.run(principal())


def test_head_devuelve_el_tamano_y_404_da_none():
    async def escenario(s3, servidor):
        assert await s3.head("temas/1/a.opus") == 10
        assert await s3.head("temas/1/no-esta.opus") is None
        assert all(a.startswith("AWS4-HMAC-SHA256 Credential=") for _, _, a in servidor.pedidos)
    _con_servidor(escenario)


def test_borrar_borra_y_borrar_lo_que_no_esta_no_falla():
    async def escenario(s3, servidor):
        await s3.borrar("temas/1/a.opus")
        await s3.borrar("temas/1/a.opus")
        assert "temas/1/a.opus" not in servidor.objetos
        assert servidor.pedidos[0][2]
    _con_servidor(escenario)


def test_listar_pagina_con_continuation_token():
    async def escenario(s3, servidor):
        a = calendar.timegm((2026, 12, 1, 12, 0, 0))
        assert await s3.listar("temas/") == [("temas/1/a.opus", 10, a), ("temas/1/b.opus", 20, a + 1815.5),
                                             ("temas/2/c.opus", 30, calendar.timegm((2026, 11, 20, 0, 0, 0)))]
        assert len(servidor.pedidos) == 2
        assert "continuation-token=2" in servidor.pedidos[1][1]
        assert all(a.startswith("AWS4-HMAC-SHA256 ") for _, _, a in servidor.pedidos)
        assert await s3.listar("temas/2/") == [("temas/2/c.opus", 30, calendar.timegm((2026, 11, 20, 0, 0, 0)))]
    _con_servidor(escenario)


def test_listar_sin_fecha_de_modificacion_levanta_porque_no_se_sabe_la_edad():
    async def escenario(s3, servidor):
        servidor.modificados["temas/1/a.opus"] = "ayer"
        with pytest.raises(ErrorS3) as e:
            await s3.listar("temas/")
        assert "ayer" not in str(e.value)
    _con_servidor(escenario)


def test_un_error_del_servidor_levanta_sin_la_clave():
    async def escenario(s3, servidor):
        for llamada in (s3.head("prohibido"), s3.borrar("prohibido")):
            with pytest.raises(ErrorS3) as e:
                await llamada
            assert "403" in str(e.value) and SECRETO not in str(e.value) and ID not in str(e.value)
    _con_servidor(escenario)


# --- un servidor que verifica la firma con su propia cuenta, sobre lo que llega de verdad por el cable ---

def _hm(clave: bytes, texto: str) -> bytes:
    return hmac.new(clave, texto.encode(), hashlib.sha256).digest()


def _firma_del_servidor(metodo, raw_path, raw_query, cabeceras, firmados, hash_cuerpo, momento, fecha, region="auto"):
    """Recalcula SigV4 como lo haría S3: el camino y la query tal como llegaron (recodificados con las reglas de S3)."""
    camino = urllib.parse.quote(urllib.parse.unquote(raw_path), safe="/")
    pares = urllib.parse.parse_qsl(raw_query, keep_blank_values=True)
    query = "&".join(f"{k}={v}" for k, v in sorted(
        (urllib.parse.quote(k, safe="-_.~"), urllib.parse.quote(v, safe="-_.~")) for k, v in pares))
    canonicos = "".join(f"{n}:{cabeceras[n].strip()}\n" for n in firmados)
    pedido = "\n".join([metodo, camino, query, canonicos, ";".join(firmados), hash_cuerpo])
    a_firmar = "\n".join(["AWS4-HMAC-SHA256", momento, f"{fecha}/{region}/s3/aws4_request",
                          hashlib.sha256(pedido.encode()).hexdigest()])
    k = _hm(_hm(_hm(_hm(("AWS4" + SECRETO).encode(), fecha), region), "s3"), "aws4_request")
    return hmac.new(k, a_firmar.encode(), hashlib.sha256).hexdigest()


def _verificar(request: web.Request) -> str | None:
    """None si la firma (de `Authorization` o de la query) es la que corresponde; si no, el motivo."""
    raw_path, _, raw_query = request.raw_path.partition("?")
    cabeceras = {k.lower(): v for k, v in request.headers.items()}
    auth = request.headers.get("Authorization")
    if auth:
        campos = dict(c.split("=", 1) for c in auth.removeprefix("AWS4-HMAC-SHA256 ").split(", "))
        firmados = campos["SignedHeaders"].split(";")
        esperada = _firma_del_servidor(request.method, raw_path, raw_query, cabeceras, firmados,
                                       cabeceras["x-amz-content-sha256"], cabeceras["x-amz-date"],
                                       cabeceras["x-amz-date"][:8])
        return None if campos["Signature"] == esperada else "firma de Authorization distinta"
    q = dict(urllib.parse.parse_qsl(raw_query, keep_blank_values=True))
    firmados = q["X-Amz-SignedHeaders"].split(";")
    sin_firma = "&".join(p for p in raw_query.split("&") if not p.startswith("X-Amz-Signature="))
    esperada = _firma_del_servidor(request.method, raw_path, sin_firma, cabeceras, firmados, "UNSIGNED-PAYLOAD",
                                   q["X-Amz-Date"], q["X-Amz-Date"][:8])
    return None if q["X-Amz-Signature"] == esperada else "firma de la query distinta"


CLAVES_RARAS = ["temas/1/" + "a" * 32 + ".opus", "temas/1/a b+ñ?#%41~=&;'\".opus", "temas/ü/%2F/x y.opus"]


def _servidor_verificador(escenario):
    async def principal():
        recibidos = []

        async def manejar(request):
            motivo = _verificar(request)
            recibidos.append((request.method, request.raw_path, motivo))
            if motivo:
                return web.Response(status=403, text=motivo)
            if request.method == "PUT":
                await request.read()
                return web.Response(status=200)
            if request.method == "GET" and request.path == "/cubo":
                if request.query.get("continuation-token") == "a+b/c==&x":
                    cuerpo = "<ListBucketResult><Contents><Key>fin</Key><LastModified>2026-12-01T00:00:02Z</LastModified><Size>2</Size></Contents></ListBucketResult>"
                else:
                    cuerpo = ("<ListBucketResult><Contents><Key>ini</Key><LastModified>2026-12-01T00:00:01Z</LastModified><Size>1</Size></Contents>"
                              "<NextContinuationToken>a+b/c==&amp;x</NextContinuationToken></ListBucketResult>")
                return web.Response(text=cuerpo, content_type="application/xml")
            return web.Response(headers={"Content-Length": "7"})

        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", manejar)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        puerto = runner.addresses[0][1]
        async with aiohttp.ClientSession() as sesion:
            try:
                return await escenario(_s3(sesion, endpoint=f"http://127.0.0.1:{puerto}", ahora=AHORA), recibidos)
            finally:
                await runner.cleanup()
    return asyncio.run(principal())


def test_el_servidor_acepta_la_firma_de_los_pedidos_con_claves_raras():
    """La canónica tiene que coincidir con lo que aiohttp manda de verdad por el cable (si no, S3 contesta 403)."""
    async def escenario(s3, recibidos):
        for clave in CLAVES_RARAS:
            assert await s3.head(clave) == 7
            await s3.borrar(clave)
        assert await s3.listar("temas/a b+ñ?#%41~=&;'\"/") == [("ini", 1, calendar.timegm((2026, 12, 1, 0, 0, 1))),
                                                              ("fin", 2, calendar.timegm((2026, 12, 1, 0, 0, 2)))]
        assert [m for _, _, m in recibidos if m] == []
    _servidor_verificador(escenario)


def test_el_servidor_acepta_los_links_firmados_con_claves_raras():
    async def escenario(s3, recibidos):
        for clave in CLAVES_RARAS:
            url, encabezados = s3.url_subida(clave, 5)
            async with s3.sesion.put(url, data=b"12345", headers=encabezados) as r:
                assert r.status == 200, await r.text()
            async with s3.sesion.get(s3.url_bajada(clave)) as r:
                assert r.status == 200, await r.text()
        assert [m for _, _, m in recibidos if m] == []
    _servidor_verificador(escenario)


def test_un_link_de_subida_no_vale_con_otro_tamano_ni_otro_tipo():
    """El servidor de prueba hace lo que S3: los encabezados firmados que llegan con otro valor rompen la firma."""
    async def escenario(s3, recibidos):
        url, encabezados = s3.url_subida("temas/1/x.opus", 5)
        async with s3.sesion.put(url, data=b"12345", headers=encabezados) as r:
            assert r.status == 200
        async with s3.sesion.put(url, data=b"123456", headers={**encabezados, "Content-Length": "6"}) as r:
            assert r.status == 403
        async with s3.sesion.put(url, data=b"12345", headers={**encabezados, "Content-Type": "text/html"}) as r:
            assert r.status == 403
        async with s3.sesion.put(url.replace("X-Amz-Expires=300", "X-Amz-Expires=604800"), data=b"12345",
                                 headers=encabezados) as r:
            assert r.status == 403
        async with s3.sesion.put(url.replace("x.opus", "y.opus"), data=b"12345", headers=encabezados) as r:
            assert r.status == 403
    _servidor_verificador(escenario)


def test_un_pedido_que_se_cuelga_se_corta_por_el_timeout(monkeypatch):
    """Un pedido al almacenamiento que no contesta no traba a quien lo hizo para siempre (`TIMEOUT`, 30 s)."""
    from cassette_relay import s3 as modulo
    assert modulo.TIMEOUT == 30.0
    monkeypatch.setattr(modulo, "TIMEOUT", 0.2)

    async def principal():
        suelta = asyncio.Event()

        async def colgado(request):
            await suelta.wait()
            return web.Response()

        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", colgado)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        puerto = runner.addresses[0][1]
        try:
            async with aiohttp.ClientSession() as sesion:
                s3 = _s3(sesion, endpoint=f"http://127.0.0.1:{puerto}")
                for pedido in (s3.head("voces/1/x.opus"), s3.borrar("voces/1/x.opus"), s3.listar("voces/")):
                    with pytest.raises(asyncio.TimeoutError):
                        await asyncio.wait_for(pedido, 5)
        finally:
            suelta.set()
            await runner.cleanup()
    asyncio.run(principal())
