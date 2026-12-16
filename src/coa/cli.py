"""Command line interface: ``coa``."""
from __future__ import annotations

from pathlib import Path
from enum import Enum
from typing import Optional

import typer

from coa import __version__
from coa.paths import repo_root

app = typer.Typer(help="COA Evidence Atlas command line.", no_args_is_help=True)
registry_app = typer.Typer(help="Source and instrument registry.", no_args_is_help=True)
app.add_typer(registry_app, name="registry")
db_app = typer.Typer(help="Database schema.", no_args_is_help=True)
app.add_typer(db_app, name="db")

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


@registry_app.command("sync")
def registry_sync(root: Optional[Path] = RootOpt) -> None:
    """Validate the registry, then upsert registry/sources.yaml into the database."""
    from coa.db import connect
    from coa.registry.sync import RegistryInvalid, sync_sources

    try:
        with connect() as conn:
            r = sync_sources(conn, _root(root))
    except RegistryInvalid as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1)
    typer.echo(
        f"sources: {len(r.inserted)} inserted, {len(r.updated)} updated, {len(r.unchanged)} unchanged"
    )


@db_app.command("migrate")
def db_migrate(root: Optional[Path] = RootOpt) -> None:
    """Apply pending migrations from db/migrations."""
    from coa.db import connect, migrate

    with connect(register_vector=False) as conn:
        applied = migrate(conn, _root(root) / "db" / "migrations")
    typer.echo(f"applied {len(applied)} migration(s): {', '.join(applied) or '-'}")


class Step(str, Enum):
    download = "download"
    parse = "parse"
    embed = "embed"
    load = "load"


def _embedder(settings):
    from coa.ingest.embed import BgeM3Embedder

    return BgeM3Embedder(device=settings.device)


def _data_dir() -> Path:
    from coa.config import get_settings

    return Path(get_settings().data_dir)


@app.command()
def ingest(
    source: str = typer.Option(..., "--source", help="Source id from registry/sources.yaml."),
    step: Optional[Step] = typer.Option(None, "--step", help="Run only this step (default: all)."),
    file: Optional[Path] = typer.Option(None, "--file", help="Use a local copy instead of downloading."),
) -> None:
    """Run the ingestion pipeline for one source."""
    from coa.config import get_settings
    from coa.db import connect
    from coa.ingest import pipeline
    from coa.ingest.download import IngestRefused
    from coa.ingest.parse import ParseQualityError

    settings = get_settings()
    data_dir = _data_dir()
    steps = [s for s in Step] if step is None else [step]
    try:
        with connect() as conn:
            if Step.download in steps:
                r = pipeline.step_download(conn, source, data_dir, file)
                state = "new version" if r.created else "unchanged"
                typer.echo(f"[download] {r.source_id}: {state} (version {r.version_id}, sha256 {r.sha256[:12]})")
            ref = pipeline.latest_version(conn, source, data_dir)
            if Step.parse in steps:
                chunks = pipeline.step_parse(conn, ref, data_dir, settings.chunk_max_tokens)
                pages = {c.page for c in chunks}
                typer.echo(f"[parse] {source}: {len(chunks)} chunks over {len(pages)} pages")
            if Step.embed in steps:
                es = pipeline.step_embed(ref, data_dir, lambda: _embedder(settings))
                typer.echo(f"[embed] {source}: {len(es.vectors)} vectors ({es.model}@{es.revision[:8]} on {es.device})")
            if Step.load in steps:
                lr = pipeline.step_load(conn, ref, data_dir)
                if lr.skipped:
                    typer.echo(f"[load] {source}: version {lr.version_id} already loaded, nothing to do")
                else:
                    typer.echo(f"[load] {source}: {lr.inserted} chunks loaded; superseded {lr.superseded or '-'}")
    except (IngestRefused, ParseQualityError) as exc:
        typer.echo(f"ERROR {exc}", err=True)
        raise typer.Exit(2)
