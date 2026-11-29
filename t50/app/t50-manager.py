#!/usr/bin/env python3
"""T50 Manager – Oberfläche für den Katasymbol T50M Pro (Supvan T50) unter Ubuntu.

Wählt USB oder Bluetooth, richtet den Druckdienst (supvan-printer-app) passend
ein und legt den Drucker dauerhaft in CUPS an.
"""
import json
import os
import re
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request
from datetime import datetime

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk  # noqa: E402  (Gtk zuerst laden)
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib  # noqa: E402

APP_ID = "io.github.labelprinters.T50Manager"
SERVICE = "supvan-printer-app"
APP_URL = "http://localhost:8631/"
HELPER = "/usr/local/lib/t50-manager/t50-cups-helper"
CONFIG_DIR = os.path.expanduser("~/.config/t50-manager")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
DROPIN_DIR = os.path.expanduser(f"~/.config/systemd/user/{SERVICE}.service.d")
DROPIN_FILE = os.path.join(DROPIN_DIR, "t50-manager.conf")

TRANSPORTS = [("auto", "Automatisch (USB bevorzugt)"), ("usb", "USB-Kabel"), ("bt", "Bluetooth")]
DEFAULT_CONFIG = {"transport": "auto", "media": "", "queue": "", "bt_address": "", "screen_scale": 1.0,
                  "editor": {}}
APP_VERSION = "v10"
SIDEBAR_W = 430
DPI = 203                       # Druckkopf T50M Pro
ALIGN = ["Links", "Mitte", "Rechts"]

STATE_NAMES = {3: "Bereit", 4: "Druckt …", 5: "Angehalten"}
REASON_NAMES = {
    "offline-report": "nicht erreichbar (aus / Akku leer?)",
    "media-empty": "keine Etiketten",
    "media-empty-report": "keine Etiketten",
    "media-low": "Etiketten fast leer",
    "media-low-report": "Etiketten fast leer",
    "media-jam": "Papierstau",
    "cover-open": "Deckel offen",
    "cover-open-report": "Deckel offen",
    "marker-supply-low": "Akku/Vorrat niedrig",
}


# --------------------------------------------------------------------------- helpers
def run(cmd, timeout=60, env=None):
    """Run a command, return (returncode, stdout, stderr)."""
    e = dict(os.environ)
    e["LC_ALL"] = "C"
    if env:
        e.update(env)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=e)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", f"{cmd[0]} nicht gefunden"
    except subprocess.TimeoutExpired:
        return 124, "", "Zeitüberschreitung"


def load_config():
    try:
        with open(CONFIG_FILE) as f:
            return {**DEFAULT_CONFIG, **json.load(f)}
    except (OSError, ValueError):
        return dict(DEFAULT_CONFIG)


def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_FILE, "w") as f:
        json.dump(cfg, f, indent=2)


def discover_devices():
    """`supvan-cli discover` → list of dicts {kind, model, serial, target}."""
    rc, out, err = run(["supvan-cli", "discover"], timeout=40)
    devices = []
    for line in out.splitlines():
        parts = re.split(r"\s{2,}", line.strip())
        if len(parts) == 4 and parts[0] in ("USB", "BT", "BLE"):
            devices.append({"kind": parts[0], "model": parts[1], "serial": parts[2], "target": parts[3]})
    return devices


def app_printers():
    """Printers the supvan-printer-app currently serves: list of (name, ipp_uri)."""
    try:
        html = urllib.request.urlopen(APP_URL, timeout=3).read().decode("utf-8", "replace")
    except OSError:
        return []
    found = re.findall(r"<code>(ipp://[^<\s]+/ipp/print/([A-Za-z0-9_]+))</code>", html)
    return [(name, uri) for uri, name in found]


def ipp_get_attrs(uri, attrs):
    """Minimal IPP Get-Printer-Attributes. Returns {name: [values]}."""

    def attr(tag, name, value):
        n, v = name.encode(), value.encode()
        return struct.pack(">BH", tag, len(n)) + n + struct.pack(">H", len(v)) + v

    body = struct.pack(">BBHI", 2, 0, 0x000B, 1) + b"\x01"
    body += attr(0x47, "attributes-charset", "utf-8")
    body += attr(0x48, "attributes-natural-language", "de")
    body += attr(0x45, "printer-uri", uri)
    for i, a in enumerate(attrs):
        body += attr(0x44, "requested-attributes" if i == 0 else "", a)
    body += b"\x03"
    req = urllib.request.Request(
        uri.replace("ipp://", "http://", 1), data=body, headers={"Content-Type": "application/ipp"}
    )
    data = urllib.request.urlopen(req, timeout=5).read()
    res, last, i = {}, None, 8
    while i < len(data):
        tag = data[i]
        i += 1
        if tag == 0x03:
            break
        if tag < 0x10:
            continue
        nl = struct.unpack(">H", data[i : i + 2])[0]
        i += 2
        name = data[i : i + nl].decode("utf-8", "replace")
        i += nl
        vl = struct.unpack(">H", data[i : i + 2])[0]
        i += 2
        val = data[i : i + vl]
        i += vl
        if tag in (0x34, 0x37, 0x4A):  # collections: not needed here
            last = name or last
            continue
        if name:
            last = name
        if tag in (0x21, 0x23) and vl == 4:
            v = struct.unpack(">i", val)[0]
        elif tag == 0x22:
            v = bool(val[0]) if val else False
        else:
            v = val.decode("utf-8", "replace")
        res.setdefault(last, []).append(v)
    return res


def page_sizes(queue):
    rc, out, _ = run(["lpoptions", "-p", queue, "-l"], timeout=10)
    for line in out.splitlines():
        if line.startswith("PageSize"):
            vals = line.split(":", 1)[1].split()
            default = next((v[1:] for v in vals if v.startswith("*")), "")
            return [v.lstrip("*") for v in vals if not v.lstrip("*").startswith("Custom")], default
    return [], ""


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


# --------------------------------------------------------------------------- widgets & rendering
class FixedWidth(Gtk.Widget):
    """Hülle mit fester Breite: die linke Spalte ist immer genau `width` Pixel breit."""

    def __init__(self, child, width):
        super().__init__()
        self._w = width
        self._child = child
        child.set_parent(self)
        self.set_vexpand(True)
        self.set_hexpand(False)

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return self._w, self._w, -1, -1
        mn, nat, _, _ = self._child.measure(orientation, self._w)
        return mn, nat, -1, -1

    def do_size_allocate(self, width, height, baseline):
        self._child.allocate(width, height, baseline, None)


def media_mm(media):
    m = re.search(r"(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)mm", media or "")
    return (float(m.group(1)), float(m.group(2))) if m else (40.0, 30.0)


ASSET_DIR = os.path.join(CONFIG_DIR, "bilder")
LABEL_DIR = os.path.expanduser("~/t50-manager/etiketten")   # gespeicherte Etiketten-Bilder
_img_cache = {}


def _pango():
    gi.require_version("Pango", "1.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Pango, PangoCairo
    return Pango, PangoCairo


def bw_image(path, threshold):
    """Bild in reines Schwarz-Weiß wandeln (Transparenz = weiß). Ergebnis wird zwischengespeichert."""
    out = f"{os.path.splitext(path)[0]}_sw{int(threshold)}.png"
    if os.path.exists(out) and os.path.getmtime(out) >= os.path.getmtime(path):
        return out
    pb = GdkPixbuf.Pixbuf.new_from_file(path)
    w, h = pb.get_width(), pb.get_height()
    bg = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, w, h)
    bg.fill(0xFFFFFFFF)
    pb.composite(bg, 0, 0, w, h, 0, 0, 1, 1, GdkPixbuf.InterpType.NEAREST, 255)
    rs, src = bg.get_rowstride(), bg.get_pixels()
    dst = bytearray(w * h * 3)
    t = int(threshold)
    for y in range(h):
        row = y * rs
        o = y * w * 3
        for x in range(w):
            i = row + x * 3
            v = 0 if (src[i] * 299 + src[i + 1] * 587 + src[i + 2] * 114) // 1000 < t else 255
            dst[o] = dst[o + 1] = dst[o + 2] = v
            o += 3
    GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bytes(dst)), GdkPixbuf.Colorspace.RGB, False, 8, w, h,
                                    w * 3).savev(out, "png", [], [])
    return out


def _image_surface(path):
    import cairo
    key = (path, os.path.getmtime(path))
    if key not in _img_cache:
        if path.lower().endswith(".png"):
            surf = cairo.ImageSurface.create_from_png(path)
        else:  # andere Formate über GdkPixbuf nach PNG
            tmp = os.path.splitext(path)[0] + "_conv.png"
            GdkPixbuf.Pixbuf.new_from_file(path).savev(tmp, "png", [], [])
            surf = cairo.ImageSurface.create_from_png(tmp)
        _img_cache[key] = surf
    return _img_cache[key]


def draw_elements(cr, design, ppm):
    """Zeichnet alle Elemente; ppm = Pixel pro Millimeter (Bildschirm oder Druck)."""
    Pango, PangoCairo = _pango()
    for el in design.get("elements", []):
        x, y, w, h = (el["x"] * ppm, el["y"] * ppm, el["w"] * ppm, el["h"] * ppm)
        t = el["type"]
        cr.save()
        cr.rectangle(x, y, w, h)
        cr.clip()
        if t == "image" and el.get("path") and os.path.exists(el["path"]):
            path = bw_image(el["path"], el.get("threshold", 160)) if el.get("bw") else el["path"]
            img = _image_surface(path)
            cr.translate(x, y)
            cr.scale(w / img.get_width(), h / img.get_height())
            cr.set_source_surface(img, 0, 0)
            cr.paint()
        elif t == "text" and el.get("text", "").strip():
            cr.set_source_rgb(0, 0, 0)
            layout = PangoCairo.create_layout(cr)
            layout.set_width(int(w * Pango.SCALE))
            layout.set_wrap(Pango.WrapMode.WORD_CHAR)
            layout.set_alignment([Pango.Alignment.LEFT, Pango.Alignment.CENTER,
                                  Pango.Alignment.RIGHT][el.get("align", 0)])
            layout.set_text(el["text"], -1)
            size_pt = float(el.get("size", 10))
            while True:
                fd = Pango.FontDescription.from_string(el.get("font", "Sans"))
                fd.set_weight(Pango.Weight.BOLD if el.get("bold") else Pango.Weight.NORMAL)
                fd.set_style(Pango.Style.ITALIC if el.get("italic") else Pango.Style.NORMAL)
                fd.set_absolute_size(max(1.0, size_pt * 25.4 / 72 * ppm) * Pango.SCALE)
                layout.set_font_description(fd)
                _, lg = layout.get_pixel_extents()
                if not el.get("autofit", True) or lg.height <= h or size_pt <= 3:
                    break
                size_pt -= 0.5
            _, lg = layout.get_pixel_extents()
            cr.move_to(x, y + max(0, (h - lg.height) / 2))
            PangoCairo.show_layout(cr, layout)
        elif t == "qr" and el.get("data", "").strip():
            try:
                import qrcode
            except ImportError:
                cr.restore()
                raise RuntimeError("Für QR-Codes fehlt python3-qrcode (sudo apt install python3-qrcode)")
            q = qrcode.QRCode(border=0, error_correction=qrcode.constants.ERROR_CORRECT_M)
            q.add_data(el["data"])
            q.make(fit=True)
            mat = q.get_matrix()
            n = len(mat)
            mod = min(w, h) / n
            cr.set_source_rgb(0, 0, 0)
            for r, row in enumerate(mat):
                for c, v in enumerate(row):
                    if v:
                        cr.rectangle(x + c * mod, y + r * mod, mod + 0.3, mod + 0.3)
            cr.fill()
        cr.restore()
    if design.get("frame"):
        lw = max(1.0, 0.4 * ppm)
        cr.set_source_rgb(0, 0, 0)
        cr.set_line_width(lw)
        W, H = design["_w"] * ppm, design["_h"] * ppm
        m = 1.0 * ppm
        cr.rectangle(m, m, W - 2 * m, H - 2 * m)
        cr.stroke()


def render_design(design, w_mm, h_mm, path, dpi=DPI):
    """Etikett in Druckauflösung als PNG speichern."""
    import cairo
    ppm = dpi / 25.4
    W, H = max(8, int(round(w_mm * ppm))), max(8, int(round(h_mm * ppm)))
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    cr = cairo.Context(surf)
    cr.set_source_rgb(1, 1, 1)
    cr.paint()
    draw_elements(cr, {**design, "_w": w_mm, "_h": h_mm}, ppm)
    surf.write_to_png(path)
    return path


PNG_KEY = b"t50-design"


def embed_design_in_png(png_path, design):
    """Bearbeitbares Etikett: Design + eingebettete Bilder als zTXt-Block ins PNG schreiben.
    Das PNG bleibt ein ganz normales Bild, der T50 Manager kann es aber wieder öffnen und bearbeiten."""
    import base64
    import zlib
    images = {}
    d = json.loads(json.dumps(design))
    for el in d.get("elements", []):
        if el.get("type") == "image" and el.get("path") and os.path.exists(el["path"]):
            name = os.path.basename(el["path"])
            with open(el["path"], "rb") as fh:
                images[name] = base64.b64encode(fh.read()).decode("ascii")
            el["path"] = name
    payload = json.dumps({"version": 1, "design": d, "images": images}).encode("utf-8")
    data = PNG_KEY + b"\0\0" + zlib.compress(payload, 9)
    chunk = struct.pack(">I", len(data)) + b"zTXt" + data + struct.pack(">I", zlib.crc32(b"zTXt" + data) & 0xFFFFFFFF)
    with open(png_path, "rb") as fh:
        png = fh.read()
    pos = png.rfind(b"IEND") - 4
    with open(png_path, "wb") as fh:
        fh.write(png[:pos] + chunk + png[pos:])


def png_has_design(png_path):
    try:
        with open(png_path, "rb") as fh:
            return PNG_KEY + b"\0" in fh.read()
    except OSError:
        return False


def read_design_from_png(png_path):
    """Liest ein eingebettetes Design aus einem PNG (oder None, wenn keins enthalten ist)."""
    import base64
    import zlib
    with open(png_path, "rb") as fh:
        png = fh.read()
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    i = 8
    while i + 8 <= len(png):
        ln, typ = struct.unpack(">I4s", png[i:i + 8])
        data = png[i + 8:i + 8 + ln]
        if typ == b"zTXt" and data.startswith(PNG_KEY + b"\0"):
            payload = json.loads(zlib.decompress(data[len(PNG_KEY) + 2:]).decode("utf-8"))
            os.makedirs(ASSET_DIR, exist_ok=True)
            design = payload["design"]
            for el in design.get("elements", []):
                if el.get("type") == "image" and el.get("path") in payload.get("images", {}):
                    dst = os.path.join(ASSET_DIR, f"bild_{int(time.time() * 1000)}_{el['path']}")
                    with open(dst, "wb") as out:
                        out.write(base64.b64decode(payload["images"][el["path"]]))
                    el["path"] = dst
            return design
        i += 12 + ln
    return None


def default_design(old):
    """Startinhalt (übernimmt den Text aus der alten Editor-Version)."""
    text = (old or {}).get("text", "Text")
    return {"frame": False, "elements": [
        {"type": "text", "x": 2, "y": 2, "w": 36, "h": 26, "text": text, "font": "Sans", "size": 12,
         "bold": True, "align": 1, "autofit": True}]}


# --------------------------------------------------------------------------- window
class T50Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="T50 Manager")
        self.set_default_size(SIDEBAR_W + 320, 820)
        self.cfg = load_config()
        self.design = self.cfg.get("design") or default_design(self.cfg.get("editor"))
        self.selected = None          # Index des ausgewählten Elements
        self._drag = None
        self._loading_props = False
        self.history = []             # Rückgängig
        self.future = []              # Wiederherstellen
        self._burst = False
        self.tmpdir = tempfile.TemporaryDirectory(prefix="t50-manager-")
        self.file_path = None
        self.file_pixbuf = None
        self.print_source = None
        self._render_pending = False
        self.devices = []
        self.device_rows = []
        self.sizes = []
        self.busy = False
        self._chooser = None

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        header = Adw.HeaderBar()
        self.title = Adw.WindowTitle(title="T50 Manager", subtitle=f"Katasymbol T50M Pro · {APP_VERSION}")
        header.set_title_widget(self.title)
        self.spinner = Gtk.Spinner()
        header.pack_start(self.spinner)
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Status aktualisieren")
        refresh.connect("clicked", lambda *_: self.refresh_all())
        header.pack_end(refresh)
        box.append(header)
        self._update = None
        self.update_banner = None
        if hasattr(Adw, "Banner"):
            self.update_banner = Adw.Banner(title="", button_label="Jetzt installieren")
            self.update_banner.connect("button-clicked", self.on_install_update)
            box.append(self.update_banner)

        self.toasts = Adw.ToastOverlay()
        self.toasts.set_vexpand(True)
        box.append(self.toasts)
        main = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.toasts.set_child(main)
        self.set_content(box)

        # linke Spalte: Reiter "Drucker" / "Editor" + DRUCKEN
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.stack = Gtk.Stack()
        self.stack.set_vexpand(True)
        switcher = Gtk.StackSwitcher(stack=self.stack)
        switcher.set_halign(Gtk.Align.CENTER)
        switcher.set_margin_top(8)
        left.append(switcher)
        left.append(self.stack)
        page = Adw.PreferencesPage()
        self.stack.add_titled(page, "drucker", "Drucker")
        edit_page = Adw.PreferencesPage()
        self.stack.add_titled(edit_page, "editor", "Editor")
        self.stack.connect("notify::visible-child-name", lambda *_: self.update_preview())

        # Kopien (1–20) + DRUCKEN – gilt für Editor und Datei
        bar = Gtk.Box(spacing=8)
        bar.set_margin_start(12)
        bar.set_margin_end(12)
        bar.append(Gtk.Label(label="Kopien:"))
        self.spin_copies = Gtk.SpinButton.new_with_range(1, 20, 1)
        self.spin_copies.set_numeric(True)
        self.spin_copies.set_value(1)
        self.spin_copies.set_valign(Gtk.Align.CENTER)
        bar.append(self.spin_copies)
        self.print_btn = Gtk.Button(label="DRUCKEN")
        self.print_btn.add_css_class("suggested-action")
        self.print_btn.add_css_class("pill")
        self.print_btn.set_hexpand(True)
        self.print_btn.connect("clicked", self.on_print_job)
        bar.append(self.print_btn)
        left.append(bar)
        self.job_status = Gtk.Label(label="Datei wählen oder im Editor ein Etikett gestalten")
        self.job_status.set_wrap(True)
        self.job_status.set_xalign(0)
        self.job_status.set_margin_start(14)
        self.job_status.set_margin_bottom(10)
        self.job_status.add_css_class("dim-label")
        left.append(self.job_status)
        main.append(FixedWidth(left, SIDEBAR_W))
        main.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        # rechte Seite: Vorschau in Originalgröße
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for m in ("top", "bottom", "start", "end"):
            getattr(right, f"set_margin_{m}")(14)
        self.preview_caption = Gtk.Label()
        self.preview_caption.set_use_markup(True)
        right.append(self.preview_caption)
        zoom_box = Gtk.Box(spacing=6)
        zoom_box.set_halign(Gtk.Align.CENTER)
        zoom_box.append(Gtk.Label(label="Ansicht:"))
        self.zoom_dd = Gtk.DropDown.new_from_strings(["1:1 Originalgröße", "2×", "3×"])
        self.zoom_dd.connect("notify::selected", lambda *_: self.update_preview())
        zoom_box.append(self.zoom_dd)
        self.btn_undo = Gtk.Button(icon_name="edit-undo-symbolic", tooltip_text="Rückgängig (Strg+Z)")
        self.btn_undo.connect("clicked", lambda *_: self.undo())
        self.btn_redo = Gtk.Button(icon_name="edit-redo-symbolic", tooltip_text="Wiederherstellen (Strg+Y)")
        self.btn_redo.connect("clicked", lambda *_: self.redo())
        zoom_box.append(self.btn_undo)
        zoom_box.append(self.btn_redo)
        right.append(zoom_box)
        self.preview = Gtk.Picture()
        self.preview.set_can_shrink(False)
        self.preview.set_halign(Gtk.Align.CENTER)
        self.preview.set_valign(Gtk.Align.START)
        right.append(self.preview)
        self.canvas = Gtk.DrawingArea()
        self.canvas.set_halign(Gtk.Align.CENTER)
        self.canvas.set_valign(Gtk.Align.START)
        self.canvas.set_focusable(True)
        self.canvas.set_draw_func(self.on_canvas_draw)
        click = Gtk.GestureClick()
        click.connect("pressed", self.on_canvas_press)
        self.canvas.add_controller(click)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self.on_drag_begin)
        drag.connect("drag-update", self.on_drag_update)
        drag.connect("drag-end", lambda *_: self.save_design())
        self.canvas.add_controller(drag)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.on_canvas_key)
        self.canvas.add_controller(keys)
        right.append(self.canvas)
        hint = Gtk.Label()
        hint.set_markup("<small>Editor: Element anklicken und ziehen · Ecke unten rechts = Größe · "
                        "Strg+V = Bild einfügen · Entf = löschen · Pfeiltasten = fein verschieben</small>")
        hint.set_wrap(True)
        hint.add_css_class("dim-label")
        self.canvas_hint = hint
        right.append(hint)
        winkeys = Gtk.EventControllerKey()
        winkeys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        winkeys.connect("key-pressed", self.on_window_key)
        self.add_controller(winkeys)
        main.append(right)

        # ---- Status
        g = Adw.PreferencesGroup(title="Status")
        page.add(g)
        self.row_service = self._row(g, "Druckdienst", "…", "system-run-symbolic")
        btn = Gtk.Button(label="Neu starten", valign=Gtk.Align.CENTER)
        btn.connect("clicked", self.on_restart_service)
        self.row_service.add_suffix(btn)
        self.row_printer = self._row(g, "Drucker", "…", "printer-symbolic")
        self.row_media = self._row(g, "Etiketten", "…", "document-page-setup-symbolic")
        self.row_queue = self._row(g, "CUPS-Drucker", "…", "preferences-system-symbolic")

        # ---- Verbindung
        g = Adw.PreferencesGroup(
            title="Verbindung",
            description="Wähle, wie der Drucker angesteuert wird. „Übernehmen“ richtet "
            "Druckdienst und CUPS automatisch passend ein.",
        )
        page.add(g)
        self.combo_transport = Adw.ComboRow(title="Verbindungsart")
        self.combo_transport.set_model(Gtk.StringList.new([t[1] for t in TRANSPORTS]))
        keys = [t[0] for t in TRANSPORTS]
        self.combo_transport.set_selected(keys.index(self.cfg["transport"]) if self.cfg["transport"] in keys else 0)
        g.add(self.combo_transport)

        self.dev_expander = Adw.ExpanderRow(title="Gefundene Geräte", subtitle="noch nicht gesucht")
        self.dev_expander.set_expanded(True)
        scan = Gtk.Button(label="Suchen", valign=Gtk.Align.CENTER)
        scan.connect("clicked", lambda *_: self.scan_devices())
        self.dev_expander.add_suffix(scan) if hasattr(self.dev_expander, "add_suffix") else self.dev_expander.add_action(scan)
        g.add(self.dev_expander)

        row = self._row(g, "Bluetooth neu koppeln", "Hilft, wenn Bluetooth nach dem Einschalten hängt",
                        "bluetooth-symbolic")
        btn = Gtk.Button(label="Koppeln", valign=Gtk.Align.CENTER)
        btn.connect("clicked", self.on_repair_bt)
        row.add_suffix(btn)

        apply_row = Adw.ActionRow(title="Einstellungen übernehmen",
                                  subtitle="Druckdienst umstellen und Drucker in CUPS anlegen")
        self.btn_apply = Gtk.Button(label="Übernehmen", valign=Gtk.Align.CENTER)
        self.btn_apply.add_css_class("suggested-action")
        self.btn_apply.connect("clicked", self.on_apply)
        apply_row.add_suffix(self.btn_apply)
        g.add(apply_row)

        # ---- Drucken
        g = Adw.PreferencesGroup(title="Drucken")
        page.add(g)
        self.combo_size = Adw.ComboRow(title="Etikettengröße", subtitle="Standard für alle Programme")
        self.combo_size.set_model(Gtk.StringList.new([]))
        self.combo_size.connect("notify::selected", self.on_size_changed)
        g.add(self.combo_size)
        row = self._row(g, "Testdruck", "Druckt ein Test-Etikett über CUPS", "document-print-symbolic")
        btn = Gtk.Button(label="Drucken", valign=Gtk.Align.CENTER)
        btn.connect("clicked", self.on_test_print)
        row.add_suffix(btn)
        row = self._row(g, "Weboberfläche des Druckdienstes", APP_URL, "web-browser-symbolic")
        btn = Gtk.Button(label="Öffnen", valign=Gtk.Align.CENTER)
        btn.connect("clicked", lambda *_: Gio.AppInfo.launch_default_for_uri(APP_URL, None))
        row.add_suffix(btn)

        # ---- Datei
        g = Adw.PreferencesGroup(title="Datei drucken", description="PDF oder Bild – Vorschau rechts")
        page.add(g)
        self.row_file = self._row(g, "Datei", "keine gewählt", "document-open-symbolic")
        btn = Gtk.Button(label="Öffnen…", valign=Gtk.Align.CENTER)
        btn.connect("clicked", self.on_print_file)
        self.row_file.add_suffix(btn)
        self.combo_orient = Adw.ComboRow(title="Orientierung")
        self.combo_orient.set_model(Gtk.StringList.new(["Automatisch", "Hochformat", "Querformat"]))
        self.combo_orient.connect("notify::selected", lambda *_: self.update_preview())
        g.add(self.combo_orient)
        row = self._row(g, "An Etikett anpassen", "Fit to page", "zoom-fit-best-symbolic")
        self.switch_fit = Gtk.Switch(valign=Gtk.Align.CENTER, active=True)
        self.switch_fit.connect("notify::active", lambda *_: self.update_preview())
        row.add_suffix(self.switch_fit)
        row.set_activatable_widget(self.switch_fit)

        # ---- System
        g = Adw.PreferencesGroup(title="System")
        page.add(g)
        row = self._row(g, "Druckdienst automatisch starten", "Beim Hochfahren, auch ohne Anmeldung",
                        "emblem-system-symbolic")
        self.switch_autostart = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.switch_autostart.connect("state-set", self.on_autostart)
        row.add_suffix(self.switch_autostart)
        row.set_activatable_widget(self.switch_autostart)

        self.row_lan = self._row(g, "Im Netzwerk (LAN) erreichbar", "wird geprüft …", "network-workgroup-symbolic")
        btn = Gtk.Button(label="Prüfen", valign=Gtk.Align.CENTER)
        btn.connect("clicked", lambda *_: self.check_firewall(announce=True))
        self.row_lan.add_suffix(btn)

        conf = update_settings()
        self.row_update = self._row(g, "Updates", f"GitHub: {conf['repo']}" if conf else
                                    "nicht eingerichtet (keine update.conf)", "software-update-available-symbolic")
        btn = Gtk.Button(label="Prüfen", valign=Gtk.Align.CENTER)
        btn.connect("clicked", lambda *_: self.check_update(announce=True))
        btn.set_sensitive(conf is not None)
        self.row_update.add_suffix(btn)

        self.log_expander = Adw.ExpanderRow(title="Protokoll", subtitle="Letzte Meldungen des Druckdienstes")
        g.add(self.log_expander)
        self.log_view = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.log_view.set_top_margin(8)
        self.log_view.set_left_margin(8)
        sw = Gtk.ScrolledWindow(min_content_height=260)
        sw.set_child(self.log_view)
        self.log_expander.add_row(sw)
        self.log_expander.connect("notify::expanded", lambda *_: self.load_log())

        self._build_editor(edit_page)
        self.refresh_all()
        self.check_firewall()
        GLib.timeout_add_seconds(15, self._periodic)
        GLib.idle_add(lambda: self.update_preview() and False)
        GLib.timeout_add_seconds(5, lambda: self.check_update() and False)
        GLib.timeout_add_seconds(6 * 3600, lambda: self.check_update() or True)

    # ------------------------------------------------------------------ updates
    def check_update(self, announce=False):
        if update_settings() is None:
            if announce:
                self.toast("Update-Prüfung ist nicht eingerichtet")
            return

        def work():
            try:
                res = check_for_update(APP_VERSION)
                err = None
            except Exception as ex:  # noqa: BLE001  (offline usw.)
                res, err = None, str(ex)

            def done():
                self._update = res
                if res:
                    text = f"Update verfügbar: v{res[0]} (installiert: {APP_VERSION})"
                    self.row_update.set_subtitle(text)
                    if self.update_banner:
                        self.update_banner.set_title(text)
                        self.update_banner.set_revealed(True)
                    else:
                        self.toast(text + " – System → Updates")
                elif announce:
                    self.toast(f"Keine Verbindung zu GitHub: {err}" if err else f"Aktuell – {APP_VERSION} ist die neueste Version")
                return False

            GLib.idle_add(done)

        threading.Thread(target=work, daemon=True).start()

    def on_install_update(self, *_):
        if not self._update:
            return
        url = self._update[1]
        if self.update_banner:
            self.update_banner.set_revealed(False)

        def work():
            try:
                install_update(url)
                msg = "Update wird installiert – bitte im Terminalfenster das Passwort eingeben"
            except Exception as ex:  # noqa: BLE001
                msg = f"Update fehlgeschlagen: {ex}"
            GLib.idle_add(lambda: self.toast(msg) and False)

        self.toast("Lade Update herunter …")
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ ui utils
    def _row(self, group, title, subtitle, icon):
        r = Adw.ActionRow(title=title, subtitle=subtitle)
        r.add_prefix(Gtk.Image(icon_name=icon))
        group.add(r)
        return r

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=4))

    def set_busy(self, busy, text=None):
        self.busy = busy
        self.spinner.set_spinning(busy)
        self.btn_apply.set_sensitive(not busy)
        if text:
            self.title.set_subtitle(text)
        elif not busy:
            self.title.set_subtitle("Katasymbol T50M Pro")

    def bg(self, work, done=None, busy_text=None):
        """Run `work()` in a thread, then `done(result)` in the UI thread."""
        if busy_text:
            self.set_busy(True, busy_text)

        def target():
            try:
                result = work()
            except Exception as e:  # noqa: BLE001
                result = e

            def finish():
                if busy_text:
                    self.set_busy(False)
                if isinstance(result, Exception):
                    self.toast(f"Fehler: {result}")
                elif done:
                    done(result)
                return False

            GLib.idle_add(finish)

        threading.Thread(target=target, daemon=True).start()

    def transport(self):
        return TRANSPORTS[self.combo_transport.get_selected()][0]

    # ------------------------------------------------------------------ status
    def _periodic(self):
        if not self.busy:
            self.refresh_status()
        return True

    def refresh_all(self):
        self.refresh_status()
        self.scan_devices()

    def refresh_status(self):
        cfg = self.cfg

        def work():
            st = {}
            st["active"] = run(["systemctl", "--user", "is-active", SERVICE])[1].strip()
            st["enabled"] = run(["systemctl", "--user", "is-enabled", SERVICE])[1].strip()
            printers = app_printers()
            st["printers"] = printers
            st["ipp"] = {}
            if printers:
                try:
                    st["ipp"] = ipp_get_attrs(printers[0][1], [
                        "printer-state", "printer-state-reasons", "media-ready", "printer-make-and-model"])
                except Exception as e:  # noqa: BLE001
                    st["ipp_err"] = str(e)
            queue = cfg.get("queue")
            if queue:
                rc, out, _ = run(["lpstat", "-p", queue])
                st["queue_state"] = out.strip() if rc == 0 else "nicht eingerichtet"
                st["sizes"] = page_sizes(queue) if rc == 0 else ([], "")
            return st

        self.bg(work, self._show_status)

    def _show_status(self, st):
        active = st.get("active") == "active"
        self.row_service.set_subtitle("läuft" if active else f"gestoppt ({st.get('active')})")
        self.switch_autostart.handler_block_by_func(self.on_autostart)
        self.switch_autostart.set_active(st.get("enabled") == "enabled")
        self.switch_autostart.handler_unblock_by_func(self.on_autostart)

        ipp = st.get("ipp") or {}
        if not st.get("printers"):
            self.row_printer.set_subtitle("vom Druckdienst nicht gefunden – Drucker an? Kabel/Bluetooth?")
            self.row_media.set_subtitle("–")
        else:
            state = STATE_NAMES.get((ipp.get("printer-state") or [0])[0], "unbekannt")
            reasons = [r for r in ipp.get("printer-state-reasons", []) if r != "none"]
            text = state
            if reasons:
                text += " – " + ", ".join(REASON_NAMES.get(r, r) for r in reasons)
            model = (ipp.get("printer-make-and-model") or [""])[0]
            self.row_printer.set_subtitle(f"{text}   ({model})" if model else text)
            media = (ipp.get("media-ready") or [""])[0]
            m = re.search(r"(\d+)x(\d+)mm", media)
            self.row_media.set_subtitle(f"{m.group(1)} × {m.group(2)} mm eingelegt" if m else "unbekannt")

        queue = self.cfg.get("queue")
        if not queue:
            self.row_queue.set_subtitle("noch nicht eingerichtet – „Übernehmen“ klicken")
        else:
            qs = st.get("queue_state", "")
            ok = "idle" in qs or "printing" in qs or "now printing" in qs
            self.row_queue.set_subtitle(f"{queue} – {'bereit' if ok else qs or 'unbekannt'}")
            sizes, default = st.get("sizes", ([], ""))
            if sizes and sizes != self.sizes:
                self.sizes = sizes
                self.combo_size.handler_block_by_func(self.on_size_changed)
                self.combo_size.set_model(Gtk.StringList.new([s.replace(".Borderless", "") for s in sizes]))
                want = self.cfg.get("media") or default
                if want in sizes:
                    self.combo_size.set_selected(sizes.index(want))
                self.combo_size.handler_unblock_by_func(self.on_size_changed)

        if self.log_expander.get_expanded():
            self.load_log()

    def scan_devices(self):
        self.dev_expander.set_subtitle("suche … (ca. 5 s)")
        self.bg(discover_devices, self._show_devices)

    def _show_devices(self, devices):
        self.devices = devices
        for r in self.device_rows:
            self.dev_expander.remove(r)
        self.device_rows = []
        if not devices:
            self.dev_expander.set_subtitle("nichts gefunden – Drucker eingeschaltet?")
            return
        self.dev_expander.set_subtitle(", ".join(sorted({d["kind"] for d in devices})) + " gefunden")
        for d in devices:
            icon = {"USB": "drive-removable-media-symbolic", "BT": "bluetooth-symbolic"}.get(d["kind"], "network-wireless-symbolic")
            kind = {"USB": "USB", "BT": "Bluetooth", "BLE": "Bluetooth LE"}[d["kind"]]
            r = Adw.ActionRow(title=f"{kind}: {d['model']}", subtitle=f"{d['target']}   ·   SN {d['serial']}")
            r.add_prefix(Gtk.Image(icon_name=icon))
            self.dev_expander.add_row(r)
            self.device_rows.append(r)
            if d["kind"] == "BT":
                self.cfg["bt_address"] = d["target"]

    def check_firewall(self, announce=False):
        """Beim Start: UFW-Freigabe für Druckdienst + mDNS im LAN prüfen und ggf. setzen."""

        def done(r):
            rc, out, err = r
            res = out.strip().split()
            code = res[0] if res else ""
            net = res[1] if len(res) > 1 else ""
            if rc != 0:
                self.row_lan.set_subtitle("Prüfung nicht möglich (Berechtigung verweigert)")
                return
            if code == "ADDED":
                self.row_lan.set_subtitle(f"Ja – Firewall für {net} freigegeben (Port 8631, mDNS)")
                self.toast(f"Firewall: Drucker im Netz {net} freigegeben")
            elif code == "OK":
                self.row_lan.set_subtitle(f"Ja – Firewall-Freigabe für {net} vorhanden")
                if announce:
                    self.toast("Firewall-Freigabe ist in Ordnung")
            elif code in ("INACTIVE", "NOUFW"):
                self.row_lan.set_subtitle("Ja – keine aktive Firewall (UFW aus)")
            elif code == "NOTPRIVATE":
                self.row_lan.set_subtitle(f"Nein – {net} ist kein privates Heimnetz, nicht freigegeben")
            else:
                self.row_lan.set_subtitle("Nein – kein LAN gefunden")

        self.bg(lambda: run(["pkexec", HELPER, "ufw-ensure"], timeout=60), done)

    def load_log(self):
        def work():
            return run(["journalctl", "--user", "-u", SERVICE, "-n", "120", "--no-pager", "-o", "short"])[1]

        def done(text):
            buf = self.log_view.get_buffer()
            buf.set_text(text or "(keine Meldungen)")
            GLib.idle_add(lambda: self.log_view.scroll_to_iter(buf.get_end_iter(), 0, False, 0, 0) and False)

        self.bg(work, done)

    # ------------------------------------------------------------------ actions
    def on_restart_service(self, *_):
        self.bg(lambda: run(["systemctl", "--user", "restart", SERVICE]),
                lambda r: (self.toast("Druckdienst neu gestartet"), GLib.timeout_add_seconds(8, lambda: self.refresh_status() and False)),
                "Starte Druckdienst neu …")

    def on_autostart(self, switch, state):
        cmd = ["systemctl", "--user", "enable" if state else "disable", SERVICE]

        def work():
            r = run(cmd)
            if state:
                run(["loginctl", "enable-linger", os.environ.get("USER", "")])
            return r

        self.bg(work, lambda r: self.toast("Autostart an" if state else "Autostart aus"))
        return False

    def on_repair_bt(self, *_):
        addr = self.cfg.get("bt_address") or next((d["target"] for d in self.devices if d["kind"] == "BT"), "")

        def work():
            if addr:
                run(["bluetoothctl", "remove", addr], timeout=15)
            devs = discover_devices()
            run(["systemctl", "--user", "restart", SERVICE])
            return devs

        def done(devs):
            self._show_devices(devs)
            ok = any(d["kind"] == "BT" for d in devs)
            self.toast("Bluetooth neu gekoppelt" if ok else "Drucker per Bluetooth nicht gefunden – eingeschaltet?")
            GLib.timeout_add_seconds(10, lambda: self.refresh_status() and False)

        self.bg(work, done, "Kopple Bluetooth neu …")

    def on_apply(self, *_):
        transport = self.transport()
        kinds = {d["kind"] for d in self.devices}
        if transport == "usb" and "USB" not in kinds:
            self.toast("Kein Drucker am USB gefunden – Kabel prüfen und „Suchen“ klicken")
            return
        if transport == "bt" and "BT" not in kinds:
            self.toast("Kein Drucker per Bluetooth gefunden – einschalten und „Suchen“ klicken")
            return
        media = self.cfg.get("media") or "40x30mm.Borderless"
        label = dict(TRANSPORTS)[transport]

        def work():
            # 1. Druckdienst auf die Verbindungsart festlegen
            os.makedirs(DROPIN_DIR, exist_ok=True)
            old = os.path.join(DROPIN_DIR, "log.conf")
            if os.path.exists(old):
                os.remove(old)
            with open(DROPIN_FILE, "w") as f:
                f.write("# Von T50 Manager verwaltet\n[Service]\nEnvironment=RUST_LOG=info\n"
                        f"Environment=SUPVAN_TRANSPORT={transport}\n")
            run(["systemctl", "--user", "daemon-reload"])
            run(["systemctl", "--user", "enable", SERVICE])
            run(["systemctl", "--user", "restart", SERVICE])

            # 2. warten, bis der Dienst den Drucker anbietet
            printers = []
            for _ in range(30):
                time.sleep(2)
                printers = app_printers()
                if printers:
                    break
            if not printers:
                raise RuntimeError("Druckdienst findet den Drucker nicht (eingeschaltet? verbunden?)")
            name, uri = printers[0]

            # 3. in CUPS dauerhaft anlegen (fragt nach dem Passwort)
            rc, out, err = run(["pkexec", HELPER, "setup", name, uri, media, f"Katasymbol T50M Pro ({label})"],
                               timeout=180)
            if rc != 0:
                raise RuntimeError((err or out).strip().splitlines()[-1] if (err or out).strip() else f"Helfer-Fehler {rc}")
            return name

        def done(queue):
            self.cfg.update({"transport": transport, "queue": queue, "media": media})
            save_config(self.cfg)
            self.sizes = []
            self.toast(f"Fertig: Drucker „{queue}“ ist in allen Programmen verfügbar")
            self.refresh_status()

        self.bg(work, done, "Richte Drucker ein …")

    def on_size_changed(self, *_):
        idx = self.combo_size.get_selected()
        queue = self.cfg.get("queue")
        if not queue or idx >= len(self.sizes):
            return
        size = self.sizes[idx]
        self.cfg["media"] = size
        save_config(self.cfg)
        self.update_preview()
        self.bg(lambda: run(["lpoptions", "-p", queue, "-o", f"PageSize={size}"]),
                lambda r: self.toast(f"Etikettengröße: {size.replace('.Borderless', '')}"))

    def _print(self, path, is_text):
        queue = self.cfg.get("queue")
        if not queue:
            self.toast("Erst „Übernehmen“ klicken, damit der Drucker in CUPS existiert")
            return
        opts = ["-o", "fit-to-page"]
        if hasattr(self, "spin_copies"):
            opts += ["-n", str(int(self.spin_copies.get_value()))]
        if self.cfg.get("media"):
            opts += ["-o", f"PageSize={self.cfg['media']}"]
        if is_text:
            opts += ["-o", "page-left=14", "-o", "page-right=6", "-o", "page-top=8", "-o", "page-bottom=4",
                     "-o", "cpi=12", "-o", "lpi=7"]

        def done(r):
            rc, out, err = r
            self.toast("Druckauftrag gesendet" if rc == 0 else f"Druckfehler: {(err or out).strip()}")
            GLib.timeout_add_seconds(5, lambda: self.refresh_status() and False)

        self.bg(lambda: run(["lp", "-d", queue, *opts, path]), done)

    def on_test_print(self, *_):
        tf = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False)
        tf.write(f"T50 Manager\nTestdruck\n{dict(TRANSPORTS)[self.cfg.get('transport', 'auto')]}\n"
                 f"{datetime.now():%d.%m.%Y %H:%M}\n")
        tf.close()
        self._print(tf.name, True)

    def on_print_file(self, *_):
        self._chooser = Gtk.FileChooserNative(title="Datei wählen", transient_for=self,
                                              action=Gtk.FileChooserAction.OPEN)
        self._in_label_dir(self._chooser)
        flt = Gtk.FileFilter()
        flt.set_name("PDF, Bilder, Text")
        for pat in ("*.pdf", "*.png", "*.jpg", "*.jpeg", "*.webp", "*.bmp", "*.svg", "*.txt"):
            flt.add_pattern(pat)
            flt.add_pattern(pat.upper())
        self._chooser.add_filter(flt)

        def resp(dlg, r):
            if r == Gtk.ResponseType.ACCEPT:
                self.load_file(dlg.get_file().get_path())
            self._chooser = None

        self._chooser.connect("response", resp)
        self._chooser.show()

    # ------------------------------------------------------------------ editor
    def _build_editor(self, page):
        # --- Knopf "Gespeicherte Etiketten" -> eigene Listen-Seite links
        g = Adw.PreferencesGroup()
        page.add(g)
        self.row_open_list = Adw.ActionRow(title="Gespeicherte Etiketten",
                                           subtitle="Liste öffnen – Maus drüber = Vorschau")
        self.row_open_list.add_prefix(Gtk.Image(icon_name="folder-pictures-symbolic"))
        self.row_open_list.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        self.row_open_list.set_activatable(True)
        self.row_open_list.connect("activated", lambda *_: self.show_list())
        g.add(self.row_open_list)

        list_page = Adw.PreferencesPage()
        self.stack.add_named(list_page, "liste")      # ohne Titel: erscheint nicht im Umschalter oben
        g = Adw.PreferencesGroup()
        list_page.add(g)
        back = Adw.ActionRow(title="Zurück zum Editor", subtitle="ohne etwas zu ändern")
        back.add_prefix(Gtk.Image(icon_name="go-previous-symbolic"))
        back.set_activatable(True)
        back.connect("activated", lambda *_: self.hide_list())
        g.add(back)
        self.grp_saved = Adw.PreferencesGroup(title="Gespeicherte Etiketten",
                                              description="Maus drüber = Vorschau rechts · Anklicken = im Editor öffnen")
        btn = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Liste aktualisieren",
                         valign=Gtk.Align.CENTER)
        btn.add_css_class("flat")
        btn.connect("clicked", lambda *_: self.refresh_saved_list())
        if hasattr(self.grp_saved, "set_header_suffix"):
            self.grp_saved.set_header_suffix(btn)
        list_page.add(self.grp_saved)
        self.saved_rows = []
        self._hover_path = None

        g = Adw.PreferencesGroup(title="Elemente hinzufügen")
        page.add(g)
        grid = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True)
        for i, (label, cb) in enumerate([
            ("Text", lambda *_: self.add_element("text")),
            ("Bild einfügen (Strg+V)", lambda *_: self.paste_image()),
            ("Bild aus Datei…", lambda *_: self.image_from_file()),
            ("QR-Code", lambda *_: self.add_element("qr")),
            ("Etikett öffnen…", lambda *_: self.open_label()),
            ("Etikett speichern…", lambda *_: self.on_save_png()),
        ]):
            b = Gtk.Button(label=label)
            b.connect("clicked", cb)
            grid.attach(b, i % 2, i // 2, 1, 1)
        g.add(grid)

        # --- Eigenschaften des ausgewählten Elements
        self.grp_sel = Adw.PreferencesGroup(title="Ausgewähltes Element")
        page.add(self.grp_sel)
        self.row_sel = Adw.ActionRow(title="Nichts ausgewählt", subtitle="Element in der Vorschau anklicken")
        box = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        for icon, tip, cb in [("go-top-symbolic", "nach vorne", lambda *_: self.reorder(1)),
                              ("go-bottom-symbolic", "nach hinten", lambda *_: self.reorder(-1)),
                              ("edit-copy-symbolic", "duplizieren", lambda *_: self.duplicate()),
                              ("user-trash-symbolic", "löschen", lambda *_: self.delete_selected())]:
            b = Gtk.Button(icon_name=icon, tooltip_text=tip)
            b.connect("clicked", cb)
            box.append(b)
        self.row_sel.add_suffix(box)
        self.grp_sel.add(self.row_sel)

        # Text-Eigenschaften
        self.grp_text = Adw.PreferencesGroup(title="Text")
        page.add(self.grp_text)
        frame = Gtk.Frame()
        self.ed_text = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        for m in ("top", "bottom", "left", "right"):
            getattr(self.ed_text, f"set_{m}_margin")(8)
        self.ed_text.get_buffer().connect("changed", self.on_prop_changed)
        sw = Gtk.ScrolledWindow(min_content_height=80)
        sw.set_child(self.ed_text)
        frame.set_child(sw)
        self.grp_text.add(frame)
        # Schriftauswahl mit Vorschau aller installierten Schriften
        row = Adw.ActionRow(title="Schrift", subtitle="Klicken: alle Schriften mit Vorschau")
        if hasattr(Gtk, "FontDialogButton"):
            dlg = Gtk.FontDialog(title="Schrift wählen")
            self.ed_font = Gtk.FontDialogButton(dialog=dlg, valign=Gtk.Align.CENTER)
            self.ed_font.set_level(Gtk.FontLevel.FAMILY)
            self.ed_font.set_use_font(True)          # Name wird in der Schrift selbst angezeigt
            self.ed_font.connect("notify::font-desc", self.on_prop_changed)
        else:                                         # ältere GTK-Versionen
            self.ed_font = Gtk.FontButton(valign=Gtk.Align.CENTER, use_font=True)
            self.ed_font.set_level(Gtk.FontChooserLevel.FAMILY)
            self.ed_font.connect("font-set", self.on_prop_changed)
        row.add_suffix(self.ed_font)
        self.grp_text.add(row)
        row = Adw.ActionRow(title="Schriftgröße", subtitle="Punkt")
        self.ed_size = Gtk.SpinButton.new_with_range(3, 96, 0.5)
        self.ed_size.set_valign(Gtk.Align.CENTER)
        self.ed_size.connect("value-changed", self.on_prop_changed)
        row.add_suffix(self.ed_size)
        self.grp_text.add(row)
        self.ed_bold = self._switch_row(self.grp_text, "Fett", "")
        self.ed_italic = self._switch_row(self.grp_text, "Kursiv", "")
        self.ed_autofit = self._switch_row(self.grp_text, "Automatisch verkleinern", "Text passt immer ins Feld")
        self.ed_align = Adw.ComboRow(title="Ausrichtung")
        self.ed_align.set_model(Gtk.StringList.new(ALIGN))
        self.ed_align.connect("notify::selected", self.on_prop_changed)
        self.grp_text.add(self.ed_align)

        # Bild-Eigenschaften
        self.grp_img = Adw.PreferencesGroup(title="Bild",
                                            description="Thermodrucker drucken nur Schwarz. Für klare Logos "
                                                        "„Schwarz-Weiß“ einschalten und die Schwelle anpassen.")
        page.add(self.grp_img)
        self.ed_bw = self._switch_row(self.grp_img, "Schwarz-Weiß", "statt Graustufen-Raster")
        row = Adw.ActionRow(title="Schwelle", subtitle="höher = mehr wird schwarz")
        self.ed_thr = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 20, 240, 5)
        self.ed_thr.set_size_request(170, -1)
        self.ed_thr.set_valign(Gtk.Align.CENTER)
        self.ed_thr.connect("value-changed", self.on_prop_changed)
        row.add_suffix(self.ed_thr)
        self.grp_img.add(row)
        self.ed_keep = self._switch_row(self.grp_img, "Seitenverhältnis beibehalten", "beim Größe-Ziehen")

        # QR-Eigenschaften
        self.grp_qr = Adw.PreferencesGroup(title="QR-Code")
        page.add(self.grp_qr)
        row = Adw.ActionRow(title="Inhalt")
        self.ed_qr = Gtk.Entry(hexpand=True, valign=Gtk.Align.CENTER, placeholder_text="z. B. https://…")
        self.ed_qr.connect("changed", self.on_prop_changed)
        row.add_suffix(self.ed_qr)
        self.grp_qr.add(row)

        # Etikett
        g = Adw.PreferencesGroup(title="Etikett")
        page.add(g)
        self.ed_frame = self._switch_row(g, "Rahmen", "dünne Linie am Rand")
        self.ed_frame.set_active(bool(self.design.get("frame")))
        self.update_undo_buttons()
        self.refresh_saved_list()
        row = Adw.ActionRow(title="Als Bild speichern", subtitle="PNG (203 dpi) in ~/t50-manager/etiketten")
        b = Gtk.Button(label="Speichern…", valign=Gtk.Align.CENTER)
        b.connect("clicked", self.on_save_png)
        row.add_suffix(b)
        g.add(row)
        row = Adw.ActionRow(title="Alles löschen", subtitle="leeres Etikett")
        b = Gtk.Button(label="Leeren", valign=Gtk.Align.CENTER)
        b.add_css_class("destructive-action")
        b.connect("clicked", self.clear_design)
        row.add_suffix(b)
        g.add(row)
        self.select(None)

    def _in_label_dir(self, chooser):
        os.makedirs(LABEL_DIR, exist_ok=True)
        try:
            chooser.set_current_folder(Gio.File.new_for_path(LABEL_DIR))
        except GLib.Error:
            pass

    def get_font_family(self):
        Pango, _ = _pango()
        if isinstance(self.ed_font, Gtk.FontButton) if hasattr(Gtk, "FontButton") else False:
            fam = Pango.FontDescription.from_string(self.ed_font.get_font() or "Sans").get_family()
        else:
            fd = self.ed_font.get_font_desc()
            fam = fd.get_family() if fd else None
        return fam or "Sans"

    def set_font_family(self, family):
        Pango, _ = _pango()
        fd = Pango.FontDescription.from_string(family or "Sans")
        if hasattr(Gtk, "FontDialogButton") and isinstance(self.ed_font, Gtk.FontDialogButton):
            self.ed_font.set_font_desc(fd)
        else:
            self.ed_font.set_font(f"{family} 12")

    def _switch_row(self, g, title, subtitle):
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        sw = Gtk.Switch(valign=Gtk.Align.CENTER)
        sw.connect("notify::active", self.on_prop_changed)
        row.add_suffix(sw)
        row.set_activatable_widget(sw)
        g.add(row)
        return sw

    # --- Design-Verwaltung
    def save_design(self):
        self.cfg["design"] = self.design
        save_config(self.cfg)

    def els(self):
        return self.design.setdefault("elements", [])

    def sel_el(self):
        if self.selected is None or self.selected >= len(self.els()):
            return None
        return self.els()[self.selected]

    def select(self, idx):
        self.selected = idx
        el = self.sel_el()
        t = el["type"] if el else None
        self.grp_text.set_visible(t == "text")
        self.grp_img.set_visible(t == "image")
        self.grp_qr.set_visible(t == "qr")
        names = {"text": "Text", "image": "Bild", "qr": "QR-Code"}
        if el:
            self.row_sel.set_title(names[t])
            self.row_sel.set_subtitle(f"{el['w']:.1f} × {el['h']:.1f} mm  an  {el['x']:.1f} / {el['y']:.1f} mm")
        else:
            self.row_sel.set_title("Nichts ausgewählt")
            self.row_sel.set_subtitle("Element in der Vorschau anklicken")
        self._loading_props = True
        if t == "text":
            self.ed_text.get_buffer().set_text(el.get("text", ""))
            self.set_font_family(el.get("font", "Sans"))
            self.ed_size.set_value(el.get("size", 10))
            self.ed_bold.set_active(el.get("bold", False))
            self.ed_italic.set_active(el.get("italic", False))
            self.ed_autofit.set_active(el.get("autofit", True))
            self.ed_align.set_selected(el.get("align", 0))
        elif t == "image":
            self.ed_bw.set_active(el.get("bw", True))
            self.ed_thr.set_value(el.get("threshold", 160))
            self.ed_keep.set_active(el.get("keep", True))
        elif t == "qr":
            self.ed_qr.set_text(el.get("data", ""))
        self._loading_props = False
        self.canvas.queue_draw()

    # --- Rückgängig / Wiederherstellen
    def snapshot(self):
        self.history.append(json.dumps(self.design))
        del self.history[:-50]
        self.future.clear()
        self.update_undo_buttons()

    def snapshot_burst(self):
        """Bei Tipp-/Regler-Änderungen nur einen Schritt pro Eingabe-Serie speichern."""
        if not self._burst:
            self.snapshot()
            self._burst = True
            GLib.timeout_add(900, self._end_burst)

    def _end_burst(self):
        self._burst = False
        return False

    def _restore(self, state):
        self.design = json.loads(state)
        sel = self.selected if self.selected is not None and self.selected < len(self.els()) else None
        self._loading_props = True
        self.ed_frame.set_active(bool(self.design.get("frame")))
        self._loading_props = False
        self.select(sel)
        self.save_design()
        self.update_preview()
        self.update_undo_buttons()

    def undo(self):
        if self.history:
            self.future.append(json.dumps(self.design))
            self._restore(self.history.pop())
            self.toast("Rückgängig")

    def redo(self):
        if self.future:
            self.history.append(json.dumps(self.design))
            self._restore(self.future.pop())
            self.toast("Wiederhergestellt")

    def update_undo_buttons(self):
        if hasattr(self, "btn_undo"):
            self.btn_undo.set_sensitive(bool(self.history))
            self.btn_redo.set_sensitive(bool(self.future))

    # --- Etikett öffnen (bearbeitbares PNG)
    def open_label(self):
        self._chooser = Gtk.FileChooserNative(title="Etikett öffnen", transient_for=self,
                                              action=Gtk.FileChooserAction.OPEN)
        self._in_label_dir(self._chooser)
        flt = Gtk.FileFilter()
        flt.set_name("Etiketten (PNG)")
        flt.add_pattern("*.png")
        flt.add_pattern("*.PNG")
        self._chooser.add_filter(flt)

        def resp(dlg, r):
            if r == Gtk.ResponseType.ACCEPT:
                self.load_label(dlg.get_file().get_path())
            self._chooser = None

        self._chooser.connect("response", resp)
        self._chooser.show()

    def load_label(self, path):
        try:
            design = read_design_from_png(path)
        except Exception as ex:  # noqa: BLE001
            design = None
            self.toast(f"Fehler beim Lesen: {ex}")
        self._hover_path = None
        if design:
            self.snapshot()
            self.design = design
            self._loading_props = True
            self.ed_frame.set_active(bool(design.get("frame")))
            self._loading_props = False
            self.stack.set_visible_child_name("editor")
            self.select(None)
            self.save_design()
            self.update_preview()
            self.toast(f"Etikett geöffnet: {os.path.basename(path)} – voll bearbeitbar")
        else:
            self.snapshot()
            self.design = {"frame": False, "elements": []}
            self.select(None)
            self.add_image_file(path)
            self.toast("Älteres Bild ohne Bearbeitungsdaten – als Bild auf ein neues Etikett gelegt")

    # --- Liste der gespeicherten Etiketten
    def show_list(self):
        self.refresh_saved_list()
        self.stack.set_visible_child_name("liste")

    def hide_list(self):
        self.show_hover(None)
        self.stack.set_visible_child_name("editor")

    def refresh_saved_list(self):
        if not hasattr(self, "grp_saved"):
            return
        for r in self.saved_rows:
            self.grp_saved.remove(r)
        self.saved_rows = []
        os.makedirs(LABEL_DIR, exist_ok=True)
        files = sorted((os.path.join(LABEL_DIR, f) for f in os.listdir(LABEL_DIR) if f.lower().endswith(".png")),
                       key=os.path.getmtime, reverse=True)
        if hasattr(self, "row_open_list"):
            self.row_open_list.set_subtitle(f"{len(files)} gespeichert – Liste öffnen, Maus drüber = Vorschau")
        if not files:
            row = Adw.ActionRow(title="Noch keine Etiketten gespeichert",
                                subtitle="„Etikett speichern…“ legt sie in ~/t50-manager/etiketten ab")
            self.grp_saved.add(row)
            self.saved_rows.append(row)
            return
        for path in files:
            editable = png_has_design(path)
            row = Adw.ActionRow(title=GLib.markup_escape_text(os.path.splitext(os.path.basename(path))[0]),
                                subtitle=f"{datetime.fromtimestamp(os.path.getmtime(path)):%d.%m.%Y %H:%M}"
                                         + ("" if editable else " · nur Bild"))
            row.set_activatable(True)
            try:
                thumb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 56, 42, True)
                pic = Gtk.Picture.new_for_paintable(Gdk.Texture.new_for_pixbuf(thumb))
                pic.set_size_request(56, 42)
                pic.set_can_shrink(False)
                row.add_prefix(pic)
            except GLib.Error:
                row.add_prefix(Gtk.Image(icon_name="image-x-generic-symbolic"))
            dele = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="In den Papierkorb",
                              valign=Gtk.Align.CENTER)
            dele.add_css_class("flat")
            dele.connect("clicked", self.on_trash_label, path)
            row.add_suffix(dele)
            row.connect("activated", lambda _r, p=path: (self.load_label(p), self.hide_list()))
            motion = Gtk.EventControllerMotion()
            motion.connect("enter", lambda *_a, p=path: self.show_hover(p))
            motion.connect("leave", lambda *_a: self.show_hover(None))
            row.add_controller(motion)
            self.grp_saved.add(row)
            self.saved_rows.append(row)

    def on_trash_label(self, _btn, path):
        try:
            Gio.File.new_for_path(path).trash(None)
            self.toast(f"{os.path.basename(path)} in den Papierkorb verschoben")
        except GLib.Error as ex:
            self.toast(f"Fehler: {ex.message}")
        self.show_hover(None)
        self.refresh_saved_list()

    def show_hover(self, path):
        """Vorschau beim Überfahren eines gespeicherten Etiketts (ohne den Entwurf zu ändern)."""
        self._hover_path = path
        if path is None:
            self.update_preview()
            return
        lw, lh = self.label_mm()
        zoom = [1, 2, 3][self.zoom_dd.get_selected()]
        ppm = self.screen_px_per_mm() * zoom
        W, H = max(20, int(lw * ppm)), max(20, int(lh * ppm))
        try:
            src = GdkPixbuf.Pixbuf.new_from_file(path)
        except GLib.Error:
            return
        label = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, W, H)
        label.fill(0x3584E4FF)                       # blauer Rand = Vorschau eines gespeicherten Etiketts
        label.new_subpixbuf(2, 2, W - 4, H - 4).fill(0xFFFFFFFF)
        pw, ph = src.get_width(), src.get_height()
        scale = min((W - 4) / pw, (H - 4) / ph)
        sw, sh = max(1, int(pw * scale)), max(1, int(ph * scale))
        sc = src.scale_simple(sw, sh, GdkPixbuf.InterpType.BILINEAR)
        if sc.get_has_alpha():
            bg = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, sw, sh)
            bg.fill(0xFFFFFFFF)
            sc.composite(bg, 0, 0, sw, sh, 0, 0, 1, 1, GdkPixbuf.InterpType.BILINEAR, 255)
            sc = bg
        sc.copy_area(0, 0, sw, sh, label, (W - sw) // 2, (H - sh) // 2)
        self.canvas.set_visible(False)
        self.canvas_hint.set_visible(False)
        self.preview.set_visible(True)
        self.preview.set_paintable(Gdk.Texture.new_for_pixbuf(label))
        self.preview.set_size_request(W, H)
        name = GLib.markup_escape_text(os.path.basename(path))
        edit = "anklicken zum Bearbeiten" if png_has_design(path) else "nur Bild"
        self.preview_caption.set_markup(f"<b>Vorschau: {name}</b> · {edit}")

    def on_prop_changed(self, *_):
        if self._loading_props or not hasattr(self, "ed_frame"):
            return
        self.snapshot_burst()
        self.design["frame"] = self.ed_frame.get_active()
        el = self.sel_el()
        if el and el["type"] == "text":
            buf = self.ed_text.get_buffer()
            el.update(text=buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False),
                      font=self.get_font_family(), size=self.ed_size.get_value(),
                      bold=self.ed_bold.get_active(), italic=self.ed_italic.get_active(), autofit=self.ed_autofit.get_active(),
                      align=self.ed_align.get_selected())
        elif el and el["type"] == "image":
            el.update(bw=self.ed_bw.get_active(), threshold=int(self.ed_thr.get_value()),
                      keep=self.ed_keep.get_active())
        elif el and el["type"] == "qr":
            el["data"] = self.ed_qr.get_text()
        self.canvas.queue_draw()
        if not self._render_pending:
            self._render_pending = True
            GLib.timeout_add(400, self._save_later)

    def _save_later(self):
        self._render_pending = False
        self.save_design()
        return False

    def add_element(self, kind, **extra):
        self.snapshot()
        lw, lh = self.label_mm()
        if kind == "text":
            el = {"type": "text", "x": lw * 0.1, "y": lh * 0.35, "w": lw * 0.8, "h": lh * 0.3, "text": "Text",
                  "font": "Sans", "size": 10, "bold": True, "align": 1, "autofit": True}
        elif kind == "qr":
            s = min(lw, lh) * 0.6
            el = {"type": "qr", "x": 1.5, "y": (lh - s) / 2, "w": s, "h": s, "data": "https://"}
        else:
            el = {"type": "image", "bw": True, "threshold": 160, "keep": True, **extra}
        self.els().append(el)
        self.stack.set_visible_child_name("editor")
        self.select(len(self.els()) - 1)
        self.save_design()
        self.update_preview()

    def add_image_file(self, src_path):
        os.makedirs(ASSET_DIR, exist_ok=True)
        dst = os.path.join(ASSET_DIR, f"bild_{int(time.time() * 1000)}.png")
        pb = GdkPixbuf.Pixbuf.new_from_file(src_path)
        pb.savev(dst, "png", [], [])
        lw, lh = self.label_mm()
        iw, ih = pb.get_width(), pb.get_height()
        scale = min(lw * 0.8 / iw, lh * 0.8 / ih)
        w, h = iw * scale, ih * scale
        self.add_element("image", path=dst, x=(lw - w) / 2, y=(lh - h) / 2, w=w, h=h)
        self.toast("Bild eingefügt – ziehen zum Verschieben, Ecke unten rechts für die Größe")

    def paste_image(self):
        clip = self.get_clipboard()

        def done(c, res):
            try:
                tex = c.read_texture_finish(res)
            except GLib.Error:
                tex = None
            if tex is None:
                self.toast("Kein Bild in der Zwischenablage (Bild kopieren, dann Strg+V)")
                return
            tmp = os.path.join(self.tmpdir.name, "clip.png")
            tex.save_to_png(tmp)
            self.add_image_file(tmp)

        clip.read_texture_async(None, done)

    def image_from_file(self):
        self._chooser = Gtk.FileChooserNative(title="Bild wählen", transient_for=self,
                                              action=Gtk.FileChooserAction.OPEN)
        self._in_label_dir(self._chooser)
        flt = Gtk.FileFilter()
        flt.set_name("Bilder")
        for pat in ("*.png", "*.jpg", "*.jpeg", "*.webp", "*.bmp", "*.svg", "*.gif"):
            flt.add_pattern(pat)
            flt.add_pattern(pat.upper())
        self._chooser.add_filter(flt)

        def resp(dlg, r):
            if r == Gtk.ResponseType.ACCEPT:
                try:
                    self.add_image_file(dlg.get_file().get_path())
                except GLib.Error as ex:
                    self.toast(f"Bild konnte nicht geladen werden: {ex.message}")
            self._chooser = None

        self._chooser.connect("response", resp)
        self._chooser.show()

    def delete_selected(self):
        if self.sel_el() is not None:
            self.snapshot()
            self.els().pop(self.selected)
            self.select(None)
            self.save_design()

    def duplicate(self):
        el = self.sel_el()
        if el:
            self.snapshot()
            new = json.loads(json.dumps(el))
            new["x"] += 2
            new["y"] += 2
            self.els().append(new)
            self.select(len(self.els()) - 1)
            self.save_design()

    def reorder(self, direction):
        el = self.sel_el()
        if not el:
            return
        self.snapshot()
        lst = self.els()
        lst.pop(self.selected)
        idx = len(lst) if direction > 0 else 0
        lst.insert(idx, el)
        self.select(idx)
        self.save_design()

    def clear_design(self, *_):
        self.snapshot()
        self.design["elements"] = []
        self.select(None)
        self.save_design()

    def on_save_png(self, *_):
        dlg = Gtk.FileChooserNative(title="Etikett als PNG speichern", transient_for=self,
                                    action=Gtk.FileChooserAction.SAVE)
        self._in_label_dir(dlg)
        dlg.set_current_name(f"etikett_{datetime.now():%Y-%m-%d_%H%M}.png")

        def resp(d, r):
            if r == Gtk.ResponseType.ACCEPT:
                w, h = self.label_mm()
                try:
                    out = d.get_file().get_path()
                    if not out.lower().endswith(".png"):
                        out += ".png"
                    render_design(self.design, w, h, out)
                    embed_design_in_png(out, self.design)
                    self.refresh_saved_list()
                    self.toast(f"Gespeichert: {out.replace(os.path.expanduser('~'), '~')}")
                except Exception as ex:  # noqa: BLE001
                    self.toast(f"Fehler: {ex}")
            self._chooser = None

        self._chooser = dlg
        dlg.connect("response", resp)
        dlg.show()

    # --- Zeichenfläche
    def canvas_ppm(self):
        zoom = [1, 2, 3][self.zoom_dd.get_selected()]
        return self.screen_px_per_mm() * zoom

    def on_canvas_draw(self, area, cr, width, height):
        lw, lh = self.label_mm()
        ppm = self.canvas_ppm()
        cr.set_source_rgb(0.53, 0.53, 0.53)
        cr.paint()
        cr.set_source_rgb(1, 1, 1)
        cr.rectangle(1, 1, width - 2, height - 2)
        cr.fill()
        try:
            draw_elements(cr, {**self.design, "_w": lw, "_h": lh}, ppm)
        except Exception as ex:  # noqa: BLE001
            self.job_status.set_text(f"Fehler beim Zeichnen: {ex}")
        el = self.sel_el()
        if el:
            x, y, w, h = el["x"] * ppm, el["y"] * ppm, el["w"] * ppm, el["h"] * ppm
            cr.set_source_rgb(0.2, 0.5, 1.0)
            cr.set_line_width(1.5)
            cr.set_dash([4, 3])
            cr.rectangle(x, y, w, h)
            cr.stroke()
            cr.set_dash([])
            cr.rectangle(x + w - 5, y + h - 5, 10, 10)
            cr.fill()

    def hit(self, px, py):
        ppm = self.canvas_ppm()
        el = self.sel_el()
        if el:
            hx, hy = (el["x"] + el["w"]) * ppm, (el["y"] + el["h"]) * ppm
            if abs(px - hx) <= 9 and abs(py - hy) <= 9:
                return self.selected, "resize"
        for i in range(len(self.els()) - 1, -1, -1):
            e = self.els()[i]
            if e["x"] * ppm <= px <= (e["x"] + e["w"]) * ppm and e["y"] * ppm <= py <= (e["y"] + e["h"]) * ppm:
                return i, "move"
        return None, None

    def on_canvas_press(self, gesture, n, x, y):
        self.canvas.grab_focus()
        idx, _ = self.hit(x, y)
        if idx != self.selected:
            self.select(idx)

    def on_drag_begin(self, gesture, x, y):
        idx, mode = self.hit(x, y)
        if idx is None:
            self._drag = None
            return
        if idx != self.selected:
            self.select(idx)
        el = self.sel_el()
        self.snapshot()
        self._drag = (mode, dict(el))

    def on_drag_update(self, gesture, dx, dy):
        if not self._drag:
            return
        mode, start = self._drag
        el = self.sel_el()
        ppm = self.canvas_ppm()
        ddx, ddy = dx / ppm, dy / ppm
        if mode == "move":
            el["x"], el["y"] = round(start["x"] + ddx, 2), round(start["y"] + ddy, 2)
        else:
            w = max(2.0, start["w"] + ddx)
            h = max(2.0, start["h"] + ddy)
            if el["type"] == "qr" or (el["type"] == "image" and el.get("keep", True)):
                ratio = start["h"] / start["w"] if start["w"] else 1
                if abs(ddx) >= abs(ddy):
                    h = w * ratio
                else:
                    w = h / ratio
            el["w"], el["h"] = round(w, 2), round(h, 2)
        self.row_sel.set_subtitle(f"{el['w']:.1f} × {el['h']:.1f} mm  an  {el['x']:.1f} / {el['y']:.1f} mm")
        self.canvas.queue_draw()

    def on_canvas_key(self, ctrl, keyval, keycode, state):
        el = self.sel_el()
        name = Gdk.keyval_name(keyval) or ""
        if name in ("Delete", "BackSpace") and el:
            self.delete_selected()
            return True
        step = 0.2 if not (state & Gdk.ModifierType.SHIFT_MASK) else 1.0
        moves = {"Left": (-step, 0), "Right": (step, 0), "Up": (0, -step), "Down": (0, step)}
        if name in moves and el:
            self.snapshot_burst()
            el["x"] += moves[name][0]
            el["y"] += moves[name][1]
            self.select(self.selected)
            self.save_design()
            return True
        return False

    def on_window_key(self, ctrl, keyval, keycode, state):
        name = (Gdk.keyval_name(keyval) or "").lower()
        ctrl_down = bool(state & Gdk.ModifierType.CONTROL_MASK)
        if ctrl_down and name in ("z", "y") and self.editor_mode():
            if isinstance(self.get_focus(), (Gtk.Text, Gtk.TextView, Gtk.Entry)):
                return False      # Textfelder haben ihr eigenes Rückgängig
            if name == "y" or state & Gdk.ModifierType.SHIFT_MASK:
                self.redo()
            else:
                self.undo()
            return True
        if name == "v" and state & Gdk.ModifierType.CONTROL_MASK and self.editor_mode():
            focus = self.get_focus()
            if isinstance(focus, (Gtk.Text, Gtk.TextView, Gtk.Entry)):
                return False      # normales Einfügen in Textfelder
            self.paste_image()
            return True
        return False

    # ------------------------------------------------------------------ preview
    def label_mm(self):
        media = self.cfg.get("media") or ""
        if not media and self.sizes:
            media = self.sizes[self.combo_size.get_selected()] if self.combo_size.get_selected() < len(self.sizes) else ""
        return media_mm(media)

    def screen_px_per_mm(self):
        try:
            display = self.get_display()
            surface = self.get_surface()
            mon = display.get_monitor_at_surface(surface) if surface else display.get_monitors().get_item(0)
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

    def editor_mode(self):
        return self.stack.get_visible_child_name() in ("editor", "liste")

    def chosen_orientation(self):
        sel = self.combo_orient.get_selected()
        if sel == 1:
            return "portrait"
        if sel == 2:
            return "landscape"
        pb = self.file_pixbuf
        return "landscape" if pb and pb.get_width() > pb.get_height() else "portrait"

    def needs_rotation(self):
        w, h = self.label_mm()
        return (self.chosen_orientation() == "landscape") != (w > h)

    def load_file(self, path):
        self.file_path = path
        self.row_file.set_subtitle(os.path.basename(path))
        ext = os.path.splitext(path)[1].lower()

        def work():
            if ext == ".txt":
                return None
            if ext == ".pdf":
                stem = os.path.join(self.tmpdir.name, "preview")
                rc, out, err = run(["pdftoppm", "-f", "1", "-singlefile", "-png", "-r", "150", path, stem], timeout=60)
                if rc != 0:
                    raise RuntimeError("PDF-Vorschau fehlgeschlagen (poppler-utils installiert?)")
                return stem + ".png"
            return path

        def done(png):
            self.file_pixbuf = GdkPixbuf.Pixbuf.new_from_file(png) if png else None
            self.stack.set_visible_child_name("drucker")
            self.update_preview()

        self.bg(work, done, "Lade Vorschau …")

    def update_preview(self):
        if not hasattr(self, "preview"):
            return
        lw, lh = self.label_mm()
        zoom = [1, 2, 3][self.zoom_dd.get_selected()] if hasattr(self, "zoom_dd") else 1
        ppm = self.screen_px_per_mm() * zoom
        W, H = max(20, int(lw * ppm)), max(20, int(lh * ppm))
        label = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, W, H)
        label.fill(0x888888FF)
        label.new_subpixbuf(1, 1, W - 2, H - 2).fill(0xFFFFFFFF)
        info = ""
        content = None
        margin = 0
        editor = self.editor_mode()
        self.canvas.set_visible(editor)
        self.canvas_hint.set_visible(editor)
        self.btn_undo.set_visible(editor)
        self.btn_redo.set_visible(editor)
        self.preview.set_visible(not editor)
        if editor:
            self.canvas.set_content_width(W)
            self.canvas.set_content_height(H)
            self.canvas.queue_draw()
            self.print_source = ("editor", None)
            z = "Originalgröße 1:1" if zoom == 1 else f"{zoom}× vergrößert"
            self.preview_caption.set_markup(f"<b>Editor {lw:g} × {lh:g} mm</b> · {z}")
            self.print_btn.set_sensitive(True)
            return
        if self.file_pixbuf is not None:
            content = self.file_pixbuf
            if self.needs_rotation():
                content = content.rotate_simple(GdkPixbuf.PixbufRotation.COUNTERCLOCKWISE)
                info = " · Inhalt um 90° gedreht"
            margin = int(1 * ppm)
            self.print_source = ("file", self.file_path)
        elif self.file_path:
            info = " · Textdatei (keine Vorschau)"
            self.print_source = ("text", self.file_path)
        else:
            self.print_source = None
        if content is not None:
            bw, bh = W - 2 * margin, H - 2 * margin
            pw, ph = content.get_width(), content.get_height()
            scale = min(bw / pw, bh / ph)
            if not self.switch_fit.get_active():
                scale = min(scale, ppm * 25.4 / DPI)
            sw, sh = max(1, int(pw * scale)), max(1, int(ph * scale))
            scaled = content.scale_simple(sw, sh, GdkPixbuf.InterpType.BILINEAR)
            if scaled.get_has_alpha():
                bg = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, sw, sh)
                bg.fill(0xFFFFFFFF)
                scaled.composite(bg, 0, 0, sw, sh, 0, 0, 1, 1, GdkPixbuf.InterpType.BILINEAR, 255)
                scaled = bg
            scaled.copy_area(0, 0, sw, sh, label, (W - sw) // 2, (H - sh) // 2)
        self.preview.set_paintable(Gdk.Texture.new_for_pixbuf(label))
        self.preview.set_size_request(W, H)
        z = "Originalgröße 1:1" if zoom == 1 else f"{zoom}× vergrößert"
        self.preview_caption.set_markup(f"<b>Vorschau {lw:g} × {lh:g} mm</b> · {z}{info}")
        self.print_btn.set_sensitive(self.print_source is not None)

    # ------------------------------------------------------------------ print job
    def on_print_job(self, *_):
        queue = self.cfg.get("queue")
        if not queue:
            self.toast("Erst „Übernehmen“ klicken, damit der Drucker in CUPS existiert")
            return
        self.update_preview()
        src = self.print_source
        if not src:
            return
        kind, path = src
        if kind == "editor":
            lw, lh = self.label_mm()
            path = os.path.join(self.tmpdir.name, "etikett.png")
            try:
                render_design(self.design, lw, lh, path)
            except Exception as ex:  # noqa: BLE001
                self.toast(f"Fehler: {ex}")
                return
        if kind == "text":
            self._print(path, True)
            return
        copies = max(1, min(20, int(self.spin_copies.get_value())))
        opts = ["-n", str(copies)]
        if self.cfg.get("media"):
            opts += ["-o", f"PageSize={self.cfg['media']}"]
        if kind == "editor":
            opts += ["-o", "fit-to-page", "-o", "orientation-requested=3"]
        else:
            opts += ["-o", f"orientation-requested={'4' if self.needs_rotation() else '3'}"]
            if self.switch_fit.get_active():
                opts += ["-o", "fit-to-page"]

        def done(r):
            rc, out, err = r
            msg = (out.strip() or "Druckauftrag gesendet") if rc == 0 else f"Druckfehler: {(err or out).strip()}"
            self.job_status.set_text(msg)
            self.toast(msg)
            GLib.timeout_add_seconds(5, lambda: self.refresh_status() and False)

        self.bg(lambda: run(["lp", "-d", queue, *opts, path]), done, "Sende Druckauftrag …")


class T50App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)

    def do_activate(self):
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        win = self.props.active_window or T50Window(self)
        win.present()


if __name__ == "__main__":
    T50App().run(None)
