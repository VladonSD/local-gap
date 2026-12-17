import csv
import json
import unittest
from importlib.util import find_spec

from localgap.cloud import extract
from localgap.videos import index, OUT


class Reports(unittest.TestCase):
    def test_transcript_only(self):
        meta = dict(title="OCR", author="Demo")
        self.assertIsNone(index("x", meta, "today", scraped={"markdown": "invoice" * 600}))
        hit = index("x", meta, "today", scraped={"markdown": "invoice\n## Transcript\n" + "mac mini " * 80})
        self.assertEqual(hit["topics"], {"Mac mini": None})
        self.assertNotIn("markdown", hit)

    def test_timed_matches(self):
        hit = index("x", dict(title="t", author="a"), "today",
                    timed={"lines": [(0, "hello " * 100), (17.2, "PDF"), (25, "PDF")]})
        self.assertEqual(hit["topics"], {"Documents": 17})

    def test_cases(self):
        with (OUT.parent / "office.csv").open() as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(set((r["setup"], r["case"]) for r in rows)), 1760)
        self.assertEqual(len(set(r["case"] for r in rows)), 80)
        self.assertEqual(sum(r["outcome"] == "pass" and r["task"] == "documents" for r in rows), 431)

    def test_sources(self):
        videos = json.loads(OUT.read_text())
        ids = {v["id"] for v in videos}
        self.assertEqual(len(ids), len(videos))
        with (OUT.parent / "speed.csv").open() as f:
            for row in csv.DictReader(f):
                self.assertIn(row["video"], ids)
                self.assertGreater(float(row["tokens_per_second"]), 0)
                self.assertGreater(int(row["second"]), 0)

    @unittest.skipUnless(find_spec("bs4"), "optional HTML parser")
    def test_exact_route(self):
        html = """<table><tr><th>Provider</th><th>Throughput</th></tr>
        <tr><th>OpenAI Only accounts</th><td>300 tok/s</td></tr>
        <tr><th>OpenAI</th><td>43 tok/s</td></tr></table>"""
        self.assertEqual(extract(html, "OpenAI"), 43)
        with self.assertRaises(ValueError):
            extract(html, "Open")
