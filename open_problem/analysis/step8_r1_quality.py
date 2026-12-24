import os as _os
DATA_DIR = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), '..', '..',
                         'data', 'open_problem')
"""Is R1 a noisy plate? Compare R1 vs R2 (2 passages apart, same density, same
rule) per compound, then re-baseline the autumn comparison on R2 alone."""
import csv
from collections import defaultdict
rows=list(csv.DictReader(open(_os.path.join(DATA_DIR, 'run_history.csv'))))
v=defaultdict(dict)
for r in rows: v[r['compound']][r['run_id']]=(float(r['ic50_um']), r['ic50_qualifier'], float(r['emax_viability_pct']))

print("=== R1 vs R2: same density, same QC rule, 2 passages apart ===\n")
print(f"{'compound':<16}{'R1':<12}{'R2':<12}{'R1/R2':<10}direction")
print("-"*62)
for c in ['trametinib','gemcitabine','oxaliplatin','5-fluorouracil','paclitaxel']:
    a,_,_=v[c]['R1']; b,_,_=v[c]['R2']
    r=a/b
    d = "R1 looks MORE potent" if r<0.75 else ("R1 looks LESS potent" if r>1.33 else "agree")
    print(f"{c:<16}{a:<12.4g}{b:<12.4g}{r:<10.2f}{d}")
print("\n-> R1 disagrees with R2 in BOTH directions (trametinib 17x more potent,")
print("   gemcitabine 4.5x less, 5-FU 2.5x less). Scatter, not a consistent bias.")
print("-> That is the signature of a noisy plate, and R1 has the worst Z' (0.36).")
print("-> Two passages cannot produce opposing shifts in unrelated drugs.")
print("-> So: treat R2 (Z'=0.71) as the defensible spring baseline, not R1.\n")

print("=== Re-baselined on R2 only: spring R2 -> autumn mean ===\n")
print(f"{'compound':<16}{'R2':<12}{'autumn mean':<14}{'fold'}")
print("-"*52)
for c in ['trametinib','gemcitabine','oxaliplatin','5-fluorouracil','paclitaxel']:
    b,_,_=v[c]['R2']; au=(v[c]['R3'][0]+v[c]['R4'][0])/2
    cens = v[c]['R3'][1]=='>'
    print(f"{c:<16}{b:<12.4g}{au:<14.4g}{('>=' if cens else '')}{au/b:.2f}x")
print("\n-> Other four compounds: 1.5-2.3x. Trametinib: >=16.5x.")
print("-> Conservative, and it no longer depends on the plate I distrust.")

print("\n\n=== Emax, which needs no curve fit and is never censored ===\n")
print(f"{'run':<5}{'plate Z':<10}{'trametinib Emax':<18}{'2xVAF at that passage'}")
print("-"*62)
for run,z,vaf in [('R1','0.36','~8% (P8 snapshot)'),('R2','0.71','~8% (P8 snapshot)'),
                  ('R3','0.78','~56% (P17 snapshot)'),('R4','0.69','~56% (P17 snapshot)')]:
    print(f"{run:<5}{z:<10}{v['trametinib'][run][2]:<18.1f}{vaf}")
print("\n-> Autumn end matches well (53.1 / 57.6 vs ~56).")
print("-> Spring end only matches in direction: both low. R2's 17% vs ~8% predicted")
print("   is a loose fit, and I should not claim precision there.")
