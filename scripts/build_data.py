"""Télécharge le 6E, fusionne l'historique et écrit les JSON du site.

Source : Yahoo Finance, symbole continu `6E=F` (yfinance). Les barres 5 min
servent aux profils, aux ordres et au backtest. Les barres 1 h et journalières
sont archivées pour allonger l'historique ; les niveaux affichés restent en 5 min.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import yfinance as yf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.core import build_site, load_config  # noqa: E402
from engine.journal import update_journal  # noqa: E402

DATA = ROOT / "data"
SYMBOL = "6E=F"
NQ_SYMBOL = "NQ=F"


def _flatten(frame):
    if isinstance(frame.columns, pd.MultiIndex):
        frame = frame.copy()
        frame.columns = [str(col[0]) for col in frame.columns]
    return frame


def _download(interval, period, symbol=SYMBOL):
    frame = yf.download(
        symbol,
        period=period,
        interval=interval,
        auto_adjust=False,
        progress=False,
        threads=False,
    )
    if frame is None or len(frame) == 0:
        raise RuntimeError(f"Yahoo n'a rien renvoyé pour {symbol} {interval} {period}")
    frame = _flatten(frame)
    if getattr(frame.index, "tz", None) is None:
        frame.index = frame.index.tz_localize("America/New_York")
    frame.index = frame.index.tz_convert("UTC")
    bars = []
    for stamp, row in frame.iterrows():
        try:
            close = float(row["Close"])
            high = float(row["High"])
            low = float(row["Low"])
            open_ = float(row["Open"])
        except (TypeError, ValueError, KeyError):
            continue
        if close != close or high != high or low != low or open_ != open_:
            continue
        volume = row["Volume"] if "Volume" in row else 0
        try:
            volume = float(volume or 0)
        except (TypeError, ValueError):
            volume = 0.0
        if volume != volume or volume < 0:
            volume = 0.0
        bars.append({
            "t": int(stamp.timestamp()),
            "o": round(open_, 6),
            "h": round(high, 6),
            "l": round(low, 6),
            "c": round(close, 6),
            "v": round(volume, 2),
        })
    bars.sort(key=lambda bar: bar["t"])
    return bars


def _load(path):
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict) and "bars" in payload:
        return list(payload["bars"])
    if isinstance(payload, list):
        return payload
    return []


def _merge(old, new):
    merged = {int(bar["t"]): bar for bar in old}
    for bar in new:
        merged[int(bar["t"])] = bar
    return [merged[stamp] for stamp in sorted(merged)]


def _write_bars(path, interval, bars, symbol=SYMBOL):
    payload = {
        "symbol": symbol,
        "interval": interval,
        "source": "Yahoo Finance",
        "updated": datetime.now(timezone.utc).isoformat(),
        "bars": bars,
    }
    path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")


def _volume_ok(bars):
    if not bars:
        return False
    positive = sum(1 for bar in bars if (bar.get("v") or 0) > 0)
    return positive >= max(10, int(0.5 * len(bars)))


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    print("Téléchargement Yahoo Finance 6E=F…")
    fresh_5m = _download("5m", "60d")
    fresh_1h = _download("1h", "730d")
    fresh_1d = _download("1d", "5y")
    if not _volume_ok(fresh_5m):
        raise RuntimeError("Le volume Yahoo des barres 5 min est vide : source inutilisable.")
    bars_5m = _merge(_load(DATA / "bars_5m.json"), fresh_5m)
    bars_1h = _merge(_load(DATA / "bars_1h.json"), fresh_1h)
    bars_1d = _merge(_load(DATA / "bars_1d.json"), fresh_1d)
    _write_bars(DATA / "bars_5m.json", "5m", bars_5m)
    _write_bars(DATA / "bars_1h.json", "1h", bars_1h)
    _write_bars(DATA / "bars_1d.json", "1d", bars_1d)
    print(f"Historique : {len(bars_5m)} barres 5 min, {len(bars_1h)} barres 1 h, {len(bars_1d)} journées.")

    cfg = load_config(ROOT / "config.json")
    site = build_site(bars_5m, bars_1h, bars_1d, cfg=cfg)
    (DATA / "site.json").write_text(json.dumps(site, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    touch = site["backtest"]["touch"]
    cons = site["backtest"]["conservative"]
    print(
        "Backtest contact :",
        touch["n"], "trades, win", touch["win_rate"],
        "R", touch["avg_r"], "PF", touch["profit_factor"],
        "DD", touch["max_dd_usd_6e"], "PnL", touch["net_usd_6e"],
    )
    print(
        "Backtest conservateur :",
        cons["n"], "trades, win", cons["win_rate"],
        "R", cons["avg_r"], "PF", cons["profit_factor"],
        "DD", cons["max_dd_usd_6e"], "PnL", cons["net_usd_6e"],
    )
    print("Jours :", json.dumps(site["backtest"]["days"], ensure_ascii=False))
    plan = site.get("plan") or {}
    print("Plan", plan.get("date"), plan.get("mode"), "ordres", len(plan.get("orders") or []))
    if site.get("quote"):
        print("Dernier", site["quote"]["last"], site["source"]["last_5m"])
    journal = update_journal(site, bars_5m, cfg)
    print(
        "Journal papier :",
        len(journal["days"]), "jours, cumul",
        journal["cumulative"]["usd_6e"], "$ 6E",
    )
    dec10 = next((day for day in journal["days"] if day["date"] == "2026-12-10"), None)
    if dec10:
        print("10 déc.", dec10["phase"], dec10["day_type"], dec10["reason"])
    _publish_nq()


def _publish_nq():
    from engine.nq import load_nq_config, publish_nq

    print("Téléchargement Yahoo Finance NQ=F…")
    try:
        fresh = _download("5m", "60d", NQ_SYMBOL)
    except Exception as error:
        print("NQ non mis à jour :", error)
        return
    if not _volume_ok(fresh):
        print("NQ non mis à jour : volume 5 min vide.")
        return
    path = DATA / "nq_bars_5m.json"
    bars = _merge(_load(path), fresh)
    _write_bars(path, "5m", bars, NQ_SYMBOL)
    print(f"NQ : {len(bars)} barres 5 min.")
    book, snapshot = publish_nq(bars, load_nq_config())
    plan = (snapshot or {}).get("plan") or {}
    print(
        "Journal NQ :",
        len(book["days"]), "jours, cumul",
        book["cumulative"]["usd_nq"], "$ NQ, plan",
        plan.get("date"), plan.get("mode"), "ordres", len(plan.get("orders") or []),
    )


if __name__ == "__main__":
    main()
