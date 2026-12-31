#!/bin/bash
set -euo pipefail
umask 077
# The gateway volume carries only aggregate status. Recreate disposable data each boot.
export ROOT_PATH=$(mktemp -d /tmp/parent.XXXXXXXX)/runtime
work=$(mktemp -d /tmp/probe.XXXXXXXX)
cp -r ./*.py ./*.sh core ops "$work/"
cd "$work"
rm -f "${GATEWAY_STATUS:-/status/gateway.json}"
exec bash core/lab.sh monitor
