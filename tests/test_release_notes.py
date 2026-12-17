"""Release notes drive the release workflow: names and draft markers must be right."""
import re
from pathlib import Path

NOTES = Path(__file__).resolve().parent.parent / "docs" / "releases"


def test_release_note_names_and_titles():
    for f in NOTES.glob("*.md"):
        assert re.fullmatch(r"v\d+\.\d+\.\d+", f.stem), f.name
        first = next(l for l in f.read_text(encoding="utf-8").splitlines() if not l.startswith("<!--"))
        assert first.startswith(f"# {f.stem} "), f"{f.name}: first heading must start with '# {f.stem} '"


def test_unmeasured_versions_are_drafts():
    for f in NOTES.glob("*.md"):
        text = f.read_text(encoding="utf-8")
        if "awaiting labels" in text or "pending first run" in text:
            assert "status: draft" in text, f"{f.name} has unmeasured results but is not marked draft"
