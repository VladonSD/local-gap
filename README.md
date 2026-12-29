# Local Gap

**How far behind is the AI you can run at home?**

The best open-weight models are a few months behind the best closed ones. But the best open-weight models now have hundreds of billions or trillions of parameters. They run in datacenters, not on a desk.

This project measures the gap for models that fit in the memory people own. It measures it on a composite index, on human votes and task by task, and rebuilds every number once a day.

Live page: https://localaigap.com/

## Latest numbers

<!-- gap:start -->
| Hardware class | Strongest open-weight model that fits | Behind the closed frontier | Closed models were there | Across all scales |
|---|---|---|---|---|
| **32 GB** (one consumer GPU or a laptop) | Muse Glimmer 1.5 (30B) | **12.6 months** (383 days) | 11 Dec 2025 (GPT-5.2 Pro) | 6.7 to 28.7 months |
| **128 GB** (DGX Spark, Mac Studio M5 Max, Ryzen AI Max) | Mistral 5 Nano Preview (95B) | **12.6 months** (383 days) | 11 Dec 2025 (GPT-5.2 Pro) | 5.2 to 28.7 months |
| **512 GB** (Mac Studio M5 Ultra) | Mistral 5 Flash Preview (422B) | **9.8 months** (299 days) | 5 Mar 2026 (GPT-5.4 Pro) | 3.9 to 20.4 months |
| **Any size** (datacenter hardware) | Kimi K3.1 Pro (2.8T) | **8.2 months** (250 days) | 23 Apr 2026 (GPT-5.5 Pro) | 3.9 to 13.3 months |

As of 29 Dec 2026. Closed frontier: Claude Opus 5.6 (Anthropic). The headline column uses the [Epoch Capabilities Index](https://epoch.ai/eci); the last column spans every scale tracked, including [LMArena](https://lmarena.ai) votes and single benchmarks.
<!-- gap:end -->

A scheduled GitHub Action rewrites this table every day.

## What is measured

For each hardware class (32 GB, 128 GB, 512 GB, and any size):

1. Take every open-weight model that has a score.
2. Keep the models whose weights fit in that much memory at a 4-bit-class quantization.
3. Pick the highest-scoring one.
4. Count the days since a closed-weight model first scored at least as high.

That count is the gap. "12 months behind" means: on this scale, the strongest model you can run on this machine today is as capable as the best closed model was 12 months ago.

The headline uses the [Epoch Capabilities Index](https://epoch.ai/eci). The same four steps are then repeated on every other scale, because the answer depends a lot on what you ask the model to do:

| Scale | What it is | Source |
|---|---|---|
| Composite index | One score per model, built from dozens of benchmarks | [Epoch AI](https://epoch.ai/benchmarks) |
| Human votes, chat and web apps | Ratings from blind votes between two anonymous answers | [LMArena leaderboard dataset](https://huggingface.co/datasets/lmarena-ai/leaderboard-dataset) |
| Single benchmarks | Coding, agents doing real work, math, reasoning, knowledge. Many are run by outside teams such as METR, ARC Prize, Cognition and Vals AI | Epoch AI's benchmarking hub |

Next to the numbers the page keeps three more things:

- **What moved the gap.** Every new local model, every new closed record and every score revision, with the gap before and after.
- **Releases waiting for a score.** New open-weight models from the [Hugging Face Hub](https://huggingface.co) that nobody has scored yet.
- **Hands-on tests.** Independent write-ups and videos of people running these models on real machines: which hardware, which quantization, how many tokens a second.

The choices behind each step, and what the numbers leave out, are in [METHODOLOGY.md](METHODOLOGY.md).

## Why track this

If you run models yourself for privacy, cost or independence, the useful question is what your own machine can do. The usual headline, "open models are N months behind", answers a different question, because it follows the largest open model of the day.

Several people have measured the open-versus-closed gap. This repo adds the split by memory size, several independent scales side by side, and numbers that stay current.

- Epoch AI, [Open models lag state-of-the-art closed models by 4 months](https://epoch.ai/data-insights/open-closed-eci-gap) (May 2026): the best open model of any size, with a softer matching rule than the one used here.
- Epoch AI, [consumer GPU model gap](https://epoch.ai/data-insights/consumer-gpu-model-gap) (Aug 2025): models that fit one consumer GPU, measured once.
- Sebastian Raschka, [How far behind are open-weight models?](https://sebastianraschka.com/blog/2026/how-far-behind-are-open-weight-models.html) (Dec 2026): flagship open releases on the Artificial Analysis Progress Index.
- Peter Pang, [A year behind the frontier](https://doi.org/10.5281/zenodo.24972537) (preprint, Dec 2026): models up to 40B parameters, 2023 to 2026.
- [benchlag](https://github.com/vuillaut/benchlag): a calculator for the lag between any two model lines on Epoch data.
- [Local or cloud?](https://github.com/dryguz/llm-local-vs-frontier): whether a model fits your machine, how fast it runs and what it costs.

## Run it yourself

Python 3.11 or newer. PyArrow reads LMArena files. Beautiful Soup parses public provider tables for the optional speed refresh.

```bash
pip install -r requirements.txt  # optional
python -m unittest discover -s tests -t .   # tests, no network needed
python -m localgap.build                    # download today's data, rebuild docs/
python -m http.server --directory docs 8000 # open http://localhost:8000
```

Other ways to run the build:

```bash
python -m localgap.build --check              # print the numbers, write nothing
python -m localgap.build --as-of 2026-06-01   # measure the gap as of another day
python -m localgap.build --from-dir ./epoch   # use Epoch files you already downloaded
python -m localgap.build --arena-dir ./arena  # use LMArena files you already downloaded
```

## Hands-on tests need a Firecrawl key (optional)

Everything above works with no API key. One step is optional: `python -m localgap.evidence` searches the web for hands-on tests of the tracked models through [Firecrawl](https://firecrawl.dev). It looks at a model at most once a week, so it uses a handful of searches a week and prints the credits it spent.

To switch it on in your copy, add the key as a repository secret named `FIRECRAWL_API_KEY` (Settings, Secrets and variables, Actions). The daily workflow passes it to that one step.

How the key is handled:

- It is read from the environment only. It is never written to a file, a log line or the page.
- It is sent to `api.firecrawl.dev` and nowhere else.
- `.env` files are ignored by git. Do not commit a key; if one is ever committed, revoke it.
- Pull requests from forks do not receive repository secrets, and the workflow that uses the key does not run on pull requests.

Without the key the step does nothing and the page keeps the tests already in [`data/evidence.json`](data/evidence.json).

## Change the assumptions

Everything adjustable is in [`config.toml`](config.toml):

- the hardware classes and their memory,
- the bits per weight assumed for quantization (4.8 by default),
- the share of memory kept free for context and the runtime (15% by default),
- which single benchmarks are shown and how they are grouped,
- which labs are watched for new releases,
- the first date on the history charts and the site labels.

The build prints every open-weight model it could not size. Add its parameter count to [`data/params_overrides.csv`](data/params_overrides.csv) to include it.

## Publish your own copy

1. Fork the repository.
2. In **Settings, Pages**, select **GitHub Actions** as the source. The update workflow publishes `docs/` after checking freshness, hardware tiers and embedded data.
3. In **Actions**, enable workflows. `Update the numbers` runs daily and can be started by hand.
4. Set `repo_url`, `site_url` and `author` in `config.toml`.

## What is in the repository

| Path | What it is |
|---|---|
| `localgap/core.py` | The gap logic, with no I/O |
| `localgap/epoch.py` | Reads Epoch AI's files; matches model names, sizes and release dates |
| `localgap/benchmarks.py` | The gap on single benchmarks |
| `localgap/arena.py` | The gap on LMArena ratings |
| `localgap/events.py` | What moved the gap: releases, records, revisions |
| `localgap/releases.py` | New open-weight releases that have no score yet |
| `localgap/evidence.py` | Collects hands-on tests with Firecrawl (optional) |
| `localgap/build.py` | Writes the JSON, the daily logs, the page and the README table |
| `site/index.template.html` | The page before the numbers are filled in |
| `data/` | Size overrides and the hands-on tests on file |
| `docs/` | The published site |
| `tests/` | Unit tests on synthetic data |

Three data files are published with the page:

| File | What it holds |
|---|---|
| `docs/data/gap.json` | Everything on the page, for anyone who wants the numbers |
| `docs/data/log.csv` | The headline gap as published each day |
| `docs/data/scales.csv` | The gap on every scale as published each day |

## What can local AI do at work?

- [Office tasks](https://localaigap.com/office/) · [Outcomes CSV](docs/data/office.csv) · [Setup JSON](docs/data/office.json). Join CSV setup to JSON setups[].id. One Mac Studio M5 Ultra with 512 GB ran 80 distinct cases on 22 setups. Document answers passed 431/440 times and constrained writing passed 284/440. The repeated cases are correlated. They do not measure cloud parity or production accuracy.
- [Generation speed](https://localaigap.com/speed/) · [Timestamped readings](docs/data/speed.csv) · [Hosted history](docs/data/cloud.json). Join video to the index by ID. Each second is a starting offset on YouTube. A daily OpenRouter sample uses the first provider table and exact named public route, keeping the last dated reading on failure. Output length divided by rate excludes prompt processing, reasoning and tool latency.
- [YouTube index](https://localaigap.com/videos/) · [Metadata and topic matches](docs/data/videos.json) · [Search queries](tools/video_queries.txt). The initial search returned 420 results from 30 Firecrawl queries. After deduplication and seeds, 371 candidates yielded 319 indexed videos with usable metadata and at least 500 caption characters. Topic values are first matching caption-line seconds or null when timing is unavailable. The initial batch combines timed YouTube captions and Firecrawl transcript text. We do not redistribute transcripts. Mentions are discovery hints, never automatic benchmark results.

Run **python tools/import_office.py** to reconstruct the office dataset from the pinned release. It selects fields, normalizes categories and checks all group totals. Seconds come from workflow_API_seconds. The site computes medians including misses. Data and adapted charts credit [l8w8, Episode 001](https://github.com/l8w8/videos/tree/55adb3c23b743ca41e997b5b36f110fc3ee36a2a/2026/001-m5-ultra-22-setup-comparison) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

Run **python -m localgap.cloud** to refresh hosted rates. **python -m localgap.videos --live --query 0** uses paid Firecrawl credits via FIRECRAWL_API_KEY. The daily schedule rotates one query (0–29), requesting up to 14 results and scraping only unseen IDs. New measurements require manual review against the original source. The build reads the checked-in snapshots.

## Data and licenses

- Code: [MIT](LICENSE).
- Scores, single-benchmark results and parameter counts: Epoch AI, [Capabilities and benchmarking](https://epoch.ai/benchmarks) and [Data on AI models](https://epoch.ai/data/ai-models), used under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- Human-vote ratings: the [LMArena leaderboard dataset](https://huggingface.co/datasets/lmarena-ai/leaderboard-dataset), used under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- The headline gap and scale histories are derived from those two sources. If you reuse them, credit Epoch AI and LMArena as well.
- Office results and setup speeds are adapted from [l8w8](https://github.com/l8w8/videos/tree/55adb3c23b743ca41e997b5b36f110fc3ee36a2a/2026/001-m5-ultra-22-setup-comparison) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Hosted measurements link to their OpenRouter model pages. Video metadata and reported speeds link to their respective creators through the index.
- Hands-on tests: each entry links to its source. The one-line summaries are this project's own wording, not quotations.
- Typeface: Archivo, SIL Open Font License ([`docs/assets/fonts/OFL.txt`](docs/assets/fonts/OFL.txt)).

## Roadmap

- Uncertainty ranges from the bootstrap draws Epoch publishes with the index.
- A history chart for every scale, once `scales.csv` has collected enough days.
- Track matched hardware comparisons across runtime versions and context lengths.
- A share image with the current number.

Made by [Vlad Makarov](https://traictory.com).
