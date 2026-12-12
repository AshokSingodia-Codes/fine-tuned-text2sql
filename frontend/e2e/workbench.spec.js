import { test, expect } from '@playwright/test';
import path from 'node:path';

const SCREENSHOT_DIR = path.resolve(process.cwd(), '..', 'docs', 'screenshots');

test('Workbench E2E: connect, schema tree, query, SQL explain, CSV export, history, and error states', async ({ page }) => {
  await page.goto('/');

  // 1. Main Workbench layout & Local model badge
  await expect(page.getByRole('heading', { name: /Text-to-SQL Workbench/i })).toBeVisible();
  await expect(page.getByText('Local model')).toBeVisible();
  await expect(page.getByLabel('Database schema explorer')).toBeVisible();

  // 2. Open Connection Modal, test bad DB error, then test & save valid SQLite Chinook
  await page.getByRole('button', { name: /Connect/i }).first().click();
  await expect(page.getByRole('dialog')).toBeVisible();

  // Test unreachable DB host/port -> error state without leaking password
  await page.getByLabel('Database Type').selectOption('postgres');
  await page.getByLabel('Host', { exact: true }).fill('127.0.0.1');
  await page.getByLabel('Port', { exact: true }).fill('59999');
  await page.getByLabel('Database Name', { exact: true }).fill('chinook');
  await page.getByLabel('Username', { exact: true }).fill('t2s_user');
  await page.getByLabel('Password', { exact: true }).fill('SuperSecretPw99!');
  await page.getByRole('button', { name: /Test Connection/i }).click();
  await expect(page.getByText(/Connection failed:/i)).toBeVisible({ timeout: 15_000 });
  const modalBody = await page.getByRole('dialog').innerText();
  expect(modalBody).not.toContain('SuperSecretPw99!');

  // Switch to SQLite Chinook, test & save
  await page.getByLabel('Database Type').selectOption('sqlite');
  await page.getByLabel('Connection Name').fill('chinook_e2e');
  await page.getByLabel('SQLite File Path').fill('db/seeds/chinook.sqlite');
  await page.getByRole('button', { name: /Test Connection/i }).click();
  await expect(page.getByText(/Connected to sqlite \(11 tables found\)/i)).toBeVisible();
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, 'workbench_connect_modal.png') });

  await page.getByRole('button', { name: /Save & Connect/i }).click();
  await expect(page.getByRole('dialog')).toBeHidden();

  // 3. Schema Tree expands tables & columns
  await expect(page.getByRole('button', { name: 'Artist' })).toBeVisible();
  await expect(page.getByText('ArtistId')).toBeVisible();

  // 4. Ask a question -> SQL, Restated explanation, Results Grid, CSV export
  const textarea = page.locator('textarea');
  await textarea.fill('How many artists are in the database?');
  await page.locator('form button[type="submit"]').last().click();

  await expect(page.getByText(/✓ Query Allowed/i)).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText(/Restated:/i)).toBeVisible();
  await expect(page.getByText('Query Results')).toBeVisible();
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, 'workbench_results.png'), fullPage: true });

  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('button', { name: /Export CSV/i }).click(),
  ]);
  expect(download.suggestedFilename()).toBe('text2sql_results.csv');

  // 5. Recent Queries History visible
  await expect(page.getByText(/Recent Queries/i)).toBeVisible();

  // 6. Blocked query -> verify /v1/sql/validate blocks DROP TABLE and UI displays blocked state
  const valRes = await page.request.post('/v1/sql/validate', {
    data: { sql: 'DROP TABLE Track;' },
  });
  const valJson = await valRes.json();
  expect(valJson.allowed).toBe(false);

  await page.route('**/v1/query', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        request_id: 'e2e_blk',
        db_id: 'chinook_e2e',
        question: 'DROP TABLE Track;',
        sql: 'DROP TABLE Track;',
        allowed: false,
        reasons: valJson.reasons,
        attempts: [{ attempt_index: 0, sql: 'DROP TABLE Track;', status: 'blocked_by_policy' }],
        columns: [],
        rows: [],
        row_count: 0,
        truncated: false,
        retried: false,
        timings_ms: { total_ms: 1.0 },
      }),
    });
  });
  await textarea.fill('DROP TABLE Track;');
  await page.locator('form button[type="submit"]').last().click();
  await expect(page.getByText(/Query blocked for safety/i)).toBeVisible({ timeout: 15_000 });
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, 'workbench_blocked.png') });
});

test('Workbench PG & MySQL live container E2E (runs when T2S_TEST_PG_URL/MYSQL_URL set)', async ({ page }) => {
  const pgUrl = process.env.T2S_TEST_PG_URL || '';
  const myUrl = process.env.T2S_TEST_MYSQL_URL || '';
  test.skip(!pgUrl || !myUrl, 'T2S_TEST_PG_URL / T2S_TEST_MYSQL_URL not set locally');

  await page.goto('/');
  for (const [label, rawUrl, dbType] of [
    ['pg_e2e', pgUrl, 'postgres'],
    ['mysql_e2e', myUrl, 'mysql'],
  ]) {
    const u = new URL(rawUrl);
    await page.getByRole('button', { name: /Connect/i }).first().click();
    await page.getByLabel('Connection Name').fill(label);
    await page.getByLabel('Database Type').selectOption(dbType);
    await page.getByLabel('Host', { exact: true }).fill(u.hostname);
    await page.getByLabel('Port', { exact: true }).fill(u.port || (dbType === 'postgres' ? '5432' : '3306'));
    await page.getByLabel('Database Name', { exact: true }).fill(u.pathname.replace(/^\//, ''));
    await page.getByLabel('Username', { exact: true }).fill(decodeURIComponent(u.username));
    await page.getByLabel('Password', { exact: true }).fill(decodeURIComponent(u.password));
    await page.getByRole('button', { name: /Test Connection/i }).click();
    await expect(page.getByText(/Read-Only Account Recommended:/i)).toBeVisible({ timeout: 15_000 });
    if (dbType === 'postgres') {
      await page.screenshot({ path: path.join(SCREENSHOT_DIR, 'workbench_pg_warning.png') });
    }
    await page.getByRole('button', { name: /Save & Connect/i }).click();
    await expect(page.getByRole('dialog')).toBeHidden();
  }
});
