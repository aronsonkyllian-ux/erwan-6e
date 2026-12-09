"""Journal papier prospectif, séparé du backtest historique.

Chaque jour ouvré à partir de `paper_start` :
- avant la fenêtre (09:00 Paris par défaut), les ordres sont figés ;
- après, on ne les réécrit plus ;
- après la fenêtre, on les simule sur les vraies barres (fill conservateur).

Un jour de roll, de marché fermé, ou d'annonce du calendrier (CPI, NFP, BCE, Fed…)
est un jour sans trade : la décision est connue avant l'ouverture, elle est
enregistrée tout de suite. Le 10 déc. 2026 (CPI 14:30 et roll 6EZ26 → 6EH27)
en fait partie.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .core import (
    blackouts_for,
    build_rolls,
    events_on,
    group_sessions,
    ingest,
    is_closed_day,
    is_roll_day,
    price_of,
    roll_on,
    simulate,
    to_tick,
    window_bounds,
)

PAPER_HORIZON = date(2027, 3, 18)


def paper_block(day, rolls):
    """Jour sans trade connu à l'avance (roll, fermeture, annonce du calendrier)."""
    tags = []
    bits = []
    roll = roll_on(day, rolls)
    if roll or is_roll_day(day, rolls):
        tags.append("roll")
        if roll:
            bits.append(f"roll {roll['from']} → {roll['to']}")
        else:
            bits.append("roll de contrat")
    closed = False
    for event in events_on(day):
        if event.get("closed"):
            closed = True
            bits.append(event["title"])
        elif event.get("blackout"):
            tags.append("news")
            when = event.get("time")
            bits.append(f"{event['title']}" + (f" à {when} Paris" if when else ""))
        elif event.get("early_close"):
            continue
    if closed:
        tags.append("ferme")
    if not tags:
        return None
    ordered = []
    for tag in tags:
        if tag not in ordered:
            ordered.append(tag)
    if "roll" in ordered and "news" in ordered:
        day_type, label = "roll+news", "Roll + news"
    elif "roll" in ordered:
        day_type, label = "roll", "Roll"
    elif "ferme" in ordered:
        day_type, label = "ferme", "Marché fermé"
    else:
        day_type, label = "news", "News"
    return {
        "day_type": day_type,
        "day_type_label": label,
        "reason": "Pas de trade : " + " ; ".join(bits) + ".",
        "reasons": ordered,
    }


def _parse_day(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    return date.fromisoformat(str(value)[:10])


def _load(path):
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.write_text(text, encoding="utf-8")
    return True


def _totals(results):
    ticks = 0
    usd6 = 0.0
    usdm = 0.0
    filled = 0
    for row in results:
        if row.get("filled"):
            filled += 1
            ticks += int(row.get("ticks") or 0)
            usd6 += float(row.get("usd_6e") or 0)
            usdm += float(row.get("usd_m6e") or 0)
    return {
        "ticks": ticks,
        "usd_6e": round(usd6, 2),
        "usd_m6e": round(usdm, 2),
        "n_orders": len(results),
        "n_filled": filled,
    }


def _zero_daily(n_orders=0):
    return {"ticks": 0, "usd_6e": 0.0, "usd_m6e": 0.0, "n_orders": n_orders, "n_filled": 0}


def _order_for_engine(order, tick):
    if order.get("trend"):
        direction = order.get("direction")
        return {
            "id": order["id"],
            "setup": order.get("setup") or "lvn",
            "label": order.get("label"),
            "preplace": False,
            "conditional": True,
            "trend": True,
            "require_vwap": True,
            "family": order.get("family") or "tendance",
            "dir": 1 if direction == "ACHAT" else -1,
            "entry": to_tick(order["entry"], tick),
            "sl": to_tick(order["sl"], tick),
            "tp": to_tick(order["tp"], tick),
            "level": to_tick(order["level"], tick) if order.get("level") is not None else to_tick(order["entry"], tick),
        }
    if order.get("conditional"):
        sides = {}
        for scenario in order.get("scenarios") or []:
            key = "long" if scenario.get("direction") == "ACHAT" else "short"
            sides[key] = {
                "dir": 1 if key == "long" else -1,
                "entry": to_tick(scenario["entry"], tick),
                "sl": to_tick(scenario["sl"], tick),
                "tp": to_tick(scenario["tp"], tick),
            }
        return {
            "id": order["id"],
            "setup": order.get("setup"),
            "label": order.get("label"),
            "preplace": True,
            "conditional": True,
            "level": to_tick(order["level"], tick) if order.get("level") is not None else None,
            "sides": sides,
        }
    direction = order.get("direction")
    return {
        "id": order["id"],
        "setup": order.get("setup"),
        "label": order.get("label"),
        "preplace": True,
        "conditional": False,
        "dir": 1 if direction == "ACHAT" else -1,
        "entry": to_tick(order["entry"], tick),
        "sl": to_tick(order["sl"], tick),
        "tp": to_tick(order["tp"], tick),
        "level": to_tick(order["level"], tick) if order.get("level") is not None else None,
        "family": order.get("family") or "rotation",
        "active_until": order.get("active_until"),
        "one_group": order.get("one_group"),
    }


def _public_order(order):
    keep = (
        "id", "setup", "label", "direction", "entry", "sl", "tp", "level",
        "conditional", "preplace", "trend", "require_vwap", "family",
        "active_until", "one_group", "rr", "risk_ticks", "risk_usd_6e", "risk_usd_m6e",
        "scenarios", "confluence", "notes",
    )
    return {key: order.get(key) for key in keep if key in order or key in ("id", "setup", "label")}


def _results_from_sim(orders, trades, states, tick):
    by_id = {trade["id"]: trade for trade in trades}
    rows = []
    for order in orders:
        trade = by_id.get(order["id"])
        state = (states or {}).get(order["id"])
        if trade:
            rows.append({
                "id": order["id"],
                "setup": order.get("setup"),
                "label": order.get("label"),
                "direction": "ACHAT" if trade["dir"] == 1 else "VENTE",
                "filled": True,
                "state": trade["reason"],
                "ticks": trade["pnl_ticks"],
                "usd_6e": trade["net_usd_6e"],
                "usd_m6e": trade["net_usd_m6e"],
                "entry": price_of(trade["entry"], tick),
                "exit": price_of(trade["exit"], tick),
                "sl": price_of(trade["sl"], tick),
                "tp": price_of(trade["tp"], tick),
            })
        else:
            rows.append({
                "id": order["id"],
                "setup": order.get("setup"),
                "label": order.get("label"),
                "direction": order.get("direction"),
                "filled": False,
                "state": state or "non exécuté",
                "ticks": 0,
                "usd_6e": 0.0,
                "usd_m6e": 0.0,
                "entry": order.get("entry"),
                "exit": None,
                "sl": order.get("sl"),
                "tp": order.get("tp"),
            })
    return rows


def _bars_cover(bars, window_end):
    if not bars:
        return False
    return max(bar["t"] for bar in bars) >= window_end - 5 * 60


def _phase(doc, day, today, now_ts, w0, w1):
    if doc.get("no_trade") and doc.get("orders_frozen"):
        return "sans_trade"
    if day > today:
        return "prevu"
    if doc.get("results_locked"):
        return "regle"
    if now_ts < w0:
        return "fige"
    if now_ts < w1:
        return "en_seance"
    if doc.get("results_provisional"):
        return "provisoire"
    return "en_seance"


def _base(day, now, day_type, label, reason, reasons, no_trade, orders):
    return {
        "date": day.isoformat(),
        "paper": True,
        "fill": "conservative",
        "day_type": day_type,
        "day_type_label": label,
        "reason": reason,
        "reasons": reasons,
        "no_trade": no_trade,
        "orders_frozen": True,
        "frozen_at": now.isoformat(),
        "orders": orders,
        "results": [],
        "results_locked": False,
        "results_provisional": False,
        "settled_at": None,
        "daily": _zero_daily(len(orders)),
    }


MODE_LABEL = {
    "rotation": "Rotation",
    "desequilibre": "Déséquilibré",
    "indefini": "Indéfini",
    "sans_veille": "Sans veille",
    "roll": "Roll",
    "ferme": "Marché fermé",
    "trop_courte": "Séance trop courte",
    "news": "News",
    "roll+news": "Roll + news",
    "gel_manque": "Gel manqué",
}


def _freeze_from_plan(day, plan, now):
    raw = plan.get("orders") or []
    mode = plan.get("mode") or "inconnu"
    text = plan.get("text") or ""
    if mode in ("roll", "ferme", "trop_courte"):
        orders = []
    else:
        # La tendance n'est pas figée avec un prix : le règlement rejoue le scan.
        orders = [_public_order(order) for order in raw if order.get("preplace")]
        rule = plan.get("trend_rule")
        if rule:
            orders = [rule] + orders
    no_trade = len(orders) == 0
    doc = _base(
        day, now, mode, MODE_LABEL.get(mode, mode),
        text if no_trade else None,
        [mode] if no_trade else [],
        no_trade, orders,
    )
    if no_trade:
        doc["results_locked"] = True
        doc["settled_at"] = now.isoformat()
    return doc


def _missed(day, now, plan):
    mode = (plan or {}).get("mode") or "gel_manque"
    doc = _base(
        day, now, mode, MODE_LABEL.get(mode, "Gel manqué"),
        "Gel manqué : le calcul n'a pas tourné avant l'ouverture de la fenêtre. Aucun ordre n'est posé après coup.",
        ["gel_manque"],
        True, [],
    )
    doc["results_locked"] = True
    doc["settled_at"] = now.isoformat()
    return doc


def _from_block(day, now, block):
    doc = _base(day, now, block["day_type"], block["day_type_label"], block["reason"], block["reasons"], True, [])
    doc["results_locked"] = True
    doc["settled_at"] = now.isoformat()
    return doc


def _dates(today, rolls, start):
    found = []
    cursor = start
    last = max(today, PAPER_HORIZON)
    while cursor <= last:
        if cursor.weekday() < 5:
            blocked = paper_block(cursor, rolls) is not None
            if blocked or start <= cursor <= today:
                found.append(cursor)
        cursor += timedelta(days=1)
    return found


def _asian_ready(now, cfg):
    """Le gel attend la fin du profil asiatique (08:00) quand ce setup est retenu."""
    if not cfg.get("asian_enabled"):
        return True
    end = (cfg.get("asian_session") or {}).get("end") or "08:00"
    hour, minute = (int(part) for part in str(end).split(":"))
    return now.hour * 60 + now.minute >= hour * 60 + minute


def _rules_note(cfg):
    effective = str(cfg.get("rules_effective") or "2026-12-11")
    window = cfg.get("trading_window") or {}
    asian = (
        " Le setup asiatique (plus haut / plus bas 01:00–08:00, un trade) est dans les ordres du jour."
        if cfg.get("asian_enabled")
        else " Le setup asiatique a été testé et n'est pas dans les ordres du jour."
    )
    return (
        f"À partir du {effective} : fenêtre {window.get('start', '10:00')}–{window.get('end', '17:30')}, "
        f"stop plancher {cfg.get('min_stop_ticks')} ticks, jours NFP, CPI, FOMC et BCE sautés en entier, "
        "setup tendance conditionnel (si cassure confirmée + retest du LVN côté VWAP)."
        + asian
        + " Les jours déjà figés ne sont pas réécrits."
    )


def update_journal(site, raw_bars, cfg, now=None, daily_dir=None, journal_path=None):
    """Met à jour data/daily/<date>.json et data/journal.json. Ne réécrit jamais des ordres figés."""
    tz = ZoneInfo(cfg["timezone"])
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(tz)
    today = now.date()
    now_ts = int(now.timestamp())
    start = _parse_day(cfg.get("paper_start") or "2026-12-10")
    tick = float(cfg["tick_6e"])
    rolls = build_rolls()
    root = Path(__file__).resolve().parents[1]
    daily_dir = Path(daily_dir or root / "data" / "daily")
    journal_path = Path(journal_path or root / "data" / "journal.json")
    daily_dir.mkdir(parents=True, exist_ok=True)

    tick_bars = ingest(raw_bars, tick)
    bars_by_date = {session["date"]: session["bars"] for session in group_sessions(tick_bars, cfg)}
    plans = {plan["date"]: plan for plan in (site.get("plans") or [])}

    cum_ticks = 0
    cum6 = 0.0
    cumm = 0.0
    rows = []
    for day in _dates(today, rolls, start):
        path = daily_dir / f"{day.isoformat()}.json"
        existing = _load(path)
        window = window_bounds(day, cfg)
        block = paper_block(day, rolls)
        plan = plans.get(day.isoformat())
        if existing and existing.get("orders_frozen"):
            doc = existing
            if existing.get("window"):
                window = (
                    int(datetime.fromisoformat(existing["window"]["start"]).timestamp()),
                    int(datetime.fromisoformat(existing["window"]["end"]).timestamp()),
                )
        elif block:
            doc = _from_block(day, now, block)
        elif now_ts >= window[0]:
            doc = _missed(day, now, plan)
        elif bars_by_date.get(day) and plan:
            if day == today and not _asian_ready(now, cfg):
                continue
            doc = _freeze_from_plan(day, plan, now)
        elif bars_by_date.get(day) and not plan:
            doc = _missed(day, now, None)
        else:
            continue
        effective = str(cfg.get("rules_effective") or "2026-12-11")
        if not (existing and existing.get("orders_frozen")) and day.isoformat() >= effective:
            doc["rules_from"] = effective

        if (
            doc.get("orders_frozen")
            and not doc.get("results_locked")
            and doc.get("orders")
            and now_ts >= window[1]
        ):
            engine_orders = [
                _order_for_engine(order, tick) for order in doc["orders"] if not order.get("replay")
            ]
            if any(order.get("replay") for order in doc["orders"]):
                from .strategy import replay_trend_orders
                engine_orders.extend(replay_trend_orders(tick_bars, day, cfg))
            trades, states, _open = simulate(
                engine_orders,
                bars_by_date.get(day) or [],
                cfg,
                "conservative",
                window,
                blackouts_for(day, cfg),
                True,
            )
            plain = [order for order in doc["orders"] if not order.get("replay")]
            doc["results"] = _results_from_sim(plain, trades, states, tick)
            if any(order.get("replay") for order in doc["orders"]):
                trend_rows = []
                for trade in trades:
                    if trade.get("family") == "tendance" or trade.get("setup") == "lvn":
                        trend_rows.append({
                            "id": trade["id"],
                            "setup": trade.get("setup"),
                            "label": trade.get("label"),
                            "direction": "ACHAT" if trade["dir"] == 1 else "VENTE",
                            "filled": True,
                            "state": trade["reason"],
                            "ticks": trade["pnl_ticks"],
                            "usd_6e": trade["net_usd_6e"],
                            "usd_m6e": trade["net_usd_m6e"],
                            "entry": price_of(trade["entry"], tick),
                            "exit": price_of(trade["exit"], tick),
                            "sl": price_of(trade["sl"], tick),
                            "tp": price_of(trade["tp"], tick),
                        })
                if not trend_rows:
                    rule = next(order for order in doc["orders"] if order.get("replay"))
                    trend_rows.append({
                        "id": rule.get("id"),
                        "setup": "lvn",
                        "label": rule.get("label"),
                        "direction": rule.get("direction"),
                        "filled": False,
                        "state": "pas de cassure confirmée",
                        "ticks": 0,
                        "usd_6e": 0.0,
                        "usd_m6e": 0.0,
                        "entry": None,
                        "exit": None,
                        "sl": None,
                        "tp": None,
                    })
                doc["results"] = trend_rows + doc["results"]
            doc["daily"] = _totals(doc["results"])
            if _bars_cover(bars_by_date.get(day) or [], window[1]) or now_ts >= window[1] + 30 * 60:
                doc["results_locked"] = True
                doc["results_provisional"] = False
                doc["settled_at"] = now.isoformat()
            else:
                doc["results_provisional"] = True

        doc["phase"] = _phase(doc, day, today, now_ts, window[0], window[1])
        doc["upcoming"] = day > today
        if not (existing and existing.get("orders_frozen") and existing.get("window")):
            doc["window"] = {
                "start": datetime.fromtimestamp(window[0], tz).isoformat(),
                "end": datetime.fromtimestamp(window[1], tz).isoformat(),
            }
        if day <= today and (doc.get("results_locked") or doc.get("no_trade")):
            daily = doc.get("daily") or _zero_daily()
            cum_ticks += int(daily.get("ticks") or 0)
            cum6 += float(daily.get("usd_6e") or 0)
            cumm += float(daily.get("usd_m6e") or 0)
        doc["cumulative"] = {
            "ticks": cum_ticks,
            "usd_6e": round(cum6, 2),
            "usd_m6e": round(cumm, 2),
        }
        doc["separate_from_backtest"] = True
        _write(path, doc)
        rows.append(doc)

    journal = {
        "updated": now.isoformat(),
        "paper_start": start.isoformat(),
        "fill": "conservative",
        "separate_from_backtest": True,
        "rules_change": {
            "date": str(cfg.get("rules_effective") or "2026-12-11"),
            "note": _rules_note(cfg),
        },
        "note": (
            "Journal papier prospectif. Les ordres sont figés avant la fenêtre et ne sont pas "
            "recalculés ensuite. Les résultats utilisent le fill conservateur. "
            "Ce n'est pas le backtest historique. "
            + _rules_note(cfg)
        ),
        "days": rows,
        "cumulative": {
            "ticks": cum_ticks,
            "usd_6e": round(cum6, 2),
            "usd_m6e": round(cumm, 2),
        },
    }
    _write(journal_path, journal)
    return journal
