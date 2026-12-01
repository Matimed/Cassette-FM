import asyncio
import calendar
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
                      + "".join(f"<Contents><Key>{k}</Key><Size>{self.objetos[k]}</Size></Contents>" for k in pagina)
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
        assert await s3.listar("temas/") == [("temas/1/a.opus", 10), ("temas/1/b.opus", 20), ("temas/2/c.opus", 30)]
        assert len(servidor.pedidos) == 2
        assert "continuation-token=2" in servidor.pedidos[1][1]
        assert all(a.startswith("AWS4-HMAC-SHA256 ") for _, _, a in servidor.pedidos)
        assert await s3.listar("temas/2/") == [("temas/2/c.opus", 30)]
    _con_servidor(escenario)


def test_un_error_del_servidor_levanta_sin_la_clave():
    async def escenario(s3, servidor):
        for llamada in (s3.head("prohibido"), s3.borrar("prohibido")):
            with pytest.raises(ErrorS3) as e:
                await llamada
            assert "403" in str(e.value) and SECRETO not in str(e.value) and ID not in str(e.value)
    _con_servidor(escenario)
