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

function payload(symbol: string, tf: string) {
  const candles = [];
  for (const [day, bars] of [['2026-12-29', 75], ['2026-12-30', 21]] as const) {
    for (let i = 0; i < bars; i++) {
      const o = 25100 + (i % 10) * 6;
      candles.push({ t: at(`${day}T09:15:00`) + i * 300, o, h: o + 12, l: o - 9, c: o + 5 });
    }
  }
  const levels = { P: 25120, TC: 25125, BC: 25115, PDH: 25166, PDL: 25091, R1: 25180, S1: 25070, 'R0.5': 25150, 'S0.5': 25095 };
  return {
    status: 'ok', symbol, label: symbol === 'NIFTY' ? 'NIFTY 50' : symbol, exchange: 'NSE', timeframe: tf,
    session: { open: '09:15', close: '15:30', exchange: 'NSE' }, market_open: true, stale: false, candles, candle_source: 'dhan',
    ema: candles.slice(19).map((b) => ({ t: b.t, price: b.c - 8 })),
    supertrend: candles.slice(10).map((b, i) => ({ t: b.t, v: i < 70 ? b.l - 20 : b.h + 20, d: i < 70 ? 1 : -1 })),
    flips: [{ t: candles[80].t, side: 'sell', price: candles[80].h + 20 }],
    sessions: [{ start: at('2026-12-30T09:15:00'), end: at('2026-12-30T15:29:00'), levels }],
    next_session: null, price: 25105, change: 5, pct: 0.02,
  };
}

async function open(page: Page, live: Record<string, number> = {}) {
  const asked: string[] = [];
  await page.route('**/api/market-charts/candles**', (route) => {
    const q = new URL(route.request().url()).searchParams;
    asked.push(q.toString());
    return route.fulfill({ json: payload(q.get('symbol')!, q.get('timeframe')!) });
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

type Chart = { data: { candles: { t: number; c: number }[]; drawings: unknown[] }; paint: { candles: number; overlays: number; ema: number }; marketTags: { tags: number; flips: number; countdown: string } };
const chart = (page: Page) => page.evaluate(() => {
  const c = (window as unknown as { _pfChartCanvas: Chart })._pfChartCanvas;
  return { last: c.data.candles[c.data.candles.length - 1], bars: c.data.candles.length, drawings: c.data.drawings.length, paint: c.paint, tags: c.marketTags };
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
  expect(got.paint.overlays).toBe(10); // nine levels and the EMA
  expect(got.tags.flips).toBe(1);
  expect(got.tags.countdown).not.toBe('');
  await page.click('#mc-ind-btn');
  await page.uncheck('[data-study="pivots"]');
  expect((await chart(page)).paint.overlays).toBe(8);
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
  await expect(page.locator('#mc-watch-list')).toContainText('M&M');
  await page.locator('[data-symbol="M&M"]').click();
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

test('a failed load says so and offers another try', async ({ page }) => {
  await open(page);
  await page.unroute('**/api/market-charts/candles**');
  await page.route('**/api/market-charts/candles**', (route) => route.fulfill({ status: 502, json: { detail: 'NIFTY 50 candles did not load.' } }));
  await page.reload();
  await expect(page.locator('#mc-message')).toContainText('did not load');
  await expect(page.locator('#mc-message button')).toBeVisible();
});

test('on a phone nothing runs off the side', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await expect(page.locator('#mc-watch')).toBeHidden();
  await page.click('#mc-watch-btn');
  await page.locator('[data-symbol="BANKNIFTY"]').click();
  await expect(page.locator('#mc-title')).toHaveText('BANKNIFTY');
  await expect(page.locator('#mc-watch')).toBeHidden();
});
