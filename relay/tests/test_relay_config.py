import pytest

from cassette_relay.config import CALIDADES, PROTOCOLO, Ajustes, ErrorConfig, desde_entorno

BASE = {"CODIGO_GRUPO": "grupo-secreto", "ADMIN_PASSWORD": "admin-larga"}


def test_constantes_del_protocolo():
    assert CALIDADES == (32, 64, 96, 160) and PROTOCOLO == 2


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
