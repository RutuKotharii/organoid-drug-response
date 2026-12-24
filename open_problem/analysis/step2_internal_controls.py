import csv, math
from collections import defaultdict
import os as _os
DATA_DIR = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), '..', '..',
                         'data', 'open_problem')

rows = list(csv.DictReader(open(_os.path.join(DATA_DIR, 'run_history.csv'))))
d = defaultdict(lambda: defaultdict(list))
for r in rows:
    season = 'spring' if r['screen'].startswith('Spring') else 'autumn'
    d[r['compound']][season].append(r)

def gmean(v): return math.exp(sum(math.log(x) for x in v)/len(v))

print("=== STEP 2: Every compound on the SAME plates = internal controls ===\n")
print("NOTE: this step pools R1+R2 as the spring baseline. step8_r1_quality.py")
print("later shows R1 fails current QC, so the memo uses R2 alone (>=16.5x).")
print("The fold-changes below are therefore superseded; the pattern is not.\n")
print(f"{'compound':<16}{'spring IC50':<16}{'autumn IC50':<16}{'IC50 fold':<12}"
      f"{'Emax sp':<9}{'Emax au':<9}{'dEmax':<8}{'AUC sp':<8}{'AUC au':<8}{'dAUC':<7}")
print("-"*119)

for c in ['trametinib','gemcitabine','oxaliplatin','5-fluorouracil','paclitaxel',
          'sotorasib','olaparib','osimertinib']:
    sp, au = d[c]['spring'], d[c]['autumn']
    sp_cens = any(r['ic50_qualifier']=='>' for r in sp)
    au_cens = any(r['ic50_qualifier']=='>' for r in au)
    sp_ic = gmean([float(r['ic50_um']) for r in sp])
    au_ic = gmean([float(r['ic50_um']) for r in au])
    fold = au_ic/sp_ic
    if sp_cens and au_cens: foldtxt = "uninformative"
    elif au_cens:           foldtxt = f">={fold:.0f}x"
    else:                   foldtxt = f"{fold:.2f}x"
    sp_e = sum(float(r['emax_viability_pct']) for r in sp)/len(sp)
    au_e = sum(float(r['emax_viability_pct']) for r in au)/len(au)
    sp_a = sum(float(r['auc']) for r in sp)/len(sp)
    au_a = sum(float(r['auc']) for r in au)/len(au)
    print(f"{c:<16}{(('>' if sp_cens else '')+f'{sp_ic:.4g}'):<16}"
          f"{(('>' if au_cens else '')+f'{au_ic:.4g}'):<16}{foldtxt:<12}"
          f"{sp_e:<9.1f}{au_e:<9.1f}{au_e-sp_e:<+8.1f}{sp_a:<8.3f}{au_a:<8.3f}{au_a-sp_a:<+7.3f}")

print("\nNon-trametinib interpretable IC50 folds: 0.88x, 2.67x, 0.97x, 1.74x")
print("Trametinib, vs spring geometric mean : >=68x   [superseded - see step8]")
print("Trametinib, vs the March headline    : >=281x  [superseded - see step8]")
print("\nWhat survives step8: trametinib separates from every co-plated compound")
print("by a wide margin on any baseline. Only the size of the margin changes.")
