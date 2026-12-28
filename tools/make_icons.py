#!/usr/bin/env python3
"""Draw the app icon as SVG, then render the PNG sizes with headless Chrome.

    python3 tools/make_icons.py             # writes src/icons/*.svg and *.png
    CHROME=/path/to/chrome python3 tools/make_icons.py

The artwork is the Scope Builder mark, Casebook's sibling (casebook/design/favicon.svg): a page, the agreed
scope, with a tick, drawn on Casebook's 32-unit grid with its ink outline and accent stroke. The paths match LOGO in build.py.
  icon.svg      browser tab: the mark alone, in the light or dark theme's colours, as Casebook's tab icon is
  app.svg       the "any" app icon: the mark on a rounded square of paper
  apple.svg     iOS home screen: the same on a full square, as iOS rounds the corners itself
  maskable.svg  Android home screen: may be cropped to a circle, so the mark stays in the central 80% safe zone
"""
import os, shutil, subprocess, tempfile
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / 'src' / 'icons'
PAPER, RAISED, INK, ACCENT = '#f6f2ea', '#fcfaf5', '#1d1b18', '#006f66'
MARK = (f'<path d="M7 4 H19 L25 10 V28 H7 Z" fill="{RAISED}" stroke="{INK}" stroke-width="2.2" stroke-linejoin="round"/>'
        f'<path d="M19 4 V10 H25" fill="none" stroke="{INK}" stroke-width="2.2" stroke-linejoin="round"/>'
        f'<path d="M10.5 18.5 L14.5 22.5 L21.5 14.5" fill="none" stroke="{ACCENT}" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>')

(OUT / 'icon.svg').write_text('''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">
  <!-- The Scope Builder mark (LOGO in build.py), in the light and dark themes' colours, as Casebook's tab icon is. -->
  <style>
    .page { fill: #fcfaf5; stroke: #1d1b18; } .fold { stroke: #1d1b18; } .tick { stroke: #006f66; }
    @media (prefers-color-scheme: dark) { .page { fill: #201e1b; stroke: #ebe5d9; } .fold { stroke: #ebe5d9; } .tick { stroke: #84c7bd; } }
  </style>
  <path class="page" d="M7 4 H19 L25 10 V28 H7 Z" stroke-width="2.2" stroke-linejoin="round"/>
  <path class="fold" d="M19 4 V10 H25" fill="none" stroke-width="2.2" stroke-linejoin="round"/>
  <path class="tick" d="M10.5 18.5 L14.5 22.5 L21.5 14.5" fill="none" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>
</svg>
''')


def square(scale, rounded):
    """the mark centred on a 512 square of paper, scale = the mark's height as a share of the square"""
    k = 512 * scale / 24  # the mark is 24 units tall (y 4 to 28)
    corners = ' rx="112"' if rounded else ''
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><rect width="512" height="512"{corners} fill="{PAPER}"/>'
            f'<g transform="translate(256 256) scale({k:.3f}) translate(-16 -16)">{MARK}</g></svg>\n')

(OUT / 'app.svg').write_text(square(0.66, True))
(OUT / 'apple.svg').write_text(square(0.66, False))
(OUT / 'maskable.svg').write_text(square(0.56, False))  # the corners of the page stay inside the 80% circle

CHROME = os.environ.get('CHROME') or shutil.which('chromium') or shutil.which('google-chrome') or \
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'


def render(svg, size, png):
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / 'r.html'
        page.write_text(f'<html><body style="margin:0"><img src="{(OUT / svg).as_uri()}" width="{size}" height="{size}" style="display:block"></body></html>')
        subprocess.run([CHROME, '--headless', '--disable-gpu', '--hide-scrollbars', '--default-background-color=00000000',
                        f'--user-data-dir={tmp}/profile', f'--window-size={size},{size}', f'--screenshot={OUT / png}', page.as_uri()],
                       check=True, capture_output=True)


for svg, size, png in [('icon.svg', 32, 'favicon-32.png'), ('app.svg', 192, 'icon-192.png'), ('app.svg', 512, 'icon-512.png'),
                       ('apple.svg', 180, 'apple-touch-icon.png'),
                       ('maskable.svg', 192, 'maskable-192.png'), ('maskable.svg', 512, 'maskable-512.png')]:
    render(svg, size, png)
print('icons written to', OUT)
