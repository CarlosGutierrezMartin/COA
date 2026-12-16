# Threat model

Based on the [OWASP Top 10 for LLM Applications, 2025 edition](https://genai.owasp.org/llm-top-10/),
the current stable list. OWASP also shows a 2026 list with different numbering;
this table will be cross-referenced with it once it is final.

Every control has a test that proves it: a control without a test is a promise.

| Threat | OWASP 2025 | Control | How it is tested |
| --- | --- | --- | --- |
| Hidden instructions inside a PDF or a ClinicalTrials.gov record | LLM01 Prompt Injection | Retrieved text delimited as data; read-only tools; citation verifier | Fixture document with embedded instructions in the CI corpus |
| A role sees data it should not | LLM02 Sensitive Information Disclosure | RLS on every table; role set by the harness; `security invoker` functions | pgTAP tests per role on tables and `hybrid_search` |
| Leak of items or text under restrictive licences | LLM02 | P1/P2/P3 classification on the row; public views expose P1 only; the registry rejects items | Registry validator; adversarial question asking for QLQ-C30 items |
| The agent does more than it should | LLM06 Excessive Agency | Six typed tools, no writes, no open network; per-tool limits | Test that no tool writes; recorded trajectories |
| Runaway cost or loops | LLM10 Unbounded Consumption | Step, token and cost budget; the public demo calls no model at all | Harness test with a mock model that never stops |
| Confident but false answer | LLM09 Misinformation | Every claim with a verified citation; abstention below threshold; "no clinical advice" notice | Citation faithfulness and abstention in the evaluation |
| Compromised dependency or model | LLM03 Supply Chain | Pinned versions (`uv.lock`); Dependabot; model weights pinned to a Hugging Face revision | Dependency and hash review in CI |
| Poisoned content at ingestion | LLM04 Data and Model Poisoning | Only registry sources with verified licence; hash per version; diff between versions | Chunk-count variation quality check |
| Exposed secrets | — | Keys only in GitHub and server secrets, never in the client; secret scanning | GitHub secret scanning enabled |
| Personal data in queries | — | Public documents with no patient data; the static demo collects no questions or visitor data; locally, questions are deleted after 30 days | Scheduled retention job and test |
| Stale evidence | — | Capture date and version shown on every citation; weekly ingestion; notice when a source changed | Staleness check in the quality report |

Governance is visible in the interface, not only in the repository: every
citation shows source, version, date, page and licence; the How it works layer
shows which role asked and which rows were filtered out by permissions; the
footer states that this is a personal project, not affiliated with any
company, and that it maps evidence without giving clinical advice.
