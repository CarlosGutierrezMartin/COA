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
shown. The public demo is not a chat: it is a static, zero-cost showcase built
from results that this same system computes ahead of time.

```
Sources      registry/sources.yaml · FDA/EMA PDFs · ClinicalTrials.gov API v2
   │
Pipeline     download (hash, version) → parse (Docling) → chunk + tag
   │         → embed (bge-m3, local) → load → quality checks      [GitHub Actions]
   ▼
Data         PostgreSQL + pgvector (Supabase), RLS on every table
   │         documents/versions · chunks · registry · trials · traces/audit
   ▼
Services     hybrid_search (SQL, RRF) + reranker → agent harness (LLM + verifier) → evaluation
   │
Delivery     coa export (JSON, traces, highlighted page images) → static web:
             Product layer · How it works layer
```

## Demo approach: static and zero-cost

A website where anyone asks a model questions sets nobody apart, and costs
money on every visit. The demo is a guided narrative over a set of questions
picked from the evaluation set. Everything it shows (answers, citations,
traces, metrics, graph) is produced by the real system when the site is
built, and served as static files. Nothing calls a model when someone visits.

**Is an LLM needed?** Only to draft the cited synthesis and to choose the
agent's steps. Search, the registry, the graph, retrieval evaluation and
governance use none. The model runs once, at build time:

- **Runtime cost: zero.** Static site on free hosting.
- **Build cost: zero by default.** The harness has a model adapter; by
  default it uses an open-weights model on a Colab GPU. Claude is optional,
  on a small sample with a fixed budget the harness enforces, to produce the
  comparison table.
- **Prompt injection and leakage remain covered.** They are tested in the
  pipeline that builds the demo, and the attack lab shows them.

**What about CAG?** Cache-augmented generation preloads the whole corpus into
the model's context and reuses that cache for every question; it works when
the knowledge base is small and fixed ([Chan et al., 2024](https://arxiv.org/abs/2412.15605)).
It does not replace retrieval here: citing a PDF region requires knowing which
chunk was used; role and licence filters must act before the model sees the
text, and with CAG it sees everything; the corpus grows with trials. It is
still a good extra configuration to compare: if the v0.1 corpus fits the open
model's context, RAG vs CAG is measured in v0.3.

**The six showcase pieces (v1.0):**

| Piece | What it shows |
| --- | --- |
| From PDF to claim | Each citation opens the original page with the region highlighted and full lineage: source, version, chunk, claim, hash |
| Search vs search | The same question with full-text, vector, hybrid and hybrid + reranker (and CAG if measured); results reorder with an animation next to real recall and MRR |
| Careful answers | Every claim with its support level; partial answers delimited (what the corpus covers and what it does not); gaps marked on the map |
| Attack lab | A PDF with a hidden instruction, a role without permission, an attempt to extract licensed items; each blocked, with the test that guarantees it |
| Harness in view | The agent trace replayed step by step: tools, policies, tokens, citation checks; next to it, open model vs Claude on quality, cost and latency |
| The map as a graph | Instruments, domains, core outcomes and trials connected; multi-hop questions walk the graph |

Every published answer carries a "reviewed" mark: it is checked by a person
against a checklist before publishing, and reviewer, date and version are
recorded.

## Key decisions

| Area | Choice | Why | Rejected |
| --- | --- | --- | --- |
| Language and tooling | Python 3.12, `uv`, Pydantic v2 | One language for pipeline, harness and API; typed contracts | Poetry, pip-tools |
| Database | PostgreSQL 17 on Supabase (free tier) with pgvector, full-text search and RLS; used at build time only | One source of truth: lineage, permissions and vectors queried together in SQL | Separate vector DB |
| Parsing | Docling (MIT), lossless JSON export, OCR only when there is no text layer | Keeps section structure, tables, pages and boxes when available | Hand-written PyMuPDF, paid services |
| Chunking | Docling `HybridChunker` (structure + token aware, repeated table headers) | Chunks that respect sections and tables | Fixed-size windows |
| Embeddings | `BAAI/bge-m3`, local or on Colab (MIT, 1024 dims, 8192 tokens, multilingual), pinned revision | Spanish questions over English sources; no data leaves for embedding | Hosted embedding APIs |
| Retrieval | `tsvector` + HNSW fused with RRF in one SQL function; `BAAI/bge-reranker-v2-m3` (Apache-2.0) | Acronyms and IDs (NCT, QLQ-C30) fail with pure vectors; CAG measured as an alternative in v0.3 | Vector-only; CAG as a replacement |
| LLM | Model adapter: open-weights model on Colab by default; Claude optional, on a sample with a fixed budget | Zero cost by default and a measured comparison instead of a preference | A single paid provider |
| Agent | Own harness, no agent framework | Every control (role, budget, verifier, traces) is explicit and tested | LangGraph, CrewAI |
| Delivery | `coa export` writes per-question JSON, traces and highlighted page images; FastAPI only locally for development | Zero cost and no attack surface in production | A live public API |
| Orchestration | CLI commands run by GitHub Actions | Enough for this volume and visible in the repo | Airflow, Dagster |
| Web | Astro static site, React islands only where there is interaction, D3 by module, light glass style | Astro ships no JavaScript by default: fast load with a premium finish | Next.js with a server, Streamlit |
| Hosting | Free static hosting (GitHub Pages or Cloudflare Pages) | Zero cost; Azure stays an optional future extra | Always-on server |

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

Full-text results are ranked with Okapi BM25 (k1 = 1.2, b = 0.75) computed in
SQL from the chunk `tsvector`s (migration 0008). Document frequencies and the
average length are computed per query over the chunks the caller may see, so
there are no statistics tables to keep in step and RLS still applies.
Postgres's own `ts_rank_cd` has no inverse document frequency: in this corpus
words such as *FDA*, *patient* or *PRO* occur in most chunks and drowned the
informative ones. The switch was decided by a pre-registered experiment
(`docs/experiments/2026-12-fts-and-fusion.md`); `ts_rank_cd` remains available
for comparison, and the full-text weight in fusion is a parameter.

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
  summary, tokens, latency, model) and exported to be replayed step by step
  in the How it works layer.
- **Deterministic replay.** Model and tool responses of a run can be recorded
  as fixtures; CI replays them without calling the API, so harness tests are
  free and stable.

**Model adapter.** The loop does not know which model is behind it. An
adapter maps tools and messages to each provider: an open-weights model served
on Colab and the Claude API. Every trace records model, version and tokens,
so the comparison table comes from the same runs that are shown. The specific
open model is chosen in v0.5 by evaluation, among those with a permissive
licence that fit a Colab GPU.

v0.1 ships a minimal agent with `search_evidence` and `get_passage`, traces and
budget, plus a `submit_answer` tool whose citations are checked against the
passages retrieved in the run (one repair attempt, then unsupported claims are
dropped). The model layer is provider-agnostic, chosen by `COA_LLM_PROVIDER`: by
default an open-weights model on any OpenAI-compatible server (Ollama or vLLM,
for example on Colab), or Claude through the Messages API (`claude-opus-5-5`,
adaptive thinking, effort `medium`) when a key is configured. The harness, tools, limits and traces are the same for
both. Each claim carries a support level from
[`governance/health-answers.md`](governance/health-answers.md) (verbatim,
supported or partial; unsupported claims are removed) and the answer states
what the sources do not cover, so partial answers are delimited instead of
being either overstated or refused. In v0.1 the model proposes the level; the
v0.5 verifier assigns it. v0.5 completes the six tools, the verifier with a calibrated judge and
trajectory evaluation.

## Evaluation

The question set started with the 30 questions in `eval/questions_v0.yaml`
(source-level labels). From v0.3 it lives in `eval/v1/`, one file per source
plus cross-source and unanswerable sets, keeping the mix of factual,
comparative, numeric, multi-hop, unanswerable and adversarial questions. Each
answerable question names its relevant passages by a short verbatim anchor
(`{source, anchor}`); a retrieved chunk is relevant when its normalised text
contains the anchor, so labels survive re-chunking. Anchors are checked against
the loaded corpus, drafted by Claude from the source text and reviewed by the
repository author before results are published.

Questions about a document's own date or status (when it was issued, whether
it is a draft) have type `metadata`. The answer comes from the source registry
(`registry_field`), which the product shows next to every citation, so these
questions are not scored as retrieval. They keep their anchor to record where
the document states it. Changing a question's type is recorded with its reason
in the commit that changes it.

Retrieval experiments are pre-registered in `docs/experiments/` (variants,
fixed parameters and decision rule) before they are run.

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

Answer policy for health-related content: [`governance/health-answers.md`](governance/health-answers.md).
Regulatory framing: [`governance/regulatory.md`](governance/regulatory.md).
Visual direction and performance budget: [`design.md`](design.md).
