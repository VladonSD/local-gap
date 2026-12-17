"""The gap as people vote it: LMArena ratings.

LMArena publishes its leaderboards as a dataset on Hugging Face (CC BY 4.0).
Ratings come from blind side-by-side votes, so this scale is independent of
every benchmark in Epoch's index.

All ratings are read from one snapshot, the latest, which keeps them
comparable with each other. The dataset has no release dates, so those come
from Epoch's tables; a closed model without a known release date is ignored.
"""

from __future__ import annotations

import csv
import io
from datetime import date
from typing import Iterable, Optional, Sequence

from . import epoch
from .benchmarks import scale_entry
from .core import Model, Segment, fits

SOURCE = "LMArena leaderboard dataset"
DATASET_URL = "https://huggingface.co/datasets/lmarena-ai/leaderboard-dataset"
PARQUET_URL = DATASET_URL + "/resolve/main/{arena}/latest-00000-of-00001.parquet"

# arena id in the dataset -> (scale id, label on the page)
ARENAS = {
    "text": ("arena-text", "Chat, human votes (LMArena Text)"),
    "webdev": ("arena-webdev", "Web apps, human votes (LMArena WebDev)"),
}
GROUP = "Human votes"
MIN_CLOSED = 10  # fewer dated closed models than this and the snapshot is not trusted

_ALIASES = {
    "name": ("model_name", "model"),
    "org": ("organization",),
    "license": ("license",),
    "rating": ("rating", "score"),
    "date": ("leaderboard_publish_date", "date"),
    "category": ("category",),
}


def rows_from_parquet(blob: bytes) -> list[dict]:
    """Read a parquet file. Needs ``pyarrow``, the project's only optional dependency."""
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise epoch.DataError("reading LMArena data needs pyarrow (pip install pyarrow)") from exc
    return pq.read_table(io.BytesIO(blob)).to_pylist()


def rows_from_csv(text: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text)))


def _pick(row: dict, field: str):
    for key in _ALIASES[field]:
        value = row.get(key)
        if value is not None and str(value).strip() != "":
            return value
    return None


def latest_snapshot(rows: Iterable[dict], as_of: Optional[date] = None) -> tuple[Optional[date], list[dict]]:
    """Normalize rows and keep the overall category of the most recent snapshot.

    With ``as_of``, snapshots published after that day are ignored.
    """
    clean = []
    for row in rows:
        name, rating, day = _pick(row, "name"), _pick(row, "rating"), _pick(row, "date")
        if name is None or rating is None or day is None:
            continue
        try:
            clean.append(
                {
                    "name": str(name).strip(),
                    "org": str(_pick(row, "org") or "").strip(),
                    "license": str(_pick(row, "license") or "").strip(),
                    "rating": float(rating),
                    "date": date.fromisoformat(str(day)[:10]),
                    "category": str(_pick(row, "category") or "").strip().lower(),
                }
            )
        except ValueError:
            continue
    # A leaderboard is published once per category; the overall one is the scale.
    # If the file names it differently, the category with the most models is taken.
    categories = {r["category"] for r in clean}
    if len(categories) > 1:
        if "overall" in categories:
            wanted = "overall"
        else:
            wanted = max(categories, key=lambda c: (sum(r["category"] == c for r in clean), c))
        clean = [r for r in clean if r["category"] == wanted]
    if as_of is not None:
        clean = [r for r in clean if r["date"] <= as_of]
    if not clean:
        return None, []
    last = max(r["date"] for r in clean)
    return last, [r for r in clean if r["date"] == last]


def compute(
    rows: Iterable[dict],
    arena: str,
    limits: Sequence[tuple[str, Optional[float]]],
    resolver: epoch.ParamResolver,
    dates: epoch.DateIndex,
    as_of: date,
) -> dict[str, dict]:
    """Gap per hardware class on one arena, as {class id: scale entry}."""
    scale_id, label = ARENAS[arena]
    snapshot, latest = latest_snapshot(rows, as_of)
    if snapshot is None:
        return {}
    closed: list[Model] = []
    opened: list[Model] = []
    for row in latest:
        released = dates.lookup(row["name"])
        if row["license"].lower() == "proprietary":
            if released is not None and released <= as_of:
                closed.append(Model(row["name"], row["org"], released, row["rating"], False))
        elif row["license"] and row["license"].lower() != "unknown":
            params_b, _source = resolver.lookup(row["name"])
            # An open model without a known date still counts: it is in today's snapshot.
            opened.append(Model(row["name"], row["org"], released or snapshot, row["rating"], True, params_b))
    if len(closed) < MIN_CLOSED or not opened:
        return {}
    out: dict[str, dict] = {}
    for tier_id, limit in limits:
        fitting = [m for m in opened if fits(m, limit)]
        if not fitting:
            continue
        best = max(fitting, key=lambda m: (m.score, m.name))
        reached = [m for m in closed if m.score >= best.score]
        matched = min(reached, key=lambda m: (m.released, -m.score, m.name)) if reached else None
        out[tier_id] = scale_entry(scale_id, label, GROUP, SOURCE, Segment(best.released, best, matched), as_of, snapshot)
    return out
