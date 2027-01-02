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
 * runs (engine/chart_stream.py; the NIFTY 50 are on it too), else every 2 seconds. That one is never a
 * request to Dhan for a quote. The US indices are Upstox's (us_indices.py). A
 * hidden tab asks for nothing.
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
  // From Upstox: Dhan's API has no US index (us_indices.py).
  var US = [{ s: 'S&P 500' }, { s: 'NASDAQ 100' }, { s: 'DOW JONES' }];
  // The index as it stands since 30-Sep-2026 (market_charts.py has the same list).
  var NIFTY50 = ('ADANIENT ADANIPORTS APOLLOHOSP ASIANPAINT AXISBANK BAJAJ-AUTO BAJAJFINSV BAJFINANCE BEL BHARTIARTL ' +
    'BSE CIPLA COALINDIA DRREDDY EICHERMOT ETERNAL GRASIM HCLTECH HDFCBANK HDFCLIFE HINDALCO HINDUNILVR ' +
    'ICICIBANK INDIGO INFY ITC JIOFIN JSWSTEEL KOTAKBANK LT M&M MARUTI MAXHEALTH NESTLEIND NTPC ONGC ' +
    'POWERGRID RELIANCE SBILIFE SBIN SHRIRAMFIN SUNPHARMA TATACONSUM TATASTEEL TCS TECHM TITAN TMPV TRENT ' +
    'ULTRACEMCO').split(' ').map(function (s) { return { s: s }; });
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
  var OPENING = { ib1: '1H IB', ib4: '4H IB' };
  // On "Auto" the levels are the day's up to 15 minutes, the week's above it,
  // the month's on D and the year's on W: the "Auto" of Phil's own script.
  var SPAN = { day: { note: 'Daily pivots', letter: 'D' }, week: { note: 'Weekly pivots', letter: 'W' }, month: { note: 'Monthly pivots', letter: 'M' }, quarter: { note: 'Quarterly pivots', letter: 'Q' }, year: { note: 'Yearly pivots', letter: 'Y' } };
  var LEVEL_SETS = ['cpr', 'pivots', 'mids', 'pd']; // these four share one period
  // Every line a study draws: [key, name, colour, width, dash, off at first]; a
  // colour of null is the candles' own. What the viewer changes is kept over these.
  var DASHES = [[], [6, 4], [2, 3]], DASH_NAMES = ['Solid', 'Dashed', 'Dotted'];
  var WIDTHS = [[1, 'Thin'], [1.6, 'Normal'], [2.4, 'Thick'], [3.6, 'Extra thick']];
  function rows(color, keys, width, dash) { return keys.map(function (k) { return [k, k, color, width, dash]; }); }
  var CHART = { id: 'chart', name: 'Chart settings' };
  var LOOKS = {
    // The chart itself. Phil, 2026-12-31: "remove the grid in the BG and I want
    // to add the session break with customizable settings of the chart".
    chart: [['session', 'Session breaks', '#7c8799', 1, 1], ['across', 'Grid across', '#7c8799', 1, 0, true], ['down_grid', 'Grid down', '#7c8799', 1, 0, true],
      ['up', 'Up candles', null], ['down', 'Down candles', null]],
    cpr: [['TC', 'TC', BLUE, 1.1], ['P', 'Pivot (P)', PIVOT, 1.1], ['BC', 'BC', BLUE, 1.1]],
    pivots: rows(RED, ['R1', 'R2', 'R3', 'R4', 'R5'], 1.1).concat(rows(GREEN, ['S1', 'S2', 'S3', 'S4', 'S5'], 1.1)),
    mids: rows(RED, ['R0.5', 'R1.5', 'R2.5', 'R3.5'], 0.9, 2).concat(rows(GREEN, ['S0.5', 'S1.5', 'S2.5', 'S3.5'], 0.9, 2)),
    pd: [['PDH', 'Previous high', GREY, 0.9, 2], ['PDL', 'Previous low', GREY, 0.9, 2]],
    ib1: [['high', 'High', '#64748b', 1.1, 1], ['low', 'Low', '#64748b', 1.1, 1]],
    ib4: [['high', 'High', '#7e57c2', 1.1, 1], ['low', 'Low', '#7e57c2', 1.1, 1]],
    cpr1: [['mid', 'CPR', '#0891b2', 1.8], ['r', 'R1 to R4', RED, 0.9], ['s', 'S1 to S4', GREEN, 0.9]],
    cpr4: [['mid', 'CPR', '#c026d3', 1.8], ['r', 'R1 to R4', RED, 0.9], ['s', 'S1 to S4', GREEN, 0.9]],
    st: [['up', 'Up trend', '#4caf50', 1.6], ['down', 'Down trend', '#ff5252', 1.6]],
    ema: [BLUE, '#f59e0b', '#ab47bc', '#0891b2'].map(function (c, i) { return [String(i), 'EMA ' + (i + 1), c, 1.4]; }),
    sma: [ORANGE, '#ec4899', '#65a30d', '#6366f1'].map(function (c, i) { return [String(i), 'SMA ' + (i + 1), c, 1.4]; }),
    bb: [['upper', 'Upper', '#26a69a', 1.3], ['middle', 'Middle', '#26a69a', 1, 1], ['lower', 'Lower', '#26a69a', 1.3]],
    vwap: [['line', 'VWAP', '#ab47bc', 1.6]],
    orb: [['high', 'High', '#d97706', 1.5], ['low', 'Low', '#d97706', 1.5]],
    vol: [['up', 'Up candle', null], ['down', 'Down candle', null]],
    rsi: [['line', 'RSI', '#7e57c2', 1.5]],
    macd: [['line', 'MACD', BLUE, 1.5], ['signal', 'Signal', ORANGE, 1.5], ['up', 'Bars above 0', null], ['down', 'Bars below 0', null]],
    srsi: [['k', 'K', BLUE, 1.5], ['d', 'D', ORANGE, 1.5]],
    adx: [['adx', 'ADX', '#e11d48', 1.5], ['plus', '+DI', GREEN, 1.5], ['minus', '\u2212DI', '#fb923c', 1.5]],
    atr: [['line', 'ATR', '#b45309', 1.5]]
  };
  // What a pane under the chart holds: the study's lines, its fixed scale (or
  // null to fit what is on screen) and its guide lines.
  var PANES = {
    vol: { bars: 'v', floor: 0 },
    rsi: { lines: ['line'], scale: [0, 100], guides: [70, 50, 30] },
    macd: { bars: 'histogram', lines: ['line', 'signal'], guides: [0] },
    srsi: { lines: ['k', 'd'], scale: [0, 100], guides: [80, 50, 20] },
    adx: { lines: ['adx', 'plus', 'minus'], floor: 0, guides: [25] },
    atr: { lines: ['line'] }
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
  ['cpr', 'pd', 'pivots', 'mids'].forEach(function (group) { LOOKS[group].forEach(function (row) { LEVELS.push({ k: row[0], group: group }); }); });

  // ── What the viewer chose, kept in this browser ─────────────
  function load(key, fallback) {
    try { var v = JSON.parse(localStorage.getItem(key)); return v == null ? fallback : v; } catch (e) { return fallback; }
  }
  function save(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* private window */ } }

  var kept = load('pf-charts', {});
  var DEFAULTS = {
    list: { ema: [20], sma: [50] }, set: { bb: [20, 2], orb: [15], rsi: [14], macd: [12, 26, 9], srsi: [14], adx: [14], atr: [14] },
    piv: { span: 'auto', back: 15, next: true, names: true, prices: true }, stPeriod: 10, stMult: 3, stTags: true
  };
  function copy(x) { return JSON.parse(JSON.stringify(x)); }
  var state = {
    symbol: String(kept.symbol || 'NIFTY'), tf: TFS.indexOf(kept.tf) >= 0 ? kept.tf : '5m',
    on: Object.assign({ cpr: true, pivots: true, mids: true, pd: true, ib1: true, ema: true, st: true }, kept.on),
    list: Object.assign(copy(DEFAULTS.list), Number(kept.ema) ? { ema: [Number(kept.ema)] } : null, kept.list),
    set: Object.assign(copy(DEFAULTS.set), kept.set),
    // style: {study: {line: {color, width, dash, show}}}, only what was changed; hide: {study: [timeframes]}.
    style: Object.assign({}, kept.style), hide: Object.assign({}, kept.hide), piv: Object.assign(copy(DEFAULTS.piv), kept.piv), stTags: kept.stTags !== false,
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

  // Is it on, and not hidden on this timeframe?
  function shown(id) { return !!state.on[id] && (state.hide[id] || []).indexOf(state.tf) < 0; }
  function look(id, k) {
    var base = LOOKS[id].find(function (row) { return row[0] === k; }), own = (state.style[id] || {})[k] || {};
    return { color: own.color || base[2], width: own.width || base[3], dash: DASHES[own.dash != null ? own.dash : base[4] || 0], show: own.show != null ? own.show : !base[5] };
  }
  function nextOf(d) { return state.piv.next ? d.next_session : null; }
  function candleInk(up) { var PAL = _pfChartPalette(); return look('chart', up ? 'up' : 'down').color || (up ? PAL.up : PAL.down); }
  function barInk(id, up) { var l = look(id, up ? 'up' : 'down'); return l.show ? l.color || candleInk(up) : null; }
  function studyOf(id) { return id === 'chart' ? CHART : STUDIES.find(function (s) { return s.id === id; }); }
  function studyId(id) { var s = STUDIES.find(function (x) { return x.id === id; }); return [s.key].concat(state.set[id] || []).join('_'); }
  function studyIds() {
    var out = [];
    ['ema', 'sma'].forEach(function (id) { if (shown(id)) state.list[id].forEach(function (n) { out.push(id.toUpperCase() + '_' + n); }); });
    STUDIES.forEach(function (s) { if (s.key && shown(s.id)) out.push(studyId(s.id)); });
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
        symbol: state.symbol, timeframe: state.tf, studies: studyIds().join(','), cpr: STUDIES.filter(function (s) { return s.cpr && shown(s.id); }).map(function (s) { return s.cpr; }).join(','), pivots: state.piv.span, pivots_back: state.piv.back, st_period: state.stPeriod, st_multiplier: state.stMult
      }), { credentials: 'same-origin', cache: 'no-store' });
      var got = await res.json().catch(function () { return {}; });
      if (mine !== request) return;
      if (res.status === 401) { location.href = '/app'; return; }
      if (!res.ok || got.status !== 'ok') throw new Error((got.error && got.error.detail) || (typeof got.detail === 'string' && got.detail) || 'The chart did not load.');
      message('');
      if (!(quotes[got.symbol] || {}).held) quotes[got.symbol] = { price: got.price, change: got.change, pct: got.pct };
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
    var narrow = window.innerWidth <= 860, next = nextOf(d);
    d.overlays = [];
    (d.sessions || []).concat(next ? [next] : []).forEach(function (s) {
      LEVELS.forEach(function (lv) {
        var l = look(lv.group, lv.k);
        if (!shown(lv.group) || !l.show || s.levels[lv.k] == null) return;
        d.overlays.push({
          color: l.color, dash: l.dash, width: l.width, opacity: lv.group === 'mids' ? 0.6 : 0.85,
          points: [{ t: s.start, price: s.levels[lv.k] }, { t: s.end, price: s.levels[lv.k] }]
        });
      });
    });
    function level(l, opacity, s, price) {
      if (l.show) d.overlays.push({ color: l.color, width: l.width, dash: l.dash, opacity: opacity, points: [{ t: s.start, price: price }, { t: s.end, price: price }] });
    }
    (d.openings || []).forEach(function (s) {
      if (shown(s.id)) ['high', 'low'].forEach(function (k) { level(look(s.id, k), 0.9, s, s[k]); });
    });
    STUDIES.forEach(function (s) {
      if (s.cpr && shown(s.id)) ((d.extra_cpr || {})[s.cpr] || []).forEach(function (part) {
        Object.keys(part.levels).forEach(function (k) {
          var middle = k === 'P' || k === 'TC' || k === 'BC';
          level(look(s.id, middle ? 'mid' : k[0] === 'R' ? 'r' : 's'), middle ? 0.8 : 0.5, part, part.levels[k]);
        });
      });
    });
    var was = data;
    data = d; // values() reads the payload being dressed
    function curve(list, l, daily) {
      if (!l.show) return;
      // A day's own line (VWAP, the opening range) stops at its last bar.
      var run = [], day = null;
      function flush() { if (run.length > 1) d.overlays.push({ color: l.color, width: l.width, dash: l.dash, points: run }); run = []; }
      list.forEach(function (v, i) {
        var t = d.candles[i] && d.candles[i].t, on = daily && t != null ? pfChartIstDay(t, d.session) : 0;
        if (v == null || t == null || on !== day) flush();
        day = on;
        if (v != null && t != null) run.push({ t: t, price: v });
      });
      flush();
    }
    ['ema', 'sma'].forEach(function (id) {
      if (shown(id)) state.list[id].forEach(function (n, i) { curve(values(id.toUpperCase() + '_' + n, 'line'), look(id, String(i))); });
    });
    if (shown('bb')) ['upper', 'middle', 'lower'].forEach(function (k) { curve(values(studyId('bb'), k), look('bb', k)); });
    if (shown('vwap')) curve(values('VWAP', 'line'), look('vwap', 'line'), true);
    if (shown('orb')) ['high', 'low'].forEach(function (k) { curve(values(studyId('orb'), k), look('orb', k), true); });
    d.panes = STUDIES.filter(function (s) { return s.pane && shown(s.id) && (s.id !== 'vol' || d.candles.some(function (b) { return b.v; })); }).map(function (s) {
      var id = s.key ? studyId(s.id) : 'v';
      return { id: s.id, name: s.key ? s.name.split(',')[0] + ' ' + (state.set[s.id] || []).join(', ') : s.name, values: s.key ? (d.studies || {})[id] || {} : { v: d.candles.map(function (b) { return b.v == null ? null : b.v; }) } };
    });
    data = was;
    d.rsiPaneH = state.paneShare * d.panes.length;
    d.onRsiResize = function (h) { state.paneShare = h / Math.max(d.panes.length, 1); keep(); };
    d.drawPanes = drawPanes; d.paneLabel = paneLabel;
    d.indicators = shown('st') && Array.isArray(d.supertrend) && d.supertrend.length ? { supertrend: d.supertrend, atr_period: state.stPeriod, multiplier: state.stMult, up: look('st', 'up'), down: look('st', 'down') } : null;
    if (next) { d.future_bars = next.future_bars; d.future_gap = next.future_gap; d.future_t0 = next.future_t0; }
    else { d.future_bars = 6; delete d.future_gap; delete d.future_t0; }
    d.candle_colors = { up: candleInk(true), down: candleInk(false) };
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
    if (pfChartIstDay(data.last_day || last.t, data.session) !== pfChartIstDay(now, data.session)) return false;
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
    var across = look('chart', 'across'), down = look('chart', 'down_grid'), session = look('chart', 'session'), breaks = 0, grid = 0;
    function rule(l, faint, x1, y1, x2, y2) {
      ctx.save();
      ctx.strokeStyle = l.color; ctx.lineWidth = l.width; ctx.setLineDash(l.dash); ctx.globalAlpha = faint;
      ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      ctx.restore();
    }
    ctx.save();
    for (var price = Math.ceil(v.pMin / step) * step; price <= v.pMax; price += step) {
      var y = p.yOf(price);
      if (across.show) { rule(across, 0.3, p.padL, y, right, y); grid++; }
      text(ctx, price.toLocaleString('en-IN', { minimumFractionDigits: digits, maximumFractionDigits: 2 }), right + 8, y, PAL.axis);
      count++;
    }
    // Days first (months on a daily chart), then round clock times in the room left.
    var from = Math.max(1, Math.ceil(v.tMin)), to = Math.min(bars.length - 1, Math.floor(v.tMax)), daily = byDay(data.timeframe), used = [];
    function tick(i, label, strong, room) {
      var x = p.xOf(bars[i].t);
      if (x < p.padL + 18 || x > right - 18 || used.some(function (u) { return Math.abs(u - x) < room; })) return;
      used.push(x);
      if (down.show) { rule(down, 0.3, x, p.padT, x, floor); grid++; }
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
    // Where one day ends and the next begins, halfway between their bars. Zoomed
    // so far out that they would run together, some are left out.
    if (!daily && session.show) {
      var seen = -Infinity, half = (p.xOf(bars[1 % bars.length].t) - p.xOf(bars[0].t)) / 2;
      var day = function (x) { if (x < p.padL + 1 || x > right - 1 || x - seen < 8) return; seen = x; breaks++; rule(session, 0.75, x, p.padT, x, floor); };
      for (i = from; i <= Math.min(bars.length - 1, to + 1); i++) if (pfChartIstDay(bars[i].t, data.session) !== pfChartIstDay(bars[i - 1].t, data.session)) day(p.xOf(bars[i].t) - half);
      if (nextOf(data)) day(p.xOf(nextOf(data).start) - half);
    }
    c.marketAxes = { breaks: breaks, grid: grid }; // read by the browser test
    ctx.lineWidth = 1; ctx.strokeStyle = PAL.grid;
    ctx.beginPath(); ctx.moveTo(right + 0.5, 0); ctx.lineTo(right + 0.5, floor); ctx.lineTo(p.padL, floor + 0.5); ctx.stroke();
    ctx.restore();
    return count;
  }

  // White words, or dark ones on a colour too light to carry white.
  function inkOn(fill) {
    var n = parseInt(String(fill).slice(1), 16);
    return ((n >> 16) * 0.299 + (n >> 8 & 255) * 0.587 + (n & 255) * 0.114) / 255 > 0.68 ? '#131722' : '#ffffff';
  }
  // The lines' own light shades are too light behind white words.
  var DEEP = { '#7c8799': '#4b5563', '#4caf50': '#2e8b3d', '#ff5252': '#e0313f' };
  function deep(color) { return DEEP[color] || color; }
  function tagBox(ctx, x, y, str, fill, width) {
    ctx.fillStyle = fill; ctx.fillRect(x, y - 7.5, width, 15);
    text(ctx, str, x + 5, y + 0.5, inkOn(fill), 'left', '600 10px "JetBrains Mono", monospace');
  }

  function levelName(k) { var span = data && SPAN[data.pivot_span]; return span && k.slice(0, 2) === 'PD' ? 'P' + span.letter + k[2] : k; }
  function drawTags(p, c) {
    if (!data) return;
    var ctx = c.ctx, right = p.padL + p.plotW, bars = data.candles, last = bars[bars.length - 1], PAL = _pfChartPalette();
    var all = (data.sessions || []).concat(nextOf(data) ? [nextOf(data)] : []), newest = all[all.length - 1];
    ctx.save();
    ctx.beginPath(); ctx.rect(p.padL, p.padT, p.plotW, p.plotH); ctx.clip();
    // Each day's level names, at the start of its lines.
    if (state.piv.names) all.forEach(function (s) {
      var x0 = p.xOf(s.start), x1 = p.xOf(s.end);
      if (x1 < p.padL + 30 || x0 > right || x1 - x0 < 90) return;
      var taken = [];
      LEVELS.forEach(function (lv) {
        var price = s.levels[lv.k], l = look(lv.group, lv.k);
        if (!shown(lv.group) || !l.show || price == null || !p.inPrice(price)) return;
        var y = p.yOf(price) - 7;
        if (taken.some(function (t) { return Math.abs(t - y) < 11; })) return;
        taken.push(y);
        text(ctx, levelName(lv.k), Math.max(x0, p.padL) + 4, y, l.color, 'left', '10px "JetBrains Mono", monospace');
      });
    });
    function named(words, color, s, price) {
      var x0 = p.xOf(s.start), x1 = p.xOf(s.end);
      if (x1 < p.padL + 30 || x0 > right || x1 - x0 < 60 || !p.inPrice(price)) return;
      text(ctx, words, Math.min(x1, right) - 4, p.yOf(price) - 7, color, 'right', '10px "JetBrains Mono", monospace');
    }
    (data.openings || []).forEach(function (s) {
      if (shown(s.id)) ['high', 'low'].forEach(function (k) { var l = look(s.id, k); if (l.show) named(OPENING[s.id] + k[0].toUpperCase(), l.color, s, s[k]); });
    });
    STUDIES.forEach(function (s) {
      if (s.cpr && shown(s.id) && look(s.id, 'mid').show) ((data.extra_cpr || {})[s.cpr] || []).forEach(function (part) { named(s.cpr / 60 + 'H CPR', look(s.id, 'mid').color, part, Math.max(part.levels.TC, part.levels.P)); });
    });
    if (shown('st') && state.stTags) (data.flips || []).forEach(function (f) {
      var x = p.xOf(f.t), bar = _pfChartCanvasBarAt(c, f.t);
      if (!bar || x < p.padL - 20 || x > right + 20) return;
      var buy = f.side === 'buy', tip = buy ? Math.max(p.yOf(bar.l), p.yOf(f.price)) + 3 : Math.min(p.yOf(bar.h), p.yOf(f.price)) - 3;
      var dir = buy ? 1 : -1, mid = tip + dir * 13;
      var fill = deep(look('st', buy ? 'up' : 'down').color);
      ctx.fillStyle = fill;
      ctx.beginPath(); ctx.moveTo(x, tip); ctx.lineTo(x - 5, tip + dir * 6); ctx.lineTo(x + 5, tip + dir * 6); ctx.fill();
      ctx.beginPath(); ctx.roundRect(x - 15, mid - 8, 30, 16, 3); ctx.fill();
      text(ctx, buy ? 'Buy' : 'Sell', x, mid + 0.5, inkOn(fill), 'center', '600 11px Outfit, sans-serif');
    });
    // The last price, across to its tag.
    var lastY = p.yOf(last.c), color = candleInk(last.c >= last.o);
    ctx.strokeStyle = color; ctx.setLineDash([1, 3]); ctx.beginPath(); ctx.moveTo(p.padL, lastY); ctx.lineTo(right, lastY); ctx.stroke();
    ctx.restore();

    ctx.save();
    ctx.beginPath(); ctx.rect(right, 0, c.w - right, p.padT + p.plotH); ctx.clip();
    var width = c.w - right - 2, tags = [];
    function add(name, price, fill) { if (price != null && p.inPrice(price)) tags.push({ y: p.yOf(price), str: (name ? name + ' ' : '') + money(price), fill: fill }); }
    if (newest && state.piv.prices) LEVELS.forEach(function (lv) { var l = look(lv.group, lv.k); if (shown(lv.group) && l.show && lv.group !== 'mids') add(levelName(lv.k), newest.levels[lv.k], deep(l.color)); });
    ['ema', 'sma'].forEach(function (id) {
      if (shown(id)) state.list[id].forEach(function (n, i) { if (look(id, String(i)).show) add(id.toUpperCase() + (state.list[id].length > 1 ? n : ''), latestOf(values(id.toUpperCase() + '_' + n, 'line')), look(id, String(i)).color); });
    });
    function own(id, k, name, price) { var l = look(id, k); if (shown(id) && l.show) add(name, price, deep(l.color)); }
    own('vwap', 'line', 'VWAP', latestOf(values('VWAP', 'line')));
    own('orb', 'high', 'ORH', latestOf(values(studyId('orb'), 'high'))); own('orb', 'low', 'ORL', latestOf(values(studyId('orb'), 'low')));
    (data.drawings || []).forEach(function (dr) { if (dr.kind === 'hline') add('', dr.a.price, dr.color || BLUE); });
    if (data.supertrend.length) { var st = data.supertrend[data.supertrend.length - 1]; own('st', st.d > 0 ? 'up' : 'down', 'ST', st.v); }
    // The price tag holds its place; the rest make room above and below it, and
    // the furthest go without one when the column is full.
    var left = '', win = data.market_open && !byDay(data.timeframe) && pfChartBarWindow(Date.now() / 1000, TF_SEC[data.timeframe], data.session);
    if (win && pfChartIstDay(last.t, data.session) === win.day) left = _pfChartCanvasCountdownText(win.close - Date.now() / 1000);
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
    (spec.lines || []).filter(function (k) { return look(pane.id, k).show; }).concat(spec.bars || []).forEach(function (key) {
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
        var inks = [barInk(pane.id, true), barInk(pane.id, false)];
        ctx.globalAlpha = 0.6;
        list.forEach(function (v, k) {
          if (v == null || !bars[k]) return;
          var x = p.xOf(bars[k].t); if (x < p.padL - wide || x > right + wide) return;
          var fill = inks[(pane.id === 'vol' ? bars[k].c >= bars[k].o : v >= 0) ? 0 : 1]; if (!fill) return;
          ctx.fillStyle = fill;
          var top = y(Math.max(v, 0)), foot = y(Math.max(Math.min(v, 0), s.lo));
          ctx.fillRect(x - wide / 2, top, wide, Math.max(1, foot - top)); drawn++;
        });
        ctx.globalAlpha = 1;
      }
      (spec.lines || []).forEach(function (line) {
        var l = look(pane.id, line);
        if (!l.show) return;
        ctx.strokeStyle = l.color; ctx.lineWidth = l.width; ctx.setLineDash(l.dash); ctx.lineJoin = 'round'; ctx.beginPath();
        var on = false;
        (pane.values[line] || []).forEach(function (v, k) {
          if (v == null || !bars[k]) { on = false; return; }
          var x = p.xOf(bars[k].t);
          if (on) ctx.lineTo(x, y(v)); else ctx.moveTo(x, y(v));
          on = true; drawn++;
        });
        ctx.stroke();
      });
      ctx.restore();
      // Its scale, then the newest value over it.
      var key = spec.lines ? spec.lines[0] : spec.bars, last = latestOf(pane.values[key] || []), ink = spec.lines ? look(pane.id, key).color : '#26a69a', at = last == null ? null : Math.max(b.top + 8, Math.min(b.top + b.h - 8, y(last)));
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
      line.append(el('b'), el('span'), gear(pane.id), off); box.append(line);
    });
    paintPaneNames();
  }
  function paintPaneNames() {
    if (!data) return;
    var i = hover != null && data.candles[hover] ? hover : null;
    $('mc-panes').querySelectorAll('.mc-pane-name').forEach(function (line) {
      var pane = data.panes.find(function (x) { return x.id === line.dataset.pane; });
      if (!pane) return;
      var spec = PANES[pane.id], keys = (spec.lines || []).concat(spec.bars || []), any = false;
      line.children[0].textContent = pane.name;
      line.children[1].replaceChildren.apply(line.children[1], keys.map(function (k) {
        var list = pane.values[k] || [], v = i == null ? latestOf(list) : list[i], bit = el('span', '', v == null ? '' : short(v, pane.id) + ' ');
        if (list.some(function (x) { return x; })) any = true;
        bit.style.color = k === spec.bars ? '' : look(pane.id, k).color; return bit;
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
    // Each name opens its own settings.
    function word(id, name, words) {
      var bit = el('button'); bit.type = 'button'; bit.dataset.gear = id; bit.title = 'Settings';
      bit.append(el('i', '', name), words); studies.append(bit, ' ');
    }
    function study(id, name) {
      var nums = [].slice.call(arguments, 2).filter(function (v) { return v != null; });
      if (nums.length) word(id, name, ' ' + nums.map(money).join(' '));
    }
    function note(id, words) { word(id, words, ''); }
    var at = function (list) { return (list || []).find(function (pt) { return pt.t === bar.t; }) || {}; };
    // A bar the server has not numbered yet (the one just opened) reads the last it has.
    function seen(id, line) { var list = values(id, line); return i < list.length ? list[i] : latestOf(list); }
    var levels = LEVEL_SETS.filter(shown)[0], want = state.piv.span;
    if (SPAN[data.pivot_span] && levels) note(levels, SPAN[data.pivot_span].note + (want !== 'auto' && want !== data.pivot_span ? ' (' + SPAN[want].note.split(' ')[0].toLowerCase() + ' not on this chart)' : ''));
    ['ema', 'sma'].forEach(function (id) { if (shown(id)) state.list[id].forEach(function (n) { study(id, id.toUpperCase() + ' ' + n, seen(id.toUpperCase() + '_' + n, 'line')); }); });
    if (shown('st')) study('st', 'ST ' + state.stPeriod + ',' + state.stMult, at(data.supertrend).v);
    if (shown('bb')) { study('bb', 'BB ' + state.set.bb.join(','), seen(studyId('bb'), 'upper'), seen(studyId('bb'), 'middle'), seen(studyId('bb'), 'lower')); }
    if (shown('vwap')) { if (latestOf(values('VWAP', 'line')) != null) study('vwap', 'VWAP', seen('VWAP', 'line')); else note('vwap', byDay(data.timeframe) ? 'VWAP: not on this timeframe' : 'VWAP: no volume'); }
    if (shown('orb')) { if (latestOf(values(studyId('orb'), 'high')) != null) { study('orb', 'ORB ' + state.set.orb[0] + 'm', seen(studyId('orb'), 'high'), seen(studyId('orb'), 'low')); } else note('orb', 'ORB ' + state.set.orb[0] + 'm: not on this timeframe'); }
    if (shown('vol') && !data.candles.some(function (b) { return b.v; })) note('vol', 'Volume: none here');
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
    list.append(el('div', 'mc-group', 'US INDICES'));
    US.forEach(function (it) { list.append(row(it)); });
    list.append(el('div', 'mc-group', 'COMMODITIES'));
    MCX.forEach(function (it) { list.append(row(it)); });
    list.append(el('div', 'mc-group', 'MY STOCKS'));
    if (!state.mine.length) list.append(el('div', 'mc-hint', 'Press + to add a stock.'));
    state.mine.forEach(function (s) { list.append(row({ s: s }, true)); });
    list.append(el('div', 'mc-group', 'NIFTY 50'));
    NIFTY50.forEach(function (it) { list.append(row(it)); });
    list.scrollTop = top;
    if (focus) { var back = Array.from(list.querySelectorAll('[data-symbol]')).find(function (b) { return b.dataset.symbol === focus; }); if (back) back.focus({ preventScroll: true }); }
  }
  function show(symbol, tf) {
    if (tf) state.tf = tf;
    if (symbol) state.symbol = symbol;
    keepDrawings.before = JSON.stringify(drawingsOf(state.symbol));
    keep(); paintTfs(); paintIndicators(); paintWatch(); fetchChart(true);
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
  // The US rows, and the NIFTY 50's closes while NSE is shut. The server asks for
  // them when a page does, so its first answers may be part of the list: `more`
  // says the rest is coming, and the page comes back sooner than it would.
  var more = true;
  function takeHeld(list, got) {
    var any = false;
    list.forEach(function (it) {
      var q = (got || {})[it.s], was = quotes[it.s];
      if (was && was.live) return; // streamed: the newer one
      if (q && !(was && was.price === q.price && was.change === q.change)) { quotes[it.s] = { price: q.price, change: q.change, pct: q.pct, held: true }; any = true; }
      else if (!q && was && was.held) { delete quotes[it.s]; any = true; }
    });
    return any;
  }
  function fresh(s) { return !!(quotes[s] && quotes[s].live && Date.now() - quotes[s].live.at < 10000); }
  var fast = false, asking = false;
  async function fetchPrices() {
    if (asking) return; // a slow answer is waited for, not piled on
    asking = true;
    try {
      var got = await (await fetch('/api/market-charts/prices', { cache: 'no-store' })).json(), any = takeTicker(got.ticker), moved = false;
      fast = !!got.fast; more = !!got.more;
      // A stream that stopped: a blank row, not the last price for ever.
      Object.keys(quotes).forEach(function (s) {
        if (quotes[s].live && !fresh(s) && !(data && s === data.symbol)) { delete quotes[s]; any = true; }
      });
      any = takeHeld(US, got.us) || any; any = takeHeld(NIFTY50, got.shut) || any;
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
      .concat(US.map(function (i) { return { s: i.s, kind: 'US index' }; }), MCX.map(function (i) { return { s: i.s, kind: 'MCX' }; }), stocks.map(function (s) { return { s: s, kind: 'Stock' }; }));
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
  function gear(id) {
    var b = el('button', 'mc-gear'), name = studyOf(id).name;
    b.type = 'button'; b.dataset.gear = id; b.title = 'Settings'; b.setAttribute('aria-label', name + ' settings');
    b.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M4 7h9M19 7h1M4 17h1M11 17h9"/><circle cx="16" cy="7" r="2.6"/><circle cx="8" cy="17" r="2.6"/></svg>';
    return b;
  }
  function buildIndicators() {
    var box = $('mc-ind');
    function heading(words) { box.append(el('div', 'mc-pop-head', words)); }
    var chart = el('button', 'mc-pop-chart', CHART.name); chart.type = 'button'; chart.dataset.gear = 'chart'; box.append(chart);
    heading('On the chart');
    STUDIES.forEach(function (s) {
      if (s.id === 'vol') heading('Under the chart');
      var row = el('div', 'mc-pop-row'), label = el('label'), tick = el('input'), sw = el('span', 'mc-swatch'), hint = el('small');
      tick.type = 'checkbox'; tick.dataset.study = s.id;
      tick.onchange = function () { turn(s.id, tick.checked); };
      label.append(tick, sw, document.createTextNode(s.name), hint); row.append(label, gear(s.id)); box.append(row);
    });
    paintIndicators();
  }
  function paintIndicators() {
    STUDIES.forEach(function (s) {
      var tick = document.querySelector('[data-study="' + s.id + '"]'), label = tick.parentNode;
      tick.checked = !!state.on[s.id];
      label.children[1].style.background = look(s.id, LOOKS[s.id][0][0]).color || s.color;
      label.children[2].textContent = state.on[s.id] && !shown(s.id) ? 'hidden on ' + tfName(state.tf) : s.hint || '';
    });
  }

  // ── One indicator's settings: Inputs, Style, Visibility ─────
  // As TradingView has them. A change shows on the chart at once; Cancel, Esc
  // and × put back what was there, OK and a click outside keep it.
  var SET_KEYS = ['on', 'list', 'set', 'style', 'hide', 'piv', 'stPeriod', 'stMult', 'stTags'];
  var editing = null; // { id, tab, before }
  function tfName(tf) { return tf === '1d' ? 'D' : tf === '1w' ? 'W' : tf; }
  function settingsNow() { var out = {}; SET_KEYS.forEach(function (k) { out[k] = state[k]; }); return JSON.stringify(out); }
  function restyled() { keep(); paintIndicators(); redress(); }
  function renumbered() { keep(); paintIndicators(); redress(); fetchChart(false); }
  function hasInputs(s) { return !!(s.list || s.id === 'st' || (s.set && s.set.length) || LEVEL_SETS.indexOf(s.id) >= 0); }
  function openSettings(id) {
    var s = studyOf(id);
    openPop(false);
    editing = { id: id, tab: hasInputs(s) ? 'Inputs' : 'Style', before: settingsNow() };
    if (s !== CHART && !state.on[id]) turn(id, true); // settings for something on the chart
    paintSettings();
    if (!$('mc-settings').open) $('mc-settings').showModal();
  }
  function closeSettings(keepThem) {
    var was = editing;
    editing = null;
    if ($('mc-settings').open) $('mc-settings').close();
    if (!was || keepThem || was.before === settingsNow()) return;
    Object.assign(state, JSON.parse(was.before));
    if (_pfChartCanvas) _pfChartCanvas.rsiPaneH = 0;
    renumbered();
  }
  function resetSettings() {
    var id = editing.id;
    delete state.style[id]; delete state.hide[id];
    if (DEFAULTS.list[id]) state.list[id] = copy(DEFAULTS.list[id]);
    if (DEFAULTS.set[id]) state.set[id] = copy(DEFAULTS.set[id]);
    if (LEVEL_SETS.indexOf(id) >= 0) state.piv = copy(DEFAULTS.piv);
    if (id === 'st') ['stPeriod', 'stMult', 'stTags'].forEach(function (k) { state[k] = DEFAULTS[k]; });
    paintSettings(); renumbered();
  }
  function paintSettings() {
    var s = studyOf(editing.id), body = $('mc-settings-body');
    $('mc-settings-name').textContent = s.name;
    $('mc-settings-tabs').replaceChildren.apply($('mc-settings-tabs'), (s === CHART ? [] : (hasInputs(s) ? ['Inputs'] : []).concat('Style', 'Visibility')).map(function (name) {
      var b = el('button', '', name); b.type = 'button'; b.setAttribute('role', 'tab'); b.setAttribute('aria-selected', String(name === editing.tab));
      b.onclick = function () { editing.tab = name; paintSettings(); };
      return b;
    }));
    $('mc-settings-tabs').hidden = s === CHART;
    body.replaceChildren(); body.setAttribute('aria-label', editing.tab); body.scrollTop = 0;
    function field(name, control) { var line = el('label', 'mc-field'); line.append(el('span', '', name), control); control.setAttribute('aria-label', name); body.append(line); }
    // A number that answers for itself: out of range, it goes back.
    function number(name, min, max, stepBy, get, set, mayBeEmpty) {
      var i = el('input'); i.type = 'number'; i.min = min; i.max = max; i.step = stepBy; i.value = get();
      i.onchange = function () {
        var v = Number(i.value), empty = !i.value && !i.validity.badInput;
        if (stepBy === 1) v = Math.round(v);
        if (!(empty ? mayBeEmpty : v >= min && v <= max) || set(empty ? null : v) === false) { i.value = get(); return; }
        i.value = get(); renumbered();
      };
      field(name, i);
    }
    function pick(name, options, value, set) {
      var list = el('select');
      options.forEach(function (o) { var one = el('option', '', o[1]); one.value = o[0]; one.selected = String(o[0]) === String(value); list.append(one); });
      list.onchange = function () { set(list.value); };
      list.setAttribute('aria-label', name);
      return list;
    }
    function tick(name, on, set) {
      var line = el('label', 'mc-tick'), i = el('input'); i.type = 'checkbox'; i.checked = on; i.onchange = function () { set(i.checked); };
      line.append(i, el('span', '', name)); return line;
    }
    if (editing.tab === 'Inputs') inputs(); else if (editing.tab === 'Style') styles(); else times();

    function inputs() {
      if (s.list) for (var n = 0; n < 4; n++) (function (at) {
        number(s.name + ' ' + (at + 1) + ' length', 2, 200, 1, function () { return state.list[s.id][at] || ''; }, function (v) {
          var next = state.list[s.id].slice();
          if (v == null) next.splice(at, 1); else next[Math.min(at, next.length)] = v;
          next = next.filter(function (x, i) { return next.indexOf(x) === i; });
          if (!next.length) return false;
          state.list[s.id] = next;
          body.querySelectorAll('input[type="number"]').forEach(function (x, i) { x.value = next[i] || ''; }); // no gaps
        }, true);
      })(n);
      if (s.list) body.append(el('p', 'mc-help', 'Leave a box empty for no line.'));
      (s.set || []).forEach(function (part, i) {
        number(part[0], part[1], part[2], part[3], function () { return state.set[s.id][i]; }, function (v) {
          var next = state.set[s.id].slice(); next[i] = v;
          if (s.id === 'macd' && next[0] >= next[1]) return false;
          state.set[s.id] = next;
        });
      });
      if (s.id === 'st') {
        number('ATR period', 2, 100, 1, function () { return state.stPeriod; }, function (v) { state.stPeriod = v; });
        number('Multiplier', 0.5, 10, 0.1, function () { return state.stMult; }, function (v) { state.stMult = v; });
        body.append(tick('Buy and Sell tags', state.stTags, function (on) { state.stTags = on; restyled(); }));
      }
      if (LEVEL_SETS.indexOf(s.id) < 0) return;
      field('Pivots timeframe', pick('Pivots timeframe', [['auto', 'Auto'], ['day', 'Daily'], ['week', 'Weekly'], ['month', 'Monthly'], ['quarter', 'Quarterly'], ['year', 'Yearly']], state.piv.span, function (v) { state.piv.span = v; renumbered(); }));
      body.append(el('p', 'mc-help', 'Auto changes with the chart: daily up to 15m, weekly on 30m and 1h, monthly on D, yearly on W.'));
      number('Number of pivots back', 1, 60, 1, function () { return state.piv.back; }, function (v) { state.piv.back = v; });
      [['next', 'Next session\'s levels, after the close'], ['names', 'Names on the lines'], ['prices', 'Prices on the scale']].forEach(function (x) {
        body.append(tick(x[1], state.piv[x[0]], function (on) { state.piv[x[0]] = on; restyled(); }));
      });
      body.append(el('p', 'mc-help', 'CPR, pivots, half levels and previous high and low share these inputs.'));
    }

    function styles() {
      LOOKS[s.id].forEach(function (row) {
        var k = row[0], line = el('div', 'mc-look'), l = look(s.id, k), ink = el('input'), name = row[1];
        if (s.list) { if (state.list[s.id][k] == null) return; name = s.name + ' ' + state.list[s.id][k]; }
        function change(what, value) {
          var mine = state.style[s.id] = state.style[s.id] || {};
          (mine[k] = mine[k] || {})[what] = value; restyled();
        }
        ink.type = 'color'; ink.value = l.color || _pfChartPalette()[k]; ink.setAttribute('aria-label', name + ' colour');
        ink.oninput = function () { change('color', ink.value); };
        var on = tick(name, l.show, function (v) { change('show', v); });
        on.className = '';
        if (s === CHART && !row[3]) on = el('span', 'mc-look-name', name); // a candle has a colour, never an off
        line.append(on, ink);
        if (row[3]) {
          var near = WIDTHS.reduce(function (a, b) { return Math.abs(b[0] - l.width) < Math.abs(a[0] - l.width) ? b : a; })[0];
          line.append(pick(name + ' width', WIDTHS, near, function (v) { change('width', Number(v)); }),
            pick(name + ' line', DASH_NAMES.map(function (d, i) { return [i, d]; }), DASHES.indexOf(l.dash), function (v) { change('dash', Number(v)); }));
        }
        body.append(line);
      });
      if (s === CHART) body.append(el('p', 'mc-help', 'Session breaks mark where each day starts, on 1m to 1h charts.'));
    }

    function times() {
      body.append(el('p', 'mc-help', 'Show it on these timeframes.'));
      TFS.forEach(function (tf) {
        body.append(tick(tfName(tf), (state.hide[s.id] || []).indexOf(tf) < 0, function (on) {
          state.hide[s.id] = (state.hide[s.id] || []).filter(function (x) { return x !== tf; }).concat(on ? [] : [tf]);
          if (_pfChartCanvas) _pfChartCanvas.rsiPaneH = 0;
          renumbered();
        }));
      });
    }
  }
  $('mc-settings-ok').onclick = function () { closeSettings(true); };
  $('mc-settings-x').onclick = $('mc-settings-cancel').onclick = function () { closeSettings(false); };
  $('mc-settings-defaults').onclick = resetSettings;
  $('mc-settings').addEventListener('cancel', function (e) { e.preventDefault(); closeSettings(false); });
  $('mc-settings').addEventListener('pointerdown', function (e) { if (e.target === $('mc-settings')) closeSettings(true); });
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
    else if (b.dataset.gear) openSettings(b.dataset.gear);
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
    if (e.ctrlKey || e.metaKey || e.altKey || $('mc-search').open || $('mc-settings').open || /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
    if (/^[a-z]$/i.test(e.key)) { e.preventDefault(); openSearch(e.key.toUpperCase()); }
  });

  // ── The clock that drives it ────────────────────────────────
  var pricesAt = 0;
  function pulse() {
    var gap = !(data && data.market_open) ? (more ? 2000 : 30000) : fast ? 500 : 2000;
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
