#!/usr/bin/env bash
# ImmoRadar – inneres Installationsskript, läuft im LXC.
# Versions-Marker: IMMO-RADAR-INNER-VERSION 1
set -Eeuo pipefail

APP_DIR="${APP_DIR:-/opt/immo-radar}"
APP_USER="${APP_USER:-immo-radar}"
APP_PORT="${APP_PORT:-8782}"
SRC_DIR="${SRC_DIR:-/root/immo-radar-src}"
TZ_NAME="${TZ:-Europe/Berlin}"

msg_info() { echo -e " \033[34mℹ\033[0m $*"; }
msg_ok()   { echo -e " \033[32m✓\033[0m $*"; }
msg_error(){ echo -e " \033[31m✗\033[0m $*" >&2; }

on_error() {
  local rc=$1 line=$2
  msg_error "Fehler im Inner-Skript (Exit $rc, Zeile $line): $BASH_COMMAND"
  exit "$rc"
}
trap 'on_error $? $LINENO' ERR

msg_info "Installiere Pakete (Python, Node, sqlite3)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
  python3 python3-venv python3-pip sqlite3 curl ca-certificates \
  nodejs npm >/dev/null

msg_info "Lege Nutzer $APP_USER an"
if ! id "$APP_USER" >/dev/null 2>&1; then
  useradd --system --create-home --home-dir "$APP_DIR" --shell /usr/sbin/nologin "$APP_USER"
fi

msg_info "App-Dateien nach $APP_DIR (DB in data/ bleibt erhalten)"
mkdir -p "$APP_DIR/data"
cp -r "$SRC_DIR"/. "$APP_DIR"/
rm -rf "$APP_DIR/.env"
mkdir -p "$APP_DIR/data"

msg_info "Python-Umgebung"
if [ ! -x "$APP_DIR/venv/bin/python" ]; then
  python3 -m venv "$APP_DIR/venv"
fi
"$APP_DIR/venv/bin/pip" install --quiet --upgrade pip >/dev/null
"$APP_DIR/venv/bin/pip" install --quiet -r "$APP_DIR/requirements.txt"

if [ -f "$APP_DIR/web/package.json" ]; then
  msg_info "Baue Web-Oberfläche (React + Vite)"
  cd "$APP_DIR/web"
  npm ci --silent >/dev/null 2>&1 || npm install --silent >/dev/null
  npm run build --silent >/dev/null
  cd "$APP_DIR"
fi

msg_info "Konfiguration (.env)"
# Kleinanzeigen-Basis-URL kommt aus der Umgebung des Outer-Skripts
# (IMMO_RADAR_KLEINANZEIGEN_BASE_URL), Default: leer = Adapter aus.
cat > "$APP_DIR/.env" <<EOF
IMMO_RADAR_DB=$APP_DIR/data/immo-radar.db
IMMO_RADAR_PORT=$APP_PORT
IMMO_RADAR_HOST=0.0.0.0
IMMO_RADAR_WEB=$APP_DIR/web/dist
IMMO_RADAR_MODE=privat
IMMO_RADAR_KLEINANZEIGEN_BASE_URL=${IMMO_RADAR_KLEINANZEIGEN_BASE_URL:-}
IMMO_RADAR_KLEINANZEIGEN_PAGE_COUNT=${IMMO_RADAR_KLEINANZEIGEN_PAGE_COUNT:-1}
EOF
chmod 600 "$APP_DIR/.env"

msg_info "Berechtigungen"
chown -R "$APP_USER:$APP_USER" "$APP_DIR"

msg_info "Systemd-Einheit"
cp "$APP_DIR/systemd/immo-radar.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable immo-radar.service >/dev/null 2>&1 || true
# Wichtig: restart statt bloßem enable --now (Update würde sonst alten Code behalten).
systemctl restart immo-radar.service >/dev/null 2>&1 || true

msg_info "Warte auf API"
for _ in $(seq 1 40); do
  if curl -fs -m 2 "http://127.0.0.1:$APP_PORT/api/health" >/dev/null 2>&1; then
    msg_ok "API antwortet auf Port $APP_PORT"
    break
  fi
  sleep 1
done

if [ -n "${TZ_NAME:-}" ]; then
  ln -snf "/usr/share/zoneinfo/$TZ_NAME" /etc/localtime 2>/dev/null || true
  echo "$TZ_NAME" > /etc/timezone 2>/dev/null || true
fi

msg_ok "Installation abgeschlossen"
