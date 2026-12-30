# Source only from run.sh after the dedicated lab gateway starts.
python suite.py load 99994 1000 0
python - <<'PY'
from suite import wait,events
assert wait(lambda:sum(e.get('dst','').startswith('99994') for e in events())>=80,90)
PY
kill -KILL "$gateway_pid"
wait "$gateway_pid" || :
# Only the disposable lab's lock, after the owning process has been reaped.
if test -e "$ROOT_PATH/jasmind.lock"; then mv "$ROOT_PATH/jasmind.lock" "$ROOT_PATH/stale.lock"; fi
sleep 1
gateway
python - <<'PY'
from suite import wait,statuses,reconcile
wait(lambda:sum(k.startswith('99994') and v=='ESME_ROK' for k,v in statuses().items())==1000,180)
import time;time.sleep(1)
reconcile('99994')
PY
python reconcile.py
python check_privacy.py
