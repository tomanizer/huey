import { EventEmitter } from '../../util/event/EventEmitter.js';
import { RemoteDatasourceConfig } from './RemoteDatasourceConfig.js';

/**
 * RemoteDatasource: fetches schema and query results from QueryService.
 * Use with RemoteDatasourceConfig. Implements getId(), getType(), getManagedConnection()
 * for compatibility with Huey; connection exposes getSchema(), fetchTuples(), fetchCells(), fetchPicklist().
 */

/** Default date when none set (matches common sample data: 2026-03-01). */
const DEFAULT_SINGLE_DATE = '2026-03-01';

/**
 * Normalize date_range to backend shape: { type: 'single', date } or { type: 'range', start, end }.
 * Handles from/to vs start/end and ensures valid YYYY-MM-DD.
 */
function normalizeDateRange(dateRange) {
  if (!dateRange || typeof dateRange !== 'object') {
    return { type: 'single', date: DEFAULT_SINGLE_DATE };
  }
  const type = dateRange.type === 'range' ? 'range' : 'single';
  if (type === 'range') {
    const start = dateRange.start ?? dateRange.from;
    const end = dateRange.end ?? dateRange.to;
    const s = typeof start === 'string' && start ? start.slice(0, 10) : DEFAULT_SINGLE_DATE;
    const e = typeof end === 'string' && end ? end.slice(0, 10) : s;
    return { type: 'range', start: s, end: e };
  }
  const d = dateRange.date;
  const date = typeof d === 'string' && d ? d.slice(0, 10) : DEFAULT_SINGLE_DATE;
  const compareDate = dateRange.compare_date;
  if (dateRange.type === 'compare' && typeof compareDate === 'string' && compareDate) {
    return { type: 'compare', date, compare_date: compareDate.slice(0, 10) };
  }
  return { type: 'single', date };
}

function buildRequestBody(dateRange, query) {
  const body = {
    ...(query || {})
  };
  if (dateRange) {
    body.date_range = normalizeDateRange(dateRange);
  }
  return body;
}

function buildDatasetPath(datasource, suffix) {
  const baseUrl = datasource.getBaseUrl();
  const datasetId = datasource.getDatasetId();
  return `${baseUrl}/api/v1/datasets/${encodeURIComponent(datasetId)}${suffix}`;
}

function sanitizeHeaderValue(value) {
  return value.replace(/[\r\n]+/g, '');
}

function buildHeaders(datasource, includeJson, clientContext) {
  const headers = {};
  if (includeJson) {
    headers['Content-Type'] = 'application/json';
  }
  const apiKey = datasource.getApiKey && datasource.getApiKey();
  if (apiKey) {
    headers['X-API-Key'] = apiKey;
  }
  if (clientContext && typeof clientContext.request_id === 'string' && clientContext.request_id) {
    headers['X-Request-ID'] = sanitizeHeaderValue(clientContext.request_id);
  }
  if (clientContext && typeof clientContext.huey_version === 'string' && clientContext.huey_version) {
    headers['X-Client-Version'] = sanitizeHeaderValue(clientContext.huey_version);
  }
  return headers;
}

class RemoteConnection {
  #datasource;
  #abortController = null;
  #state = 'queried';

  constructor(datasource) {
    this.#datasource = datasource;
  }

  getConnectionId() {
    return 'remote';
  }

  getState() {
    return this.#state;
  }

  getSchema() {
    const url = buildDatasetPath(this.#datasource, '/schema');
    this.#abortController = new AbortController();
    return fetch(url, {
      signal: this.#abortController.signal,
      headers: buildHeaders(this.#datasource, false)
    }).then((res) => {
      if (!res.ok) {
        return res.json().then((body) => {
          const msg = body?.message || body?.detail || res.statusText;
          const details = body?.details?.errors ? ` ${JSON.stringify(body.details.errors)}` : '';
          const err = new Error(msg + details || 'Schema request failed');
          err.status = res.status;
          throw err;
        }).catch((e) => {
          if (e instanceof Error && e.status) throw e;
          throw new Error(res.statusText || 'Schema request failed');
        });
      }
      return res.json();
    });
  }

  fetchTuples(dateRange, query, clientContext) {
    const requestBody = buildRequestBody(dateRange, query);
    this.#abortController = new AbortController();
    return fetch(buildDatasetPath(this.#datasource, '/query/tuples'), {
      method: 'POST',
      headers: buildHeaders(this.#datasource, true, clientContext),
      body: JSON.stringify(requestBody),
      signal: this.#abortController.signal
    }).then((res) => {
      if (!res.ok) {
        return res.json().then((body) => {
          const msg = body?.message || body?.detail || res.statusText;
          const details = body?.details?.errors ? ` ${JSON.stringify(body.details.errors)}` : '';
          const err = new Error(msg + details || 'Tuples request failed');
          err.status = res.status;
          throw err;
        }).catch((e) => {
          if (e instanceof Error && e.status) throw e;
          throw new Error(res.statusText || 'Tuples request failed');
        });
      }
      return res.json();
    });
  }

  fetchCells(dateRange, query, clientContext) {
    const requestBody = buildRequestBody(dateRange, query);
    this.#abortController = new AbortController();
    return fetch(buildDatasetPath(this.#datasource, '/query/cells'), {
      method: 'POST',
      headers: buildHeaders(this.#datasource, true, clientContext),
      body: JSON.stringify(requestBody),
      signal: this.#abortController.signal
    }).then((res) => {
      if (!res.ok) {
        return res.json().then((body) => {
          const msg = body?.message || body?.detail || res.statusText;
          const details = body?.details?.errors ? ` ${JSON.stringify(body.details.errors)}` : '';
          const err = new Error(msg + details || 'Cells request failed');
          err.status = res.status;
          throw err;
        }).catch((e) => {
          if (e instanceof Error && e.status) throw e;
          throw new Error(res.statusText || 'Cells request failed');
        });
      }
      return res.json();
    });
  }

  fetchPicklist(dateRange, query, clientContext) {
    const requestBody = buildRequestBody(dateRange, query);
    this.#abortController = new AbortController();
    return fetch(buildDatasetPath(this.#datasource, '/query/members'), {
      method: 'POST',
      headers: buildHeaders(this.#datasource, true, clientContext),
      body: JSON.stringify(requestBody),
      signal: this.#abortController.signal
    }).then((res) => {
      if (!res.ok) {
        return res.json().then((body) => {
          const msg = body?.message || body?.detail || res.statusText;
          const details = body?.details?.errors ? ` ${JSON.stringify(body.details.errors)}` : '';
          const err = new Error(msg + details || 'Picklist request failed');
          err.status = res.status;
          throw err;
        }).catch((e) => {
          if (e instanceof Error && e.status) throw e;
          throw new Error(res.statusText || 'Picklist request failed');
        });
      }
      return res.json();
    });
  }

  query() {
    return Promise.reject(new Error('Remote datasource does not support SQL; use fetchTuples, fetchCells, or fetchPicklist.'));
  }

  cancelPendingQuery() {
    if (this.#abortController) {
      this.#state = 'canceled';
      this.#abortController.abort();
      this.#abortController = null;
    }
    return Promise.resolve();
  }
}

export class RemoteDatasource extends EventEmitter {
  #baseUrl;
  #datasetId;
  #apiKey;
  #id;
  #displayName;
  #timeDimension;
  #connection;

  constructor(config) {
    if (typeof EventEmitter === 'undefined') {
      throw new Error('RemoteDatasource requires EventEmitter');
    }
    if (!RemoteDatasourceConfig.isRemoteDatasourceConfig(config)) {
      throw new Error('Invalid remote datasource config');
    }
    super(['destroy', 'change']);
    this.#baseUrl = config.baseUrl.replace(/\/$/, '');
    this.#datasetId = config.datasetId;
    this.#apiKey = config.apiKey;
    this.#id = config.id || `remote:${this.#baseUrl}:${this.#datasetId}`;
    this.#displayName = config.displayName;
    this.#timeDimension = config.timeDimension;
    this.#connection = new RemoteConnection(this);
  }

  getType() {
    return RemoteDatasourceConfig.REMOTE_DATASOURCE_TYPE;
  }

  getId() {
    return this.#id;
  }

  getBaseUrl() {
    return this.#baseUrl;
  }

  getDatasetId() {
    return this.#datasetId;
  }

  getApiKey() {
    return this.#apiKey;
  }

  getDisplayName() {
    return this.#displayName;
  }

  /** @returns {{field: string, min?: string, max?: string}|undefined} */
  getTimeDimension() {
    return this.#timeDimension;
  }

  /** Date scope to start with: the latest available date, if known. */
  getDefaultDateRange() {
    const max = this.#timeDimension && this.#timeDimension.max;
    return max ? { type: 'single', date: max } : undefined;
  }

  getManagedConnection() {
    return this.#connection;
  }

  getSchema() {
    return this.#connection.getSchema();
  }

  getRejects() {
    return Promise.resolve();
  }

  destroy() {
    this.fireEvent('destroy', {});
  }
}
