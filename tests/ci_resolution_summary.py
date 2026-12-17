"""Print how links were found, with examples, for the CI job summary."""
from __future__ import annotations

from coa.db import connect


def main() -> None:
    with connect() as conn:
        print("| instrument | method | field | status | links |")
        print("|---|---|---|---|---:|")
        for r in conn.execute(
            """select instrument_id, method, field, review_status, count(*)
               from outcome_instrument_links group by 1, 2, 3, 4 order by 1, 5 desc"""
        ).fetchall():
            print("| " + " | ".join(map(str, r)) + " |")
        print("\nExamples per instrument and status (matched span || measure):")
        for r in conn.execute(
            """select instrument_id, review_status, method, confidence, matched_text, left(measure, 140)
               from (select l.*, o.measure, row_number() over (
                         partition by l.instrument_id, l.review_status, l.method order by md5(l.nct_id || l.position)) rn
                     from outcome_instrument_links l join trial_outcomes o using (nct_id, kind, position)) x
               where rn <= 3 order by 1, 2, 3"""
        ).fetchall():
            print(f"- {r[0]} {r[1]} {r[2]} {r[3]}: [{r[4]}] || {r[5]}")


if __name__ == "__main__":
    main()
