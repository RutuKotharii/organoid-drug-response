import os as _os
DATA_DIR = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), '..', '..',
                         'data', 'open_problem')
"""Step 0: merge all five source files into one chronological record.
Nothing can be reasoned about until the events are in one column."""
import csv, re, os

D = DATA_DIR
ev = []

for r in csv.DictReader(open(f'{D}/culture_log.csv')):
    bits = [f"P{r['passage']} {r['event']}"]
    if r['split_ratio']:   bits.append(f"ratio {r['split_ratio']}")
    if r['days_since_last_split']: bits.append(f"{r['days_since_last_split']}d since last")
    if r['seeding_cells_per_well']: bits.append(f"{r['seeding_cells_per_well']} cells/well")
    bits.append(f"viab {r['viability_at_harvest_pct']}%")
    bits.append(f"media {r['basal_media_lot']}/{r['supplement_lot']}")
    bits.append(f"op {r['operator']}")
    if r['notes']: bits.append(f'"{r["notes"]}"')
    ev.append((r['date'], 'culture', ' | '.join(bits)))

seen = set()
for r in csv.DictReader(open(f'{D}/run_history.csv')):
    if r['run_id'] in seen: continue
    seen.add(r['run_id'])
    ev.append((r['read_date'], 'RUN',
        f"{r['run_id']} {r['screen']} read | plate {r['plate_barcode']} | P{r['passage']} | "
        f"{r['seeding_cells_per_well']} cells/well | Z'={r['plate_zprime']} | {r['analysis_version']}"))

for r in csv.DictReader(open(f'{D}/sequencing_snapshots.csv')):
    k = (r['collection_date'], r['sample_id'])
    if k in seen: continue
    seen.add(k)
    ev.append((r['collection_date'], 'seq', f"{r['sample_id']} collected at P{r['passage']}"))

for r in csv.DictReader(open(f'{D}/instrument_log.csv')):
    ev.append((r['date'], 'instrument', f"{r['event_type']} ({r['performed_by']}): {r['details']}"))

msg = re.findall(r'\*\*(\d{4}-\d{2}-\d{2}) [\d:]+ — ([^:]+):\*\*\s*(.+?)(?=\n\n\*\*|\Z)',
                 open(f'{D}/lab_messages.md').read(), re.S)
for date, who, text in msg:
    ev.append((date, 'message', f"{who.strip()}: {' '.join(text.split())}"))

ev.sort(key=lambda x: (x[0], x[1]))
print(f"{'date':<12} {'source':<11} event")
print("-"*140)
prev_era = None
for date, src, txt in ev:
    era = ('SPRING SCREEN' if date < '2026-04-10' else
           'SUMMER MAINTENANCE' if date < '2026-10-01' else 'AUTUMN SCREEN')
    if era != prev_era:
        print(f"\n{'='*20} {era} {'='*(118-len(era))}")
        prev_era = era
    print(f"{date:<12} {src:<11} {txt}")
print(f"\n{len(ev)} events merged from 5 files.")
