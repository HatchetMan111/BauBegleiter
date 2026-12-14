# 🏗️ Baubegleiter — lokale Baubegleitung im LXC

Vollständig **lokale** Web-App für die komplette Baubegleitung: Grundprojekt anlegen,
Checklisten je Baufortschritt mit **detailreichen Fallstricken**, **Foto-Doku von jedem
Bauschritt** (lupenrein), **Leitungskataster** (wo liegt welche Leitung?), **Wie-was-funktioniert-Anleitungen**
und SQLite-Datenbank für spätere Rückgriffe. Keine Cloud — sensible Daten bleiben zu Hause.

- Standard-Login: `admin` / `admin` → in **Einstellungen** ändern
- Port: `8090`, Bind `0.0.0.0`, systemd-Service mit `Restart=always`, Container `onboot: 1`
- Tech-Stack: Python/Flask + SQLite + Vanilla HTML/CSS/JS

## Einzeiler-Installation (Proxmox-Host als root)

> `USER`/`REPO` anpassen bzw. dieses Repo forken und URL ersetzen.

```bash
curl -fsSL --proto '=https' -o /tmp/baubegleiter.sh https://raw.githubusercontent.com/HatchetMan111/BauBegleiter/main/install/baubegleiter.sh && test -s /tmp/baubegleiter.sh && bash /tmp/baubegleiter.sh
```

Debug mit Voll-Log (`bash -x`):

```bash
curl -fsSL --proto '=https' -o /tmp/baubegleiter.sh https://raw.githubusercontent.com/HatchetMan111/BauBegleiter/main/install/baubegleiter.sh && test -s /tmp/baubegleiter.sh && bash -x /tmp/baubegleiter.sh
```

> Warum nicht mehr `wget … | bash`? Bei fehlgeschlagenem Download würde ein leeres/teilweises Script still „erfolgreich" laufen bzw. abbrechen. So lädt `curl -f` die Datei sichtbar, `test -s` prüft, dass etwas da ist, erst dann wird ausgeführt. Den App-Code pinnt der Installer auf einen exakten Commit (`APP_COMMIT` im Script, Release-Stand) statt beweglichem `main`.

Der Installer (Community-Scripts-konform, `set -euo pipefail`, idempotent):
1. wählt freie CT-ID (ab 120, via `CTID=...` übersteuerbar), Standard 2 vCPU / 2048 MB / 8 GB
2. lädt Debian-12-Template falls nötig, erstellt + startet LXC (`onboot: 1`)
3. installiert Python/venv/git/sqlite3/curl, klont Repo nach `/opt/baubegleiter`
4. richtet venv ein, installiert `requirements.txt`, installiert + startet `baubegleiter.service`
5. verifiziert `systemctl is-active` + `curl localhost:8090/health`, gibt finale URL + Container-IP aus

Umgebung übersteuerbar, z. B.:

```bash
curl -fsSL -o /tmp/baubegleiter.sh https://raw.githubusercontent.com/HatchetMan111/BauBegleiter/main/install/baubegleiter.sh && test -s /tmp/baubegleiter.sh && CTID=150 CT_HOSTNAME=baubegleiter CPU=2 RAM=2048 DISK=10 IPCONFIG="ip=192.168.1.50/24,gw=192.168.1.1" bash /tmp/baubegleiter.sh
```

(`IP=` geht als Alias für `IPCONFIG`; storages/template werden automatisch erkannt.)

## Erwartete Ausgabe

```
[OK] Proxmox-Host erkannt: ...
[OK] Template ... vorhanden.
[OK] Container 120 erstellt.
[OK] Systempakete installiert.
[OK] App-Code bereit.
[OK] Python-Abhängigkeiten installiert.
[OK] Service läuft ...
==================== FERTIG ====================
App          : Baubegleiter
Container    : 120 (baubegleiter), onboot=1 (reboot-sicher)
Container-IP : 192.168.1.120
Web-UI       : http://192.168.1.120:8090
Login        : admin / admin
...
[OK] Installation erfolgreich verifiziert.
```

Danach im Browser `http://[LXC-IP]:8090` öffnen.

## Update

Im Container:

```bash
git -C /opt/baubegleiter pull
/opt/baubegleiter/venv/bin/pip install -r /opt/baubegleiter/requirements.txt
systemctl restart baubegleiter
```

## Deinstallation

Am Proxmox-Host:

```bash
pct stop 120 && pct destroy 120
```

## Manuell testen (ohne Proxmox)

```bash
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
./venv/bin/python app.py   # http://localhost:8090, Login admin/admin
```

## Backup

- In der App: **Einstellungen → Datenbank herunterladen**
- Voll-Backup: zusätzlich `data/uploads/` sichern (Fotos!) + Backup auf USB/NAS
- Test: Reboot des LXC → `systemctl is-active baubegleiter` + Web-UI wieder erreichbar

## 📱 PWA & Handy (Foto direkt am Bauschritt)

- **Zum Homescreen:** im Handy-Browser `http://[LXC-IP]:8090` öffnen → „Zum Startbildschirm hinzufügen" (Android/Chrome, iPhone/Safari) → eigenes Icon, Vollbild (`standalone`).
- **Direkt fotografieren:** In der Projektansicht hat jeder Checklisten-Punkt einen **📷 Foto**-Knopf — auf dem Handy öffnet sich sofort die Kamera (Rückkamera), das Bild landet automatisch beim richtigen Schritt + Phase. Alternativ auf der 📷-Fotoseite.
- **📋 Doku-Übersicht:** pro Projekt kompletter Schritt-für-Schritt-Report (Status, Notizen, Fotos, Leitungen, Anleitungen) — per Druck-Button als PDF für Abnahme/Archiv.
- **Offline:** App-Shell + bereits geladene Fotos werden gecacht (Service Worker). Hinweis: Voll-Offline + Install-Prompt brauchen Secure Context (`localhost`/HTTPS) — im reinen `http://`-LAN läuft die App ganz normal weiter, nur ohne Offline-Cache.
- **Vor der Baustelle:** einmal mit Empfang die Doku-Übersicht öffnen, dann ist sie unterwegs dabei.

## Struktur

```
app.py                  # Flask-App (Auth, Projekte, Checks, Fotos, Leitungen, Anleitungen)
requirements.txt
baubegleiter.service    # systemd-Unit
install/baubegleiter.sh # Proxmox-Einzeiler
templates/ static/      # Web-UI (lokal, keine CDN)
data/                   # SQLite + Uploads (wird in /var/lib/baubegleiter gemappt)
```

## Debugging

- Bei Fehlern immer komplette Kette ausgeben: Stacktrace + stderr/stdout + Exit-Code + Logs
  (App: Traceback im UI/Flash + `journalctl -u baubegleiter`; Installer: Trap mit `caller`-Stack + `pct list`)
