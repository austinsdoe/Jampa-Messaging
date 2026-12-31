#!/bin/bash
# Dedicated Ubuntu 24.04 VM. Run with sudo.
set -Eeuo pipefail
umask 077
[[ $EUID == 0 && $(hostname -s) == jampa-msg-srv01 ]] || {
  echo "Use sudo on jampa-msg-srv01 only"; exit 1; }
. /etc/os-release
[[ $ID == ubuntu && $VERSION_ID == 24.04 && $(uname -m) == x86_64 ]] || {
  echo "Requires Ubuntu Server 24.04 AMD64"; exit 1; }
unit=jampa-phase12
log=/var/log/jampa-phase12.log
if systemctl is-active --quiet "$unit"; then
  echo "Deployment already running. Reconnecting to its log."
else
  worker=$(mktemp /run/jampa-phase12.XXXXXXXX)
  cat >"$worker" <<'JAMPA_WORKER'
#!/bin/bash
set -Eeuo pipefail
umask 077
rm -f -- "$0"
export DEBIAN_FRONTEND=noninteractive GIT_TERMINAL_PROMPT=0
rev=22259d7dff5530b6a56db59bf58bac19eab9b145
echo "Preparing Jampa Messaging $rev"
apt-get update
apt-get install -y git ca-certificates
work=$(mktemp -d /var/tmp/jampa-source.XXXXXXXX)
git -C "$work" init -q
git -C "$work" fetch --depth=1 https://github.com/austinsdoe/Jampa-Messaging.git "$rev"
git -C "$work" checkout -q --detach "$rev"
cd "$work" || exit 1
test "$(git rev-parse HEAD)" = "$rev"
sha256sum --quiet -c SHA256SUMS
bash ops/phase12.sh
cd /
rm -rf -- "$work"
if ! systemctl is-active --quiet jampa-soak; then
  systemd-run --unit=jampa-soak --collect --service-type=exec \
    /bin/bash /opt/jampa-pilot/current/ops/observe.sh 259200 60
fi
echo "DEPLOYMENT VERIFIED - 72-hour observation running"
JAMPA_WORKER
  systemd-run --unit="$unit" --collect --service-type=exec \
    -p "StandardOutput=truncate:$log" -p StandardError=inherit -p UMask=0077 \
    /bin/bash "$worker"
fi
pid=$(systemctl show -p MainPID --value "$unit" 2>/dev/null || true)
if [[ $pid =~ ^[1-9][0-9]*$ ]]; then
  tail -n +1 -f --pid="$pid" "$log"
else
  tail -n 40 "$log"
fi
grep -q '^DEPLOYMENT VERIFIED' "$log" || {
  echo "Check $log and journalctl -u $unit"; exit 1; }
