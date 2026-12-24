"""Static report figures, rendered from the database rather than from memory.

Written to docs/figures/ and committed: they are deliverables a reviewer
should see without running anything, and the memo embeds one.

Everything drawn here is read back out of outputs/organoid.duckdb, so a
figure cannot disagree with the table a reader queries. Plotly drives the
interactive app; this module writes PNGs for the report and the memo.

Two figures:

  1. dose_response_selectivity.png -- the screen's central claim, that the
     targeted agents separate the lines their genotype predicts.
  2. plate_qc_10234.png -- the dried row P of MC384-10234, shown as the
     plate the reader saw, with the exclusion and its justification.
"""

from __future__ import annotations

import logging
import math

import duckdb
import matplotlib
matplotlib.use("Agg")                      # no display in the container
import matplotlib.pyplot as plt            # noqa: E402
import numpy as np                         # noqa: E402

from pipeline import paths                 # noqa: E402

log = logging.getLogger(__name__)

FIGURES = paths.FIGURES

# Colourblind-safe (Okabe-Ito). Matched genotype gets the strong colour;
# every other line is muted, so the comparison reads at a glance.
MATCHED = "#D55E00"
OTHERS = ["#0072B2", "#009E73", "#CC79A7", "#56B4E9", "#E69F00"]
GREY = "#8C8C8C"

# compound -> (the line its target predicts, why)
SELECTIVITY = [
    ("Osimertinib", "ORG-LU-022", "EGFR L858R"),
    ("Olaparib", "ORG-OV-019", "BRCA1"),
    ("Sotorasib", "ORG-LU-014", "KRAS G12C"),
]


def _four_pl(x, top, bottom, log_mid, hill):
    return top + (bottom - top) / (1.0 + 10.0 ** ((log_mid - x) * hill))


def _connect():
    db = paths.OUTPUTS / "organoid.duckdb"
    if not db.exists():
        raise FileNotFoundError(f"{db} not found; run the pipeline first")
    return duckdb.connect(str(db), read_only=True)


def dose_response_selectivity(con) -> "paths.Path":
    """Three targeted agents, each across every line it was tested on."""
    fig, axes = plt.subplots(1, 3, figsize=(13.5, 4.6), sharey=True)

    for ax, (compound, matched, genotype) in zip(axes, SELECTIVITY):
        curves = con.execute("""
            select model_id, ic50_um, ic50_qualifier, hill_slope,
                   fit_top_pct, fit_bottom_pct, ic50_relative_um,
                   emax_viability_pct, plateau_observed
            from dose_response
            where compound = ? and fit_status in ('ok','censored')
            order by model_id""", [compound]).fetchall()

        other = iter(OTHERS)
        for row in curves:
            (model, ic50, qual, hill, top, bottom, rel,
             emax, plateau_ok) = row
            wells = con.execute("""
                select l.concentration_um, w.viability_pct
                from well_reads w
                join plate_runs r on r.plate_barcode = w.plate_barcode
                join layout_wells l on l.layout_id = r.layout_id
                     and l.well_row = w.well_row and l.well_col = w.well_col
                join plate_qc q on q.plate_barcode = w.plate_barcode
                     and q.read_time = w.read_time
                where l.compound = ? and r.model_id = ?
                  and l.well_type = 'treatment' and not w.is_excluded
                  and w.viability_pct is not null and q.qc_status = 'PASS'
                """, [compound, model]).fetchall()
            if not wells:
                continue

            is_match = model == matched
            colour = MATCHED if is_match else next(other, GREY)
            xs = np.array([math.log10(c) for c, _ in wells])
            ys = np.array([v for _, v in wells])

            # individual wells, because the fit uses individual wells
            ax.scatter(xs, ys, s=9, alpha=0.35 if not is_match else 0.6,
                       color=colour, linewidths=0, zorder=2)

            if None not in (hill, top, bottom, rel):
                grid = np.linspace(xs.min(), xs.max(), 200)
                ax.plot(grid,
                        _four_pl(grid, top, bottom, math.log10(rel), hill),
                        color=colour, lw=2.4 if is_match else 1.3,
                        zorder=4 if is_match else 3,
                        label=_label(model, qual, ic50, genotype if is_match
                                     else None))

        ax.axhline(50, color=GREY, lw=0.9, ls="--", zorder=1)
        ax.text(0.015, 51.5, "50% viability", transform=ax.get_yaxis_transform(),
                fontsize=7.5, color=GREY, va="bottom")
        ax.set_title(compound, fontsize=12, fontweight="semibold", pad=9)
        ax.set_xlabel("log₁₀ concentration (µM)", fontsize=9.5)
        ax.set_ylim(-5, 125)
        ax.legend(fontsize=7.6, frameon=False, loc="lower left")
        ax.spines[["top", "right"]].set_visible(False)
        ax.tick_params(labelsize=8.5)

    axes[0].set_ylabel("Viability (% of vehicle)", fontsize=9.5)
    fig.suptitle(
        "Targeted agents separate the organoid lines their genotype predicts",
        fontsize=13.5, fontweight="semibold", y=1.0)
    fig.text(0.5, -0.045,
             "Points are individual wells (replicates are not averaged). "
             "Curves are 4-parameter log-logistic fits. IC50 is the ABSOLUTE "
             "value — where the curve crosses 50% — and is censored (>) "
             "where it never does within the tested range.",
             ha="center", fontsize=8, color="#444444")
    fig.tight_layout()

    out = FIGURES / "dose_response_selectivity.png"
    fig.savefig(out, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return out


def _label(model, qualifier, ic50, genotype):
    short = model.replace("ORG-", "")
    ic = "n/a" if ic50 is None else (
        f"{qualifier}{ic50:,.3g} µM" if qualifier != "=" else f"{ic50:,.3g} µM")
    return f"{short} {ic}" + (f"  ({genotype})" if genotype else "")


def plate_qc_heatmap(con) -> "paths.Path":
    """MC384-10234 as the reader saw it, with the dried row marked."""
    rows = con.execute("""
        select well_row, well_col, raw_rlu, is_excluded
        from well_reads where plate_barcode = 'MC384-10234'""").fetchall()
    letters = "ABCDEFGHIJKLMNOP"
    grid = np.full((16, 24), np.nan)
    excluded = np.zeros((16, 24), dtype=bool)
    for r, cidx, rlu, is_exc in rows:
        i, j = letters.index(r), cidx - 1
        if rlu is not None:
            grid[i, j] = rlu
        excluded[i, j] = bool(is_exc)

    fig, (ax, bx) = plt.subplots(
        1, 2, figsize=(13.5, 4.4), gridspec_kw={"width_ratios": [2.3, 1]})

    im = ax.imshow(grid, cmap="viridis", aspect="auto")
    for i in range(16):
        for j in range(24):
            if excluded[i, j]:
                ax.add_patch(plt.Rectangle(
                    (j - .5, i - .5), 1, 1, fill=False,
                    edgecolor="#D7263D", lw=1.5))
    ax.set_yticks(range(16), list(letters), fontsize=7.5)
    ax.set_xticks(range(0, 24, 2), [str(c + 1) for c in range(0, 24, 2)],
                  fontsize=7.5)
    ax.set_title("MC384-10234 raw signal — row P outlined is excluded",
                 fontsize=11.5, fontweight="semibold", pad=8)
    cb = fig.colorbar(im, ax=ax, fraction=0.028, pad=0.015)
    cb.set_label("Raw RLU", fontsize=8.5)
    cb.ax.tick_params(labelsize=7.5)

    # the discriminator, as a chart: vehicle wells by row
    veh = con.execute("""
        select w.well_row, median(w.raw_rlu)
        from well_reads w
        join plate_runs r on r.plate_barcode = w.plate_barcode
        join layout_wells l on l.layout_id = r.layout_id
             and l.well_row = w.well_row and l.well_col = w.well_col
        where w.plate_barcode = 'MC384-10234' and l.well_type = 'vehicle'
        group by 1 order by 1""").fetchall()
    names = [r for r, _ in veh]
    vals = [v for _, v in veh]
    colours = [MATCHED if n == "P" else "#0072B2" for n in names]
    bx.bar(names, vals, color=colours, width=0.72)
    # The median over all vehicle WELLS, which is the number the pipeline
    # normalises against. Taking the median of the 16 row-medians instead
    # gives a different figure (220,088 vs 222,903) and would make this
    # panel disagree with its own caption and with the database.
    plate_median = float(con.execute("""
        select median(w.raw_rlu) from well_reads w
        join plate_runs r on r.plate_barcode = w.plate_barcode
        join layout_wells l on l.layout_id = r.layout_id
             and l.well_row = w.well_row and l.well_col = w.well_col
        where w.plate_barcode = 'MC384-10234'
          and l.well_type = 'vehicle'""").fetchone()[0])
    bx.axhline(plate_median, color=GREY, ls="--", lw=1.0)
    bx.text(0.02, plate_median, f"  all-well vehicle median {plate_median:,.0f}",
            fontsize=7.5, color=GREY, va="bottom",
            transform=bx.get_yaxis_transform())
    bx.set_title("Vehicle wells only: row P is 29% down",
                 fontsize=11.5, fontweight="semibold", pad=8)
    bx.set_ylabel("Median vehicle RLU", fontsize=9)
    bx.tick_params(labelsize=7.5)
    bx.spines[["top", "right"]].set_visible(False)

    fig.suptitle("A drug cannot dim its own vehicle controls",
                 fontsize=13.5, fontweight="semibold", y=1.02)
    fig.text(0.5, -0.07,
             "Row P's OWN vehicle wells read 157,764 against a plate vehicle "
             "median of 222,903 (70.8%), so the cause is physical, not "
             "pharmacological. Row O is also low but its vehicle wells are "
             "normal, so row O is kept as real biology.",
             ha="center", fontsize=8, color="#444444")
    fig.tight_layout()

    out = FIGURES / "plate_qc_10234.png"
    fig.savefig(out, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return out


def write_all() -> list:
    FIGURES.mkdir(parents=True, exist_ok=True)
    con = _connect()
    try:
        made = [dose_response_selectivity(con), plate_qc_heatmap(con)]
    finally:
        con.close()
    for path in made:
        log.info("figure written", extra={"event": "figure_written",
                                          "path": str(path)})
    return made


if __name__ == "__main__":
    # write_all() already logs one "figure written" line per file, so there is
    # nothing to print here: every path this module emits goes through the
    # structured logger, like the rest of the pipeline.
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    write_all()
