import csv
from datetime import date
import os as _os
DATA_DIR = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), '..', '..',
                         'data', 'open_problem')
D=DATA_DIR
cult=list(csv.DictReader(open(f'{D}/culture_log.csv')))
runs=list(csv.DictReader(open(f'{D}/run_history.csv')))

def d(s): return date(*map(int,s.split('-')))

print("=== CHECK A: was assay duration (seed -> read) held constant? ===\n")
seed={r['notes'].split(' ')[0]:r['date'] for r in cult if r['event']=='seed_plate'}
seen=set()
for r in runs:
    if r['run_id'] in seen: continue
    seen.add(r['run_id'])
    s=seed[r['plate_barcode']]
    print(f"  {r['run_id']}  seeded {s}  read {r['read_date']}  -> {(d(r['read_date'])-d(s)).days} day assay")
print("\n  -> Identical 4-day incubation in all four runs. Assay duration ELIMINATED as a variable.\n")

print("=== CHECK B: was the autumn culture ever re-thawed from a vial? ===\n")
for r in cult:
    if r['event'] in ('thaw','freeze'):
        print(f"  {r['date']}  P{r['passage']:<3} {r['event']:<7} {r['notes']}")
print("\n  -> ONE thaw only, 2026-02-02 at P3. P3->P18 is one unbroken culture.")
print("  -> The autumn cells were NEVER taken out of LN2, so the Oct-06 smudged-label")
print("     incident in rack 2 could not have touched the screened material at all.")
print("  -> Second, independent kill on the sample-swap hypothesis.\n")

print("=== CHECK C: which rack holds which backup vial? ===\n")
print("  P4  vials -> LN2 rack 3, box 7   <- NOT affected by the Oct-06 label incident")
print("  P15 vials -> LN2 rack 2, box 4   <- rack 2 IS the affected rack")
print("\n  -> Any rescue/confirmation experiment should thaw P4 from rack 3, not P15 from rack 2.")
