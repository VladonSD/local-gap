# Method

## The question

How long ago was the best closed model as capable as the strongest open-weight model that fits on a given machine?

The answer is a number of days. The page shows it in months (days divided by 30.4375).

"As capable" depends on the yardstick, so the question is asked on several of them. The headline uses one composite index. Every other scale is shown beside it, and the page states the range they span.

## Data

Everything is downloaded fresh on every run.

| Source | Used for | License |
|---|---|---|
| Epoch AI, `https://epoch.ai/data/benchmark_data.zip` | The composite index (`eci_scores.csv`), one table per single benchmark, and each model's release date and access type | CC BY 4.0 |
| Epoch AI, `https://epoch.ai/data/all_ai_models.csv` | Parameter counts | CC BY 4.0 |
| LMArena, the `lmarena-ai/leaderboard-dataset` dataset on Hugging Face | Ratings from human votes, for chat and for web apps | CC BY 4.0 |
| Hugging Face Hub API | New open-weight releases and their parameter counts | public metadata |
| Firecrawl search (optional, needs a key) | Hands-on tests of the tracked models | links and own-wording summaries only |

If a source other than Epoch's two files cannot be read, the build leaves that part out, writes a note into `gap.json`, and publishes the rest.

## Open and closed

The split follows Epoch's `Accessibility group` column.

- **Open weights** includes restricted-use and non-commercial licenses. The question here is what you can run at home, and a license restriction does not stop a model from running.
- **Closed weights** covers API access and hosted access.
- Unreleased models and models with unknown access are left out.

On LMArena a model counts as closed when its license is listed as `Proprietary` and as open when a named license is listed.

## What "fits" means

A model fits a machine when

```
parameters × bits_per_weight ÷ 8  ≤  memory × (1 − headroom)
```

With the defaults in `config.toml`:

- `bits_per_weight = 4.8`, about what the common 4-bit `Q4_K_M` GGUF quantization averages. One billion parameters then take 0.6 GB.
- `headroom = 0.15`, the share of memory kept for the context window, the runtime and the operating system.

| Class | Typical machine | Largest model that fits |
|---|---|---|
| 32 GB | One consumer GPU or a laptop | about 45B parameters |
| 128 GB | DGX Spark, Mac Studio M5 Max, Ryzen AI Max | about 181B parameters |
| 512 GB | Mac Studio M5 Ultra | about 725B parameters |
| Any size | Datacenter hardware | no limit |

The parameter count is the total. For a mixture-of-experts model every expert has to be in memory, so the total decides whether the model fits, even though only a fraction is active for each token.

Not modelled:

- **Speed.** A model that fits can still be too slow to enjoy. The hands-on tests on the page are there for this.
- **Long contexts.** A very long context needs more than 15% of memory.
- **Clusters.** Several machines linked together are not a class.
- **Harsher quantization.** People do squeeze larger models in at 2 to 3 bits. Raise or lower `bits_per_weight` to see what that changes.

## The gap

For a hardware class on a day:

1. Take the open-weight models released by that day that fit.
2. Pick the one with the highest score. Call it the best local model.
3. Find the earliest-released closed model whose score is at least as high.
4. The gap is the number of days from that closed model's release to the day in question.

If no closed model has reached the score, the gap is zero.

This is a same-score rule: the closed frontier counts as "there" only once a closed model scored at least as high as the open one. No interpolation between releases and no tolerance.

Two numbers follow from it:

- **The gap today** grows by one day every day until a stronger model that fits is released.
- **The gap at release** is the gap on the day a model came out. The releases table shows this one.

A new closed record does not change the gap in months. It raises the level local models have to reach next, which is what the staircase chart shows.

## The scales

### Composite index

The [Epoch Capabilities Index](https://epoch.ai/eci) (ECI). Epoch builds it from many benchmarks with a statistical model that estimates model capability and benchmark difficulty together, so that models tested on different benchmarks and released years apart sit on one scale. A gap in time needs scores that stay comparable over time, which is why this index carries the headline.

### Single benchmarks

Epoch's archive has one table per benchmark. Some benchmarks Epoch runs itself, many it collects from the teams that run them. `config.toml` lists the ones shown and the group each belongs to (coding, agents doing work, math, reasoning and knowledge).

For each benchmark the four steps above are applied to that benchmark's scores, with these rules:

- A model is often run several times, at different reasoning efforts or in different harnesses. Its best run counts.
- A benchmark is shown for a hardware class only if a model of that class released in the last 240 days has a result on it. Otherwise the "best local model" would be an old one and the gap would measure neglect, not capability.
- A benchmark needs results for at least 12 closed models.
- Where a benchmark has a newer version, a class gets the newest version that passes the two checks above.

Because of the second rule the list differs from class to class: expensive agent benchmarks are rarely run on small models.

The best local model can differ from benchmark to benchmark. It is whichever fitting model has the best result on that table.

### Human votes

LMArena shows people two anonymous answers and asks which is better; ratings follow from the votes. Two leaderboards are used: Text (chat) and WebDev (building web apps). This scale shares no test questions with any benchmark.

- All ratings are read from the latest published snapshot, so they are comparable with each other.
- The dataset has no release dates. Dates come from Epoch's tables (see "Release dates" below). A closed model whose date cannot be found is ignored.
- LMArena removes retired models. If the closed model that first reached a given rating is no longer listed, a later one takes its place, so the gap on these two scales can be understated but not overstated by retirement.

### Why not Artificial Analysis

Its Intelligence Index would be a natural second composite. Its free API does not say whether a model's weights are open or how large the model is, it lists current models only, and its terms ask to be contacted before data is redistributed. It is left out until that is cleared.

### The range

For each class the page states the smallest and the largest gap across all its scales. This is a range, not an average. The scales overlap (the single benchmarks are among the inputs to the composite index) and they are not equally important, so averaging them would mean nothing.

## History

The gap chart is the headline calculation repeated for every past day. It is recomputed on each run from Epoch's current scores, so earlier values can move when Epoch re-estimates the index.

The staircase chart draws the same data as two levels over time: the score of the best closed model and the score of the best open-weight model that fits. Read sideways, the distance from the second staircase back to the first is the gap.

Two files record what was actually published, one row per day, never rewritten:

- `docs/data/log.csv`: the headline gap per class.
- `docs/data/scales.csv`: the gap on every scale per class. Ratings and benchmark tables change without notice, so for those scales this file is the only history there is.

## What moved the gap

The list under the charts has three kinds of entry:

- **A local release.** An open-weight model that became the best of its class, with the gap just before and just after.
- **A closed record.** A closed model that scored higher than every closed model before it.
- **A revision.** The published gap changed by something other than one day per day, with no release that day. Either scores were re-estimated, or a model released earlier was scored late. These are found by comparing consecutive days in `log.csv`, so they start accumulating from the first day the project runs.

## Parameter counts

Sources name models differently. A model's size is looked up in this order:

1. `data/params_overrides.csv`
2. the exact name in Epoch's AI models file
3. the name with release-date suffixes and descriptors removed (`(Jul 2025)`, a trailing `1017` or `-20261017`, `Preview`, `Thinking`, `Instruct`), which keeps the same weights
4. a size written in the name itself (`27B`, `235B-A22B`, `360M`)

An override applies to every spelling of a name. Each row in the overrides file says where its number comes from.

An open-weight model with no known size is left out of the sized classes and still counts for "any size". The build prints these models and `docs/data/gap.json` lists them under `unsized`.

## Release dates

Used for sources that carry no dates, which today means LMArena. A name is looked up in this order:

1. the same name in Epoch's benchmarking hub, which records the day a model became usable
2. hub names that differ only by a note in parentheses, such as `Gemini 2.5 Pro (Jun 2025)`; the latest of them is taken
3. a full date written into the name, as in `o3 (2025-04-16)`
4. Epoch's database of AI models, whose date is the first publication and can be an announcement

Step 2 matters when a leaderboard lists a plain name that had several dated versions. Taking the latest gives the smaller gap. The other choice would credit closed models with a level on a date nobody can check any more.

## Releases waiting for a score

Epoch scores a model days or weeks after it comes out. Until then it is missing from every number. The page lists such models so the reader knows what is pending.

The list comes from the Hugging Face Hub: repositories created in the last 45 days by the labs named in `config.toml`. A repository is listed when it is a text-generation model, is the lab's own release (not a quantized copy or someone else's fine-tune), has at least 10,000 downloads in 30 days, has 8B parameters or more, and matches no model that already has a score. The creation date of the repository stands in for the release date.

## Hands-on tests

`python -m localgap.evidence` searches the web through Firecrawl for people who ran a tracked model themselves. It looks for the leader of each sized class and for waiting releases that fit a sized class, at most once a week per model.

Each search result is read by Firecrawl's extraction model, which reports the hardware, the quantization, the measured speed and a one-sentence takeaway. An entry is kept only if:

- the page says the author ran the model, and the model named is the one searched for,
- it states a machine or a measured speed,
- its link is an ordinary web address and its site is not on the blocked list.

Every field is cut to a fixed length and stripped to plain text before it is stored, and the page escapes it again when it is shown. The summaries are written by a model from the page's content. They can be wrong; the link is the source.

Entries marked `search` in `data/evidence.json` were added by hand from search results on the date shown.

The key for Firecrawl is read from the `FIRECRAWL_API_KEY` environment variable, sent only to `api.firecrawl.dev`, and never written anywhere. Without it this step does nothing.

## How this differs from other measurements

The same data gives different headlines under different rules.

- **Epoch's rule is softer.** Epoch treats an open model as caught up when a closed model is not significantly better, given the uncertainty of the index. That gives smaller gaps. The same-score rule used here needs no uncertainty model and is easy to check by hand.
- **Other indexes give other numbers.** On the Artificial Analysis Progress Index, flagship open releases were two to six months behind at launch (Raschka, Dec 2026). The index decides a lot, which is the reason this page shows several scales.
- **Today or at release.** Some trackers report the gap on the release day. This page leads with the gap today.

## Known limits

- **Quantization.** Benchmarks score full-precision models served through an API. A 4-bit copy at home scores somewhat lower. The real gap is larger than shown.
- **Benchmark fit.** Epoch notes that small open models may be tuned to the benchmarks they report, so the real-world gap may be longer.
- **Scoring delay.** A model counts once it has been scored. That takes days to weeks. The page shows the release date of the newest model in the data and lists what is waiting.
- **Coverage.** A model nobody evaluates does not exist for this page.
- **Votes measure preference.** People vote for the answer they like. That rewards style and speed as well as correctness.
- **Thin tables.** A single benchmark may have a handful of open-weight results. One new result can move its gap by months.
- **Release dates.** The date is Epoch's release date for the model, which for a few open models is a day or two away from the day the weights became downloadable.

## Cross-check

On the Epoch snapshot of 24 November 2026 this code gives 371 days for models up to about 45B parameters and 215 days for open models of any size, on the composite index. Carried forward to 7 December 2026 that is 384 and 228 days. Peter Pang's preprint [A year behind the frontier](https://doi.org/10.5281/zenodo.24972537) reports 385 and 229 days for that day under its same-score rule, for models up to 40B parameters and for any size.

## Changing the method

`config.toml` holds the hardware classes, `bits_per_weight`, `headroom`, the list of single benchmarks, the labs watched for releases and the charts' start date. The gap logic lives in `localgap/core.py`, about 150 lines with no I/O, and every scale reuses it.
