#!/usr/bin/env python3
"""Import a netFormulary "A-Z" report that someone has saved from their browser.

This script never fetches anything. A person opens the report pages
(Reports -> A-Z of formulary items / A-Z of Non Formulary items, one page per
chapter), saves each one as HTML, and points this script at the folder:

    python3 tools/import_netformulary.py ~/Downloads/swl swl
    python3 tools/import_netformulary.py --cache swl     (re-match the items saved by the last import)

The second argument is the formulary's folder, data/formularies/<id>/. Create it first with an
about.csv (copy data/formularies/swl/about.csv and edit it). Every Trust whose trust.csv says
formulary,<id> then uses it.

It writes one row per medicine to data/formularies/<id>/formulary.csv: Y if the medicine is listed on the
formulary, blank if it was not found. That yes or no is all that is published. The saved entries hold
no dm+d codes, so medicines are matched by name and brand; which entries each one matched, whether they are
restricted or non-formulary, and the links to them go to .cache/formulary/<id>/ (matches.csv and
formulary_items.csv), for checking on this computer only. Git ignores that folder.

A medicine found only in the restricted entries is Y. One found only in the non-formulary report is blank.
Edit ALIASES below when a medicine is listed under another name, and add that name to
data/formularies/<id>/names.csv (medicine_id,listed_as), which the page shows: "On formulary as nitrous oxide". A term starting with '=' must match the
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
    'hiv_post_exposure_prophylaxis': ['emtricitabine/tenofovir', 'tenofovir and emtricitabine', 'truvada', 'raltegravir'],
    'lipid_emulsion': ['lipid emulsion', 'intralipid'],
    'prothrombin_complex_concentrate': ['prothrombin complex', 'octaplex', 'beriplex'],
    'magnesium_sulfate': ['magnesium sulfate', 'magnesium sulphate'],
    'phytomenadione': ['phytomenadione', 'vitamin k'],
    'activated_charcoal': ['activated charcoal', 'charcoal'],
    'oxygen': ['oxygen'],
    'piperacillin_tazobactam': ['piperacillin', 'tazocin'],
    'sodium_chloride_hypertonic': ['sodium chloride 2.7%', 'sodium chloride 30%'],  # not the 3-7% nebuliser solutions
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


def lookup(mid, name, items, about, fid):
    """How one medicine matched the report items, in full. Only published(row) goes into formulary.csv."""
    base = about.get('url', '').rstrip('/') + '/' if about.get('url') else ''
    label = about.get('short') or fid.upper()
    base_name = norm(re.sub(r'\(.*?\)', '', name))
    parts = [x.strip() for x in base_name.split(' + ')]
    # a combination 'A + B' is listed as 'A with B', 'A and B' or 'A/ B', never under one part alone
    default = [base_name] if len(parts) == 1 else [j.join(parts) for j in (' with ', ' and ', '/ ', '/')]
    terms = ALIASES.get(mid) or default
    row = {'medicine_id': mid, 'status': '', 'note': '', 'url': ''}
    if mid in SKIP:
        return row
    def hit(i, t):
        if t.startswith('='):
            return norm(i['name']) == t[1:]
        return bool(re.match(re.escape(t) + r'(?!\w)', norm(i['name'])) or re.match(re.escape(t) + r'(?!\w)', norm(i['brand'])))
    hits = [i for i in items if any(hit(i, t) for t in terms)]
    if not hits:
        row['note'] = f'Not found in the saved {label} formulary items'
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


def published(row):
    """The yes or no we publish: listed (restricted or not), or not found."""
    return {'medicine_id': row['medicine_id'], 'status': 'Y' if row['status'] in ('Y', 'R') else ''}


def write_rows(out_dir, fid, items, source, stamp=True):
    chapters = sorted({i['chapter'] for i in items}, key=lambda c: int(c.split()[0]))
    about = {r['key']: r['value'] for r in csv.DictReader(open(out_dir / 'about.csv', encoding='utf-8-sig'))}
    meds = {r['medicine_id']: r for r in csv.DictReader(open(ROOT / 'data' / 'medicines.csv', encoding='utf-8-sig'))}
    rows, counts = [], {'Y': 0, 'R': 0, 'N': 0, '': 0}
    for mid in sorted(meds):  # every shared medicine, so the formulary serves every Trust that uses it
        row = lookup(mid, meds[mid]['name'], items, about, fid)
        counts[row['status']] += 1
        rows.append(row)
    with open(out_dir / 'formulary.csv', 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=['medicine_id', 'status'], lineterminator='\n')
        w.writeheader(); w.writerows(map(published, rows))
    matches = ROOT / '.cache' / 'formulary' / fid / 'matches.csv'
    with open(matches, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=['medicine_id', 'status', 'note', 'url'], lineterminator='\n')
        w.writeheader(); w.writerows(rows)
    print(f'what each medicine matched -> {matches.relative_to(ROOT)} (local only, not committed)')

    print(f'{source}, {len(items)} items, chapters: {", ".join(c.split()[0] for c in chapters)}')
    print(f'published: {counts["Y"] + counts["R"]} listed ({counts["R"]} of them restricted), {counts["N"] + counts[""]} not found ({counts["N"]} of them on the non-formulary report)')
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
