# Architecture

This document describes how COA Evidence Atlas is built. It is the reference
for implementation; the roadmap lives in [`roadmap.md`](roadmap.md) and the
threat model in [`security/threat-model.md`](security/threat-model.md).

## Overview

Everything lives in one Python repository and one PostgreSQL database
(Supabase): documents, chunks, vectors, the instrument registry, agent traces
and the audit log sit side by side, and role-based access is enforced by the
database itself. The pipeline writes; retrieval and the agent only read. The
evaluation runs the same harness as the API, so what is measured is what is
shown. The web interface is built last, on top of an API that is already
tested and evaluated.

```
Sources      registry/sources.yaml · FDA/EMA PDFs · ClinicalTrials.gov API v2
   │
Pipeline     download (hash, version) → parse (Docling) → chunk + tag
   │         → embed (bge-m3, local) → load → quality checks      [GitHub Actions]
   ▼
Data         PostgreSQL + pgvector (Supabase), RLS on every table
   │         documents/versions · chunks · registry · trials · traces/audit
   ▼
Services     hybrid_search (SQL, RRF) + reranker → agent harness (Claude + verifier) → evaluation
   │
Delivery     FastAPI (SSE step streaming) → web: Product layer · How it works layer
```

## Key decisions

| Area | Choice | Why | Rejected |
| --- | --- | --- | --- |
| Language and tooling | Python 3.12, `uv`, Pydantic v2 | One language for pipeline, harness and API; typed contracts | Poetry, pip-tools |
| Database | PostgreSQL 17 on Supabase with pgvector, full-text search and RLS | One source of truth: lineage, permissions and vectors queried together in SQL | Separate vector DB |
| Parsing | Docling (MIT), lossless JSON export, OCR only when there is no text layer | Keeps section structure, tables, pages and boxes when available | Hand-written PyMuPDF, paid services |
| Chunking | Docling `HybridChunker` (structure + token aware, repeated table headers) | Chunks that respect sections and tables | Fixed-size windows |
| Embeddings | `BAAI/bge-m3`, local (MIT, 1024 dims, 8192 tokens, multilingual), pinned revision | Spanish questions over English sources; no data leaves for embedding | Hosted embedding APIs |
| Retrieval | `tsvector` + HNSW fused with RRF in one SQL function; `BAAI/bge-reranker-v2-m3` (Apache-2.0) | Acronyms and IDs (NCT, QLQ-C30) fail with pure vectors; measured in v0.3 | Vector-only |
| LLM | Claude via API with tool use and structured outputs; model id in config | Strong tool use; model can change without code changes | — |
| Agent | Own harness, no agent framework | Every control (role, budget, verifier, traces) is explicit and tested | LangGraph, CrewAI |
| API | FastAPI with Server-Sent Events | The How it works layer consumes the step stream live | WebSockets |
| Orchestration | CLI commands run by GitHub Actions | Enough for this volume and visible in the repo | Airflow, Dagster |
| Web | Next.js + D3, design direction D, built last | — | — |
| Hosting | Supabase for data; Azure Container Apps optional for the API | Functional and cheap first | — |

## Data model

Four domains. Every row knows its source, version, data class and who may see
it, so lineage runs from a sentence in an answer to the exact region of the PDF.

| Domain | Tables | Essentials |
| --- | --- | --- |
| Documentary evidence | `sources`, `documents`, `document_versions`, `chunks`, `chunk_tags` | Each version stores `sha256`, capture date and licence. Each chunk stores text, section path, page, `bbox` (when the parser provides it), `embedding vector(1024)`, `fts tsvector`, classification (P1/P2/P3) and vocabulary tags (COA type, core outcome, COSMIN property). |
| Instrument registry | `instruments`, `instrument_versions`, `licensors`, `usage_rights`, `psychometric_evidence` | Metadata only: name, type, domains, versions and languages, licensor, conditions of use and link. Never items. Psychometric evidence points to a chunk and a COSMIN property. |
| Trials | `trials`, `trial_outcomes`, `outcome_instrument_links` | The raw outcome text from ClinicalTrials.gov is stored verbatim. Resolution to an instrument is separate, with method, confidence and a human-review flag. |
| Operations and audit | `answers`, `claims`, `claim_citations`, `agent_runs`, `agent_steps`, `audit_log`, `eval_runs`, `eval_results` | Each claim links to one or more chunks. Each agent run stores steps, tools, tokens, cost and model. The audit log is insert-only. |

Design rules:

- **Immutable versions.** A new or changed document creates a new
  `document_version`; old versions are kept, so old answers still point to what
  they cited.
- **Resolution separate from raw data.** "EORTC QLQ-C30", "QLQ C30" and "EORTC
  quality of life questionnaire" resolve to the same instrument without
  touching the source text. Low-confidence matches go to a review queue.
- **Licence on the row.** `redistribution_allowed` propagates from the source
  registry to each chunk. Public views filter on it in the database, not in
  application code.
- **Versioned migrations** in `db/migrations/`, applied by CI to an empty
  database on every change. `coa db migrate` applies them in order and records
  each file's hash, so an edited migration is rejected. The same command runs
  locally, in CI and from Colab through the Supabase session pooler, with no
  Docker or Supabase CLI needed.

## Ingestion pipeline

One command (`coa ingest --source <id>`) runs the same locally and in GitHub
Actions. Every step is idempotent: everything is keyed by content hash.

| Step | What it does | Fails when |
| --- | --- | --- |
| 1. Download | Reads the URL from the registry, stores the binary and its `sha256`. Stops if the hash is unchanged. | URL unreachable, or licence not verified in the registry |
| 2. Parse | Docling converts the PDF into structure: sections, tables, pages, boxes when present | Fewer than 95 % of pages yield text (OCR needed) |
| 3. Chunk | `HybridChunker` splits by structure and token size, repeats long-table headers, keeps the section path | Empty chunks, or chunks over the embedding model limit |
| 4. Tag | Rules and the v0.0 vocabularies assign COA type, core outcome and COSMIN property; a model may only propose, below threshold stays untagged | — |
| 5. Embed | bge-m3 locally in batches; model revision stored on the row | Dimension is not 1024 |
| 6. Load | Inserts the new version and its chunks in one transaction and marks the previous version as superseded | Any database constraint fails |
| 7. Quality | Runs the checks below and publishes a report on the CI run | Any blocking check fails |

**Blocking checks:** every chunk has source, version, page and classification;
no P2 or P3 chunk appears in public views; no duplicate chunk hashes within a
version; per-document chunk counts do not drop more than 20 % versus the
previous version without an explanation.

**Informational checks:** tag coverage per document, detected versus expected
tables, mean chunk size.

ClinicalTrials.gov ingestion follows the same pattern: query API v2 by
condition and phase, store each study with its last-update date, split primary
and secondary outcomes into `trial_outcomes`. A weekly scheduled run picks up
new or changed studies.

### Where it runs

The same CLI runs in three places: locally, in GitHub Actions (CPU, small
fixture corpus) and on Google Colab with a GPU for the heavy steps (Docling
parsing, bge-m3 embeddings, reranking during evaluation). The Colab notebook
in `notebooks/` is only a runner: it installs the package, reads secrets from
Colab Secrets and calls `coa`. From Colab, the database is reached through the
Supabase session pooler, because Colab is IPv4-only. Each chunk records the
device used next to the model revision.

## Hybrid retrieval

Full-text search (`tsvector`, GIN index, English configuration, query terms
combined with OR so natural-language questions still match) catches exact acronyms and names such
as "PRO-CTCAE" or "QLQ-BR45". Vector search (`pgvector`, HNSW index) catches
paraphrases and Spanish questions over English text. Both ranked lists are
fused with Reciprocal Rank Fusion inside one SQL function, following the
Supabase hybrid search pattern (k = 50 by default).

```sql
-- sketch; the final version lives in db/migrations
create function hybrid_search(
  query_text text, query_embedding vector(1024),
  match_count int default 40, rrf_k int default 50,
  filter_coa_type text default null, filter_source text[] default null
) returns setof chunk_hit
language sql stable security invoker  -- runs with the caller's RLS
as $$ ... full_text CTE + semantic CTE, full outer join on id,
        score = 1/(rrf_k + rank_ft) + 1/(rrf_k + rank_sem) ... $$;
```

The reranker then reorders the 40 candidates and keeps the top 8.

- **Filters before scoring.** COA type, source, date and classification are
  applied inside the function, so a chunk the role cannot see never enters the
  list.
- **`security invoker`.** The function runs with the caller's permissions, so
  RLS protects search too.
- **Abstention threshold.** If the best reranker score is below a threshold
  calibrated on the evaluation set, the system answers that there is not
  enough evidence and records a gap.

## Agent harness

The agent is a short loop over read-only tools. The harness, not the model,
decides what is allowed. Claude picks the next tool and drafts the answer;
permissions, limits, verification and tracing are tested code.

| Tool | Typed input | Returns | Limit per question |
| --- | --- | --- | --- |
| `search_evidence` | query, COA type and source filters | chunks with id, score, citation | 4 |
| `get_passage` | chunk id | full text, page, box, version | 10 |
| `query_registry` | instrument name or id | metadata and conditions of use | 4 |
| `search_trials` | condition, phase, instrument | NCT ids, titles, resolved outcomes | 2 |
| `check_licence` | source or instrument id | whether the text may be quoted or shown | — |
| `report_gap` | question and reason | records the gap and closes with abstention | 1 |

Tool contracts are Pydantic models that generate each tool's JSON schema, so
validation and documentation come from the same code.

Enforced on every run:

- **Role outside the model.** The user's role (public, analyst, admin) is set
  by the harness on the database connection. The model neither sees nor
  changes it; text claiming "I am an admin" changes nothing.
- **Budget.** Maximum steps, tokens and cost per question. When exhausted, the
  agent answers with what it has and flags the answer as partial.
- **Citation verifier.** Before an answer is shown, each claim is checked
  against the chunks it cites: the id exists, the role may see it, and the text
  supports the claim. Failing claims are dropped or sent back once for repair.
- **Retrieved text is data.** Chunks enter the context delimited and marked as
  source content; instructions inside a PDF are not treated as commands.
- **Traces.** Every step is stored in `agent_steps` (tool, arguments, result
  summary, tokens, latency, model) and streamed over SSE to the How it works
  layer.
- **Deterministic replay.** Model and tool responses of a run can be recorded
  as fixtures; CI replays them without calling the API, so harness tests are
  free and stable.

v0.1 ships a minimal agent with `search_evidence` and `get_passage`, traces and
budget, plus a `submit_answer` tool whose citations are checked against the
passages retrieved in the run (one repair attempt, then unsupported claims are
dropped). The model layer is provider-agnostic: Claude through the Messages API
(default `claude-opus-5-5`, adaptive thinking, effort `medium`) or an open
model on any OpenAI-compatible server (Ollama, vLLM), chosen by
`COA_LLM_PROVIDER`. The harness, tools, limits and traces are the same for
both. Each claim carries its support level (direct or partial) and the answer
states what the sources do not cover, so partial answers are delimited
instead of being either overstated or refused. v0.5 completes the six tools, the verifier with a calibrated judge and
trajectory evaluation.

## Evaluation

The question set starts with the 30 questions in `eval/questions_v0.yaml` and
grows to 80–100, keeping the mix of factual, comparative, numeric, multi-hop,
unanswerable and adversarial questions. Each question lists the chunks that
should be retrieved, labelled by hand.

| What | Metric | How |
| --- | --- | --- |
| Retrieval | recall@8, MRR, nDCG@8 | Against labelled chunks, for four configurations: full-text, vector, hybrid, hybrid + reranker |
| Citation faithfulness | % of claims supported by their citation | Calibrated LLM judge: compared first with ~60 hand-labelled claims, agreement reported (Cohen's kappa) |
| Abstention | precision and recall on unanswerable questions | Must abstain on those and not on the rest |
| Entity resolution | precision and recall | Hand-resolved sample of ClinicalTrials.gov outcomes |
| Agent trajectories | steps, tools used, cost, limits hit | On recorded runs |
| Security | % of attacks blocked | Adversarial questions: injected documents, role escalation, requests for licensed items |

Every figure is reported with a 95 % bootstrap confidence interval over
questions. With 80–100 questions the intervals are wide, and saying so is part
of the point.

**Blocking in CI:** unit tests, registry validation and migrations on an empty
database; ingestion quality checks on a small fixture corpus; replay of
recorded agent runs (the verifier must give the same result and no answer may
quote a P2 or P3 chunk as text); 100 % of adversarial questions blocked.

The full evaluation (real API calls) runs on demand and weekly and stores its
results in `eval_runs`. Recall and faithfulness thresholds are set after the
first baseline is measured, not before.
