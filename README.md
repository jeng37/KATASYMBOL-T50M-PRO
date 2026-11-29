<!-- Diese Datei wird von tools/gen-docs.py erzeugt. Änderungen bitte dort vornehmen. -->
# KATASYMBOL T50M PRO & Vretti 420B (4BARCODE 4B-2054L)

<p>
  <img alt="views" src="https://komarev.com/ghpvc/?username=jeng37-katasymbol-t50m-pro&label=views&color=0e75b6&style=flat">
  <a href="https://github.com/jeng37/KATASYMBOL-T50M-PRO/releases"><img alt="downloads" src="https://img.shields.io/github/downloads/jeng37/KATASYMBOL-T50M-PRO/total?label=downloads&color=2ea44f"></a>
  <a href="https://github.com/jeng37/KATASYMBOL-T50M-PRO/stargazers"><img alt="stars" src="https://img.shields.io/github/stars/jeng37/KATASYMBOL-T50M-PRO?style=flat&color=yellow"></a>
  <img alt="license" src="https://img.shields.io/github/license/jeng37/KATASYMBOL-T50M-PRO">
</p>

<p><a href="https://buymeacoffee.com/jeng37"><img alt="Buy Me a Coffee" src="https://img.shields.io/badge/Buy%20me%20a%20coffee-FFDD00?style=for-the-badge&logo=buymeacoffee&logoColor=black"></a><br>
<sub>☕ Gefällt dir das Projekt? Ein Kaffee hilft beim Weiterentwickeln. · Like this project? A coffee helps keep it going.</sub></p>

**Etikettendrucker unter Ubuntu / Label printers on Ubuntu** · **🇩🇪 [Deutsch](#deutsch) · 🇬🇧 [English](#english)**

Tools for two cheap thermal label printers on **Ubuntu 24.04 (x86-64)**:

| Printer | App | Connection | Latest |
|---|---|---|---|
| **Katasymbol T50M Pro** (Supvan T50) | T50 Manager | USB · Bluetooth | t50-v10 |
| **vretti 420B** (4BARCODE 4B-2054L) | 420B Label Print | USB · WiFi | 420b-v10 |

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

<p><img src="docs/screenshots/t50/T50M Pro1.png" width="420" alt="T50M Pro1"> <img src="docs/screenshots/t50/T50M Pro2.png" width="420" alt="T50M Pro2"> </p>

**420B Label Print** (vretti 420B)
- Drucker als **420B-USB** und **420B-WiFi** in CUPS
- exakte Formate (100 × 150 mm usw.), **Druckschwärze**, alle Treiber-Optionen
- Vorschau in Originalgröße, Testseite auf genau einem Etikett, Drucker im WLAN suchen

<p><img src="docs/screenshots/420b/420B_1.png" width="420" alt="420B_1"> <img src="docs/screenshots/420b/420B_2.png" width="420" alt="420B_2"> </p>

Beide Apps **melden neue Versionen automatisch** und installieren sie auf Knopfdruck.

### Installation
1. Unter [**Releases**](https://github.com/jeng37/KATASYMBOL-T50M-PRO/releases) das passende Paket herunterladen
   (`t50-komplett.tar.gz` bzw. `420b-komplett.tar.gz`) – oder im Terminal:
   ```bash
   cd ~/Downloads
   curl -sL "$(curl -s https://api.github.com/repos/jeng37/KATASYMBOL-T50M-PRO/releases | grep -o 'https://[^"]*t50-komplett.tar.gz' | head -1)" -o t50-komplett.tar.gz
   curl -sL "$(curl -s https://api.github.com/repos/jeng37/KATASYMBOL-T50M-PRO/releases | grep -o 'https://[^"]*420b-komplett.tar.gz' | head -1)" -o 420b-komplett.tar.gz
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

<p><img src="docs/screenshots/t50/T50M Pro1.png" width="420" alt="T50M Pro1"> <img src="docs/screenshots/t50/T50M Pro2.png" width="420" alt="T50M Pro2"> </p>

**420B Label Print** (vretti 420B)
- printers **420B-USB** and **420B-WiFi** in CUPS
- exact sizes (100 × 150 mm etc.), **print darkness**, all driver options
- true-size preview, test page on exactly one label, find the printer on WiFi

<p><img src="docs/screenshots/420b/420B_1.png" width="420" alt="420B_1"> <img src="docs/screenshots/420b/420B_2.png" width="420" alt="420B_2"> </p>

Both apps **notify you about new versions** and install them with one click.

### Installation
1. Download the package from [**Releases**](https://github.com/jeng37/KATASYMBOL-T50M-PRO/releases)
   (`t50-komplett.tar.gz` or `420b-komplett.tar.gz`) – or in a terminal:
   ```bash
   cd ~/Downloads
   curl -sL "$(curl -s https://api.github.com/repos/jeng37/KATASYMBOL-T50M-PRO/releases | grep -o 'https://[^"]*t50-komplett.tar.gz' | head -1)" -o t50-komplett.tar.gz
   curl -sL "$(curl -s https://api.github.com/repos/jeng37/KATASYMBOL-T50M-PRO/releases | grep -o 'https://[^"]*420b-komplett.tar.gz' | head -1)" -o 420b-komplett.tar.gz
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


## ☕ Unterstützen / Support
Alles hier ist kostenlos und quelloffen. Wenn dir die Tools Zeit oder Ärger erspart haben,
freue ich mich über einen Kaffee – das hilft bei Pflege, neuen Druckern und Test-Hardware.

Everything here is free and open source. If these tools saved you time or frustration,
a coffee helps with maintenance, new printers and test hardware.

<a href="https://buymeacoffee.com/jeng37"><img alt="Buy Me a Coffee" src="https://img.shields.io/badge/Buy%20me%20a%20coffee-FFDD00?style=for-the-badge&logo=buymeacoffee&logoColor=black"></a>

## Credits / Lizenz / License
- Own code: **MIT** – see [LICENSE](LICENSE).
- T50 driver: [supvan-cups](https://github.com/heeen/supvan-cups) by Florian Hänel (MIT); downloaded during
  installation and extended by `t50/patches/supvan-cups-t50.patch`.
- vretti 420B: vendor filter `4BARCODE` © 4BARCODE – **not included**, see above.
- Not affiliated with Katasymbol, Supvan, vretti or 4BARCODE. All trademarks belong to their owners.
