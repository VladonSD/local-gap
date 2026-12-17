"""The gap logic, checked on a handful of made-up models."""

import unittest
from datetime import date

from localgap.core import (
    Model,
    first_closed_at_or_above,
    fits,
    frontier_on,
    max_params_b,
    months,
    segment_on,
    smallest_fitting_tier,
    tier_segments,
)


def closed(name, released, score):
    return Model(name=name, org="Lab", released=date.fromisoformat(released), score=score, open_weights=False)


def opened(name, released, score, params_b):
    return Model(name=name, org="Lab", released=date.fromisoformat(released), score=score, open_weights=True, params_b=params_b)


MODELS = [
    closed("C-100", "2025-01-01", 100),
    closed("C-120", "2025-06-01", 120),
    closed("C-110-late", "2025-08-01", 110),  # a later, weaker closed model must not matter
    closed("C-140", "2026-01-01", 140),
    opened("small-a", "2025-03-01", 95, 8),
    opened("big-a", "2025-04-01", 105, 400),
    opened("small-b", "2025-09-01", 118, 30),
    opened("small-weaker", "2025-10-01", 110, 20),  # not a new best: no new segment
    opened("mystery", "2025-11-01", 130, None),  # size unknown
    opened("big-b", "2026-02-01", 150, 900),  # ahead of every closed model
]


class FitTests(unittest.TestCase):
    def test_memory_limit(self):
        # 32 GB, 15% kept free, 4.8 bits per weight -> 27.2 GB / 0.6 GB per billion
        self.assertAlmostEqual(max_params_b(32, 4.8, 0.15), 45.333, places=2)
        self.assertAlmostEqual(max_params_b(512, 4.8, 0.15), 725.33, places=1)

    def test_rejects_nonsense(self):
        with self.assertRaises(ValueError):
            max_params_b(0, 4.8, 0.15)
        with self.assertRaises(ValueError):
            max_params_b(32, 4.8, 1.0)

    def test_unknown_size_only_fits_any(self):
        mystery = MODELS[8]
        self.assertFalse(fits(mystery, 45.0))
        self.assertTrue(fits(mystery, None))

    def test_smallest_fitting_tier(self):
        limits = [("s", 45.0), ("m", 180.0), ("any", None)]
        self.assertEqual(smallest_fitting_tier(opened("x", "2025-01-01", 1, 30), limits), "s")
        self.assertEqual(smallest_fitting_tier(opened("x", "2025-01-01", 1, 120), limits), "m")
        self.assertEqual(smallest_fitting_tier(opened("x", "2025-01-01", 1, 900), limits), "any")


class MatchTests(unittest.TestCase):
    def test_first_closed_at_or_above_is_the_earliest_release(self):
        pool = [m for m in MODELS if not m.open_weights]
        self.assertEqual(first_closed_at_or_above(pool, 105).name, "C-120")
        self.assertEqual(first_closed_at_or_above(pool, 100).name, "C-100")
        self.assertIsNone(first_closed_at_or_above(pool, 141))

    def test_frontier_on_a_day(self):
        pool = [m for m in MODELS if not m.open_weights]
        self.assertEqual(frontier_on(pool, date(2025, 9, 1)).name, "C-120")
        self.assertEqual(frontier_on(pool, date(2026, 6, 1)).name, "C-140")
        self.assertIsNone(frontier_on(pool, date(2024, 1, 1)))


class SegmentTests(unittest.TestCase):
    def test_small_class_history(self):
        segs = tier_segments(MODELS, 45.0, date(2026, 6, 1))
        self.assertEqual([s.model.name for s in segs], ["small-a", "small-b"])
        self.assertEqual(segs[0].matched.name, "C-100")
        self.assertEqual(segs[1].matched.name, "C-120")

    def test_lag_counts_days_since_the_closed_match(self):
        segs = tier_segments(MODELS, 45.0, date(2026, 6, 1))
        seg = segment_on(segs, date(2025, 12, 1))
        self.assertEqual(seg.model.name, "small-b")
        # C-120 came out on 2025-06-01; 2025-12-01 is 183 days later
        self.assertEqual(seg.lag_days(date(2025, 12, 1)), 183)
        self.assertEqual(months(183), 6.0)

    def test_any_size_includes_unsized_and_large_models(self):
        segs = tier_segments(MODELS, None, date(2026, 6, 1))
        self.assertEqual([s.model.name for s in segs], ["small-a", "big-a", "small-b", "mystery", "big-b"])

    def test_open_model_ahead_of_all_closed_has_zero_lag(self):
        segs = tier_segments(MODELS, None, date(2026, 6, 1))
        lead = segs[-1]
        self.assertIsNone(lead.matched)
        self.assertEqual(lead.lag_days(date(2026, 6, 1)), 0)

    def test_lag_is_zero_until_closed_models_catch_up(self):
        models = [closed("C-late", "2025-05-01", 100), opened("o", "2025-01-01", 100, 10)]
        seg = tier_segments(models, 45.0, date(2025, 12, 31))[0]
        self.assertEqual(seg.lag_days(date(2025, 3, 1)), 0)
        self.assertEqual(seg.lag_days(date(2025, 5, 11)), 10)

    def test_future_releases_are_ignored(self):
        segs = tier_segments(MODELS, 45.0, date(2025, 6, 1))
        self.assertEqual([s.model.name for s in segs], ["small-a"])

    def test_no_segment_before_first_release(self):
        segs = tier_segments(MODELS, 45.0, date(2026, 6, 1))
        self.assertIsNone(segment_on(segs, date(2025, 1, 15)))

    def test_two_records_on_one_day_keep_the_higher(self):
        models = [closed("C", "2024-01-01", 200), opened("a", "2025-01-01", 90, 10), opened("b", "2025-01-01", 95, 12)]
        segs = tier_segments(models, 45.0, date(2025, 12, 31))
        self.assertEqual([s.model.name for s in segs], ["b"])


if __name__ == "__main__":
    unittest.main()
