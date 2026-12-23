#!/usr/bin/env python3
"""Embed the compiled stylesheet and fonts into spectrogram_player.html.

The player must work with no network, so nothing may be loaded from a CDN. Run
this after adding or removing Tailwind classes in the page:

    npm install --prefix /some/dir tailwindcss@3
    python3 tools/build_assets.py /some/dir/node_modules/.bin/tailwindcss
"""

from __future__ import annotations

import base64
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "spectrogram_player.html"
FONTS = Path(__file__).resolve().parent / "fonts"

REPLACED = (
    r'[ \t]*<style id="generated-assets">.*?</style>\n',
    r'[ \t]*<style id="offline-tailwind-fallback">.*?</style>\n',
    r'[ \t]*<script src="https://cdn\.tailwindcss\.com"></script>\n',
    r'[ \t]*<link[^>]+fonts\.(?:googleapis|gstatic)\.com[^>]*>\n',
)


def font_face(family: str, weight: str, filename: str) -> str:
    data = base64.b64encode((FONTS / filename).read_bytes()).decode("ascii")
    return (
        f"@font-face {{ font-family: '{family}'; font-style: normal; font-weight: {weight}; "
        f"font-display: swap; src: url(data:font/woff2;base64,{data}) format('woff2'); }}\n"
    )


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    html = HTML.read_text(encoding="utf-8")
    for pattern in REPLACED:
        html = re.sub(pattern, "", html, flags=re.S)

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "page.html").write_text(html, encoding="utf-8")
        (work / "in.css").write_text("@tailwind base;\n@tailwind components;\n@tailwind utilities;\n")
        subprocess.run(
            [sys.argv[1], "-i", "in.css", "-o", "out.css", "--content", "page.html", "--minify"],
            cwd=work,
            check=True,
        )
        css = (work / "out.css").read_text(encoding="utf-8")

    block = (
        '  <style id="generated-assets">\n'
        + font_face("Inter", "400 700", "inter-latin.woff2")
        + font_face("Share Tech Mono", "400", "share-tech-mono-latin.woff2")
        + css
        + "\n  </style>\n"
    )
    HTML.write_text(html.replace("</head>", block + "</head>", 1), encoding="utf-8")
    print(f"Embedded {len(css)} bytes of CSS and 2 fonts into {HTML.name}")


if __name__ == "__main__":
    main()
