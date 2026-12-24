"""Independent re-derivation of q1-q4, written from DECISIONS.md, not from the SQL.

Why this exists
---------------
Matching row counts prove nothing. The only check worth running is a second
implementation built from the same *decisions* by a different route, compared
cell by cell -- so that a shared misreading of the data is the only way both
can be wrong together.

Deliberately different mechanics from sql/q1-q4:
  * pandas groupby/sort_values instead of ROW_NUMBER() window functions
  * numpy.linalg.lstsq instead of DuckDB's COVAR_POP/VAR_POP for the
    reference curve that arbitrates the conflicting row (S4)
  * Python set algebra instead of SQL anti-joins for the registry filter (S2)

Run:  docker compose run --rm --entrypoint python pipeline sql/crosscheck.py
Exits non-zero if any comparison fails.
"""
from __future__ import annotations

import sys

import duckdb
import numpy as np
import pandas as pd

from pipeline import paths

FAILURES: list[str] = []
CHECKS = 0


def check(label: str, got, want) -> None:
    global CHECKS
    CHECKS += 1
    if got != want:
        FAILURES.append(f"{label}: mine={got!r} theirs={want!r}")


# ---------------------------------------------------------------------------
# Load, and apply the decisions that come before any question (S1, S2, S3, S5)
# ---------------------------------------------------------------------------

def current_results(con) -> pd.DataFrame:
    dr = con.execute("SELECT * FROM drug_response").df()
    registry = con.execute("SELECT * FROM models").df()

    # S1: normalise identifiers before anything joins or groups on them.
    dr["model_id"] = dr["model_id"].str.strip().str.upper()
    dr["compound"] = dr["compound"].str.strip().str.lower()
    registry["model_id"] = registry["model_id"].str.strip().str.upper()

    # S2: only registered models count. Set algebra, not an anti-join.
    known = set(registry["model_id"])
    dr = dr[dr["model_id"].isin(known)].copy()

    # S3: rows stored twice are indistinguishable; collapse before ranking.
    dr = dr.drop_duplicates()

    # S5: an impossible value is nulled, the row and its valid fields kept.
    dr.loc[dr["ic50_um"] < 0, "ic50_um"] = np.nan

    # S4: within one release two rows can disagree. Arbitrate on a reference
    # curve of AUC against log10(IC50), fitted per compound on rows that are
    # not themselves suspect, and keep the row the curve predicts.
    grain = ["model_id", "compound", "release_id"]
    sizes = dr.groupby(grain).size()
    suspect = set(sizes[sizes > 1].index)
    clean = dr[~dr.set_index(grain).index.isin(suspect)]

    keep_index = []
    for key, pair in dr[dr.set_index(grain).index.isin(suspect)].groupby(grain):
        compound = key[1]
        fit_rows = clean[(clean["compound"] == compound)
                         & (~clean["ic50_censored"])
                         & clean["ic50_um"].notna()
                         & (clean["ic50_um"] > 0)]
        x = np.log10(fit_rows["ic50_um"].to_numpy(dtype=float))
        y = fit_rows["auc"].to_numpy(dtype=float)
        design = np.vstack([x, np.ones_like(x)]).T
        slope, intercept = np.linalg.lstsq(design, y, rcond=None)[0]
        predicted = slope * np.log10(pair["ic50_um"].astype(float)) + intercept
        keep_index.append((pair["auc"].astype(float) - predicted).abs().idxmin())

    dr = pd.concat([clean, dr.loc[keep_index]])

    # "Current" = the latest release by released_at. Ordering by release_id
    # would be a string sort; it happens to agree here and would not always.
    dr = dr.sort_values("released_at")
    current = dr.groupby(["model_id", "compound"], as_index=False).tail(1)
    return current.sort_values(["model_id", "compound"]).reset_index(drop=True)


# ---------------------------------------------------------------------------
# q1
# ---------------------------------------------------------------------------

def check_q1(mine: pd.DataFrame) -> None:
    theirs = pd.read_csv(paths.SQL_OUTPUTS / "q1.csv")
    check("q1 row count", len(mine), len(theirs))

    theirs_key = theirs.set_index(["model_id", "compound"]).sort_index()
    mine_key = mine.set_index(["model_id", "compound"]).sort_index()
    check("q1 keys", list(mine_key.index), list(theirs_key.index))

    for column in ("auc", "ic50_um", "ic50_censored", "release_id"):
        a = mine_key[column]
        b = theirs_key[column]
        if column in ("auc", "ic50_um"):
            same = bool(np.allclose(a.astype(float), b.astype(float),
                                    rtol=1e-9, equal_nan=True))
        else:
            same = list(a.astype(str)) == list(b.astype(str))
        check(f"q1 column {column}", same, True)


# ---------------------------------------------------------------------------
# q2  (S6: the tissue median is over every registered model of that tissue)
# ---------------------------------------------------------------------------

def check_q2(con, current: pd.DataFrame) -> None:
    variants = con.execute("SELECT * FROM variants").df()
    registry = con.execute("SELECT model_id, tissue FROM models").df()
    variants["model_id"] = variants["model_id"].str.strip().str.upper()
    registry["model_id"] = registry["model_id"].str.strip().str.upper()

    # One mutation, several notations: 'G12C', 'p.G12C' and 'p.Gly12Cys' are
    # the same amino-acid change and must fold to one call per model.
    protein = (variants["protein_change"].str.strip().str.upper()
               .str.replace("^P\\.", "", regex=True)
               .str.replace("GLY12CYS", "G12C", regex=False))
    g12c = variants[(variants["gene"].str.strip().str.upper() == "KRAS")
                    & (protein == "G12C")]
    per_model = g12c.groupby("model_id")["vaf"].agg(["max", "size"])
    carriers = per_model[per_model["max"] >= 0.10]

    sot = current[current["compound"] == "sotorasib"].set_index("model_id")
    tissue = registry.set_index("model_id")["tissue"]
    sot_tissue = tissue.reindex(sot.index)
    medians = sot["auc"].groupby(sot_tissue).median()
    counts = sot["auc"].groupby(sot_tissue).size()

    theirs = pd.read_csv(paths.SQL_OUTPUTS / "q2.csv").set_index("model_id").sort_index()
    check("q2 carrier set", sorted(carriers.index), sorted(theirs.index))

    for model in sorted(carriers.index):
        row = theirs.loc[model]
        t = tissue[model]
        check(f"q2 {model} max_vaf", round(float(carriers.loc[model, "max"]), 6),
              round(float(row["max_vaf"]), 6))
        check(f"q2 {model} n_calls", int(carriers.loc[model, "size"]),
              int(row["n_g12c_calls"]))
        check(f"q2 {model} tissue", t, row["tissue"])
        check(f"q2 {model} auc", round(float(sot.loc[model, "auc"]), 6),
              round(float(row["sotorasib_auc"]), 6))
        check(f"q2 {model} tissue_median", round(float(medians[t]), 6),
              round(float(row["tissue_median_auc"]), 6))
        check(f"q2 {model} n_in_tissue", int(counts[t]), int(row["n_models_in_tissue"]))
        check(f"q2 {model} below", bool(sot.loc[model, "auc"] < medians[t]),
              bool(row["below_tissue_median"]))


# ---------------------------------------------------------------------------
# q3  (S7: tested and censored both come from the model's current record)
# ---------------------------------------------------------------------------

def check_q3(current: pd.DataFrame) -> None:
    theirs = pd.read_csv(paths.SQL_OUTPUTS / "q3.csv").set_index("compound").sort_index()
    grouped = current.groupby("compound")
    check("q3 compounds", sorted(grouped.groups), sorted(theirs.index))

    for compound, rows in grouped:
        row = theirs.loc[compound]
        check(f"q3 {compound} n_tested", int(rows["model_id"].nunique()),
              int(row["n_models_tested"]))
        check(f"q3 {compound} n_censored", int(rows["ic50_censored"].sum()),
              int(row["n_models_ic50_censored"]))
        check(f"q3 {compound} median_auc", round(float(rows["auc"].median()), 6),
              round(float(row["median_auc"]), 6))


# ---------------------------------------------------------------------------
# q4  (S8: rules over the schema, so the counts are re-derivable)
# ---------------------------------------------------------------------------

def check_q4(con) -> None:
    theirs = pd.read_csv(paths.SQL_OUTPUTS / "q4.csv")
    counts = theirs["check_name"].value_counts().to_dict()

    # Duplicates, recounted at each table's stated grain -- including the
    # tables that come back clean, which is the part that makes them rules.
    grains = {
        "drug_response": ["model_id", "compound", "release_id"],
        "variants": ["model_id", "gene", "protein_change"],
        "copy_number": ["model_id", "gene"],
        "expression": ["model_id", "gene"],
        "models": ["model_id"],
        "patients": ["patient_id"],
    }
    exact = conflicting = 0
    for table, grain in grains.items():
        frame = con.execute(f"SELECT * FROM {table}").df()
        for key in grain:
            frame[key] = frame[key].astype(str).str.strip().str.upper()
        for _, group in frame.groupby(grain):
            if len(group) < 2:
                continue
            if len(group.drop_duplicates()) == 1:
                exact += 1
            else:
                conflicting += 1
    check("q4 duplicate_exact", exact, counts.get("duplicate_exact", 0))
    check("q4 duplicate_conflicting", conflicting, counts.get("duplicate_conflicting", 0))

    # Orphans: a result whose model is not in the registry.
    known = {m.strip().upper() for m, in con.execute("SELECT model_id FROM models").fetchall()}
    seen = {m.strip().upper() for m, in con.execute("SELECT DISTINCT model_id FROM drug_response").fetchall()}
    check("q4 orphan_model_id", len(seen - known), counts.get("orphan_model_id", 0))

    # Identifiers that are not already canonical. Swept across every table
    # that carries one, not just the table where a case problem was known --
    # the first draft of this check looked only at drug_response and so
    # under-counted by one. A rule has to run everywhere the column exists.
    noncanonical = 0
    for table in ("drug_response", "variants", "copy_number", "expression", "models"):
        noncanonical += len(con.execute(
            f"SELECT DISTINCT model_id FROM {table} "
            "WHERE model_id <> upper(trim(model_id))").fetchall())
    noncanonical += len(con.execute(
        "SELECT DISTINCT patient_id FROM patients "
        "WHERE patient_id <> upper(trim(patient_id))").fetchall())
    check("q4 noncanonical_model_id", noncanonical,
          counts.get("noncanonical_model_id", 0))

    # Every finding carries a severity and a statement of whether q1-q3 handle it.
    check("q4 rows with a severity", int(theirs["severity"].notna().all()), 1)
    check("q4 rows saying if handled", int(theirs["handled_in_queries"].notna().all()), 1)


def main() -> int:
    con = duckdb.connect(str(paths.GENOMICS_DB), read_only=True)
    try:
        current = current_results(con)
        check_q1(current)
        check_q2(con, current)
        check_q3(current)
        check_q4(con)
    finally:
        con.close()

    if FAILURES:
        print(f"{len(FAILURES)} of {CHECKS} checks FAILED")
        for line in FAILURES:
            print(f"  {line}")
        return 1
    print(f"{CHECKS} checks, 0 failures - the SQL and this reimplementation agree")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
