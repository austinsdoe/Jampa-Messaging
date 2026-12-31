#!/bin/bash
# Only the disposable GitHub Actions machine. Never restart an operator's stack.
set -euo pipefail
[[ ${JAMPA_EPHEMERAL_RUNNER:-} =~ ^[0-9]+$ ]]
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
# Exercise a fresh release tag followed by a candidate that cannot start.
# Use copies of the installed package. Never publish these qualification tags.
base=/opt/jampa-pilot
original=$(cat "$base/current/RELEASE")
advance=$(printf 'upgrade-%s' "$original" | git hash-object --stdin)
broken=$(printf 'failure-%s' "$original" | git hash-object --stdin)
for candidate in "$advance" "$broken";do
    dir=$base/releases/$candidate
    cp -a "$base/releases/$original" "$dir"
    echo "$candidate" >"$dir/RELEASE"
done
bash "$base/releases/$advance/ops/control.sh" deploy
test "$(cat "$base/current/RELEASE")" = "$advance"
jampa-pilot status
echo 'PASS versioned deployment on existing state'
# Hold back the web entrypoint for this failed release only.
sed -i '/^  web:$/a\    command: ["false"]\n    restart: "no"' "$base/releases/$broken/ops/compose.yaml"
if bash "$base/releases/$broken/ops/control.sh" deploy;then
    echo 'FAIL unhealthy candidate accepted';exit 1
fi
test "$(cat "$base/current/RELEASE")" = "$advance"
compgen -G "/var/lib/jampa-pilot/failed-$broken-*" >/dev/null
jampa-pilot status
web=$(docker ps -q --filter label=com.docker.compose.project=jampa-pilot --filter label=com.docker.compose.service=web)
test "$before" = "$(docker exec "$web" sha256sum /data/jampa/portal/desk.key)"
echo 'PASS failed candidate automatically rolled back with matching data'
