"""Load the curated tables into a local DuckDB file.

Schema (9 tables; the brief asks for at least 4). Each fact is stored once
and referenced by key, so nothing has to be kept in step by hand:

  models          one row per organoid model            PK model_id
  plate_runs      one row per registered run            PK plate_barcode
  layout_wells    what each well of a layout holds      PK (layout_id,row,col)
  plate_reads     one row per physical read of a plate  PK (plate_barcode,read_time)
  well_reads      one row per well per read             PK (plate_barcode,read_time,row,col)
  plate_qc        one QC verdict per read               PK (plate_barcode,read_time)
  dose_response   one row per model x compound          PK (model_id,compound)
  corrections     every change the pipeline made        append-only
  flags           unresolved caveats needing a human    append-only
  audit_log       manual edits made in the app          append-only

Concentration and compound live in layout_wells, not on every well read, so
a layout correction cannot leave some wells stale. well_reads joins to it on
(layout_id, row, col).
"""

from __future__ import annotations

import logging
import os
from datetime import datetime

import duckdb
import pandas as pd

from pipeline import paths

log = logging.getLogger(__name__)

SCHEMA = """
DROP TABLE IF EXISTS audit_log;
DROP TABLE IF EXISTS flags;
DROP TABLE IF EXISTS corrections;
DROP TABLE IF EXISTS dose_response;
DROP TABLE IF EXISTS plate_qc;
DROP TABLE IF EXISTS well_reads;
DROP TABLE IF EXISTS plate_reads;
DROP TABLE IF EXISTS layout_wells;
DROP TABLE IF EXISTS plate_runs;
DROP TABLE IF EXISTS models;

CREATE TABLE models (
    model_id        VARCHAR PRIMARY KEY,
    tissue          VARCHAR NOT NULL,
    diagnosis       VARCHAR,
    established_on  DATE,
    status          VARCHAR
);

CREATE TABLE plate_runs (
    plate_barcode     VARCHAR PRIMARY KEY,
    model_id          VARCHAR NOT NULL REFERENCES models(model_id),
    layout_id         VARCHAR NOT NULL,
    layout_revision   INTEGER,
    seeded_on         DATE,
    treated_on        DATE,
    read_on           DATE,
    operator          VARCHAR,
    status            VARCHAR NOT NULL,      -- registered | discarded
    comments          VARCHAR,
    source            VARCHAR,               -- where the row came from
    registered_at     TIMESTAMP,
    registered_by     VARCHAR
);

CREATE TABLE layout_wells (
    layout_id         VARCHAR NOT NULL,
    well_row          VARCHAR NOT NULL,
    well_col          INTEGER NOT NULL,
    well_type         VARCHAR NOT NULL,      -- vehicle|positive_control|media_only|treatment
    compound          VARCHAR,
    concentration_um  DOUBLE,
    dose_index        INTEGER,
    block             INTEGER,
    PRIMARY KEY (layout_id, well_row, well_col)
);

CREATE TABLE plate_reads (
    plate_barcode     VARCHAR NOT NULL,
    read_time         TIMESTAMP,
    source_file       VARCHAR NOT NULL,
    chamber_temp_c    DOUBLE,
    protocol          VARCHAR,
    gain              VARCHAR,
    instrument_sn     VARCHAR,
    software_version  VARCHAR,
    rotation_degrees  INTEGER,               -- NULL when no correction applied
    is_superseded     BOOLEAN NOT NULL,
    superseded_reason VARCHAR,
    vehicle_median_rlu DOUBLE,
    kill_median_rlu    DOUBLE,
    PRIMARY KEY (plate_barcode, read_time)
);

CREATE TABLE well_reads (
    plate_barcode     VARCHAR NOT NULL,
    read_time         TIMESTAMP,
    well_row          VARCHAR NOT NULL,
    well_col          INTEGER NOT NULL,
    raw_rlu           DOUBLE,                -- NULL when the reader wrote a token
    token             VARCHAR,
    viability_pct     DOUBLE,
    is_excluded       BOOLEAN NOT NULL,
    exclusion_reason  VARCHAR,
    PRIMARY KEY (plate_barcode, read_time, well_row, well_col)
);

CREATE TABLE plate_qc (
    plate_barcode      VARCHAR NOT NULL,
    read_time          TIMESTAMP,
    rule_version       VARCHAR NOT NULL,
    z_prime            DOUBLE,
    vehicle_mean_rlu   DOUBLE,
    vehicle_cv_pct     DOUBLE,
    kill_mean_rlu      DOUBLE,
    kill_cv_pct        DOUBLE,
    signal_window      DOUBLE,
    pct_unreadable     DOUBLE,
    pct_above_100      DOUBLE,   -- diagnostic only, not a pass/fail rule
    -- Median viability of wells at doses where the drug is inert. Should sit
    -- near 100%; a drift means the vehicle anchor does not represent the plate.
    inert_dose_median_viability_pct DOUBLE,
    -- Cell-free background wells. NULL on a LAYOUT-A plate, which has none:
    -- that means "not measured", not "measured and clean".
    media_only_median_rlu DOUBLE,
    media_only_n       INTEGER,
    media_to_kill_ratio   DOUBLE,
    worst_replicate_gap_pct DOUBLE,
    worst_replicate_compound VARCHAR,
    n_vehicle          INTEGER,
    n_kill             INTEGER,
    n_excluded_wells   INTEGER,
    qc_status          VARCHAR NOT NULL,     -- PASS | FAIL | INDETERMINATE
    qc_reasons         VARCHAR,
    PRIMARY KEY (plate_barcode, read_time)
);

CREATE TABLE dose_response (
    model_id           VARCHAR NOT NULL REFERENCES models(model_id),
    compound           VARCHAR NOT NULL,
    plate_barcodes     VARCHAR NOT NULL,
    n_points           INTEGER,
    n_wells            INTEGER,
    min_conc_um        DOUBLE,
    max_conc_um        DOUBLE,
    -- ABSOLUTE IC50: the concentration at which the fitted curve crosses
    -- 50% of vehicle viability. This is the reported IC50. It is only a
    -- real value when ic50_qualifier = '='; otherwise it holds the range
    -- bound that the true value lies beyond.
    ic50_um            DOUBLE,
    ic50_qualifier     VARCHAR,              -- '=' | '>' | '<' | 'undetermined'
    -- RELATIVE IC50: the fitted curve's inflection point, i.e. halfway
    -- between fit_top_pct and fit_bottom_pct. NOT comparable across drugs
    -- with different efficacy -- a drug that plateaus at 47% viability gets
    -- a flattering relative IC50. Kept for reference and for replotting;
    -- do not rank compounds on it.
    ic50_relative_um   DOUBLE,
    emax_viability_pct DOUBLE,              -- observed median viability at top dose
    -- AUC: trapezoid over log10(concentration) of median viability clipped
    -- to [0,100], divided by the log span, so 0-1 with 1 = no effect.
    -- RANGE-DEPENDENT: it is the mean viability across THAT COMPOUND'S
    -- tested range. Olaparib was tested to 30 uM and osimertinib to 1 uM, so
    -- their AUCs are not on the same footing. Safe for ranking MODELS within
    -- one compound; NOT a cross-compound potency measure.
    auc                DOUBLE,
    -- Fitted 4PL parameters, so any curve can be redrawn without refitting.
    hill_slope         DOUBLE,              -- steepness; positive for a working drug
    fit_top_pct        DOUBLE,              -- upper plateau: viability at LOW dose
    -- Lower plateau: fitted viability at HIGH dose. ONLY meaningful when
    -- plateau_observed is true. Where it is false the wells never reached
    -- this value and the number is extrapolation, not a measurement.
    fit_bottom_pct     DOUBLE,
    plateau_observed   BOOLEAN,
    worst_point_cv_pct DOUBLE,
    -- Replicate wells far from their dose group. Flagged, KEPT in the fit.
    outlier_wells      VARCHAR,
    -- Fold-change in IC50 if the most deviant well were dropped. ~1.0 means
    -- no single well is carrying the result.
    ic50_stability_ratio DOUBLE,
    fit_status         VARCHAR,
    fit_note           VARCHAR,
    qc_status          VARCHAR,
    flags              VARCHAR,          -- open caveats carried from the plates
    PRIMARY KEY (model_id, compound)
);

CREATE TABLE corrections (
    correction_id  INTEGER PRIMARY KEY,
    entity         VARCHAR NOT NULL,
    entity_key     VARCHAR NOT NULL,
    field          VARCHAR NOT NULL,
    old_value      VARCHAR,
    new_value      VARCHAR,
    reason         VARCHAR NOT NULL,
    rule           VARCHAR NOT NULL,
    citation       VARCHAR,
    verification   VARCHAR,
    verified       BOOLEAN NOT NULL,
    logged_at      TIMESTAMP NOT NULL
);

CREATE TABLE flags (
    flag_id               INTEGER PRIMARY KEY,
    plate_barcode         VARCHAR NOT NULL,
    code                  VARCHAR NOT NULL,
    severity              VARCHAR NOT NULL,
    message               VARCHAR NOT NULL,
    citation              VARCHAR,
    verification          VARCHAR,
    requires_confirmation BOOLEAN NOT NULL,
    resolved              BOOLEAN NOT NULL,
    logged_at             TIMESTAMP NOT NULL
);

-- Every manual edit made in the app, mirrored from the append-only ledger at
-- outputs/manual_entries.jsonl on each build. The LEDGER is the durable
-- record -- this file is replaced whole every run, so an audit trail
-- kept only here would vanish on the next rebuild. This table exists so the
-- history is queryable in one SELECT alongside everything else.
--
-- Append-only in the same sense the ledger is: restoring a well appends an
-- `unexclude_well` row rather than deleting the `exclude_well` row, so the
-- history of a well is readable in order and nothing is ever rewritten.
CREATE TABLE audit_log (
    audit_id        INTEGER PRIMARY KEY,
    seq             INTEGER NOT NULL,       -- position in the ledger
    actor           VARCHAR NOT NULL,       -- initials, as signed in the app
    actor_name      VARCHAR,                -- optional fuller name
    action          VARCHAR NOT NULL,       -- exclude_well | unexclude_well | flag_well
                                            -- | unflag_well | register_run
                                            -- | upload_export | withdraw_export
    target          VARCHAR NOT NULL,       -- 'MC384-10234:P13', a barcode, or an upload's stored_as
    plate_barcode   VARCHAR,                -- split out so it joins directly
    well            VARCHAR,                -- NULL for a registration or an upload
    batch_id        VARCHAR,                -- shared by wells excluded/restored in one action
    old_value       VARCHAR,
    new_value       VARCHAR,
    reason          VARCHAR NOT NULL,       -- required at entry; never blank
    occurred_at     TIMESTAMP NOT NULL
);

-- ---------------------------------------------------------------------------
-- Views.
--
-- The base tables are normalised: a compound and its concentration are facts
-- about a LAYOUT POSITION, not about a well read, so they live once in
-- layout_wells rather than being copied onto all 2,688 well rows. That keeps
-- the schema free of duplicated facts, but it means the single most useful
-- question -- "what was in this well, at what dose, and what did it read?"
-- -- needs a three-way join.
--
-- This view answers it directly, so the normalised form costs the reader
-- nothing. It is the analysis-ready, one-row-per-well-per-read table.
-- ---------------------------------------------------------------------------
CREATE VIEW well_results AS
SELECT
    w.plate_barcode,
    w.read_time,
    r.model_id,
    r.layout_id,
    w.well_row,
    w.well_col,
    l.well_type,
    l.compound,
    l.concentration_um,          -- always micromolar; see config/mappings.yaml
    l.dose_index,
    w.raw_rlu,
    w.token,
    w.viability_pct,
    w.is_excluded,
    w.exclusion_reason,
    q.qc_status
FROM well_reads w
JOIN plate_runs r   ON r.plate_barcode = w.plate_barcode
JOIN layout_wells l ON l.layout_id = r.layout_id
                   AND l.well_row  = w.well_row
                   AND l.well_col  = w.well_col
LEFT JOIN plate_qc q ON q.plate_barcode = w.plate_barcode
                    AND q.read_time     = w.read_time;

-- Every open caveat attached to a curve, resolved back to the plate that
-- raised it. dose_response.flags carries the codes for convenience; this is
-- the normalised route to the full message and its evidence.
CREATE VIEW curve_flags AS
SELECT d.model_id, d.compound, f.plate_barcode, f.code, f.severity,
       f.message, f.requires_confirmation
FROM dose_response d
JOIN flags f ON position(f.plate_barcode IN d.plate_barcodes) > 0;

-- Which wells are excluded BY HAND right now, after the ledger's latest-wins
-- replay. audit_log holds the whole history; this resolves it to the state in
-- force, so nobody has to re-derive 'latest event per well' in SQL and get it
-- subtly wrong. A well that was excluded and then restored appears in
-- audit_log twice and here not at all.
CREATE VIEW manual_exclusions_current AS
WITH ranked AS (
    SELECT plate_barcode, well, actor, actor_name, reason, occurred_at, action,
           batch_id,
           ROW_NUMBER() OVER (PARTITION BY plate_barcode, well
                              ORDER BY seq DESC) AS recency
    FROM audit_log
    WHERE action IN ('exclude_well', 'unexclude_well')
)
SELECT plate_barcode, well, actor, actor_name, reason, occurred_at, batch_id
FROM ranked
WHERE recency = 1 AND action = 'exclude_well';

-- Wells flagged by hand right now: doubted, but kept in every calculation.
-- Ranked separately from exclusions, so flagging an excluded well can never
-- hide its exclusion, and clearing a flag can never restore a well.
CREATE VIEW well_flags_current AS
WITH ranked AS (
    SELECT plate_barcode, well, actor, actor_name, reason, occurred_at, action,
           batch_id,
           ROW_NUMBER() OVER (PARTITION BY plate_barcode, well
                              ORDER BY seq DESC) AS recency
    FROM audit_log
    WHERE action IN ('flag_well', 'unflag_well')
)
SELECT plate_barcode, well, actor, actor_name, reason, occurred_at, batch_id
FROM ranked
WHERE recency = 1 AND action = 'flag_well';

-- Uploaded reader exports in force: the latest upload/withdraw event per
-- file, keeping only uploads. Same latest-wins rule as the view above.
CREATE VIEW uploads_current AS
WITH ranked AS (
    SELECT target AS stored_as, new_value AS plates, actor, actor_name,
           reason, occurred_at, action,
           ROW_NUMBER() OVER (PARTITION BY target ORDER BY seq DESC) AS recency
    FROM audit_log
    WHERE action IN ('upload_export', 'withdraw_export')
)
SELECT stored_as, plates, actor, actor_name, reason, occurred_at
FROM ranked
WHERE recency = 1 AND action = 'upload_export';
"""


def _frame(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows)


def _as_timestamp(raw):
    """Ledger timestamps are ISO-8601 strings written by the app."""
    if not raw:
        return datetime.now()
    try:
        return datetime.fromisoformat(str(raw))
    except ValueError:
        return datetime.now()


def load(*, models, runs, layouts, plates, qc_results, curves,
         corrections, flags, replay=None, destination=None) -> dict[str, int]:
    """Create the database file and load every curated table.

    `replay` is the resolved manual-edit ledger. Its events are mirrored into
    audit_log so the audit trail is queryable here, but the ledger file itself
    is the durable record and this function must never write to or delete it:
    this file is replaced whole on every run, and the ledger is what
    survives that. tests/test_manual_edits.py holds that as a contract.
    """
    destination = destination or paths.CURATED_DB
    paths.ensure_output_dirs()
    # Written to a scratch file and swapped in only once complete: if any
    # step fails, the previous database is still there and still whole.
    # Deleting first and writing in place once left the app with a database
    # holding three tables and no plates after a load failed half-way.
    final, destination = destination, destination.with_name(
        destination.name + ".building")
    for leftover in (destination, destination.with_name(destination.name + ".wal")):
        leftover.unlink(missing_ok=True)

    now = datetime.now()
    con = duckdb.connect(str(destination))
    complete = False
    try:
        con.execute(SCHEMA)

        model_rows = [{
            "model_id": m.model_id, "tissue": m.tissue, "diagnosis": m.diagnosis,
            "established_on": m.established_on, "status": m.status,
        } for m in models.values()]

        run_rows = [{
            "plate_barcode": r.plate_barcode, "model_id": r.model_id,
            "layout_id": r.layout_id,
            "layout_revision": layouts[r.layout_id].revision_number,
            "seeded_on": r.seeded.resolved, "treated_on": r.treated.resolved,
            "read_on": r.read.resolved, "operator": r.operator,
            "status": r.status, "comments": r.comments,
            # A run entered in the app says so, and by whom. The run sheet's
            # own rows stay attributed to the pipeline that parsed them.
            "source": (f"app ({r.operator})" if r.source_line == 0
                       else f"run_sheet.csv:{r.source_line}"),
            "registered_at": now,
            "registered_by": r.operator if r.source_line == 0 else "pipeline",
        } for r in runs]

        layout_rows = [{
            "layout_id": w.layout_id, "well_row": w.well_row,
            "well_col": w.well_col, "well_type": w.well_type,
            "compound": w.compound, "concentration_um": w.concentration_um,
            "dose_index": w.dose_index, "block": w.block,
        } for layout in layouts.values() for w in layout.wells.values()]

        read_rows, well_rows = [], []
        for p in plates:
            read_rows.append({
                "plate_barcode": p.plate_barcode,
                "read_time": p.read.read_time,
                "source_file": p.read.source_file,
                "chamber_temp_c": p.read.chamber_temp_c,
                "protocol": p.read.protocol, "gain": p.read.gain,
                "instrument_sn": p.read.instrument_sn,
                "software_version": p.read.software_version,
                "rotation_degrees": p.rotation_degrees,
                "is_superseded": p.is_superseded,
                "superseded_reason": p.superseded_reason,
                "vehicle_median_rlu": p.vehicle_median,
                "kill_median_rlu": p.kill_median,
            })
            for w in p.wells:
                well_rows.append({
                    "plate_barcode": p.plate_barcode,
                    "read_time": p.read.read_time,
                    "well_row": w.well_row, "well_col": w.well_col,
                    "raw_rlu": w.raw_rlu, "token": w.token,
                    "viability_pct": w.viability_pct,
                    "is_excluded": w.is_excluded,
                    "exclusion_reason": w.exclusion_reason,
                })

        qc_rows = [{
            "plate_barcode": p.plate_barcode, "read_time": p.read.read_time,
            "rule_version": q.rule_version, "z_prime": q.z_prime,
            "vehicle_mean_rlu": q.vehicle_mean_rlu,
            "vehicle_cv_pct": q.vehicle_cv_pct,
            "kill_mean_rlu": q.kill_mean_rlu, "kill_cv_pct": q.kill_cv_pct,
            "signal_window": q.signal_window,
            "pct_unreadable": q.pct_unreadable,
            "pct_above_100": q.pct_above_100,
            "inert_dose_median_viability_pct": q.inert_dose_median_viability_pct,
            "media_only_median_rlu": q.media_only_median_rlu,
            "media_only_n": q.media_only_n,
            "media_to_kill_ratio": q.media_to_kill_ratio,
            "worst_replicate_gap_pct": q.worst_replicate_gap_pct,
            "worst_replicate_compound": q.worst_replicate_compound,
            "n_vehicle": q.n_vehicle, "n_kill": q.n_kill,
            "n_excluded_wells": q.n_excluded_wells,
            "qc_status": q.qc_status, "qc_reasons": " | ".join(q.qc_reasons),
        } for p, q in qc_results]

        curve_rows = [{
            "model_id": c.model_id, "compound": c.compound,
            "plate_barcodes": ",".join(c.plate_barcodes),
            "n_points": c.n_points, "n_wells": c.n_wells,
            "min_conc_um": c.min_conc_um, "max_conc_um": c.max_conc_um,
            "ic50_um": c.ic50_um, "ic50_qualifier": c.ic50_qualifier,
            "ic50_relative_um": c.ic50_relative_um,
            "emax_viability_pct": c.emax_viability_pct, "auc": c.auc,
            "hill_slope": c.hill_slope,
            "fit_top_pct": c.fit_top, "fit_bottom_pct": c.fit_bottom,
            "plateau_observed": c.plateau_observed,
            "worst_point_cv_pct": c.worst_point_cv_pct,
            "outlier_wells": ",".join(c.outlier_wells),
            "ic50_stability_ratio": c.ic50_stability_ratio,
            "fit_status": c.fit_status,
            "fit_note": c.fit_note, "qc_status": c.qc_status,
            "flags": ",".join(c.flags),
        } for c in curves]

        correction_rows = [{
            "correction_id": i, "entity": c.entity, "entity_key": c.entity_key,
            "field": c.field, "old_value": c.old_value, "new_value": c.new_value,
            "reason": c.reason, "rule": c.rule, "citation": c.citation,
            "verification": c.verification, "verified": c.verified,
            "logged_at": now,
        } for i, c in enumerate(corrections, start=1)]

        flag_rows = [{
            "flag_id": i, "plate_barcode": f.plate_barcode, "code": f.code,
            "severity": f.severity, "message": f.message, "citation": f.citation,
            "verification": f.verification,
            "requires_confirmation": f.requires_confirmation,
            "resolved": f.resolved, "logged_at": now,
        } for i, f in enumerate(flags, start=1)]

        # The ledger, mirrored. Built from the SAME replay the pipeline used
        # to apply the edits, so the audit trail cannot describe one thing
        # while the results reflect another.
        audit_rows = []
        for i, event in enumerate(
                (replay.events if replay else []), start=1):
            kind = event.get("event", "")
            plate = event.get("plate_barcode")
            well = event.get("well")
            excluding = kind == "exclude_well"
            if kind in ("upload_export", "withdraw_export"):
                # An upload names a file, not a plate: one export can hold
                # several plates. The plates go in new_value as a readable
                # list; target is the stored path, which is unique.
                target = str(event.get("stored_as"))
                old_value = None
                new_value = ",".join(event.get("plates") or []) \
                    if kind == "upload_export" else "withdrawn"
            elif kind in ("flag_well", "unflag_well"):
                target = f"{plate}:{well}"
                old_value = None
                new_value = "flagged" if kind == "flag_well" else "unflagged"
            elif well:
                target = f"{plate}:{well}"
                old_value = "False" if excluding else "True"
                new_value = "True" if excluding else "False"
            else:
                target, old_value, new_value = str(plate), None, "registered"
            audit_rows.append({
                "audit_id": i, "seq": event.get("seq", i),
                "actor": event.get("operator", "?"),
                "actor_name": event.get("operator_name") or None,
                "action": kind, "target": target,
                "plate_barcode": plate, "well": well,
                "batch_id": event.get("batch_id") or None,
                "old_value": old_value, "new_value": new_value,
                "reason": event.get("reason", ""),
                "occurred_at": _as_timestamp(event.get("ts")),
            })

        counts = {}
        offered = 0
        for table, rows in [
            ("models", model_rows), ("plate_runs", run_rows),
            ("layout_wells", layout_rows), ("plate_reads", read_rows),
            ("well_reads", well_rows), ("plate_qc", qc_rows),
            ("dose_response", curve_rows), ("corrections", correction_rows),
            ("flags", flag_rows), ("audit_log", audit_rows),
        ]:
            offered += len(rows)
            if rows:
                frame = _frame(rows)                      # noqa: F841 (used by DuckDB)
                # Insert BY NAME, never positionally. `SELECT *` would line
                # the frame up with the table by position, so adding a column
                # to one and not the other, or adding it in a different place,
                # silently shifts every later value into the wrong column --
                # and only fails loudly when two adjacent types happen to be
                # incompatible. Naming the columns turns that into an error.
                declared = [r[0] for r in con.execute(
                    f"SELECT column_name FROM information_schema.columns "
                    f"WHERE table_name = '{table}' "
                    f"ORDER BY ordinal_position").fetchall()]
                supplied = list(frame.columns)
                missing, extra = set(declared) - set(supplied), set(supplied) - set(declared)
                if missing or extra:
                    raise ValueError(
                        f"{table}: column mismatch between the schema and the "
                        f"rows built for it. Missing from rows: "
                        f"{sorted(missing) or 'none'}; not in schema: "
                        f"{sorted(extra) or 'none'}")
                cols = ", ".join(f'"{c}"' for c in declared)
                con.execute(
                    f"INSERT INTO {table} ({cols}) SELECT {cols} FROM frame")
            counts[table] = len(rows)
            log.info("loaded table", extra={"table": table, "rows": len(rows)})

        # Column comments travel with the file, so a scientist who opens the
        # database without the README still meets the caveats at the point of
        # use -- which is where they matter.
        for target, text in [
            ("dose_response.auc",
             "Trapezoid over log10(concentration), normalised to the tested "
             "range: 0-1, 1 = no effect. RANGE-DEPENDENT -- comparable across "
             "models within one compound, NOT across compounds with different "
             "tested ranges (olaparib to 30 uM vs osimertinib to 1 uM)."),
            ("dose_response.ic50_um",
             "ABSOLUTE IC50: where the fitted curve crosses 50% of vehicle. "
             "Only a measurement when ic50_qualifier = '='; otherwise it holds "
             "the range bound the true value lies beyond."),
            ("dose_response.ic50_relative_um",
             "Curve inflection point. NOT the reported IC50 and NOT comparable "
             "across drugs of differing efficacy -- do not rank compounds on it."),
            ("dose_response.fit_bottom_pct",
             "Fitted lower plateau. Meaningful ONLY where plateau_observed is "
             "true; elsewhere the wells never reached it and it is extrapolation."),
            ("dose_response.emax_viability_pct",
             "OBSERVED median viability at the top dose. Unlike fit_bottom_pct "
             "this is always a measurement."),
        ]:
            escaped = text.replace("'", "''")   # SQL string literal escape
            con.execute(f"COMMENT ON COLUMN {target} IS '{escaped}'")

        con.execute("CHECKPOINT")
        complete = True
    finally:
        con.close()
        if not complete:
            destination.unlink(missing_ok=True)
    os.replace(destination, final)
    destination = final

    log.info("database written",
             extra={"path": str(destination), "tables": len(counts),
                    "total_rows": sum(counts.values())})
    log.info("stage complete", extra={
        "stage": "load", "rows_in": offered,
        "rows_out": sum(counts.values()), "tables_out": len(counts)})
    return counts
