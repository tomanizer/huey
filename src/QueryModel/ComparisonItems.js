/**
 * Date-over-date comparison of measures.
 *
 * With a "compare" date range ({type: 'compare', date, compare_date}), every
 * measure that has a numeric result is shown three times: its value on the
 * date, its value on the comparison date, and the change between the two.
 * The extra items are derived here and are not part of the stored query.
 */

import { getDataTypeInfo } from '../util/sql/SQLHelper.js';

const COMPARABLE_AGGREGATORS = new Set([
  'sum', 'count', 'avg', 'min', 'max', 'distinct count', 'median', 'stdev', 'variance',
  'geomean', 'entropy', 'kurtosis', 'skewness', 'mad', 'count if true', 'count if false'
]);
// A count is a number whatever the column holds; a minimum of a text column is not.
const COUNT_AGGREGATORS = new Set(['count', 'distinct count', 'count if true', 'count if false']);

function isNumericColumn(axisItem) {
  return Boolean(axisItem.columnType && getDataTypeInfo(axisItem.columnType)?.isNumeric);
}

/** @returns {boolean} */
export function isCompareDateRange(dateRange) {
  return Boolean(dateRange && dateRange.type === 'compare' && dateRange.date && dateRange.compare_date);
}

/** @returns {boolean} */
export function isComparableItem(axisItem) {
  if (!axisItem || !axisItem.columnName || !axisItem.aggregator) {
    return false;
  }
  const aggregator = String(axisItem.aggregator).toLowerCase();
  return COMPARABLE_AGGREGATORS.has(aggregator)
    && (COUNT_AGGREGATORS.has(aggregator) || isNumericColumn(axisItem));
}

/**
 * @param {Object[]} cellsAxisItems the measures of the query
 * @param {Object|undefined} dateRange
 * @param {function(Object): string} getCaption
 * @returns {Object[]} the measures to fetch and show
 */
export function expandComparisonItems(cellsAxisItems, dateRange, getCaption) {
  if (!isCompareDateRange(dateRange)) {
    return cellsAxisItems;
  }
  return cellsAxisItems.flatMap((axisItem) => {
    if (!isComparableItem(axisItem)) {
      return [axisItem];
    }
    const caption = getCaption(axisItem);
    return [
      axisItem,
      Object.assign({}, axisItem, { comparison: 'prior', caption: `${dateRange.compare_date}: ${caption}` }),
      Object.assign({}, axisItem, { comparison: 'change', caption: `Change in ${caption}` })
    ];
  });
}
