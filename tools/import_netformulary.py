#!/usr/bin/env python3
"""Import a netFormulary "A-Z" report that someone has saved from their browser.

This script never fetches anything. A person opens the report pages
(Reports -> A-Z of formulary items / A-Z of Non Formulary items, one page per
chapter), saves each one as HTML, and points this script at the folder:

    python3 tools/import_netformulary.py ~/Downloads/swl swl
    python3 tools/import_netformulary.py --cache swl     (re-match the items saved by the last import)

The second argument is the formulary's folder, data/formularies/<id>/. Create it first with an
about.csv (copy data/formularies/swl/about.csv and edit it). Every Trust whose trust.csv says
formulary,<id> then uses it. Links to each medicine's formulary section use the url in about.csv.

It writes into data/formularies/<id>/:
  formulary.csv        one row per menu medicine: Y / R / N / blank, a link, and the matched items as a note

Status: a row on a formulary report is Y, or R if it shows the "Restricted" icon.
A row on a non-formulary report is N. A medicine with no match keeps a blank status.
Edit ALIASES below when a medicine is listed under another name, and ROUTES when one route
is listed under its own entry (an ear drop, an infusion). A term starting with '=' must match the
whole item name; any other term matches the start of the name or brand.
"""
import csv, html, re, sys, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# medicine_id -> extra search terms (lower case, matched at the start of an item name)
ALIASES = {
    'alginate_preparation': ['alginate', 'gaviscon', 'peptac'],
    'laxatives': ['lactulose', 'macrogol', 'senna', 'bisacodyl', 'docusate', 'glycerol', 'ispaghula', 'phosphate enema', 'micralax'],
    'crystalloid_fluids': ['compound sodium lactate', 'hartmann', 'plasma-lyte', 'sodium chloride 0.9% infusion'],
    'insulin_soluble': ['insulin soluble', 'soluble insulin', 'insulin human', 'actrapid', 'humulin s'],
    'pabrinex': ['pabrinex', 'vitamins b and c'],
    'phosphate_replacement': ['phosphate', 'sandoz phosphate', 'phosphate-sandoz', 'phosphate polyfusor'],
    'ear_drops_antimicrobial_steroid': ['otomize', 'sofradex', 'betnesol-n', 'locorten', 'ciprofloxacin/dexamethasone', 'cilodex'],
    'entonox': ['nitrous oxide', 'entonox'],
    'glucose': ['glucose', 'dextrose', 'glucogel'],
    'co_codamol': ['co-codamol', 'paracetamol and codeine'],
    'morphine_sulfate': ['morphine'],
    'codeine_phosphate': ['codeine'],
    'glyceryl_trinitrate': ['glyceryl trinitrate', 'gtn'],
    'tetanus_diphtheria_polio_vaccine': ['revaxis', 'diphtheria, tetanus', 'tetanus, diphtheria'],
    'human_tetanus_immunoglobulin': ['tetanus immunoglobulin'],
    'hepatitis_b_vaccine': ['hepatitis b vaccine', 'engerix', 'hbvaxpro'],
    'hiv_post_exposure_prophylaxis': ['emtricitabine/tenofovir', 'truvada', 'raltegravir'],
    'lipid_emulsion': ['lipid emulsion', 'intralipid'],
    'prothrombin_complex_concentrate': ['prothrombin complex', 'octaplex', 'beriplex'],
    'magnesium_sulfate': ['magnesium sulfate', 'magnesium sulphate'],
    'phytomenadione': ['phytomenadione', 'vitamin k'],
    'activated_charcoal': ['activated charcoal', 'charcoal'],
    'oxygen': ['oxygen'],
    'piperacillin_tazobactam': ['piperacillin', 'tazocin'],
    'sodium_chloride_hypertonic': ['sodium chloride 2.7%', 'sodium chloride 3%', 'sodium chloride 30%'],
    'oral_rehydration_salts': ['oral rehydration', 'dioralyte'],
    'digoxin_antibody': ['digoxin specific antibody', 'digifab'],
    'nicotine': ['nicotine'],
    'anti_d_immunoglobulin': ['anti-d'],
    'benzatropine': ['benzatropine', 'benztropine'],
    'c1_esterase_inhibitor_human': ['c1 esterase'],
    'normal_immunoglobulin_human': ['human normal immunoglobulin', 'normal immunoglobulin'],
    'european_viper_snake_venom_antiserum': ['european viper', 'viperatab'],
    'tenofovir_disoproxil': ['tenofovir disoproxil', 'tenofovir disproxil'],
    'doxylamine_pyridoxine': ['doxylamine'],
    'ergometrine_oxytocin': ['ergometrine maleate and oxytocin', 'syntometrine'],
    'levodopa': ['co-beneldopa', '=co-careldopa'],  # not the intestinal gel
    'levodopa_carbidopa_entacapone': ['co-careldopa and entacapone'],
    'lidocaine_adrenaline': ['lidocaine with adrenaline'],
    'lidocaine_chlorhexidine': ['lidocaine 2% with chlorhexidine', 'instillagel'],
    'lidocaine_phenylephrine': ['lidocaine 5% with phenylephrine'],
    'phenazone_lidocaine': ['phenazone'],
    'ciprofloxacin_dexamethasone': ['dexamethasone 1mg/ml with ciprofloxacin', 'cilodex'],
    'ethanol': ['=ethanol (alcohol) injection'],  # the antidote, not the eye or ablation products
    'tropicamide': ['=tropicamide'],  # plain drops, not the combinations
    'liquid_paraffin': ['liquid and white soft paraffin'],
    'tetanus_vaccine': ['diphtheria, tetanus and poliomyelitis'],  # no single tetanus vaccine is listed
}
# (medicine_id, route) -> terms, for a route listed under its own entry. An empty list means that
# route has no product named in the reports, though the medicine has others.
ROUTES = {
    ('acetylcysteine', 'IV'): ['n-acetylcysteine'],
    ('alprostadil', 'IV'): ['alprostadil infusion'],
    ('neomycin', 'topical'): ['betamethasone 0.1% with neomycin', 'dexamethasone 0.1% with neomycin'],
    ('neomycin', 'nasal_topical'): ['chlorhexidine 0.1% and neomycin'],
    ('chlorhexidine', 'nasal_topical'): ['chlorhexidine 0.1% and neomycin'],
    ('dexamethasone', 'topical'): ['dexamethasone 0.05% with framycetin', 'dexamethasone 0.1% with neomycin', 'dexamethasone 1mg/ml with ciprofloxacin'],
    ('sodium_citrate', 'PR'): ['micralax'],
    ('white_soft_paraffin', 'eye'): ['paraffin based'],
    ('crystalloid_fluids', 'eye'): ['minims saline'],
    ('glucagon', 'intranasal'): [],
    ('ketamine', 'intranasal'): [],
}
SKIP = set()  # classes that cannot match a single formulary entry

def parse(path):
    s = path.read_text(encoding='utf-8', errors='replace')
    nonform = bool(re.search(r'A-Z of Non Formulary items', s, re.I))
    if not nonform and not re.search(r'A-Z of formulary items', s, re.I):
        return None
    m = re.search(r'Chapter\s+(\d+)\s*:\s*([^<:]+)', s)
    chapter = f'{int(m.group(1))} {m.group(2).strip()}' if m else ''
    items = []
    for tr in re.findall(r'<tr class="TblMain(?:Alternative)?">([\s\S]*?)</tr>', s):
        tds = re.findall(r'<td[^>]*>([\s\S]*?)</td>', tr)
        if len(tds) < 3:
            continue
        text = lambda t: re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', html.unescape(re.sub(r'<[^>]+>', ' ', t)))).strip()
        status = 'N' if nonform else ('R' if 'alt="Restricted"' in tds[1] else 'Y')
        name = text(re.search(r'<span class="boldDrug">([\s\S]*?)</span>', tds[1]).group(1)) if 'boldDrug' in tds[1] else text(tds[1])
        link = re.search(r'href="([^"]+)"', tds[0])
        url = html.unescape(link.group(1)).lstrip('./') if link else ''
        items.append({'chapter': chapter, 'bnf_section': text(tds[0]), 'name': name, 'brand': text(tds[2]).replace('®', ''), 'status': status, 'url': url})
    return items


def norm(s):
    return re.sub(r'\s+', ' ', s.lower().replace('sulphate', 'sulfate').replace('®', '')).strip()


def lookup(mid, name, items, about, fid, route=''):
    """One formulary.csv row for a medicine (or one route of it), matched against the report items."""
    base = about.get('url', '').rstrip('/') + '/' if about.get('url') else ''
    label = about.get('short') or fid.upper()
    base_name = norm(re.sub(r'\(.*?\)', '', name))
    parts = [x.strip() for x in base_name.split(' + ')]
    # a combination 'A + B' is listed as 'A with B', 'A and B' or 'A/ B', never under one part alone
    default = [base_name] if len(parts) == 1 else [j.join(parts) for j in (' with ', ' and ', '/ ', '/')]
    terms = ROUTES[(mid, route)] if route else (ALIASES.get(mid) or default)
    row = {'medicine_id': mid, 'route': route, 'status': '', 'note': '', 'url': ''}
    if mid in SKIP and not route:
        return row
    def hit(i, t):
        if t.startswith('='):
            return norm(i['name']) == t[1:]
        return bool(re.match(re.escape(t) + r'\b', norm(i['name'])) or re.match(re.escape(t) + r'\b', norm(i['brand'])))
    hits = [i for i in items if any(hit(i, t) for t in terms)]
    if not hits:
        row['note'] = f'No {route} product named in the saved {label} formulary items' if route else f'Not found in the saved {label} formulary items'
        return row
    ss = {h['status'] for h in hits}
    status = 'Y' if 'Y' in ss else 'R' if 'R' in ss else 'N'
    names = sorted({h['name'] + (' [restricted]' if h['status'] == 'R' else ' [non-formulary]' if h['status'] == 'N' else '') for h in hits})
    row.update(status=status, url=next((base + h['url'] for h in hits if h['status'] == status and h['url']), ''),
               note=f'{label}: ' + '; '.join(names[:4]) + (f' (+{len(names) - 4} more)' if len(names) > 4 else ''))
    return row


def main(folder, fid):
    out_dir, local = ROOT / 'data' / 'formularies' / fid, ROOT / '.cache' / 'formulary' / fid
    if not (out_dir / 'about.csv').exists():
        sys.exit(f'No data/formularies/{fid}/about.csv: create it first (copy data/formularies/swl/about.csv and edit it).')
    if folder == '--cache':
        if not (local / 'formulary_items.csv').exists():
            sys.exit(f'No {local.relative_to(ROOT)}/formulary_items.csv: import the saved report pages first.')
        return write_rows(out_dir, fid, list(csv.DictReader(open(local / 'formulary_items.csv', encoding='utf-8'))), 'saved items', stamp=False)
    folder = Path(folder).expanduser()
    items, used = [], 0
    for p in sorted(folder.glob('*.htm*')):
        got = parse(p)
        if got is None:
            print(f'skip (not a netFormulary A-Z report): {p.name}')
            continue
        used += 1
        items += got
    if not items:
        sys.exit('No report rows found.')
    items = [dict(t) for t in {tuple(sorted(i.items())) for i in items}]
    items.sort(key=lambda i: (i['chapter'], i['bnf_section'], i['name'], i['status'], i['brand'], i['url']))  # a total order: runs agree
    # every item in the saved pages, for checking matches: kept out of git, since it copies the whole formulary
    local.mkdir(parents=True, exist_ok=True)
    print(f'all items -> {local.relative_to(ROOT)}/formulary_items.csv (local only, not committed)')
    with open(local / 'formulary_items.csv', 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=['chapter', 'bnf_section', 'name', 'brand', 'status', 'url'], lineterminator='\n')
        w.writeheader(); w.writerows(items)
    write_rows(out_dir, fid, items, f'{used} report page(s)')


def write_rows(out_dir, fid, items, source, stamp=True):
    chapters = sorted({i['chapter'] for i in items}, key=lambda c: int(c.split()[0]))
    about = {r['key']: r['value'] for r in csv.DictReader(open(out_dir / 'about.csv', encoding='utf-8-sig'))}
    meds = {r['medicine_id']: r for r in csv.DictReader(open(ROOT / 'data' / 'medicines.csv', encoding='utf-8-sig'))}
    rows, counts = [], {'Y': 0, 'R': 0, 'N': 0, '': 0}
    for mid in sorted(meds):  # every shared medicine, so the formulary serves every Trust that uses it
        row = lookup(mid, meds[mid]['name'], items, about, fid)
        counts[row['status']] += 1
        rows.append(row)
    for (mid, route), terms in sorted(ROUTES.items()):
        if mid not in meds:
            print(f'ROUTES: {mid} is not in data/medicines.csv; skipped')
            continue
        rows.append(lookup(mid, meds[mid]['name'], items, about, fid, route))
    print(f'{len([r for r in rows if r["route"]])} route-specific row(s)')
    with open(out_dir / 'formulary.csv', 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=['medicine_id', 'route', 'status', 'note', 'url'], lineterminator='\n')
        w.writeheader(); w.writerows(rows)

    print(f'{source}, {len(items)} items, chapters: {", ".join(c.split()[0] for c in chapters)}')
    print(f'medicines: {counts["Y"]} formulary, {counts["R"]} restricted, {counts["N"]} non-formulary, {counts[""]} not found')
    if not stamp:  # re-matching the same saved items: the formulary is as current as before
        return print(f'-> {out_dir.relative_to(ROOT)}/formulary.csv (import date unchanged)')
    # record the import date so pages can show how current the formulary is
    about_rows = list(csv.reader(open(out_dir / 'about.csv', encoding='utf-8-sig')))
    today = datetime.date.today().isoformat()
    if any(r[:1] == ['imported'] for r in about_rows):
        about_rows = [['imported', today] if r[:1] == ['imported'] else r for r in about_rows]
    else:
        about_rows.append(['imported', today])
    with open(out_dir / 'about.csv', 'w', newline='', encoding='utf-8') as f:
        csv.writer(f, lineterminator='\n').writerows(about_rows)

    print(f'imported {datetime.date.today().isoformat()} -> {out_dir.relative_to(ROOT)}/formulary.csv')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
