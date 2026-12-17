"""Locate the repository root (where registry/sources.yaml lives)."""
from __future__ import annotations

import os
from pathlib import Path


def repo_root(start: Path | None = None) -> Path:
    """Return the project root.

    Order: ``COA_ROOT`` env var, then the first parent of ``start`` (default: cwd)
    that contains ``registry/sources.yaml``.
    """
    env = os.environ.get("COA_ROOT")
    if env:
        return Path(env).resolve()
    here = (start or Path.cwd()).resolve()
    for candidate in (here, *here.parents):
        if (candidate / "registry" / "sources.yaml").is_file():
            return candidate
    raise FileNotFoundError(
        "Could not find registry/sources.yaml. Run from the repository or set COA_ROOT."
    )
