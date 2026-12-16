"""Journal papier : gel avant la fenêtre, règlement conservateur, 10 déc. sans trade."""

import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.core import (  # noqa: E402
    analyze_session,
    build_forward_plan,
    build_rolls,
    group_sessions,
    ingest,
    load_config,
)
from engine.journal import paper_block, update_journal  # noqa: E402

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


class AdvanceFreezeTests(unittest.TestCase):
    def test_early_morning_freezes_and_keeps_the_asian_condition(self):
        cfg = _cfg()
        cfg["trading_window"] = {"start": "10:00", "end": "17:30"}
        # 16 déc. 2026 02:00 Paris : la séance asiatique n'est pas finie.
        now = datetime(2026, 12, 16, 1, 0, tzinfo=timezone.utc)
        order = {
            "id": "val-1", "setup": "val", "label": "VAL veille", "direction": "ACHAT",
            "entry": 1.10, "sl": 1.099, "tp": 1.102, "level": 1.09995,
            "preplace": True, "conditional": False, "family": "rotation",
        }
        plan = {"date": "2026-12-16", "mode": "rotation", "text": "Rotation.", "orders": [order]}
        bars = [{"t": int(datetime(2026, 12, 16, 0, 5, tzinfo=timezone.utc).timestamp()),
                 "o": 1.10, "h": 1.101, "l": 1.099, "c": 1.10, "v": 10}]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            update_journal(
                {"plans": [plan]}, bars, cfg, now=now,
                daily_dir=root / "daily", journal_path=root / "journal.json",
            )
            saved = json.loads((root / "daily" / "2026-12-16.json").read_text())
            self.assertTrue(saved["orders_frozen"])
            self.assertFalse(saved["no_trade"])
            self.assertEqual(saved["orders"][0]["entry"], 1.10)
            self.assertTrue(any(item.get("id") == "asian-rule" for item in saved["orders"]))
            late = datetime(2026, 12, 16, 9, 30, tzinfo=timezone.utc)  # 10:30 Paris
            invented = {
                "id": "asian_val-9", "setup": "asian_val", "label": "VAL asiatique",
                "direction": "ACHAT", "entry": 1.2, "sl": 1.1, "tp": 1.3,
                "preplace": True, "family": "asie",
            }
            update_journal(
                {"plans": [{"date": "2026-12-16", "mode": "rotation", "text": "trop tard", "orders": [order, invented]}]},
                bars, cfg, now=late, daily_dir=root / "daily", journal_path=root / "journal.json",
            )
            again = json.loads((root / "daily" / "2026-12-16.json").read_text())
            self.assertEqual(again["orders"][0]["entry"], 1.10)
            self.assertEqual(again["frozen_at"], saved["frozen_at"])
            self.assertTrue(any(item.get("id") == "asian-rule" for item in again["orders"]))
            self.assertFalse(any(item.get("entry") == 1.2 for item in again["orders"]))

    def test_morning_run_can_materialize_asian_prices(self):
        cfg = _cfg()
        cfg["trading_window"] = {"start": "10:00", "end": "17:30"}
        early = datetime(2026, 12, 16, 1, 0, tzinfo=timezone.utc)
        order = {
            "id": "val-1", "setup": "val", "label": "VAL veille", "direction": "ACHAT",
            "entry": 1.10, "sl": 1.099, "tp": 1.102, "preplace": True, "family": "rotation",
        }
        asian = {
            "id": "asian_val-1", "setup": "asian_val", "label": "VAL asiatique",
            "direction": "ACHAT", "entry": 1.08, "sl": 1.07, "tp": 1.09,
            "preplace": True, "family": "asie", "role": "secondaire",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            update_journal(
                {"plans": [{"date": "2026-12-16", "mode": "rotation", "text": "Rotation.", "orders": [order]}]},
                [], cfg, now=early, daily_dir=root / "daily", journal_path=root / "journal.json",
            )
            # 08:30 Paris : le profil asiatique est connu, la fenêtre non.
            morning = datetime(2026, 12, 16, 7, 30, tzinfo=timezone.utc)
            update_journal(
                {"plans": [{"date": "2026-12-16", "mode": "rotation", "text": "Rotation.", "orders": [order, asian]}]},
                [], cfg, now=morning, daily_dir=root / "daily", journal_path=root / "journal.json",
            )
            saved = json.loads((root / "daily" / "2026-12-16.json").read_text())
            self.assertTrue(any(item.get("setup") == "asian_val" and item.get("entry") == 1.08 for item in saved["orders"]))
            self.assertFalse(any(item.get("id") == "asian-rule" for item in saved["orders"]))
            self.assertTrue(any(item.get("id") == "val-1" and item.get("entry") == 1.10 for item in saved["orders"]))
            # Avant 10:00, un nouveau passage peut encore préciser le prix asiatique.
            # Le prix du livre principal, déjà définitif, ne bouge pas.
            asian["entry"] = 9.99
            update_journal(
                {"plans": [{"date": "2026-12-16", "mode": "rotation", "text": "Rotation.", "orders": [order, asian]}]},
                [], cfg, now=morning, daily_dir=root / "daily", journal_path=root / "journal.json",
            )
            again = json.loads((root / "daily" / "2026-12-16.json").read_text())
            self.assertTrue(any(item.get("entry") == 9.99 for item in again["orders"]))
            self.assertTrue(any(item.get("id") == "val-1" and item.get("entry") == 1.10 for item in again["orders"]))
            late = datetime(2026, 12, 16, 9, 30, tzinfo=timezone.utc)  # 10:30 Paris
            asian["entry"] = 8.88
            update_journal(
                {"plans": [{"date": "2026-12-16", "mode": "rotation", "text": "trop tard", "orders": [order, asian]}]},
                [], cfg, now=late, daily_dir=root / "daily", journal_path=root / "journal.json",
            )
            locked = json.loads((root / "daily" / "2026-12-16.json").read_text())
            self.assertTrue(any(item.get("entry") == 9.99 for item in locked["orders"]))
            self.assertFalse(any(item.get("entry") == 8.88 for item in locked["orders"]))
            self.assertEqual(locked["frozen_at"], saved["frozen_at"])

    def test_open_gate_is_settled_from_the_bars_and_not_rewritten(self):
        cfg = _cfg()
        cfg["asian_enabled"] = False
        cfg["trading_window"] = {"start": "10:00", "end": "11:00"}
        cfg["profile_session"] = {"start": "08:00", "end": "12:00"}
        inside = {
            "id": "val-1", "setup": "val", "label": "VAL veille", "direction": "ACHAT",
            "entry": 1.10000, "sl": 1.09900, "tp": 1.10100, "level": 1.09995,
            "preplace": True, "conditional": False, "gate": "inside", "family": "rotation",
        }
        trend = {
            "id": "trend-rule", "setup": "lvn", "label": "Retest LVN",
            "trend": True, "replay": True, "preplace": False, "conditional": True,
            "gate": "outside", "family": "tendance", "direction": None,
        }
        plan = {
            "date": "2026-12-16", "mode": "anticipe", "text": "Préparé la veille.",
            "orders": [inside], "trend_rule": trend,
            "prior_va": {"val": 1.09, "vah": 1.11, "poc": 1.10},
        }
        freeze_now = datetime(2026, 12, 15, 22, 0, tzinfo=timezone.utc)  # 23:00 Paris
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            update_journal(
                {"plans": [plan]}, [], cfg, now=freeze_now,
                daily_dir=root / "daily", journal_path=root / "journal.json",
            )
            frozen = json.loads((root / "daily" / "2026-12-16.json").read_text())
            self.assertEqual(frozen["phase"], "prevu")
            self.assertTrue(any(item.get("gate") == "inside" for item in frozen["orders"]))
            self.assertTrue(any(item.get("gate") == "outside" for item in frozen["orders"]))
            bars = [
                {"t": int(datetime(2026, 12, 16, 7, 5, tzinfo=timezone.utc).timestamp()),
                 "o": 1.10, "h": 1.1005, "l": 1.0998, "c": 1.10, "v": 20},
                {"t": int(datetime(2026, 12, 16, 9, 5, tzinfo=timezone.utc).timestamp()),
                 "o": 1.1004, "h": 1.1012, "l": 1.09990, "c": 1.1010, "v": 50},
            ]
            settle = datetime(2026, 12, 16, 11, 0, tzinfo=timezone.utc)  # 12:00 Paris
            update_journal(
                {"plans": [plan]}, bars, cfg, now=settle,
                daily_dir=root / "daily", journal_path=root / "journal.json",
            )
            saved = json.loads((root / "daily" / "2026-12-16.json").read_text())
            self.assertEqual([item["id"] for item in saved["orders"]], [item["id"] for item in frozen["orders"]])
            filled = [row for row in saved["results"] if row.get("filled")]
            self.assertTrue(filled)
            self.assertEqual(filled[0]["setup"], "val")
            skipped = [row for row in saved["results"] if row.get("state") == "condition non remplie (ouverture)"]
            self.assertTrue(any(row.get("gate") == "outside" or row.get("id") == "trend-rule" for row in skipped))

    def test_forward_plan_uses_the_previous_profile(self):
        cfg = load_config()
        cfg["min_rr"] = 0.2
        cfg["min_va_ticks"] = 4
        paris = __import__("zoneinfo").ZoneInfo("Europe/Paris")
        day = __import__("datetime").date(2026, 12, 15)
        bars = []
        start = datetime(2026, 12, 15, 0, 0, tzinfo=paris)
        for step in range(0, 23 * 60, 5):
            stamp = int((start + __import__("datetime").timedelta(minutes=step)).timestamp())
            wave = 0.0020 if step < 8 * 60 else (-0.0015 if step < 16 * 60 else 0.0008)
            price = 1.10 + wave
            bars.append({
                "t": stamp, "o": price, "h": price + 0.0004, "l": price - 0.0004, "c": price, "v": 200,
            })
        tick_bars = ingest(bars, cfg["tick_6e"])
        focus = analyze_session(group_sessions(tick_bars, cfg)[0], cfg)
        now = datetime(2026, 12, 15, 22, 30, tzinfo=timezone.utc)
        plan = build_forward_plan(focus, [], cfg, build_rolls(), int(now.timestamp()))
        self.assertIsNotNone(plan)
        self.assertEqual(plan["date"], "2026-12-16")
        self.assertEqual(plan["mode"], "anticipe")
        self.assertEqual(plan["trend_rule"]["gate"], "outside")
        self.assertEqual(plan["trend_rule"]["replay"], True)
        self.assertEqual(plan["asian_rule"]["gate"], "asian")
        self.assertTrue(plan["prior_va"]["val"] <= plan["prior_va"]["poc"] <= plan["prior_va"]["vah"])
        self.assertTrue(plan["orders"])
        self.assertTrue(all(order.get("gate") == "inside" for order in plan["orders"]))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            update_journal(
                {"plans": [plan]}, [], cfg, now=now,
                daily_dir=root / "daily", journal_path=root / "journal.json",
            )
            saved = json.loads((root / "daily" / "2026-12-16.json").read_text())
            self.assertTrue(saved["orders_frozen"])
            self.assertEqual(saved["phase"], "prevu")
            self.assertFalse(saved["no_trade"])


if __name__ == "__main__":
    unittest.main()
