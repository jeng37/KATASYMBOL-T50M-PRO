#!/usr/bin/env python3
"""Passt die Original-PPD des Herstellers (4BARCODE 4B-2054L) für den vretti 420B an.

- fügt die Formate 100x150, 100x100, 100x50 und 50x30 mm hinzu
- setzt sinnvolle Standards (100x150 mm, Lücke 3 mm, Schwärze 10, Tempo 5)
- lässt NickName und cupsFilter UNVERÄNDERT: der Hersteller-Filter prüft genau diese Werte

Aufruf: ppd-patch.py <eingabe.ppd[.gz]> <ausgabe.ppd>
"""
import gzip
import re
import sys

SIZES = [("100x150mm", 100, 150), ("100x100mm", 100, 100), ("100x50mm", 100, 50), ("50x30mm", 50, 30)]
DEFAULTS = {"PageSize": "100x150mm", "PageRegion": "100x150mm", "PaperType": "LabelGaps",
            "GapsHeight": "3", "Darkness": "10", "PrintSpeed": "5"}


def pt(mm):
    return f"{mm * 72 / 25.4:.2f}"


def main(src, dst):
    raw = gzip.open(src).read() if src.endswith(".gz") else open(src, "rb").read()
    s = raw.decode("latin-1")
    if "*PageSize 100x150mm/" not in s:
        for kind in ("PageSize", "PageRegion", "ImageableArea", "PaperDimension"):
            m = list(re.finditer(rf"^\*{kind} w4h6/[^\n]*$", s, re.M))
            if not m:
                sys.exit(f"PPD passt nicht: *{kind} w4h6 fehlt (ist das die 4B-2054L-PPD?)")
            lines = []
            for name, w, h in SIZES:
                lab = f"{name}/{w} x {h} mm"
                W, H = pt(w), pt(h)
                if kind in ("PageSize", "PageRegion"):
                    lines.append(f'*{kind} {lab}: "<</PageSize[{W} {H}]/ImagingBBox null>>setpagedevice"')
                elif kind == "ImageableArea":
                    lines.append(f'*ImageableArea {lab}: "0 0 {W} {H}"')
                else:
                    lines.append(f'*PaperDimension {lab}: "{W} {H}"')
            end = m[-1].end()
            s = s[:end] + "\n" + "\n".join(lines) + s[end:]
    for k, v in DEFAULTS.items():
        s = re.sub(rf"^\*Default{k}: .*$", f"*Default{k}: {v}", s, count=1, flags=re.M)
    open(dst, "w", encoding="latin-1").write(s)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
