import shutil

import pytest
import yaml

from coa.registry.sync import RegistryInvalid, sync_sources
from tests.conftest import ROOT


def test_sync_twice_changes_nothing(conn):
    first = sync_sources(conn, ROOT)
    assert first.inserted and not first.updated
    second = sync_sources(conn, ROOT)
    assert second.changed == 0
    assert len(second.unchanged) == len(first.inserted)
    row = conn.execute(
        "select redistribution_allowed, classification from sources where id = 'nci-pro-ctcae'"
    ).fetchone()
    assert row == (False, "P2_public_restricted")


def test_sync_refuses_invalid_registry(conn, tmp_path):
    for sub in ("registry", "eval"):
        shutil.copytree(ROOT / sub, tmp_path / sub)
    p = tmp_path / "registry" / "sources.yaml"
    data = yaml.safe_load(p.read_text())
    data["sources"][0]["licence"]["verified"] = False
    p.write_text(yaml.safe_dump(data))
    with pytest.raises(RegistryInvalid):
        sync_sources(conn, tmp_path)
    assert conn.execute("select count(*) from sources").fetchone()[0] == 0
