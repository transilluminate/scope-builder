#!/usr/bin/env python3
"""Check the CSV data and bake it into one self-contained HTML file.

    python3 build.py              # builds every trust in data/trusts/
    python3 build.py krft         # builds one trust

Output: dist/<trust>-scope-builder.html  (no dependencies, opens from file:// or email)
Standard library only.
"""
import base64, csv, datetime, hashlib, html, io, json, os, re, shutil, subprocess, sys, urllib.parse
from pathlib import Path

ROOT = Path(__file__).parent
# a local workshop build can point these elsewhere: SCOPE_DATA=local/data SCOPE_DIST=local/dist
DATA = Path(os.environ.get('SCOPE_DATA') or ROOT / 'data').resolve()
DIST = Path(os.environ.get('SCOPE_DIST') or ROOT / 'dist').resolve()
SHARED = ['legal/professions.csv', 'legal/cd_named.csv', 'legal/routes.csv', 'legal/sources.csv', 'medicines.csv',
          'dmd/medicine_routes.csv', 'dmd/dmd_release.csv', 'frozen_ids.csv']
TRUST = ['trust.csv', 'profiles.csv', 'menu.csv']
FORMULARY_HEADER = 'medicine_id,status,listed_as\n'
# formulary details from data/formularies/<id>/about.csv, shown to the page as these trust.csv keys
FORMULARY_KEYS = {'name': 'formulary_name', 'full_name': 'formulary_source', 'imported': 'formulary_imported',
                  'licence': 'formulary_licence', 'permission': 'formulary_permission'}
FAMILIES = {'oral', 'mucosal', 'injection', 'inhaled', 'topical', 'rectal'}
SCHEDULE_ORDER = ['1', '2', '3', '4-1', '4-2', '5']
SCHEDULES = {''} | set(SCHEDULE_ORDER)


SUGGESTED = {'', 'specialist', 'emergency'}  # a profile row's optional suggested decision; a tick already means in scope


def read(path):
    text = path.read_text(encoding='utf-8-sig')  # tolerate Excel's BOM
    return text, list(csv.DictReader(io.StringIO(text)))


def check(t, trust):
    errs, warns = [], []
    def need(cond, msg):
        if not cond: errs.append(f'[{trust}] {msg}')
    def warn(cond, msg):
        if not cond: warns.append(f'[{trust}] note: {msg}')

    profs = {r['profession_id'] for r in t['professions.csv']}
    routes = {r['route_id']: r for r in t['routes.csv']}
    classes = {r['legal_class'] for r in routes.values()}
    meds = {r['medicine_id']: r for r in t['medicines.csv']}

    for r in t['professions.csv']:
        need(r['cd_rule'] in {'any', 'named', 'none'}, f"professions.csv {r['profession_id']}: cd_rule must be any/named/none")
        need(r['schedule5'] in {'any', 'named'}, f"professions.csv {r['profession_id']}: schedule5 must be any/named")
    for i, r in enumerate(t['cd_named.csv'], 2):
        need(r['profession_id'] in profs, f"cd_named.csv line {i}: unknown profession {r['profession_id']!r}")
        need(r['medicine_id'] in meds, f"cd_named.csv line {i}: unknown medicine {r['medicine_id']!r}")
        need(r['legal_class'] in classes, f"cd_named.csv line {i}: legal_class {r['legal_class']!r} not used by any route")
    for k, r in routes.items():
        need(r['family'] in FAMILIES, f"routes.csv {k}: family {r['family']!r} not one of {sorted(FAMILIES)}")
    for k, m in meds.items():
        need(m['cd_schedule'] in SCHEDULES, f"medicines.csv {k}: cd_schedule {m['cd_schedule']!r} not one of {sorted(SCHEDULES)}")
        need(not m['cd_ingredient'] or m['cd_ingredient'] in meds, f"medicines.csv {k}: cd_ingredient {m['cd_ingredient']!r} unknown")
    # the legal gate must never miss a controlled drug: our schedule must match dm+d's most restrictive one
    dmd = {}
    for r in t['medicine_routes.csv']:
        dmd.setdefault(r['medicine_id'], {})[r['route']] = r['cd_schedules'].split()
    for k, m in meds.items():
        seen_sch = sorted({s for v in dmd.get(k, {}).values() for s in v}, key=SCHEDULE_ORDER.index)
        if m.get('dmd_vtm'):
            need((seen_sch[0] if seen_sch else '') == m['cd_schedule'],
                 f"medicines.csv {k}: cd_schedule {m['cd_schedule']!r} but dm+d products are {' '.join(seen_sch) or 'not controlled'}")
    seen = set()
    for i, r in enumerate(t['menu.csv'], 2):
        need(r['medicine_id'] in meds, f"menu.csv line {i}: unknown medicine {r['medicine_id']!r} (add it to medicines.csv)")
        need(r['route'] in routes, f"menu.csv line {i}: unknown route {r['route']!r} (see legal/routes.csv)")
        if meds.get(r['medicine_id'], {}).get('dmd_vtm'):
            warn(r['route'] in dmd.get(r['medicine_id'], {}), f"menu.csv line {i}: no dm+d product for {r['medicine_id']} by {r['route']} (off-label route?)")
        k = (r['system'], r['presentation'], r['medicine_id'], r['route'])
        need(k not in seen, f'menu.csv line {i}: duplicate row'); seen.add(k)
    # profiles: named subsets of the menu, one CSV each, listed in profiles.csv
    items = {f"{r['medicine_id']}|{r['route']}" for r in t['menu.csv']}
    in_any = set()
    ids = [r['profile_id'] for r in t['profiles.csv']]
    need(len(set(ids)) == len(ids), 'profiles.csv: duplicate profile_id')
    for r in t['profiles.csv']:
        need(r['default'].strip().upper() in {'', 'Y'}, f"profiles.csv {r['profile_id']}: default must be Y (ticked for everyone) or blank")
    for pid, rows in t['__profiles'].items():
        need(pid in ids, f'profiles/{pid}.csv is not listed in profiles.csv')
        pseen = set()
        for i, r in enumerate(rows, 2):
            k = f"{r['medicine_id']}|{r['route']}"
            need(k in items, f'profiles/{pid}.csv line {i}: {k} is not on the menu')
            need(k not in pseen, f'profiles/{pid}.csv line {i}: duplicate'); pseen.add(k); in_any.add(k)
            need((r.get('suggested') or '') in SUGGESTED, f"profiles/{pid}.csv line {i}: suggested {r.get('suggested')!r} must be blank or one of {sorted(SUGGESTED - {''})}")
    for pid in ids:
        need(pid in t['__profiles'], f'profiles.csv lists {pid!r} but profiles/{pid}.csv is missing')
    for k in sorted(items - in_any):
        warn(False, f'{k} is on the menu but in no profile (shown only with "All medicines")')
    # ids that appear in scope links and fingerprints are permanent: route ids, and medicine ids with no dm+d code
    frozen = {(r['kind'], r['id']) for r in t['frozen_ids.csv']}
    current = {('route', k) for k in routes} | {('local_medicine', k) for k, m in meds.items() if not m.get('dmd_vtm')}
    for kind, k in sorted(frozen):
        if kind == 'route':
            need(k in routes, f'route id {k!r} is frozen (scope links use it) and cannot be removed or renamed')
        elif kind == 'local_medicine':
            need(k in meds, f'medicine id {k!r} is frozen (scope links use it) and cannot be removed or renamed')
    for kind, k in sorted(current - frozen):
        need(False, f'new {kind.replace("_", " ")} id {k!r}: ids are permanent once used in scope links, so add it to data/frozen_ids.csv deliberately')
    spec = (ROOT / 'SPEC.md').read_text(encoding='utf-8')  # the open format document lists every route id
    for k in sorted(routes):
        need(f'| `{k}` |' in spec, f'route id {k!r} is not in the route table in SPEC.md, section 2.2')
    for i, r in enumerate(t['formulary.csv'], 2):
        need(r['medicine_id'] in meds, f"formulary.csv line {i}: unknown medicine {r['medicine_id']!r}")
        # listed or not found, and nothing else: no entry names, links, restrictions or guidance
        need(set(r) == {'medicine_id', 'status', 'listed_as'}, f"formulary.csv line {i}: only medicine_id and status are published")
        need(r['status'] in {'', 'Y'}, f"formulary.csv line {i}: status must be Y (listed) or blank (not found)")
    fid = {r['key']: r['value'] for r in t['trust.csv']}.get('formulary', '')
    if fid:
        listed = {r['medicine_id'] for r in t['formulary.csv']}
        unlisted = sorted({r['medicine_id'] for r in t['menu.csv']} - listed)
        if unlisted:
            warns.append(f'[{trust}] note: {len(unlisted)} menu medicine(s) have no row in formulary {fid!r} '
                         f'(shown as "not checked"; re-run the import): {", ".join(unlisted[:8])}{" ..." if len(unlisted) > 8 else ""}')
    return errs, warns


DMD_MAX_AGE, LEGAL_MAX_AGE = 90, 365  # days


def ai_section(rows):
    if not rows:
        return ''
    n = lambda k: sum(r['source_region'] == k for r in rows)
    return f"""<h2 id="ai">AI summaries</h2>
<p>{len(rows)} medicines have a short summary written by an AI model, mostly on how the medicine works. <b>No clinician has checked them.</b> They are not part of a scope, its link or its fingerprint. Each one says where it came from:</p>
<ul>
<li><b>{n('EU')} from EU product information</b> (European Medicines Agency) and <b>{n('US')} from US product information</b> (FDA labels). The AI was given the manufacturer's text and wrote a line in its own words; a second AI checked all but one of the full set against that text. Each links to its source. EU and US information can differ from the UK's, so check the SPC.</li>
<li><b>{n('')} from the AI model's general knowledge</b>, with no source. They say so, and there is nothing to check them against.</li>
</ul>

"""


def staleness(t, today=None):
    """Old data never stops the build, but it should not go unnoticed: a drug can be rescheduled."""
    today, out = today or datetime.date.today(), []
    D = {r['key']: r['value'] for r in t['dmd_release.csv']}
    try:
        age = (today - datetime.date.fromisoformat(D.get('release_date', ''))).days
        if age > DMD_MAX_AGE:
            out.append(f'dm+d data is {age} days old ({D.get("dmd_release")}): refresh it (see README, "dm+d codes")')
    except ValueError:
        out.append('dm+d release date missing from data/dmd/dmd_release.csv')
    for r in t['sources.csv']:
        try:
            age = (today - datetime.date.fromisoformat(r['checked'])).days
        except ValueError:
            age = None
        if age is None or age > LEGAL_MAX_AGE:
            out.append(f'legal source "{r["source"]}" last checked {r["checked"] or "never"}: re-check it and update data/legal/sources.csv')
    return out


def esc(x):
    return html.escape(str(x or ''), quote=True)


def fmt_date(d):
    try:
        return datetime.date.fromisoformat(d).strftime('%-d %b %Y')
    except (TypeError, ValueError):
        return d or ''


NAV = [('about.html', 'About'), ('legal.html', 'Legal basis'), ('fingerprint.html', 'Fingerprints'),
       ('sources.html', 'Sources and licences'), ('../index.html', 'All Trusts')]
WIDE = {'legal.html', 'fingerprint.html'}  # tables, and the playground
MODES = [('build', 'Build'), ('check', 'Check'), ('document', 'Document')]
# Lucide's icons (ISC licence), as Casebook uses
ICONS = {'build': '<path d="M13 5h8M13 12h8M13 19h8M3 17l2 2 4-4M3 7l2 2 4-4"/>',
         'check': '<path d="m8 11 2 2 4-4M21 21l-4.3-4.3"/><circle cx="11" cy="11" r="8"/>',
         'document': '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2zM14 2v5a1 1 0 0 0 1 1h5M10 9H8M16 13H8M16 17H8"/>',
         'settings': '<path d="M10 5H3M12 19H3M14 3v4M16 17v4M21 12h-9M21 19h-5M21 5h-7M8 10v4M8 12H3"/>',
         'menu': '<path d="M4 5h16M4 12h16M4 19h16"/>'}
def rail_icon(name):
    return ('<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
            f'stroke-linejoin="round" aria-hidden="true" focusable="false">{ICONS[name]}</svg>')

def modes(home=''):
    """The three modes in the rail. On the builder itself they carry how much is in scope, and which one is on."""
    count = '' if home else ' <span class="tcount" id="tabCount"></span>'
    return ('<nav class="modes slides" aria-label="Your scope">'
            + ''.join(f'<a class="tool" href="{home}#{m}" data-mode="{m}">{rail_icon(m)}{t}{count if m == "document" else ""}</a>' for m, t in MODES) + '</nav>')

SETTINGS = f'<button type="button" class="tool rail__settings" data-settings>{rail_icon("settings")}Settings</button>'
def nav(current=''):
    return (''.join(f'<a href="{h}"{' aria-current="page"' if h == current else ''}>{t}</a>' for h, t in NAV)
            + '<button type="button" class="mi" data-settings>Display settings</button>')

# At the foot of every page, as in Casebook
def footer(links=(('about.html', 'Not clinical guidance'), ('accessibility.html', 'Accessibility'), ('sources.html', 'Sources and licences'))):
    items = [f'<a href="{h}">{t}</a>' for h, t in links] + ['<button type="button" data-settings>Display settings</button>']
    return f'<footer class="site-footer no-print"><p>{'<span aria-hidden="true"> · </span>'.join(items)}</p></footer>'

CLOSE_MENU = "document.addEventListener('click',e=>{const m=document.getElementById('more');if(m&&!e.target.closest('#more'))m.open=false});"


# The look Casebook, Casebook Media and this share: casebook-core's, copied into src/core/ by tools/update_core.mjs.
# Order matters: the builder's own style.css comes after, so it can change what it needs to.
CORE = ROOT / 'src' / 'core'
CORE_CSS = ''.join((CORE / f'{name}.css').read_text(encoding='utf-8') for name in ('tokens', 'buttons', 'fields', 'slides', 'overlays'))
# the page's paper, light and dark, so the browser's toolbar runs on into it
THEME, THEME_DARK = re.findall(r'--paper: (#[0-9a-f]{6});', CORE_CSS)[:2]

# Casebook's type (SIL Open Font Licence, see src/fonts/): embedded, so the page stays one file and makes no requests.
# Latin subsets only; anything else falls back to the system font.
FONTS = [('Atkinson Hyperlegible Next', 400, 'normal', 'atkinson-hyperlegible-next-latin-400-normal'),
         ('Atkinson Hyperlegible Next', 400, 'italic', 'atkinson-hyperlegible-next-latin-400-italic'),
         ('Atkinson Hyperlegible Next', 600, 'normal', 'atkinson-hyperlegible-next-latin-600-normal'),
         ('Source Serif 4', 400, 'normal', 'source-serif-4-latin-400-normal'),
         ('Source Serif 4', 600, 'normal', 'source-serif-4-latin-600-normal'),
         ('Atkinson Hyperlegible Mono', 400, 'normal', 'atkinson-hyperlegible-mono-latin-400-normal')]
def page_css():
    faces = ''.join(f"@font-face{{font-family:'{fam}';font-style:{style};font-weight:{w};font-display:swap;"
                    f"src:url(data:font/woff2;base64,{base64.b64encode((ROOT / 'src' / 'fonts' / (f + '.woff2')).read_bytes()).decode()}) format('woff2')}}\n"
                    for fam, w, style, f in FONTS)
    css = (ROOT / 'src' / 'style.css').read_text(encoding='utf-8')
    # the Dark setting: the same colours as a dark device
    dark = re.search(r':root:not\(\[data-theme=light\]\)(\{[^}]*\})', css).group(1)
    css = css.replace('*{box-sizing', f'@media screen{{:root[data-theme=dark]{dark}}}\n*{{box-sizing', 1)
    return faces + CORE_CSS + css

# The Scope Builder mark, Casebook's sibling: a page (the agreed scope) with a tick, drawn on Casebook's grid and
# strokes. Inline, so it takes the theme's colours (.logo rules in style.css); src/icons/icon.svg draws the same paths.
LOGO = ('<svg class="logo" width="20" height="20" viewBox="0 0 32 32" aria-hidden="true" focusable="false">'
        '<path class="logo__page" d="M7 4 H19 L25 10 V28 H7 Z"/><path class="logo__fold" d="M19 4 V10 H25"/>'
        '<path class="logo__tick" d="M10.5 18.5 L14.5 22.5 L21.5 14.5"/></svg>')
REPO = 'https://github.com/transilluminate/scope-builder'


# settings.js runs in the head, on every page, and carries casebook-core's sliding marker with it
SETTINGS_JS = (ROOT / 'src' / 'settings.js').read_text(encoding='utf-8').replace('/*__SLIDES__*/', (CORE / 'slides.js').read_text(encoding='utf-8'))


def head_links(icons, manifest=''):
    """Favicon (inline, so it works from file:// too), home-screen icon, manifest and colours."""
    svg = (ROOT / 'src' / 'icons' / 'icon.svg').read_text(encoding='utf-8')
    data = 'data:image/svg+xml,' + urllib.parse.quote(' '.join(svg.split()), safe=' =:/.-,()')
    return (f'<link rel="icon" type="image/png" sizes="32x32" href="{icons}favicon-32.png">'
            f'<link rel="icon" type="image/svg+xml" href="{data}">'
            f'<link rel="apple-touch-icon" href="{icons}apple-touch-icon.png">'
            + (f'<link rel="manifest" href="{manifest}">' if manifest else '')
            + f'<meta name="theme-color" content="{THEME}" media="(prefers-color-scheme: light)">'
            + f'<meta name="theme-color" content="{THEME_DARK}" media="(prefers-color-scheme: dark)">'
            + '<script>' + SETTINGS_JS + '</script>')


# Content-Security-Policy, as a meta tag so it travels with the file (emailed, saved, on a shared drive; GitHub
# Pages can't send headers). Only the page's own inline scripts run, named by their SHA-256; anything injected
# into the page is refused. It does not prove a file is genuine: whoever edits a script can edit its hash too.
SCRIPT_RE = re.compile(r'<script(?![^>]*\btype="application/json")[^>]*>(.*?)</script>', re.S)
def with_csp(page_html):
    hashes = ' '.join(f"'sha256-{base64.b64encode(hashlib.sha256(m.group(1).encode('utf-8')).digest()).decode()}'"
                      for m in SCRIPT_RE.finditer(page_html))
    policy = (f"default-src 'none'; script-src {hashes or chr(39) + 'none' + chr(39)}; style-src 'unsafe-inline'; font-src data:; "
              "img-src 'self' data:; manifest-src 'self'; worker-src 'self'; base-uri 'none'; form-action 'none'")
    tag = f'<meta http-equiv="Content-Security-Policy" content="{policy}">'
    assert page_html.count('<meta charset="utf-8">') == 1, 'page needs exactly one charset meta'
    return page_html.replace('<meta charset="utf-8">', '<meta charset="utf-8">' + tag, 1)

def page(title, body, css, current, trust_short, script=''):
    """An information page, with the builder's header: the three modes take you back to your scope, as you left it."""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} · Prescribing Scope Builder</title>{head_links('../icons/', 'manifest.webmanifest')}<style>{css}</style></head>
<body><header class="appbar"><div class="in"><a class="brand" href="index.html">{LOGO}Prescribing Scope Builder<span>{esc(trust_short)}</span></a>
<div class="rail">{modes('index.html')}{SETTINGS}<details class="more" id="more"><summary class="tool">{rail_icon('menu')}Menu</summary><div class="menu">{nav(current)}</div></details></div></div></header>
<main class="wrap prose{' wide' if current in WIDE else ''}">{body}</main>{footer()}<script>{CLOSE_MENU}{script}</script></body></html>
"""


def git_commit():
    try:
        sha = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(['git', '-C', str(ROOT), 'status', '--porcelain', '--', 'data', 'src', 'build.py'], capture_output=True, text=True, check=True).stdout.strip()
        return sha + ('-dirty' if dirty else '')  # a build from uncommitted changes must not claim a commit
    except (OSError, subprocess.CalledProcessError):
        return ''


def about_body(t, built):
    T = {r['key']: r['value'] for r in t['trust.csv']}
    D = {r['key']: r['value'] for r in t['dmd_release.csv']}
    menu = t['menu.csv']
    unrev = sum(1 for r in menu if not r['reviewed'])
    profs = t['profiles.csv']
    legal_rows = ''.join(f'<tr><td><a href="{esc(r["url"])}">{esc(r["source"])}</a></td><td>{esc(r["covers"])}</td><td>{esc(fmt_date(r["checked"]))}</td></tr>'
                         for r in t['sources.csv'])
    prof_rows = ''.join(f'<li><b>{esc(p["name"])}</b>: {esc(p["description"])} <span class="muted">({esc(p["source"])}; '
                        f'{"reviewed " + esc(p["reviewed"]) if p["reviewed"] else "not yet reviewed"})</span></li>' for p in profs)
    commit = git_commit()
    return f"""
<h1>About</h1>
<p class="lead">Prescribing Scope Builder helps a non-medical prescriber set out what they prescribe, by medicine and route. A team agrees a profile as the starting point. Each prescriber then keeps only what they are competent in, and gets a document to sign and a link to carry.</p>

<div class="card notice"><h2>Not clinical guidance</h2>
<ul>
<li><b>This is a proof of concept, for demonstration only.</b> The menu and profiles are rough drafts made for the demo and have not been clinically reviewed, and no Trust has adopted it. Do not use a scope made with it to prescribe.</li>
<li>It shows <b>no doses</b> and gives <b>no clinical guidance</b>. Always check the BNF, the SPC and local guidelines. (<a href="sources.html#bnf">Why there's no link to the BNF</a>)</li>
{'<li>The <b>AI summaries</b> are background to help you recognise a medicine. No clinician has checked them, so do not use them for clinical decisions. (<a href="sources.html#ai">How they were made</a>)</li>' if t.get('one_liners') else ''}
<li>It <b>does not grant prescribing authority</b>. A scope of practice is agreed with your clinical supervisor or designated prescribing practitioner and your non-medical prescribing lead, under Trust policy.</li>
<li>The legal check covers <b>controlled drugs by profession</b> (Misuse of Drugs Regulations 2001). Other legal points, such as unlicensed medicines and profession-specific scope, are shown as information. See <a href="legal.html">Legal basis</a>.</li>
<li>Your own competence, local governance and the formulary remain your responsibility.</li>
<li>The menu and profiles are <b>drafts</b>. {unrev} of {len(menu)} menu rows have not yet been clinically reviewed.</li>
</ul></div>

<h2>How it works</h2>
<ol>
<li><b>Professional background</b> sets the legal rules. Anything your profession cannot legally prescribe is greyed out, with the regulation.</li>
<li><b>Profiles</b> are agreed sets of medicines for a role or area, such as Core, ED general or ED Resus. Pick any combination, or All medicines.</li>
<li><b>Decide on each medicine by route</b>: include, include with restriction, continuation only, specialist advice only, exceptional circumstances only, developmental, or exclude.</li>
<li><b>Scope document</b> gathers your decisions into a document to print and sign, with a development plan.</li>
<li><b>Scope link and fingerprint.</b> In <i>Check</i>, <i>Copy link</i> gives a link that opens the scope read-only, with a <i>Can I prescribe…?</i> search. The scope travels in the part of the link after <code>#</code>, which browsers never send to a server. The link also records the Trust and data versions it was made with, for context.</li>
</ol>

<h2>Scope fingerprint</h2>
<p>Every scope has a <b>fingerprint</b>: a 64-character code worked out from exactly what the scope permits. The same permissions always give the same fingerprint, and any change to them gives a different one. Record it with the signed scope, and anyone can later check that a scope link is the one that was agreed. See <a href="fingerprint.html">Fingerprints</a> for a plain-English explanation and a playground to try it.</p>

<h2>Why it's different</h2>
<ul>
<li><b>Reproducible.</b> Scopes are keyed on NHS dm+d codes and fixed route ids, with an open specification, so anyone can check a scope without this app.</li>
<li><b>Provable.</b> The fingerprint (a Merkle root, RFC 6962) is the same for the same permissions and different after any change.</li>
<li><b>Joined up.</b> Profession, formulary and profile meet in one place: a clear yes, no or why for the prescriber, shared profiles for the department, and a fingerprint on the signed record for governance.</li>
<li><b>Auditable.</b> dm+d codes let EPMA prescribing data be checked against a scope, to spot learning needs.</li>
<li><b>Not just for ED.</b> It fits any service whose profiles are agreed centrally.</li>
</ul>

<h2>Profiles</h2>
<ul>{prof_rows}</ul>

<h2>Privacy</h2>
<p>The builder runs entirely in your browser. Nothing you enter is sent anywhere. Your draft and your details are kept in this browser's storage on your device as you go, so a refresh or a visit to another page loses nothing; <b>Menu → Start over</b> discards the draft and <b>Forget my details</b> clears your details. <b>Menu → Save to a file</b> downloads everything to your own device, to open later or elsewhere. If you choose <b>Keep on this device</b> for a finished scope, its link is kept too, so the page can open straight to it from your home screen; <b>Remove from this device</b> deletes it. SPC links open emc's search for that medicine's name. AI summaries link to the EMA or DailyMed page they were written from. Your display settings are kept in this browser too, and shared with Casebook on the same site.</p>

<h2>Licence</h2>
<p>The code is MIT licensed and the builder's own content is <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>. <a href="{REPO}">Source on GitHub</a>. What it draws on from others, and on what terms, is in <a href="sources.html">Sources and licences</a>.</p>
{f'<h2>Contact</h2><p>{esc(T["contact"])}</p>' if T.get('contact') else ''}
<p class="small muted">{esc(T.get('menu_status'))}. Page built {esc(fmt_date(built))}{f', version <a href="{REPO}/commit/{esc(commit)}">{esc(commit)}</a>' if commit and not commit.endswith('-dirty') else f', version {esc(commit)}' if commit else ''}.</p>
"""


def sources_body(t, built):
    """Where everything comes from and on what terms, linked from every page's footer."""
    T = {r['key']: r['value'] for r in t['trust.csv']}
    D = {r['key']: r['value'] for r in t['dmd_release.csv']}
    menu = t['menu.csv']
    unrev = sum(1 for r in menu if not r['reviewed'])
    profs = t['profiles.csv']
    legal_rows = ''.join(f'<tr><td><a href="{esc(r["url"])}">{esc(r["source"])}</a></td><td>{esc(r["covers"])}</td><td>{esc(fmt_date(r["checked"]))}</td></tr>'
                         for r in t['sources.csv'])
    prof_rows = ''.join(f'<li><b>{esc(p["name"])}</b>: {esc(p["description"])} <span class="muted">({esc(p["source"])}; '
                        f'{"reviewed " + esc(p["reviewed"]) if p["reviewed"] else "not yet reviewed"})</span></li>' for p in profs)
    commit = git_commit()
    form = t['formulary.csv']
    formulary = f"""<h2 id="formulary">Formulary: {esc(T.get('formulary_source'))}</h2>
<p>We use the formulary for one thing: whether each medicine in this tool is listed on it. The badge says <b>On formulary</b> or <b>Not found on formulary</b>, for {len({r['medicine_id'] for r in form})} medicines. For the {sum(1 for r in form if r['listed_as'])} it lists under a different name, the badge says which, such as <b>On formulary as nitrous oxide</b> for Entonox. That mapping is ours, made by hand.</p>
<p><b>What we don't show or copy:</b> restrictions, guidance, traffic-light ratings, links to its entries, or its full list of medicines. So <b>a listed medicine may still be restricted</b>, for example to a specialty or an indication. Check the live formulary before prescribing.</p>
<p><b>How it is matched:</b> by name. The entries we saved hold no dm+d codes, so we compared each medicine's name and brands with the formulary's A–Z reports, saved by hand on {esc(fmt_date(T.get('formulary_imported')))}. Nothing is collected automatically. A match can be missed or wrong, and the formulary may have changed since. It covers the medicine as a whole, not each route or product.</p>
<p>The medicine codes in this tool come from <a href="#dmd">NHS dm+d</a>, not from the formulary and not from the BNF.</p>
<p>The formulary belongs to its owner, who has not endorsed this tool. Licence: {esc(T.get('formulary_licence') or 'not recorded')}. Permission to republish: {esc(T.get('formulary_permission') or 'not recorded')}.</p>
""" if form else ''
    return f"""
<h1>Sources and licences</h1>
<p class="lead">What the builder draws on, how current it is, and the terms it is used under.</p>
<h2>At a glance</h2>
<div class="tbl"><table><thead><tr><th>Source</th><th>Used for</th><th>Version / checked</th></tr></thead><tbody>
{legal_rows}
<tr><td><a href="https://isd.digital.nhs.uk/trud">NHS dm+d</a> (NHSBSA, via TRUD)</td><td>Medicine codes, controlled-drug schedule of every product by route</td><td>{esc(D.get('dmd_release'))} ({esc(fmt_date(D.get('release_date')))})</td></tr>
<tr><td>{esc(T.get('formulary_source'))}</td><td>Whether each medicine is listed on the local formulary: yes, or not found (<a href="#formulary">what we use</a>)</td><td>Imported {esc(fmt_date(T.get('formulary_imported')))}</td></tr>
<tr><td><a href="https://www.medicines.org.uk/emc">emc</a> (Datapharm)</td><td>"SPC ↗" links to emc's search for each medicine, with Datapharm's permission. Nothing is copied from emc.</td><td>Links only</td></tr>
<tr><td>Menu and profiles</td><td>Presentations, medicines and routes offered, and the profiles</td><td>{len(menu)} rows, {unrev} unreviewed; {len(profs)} profiles</td></tr>
</tbody></table></div>

{formulary}
<h2 id="dmd">Medicine names and codes: dm+d</h2>
<p>Medicines are identified by their code in the NHS Dictionary of Medicines and Devices (dm+d), which also gives the controlled-drug schedule of every product by route. Contains public sector information licensed under the <a href="https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/">Open Government Licence v3.0</a>: medicine data from dm+d (NHS Business Services Authority, via NHS TRUD) and legislation from legislation.gov.uk.</p>

<h2 id="law">The law</h2>
<p>Which controlled drugs each profession can prescribe comes from the Misuse of Drugs Regulations 2001. The rules, and the open questions, are in <a href="legal.html">Legal basis</a>.</p>

<h2 id="menu">Menu and profiles</h2>
<p>The menu groups medicines by clinical area and says what each is used for. The areas are the project's own. They began as headings in its first draft menu, and correspond to the clinical systems in the Royal College of Emergency Medicine's EM-ACP Adult Curriculum (2nd edition, 2025), shortened and merged, plus paediatrics. Most of the menu was filed into them from those curriculum systems. RCEM has not reviewed or endorsed this tool. The areas do not come from the BNF, and its chapters and sections are not used. The menu began as a draft written partly by AI, was extended from an emergency medicine knowledge base, and the profiles were picked from it by an emergency care advanced clinical practitioner. <b>{unrev} of {len(menu)} rows have not been clinically reviewed.</b></p>

{ai_section(t.get('one_liners'))}<h2 id="spc">SPCs and leaflets: emc</h2>
<p>The "SPC ↗" links open a search for the medicine on the <a href="https://www.medicines.org.uk/emc">electronic medicines compendium</a> (emc). Its publisher, Datapharm, gave permission for them. Nothing is copied from emc.</p>

<h2 id="bnf">Why there's no link to the BNF</h2>
<p>Check the BNF as you normally would. The builder names it but doesn't link to it, and doesn't arrange medicines by its chapters.</p>
<p>In December 2026 we asked Pharmaceutical Press, which publishes the BNF, for permission to link to BNF pages. They told us that the BNF's licence gives no permission to link to it, whether from inside the NHS or outside, so linking needs a licence. The way the BNF's chapters are ordered and structured is also their intellectual property, so arranging medicines by those chapters needs a second licence. Each licence normally costs £15,450 a year, £30,900 for both, before any NHS discount. We have neither, so we do neither.</p>
<p>For comparison: the BNF website's <code>robots.txt</code> file names a sitemap (<code>bnf.nice.org.uk/sitemap/sitemap-index.xml</code>). A sitemap is how a website tells search engines which of its pages to crawl and index, so that search results can link to them. The BNF's sitemap lists the site's pages, including each drug's own page, and marks them as changing daily (checked 27 December 2026).</p>

<h2 id="design">Design and type</h2>
<p>The look is shared with <a href="https://transilluminate.org/casebook/">Casebook</a>, through <a href="https://github.com/transilluminate/casebook-core">casebook-core</a>. The typefaces are Atkinson Hyperlegible Next and Mono (Braille Institute) and Source Serif 4 (Adobe), under the <a href="https://openfontlicense.org/">SIL Open Font License 1.1</a>.</p>

<p class="small muted">{esc(T.get('menu_status'))}. Page built {esc(fmt_date(built))}{f', version <a href="{REPO}/commit/{esc(commit)}">{esc(commit)}</a>' if commit and not commit.endswith('-dirty') else f', version {esc(commit)}' if commit else ''}.</p>
"""


def accessibility_body():
    return f"""
<h1>Accessibility</h1>
<p class="lead">The builder aims to meet the Web Content Accessibility Guidelines (WCAG) 2.2 at level AA. It has not had a full audit.</p>
<h2>Display settings</h2>
<p><button type="button" class="link-button" data-settings>Display settings</button>, in the menu and at the foot of every page, change the text size, the spacing, the theme (light or dark) and how much moves. They are kept in this browser, and nothing is sent anywhere. If you use Casebook on the same site, the two share them.</p>
<h2>Keyboard</h2>
<p>The builder uses ordinary links, buttons, menus and lists, so Tab, Enter, Space and the arrow keys work as usual. Escape closes a summary or the settings.</p>
<h2>Known issues</h2>
<ul>
<li>It has not been tested with a screen reader such as NVDA or VoiceOver.</li>
<li>On a narrow screen, the profiles matrix and the scope document's tables scroll sideways.</li>
<li>The diagram on the Fingerprints page is visual. The text beside it explains the same idea.</li>
</ul>
<h2>Tell us about a problem</h2>
<p>If something doesn't work for you, please <a href="{REPO}/issues">open an issue on GitHub</a>.</p>
"""

# Sample scope for the fingerprint playground: real dm+d codes, illustrative decisions only.
SAMPLE = [('paracetamol', 'PO', 'include', ''), ('ibuprofen', 'PO', 'include', ''), ('morphine_sulfate', 'IV', 'include', ''),
          ('adrenaline', 'IM', 'emergency', ''), ('co_amoxiclav', 'PO', 'restricted', 'In line with the Trust antimicrobial guideline'),
          ('salbutamol', 'nebulised', 'include', ''), ('ondansetron', 'IV', 'developmental', 'Five supervised cases')]


def fingerprint_sample(t):
    meds = {m['medicine_id']: m for m in t['medicines.csv']}
    routes = {r['route_id']: r for r in t['routes.csv']}
    out = []
    for mid, rid, d, note in SAMPLE:
        m, r = meds.get(mid), routes.get(rid)
        if not m or not r:
            continue
        key = 'dmd:' + '+'.join(sorted(m['dmd_vtm'].split())) if m['dmd_vtm'] else 'local:' + mid
        out.append({'name': m['name'], 'med': key, 'route': rid, 'short': r['short'] or r['name'], 'route_name': r['name'],
                    'family': r['family'], 'd': d, 'note': note})
    return out


def fingerprint_body():
    return """
<h1>Scope fingerprints</h1>
<p class="lead">A fingerprint is a 64-character code worked out from exactly what a scope lets you prescribe. <b>The same permissions always give the same fingerprint. Change anything that matters, even one letter of a restriction, and you get a completely different one.</b> The Trust records the fingerprint when the scope is signed. Later, anyone can open the scope link and see whether it still matches.</p>

<h2>Try it</h2>
<p>This is a small made-up scope. Change a decision, edit the restriction, or shuffle the order, and watch the fingerprint.</p>
<div class="card pg" id="pgBox">
  <div class="pg-left">
  <div class="pg-fp">
    <div class="fp-row"><span class="muted small">Fingerprint</span><code class="fp" id="pgCode"></code></div>
    <code class="fphex pg-hex" id="pgHex"></code>
    <p class="small pg-msg" id="pgMsg" aria-live="polite"></p>
    <div class="pg-status"><span id="pgStatus"></span></div>
    <p class="small muted">Recorded fingerprint: <code id="pgRecorded"></code></p>
    <div class="pg-btns"><button class="button button--quiet" type="button" id="pgShuffle">Shuffle the order</button><button class="button button--quiet" type="button" id="pgRecord">Record this fingerprint</button><button class="button" type="button" id="pgUndo" hidden>Undo my changes</button></div>
  </div>
  <div id="pgRows"></div>
  <p class="small muted" id="pgLeft"></p>
  </div>
  <div class="pg-right">
    <h3>Inside the fingerprint</h3>
    <p class="small muted">Each permission is a leaf on the bottom row. Pairs are combined, level by level, up to the root at the top, which is the fingerprint. <span class="key same">Green</span> boxes are the same as in the recorded fingerprint; <span class="key diff">red</span> boxes differ.</p>
    <div class="pg-tree" id="pgTree"></div>
    <p class="small pg-gone" id="pgGone"></p>
    <p class="small muted pg-tip">Hover over a box, or tap it, to see what it is made of.</p>
    <div class="pg-inspect" id="pgInspect" aria-live="polite"></div>
  </div>
</div>

<h2>What goes in</h2>
<p>Each permission becomes one line of text, called a <b>leaf</b>. The medicine is written as its national dm+d code, so it means the same in every Trust. The lines are sorted by code, so the order you choose things in never matters. In the playground, hover over or tap a box on the bottom row to see its exact line.</p>
<p class="small muted">Only permissions go in. Names, dates, your profession, the Trust, developmental items, exclusions and development plans are all left out, so everyone in a team with the same permissions shares one fingerprint.</p>

<h2>How the lines become one code: the tree</h2>
<p>Each leaf is put through a <b>hash</b> (below). Then pairs of results are joined and hashed again, and again, until one value is left at the top: the <b>root</b>, which is the fingerprint. Each box shows the first four characters of its value. Change one leaf and only the boxes on its path to the top change, but the top always does. Add or remove a permission and the tree reshapes.</p>
<p class="small muted">Each box on the bottom row is labelled with its medicine. The first leaf is a fixed format label, so a fingerprint can never be mistaken for anything else.</p>

<h2>What a hash does</h2>
<p>A hash turns any text into a 64-character code. The same text always gives the same code. Type something, then change one letter:</p>
<div class="card">
  <label class="f" for="hIn">Any text</label>
  <input type="text" id="hIn" value="Morphine IV">
  <p style="margin:10px 0 0"><code class="fphex pg-hex" id="hOut"></code></p>
  <p class="small pg-msg" id="hMsg" aria-live="polite"></p>
  <p class="small muted" id="hRef"></p>
</div>
<p>You cannot work backwards from the code to the text, and nobody has ever found two different texts with the same code.</p>

<h2>The words, in plain English</h2>
<dl class="gloss">
<dt>Fingerprint</dt><dd>The 64-character code for a scope. Same permissions, same fingerprint; different permissions, different fingerprint.</dd>
<dt>Check code</dt><dd>The first 16 characters, written in four groups (like <code>5PFK-T6ER-AKGQ-9QC3</code>), so people can compare fingerprints at a glance. Good for reading out; record the full fingerprint.</dd>
<dt>Hash (SHA-256)</dt><dd>A fixed recipe that turns any text into a 64-character code. SHA-256 is the recipe behind website security certificates and software updates. It is a published standard, not something this project made up.</dd>
<dt>Leaf</dt><dd>One line of text for one permission, such as IV morphine, include.</dd>
<dt>Merkle tree</dt><dd>The way the leaves are combined: hash each leaf, then join and hash in pairs up to a single value at the top. Named after Ralph Merkle, who invented it in 1979. We use the exact version published as RFC 6962, the standard behind the public logs of website security certificates.</dd>
<dt>Root</dt><dd>The single value at the top of the tree. It is the fingerprint.</dd>
<dt>Collision</dt><dd>Two different scopes giving the same fingerprint. With SHA-256 this has never been seen. Making a billion billion scopes every second, you would expect to wait hundreds of times the age of the universe before finding one.</dd>
<dt>dm+d code</dt><dd>The NHS Dictionary of Medicines and Devices number for a medicine, the same everywhere in the NHS. Using it means the fingerprint does not depend on how a medicine is spelt.</dd>
<dt>Scope link</dt><dd>A web link that carries the whole scope inside it, after the <code>#</code>. Browsers never send that part to any server, so nothing is stored online.</dd>
<dt>Tamper-evident</dt><dd>Changes can be seen, but not prevented. Anyone can make a scope link; an edited one simply will not match the fingerprint the Trust recorded.</dd>
</dl>

<h2>Questions governance teams ask</h2>
<h3>Could someone edit their scope and keep the same fingerprint?</h3>
<p>No. Finding a different scope with the same 64-character fingerprint is beyond any computer that exists. That is why the full fingerprint is what gets recorded.</p>
<h3>Why record all 64 characters, not just the check code?</h3>
<p>The check code is short enough that someone with a lot of computing power could, in principle, prepare two different scopes that share one. Nobody can do that with the full fingerprint.</p>
<h3>What does a matching fingerprint prove?</h3>
<p>That the scope link permits exactly what was recorded, nothing more and nothing less. It does not prove who approved it, or when. Sign-off, review dates and the register of fingerprints stay with the Trust's own governance.</p>
<h3>What if a medicine's code changes?</h3>
<p>dm+d sometimes re-codes a medicine. The builder keeps the previous codes, so older links still open correctly. A scope made again after a re-coding gets a new fingerprint, so record it at the next review.</p>
<h3>Does the fingerprint change when the builder is updated?</h3>
<p>No. Data versions and dates travel with the link for context but are not part of the fingerprint. It only changes if the permissions change.</p>

<details class="card working tech">
<summary>For technical reviewers</summary>
<ul class="small">
<li><b>Algorithm:</b> the Merkle Tree Hash of <a href="https://www.rfc-editor.org/rfc/rfc6962#section-2.1">RFC 6962 section 2.1</a> (SHA-256, leaf prefix 0x00, node prefix 0x01). Leaf 0 is <code>scope-builder scope v1</code>; the other leaves are the granting item lines, <code>&lt;medicine&gt;|&lt;route&gt;=&lt;code&gt;[:&lt;restriction&gt;]</code>, sorted by their UTF-8 bytes. Restrictions are NFC-normalised with runs of whitespace collapsed.</li>
<li><b>Reference specification:</b> <code>tools/verify_scope.py</code> in the repository, using the Python standard library only. It decodes any scope link and recomputes its fingerprint without this website: <code>python3 tools/verify_scope.py --leaves '&lt;link&gt;'</code>.</li>
<li><b>Testing:</b> the pages test their SHA-256 and Merkle code on every load against published answers (NIST and RFC 6962) and the browser's own SHA-256, and withhold fingerprints if any check fails. Every change to the project is checked against the Python reference, Node's SHA-256 and the RFC 6962 test vectors. This playground runs the same code as the builder.</li>
<li><b>Identifiers:</b> medicines use dm+d VTM codes, with previous codes followed for older links. Route identifiers and the few local medicine identifiers are frozen; the build refuses to rename or remove them.</li>
<li><b>No third-party code:</b> SHA-256 is implemented in the page, with no external libraries.</li>
</ul>
</details>
"""


def legal_body(t):
    routes = t['routes.csv']
    classes = {}
    for r in routes:
        classes.setdefault(r['legal_class'], []).append(r['name'])
    toc = ''.join(f'<a href="#{esc(p["profession_id"])}">{esc(p["name"].replace(" independent prescriber", " IP"))}</a>' for p in t['professions.csv'])
    cards = []
    for p in t['professions.csv']:
        named = [c for c in t['cd_named.csv'] if c['profession_id'] == p['profession_id']]
        rows = {}
        for c in named:
            rows.setdefault((c['statute_name'], c['regulation']), []).append(c['legal_class'])
        table = ''
        if rows:
            table = '<div class="tbl"><table><thead><tr><th>Controlled drug (as in the regulation)</th><th>Permitted route</th><th>Regulation</th></tr></thead><tbody>' + ''.join(
                f'<tr><td>{esc(n)}</td><td>{esc(" or ".join(dict.fromkeys(v)))}</td><td>{esc(r)}</td></tr>' for (n, r), v in rows.items()) + '</tbody></table></div>'
        sch5 = ''
        if p['cd_rule'] == 'named':
            sch5 = f'<dt>Schedule 5</dt><dd>{"Must be on the named list (strict reading, still to be confirmed)" if p["schedule5"] == "named" else "Allowed without being on the named list"}</dd>'
        cards.append(f"""<section class="card" id="{esc(p['profession_id'])}"><h3>{esc(p['name'])}</h3><dl>
<dt>Medicines</dt><dd>{esc(p['scope_note'])}</dd>
<dt>Controlled drugs</dt><dd>{esc(p['cd_note'])} <span class="muted">({esc(p['cd_regulation'])})</span></dd>{sch5}
<dt>Unlicensed</dt><dd>{'Permitted' if p['unlicensed'].upper() == 'Y' else 'Not permitted'}</dd>
<dt>Source</dt><dd class="small">{esc(p['source'])}</dd></dl>{table}</section>""")
    route_rows = ''.join(f'<tr><td>{esc(k)}</td><td>{esc(", ".join(v))}</td></tr>' for k, v in classes.items())
    return f"""
<h1>Legal basis</h1>
<p>Controlled-drug prescribing by non-medical prescribers is set by the <a href="https://www.legislation.gov.uk/uksi/2001/3998/contents">Misuse of Drugs Regulations 2001</a>: <b>reg 6B</b> for nurse and pharmacist independent prescribers, <b>reg 6C</b> for physiotherapists and podiatrists, and <b>reg 6D</b> for therapeutic radiographers and paramedics. The builder enforces these rules route by route. The other points below are shown as information.</p>
<div class="toc">{toc}</div>
{''.join(cards)}

<h2>How routes are read against the regulations</h2>
<p>The regulations name routes such as "by oral administration" or "by injection". Each route in the menu is mapped to one of these. The reading is conservative: sublingual and nasogastric are <b>not</b> treated as oral administration.</p>
<div class="tbl"><table><thead><tr><th>Legal wording</th><th>Menu routes</th></tr></thead><tbody>{route_rows}</tbody></table></div>

<h2>Controlled-drug schedules</h2>
<p>Schedules come from NHS dm+d, product by product and route by route. Some medicines are Schedule 2 or 5 depending on strength (oral morphine, codeine), and the builder shows that. Nitrous oxide with oxygen (Entonox) is Schedule 5 in dm+d.</p>

<h2>Open questions</h2>
<ul>
<li><b>Schedule 5 and the named lists.</b> Whether a Schedule 5 preparation (co-codamol, codeine tablets, Entonox) must appear on a profession's named list in reg 6C or 6D. The builder currently takes the strict reading, set per profession in <code>professions.csv</code>.</li>
<li><b>Supplementary prescribers.</b> The statutory reference still needs adding.</li>
<li><b>Pending amendments.</b> legislation.gov.uk lists amendments from SI 2025/1249 that are not yet applied to the text.</li>
</ul>
"""


MANIFEST = []


def landing(css):
    def card(m):
        return f"""<a class="card trust" href="{esc(m['path'])}" data-q="{esc(' '.join([m['name'], m['short'], m['region'], m['formulary'], m['formulary_full']]).lower())}">
<h3>{esc(m['name'])}</h3><div class="meta">{esc(' · '.join(x for x in [m['short'], m['region']] if x))}</div>
<div class="meta">{len(m['profiles'])} profiles · {m['menu_rows']} menu rows{f", {m['unreviewed_rows']} unreviewed" if m['unreviewed_rows'] else ''}</div></a>"""
    groups = {}
    for m in sorted(MANIFEST, key=lambda m: m['name']):
        groups.setdefault(m['formulary_full'] or m['formulary'] or 'No formulary imported yet', []).append(m)
    cards = ''.join(f'<section class="tgroup"><h2>{esc(g)}</h2><div class="trusts">{"".join(card(m) for m in ms)}</div></section>'
                    for g, ms in sorted(groups.items(), key=lambda x: (x[0].startswith('No formulary'), x[0])))
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Prescribing Scope Builder</title>{head_links('icons/')}<style>{css}</style></head>
<body><header class="appbar"><div class="in"><a class="brand" href="index.html">{LOGO}Prescribing Scope Builder</a><div class="rail">{SETTINGS}</div></div></header>
<main class="wrap prose wide">
<h1>Choose your Trust</h1>
<p class="muted">Build a non-medical prescribing scope of practice from the law, your Trust's formulary and agreed profiles. Each Trust keeps its own menu and profiles; the legal rules and medicine codes are shared.</p>
<input type="search" id="tq" placeholder="Search by Trust, region or formulary" aria-label="Search Trusts" style="max-width:520px">
<div id="tlist">{cards}</div>
<p class="small muted" id="tnone" hidden>No Trust matches. Want to add yours? See CONTRIBUTING.md in the repository.</p>
</main>
{footer([(REPO, 'Source on GitHub')])}
<script>
const q = document.getElementById('tq'), cards = [...document.querySelectorAll('.trust')];
q.oninput = () => {{ const v = q.value.trim().toLowerCase(); let n = 0;
  cards.forEach(c => {{ const ok = !v || c.dataset.q.includes(v); c.hidden = !ok; n += ok; }});
  document.querySelectorAll('.tgroup').forEach(g => {{ g.hidden = !g.querySelector('.trust:not([hidden])'); }});
  document.getElementById('tnone').hidden = n > 0; }};
</script></body></html>
"""


def one_liner_errors(rows, meds):
    """A published summary must link to its EU or US source, or say that it has none."""
    errs, seen = [], set()
    for i, r in enumerate(rows, 2):
        sourced = r['source_url'].startswith('https://') and r['source_region'] in ('EU', 'US') and r['source_credit']
        unsourced = r['status'] == 'ai-unsourced' and not r['source_url'] and 'No source' in r['source_credit']
        for ok, why in ((r['medicine_id'] in meds, 'unknown medicine'), (r['medicine_id'] not in seen, 'duplicate medicine'),
                        (r['one_liner'].strip(), 'empty text'), (sourced or unsourced, 'needs a source link, region and credit, or the no-source label')):
            if not ok:
                errs.append(f"one_liners.csv line {i} ({r['medicine_id']}): {why}")
        seen.add(r['medicine_id'])
    return errs


def build(trust):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', trust):
        print(f'[{trust}] trust folder names must be lower-case letters, digits and hyphens', file=sys.stderr)
        return False
    raw, tables = {}, {}
    for rel in SHARED:
        raw[Path(rel).name], tables[Path(rel).name] = read(DATA / rel)
    for name in TRUST:
        raw[name], tables[name] = read(DATA / 'trusts' / trust / name)
    # the formulary is shared by every Trust that uses it: data/formularies/<id>/
    fid = {r['key']: r['value'] for r in tables['trust.csv']}.get('formulary', '')
    info = {}
    raw['formulary.csv'], tables['formulary.csv'] = FORMULARY_HEADER, []
    if fid:
        fdir = DATA / 'formularies' / fid
        if not (fdir / 'formulary.csv').exists() or not (fdir / 'about.csv').exists():
            print(f'[{trust}] trust.csv names formulary {fid!r}, but data/formularies/{fid}/ has no formulary.csv and about.csv', file=sys.stderr)
            return False
        form = read(fdir / 'formulary.csv')[1]
        # names.csv, kept by hand: medicines the formulary lists under a different name
        names = read(fdir / 'names.csv')[1] if (fdir / 'names.csv').exists() else []
        known = {r['medicine_id'] for r in form}
        if bad := [r['medicine_id'] for r in names if r['medicine_id'] not in known or not r['listed_as'].strip()]:
            print(f'[{trust}] {fid}/names.csv: no such medicine in formulary.csv, or no name given: {", ".join(bad)}', file=sys.stderr)
            return False
        names = {r['medicine_id']: r['listed_as'].strip() for r in names}
        for r in form:
            r['listed_as'] = names.get(r['medicine_id'], '') if r.get('status') == 'Y' else ''
        buf = io.StringIO(); w = csv.DictWriter(buf, FORMULARY_HEADER.strip().split(','), extrasaction='ignore', lineterminator='\n'); w.writeheader(); w.writerows(form)
        raw['formulary.csv'], tables['formulary.csv'] = buf.getvalue(), form
        info = {r['key']: r['value'] for r in read(fdir / 'about.csv')[1]}
    trust_rows = [r for r in tables['trust.csv'] if not r['key'].startswith('formulary_')]
    trust_rows += [{'key': k, 'value': info.get(f, '')} for f, k in FORMULARY_KEYS.items()]
    out_csv = io.StringIO(); w = csv.DictWriter(out_csv, fieldnames=['key', 'value'], lineterminator='\n'); w.writeheader(); w.writerows(trust_rows)
    raw['trust.csv'], tables['trust.csv'] = out_csv.getvalue(), trust_rows
    raw['__profiles'], tables['__profiles'] = {}, {}
    for p in sorted((DATA / 'trusts' / trust / 'profiles').glob('*.csv')):
        raw['__profiles'][p.stem], tables['__profiles'][p.stem] = read(p)
    errs, warns = check(tables, trust)
    warns += [f'[{trust}] {w}' for w in staleness(tables)]
    gh = os.environ.get('GITHUB_ACTIONS')  # in Actions, show each as an annotation on the run
    tag = lambda w: ('::notice::' if '] note:' in w else '::warning::') if gh else ''
    print('\n'.join(tag(w) + w for w in sorted(set(warns))), file=sys.stderr) if warns else None
    if errs:
        print('\n'.join(errs), file=sys.stderr)
        return False
    # AI-written summaries. Published pages take only data/one_liners.csv (see tools/publish_one_liners.py);
    # SCOPE_ONELINERS swaps in a full export for a local build. Display only: not part of the scope, link or fingerprint.
    ol = os.environ.get('SCOPE_ONELINERS')
    if ol and not DIST.is_relative_to(ROOT / 'local'):  # a stray export in the shell must not publish them
        print('SCOPE_ONELINERS ignored: it only applies to a local build (SCOPE_DIST under local/)', file=sys.stderr); ol = ''
    tables['one_liners'] = []
    if not ol and (DATA / 'one_liners.csv').exists():
        ol = DATA / 'one_liners.csv'
        tables['one_liners'] = read(ol)[1]
        bad = one_liner_errors(tables['one_liners'], {m['medicine_id'] for m in tables['medicines.csv']})
        if bad:
            print('\n'.join(bad), file=sys.stderr)
            return False
    if ol and Path(ol).exists():
        meds = {m['medicine_id'] for m in tables['medicines.csv']}
        by_vtm = {m['dmd_vtm']: m['medicine_id'] for m in tables['medicines.csv'] if m.get('dmd_vtm')}
        raw['__oneliners'] = {}
        for r in read(Path(ol))[1]:  # match on our id, else on the dm+d VTM (the drafts may use another id)
            mid = r['medicine_id'] if r['medicine_id'] in meds else by_vtm.get(r.get('dmd_vtm', ''))
            if mid and r.get('one_liner', '').strip() and (mid == r['medicine_id'] or mid not in raw['__oneliners']):
                url = (r.get('source_url') or '').strip()
                raw['__oneliners'][mid] = {'text': r['one_liner'], 'status': r.get('status', ''), 'sources': r.get('sources', ''),
                                           # a line rewritten from the manufacturer's EU or US product information links to it
                                           'url': url if url.startswith('https://') else '', 'region': (r.get('source_region') or '').strip(),
                                           'credit': (r.get('source_credit') or '').strip()}
    raw['__trust'] = trust
    raw['__commit'] = git_commit()
    built = raw['__built'] = datetime.date.today().isoformat()
    css = page_css()
    short = {r['key']: r['value'] for r in tables['trust.csv']}.get('trust_short', '')
    payload = json.dumps(raw, ensure_ascii=False).replace('<', '\\u003c')
    out = DIST / trust
    out.mkdir(parents=True, exist_ok=True)
    (out / 'index.html').write_text(with_csp((ROOT / 'src' / 'template.html').read_text(encoding='utf-8')
                                    .replace('<!--__HEAD__-->', head_links('../icons/', 'manifest.webmanifest')).replace('<!--__LOGO__-->', LOGO)
                                    .replace('<!--__NAV__-->', nav()).replace('<!--__MODES__-->', modes()).replace('<!--__SETTINGS__-->', SETTINGS)
                                    .replace('<!--__MENU_ICON__-->', rail_icon('menu')).replace('<!--__FOOTER__-->', footer())
                                    .replace('/*__CSS__*/', css).replace('/*__DATA__*/', payload)), encoding='utf-8')
    # installable: "Add to Home Screen" opens this Trust's builder full screen, with its own icon
    icon = lambda name, n, purpose: {'src': f'../icons/{name}-{n}.png', 'sizes': f'{n}x{n}', 'type': 'image/png', 'purpose': purpose}
    (out / 'manifest.webmanifest').write_text(json.dumps({
        'name': f'Prescribing scope ({short or trust})', 'short_name': f'{short} scope'.strip() if len(f'{short} scope') <= 12 else 'Scope',
        'description': 'Build, carry and check a non-medical prescribing scope of practice.',
        'id': './', 'start_url': './', 'scope': './', 'display': 'standalone',
        'background_color': THEME, 'theme_color': THEME,
        'icons': [icon('icon', 192, 'any'), icon('icon', 512, 'any'), icon('maskable', 192, 'maskable'), icon('maskable', 512, 'maskable')]}, indent=1), encoding='utf-8')
    (out / 'about.html').write_text(with_csp(page('About', about_body(tables, built), css, 'about.html', short)), encoding='utf-8')
    (out / 'sources.html').write_text(with_csp(page('Sources and licences', sources_body(tables, built), css, 'sources.html', short)), encoding='utf-8')
    (out / 'accessibility.html').write_text(with_csp(page('Accessibility', accessibility_body(), css, 'accessibility.html', short)), encoding='utf-8')
    (out / 'legal.html').write_text(with_csp(page('Legal basis', legal_body(tables), css, 'legal.html', short)), encoding='utf-8')
    template = (ROOT / 'src' / 'template.html').read_text(encoding='utf-8')
    crypto = template[template.index('// crypto:begin'):template.index('// crypto:end') + len('// crypto:end')]
    script = ('const SAMPLE = ' + json.dumps(fingerprint_sample(tables), ensure_ascii=False).replace('<', '\\u003c') + ';\n'
              + crypto + '\n' + (ROOT / 'src' / 'fingerprint.js').read_text(encoding='utf-8'))
    (out / 'fingerprint.html').write_text(with_csp(page('Scope fingerprints', fingerprint_body(), css, 'fingerprint.html', short, script)), encoding='utf-8')
    T = {r['key']: r['value'] for r in tables['trust.csv']}
    MANIFEST.append({'id': trust, 'name': T.get('trust_name', trust), 'short': short, 'region': T.get('region', ''),
                     'formulary': T.get('formulary_name', ''), 'formulary_id': T.get('formulary', ''), 'formulary_full': T.get('formulary_source', ''), 'formulary_imported': T.get('formulary_imported', ''),
                     'menu_rows': len(tables['menu.csv']), 'unreviewed_rows': sum(1 for r in tables['menu.csv'] if not r['reviewed']),
                     'profiles': [r['name'] for r in tables['profiles.csv']], 'built': built, 'path': f'{trust}/'})
    print(f'{trust}: {len(tables["menu.csv"])} menu rows, {len(tables["medicines.csv"])} medicines, {len(raw["__profiles"])} profiles -> {out}/')
    return True


if __name__ == '__main__':
    trusts = sys.argv[1:] or sorted(p.name for p in (DATA / 'trusts').iterdir() if p.is_dir())
    ok = all([build(t) for t in trusts])
    # site root for GitHub Pages: a searchable Trust picker plus a machine-readable manifest
    css = page_css()
    (DIST / 'index.html').write_text(with_csp(landing(css)), encoding='utf-8')
    icons = DIST / 'icons'
    icons.mkdir(parents=True, exist_ok=True)
    for f in (ROOT / 'src' / 'icons').iterdir():
        shutil.copyfile(f, icons / f.name)
    shutil.copyfile(ROOT / 'src' / 'sw.js', DIST / 'sw.js')
    (DIST / 'trusts.json').write_text(json.dumps(sorted(MANIFEST, key=lambda m: m['id']), indent=2), encoding='utf-8')
    sys.exit(0 if ok else 1)
