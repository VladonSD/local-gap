"""Reading Epoch's files and writing the outputs, on small synthetic inputs."""

import io
import json
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path

from localgap import build, epoch

ECI_CSV = """Model,Display name,eci,eci_ci_low,eci_ci_high,date,Organization,Country (of organization),Model accessibility,Accessibility group,model_versions
Closed One,,100.0,98,102,2025-01-01,Lab A,USA,API access,Closed weights,c1
Closed Two,,120.0,118,122,2025-06-01,Lab A,USA,Hosted access (no API),Closed weights,c2
Tiny 8B,,95.0,93,97,2025-03-01,Lab B,China,Open weights (unrestricted),Open weights,t8
Giant 1017,,110.0,108,112,2025-07-01,Lab B,China,Open weights (restricted use),Open weights,g
<script>alert(1)</script>,,90.0,88,92,2025-02-01,Lab <b>C</b>,USA,Open weights (unrestricted),Open weights,x
Secret,,150.0,148,152,2025-08-01,Lab A,USA,Unreleased,Other,s
No Score,,,,,2025-08-01,Lab A,USA,API access,Closed weights,n
"""

MODELS_CSV = """Model,Organization,Parameters
Giant,Lab B,400000000000
Closed One,Lab A,
"""


def make_zip(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("benchmark_data/epoch_capabilities_index/eci_scores.csv", text)
        z.writestr("benchmark_data/other.csv", "a,b\n1,2\n")
    return buf.getvalue()


CFG = {
    "fit": {"bits_per_weight": 4.8, "headroom": 0.15},
    "tier": [
        {"id": "32gb", "label": "32 GB", "memory_gb": 32, "hardware": "one GPU"},
        {"id": "512gb", "label": "512 GB", "memory_gb": 512, "hardware": "big desktop"},
        {"id": "any", "label": "Any size", "hardware": "datacenter"},
    ],
    "data": {"recent_days": 400},
    "site": {
        "default_tier": "32gb",
        "history_start": "2025-01-01",
        "repo_url": "https://example.com/repo",
        "site_url": "https://example.com/",
        "author": "A. Author",
        "author_url": "https://example.com/me",
    },
}


def models():
    rows = epoch.read_eci_rows(epoch.eci_text_from_zip(make_zip(ECI_CSV)))
    resolver = epoch.ParamResolver(epoch.read_params_index(MODELS_CSV))
    return epoch.build_models(rows, resolver)


class EpochParsingTests(unittest.TestCase):
    def test_rows_keep_only_scored_public_models(self):
        rows = epoch.read_eci_rows(ECI_CSV)
        names = [r["name"] for r in rows]
        self.assertNotIn("Secret", names)  # unreleased
        self.assertNotIn("No Score", names)
        self.assertEqual(sum(r["open"] for r in rows), 3)
        self.assertEqual(sum(not r["open"] for r in rows), 2)

    def test_zip_member_is_found_in_a_subfolder(self):
        self.assertIn("Closed One", epoch.eci_text_from_zip(make_zip(ECI_CSV)))

    def test_bad_archive_is_reported(self):
        with self.assertRaises(epoch.DataError):
            epoch.eci_text_from_zip(b"not a zip")
        with self.assertRaises(epoch.DataError):
            epoch.eci_text_from_zip(make_zip_without_scores())

    def test_name_variants_strip_dates_and_descriptors(self):
        self.assertIn("DeepSeek V4.1 Flash", list(epoch.name_variants("DeepSeek V4.1 Flash 1017")))
        self.assertIn("Kimi K2", list(epoch.name_variants("Kimi K2 (Jul 2025)")))
        self.assertIn("Mistral Large 4", list(epoch.name_variants("Mistral Large 4 Preview")))

    def test_size_written_in_the_name(self):
        self.assertEqual(epoch.size_in_name("Qwen 3.8 27B"), 27)
        self.assertEqual(epoch.size_in_name("Qwen3-235B-A22B-Thinking"), 235)  # total, not active
        self.assertEqual(epoch.size_in_name("gpt-oss-120b"), 120)
        self.assertEqual(epoch.size_in_name("SmolLM2 360M"), 0.36)
        self.assertIsNone(epoch.size_in_name("Kimi K3.1 Pro"))

    def test_resolver_prefers_override_then_epoch_then_name(self):
        resolver = epoch.ParamResolver({"giant": 400.0}, {"tiny8b": 9.0})
        self.assertEqual(resolver.lookup("Tiny 8B"), (9.0, "override"))
        self.assertEqual(resolver.lookup("Giant 1017"), (400.0, "epoch"))
        self.assertEqual(resolver.lookup("Other 70B"), (70.0, "name"))
        self.assertEqual(resolver.lookup("Unknown"), (None, "unknown"))

    def test_models_get_sizes_and_unsized_are_reported(self):
        built, unsized = models()
        sizes = {m.name: m.params_b for m in built if m.open_weights}
        self.assertEqual(sizes["Tiny 8B"], 8)
        self.assertEqual(sizes["Giant 1017"], 400)
        self.assertEqual([u["model"] for u in unsized], ["<script>alert(1)</script>"])


def make_zip_without_scores() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("readme.txt", "nothing here")
    return buf.getvalue()


class BuildTests(unittest.TestCase):
    def setUp(self):
        built, unsized = models()
        self.data = build.compute(built, unsized, CFG, date(2025, 12, 1))

    def tier(self, tier_id):
        return next(t for t in self.data["tiers"] if t["id"] == tier_id)

    def test_small_class_gap(self):
        now = self.tier("32gb")["now"]
        self.assertEqual(now["model"]["name"], "Tiny 8B")
        self.assertEqual(now["matched"]["name"], "Closed One")
        self.assertEqual(now["lag_days"], (date(2025, 12, 1) - date(2025, 1, 1)).days)

    def test_large_class_uses_the_larger_model(self):
        now = self.tier("512gb")["now"]
        self.assertEqual(now["model"]["name"], "Giant 1017")
        self.assertEqual(now["matched"]["name"], "Closed Two")
        self.assertEqual(now["lag_days"], (date(2025, 12, 1) - date(2025, 6, 1)).days)

    def test_frontier_and_metadata(self):
        self.assertEqual(self.data["frontier"]["name"], "Closed Two")
        self.assertEqual(self.data["as_of"], "2025-12-01")
        self.assertEqual(self.data["data_through"], "2025-07-01")
        self.assertEqual(self.tier("32gb")["max_params_b"], 45.3)

    def test_releases_list_fit_and_gap_at_release(self):
        giant = next(r for r in self.data["releases"] if r["model"] == "Giant 1017")
        self.assertEqual(giant["fits"], "512gb")
        self.assertEqual(giant["lag_at_release_days"], 30)

    def test_measurement_can_be_dated_in_the_past(self):
        built, unsized = models()
        early = build.compute(built, unsized, CFG, date(2025, 3, 15))
        self.assertEqual(early["frontier"]["name"], "Closed One")
        # The 400B model is not out yet, so the large class still runs the small one.
        self.assertEqual(next(t for t in early["tiers"] if t["id"] == "512gb")["now"]["model"]["name"], "Tiny 8B")
        before = build.compute(built, unsized, CFG, date(2025, 1, 15))
        self.assertIsNone(next(t for t in before["tiers"] if t["id"] == "32gb")["now"])
        self.assertIn("No scored open-weight model", next(t for t in before["tiers"] if t["id"] == "32gb")["summary"])

    def test_formatting(self):
        self.assertEqual(build.fmt_params(27), "27B")
        self.assertEqual(build.fmt_params(2800), "2.8T")
        self.assertEqual(build.fmt_params(3.8), "3.8B")
        self.assertEqual(build.fmt_params(0.36), "360M")
        self.assertEqual(build.fmt_params(None), "size unknown")
        self.assertEqual(build.fmt_date(date(2025, 11, 8)), "8 Nov 2025")
        self.assertEqual(build.month_starts(date(2025, 11, 15), date(2026, 2, 1)), [date(2025, 12, 1), date(2026, 1, 1), date(2026, 2, 1)])

    def test_page_fills_every_placeholder_and_escapes_names(self):
        template = (build.ROOT / "site" / "index.template.html").read_text(encoding="utf-8")
        page = build.render_page(self.data, CFG, template)
        self.assertNotIn("{{", page)
        self.assertNotIn("<script>alert(1)</script>", page)  # neither in markup nor in the embedded JSON
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        embedded = page.split('id="gap-data">', 1)[1].split("</script>", 1)[0]
        self.assertEqual(json.loads(embedded)["as_of"], "2025-12-01")

    def test_readme_table_is_replaced_between_markers(self):
        with tempfile.TemporaryDirectory() as tmp:
            readme = Path(tmp) / "README.md"
            readme.write_text(f"intro\n{build.START}\nold\n{build.END}\noutro\n", encoding="utf-8")
            self.assertTrue(build.update_readme(self.data, readme))
            text = readme.read_text(encoding="utf-8")
            self.assertIn("Tiny 8B", text)
            self.assertNotIn("\nold\n", text)
            self.assertTrue(text.startswith("intro\n") and text.endswith("outro\n"))

    def test_log_replaces_rows_for_the_same_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "log.csv"
            build.write_log(self.data, log)
            build.write_log(self.data, log)
            lines = log.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 1 + 3)  # header + one row per class

    def test_too_few_models_is_refused(self):
        built, _ = models()
        with self.assertRaises(epoch.DataError):
            build.check_models(built)


if __name__ == "__main__":
    unittest.main()
