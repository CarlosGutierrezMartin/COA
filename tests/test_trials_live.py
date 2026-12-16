"""Checks our assumptions about ClinicalTrials.gov API v2 against the live API.

Needs network access; runs only with COA_RUN_LIVE=1 (the ctgov job in CI).
"""
from __future__ import annotations

import os

import pytest

from coa.trials.ingest import fetch_studies, parse_study

pytestmark = pytest.mark.skipif(os.environ.get("COA_RUN_LIVE") != "1", reason="COA_RUN_LIVE not set")


def test_live_page_parses():
    studies = list(fetch_studies(page_size=20, max_pages=2))
    assert len(studies) == 40, "expected two full pages: paging or filters changed upstream"
    trials = [parse_study(s) for s in studies]
    assert len({t.nct_id for t in trials}) == 40
    for t in trials:
        assert "PHASE3" in t.phases, t.nct_id
        assert t.study_type == "INTERVENTIONAL", t.nct_id
        assert "contactsLocationsModule" not in t.raw
    assert sum(len(t.outcomes) for t in trials) > 40
