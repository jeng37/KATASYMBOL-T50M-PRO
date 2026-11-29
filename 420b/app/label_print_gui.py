#!/usr/bin/env python3
"""420B Label Print – Etiketten drucken und vretti 420B konfigurieren (USB / WiFi)."""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gtk  # noqa: E402  (Gtk zuerst laden)
from gi.repository import Gdk, GdkPixbuf, GLib  # noqa: E402

APP_NAME = "420B Label Print"
APP_VERSION = "v10"
SIDEBAR_W = 400
QUEUES = {"usb": "420B-USB", "wifi": "420B-WiFi"}
HELPER = "/usr/local/lib/420b-manager/420b-helper"
USB_ID = "2d37:62de"
CONFIG_DIR = os.path.expanduser("~/.config/420b-manager")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
DEFAULT_CONFIG = {
    "connection": "wifi",
    "wifi_ip": "",
    "wifi_mac": "",
    "settings": {},
}

# Papierformate: Anzeige -> (PageSize, Breite mm, Höhe mm)
PAPER_SIZES = [
    ("100 × 150 mm (Versandetikett)", "100x150mm", 100, 150),
    ("100 × 100 mm", "100x100mm", 100, 100),
    ("100 × 50 mm", "100x50mm", 100, 50),
    ("50 × 30 mm", "50x30mm", 50, 30),
    ("4 × 6 Zoll (101,6 × 152,4 mm)", "w4h6", 101.6, 152.4),
    ("4 × 4 Zoll (101,6 × 101,6 mm)", "w4h4", 101.6, 101.6),
    ("2 × 4 Zoll (50,8 × 101,6 mm)", "w2h4", 50.8, 101.6),
    ("Benutzerdefiniert …", "custom", 0, 0),
]

# Treiber-Optionen: Schlüssel -> (Beschriftung, [(Wert, Anzeige)], Standard)
OPTIONS = {
    "PaperType": ("Medientyp", [("LabelGaps", "Etiketten mit Lücke"), ("LabelMark", "Etiketten mit Schwarzmarke"),
                                ("Continue", "Endlospapier"), ("Normal", "Einstellung im Drucker")], "LabelGaps"),
    "MediaMethod": ("Druckverfahren", [("Normal", "Einstellung im Drucker"), ("Direct", "Thermodirekt"),
                                       ("Transfer", "Thermotransfer (Farbband)")], "Normal"),
    "PrintSpeed": ("Geschwindigkeit", [("2", "2 – langsam, beste Qualität"), ("3", "3"), ("4", "4"),
                                        ("5", "5 – schnell"), ("Normal", "Einstellung im Drucker")], "5"),
    "PostAction": ("Nach dem Druck", [("TearOff", "Abreißkante"), ("PeelOff", "Ablösen (Peel-Off)"),
                                      ("Cut", "Schneiden"), ("PartialCut", "Anschneiden"), ("None", "nichts"),
                                      ("Normal", "Einstellung im Drucker")], "TearOff"),
    "Occurrence": ("Aktion ausführen", [("Every", "nach jeder Seite"), ("Copies", "nach gleichen Kopien"),
                                         ("Job", "nach dem Auftrag")], "Every"),
    "Origin": ("Drehung", [("Defualt", "normal"), ("Rotation180", "um 180° gedreht")], "Defualt"),
    "MirrorImage": ("Spiegeln", [("False", "aus"), ("True", "an")], "False"),
    "NegativeImage": ("Negativ (invertiert)", [("False", "aus"), ("True", "an")], "False"),
}
DEFAULTS = {"PageSize": "100x150mm", "Darkness": "10", "GapsHeight": "3", **{k: v[2] for k, v in OPTIONS.items()}}

CSS = b"""
.status-ok { color: #57e389; font-weight: bold; }
.status-bad { color: #f66151; font-weight: bold; }
.section { font-weight: bold; font-size: 1.05em; margin-top: 6px; }
.big-print { padding: 6px; }
.big-print label { color: #ffffff; font-size: 13pt; }
.big-print:disabled { background-image: none; background-color: #3a3a3a; }
.big-print:disabled label { color: #9a9a9a; }
"""


# --------------------------------------------------------------------------- helpers
def run(cmd, timeout=60, input_data=None):
    env = dict(os.environ, LC_ALL="C")
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, input=input_data)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", f"{cmd[0]} nicht gefunden"
    except subprocess.TimeoutExpired:
        return 124, "", "Zeitüberschreitung"


def load_config():
    try:
        with open(CONFIG_FILE) as f:
            cfg = {**DEFAULT_CONFIG, **json.load(f)}
    except (OSError, ValueError):
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    cfg["settings"] = {**DEFAULTS, **cfg.get("settings", {})}
    return cfg


def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_FILE, "w") as f:
        json.dump(cfg, f, indent=2)


def port_open(ip, port=9100, timeout=1.0):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def usb_present():
    rc, out, _ = run(["lsusb", "-d", USB_ID], timeout=5)
    return rc == 0 and bool(out.strip())


def queue_state(queue):
    rc, out, _ = run(["lpstat", "-p", queue], timeout=10)
    if rc != 0:
        return None
    if "disabled" in out:
        return "angehalten"
    if "now printing" in out:
        return "druckt"
    return "bereit"


def queue_defaults(queue):
    """Aktuelle Standardwerte aus `lpoptions -l` (mit * markiert)."""
    rc, out, _ = run(["lpoptions", "-p", queue, "-l"], timeout=10)
    res = {}
    for line in out.splitlines():
        if ":" not in line:
            continue
        key = line.split("/", 1)[0].split(":", 1)[0].strip()
        for v in line.split(":", 1)[1].split():
            if v.startswith("*"):
                res[key] = v[1:]
    return res


def local_subnet_prefix():
    rc, out, _ = run(["ip", "-4", "route", "show", "default"], timeout=5)
    m = re.search(r"dev (\S+)", out)
    if not m:
        return None
    rc, out, _ = run(["ip", "-4", "-o", "addr", "show", "dev", m.group(1)], timeout=5)
    m = re.search(r"inet (\d+\.\d+\.\d+)\.\d+/", out)
    return m.group(1) if m else None


def find_printer_ip(mac):
    """Netz nach Port 9100 durchsuchen, vretti über MAC-Adresse erkennen."""
    prefix = local_subnet_prefix()
    if not prefix:
        return None, []
    ips = [f"{prefix}.{i}" for i in range(1, 255)]
    with ThreadPoolExecutor(max_workers=64) as ex:
        hits = [ip for ip, ok in zip(ips, ex.map(lambda ip: port_open(ip, 9100, 0.6), ips)) if ok]
    rc, out, _ = run(["ip", "neigh"], timeout=5)
    for line in out.splitlines():
        parts = line.split()
        if mac and mac.lower() in line.lower() and parts and parts[0] in hits:
            return parts[0], hits
    return None, hits


# --------------------------------------------------------------------------- Update über GitHub
UPDATE_CONF = os.path.join(os.path.dirname(os.path.realpath(__file__)), "update.conf")


def update_settings():
    """update.conf (vom Veröffentlichungs-Skript angelegt): {"repo": "user/repo", "product": "t50"}."""
    try:
        with open(UPDATE_CONF) as fh:
            conf = json.load(fh)
        return conf if conf.get("repo") and conf.get("product") else None
    except (OSError, ValueError):
        return None


def check_for_update(current_version):
    """Sucht auf GitHub das neueste Release <product>-vN. Rückgabe (version, url, seite, text) oder None."""
    conf = update_settings()
    if not conf:
        return None
    req = urllib.request.Request(
        f"https://api.github.com/repos/{conf['repo']}/releases?per_page=50",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "label-printers-updater"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        releases = json.load(resp)
    best = None
    for rel in releases:
        if rel.get("draft") or rel.get("prerelease"):
            continue
        m = re.fullmatch(rf"{re.escape(conf['product'])}-v(\d+)", rel.get("tag_name", ""))
        if not m:
            continue
        asset = next((a["browser_download_url"] for a in rel.get("assets", [])
                      if a.get("name", "").endswith(".tar.gz")), None)
        if asset and (best is None or int(m.group(1)) > best[0]):
            best = (int(m.group(1)), asset, rel.get("html_url", ""), rel.get("body") or "")
    cur = int(re.sub(r"\D", "", current_version) or 0)
    return best if best and best[0] > cur else None


def install_update(url):
    """Paket herunterladen, entpacken und setup.sh in einem Terminalfenster starten."""
    import shutil
    import tarfile
    work = tempfile.mkdtemp(prefix="label-printers-update-")
    archive = os.path.join(work, "paket.tar.gz")
    urllib.request.urlretrieve(url, archive)
    with tarfile.open(archive) as tf:
        try:
            tf.extractall(work, filter="data")
        except TypeError:                     # ältere Python-Versionen
            tf.extractall(work)
    setup = next((os.path.join(root, "setup.sh") for root, _d, files in os.walk(work) if "setup.sh" in files), None)
    if not setup:
        raise RuntimeError("Im Update-Paket fehlt setup.sh")
    os.chmod(setup, 0o755)
    cmd = (f'cd "{os.path.dirname(setup)}" && ./setup.sh; echo; '
           f'read -r -p "Fertig – Enter schließt dieses Fenster " _')
    for term in (["gnome-terminal", "--", "bash", "-c", cmd], ["ptyxis", "--", "bash", "-c", cmd],
                 ["kgx", "--", "bash", "-c", cmd], ["konsole", "-e", "bash", "-c", cmd],
                 ["xfce4-terminal", "-x", "bash", "-c", cmd], ["x-terminal-emulator", "-e", "bash", "-c", cmd],
                 ["xterm", "-e", "bash", "-c", cmd]):
        if shutil.which(term[0]):
            subprocess.Popen(term, start_new_session=True)
            return setup
    raise RuntimeError(f"Kein Terminalprogramm gefunden. Bitte von Hand ausführen:\n{os.path.dirname(setup)}/setup.sh")


# --------------------------------------------------------------------------- widgets
class FixedWidthBox(Gtk.Box):
    """Box mit fester Breite: meldet GTK immer genau `width` – egal wie breit der Inhalt sein möchte."""

    def __init__(self, width, **kw):
        super().__init__(**kw)
        self._fixed_w = width

    def do_get_preferred_width(self):
        return self._fixed_w, self._fixed_w

    def do_get_preferred_width_for_height(self, _height):
        return self._fixed_w, self._fixed_w


# --------------------------------------------------------------------------- window
class LabelPrintWindow(Gtk.Window):
    def __init__(self):
        super().__init__(title=APP_NAME)
        self.set_default_size(800, 600)
        self.set_icon_name("printer")
        self.cfg = load_config()
        self.tmpdir = tempfile.TemporaryDirectory(prefix="420b-label-print-")
        self.selected_file = None
        self.print_file = None
        self.preview_pixbuf = None
        self.preview_pixbuf_oriented = None
        self.option_combos = {}
        self._loading = False

        self.connect("destroy", self.on_destroy)
        self.connect("key-press-event", self.on_key_press)

        header = Gtk.HeaderBar(show_close_button=True, title=APP_NAME, subtitle=f"vretti 420B · {APP_VERSION}")
        self.set_titlebar(header)
        self.spinner = Gtk.Spinner()
        header.pack_end(self.spinner)
        reload_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON)
        reload_btn.set_tooltip_text("Status aktualisieren")
        reload_btn.connect("clicked", lambda *_: self.refresh_status())
        header.pack_end(reload_btn)
        open_btn = Gtk.Button(label="Datei öffnen…")
        open_btn.connect("clicked", self.on_open_file)
        header.pack_start(open_btn)
        test_btn = Gtk.Button(label="Testseite")
        test_btn.set_tooltip_text("Infoseite auf EIN Etikett: Verbindung, IP, MAC, Seriennummer, Format, Schwärze …")
        test_btn.connect("clicked", self.on_info_label)
        header.pack_start(test_btn)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(outer)
        # Hinweisleiste für Updates (ausgeblendet, bis ein Update gefunden wird)
        self._update = None
        self.update_bar = Gtk.InfoBar(message_type=Gtk.MessageType.INFO)
        self.update_bar.set_show_close_button(True)
        self.update_label = Gtk.Label(label="")
        self.update_bar.get_content_area().add(self.update_label)
        self.update_bar.add_button("Jetzt installieren", 1)
        self.update_bar.connect("response", self.on_update_bar)
        self.update_bar.set_no_show_all(True)
        outer.pack_start(self.update_bar, False, False, 0)
        main = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        outer.pack_start(main, True, True, 0)

        # ---------- linke Seite: Einstellungen in Reitern (feste, schmale Breite)
        left = FixedWidthBox(SIDEBAR_W, orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=10)
        left.set_hexpand(False)
        main.pack_start(left, False, False, 0)
        main.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False, False, 0)

        self.file_label = Gtk.Label(label="Keine Datei gewählt – Datei öffnen oder hierher ziehen")
        self.file_label.set_xalign(0)
        self.file_label.set_ellipsize(3)
        left.pack_start(self.file_label, False, False, 0)

        nb = Gtk.Notebook()
        nb.set_scrollable(True)
        left.pack_start(nb, True, True, 0)
        nb.append_page(self._page_print(), Gtk.Label(label="Drucken"))
        nb.append_page(self._page_quality(), Gtk.Label(label="Qualität & Medium"))
        nb.append_page(self._page_connection(), Gtk.Label(label="Verbindung"))
        nb.append_page(self._page_tools(), Gtk.Label(label="Werkzeuge"))

        self.print_btn = Gtk.Button()
        lbl = Gtk.Label()
        lbl.set_markup("<b>DRUCKEN</b>")
        self.print_btn.add(lbl)
        self.print_btn.get_style_context().add_class("suggested-action")
        self.print_btn.get_style_context().add_class("big-print")
        self.print_btn.set_sensitive(False)
        self.print_btn.connect("clicked", self.on_print)
        left.pack_start(self.print_btn, False, False, 0)

        self.status = Gtk.Label(label="Bereit")
        self.status.set_xalign(0)
        self.status.set_line_wrap(True)
        left.pack_start(self.status, False, False, 0)

        # ---------- rechte Seite: Vorschau
        # ---------- rechte Seite: Vorschau in Etikettengröße
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=12)
        right.set_hexpand(False)
        main.pack_start(right, False, False, 0)
        self.preview_caption = Gtk.Label()
        self.preview_caption.set_xalign(0.5)
        right.pack_start(self.preview_caption, False, False, 0)
        # Vorschau genau so groß wie das Etikett – das Fenster passt sich an, kein leerer Rand
        self.preview_area = Gtk.Box()
        right.pack_start(self.preview_area, False, False, 0)
        self.image = Gtk.Image()
        self.image.set_halign(Gtk.Align.START)
        self.image.set_valign(Gtk.Align.START)
        self.preview_area.pack_start(self.image, False, False, 0)

        # Drag & drop
        self.drag_dest_set(Gtk.DestDefaults.ALL, [Gtk.TargetEntry.new("text/uri-list", 0, 0)], Gdk.DragAction.COPY)
        self.connect("drag-data-received", self.on_drag_data_received)

        # Umbrechende/gekürzte Texte begrenzen, sonst wird die linke Spalte so breit wie der längste Satz
        self._limit_label_width(left, 48)

        self.apply_settings_to_ui(self.cfg["settings"])
        self.refresh_status()
        GLib.timeout_add_seconds(20, lambda: (self.refresh_status(), True)[1])
        GLib.timeout_add_seconds(5, lambda: (self.check_update(), False)[1])
        GLib.timeout_add_seconds(6 * 3600, lambda: (self.check_update(), True)[1])

        if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
            GLib.idle_add(self.set_file, sys.argv[1])

    # ------------------------------------------------------------------ pages
    def _grid(self):
        g = Gtk.Grid(column_spacing=10, row_spacing=8, margin=10)
        g.set_hexpand(False)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.add(g)
        return sw, g

    def _label(self, grid, text, row, section=False):
        lab = Gtk.Label(label=text)
        lab.set_xalign(0)
        if section:
            lab.get_style_context().add_class("section")
            grid.attach(lab, 0, row, 2, 1)
        else:
            grid.attach(lab, 0, row, 1, 1)
        return lab

    def _page_print(self):
        sw, g = self._grid()
        r = 0
        self._label(g, "Drucker", r, True); r += 1
        box = Gtk.Box(spacing=12)
        self.rb_usb = Gtk.RadioButton.new_with_label(None, "USB-Kabel (420B-USB)")
        self.rb_wifi = Gtk.RadioButton.new_with_label_from_widget(self.rb_usb, "WLAN (420B-WiFi)")
        (self.rb_wifi if self.cfg["connection"] == "wifi" else self.rb_usb).set_active(True)
        self.rb_usb.connect("toggled", self.on_connection_changed)
        box.pack_start(self.rb_usb, False, False, 0)
        box.pack_start(self.rb_wifi, False, False, 0)
        g.attach(box, 0, r, 2, 1); r += 1
        self.conn_status = Gtk.Label(label="…")
        self.conn_status.set_xalign(0)
        g.attach(self.conn_status, 0, r, 2, 1); r += 1

        self._label(g, "Etikett", r, True); r += 1
        self._label(g, "Papierformat:", r)
        self.paper_combo = Gtk.ComboBoxText()
        for label, *_ in PAPER_SIZES:
            self.paper_combo.append_text(label)
        self.paper_combo.connect("changed", self.on_paper_changed)
        g.attach(self.paper_combo, 1, r, 1, 1); r += 1
        self.custom_box = Gtk.Box(spacing=6)
        self.custom_w = Gtk.SpinButton.new_with_range(10, 108, 1)
        self.custom_h = Gtk.SpinButton.new_with_range(10, 500, 1)
        self.custom_w.set_value(100)
        self.custom_h.set_value(150)
        self.custom_w.connect("value-changed", lambda *_: self.update_preview_orientation())
        self.custom_h.connect("value-changed", lambda *_: self.update_preview_orientation())
        for wdg in (Gtk.Label(label="Breite"), self.custom_w, Gtk.Label(label="× Höhe"), self.custom_h,
                    Gtk.Label(label="mm")):
            self.custom_box.pack_start(wdg, False, False, 0)
        g.attach(self.custom_box, 1, r, 1, 1); r += 1

        self._label(g, "Orientierung:", r)
        self.orientation_combo = Gtk.ComboBoxText()
        for x in ("Automatisch", "Hochformat", "Querformat"):
            self.orientation_combo.append_text(x)
        self.orientation_combo.set_active(0)
        self.orientation_combo.connect("changed", lambda *_: self.update_preview_orientation())
        g.attach(self.orientation_combo, 1, r, 1, 1); r += 1

        self.fit_check = Gtk.CheckButton(label="An Etikett anpassen (Fit to page)")
        self.fit_check.set_active(True)
        self.fit_check.connect("toggled", lambda *_: self.refresh_scaled_preview())
        g.attach(self.fit_check, 0, r, 2, 1); r += 1

        self._label(g, "Kopien:", r)
        self.copies_spin = Gtk.SpinButton.new_with_range(1, 999, 1)
        g.attach(self.copies_spin, 1, r, 1, 1); r += 1

        self._label(g, "Druckschwärze", r, True); r += 1
        self.dark_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 15, 1)
        self.dark_scale.set_digits(0)
        self.dark_scale.set_size_request(340, -1)
        for v in (0, 5, 10, 15):
            self.dark_scale.add_mark(v, Gtk.PositionType.BOTTOM, str(v))
        g.attach(self.dark_scale, 0, r, 2, 1); r += 1
        hint = Gtk.Label()
        hint.set_markup("<small>0 = sehr hell · 10 = Werkseinstellung · 15 = sehr dunkel</small>")
        hint.set_xalign(0)
        g.attach(hint, 0, r, 2, 1); r += 1
        return sw

    def _page_quality(self):
        sw, g = self._grid()
        r = 0
        self._label(g, "Medium", r, True); r += 1
        self._label(g, "Lückenhöhe:", r)
        self.gap_spin = Gtk.SpinButton.new_with_range(0, 10, 1)
        box = Gtk.Box(spacing=6)
        box.pack_start(self.gap_spin, False, False, 0)
        box.pack_start(Gtk.Label(label="mm"), False, False, 0)
        g.attach(box, 1, r, 1, 1); r += 1
        for key in ("PaperType", "MediaMethod"):
            r = self._option_row(g, key, r)

        self._label(g, "Druck", r, True); r += 1
        self._label(g, "Auflösung:", r)
        res = Gtk.Label(label="203 dpi (Druckkopf, fest)")
        res.set_xalign(0)
        g.attach(res, 1, r, 1, 1); r += 1
        for key in ("PrintSpeed", "PostAction", "Occurrence", "Origin", "MirrorImage", "NegativeImage"):
            r = self._option_row(g, key, r)

        self._label(g, "Standard", r, True); r += 1
        txt = Gtk.Label()
        txt.set_markup("<small>Speichert alle Einstellungen als Standard für <b>420B-USB</b> und <b>420B-WiFi</b>. "
                       "Dann gelten sie auch beim Drucken aus Chrome, LibreOffice usw.</small>")
        txt.set_line_wrap(True)
        txt.set_xalign(0)
        g.attach(txt, 0, r, 2, 1); r += 1
        btn = Gtk.Button(label="Als Standard für beide Drucker speichern")
        btn.connect("clicked", self.on_save_defaults)
        g.attach(btn, 0, r, 2, 1); r += 1
        btn = Gtk.Button(label="Einstellungen vom Drucker übernehmen")
        btn.connect("clicked", self.on_load_from_queue)
        g.attach(btn, 0, r, 2, 1); r += 1
        return sw

    def _option_row(self, g, key, r):
        label, choices, _ = OPTIONS[key]
        self._label(g, label + ":", r)
        combo = Gtk.ComboBoxText()
        for val, text in choices:
            combo.append(val, text)
        g.attach(combo, 1, r, 1, 1)
        self.option_combos[key] = combo
        return r + 1

    def _page_connection(self):
        sw, g = self._grid()
        r = 0
        self._label(g, "USB", r, True); r += 1
        self.usb_info = Gtk.Label(label="…")
        self.usb_info.set_xalign(0)
        g.attach(self.usb_info, 0, r, 2, 1); r += 1

        self._label(g, "WLAN", r, True); r += 1
        self._label(g, "IP-Adresse:", r)
        self.ip_entry = Gtk.Entry(text=self.cfg["wifi_ip"])
        g.attach(self.ip_entry, 1, r, 1, 1); r += 1
        self._label(g, "MAC-Adresse:", r)
        self.mac_entry = Gtk.Entry(text=self.cfg["wifi_mac"])
        self.mac_entry.set_tooltip_text("Steht auf der Selbsttest-Seite (WIFI STA MAC)")
        g.attach(self.mac_entry, 1, r, 1, 1); r += 1
        self.wifi_info = Gtk.Label(label="…")
        self.wifi_info.set_xalign(0)
        self.wifi_info.set_line_wrap(True)
        g.attach(self.wifi_info, 0, r, 2, 1); r += 1
        bbox = Gtk.Box(spacing=8)
        b = Gtk.Button(label="Testseite mit WLAN-Daten drucken (passt auf ein Etikett)")
        b.connect("clicked", self.on_info_label)
        g.attach(b, 0, r, 2, 1); r += 1
        b = Gtk.Button(label="Im Netz suchen")
        b.connect("clicked", self.on_find_wifi)
        bbox.pack_start(b, True, True, 0)
        b = Gtk.Button(label="IP übernehmen")
        b.connect("clicked", self.on_set_wifi)
        bbox.pack_start(b, True, True, 0)
        g.attach(bbox, 0, r, 2, 1); r += 1
        tip = Gtk.Label()
        tip.set_markup("<small>Tipp: Im Router für die MAC-Adresse eine feste IP reservieren, "
                       "dann ändert sich die Adresse nicht mehr.</small>")
        tip.set_line_wrap(True)
        tip.set_xalign(0)
        g.attach(tip, 0, r, 2, 1); r += 1

        self._label(g, "CUPS", r, True); r += 1
        self.cups_info = Gtk.Label(label="…")
        self.cups_info.set_xalign(0)
        g.attach(self.cups_info, 0, r, 2, 1); r += 1
        b = Gtk.Button(label="Beide Drucker in CUPS neu einrichten")
        b.connect("clicked", self.on_setup_queues)
        g.attach(b, 0, r, 2, 1); r += 1
        b = Gtk.Button(label="Angehaltenen Drucker wieder freigeben")
        b.connect("clicked", self.on_enable_queue)
        g.attach(b, 0, r, 2, 1); r += 1
        return sw

    def _page_tools(self):
        sw, g = self._grid()
        r = 0
        self._label(g, "Direkt an den Drucker (gewählte Verbindung)", r, True); r += 1
        tools = [
            ("Firmware-Selbsttest (Original)", "SELFTEST\r\n",
             "Original-Infoseite der Firmware. Sie ist länger als ein Etikett und läuft immer über die Lücke – "
             "das lässt sich beim Drucker nicht ändern. Für eine Seite auf einem Etikett: Knopf „Testseite“ oben."),
            ("Lückensensor einmessen", "GAPDETECT\r\n", "Schiebt ein paar Etiketten vor und misst die Lücke"),
            ("Etikettengröße im Drucker speichern", None, "Sendet Papierformat + Lückenhöhe an den Drucker"),
            ("Ein Etikett vorschieben", "FORMFEED\r\n", "Wie einmal die Feed-Taste drücken"),
            ("Rahmen-Testdruck", "BOX", "Rahmen 2 mm vom Rand – zeigt, ob das Format passt"),
        ]
        for title, cmd, desc in tools:
            b = Gtk.Button(label=title)
            b.set_tooltip_text(desc)
            b.connect("clicked", self.on_tool, cmd)
            g.attach(b, 0, r, 2, 1); r += 1
            d = Gtk.Label()
            d.set_markup(f"<small>{GLib.markup_escape_text(desc)}</small>")
            d.set_xalign(0)
            g.attach(d, 0, r, 2, 1); r += 1

        self._label(g, "Updates", r, True); r += 1
        conf = update_settings()
        self.update_info = Gtk.Label(label=f"GitHub: {conf['repo']}" if conf else "nicht eingerichtet (keine update.conf)")
        self.update_info.set_xalign(0)
        self.update_info.set_line_wrap(True)
        g.attach(self.update_info, 0, r, 2, 1); r += 1
        b = Gtk.Button(label="Nach Updates suchen")
        b.set_sensitive(conf is not None)
        b.connect("clicked", lambda *_: self.check_update(announce=True))
        g.attach(b, 0, r, 2, 1); r += 1

        self._label(g, "Vorschau-Maßstab", r, True); r += 1
        self._label(g, "Korrektur:", r)
        box = Gtk.Box(spacing=6)
        self.scale_spin = Gtk.SpinButton.new_with_range(50, 200, 1)
        self.scale_spin.set_value(round(float(self.cfg.get("screen_scale", 1.0)) * 100))
        self.scale_spin.connect("value-changed", self.on_screen_scale)
        box.pack_start(self.scale_spin, False, False, 0)
        box.pack_start(Gtk.Label(label="%"), False, False, 0)
        g.attach(box, 1, r, 1, 1); r += 1
        d = Gtk.Label()
        d.set_markup("<small>Lineal an den Bildschirm halten: Ist das Vorschau-Etikett nicht genau so groß wie "
                     "das echte, hier nachstellen (größer = Vorschau größer).</small>")
        d.set_line_wrap(True)
        d.set_xalign(0)
        g.attach(d, 0, r, 2, 1); r += 1
        return sw

    def on_screen_scale(self, spin):
        self.cfg["screen_scale"] = spin.get_value() / 100
        save_config(self.cfg)
        self.refresh_scaled_preview()

    # ------------------------------------------------------------------ updates
    def check_update(self, announce=False):
        if update_settings() is None:
            return

        def work():
            try:
                res, err = check_for_update(APP_VERSION), None
            except Exception as ex:  # noqa: BLE001
                res, err = None, str(ex)

            def done():
                self._update = res
                if res:
                    text = f"Update verfügbar: v{res[0]} (installiert: {APP_VERSION})"
                    self.update_label.set_text(text)
                    self.update_info.set_text(text)
                    self.update_bar.set_no_show_all(False)
                    self.update_bar.show_all()
                elif announce:
                    self.show_msg(Gtk.MessageType.INFO, "Updates",
                                  f"Keine Verbindung zu GitHub:\n{err}" if err else f"{APP_VERSION} ist die neueste Version.")
                return False

            GLib.idle_add(done)

        threading.Thread(target=work, daemon=True).start()

    def on_update_bar(self, bar, response):
        bar.hide()
        if response != 1 or not self._update:
            return
        url = self._update[1]

        def work():
            install_update(url)
            return "Update wird installiert – bitte im Terminalfenster das Passwort eingeben"

        self.bg(work, self.set_status, "Lade Update herunter …")

    # ------------------------------------------------------------------ ui helpers
    def _limit_label_width(self, widget, chars):
        if isinstance(widget, Gtk.Label):
            if widget.get_line_wrap() or widget.get_ellipsize() != 0:
                widget.set_max_width_chars(chars)
                widget.set_width_chars(1)
        if isinstance(widget, Gtk.Notebook):
            children = [widget.get_nth_page(i) for i in range(widget.get_n_pages())]
        elif isinstance(widget, Gtk.Container):
            children = widget.get_children()
        else:
            children = []
        for c in children:
            self._limit_label_width(c, chars)

    def set_status(self, text):
        self.status.set_text(text)

    def bg(self, work, done=None, busy=None):
        if busy:
            self.spinner.start()
            self.set_status(busy)

        def target():
            try:
                res = work()
            except Exception as e:  # noqa: BLE001
                res = e

            def finish():
                if busy:
                    self.spinner.stop()
                if isinstance(res, Exception):
                    self.set_status(f"Fehler: {res}")
                    self.show_msg(Gtk.MessageType.ERROR, "Fehler", str(res))
                elif done:
                    done(res)
                return False

            GLib.idle_add(finish)

        threading.Thread(target=target, daemon=True).start()

    def show_msg(self, kind, title, text):
        dlg = Gtk.MessageDialog(transient_for=self, flags=0, message_type=kind, buttons=Gtk.ButtonsType.OK, text=title)
        dlg.format_secondary_text(text)
        dlg.run()
        dlg.destroy()

    def connection(self):
        return "usb" if self.rb_usb.get_active() else "wifi"

    def queue(self):
        return QUEUES[self.connection()]

    def helper(self, *args):
        return run(["pkexec", HELPER, *args], timeout=120)

    # ------------------------------------------------------------------ settings <-> ui
    def apply_settings_to_ui(self, s):
        self._loading = True
        ps = s.get("PageSize", "100x150mm")
        idx = next((i for i, p in enumerate(PAPER_SIZES) if p[1] == ps), None)
        if idx is None:
            m = re.match(r"Custom\.(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)mm", ps)
            idx = len(PAPER_SIZES) - 1
            if m:
                self.custom_w.set_value(float(m.group(1)))
                self.custom_h.set_value(float(m.group(2)))
        self.paper_combo.set_active(idx)
        self.dark_scale.set_value(float(s.get("Darkness", 10)))
        try:
            self.gap_spin.set_value(float(s.get("GapsHeight", 3)))
        except ValueError:
            self.gap_spin.set_value(3)
        for key, combo in self.option_combos.items():
            if not combo.set_active_id(str(s.get(key, OPTIONS[key][2]))):
                combo.set_active_id(OPTIONS[key][2])
        self.on_paper_changed()
        self._loading = False

    def collect_settings(self):
        s = {
            "PageSize": self.page_size(),
            "Darkness": str(int(self.dark_scale.get_value())),
            "GapsHeight": str(int(self.gap_spin.get_value())),
        }
        for key, combo in self.option_combos.items():
            s[key] = combo.get_active_id() or OPTIONS[key][2]
        return s

    def page_size(self):
        idx = self.paper_combo.get_active()
        name = PAPER_SIZES[idx][1] if idx >= 0 else "100x150mm"
        if name == "custom":
            return f"Custom.{int(self.custom_w.get_value())}x{int(self.custom_h.get_value())}mm"
        return name

    def label_mm(self):
        idx = self.paper_combo.get_active()
        _, name, w, h = PAPER_SIZES[idx]
        if name == "custom":
            return self.custom_w.get_value(), self.custom_h.get_value()
        return w, h

    def on_paper_changed(self, *_):
        idx = self.paper_combo.get_active()
        self.custom_box.set_visible(idx >= 0 and PAPER_SIZES[idx][1] == "custom")
        self.custom_box.set_no_show_all(not self.custom_box.get_visible())
        if hasattr(self, "preview_area"):
            self.update_preview_orientation()

    def remember(self):
        self.cfg["settings"] = self.collect_settings()
        self.cfg["connection"] = self.connection()
        self.cfg["wifi_ip"] = self.ip_entry.get_text().strip()
        self.cfg["wifi_mac"] = self.mac_entry.get_text().strip().lower()
        save_config(self.cfg)

    # ------------------------------------------------------------------ status
    def refresh_status(self):
        ip = self.ip_entry.get_text().strip()

        def work():
            return {
                "usb": usb_present(),
                "wifi": port_open(ip, 9100, 1.5) if ip else False,
                "q_usb": queue_state("420B-USB"),
                "q_wifi": queue_state("420B-WiFi"),
                "uri_wifi": run(["lpstat", "-v", "420B-WiFi"], timeout=5)[1].strip(),
            }

        def done(st):
            ok = lambda b: "status-ok" if b else "status-bad"  # noqa: E731
            self.usb_info.set_text("Drucker am USB angeschlossen ✔" if st["usb"] else "Kein Drucker am USB gefunden")
            m = re.search(r"socket://([\d.]+)", st["uri_wifi"])
            cups_ip = m.group(1) if m else "–"
            self.wifi_info.set_text(
                ("Noch keine WLAN-IP eingetragen" if not ip else
                 f"Drucker unter {ip} erreichbar ✔" if st["wifi"] else f"Unter {ip} nicht erreichbar")
                + f"\nCUPS (420B-WiFi) druckt an: {cups_ip}"
                + ("" if cups_ip == ip else "  →  „IP übernehmen“ klicken"))
            self.cups_info.set_text(f"420B-USB: {st['q_usb'] or 'fehlt'}   ·   420B-WiFi: {st['q_wifi'] or 'fehlt'}")
            reach = st["usb"] if self.connection() == "usb" else st["wifi"]
            qs = st["q_usb"] if self.connection() == "usb" else st["q_wifi"]
            text = f"{self.queue()}: " + ("erreichbar" if reach else "nicht erreichbar") + f" · CUPS {qs or 'fehlt'}"
            self.conn_status.set_text(text)
            ctx = self.conn_status.get_style_context()
            ctx.remove_class("status-ok")
            ctx.remove_class("status-bad")
            ctx.add_class(ok(reach and qs == "bereit"))

        self.bg(work, done)

    def on_connection_changed(self, _btn):
        self.remember()
        self.refresh_status()

    # ------------------------------------------------------------------ connection actions
    def on_find_wifi(self, *_):
        mac = self.mac_entry.get_text().strip().lower()

        def done(r):
            ip, hits = r
            if ip:
                self.ip_entry.set_text(ip)
                self.set_status(f"vretti gefunden: {ip}")
                self.on_set_wifi()
            elif hits:
                self.show_msg(Gtk.MessageType.INFO, "Drucker-Ports gefunden",
                              "Die MAC-Adresse passte zu keinem Gerät. Geräte mit offenem Druckerport 9100:\n\n"
                              + "\n".join(hits) + "\n\nTrag die richtige IP ein und klick „IP übernehmen“.")
                self.set_status("Suche beendet")
            else:
                self.show_msg(Gtk.MessageType.WARNING, "Nichts gefunden",
                              "Kein Gerät mit Port 9100 im Netz. Ist der Drucker im WLAN? Selbsttest drucken (USB).")
                self.set_status("Suche beendet")

        self.bg(lambda: find_printer_ip(mac), done, "Suche den Drucker im Netz …")

    def on_set_wifi(self, *_):
        ip = self.ip_entry.get_text().strip()

        if not ip:
            self.show_msg(Gtk.MessageType.INFO, "WLAN-IP fehlt", "Bitte zuerst die IP-Adresse des Druckers eintragen "
                          "(steht auf der Testseite) oder „Im Netz suchen“ klicken.")
            return

        def done(r):
            rc, out, err = r
            if rc == 0:
                self.set_status(f"420B-WiFi druckt jetzt an {ip}")
                self.remember()
            else:
                self.show_msg(Gtk.MessageType.ERROR, "Fehler", (err or out).strip())
            self.refresh_status()

        self.bg(lambda: self.helper("set-wifi", ip), done, "Stelle 420B-WiFi um …")

    def on_setup_queues(self, *_):
        ip = self.ip_entry.get_text().strip()
        s = self.collect_settings()

        def work():
            r = self.helper("setup", ip or "-")
            if r[0] != 0:
                return r
            kv = [f"{k}={v}" for k, v in s.items() if not v.startswith("Custom.")]
            for q in QUEUES.values():
                self.helper("set-defaults", q, *kv)
            return r

        def done(r):
            rc, out, err = r
            if rc == 0:
                self.remember()
                self.set_status("420B-USB und 420B-WiFi eingerichtet")
            else:
                self.show_msg(Gtk.MessageType.ERROR, "Fehler", (err or out).strip())
            self.refresh_status()

        self.bg(work, done, "Richte beide Drucker ein …")

    def on_enable_queue(self, *_):
        q = self.queue()
        self.bg(lambda: (run(["cancel", "-a", q]), self.helper("enable", q))[1],
                lambda r: (self.set_status(f"{q} freigegeben"), self.refresh_status()), f"Gebe {q} frei …")

    # ------------------------------------------------------------------ defaults
    def on_save_defaults(self, *_):
        s = self.collect_settings()
        if s["PageSize"].startswith("Custom."):
            self.show_msg(Gtk.MessageType.INFO, "Hinweis",
                          "Benutzerdefinierte Größen gelten nur beim Drucken aus dieser App. "
                          "Als Standard wird das Format nicht gespeichert, alle anderen Werte schon.")
        kv = [f"{k}={v}" for k, v in s.items() if not v.startswith("Custom.")]

        def work():
            res = []
            for q in QUEUES.values():
                res.append((q, self.helper("set-defaults", q, *kv)))
            return res

        def done(res):
            bad = [f"{q}: {(r[2] or r[1]).strip()}" for q, r in res if r[0] != 0]
            if bad:
                self.show_msg(Gtk.MessageType.ERROR, "Fehler", "\n".join(bad))
            else:
                self.remember()
                self.set_status("Als Standard gespeichert (420B-USB und 420B-WiFi)")

        self.bg(work, done, "Speichere Standard …")

    def on_load_from_queue(self, *_):
        q = self.queue()

        def done(d):
            if not d:
                self.set_status(f"{q} nicht gefunden")
                return
            self.apply_settings_to_ui({**self.collect_settings(), **d})
            self.set_status(f"Einstellungen von {q} übernommen")

        self.bg(lambda: queue_defaults(q), done)

    # ------------------------------------------------------------------ tools
    def on_tool(self, _btn, cmd):
        w, h = self.label_mm()
        gap = int(self.gap_spin.get_value())
        if cmd is None:
            cmd = f"SIZE {w:g} mm,{h:g} mm\r\nGAP {gap} mm,0 mm\r\n"
        elif cmd == "BOX":
            dw, dh = int(w * 8), int(h * 8)
            cmd = (f"SIZE {w:g} mm,{h:g} mm\r\nGAP {gap} mm,0 mm\r\nDENSITY {int(self.dark_scale.get_value())}\r\n"
                   f"CLS\r\nBOX 16,16,{dw - 16},{dh - 16},4\r\n"
                   f'TEXT 40,40,"3",0,1,1,"420B Test {w:g}x{h:g} mm"\r\nPRINT 1\r\n')
        q = self.queue()

        def done(r):
            rc, out, err = r
            self.set_status(f"An {q} gesendet" if rc == 0 else f"Fehler: {(err or out).strip()}")

        self.bg(lambda: run(["lp", "-d", q, "-o", "raw"], input_data=cmd), done, f"Sende an {q} …")

    # ------------------------------------------------------------------ info label
    def on_info_label(self, *_):
        w, h = self.label_mm()
        gap = int(self.gap_spin.get_value())
        dark = int(self.dark_scale.get_value())
        s = self.collect_settings()
        q = self.queue()
        conn = "USB-Kabel" if self.connection() == "usb" else "WLAN"
        ip = self.ip_entry.get_text().strip()
        mac = self.mac_entry.get_text().strip().upper()
        conn_key = self.connection()

        def work():
            model = ""
            if conn_key == "wifi" and ip:
                try:  # Modellname direkt vom Drucker abfragen (nur über WLAN möglich)
                    with socket.create_connection((ip, 9100), timeout=2) as sock:
                        sock.sendall(b"~!T\r\n")
                        sock.settimeout(2)
                        model = sock.recv(64).decode("ascii", "ignore").strip()
                except OSError:
                    model = ""
            uri = run(["lpstat", "-v", q], timeout=5)[1].strip()
            serial = ""
            m = re.search(r"serial=([A-Za-z0-9-]+)", run(["lpstat", "-v", "420B-USB"], timeout=5)[1])
            if m:
                serial = m.group(1)
            reach = usb_present() if conn_key == "usb" else port_open(ip, 9100, 1.5)
            lines = [
                ("3", "420B INFOSEITE"),
                ("2", time.strftime("%d.%m.%Y %H:%M")),
                ("", ""),
                ("2", f"Modell:      {model or 'vretti 420B'}"),
                ("2", f"Seriennr.:   {serial or '-'}"),
                ("2", f"Verbindung:  {conn} ({q})"),
                ("2", f"Erreichbar:  {'ja' if reach else 'NEIN'}"),
                ("2", f"WLAN-IP:     {ip or '-'}  Port 9100"),
                ("2", f"WLAN-MAC:    {mac or '-'}"),
                ("2", f"CUPS:        {uri.split(':', 1)[-1].strip() if uri else '-'}"),
                ("", ""),
                ("2", f"Etikett:     {w:g} x {h:g} mm"),
                ("2", f"Luecke:      {gap} mm"),
                ("2", f"Schwaerze:   {dark} / 15"),
                ("2", f"Tempo:       {s.get('PrintSpeed')}"),
                ("2", f"Medium:      {s.get('PaperType')}"),
                ("2", f"Aufloesung:  203 dpi"),
            ]
            dw, dh = int(w * 8), int(h * 8)
            cmd = [f"SIZE {w:g} mm,{h:g} mm", f"GAP {gap} mm,0 mm", f"DENSITY {dark}", "DIRECTION 1",
                   "REFERENCE 0,0", "CLS", f"BOX 16,16,{dw - 16},{dh - 16},3"]
            y = 36
            for font, text in lines:
                if not font:
                    y += 14
                    continue
                size = 24 if font == "2" else 32
                if y + size > dh - 140:
                    break
                text = text.replace('"', "'")[: max(10, (dw - 70) // (12 if font == "2" else 16))]
                cmd.append(f'TEXT 36,{y},"{font}",0,1,1,"{text}"')
                y += size + 10
            if ip and dh >= 600:
                qr_y = min(y + 10, dh - 130)
                cmd.append(f'QRCODE {dw - 150},{qr_y},L,4,A,0,"http://{ip}"')
            cmd.append("PRINT 1")
            return run(["lp", "-d", q, "-o", "raw"], input_data="\r\n".join(cmd) + "\r\n")

        def done(r):
            rc, out, err = r
            self.set_status(f"Testseite an {q} gesendet" if rc == 0 else f"Fehler: {(err or out).strip()}")

        self.bg(work, done, f"Drucke Testseite über {q} …")

    # ------------------------------------------------------------------ files & preview
    def on_destroy(self, *_):
        try:
            self.remember()
            self.tmpdir.cleanup()
        except Exception:  # noqa: BLE001
            pass
        Gtk.main_quit()

    def on_key_press(self, _w, event):
        if event.keyval == Gdk.KEY_Escape:
            self.destroy()

    def on_open_file(self, _b):
        dlg = Gtk.FileChooserDialog(title="Dokument oder Bild auswählen", parent=self, action=Gtk.FileChooserAction.OPEN)
        dlg.add_buttons("_Abbrechen", Gtk.ResponseType.CANCEL, "_Öffnen", Gtk.ResponseType.OK)
        filt = Gtk.FileFilter()
        filt.set_name("Dokumente und Bilder")
        for pat in ("*.pdf", "*.png", "*.jpg", "*.jpeg", "*.webp", "*.bmp", "*.tif", "*.tiff", "*.odt", "*.ods",
                    "*.odp", "*.doc", "*.docx", "*.xls", "*.xlsx", "*.ppt", "*.pptx", "*.rtf", "*.txt"):
            filt.add_pattern(pat)
            filt.add_pattern(pat.upper())
        dlg.add_filter(filt)
        allf = Gtk.FileFilter()
        allf.set_name("Alle Dateien")
        allf.add_pattern("*")
        dlg.add_filter(allf)
        if dlg.run() == Gtk.ResponseType.OK:
            self.set_file(dlg.get_filename())
        dlg.destroy()

    def on_drag_data_received(self, _w, _ctx, _x, _y, data, _info, _time):
        uris = data.get_uris()
        if uris and uris[0].startswith("file://"):
            from urllib.parse import unquote, urlparse
            path = unquote(urlparse(uris[0]).path)
            if os.path.isfile(path):
                self.set_file(path)

    def set_file(self, path):
        self.selected_file = os.path.abspath(path)
        self.file_label.set_text(self.selected_file)
        self.prepare_preview()
        return False

    @staticmethod
    def is_image(path):
        return Path(path).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}

    def convert_to_pdf(self, src):
        if not shutil.which("libreoffice"):
            raise RuntimeError("Für dieses Dateiformat wird LibreOffice benötigt.\nsudo apt install libreoffice")
        outdir = self.tmpdir.name
        p = subprocess.run(["libreoffice", "--headless", "--convert-to", "pdf", "--outdir", outdir, src],
                           text=True, capture_output=True)
        expected = os.path.join(outdir, Path(src).stem + ".pdf")
        if p.returncode != 0 or not os.path.exists(expected):
            raise RuntimeError("LibreOffice konnte die Datei nicht umwandeln.\n\n" + (p.stderr or p.stdout or ""))
        return expected

    def prepare_preview(self):
        if not self.selected_file:
            return
        self.print_btn.set_sensitive(False)
        src = self.selected_file

        def work():
            if self.is_image(src):
                return src, src
            pdf = src if Path(src).suffix.lower() == ".pdf" else self.convert_to_pdf(src)
            if not shutil.which("pdftoppm"):
                raise RuntimeError("Für die PDF-Vorschau fehlt pdftoppm.\nsudo apt install poppler-utils")
            stem = os.path.join(self.tmpdir.name, "preview")
            p = subprocess.run(["pdftoppm", "-f", "1", "-singlefile", "-png", "-r", "110", pdf, stem],
                               text=True, capture_output=True)
            if p.returncode != 0 or not os.path.exists(stem + ".png"):
                raise RuntimeError("PDF-Vorschau konnte nicht erzeugt werden.\n\n" + (p.stderr or ""))
            return pdf, stem + ".png"

        def done(r):
            self.print_file, png = r
            self.preview_pixbuf = GdkPixbuf.Pixbuf.new_from_file(png)
            self.update_preview_orientation()
            self.print_btn.set_sensitive(True)
            self.set_status("Bereit zum Drucken.")

        self.bg(work, done, "Vorschau wird erzeugt …")

    def chosen_orientation(self):
        txt = self.orientation_combo.get_active_text() or "Automatisch"
        if txt == "Hochformat":
            return "portrait"
        if txt == "Querformat":
            return "landscape"
        if self.preview_pixbuf and self.preview_pixbuf.get_width() > self.preview_pixbuf.get_height():
            return "landscape"
        return "portrait"

    def needs_rotation(self):
        """Inhalt um 90° drehen, wenn Inhalts- und Etikettenausrichtung nicht passen."""
        w, h = self.label_mm()
        return (self.chosen_orientation() == "landscape") != (w > h)

    def update_preview_orientation(self):
        pb = self.preview_pixbuf
        if pb and self.needs_rotation():
            pb = pb.rotate_simple(GdkPixbuf.PixbufRotation.COUNTERCLOCKWISE)
        self.preview_pixbuf_oriented = pb
        self.refresh_scaled_preview()

    def screen_px_per_mm(self):
        """Echte Pixeldichte des Monitors, auf dem das Fenster liegt (aus den Monitor-Daten)."""
        try:
            display = Gdk.Display.get_default()
            gwin = self.get_window()
            mon = display.get_monitor_at_window(gwin) if gwin else (display.get_primary_monitor() or display.get_monitor(0))
            geo = mon.get_geometry()
            wmm, hmm = mon.get_width_mm(), mon.get_height_mm()
            if wmm and wmm > 50:
                f = geo.width / wmm
                if hmm and hmm > 50:
                    f = (f + geo.height / hmm) / 2
                return f * float(self.cfg.get("screen_scale", 1.0))
        except Exception:  # noqa: BLE001
            pass
        return 96 / 25.4 * float(self.cfg.get("screen_scale", 1.0))

    def screen_workarea(self):
        try:
            display = Gdk.Display.get_default()
            gwin = self.get_window()
            mon = display.get_monitor_at_window(gwin) if gwin else (display.get_primary_monitor() or display.get_monitor(0))
            wa = mon.get_workarea()
            return wa.width, wa.height
        except Exception:  # noqa: BLE001
            return 1600, 900

    def refresh_scaled_preview(self):
        """Zeichnet ein weißes Etikett im echten Seitenverhältnis und setzt den Inhalt hinein."""
        if not hasattr(self, "preview_area"):
            return
        lw, lh = self.label_mm()
        if lw <= 0 or lh <= 0:
            return
        real = self.screen_px_per_mm()                 # Bildschirm-Pixel pro echtem Millimeter
        work_w, work_h = self.screen_workarea()
        max_w = max(150, work_w - SIDEBAR_W - 120)     # Platz neben der linken Spalte
        max_h = max(200, work_h - 160)                 # Platz unter Titel- und Beschriftungszeile
        px_per_mm = min(real, max_w / lw, max_h / lh)  # Echtgröße, nur verkleinern wenn der Bildschirm zu klein ist
        zoom = px_per_mm / real
        W, H = max(1, int(lw * px_per_mm)), max(1, int(lh * px_per_mm))
        border = 2
        label = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, W, H)
        label.fill(0x888888FF)                      # Rand
        inner = label.new_subpixbuf(border, border, W - 2 * border, H - 2 * border)
        inner.fill(0xFFFFFFFF)                      # Etikett weiß
        pb = self.preview_pixbuf_oriented
        if pb is not None:
            margin = int(2 * px_per_mm)             # 2 mm Rand wie im Druck
            box_w, box_h = W - 2 * margin, H - 2 * margin
            pw, ph = pb.get_width(), pb.get_height()
            scale = min(box_w / pw, box_h / ph)
            if not self.fit_check.get_active():
                scale = min(scale, px_per_mm * 25.4 / 203 * 2)  # grob: ohne Anpassen nicht vergrößern
            sw, sh = max(1, int(pw * scale)), max(1, int(ph * scale))
            scaled = pb.scale_simple(sw, sh, GdkPixbuf.InterpType.BILINEAR)
            if scaled.get_has_alpha():
                bg = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, sw, sh)
                bg.fill(0xFFFFFFFF)
                scaled.composite(bg, 0, 0, sw, sh, 0, 0, 1, 1, GdkPixbuf.InterpType.BILINEAR, 255)
                scaled = bg
            scaled.copy_area(0, 0, sw, sh, label, (W - sw) // 2, (H - sh) // 2)
        self.image.set_from_pixbuf(label)
        self.preview_caption.set_size_request(W, -1)
        self.preview_caption.set_line_wrap(True)
        GLib.idle_add(lambda: self.resize(1, 1) and False)   # Fenster auf Inhalt verkleinern
        rot = "  ·  Inhalt um 90° gedreht" if (pb is not None and self.needs_rotation()) else ""
        size_txt = "Originalgröße 1:1" if zoom > 0.995 else f"verkleinert auf {zoom * 100:.0f} % (Bildschirm zu klein)"
        self.preview_caption.set_markup(f"<b>Vorschau {lw:g} × {lh:g} mm</b> · {size_txt}{rot}")

    # ------------------------------------------------------------------ print
    def on_print(self, _b):
        if not self.print_file:
            return
        s = self.collect_settings()
        q = self.queue()
        orientation = "4" if self.needs_rotation() else "3"
        cmd = ["lp", "-d", q, "-n", str(int(self.copies_spin.get_value())),
               "-o", f"orientation-requested={orientation}", "-o", "Resolution=203dpi"]
        if s["PageSize"].startswith("Custom."):
            cmd += ["-o", f"media={s['PageSize']}"]
        else:
            cmd += ["-o", f"PageSize={s['PageSize']}"]
        for k, v in s.items():
            if k != "PageSize":
                cmd += ["-o", f"{k}={v}"]
        if self.fit_check.get_active():
            cmd += ["-o", "fit-to-page"]
        cmd.append(self.print_file)
        self.remember()

        def done(r):
            rc, out, err = r
            if rc == 0:
                self.set_status((out.strip() or "Druckauftrag gesendet") + f"  ({q})")
            else:
                self.set_status("Druckfehler")
                self.show_msg(Gtk.MessageType.ERROR, "Druckfehler", (err or out).strip())

        self.bg(lambda: run(cmd), done, f"Sende an {q} …")


def main():
    settings = Gtk.Settings.get_default()
    if settings:
        settings.set_property("gtk-application-prefer-dark-theme", True)
    prov = Gtk.CssProvider()
    prov.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), prov,
                                             Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    win = LabelPrintWindow()
    win.show_all()
    win.on_paper_changed()
    win.connect("map-event", lambda *_: win.refresh_scaled_preview())
    Gtk.main()


if __name__ == "__main__":
    main()
