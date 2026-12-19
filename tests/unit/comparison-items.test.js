import { expandComparisonItems, isComparableItem, isCompareDateRange } from '../../src/QueryModel/ComparisonItems.js';
import { QueryAxisItem } from '../../src/QueryModel/QueryAxisItem.js';
import { RemoteQueryAdapter } from '../../src/DataSource/remote/RemoteQueryAdapter.js';

vi.mock('../../src/SettingsDialog/SettingsDialog.js', () => ({
  settings: { getSettings: () => ({}), assignSettings() {}, addEventListener() {}, removeEventListener() {} },
}));
vi.mock('../../src/ErrorDialog/ErrorDialog.js');

const COMPARE = { type: 'compare', date: '2026-01-09', compare_date: '2026-01-08' };
const caption = (item) => `${item.aggregator} of ${item.columnName}`;
const sumItem = { columnName: 'sensitivity', aggregator: 'sum', columnType: 'DOUBLE' };

describe('ComparisonItems', () => {
  test('only a complete compare date range is a comparison', () => {
    expect(isCompareDateRange(COMPARE)).toBe(true);
    expect(isCompareDateRange({ type: 'compare', date: '2026-01-09' })).toBe(false);
    expect(isCompareDateRange({ type: 'single', date: '2026-01-09' })).toBe(false);
    expect(isCompareDateRange(undefined)).toBe(false);
  });

  test('measures with a numeric result are comparable', () => {
    expect(isComparableItem(sumItem)).toBe(true);
    expect(isComparableItem({ columnName: 'sensitivity', aggregator: 'distinct count' })).toBe(true);
    expect(isComparableItem({ columnName: 'desk', aggregator: 'unique values' })).toBe(false);
    expect(isComparableItem({ columnName: 'desk' })).toBe(false);
  });

  test('without a comparison the items are returned as they are', () => {
    const items = [sumItem];
    expect(expandComparisonItems(items, { type: 'single', date: '2026-01-09' }, caption)).toBe(items);
    expect(expandComparisonItems(items, undefined, caption)).toBe(items);
  });

  test('a comparison adds the prior value and the change after each comparable measure', () => {
    const listItem = { columnName: 'desk', aggregator: 'unique values' };

    const expanded = expandComparisonItems([sumItem, listItem], COMPARE, caption);

    expect(expanded.map((item) => [item.columnName, item.comparison, item.caption])).toEqual([
      ['sensitivity', undefined, undefined],
      ['sensitivity', 'prior', '2026-01-08: sum of sensitivity'],
      ['sensitivity', 'change', 'Change in sum of sensitivity'],
      ['desk', undefined, undefined],
    ]);
    expect(expanded[0]).toBe(sumItem);
    expect(expanded[1].columnType).toBe('DOUBLE');
  });

  test('derived items have their own cell value key and id', () => {
    const [current, prior, change] = expandComparisonItems([sumItem], COMPARE, caption);
    const keys = [current, prior, change].map((item) => QueryAxisItem.getSqlForQueryAxisItem(item, '__data'));
    const ids = [current, prior, change].map((item) => QueryAxisItem.getIdForQueryAxisItem(item));

    expect(new Set(keys).size).toBe(3);
    expect(new Set(ids).size).toBe(3);
    expect(keys[1].startsWith(keys[0])).toBe(true);
  });

  test('the remote cells query asks for each side by name', () => {
    const queryModel = {
      getRowsAxis: () => ({ getItems: () => [] }),
      getColumnsAxis: () => ({ getItems: () => [] }),
      getFiltersAxis: () => ({ getItems: () => [] }),
    };

    const query = RemoteQueryAdapter.createRemoteCellsQuery(
      queryModel, 1, 1, expandComparisonItems([sumItem], COMPARE, caption)
    );

    expect(query.axes.measures.map((measure) => measure.comparison)).toEqual([undefined, 'prior', 'change']);
    expect(new Set(query.axes.measures.map((measure) => measure.alias)).size).toBe(3);
    expect(query.axes.measures.every((measure) => measure.field === 'sensitivity' && measure.aggregation === 'sum'))
      .toBe(true);
  });
});

describe('comparable measures need a numeric result', () => {
  test('min and max of text or dates are not compared', () => {
    expect(isComparableItem({ columnName: 'desk', aggregator: 'min', columnType: 'VARCHAR' })).toBe(false);
    expect(isComparableItem({ columnName: 'cob', aggregator: 'max', columnType: 'DATE' })).toBe(false);
    expect(isComparableItem({ columnName: 'qty', aggregator: 'max', columnType: 'DECIMAL(18,2)' })).toBe(true);
  });

  test('counts are compared whatever the column holds', () => {
    expect(isComparableItem({ columnName: 'desk', aggregator: 'distinct count', columnType: 'VARCHAR' })).toBe(true);
    expect(isComparableItem({ columnName: 'desk', aggregator: 'count', columnType: 'VARCHAR' })).toBe(true);
  });
});
