"""Read layer for the app: short-lived DuckDB connections, cached frames.

WHY CONNECTIONS ARE NEVER HELD OPEN
-----------------------------------
`database.load()` replaces outputs/organoid.duckdb with a new file on every
rebuild, and the app triggers rebuilds itself. A connection held across one
would either block the rebuild or go stale and serve numbers that no longer
exist. So every read opens, reads into a DataFrame, and closes.

Caching is keyed on a version counter the app bumps after each rebuild. That
matters more than speed: Streamlit re-runs the whole script on every click, so
without invalidation the app would happily show a technician the results from
before their own edit -- a silent change, which is the one thing the app must
never do.
"""

from __future__ import annotations

import duckdb
import pandas as pd
import streamlit as st

from pipeline import paths


def exists() -> bool:
    return paths.CURATED_DB.exists()


def _query(sql: str, params: list | None = None) -> pd.DataFrame:
    con = duckdb.connect(str(paths.CURATED_DB), read_only=True)
    try:
        return con.execute(sql, params or []).fetch_df()
    finally:
        con.close()


# `version` is unused inside each function on purpose: it is part of the cache
# key, so bumping it after a rebuild invalidates every cached read at once.

@st.cache_data(show_spinner=False)
def runs(version: int) -> pd.DataFrame:
    return _query("""
        SELECT r.plate_barcode, r.model_id, m.tissue, m.diagnosis,
               r.layout_id, r.layout_revision, r.seeded_on, r.treated_on,
               r.read_on, r.operator, r.status, r.registered_by, r.source,
               r.comments
        FROM plate_runs r
        LEFT JOIN models m ON m.model_id = r.model_id
        ORDER BY r.plate_barcode
    """)


@st.cache_data(show_spinner=False)
def qc(version: int) -> pd.DataFrame:
    return _query("""
        SELECT q.plate_barcode, r.model_id, q.read_time, q.qc_status,
               q.z_prime, q.vehicle_cv_pct, q.kill_cv_pct,
               q.signal_window, q.n_vehicle, q.n_kill, q.n_excluded_wells,
               q.worst_replicate_gap_pct, q.rule_version, q.qc_reasons
        FROM plate_qc q
        LEFT JOIN plate_runs r ON r.plate_barcode = q.plate_barcode
        ORDER BY q.plate_barcode, q.read_time
    """)


@st.cache_data(show_spinner=False)
def results(version: int) -> pd.DataFrame:
    return _query("""
        SELECT model_id, compound, ic50_um, ic50_qualifier, ic50_relative_um,
               emax_viability_pct, auc, hill_slope, fit_top_pct,
               fit_bottom_pct, plateau_observed, fit_status, fit_note,
               qc_status, n_points, n_wells, min_conc_um, max_conc_um,
               outlier_wells, ic50_stability_ratio, flags, plate_barcodes
        FROM dose_response
        ORDER BY model_id, compound
    """)


@st.cache_data(show_spinner=False)
def wells(version: int, plate_barcode: str, read_time=None) -> pd.DataFrame:
    """Every well of one plate read, including excluded ones.

    Excluded wells are returned, never filtered out. The app draws them and
    marks them; dropping them here would make a silent exclusion invisible at
    the one place a scientist would look for it.
    """
    # Reads through well_results, not well_reads: compound and concentration
    # are facts about a LAYOUT POSITION and live in layout_wells, so the view
    # is the join that puts them back together. Querying well_reads directly
    # would mean re-deriving that join here, and getting it wrong.
    # flag_reason comes from the hand-flag view: a flagged well is doubted
    # but still in every calculation, so it is marked rather than hidden.
    sql = """
        SELECT w.well_row, w.well_col, w.well_row || w.well_col AS well,
               w.well_type, w.compound, w.concentration_um, w.raw_rlu,
               w.token, w.viability_pct, w.is_excluded, w.exclusion_reason,
               f.reason AS flag_reason
        FROM well_results w
        LEFT JOIN well_flags_current f
               ON f.plate_barcode = w.plate_barcode
              AND f.well = w.well_row || w.well_col
        WHERE w.plate_barcode = ?
    """
    params: list = [plate_barcode]
    if read_time is not None:
        sql += " AND w.read_time = ?"
        params.append(read_time)
    return _query(sql + " ORDER BY w.well_row, w.well_col", params)


@st.cache_data(show_spinner=False)
def curve_wells(version: int, model_id: str, compound: str) -> pd.DataFrame:
    """The individual wells behind one curve, excluded ones included."""
    return _query("""
        SELECT w.plate_barcode, w.well_row || w.well_col AS well,
               w.concentration_um, w.viability_pct, w.is_excluded,
               w.exclusion_reason, f.reason AS flag_reason
        FROM well_results w
        LEFT JOIN well_flags_current f
               ON f.plate_barcode = w.plate_barcode
              AND f.well = w.well_row || w.well_col
        WHERE w.model_id = ? AND w.compound = ?
          AND w.well_type = 'treatment' AND w.concentration_um IS NOT NULL
          AND w.viability_pct IS NOT NULL
        ORDER BY w.concentration_um
    """, [model_id, compound])


@st.cache_data(show_spinner=False)
def audit(version: int) -> pd.DataFrame:
    return _query("""
        SELECT seq, occurred_at, actor, actor_name, action, target,
               plate_barcode, well, old_value, new_value, reason
        FROM audit_log ORDER BY seq DESC
    """)


@st.cache_data(show_spinner=False)
def current_manual_exclusions(version: int) -> pd.DataFrame:
    return _query("SELECT * FROM manual_exclusions_current "
                  "ORDER BY plate_barcode, well")


@st.cache_data(show_spinner=False)
def edited_curves(version: int) -> dict:
    """Which model x compound curves contain a hand-excluded well.

    Resolved from the current-state view, so a well that was excluded and
    later restored does not leave a curve permanently labelled. Returns a
    lookup keyed on (model_id, compound) for the results table and the CSV.
    """
    # A CONTROL well belongs to no single compound, but excluding one moves
    # the plate's 100% or 0% anchor and therefore shifts EVERY curve on that
    # plate. Matching only on compound would leave those curves unmarked --
    # the same blind spot the preview was designed to avoid.
    frame = _query("""
        SELECT d.model_id, d.compound,
               count(*) AS n_wells,
               string_agg(DISTINCT m.actor, ', ') AS actors,
               bool_or(w.well_type <> 'treatment') AS includes_control
        FROM dose_response d
        JOIN manual_exclusions_current m
          ON position(m.plate_barcode IN d.plate_barcodes) > 0
        JOIN well_results w
          ON w.plate_barcode = m.plate_barcode
         AND w.well_row || w.well_col = m.well
        WHERE w.well_type <> 'treatment'       -- control: moves every curve
           OR w.compound = d.compound          -- treatment: only its own
        GROUP BY d.model_id, d.compound
    """)
    return {(r["model_id"], r["compound"]):
            {"n_wells": int(r["n_wells"]), "actors": r["actors"],
             "includes_control": bool(r["includes_control"])}
            for r in frame.to_dict("records")}


@st.cache_data(show_spinner=False)
def compound_across_models(version: int, compound: str) -> pd.DataFrame:
    """One compound against every model it was tested on."""
    return _query("""
        SELECT d.model_id, m.tissue, m.diagnosis, d.ic50_um, d.ic50_qualifier,
               d.emax_viability_pct, d.auc, d.fit_status, d.qc_status,
               d.fit_top_pct, d.fit_bottom_pct, d.ic50_relative_um,
               d.hill_slope, d.plateau_observed, d.min_conc_um, d.max_conc_um,
               d.flags, d.fit_note
        FROM dose_response d
        LEFT JOIN models m ON m.model_id = d.model_id
        WHERE d.compound = ?
        ORDER BY d.model_id
    """, [compound])


@st.cache_data(show_spinner=False)
def flags(version: int) -> pd.DataFrame:
    return _query("""
        SELECT plate_barcode, code, severity, message, citation,
               verification, requires_confirmation, resolved
        FROM flags ORDER BY
          CASE severity WHEN 'blocker' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END,
          plate_barcode
    """)


@st.cache_data(show_spinner=False)
def corrections(version: int) -> pd.DataFrame:
    return _query("""
        SELECT entity, entity_key, field, old_value, new_value, rule,
               reason, citation, verification, verified
        FROM corrections ORDER BY rule, entity_key
    """)


@st.cache_data(show_spinner=False)
def models(version: int) -> pd.DataFrame:
    return _query("SELECT model_id, tissue, diagnosis, established_on, status "
                  "FROM models ORDER BY model_id")


@st.cache_data(show_spinner=False)
def layouts(version: int) -> pd.DataFrame:
    return _query("SELECT DISTINCT layout_id FROM layout_wells "
                  "ORDER BY layout_id")


@st.cache_data(show_spinner=False)
def plates_with_data(version: int) -> list[str]:
    frame = _query("SELECT DISTINCT plate_barcode FROM well_reads "
                   "ORDER BY plate_barcode")
    return frame["plate_barcode"].tolist()


@st.cache_data(show_spinner=False)
def loaded_reads(version: int) -> list[tuple[str, str]]:
    """Every (plate, read time) in the database, as the upload check needs it."""
    frame = _query("SELECT plate_barcode, read_time FROM plate_reads")
    return [(r["plate_barcode"], str(r["read_time"]))
            for r in frame.to_dict("records")]


@st.cache_data(show_spinner=False)
def current_uploads(version: int) -> pd.DataFrame:
    return _query("SELECT * FROM uploads_current ORDER BY occurred_at DESC")


@st.cache_data(show_spinner=False)
def current_read_time(version: int, plate_barcode: str):
    """The read of a plate that counts (not superseded), or None.

    A plate read twice has two sets of wells. Picking wells to exclude from
    both would list every position twice, with two different viabilities.
    """
    frame = _query("SELECT read_time FROM plate_reads "
                   "WHERE plate_barcode = ? AND NOT is_superseded", [plate_barcode])
    if frame.empty:
        return None
    return frame["read_time"].iloc[0].to_pydatetime()


@st.cache_data(show_spinner=False)
def current_flags(version: int) -> pd.DataFrame:
    return _query("SELECT * FROM well_flags_current "
                  "ORDER BY plate_barcode, well")
