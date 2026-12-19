import { RemoteDatasource } from './RemoteDatasource.js';
import { RemoteDatasourceConfig } from './RemoteDatasourceConfig.js';

/**
 * Discovery of datasets served by a QueryService instance.
 * Used at startup when Huey is served by QueryService itself
 * (`python -m server serve`), and when a remote dataset is added by hand.
 */

const DATASETS_PATH = '/api/v1/datasets';

async function fetchJson(url, fetchFn) {
  const response = await fetchFn(url, { headers: { Accept: 'application/json' } });
  if (!response.ok) {
    return undefined;
  }
  const contentType = response.headers && response.headers.get && response.headers.get('content-type');
  // A plain static server answers unknown paths with an HTML page.
  if (contentType && contentType.indexOf('json') === -1) {
    return undefined;
  }
  return response.json();
}

function toDatasource(baseUrl, dataset) {
  const config = RemoteDatasourceConfig.createRemoteDatasourceConfig({
    baseUrl: baseUrl,
    datasetId: dataset.id,
    displayName: dataset.display_name,
    timeDimension: dataset.time_dimension
  });
  return new RemoteDatasource(config);
}

/**
 * List the datasets a QueryService offers as RemoteDatasource instances.
 * Resolves to an empty array when there is no QueryService at baseUrl.
 *
 * @param {string} baseUrl
 * @param {typeof fetch} [fetchFn]
 * @returns {Promise<RemoteDatasource[]>}
 */
export async function discoverRemoteDatasources(baseUrl, fetchFn) {
  const doFetch = fetchFn || fetch;
  const root = baseUrl.replace(/\/$/, '');
  const datasources = [];
  let cursor;
  try {
    do {
      const query = cursor ? `?limit=200&cursor=${encodeURIComponent(cursor)}` : '?limit=200';
      const page = await fetchJson(`${root}${DATASETS_PATH}${query}`, doFetch);
      if (!page || !Array.isArray(page.items)) {
        break;
      }
      page.items
        .filter((dataset) => dataset && typeof dataset.id === 'string' && dataset.id)
        .forEach((dataset) => datasources.push(toDatasource(root, dataset)));
      cursor = page.cursor;
    } while (cursor);
  } catch (error) {
    console.warn('Remote dataset discovery failed.', error);
  }
  return datasources;
}

/**
 * Build a RemoteDatasource for one dataset, with its caption and time
 * dimension when the service reports them.
 *
 * @param {string} baseUrl
 * @param {string} datasetId
 * @param {typeof fetch} [fetchFn]
 * @returns {Promise<RemoteDatasource>}
 */
export async function describeRemoteDatasource(baseUrl, datasetId, fetchFn) {
  const doFetch = fetchFn || fetch;
  const root = baseUrl.replace(/\/$/, '');
  let dataset;
  try {
    dataset = await fetchJson(`${root}${DATASETS_PATH}/${encodeURIComponent(datasetId)}`, doFetch);
  } catch (error) {
    console.warn('Remote dataset lookup failed.', error);
  }
  return toDatasource(root, Object.assign({}, dataset, { id: datasetId }));
}

/**
 * True when the page's own origin is a QueryService offering datasets,
 * i.e. Huey was started with `python -m server serve`.
 *
 * @param {string} origin
 * @param {string} protocol
 * @param {typeof fetch} [fetchFn]
 * @returns {Promise<boolean>}
 */
export async function isServedByQueryService(origin, protocol, fetchFn) {
  if (protocol !== 'http:' && protocol !== 'https:') {
    return false;
  }
  try {
    const page = await fetchJson(`${origin}${DATASETS_PATH}?limit=1`, fetchFn || fetch);
    return Boolean(page && Array.isArray(page.items) && page.items.length);
  } catch (_error) {
    return false;
  }
}
