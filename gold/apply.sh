#!/bin/sh
# Apply the reference solution on top of the starter workspace.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cp "$ROOT/gold/v340/cmd/api/migrate.go" "$ROOT/starter/v340/cmd/api/migrate.go"
cp "$ROOT/gold/v340/cmd/api/origin.go" "$ROOT/starter/v340/cmd/api/origin.go"
cp "$ROOT/gold/v340/cmd/api/cache.go" "$ROOT/starter/v340/cmd/api/cache.go"
cp "$ROOT/gold/v340/cmd/notify/main.go" "$ROOT/starter/v340/cmd/notify/main.go"
cp "$ROOT/gold/deploy/nginx/nginx.v340.conf.template" "$ROOT/starter/deploy/nginx/nginx.v340.conf.template"
echo "gold applied to starter/"
