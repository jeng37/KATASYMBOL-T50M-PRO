# Entwicklung / Development

Alles liegt in **`~/t50-manager/dev`** – das ist gleichzeitig das Git-Repository auf GitHub.
Everything lives in **`~/t50-manager/dev`**, which is also the GitHub repository.

```
~/t50-manager/dev/
├── t50/            Paket T50 Manager      (setup.sh, app/, system/, patches/, NEUERUNGEN.md)
├── 420b/           Paket 420B Label Print (setup.sh, app/, system/, treiber/, NEUERUNGEN.md)
├── tools/
│   ├── label-dev   Werkzeug für Import, Test-Installation und Freigabe
│   └── gen-docs.py erzeugt README.md (DE/EN), LICENSE, THIRD-PARTY.md, .gitignore
├── README.md  CHANGELOG.md  LICENSE  THIRD-PARTY.md
```

## Ablauf / Workflow

| Schritt | Befehl | Was passiert |
|---|---|---|
| einmalig | `~/t50-manager/dev/tools/label-dev setup` | GitHub-Anmeldung, Repository, Befehl `label-dev` |
| neue Version übernehmen | `label-dev import ~/Downloads/t50-komplett.tar.gz` | ersetzt `dev/t50` (Hersteller-Treiber bleibt) |
| lokal testen | `label-dev install t50` | installiert genau den Stand aus `dev/t50` |
| Überblick | `label-dev status` | Version in Entwicklung / installiert / auf GitHub |
| freigeben | `label-dev release t50` | Neuerungen (DE/EN) prüfen → CHANGELOG, README, Commit, Push, Release |

Statt `t50` geht auch `420b` oder `all`.

## Regeln
- **Neue Version = höhere `APP_VERSION`** in `app/…py`. Gleiche Nummer wird nicht erneut veröffentlicht.
- **`NEUERUNGEN.md`** je Paket mit den Abschnitten `## DE` und `## EN` – daraus werden Release-Text und CHANGELOG.
- Freigabe nur nach lokalem Test (`label-dev install`); sonst fragt `label-dev release` nach.
- **Nie veröffentlicht:** Hersteller-Treiber `420b/treiber/4BARCODE` und `4B-2054L.ppd` (in `.gitignore`),
  persönliche Daten (IP, MAC, Seriennummern, Bluetooth-Adressen, Rechnername) – `label-dev release` prüft das
  und bricht ab.
- `setup.sh` (T50) löscht beim Bereinigen nie `~/t50-manager/dev` und `~/t50-manager/etiketten`.
