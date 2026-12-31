#!/bin/bash
# Run as root from a fresh, pinned checkout on the dedicated pilot guest.
set -Eeuo pipefail
set +x
umask 077
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
unset DOCKER_HOST DOCKER_CONTEXT COMPOSE_FILE COMPOSE_PROJECT_NAME
export DOCKER_HOST=unix:///var/run/docker.sock
cd "$(dirname "$(realpath "$0")")/.."
fail(){ echo "STOP $*" >&2; exit 1; }
trap 'echo "PHASE12 FAILED at line $LINENO. Review the private deployment log." >&2' ERR
[[ $EUID == 0 ]] || fail 'Use sudo.'
exec 8>/run/lock/jampa-phase12.lock
flock -n 8 || fail 'Another Phase 12 run is active.'
. /etc/os-release
[[ $ID == ubuntu && $VERSION_ID == 24.04 && $(uname -m) == x86_64 ]] || fail 'Requires Ubuntu 24.04 x86-64.'
if [[ $(hostname -s) != jampa-msg-srv01 ]];then
    [[ ${JAMPA_EPHEMERAL_RUNNER:-} =~ ^[0-9]+$ && -d /home/runner/work ]] || fail 'Wrong host. Use jampa-msg-srv01.'
fi
rev=$(git --no-optional-locks -c safe.directory="$PWD" rev-parse HEAD)
[[ "$rev" =~ ^[a-f0-9]{40}$ ]] || fail 'Invalid checkout.'
echo "[10%] Verified host and checkout $rev"
sha256sum --quiet -c SHA256SUMS
[[ -z $(git --no-optional-locks -c safe.directory="$PWD" status --porcelain) ]] || fail 'Working tree changed.'
df -h / /var
free -h
[[ $(df -Pk /var | awk 'END{print $4}') -gt 12582912 ]] || fail 'Need at least 12 GiB free under /var.'
if [[ -f /opt/jampa-pilot/current/RELEASE ]]; then
    [[ $(cat /opt/jampa-pilot/current/RELEASE) == "$rev" ]] || fail 'A different release is installed. Use the reviewed upgrade procedure.'
elif [[ -d /var/lib/jampa-pilot/data/jampa/portal ]];then
    fail 'Unregistered state present. Preserve it for recovery.'
fi
echo '[20%] Installing the private pilot and building service images'
bash ops/install.sh
[[ "$(cat /opt/jampa-pilot/current/RELEASE)" == "$rev" ]]
pilot=/usr/local/sbin/jampa-pilot
echo '[45%] Checking containers, loopback publishing and HTTPS'
"$pilot" status
dc(){ PILOT_ROOT=/var/lib/jampa-pilot RELEASE="$rev" docker compose -p jampa-pilot -f ops/compose.yaml "$@"; }
web=$(dc ps -q web)
gateway=$(dc ps -q gateway)
[[ $(docker port "$web" 8443/tcp) == 127.0.0.1:8443 ]]
[[ $(docker inspect -f '{{.HostConfig.NetworkMode}}' "$gateway") == none ]]
[[ -z $(docker port "$gateway") ]]
for id in "$web" "$gateway";do
    [[ $(docker inspect -f '{{.State.Health.Status}}' "$id") == healthy ]]
done
cert=/var/lib/jampa-pilot/tls/server.crt
https(){ curl -fsS --noproxy '*' --max-time 15 --cacert "$cert" "https://127.0.0.1:8443/$1"; }
https ready | grep -q '"ready":true'
login=$(https login)
[[ $login == *'name="otp"'* && $login == *'name="password"'* ]]
echo 'PASS HTTPS, authenticator form and loopback-only publishing'
echo '[55%] Testing domestic, international and inbound simulator routes'
dc exec -T gateway python -m ops.status gateway
docker run --rm --network none --read-only --cap-drop ALL --security-opt=no-new-privileges --tmpfs /tmp:size=768m,mode=1777 \
    "jampa-pilot-gateway:$rev" bash -ec '
        dir=$(mktemp -d)
        export ROOT_PATH="$dir/runtime"
        cp -r ./*.py ./*.sh core ops "$dir/"
        cd "$dir"
        bash core/lab.sh gateway'
echo '[70%] Isolated portal, developer API, wallet, security and campaign regression'
docker run --rm --network none --read-only --cap-drop ALL --security-opt=no-new-privileges --tmpfs /tmp:size=768m,mode=1777 \
    "jampa-pilot-web:$rev" bash -ec '
        for mode in test api finance security campaign volume;do
            echo "Testing $mode"
            bash portal/start.sh "$mode"
        done'
echo '[90%] Checking backup, restoration and scheduled tasks'
archive=$("$pilot" backup | tail -n 1)
[[ -s "$archive" && -s "$archive.sha256" ]]
(cd /var/backups/jampa-pilot; sha256sum -c "$archive.sha256")
identity=/opt/jampa-pilot/identity
if [[ -s "$identity" ]];then
    "$pilot" drill "$archive" "$identity" "$(cut -d' ' -f1 "$archive.sha256")"
else
    fail 'External backup identity required for the isolated recovery drill.'
fi
for name in monitor backup;do
    systemctl is-active --quiet "jampa-$name.timer"
    systemctl is-enabled --quiet "jampa-$name.timer"
done
"$pilot" status
echo "PHASE12 PASS | $rev | synthetic traffic only"
echo 'Keep the recovery key separate from the encrypted backup.'
openssl x509 -in "$cert" -noout -fingerprint -sha256 -dates
echo 'Use sudo jampa-pilot login owner or sudo jampa-pilot login admin privately.'
