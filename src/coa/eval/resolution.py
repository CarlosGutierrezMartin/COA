"""Precision and recall of instrument resolution against labels from a person.

1. ``sample`` draws a stratified random sample of outcomes and writes two files:
   the CSV the person labels (outcome text only, so the labeller is not
   anchored by the resolver's answer) and a key with the predictions and the
   stratum sizes.
2. The person fills ``true_instruments`` with registry ids separated by ``;``,
   or ``none``.
3. ``score`` compares predictions with labels. Each outcome is weighted by
   stratum size / sampled in stratum, so the estimates describe the whole
   corpus, not the sample. 95 % intervals come from a stratified bootstrap.

A prediction is a link the database treats as resolved (automatic above the
threshold, or accepted by a reviewer). Only registry instruments count: an
outcome that mentions an instrument outside the registry is labelled ``none``.
"""
from __future__ import annotations

import csv
import json
import random
import re
from dataclasses import dataclass
from pathlib import Path

import psycopg

from coa.instruments.resolve import RESOLVER_VERSION

STRATA = ("auto_accepted", "reviewed", "pending", "unlinked_with_cue", "unlinked_other")
# Words that suggest a patient-reported or clinician-reported instrument.
CUE = re.compile(
    r"questionnaire|quality of life|\bQoL\b|HRQ|patient[- ]reported|\bPROs?\b|inventory|"
    r"\bscale\b|symptom|\bpain\b|fatigue|function",
    re.IGNORECASE,
)
SAMPLE_COLUMNS = ["sample_id", "nct_id", "kind", "position", "measure", "description", "true_instruments", "note"]


def _stratum(statuses: set[str], text: str) -> str:
    if "auto_accepted" in statuses:
        return "auto_accepted"
    if statuses & {"accepted", "rejected"}:
        return "reviewed"
    if "pending" in statuses:
        return "pending"
    return "unlinked_with_cue" if CUE.search(text) else "unlinked_other"


def draw_sample(conn: psycopg.Connection, out_csv: Path, *, per_stratum: int = 40, seed: int = 0) -> dict:
    rows = conn.execute(
        """select o.nct_id, o.kind, o.position, o.measure, coalesce(o.description, ''),
                  coalesce(array_agg(l.review_status) filter (where l.review_status is not null), '{}'),
                  coalesce(array_agg(l.instrument_id) filter (
                      where l.review_status in ('auto_accepted', 'accepted')), '{}'),
                  coalesce(array_agg(l.instrument_id) filter (where l.review_status = 'auto_accepted'), '{}')
           from trial_outcomes o
           left join outcome_instrument_links l using (nct_id, kind, position)
           group by o.nct_id, o.kind, o.position, o.measure, o.description
           order by 1, 2, 3"""
    ).fetchall()
    by: dict[str, list] = {s: [] for s in STRATA}
    for r in rows:
        by[_stratum(set(r[5]), f"{r[3]} {r[4]}")].append(r)
    rng = random.Random(seed)
    chosen = []
    for s in STRATA:
        pool = by[s]
        chosen += [(s, r) for r in rng.sample(pool, min(per_stratum, len(pool)))]
    rng.shuffle(chosen)  # hide the stratum order from the labeller
    key = {
        "resolver_version": RESOLVER_VERSION,
        "seed": seed,
        "stratum_sizes": {s: len(by[s]) for s in STRATA},
        "items": {},
    }
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(SAMPLE_COLUMNS)
        for i, (s, r) in enumerate(chosen, start=1):
            sid = f"s{i:04d}"
            w.writerow([sid, r[0], r[1], r[2], r[3], r[4], "", ""])
            key["items"][sid] = {"stratum": s, "predicted": sorted(set(r[6])), "automatic": sorted(set(r[7]))}
    key_path(out_csv).write_text(json.dumps(key, indent=1), encoding="utf-8")
    return key


def key_path(sample_csv: Path) -> Path:
    return sample_csv.with_suffix(".key.json")


@dataclass
class Item:
    stratum: str
    predicted: set[str]
    automatic: set[str]
    truth: set[str]


class LabelError(ValueError):
    pass


def load_labelled(sample_csv: Path, known_ids: set[str]) -> tuple[list[Item], dict, int]:
    key = json.loads(key_path(sample_csv).read_text(encoding="utf-8"))
    items, unlabelled, errors = [], 0, []
    with sample_csv.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            raw = (row.get("true_instruments") or "").strip()
            if not raw:
                unlabelled += 1
                continue
            truth = set() if raw.lower() == "none" else {t.strip() for t in raw.split(";") if t.strip()}
            bad = truth - known_ids
            if bad:
                errors.append(f"{row['sample_id']}: unknown instrument id(s) {', '.join(sorted(bad))}")
            k = key["items"].get(row["sample_id"])
            if k is None:
                errors.append(f"{row['sample_id']}: not in the key file")
                continue
            items.append(Item(k["stratum"], set(k["predicted"]), set(k["automatic"]), truth))
    if errors:
        raise LabelError("\n".join(errors))
    return items, key, unlabelled


def _weights(items: list[Item], sizes: dict[str, int]) -> list[float]:
    n = {s: sum(1 for i in items if i.stratum == s) for s in sizes}
    return [sizes[i.stratum] / n[i.stratum] for i in items]


def _pr(items: list[Item], weights: list[float], pred_attr: str = "predicted") -> tuple[float | None, float | None]:
    tp = fp = fn = 0.0
    for it, w in zip(items, weights):
        pred = getattr(it, pred_attr)
        tp += w * len(pred & it.truth)
        fp += w * len(pred - it.truth)
        fn += w * len(it.truth - pred)
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    return precision, recall


def _ci(stat, items: list[Item], sizes: dict[str, int], n_boot: int, seed: int) -> tuple[float, float] | None:
    rng = random.Random(seed)
    groups: dict[str, list[Item]] = {}
    for it in items:
        groups.setdefault(it.stratum, []).append(it)
    vals = []
    for _ in range(n_boot):
        boot = [rng.choice(g) for g in groups.values() for _ in g]
        v = stat(boot, _weights(boot, sizes))
        if v is not None:
            vals.append(v)
    if not vals:
        return None
    vals.sort()
    return vals[int(0.025 * (len(vals) - 1))], vals[int(0.975 * (len(vals) - 1))]


@dataclass
class Score:
    labelled: int
    unlabelled: int
    precision: float | None
    precision_ci: tuple[float, float] | None
    recall: float | None
    recall_ci: tuple[float, float] | None
    auto_precision: float | None
    auto_precision_ci: tuple[float, float] | None
    per_stratum: dict[str, dict]


def score(sample_csv: Path, known_ids: set[str], *, n_boot: int = 2000, seed: int = 0) -> Score:
    items, key, unlabelled = load_labelled(sample_csv, known_ids)
    if not items:
        raise LabelError("no labelled rows: fill true_instruments (ids separated by ';', or 'none')")
    sizes = {s: v for s, v in key["stratum_sizes"].items() if any(i.stratum == s for i in items)}
    w = _weights(items, sizes)
    p, r = _pr(items, w)
    ap, _ = _pr(items, w, "automatic")
    per = {}
    for s in sizes:
        sub = [i for i in items if i.stratum == s]
        sp, sr = _pr(sub, [1.0] * len(sub))
        per[s] = {"population": sizes[s], "labelled": len(sub), "precision": sp, "recall": sr}
    return Score(
        labelled=len(items), unlabelled=unlabelled,
        precision=p, precision_ci=_ci(lambda b, bw: _pr(b, bw)[0], items, sizes, n_boot, seed),
        recall=r, recall_ci=_ci(lambda b, bw: _pr(b, bw)[1], items, sizes, n_boot, seed),
        auto_precision=ap, auto_precision_ci=_ci(lambda b, bw: _pr(b, bw, "automatic")[0], items, sizes, n_boot, seed),
        per_stratum=per,
    )


def _fmt(v, ci=None) -> str:
    if v is None:
        return "n/a"
    s = f"{v:.3f}"
    return s + (f" [{ci[0]:.3f}, {ci[1]:.3f}]" if ci else "")


def report(sc: Score, meta: dict) -> str:
    lines = [
        "# Instrument resolution: precision and recall",
        "",
        "Estimates are weighted by stratum so they describe all outcomes, not the sample. "
        "Intervals are 95 % stratified bootstrap percentiles. Only registry instruments count.",
        "",
        *(f"- {k}: {v}" for k, v in meta.items()),
        f"- labelled outcomes: {sc.labelled} (unlabelled rows ignored: {sc.unlabelled})",
        "",
        "| Metric | Estimate [95 % CI] |",
        "|---|---|",
        f"| Precision, resolved links | {_fmt(sc.precision, sc.precision_ci)} |",
        f"| Precision, automatic links only | {_fmt(sc.auto_precision, sc.auto_precision_ci)} |",
        f"| Recall | {_fmt(sc.recall, sc.recall_ci)} |",
        "",
        "| Stratum | Outcomes | Labelled | Precision | Recall |",
        "|---|---:|---:|---:|---:|",
    ]
    for s, d in sc.per_stratum.items():
        lines.append(f"| {s} | {d['population']} | {d['labelled']} | {_fmt(d['precision'])} | {_fmt(d['recall'])} |")
    if sc.precision == 1.0:
        n = sum(d["labelled"] for d in sc.per_stratum.values() if d["precision"] is not None)
        lines += ["", f"No false positive among the {n} labelled outcomes with a resolved link. A bootstrap "
                  "interval cannot show uncertainty with zero errors; by the rule of three the 95 % upper "
                  f"bound on the error rate is about {3 / n:.1%}." if n else ""]
    return "\n".join(lines) + "\n"
