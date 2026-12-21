"""The five screens. One screen does one job.

Written for a bench scientist, not a programmer: plain labels, the units on
every number, and an error message that says what to do rather than what went
wrong internally.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from app import charts, db, engine, present
from pipeline import config, ledger, validation
from pipeline.fit import four_param_logistic

PENDING = "pending_edit"       # session key holding a previewed, uncommitted edit


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _version() -> int:
    return st.session_state.get("data_version", 0)


def _bump() -> None:
    st.session_state["data_version"] = _version() + 1


def _identity() -> tuple[str, str]:
    return (st.session_state.get("initials", "").strip(),
            st.session_state.get("full_name", "").strip())


def _require_identity() -> bool:
    initials, _ = _identity()
    if not validation.validate_operator(initials).ok:
        st.warning("**Enter your initials in the sidebar first.** "
                   "Every change is recorded against a person, so the app "
                   "will not write anything until it knows who you are.")
        return False
    return True


def _show_problems(result) -> None:
    for problem in result.problems:
        message = problem.message
        if problem.suggestions:
            message += "  \n**Did you mean:** " + ", ".join(problem.suggestions)
        st.error(message)


def _reason_picker(key: str) -> str:
    """Catalog plus free text, so reasons group but never constrain."""
    settings = config.load().get("app", {})
    catalog = list(settings.get("exclusion_reasons", []))
    other = settings.get("other_reason_label", "Other (describe below)")
    choice = st.selectbox("Reason", catalog, key=f"{key}_choice",
                          help="Why is this well not usable? Kept in the "
                               "audit trail and shown on the plate map.")
    if choice == other:
        return st.text_input("Describe what you saw", key=f"{key}_free",
                             placeholder="e.g. crack across the well bottom")
    detail = st.text_input("Extra detail (optional)", key=f"{key}_detail",
                           placeholder="anything else worth recording")
    return f"{choice} — {detail}".strip(" —") if detail else choice


# --------------------------------------------------------------------------
# 1. Overview
# --------------------------------------------------------------------------

def overview() -> None:
    st.header("Overview")
    st.caption("Every plate in the batch, its QC verdict, and anything "
               "waiting on a person.")

    version = _version()
    runs = db.runs(version)
    qc = db.qc(version)
    flags = db.flags(version)

    awaiting = runs[runs["read_on"].isna()] if not runs.empty else runs
    open_flags = flags[flags["requires_confirmation"] & ~flags["resolved"]] \
        if not flags.empty else flags

    a, b, c, d = st.columns(4)
    a.metric("Plates registered", len(runs))
    b.metric("Reads passing QC",
             int((qc["qc_status"] == "PASS").sum()) if not qc.empty else 0)
    c.metric("Reads failing QC",
             int((qc["qc_status"] == "FAIL").sum()) if not qc.empty else 0)
    d.metric("Flags needing a decision", len(open_flags))

    if not open_flags.empty:
        st.subheader("Needs a human decision")
        for row in open_flags.to_dict("records"):
            st.error(f"**{row['plate_barcode']} — {row['code']}**  \n"
                     f"{row['message']}"
                     + (f"  \n*{row['citation']}*" if row.get("citation") else ""))

    if not awaiting.empty:
        st.subheader("Awaiting a reader export")
        st.caption("These plates are registered but have no reader data yet. "
                   "Drop the export into `data/raw/reader_exports/` and press "
                   "**Rebuild** in the sidebar.")
        st.dataframe(
            awaiting[["plate_barcode", "model_id", "layout_id", "seeded_on",
                      "registered_by", "status", "comments"]],
            use_container_width=True, hide_index=True)

    st.subheader("Plate QC summary")
    st.caption("One row per reader session. A plate read twice appears twice; "
               "the superseded read is kept and marked, never deleted.")
    st.dataframe(present.qc_for_display(qc), use_container_width=True,
                 hide_index=True)

    st.subheader("Run register")
    st.dataframe(runs, use_container_width=True, hide_index=True)


# --------------------------------------------------------------------------
# 2. Plate view
# --------------------------------------------------------------------------

def plate_view() -> None:
    st.header("Plate view")
    version = _version()
    plates = db.plates_with_data(version)
    if not plates:
        st.info("No plate reads in the database yet.")
        return

    left, right = st.columns([2, 1])
    plate = left.selectbox("Plate", plates,
                           help="Only plates with reader data appear here.")
    measure = right.radio(
        "Show", ["% viability", "raw RLU"], horizontal=True,
        help="Viability is normalised to this plate's own controls. Raw RLU "
             "is what the reader wrote.")

    wells = db.wells(version, plate)
    if wells.empty:
        st.info("No wells recorded for this plate.")
        return

    qc = db.qc(version)
    rows = qc[qc["plate_barcode"] == plate].to_dict("records")
    for row in rows:
        verdict = row["qc_status"]
        # Formatted through the same helpers the tables use: an INDETERMINATE
        # plate has NULL metrics, and f-string formatting a None would take
        # the whole page down rather than showing a dash.
        text = (f"**{verdict}** — Z′ {present._num(row.get('z_prime'), 3)}, "
                f"vehicle CV {present._pct(row.get('vehicle_cv_pct'))}, "
                f"{int(row.get('n_excluded_wells') or 0)} well(s) excluded")
        (st.success if verdict == "PASS" else st.error)(text)
        if row.get("qc_reasons"):
            st.caption(f"Reason: {row['qc_reasons']}")

    column = "viability_pct" if measure == "% viability" else "raw_rlu"
    st.plotly_chart(
        charts.plate_heatmap(wells, value_col=column,
                             title=f"{plate} — {measure}"),
        use_container_width=True)

    excluded = wells[wells["is_excluded"]]
    st.subheader(f"Excluded wells ({len(excluded)})")
    if excluded.empty:
        st.caption("No wells excluded on this plate.")
    else:
        st.caption("Excluded wells stay in the database with their reading "
                   "intact, so any result can be recomputed with them "
                   "included.")
        st.dataframe(
            excluded[["well", "well_type", "compound", "concentration_um",
                      "raw_rlu", "token", "exclusion_reason"]],
            use_container_width=True, hide_index=True)

    with st.expander("All wells on this plate"):
        st.dataframe(wells, use_container_width=True, hide_index=True)


# --------------------------------------------------------------------------
# 3. Results
# --------------------------------------------------------------------------

def results() -> None:
    st.header("Results")
    version = _version()
    frame = db.results(version)
    if frame.empty:
        st.info("No fitted curves in the database yet.")
        return

    st.subheader("Dose-response")
    left, right = st.columns(2)
    model = left.selectbox("Model", sorted(frame["model_id"].unique()))
    compounds = sorted(frame[frame["model_id"] == model]["compound"].unique())
    compound = right.selectbox("Compound", compounds)

    row = frame[(frame["model_id"] == model)
                & (frame["compound"] == compound)].to_dict("records")
    curve = row[0] if row else None
    points = db.curve_wells(version, model, compound)

    if curve and curve.get("fit_status") == "excluded_plate_failed":
        st.error(
            f"**Not tested.** {model} × {compound} sits on a plate that "
            f"failed QC, so no IC50, Emax or AUC is reported. This is not a "
            f"weak response — it is an assay that could not measure one. "
            f"The plate needs re-screening.")
    if points.empty:
        st.info("No wells available to plot for this combination.")
    else:
        st.plotly_chart(
            charts.dose_response(points, curve,
                                 title=f"{model} — {compound}"),
            use_container_width=True)

    if curve:
        a, b, c = st.columns(3)
        a.metric("IC50 (µM)", present.ic50(curve))
        b.metric("Emax (top dose)", present.emax(curve))
        c.metric("AUC", present.auc(curve))

        # Provenance, before any of the statistical caveats: whether a person
        # altered what went into this number is the first thing to know.
        edit = present.edited_note(curve, db.edited_curves(version))
        if edit:
            st.info(f"**This curve includes a manual edit.** {edit}. "
                    f"The excluded wells are drawn on the figure above; the "
                    f"full record is on the Audit trail screen.")

        doubts = present.caveats(curve)
        if doubts:
            st.caption(f"**Why you might not trust this:** {doubts}")

        if curve.get("ic50_qualifier") in (">", "<"):
            st.warning(
                "**This IC50 is censored, not measured.** The fitted curve "
                "never crosses 50% viability inside the tested range, so the "
                "number shown is the edge of what was tested. Reporting a "
                "value here would mean extrapolating past the data.")
        # Guarded on the VALUES, not just the flag. A failed plate has
        # plateau_observed = false AND a NULL plateau, so formatting the
        # number without checking it crashes the page for every ORG-BR-045
        # selection -- 8 of the 48 combinations in this batch.
        bottom = curve.get("fit_bottom_pct")
        observed = curve.get("emax_viability_pct")
        if (curve.get("plateau_observed") is False
                and bottom is not None and observed is not None
                and curve.get("fit_status") != "excluded_plate_failed"):
            st.warning(
                f"**The lower plateau was never reached.** The fit returns "
                f"{float(bottom):.1f}% but the wells never read below "
                f"{float(observed):.1f}%. Read the observed Emax; ignore the "
                f"fitted plateau.")
        if curve.get("fit_note"):
            st.caption(f"Fit note: {curve['fit_note']}")

    st.divider()
    st.subheader("All results")
    st.caption("A censored IC50 is shown as `>30`, never as `30`. A plate "
               "that failed QC reports *not tested*, never a blank that "
               "could be read as no effect.")

    edits = db.edited_curves(version)
    display = present.results_for_display(frame, edits)
    only_measured = st.checkbox(
        "Show only measured IC50s (hide censored and not-tested)",
        value=False,
        help="Always filter to measured values before averaging IC50s.")
    if only_measured:
        display = display[display["Status"] == "ok"]

    st.dataframe(display, use_container_width=True, hide_index=True)
    st.download_button(
        "Download results as CSV",
        present.export_frame(frame, edits).to_csv(index=False).encode("utf-8"),
        file_name="dose_response_results.csv", mime="text/csv",
        help="Carries the readable values, the manual-edit marker AND the "
             "raw numeric columns.")


# --------------------------------------------------------------------------
# 4. Compare models
# --------------------------------------------------------------------------

def compare_models() -> None:
    """One compound across every model it was tested on.

    The decision this supports: WHICH MODEL DO WE TAKE FORWARD for this
    compound, and does the response land where the genotype says it should?
    A targeted drug that works everywhere is usually a sign something is
    wrong; one that works only in the matched line is the result you want.
    """
    st.header("Compare models")
    version = _version()
    frame = db.results(version)
    if frame.empty:
        st.info("No fitted curves in the database yet.")
        return

    compound = st.selectbox("Compound", sorted(frame["compound"].unique()))
    rows = db.compound_across_models(version, compound)
    if rows.empty:
        st.info("No results for that compound.")
        return

    targets = config.load().get("app", {}).get("compound_targets", {})
    target = targets.get(compound)
    if target:
        st.caption(f"**{compound}** targets **{target}**. A model carrying it "
                   f"is marked ✓ below — the response should concentrate "
                   f"there, not spread across every line.")
    else:
        st.caption(f"**{compound}** is not a genotype-targeted agent here, so "
                   f"no model is expected to be selectively sensitive.")

    def _matched(diagnosis) -> bool:
        if not target or not diagnosis:
            return False
        gene = target.split()[0]
        return gene.lower() in str(diagnosis).lower()

    records = rows.to_dict("records")
    table = pd.DataFrame({
        "Model": [r["model_id"] for r in records],
        "Tissue": [r.get("tissue") or "—" for r in records],
        "Diagnosis": [r.get("diagnosis") or "—" for r in records],
        "Matched genotype": ["✓" if _matched(r.get("diagnosis")) else ""
                             for r in records],
        "IC50 (µM)": [present.ic50(r) for r in records],
        "Emax": [present.emax(r) for r in records],
        "AUC": [present.auc(r) for r in records],
        "Plate QC": [r.get("qc_status", "") for r in records],
    })
    st.dataframe(table, use_container_width=True, hide_index=True)

    st.subheader("Curves overlaid")
    st.caption("Fitted curves only, drawn from the stored parameters. A "
               "model whose plate failed QC contributes no curve and is "
               "absent here — not flat, absent.")
    figure = go.Figure()
    any_curve = False
    for record in records:
        if record.get("fit_status") == "excluded_plate_failed":
            continue
        points = db.curve_wells(version, record["model_id"], compound)
        if points.empty or not charts._fittable(record):
            continue
        any_curve = True
        low = float(points["concentration_um"].min())
        high = float(points["concentration_um"].max())
        xs = np.logspace(np.log10(low), np.log10(high), 200)
        ys = four_param_logistic(
            np.log10(xs), float(record["fit_top_pct"]),
            float(record["fit_bottom_pct"]),
            float(np.log10(record["ic50_relative_um"])),
            float(record["hill_slope"]))
        matched = _matched(record.get("diagnosis"))
        figure.add_trace(go.Scatter(
            x=xs, y=ys, mode="lines",
            name=record["model_id"] + (" ✓" if matched else ""),
            line=dict(width=4 if matched else 2,
                      dash=None if matched else "dot"),
            hovertemplate=(f"{record['model_id']}<br>%{{x:.4g}} µM<br>"
                           f"%{{y:.1f}}% viability<extra></extra>")))

    if not any_curve:
        st.info("No fittable curves for this compound.")
        return

    figure.add_hline(y=50, line=dict(color="#9ca3af", width=1, dash="dot"),
                     annotation_text="50% viability")
    figure.update_layout(
        title=f"{compound} across models",
        height=480,
        xaxis=dict(title="concentration (µM, log scale)", type="log"),
        yaxis=dict(title="viability (% of vehicle)", range=[-5, 110]),
        margin=dict(l=60, r=30, t=70, b=50),
        legend=dict(orientation="h", yanchor="bottom", y=-0.3))
    st.plotly_chart(figure, use_container_width=True)

    st.download_button(
        f"Download {compound} comparison as CSV",
        table.to_csv(index=False).encode("utf-8"),
        file_name=f"{compound.lower()}_across_models.csv", mime="text/csv")


# --------------------------------------------------------------------------
# 5. Data entry
# --------------------------------------------------------------------------

def data_entry() -> None:
    st.header("Data entry")
    if not _require_identity():
        return
    exclude_tab, restore_tab, register_tab = st.tabs(
        ["Exclude a well", "Restore a well", "Register a plate run"])
    with exclude_tab:
        _exclude_well()
    with restore_tab:
        _restore_well()
    with register_tab:
        _register_run()


def _exclude_well() -> None:
    version = _version()
    initials, full_name = _identity()
    plates = db.plates_with_data(version)
    if not plates:
        st.info("No plates with reader data to edit.")
        return

    plate = st.selectbox("Plate", plates, key="ex_plate")
    wells = db.wells(version, plate)
    available = wells[~wells["is_excluded"]]

    def _label(row) -> str:
        conc = row["concentration_um"]
        dose = f"{conc:g} µM" if conc else "—"
        viability = row["viability_pct"]
        shown = f"{viability:.1f}%" if viability is not None else "—"
        return (f"{row['well']}  ·  {row['compound'] or row['well_type']}"
                f"  ·  {dose}  ·  {shown} viability")

    options = {_label(r): r["well"] for r in available.to_dict("records")}
    if not options:
        st.info("Every well on this plate is already excluded.")
        return

    label = st.selectbox(
        "Well", list(options), key="ex_well",
        help="Compound, dose and current viability are shown so you can "
             "confirm you have the right well before excluding it.")
    well = options[label]
    reason = _reason_picker("ex")

    st.caption(f"**Will be recorded as:** {initials}"
               + (f" ({full_name})" if full_name else "")
               + f" excluded **{well}** on **{plate}** — "
               + f"*{reason or 'no reason given'}*")

    if st.button("Preview effect", type="primary", key="ex_preview"):
        _preview({"event": "exclude_well", "plate_barcode": plate,
                  "well": well, "reason": reason, "operator": initials,
                  "operator_name": full_name},
                 validate=lambda: validation.validate_exclusion(
                     plate_barcode=plate, well=well, reason=reason,
                     initials=initials, full_name=full_name,
                     known_plates=plates,
                     wells_on_plate=wells["well"].tolist(),
                     already_excluded=wells[wells["is_excluded"]]["well"].tolist()))
    _render_pending()


def _restore_well() -> None:
    version = _version()
    initials, full_name = _identity()
    current = db.current_manual_exclusions(version)
    if current.empty:
        st.info("No wells have been excluded by hand. Wells excluded by the "
                "pipeline itself — an unreadable token, or a row the bench "
                "notes flagged — are part of the processing rules and are "
                "not undone here.")
        return

    options = {f"{r['plate_barcode']} · {r['well']} — {r['reason']} ({r['actor']})":
               (r["plate_barcode"], r["well"])
               for r in current.to_dict("records")}
    label = st.selectbox("Excluded well", list(options), key="un_well")
    plate, well = options[label]
    reason = st.text_input(
        "Why are you restoring it?", key="un_reason",
        placeholder="e.g. re-checked the plate, the well is clean")

    st.caption(f"**Will be recorded as:** {initials} restored **{well}** on "
               f"**{plate}** — *{reason or 'no reason given'}*")

    if st.button("Preview effect", type="primary", key="un_preview"):
        _preview({"event": "unexclude_well", "plate_barcode": plate,
                  "well": well, "reason": reason, "operator": initials,
                  "operator_name": full_name},
                 validate=lambda: validation.validate_unexclusion(
                     plate_barcode=plate, well=well, reason=reason,
                     initials=initials, full_name=full_name,
                     known_plates=db.plates_with_data(version),
                     currently_excluded=[well]))
    _render_pending()


def _preview(candidate: dict, *, validate) -> None:
    """Validate, run the real pipeline with the edit, and hold the result."""
    result = validate()
    if not result.ok:
        _show_problems(result)
        st.session_state.pop(PENDING, None)
        return
    with st.spinner("Running the pipeline with this edit…"):
        before = engine.build()
        after = engine.build(extra_exclusions=[candidate])
    st.session_state[PENDING] = {
        "candidate": result.value, "diff": engine.diff(before, after)}


def _render_pending() -> None:
    pending = st.session_state.get(PENDING)
    if not pending:
        return
    candidate, changes = pending["candidate"], pending["diff"]

    st.divider()
    st.subheader("What this edit would change")

    if changes["verdict_flips"]:
        st.error("**This edit changes a plate's QC verdict.** Read the plate "
                 "QC change below carefully before applying it.")

    if changes["qc"]:
        st.markdown("**Plate QC**")
        st.dataframe(changes["qc"], use_container_width=True, hide_index=True)
    if changes["curves"]:
        st.markdown(f"**Curves affected ({len(changes['curves'])})**")
        st.caption("Excluding a control well moves the plate's 100% anchor, "
                   "so it shifts every curve on that plate — not just one.")
        st.dataframe(changes["curves"], use_container_width=True,
                     hide_index=True)
    if not changes["qc"] and not changes["curves"]:
        st.info("No reported number changes. The edit is still recorded in "
                "the audit trail.")

    apply_col, cancel_col = st.columns(2)
    if apply_col.button("Apply and record", type="primary", key="apply_edit"):
        ledger.append(candidate)
        with st.spinner("Rebuilding the database…"):
            engine.rebuild()
        st.session_state.pop(PENDING, None)
        _bump()
        st.success("Recorded and applied. Every output now reflects it.")
        st.rerun()
    if cancel_col.button("Cancel", key="cancel_edit"):
        st.session_state.pop(PENDING, None)
        st.info("Nothing was recorded.")
        st.rerun()


def _register_run() -> None:
    version = _version()
    initials, full_name = _identity()
    models = db.models(version)["model_id"].tolist()
    layouts = db.layouts(version)["layout_id"].tolist()
    existing = db.runs(version)["plate_barcode"].tolist()

    st.caption("Register a plate when it is seeded. Once the reader export "
               "exists, drop it into `data/raw/reader_exports/` and press "
               "**Rebuild** in the sidebar to process it.")

    with st.form("register_run"):
        barcode = st.text_input("Plate barcode", placeholder="MC384-10240")
        a, b = st.columns(2)
        model = a.selectbox("Model", models,
                            help="From the model registry. A model that is "
                                 "not in the registry cannot be registered.")
        layout = b.selectbox("Layout", layouts)
        c, d, e = st.columns(3)
        seeded = c.date_input("Seeded on", value=None, format="YYYY-MM-DD")
        treated = d.date_input("Treated on", value=None, format="YYYY-MM-DD")
        read = e.date_input("Read on", value=None, format="YYYY-MM-DD")
        notes = st.text_area("Notes", placeholder="anything worth recording")
        submitted = st.form_submit_button("Register run", type="primary")

    if not submitted:
        return

    result = validation.validate_registration(
        plate_barcode=barcode, model_id=model, layout_id=layout,
        seeded_on=seeded, treated_on=treated, read_on=read,
        initials=initials, full_name=full_name, notes=notes,
        known_models=models, known_layouts=layouts,
        existing_barcodes=existing)

    if not result.ok:
        _show_problems(result)
        return

    # Canonicalization is shown and confirmed, never applied silently.
    if result.needs_confirmation:
        st.session_state["pending_registration"] = result.value
        for change in result.changes:
            st.info(f"**{change.message}** — confirm below to register it "
                    f"that way.")
        st.button("Yes, register it", key="confirm_registration")

    if result.ok and (not result.needs_confirmation
                      or st.session_state.get("confirm_registration")):
        payload = dict(result.value)
        payload["reason"] = f"run registered at the bench by {initials}"
        ledger.append(payload)
        with st.spinner("Rebuilding the database…"):
            engine.rebuild()
        st.session_state.pop("pending_registration", None)
        _bump()
        st.success(f"Registered **{payload['plate_barcode']}** "
                   f"({payload['model_id']}). It now appears in the run "
                   f"register as awaiting a reader export.")


# --------------------------------------------------------------------------
# 5. Audit trail
# --------------------------------------------------------------------------

def audit_trail() -> None:
    st.header("Audit trail")
    st.caption("Every manual change, in order, with who made it, when, and "
               "why. Append-only: restoring a well adds a row, it never "
               "removes one.")
    version = _version()
    frame = db.audit(version)
    if frame.empty:
        st.info("No manual edits have been made yet.")
    else:
        st.dataframe(frame, use_container_width=True, hide_index=True)
        st.caption(f"{len(frame)} edit(s). The durable record is "
                   f"`outputs/manual_entries.jsonl`; this table is a mirror "
                   f"of it, rebuilt on every run.")

    st.subheader("Currently excluded by hand")
    current = db.current_manual_exclusions(version)
    if current.empty:
        st.caption("None.")
    else:
        st.dataframe(current, use_container_width=True, hide_index=True)

    with st.expander("Corrections the pipeline made automatically"):
        st.caption("Separate from manual edits: these are changes the "
                   "pipeline made to the raw data, each with the evidence "
                   "behind it. `verified = false` means a human claimed it "
                   "and the numbers could not confirm it.")
        st.dataframe(db.corrections(version), use_container_width=True,
                     hide_index=True)
