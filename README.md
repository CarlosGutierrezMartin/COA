# COA Evidence Atlas

A governed, citation-first knowledge base for **Clinical Outcome Assessments
(COAs) in breast cancer**, built only from public sources. It answers questions
in natural language where every claim links to the exact passage (and page
region) that supports it, and it says so explicitly when the corpus has no
evidence.

> Personal portfolio project. Not affiliated with any company. The system maps
> evidence; it does **not** give clinical advice or recommend instruments or
> treatments.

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

| Phase | Scope | Milestone |
| --- | --- | --- |
| F0 | Source registry, controlled vocabularies, data classification, eval questions v0 | No source enters without a verified licence (CI-enforced) |
| F1 | End-to-end vertical slice: 3 FDA + 1 EMA document, ClinicalTrials.gov phase 3 breast cancer trials, layout-aware parsing, hybrid search, cited answers | First cited answer that opens the PDF at the exact region |
| F2 | Instrument registry and entity resolution of trial outcome measures | Evidence Atlas matrix with visible gaps |
| F3 | Evaluation: BM25 vs vector vs hybrid vs hybrid + reranker | Evaluation dashboard with confidence intervals |
| F4 | Governance and security: RLS, audit log, QC checks, re-versioning, prompt-injection test | Live role switcher |
| F5 | Bounded agent: SQL over the registry, hybrid retrieval, ClinicalTrials.gov | Visible traces, multi-hop evaluation |
| F6 | Deployment, video, write-up | Public demo |

## Repository layout

```
registry/sources.yaml          # every source, with verified licence and classification
registry/instruments.yaml      # instrument metadata (never items)
registry/vocabulary/           # core outcomes, COA types, COSMIN properties
docs/governance/               # data classification and handling rules
eval/questions_v0.yaml         # evaluation questions, written before indexing
scripts/validate_registry.py   # governance checks run in CI
```

## Run the checks

```bash
pip install "pyyaml>=6.0" "pytest>=8"
python scripts/validate_registry.py
pytest -q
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
