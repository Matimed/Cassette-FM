import shutil
import struct

import pytest

from cassette_fm import ogg
from cassette_fm.ogg import ErrorOgg, Pagina


def pagina(cuerpo: bytes, granulo: int = 0, serie: int = 7, secuencia: int = 0, tipo: int = 0) -> bytes:
    """Una página Ogg sintética: segmentos de 255 y el último más corto (o de 0 si el cuerpo es múltiplo de 255)."""
    segmentos = [255] * (len(cuerpo) // 255) + [len(cuerpo) % 255]
    return (b"OggS" + bytes([0, tipo]) + struct.pack("<qIII", granulo, serie, secuencia, 0) + bytes([len(segmentos)])
            + bytes(segmentos) + cuerpo)


def opus_head(pre_skip: int = 312) -> bytes:
    return b"OpusHead" + bytes([1, 2]) + struct.pack("<HIhB", pre_skip, 48000, 0, 0)


def pieza(n=6, pre_skip=312):
    """Encabezado más `n` páginas de audio de 1 s (48 000 muestras) cada una; la tercera sin paquete terminado."""
    cabeza = pagina(opus_head(pre_skip), 0, secuencia=0, tipo=2) + pagina(b"OpusTags" + b"x" * 40, 0, secuencia=1)
    audio, granulo = [], pre_skip
    for i in range(n):
        if i != 2:
            granulo += 48000
        audio.append(pagina(bytes([i]) * (300 + 40 * i), -1 if i == 2 else granulo, secuencia=2 + i))
    return cabeza, audio


def test_paginas_recorre_las_completas_y_corta_en_la_primera_incompleta():
    cabeza, audio = pieza()
    datos = cabeza + b"".join(audio)
    todas = list(ogg.paginas(datos))
    assert len(todas) == 8 and todas[0].inicio == 0 and todas[-1].fin == len(datos)
    assert all(a.fin == b.inicio for a, b in zip(todas, todas[1:]))
    assert [p.granulo for p in todas[2:]] == [48312, 96312, -1, 144312, 192312, 240312]
    assert todas[0].serie == 7
    cortado = list(ogg.paginas(datos[:-5]))
    assert len(cortado) == 7
    assert list(ogg.paginas(datos[:todas[1].fin + 10])) == todas[:2]
    assert list(ogg.paginas(b"")) == [] and list(ogg.paginas(b"Og")) == []


def test_paginas_no_acepta_lo_que_no_empieza_con_oggs():
    with pytest.raises(ErrorOgg):
        list(ogg.paginas(b"RIFF" + b"\x00" * 40))
    with pytest.raises(ErrorOgg):
        list(ogg.paginas(b"xy"))
    cabeza, audio = pieza(2)
    with pytest.raises(ErrorOgg):
        list(ogg.paginas(cabeza + b"basura" * 10 + audio[0]))       # la página siguiente no empieza donde termina la anterior
    with pytest.raises(ErrorOgg):
        list(ogg.paginas(b"OggS" + bytes([1]) + b"\x00" * 30))      # versión 1


def test_fin_encabezado():
    cabeza, audio = pieza()
    datos = cabeza + audio[0]
    fin = len(pagina(opus_head())) + len(pagina(b"OpusTags" + b"x" * 40))
    assert ogg.fin_encabezado(datos) == fin
    assert ogg.fin_encabezado(datos[:fin - 1]) is None
    assert ogg.fin_encabezado(datos[:10]) is None and ogg.fin_encabezado(b"") is None
    with pytest.raises(ErrorOgg):
        ogg.fin_encabezado(pagina(b"Vorbis" * 5) + pagina(b"x"))


def test_pre_skip():
    cabeza, _ = pieza(pre_skip=312)
    assert ogg.pre_skip(cabeza) == 312
    assert ogg.pre_skip(pieza(pre_skip=3840)[0]) == 3840
    with pytest.raises(ErrorOgg):
        ogg.pre_skip(pagina(b"Vorbis" * 5))
    with pytest.raises(ErrorOgg):
        ogg.pre_skip(b"")


def test_sincronizar_encuentra_la_primera_pagina_de_verdad():
    _, audio = pieza()
    audio_crudo = b"".join(audio)
    assert ogg.sincronizar(audio_crudo) == 0
    resto = audio[0][100:] + b"".join(audio[1:])                 # empieza en el medio de una página
    assert ogg.sincronizar(resto) == len(audio[0]) - 100
    assert ogg.sincronizar(b"\x00" * 50 + audio_crudo) == 50


def test_sincronizar_ignora_un_oggs_que_esta_dentro_del_audio():
    _, audio = pieza()
    falso = b"OggS" + b"\x00" * 3                               # versión 0, pero la «página» no encaja
    datos = b"abc" + falso + b"zz" + b"".join(audio)
    assert ogg.sincronizar(datos) == 3 + len(falso) + 2
    assert ogg.sincronizar(b"abc" + b"OggS" + bytes([2]) + b"\x00" * 30 + b"".join(audio)) == 38       # versión 2: no es una página; la buena empieza después


def test_sincronizar_devuelve_none_si_todavia_no_se_puede_confirmar():
    _, audio = pieza()
    assert ogg.sincronizar(b"") is None and ogg.sincronizar(b"sin nada") is None
    assert ogg.sincronizar(audio[0][:20]) is None                # la cabecera no llegó
    assert ogg.sincronizar(audio[0][:-3]) is None                # la página no llegó entera
    assert ogg.sincronizar(audio[0]) is None                     # entera y al final de los datos: falta ver qué sigue
    assert ogg.sincronizar(audio[0], completo=True) == 0         # salvo que ya no lleguen más datos
    assert ogg.sincronizar(audio[0] + audio[1]) == 0             # con algo detrás, confirmada
    assert ogg.sincronizar(audio[0] + audio[1][:2]) == 0         # el siguiente OggS, a medias


def test_segundo_final():
    assert ogg.segundo_final(Pagina(0, 10, 48312, 7), 312) == pytest.approx(1.0)
    assert ogg.segundo_final(Pagina(0, 10, 312, 7), 312) == 0.0
    with pytest.raises(ErrorOgg):
        ogg.segundo_final(Pagina(0, 10, -1, 7), 312)


def test_la_pagina_continuada_se_marca():
    assert list(ogg.paginas(pagina(b"a" * 10, tipo=1)))[0].continuada
    assert not list(ogg.paginas(pagina(b"a" * 10)))[0].continuada


@pytest.mark.skipif(not shutil.which("gst-launch-1.0") or not shutil.which("nice"), reason="sin GStreamer")
def test_con_una_pieza_real_de_gstreamer(tmp_path, crear_mp3):
    from cassette_fm.subida_piezas import recodificar
    origen = crear_mp3(tmp_path / "t.mp3", segundos=20.0)
    destino = tmp_path / "t.opus"
    recodificar(origen, destino)
    datos = destino.read_bytes()
    fin = ogg.fin_encabezado(datos)
    assert fin is not None and 0 < fin < 1000
    skip = ogg.pre_skip(datos)
    assert skip > 0
    todas = list(ogg.paginas(datos))
    assert todas[-1].fin == len(datos) and todas[1].fin == fin
    finales = [ogg.segundo_final(p, skip) for p in todas[2:] if p.granulo != -1]
    assert finales == sorted(finales) and finales[-1] == pytest.approx(20.0, abs=0.3)
    desde = ogg.sincronizar(datos[fin + 100:])
    assert desde is not None and todas_incluye(todas, fin + 100 + desde)


def todas_incluye(todas, byte):
    return any(p.inicio == byte for p in todas)
