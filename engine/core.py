"""Calcul des profils 6E, des ordres d'Erwan et du backtest.

Les prix internes sont des ticks 6E (1 tick = 0,00005). Les règles marquées
[E] viennent d'Erwan Signe, [K] de Kyllian, [P] sont des ajouts explicites,
[G] des pratiques de marché (guide 6E).
"""

from __future__ import annotations

import calendar
import copy
import json
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]

DEFAULTS = {
    "timezone": "Europe/Paris",
    "profile_session": {"start": "00:00", "end": "23:00"},
    "trading_window": {"start": "10:00", "end": "17:30"},
    "align_cme": False,
    "tpo_minutes": 30,
    "ib_minutes": 60,
    "value_area": 0.70,
    "tick_6e": 0.00005,
    "tick_value_6e": 6.25,
    "tick_m6e": 0.0001,
    "tick_value_m6e": 1.25,
    "profile_bin_ticks": 4,
    "tpo_row_ticks": 4,
    "min_single_rows": 2,
    "max_single_rows": 12,
    "ignore_tail_singles": False,
    "entry_ticks_ahead": 1,
    "tp_ticks_before": 2,
    "min_stop_ticks": 20,
    "max_stop_ticks": 100,
    "max_target_ticks": 120,
    "min_rr": 1.0,
    "min_va_ticks": 12,
    "max_orders": 3,
    "confluence_ticks": 10,
    "poc_away_ticks": 6,
    "breakout_ticks": 4,
    "through_ticks": 1,
    "stop_slippage_ticks": 1,
    "commission_6e": 1.5,
    "commission_m6e": 0.6,
    "news_before_min": 15,
    "news_after_min": 30,
    "flatten_end_of_window": True,
    "naked_max": 12,
    "naked_max_distance_ticks": 1500,
    "max_trades_per_level": 3,
    "paper_start": "2026-12-10",
    # Règles du 10 décembre 2026. Une séance déjà commencée n'est pas réécrite.
    "rules_effective": "2026-12-10",
    "trend_enabled": True,
    "skip_news_days": False,
    "asian_enabled": True,
    "asian_kind": "va",
    "asian_band_sigma": 0,
    "asian_min_reward_ticks": 10,
    "asian_band_near_ticks": 10,
    "asian_disqualify_early_touch": False,
    "asian_session": {"start": "01:00", "end": "08:00"},
    "asian_entry": {"start": "10:00", "end": "12:00"},
}

MONTH_CODE = {3: "H", 6: "M", 9: "U", 12: "Z"}
TPO_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
# Heure Paris à laquelle le type de jour est relu (fin de séance asiatique).
# Le gel de nuit reste le filet si aucun passage n'a lieu avant la fenêtre.
MORNING_REFRESH_HM = "08:00"

# Annonces à fort impact, affichées au calendrier. Depuis le 10 décembre 2026
# la séance n'est plus sautée : les ordres restent actifs, l'annonce est marquée.
# Heures en Europe/Paris. 8h30 ET = 14h30 Paris quand l'écart New York–Paris est de 6 h
# (le cas de toutes les dates NFP/CPI ci-dessous). Le FOMC à 14h00 ET tombe à 20h00
# en hiver, et à 19h00 quand les États-Unis sont déjà à l'heure d'été et l'Europe
# encore à l'heure d'hiver (28 oct. 2026, 17 mars 2027).
#
# Sources, relevées le 9 décembre 2026 :
# - NFP : BLS, Employment Situation, https://www.bls.gov/schedule/news_release/empsit.htm
#   et le calendrier 2026 https://www.bls.gov/schedule/2026/home.htm
# - CPI : BLS, https://www.bls.gov/schedule/news_release/cpi.htm
#   et https://www.bls.gov/schedule/2026/home.htm (CPI du 14 oct. 2026, 8h30 ET)
# - FOMC : https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm
#   communiqué à 14h00 ET, conférence à 14h30 ET
#   (calendrier 2026 annoncé le 9 août 2024 ; calendrier 2027 révisé le 12 nov. 2026)
# - BCE : décision 14h15, conférence 14h45, heure de Francfort
#   https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html
#   29 oct. 2026 : https://www.ecb.europa.eu/press/pr/date/2026/html/ecb.mp261029~9a493adf17.en.html
NEWS_NOTE = (
    "NFP et CPI (BLS, 8h30 ET), décision du FOMC (Fed, 14h00 ET) et décision de la BCE "
    "(14h15 heure de Francfort) restent au calendrier. Depuis le 10 décembre 2026 la séance "
    "est tradée : l'annonce est marquée, elle ne saute plus la journée. Les fermetures "
    "restent sans trade. Au roll, le profil de l'autre échéance n'est pas repris. "
    "Sources : bls.gov/schedule, federalreserve.gov/monetarypolicy/fomccalendars.htm, "
    "ecb.europa.eu (calendrier du Conseil des gouverneurs et communiqué du 29 octobre 2026)."
)

NEWS = [
    {"date": "2026-10-02", "time": "14:30", "title": "NFP (septembre)", "blackout": True, "tag": "P", "kind": "news", "source": "BLS"},
    {"date": "2026-10-14", "time": "14:30", "title": "CPI US (septembre)", "blackout": True, "tag": "P", "kind": "news", "source": "BLS"},
    {"date": "2026-10-28", "time": "19:00", "end": "19:30", "title": "Fed — FOMC", "blackout": True, "tag": "P", "kind": "news", "source": "Fed"},
    {"date": "2026-10-29", "time": "14:15", "end": "14:45", "title": "BCE — décision et conférence", "blackout": True, "tag": "P", "kind": "news", "source": "BCE"},
    {"date": "2026-11-06", "time": "14:30", "title": "NFP (octobre)", "blackout": True, "tag": "P", "kind": "news", "source": "BLS"},
    {"date": "2026-11-10", "time": "14:30", "title": "CPI US (octobre)", "blackout": True, "tag": "P", "kind": "news", "source": "BLS"},
    {"date": "2026-12-04", "time": "14:30", "title": "NFP (novembre)", "blackout": True, "tag": "P", "kind": "news", "source": "BLS"},
    {"date": "2026-12-09", "time": "20:00", "end": "20:30", "title": "Fed — FOMC", "blackout": True, "tag": "P", "kind": "news", "source": "Fed"},
    {"date": "2026-12-10", "time": "14:30", "title": "CPI US (novembre)", "blackout": True, "tag": "P", "kind": "news", "source": "BLS"},
    {"date": "2026-12-14", "time": "16:16", "title": "Dernier jour de cotation 6EZ26", "blackout": False, "tag": "G", "kind": "news", "source": "CME"},
    {"date": "2026-12-17", "time": "14:15", "end": "14:45", "title": "BCE — décision et conférence", "blackout": True, "tag": "P", "kind": "news", "source": "BCE"},
    {"date": "2026-12-24", "time": "19:45", "title": "Clôture anticipée FX", "early_close": "19:45", "blackout": False, "tag": "G", "kind": "news", "source": "CME"},
    {"date": "2026-12-25", "title": "Marché fermé", "closed": True, "tag": "G", "kind": "news", "source": "CME"},
    {"date": "2026-12-31", "title": "Pas de séance du soir", "early_close": "23:00", "blackout": False, "tag": "G", "kind": "news", "source": "CME"},
    {"date": "2027-01-01", "title": "Marché fermé", "closed": True, "tag": "G", "kind": "news", "source": "CME"},
    {"date": "2027-01-06", "time": "15:00", "title": "Inflation zone euro (flash)", "blackout": True, "tag": "G", "kind": "news", "source": "Eurostat"},
    {"date": "2027-01-08", "time": "14:30", "title": "NFP (décembre)", "blackout": True, "tag": "P", "kind": "news", "source": "BLS"},
    {"date": "2027-01-13", "time": "14:30", "title": "CPI US (décembre)", "blackout": True, "tag": "P", "kind": "news", "source": "BLS"},
    {"date": "2027-01-27", "time": "20:00", "end": "20:30", "title": "Fed — FOMC", "blackout": True, "tag": "P", "kind": "news", "source": "Fed"},
    {"date": "2027-02-04", "time": "14:15", "end": "14:45", "title": "BCE — décision et conférence", "blackout": True, "tag": "P", "kind": "news", "source": "BCE"},
    {"date": "2027-02-05", "time": "14:30", "title": "NFP (janvier)", "blackout": True, "tag": "P", "kind": "news", "source": "BLS"},
    {"date": "2027-02-11", "time": "14:30", "title": "CPI US (janvier)", "blackout": True, "tag": "P", "kind": "news", "source": "BLS"},
    {"date": "2027-03-05", "time": "14:30", "title": "NFP (février)", "blackout": True, "tag": "P", "kind": "news", "source": "BLS"},
    {"date": "2027-03-10", "time": "14:30", "title": "CPI US (février)", "blackout": True, "tag": "P", "kind": "news", "source": "BLS"},
    {"date": "2027-03-17", "time": "19:00", "end": "19:30", "title": "Fed — FOMC", "blackout": True, "tag": "P", "kind": "news", "source": "Fed"},
    {"date": "2027-03-18", "time": "14:15", "end": "14:45", "title": "BCE — décision et conférence", "blackout": True, "tag": "P", "kind": "news", "source": "BCE"},
]


def load_config(path=None):
    cfg = json.loads(json.dumps(DEFAULTS))
    if path:
        disk = json.loads(Path(path).read_text(encoding="utf-8"))
        cfg = _merge(cfg, disk)
    cfg["tick_6e"] = float(cfg["tick_6e"])
    return cfg


def _merge(base, over):
    out = dict(base)
    for key, value in (over or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = {**out[key], **value}
        else:
            out[key] = value
    return out


def parse_hm(text):
    hour, minute = str(text).split(":")
    return int(hour), int(minute)


def to_tick(price, tick):
    return int(round(float(price) / float(tick)))


def price_of(ticks, tick):
    if ticks is None:
        return None
    return round(float(ticks) * float(tick), 5)


def money_6e(ticks, commission):
    """PnL net en dollars pour un 6E. `ticks` inclut déjà le glissement."""
    cents = int(ticks) * 625 - 2 * int(round(float(commission) * 100))
    return cents / 100.0


def money_m6e(ticks_6e, commission):
    """Même écart de prix, compté en M6E. 1 tick 6E = 0,625 $ sur le micro."""
    gross = (abs(int(ticks_6e)) * 125 + 1) // 2
    if int(ticks_6e) < 0:
        gross = -gross
    cents = gross - 2 * int(round(float(commission) * 100))
    return cents / 100.0


def money_nq(ticks, commission):
    """PnL net pour 1×NQ. 1 tick = 0,25 point = 5 $."""
    cents = int(ticks) * 500 - 2 * int(round(float(commission) * 100))
    return cents / 100.0


def money_mnq(ticks, commission):
    """PnL net pour 1×MNQ. Même tick 0,25, valeur 0,50 $."""
    cents = int(ticks) * 50 - 2 * int(round(float(commission) * 100))
    return cents / 100.0


def _is_nq(cfg):
    return (cfg or {}).get("instrument") == "nq"


def ingest(raw_bars, tick):
    dedup = {}
    for bar in raw_bars or []:
        try:
            stamp = int(bar["t"])
            open_ = to_tick(bar["o"], tick)
            high = to_tick(bar["h"], tick)
            low = to_tick(bar["l"], tick)
            close = to_tick(bar["c"], tick)
        except (TypeError, ValueError, KeyError):
            continue
        if high < low:
            high, low = low, high
        if high - low > 4000 or high <= 0 or low <= 0:
            continue
        open_ = min(high, max(low, open_))
        close = min(high, max(low, close))
        volume = bar.get("v")
        try:
            volume = float(volume or 0)
        except (TypeError, ValueError):
            volume = 0.0
        if volume < 0 or volume != volume:
            volume = 0.0
        dedup[stamp] = {"t": stamp, "o": open_, "h": high, "l": low, "c": close, "v": volume}
    return [dedup[stamp] for stamp in sorted(dedup)]


def third_wednesday(year, month):
    weds = [
        day for day in range(1, calendar.monthrange(year, month)[1] + 1)
        if date(year, month, day).weekday() == 2
    ]
    return date(year, month, weds[2])


def last_trade_date(year, month):
    """2e jour ouvré avant le 3e mercredi (règle CME Euro FX)."""
    cursor = third_wednesday(year, month)
    found = 0
    while found < 2:
        cursor -= timedelta(days=1)
        if cursor.weekday() < 5:
            found += 1
    return cursor


def roll_date_for(year, month):
    """Jeudi recommandé : 4 jours avant le dernier jour de cotation (guide : 10 déc., 11 mars)."""
    cursor = last_trade_date(year, month) - timedelta(days=4)
    while cursor.weekday() >= 5:
        cursor -= timedelta(days=1)
    return cursor


def contract_code(year, month):
    return f"6E{MONTH_CODE[month]}{year % 100:02d}"


def build_rolls(year_from=2024, year_to=2028):
    rolls = []
    year, month = year_from, 6
    while (year, month) <= (year_to, 12):
        nxt_y, nxt_m = (year + 1, 3) if month == 12 else (year, month + 3)
        roll = roll_date_for(year, month)
        rolls.append({
            "date": roll,
            "last_trade": last_trade_date(year, month),
            "from": contract_code(year, month),
            "to": contract_code(nxt_y, nxt_m),
            "confirmed": roll in (date(2026, 12, 10), date(2027, 3, 11)),
        })
        year, month = nxt_y, nxt_m
    return rolls


def contract_on(day, rolls):
    current = rolls[0]["from"]
    for roll in rolls:
        if day >= roll["date"]:
            current = roll["to"]
        else:
            break
    return current


def is_roll_day(day, rolls):
    return any(roll["date"] == day for roll in rolls)


def roll_on(day, rolls):
    for roll in rolls:
        if roll["date"] == day:
            return roll
    return None


def cme_trade_date(epoch):
    """Date de séance Globex (17:00–16:00 America/Chicago), pause quotidienne exclue."""
    local = datetime.fromtimestamp(int(epoch), ZoneInfo("America/Chicago"))
    weekday = local.weekday()
    minutes = local.hour * 60 + local.minute
    if weekday == 5:
        return None
    if weekday == 6 and minutes < 17 * 60:
        return None
    if weekday == 4 and minutes >= 17 * 60:
        return None
    if 16 * 60 <= minutes < 17 * 60 and weekday != 6:
        return None
    if minutes >= 17 * 60:
        return local.date() + timedelta(days=1)
    return local.date()


def paris_session_date(epoch, cfg):
    local = datetime.fromtimestamp(int(epoch), ZoneInfo(cfg["timezone"]))
    start_h, start_m = parse_hm(cfg["profile_session"]["start"])
    end_h, end_m = parse_hm(cfg["profile_session"]["end"])
    minutes = local.hour * 60 + local.minute
    start = start_h * 60 + start_m
    end = end_h * 60 + end_m
    if start < end:
        if local.weekday() >= 5:
            return None
        if start <= minutes < end:
            return local.date()
        return None
    if minutes >= start:
        nxt = local.date() + timedelta(days=1)
        return None if nxt.weekday() >= 5 else nxt
    if minutes < end and local.weekday() < 5:
        return local.date()
    return None


def session_date_of(epoch, cfg):
    if cfg.get("align_cme"):
        return cme_trade_date(epoch)
    return paris_session_date(epoch, cfg)


def session_bounds(day, cfg):
    if cfg.get("align_cme"):
        chicago = ZoneInfo("America/Chicago")
        start = datetime.combine(day - timedelta(days=1), time(17, 0), tzinfo=chicago)
        end = datetime.combine(day, time(16, 0), tzinfo=chicago)
        return start, end
    tz = ZoneInfo(cfg["timezone"])
    sh, sm = parse_hm(cfg["profile_session"]["start"])
    eh, em = parse_hm(cfg["profile_session"]["end"])
    start = datetime.combine(day, time(sh, sm), tzinfo=tz)
    end = datetime.combine(day, time(eh, em), tzinfo=tz)
    if end <= start:
        end += timedelta(days=1)
    return start, end


def group_sessions(bars, cfg):
    groups = {}
    order = []
    for bar in bars:
        day = session_date_of(bar["t"], cfg)
        if day is None or day.weekday() >= 5:
            continue
        if day not in groups:
            groups[day] = []
            order.append(day)
        groups[day].append(bar)
    sessions = []
    for day in order:
        start, end = session_bounds(day, cfg)
        sessions.append({
            "date": day,
            "bars": groups[day],
            "start": int(start.timestamp()),
            "end": int(end.timestamp()),
            "week": (day.isocalendar()[0], day.isocalendar()[1]),
        })
    return sessions


def _value_area(weights, percent):
    """Expansion classique depuis le POC. weights: dict index -> volume."""
    keys = sorted(weights)
    imin, imax = keys[0], keys[-1]
    total = 0.0
    best = -1.0
    poc = imin
    mid = (imin + imax) / 2.0
    for index in range(imin, imax + 1):
        volume = float(weights.get(index, 0.0))
        total += volume
        if volume > best or (volume == best and abs(index - mid) < abs(poc - mid)):
            best = volume
            poc = index
    target = percent * total
    acc = float(weights.get(poc, 0.0))
    lo = hi = poc
    while acc < target - 1e-9 and (lo > imin or hi < imax):
        up = float(weights.get(hi + 1, 0.0)) if hi + 1 <= imax else -1.0
        down = float(weights.get(lo - 1, 0.0)) if lo - 1 >= imin else -1.0
        if up < 0 and down < 0:
            break
        if up >= down and up >= 0:
            hi += 1
            acc += float(weights.get(hi, 0.0))
        elif down >= 0:
            lo -= 1
            acc += float(weights.get(lo, 0.0))
        else:
            break
    return poc, hi, lo, total, best


def build_profile(bars, bin_ticks, value_area):
    if not bars or len(bars) < 2:
        return None
    weights = {}
    for bar in bars:
        volume = bar["v"] if bar["v"] and bar["v"] > 0 else 1.0
        low, high = bar["l"], bar["h"]
        if high < low:
            low, high = high, low
        if high == low:
            index = low // bin_ticks
            weights[index] = weights.get(index, 0.0) + volume
            continue
        span = high - low + 1
        for index in range(low // bin_ticks, high // bin_ticks + 1):
            left = index * bin_ticks
            right = left + bin_ticks - 1
            overlap = min(high, right) - max(low, left) + 1
            if overlap > 0:
                weights[index] = weights.get(index, 0.0) + volume * (overlap / span)
    if not weights:
        return None
    poc_i, hi_i, lo_i, total, poc_vol = _value_area(weights, value_area)
    imin, imax = min(weights), max(weights)
    positive = [weights[i] for i in range(imin, imax + 1) if weights.get(i, 0) > 0]
    mean = (sum(positive) / len(positive)) if positive else 0.0
    floor = max(0.7 * poc_vol, 1.25 * mean)
    bins = []
    hvn = []
    lvn = []
    for index in range(imin, imax + 1):
        volume = float(weights.get(index, 0.0))
        left = float(weights.get(index - 1, 0.0))
        right = float(weights.get(index + 1, 0.0))
        blo = index * bin_ticks
        bhi = blo + bin_ticks - 1
        center = blo + bin_ticks // 2
        bins.append({"lo": blo, "hi": bhi, "p": center, "v": volume})
        if volume > 0 and volume >= left and volume >= right and volume >= floor:
            hvn.append({"lo": blo, "hi": bhi, "p": center, "v": volume})
        if imin < index < imax and volume < left and volume < right and volume < mean:
            lvn.append({"lo": blo, "hi": bhi, "p": center, "v": volume})
    poc_lo = poc_i * bin_ticks
    if not any(node["lo"] == poc_lo for node in hvn):
        hvn.append({
            "lo": poc_lo,
            "hi": poc_lo + bin_ticks - 1,
            "p": poc_lo + bin_ticks // 2,
            "v": poc_vol,
        })
    hvn.sort(key=lambda node: -node["v"])
    zones = _cluster_nodes(hvn)
    return {
        "poc": poc_i * bin_ticks + bin_ticks // 2,
        "vah": hi_i * bin_ticks + bin_ticks - 1,
        "val": lo_i * bin_ticks,
        "bins": bins,
        "hvn": hvn,
        "hvn_zones": zones,
        "lvn": lvn,
        "bin_ticks": bin_ticks,
        "total": total,
    }


def _cluster_nodes(nodes):
    if not nodes:
        return []
    ordered = sorted(nodes, key=lambda node: node["lo"])
    zones = []
    current = dict(ordered[0])
    for node in ordered[1:]:
        if node["lo"] <= current["hi"] + 1:
            current["hi"] = max(current["hi"], node["hi"])
            current["lo"] = min(current["lo"], node["lo"])
            if node["v"] > current["v"]:
                current["v"] = node["v"]
                current["p"] = node["p"]
        else:
            zones.append(current)
            current = dict(node)
    zones.append(current)
    return zones


def build_tpo(bars, start_epoch, tpo_minutes, row_ticks, value_area, min_rows, max_rows, ignore_tail):
    if not bars:
        return None
    occupied = {}
    width = tpo_minutes * 60
    for bar in bars:
        period = int((bar["t"] - start_epoch) // width)
        if period < 0:
            period = 0
        for row in range(bar["l"] // row_ticks, bar["h"] // row_ticks + 1):
            occupied.setdefault(row, set()).add(period)
    if not occupied:
        return None
    counts = {row: len(periods) for row, periods in occupied.items()}
    poc_i, hi_i, lo_i, _total, _best = _value_area(counts, value_area)
    imin, imax = min(counts), max(counts)
    singles = []
    row = imin
    while row <= imax:
        if counts.get(row, 0) == 1:
            start_row = row
            while row + 1 <= imax and counts.get(row + 1, 0) == 1:
                row += 1
            length = row - start_row + 1
            tail = start_row == imin or row == imax
            if min_rows <= length <= max_rows and not (ignore_tail and tail):
                singles.append({
                    "lo": start_row * row_ticks,
                    "hi": row * row_ticks + row_ticks - 1,
                    "rows": length,
                })
        row += 1
    rows = []
    for index in range(imin, imax + 1):
        count = counts.get(index, 0)
        if count <= 0:
            continue
        letters = "".join(
            TPO_LETTERS[period] if period < len(TPO_LETTERS) else str(period)
            for period in sorted(occupied[index])
        )
        rows.append({
            "p": index * row_ticks + row_ticks // 2,
            "lo": index * row_ticks,
            "hi": index * row_ticks + row_ticks - 1,
            "n": count,
            "letters": letters,
            "single": count == 1,
            "in_va": lo_i <= index <= hi_i,
        })
    return {
        "poc": poc_i * row_ticks + row_ticks // 2,
        "vah": hi_i * row_ticks + row_ticks - 1,
        "val": lo_i * row_ticks,
        "rows": rows,
        "singles": singles,
    }


def build_vwap(bars):
    pv = 0.0
    vv = 0.0
    series = []
    saw_volume = False
    last = None
    for bar in bars:
        typical = (bar["h"] + bar["l"] + bar["c"]) / 3.0
        if bar["v"] and bar["v"] > 0:
            saw_volume = True
            pv += typical * bar["v"]
            vv += bar["v"]
            last = pv / vv
        elif not saw_volume:
            pv += typical
            vv += 1.0
            last = pv / vv
        if last is not None:
            series.append({"t": bar["t"], "v": last})
    return series, (not saw_volume and bool(series))


def analyze_session(session, cfg):
    bars = session["bars"]
    profile = build_profile(bars, int(cfg["profile_bin_ticks"]), float(cfg["value_area"]))
    tpo = build_tpo(
        bars,
        session["start"],
        int(cfg["tpo_minutes"]),
        int(cfg["tpo_row_ticks"]),
        float(cfg["value_area"]),
        int(cfg["min_single_rows"]),
        int(cfg["max_single_rows"]),
        bool(cfg["ignore_tail_singles"]),
    )
    vwap, unweighted = build_vwap(bars)
    ib_end = session["start"] + int(cfg["ib_minutes"]) * 60
    ib_bars = [bar for bar in bars if bar["t"] < ib_end]
    ib = None
    if ib_bars:
        ib = {"h": max(bar["h"] for bar in ib_bars), "l": min(bar["l"] for bar in ib_bars)}
    session = dict(session)
    session.update({
        "profile": profile,
        "tpo": tpo,
        "vwap": vwap,
        "vwap_unweighted": unweighted,
        "open": bars[0]["o"],
        "high": max(bar["h"] for bar in bars),
        "low": min(bar["l"] for bar in bars),
        "close": bars[-1]["c"],
        "ib": ib,
        "last_vwap": vwap[-1]["v"] if vwap else None,
        "too_short": len(bars) < 12,
    })
    return session


def classify_mode(open_tick, prev, *, price_label="Ouverture"):
    if prev is None:
        return "sans_veille", "Pas de profil de veille sur le même contrat (début d'historique ou lendemain de roll)."
    ref = prev.get("tpo") or prev.get("profile")
    if not ref:
        return "sans_veille", "La veille n'a pas de profil exploitable."
    if ref["val"] <= open_tick <= ref["vah"]:
        return (
            "rotation",
            f"{price_label} dans la value area de la veille : marché équilibré, fade. [E]",
        )
    if open_tick > prev["high"] or open_tick < prev["low"]:
        side = "au-dessus" if open_tick > prev["high"] else "en dessous"
        return (
            "desequilibre",
            f"{price_label} {side} du range et hors value area : pas d'ordre à l'avance. "
            "Conditionnel — si cassure confirmée + retest du LVN côté VWAP. [E]",
        )
    return (
        "indefini",
        f"{price_label} dans le range mais hors value area : setup tendance, "
        "retest du LVN dans le sens de la cassure, seulement côté VWAP. "
        "Pas d'ordre posé à l'avance. [E]",
    )


def structural_stop(zones, level, direction, entry, min_sl, max_sl):
    """Stop 1 tick derrière le HVN derrière le niveau. Plancher / plafond [P]."""
    widened = False
    missing = False
    if direction > 0:
        behind = [zone for zone in zones if zone["hi"] < level]
        if not behind:
            behind = [zone for zone in zones if zone["p"] < level]
        if behind:
            node = max(behind, key=lambda zone: zone["hi"])
            stop = node["lo"] - 1
        else:
            node = None
            missing = True
            stop = entry - min_sl
        if entry - stop < min_sl:
            stop = entry - min_sl
            widened = node is not None
        if stop >= entry or entry - stop > max_sl:
            return None
    else:
        behind = [zone for zone in zones if zone["lo"] > level]
        if not behind:
            behind = [zone for zone in zones if zone["p"] > level]
        if behind:
            node = min(behind, key=lambda zone: zone["lo"])
            stop = node["hi"] + 1
        else:
            node = None
            missing = True
            stop = entry + min_sl
        if stop - entry < min_sl:
            stop = entry + min_sl
            widened = node is not None
        if stop <= entry or stop - entry > max_sl:
            return None
    return {
        "sl": int(stop),
        "node": None if node is None else int(node["p"]),
        "widened": widened,
        "missing": missing,
    }


def pick_target(entry, direction, pool, risk, cfg):
    ahead = []
    for price in pool:
        dist = (price - entry) * direction
        if dist > 0:
            ahead.append((dist, price))
    ahead.sort()
    before = int(cfg["tp_ticks_before"])
    min_rr = float(cfg["min_rr"])
    max_target = int(cfg["max_target_ticks"])
    for dist, price in ahead:
        if dist > max_target:
            break
        target = price - direction * before
        reward = (target - entry) * direction
        if reward <= 0 or risk <= 0:
            continue
        ratio = reward / risk
        if ratio + 1e-9 >= min_rr:
            return int(target), int(price), int(reward), ratio
    return None


def _target_pool(tpo, profile):
    pool = []
    if tpo:
        for key in ("poc", "vah", "val"):
            if tpo.get(key) is not None:
                pool.append(int(tpo[key]))
    if profile:
        for zone in profile.get("hvn_zones") or []:
            pool.append(int(zone["p"]))
    unique = []
    for price in pool:
        if price not in unique:
            unique.append(price)
    return unique


def _bracket(direction, entry, level, profile, tpo, cfg):
    if not profile:
        return None
    stop = structural_stop(
        profile.get("hvn_zones") or [],
        int(level),
        direction,
        int(entry),
        int(cfg["min_stop_ticks"]),
        int(cfg["max_stop_ticks"]),
    )
    if not stop:
        return None
    risk = abs(int(entry) - stop["sl"])
    picked = pick_target(int(entry), direction, _target_pool(tpo, profile), risk, cfg)
    if not picked:
        return None
    target, source, reward, ratio = picked
    return {
        "dir": direction,
        "entry": int(entry),
        "sl": stop["sl"],
        "tp": target,
        "tp_source": source,
        "level": int(level),
        "risk": risk,
        "reward": reward,
        "rr": ratio,
        "node": stop["node"],
        "widened": stop["widened"],
        "missing_hvn": stop["missing"],
    }


def _confluence(level, levels, max_dist):
    hits = []
    for name, price in levels:
        dist = abs(int(level) - int(price))
        if dist <= max_dist:
            hits.append({"name": name, "p": int(price), "ticks": dist})
    hits.sort(key=lambda hit: hit["ticks"])
    return hits[:4]


PRIMARY_ROLE = "principale"
PRIMARY_LABEL = "Stratégie principale"
SECONDARY_ROLE = "secondaire"
SECONDARY_LABEL = "Stratégie secondaire"


def trade_cap(cfg):
    try:
        cap = int(cfg.get("max_trades_per_level") or 1)
    except (TypeError, ValueError):
        cap = 1
    return max(1, cap)


def _reentry_note(cfg):
    cap = trade_cap(cfg)
    if cap <= 1:
        return None
    return (
        f"Jusqu'à {cap} trades sur ce niveau dans la journée : après un objectif ou un stop, "
        "nouvelle entrée si le prix revient du bon côté. Jamais deux positions ouvertes. [P]"
    )


def _mark_primary(orders):
    for order in orders or []:
        order.setdefault("role", PRIMARY_ROLE)
        order.setdefault("role_label", PRIMARY_LABEL)
    return orders


def _with_asian(session, cfg, orders):
    orders = list(orders or [])
    _mark_primary(orders)
    note = _reentry_note(cfg)
    if note:
        for order in orders:
            notes = order.setdefault("notes", [])
            if note not in notes:
                notes.append(note)
    if not cfg.get("asian_enabled"):
        return orders
    from .strategy import asian_orders
    extra = asian_orders(session, cfg)
    if not extra:
        return orders
    for order in extra:
        order["role"] = SECONDARY_ROLE
        order["role_label"] = SECONDARY_LABEL
        if note and note not in order.get("notes", []):
            order.setdefault("notes", []).append(note)
    return orders + extra


def build_orders(session, prev, cfg, weekly_levels, price_label="Ouverture"):
    """Ordres du jour. La tendance est conditionnelle (pas pré-placée)."""
    mode, text = classify_mode(session["open"], prev, price_label=price_label)
    if mode != "rotation" or prev is None:
        orders = []
        if mode in ("desequilibre", "indefini") and prev is not None and cfg.get("trend_enabled", True):
            from .strategy import trend_orders
            orders = trend_orders(session, prev, cfg, weekly_levels)
        orders = _with_asian(session, cfg, orders)
        return mode, text, orders, []

    ref = prev.get("tpo") or prev.get("profile")
    profile = prev.get("profile")
    if not ref or not profile:
        orders = _with_asian(session, cfg, [])
        return "sans_veille", "Profil de veille incomplet.", orders, []

    ahead = int(cfg["entry_ticks_ahead"])
    candidates = []
    for zone in ref.get("singles") or []:
        mid = (zone["lo"] + zone["hi"]) // 2
        if mid > ref["poc"] and zone["lo"] > ref["poc"]:
            direction = -1
            entry = zone["lo"] - ahead
            level = zone["lo"]
        elif mid < ref["poc"] and zone["hi"] < ref["poc"]:
            direction = 1
            entry = zone["hi"] + ahead
            level = zone["hi"]
        else:
            continue
        bracket = _bracket(direction, entry, level, profile, ref, cfg)
        if not bracket:
            continue
        outside = zone["lo"] > ref["vah"] or zone["hi"] < ref["val"]
        hits = _confluence(level, weekly_levels, int(cfg["confluence_ticks"]))
        candidates.append({
            **bracket,
            "id": f"single-{level}-{direction}",
            "setup": "single",
            "label": "Single print veille",
            "rank": 0 if outside else 1,
            "rows": zone["rows"],
        "preplace": True,
        "conditional": False,
        "family": "rotation",
        "confluence": hits,
        "zone": zone,
    })

    poc_order = _poc_order(ref, profile, cfg, weekly_levels)
    if poc_order:
        candidates.append(poc_order)

    va_width = ref["vah"] - ref["val"]
    if va_width >= int(cfg["min_va_ticks"]):
        for setup, direction, entry, level, label in (
            ("val", 1, ref["val"] + ahead, ref["val"], "VAL veille"),
            ("vah", -1, ref["vah"] - ahead, ref["vah"], "VAH veille"),
        ):
            bracket = _bracket(direction, entry, level, profile, ref, cfg)
            if not bracket:
                continue
            hits = _confluence(level, weekly_levels, int(cfg["confluence_ticks"]))
            candidates.append({
                **bracket,
                "id": f"{setup}-{level}",
                "setup": setup,
                "label": label,
                "rank": 3,
                "rows": 0,
                "preplace": True,
                "conditional": False,
                "family": "rotation",
                "confluence": hits,
            })

    candidates.sort(key=lambda order: (
        order["rank"],
        0 if order["confluence"] else 1,
        -order.get("rows", 0),
        -order["rr"],
    ))
    chosen = []
    span = int(cfg["profile_bin_ticks"])
    for order in candidates:
        if len(chosen) >= int(cfg["max_orders"]):
            break
        if any(abs(order["level"] - other["level"]) <= span and order.get("dir", 0) == other.get("dir", 0) for other in chosen):
            continue
        chosen.append(order)
    for order in chosen:
        order["notes"] = _order_notes(order, cfg)
    chosen = _with_asian(session, cfg, chosen)
    return mode, text, chosen, []


def _poc_order(ref, profile, cfg, weekly_levels):
    ahead = int(cfg["entry_ticks_ahead"])
    sides = {}
    for direction, name in ((1, "long"), (-1, "short")):
        entry = ref["poc"] + direction * ahead
        bracket = _bracket(direction, entry, ref["poc"], profile, ref, cfg)
        if bracket:
            sides[name] = bracket
    if not sides:
        return None
    hits = _confluence(ref["poc"], weekly_levels, int(cfg["confluence_ticks"]))
    best_rr = max(side["rr"] for side in sides.values())
    return {
        "id": f"poc-{ref['poc']}",
        "setup": "poc",
        "label": "POC veille (2e contact)",
        "rank": 2,
        "rows": 0,
        "preplace": True,
        "conditional": True,
        "family": "rotation",
        "level": int(ref["poc"]),
        "dir": 0,
        "entry": None,
        "sl": None,
        "tp": None,
        "rr": best_rr,
        "risk": max(side["risk"] for side in sides.values()),
        "reward": max(side["reward"] for side in sides.values()),
        "sides": sides,
        "confluence": hits,
        "widened": any(side["widened"] for side in sides.values()),
        "missing_hvn": any(side["missing_hvn"] for side in sides.values()),
        "node": None,
    }


def _order_notes(order, cfg):
    notes = []
    if order["setup"] == "single":
        notes.append("Fade du single print de la veille, ordre limite 1 tick devant. [E]")
    elif order["setup"] == "poc":
        notes.append("Le POC ralentit : on entre au 2e contact seulement, pas au premier. [E]")
        notes.append("Sens fixé par le côté d'où vient le prix (au-dessus → achat vers la VAH). [E]")
    elif order["setup"] == "val":
        notes.append("Achat de la VAL, objectif vers le POC / le prochain HVN. [E]")
    elif order["setup"] == "vah":
        notes.append("Vente de la VAH, objectif vers le POC / le prochain HVN. [E]")
    if order.get("missing_hvn"):
        notes.append(
            f"Pas de HVN derrière le niveau : stop au plancher de {cfg['min_stop_ticks']} ticks. [P]"
        )
    elif order.get("widened"):
        if _is_nq(cfg):
            notes.append(
                f"Stop structurel élargi au plancher de {cfg['min_stop_ticks']} ticks. [P]"
            )
        else:
            notes.append(
                f"Stop structurel élargi au plancher de {cfg['min_stop_ticks']} ticks 6E "
                "(les 3–5 ticks du Bund sont trop serrés). [P]"
            )
    else:
        notes.append("Stop 1 tick derrière le nœud de fort volume situé derrière le niveau. [E]")
    notes.append(
        f"Objectif {cfg['tp_ticks_before']} ticks avant le prochain HVN, le POC ou le bord de VA. [E]"
    )
    if order["confluence"]:
        names = ", ".join(f"{hit['name']} ({hit['ticks']} t)" for hit in order["confluence"])
        notes.append(f"Confluence avec la semaine : {names}. [K]")
    else:
        notes.append("Pas de confluence avec le profil de la semaine. [K]")
    if order["setup"] != "poc":
        notes.append("Filtre R:R minimum ajouté, Erwan n'en donne pas. [P]")
    extra = _reentry_note(cfg)
    if extra:
        notes.append(extra)
    return notes


def hits_entry(bar, entry, direction, mode, through):
    if direction > 0:
        limit = entry if mode == "touch" else entry - through
        return bar["l"] <= limit
    limit = entry if mode == "touch" else entry + through
    return bar["h"] >= limit


def hit_sl(bar, direction, stop):
    if direction > 0:
        return bar["l"] <= stop
    return bar["h"] >= stop


def hit_tp(bar, direction, target):
    if direction > 0:
        return bar["h"] >= target
    return bar["l"] <= target


def stop_exit(direction, stop, mode, slip):
    if mode == "conservative":
        return stop - direction * slip
    return stop


def _trade_from(position, exit_tick, reason, stamp, cfg):
    pnl = (exit_tick - position["entry"]) * position["dir"]
    risk = abs(position["entry"] - position["sl"])
    if _is_nq(cfg):
        net6 = money_nq(pnl, cfg["commission_6e"])
        netm = money_mnq(pnl, cfg["commission_m6e"])
        tick_value = 5.0
    else:
        net6 = money_6e(pnl, cfg["commission_6e"])
        netm = money_m6e(pnl, cfg["commission_m6e"])
        tick_value = 6.25
    return {
        "id": position["id"],
        "setup": position["setup"],
        "family": position.get("family") or ("tendance" if position.get("trend") else "rotation"),
        "label": position.get("label") or position["setup"],
        "dir": position["dir"],
        "entry": position["entry"],
        "sl": position["sl"],
        "tp": position["tp"],
        "exit": int(exit_tick),
        "reason": reason,
        "pnl_ticks": int(pnl),
        "net_usd_6e": net6,
        "net_usd_m6e": netm,
        "net_r": (net6 / (risk * tick_value)) if risk else 0.0,
        "gross_r": (pnl / risk) if risk else 0.0,
        "risk_ticks": int(risk),
        "entry_t": position["entry_t"],
        "exit_t": int(stamp),
        "status": "closed",
        "attempt": int(position.get("attempt") or 1),
    }


def _vwap_series(bars):
    """VWAP cumulé à la clôture de chaque barre. None si la série est vide."""
    num = 0.0
    den = 0.0
    series = []
    for bar in bars:
        typical = (bar["h"] + bar["l"] + bar["c"]) / 3.0
        weight = bar["v"] if bar["v"] and bar["v"] > 0 else 1.0
        num += typical * weight
        den += weight
        series.append(num / den if den else None)
    return series


def _vwap_allows(order, prev_vwap, prev_close):
    if not order.get("require_vwap"):
        return True
    if prev_vwap is None or prev_close is None:
        return False
    direction = order["dir"]
    if (prev_close - prev_vwap) * direction <= 0:
        return False
    if (order["entry"] - prev_vwap) * direction <= 0:
        return False
    return True


def _prepare_trend(orders, bars, cfg):
    """Arme chaque ordre tendance à la première clôture qui confirme, sans remplir cette barre.

    Un stop touché avant cette clôture invalide le niveau. Le VWAP utilisé est celui
    de la clôture (barres déjà connues, y compris celle qui confirme).
    """
    if not orders:
        return {}
    breakout = int(cfg["breakout_ticks"])
    series = _vwap_series(bars)
    before = {}
    previous = None
    for bar, value in zip(bars, series):
        before[bar["t"]] = previous
        previous = value
    for order in orders:
        if order.get("arm_t") is not None:
            # Déjà armé par le scan causal : ne pas rejouer les barres d'avant.
            order["state"] = "armé"
            continue
        order["state"] = "en attente de cassure"
        order["arm_t"] = None
        for bar, value in zip(bars, series):
            if hit_sl(bar, order["dir"], order["sl"]):
                order["state"] = "invalidé"
                break
            direction = order["dir"]
            if (bar["c"] - order["level"]) * direction < breakout:
                continue
            if order.get("require_vwap"):
                if value is None or (bar["c"] - value) * direction <= 0:
                    continue
                if (order["entry"] - value) * direction <= 0:
                    continue
            order["state"] = "armé"
            order["arm_t"] = bar["t"]
            break
    return before


def _cancel_group(order, pool):
    group = order.get("one_group")
    if not group:
        return
    for other in pool:
        if other is order or other.get("one_group") != group:
            continue
        if other.get("state") in ("actif", "armé", "en attente de cassure"):
            other["state"] = "annulé : un trade déjà pris"


def _expired_morning(order, bar):
    until = order.get("active_until")
    return until is not None and bar["t"] >= until


def simulate(orders, bars, cfg, mode, window, blackouts, allow_flatten):
    """Backtest d'une séance. SL prioritaire si SL et TP sont dans la même barre."""
    w0, w1 = window
    through = int(cfg["through_ticks"]) if mode == "conservative" else 0
    slip = int(cfg["stop_slippage_ticks"]) if mode == "conservative" else 0
    away_need = int(cfg["poc_away_ticks"])
    resting = [copy.deepcopy(order) for order in orders if order.get("preplace") and not order.get("conditional") and not order.get("trend")]
    trend = [copy.deepcopy(order) for order in orders if order.get("trend")]
    poc = None
    for order in orders:
        if order.get("preplace") and order.get("conditional") and not order.get("trend"):
            poc = copy.deepcopy(order)
            break
    for order in resting:
        order["state"] = "actif"
    vwap_before = _prepare_trend(trend, bars, cfg)
    pool = resting + trend
    if poc:
        poc["state"] = "en attente du 2e contact"

    trades = []
    pos = None
    away = True
    touches = 0
    prev_close = None
    poc_done = poc is None
    last_win = None
    cap = trade_cap(cfg)
    for bar in bars:
        if w0 <= bar["t"] < w1:
            last_win = bar

    def phase_of(stamp):
        if stamp < w0:
            return "pre"
        if stamp >= w1:
            return "post"
        for start, end, _title in blackouts:
            if start <= stamp < end:
                return "news"
        return "active"

    def finish(position, exit_tick, reason, stamp):
        row = dict(position)
        attempt = int(row.get("attempt") or 1)
        base = row.get("base_id") or row["id"]
        row["base_id"] = base
        row["attempt"] = attempt
        if attempt > 1:
            row["id"] = f"{base}#{attempt}"
            label = row.get("label") or row.get("setup") or base
            if "reprise" not in str(label):
                row["label"] = f"{label} (reprise {attempt})"
        trades.append(_trade_from(row, exit_tick, reason, stamp, cfg))

    def take(order, bar):
        if not hits_entry(bar, order["entry"], order["dir"], mode, through):
            return "none", None
        attempt = int(order.get("fills") or 0) + 1
        order["fills"] = attempt
        position = dict(order)
        position["attempt"] = attempt
        position["base_id"] = order.get("base_id") or order["id"]
        position["entry_t"] = bar["t"]
        if hit_sl(bar, order["dir"], order["sl"]):
            finish(position, stop_exit(order["dir"], order["sl"], mode, slip), "stop", bar["t"])
            order["state"] = "stop"
            return "closed", None
        if hit_tp(bar, order["dir"], order["tp"]):
            finish(position, order["tp"], "objectif", bar["t"])
            order["state"] = "objectif"
            return "closed", None
        order["state"] = "en position"
        return "open", position

    def arm_again(order, bar_t):
        if int(order.get("fills") or 0) >= cap:
            return False
        order["need_recover"] = True
        order["rearm_after"] = bar_t
        order["state"] = "armé" if order.get("trend") else "actif"
        return True

    def rearm_poc(reason, bar_t):
        nonlocal away, touches, poc_done
        if poc is None or reason not in ("stop", "objectif"):
            return False
        if int(poc.get("fills") or 0) >= cap:
            return False
        poc["need_reentry"] = True
        poc["rearm_after"] = bar_t
        poc_done = False
        away = False
        touches = 0
        poc["state"] = "en attente du retour"
        return True

    def after_level_close(order, reason, bar_t):
        if reason in ("stop", "objectif") and arm_again(order, bar_t):
            return
        if reason == "fin de fenêtre":
            order["state"] = "fin de fenêtre"

    def waiting_return(order, bar):
        """Pas de reprise dans la barre de sortie, ni tant que le prix n'est pas revenu du bon côté."""
        if bar["t"] <= int(order.get("rearm_after") or -1):
            return True
        if not order.get("need_recover"):
            return False
        if order["dir"] > 0 and bar["l"] > order["entry"]:
            order["need_recover"] = False
            return True
        if order["dir"] < 0 and bar["h"] < order["entry"]:
            order["need_recover"] = False
            return True
        return True

    def source_of(position):
        base = position.get("base_id") or position["id"]
        if poc and poc.get("id") == base:
            return poc
        for order in pool:
            if order.get("id") == base:
                return order
        return None

    def flatten_now(position, bar):
        exit_tick = bar["c"] - position["dir"] * slip
        finish(position, exit_tick, "fin de fenêtre", bar["t"])

    def on_poc(bar, ph, can_fill):
        nonlocal away, touches, poc_done
        if poc is None or poc_done:
            return None
        if ph == "news" or bar["t"] <= int(poc.get("rearm_after") or -1):
            return None
        level = poc["level"]
        trigger = 1 if poc.get("need_reentry") else 2
        if bar["l"] <= level <= bar["h"]:
            if not away:
                return None
            touches += 1
            away = False
            if touches < trigger:
                return None
            poc_done = True
            poc["need_reentry"] = False
            if ph != "active":
                poc["state"] = "manqué avant la fenêtre" if ph == "pre" else "expiré"
                return None
            if not can_fill:
                poc["state"] = "reporté : déjà en position"
                return None
            ref = bar["o"] if prev_close is None else prev_close
            direction = 1 if ref > level else -1
            if ref == level:
                direction = 1 if bar["o"] >= level else -1
            side = poc["sides"].get("long" if direction == 1 else "short")
            if not side:
                poc["state"] = "côté non valide"
                return None
            return {
                **side,
                "id": poc["id"],
                "base_id": poc["id"],
                "setup": "poc",
                "label": poc["label"],
                "family": poc.get("family") or "rotation",
                "role": poc.get("role"),
                "role_label": poc.get("role_label"),
                "preplace": True,
                "level": level,
                "fills": int(poc.get("fills") or 0),
            }
        if bar["h"] < level - away_need or bar["l"] > level + away_need:
            away = True
        return None

    for bar in bars:
        ph = phase_of(bar["t"])
        is_last = last_win is not None and bar["t"] == last_win["t"]
        if pos is not None:
            closed_reason = None
            if hit_sl(bar, pos["dir"], pos["sl"]):
                finish(pos, stop_exit(pos["dir"], pos["sl"], mode, slip), "stop", bar["t"])
                closed_reason = "stop"
            elif hit_tp(bar, pos["dir"], pos["tp"]):
                finish(pos, pos["tp"], "objectif", bar["t"])
                closed_reason = "objectif"
            elif is_last and allow_flatten and cfg.get("flatten_end_of_window", True):
                flatten_now(pos, bar)
                closed_reason = "fin de fenêtre"
            if closed_reason:
                source = source_of(pos)
                pos = None
                if source is poc:
                    if closed_reason == "fin de fenêtre" or not rearm_poc(closed_reason, bar["t"]):
                        poc["state"] = closed_reason
                elif source is not None:
                    after_level_close(source, closed_reason, bar["t"])
            on_poc(bar, ph, False)
            prev_close = bar["c"]
            continue

        poc_order = on_poc(bar, ph, True)
        if poc_order is not None and ph == "active":
            kind, pos = take(poc_order, bar)
            if poc:
                poc["fills"] = poc_order.get("fills") or poc.get("fills")
                if kind == "closed":
                    reason = trades[-1]["reason"] if trades else "stop"
                    if not rearm_poc(reason, bar["t"]):
                        poc["state"] = reason
                    pos = None
                elif kind == "open":
                    poc["state"] = "en position"
                else:
                    poc["state"] = "2e contact sans remplissage"
            if kind == "open" and pos is not None and is_last and allow_flatten and cfg.get("flatten_end_of_window", True):
                flatten_now(pos, bar)
                pos = None
                if poc:
                    poc["state"] = "fin de fenêtre"
            prev_close = bar["c"]
            continue

        prev_vwap = vwap_before.get(bar["t"])
        if ph == "pre":
            for order in resting:
                if order["state"] == "actif" and hit_sl(bar, order["dir"], order["sl"]):
                    order["state"] = "invalidé avant la fenêtre"
            for order in trend:
                if order["state"] == "armé" and bar["t"] > (order.get("arm_t") or 0) and hit_sl(bar, order["dir"], order["sl"]):
                    order["state"] = "invalidé avant la fenêtre"
        elif ph == "active":
            took = False
            for order in resting:
                if order["state"] != "actif":
                    continue
                if _expired_morning(order, bar):
                    order["state"] = "fenêtre matin finie"
                    continue
                if waiting_return(order, bar):
                    continue
                if hits_entry(bar, order["entry"], order["dir"], mode, through):
                    kind, pos = take(order, bar)
                    _cancel_group(order, pool)
                    took = True
                    if kind == "closed":
                        after_level_close(order, trades[-1]["reason"] if trades else "stop", bar["t"])
                        pos = None
                    elif kind == "open" and is_last and allow_flatten and cfg.get("flatten_end_of_window", True):
                        flatten_now(pos, bar)
                        pos = None
                        order["state"] = "fin de fenêtre"
                    break
                if hit_sl(bar, order["dir"], order["sl"]):
                    order["state"] = "invalidé"
            if pos is None and not took:
                for order in trend:
                    if order["state"] != "armé" or bar["t"] <= (order.get("arm_t") or 0):
                        continue
                    if _expired_morning(order, bar):
                        order["state"] = "fenêtre matin finie"
                        continue
                    if waiting_return(order, bar):
                        continue
                    if hit_sl(bar, order["dir"], order["sl"]):
                        order["state"] = "invalidé"
                        continue
                    if not _vwap_allows(order, prev_vwap, prev_close):
                        continue
                    if hits_entry(bar, order["entry"], order["dir"], mode, through):
                        kind, pos = take(order, bar)
                        _cancel_group(order, pool)
                        if kind == "closed":
                            after_level_close(order, trades[-1]["reason"] if trades else "stop", bar["t"])
                            pos = None
                        elif kind == "open" and is_last and allow_flatten and cfg.get("flatten_end_of_window", True):
                            flatten_now(pos, bar)
                            pos = None
                            order["state"] = "fin de fenêtre"
                        break
        prev_close = bar["c"]

    if pos is not None and not allow_flatten:
        last = bars[-1]
        pnl = (last["c"] - pos["entry"]) * pos["dir"]
        open_position = {
            "id": pos["id"],
            "setup": pos["setup"],
            "dir": pos["dir"],
            "entry": pos["entry"],
            "sl": pos["sl"],
            "tp": pos["tp"],
            "mark": last["c"],
            "pnl_ticks": int(pnl),
            "net_usd_6e": money_nq(pnl, cfg["commission_6e"]) if _is_nq(cfg) else money_6e(pnl, cfg["commission_6e"]),
            "entry_t": pos["entry_t"],
            "status": "open",
        }
    else:
        open_position = None
        if pos is not None and allow_flatten and last_win is not None:
            flatten_now(pos, last_win)
            pos = None

    def fills_label(order):
        fills = int(order.get("fills") or 0)
        if not fills:
            return None
        word = "prise" if fills == 1 else "prises"
        return f"{fills} {word} / {cap}"

    def last_reason(base):
        for trade in reversed(trades):
            if str(trade["id"]).split("#")[0] == base:
                return trade["reason"]
        return None

    for order in resting:
        if order["state"] == "actif":
            labeled = fills_label(order) if allow_flatten else None
            if labeled:
                order["state"] = labeled
            elif order.get("active_until"):
                order["state"] = "fenêtre matin finie"
            else:
                order["state"] = "en attente" if not allow_flatten else "expiré"
        elif order["state"] == "en position":
            order["state"] = last_reason(order["id"]) or order["state"]
    for order in trend:
        if order["state"] == "armé":
            labeled = fills_label(order) if allow_flatten else None
            order["state"] = labeled or ("en attente" if not allow_flatten else "pas de retest")
        elif order["state"] == "en attente de cassure" and allow_flatten:
            order["state"] = "pas de cassure"
        elif order["state"] == "en position":
            order["state"] = last_reason(order["id"]) or order["state"]
    if poc and poc["state"] in ("en attente du 2e contact", "en attente du retour") and allow_flatten:
        labeled = fills_label(poc)
        poc["state"] = labeled or "pas de 2e contact"
    if poc and poc["state"] == "en position":
        poc["state"] = last_reason(poc["id"]) or poc["state"]

    states = {order["id"]: order["state"] for order in resting}
    for order in trend:
        states[order["id"]] = order["state"]
    if poc:
        states[poc["id"]] = poc["state"]
    return trades, states, open_position


def _touched(price, bars):
    return any(bar["l"] <= price <= bar["h"] for bar in bars)


def weekly_levels_from(profile, label_prefix):
    if not profile:
        return []
    levels = [
        (f"POC {label_prefix}", profile["poc"]),
        (f"VAH {label_prefix}", profile["vah"]),
        (f"VAL {label_prefix}", profile["val"]),
    ]
    for zone in (profile.get("hvn_zones") or [])[:6]:
        levels.append((f"HVN {label_prefix}", zone["p"]))
    return levels


def same_contract_prior(ready, index, rolls):
    """Dernière séance du même contrat.

    Le jour du roll ne reprend pas l'échéance d'avant. Le profil de ce jour-là
    (nouvelle échéance) peut servir de veille au lendemain.
    """
    contract = contract_on(ready[index]["date"], rolls)
    for cursor in range(index - 1, -1, -1):
        prev = ready[cursor]
        if contract_on(prev["date"], rolls) != contract:
            return None
        if prev.get("too_short") or not (prev.get("tpo") or prev.get("profile")):
            continue
        return prev
    return None


def events_on(day):
    iso = day.isoformat() if not isinstance(day, str) else day
    return [event for event in NEWS if event["date"] == iso]


def is_news_skip_day(day):
    """Annonce à fort impact : la séance entière est sans trade."""
    return any(event.get("blackout") for event in events_on(day))


def is_closed_day(day):
    return any(event.get("closed") for event in events_on(day))


def window_bounds(day, cfg):
    tz = ZoneInfo(cfg["timezone"])
    sh, sm = parse_hm(cfg["trading_window"]["start"])
    eh, em = parse_hm(cfg["trading_window"]["end"])
    start = datetime.combine(day, time(sh, sm), tzinfo=tz)
    end = datetime.combine(day, time(eh, em), tzinfo=tz)
    if end <= start:
        end += timedelta(days=1)
    for event in events_on(day):
        if event.get("early_close"):
            ch, cm = parse_hm(event["early_close"])
            cap = datetime.combine(day, time(ch, cm), tzinfo=tz)
            if cap < end:
                end = cap
    return int(start.timestamp()), int(end.timestamp())


def blackouts_for(day, cfg):
    if cfg.get("apply_news_blackout", True) is False:
        return []
    tz = ZoneInfo(cfg["timezone"])
    spans = []
    for event in events_on(day):
        if not event.get("blackout") or not event.get("time"):
            continue
        hour, minute = parse_hm(event["time"])
        start = datetime.combine(day, time(hour, minute), tzinfo=tz) - timedelta(minutes=int(cfg["news_before_min"]))
        if event.get("end"):
            end_h, end_m = parse_hm(event["end"])
            end = datetime.combine(day, time(end_h, end_m), tzinfo=tz) + timedelta(minutes=int(cfg["news_after_min"]))
        else:
            end = datetime.combine(day, time(hour, minute), tzinfo=tz) + timedelta(minutes=int(cfg["news_after_min"]))
        spans.append((int(start.timestamp()), int(end.timestamp()), event["title"]))
    return spans


def news_overlaps_window(day, cfg):
    w0, w1 = window_bounds(day, cfg)
    return any(not (end <= w0 or start >= w1) for start, end, _title in blackouts_for(day, cfg))


def summarize(trades):
    closed = [trade for trade in trades if trade.get("status") == "closed"]
    wins = [trade for trade in closed if trade["net_usd_6e"] > 0]
    losses = [trade for trade in closed if trade["net_usd_6e"] < 0]
    count = len(closed)
    gross_win = sum(trade["net_usd_6e"] for trade in wins)
    gross_loss = -sum(trade["net_usd_6e"] for trade in losses)
    equity = []
    acc_r = 0.0
    acc6 = 0.0
    accm = 0.0
    peak6 = 0.0
    peakm = 0.0
    peak_r = 0.0
    max_dd6 = 0.0
    max_ddm = 0.0
    max_dd_r = 0.0
    for trade in closed:
        acc_r += trade["net_r"]
        acc6 += trade["net_usd_6e"]
        accm += trade["net_usd_m6e"]
        peak6 = max(peak6, acc6)
        peakm = max(peakm, accm)
        peak_r = max(peak_r, acc_r)
        max_dd6 = min(max_dd6, acc6 - peak6)
        max_ddm = min(max_ddm, accm - peakm)
        max_dd_r = min(max_dd_r, acc_r - peak_r)
        equity.append({
            "t": trade["exit_t"],
            "r": round(acc_r, 4),
            "usd6": round(acc6, 2),
            "usdm": round(accm, 2),
        })
    by_setup = {}
    for trade in closed:
        bucket = by_setup.setdefault(trade["setup"], {"n": 0, "wins": 0, "usd6": 0.0, "r": 0.0, "win_usd": 0.0, "loss_usd": 0.0})
        bucket["n"] += 1
        bucket["usd6"] += trade["net_usd_6e"]
        bucket["r"] += trade["net_r"]
        if trade["net_usd_6e"] > 0:
            bucket["wins"] += 1
            bucket["win_usd"] += trade["net_usd_6e"]
        elif trade["net_usd_6e"] < 0:
            bucket["loss_usd"] += trade["net_usd_6e"]
    setups = []
    for name, bucket in by_setup.items():
        loss_abs = -bucket["loss_usd"]
        setups.append({
            "setup": name,
            "n": bucket["n"],
            "wins": bucket["wins"],
            "win_rate": round(100.0 * bucket["wins"] / bucket["n"], 1) if bucket["n"] else None,
            "avg_r": round(bucket["r"] / bucket["n"], 3) if bucket["n"] else None,
            "net_usd_6e": round(bucket["usd6"], 2),
            "profit_factor": round(bucket["win_usd"] / loss_abs, 3) if loss_abs > 0 else None,
        })
    setups.sort(key=lambda row: (-row["n"], row["setup"]))
    by_family = {}
    for trade in closed:
        name = trade.get("family") or "rotation"
        bucket = by_family.setdefault(name, {"n": 0, "wins": 0, "usd6": 0.0, "r": 0.0, "win_usd": 0.0, "loss_usd": 0.0})
        bucket["n"] += 1
        bucket["usd6"] += trade["net_usd_6e"]
        bucket["r"] += trade["net_r"]
        if trade["net_usd_6e"] > 0:
            bucket["wins"] += 1
            bucket["win_usd"] += trade["net_usd_6e"]
        elif trade["net_usd_6e"] < 0:
            bucket["loss_usd"] += trade["net_usd_6e"]
    families = []
    for name, bucket in by_family.items():
        loss_abs = -bucket["loss_usd"]
        families.append({
            "family": name,
            "n": bucket["n"],
            "wins": bucket["wins"],
            "win_rate": round(100.0 * bucket["wins"] / bucket["n"], 1) if bucket["n"] else None,
            "avg_r": round(bucket["r"] / bucket["n"], 3) if bucket["n"] else None,
            "net_usd_6e": round(bucket["usd6"], 2),
            "profit_factor": round(bucket["win_usd"] / loss_abs, 3) if loss_abs > 0 else None,
        })
    families.sort(key=lambda row: (-row["n"], row["family"]))
    return {
        "n": count,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(100.0 * len(wins) / count, 1) if count else None,
        "avg_r": round(sum(trade["net_r"] for trade in closed) / count, 3) if count else None,
        "avg_gross_r": round(sum(trade["gross_r"] for trade in closed) / count, 3) if count else None,
        "profit_factor": round(gross_win / gross_loss, 3) if gross_loss > 0 else None,
        "net_usd_6e": round(acc6, 2),
        "net_usd_m6e": round(accm, 2),
        "max_dd_usd_6e": round(max_dd6, 2),
        "max_dd_usd_m6e": round(max_ddm, 2),
        "max_dd_r": round(max_dd_r, 3),
        "equity": equity,
        "by_setup": setups,
        "by_family": families,
    }


def _week_profile(bars, cfg):
    if len(bars) < 12:
        return None
    return build_profile(bars, int(cfg["profile_bin_ticks"]), float(cfg["value_area"]))


def next_trading_day(day):
    """Prochain jour ouvré, fermetures sautées."""
    cursor = day + timedelta(days=1)
    for _ in range(14):
        if cursor.weekday() < 5 and not is_closed_day(cursor):
            return cursor
        cursor += timedelta(days=1)
    return None


def session_profile_ready(session, now_ts=None):
    """Vrai quand le profil de séance est assez complet pour préparer le lendemain."""
    if not session or session.get("too_short") or session.get("closed_market"):
        return False
    if not (session.get("tpo") or session.get("profile")) or not session.get("bars"):
        return False
    last = int(session["bars"][-1]["t"])
    end = int(session["end"])
    if last >= end - 15 * 60:
        return True
    if now_ts is not None and now_ts >= end and last >= end - 90 * 60:
        return True
    return False


def levels_for_next_day(focus, target, week_bars, prev_week_profile, naked, cfg):
    """Mêmes niveaux que le lendemain verrait : semaine close, semaine en cours, POC nus."""
    levels = []
    target_week = (target.isocalendar()[0], target.isocalendar()[1])
    if focus.get("week") == target_week:
        if prev_week_profile:
            levels.extend(weekly_levels_from(prev_week_profile, "semaine"))
        developing = _week_profile(week_bars, cfg)
        if developing:
            levels.extend(weekly_levels_from(developing, "semaine en cours"))
    else:
        finished = _week_profile(week_bars, cfg)
        if finished:
            levels.extend(weekly_levels_from(finished, "semaine"))
    for node in naked or []:
        levels.append((node["label"], node["p"]))
    return levels


def build_forward_plan(focus, levels, cfg, rolls, now_ts):
    """Ordres du prochain jour ouvré, dès que le profil de la veille est là.

    Ce qui dépend de l'ouverture (dans / hors value area) ou de la séance
    asiatique reste une condition. Le règlement la lit sur les barres, dans l'ordre.
    """
    if not session_profile_ready(focus, now_ts):
        return None
    target = next_trading_day(focus["date"])
    if target is None or is_closed_day(target):
        return None
    tick = float(cfg["tick_6e"])
    from .strategy import asian_replay_rule
    asian = asian_replay_rule(cfg)
    titles = [event["title"] for event in events_on(target) if event.get("blackout")]
    news = ""
    if titles:
        news = f" Annonce au calendrier ({', '.join(titles)}) : la séance est tradée."
    if is_roll_day(target, rolls):
        info = roll_on(target, rolls) or {}
        return {
            "date": target.isoformat(),
            "mode": "roll",
            "text": (
                f"Roll {info.get('from', '')} → {info.get('to', '')} : "
                "les niveaux de l'autre échéance ne sont pas repris. "
                "Le VAH/VAL asiatique du jour, s'il existe, est une condition rejouée avant 10:00."
                + news
            ),
            "orders": [],
            "trend_rule": None,
            "asian_rule": asian,
            "prepared_from": focus["date"].isoformat(),
            "provisional": False,
        }
    ref = focus.get("tpo") or focus.get("profile")
    if not ref:
        return None
    stub = {
        "date": target,
        "open": int(ref["poc"]),
        "bars": [],
        "high": focus.get("high"),
        "low": focus.get("low"),
    }
    _mode, _text, orders, _ideas = build_orders(stub, focus, cfg, levels or [])
    priced = []
    for order in orders:
        if order.get("family") == "asie":
            continue
        tagged = dict(order)
        tagged["gate"] = "inside"
        view = _export_order(tagged, tick, cfg)
        view["gate"] = "inside"
        priced.append(view)
    trend = None
    if cfg.get("trend_enabled", True):
        trend = {
            "id": "trend-rule",
            "setup": "lvn",
            "label": "Retest LVN — si l'ouverture est hors value area",
            "direction": None,
            "trend": True,
            "replay": True,
            "conditional": True,
            "preplace": False,
            "family": "tendance",
            "role": PRIMARY_ROLE,
            "role_label": PRIMARY_LABEL,
            "gate": "outside",
            "notes": [
                "Condition : seulement si l'ouverture est hors de la value area de la veille. [E]",
                "Le sens (achat au-dessus de la VAH, vente sous la VAL) est lu sur la première barre, "
                "puis le LVN est rejoué dans l'ordre des bougies. [E]",
                "Pas un ordre ajouté après 10:00. [P]",
            ],
        }
        extra = _reentry_note(cfg)
        if extra:
            trend["notes"].append(extra)
    return {
        "date": target.isoformat(),
        "mode": "anticipe",
        "text": (
            "Préparé sur le profil de la veille (VAH, VAL, POC, singles, LVN/HVN, semaine). "
            "Rotation si l'ouverture est dans la value area, tendance sinon. "
            "Le livre asiatique est une condition sur les barres 01:00–08:00."
            + news
        ),
        "orders": priced,
        "trend_rule": trend,
        "asian_rule": asian,
        "prior_va": {
            "val": price_of(ref["val"], tick),
            "vah": price_of(ref["vah"], tick),
            "poc": price_of(ref["poc"], tick),
        },
        "prepared_from": focus["date"].isoformat(),
        "provisional": False,
    }


def _export_profile(profile, tick):
    if not profile:
        return None
    return {
        "poc": price_of(profile["poc"], tick),
        "vah": price_of(profile["vah"], tick),
        "val": price_of(profile["val"], tick),
        "bin": price_of(profile["bin_ticks"], tick),
        "bins": [
            {"p": price_of(node["p"], tick), "v": round(node["v"], 1)}
            for node in profile["bins"] if node["v"] > 0
        ],
        "hvn": [price_of(node["p"], tick) for node in profile["hvn_zones"]],
        "lvn": [price_of(node["p"], tick) for node in profile["lvn"]],
    }


def _export_tpo(tpo, tick):
    if not tpo:
        return None
    return {
        "poc": price_of(tpo["poc"], tick),
        "vah": price_of(tpo["vah"], tick),
        "val": price_of(tpo["val"], tick),
        "singles": [
            {"lo": price_of(zone["lo"], tick), "hi": price_of(zone["hi"], tick), "rows": zone["rows"]}
            for zone in tpo["singles"]
        ],
        "rows": [
            {
                "p": price_of(row["p"], tick),
                "n": row["n"],
                "letters": row["letters"],
                "single": row["single"],
                "in_va": row["in_va"],
            }
            for row in tpo["rows"]
        ],
    }


def _export_order(order, tick, cfg):
    def side_view(side, direction_name):
        if not side:
            return None
        return {
            "direction": direction_name,
            "entry": price_of(side["entry"], tick),
            "sl": price_of(side["sl"], tick),
            "tp": price_of(side["tp"], tick),
            "risk_ticks": side["risk"],
            "reward_ticks": side["reward"],
            "rr": round(side["rr"], 2),
            "risk_usd_6e": round(side["risk"] * (5.0 if _is_nq(cfg) else 6.25), 2),
            "risk_usd_m6e": round((money_mnq(-side["risk"], 0) if _is_nq(cfg) else money_m6e(-side["risk"], 0)) * -1, 2),
            "node": price_of(side["node"], tick),
        }

    view = {
        "id": order["id"],
        "setup": order["setup"],
        "label": order["label"],
        "preplace": bool(order.get("preplace")),
        "conditional": bool(order.get("conditional")),
        "direction": "ACHAT" if order.get("dir") == 1 else "VENTE" if order.get("dir") == -1 else "CONDITIONNEL",
        "entry": price_of(order.get("entry"), tick),
        "sl": price_of(order.get("sl"), tick),
        "tp": price_of(order.get("tp"), tick),
        "level": price_of(order.get("level"), tick),
        "risk_ticks": order.get("risk"),
        "reward_ticks": order.get("reward"),
        "rr": round(order["rr"], 2) if order.get("rr") is not None else None,
        "risk_usd_6e": round(order["risk"] * (5.0 if _is_nq(cfg) else 6.25), 2) if order.get("risk") else None,
        "risk_usd_m6e": round(abs(money_mnq(-order["risk"], 0) if _is_nq(cfg) else money_m6e(-order["risk"], 0)), 2) if order.get("risk") else None,
        "confluence": [
            {"name": hit["name"], "price": price_of(hit["p"], tick), "ticks": hit["ticks"]}
            for hit in order.get("confluence") or []
        ],
        "notes": order.get("notes") or [],
        "sources": ["E", "P", "K"],
        "family": order.get("family") or "rotation",
        "role": order.get("role") or (SECONDARY_ROLE if order.get("family") == "asie" else PRIMARY_ROLE),
        "role_label": order.get("role_label") or (SECONDARY_LABEL if order.get("family") == "asie" else PRIMARY_LABEL),
    }
    if order.get("trend"):
        view["trend"] = True
        view["require_vwap"] = bool(order.get("require_vwap"))
    if order.get("active_until") is not None:
        view["active_until"] = int(order["active_until"])
    if order.get("one_group"):
        view["one_group"] = order["one_group"]
    if order.get("arm_t") is not None:
        view["arm_t"] = int(order["arm_t"])
    if order.get("gate"):
        view["gate"] = order["gate"]
    if order.get("replay"):
        view["replay"] = True
    if order.get("conditional") and order.get("sides"):
        view["scenarios"] = [
            side for side in (
                side_view(order["sides"].get("long"), "ACHAT"),
                side_view(order["sides"].get("short"), "VENTE"),
            ) if side
        ]
    elif not order.get("sides"):
        reward = order.get("reward") or 0
        risk = order.get("risk") or 0
        slip = int(cfg["stop_slippage_ticks"])
        if risk:
            if _is_nq(cfg):
                win = money_nq(reward, cfg["commission_6e"])
                loss = abs(money_nq(-(risk + slip), cfg["commission_6e"]))
                win_m = money_mnq(reward, cfg["commission_m6e"])
                loss_m = abs(money_mnq(-(risk + slip), cfg["commission_m6e"]))
                gross_m = abs(money_mnq(-risk, 0))
            else:
                win = money_6e(reward, cfg["commission_6e"])
                loss = abs(money_6e(-(risk + slip), cfg["commission_6e"]))
                win_m = money_m6e(reward, cfg["commission_m6e"])
                loss_m = abs(money_m6e(-(risk + slip), cfg["commission_m6e"]))
                gross_m = abs(money_m6e(-risk, 0))
            view["rr_net_6e"] = round(win / loss, 2) if loss else None
            view["win_usd_6e"] = round(win, 2)
            view["loss_usd_6e_cons"] = round(loss, 2)
            view["rr_net_m6e"] = round(win_m / loss_m, 2) if loss_m else None
            view["risk_usd_m6e"] = round(gross_m, 2)
            if _is_nq(cfg):
                view["risk_usd_nq"] = view.get("risk_usd_6e")
                view["risk_usd_mnq"] = view.get("risk_usd_m6e")
                view["win_usd_nq"] = view["win_usd_6e"]
                view["loss_usd_nq_cons"] = view["loss_usd_6e_cons"]
    return view


def _export_trade(trade, tick, day):
    return {
        "id": trade["id"],
        "date": day.isoformat(),
        "setup": trade["setup"],
        "family": trade.get("family") or "rotation",
        "label": trade.get("label") or trade["setup"],
        "direction": "ACHAT" if trade["dir"] == 1 else "VENTE",
        "entry": price_of(trade["entry"], tick),
        "sl": price_of(trade["sl"], tick),
        "tp": price_of(trade["tp"], tick),
        "exit": price_of(trade["exit"], tick),
        "reason": trade["reason"],
        "pnl_ticks": trade["pnl_ticks"],
        "net_usd_6e": trade["net_usd_6e"],
        "net_usd_m6e": trade["net_usd_m6e"],
        "net_r": round(trade["net_r"], 3),
        "gross_r": round(trade["gross_r"], 3),
        "attempt": int(trade.get("attempt") or 1),
        "risk_ticks": trade["risk_ticks"],
        "entry_t": trade["entry_t"],
        "exit_t": trade["exit_t"],
    }


def _session_row(session, tick, rolls):
    profile = session.get("profile") or {}
    tpo = session.get("tpo") or {}
    roll = roll_on(session["date"], rolls)
    return {
        "date": session["date"].isoformat(),
        "contract": session.get("contract"),
        "roll": bool(session.get("roll")),
        "roll_from": roll["from"] if roll else None,
        "roll_to": roll["to"] if roll else None,
        "closed": bool(session.get("closed_market")),
        "mode": session.get("mode"),
        "bars": len(session["bars"]),
        "open": price_of(session.get("open"), tick),
        "high": price_of(session.get("high"), tick),
        "low": price_of(session.get("low"), tick),
        "close": price_of(session.get("close"), tick),
        "poc_vol": price_of(profile.get("poc"), tick),
        "vah_vol": price_of(profile.get("vah"), tick),
        "val_vol": price_of(profile.get("val"), tick),
        "poc_tpo": price_of(tpo.get("poc"), tick),
        "vah_tpo": price_of(tpo.get("vah"), tick),
        "val_tpo": price_of(tpo.get("val"), tick),
    }


def aggregate(bars, seconds, tick):
    candles = []
    current = None
    bucket = None
    for bar in bars:
        key = bar["t"] - (bar["t"] % seconds)
        if current is None or key != bucket:
            if current:
                candles.append(current)
            bucket = key
            current = {
                "time": key,
                "open": price_of(bar["o"], tick),
                "high": price_of(bar["h"], tick),
                "low": price_of(bar["l"], tick),
                "close": price_of(bar["c"], tick),
                "volume": bar["v"] or 0,
            }
        else:
            current["high"] = max(current["high"], price_of(bar["h"], tick))
            current["low"] = min(current["low"], price_of(bar["l"], tick))
            current["close"] = price_of(bar["c"], tick)
            current["volume"] += bar["v"] or 0
    if current:
        candles.append(current)
    for candle in candles:
        candle["volume"] = round(candle["volume"], 0)
    return candles


def _naked_public(naked, last_price, tick, cfg, exclude_day):
    items = []
    for node in naked:
        if node.get("kind") == "day" and node.get("date") == exclude_day:
            continue
        if abs(node["p"] - last_price) > int(cfg["naked_max_distance_ticks"]):
            continue
        items.append(node)
    items.sort(key=lambda node: abs(node["p"] - last_price))
    trimmed = items[: int(cfg["naked_max"])]
    return [
        {
            "price": price_of(node["p"], tick),
            "kind": node["kind"],
            "label": node["label"],
            "date": node["date"],
            "res": node.get("res", "5m"),
        }
        for node in trimmed
    ]


def _calendar(rolls):
    events = [dict(event) for event in NEWS]
    for roll in rolls:
        if roll["date"] < date(2026, 1, 1) or roll["date"] > date(2028, 6, 30):
            continue
        events.append({
            "date": roll["date"].isoformat(),
            "title": f"Roll {roll['from']} → {roll['to']}",
            "kind": "roll",
            "roll": True,
            "confirmed": roll["confirmed"],
            "from": roll["from"],
            "to": roll["to"],
            "last_trade": roll["last_trade"].isoformat(),
            "tag": "G" if roll["confirmed"] else "P",
            "blackout": False,
        })
    events.sort(key=lambda event: (event["date"], event.get("title") or ""))
    return events


def _iso(stamp, tz):
    return datetime.fromtimestamp(int(stamp), tz).isoformat()


def _trend_rule(session, prior, mode, cfg):
    if mode not in ("desequilibre", "indefini") or not cfg.get("trend_enabled", True) or prior is None:
        return None
    ref = prior.get("tpo") or prior.get("profile")
    if not ref or ref["val"] <= session["open"] <= ref["vah"]:
        return None
    return {
        "id": "trend-rule",
        "setup": "lvn",
        "label": "Retest LVN — si cassure confirmée + retest du LVN côté VWAP",
        "direction": "ACHAT" if session["open"] > ref["vah"] else "VENTE",
        "trend": True,
        "replay": True,
        "conditional": True,
        "preplace": False,
        "family": "tendance",
        "role": PRIMARY_ROLE,
        "role_label": PRIMARY_LABEL,
        "notes": [
            "Si cassure confirmée + retest du LVN côté VWAP. Pas d'ordre posé à l'avance. [E]",
            "Au règlement, le journal rejoue les barres dans l'ordre : le LVN n'existe qu'à partir des bougies déjà closes. [E]",
            *([_reentry_note(cfg)] if _reentry_note(cfg) else []),
        ],
    }


def morning_refresh_at(day, cfg):
    """08:00 Europe/Paris, le jour `day`."""
    tz = ZoneInfo(cfg["timezone"])
    hour, minute = parse_hm(MORNING_REFRESH_HM)
    return datetime.combine(day, time(hour, minute), tzinfo=tz)


def reads_morning_price(now, day, cfg):
    """Vrai à partir de 08:00 Paris le jour même, y compris après la fenêtre."""
    if now is None:
        return False
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local = now.astimezone(ZoneInfo(cfg["timezone"]))
    if local.date() != day:
        return False
    return local >= morning_refresh_at(day, cfg)


def in_morning_refresh_window(now, day, cfg, window_start=None):
    """08:00 inclus, strictement avant l'ouverture de la fenêtre (10:00)."""
    if not reads_morning_price(now, day, cfg):
        return False
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if window_start is None:
        window_start, _end = window_bounds(day, cfg)
    return int(now.timestamp()) < int(window_start)


def morning_reference_open(session, cfg):
    """Dernier cours avant 08:00. Sans barre, on garde l'ouverture de séance."""
    fallback = session.get("open")
    bars = session.get("bars") or []
    if fallback is None:
        return fallback
    cutoff = int(morning_refresh_at(session["date"], cfg).timestamp())
    prior = [bar for bar in bars if int(bar["t"]) < cutoff]
    if not prior:
        return int(fallback)
    return int(prior[-1]["c"])


def morning_view(session, prior, cfg, levels):
    """Même construction que le plan du jour, lue sur le cours de 08:00."""
    priced = dict(session)
    priced["open"] = morning_reference_open(session, cfg)
    mode, text, orders, ideas = build_orders(
        priced, prior, cfg, levels or [], price_label="Cours de 08:00",
    )
    return mode, text, orders, ideas, _trend_rule(priced, prior, mode, cfg)


def _stats_public(trades):
    stats = summarize(trades)
    stats.pop("equity", None)
    return stats


def _legacy_book(contexts, now):
    """Anciennes règles, sur les mêmes séances : comparaison du backtest."""
    old = load_config()
    old["min_stop_ticks"] = 8
    old["trading_window"] = {"start": "09:00", "end": "17:30"}
    old["trend_enabled"] = False
    old["asian_enabled"] = False
    old["skip_news_days"] = False
    old["max_trades_per_level"] = 1
    tz = ZoneInfo(old["timezone"])
    stamp = int(now.timestamp())
    local = now.astimezone(tz)
    touch = []
    cons = []
    for ctx in contexts:
        session = ctx["session"]
        if session.get("roll") or session.get("closed_market") or session.get("too_short"):
            continue
        _mode, _text, orders, _ideas = build_orders(session, ctx["prior"], old, ctx["levels"])
        window = window_bounds(session["date"], old)
        allow = not (local.date() == session["date"] and window[0] <= stamp < window[1])
        for name, bucket in (("touch", touch), ("conservative", cons)):
            trades, _states, _open = simulate(orders, session["bars"], old, name, window, [], allow)
            bucket.extend(trades)
    return {
        "label": "Anciennes règles",
        "rules": (
            "Stop plancher 8 ticks, fenêtre 09:00–17:30, rotation seule "
            "(singles, POC, VAL, VAH), pas de filtre news sur l'historique."
        ),
        "touch": _stats_public(touch),
        "conservative": _stats_public(cons),
    }


def build_site(raw_5m, raw_1h=None, raw_1d=None, cfg=None, now=None):
    cfg = cfg or load_config()
    tick = float(cfg["tick_6e"])
    tz = ZoneInfo(cfg["timezone"])
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    rolls = build_rolls()
    bars = ingest(raw_5m, tick)
    sessions = [analyze_session(session, cfg) for session in group_sessions(bars, cfg)]
    for session in sessions:
        session["contract"] = contract_on(session["date"], rolls)
        session["roll"] = is_roll_day(session["date"], rolls)
        session["closed_market"] = is_closed_day(session["date"])

    week_bars = []
    week_id = None
    prev_week = None
    naked = []
    plans = []
    replay = []
    trades_touch = []
    trades_cons = []
    open_touch = None
    open_cons = None
    days = {
        "sessions": len(sessions),
        "rotation": 0,
        "desequilibre": 0,
        "indefini": 0,
        "roll": 0,
        "ferme": 0,
        "sans_veille": 0,
        "trop_courte": 0,
        "with_orders": 0,
        "news": 0,
    }

    for index, session in enumerate(sessions):
        if week_id is None:
            week_id = session["week"]
        elif session["week"] != week_id:
            profile = _week_profile(week_bars, cfg)
            if profile:
                prev_week = {"profile": profile, "week": week_id, "res": "5m"}
                naked.append({
                    "p": profile["poc"],
                    "kind": "week",
                    "label": f"POC S{week_id[1]}",
                    "date": sessions[index - 1]["date"].isoformat(),
                    "res": "5m",
                })
            week_bars = []
            week_id = session["week"]

        developing = None
        dev_profile = _week_profile(week_bars, cfg)
        if dev_profile:
            developing = {"profile": dev_profile}

        prior = same_contract_prior(sessions, index, rolls)
        levels = []
        if prev_week:
            levels += weekly_levels_from(prev_week["profile"], "semaine")
        if developing:
            levels += weekly_levels_from(developing["profile"], "semaine en cours")
        for node in naked:
            levels.append((node["label"], node["p"]))
        replay.append({"session": session, "prior": prior, "levels": list(levels)})

        allow_flatten = True
        local_now = now.astimezone(tz)
        w0, w1 = window_bounds(session["date"], cfg)
        if local_now.date() == session["date"] and w0 <= int(now.timestamp()) < w1:
            allow_flatten = False

        news_titles = ", ".join(
            event["title"] for event in events_on(session["date"]) if event.get("blackout")
        )
        if session["roll"]:
            mode, text, orders, ideas = build_orders(session, None, cfg, [])
            roll = roll_on(session["date"], rolls)
            asian_n = sum(1 for order in orders if order.get("family") == "asie")
            text = (
                f"Roll {roll['from']} → {roll['to']} : les niveaux d'Erwan de l'autre échéance "
                "ne sont pas repris. "
                + (
                    f"Stratégie secondaire : {asian_n} ordre(s) VAH/VAL asiatique(s) du jour."
                    if asian_n else
                    "Pas d'ordre asiatique utilisable sur cette séance."
                )
            )
            mode = "roll"
            days["roll"] += 1
            if news_titles:
                days["news"] += 1
                text += f" Annonce au calendrier ({news_titles}) : la séance n'est pas sautée."
        elif session["closed_market"]:
            mode, text = "ferme", "Marché fermé : pas de trade. [G]"
            orders, ideas = [], []
            days["ferme"] += 1
        elif cfg.get("skip_news_days", False) and is_news_skip_day(session["date"]):
            mode, text = "news", (
                f"Annonce à fort impact ({news_titles}) : pas de trade sur toute la séance. [P]"
            )
            orders, ideas = [], []
            days["news"] += 1
        elif session["too_short"]:
            mode, text = "trop_courte", "Séance trop courte pour un profil fiable."
            orders, ideas = [], []
            days["trop_courte"] += 1
        else:
            mode, text, orders, ideas = build_orders(session, prior, cfg, levels)
            days[mode] = days.get(mode, 0) + 1
            if news_titles:
                days["news"] += 1
                text = f"{text} Annonce au calendrier ({news_titles}) : la séance est tradée."

        session["mode"] = mode
        if any(order.get("preplace") or order.get("trend") for order in orders):
            days["with_orders"] += 1

        blackouts = blackouts_for(session["date"], cfg)
        touch_trades, touch_states, touch_open = simulate(
            orders, session["bars"], cfg, "touch", (w0, w1), blackouts, allow_flatten
        )
        cons_trades, cons_states, cons_open = simulate(
            orders, session["bars"], cfg, "conservative", (w0, w1), blackouts, allow_flatten
        )
        for trade in touch_trades:
            trade["label"] = next((order["label"] for order in orders if order["id"] == trade["id"]), trade["setup"])
            trades_touch.append((session["date"], trade))
        for trade in cons_trades:
            trade["label"] = next((order["label"] for order in orders if order["id"] == trade["id"]), trade["setup"])
            trades_cons.append((session["date"], trade))
        if touch_open:
            open_touch = (session["date"], touch_open)
        if cons_open:
            open_cons = (session["date"], cons_open)

        plan_mode, plan_text, plan_source, plan_ideas = mode, text, orders, ideas
        trend_rule = _trend_rule(session, prior, mode, cfg)
        # Le backtest garde l'ouverture de minuit. Le plan du jour, à partir de
        # 08:00, se relit sur le dernier cours d'avant 08:00 : c'est lui que le
        # journal peut figer avant 10:00. Après 10:00 le journal n'en tient plus compte.
        if (
            reads_morning_price(now, session["date"], cfg)
            and not session["roll"]
            and not session["closed_market"]
            and not session["too_short"]
            and morning_reference_open(session, cfg) != session["open"]
        ):
            plan_mode, plan_text, plan_source, plan_ideas, trend_rule = morning_view(
                session, prior, cfg, levels,
            )
            if news_titles and plan_mode not in ("ferme",):
                plan_text = (
                    f"{plan_text} Annonce au calendrier ({news_titles}) : la séance est tradée."
                )
        plan_orders = []
        same_as_backtest = plan_source is orders
        for order in plan_source:
            exported = _export_order(order, tick, cfg)
            if same_as_backtest:
                exported["sim"] = {
                    "touch": touch_states.get(order["id"]),
                    "conservative": cons_states.get(order["id"]),
                }
            plan_orders.append(exported)
        plans.append({
            "date": session["date"].isoformat(),
            "contract": session["contract"],
            "mode": plan_mode,
            "text": plan_text,
            "live": not allow_flatten,
            "news": [
                {"title": event["title"], "time": event.get("time"), "tag": event.get("tag"), "blackout": bool(event.get("blackout"))}
                for event in events_on(session["date"])
            ],
            "blackouts": [
                {"start": start, "end": end, "title": title}
                for start, end, title in blackouts
            ],
            "window": {"start": w0, "end": w1},
            "orders": plan_orders,
            "ideas": [_export_order(idea, tick, cfg) for idea in plan_ideas],
            "trend_rule": trend_rule,
            "prior_date": prior["date"].isoformat() if prior else None,
        })

        naked = [node for node in naked if not _touched(node["p"], session["bars"])]
        if not session["roll"] and not session["too_short"]:
            if session.get("profile"):
                naked.append({
                    "p": session["profile"]["poc"],
                    "kind": "day",
                    "label": f"VPOC {session['date'].strftime('%d/%m')}",
                    "date": session["date"].isoformat(),
                    "res": "5m",
                })
            if session.get("tpo") and session.get("profile"):
                if abs(session["tpo"]["poc"] - session["profile"]["poc"]) > int(cfg["tpo_row_ticks"]):
                    naked.append({
                        "p": session["tpo"]["poc"],
                        "kind": "day",
                        "label": f"POC TPO {session['date'].strftime('%d/%m')}",
                        "date": session["date"].isoformat(),
                        "res": "5m",
                    })
        week_bars.extend(session["bars"])

    current_week = _week_profile(week_bars, cfg)
    focus = sessions[-1] if sessions else None
    prior_chart = sessions[-2] if len(sessions) > 1 else None
    tick_cfg = tick

    def candles_for(session, seconds):
        return aggregate(session["bars"], seconds, tick_cfg) if session else []

    show_weeks = []
    if sessions:
        weeks = []
        for session in sessions:
            if session["week"] not in weeks:
                weeks.append(session["week"])
        show_weeks = weeks[-2:]
    week_bars_visible = [bar for session in sessions if session["week"] in show_weeks for bar in session["bars"]]

    focus_plan = plans[-1] if plans else None
    if focus:
        target = next_trading_day(focus["date"])
        if target is not None:
            forward = build_forward_plan(
                focus,
                levels_for_next_day(
                    focus, target, week_bars,
                    (prev_week or {}).get("profile"), naked, cfg,
                ),
                cfg, rolls, int(now.timestamp()),
            )
            if forward:
                plans.append(forward)
    exported_touch = [_export_trade(trade, tick, day) for day, trade in trades_touch]
    exported_cons = [_export_trade(trade, tick, day) for day, trade in trades_cons]
    stats_touch = summarize([trade for _day, trade in trades_touch])
    stats_cons = summarize([trade for _day, trade in trades_cons])
    from .strategy import asian_study, entry_comparison

    last_price = focus["close"] if focus else 0
    exclude = focus["date"].isoformat() if focus else ""
    naked_view = _naked_public(naked, last_price, tick, cfg, exclude)

    prev_close = prior_chart["close"] if prior_chart else None
    quote = None
    if focus:
        change = focus["close"] - prev_close if prev_close is not None else 0
        quote = {
            "last": price_of(focus["close"], tick),
            "change": price_of(change, tick) if prev_close is not None else None,
            "change_pct": round(100.0 * change / prev_close, 3) if prev_close else None,
            "asof": _iso(focus["bars"][-1]["t"], tz),
            "session": focus["date"].isoformat(),
        }

    contract_now = contract_on((focus["date"] if focus else now.astimezone(tz).date()), rolls)
    upcoming = next((roll for roll in rolls if roll["date"] >= (focus["date"] if focus else now.astimezone(tz).date())), None)

    intraday = None
    if focus:
        intraday = {
            "date": focus["date"].isoformat(),
            "contract": focus["contract"],
            "mode": focus_plan["mode"] if focus_plan else focus["mode"],
            "text": focus_plan["text"] if focus_plan else "",
            "live": bool(focus_plan and focus_plan["live"]),
            "open": price_of(focus["open"], tick),
            "high": price_of(focus["high"], tick),
            "low": price_of(focus["low"], tick),
            "close": price_of(focus["close"], tick),
            "ib": None if not focus.get("ib") else {
                "high": price_of(focus["ib"]["h"], tick),
                "low": price_of(focus["ib"]["l"], tick),
            },
            "vwap_unweighted": focus["vwap_unweighted"],
            "candles": candles_for(focus, 300),
            "vwap": [
                {"time": point["t"], "value": price_of(point["v"], tick)}
                for point in focus["vwap"]
            ],
            "profile": _export_profile(focus.get("profile"), tick),
            "tpo": _export_tpo(focus.get("tpo"), tick),
            "prev_date": prior_chart["date"].isoformat() if prior_chart else None,
            "prev_contract": prior_chart["contract"] if prior_chart else None,
            "tpo_prev": _export_tpo(prior_chart.get("tpo"), tick) if prior_chart else None,
            "profile_prev": _export_profile(prior_chart.get("profile"), tick) if prior_chart else None,
            "prev_levels": None if not prior_chart else {
                "poc": price_of((prior_chart.get("tpo") or {}).get("poc"), tick),
                "vah": price_of((prior_chart.get("tpo") or {}).get("vah"), tick),
                "val": price_of((prior_chart.get("tpo") or {}).get("val"), tick),
                "vpoc": price_of((prior_chart.get("profile") or {}).get("poc"), tick),
                "vah_vol": price_of((prior_chart.get("profile") or {}).get("vah"), tick),
                "val_vol": price_of((prior_chart.get("profile") or {}).get("val"), tick),
                "high": price_of(prior_chart["high"], tick),
                "low": price_of(prior_chart["low"], tick),
                "singles": [
                    {"lo": price_of(zone["lo"], tick), "hi": price_of(zone["hi"], tick), "rows": zone["rows"]}
                    for zone in (prior_chart.get("tpo") or {}).get("singles") or []
                ],
            },
        }

    weekly = {
        "candles": aggregate(week_bars_visible, 1800, tick),
        "prev": None if not prev_week else {
            "label": f"S{prev_week['week'][1]}",
            "res": prev_week["res"],
            **(_export_profile(prev_week["profile"], tick) or {}),
        },
        "current": None if not current_week else {
            "label": f"S{week_id[1]}" if week_id else "semaine",
            "res": "5m",
            **(_export_profile(current_week, tick) or {}),
        },
        "naked": naked_view,
    }

    return {
        "generated_at": now.astimezone(tz).isoformat(),
        "timezone": cfg["timezone"],
        "source": {
            "vendor": "Yahoo Finance",
            "symbol": "6E=F",
            "interval": "5m",
            "n_5m": len(bars),
            "first_5m": _iso(bars[0]["t"], tz) if bars else None,
            "last_5m": _iso(bars[-1]["t"], tz) if bars else None,
            "n_1h": len(raw_1h or []),
            "n_1d": len(raw_1d or []),
            "volume": "Volume boursier Yahoo du continu 6E=F, pas le volume filtré tick par tick d'ATAS.",
        },
        "contract": {
            "name": contract_now,
            "next_roll": upcoming["date"].isoformat() if upcoming else None,
            "next_to": upcoming["to"] if upcoming else None,
            "next_confirmed": bool(upcoming["confirmed"]) if upcoming else False,
        },
        "quote": quote,
        "config": cfg,
        "calendar": _calendar(rolls),
        "calendar_note": NEWS_NOTE,
        "sessions": [_session_row(session, tick, rolls) for session in sessions],
        "weekly": weekly,
        "intraday": intraday,
        "plan": focus_plan,
        "plans": plans,
        "backtest": {
            "touch": {**stats_touch, "trades": exported_touch},
            "conservative": {**stats_cons, "trades": exported_cons},
            "open_touch": None if not open_touch else {
                "date": open_touch[0].isoformat(),
                "net_usd_6e": open_touch[1]["net_usd_6e"],
                "pnl_ticks": open_touch[1]["pnl_ticks"],
                "setup": open_touch[1]["setup"],
            },
            "open_conservative": None if not open_cons else {
                "date": open_cons[0].isoformat(),
                "net_usd_6e": open_cons[1]["net_usd_6e"],
                "pnl_ticks": open_cons[1]["pnl_ticks"],
                "setup": open_cons[1]["setup"],
            },
            "days": days,
            "warning": (
                "Stop, fenêtre, reprises par niveau et choix des setups ont été faits "
                "sur ce même échantillon. Ce n'est pas une validation hors échantillon."
            ),
            "baseline": _legacy_book(replay, now),
            "asian": asian_study(sessions, cfg, now=now),
            "reentry": entry_comparison(replay, cfg, now=now),
            "assumptions": {
                "touch": "Remplissage dès que la barre touche le prix limite. Stop au prix exact. Commission déduite.",
                "conservative": (
                    f"Entrée seulement si le prix dépasse le limite d'au moins {cfg['through_ticks']} tick. "
                    f"Stop glissé de {cfg['stop_slippage_ticks']} tick. "
                    f"Commission {cfg['commission_6e']} $ / côté en 6E "
                    f"({2 * float(cfg['commission_6e']):.2f} $ l'aller-retour, 1 contrat) "
                    f"et {cfg['commission_m6e']} $ / côté en M6E. "
                    "Si le stop et l'objectif sont dans la même barre, le stop est touché en premier. "
                    f"Jusqu'à {trade_cap(cfg)} trades par niveau si le prix revient après un objectif ou un stop."
                ),
            },
        },
    }


def cme_hours_paris(day):
    """Équivalent Paris de la séance CME 17:00–16:00 Chicago, pour afficher l'écart DST."""
    start, end = session_bounds(day, {"align_cme": True, "timezone": "Europe/Paris", "profile_session": {"start": "00:00", "end": "23:00"}})
    tz = ZoneInfo("Europe/Paris")
    return start.astimezone(tz).strftime("%H:%M"), end.astimezone(tz).strftime("%H:%M")
