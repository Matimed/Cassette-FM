import io
import logging

import pytest

from cassette_fm import logos_playlists
from cassette_fm.logos_playlists import LADO, LogosPlaylists, bajar_imagen, recortar_en_circulo

Image = pytest.importorskip("PIL.Image")

P = "4iHcTVQbU4QvIJV5Xao0fs"
Q = "37i9dQZF1DXcBWIGoYBM5M"
URL = "https://image-cdn-ak.spotifycdn.com/image/uno"
OTRA_URL = "https://image-cdn-ak.spotifycdn.com/image/dos"


def parecido(pixel, color):
    """El JPEG corre los colores un poco."""
    return all(abs(a - b) <= 6 for a, b in zip(pixel, color))


def jpeg(ancho=640, alto=640, color=(200, 30, 30)):
    salida = io.BytesIO()
    Image.new("RGB", (ancho, alto), color).save(salida, "JPEG")
    return salida.getvalue()


# --- el recorte ---

def test_recorta_en_circulo_de_512_con_fondo_transparente():
    img = Image.open(io.BytesIO(recortar_en_circulo(jpeg())))
    assert img.format == "PNG" and img.mode == "RGBA" and img.size == (LADO, LADO)
    assert img.getpixel((0, 0))[3] == 0 and img.getpixel((LADO - 1, LADO - 1))[3] == 0      # las esquinas, afuera
    assert parecido(img.getpixel((LADO // 2, LADO // 2)), (200, 30, 30, 255))              # el centro, entero
    assert img.getpixel((LADO // 2, 0))[3] > 0                                              # el círculo toca el borde


def test_una_imagen_no_cuadrada_se_recorta_al_centro():
    salida = io.BytesIO()
    img = Image.new("RGB", (900, 300), (0, 0, 255))
    img.paste((0, 255, 0), (300, 0, 600, 300))           # el tercio del medio, verde
    img.save(salida, "PNG")
    logo = Image.open(io.BytesIO(recortar_en_circulo(salida.getvalue())))
    assert logo.size == (LADO, LADO) and logo.getpixel((LADO // 2, LADO // 2)) == (0, 255, 0, 255)
    assert logo.getpixel((10, LADO // 2))[1] > 200          # a la izquierda también es verde: los azules quedaron afuera


def test_lo_que_no_es_una_imagen_es_error():
    with pytest.raises(ValueError):
        recortar_en_circulo(b"<html>no soy una imagen</html>")


# --- la bajada ---

def test_bajar_imagen(servidor_http):
    servidor_http.responder("/img", b"\xff\xd8datos", tipo="image/jpeg")
    assert bajar_imagen(servidor_http.url + "/img") == b"\xff\xd8datos"


def test_bajar_imagen_demasiado_grande_es_error(servidor_http, monkeypatch):
    monkeypatch.setattr(logos_playlists, "_MAX_BYTES", 10)
    servidor_http.responder("/img", b"x" * 11, tipo="image/jpeg")
    with pytest.raises(ValueError, match="grande"):
        bajar_imagen(servidor_http.url + "/img")


def test_bajar_imagen_solo_por_http():
    with pytest.raises(ValueError):
        bajar_imagen("file:///etc/passwd")


# --- la caché de logos ---

class Bajadas:
    def __init__(self, datos=None, error=None):
        self.urls = []
        self.datos = datos if datos is not None else jpeg()
        self.error = error

    def __call__(self, url):
        self.urls.append(url)
        if self.error is not None:
            raise self.error
        return self.datos


def test_baja_una_vez_y_despues_usa_la_caché(tmp_path):
    bajadas = Bajadas()
    logos = LogosPlaylists(tmp_path / "logos", bajar=bajadas)
    ruta = logos.sincronizar(P, URL)
    assert ruta == tmp_path / "logos" / f"{P}.png" and Image.open(ruta).size == (LADO, LADO)
    assert logos.sincronizar(P, URL) == ruta and bajadas.urls == [URL]
    assert LogosPlaylists(tmp_path / "logos", bajar=bajadas).sincronizar(P, URL) == ruta and bajadas.urls == [URL]


def test_si_cambia_la_imagen_se_baja_la_nueva(tmp_path):
    bajadas = Bajadas()
    logos = LogosPlaylists(tmp_path / "logos", bajar=bajadas)
    logos.sincronizar(P, URL)
    bajadas.datos = jpeg(color=(0, 0, 200))
    ruta = logos.sincronizar(P, OTRA_URL)
    assert bajadas.urls == [URL, OTRA_URL] and parecido(Image.open(ruta).getpixel((LADO // 2, LADO // 2)), (0, 0, 200, 255))


def test_si_la_playlist_ya_no_tiene_imagen_se_borra_el_logo(tmp_path):
    logos = LogosPlaylists(tmp_path / "logos", bajar=Bajadas())
    logos.sincronizar(P, URL)
    assert logos.sincronizar(P, None) is None and logos.ruta(P) is None
    assert list((tmp_path / "logos").iterdir()) == []


def test_si_falla_la_bajada_queda_el_logo_anterior_y_avisa(tmp_path, caplog):
    bajadas = Bajadas()
    logos = LogosPlaylists(tmp_path / "logos", bajar=bajadas)
    anterior = logos.sincronizar(P, URL)
    bajadas.error = OSError("se cortó")
    with caplog.at_level(logging.WARNING, logger="cassette_fm"):
        assert logos.sincronizar(P, OTRA_URL) == anterior
        assert logos.sincronizar(Q, URL) is None
    assert "se cortó" in caplog.text and P in caplog.text


def test_una_imagen_rota_no_deja_logo(tmp_path, caplog):
    logos = LogosPlaylists(tmp_path / "logos", bajar=Bajadas(datos=b"basura"))
    with caplog.at_level(logging.WARNING, logger="cassette_fm"):
        assert logos.sincronizar(P, URL) is None
    assert logos.ruta(P) is None


def test_sin_pillow_avisa_una_vez_y_sigue_sin_logo(tmp_path, monkeypatch, caplog):
    def sin_pillow(_datos):
        raise ImportError("No module named 'PIL'")
    monkeypatch.setattr(logos_playlists, "recortar_en_circulo", sin_pillow)
    logos = LogosPlaylists(tmp_path / "logos", bajar=Bajadas())
    with caplog.at_level(logging.WARNING, logger="cassette_fm"):
        assert logos.sincronizar(P, URL) is None
        assert logos.sincronizar(Q, URL) is None
    assert len([r for r in caplog.records if "Pillow" in r.getMessage()]) == 1


def test_ruta_sin_bajar_nada(tmp_path):
    bajadas = Bajadas()
    logos = LogosPlaylists(tmp_path / "logos", bajar=bajadas)
    assert logos.ruta(P) is None
    logos.sincronizar(P, URL)
    assert logos.ruta(P) == tmp_path / "logos" / f"{P}.png" and bajadas.urls == [URL]


def test_limpiar_borra_los_de_playlists_que_ya_no_son_emisoras(tmp_path):
    logos = LogosPlaylists(tmp_path / "logos", bajar=Bajadas())
    logos.sincronizar(P, URL)
    logos.sincronizar(Q, URL)
    (tmp_path / "logos" / "otro-archivo.txt").write_text("no es mío")
    logos.limpiar({P})
    assert sorted(a.name for a in (tmp_path / "logos").iterdir()) == sorted([f"{P}.png", f"{P}.url", "otro-archivo.txt"])


def test_limpiar_sin_carpeta_no_falla(tmp_path):
    LogosPlaylists(tmp_path / "no-existe").limpiar(set())
