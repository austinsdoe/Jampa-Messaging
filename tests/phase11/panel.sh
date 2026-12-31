#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
umask 077
: "${GATEWAY_STATUS:?Point to a running disposable gateway heartbeat}"
export SCREENSHOT="${SCREENSHOT:-$(mktemp /tmp/jampa-dashboard.XXXXXXXX.png)}"
export CHROMIUM="${CHROMIUM:-/usr/bin/chromium}"
tmp=$(mktemp -d /tmp/pilot11.XXXXXXXX)
export JAMPA_TLS=$tmp/tls XDG_STATE_HOME=$tmp/current
export LABPG=$XDG_STATE_HOME/jampa/portal
bash ops/cert.sh "$JAMPA_TLS"
age-keygen -o "$tmp/key" 2>/dev/null
bash portal/start.sh pilot >"$tmp/web.log" 2>&1 & pid=$!
trap 'kill -TERM "$pid" 2>/dev/null || :; wait "$pid" || :; rm -rf "$tmp"' EXIT
for _ in {1..50};do curl --cacert "$JAMPA_TLS/server.crt" -sf https://127.0.0.1:8443/ready >/dev/null && break; sleep 1;done
python -m ops.recovery backup "$(age-keygen -y "$tmp/key")" >"$tmp/snapshot.age"
python -m ops.recovery stamp
PYTHONPATH=$PWD python tests/phase11/panel.py
worker=$(pgrep -P "$pid" -f ops.supervise)
scheduler=$(pgrep -P "$worker" -f ops.tick)
kill -TERM "$scheduler"
if wait "$pid";then exit 1;fi
grep -q 'required service exited' "$tmp/web.log"
echo 'PASS scheduler failure propagates to service supervisor'
bash portal/start.sh check >"$tmp/check.log"
grep -q 'Oldest message ID' "$tmp/check.log"
echo 'PASS database restart after supervisor failure'
