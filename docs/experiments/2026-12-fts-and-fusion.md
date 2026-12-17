# Experiment: full-text ranking and fusion weights (v0.3)

Status: **pre-registered** on 2026-12-17, before any variant below was run.
Results are appended at the end; the variants and the decision rule are not
changed after the fact.

## Why

On the v0.3 question set (115 answerable questions, chunk-level relevance by
verbatim anchor, chunker version 2), plain hybrid search scores below vector
search alone (MRR 0.491 vs 0.618). Full-text search alone is weak (MRR 0.331).
The full-text query ORs every term of the question and ranks with
`ts_rank_cd`, which has no inverse document frequency: words such as *FDA*,
*EMA*, *patient*, *PRO* or *according* match most chunks and count as much as
rare, informative words. Fusing that ranking with equal weight pulls good
vector results down.

## Variants

Full-text ranking (measurable without a GPU, directly in Postgres):

| id | query | ranking |
| --- | --- | --- |
| F0 | OR of all question lexemes (current) | `ts_rank_cd` (current) |
| F1 | OR of question lexemes, dropping lexemes present in more than 10 % of current chunks | `ts_rank_cd` |
| F2 | OR of all question lexemes | Okapi BM25 over the chunk `tsvector`, k1 = 1.2, b = 0.75 (textbook defaults, not tuned) |

Fusion (needs query embeddings, run in Colab): Reciprocal Rank Fusion with
k = 50 and a full-text weight w applied as `w / (k + rank)`:

| id | full-text ranking | w |
| --- | --- | --- |
| H0 | F0 | 1.0 (current) |
| H1 | F0 | 0.5 |
| H2 | best of F1/F2 | 1.0 |
| H3 | best of F1/F2 | 0.5 |

Each H is measured with and without the cross-encoder reranker.

## Metrics and decision rule

- Metrics: chunk-level recall@8 and MRR, as in `coa eval retrieval`.
- To limit overfitting to one question set, every variant is also reported
  on the two halves of the set (questions in odd and even positions of the
  sorted id list).
- A full-text variant replaces F0 only if its MRR is higher on **both**
  halves. Between F1 and F2, the one with the higher overall MRR is "best".
- The product configuration is hybrid + rerank. A fusion change is adopted
  only if hybrid + rerank MRR does not fall and plain hybrid MRR rises, on
  both halves. Otherwise H0 stays.
- Parameters (10 %, k1, b, w) are fixed here and are not tuned on this set.

## Results

_Pending._
