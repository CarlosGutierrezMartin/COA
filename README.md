# COA Evidence Atlas

A governed, citation-first knowledge base for **Clinical Outcome Assessments
(COAs) in breast cancer**, built only from public sources. It answers questions
in natural language where every claim links to the exact passage (and page
region) that supports it, and it says so explicitly when the corpus has no
evidence.

> Personal portfolio project. Not affiliated with any company. The system maps
> evidence; it does **not** give clinical advice or recommend instruments or
> treatments. Intended purpose: regulatory and methodological information for
> clinical development teams, not decisions about individual patients.

## Why

Choosing which patient-reported outcomes to measure in a trial, and with which
instruments, means cross-checking regulatory guidance, item libraries, patient
experience reports and trial registries. The information is scattered, it
changes over time, and every statement must be defensible to a regulator. This
project automates collecting, structuring and retrieving that evidence while
keeping its provenance, licence and quality visible.

## Principles

1. **Traceable:** source → version → chunk → claim, with hashes and dates.
2. **Licence-aware:** licensed instruments (PRO-CTCAE, EORTC, FACIT) are stored
   as metadata and links only; their items are never indexed or shown.
3. **Access-controlled:** role-based access enforced at retrieval time.
4. **Measured:** retrieval, citation faithfulness and gap detection are
   evaluated on a question set written before indexing.
5. **Honest about gaps and staleness.**

## Roadmap

The project grows by versions, without dates; each one works end to end and
extends the previous one. Details, scope and acceptance criteria:
[`docs/roadmap.md`](docs/roadmap.md). Design: [`docs/architecture.md`](docs/architecture.md).
Threat model: [`docs/security/threat-model.md`](docs/security/threat-model.md).

| Version | Delivers |
| --- | --- |
| v0.0 Foundations (done) | Source registry, vocabularies, data classification, eval questions, CI |
| v0.1 Cited answers (in review) | Ingestion of 3 guidances, hybrid search, minimal agent with traces, `coa ask` |
| v0.2 Instrument map (in review) | Instrument registry, ClinicalTrials.gov ingestion, entity resolution |
| v0.3 Measured | 80–100 questions, four search configurations, report with confidence intervals |
| v0.4 Governed and careful | Roles and RLS, threat model tests, audit, health answer policy |
| v0.5 Full agent and export | Six tools, citation verifier, budgets, replay, open model vs Claude, static export |
| v1.0 Showcase | Static, zero-cost site with Product and How it works layers |

## Repository layout

```
registry/sources.yaml          # every source, with verified licence and classification
registry/instruments.yaml      # instrument metadata (never items)
registry/vocabulary/           # core outcomes, COA types, COSMIN properties
db/migrations/                 # versioned SQL schema, hybrid_search
notebooks/colab_runner.ipynb   # thin GPU runner for the same CLI
docs/architecture.md           # system design
docs/roadmap.md                # versions and acceptance criteria
docs/governance/               # data classification and handling rules
docs/security/                 # threat model
eval/v1/                       # evaluation questions with chunk-level anchors (v0.3)
eval/questions_v0.yaml         # first 30 questions, source-level (v0.1)
src/coa/                       # package and `coa` CLI
```

## Run v0.1 end to end

Requires [uv](https://docs.astral.sh/uv/) and a PostgreSQL database with
pgvector (a Supabase project works as is).

### 1. Install and configure

```bash
uv sync --extra dev --extra ml     # ml: Docling, bge-m3, reranker (several GB on first use)
cp .env.example .env               # then fill in the values
```

`.env` holds `COA_DATABASE_URL` (Supabase: *Connect > Session pooler*). An LLM
is only needed for `coa ask`, and the layer is model-agnostic: Claude
(`ANTHROPIC_API_KEY`, or `ant auth login`) or an open model on any
OpenAI-compatible server such as Ollama or vLLM (`COA_LLM_PROVIDER=openai_compatible`).
Never commit `.env`.

### 2. Schema and registry

```bash
uv run coa db migrate              # applies db/migrations in order
uv run coa registry sync           # validates and loads registry/sources.yaml
```

### 3. Ingest the three v0.1 guidances

Parsing and embeddings are much faster on a GPU: run
[`notebooks/colab_runner.ipynb`](notebooks/colab_runner.ipynb) on Google Colab
(it calls the same commands), or locally:

```bash
for s in fda-core-pros-2024 fda-pfdd3-2025 ema-pro-oncology-appendix2; do
  uv run coa ingest --source "$s"   # download -> parse -> embed -> load; safe to re-run
done
uv run coa qc --report reports/qc.md
```

If a site refuses the automated download, save the PDF from a browser and pass
`--file path/to.pdf`.

### 4. Search, evaluate, ask

```bash
uv run coa search "PRO-CTCAE symptomatic adverse events"
uv run coa eval retrieval -o reports/retrieval.md
uv run coa ask "Which core patient-reported outcomes does FDA recommend?"
uv run coa ask --replay tests/fixtures/agent_runs/q001_synthetic.json   # no API, no database
```

`coa ask` prints each claim with its citations (source, version hash, retrieval
date, page) and how strongly the passages support it; when the sources cover
only part of a question it says which part is not covered. The run is stored
in `agent_runs` and `agent_steps`.

### 5. Instrument map (v0.2)

```bash
uv run coa trials ingest                     # ClinicalTrials.gov API v2: breast cancer, phase 3, interventional
uv run coa resolve                           # outcome text -> registry instruments, with method and confidence
uv run coa instruments                       # licence state, licensor, trials per instrument
uv run coa trials --instrument eortc-qlq-c30 # NCT ids with the outcome text as registered
uv run coa review export queue.csv           # low-confidence links for a person to decide
uv run coa review import queue.csv --reviewer "Your name"
uv run coa eval resolution-sample            # blind sample to label, then:
uv run coa eval resolution                   # precision and recall with 95 % intervals
```

Re-running `coa trials ingest` writes nothing unless a study changed upstream.
Contact details are dropped before storage, and outcome text is never edited.
A weekly workflow (`.github/workflows/trials-weekly.yml`) keeps the data
current once the `SUPABASE_DB_URL` repository secret exists.

### Tests

```bash
uv run coa registry validate
uv run pytest -q                                  # database tests need COA_TEST_DATABASE_URL
COA_RUN_ML=1 uv run pytest tests/test_ml.py      # real models
```

## Key references

- FDA. *Core Patient-Reported Outcomes in Cancer Clinical Trials* (final, October 2024). https://www.fda.gov/media/149994/download
- FDA. *PFDD: Selecting, Developing, or Modifying Fit-for-Purpose COAs* (October 2025). https://www.fda.gov/media/159500/download
- EMA. *Appendix 2 … use of PRO measures in oncology studies* (EMA/CHMP/292464/2014). https://www.ema.europa.eu/en/appendix-2-guideline-evaluation-anticancer-medicinal-products-man-use-patient-reported-outcome-pro-measures-oncology-studies-scientific-guideline
- Amdal CD, Falk RS, et al. SISAQOL-IMI consensus-based guidelines. *Lancet Oncol* 2025;26(12):e683-e693. https://pubmed.ncbi.nlm.nih.gov/41308689/
- Prinsen CAC, et al. COSMIN guideline for systematic reviews of PROMs. *Qual Life Res* 2018;27(5):1147-1157. https://pmc.ncbi.nlm.nih.gov/articles/PMC5891568/

Full list with licences: [`registry/sources.yaml`](registry/sources.yaml).

---

**Resumen en español.** Base de conocimiento gobernada sobre medidas de
resultado clínico en cáncer de mama, construida solo con fuentes públicas.
Cada afirmación enlaza al fragmento exacto que la respalda; los instrumentos
con licencia se guardan solo como metadatos; el acceso se controla por rol y
la calidad se mide con un conjunto de preguntas escrito antes de indexar.
