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
trials_app = typer.Typer(help="ClinicalTrials.gov studies (breast cancer, phase 3, interventional).")
app.add_typer(trials_app, name="trials")
review_app = typer.Typer(help="Review queue for low-confidence instrument links.", no_args_is_help=True)
app.add_typer(review_app, name="review")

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
    rechunk: bool = typer.Option(
        False, "--rechunk",
        help="Skip the download and re-run parse, embed and load on the latest version "
             "(re-chunks it if its chunks came from an older chunker).",
    ),
) -> None:
    """Run the ingestion pipeline for one source."""
    from coa.config import get_settings
    from coa.db import connect
    from coa.ingest import pipeline
    from coa.ingest.download import IngestRefused
    from coa.ingest.parse import ParseQualityError
    import httpx

    settings = get_settings()
    data_dir = _data_dir()
    steps = [s for s in Step] if step is None else [step]
    if rechunk:
        steps = [s for s in steps if s != Step.download]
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
                    note = f"; replaced {lr.replaced} chunks from an older chunker" if lr.replaced else ""
                    typer.echo(f"[load] {source}: {lr.inserted} chunks loaded; superseded {lr.superseded or '-'}{note}")
    except (IngestRefused, ParseQualityError) as exc:
        typer.echo(f"ERROR {exc}", err=True)
        raise typer.Exit(2)
    except httpx.HTTPError as exc:
        typer.echo(
            f"ERROR download of '{source}' failed: {exc}. If the site blocks automated "
            "downloads, save the file from a browser and run again with --file path/to/file.",
            err=True,
        )
        raise typer.Exit(3)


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
    experiment: Optional[str] = typer.Option(
        None, "--experiment", help="Run a pre-registered experiment from docs/experiments/ (e.g. fusion-2026-12)."
    ),
    root: Optional[Path] = RootOpt,
) -> None:
    """Compute recall@k and MRR per search configuration and write a Markdown report."""
    from coa.config import EMBEDDING_REVISION, RERANKER_REVISION, get_settings
    from coa.db import connect
    from coa.eval.retrieval import CONFIGS, EXPERIMENTS, evaluate, ingested_sources, report, select_questions

    table = CONFIGS
    if experiment:
        if experiment not in EXPERIMENTS:
            typer.echo(f"Unknown experiment {experiment!r}; known: {', '.join(EXPERIMENTS)}", err=True)
            raise typer.Exit(2)
        table = EXPERIMENTS[experiment]
        if output == Path("reports/retrieval.md"):
            output = Path(f"reports/experiment-{experiment}.md")
    configs = config or list(table)
    unknown = set(configs) - set(table)
    if unknown:
        typer.echo(f"Unknown configuration(s): {', '.join(sorted(unknown))}", err=True)
        raise typer.Exit(2)
    settings = get_settings()
    v1 = _root(root) / "eval" / "v1"
    qpath = questions or (v1 if v1.is_dir() else _root(root) / "eval" / "questions_v0.yaml")
    reranked = [c for c in configs if table[c].get("rerank_on")]
    if reranked and config is None and not settings.reranker_enabled():
        configs = [c for c in configs if c not in reranked]
        typer.echo(f"reranker disabled (no GPU or COA_USE_RERANKER=false): skipping {', '.join(reranked)}", err=True)
        reranked = []
    if reranked:
        settings = settings.model_copy(update={"use_reranker": True})
    retriever = _retriever(settings, need_reranker=bool(reranked))
    with connect() as conn:
        available = ingested_sources(conn)
        chosen, skipped = select_questions(qpath, available)
        if not chosen:
            typer.echo("No scorable questions: ingest the v0.1 sources first.", err=True)
            raise typer.Exit(1)
        results = evaluate(conn, retriever, chosen, configs, k, table=table)
    meta = {**({"experiment": experiment} if experiment else {}), "questions": qpath.name, "sources": ", ".join(sorted(available)),
            "embeddings": f"bge-m3@{EMBEDDING_REVISION[:7]}", "reranker": f"bge-reranker-v2-m3@{RERANKER_REVISION[:7]}",
            "candidates": settings.hybrid_candidates, "rrf_k": settings.rrf_k,
            **({} if experiment else {"fts": settings.fts_ranking, "fts_weight": settings.fts_weight})}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(report(results, skipped, k, meta, chunk_level=qpath.is_dir(), halves=bool(experiment)),
                      encoding="utf-8")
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


def _attribution(conn) -> None:
    from coa.instruments.report import data_freshness
    from coa.trials.ingest import ATTRIBUTION, MODIFICATIONS

    n, last = data_freshness(conn)
    typer.echo(f"\n{ATTRIBUTION} {n} studies; data processed on {last or '-'}.")
    typer.echo(f"Modifications: {MODIFICATIONS}")


@trials_app.callback(invoke_without_command=True)
def trials(
    ctx: typer.Context,
    instrument: Optional[str] = typer.Option(None, "--instrument", help="Registry instrument id."),
) -> None:
    """List trials that declare an instrument, with the outcome text as registered."""
    if ctx.invoked_subcommand is not None:
        return
    if not instrument:
        typer.echo(ctx.get_help())
        raise typer.Exit(0)
    from coa.db import connect
    from coa.instruments.report import trials_for_instrument

    with connect() as conn:
        if not conn.execute("select 1 from instruments where id = %s", (instrument,)).fetchone():
            typer.echo(f"ERROR unknown instrument {instrument!r}; see `coa instruments`", err=True)
            raise typer.Exit(2)
        rows = trials_for_instrument(conn, instrument)
        ncts = sorted({r.nct_id for r in rows})
        typer.echo(f"{instrument}: {len(ncts)} trial(s), {len(rows)} outcome(s)")
        for r in rows:
            note = "" if r.review_status == "auto_accepted" else " [accepted by reviewer]"
            typer.echo(f"{r.nct_id}  {r.kind:<9}  {r.measure}{note}")
            if r.time_frame:
                typer.echo(f"{'':13}time frame: {r.time_frame}")
        _attribution(conn)


@trials_app.command("ingest")
def trials_ingest(
    max_pages: Optional[int] = typer.Option(None, "--max-pages", help="Stop after this many API pages."),
    from_file: Optional[Path] = typer.Option(None, "--from-file", help="Read API v2 JSON pages from a file instead of the network."),
) -> None:
    """Fetch phase 3 interventional breast cancer trials from ClinicalTrials.gov API v2."""
    import json

    from coa.db import connect
    from coa.trials.ingest import fetch_studies, ingest

    if from_file:
        body = json.loads(from_file.read_text(encoding="utf-8"))
        studies = body.get("studies", []) if isinstance(body, dict) else body
    else:
        studies = fetch_studies(max_pages=max_pages)
    with connect() as conn:
        r = ingest(conn, studies, on_progress=lambda n: typer.echo(f"  {n} studies read"))
        typer.echo(
            f"trials: {len(r.inserted)} inserted, {len(r.updated)} updated, "
            f"{len(r.unchanged)} unchanged, {len(r.rejected)} rejected"
        )
        for e in r.rejected[:20]:
            typer.echo(f"  rejected: {e}", err=True)
        _attribution(conn)


@app.command()
def resolve(
    threshold: float = typer.Option(0.95, "--threshold", min=0.0, max=1.0, help="Auto-accept at or above this confidence."),
) -> None:
    """Link outcome text to registry instruments; low-confidence links go to review."""
    from coa.db import connect
    from coa.instruments.resolve import resolve_all

    with connect() as conn:
        r = resolve_all(conn, threshold=threshold)
    typer.echo(
        f"{r.outcomes} outcomes, {r.links} links: {r.auto_accepted} auto-accepted, "
        f"{r.pending} pending review, {r.reviewed} decided by a reviewer; "
        f"{r.written} written, {r.deleted} removed"
    )


@review_app.command("export")
def review_export(out: Path = typer.Argument(..., help="CSV file to write.")) -> None:
    """Write pending links to CSV; fill the decision column with accepted or rejected."""
    from coa.db import connect
    from coa.instruments.review import export_pending

    with connect() as conn:
        n = export_pending(conn, out)
    typer.echo(f"{n} pending (text, instrument) pair(s) written to {out}")


@review_app.command("import")
def review_import(
    file: Path = typer.Argument(..., exists=True, help="CSV produced by `coa review export`, filled in."),
    reviewer: str = typer.Option(..., "--reviewer", help="Who made the decisions."),
) -> None:
    """Record a person's decisions. Nothing is written if any row is invalid."""
    from coa.db import connect
    from coa.instruments.review import ReviewFileError, import_decisions

    try:
        with connect() as conn:
            r = import_decisions(conn, file, reviewer)
    except ReviewFileError as exc:
        typer.echo(f"ERROR {exc}", err=True)
        raise typer.Exit(2)
    typer.echo(f"{r.recorded} decision(s) recorded, {r.skipped_blank} blank row(s) skipped")


@app.command()
def instruments() -> None:
    """Instruments with licence state, licensor and how many trials declare them."""
    from coa.db import connect
    from coa.instruments.report import instrument_rows

    with connect() as conn:
        rows = instrument_rows(conn)
        typer.echo(f"{'instrument':<16} {'type':<6} {'primary':>7} {'second.':>7} {'trials':>6} {'review':>6}  licensor / licence")
        for r in rows:
            typer.echo(
                f"{r.id:<16} {r.coa_type:<6} {r.primary_trials:>7} {r.secondary_trials:>7} {r.any_trials:>6} "
                f"{r.pending:>6}  {r.licensor or '-'} / {r.licence}"
            )
        typer.echo("Counts are distinct NCT ids with a resolved link (automatic or accepted by a reviewer).")
        _attribution(conn)


@eval_app.command("resolution-sample")
def eval_resolution_sample(
    out: Path = typer.Argument(Path("eval/resolution_sample.csv")),
    per_stratum: int = typer.Option(40, "--per-stratum"),
    seed: int = typer.Option(0, "--seed"),
) -> None:
    """Draw a stratified sample of outcomes for a person to label (predictions hidden)."""
    from coa.db import connect
    from coa.eval.resolution import draw_sample, key_path

    with connect() as conn:
        key = draw_sample(conn, out, per_stratum=per_stratum, seed=seed)
    typer.echo(f"{len(key['items'])} outcomes written to {out}; key in {key_path(out)}")
    typer.echo("Fill true_instruments with registry ids separated by ';' (or 'none'), then run `coa eval resolution`.")


@eval_app.command("resolution")
def eval_resolution(
    sample: Path = typer.Argument(Path("eval/resolution_sample.csv"), exists=True),
    output: Path = typer.Option(Path("reports/resolution.md"), "--output", "-o"),
    seed: int = typer.Option(0, "--seed"),
    labelled_by: str = typer.Option(..., "--labelled-by", help="Who labelled the sample, as it should appear in the report."),
) -> None:
    """Precision and recall of instrument resolution on the labelled sample, with 95 % CIs."""
    from coa.eval.resolution import LabelError, report, score
    from coa.instruments.sync import load_instruments

    # No database needed: the key file next to the sample holds the predictions.
    known = {i["id"] for i in load_instruments(_root(None))}
    try:
        sc = score(sample, known, seed=seed)
    except LabelError as exc:
        typer.echo(f"ERROR {exc}", err=True)
        raise typer.Exit(2)
    output.parent.mkdir(parents=True, exist_ok=True)
    meta = {"sample": sample.name, "labels": labelled_by}
    output.write_text(report(sc, meta), encoding="utf-8")
    typer.echo(report(sc, meta))
