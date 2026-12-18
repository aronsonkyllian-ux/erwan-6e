"""Journal papier prospectif, séparé du backtest historique.

Chaque jour ouvré à partir de `paper_start` :
- dès que le profil de la veille est là, les ordres du lendemain sont figés
  (filet de nuit, même si le cron du matin manque) ;
- un passage à partir de 08:00 Europe/Paris et strictement avant la fenêtre
  (10:00) relit une fois le type de jour, le sens, les niveaux et le VAH/VAL
  asiatique sur le dernier cours, et note `refined_at` ;
- un passage suivant avant la fenêtre ne réécrit plus ce plan, sauf pour poser
  un VAH/VAL asiatique encore absent ;
- à partir de la fenêtre, on ne réécrit plus rien ;
- au règlement, les conditions sont lues sur les barres, dans l'ordre. Le sens
  tendance figé le matin est celui qui est rejoué.

Un marché fermé est un jour sans trade, connu à l'avance. Les annonces (CPI, NFP,
BCE, Fed) sont tradées. Au roll, les niveaux d'Erwan de l'autre échéance ne sont
pas repris. Un gel vide posé avant l'ouverture, que les règles actuelles ne
justifient plus, est retiré tant que la fenêtre n'a pas commencé.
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
    in_morning_refresh_window,
    ingest,
    morning_refresh_at,
    price_of,
    simulate,
    to_tick,
    window_bounds,
)

PAPER_HORIZON = date(2027, 3, 18)


def paper_block(day, rolls):
    """Jour sans trade connu à l'avance : marché fermé.

    Les annonces ne sautent plus la séance. Le roll n'est pas un gel vide :
    les ordres du jour écartent seulement le profil de l'autre échéance.
    `rolls` reste dans la signature pour les appelants.
    """
    del rolls
    bits = []
    for event in events_on(day):
        if event.get("closed"):
            bits.append(event.get("title") or "Marché fermé")
    if not bits:
        return None
    return {
        "day_type": "ferme",
        "day_type_label": "Marché fermé",
        "reason": "Pas de trade : " + " ; ".join(bits) + ".",
        "reasons": ["ferme"],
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
        "conditional", "preplace", "trend", "require_vwap", "family", "role", "role_label",
        "active_until", "one_group", "rr", "risk_ticks", "risk_usd_6e", "risk_usd_m6e",
        "scenarios", "confluence", "notes", "gate", "replay",
    )
    return {key: order.get(key) for key in keep if key in order or key in ("id", "setup", "label")}


def _result_rank(row):
    setup = str(row.get("setup") or "")
    family = row.get("family") or ""
    secondary = family == "asie" or setup.startswith("asian_") or row.get("role") == "secondaire"
    return 1 if secondary else 0


def _results_from_sim(orders, trades, states, tick):
    bases = {order["id"] for order in orders}
    rows = []
    seen = set()
    for trade in trades:
        base = str(trade["id"]).split("#")[0]
        if base not in bases:
            continue
        seen.add(base)
        rows.append({
            "id": trade["id"],
            "setup": trade.get("setup"),
            "label": trade.get("label"),
            "family": trade.get("family"),
            "role": "secondaire" if str(trade.get("setup") or "").startswith("asian_") or trade.get("family") == "asie" else "principale",
            "attempt": int(trade.get("attempt") or 1),
            "direction": "ACHAT" if trade["dir"] == 1 else "VENTE",
            "filled": True,
            "state": trade["reason"],
            "ticks": trade["pnl_ticks"],
            "usd_6e": trade["net_usd_6e"],
            "usd_m6e": trade["net_usd_m6e"],
            "entry": price_of(trade["entry"], tick),
            "exit": price_of(trade["exit"], tick),
            "entry_t": trade.get("entry_t"),
            "exit_t": trade.get("exit_t"),
            "sl": price_of(trade["sl"], tick),
            "tp": price_of(trade["tp"], tick),
        })
    for order in orders:
        if order["id"] in seen:
            continue
        rows.append({
            "id": order["id"],
            "setup": order.get("setup"),
            "label": order.get("label"),
            "family": order.get("family"),
            "role": order.get("role") or ("secondaire" if order.get("family") == "asie" else "principale"),
            "attempt": 0,
            "direction": order.get("direction"),
            "filled": False,
            "state": (states or {}).get(order["id"]) or "non exécuté",
            "ticks": 0,
            "usd_6e": 0.0,
            "usd_m6e": 0.0,
            "entry": order.get("entry"),
            "exit": None,
            "sl": order.get("sl"),
            "tp": order.get("tp"),
        })
    rows.sort(key=_result_rank)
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
    "anticipe": "Préparé la veille",
}


def _is_asian(order):
    return order.get("family") == "asie" or str(order.get("setup") or "").startswith("asian")


def _has_open_gate(orders):
    return any(order.get("gate") in ("inside", "outside") for order in orders)


def _freeze_from_plan(day, plan, now, cfg):
    raw = plan.get("orders") or []
    mode = plan.get("mode") or "inconnu"
    text = plan.get("text") or ""
    if mode in ("ferme", "trop_courte"):
        orders = []
    else:
        # La tendance n'est pas figée avec un prix : le règlement rejoue le scan.
        # Un roll retire déjà les niveaux de l'autre échéance du plan. Les ordres
        # qui restent (VAH/VAL asiatique du jour) sont conservés. On n'ajoute pas
        # la règle de tendance Erwan quand elle dépend du profil de l'autre échéance.
        orders = [_public_order(order) for order in raw if order.get("preplace") or order.get("gate") == "inside"]
        if mode != "roll":
            rule = plan.get("trend_rule")
            if rule:
                rule = dict(rule)
                rule.setdefault("role", "principale")
                rule.setdefault("role_label", "Stratégie principale")
                orders = [rule] + orders
        if cfg.get("asian_enabled") and not any(_is_asian(order) for order in orders):
            from .strategy import asian_replay_rule
            rule = plan.get("asian_rule") or asian_replay_rule(cfg)
            if rule:
                orders.append(dict(rule))
        elif plan.get("asian_rule") and not any(_is_asian(order) for order in orders):
            orders.append(dict(plan["asian_rule"]))
        orders.sort(key=_result_rank)
    no_trade = len(orders) == 0
    doc = _base(
        day, now, mode, MODE_LABEL.get(mode, mode),
        text or None,
        [mode] if no_trade else [],
        no_trade, orders,
    )
    if plan.get("prior_va"):
        doc["prior_va"] = dict(plan["prior_va"])
    if plan.get("prepared_from"):
        doc["prepared_from"] = plan["prepared_from"]
    doc["provisional"] = bool(plan.get("provisional"))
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


def _order_signature(order):
    return (
        order.get("id"), order.get("setup"), order.get("entry"), order.get("sl"),
        order.get("tp"), order.get("direction"), order.get("gate"), bool(order.get("replay")),
    )


def _same_plan(existing, new_doc):
    if existing.get("day_type") != new_doc.get("day_type"):
        return False
    if (existing.get("reason") or "") != (new_doc.get("reason") or ""):
        return False
    return _same_orders(existing.get("orders") or [], new_doc.get("orders") or [])


def _aware(value, tz):
    if not value:
        return None
    try:
        when = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(tz)


def _morning_locked(existing, day, cfg):
    """Un gel ou un rafraîchissement déjà posé à partir de 08:00 ne bouge plus."""
    start = morning_refresh_at(day, cfg)
    for key in ("refined_at", "frozen_at"):
        when = _aware(existing.get(key), start.tzinfo)
        if when is not None and when.date() == day and when >= start:
            return True
    return False


def _same_orders(left, right):
    return [_order_signature(order) for order in left] == [_order_signature(order) for order in right]


def _concrete_asian(orders):
    return [
        order for order in orders
        if _is_asian(order) and not order.get("replay") and order.get("entry") is not None
    ]


def _asian_lines(orders):
    return [order for order in orders if _is_asian(order)]


def _keep_known_prices(old_orders, new_orders):
    old_by_id = {order.get("id"): order for order in old_orders}
    merged = []
    for order in new_orders:
        previous = old_by_id.get(order.get("id"))
        if previous is not None and previous.get("entry") is not None and order.get("entry") is not None:
            merged.append(previous)
        else:
            merged.append(order)
    return merged


def _lock_primary_refresh_asian(old_orders, new_orders):
    """Un prix déjà définitif ne bouge plus. Seul le livre asiatique peut se préciser."""
    merged = [order for order in old_orders if not _is_asian(order)]
    concrete = _concrete_asian(new_orders)
    if concrete:
        merged.extend(concrete)
    else:
        merged.extend(_asian_lines(old_orders))
        if not _asian_lines(merged):
            merged.extend(_asian_lines(new_orders))
    return merged


def _resolve_open_gate(old_orders, new_orders):
    """L'ouverture est connue : on ne garde que la branche qui s'applique."""
    primary = [order for order in new_orders if not _is_asian(order)]
    asian = _concrete_asian(new_orders) or _asian_lines(new_orders) or _asian_lines(old_orders)
    return primary + asian


def _refine(existing, new_doc, now):
    """Avant 10:00, un passage peut préciser le gel. Après, le fichier ne change plus."""
    old_orders = list(existing.get("orders") or [])
    new_orders = list(new_doc.get("orders") or [])
    if existing.get("provisional"):
        merged = new_orders
    elif _has_open_gate(old_orders) and not _has_open_gate(new_orders):
        merged = _resolve_open_gate(old_orders, new_orders)
    elif _has_open_gate(old_orders):
        merged = _keep_known_prices(old_orders, new_orders)
    else:
        merged = _lock_primary_refresh_asian(old_orders, new_orders)
    if _same_orders(old_orders, merged) and not existing.get("provisional"):
        return existing
    refined = dict(new_doc)
    refined["orders"] = merged
    refined["frozen_at"] = existing.get("frozen_at") or new_doc.get("frozen_at")
    refined["refined_at"] = now.isoformat()
    refined["no_trade"] = len(merged) == 0
    refined["results"] = []
    refined["results_locked"] = len(merged) == 0
    refined["results_provisional"] = False
    refined["settled_at"] = now.isoformat() if len(merged) == 0 else None
    refined["reasons"] = [] if merged else list(new_doc.get("reasons") or [])
    refined["provisional"] = bool(new_doc.get("provisional"))
    if existing.get("prior_va") and "prior_va" not in refined:
        refined["prior_va"] = existing["prior_va"]
    if existing.get("prepared_from") and "prepared_from" not in refined:
        refined["prepared_from"] = existing["prepared_from"]
    if existing.get("rules_from"):
        refined["rules_from"] = existing["rules_from"]
    if existing.get("window"):
        refined["window"] = existing["window"]
    return refined


def _refresh_morning(existing, new_doc, now):
    """08:00 inclus, avant la fenêtre : le plan du jour est recalculé une fois."""
    if _same_plan(existing, new_doc):
        stamped = dict(existing)
        stamped["refined_at"] = now.isoformat()
        return stamped
    refreshed = dict(new_doc)
    refreshed["orders"] = list(new_doc.get("orders") or [])
    refreshed["frozen_at"] = existing.get("frozen_at") or new_doc.get("frozen_at")
    refreshed["refined_at"] = now.isoformat()
    if existing.get("rules_from"):
        refreshed["rules_from"] = existing["rules_from"]
    if existing.get("window"):
        refreshed["window"] = existing["window"]
    if existing.get("prepared_from") and not refreshed.get("prepared_from"):
        refreshed["prepared_from"] = existing["prepared_from"]
    if existing.get("prior_va") and not refreshed.get("prior_va"):
        refreshed["prior_va"] = existing["prior_va"]
    return refreshed


def _fill_missing_asian(existing, new_orders, now):
    """Le matin a déjà figé le type de jour. On ne pose l'asiatique que s'il manque."""
    old_orders = list(existing.get("orders") or [])
    if _concrete_asian(old_orders) or not _concrete_asian(new_orders):
        return existing
    merged = [order for order in old_orders if not _is_asian(order)]
    merged.extend(_concrete_asian(new_orders))
    merged.sort(key=_result_rank)
    refined = dict(existing)
    refined["orders"] = merged
    refined["refined_at"] = now.isoformat()
    refined["no_trade"] = len(merged) == 0
    refined["reasons"] = [] if merged else list(existing.get("reasons") or [])
    refined["results"] = []
    refined["results_locked"] = False
    refined["results_provisional"] = False
    refined["settled_at"] = None
    refined["daily"] = _zero_daily(len(merged))
    return refined


def _rules_note(cfg):
    effective = str(cfg.get("rules_effective") or "2026-12-10")
    window = cfg.get("trading_window") or {}
    cap = int(cfg.get("max_trades_per_level") or 1)
    per_side = float(cfg.get("commission_6e") or 1.5)
    rt = round(2 * per_side, 2)
    rt_txt = str(int(rt)) if rt == int(rt) else str(rt).replace(".", ",")
    side_txt = str(int(per_side)) if per_side == int(per_side) else str(per_side).replace(".", ",")
    return (
        f"À partir du {effective} : frais {rt_txt} $ l'aller-retour sur 1 contrat 6E "
        f"({side_txt} $ par côté). Stratégie principale : règles d'Erwan "
        f"(stop plancher {cfg.get('min_stop_ticks')} ticks, fenêtre "
        f"{window.get('start', '10:00')}–{window.get('end', '17:30')}, rotation et retest LVN). "
        "Stratégie secondaire : VAH/VAL asiatique à partir de 10:00. "
        f"Jusqu'à {cap} trades par niveau et par jour, une seule position ouverte à la fois. "
        "Les jours de news (NFP, CPI, FOMC, BCE) sont tradés. Au roll, le profil de l'autre échéance n'est pas repris. "
        "Les séances déjà commencées ne sont pas réécrites."
    )


def _purge_stale_freezes(daily_dir, now, cfg, rolls):
    """Retire un gel vide d'avant l'ouverture si les règles actuelles ne le justifient plus."""
    now_ts = int(now.timestamp())
    for path in list(Path(daily_dir).glob("*.json")):
        try:
            day = date.fromisoformat(path.stem)
        except ValueError:
            continue
        existing = _load(path)
        if not existing or not existing.get("no_trade") or existing.get("orders"):
            continue
        w0, _w1 = window_bounds(day, cfg)
        if now_ts >= w0:
            continue
        block = paper_block(day, rolls)
        if block and existing.get("day_type") == block.get("day_type"):
            continue
        path.unlink()


def _session_open_price(tick_bars, day, cfg, tick):
    for session in group_sessions(tick_bars, cfg):
        if session["date"] == day and session["bars"]:
            return price_of(session["bars"][0]["o"], tick)
    return None


def _apply_open_gate(doc, day, tick_bars, cfg, tick):
    """Choisit rotation ou tendance selon l'ouverture. Ne invente rien si l'ouverture est inconnue."""
    orders = list(doc.get("orders") or [])
    if not _has_open_gate(orders):
        return orders, []
    prior = doc.get("prior_va") or {}
    open_px = _session_open_price(tick_bars, day, cfg, tick)
    val = prior.get("val")
    vah = prior.get("vah")
    if open_px is None or val is None or vah is None:
        skipped = [order for order in orders if order.get("gate") in ("inside", "outside")]
        kept = [order for order in orders if order.get("gate") not in ("inside", "outside")]
        return kept, skipped
    inside = float(val) <= float(open_px) <= float(vah)
    want = "inside" if inside else "outside"
    kept = []
    skipped = []
    for order in orders:
        gate = order.get("gate")
        if gate in ("inside", "outside") and gate != want:
            skipped.append(order)
        else:
            kept.append(order)
    return kept, skipped


def _replay_trade_row(trade, tick):
    asian = trade.get("family") == "asie" or str(trade.get("setup") or "").startswith("asian")
    return {
        "id": trade["id"],
        "setup": trade.get("setup"),
        "label": trade.get("label"),
        "family": trade.get("family") or ("asie" if asian else "tendance"),
        "role": "secondaire" if asian else "principale",
        "attempt": int(trade.get("attempt") or 1),
        "direction": "ACHAT" if trade["dir"] == 1 else "VENTE",
        "filled": True,
        "state": trade["reason"],
        "ticks": trade["pnl_ticks"],
        "usd_6e": trade["net_usd_6e"],
        "usd_m6e": trade["net_usd_m6e"],
        "entry": price_of(trade["entry"], tick),
        "exit": price_of(trade["exit"], tick),
        "entry_t": trade.get("entry_t"),
        "exit_t": trade.get("exit_t"),
        "sl": price_of(trade["sl"], tick),
        "tp": price_of(trade["tp"], tick),
    }


def _unfilled_row(order, state):
    return {
        "id": order.get("id"),
        "setup": order.get("setup"),
        "label": order.get("label"),
        "family": order.get("family"),
        "role": order.get("role") or ("secondaire" if _is_asian(order) else "principale"),
        "attempt": 0,
        "direction": order.get("direction"),
        "filled": False,
        "state": state,
        "ticks": 0,
        "usd_6e": 0.0,
        "usd_m6e": 0.0,
        "entry": order.get("entry"),
        "exit": None,
        "sl": order.get("sl"),
        "tp": order.get("tp"),
    }


def _journal_days(today, rolls, start, plans):
    days = _dates(today, rolls, start)
    known = set(days)
    for iso in plans:
        try:
            day = date.fromisoformat(str(iso)[:10])
        except ValueError:
            continue
        if day not in known and day.weekday() < 5 and day >= start:
            days.append(day)
            known.add(day)
    days.sort()
    return days


def update_journal(site, raw_bars, cfg, now=None, daily_dir=None, journal_path=None):
    """Met à jour le journal.

    Le gel de nuit tient si le matin ne passe pas. Entre 08:00 et la fenêtre,
    un passage relit le plan une fois. À partir de la fenêtre, plus rien ne change.
    """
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
    _purge_stale_freezes(daily_dir, now, cfg, rolls)

    tick_bars = ingest(raw_bars, tick)
    bars_by_date = {session["date"]: session["bars"] for session in group_sessions(tick_bars, cfg)}
    plans = {plan["date"]: plan for plan in (site.get("plans") or [])}

    cum_ticks = 0
    cum6 = 0.0
    cumm = 0.0
    rows = []
    for day in _journal_days(today, rolls, start, plans):
        path = daily_dir / f"{day.isoformat()}.json"
        existing = _load(path)
        window = window_bounds(day, cfg)
        block = paper_block(day, rolls)
        plan = plans.get(day.isoformat())
        if existing and existing.get("window"):
            window = (
                int(datetime.fromisoformat(existing["window"]["start"]).timestamp()),
                int(datetime.fromisoformat(existing["window"]["end"]).timestamp()),
            )
        if existing and existing.get("orders_frozen") and now_ts >= window[0]:
            doc = existing
        elif existing and existing.get("orders_frozen") and now_ts < window[0] and not existing.get("results_locked") and plan:
            new_doc = _freeze_from_plan(day, plan, now, cfg)
            if in_morning_refresh_window(now, day, cfg, window[0]) and not _morning_locked(existing, day, cfg):
                doc = _refresh_morning(existing, new_doc, now)
            elif _morning_locked(existing, day, cfg):
                doc = _fill_missing_asian(existing, new_doc.get("orders") or [], now)
            else:
                doc = _refine(existing, new_doc, now)
        elif existing and existing.get("orders_frozen"):
            doc = existing
        elif block:
            doc = _from_block(day, now, block)
        elif now_ts >= window[0]:
            doc = _missed(day, now, plan)
        elif plan:
            doc = _freeze_from_plan(day, plan, now, cfg)
        else:
            continue
        effective = str(cfg.get("rules_effective") or "2026-12-10")
        if not (existing and existing.get("orders_frozen")) and day.isoformat() >= effective:
            doc["rules_from"] = effective

        if (
            doc.get("orders_frozen")
            and not doc.get("results_locked")
            and doc.get("orders")
            and now_ts >= window[1]
        ):
            selected, skipped = _apply_open_gate(doc, day, tick_bars, cfg, tick)
            engine_orders = [
                _order_for_engine(order, tick) for order in selected if not order.get("replay")
            ]
            wants_trend = any(order.get("replay") and not _is_asian(order) for order in selected)
            wants_asian = any(order.get("replay") and _is_asian(order) for order in selected)
            if wants_trend:
                from .strategy import replay_trend_orders
                rule = next(order for order in selected if order.get("replay") and not _is_asian(order))
                engine_orders.extend(
                    replay_trend_orders(tick_bars, day, cfg, direction=rule.get("direction"))
                )
            if wants_asian:
                from .strategy import replay_asian_orders
                engine_orders.extend(replay_asian_orders(tick_bars, day, cfg))
            trades, states, _open = simulate(
                engine_orders,
                bars_by_date.get(day) or [],
                cfg,
                "conservative",
                window,
                blackouts_for(day, cfg),
                True,
            )
            plain = [order for order in selected if not order.get("replay")]
            doc["results"] = _results_from_sim(plain, trades, states, tick)
            extra = []
            seen = {order["id"] for order in plain}
            for trade in trades:
                base = str(trade["id"]).split("#")[0]
                if base in seen:
                    continue
                family = trade.get("family")
                setup = str(trade.get("setup") or "")
                if family in ("tendance", "asie") or setup == "lvn" or setup.startswith("asian"):
                    extra.append(_replay_trade_row(trade, tick))
                    seen.add(base)
            if wants_trend and not any(
                row.get("family") == "tendance" or row.get("setup") == "lvn" for row in extra
            ):
                rule = next(order for order in selected if order.get("replay") and not _is_asian(order))
                extra.append(_unfilled_row(rule, "pas de cassure confirmée"))
            if wants_asian and not any(_is_asian(row) for row in extra):
                rule = next(order for order in selected if order.get("replay") and _is_asian(order))
                extra.append(_unfilled_row(rule, "pas de niveau asiatique"))
            for order in skipped:
                extra.append(_unfilled_row(order, "condition non remplie (ouverture)"))
            if extra:
                doc["results"] = sorted(extra + doc["results"], key=_result_rank)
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
            "date": str(cfg.get("rules_effective") or "2026-12-10"),
            "note": _rules_note(cfg),
        },
        "note": (
            "Journal papier prospectif. Les ordres du lendemain sont figés dès que le profil "
            "de la veille est là : c'est le filet de nuit. Un passage entre 08:00 et 10:00 "
            "Europe/Paris relit une fois le type de jour, le sens et les niveaux sur le "
            "dernier cours, et note refined_at. Un passage après 10:00 ne les change plus. "
            "Ce qui dépend encore de la séance asiatique est une condition, rejouée sur les "
            "barres dans l'ordre. Le sens tendance figé le matin est celui du règlement. "
            "Les résultats utilisent le fill conservateur. "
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
    previous = _load(journal_path)
    if previous and "nq" in previous:
        journal["nq"] = previous["nq"]
    _write(journal_path, journal)
    return journal
