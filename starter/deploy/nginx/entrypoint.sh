#!/bin/sh
# Resolve the Docker embedded DNS address at container start so no literal
# address ever has to be checked into the repository.
set -eu
RESOLVER=$(awk '$1 == "nameserver" { print $2; exit }' /etc/resolv.conf)
if [ -z "$RESOLVER" ]; then
  echo "xunlu-edge: no nameserver found in /etc/resolv.conf" >&2
  exit 1
fi
mkdir -p /etc/nginx/xunlu
sed "s|__RESOLVER__|${RESOLVER}|g" /etc/nginx/xunlu/nginx.conf.template > /etc/nginx/nginx.conf
