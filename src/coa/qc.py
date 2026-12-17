"""Ingestion quality checks and their Markdown report.

Blocking checks fail the run (non-zero exit); informational checks are reported.
They run on the current (not superseded) versions in the database.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

import psycopg

from coa.config import EMBEDDING_DIM

MAX_CHUNK_DROP = 0.20


@dataclass
class Check:
    name: str
    passed: bool
    detail: str
    blocking: bool = True
    rows: list[tuple] = field(default_factory=list)


def _rows(conn, sql: str, params=()) -> list[tuple]:
    return conn.execute(sql, params).fetchall()


CURRENT = """
    from chunks c
    join document_versions v on v.id = c.version_id
    join documents d on d.id = v.document_id
    where v.superseded_at is null
"""


def check_provenance(conn) -> Check:
    rows = _rows(conn, f"""
        select d.source_id, c.id,
               concat_ws(', ',
                   case when c.page is null then 'page' end,
                   case when c.classification is null then 'classification' end,
                   case when cardinality(c.section_path) = 0 then 'section path' end,
                   case when v.sha256 is null then 'version hash' end)
        {CURRENT} and (c.page is null or c.classification is null
                       or cardinality(c.section_path) = 0 or v.sha256 is null)
        order by 1, 2 limit 50""")
    return Check("Every chunk has source, version, page, section path and classification",
                 not rows, "all present" if not rows else f"{len(rows)} chunk(s) missing fields", rows=rows)


def check_not_empty(conn) -> Check:
    n = conn.execute(f"select count(*) {CURRENT}").fetchone()[0]
    return Check("At least one current chunk is loaded", n > 0,
                 f"{n} current chunk(s)" if n else "no chunks loaded: every other check would pass vacuously")


def check_restricted_text(conn) -> Check:
    leaked_view = _rows(conn, """
        select c.id, c.classification from public_chunks c
        where c.classification <> 'P1_public_redistributable' or not c.redistribution_allowed limit 50""")
    stored = _rows(conn, """
        select d.source_id, count(*) from chunks c
        join document_versions v on v.id = c.version_id
        join documents d on d.id = v.document_id
        join sources s on s.id = d.source_id
        where not s.redistribution_allowed or s.classification = 'P2_public_restricted'
        group by 1""")
    ok = not leaked_view and not stored
    detail = "public view holds only P1 redistributable text; no text stored for restricted sources"
    if not ok:
        detail = f"{len(leaked_view)} non-P1 chunk(s) in public_chunks; restricted sources with text: {stored}"
    return Check("No P2/P3 text in public views; no text stored for restricted sources", ok, detail,
                 rows=leaked_view + stored)


def check_duplicates(conn) -> Check:
    rows = _rows(conn, f"""
        select d.source_id, c.version_id, c.content_hash, count(*)
        {CURRENT} group by 1, 2, 3 having count(*) > 1 limit 50""")
    return Check("No duplicate chunk hashes within a version", not rows,
                 "none" if not rows else f"{len(rows)} duplicated hash(es)", rows=rows)


def check_embeddings(conn) -> Check:
    rows = _rows(conn, f"""
        select d.source_id, count(*) {CURRENT}
          and (c.embedding is null or vector_dims(c.embedding) <> %s
               or c.embedding_model is null or c.embedding_revision is null)
        group by 1""", (EMBEDDING_DIM,))
    return Check(f"Every chunk has a {EMBEDDING_DIM}-dim vector with model and revision", not rows,
                 "all embedded" if not rows else f"missing or invalid: {rows}", rows=rows)


def check_personal_data(conn) -> Check:
    """No stored chunk holds an email address or sits in an author/affiliation/interest section."""
    from coa.ingest.clean import PERSONAL_SECTIONS

    rows = _rows(conn, f"""
        select d.source_id, c.id, c.section_title,
               c.text ~* '[a-z0-9._%%+-]+@[a-z0-9.-]+\\.[a-z]{{2,}}' as has_email
        {CURRENT} and (c.text ~* '[a-z0-9._%%+-]+@[a-z0-9.-]+\\.[a-z]{{2,}}'
                       or c.section_title ~* '(author|affiliation|contributor|interest|acknowledg|disclosure)')
        order by 1, 2""")
    bad = [r for r in rows if r[3] or any(PERSONAL_SECTIONS.match(h.strip())
                                          for h in (r[2] or "").split(" > "))]
    by_src: dict[str, int] = {}
    for r in bad:
        by_src[r[0]] = by_src.get(r[0], 0) + 1
    detail = ("no email addresses and no author, affiliation or interest sections" if not bad
              else "; ".join(f"{s}: {n} chunk(s)" for s, n in sorted(by_src.items())))
    return Check("No personal data: no emails, author lists or declarations of interest in stored text",
                 not bad, detail, rows=bad[:50])


def check_chunk_drop(conn, allow: set[str]) -> Check:
    rows = _rows(conn, """
        select d.source_id, prev.id, cur.id,
               (select count(*) from chunks where version_id = prev.id),
               (select count(*) from chunks where version_id = cur.id)
        from document_versions prev
        join document_versions cur on cur.id = prev.superseded_by
        join documents d on d.id = cur.document_id
        where cur.superseded_at is null""")
    bad = [r for r in rows if r[3] and (r[3] - r[4]) / r[3] > MAX_CHUNK_DROP and r[0] not in allow]
    allowed = [r for r in rows if r[3] and (r[3] - r[4]) / r[3] > MAX_CHUNK_DROP and r[0] in allow]
    detail = "no drop above 20 % against the previous version"
    if bad:
        detail = "; ".join(f"{s}: {p} -> {c} chunks" for s, _, _, p, c in bad)
    elif allowed:
        detail = "drop accepted with explanation for: " + ", ".join(r[0] for r in allowed)
    return Check(f"Chunk count does not drop more than {MAX_CHUNK_DROP:.0%} versus the previous version",
                 not bad, detail, rows=bad)


def informational(conn) -> list[Check]:
    per_doc = _rows(conn, f"""
        select d.source_id, left(v.sha256, 12), count(*),
               round(avg(c.token_count)), round(100.0 * avg((cardinality(c.coa_types) > 0)::int)),
               count(distinct c.page), max(v.page_count), max(c.embedding_model), max(c.embedding_device)
        {CURRENT} group by d.source_id, v.sha256 order by 1""")
    return [Check("Per document", True, "chunks, mean tokens, tag coverage, pages", blocking=False, rows=per_doc)]


def run_checks(conn: psycopg.Connection, allow_drop: set[str] | None = None) -> list[Check]:
    return [
        check_not_empty(conn),
        check_provenance(conn),
        check_restricted_text(conn),
        check_personal_data(conn),
        check_duplicates(conn),
        check_embeddings(conn),
        check_chunk_drop(conn, allow_drop or set()),
        *informational(conn),
    ]


def report(checks: list[Check]) -> str:
    blocking = [c for c in checks if c.blocking]
    failed = [c for c in blocking if not c.passed]
    lines = [
        "# Ingestion quality report",
        "",
        f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC. "
        f"**{'FAILED' if failed else 'PASSED'}**: {len(blocking) - len(failed)}/{len(blocking)} blocking checks passed.",
        "",
        "| Blocking check | Result | Detail |",
        "| --- | --- | --- |",
    ]
    for c in blocking:
        lines.append(f"| {c.name} | {'pass' if c.passed else '**FAIL**'} | {c.detail} |")
    for c in checks:
        if c.blocking:
            continue
        lines += ["", f"## {c.name}", "",
                  "| Source | Version | Chunks | Mean tokens | Tagged % | Pages with chunks | Pages | Embedding model | Device |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        lines += ["| " + " | ".join("" if v is None else str(v) for v in r) + " |" for r in c.rows]
    for c in failed:
        if c.rows:
            lines += ["", f"### Failing rows: {c.name}", ""] + [f"- {r}" for r in c.rows[:20]]
    return "\n".join(lines) + "\n"
