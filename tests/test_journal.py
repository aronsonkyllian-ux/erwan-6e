"""Journal papier : gel avant la fenêtre, règlement conservateur, 10 déc. sans trade."""

import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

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
            self.assertTrue(saved.get("refined_at"))
            self.assertEqual(saved["frozen_at"][:16], "2026-12-16T02:00")
            # Déjà relu après 08:00 : un second passage ne rechiffonne pas le prix.
            asian["entry"] = 9.99
            update_journal(
                {"plans": [{"date": "2026-12-16", "mode": "rotation", "text": "Rotation.", "orders": [order, asian]}]},
                [], cfg, now=morning, daily_dir=root / "daily", journal_path=root / "journal.json",
            )
            again = json.loads((root / "daily" / "2026-12-16.json").read_text())
            self.assertFalse(any(item.get("entry") == 9.99 for item in again["orders"]))
            self.assertTrue(any(item.get("entry") == 1.08 for item in again["orders"]))
            self.assertTrue(any(item.get("id") == "val-1" and item.get("entry") == 1.10 for item in again["orders"]))
            self.assertEqual(again["refined_at"], saved["refined_at"])
            late = datetime(2026, 12, 16, 9, 30, tzinfo=timezone.utc)  # 10:30 Paris
            asian["entry"] = 8.88
            update_journal(
                {"plans": [{"date": "2026-12-16", "mode": "rotation", "text": "trop tard", "orders": [order, asian]}]},
                [], cfg, now=late, daily_dir=root / "daily", journal_path=root / "journal.json",
            )
            locked = json.loads((root / "daily" / "2026-12-16.json").read_text())
            self.assertTrue(any(item.get("entry") == 1.08 for item in locked["orders"]))
            self.assertFalse(any(item.get("entry") == 9.99 for item in locked["orders"]))
            self.assertFalse(any(item.get("entry") == 8.88 for item in locked["orders"]))
            self.assertEqual(locked["frozen_at"], saved["frozen_at"])
            self.assertEqual(locked["refined_at"], saved["refined_at"])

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


class MorningRefreshTests(unittest.TestCase):
    """Gel de nuit, relecture 08:00–09:59 Paris, immuable dès 10:00."""

    def _cfg(self):
        cfg = _cfg()
        cfg["trading_window"] = {"start": "10:00", "end": "17:30"}
        cfg["asian_enabled"] = True
        return cfg

    def _rotation(self, entry=1.10):
        return {
            "id": "val-1", "setup": "val", "label": "VAL veille", "direction": "ACHAT",
            "entry": entry, "sl": entry - 0.001, "tp": entry + 0.002,
            "preplace": True, "family": "rotation", "role": "principale",
        }

    def _trend(self, direction):
        return {
            "id": "trend-rule", "setup": "lvn", "label": "Retest LVN",
            "direction": direction, "trend": True, "replay": True, "preplace": False,
            "family": "tendance", "role": "principale",
        }

    def _run(self, root, plan, now, cfg=None):
        cfg = cfg or self._cfg()
        update_journal(
            {"plans": [plan]}, [], cfg, now=now,
            daily_dir=root / "daily", journal_path=root / "journal.json",
        )
        return json.loads((root / "daily" / plan["date"]).with_suffix(".json").read_text())

    def test_overnight_freeze_holds_until_a_morning_run(self):
        cfg = self._cfg()
        night = datetime(2026, 12, 16, 0, 24, tzinfo=timezone.utc)  # 01:24 Paris
        plan = {
            "date": "2026-12-16", "mode": "rotation",
            "text": "Ouverture dans la value area de la veille : marché équilibré, fade. [E]",
            "orders": [self._rotation(1.10)],
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            saved = self._run(root, plan, night, cfg)
            self.assertEqual(saved["day_type"], "rotation")
            self.assertEqual(saved["orders"][0]["entry"], 1.10)
            self.assertIsNone(saved.get("refined_at"))
            later = datetime(2026, 12, 16, 5, 59, tzinfo=timezone.utc)  # 06:59 Paris
            plan["orders"] = [self._rotation(9.99)]
            plan["mode"] = "desequilibre"
            plan["text"] = "ne doit pas remplacer avant 08:00"
            plan["trend_rule"] = self._trend("VENTE")
            again = self._run(root, plan, later, cfg)
            self.assertEqual(again["day_type"], "rotation")
            self.assertEqual(again["orders"][0]["entry"], 1.10)
            self.assertFalse(any(item.get("direction") == "VENTE" for item in again["orders"]))
            self.assertEqual(again["frozen_at"], saved["frozen_at"])
            self.assertIsNone(again.get("refined_at"))

    def test_morning_refresh_rewrites_day_type_once_for_6e_and_nq(self):
        for name, cfg in (("6E", self._cfg()), ("NQ", self._nq())):
            with self.subTest(book=name):
                self._assert_one_morning_refresh(cfg, name == "6E")

    def _nq(self):
        from engine.nq import load_nq_config
        cfg = load_nq_config()
        cfg["paper_start"] = "2026-12-10"
        cfg["trading_window"] = {"start": "10:00", "end": "17:30"}
        return cfg

    def _assert_one_morning_refresh(self, cfg, expect_asian_rule):
        paris = ZoneInfo("Europe/Paris")
        night = datetime(2026, 12, 16, 1, 24, tzinfo=paris)
        opening = datetime(2026, 12, 16, 8, 0, tzinfo=paris)
        later = datetime(2026, 12, 16, 9, 59, tzinfo=paris)
        locked = datetime(2026, 12, 16, 10, 0, tzinfo=paris)
        overnight = {
            "date": "2026-12-16", "mode": "rotation",
            "text": "Ouverture dans la value area de la veille : marché équilibré, fade. [E]",
            "orders": [self._rotation(1.10)],
        }
        morning = {
            "date": "2026-12-16", "mode": "desequilibre",
            "text": "Cours de 08:00 au-dessus du range et hors value area : pas d'ordre à l'avance. [E]",
            "orders": [],
            "trend_rule": self._trend("VENTE"),
        }
        flipped = {
            "date": "2026-12-16", "mode": "indefini",
            "text": "Cours de 08:00 dans le range mais hors value area.",
            "orders": [self._rotation(9.99)],
            "trend_rule": self._trend("ACHAT"),
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frozen = self._run(root, overnight, night, cfg)
            self.assertEqual(frozen["day_type"], "rotation")
            refreshed = self._run(root, morning, opening, cfg)
            self.assertEqual(refreshed["day_type"], "desequilibre")
            self.assertIn("08:00", refreshed["reason"])
            trend = next(item for item in refreshed["orders"] if item.get("setup") == "lvn")
            self.assertEqual(trend["direction"], "VENTE")
            self.assertFalse(any(item.get("entry") == 1.10 for item in refreshed["orders"]))
            self.assertEqual(refreshed["frozen_at"], frozen["frozen_at"])
            self.assertTrue(refreshed["refined_at"].startswith("2026-12-16T08:00"))
            if expect_asian_rule:
                self.assertTrue(any(item.get("id") == "asian-rule" for item in refreshed["orders"]))
            else:
                self.assertFalse(any(item.get("family") == "asie" for item in refreshed["orders"]))
            again = self._run(root, flipped, later, cfg)
            self.assertEqual(again["day_type"], "desequilibre")
            self.assertEqual(
                next(item for item in again["orders"] if item.get("setup") == "lvn")["direction"],
                "VENTE",
            )
            self.assertFalse(any(item.get("entry") == 9.99 for item in again["orders"]))
            self.assertEqual(again["refined_at"], refreshed["refined_at"])
            after = self._run(root, flipped, locked, cfg)
            self.assertEqual(after["orders"], again["orders"])
            self.assertEqual(after["day_type"], "desequilibre")
            self.assertEqual(after["refined_at"], refreshed["refined_at"])
            self.assertEqual(after["frozen_at"], frozen["frozen_at"])

    def test_summer_and_winter_boundaries_use_paris(self):
        paris = ZoneInfo("Europe/Paris")
        cases = (
            (datetime(2026, 12, 16, 6, 59, tzinfo=timezone.utc), False),  # 07:59 hiver
            (datetime(2026, 12, 16, 7, 0, tzinfo=timezone.utc), True),    # 08:00 hiver
            (datetime(2026, 7, 15, 5, 59, tzinfo=timezone.utc), False),   # 07:59 été
            (datetime(2026, 7, 15, 6, 0, tzinfo=timezone.utc), True),     # 08:00 été
        )
        for now, should_refresh in cases:
            with self.subTest(now=now.isoformat(), refresh=should_refresh):
                local = now.astimezone(paris)
                day = local.date().isoformat()
                cfg = self._cfg()
                cfg["paper_start"] = local.date().replace(day=1).isoformat()
                overnight_at = datetime(local.year, local.month, local.day, 1, 24, tzinfo=paris)
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    self._run(root, {
                        "date": day, "mode": "rotation", "text": "Ouverture dans la value area.",
                        "orders": [self._rotation(1.10)],
                    }, overnight_at, cfg)
                    saved = self._run(root, {
                        "date": day, "mode": "desequilibre",
                        "text": "Cours de 08:00 au-dessus du range.",
                        "orders": [], "trend_rule": self._trend("ACHAT"),
                    }, now, cfg)
                    if should_refresh:
                        self.assertEqual(saved["day_type"], "desequilibre")
                        self.assertTrue(saved.get("refined_at"))
                    else:
                        self.assertEqual(saved["day_type"], "rotation")
                        self.assertIsNone(saved.get("refined_at"))

    def test_ten_oclock_is_immutable_in_summer_and_winter(self):
        slots = (
            datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc),  # 10:00 hiver
            datetime(2026, 7, 15, 8, 0, tzinfo=timezone.utc),   # 10:00 été
        )
        paris = ZoneInfo("Europe/Paris")
        for now in slots:
            with self.subTest(now=now.isoformat()):
                local = now.astimezone(paris)
                day = local.date().isoformat()
                cfg = self._cfg()
                cfg["paper_start"] = local.date().replace(day=1).isoformat()
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    morning = datetime(local.year, local.month, local.day, 8, 15, tzinfo=paris)
                    first = self._run(root, {
                        "date": day, "mode": "rotation", "text": "Rotation.",
                        "orders": [self._rotation(1.10)],
                    }, morning, cfg)
                    saved = self._run(root, {
                        "date": day, "mode": "desequilibre", "text": "trop tard",
                        "orders": [], "trend_rule": self._trend("VENTE"),
                    }, now, cfg)
                    self.assertEqual(saved["orders"][0]["entry"], 1.10)
                    self.assertEqual(saved["day_type"], "rotation")
                    self.assertEqual(saved["frozen_at"], first["frozen_at"])

    def test_missing_asian_can_still_be_filled_before_ten(self):
        cfg = self._cfg()
        night = datetime(2026, 12, 16, 1, 24, tzinfo=ZoneInfo("Europe/Paris"))
        morning = datetime(2026, 12, 16, 8, 7, tzinfo=ZoneInfo("Europe/Paris"))
        follow = datetime(2026, 12, 16, 8, 47, tzinfo=ZoneInfo("Europe/Paris"))
        asian = {
            "id": "asian_val-1", "setup": "asian_val", "label": "VAL asiatique",
            "direction": "ACHAT", "entry": 1.08, "sl": 1.07, "tp": 1.09,
            "preplace": True, "family": "asie", "role": "secondaire",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._run(root, {
                "date": "2026-12-16", "mode": "rotation", "text": "Rotation.",
                "orders": [self._rotation(1.10)],
            }, night, cfg)
            refreshed = self._run(root, {
                "date": "2026-12-16", "mode": "desequilibre",
                "text": "Cours de 08:00 hors value area.",
                "orders": [], "trend_rule": self._trend("VENTE"),
            }, morning, cfg)
            self.assertTrue(any(item.get("id") == "asian-rule" for item in refreshed["orders"]))
            filled = self._run(root, {
                "date": "2026-12-16", "mode": "rotation", "text": "ne remplace pas le sens",
                "orders": [self._rotation(9.99), asian],
                "trend_rule": self._trend("ACHAT"),
            }, follow, cfg)
            self.assertEqual(filled["day_type"], "desequilibre")
            self.assertEqual(
                next(item for item in filled["orders"] if item.get("setup") == "lvn")["direction"],
                "VENTE",
            )
            self.assertTrue(any(item.get("entry") == 1.08 for item in filled["orders"]))
            self.assertFalse(any(item.get("id") == "asian-rule" for item in filled["orders"]))
            self.assertFalse(any(item.get("entry") == 9.99 for item in filled["orders"]))
            self.assertNotEqual(filled["refined_at"], refreshed["refined_at"])

    def test_settlement_replays_the_morning_direction(self):
        cfg = self._cfg()
        cfg["trading_window"] = {"start": "10:00", "end": "11:00"}
        morning = datetime(2026, 12, 16, 8, 30, tzinfo=ZoneInfo("Europe/Paris"))
        settle = datetime(2026, 12, 16, 12, 0, tzinfo=ZoneInfo("Europe/Paris"))
        plan = {
            "date": "2026-12-16", "mode": "desequilibre",
            "text": "Cours de 08:00 hors value area.",
            "orders": [], "trend_rule": self._trend("VENTE"),
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._run(root, plan, morning, cfg)
            with patch("engine.strategy.replay_trend_orders", return_value=[]) as replay:
                update_journal(
                    {"plans": [plan]}, [], cfg, now=settle,
                    daily_dir=root / "daily", journal_path=root / "journal.json",
                )
            self.assertTrue(replay.called)
            self.assertEqual(replay.call_args.kwargs["direction"], "VENTE")
            saved = json.loads((root / "daily" / "2026-12-16.json").read_text())
            self.assertEqual(
                next(item for item in saved["orders"] if item.get("setup") == "lvn")["direction"],
                "VENTE",
            )

    def test_nq_total_stays_out_of_the_6e_journal(self):
        cfg = self._cfg()
        now = datetime(2026, 12, 16, 8, 30, tzinfo=ZoneInfo("Europe/Paris"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "journal.json"
            update_journal(
                {"plans": [{
                    "date": "2026-12-16", "mode": "rotation", "text": "Rotation.",
                    "orders": [self._rotation(1.10)],
                }]},
                [], cfg, now=now, daily_dir=root / "daily", journal_path=path,
            )
            book = json.loads(path.read_text())
            book["nq"] = {"cumulative": {"usd_nq": 12345, "usd_mnq": 9}, "days": []}
            path.write_text(json.dumps(book), encoding="utf-8")
            update_journal(
                {"plans": [{
                    "date": "2026-12-16", "mode": "desequilibre", "text": "autre",
                    "orders": [], "trend_rule": self._trend("ACHAT"),
                }]},
                [], cfg, now=now, daily_dir=root / "daily", journal_path=path,
            )
            again = json.loads(path.read_text())
            self.assertEqual(again["nq"]["cumulative"]["usd_nq"], 12345)
            self.assertNotIn("usd_nq", again["cumulative"])
            self.assertNotIn("usd_mnq", again["cumulative"])
            self.assertIn("usd_6e", again["cumulative"])
            self.assertNotEqual(again["cumulative"]["usd_6e"], 12345)


class CronWindowTests(unittest.TestCase):
    def test_schedule_hits_the_morning_refresh_in_both_seasons(self):
        text = Path(__file__).resolve().parents[1].joinpath(".github/workflows/data.yml").read_text()
        crons = []
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith('- cron:'):
                crons.append(stripped.split("'", 2)[1].split("'", 1)[0] if "'" in stripped else stripped.split('"', 2)[1])
        paris = ZoneInfo("Europe/Paris")
        for day in ("2026-12-16", "2026-07-15"):  # mercredi, hiver puis été
            hits = []
            early = []
            for expr in crons:
                minute, hour, _dom, _month, dow = expr.split()
                if not _cron_has(dow, _weekday(day)):
                    continue
                for hh in _cron_values(hour, 0, 23):
                    for mm in _cron_values(minute, 0, 59):
                        stamp = datetime.fromisoformat(f"{day}T{hh:02d}:{mm:02d}:00+00:00")
                        local = stamp.astimezone(paris)
                        if local.date().isoformat() != day:
                            continue
                        minutes = local.hour * 60 + local.minute
                        if 8 * 60 <= minutes < 10 * 60:
                            hits.append(local.strftime("%H:%M"))
                        if 8 * 60 <= minutes <= 9 * 60 + 45:
                            early.append(local.strftime("%H:%M"))
            with self.subTest(day=day):
                self.assertGreaterEqual(len(hits), 4, hits)
                self.assertGreaterEqual(len(early), 3, early)
                self.assertIn("08:07", early)


def _weekday(iso):
    return datetime.fromisoformat(iso).weekday()  # lundi 0 … dimanche 6


def _cron_has(field, weekday):
    """weekday : lundi 0 … dimanche 6. Cron GitHub : dimanche 0 … samedi 6."""
    cron_dow = (weekday + 1) % 7
    return cron_dow in _cron_values(field, 0, 7)


def _cron_values(field, lo, hi):
    found = set()
    for part in field.split(","):
        if part == "*":
            found.update(range(lo, hi + 1))
        elif "-" in part:
            start, end = part.split("-")
            found.update(range(int(start), int(end) + 1))
        else:
            found.add(int(part))
    if 7 in found:
        found.add(0)
    return found


if __name__ == "__main__":
    unittest.main()
