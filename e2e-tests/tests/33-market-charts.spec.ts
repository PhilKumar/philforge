import { test, expect, Page } from '@playwright/test';

// Phil, 2026-12-31: "I need a page like a trading view app with only
// charts... Atleast the main charts we use like this" -- NIFTY 5m with CPR,
// pivots, the 20-EMA and a Supertrend with Buy and Sell tags.

const USERNAME = process.env.E2E_USERNAME || 'admin';
const PIN = process.env.E2E_PIN || '123456';
const NOW = new Date('2026-12-30T11:02:10+05:30');
const at = (s: string) => Math.floor(new Date(`${s}+05:30`).getTime() / 1000);

async function login(page: Page) {
  await page.goto('/app');
  await page.fill('#username-input', USERNAME);
  const pw = page.locator('#password-input');
  if (await pw.isVisible()) { await pw.fill(PIN); await page.click('#unlock-btn'); }
  else { for (const d of PIN.split('')) await page.click(`[data-val="${d}"]`); }
  await page.waitForSelector('.nav-tab', { timeout: 15_000 });
}

// A value a candle, for each line a study has.
const LINES: Record<string, string[]> = { BB: ['upper', 'middle', 'lower'], ORB: ['high', 'low'], MACD: ['line', 'signal', 'histogram'], StochRSI: ['k', 'd'], ADX: ['adx', 'plus', 'minus'] };
function studies(ids: string, candles: { c: number }[]) {
  return Object.fromEntries(ids.split(',').filter(Boolean).map((id) => {
    const name = id.split('_')[0], onPrice = ['EMA', 'SMA', 'BB', 'VWAP', 'ORB'].includes(name);
    return [id, Object.fromEntries((LINES[name] || ['line']).map((k, n) => [k, candles.map((b, i) => (i < 15 ? null : onPrice ? b.c - 8 + n * 6 : 40 + (i % 12) + n))]))];
  }));
}

function payload(symbol: string, tf: string, ids = '', cpr = '', pivots = 'auto') {
  const candles = [];
  for (const [day, bars] of [['2026-12-29', 75], ['2026-12-30', 21]] as const) {
    for (let i = 0; i < bars; i++) {
      const o = 25100 + (i % 10) * 6;
      candles.push({ t: at(`${day}T09:15:00`) + i * 300, o, h: o + 12, l: o - 9, c: o + 5, v: symbol === 'NIFTY' ? 0 : 1000 + i * 10 });
    }
  }
  const levels = { P: 25120, TC: 25125, BC: 25115, PDH: 25166, PDL: 25091, R1: 25180, S1: 25070, 'R0.5': 25150, 'S0.5': 25095 };
  return {
    status: 'ok', symbol, label: symbol === 'NIFTY' ? 'NIFTY 50' : symbol, exchange: 'NSE', timeframe: tf,
    session: { open: '09:15', close: '15:30', exchange: 'NSE' }, market_open: true, stale: false, candles, candle_source: 'dhan',
    ema: [], studies: studies(ids, candles),
    supertrend: candles.slice(10).map((b, i) => ({ t: b.t, v: i < 70 ? b.l - 20 : b.h + 20, d: i < 70 ? 1 : -1 })),
    flips: [{ t: candles[80].t, side: 'sell', price: candles[80].h + 20 }],
    sessions: [{ start: at('2026-12-30T09:15:00'), end: at('2026-12-30T15:29:00'), levels }],
    pivot_span: pivots !== 'auto' ? pivots : tf === '1h' ? 'week' : 'day',
    openings: [{ id: 'ib1', start: at('2026-12-29T09:15:00'), end: at('2026-12-29T15:29:00'), high: 25170, low: 25095 },
      { id: 'ib4', start: at('2026-12-29T09:15:00'), end: at('2026-12-29T15:29:00'), high: 25165, low: 25098 }],
    extra_cpr: Object.fromEntries(cpr.split(',').filter(Boolean).map((m) => [m, [{ start: at('2026-12-29T10:15:00'), end: at('2026-12-29T11:14:00'), levels: { P: 25120, TC: 25122, BC: 25118, R1: 25140, S1: 25100 } }]])),
    next_session: null, price: 25105, change: 5, pct: 0.02,
  };
}

async function open(page: Page, live: Record<string, number> = {}) {
  const asked: string[] = [];
  await page.route('**/api/market-charts/candles**', (route) => {
    const q = new URL(route.request().url()).searchParams;
    asked.push(q.toString());
    return route.fulfill({ json: payload(q.get('symbol')!, q.get('timeframe')!, q.get('studies')!, q.get('cpr')!, q.get('pivots')!) });
  });
  await page.route('**/api/market-charts/prices', (route) => route.fulfill({ json: { status: 'ok', prices: live, ticker: { at: 1, rows: { nifty: { price: 25105, change: 5, pct: 0.02 } } } } }));
  await page.route('**/api/scalp/underlyings', (route) => route.fulfill({ json: { status: 'ok', stocks: [{ symbol: 'RELIANCE', lot: 500 }, { symbol: 'M&M', lot: 200 }] } }));
  await login(page);
  await expect(page.locator('#nav-market-charts')).toHaveAttribute('href', '/charts');
  await page.clock.install({ time: NOW });
  await page.goto('/charts');
  await expect(page.locator('#mc-chart canvas').first()).toBeVisible();
  return asked;
}

type Drawing = { kind: string; a: { t: number; price: number }; b: { t: number; price: number }; levels?: number[]; extend?: string; color?: string; text?: string };
type Chart = { data: { candles: { t: number; c: number }[]; drawings: Drawing[]; panes: { id: string }[] }; paint: { candles: number; overlays: number; rsi: number; rsiPane: { h: number } | null }; marketTags: { tags: number; flips: number; countdown: string } };
const chart = (page: Page) => page.evaluate(() => {
  const c = (window as unknown as { _pfChartCanvas: Chart })._pfChartCanvas;
  return { last: c.data.candles[c.data.candles.length - 1], bars: c.data.candles.length, drawings: c.data.drawings.length, list: JSON.parse(JSON.stringify(c.data.drawings)) as Drawing[], panes: c.data.panes.map((x) => x.id), paint: c.paint, tags: c.marketTags };
});

test('it opens on NIFTY 5m with the levels, the EMA, the Supertrend and the time left', async ({ page }) => {
  const errors: string[] = [], quotes: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('request', (r) => { if (page.url().includes('/charts') && r.url().includes('/api/ticker')) quotes.push(r.url()); });
  await open(page);
  await expect(page.locator('[data-symbol="NIFTY"]')).toContainText('25,105.00');
  await expect(page.locator('#mc-title')).toHaveText('NIFTY 50');
  await expect(page.locator('#mc-state')).toHaveText('Market open');
  const got = await chart(page);
  expect(got.paint.candles).toBeGreaterThan(50);
  expect(got.paint.overlays).toBe(12); // nine levels, the EMA and the first hour's high and low
  expect(got.tags.flips).toBe(1);
  expect(got.tags.countdown).not.toBe('');
  await page.click('#mc-ind-btn');
  await page.uncheck('[data-study="pivots"]');
  expect((await chart(page)).paint.overlays).toBe(10);
  expect(errors).toEqual([]);
  expect(quotes).toEqual([]); // the ticker's own address can ask Dhan for a quote
});

test('the forming candle follows the live price, and a new bar opens on time', async ({ page }) => {
  await open(page, { NIFTY: 25133.5 });
  await page.clock.runFor(3000);
  await expect.poll(async () => (await chart(page)).last.c).toBe(25133.5);
  const got = await chart(page);
  // 11:02 is inside the 11:00 bar, which the candles did not hold yet.
  expect(got.bars).toBe(payload('NIFTY', '5m').candles.length + 1);
  expect(got.last.t).toBe(at('2026-12-30T11:00:00'));
  await expect(page.locator('[data-symbol="NIFTY"]')).toContainText('25,133.50');
});

test('while its own stream runs it asks twice a second, and SENSEX shows the day\'s change', async ({ page }) => {
  await open(page);
  let asked = 0;
  await page.unroute('**/api/market-charts/prices');
  await page.route('**/api/market-charts/prices', (route) => {
    asked++;
    return route.fulfill({ json: { status: 'ok', prices: { SENSEX: 82000 }, closes: { SENSEX: 81900 }, fast: true, ticker: null } });
  });
  await page.clock.runFor(2500);
  const row = page.locator('.mc-row-pick[data-symbol="SENSEX"]');
  await expect(row).toContainText('+0.12%');
  // The row that is on screen is the row that stays: a press is not lost to the next price.
  await row.evaluate((node) => { (window as unknown as { row: Element }).row = node; });
  const before = asked;
  for (let i = 0; i < 8; i++) { await page.clock.runFor(250); await page.waitForTimeout(30); }
  expect(asked - before).toBeGreaterThanOrEqual(3);
  expect(await row.evaluate((node) => node === (window as unknown as { row: Element }).row)).toBe(true);
});

test('timeframe, search, a stock kept in the list, and a drawing that comes back', async ({ page }) => {
  const asked = await open(page);
  await page.click('[data-tf="15m"]');
  await expect(page).toHaveURL(/symbol=NIFTY&tf=15m/);
  await expect.poll(() => asked.some((q) => q.includes('timeframe=15m'))).toBe(true);
  await page.keyboard.press('m');
  await page.keyboard.type('&m');
  await page.click('[data-mine="M&M"]');
  await page.keyboard.press('Escape');
  await expect(page.locator('[data-drop="M&M"]')).toHaveCount(1);
  await page.locator('[data-symbol="M&M"]').first().click(); // its own row; the NIFTY 50 has it too
  await expect(page.locator('#mc-title')).toHaveText('M&M');
  await page.locator('[data-symbol="NIFTY"]').click();
  await expect(page.locator('#mc-title')).toHaveText('NIFTY 50');

  await page.click('[data-tool="line"]');
  const box = (await page.locator('#mc-chart').boundingBox())!;
  await page.mouse.move(box.x + 250, box.y + 300);
  await page.mouse.down();
  await page.mouse.move(box.x + 450, box.y + 200, { steps: 6 });
  await page.mouse.up();
  expect((await chart(page)).drawings).toBe(1);
  await page.reload();
  await expect(page.locator('#mc-chart canvas').first()).toBeVisible();
  expect((await chart(page)).drawings).toBe(1);
  await page.click('#mc-clear');
  expect((await chart(page)).drawings).toBe(0);
  await page.click('#mc-undo');
  expect((await chart(page)).drawings).toBe(1);
});

test('the other charts\' indicators, on the price and in panes of their own', async ({ page }) => {
  const faults: string[] = [];
  page.on('console', (m) => { if (/chart onDraw/.test(m.text())) faults.push(m.text()); });
  const asked = await open(page);
  const before = (await chart(page)).paint.overlays;
  await page.click('#mc-ind-btn');
  for (const id of ['sma', 'bb', 'vol', 'rsi', 'macd']) await page.check(`[data-study="${id}"]`);
  await expect.poll(() => asked[asked.length - 1]).toContain('studies=EMA_20%2CSMA_50%2CBB_20_2%2CRSI_14%2CMACD_12_26_9');
  await expect.poll(async () => (await chart(page)).paint.overlays).toBe(before + 4);
  await expect.poll(async () => (await chart(page)).paint.rsi).toBeGreaterThan(100); // MACD's numbers come last
  let got = await chart(page);
  expect(got.panes).toEqual(['rsi', 'macd']); // NIFTY has no volume to draw
  await expect(page.locator('#mc-studies')).toContainText('Volume: none here');
  await expect(page.locator('[data-pane="macd"]')).toContainText('MACD 12, 26, 9');

  // Its own settings, and only sane ones.
  await page.click('#mc-ind [data-gear="ema"]');
  await page.getByLabel('EMA 2 length').fill('50');
  await page.getByLabel('EMA 2 length').press('Tab');
  await expect.poll(() => asked[asked.length - 1]).toContain('EMA_20%2CEMA_50');
  await page.click('#mc-settings-ok');
  await page.click('[data-pane="rsi"] [data-gear]');
  await page.getByLabel('Length').fill('0');
  await page.getByLabel('Length').press('Tab');
  await expect(page.getByLabel('Length')).toHaveValue('14');
  await page.click('#mc-settings-ok');

  await page.click('[data-off="macd"]');
  expect((await chart(page)).panes).toEqual(['rsi']);
  await page.locator('[data-symbol="BANKNIFTY"]').click();
  await expect(page.locator('#mc-chart canvas').first()).toBeVisible(); // the old chart goes at the click
  await expect.poll(async () => (await chart(page)).panes).toEqual(['vol', 'rsi']);
  await page.reload();
  await expect(page.locator('#mc-chart canvas').first()).toBeVisible();
  got = await chart(page);
  expect(got.panes).toEqual(['vol', 'rsi']); // kept for next time
  expect(faults).toEqual([]);
});

test('the rest of the TradingView script: opening lines, hourly CPR and the week\'s pivots', async ({ page }) => {
  const asked = await open(page);
  const before = (await chart(page)).paint.overlays;
  expect(asked[0]).toContain('cpr=&');
  await page.click('#mc-ind-btn');
  await page.uncheck('[data-study="ib1"]');
  expect((await chart(page)).paint.overlays).toBe(before - 2);
  await page.check('[data-study="ib4"]');
  expect((await chart(page)).paint.overlays).toBe(before);
  await page.check('[data-study="cpr1"]');
  await expect.poll(async () => (await chart(page)).paint.overlays).toBe(before + 5);
  expect(asked[asked.length - 1]).toContain('cpr=60&');
  await page.keyboard.press('Escape');
  await expect(page.locator('#mc-studies')).not.toContainText('Weekly pivots');
  await page.click('[data-tf="1h"]');
  await expect(page.locator('#mc-studies')).toContainText('Weekly pivots');
});

// Phil, 2026-12-31: "I need settings for each indicator like TV and also when I
// change the chart it has to change the CPR settings as well like I had it on TV".
test('each indicator has its settings, and the CPR changes with the timeframe', async ({ page }) => {
  const asked = await open(page);
  const overlays = () => page.evaluate(() => (window as unknown as { _pfChartCanvas: { data: { overlays: { color: string; width: number; dash: number[] }[] } } })._pfChartCanvas.data.overlays);
  const before = (await overlays()).length;
  await expect(page.locator('#mc-studies')).toContainText('Daily pivots');
  await page.click('[data-tf="1h"]');
  await expect(page.locator('#mc-studies')).toContainText('Weekly pivots');
  expect(asked[asked.length - 1]).toContain('pivots=auto');
  await page.click('[data-tf="5m"]');
  await expect(page.locator('#mc-studies')).toContainText('Daily pivots');

  // From the words over the chart: a period of your own, a colour, a line less.
  await page.click('#mc-studies [data-gear="cpr"]');
  await page.getByLabel('Pivots timeframe').selectOption('month');
  await expect(page.locator('#mc-studies')).toContainText('Monthly pivots');
  expect(asked[asked.length - 1]).toContain('pivots=month');
  await page.getByRole('tab', { name: 'Style' }).click();
  await page.getByLabel('TC colour').fill('#112233');
  await page.getByLabel('TC width').selectOption({ label: 'Extra thick' });
  await page.getByLabel('TC line').selectOption({ label: 'Dashed' });
  await page.getByLabel('BC', { exact: true }).uncheck();
  expect((await overlays()).find((o) => o.color === '#112233')).toMatchObject({ width: 3.6, dash: [6, 4] });
  expect((await overlays()).length).toBe(before - 1);

  // Cancel puts all of it back; OK keeps it, also for next time.
  await page.click('#mc-settings-cancel');
  await expect(page.locator('#mc-studies')).toContainText('Daily pivots');
  expect((await overlays()).length).toBe(before);
  await page.click('#mc-ind-btn');
  await page.click('#mc-ind [data-gear="st"]');
  await page.getByLabel('Buy and Sell tags').uncheck();
  await page.getByLabel('Multiplier').fill('2.5');
  await page.click('#mc-settings-ok');
  await expect.poll(() => asked[asked.length - 1]).toContain('st_multiplier=2.5');

  // Off on one timeframe only.
  await page.click('#mc-studies [data-gear="ema"]');
  await page.getByRole('tab', { name: 'Visibility' }).click();
  await page.getByLabel('1h', { exact: true }).uncheck();
  await page.click('#mc-settings-ok');
  await expect(page.locator('#mc-studies')).toContainText('EMA 20');
  await page.click('[data-tf="1h"]');
  await expect(page.locator('#mc-studies')).toContainText('Weekly pivots');
  await expect(page.locator('#mc-studies')).not.toContainText('EMA 20');
  await page.reload();
  await expect(page.locator('#mc-studies')).toContainText('ST 10,2.5');
  await expect(page.locator('#mc-studies')).not.toContainText('EMA 20');
  await page.click('#mc-studies [data-gear="st"]');
  await page.click('#mc-settings-defaults');
  await expect(page.locator('#mc-studies')).toContainText('ST 10,3');
});

// Phil, 2026-12-31: "remove the grid in the BG and I want to add the session
// break with customizable settings of the chart".
test('no grid, a line at each new day, and the chart\'s own settings', async ({ page }) => {
  await open(page);
  const axes = () => page.evaluate(() => {
    const c = (window as unknown as { _pfChartCanvas: { marketAxes: { breaks: number; grid: number }; data: { candle_colors: { up: string } } } })._pfChartCanvas;
    return { ...c.marketAxes, up: c.data.candle_colors.up };
  });
  expect(await axes()).toMatchObject({ breaks: 1, grid: 0 }); // two days, one break
  await page.click('#mc-chart-set');
  await expect(page.locator('#mc-settings-name')).toHaveText('Chart settings');
  await page.getByLabel('Session breaks', { exact: true }).uncheck();
  await page.getByLabel('Grid across', { exact: true }).check();
  await page.getByLabel('Up candles colour').fill('#112233');
  let got = await axes();
  expect(got.breaks).toBe(0);
  expect(got.grid).toBeGreaterThan(2);
  expect(got.up).toBe('#112233');
  await page.click('#mc-settings-ok');
  await page.reload();
  await expect(page.locator('#mc-chart canvas').first()).toBeVisible();
  got = await axes();
  expect(got).toMatchObject({ breaks: 0, up: '#112233' }); // kept for next time
  await page.click('#mc-ind-btn');
  await page.click('#mc-ind [data-gear="chart"]');
  await page.click('#mc-settings-defaults');
  expect(await axes()).toMatchObject({ breaks: 1, grid: 0 });
});

// Phil, 2026-12-31: "need weely chart to be added as well".
test('the weekly chart, whose newest candle moves with the price all week', async ({ page }) => {
  const asked = await open(page, { NIFTY: 25133.5 });
  await page.route('**/api/market-charts/candles?*timeframe=1w**', (route) => {
    const monday = at('2026-12-28T09:15:00');
    const candles = Array.from({ length: 200 }, (_, i) => ({ t: monday - (199 - i) * 604800, o: 25000, h: 25120, l: 24900, c: 25100, v: 0 }));
    return route.fulfill({ json: { ...payload('NIFTY', '1w'), candles, supertrend: [], flips: [], sessions: [], openings: [], studies: {}, pivot_span: 'year', last_day: at('2026-12-30T09:15:00') } });
  });
  await page.locator('#mc-tfs').getByText('W', { exact: true }).click();
  await expect(page).toHaveURL(/tf=1w/);
  await expect(page.locator('#mc-studies')).toContainText('Yearly pivots');
  await page.clock.runFor(3000);
  await expect.poll(async () => (await chart(page)).last.c).toBe(25133.5);
  const got = await chart(page);
  expect(got.bars).toBe(200); // Wednesday is still Monday's candle
  expect(asked.some((q) => q.includes('timeframe=1w'))).toBe(false);
});

test('the drawing tools: each one draws, and undo and redo step through them', async ({ page }) => {
  await open(page);
  const box = (await page.locator('#mc-chart').boundingBox())!;
  const drag = async (x1: number, y1: number, x2: number, y2: number) => {
    await page.mouse.move(box.x + x1, box.y + y1); await page.mouse.down();
    await page.mouse.move(box.x + x2, box.y + y2, { steps: 4 }); await page.mouse.up();
  };
  const kinds = async () => (await chart(page)).list.map((d) => d.kind);
  await page.click('[data-tool="ray"]'); await drag(200, 420, 300, 380);
  expect((await chart(page)).list[0].extend).toBe('right');
  await page.click('[data-tool="hline"]'); await page.mouse.click(box.x + 350, box.y + 520);
  await page.click('[data-tool="vline"]'); await page.mouse.click(box.x + 560, box.y + 560);
  await page.click('[data-tool="rect"]'); await drag(380, 420, 460, 470);
  await page.click('[data-tool="measure"]'); await drag(600, 480, 700, 420);
  await page.click('[data-tool="fib"]');
  await page.click('[data-fib="x2"]'); await drag(120, 300, 180, 280);
  await page.click('[data-tool="text"]'); await page.mouse.click(box.x + 250, box.y + 250);
  await expect(page.locator('#mc-draw-bar input')).toBeFocused();
  await page.keyboard.type('Gap up');
  await page.keyboard.press('Enter');
  expect(await kinds()).toEqual(['line', 'hline', 'vline', 'rect', 'measure', 'fib', 'text']);
  let got = await chart(page);
  expect(got.list[5].levels).toEqual([0, 1, 2, 4, 8]);
  expect(got.list[6].text).toBe('Gap up');
  await expect(page.locator('#mc-search')).toBeHidden(); // the words went to the chart, not to the search

  // Picked, coloured, moved; undo puts a move back where it was.
  await page.mouse.click(box.x + 440, box.y + 520);
  await expect(page.locator('#mc-draw-bar')).toBeVisible();
  await page.click('[aria-label="Colour #ef3340"]');
  got = await chart(page);
  expect(got.list[1].color).toBe('#ef3340');
  const price = got.list[1].a.price;
  await drag(440, 520, 440, 490);
  expect((await chart(page)).list[1].a.price).not.toBe(price);
  await page.keyboard.press('Control+z');
  expect((await chart(page)).list[1].a.price).toBe(price);
  await page.click('#mc-redo');
  expect((await chart(page)).list[1].a.price).not.toBe(price);
  await page.click('#mc-clear');
  expect(await kinds()).toEqual([]);
  await page.click('#mc-undo');
  expect((await kinds()).length).toBe(7);
  await page.mouse.click(box.x + 440, box.y + 490);
  await expect(page.locator('#mc-draw-bar')).toBeVisible();
  // A drawing's strip goes with its chart, even while the next one is still loading.
  let answer = () => {};
  const held = new Promise<void>((resolve) => { answer = resolve; });
  await page.route('**/api/market-charts/candles?symbol=BANKNIFTY**', async (route) => { await held; await route.fallback(); });
  await page.locator('[data-symbol="BANKNIFTY"]').click();
  await expect(page.locator('#mc-draw-bar')).toBeHidden();
  answer();
  await expect(page.locator('#mc-chart canvas').first()).toBeVisible();
  await page.locator('[data-symbol="NIFTY"]').click();
  await expect(page.locator('#mc-chart canvas').first()).toBeVisible();
  await page.mouse.click(box.x + 440, box.y + 490);
  await page.click('#mc-draw-bar >> text=Delete');
  expect(await kinds()).not.toContain('hline');
  await expect(page.locator('#mc-draw-bar')).toBeHidden();
});

// Phil, 2027-01-02: "Add nifty 50 stocks to watch list".
test('the NIFTY 50 stocks: streamed in market hours, the last closes when it is shut', async ({ page }) => {
  await open(page);
  await page.unroute('**/api/market-charts/prices');
  let body: object = { prices: { RELIANCE: 1510 }, closes: { RELIANCE: 1500 } };
  await page.route('**/api/market-charts/prices', (route) => route.fulfill({ json: { status: 'ok', prices: {}, ticker: null, us: {}, shut: {}, more: false, ...body } }));
  await page.clock.runFor(3000);
  await expect(page.locator('#mc-watch-list .mc-group').last()).toHaveText('NIFTY 50');
  await expect(page.locator('.mc-row-pick[data-symbol="BSE"]')).toHaveCount(1);
  const row = page.locator('[data-symbol="RELIANCE"]');
  await expect(row).toContainText('+10.00');
  body = { shut: { RELIANCE: { price: 1492, change: -8, pct: -0.53 }, TCS: { price: 3100, change: 31, pct: 1.01 } } };
  await page.clock.runFor(14_000);
  await expect(row).toContainText('−8.00');
  await expect(page.locator('[data-symbol="TCS"]')).toContainText('+1.01%');
  await row.click();
  await expect(page.locator('#mc-title')).toHaveText('RELIANCE');
});

// Phil, 2027-01-02: "can we have US indexes added to the watchlist?"
test('the US indices: prices in the list, and a chart whose day runs over midnight', async ({ page }) => {
  const us = { 'S&P 500': { price: 6930.5, change: 30.5, pct: 0.44 }, 'NASDAQ 100': { price: 25310, change: -120, pct: -0.47 }, 'DOW JONES': { price: 48100, change: 10, pct: 0.02 } };
  await open(page);
  await page.unroute('**/api/market-charts/prices');
  let asked = 0; // the server's first answer has none yet
  await page.route('**/api/market-charts/prices', (route) => route.fulfill({ json: { status: 'ok', prices: {}, ticker: null, us: ++asked > 1 ? us : {}, more: asked < 2 } }));
  await page.route('**/api/market-charts/candles?symbol=S%26P**', (route) => {
    const candles = [];
    for (const [day, bars] of [['2026-12-29', 78], ['2026-12-30', 63]] as const)
      for (let i = 0; i < bars; i++) { const o = 6900 + (i % 10); candles.push({ t: at(`${day}T20:00:00`) + i * 300, o, h: o + 3, l: o - 2, c: o + 1, v: 100 }); }
    return route.fulfill({ json: { ...payload('S&P 500', '5m'), label: 'S&P 500', exchange: 'US', session: { open: '09:30', close: '16:00', exchange: 'US', shift: -37800 }, candles, openings: [], supertrend: [], flips: [], sessions: [] } });
  });
  await page.clock.runFor(5000);
  await expect(page.locator('[data-symbol="S&P 500"]')).toContainText('+30.50');
  await expect(page.locator('[data-symbol="DOW JONES"]')).toContainText('48,100.00');
  await page.clock.setFixedTime(new Date('2026-12-31T01:12:10+05:30'));
  await page.click('[data-symbol="S&P 500"]');
  await expect(page.locator('#mc-title')).toHaveText('S&P 500');
  await expect(page.locator('#mc-chart canvas').first()).toBeVisible(); // there is no chart to read until its candles arrive
  await expect.poll(async () => (await chart(page)).bars).toBe(141);
  const got = await page.evaluate(() => {
    const c = (window as unknown as { _pfChartCanvas: { marketAxes: { breaks: number }; marketTags: { countdown: string } } })._pfChartCanvas;
    return { breaks: c.marketAxes.breaks, countdown: c.marketTags.countdown };
  });
  // One new session, not two days a night; and the 01:10 bar has 2:50 left.
  expect(got).toEqual({ breaks: 1, countdown: '02:50' });
});

test('a failed load says so and offers another try', async ({ page }) => {
  await open(page);
  await page.unroute('**/api/market-charts/candles**');
  await page.route('**/api/market-charts/candles**', (route) => route.fulfill({ status: 424, json: { success: false, error: { code: 424, detail: 'NIFTY 50 candles did not load.' } } }));
  await page.reload();
  await expect(page.locator('#mc-message')).toContainText('did not load');
  await expect(page.locator('#mc-message button')).toBeVisible();
});

test('on a phone nothing runs off the side', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await expect(page.locator('#mc-watch')).toBeHidden();
  await page.click('#mc-ind-btn');
  const menu = (await page.locator('#mc-ind').boundingBox())!;
  expect(menu.x).toBeGreaterThanOrEqual(0);
  expect(menu.x + menu.width).toBeLessThanOrEqual(390);
  await page.click('#mc-ind [data-gear="pivots"]');
  await page.getByRole('tab', { name: 'Style' }).click();
  const sheet = (await page.locator('#mc-settings').boundingBox())!;
  expect(sheet.x).toBeGreaterThanOrEqual(0);
  expect(sheet.x + sheet.width).toBeLessThanOrEqual(390);
  expect(await page.locator('#mc-settings-body').evaluate((n) => n.scrollWidth - n.clientWidth)).toBe(0);
  await page.click('#mc-settings-ok');
  await page.click('[data-tool="text"]');
  const area = (await page.locator('#mc-chart').boundingBox())!;
  await page.mouse.click(area.x + 100, area.y + 300);
  await expect(page.locator('#mc-draw-bar input')).toBeFocused();
  await page.keyboard.type('Gap');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.click('#mc-watch-btn');
  await page.locator('[data-symbol="BANKNIFTY"]').click();
  await expect(page.locator('#mc-title')).toHaveText('BANKNIFTY');
  await expect(page.locator('#mc-watch')).toBeHidden();
});
