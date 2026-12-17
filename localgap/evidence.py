"""Hands-on tests of the tracked models, collected with Firecrawl.

    FIRECRAWL_API_KEY=... python -m localgap.evidence

Benchmarks say how capable a model is. They do not say what it is like to run
one at home: which machine, which quantization, how many tokens a second. This
module searches the web for people who tried, and keeps a short, linked record
of each test in ``data/evidence.json``.

It reads ``docs/data/gap.json`` to learn which models to look for: the leader of
every sized hardware class, then releases still waiting for a score. A model is
searched again only when it has no tests on file or the newest one is more than
a week old, so most days this costs nothing.

The key is read from the ``FIRECRAWL_API_KEY`` environment variable and sent
only to api.firecrawl.dev. It is never written to a file or printed. Without
the key the module does nothing and exits cleanly, so the daily build does not
depend on it.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from . import epoch

ROOT = Path(__file__).resolve().parent.parent
ENDPOINT = "https://api.firecrawl.dev/v2/search"
KEY_VAR = "FIRECRAWL_API_KEY"
BLOCKED = ("reddit.com", "redd.it")  # never collected, never linked
KEEP_PER_MODEL = 8

PROMPT = (
    "This page may describe someone running an open-weight AI model on their own hardware. "
    "Report only what the page itself states. "
    "is_hands_on_test: true only if the author ran the model themselves and reports what happened. "
    "model: the model that was run, as the page names it. "
    "hardware: the machine or GPU and its memory, for example 'Mac Studio M5 Max, 128 GB'. "
    "quantization: the quantization or file format used, for example 'Q4_K_M GGUF' or 'NVFP4'. "
    "speed: the generation speed the author measured, with its unit, for example '38 tokens/s'. "
    "takeaway: one neutral sentence of at most 25 words, in your own words, saying what the author found. "
    "published_date: the page's publication date as YYYY-MM-DD. "
    "Use null for anything the page does not state."
)
SCHEMA = {
    "type": "object",
    "properties": {
        "is_hands_on_test": {"type": "boolean"},
        "model": {"type": ["string", "null"]},
        "hardware": {"type": ["string", "null"]},
        "quantization": {"type": ["string", "null"]},
        "speed": {"type": ["string", "null"]},
        "takeaway": {"type": ["string", "null"]},
        "published_date": {"type": ["string", "null"]},
    },
    "required": ["is_hands_on_test"],
}


class SearchError(RuntimeError):
    pass


def clean(value, limit: int) -> str:
    """Plain one-line text from an untrusted field."""
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return ""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value))
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def site_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def allowed(url: str) -> bool:
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        return False
    host = site_of(url)
    return bool(host) and not any(host == bad or host.endswith("." + bad) for bad in BLOCKED)


def same_model(wanted: str, seen: str) -> bool:
    """Does the page's model name refer to the model we searched for?"""
    want = {epoch._norm(v) for v in epoch.name_variants(wanted)}
    have = epoch._norm(seen)
    return bool(have) and any(key and (key in have or have in key) for key in want)


def parse_results(payload: object, model: str, today: date) -> list[dict]:
    """Turn a Firecrawl search response into evidence items, dropping anything doubtful."""
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    rows = data.get("web") if isinstance(data, dict) else None
    items = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        url = row.get("url")
        found = row.get("json")
        if not allowed(url) or not isinstance(found, dict):
            continue
        if found.get("is_hands_on_test") is not True:
            continue
        if not same_model(model, clean(found.get("model"), 120)):
            continue
        hardware, speed = clean(found.get("hardware"), 80), clean(found.get("speed"), 60)
        takeaway = clean(found.get("takeaway"), 220)
        if not takeaway or not (hardware or speed):
            continue  # a test without a machine or a number is an opinion
        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        published = epoch._parse_date(clean(found.get("published_date"), 20)) or epoch._parse_date(
            clean(meta.get("publishedTime") or meta.get("article:published_time") or "", 40)
        )
        if published is not None and published > today:
            published = None
        items.append(
            {
                "url": url,
                "title": clean(row.get("title") or meta.get("title"), 140) or site_of(url),
                "site": site_of(url),
                "published": None if published is None else published.isoformat(),
                "hardware": hardware,
                "quant": clean(found.get("quantization"), 40),
                "speed": speed,
                "summary": takeaway,
                "collected": today.isoformat(),
                "by": "firecrawl",
            }
        )
    return items


def search(model: str, key: str, limit: int) -> dict:
    """One Firecrawl search with structured extraction on every result."""
    body = {
        "query": f'"{model}" local test tokens per second -site:reddit.com',
        "sources": [{"type": "web"}],
        "limit": limit,
        "tbs": "qdr:m",
        "ignoreInvalidURLs": True,
        "scrapeOptions": {
            "formats": [{"type": "json", "prompt": PROMPT, "schema": SCHEMA}],
            "onlyMainContent": True,
        },
    }
    request = urllib.request.Request(
        ENDPOINT,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": epoch.USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # The body can echo the request; report the status only.
        raise SearchError(f"Firecrawl answered HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise SearchError(f"Firecrawl could not be reached ({type(exc).__name__})") from None


def wanted_models(gap: dict, max_models: int) -> list[str]:
    """Class leaders first, then unscored releases that fit a sized class."""
    names: list[str] = []
    for tier in gap.get("tiers", []):
        if tier.get("memory_gb") is None or not tier.get("now"):
            continue
        names.append(tier["now"]["model"]["name"])
    sized = {tier["id"] for tier in gap.get("tiers", []) if tier.get("memory_gb") is not None}
    for item in gap.get("unscored", []):
        if item.get("fits") in sized:
            names.append(item["model"])
    unique: list[str] = []
    for name in names:
        if all(epoch._norm(name) != epoch._norm(other) for other in unique):
            unique.append(name)
    return unique[:max_models]


def stored_key(store: dict, model: str) -> str:
    """The name a model is already filed under, or the name itself."""
    want = {epoch._norm(v) for v in epoch.name_variants(model)}
    for name in store:
        if epoch._norm(name) in want:
            return name
    return model


def last_search(store: dict, name: str) -> Optional[date]:
    """The last day a model was searched, or had a test added by hand."""
    searched = store.get("searched") if isinstance(store.get("searched"), dict) else {}
    days = [epoch._parse_date(str(searched.get(name) or ""))]
    days += [epoch._parse_date(str(i.get("collected") or "")) for i in store.get("models", {}).get(name, []) if isinstance(i, dict)]
    days = [d for d in days if d is not None]
    return max(days) if days else None


def needs_refresh(last: Optional[date], today: date, refresh_days: int) -> bool:
    return last is None or last < today - timedelta(days=refresh_days)


def merge(old: list[dict], new: list[dict]) -> list[dict]:
    """Add new tests, keep one per page, newest first."""
    by_url = {item["url"]: item for item in old if isinstance(item, dict) and item.get("url")}
    for item in new:
        by_url.setdefault(item["url"], item)
    ranked = sorted(by_url.values(), key=lambda i: (i.get("published") or i.get("collected") or "", i["url"]), reverse=True)
    return ranked[:KEEP_PER_MODEL]


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Collect hands-on tests of the tracked models with Firecrawl.")
    parser.add_argument("--max-models", type=int, default=4, help="most models to search in one run")
    parser.add_argument("--limit", type=int, default=6, help="search results to read per model")
    parser.add_argument("--refresh-days", type=int, default=7, help="search a model again after this many days")
    parser.add_argument("--force", action="store_true", help="search every tracked model now")
    args = parser.parse_args(argv)

    key = os.environ.get(KEY_VAR, "").strip()
    if not key:
        print(f"{KEY_VAR} is not set: no tests collected. The page keeps the tests already on file.")
        return 0
    gap_path = ROOT / "docs" / "data" / "gap.json"
    if not gap_path.exists():
        print("docs/data/gap.json does not exist yet: run the build first.")
        return 0
    gap = json.loads(gap_path.read_text(encoding="utf-8"))
    path = ROOT / "data" / "evidence.json"
    store = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    models = store.setdefault("models", {})
    today = datetime.now(timezone.utc).date()

    credits = 0
    changed = False
    for model in wanted_models(gap, args.max_models):
        name = stored_key(models, model)
        have = models.get(name, [])
        if not args.force and not needs_refresh(last_search(store, name), today, args.refresh_days):
            print(f"{model}: searched within the last {args.refresh_days} days, skipped")
            continue
        try:
            payload = search(model, key, args.limit)
        except SearchError as exc:
            print(f"{model}: {exc}", file=sys.stderr)
            continue
        credits += int(payload.get("creditsUsed") or 0) if isinstance(payload, dict) else 0
        found = parse_results(payload, model, today)
        merged = merge(have, found)
        print(f"{model}: {len(found)} tests found, {len(merged)} on file")
        if merged:
            models[name] = merged
        # Remember the search even when it found nothing, so the model rests for a week.
        store.setdefault("searched", {})[name] = today.isoformat()
        changed = True
    if changed:
        store["updated"] = today.isoformat()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(store, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Firecrawl credits used: {credits}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
