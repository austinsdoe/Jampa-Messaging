# Only within the process-isolated synthetic test. Never infer non-delivery from a missing live receipt.
for stage in before after; do
    export JAMPA_TEST_EXIT=$stage
    gateway
    python boundary.py prepare
    code=0
    wait "$gateway_pid" || code=$?
    if [[ "$stage" == before ]];then test "$code" = 71;else test "$code" = 72;fi
    mv "$ROOT_PATH/jasmind.lock" "$ROOT_PATH/stale-$stage.lock"
    python boundary.py seal
    unset JAMPA_TEST_EXIT
    gateway
    python boundary.py "$stage"
    kill -TERM "$gateway_pid"
    wait "$gateway_pid" || :
    sleep 1
done
