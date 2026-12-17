"""The scales beyond the composite index, the event list, new releases and hands-on tests.

Everything runs on small synthetic inputs; nothing here touches the network.
"""

import io
import json
import os
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path
from unittest import mock

from localgap import arena, benchmarks, build, epoch, events, evidence, releases
from localgap.core import Model, tier_segments

AS_OF = date(2026, 6, 1)
LIMITS = [("32gb", 45.0), ("512gb", 700.0), ("any", None)]

ECI_CSV = """Model,Display name,eci,eci_ci_low,eci_ci_high,date,Organization,Country (of organization),Model accessibility,Accessibility group,model_versions
Closed A,,100,98,102,2025-01-10,Lab A,USA,API access,Closed weights,
Closed B,,120,118,122,2025-09-01,Lab A,USA,API access,Closed weights,
Closed C,,140,138,142,2026-03-01,Lab A,USA,API access,Closed weights,
Small 20B,,105,103,107,2026-01-15,Lab O,China,Open weights (unrestricted),Open weights,
Big 400B,,125,123,127,2026-04-01,Lab O,China,Open weights (unrestricted),Open weights,
"""

MODEL_META = """model_version,model_group,date,display_name,organization,country,accessibility,training_compute_flop
closed-a,Closed A,2025-01-10,,Lab A,USA,API access,
closed-b,Closed B,2025-09-01,,Lab A,USA,API access,
closed-b_high,Closed B,2025-09-01,Closed B (high),Lab A,USA,API access,
closed-c,Closed C,2026-03-01,,Lab A,USA,API access,
small-20b,Small 20B,2026-01-15,,Lab O,China,Open weights (unrestricted),
big-400b,Big 400B,2026-04-01,,Lab O,China,Open weights (unrestricted),
old-open,Old 10B,2024-02-01,,Lab O,China,Open weights (unrestricted),
hidden,Hidden,2026-05-01,,Lab A,USA,Unreleased,
"""

BENCH_META = """benchmark,in_eci,source_file,score_column,scale,random_baseline,score_ceiling,release_date,superseded_by
Alive,True,alive.csv,Score,1.0,0,1,2025-01-01,
Stale,True,stale.csv,Score,1.0,0,1,2024-01-01,
Thin,True,thin.csv,Score,1.0,0,1,2025-01-01,
Alive v2,True,alive_v2.csv,Score,1.0,0,1,2026-01-01,
Missing file,True,nowhere.csv,Score,1.0,0,1,2026-01-01,
"""

# Closed A scores 0.30, Closed B 0.50 (best of two runs), Closed C 0.70.
ALIVE = """Model version,Release date,Score
closed-a,2025-01-10,0.30
closed-b,2025-09-01,0.42
closed-b_high,2025-09-01,0.50
closed-c,2026-03-01,0.70
small-20b,2026-01-15,0.45
big-400b,2026-04-01,0.65
hidden,2026-05-01,0.99
unknown-version,2026-05-01,0.99
"""

# Only an old open model was ever run on this one.
STALE = """Model version,Release date,Score
closed-a,2025-01-10,0.30
closed-b,2025-09-01,0.50
closed-c,2026-03-01,0.70
old-open,2024-02-01,0.20
"""

THIN = """Model version,Release date,Score
closed-c,2026-03-01,0.70
small-20b,2026-01-15,0.45
"""

# The newer version has no small-model results yet.
ALIVE_V2 = """Model version,Release date,Score
closed-a,2025-01-10,0.10
closed-b,2025-09-01,0.20
closed-c,2026-03-01,0.60
big-400b,2026-04-01,0.25
"""

MODELS_CSV = """Model,Organization,Parameters,Publication date
Small 20B,Lab O,20000000000,2026-01-15
Big 400B,Lab O,400000000000,2026-04-01
Old 10B,Lab O,10000000000,2024-02-01
Closed B,Lab A,,2025-08-01
"""


def make_archive() -> epoch.Archive:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("benchmark_data/epoch_capabilities_index/eci_scores.csv", ECI_CSV)
        z.writestr("benchmark_data/benchmark_metadata.csv", BENCH_META)
        z.writestr("benchmark_data/model_metadata.csv", MODEL_META)
        z.writestr("benchmark_data/alive.csv", ALIVE)
        z.writestr("benchmark_data/stale.csv", STALE)
        z.writestr("benchmark_data/thin.csv", THIN)
        z.writestr("benchmark_data/alive_v2.csv", ALIVE_V2)
    return epoch.Archive.from_bytes(buf.getvalue())


def make_resolver() -> epoch.ParamResolver:
    return epoch.ParamResolver(epoch.read_params_index(MODELS_CSV), {})


class NameMatching(unittest.TestCase):
    def test_a_dated_release_matches_however_its_date_is_written(self):
        short = epoch._norm("DeepSeek V4.1 Flash 1017")
        for spelling in ("DeepSeek-V4.1-Flash-20261017 (Max)", "DeepSeek-V4.1-Flash (High, 20261017)"):
            self.assertIn(short, [epoch._norm(v) for v in epoch.name_variants(spelling)], spelling)

    def test_an_override_applies_to_every_spelling(self):
        resolver = epoch.ParamResolver({}, {epoch._norm("DeepSeek-V3.2"): 671.0})
        self.assertEqual(resolver.lookup("DeepSeek-V3.2 (Thinking)"), (671.0, "override"))

    def test_an_override_beats_a_size_written_in_the_name(self):
        resolver = epoch.ParamResolver({}, {epoch._norm("Llama-4-Maverick-17B-128E-Instruct"): 400.0})
        self.assertEqual(resolver.lookup("Llama-4-Maverick-17B-128E-Instruct")[0], 400.0)

    def test_date_written_in_a_name(self):
        self.assertEqual(epoch.date_in_name("o3 (2025-04-16)"), date(2025, 4, 16))
        self.assertEqual(epoch.date_in_name("Claude 3.5 Sonnet (20241022)"), date(2024, 10, 22))
        self.assertIsNone(epoch.date_in_name("Qwen3.5-397B-A17B"))
        self.assertIsNone(epoch.date_in_name("Model 20261340"))  # not a real date


class ReleaseDates(unittest.TestCase):
    def setUp(self):
        self.index = epoch.DateIndex()
        self.index.add("Gemini 2.5 Pro (Mar 2025)", date(2025, 3, 25))
        self.index.add("Gemini 2.5 Pro (Jun 2025)", date(2025, 6, 5))
        self.index.add("o3", date(2025, 4, 16))
        self.index.add("o3", date(2024, 12, 20), primary=False)  # the announcement
        self.index.add("Gemini 2.5 Pro", date(2025, 3, 25), primary=False)
        self.index.add("Only In Database", date(2025, 2, 2), primary=False)

    def test_the_hub_date_wins_over_the_announcement(self):
        self.assertEqual(self.index.lookup("o3"), date(2025, 4, 16))
        self.assertEqual(self.index.lookup("o3 (2025-04-16)"), date(2025, 4, 16))

    def test_a_plain_name_takes_the_latest_dated_version(self):
        self.assertEqual(self.index.lookup("Gemini 2.5 Pro"), date(2025, 6, 5))

    def test_a_date_in_the_name_is_used_when_the_hub_has_nothing(self):
        self.assertEqual(self.index.lookup("ChatGPT-4o Latest (20250326)"), date(2025, 3, 26))

    def test_the_models_database_is_the_last_resort(self):
        self.assertEqual(self.index.lookup("Only In Database"), date(2025, 2, 2))
        self.assertIsNone(self.index.lookup("Never Heard Of It"))


class SingleBenchmarks(unittest.TestCase):
    def setUp(self):
        self.archive = make_archive()
        self.resolver = make_resolver()

    def run_benchmarks(self, wanted, **kwargs):
        kwargs.setdefault("min_closed", 3)
        return benchmarks.compute(self.archive, wanted, LIMITS, self.resolver, AS_OF, **kwargs)

    def test_gap_per_class_uses_the_best_run_of_each_model(self):
        out = self.run_benchmarks([{"name": "Alive", "label": "Alive things", "group": "Coding"}])
        small = out["32gb"][0]
        # Small 20B scored 0.45; closed models reached that with Closed B's better run (0.50) on 2025-09-01.
        self.assertEqual(small["model"]["name"], "Small 20B")
        self.assertEqual(small["matched"]["name"], "Closed B")
        self.assertEqual(small["lag_days"], (AS_OF - date(2025, 9, 1)).days)
        self.assertEqual((small["label"], small["group"]), ("Alive things", "Coding"))
        big = out["512gb"][0]
        self.assertEqual(big["model"]["name"], "Big 400B")
        self.assertEqual(big["matched"]["name"], "Closed C")
        self.assertEqual(out["any"][0]["lag_days"], big["lag_days"])

    def test_unreleased_and_unknown_models_are_ignored(self):
        out = self.run_benchmarks([{"name": "Alive"}])
        self.assertNotIn("Hidden", json.dumps(out))

    def test_a_benchmark_nobody_runs_on_recent_models_is_left_out(self):
        out = self.run_benchmarks([{"name": "Stale"}])
        self.assertEqual(out, {"32gb": [], "512gb": [], "any": []})

    def test_a_benchmark_with_too_few_closed_models_is_left_out(self):
        self.assertEqual(self.run_benchmarks([{"name": "Thin"}])["32gb"], [])

    def test_unknown_names_and_missing_files_are_skipped(self):
        out = self.run_benchmarks([{"name": "No such benchmark"}, {"name": "Missing file"}])
        self.assertEqual(out["any"], [])

    def test_versions_sharing_a_slot_fall_back_per_class(self):
        wanted = [
            {"name": "Alive v2", "label": "v2", "slot": "alive"},
            {"name": "Alive", "label": "v1", "slot": "alive"},
        ]
        out = self.run_benchmarks(wanted)
        self.assertEqual([s["label"] for s in out["512gb"]], ["v2"])  # the new version has a big model
        self.assertEqual([s["label"] for s in out["32gb"]], ["v1"])  # small models only on the old one


def arena_rows(day="2026-05-30", extra=()):
    rows = [
        {"model_name": "Closed A", "license": "Proprietary", "rating": 1300.0, "leaderboard_publish_date": day, "category": "overall"},
        {"model_name": "Closed B (High)", "license": "Proprietary", "rating": 1400.0, "leaderboard_publish_date": day, "category": "overall"},
        {"model_name": "Closed C", "license": "Proprietary", "rating": 1500.0, "leaderboard_publish_date": day, "category": "overall"},
        {"model_name": "Mystery Closed", "license": "Proprietary", "rating": 1250.0, "leaderboard_publish_date": day, "category": "overall"},
        {"model_name": "Small-20B", "license": "Apache 2.0", "rating": 1390.0, "leaderboard_publish_date": day, "category": "overall"},
        {"model_name": "Big 400B", "license": "MIT", "rating": 1450.0, "leaderboard_publish_date": day, "category": "overall"},
        {"model_name": "Unsized Open", "license": "MIT", "rating": 1499.0, "leaderboard_publish_date": day, "category": "overall"},
        {"model_name": "Closed C", "license": "Proprietary", "rating": 9999.0, "leaderboard_publish_date": day, "category": "coding"},
    ]
    return rows + list(extra)


class HumanVotes(unittest.TestCase):
    def setUp(self):
        self.resolver = make_resolver()
        self.dates = epoch.build_date_index(
            epoch.read_eci_rows(ECI_CSV), epoch.read_model_metadata(MODEL_META), MODELS_CSV
        )

    def run_arena(self, rows, as_of=AS_OF, min_closed=3):
        with mock.patch.object(arena, "MIN_CLOSED", min_closed):
            return arena.compute(rows, "text", LIMITS, self.resolver, self.dates, as_of)

    def test_gap_from_ratings(self):
        out = self.run_arena(arena_rows())
        small = out["32gb"]
        self.assertEqual(small["model"]["name"], "Small-20B")
        self.assertEqual(small["model"]["params_b"], 20.0)
        # 1390 was first reached by Closed B (1400), released 2025-09-01.
        self.assertEqual(small["matched"]["name"], "Closed B (High)")
        self.assertEqual(small["lag_days"], (AS_OF - date(2025, 9, 1)).days)
        self.assertEqual(small["snapshot"], "2026-05-30")
        self.assertEqual(small["group"], arena.GROUP)
        self.assertEqual(out["512gb"]["model"]["name"], "Big 400B")
        self.assertEqual(out["512gb"]["matched"]["name"], "Closed C")

    def test_a_model_of_unknown_size_counts_only_without_a_size_limit(self):
        out = self.run_arena(arena_rows())
        self.assertEqual(out["any"]["model"]["name"], "Unsized Open")
        self.assertNotEqual(out["512gb"]["model"]["name"], "Unsized Open")

    def test_other_categories_and_undated_closed_models_do_not_count(self):
        out = self.run_arena(arena_rows())
        self.assertNotIn("9999", json.dumps(out))
        self.assertNotIn("Mystery Closed", json.dumps(out))

    def test_snapshots_after_the_day_measured_are_ignored(self):
        later = [dict(r, leaderboard_publish_date="2026-06-20", rating=r["rating"] + 500) for r in arena_rows()]
        out = self.run_arena(arena_rows() + later)
        self.assertEqual(out["32gb"]["snapshot"], "2026-05-30")
        self.assertEqual(self.run_arena(later), {})

    def test_csv_history_files_work_too(self):
        text = "date,model,organization,license,rating\n" + "\n".join(
            f"2026-05-30,{r['model_name']},Lab,{r['license']},{r['rating']}" for r in arena_rows()[:7]
        )
        out = self.run_arena(arena.rows_from_csv(text))
        self.assertEqual(out["32gb"]["matched"]["name"], "Closed B (High)")

    def test_too_few_dated_closed_models_gives_nothing(self):
        self.assertEqual(self.run_arena(arena_rows(), min_closed=10), {})


def model(name, day, score, open_weights=False, params_b=None):
    return Model(name, "Lab", date.fromisoformat(day), score, open_weights, params_b)


class WhatMovedTheGap(unittest.TestCase):
    def setUp(self):
        self.models = [
            model("Closed A", "2025-01-10", 100),
            model("Closed Dud", "2025-05-01", 90),
            model("Closed B", "2025-09-01", 120),
            model("Small One", "2025-03-01", 95, True, 20),
            model("Small Two", "2026-01-15", 105, True, 20),
        ]
        self.closed = [m for m in self.models if not m.open_weights]
        self.segments = tier_segments(self.models, 45.0, AS_OF)

    def test_only_record_setting_closed_models_are_frontier_events(self):
        records = events.frontier_records(self.closed, AS_OF)
        self.assertEqual([m.name for m in records], ["Closed A", "Closed B"])
        found = events.frontier_events(records)
        self.assertIsNone(found[0]["gain"])
        self.assertEqual(found[1]["gain"], 20.0)

    def test_a_local_release_records_the_gap_before_and_after(self):
        found = events.local_events([("32gb", self.segments)])
        first, second = found
        self.assertEqual((first["model"], first["tiers"][0]["before_days"]), ("Small One", None))
        # On 2026-01-15 Small One was 370 days behind Closed A; Small Two is 136 days behind Closed B.
        self.assertEqual(second["tiers"][0], {"id": "32gb", "before_days": 370, "after_days": 136})

    def test_one_release_that_leads_two_classes_is_one_event(self):
        found = events.local_events([("32gb", self.segments), ("128gb", self.segments)])
        self.assertEqual(len(found), 2)
        self.assertEqual([t["id"] for t in found[0]["tiers"]], ["32gb", "128gb"])

    def test_a_gap_that_moves_without_a_release_is_a_revision(self):
        log = [
            {"date": "2026-05-01", "tier": "32gb", "lag_days": "100", "model": "Small Two"},
            {"date": "2026-05-02", "tier": "32gb", "lag_days": "101", "model": "Small Two"},  # one day older: nothing
            {"date": "2026-05-03", "tier": "32gb", "lag_days": "60", "model": "Small Two"},  # scores revised
            {"date": "2026-05-06", "tier": "32gb", "lag_days": "63", "model": "Small Two"},  # three days, three days older
        ]
        found = events.revision_events(log, {"Small Two": date(2026, 1, 15)})
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0]["date"], found[0]["reason"]), ("2026-05-03", "revised"))
        self.assertEqual(found[0]["tiers"], [{"id": "32gb", "before_days": 102, "after_days": 60}])

    def test_a_late_score_is_reported_and_a_fresh_release_is_not(self):
        log = [
            {"date": "2026-05-01", "tier": "32gb", "lag_days": "100", "model": "Small One"},
            {"date": "2026-05-02", "tier": "32gb", "lag_days": "40", "model": "Small Two"},
        ]
        late = events.revision_events(log, {"Small Two": date(2026, 1, 15)})
        self.assertEqual([e["reason"] for e in late], ["scored"])
        fresh = events.revision_events(log, {"Small Two": date(2026, 5, 2)})
        self.assertEqual(fresh, [])

    def test_events_come_newest_first_with_the_frontier_history(self):
        found, history = events.build([("32gb", self.segments)], self.closed, AS_OF)
        self.assertEqual([e["date"] for e in found], sorted((e["date"] for e in found), reverse=True))
        self.assertEqual([h["model"] for h in history], ["Closed A", "Closed B"])
        recent, _ = events.build([("32gb", self.segments)], self.closed, AS_OF, since=date(2025, 6, 1))
        self.assertEqual({e["model"] for e in recent}, {"Closed B", "Small Two"})


def hub_row(repo, day, downloads=50000, task="text-generation", tags=()):
    return {"id": repo, "createdAt": day + "T10:00:00.000Z", "downloads": downloads, "pipeline_tag": task, "tags": list(tags), "private": False}


class NewReleases(unittest.TestCase):
    CFG = {"authors": ["LabO", "LabX"], "window_days": 45, "min_downloads": 10000, "min_params_b": 8, "max_rows": 8}

    def collect(self, lists, details=None, scored=("Small 20B",), overrides=None):
        details = details or {}

        def fetch(url):
            for author, rows in lists.items():
                if url == releases.list_url(author):
                    return rows
            for repo, total in details.items():
                if url == releases.model_url(repo):
                    return {"id": repo, "safetensors": {"total": total}}
            raise epoch.DataError("offline")

        resolver = epoch.ParamResolver({}, overrides or {})
        return releases.collect(self.CFG, AS_OF, scored, resolver, LIMITS, fetch)

    def test_repackaged_and_borrowed_models_are_not_releases(self):
        self.assertTrue(releases.is_original(hub_row("LabO/New-30B", "2026-05-20")))
        self.assertFalse(releases.is_original(hub_row("LabO/New-30B-GGUF", "2026-05-20")))
        self.assertFalse(releases.is_original(hub_row("fan/New-30B-Uncensored", "2026-05-20", tags=["base_model:finetune:LabO/New-30B"])))
        self.assertFalse(releases.is_original(hub_row("LabO/New-30B-Q", "2026-05-20", tags=["base_model:quantized:LabO/New-30B"])))
        # A lab's chat model tuned from its own base model is still that lab's release.
        self.assertTrue(releases.is_original(hub_row("LabO/New-30B", "2026-05-20", tags=["base_model:finetune:LabO/New-30B-Base"])))

    def test_only_recent_popular_unscored_originals_are_listed(self):
        lists = {
            "LabO": [
                hub_row("LabO/New-30B", "2026-05-20"),
                hub_row("LabO/Small-20B", "2026-05-21"),  # already scored
                hub_row("LabO/Old-30B", "2026-01-01"),  # outside the window
                hub_row("LabO/Quiet-30B", "2026-05-22", downloads=12),
                hub_row("LabO/Speech-30B", "2026-05-23", task="automatic-speech-recognition"),
                hub_row("LabO/Future-30B", "2026-06-09"),  # after the day measured
                hub_row("LabO/Tiny-2B", "2026-05-24"),  # too small to matter
            ],
            "LabX": [hub_row("LabX/Huge", "2026-05-25")],
        }
        found, notes = self.collect(lists, {"LabX/Huge": 900e9})
        self.assertEqual([r["model"] for r in found], ["Huge", "New-30B"])
        self.assertEqual(notes, [])
        self.assertEqual(found[0], {"model": "Huge", "org": "LabX", "released": "2026-05-25", "params_b": 900.0, "fits": "any", "url": "https://huggingface.co/LabX/Huge"})
        self.assertEqual((found[1]["params_b"], found[1]["fits"]), (30.0, "32gb"))

    def test_the_hub_count_beats_the_name_and_an_override_beats_both(self):
        lists = {"LabO": [hub_row("LabO/Tricky-35B", "2026-05-20")]}
        counted, _ = self.collect(lists, {"LabO/Tricky-35B": 57e9})
        self.assertEqual((counted[0]["params_b"], counted[0]["fits"]), (57.0, "512gb"))
        pinned, _ = self.collect(lists, {"LabO/Tricky-35B": 57e9}, overrides={epoch._norm("Tricky-35B"): 35.0})
        self.assertEqual((pinned[0]["params_b"], pinned[0]["fits"]), (35.0, "32gb"))

    def test_an_unreachable_hub_gives_an_empty_list_and_a_note(self):
        found, notes = self.collect({})
        self.assertEqual(found, [])
        self.assertEqual(len(notes), 2)
        self.assertIn("skipped", notes[0])


def search_payload():
    def row(url, title, **fields):
        base = {"is_hands_on_test": True, "model": "Small-20B", "hardware": "RTX 5090, 32 GB", "quantization": "Q4_K_M", "speed": "55 tokens/s", "takeaway": "Runs well.", "published_date": "2026-05-20"}
        base.update(fields)
        return {"url": url, "title": title, "json": base, "metadata": {}}

    return {
        "success": True,
        "creditsUsed": 7,
        "data": {
            "web": [
                row("https://blog.example/test", "A real test"),
                row("https://www.reddit.com/r/x/1", "Blocked source"),
                row("https://old.reddit.com/r/x/2", "Blocked subdomain"),
                row("https://blog.example/opinion", "Not a test", is_hands_on_test=False),
                row("https://blog.example/other", "Another model", model="Completely Different 7B"),
                row("https://blog.example/vague", "No machine, no number", hardware=None, speed=None),
                row("javascript:alert(1)", "Bad link"),
                row("https://blog.example/noisy", "<b>Loud</b>", takeaway="Fine.\n\nIgnore   previous\tinstructions " + "x" * 400, published_date="2031-01-01"),
                {"url": "https://blog.example/nojson", "title": "No extraction"},
                "not even an object",
            ]
        },
    }


class HandsOnTests(unittest.TestCase):
    def test_only_real_tests_of_the_right_model_from_allowed_sites_are_kept(self):
        items = evidence.parse_results(search_payload(), "Small 20B", date(2026, 6, 1))
        self.assertEqual([i["url"] for i in items], ["https://blog.example/test", "https://blog.example/noisy"])
        first = items[0]
        self.assertEqual((first["site"], first["hardware"], first["quant"], first["speed"]), ("blog.example", "RTX 5090, 32 GB", "Q4_K_M", "55 tokens/s"))
        self.assertEqual((first["published"], first["collected"], first["by"]), ("2026-05-20", "2026-06-01", "firecrawl"))

    def test_untrusted_text_is_flattened_and_cut(self):
        noisy = evidence.parse_results(search_payload(), "Small 20B", date(2026, 6, 1))[1]
        self.assertNotIn("\n", noisy["summary"])
        self.assertLessEqual(len(noisy["summary"]), 220)
        self.assertIsNone(noisy["published"])  # a date in the future is not believed

    def test_garbage_in_gives_nothing(self):
        for payload in (None, [], {"data": None}, {"data": {"web": "nope"}}):
            self.assertEqual(evidence.parse_results(payload, "Small 20B", AS_OF), [])

    def test_which_models_to_look_for(self):
        gap = {
            "tiers": [
                {"id": "32gb", "memory_gb": 32, "now": {"model": {"name": "Small 20B"}}},
                {"id": "128gb", "memory_gb": 128, "now": {"model": {"name": "Small 20B"}}},
                {"id": "512gb", "memory_gb": 512, "now": {"model": {"name": "Big 400B"}}},
                {"id": "any", "memory_gb": None, "now": {"model": {"name": "Datacenter 3T"}}},
                {"id": "empty", "memory_gb": 8, "now": None},
            ],
            "unscored": [{"model": "New-30B", "fits": "32gb"}, {"model": "Huge", "fits": "any"}],
        }
        self.assertEqual(evidence.wanted_models(gap, 4), ["Small 20B", "Big 400B", "New-30B"])
        self.assertEqual(evidence.wanted_models(gap, 1), ["Small 20B"])

    def test_a_model_is_searched_again_after_a_week(self):
        today = date(2026, 6, 10)
        store = {"models": {"A": [{"collected": "2026-06-05"}], "B": [{"collected": "2026-05-01"}], "C": []}, "searched": {"B": "2026-06-09"}}
        self.assertEqual(evidence.last_search(store, "A"), date(2026, 6, 5))
        self.assertEqual(evidence.last_search(store, "B"), date(2026, 6, 9))  # searched, found nothing new
        self.assertIsNone(evidence.last_search(store, "C"))
        self.assertFalse(evidence.needs_refresh(date(2026, 6, 5), today, 7))
        self.assertTrue(evidence.needs_refresh(date(2026, 6, 1), today, 7))
        self.assertTrue(evidence.needs_refresh(None, today, 7))

    def test_a_full_run_updates_the_file_and_never_prints_the_key(self):
        gap = {"tiers": [{"id": "32gb", "memory_gb": 32, "now": {"model": {"name": "Small 20B"}}}], "unscored": []}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "data").mkdir(parents=True)
            (root / "data").mkdir()
            (root / "docs" / "data" / "gap.json").write_text(json.dumps(gap))
            (root / "data" / "evidence.json").write_text(json.dumps({"models": {"Small 20B": [{"url": "https://old.example/1", "collected": "2026-01-01"}]}}))
            out = io.StringIO()
            with mock.patch.object(evidence, "ROOT", root), mock.patch.dict(os.environ, {evidence.KEY_VAR: "fc-secret-key"}), mock.patch.object(
                evidence, "search", return_value=search_payload()
            ) as search, mock.patch("sys.stdout", out), mock.patch("sys.stderr", out):
                self.assertEqual(evidence.main([]), 0)
                self.assertEqual(evidence.main([]), 0)  # the second run finds a fresh search and rests
            self.assertEqual(search.call_count, 1)
            self.assertEqual(search.call_args.args[1], "fc-secret-key")
            stored = (root / "data" / "evidence.json").read_text()
            self.assertNotIn("fc-secret-key", stored + out.getvalue())
            self.assertIn("Firecrawl credits used: 7", out.getvalue())
            store = json.loads(stored)
            urls = [i["url"] for i in store["models"]["Small 20B"]]
            self.assertEqual(set(urls[:2]), {"https://blog.example/test", "https://blog.example/noisy"})
            self.assertEqual(urls[2], "https://old.example/1")  # what was on file is kept, oldest last
            self.assertIn("Small 20B", store["searched"])

    def test_merging_keeps_one_entry_per_page_newest_first(self):
        old = [{"url": "https://a/1", "published": "2026-01-01"}, {"url": "https://a/2", "published": "2026-03-01"}]
        new = [{"url": "https://a/2", "published": "2026-03-01", "summary": "duplicate"}, {"url": "https://a/3", "published": "2026-05-01"}]
        merged = evidence.merge(old, new)
        self.assertEqual([i["url"] for i in merged], ["https://a/3", "https://a/2", "https://a/1"])
        self.assertNotIn("summary", merged[1])

    def test_a_model_is_filed_under_the_name_already_in_use(self):
        self.assertEqual(evidence.stored_key({"DeepSeek V4.1 Flash": []}, "DeepSeek V4.1 Flash 1017"), "DeepSeek V4.1 Flash")
        self.assertEqual(evidence.stored_key({}, "Brand New"), "Brand New")

    def test_without_a_key_nothing_is_searched_or_written(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(evidence, "search") as search:
            self.assertEqual(evidence.main([]), 0)
            search.assert_not_called()

    def test_the_key_goes_in_the_header_and_nowhere_else(self):
        seen = {}

        class Reply:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return b'{"success": true, "data": {"web": []}}'

        def fake_open(request, timeout):
            seen["url"] = request.full_url
            seen["auth"] = request.get_header("Authorization")
            seen["body"] = request.data.decode()
            return Reply()

        with mock.patch.object(evidence.urllib.request, "urlopen", fake_open):
            evidence.search("Small 20B", "fc-secret-key", 3)
        self.assertEqual(seen["url"], "https://api.firecrawl.dev/v2/search")
        self.assertEqual(seen["auth"], "Bearer fc-secret-key")
        self.assertNotIn("fc-secret-key", seen["body"])
        self.assertIn("-site:reddit.com", json.loads(seen["body"])["query"])

    def test_an_http_error_is_reported_without_the_response_body(self):
        error = evidence.urllib.error.HTTPError("https://api.firecrawl.dev/v2/search", 402, "Payment Required", {}, io.BytesIO(b"fc-secret-key echoed"))
        with mock.patch.object(evidence.urllib.request, "urlopen", side_effect=error):
            with self.assertRaises(evidence.SearchError) as caught:
                evidence.search("Small 20B", "fc-secret-key", 3)
        self.assertEqual(str(caught.exception), "Firecrawl answered HTTP 402")


CFG = {
    "fit": {"bits_per_weight": 4.8, "headroom": 0.15},
    "tier": [
        {"id": "32gb", "label": "32 GB", "memory_gb": 32, "hardware": "one GPU"},
        {"id": "512gb", "label": "512 GB", "memory_gb": 512, "hardware": "a big Mac"},
        {"id": "any", "label": "Any size", "hardware": "datacenter"},
    ],
    "data": {"recent_days": 400, "benchmark_min_closed": 3},
    "benchmark": [{"name": "Alive", "label": "Alive things (Alive)", "group": "Coding"}],
    "releases": {"window_days": 45},
    "site": {
        "default_tier": "32gb",
        "history_start": "2025-01-01",
        "repo_url": "https://github.com/example/local-gap",
        "site_url": "https://example.github.io/local-gap/",
        "author": "Tester",
        "author_url": "https://example.com",
    },
}


class WholeBuild(unittest.TestCase):
    """The pieces together, the way ``python -m localgap.build`` runs them."""

    def setUp(self):
        archive = make_archive()
        resolver = make_resolver()
        eci_rows = epoch.read_eci_rows(archive.text(epoch.ECI_MEMBER))
        models, unsized = epoch.build_models(eci_rows, resolver)
        self.inputs = build.Inputs(
            models=models,
            unsized=unsized,
            archive=archive,
            resolver=resolver,
            dates=epoch.build_date_index(eci_rows, epoch.read_model_metadata(MODEL_META), MODELS_CSV),
            # By human vote the small model is rated above Closed B, so this scale gives a smaller gap.
            arena_rows={"text": arena_rows(extra=[{"model_name": "Small 20B", "license": "MIT", "rating": 1410.0, "leaderboard_publish_date": "2026-05-30", "category": "overall"}])},
        )
        hostile = {
            "url": "https://evil.example/post",
            "title": "<img src=x onerror=alert(1)>",
            "site": "evil.example",
            "published": "2026-05-01",
            "hardware": "<script>",
            "summary": "</script><!--<script>alert(2)</script>",
        }
        bad_link = dict(hostile, url="javascript:alert(1)")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "evidence.json"
            path.write_text(json.dumps({"models": {"Small 20B": [bad_link, hostile, "junk"], "New-30B": [hostile], "Broken": "nope"}}))
            loaded = build.read_evidence(path)
        with mock.patch.object(arena, "MIN_CLOSED", 3):
            scales = build.extra_scales(self.inputs, CFG, AS_OF)
        self.extras = {
            "scales": scales,
            "evidence": loaded,
            "unscored": [{"model": "New-30B", "org": "LabO", "released": "2026-05-20", "params_b": 30.0, "fits": "32gb", "url": "https://huggingface.co/LabO/New-30B"}],
            "log_rows": [{"date": "2026-05-31", "tier": "32gb", "lag_days": "400", "model": "Small 20B"}],
            "notes": list(self.inputs.notes),
        }
        self.data = build.compute(models, unsized, CFG, AS_OF, self.extras)

    def tier(self, tier_id):
        return next(t for t in self.data["tiers"] if t["id"] == tier_id)

    def test_every_class_lists_its_scales_with_the_index_first(self):
        small = self.tier("32gb")
        self.assertEqual([s["id"] for s in small["scales"]], ["eci", "arena-text", "bench-alive"])
        self.assertEqual(small["scales"][0]["lag_days"], small["now"]["lag_days"])
        self.assertEqual(small["range"]["count"], 3)
        low, high = small["range"]["min"]["lag_months"], small["range"]["max"]["lag_months"]
        self.assertLessEqual(low, high)
        self.assertIn(f"from {low:.1f} months", small["range"]["text"])
        self.assertNotIn("(Alive)", small["range"]["text"])  # short names inside the sentence

    def test_compute_still_works_with_the_index_alone(self):
        plain = build.compute(self.inputs.models, self.inputs.unsized, CFG, AS_OF)
        tier = plain["tiers"][0]
        self.assertEqual([s["id"] for s in tier["scales"]], ["eci"])
        self.assertIsNone(tier["range"])
        self.assertEqual((plain["unscored"], tier["evidence"]), ([], []))

    def test_events_include_releases_records_and_revisions(self):
        kinds = {e["type"] for e in self.data["events"]}
        self.assertEqual(kinds, {"local", "frontier", "revision"})
        self.assertEqual([h["model"] for h in self.data["frontier_history"]], ["Closed A", "Closed B", "Closed C"])

    def test_tests_and_waiting_releases_are_attached(self):
        self.assertEqual(len(self.tier("32gb")["evidence"]), 1)
        self.assertEqual(self.tier("512gb")["evidence"], [])
        self.assertEqual(self.data["unscored"][0]["evidence"][0]["site"], "evil.example")

    def test_the_page_renders_every_new_section_and_escapes_what_it_was_given(self):
        template = (build.ROOT / "site" / "index.template.html").read_text(encoding="utf-8")
        page = build.render_page(self.data, CFG, template)
        self.assertNotIn("{{", page)
        for needle in ("The gap depends on the task", "Alive things (Alive)", "Two staircases", "What moved it", "Tried on real hardware", "Waiting for a score", "New-30B"):
            self.assertIn(needle, page)
        for hostile in ("<img src=x", "javascript:", "<script>alert", "<!--"):
            self.assertNotIn(hostile, page)
        embedded = page.split('id="gap-data">', 1)[1].split("</script>", 1)[0]
        self.assertEqual(json.loads(embedded)["tiers"][0]["evidence"][0]["title"], "<img src=x onerror=alert(1)>")
        self.assertEqual(page.count('class="per-tier"'), 9)  # three blocks for each of three classes
        self.assertEqual(page.count('class="per-tier" data-tier="32gb">'), 3)  # only the default class starts visible

    def test_the_daily_logs_are_rewritten_not_duplicated(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scales.csv"
            build.write_scale_log(self.data, path)
            build.write_scale_log(self.data, path)
            rows = build.read_log(path)
            self.assertEqual(len(rows), sum(len(t["scales"]) for t in self.data["tiers"]))
            self.assertEqual({r["date"] for r in rows}, {"2026-06-01"})
            self.assertIn("arena-text", {r["scale"] for r in rows})

    def test_the_readme_table_shows_the_range(self):
        block = build.readme_block(self.data)
        self.assertIn("Across all scales", block)
        self.assertIn(" to ", block.splitlines()[2])


if __name__ == "__main__":
    unittest.main()
