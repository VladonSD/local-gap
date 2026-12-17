"""Index caption topics without publishing transcripts. Run with --live to spend Firecrawl credits."""
import argparse
import json
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/data/videos.json"
TOPICS = {
    "Speed": r"tokens? (?:per|a|every) second|tok/s|токен\w* в секунду|decode speed",
    "Documents": r"\bpdfs?\b|documents?|документ",
    "Invoices & OCR": r"\bocr\b|invoices?|receipts?|накладн|распознавани",
    "Spreadsheets": r"spreadsheets?|\bexcel\b|google sheets|таблиц",
    "Email": r"\be-?mails?\b|\binbox\b|почт",
    "Meetings": r"meetings?|\bwhisper\b|совещан",
    "Agents": r"\bagents?\b|tool call|function call|агент",
    "Mac Studio": r"mac studio|мак студи",
    "Mac mini": r"mac mini|мак мини",
    "RTX": r"\brtx\b|[345]0[679]0\b",
    "MLX": r"\b(?:o)?mlx\b",
    "Ollama": r"ollama",
}


def index(vid, meta, day, timed=None, scraped=None):
    if timed:
        lines = timed["lines"]
        body = " ".join(t for _, t in lines)
    else:
        body = scraped.get("markdown", "").partition("\n## Transcript\n")[2].strip()
        lines = []
    if len(body) < 500 or not meta.get("title") or not meta.get("author"):
        return None
    hits = {}
    for tag, pattern in TOPICS.items():
        if re.search(pattern, body, re.I):
            hits[tag] = next((int(s) for s, t in lines if re.search(pattern, t, re.I)), None)
    return dict(id=vid, title=meta["title"], channel=meta["author"], collected=day,
                url="https://www.youtube.com/watch?v=" + vid, characters=len(body),
                source="YouTube" if timed else "Firecrawl", language=timed.get("lang") if timed else None,
                auto=timed.get("auto") if timed else None, topics=hits)


def discover(query):
    def post(endpoint, params):
        req = Request("https://api.firecrawl.dev/v2/" + endpoint, json.dumps(params).encode(),
                      {"Authorization": "Bearer " + os.environ["FIRECRAWL_API_KEY"], "Content-Type": "application/json"})
        with urlopen(req, timeout=60) as resp:
            return json.load(resp)["data"]
    results = post("search", dict(query="site:youtube.com/watch " + query, sources=["web"], limit=14))
    seen = {r["id"] for r in json.loads(OUT.read_text())}
    for item in results["web"]:
        vid = parse_qs(urlsplit(item["url"]).query).get("v", [""])[0]
        if not re.fullmatch(r"[\w-]{11}", vid, re.ASCII) or vid in seen:
            continue
        seen.add(vid)
        url = "https://www.youtube.com/watch?v=" + vid
        raw = post("scrape", dict(url=url, formats=["markdown"], maxAge=604800000, timeout=40000))
        author = re.search(r"\*\*Uploaded by\*\*: \[([^\]]+)\]", raw.get("markdown", ""))
        if author:
            yield index(vid, dict(title=item["title"], author=author[1]), datetime.now(timezone.utc).date().isoformat(), scraped=raw)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--query", type=int, choices=range(30))
    args = parser.parse_args()
    day = datetime.now(timezone.utc).date()
    n = args.query if args.query is not None else day.toordinal() % 30
    query = (ROOT / "tools/video_queries.txt").read_text().splitlines()[n]
    rows = json.loads(OUT.read_text())
    for row in discover(query):
        if row and row["topics"]:
            rows.append(row)
    OUT.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n")
