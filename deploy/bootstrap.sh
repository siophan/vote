#!/usr/bin/env bash
# First-time server setup. Run once, as root, on the server, naming its domain:
#   ssh root@106.14.112.40 bash -s -- linghuali.hemogundam.com < deploy/bootstrap.sh
# Creates the service user `vote`, its directories, uv + Python 3.12 for that user, the Postgres
# role and database `linghuali`, and /www/wwwroot/vote/.env with fresh secrets. Safe to run again.
set -euo pipefail

DOMAIN=${1:?usage: bootstrap.sh <domain>}
BASE=/www/wwwroot/vote
USER_NAME=vote
DB_NAME=linghuali
UV="$BASE/.local/bin/uv"
# The BT panel installs PostgreSQL under /www/server/pgsql and the PGDG packages under
# /usr/pgsql-<major>, both off the PATH.
PSQL=$(ls /www/server/pgsql/bin/psql /usr/pgsql-*/bin/psql 2>/dev/null | head -1 || true)
PSQL=${PSQL:-psql}

if ! id -u "$USER_NAME" >/dev/null 2>&1; then
  useradd --system --create-home --home-dir "$BASE" --shell /usr/sbin/nologin "$USER_NAME"
fi
# uploads/ lives outside the code tree so releases (rsync --delete) never touch it.
mkdir -p "$BASE/app" "$BASE/uploads"
chown -R "$USER_NAME:$USER_NAME" "$BASE"
chmod 750 "$BASE"
cd "$BASE"

# GitHub is unreachable from the Aliyun mainland host: copy the uv binary to $UV beforehand
# (see docs/deploy/vote-server.md) and fetch Python from a mirror.
if [ ! -x "$UV" ]; then
  curl -LsSf https://astral.sh/uv/install.sh | sudo -u "$USER_NAME" env HOME="$BASE" sh
fi
sudo -u "$USER_NAME" env HOME="$BASE" \
  UV_PYTHON_INSTALL_MIRROR="${UV_PYTHON_INSTALL_MIRROR:-https://registry.npmmirror.com/-/binary/python-build-standalone}" \
  "$UV" python install 3.12

if [ ! -f "$BASE/.env" ]; then
  umask 077
  DB_PASSWORD=$(openssl rand -hex 24)
  (cd /tmp && sudo -u postgres "$PSQL" -v ON_ERROR_STOP=1 \
    -c "create role $USER_NAME login password '$DB_PASSWORD'" \
    -c "create database $DB_NAME owner $USER_NAME")
  cat > "$BASE/.env" <<ENV
DATABASE_URL=postgresql+psycopg://$USER_NAME:$DB_PASSWORD@127.0.0.1:5432/$DB_NAME
JWT_SECRET=$(openssl rand -hex 32)
# Never change once set; when moving an existing database here, copy the old value instead.
DELETED_ID_KEY=$(openssl rand -hex 32)
JWT_EXPIRE_DAYS=30
WECHAT_APPID=wx934103463fee505b
# From the mini-program admin console (开发管理 → 开发设置). Login fails until it is set.
WECHAT_SECRET=
WECHAT_MOCK_LOGIN=false
ASSET_BASE_URL=https://$DOMAIN/static/assets/
UPLOAD_BASE_URL=https://$DOMAIN/static/uploads/
CORS_ORIGINS=*
ENV
  chown "$USER_NAME:$USER_NAME" "$BASE/.env"
  chmod 600 "$BASE/.env"
  echo "wrote $BASE/.env: fill in WECHAT_SECRET"
fi

echo "bootstrap done. Next: deploy/deploy.sh from the development machine."
