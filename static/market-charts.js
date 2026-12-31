/* The Charts page (/charts). Phil, 2026-12-31: "I need a page like a trading
 * view app with only charts... Atleast the main charts we use like this".
 *
 * The candles, zoom, cross-hair and drawing tools are the site's one renderer
 * (philforge-bench-chart.js); the numbers are the server's (market_charts.py).
 * This file is the page round them: symbols, timeframes, which indicators
 * show, the level names and price tags, and the watchlist.
 *
 * WHAT IT ASKS FOR. Candles once in 20 seconds while the market is open (the
 * server shares one Dhan request between every open page), and the prices the
 * server is streamed: twice a second while its own NIFTY and SENSEX stream
 * runs (engine/chart_stream.py), else every 2 seconds. That one is never a
 * request to Dhan for a quote. A hidden tab asks for nothing.
 */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var TFS = ['1m', '3m', '5m', '15m', '30m', '1h', '1d', '1w'];
  var TF_SEC = { '1m': 60, '3m': 180, '5m': 300, '15m': 900, '30m': 1800, '1h': 3600, '1d': 86400, '1w': 604800 };
  function byDay(tf) { return tf === '1d' || tf === '1w'; } // a bar of a day or more
  var FIT_BARS = { '1m': 190, '3m': 150, '5m': 150, '15m': 125, '30m': 80, '1h': 60, '1d': 140, '1w': 130 };
  var INDICES = [
    { s: 'NIFTY', tick: 'nifty' }, { s: 'BANKNIFTY', tick: 'banknifty' }, { s: 'SENSEX', tick: 'sensex' },
    // No ticker price for these two: the ticker's midcap row is another index id.
    { s: 'FINNIFTY' }, { s: 'MIDCPNIFTY' },
    { s: 'GIFT NIFTY', tick: 'giftnifty', priceOnly: true }, { s: 'INDIA VIX', tick: 'vix', priceOnly: true }
  ];
  var MCX = [{ s: 'CRUDEOIL' }, { s: 'CRUDEOILM' }, { s: 'NATURALGAS' }, { s: 'NATGASMINI' }];
  var BLUE = '#2962ff', PIVOT = '#d946ef', RED = '#ef3340', GREEN = '#34a853', GREY = '#7c8799';
  var STUDIES = [
    { id: 'cpr', name: 'CPR', color: BLUE }, { id: 'pivots', name: 'Pivots R1-R5, S1-S5', color: RED },
    { id: 'mids', name: 'Half levels (R0.5, S1.5…)', color: GREEN }, { id: 'pd', name: 'Previous high and low', color: GREY },
    { id: 'ib1', name: '1H opening high and low', color: '#64748b', hint: 'to 10:15' }, { id: 'ib4', name: '4H opening high and low', color: '#7e57c2', hint: 'to 9:30' },
    { id: 'cpr1', name: 'CPR of each hour', color: '#0891b2', cpr: '60' }, { id: 'cpr4', name: 'CPR of each 4 hours', color: '#c026d3', cpr: '240' },
    { id: 'st', name: 'Supertrend, Buy and Sell', color: '#4caf50' },
    { id: 'ema', name: 'EMA', color: BLUE, list: 'Lengths' }, { id: 'sma', name: 'SMA', color: '#ff9800', list: 'Lengths' },
    { id: 'bb', name: 'Bollinger Bands', color: '#26a69a', key: 'BB', set: [['Length', 2, 200, 1], ['Deviation', 0.5, 5, 0.1]] },
    { id: 'vwap', name: 'VWAP', color: '#ab47bc', key: 'VWAP', set: [], hint: 'not on an index' },
    { id: 'orb', name: 'Opening range (ORB)', color: '#d97706', key: 'ORB', set: [['Minutes', 1, 120, 1]] },
    { id: 'vol', name: 'Volume', color: '#26a69a', pane: true, hint: 'not on an index' },
    { id: 'rsi', name: 'RSI', color: '#7e57c2', key: 'RSI', pane: true, set: [['Length', 2, 100, 1]] },
    { id: 'macd', name: 'MACD', color: BLUE, key: 'MACD', pane: true, set: [['Fast', 2, 100, 1], ['Slow', 3, 200, 1], ['Signal', 2, 100, 1]] },
    { id: 'srsi', name: 'Stochastic RSI', color: '#0ea5e9', key: 'StochRSI', pane: true, set: [['Length', 2, 100, 1]] },
    { id: 'adx', name: 'ADX, +DI and −DI', color: '#e11d48', key: 'ADX', pane: true, set: [['Length', 2, 100, 1]] },
    { id: 'atr', name: 'ATR', color: '#b45309', key: 'ATR', pane: true, set: [['Length', 2, 100, 1]] }
  ];
  var ORANGE = '#ff9800';
  var OPENING = { ib1: { name: '1H IB', color: '#64748b' }, ib4: { name: '4H IB', color: '#7e57c2' } };
  // Above 15 minutes the levels are the week's, and on D the month's, on W the year's.
  var SPAN = { week: { note: 'Weekly pivots', letter: 'W' }, month: { note: 'Monthly pivots', letter: 'M' }, year: { note: 'Yearly pivots', letter: 'Y' } };
  var MA = { ema: [BLUE, '#f59e0b', '#ab47bc', '#0891b2'], sma: [ORANGE, '#ec4899', '#65a30d', '#6366f1'] };
  // What a pane under the chart holds: the study's lines, its fixed scale (or
  // null to fit what is on screen) and its guide lines.
  var PANES = {
    vol: { bars: 'v', floor: 0 },
    rsi: { lines: [['line', '#7e57c2']], scale: [0, 100], guides: [70, 50, 30] },
    macd: { bars: 'histogram', lines: [['line', BLUE], ['signal', ORANGE]], guides: [0] },
    srsi: { lines: [['k', BLUE], ['d', ORANGE]], scale: [0, 100], guides: [80, 50, 20] },
    adx: { lines: [['adx', '#e11d48'], ['plus', GREEN], ['minus', '#fb923c']], floor: 0, guides: [25] },
    atr: { lines: [['line', '#b45309']] }
  };
  // The Fib sets of the Scalp chart, and TradingView's own.
  var FIBS = {
    tv: { name: '0 · 0.236 · 0.382 · 0.5 · 0.618 · 0.786 · 1', levels: [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1] },
    x2: { name: '0 · 1 · 2 · 4 · 8', levels: [0, 1, 2, 4, 8] },
    half: { name: '0 · 0.5 · 1', levels: [0, 0.5, 1] },
    quarter: { name: '0 · 0.25 · 0.5 · 0.75 · 1', levels: [0, 0.25, 0.5, 0.75, 1] }
  };
  var FIB_COLORS = { 0: GREY, 0.236: RED, 0.25: '#22d3ee', 0.382: '#f59e0b', 0.5: GREEN, 0.618: '#14b8a6', 0.75: '#22d3ee', 0.786: BLUE, 1: GREY, 2: '#fb923c', 4: '#a78bfa', 8: '#f472b6' };
  var INKS = [BLUE, RED, GREEN, '#f59e0b', '#ab47bc', '#7c8799'];
  var LEVELS = [];
  [['TC', 'cpr', BLUE], ['P', 'cpr', PIVOT], ['BC', 'cpr', BLUE], ['PDH', 'pd', GREY], ['PDL', 'pd', GREY]]
    .forEach(function (row) { LEVELS.push({ k: row[0], group: row[1], color: row[2] }); });
  for (var n = 1; n <= 5; n++) {
    LEVELS.push({ k: 'R' + n, group: 'pivots', color: RED }, { k: 'S' + n, group: 'pivots', color: GREEN });
    if (n < 5) LEVELS.push({ k: 'R' + (n - 1) + '.5', group: 'mids', color: RED }, { k: 'S' + (n - 1) + '.5', group: 'mids', color: GREEN });
  }

  // ── What the viewer chose, kept in this browser ─────────────
  function load(key, fallback) {
    try { var v = JSON.parse(localStorage.getItem(key)); return v == null ? fallback : v; } catch (e) { return fallback; }
  }
  function save(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* private window */ } }

  var kept = load('pf-charts', {});
  var state = {
    symbol: String(kept.symbol || 'NIFTY'), tf: TFS.indexOf(kept.tf) >= 0 ? kept.tf : '5m',
    on: Object.assign({ cpr: true, pivots: true, mids: true, pd: true, ib1: true, ema: true, st: true }, kept.on),
    list: Object.assign({ ema: [Number(kept.ema) || 20], sma: [50] }, kept.list),
    set: Object.assign({ bb: [20, 2], orb: [15], rsi: [14], macd: [12, 26, 9], srsi: [14], adx: [14], atr: [14] }, kept.set),
    paneShare: Number(kept.paneShare) || 0, fib: FIBS[kept.fib] ? kept.fib : 'tv', stPeriod: Number(kept.stPeriod) || 10, stMult: Number(kept.stMult) || 3,
    magnet: !!kept.magnet, watch: kept.watch !== false, mine: Array.isArray(kept.mine) ? kept.mine.map(String) : []
  };
  var query = new URLSearchParams(location.search);
  if (query.get('symbol')) state.symbol = query.get('symbol').toUpperCase();
  if (TFS.indexOf(query.get('tf')) >= 0) state.tf = query.get('tf');
  function keep() {
    save('pf-charts', state);
    history.replaceState(null, '', '/charts?' + new URLSearchParams({ symbol: state.symbol, tf: state.tf }));
  }

  var data = null, request = 0, loadedAt = 0, busy = false, hover = null;
  var quotes = {}, stocks = [], stocksAsked = false, undo = [], redo = [], again = false;

  function studyId(id) { var s = STUDIES.find(function (x) { return x.id === id; }); return [s.key].concat(state.set[id] || []).join('_'); }
  function studyIds() {
    var out = [];
    ['ema', 'sma'].forEach(function (id) { if (state.on[id]) state.list[id].forEach(function (n) { out.push(id.toUpperCase() + '_' + n); }); });
    STUDIES.forEach(function (s) { if (s.key && state.on[s.id]) out.push(studyId(s.id)); });
    return out;
  }
  // One study's line, a value (or null) for each candle.
  function values(id, line) { return ((data && data.studies && data.studies[id]) || {})[line] || []; }
  function latestOf(list) { for (var i = list.length - 1; i >= 0; i--) if (list[i] != null) return list[i]; return null; }

  function money(v) { return Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }
  function signed(v) { return (v > 0 ? '+' : v < 0 ? '−' : '') + money(Math.abs(v)); }
  function side(v) { return v > 0 ? 'up' : v < 0 ? 'down' : ''; }
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }
  function ist(t) { return new Date((Number(t) + 19800) * 1000); }

  // ── Loading ─────────────────────────────────────────────────
  function message(text, retry) {
    var box = $('mc-message');
    box.replaceChildren();
    box.hidden = !text;
    if (!text) return;
    box.append(el('div', '', text));
    if (retry) { var b = el('button', '', 'Try again'); b.type = 'button'; b.onclick = function () { fetchChart(true); }; box.append(b); }
  }

  async function fetchChart(fresh) {
    if (busy && !fresh) { again = true; return; }
    again = false;
    var mine = ++request;
    busy = true;
    // The strip and the pane names belong to the chart that is going.
    if (fresh) { paintBar(null); panesKey = ''; $('mc-panes').replaceChildren(); data = null; hover = null; _pfChartCanvasTeardown(); $('mc-chart').replaceChildren(); message('Loading ' + state.symbol + '…'); paintLegend(); }
    try {
      var res = await fetch('/api/market-charts/candles?' + new URLSearchParams({
        symbol: state.symbol, timeframe: state.tf, studies: studyIds().join(','), cpr: STUDIES.filter(function (s) { return s.cpr && state.on[s.id]; }).map(function (s) { return s.cpr; }).join(','), st_period: state.stPeriod, st_multiplier: state.stMult
      }), { credentials: 'same-origin', cache: 'no-store' });
      var got = await res.json().catch(function () { return {}; });
      if (mine !== request) return;
      if (res.status === 401) { location.href = '/app'; return; }
      if (!res.ok || got.status !== 'ok') throw new Error(typeof got.detail === 'string' ? got.detail : 'The chart did not load.');
      message('');
      quotes[got.symbol] = { price: got.price, change: got.change, pct: got.pct };
      draw(got);
    } catch (err) {
      if (mine !== request) return;
      // A chart already up stays up, marked old; only an empty page says why.
      if (data) { data.stale = true; paintLegend(); } else message(err.message || 'The chart did not load.', true);
    } finally {
      if (mine === request) { busy = false; loadedAt = Date.now(); paintWatch(); if (again) fetchChart(false); }
    }
  }

  function draw(got) {
    var first = !data || data.symbol !== got.symbol || data.timeframe !== got.timeframe;
    dress(got);
    data = got;
    liveBar();
    if (first || !_pfChartCanvasRefresh(data, _pfChartCanvasRefreshState())) pfBenchDrawChart($('mc-chart'), data);
    paintLegend();
    paintTools();
  }

  // The payload the renderer draws, built from the server's numbers and the
  // indicators switched on.
  function dress(d) {
    var narrow = window.innerWidth <= 860, next = d.next_session;
    d.overlays = [];
    (d.sessions || []).concat(next ? [next] : []).forEach(function (s) {
      LEVELS.forEach(function (lv) {
        if (!state.on[lv.group] || s.levels[lv.k] == null) return;
        var dotted = lv.group === 'mids' || lv.group === 'pd';
        d.overlays.push({
          color: lv.color, dash: dotted ? [2, 3] : [], width: dotted ? 0.9 : 1.1, opacity: lv.group === 'mids' ? 0.6 : 0.85,
          points: [{ t: s.start, price: s.levels[lv.k] }, { t: s.end, price: s.levels[lv.k] }]
        });
      });
    });
    function level(color, width, dash, opacity, s, price) {
      d.overlays.push({ color: color, width: width, dash: dash, opacity: opacity, points: [{ t: s.start, price: price }, { t: s.end, price: price }] });
    }
    (d.openings || []).forEach(function (s) {
      if (state.on[s.id]) [s.high, s.low].forEach(function (price) { level(OPENING[s.id].color, 1.1, [6, 4], 0.9, s, price); });
    });
    STUDIES.forEach(function (s) {
      if (s.cpr && state.on[s.id]) ((d.extra_cpr || {})[s.cpr] || []).forEach(function (part) {
        Object.keys(part.levels).forEach(function (k) {
          var middle = k === 'P' || k === 'TC' || k === 'BC';
          level(middle ? s.color : k[0] === 'R' ? RED : GREEN, middle ? 1.8 : 0.9, [], middle ? 0.8 : 0.5, part, part.levels[k]);
        });
      });
    });
    var was = data;
    data = d; // values() reads the payload being dressed
    function curve(list, color, width, daily, dash) {
      // A day's own line (VWAP, the opening range) stops at its last bar.
      var run = [], day = null;
      function flush() { if (run.length > 1) d.overlays.push({ color: color, width: width, dash: dash || [], points: run }); run = []; }
      list.forEach(function (v, i) {
        var t = d.candles[i] && d.candles[i].t, on = daily && t != null ? pfChartIstDay(t) : 0;
        if (v == null || t == null || on !== day) flush();
        day = on;
        if (v != null && t != null) run.push({ t: t, price: v });
      });
      flush();
    }
    ['ema', 'sma'].forEach(function (id) {
      if (state.on[id]) state.list[id].forEach(function (n, i) { curve(values(id.toUpperCase() + '_' + n, 'line'), MA[id][i % 4], 1.4); });
    });
    if (state.on.bb) ['upper', 'middle', 'lower'].forEach(function (k) { curve(values(studyId('bb'), k), '#26a69a', k === 'middle' ? 1 : 1.3, false, k === 'middle' ? [4, 3] : []); });
    if (state.on.vwap) curve(values('VWAP', 'line'), '#ab47bc', 1.6, true);
    if (state.on.orb) ['high', 'low'].forEach(function (k) { curve(values(studyId('orb'), k), '#d97706', 1.5, true); });
    d.panes = STUDIES.filter(function (s) { return s.pane && state.on[s.id] && (s.id !== 'vol' || d.candles.some(function (b) { return b.v; })); }).map(function (s) {
      var id = s.key ? studyId(s.id) : 'v';
      return { id: s.id, name: s.key ? s.name.split(',')[0] + ' ' + (state.set[s.id] || []).join(', ') : s.name, values: s.key ? (d.studies || {})[id] || {} : { v: d.candles.map(function (b) { return b.v == null ? null : b.v; }) } };
    });
    data = was;
    d.rsiPaneH = state.paneShare * d.panes.length;
    d.onRsiResize = function (h) { state.paneShare = h / Math.max(d.panes.length, 1); keep(); };
    d.drawPanes = drawPanes; d.paneLabel = paneLabel;
    d.indicators = state.on.st && Array.isArray(d.supertrend) && d.supertrend.length ? { supertrend: d.supertrend, atr_period: state.stPeriod, multiplier: state.stMult } : null;
    if (next) { d.future_bars = next.future_bars; d.future_gap = next.future_gap; d.future_t0 = next.future_t0; }
    else d.future_bars = 6;
    d.entries = []; d.exits = [];
    d.fit_bars = narrow ? Math.round(FIT_BARS[d.timeframe] * 0.45) : FIT_BARS[d.timeframe];
    d.fit_pad = 0.22; d.hide_gaps = byDay(d.timeframe);
    // A bar of a day or more is named by its day; the year tells five years apart.
    d.timeLabel = byDay(d.timeframe) ? function (t) { return (d.timeframe === '1w' ? 'Week of ' : '') + ist(t).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' }); } : null;
    d.padL = 0; d.padR = narrow ? 88 : 100; d.fontFloor = 1;
    d.padTop = narrow ? 72 : 66; // the plot starts under the words over it
    d.crossFill = document.documentElement.getAttribute('data-theme') === 'light' ? '#131722' : '#475569';
    d.magnet = state.magnet;
    d.drawings = drawingsOf(d.symbol);
    d.onDrawingsChange = function (list, meta) { keepDrawings(d.symbol, list, meta && meta.live); };
    d.drawAxes = drawAxes; d.onDraw = function (p, c) { drawTags(p, c); placePanes(p); paintBar(c.drawSel); };
    d.onCrosshair = function (i) { hover = i; paintLegend(); };
  }
  function redress() { if (data) { dress(data); _pfChartCanvasRefresh(data, _pfChartCanvasRefreshState()); _pfChartCanvasDraw(); paintLegend(); } }

  // The forming candle follows the books' own price stream when it runs. Only
  // a chart that already holds a bar of today moves: a holiday never does.
  function liveBar() {
    var live = data && quotes[data.symbol] && quotes[data.symbol].live;
    if (!live || Date.now() - live.at > 6000 || !data.market_open) return false;
    var bars = data.candles, last = bars[bars.length - 1], now = Date.now() / 1000, price = live.price;
    if (pfChartIstDay(data.last_day || last.t) !== pfChartIstDay(now)) return false;
    var win = pfChartBarWindow(now, TF_SEC[data.timeframe], data.session);
    if (!win) return false;
    if (byDay(data.timeframe) || win.start <= last.t) {
      data.candles = bars.slice(0, -1).concat([{ t: last.t, o: last.o, h: Math.max(last.h, price), l: Math.min(last.l, price), c: price, v: last.v }]);
    } else {
      data.candles = bars.concat([{ t: win.start, o: price, h: price, l: price, c: price }]);
    }
    return true;
  }

  // ── Drawn on the canvas, round the renderer's own layers ────
  function text(ctx, str, x, y, color, align, font) {
    ctx.font = font || '11px "JetBrains Mono", monospace';
    ctx.textAlign = align || 'left'; ctx.textBaseline = 'middle'; ctx.fillStyle = color;
    ctx.fillText(str, x, y);
  }

  function priceStep(span, want) {
    var raw = span / Math.max(want, 1), base = Math.pow(10, Math.floor(Math.log10(raw))), over = raw / base;
    return base * (over <= 1 ? 1 : over <= 2 ? 2 : over <= 5 ? 5 : 10);
  }

  function drawAxes(c, p, PAL) {
    var ctx = c.ctx, v = c.viewport, bars = data.candles, count = 0, right = p.padL + p.plotW, floor = p.rsiH ? p.rsiTop + p.rsiH : p.padT + p.plotH;
    var step = priceStep(v.pMax - v.pMin, p.plotH / 56), digits = step < 1 ? 2 : 0;
    ctx.save();
    ctx.lineWidth = 1; ctx.strokeStyle = PAL.grid;
    for (var price = Math.ceil(v.pMin / step) * step; price <= v.pMax; price += step) {
      var y = p.yOf(price);
      ctx.beginPath(); ctx.moveTo(p.padL, y); ctx.lineTo(right, y); ctx.stroke();
      text(ctx, price.toLocaleString('en-IN', { minimumFractionDigits: digits, maximumFractionDigits: 2 }), right + 8, y, PAL.axis);
      count++;
    }
    // Days first (months on a daily chart), then round clock times in the room left.
    var from = Math.max(1, Math.ceil(v.tMin)), to = Math.min(bars.length - 1, Math.floor(v.tMax)), daily = byDay(data.timeframe), used = [];
    function tick(i, label, strong, room) {
      var x = p.xOf(bars[i].t);
      if (x < p.padL + 18 || x > right - 18 || used.some(function (u) { return Math.abs(u - x) < room; })) return;
      used.push(x);
      ctx.beginPath(); ctx.moveTo(x, p.padT); ctx.lineTo(x, floor); ctx.stroke();
      text(ctx, label, x, floor + 15, strong ? PAL.avg : PAL.axis, 'center', (strong ? '700 ' : '') + '11px "JetBrains Mono", monospace');
      count++;
    }
    var i, d, before;
    // Five years of weeks have no room for every month: the years come first.
    if (data.timeframe === '1w') for (i = to; i >= from; i--) {
      d = ist(bars[i].t);
      if (d.getUTCFullYear() !== ist(bars[i - 1].t).getUTCFullYear()) tick(i, String(d.getUTCFullYear()), true, 64);
    }
    for (i = to; i >= from; i--) {
      d = ist(bars[i].t); before = ist(bars[i - 1].t);
      if (daily ? d.getUTCMonth() !== before.getUTCMonth() : d.getUTCDate() !== before.getUTCDate()) {
        var month = d.toLocaleString('en-GB', { month: 'short', timeZone: 'UTC' });
        tick(i, daily ? (d.getUTCMonth() ? month : String(d.getUTCFullYear())) : d.getUTCDate() + ' ' + month, true, 64);
      }
    }
    if (!daily) {
      var pxPerMinute = (p.plotW / Math.max(v.tMax - v.tMin, 1)) / (TF_SEC[data.timeframe] / 60);
      var every = [5, 15, 30, 60, 120].filter(function (m) { return m * pxPerMinute >= 72; })[0];
      if (every) for (i = from; i <= to; i++) {
        d = ist(bars[i].t);
        if ((d.getUTCHours() * 60 + d.getUTCMinutes()) % every === 0) tick(i, d.toISOString().slice(11, 16), false, 56);
      }
    }
    ctx.beginPath(); ctx.moveTo(right + 0.5, 0); ctx.lineTo(right + 0.5, floor); ctx.lineTo(p.padL, floor + 0.5); ctx.stroke();
    ctx.restore();
    return count;
  }

  function tagBox(ctx, x, y, str, fill, width) {
    ctx.fillStyle = fill; ctx.fillRect(x, y - 7.5, width, 15);
    text(ctx, str, x + 5, y + 0.5, '#ffffff', 'left', '600 10px "JetBrains Mono", monospace');
  }

  function levelName(k) { var span = data && SPAN[data.pivot_span]; return span && k.slice(0, 2) === 'PD' ? 'P' + span.letter + k[2] : k; }
  function drawTags(p, c) {
    if (!data) return;
    var ctx = c.ctx, right = p.padL + p.plotW, bars = data.candles, last = bars[bars.length - 1], PAL = _pfChartPalette();
    var all = (data.sessions || []).concat(data.next_session ? [data.next_session] : []), newest = all[all.length - 1];
    ctx.save();
    ctx.beginPath(); ctx.rect(p.padL, p.padT, p.plotW, p.plotH); ctx.clip();
    // Each day's level names, at the start of its lines.
    all.forEach(function (s) {
      var x0 = p.xOf(s.start), x1 = p.xOf(s.end);
      if (x1 < p.padL + 30 || x0 > right || x1 - x0 < 90) return;
      var taken = [];
      LEVELS.forEach(function (lv) {
        var price = s.levels[lv.k];
        if (!state.on[lv.group] || price == null || !p.inPrice(price)) return;
        var y = p.yOf(price) - 7;
        if (taken.some(function (t) { return Math.abs(t - y) < 11; })) return;
        taken.push(y);
        text(ctx, levelName(lv.k), Math.max(x0, p.padL) + 4, y, lv.color, 'left', '10px "JetBrains Mono", monospace');
      });
    });
    function named(words, color, s, price) {
      var x0 = p.xOf(s.start), x1 = p.xOf(s.end);
      if (x1 < p.padL + 30 || x0 > right || x1 - x0 < 60 || !p.inPrice(price)) return;
      text(ctx, words, Math.min(x1, right) - 4, p.yOf(price) - 7, color, 'right', '10px "JetBrains Mono", monospace');
    }
    (data.openings || []).forEach(function (s) {
      var o = OPENING[s.id];
      if (state.on[s.id]) { named(o.name + 'H', o.color, s, s.high); named(o.name + 'L', o.color, s, s.low); }
    });
    STUDIES.forEach(function (s) {
      if (s.cpr && state.on[s.id]) ((data.extra_cpr || {})[s.cpr] || []).forEach(function (part) { named(s.cpr / 60 + 'H CPR', s.color, part, Math.max(part.levels.TC, part.levels.P)); });
    });
    if (state.on.st) (data.flips || []).forEach(function (f) {
      var x = p.xOf(f.t), bar = _pfChartCanvasBarAt(c, f.t);
      if (!bar || x < p.padL - 20 || x > right + 20) return;
      var buy = f.side === 'buy', tip = buy ? Math.max(p.yOf(bar.l), p.yOf(f.price)) + 3 : Math.min(p.yOf(bar.h), p.yOf(f.price)) - 3;
      var dir = buy ? 1 : -1, mid = tip + dir * 13;
      ctx.fillStyle = buy ? '#2e8b3d' : '#e0313f';
      ctx.beginPath(); ctx.moveTo(x, tip); ctx.lineTo(x - 5, tip + dir * 6); ctx.lineTo(x + 5, tip + dir * 6); ctx.fill();
      ctx.beginPath(); ctx.roundRect(x - 15, mid - 8, 30, 16, 3); ctx.fill();
      text(ctx, buy ? 'Buy' : 'Sell', x, mid + 0.5, '#ffffff', 'center', '600 11px Outfit, sans-serif');
    });
    // The last price, across to its tag.
    var lastY = p.yOf(last.c), color = last.c >= last.o ? PAL.up : PAL.down;
    ctx.strokeStyle = color; ctx.setLineDash([1, 3]); ctx.beginPath(); ctx.moveTo(p.padL, lastY); ctx.lineTo(right, lastY); ctx.stroke();
    ctx.restore();

    ctx.save();
    ctx.beginPath(); ctx.rect(right, 0, c.w - right, p.padT + p.plotH); ctx.clip();
    var width = c.w - right - 2, tags = [];
    function add(name, price, fill) { if (price != null && p.inPrice(price)) tags.push({ y: p.yOf(price), str: (name ? name + ' ' : '') + money(price), fill: fill }); }
    if (newest) LEVELS.forEach(function (lv) { if (state.on[lv.group] && lv.group !== 'mids') add(levelName(lv.k), newest.levels[lv.k], lv.color === GREY ? '#4b5563' : lv.color); });
    ['ema', 'sma'].forEach(function (id) {
      if (state.on[id]) state.list[id].forEach(function (n, i) { add(id.toUpperCase() + (state.list[id].length > 1 ? n : ''), latestOf(values(id.toUpperCase() + '_' + n, 'line')), MA[id][i % 4]); });
    });
    if (state.on.vwap) add('VWAP', latestOf(values('VWAP', 'line')), '#ab47bc');
    if (state.on.orb) { add('ORH', latestOf(values(studyId('orb'), 'high')), '#d97706'); add('ORL', latestOf(values(studyId('orb'), 'low')), '#d97706'); }
    (data.drawings || []).forEach(function (dr) { if (dr.kind === 'hline') add('', dr.a.price, dr.color || BLUE); });
    if (state.on.st && data.supertrend.length) { var st = data.supertrend[data.supertrend.length - 1]; add('ST', st.v, st.d > 0 ? '#2e8b3d' : '#e0313f'); }
    // The price tag holds its place; the rest make room above and below it, and
    // the furthest go without one when the column is full.
    var left = '', win = data.market_open && !byDay(data.timeframe) && pfChartBarWindow(Date.now() / 1000, TF_SEC[data.timeframe], data.session);
    if (win && pfChartIstDay(last.t) === win.day) left = _pfChartCanvasCountdownText(win.close - Date.now() / 1000);
    var up = lastY - 16, down = lastY + (left ? 29 : 16);
    tags.sort(function (a, b) { return a.y - b.y; });
    tags.filter(function (t) { return t.y < lastY; }).reverse().forEach(function (t) { t.y = Math.min(t.y, up); up = t.y - 16; if (t.y > 8) tagBox(ctx, right + 1, t.y, t.str, t.fill, width); });
    tags.filter(function (t) { return t.y >= lastY; }).forEach(function (t) { t.y = Math.max(t.y, down); down = t.y + 16; if (t.y < p.padT + p.plotH - 8) tagBox(ctx, right + 1, t.y, t.str, t.fill, width); });
    if (left) { ctx.fillStyle = color; ctx.fillRect(right + 1, lastY + 7, width, 14); text(ctx, left, right + 6, lastY + 14, '#ffffff', 'left', '10px "JetBrains Mono", monospace'); }
    tagBox(ctx, right + 1, lastY, money(last.c), color, width);
    ctx.restore();
    c.marketTags = { tags: tags.length, flips: (data.flips || []).length, countdown: left }; // read by the browser test
  }

  // ── The panes under the chart ───────────────────────────────
  // Laid in the renderer's one band, an equal share each, top to bottom.
  function paneBox(p, i) { var h = p.rsiH / data.panes.length; return { top: p.rsiTop + i * h, h: h, y0: p.rsiTop + i * h + 4, y1: p.rsiTop + (i + 1) * h - 4 }; }
  function paneScale(c, pane) {
    var spec = PANES[pane.id], lo = Infinity, hi = -Infinity;
    if (spec.scale) return { lo: spec.scale[0], hi: spec.scale[1] };
    var from = Math.max(0, Math.floor(c.viewport.tMin)), to = Math.ceil(c.viewport.tMax);
    (spec.lines || []).map(function (l) { return l[0]; }).concat(spec.bars || []).forEach(function (key) {
      (pane.values[key] || []).slice(from, to + 1).forEach(function (v) { if (v != null) { lo = Math.min(lo, v); hi = Math.max(hi, v); } });
    });
    if (spec.bars === 'histogram') { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
    if (spec.floor != null) lo = spec.floor;
    if (!isFinite(lo) || !isFinite(hi)) return null;
    if (hi <= lo) hi = lo + 1;
    var pad = (hi - lo) * 0.08;
    return { lo: spec.floor != null ? lo : lo - pad, hi: hi + pad };
  }
  function short(v, id) {
    if (id !== 'vol') return Math.abs(v) >= 1000 ? Math.round(v).toLocaleString('en-IN') : v.toFixed(2);
    return v >= 1e7 ? (v / 1e7).toFixed(2) + ' Cr' : v >= 1e5 ? (v / 1e5).toFixed(2) + ' L' : v >= 1e3 ? (v / 1e3).toFixed(1) + 'K' : String(Math.round(v));
  }
  function drawPanes(c, p, PAL) {
    var ctx = c.ctx, right = p.padL + p.plotW, drawn = 0, bars = data.candles;
    data.panes.forEach(function (pane, i) {
      var spec = PANES[pane.id], b = paneBox(p, i), s = pane.range = paneScale(c, pane);
      if (i) { ctx.strokeStyle = PAL.grid; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(p.padL, b.top); ctx.lineTo(c.w, b.top); ctx.stroke(); }
      if (!s) return;
      var y = function (v) { return b.y1 - (v - s.lo) / (s.hi - s.lo) * (b.y1 - b.y0); };
      ctx.save(); ctx.beginPath(); ctx.rect(p.padL, b.top, p.plotW, b.h); ctx.clip();
      (spec.guides || []).forEach(function (g, n) {
        if (g < s.lo || g > s.hi) return;
        ctx.strokeStyle = PAL.rsiGuide; ctx.lineWidth = 1; ctx.setLineDash(spec.scale && n !== 1 ? [4, 4] : [1, 3]);
        ctx.beginPath(); ctx.moveTo(p.padL, y(g)); ctx.lineTo(right, y(g)); ctx.stroke();
      });
      ctx.setLineDash([]);
      if (spec.bars) {
        var list = pane.values[spec.bars] || [], wide = Math.max(1, p.plotW / Math.max(c.viewport.tMax - c.viewport.tMin, 1) * 0.7);
        ctx.globalAlpha = 0.6;
        list.forEach(function (v, k) {
          if (v == null || !bars[k]) return;
          var x = p.xOf(bars[k].t); if (x < p.padL - wide || x > right + wide) return;
          ctx.fillStyle = (pane.id === 'vol' ? bars[k].c >= bars[k].o : v >= 0) ? PAL.up : PAL.down;
          var top = y(Math.max(v, 0)), foot = y(Math.max(Math.min(v, 0), s.lo));
          ctx.fillRect(x - wide / 2, top, wide, Math.max(1, foot - top)); drawn++;
        });
        ctx.globalAlpha = 1;
      }
      (spec.lines || []).forEach(function (line) {
        ctx.strokeStyle = line[1]; ctx.lineWidth = 1.5; ctx.lineJoin = 'round'; ctx.beginPath();
        var on = false;
        (pane.values[line[0]] || []).forEach(function (v, k) {
          if (v == null || !bars[k]) { on = false; return; }
          var x = p.xOf(bars[k].t);
          if (on) ctx.lineTo(x, y(v)); else ctx.moveTo(x, y(v));
          on = true; drawn++;
        });
        ctx.stroke();
      });
      ctx.restore();
      // Its scale, then the newest value over it.
      var key = spec.lines ? spec.lines[0][0] : spec.bars, last = latestOf(pane.values[key] || []), ink = spec.lines ? spec.lines[0][1] : '#26a69a', at = last == null ? null : Math.max(b.top + 8, Math.min(b.top + b.h - 8, y(last)));
      (spec.guides || [s.lo + (s.hi - s.lo) * 0.85, s.lo + (s.hi - s.lo) * 0.15]).forEach(function (g) {
        if (g > s.hi || g < s.lo || (at != null && Math.abs(y(g) - at) < 14)) return;
        text(ctx, spec.guides ? String(g) : short(g, pane.id), right + 8, y(g), PAL.axis, 'left', '10px "JetBrains Mono", monospace');
      });
      if (at != null) tagBox(ctx, right + 1, at, short(last, pane.id), ink, c.w - right - 2);
    });
    return drawn;
  }
  // The crosshair's reading over a pane is that pane's own value.
  function paneLabel(y, p) {
    var i = Math.max(0, Math.min(data.panes.length - 1, Math.floor((y - p.rsiTop) / (p.rsiH / data.panes.length)))), pane = data.panes[i], b = paneBox(p, i), s = pane.range;
    return s ? short(s.lo + (b.y1 - y) / (b.y1 - b.y0) * (s.hi - s.lo), pane.id) : '';
  }
  var panesKey = '';
  function placePanes(p) {
    var box = $('mc-panes'), key = data && p.rsiH ? data.panes.map(function (x, i) { return x.id + Math.round(paneBox(p, i).top); }).join() : '';
    if (key === panesKey) return;
    panesKey = key;
    box.replaceChildren();
    if (!key) return;
    data.panes.forEach(function (pane, i) {
      var line = el('div', 'mc-pane-name'), off = el('button', '', '×');
      line.style.top = paneBox(p, i).top + 3 + 'px'; line.dataset.pane = pane.id;
      off.type = 'button'; off.dataset.off = pane.id; off.title = 'Remove'; off.setAttribute('aria-label', 'Remove ' + pane.name);
      line.append(el('b'), el('span'), off); box.append(line);
    });
    paintPaneNames();
  }
  function paintPaneNames() {
    if (!data) return;
    var i = hover != null && data.candles[hover] ? hover : null;
    $('mc-panes').querySelectorAll('.mc-pane-name').forEach(function (line) {
      var pane = data.panes.find(function (x) { return x.id === line.dataset.pane; });
      if (!pane) return;
      var spec = PANES[pane.id], keys = (spec.lines || []).concat(spec.bars ? [[spec.bars, '']] : []), any = false;
      line.children[0].textContent = pane.name;
      line.children[1].replaceChildren.apply(line.children[1], keys.map(function (k) {
        var list = pane.values[k[0]] || [], v = i == null ? latestOf(list) : list[i], bit = el('span', '', v == null ? '' : short(v, pane.id) + ' ');
        if (list.some(function (x) { return x; })) any = true;
        bit.style.color = k[1]; return bit;
      }));
      if (!any) line.children[1].textContent = 'not enough candles yet';
    });
  }

  // ── Drawings, one set a symbol ──────────────────────────────
  function drawingsOf(symbol) { return load('pf-charts-draw-' + symbol, []); }
  function keepDrawings(symbol, list, live) {
    // A drag saves as it goes; only its end is a step to undo. Each step is a
    // copy: the renderer moves a drawing in place, and would move the past too.
    var now = JSON.stringify(list);
    if (!live && now !== keepDrawings.before) {
      undo.push({ symbol: symbol, list: keepDrawings.before || '[]' });
      redo = redo.filter(function (u) { return u.symbol !== symbol; });
      keepDrawings.before = now;
    }
    save('pf-charts-draw-' + symbol, list);
    paintTools();
  }
  function setDrawings(list) {
    save('pf-charts-draw-' + data.symbol, list);
    keepDrawings.before = JSON.stringify(list);
    data.drawings = list;
    _pfChartCanvasDraw();
    paintTools();
  }
  function step(from, to) {
    if (!data) return;
    for (var i = from.length - 1; i >= 0; i--) if (from[i].symbol === data.symbol) {
      to.push({ symbol: data.symbol, list: JSON.stringify(data.drawings || []) });
      setDrawings(JSON.parse(from.splice(i, 1)[0].list));
      return;
    }
  }
  function change(id, fn) {
    data.drawings = (data.drawings || []).map(function (dr) { return dr.id === id ? fn(Object.assign({}, dr)) : dr; }).filter(Boolean);
    keepDrawings(data.symbol, data.drawings);
    _pfChartCanvasDraw();
  }
  // The strip for the drawing in hand: its colour, its words, and the bin.
  var barFor = '';
  function paintBar(id) {
    var dr = id && data && (data.drawings || []).find(function (x) { return x.id === id; }), bar = $('mc-draw-bar');
    var key = dr ? id + (dr.color || '') + (dr.extend || '') : '';
    if (key === barFor) return;
    var same = dr && barFor.indexOf(id) === 0;
    barFor = key;
    if (same && document.activeElement && bar.contains(document.activeElement) && document.activeElement.tagName === 'INPUT') return;
    bar.hidden = !dr; bar.replaceChildren();
    if (!dr) return;
    if (dr.kind === 'text') {
      var words = el('input'); words.type = 'text'; words.value = dr.text || ''; words.placeholder = 'Write here'; words.maxLength = 60; words.setAttribute('aria-label', 'Text');
      words.oninput = function () {
        var live = data.drawings.find(function (x) { return x.id === id; });
        if (live) { live.text = words.value; keepDrawings(data.symbol, data.drawings, true); _pfChartCanvasDraw(); }
      };
      words.onchange = function () { keepDrawings(data.symbol, data.drawings); };
      words.onkeydown = function (e) { if (e.key === 'Enter' || e.key === 'Escape') { words.blur(); if (_pfChartCanvas) { _pfChartCanvas.drawSel = null; _pfChartCanvasDraw(); } } };
      bar.append(words);
      if (!dr.text) setTimeout(function () { words.focus(); }, 0);
    }
    if (dr.kind !== 'fib' && dr.kind !== 'measure') INKS.forEach(function (ink) {
      var b = el('button', 'mc-ink' + ((dr.color || BLUE) === ink ? ' is-on' : '')); b.type = 'button'; b.style.setProperty('--ink', ink); b.setAttribute('aria-label', 'Colour ' + ink);
      b.onclick = function () { change(id, function (x) { x.color = ink; return x; }); };
      bar.append(b);
    });
    if (dr.kind === 'line') {
      var ext = el('button', 'mc-bar-btn' + (dr.extend ? ' is-on' : ''), 'Extend'); ext.type = 'button'; ext.setAttribute('aria-pressed', String(!!dr.extend));
      ext.onclick = function () { change(id, function (x) { if (x.extend) delete x.extend; else x.extend = 'right'; return x; }); };
      bar.append(ext);
    }
    var bin = el('button', 'mc-bar-btn', 'Delete'); bin.type = 'button';
    bin.onclick = function () { _pfChartCanvas.drawSel = null; change(id, function () { return null; }); };
    bar.append(bin);
  }
  var tool = '';
  function arm(name) {
    pfChartDisarmDrawing();
    tool = name;
    if (name) pfChartArmDrawing(name === 'ray' ? 'line' : name, {
      levels: name === 'fib' ? FIBS[state.fib].levels : null, colors: name === 'fib' ? FIB_COLORS : null,
      extra: name === 'ray' ? { extend: 'right' } : null, onEnd: function () { tool = ''; paintTools(); }
    });
    paintTools();
  }
  function openFibs(open) {
    var menu = $('mc-fibs'), by = document.querySelector('[data-tool="fib"]').getBoundingClientRect(), phone = window.innerWidth <= 860;
    menu.hidden = !open;
    if (!open) return;
    menu.replaceChildren.apply(menu, Object.keys(FIBS).map(function (k) { var b = el('button', k === state.fib ? 'is-on' : '', FIBS[k].name); b.type = 'button'; b.dataset.fib = k; return b; }));
    menu.style.left = phone ? '8px' : by.right + 8 + 'px';
    menu.style.top = phone ? by.top - menu.offsetHeight - 8 + 'px' : by.top + 'px';
  }
  function paintTools() {
    var armed = pfChartDrawingArmed() ? tool : '';
    document.querySelectorAll('[data-tool]').forEach(function (b) { b.classList.toggle('is-on', b.dataset.tool === armed); });
    $('mc-magnet').classList.toggle('is-on', state.magnet);
    $('mc-magnet').setAttribute('aria-pressed', String(state.magnet));
    [['mc-undo', undo], ['mc-redo', redo]].forEach(function (x) { $(x[0]).disabled = !data || !x[1].some(function (u) { return u.symbol === data.symbol; }); });
    $('mc-clear').disabled = !data || !(data.drawings || []).length;
  }

  // ── The words over the chart ────────────────────────────────
  function paintLegend() {
    $('mc-symbol-name').textContent = state.symbol;
    $('mc-title').textContent = data ? data.label : state.symbol;
    $('mc-sub').textContent = '· ' + state.tf + (data ? ' · ' + data.exchange : '');
    var chip = $('mc-state');
    chip.className = 'mc-chip' + (data && data.stale ? ' is-old' : data && data.market_open ? ' is-live' : '');
    chip.textContent = !data ? '' : data.stale ? 'Old candles, retrying' : data.market_open ? 'Market open' : 'Market closed';
    var line = $('mc-ohlc'), studies = $('mc-studies');
    line.replaceChildren(); studies.replaceChildren();
    if (!data) return;
    var i = hover != null && data.candles[hover] ? hover : data.candles.length - 1, bar = data.candles[i], prev = data.candles[i - 1];
    [['O', bar.o], ['H', bar.h], ['L', bar.l], ['C', bar.c]].forEach(function (x) { line.append(el('i', '', x[0]), el('span', side(bar.c - bar.o), money(x[1]))); });
    if (prev) { var ch = bar.c - prev.c; line.append(el('span', side(ch), '  ' + signed(ch) + ' (' + signed(ch / prev.c * 100) + '%)')); }
    function study(name) {
      var nums = [].slice.call(arguments, 1).filter(function (v) { return v != null; }), bit = el('span');
      if (nums.length) { bit.append(el('i', '', name), ' ' + nums.map(money).join(' ')); studies.append(bit, ' '); }
    }
    function note(words) { studies.append(el('span', '', words), ' '); }
    var at = function (list) { return (list || []).find(function (pt) { return pt.t === bar.t; }) || {}; };
    // A bar the server has not numbered yet (the one just opened) reads the last it has.
    function seen(id, line) { var list = values(id, line); return i < list.length ? list[i] : latestOf(list); }
    if (SPAN[data.pivot_span] && (state.on.cpr || state.on.pivots || state.on.mids || state.on.pd)) note(SPAN[data.pivot_span].note);
    ['ema', 'sma'].forEach(function (id) { if (state.on[id]) state.list[id].forEach(function (n) { study(id.toUpperCase() + ' ' + n, seen(id.toUpperCase() + '_' + n, 'line')); }); });
    if (state.on.st) study('ST ' + state.stPeriod + ',' + state.stMult, at(data.supertrend).v);
    if (state.on.bb) { study('BB ' + state.set.bb.join(','), seen(studyId('bb'), 'upper'), seen(studyId('bb'), 'middle'), seen(studyId('bb'), 'lower')); }
    if (state.on.vwap) { if (latestOf(values('VWAP', 'line')) != null) study('VWAP', seen('VWAP', 'line')); else note(byDay(data.timeframe) ? 'VWAP: not on this timeframe' : 'VWAP: no volume'); }
    if (state.on.orb) { if (latestOf(values(studyId('orb'), 'high')) != null) { study('ORB ' + state.set.orb[0] + 'm', seen(studyId('orb'), 'high'), seen(studyId('orb'), 'low')); } else note('ORB ' + state.set.orb[0] + 'm: not on this timeframe'); }
    if (state.on.vol && !data.candles.some(function (b) { return b.v; })) note('Volume: none here');
    paintPaneNames();
    document.title = state.symbol + ' ' + money(data.candles[data.candles.length - 1].c) + ' — Charts';
  }

  // ── Watchlist ───────────────────────────────────────────────
  function fillRow(pick) {
    var q = quotes[pick.dataset.symbol] || {}, cell = pick.children;
    cell[1].textContent = q.price ? money(q.price) : '—';
    cell[2].textContent = q.change == null ? '' : signed(q.change); cell[2].className = side(q.change);
    cell[3].textContent = q.pct == null ? '' : signed(q.pct) + '%'; cell[3].className = side(q.pct);
  }
  // Prices land twice a second: the rows stay, so a click is never lost to one.
  function paintPrices() { $('mc-watch-list').querySelectorAll('.mc-row-pick').forEach(fillRow); }
  function row(item, own) {
    var box = el('div', 'mc-row' + (item.s === state.symbol ? ' is-on' : '')), pick = el('button', 'mc-row-pick');
    pick.type = 'button'; pick.dataset.symbol = item.s; pick.disabled = !!item.priceOnly;
    if (item.priceOnly) pick.title = 'Price only, no chart';
    pick.append(el('span', '', item.s), el('span'), el('span'), el('span'));
    fillRow(pick);
    box.append(pick);
    if (own) { var x = el('button', 'mc-row-drop', '×'); x.type = 'button'; x.dataset.drop = item.s; x.setAttribute('aria-label', 'Remove ' + item.s); box.append(x); }
    return box;
  }
  function paintWatch() {
    var list = $('mc-watch-list'), top = list.scrollTop, focus = document.activeElement && document.activeElement.dataset.symbol;
    list.replaceChildren(el('div', 'mc-group', 'INDICES'));
    INDICES.forEach(function (it) { list.append(row(it)); });
    list.append(el('div', 'mc-group', 'COMMODITIES'));
    MCX.forEach(function (it) { list.append(row(it)); });
    list.append(el('div', 'mc-group', 'MY STOCKS'));
    if (!state.mine.length) list.append(el('div', 'mc-hint', 'Press + to add a stock.'));
    state.mine.forEach(function (s) { list.append(row({ s: s }, true)); });
    list.scrollTop = top;
    if (focus) { var back = Array.from(list.querySelectorAll('[data-symbol]')).find(function (b) { return b.dataset.symbol === focus; }); if (back) back.focus(); }
  }
  function show(symbol, tf) {
    if (tf) state.tf = tf;
    if (symbol) state.symbol = symbol;
    keepDrawings.before = JSON.stringify(drawingsOf(state.symbol));
    keep(); paintTfs(); paintWatch(); fetchChart(true);
    if (symbol && window.innerWidth <= 860) setWatch(false);
  }
  function setWatch(open) {
    if (window.innerWidth > 860) { state.watch = open; keep(); }
    $('mc-app').classList.toggle('is-wide', !open);
    $('mc-watch-btn').setAttribute('aria-expanded', String(open));
  }

  // The top bar's last ticker, when some open PhilForge page has asked for it.
  // Once it is too old to trust, its prices go: a blank row, not a stale one.
  var tickerSeen = 0;
  function takeTicker(ticker) {
    var at = ticker ? ticker.at : 0;
    if (at === tickerSeen) return false;
    tickerSeen = at;
    INDICES.forEach(function (it) {
      var q = ticker && it.tick && ticker.rows[it.tick];
      if (q && Number(q.price) > 0) quotes[it.s] = Object.assign({}, fresh(it.s) ? quotes[it.s] : null, { price: Number(q.price), change: Number(q.change), pct: Number(q.pct), ticker: true });
      else if (quotes[it.s] && quotes[it.s].ticker) delete quotes[it.s];
    });
    return true;
  }
  function fresh(s) { return !!(quotes[s] && quotes[s].live && Date.now() - quotes[s].live.at < 10000); }
  var fast = false, asking = false;
  async function fetchPrices() {
    if (asking) return; // a slow answer is waited for, not piled on
    asking = true;
    try {
      var got = await (await fetch('/api/market-charts/prices', { cache: 'no-store' })).json(), any = takeTicker(got.ticker), moved = false;
      fast = !!got.fast;
      // A stream that stopped: a blank row, not the last price for ever.
      Object.keys(quotes).forEach(function (s) {
        if (quotes[s].live && !fresh(s) && !(data && s === data.symbol)) { delete quotes[s]; any = true; }
      });
      Object.keys(got.prices || {}).forEach(function (s) {
        var q = quotes[s] = quotes[s] || {}, price = Number(got.prices[s]);
        var base = Number((got.closes || {})[s]) || (q.change != null && q.price ? q.price - q.change : 0);
        q.live = { price: price, at: Date.now() }; q.price = price; any = moved = true;
        if (base > 0) { q.change = price - base; q.pct = q.change / base * 100; }
      });
      if (moved && liveBar()) { _pfChartCanvasRefresh(data, _pfChartCanvasRefreshState()); paintLegend(); }
      if (any) paintPrices();
    } catch (e) { fast = false; /* the candles still refresh */ } finally { asking = false; }
  }

  // ── Find a symbol ───────────────────────────────────────────
  var at = 0;
  async function openSearch(typed) {
    var box = $('mc-search'), input = $('mc-search-input');
    if (!box.open) box.showModal();
    input.value = typed || ''; input.focus(); at = 0;
    paintSearch();
    if (stocksAsked) return;
    stocksAsked = true;
    try { stocks = ((await (await fetch('/api/scalp/underlyings')).json()).stocks || []).map(function (r) { return r.symbol; }); paintSearch(); }
    catch (e) { stocksAsked = false; }
  }
  function found() {
    var q = $('mc-search-input').value.trim().toUpperCase();
    var all = INDICES.filter(function (i) { return !i.priceOnly; }).map(function (i) { return { s: i.s, kind: 'Index' }; })
      .concat(MCX.map(function (i) { return { s: i.s, kind: 'MCX' }; }), stocks.map(function (s) { return { s: s, kind: 'Stock' }; }));
    return all.filter(function (r) { return r.s.indexOf(q) >= 0; })
      .sort(function (a, b) { return (a.s.indexOf(q) === 0 ? 0 : 1) - (b.s.indexOf(q) === 0 ? 0 : 1); }).slice(0, 60);
  }
  function paintSearch() {
    var rows = found(), list = $('mc-search-list');
    at = Math.max(0, Math.min(at, rows.length - 1));
    list.replaceChildren();
    if (!rows.length) list.append(el('div', 'mc-hint', 'No index, commodity or F&O stock by that name.'));
    rows.forEach(function (r, i) {
      var line = el('div', 'mc-find' + (i === at ? ' is-at' : '')), pick = el('button', 'mc-find-pick');
      pick.type = 'button'; pick.dataset.find = r.s;
      pick.append(el('span', '', r.s), el('small', '', r.kind));
      line.append(pick);
      if (r.kind === 'Stock') {
        var has = state.mine.indexOf(r.s) >= 0, add = el('button', 'mc-find-add', has ? '✓' : '+');
        add.type = 'button'; add.dataset.mine = r.s; add.setAttribute('aria-label', (has ? 'Remove ' : 'Add ') + r.s + (has ? ' from' : ' to') + ' the watchlist');
        line.append(add);
      }
      list.append(line);
      if (i === at) line.scrollIntoView({ block: 'nearest' });
    });
  }
  function toggleMine(s) {
    var i = state.mine.indexOf(s);
    if (i >= 0) state.mine.splice(i, 1); else state.mine.push(s);
    keep(); paintWatch();
  }

  // ── Buttons ─────────────────────────────────────────────────
  function paintTfs() {
    $('mc-tfs').replaceChildren.apply($('mc-tfs'), TFS.map(function (tf) {
      var b = el('button', '', tf === '1d' ? 'D' : tf === '1w' ? 'W' : tf);
      b.type = 'button'; b.dataset.tf = tf; b.setAttribute('role', 'radio'); b.setAttribute('aria-checked', String(tf === state.tf));
      return b;
    }));
  }
  function turn(id, on) {
    state.on[id] = on; keep();
    if (_pfChartCanvas) _pfChartCanvas.rsiPaneH = 0; // the panes share the height afresh
    paintIndicators(); redress();
    var s = STUDIES.find(function (x) { return x.id === id; });
    if (on && (s.key || s.list || s.cpr)) fetchChart(false);
  }
  function buildIndicators() {
    var box = $('mc-ind');
    // A number that answers for itself: out of range, it goes back.
    function number(name, min, max, stepBy, get, set) {
      var i = el('input'); i.type = 'number'; i.min = min; i.max = max; i.step = stepBy; i.value = get(); i.setAttribute('aria-label', name);
      i.onchange = function () {
        var v = Number(i.value);
        if (stepBy === 1) v = Math.round(v);
        if (!(i.value && v >= min && v <= max) || set(v) === false) { i.value = get(); return; }
        i.value = get(); keep(); fetchChart(false);
      };
      return i;
    }
    function heading(words) { box.append(el('div', 'mc-pop-head', words)); }
    heading('On the chart');
    STUDIES.forEach(function (s) {
      if (s.id === 'vol') heading('Under the chart');
      var label = el('label'), tick = el('input'), sw = el('span', 'mc-swatch'), set = el('div', 'mc-set');
      tick.type = 'checkbox'; tick.dataset.study = s.id; sw.style.background = s.color;
      tick.onchange = function () { turn(s.id, tick.checked); };
      label.append(tick, sw, document.createTextNode(s.name)); if (s.hint) label.append(el('small', '', s.hint)); box.append(label);
      set.dataset.set = s.id;
      if (s.list) {
        var many = el('input', 'mc-many'); many.type = 'text'; many.inputMode = 'numeric'; many.value = state.list[s.id].join(', '); many.setAttribute('aria-label', s.name + ' lengths');
        many.onchange = function () {
          var got = many.value.split(/[\s,]+/).filter(Boolean).map(Number);
          got = got.filter(function (n, i) { return got.indexOf(n) === i; });
          if (got.length && got.length <= 4 && got.every(function (n) { return n % 1 === 0 && n >= 2 && n <= 200; })) { state.list[s.id] = got; keep(); fetchChart(false); }
          many.value = state.list[s.id].join(', ');
        };
        set.append('Lengths', many, 'up to 4');
      }
      if (s.id === 'st') set.append('ATR', number('Supertrend ATR period', 2, 100, 1, function () { return state.stPeriod; }, function (v) { state.stPeriod = v; }), '×', number('Supertrend multiplier', 0.5, 10, 0.1, function () { return state.stMult; }, function (v) { state.stMult = v; }));
      (s.set || []).forEach(function (part, i) {
        set.append(part[0], number(s.name + ' ' + part[0].toLowerCase(), part[1], part[2], part[3], function () { return state.set[s.id][i]; }, function (v) {
          var next = state.set[s.id].slice(); next[i] = v;
          if (s.id === 'macd' && next[0] >= next[1]) return false;
          state.set[s.id] = next;
        }));
      });
      if (set.childNodes.length) box.append(set);
    });
    paintIndicators();
  }
  function paintIndicators() {
    STUDIES.forEach(function (s) {
      document.querySelector('[data-study="' + s.id + '"]').checked = !!state.on[s.id];
      var set = document.querySelector('[data-set="' + s.id + '"]');
      if (set) set.hidden = !state.on[s.id];
    });
  }
  function openPop(open) { $('mc-ind').hidden = !open; $('mc-ind-btn').setAttribute('aria-expanded', String(open)); }

  document.addEventListener('click', function (e) {
    var b = e.target.closest('button');
    if (!e.target.closest('.mc-pop-wrap')) openPop(false);
    if (!e.target.closest('#mc-fibs, [data-tool="fib"]')) openFibs(false);
    if (e.target === $('mc-search')) { $('mc-search').close(); return; }
    if (!b) return;
    if (b.dataset.tf) show(null, b.dataset.tf);
    else if (b.dataset.symbol) show(b.dataset.symbol);
    else if (b.dataset.drop) toggleMine(b.dataset.drop);
    else if (b.dataset.find) { $('mc-search').close(); show(b.dataset.find); }
    else if (b.dataset.mine) { toggleMine(b.dataset.mine); paintSearch(); }
    else if (b.dataset.off) turn(b.dataset.off, false);
    else if (b.dataset.fib) { state.fib = b.dataset.fib; keep(); openFibs(false); arm('fib'); }
    else if (b.dataset.tool === 'fib') openFibs($('mc-fibs').hidden);
    else if (b.dataset.tool != null) arm(b.dataset.tool === tool ? '' : b.dataset.tool);
  });
  $('mc-symbol').onclick = $('mc-add').onclick = function () { openSearch(''); };
  $('mc-ind-btn').onclick = function () { openPop($('mc-ind').hidden); };
  $('mc-theme').onclick = function () { window.pfToggleTheme(); redress(); };
  $('mc-full').onclick = function () { if (document.fullscreenElement) document.exitFullscreen(); else if (document.documentElement.requestFullscreen) document.documentElement.requestFullscreen(); };
  $('mc-watch-btn').onclick = function () { setWatch($('mc-app').classList.contains('is-wide')); };
  $('mc-magnet').onclick = function () { state.magnet = !state.magnet; keep(); if (data) data.magnet = state.magnet; paintTools(); };
  $('mc-undo').onclick = function () { step(undo, redo); };
  $('mc-redo').onclick = function () { step(redo, undo); };
  $('mc-clear').onclick = function () { data.drawings = []; keepDrawings(data.symbol, []); _pfChartCanvasDraw(); };
  $('mc-search-input').oninput = function () { at = 0; paintSearch(); };
  $('mc-search-input').onkeydown = function (e) {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); at += e.key === 'ArrowDown' ? 1 : -1; paintSearch(); }
    if (e.key === 'Enter') { var r = found()[at]; if (r) { $('mc-search').close(); show(r.s); } }
  };
  // Typing a name opens the search, as TradingView does.
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') { openPop(false); openFibs(false); }
    if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === 'z' && !/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) { e.preventDefault(); if (e.shiftKey) step(redo, undo); else step(undo, redo); return; }
    if (e.ctrlKey || e.metaKey || e.altKey || $('mc-search').open || /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
    if (/^[a-z]$/i.test(e.key)) { e.preventDefault(); openSearch(e.key.toUpperCase()); }
  });

  // ── The clock that drives it ────────────────────────────────
  var pricesAt = 0;
  function pulse() {
    var gap = !(data && data.market_open) ? 30000 : fast ? 500 : 2000;
    if (document.hidden || Date.now() - pricesAt < gap) return;
    pricesAt = Date.now();
    fetchPrices();
  }
  function beat() {
    $('mc-clock').textContent = new Date().toLocaleTimeString('en-GB', { timeZone: 'Asia/Kolkata' }) + ' IST';
    if (document.hidden) return;
    var now = Date.now(), open = !!(data && data.market_open);
    if (!busy && now - loadedAt >= (open ? 20000 : 60000)) fetchChart(false);
    else if (open && data) _pfChartCanvasDraw();
  }

  $('mc-foot-note').textContent = 'Drag to move · scroll to zoom · double-click to reset · type a name to search';
  buildIndicators(); paintTfs(); paintWatch(); paintTools();
  setWatch(window.innerWidth > 860 && state.watch);
  keepDrawings.before = JSON.stringify(drawingsOf(state.symbol));
  keep();
  fetchChart(true);
  beat();
  setInterval(beat, 1000);
  setInterval(pulse, 250);
  document.addEventListener('visibilitychange', function () { beat(); pulse(); });
})();
