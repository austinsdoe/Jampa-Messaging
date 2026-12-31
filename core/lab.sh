#!/usr/bin/env bash
# Private disposable cluster. Never connect to an existing PostgreSQL service.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
unset PYTHONOPTIMIZE
unset PGHOST PGHOSTADDR PGSERVICE PGDATABASE PGUSER PGOPTIONS PGPASSWORD PGPORT
export PYTHONDONTWRITEBYTECODE=1
export LABPG=$(mktemp -d /tmp/jampapg.XXXXXXXX)
export PGHOST=127.0.0.1 PGPORT=15437 PGPASSFILE="$LABPG/pass" PGDATABASE=postgres PGUSER=$(id -un)
trap 'pg_ctl -D "$LABPG/db" -m immediate -w stop >/dev/null 2>&1 || true; rm -rf -- "$LABPG"' EXIT
python -c 'import secrets; print(secrets.token_hex(32))' >"$LABPG/admin"
printf "127.0.0.1:%s:*:%s:%s\n" "$PGPORT" "$PGUSER" "$(cat "$LABPG/admin")" >"$PGPASSFILE"
initdb -D "$LABPG/db" -A scram-sha-256 --pwfile="$LABPG/admin" --no-locale -E UTF8 >/dev/null
cat >>"$LABPG/db/postgresql.conf" <<EOF
listen_addresses = '127.0.0.1'
port = $PGPORT
unix_socket_directories = ''
jit = off
EOF
pg_ctl -D "$LABPG/db" -l "$LABPG/log" -w start || { cat "$LABPG/log"; exit 1; }
psql -X -q -v ON_ERROR_STOP=1 -f core/001.sql
psql -X -q -v ON_ERROR_STOP=1 -f core/002.sql
python -m core.fixture
if [[ ${1:-} == monitor ]]; then
    export JAMPA_PHASE5="$LABPG"
    # Extend only these disposable canary grants. Customer permissions are separate.
    psql -X -v ON_ERROR_STOP=1 -c "update jampa.permissions set valid_until=now()+interval '7 days'; update jampa.routes set valid_until=now()+interval '7 days';"
    bash run.sh monitor
elif [[ ${1:-} == gateway ]];then
    export JAMPA_PHASE5="$LABPG"
    bash run.sh core
elif [[ ${1:-} == stress ]]; then
    python -m core.stress prepare
    pg_ctl -D "$LABPG/db" -m immediate -w stop
    sleep 2
    pg_ctl -D "$LABPG/db" -l "$LABPG/log" -w start
    python -m core.stress restore
    pg_dump -Fc -f "$LABPG/snapshot"
    createdb restored
    pg_restore -e -d restored "$LABPG/snapshot"
    python -m core.stress verify
else
    python -m unittest -v core.spec
fi
