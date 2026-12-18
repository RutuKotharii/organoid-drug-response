"""Streamlit app entry point: `docker compose up app` -> http://localhost:8080

SCAFFOLD. At this commit the app only confirms it is reachable and reports
whether the pipeline has produced a database yet. The registration form, well
exclusion, audit trail and the four required outputs come in later commits.
"""

import streamlit as st

from pipeline import paths

st.set_page_config(page_title="Organoid Screening", page_icon="*", layout="wide")

st.title("Organoid Drug-Response Screening")
st.caption("Meridian Organoid Core — plate registration, QC and results")

st.info("Scaffold build: the app shell is running. Features are added next.")

if paths.CURATED_DB.exists():
    size_mb = paths.CURATED_DB.stat().st_size / 1_000_000
    st.success(f"Curated database found: `{paths.CURATED_DB.name}` ({size_mb:.1f} MB)")
else:
    st.warning(
        "No curated database yet. Build one by running:\n\n"
        "```\ndocker compose run --rm pipeline\n```"
    )
