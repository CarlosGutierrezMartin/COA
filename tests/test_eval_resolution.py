"""Resolution evaluation: blind sample, weighted precision/recall, bootstrap CI."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from coa.eval.resolution import Item, LabelError, _pr, _weights, draw_sample, key_path, score
from coa.instruments.resolve import resolve_all
from coa.instruments.sync import sync_instruments
from coa.trials.ingest import ingest
from tests.test_trials_ingest import all_studies

ROOT = Path(__file__).resolve().parent.parent


def test_weighted_precision_recall():
    items = [
        Item("auto_accepted", {"a"}, {"a"}, {"a"}),
        Item("auto_accepted", {"b"}, {"b"}, set()),       # false positive
        Item("unlinked_with_cue", set(), set(), {"c"}),   # missed
    ]
    sizes = {"auto_accepted": 2, "unlinked_with_cue": 10}
    w = _weights(items, sizes)
    assert w == [1.0, 1.0, 10.0]
    p, r = _pr(items, w)
    assert p == pytest.approx(0.5)
    assert r == pytest.approx(1 / 11)


def test_sample_hides_predictions_and_scores(conn, tmp_path):
    sync_instruments(conn, ROOT)
    conn.commit()
    ingest(conn, all_studies())
    resolve_all(conn)
    out = tmp_path / "s.csv"
    key = draw_sample(conn, out, per_stratum=5)
    header = out.read_text(encoding="utf-8").splitlines()[0]
    assert "predicted" not in header and "stratum" not in header
    assert sum(key["stratum_sizes"].values()) == 8
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    # Label as a person would: the truth is what the text names.
    truth = {"Change from baseline in EORTC QLQ-C30 scale scores": "eortc-qlq-c30",
             "Change from baseline in EORTC QLQ‑BR45 scale scores": "eortc-qlq-br45",
             "Health-related quality of life (FACT-B)": "fact-b",
             "PRO-CTCAE symptomatic adverse events": "pro-ctcae",
             "Physical function measured by PROMIS Physical Function short form": "promis-pf"}
    for r in rows:
        r["true_instruments"] = truth.get(r["measure"], "none")
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    known = {r[0] for r in conn.execute("select id from instruments").fetchall()}
    sc = score(out, known, n_boot=200)
    assert sc.labelled == 8 and sc.precision == 1.0 and sc.recall == 1.0
    assert sc.precision_ci == (1.0, 1.0)


def test_unknown_label_rejected(tmp_path):
    out = tmp_path / "s.csv"
    out.write_text("sample_id,true_instruments\ns0001,not-an-instrument\n", encoding="utf-8")
    key_path(out).write_text(json.dumps({"stratum_sizes": {"auto_accepted": 1},
                                         "items": {"s0001": {"stratum": "auto_accepted", "predicted": [], "automatic": []}}}))
    with pytest.raises(LabelError):
        score(out, {"eortc-qlq-c30"})
