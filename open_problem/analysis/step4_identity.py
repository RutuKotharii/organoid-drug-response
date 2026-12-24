import csv
from collections import defaultdict
import os as _os
DATA_DIR = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), '..', '..',
                         'data', 'open_problem')
rows = list(csv.DictReader(open(_os.path.join(DATA_DIR, 'sequencing_snapshots.csv'))))
g = defaultdict(dict)
for r in rows: g[(r['gene'],r['protein_change'],r['variant_class'])][r['passage']] = r

print("=== STEP 4: Is the autumn tube even the same patient? (germline fingerprint) ===\n")
print(f"{'marker':<22}{'P8 VAF':<10}{'P17 VAF':<10}{'delta':<9}{'verdict'}")
print("-"*62)
ok=True
for k,v in g.items():
    if k[2]!='germline_snp': continue
    a,b = float(v['8']['vaf']), float(v['17']['vaf'])
    if abs(a-b)>0.08: ok=False
    print(f"{k[0]+' '+k[1]:<22}{a:<10.2f}{b:<10.2f}{b-a:<+9.2f}{'match' if abs(a-b)<=0.08 else 'MISMATCH'}")
print(f"\n-> {'All 4 germline markers match. Same individual. NOT a sample swap.' if ok else 'MISMATCH - investigate swap'}")

print("\n\n=== STEP 5: Which somatic variants moved? ===\n")
print(f"{'gene / change':<24}{'class':<13}{'P8 VAF':<9}{'P17 VAF':<10}{'fold':<8}{'depth P8/P17':<15}{'alt reads'}")
print("-"*94)
for k,v in g.items():
    if k[2]=='germline_snp': continue
    a = v.get('8'); b = v.get('17')
    av = float(a['vaf']) if a else 0.0
    bv = float(b['vaf']) if b else 0.0
    fold = f"{bv/av:.1f}x" if av>0 and bv>0 else ("absent P17" if not b else "new P17")
    dep = f"{a['depth'] if a else '-'}/{b['depth'] if b else '-'}"
    alt = f"{a['alt_reads'] if a else '-'} -> {b['alt_reads'] if b else '-'}"
    print(f"{k[0]+' '+k[1]:<24}{k[2]:<13}{av:<9.3f}{bv:<10.3f}{fold:<8}{dep:<15}{alt}")
