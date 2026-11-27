#!/usr/bin/env bash
# Levanta (o reusa) un Postgres descartable para los tests del almacén del relay y muestra su DSN.
# Uso: CASSETTE_TEST_PG="$(scripts/postgres-de-prueba.sh)" .venv/bin/pytest relay/tests/test_relay_almacen.py
# Solo toca el contenedor `cassette-pg-test`; escucha únicamente en 127.0.0.1:55432.
set -euo pipefail

nombre=cassette-pg-test
puerto=55432
dsn="postgresql://cassette:cassette@127.0.0.1:$puerto/cassette"

estado="$(docker inspect -f '{{.State.Status}}' "$nombre" 2>/dev/null || true)"
case "$estado" in
    running) ;;
    "") docker run -d --name "$nombre" -p "127.0.0.1:$puerto:5432" \
            -e POSTGRES_USER=cassette -e POSTGRES_PASSWORD=cassette -e POSTGRES_DB=cassette \
            postgres:16-alpine >/dev/null ;;
    *) docker start "$nombre" >/dev/null ;;
esac

# la imagen reinicia el servidor una vez al inicializar, así que se pide una consulta real por TCP
# (por el puerto publicado) y no solo pg_isready por el socket
for _ in $(seq 1 60); do
    if docker exec "$nombre" psql -h 127.0.0.1 -U cassette -d cassette -tAc 'select 1' >/dev/null 2>&1; then
        echo "$dsn"
        exit 0
    fi
    sleep 1
done
echo "Postgres de prueba no respondió en 60 s (docker logs $nombre)." >&2
exit 1
