#!/usr/bin/env bash
# ============================================================================
# Baubegleiter — Proxmox LXC Einzeiler-Installer (Community-Scripts-Stil)
# App: lokale Baubegleitung mit Checklisten, Foto-Doku, Leitungskataster, DB
# Aufruf auf dem Proxmox-HOST als root:
#   bash -c "$(wget -qLO - https://raw.githubusercontent.com/HatchetMan111/BauBegleiter/main/install/baubegleiter.sh)"
# Debug bei Fehlern:
#   bash -x -c "$(wget -qLO - https://raw.githubusercontent.com/HatchetMan111/BauBegleiter/main/install/baubegleiter.sh)"
# ============================================================================
set -euo pipefail

# ----------------------------- Variablen (oben, anpassbar) -------------------
APP="baubegleiter"
REPO_URL="https://github.com/HatchetMan111/BauBegleiter.git"
BRANCH="main"
APP_DIR="/opt/baubegleiter"
DATA_DIR="/var/lib/baubegleiter"
SERVICE_NAME="baubegleiter"
PORT="8090"

CTID="${CTID:-}"            # leer = naechste freie ID ab 120
HOSTNAME="${HOSTNAME:-baubegleiter}"
CPU="${CPU:-2}"
RAM="${RAM:-2048}"          # MiB
DISK="${DISK:-8}"           # GB
STORAGE="${STORAGE:-local-lvm}"
TEMPLATE_STORAGE="${TEMPLATE_STORAGE:-local}"
BRIDGE="${BRIDGE:-vmbr0}"
IPCONFIG="${IPCONFIG:-dhcp}"   # z.B. "dhcp" oder "ip=192.168.1.50/24,gw=192.168.1.1"
TEMPLATE="${TEMPLATE:-debian-12-standard_12.7-1_amd64.tar.zst}"
UNPRIVILEGED="${UNPRIVILEGED:-1}"
ONBOOT="${ONBOOT:-1}"

# ----------------------------- Fehlerkette (Pflicht) -------------------------
FAIL_CMD=""; FAIL_LINE=0; FAIL_CODE=0
trap 'FAIL_CODE=$?; FAIL_CMD=$BASH_COMMAND; FAIL_LINE=$LINENO; on_err' ERR
on_err() {
  echo "" >&2
  echo "==================== FEHLER ====================" >&2
  echo "App        : $APP" >&2
  echo "Exit-Code  : $FAIL_CODE" >&2
  echo "Zeile      : $FAIL_LINE" >&2
  echo "Befehl     : $FAIL_CMD" >&2
  echo "Stacktrace :" >&2
  local i=0
  while caller $i >&2; do i=$((i+1)); done
  echo "" >&2
  echo "Relevante Logs:" >&2
  pct list 2>&1 | tail -n 20 >&2 || true
  echo "" >&2
  echo "Tipp: erneut mit bash -x ausfuehren fuer Voll-Log:" >&2
  echo "  bash -x -c \"\$(wget -qLO - $REPO_URL)\"" >&2
  echo "=================================================" >&2
  exit "$FAIL_CODE"
}
msg_info() { echo -e "\e[1;34m[INFO]\e[0m $*"; }
msg_ok()   { echo -e "\e[1;32m[OK]\e[0m $*"; }
msg_warn() { echo -e "\e[1;33m[WARN]\e[0m $*"; }

# ----------------------------- Checks ----------------------------------------
if [[ $EUID -ne 0 ]]; then echo "Bitte als root auf dem Proxmox-Host ausfuehren." >&2; exit 1; fi
command -v pct >/dev/null 2>&1 || { echo "pct nicht gefunden — kein Proxmox-Host?" >&2; exit 1; }
command -v pveam >/dev/null 2>&1 || { echo "pveam nicht gefunden — kein Proxmox-Host?" >&2; exit 1; }
msg_ok "Proxmox-Host erkannt: $(pveversion 2>/dev/null | head -n1 || echo unbekannt)"

next_free_ctid() {
  local id=120
  while pct status "$id" >/dev/null 2>&1; do id=$((id+1)); done
  echo "$id"
}
if [[ -z "$CTID" ]]; then CTID="$(next_free_ctid)"; fi
msg_info "CT-ID: $CTID | Hostname: $HOSTNAME | CPU: $CPU | RAM: ${RAM}MB | Disk: ${DISK}GB"

# ----------------------------- Template --------------------------------------
msg_info "Aktualisiere Template-Liste (pveam update) ..."
pveam update
if ! pveam list "$TEMPLATE_STORAGE" 2>/dev/null | grep -q "$TEMPLATE"; then
  msg_info "Lade Template $TEMPLATE nach $TEMPLATE_STORAGE ..."
  pveam download "$TEMPLATE_STORAGE" "$TEMPLATE"
else
  msg_ok "Template $TEMPLATE vorhanden."
fi

# ----------------------------- Container erstellen (idempotent) --------------
if pct status "$CTID" >/dev/null 2>&1; then
  msg_warn "Container $CTID existiert bereits — Update-Pfad (kein Neuaufbau)."
else
  msg_info "Erstelle LXC $CTID ($HOSTNAME) ..."
  pct create "$CTID" "${TEMPLATE_STORAGE}:vztmpl/${TEMPLATE}" \
    --hostname "$HOSTNAME" \
    --cores "$CPU" --memory "$RAM" --swap 512 \
    --rootfs "${STORAGE}:${DISK}" \
    --net0 "name=eth0,bridge=${BRIDGE},${IPCONFIG}" \
    --unprivileged "$UNPRIVILEGED" \
    --features nesting=1 \
    --onboot "$ONBOOT" \
    --start 1
  msg_ok "Container $CTID erstellt."
fi
pct set "$CTID" --onboot "$ONBOOT" || true
if [[ "$(pct status "$CTID" | awk '{print $2}')" != "running" ]]; then
  msg_info "Starte Container $CTID ..."
  pct start "$CTID"
fi
msg_info "Warte auf Netzwerk im Container ..."
for i in $(seq 1 30); do
  if pct exec "$CTID" -- getent hosts deb.debian.org >/dev/null 2>&1; then break; fi
  # Fallback: einfacher Ping-Test via pct exec true
  if pct exec "$CTID" -- true 2>/dev/null && [[ $i -gt 5 ]]; then break; fi
  sleep 4
done
sleep 5
msg_ok "Container laeuft: $(pct status "$CTID")"

# ----------------------------- App im Container installieren -----------------
msg_info "Installiere Abhaengigkeiten im Container (python3, venv, git, sqlite3, curl) ..."
pct exec "$CTID" -- bash -c "set -euo pipefail; export DEBIAN_FRONTEND=noninteractive; apt-get update && apt-get install -y python3 python3-venv python3-pip git sqlite3 curl ca-certificates"
msg_ok "Systempakete installiert."

msg_info "Hole App-Code aus $REPO_URL (Branch $BRANCH) nach $APP_DIR ..."
pct exec "$CTID" -- bash -c "set -euo pipefail
  if [[ -d $APP_DIR/.git ]]; then
    git -C $APP_DIR fetch --all
    git -C $APP_DIR checkout $BRANCH || true
    git -C $APP_DIR pull --ff-only origin $BRANCH || git -C $APP_DIR pull --ff-only
  else
    rm -rf $APP_DIR
    git clone --branch $BRANCH --depth 1 $REPO_URL $APP_DIR
  fi
  ls -la $APP_DIR
  test -f $APP_DIR/app.py || { echo 'FEHLER: app.py fehlt im Repo!' >&2; exit 1; }
  test -f $APP_DIR/requirements.txt || { echo 'FEHLER: requirements.txt fehlt!' >&2; exit 1; }
"
msg_ok "App-Code bereit."

msg_info "Richte venv + pip-Pakete ein ..."
pct exec "$CTID" -- bash -c "set -euo pipefail
  python3 -m venv $APP_DIR/venv
  $APP_DIR/venv/bin/pip install --upgrade pip
  $APP_DIR/venv/bin/pip install -r $APP_DIR/requirements.txt
"
msg_ok "Python-Abhaengigkeiten installiert."

msg_info "Installiere systemd-Service $SERVICE_NAME ..."
pct exec "$CTID" -- bash -c "set -euo pipefail
  mkdir -p $DATA_DIR $DATA_DIR/uploads
  cp -f $APP_DIR/baubegleiter.service /etc/systemd/system/$SERVICE_NAME.service
  systemctl daemon-reload
  systemctl enable $SERVICE_NAME
  systemctl restart $SERVICE_NAME
  sleep 4
  systemctl is-active $SERVICE_NAME
  systemctl status $SERVICE_NAME --no-pager | head -n 30
"
msg_ok "Service laeuft (systemctl enable + Restart=always, After=network-online.target)."

# ----------------------------- Verifikation ----------------------------------
msg_info "Verifiziere Web-UI (HTTP-Check localhost:$PORT) ..."
pct exec "$CTID" -- bash -c "set -euo pipefail
  systemctl is-active $SERVICE_NAME
  for i in \$(seq 1 15); do
    if curl -fsS -o /dev/null http://localhost:$PORT/health; then exit 0; fi
    sleep 2
  done
  echo '---- journal (letzte 100 Zeilen) ----' >&2
  journalctl -u $SERVICE_NAME -n 100 --no-pager >&2 || true
  echo 'Web-UI antwortet nicht auf localhost:$PORT' >&2
  exit 1
"

CT_IP="$(pct exec "$CTID" -- bash -c "hostname -I 2>/dev/null | awk '{print \$1}'" | tr -d '\r\n' || true)"
echo ""
echo "==================== FERTIG ===================="
echo "App          : Baubegleiter"
echo "Container    : $CTID ($HOSTNAME), onboot=1 (reboot-sicher)"
echo "Container-IP : ${CT_IP:-<siehe pct exec>}"
echo "Web-UI       : http://${CT_IP:-<CT-IP>}:${PORT}"
echo "Login        : admin / admin  (bitte in Einstellungen aendern!)"
echo "Service      : systemctl status $SERVICE_NAME  (im Container)"
echo "Update       : im Container: git -C $APP_DIR pull && systemctl restart $SERVICE_NAME"
echo "Deinstall    : am Host: pct stop $CTID && pct destroy $CTID"
echo "================================================="
msg_ok "Installation erfolgreich verifiziert."
