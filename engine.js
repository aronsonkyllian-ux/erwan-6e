/* Recalcul navigateur du backtest (mêmes règles que engine/core.py).
   Les profils et les ordres viennent du JSON ; on rejoue seulement les fills
   si la fenêtre, la traversée, le glissement ou les commissions changent. */
(function (root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.ErwanBacktest = api;
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";
  const TICK = 0.00005;

  function toTick(price) {
    return Math.round(Number(price) / TICK);
  }

  function priceOf(ticks) {
    return Math.round(ticks * TICK * 100000) / 100000;
  }

  function money6(ticks, commission) {
    const cents = ticks * 625 - 2 * Math.round(Number(commission) * 100);
    return cents / 100;
  }

  function moneyM(ticks, commission) {
    let gross = (Math.abs(ticks) * 125 + 1) / 2 | 0;
    if (ticks < 0) gross = -gross;
    const cents = gross - 2 * Math.round(Number(commission) * 100);
    return cents / 100;
  }

  function parisParts(epoch) {
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone: "Europe/Paris",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).formatToParts(new Date(epoch * 1000));
    const get = (type) => parts.find((part) => part.type === type).value;
    const hour = Number(get("hour"));
    return {
      date: `${get("year")}-${get("month")}-${get("day")}`,
      minutes: (hour === 24 ? 0 : hour) * 60 + Number(get("minute")),
    };
  }

  function parisEpoch(dateStr, hm) {
    const [year, month, day] = dateStr.split("-").map(Number);
    const [hour, minute] = hm.split(":").map(Number);
    const guess = Date.UTC(year, month - 1, day, hour, minute) / 1000;
    const target = hour * 60 + minute;
    for (let delta = -4 * 3600; delta <= 4 * 3600; delta += 60) {
      const stamp = guess + delta;
      const parts = parisParts(stamp);
      if (parts.date === dateStr && parts.minutes === target) return stamp;
    }
    return guess;
  }

  function hmToMin(hm) {
    const [hour, minute] = hm.split(":").map(Number);
    return hour * 60 + minute;
  }

  function inProfile(minutes, cfg) {
    const start = hmToMin(cfg.profile_session.start);
    const end = hmToMin(cfg.profile_session.end);
    if (start < end) return minutes >= start && minutes < end;
    return minutes >= start || minutes < end;
  }

  function groupBars(raw, cfg) {
    const groups = {};
    for (const bar of raw) {
      const parts = parisParts(bar.t);
      if (!inProfile(parts.minutes, cfg)) continue;
      const tickBar = {
        t: bar.t,
        o: toTick(bar.o),
        h: toTick(bar.h),
        l: toTick(bar.l),
        c: toTick(bar.c),
        v: Number(bar.v) || 0,
      };
      if (tickBar.h < tickBar.l) {
        const swap = tickBar.h;
        tickBar.h = tickBar.l;
        tickBar.l = swap;
      }
      (groups[parts.date] = groups[parts.date] || []).push(tickBar);
    }
    return groups;
  }

  function windowFor(date, cfg, calendar) {
    let start = parisEpoch(date, cfg.trading_window.start);
    let end = parisEpoch(date, cfg.trading_window.end);
    if (end <= start) end += 86400;
    for (const event of calendar || []) {
      if (event.date === date && event.early_close) {
        const cap = parisEpoch(date, event.early_close);
        if (cap < end) end = cap;
      }
    }
    return [start, end];
  }

  function hitsEntry(bar, entry, dir, mode, through) {
    if (dir > 0) return bar.l <= (mode === "touch" ? entry : entry - through);
    return bar.h >= (mode === "touch" ? entry : entry + through);
  }

  function hitSl(bar, dir, stop) {
    return dir > 0 ? bar.l <= stop : bar.h >= stop;
  }

  function hitTp(bar, dir, target) {
    return dir > 0 ? bar.h >= target : bar.l <= target;
  }

  function stopExit(dir, stop, mode, slip) {
    return mode === "conservative" ? stop - dir * slip : stop;
  }

  function makeTrade(position, exitTick, reason, stamp, cfg) {
    const pnl = (exitTick - position.entry) * position.dir;
    const risk = Math.abs(position.entry - position.sl);
    const net6 = money6(pnl, cfg.commission_6e);
    return {
      id: position.id,
      date: position.date,
      setup: position.setup,
      family: position.family || (position.trend ? "tendance" : "rotation"),
      label: position.label || position.setup,
      direction: position.dir > 0 ? "ACHAT" : "VENTE",
      entry: priceOf(position.entry),
      sl: priceOf(position.sl),
      tp: priceOf(position.tp),
      exit: priceOf(exitTick),
      reason,
      pnl_ticks: pnl,
      net_usd_6e: net6,
      net_usd_m6e: moneyM(pnl, cfg.commission_m6e),
      net_r: risk ? Math.round((net6 / (risk * 6.25)) * 1000) / 1000 : 0,
      gross_r: risk ? Math.round((pnl / risk) * 1000) / 1000 : 0,
      risk_ticks: risk,
      entry_t: position.entry_t,
      exit_t: stamp,
    };
  }

  function toInternal(order) {
    if (order.trend && order.entry != null && order.level != null) {
      const dir = order.direction === "ACHAT" ? 1 : -1;
      return {
        id: order.id,
        setup: order.setup,
        label: order.label,
        family: order.family || "tendance",
        preplace: false,
        conditional: true,
        trend: true,
        require_vwap: order.require_vwap !== false,
        dir,
        entry: toTick(order.entry),
        sl: toTick(order.sl),
        tp: toTick(order.tp),
        level: toTick(order.level),
        arm_t: order.arm_t || null,
        active_until: order.active_until || null,
        one_group: order.one_group || null,
      };
    }
    if (order.conditional && order.scenarios) {
      const sides = {};
      for (const scenario of order.scenarios || []) {
        const key = scenario.direction === "ACHAT" ? "long" : "short";
        sides[key] = {
          dir: key === "long" ? 1 : -1,
          entry: toTick(scenario.entry),
          sl: toTick(scenario.sl),
          tp: toTick(scenario.tp),
        };
      }
      return {
        id: order.id,
        setup: order.setup,
        label: order.label,
        preplace: true,
        conditional: true,
        level: toTick(order.level),
        sides,
      };
    }
    return {
      id: order.id,
      setup: order.setup,
      label: order.label,
      preplace: !!order.preplace,
      conditional: false,
      family: order.family || "rotation",
      dir: order.direction === "ACHAT" ? 1 : -1,
      entry: toTick(order.entry),
      sl: toTick(order.sl),
      tp: toTick(order.tp),
      level: order.level != null ? toTick(order.level) : toTick(order.entry),
      active_until: order.active_until || null,
      one_group: order.one_group || null,
    };
  }

  function vwapSeries(bars) {
    let num = 0;
    let den = 0;
    const before = {};
    let previous = null;
    for (const bar of bars) {
      before[bar.t] = previous;
      const typical = (bar.h + bar.l + bar.c) / 3;
      const weight = bar.v > 0 ? bar.v : 1;
      num += typical * weight;
      den += weight;
      previous = den ? num / den : null;
    }
    return { before, after: previous };
  }

  function prepareTrend(orders, bars, cfg) {
    const breakout = Number(cfg.breakout_ticks);
    let num = 0;
    let den = 0;
    const values = [];
    for (const bar of bars) {
      const typical = (bar.h + bar.l + bar.c) / 3;
      const weight = bar.v > 0 ? bar.v : 1;
      num += typical * weight;
      den += weight;
      values.push(den ? num / den : null);
    }
    for (const order of orders) {
      if (order.arm_t) {
        order.state = "armé";
        continue;
      }
      order.state = "en attente de cassure";
      order.arm_t = null;
      for (let i = 0; i < bars.length; i += 1) {
        const bar = bars[i];
        if (hitSl(bar, order.dir, order.sl)) {
          order.state = "invalidé";
          break;
        }
        if ((bar.c - order.level) * order.dir < breakout) continue;
        const value = values[i];
        if (order.require_vwap) {
          if (value == null || (bar.c - value) * order.dir <= 0) continue;
          if ((order.entry - value) * order.dir <= 0) continue;
        }
        order.state = "armé";
        order.arm_t = bar.t;
        break;
      }
    }
  }

  function vwapAllows(order, prevVwap, prevClose) {
    if (!order.require_vwap) return true;
    if (prevVwap == null || prevClose == null) return false;
    if ((prevClose - prevVwap) * order.dir <= 0) return false;
    if ((order.entry - prevVwap) * order.dir <= 0) return false;
    return true;
  }

  function cancelGroup(order, pool) {
    if (!order.one_group) return;
    for (const other of pool) {
      if (other === order || other.one_group !== order.one_group) continue;
      if (other.state === "actif" || other.state === "armé" || other.state === "en attente de cassure") {
        other.state = "annulé : un trade déjà pris";
      }
    }
  }

  function simulate(orders, bars, cfg, mode, window, blackouts, allowFlatten, date) {
    const w0 = window[0];
    const w1 = window[1];
    const through = mode === "conservative" ? Number(cfg.through_ticks) : 0;
    const slip = mode === "conservative" ? Number(cfg.stop_slippage_ticks) : 0;
    const awayNeed = Number(cfg.poc_away_ticks);
    const resting = orders.filter((order) => order.preplace && !order.conditional && !order.trend).map((order) => ({ ...order, state: "actif" }));
    const trend = orders.filter((order) => order.trend).map((order) => ({ ...order }));
    prepareTrend(trend, bars, cfg);
    const pool = resting.concat(trend);
    const vwapBefore = vwapSeries(bars).before;
    const pocSrc = orders.find((order) => order.preplace && order.conditional && !order.trend);
    const poc = pocSrc ? { ...pocSrc, sides: pocSrc.sides, state: "en attente du 2e contact" } : null;
    const trades = [];
    let pos = null;
    let away = true;
    let touches = 0;
    let prevClose = null;
    let pocDone = !poc;
    let lastWin = null;
    const cap = Math.max(1, Number(cfg.max_trades_per_level) || 1);
    for (const bar of bars) if (bar.t >= w0 && bar.t < w1) lastWin = bar;

    function phaseOf(stamp) {
      if (stamp < w0) return "pre";
      if (stamp >= w1) return "post";
      for (const span of blackouts) if (stamp >= span[0] && stamp < span[1]) return "news";
      return "active";
    }

    function finish(position, exitTick, reason, stamp) {
      const row = { ...position, date };
      const attempt = Number(row.attempt) || 1;
      const base = row.base_id || row.id;
      row.base_id = base;
      row.attempt = attempt;
      if (attempt > 1) {
        row.id = `${base}#${attempt}`;
        const label = row.label || row.setup || base;
        if (!String(label).includes("reprise")) row.label = `${label} (reprise ${attempt})`;
      }
      trades.push(makeTrade(row, exitTick, reason, stamp, cfg));
    }

    function take(order, bar) {
      if (!hitsEntry(bar, order.entry, order.dir, mode, through)) return ["none", null];
      const attempt = (Number(order.fills) || 0) + 1;
      order.fills = attempt;
      const position = { ...order, attempt, base_id: order.base_id || order.id, entry_t: bar.t, date };
      if (hitSl(bar, order.dir, order.sl)) {
        finish(position, stopExit(order.dir, order.sl, mode, slip), "stop", bar.t);
        order.state = "stop";
        return ["closed", null];
      }
      if (hitTp(bar, order.dir, order.tp)) {
        finish(position, order.tp, "objectif", bar.t);
        order.state = "objectif";
        return ["closed", null];
      }
      order.state = "en position";
      return ["open", position];
    }

    function armAgain(order, barT) {
      if ((Number(order.fills) || 0) >= cap) return false;
      order.need_recover = true;
      order.rearm_after = barT;
      order.state = order.trend ? "armé" : "actif";
      return true;
    }

    function rearmPoc(reason, barT) {
      if (!poc || (reason !== "stop" && reason !== "objectif")) return false;
      if ((Number(poc.fills) || 0) >= cap) return false;
      poc.need_reentry = true;
      poc.rearm_after = barT;
      pocDone = false;
      away = false;
      touches = 0;
      poc.state = "en attente du retour";
      return true;
    }

    function afterLevelClose(order, reason, barT) {
      if ((reason === "stop" || reason === "objectif") && armAgain(order, barT)) return;
      if (reason === "fin de fenêtre") order.state = "fin de fenêtre";
    }

    function waitingReturn(order, bar) {
      if (bar.t <= (Number(order.rearm_after) || -1)) return true;
      if (!order.need_recover) return false;
      if (order.dir > 0 && bar.l > order.entry) {
        order.need_recover = false;
        return true;
      }
      if (order.dir < 0 && bar.h < order.entry) {
        order.need_recover = false;
        return true;
      }
      return true;
    }

    function sourceOf(position) {
      const base = position.base_id || position.id;
      if (poc && poc.id === base) return poc;
      return pool.find((order) => order.id === base) || null;
    }

    function flatten(position, bar) {
      finish(position, bar.c - position.dir * slip, "fin de fenêtre", bar.t);
    }

    function onPoc(bar, phase, canFill) {
      if (!poc || pocDone) return null;
      if (phase === "news" || bar.t <= (Number(poc.rearm_after) || -1)) return null;
      const level = poc.level;
      const trigger = poc.need_reentry ? 1 : 2;
      if (bar.l <= level && level <= bar.h) {
        if (!away) return null;
        touches += 1;
        away = false;
        if (touches < trigger) return null;
        pocDone = true;
        poc.need_reentry = false;
        if (phase !== "active") {
          poc.state = phase === "pre" ? "manqué avant la fenêtre" : "expiré";
          return null;
        }
        if (!canFill) {
          poc.state = "reporté : déjà en position";
          return null;
        }
        const ref = prevClose == null ? bar.o : prevClose;
        let dir = ref > level ? 1 : -1;
        if (ref === level) dir = bar.o >= level ? 1 : -1;
        const side = poc.sides[dir > 0 ? "long" : "short"];
        if (!side) {
          poc.state = "côté non valide";
          return null;
        }
        return {
          ...side,
          id: poc.id,
          base_id: poc.id,
          setup: poc.setup,
          label: poc.label,
          family: poc.family || "rotation",
          preplace: true,
          level,
          fills: Number(poc.fills) || 0,
        };
      }
      if (bar.h < level - awayNeed || bar.l > level + awayNeed) away = true;
      return null;
    }

    for (const bar of bars) {
      const phase = phaseOf(bar.t);
      const isLast = lastWin && bar.t === lastWin.t;
      if (pos) {
        let closedReason = null;
        if (hitSl(bar, pos.dir, pos.sl)) {
          finish(pos, stopExit(pos.dir, pos.sl, mode, slip), "stop", bar.t);
          closedReason = "stop";
        } else if (hitTp(bar, pos.dir, pos.tp)) {
          finish(pos, pos.tp, "objectif", bar.t);
          closedReason = "objectif";
        } else if (isLast && allowFlatten && cfg.flatten_end_of_window !== false) {
          flatten(pos, bar);
          closedReason = "fin de fenêtre";
        }
        if (closedReason) {
          const source = sourceOf(pos);
          pos = null;
          if (source && source === poc) {
            if (closedReason === "fin de fenêtre" || !rearmPoc(closedReason, bar.t)) poc.state = closedReason;
          } else if (source) afterLevelClose(source, closedReason, bar.t);
        }
        onPoc(bar, phase, false);
        prevClose = bar.c;
        continue;
      }
      const pocOrder = onPoc(bar, phase, true);
      if (pocOrder && phase === "active") {
        const [kind, opened] = take(pocOrder, bar);
        poc.fills = pocOrder.fills || poc.fills;
        if (kind === "closed") {
          const reason = trades.length ? trades[trades.length - 1].reason : "stop";
          if (!rearmPoc(reason, bar.t)) poc.state = reason;
          pos = null;
        } else if (kind === "open") {
          poc.state = "en position";
          pos = opened;
        } else {
          poc.state = "2e contact sans remplissage";
          pos = null;
        }
        if (kind === "open" && pos && isLast && allowFlatten && cfg.flatten_end_of_window !== false) {
          flatten(pos, bar);
          pos = null;
          poc.state = "fin de fenêtre";
        }
        prevClose = bar.c;
        continue;
      }
      const prevVwap = vwapBefore[bar.t];
      if (phase === "pre") {
        for (const order of resting) {
          if (order.state === "actif" && hitSl(bar, order.dir, order.sl)) order.state = "invalidé avant la fenêtre";
        }
        for (const order of trend) {
          if (order.state === "armé" && bar.t > (order.arm_t || 0) && hitSl(bar, order.dir, order.sl)) {
            order.state = "invalidé avant la fenêtre";
          }
        }
      } else if (phase === "active") {
        let took = false;
        for (const order of resting) {
          if (order.state !== "actif") continue;
          if (order.active_until && bar.t >= order.active_until) {
            order.state = "fenêtre matin finie";
            continue;
          }
          if (waitingReturn(order, bar)) continue;
          if (hitsEntry(bar, order.entry, order.dir, mode, through)) {
            const [kind, opened] = take(order, bar);
            cancelGroup(order, pool);
            pos = opened;
            took = true;
            if (kind === "closed") {
              afterLevelClose(order, trades.length ? trades[trades.length - 1].reason : "stop", bar.t);
              pos = null;
            } else if (kind === "open" && isLast && allowFlatten && cfg.flatten_end_of_window !== false) {
              flatten(pos, bar);
              pos = null;
              order.state = "fin de fenêtre";
            }
            break;
          }
          if (hitSl(bar, order.dir, order.sl)) order.state = "invalidé";
        }
        if (!pos && !took) {
          for (const order of trend) {
            if (order.state !== "armé" || bar.t <= (order.arm_t || 0)) continue;
            if (order.active_until && bar.t >= order.active_until) {
              order.state = "fenêtre matin finie";
              continue;
            }
            if (waitingReturn(order, bar)) continue;
            if (hitSl(bar, order.dir, order.sl)) {
              order.state = "invalidé";
              continue;
            }
            if (!vwapAllows(order, prevVwap, prevClose)) continue;
            if (hitsEntry(bar, order.entry, order.dir, mode, through)) {
              const [kind, opened] = take(order, bar);
              cancelGroup(order, pool);
              pos = opened;
              if (kind === "closed") {
                afterLevelClose(order, trades.length ? trades[trades.length - 1].reason : "stop", bar.t);
                pos = null;
              } else if (kind === "open" && isLast && allowFlatten && cfg.flatten_end_of_window !== false) {
                flatten(pos, bar);
                pos = null;
                order.state = "fin de fenêtre";
              }
              break;
            }
          }
        }
      }
      prevClose = bar.c;
    }

    if (pos && allowFlatten && lastWin) {
      flatten(pos, lastWin);
      pos = null;
    }
    function fillsLabel(order) {
      const fills = Number(order.fills) || 0;
      if (!fills) return null;
      return `${fills} ${fills === 1 ? "prise" : "prises"} / ${cap}`;
    }
    function lastReason(base) {
      const found = trades.filter((trade) => String(trade.id).split("#")[0] === base).pop();
      return found ? found.reason : null;
    }
    for (const order of resting) {
      if (order.state === "actif") {
        const labeled = allowFlatten ? fillsLabel(order) : null;
        if (labeled) order.state = labeled;
        else order.state = order.active_until ? "fenêtre matin finie" : (allowFlatten ? "expiré" : "en attente");
      } else if (order.state === "en position") {
        order.state = lastReason(order.id) || order.state;
      }
    }
    for (const order of trend) {
      if (order.state === "armé") {
        const labeled = allowFlatten ? fillsLabel(order) : null;
        order.state = labeled || (allowFlatten ? "pas de retest" : "en attente");
      } else if (order.state === "en attente de cassure" && allowFlatten) order.state = "pas de cassure";
      else if (order.state === "en position") order.state = lastReason(order.id) || order.state;
    }
    if (poc && (poc.state === "en attente du 2e contact" || poc.state === "en attente du retour") && allowFlatten) {
      poc.state = fillsLabel(poc) || "pas de 2e contact";
    }
    if (poc && poc.state === "en position") poc.state = lastReason(poc.id) || poc.state;
    const states = {};
    for (const order of resting) states[order.id] = order.state;
    for (const order of trend) states[order.id] = order.state;
    if (poc) states[poc.id] = poc.state;
    return { trades, states };
  }

  function summarize(trades) {
    const wins = trades.filter((trade) => trade.net_usd_6e > 0);
    const losses = trades.filter((trade) => trade.net_usd_6e < 0);
    const n = trades.length;
    const grossWin = wins.reduce((sum, trade) => sum + trade.net_usd_6e, 0);
    const grossLoss = -losses.reduce((sum, trade) => sum + trade.net_usd_6e, 0);
    let accR = 0;
    let acc6 = 0;
    let accm = 0;
    let peak6 = 0;
    let peakR = 0;
    let maxDd6 = 0;
    let maxDdR = 0;
    const equity = [];
    for (const trade of trades) {
      accR += trade.net_r;
      acc6 += trade.net_usd_6e;
      accm += trade.net_usd_m6e;
      peak6 = Math.max(peak6, acc6);
      peakR = Math.max(peakR, accR);
      maxDd6 = Math.min(maxDd6, acc6 - peak6);
      maxDdR = Math.min(maxDdR, accR - peakR);
      equity.push({ t: trade.exit_t, r: Math.round(accR * 10000) / 10000, usd6: Math.round(acc6 * 100) / 100, usdm: Math.round(accm * 100) / 100 });
    }
    const buckets = {};
    for (const trade of trades) {
      const bucket = buckets[trade.setup] || { n: 0, wins: 0, usd6: 0, r: 0, winUsd: 0, lossUsd: 0 };
      bucket.n += 1;
      bucket.usd6 += trade.net_usd_6e;
      bucket.r += trade.net_r;
      if (trade.net_usd_6e > 0) {
        bucket.wins += 1;
        bucket.winUsd += trade.net_usd_6e;
      } else if (trade.net_usd_6e < 0) bucket.lossUsd += trade.net_usd_6e;
      buckets[trade.setup] = bucket;
    }
    const bySetup = Object.keys(buckets).map((name) => {
      const bucket = buckets[name];
      const lossAbs = -bucket.lossUsd;
      return {
        setup: name,
        n: bucket.n,
        wins: bucket.wins,
        win_rate: bucket.n ? Math.round((1000 * bucket.wins) / bucket.n) / 10 : null,
        avg_r: bucket.n ? Math.round((bucket.r / bucket.n) * 1000) / 1000 : null,
        net_usd_6e: Math.round(bucket.usd6 * 100) / 100,
        profit_factor: lossAbs > 0 ? Math.round((bucket.winUsd / lossAbs) * 1000) / 1000 : null,
      };
    }).sort((a, b) => b.n - a.n || a.setup.localeCompare(b.setup));
    const familyBuckets = {};
    for (const trade of trades) {
      const name = trade.family || "rotation";
      const bucket = familyBuckets[name] || { n: 0, wins: 0, usd6: 0, r: 0, winUsd: 0, lossUsd: 0 };
      bucket.n += 1;
      bucket.usd6 += trade.net_usd_6e;
      bucket.r += trade.net_r;
      if (trade.net_usd_6e > 0) {
        bucket.wins += 1;
        bucket.winUsd += trade.net_usd_6e;
      } else if (trade.net_usd_6e < 0) bucket.lossUsd += trade.net_usd_6e;
      familyBuckets[name] = bucket;
    }
    const byFamily = Object.keys(familyBuckets).map((name) => {
      const bucket = familyBuckets[name];
      const lossAbs = -bucket.lossUsd;
      return {
        family: name,
        n: bucket.n,
        wins: bucket.wins,
        win_rate: bucket.n ? Math.round((1000 * bucket.wins) / bucket.n) / 10 : null,
        avg_r: bucket.n ? Math.round((bucket.r / bucket.n) * 1000) / 1000 : null,
        net_usd_6e: Math.round(bucket.usd6 * 100) / 100,
        profit_factor: lossAbs > 0 ? Math.round((bucket.winUsd / lossAbs) * 1000) / 1000 : null,
      };
    }).sort((a, b) => b.n - a.n || a.family.localeCompare(b.family));
    const round2 = (value) => Math.round(value * 100) / 100;
    return {
      n,
      wins: wins.length,
      losses: losses.length,
      win_rate: n ? Math.round((1000 * wins.length) / n) / 10 : null,
      avg_r: n ? Math.round((trades.reduce((sum, trade) => sum + trade.net_r, 0) / n) * 1000) / 1000 : null,
      avg_gross_r: n ? Math.round((trades.reduce((sum, trade) => sum + trade.gross_r, 0) / n) * 1000) / 1000 : null,
      profit_factor: grossLoss > 0 ? Math.round((grossWin / grossLoss) * 1000) / 1000 : null,
      net_usd_6e: round2(acc6),
      net_usd_m6e: round2(accm),
      max_dd_usd_6e: round2(maxDd6),
      max_dd_r: Math.round(maxDdR * 1000) / 1000,
      equity,
      by_setup: bySetup,
      by_family: byFamily,
      trades,
    };
  }

  function isLive(date, w0, w1) {
    const now = Math.floor(Date.now() / 1000);
    return parisParts(now).date === date && now >= w0 && now < w1;
  }

  function rerun(site, rawBars, cfg) {
    const grouped = groupBars(rawBars, cfg);
    const touchAll = [];
    const consAll = [];
    const states = {};
    for (const plan of site.plans || []) {
      const bars = grouped[plan.date] || [];
      const window = windowFor(plan.date, cfg, site.calendar);
      const blackouts = (plan.blackouts || []).map((span) => [span.start, span.end, span.title]);
      const orders = (plan.orders || []).map(toInternal);
      const live = isLive(plan.date, window[0], window[1]);
      const touch = simulate(orders, bars, cfg, "touch", window, blackouts, !live, plan.date);
      const cons = simulate(orders, bars, cfg, "conservative", window, blackouts, !live, plan.date);
      touchAll.push(...touch.trades);
      consAll.push(...cons.trades);
      states[plan.date] = {};
      for (const order of plan.orders || []) {
        states[plan.date][order.id] = { touch: touch.states[order.id], conservative: cons.states[order.id] };
      }
    }
    return { touch: summarize(touchAll), conservative: summarize(consAll), states, live: true };
  }

  return { rerun, parisParts, toTick, money6, moneyM, summarize };
});
