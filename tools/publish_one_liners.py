#!/usr/bin/env python3
"""Choose which AI-written medicine summaries go into the published pages.

    python3 tools/publish_one_liners.py [export.csv]

Reads the full export (default local/em-acp/medicine_one_liners.csv, which is never committed) and
writes data/one_liners.csv, which the build shows beside each medicine. It keeps only:

  - lines rewritten from EU (EMA) or US (FDA) product information, each with a link to its source;
  - lines from the AI model's general knowledge, each labelled as having no source.

Earlier lines that were not rewritten that way are left out. Standard library only.
"""
import collections, csv, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIELDS = ['medicine_id', 'one_liner', 'status', 'sources', 'source_url', 'source_region', 'source_credit', 'drafted']


def main(argv):
    src = Path(argv[0]) if argv else ROOT / 'local' / 'em-acp' / 'medicine_one_liners.csv'
    read = lambda p: list(csv.DictReader(open(p, encoding='utf-8-sig')))
    meds = {m['medicine_id']: m for m in read(ROOT / 'data' / 'medicines.csv')}
    by_vtm = {m['dmd_vtm']: k for k, m in meds.items() if m['dmd_vtm']}
    chosen = {}
    for r in read(src):  # match on our id, else on the dm+d VTM (the export may use another id)
        mid = r['medicine_id'] if r['medicine_id'] in meds else by_vtm.get(r.get('dmd_vtm', ''))
        if not mid or (mid in chosen and mid != r['medicine_id']):
            continue
        chosen[mid] = r if r['check'] == 'rewritten' or r['status'] == 'ai-unsourced' else None
    rows = [{**{f: r.get(f, '') for f in FIELDS}, 'medicine_id': mid} for mid, r in sorted(chosen.items()) if r]
    with open(ROOT / 'data' / 'one_liners.csv', 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, FIELDS, lineterminator='\n'); w.writeheader(); w.writerows(rows)
    n = collections.Counter(r['source_region'] or 'no source' for r in rows)
    print(f'{len(rows)} of {len(meds)} medicines have a published summary: ' + ', '.join(f'{v} {k}' for k, v in sorted(n.items())))


if __name__ == '__main__':
    main(sys.argv[1:])
