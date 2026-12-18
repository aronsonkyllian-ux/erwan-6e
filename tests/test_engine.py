"""Tests du moteur 6E : profils, fills, rolls, heure de Paris."""

import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.core import (  # noqa: E402
    build_orders,
    build_profile,
    build_rolls,
    build_site,
    cme_hours_paris,
    cme_trade_date,
    classify_mode,
    contract_on,
    events_on,
    hits_entry,
    ingest,
    is_news_skip_day,
    last_trade_date,
    load_config,
    money_6e,
    money_m6e,
    paris_session_date,
    roll_date_for,
    simulate,
    to_tick,
)
from engine.strategy import asian_orders, asian_usable  # noqa: E402

PARIS = ZoneInfo("Europe/Paris")
TICK = 0.00005


def epoch(y, m, d, hh, mm):
    return int(datetime(y, m, d, hh, mm, tzinfo=PARIS).timestamp())


def bar(stamp, o, h, l, c, v=100):
    return {"t": stamp, "o": o, "h": h, "l": l, "c": c, "v": v}


class MoneyTests(unittest.TestCase):
    def test_tick_roundtrip(self):
        self.assertEqual(to_tick(1.08775, TICK), 21755)
        self.assertEqual(to_tick(1.10000, TICK), 22000)

    def test_money_6e_includes_both_sides(self):
        self.assertEqual(money_6e(10, 2.5), 57.5)
        self.assertEqual(money_6e(-10, 2.5), -67.5)
        self.assertEqual(money_6e(-11, 2.5), -73.75)

    def test_money_m6e(self):
        self.assertEqual(money_m6e(10, 0.6), 5.05)
        self.assertEqual(money_m6e(-10, 0.6), -7.45)


class CalendarTests(unittest.TestCase):
    def test_confirmed_rolls_match_the_guide(self):
        self.assertEqual(last_trade_date(2026, 12), date(2026, 12, 14))
        self.assertEqual(roll_date_for(2026, 12), date(2026, 12, 10))
        self.assertEqual(last_trade_date(2027, 3), date(2027, 3, 15))
        self.assertEqual(roll_date_for(2027, 3), date(2027, 3, 11))
        rolls = build_rolls()
        dec = next(item for item in rolls if item["date"] == date(2026, 12, 10))
        self.assertEqual(dec["from"], "6EZ26")
        self.assertEqual(dec["to"], "6EH27")
        self.assertTrue(dec["confirmed"])
        self.assertEqual(contract_on(date(2026, 12, 9), rolls), "6EZ26")
        self.assertEqual(contract_on(date(2026, 12, 10), rolls), "6EH27")
        self.assertEqual(contract_on(date(2026, 12, 11), rolls), "6EH27")

    def test_paris_session_and_dst(self):
        cfg = load_config()
        self.assertEqual(paris_session_date(epoch(2026, 12, 4, 10, 0), cfg), date(2026, 12, 4))
        self.assertIsNone(paris_session_date(epoch(2026, 12, 4, 23, 30), cfg))
        self.assertIsNone(paris_session_date(epoch(2026, 12, 6, 12, 0), cfg))
        self.assertEqual(cme_hours_paris(date(2026, 12, 9)), ("00:00", "23:00"))
        self.assertEqual(cme_hours_paris(date(2027, 3, 16)), ("23:00", "22:00"))
        # 16 mars 2027 00:30 Paris = encore la séance CME du 16, pas celle du 15.
        stamp = epoch(2027, 3, 16, 0, 30)
        self.assertEqual(cme_trade_date(stamp), date(2027, 3, 16))
        self.assertEqual(paris_session_date(stamp, cfg), date(2027, 3, 16))


class ProfileTests(unittest.TestCase):
    def test_poc_is_the_heaviest_bin_and_va_holds_it(self):
        bars = []
        stamp = epoch(2026, 12, 7, 9, 0)
        for i in range(30):
            # Volume concentré autour de 1000, mèches jusqu'à 900 et 1100.
            bars.append(bar(stamp + i * 300, 1000, 1100, 900, 1000, v=10 + (50 if 980 <= 1000 else 1)))
        bars.append(bar(stamp + 9000, 1000, 1004, 996, 1000, v=5000))
        profile = build_profile(bars, 4, 0.70)
        self.assertIsNotNone(profile)
        self.assertGreaterEqual(profile["vah"], profile["poc"])
        self.assertLessEqual(profile["val"], profile["poc"])
        self.assertTrue(profile["hvn_zones"])


class FillTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()
        self.cfg["through_ticks"] = 1
        self.cfg["stop_slippage_ticks"] = 1
        self.cfg["commission_6e"] = 2.5
        self.cfg["commission_m6e"] = 0.6
        self.cfg["flatten_end_of_window"] = True
        self.order = {
            "id": "val-1",
            "setup": "val",
            "label": "VAL veille",
            "preplace": True,
            "conditional": False,
            "dir": 1,
            "entry": 100,
            "sl": 90,
            "tp": 120,
            "level": 99,
        }
        self.window = (1_000_000, 1_000_000 + 4 * 3600)

    def test_touch_fills_on_the_price_conservative_needs_one_tick_through(self):
        self.assertTrue(hits_entry(bar(0, 110, 110, 100, 105), 100, 1, "touch", 1))
        self.assertFalse(hits_entry(bar(0, 110, 110, 100, 105), 100, 1, "conservative", 1))
        self.assertTrue(hits_entry(bar(0, 110, 110, 99, 105), 100, 1, "conservative", 1))

    def test_same_bar_stop_beats_target_and_slippage_worsens_it(self):
        start = self.window[0]
        bars = [bar(start + 60, 110, 130, 80, 110)]
        touch, _states, _open = simulate([self.order], bars, self.cfg, "touch", self.window, [], True)
        cons, _states, _open = simulate([self.order], bars, self.cfg, "conservative", self.window, [], True)
        self.assertEqual(len(touch), 1)
        self.assertEqual(touch[0]["reason"], "stop")
        self.assertEqual(touch[0]["exit"], 90)
        self.assertEqual(touch[0]["net_usd_6e"], -67.5)
        self.assertEqual(len(cons), 1)
        self.assertEqual(cons[0]["reason"], "stop")
        self.assertEqual(cons[0]["exit"], 89)
        self.assertEqual(cons[0]["net_usd_6e"], -73.75)
        self.assertLess(cons[0]["net_usd_6e"], touch[0]["net_usd_6e"])

    def test_conservative_skips_a_mere_touch_and_takes_a_through(self):
        start = self.window[0]
        mere = [bar(start + 60, 110, 125, 100, 124)]
        touch, _, _ = simulate([self.order], mere, self.cfg, "touch", self.window, [], True)
        cons, _, _ = simulate([self.order], mere, self.cfg, "conservative", self.window, [], True)
        self.assertEqual(touch[0]["reason"], "objectif")
        self.assertEqual(touch[0]["net_usd_6e"], money_6e(20, 2.5))
        self.assertEqual(cons, [])
        through = [bar(start + 60, 110, 125, 99, 124)]
        cons, _, _ = simulate([self.order], through, self.cfg, "conservative", self.window, [], True)
        self.assertEqual(cons[0]["reason"], "objectif")
        self.assertEqual(cons[0]["exit"], 120)

    def test_level_broken_before_the_window_cancels_the_order(self):
        start = self.window[0]
        bars = [bar(start - 600, 110, 112, 80, 100), bar(start + 60, 95, 130, 94, 120)]
        _trades, states, _open = simulate([self.order], bars, self.cfg, "touch", self.window, [], True)
        self.assertEqual(states["val-1"], "invalidé avant la fenêtre")

    def test_news_blackout_does_not_fill_or_cancel_the_rest_of_the_day(self):
        start = self.window[0]
        inside = [bar(start + 60, 110, 112, 105, 111)]
        blackout = [(start, start + 600, "CPI")]
        trades, states, _ = simulate([self.order], inside, self.cfg, "touch", self.window, blackout, True)
        self.assertEqual(trades, [])
        self.assertNotEqual(states["val-1"], "annulé news")
        later = inside + [bar(start + 900, 110, 130, 99, 125)]
        trades, _states, _ = simulate([self.order], later, self.cfg, "touch", self.window, blackout, True)
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["reason"], "objectif")


class RulesTests(unittest.TestCase):
    def test_day_type(self):
        prev = {"high": 200, "low": 100, "tpo": {"vah": 180, "val": 120, "poc": 150}, "profile": {}}
        self.assertEqual(classify_mode(150, prev)[0], "rotation")
        self.assertEqual(classify_mode(210, prev)[0], "desequilibre")
        self.assertEqual(classify_mode(90, prev)[0], "desequilibre")
        self.assertEqual(classify_mode(190, prev)[0], "indefini")
        self.assertEqual(classify_mode(150, None)[0], "sans_veille")

    def test_roll_blocks_the_day_and_the_next_does_not_reuse_the_old_profile(self):
        cfg = load_config()
        cfg["profile_session"] = {"start": "08:00", "end": "12:00"}
        cfg["trading_window"] = {"start": "09:00", "end": "11:00"}
        cfg["profile_bin_ticks"] = 10
        cfg["tpo_row_ticks"] = 10
        cfg["min_single_rows"] = 2
        cfg["max_single_rows"] = 8
        cfg["min_stop_ticks"] = 4
        cfg["max_stop_ticks"] = 80
        cfg["min_rr"] = 0.4
        cfg["min_va_ticks"] = 10
        cfg["tp_ticks_before"] = 1
        cfg["entry_ticks_ahead"] = 1
        raw = _two_days_around_value()
        # 7 déc. rotation, 8 déc. idem, 10 déc. roll sans profil de l'autre échéance,
        # 11 déc. reprend le profil du 10 (nouvelle échéance).
        extra = _session_bars(date(2026, 12, 10)) + _session_bars(date(2026, 12, 11))
        site = build_site(raw + extra, cfg=cfg, now=datetime(2026, 12, 12, 18, tzinfo=timezone.utc))
        by_date = {plan["date"]: plan for plan in site["plans"]}
        self.assertEqual(by_date["2026-12-10"]["mode"], "roll")
        self.assertEqual(by_date["2026-12-10"]["orders"], [])
        self.assertEqual(by_date["2026-12-11"]["mode"], "rotation")
        self.assertTrue(by_date["2026-12-11"]["orders"])
        self.assertTrue(all(order.get("role") == "principale" for order in by_date["2026-12-11"]["orders"]))
        self.assertTrue(all(trade["date"] != "2026-12-10" for trade in site["backtest"]["touch"]["trades"]))
        self.assertGreaterEqual(site["backtest"]["days"]["roll"], 1)
        books = {book["id"]: book for book in site["backtest"]["reentry"]["books"]}
        self.assertEqual(set(books), {"erwan", "va", "range"})
        self.assertIn("trades_per_day", books["erwan"]["one"])
        self.assertIn("net_usd_m6e", books["erwan"]["multi"])
        self.assertIn("max_dd_usd_6e", books["va"]["one"])

    def test_roll_keeps_same_day_asian_and_next_day_uses_the_new_contract(self):
        cfg = load_config()
        cfg["min_rr"] = 0.2
        cfg["profile_bin_ticks"] = 4
        priced = []
        for day in (date(2026, 12, 9), date(2026, 12, 10), date(2026, 12, 11)):
            for bar_ in _asian_day(day)["bars"]:
                priced.append({
                    "t": bar_["t"],
                    "o": bar_["o"] * TICK,
                    "h": bar_["h"] * TICK,
                    "l": bar_["l"] * TICK,
                    "c": bar_["c"] * TICK,
                    "v": bar_["v"],
                })
        site = build_site(priced, cfg=cfg, now=datetime(2026, 12, 11, 18, tzinfo=timezone.utc))
        by_date = {plan["date"]: plan for plan in site["plans"]}
        roll = by_date["2026-12-10"]
        self.assertEqual(roll["mode"], "roll")
        self.assertTrue(roll["orders"])
        self.assertTrue(all(order["role"] == "secondaire" for order in roll["orders"]))
        self.assertTrue(any(order["setup"] == "asian_val" for order in roll["orders"]))
        nxt = by_date["2026-12-11"]
        self.assertEqual(nxt["mode"], "rotation")
        self.assertEqual(nxt["orders"][0]["role"], "principale")
        self.assertTrue(any(order["role"] == "secondaire" for order in nxt["orders"]))

    def test_unbalanced_day_has_no_preplaced_order(self):
        cfg = _tight_cfg()
        # Veille calme, lendemain ouvre bien au-dessus du range.
        raw = _session_bars(date(2026, 12, 7))
        raw += _flat_open_far(date(2026, 12, 8), open_tick=23000)
        site = build_site(raw, cfg=cfg, now=datetime(2026, 12, 8, 20, tzinfo=timezone.utc))
        plan = site["plans"][-1]
        self.assertEqual(plan["mode"], "desequilibre")
        self.assertTrue(all(not order.get("preplace") for order in plan["orders"]))
        self.assertTrue(all(order.get("trend") for order in plan["orders"]))
        self.assertFalse(any(trade["date"] == "2026-12-08" for trade in site["backtest"]["touch"]["trades"]))

    def test_morning_price_reclassifies_the_plan_not_the_backtest(self):
        cfg = load_config()
        cfg["asian_enabled"] = False
        cfg["min_rr"] = 0.2
        cfg["min_va_ticks"] = 4
        raw = _flat_session(date(2026, 12, 15), 1.10) + _drive_after_midnight(date(2026, 12, 16), 1.10, 1.14)
        night = build_site(raw, cfg=cfg, now=datetime(2026, 12, 16, 1, 30, tzinfo=PARIS))
        morning = build_site(raw, cfg=cfg, now=datetime(2026, 12, 16, 8, 30, tzinfo=PARIS))
        before = next(item for item in night["plans"] if item["date"] == "2026-12-16")
        after = next(item for item in morning["plans"] if item["date"] == "2026-12-16")
        self.assertEqual(before["mode"], "rotation")
        self.assertIsNone(before["trend_rule"])
        self.assertIn(after["mode"], ("desequilibre", "indefini"))
        self.assertEqual(after["trend_rule"]["direction"], "ACHAT")
        self.assertIn("08:00", after["text"])
        self.assertEqual(night["backtest"]["days"]["rotation"], morning["backtest"]["days"]["rotation"])
        self.assertEqual(morning["intraday"]["mode"], after["mode"])

    def test_rotation_places_at_most_three_orders(self):
        cfg = _tight_cfg()
        raw = _session_bars(date(2026, 12, 7)) + _session_bars(date(2026, 12, 8), shift=0)
        site = build_site(raw, cfg=cfg, now=datetime(2026, 12, 8, 20, tzinfo=timezone.utc))
        plan = next(item for item in site["plans"] if item["date"] == "2026-12-08")
        self.assertEqual(plan["mode"], "rotation")
        self.assertLessEqual(len(plan["orders"]), 3)
        self.assertGreaterEqual(len(plan["orders"]), 1)
        self.assertTrue(all(order["preplace"] for order in plan["orders"]))
        self.assertIn("backtest", site)
        self.assertIn("touch", site["backtest"])
        self.assertIn("conservative", site["backtest"])


def _tight_cfg():
    cfg = load_config()
    cfg["profile_session"] = {"start": "08:00", "end": "12:00"}
    cfg["trading_window"] = {"start": "09:00", "end": "11:30"}
    cfg["profile_bin_ticks"] = 10
    cfg["tpo_row_ticks"] = 10
    cfg["min_single_rows"] = 2
    cfg["max_single_rows"] = 8
    cfg["min_stop_ticks"] = 4
    cfg["max_stop_ticks"] = 100
    cfg["min_rr"] = 0.3
    cfg["min_va_ticks"] = 10
    cfg["tp_ticks_before"] = 1
    cfg["entry_ticks_ahead"] = 1
    cfg["confluence_ticks"] = 20
    return cfg


def _flat_session(day, price):
    return _price_span(day, 0, 16 * 60, price)


def _drive_after_midnight(day, inside, outside):
    return _price_span(day, 0, 60, inside) + _price_span(day, 60, 8 * 60, outside)


def _price_span(day, start_min, end_min, price):
    bars = []
    start = datetime(day.year, day.month, day.day, 0, 0, tzinfo=PARIS)
    for minute in range(start_min, end_min, 5):
        stamp = int((start + timedelta(minutes=minute)).timestamp())
        bars.append({
            "t": stamp, "o": price, "h": price + 0.0002, "l": price - 0.0002, "c": price, "v": 400,
        })
    return bars


def _session_bars(day, shift=0):
    """Séance 08:00–11:00, value autour de 22000+shift, mèche haute isolée (single)."""
    bars = []
    start = datetime(day.year, day.month, day.day, 8, 0, tzinfo=PARIS)
    base = 22000 + shift
    for i in range(36):
        stamp = int((start + timedelta(minutes=5 * i)).timestamp())
        # Une seule demi-heure part en spike : 09:00–09:30 (barres 12 à 17).
        if 12 <= i <= 17:
            low, high = base + 80, base + 110
        else:
            low, high = base - 30, base + 30
        bars.append({
            "t": stamp,
            "o": (low + high) / 2 * TICK,
            "h": high * TICK,
            "l": low * TICK,
            "c": (low + high) / 2 * TICK,
            "v": 800 if 12 <= i <= 17 else 2000,
        })
    return bars


def _flat_open_far(day, open_tick):
    bars = []
    start = datetime(day.year, day.month, day.day, 8, 0, tzinfo=PARIS)
    for i in range(24):
        stamp = int((start + timedelta(minutes=5 * i)).timestamp())
        px = open_tick * TICK
        bars.append({"t": stamp, "o": px, "h": px + 10 * TICK, "l": px - 10 * TICK, "c": px, "v": 500})
    return bars


def _two_days_around_value():
    return _session_bars(date(2026, 12, 7)) + _session_bars(date(2026, 12, 8))


class NewsAndTrendTests(unittest.TestCase):
    def test_calendar_covers_the_known_spikes(self):
        self.assertTrue(is_news_skip_day(date(2026, 10, 14)))
        self.assertTrue(any("CPI" in event["title"] for event in events_on(date(2026, 10, 14))))
        self.assertTrue(is_news_skip_day(date(2026, 12, 4)))
        self.assertTrue(any("NFP" in event["title"] for event in events_on(date(2026, 12, 4))))
        self.assertTrue(is_news_skip_day(date(2026, 10, 29)))
        self.assertFalse(is_news_skip_day(date(2026, 12, 11)))

    def test_news_day_is_marked_and_still_traded(self):
        cfg = _tight_cfg()
        self.assertFalse(cfg.get("skip_news_days"))
        raw = _session_bars(date(2026, 12, 3)) + _session_bars(date(2026, 12, 4))
        site = build_site(raw, cfg=cfg, now=datetime(2026, 12, 4, 18, tzinfo=timezone.utc))
        plan = next(item for item in site["plans"] if item["date"] == "2026-12-04")
        self.assertNotEqual(plan["mode"], "news")
        self.assertTrue(any("NFP" in event["title"] for event in plan["news"]))
        self.assertTrue(plan["orders"])
        self.assertEqual(plan["orders"][0]["role_label"], "Stratégie principale")
        self.assertIn("tradée", plan["text"])

    def test_trend_does_not_fill_on_the_confirmation_bar(self):
        cfg = load_config()
        cfg["breakout_ticks"] = 4
        order = {
            "id": "lvn-1",
            "setup": "lvn",
            "label": "Retest LVN",
            "family": "tendance",
            "preplace": False,
            "conditional": True,
            "trend": True,
            "require_vwap": True,
            "dir": 1,
            "entry": 100,
            "sl": 80,
            "tp": 140,
            "level": 96,
        }
        start = 1_700_000_000
        bars = [
            bar(start, 90, 92, 88, 90, v=10),
            bar(start + 300, 110, 112, 99, 110, v=10),
            bar(start + 600, 108, 112, 99, 109, v=10),
        ]
        window = (start, start + 3600)
        trades, states, _open = simulate([order], bars, cfg, "conservative", window, [], True)
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["entry_t"], start + 600)
        self.assertNotEqual(states["lvn-1"], "pas de cassure")

    def test_asian_session_must_cover_the_whole_window(self):
        cfg = load_config()
        late = []
        start = datetime(2026, 11, 27, 15, 30, tzinfo=PARIS)
        for i in range(40):
            stamp = int((start + timedelta(minutes=5 * i)).timestamp())
            late.append(bar(stamp, 1000, 1010, 990, 1000))
        session = {"date": date(2026, 11, 27), "bars": late, "open": 1000}
        self.assertEqual(asian_orders(session, cfg), [])
        self.assertFalse(asian_usable([], cfg))

    def test_early_touch_flag_drops_the_level(self):
        cfg = load_config()
        cfg["min_stop_ticks"] = 20
        cfg["profile_bin_ticks"] = 4
        cfg["value_area"] = 0.7
        cfg["entry_ticks_ahead"] = 1
        cfg["min_rr"] = 0.2
        session = _asian_day(date(2026, 12, 2))
        kept = asian_orders(session, cfg, kind="range", entry_start="10:00", band=0, early=False)
        self.assertTrue(any(order["setup"] == "asian_low" for order in kept))
        dropped = asian_orders(session, cfg, kind="range", entry_start="10:00", band=0, early=True)
        self.assertFalse(any(order["setup"] == "asian_low" for order in dropped))


def _asian_day(day):
    """Plus bas 1000 touché à 09:10, retest à 10:30, POC autour de 1100."""
    bars = []
    start = datetime(day.year, day.month, day.day, 0, 0, tzinfo=PARIS)
    for i in range(12 * 16):
        stamp = int((start + timedelta(minutes=5 * i)).timestamp())
        local = start + timedelta(minutes=5 * i)
        minutes = local.hour * 60 + local.minute
        if 9 * 60 <= minutes < 10 * 60:
            low, high, close = 1000, 1040, 1030
        elif 10 * 60 + 30 <= minutes < 11 * 60:
            low, high, close = 1000, 1120, 1110
        elif 1 * 60 <= minutes < 8 * 60:
            low, high, close = 1000, 1200, 1100
        else:
            low, high, close = 1080, 1120, 1100
        bars.append({
            "t": stamp, "o": close, "h": high, "l": low, "c": close,
            "v": 5000 if 1040 <= close <= 1160 else 200,
        })
    return {"date": day, "bars": bars, "open": 1100}


class ReentryTests(unittest.TestCase):
    def _order(self):
        return {
            "id": "val-1",
            "setup": "val",
            "label": "VAL veille",
            "preplace": True,
            "conditional": False,
            "family": "rotation",
            "dir": 1,
            "entry": 100,
            "sl": 80,
            "tp": 120,
            "level": 99,
        }

    def _cfg(self, cap):
        cfg = load_config()
        cfg["max_trades_per_level"] = cap
        cfg["through_ticks"] = 0
        cfg["stop_slippage_ticks"] = 0
        cfg["flatten_end_of_window"] = True
        return cfg

    def _bars(self):
        start = 1_000_000

        def b(i, lo, hi, close):
            return bar(start + i * 300, close, hi, lo, close)

        bars = [
            b(0, 99, 110, 105),
            b(1, 119, 125, 122),
            b(2, 70, 90, 85),
            b(3, 121, 130, 125),
            b(4, 99, 110, 108),
            b(5, 119, 126, 124),
            b(6, 121, 130, 126),
            b(7, 99, 110, 106),
            b(8, 119, 126, 123),
            b(9, 121, 130, 127),
            b(10, 99, 115, 110),
        ]
        return bars, (start, start + 20 * 300)

    def test_three_reentries_then_stop(self):
        bars, window = self._bars()
        trades, _states, _open = simulate([self._order()], bars, self._cfg(3), "touch", window, [], True)
        self.assertEqual(len(trades), 3)
        self.assertTrue(all(trade["reason"] == "objectif" for trade in trades))
        self.assertEqual(trades[0]["attempt"], 1)
        self.assertEqual(trades[1]["attempt"], 2)
        self.assertTrue(str(trades[2]["id"]).endswith("#3"))

    def test_cap_one_keeps_a_single_fill(self):
        bars, window = self._bars()
        trades, _states, _open = simulate([self._order()], bars, self._cfg(1), "touch", window, [], True)
        self.assertEqual(len(trades), 1)

    def test_stop_does_not_reenter_until_price_comes_back(self):
        cfg = self._cfg(3)
        start = 1_000_000
        bars = [
            bar(start, 100, 110, 70, 75),
            bar(start + 300, 75, 90, 70, 80),
            bar(start + 600, 75, 95, 70, 90),
        ]
        window = (start, start + 3600)
        trades, _states, _open = simulate([self._order()], bars, cfg, "touch", window, [], True)
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["reason"], "stop")

    def test_second_level_waits_until_the_first_position_is_closed(self):
        cfg = self._cfg(3)
        first = self._order()
        second = dict(first)
        second["id"] = "val-2"
        second["entry"] = 100
        start = 1_000_000
        bars = [bar(start, 105, 110, 99, 108)]
        window = (start - 10, start + 3600)
        trades, states, open_pos = simulate([first, second], bars, cfg, "touch", window, [], False)
        self.assertEqual(trades, [])
        self.assertEqual(open_pos["id"], "val-1")
        self.assertEqual(states["val-2"], "en attente")


class IngestTests(unittest.TestCase):
    def test_dedup_and_bad_bar(self):
        raw = [
            {"t": 10, "o": 1.1, "h": 1.2, "l": 1.0, "c": 1.15, "v": 5},
            {"t": 10, "o": 1.1, "h": 1.2, "l": 1.0, "c": 1.16, "v": 9},
            {"t": 11, "o": 1.1, "h": 2.0, "l": 1.0, "c": 1.1, "v": 1},
        ]
        bars = ingest(raw, TICK)
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0]["v"], 9)


if __name__ == "__main__":
    unittest.main()
