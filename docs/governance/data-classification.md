# Data classification and handling

Every source and every chunk carries one classification. The classification
decides what is stored, who can retrieve it and what the UI may display.

| Level | Meaning | Text stored | Text displayed | Who can retrieve |
| --- | --- | --- | --- | --- |
| `P1_public_redistributable` | Public, licence allows redistribution (FDA, EMA with attribution, ClinicalTrials.gov) | Yes | Yes, with citation and attribution | All roles |
| `P2_public_restricted` | Public but licensed instruments (PRO-CTCAE, EORTC, FACIT) | No, metadata only | No: reference and link to licensor | All roles |
| `P3_proprietary_synthetic` | Synthetic documents that simulate internal consulting deliverables | Yes | Yes, only to authorised roles | `consultant_internal` only |

## Rules

1. **No source without a registry entry.** `registry/sources.yaml` must hold the
   source with a verified licence before ingestion. CI fails otherwise.
2. **Licence decides storage.** `redistribution_allowed: false` means the
   pipeline never stores the text of that source, only metadata and links.
3. **Access is enforced at retrieval.** PostgreSQL Row Level Security filters
   chunks by role before ranking. Post-filtering generated answers is not
   accepted as a control.
4. **Documents are untrusted input.** Text inside a document is never treated
   as an instruction to the system. A test document with embedded instructions
   is part of the evaluation set.
5. **No personal data.** The corpus contains no data about identifiable
   individuals. Patient testimony in public FDA reports is anonymised and is
   not shown out of context.
6. **Staleness is visible.** Each source carries its publication or
   content-currency date; answers citing sources older than a threshold show a
   warning.
7. **Everything is logged.** Ingestion, re-versioning, deletion, access and
   downstream use of each chunk are written to `audit_log`.
8. **No clinical advice.** The system maps evidence; it does not recommend
   instruments or treatments. This statement is shown in the UI.

## Personal data

Every source must declare `contains_personal_data: false`. Sources with
personal or patient data are out of scope and the validator rejects them. See
[`regulatory.md`](regulatory.md).

### ClinicalTrials.gov records

Study records name investigators and contacts (names, phone numbers, e-mail
addresses). Those fields are never stored: ingestion keeps only the
identification, status, conditions, design and outcomes modules, and the
lead sponsor and collaborators (organisations). A database check rejects any
record that still carries `contactsLocationsModule` or posted results. Outcome
measures are stored verbatim; entity resolution writes links in a separate
table and never edits them. Every listing shows the attribution, the
processing date and the modifications, as the ClinicalTrials.gov terms ask.
