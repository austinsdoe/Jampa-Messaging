#!/bin/bash
# Sample the installed service. A missed interval invalidates the observation window.
set -euo pipefail
umask 077
seconds=${1:-259200}
interval=${2:-60}
[[ $seconds =~ ^[1-9][0-9]*$ && $interval =~ ^[1-9][0-9]*$ && $interval -le 300 ]]
start=$SECONDS
next=$start
count=0
while true;do
    if ((SECONDS>next+30));then echo "FAIL observation gap";exit 1;fi
    date -u +%FT%TZ
    /usr/local/sbin/jampa-pilot status
    count=$((count+1))
    if ((SECONDS-start>=seconds));then break;fi
    next=$((next+interval))
    if ((next>SECONDS));then sleep "$((next-SECONDS))";fi
done
echo "PASS $count samples over $((SECONDS-start)) seconds"
