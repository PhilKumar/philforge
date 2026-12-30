import { test, expect, Page } from '@playwright/test';

// Phil, 2026-12-30: "after every entry signal, show on the site ... the time,
// live's strike and price, paper's strike and price, whether they match, and
// any price request Dhan refused".

const USERNAME = process.env.E2E_USERNAME || 'admin';
const PIN = process.env.E2E_PIN || '123456';

async function login(page: Page) {
  await page.goto('/app');
  await page.fill('#username-input', USERNAME);
  const pw = page.locator('#password-input');
  if (await pw.isVisible()) { await pw.fill(PIN); await page.click('#unlock-btn'); }
  else { for (const d of PIN.split('')) await page.click(`[data-val="${d}"]`); }
  await page.waitForSelector('.nav-tab', { timeout: 15_000 });
  await page.waitForFunction(() => !!(history.state && (history.state as { page?: string }).page));
}

test('the Live page shows the last signal, live beside paper', async ({ page }) => {
  const leg = { strike: 25750, option_type: 'PE', expiry: '2027-01-05', price: 246.9, fill: 0 };
  await page.route('**/api/engines/signal-reports', route => route.fulfill({ json: { reports: [{
    id: 'a', date: '2026-12-31', time: '09:20:01', side: 'PE', match: 'match', match_text: 'same strike, same price',
    books: [
      { mode: 'live', name: 'PE_Live', broker: 'Dhan', at: '09:20:01', status: 'bought', reason: '', legs: [{ ...leg, fill: 247.55 }] },
      { mode: 'paper', name: '<b>PE</b>', broker: '', at: '09:20:01', status: 'bought', reason: '', legs: [leg] },
    ],
    refused: [{ at: '09:20:02', mode: 'live', name: 'PE_Live', why: 'too many requests (429)' }],
  }] } }));
  await login(page);
  await page.evaluate(() => {
    const w = window as unknown as { showPage: (p: string, el?: Element | null) => void; startLiveMonitor?: () => void };
    w.showPage('live-page', document.getElementById('nav-live'));
    w.startLiveMonitor?.();
  });
  const cells = page.locator('.signal-report-table tbody tr').first().locator('td');
  await expect(cells.nth(0)).toContainText('09:20:01');
  await expect(cells.nth(1)).toContainText('25750 PE @ ₹246.90');
  await expect(cells.nth(1)).toContainText('PE_Live · Dhan: bought @ ₹247.55');
  await expect(cells.nth(2)).toContainText('<b>PE</b>: bought');
  await expect(cells.nth(3)).toContainText('Yes');
  await expect(cells.nth(4)).toContainText('too many requests (429)');
  await expect(page.locator('#signal-report-more')).toBeHidden();
});
