# Run only as part of the fresh offline lab. All dependencies are local.
set -e
stop_local() {
    local pid=$1
    kill -TERM "$pid"
    wait "$pid" || :
}
stop_gateway() {
    stop_local "$gateway_pid"
    if test -e "$ROOT_PATH/jasmind.lock"; then mv "$ROOT_PATH/jasmind.lock" "$ROOT_PATH/stale.lock"; fi
}
redis_start() {
    redis-server --bind 127.0.0.1 --dir "$HOME" --save "" >>state/redis.log 2>&1 & redis_pid=$!
    sleep 1
}
python fault_cases.py cache-submit
stop_local "$redis_pid"
sleep 4
python fault_cases.py cache-down
redis_start
sleep 3
python fault_cases.py cache-observe
stop_gateway
gateway
python fault_cases.py queue
stop_gateway
# Graceful broker stop while the gateway is down, then cold broker restore.
if test -s "$HOME/rabbit.pid"; then
    beam_pid=$(cat "$HOME/rabbit.pid")
    [[ "$beam_pid" =~ ^[0-9]+$ ]] && [[ "$beam_pid" -gt 1 ]]
    grep -q beam /proc/"$beam_pid"/comm
    kill -TERM "$beam_pid"
    wait "$rabbit_pid" || :
else
    echo 'Missing isolated broker PID'; exit 1
fi
python fault_cases.py scan
rabbitmq-server >state/broker2.log 2>&1 & rabbit_pid=$!
for i in {1..90};do grep -q 'completed with' state/broker2.log && break;sleep 1;done
grep -q 'completed with' state/broker2.log
gateway
python fault_cases.py restore
