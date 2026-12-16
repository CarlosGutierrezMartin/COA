"""Command line interface: ``coa``."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from coa import __version__
from coa.paths import repo_root

app = typer.Typer(help="COA Evidence Atlas command line.", no_args_is_help=True)
registry_app = typer.Typer(help="Source and instrument registry.", no_args_is_help=True)
app.add_typer(registry_app, name="registry")

RootOpt = typer.Option(None, "--root", help="Repository root (default: auto-detect).")


def _root(root: Optional[Path]) -> Path:
    return root.resolve() if root else repo_root()


@app.command()
def version() -> None:
    """Print the package version."""
    typer.echo(__version__)


@registry_app.command("validate")
def registry_validate(root: Optional[Path] = RootOpt) -> None:
    """Check governance rules on the registry, vocabularies and eval set."""
    from coa.registry.validate import validate

    errors = validate(_root(root))
    for e in errors:
        typer.echo(f"ERROR {e}", err=True)
    typer.echo(f"{len(errors)} error(s)")
    raise typer.Exit(1 if errors else 0)
