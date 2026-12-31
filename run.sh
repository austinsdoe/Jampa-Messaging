#!/usr/bin/env bash
# Dedicated offline test environment only. Never point at an existing service.
set -euo pipefail
unset PYTHONOPTIMIZE
export PYTHONDONTWRITEBYTECODE=1
umask 077
cd "$(dirname "$0")"
: "${JASMIN_SRC:?Set path to verified Jasmin 0.11.1 source}"
: "${ROOT_PATH:?Set fresh private directory}"
test ! -e state
test ! -e "$ROOT_PATH"
mkdir -p state "$ROOT_PATH"
export PYTHONPATH=$PWD HOME=$ROOT_PATH JAMPA_DB=$PWD/state/guard.db
export RABBITMQ_MNESIA_BASE=$HOME/db RABBITMQ_LOG_BASE=$HOME/log RABBITMQ_CONFIG_FILE=$HOME/rabbitmq.conf RABBITMQ_ENABLED_PLUGINS_FILE=$HOME/enabled_plugins RABBITMQ_PID_FILE=$HOME/rabbit.pid RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS="+S 2:2 -kernel inet_dist_use_interface {127,0,0,1}" ERL_EPMD_ADDRESS=127.0.0.1 RABBITMQ_NODENAME=rabbit@localhost
python - <<'PY'
import socket
for port in [4369,6379,5672,25672,2775,2776,1401,14000,8988,8989,8990,9080]:
 with socket.socket() as s:s.bind(('127.0.0.1',port))
PY
python prep.py
python guard.py
env -u JAMPA_PHASE5 python -m unittest -v
cleanup() {
 for pid in ${worker_pid:-} ${gateway_pid:-} ${carrier_pid:-} ${rabbit_pid:-} ${redis_pid:-} ${epmd_pid:-}; do kill -TERM "$pid" 2>/dev/null || true; done
}
trap cleanup EXIT
epmd -address 127.0.0.1 >state/epmd.log 2>&1 & epmd_pid=$!
redis-server --bind 127.0.0.1 --dir "$HOME" --save "" >state/redis.log 2>&1 & redis_pid=$!
sleep 1
rabbitmq-server >state/rabbit.log 2>&1 & rabbit_pid=$!
python carrier.py >state/carrier.log 2>&1 & carrier_pid=$!
for i in {1..90}; do grep -q 'completed with' state/rabbit.log && break; sleep 1; done
grep -q 'completed with' state/rabbit.log
python recovery.py >state/worker.log 2>&1 & worker_pid=$!
gateway(){
 python -c "import recovery; recovery.recover(startup=True)"
 python -u launch.py --enable-dlr-lookup --enable-dlr-thrower --enable-deliver-thrower >>state/jasmin.log 2>&1 & gateway_pid=$!
 sleep 3
 kill -0 "$gateway_pid"
 python configure.py >state/configure.log
 grep -q 'Successfully added MTRoute' state/configure.log
 sleep 1
}
if [[ "${1:-}" == boundary ]]; then source boundary.sh; python -c "import json; assert all(json.loads(r)['passed'] for r in open('state/tests.jsonl'))"; exit; fi
if [[ "${1:-}" == faults ]]; then gateway; source faults.sh; python -c "import json; assert all(json.loads(r)['passed'] for r in open('state/tests.jsonl'))"; exit; fi
gateway
if [[ "${1:-}" == monitor ]]; then
    python -u -m ops.canary
    exit
fi
if [[ "${1:-}" == core ]]; then
    test -n "${JAMPA_PHASE5:-}"
    python -m core.gateway
    python -c "import json; rows=list(map(json.loads,open('state/tests.jsonl'))); assert rows and all(r['passed'] for r in rows)"
    exit
fi
if [[ "${1:-}" == outage ]]; then
    kill -TERM "$redis_pid"
    wait "$redis_pid"
    redis_pid=
    sleep 2
    python outage_batch.py
    python -c "import json; assert all(json.loads(r)['passed'] for r in open('state/tests.jsonl'))"
    exit
fi
if [[ "${1:-}" == repeated ]]; then source repeated.sh; python -c "import json; assert all(json.loads(r)['passed'] for r in open('state/tests.jsonl'))"; exit; fi
if [[ "${1:-}" == partner ]]; then python partner.py; python -c "import json; assert all(json.loads(r)['passed'] for r in open('state/tests.jsonl'))"; exit; fi
if [[ "${1:-}" == capacity ]]; then python capacity.py; python -c "import json; assert all(json.loads(r)['passed'] for r in open('state/tests.jsonl'))"; exit; fi
if [[ "${1:-}" == soak ]]; then python suite.py load 99995 18000 10; sleep 4; python suite.py verify 99995; python -c "import json; assert all(json.loads(r)['passed'] for r in open('state/tests.jsonl'))"; exit; fi
python suite.py loss
python suite.py check
python suite.py scenarios
python check_wire.py
python extra.py
kill -KILL "$worker_pid"
wait "$worker_pid" || :
worker_pid=
python phase_checks.py pause
python recovery.py >>state/worker.log 2>&1 & worker_pid=$!
python phase_checks.py resume
source restart_test.sh
python phase_checks.py restart
if [[ "${FAULTS:-0}" == 1 ]]; then source faults.sh; fi
python suite.py load 99995 "${COUNT:-18000}" 10
sleep 3
python suite.py verify 99995
python - <<'PY'
import json
rows=list(map(json.loads,open('state/tests.jsonl')))
print(len(rows),'checks')
assert rows and all(r['passed'] for r in rows)
PY
