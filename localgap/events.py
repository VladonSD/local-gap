"""What moved the gap: a dated list of the events behind the chart.

Three things change the picture:

* a stronger open-weight model that fits is released (the gap drops),
* a stronger closed model is released (the frontier moves up),
* scores are revised, or a model released earlier finally gets a score
  (the gap moves without a release that day).

The first two follow from the release dates in the data. The third can only
be seen by comparing what this project published on consecutive days, which
is what ``docs/data/log.csv`` is for.
"""

from __future__ import annotations

from datetime import date
from typing import Iterable, Optional, Sequence

from .core import Model, Segment


def frontier_records(closed: Iterable[Model], as_of: date) -> list[Model]:
    """Closed models that were the best closed model on their release day."""
    records: list[Model] = []
    best: Optional[Model] = None
    for m in sorted(closed, key=lambda m: (m.released, -m.score, m.name)):
        if m.released > as_of:
            continue
        if best is None or m.score > best.score:
            best = m
            records.append(m)
    return records


def local_events(tiers: Sequence[tuple[str, Sequence[Segment]]]) -> list[dict]:
    """One event per open-weight release that became the best of at least one class."""
    by_key: dict[tuple[date, str], dict] = {}
    for tier_id, segments in tiers:
        for i, seg in enumerate(segments):
            key = (seg.start, seg.model.name)
            event = by_key.setdefault(
                key,
                {
                    "date": seg.start.isoformat(),
                    "type": "local",
                    "model": seg.model.name,
                    "org": seg.model.org,
                    "params_b": None if seg.model.params_b is None else round(seg.model.params_b, 2),
                    "tiers": [],
                },
            )
            event["tiers"].append(
                {
                    "id": tier_id,
                    "before_days": segments[i - 1].lag_days(seg.start) if i else None,
                    "after_days": seg.lag_days(seg.start),
                }
            )
    return list(by_key.values())


def frontier_events(records: Sequence[Model]) -> list[dict]:
    """One event per new best closed model."""
    events = []
    for i, m in enumerate(records):
        events.append(
            {
                "date": m.released.isoformat(),
                "type": "frontier",
                "model": m.name,
                "org": m.org,
                "score": round(m.score, 1),
                "gain": round(m.score - records[i - 1].score, 1) if i else None,
            }
        )
    return events


def revision_events(log_rows: Iterable[dict], release_dates: dict[str, date]) -> list[dict]:
    """Days on which a published gap moved for a reason other than a same-day release.

    ``log_rows`` are the rows of ``log.csv``. ``release_dates`` maps model names
    to release dates, to tell a fresh release from a model that was only scored
    late.
    """
    by_tier: dict[str, list[dict]] = {}
    for row in log_rows:
        try:
            by_tier.setdefault(row["tier"], []).append(
                {"date": date.fromisoformat(row["date"]), "lag": int(row["lag_days"]), "model": row["model"], "matched": row.get("matched_released", "")}
            )
        except (KeyError, ValueError):
            continue
    merged: dict[tuple[date, str, str], dict] = {}
    for tier_id, rows in by_tier.items():
        rows.sort(key=lambda r: r["date"])
        for prev, cur in zip(rows, rows[1:]):
            expected = prev["lag"] + (cur["date"] - prev["date"]).days
            if cur["lag"] == expected and cur["model"] == prev["model"]:
                continue
            released = release_dates.get(cur["model"])
            if cur["model"] != prev["model"]:
                if released is not None and prev["date"] < released <= cur["date"]:
                    continue  # an ordinary release, already reported as a local event
                reason = "scored"
            else:
                reason = "revised"
            key = (cur["date"], cur["model"], reason)
            event = merged.setdefault(
                key,
                {"date": cur["date"].isoformat(), "type": "revision", "reason": reason, "model": cur["model"], "tiers": []},
            )
            event["tiers"].append({"id": tier_id, "before_days": expected, "after_days": cur["lag"]})
    return list(merged.values())


def build(
    tiers: Sequence[tuple[str, Sequence[Segment]]],
    closed: Iterable[Model],
    as_of: date,
    log_rows: Iterable[dict] = (),
    since: Optional[date] = None,
) -> tuple[list[dict], list[dict]]:
    """Return ``(events, frontier_history)``, newest event first."""
    records = frontier_records(closed, as_of)
    release_dates = {seg.model.name: seg.model.released for _tier, segs in tiers for seg in segs}
    events = local_events(tiers) + frontier_events(records) + revision_events(log_rows, release_dates)
    if since is not None:
        events = [e for e in events if date.fromisoformat(e["date"]) >= since]
    order = {"revision": 0, "local": 1, "frontier": 2}
    events.sort(key=lambda e: (e["date"], order[e["type"]]), reverse=True)
    history = [{"date": m.released.isoformat(), "model": m.name, "org": m.org, "score": round(m.score, 1)} for m in records]
    return events, history
