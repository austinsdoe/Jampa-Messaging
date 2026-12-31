#!/usr/bin/env bash
# Loopback lab. Neither this script nor the portal configures external services.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
unset PYTHONOPTIMIZE PGHOST PGHOSTADDR PGSERVICE PGDATABASE PGUSER PGOPTIONS PGPASSWORD PGPORT
export PYTHONDONTWRITEBYTECODE=1
mode=${1:-serve}
case "$mode" in serve|test|browser|check) ;; *) exit 2;; esac
export PGHOST=127.0.0.1 PGPORT=15437 PGDATABASE=postgres PGUSER=$(id -un)
temp=$(mktemp -d /tmp/jampapg.XXXXXXXX)
export LABPG=$temp
running=0
cleanup(){
    if [[ "$running" == 1 ]]; then pg_ctl -D "$LABPG/db" -m fast -w stop >/dev/null; fi
    if [[ "$temp" == /tmp/jampapg.* && -d "$temp" ]]; then rm -rf -- "$temp"; fi
}
trap cleanup EXIT
start(){
    pg_ctl -D "$LABPG/db" -l "$LABPG/log" -w start
    running=1
}
persist=0
if [[ "$mode" == serve || "$mode" == check ]]; then
    persist=1
    base=${XDG_STATE_HOME:-$HOME/.local/state}/jampa
    mkdir -p "$base"
    exec 8>"$base/portal.lock"
    flock -n 8 || { echo "Portal is already running"; exit 1; }
    if [[ -e "$base/portal" ]]; then
        test -f "$base/portal/portal-6"
        export LABPG="$base/portal"
    fi
fi
if [[ "$LABPG" == "$temp" ]];then
    export PGPASSFILE="$LABPG/pass"
    python -c 'import secrets; print(secrets.token_hex(32))' >"$LABPG/admin"
    printf "127.0.0.1:%s:*:%s:%s\n" "$PGPORT" "$PGUSER" "$(cat "$LABPG/admin")" >"$PGPASSFILE"
    initdb -D "$LABPG/db" -A scram-sha-256 --pwfile="$LABPG/admin" --no-locale -E UTF8 >/dev/null
    printf "listen_addresses='127.0.0.1'\nport=15437\nunix_socket_directories=''\njit=off\n" >>"$LABPG/db/postgresql.conf"
    start
    for file in core/001.sql core/002.sql; do psql -X -q -v ON_ERROR_STOP=1 -f "$file"; done
    python -m core.fixture
    python -m portal.store
    if [[ "$persist" == 1 ]];then
        pg_ctl -D "$LABPG/db" -m fast -w stop
        running=0
        touch "$LABPG/portal-6"
        mv -T "$LABPG" "$base/portal"
        export LABPG="$base/portal"
    fi
fi
if [[ "$persist" == 1 ]];then start;fi
if [[ "$mode" != test ]];then unset PGUSER PGPASSFILE;fi
case "$mode" in
serve) printf 'Local simulation. In another terminal run python -m portal.codes %q owner\n' "$LABPG"; python -m portal.app ;;
check) python -c 'from portal.store import identity,first,lab
with identity() as c:print("Members",first(c,"select count(*) n from members")["n"])
with lab("school").tx() as c:print("Oldest message ID",first(c,"select id from messages order by created,id")["id"])' ;;
test) python -m unittest -v portal.spec ;;
browser) python -m portal.browser ;;
esac
