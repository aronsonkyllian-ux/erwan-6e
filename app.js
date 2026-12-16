/* 6E Erwan — lecture de data/site.json et data/journal.json. */
(function () {
  "use strict";
  const TZ = "Europe/Paris";
  const $ = (sel) => document.querySelector(sel);
  const esc = (value) => String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
  const nf = (value, digits = 2) => value == null || Number.isNaN(Number(value)) ? "—" : Number(value).toLocaleString("fr-FR", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  const px = (value) => value == null ? "—" : Number(value).toLocaleString("fr-FR", { minimumFractionDigits: 5, maximumFractionDigits: 5 });
  const hm = (iso) => iso ? new Date(iso).toLocaleString("fr-FR", { timeZone: TZ, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—";
  const usd = (value) => value == null ? "—" : (value > 0 ? "+" : value < 0 ? "−" : "") + nf(Math.abs(value), 2) + " $";
  const cls = (value) => value == null ? "mut" : value > 0 ? "up" : value < 0 ? "dn" : "mut";
  const TABS = ["semaine", "seance", "ordres", "backtest", "journal", "regles", "nq"];
  let SITE = null;
  let JOURNAL = null;
  let NQ = null;
  let BARS = null;
  let LIVE = null;
  let planDate = null;
  let tradeMode = "conservative";

  function show(tab) {
    document.querySelectorAll("[data-tab]").forEach((button) => button.classList.toggle("on", button.dataset.tab === tab));
    document.querySelectorAll(".tab").forEach((node) => node.classList.toggle("on", node.id === "tab-" + tab));
    if (history.replaceState) history.replaceState(null, "", "#" + tab);
    requestAnimationFrame(() => {
      if (tab === "semaine") drawWeek();
      if (tab === "seance") drawSession();
      if (tab === "backtest") drawEquity();
      if (tab === "nq") drawNq();
    });
  }
  document.querySelectorAll("[data-tab]").forEach((button) => button.addEventListener("click", () => show(button.dataset.tab)));
  const keys = { F1: "semaine", F2: "seance", F3: "ordres", F4: "backtest", F5: "journal", F6: "regles", F7: "nq" };
  addEventListener("keydown", (event) => { if (keys[event.key]) { event.preventDefault(); show(keys[event.key]); } });

  function clock() {
    const node = $("#clock");
    if (!node) return;
    node.innerHTML = `PARIS <b>${new Date().toLocaleTimeString("fr-FR", { timeZone: TZ, hour: "2-digit", minute: "2-digit", second: "2-digit" })}</b>`;
  }
  setInterval(clock, 1000); clock();

  function view() { return LIVE || SITE; }
  function bt() { return view().backtest; }
  function plan() {
    const plans = view().plans || [];
    return plans.find((item) => item.date === planDate) || view().plan || plans[plans.length - 1];
  }

  function renderTape() {
    const quote = SITE.quote || {};
    const contract = (SITE.contract || {}).name || "6E";
    const item = `<span class="tk"><b>6E</b><span class="px">${px(quote.last)}</span><span class="${cls(quote.change)}">${quote.change == null ? "" : (quote.change >= 0 ? "▲ " : "▼ ") + px(quote.change)}</span></span>`
      + `<span class="tk"><b>${esc(contract)}</b><span class="px">tick 6,25 $</span></span>`
      + `<span class="tk"><b>M6E</b><span class="px">tick 1,25 $</span></span>`
      + (NQ && NQ.quote ? `<span class="tk"><b>NQ</b><span class="px">${nqPx(NQ.quote.last)}</span></span><span class="tk"><b>MNQ</b><span class="px">tick 0,50 $</span></span>` : "");
      + `<span class="tk"><b>ROLL</b><span class="px">${esc((SITE.contract || {}).next_roll || "—")} → ${esc((SITE.contract || {}).next_to || "")}</span></span>`;
    $("#tape").innerHTML = item + item + item + item;
  }

  function renderStatus() {
    const pill = $("#status");
    const age = (Date.now() - new Date(SITE.generated_at).getTime()) / 60000;
    pill.className = "pill " + (age < 40 ? "live" : "idle");
    pill.querySelector("b").textContent = `màj ${hm(SITE.generated_at)} · ${SITE.contract.name}`;
    const stale = $("#stale");
    if (age > 90) {
      stale.hidden = false;
      stale.textContent = `Dernière mise à jour il y a ${Math.round(age)} min (${hm(SITE.generated_at)}).`;
    } else stale.hidden = true;
    $("#gen").textContent = `Généré le ${hm(SITE.generated_at)}.`;
  }

  function levelLine(series, price, color, title, style) {
    if (price == null || !series) return;
    series.createPriceLine({
      price, color, title, lineWidth: 1,
      lineStyle: style || 0,
      axisLabelVisible: true,
    });
  }

  function chartOptions(el, format) {
    const priceFormatter = format
      ? (price) => Number(price).toLocaleString("fr-FR", { minimumFractionDigits: format.precision, maximumFractionDigits: format.precision })
      : px;
    return {
      layout: { background: { color: "#0b0c10" }, textColor: "#8a909e", fontFamily: "IBM Plex Mono, ui-monospace, monospace" },
      grid: { vertLines: { color: "#161a23" }, horzLines: { color: "#161a23" } },
      rightPriceScale: { borderColor: "#2a3140" },
      timeScale: { borderColor: "#2a3140", timeVisible: true, secondsVisible: false },
      crosshair: {
        vertLine: { color: "#ffb000", width: 1, style: 2, labelBackgroundColor: "#ffb000" },
        horzLine: { color: "#ffb000", width: 1, style: 2, labelBackgroundColor: "#ffb000" },
      },
      localization: {
        locale: "fr-FR",
        priceFormatter,
        timeFormatter: (time) => new Date(time * 1000).toLocaleString("fr-FR", { timeZone: TZ, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }),
      },
      width: el.clientWidth || 640,
      height: el.clientHeight || 520,
    };
  }

  const charts = {};
  function mount(id, candles, extras, format) {
    const el = document.getElementById(id);
    if (!el || !window.LightweightCharts || !candles || !candles.length) return null;
    if (charts[id]) { charts[id].remove(); charts[id] = null; }
    const chart = LightweightCharts.createChart(el, chartOptions(el, format));
    const series = chart.addCandlestickSeries({
      upColor: "#21d07a", downColor: "#ff4d5e", borderUpColor: "#21d07a", borderDownColor: "#ff4d5e",
      wickUpColor: "#21d07a", wickDownColor: "#ff4d5e",
      priceFormat: format
        ? { type: "price", precision: format.precision, minMove: format.minMove }
        : { type: "price", precision: 5, minMove: 0.00005 },
    });
    series.setData(candles.map((bar) => ({ time: bar.time, open: bar.open, high: bar.high, low: bar.low, close: bar.close })));
    const volume = chart.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "vol" });
    volume.setData(candles.map((bar) => ({ time: bar.time, value: bar.volume || 0, color: bar.close >= bar.open ? "rgba(33,208,122,.45)" : "rgba(255,77,94,.45)" })));
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    series.priceScale().applyOptions({ scaleMargins: { top: 0.06, bottom: 0.22 } });
    (extras || []).forEach((line) => { if (line.price != null) levelLine(series, line.price, line.color, line.title, line.style); });
    const vwapLine = (extras || []).find((line) => line.kind === "vwap");
    if (vwapLine && vwapLine.points && vwapLine.points.length) {
      const vwap = chart.addLineSeries({ color: "#5aa9ff", lineWidth: 2, priceLineVisible: false, lastValueVisible: true, title: "VWAP" });
      vwap.setData(vwapLine.points.filter((point) => point.value != null));
    }
    chart.timeScale().fitContent();
    charts[id] = chart;
    const redraw = () => {
      chart.applyOptions({ width: el.clientWidth, height: el.clientHeight });
      document.querySelectorAll(`[data-for="${id}"]`).forEach((canvas) => {
        if (canvas.dataset.kind === "vp") paintProfile(canvas, series, canvas._bins, canvas._colors);
        if (canvas.dataset.kind === "tpo") paintTpo(canvas, series, canvas._tpo, canvas._color);
      });
    };
    chart.timeScale().subscribeVisibleLogicalRangeChange(redraw);
    new ResizeObserver(redraw).observe(el);
    requestAnimationFrame(redraw);
    return series;
  }

  function paintProfile(canvas, series, bins, colors) {
    const ctx = canvas.getContext("2d");
    const width = canvas.width = canvas.clientWidth * devicePixelRatio;
    const height = canvas.height = canvas.clientHeight * devicePixelRatio;
    ctx.clearRect(0, 0, width, height);
    if (!bins || !bins.length) return;
    const max = Math.max(...bins.map((bin) => bin.v));
    bins.forEach((bin) => {
      const y1 = series.priceToCoordinate(bin.p + (bin.half || 0.0001));
      const y2 = series.priceToCoordinate(bin.p - (bin.half || 0.0001));
      if (y1 == null || y2 == null) return;
      const top = Math.min(y1, y2) * devicePixelRatio;
      const barH = Math.max(1, Math.abs(y2 - y1) * devicePixelRatio);
      ctx.fillStyle = colors(bin);
      ctx.fillRect(0, top, (bin.v / max) * (width - 8), barH);
    });
  }

  function paintTpo(canvas, series, tpo, color) {
    const ctx = canvas.getContext("2d");
    const width = canvas.width = canvas.clientWidth * devicePixelRatio;
    const height = canvas.height = canvas.clientHeight * devicePixelRatio;
    ctx.clearRect(0, 0, width, height);
    const rows = (tpo && tpo.rows) || [];
    if (!rows.length) return;
    const max = Math.max(...rows.map((row) => row.n));
    const cell = Math.max(2, Math.min(6, Math.floor((width - 6) / Math.max(max, 1))));
    rows.forEach((row) => {
      const y = series.priceToCoordinate(row.p);
      if (y == null) return;
      ctx.fillStyle = row.single ? "#ff7a00" : row.in_va ? color : "rgba(138,144,158,.45)";
      for (let i = 0; i < row.n; i += 1) ctx.fillRect(2 + i * cell, y * devicePixelRatio - 2, cell - 1, 4);
    });
  }

  function drawWeek() {
    const weekly = SITE.weekly || {};
    const lines = [];
    const prev = weekly.prev;
    const current = weekly.current;
    if (prev) {
      lines.push({ price: prev.poc, color: "#ffb000", title: "GROS POC " + prev.label });
      lines.push({ price: prev.vah, color: "#b18cff", title: "VAH " + prev.label, style: 2 });
      lines.push({ price: prev.val, color: "#b18cff", title: "VAL " + prev.label, style: 2 });
    }
    if (current) lines.push({ price: current.poc, color: "#5aa9ff", title: "POC " + current.label, style: 2 });
    (weekly.naked || []).forEach((node) => lines.push({ price: node.price, color: "#8a909e", title: node.label, style: 3 }));
    const series = mount("week-chart", weekly.candles || [], lines);
    const canvas = document.getElementById("week-vp");
    if (!series || !canvas) return;
    const bins = [];
    const push = (profile, color) => (profile && profile.bins || []).forEach((bin) => bins.push({ ...bin, color, half: (profile.bin || 0.0002) / 2 }));
    push(prev, "#ffb000");
    push(current, "#5aa9ff");
    canvas._bins = bins;
    canvas._colors = (bin) => bin.color === "#ffb000" ? "rgba(255,176,0,.75)" : "rgba(90,169,255,.45)";
    canvas.dataset.for = "week-chart";
    canvas.dataset.kind = "vp";
    paintProfile(canvas, series, bins, canvas._colors);
  }

  function drawSession() {
    const intra = SITE.intraday;
    if (!intra) return;
    const lines = [];
    const prev = intra.prev_levels || {};
    lines.push({ price: prev.poc, color: "#ffb000", title: "POC J-1" });
    lines.push({ price: prev.vah, color: "#b18cff", title: "VAH", style: 2 });
    lines.push({ price: prev.val, color: "#b18cff", title: "VAL", style: 2 });
    lines.push({ price: prev.vpoc, color: "#f0c14b", title: "VPOC", style: 3 });
    lines.push({ price: intra.open, color: "#e8e6e1", title: "OPEN", style: 2 });
    if (intra.ib) {
      lines.push({ price: intra.ib.high, color: "#5aa9ff", title: "IB H", style: 2 });
      lines.push({ price: intra.ib.low, color: "#5aa9ff", title: "IB L", style: 2 });
    }
    (prev.singles || []).slice(0, 4).forEach((zone, index) => {
      lines.push({ price: zone.lo, color: "#ff7a00", title: "SP" + (index + 1), style: 2 });
      lines.push({ price: zone.hi, color: "#ff7a00", title: "SP" + (index + 1), style: 2 });
    });
    (plan() && plan().date === intra.date ? plan().orders : []).forEach((order, index) => {
      const n = index + 1;
      if (order.entry != null) lines.push({ price: order.entry, color: "#ffb000", title: "E" + n });
      if (order.sl != null) lines.push({ price: order.sl, color: "#ff4d5e", title: "SL" + n, style: 2 });
      if (order.tp != null) lines.push({ price: order.tp, color: "#21d07a", title: "TP" + n, style: 2 });
    });
    lines.push({ kind: "vwap", points: intra.vwap || [] });
    const series = mount("sess-chart", intra.candles || [], lines);
    const vp = document.getElementById("sess-vp");
    const tpo = document.getElementById("sess-tpo");
    const tpoPrev = document.getElementById("sess-tpo-prev");
    if (!series) return;
    if (vp && intra.profile) {
      vp._bins = (intra.profile.bins || []).map((bin) => ({ ...bin, half: (intra.profile.bin || 0.0002) / 2 }));
      vp._colors = (bin) => Math.abs(bin.p - intra.profile.poc) < (intra.profile.bin || 0.0002) ? "#ffb000" : "rgba(255,176,0,.4)";
      vp.dataset.for = "sess-chart"; vp.dataset.kind = "vp";
      paintProfile(vp, series, vp._bins, vp._colors);
    }
    if (tpo) {
      tpo._tpo = intra.tpo; tpo._color = "rgba(255,176,0,.8)";
      tpo.dataset.for = "sess-chart"; tpo.dataset.kind = "tpo";
      paintTpo(tpo, series, intra.tpo, tpo._color);
    }
    if (tpoPrev) {
      tpoPrev._tpo = intra.tpo_prev; tpoPrev._color = "rgba(90,169,255,.8)";
      tpoPrev.dataset.for = "sess-chart"; tpoPrev.dataset.kind = "tpo";
      paintTpo(tpoPrev, series, intra.tpo_prev, tpoPrev._color);
    }
  }

  function roleLabel(order) {
    if (order.role_label) return order.role_label;
    if (order.family === "asie" || String(order.setup || "").startsWith("asian_")) return "Stratégie secondaire";
    return "Stratégie principale";
  }
  function orderStack(current) {
    const frozen = ((JOURNAL && JOURNAL.days) || []).find((day) => day.date === current.date);
    const list = [];
    if (frozen && frozen.orders_frozen) {
      list.push(...(frozen.orders || []));
    } else {
      if (current.trend_rule) list.push(current.trend_rule);
      list.push(...(current.orders || []));
    }
    const rank = (order) => (roleLabel(order) === "Stratégie secondaire" ? 1 : 0);
    list.sort((a, b) => rank(a) - rank(b));
    if (!list.length) {
      const why = (frozen && frozen.orders_frozen && frozen.reason) || current.text || "";
      return `<div class="empty-box"><b>Aucun ordre pré-placé</b>${esc(why)}</div>`;
    }
    let html = "";
    let last = "";
    list.forEach((order) => {
      const role = roleLabel(order);
      if (role !== last) {
        html += `<h3 style="margin:14px 0 8px">${esc(role)}</h3>`;
        last = role;
      }
      html += orderCard(order);
    });
    return html;
  }
  function orderCard(order) {
    const dir = order.direction === "ACHAT" ? "long" : order.direction === "VENTE" ? "short" : "wait";
    const sim = order.sim || {};
    const conf = (order.confluence || []).map((hit) => `${esc(hit.name)} (${hit.ticks} t)`).join(", ") || "aucune";
    const scenarios = (order.scenarios || []).map((side) => `<div class="meta">${esc(side.direction)} ${px(side.entry)} · SL ${px(side.sl)} · TP ${px(side.tp)} · ${side.risk_ticks} t · R:R ${nf(side.rr, 2)}</div>`).join("");
    const badge = order.trend || order.conditional ? "conditionnel" : order.preplace ? "pré-placé" : "non posé";
    return `<article class="order ${dir} ${order.preplace ? "" : "no"}">
      <div class="sig-h"><div><span class="dir">${esc(order.direction)}</span> <b>${esc(order.label)}</b></div>
        <span class="meta">${badge} · ${esc(sim.conservative || sim.touch || "")}</span></div>
      <div class="chips" style="margin-top:8px">
        <span class="chip">Entrée <b>${px(order.entry)}</b></span>
        <span class="chip">SL <b>${px(order.sl)}</b></span>
        <span class="chip">TP <b>${px(order.tp)}</b></span>
        <span class="chip">Risque <b>${order.risk_ticks || "—"} t</b></span>
        <span class="chip">6E <b>${order.risk_usd_6e == null ? "—" : nf(order.risk_usd_6e, 2) + " $"}</b></span>
        <span class="chip">M6E <b>${order.risk_usd_m6e == null ? "—" : nf(order.risk_usd_m6e, 2) + " $"}</b></span>
        <span class="chip">R:R <b>${order.rr == null ? "—" : nf(order.rr, 2)}</b></span>
      </div>
      ${scenarios}
      <div class="note">Confluence semaine : ${conf}. ${order.rr_net_6e != null ? `R net estimé 6E (frais + 1 tick de glissement) ${nf(order.rr_net_6e, 2)}.` : ""}</div>
      <ul class="reasons ok">${(order.notes || []).map((note) => `<li>${esc(note)}</li>`).join("")}</ul>
    </article>`;
  }

  function renderWeek() {
    const weekly = SITE.weekly || {};
    const prev = weekly.prev;
    const current = weekly.current;
    $("#tab-semaine").innerHTML = `
      <article class="panel">
        <div class="ph"><h2>SEMAINE</h2><span class="hint">deux dernières semaines · bougies 30 min · profil de volume à droite</span></div>
        <div class="chart-row">
          <div id="week-chart" class="lw"></div>
          <div class="side"><canvas id="week-vp"></canvas><span class="cap">VOLUME</span></div>
        </div>
        <div class="legend">
          <span><i style="background:#ffb000"></i>Gros POC ${prev ? esc(prev.label) + " " + px(prev.poc) : "—"}</span>
          <span><i style="background:#b18cff"></i>VAH ${prev ? px(prev.vah) : "—"} · VAL ${prev ? px(prev.val) : "—"}</span>
          <span><i style="background:#5aa9ff"></i>POC en cours ${current ? px(current.poc) : "—"}</span>
          <span>HVN ${(prev && prev.hvn || []).slice(0, 4).map(px).join(" · ") || "—"}</span>
          <span>LVN ${(prev && prev.lvn || []).slice(0, 4).map(px).join(" · ") || "—"}</span>
        </div>
        <div class="note">Le gros POC est le POC volume de la semaine précédente [K]. Les POC vierges sont ceux qu'aucune séance suivante n'a revisités. Value area 70 %.</div>
      </article>`;
    drawWeek();
  }

  function renderSession() {
    const intra = SITE.intraday;
    if (!intra) { $("#tab-seance").innerHTML = `<article class="panel">Pas de séance.</article>`; return; }
    const sessions = SITE.sessions || [];
    $("#tab-seance").innerHTML = `
      <article class="panel">
        <div class="ph"><h2>SÉANCE ${esc(intra.date)}</h2><span class="hint">5 min · VWAP · IB · TPO J et J-1 · ${esc(intra.contract || "")}</span></div>
        <div class="banner ${esc(intra.mode)}"><b>${esc(intra.mode || "").toUpperCase()}</b><div>${esc(intra.text || "")}</div></div>
        <div class="chart-row" style="margin-top:10px">
          <div id="sess-chart" class="lw"></div>
          <div class="side"><canvas id="sess-vp"></canvas><span class="cap">VOL</span></div>
          <div class="side tpo"><canvas id="sess-tpo"></canvas><span class="cap">TPO J</span></div>
          <div class="side tpo"><canvas id="sess-tpo-prev"></canvas><span class="cap">TPO J-1</span></div>
        </div>
        <div class="legend">
          <span><i style="background:#5aa9ff"></i>VWAP</span>
          <span><i style="background:#ffb000"></i>POC temps</span>
          <span><i style="background:#b18cff"></i>VAH / VAL</span>
          <span><i style="background:#ff7a00"></i>single</span>
          <span>Open ${px(intra.open)}</span>
          <span>IB ${intra.ib ? px(intra.ib.low) + " – " + px(intra.ib.high) : "—"}</span>
        </div>
        <div class="note">Les lettres TPO sont des blocs de 30 min [E]. Sur des barres 5 min, un single est une zone touchée par une seule demi-heure : c'est plus grossier qu'un TPO tick à tick ATAS. ${intra.vwap_unweighted ? "VWAP non pondéré (volume absent)." : ""}</div>
      </article>
      <article class="panel" id="atas">
        <div class="ph"><h2>COMPARER AVEC ATAS</h2><span class="hint">saisi ici, gardé dans ce navigateur</span></div>
        <div class="fields">
          <label>Séance<select id="atas-date">${sessions.map((row) => `<option value="${esc(row.date)}" ${row.date === intra.date ? "selected" : ""}>${esc(row.date)}</option>`).join("")}</select></label>
          <label>POC ATAS<input id="atas-poc" inputmode="decimal" placeholder="1,08750"></label>
          <label>VAH ATAS<input id="atas-vah" inputmode="decimal" placeholder="1,08900"></label>
          <label>VAL ATAS<input id="atas-val" inputmode="decimal" placeholder="1,08600"></label>
          <button class="btn" id="atas-save" type="button">Comparer</button>
        </div>
        <div id="atas-out" style="margin-top:10px"></div>
      </article>`;
    drawSession();
    $("#atas-save").addEventListener("click", saveAtas);
    $("#atas-date").addEventListener("change", renderAtasList);
    renderAtasList();
  }

  function parsePx(text) {
    if (!text) return null;
    const value = Number(String(text).trim().replace(/\s/g, "").replace(",", "."));
    return Number.isFinite(value) ? value : null;
  }
  function tickDiff(a, b) {
    if (a == null || b == null) return null;
    return Math.round((a - b) / 0.00005);
  }
  function saveAtas() {
    const date = $("#atas-date").value;
    const row = { date, poc: parsePx($("#atas-poc").value), vah: parsePx($("#atas-vah").value), val: parsePx($("#atas-val").value), savedAt: new Date().toISOString() };
    const all = loadAtas().filter((item) => item.date !== date);
    all.push(row);
    localStorage.setItem("erwan6e.atas", JSON.stringify(all));
    renderAtasList();
  }
  function loadAtas() {
    try { return JSON.parse(localStorage.getItem("erwan6e.atas") || "[]"); } catch (error) { return []; }
  }
  function renderAtasList() {
    const box = $("#atas-out");
    if (!box) return;
    const date = $("#atas-date") ? $("#atas-date").value : null;
    const session = (SITE.sessions || []).find((row) => row.date === date);
    const saved = loadAtas().find((item) => item.date === date);
    if (!session) { box.innerHTML = ""; return; }
    const row = (name, atas, vol, tpo) => `<tr><td>${name}</td><td>${px(atas)}</td><td>${px(vol)}</td><td class="${cls(tickDiff(atas, vol))}">${tickDiff(atas, vol) == null ? "—" : tickDiff(atas, vol) + " t"}</td><td>${px(tpo)}</td><td class="${cls(tickDiff(atas, tpo))}">${tickDiff(atas, tpo) == null ? "—" : tickDiff(atas, tpo) + " t"}</td></tr>`;
    box.innerHTML = `
      <div class="scroll"><table class="tbl"><thead><tr><th></th><th>ATAS</th><th>Volume site</th><th>Δ vol</th><th>TPO site</th><th>Δ TPO</th></tr></thead><tbody>
        ${row("POC", saved && saved.poc, session.poc_vol, session.poc_tpo)}
        ${row("VAH", saved && saved.vah, session.vah_vol, session.vah_tpo)}
        ${row("VAL", saved && saved.val, session.val_vol, session.val_tpo)}
      </tbody></table></div>
      <div class="note">Δ en ticks 6E (0,00005). Positif = ATAS au-dessus du site. Le volume Yahoo n'est pas le volume filtré d'ATAS : un écart de quelques ticks est attendu.</div>
      ${loadAtas().length ? `<div class="meta" style="margin-top:6px">${loadAtas().map((item) => esc(item.date)).join(" · ")}</div>` : ""}`;
  }

  function renderOrders() {
    const plans = SITE.plans || [];
    const current = plan();
    if (!current) { $("#tab-ordres").innerHTML = `<article class="panel">Pas d'ordres.</article>`; return; }
    const ideas = current.ideas || [];
    $("#tab-ordres").innerHTML = `
      <article class="panel">
        <div class="ph"><h2>ORDRES DU JOUR</h2>
          <label class="hint">Séance <select id="plan-date">${plans.map((item) => `<option value="${esc(item.date)}" ${item.date === current.date ? "selected" : ""}>${esc(item.date)} · ${esc(item.mode)}</option>`).join("")}</select></label>
        </div>
        <div class="banner ${esc(current.mode)}"><b>${esc((current.mode || "").toUpperCase())}</b><div>${esc(current.text || "")}</div></div>
        ${(current.news || []).length ? `<div class="note">Calendrier : ${current.news.map((event) => esc(event.title) + (event.time ? " " + esc(event.time) : "")).join(" · ")}</div>` : ""}
        <div class="note">Stratégie principale : rotation et tendance d'Erwan, stop plancher ${esc(SITE.config.min_stop_ticks)} ticks, fenêtre ${esc(SITE.config.trading_window.start)}–${esc(SITE.config.trading_window.end)}. Stratégie secondaire : fade du VAH/VAL asiatique, entrées dès 10:00. Jusqu'à ${esc(SITE.config.max_trades_per_level || 1)} trades par niveau après un objectif ou un stop, jamais deux positions ouvertes. Jours d'annonce tradés. Frais ${nf(2 * Number(SITE.config.commission_6e), 0)} $ l'aller-retour sur 1×6E. [E] [P]</div>
        ${orderStack(current)}
        ${ideas.length ? `<h3 style="margin-top:16px">Pistes non posées</h3>${ideas.map(orderCard).join("")}` : ""}
      </article>`;
    $("#plan-date").addEventListener("change", (event) => { planDate = event.target.value; renderOrders(); });
  }

  function statCard(title, stats, days) {
    const n = stats.n || 0;
    return `<article class="statcard"><h3>${title}</h3>
      <div class="kpis">
        <div class="kpi"><span>Trades</span><b>${n}</b></div>
        <div class="kpi"><span>Réussite</span><b>${stats.win_rate == null ? "—" : nf(stats.win_rate, 1) + " %"}</b></div>
        <div class="kpi"><span>R net moyen</span><b class="${cls(stats.avg_r)}">${stats.avg_r == null ? "—" : nf(stats.avg_r, 2)}</b></div>
        <div class="kpi"><span>Profit factor</span><b>${stats.profit_factor == null ? "—" : nf(stats.profit_factor, 2)}</b></div>
        <div class="kpi"><span>Drawdown 6E</span><b class="dn">${usd(stats.max_dd_usd_6e)}</b></div>
        <div class="kpi"><span>PnL net 6E</span><b class="${cls(stats.net_usd_6e)}">${usd(stats.net_usd_6e)}</b></div>
        <div class="kpi"><span>PnL net M6E</span><b class="${cls(stats.net_usd_m6e)}">${usd(stats.net_usd_m6e)}</b></div>
        <div class="kpi"><span>R brut moyen</span><b>${stats.avg_gross_r == null ? "—" : nf(stats.avg_gross_r, 2)}</b></div>
        <div class="kpi"><span>Jours testés</span><b>${days.sessions || 0}</b></div>
      </div></article>`;
  }

  const FAMILY = { rotation: "Rotation", tendance: "Tendance", asie: "Asie" };
  const SETUP = {
    single: "Single", poc: "POC", val: "VAL", vah: "VAH", lvn: "LVN tendance",
    asian_low: "Asie plus bas", asian_high: "Asie plus haut", asian_val: "Asie VAL", asian_vah: "Asie VAH",
  };
  function setupName(name) { return SETUP[name] || name; }
  function familyName(name) { return FAMILY[name] || name; }
  function cmpCell(stats, key, digits) {
    if (!stats || stats[key] == null) return "—";
    if (key === "win_rate") return nf(stats[key], 1) + " %";
    if (key === "profit_factor") return nf(stats[key], 2);
    if (key === "net_usd_6e") return usd(stats[key]);
    return String(stats[key]);
  }

  function renderBacktest() {
    const data = bt();
    const days = data.days || {};
    const touch = data.touch || {};
    const cons = data.conservative || {};
    const weight = `Poids statistique : ${days.sessions || 0} séances, dont ${days.rotation || 0} en rotation, ${days.desequilibre || 0} déséquilibrées, ${days.indefini || 0} hors value area, ${days.news || 0} journées d'annonce au calendrier (non sautées), ${days.with_orders || 0} avec au moins un ordre. ${touch.n || 0} trades au contact, ${cons.n || 0} en conservateur. Sous une centaine de trades, ces chiffres bougent encore beaucoup.`;
    const setups = {};
    (touch.by_setup || []).forEach((row) => { setups[row.setup] = { touch: row }; });
    (cons.by_setup || []).forEach((row) => { setups[row.setup] = Object.assign(setups[row.setup] || {}, { cons: row }); });
    const familyRows = ((cons.by_family) || []).map((row) => `<tr><td>${esc(familyName(row.family))}</td><td>${row.n}</td><td>${row.win_rate == null ? "—" : nf(row.win_rate, 1) + " %"}</td><td>${row.profit_factor == null ? "—" : nf(row.profit_factor, 2)}</td><td class="${cls(row.net_usd_6e)}">${usd(row.net_usd_6e)}</td></tr>`).join("");
    const setupRows = Object.keys(setups).map((name) => {
      const row = setups[name];
      const a = row.touch || {};
      const b = row.cons || {};
      return `<tr><td>${esc(setupName(name))}</td><td>${a.n || 0}</td><td>${a.win_rate == null ? "—" : nf(a.win_rate, 0) + " %"}</td><td class="${cls(a.avg_r)}">${a.avg_r == null ? "—" : nf(a.avg_r, 2)}</td><td>${b.n || 0}</td><td>${b.win_rate == null ? "—" : nf(b.win_rate, 0) + " %"}</td><td class="${cls(b.avg_r)}">${b.avg_r == null ? "—" : nf(b.avg_r, 2)}</td><td class="${cls(b.net_usd_6e)}">${usd(b.net_usd_6e)}</td><td>${b.profit_factor == null ? "—" : nf(b.profit_factor, 2)}</td></tr>`;
    }).join("");
    const base = (data.baseline || {}).conservative || {};
    const asian = data.asian || {};
    const asianRows = (asian.variants || []).map((row) => `<tr><td>${esc(row.label)}</td><td>${row.n}</td><td>${row.win_rate == null ? "—" : nf(row.win_rate, 1) + " %"}</td><td>${row.profit_factor == null ? "—" : nf(row.profit_factor, 2)}</td><td class="${cls(row.net_usd_6e)}">${usd(row.net_usd_6e)}</td><td>${row.same_bar_tp || 0}</td><td>${esc(row.status || "")}</td></tr>`).join("");
    const list = (tradeMode === "touch" ? touch.trades : cons.trades) || [];
    const tradeRows = list.slice().reverse().map((trade) => `<tr>
      <td>${esc(trade.date)}</td><td>${esc(trade.label)}</td><td>${esc(trade.direction)}</td>
      <td>${px(trade.entry)}</td><td>${px(trade.exit)}</td><td>${esc(trade.reason)}</td>
      <td class="${cls(trade.pnl_ticks)}">${trade.pnl_ticks}</td>
      <td class="${cls(trade.net_usd_6e)}">${usd(trade.net_usd_6e)}</td>
      <td class="${cls(trade.net_usd_m6e)}">${usd(trade.net_usd_m6e)}</td>
      <td class="${cls(trade.net_r)}">${nf(trade.net_r, 2)}</td></tr>`).join("");
    const cfg = (LIVE && LIVE.config) || SITE.config;
    const reentry = data.reentry || {};
    const cmpRows = (reentry.books || []).map((book) => {
      const row = (title, stats) => `<tr><td>${esc(book.label)}<br><small class="mut">${esc(book.role || "")}</small></td><td>${esc(title)}</td><td>${stats.n ?? "—"}</td><td>${stats.trades_per_day == null ? "—" : nf(stats.trades_per_day, 2)}</td><td>${stats.win_rate == null ? "—" : nf(stats.win_rate, 1) + " %"}</td><td>${stats.profit_factor == null ? "—" : nf(stats.profit_factor, 2)}</td><td class="${cls(stats.net_usd_6e)}">${usd(stats.net_usd_6e)}</td><td class="${cls(stats.net_usd_m6e)}">${usd(stats.net_usd_m6e)}</td><td class="dn">${usd(stats.max_dd_usd_6e)}</td><td class="dn">${usd(stats.max_dd_usd_m6e)}</td></tr>`;
      return row("1 / niveau", book.one || {}) + row(`jusqu'à ${reentry.paper_limit || cfg.max_trades_per_level || 3}`, book.multi || {});
    }).join("");
    $("#tab-backtest").innerHTML = `
      <article class="panel"><div class="ph"><h2>1 NIVEAU CONTRE REPRISES</h2><span class="hint">conservateur · ${nf(reentry.commission_round_trip_6e || (2 * Number(cfg.commission_6e)), 0)} $ l'aller-retour · news incluses</span></div>
        <div class="note">${esc(reentry.note || "Le journal papier utilise la colonne des reprises.")} Le papier pose la stratégie principale d'Erwan, puis le VAH/VAL asiatique 10h, avec la limite de reprises.</div>
        <div class="scroll"><table class="tbl"><thead><tr><th>Livre</th><th>Limite</th><th>Trades</th><th>/ jour</th><th>Réussite</th><th>PF</th><th>PnL 6E</th><th>PnL M6E</th><th>DD 6E</th><th>DD M6E</th></tr></thead><tbody>${cmpRows || `<tr><td colspan="10">Pas encore de comparaison.</td></tr>`}</tbody></table></div>
      </article>
      <article class="panel"><div class="ph"><h2>BACKTEST HISTORIQUE</h2><span class="hint">journal papier (principale + secondaire) · 1 contrat · fill sur barres 5 min</span></div>
        <div class="banner indefini"><b>ÉCHANTILLON</b><div>${esc(data.warning || "Paramètres choisis sur cet échantillon. Ce n'est pas une validation hors échantillon.")}</div></div>
        <div class="banner indefini"><b>POIDS</b><div>${esc(weight)}</div></div>
        <div class="scroll" style="margin-top:8px"><table class="tbl"><thead><tr><th></th><th>Trades</th><th>Réussite</th><th>PF</th><th>PnL 6E</th></tr></thead><tbody>
          <tr><td>Anciennes règles<br><small class="mut">${esc((data.baseline || {}).rules || "")}</small></td><td>${base.n == null ? "—" : base.n}</td><td>${cmpCell(base, "win_rate")}</td><td>${cmpCell(base, "profit_factor")}</td><td class="${cls(base.net_usd_6e)}">${cmpCell(base, "net_usd_6e")}</td></tr>
          <tr><td>Journal papier<br><small class="mut">Stop ${esc(cfg.min_stop_ticks)} t · ${esc(cfg.trading_window.start)}–${esc(cfg.trading_window.end)} · frais ${nf(2 * Number(cfg.commission_6e), 0)} $ AR · jusqu'à ${esc(cfg.max_trades_per_level || 1)} / niveau · news tradées · Erwan + VAH/VAL 10h</small></td><td>${cons.n || 0}</td><td>${cons.win_rate == null ? "—" : nf(cons.win_rate, 1) + " %"}</td><td>${cons.profit_factor == null ? "—" : nf(cons.profit_factor, 2)}</td><td class="${cls(cons.net_usd_6e)}">${usd(cons.net_usd_6e)}</td></tr>
        </tbody></table></div>
        <div class="pair" style="margin-top:12px">
          ${statCard("CONTACT", touch, days)}
          ${statCard("CONSERVATEUR", cons, days)}
        </div>
        <div class="note">${esc(data.assumptions.touch)} ${esc(data.assumptions.conservative)} Sur des barres de 5 min, la mèche dépasse souvent le limite : la traversée d'un tick change peu le nombre de trades, le glissement du stop change le résultat.</div>
        <div id="equity" class="chart"></div>
        <div class="scroll" style="margin-top:8px"><table class="tbl"><thead><tr><th>Famille</th><th>Trades</th><th>Réussite</th><th>PF</th><th>PnL 6E</th></tr></thead><tbody>${familyRows || `<tr><td colspan="5">Aucune.</td></tr>`}</tbody></table></div>
        <div class="scroll" style="margin-top:8px"><table class="tbl"><thead><tr><th>Setup</th><th>N contact</th><th>Win</th><th>R</th><th>N cons.</th><th>Win</th><th>R</th><th>PnL 6E</th><th>PF</th></tr></thead><tbody>${setupRows}</tbody></table></div>
      </article>
      <article class="panel">
        <div class="ph"><h2>MATIN ASIATIQUE</h2><span class="hint">variantes testées sur le même échantillon · fill conservateur</span></div>
        <div class="banner ${asian.retained ? "rotation" : "indefini"}"><b>${(asian.variants || []).some((row) => row.status === "stratégie secondaire") ? "SECONDAIRE" : asian.retained ? "RETENU" : "TESTÉ, NON RETENU"}</b><div>${esc(asian.decision || "Les variantes ci-dessous ne sont pas dans les ordres du jour.")}</div></div>
        <div class="note">${esc(asian.definition || "")} ${esc(asian.anchor || "")} Le drapeau <span class="mono">${esc(asian.early_touch_flag || "asian_disqualify_early_touch")}</span> est ${asian.early_touch_default ? "vrai" : "faux"} : un toucher entre 08:00 et le début de la fenêtre ${asian.early_touch_default ? "annule" : "n'annule pas"} le niveau. Jours sans séance asiatique utilisable : ${esc((asian.skipped_days || []).join(", ") || "aucun")}.</div>
        <div class="scroll"><table class="tbl"><thead><tr><th>Variante</th><th>Trades</th><th>Réussite</th><th>PF</th><th>PnL 6E</th><th>TP dans la barre d'entrée</th><th></th></tr></thead><tbody>${asianRows || `<tr><td colspan="7">Pas de variante.</td></tr>`}</tbody></table></div>
      </article>
      <article class="panel">
        <div class="ph"><h2>TRADES</h2>
          <span class="hint"><button class="btn" data-mode="touch" type="button">Contact</button> <button class="btn" data-mode="conservative" type="button">Conservateur</button></span>
        </div>
        <div class="scroll"><table class="tbl"><thead><tr><th>Date</th><th>Setup</th><th>Sens</th><th>Entrée</th><th>Sortie</th><th>Issue</th><th>Ticks</th><th>6E</th><th>M6E</th><th>R net</th></tr></thead><tbody>${tradeRows || `<tr><td colspan="10">Aucun trade.</td></tr>`}</tbody></table></div>
      </article>
      <article class="panel">
        <div class="ph"><h2>FENÊTRE ET FILLS</h2><span class="hint">recalcul dans le navigateur, les profils restent ceux du dernier gel GitHub</span></div>
        <div class="fields">
          <label>Fenêtre début<input id="cfg-ws" value="${esc(cfg.trading_window.start)}"></label>
          <label>Fenêtre fin<input id="cfg-we" value="${esc(cfg.trading_window.end)}"></label>
          <label>Traversée (ticks)<input id="cfg-through" value="${esc(cfg.through_ticks)}"></label>
          <label>Glissement stop<input id="cfg-slip" value="${esc(cfg.stop_slippage_ticks)}"></label>
          <label>Commission 6E $<input id="cfg-c6" value="${esc(cfg.commission_6e)}"></label>
          <label>Commission M6E $<input id="cfg-cm" value="${esc(cfg.commission_m6e)}"></label>
          <button class="btn" id="cfg-apply" type="button">Recalculer</button>
          <button class="btn" id="cfg-reset" type="button">Revenir au calcul GitHub</button>
        </div>
        <div class="note">Séance de profil ${esc(cfg.profile_session.start)}–${esc(cfg.profile_session.end)} Paris (fichier config.json). La changer reconstruit POC et TPO : c'est le workflow qui le fait, pas cette page. ${LIVE ? "Affichage : recalcul navigateur." : "Affichage : dernier JSON calculé en Python."}</div>
      </article>`;
    $("#tab-backtest").querySelectorAll("[data-mode]").forEach((button) => button.addEventListener("click", () => { tradeMode = button.dataset.mode; renderBacktest(); }));
    $("#cfg-apply").addEventListener("click", applyLocal);
    $("#cfg-reset").addEventListener("click", () => { LIVE = null; localStorage.removeItem("erwan6e.cfg"); renderBacktest(); });
    drawEquity();
  }

  function drawEquity() {
    const box = $("#equity");
    if (!box) return;
    const touch = (bt().touch || {}).equity || [];
    const cons = (bt().conservative || {}).equity || [];
    if (touch.length + cons.length < 1) { box.innerHTML = `<div class="empty">Pas encore de courbe.</div>`; return; }
    const W = box.clientWidth || 640;
    const H = 220;
    const pts = [...touch.map((point) => point.usd6), ...cons.map((point) => point.usd6), 0];
    let y0 = Math.min(...pts); let y1 = Math.max(...pts);
    if (y0 === y1) { y0 -= 1; y1 += 1; }
    const pad = (y1 - y0) * 0.12; y0 -= pad; y1 += pad;
    const X = (i, n) => 36 + (n <= 1 ? 0 : i / (n - 1)) * (W - 48);
    const Y = (v) => 12 + (y1 - v) / (y1 - y0) * (H - 28);
    const path = (series) => series.map((point, i) => `${i ? "L" : "M"}${X(i, series.length).toFixed(1)},${Y(point.usd6).toFixed(1)}`).join("");
    box.innerHTML = `<svg viewBox="0 0 ${W} ${H}"><text x="4" y="16" fill="#8a909e" font-size="10">${nf(y1, 0)} $</text><text x="4" y="${H - 8}" fill="#8a909e" font-size="10">${nf(y0, 0)} $</text><path d="${path(touch)}" fill="none" stroke="#ffb000" stroke-width="2"/><path d="${path(cons)}" fill="none" stroke="#5aa9ff" stroke-width="2"/></svg>
      <div class="legend"><span><i style="background:#ffb000"></i>Contact</span><span><i style="background:#5aa9ff"></i>Conservateur</span><span>PnL net 6E, 1 contrat</span></div>`;
  }

  async function applyLocal() {
    const cfg = JSON.parse(JSON.stringify(SITE.config));
    cfg.trading_window = { start: $("#cfg-ws").value || cfg.trading_window.start, end: $("#cfg-we").value || cfg.trading_window.end };
    cfg.through_ticks = Number($("#cfg-through").value);
    cfg.stop_slippage_ticks = Number($("#cfg-slip").value);
    cfg.commission_6e = Number($("#cfg-c6").value);
    cfg.commission_m6e = Number($("#cfg-cm").value);
    localStorage.setItem("erwan6e.cfg", JSON.stringify({
      trading_window: cfg.trading_window,
      through_ticks: cfg.through_ticks,
      stop_slippage_ticks: cfg.stop_slippage_ticks,
      commission_6e: cfg.commission_6e,
      commission_m6e: cfg.commission_m6e,
    }));
    if (!BARS) {
      const response = await fetch("data/bars_5m.json");
      BARS = (await response.json()).bars;
    }
    const out = window.ErwanBacktest.rerun(SITE, BARS, cfg);
    LIVE = JSON.parse(JSON.stringify(SITE));
    LIVE.config = cfg;
    LIVE.backtest = Object.assign({}, SITE.backtest, { touch: out.touch, conservative: out.conservative });
    renderBacktest();
  }

  function renderJournal() {
    const book = JOURNAL;
    if (!book) { $("#tab-journal").innerHTML = `<article class="panel">Journal indisponible.</article>`; return; }
    const rows = (book.days || []).map((day) => {
      const results = day.results || [];
      const detail = results.length
        ? results.map((result) => `${esc(result.label || result.id)} ${result.filled ? esc(result.state) : "non exécuté"} ${result.filled ? result.ticks + " t · " + usd(result.usd_6e) + " · M6E " + usd(result.usd_m6e) : ""}`).join("<br>")
        : esc(day.reason || "—");
      return `<tr>
        <td>${esc(day.date)}${day.upcoming ? "<br><small class='mut'>à venir</small>" : ""}</td>
        <td>${esc(day.day_type_label || day.day_type)}</td>
        <td>${(day.orders || []).length}</td>
        <td>${(day.daily || {}).n_filled || 0}</td>
        <td class="${cls((day.daily || {}).ticks)}">${(day.daily || {}).ticks || 0}</td>
        <td class="${cls((day.daily || {}).usd_6e)}">${usd((day.daily || {}).usd_6e)}</td>
        <td class="${cls((day.daily || {}).usd_m6e)}">${usd((day.daily || {}).usd_m6e)}</td>
        <td class="${cls((day.cumulative || {}).usd_6e)}">${usd((day.cumulative || {}).usd_6e)}</td>
        <td>${esc(day.phase)}</td>
      </tr><tr class="sub"><td colspan="9">${detail}</td></tr>`;
    }).join("");
    const cum = book.cumulative || {};
    $("#tab-journal").innerHTML = `
      <article class="panel">
        <div class="ph"><h2>RÉSULTATS DU JOUR</h2><span class="hint">papier prospectif depuis le ${esc(book.paper_start)} · fill conservateur · hors backtest</span></div>
        <div class="kpis">
          <div class="kpi"><span>Cumul ticks</span><b class="${cls(cum.ticks)}">${cum.ticks || 0}</b></div>
          <div class="kpi"><span>Cumul 6E</span><b class="${cls(cum.usd_6e)}">${usd(cum.usd_6e)}</b></div>
          <div class="kpi"><span>Cumul M6E</span><b class="${cls(cum.usd_m6e)}">${usd(cum.usd_m6e)}</b></div>
          <div class="kpi"><span>Jours au journal</span><b>${(book.days || []).length}</b></div>
        </div>
        <div class="note">${esc(book.note || "")} ${esc((book.rules_change || {}).note || "")} Les marchés fermés restent sans trade. Les annonces sont affichées et la séance est tradée. Au roll, le profil de l'autre échéance n'est pas repris. Changement de règles : ${esc((book.rules_change || {}).date || "2026-12-10")}. Le Nasdaq est un livre à part (onglet NQ), son résultat n'est pas dans ce cumul.</div>
        <div class="scroll"><table class="tbl"><thead><tr><th>Date</th><th>Type</th><th>Ordres</th><th>Remplis</th><th>Ticks</th><th>6E</th><th>M6E</th><th>Cumul 6E</th><th>Phase</th></tr></thead><tbody>${rows}</tbody></table></div>
      </article>`;
  }

  function renderRules() {
    const cfg = SITE.config;
    $("#tab-regles").innerHTML = `
      <article class="panel">
        <div class="ph"><h2>QUI A DIT QUOI</h2><span class="hint">§8 des règles d'Erwan prévaut</span></div>
        <div class="chips">
          <span class="tag E">E Erwan</span><span class="tag K">K Kyllian</span><span class="tag P">P ajout</span><span class="tag G">G pratique de marché</span>
        </div>
        <div class="rules" style="margin-top:12px">
          <div class="rule"><b>E</b><span>Ouverture dans la VA : rotation, fade single (1 tick devant), POC au 2e contact, VAH/VAL vers le POC.</span></div>
          <div class="rule"><b>E</b><span>Ouverture hors value area : pas d'ordre à l'avance. Conditionnel — si cassure confirmée + retest du LVN de la veille, dans le sens de la cassure, seulement côté VWAP. Le remplissage attend la barre d'après la clôture qui confirme.</span></div>
          <div class="rule"><b>E</b><span>Stop 1 tick derrière le HVN derrière le niveau. Objectif 2 ticks avant le prochain HVN, POC ou bord de VA.</span></div>
          <div class="rule"><b>P</b><span>Plancher unique ${cfg.min_stop_ticks} ticks et plafond ${cfg.max_stop_ticks}. Fenêtre ${cfg.trading_window.start}–${cfg.trading_window.end}, pas d'entrée avant ${cfg.trading_window.start}.</span></div>
          <div class="rule"><b>P</b><span>NFP, CPI, FOMC et BCE restent au calendrier. La séance est tradée, l'annonce est seulement marquée. ${esc((SITE.calendar_note || "").slice(0, 280))}</span></div>
          <div class="rule"><b>P</b><span>Jusqu'à ${cfg.max_trades_per_level || 1} trades par niveau et par jour, après un objectif ou un stop, si le prix revient. Jamais deux positions ouvertes en même temps.</span></div>
          <div class="rule"><b>P</b><span>Stratégie principale : règles d'Erwan. Stratégie secondaire : VAH/VAL asiatique, entrées ${((cfg.asian_entry || {}).start) || "10:00"}–${((cfg.asian_entry || {}).end) || "12:00"}.</span></div>
          <div class="rule"><b>P</b><span>Commission ${nf(Number(cfg.commission_6e), 2)} $ par côté en 6E, soit ${nf(2 * Number(cfg.commission_6e), 2)} $ l'aller-retour pour 1 contrat. M6E : ${nf(Number(cfg.commission_m6e), 2)} $ par côté.</span></div>
          <div class="rule"><b>P</b><span>R:R minimum ${cfg.min_rr}, singles d'au moins ${cfg.min_single_rows} lignes. Erwan ne donne pas ces seuils.</span></div>
          <div class="rule"><b>K</b><span>Le gros POC est celui de la semaine. Confluence si un niveau tombe à ± ${cfg.confluence_ticks} ticks d'un niveau hebdo.</span></div>
          <div class="rule"><b>P</b><span>Journal papier : gel avant ${cfg.trading_window.start}, résultat conservateur après ${cfg.trading_window.end}. Marché fermé : sans trade. Roll : pas de niveaux de l'autre échéance.</span></div>
          <div class="rule"><b>G</b><span>Séance Globex ${cfg.profile_session.start}–${cfg.profile_session.end} Paris. Du 14 au 28 mars 2027 le vrai Globex CME est plutôt 23:00–22:00.</span></div>
        </div>
      </article>
      <article class="panel">
        <div class="ph"><h2>CALENDRIER</h2><span class="hint">annonces marquées, séance tradée · fermeture = sans trade</span></div>
        <div class="note">${esc(SITE.calendar_note || "")}</div>
        <div class="scroll"><table class="tbl"><thead><tr><th>Date</th><th>Événement</th><th>Heure</th><th>Tag</th></tr></thead><tbody>
          ${(SITE.calendar || []).filter((event) => event.date >= "2026-10-01" && event.date <= "2027-03-31").map((event) => `<tr><td>${esc(event.date)}</td><td>${esc(event.title)}</td><td>${esc(event.time || event.early_close || "—")}</td><td><span class="tag ${esc(event.tag || "G")}">${esc(event.tag || "G")}</span></td></tr>`).join("")}
        </tbody></table></div>
      </article>
      <article class="panel">
        <div class="ph"><h2>LIMITES</h2></div>
        <div class="note">Yahoo <span class="mono">6E=F</span> est le continu, avec le volume boursier, pas le volume filtré tick à tick d'ATAS. Les profils et les singles sont reconstruits depuis des barres 5 min (tout le range de la bougie est réputé échangé). Un écart de quelques ticks avec ATAS est normal : la page Séance le mesure. Au roll, le profil de l'autre échéance n'est pas repris ; celui du jour de roll sert de veille au lendemain. Pas de carnet, pas de tape, pas d'absorption. La sortie en fin de fenêtre si le stop et l'objectif ne sont pas touchés est un ajout [P]. Une seule position ouverte à la fois, jusqu'à ${cfg.max_trades_per_level || 1} reprises par niveau [K] [P].</div>
      </article>`;
  }

  function nqPx(value) {
    return value == null ? "—" : Number(value).toLocaleString("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function nqBook() {
    return (JOURNAL && JOURNAL.nq) || (NQ && NQ.book) || null;
  }
  function drawNq() {
    const chart = (NQ && NQ.chart) || {};
    const levels = chart.levels || {};
    const lines = [];
    if (levels.poc != null) lines.push({ price: levels.poc, color: "#ffb000", title: "POC J-1" });
    if (levels.vah != null) lines.push({ price: levels.vah, color: "#b18cff", title: "VAH" });
    if (levels.val != null) lines.push({ price: levels.val, color: "#b18cff", title: "VAL", style: 2 });
    const plan = (NQ && NQ.plan) || {};
    (plan.orders || []).forEach((order) => {
      if (order.entry != null) lines.push({ price: order.entry, color: "#5aa9ff", title: "E", style: 2 });
      if (order.sl != null) lines.push({ price: order.sl, color: "#ff4d5e", title: "SL", style: 2 });
      if (order.tp != null) lines.push({ price: order.tp, color: "#21d07a", title: "TP", style: 2 });
    });
    if (chart.vwap) lines.push({ kind: "vwap", points: chart.vwap });
    mount("nq-chart", chart.candles || [], lines, { precision: 2, minMove: 0.25 });
  }
  function renderNq() {
    const book = nqBook();
    const plan = (NQ && NQ.plan) || {};
    const scale = (NQ && NQ.min_stop) || (book && book.min_stop_scale) || {};
    if (!book && !NQ) {
      $("#tab-nq").innerHTML = `<article class="panel">Livre NQ indisponible.</article>`;
      return;
    }
    const frozen = ((book && book.days) || []).find((day) => day.date === plan.date);
    const list = (frozen && frozen.orders && frozen.orders.length) ? frozen.orders : (plan.orders || []);
    const orders = list.map((order) => {
      const risk = order.risk_usd_nq != null ? order.risk_usd_nq : order.risk_usd_6e;
      const micro = order.risk_usd_mnq != null ? order.risk_usd_mnq : order.risk_usd_m6e;
      const priced = order.entry != null;
      return `<article class="order ${order.direction === "ACHAT" ? "long" : order.direction === "VENTE" ? "short" : "wait"}">
        <div class="sig-h"><div><span class="dir">${esc(order.direction || "")}</span> <b>${esc(order.label)}</b></div><span class="meta">stratégie principale${order.trend ? " · conditionnel" : ""}</span></div>
        ${priced ? `<div class="chips" style="margin-top:8px">
          <span class="chip">Entrée <b>${nqPx(order.entry)}</b></span>
          <span class="chip">SL <b>${nqPx(order.sl)}</b></span>
          <span class="chip">TP <b>${nqPx(order.tp)}</b></span>
          <span class="chip">Risque <b>${order.risk_ticks || "—"} t</b></span>
          <span class="chip">NQ <b>${risk == null ? "—" : nf(risk, 0) + " $"}</b></span>
          <span class="chip">MNQ <b>${micro == null ? "—" : nf(micro, 0) + " $"}</b></span>
        </div>` : `<div class="note">Pas de prix posé à l'avance. Le règlement rejoue les barres : cassure confirmée, puis retest du LVN, du bon côté du VWAP.</div>`}
        <ul class="reasons ok">${(order.notes || []).map((note) => `<li>${esc(note)}</li>`).join("")}</ul>
      </article>`;
    }).join("");
    const rows = ((book && book.days) || []).map((day) => `<tr>
      <td>${esc(day.date)}</td>
      <td>${esc(day.day_type_label || day.day_type || "")}</td>
      <td>${(day.orders || []).length}</td>
      <td class="${cls((day.daily || {}).usd_nq)}">${usd((day.daily || {}).usd_nq)}</td>
      <td class="${cls((day.daily || {}).usd_mnq)}">${usd((day.daily || {}).usd_mnq)}</td>
      <td>${esc(day.phase || "")}</td>
    </tr>`).join("");
    const cum = (book && book.cumulative) || {};
    const contract = (NQ && NQ.contract) || {};
    $("#tab-nq").innerHTML = `
      <article class="panel">
        <div class="ph"><h2>NQ PAPIER</h2><span class="hint">${esc(contract.name || "NQ")} · séparé du cumul 6E · pas de backtest</span></div>
        <div class="banner rotation"><b>RÈGLES D'ERWAN</b><div>${esc(plan.text || "Ordres figés avant 10:00 Paris, à partir du profil de la veille.")}</div></div>
        <div class="note">Livre à part : le résultat NQ n'entre pas dans le total 6E. Fenêtre 10:00–17:30 Paris, jours d'annonce compris. Fill conservateur (1 tick de traversée, stop prioritaire, 1 tick de glissement). Jusqu'à 3 reprises par niveau. Frais 3 $ l'aller-retour sur 1×NQ, 1,20 $ sur 1×MNQ. Stop plancher ${esc(scale.ticks || (book && book.min_stop_ticks) || 272)} ticks (${esc(scale.points || 68)} points, ${usd(scale.usd_nq || 1360)} / ${usd(scale.usd_mnq || 136)}). ${esc(scale.rule || (book && book.min_stop_rule) || "")}</div>
        ${(plan.news || []).length ? `<div class="note">Calendrier : ${plan.news.map((event) => esc(event.title) + (event.time ? " " + esc(event.time) : "")).join(" · ")} — séance tradée.</div>` : ""}
        <div class="kpis">
          <div class="kpi"><span>Cumul NQ</span><b class="${cls(cum.usd_nq)}">${usd(cum.usd_nq)}</b></div>
          <div class="kpi"><span>Cumul MNQ</span><b class="${cls(cum.usd_mnq)}">${usd(cum.usd_mnq)}</b></div>
          <div class="kpi"><span>Roll</span><b>${esc(contract.next_roll || "—")}</b></div>
        </div>
        <div id="nq-chart" class="lw" style="margin-top:12px"></div>
        <div class="legend"><span><i style="background:#ffb000"></i>POC veille ${nqPx( ( (NQ && NQ.chart && NQ.chart.levels) || {} ).poc )}</span><span><i style="background:#b18cff"></i>VAH / VAL</span><span><i style="background:#5aa9ff"></i>VWAP</span></div>
        ${orders || `<div class="empty-box"><b>Pas encore d'ordre figé</b>${esc(plan.text || "")}</div>`}
      </article>
      <article class="panel">
        <div class="ph"><h2>JOURNAL NQ</h2><span class="hint">depuis le ${esc((book && book.paper_start) || "2026-12-10")} · hors backtest · hors cumul 6E</span></div>
        <div class="scroll"><table class="tbl"><thead><tr><th>Date</th><th>Type</th><th>Ordres</th><th>NQ</th><th>MNQ</th><th>Phase</th></tr></thead><tbody>${rows || `<tr><td colspan="6">Aucun jour figé.</td></tr>`}</tbody></table></div>
      </article>`;
    drawNq();
  }

  function parisToday() {
    return new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
  }
  function parisLong(dateStr) {
    const [y, m, d] = dateStr.split("-").map(Number);
    return new Date(Date.UTC(y, m - 1, d, 12)).toLocaleDateString("fr-FR", { timeZone: TZ, weekday: "long", day: "numeric", month: "long", year: "numeric" });
  }
  function parisTime(stamp) {
    if (stamp == null || stamp === "") return "";
    const ms = Number(stamp) > 1e12 ? Number(stamp) : Number(stamp) * 1000;
    if (!Number.isFinite(ms)) return "";
    return new Date(ms).toLocaleTimeString("fr-FR", { timeZone: TZ, hour: "2-digit", minute: "2-digit" });
  }
  function isSecondaryOrder(order) {
    return order.role === "secondaire" || order.family === "asie" || String(order.setup || "").startsWith("asian_");
  }
  function dayPhase(day) {
    if (!day) return "absent";
    if (day.no_trade) return "sans_trade";
    const now = Date.now();
    const start = day.window && Date.parse(day.window.start);
    const end = day.window && Date.parse(day.window.end);
    if (day.results_locked && now >= (end || 0)) return "regle";
    if (start && now < start) return "avant";
    if (!end || now < end) return "en_cours";
    return day.results_locked ? "regle" : "apres";
  }
  function fillsOf(day, order) {
    return (day.results || []).filter((row) => String(row.id) === order.id || String(row.id).split("#")[0] === order.id);
  }
  function moneyOf(row, book) {
    if (book === "nq") return { main: row.usd_nq, micro: row.usd_mnq, mainName: "NQ", microName: "MNQ" };
    return { main: row.usd_6e, micro: row.usd_m6e, mainName: "6E", microName: "M6E" };
  }
  function sumBook(rows, book) {
    let main = 0;
    let micro = 0;
    let any = false;
    rows.forEach((row) => {
      if (!row.filled) return;
      const money = moneyOf(row, book);
      if (money.main == null && money.micro == null) return;
      any = true;
      main += Number(money.main) || 0;
      micro += Number(money.micro) || 0;
    });
    return { main, micro, any };
  }
  function stateOf(order, fills, phase) {
    const filled = fills.filter((row) => row.filled);
    if (filled.length) {
      const pnl = filled.reduce((sum, row) => sum + (Number(row.usd_6e != null ? row.usd_6e : row.usd_nq) || 0), 0);
      if (pnl > 0) return { label: "Gagné", kind: "win" };
      if (pnl < 0) return { label: "Perdu", kind: "loss" };
      return { label: "Déclenché", kind: "flat" };
    }
    const raw = ((fills[0] && fills[0].state) || "").toLowerCase();
    if (/annul|invalid/.test(raw)) return { label: "Annulé", kind: "flat" };
    if (phase === "regle" || phase === "apres") return { label: "Pas déclenché", kind: "flat" };
    return { label: "En attente", kind: "wait" };
  }
  function levelText(order, pxFn) {
    if (order.entry == null) return "conditionnel";
    return pxFn(order.entry);
  }
  function tradeCard(order, day, phase, book, pxFn) {
    const fills = fillsOf(day, order);
    const state = stateOf(order, fills, phase);
    const filled = fills.filter((row) => row.filled);
    const lines = [
      `<li>Sens : <b>${esc(order.direction || "—")}</b></li>`,
      `<li>Entrée : <b>${esc(levelText(order, pxFn))}</b></li>`,
      `<li>Stop : <b>${order.sl == null ? "—" : esc(pxFn(order.sl))}</b> · Objectif : <b>${order.tp == null ? "—" : esc(pxFn(order.tp))}</b></li>`,
    ];
    if (order.gate === "inside") {
      lines.push(`<li>Condition : seulement si l'ouverture est dans la value area de la veille.</li>`);
    } else if (order.gate === "outside" || (order.replay && order.trend)) {
      lines.push(`<li>Condition : seulement si l'ouverture est hors value area. Le prix se décide sur les barres, dans l'ordre.</li>`);
    } else if (order.replay && isSecondaryOrder(order)) {
      lines.push(`<li>Condition : VAH/VAL calculés sur les barres 01:00–08:00, entrées à partir de 10:00.</li>`);
    }
    if (!filled.length && (phase === "avant" || phase === "en_cours")) {
      lines.push(`<li>Résultat après 17:30, heure de Paris.</li>`);
    }
    filled.forEach((row) => {
      const money = moneyOf(row, book);
      const whenIn = parisTime(row.entry_t);
      const whenOut = parisTime(row.exit_t);
      lines.push(`<li>Déclenché${whenIn ? " à " + esc(whenIn) : ""} à <b>${esc(pxFn(row.entry))}</b></li>`);
      lines.push(`<li>Sortie${whenOut ? " à " + esc(whenOut) : ""} à <b>${esc(pxFn(row.exit))}</b> · ${esc(row.state || "")}</li>`);
      lines.push(`<li>Résultat : <b class="${cls(money.main)}">${usd(money.main)}</b> (${money.mainName}) · <b class="${cls(money.micro)}">${usd(money.micro)}</b> (${money.microName})</li>`);
    });
    return `<div class="trade">
      <div class="trade-top"><b>${esc(order.label || order.setup || "Ordre")}</b><span class="state ${state.kind}">${esc(state.label)}</span></div>
      <ul class="trade-lines">${lines.join("")}</ul>
    </div>`;
  }
  function bookBlock(title, hint, day, orders, phase, book, pxFn, apart) {
    const names = book === "nq" ? ["NQ", "MNQ"] : ["6E", "M6E"];
    let body;
    if (!day) {
      body = `<p class="none-reason">Pas encore de journée au journal pour cette date.</p>`;
    } else if (!orders.length) {
      body = `<p class="none-reason">${esc(emptyCopy(day, book))}</p>`;
    } else {
      body = orders.map((order) => tradeCard(order, day, phase, book, pxFn)).join("");
    }
    const filled = orders.flatMap((order) => fillsOf(day || {}, order)).filter((row) => row.filled);
    const total = sumBook(filled, book);
    const pending = orders.length && (phase === "avant" || phase === "en_cours");
    const totalLine = !day
      ? ""
      : `<p class="today-total">Total du jour : ${pending ? "pas encore" : usd(total.main)} (${names[0]}) · ${pending ? "pas encore" : usd(total.micro)} (${names[1]})</p>`;
    return `<article class="today-book${apart ? " apart" : ""}"><h3>${esc(title)}</h3>${hint ? `<p class="today-when">${esc(hint)}</p>` : ""}${body}${totalLine}</article>`;
  }
  function emptyCopy(day, book) {
    const reason = day.reason || day.day_type_label || "";
    if (book === "6e-second" && /asiatique/i.test(reason) && !(day.orders || []).some(isSecondaryOrder)) {
      return "Pas de trade. Jour de roll : le VAH/VAL asiatique du jour n'a pas été enregistré ce matin. Cette séance est déjà figée, on ne la réécrit pas.";
    }
    if (book === "6e-main" && (day.day_type === "roll" || /roll/i.test(reason))) {
      return "Pas de trade. Jour de roll : on ne reprend pas les niveaux de la veille, ils sont ceux de l'autre échéance.";
    }
    if (day.no_trade || !(day.orders || []).length) {
      const clean = String(reason).replace(/\s+/g, " ").trim();
      return clean ? `Pas de trade. ${clean}` : "Pas de trade aujourd'hui.";
    }
    return "Pas de trade aujourd'hui.";
  }
  function renderToday() {
    const box = $("#today");
    if (!box) return;
    if (!JOURNAL) {
      box.innerHTML = `<article class="today-book"><h2>TRADES DU JOUR</h2><p class="none-reason">Journal indisponible.</p></article>`;
      return;
    }
    const today = parisToday();
    const day6 = (JOURNAL.days || []).find((day) => day.date === today);
    const nqDays = (JOURNAL.nq && JOURNAL.nq.days) || [];
    const dayNq = nqDays.find((day) => day.date === today);
    const phase6 = dayPhase(day6);
    const phaseNq = dayPhase(dayNq);
    const mainOrders = ((day6 && day6.orders) || []).filter((order) => !isSecondaryOrder(order));
    const asianOrders = ((day6 && day6.orders) || []).filter(isSecondaryOrder);
    const nqOrders = (dayNq && dayNq.orders) || [];
    const waiting = [phase6, phaseNq].some((phase, index) => {
      const orders = index === 0 ? mainOrders.concat(asianOrders) : nqOrders;
      return orders.length && (phase === "avant" || phase === "en_cours");
    });
    box.innerHTML = `
      <div class="ph"><h2>TRADES DU JOUR</h2></div>
      <p class="today-date">${esc(parisLong(today))}</p>
      <p class="today-when">Heure de Paris. Les ordres du matin restent affichés ici. ${waiting ? "Le résultat en dollars arrive après 17:30." : ""}</p>
      ${bookBlock("6E · livre principal", "Règles d'Erwan", day6, mainOrders, phase6, "6e", px, false)}
      ${bookBlock("6E · livre secondaire", "VAH/VAL asiatique", day6, asianOrders, phase6, "6e-second", px, false)}
      ${bookBlock("Nasdaq", "Livre à part : ce total n'est pas ajouté au 6E.", dayNq, nqOrders, phaseNq, "nq", nqPx, true)}`;
  }

  function renderAll() {
    renderToday();
    renderTape();
    renderStatus();
    renderWeek();
    renderSession();
    renderOrders();
    renderBacktest();
    renderJournal();
    renderRules();
    renderNq();
    const hash = location.hash.slice(1);
    if (TABS.includes(hash)) show(hash);
  }

  async function boot() {
    const [siteRes, journalRes, nqRes] = await Promise.all([
      fetch("data/site.json"),
      fetch("data/journal.json"),
      fetch("data/nq.json"),
    ]);
    SITE = await siteRes.json();
    JOURNAL = journalRes.ok ? await journalRes.json() : null;
    NQ = nqRes.ok ? await nqRes.json() : null;
    planDate = (SITE.plan || {}).date || null;
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
    renderAll();
  }
  boot().catch((error) => {
    $("#status").querySelector("b").textContent = "données indisponibles";
    $("#tab-semaine").innerHTML = `<article class="panel">Impossible de lire data/site.json (${esc(error.message)}).</article>`;
  });
})();
