"""Daily snapshots of named public OpenRouter routes. Keep the last dated value on failure."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

ROUTES = [
    ("openai/gpt-6.3-astra", "GPT-6.3 Astra", "OpenAI"),
    ("anthropic/claude-fable-5.2", "Claude Fable 5.2", "Anthropic"),
    ("deepseek/deepseek-v4.1-flash", "DeepSeek V4.1 Flash", "CoreWeave"),
]


def extract(html, provider):
    from bs4 import BeautifulSoup
    table = BeautifulSoup(html, "html.parser").find("table")
    if table:
        cols = [c.get_text(strip=True) for c in table.find("tr").select("th")]
        for tr in table.select("tr"):
            cells = [c.get_text(" ", strip=True) for c in tr.select("th,td")]
            if cells and len(cells) == len(cols) and cells[cols.index("Provider")] == provider:
                rate = re.fullmatch(r"(\d+(?:\.\d+)?) tok/s", cells[cols.index("Throughput")])
                if rate and float(rate[1]) > 0:
                    return float(rate[1])
    raise ValueError("No exact public route")


def refresh(path):
    history = json.loads(path.read_text()) if path.exists() else []
    for slug, model, provider in ROUTES:
        url = "https://openrouter.ai/" + slug
        try:
            req = Request(url, headers={"User-Agent": "LocalAIGap/1.0 (+https://localaigap.com/)"})
            with urlopen(req, timeout=20) as response:
                rate = extract(response.read(), provider)
        except Exception as exc:
            print("Skipping", slug, type(exc).__name__)
            continue
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        history = [r for r in history if (r["model"], r["utc"][:10]) != (model, now[:10])]
        history.append(dict(model=model, provider=provider, utc=now, tokens_per_second=rate, url=url))
    if history:
        path.write_text(json.dumps(history, indent=2) + "\n")


if __name__ == "__main__":
    refresh(Path("docs/data/cloud.json"))
