# Roadmap

The project grows by versions, without dates. Each version is a complete
deliverable within its scope: it works end to end, CI is green, it is
documented, and its demo is reproducible with one command. The next version
extends the previous one without rewriting it.

Each version is a [GitHub milestone](https://github.com/CarlosGutierrezMartin/COA/milestones)
and is tagged when it closes.

## Scope for now

Breast cancer only; public regulatory and registry sources in English;
read-only; a static, zero-cost public demo (see
[architecture.md](architecture.md#demo-approach-static-and-zero-cost)). Everything else waits until after v1.0.

## Built to scale from day one

- The indication and the corpus are configuration (the YAML registry), not
  code. Adding another tumour means adding sources and vocabulary, not
  touching the pipeline.
- The schema already has room for several indications, document versions and
  languages.
- Agent tool contracts and the API are versioned, so they can grow without
  breaking what exists.
- Each component (ingestion, search, harness, API, web) can be replaced on its
  own behind its interface.

## Versions

| Version | Delivers | What you can show | Done when |
| --- | --- | --- | --- |
| v0.0 Foundations (done) | Source and instrument registry, vocabularies, data classification, 30 questions, CI | The repository and its validation | CI green on `main` |
| v0.1 Cited answers | Schema and migrations; ingestion of 3 guidances (FDA core PROs, FDA PFDD 3, EMA Appendix 2) with quality checks; `hybrid_search`; minimal agent with 2 tools, model adapter and traces; `coa ask`; Colab runner | A question in the terminal with an answer cited to page and version, and its trace | Recall@8 baseline measured on the 30 questions; re-running ingestion duplicates nothing |
| v0.2 Instrument map | Registry with licensors and usage rights; ClinicalTrials.gov ingestion (breast, phase 3); entity resolution with review queue; graph of instruments, domains, outcomes and trials | Which instruments phase 3 breast cancer trials use, linked to each NCT | Every instrument has a verified licence or is flagged unverified; resolution precision measured on a hand-reviewed sample |
| v0.3 Measured | Corpus grown to 12–15 public documents (licences verified first) so that ranking matters; 80–100 questions with chunk-level labels written on that corpus; four search configurations compared (plus CAG if the corpus fits); calibrated judge; report with confidence intervals | A reproducible evaluation report | The search configuration is chosen by data |
| v0.4 Governed and careful | Roles and RLS; pgTAP tests; threat model with tests; audit; health answer policy with support levels; intended purpose and regulatory framing documented | The same question asked by two roles, and a well-delimited partial answer | Every threat-model row has a passing CI test; zero partially incorrect claims in the reviewed evaluation set |
| v0.5 Full agent and export | Six tools; verifier with support levels; budgets; deterministic replay; trajectory evaluation; open model vs Claude table; `coa export` with answers, traces, metrics and page images | The static data bundle that will feed the site | CI replays recorded runs without calling any model; 100 % of adversarial questions blocked; every exported answer has a recorded review |
| v1.0 Showcase | Static Astro site with the six showcase pieces, Product and How it works layers, light glass style; free hosting; case study; short video | The public demo | Performance budget met in CI; How it works replays the real trace of each question; an outsider understands it in two minutes |

**Cut rule.** If something does not fit in a version, it moves to the next
one. Evaluation and governance are never cut: they are what makes the project
different.

**Review points:** when v0.1 closes (does the vertical slice convince?) and
when v0.3 closes (do the numbers support the story?). If retrieval is weak, it
is improved before moving on.

**After v1.0, to grow:** another oncology indication by adding its sources to
the registry; more public sources (for example EMA public assessment
reports); questions and answers in more languages; an alternative deployment
on Azure.

## v0.1 backlog

Tracked as issues in the v0.1 milestone, in the order they should be done.

1. Move the repo to `uv` with a `src/coa/` layout and a `coa` CLI (Typer).
2. Local Supabase via the CLI and first migration: `sources`, `documents`,
   `document_versions`, `chunks` with `vector(1024)`, `tsvector` and indexes.
3. Load the v0.0 YAML registry into `sources` with its licence.
4. Download with hashing and versioning.
5. Parsing with Docling and chunking with `HybridChunker`.
6. bge-m3 embeddings in batches with the model revision on the row.
7. `hybrid_search` SQL function with RRF and filters.
8. bge-reranker-v2-m3 over the candidates.
9. Retrieval evaluation script (recall@8, MRR) on the 30 questions.
10. Minimal agent: Claude loop with `search_evidence` and `get_passage`,
    budget and traces in `agent_runs` and `agent_steps`.
11. Record and replay a run as a fixture.
12. Blocking ingestion quality checks.
13. Release docs and README for v0.1.
14. Colab GPU runner: a thin notebook that runs the same `coa` CLI on a GPU
    for parsing and embeddings, with secrets in Colab Secrets.
