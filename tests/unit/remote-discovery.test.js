import {
  describeRemoteDatasource,
  discoverRemoteDatasources,
  isServedByQueryService,
} from '../../src/DataSource/remote/RemoteDiscovery.js';
import { getCaptionForDatasource } from '../../src/DataSource/DataSourceExport.js';

vi.mock('../../src/SettingsDialog/SettingsDialog.js', () => ({ settings: { getSettings: () => ({}) } }));
vi.mock('../../src/PromptUi/PromptUi.js', () => ({ PromptUi: {} }));

function jsonResponse(body, status = 200, contentType = 'application/json') {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: (name) => (name.toLowerCase() === 'content-type' ? contentType : null) },
    json: async () => body,
  };
}

const TRADES = {
  id: 'trades',
  display_name: 'Trades',
  time_dimension: { field: 'date', min: '2026-03-02', max: '2026-03-05', max_range_days: 366 },
};

describe('RemoteDiscovery', () => {
  test('lists served datasets with caption, time dimension and default date', async () => {
    const fetchFn = vi.fn(async () => jsonResponse({ items: [TRADES, { id: 'positions' }], cursor: null }));

    const datasources = await discoverRemoteDatasources('http://host:8000/', fetchFn);

    expect(fetchFn.mock.calls[0][0]).toBe('http://host:8000/api/v1/datasets?limit=200');
    expect(datasources.map((ds) => ds.getId())).toEqual([
      'remote:http://host:8000:trades',
      'remote:http://host:8000:positions',
    ]);
    expect(getCaptionForDatasource(datasources[0])).toBe('Trades');
    expect(datasources[0].getTimeDimension()).toEqual({ field: 'date', min: '2026-03-02', max: '2026-03-05' });
    expect(datasources[0].getDefaultDateRange()).toEqual({ type: 'single', date: '2026-03-05' });
    expect(datasources[1].getTimeDimension()).toBeUndefined();
    expect(datasources[1].getDefaultDateRange()).toBeUndefined();
    expect(getCaptionForDatasource(datasources[1])).toBe('http://host:8000 — positions');
  });

  test('follows the pagination cursor', async () => {
    const fetchFn = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ items: [{ id: 'a' }], cursor: 'next page' }))
      .mockResolvedValueOnce(jsonResponse({ items: [{ id: 'b' }], cursor: null }));

    const datasources = await discoverRemoteDatasources('http://host', fetchFn);

    expect(fetchFn.mock.calls[1][0]).toBe('http://host/api/v1/datasets?limit=200&cursor=next%20page');
    expect(datasources.map((ds) => ds.getDatasetId())).toEqual(['a', 'b']);
  });

  test.each([
    ['a 404', async () => jsonResponse({}, 404)],
    ['an HTML fallback page', async () => jsonResponse('<html>', 200, 'text/html')],
    ['a network error', async () => { throw new TypeError('Failed to fetch'); }],
    ['an unexpected payload', async () => jsonResponse({ datasets: [] })],
  ])('finds nothing on %s', async (_name, fetchFn) => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});

    expect(await discoverRemoteDatasources('http://host', fetchFn)).toEqual([]);
    expect(await isServedByQueryService('http://host', 'http:', fetchFn)).toBe(false);
  });

  test('isServedByQueryService needs http(s) and at least one dataset', async () => {
    const some = vi.fn(async () => jsonResponse({ items: [TRADES] }));
    const none = vi.fn(async () => jsonResponse({ items: [] }));

    expect(await isServedByQueryService('http://host', 'http:', some)).toBe(true);
    expect(await isServedByQueryService('http://host', 'http:', none)).toBe(false);
    expect(await isServedByQueryService('null', 'file:', some)).toBe(false);
    expect(some).toHaveBeenCalledTimes(1);
  });

  test('describeRemoteDatasource picks up metadata and survives a failed lookup', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    const found = vi.fn(async () => jsonResponse(TRADES));
    const failing = vi.fn(async () => { throw new TypeError('Failed to fetch'); });

    const described = await describeRemoteDatasource('http://host', 'v1/trades', found);
    const bare = await describeRemoteDatasource('http://host', 'trades', failing);

    expect(found.mock.calls[0][0]).toBe('http://host/api/v1/datasets/v1%2Ftrades');
    expect(described.getDatasetId()).toBe('v1/trades');
    expect(described.getDefaultDateRange()).toEqual({ type: 'single', date: '2026-03-05' });
    expect(bare.getDatasetId()).toBe('trades');
    expect(bare.getTimeDimension()).toBeUndefined();
  });
});
