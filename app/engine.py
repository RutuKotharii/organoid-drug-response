"""Preview and commit: the only two ways the app changes anything.

PREVIEW runs the real pipeline with a candidate edit applied and throws the
result away, so the analyst sees what their edit does to IC50, Emax, AUC and
plate QC BEFORE anything is recorded. COMMIT appends to the ledger and
rebuilds.

Both call `pipeline.run.build()`. The app contains no normalization, no QC
arithmetic and no curve fitting of its own -- which is what makes the preview
trustworthy: it is not an estimate of what the rebuild will do, it is the
rebuild, run early and discarded.

A vehicle well is the case that justifies all of this. Excluding one moves the
plate's 100% anchor, so it shifts EVERY curve on that plate, not just one. A
preview that reasoned about "the affected curve" would report no change at
all. This one compares the whole result set and reports whatever actually
moved.
"""

from __future__ import annotations

import logging
import shutil
import tempfile
from pathlib import Path

from pipeline import database, ledger, logging_setup, paths, run

log = logging.getLogger("app.engine")
_configured = False


def _ensure_logging() -> None:
    global _configured
    if not _configured:
        # Append, not overwrite: opening the app must not wipe the log of
        # the last pipeline run. Real builds below start a fresh file.
        logging_setup.configure(level=logging.INFO, file_mode="a")
        _configured = True


def preview_context():
    """Everything a preview does -- parsing an upload, two builds -- is
    hypothetical, so its log lines are dropped (see logging_setup)."""
    _ensure_logging()
    return logging_setup.run_context("preview")


def build(extra_exclusions=None, extra_upload_events=None, staged_files=None):
    """A preview build: computed, compared, thrown away."""
    with preview_context():
        built = run.build(extra_exclusions=extra_exclusions,
                          extra_upload_events=extra_upload_events,
                          staged_files=staged_files)
        candidates = list(extra_exclusions or []) + list(extra_upload_events or [])
        if candidates:
            log.info("preview computed; nothing applied", extra={
                "preview_summary": True, "event": "preview",
                "edits": len(candidates),
                "kinds": sorted({c.get("event", "?") for c in candidates}),
                "plates": sorted({p for c in candidates
                                  for p in ([c["plate_barcode"]]
                                            if c.get("plate_barcode")
                                            else c.get("plates", []))}),
                "operator": candidates[0].get("operator")})
    return built


def commit(built) -> dict:
    """Write a built result set to the curated database."""
    return database.load(
        models=built.models, runs=built.runs, layouts=built.layouts,
        plates=built.plates, qc_results=built.qc_results,
        curves=built.curves, corrections=built.corrections,
        flags=built.flags, replay=built.replay,
    )


class NotRecorded(Exception):
    """The edit failed its practice run. Nothing was written anywhere."""


class RecordedNotBuilt(Exception):
    """The edit is recorded but the rebuild after it failed; the previous
    database is still in place."""


def save_upload(stored_as: str, content: bytes) -> None:
    """Write the file before the ledger names it, never after.

    If the write fails nothing is recorded. If the ledger write then fails,
    the file sits unreferenced, and the pipeline ignores any file the ledger
    does not name.
    """
    destination = paths.UPLOADS / stored_as
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if destination.read_bytes() == content:
            return          # re-uploading a withdrawn file: same bytes, kept
        raise RuntimeError(f"{stored_as} already exists with other content")
    destination.write_bytes(content)


def practice(events: list[dict], save: tuple | None = None) -> None:
    """Do everything recording these events would do -- replay, build, write
    a database -- against scratch copies, and raise if any of it fails.

    Validation catches the problems someone thought of. This catches the
    rest: an edit that would break the next rebuild is refused before it is
    in the ledger, where it would be replayed, and fail, on every rebuild
    after it.
    """
    with preview_context(), tempfile.TemporaryDirectory() as tmp:
        scratch = Path(tmp)
        scratch_ledger = scratch / "ledger.jsonl"
        if paths.MANUAL_LEDGER.exists():
            shutil.copyfile(paths.MANUAL_LEDGER, scratch_ledger)
        for event in events:
            ledger.append(event, path=scratch_ledger)
        staged = {}
        if save:
            stored_as, content = save
            staged[stored_as] = scratch / "staged_upload"
            staged[stored_as].write_bytes(content)
        built = run.build(ledger_path=scratch_ledger, staged_files=staged)
        database.load(
            models=built.models, runs=built.runs, layouts=built.layouts,
            plates=built.plates, qc_results=built.qc_results,
            curves=built.curves, corrections=built.corrections,
            flags=built.flags, replay=built.replay,
            destination=scratch / "practice.duckdb")


def apply(events: list[dict], save: tuple | None = None) -> None:
    """Record an edit and rebuild -- only if a practice run of exactly that
    succeeds first.

    Raises NotRecorded if the practice failed (nothing written), or
    RecordedNotBuilt if the real rebuild failed afterwards (the edit is in
    the ledger, the previous database is untouched).
    """
    try:
        practice(events, save)
    except Exception as exc:
        log.exception("edit refused: practice run failed",
                      extra={"event": "edit_refused", "error": str(exc)})
        raise NotRecorded(str(exc)) from exc
    if save:
        save_upload(*save)
    for event in events:
        ledger.append(event)
    try:
        rebuild()
    except Exception as exc:
        log.exception("rebuild after edit failed",
                      extra={"event": "rebuild_failed", "error": str(exc)})
        raise RecordedNotBuilt(str(exc)) from exc


def rebuild() -> dict:
    """Full pipeline, written to the database. What the CLI does.

    A real build, so it starts the log afresh: afterwards the log describes
    the database as it now stands, exactly as after `docker compose run
    pipeline`.
    """
    _ensure_logging()
    logging_setup.start_new_log()
    with logging_setup.run_context("app_rebuild"):
        log.info("pipeline started", extra={"stage": "start"})
        return commit(run.build())


def _curve_values(built) -> dict:
    out = {}
    for curve in built.curves:
        out[(curve.model_id, curve.compound)] = {
            "ic50_um": curve.ic50_um,
            "ic50_qualifier": curve.ic50_qualifier,
            "emax": curve.emax_viability_pct,
            "auc": curve.auc,
            "status": curve.fit_status,
        }
    return out


def _qc_values(built) -> dict:
    out = {}
    for plate, result in built.qc_results:
        key = (plate.plate_barcode, str(plate.read.read_time))
        out[key] = {
            "status": result.qc_status,
            "z_prime": result.z_prime,
            "vehicle_cv": result.vehicle_cv_pct,
            "n_excluded": result.n_excluded_wells,
        }
    return out


def _fmt(value, places=4) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.{places}g}"
    except (TypeError, ValueError):
        return str(value)


def diff(before, after) -> dict:
    """What actually changed between two builds.

    Returns only rows whose numbers moved. Reporting everything would bury
    the consequence; reporting a guess at what should have moved would miss
    the vehicle-well case entirely.
    """
    before_curves, after_curves = _curve_values(before), _curve_values(after)
    curve_changes = []
    for key in sorted(set(before_curves) | set(after_curves)):
        was = before_curves.get(key, {})
        now = after_curves.get(key, {})
        if was == now:
            continue
        model, compound = key
        curve_changes.append({
            "Model": model, "Compound": compound,
            "IC50 before": _qualified(was), "IC50 after": _qualified(now),
            "Emax before": _fmt(was.get("emax"), 3),
            "Emax after": _fmt(now.get("emax"), 3),
            "AUC before": _fmt(was.get("auc"), 3),
            "AUC after": _fmt(now.get("auc"), 3),
            "Status": (f"{was.get('status')} → {now.get('status')}"
                       if was.get("status") != now.get("status")
                       else now.get("status", "")),
        })

    before_qc, after_qc = _qc_values(before), _qc_values(after)
    qc_changes = []
    for key in sorted(set(before_qc) | set(after_qc)):
        was, now = before_qc.get(key, {}), after_qc.get(key, {})
        if was == now:
            continue
        qc_changes.append({
            "Plate": key[0], "Read": key[1],
            "Verdict": (f"{was.get('status')} → {now.get('status')}"
                        if was.get("status") != now.get("status")
                        else now.get("status", "")),
            "Z′ before": _fmt(was.get("z_prime"), 3),
            "Z′ after": _fmt(now.get("z_prime"), 3),
            "Vehicle CV before": _fmt(was.get("vehicle_cv"), 3),
            "Vehicle CV after": _fmt(now.get("vehicle_cv"), 3),
            "Wells excluded": f"{was.get('n_excluded')} → {now.get('n_excluded')}",
        })

    verdict_flips = [c for c in qc_changes if "→" in str(c["Verdict"])]
    return {"curves": curve_changes, "qc": qc_changes,
            "verdict_flips": verdict_flips}


def _qualified(values: dict) -> str:
    if not values:
        return "—"
    if values.get("status") == "excluded_plate_failed":
        return "not tested"
    value = values.get("ic50_um")
    if value is None:
        return "no fit"
    qualifier = values.get("ic50_qualifier", "")
    prefix = qualifier if qualifier in (">", "<") else ""
    return f"{prefix}{_fmt(value)}"
