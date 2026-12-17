"""The gap on individual benchmarks.

Epoch's archive holds one table per benchmark, many of them collected from
outside teams (METR, ARC Prize, Terminal-Bench and others). The composite
index hides how different the gap is from task to task; this module measures
it benchmark by benchmark with the same rule as the headline number.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date, timedelta
from typing import Optional, Sequence

from . import epoch
from .core import Model, Segment, fits, months, segment_on, tier_segments

SOURCE = "Epoch AI benchmarking hub"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def scale_entry(
    scale_id: str,
    label: str,
    group: str,
    source: str,
    seg: Segment,
    as_of: date,
    snapshot: Optional[date] = None,
) -> dict:
    """One row of a hardware class's "gap by task" table."""
    days = seg.lag_days(as_of)
    entry = {
        "id": scale_id,
        "label": label,
        "group": group,
        "source": source,
        "lag_days": days,
        "lag_months": months(days),
        "model": {
            "name": seg.model.name,
            "params_b": None if seg.model.params_b is None else round(seg.model.params_b, 2),
            "released": seg.model.released.isoformat(),
        },
        "matched": None
        if seg.matched is None
        else {"name": seg.matched.name, "released": seg.matched.released.isoformat()},
    }
    if snapshot is not None:
        entry["snapshot"] = snapshot.isoformat()
    return entry


def benchmark_models(archive: epoch.Archive, meta_row: dict, model_meta: dict, resolver: epoch.ParamResolver) -> list[Model]:
    """Every publicly usable model with a score on one benchmark, best run per release.

    One model can be run several times (reasoning effort, scaffold); the best
    run counts. Releases that share a name but not a date stay separate.
    """
    column = meta_row["score_column"]
    best: dict[tuple[str, date], Model] = {}
    for row in csv.DictReader(io.StringIO(archive.text(meta_row["source_file"]))):
        info = model_meta.get((row.get("Model version") or "").strip())
        raw = (row.get(column) or "").strip()
        if info is None or info["open"] is None or not raw:
            continue
        try:
            score = float(raw)
        except ValueError:
            continue
        released = epoch._parse_date(row.get("Release date") or "") or info["released"]
        if released is None:
            continue
        params_b = resolver.lookup(info["name"])[0] if info["open"] else None
        model = Model(info["name"], info["org"], released, score, info["open"], params_b)
        key = (model.name, model.released)
        previous = best.get(key)
        if previous is None or model.score > previous.score:
            best[key] = model
    return list(best.values())


def compute(
    archive: epoch.Archive,
    wanted: Sequence[dict],
    limits: Sequence[tuple[str, Optional[float]]],
    resolver: epoch.ParamResolver,
    as_of: date,
    fresh_days: int = 240,
    min_closed: int = 12,
) -> dict[str, list[dict]]:
    """Gap per hardware class on each wanted benchmark.

    A benchmark is skipped for a class when nobody has run it on a model of
    that class released in the last ``fresh_days`` days: an abandoned
    benchmark would report an old model and a gap that only reflects neglect.

    Entries that share a ``slot`` are versions of one benchmark, newest first;
    a class gets the first of them that is still in use for it.
    """
    out: dict[str, list[dict]] = {tier_id: [] for tier_id, _ in limits}
    taken: set[tuple[str, str]] = set()
    if not (archive.has("benchmark_metadata.csv") and archive.has("model_metadata.csv")):
        return out
    meta = {r["benchmark"]: r for r in csv.DictReader(io.StringIO(archive.text("benchmark_metadata.csv")))}
    model_meta = epoch.read_model_metadata(archive.text("model_metadata.csv"))
    cutoff = as_of - timedelta(days=fresh_days)
    for item in wanted:
        row = meta.get(item["name"])
        if row is None or not row.get("source_file") or not row.get("score_column"):
            continue
        if not archive.has(row["source_file"]):
            continue
        models = [m for m in benchmark_models(archive, row, model_meta, resolver) if m.released <= as_of]
        if sum(not m.open_weights for m in models) < min_closed:
            continue
        slot = item.get("slot")
        for tier_id, limit in limits:
            if slot and (tier_id, slot) in taken:
                continue
            fitting = [m for m in models if m.open_weights and fits(m, limit)]
            if not fitting or max(m.released for m in fitting) < cutoff:
                continue
            seg = segment_on(tier_segments(models, limit, as_of), as_of)
            if seg is None:
                continue
            if slot:
                taken.add((tier_id, slot))
            out[tier_id].append(
                scale_entry(
                    "bench-" + slug(item["name"]),
                    item.get("label", item["name"]),
                    item.get("group", "Other"),
                    SOURCE,
                    seg,
                    as_of,
                )
            )
    return out
