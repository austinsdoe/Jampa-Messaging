#!/bin/bash
# Run from a reviewed, clean Git checkout on a dedicated Ubuntu pilot VM.
set -Eeuo pipefail
umask 077
cd "$(dirname "$0")/.."
[[ $EUID == 0 ]] || { echo 'Use sudo bash ops/install.sh'; exit 1; }
. /etc/os-release
[[ "$ID" == ubuntu && "$VERSION_ID" == 24.04 && $(uname -m) == x86_64 ]]
export DEBIAN_FRONTEND=noninteractive
unset DOCKER_HOST DOCKER_CONTEXT
git_here(){ git --no-optional-locks -c safe.directory="$PWD" "$@"; }
test -z "$(git_here status --porcelain)"
release=$(git_here rev-parse HEAD)
base=/opt/jampa-pilot
root=/var/lib/jampa-pilot
store=/var/backups/jampa-pilot
if [[ ! -e $base/current ]];then
    if ss -Hlnt 'sport = :8443' | grep -q .;then echo 'Port 8443 is occupied';exit 1;fi
fi
apt-get update
apt-get install -y age openssl ca-certificates curl
if ! command -v docker >/dev/null;then apt-get install -y docker.io docker-compose-v2;fi
if ! docker compose version >/dev/null;then apt-get install -y docker-compose-v2;fi
systemctl enable --now docker
docker compose version
install -d -m 700 "$base" "$base/releases" "$root" "$store"
install -d -o 10001 -g 10001 -m 700 "$root/data" "$root/status" "$root/tls"
if [[ ! -e $base/recipient ]];then
    if [[ -n ${1:-} ]];then
        grep -Ex 'age1[a-z0-9]{58}' "$1" >"$base/recipient.tmp"
    else
        if [[ ! -e "$base/identity" ]];then age-keygen -o "$base/identity";fi
        age-keygen -y "$base/identity" >"$base/recipient.tmp"
    fi
    mv "$base/recipient.tmp" "$base/recipient"
fi
if [[ -f $base/identity ]];then echo 'Store /opt/jampa-pilot/identity securely off-host before relying on backups.';fi
if [[ ! -d "$base/releases/$release" ]];then
    stage=$(mktemp -d "$base/releases/new.XXXXXXXX")
    git_here archive HEAD | tar -x -C "$stage"
    (cd "$stage"; sha256sum -c --quiet SHA256SUMS)
    echo "$release" >"$stage/RELEASE"
    mv "$stage" "$base/releases/$release"
fi
cd "$base/releases/$release"
bash ops/cert.sh "$root/tls"
chown 10001:10001 "$root/tls/server."{crt,key}
bash ops/control.sh deploy
ln -sfn "$base/current/ops/control.sh" /usr/local/sbin/jampa-pilot
for task in monitor backup; do
    if [[ $task == monitor ]];then period=2min;else period=12h;fi
    cat >"/etc/systemd/system/jampa-$task.service" <<EOF
[Unit]
Description=Jampa private pilot $task
After=docker.service
Requires=docker.service
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/jampa-pilot $task
UMask=0077
TimeoutStartSec=30min
EOF
    cat >"/etc/systemd/system/jampa-$task.timer" <<EOF
[Unit]
Description=Run Jampa $task
[Timer]
OnBootSec=5min
OnUnitActiveSec=$period
[Install]
WantedBy=timers.target
EOF
done
systemctl daemon-reload
systemctl enable --now jampa-monitor.timer jampa-backup.timer
echo 'Pilot installed. Use sudo jampa-pilot status and sudo jampa-pilot login owner.'
