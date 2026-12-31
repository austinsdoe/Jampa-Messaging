#!/bin/bash
# Integration drill on a disposable local pilot. No operator traffic.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
export PYTHONDONTWRITEBYTECODE=1
tmp=$(mktemp -d /tmp/jampa11.XXXXXXXX)
export JAMPA_TLS=$tmp/tls XDG_STATE_HOME=$tmp/current GATEWAY_STATUS=$tmp/gateway.json
export LABPG=$XDG_STATE_HOME/jampa/portal
service=
stop(){
    if [[ -n "$service" ]];then
        kill -TERM "$service" 2>/dev/null || true
        wait "$service" || true
        service=
    fi
}
cleanup(){ stop; rm -rf -- "$tmp"; }
trap cleanup EXIT
start(){
    bash portal/start.sh pilot >"$tmp/service" 2>&1 & service=$!
    for _ in {1..60}; do
        if curl -fs --cacert "$JAMPA_TLS/server.crt" https://127.0.0.1:8443/ready | grep -q true;then return;fi
        kill -0 "$service" 2>/dev/null || break
        sleep 1
    done
    tail -15 "$tmp/service"; exit 1
}
bash ops/cert.sh "$JAMPA_TLS"
age-keygen -o "$tmp/key" 2>/dev/null
recipient=$(age-keygen -y "$tmp/key")
start
echo 'PASS verified private TLS, PostgreSQL, Gunicorn, Nginx and scheduler'
python -m ops.validation
python -m ops.recovery backup "$recipient" >"$tmp/snapshot.age"
python -m ops.recovery stamp
echo 'PASS encrypted online backup and PostgreSQL manifest verification'
curl -fs --cacert "$JAMPA_TLS/server.crt" https://127.0.0.1:8443/ready | grep -q true
stop
head -c 4000 "$tmp/snapshot.age" >"$tmp/broken.age"
if age -d -i "$tmp/key" "$tmp/broken.age" 2>/dev/null | XDG_STATE_HOME=$tmp/bad python -m ops.recovery restore >/dev/null 2>&1; then exit 1;fi
test ! -e "$tmp/bad/jampa/portal"
echo 'PASS truncated archive rejected without publishing state'
export XDG_STATE_HOME=$tmp/restored
age -d -i "$tmp/key" "$tmp/snapshot.age" | python -m ops.recovery restore
export LABPG=$XDG_STATE_HOME/jampa/portal
if age -d -i "$tmp/key" "$tmp/snapshot.age" 2>/dev/null | python -m ops.recovery restore >/dev/null 2>&1;then exit 1;fi
echo 'PASS existing restore destination protected'
start
python -m ops.validation restored
echo 'PASS restored HTTPS sign-in, ledger continuity and session invalidation'
stop
if grep -q 'SyntheticPrivateQuery' "$tmp/service";then exit 1;fi
echo 'PASS HTTP access log excludes request query'
