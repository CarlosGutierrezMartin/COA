# Answer policy for health-related content

The goal is the middle ground: neither answering "I don't know" to everything
nor publishing partially incorrect information. The rule is to answer what the
corpus supports, say how strongly it supports it, and delimit what is left out.

## Scope

The system answers about regulatory and methodological COA evidence: what each
guidance asks for, which instruments trials use, which measurement properties
have been assessed. It does not answer about individual patients, diagnoses or
treatments; such questions are redirected by explaining the scope.

## Support level per claim

Assigned by the citation verifier.

| Level | Meaning | Shown as |
| --- | --- | --- |
| Verbatim | The source says practically the same | Quotation |
| Supported | Faithful synthesis of one or more chunks | Claim with its citations |
| Partial | The source supports only part of it | States which part is supported and which is not |
| Unsupported | No chunk supports it | Removed before publishing |

## Rules

- **Delimited partial answers before abstention.** If the corpus covers part
  of the question, the answer states what it covers, with sources and dates,
  and what it does not. Full abstention is for when nothing relevant exists.
- **Never paraphrased:** figures, dates, instrument names and regulatory
  requirements are quoted verbatim. Modal strength is kept: a guidance that
  says *should* is not summarised as an obligation, and a draft is not
  presented as final.
- **Context always visible:** each citation shows jurisdiction (FDA or EMA),
  document type (final guidance, draft, report), version and date. Answers
  that mix FDA and EMA say so and do not merge them into one recommendation.
- **Human review before publishing:** no answer reaches the showcase without
  a checklist review (every claim with correct level and citation, scope
  respected, no clinical advice). Reviewer, date and version are recorded.
- **AI-generated text is labelled** with the model that produced it.

## How it is measured

Partially incorrect claims are counted separately as a critical error, in
addition to faithfulness per level and the quality of partial answers.
