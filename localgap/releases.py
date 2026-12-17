"""Open-weight releases too new to have a score.

Epoch scores a model days or weeks after it comes out. Until then the model is
missing from every number on the page. This module lists such releases from the
Hugging Face Hub, so the page can say what is waiting.

Nothing here can fail the build: when the Hub cannot be reached the list is
empty and a note says why.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from typing import Callable, Iterable, Optional, Sequence
from urllib.parse import quote

from . import epoch

API = "https://huggingface.co/api/models"
TASKS = {"text-generation", "image-text-to-text", "any-to-any"}
# Repositories that repackage a model rather than release one.
_DERIVED_NAME = re.compile(
    r"(?i)[-_.](gguf|awq|gptq|mlx|onnx|fp8|fp4|nvfp4|mxfp4|int4|int8|bnb|qat|base|pretrain|pt|\d+bit)$"
)
_BASE_TAG = re.compile(r"^base_model:(quantized|finetune|adapter|merge):(.+)$")

FetchJson = Callable[[str], object]


def fetch_json(url: str) -> object:
    return json.loads(epoch.fetch(url, timeout=45, retries=2).decode("utf-8"))


def list_url(author: str, limit: int = 100) -> str:
    return f"{API}?author={quote(author)}&sort=createdAt&direction=-1&limit={limit}"


def model_url(repo_id: str) -> str:
    return f"{API}/{quote(repo_id, safe='/')}"


def is_original(row: dict) -> bool:
    """True for a lab's own release, false for a quantized copy or someone's fine-tune."""
    repo_id = str(row.get("id") or row.get("modelId") or "")
    if "/" not in repo_id:
        return False
    author, name = repo_id.split("/", 1)
    if _DERIVED_NAME.search(name):
        return False
    for tag in row.get("tags") or []:
        match = _BASE_TAG.match(str(tag))
        if not match:
            continue
        kind, base = match.groups()
        # A lab's chat model is often tagged as a fine-tune of its own base model.
        if kind == "quantized" or base.split("/", 1)[0].lower() != author.lower():
            return False
    return True


def created(row: dict) -> Optional[date]:
    return epoch._parse_date(str(row.get("createdAt") or row.get("created_at") or ""))


def total_params_b(detail: object) -> Optional[float]:
    """Total parameters, in billions, from a model's Hub record."""
    if not isinstance(detail, dict):
        return None
    info = detail.get("safetensors")
    total = info.get("total") if isinstance(info, dict) else None
    if isinstance(total, (int, float)) and total > 0:
        return total / 1e9
    return None


def scored_keys(names: Iterable[str]) -> set[str]:
    """Every spelling under which an already scored model could appear."""
    keys: set[str] = set()
    for name in names:
        keys.update(epoch._norm(v) for v in epoch.name_variants(name))
    return keys


def collect(
    cfg: dict,
    as_of: date,
    scored: Iterable[str],
    resolver: epoch.ParamResolver,
    limits: Sequence[tuple[str, Optional[float]]],
    fetch: FetchJson = fetch_json,
) -> tuple[list[dict], list[str]]:
    """Return ``(releases, notes)``: recent originals from the configured labs that have no score."""
    authors = cfg.get("authors", [])
    window = int(cfg.get("window_days", 45))
    min_downloads = int(cfg.get("min_downloads", 10000))
    min_params_b = float(cfg.get("min_params_b", 8))
    keep = int(cfg.get("max_rows", 8))
    known = scored_keys(scored)
    since = as_of - timedelta(days=window)
    notes: list[str] = []
    found: dict[str, dict] = {}
    failed = 0
    for author in authors:
        try:
            rows = fetch(list_url(author))
        except (epoch.DataError, ValueError) as exc:
            failed += 1
            if failed == 1:
                notes.append(f"Hugging Face listing for {author} skipped: {exc}")
            continue
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict) or row.get("private") or not is_original(row):
                continue
            day = created(row)
            if day is None or not since <= day <= as_of:
                continue
            if row.get("pipeline_tag") not in TASKS:
                continue
            if int(row.get("downloads") or 0) < min_downloads:
                continue
            repo_id = str(row.get("id") or row.get("modelId"))
            name = repo_id.split("/", 1)[1]
            if any(epoch._norm(v) in known for v in epoch.name_variants(name)):
                continue
            found[repo_id] = {"model": name, "org": repo_id.split("/", 1)[0], "released": day, "repo": repo_id}
    if failed > 1:
        notes.append(f"Hugging Face listings skipped for {failed} of {len(authors)} labs")

    out = []
    for repo_id, item in sorted(found.items(), key=lambda kv: (kv[1]["released"], kv[0]), reverse=True):
        params_b, source = resolver.lookup(item["model"])
        if source != "override":
            # The Hub's own count beats a number read out of the name.
            try:
                counted = total_params_b(fetch(model_url(repo_id)))
            except (epoch.DataError, ValueError):
                counted = None
            if counted is not None:
                params_b = counted
        if params_b is not None and params_b < min_params_b:
            continue
        fits = None
        if params_b is not None:
            fits = next((tier_id for tier_id, limit in limits if limit is None or params_b <= limit), None)
        out.append(
            {
                "model": item["model"],
                "org": item["org"],
                "released": item["released"].isoformat(),
                "params_b": None if params_b is None else round(params_b, 2),
                "fits": fits,
                "url": f"https://huggingface.co/{repo_id}",
            }
        )
        if len(out) >= keep:
            break
    return out, notes
