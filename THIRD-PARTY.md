# Third-party components

| Component | License | How it is used |
|---|---|---|
| [supvan-cups](https://github.com/heeen/supvan-cups) – Copyright (c) 2026 Florian Hänel | MIT | cloned at install time (pinned commit) and patched with `t50/patches/supvan-cups-t50.patch` |
| 4BARCODE CUPS filter `4BARCODE` + PPD `4B-2054L.ppd` | proprietary (vendor) | **not distributed**; taken from the user's own vendor driver during installation |
| GTK, libadwaita, CUPS, PyGObject, python3-qrcode, poppler | LGPL/GPL/Apache/BSD (system packages) | installed from Ubuntu repositories |
