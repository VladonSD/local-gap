"""Rebuild the l8w8 derivative from the pinned public source."""
import csv
import json
from io import StringIO
from pathlib import Path
from urllib.request import urlopen

SOURCE = "l8w8/videos/55adb3c23b743ca41e997b5b36f110fc3ee36a2a/2026/001-m5-ultra-22-setup-comparison"
OUT = Path(__file__).resolve().parents[1] / "docs/data"


def read(name):
    with urlopen(f"https://raw.githubusercontent.com/{SOURCE}/{name}", timeout=30) as response:
        return response.read().decode()


def convert(facts, rows):
    configs = [{key: x[key] for key in ("id", "family", "engine", "quant", "effort", "categories", "docs_speed")}
               for x in facts["setups"]]
    tests = []
    for row in rows:
        key = row["case"].split("/")[0].split("-")[0]
        tests.append(dict(setup=row["display_id"], task="documents" if key == "docs" else key,
                          case=row["case"], outcome=row["outcome"], seconds=row["workflow_API_seconds"]))
    if len(tests) != 1760 or len(set(x["id"] for x in configs)) != 22:
        raise ValueError("Unexpected campaign")
    for x in configs:
        for group, counts in x["categories"].items():
            subset = [t for t in tests if t["task"] == group and t["setup"] == x["id"]]
            if len(subset) != 20 or sum(t["outcome"] == "pass" for t in subset) != counts["pass"]:
                raise ValueError((x["id"], group))
    meta = dict(author="l8w8", source="https://github.com/" + SOURCE.replace("videos/", "videos/tree/"),
                license="https://creativecommons.org/licenses/by/4.0/", video="https://youtu.be/vF-LUF6kPsE?t=217",
                changes="Selected setup fields and regrouped cases. Seconds are workflow_API_seconds.",
                hardware=facts["hardware"], window="2026-11-16 to 2026-11-19", setups=configs)
    (OUT / "office.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
    with (OUT / "office.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=[*tests[0], "source", "license"], lineterminator="\n")
        writer.writeheader()
        for t in tests:
            writer.writerow(dict(t, source=meta["source"], license=meta["license"]))


if __name__ == "__main__":
    convert(json.loads(read("facts.json")), csv.DictReader(StringIO(read("evidence/per-task.csv"))))
