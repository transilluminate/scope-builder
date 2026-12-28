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
  - a blank route is filled only when it is unambiguous: a route stated for that medicine on the same page,
    else its only route on the current menu, else its only dm+d route. Otherwise the row is left out.
  - core: the hand-kept list in local/core.csv (medicine_id,route), seeded with a bare minimum the first
    time. The vault cannot decide it: pages such as sepsis are mapped to every area, which would make
    IV ceftriaxone "core". The area profiles leave out what core has, since profiles add up.
  - local/profiles/ holds your curated profiles: one matrix file downloaded from the page's Profiles matrix
    (Y, S or E per profile), or one <id>.csv (medicine_id,route, optional suggested,reason) per profile.
    When there are any, they are the whole set of profiles; local/profiles.csv gives their names and order. With none, the vault drafts are
    used and the current profiles are kept as "previous draft" profiles, so the two can be compared.
  - local/em-acp/profile_suggestions.csv, if present, adds the vault's specialist and exceptional (emergency)
    suggestions to rows already in a curated profile; it never adds a row. Its area ids are aliased to profile
    ids (major-incident -> exceptional); suggestions for rows not in that profile go to local/suggestions_review.csv.
  - local/em-acp/medicine_one_liners.csv, if present, is passed to the build as SCOPE_ONELINERS: AI-drafted
    one-liners shown in this local build only, never in the public one.
  - medicines not yet on the menu are added with their dm+d code; their routes and controlled-drug
    schedules come from dm+d, and their formulary status from the saved formulary items.
"""
import collections, csv, datetime, os, re, shutil, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TRUTHY = {'Y', 'YES', 'X', '1', '✓', 'TRUE', 'I', 'R'}  # I and R (include, restricted) from older files are plain ticks
SUGGEST = {'I': 'include', 'R': 'restricted', 'S': 'specialist', 'E': 'emergency'}
# The suggestions a profile row can carry. A plain tick already pre-fills Include; a restriction means nothing
# without saying how, so include and restricted suggestions are read as plain ticks.
PREFILL = {'specialist', 'emergency'}
AREA_ALIAS = {'ed-majors-minors': 'ed-general', 'ed-general-majors-minors': 'ed-general', 'major-incident': 'exceptional'}  # the vault's ids


def suggestion(v):
    v = (v or '').strip()
    return SUGGEST.get(v.upper()) or (v.lower() if v.lower() in SUGGEST.values() else '')
LOCAL = ROOT / 'local'
SRC = LOCAL / 'em-acp'
DATA = LOCAL / 'data'
AREAS = ['ed-resus', 'ed-general', 'utc', 'sdec', 'amu']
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
    # the vault files its procedures by training level, which is not a clinical area
    'Foundation': 'Pain, injury & procedures', 'Core': 'Pain, injury & procedures', 'Additional': 'Pain, injury & procedures',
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
    # rows an earlier vault draft added are re-derived from today's exports; other sources are kept as they are.
    # The earlier drafts guessed blank routes, so their rows can't be trusted to pick a route either.
    old_vault = [r for r in menu if r['source'].startswith('EM-ACP vault draft')]
    menu = [r for r in menu if not r['source'].startswith('EM-ACP vault draft')]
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
                         'dmd_vtm_prev': '', 'dmd_name': '', 'note': SOURCE})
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
    # Only an unambiguous route is used: guessing from other pages gave clinically wrong pairs
    # (mannitol NG for cerebral oedema). A route stated for the same medicine on the same page,
    # else the only route on the current menu, else the only dm+d route; otherwise the row is left out.
    on_page = collections.defaultdict(set)
    for r in given:
        if r['route']:
            on_page[(r['mid'], r['topic_id'])].add(r['route'])
    # the vault's own route fills (topic page, drug page, single dm+d route) count as stated; its list of
    # rows where a fill would be clinically wrong stays blank, whatever the fallbacks below would say
    fills, blanks = {}, set()
    if (SRC / 'route_fills.csv').exists():
        fills = {(f['medicine_id'], f['topic_id']): f['route'] for f in rows(SRC / 'route_fills.csv') if f.get('use', 'given') == 'given' and f['route']}
    if (SRC / 'route_blanks.csv').exists():
        blanks = {(b['medicine_id'], b['topic_id']) for b in rows(SRC / 'route_blanks.csv')}
    def route_for(r):
        if r['route']:
            return r['route'], 'stated'
        if (r['mid'], r['topic_id']) in fills:
            return fills[(r['mid'], r['topic_id'])], 'vault route fill'
        if (r['mid'], r['topic_id']) in blanks:
            return None, ''
        if len(on_page[(r['mid'], r['topic_id'])]) == 1:
            return next(iter(on_page[(r['mid'], r['topic_id'])])), 'same page'
        if len(set(menu_routes[r['mid']])) == 1:
            return menu_routes[r['mid']][0], 'only route on the menu'
        if len(dmd[r['mid']]) == 1:
            return next(iter(dmd[r['mid']])), 'only dm+d route'
        return None, ''

    pairs = collections.defaultdict(lambda: {'areas': set(), 'topics': [], 'basis': set(), 'ind': [], 'ev': []})
    for r in given:
        route, basis = route_for(r)
        if not route:
            skipped['no clear route'] += 1; continue
        t = topics[r['topic_id']]
        p = pairs[(r['mid'], route)]
        p['areas'] |= {AREA_ALIAS.get(a, a) for a in t['areas'].split(';')} & set(AREAS)
        p['topics'].append(t); p['basis'].add(basis)
        if r['indication'] and r['indication'] not in p['ind']: p['ind'].append(r['indication'])
        if r['evidence'] and len(p['ev']) < 2: p['ev'].append(r['evidence'])

    for (mid, route), p in pairs.items():
        if resus_only(mid, route) and p['areas']:
            p['moved'] = sorted(p['areas'] - {'ed-resus'})
            p['areas'] = {'ed-resus'}

    # 4. menu: each derived pair gets a row per (system, topic) it is given on, alongside the hand-kept rows.
    # An earlier draft's pair that today's exports no longer support is kept only if a profile has it.
    seen = {(r['system'], r['presentation'], r['medicine_id'], r['route']) for r in menu}
    in_profiles = set().union(*old_profiles.values()) if old_profiles else set()
    for lp in (LOCAL / 'profiles').glob('*.csv') if (LOCAL / 'profiles').exists() else []:
        for r in rows(lp):
            in_profiles.add((r['medicine_id'], r['route']))
    gone, kept_for_profile = [], []
    for r in old_vault:
        k = (r['medicine_id'], r['route'])
        if k in pairs:
            continue
        if k in in_profiles:
            kept_for_profile.append(r); seen.add((r['system'], r['presentation'], *k)); menu.append(r)
        else:
            gone.append(r)
    write(LOCAL / 'menu_changes.csv', ['change', 'system', 'presentation', 'medicine_id', 'route'],
          [{'change': 'dropped: no longer supported', **{f: r[f] for f in ('system', 'presentation', 'medicine_id', 'route')}} for r in gone]
          + [{'change': 'kept: in a profile, not supported today', **{f: r[f] for f in ('system', 'presentation', 'medicine_id', 'route')}} for r in kept_for_profile])
    print(f"menu: {len(old_vault)} earlier vault rows re-derived; {len({(r['medicine_id'], r['route']) for r in gone})} pairs no longer supported dropped, "
          f"{len({(r['medicine_id'], r['route']) for r in kept_for_profile})} kept because a profile has them (local/menu_changes.csv)")
    for (mid, route), p in sorted(pairs.items()):
        for t in p['topics']:
            sysname = SYSTEMS.get(t['system'], t['system'])
            k = (sysname, t['title'], mid, route)
            if k not in seen:
                seen.add(k); menu.append({'system': sysname, 'presentation': t['title'], 'medicine_id': mid, 'route': route, 'source': SOURCE, 'reviewed': ''})
    write(tdir / 'menu.csv', ['system', 'presentation', 'medicine_id', 'route', 'source', 'reviewed'], menu)
    on_menu = {(r['medicine_id'], r['route']) for r in menu}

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
    # your curated profiles win: local/profiles/<id>.csv (downloaded from the page's Profiles matrix)
    # Either one matrix file (downloaded from the page's Profiles matrix: medicine_id,route,... then one column
    # per profile id, holding Y, S or E), which is then the whole set, or one medicine_id,route file per profile.
    # A cell (or a per-profile file's `suggested` column) may carry a suggested decision: S or E (specialist,
    # emergency), or the word, which pre-fills the practitioner's choice. I and R from older files read as plain ticks.
    curated, sugg, fixed = {}, collections.defaultdict(dict), {'medicine_id', 'route', 'medicine', 'route_name', 'chapter', 'suggested', 'reason'}
    files = sorted((LOCAL / 'profiles').glob('*.csv')) if (LOCAL / 'profiles').exists() else []
    matrix = [f for f in files if set(next(csv.reader(open(f, encoding='utf-8-sig')), [])) - fixed]
    if len(matrix) > 1:
        sys.exit('local/profiles/ has more than one matrix file: keep only the newest (' + ', '.join(f.name for f in matrix) + ')')
    if matrix:
        if len(files) > 1:
            print(f'local/profiles/{matrix[0].name} is a matrix, so it is the whole set; ignoring ' + ', '.join(f.name for f in files if f not in matrix))
        mrows = rows(matrix[0])
        for pid in [c for c in mrows[0].keys() if c not in fixed]:
            curated[pid] = {(r['medicine_id'], r['route']) for r in mrows if r[pid].strip().upper() in TRUTHY or suggestion(r[pid])}
            for r in mrows:
                if suggestion(r[pid]) in PREFILL:
                    sugg[pid][(r['medicine_id'], r['route'])] = (suggestion(r[pid]), '')
        src_name = {pid: matrix[0].name for pid in curated}
    else:
        for f in files:
            curated[f.stem] = {(r['medicine_id'], r['route']) for r in rows(f)}
            for r in rows(f):
                if r.get('suggested', '').strip():
                    if not suggestion(r['suggested']):
                        print(f"local/profiles/{f.name}: {r['medicine_id']} {r['route']}: suggested {r['suggested']!r} is not I, R, S or E; ignored")
                    elif suggestion(r['suggested']) in PREFILL:
                        sugg[f.stem][(r['medicine_id'], r['route'])] = (suggestion(r['suggested']), r.get('reason', '').strip())
        src_name = {f.stem: f.name for f in files}
    for pid, keys in curated.items():
        unknown = sorted(k for k in keys if k not in on_menu and k not in pairs)
        for k in unknown:
            print(f'local/profiles/{src_name[pid]} ({pid}): {k[0]} {k[1]} is not on the menu; left out')
        curated[pid] = keys - set(unknown)
    if 'core' in curated:
        core = curated['core']
    # the vault's suggestions fill in rows you have already put in a profile; they never add a row
    sp = SRC / 'profile_suggestions.csv'
    if curated and sp.exists():
        filled, outside, bad, plain = 0, [], 0, 0
        for r in rows(sp):
            pid, k, d = AREA_ALIAS.get(r['area'], r['area']), (r['medicine_id'], r['route']), suggestion(r.get('suggested', ''))
            if not d or not r['route']:
                bad += 1; continue
            if k in curated.get(pid, set()):
                if d not in PREFILL:
                    plain += 1
                elif k not in sugg[pid]:
                    sugg[pid][k] = (d, r.get('reason', '').strip()); filled += 1
            else:
                outside.append({'profile_id': pid, 'medicine_id': k[0], 'route': k[1], 'suggested': d, 'reason': r.get('reason', '')})
        write(LOCAL / 'suggestions_review.csv', ['profile_id', 'medicine_id', 'route', 'suggested', 'reason'], outside)
        print(f'vault suggestions: {filled} specialist/emergency filled in, {len(outside)} for rows not in that profile (local/suggestions_review.csv), {plain} include/restricted read as plain ticks, {bad} without a route or decision')
    # The vault's draft for every area, saved as a starting point you can copy into local/profiles/ (with its
    # specialist and exceptional suggestions), whether or not you have curated that area yet.
    vs = {}
    if sp.exists():
        for r in rows(sp):
            d = suggestion(r.get('suggested', ''))
            if d in PREFILL and r['route']:
                vs[(AREA_ALIAS.get(r['area'], r['area']), r['medicine_id'], r['route'])] = (d, r.get('reason', '').strip())
    for a in AREAS:
        keys = {k for k, p in pairs.items() if a in p['areas']}
        out = [{'medicine_id': m, 'route': r, 'suggested': vs.get((a, m, r), ('', ''))[0], 'reason': vs.get((a, m, r), ('', ''))[1]} for m, r in sorted(keys)]
        write(LOCAL / 'area_drafts' / f'{a}.csv', ['medicine_id', 'route', 'suggested', 'reason'], out)
    print('vault area drafts -> local/area_drafts/: ' + ', '.join(f"{a} {len({k for k, p in pairs.items() if a in p['areas']})}" for a in AREAS))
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
            sg = sugg.get(pid, {})
            write(tdir / 'profiles' / f'{pid}.csv', ['medicine_id', 'route'] + (['suggested', 'reason'] if sg else []),
                  [{'medicine_id': m, 'route': r, **({'suggested': sg.get((m, r), ('', ''))[0], 'reason': sg.get((m, r), ('', ''))[1]} if sg else {})}
                   for m, r in sorted(curated[pid])])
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
        form = rows(DATA / 'formularies' / fid / 'formulary.csv')
        sys.path.insert(0, str(ROOT / 'tools'))
        from import_netformulary import lookup, published  # the same matching as the importer, aliases included
        for m in new_meds:
            row = lookup(m['medicine_id'], m['name'], items, about, fid)
            form.append(published(row))
        write(DATA / 'formularies' / fid / 'formulary.csv', ['medicine_id', 'status'], form)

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
    if (LOCAL / 'em-acp' / 'medicine_one_liners.csv').exists():  # AI drafts: local build only
        env['SCOPE_ONELINERS'] = str(LOCAL / 'em-acp' / 'medicine_one_liners.csv')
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
