"""Validate the source registry, instrument registry, vocabularies and eval set.

Fails (exit 1) when a governance rule is broken, so CI blocks the change.
Usage: python scripts/validate_registry.py [repo_root]
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

CLASSIFICATIONS = {
    "P1_public_redistributable",
    "P2_public_restricted",
    "P3_proprietary_synthetic",
}
QUESTION_TYPES = {"factual", "comparative", "numeric", "multi_hop", "unanswerable", "adversarial"}
REQUIRED_SOURCE_FIELDS = ("id", "title", "issuer", "source_type", "url", "classification", "licence", "verified_on")


def load(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def check_sources(sources: list[dict]) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    for s in sources:
        sid = s.get("id", "<missing id>")
        for field in REQUIRED_SOURCE_FIELDS:
            if field not in s:
                errors.append(f"source {sid}: missing field '{field}'")
        if sid in seen:
            errors.append(f"source {sid}: duplicate id")
        seen.add(sid)
        if s.get("classification") not in CLASSIFICATIONS:
            errors.append(f"source {sid}: unknown classification {s.get('classification')!r}")
        url = str(s.get("url", ""))
        if not url.startswith("https://"):
            errors.append(f"source {sid}: url must be https")
        lic = s.get("licence") or {}
        if lic.get("verified") is not True:
            errors.append(f"source {sid}: licence not verified; sources cannot enter the registry unverified")
        if not str(lic.get("terms_url", "")).startswith("https://"):
            errors.append(f"source {sid}: licence.terms_url missing or not https")
        if "redistribution_allowed" not in lic:
            errors.append(f"source {sid}: licence.redistribution_allowed missing")
        # Governance rule: non-redistributable material can only be P2 (metadata only) or P3.
        if lic.get("redistribution_allowed") is False and s.get("classification") == "P1_public_redistributable":
            errors.append(f"source {sid}: not redistributable but classified P1")
        if s.get("contains_personal_data") is not False:
            errors.append(f"source {sid}: contains_personal_data must be explicitly false; personal or patient data is out of scope")
    return errors


def check_instruments(instruments: list[dict], source_ids: set[str]) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    for ins in instruments:
        iid = ins.get("id", "<missing id>")
        if iid in seen:
            errors.append(f"instrument {iid}: duplicate id")
        seen.add(iid)
        if ins.get("coa_type") not in {"PRO", "ClinRO", "ObsRO", "PerfO"}:
            errors.append(f"instrument {iid}: invalid coa_type {ins.get('coa_type')!r}")
        lic = ins.get("licence") or {}
        if lic.get("verified") is True:
            for field in ("terms_url", "redistribution_allowed", "verified_on"):
                if field not in lic:
                    errors.append(f"instrument {iid}: verified licence lacks '{field}'")
        for sid in ins.get("source_ids", []) or []:
            if sid not in source_ids:
                errors.append(f"instrument {iid}: unknown source_id {sid}")
        # Items must never be stored in the registry.
        if "items" in ins or "item_text" in ins:
            errors.append(f"instrument {iid}: item text must not be stored")
    return errors


def check_questions(questions: list[dict], source_ids: set[str], instrument_ids: set[str]) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    for q in questions:
        qid = q.get("id", "<missing id>")
        if qid in seen:
            errors.append(f"question {qid}: duplicate id")
        seen.add(qid)
        if q.get("type") not in QUESTION_TYPES:
            errors.append(f"question {qid}: invalid type {q.get('type')!r}")
        if not isinstance(q.get("answerable"), bool):
            errors.append(f"question {qid}: 'answerable' must be true/false")
        if q.get("answerable") is False and q.get("expected_sources"):
            errors.append(f"question {qid}: unanswerable question lists expected sources")
        for ref in q.get("expected_sources", []) or []:
            if ref == "registry":
                continue
            if ref.startswith("registry:"):
                if ref.split(":", 1)[1] not in instrument_ids:
                    errors.append(f"question {qid}: unknown instrument {ref}")
            elif ref not in source_ids:
                errors.append(f"question {qid}: unknown source {ref}")
    return errors


def validate(root: Path) -> list[str]:
    sources = load(root / "registry" / "sources.yaml").get("sources", [])
    instruments = load(root / "registry" / "instruments.yaml").get("instruments", [])
    questions = load(root / "eval" / "questions_v0.yaml").get("questions", [])
    source_ids = {s.get("id") for s in sources}
    instrument_ids = {i.get("id") for i in instruments}
    errors = check_sources(sources)
    errors += check_instruments(instruments, source_ids)
    errors += check_questions(questions, source_ids, instrument_ids)
    for vocab in sorted((root / "registry" / "vocabulary").glob("*.yaml")):
        data = load(vocab)
        ids = [t.get("id") for t in data.get("terms", [])]
        if len(ids) != len(set(ids)):
            errors.append(f"vocabulary {vocab.name}: duplicate term ids")
        if not data.get("source"):
            errors.append(f"vocabulary {vocab.name}: missing source")
    return errors


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
    errors = validate(root)
    for e in errors:
        print(f"ERROR {e}")
    print(f"{len(errors)} error(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
