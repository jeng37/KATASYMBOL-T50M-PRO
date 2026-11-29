#!/bin/bash
# =============================================================================
#  T50 Komplett – Katasymbol T50M Pro (Supvan T50) unter Ubuntu
#
#  ./setup.sh            System bereinigen + alles neu installieren
#  ./setup.sh clean      nur bereinigen (alles entfernen)
#  ./setup.sh uninstall  wie clean
#
#  Installiert nach ~/t50-manager:
#    paket/          dieses Paket (für ./setup.sh clean)
#    app/            T50 Manager (GUI)
#    src/supvan-cups Treiber-Quellcode (git, gepatcht)
#    install.log     Protokoll dieser Installation
# =============================================================================
set -uo pipefail

PKG="$(cd "$(dirname "$0")" && pwd)"
BASE="$HOME/t50-manager"
SRC="$BASE/src/supvan-cups"
REPO="https://github.com/heeen/supvan-cups.git"
COMMIT="908430b"
HELPER="/usr/local/lib/t50-manager/t50-cups-helper"
POLICY="/usr/share/polkit-1/actions/io.github.labelprinters.t50manager.policy"
OLD_POLICY="/usr/share/polkit-1/actions/de.*.t50manager.policy"   # ältere Versionen (Glob)
SERVICE="supvan-printer-app"
DESKTOP_ID="t50-manager.desktop"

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
  c_step "System bereinigen (alte Installationen entfernen)"
  sudo -v || die "sudo nötig"

  # Programme / Dienste stoppen
  pkill -f t50-manager.py 2>/dev/null || true
  systemctl --user disable --now "$SERVICE" 2>/dev/null || true
  sudo systemctl disable --now t50-watch 2>/dev/null || true
  pkill -f "$SERVICE" 2>/dev/null || true
  sudo pkill -f t50-watch 2>/dev/null || true
  c_ok "Dienste gestoppt"

  # CUPS-Drucker
  for q in $(LC_ALL=C lpstat -p 2>/dev/null | awk '$1=="printer"{print $2}' | grep -i -E 'supvan|t50|katasymbol'); do
    sudo lpadmin -x "$q" 2>/dev/null && c_ok "CUPS-Drucker entfernt: $q"
  done
  rm -f "$HOME/.cups/lpoptions" 2>/dev/null || true

  # Firewall-Regeln
  if command -v ufw >/dev/null; then
    for n in $(sudo ufw status numbered 2>/dev/null | grep -E "8631/tcp|5353/udp" | grep -oE '^\[ *[0-9]+\]' | tr -d '[] ' | sort -rn); do
      sudo ufw --force delete "$n" >/dev/null
    done
    c_ok "Firewall-Regeln entfernt"
  fi

  # Bluetooth-Kopplung(en) des Druckers
  if command -v bluetoothctl >/dev/null; then
    for mac in $(bluetoothctl devices 2>/dev/null | grep -E ' T0[0-9A-Z]{10,}$' | awk '{print $2}'); do
      bluetoothctl remove "$mac" >/dev/null 2>&1 && c_ok "Bluetooth-Kopplung entfernt: $mac"
    done
  fi

  # System-Dateien (Treiber, Wächter, alte GUI)
  sudo rm -f /etc/systemd/system/t50-watch.service \
    /usr/local/bin/t50-watch /usr/local/bin/t50druck /usr/local/bin/t50-manager \
    /usr/bin/supvan-printer-app /usr/bin/supvan-cli \
    /usr/lib/systemd/user/$SERVICE.service \
    /usr/lib/udev/rules.d/70-supvan-t50.rules \
    /etc/dbus-1/system.d/com.supvan.battery.conf \
    /usr/share/applications/$DESKTOP_ID \
    /usr/share/icons/hicolor/scalable/apps/t50-manager.svg \
    "$POLICY" $OLD_POLICY
  sudo rm -rf /usr/share/supvan-printer-app /usr/local/lib/t50-manager /opt/t50-manager
  sudo systemctl daemon-reload
  sudo udevadm control --reload-rules 2>/dev/null || true
  c_ok "System-Dateien entfernt"

  # Benutzer-Dateien
  rm -rf "$HOME/.config/systemd/user/$SERVICE.service.d"
  # ~/.config/t50-manager (Editor-Design + eingefügte Bilder) bleibt erhalten
  rm -f "$HOME/.config/systemd/user/$SERVICE.service" \
        "$HOME/.config/systemd/user/default.target.wants/$SERVICE.service"
  rm -f "$HOME/.local/bin/t50" "$HOME/.local/bin/t50-manager" \
        "$HOME/.local/share/applications/$DESKTOP_ID" \
        "$HOME/.local/share/icons/hicolor/scalable/apps/t50-manager.svg"
  rm -f "$HOME/bt_kanaltest.py" "$HOME/test.txt" "$HOME/rfcomm-retry.patch" "$HOME/btmon.txt" "$HOME/t50m.iso"
  rm -rf "$HOME/supvan-cups" "$HOME/t50m_cd"
  rm -rf "$HOME/Downloads/t50-watch" "$HOME/Downloads/t50-autopair.patch" \
         "$HOME/Downloads/t50-manager" "$HOME/Downloads/t50-manager.tar.gz"
  DESK="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
  rm -f "$DESK/$DESKTOP_ID"
  dock remove "$DESKTOP_ID"
    # alles in ~/t50-manager entfernen – außer den gespeicherten Etiketten und dem Installationsarchiv
  # Etiketten, Installationsarchiv und den Entwicklungsordner "dev" NIE löschen
  [ -d "$BASE" ] && find "$BASE" -mindepth 1 -maxdepth 1 ! -name etiketten ! -name dev ! -name 't50-komplett*.tar.gz' -exec rm -rf {} +
  systemctl --user daemon-reload 2>/dev/null || true
  c_ok "Benutzer-Dateien, Verknüpfungen und Dock-Eintrag entfernt"
}

# --------------------------------------------------------------------------- install
install_all() {
  mkdir -p "$BASE"
  exec > >(tee -a "$BASE/install.log") 2>&1
  echo "T50 Komplett – Installation $(date)"

  c_step "1/9 Systempakete installieren"
  sudo apt-get -o DPkg::Lock::Timeout=900 update -qq || true
  sudo apt-get -o DPkg::Lock::Timeout=900 install -y \
    build-essential git curl pkg-config libdbus-1-dev liblzma-dev \
    bluez cups cups-client cups-browsed \
    python3 python3-gi python3-gi-cairo python3-qrcode poppler-utils gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-pango-1.0 \
    xdg-user-dirs desktop-file-utils \
    || die "apt-get fehlgeschlagen"
  sudo apt-get -o DPkg::Lock::Timeout=900 install -y policykit-1 2>/dev/null || sudo apt-get -o DPkg::Lock::Timeout=900 install -y pkexec polkitd 2>/dev/null || true
  c_ok "Pakete installiert"

  c_step "2/9 Rust-Toolchain (rustup)"
  if [ ! -x "$HOME/.cargo/bin/cargo" ]; then
    curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal || die "rustup fehlgeschlagen"
  fi
  # shellcheck disable=SC1091
  source "$HOME/.cargo/env"
  rustup update stable >/dev/null 2>&1 || true
  c_ok "$(cargo --version)"

  c_step "3/9 Treiber-Quellcode holen (git)"
  mkdir -p "$BASE/src"
  git clone -q "$REPO" "$SRC" || die "git clone fehlgeschlagen"
  git -C "$SRC" checkout -q "$COMMIT" || die "Commit $COMMIT nicht gefunden"
  git -C "$SRC" apply "$PKG/patches/supvan-cups-t50.patch" || die "Patch ließ sich nicht anwenden"
  c_ok "supvan-cups @ $COMMIT + T50-Patch (Bluetooth-Neukopplung, Wiederholung, USB/BT-Wahl)"

  c_step "4/9 Treiber bauen (dauert ein paar Minuten)"
  make -C "$SRC" build || die "Build fehlgeschlagen"
  sudo make -C "$SRC" install || die "make install fehlgeschlagen"
  sudo udevadm control --reload-rules && sudo udevadm trigger --subsystem-match=hidraw || true
  c_ok "supvan-printer-app + supvan-cli installiert"

  c_step "5/9 Bluetooth, CUPS und Hilfsskript einrichten"
  sudo systemctl enable --now bluetooth cups >/dev/null 2>&1 || true
  if [ -f /etc/bluetooth/main.conf ]; then
    sudo sed -i 's/^#\?AutoEnable=.*/AutoEnable=true/' /etc/bluetooth/main.conf
  fi
  if [ -f /etc/cups/cups-browsed.conf ] && ! grep -q '^OnlyUnsupportedByCUPS Yes' /etc/cups/cups-browsed.conf; then
    echo 'OnlyUnsupportedByCUPS Yes' | sudo tee -a /etc/cups/cups-browsed.conf >/dev/null
    sudo systemctl restart cups-browsed 2>/dev/null || true
  fi
  sudo install -Dm755 -o root -g root "$PKG/system/t50-cups-helper" "$HELPER"
  sudo install -Dm644 "$PKG/system/io.github.labelprinters.t50manager.policy" "$POLICY"
  c_ok "fertig"

  c_step "6/9 T50 Manager nach $BASE/app installieren"
  install -Dm755 "$PKG/app/t50-manager.py" "$BASE/app/t50-manager.py"
  [ -f "$PKG/app/update.conf" ] && install -Dm644 "$PKG/app/update.conf" "$BASE/app/update.conf"
  install -Dm644 "$PKG/app/t50-manager.svg" "$BASE/app/t50-manager.svg"
  mkdir -p "$BASE/paket" && cp -r "$PKG"/* "$BASE/paket/" 2>/dev/null
  mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications"
  ln -sf "$BASE/app/t50-manager.py" "$HOME/.local/bin/t50-manager"
  cat > "$HOME/.local/share/applications/$DESKTOP_ID" << EOF
[Desktop Entry]
Type=Application
Name=T50 Manager
Comment=Katasymbol T50M Pro per USB oder Bluetooth einrichten
Exec=$BASE/app/t50-manager.py
Icon=$BASE/app/t50-manager.svg
Terminal=false
Categories=Settings;HardwareSettings;Printing;
Keywords=Drucker;Etikett;Label;Katasymbol;Supvan;Bluetooth;USB;
StartupWMClass=io.github.labelprinters.T50Manager
EOF
  update-desktop-database -q "$HOME/.local/share/applications" 2>/dev/null || true
  c_ok "Programm + Startmenü-Eintrag"

  c_step "7/9 Druckdienst dauerhaft starten"
  sudo loginctl enable-linger "$USER"
  mkdir -p "$HOME/.config/systemd/user/$SERVICE.service.d"
  printf '# Von T50 Manager verwaltet\n[Service]\nEnvironment=RUST_LOG=info\nEnvironment=SUPVAN_TRANSPORT=auto\n' \
    > "$HOME/.config/systemd/user/$SERVICE.service.d/t50-manager.conf"
  systemctl --user daemon-reload
  systemctl --user enable --now "$SERVICE"
  c_ok "$SERVICE läuft (Autostart an)"

  c_step "8/9 Drucker suchen und in CUPS anlegen"
  echo "    Drucker jetzt EINSCHALTEN (USB-Kabel oder Bluetooth) – warte bis 60 s …"
  URI=""; NAME=""
  for _ in $(seq 1 30); do
    sleep 2
    URI=$(curl -s --max-time 3 http://localhost:8631/ | grep -oE 'ipp://[^<[:space:]]+/ipp/print/[A-Za-z0-9_]+' | head -1 || true)
    [ -n "$URI" ] && break
  done
  if [ -n "$URI" ]; then
    NAME="${URI##*/}"
    if sudo "$HELPER" setup "$NAME" "$URI" "40x30mm.Borderless" "Katasymbol T50M Pro (Auto)"; then
      mkdir -p "$HOME/.config/t50-manager"
      python3 - "$HOME/.config/t50-manager/config.json" "$NAME" << 'PYEOF'
import json, sys
path, queue = sys.argv[1], sys.argv[2]
try:
    cfg = json.load(open(path))
except Exception:
    cfg = {}
cfg.update(transport="auto", media="40x30mm.Borderless", queue=queue)   # Design/Bilder bleiben erhalten
json.dump(cfg, open(path, "w"), indent=2)
PYEOF
      c_ok "CUPS-Drucker angelegt: $NAME"
    else
      c_warn "CUPS-Einrichtung fehlgeschlagen – später im T50 Manager „Übernehmen“ klicken"
    fi
  else
    c_warn "Drucker nicht gefunden – einschalten und im T50 Manager „Übernehmen“ klicken"
  fi
  FW=$(sudo "$HELPER" ufw-ensure 2>/dev/null || true)
  c_ok "Netzwerk/Firewall: ${FW:-geprüft}"

  c_step "9/9 Verknüpfung auf dem Schreibtisch und im Dock"
  DESK="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
  mkdir -p "$DESK"
  cp "$HOME/.local/share/applications/$DESKTOP_ID" "$DESK/$DESKTOP_ID"
  chmod +x "$DESK/$DESKTOP_ID"
  gio set "$DESK/$DESKTOP_ID" metadata::trusted true 2>/dev/null || true
  dock add "$DESKTOP_ID"
  c_ok "Schreibtisch: $DESK/$DESKTOP_ID"
  c_ok "Dock: T50 Manager angeheftet"

  # Installationsarchiv immer mit ablegen (für Neuinstallation / Update)
  tar czf "$BASE/t50-komplett.tar.gz" -C "$(dirname "$PKG")" "$(basename "$PKG")" \
    && c_ok "Archiv gesichert: $BASE/t50-komplett.tar.gz"

  printf '\n\033[1;32m✔ Alles installiert.\033[0m\n'
  echo "  Neu installieren/Update: cd /tmp && tar xzf $BASE/t50-komplett.tar.gz && cd t50-komplett && ./setup.sh"
  echo "  Programm:   $BASE/app/t50-manager.py  (oder Dock / Schreibtisch / Befehl t50-manager)"
  echo "  Quellcode:  $SRC"
  echo "  Protokoll:  $BASE/install.log"
  echo "  Entfernen:  $BASE/paket/setup.sh clean"
  echo "  Chrome einmal neu starten, damit der Drucker im Druckdialog erscheint."
  nohup "$BASE/app/t50-manager.py" >/dev/null 2>&1 &
}

case "${1:-install}" in
  install)           clean; install_all ;;
  clean|uninstall)   clean; echo; echo "System bereinigt." ;;
  *) echo "Benutzung: $0 [install|clean]"; exit 1 ;;
esac
