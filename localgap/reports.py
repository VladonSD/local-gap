"""Static, linkable reports from public evidence tables."""
import csv
import json
from html import escape as e
from statistics import median

PAGES = {"office": "Office", "speed": "Speed", "videos": "Videos"}
TASKS = {"documents": "Document questions", "writing": "Constrained writing", "tools": "Tool use", "code": "Python"}


def watch(vid, second, label=""):
    time = f"{second // 60}:{second % 60:02d}"
    return f'<a href="https://www.youtube.com/watch?v={vid}&amp;t={second}s">{e(label)} {time}</a>'


def credit(d):
    return f'''<p class="note">Adapted from <a href="{d['source']}">l8w8’s 22-setup comparison</a>
    (<a href="{d['license']}">CC BY 4.0</a>). We selected fields, regrouped cases and calculated totals.
    <a href="../data/office.json">Setup JSON</a> · <a href="../data/office.csv">All 1,760 outcomes (CSV)</a></p>'''


def office(d, rows):
    bars = ""
    panels = ""
    for group, title in TASKS.items():
        tests = [r for r in rows if r["task"] == group]
        passed = sum(t["outcome"] == "pass" for t in tests)
        rate = passed / len(tests) * 100
        bars += f'''<a class="metric" href="#{group}"><span>{title}</span><strong>{rate:.1f}%</strong>
        <span class="rail"><i style="width:{rate}%"></i></span><small>{passed} / {len(tests)}</small></a>'''
        cases = list(dict.fromkeys(r["case"] for r in tests))
        cases.sort(key=lambda c: sum(t["outcome"] == "pass" for t in tests if t["case"] == c))
        details = ""
        for case in cases:
            subset = [r for r in tests if r["case"] == case]
            misses = [r["setup"] + " " + r["outcome"] for r in subset if r["outcome"] != "pass"]
            name = e(case.split("/")[-1].replace("-", " ").capitalize())
            details += f'<tr><th>{name}</th><td>{len(subset)-len(misses)}/22</td><td>{", ".join(misses) or "—"}</td></tr>'
        panels += f'''<details id="{group}"><summary>{title} · 20 cases</summary>
        <table><thead><tr><th>Case</th><th>Pass</th><th>Misses by setup</th></tr></thead><tbody>{details}</tbody></table></details>'''
    table = ""
    for x in sorted(d["setups"], key=lambda x: x["id"]):
        cells = ""
        for group in TASKS:
            n = x["categories"][group]["pass"]
            seconds = median(float(t["seconds"]) for t in rows if t["setup"] == x["id"] and t["task"] == group)
            cells += f'<td style="--fill:{5*n}%"><b>{n}</b><small>{seconds:.1f}s</small></td>'
        table += f'''<tr><th>{x["id"]} · {e(x["family"])}<small>{e(x["engine"])} · {e(x["quant"])} · {x["effort"]}</small></th>{cells}</tr>'''
    return f'''<section><p class="eyebrow">Mac Studio M5 Ultra · 512 GB · November 2026</p>
    <h1>Which office tasks can local AI handle?</h1>
    <p class="lede">One MiniMax setup answered all 20 document questions correctly. Give it 20 writing tasks with strict instructions and it passed just six. Here’s how the same 22 setups did across four kinds of work.</p>
    <div class="metrics">{bars}</div>
    <p class="note">Each bar counts 20 cases repeated on 22 configurations. These are 80 distinct tests on one high-memory Mac, with no cloud control. The percentages describe this test set. They cannot predict accuracy on your files. {watch("vF-LUF6kPsE",84,"Watch the method")} · {watch("vF-LUF6kPsE",217,"Results")}</p></section>
    <section><h2>Where document answers broke down</h2>
    <p>Every setup passed the missing-evidence, amended-rule and table-calculation cases. Seven of the nine misses came from a single task, choosing a plan supported by the documents. Ask for the source paragraph behind each recommendation and check the exceptions before acting.</p>
    <p class="note">Open a group to find failures. The setup IDs match the comparison below.</p>{panels}</section>
    <section><h2>What fits on a smaller machine?</h2>
    <p>These are individual YouTube demonstrations. They carry no weight in the percentages above.</p>
    <article><h3>Extract five records into JSON</h3><p>On a 64 GB M4 Pro Mac mini, the reviewer checked the names and numeric values returned by Qwen3.5 35B (8-bit MLX VLM) against the source. All five looked correct. For a batch, validate the record count and field types automatically. {watch("zCoBF1nwZSs",402,"Watch")}</p></article>
    <article><h3>Read receipts and tables</h3><p>GLM-OCR (0.9B) picked up contact details on a tilted receipt, but year headings went missing in a separate table. Require a column label for every value. {watch("0ztpKLdjE2A",455,"Receipt")} · {watch("0ztpKLdjE2A",401,"Table")}</p></article>
    <article><h3>Draft a post from a report</h3><p>Phi-4 14B running in Ollama turned a 6% rise in expenses into a 5% fall. Compare each number and its direction with the original before publishing. {watch("OcZSS37SUCE",656,"Watch")}</p></article></section>
    <section><h2>Same machine, different jobs</h2><p>Each cell shows passes out of 20 and median workflow API time per case, including misses. Compare R01 and R02 to see what changing reasoning effort buys you.</p>
    <div class="scroll" tabindex="0"><table class="matrix"><thead><tr><th>Setup · runtime · quant · effort</th><th>Docs</th><th>Writing</th><th>Tools</th><th>Code</th></tr></thead><tbody>{table}</tbody></table></div>
    {credit(d)}</section>'''


def speed(d, rows, videos, history):
    by_id = {v["id"]: v["channel"] for v in videos}
    local = ""
    cloud = ""
    table = ""
    routes = {x["model"]: x for x in history}
    for x in routes.values():
        label = x["model"] + " · " + x["provider"]
        rate = x["tokens_per_second"]
        cloud += f'<option value="{rate}">{label} · {rate:g} tok/s</option>'
        table += f'<tr><th><a href="{x["url"]}">{label}</a></th><td>{x["utc"][:16].replace("T"," ")} UTC</td><td>{rate:g}</td></tr>'
    readings = ""
    for r in rows:
        rate = r["tokens_per_second"]
        label = e(r["model"] + " · " + r["hardware"] + " · " + r["conditions"])
        local += f'<option value="{rate}">{label} · {rate} tok/s</option>'
        link = watch(r["video"], int(r["second"]), by_id[r["video"]])
        readings += f'''<tr><th>{e(r["hardware"])}<small>{e(r["model"])}</small></th>
        <td>{e(r["conditions"])}<small>{link}</small></td><td><b>{rate}</b></td></tr>'''
    extra = ""
    for x in sorted(d["setups"], key=lambda x: x["id"]):
        stats = x["docs_speed"]
        rate = stats["decode_tps"]
        name = f'{x["id"]} · {e(x["family"])} · {e(x["engine"])} · {x["effort"]}'
        if rate:
            local += f'<option value="{rate}">Mac Studio M5 Ultra · {name} · {rate} tok/s</option>'
        extra += f'<tr><th>{name}</th><td>{rate or "—"}</td><td>{stats["first_visible_s"]}s</td></tr>'
    return f'''<section><p class="eyebrow">Generation speed · local and hosted</p><h1>How long to write 500 tokens?</h1>
    <p class="lede">In one Qwen3.8 comparison, a Mac mini generated 41.6 tokens per second and a Mac Studio reached 152. The mini fit only 1,024 context tokens in this setup. {watch("8wTnhA2RwW8",98,"Memory limit")} · {watch("8wTnhA2RwW8",124,"Test method")}</p>
    <div class="calc"><label>Output length <output id="length">500 tokens</output><input type="range" min="50" max="4000" step="50" value="500"></label>
    <label>Local hardware<select id="local">{local}</select></label>
    <label>Hosted API<select id="cloud">{cloud}</select></label>
    <div id="times" aria-live="polite"></div></div>
    <p class="note">Estimate = output tokens ÷ reported tokens per second. This excludes queueing, prompt processing, extra reasoning and tools. Tokenizers, workloads and measurement methods differ. Only compare hardware directly within a matched test.</p></section>
    <section><h2>Hosted routes</h2><p>Throughput from the first provider table on each OpenRouter model page. Each row names one route. ChatGPT, Codex and Claude apps may behave differently.</p>
    <table><thead><tr><th>Model · route</th><th>Observed</th><th>tok/s</th></tr></thead><tbody>{table}</tbody></table>
    <p class="note"><a href="../data/cloud.json">Daily history (JSON)</a> · If a provider disappears, its last dated sample stays visible.</p></section>
    <section><h2>Local readings from YouTube</h2><p>On a 12 GB RTX 3060, the same Qwen4 file with a 32K prompt went from 37 to 115 tok/s when the reviewer changed the runtime. For long documents, also check how long the model spends reading before it replies.</p>
    <table><thead><tr><th>Hardware · model</th><th>Conditions · source</th><th>tok/s</th></tr></thead><tbody>{readings}</tbody></table>
    <p class="note"><a href="../data/speed.csv">Download readings (CSV)</a> · Figures transcribed from creator commentary, including cited results and live readings. Automatic captions can mishear names or numbers.</p></section>
    <section><h2>Time until you see a word</h2><p>In l8w8’s document tests, R02 decoded at 49.5 tok/s but the first visible output took 3.81 seconds. The calculator uses only the decode column. A dash means no separate decode measurement. {watch("vF-LUF6kPsE",276,"Speed")} · {watch("vF-LUF6kPsE",317,"First output")}</p>
    <details><summary>Mac Studio M5 Ultra · 512 GB · 22 setups</summary><table><thead><tr><th>Setup</th><th>tok/s</th><th>First visible</th></tr></thead><tbody>{extra}</tbody></table></details>{credit(d)}</section>'''


def videos(rows):
    timed = sum(v["source"] == "YouTube" for v in rows)
    channels = len({v["channel"] for v in rows})
    tags = sorted({k for r in rows for k in r["topics"]})
    options = "".join(f'<option>{e(k)}</option>' for k in tags)
    items = ""
    for v in sorted(rows, key=lambda r: (r["collected"], r["source"]), reverse=True):
        links = " · ".join(watch(v["id"], s, t) if s is not None else e(t) for t, s in v["topics"].items())
        items += f'''<li data-topics="{e('|'.join(v['topics']))}" data-source="{e(v['source'])}">
        <small>{e(v["channel"])} · {e(v["source"])} · {v["characters"]:,} characters</small>
        <a href="{e(v["url"])}">{e(v["title"])}</a><div>{links}</div></li>'''
    return f'''<section><p class="eyebrow">{channels} channel names · {timed} timed transcripts</p>
    <h1>{len(rows)} local AI videos indexed by topic</h1>
    <p class="lede">Find a demo by hardware, model or task. Linked times jump to the first caption line matching that topic. A mention alone tells you nothing about how well the model performed.</p>
    <p class="note">For results checked against the captions, see <a href="../speed/">speed readings</a> and <a href="../office/">office tasks</a>. Download the <a href="../data/videos.json">index (JSON)</a>.</p>
    <div class="filters"><label>Search videos<input type="search" placeholder="Try Qwen, Mac mini or OCR"></label>
    <label>Caption topic<select id="topic"><option value="">All topics</option>{options}</select></label>
    <label>Source<select id="source"><option value="">All transcripts</option><option value="YouTube">Timed captions</option><option value="Firecrawl">Firecrawl text</option></select></label></div>
    <p class="note" id="count" role="status">{len(rows)} videos</p>
    <details><summary>How the index works</summary><p>Firecrawl searches YouTube using 30 rotating queries plus a small seed list. We deduplicate by video ID and require at least 500 transcript characters. Topic rules scan only the caption body. Auto captions may contain errors. Firecrawl text has no timecodes. We publish metadata and matches only. This sample includes tutorials, reviews and potentially sponsored videos.</p></details>
    <ul class="library">{items}</ul></section>'''


def render(root, base):
    data = root / "data"

    def load(name):
        return json.loads((data / name).read_text())

    def read(name):
        with (data / name).open() as f:
            return list(csv.DictReader(f))

    d = load("office.json")
    index = load("videos.json")
    pages = {
        "office": ("Local AI for office work", "Explore where 22 local AI setups passed and failed document, writing, tool and coding tasks on a Mac Studio.", office(d, read("office.csv"))),
        "speed": ("Local vs cloud AI tokens per second", "Compare local LLM generation speed on Apple Silicon and RTX GPUs with hosted API routes. Estimate output time.", speed(d, read("speed.csv"), index, load("cloud.json"))),
        "videos": ("Local LLM YouTube review index", "Search YouTube tests of local AI by caption topic, hardware, task and channel, with links to the original videos.", videos(index)),
    }
    for page, (title, desc, html) in pages.items():
        path = root / page
        path.mkdir(exist_ok=True)
        url = base.rstrip("/") + "/" + page + "/"
        nav = ""
        for key, label in PAGES.items():
            current = ' aria-current="page"' if key == page else ""
            nav += f'<a href="../{key}/"{current}>{label}</a>'
        (path / "index.html").write_text(f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} | Local AI Gap</title><meta name="description" content="{desc}">
<link rel="canonical" href="{url}"><meta property="og:url" content="{url}">
<meta property="og:title" content="{title}"><meta property="og:description" content="{desc}">
<link rel="icon" href="../assets/favicon.svg"><link rel="stylesheet" href="../assets/style.css">
<link rel="stylesheet" href="../assets/reports.css"><script defer src="../assets/reports.js"></script></head>
<body class="report"><a class="skip" href="#main">Skip to content</a>
<header class="top"><a class="brand" href="../">Local AI Gap</a><nav aria-label="Site"><a href="../">Gap</a>{nav}<a href="https://github.com/VladonSD/local-gap">GitHub</a></nav></header>
<main id="main">{html}</main></body></html>
''')
