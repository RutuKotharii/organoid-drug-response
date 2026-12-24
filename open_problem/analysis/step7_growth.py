import csv, math
import os as _os
DATA_DIR = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), '..', '..',
                         'data', 'open_problem')
rows = list(csv.DictReader(open(_os.path.join(DATA_DIR, 'culture_log.csv'))))
print("=== STEP 7: Did the cells' growth behaviour change? ===\n")
print(f"{'date':<13}{'P':<4}{'ratio':<8}{'days':<7}{'doublings':<11}{'days/doubling':<15}{'era'}")
print("-"*78)
for r in rows:
    if r['event']!='split' or not r['split_ratio'] or not r['days_since_last_split']: continue
    fold = float(r['split_ratio'].split(':')[1])
    days = float(r['days_since_last_split'])
    dbl = math.log2(fold)
    era = ('spring screen' if r['date']<'2026-04-10' else
           'summer maintenance' if r['date']<'2026-10-01' else 'autumn screen')
    print(f"{r['date']:<13}{r['passage']:<4}{r['split_ratio']:<8}{days:<7.0f}{dbl:<11.2f}{days/dbl:<15.2f}{era}")
print("\n-> Spring: ~5.2 days/doubling.  Summer maintenance: ~15 days (starved on purpose).")
print("-> Autumn final: 3.88 days/doubling -- ~1.35x FASTER than spring, fastest in the record.")
print("-> Matches RS 2026-10-27: 'CR-031 is growing much faster than it used to.'")
print("-> Activating MAP2K1 drives MAPK signalling -> faster proliferation. Consistent.")
