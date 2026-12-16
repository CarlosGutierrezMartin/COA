import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("validate_registry", ROOT / "scripts" / "validate_registry.py")
vr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vr)


def test_repository_registry_is_valid():
    assert vr.validate(ROOT) == []


def test_unverified_source_is_rejected():
    src = {"id": "x", "title": "t", "issuer": "i", "source_type": "s", "url": "https://a",
           "classification": "P1_public_redistributable", "verified_on": "2026-01-01", "contains_personal_data": False,
           "licence": {"verified": False, "terms_url": "https://b", "redistribution_allowed": True}}
    assert any("not verified" in e for e in vr.check_sources([src]))


def test_non_redistributable_cannot_be_p1():
    src = {"id": "x", "title": "t", "issuer": "i", "source_type": "s", "url": "https://a",
           "classification": "P1_public_redistributable", "verified_on": "2026-01-01",
           "licence": {"verified": True, "terms_url": "https://b", "redistribution_allowed": False}}
    assert any("classified P1" in e for e in vr.check_sources([src]))


def test_item_text_is_rejected():
    ins = {"id": "x", "coa_type": "PRO", "licence": {"verified": False}, "items": ["..."]}
    assert any("must not be stored" in e for e in vr.check_instruments([ins], set()))


def test_personal_data_source_is_rejected():
    src = {"id": "x", "title": "t", "issuer": "i", "source_type": "s", "url": "https://a",
           "classification": "P1_public_redistributable", "verified_on": "2026-01-01",
           "contains_personal_data": True,
           "licence": {"verified": True, "terms_url": "https://b", "redistribution_allowed": True}}
    assert any("personal" in e for e in vr.check_sources([src]))
