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
  var TFS = ['1m', '3m', '5m', '15m', '30m', '1h', '1d'];
  var TF_SEC = { '1m': 60, '3m': 180, '5m': 300, '15m': 900, '30m': 1800, '1h': 3600, '1d': 86400 };
  var FIT_BARS = { '1m': 190, '3m': 150, '5m': 150, '15m': 125, '30m': 80, '1h': 60, '1d': 140 };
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
    { id: 'mids', name: 'Half levels (R0.5, S1.5…)', color: GREEN }, { id: 'pd', name: 'Previous day high and low', color: GREY },
    { id: 'ema', name: 'EMA', color: BLUE }, { id: 'st', name: 'Supertrend, Buy and Sell', color: '#4caf50' }
  ];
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
    on: Object.assign({ cpr: true, pivots: true, mids: true, pd: true, ema: true, st: true }, kept.on),
    ema: Number(kept.ema) || 20, stPeriod: Number(kept.stPeriod) || 10, stMult: Number(kept.stMult) || 3,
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
  var quotes = {}, stocks = [], stocksAsked = false, undo = [];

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
    if (busy && !fresh) return;
    var mine = ++request;
    busy = true;
    if (fresh) { data = null; hover = null; _pfChartCanvasTeardown(); $('mc-chart').replaceChildren(); message('Loading ' + state.symbol + '…'); paintLegend(); }
    try {
      var res = await fetch('/api/market-charts/candles?' + new URLSearchParams({
        symbol: state.symbol, timeframe: state.tf, ema: state.ema, st_period: state.stPeriod, st_multiplier: state.stMult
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
      if (mine === request) { busy = false; loadedAt = Date.now(); paintWatch(); }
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
    if (state.on.ema && d.ema.length > 1) d.overlays.push({ color: BLUE, width: 1.4, points: d.ema });
    d.indicators = state.on.st && Array.isArray(d.supertrend) && d.supertrend.length ? { supertrend: d.supertrend, atr_period: state.stPeriod, multiplier: state.stMult } : null;
    if (next) { d.future_bars = next.future_bars; d.future_gap = next.future_gap; d.future_t0 = next.future_t0; }
    else d.future_bars = 6;
    d.entries = []; d.exits = [];
    d.fit_bars = narrow ? Math.round(FIT_BARS[d.timeframe] * 0.45) : FIT_BARS[d.timeframe];
    d.fit_pad = 0.22; d.hide_gaps = d.timeframe === '1d';
    d.padL = 0; d.padR = narrow ? 88 : 100; d.fontFloor = 1;
    d.padTop = narrow ? 72 : 66; // the plot starts under the words over it
    d.crossFill = document.documentElement.getAttribute('data-theme') === 'light' ? '#131722' : '#475569';
    d.magnet = state.magnet;
    d.drawings = drawingsOf(d.symbol);
    d.onDrawingsChange = function (list, meta) { keepDrawings(d.symbol, list, meta && meta.live); };
    d.drawAxes = drawAxes; d.onDraw = drawTags;
    d.onCrosshair = function (i) { hover = i; paintLegend(); };
  }
  function redress() { if (data) { dress(data); _pfChartCanvasRefresh(data, _pfChartCanvasRefreshState()); _pfChartCanvasDraw(); paintLegend(); } }

  // The forming candle follows the books' own price stream when it runs. Only
  // a chart that already holds a bar of today moves: a holiday never does.
  function liveBar() {
    var live = data && quotes[data.symbol] && quotes[data.symbol].live;
    if (!live || Date.now() - live.at > 6000 || !data.market_open) return false;
    var bars = data.candles, last = bars[bars.length - 1], now = Date.now() / 1000, price = live.price;
    if (pfChartIstDay(last.t) !== pfChartIstDay(now)) return false;
    var win = pfChartBarWindow(now, TF_SEC[data.timeframe], data.session);
    if (!win) return false;
    if (data.timeframe === '1d' || win.start <= last.t) {
      data.candles = bars.slice(0, -1).concat([{ t: last.t, o: last.o, h: Math.max(last.h, price), l: Math.min(last.l, price), c: price }]);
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
    var ctx = c.ctx, v = c.viewport, bars = data.candles, count = 0, right = p.padL + p.plotW, floor = p.padT + p.plotH;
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
    var from = Math.max(1, Math.ceil(v.tMin)), to = Math.min(bars.length - 1, Math.floor(v.tMax)), daily = data.timeframe === '1d', used = [];
    function tick(i, label, strong, room) {
      var x = p.xOf(bars[i].t);
      if (x < p.padL + 18 || x > right - 18 || used.some(function (u) { return Math.abs(u - x) < room; })) return;
      used.push(x);
      ctx.beginPath(); ctx.moveTo(x, p.padT); ctx.lineTo(x, floor); ctx.stroke();
      text(ctx, label, x, floor + 15, strong ? PAL.avg : PAL.axis, 'center', (strong ? '700 ' : '') + '11px "JetBrains Mono", monospace');
      count++;
    }
    var i, d, before;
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
        text(ctx, lv.k, Math.max(x0, p.padL) + 4, y, lv.color, 'left', '10px "JetBrains Mono", monospace');
      });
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
    function add(name, price, fill) { if (price != null && p.inPrice(price)) tags.push({ y: p.yOf(price), str: name + ' ' + money(price), fill: fill }); }
    if (newest) LEVELS.forEach(function (lv) { if (state.on[lv.group] && lv.group !== 'mids') add(lv.k, newest.levels[lv.k], lv.color === GREY ? '#4b5563' : lv.color); });
    if (state.on.ema && data.ema.length) add('EMA', data.ema[data.ema.length - 1].price, BLUE);
    if (state.on.st && data.supertrend.length) { var st = data.supertrend[data.supertrend.length - 1]; add('ST', st.v, st.d > 0 ? '#2e8b3d' : '#e0313f'); }
    // The price tag holds its place; the rest make room above and below it.
    var left = '', win = data.market_open && data.timeframe !== '1d' && pfChartBarWindow(Date.now() / 1000, TF_SEC[data.timeframe], data.session);
    if (win && pfChartIstDay(last.t) === win.day) left = _pfChartCanvasCountdownText(win.close - Date.now() / 1000);
    var up = lastY - 16, down = lastY + (left ? 29 : 16);
    tags.sort(function (a, b) { return a.y - b.y; });
    tags.filter(function (t) { return t.y < lastY; }).reverse().forEach(function (t) { t.y = Math.min(t.y, up); up = t.y - 16; tagBox(ctx, right + 1, t.y, t.str, t.fill, width); });
    tags.filter(function (t) { return t.y >= lastY; }).forEach(function (t) { t.y = Math.max(t.y, down); down = t.y + 16; tagBox(ctx, right + 1, t.y, t.str, t.fill, width); });
    if (left) { ctx.fillStyle = color; ctx.fillRect(right + 1, lastY + 7, width, 14); text(ctx, left, right + 6, lastY + 14, '#ffffff', 'left', '10px "JetBrains Mono", monospace'); }
    tagBox(ctx, right + 1, lastY, money(last.c), color, width);
    ctx.restore();
    c.marketTags = { tags: tags.length, flips: (data.flips || []).length, countdown: left }; // read by the browser test
  }

  // ── Drawings, one set a symbol ──────────────────────────────
  function drawingsOf(symbol) { return load('pf-charts-draw-' + symbol, []); }
  function keepDrawings(symbol, list, live) {
    // A drag saves as it goes; only its end is a step to undo.
    if (!live) undo.push({ symbol: symbol, list: keepDrawings.before || [] });
    if (!live) keepDrawings.before = list;
    save('pf-charts-draw-' + symbol, list);
    paintTools();
  }
  function setDrawings(list) {
    save('pf-charts-draw-' + data.symbol, list);
    keepDrawings.before = list;
    data.drawings = list;
    _pfChartCanvasDraw();
    paintTools();
  }
  function paintTools() {
    var armed = pfChartDrawingArmed();
    document.querySelectorAll('[data-tool]').forEach(function (b) { b.classList.toggle('is-on', b.dataset.tool === armed); });
    $('mc-magnet').classList.toggle('is-on', state.magnet);
    $('mc-magnet').setAttribute('aria-pressed', String(state.magnet));
    $('mc-undo').disabled = !data || !undo.some(function (u) { return u.symbol === data.symbol; });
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
    function study(name, value) { if (value != null) studies.append(el('i', '', name), document.createTextNode(' ' + money(value))); }
    var at = function (list) { return (list || []).find(function (pt) { return pt.t === bar.t; }) || {}; };
    if (state.on.ema) study('EMA ' + state.ema, at(data.ema).price);
    if (state.on.st) study('ST ' + state.stPeriod + ',' + state.stMult, at(data.supertrend).v);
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
    keepDrawings.before = drawingsOf(state.symbol);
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
      var b = el('button', '', tf === '1d' ? 'D' : tf);
      b.type = 'button'; b.dataset.tf = tf; b.setAttribute('role', 'radio'); b.setAttribute('aria-checked', String(tf === state.tf));
      return b;
    }));
  }
  function buildIndicators() {
    var box = $('mc-ind');
    function number(key, min, max, step, name) {
      var i = el('input'); i.type = 'number'; i.min = min; i.max = max; i.step = step; i.value = state[key]; i.setAttribute('aria-label', name);
      i.onchange = function () {
        var v = Number(i.value);
        if (!(v >= min && v <= max)) { i.value = state[key]; return; }
        state[key] = step === 1 ? Math.round(v) : v; i.value = state[key]; keep(); fetchChart(false);
      };
      return i;
    }
    STUDIES.forEach(function (s) {
      var label = el('label'), tick = el('input'), sw = el('span', 'mc-swatch');
      tick.type = 'checkbox'; tick.checked = !!state.on[s.id]; tick.dataset.study = s.id; sw.style.background = s.color;
      tick.onchange = function () { state.on[s.id] = tick.checked; keep(); redress(); };
      label.append(tick, sw, document.createTextNode(s.name)); box.append(label);
      if (s.id === 'ema') { var a = el('div', 'mc-set', 'Length'); a.append(number('ema', 2, 200, 1, 'EMA length')); box.append(a); }
      if (s.id === 'st') { var b = el('div', 'mc-set', 'ATR'); b.append(number('stPeriod', 2, 100, 1, 'Supertrend ATR period'), document.createTextNode('×'), number('stMult', 0.5, 10, 0.1, 'Supertrend multiplier')); box.append(b); }
    });
  }
  function openPop(open) { $('mc-ind').hidden = !open; $('mc-ind-btn').setAttribute('aria-expanded', String(open)); }

  document.addEventListener('click', function (e) {
    var b = e.target.closest('button');
    if (!e.target.closest('.mc-pop-wrap')) openPop(false);
    if (e.target === $('mc-search')) { $('mc-search').close(); return; }
    if (!b) return;
    if (b.dataset.tf) show(null, b.dataset.tf);
    else if (b.dataset.symbol) show(b.dataset.symbol);
    else if (b.dataset.drop) toggleMine(b.dataset.drop);
    else if (b.dataset.find) { $('mc-search').close(); show(b.dataset.find); }
    else if (b.dataset.mine) { toggleMine(b.dataset.mine); paintSearch(); }
    else if (b.dataset.tool != null) {
      pfChartDisarmDrawing();
      if (b.dataset.tool) pfChartArmDrawing(b.dataset.tool, {
        levels: b.dataset.tool === 'fib' ? [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1] : null,
        colors: { 0: GREY, 0.236: RED, 0.382: '#f59e0b', 0.5: GREEN, 0.618: '#14b8a6', 0.786: BLUE, 1: GREY }, onEnd: paintTools
      });
      paintTools();
    }
  });
  $('mc-symbol').onclick = $('mc-add').onclick = function () { openSearch(''); };
  $('mc-ind-btn').onclick = function () { openPop($('mc-ind').hidden); };
  $('mc-theme').onclick = function () { window.pfToggleTheme(); redress(); };
  $('mc-full').onclick = function () { if (document.fullscreenElement) document.exitFullscreen(); else if (document.documentElement.requestFullscreen) document.documentElement.requestFullscreen(); };
  $('mc-watch-btn').onclick = function () { setWatch($('mc-app').classList.contains('is-wide')); };
  $('mc-magnet').onclick = function () { state.magnet = !state.magnet; keep(); if (data) data.magnet = state.magnet; paintTools(); };
  $('mc-undo').onclick = function () {
    for (var i = undo.length - 1; i >= 0; i--) if (undo[i].symbol === data.symbol) { setDrawings(undo.splice(i, 1)[0].list); return; }
  };
  $('mc-clear').onclick = function () { undo.push({ symbol: data.symbol, list: data.drawings }); setDrawings([]); };
  $('mc-search-input').oninput = function () { at = 0; paintSearch(); };
  $('mc-search-input').onkeydown = function (e) {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); at += e.key === 'ArrowDown' ? 1 : -1; paintSearch(); }
    if (e.key === 'Enter') { var r = found()[at]; if (r) { $('mc-search').close(); show(r.s); } }
  };
  // Typing a name opens the search, as TradingView does.
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') openPop(false);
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
  keepDrawings.before = drawingsOf(state.symbol);
  keep();
  fetchChart(true);
  beat();
  setInterval(beat, 1000);
  setInterval(pulse, 250);
  document.addEventListener('visibilitychange', function () { beat(); pulse(); });
})();
