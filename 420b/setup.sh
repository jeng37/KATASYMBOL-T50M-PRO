#!/bin/bash
# =============================================================================
#  420B Komplett – vretti 420B Etikettendrucker (USB + WiFi) unter Ubuntu
#
#  ./setup.sh            System bereinigen + alles neu installieren
#  ./setup.sh clean      nur bereinigen (alles entfernen)
#
#  Installiert nach ~/420b-manager:
#    app/       420B Label Print (Oberfläche)
#    paket/     dieses Paket (für ./setup.sh clean bzw. Neuinstallation)
#    install.log
#  Drucker in CUPS: 420B-USB und 420B-WiFi
# =============================================================================
set -uo pipefail

PKG="$(cd "$(dirname "$0")" && pwd)"
BASE="$HOME/420b-manager"
HELPER="/usr/local/lib/420b-manager/420b-helper"
SHARE="/usr/local/share/420b-manager"
POLICY="/usr/share/polkit-1/actions/io.github.labelprinters.420bmanager.policy"
OLD_POLICY="/usr/share/polkit-1/actions/de.*.420bmanager.policy"   # ältere Versionen (Glob)
VENDOR_CACHE="$HOME/.cache/420b-vendor"                # Sicherung des Hersteller-Treibers
FILTER="/usr/lib/cups/filter/4BARCODE-hersteller"     # Original-Filter des Herstellers
WRAPPER="/usr/lib/cups/filter/4BARCODE"               # Formatübersetzung (ruft den Original-Filter)
DESKTOP_ID="420b-label-print.desktop"
WIFI_IP="${WIFI_IP:-}"            # leer = aus bestehender Installation übernehmen oder nachfragen
[ -n "$WIFI_IP" ] && WIFI_IP_SET=1

c_step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
c_ok()   { printf '\033[1;32m    ✔ %s\033[0m\n' "$*"; }
c_warn() { printf '\033[1;33m    ! %s\033[0m\n' "$*"; }
die()    { printf '\033[1;31mFEHLER: %s\033[0m\n' "$*"; exit 1; }

[ "$(id -u)" = 0 ] && die "Bitte NICHT mit sudo starten, sondern: ./setup.sh"
if [ "${1:-install}" = install ]; then
  case "$PKG/" in "$BASE/"*) die "Zum Neuinstallieren das Paket aus ~/Downloads starten, nicht aus $BASE";; esac
fi

dock() {  # dock add|remove <desktop-id>
  command -v gsettings >/dev/null || return 0
  python3 - "$1" "$2" << 'EOF' || true
import ast, subprocess, sys
mode, app = sys.argv[1], sys.argv[2]
try:
    raw = subprocess.check_output(["gsettings", "get", "org.gnome.shell", "favorite-apps"], text=True).strip()
except Exception:
    sys.exit(0)
favs = ast.literal_eval(raw.replace("@as ", "")) if raw else []
favs = [f for f in favs if f != app]
if mode == "add":
    favs.append(app)
subprocess.call(["gsettings", "set", "org.gnome.shell", "favorite-apps", str(favs)])
EOF
}

# --------------------------------------------------------------------------- clean
clean() {
  c_step "System bereinigen (alte 420B-Installationen entfernen)"
  sudo -v || die "sudo nötig"

  # aktuelle WLAN-Adresse merken, bevor der Drucker entfernt wird
  OLD_IP=$(LC_ALL=C lpstat -v 420B-WiFi 2>/dev/null | grep -oE 'socket://[0-9.]+' | head -1 | sed 's#socket://##')
  [ -n "$OLD_IP" ] && echo "$OLD_IP" > /tmp/420b-last-ip

  pkill -f label_print_gui.py 2>/dev/null || true

  # systemd-Dienste / Autostart, die zum 420B gehören
  for u in $(systemctl --user list-unit-files --no-legend 2>/dev/null | awk '{print $1}' | grep -i -E '420b|vretti'); do
    systemctl --user disable --now "$u" 2>/dev/null; c_ok "Benutzerdienst entfernt: $u"
  done
  for u in $(systemctl list-unit-files --no-legend 2>/dev/null | awk '{print $1}' | grep -i -E '420b|vretti'); do
    sudo systemctl disable --now "$u" 2>/dev/null; c_ok "Systemdienst entfernt: $u"
  done
  find "$HOME/.config/systemd/user" -maxdepth 2 -iname '*420b*' -exec rm -rf {} + 2>/dev/null
  sudo find /etc/systemd/system /usr/local/lib/systemd -maxdepth 2 -iname '*420b*' -exec rm -rf {} + 2>/dev/null
  rm -f "$HOME"/.config/autostart/*420b* 2>/dev/null
  systemctl --user daemon-reload 2>/dev/null; sudo systemctl daemon-reload

  # CUPS-Drucker (inkl. Duplikate wie 420B_WiFi_Ubuntu_Station)
  for q in $(LC_ALL=C lpstat -p 2>/dev/null | awk '$1=="printer"{print $2}' | grep -i -E '^420B'); do
    cancel -a "$q" 2>/dev/null; sudo lpadmin -x "$q" 2>/dev/null && c_ok "CUPS-Drucker entfernt: $q"
  done
  sed -i '/420B/d' "$HOME/.cups/lpoptions" 2>/dev/null || true

  # Hersteller-Treiber sichern, bevor er entfernt wird (er ist nicht Teil des öffentlichen Pakets)
  mkdir -p "$VENDOR_CACHE"
  for f in "$FILTER" "$WRAPPER"; do
    if [ -f "$f" ] && head -c4 "$f" | grep -q ELF; then cp -f "$f" "$VENDOR_CACHE/4BARCODE"; fi
  done
  [ -f "$SHARE/4B-2054L.ppd" ] && cp -f "$SHARE/4B-2054L.ppd" "$VENDOR_CACHE/4B-2054L.ppd"

  # System-Dateien
  sudo rm -f "$HELPER" "$POLICY" $OLD_POLICY "$FILTER" "$WRAPPER" /usr/lib/cups/filter/420b-filter
  sudo rm -rf /usr/local/lib/420b-manager "$SHARE"
  c_ok "Treiber-Filter, Hilfsskript und Rechte-Regel entfernt"

  # alte App, Verknüpfungen, Dock, Reste
  rm -rf "$HOME/.local/share/420b-label-print"
  # ~/.config/420b-manager (Einstellungen) bleibt erhalten; in ~/420b-manager bleiben Etiketten + Archiv
  [ -d "$BASE" ] && find "$BASE" -mindepth 1 -maxdepth 1 ! -name etiketten ! -name '420b-komplett*.tar.gz' -exec rm -rf {} +
  rm -f "$HOME/.local/share/applications/$DESKTOP_ID" "$HOME/.local/bin/420b-label-print"
  DESK="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
  rm -f "$DESK/$DESKTOP_ID"
  dock remove "$DESKTOP_ID"
  rm -rf /tmp/420b-sammlung "$HOME/420b-sammlung.tar.gz" "$HOME/Downloads/420b-sammlung.tar.gz"
  update-desktop-database -q "$HOME/.local/share/applications" 2>/dev/null || true
  c_ok "alte App, Verknüpfungen, Dock-Eintrag und Reste entfernt"
}

# --------------------------------------------------------------------------- Hersteller-Treiber finden
is_elf() { [ -f "$1" ] && head -c4 "$1" | grep -q ELF; }

search_vendor() {  # search_vendor <ordner...>  -> setzt VFILTER / VPPD, falls gefunden
  local d f
  for d in "$@"; do
    [ -d "$d" ] || continue
    if [ -z "$VFILTER" ]; then
      while IFS= read -r f; do is_elf "$f" && { VFILTER="$f"; break; }; done \
        < <(find "$d" -maxdepth 7 -type f -name '4BARCODE' 2>/dev/null)
    fi
    [ -z "$VPPD" ] && VPPD=$(find "$d" -maxdepth 7 -type f \( -iname '4B-2054L.ppd' -o -iname '4B-2054L.ppd.gz' \) 2>/dev/null | head -1)
  done
}

find_vendor_driver() {
  VFILTER=""; VPPD=""
  is_elf "$PKG/treiber/4BARCODE" && VFILTER="$PKG/treiber/4BARCODE"
  [ -f "$PKG/treiber/4B-2054L.ppd" ] && VPPD="$PKG/treiber/4B-2054L.ppd"
  [ -z "$VFILTER" ] && is_elf "$VENDOR_CACHE/4BARCODE" && VFILTER="$VENDOR_CACHE/4BARCODE"
  [ -z "$VPPD" ] && [ -f "$VENDOR_CACHE/4B-2054L.ppd" ] && VPPD="$VENDOR_CACHE/4B-2054L.ppd"
  if [ -z "$VFILTER" ] || [ -z "$VPPD" ]; then
    search_vendor ${DRIVER_DIR:+"$DRIVER_DIR"} /usr/share/cups/model /usr/share/ppd /opt "$HOME/Downloads" /media/"$USER"
  fi
  while [ -z "$VFILTER" ] || [ -z "$VPPD" ]; do
    echo
    c_warn "Der Hersteller-Treiber (4BARCODE, Modell 4B-2054L) wurde nicht gefunden."
    echo "      Er liegt auf dem USB-Stick des Druckers bzw. im Linux-Treiberarchiv des Herstellers"
    echo "      (Ordner/Archiv mit einer Datei '4BARCODE' und '4B-2054L.ppd')."
    [ -t 0 ] || die "Treiber fehlt – DRIVER_DIR=/pfad/zum/treiber ./setup.sh"
    read -r -p "      Pfad zum Treiber-Ordner oder -Archiv (leer = abbrechen): " DP
    [ -z "$DP" ] && die "Abgebrochen – ohne Hersteller-Treiber kann der 420B nicht drucken."
    DP="${DP/#\~/$HOME}"
    if [ -f "$DP" ]; then
      TMPX=$(mktemp -d); case "$DP" in
        *.zip) python3 -m zipfile -e "$DP" "$TMPX" ;;
        *) tar xf "$DP" -C "$TMPX" 2>/dev/null ;;
      esac
      # Treiberarchive enthalten oft ein weiteres Archiv
      find "$TMPX" -name '*.tar.gz' -exec tar xzf {} -C "$TMPX" \; 2>/dev/null
      DP="$TMPX"
    fi
    search_vendor "$DP"
  done
}

# --------------------------------------------------------------------------- install
install_all() {
  mkdir -p "$BASE"
  exec > >(tee -a "$BASE/install.log") 2>&1
  echo "420B Komplett – Installation $(date)"
  [ -f /tmp/420b-last-ip ] && [ -z "${WIFI_IP_SET:-}" ] && WIFI_IP=$(cat /tmp/420b-last-ip)

  c_step "1/6 Systempakete installieren"
  sudo apt-get -o DPkg::Lock::Timeout=900 update -qq || true
  sudo apt-get -o DPkg::Lock::Timeout=900 install -y cups cups-client python3 python3-gi gir1.2-gtk-3.0 poppler-utils usbutils \
    xdg-user-dirs desktop-file-utils iproute2 || die "apt-get fehlgeschlagen"
  sudo apt-get -o DPkg::Lock::Timeout=900 install -y libcupsimage2t64 2>/dev/null || sudo apt-get -o DPkg::Lock::Timeout=900 install -y libcupsimage2 || die "libcupsimage fehlt"
  sudo apt-get -o DPkg::Lock::Timeout=900 install -y policykit-1 2>/dev/null || sudo apt-get -o DPkg::Lock::Timeout=900 install -y pkexec polkitd 2>/dev/null || true
  c_ok "Pakete installiert (LibreOffice optional für Office-Dateien: sudo apt install libreoffice)"

  c_step "2/6 Treiber (4BARCODE) installieren"
  find_vendor_driver
  c_ok "Hersteller-Filter: $VFILTER"
  c_ok "Hersteller-PPD:    $VPPD"
  sudo install -Dm755 -o root -g root "$VFILTER" "$FILTER"
  sudo install -Dm755 -o root -g root "$PKG/treiber/420b-filter" "$WRAPPER"
  TMPPPD=$(mktemp --suffix=.ppd)
  python3 "$PKG/treiber/ppd-patch.py" "$VPPD" "$TMPPPD" || die "PPD konnte nicht angepasst werden"
  sudo install -Dm644 "$TMPPPD" "$SHARE/4B-2054L.ppd"; rm -f "$TMPPPD"
  mkdir -p "$VENDOR_CACHE"; cp -f "$VFILTER" "$VENDOR_CACHE/4BARCODE" 2>/dev/null; cp -f "$VPPD" "$VENDOR_CACHE/" 2>/dev/null
  sudo systemctl enable --now cups >/dev/null 2>&1 || true
  sudo systemctl restart cups 2>/dev/null || true
  ldd "$FILTER" | grep -q "not found" && die "Treiber-Filter: Bibliothek fehlt ($(ldd "$FILTER" | grep 'not found'))"
  c_ok "Filter $FILTER + Formatübersetzung $WRAPPER + PPD (100x150 mm Standard)"

  c_step "3/6 Hilfsskript und Rechte"
  sudo install -Dm755 -o root -g root "$PKG/system/420b-helper" "$HELPER"
  sudo install -Dm644 "$PKG/system/io.github.labelprinters.420bmanager.policy" "$POLICY"
  c_ok "fertig"

  if [ -z "$WIFI_IP" ] && [ -t 0 ]; then
    read -r -p "    WLAN-IP des 420B (leer = nur USB, WLAN später in der App): " WIFI_IP
  fi
  c_step "4/6 Drucker in CUPS anlegen: 420B-USB${WIFI_IP:+ und 420B-WiFi ($WIFI_IP)}"
  sudo "$HELPER" setup "${WIFI_IP:--}" || die "Einrichtung fehlgeschlagen"
  for q in 420B-USB ${WIFI_IP:+420B-WiFi}; do
    sudo "$HELPER" set-defaults "$q" PageSize=100x150mm Resolution=203dpi PaperType=LabelGaps GapsHeight=3 \
      Darkness=10 PrintSpeed=5 PostAction=TearOff >/dev/null && c_ok "$q: 100x150 mm, 203 dpi, Lücke 3 mm, Schwärze 10"
  done

  c_step "5/6 420B Label Print nach $BASE/app installieren"
  install -Dm755 "$PKG/app/label_print_gui.py" "$BASE/app/label_print_gui.py"
  [ -f "$PKG/app/update.conf" ] && install -Dm644 "$PKG/app/update.conf" "$BASE/app/update.conf"
  mkdir -p "$BASE/paket" && cp -r "$PKG"/* "$BASE/paket/"
  mkdir -p "$HOME/.config/420b-manager"
  python3 - "$HOME/.config/420b-manager/config.json" "$WIFI_IP" << 'PYEOF'
import json, sys
path, ip = sys.argv[1], sys.argv[2]
try:
    cfg = json.load(open(path))
except Exception:
    cfg = {"connection": "wifi" if ip else "usb", "wifi_mac": "", "settings": {}}
if ip:
    cfg["wifi_ip"] = ip           # übrige Einstellungen (Schwärze, Format, Maßstab …) bleiben erhalten
json.dump(cfg, open(path, "w"), indent=2)
PYEOF
  mkdir -p "$HOME/.local/share/applications"
  cat > "$HOME/.local/share/applications/$DESKTOP_ID" << EOF
[Desktop Entry]
Type=Application
Name=420B Label Print
Comment=vretti 420B: Etiketten drucken, USB/WLAN und alle Druckeinstellungen
Exec=$BASE/app/label_print_gui.py %f
Icon=printer
Terminal=false
Categories=Utility;Office;Printing;
Keywords=Drucker;Etikett;Label;vretti;420B;Versand;
MimeType=application/pdf;image/png;image/jpeg;image/webp;image/tiff;application/vnd.oasis.opendocument.text;application/vnd.openxmlformats-officedocument.wordprocessingml.document;
StartupNotify=true
EOF
  update-desktop-database -q "$HOME/.local/share/applications" 2>/dev/null || true
  c_ok "Programm + Startmenü-Eintrag"

  c_step "6/6 Verknüpfung auf dem Schreibtisch und im Dock"
  DESK="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
  mkdir -p "$DESK"
  cp "$HOME/.local/share/applications/$DESKTOP_ID" "$DESK/$DESKTOP_ID"
  chmod +x "$DESK/$DESKTOP_ID"
  gio set "$DESK/$DESKTOP_ID" metadata::trusted true 2>/dev/null || true
  dock add "$DESKTOP_ID"
  c_ok "Schreibtisch + Dock"

  rm -f /tmp/420b-last-ip
  # Installationsarchiv immer mit ablegen (für Neuinstallation / Update)
  tar czf "$BASE/420b-komplett.tar.gz" -C "$(dirname "$PKG")" "$(basename "$PKG")" \
    && c_ok "Archiv gesichert: $BASE/420b-komplett.tar.gz"

  printf '\n\033[1;32m✔ Alles installiert.\033[0m\n'
  echo "  Neu installieren/Update: cd /tmp && tar xzf $BASE/420b-komplett.tar.gz && cd 420b-komplett && ./setup.sh"
  echo "  Programm:   $BASE/app/label_print_gui.py  (Dock / Schreibtisch / Startmenü)"
  echo "  Drucker:    420B-USB${WIFI_IP:+  und  420B-WiFi (socket://$WIFI_IP:9100)}"
  echo "  Protokoll:  $BASE/install.log"
  echo "  Entfernen:  $BASE/paket/setup.sh clean"
  nohup "$BASE/app/label_print_gui.py" >/dev/null 2>&1 &
}

case "${1:-install}" in
  install)          clean; install_all ;;
  clean|uninstall)  clean; rm -f /tmp/420b-last-ip; echo; echo "System bereinigt." ;;
  *) echo "Benutzung: $0 [install|clean]   (WLAN-IP: WIFI_IP=192.168.1.50 ./setup.sh · Treiber: DRIVER_DIR=/pfad ./setup.sh)"; exit 1 ;;
esac
