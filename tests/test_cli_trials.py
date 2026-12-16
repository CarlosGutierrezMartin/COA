"""End to end through the CLI on fixture pages."""
from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from coa.cli import app
from tests.test_trials_ingest import all_studies

runner = CliRunner()


def test_cli_flow(db_url, tmp_path: Path):
    f = tmp_path / "studies.json"
    f.write_text(json.dumps({"studies": all_studies()}), encoding="utf-8")
    assert runner.invoke(app, ["registry", "sync"]).exit_code == 0
    r = runner.invoke(app, ["trials", "ingest", "--from-file", str(f)])
    assert r.exit_code == 0, r.output
    assert "3 inserted" in r.output and "ClinicalTrials.gov" in r.output and "processed on" in r.output
    r = runner.invoke(app, ["trials", "ingest", "--from-file", str(f)])
    assert "0 inserted, 0 updated, 3 unchanged" in r.output
    r = runner.invoke(app, ["resolve"])
    assert r.exit_code == 0, r.output
    r = runner.invoke(app, ["instruments"])
    assert r.exit_code == 0, r.output
    line = next(l for l in r.output.splitlines() if l.startswith("eortc-qlq-c30"))
    assert line.split()[2:5] == ["0", "1", "1"]
    r = runner.invoke(app, ["trials", "--instrument", "eortc-qlq-c30"])
    assert r.exit_code == 0, r.output
    assert "NCT00000001" in r.output and "Change from baseline in EORTC QLQ-C30 scale scores" in r.output
    assert runner.invoke(app, ["trials", "--instrument", "nope"]).exit_code == 2
    out = tmp_path / "q.csv"
    assert runner.invoke(app, ["review", "export", str(out)]).exit_code == 0
    assert runner.invoke(app, ["review", "import", str(out), "--reviewer", "t"]).exit_code == 0
