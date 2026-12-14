#!/usr/bin/env bash
# =============================================================================
#  🏠 ImmoRadar – One-Click-Installer (Proxmox VE)
#  https://github.com/HatchetMan111/ImmoRadarServer
#
#  Immobilien-Metasuche (wie ImmoMetrica, aber selbst gehostet): Inserate aus
#  mehreren Portalen sammeln, Dubletten zusammenführen, Preishistorie führen,
#  Rendite/Cashflow rechnen, per Suchagent + Telegram/E-Mail alarmieren.
#
#  Architektur im Container: natives Python 3 (FastAPI + uvicorn) + SQLite +
#  React/Vite-Frontend + In-Prozess-Poller. Die Kleinanzeigen-Daten kommen
#  über den optionalen Bestands-LXC KleinanzeigenAPI-Proxmox (Klasse-B-
#  Adapter) – hier wird kein Chromium gebraucht.
#
#  Installation (auf dem Proxmox-Host als root):
#    bash -c "$(wget -qLO - https://raw.githubusercontent.com/HatchetMan111/ImmoRadarServer/main/install/immo-radar.sh)"
#
#  Optionen: --id <n> --hostname <name> --port <n> --cores <n> --memory <MB>
#            --rootfs <GB> --storage <name> --kleinanzeigen-url <http://…:8000>
#  Modi:     --update | --status | --uninstall | --debug
#
#  ⚠️ Die Web-UI bindet an 0.0.0.0 und hat KEINE Authentifizierung
#  (Privatmodus). Nur im LAN/VPN betreiben, niemals ins Internet forwarden.
# =============================================================================

set -Eeuo pipefail

# ⚠️ Muss AUF DEM PROXMOX-HOST laufen, nicht im Container!
if [ -f /run/systemd/container ] || [ -f /.dockerenv ] || grep -q "container=lxc" /proc/1/environ 2>/dev/null; then
    echo "✗ FEHLER: Dieser Installer muss AUF DEM PROXMOX-HOST laufen, NICHT im Container!" >&2
    exit 1
fi

APP_NAME="immo-radar"
CT_HOSTNAME="immo-radar"
REPO="HatchetMan111/ImmoRadarServer"
RAW_URL="https://raw.githubusercontent.com/${REPO}/main/install/immo-radar.sh"
TARBALL_URL="https://github.com/${REPO}/archive/refs/heads/main.tar.gz"
APP_PORT="8782"
DEFAULT_CORES=2
DEFAULT_RAM=4096
DEFAULT_SWAP=512
DEFAULT_DISK=32

CT_ID=""
CT_STORAGE=""
CT_BRIDGE="${CT_BRIDGE:-vmbr0}"
CT_IP=""
CT_TEMPLATE=""
WEB_PORT="$APP_PORT"
MODE="install"
DEBUG=0
ASSUME_YES=0
KLEINANZEIGEN_URL="${IMMO_RADAR_KLEINANZEIGEN_BASE_URL:-}"

CT_CORES="${CT_CORES:-$DEFAULT_CORES}"
CT_MEMORY="${CT_MEMORY:-$DEFAULT_RAM}"
CT_SWAP="${CT_SWAP:-$DEFAULT_SWAP}"
CT_ROOTFS="${CT_ROOTFS:-$DEFAULT_DISK}"
UNPRIVILEGED="${UNPRIVILEGED:-1}"
TZ_NAME="${TZ:-Europe/Berlin}"
LOG_FILE="/tmp/${APP_NAME}-install.log"

if [ -t 1 ]; then
  C_RESET=$'\033[0m'; C_INFO=$'\033[34m'; C_OK=$'\033[32m'
  C_WARN=$'\033[33m'; C_ERR=$'\033[31m'; C_BOLD=$'\033[1m'
else
  C_RESET=""; C_INFO=""; C_OK=""; C_WARN=""; C_ERR=""; C_BOLD=""
fi

msg_info() { echo "${C_INFO}ℹ${C_RESET} $*"; }
msg_ok()   { echo "${C_OK}✓${C_RESET} $*"; }
msg_warn() { echo "${C_WARN}!${C_RESET} $*" >&2; }
msg_error(){ echo "${C_ERR}✗${C_RESET} $*" >&2; }
die()      { msg_error "$*"; exit 1; }

header() {
  echo "${C_BOLD}${C_INFO}╭──────────────────────────────────────────────────────────╮${C_RESET}"
  echo "${C_BOLD}${C_INFO}│ 🏠 ${APP_NAME} – Proxmox VE Installer                      │${C_RESET}"
  echo "${C_BOLD}${C_INFO}│ Immobilien-Metasuche · Rendite · Preishistorie · Alarme │${C_RESET}"
  echo "${C_BOLD}${C_INFO}╰──────────────────────────────────────────────────────────╯${C_RESET}"
  echo
}

usage() {
  sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'
  exit 0
}

parse_args() {
  local -a args=("$@")
  if [[ "${0:0:1}" == "-" ]]; then
    args=("$0" "$@")
  fi
  while [[ ${#args[@]} -gt 0 ]]; do
    case "${args[0]}" in
      --id|-ctid)   CT_ID="${args[1]}"; args=("${args[@]:2}") ;;
      --hostname)   CT_HOSTNAME="${args[1]}"; args=("${args[@]:2}") ;;
      --storage)    CT_STORAGE="${args[1]}"; args=("${args[@]:2}") ;;
      --port)       WEB_PORT="${args[1]}"; args=("${args[@]:2}") ;;
      --cores)      CT_CORES="${args[1]}"; args=("${args[@]:2}") ;;
      --memory)     CT_MEMORY="${args[1]}"; args=("${args[@]:2}") ;;
      --rootfs)     CT_ROOTFS="${args[1]}"; args=("${args[@]:2}") ;;
      --kleinanzeigen-url) KLEINANZEIGEN_URL="${args[1]}"; args=("${args[@]:2}") ;;
      --update)     MODE="update"; args=("${args[@]:1}") ;;
      --uninstall)  MODE="uninstall"; args=("${args[@]:1}") ;;
      --status)     MODE="status"; args=("${args[@]:1}") ;;
      --yes|-y)     ASSUME_YES=1; args=("${args[@]:1}") ;;
      --debug)      DEBUG=1; args=("${args[@]:1}") ;;
      --help|-h)    usage ;;
      *)            die "Unbekannte Option: ${args[0]} (--help für Hilfe)" ;;
    esac
  done
  if [ "$DEBUG" -eq 1 ]; then set -x; fi
  return 0
}

on_error() {
  local ec=$1 line=$2 cmd=$3 f=1
  msg_error "Installationsfehler – Exit-Code ${ec} in Zeile ${line}: ${cmd}"
  while (( f < ${#FUNCNAME[@]} )); do
    msg_error "  ↳ ${FUNCNAME[$f]}() @ ${BASH_SOURCE[$((f-1))]:-?}:${BASH_LINENO[$((f-1))]:-?}"
    f=$((f+1))
  done
  if [ -n "${CT_ID:-}" ] && command -v pct >/dev/null 2>&1 && pct status "$CT_ID" &>/dev/null; then
    msg_info "Container ${CT_ID} wurde NICHT gelöscht – Inspektion: pct enter ${CT_ID}"
    msg_info "Aufräumen: pct stop ${CT_ID} && pct destroy ${CT_ID} --purge"
  fi
  msg_info "Vollständiges Log: ${LOG_FILE}"
  exit "$ec"
}
trap 'on_error $? $LINENO "$BASH_COMMAND"' ERR

require_host_prereqs() {
  local missing=()
  for tool in pct pveam pvesm pvesh; do
    command -v "$tool" >/dev/null 2>&1 || missing+=("$tool")
  done
  (( ${#missing[@]} == 0 )) || die "Fehlende Proxmox-Werkzeuge: ${missing[*]} – auf dem Proxmox-Host als root ausführen."
  [ "$EUID" -eq 0 ] || die "Bitte als root auf dem Proxmox-Host ausführen."
}

find_ct_by_hostname() {
  local id name
  for id in $(pct list 2>/dev/null | awk 'NR>1 {print $1}'); do
    name="$(pct config "$id" 2>/dev/null | awk -F': *' '/^hostname:/{print $2; exit}')"
    if [ "$name" = "$CT_HOSTNAME" ]; then echo "$id"; return 0; fi
  done
  return 1
}

pick_storage() {
  if [ -n "$CT_STORAGE" ]; then echo "$CT_STORAGE"; return; fi
  local s
  s="$(pvesm status --content rootdir 2>/dev/null | awk 'NR>1 && $2=="active" {print $1; exit}')"
  [ -n "$s" ] || s="local-lvm"
  echo "$s"
}

ensure_template() {
  # pveam list local: "local:vztmpl/<datei> <groesse>" – Dateiname per grep
  # ziehen (NICHT awk $2, das ist die Größe "118.00MB" und pct schlägt dann
  # mit "can't find file '118.00MB'" fehl – so passiert am 14.12.2026).
  local arch ref
  arch="$(dpkg --print-architecture 2>/dev/null || echo amd64)"
  ref="$(pveam list local 2>/dev/null \
        | grep -oE "vztmpl/debian-1[23]-standard[^ ]*_${arch}\.tar\.zst" \
        | sort -rV | head -1 || true)"
  if [ -z "$ref" ]; then
    msg_info "Kein passendes Debian-Template vorhanden – lade herunter"
    pveam download local "debian-12-standard_${arch}.tar.zst" >/dev/null 2>&1 || true
    ref="$(pveam list local 2>/dev/null \
          | grep -oE "vztmpl/debian-1[23]-standard[^ ]*_${arch}\.tar\.zst" \
          | sort -rV | head -1 || true)"
  fi
  [ -n "$ref" ] || die "Kein Debian-Template gefunden (pveam download local …)"
  CT_TEMPLATE="local:$ref"
  msg_ok "Template: $CT_TEMPLATE"
}

verify_ct_started() {
  local status
  status="$(pct status "$CT_ID" 2>/dev/null | awk '{print $2}')"
  [ "$status" = "running" ] || die "Container $CT_ID läuft nicht (Status: ${status:-unbekannt})"
  msg_ok "Container $CT_ID läuft"
}

# Ohne ip=dhcp in net0 schreibt PVE kein eth0 in /etc/network/interfaces –
# der Container startet dann ganz ohne Netzwerk (eth0 DOWN, kein DNS).
# Beim Erstellen setzen wir ip= direkt in net0 (wie MediathekLoader);
# diese Funktion heilt Bestands-CTs, denen es fehlt (z. B. CT 109 vom
# 14.12.2026, erstellt ohne ip=): net0 korrigieren + Neustart.
ensure_net0_dhcp() {
  local cur
  # cut statt awk ': *' – sonst zerschneidet das Feld die MAC-Adresse.
  cur="$(pct config "$CT_ID" 2>/dev/null | grep '^net0:' | cut -d: -f2- | sed 's/^ *//')"
  case "$cur" in
    *ip=*) return 0 ;;
  esac
  msg_warn "net0 ohne ip= gefunden ('$cur') – setze ip=${CT_IP:-dhcp} und starte Container neu …"
  pct set "$CT_ID" --net0 "name=eth0,bridge=${CT_BRIDGE},ip=${CT_IP:-dhcp},firewall=0" >/dev/null 2>&1 || true
  pct restart "$CT_ID" >/dev/null 2>&1 || pct start "$CT_ID" >/dev/null 2>&1 || true
  verify_ct_started
}

wait_network() {
  local tries=0
  while (( tries < 45 )); do
    if pct exec "$CT_ID" -- getent hosts deb.debian.org >/dev/null 2>&1; then
      msg_ok "Netz im Container erreichbar"
      return 0
    fi
    # Race nach (Re)Start mit korrigiertem net0: PVE schreibt die eth0-
    # Stanza erst, networking.service ist da schon durchgelaufen →
    # eth0 UP, aber kein dhclient-Lease (CT 109, 14.12.2026; manuelles
    # dhclient bekam sofort ein Lease). Alle ~16 s einmal nachhelfen.
    if (( tries > 0 && tries % 8 == 0 )); then
      pct exec "$CT_ID" -- sh -c 'ip link set eth0 up 2>/dev/null; timeout 20 dhclient -1 eth0 >/dev/null 2>&1; true' >/dev/null 2>&1 || true
    fi
    tries=$((tries+1)); sleep 2
  done
  # Diagnose mitliefern, statt nur abzubrechen (eth0-Status, IP, resolv.conf)
  msg_error "Container-Netzwerk nach 90 s nicht bereit – Diagnose:"
  pct status "$CT_ID" 2>/dev/null || true
  pct exec "$CT_ID" -- ip -br addr 2>/dev/null || true
  pct exec "$CT_ID" -- cat /etc/resolv.conf 2>/dev/null || true
  pct exec "$CT_ID" -- journalctl -u networking --no-pager -n 10 2>/dev/null || true
  die "Netzwerk prüfen (DHCP/DNS/Bridge ${CT_BRIDGE}) – Container ${CT_ID} bleibt bestehen: pct enter ${CT_ID}"
}

transfer_and_install() {
  local stage tarball inner
  stage="$(mktemp -d)"; tarball="${stage}/immo-radar.tar.gz"
  msg_info "Lade Repo-Tarball von GitHub …"
  curl -fsSL --retry 3 -o "$tarball" "$TARBALL_URL" || die "Tarball-Download fehlgeschlagen: $TARBALL_URL"
  pct push "$CT_ID" "$tarball" /root/immo-radar.tar.gz
  # GitHub-Tarball hat ein oberstes Verzeichnis (ImmoRadar-main/) → strip 1.
  pct exec "$CT_ID" -- sh -c 'rm -rf /root/immo-radar-src && mkdir -p /root/immo-radar-src && tar -xzf /root/immo-radar.tar.gz -C /root/immo-radar-src --strip-components=1'
  pct exec "$CT_ID" -- sh -c "APP_PORT='$WEB_PORT' IMMO_RADAR_KLEINANZEIGEN_BASE_URL='$KLEINANZEIGEN_URL' SRC_DIR=/root/immo-radar-src bash /root/immo-radar-src/install/immo-radar-inner.sh"
}

verify() {
  local ip
  ip="$(pct exec "$CT_ID" -- hostname -I 2>/dev/null | awk '{print $1}')"
  for _ in $(seq 1 15); do
    if pct exec "$CT_ID" -- curl -fs -m 2 "http://127.0.0.1:${WEB_PORT}/api/health" >/dev/null 2>&1; then
      msg_ok "ImmoRadar läuft: http://${ip:-<ct-ip>}:${WEB_PORT} (CT ${CT_ID})"
      return 0
    fi
    sleep 2
  done
  msg_warn "Health-Check im Container nicht erfolgreich – Logs: pct exec ${CT_ID} -- journalctl -u immo-radar -n 30"
  return 1
}

uninstall() {
  local found
  found="$(find_ct_by_hostname || true)"
  CT_ID="${CT_ID:-$found}"
  [ -n "$CT_ID" ] || die "Kein Container mit Hostname $CT_HOSTNAME gefunden."
  if [ "$ASSUME_YES" -ne 1 ]; then
    read -r -p "Container ${CT_ID} (${CT_HOSTNAME}) wirklich löschen? [j/N] " antwort
    case "$antwort" in [jJyY]*) ;; *) die "Abgebrochen." ;; esac
  fi
  pct stop "$CT_ID" >/dev/null 2>&1 || true
  pct destroy "$CT_ID" --purge >/dev/null 2>&1 || true
  msg_ok "Container ${CT_ID} gelöscht."
}

status_mode() {
  local found ip
  found="$(find_ct_by_hostname || true)"
  CT_ID="${CT_ID:-$found}"
  [ -n "$CT_ID" ] || die "Kein Container mit Hostname $CT_HOSTNAME gefunden."
  pct status "$CT_ID" || true
  pct exec "$CT_ID" -- systemctl --no-pager --lines=0 status immo-radar 2>/dev/null | head -n 15 || true
  ip="$(pct exec "$CT_ID" -- hostname -I 2>/dev/null | awk '{print $1}')"
  echo "URL: http://${ip}:${WEB_PORT}"
  pct exec "$CT_ID" -- curl -fs -m 3 "http://127.0.0.1:${WEB_PORT}/api/stats" 2>/dev/null || true
  echo
}

main() {
  parse_args "$@"
  header
  require_host_prereqs
  exec > >(tee -a "$LOG_FILE") 2>&1

  case "$MODE" in
    uninstall) uninstall; return ;;
    status)    status_mode; return ;;
  esac

  local found
  found="$(find_ct_by_hostname || true)"
  if [ -n "$found" ]; then
    CT_ID="$found"
    msg_info "ImmoRadar-CT ${CT_ID} existiert bereits → Update-Modus."
    pct start "$CT_ID" >/dev/null 2>&1 || true
  else
    CT_ID="${CT_ID:-$(pvesh get /cluster/nextid)}"
    CT_STORAGE="$(pick_storage)"
    ensure_template
    msg_info "Erstelle LXC ${CT_ID} (${CT_HOSTNAME}, ${CT_MEMORY} MB RAM, ${CT_ROOTFS} GB, Storage ${CT_STORAGE}) …"
    # ip= DIREKT in net0 eintragen (wie MediathekLoader): separates --ip
    # oder ganz ohne ip= lässt PVE ohne eth0-Konfig starten (s. o.).
    pct create "$CT_ID" "$CT_TEMPLATE" \
      --hostname "$CT_HOSTNAME" \
      --cores "$CT_CORES" --memory "$CT_MEMORY" --swap "$DEFAULT_SWAP" \
      --rootfs "${CT_STORAGE}:${CT_ROOTFS}" \
      --net0 "name=eth0,bridge=${CT_BRIDGE},ip=${CT_IP:-dhcp},firewall=0" \
      --unprivileged "$UNPRIVILEGED" --features nesting=1,keyctl=1 \
      --onboot 1 --timezone "${TZ_NAME}" \
      --start 1
  fi

  verify_ct_started
  ensure_net0_dhcp
  wait_network
  transfer_and_install
  verify || true

  echo
  msg_ok "✓ ImmoRadar (CT ${CT_ID}) – Web-UI: http://<ct-ip>:${WEB_PORT}"
  msg_info "Web-UI hat KEINE Authentifizierung (Privatmodus) – nur LAN/VPN!"
  if [ -z "$KLEINANZEIGEN_URL" ]; then
    msg_warn "Kein --kleinanzeigen-url gegeben: Kleinanzeigen-Adapter ist deaktiviert."
    msg_warn "Nachträglich: in der Web-UI unter Einstellungen setzen (kleinanzeigen_base_url)."
  fi
  msg_info "Update: gleicher Einzeiler erneut. Status: --status · Löschen: --uninstall"
}

main "$@"
