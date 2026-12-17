# Instrument resolution: precision and recall

Estimates are weighted by stratum so they describe all outcomes, not the sample. Intervals are 95 % stratified bootstrap percentiles. Only registry instruments count.

- sample: resolution_sample_2026-12-17.csv
- labels: pre-labelled by Claude; 22 rows (all 8 judgement calls and 14 at random) reviewed by the repository author, 22/22 confirmed
- labelled outcomes: 160 (unlabelled rows ignored: 0)

| Metric | Estimate [95 % CI] |
|---|---|
| Precision, resolved links | 1.000 [1.000, 1.000] |
| Precision, automatic links only | 1.000 [1.000, 1.000] |
| Recall | 0.895 [0.853, 0.919] |

| Stratum | Outcomes | Labelled | Precision | Recall |
|---|---:|---:|---:|---:|
| auto_accepted | 629 | 40 | 1.000 | 0.976 |
| pending | 57 | 40 | n/a | 0.000 |
| unlinked_with_cue | 1466 | 40 | n/a | n/a |
| unlinked_other | 8629 | 40 | n/a | n/a |

No false positive among the 40 labelled outcomes with a resolved link. A bootstrap interval cannot show uncertainty with zero errors; by the rule of three the 95 % upper bound on the error rate is about 7.5%.
