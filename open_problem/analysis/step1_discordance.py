import csv, math
from collections import defaultdict
import os as _os
DATA_DIR = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), '..', '..',
                         'data', 'open_problem')

rows = list(csv.DictReader(open(_os.path.join(DATA_DIR, 'run_history.csv'))))

print("=== STEP 1: What actually changed, trametinib only ===\n")
hdr = f"{'run':<4}{'screen':<14}{'passage':<9}{'seed':<7}{'Zprime':<8}{'IC50 uM':<12}{'qual':<6}{'Emax%':<8}{'AUC':<7}"
print(hdr); print("-"*len(hdr))
for r in rows:
    if r['compound']=='trametinib':
        print(f"{r['run_id']:<4}{r['screen']:<14}{r['passage']:<9}{r['seeding_cells_per_well']:<7}"
              f"{r['plate_zprime']:<8}{r['ic50_um']:<12}{r['ic50_qualifier']:<6}"
              f"{r['emax_viability_pct']:<8}{r['auc']:<7}")

print("\nSpring internal spread (R1 vs R2): "
      f"{float('0.0606')/float('0.00356'):.1f}x  <- the two 'agreeing' spring runs differ this much")
