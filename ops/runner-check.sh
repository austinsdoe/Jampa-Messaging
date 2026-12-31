#!/bin/bash
# Only the disposable GitHub Actions machine. Never restart an operator's stack.
set -euo pipefail
test -d /home/runner/work
test -x /usr/local/sbin/jampa-pilot
cd /var/backups/jampa-pilot
archive=$(ls -t -- *.age | head -1)
sha256sum -c "$archive.sha256"
jampa-pilot drill "$PWD/$archive" /opt/jampa-pilot/identity "$(cut -d' ' -f1 "$archive.sha256")"
web=$(docker ps -q --filter label=com.docker.compose.project=jampa-pilot --filter label=com.docker.compose.service=web)
test -n "$web"
before=$(docker exec "$web" sha256sum /data/jampa/portal/desk.key)
docker restart "$web"
for _ in {1..60}; do
    if jampa-pilot status >/dev/null 2>&1;then break;fi
    sleep 2
done
jampa-pilot status
test "$before" = "$(docker exec "$web" sha256sum /data/jampa/portal/desk.key)"
echo 'PASS Docker restart preserves private state'
bash /opt/jampa-pilot/current/ops/observe.sh 60 15
