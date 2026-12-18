"""Livre papier NQ, à part du 6E.

Mêmes règles d'Erwan que le livre principal 6E (rotation, POC au 2e contact,
VAL/VAH, retest LVN conditionnel), sans le setup asiatique et sans backtest.
Le stop suit le même couple plancher / plafond que le 6E (20 / 100) : un stop
plus court est élargi au plancher, un stop plus long que le plafond est refusé.
Pour le NQ les deux valent 80 ticks, donc le stop pris est toujours 80 ticks
(20 points, 40 $ sur 1×MNQ, 400 $ sur 1×NQ) et ne dépasse jamais 80. Les autres
distances (pas du profil, objectif max, confluence) restent l'échelle d'amplitude
272/20 : ce n'est pas le risque du compte.
"""

from __future__ import annotations

import calendar
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .core import (
    _export_order,
    _trend_rule,
    _week_profile,
    aggregate,
    analyze_session,
    build_forward_plan,
    build_orders,
    contract_on,
    events_on,
    group_sessions,
    ingest,
    is_closed_day,
    is_roll_day,
    morning_reference_open,
    morning_view,
    next_trading_day,
    price_of,
    reads_morning_price,
    roll_on,
    same_contract_prior,
    weekly_levels_from,
)
from .journal import update_journal

ROOT = Path(__file__).resolve().parents[1]
MONTH_CODE = {3: "H", 6: "M", 9: "U", 12: "Z"}


def load_nq_config(path=None):
    cfg = json.loads((path or ROOT / "nq.json").read_text(encoding="utf-8"))
    cfg["tick_6e"] = float(cfg.get("tick") or cfg["tick_6e"])
    cfg["instrument"] = "nq"
    cfg["asian_enabled"] = False
    cfg["apply_news_blackout"] = False
    return cfg


def third_friday(year, month):
    fridays = [
        day for day in range(1, calendar.monthrange(year, month)[1] + 1)
        if date(year, month, day).weekday() == 4
    ]
    return date(year, month, fridays[2])


def nq_contract(year, month):
    return f"NQ{MONTH_CODE[month]}{year % 100:02d}"


def build_nq_rolls(year_from=2024, year_to=2028):
    """Roll le lundi de la semaine d'échéance : dernier jour (3e vendredi) moins 4 jours.

    Même forme que le roll 6E (quatre jours avant le dernier jour de cotation).
    Pour décembre 2026, le 3e vendredi est le 18, le roll tombe le 14.
    """
    rolls = []
    year, month = year_from, 3
    while (year, month) <= (year_to, 12):
        nxt_y, nxt_m = (year + 1, 3) if month == 12 else (year, month + 3)
        last = third_friday(year, month)
        roll = last - timedelta(days=4)
        while roll.weekday() >= 5:
            roll -= timedelta(days=1)
        rolls.append({
            "date": roll,
            "last_trade": last,
            "from": nq_contract(year, month),
            "to": nq_contract(nxt_y, nxt_m),
        })
        year, month = nxt_y, nxt_m
    return rolls


def _news_titles(day):
    return [event["title"] for event in events_on(day) if event.get("blackout")]


def build_nq_plans(raw_bars, cfg, now=None):
    """Plans à partir de paper_start. L'historique sert seulement à la veille.

    À partir de 08:00 Paris le jour même, le type de jour et le sens se lisent
    sur le dernier cours d'avant 08:00, pas sur l'ouverture de minuit.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    tick = float(cfg["tick_6e"])
    rolls = build_nq_rolls()
    bars = ingest(raw_bars, tick)
    sessions = [analyze_session(session, cfg) for session in group_sessions(bars, cfg)]
    for session in sessions:
        session["contract"] = contract_on(session["date"], rolls)
        session["roll"] = is_roll_day(session["date"], rolls)
        session["closed_market"] = is_closed_day(session["date"])
    start = date.fromisoformat(str(cfg.get("paper_start") or "2026-12-10"))
    week_bars = []
    week_id = None
    prev_levels = []
    plans = []
    for index, session in enumerate(sessions):
        if week_id is None:
            week_id = session["week"]
        elif session["week"] != week_id:
            profile = _week_profile(week_bars, cfg)
            prev_levels = weekly_levels_from(profile, "semaine") if profile else []
            week_bars = []
            week_id = session["week"]
        prior = same_contract_prior(sessions, index, rolls)
        if session["roll"]:
            _mode, _text, orders, _ideas = build_orders(session, None, cfg, [])
            roll = roll_on(session["date"], rolls)
            mode = "roll"
            text = (
                f"Roll {roll['from']} → {roll['to']} : les niveaux de l'autre échéance "
                "ne sont pas repris."
            )
            orders = [order for order in orders if order.get("family") != "asie"]
        elif session["closed_market"]:
            mode, text, orders = "ferme", "Marché fermé : pas de trade.", []
        elif session["too_short"]:
            mode, text, orders = "trop_courte", "Séance trop courte pour un profil fiable.", []
        else:
            mode, text, orders, _ideas = build_orders(session, prior, cfg, list(prev_levels))
            orders = [order for order in orders if order.get("family") != "asie"]
        titles = _news_titles(session["date"])
        if titles and mode not in ("ferme",):
            text = f"{text} Annonce au calendrier ({', '.join(titles)}) : la séance est tradée."
        trend_rule = _trend_rule(session, None if session["roll"] else prior, mode, cfg)
        if (
            reads_morning_price(now, session["date"], cfg)
            and not session["roll"]
            and not session["closed_market"]
            and not session["too_short"]
            and morning_reference_open(session, cfg) != session["open"]
        ):
            mode, text, orders, _ideas, trend_rule = morning_view(
                session, prior, cfg, list(prev_levels),
            )
            orders = [order for order in orders if order.get("family") != "asie"]
            if titles and mode not in ("ferme",):
                text = f"{text} Annonce au calendrier ({', '.join(titles)}) : la séance est tradée."
        week_bars.extend(session["bars"])
        if session["date"] < start:
            continue
        plan_orders = [_export_order(order, tick, cfg) for order in orders]
        plans.append({
            "date": session["date"].isoformat(),
            "contract": session["contract"],
            "mode": mode,
            "text": text,
            "orders": plan_orders,
            "trend_rule": trend_rule,
            "news": [
                {"title": event["title"], "time": event.get("time")}
                for event in events_on(session["date"])
            ],
        })
    if sessions:
        focus = sessions[-1]
        target = next_trading_day(focus["date"])
        if target is not None:
            if focus.get("week") == (target.isocalendar()[0], target.isocalendar()[1]):
                levels = list(prev_levels)
            else:
                finished = _week_profile(week_bars, cfg)
                levels = weekly_levels_from(finished, "semaine") if finished else []
            forward = build_forward_plan(
                focus, levels, cfg, rolls, int(now.timestamp()),
            )
            if forward:
                plans.append(forward)
    return plans, sessions, rolls


def _money_box(box, with_counts=True):
    out = {
        "ticks": int((box or {}).get("ticks") or 0),
        "usd_nq": (box or {}).get("usd_6e") or 0,
        "usd_mnq": (box or {}).get("usd_m6e") or 0,
    }
    if with_counts:
        out["n_orders"] = int((box or {}).get("n_orders") or 0)
        out["n_filled"] = int((box or {}).get("n_filled") or 0)
    return out


def _public_day(day):
    results = []
    for row in day.get("results") or []:
        item = dict(row)
        if "usd_6e" in item:
            item["usd_nq"] = item.pop("usd_6e")
        if "usd_m6e" in item:
            item["usd_mnq"] = item.pop("usd_m6e")
        results.append(item)
    out = {
        "date": day.get("date"),
        "book": "NQ",
        "phase": day.get("phase"),
        "day_type": day.get("day_type"),
        "day_type_label": day.get("day_type_label"),
        "reason": day.get("reason"),
        "no_trade": day.get("no_trade"),
        "orders_frozen": day.get("orders_frozen"),
        "frozen_at": day.get("frozen_at"),
        "orders": day.get("orders") or [],
        "results": results,
        "daily": _money_box(day.get("daily")),
        "cumulative": _money_box(day.get("cumulative"), with_counts=False),
        "window": day.get("window"),
        "upcoming": day.get("upcoming"),
        "separate_from_6e": True,
    }
    if day.get("refined_at"):
        out["refined_at"] = day["refined_at"]
    return out


def public_book(journal, cfg):
    scale = cfg.get("min_stop_scale") or {}
    days = [_public_day(day) for day in journal.get("days") or []]
    cumulative = _money_box(journal.get("cumulative"), with_counts=False)
    return {
        "instrument": "NQ",
        "micro": "MNQ",
        "symbol": cfg.get("symbol") or "NQ=F",
        "separate_from_6e": True,
        "no_backtest": True,
        "paper_start": str(cfg.get("paper_start") or "2026-12-10"),
        "fill": "conservative",
        "updated": journal.get("updated"),
        "window": "10:00–17:30 Europe/Paris",
        "min_stop_ticks": int(cfg["min_stop_ticks"]),
        "max_stop_ticks": int(cfg["max_stop_ticks"]),
        "min_stop_points": scale.get("points") or 20,
        "min_stop_usd_nq": scale.get("usd_nq") or 400,
        "min_stop_usd_mnq": scale.get("usd_mnq") or 40,
        "min_stop_rule": scale.get("rule") or "",
        "min_stop_scale": scale,
        "commission_round_trip_nq": 3,
        "commission_round_trip_mnq": 1.2,
        "max_trades_per_level": int(cfg.get("max_trades_per_level") or 3),
        "note": (
            "Livre papier Nasdaq, séparé du cumul 6E. Pas de backtest : le jugement se fait "
            "sur les séances à partir du 10 décembre 2026. Règles d'Erwan (rotation et retest LVN), "
            f"stop {cfg['min_stop_ticks']} ticks (plancher {cfg['min_stop_ticks']}, "
            f"plafond {cfg['max_stop_ticks']}, jamais au-delà), fenêtre 10:00–17:30 Paris, "
            "jours d'annonce tradés, jusqu'à 3 reprises par niveau. "
            "Frais 1,20 $ l'aller-retour sur 1×MNQ."
        ),
        "days": days,
        "cumulative": cumulative,
        "recap": {
            "book": "NQ",
            "separate_from_6e": True,
            "no_backtest": True,
            "paper_start": str(cfg.get("paper_start") or "2026-12-10"),
            "cumulative_usd_nq": cumulative["usd_nq"],
            "cumulative_usd_mnq": cumulative["usd_mnq"],
            "days": [
                {
                    "date": day["date"],
                    "phase": day["phase"],
                    "orders": len(day.get("orders") or []),
                    "usd_nq": (day.get("daily") or {}).get("usd_nq"),
                    "usd_mnq": (day.get("daily") or {}).get("usd_mnq"),
                }
                for day in days
            ],
        },
    }


def _chart(sessions, cfg):
    if not sessions:
        return None
    tick = float(cfg["tick_6e"])
    focus = sessions[-1]
    prior = sessions[-2] if len(sessions) > 1 else None
    ref = (prior or {}).get("tpo") or (prior or {}).get("profile") or {}
    return {
        "date": focus["date"].isoformat(),
        "contract": focus.get("contract"),
        "candles": aggregate(focus["bars"], 300, tick),
        "vwap": [
            {"time": point["t"], "value": price_of(point["v"], tick)}
            for point in focus.get("vwap") or []
        ],
        "levels": None if not ref else {
            "poc": price_of(ref.get("poc"), tick),
            "vah": price_of(ref.get("vah"), tick),
            "val": price_of(ref.get("val"), tick),
            "prior_date": prior["date"].isoformat() if prior else None,
        },
    }


def publish_nq(raw_bars, cfg=None, now=None, journal_path=None):
    """Figé le livre NQ et l'ajoute à data/journal.json sans toucher au cumul 6E."""
    cfg = cfg or load_nq_config()
    now = now or datetime.now(timezone.utc)
    plans, sessions, rolls = build_nq_plans(raw_bars, cfg, now=now)
    nq_root = ROOT / "data" / "nq"
    internal = update_journal(
        {"plans": plans},
        raw_bars,
        cfg,
        now=now,
        daily_dir=nq_root / "daily",
        journal_path=nq_root / "journal.json",
    )
    book = public_book(internal, cfg)
    main_path = Path(journal_path or ROOT / "data" / "journal.json")
    main = {}
    if main_path.exists():
        main = json.loads(main_path.read_text(encoding="utf-8"))
    main["nq"] = book
    main_path.parent.mkdir(parents=True, exist_ok=True)
    main_path.write_text(json.dumps(main, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    focus = sessions[-1] if sessions else None
    tick = float(cfg["tick_6e"])
    today = now.astimezone(ZoneInfo(cfg["timezone"])).date()
    plan = next((item for item in reversed(plans) if item["date"] <= today.isoformat()), None)
    quote = None
    if focus:
        quote = {
            "last": price_of(focus["close"], tick),
            "asof": datetime.fromtimestamp(focus["bars"][-1]["t"], timezone.utc).isoformat(),
            "session": focus["date"].isoformat(),
        }
    upcoming = next((roll for roll in rolls if roll["date"] >= (focus["date"] if focus else today)), None)
    snapshot = {
        "generated_at": now.astimezone(ZoneInfo(cfg["timezone"])).isoformat(),
        "instrument": "NQ",
        "symbol": "NQ=F",
        "no_backtest": True,
        "separate_from_6e": True,
        "quote": quote,
        "contract": {
            "name": contract_on(focus["date"], rolls) if focus else None,
            "next_roll": upcoming["date"].isoformat() if upcoming else None,
            "next_to": upcoming["to"] if upcoming else None,
        },
        "min_stop": cfg.get("min_stop_scale"),
        "plan": plan,
        "chart": _chart(sessions[-2:] if len(sessions) > 1 else sessions, cfg),
        "book": book,
    }
    (ROOT / "data" / "nq.json").write_text(
        json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return book, snapshot
