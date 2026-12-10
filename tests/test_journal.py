"""Journal papier : gel avant la fenêtre, règlement conservateur, 10 déc. sans trade."""

import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.core import load_config  # noqa: E402
from engine.journal import paper_block, update_journal  # noqa: E402
from engine.core import build_rolls  # noqa: E402

PARIS = "Europe/Paris"


def _cfg():
    cfg = load_config()
    cfg["paper_start"] = "2026-12-10"
    cfg["trading_window"] = {"start": "09:00", "end": "11:00"}
    cfg["profile_session"] = {"start": "08:00", "end": "12:00"}
    return cfg


class RollFreezeTests(unittest.TestCase):
    def test_roll_day_keeps_the_asian_order(self):
        cfg = _cfg()
        cfg["trading_window"] = {"start": "10:00", "end": "17:30"}
        # 14 déc. 2026 08:30 Paris, avant 10:00, après la fin du profil asiatique.
        now = datetime(2026, 12, 14, 7, 30, tzinfo=timezone.utc)
        order = {
            "id": "asian_val-1", "setup": "asian_val", "label": "VAL asiatique",
            "direction": "ACHAT", "entry": 1.08, "sl": 1.07, "tp": 1.09,
            "preplace": True, "family": "asie", "role": "secondaire",
            "role_label": "Stratégie secondaire",
        }
        plan = {
            "date": "2026-12-14", "mode": "roll",
            "text": "Roll 6EH27 → 6EM27. Stratégie secondaire : 1 ordre(s) VAH/VAL asiatique(s) du jour.",
            "orders": [order],
            "trend_rule": {
                "id": "trend-rule", "setup": "lvn", "label": "Retest LVN",
                "direction": "ACHAT", "trend": True, "replay": True, "preplace": False,
            },
        }
        bars = [{"t": int(datetime(2026, 12, 14, 7, 5, tzinfo=timezone.utc).timestamp()),
                 "o": 1.08, "h": 1.081, "l": 1.079, "c": 1.08, "v": 10}]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            update_journal(
                {"plans": [plan]}, bars, cfg, now=now,
                daily_dir=root / "daily", journal_path=root / "journal.json",
            )
            saved = json.loads((root / "daily" / "2026-12-14.json").read_text())
            self.assertFalse(saved["no_trade"])
            self.assertEqual(len(saved["orders"]), 1)
            self.assertEqual(saved["orders"][0]["setup"], "asian_val")
            self.assertFalse(any(item.get("setup") == "lvn" for item in saved["orders"]))
            self.assertFalse(saved["results_locked"])

    def test_already_frozen_empty_roll_is_not_rewritten(self):
        cfg = _cfg()
        cfg["trading_window"] = {"start": "10:00", "end": "17:30"}
        now = datetime(2026, 12, 10, 15, 5, tzinfo=timezone.utc)  # 16:05 Paris, séance en cours
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            daily = root / "daily"
            daily.mkdir()
            frozen = {
                "date": "2026-12-10", "no_trade": True, "orders_frozen": True, "orders": [],
                "day_type": "roll", "reason": "Roll, ordre asiatique non enregistré.",
                "results_locked": True, "results": [], "frozen_at": "2026-12-10T08:56:12+01:00",
                "daily": {"ticks": 0, "usd_6e": 0.0, "usd_m6e": 0.0, "n_orders": 0, "n_filled": 0},
            }
            (daily / "2026-12-10.json").write_text(json.dumps(frozen), encoding="utf-8")
            plan = {
                "date": "2026-12-10", "mode": "roll", "text": "ne doit pas remplacer",
                "orders": [{
                    "id": "asian_val-1", "setup": "asian_val", "label": "VAL asiatique",
                    "direction": "ACHAT", "entry": 1.08, "sl": 1.07, "tp": 1.09,
                    "preplace": True, "family": "asie",
                }],
            }
            update_journal(
                {"plans": [plan]}, [], cfg, now=now,
                daily_dir=daily, journal_path=root / "journal.json",
            )
            again = json.loads((daily / "2026-12-10.json").read_text())
            self.assertEqual(again["orders"], [])
            self.assertTrue(again["no_trade"])
            self.assertEqual(again["frozen_at"], "2026-12-10T08:56:12+01:00")


class CalendarBlockTests(unittest.TestCase):
    def test_news_and_roll_do_not_block_the_session(self):
        block = paper_block(__import__("datetime").date(2026, 12, 10), build_rolls())
        self.assertIsNone(block)
        closed = paper_block(__import__("datetime").date(2026, 12, 25), build_rolls())
        self.assertEqual(closed["day_type"], "ferme")
        self.assertIn("fermé", closed["reason"].lower())


class JournalTests(unittest.TestCase):
    def test_stale_no_trade_before_the_open_is_dropped(self):
        cfg = _cfg()
        now = datetime(2026, 12, 9, 19, 15, tzinfo=timezone.utc)  # 20:15 Paris
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            daily = root / "daily"
            daily.mkdir()
            stale = {
                "date": "2026-12-10", "no_trade": True, "orders_frozen": True, "orders": [],
                "day_type": "roll+news", "reason": "Pas de trade : CPI.", "results_locked": True,
            }
            (daily / "2026-12-10.json").write_text(json.dumps(stale), encoding="utf-8")
            journal = update_journal(
                {"plans": []}, [], cfg, now=now,
                daily_dir=daily, journal_path=root / "journal.json",
            )
            self.assertFalse((daily / "2026-12-10.json").exists())
            self.assertFalse(any(day["date"] == "2026-12-10" for day in journal["days"]))
            closed = next(day for day in journal["days"] if day["date"] == "2026-12-25")
            self.assertTrue(closed["no_trade"])
            self.assertEqual(journal["rules_change"]["date"], "2026-12-10")
            self.assertIn("stratégie principale", journal["rules_change"]["note"].lower())
            self.assertIn("3", journal["rules_change"]["note"])
            self.assertIn("news", journal["rules_change"]["note"].lower())

    def test_orders_freeze_before_the_window_and_do_not_change(self):
        cfg = _cfg()
        # 11 déc. 2026 08:30 Paris = 07:30 UTC : profil asiatique clos, avant 09:00.
        now = datetime(2026, 12, 11, 7, 30, tzinfo=timezone.utc)
        order = {
            "id": "val-1", "setup": "val", "label": "VAL veille", "direction": "ACHAT",
            "entry": 1.10, "sl": 1.0996, "tp": 1.1010, "level": 1.09995,
            "preplace": True, "conditional": False, "rr": 1.5, "risk_ticks": 8,
        }
        plan = {"date": "2026-12-11", "mode": "rotation", "text": "Rotation.", "orders": [order]}
        # Barre d'ouverture 08:05 Paris.
        bars = [{"t": int(datetime(2026, 12, 11, 7, 5, tzinfo=timezone.utc).timestamp()),
                 "o": 1.10, "h": 1.1002, "l": 1.0998, "c": 1.10, "v": 10}]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            update_journal({"plans": [plan]}, bars, cfg, now=now, daily_dir=root / "daily", journal_path=root / "journal.json")
            saved = json.loads((root / "daily" / "2026-12-11.json").read_text())
            self.assertEqual(saved["phase"], "fige")
            self.assertEqual(saved["orders"][0]["entry"], 1.10)
            self.assertFalse(saved["results_locked"])
            other = dict(order)
            other["entry"] = 9.99
            update_journal(
                {"plans": [{"date": "2026-12-11", "mode": "rotation", "text": "Rotation.", "orders": [other]}]},
                bars, cfg, now=now, daily_dir=root / "daily", journal_path=root / "journal.json",
            )
            again = json.loads((root / "daily" / "2026-12-11.json").read_text())
            self.assertEqual(again["orders"][0]["entry"], 1.10)
            self.assertEqual(again["frozen_at"], saved["frozen_at"])

    def test_missed_freeze_does_not_invent_orders(self):
        cfg = _cfg()
        now = datetime(2026, 12, 11, 9, 30, tzinfo=timezone.utc)  # 10:30 Paris, fenêtre ouverte
        plan = {"date": "2026-12-11", "mode": "rotation", "text": "Rotation.", "orders": [
            {"id": "val-1", "setup": "val", "label": "VAL", "direction": "ACHAT",
             "entry": 1.1, "sl": 1.09, "tp": 1.12, "preplace": True}
        ]}
        bars = [{"t": int(datetime(2026, 12, 11, 8, 5, tzinfo=timezone.utc).timestamp()),
                 "o": 1.1, "h": 1.11, "l": 1.09, "c": 1.1, "v": 10}]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            update_journal({"plans": [plan]}, bars, cfg, now=now, daily_dir=root / "daily", journal_path=root / "journal.json")
            saved = json.loads((root / "daily" / "2026-12-11.json").read_text())
            self.assertTrue(saved["no_trade"])
            self.assertEqual(saved["orders"], [])
            self.assertIn("gel_manque", saved["reasons"])

    def test_end_of_day_conservative_result_and_cumulative(self):
        cfg = _cfg()
        cfg["through_ticks"] = 1
        cfg["stop_slippage_ticks"] = 1
        cfg["commission_6e"] = 2.5
        cfg["commission_m6e"] = 0.6
        # Fenêtre 09:00–11:00 Paris = 08:00–10:00 UTC.
        freeze_now = datetime(2026, 12, 11, 7, 30, tzinfo=timezone.utc)
        order = {
            "id": "val-1", "setup": "val", "label": "VAL veille", "direction": "ACHAT",
            "entry": 1.10000, "sl": 1.09960, "tp": 1.10100, "level": 1.09995,
            "preplace": True, "conditional": False,
        }
        plan = {"date": "2026-12-11", "mode": "rotation", "text": "Rotation.", "orders": [order]}
        # 09:05 Paris : le prix traverse l'entrée (1.09995 = entry - 1 tick) et va à l'objectif.
        # entry 1.10000 = 22000 ticks, through means low <= 21999 = 1.09995, tp 1.10100 = 22020.
        bars = [
            {"t": int(datetime(2026, 12, 11, 7, 5, tzinfo=timezone.utc).timestamp()),
             "o": 1.1004, "h": 1.1005, "l": 1.1002, "c": 1.1004, "v": 20},
            {"t": int(datetime(2026, 12, 11, 8, 5, tzinfo=timezone.utc).timestamp()),
             "o": 1.1004, "h": 1.1012, "l": 1.09990, "c": 1.1010, "v": 50},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            update_journal({"plans": [plan]}, bars, cfg, now=freeze_now, daily_dir=root / "daily", journal_path=root / "journal.json")
            mid = json.loads((root / "daily" / "2026-12-11.json").read_text())
            self.assertEqual(mid["phase"], "fige")
            self.assertFalse(mid["results_locked"])
            settle_now = datetime(2026, 12, 11, 10, 30, tzinfo=timezone.utc)  # 11:30 Paris
            journal = update_journal({"plans": [plan]}, bars, cfg, now=settle_now, daily_dir=root / "daily", journal_path=root / "journal.json")
            saved = json.loads((root / "daily" / "2026-12-11.json").read_text())
            self.assertTrue(saved["results_locked"])
            self.assertEqual(saved["phase"], "regle")
            self.assertTrue(saved["results"][0]["filled"])
            self.assertEqual(saved["results"][0]["state"], "objectif")
            self.assertGreater(saved["results"][0]["ticks"], 0)
            self.assertEqual(saved["daily"]["n_filled"], 1)
            self.assertEqual(saved["orders"][0]["entry"], 1.1)
            row = next(day for day in journal["days"] if day["date"] == "2026-12-11")
            self.assertEqual(row["cumulative"]["usd_6e"], row["daily"]["usd_6e"])
            self.assertTrue(journal["separate_from_backtest"])
            self.assertIn("rules_change", journal)
            self.assertEqual(journal["rules_change"]["date"], "2026-12-10")
            # Un gel déjà écrit garde sa fenêtre même si la config change.
            cfg["trading_window"] = {"start": "10:00", "end": "16:00"}
            update_journal({"plans": [plan]}, bars, cfg, now=settle_now, daily_dir=root / "daily", journal_path=root / "journal.json")
            kept = json.loads((root / "daily" / "2026-12-11.json").read_text())
            self.assertTrue(kept["window"]["start"].endswith("09:00:00+01:00") or "09:00:00" in kept["window"]["start"])
            self.assertEqual(kept["orders"][0]["entry"], 1.1)


if __name__ == "__main__":
    unittest.main()
