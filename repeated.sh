# Run only inside run.sh on isolated loopback services.
python suite.py load 99994 1000 0
for checkpoint in 200 450 700; do
    python - "$checkpoint" <<'PY'
import sys
from suite import wait, events, check
threshold=int(sys.argv[1])
def count():
    return sum(r.get('dst','').startswith("99994") for r in events())
assert wait(lambda: count()>=threshold,120)
n=count()
check("backlog active at "+str(threshold),n<1000,n)
PY
    kill -KILL "$gateway_pid"
    wait "$gateway_pid" || :
    if test -e "$ROOT_PATH/jasmind.lock"; then mv "$ROOT_PATH/jasmind.lock" "$ROOT_PATH/stale-$checkpoint.lock"; fi
    sleep 1
    gateway
done
python - <<'PY'
from suite import wait, statuses, reconcile, check, guard
assert wait(lambda:sum(d.startswith("99994") and s=="ESME_ROK" for d,s in statuses().items())==1000,180)
reconcile('99994')
with guard.db() as c:
    check("no unresolved records after three terminations",c.execute("select count(*) from attempts where status!='ESME_ROK'").fetchone()[0]==0)
PY
python reconcile.py
