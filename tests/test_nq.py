"""NQ : tick, frais, roll. Pas de backtest."""

import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.core import contract_on, money_6e, money_mnq, money_nq, simulate  # noqa: E402
from engine.journal import update_journal  # noqa: E402
from engine.nq import (  # noqa: E402
    build_nq_plans,
    build_nq_rolls,
    load_nq_config,
    public_book,
    third_friday,
)

PARIS = __import__("zoneinfo").ZoneInfo("Europe/Paris")
TICK = 0.25


class MoneyTests(unittest.TestCase):
    def test_nq_round_trip_is_three_dollars(self):
        self.assertEqual(money_nq(10, 1.5), 47.0)
        self.assertEqual(money_nq(-10, 1.5), -53.0)
        self.assertEqual(money_nq(0, 1.5), -3.0)
        self.assertEqual(money_nq(1, 1.5), 2.0)

    def test_mnq_round_trip_is_one_dollar_twenty(self):
        self.assertEqual(money_mnq(10, 0.6), 3.8)
        self.assertEqual(money_mnq(-10, 0.6), -6.2)
        self.assertEqual(money_mnq(0, 0.6), -1.2)
        self.assertEqual(money_mnq(4, 0.6), 0.8)

    def test_six_e_money_is_unchanged(self):
        self.assertEqual(money_6e(10, 1.5), 59.5)
        self.assertNotEqual(money_nq(10, 1.5), money_6e(10, 1.5))


class RollTests(unittest.TestCase):
    def test_december_2026_rolls_on_the_monday_before_expiry(self):
        self.assertEqual(third_friday(2026, 12), date(2026, 12, 18))
        rolls = build_nq_rolls()
        dec = next(item for item in rolls if item["last_trade"] == date(2026, 12, 18))
        self.assertEqual(dec["date"], date(2026, 12, 14))
        self.assertEqual(dec["from"], "NQZ26")
        self.assertEqual(dec["to"], "NQH27")
        self.assertEqual(contract_on(date(2026, 12, 10), rolls), "NQZ26")
        self.assertEqual(contract_on(date(2026, 12, 14), rolls), "NQH27")


class BookTests(unittest.TestCase):
    def test_stop_floor_is_the_documented_scale_not_a_search(self):
        cfg = load_nq_config()
        self.assertEqual(cfg["min_stop_ticks"], 272)
        self.assertEqual(cfg["min_stop_scale"]["ticks"], 272)
        self.assertEqual(cfg["max_stop_ticks"], 1360)
        self.assertFalse(cfg["asian_enabled"])
        self.assertFalse(cfg["apply_news_blackout"])
        self.assertEqual(cfg["commission_6e"], 1.5)
        self.assertEqual(cfg["commission_m6e"], 0.6)
        self.assertIn("aucun backtest", cfg["min_stop_scale"]["rule"])

    def test_plans_use_erwan_only(self):
        cfg = load_nq_config()
        cfg["min_stop_ticks"] = 20
        cfg["max_stop_ticks"] = 100
        cfg["max_target_ticks"] = 120
        cfg["min_va_ticks"] = 12
        cfg["profile_bin_ticks"] = 4
        cfg["tpo_row_ticks"] = 4
        cfg["confluence_ticks"] = 10
        cfg["breakout_ticks"] = 4
        cfg["min_rr"] = 0.3
        raw = _session(date(2026, 12, 9)) + _session(date(2026, 12, 10))
        plans, _sessions, _rolls = build_nq_plans(raw, cfg)
        self.assertTrue(plans)
        plan = plans[-1]
        self.assertEqual(plan["mode"], "rotation")
        self.assertTrue(plan["orders"])
        self.assertTrue(all(order.get("family") != "asie" for order in plan["orders"]))
        self.assertTrue(all(order.get("role") == "principale" for order in plan["orders"]))
        self.assertLessEqual(len(plan["orders"]), 3)

    def test_conservative_stop_beats_target_and_charges_three_dollars(self):
        cfg = load_nq_config()
        cfg["through_ticks"] = 1
        cfg["stop_slippage_ticks"] = 1
        order = {
            "id": "val-1",
            "setup": "val",
            "label": "VAL veille",
            "preplace": True,
            "conditional": False,
            "dir": 1,
            "entry": 1000,
            "sl": 980,
            "tp": 1040,
            "level": 999,
        }
        start = int(datetime(2026, 12, 10, 10, 0, tzinfo=PARIS).timestamp())
        window = (start, start + 4 * 3600)
        bars = [{
            "t": start + 300,
            "o": 1010, "h": 1050, "l": 970, "c": 1000, "v": 10,
        }]
        trades, _states, _open = simulate([order], bars, cfg, "conservative", window, [], True)
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["reason"], "stop")
        self.assertEqual(trades[0]["exit"], 979)
        self.assertEqual(trades[0]["net_usd_6e"], money_nq(979 - 1000, 1.5))
        self.assertEqual(trades[0]["net_usd_m6e"], money_mnq(979 - 1000, 0.6))


class MorningPriceTests(unittest.TestCase):
    def test_eight_oclock_price_flips_rotation_into_a_sell(self):
        cfg = load_nq_config()
        cfg["min_stop_ticks"] = 20
        cfg["max_stop_ticks"] = 100
        cfg["max_target_ticks"] = 120
        cfg["min_va_ticks"] = 12
        cfg["profile_bin_ticks"] = 4
        cfg["tpo_row_ticks"] = 4
        cfg["confluence_ticks"] = 10
        cfg["breakout_ticks"] = 4
        cfg["min_rr"] = 0.3
        raw = _priced_day(date(2026, 12, 15), 21000.0) + _open_then_drive(date(2026, 12, 16), 21000.0, 19000.0)
        night = datetime(2026, 12, 16, 1, 30, tzinfo=PARIS)
        morning = datetime(2026, 12, 16, 8, 30, tzinfo=PARIS)
        early, _sessions, _rolls = build_nq_plans(raw, cfg, now=night)
        late, _sessions, _rolls = build_nq_plans(raw, cfg, now=morning)
        before = next(item for item in early if item["date"] == "2026-12-16")
        after = next(item for item in late if item["date"] == "2026-12-16")
        self.assertEqual(before["mode"], "rotation")
        self.assertIsNone(before["trend_rule"])
        self.assertIn(after["mode"], ("desequilibre", "indefini"))
        self.assertEqual(after["trend_rule"]["direction"], "VENTE")
        self.assertIn("08:00", after["text"])

    def test_public_book_keeps_nq_dollars_off_the_6e_keys(self):
        cfg = load_nq_config()
        cfg["paper_start"] = "2026-12-16"
        cfg["asian_enabled"] = False
        now = datetime(2026, 12, 16, 8, 30, tzinfo=PARIS)
        plan = {
            "date": "2026-12-16", "mode": "desequilibre",
            "text": "Cours de 08:00 hors value area.",
            "orders": [],
            "trend_rule": {
                "id": "trend-rule", "setup": "lvn", "label": "Retest LVN",
                "direction": "ACHAT", "trend": True, "replay": True, "preplace": False,
                "family": "tendance",
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            journal = update_journal(
                {"plans": [plan]}, [], cfg, now=now,
                daily_dir=root / "daily", journal_path=root / "journal.json",
            )
            book = public_book(journal, cfg)
        self.assertNotIn("usd_6e", book["cumulative"])
        self.assertNotIn("usd_m6e", book["cumulative"])
        self.assertIn("usd_nq", book["cumulative"])
        day = next(item for item in book["days"] if item["date"] == "2026-12-16")
        self.assertEqual(day["day_type"], "desequilibre")
        self.assertTrue(day.get("frozen_at"))
        self.assertNotIn("usd_6e", day["daily"])
        self.assertNotIn("usd_6e", day["cumulative"])
        blob = json.dumps(book)
        self.assertNotIn("usd_6e", blob)
        self.assertNotIn("usd_m6e", blob)


def _priced_day(day, price):
    return _span(day, 0, 16 * 60, price)


def _open_then_drive(day, inside, outside):
    # Minuit dans la veille, puis le cours part sous la value area avant 08:00.
    return _span(day, 0, 60, inside) + _span(day, 60, 8 * 60, outside)


def _span(day, start_min, end_min, price):
    bars = []
    start = datetime(day.year, day.month, day.day, 0, 0, tzinfo=PARIS)
    for minute in range(start_min, end_min, 5):
        stamp = int((start + timedelta(minutes=minute)).timestamp())
        bars.append({
            "t": stamp, "o": price, "h": price + 1, "l": price - 1, "c": price, "v": 400,
        })
    return bars


def _session(day):
    bars = []
    start = datetime(day.year, day.month, day.day, 8, 0, tzinfo=PARIS)
    base = 21000.0
    for i in range(36):
        stamp = int((start + timedelta(minutes=5 * i)).timestamp())
        if 12 <= i <= 17:
            low, high = base + 20, base + 28
        else:
            low, high = base - 8, base + 8
        mid = (low + high) / 2
        bars.append({"t": stamp, "o": mid, "h": high, "l": low, "c": mid, "v": 500})
    return bars


if __name__ == "__main__":
    unittest.main()
