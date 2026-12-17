"""Build the site data: download the sources, measure the gap, write the outputs.

    python -m localgap.build                    # download and rebuild everything
    python -m localgap.build --from-dir DIR     # use Epoch files already on disk
    python -m localgap.build --arena-dir DIR    # use LMArena files already on disk
    python -m localgap.build --hf-file FILE     # use saved Hugging Face answers
    python -m localgap.build --as-of 2026-11-24 # measure the gap as of another day
    python -m localgap.build --check            # compute and print, write nothing

Outputs:

* ``docs/data/gap.json``  the numbers, for the page and for anyone who wants them
* ``docs/data/log.csv``   the headline gap published each day (append-only)
* ``docs/data/scales.csv`` the gap on every scale, each day (append-only)
* ``docs/index.html``     the page, rendered from ``site/index.template.html``
* ``README.md``           the "latest numbers" table between the gap markers
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import sys
import tomllib
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from . import arena, benchmarks, epoch, events, releases
from .core import (
    Model,
    Segment,
    Tier,
    first_closed_at_or_above,
    fits,
    frontier_on,
    max_params_b,
    months,
    segment_on,
    tier_segments,
)

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = 2
MIN_MODELS = 30  # refuse to publish from a file that lost most of its rows
LOG_FIELDS = ["date", "tier", "lag_days", "model", "score", "matched_model", "matched_released"]
KEEP_TESTS = 8  # hands-on tests shown per model


# --------------------------------------------------------------------------- formatting


def fmt_date(d: date) -> str:
    return f"{d.day} {d.strftime('%b %Y')}"


def fmt_month(d: date) -> str:
    return d.strftime("%b %Y")


def fmt_params(params_b: Optional[float]) -> str:
    if params_b is None:
        return "size unknown"
    if params_b >= 1000:
        return f"{params_b / 1000:.1f}".rstrip("0").rstrip(".") + "T"
    if params_b >= 10:
        return f"{params_b:.0f}B"
    if params_b >= 1:
        return f"{params_b:.1f}".rstrip("0").rstrip(".") + "B"
    return f"{params_b * 1000:.0f}M"


def fmt_months(days: int) -> str:
    return f"{months(days):.1f}"


def plural(n: int, word: str) -> str:
    return f"{n:,} {word}" if n == 1 else f"{n:,} {word}s"


# --------------------------------------------------------------------------- config & data


def load_config(path: Path) -> dict:
    with path.open("rb") as fh:
        cfg = tomllib.load(fh)
    if not cfg.get("tier"):
        raise SystemExit("config.toml defines no [[tier]]")
    return cfg


def tiers_from_config(cfg: dict) -> list[tuple[Tier, Optional[float]]]:
    """Hardware classes with their parameter limits, smallest first, 'any size' last."""
    fit = cfg["fit"]
    out = []
    for raw in cfg["tier"]:
        tier = Tier(id=raw["id"], label=raw["label"], hardware=raw.get("hardware", ""), memory_gb=raw.get("memory_gb"))
        limit = None
        if tier.memory_gb is not None:
            limit = max_params_b(tier.memory_gb, fit["bits_per_weight"], fit["headroom"])
        out.append((tier, limit))
    out.sort(key=lambda pair: (pair[1] is None, pair[1] or 0))
    return out


@dataclass
class Inputs:
    """Everything read from outside, before any gap is computed."""

    models: list[Model]
    unsized: list[dict]
    archive: Optional[epoch.Archive] = None
    resolver: Optional[epoch.ParamResolver] = None
    dates: Optional[epoch.DateIndex] = None
    arena_rows: dict[str, list[dict]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def _arena_rows(name: str, arena_dir: Optional[Path], offline: bool) -> Optional[list[dict]]:
    if arena_dir is not None:
        parquet, plain = arena_dir / f"{name}.parquet", arena_dir / f"{name}.csv"
        if parquet.exists():
            return arena.rows_from_parquet(parquet.read_bytes())
        if plain.exists():
            return arena.rows_from_csv(plain.read_text(encoding="utf-8-sig"))
        return None
    if offline:
        return None
    return arena.rows_from_parquet(epoch.fetch(arena.PARQUET_URL.format(arena=name), timeout=180))


def load_inputs(cfg: dict, from_dir: Optional[Path] = None, arena_dir: Optional[Path] = None) -> Inputs:
    if from_dir is not None:
        archive = epoch.Archive.from_dir(from_dir)
        params_text = epoch.params_text_from_dir(from_dir)
    else:
        archive = epoch.Archive.from_bytes(epoch.fetch(cfg["data"]["eci_url"]))
        params_text = epoch.fetch(cfg["data"]["models_url"]).decode("utf-8-sig")
    eci_rows = epoch.read_eci_rows(archive.text(epoch.ECI_MEMBER))
    resolver = epoch.ParamResolver(
        epoch.read_params_index(params_text),
        epoch.read_overrides(ROOT / "data" / "params_overrides.csv"),
    )
    models, unsized = epoch.build_models(eci_rows, resolver)
    model_meta = epoch.read_model_metadata(archive.text("model_metadata.csv")) if archive.has("model_metadata.csv") else {}
    inputs = Inputs(
        models=models,
        unsized=unsized,
        archive=archive,
        resolver=resolver,
        dates=epoch.build_date_index(eci_rows, model_meta, params_text),
    )
    # A second source must never take the page down: if LMArena cannot be read,
    # say so and publish the rest.
    for name in cfg["data"].get("arenas", []):
        if name not in arena.ARENAS:
            inputs.notes.append(f"unknown arena '{name}' in config.toml")
            continue
        try:
            rows = _arena_rows(name, arena_dir, offline=from_dir is not None)
        except epoch.DataError as exc:
            inputs.notes.append(f"LMArena {name} skipped: {exc}")
            continue
        if rows:
            inputs.arena_rows[name] = rows
        else:
            inputs.notes.append(f"LMArena {name} skipped: no data given")
    return inputs


def check_models(models: list[Model]) -> None:
    n_open = sum(m.open_weights for m in models)
    n_closed = len(models) - n_open
    if n_open < MIN_MODELS or n_closed < MIN_MODELS:
        raise epoch.DataError(
            f"only {n_open} open and {n_closed} closed scored models found; "
            f"expected at least {MIN_MODELS} of each. Epoch's file format may have changed."
        )


def extra_scales(inputs: Inputs, cfg: dict, as_of: date) -> dict[str, list[dict]]:
    """Gap on every scale other than the composite index, per hardware class."""
    limits = [(tier.id, limit) for tier, limit in tiers_from_config(cfg)]
    out: dict[str, list[dict]] = {tier_id: [] for tier_id, _ in limits}
    if inputs.resolver is None:
        return out
    for name, rows in inputs.arena_rows.items():
        found = arena.compute(rows, name, limits, inputs.resolver, inputs.dates, as_of)
        if not found:
            inputs.notes.append(f"LMArena {name} skipped: too few dated models in the snapshot")
        for tier_id, entry in found.items():
            out[tier_id].append(entry)
    if inputs.archive is not None:
        found = benchmarks.compute(
            inputs.archive,
            cfg.get("benchmark", []),
            limits,
            inputs.resolver,
            as_of,
            fresh_days=int(cfg["data"].get("benchmark_fresh_days", 240)),
            min_closed=int(cfg["data"].get("benchmark_min_closed", 12)),
        )
        for tier_id, entries in found.items():
            out[tier_id].extend(entries)
    return out


def hub_fetcher(saved: Optional[Path]):
    """How to ask the Hugging Face Hub: live, or from answers saved in a file.

    The file maps each request URL to the JSON the Hub returned for it.
    """
    if saved is None:
        return releases.fetch_json
    answers = json.loads(saved.read_text(encoding="utf-8"))

    def fetch(url: str):
        if url not in answers:
            raise epoch.DataError(f"no saved answer for {url}")
        return answers[url]

    return fetch


def unscored_releases(inputs: Inputs, cfg: dict, as_of: date, fetch) -> list[dict]:
    """Recent open-weight releases that have no index score yet."""
    settings = cfg.get("releases", {})
    if fetch is None or inputs.resolver is None or not settings.get("authors"):
        return []
    limits = [(tier.id, limit) for tier, limit in tiers_from_config(cfg)]
    found, notes = releases.collect(settings, as_of, (m.name for m in inputs.models), inputs.resolver, limits, fetch)
    inputs.notes.extend(notes)
    return found


def read_evidence(path: Path) -> dict[str, list[dict]]:
    """``data/evidence.json`` as {normalized model name: hands-on test reports}.

    Part of that file is collected automatically from the web, so every entry
    is checked again here: an entry without an ordinary web link is dropped.
    """
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    models = raw.get("models") if isinstance(raw, dict) else None
    if not isinstance(models, dict):
        return {}
    out: dict[str, list[dict]] = {}
    for name, items in models.items():
        if not isinstance(items, list):
            continue
        kept = [i for i in items if isinstance(i, dict) and str(i.get("url", "")).startswith(("https://", "http://"))]
        if kept:
            out[epoch._norm(name)] = kept
    return out


def read_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


# --------------------------------------------------------------------------- the numbers


def model_json(m: Optional[Model]) -> Optional[dict]:
    if m is None:
        return None
    out = {"name": m.name, "org": m.org, "score": round(m.score, 1), "released": m.released.isoformat()}
    if m.open_weights:
        out["params_b"] = None if m.params_b is None else round(m.params_b, 2)
    return out


def summarize(tier: Tier, seg: Optional[Segment], as_of: date, too_large_for: Optional[Tier] = None) -> str:
    """One or two plain sentences describing where a hardware class stands.

    ``too_large_for`` names the largest sized class when the "any size" leader
    does not fit in it.
    """
    if seg is None:
        return f"No scored open-weight model fits in {tier.label} yet."
    m = seg.model
    size = "" if m.params_b is None else f"{fmt_params(m.params_b)} parameters, "
    if tier.memory_gb is None:
        lead = f"The strongest open-weight model of any size is {m.name} ({size}released {fmt_date(m.released)})."
        if too_large_for is not None:
            lead += f" It is too large for a {too_large_for.label} machine."
    else:
        lead = f"The strongest open-weight model that fits in {tier.label} is {m.name} ({size}released {fmt_date(m.released)})."
    days = seg.lag_days(as_of)
    if seg.matched is None:
        return f"{lead} No closed model has scored higher."
    if days == 0:
        return f"{lead} Closed models had not reached its score by {fmt_date(as_of)}."
    return (
        f"{lead} Closed models first reached its score on {fmt_date(seg.matched.released)} "
        f"with {seg.matched.name}, {plural(days, 'day')} ago."
    )


SHORT_LABELS = {"eci": "the composite index", "arena-text": "chat, by human vote", "arena-webdev": "web apps, by human vote"}


def short_label(scale: dict) -> str:
    """A scale's name for use inside a sentence: 'trick questions', not 'Trick questions (SimpleBench)'."""
    if scale["id"] in SHORT_LABELS:
        return SHORT_LABELS[scale["id"]]
    text = scale["label"].split(" (", 1)[0]
    return text[:1].lower() + text[1:]


def scale_range(scales: list[dict]) -> Optional[dict]:
    """Closest and furthest scale for one class, with a sentence that says so."""
    if len(scales) < 2:
        return None
    low = min(scales, key=lambda s: s["lag_days"])
    high = max(scales, key=lambda s: s["lag_days"])
    if low["lag_days"] == high["lag_days"]:
        return None
    return {
        "count": len(scales),
        "min": {"id": low["id"], "label": low["label"], "lag_months": low["lag_months"]},
        "max": {"id": high["id"], "label": high["label"], "lag_months": high["lag_months"]},
        "text": (
            f"Across {len(scales)} separate scales the gap runs from {low['lag_months']:.1f} months "
            f"({short_label(low)}) to {high['lag_months']:.1f} months ({short_label(high)})."
        ),
    }


def evidence_for(name: str, evidence: dict[str, list[dict]]) -> list[dict]:
    for variant in epoch.name_variants(name):
        hit = evidence.get(epoch._norm(variant))
        if hit:
            return sorted(hit, key=lambda item: item.get("published") or "", reverse=True)
    return []


def log_rows_for(data_as_of: str, tiers_out: list[dict]) -> list[dict]:
    rows = []
    for tier in tiers_out:
        now = tier["now"]
        if now is None:
            continue
        rows.append(
            {
                "date": data_as_of,
                "tier": tier["id"],
                "lag_days": now["lag_days"],
                "model": now["model"]["name"],
                "score": now["model"]["score"],
                "matched_model": now["matched"]["name"] if now["matched"] else "",
                "matched_released": now["matched"]["released"] if now["matched"] else "",
            }
        )
    return rows


def compute(models: list[Model], unsized: list[dict], cfg: dict, as_of: date, extras: Optional[dict] = None) -> dict:
    """Measure everything. ``extras`` carries what is not the composite index:
    ``scales`` (per class), ``evidence`` (per model), ``unscored`` (releases
    waiting for a score), ``log_rows`` (published history) and ``notes``
    (sources that could not be read)."""
    extras = extras or {}
    more_scales = extras.get("scales", {})
    evidence = extras.get("evidence", {})
    tiers = tiers_from_config(cfg)
    closed = [m for m in models if not m.open_weights]
    frontier = frontier_on(closed, as_of)
    if frontier is None:
        raise epoch.DataError(f"no closed model released on or before {as_of}")
    sized = [(t, lim) for t, lim in tiers if lim is not None]
    largest = sized[-1][0] if sized else None
    largest_limit = sized[-1][1] if sized else None

    tiers_out = []
    tier_segments_all = []
    for tier, limit in tiers:
        segments = tier_segments(models, limit, as_of)
        tier_segments_all.append((tier.id, segments))
        seg = segment_on(segments, as_of)
        now = None
        scales: list[dict] = []
        if seg is not None:
            days = seg.lag_days(as_of)
            now = {
                "lag_days": days,
                "lag_months": months(days),
                "lag_at_release_days": seg.lag_days(seg.model.released),
                "points_behind": round(max(0.0, frontier.score - seg.model.score), 1),
                "model": model_json(seg.model),
                "matched": model_json(seg.matched),
            }
            scales.append(
                benchmarks.scale_entry("eci", "Composite index (Epoch ECI)", "Overall", "Epoch Capabilities Index", seg, as_of)
            )
        scales.extend(more_scales.get(tier.id, []))
        too_large = (
            tier.memory_gb is None
            and seg is not None
            and seg.model.params_b is not None
            and largest_limit is not None
            and seg.model.params_b > largest_limit
        )
        tiers_out.append(
            {
                "id": tier.id,
                "label": tier.label,
                "hardware": tier.hardware,
                "memory_gb": tier.memory_gb,
                "max_params_b": None if limit is None else round(limit, 1),
                "now": now,
                "summary": summarize(tier, seg, as_of, largest if too_large else None),
                "scales": scales,
                "range": scale_range(scales),
                "evidence": evidence_for(seg.model.name, evidence) if seg is not None else [],
                "segments": [
                    {
                        "start": s.start.isoformat(),
                        "model": s.model.name,
                        "params_b": None if s.model.params_b is None else round(s.model.params_b, 2),
                        "score": round(s.model.score, 1),
                        "matched_model": s.matched.name if s.matched else None,
                        "matched_released": s.matched.released.isoformat() if s.matched else None,
                    }
                    for s in segments
                ],
            }
        )

    # Recent open-weight releases, newest first.
    since = as_of - timedelta(days=int(cfg["data"].get("recent_days", 120)))
    recent = []
    for m in sorted((m for m in models if m.open_weights and since <= m.released <= as_of), key=lambda m: (m.released, m.score), reverse=True):
        matched = first_closed_at_or_above(closed, m.score)
        fit_id = None
        if m.params_b is not None:
            fit_id = next((t.id for t, lim in tiers if fits(m, lim)), None)
        recent.append(
            {
                "released": m.released.isoformat(),
                "model": m.name,
                "org": m.org,
                "params_b": None if m.params_b is None else round(m.params_b, 2),
                "score": round(m.score, 1),
                "fits": fit_id,
                "lag_at_release_days": 0 if matched is None else max(0, (m.released - matched.released).days),
            }
        )

    # What moved the gap. Today's numbers join the published log so that a
    # change since the last run shows up as an event.
    today_rows = log_rows_for(as_of.isoformat(), tiers_out)
    published = [r for r in extras.get("log_rows", ()) if r.get("date") != as_of.isoformat()] + today_rows
    history_start = date.fromisoformat(cfg.get("site", {}).get("history_start", "2024-01-01"))
    event_list, frontier_history = events.build(tier_segments_all, closed, as_of, published, since=history_start)

    fit = cfg["fit"]
    return {
        "schema": SCHEMA,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "as_of": as_of.isoformat(),
        "data_through": max(m.released for m in models if m.released <= as_of).isoformat(),
        "method": {
            "index": "Epoch Capabilities Index (ECI)",
            "rule": "days since a closed-weight model first scored at least as high",
            "bits_per_weight": fit["bits_per_weight"],
            "headroom": fit["headroom"],
        },
        "counts": {"open": sum(m.open_weights for m in models), "closed": len(closed)},
        "frontier": model_json(frontier),
        "frontier_history": frontier_history,
        "tiers": tiers_out,
        "events": event_list,
        "releases": recent,
        "unscored": [{**item, "evidence": evidence_for(item["model"], evidence)[:2]} for item in extras.get("unscored", [])],
        "unsized": [
            {"model": u["model"], "score": round(u["score"], 1), "released": u["released"].isoformat()}
            for u in sorted(unsized, key=lambda u: -u["score"])
        ],
        "notes": list(extras.get("notes", [])),
        "sources": [
            {"name": "Epoch AI, Capabilities and benchmarking", "url": "https://epoch.ai/benchmarks", "license": "CC BY 4.0"},
            {"name": "Epoch AI, Data on AI models", "url": "https://epoch.ai/data/ai-models", "license": "CC BY 4.0"},
            {"name": "LMArena leaderboard dataset", "url": arena.DATASET_URL, "license": "CC BY 4.0"},
        ],
    }


def lag_on(tier_out: dict, on: date) -> Optional[int]:
    """Lag in days for a class on a past day, from its published segments."""
    current = None
    for seg in tier_out["segments"]:
        if date.fromisoformat(seg["start"]) <= on:
            current = seg
        else:
            break
    if current is None:
        return None
    if current["matched_released"] is None:
        return 0
    return max(0, (on - date.fromisoformat(current["matched_released"])).days)


def month_starts(start: date, end: date) -> list[date]:
    out, d = [], date(start.year, start.month, 1)
    if d < start:
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    while d <= end:
        out.append(d)
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return out


# --------------------------------------------------------------------------- writers


def write_json(data: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def write_log(data: dict, path: Path) -> None:
    """Record today's published numbers; rerunning the same day replaces its rows."""
    rows = [r for r in read_log(path) if r.get("date") != data["as_of"]]
    rows.extend(log_rows_for(data["as_of"], data["tiers"]))
    rows.sort(key=lambda r: r["date"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=LOG_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


SCALE_FIELDS = ["date", "tier", "scale", "lag_days", "model", "matched_model", "matched_released"]


def write_scale_log(data: dict, path: Path) -> None:
    """Record today's gap on every scale. Ratings and benchmark tables change
    without notice, so this file is the only history those scales have."""
    rows = [r for r in read_log(path) if r.get("date") != data["as_of"]]
    for tier in data["tiers"]:
        for scale in tier["scales"]:
            matched = scale.get("matched") or {}
            rows.append(
                {
                    "date": data["as_of"],
                    "tier": tier["id"],
                    "scale": scale["id"],
                    "lag_days": scale["lag_days"],
                    "model": scale["model"]["name"],
                    "matched_model": matched.get("name", ""),
                    "matched_released": matched.get("released", ""),
                }
            )
    rows.sort(key=lambda r: r["date"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=SCALE_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def readme_block(data: dict) -> str:
    as_of = date.fromisoformat(data["as_of"])
    lines = [
        "| Hardware class | Strongest open-weight model that fits | Behind the closed frontier | Closed models were there | Across all scales |",
        "|---|---|---|---|---|",
    ]
    for tier in data["tiers"]:
        now = tier["now"]
        name = f"**{tier['label']}** ({tier['hardware']})"
        if now is None:
            lines.append(f"| {name} | none scored yet | | | |")
            continue
        model = now["model"]
        matched = now["matched"]
        there = f"{fmt_date(date.fromisoformat(matched['released']))} ({matched['name']})" if matched else "not yet"
        spread = tier.get("range")
        across = f"{spread['min']['lag_months']:.1f} to {spread['max']['lag_months']:.1f} months" if spread else ""
        lines.append(
            f"| {name} | {model['name']} ({fmt_params(model.get('params_b'))}) "
            f"| **{now['lag_months']:.1f} months** ({plural(now['lag_days'], 'day')}) | {there} | {across} |"
        )
    f = data["frontier"]
    lines.append("")
    lines.append(
        f"As of {fmt_date(as_of)}. Closed frontier: {f['name']} ({f['org']}). "
        f"The headline column uses the [Epoch Capabilities Index](https://epoch.ai/eci); "
        f"the last column spans every scale tracked, including [LMArena](https://lmarena.ai) votes and single benchmarks."
    )
    return "\n".join(lines)


START, END = "<!-- gap:start -->", "<!-- gap:end -->"


def update_readme(data: dict, path: Path) -> bool:
    if not path.exists():
        return False
    text = path.read_text(encoding="utf-8")
    if START not in text or END not in text:
        return False
    head, rest = text.split(START, 1)
    _old, tail = rest.split(END, 1)
    path.write_text(f"{head}{START}\n{readme_block(data)}\n{END}{tail}", encoding="utf-8")
    return True


# --------------------------------------------------------------------------- page


def e(value) -> str:
    return html.escape(str(value), quote=True)


def nice_axis_max(value: float, step: float = 3.0) -> float:
    """Smallest multiple of ``step`` that leaves room above ``value``."""
    top = step
    while top < value * 1.12:
        top += step
    return top


def _ticks(axis_max: float, step: float) -> str:
    out, value = [], 0.0
    while value <= axis_max + 1e-9:
        out.append(f'<span style="left:{value / axis_max * 100:.2f}%">{value:.0f}</span>')
        value += step
    return "".join(out)


def _per_tier(tiers: list[dict], default_id: str, render) -> str:
    """One block per hardware class; the page shows the selected one."""
    blocks = []
    for tier in tiers:
        hidden = "" if tier["id"] == default_id else " hidden"
        blocks.append(f'<div class="per-tier" data-tier="{e(tier["id"])}"{hidden}>{render(tier)}</div>')
    return "".join(blocks)


def _scale_note(entry: dict) -> str:
    model = entry["model"]
    note = model["name"]
    if model.get("params_b") is not None:
        note += f" ({fmt_params(model['params_b'])})"
    matched = entry.get("matched")
    if matched:
        note += f". Closed models were at this level in {fmt_month(date.fromisoformat(matched['released']))} ({matched['name']})."
    else:
        note += ". No closed model has scored higher."
    if entry.get("snapshot"):
        note += f" Ratings from {fmt_date(date.fromisoformat(entry['snapshot']))}."
    return note


def render_tasks(tier: dict) -> str:
    scales = tier["scales"]
    if not scales:
        return '<p class="sub">No scored model fits this class yet.</p>'
    top = max(s["lag_months"] for s in scales)
    step = 6.0 if top > 18 else 3.0
    axis_max = nice_axis_max(top, step)
    groups: list[tuple[str, list[dict]]] = []
    for entry in scales:
        if groups and groups[-1][0] == entry["group"]:
            groups[-1][1].append(entry)
        else:
            groups.append((entry["group"], [entry]))
    parts = []
    for group, entries in groups:
        rows = []
        for entry in entries:
            width = min(100.0, entry["lag_months"] / axis_max * 100)
            main = " is-main" if entry["id"] == "eci" else ""
            rows.append(
                f'<li class="task{main}"><details><summary>'
                f'<span class="task-label">{e(entry["label"])}</span>'
                f'<span class="task-plot"><span class="bar" style="width:{width:.2f}%"></span>'
                f'<span class="task-value">{entry["lag_months"]:.1f}<span class="visually-hidden"> months behind</span></span></span>'
                f'</summary><p class="task-note">{e(_scale_note(entry))}</p></details></li>'
            )
        parts.append(f'<h3 class="group">{e(group)}</h3><ul class="tasks">{"".join(rows)}</ul>')
    parts.append(f'<div class="axis" aria-hidden="true"><div class="axis-scale">{_ticks(axis_max, step)}</div></div>')
    return "".join(parts)


EVENT_KINDS = {"local": "Local release", "frontier": "Frontier release", "revision": "Rescored"}


def event_html(event: dict, tier_id: str) -> str:
    """The sentence for one event, as it reads for one hardware class."""
    name = f"<strong>{e(event['model'])}</strong>"
    if event["type"] == "frontier":
        gain = event.get("gain")
        if gain:
            return f"{name} ({e(event['org'])}) raised the closed frontier by {gain:.1f} points, to {event['score']:.1f}."
        return f"{name} ({e(event['org'])}) set the closed frontier at {event['score']:.1f}."
    change = next((t for t in event["tiers"] if t["id"] == tier_id), None)
    before, after = (change or {}).get("before_days"), (change or {}).get("after_days")
    if event["type"] == "local":
        size = f" ({e(fmt_params(event['params_b']))})" if event.get("params_b") is not None else ""
        if before is None:
            return f"{name}{size} released, the first scored model of this class. The gap started at {fmt_months(after)} months."
        if fmt_months(before) == fmt_months(after):
            return f"{name}{size} released and took the lead in this class. The gap stayed at {fmt_months(after)} months."
        return f"{name}{size} released. The gap fell from {fmt_months(before)} to {fmt_months(after)} months."
    lead = f"{name} got its score" if event.get("reason") == "scored" else f"Scores were revised ({name})"
    return f"{lead}. The gap moved from {fmt_months(before)} to {fmt_months(after)} months."


def _event_items(events_for_tier: list[dict], tier_id: str) -> str:
    items = []
    for ev in events_for_tier:
        day = date.fromisoformat(ev["date"])
        items.append(
            f'<li class="event event-{e(ev["type"])}"><time datetime="{e(ev["date"])}">{e(fmt_date(day))}</time>'
            f'<p><span class="visually-hidden">{e(EVENT_KINDS[ev["type"]])}: </span>{event_html(ev, tier_id)}</p></li>'
        )
    return "".join(items)


def render_events(tier: dict, all_events: list[dict], shown: int = 8, kept: int = 40) -> str:
    mine = [ev for ev in all_events if ev["type"] == "frontier" or any(t["id"] == tier["id"] for t in ev["tiers"])][:kept]
    if not mine:
        return '<p class="sub">Nothing has moved this class in the period shown.</p>'
    out = f'<ol class="events">{_event_items(mine[:shown], tier["id"])}</ol>'
    if len(mine) > shown:
        out += (
            f'<details class="more"><summary>Show {len(mine) - shown} earlier events</summary>'
            f'<ol class="events">{_event_items(mine[shown:], tier["id"])}</ol></details>'
        )
    return out


def _safe_url(url: str) -> str:
    return url if url.startswith(("https://", "http://")) else "#"


def _test_items(items: list[dict]) -> str:
    rows = []
    for item in items:
        facts = [item[k] for k in ("hardware", "quant", "speed") if item.get(k)]
        when = fmt_date(date.fromisoformat(item["published"])) if item.get("published") else ""
        meta = ", ".join(x for x in (item.get("site", ""), when) if x)
        rows.append(
            f'<li class="test"><a href="{e(_safe_url(item.get("url", "#")))}" rel="nofollow noopener">{e(item.get("title", "Untitled"))}</a>'
            f'<span class="test-meta">{e(meta)}</span>'
            + (f'<span class="test-facts">{e("; ".join(facts))}</span>' if facts else "")
            + (f'<p>{e(item["summary"])}</p>' if item.get("summary") else "")
            + "</li>"
        )
    return "".join(rows)


def render_evidence(tier: dict, shown: int = 4) -> str:
    now = tier["now"]
    if now is None:
        return '<p class="sub">No scored model fits this class yet.</p>'
    model = now["model"]["name"]
    if tier["memory_gb"] is None:
        return f'<p class="sub">{e(model)} needs datacenter hardware, so there is nothing to try at home. Pick a memory size above.</p>'
    items = (tier.get("evidence") or [])[:KEEP_TESTS]
    if not items:
        return f'<p class="sub">No hands-on tests of {e(model)} are on file yet.</p>'
    out = (
        f'<p class="sub">Tests of {e(model)}, the strongest scored model that fits {e(tier["label"])}.</p>'
        f'<ul class="tests">{_test_items(items[:shown])}</ul>'
    )
    if len(items) > shown:
        out += (
            f'<details class="more"><summary>Show {len(items) - shown} more tests</summary>'
            f'<ul class="tests">{_test_items(items[shown:])}</ul></details>'
        )
    return out


def render_unscored(data: dict, cfg: dict) -> str:
    """The list of releases Epoch has not scored yet, or nothing when there are none."""
    items = data.get("unscored") or []
    if not items:
        return ""
    labels = {t["id"]: t["label"] for t in data["tiers"] if t["memory_gb"] is not None}
    window = int(cfg.get("releases", {}).get("window_days", 45))
    rows = []
    for item in items:
        day = date.fromisoformat(item["released"])
        facts = [item["org"], fmt_params(item["params_b"])]
        if item.get("fits") in labels:
            facts.append(f"fits {labels[item['fits']]}")
        elif item.get("params_b") is not None:
            facts.append("datacenter size")
        first = (item.get("evidence") or [None])[0]
        test = ""
        if first:
            test = (
                f'<span class="org">First test: <a href="{e(_safe_url(first.get("url", "#")))}" rel="nofollow noopener">'
                f'{e(first.get("title", "Untitled"))}</a></span>'
            )
        rows.append(
            f'<li><time datetime="{e(item["released"])}">{e(fmt_date(day))}</time><div>'
            f'<a href="{e(_safe_url(item["url"]))}" rel="nofollow noopener">{e(item["model"])}</a>'
            f'<span class="org">{e(", ".join(facts))}</span>{test}</div></li>'
        )
    return (
        '<h3 class="chart-title first">Waiting for a score</h3>'
        f'<p class="sub">Open-weight models published in the last {window} days that Epoch has not scored. '
        "They are missing from every number above until it does.</p>"
        f'<ul class="pending">{"".join(rows)}</ul>'
        '<h3 class="chart-title">Scored</h3>'
    )


def write_discovery(root: Path, url: str, modified: str) -> None:
    from xml.etree import ElementTree as ET
    url = url.rstrip("/") + "/"
    sitemap = ET.Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
    page = ET.SubElement(sitemap, "url")
    ET.SubElement(page, "loc").text = url
    ET.SubElement(page, "lastmod").text = date.fromisoformat(modified).isoformat()
    from .reports import PAGES
    for slug in PAGES:
        entry = ET.SubElement(sitemap, "url")
        ET.SubElement(entry, "loc").text = url + slug + "/"
    ET.ElementTree(sitemap).write(root / "sitemap.xml", encoding="utf-8", xml_declaration=True)
    (root / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {url}sitemap.xml\n", encoding="utf-8")


def render_page(data: dict, cfg: dict, template: str) -> str:
    site = cfg["site"]
    fit = cfg["fit"]
    as_of = date.fromisoformat(data["as_of"])
    tiers = data["tiers"]
    default_id = site.get("default_tier", tiers[0]["id"])
    default = next((t for t in tiers if t["id"] == default_id), tiers[0])

    picker = []
    for t in tiers:
        checked = " checked" if t["id"] == default["id"] else ""
        picker.append(
            f'<label class="pick"><input type="radio" name="tier" id="tier-{e(t["id"])}" value="{e(t["id"])}"{checked}>'
            f"<span>{e(t['label'])}</span></label>"
        )

    # Comparison bars
    lags = [t["now"]["lag_months"] for t in tiers if t["now"]]
    axis_max = nice_axis_max(max(lags) if lags else 3.0)
    rows = []
    for t in tiers:
        now = t["now"]
        selected = " is-selected" if t["id"] == default["id"] else ""
        if now is None:
            rows.append(
                f'<li class="row{selected}" data-tier="{e(t["id"])}"><div class="row-head"><span class="row-label">{e(t["label"])}</span>'
                f'<span class="row-hw">{e(t["hardware"])}</span></div><p class="row-note">No scored open-weight model fits yet.</p></li>'
            )
            continue
        width = min(100.0, now["lag_months"] / axis_max * 100)
        model = now["model"]
        matched = now["matched"]
        note = model["name"]
        if model.get("params_b") is not None:
            note += f" ({fmt_params(model['params_b'])} parameters)"
        if matched:
            note += f". Closed models were at this level in {fmt_month(date.fromisoformat(matched['released']))} ({matched['name']})."
        else:
            note += ". No closed model has scored higher."
        rows.append(
            f'<li class="row{selected}" data-tier="{e(t["id"])}" data-days="{now["lag_days"]}">'
            f'<div class="row-head"><span class="row-label">{e(t["label"])}</span><span class="row-hw">{e(t["hardware"])}</span></div>'
            f'<div class="row-plot"><span class="bar" style="width:{width:.2f}%"></span>'
            f'<span class="row-value">{now["lag_months"]:.1f}</span></div>'
            f'<p class="row-note">{e(note)}</p></li>'
        )

    # Recent releases
    labels = {t["id"]: t["label"] for t in tiers}
    rel_rows = []
    for r in data["releases"][:10]:
        d = date.fromisoformat(r["released"])
        fits_in = labels.get(r["fits"], "Unknown") if r["fits"] else "Unknown"
        if r["fits"] == tiers[-1]["id"] and tiers[-1]["memory_gb"] is None:
            fits_in = "Datacenter"
        size = e(fmt_params(r["params_b"]))
        rel_rows.append(
            f"<tr><td>{e(fmt_date(d))}</td><th scope=\"row\">{e(r['model'])}"
            f"<span class=\"org\">{e(r['org'])}<span class=\"size-inline\">, {size}</span></span></th>"
            f"<td class=\"num col-size\">{size}</td><td>{e(fits_in)}</td>"
            f"<td class=\"num\">{fmt_months(r['lag_at_release_days'])} mo</td></tr>"
        )
    if not rel_rows:
        rel_rows.append('<tr><td colspan="5">No scored open-weight releases in this window.</td></tr>')

    # History table (the chart's twin)
    start = date.fromisoformat(site.get("history_start", "2024-01-01"))
    points = month_starts(start, as_of)
    if not points or points[-1] != as_of:
        points.append(as_of)
    head = "".join(f'<th scope="col" class="num">{e(t["label"])}</th>' for t in tiers)
    body = []
    for d in points:
        cells = []
        for t in tiers:
            lag = lag_on(t, d)
            cells.append(f'<td class="num">{"" if lag is None else fmt_months(lag)}</td>')
        body.append(f'<tr><th scope="row">{e(fmt_date(d))}</th>{"".join(cells)}</tr>')
    history_table = (
        f'<table><caption>Months behind the best closed model, by hardware class</caption>'
        f'<thead><tr><th scope="col">Date</th>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>'
    )

    # Level table (the staircase chart's twin): each new best closed model
    level_rows = "".join(
        f'<tr><th scope="row">{e(fmt_date(date.fromisoformat(h["date"])))}</th><td>{e(h["model"])}</td><td class="num">{h["score"]:.1f}</td></tr>'
        for h in data["frontier_history"]
        if date.fromisoformat(h["date"]) >= start
    )
    level_table = (
        '<table><caption>Each new best closed model, with its index score</caption>'
        f'<thead><tr><th scope="col">Released</th><th scope="col">Model</th><th scope="col" class="num">Score</th></tr></thead><tbody>{level_rows}</tbody></table>'
    )

    sized = [t for t in tiers if t["max_params_b"] is not None]
    parts = [
        f"{t['label']} holds models up to {fmt_params(t['max_params_b'])} parameters" if i == 0 else f"{t['label']} up to {fmt_params(t['max_params_b'])}"
        for i, t in enumerate(sized)
    ]
    limits_text = ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1] if parts else "no sized classes are configured"

    frontier = data["frontier"]
    hero_value = f"{default['now']['lag_months']:.1f}" if default["now"] else "n/a"
    json_ld = {
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": "Local AI Gap: how far open-weight models that fit home hardware lag the closed frontier",
        "description": (
            "Daily measurement, in days and months, of how far the strongest open-weight language model "
            "that fits in 32 GB, 128 GB or 512 GB of memory trails the best closed-weight model, "
            "on the Epoch Capabilities Index, LMArena human votes and individual benchmarks."
        ),
        "url": site["site_url"],
        "dateModified": data["as_of"],
        "inLanguage": "en",
        "variableMeasured": ["Days behind the closed frontier", "Epoch Capabilities Index"],
        "keywords": ["local LLM benchmarks", "open-weight models", "AI hardware"],
        "image": site["site_url"].rstrip("/") + "/assets/preview.png",
        "license": "https://creativecommons.org/licenses/by/4.0/",
        "creator": {"@type": "Person", "name": site["author"], "url": site["author_url"]},
        "isBasedOn": ["https://epoch.ai/benchmarks", arena.DATASET_URL],
        "distribution": [
            {"@type": "DataDownload", "encodingFormat": "application/json", "contentUrl": site["site_url"].rstrip("/") + "/data/gap.json"},
            {"@type": "DataDownload", "encodingFormat": "text/csv", "contentUrl": site["site_url"].rstrip("/") + "/data/scales.csv"}
        ],
    }

    def embed(obj) -> str:
        # Inside a script element "<" can start a tag or a comment; as \u003c it is only a character.
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")

    values = {
        "UPDATED_HUMAN": e(fmt_date(as_of)),
        "UPDATED_ISO": e(data["as_of"]),
        "DATA_THROUGH_HUMAN": e(fmt_date(date.fromisoformat(data["data_through"]))),
        "PICKER": "".join(picker),
        "HERO_VALUE": e(hero_value),
        "HERO_SUMMARY": e(default["summary"]),
        "HERO_RANGE": e(default["range"]["text"] if default.get("range") else ""),
        "COMPARE_ROWS": "".join(rows),
        "COMPARE_TICKS": _ticks(axis_max, 3.0),
        "TASKS": _per_tier(tiers, default["id"], render_tasks),
        "EVENTS": _per_tier(tiers, default["id"], lambda t: render_events(t, data["events"])),
        "EVIDENCE": _per_tier(tiers, default["id"], render_evidence),
        "UNSCORED": render_unscored(data, cfg),
        "RELEASES_ROWS": "".join(rel_rows),
        "RECENT_DAYS": e(cfg["data"].get("recent_days", 120)),
        "HISTORY_TABLE": history_table,
        "LEVEL_TABLE": level_table,
        "HISTORY_START": e(start.isoformat()),
        "FRONTIER_NAME": e(frontier["name"]),
        "FRONTIER_ORG": e(frontier["org"]),
        "FRONTIER_DATE": e(fmt_date(date.fromisoformat(frontier["released"]))),
        "BPW": e(f"{fit['bits_per_weight']:g}"),
        "FIT_PCT": e(f"{(1 - fit['headroom']) * 100:g}"),
        "LIMITS": e(limits_text),
        "N_OPEN": e(data["counts"]["open"]),
        "N_CLOSED": e(data["counts"]["closed"]),
        "REPO_URL": e(site["repo_url"]),
        "SITE_URL": e(site["site_url"]),
        "AUTHOR": e(site["author"]),
        "AUTHOR_URL": e(site["author_url"]),
        "JSON": embed(data),
        "JSON_LD": embed(json_ld),
    }
    out = template
    for key, value in values.items():
        out = out.replace("{{" + key + "}}", value)
    if "{{" in out:
        left = out[out.index("{{") : out.index("{{") + 40]
        raise SystemExit(f"template placeholder left unfilled near: {left!r}")
    return out


# --------------------------------------------------------------------------- CLI


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Measure how far local models lag the closed frontier.")
    parser.add_argument("--from-dir", type=Path, help="read Epoch's files from this folder instead of downloading")
    parser.add_argument("--arena-dir", type=Path, help="read LMArena snapshots (text.parquet or text.csv, ...) from this folder")
    parser.add_argument("--hf-file", type=Path, help="read Hugging Face answers from this JSON file instead of asking the Hub")
    parser.add_argument("--as-of", type=date.fromisoformat, help="measure the gap as of this day (default: today, UTC)")
    parser.add_argument("--check", action="store_true", help="compute and print, write nothing")
    parser.add_argument("--no-log", action="store_true", help="do not append to docs/data/log.csv")
    args = parser.parse_args(argv)

    cfg = load_config(ROOT / "config.toml")
    as_of = args.as_of or datetime.now(timezone.utc).date()
    log_path = ROOT / "docs" / "data" / "log.csv"
    try:
        inputs = load_inputs(cfg, args.from_dir, args.arena_dir)
        check_models(inputs.models)
        offline = args.from_dir is not None and args.hf_file is None
        extras = {
            "scales": extra_scales(inputs, cfg, as_of),
            "unscored": unscored_releases(inputs, cfg, as_of, None if offline else hub_fetcher(args.hf_file)),
            "evidence": read_evidence(ROOT / "data" / "evidence.json"),
            "log_rows": read_log(log_path),
            "notes": inputs.notes,
        }
        data = compute(inputs.models, inputs.unsized, cfg, as_of, extras)
    except epoch.DataError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"As of {fmt_date(as_of)} (newest model in the data: {data['data_through']})")
    print(f"Closed frontier: {data['frontier']['name']} ({data['frontier']['score']})")
    for tier in data["tiers"]:
        now = tier["now"]
        if now is None:
            print(f"  {tier['label']:>9}: no scored model fits")
            continue
        matched = now["matched"]["name"] if now["matched"] else "nobody yet"
        spread = tier["range"]
        across = f"  [{spread['min']['lag_months']:.1f} to {spread['max']['lag_months']:.1f} on {spread['count']} scales]" if spread else ""
        print(
            f"  {tier['label']:>9}: {now['lag_months']:5.1f} months ({now['lag_days']} days)  "
            f"{now['model']['name']} [{fmt_params(now['model'].get('params_b'))}] vs {matched}{across}"
        )
    for note in data["notes"]:
        print(f"note: {note}")
    if data["unsized"]:
        names = ", ".join(u["model"] for u in data["unsized"][:8])
        print(f"Open-weight models with no known size ({len(data['unsized'])}), left out of sized classes: {names}")
        print("  Add them to data/params_overrides.csv to include them.")

    if args.check:
        return 0
    write_json(data, ROOT / "docs" / "data" / "gap.json")
    if not args.no_log:
        write_log(data, log_path)
        write_scale_log(data, ROOT / "docs" / "data" / "scales.csv")
    template_path = ROOT / "site" / "index.template.html"
    if template_path.exists():
        page = render_page(data, cfg, template_path.read_text(encoding="utf-8"))
        (ROOT / "docs" / "index.html").write_text(page, encoding="utf-8")
    from .reports import render
    render(ROOT / "docs", cfg["site"]["site_url"])
    write_discovery(ROOT / "docs", cfg["site"]["site_url"], data["as_of"])
    update_readme(data, ROOT / "README.md")
    written = ["docs/data/gap.json", "docs/index.html", "the README table"]
    if not args.no_log:
        written[1:1] = ["docs/data/log.csv", "docs/data/scales.csv"]
    print("Wrote " + ", ".join(written) + ".")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
