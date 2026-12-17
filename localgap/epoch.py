"""Read Epoch AI's public data: capability scores and parameter counts.

Epoch AI publishes both files under CC BY 4.0:

* ``benchmark_data.zip`` holds ``epoch_capabilities_index/eci_scores.csv``,
  one row per model with its Epoch Capabilities Index (ECI) score, release
  date and whether its weights are open.
* ``all_ai_models.csv`` lists models with their parameter counts.

The two files name models slightly differently, so parameter counts are
matched by normalized name, then by a few safe simplifications of the name,
then by a size written in the name itself ("27B"). ``data/params_overrides.csv``
fills what is left.
"""

from __future__ import annotations

import csv
import io
import re
import time
import urllib.error
import urllib.request
import zipfile
from datetime import date
from pathlib import Path
from typing import Iterable, Iterator, Optional

from .core import Model

csv.field_size_limit(1 << 30)

USER_AGENT = "local-gap (+https://github.com/VladonSD/local-gap)"
ECI_MEMBER = "eci_scores.csv"

_OPEN = "open"
_CLOSED = "closed"


class DataError(RuntimeError):
    """The downloaded data does not look the way this project expects."""


# --------------------------------------------------------------------------- download


def fetch(url: str, timeout: float = 90, retries: int = 3) -> bytes:
    """Download a URL, retrying on transient failures."""
    last: Optional[Exception] = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last = exc
            if attempt + 1 < retries:
                time.sleep(5 * (attempt + 1))
    raise DataError(f"could not download {url}: {last}")


# --------------------------------------------------------------------------- helpers


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def _col(row: dict, *names: str) -> str:
    """Value of the first matching column, case-insensitively, or ''."""
    lowered = {k.strip().lower(): v for k, v in row.items() if k}
    for name in names:
        value = lowered.get(name.lower())
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _parse_date(text: str) -> Optional[date]:
    try:
        return date.fromisoformat(text.strip()[:10])
    except ValueError:
        return None


def _access(row: dict) -> Optional[str]:
    """'open', 'closed', or None when the model is not publicly usable."""
    group = _col(row, "Accessibility group").lower()
    if group.startswith("open"):
        return _OPEN
    if group.startswith("closed"):
        return _CLOSED
    detail = _col(row, "Model accessibility", "accessibility").lower()
    if detail.startswith("open weights"):
        return _OPEN
    if detail.startswith("api access") or detail.startswith("hosted access"):
        return _CLOSED
    return None  # unreleased or unknown


# --------------------------------------------------------------------------- parameters

_SUFFIX_WORDS = ("preview", "exp", "experimental", "thinking", "instruct", "reasoning", "it", "chat")
_SUFFIX_RE = re.compile(r"^(.*?)[\s\-_]+(?:%s)$" % "|".join(_SUFFIX_WORDS), re.IGNORECASE)
_SIZE_RE = re.compile(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s?(B|b|M|T)(?![A-Za-z0-9])")
_DATE_CODE_RE = re.compile(r"(?<!\d)(20\d{2})-?(\d{2})-?(\d{2})(?!\d)")


def name_variants(name: str) -> Iterator[str]:
    """The name, then simplifications that keep the same underlying weights."""
    seen = set()

    def emit(value: str) -> Iterator[str]:
        value = value.strip()
        if value and value not in seen:
            seen.add(value)
            yield value

    yield from emit(name)
    plain = re.sub(r"\s*\([^)]*\)", "", name).strip()  # "(Jul 2025)"
    # A dated re-release is written "X 1017", "X-20261017" or "X (High, 20261017)"
    # depending on the source; try the short form before dropping the date.
    code = _DATE_CODE_RE.search(name[len(plain):]) if name.startswith(plain) else None
    if code:
        yield from emit(f"{plain} {code.group(2)}{code.group(3)}")
    yield from emit(plain)
    yield from emit(re.sub(r"[\s\-_]20\d{2}(\d{4})$", r" \1", plain))
    undated = re.sub(r"[\s\-_](?:20\d{6}|\d{4})$", "", plain)  # trailing "1017", "-0731", "-20260910"
    yield from emit(undated)
    current = undated.strip()
    while True:
        match = _SUFFIX_RE.match(current)
        if not match:
            break
        current = match.group(1).strip()
        yield from emit(current)


def size_in_name(name: str) -> Optional[float]:
    """Parameter count written in a model name, in billions ('27B', '360M')."""
    match = _SIZE_RE.search(name)
    if not match:
        return None
    value, unit = float(match.group(1)), match.group(2)
    if unit == "M":
        return value / 1000
    if unit == "T":
        return value * 1000
    return value


class ParamResolver:
    """Finds a model's total parameter count, in billions."""

    def __init__(self, index: dict[str, float], overrides: Optional[dict[str, float]] = None):
        self.index = index
        self.overrides = overrides or {}

    def lookup(self, name: str) -> tuple[Optional[float], str]:
        """Return ``(params_b, source)``; source says where the number came from."""
        variants = [_norm(v) for v in name_variants(name)]
        for key in variants:
            if key in self.overrides:
                return self.overrides[key], "override"
        for key in variants:
            hit = self.index.get(key)
            if hit is not None:
                return hit, "epoch"
        size = size_in_name(name)
        if size is not None:
            return size, "name"
        return None, "unknown"


def read_params_index(text: str) -> dict[str, float]:
    """``all_ai_models.csv`` as {normalized model name: parameters in billions}."""
    index: dict[str, float] = {}
    for row in csv.DictReader(io.StringIO(text)):
        name, raw = _col(row, "Model", "System"), _col(row, "Parameters")
        if not name or not raw:
            continue
        try:
            value = float(raw.replace(",", ""))
        except ValueError:
            continue
        if value > 0:
            index.setdefault(_norm(name), value / 1e9)
    if not index:
        raise DataError("no parameter counts found in the AI models file")
    return index


def read_overrides(path: Path) -> dict[str, float]:
    """``data/params_overrides.csv`` as {normalized model name: billions}."""
    if not path.exists():
        return {}
    out: dict[str, float] = {}
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(line for line in fh if not line.lstrip().startswith("#")):
            name, raw = _col(row, "model"), _col(row, "params_b")
            if name and raw:
                out[_norm(name)] = float(raw)
    return out


# --------------------------------------------------------------------------- scores


def read_eci_rows(text: str) -> list[dict]:
    """Scored, dated, publicly usable models from ``eci_scores.csv``."""
    rows = []
    for row in csv.DictReader(io.StringIO(text)):
        name = _col(row, "Model", "Display name", "Model version")
        raw_score = _col(row, "eci", "ECI Score", "ECI")
        released = _parse_date(_col(row, "date", "Release date"))
        access = _access(row)
        if not name or not raw_score or released is None or access is None:
            continue
        try:
            score = float(raw_score)
        except ValueError:
            continue
        rows.append(
            {
                "name": name,
                "org": _col(row, "Organization"),
                "released": released,
                "score": score,
                "open": access == _OPEN,
            }
        )
    return rows


class Archive:
    """Epoch's ``benchmark_data.zip``: one CSV per benchmark plus metadata tables.

    Works on the downloaded bytes or on a local folder that holds either the
    zip or its extracted contents.
    """

    def __init__(self, zf: Optional[zipfile.ZipFile] = None, folder: Optional[Path] = None):
        self._zip = zf
        self._folder = folder

    @classmethod
    def from_bytes(cls, blob: bytes) -> "Archive":
        try:
            return cls(zf=zipfile.ZipFile(io.BytesIO(blob)))
        except zipfile.BadZipFile as exc:
            raise DataError(f"benchmark data is not a zip archive: {exc}") from exc

    @classmethod
    def from_dir(cls, folder: Path) -> "Archive":
        if any(folder.rglob(ECI_MEMBER)):
            return cls(folder=folder)
        for path in sorted(folder.rglob("*.zip")):
            try:
                archive = cls.from_bytes(path.read_bytes())
            except DataError:
                continue
            if archive.has(ECI_MEMBER):
                return archive
        raise DataError(f"no {ECI_MEMBER} (or zip containing it) under {folder}")

    def _zip_member(self, filename: str) -> Optional[str]:
        hits = [n for n in self._zip.namelist() if n.rsplit("/", 1)[-1] == filename]
        return sorted(hits, key=len)[0] if hits else None

    def has(self, filename: str) -> bool:
        if self._zip is not None:
            return self._zip_member(filename) is not None
        return any(self._folder.rglob(filename))

    def text(self, filename: str) -> str:
        """Contents of the member with this file name, wherever it sits in the tree."""
        if self._zip is not None:
            member = self._zip_member(filename)
            if member is None:
                raise DataError(f"{filename} not found in the benchmark archive")
            return self._zip.read(member).decode("utf-8-sig")
        hits = sorted(self._folder.rglob(filename), key=lambda p: len(p.parts))
        if not hits:
            raise DataError(f"{filename} not found under {self._folder}")
        return hits[0].read_text(encoding="utf-8-sig")


def eci_text_from_zip(blob: bytes) -> str:
    """Pull ``eci_scores.csv`` out of ``benchmark_data.zip``."""
    return Archive.from_bytes(blob).text(ECI_MEMBER)


def eci_text_from_dir(folder: Path) -> str:
    """Find the scores in a local folder: an extracted archive or the zip itself."""
    return Archive.from_dir(folder).text(ECI_MEMBER)


def read_model_metadata(text: str) -> dict[str, dict]:
    """``model_metadata.csv`` as {model version: name, release date, open or closed}.

    Benchmark tables identify a run by model version (``glm-5.2_max``); this
    table says which model that is and whether its weights are open.
    """
    out: dict[str, dict] = {}
    for row in csv.DictReader(io.StringIO(text)):
        version = _col(row, "model_version")
        if not version:
            continue
        access = _access(row)
        out[version] = {
            "name": _col(row, "model_group", "display_name") or version,
            "org": _col(row, "organization"),
            "released": _parse_date(_col(row, "date")),
            "open": None if access is None else access == _OPEN,
        }
    return out


def date_in_name(name: str) -> Optional[date]:
    """A full date written into a model name, as in ``o3 (2025-04-16)``."""
    match = _DATE_CODE_RE.search(name)
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


class DateIndex:
    """Release dates by model name, for sources that do not carry dates themselves.

    Dates come from two places of different quality. ``primary`` is Epoch's
    benchmarking hub, which records the day a model became usable. ``secondary``
    is Epoch's database of AI models, whose date is the first publication and can
    be an announcement that preceded the release. A lookup tries, in order:

    1. a primary name that matches exactly,
    2. primary names that differ only by a note in parentheses, such as
       ``Gemini 2.5 Pro (Jun 2025)``; the latest of them, because a leaderboard
       keeps the plain name for the final version,
    3. a full date written into the name itself,
    4. and 5. the same two steps in the secondary source.
    """

    def __init__(self) -> None:
        self._exact: list[dict[str, date]] = [{}, {}]
        self._loose: list[dict[str, date]] = [{}, {}]

    def add(self, name: str, released: Optional[date], primary: bool = True) -> None:
        if not name or released is None:
            return
        level = 0 if primary else 1
        key = _norm(name)
        if key and (key not in self._exact[level] or released < self._exact[level][key]):
            self._exact[level][key] = released
        plain = _norm(re.sub(r"\s*\([^)]*\)", "", name))
        if plain and plain != key and (plain not in self._loose[level] or released > self._loose[level][plain]):
            self._loose[level][plain] = released

    def lookup(self, name: str) -> Optional[date]:
        variants = [_norm(v) for v in name_variants(name)]
        for level in (0, 1):
            for table in (self._exact[level], self._loose[level]):
                for key in variants:
                    hit = table.get(key)
                    if hit is not None:
                        return hit
            if level == 0:
                written = date_in_name(name)
                if written is not None:
                    return written
        return None

    def __len__(self) -> int:
        return len(self._exact[0]) + len(self._exact[1])


def build_date_index(eci_rows: Iterable[dict], model_meta: dict[str, dict], models_csv_text: str) -> DateIndex:
    """Collect release dates from every Epoch table that has them."""
    index = DateIndex()
    for row in eci_rows:
        index.add(row["name"], row["released"])
    for meta in model_meta.values():
        index.add(meta["name"], meta["released"])
    for row in csv.DictReader(io.StringIO(models_csv_text)):
        index.add(_col(row, "Model", "System"), _parse_date(_col(row, "Publication date")), primary=False)
    return index


def params_text_from_dir(folder: Path) -> str:
    """Find the AI models CSV in a local folder."""
    for path in sorted(folder.rglob("*.csv")):
        if "all_ai_models" in path.name:
            return path.read_text(encoding="utf-8-sig")
    raise DataError(f"no *all_ai_models*.csv under {folder}")


def build_models(rows: Iterable[dict], resolver: ParamResolver) -> tuple[list[Model], list[dict]]:
    """Turn score rows into models; also report open models with no known size."""
    models: list[Model] = []
    unsized: list[dict] = []
    for row in rows:
        params_b = None
        if row["open"]:
            params_b, _source = resolver.lookup(row["name"])
            if params_b is None:
                unsized.append({"model": row["name"], "score": row["score"], "released": row["released"]})
        models.append(
            Model(
                name=row["name"],
                org=row["org"],
                released=row["released"],
                score=row["score"],
                open_weights=row["open"],
                params_b=params_b,
            )
        )
    return models, unsized
