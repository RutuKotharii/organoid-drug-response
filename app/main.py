"""Streamlit app: `docker compose up app` -> http://localhost:8080

Plate registration, well curation and results review for the organoid screen.

TWO RULES THIS APP IS BUILT AROUND
----------------------------------
1. People edit JUDGMENTS; the pipeline computes NUMBERS. The app records that
   a well should not be used and why. It never computes a viability, a Z' or a
   curve of its own -- it asks the pipeline, which is the same code the CLI
   runs. A number on screen is therefore always a number a rebuild would give.

2. Nothing happens silently. Every edit needs a person and a reason, is shown
   with its consequences before it is applied, is reversible, and is kept
   forever in an append-only trail. Excluded wells are drawn, not dropped;
   censored values carry their qualifier; a failed plate says "not tested"
   rather than going blank.

The database is opened READ-ONLY for everything the app displays. The only
thing the app writes is the manual-edit ledger.
"""

from __future__ import annotations

import logging

import streamlit as st

from app import db, engine, screens
from pipeline import paths, validation

log = logging.getLogger("app.main")

st.set_page_config(page_title="Organoid Screening", page_icon="🧫",
                   layout="wide")

SCREENS = {
    "Overview": screens.overview,
    "Plate view": screens.plate_view,
    "Results": screens.results,
    "Compare models": screens.compare_models,
    "Data entry": screens.data_entry,
    "Audit trail": screens.audit_trail,
}


def sidebar() -> str:
    st.sidebar.title("Organoid Screening")
    st.sidebar.caption("Meridian Organoid Core")

    st.sidebar.subheader("Who you are")
    initials = st.sidebar.text_input(
        "Your initials", key="initials", max_chars=3, placeholder="JK",
        help="Recorded against every change you make. 2-3 letters, as on "
             "the run sheet.")
    st.sidebar.text_input(
        "Full name (optional)", key="full_name", placeholder="Jane Kim",
        help="So a reviewer months from now knows who the initials were.")

    if initials.strip():
        result = validation.validate_operator(initials)
        if result.ok:
            st.sidebar.success(f"Signed in as {result.value['operator']}")
        else:
            st.sidebar.error(result.problems[0].message)
    else:
        st.sidebar.info("Enter your initials to make changes. You can browse "
                        "without them.")

    st.sidebar.divider()
    choice = st.sidebar.radio("Go to", list(SCREENS), key="screen")

    st.sidebar.divider()
    st.sidebar.caption(
        "**New reader export?** Upload it under **Data entry → Upload a "
        "reader export**. Rebuild reruns the pipeline from the raw files.")
    if st.sidebar.button("Rebuild from raw files", use_container_width=True):
        try:
            with st.spinner("Running the pipeline…"):
                engine.rebuild()
        except Exception as exc:
            log.exception("rebuild failed", extra={"error": str(exc)})
            st.sidebar.error("**Rebuild failed.** The previous database is "
                             f"still in place and nothing was lost.\n\n{exc}")
        else:
            st.session_state["data_version"] = \
                st.session_state.get("data_version", 0) + 1
            st.sidebar.success("Rebuilt.")
            st.rerun()

    ledger_note = ("no manual edits yet" if not paths.MANUAL_LEDGER.exists()
                   else f"{paths.MANUAL_LEDGER.name} in use")
    st.sidebar.caption(f"Manual-edit ledger: {ledger_note}")
    return choice


def main() -> None:
    choice = sidebar()

    if not db.exists():
        st.title("Organoid Drug-Response Screening")
        st.warning(
            "**No database yet.** Build one before using the app:\n\n"
            "```\ndocker compose run --rm pipeline\n```\n\n"
            "…or press **Rebuild from raw files** in the sidebar.")
        return

    try:
        SCREENS[choice]()
    except Exception as exc:
        # Last line of defence: a screen that fails shows what failed and
        # leaves the rest of the app usable. Nothing is written on the way
        # here -- every write goes through engine.apply, which has already
        # either finished or said why it did not.
        log.exception("screen failed", extra={"screen": choice,
                                              "error": str(exc)})
        st.error(f"**Something went wrong on this screen.** Nothing was "
                 f"changed, and the other screens still work.\n\n"
                 f"What went wrong: {exc}")


main()
