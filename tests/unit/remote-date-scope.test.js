import {
  applyDefaultDateRange,
  dateRangeFromInputs,
  initRemoteDateScope,
  inputsFromDateRange,
} from '../../src/RemoteDateScope/RemoteDateScope.js';
import { RemoteQueryAdapter } from '../../src/DataSource/remote/RemoteQueryAdapter.js';
import { serializeQueryModel } from '../../src/QueryModel/QuerySerializer.js';

vi.mock('../../src/SettingsDialog/SettingsDialog.js', () => ({
  settings: { getSettings: () => ({}), assignSettings() {}, addEventListener() {}, removeEventListener() {} },
}));
vi.mock('../../src/ErrorDialog/ErrorDialog.js');

function makeQueryModel(datasource, dateRange) {
  const handlers = [];
  return {
    dateRange,
    datasource,
    getDatasource() { return this.datasource; },
    getDateRange() { return this.dateRange; },
    setDateRange(value) {
      this.dateRange = value;
      handlers.forEach((handler) => handler());
    },
    addEventListener(_name, handler) { handlers.push(handler); },
    fireChange() { handlers.forEach((handler) => handler()); },
  };
}

function makeDatasource(timeDimension) {
  return {
    getTimeDimension: () => timeDimension,
    getDefaultDateRange: () => (timeDimension && timeDimension.max ? { type: 'single', date: timeDimension.max } : undefined),
  };
}

function mountControl() {
  document.body.innerHTML = `
    <span id="remoteDateScope" hidden>
      <input type="date" id="remoteDateFrom" />
      <input type="date" id="remoteDateTo" />
      <input type="date" id="remoteDateCompare" />
    </span>`;
  return {
    container: document.getElementById('remoteDateScope'),
    from: document.getElementById('remoteDateFrom'),
    to: document.getElementById('remoteDateTo'),
    compare: document.getElementById('remoteDateCompare'),
  };
}

function setInput(input, value) {
  input.value = value;
  input.dispatchEvent(new Event('change'));
}

describe('RemoteDateScope', () => {
  test.each([
    ['', '', { type: 'all' }],
    ['2026-03-05', '', { type: 'single', date: '2026-03-05' }],
    ['', '2026-03-05', { type: 'single', date: '2026-03-05' }],
    ['2026-03-05', '2026-03-05', { type: 'single', date: '2026-03-05' }],
    ['2026-03-02', '2026-03-05', { type: 'range', start: '2026-03-02', end: '2026-03-05' }],
    ['2026-03-05', '2026-03-02', { type: 'range', start: '2026-03-02', end: '2026-03-05' }],
    ['not a date', '', { type: 'all' }],
  ])('dateRangeFromInputs(%j, %j)', (from, to, expected) => {
    expect(dateRangeFromInputs(from, to)).toEqual(expected);
  });

  test('inputsFromDateRange is the inverse for every range type', () => {
    expect(inputsFromDateRange({ type: 'single', date: '2026-03-05' })).toEqual({ from: '2026-03-05', to: '', compare: '' });
    expect(inputsFromDateRange({ type: 'range', start: '2026-03-02', end: '2026-03-05' }))
      .toEqual({ from: '2026-03-02', to: '2026-03-05', compare: '' });
    expect(inputsFromDateRange({ type: 'all' })).toEqual({ from: '', to: '', compare: '' });
    expect(inputsFromDateRange(undefined)).toEqual({ from: '', to: '', compare: '' });
    expect(inputsFromDateRange({ type: 'compare', date: '2026-03-05', compare_date: '2026-03-04' }))
      .toEqual({ from: '2026-03-05', to: '', compare: '2026-03-04' });
  });

  test('a datasource with a known latest date starts scoped to that date', () => {
    const queryModel = makeQueryModel(makeDatasource({ field: 'date', min: '2026-03-02', max: '2026-03-05' }));

    expect(applyDefaultDateRange(queryModel)).toBe(true);
    expect(queryModel.dateRange).toEqual({ type: 'single', date: '2026-03-05' });
    expect(applyDefaultDateRange(queryModel)).toBe(false);
  });

  test('without a known latest date the default is all dates; without a time dimension, nothing', () => {
    const unknownRange = makeQueryModel(makeDatasource({ field: 'trade_date' }));
    const noTime = makeQueryModel(makeDatasource(undefined));
    const local = makeQueryModel({});

    applyDefaultDateRange(unknownRange);

    expect(unknownRange.dateRange).toEqual({ type: 'all' });
    expect(applyDefaultDateRange(noTime)).toBe(false);
    expect(applyDefaultDateRange(local)).toBe(false);
    expect(local.dateRange).toBeUndefined();
  });

  test('the control appears for a dated datasource, shows the default and bounds', () => {
    const { container, from, to } = mountControl();
    const queryModel = makeQueryModel(undefined);
    initRemoteDateScope(queryModel);
    expect(container.hidden).toBe(true);

    queryModel.datasource = makeDatasource({ field: 'date', min: '2026-03-02', max: '2026-03-05' });
    queryModel.fireChange();

    expect(container.hidden).toBe(false);
    expect(from.value).toBe('2026-03-05');
    expect(to.value).toBe('');
    expect(from.min).toBe('2026-03-02');
    expect(to.max).toBe('2026-03-05');
    expect(container.title).toContain('Available: 2026-03-02 to 2026-03-05');
  });

  test('editing the inputs updates the query model; clearing means all dates', () => {
    const { from, to } = mountControl();
    const queryModel = makeQueryModel(makeDatasource({ field: 'date', min: '2026-03-02', max: '2026-03-05' }));
    initRemoteDateScope(queryModel);

    setInput(from, '2026-03-02');
    expect(queryModel.dateRange).toEqual({ type: 'single', date: '2026-03-02' });

    setInput(to, '2026-03-03');
    expect(queryModel.dateRange).toEqual({ type: 'range', start: '2026-03-02', end: '2026-03-03' });

    // Clearing the start leaves the end as the single date, shown in the first input.
    setInput(from, '');
    expect(queryModel.dateRange).toEqual({ type: 'single', date: '2026-03-03' });
    expect(from.value).toBe('2026-03-03');

    setInput(from, '');
    expect(queryModel.dateRange).toEqual({ type: 'all' });
  });

  test('the control hides again for a datasource without a time dimension', () => {
    const { container } = mountControl();
    const queryModel = makeQueryModel(makeDatasource({ field: 'date', max: '2026-03-05' }));
    initRemoteDateScope(queryModel);
    expect(container.hidden).toBe(false);

    queryModel.datasource = {};
    queryModel.dateRange = undefined;
    queryModel.fireChange();

    expect(container.hidden).toBe(true);
    expect(queryModel.dateRange).toBeUndefined();
  });

  test('the adapter sends a chosen scope and nothing for all dates', () => {
    const single = { type: 'single', date: '2026-03-05' };

    expect(RemoteQueryAdapter.getDateRange({ getDateRange: () => single })).toEqual(single);
    expect(RemoteQueryAdapter.getDateRange({ getDateRange: () => ({ type: 'all' }) })).toBeUndefined();
    expect(RemoteQueryAdapter.getDateRange({ getDateRange: () => undefined })).toBeUndefined();
  });

  test('the date scope is part of the serialized query, so links keep it', () => {
    const axis = { getItems: () => [{ columnName: 'desk', columnType: 'VARCHAR' }] };
    const base = {
      getDatasource: () => ({ getId: () => 'remote:http://host:trades' }),
      getCellHeadersAxis: () => 'columns',
      getSampling: () => undefined,
      getAxisIds: () => ['rows'],
      getQueryAxis: () => axis,
    };

    const scoped = serializeQueryModel({ ...base, getDateRange: () => ({ type: 'single', date: '2026-03-05' }) });
    const unscoped = serializeQueryModel({ ...base, getDateRange: () => undefined });

    expect(scoped.dateRange).toEqual({ type: 'single', date: '2026-03-05' });
    expect('dateRange' in unscoped).toBe(false);
  });

  test('a "vs" date turns a single date into a comparison', () => {
    const compare = { type: 'compare', date: '2026-03-05', compare_date: '2026-03-04' };
    expect(dateRangeFromInputs('2026-03-05', '', '2026-03-04')).toEqual(compare);
    // Comparing a date with itself, or a range with anything, is not a comparison.
    expect(dateRangeFromInputs('2026-03-05', '', '2026-03-05')).toEqual({ type: 'single', date: '2026-03-05' });
    expect(dateRangeFromInputs('2026-03-02', '2026-03-05', '2026-03-01'))
      .toEqual({ type: 'range', start: '2026-03-02', end: '2026-03-05' });
    expect(dateRangeFromInputs('', '', '2026-03-04')).toEqual({ type: 'all' });
  });

  test('the "vs" input sets and clears the comparison and is off for a range', () => {
    const control = mountControl();
    const queryModel = makeQueryModel(makeDatasource({ field: 'cob', min: '2026-03-02', max: '2026-03-05' }));
    initRemoteDateScope(queryModel);

    setInput(control.compare, '2026-03-04');
    expect(queryModel.getDateRange()).toEqual({ type: 'compare', date: '2026-03-05', compare_date: '2026-03-04' });
    expect(control.compare.disabled).toBe(false);
    expect(RemoteQueryAdapter.getDateRange(queryModel)).toEqual(queryModel.getDateRange());

    setInput(control.to, '2026-03-06');
    expect(queryModel.getDateRange()).toEqual({ type: 'range', start: '2026-03-05', end: '2026-03-06' });
    expect(control.compare.disabled).toBe(true);
    expect(control.compare.value).toBe('');

    setInput(control.to, '');
    setInput(control.compare, '2026-03-03');
    setInput(control.compare, '');
    expect(queryModel.getDateRange()).toEqual({ type: 'single', date: '2026-03-05' });
  });
});
