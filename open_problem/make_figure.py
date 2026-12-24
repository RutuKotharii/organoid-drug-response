"""open_problem/figures/discordance.png — the one figure for the memo.

A: only trametinib moved  -> rules out plate, reader, media, general cell health.
B: the MEK1 subclone tracks it, and was already present in March.
Both panel-B series are "% of cells", so they share ONE axis.
Palette: validated default categorical slots 1 (blue) and 2 (orange).
"""
import csv, os
from collections import defaultdict

DATA = os.path.join(os.path.dirname(__file__), "..", "data", "open_problem")

def load():
    """Every number in this figure is derived here, from the packet CSVs."""
    runs = list(csv.DictReader(open(os.path.join(DATA, "run_history.csv"))))
    seq  = list(csv.DictReader(open(os.path.join(DATA, "sequencing_snapshots.csv"))))

    by = defaultdict(dict)
    for r in runs:
        by[r["compound"]][r["run_id"]] = r

    # Panel A: spring baseline is R2 (Z'=0.71); R1 (Z'=0.36) fails current QC.
    rows = []
    for c, d in by.items():
        sp = d["R2"]
        au = [d["R3"], d["R4"]]
        if sp["ic50_qualifier"] == ">":        # censored in spring too -> no fold
            continue
        au_mean = sum(float(x["ic50_um"]) for x in au) / len(au)
        rows.append((c, au_mean / float(sp["ic50_um"]),
                     any(x["ic50_qualifier"] == ">" for x in au),
                     float(sp["ic50_um"]), au_mean))
    rows.sort(key=lambda t: t[1])

    # Panel B: trametinib Emax per run, and MAP2K1 Q56P carrier fraction.
    tram = by["trametinib"]
    emax = sorted((int(tram[r]["passage"]), float(tram[r]["emax_viability_pct"]))
                  for r in ("R1", "R2", "R3", "R4"))
    vafs = sorted((int(v["passage"]), float(v["vaf"])) for v in seq
                  if v["gene"] == "MAP2K1" and v["protein_change"] == "p.Q56P")
    # heterozygous, assumed diploid at this locus -> carriers ~ 2 x VAF
    carriers = [(p, min(100.0, 200.0 * f)) for p, f in vafs]
    return rows, emax, vafs, carriers

ROWS, EMAX, VAFS, CARRIERS = load()
print("derived from data/open_problem/:")
for c, f, cen, spv, auv in ROWS:
    print(f"  {c:<16} {spv:>8.4g} -> {'>' if cen else ' '}{auv:<8.4g} uM   "
          f"{'>=' if cen else '  '}{f:5.2f}x")
print(f"  trametinib Emax by passage: {EMAX}")
print(f"  MAP2K1 Q56P VAF: {VAFS}  -> carriers {[(p, round(v)) for p, v in CARRIERS]}%")

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

SURFACE, TEXT, TEXT_2 = "#ffffff", "#191919", "#6b6b6b"
BLUE, ORANGE, CONTEXT, GRID = "#257de0", "#f47230", "#cfcfcf", "#ececec"

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 10, "text.color": TEXT,
    "axes.labelcolor": TEXT_2, "xtick.color": TEXT_2, "ytick.color": TEXT_2,
    "axes.edgecolor": "#d8d8d8", "figure.facecolor": SURFACE, "axes.facecolor": SURFACE,
})

fig, (axA, axB) = plt.subplots(1, 2, figsize=(11, 3.7), dpi=200,
                               gridspec_kw={"wspace": 0.3})

# ------------------------------------------------------------------ Panel A
names = [r[0] for r in ROWS]

# Two bars per compound, both zero-based and linear so length stays proportional:
# spring is the reference (=1), autumn is drawn at its measured multiple of spring.
# Absolute IC50s in µM sit beside each pair, since the compounds span 4 orders.
H = 0.30
for i, (nm, f, cen, sp, au) in enumerate(ROWS):
    hot = cen                                   # trametinib is the only censored one
    axA.barh(i + H/1.6, 1, height=H, color="#d9d9d9", zorder=3)
    axA.barh(i - H/1.6, f, height=H, color=BLUE if hot else "#9b9b9b", zorder=3)
    if cen:
        axA.annotate("", xy=(f + 2.6, i - H/1.6), xytext=(f, i - H/1.6), zorder=4,
                     arrowprops=dict(arrowstyle="-|>", color=BLUE, lw=2.2))
    axA.text(f + (3.4 if cen else 0.45), i - H/1.6,
             f"{'≥' if cen else ''}{f:.1f}×", va="center", ha="left",
             fontsize=12 if hot else 10, color=TEXT if hot else TEXT_2,
             fontweight="bold" if hot else "normal")
    axA.text(1.3, i + H/1.6, f"{sp:.3g} → {'>' if cen else ''}{au:.3g} µM",
             va="center", ha="left", fontsize=9, color=TEXT_2, zorder=5)

axA.barh([], [])                                 # legend proxies
axA.barh(-9, 1, height=H, color="#d9d9d9", label="spring (R2)")
axA.barh(-9, 1, height=H, color=BLUE, label="autumn")
leg = axA.legend(loc="lower right", frameon=False, fontsize=9.5,
                 handlelength=1.1, handletextpad=0.6, borderpad=0.1)
for t in leg.get_texts(): t.set_color(TEXT_2)

axA.set_yticks(range(len(names)))
axA.set_yticklabels(names, fontsize=10.5)
axA.get_yticklabels()[-1].set_fontweight("bold")
axA.get_yticklabels()[-1].set_color(TEXT)
axA.set_xlim(0, 24); axA.set_ylim(-0.75, 4.7)
axA.set_xticks([0, 1, 5, 10, 15, 20])
axA.set_xlabel("IC50 relative to spring   (spring = 1)", labelpad=8)
for sp_ in ("top", "right", "left"): axA.spines[sp_].set_visible(False)
axA.tick_params(axis="y", length=0)
axA.xaxis.grid(True, color=GRID, lw=0.9, zorder=0); axA.set_axisbelow(True)
axA.set_title("A    Only trametinib moved far", loc="left", fontsize=13,
              fontweight="bold", color=TEXT, pad=26)
axA.text(0, 1.045, "absolute IC50s labelled — the compounds differ 1000-fold",
         transform=axA.transAxes, fontsize=9.5, color=TEXT_2)

# ------------------------------------------------------------------ Panel B
XP = {6: 0.0, 8: 1.0, 17: 3.2, 18: 4.2}
emax = EMAX
vaf  = CARRIERS

axB.add_patch(Rectangle((1.4, 0), 1.4, 100, facecolor="#f5f5f5",
                        edgecolor="none", zorder=0))
axB.text(2.1, 92, "~7 months\nunmeasured", ha="center", va="top",
         fontsize=8.5, color=TEXT_2, style="italic", zorder=2)

def draw(series, colour, marker):
    pts = [(XP[p], v) for p, v in series]
    spring = [q for q in pts if q[0] <= 1.0]
    autumn = [q for q in pts if q[0] >= 3.2]
    for seg in (spring, autumn):
        if len(seg) > 1:
            axB.plot(*zip(*seg), "-", color=colour, lw=2.2, zorder=4)
    axB.plot([spring[-1][0], autumn[0][0]], [spring[-1][1], autumn[0][1]],
             ":", color=colour, lw=1.6, alpha=0.8, zorder=3)
    axB.plot(*zip(*pts), marker, color=colour, ms=9, lw=0, zorder=5,
             markeredgecolor=SURFACE, markeredgewidth=2)

draw(emax, BLUE, "o"); draw(vaf, ORANGE, "s")

# label only the endpoints of each series
axB.text(0.0, emax[0][1] + 7, f"{emax[0][1]:.0f}%", ha="center", fontsize=9.5, color=TEXT_2)
axB.text(4.2, emax[-1][1] - 9, f"{emax[-1][1]:.0f}%", ha="center", fontsize=9.5, color=TEXT_2)
axB.text(1.18, vaf[0][1], f"{CARRIERS[0][1]:.0f}%", ha="left", va="center",
         fontsize=9.5, color=TEXT_2)
axB.text(3.05, vaf[-1][1], f"{CARRIERS[-1][1]:.0f}%", ha="right", va="center",
         fontsize=9.5, color=TEXT_2)

axB.plot([4.34, 4.46], [emax[-1][1], emax[-1][1]], color=BLUE, lw=2.2, zorder=4)
axB.text(4.56, emax[-1][1], "surviving\nmax trametinib", color=TEXT, fontsize=10,
         va="center", ha="left", fontweight="bold")
axB.annotate("", xy=(3.32, vaf[-1][1] + 2.5), xytext=(4.46, 76), zorder=4,
             arrowprops=dict(arrowstyle="-", color="#a6a6a6", lw=0.9))
axB.text(4.56, 76, "carrying\nMEK1 Q56P", color=TEXT, fontsize=10,
         va="center", ha="left", fontweight="bold")
axB.text(4.56, 68.0, "(VAF \u00d7 2)", color=TEXT_2, fontsize=9,
         va="center", ha="left")

axB.set_xlim(-0.5, 7.4); axB.set_ylim(0, 100)
axB.set_xticks(list(XP.values())); axB.set_xticklabels(["P6", "P8", "P17", "P18"])
axB.set_xlabel("passage", labelpad=8)
axB.set_ylabel("% of cells")
axB.set_yticks([0, 25, 50, 75, 100])
for s in ("top", "right"): axB.spines[s].set_visible(False)
axB.spines["bottom"].set_bounds(-0.5, 4.2)
axB.yaxis.grid(True, color=GRID, lw=0.9, zorder=0); axB.set_axisbelow(True)
axB.set_title("B    …and the MEK1 subclone tracks it", loc="left", fontsize=13,
              fontweight="bold", color=TEXT, pad=26)
axB.text(0, 1.045, "two independent measures, both as % of cells",
         transform=axB.transAxes, fontsize=9.5, color=TEXT_2)

fig.subplots_adjust(left=0.115, right=0.99, top=0.82, bottom=0.19)
fig.savefig("open_problem/figures/discordance.png", facecolor=SURFACE)
print("wrote open_problem/figures/discordance.png")
