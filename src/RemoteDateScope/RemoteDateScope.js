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
 * @param {string} [compare] date to compare a single date against
 * @returns {{type: 'all'}|{type: 'single', date: string}|{type: 'range', start: string, end: string}
 *   |{type: 'compare', date: string, compare_date: string}}
 */
export function dateRangeFromInputs(from, to, compare) {
  const start = ISO_DATE.test(from || '') ? from : '';
  const end = ISO_DATE.test(to || '') ? to : '';
  const versus = ISO_DATE.test(compare || '') ? compare : '';
  if (!start && !end) {
    return { type: 'all' };
  }
  if (!start || !end || start === end) {
    const date = start || end;
    return versus && versus !== date
      ? { type: 'compare', date: date, compare_date: versus }
      : { type: 'single', date: date };
  }
  return start < end
    ? { type: 'range', start: start, end: end }
    : { type: 'range', start: end, end: start };
}

/**
 * @param {Object|undefined} dateRange
 * @returns {{from: string, to: string, compare: string}}
 */
export function inputsFromDateRange(dateRange) {
  if (dateRange && dateRange.type === 'single') {
    return { from: dateRange.date || '', to: '', compare: '' };
  }
  if (dateRange && dateRange.type === 'compare') {
    return { from: dateRange.date || '', to: '', compare: dateRange.compare_date || '' };
  }
  if (dateRange && dateRange.type === 'range') {
    return { from: dateRange.start || '', to: dateRange.end || '', compare: '' };
  }
  return { from: '', to: '', compare: '' };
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
  const compareInput = byId('remoteDateCompare');
  if (!container || !fromInput || !toInput || !compareInput) {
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
    [fromInput, toInput, compareInput].forEach((input) => {
      input.min = timeDimension.min || '';
      input.max = timeDimension.max || '';
    });
    const values = inputsFromDateRange(queryModel.getDateRange());
    fromInput.value = values.from;
    toInput.value = values.to;
    compareInput.value = values.compare;
    // A comparison is between two single dates, so it is off for a range or for all dates.
    compareInput.disabled = !values.from || Boolean(values.to);
    const available = timeDimension.min && timeDimension.max
      ? ` Available: ${timeDimension.min} to ${timeDimension.max}.`
      : '';
    container.title = `Dates to query, filtered on "${timeDimension.field}". Clear both for all dates. Set "vs" to compare one date against another: each measure then also shows its value on that date and the change.${available}`;
  }

  function onInput() {
    queryModel.setDateRange(dateRangeFromInputs(fromInput.value, toInput.value, compareInput.value));
  }

  fromInput.addEventListener('change', onInput);
  toInput.addEventListener('change', onInput);
  compareInput.addEventListener('change', onInput);
  queryModel.addEventListener('change', sync);
  sync();
}
