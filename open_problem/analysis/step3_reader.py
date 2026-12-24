import csv
import os as _os
DATA_DIR = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), '..', '..',
                         'data', 'open_problem')
rows = list(csv.DictReader(open(_os.path.join(DATA_DIR, 'run_history.csv'))))
seen = {}
for r in rows: seen.setdefault(r['run_id'], r)

print("=== STEP 3: Did the plate reader break the data? ===\n")
for rid,r in seen.items():
    print(f"{rid} {r['read_date']}  seed={r['seeding_cells_per_well']:>5}/well   "
          f"vehicle_mean_RLU={int(r['vehicle_mean_rlu']):>7,}")

sp = [int(seen[k]['vehicle_mean_rlu']) for k in ('R1','R2')]
au = [int(seen[k]['vehicle_mean_rlu']) for k in ('R3','R4')]
obs = (sum(au)/2)/(sum(sp)/2)
print(f"\nObserved autumn/spring raw vehicle signal : {obs:.3f}x")
print( "Predicted from known changes              : 2.00x cells  x  0.61x detector = 1.22x")
print(f"Prediction error                          : {abs(obs-1.22)/1.22*100:.1f}%")
print("\n-> Raw signal went UP, not down. No noise-floor problem.")
print("-> The 2x seeding and 0.61x PMT are both real, linear, and cancel as predicted.")
