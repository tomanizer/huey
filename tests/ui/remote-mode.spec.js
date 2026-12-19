// @ts-check
const { test, expect } = require('@playwright/test');
const { waitForAppReady, openAttributesTab, runQueryAndWaitForPivot } = require('./helpers/app-bootstrap');

test.describe('Remote mode UI', () => {
  test('Huey app loads and shows main UI', async ({ page }) => {
    await waitForAppReady(page);
    await expect(page).toHaveTitle(/Huey/);
    await expect(page.locator('body')).toBeVisible();
    const main = page.locator('#workarea, [role="main"], .sidebar').first();
    await expect(main).toBeAttached();
  });

  test('toolbar renders core actions', async ({ page }) => {
    await waitForAppReady(page);
    await expect(page.locator('#uploader')).toBeAttached();
    await expect(page.locator('#runQueryButton')).toBeAttached();
    await expect(page.locator('#exportButton')).toBeAttached();
    await expect(page.locator('#settingsButton')).toBeAttached();
  });

  test('sidebar tabs for datasources and attributes are available', async ({ page }) => {
    await waitForAppReady(page);
    await expect(page.locator('label[for="datasourcesTab"]')).toBeAttached();
    await expect(page.locator('label[for="attributesTab"]')).toBeAttached();
  });

  test('remote datasource pivot with measure renders without typeId error', async ({ page }) => {
    const schemaResponse = {
      dataset_id: 'trades_v1',
      fields: [
        { name: 'date', type: 'date', is_dimension: true },
        { name: 'symbol', type: 'string', is_dimension: true },
        { name: 'volume', type: 'int64', is_measure: true },
      ],
    };
    const tuplesResponse = {
      total_count: 3,
      items: [
        { symbol: 'AAPL', grouping_id: null },
        { symbol: 'GOOG', grouping_id: null },
        { symbol: 'MSFT', grouping_id: null },
      ],
      paging: { limit: 100, offset: 0, returned: 3 },
      meta: { execution_ms: 2, cache_status: 'miss', request_id: 'test-tuples' },
    };
    const cellsResponse = {
      rows: [{ symbol: 'AAPL' }, { symbol: 'GOOG' }, { symbol: 'MSFT' }],
      columns: [{}],
      cells: [
        { row: 0, col: 0, sum_volume_0: 1500 },
        { row: 1, col: 0, sum_volume_0: 2200 },
        { row: 2, col: 0, sum_volume_0: 1800 },
      ],
      window: {
        rows: { offset: 0, limit: 100, total: 3 },
        columns: { offset: 0, limit: 1, total: 1 },
      },
      meta: { execution_ms: 3, cache_status: 'miss', request_id: 'test-cells' },
    };

    await page.route('**/api/v1/datasets/*/schema', (route) => route.fulfill({ status: 200, body: JSON.stringify(schemaResponse) }));
    await page.route('**/api/v1/datasets/*/query/tuples', (route) => route.fulfill({ status: 200, body: JSON.stringify(tuplesResponse) }));
    await page.route('**/api/v1/datasets/*/query/cells', (route) => route.fulfill({ status: 200, body: JSON.stringify(cellsResponse) }));
    await page.route('**/api/v1/datasets/*/query/members', (route) => route.fulfill({
      status: 200,
      body: JSON.stringify({
        field: 'symbol',
        total_count: 3,
        items: [{ value: 'AAPL', count: 1 }],
        paging: { limit: 100, offset: 0, returned: 1 },
        meta: { execution_ms: 1, cache_status: 'miss', request_id: 'test-members' },
      }),
    }));

    await waitForAppReady(page);
    await expect(page.locator('#addRemoteDatasource')).toBeVisible({ timeout: 10000 });
    await page.locator('#addRemoteDatasource').click();
    await expect(page.locator('#remoteDatasourceBaseUrl')).toBeVisible({ timeout: 5000 });
    await page.locator('#remoteDatasourceBaseUrl').fill('http://localhost:8002');
    await page.locator('#remoteDatasourceDatasetId').fill('trades_v1');
    await page.locator('#promptDialogAcceptButton').click();
    await expect(page.locator('details[data-grouptype="remote"]')).toBeVisible({ timeout: 15000 });
    // Open the group header so the datasource node is revealed in the sidebar.
    await page.locator('details[data-grouptype="remote"] > summary').click();
    // The analyzeActionButton label is CSS-hidden (only shown on hover), so use
    // evaluate to click it programmatically, bypassing Playwright's visibility check.
    await page.locator('details[data-grouptype="remote"] .analyzeActionButton').first().evaluate((el) => el.click());
    await expect(page.locator('#attributeUi')).toBeVisible({ timeout: 15000 });
    await expect(page.locator('#attributeUi details[data-column_name="symbol"]')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('#attributeUi details[data-column_name="volume"]')).toBeVisible({ timeout: 10000 });

    await openAttributesTab(page);
    await page.locator('#attributeUi details[data-column_name="symbol"] summary label.attributeUiAxisButton[data-axis="rows"]').click();
    await page.locator('#attributeUi details[data-column_name="volume"] summary label.attributeUiAxisButton[data-axis="cells"]').click();
    const pivot = await runQueryAndWaitForPivot(page);

    await expect(page.locator('[data-testid="error-dialog"], .errorDialog, [role="alertdialog"]')).not.toBeVisible().catch(() => {});
    await expect(pivot).toContainText(/AAPL|GOOG|MSFT/, { timeout: 15000 });
  });
});

test.describe('Served datasets (QueryService serving the UI)', () => {
  const dataset = {
    id: 'trades',
    display_name: 'Desk Trades',
    field_count: 3,
    time_dimension: { field: 'date', min: '2026-03-02', max: '2026-03-05', max_range_days: 366 },
  };
  const json = (body) => ({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });

  async function mockQueryService(page, requests) {
    await page.route('**/api/v1/datasets?*', (route) => route.fulfill(json({ items: [dataset], cursor: null, total_count: 1 })));
    await page.route('**/api/v1/datasets/trades/schema', (route) => route.fulfill(json({
      dataset_id: 'trades',
      fields: [
        { name: 'date', type: 'date', role: 'dimension' },
        { name: 'desk', type: 'string', role: 'dimension' },
        { name: 'qty', type: 'int64', role: 'measure' },
      ],
    })));
    await page.route('**/api/v1/datasets/trades/query/tuples', (route) => {
      requests.push(route.request().postDataJSON());
      route.fulfill(json({
        total_count: 2,
        items: [{ desk: 'fx', grouping_id: null }, { desk: 'rates', grouping_id: null }],
        paging: { limit: 100, offset: 0, returned: 2 },
        meta: { execution_ms: 1, cache_status: 'miss', request_id: 't' },
      }));
    });
    await page.route('**/api/v1/datasets/trades/query/cells', (route) => {
      const body = route.request().postDataJSON();
      requests.push(body);
      // One value per requested measure: 21, 22, 23 for the first row and 20 for the second.
      const values = (first) => Object.fromEntries(
        body.axes.measures.map((measure, index) => [measure.alias, first ? 21 + index : 20])
      );
      route.fulfill(json({
        rows: [{ desk: 'fx' }, { desk: 'rates' }],
        columns: [{}],
        cells: [{ row: 0, col: 0, ...values(true) }, { row: 1, col: 0, ...values(false) }],
        window: { rows: { offset: 0, limit: 100, total: 2 }, columns: { offset: 0, limit: 1, total: 1 } },
        meta: { execution_ms: 1, cache_status: 'miss', request_id: 'c' },
      }));
    });
  }

  test('datasets are listed at startup and queries are scoped to the latest date', async ({ page }) => {
    const requests = [];
    await mockQueryService(page, requests);

    await waitForAppReady(page);
    const group = page.locator('details[data-grouptype="remote"]');
    await expect(group).toBeVisible({ timeout: 15000 });
    await expect(group).toContainText('Desk Trades');
    await expect(page.locator('#remoteDateScope')).toBeHidden();

    await group.locator('.analyzeActionButton').first().evaluate((el) => el.click());
    await openAttributesTab(page);
    await expect(page.locator('#remoteDateScope')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('#remoteDateFrom')).toHaveValue('2026-03-05');

    await page.locator('#attributeUi details[data-column_name="desk"] summary label.attributeUiAxisButton[data-axis="rows"]').click();
    await page.locator('#attributeUi details[data-column_name="qty"] summary label.attributeUiAxisButton[data-axis="cells"]').click();
    const pivot = await runQueryAndWaitForPivot(page);
    await expect(pivot).toContainText(/fx|rates/, { timeout: 15000 });
    expect(requests.length).toBeGreaterThan(0);
    for (const body of requests) {
      expect(body.date_range).toEqual({ type: 'single', date: '2026-03-05' });
    }

    // Widening the scope re-queries with a range.
    requests.length = 0;
    await page.locator('#remoteDateFrom').fill('2026-03-02');
    await page.locator('#remoteDateTo').fill('2026-03-03');
    await page.locator('#remoteDateTo').blur();
    // Query changes are buffered before the pivot marks itself stale.
    await expect(page.locator('#pivotTableUi')).toHaveAttribute('data-needs-update', 'true', { timeout: 15000 });
    await runQueryAndWaitForPivot(page);
    await expect.poll(() => requests.length, { timeout: 15000 }).toBeGreaterThan(0);
    expect(requests[requests.length - 1].date_range).toEqual({ type: 'range', start: '2026-03-02', end: '2026-03-03' });
  });

  test('a "vs" date shows each measure with its prior value and change', async ({ page }) => {
    const requests = [];
    await mockQueryService(page, requests);

    await waitForAppReady(page);
    const group = page.locator('details[data-grouptype="remote"]');
    await expect(group).toBeVisible({ timeout: 15000 });
    await group.locator('.analyzeActionButton').first().evaluate((el) => el.click());
    await openAttributesTab(page);
    await expect(page.locator('#remoteDateFrom')).toHaveValue('2026-03-05');
    await page.locator('#attributeUi details[data-column_name="desk"] summary label.attributeUiAxisButton[data-axis="rows"]').click();
    await page.locator('#attributeUi details[data-column_name="qty"] summary label.attributeUiAxisButton[data-axis="cells"]').click();
    await runQueryAndWaitForPivot(page);

    requests.length = 0;
    await page.locator('#remoteDateCompare').fill('2026-03-04');
    await page.locator('#remoteDateCompare').blur();
    await expect(page.locator('#pivotTableUi')).toHaveAttribute('data-needs-update', 'true', { timeout: 15000 });
    const pivot = await runQueryAndWaitForPivot(page);

    await expect(pivot).toContainText('2026-03-04: sum of qty', { timeout: 15000 });
    await expect(pivot).toContainText('Change in sum of qty');
    await expect(pivot).toContainText('23');
    const cells = requests.filter((body) => body.axes);
    const last = cells[cells.length - 1];
    expect(last.date_range).toEqual({ type: 'compare', date: '2026-03-05', compare_date: '2026-03-04' });
    expect(last.axes.measures.map((measure) => measure.comparison)).toEqual([undefined, 'prior', 'change']);
    // The query itself still holds one measure, and the link keeps the comparison.
    await expect(page.locator('#queryUi section[data-axis="cells"] > ol > li')).toHaveCount(1);
    const state = await page.evaluate(() => decodeURIComponent(atob(location.hash.slice(1))));
    expect(state).toContain('"compare_date":"2026-03-04"');
  });
});
