"""NQ : tick, frais, roll. Pas de backtest."""

import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.core import contract_on, money_6e, money_mnq, money_nq, simulate, structural_stop  # noqa: E402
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
    def test_stop_is_eighty_ticks_and_never_wider(self):
        cfg = load_nq_config()
        floor = int(cfg["min_stop_ticks"])
        cap = int(cfg["max_stop_ticks"])
        scale = cfg["min_stop_scale"]
        self.assertEqual(floor, 80)
        self.assertEqual(cap, 80)
        self.assertLessEqual(cap, 80)
        self.assertEqual(scale["ticks"], 80)
        self.assertEqual(scale["points"], 20)
        self.assertEqual(scale["usd_nq"], 400)
        self.assertEqual(scale["usd_mnq"], 40)
        self.assertEqual(money_nq(-80, 0), -400.0)
        self.assertEqual(money_mnq(-80, 0), -40.0)
        self.assertIn("aucun backtest", scale["rule"])
        self.assertIn("80", scale["rule"])
        self.assertFalse(cfg["asian_enabled"])
        self.assertFalse(cfg["apply_news_blackout"])
        self.assertEqual(cfg["commission_6e"], 1.5)
        self.assertEqual(cfg["commission_m6e"], 0.6)
        six = json.loads((Path(__file__).resolve().parents[1] / "config.json").read_text())
        self.assertEqual(six["min_stop_ticks"], 20)
        self.assertEqual(six["max_stop_ticks"], 100)
        # Plus court que le plancher : élargi à 80, comme le 6E élargit à 20.
        tight = structural_stop(
            [{"p": 990, "lo": 980, "hi": 995}],
            1000, 1, 1001, floor, cap,
        )
        self.assertIsNotNone(tight)
        self.assertEqual(1001 - tight["sl"], 80)
        self.assertTrue(tight["widened"])
        # Déjà à 80 ticks : conservé.
        exact = structural_stop(
            [{"p": 960, "lo": 922, "hi": 999}],
            1000, 1, 1001, floor, cap,
        )
        self.assertEqual(1001 - exact["sl"], 80)
        self.assertFalse(exact["widened"])
        # Plus long que le plafond : refusé, le stop ne dépasse pas 80.
        wide = structural_stop(
            [{"p": 800, "lo": 790, "hi": 810}],
            1000, 1, 1001, floor, cap,
        )
        self.assertIsNone(wide)
        missing = structural_stop([], 1000, 1, 1001, floor, cap)
        self.assertEqual(1001 - missing["sl"], 80)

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
        self.assertEqual(book["min_stop_ticks"], 80)
        self.assertEqual(book["max_stop_ticks"], 80)
        self.assertEqual(book["min_stop_usd_mnq"], 40)
        self.assertEqual(book["min_stop_usd_nq"], 400)
        self.assertTrue(book["separate_from_6e"])
        self.assertTrue(book["no_backtest"])
        self.assertNotIn("usd_nq", book)  # le cumul est sous book["cumulative"], pas à la racine du 6E
        self.assertIn("usd_nq", book["cumulative"])
        self.assertIn("usd_mnq", book["cumulative"])


class SettledBookTests(unittest.TestCase):
    def test_published_stop_is_eighty_and_december_17_stays(self):
        root = Path(__file__).resolve().parents[1]
        journal = json.loads((root / "data" / "journal.json").read_text(encoding="utf-8"))
        nq = journal["nq"]
        self.assertEqual(nq["min_stop_ticks"], 80)
        self.assertEqual(nq["max_stop_ticks"], 80)
        self.assertEqual(nq["min_stop_points"], 20)
        self.assertEqual(nq["min_stop_usd_nq"], 400)
        self.assertEqual(nq["min_stop_usd_mnq"], 40)
        self.assertTrue(nq["separate_from_6e"])
        self.assertTrue(nq["no_backtest"])
        self.assertNotIn("usd_nq", journal["cumulative"])
        self.assertNotIn("usd_mnq", journal["cumulative"])
        day = next(item for item in nq["days"] if item["date"] == "2026-12-17")
        self.assertEqual(day["phase"], "regle")
        self.assertTrue(day["orders_frozen"])
        self.assertEqual(day["daily"]["ticks"], 277)
        self.assertEqual(day["daily"]["usd_nq"], 1382.0)
        self.assertEqual(day["daily"]["usd_mnq"], 137.3)
        result = day["results"][0]
        self.assertEqual(result["state"], "objectif")
        self.assertEqual(result["ticks"], 277)
        self.assertEqual(result["entry"], 26957.25)
        self.assertEqual(result["exit"], 27026.5)
        self.assertEqual(result["sl"], 26889.25)
        self.assertEqual(result["tp"], 27026.5)
        self.assertEqual(result["usd_nq"], 1382.0)
        self.assertEqual(result["usd_mnq"], 137.3)
        self.assertEqual(nq["cumulative"]["usd_nq"], 1382.0)
        self.assertEqual(nq["cumulative"]["usd_mnq"], 137.3)
        snapshot = json.loads((root / "data" / "nq.json").read_text(encoding="utf-8"))
        self.assertEqual(snapshot["min_stop"]["ticks"], 80)
        self.assertEqual(snapshot["min_stop"]["usd_mnq"], 40)
        self.assertEqual(snapshot["min_stop"]["usd_nq"], 400)
        self.assertTrue(snapshot["no_backtest"])
        self.assertTrue(snapshot["separate_from_6e"])

    def test_locked_session_is_not_resimulated_when_the_stop_changes(self):
        cfg = load_nq_config()
        cfg["paper_start"] = "2026-12-17"
        result = {
            "id": "lvn-old",
            "setup": "lvn",
            "label": "Retest LVN",
            "family": "tendance",
            "role": "principale",
            "attempt": 1,
            "direction": "ACHAT",
            "filled": True,
            "state": "objectif",
            "ticks": 277,
            "usd_6e": 1382.0,
            "usd_m6e": 137.3,
            "entry": 26957.25,
            "exit": 27026.5,
            "sl": 26889.25,
            "tp": 27026.5,
        }
        doc = {
            "date": "2026-12-17",
            "paper": True,
            "fill": "conservative",
            "day_type": "indefini",
            "day_type_label": "Indéfini",
            "reason": "déjà réglé",
            "reasons": [],
            "no_trade": False,
            "orders_frozen": True,
            "frozen_at": "2026-12-17T04:10:06+01:00",
            "orders": [{
                "id": "trend-rule", "setup": "lvn", "label": "Retest LVN",
                "direction": "ACHAT", "trend": True, "replay": True,
                "preplace": False, "family": "tendance", "role": "principale",
            }],
            "results": [result],
            "results_locked": True,
            "settled_at": "2026-12-17T18:00:00+01:00",
            "daily": {
                "ticks": 277, "usd_6e": 1382.0, "usd_m6e": 137.3,
                "n_orders": 1, "n_filled": 1,
            },
            "window": {
                "start": "2026-12-17T10:00:00+01:00",
                "end": "2026-12-17T17:30:00+01:00",
            },
            "phase": "regle",
        }
        now = datetime(2026, 12, 18, 8, 0, tzinfo=PARIS)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            daily = root / "daily"
            daily.mkdir()
            (daily / "2026-12-17.json").write_text(
                json.dumps(doc), encoding="utf-8",
            )
            update_journal(
                {"plans": [{
                    "date": "2026-12-17", "mode": "rotation", "text": "nouveau",
                    "orders": [{
                        "id": "val-9", "setup": "val", "label": "VAL",
                        "direction": "VENTE", "entry": 1, "sl": 2, "tp": 3,
                        "family": "rotation", "role": "principale",
                    }],
                }]},
                [],
                cfg,
                now=now,
                daily_dir=daily,
                journal_path=root / "journal.json",
            )
            saved = json.loads((daily / "2026-12-17.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["results"], [result])
        self.assertEqual(saved["orders"][0]["id"], "trend-rule")
        self.assertEqual(saved["daily"]["usd_6e"], 1382.0)
        self.assertEqual(saved["daily"]["usd_m6e"], 137.3)
        self.assertTrue(saved["results_locked"])
        self.assertEqual(saved["frozen_at"], doc["frozen_at"])

    def test_pages_show_mnq_dollars_only(self):
        root = Path(__file__).resolve().parents[1]
        html = (root / "index.html").read_text(encoding="utf-8")
        app = (root / "app.js").read_text(encoding="utf-8")
        self.assertIn(">MNQ<", html)
        self.assertNotIn(">NQ<", html)
        self.assertNotIn("tick 0,25 = 5 $", html)
        self.assertIn("tick 0,25 = 0,50 $", html)
        self.assertNotIn("usd_nq", app)
        self.assertNotIn(">Cumul NQ<", app)
        self.assertNotIn(">JOURNAL NQ<", app)
        self.assertNotIn(">NQ PAPIER<", app)
        self.assertIn(">Cumul MNQ<", app)
        self.assertIn(">JOURNAL MNQ<", app)
        self.assertIn(">MNQ PAPIER<", app)
        self.assertNotIn("272", app)
        self.assertNotIn("1360", app)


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
