#!/usr/bin/env python3
"""Draft care-area profiles from the EM-ACP vault exports, as a local workshop build.

    python3 tools/draft_profiles.py [trust]        # default trust: krft

Reads (all local, gitignored):
  local/em-acp/topic_areas.csv     topic -> care areas where it is usually managed
  local/em-acp/medicine_uses.csv   medicine x topic x route, with use = given / mentioned / avoid / specialist
  .cache/dmd/                      the dm+d release (tools/fetch_dmd.py)
  .cache/formulary/<id>/formulary_items.csv   the saved formulary A-Z (tools/import_netformulary.py)

Writes local/data/ (a copy of data/ with the drafts merged in), local/dist/ (the built pages)
and local/em-acp/review.csv (one row per profile x medicine x route, for a clinician to check).
Nothing under data/ or dist/ is changed.

Rules:
  - only `given` rows count; class-word rows (via_class) and false matches are left out.
  - a (medicine, route) pair joins an area's profile when it is given on a topic managed in that area.
  - a blank route becomes one route: the route the vault names for that medicine most often,
    else the route on the current menu, else the dm+d route with the most products.
  - core: the hand-kept list in local/core.csv (medicine_id,route), seeded with a bare minimum the first
    time. The vault cannot decide it: pages such as sepsis are mapped to every area, which would make
    IV ceftriaxone "core". The area profiles leave out what core has, since profiles add up.
  - local/profiles/ holds your curated profiles: one matrix file downloaded from the page's Profiles matrix,
    or one <id>.csv (medicine_id,route) per profile. When there are any, they are the whole set of profiles; local/profiles.csv gives their names and order. With none, the vault drafts are
    used and the current profiles are kept as "previous draft" profiles, so the two can be compared.
  - medicines not yet on the menu are added with their dm+d code; their routes and controlled-drug
    schedules come from dm+d, and their formulary status from the saved formulary items.
"""
import collections, csv, datetime, os, re, shutil, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / 'local'
SRC = LOCAL / 'em-acp'
DATA = LOCAL / 'data'
AREAS = ['ed-resus', 'ed-majors-minors', 'utc', 'sdec', 'amu']
CORE_SEED = [('paracetamol', 'PO'), ('ibuprofen', 'PO'), ('adrenaline', 'IM'), ('chlorphenamine', 'PO'), ('oxygen', 'inhaled'),
             ('salbutamol', 'inhaled'), ('glucose', 'PO'), ('glucagon', 'IM'), ('naloxone', 'IM'), ('ondansetron', 'PO')]
TODAY = datetime.date.today()
SOURCE = f'EM-ACP vault draft ({TODAY.day} {TODAY:%b %Y})'
SCHEDULE_ORDER = ['1', '2', '3', '4-1', '4-2', '5']
# Resus only: needs the monitoring of the Association of Anaesthetists' standards (continuous ECG, SpO2,
# NIBP, capnography where sedated), a resus-trained team, or is an arrest/peri-arrest drug. A medicine id
# alone means every route. Wherever the vault places these, the draft puts them in ed-resus and nowhere else.
RESUS_ONLY = {
    # sedation, anaesthesia, airway
    'ketamine', 'propofol', 'etomidate', 'thiopental', 'rocuronium', 'suxamethonium', ('midazolam', 'IV'), ('fentanyl', 'IV'),
    ('lidocaine', 'IV'), ('lidocaine', 'IO'), 'flumazenil',
    # status epilepticus and IV agents that need ECG monitoring
    ('lorazepam', 'IV'), ('lorazepam', 'IO'), ('diazepam', 'IV'), ('phenytoin', 'IV'), ('aminophylline', 'IV'), ('chlorpromazine', 'IV'),
    # antiarrhythmics, vasoactives, IV antihypertensives
    ('adenosine', 'IV'), ('amiodarone', 'IV'), ('verapamil', 'IV'), ('diltiazem', 'IV'), ('esmolol', 'IV'), ('labetalol', 'IV'),
    ('hydralazine', 'IV'), ('nicardipine', 'IV'), ('sodium_nitroprusside', 'IV'), ('glyceryl_trinitrate', 'IV'), ('phentolamine', 'IV'),
    ('isoprenaline', 'IV'), ('atropine', 'IV'), ('adrenaline', 'IV'), ('adrenaline', 'IO'), ('noradrenaline', 'IV'), ('dopamine', 'IV'),
    ('dobutamine', 'IV'), ('phenylephrine', 'IV'), ('epoprostenol', 'IV'), ('alprostadil', 'IV'), ('calcium_chloride', 'IV'),
    ('sodium_bicarbonate', 'IV'), ('glucagon', 'IV'), ('magnesium_sulfate', 'IO'),
    # thrombolysis
    ('alteplase', 'IV'), ('tenecteplase', 'IV'), ('reteplase', 'IV'),
    # antidotes and antisera given with monitoring and a team ready
    ('lipid_emulsion', 'IV'), ('physostigmine', 'IV'), ('dantrolene', 'IV'), ('pralidoxime_chloride', 'IV'), ('dicobalt_edetate', 'IV'),
    ('hydroxocobalamin', 'IV'), ('sodium_thiosulfate', 'IV'), ('ethanol', 'IV'), ('fomepizole', 'IV'), ('mannitol', 'IV'),
    ('sodium_chloride_hypertonic', 'IV'), ('botulism_antitoxin', 'IV'), ('european_viper_snake_venom_antiserum', 'IV'),
    ('c1_esterase_inhibitor_human', 'IV'), ('conestat_alfa', 'IV'),
    # obstetric haemorrhage
    ('oxytocin', 'IV'), ('carboprost', 'IM'), ('dinoprostone', 'IV'),
}


def resus_only(mid, route):
    return mid in RESUS_ONLY or (mid, route) in RESUS_ONLY


# vault system folder -> menu system
SYSTEMS = {
    'Resus': 'Resuscitation', 'Cardiology': 'Cardiovascular', 'Vascular': 'Cardiovascular', 'Respiratory': 'Respiratory',
    'Gastroenterology': 'Gastrointestinal', 'Surgical': 'Gastrointestinal', 'Neurology': 'Neurology',
    'Endocrinology': 'Endocrine & metabolic', 'Nephrology': 'Renal & electrolytes', 'Urology': 'Renal & electrolytes',
    'Haematology': 'Haematology & anticoagulation', 'Oncology': 'Haematology & anticoagulation',
    'Infectious diseases': 'Infection & prophylaxis', 'Sexual health': 'Sexual health', 'Mental health': 'Mental health & alcohol',
    'Pharmacology and poisoning': 'Toxicology', 'Environmental': 'Toxicology', 'Elderly care': 'Frailty & end of life',
    'Palliative care': 'Frailty & end of life', 'Musculoskeletal': 'Musculoskeletal', 'Trauma': 'Pain, injury & procedures',
    'Pain and sedation': 'Pain, injury & procedures', 'Procedures': 'Pain, injury & procedures',
    'ENT': 'Minor illness, eye & ENT', 'Ophthalmology': 'Minor illness, eye & ENT', 'Maxillofacial and dental': 'Minor illness, eye & ENT',
    'Dermatology': 'Skin', 'Allergy': 'Resuscitation', 'Obstetrics and gynaecology': 'Obstetrics & gynaecology', 'Paediatrics': 'Paediatrics',
}


def rows(p):
    return list(csv.DictReader(open(p, encoding='utf-8-sig')))


def write(p, fields, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore', lineterminator='\n'); w.writeheader(); w.writerows(data)


def slug(s):
    return re.sub(r'_+', '_', re.sub(r'[^a-z0-9]+', '_', s.lower())).strip('_')


def norm(s):
    return re.sub(r'\s+', ' ', s.lower().replace('sulphate', 'sulfate').replace('®', '')).strip()


def main(trust='krft'):
    for f in ('topic_areas.csv', 'medicine_uses.csv'):
        if not (SRC / f).exists():
            sys.exit(f'Missing local/em-acp/{f}')
    # a fresh copy of data/, so the drafts never touch the real data
    if DATA.exists():
        shutil.rmtree(DATA)
    shutil.copytree(ROOT / 'data', DATA)
    tdir = DATA / 'trusts' / trust

    topics = {r['topic_id']: r for r in rows(SRC / 'topic_areas.csv')}
    uses = rows(SRC / 'medicine_uses.csv')
    meds = rows(DATA / 'medicines.csv')
    by_vtm = {v: m['medicine_id'] for m in meds for v in m['dmd_vtm'].split()}
    ids = {m['medicine_id'] for m in meds}
    menu = rows(tdir / 'menu.csv')
    menu_routes = collections.defaultdict(list)
    for r in menu:
        if r['route'] not in menu_routes[r['medicine_id']]:
            menu_routes[r['medicine_id']].append(r['route'])
    old_profiles = {p.stem: {(r['medicine_id'], r['route']) for r in rows(p)} for p in (tdir / 'profiles').glob('*.csv')}

    # 1. resolve each vault medicine to a menu medicine id, adding new ones
    new_meds, skipped = [], collections.Counter()
    def resolve(r):
        vt = r['dmd_vtm'].split()
        for v in vt:
            if v in by_vtm:
                return by_vtm[v]
        if r['medicine_id'] in ids:
            return r['medicine_id']
        if not vt:
            return None  # a class or product with no VTM that is not on the menu
        mid = slug(r['medicine_id'] or r['name'])
        while mid in ids:
            mid += '_x'
        ids.add(mid)
        for v in vt:
            by_vtm[v] = mid
        new_meds.append({'medicine_id': mid, 'name': r['name'], 'cd_schedule': '', 'cd_ingredient': '', 'dmd_vtm': ' '.join(vt),
                         'dmd_vtm_prev': '', 'dmd_name': '', 'bnf': '', 'note': SOURCE})
        return mid

    given = []
    for r in uses:
        if r['use'] != 'given':
            continue
        if r['via_class']:
            skipped['class-word row'] += 1; continue
        if 'false match' in r['indication'].lower():
            skipped['false match'] += 1; continue
        mid = resolve(r)
        if not mid:
            skipped[f'no VTM and not on the menu: {r["name"]}'] += 1; continue
        given.append({**r, 'mid': mid})

    # 2. dm+d codes, routes and schedules for the new medicines (import_dmd keeps existing codes as they are)
    if new_meds:
        write(DATA / 'medicines.csv', list(meds[0].keys()), meds + new_meds)
        subprocess.run([sys.executable, str(ROOT / 'tools' / 'import_dmd.py')], check=True, env={**os.environ, 'SCOPE_DATA': str(DATA)},
                       stdout=subprocess.DEVNULL)
    dmd = collections.defaultdict(dict)
    for r in rows(DATA / 'dmd' / 'medicine_routes.csv'):
        dmd[r['medicine_id']][r['route']] = r
    meds = rows(DATA / 'medicines.csv')
    new_ids = {m['medicine_id'] for m in new_meds}
    for m in meds:
        if m['medicine_id'] in new_ids:
            sch = sorted({s for r in dmd[m['medicine_id']].values() for s in r['cd_schedules'].split()}, key=SCHEDULE_ORDER.index)
            m['cd_schedule'] = sch[0] if sch else ''
    write(DATA / 'medicines.csv', list(meds[0].keys()), meds)

    # 3. one route for each blank-route row
    named = collections.defaultdict(collections.Counter)
    for r in given:
        if r['route']:
            named[r['mid']][r['route']] += 1
    def route_for(r):
        if r['route']:
            return r['route'], 'stated'
        if named[r['mid']]:
            return named[r['mid']].most_common(1)[0][0], 'vault, other page'
        if menu_routes[r['mid']]:
            return menu_routes[r['mid']][0], 'current menu'
        d = dmd[r['mid']]
        if d:
            return max(d, key=lambda k: int(d[k]['products'])), 'dm+d, most products'
        return None, ''

    pairs = collections.defaultdict(lambda: {'areas': set(), 'topics': [], 'basis': set(), 'ind': [], 'ev': []})
    for r in given:
        route, basis = route_for(r)
        if not route:
            skipped[f'no route: {r["name"]}'] += 1; continue
        t = topics[r['topic_id']]
        p = pairs[(r['mid'], route)]
        p['areas'] |= set(t['areas'].split(';')) & set(AREAS)
        p['topics'].append(t); p['basis'].add(basis)
        if r['indication'] and r['indication'] not in p['ind']: p['ind'].append(r['indication'])
        if r['evidence'] and len(p['ev']) < 2: p['ev'].append(r['evidence'])

    for (mid, route), p in pairs.items():
        if resus_only(mid, route) and p['areas']:
            p['moved'] = sorted(p['areas'] - {'ed-resus'})
            p['areas'] = {'ed-resus'}

    # 4. menu: new pairs get a row per (system, topic); pairs already on the menu keep their rows
    on_menu = {(r['medicine_id'], r['route']) for r in menu}
    seen = {(r['system'], r['presentation'], r['medicine_id'], r['route']) for r in menu}
    for (mid, route), p in sorted(pairs.items()):
        if (mid, route) in on_menu:
            continue
        for t in p['topics']:
            sysname = SYSTEMS.get(t['system'], t['system'])
            k = (sysname, t['title'], mid, route)
            if k not in seen:
                seen.add(k); menu.append({'system': sysname, 'presentation': t['title'], 'medicine_id': mid, 'route': route, 'source': SOURCE, 'reviewed': ''})
    write(tdir / 'menu.csv', ['system', 'presentation', 'medicine_id', 'route', 'source', 'reviewed'], menu)

    # 5. profiles: new drafts under the current ids; the current ones kept as "previous draft"
    core_p = LOCAL / 'core.csv'
    if not core_p.exists():
        write(core_p, ['medicine_id', 'route'], [{'medicine_id': m, 'route': r} for m, r in CORE_SEED])
    core = {(r['medicine_id'], r['route']) for r in rows(core_p)}
    known = on_menu | set(pairs)
    for k in sorted(core - known):
        print(f'local/core.csv: {k[0]} {k[1]} is not on the menu; left out')
    core &= known
    for k in sorted(k for k in core if resus_only(*k)):
        print(f'local/core.csv: {k[0]} {k[1]} is resus only; left out of core'); core.discard(k)
    draft = {'core': core, **{a: {k for k, p in pairs.items() if a in p['areas']} - core for a in AREAS}}
    # your curated profiles win: local/profiles/<id>.csv (downloaded from the page's profile editor)
    # Either one matrix file (downloaded from the page's Profiles matrix: medicine_id,route,... then one Y column
    # per profile id), which is then the whole set, or one medicine_id,route file per profile.
    curated, fixed = {}, {'medicine_id', 'route', 'medicine', 'route_name', 'chapter'}
    files = sorted((LOCAL / 'profiles').glob('*.csv')) if (LOCAL / 'profiles').exists() else []
    matrix = [f for f in files if set(next(csv.reader(open(f, encoding='utf-8-sig')), [])) - fixed]
    if len(matrix) > 1:
        sys.exit('local/profiles/ has more than one matrix file: keep only the newest (' + ', '.join(f.name for f in matrix) + ')')
    if matrix:
        if len(files) > 1:
            print(f'local/profiles/{matrix[0].name} is a matrix, so it is the whole set; ignoring ' + ', '.join(f.name for f in files if f not in matrix))
        mrows = rows(matrix[0])
        for pid in [c for c in mrows[0].keys() if c not in fixed]:
            curated[pid] = {(r['medicine_id'], r['route']) for r in mrows if r[pid].strip().upper() in {'Y', 'YES', 'X', '1', '✓', 'TRUE'}}
        src_name = {pid: matrix[0].name for pid in curated}
    else:
        for f in files:
            curated[f.stem] = {(r['medicine_id'], r['route']) for r in rows(f)}
        src_name = {f.stem: f.name for f in files}
    for pid, keys in curated.items():
        unknown = sorted(k for k in keys if k not in on_menu and k not in pairs)
        for k in unknown:
            print(f'local/profiles/{src_name[pid]} ({pid}): {k[0]} {k[1]} is not on the menu; left out')
        curated[pid] = keys - set(unknown)
    if 'core' in curated:
        core = curated['core']
    for pid, keys in curated.items():
        draft[pid] = keys
    if curated:
        # your curated profiles are the whole set: no vault drafts, no previous drafts.
        # Names and order come from local/profiles.csv; a file not listed there is named from its file name.
        meta = {r['profile_id']: r for r in rows(LOCAL / 'profiles.csv')} if (LOCAL / 'profiles.csv').exists() else {}
        order = [p for p in meta if p in curated] + sorted(p for p in curated if p not in meta)
        names = {p: meta.get(p, {}).get('name') or p.replace('-', ' ').capitalize() for p in order}
        out = []
        for pid in order:
            m, keys = meta.get(pid, {}), curated[pid]
            inside = [meta.get(q, {}).get('short') or names[q] for q in order if q != pid and curated[q] and curated[q] < keys]
            for k in sorted(k for k in keys if resus_only(*k) and pid != 'ed-resus'):
                print(f'note: {pid} has {k[0]} {k[1]}, which the monitoring rule keeps to resus; left in, as you chose it')
            out.append({'profile_id': pid, 'name': names[pid], 'short': m.get('short') or names[pid][:12],
                        'group': m.get('group') or 'Your profiles', 'default': m.get('default', ''),
                        'description': ' '.join(x for x in [m.get('description', ''), f"Includes everything in {' and '.join(inside)}." if inside else ''] if x),
                        'source': 'Curated in the profiles matrix', 'reviewed': ''})
        write(tdir / 'profiles.csv', ['profile_id', 'name', 'short', 'group', 'description', 'default', 'source', 'reviewed'], out)
        shutil.rmtree(tdir / 'profiles')
        for pid in order:
            write(tdir / 'profiles' / f'{pid}.csv', ['medicine_id', 'route'], [{'medicine_id': m, 'route': r} for m, r in sorted(curated[pid])])
        draft = {p: curated[p] for p in order}
    else:
        # no curated files yet: the vault drafts, with the current profiles kept as "previous draft"
        profs, out = rows(tdir / 'profiles.csv'), []
        for r in profs:
            out.append({**r, 'source': SOURCE, 'reviewed': '',
                        'description': ('The bare minimum every prescriber in every area shares (hand-picked). ' if r['profile_id'] == 'core' else
                                        'Given on vault topics managed here, beyond Core. ') + r['description']})
        for r in profs:
            out.append({**r, 'profile_id': 'prev-' + r['profile_id'], 'name': r['name'] + ' (previous draft)', 'short': 'Prev ' + r['short'],
                        'group': 'Previous drafts', 'default': ''})
        write(tdir / 'profiles.csv', list(profs[0].keys()), out)
        for pid, keys in old_profiles.items():
            write(tdir / 'profiles' / f'prev-{pid}.csv', ['medicine_id', 'route'], [{'medicine_id': m, 'route': r} for m, r in sorted(keys)])
        for pid, keys in draft.items():
            write(tdir / 'profiles' / f'{pid}.csv', ['medicine_id', 'route'], [{'medicine_id': m, 'route': r} for m, r in sorted(keys)])

    # 6. formulary status for the new medicines, from the saved formulary items
    fid = {r['key']: r['value'] for r in rows(tdir / 'trust.csv')}.get('formulary', '')
    items_p = ROOT / '.cache' / 'formulary' / fid / 'formulary_items.csv'
    if fid and items_p.exists():
        items = rows(items_p)
        about = {r['key']: r['value'] for r in rows(DATA / 'formularies' / fid / 'about.csv')}
        base, label = about.get('url', '').rstrip('/') + '/', about.get('short') or fid.upper()
        form = rows(DATA / 'formularies' / fid / 'formulary.csv')
        for m in new_meds:
            terms = [norm(re.sub(r'\(.*?\)', '', n)) for n in [m['name']] + [x for x in m['name'].split(' + ')]]
            hits = [i for i in items if any(re.match(re.escape(t) + r'\b', norm(i['name'])) or re.match(re.escape(t) + r'\b', norm(i['brand'])) for t in terms if t)]
            row = {'medicine_id': m['medicine_id'], 'route': '', 'status': '', 'bnf_chapter': '', 'note': f'Not found in the saved {label} formulary items', 'url': ''}
            if hits:
                ss = {h['status'] for h in hits}
                st = 'Y' if 'Y' in ss else 'R' if 'R' in ss else 'N'
                chs = [h['chapter'] for h in hits]
                names = sorted({h['name'] for h in hits})
                row.update(status=st, bnf_chapter=sorted(set(chs), key=lambda c: (-chs.count(c), int(c.split()[0])))[0],
                           note=f'{label}: ' + '; '.join(names[:4]) + (f' (+{len(names) - 4} more)' if len(names) > 4 else ''),
                           url=next((base + h['url'] for h in hits if h['status'] == st and h['url']), ''))
            form.append(row)
        write(DATA / 'formularies' / fid / 'formulary.csv', ['medicine_id', 'route', 'status', 'bnf_chapter', 'note', 'url'], form)

    # 7. the review sheet
    names = {m['medicine_id']: m['name'] for m in meds}
    review = []
    for pid in draft:
        old = old_profiles.get(pid, set())
        for k in sorted(draft[pid] | old, key=lambda k: (names.get(k[0], k[0]).lower(), k[1])):
            p = pairs.get(k)
            change = 'kept' if k in draft[pid] and k in old else 'added' if k in draft[pid] else 'dropped'
            if change == 'dropped' and p and pid != 'core' and k in core:
                change = 'moved to core'
            review.append({'profile': pid, 'change': change, 'medicine': names.get(k[0], k[0]), 'route': k[1],
                           'new_medicine': 'yes' if k[0] in new_ids else '', 'cd_schedule': next((m['cd_schedule'] for m in meds if m['medicine_id'] == k[0]), ''),
                           'route_basis': '; '.join(sorted(p['basis'])) if p else '', 'areas': ';'.join(a for a in AREAS if p and a in p['areas']),
                           'topics': len(p['topics']) if p else 0, 'topic_titles': '; '.join(sorted({t['title'] for t in p['topics']})[:6]) if p else '',
                           'indications': '; '.join(p['ind'][:4]) if p else '', 'evidence': ' | '.join(p['ev']) if p else '',
                           'rule': ('resus only (monitoring); vault also had: ' + ';'.join(p['moved'])) if p and p.get('moved') else
                                   'resus only (monitoring)' if resus_only(*k) else '',
                           'decision': '', 'comment': ''})
    write(SRC / 'review.csv', list(review[0].keys()), review)

    env = {**os.environ, 'SCOPE_DATA': str(DATA), 'SCOPE_DIST': str(LOCAL / 'dist')}
    b = subprocess.run([sys.executable, str(ROOT / 'build.py'), trust], env=env, capture_output=True, text=True)
    errs = [l for l in b.stderr.splitlines() if '] note:' not in l]
    print(f'{len(given)} given rows used; skipped: ' + ', '.join(f'{v} {k}' for k, v in skipped.most_common(8)))
    print(f'{len(new_meds)} new medicines, {len(pairs)} medicine-route pairs, {len(menu)} menu rows')
    for pid, keys in draft.items():
        old = old_profiles.get(pid, set())
        print(f'  {pid + (" *" if pid in curated else ""):17} {len(keys):4} routes  (previous {len(old)}: kept {len(keys & old)}, added {len(keys - old)}, dropped {len(old - keys)})')
    if curated:
        print('  * curated by you in local/profiles/')
    print('review sheet -> local/em-acp/review.csv')
    print(('build OK -> local/dist/' if b.returncode == 0 else 'BUILD FAILED') + f'{trust}/index.html')
    if errs:
        print('\n'.join(errs[:40]))
    return b.returncode


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:2]))
