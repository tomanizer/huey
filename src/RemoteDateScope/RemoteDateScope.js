import { byId } from '../util/dom/dom.js';

/**
 * Date scope control for remote (QueryService) datasources.
 *
 * Shown when the current datasource reports a time dimension. A new
 * datasource starts on its latest available date, so the first query reads
 * one day instead of the whole history.
 */

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

/**
 * @param {string} from
 * @param {string} to
 * @returns {{type: 'all'}|{type: 'single', date: string}|{type: 'range', start: string, end: string}}
 */
export function dateRangeFromInputs(from, to) {
  const start = ISO_DATE.test(from || '') ? from : '';
  const end = ISO_DATE.test(to || '') ? to : '';
  if (!start && !end) {
    return { type: 'all' };
  }
  if (!start || !end || start === end) {
    return { type: 'single', date: start || end };
  }
  return start < end
    ? { type: 'range', start: start, end: end }
    : { type: 'range', start: end, end: start };
}

/**
 * @param {Object|undefined} dateRange
 * @returns {{from: string, to: string}}
 */
export function inputsFromDateRange(dateRange) {
  if (dateRange && dateRange.type === 'single') {
    return { from: dateRange.date || '', to: '' };
  }
  if (dateRange && dateRange.type === 'range') {
    return { from: dateRange.start || '', to: dateRange.end || '' };
  }
  return { from: '', to: '' };
}

/** @returns {{field: string, min?: string, max?: string}|undefined} */
export function getTimeDimension(datasource) {
  if (!datasource || typeof datasource.getTimeDimension !== 'function') {
    return undefined;
  }
  return datasource.getTimeDimension();
}

/**
 * Give a datasource with a time dimension a date scope if it has none yet.
 * @returns {boolean} true when a default was applied
 */
export function applyDefaultDateRange(queryModel) {
  const datasource = queryModel.getDatasource();
  if (!getTimeDimension(datasource) || queryModel.getDateRange()) {
    return false;
  }
  const defaultRange = datasource.getDefaultDateRange && datasource.getDefaultDateRange();
  queryModel.setDateRange(defaultRange || { type: 'all' });
  return true;
}

export function initRemoteDateScope(queryModel) {
  const container = byId('remoteDateScope');
  const fromInput = byId('remoteDateFrom');
  const toInput = byId('remoteDateTo');
  if (!container || !fromInput || !toInput) {
    return;
  }

  function sync() {
    const timeDimension = getTimeDimension(queryModel.getDatasource());
    container.hidden = !timeDimension;
    if (!timeDimension) {
      return;
    }
    if (applyDefaultDateRange(queryModel)) {
      // setDateRange fired another change event, which runs sync again.
      return;
    }
    [fromInput, toInput].forEach((input) => {
      input.min = timeDimension.min || '';
      input.max = timeDimension.max || '';
    });
    const values = inputsFromDateRange(queryModel.getDateRange());
    fromInput.value = values.from;
    toInput.value = values.to;
    const available = timeDimension.min && timeDimension.max
      ? ` Available: ${timeDimension.min} to ${timeDimension.max}.`
      : '';
    container.title = `Dates to query, filtered on "${timeDimension.field}". Clear both for all dates.${available}`;
  }

  function onInput() {
    queryModel.setDateRange(dateRangeFromInputs(fromInput.value, toInput.value));
  }

  fromInput.addEventListener('change', onInput);
  toInput.addEventListener('change', onInput);
  queryModel.addEventListener('change', sync);
  sync();
}
