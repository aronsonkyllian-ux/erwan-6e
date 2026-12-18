"""Setups ajoutés le 11 décembre 2026 : tendance (LVN) et matin asiatique.

La tendance reprend le cas « ouverture hors value area ». Les LVN sont ceux
de la veille (connus avant l'ouverture). Le simulateur n'arme l'ordre qu'à
la clôture qui confirme la cassure, du bon côté du VWAP, et ne le remplit
qu'à une barre suivante.

La séance asiatique est 01:00–08:00 Europe/Paris : ça couvre le cash de
Tokyo (09:00–15:00 JST) hiver comme été. Le VWAP des bandes est ancré à
00:00 Paris et figé à 08:00, donc connu avant toute entrée. L'objectif est
le plus proche entre le POC asiatique et ce VWAP, à au moins 10 ticks.
Un seul trade asiatique par jour. Un simple toucher du niveau entre 08:00
et le début de la fenêtre ne l'annule pas, sauf si
`asian_disqualify_early_touch` est vrai.
"""

from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

from .core import (
    _confluence,
    build_profile,
    hit_sl,
    is_news_skip_day,
    parse_hm,
    pick_target,
    simulate,
    structural_stop,
    summarize,
)


ASIAN_DEFINITION = (
    "Séance asiatique 01:00–08:00 Europe/Paris (cash Tokyo, hiver et été). "
    "Profil 4 ticks, value area 70 %. VWAP ancré à 00:00 Paris, figé à 08:00. "
    "Fade du premier retest jusqu'à 12:00 : achat du plus bas, vente du plus haut. "
    "Stop = plancher de ticks derrière l'entrée. Objectif = le plus proche du POC "
    "asiatique et du VWAP, au moins 10 ticks. Un seul trade par jour. "
    "Les 30 sep. 2026 (barres dès 06:05) et 27 nov. 2026 (rien avant 15:30) "
    "n'ont pas de séance asiatique utilisable : ils sont sautés, comme tout jour "
    "dont les barres ne couvrent pas 01:00–08:00."
)


def _epoch(day, hm, tz):
    hour, minute = parse_hm(hm)
    return int(datetime.combine(day, time(hour, minute), tzinfo=tz).timestamp())


def _vwap_sigma(bars):
    if not bars:
        return None, None
    num = 0.0
    den = 0.0
    points = []
    for bar in bars:
        typical = (bar["h"] + bar["l"] + bar["c"]) / 3.0
        weight = bar["v"] if bar["v"] and bar["v"] > 0 else 1.0
        points.append((typical, weight))
        num += typical * weight
        den += weight
    if den <= 0:
        return None, None
    mean = num / den
    var = sum(weight * (typical - mean) ** 2 for typical, weight in points) / den
    return mean, var ** 0.5


def _asian_slice(session, cfg):
    tz = ZoneInfo(cfg["timezone"])
    window = cfg.get("asian_session") or {"start": "01:00", "end": "08:00"}
    start = _epoch(session["date"], window["start"], tz)
    end = _epoch(session["date"], window["end"], tz)
    asian = [bar for bar in session["bars"] if start <= bar["t"] < end]
    overnight = [bar for bar in session["bars"] if bar["t"] < end]
    return asian, overnight, end


def asian_usable(asian, cfg):
    """Vrai si les barres couvrent vraiment 01:00–08:00, pas un morceau."""
    if len(asian) < 60:
        return False
    tz = ZoneInfo(cfg["timezone"])
    window = cfg.get("asian_session") or {"start": "01:00", "end": "08:00"}
    sh, sm = parse_hm(window["start"])
    eh, em = parse_hm(window["end"])
    first = datetime.fromtimestamp(asian[0]["t"], tz)
    last = datetime.fromtimestamp(asian[-1]["t"], tz)
    if first.hour * 60 + first.minute > sh * 60 + sm + 30:
        return False
    if last.hour * 60 + last.minute < eh * 60 + em - 30:
        return False
    return True


def _band_ok(level, direction, mean, sigma, band, near):
    if not band:
        return True
    if mean is None or sigma is None or sigma < 1:
        return False
    if direction > 0:
        return level <= mean - band * sigma + near
    return level >= mean + band * sigma - near


def _nearer_target(entry, direction, poc, vwap_tick, min_reward):
    best = None
    for price, name in ((poc, "POC asiatique"), (vwap_tick, "VWAP 08:00")):
        if price is None:
            continue
        dist = (int(price) - entry) * direction
        if dist >= min_reward and (best is None or dist < best[0]):
            best = (dist, int(price), name)
    return best


def asian_orders(session, cfg, *, kind=None, entry_start=None, entry_end=None, band=None, early=None):
    """Limites de fade asiatique, ou [] si la séance asiatique n'est pas utilisable."""
    kind = kind or cfg.get("asian_kind") or "range"
    entry = cfg.get("asian_entry") or {"start": "10:00", "end": "12:00"}
    entry_start = entry_start or entry.get("start") or "10:00"
    entry_end = entry_end or entry.get("end") or "12:00"
    if band is None:
        band = int(cfg.get("asian_band_sigma") or 0)
    if early is None:
        early = bool(cfg.get("asian_disqualify_early_touch", False))
    asian, overnight, _end = _asian_slice(session, cfg)
    if not asian_usable(asian, cfg):
        return []
    profile = build_profile(asian, int(cfg["profile_bin_ticks"]), float(cfg["value_area"]))
    if not profile:
        return []
    mean, sigma = _vwap_sigma(overnight)
    if mean is None:
        return []
    vwap_tick = int(round(mean))
    if kind == "va":
        sides = (
            ("asian_val", "VAL asiatique", 1, int(profile["val"])),
            ("asian_vah", "VAH asiatique", -1, int(profile["vah"])),
        )
    else:
        low = min(bar["l"] for bar in asian)
        high = max(bar["h"] for bar in asian)
        sides = (
            ("asian_low", "Plus bas asiatique", 1, low),
            ("asian_high", "Plus haut asiatique", -1, high),
        )
    tz = ZoneInfo(cfg["timezone"])
    gap_start = _epoch(session["date"], (cfg.get("asian_session") or {"end": "08:00"})["end"], tz)
    gap_end = _epoch(session["date"], entry_start, tz)
    until = _epoch(session["date"], entry_end, tz)
    ahead = int(cfg["entry_ticks_ahead"])
    floor = int(cfg["min_stop_ticks"])
    ceiling = int(cfg["max_stop_ticks"])
    min_reward = int(cfg.get("asian_min_reward_ticks") or 10)
    near = int(cfg.get("asian_band_near_ticks") or 10)
    gap = [bar for bar in session["bars"] if gap_start <= bar["t"] < gap_end]
    orders = []
    for setup, label, direction, level in sides:
        if early and any(bar["l"] <= level <= bar["h"] for bar in gap):
            continue
        if not _band_ok(level, direction, mean, sigma, band, near):
            continue
        entry_px = level + direction * ahead
        target = _nearer_target(entry_px, direction, profile["poc"], vwap_tick, min_reward)
        if not target:
            continue
        reward, tp, tp_name = target
        risk = floor
        if risk > ceiling or risk <= 0:
            continue
        sl = entry_px - direction * risk
        band_note = (
            "Sans filtre de bande VWAP."
            if not band
            else f"Le niveau est près ou au-delà de la bande ±{band}σ du VWAP 00:00–08:00 (marge {near} ticks)."
        )
        touch_note = (
            "Un toucher entre 08:00 et le début de la fenêtre annule le niveau."
            if early
            else "Un toucher entre 08:00 et le début de la fenêtre ne l'annule pas."
        )
        orders.append({
            "id": f"{setup}-{level}",
            "setup": setup,
            "label": label,
            "dir": direction,
            "entry": entry_px,
            "sl": sl,
            "tp": tp,
            "tp_source": tp,
            "level": level,
            "risk": risk,
            "reward": reward,
            "rr": reward / risk,
            "node": None,
            "widened": True,
            "missing_hvn": False,
            "preplace": True,
            "conditional": False,
            "trend": False,
            "family": "asie",
            "active_until": until,
            "one_group": f"asian-{session['date'].isoformat()}",
            "confluence": [],
            "notes": [
                f"Fade asiatique, entrée 1 tick devant le niveau, objectif {tp_name}. [P]",
                f"Stop plancher {floor} ticks derrière l'entrée. Un seul des deux côtés est pris. [P]",
                band_note + " " + touch_note,
            ],
        })
    anchor = overnight[-1]["c"] if overnight else session["open"]
    orders.sort(key=lambda order: abs(order["entry"] - anchor))
    return orders


def _target_pool(developing, prev_ref):
    pool = []
    for source in (developing, prev_ref):
        if not source:
            continue
        for key in ("poc", "vah", "val"):
            if source.get(key) is not None:
                pool.append(int(source[key]))
    for zone in (developing or {}).get("hvn_zones") or []:
        pool.append(int(zone["p"]))
    unique = []
    for price in pool:
        if price not in unique:
            unique.append(price)
    return unique


def _trend_sign(direction):
    if direction in (1, "ACHAT"):
        return 1
    if direction in (-1, "VENTE"):
        return -1
    return None


def trend_orders(session, prev, cfg, weekly_levels, direction=None):
    """LVN du profil qui se construit, armé seulement avec les barres déjà closes.

    L'ouverture est hors de la value area de la veille. On achete (ou vend) le
    retest d'un LVN déjà cassé, et seulement si le prix et l'entrée sont du bon
    côté du VWAP connu à cette clôture. Le remplissage est pour une barre suivante.

    `direction` fige le sens décidé au rafraîchissement de 08:00 (ACHAT / VENTE).
    Sans lui, le sens est celui de l'ouverture de séance.
    """
    if prev is None:
        return []
    ref = prev.get("tpo") or prev.get("profile")
    if not ref:
        return []
    forced = _trend_sign(direction)
    open_tick = session["open"]
    if forced is None:
        if ref["val"] <= open_tick <= ref["vah"]:
            return []
        direction = 1 if open_tick > ref["vah"] else -1
    else:
        direction = forced
    ahead = int(cfg["entry_ticks_ahead"])
    breakout = int(cfg["breakout_ticks"])
    bin_ticks = int(cfg["profile_bin_ticks"])
    floor = int(cfg["min_stop_ticks"])
    bars = session["bars"]
    num = 0.0
    den = 0.0
    armed = []
    orders = []
    for index, bar in enumerate(bars):
        typical = (bar["h"] + bar["l"] + bar["c"]) / 3.0
        weight = bar["v"] if bar["v"] and bar["v"] > 0 else 1.0
        num += typical * weight
        den += weight
        vwap = num / den
        if index < 11:
            continue
        if (bar["c"] - vwap) * direction <= 0:
            continue
        profile = build_profile(bars[: index + 1], bin_ticks, float(cfg["value_area"]))
        if not profile:
            continue
        best = None
        for node in profile.get("lvn") or []:
            level = int(node["p"])
            if any(abs(level - other) <= bin_ticks for other in armed):
                continue
            if (bar["c"] - level) * direction < breakout:
                continue
            entry = level + direction * ahead
            if (entry - vwap) * direction <= 0:
                continue
            if direction > 0 and bar["l"] <= entry:
                continue
            if direction < 0 and bar["h"] >= entry:
                continue
            distance = abs(bar["c"] - entry)
            if best is None or distance < best[0]:
                best = (distance, level, entry)
        if best is None:
            continue
        _distance, level, entry = best
        stop = structural_stop(
            profile.get("hvn_zones") or [], level, direction, entry,
            floor, int(cfg["max_stop_ticks"]),
        )
        if not stop or hit_sl(bar, direction, stop["sl"]):
            continue
        risk = abs(entry - stop["sl"])
        picked = pick_target(entry, direction, _target_pool(profile, ref), risk, cfg)
        if not picked:
            continue
        target, source, reward, ratio = picked
        hits = _confluence(level, weekly_levels or [], int(cfg["confluence_ticks"]))
        orders.append({
            "id": f"lvn-{level}-{direction}-{bar['t']}",
            "setup": "lvn",
            "label": "Retest LVN — si cassure confirmée + retest du LVN côté VWAP",
            "dir": direction,
            "entry": entry,
            "sl": stop["sl"],
            "tp": target,
            "tp_source": source,
            "level": level,
            "risk": risk,
            "reward": reward,
            "rr": ratio,
            "node": stop["node"],
            "widened": stop["widened"],
            "missing_hvn": stop["missing"],
            "preplace": False,
            "conditional": True,
            "trend": True,
            "require_vwap": True,
            "family": "tendance",
            "arm_t": bar["t"],
            "confluence": hits,
            "notes": [
                "Si cassure confirmée + retest du LVN côté VWAP. Pas d'ordre posé à l'avance. [E]",
                "LVN du profil de la séance, figé à la clôture qui confirme la cassure. "
                "Le retest n'est pris qu'à une barre suivante, encore du bon côté du VWAP. [E]",
                "Stop derrière le HVN derrière le LVN"
                + (f", plancher {floor} ticks." if stop["widened"] or stop["missing"] else ".")
                + " Objectif juste avant le prochain HVN, le POC ou le bord de VA. [E]",
            ],
        })
        armed.append(level)
        if len(orders) >= int(cfg["max_orders"]):
            break
    return orders


def replay_trend_orders(tick_bars, day, cfg, direction=None):
    """Rejoue le scan tendance sur les barres d'un jour déjà clos. Pas de barre future.

    `direction` est le sens figé le matin (ACHAT / VENTE). Sans lui, le scan
    relit l'ouverture de séance.
    """
    from .core import analyze_session, build_rolls, group_sessions, same_contract_prior
    sessions = [analyze_session(session, cfg) for session in group_sessions(tick_bars, cfg)]
    rolls = build_rolls()
    index = next((i for i, session in enumerate(sessions) if session["date"] == day), None)
    if index is None:
        return []
    prev = same_contract_prior(sessions, index, rolls)
    return trend_orders(sessions[index], prev, cfg, [], direction=direction)


def asian_replay_rule(cfg):
    """Condition figée avant 10:00 : le VAH/VAL asiatique se calcule sur les barres, pas après coup."""
    if not cfg.get("asian_enabled"):
        return None
    kind = cfg.get("asian_kind") or "va"
    setup = "asian_va" if kind == "va" else "asian_range"
    label = "VAH/VAL asiatique" if kind == "va" else "Range asiatique"
    window = cfg.get("asian_session") or {"start": "01:00", "end": "08:00"}
    entry = (cfg.get("asian_entry") or {}).get("start") or "10:00"
    notes = [
        (
            f"Condition figée avant l'ouverture : profil asiatique "
            f"{window.get('start')}–{window.get('end')} Europe/Paris. [E]"
        ),
        (
            f"Au règlement, le niveau est calculé sur ces barres, dans l'ordre, "
            f"et les fades partent à {entry}. [E]"
        ),
        "Ce n'est pas un ordre ajouté après 10:00. [P]",
    ]
    cap = int(cfg.get("max_trades_per_level") or 1)
    if cap > 1:
        notes.append(
            f"Jusqu'à {cap} trades sur un niveau, une seule position ouverte. [P]"
        )
    return {
        "id": "asian-rule",
        "setup": setup,
        "label": f"{label} — condition, connue à la fin de la séance asiatique",
        "direction": None,
        "replay": True,
        "conditional": True,
        "preplace": False,
        "trend": False,
        "family": "asie",
        "role": "secondaire",
        "role_label": "Stratégie secondaire",
        "gate": "asian",
        "notes": notes,
    }


def replay_asian_orders(tick_bars, day, cfg):
    """Calcule les fades asiatiques sur les barres déjà en main. Rien si 01:00–08:00 est incomplet."""
    from .core import analyze_session, group_sessions
    sessions = [analyze_session(session, cfg) for session in group_sessions(tick_bars, cfg)]
    session = next((item for item in sessions if item["date"] == day), None)
    if session is None:
        return []
    return asian_orders(session, cfg)


def _variant_label(kind, entry, band, early):
    name = "Range haut/bas" if kind == "range" else "VAH/VAL 70 %"
    band_txt = "sans bande" if not band else f"bande ±{int(band)}σ"
    extra = ", touché avant l'ouverture = annulé" if early else ""
    return f"{name}, {entry}–12:00, {band_txt}{extra}"


def _run_asian_variant(sessions, cfg, spec, *, news, now):
    tz = ZoneInfo(cfg["timezone"])
    end_hm = (cfg.get("trading_window") or {}).get("end") or "17:30"
    trades = []
    same_bar = 0
    for session in sessions:
        if session.get("roll") or session.get("closed_market") or session.get("too_short"):
            continue
        if news and cfg.get("skip_news_days", True) and is_news_skip_day(session["date"]):
            continue
        orders = asian_orders(
            session, cfg,
            kind=spec["kind"],
            entry_start=spec["entry"],
            entry_end="12:00",
            band=spec["band"],
            early=spec["early"],
        )
        if not orders:
            continue
        w0 = _epoch(session["date"], spec["entry"], tz)
        w1 = _epoch(session["date"], end_hm, tz)
        got, _states, _open = simulate(orders, session["bars"], cfg, "conservative", (w0, w1), [], True)
        for trade in got:
            if trade["entry_t"] == trade["exit_t"] and trade["reason"] == "objectif":
                same_bar += 1
        trades.extend(got)
    stats = summarize(trades)
    return {
        "id": spec["id"],
        "label": spec["label"],
        "kind": spec["kind"],
        "entry": spec["entry"],
        "band": spec["band"],
        "early": spec["early"],
        "n": stats["n"],
        "wins": stats["wins"],
        "win_rate": stats["win_rate"],
        "profit_factor": stats["profit_factor"],
        "net_usd_6e": stats["net_usd_6e"],
        "max_dd_usd_6e": stats["max_dd_usd_6e"],
        "same_bar_tp": same_bar,
    }


def _specs():
    rows = []
    for kind in ("range", "va"):
        for entry in ("09:00", "10:00"):
            for band in (0, 1, 2):
                rows.append({
                    "id": f"{kind}-{entry}-b{band}",
                    "kind": kind,
                    "entry": entry,
                    "band": band,
                    "early": False,
                    "label": _variant_label(kind, entry, band, False),
                })
    for kind in ("range", "va"):
        rows.append({
            "id": f"{kind}-10:00-b0-early",
            "kind": kind,
            "entry": "10:00",
            "band": 0,
            "early": True,
            "label": _variant_label(kind, "10:00", 0, True),
        })
    return rows


def _skipped_asian(sessions, cfg):
    skipped = []
    for session in sessions:
        if session.get("roll") or session.get("closed_market") or session.get("too_short"):
            continue
        asian, _overnight, _end = _asian_slice(session, cfg)
        if not asian_usable(asian, cfg):
            skipped.append(session["date"].isoformat())
    return skipped


def asian_study(sessions, cfg, now=None):
    """Toutes les variantes, en conservateur, avec le filtre news du config."""
    specs = _specs()
    variants = [_run_asian_variant(sessions, cfg, spec, news=True, now=now) for spec in specs]
    kind = cfg.get("asian_kind") or "range"
    entry = (cfg.get("asian_entry") or {}).get("start") or "10:00"
    band = int(cfg.get("asian_band_sigma") or 0)
    early = bool(cfg.get("asian_disqualify_early_touch", False))
    enabled = bool(cfg.get("asian_enabled"))
    retained = None
    plain = next((
        row for row in variants
        if row["kind"] == "range" and row["entry"] == "10:00" and not row["band"] and not row["early"]
    ), None)
    secondary = enabled and kind == "va" and entry == "10:00" and not band and not early
    if secondary:
        decision = (
            "VAH/VAL asiatique à partir de 10:00 est la stratégie secondaire du journal papier "
            "(après les règles d'Erwan). Les autres lignes restent des tests."
        )
    elif enabled:
        decision = "La variante cochée est dans les ordres du jour. Les autres lignes restent des tests."
    else:
        decision = (
            "Testé, non retenu. "
            + (
                f"Range 10:00–12:00 sans bande : {plain['n']} trades, "
                f"PF {plain['profit_factor']}, {plain['net_usd_6e']} $ "
                f"au stop de {cfg.get('min_stop_ticks')} ticks. "
                if plain else ""
            )
            + "Les bandes ±1σ et ±2σ ne changent pas ce cas, ou ne le rendent pas nettement meilleur. "
            "Les entrées dès 09:00 sont perdantes, et aucune entrée n'est prise avant 10:00."
        )
    for row in variants:
        match = (
            enabled
            and row["kind"] == kind
            and row["entry"] == entry
            and int(row["band"] or 0) == band
            and bool(row["early"]) == early
        )
        if match and secondary:
            row["status"] = "stratégie secondaire"
        elif match:
            row["status"] = "retenu"
        else:
            row["status"] = "testé, non retenu"
        if match:
            retained = row["id"]
    # Référence hors news, pour rapprocher le prototype (range 10:00 et VA 09:00, sans bande).
    reference = []
    for spec in specs:
        if spec["early"] or spec["band"]:
            continue
        if (spec["kind"], spec["entry"]) not in {("range", "10:00"), ("va", "09:00"), ("range", "09:00")}:
            continue
        row = _run_asian_variant(sessions, cfg, spec, news=False, now=now)
        row["news"] = False
        reference.append(row)
    return {
        "definition": ASIAN_DEFINITION,
        "anchor": "VWAP 00:00–08:00 Europe/Paris, écart-type du prix typique pondéré par le volume, figé à 08:00.",
        "early_touch_flag": "asian_disqualify_early_touch",
        "early_touch_default": False,
        "skipped_days": _skipped_asian(sessions, cfg),
        "retained": retained,
        "decision": decision,
        "variants": variants,
        "reference_without_news": reference,
    }


def _cmp_stats(trades, sessions):
    stats = summarize(trades)
    for key in ("equity", "by_setup", "by_family"):
        stats.pop(key, None)
    stats["sessions"] = sessions
    stats["trades_per_day"] = round(stats["n"] / sessions, 2) if sessions else None
    return stats


def _allow_flatten(session, cfg, now):
    if now is None:
        return True
    from .core import window_bounds
    tz = ZoneInfo(cfg["timezone"])
    local = now.astimezone(tz)
    w0, w1 = window_bounds(session["date"], cfg)
    if local.date() == session["date"] and w0 <= int(now.timestamp()) < w1:
        return False
    return True


def _simulate_book(orders, session, cfg, now, limit):
    from .core import blackouts_for, simulate, trade_cap, window_bounds
    local = dict(cfg)
    local["max_trades_per_level"] = limit
    trades, _states, _open = simulate(
        orders,
        session["bars"],
        local,
        "conservative",
        window_bounds(session["date"], local),
        blackouts_for(session["date"], local),
        _allow_flatten(session, local, now),
    )
    return trades


def entry_comparison(replay, cfg, now=None):
    """1 trade par niveau contre la limite du journal, en conservateur, sans sauter les news.

    Trois livres : règles d'Erwan, VAH/VAL asiatique 10:00, range asiatique 10:00.
    """
    from .core import build_orders, trade_cap

    cap = trade_cap(cfg)
    erwan_cfg = dict(cfg)
    erwan_cfg["asian_enabled"] = False
    erwan_cfg["skip_news_days"] = False
    prepared = []
    for ctx in replay:
        session = ctx["session"]
        if session.get("closed_market") or session.get("too_short"):
            continue
        prior = None if session.get("roll") else ctx["prior"]
        levels = [] if session.get("roll") else ctx["levels"]
        _mode, _text, orders, _ideas = build_orders(session, prior, erwan_cfg, levels)
        erwan = [order for order in orders if order.get("family") != "asie"]
        asian_bars, _overnight, _end = _asian_slice(session, cfg)
        usable = asian_usable(asian_bars, cfg)
        va = asian_orders(session, cfg, kind="va", entry_start="10:00", entry_end="12:00", band=0, early=False) if usable else None
        rng = asian_orders(session, cfg, kind="range", entry_start="10:00", entry_end="12:00", band=0, early=False) if usable else None
        prepared.append({"session": session, "erwan": erwan, "va": va, "range": rng})

    def run(key, limit):
        trades = []
        sessions = 0
        for row in prepared:
            orders = row[key]
            if orders is None:
                continue
            sessions += 1
            trades.extend(_simulate_book(orders, row["session"], cfg, now, limit))
        return _cmp_stats(trades, sessions)

    books = []
    for key, label, role in (
        ("erwan", "Règles d'Erwan (rotation + tendance LVN)", "stratégie principale"),
        ("va", "VAH/VAL asiatique à partir de 10:00", "stratégie secondaire"),
        ("range", "Range asiatique haut/bas à partir de 10:00", "référence"),
    ):
        books.append({
            "id": key,
            "label": label,
            "role": role,
            "one": run(key, 1),
            "multi": run(key, cap),
        })
    per_side = float(cfg["commission_6e"])
    return {
        "commission_per_side_6e": per_side,
        "commission_round_trip_6e": round(2 * per_side, 2),
        "commission_per_side_m6e": float(cfg["commission_m6e"]),
        "news_skip": bool(cfg.get("skip_news_days")),
        "paper_limit": cap,
        "note": (
            f"Fill conservateur, commission {round(2 * per_side, 2)} $ l'aller-retour sur 1×6E, "
            "jours d'annonce inclus. La colonne « 1 » est un trade par niveau. "
            f"La colonne « {cap} » est celle du journal papier."
        ),
        "books": books,
    }
