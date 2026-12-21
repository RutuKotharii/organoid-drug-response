"""Load config/annotations.yaml and triage data/raw/bench_notes.md.

Two halves that deliberately check each other:

  * the hand-written annotations, which carry facts from the bench notes in a
    form the pipeline can act on
  * keyword triage over the raw notes, which finds lines that LOOK actionable

A note that trips triage but has no annotation and no explicit dismissal is
reported, so an unread note is surfaced rather than silently missed.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

import yaml

from pipeline import config
from pipeline.paths import BENCH_NOTES, ROOT

log = logging.getLogger(__name__)

ANNOTATIONS_FILE = ROOT / "config" / "annotations.yaml"

# Terms that suggest a note changes how data should be processed. Triage only:
# a hit is a prompt for a human, never an automatic action.
TRIAGE_TERMS = {
    "rotated": "plate orientation",
    "rotate": "plate orientation",
    "dry": "plate artifact",
    "discard": "run exclusion",
    "dropped": "run exclusion",
    "slipped": "run exclusion",
    "wrong": "identifier conflict",
    "double-check": "identifier conflict",
    "re-read": "duplicate read",
    "equilibration": "duplicate read",
    "sticking": "dispense artifact",
    "contamination": "contamination risk",
    "cloudy": "contamination risk",
    "myco": "contamination risk",
}


@dataclass
class Annotation:
    plate_barcode: str
    action: str
    source: str
    quote: str
    reason: str
    payload: dict = field(default_factory=dict)


@dataclass
class TriageHit:
    lineno: int
    entry: str
    text: str
    categories: list[str]
    covered: bool


def load_annotations(path=ANNOTATIONS_FILE) -> list[Annotation]:
    with open(path, encoding="utf-8") as handle:
        document = yaml.safe_load(handle)

    known_actions = {
        "exclude_rows", "prefer_read", "correct_model",
        "discard_run", "flag", "note",
    }

    annotations: list[Annotation] = []
    for raw_barcode, entries in (document.get("plates") or {}).items():
        barcode = config.canonical_plate(raw_barcode)
        for entry in entries:
            action = entry["action"]
            if action not in known_actions:
                raise ValueError(
                    f"{path.name}: plate {barcode} has unknown action "
                    f"{action!r}; known actions are {sorted(known_actions)}"
                )
            payload = {
                k: v for k, v in entry.items()
                if k not in {"action", "source", "quote", "reason"}
            }
            annotations.append(Annotation(
                plate_barcode=barcode,
                action=action,
                source=entry.get("source", ""),
                quote=" ".join(str(entry.get("quote", "")).split()),
                reason=" ".join(str(entry.get("reason", "")).split()),
                payload=payload,
            ))

    log.info("input file processed", extra={
        "event": "input_file", "file": path.name, "kind": "annotations",
        "entries_in": sum(len(e or []) for e in
                          (document.get("plates") or {}).values()),
        "annotations_out": len(annotations),
        "plates": len({a.plate_barcode for a in annotations})})
    return annotations


def load_dismissed(path=ANNOTATIONS_FILE) -> list[dict]:
    with open(path, encoding="utf-8") as handle:
        document = yaml.safe_load(handle)
    return document.get("dismissed") or []


def for_plate(annotations: list[Annotation], barcode: str,
              action: str | None = None) -> list[Annotation]:
    return [
        a for a in annotations
        if a.plate_barcode == barcode and (action is None or a.action == action)
    ]


def _normalise(text: str) -> str:
    """Lower-case, drop punctuation, collapse whitespace.

    Needed because the notes use typographic characters (en-dashes, curly
    apostrophes) that the YAML transcription does not reproduce exactly.
    """
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", text.lower()).split())


def _is_covered(line: str, quoted: str, window: int = 5) -> bool:
    """True if any run of `window` contiguous words from `line` appears in `quoted`."""
    words = _normalise(line).split()
    if not words:
        return False
    if len(words) <= window:
        return _normalise(line) in quoted
    return any(
        " ".join(words[i:i + window]) in quoted
        for i in range(len(words) - window + 1)
    )


def triage_bench_notes(path=BENCH_NOTES,
                       annotations: list[Annotation] | None = None,
                       dismissed: list[dict] | None = None) -> list[TriageHit]:
    """Flag note lines that look actionable, and say whether each is covered.

    'Covered' means the line's text appears in some annotation's quote or in
    an explicit dismissal, so the pipeline can distinguish a note that was
    considered from one that was never read.
    """
    annotations = annotations if annotations is not None else load_annotations()
    dismissed = dismissed if dismissed is not None else load_dismissed()

    covered_text = _normalise(" ".join(
        [a.quote for a in annotations]
        + [str(d.get("quote", "")) for d in dismissed]
    ))

    hits: list[TriageHit] = []
    entry = ""
    lines = path.read_text(encoding="utf-8").splitlines()
    for lineno, line in enumerate(lines, 1):
        if line.startswith("**"):
            entry = line.strip("* ")
            continue
        text = line.strip()
        if not text:
            continue
        categories = sorted({
            label for term, label in TRIAGE_TERMS.items()
            if term in text.lower()
        })
        if not categories:
            continue

        # A note line wraps mid-sentence, so the whole line rarely appears in
        # a quote verbatim. Slide a window of CONTIGUOUS words along the line
        # and treat it as covered if any window appears in the quoted text.
        #
        # The words must stay contiguous: an earlier version filtered out
        # short words first and joined the survivors, which built phrases
        # ("looked when checked plate") that appear in no real sentence, so
        # every note was reported uncovered.
        covered = _is_covered(text, covered_text)

        hits.append(TriageHit(lineno, entry, text, categories, covered))

    uncovered = [h for h in hits if not h.covered]
    log.info("input file processed", extra={
        "event": "input_file", "file": path.name, "kind": "bench_notes",
        "lines_in": sum(1 for l in lines if l.strip()),
        "lines_flagged": len(hits), "covered": len(hits) - len(uncovered),
        "uncovered": len(uncovered)})
    for hit in uncovered:
        log.warning("bench note not covered by any annotation", extra={
            "file": path.name, "line": hit.lineno, "entry": hit.entry,
            "text": hit.text, "categories": hit.categories})
    return hits
