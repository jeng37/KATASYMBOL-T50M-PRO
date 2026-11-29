#!/usr/bin/env python3
"""Erzeugt README.md (DE/EN), LICENSE, THIRD-PARTY.md und .gitignore.
Aufruf: gen-docs.py <ordner> <user/repo> <autor> <t50-version> <420b-version>
"""
import datetime, os, sys
work, slug, author, v_t50, v_420b = sys.argv[1:6]  # Ordner, user/repo, Autor, Versionen
year = datetime.date.today().year
api = f"https://api.github.com/repos/{slug}/releases"

def dl(prod):
    return (f'curl -sL "$(curl -s {api} | grep -o \'https://[^"]*{prod}-komplett.tar.gz\' | head -1)" '
            f'-o {prod}-komplett.tar.gz')

readme = f"""<!-- Diese Datei wird von tools/gen-docs.py erzeugt. Änderungen bitte dort vornehmen. -->
# Ubuntu Label Printers

**🇩🇪 [Deutsch](#deutsch) · 🇬🇧 [English](#english)**

Tools for two cheap thermal label printers on **Ubuntu 24.04 (x86-64)**:

| Printer | App | Connection | Latest |
|---|---|---|---|
| **Katasymbol T50M Pro** (Supvan T50) | T50 Manager | USB · Bluetooth | t50-v{v_t50 or '–'} |
| **vretti 420B** (4BARCODE 4B-2054L) | 420B Label Print | USB · WiFi | 420b-v{v_420b or '–'} |

---

## Deutsch

### Was ist das?
Zwei fertige Installationspakete, die einen Etikettendrucker unter Ubuntu komplett einrichten:
Treiber, CUPS-Drucker (Drucken aus **jedem** Programm), eine Oberfläche im Dark Style,
Verknüpfung auf dem Schreibtisch und im Dock.

**T50 Manager** (Katasymbol T50M Pro)
- Verbindung über **USB oder Bluetooth** wählbar; Bluetooth koppelt sich nach dem Einschalten automatisch neu
- **Etiketten-Designer**: Texte, Logos per Strg+V, QR-Codes; mit der Maus verschieben und skalieren
- alle installierten **Schriften mit Vorschau**, Rückgängig/Wiederherstellen
- gespeicherte Etiketten in `~/t50-manager/etiketten` – die PNG-Dateien bleiben **bearbeitbar**
- Vorschau in **Originalgröße**, 1–20 Kopien, Druck im Netzwerk (LAN) freigebbar

**420B Label Print** (vretti 420B)
- Drucker als **420B-USB** und **420B-WiFi** in CUPS
- exakte Formate (100 × 150 mm usw.), **Druckschwärze**, alle Treiber-Optionen
- Vorschau in Originalgröße, Testseite auf genau einem Etikett, Drucker im WLAN suchen

Beide Apps **melden neue Versionen automatisch** und installieren sie auf Knopfdruck.

### Installation
1. Unter [**Releases**](https://github.com/{slug}/releases) das passende Paket herunterladen
   (`t50-komplett.tar.gz` bzw. `420b-komplett.tar.gz`) – oder im Terminal:
   ```bash
   cd ~/Downloads
   {dl('t50')}
   {dl('420b')}
   ```
2. Entpacken und installieren (**nicht** mit `sudo` starten – das Skript fragt selbst nach dem Passwort):
   ```bash
   tar xzf t50-komplett.tar.gz && cd t50-komplett && ./setup.sh
   ```
   bzw.
   ```bash
   tar xzf 420b-komplett.tar.gz && cd 420b-komplett && ./setup.sh
   ```
3. Drucker einschalten. Die App startet am Ende automatisch.

`setup.sh` bereinigt vorher alte Installationen; **gespeicherte Etiketten und Einstellungen bleiben erhalten**.

#### Hinweis vretti 420B – Hersteller-Treiber
Der Druckfilter `4BARCODE` (Modell 4B-2054L) gehört dem Hersteller und ist **nicht** in diesem Repository.
`setup.sh` sucht ihn automatisch (Downloads, `/opt`, USB-Stick unter `/media`, bestehende Installation)
oder fragt nach dem Ordner/Archiv vom **mitgelieferten USB-Stick** bzw. vom Linux-Treiber des Herstellers:
```bash
DRIVER_DIR=/pfad/zum/treiber ./setup.sh
```
WLAN-Adresse direkt angeben: `WIFI_IP=192.168.1.50 ./setup.sh`

### Updates
Die Apps prüfen beim Start und alle 6 Stunden, ob es hier ein neueres Release gibt.
Dann erscheint oben **„Update verfügbar – Jetzt installieren“**; ein Klick lädt das Paket und
startet `setup.sh` in einem Terminalfenster. Manuell: T50 Manager → *System → Updates*,
420B Label Print → *Werkzeuge → Nach Updates suchen*.

### Deinstallieren
```bash
~/t50-manager/paket/setup.sh clean
~/420b-manager/paket/setup.sh clean
```

### Fehlerbehebung
| Problem | Lösung |
|---|---|
| T50 über Bluetooth nicht erreichbar | Drucker einschalten, ~20 s warten (koppelt automatisch neu). Handy-App vorher trennen. |
| Etikett läuft auf das nächste über | Format **100 × 150 mm** statt „4 × 6 Zoll“ wählen; in 420B Label Print *Werkzeuge → Lückensensor einmessen*. |
| 420B-WiFi druckt nicht | IP hat sich geändert → *Verbindung → Im Netz suchen*. Im Router eine feste IP reservieren. |
| Drucker fehlt in Chrome | Chrome einmal komplett neu starten. |

---

## English

### What is this?
Two ready-made install packages that fully set up a label printer on Ubuntu: driver, CUPS printer
(print from **any** application), a dark-style GUI, desktop and dock shortcuts.

**T50 Manager** (Katasymbol T50M Pro)
- choose **USB or Bluetooth**; Bluetooth re-pairs automatically after power-on
- **label designer**: text, logos via Ctrl+V, QR codes; drag to move and resize
- all installed **fonts with preview**, undo/redo
- saved labels in `~/t50-manager/etiketten` – the PNG files stay **editable**
- **true-size** preview, 1–20 copies, optional LAN sharing

**420B Label Print** (vretti 420B)
- printers **420B-USB** and **420B-WiFi** in CUPS
- exact sizes (100 × 150 mm etc.), **print darkness**, all driver options
- true-size preview, test page on exactly one label, find the printer on WiFi

Both apps **notify you about new versions** and install them with one click.

### Installation
1. Download the package from [**Releases**](https://github.com/{slug}/releases)
   (`t50-komplett.tar.gz` or `420b-komplett.tar.gz`) – or in a terminal:
   ```bash
   cd ~/Downloads
   {dl('t50')}
   {dl('420b')}
   ```
2. Extract and install (do **not** use `sudo` – the script asks for your password itself):
   ```bash
   tar xzf t50-komplett.tar.gz && cd t50-komplett && ./setup.sh
   ```
   or
   ```bash
   tar xzf 420b-komplett.tar.gz && cd 420b-komplett && ./setup.sh
   ```
3. Switch the printer on. The app starts automatically at the end.

`setup.sh` removes older installations first; **saved labels and settings are kept**.

#### Note for the vretti 420B – vendor driver
The print filter `4BARCODE` (model 4B-2054L) belongs to the manufacturer and is **not** included here.
`setup.sh` finds it automatically (Downloads, `/opt`, USB stick under `/media`, existing installation)
or asks for the folder/archive from the **USB stick shipped with the printer** or the vendor's Linux driver:
```bash
DRIVER_DIR=/path/to/driver ./setup.sh
```
Set the WiFi address directly: `WIFI_IP=192.168.1.50 ./setup.sh`

### Updates
The apps check for a newer release on start-up and every 6 hours. A banner
**“Update available – install now”** appears; one click downloads the package and runs
`setup.sh` in a terminal window. Manually: T50 Manager → *System → Updates*,
420B Label Print → *Werkzeuge → Nach Updates suchen*.

### Uninstall
```bash
~/t50-manager/paket/setup.sh clean
~/420b-manager/paket/setup.sh clean
```

### Troubleshooting
| Problem | Solution |
|---|---|
| T50 not reachable via Bluetooth | Switch it on and wait ~20 s (it re-pairs automatically). Disconnect the phone app first. |
| Print runs onto the next label | Choose **100 × 150 mm** instead of “4 × 6 inch”; in 420B Label Print use *Werkzeuge → Lückensensor einmessen*. |
| 420B-WiFi does not print | The IP changed → *Verbindung → Im Netz suchen*. Reserve a fixed IP in your router. |
| Printer missing in Chrome | Restart Chrome completely. |

---

## Änderungen / Changes
Siehe / see [CHANGELOG.md](CHANGELOG.md).

## Credits / Lizenz / License
- Own code: **MIT** – see [LICENSE](LICENSE).
- T50 driver: [supvan-cups](https://github.com/heeen/supvan-cups) by Florian Hänel (MIT); downloaded during
  installation and extended by `t50/patches/supvan-cups-t50.patch`.
- vretti 420B: vendor filter `4BARCODE` © 4BARCODE – **not included**, see above.
- Not affiliated with Katasymbol, Supvan, vretti or 4BARCODE. All trademarks belong to their owners.
"""
open(os.path.join(work, "README.md"), "w").write(readme)

open(os.path.join(work, "LICENSE"), "w").write(f"""MIT License

Copyright (c) {year} {author}

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
""")

open(os.path.join(work, "THIRD-PARTY.md"), "w").write("""# Third-party components

| Component | License | How it is used |
|---|---|---|
| [supvan-cups](https://github.com/heeen/supvan-cups) – Copyright (c) 2026 Florian Hänel | MIT | cloned at install time (pinned commit) and patched with `t50/patches/supvan-cups-t50.patch` |
| 4BARCODE CUPS filter `4BARCODE` + PPD `4B-2054L.ppd` | proprietary (vendor) | **not distributed**; taken from the user's own vendor driver during installation |
| GTK, libadwaita, CUPS, PyGObject, python3-qrcode, poppler | LGPL/GPL/Apache/BSD (system packages) | installed from Ubuntu repositories |
""")

open(os.path.join(work, ".gitignore"), "w").write(
    "__pycache__/\n*.pyc\n*.log\n*.tar.gz\n"
    "# Hersteller-Dateien – nur lokal, niemals veröffentlichen\n"
    "420b/treiber/4BARCODE\n420b/treiber/4B-2054L.ppd\n")
