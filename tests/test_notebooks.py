"""Notebooks are committed without outputs or secrets."""
import json
import re

from tests.conftest import ROOT

SECRET_PATTERNS = [
    re.compile(r"postgres(ql)?://[^\s\"']*:[^\s\"'@]+@"),  # URL with a password
    re.compile(r"sk-ant-[A-Za-z0-9_-]{10,}"),
    re.compile(r"hf_[A-Za-z0-9]{20,}"),
]


def test_notebooks_have_no_outputs_or_secrets():
    notebooks = sorted((ROOT / "notebooks").glob("*.ipynb"))
    assert notebooks
    for nb_path in notebooks:
        text = nb_path.read_text(encoding="utf-8")
        nb = json.loads(text)
        for cell in nb["cells"]:
            if cell["cell_type"] == "code":
                assert cell.get("outputs") == [], f"{nb_path.name}: outputs not cleared"
                assert cell.get("execution_count") is None, f"{nb_path.name}: execution count kept"
        for pat in SECRET_PATTERNS:
            assert not pat.search(text), f"{nb_path.name}: looks like a secret ({pat.pattern})"
