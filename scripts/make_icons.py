"""Regenerate the app icons in gametracker/static/icons from favicon.svg.

Pillow cannot draw SVG, so this renders with headless Chromium (Playwright):
    pip install playwright && playwright install chromium
    python scripts/make_icons.py
Only needed when the logo changes; the PNGs are committed.
"""
import os

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "gametracker", "static")
SVG = open(os.path.join(STATIC, "favicon.svg"), encoding="utf-8").read()
BG = "#0d1017"      # the app background
LOGO = SVG.replace("<svg ", '<svg width="100%" height="100%" ', 1)

# name, size, maskable (full-bleed square with the logo inside the 80% safe zone)
ICONS = [("icon-192.png", 192, False), ("icon-512.png", 512, False),
         ("icon-maskable-512.png", 512, True), ("apple-touch-icon.png", 180, True)]

with sync_playwright() as p:
    browser = p.chromium.launch()
    for name, size, maskable in ICONS:
        page = browser.new_page(viewport={"width": size, "height": size})
        if maskable:
            inner = int(size * 0.72)
            html = (f'<body style="margin:0;background:{BG};display:grid;place-items:center;width:{size}px;height:{size}px">'
                    f'<div style="width:{inner}px;height:{inner}px">{LOGO}</div></body>')
        else:
            html = (f'<body style="margin:0;background:transparent;width:{size}px;height:{size}px">'
                    f'{LOGO}</body>')
        page.set_content(html)
        page.screenshot(path=os.path.join(STATIC, "icons", name), omit_background=not maskable,
                        clip={"x": 0, "y": 0, "width": size, "height": size})
        page.close()
    browser.close()
print("ok")
