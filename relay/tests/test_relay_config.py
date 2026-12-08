import pytest

from cassette_relay.config import CALIDADES, PROTOCOLO, Ajustes, ErrorConfig, desde_entorno

BASE = {"CODIGO_GRUPO": "grupo-secreto", "ADMIN_PASSWORD": "admin-larga"}


def test_constantes_del_protocolo():
    assert CALIDADES == (32, 64, 96, 160) and PROTOCOLO == 6


def test_lee_todo_del_entorno():
    a = desde_entorno({**BASE, "DATABASE_URL": "postgres://u:p@h/db", "PORT": "9000",
                       "LIMITE_TRAFICO_GB": "7", "CORTE_TRAFICO": "0.9", "AVISO_TRAFICO": "0.7"})
    assert a.codigo_grupo == "grupo-secreto"
    assert a.clave_admin == "admin-larga"
    assert a.base_datos == "postgres://u:p@h/db"
    assert a.puerto == 9000
    assert a.limite_trafico == 7_000_000_000
    assert a.corte_trafico == 0.9
    assert a.aviso_trafico == 0.7


def test_valores_por_defecto():
    a = desde_entorno(BASE)
    assert a == Ajustes(codigo_grupo="grupo-secreto", clave_admin="admin-larga")
    assert (a.puerto, a.limite_trafico, a.corte_trafico, a.aviso_trafico) == (8080, 5_000_000_000, 0.95, 0.80)


def test_sin_base_de_datos_es_none():
    assert desde_entorno(BASE).base_datos is None
    assert desde_entorno({**BASE, "DATABASE_URL": "  "}).base_datos is None


def test_limite_con_decimales():
    assert desde_entorno({**BASE, "LIMITE_TRAFICO_GB": "0.5"}).limite_trafico == 500_000_000


@pytest.mark.parametrize("env, falta", [
    ({"ADMIN_PASSWORD": "admin-larga"}, "CODIGO_GRUPO"),
    ({"CODIGO_GRUPO": "grupo-secreto"}, "ADMIN_PASSWORD"),
    ({"CODIGO_GRUPO": "  ", "ADMIN_PASSWORD": "admin-larga"}, "CODIGO_GRUPO"),
    ({"CODIGO_GRUPO": "grupo-secreto", "ADMIN_PASSWORD": "  "}, "ADMIN_PASSWORD"),
])
def test_faltan_obligatorias(env, falta):
    with pytest.raises(ErrorConfig, match=falta):
        desde_entorno(env)


@pytest.mark.parametrize("variable", ["CODIGO_GRUPO", "ADMIN_PASSWORD"])
def test_claves_cortas(variable):
    with pytest.raises(ErrorConfig, match="al menos 8") as e:
        desde_entorno({**BASE, variable: "corta12"})
    assert variable in str(e.value)
    assert "corta12" not in str(e.value)


@pytest.mark.parametrize("extra, menciona", [
    ({"CORTE_TRAFICO": "1.5"}, "CORTE_TRAFICO"),
    ({"CORTE_TRAFICO": "0"}, "CORTE_TRAFICO"),
    ({"AVISO_TRAFICO": "-0.1"}, "AVISO_TRAFICO"),
    ({"AVISO_TRAFICO": "mucho"}, "AVISO_TRAFICO"),
    ({"AVISO_TRAFICO": "0.99"}, "menor que"),                       # con el corte en 0.95
    ({"AVISO_TRAFICO": "0.9", "CORTE_TRAFICO": "0.9"}, "menor que"),
])
def test_porcentajes_invalidos(extra, menciona):
    with pytest.raises(ErrorConfig, match=menciona):
        desde_entorno({**BASE, **extra})


@pytest.mark.parametrize("gb", ["0", "-3", "mucho"])
def test_limite_invalido(gb):
    with pytest.raises(ErrorConfig, match="LIMITE_TRAFICO_GB"):
        desde_entorno({**BASE, "LIMITE_TRAFICO_GB": gb})


@pytest.mark.parametrize("puerto", ["ochenta", "0", "70000"])
def test_puerto_invalido(puerto):
    with pytest.raises(ErrorConfig, match="PORT"):
        desde_entorno({**BASE, "PORT": puerto})


def test_variables_viejas_no_existen():
    with pytest.raises(ErrorConfig, match="CODIGO_GRUPO"):
        desde_entorno({"INGEST_TOKEN": "t" * 40, "MASTER_PASSWORD": "clave-larga"})


S3_COMPLETO = {"S3_ENDPOINT": "https://s3.ejemplo.com", "S3_ACCESS_KEY_ID": "id-de-la-clave",
               "S3_SECRET_ACCESS_KEY": "secreto-de-la-clave", "S3_BUCKET": "cubo"}


def test_sin_variables_s3_no_hay_almacenamiento():
    a = desde_entorno(BASE)
    assert a.s3 is None
    assert (a.piezas_max_bytes, a.piezas_links_hora) == (9_000_000_000, 240)
    assert (a.piezas_limite_a, a.piezas_limite_b, a.piezas_limite_salida) == (0, 0, None)      # B2: sin topes mensuales
    assert (a.piezas_limite_b_dia, a.piezas_limite_c_dia, a.piezas_limite_salida_dia) == (2500, 2500, 1_000_000_000)
    assert (a.piezas_corte, a.piezas_guardar_cada) == (0.80, 600.0)


def test_lee_el_almacenamiento_s3():
    a = desde_entorno({**BASE, **S3_COMPLETO})
    assert a.s3 is not None
    assert (a.s3.endpoint, a.s3.region, a.s3.bucket) == ("https://s3.ejemplo.com", "auto", "cubo")
    assert (a.s3.clave_id, a.s3.secreto) == ("id-de-la-clave", "secreto-de-la-clave")
    assert desde_entorno({**BASE, **S3_COMPLETO, "S3_REGION": "us-west-004"}).s3.region == "us-west-004"


@pytest.mark.parametrize("falta", sorted(S3_COMPLETO))
def test_con_una_sola_variable_s3_de_menos_es_error_sin_el_valor(falta):
    env = {**BASE, **S3_COMPLETO}
    del env[falta]
    with pytest.raises(ErrorConfig, match=falta) as e:
        desde_entorno(env)
    for valor in S3_COMPLETO.values():
        assert valor not in str(e.value)


@pytest.mark.parametrize("variable", sorted(S3_COMPLETO))
def test_con_una_sola_variable_s3_es_error_sin_el_valor(variable):
    with pytest.raises(ErrorConfig, match="S3_") as e:
        desde_entorno({**BASE, variable: S3_COMPLETO[variable]})
    assert S3_COMPLETO[variable] not in str(e.value)


def test_limites_de_las_piezas():
    a = desde_entorno({**BASE, "PIEZAS_MAX_GB": "2.5", "PIEZAS_LINKS_HORA": "100", "PIEZAS_LIMITE_SALIDA_GB": "30"})
    assert (a.piezas_max_bytes, a.piezas_links_hora, a.piezas_limite_salida) == (2_500_000_000, 100, 30_000_000_000)


@pytest.mark.parametrize("extra", [{"PIEZAS_MAX_GB": "0"}, {"PIEZAS_MAX_GB": "mucho"}, {"PIEZAS_LINKS_HORA": "0"},
                                   {"PIEZAS_LINKS_HORA": "1.5"}, {"PIEZAS_LIMITE_SALIDA_GB": "-1"}])
def test_limites_de_las_piezas_invalidos(extra):
    with pytest.raises(ErrorConfig, match=next(iter(extra))):
        desde_entorno({**BASE, **extra})


@pytest.mark.parametrize("crudo, esperado", [
    ("https://s3.us-east-005.backblazeb2.com", "https://s3.us-east-005.backblazeb2.com"),
    ("https://S3.Ejemplo.COM/", "https://s3.ejemplo.com"),                  # minúsculas y sin barra final
    ("  https://s3.ejemplo.com:443  ", "https://s3.ejemplo.com"),            # el :443 explícito no es lo que manda aiohttp
    ("HTTPS://s3.ejemplo.com:443/", "https://s3.ejemplo.com"),
    ("https://s3.ejemplo.com:9000", "https://s3.ejemplo.com:9000"),         # otro puerto sí se manda en el Host
    ("https://[::1]:443", "https://[::1]"),
])
def test_endpoint_s3_se_normaliza(crudo, esperado):
    assert desde_entorno({**BASE, **S3_COMPLETO, "S3_ENDPOINT": crudo}).s3.endpoint == esperado


@pytest.mark.parametrize("crudo", [
    "s3.ejemplo.com", "http://s3.ejemplo.com", "ftp://s3.ejemplo.com", "https://", "https:///x",
    "https://s3.ejemplo.com/cubo", "https://s3.ejemplo.com/a/", "https://s3.ejemplo.com?x=1",
    "https://s3.ejemplo.com#f", "https://usuario:clave-secreta@s3.ejemplo.com", "https://s3.ejemplo.com:abc",
    "https://s3.ejemplo.com:0", "https://s3.ejemplo.com:99999", "https://s3 ejemplo.com",
    "https://s3.ejemplo.com\\cubo", "https://s3.ejemplo.com%2Fcubo", "https://s3.ejemplo.com,x", "https://s3.ejemplo.com;x",
    "https://-s3.ejemplo.com", "https://s3.ejemplo.com.", "https://s3_ejemplo.com",
])
def test_endpoint_s3_invalido_es_error_sin_el_valor(crudo):
    with pytest.raises(ErrorConfig, match="S3_ENDPOINT") as e:
        desde_entorno({**BASE, **S3_COMPLETO, "S3_ENDPOINT": crudo})
    assert (crudo == "https://" or crudo not in str(e.value)) and "clave-secreta" not in str(e.value)


def test_limites_diarios_y_mensuales_de_las_piezas():
    a = desde_entorno({**BASE, "PIEZAS_LIMITE_B_DIA": "100", "PIEZAS_LIMITE_C_DIA": "200",
                       "PIEZAS_LIMITE_SALIDA_DIA_GB": "0.5", "PIEZAS_LIMITE_A": "5", "PIEZAS_LIMITE_B": "6"})
    assert (a.piezas_limite_b_dia, a.piezas_limite_c_dia, a.piezas_limite_salida_dia) == (100, 200, 500_000_000)
    assert (a.piezas_limite_a, a.piezas_limite_b) == (5, 6)


def test_un_limite_en_cero_es_sin_limite():
    a = desde_entorno({**BASE, "PIEZAS_LIMITE_B_DIA": "0", "PIEZAS_LIMITE_C_DIA": "0", "PIEZAS_LIMITE_SALIDA_DIA_GB": "0",
                       "PIEZAS_LIMITE_A": "0", "PIEZAS_LIMITE_B": "0", "PIEZAS_LIMITE_SALIDA_GB": "0"})
    assert (a.piezas_limite_b_dia, a.piezas_limite_c_dia, a.piezas_limite_salida_dia) == (0, 0, None)
    assert (a.piezas_limite_a, a.piezas_limite_b, a.piezas_limite_salida) == (0, 0, None)


@pytest.mark.parametrize("extra", [{"PIEZAS_LIMITE_B_DIA": "-1"}, {"PIEZAS_LIMITE_C_DIA": "1.5"},
                                   {"PIEZAS_LIMITE_SALIDA_DIA_GB": "-1"}, {"PIEZAS_LIMITE_A": "mucho"},
                                   {"PIEZAS_LIMITE_B": "-3"}])
def test_limites_diarios_invalidos(extra):
    with pytest.raises(ErrorConfig, match=next(iter(extra))):
        desde_entorno({**BASE, **extra})


def test_turn_de_cloudflare_es_opcional():
    a = desde_entorno(BASE)
    assert a.cf_turn_key_id is None and a.cf_turn_key_secret is None and a.espera_webrtc == 15.0
    a = desde_entorno({**BASE, "CF_TURN_KEY_ID": " 0123abcd ", "CF_TURN_KEY_SECRET": " secreto-de-cf "})
    assert (a.cf_turn_key_id, a.cf_turn_key_secret) == ("0123abcd", "secreto-de-cf")
    assert "secreto-de-cf" not in repr(a)
    assert desde_entorno({**BASE, "CF_TURN_KEY_ID": " ", "CF_TURN_KEY_SECRET": ""}).cf_turn_key_id is None


@pytest.mark.parametrize("env", [
    {"CF_TURN_KEY_ID": "0123abcd"},
    {"CF_TURN_KEY_SECRET": "secreto-de-cf"},
    {"CF_TURN_KEY_ID": "../../otra", "CF_TURN_KEY_SECRET": "secreto-de-cf"},
])
def test_turn_de_cloudflare_pide_las_dos_y_una_clave_valida(env):
    with pytest.raises(ErrorConfig) as e:
        desde_entorno({**BASE, **env})
    assert "secreto-de-cf" not in str(e.value) and "../" not in str(e.value)


def test_tope_de_turn_por_defecto_y_valores_validos():
    assert desde_entorno(BASE).cf_turn_tope_gb == 200
    assert desde_entorno({**BASE, "CF_TURN_TOPE_GB": " 50 "}).cf_turn_tope_gb == 50
    assert desde_entorno({**BASE, "CF_TURN_TOPE_GB": "1"}).cf_turn_tope_gb == 1
    assert desde_entorno({**BASE, "CF_TURN_TOPE_GB": "1000"}).cf_turn_tope_gb == 1000


@pytest.mark.parametrize("valor", ["0", "-5", "1001", "mucho", "2.5", "1e3"])
def test_tope_de_turn_invalido(valor):
    with pytest.raises(ErrorConfig, match="CF_TURN_TOPE_GB"):
        desde_entorno({**BASE, "CF_TURN_TOPE_GB": valor})
