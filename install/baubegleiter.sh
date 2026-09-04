#!/usr/bin/env bash
# ============================================================================
# BauBegleiter — Proxmox LXC Einzeiler-Installer (Community-Scripts-Stil)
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
RAW_URL="https://raw.githubusercontent.com/HatchetMan111/BauBegleiter/main/install/baubegleiter.sh"
BRANCH="main"
APP_DIR="/opt/baubegleiter"
DATA_DIR="/var/lib/baubegleiter"
SERVICE_NAME="baubegleiter"
PORT="8090"

CTID="${CTID:-}"            # leer = naechste freie ID ab 120
CT_HOSTNAME="${CT_HOSTNAME:-baubegleiter}"  # NICHT $HOSTNAME (das ist der Node-Name!)
CPU="${CPU:-2}"
RAM="${RAM:-2048}"          # MiB
DISK="${DISK:-8}"           # GB
STORAGE="${STORAGE:-}"              # leer = Auto-Erkennung
TEMPLATE_STORAGE="${TEMPLATE_STORAGE:-}"  # leer = Auto-Erkennung
BRIDGE="${BRIDGE:-vmbr0}"
IPCONFIG="${IPCONFIG:-${IP:-dhcp}}" # "dhcp" oder "ip=192.168.1.50/24,gw=192.168.1.1"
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
  echo "  FUNCNAME    : ${FUNCNAME[*]:-main}" >&2
  echo "  BASH_LINENO : ${BASH_LINENO[*]:-?}" >&2
  echo "" >&2
  echo "Umgebung:" >&2
  echo "  CTID=$CTID STORAGE=$STORAGE TPL_STORAGE=$TEMPLATE_STORAGE BRIDGE=$BRIDGE IPCONFIG=$IPCONFIG" >&2
  echo "" >&2
  echo "Relevante Logs:" >&2
  pct list 2>&1 | tail -n 30 >&2 || true
  if [[ -n "${CTID:-}" ]] && pct status "$CTID" >/dev/null 2>&1; then
    echo "---- pct config $CTID ----" >&2; pct config "$CTID" >&2 || true
    echo "---- ip addr ----" >&2; pct exec "$CTID" -- ip addr >&2 || true
    echo "---- resolv.conf ----" >&2; pct exec "$CTID" -- cat /etc/resolv.conf >&2 || true
    echo "---- journal $SERVICE_NAME ----" >&2
    pct exec "$CTID" -- journalctl -u "$SERVICE_NAME" -n 60 --no-pager >&2 || true
  fi
  echo "" >&2
  echo "Tipp: erneut mit bash -x ausfuehren fuer Voll-Log:" >&2
  echo "  bash -x -c \"\$(wget -qLO - $RAW_URL)\"" >&2
  echo "=================================================" >&2
  exit "$FAIL_CODE"
}
msg_info() { echo -e "\e[1;34m[INFO]\e[0m $*"; }
msg_ok()   { echo -e "\e[1;32m[OK]\e[0m $*"; }
msg_warn() { echo -e "\e[1;33m[WARN]\e[0m $*"; }

# ----------------------------- Checks ----------------------------------------
if [[ $EUID -ne 0 ]]; then echo "Bitte als root auf dem Proxmox-Host ausfuehren." >&2; exit 1; fi
command -v pct >/dev/null 2>&1 || { echo "pct nicht gefunden — kein Proxmox-Host?" >&2; exit 1; }
msg_ok "Proxmox-Host erkannt: $(pveversion 2>/dev/null | head -n1 || echo unbekannt)"

# ----------------------------- Storage (Auto-Erkennung) -----------------------
detect_storage() { # $1 = content-typ, liefert ersten aktiven Storage
  pvesm status -content "$1" 2>/dev/null | awk 'NR>1 && $3=="active" {print $1; exit}'
}
storage_exists() { pvesm status 2>/dev/null | awk '{print $1}' | grep -qx "$1"; }
if [[ -z "$STORAGE" ]]; then
  STORAGE="$(detect_storage rootdir || true)"
  [[ -z "$STORAGE" ]] && STORAGE="local-lvm"
fi
if ! storage_exists "$STORAGE"; then
  msg_warn "Storage '$STORAGE' existiert nicht — Auto-Erkennung ..."
  STORAGE="$(detect_storage rootdir || echo local-lvm)"
fi
if [[ -z "$TEMPLATE_STORAGE" ]]; then
  TEMPLATE_STORAGE="$(detect_storage vztmpl || true)"
  [[ -z "$TEMPLATE_STORAGE" ]] && TEMPLATE_STORAGE="local"
fi
if ! storage_exists "$TEMPLATE_STORAGE"; then
  msg_warn "Template-Storage '$TEMPLATE_STORAGE' existiert nicht — Auto-Erkennung ..."
  TEMPLATE_STORAGE="$(detect_storage vztmpl || echo local)"
fi
msg_ok "Rootfs-Storage: $STORAGE | Template-Storage: $TEMPLATE_STORAGE"

# ----------------------------- CT-ID (frei gegen CT+VM) -----------------------
next_free_ctid() {
  local id=120
  while pct status "$id" >/dev/null 2>&1 || qm status "$id" >/dev/null 2>&1; do id=$((id+1)); done
  echo "$id"
}
if [[ -z "$CTID" ]]; then CTID="$(next_free_ctid)"; fi
msg_info "CT-ID: $CTID | Hostname: $CT_HOSTNAME | CPU: $CPU | RAM: ${RAM}MB | Disk: ${DISK}GB | Net: $BRIDGE ($IPCONFIG)"

# ----------------------------- Template (robust, mehrstufig) -----------------
# Stufe 1: pvesm list -> stabile Volid-Spalte (1. Spalte, z. B. local:vztmpl/...)
list_local_template_vols() {
  pvesm list "$TEMPLATE_STORAGE" --content vztmpl 2>/dev/null \
    | awk 'NR>1 && $1 ~ /:vztmpl\// {print $1}' \
    | grep -E 'debian-12-standard_.*_amd64\.tar\.(zst|gz|xz)$' | sort -V
}
# Stufe 2: Dateisystem direkt (Standard-Cache + gemountete Storages)
list_cache_files() {
  local d
  for d in /var/lib/vz/template/cache /mnt/pve/*/template/cache; do
    [[ -d "$d" ]] || continue
    ls "$d"/debian-12-standard_*_amd64.tar.* 2>/dev/null || true
  done | sort -V | uniq
}
pick_newest() { sort -V | tail -n1; }

msg_info "Aktualisiere Template-Liste (pveam update) ..."
pveam update

TEMPLATE_VOL="$(list_local_template_vols | pick_newest || true)"
if [[ -z "$TEMPLATE_VOL" ]]; then
  # pvesm fand nichts, aber Datei liegt im Cache (passierte real: Download sagte
  # "file already") -> Volid aus Dateiname bauen
  NEWEST_FILE="$(list_cache_files | pick_newest || true)"
  if [[ -n "$NEWEST_FILE" ]]; then
    msg_warn "pvesm list leer, aber Cache-Datei existiert: $NEWEST_FILE"
    TEMPLATE_VOL="${TEMPLATE_STORAGE}:vztmpl/$(basename "$NEWEST_FILE")"
  fi
fi
if [[ -z "$TEMPLATE_VOL" ]]; then
  # Stufe 3: Download (exaktes Template bevorzugt, sonst neuestes verfuegbares)
  TO_DL="$TEMPLATE"
  if ! pveam available 2>/dev/null | awk '{print $2}' | grep -qx "$TEMPLATE"; then
    AVAIL="$(pveam available 2>/dev/null | awk '{print $2}' | grep -E 'debian-12-standard_.*_amd64\.tar\.(zst|gz|xz)$' | sort -V | tail -n1 || true)"
    if [[ -n "$AVAIL" ]]; then
      msg_warn "Template '$TEMPLATE' nicht verfuegbar — nutze: $AVAIL"
      TO_DL="$AVAIL"
    fi
  fi
  msg_info "Lade Template $TO_DL nach $TEMPLATE_STORAGE ..."
  pveam download "$TEMPLATE_STORAGE" "$TO_DL"
  TEMPLATE_VOL="$(list_local_template_vols | pick_newest || true)"
  if [[ -z "$TEMPLATE_VOL" ]]; then
    NEWEST_FILE="$(list_cache_files | pick_newest || true)"
    if [[ -n "$NEWEST_FILE" ]]; then
      TEMPLATE_VOL="${TEMPLATE_STORAGE}:vztmpl/$(basename "$NEWEST_FILE")"
    fi
  fi
fi
if [[ -z "$TEMPLATE_VOL" ]]; then
  echo "" >&2
  echo "FEHLER: Kein Debian-12-Template in Storage '$TEMPLATE_STORAGE' gefunden." >&2
  echo "--- pvesm list $TEMPLATE_STORAGE --content vztmpl (roh) ---" >&2
  pvesm list "$TEMPLATE_STORAGE" --content vztmpl >&2 || true
  echo "--- pveam list $TEMPLATE_STORAGE (roh) ---" >&2
  pveam list "$TEMPLATE_STORAGE" >&2 || true
  echo "--- Cache-Verzeichnisse (roh) ---" >&2
  ls -la /var/lib/vz/template/cache/ >&2 || true
  exit 1
fi
msg_ok "Template: $TEMPLATE_VOL"

# ----------------------------- Container erstellen (idempotent) --------------
# WICHTIG: Ohne explizites ip= konfiguriert PVE KEIN DHCP im Gast (eth0 bleibt
# DOWN) — daher immer ip=dhcp bzw. die statische ip=.../gw=... setzen!
NET0="name=eth0,bridge=${BRIDGE},ip=dhcp"
if [[ -n "$IPCONFIG" && "$IPCONFIG" != "dhcp" && "$IPCONFIG" != "none" ]]; then
  NET0="name=eth0,bridge=${BRIDGE},${IPCONFIG}"
fi
# Repariert net0 ohne ip= an bestehenden Containern (bridge/hwaddr bleiben).
repair_net0() {
  local cur bridge hw fixed
  cur="$(pct config "$CTID" | grep -E '^net0:' | sed 's/^net0: //' || true)"
  bridge="$(echo ",${cur}," | sed -n 's/.*,bridge=\([^,]*\).*/\1/p')"
  hw="$(echo ",${cur}," | sed -n 's/.*,hwaddr=\([^,]*\).*/\1/p')"
  [[ -z "$bridge" ]] && bridge="$BRIDGE"
  fixed="name=eth0,bridge=${bridge}"
  [[ -n "$hw" ]] && fixed="${fixed},hwaddr=${hw}"
  if [[ -n "$IPCONFIG" && "$IPCONFIG" != "dhcp" && "$IPCONFIG" != "none" ]]; then
    fixed="${fixed},${IPCONFIG}"
  else
    fixed="${fixed},ip=dhcp"
  fi
  msg_warn "net0 ohne ip= erkannt (aktuell: $cur) — repariere: $fixed"
  pct stop "$CTID" 2>/dev/null || true
  sleep 2
  pct set "$CTID" --net0 "$fixed"
  pct start "$CTID"
}
if pct status "$CTID" >/dev/null 2>&1; then
  msg_warn "Container $CTID existiert bereits — Update-Pfad (kein Neuaufbau)."
  CUR_NET0="$(pct config "$CTID" | grep -E '^net0:' || true)"
  if [[ "$CUR_NET0" != *"ip="* ]]; then
    repair_net0
  fi
else
  msg_info "Erstelle LXC $CTID ($CT_HOSTNAME) aus $TEMPLATE_VOL ..."
  pct create "$CTID" "$TEMPLATE_VOL" \
    --hostname "$CT_HOSTNAME" \
    --cores "$CPU" --memory "$RAM" --swap 512 \
    --rootfs "${STORAGE}:${DISK}" \
    --net0 "$NET0" \
    --unprivileged "$UNPRIVILEGED" \
    --features nesting=1
  msg_ok "Container $CTID erstellt."
fi
pct set "$CTID" --onboot "$ONBOOT" || true
if [[ "$(pct status "$CTID" | awk '{print $2}')" != "running" ]]; then
  msg_info "Starte Container $CTID ..."
  pct start "$CTID"
fi
msg_ok "Container laeuft: $(pct status "$CTID")"

wait_for_ip() { # $1 = Sekunden; 0 bei IP, 1 bei Timeout
  local deadline=$((SECONDS+$1))
  while (( SECONDS < deadline )); do
    if pct exec "$CTID" -- ip -4 addr show eth0 2>/dev/null | grep -q 'inet '; then
      return 0
    fi
    sleep 3
  done
  return 1
}
msg_info "Warte auf IP-Adresse (eth0) im Container ..."
if ! wait_for_ip 60; then
  msg_warn "Keine IP nach 60s — starte Container einmal neu ..."
  pct stop "$CTID" 2>/dev/null || true
  sleep 3
  pct start "$CTID"
  if ! wait_for_ip 60; then
    echo "" >&2
    echo "FEHLER: Container bekommt keine IP auf $BRIDGE." >&2
    echo "Pruefen: DHCP-Server/Router auf $BRIDGE aktiv? Ggf. statisch setzen:" >&2
    echo "  IPCONFIG=\"ip=192.168.178.50/24,gw=192.168.178.1\" bash -c \"\$(wget -qLO - $RAW_URL)\"" >&2
    pct exec "$CTID" -- ip addr >&2 || true
    exit 1
  fi
fi
pct exec "$CTID" -- ip -4 addr show eth0 || true
msg_info "Pruefe DNS-Aufloesung (Pflicht, max 60s) ..."
NET_READY=0
deadline=$((SECONDS+60))
while (( SECONDS < deadline )); do
  if pct exec "$CTID" -- getent hosts deb.debian.org >/dev/null 2>&1; then NET_READY=1; break; fi
  sleep 3
done
if [[ "$NET_READY" != "1" ]]; then
  echo "" >&2
  echo "FEHLER: Keine DNS-Aufloesung im Container (IP ist da, DNS nicht)." >&2
  pct exec "$CTID" -- ip route >&2 || true
  pct exec "$CTID" -- cat /etc/resolv.conf >&2 || true
  pct exec "$CTID" -- cat /etc/network/interfaces >&2 || true
  exit 1
fi
msg_ok "Netzwerk + DNS bereit."

# ----------------------------- App im Container installieren -----------------
msg_info "Installiere Abhaengigkeiten im Container (python3, venv, git, sqlite3, curl) ..."
pct exec "$CTID" -- bash -c "set -euo pipefail; export DEBIAN_FRONTEND=noninteractive; apt-get update && apt-get install -y python3 python3-venv python3-pip git sqlite3 curl ca-certificates"
msg_ok "Systempakete installiert."

msg_info "Hole App-Code aus $REPO_URL (Branch $BRANCH) nach $APP_DIR ..."
pct exec "$CTID" -- bash -c "set -euo pipefail
  if [[ -d $APP_DIR/.git ]]; then
    git -C $APP_DIR fetch --all
    git -C $APP_DIR checkout $BRANCH || true
    git -C $APP_DIR pull --ff-only origin $BRANCH || git -C $APP_DIR reset --hard origin/$BRANCH
  else
    rm -rf $APP_DIR
    git clone --branch $BRANCH --depth 1 $REPO_URL $APP_DIR
  fi
  echo '--- Repo-Inhalt:'; ls -la $APP_DIR
  test -f $APP_DIR/app.py || { echo 'FEHLER: app.py fehlt im Repo!' >&2; exit 1; }
  test -f $APP_DIR/requirements.txt || { echo 'FEHLER: requirements.txt fehlt!' >&2; exit 1; }
  test -f $APP_DIR/baubegleiter.service || { echo 'FEHLER: baubegleiter.service fehlt!' >&2; exit 1; }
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
echo "App          : BauBegleiter"
echo "Container    : $CTID ($CT_HOSTNAME), onboot=1 (reboot-sicher)"
echo "Container-IP : ${CT_IP:-<siehe pct exec>}"
echo "Web-UI       : http://${CT_IP:-<CT-IP>}:${PORT}"
echo "Login        : admin / admin  (bitte in Einstellungen aendern!)"
echo "Service      : systemctl status $SERVICE_NAME  (im Container)"
echo "Update       : im Container: git -C $APP_DIR pull && systemctl restart $SERVICE_NAME"
echo "Deinstall    : am Host: pct stop $CTID && pct destroy $CTID"
echo "================================================="
msg_ok "Installation erfolgreich verifiziert."
