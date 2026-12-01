#!/usr/bin/env bash
# Manage operator console accounts on the server; the password is typed at a hidden prompt.
#   deploy/admin-cli.sh create admin --name 管理员
#   deploy/admin-cli.sh reset-password admin      (also re-enables and unlocks it)
#   deploy/admin-cli.sh list
# Host: $DEPLOY_HOST (default ubuntu@18.162.184.136).
set -euo pipefail
BASE=/www/wwwroot/vote

if [ "${1:-}" = "--on-server" ]; then
  shift
  set -a; . "$BASE/.env"; set +a
  cd "$BASE/app"
  exec .venv/bin/python -m app.admin_cli "$@"
fi

HOST=${DEPLOY_HOST:-ubuntu@18.162.184.136}
args=()
for a in "$@"; do args+=("$(printf '%q' "$a")"); done
exec ssh -t "$HOST" sudo -u vote bash "$BASE/app/deploy/admin-cli.sh" --on-server "${args[@]}"
