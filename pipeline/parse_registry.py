"""Parse model_registry.csv: the lab's authoritative list of organoid models.

Small, but it is the source of truth that makes the ORG-OV-091 problem
detectable at all: without a registry to check against, a plausible-looking
but non-existent model ID would pass straight through.
"""

from __future__ import annotations

import csv
import logging
from dataclasses import dataclass
from datetime import date, datetime

from pipeline import config
from pipeline.paths import MODEL_REGISTRY

log = logging.getLogger(__name__)


@dataclass
class Model:
    model_id: str
    tissue: str
    diagnosis: str
    established_on: date | None
    status: str


def parse(path=MODEL_REGISTRY) -> dict[str, Model]:
    models: dict[str, Model] = {}
    rows_in = 0
    with open(path, newline="", encoding="utf-8") as handle:
        for lineno, row in enumerate(csv.DictReader(handle), start=2):
            rows_in += 1
            model_id = config.canonical_model(row["Model ID"])

            # The tissue code embedded in the ID must agree with the tissue
            # column; disagreement means one of the two is a typo and we
            # cannot tell which.
            code = model_id.split("-")[1]
            expected = config.load()["identifiers"]["model"]["tissue_codes"][code]
            if row["Tissue"].strip() != expected:
                raise ValueError(
                    f"{path.name}:{lineno}: {model_id} has tissue code {code} "
                    f"(={expected}) but the Tissue column says "
                    f"{row['Tissue']!r}"
                )

            established = None
            raw_date = (row.get("Date Established") or "").strip()
            if raw_date:
                try:
                    established = datetime.strptime(raw_date, "%Y-%m-%d").date()
                except ValueError:
                    log.warning("unparseable established date", extra={
                        "file": path.name, "line": lineno,
                        "model": model_id, "raw": raw_date})

            models[model_id] = Model(
                model_id=model_id,
                tissue=row["Tissue"].strip(),
                diagnosis=row["Diagnosis"].strip(),
                established_on=established,
                status=(row.get("Status") or "").strip(),
            )

    log.info("input file processed", extra={
        "event": "input_file", "file": path.name, "kind": "model_registry",
        "rows_in": rows_in, "models_out": len(models)})
    return models
