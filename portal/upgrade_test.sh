#!/usr/bin/env bash
# First argument is a pristine prior phase checkout. Exercise only temporary state.
set -euo pipefail
umask 077
old=$(realpath "${1:?Path to prior phase checkout}")
cd "$(dirname "$0")/.."
export XDG_STATE_HOME=$(mktemp -d /tmp/jampa-upgrade.XXXXXXXX)
export LABPG="$XDG_STATE_HOME/jampa/portal"
running=no
cleanup() {
    if [[ $running == yes ]]; then pg_ctl -D "$LABPG/db" -m fast -w stop >/dev/null; fi
    [[ $XDG_STATE_HOME == /tmp/jampa-upgrade.* ]] && rm -rf -- "$XDG_STATE_HOME"
}
trap cleanup EXIT
(cd "$old"; bash portal/start.sh check) >"$XDG_STATE_HOME/before"
bash portal/start.sh check >"$XDG_STATE_HOME/after"
diff <(grep -E '^(Members|Journal|USD|Oldest)' "$XDG_STATE_HOME/before") <(grep -E '^(Members|Journal|USD|Oldest)' "$XDG_STATE_HOME/after")
echo 'PASS prior phase migration preserves member count, earliest job, journal count and balance'
start_db(){
    pg_ctl -D "$LABPG/db" -l "$LABPG/log" -w start >/dev/null
    running=yes
}
start_db
python - <<'PY'
import json,os,pathlib
from portal.app import app
from portal import developer as d
from portal.api_spec import NOTICE
from core.engine import lab
with lab("school").tx() as c:
    from portal.studio import incoming
    incoming(c,lab("school"),"stop-restart","+231000000002","STOP")
    from portal import risk
    risk.signal(c,"Abuse report")
    c.execute("update protection set daily=32,revision=revision+1")
    token,key=d.issue(c,"Restart",d.SCOPES,"127.0.0.1/32")
headers={"Authorization":"Bearer "+token,"Idempotency-Key":"restart-trial"}
client=app.test_client()
client.post("/v1/subscriptions",headers=headers,json={"url":d.hooks.URL})
qid=client.post("/v1/quotes",headers=headers,json=NOTICE).json["id"]
r=client.post("/v1/messages",headers=headers,json={"quote_id":qid})
assert r.status_code==202
(pathlib.Path(os.environ["LABPG"])/"retry").write_text(json.dumps([headers,qid,r.json]))
PY
pg_ctl -D "$LABPG/db" -w -m fast stop >/dev/null
running=no
bash portal/start.sh check >"$XDG_STATE_HOME/restarted"
start_db
python - <<'PY'
import json,os,pathlib
from portal.app import app
from portal import developer as d
from core.engine import lab,first
headers,qid,result=json.loads((pathlib.Path(os.environ["LABPG"])/"retry").read_text())
r=app.test_client().post("/v1/messages",headers=headers,json={"quote_id":qid})
assert r.status_code==202 and r.json==result
core=lab("school")
with core.tx() as c:
    from portal.studio import incoming
    incoming(c,core,"stop-restart","+231000000002","STOP")
    assert first(c,"select count(*) n from inbox_sms")["n"]==1
    assert first(c,"select bool_and(suppressed) ok from permissions where destination='+231000000002'")["ok"]
    print("PASS STOP persists across restart and replay")
    assert first(c,"select daily=32 and revision=2 ok from protection")["ok"]
    assert first(c,"select count(*) n from safety_cases where rule='Abuse report'")["n"]==1
    print("PASS security policy, history and incident survive database restart")
    assert first(c,"select count(*) n from safety_log where kind='Abuse report'")["n"]==1
    d.tick(c,core)
    assert first(c,"select count(*) n from inbound")["n"]==3
    assert first(c,"select count(*) n from finance_events where kind='invoice'")["n"]==1
    assert first(c,"select count(*) n from api_jobs")["n"]==1
print("PASS PostgreSQL and app restart, same request, one message, one invoice and three unique events")
PY
