#!/bin/bash
# Root-owned, single-host service. Only operate on the Jampa pilot project.
set -Eeuo pipefail
umask 077
[[ $EUID == 0 ]] || { echo "Run through sudo"; exit 1; }
cd "$(dirname "$(realpath "$0")")/.."
export PILOT_ROOT=/var/lib/jampa-pilot
RELEASE=$(cat RELEASE)
export RELEASE
[[ "$RELEASE" =~ ^[0-9a-f]{40}$ ]]
unset DOCKER_CONTEXT DOCKER_HOST COMPOSE_FILE COMPOSE_PROJECT_NAME
export DOCKER_HOST=unix:///var/run/docker.sock
base=/opt/jampa-pilot
store=/var/backups/jampa-pilot
root=$PILOT_ROOT
exec 9>/run/lock/jampa-pilot.lock
flock -w 120 9
dc(){ docker compose --project-name jampa-pilot -f ops/compose.yaml "$@"; }
web(){ dc exec -T web "$@"; }
ready(){ curl --noproxy '*' -fsS --cacert "$root/tls/server.crt" --max-time 8 https://127.0.0.1:8443/ready | grep -q true; }
start(){
    dc up --pull never --no-build --wait --wait-timeout 210 || return 1
    ready || return 1
    dc exec -T gateway python -m ops.status gateway || return 1
}
backup(){
    local target
    target="$store/$(date -u +%Y%m%dT%H%M%S%N)-$RELEASE.age"
    local tmp="$target.tmp"
    web python -m ops.recovery backup "$(cat "$base/recipient")" >"$tmp" || { rm -f "$tmp"; return 1; }
    test -s "$tmp"
    mv "$tmp" "$target"
    (cd "$store"; sha256sum "$(basename "$target")" >"$target.sha256")
    web python -m ops.recovery stamp
    echo "$target"
}
switch_release(){
    ln -s "$base/releases/$1" "$base/.next-$$"
    mv -Tf "$base/.next-$$" "$base/current"
}
check(){
    ready && web python -m ops.status report && dc exec -T gateway python -m ops.status gateway &&
        openssl x509 -in "$root/tls/server.crt" -noout -checkend 604800
}
recover(){
    local archive=$1 identity=$2 digest=$3
    [[ -f "$archive" && -f "$identity" && "$digest" =~ ^[a-f0-9]{64}$ ]]
    [[ $(sha256sum "$archive"|cut -c1-64) == "$digest" ]]
    candidate=$(mktemp -d "$root/drill.XXXXXXXX")
    chown 10001:10001 "$candidate"
    age -d -i "$identity" "$archive" | docker run --rm -i --network none --read-only --cap-drop ALL --security-opt=no-new-privileges --tmpfs /tmp \
        -v "$candidate:/data" "jampa-pilot-web:$RELEASE" python -m ops.recovery restore
    test -f "$candidate/jampa/portal/portal-6"
}
case "${1:-status}" in
    status) dc ps; check ;;
    login) [[ ${2:-owner} =~ ^[a-z]+$ ]]; web python -m portal.codes /data/jampa/portal "${2:-owner}" ;;
    backup) backup ;;
    logs) dc logs --tail=100 --timestamps ;;
    monitor)
        # Do not cycle healthy services because of disk pressure or an overdue backup.
        for service in gateway web;do
            id=$(dc ps -aq "$service")
            if [[ -n $id && $(docker inspect -f '{{.State.Health.Status}}' "$id") == unhealthy ]];then
                logger -p daemon.warning -t jampa-pilot "Restarting unhealthy $service"
                dc restart "$service"
            fi
        done
        if ! check;then
            logger -p daemon.err -t jampa-pilot 'Service, storage, certificate, backup or route probe needs attention'
            exit 1
        fi ;;
    start) start ;;
    stop) dc stop ;;
    drill|restore)
        recover "${2:?archive}" "${3:?age identity}" "${4:?trusted SHA256}"
        if [[ $1 == drill ]];then
            rm -rf -- "$candidate"; echo 'PASS isolated recovery drill'; exit 0
        fi
        [[ ${5:-} == REPLACE-PILOT ]] || { echo "Restored to isolated $candidate only"; exit 1; }
        dc down
        saved="$root/pre-restore-$(date +%s)"
        mv "$root/data" "$saved"
        if mv "$candidate" "$root/data" && start; then
            echo "Prior data retained at $saved"
            backup
        else
            dc down
            if [[ -d $root/data ]];then mv "$root/data" "$root/failed-restore-$(date +%s)";fi
            mv "$saved" "$root/data"
            start
            exit 1
        fi ;;
    deploy)
        dc config -q
        if [[ -f "$base/current/RELEASE" ]];then
            old=$(cat "$base/current/RELEASE")
            if [[ "$old" == "$RELEASE" ]];then start;exit 0;fi
        fi
        dc build
        if [[ -n ${old:-} ]];then
            backup
            dc down
            prev="$root/before-$old-$(date +%s)"
            cp -a --reflink=auto "$root/data" "$prev" || { RELEASE="$old" start;exit 1; }
        fi
        if ! start; then
            dc down
            if [[ -n ${old:-} ]];then
                mv "$root/data" "$root/failed-$RELEASE-$(date +%s)"
                mv "$prev" "$root/data"
                export RELEASE="$old"
                cd "$base/current"
                start
            fi
            exit 1
        fi
        switch_release "$RELEASE"
        backup
        check ;;
    *) echo 'Expected status, login, backup, logs, monitor, start, stop, drill, restore or deploy'; exit 2 ;;
esac
