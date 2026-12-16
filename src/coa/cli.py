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
eval_app = typer.Typer(help="Evaluation.", no_args_is_help=True)
app.add_typer(eval_app, name="eval")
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
    from coa.instruments.sync import sync_instruments
    from coa.registry.sync import RegistryInvalid, sync_sources

    try:
        with connect() as conn:
            r = sync_sources(conn, _root(root))
            ri = sync_instruments(conn, _root(root))
    except RegistryInvalid as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1)
    typer.echo(
        f"sources: {len(r.inserted)} inserted, {len(r.updated)} updated, {len(r.unchanged)} unchanged"
    )
    typer.echo(f"instruments: {len(ri.changed)} written, {len(ri.unchanged)} unchanged")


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


def _retriever(settings, *, need_reranker: bool = True):
    from coa.ingest.embed import BgeM3Embedder
    from coa.search.rerank import BgeReranker
    from coa.search.retrieve import Retriever

    reranker = BgeReranker(device=settings.device) if settings.reranker_enabled() and need_reranker else None
    return Retriever(settings, BgeM3Embedder(device=settings.device), reranker)


@app.command()
def search(
    query: str = typer.Argument(..., help="Question or keywords."),
    mode: str = typer.Option("hybrid", help="hybrid, fts or vector."),
    top_k: int = typer.Option(8, "--top-k"),
    no_rerank: bool = typer.Option(False, "--no-rerank", help="Skip the reranker."),
    source: Optional[list[str]] = typer.Option(None, "--source", help="Restrict to source ids."),
) -> None:
    """Search the evidence and print the top passages with their location."""
    from coa.config import get_settings
    from coa.db import connect

    settings = get_settings()
    retriever = _retriever(settings, need_reranker=not no_rerank)
    with connect() as conn:
        res = retriever.search(conn, query, mode=mode, top_k=top_k, rerank_on=not no_rerank, sources=source)
    for i, h in enumerate(res.hits, 1):
        section = " > ".join(h.section_path)
        score = f"rerank {h.rerank_score:.3f}" if h.rerank_score is not None else f"rrf {h.score:.4f}"
        typer.echo(f"{i}. [{h.source_id} p.{h.page}] {section} ({score})")
        typer.echo(f"   {h.text[:240].replace(chr(10), ' ')}")
    typer.echo(" ".join(f"{k}={v:.0f}" for k, v in res.timings_ms.items()))


@eval_app.command("retrieval")
def eval_retrieval(
    output: Path = typer.Option(Path("reports/retrieval.md"), "--output", "-o"),
    questions: Optional[Path] = typer.Option(None, "--questions"),
    config: Optional[list[str]] = typer.Option(
        None, "--config", help="fts, vector, hybrid, hybrid+rerank (default: all)."
    ),
    k: int = typer.Option(8, "-k"),
    root: Optional[Path] = RootOpt,
) -> None:
    """Compute recall@k and MRR per search configuration and write a Markdown report."""
    from coa.config import EMBEDDING_REVISION, RERANKER_REVISION, get_settings
    from coa.db import connect
    from coa.eval.retrieval import CONFIGS, evaluate, ingested_sources, report, select_questions

    configs = config or list(CONFIGS)
    unknown = set(configs) - set(CONFIGS)
    if unknown:
        typer.echo(f"Unknown configuration(s): {', '.join(sorted(unknown))}", err=True)
        raise typer.Exit(2)
    settings = get_settings()
    qpath = questions or (_root(root) / "eval" / "questions_v0.yaml")
    if "hybrid+rerank" in configs and config is None and not settings.reranker_enabled():
        configs.remove("hybrid+rerank")
        typer.echo("reranker disabled (no GPU or COA_USE_RERANKER=false): skipping hybrid+rerank", err=True)
    if "hybrid+rerank" in configs:
        settings = settings.model_copy(update={"use_reranker": True})
    retriever = _retriever(settings, need_reranker="hybrid+rerank" in configs)
    with connect() as conn:
        available = ingested_sources(conn)
        chosen, skipped = select_questions(qpath, available)
        if not chosen:
            typer.echo("No scorable questions: ingest the v0.1 sources first.", err=True)
            raise typer.Exit(1)
        results = evaluate(conn, retriever, chosen, configs, k)
    meta = {"questions": qpath.name, "sources": ", ".join(sorted(available)),
            "embeddings": f"bge-m3@{EMBEDDING_REVISION[:7]}", "reranker": f"bge-reranker-v2-m3@{RERANKER_REVISION[:7]}",
            "candidates": settings.hybrid_candidates, "rrf_k": settings.rrf_k}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(report(results, skipped, k, meta), encoding="utf-8")
    for cr in results:
        typer.echo(f"{cr.name:14s} recall@{k}={cr.mean('recall'):.3f} MRR={cr.mean('reciprocal_rank'):.3f}")
    typer.echo(f"report -> {output}")


@app.command()
def ask(
    question: str = typer.Argument("", help="Question in natural language (taken from the recording with --replay)."),
    record: Optional[Path] = typer.Option(None, "--record", help="Save model and tool responses as a replay fixture."),
    replay: Optional[Path] = typer.Option(None, "--replay", help="Replay a recorded run (no API, no database)."),
    json_out: bool = typer.Option(False, "--json", help="Print the structured answer as JSON."),
) -> None:
    """Answer a question with citations (source, version, page) and store its trace."""
    import json as _json

    from coa.agent.harness import Agent, Budget, render
    from coa.agent.model import make_client
    from coa.agent.replay import Recording, RecordingModelClient, RecordingTools, ReplayModelClient, ReplayTools
    from coa.agent.tools import DbTools
    from coa.agent.trace import DbTrace, MemoryTrace
    from coa.config import get_settings
    from coa.db import connect

    settings = get_settings()
    if replay:
        rec = Recording.load(replay)
        agent = Agent(ReplayModelClient(rec), ReplayTools(rec), MemoryTrace(), model=rec.model,
                      effort=rec.effort, budget=Budget(**rec.budget), replayed=True)
        answer = agent.ask(rec.question)
    else:
        if not question.strip():
            typer.echo("Give a question, or --replay a recording.", err=True)
            raise typer.Exit(2)
        budget = Budget(settings.agent_max_model_calls, settings.agent_max_total_tokens, settings.agent_max_cost_usd)
        with connect() as conn:
            tools = DbTools(conn, _retriever(settings))
            client, prices = make_client(settings)
            rec = Recording(question, settings.agent_model, settings.agent_effort, budget.__dict__)
            if record:
                client, tools = RecordingModelClient(client, rec), RecordingTools(tools, rec)
            agent = Agent(client, tools, DbTrace(conn), model=settings.agent_model,
                          effort=settings.agent_effort, budget=budget, prices=prices)
            answer = agent.ask(question)
        if record:
            rec.save(record)
            typer.echo(f"recorded -> {record}", err=True)
    typer.echo(_json.dumps(answer.to_dict(), indent=1, ensure_ascii=False) if json_out else render(answer))


@app.command()
def qc(
    report_path: Optional[Path] = typer.Option(None, "--report", help="Write the Markdown report here."),
    allow_drop: Optional[list[str]] = typer.Option(
        None, "--allow-drop", help="Source id whose chunk-count drop is explained and accepted."),
) -> None:
    """Run the blocking ingestion quality checks (non-zero exit on failure)."""
    from coa.db import connect
    from coa.qc import report, run_checks

    with connect() as conn:
        checks = run_checks(conn, set(allow_drop or []))
    md = report(checks)
    if report_path:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(md, encoding="utf-8")
    failed = [c for c in checks if c.blocking and not c.passed]
    for c in checks:
        if c.blocking:
            typer.echo(f"{'PASS' if c.passed else 'FAIL'}  {c.name}: {c.detail}")
    raise typer.Exit(1 if failed else 0)
