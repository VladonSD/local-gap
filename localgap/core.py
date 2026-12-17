"""Pure logic: which open-weight models fit a hardware class, and how far behind they are.

Nothing in this module touches the network or the filesystem, so it can be
tested with a handful of made-up models.

Definitions (see METHODOLOGY.md for the reasoning):

* A model *fits* a hardware class when its weights, quantized to
  ``bits_per_weight`` bits, take no more than ``(1 - headroom)`` of the
  machine's memory.
* The *best local model* of a class on a given day is the highest-scoring
  open-weight model that fits and was already released.
* Its *lag* on that day is the number of days since a closed-weight model
  first scored at least as high (the "same-score" rule). If no closed model
  has reached that score yet, the lag is zero.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Iterable, Optional, Sequence

DAYS_PER_MONTH = 30.4375


@dataclass(frozen=True)
class Model:
    """One scored model release."""

    name: str
    org: str
    released: date
    score: float
    open_weights: bool
    params_b: Optional[float] = None  # total parameters, in billions


@dataclass(frozen=True)
class Tier:
    """A hardware class. ``memory_gb=None`` means "any size"."""

    id: str
    label: str
    hardware: str
    memory_gb: Optional[float] = None


@dataclass(frozen=True)
class Segment:
    """A stretch of time during which one model was the best of its class."""

    start: date
    model: Model
    matched: Optional[Model]  # first closed model to score at least as high

    def lag_days(self, on: date) -> int:
        """Days behind the closed frontier on a given day (never negative)."""
        if self.matched is None:
            return 0
        return max(0, (on - self.matched.released).days)


def max_params_b(memory_gb: float, bits_per_weight: float, headroom: float) -> float:
    """Largest model, in billions of parameters, that fits in ``memory_gb``.

    One billion parameters at ``bits_per_weight`` bits take
    ``bits_per_weight / 8`` GB. ``headroom`` is the share of memory kept free
    for the context window, the runtime and the operating system.
    """
    if memory_gb <= 0 or bits_per_weight <= 0 or not 0 <= headroom < 1:
        raise ValueError("memory and bits per weight must be positive, headroom in [0, 1)")
    return memory_gb * (1 - headroom) * 8 / bits_per_weight


def months(days: float) -> float:
    """Days expressed in average calendar months, to one decimal place."""
    return round(days / DAYS_PER_MONTH, 1)


def first_closed_at_or_above(closed: Sequence[Model], score: float) -> Optional[Model]:
    """Earliest-released closed model whose score is at least ``score``."""
    hits = [m for m in closed if m.score >= score]
    if not hits:
        return None
    return min(hits, key=lambda m: (m.released, -m.score, m.name))


def frontier_on(closed: Sequence[Model], on: date) -> Optional[Model]:
    """Highest-scoring closed model released on or before ``on``."""
    live = [m for m in closed if m.released <= on]
    if not live:
        return None
    return max(live, key=lambda m: (m.score, -m.released.toordinal(), m.name))


def fits(model: Model, limit_b: Optional[float]) -> bool:
    """Whether a model belongs to a class with the given parameter limit.

    ``limit_b=None`` is the "any size" class and accepts every model. Sized
    classes skip models whose parameter count is unknown: guessing would put a
    datacenter model on a laptop.
    """
    if limit_b is None:
        return True
    return model.params_b is not None and model.params_b <= limit_b


def tier_segments(
    models: Iterable[Model],
    limit_b: Optional[float],
    until: date,
) -> list[Segment]:
    """History of the best open-weight model that fits, as non-overlapping segments.

    A new segment starts on the day a fitting open model beats the previous
    best score. Models released after ``until`` are ignored.
    """
    models = list(models)
    closed = [m for m in models if not m.open_weights]
    candidates = sorted(
        (m for m in models if m.open_weights and m.released <= until and fits(m, limit_b)),
        key=lambda m: (m.released, -m.score, m.name),
    )
    segments: list[Segment] = []
    best: Optional[Model] = None
    for m in candidates:
        if best is not None and m.score <= best.score:
            continue
        best = m
        seg = Segment(start=m.released, model=m, matched=first_closed_at_or_above(closed, m.score))
        if segments and segments[-1].start == m.released:
            segments[-1] = seg  # two records on one day: keep the higher
        else:
            segments.append(seg)
    return segments


def segment_on(segments: Sequence[Segment], on: date) -> Optional[Segment]:
    """The segment in force on a given day, if any."""
    current = None
    for seg in segments:
        if seg.start <= on:
            current = seg
        else:
            break
    return current


def smallest_fitting_tier(model: Model, limits: Sequence[tuple[str, Optional[float]]]) -> Optional[str]:
    """Id of the smallest class a model fits in. ``limits`` is ordered small to large."""
    for tier_id, limit_b in limits:
        if fits(model, limit_b):
            return tier_id
    return None
