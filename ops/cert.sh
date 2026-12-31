#!/bin/bash
set -euo pipefail
umask 077
dir=${1:?private TLS directory}
mkdir -p "$dir"
if [[ ! -e "$dir/server.crt" && ! -e "$dir/server.key" ]]; then
    openssl req -newkey rsa:3072 -nodes -x509 -days 90 -subj /CN=localhost \
      -addext 'subjectAltName=DNS:localhost,IP:127.0.0.1' -addext 'extendedKeyUsage=serverAuth' \
      -keyout "$dir/server.key" -out "$dir/server.crt" 2>/dev/null
fi
openssl x509 -in "$dir/server.crt" -checkend 86400 -noout
openssl verify -CAfile "$dir/server.crt" -verify_hostname localhost "$dir/server.crt"
diff <(openssl pkey -in "$dir/server.key" -pubout) <(openssl x509 -in "$dir/server.crt" -pubkey -noout)
