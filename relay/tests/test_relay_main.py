import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

RELAY_DIR = Path(__file__).resolve().parent.parent
CODIGO = "codigo-del-grupo-del-main"
ADMIN = "clave-de-administracion-del-main"


def _puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _arrancar(env: dict) -> tuple[int, str]:
    """Arranca el sitio con `env`, espera a que conteste `/salud` y lo apaga. Devuelve (puerto, salida)."""
    puerto = _puerto_libre()
    env = {"PATH": os.environ["PATH"], "PORT": str(puerto), **env}
    proceso = subprocess.Popen([sys.executable, "-m", "cassette_relay"], env=env, cwd=RELAY_DIR,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        fin = time.monotonic() + 5
        respuesta = None
        while time.monotonic() < fin and respuesta is None:
            try:
                respuesta = urllib.request.urlopen(f"http://127.0.0.1:{puerto}/salud", timeout=1).read()
            except OSError:
                time.sleep(0.1)
        assert respuesta == b"ok"
    finally:
        proceso.terminate()
        salida, _ = proceso.communicate(timeout=10)
    return puerto, salida


def test_sin_variables_sale_con_error():
    r = subprocess.run([sys.executable, "-m", "cassette_relay"], env={"PATH": os.environ["PATH"]},
                       cwd=RELAY_DIR, capture_output=True, text=True, timeout=10)
    assert r.returncode == 2 and "CODIGO_GRUPO" in r.stderr and "error:" in r.stderr


def test_sin_database_url_avisa_y_usa_memoria():
    puerto, salida = _arrancar({"CODIGO_GRUPO": CODIGO, "ADMIN_PASSWORD": ADMIN})
    assert "sin DATABASE_URL: todo queda en memoria y se pierde al reiniciar" in salida
    assert str(puerto) in salida
    assert CODIGO not in salida and ADMIN not in salida


def test_base_que_no_responde_sale_con_error_sin_mostrar_la_url():
    clave_base = "clave-secreta-de-la-base"
    dsn = f"postgresql://cassette:{clave_base}@127.0.0.1:{_puerto_libre()}/cassette"
    env = {"PATH": os.environ["PATH"], "PORT": str(_puerto_libre()), "CODIGO_GRUPO": CODIGO, "ADMIN_PASSWORD": ADMIN,
           "DATABASE_URL": dsn}
    r = subprocess.run([sys.executable, "-m", "cassette_relay"], env=env, cwd=RELAY_DIR, capture_output=True,
                       text=True, timeout=30)
    assert r.returncode == 1 and "no se pudo conectar a la base" in r.stderr
    assert clave_base not in r.stdout + r.stderr and CODIGO not in r.stderr and ADMIN not in r.stderr


def test_con_database_url_usa_postgres():
    dsn = os.environ.get("CASSETTE_TEST_PG")
    if not dsn:
        pytest.skip("sin CASSETTE_TEST_PG: correr scripts/postgres-de-prueba.sh")
    _, salida = _arrancar({"CODIGO_GRUPO": CODIGO, "ADMIN_PASSWORD": ADMIN, "DATABASE_URL": dsn})
    assert "base de datos conectada" in salida and "sin DATABASE_URL" not in salida
    assert dsn not in salida
