import { showErrorDialog } from '../ErrorDialog/ErrorDialog.js';
import { EventEmitter } from '../util/event/EventEmitter.js';
import { settings } from '../SettingsDialog/SettingsDialog.js';
import { datasourcesUi } from '../DataSource/DataSourcesUi.js';
import { DuckDbDataSource } from '../DataSource/duckdb/DuckDbDataSource.js';

/**
 * @typedef {Object} QueryFilterConfig
 * @property {string} filterType
 * @property {Object.<string, {literal: string, label: string, enabled?: boolean}>} values
 * @property {Object.<string, {literal: string, label: string, enabled?: boolean}>} [toValues]
 * @property {boolean} [caseSensitive]
 * @property {string} [toggleState]
 */

/**
 * @typedef {Object} QueryAxisItemConfig
 * @property {string} columnName
 * @property {string} [columnType]
 * @property {string} [axis]
 * @property {string} [caption]
 * @property {string} [derivation]
 * @property {string} [aggregator]
 * @property {string[]} [memberExpressionPath]
 * @property {boolean} [includeTotals]
 * @property {Function} [formatter]
 * @property {Function} [literalWriter]
 * @property {Function} [parser]
 * @property {QueryFilterConfig} [filter]
 * @property {number} [index]
 */

/**
 * @typedef {Object} QueryModelState
 * @property {string} [datasourceId]
 * @property {import('../DataSource/duckdb/DuckDbDataSource.js').DuckDbDataSource} [datasource]
 * @property {string} [cellsHeaders]
 * @property {Object.<string, QueryAxisItemConfig[]>} [axes]
 * @property {Object.<string, {size?: number, unit?: string}>} [sampling]
 */

import { QueryAxisItem } from './QueryAxisItem.js';
import { QueryAxis } from './QueryAxis.js';
import { AXIS_FILTERS, AXIS_ROWS, AXIS_COLUMNS, AXIS_CELLS } from './QueryModelConstants.js';
import { serializeQueryModel } from './QuerySerializer.js';
import { expandComparisonItems } from './ComparisonItems.js';

// Re-export for backward compatibility — consumers can still import from this file
export { QueryAxisItem } from './QueryAxisItem.js';
export { QueryAxis } from './QueryAxis.js';
export { AXIS_FILTERS, AXIS_ROWS, AXIS_COLUMNS, AXIS_CELLS } from './QueryModelConstants.js';

export class QueryModel extends EventEmitter {

  static AXIS_FILTERS = AXIS_FILTERS;
  static AXIS_ROWS = AXIS_ROWS;
  static AXIS_COLUMNS = AXIS_COLUMNS;
  static AXIS_CELLS = AXIS_CELLS;

  static #defaultConfig = {};

  #axes = {
    filters: new QueryAxis(),
    columns: new QueryAxis(),
    rows: new QueryAxis(),
    cells: new QueryAxis()
  };

  #cellheadersaxis = QueryModel.AXIS_COLUMNS;
  #dateRange = undefined;
  #settings = undefined;
  #datasource = undefined;
  #sampling = undefined;
  #boundDestroyDatasourceHandler = this.#destroyDatasourceHandler.bind(this);

  /**
   * @param {{settings?: Object}} [config]
   */
  constructor(config){
    super(['change', 'beforechange']);
    const resolvedConfig = Object.assign({}, QueryModel.#defaultConfig, config);
    if (resolvedConfig.settings){
      this.#settings = settings;
    }
  }

  /**
   * @param {string} [axisId]
   * @returns {Object|undefined}
   */
  getSampling(axisId){
    const sampling = this.#sampling;
    if (!sampling){
      return undefined;
    }

    if (axisId === undefined){
      return sampling;
    }

    return sampling[axisId];
  }

  /**
   * @param {string} cellheadersaxis
   * @returns {void}
   */
  setCellHeadersAxis(cellheadersaxis) {
    const oldCellHeadersAxis = this.#cellheadersaxis;
    if (cellheadersaxis === oldCellHeadersAxis) {
      return;
    }
    const eventData = {
      propertiesChanged: {
        cellHeadersAxis: {
          previousValue: oldCellHeadersAxis,
          newValue: cellheadersaxis
        }
      }
    };

    this.fireEvent('beforechange', eventData);
    this.#cellheadersaxis = cellheadersaxis;
    this.fireEvent('change', eventData);
  }

  /**
   * Date scope for remote (QueryService) datasources.
   * undefined means "not chosen yet"; {type: 'all'} means no date filter.
   * @param {{type: 'single', date: string}|{type: 'range', start: string, end: string}|{type: 'all'}|undefined} dateRange
   * @returns {void}
   */
  setDateRange(dateRange) {
    const oldDateRange = this.#dateRange;
    if (JSON.stringify(dateRange) === JSON.stringify(oldDateRange)) {
      return;
    }
    const eventData = {
      propertiesChanged: {
        dateRange: {
          previousValue: oldDateRange,
          newValue: dateRange
        }
      }
    };

    this.fireEvent('beforechange', eventData);
    this.#dateRange = dateRange;
    this.fireEvent('change', eventData);
  }

  // Only datasources with a time dimension (remote ones) are scoped by date;
  // a date range from a shared link must not stick to a local file.
  #restoreDateRange(dateRange){
    const datasource = this.getDatasource();
    const hasDateScope = Boolean(datasource) && typeof datasource.getTimeDimension === 'function';
    this.setDateRange(hasDateScope && dateRange ? dateRange : undefined);
  }

  getDateRange(){
    return this.#dateRange;
  }

  /**
   * @returns {string[]}
   */
  getAxisIds(){
    return Object.keys(this.#axes);
  }

  /**
   * @returns {string}
   */
  getCellHeadersAxis(){
    return this.#cellheadersaxis;
  }

  /**
   * @param {string} axisId
   * @returns {QueryAxis}
   */
  getQueryAxis(axisId){
    return this.#axes[axisId];
  }

  /**
   * @param {string} axisId
   * @returns {string}
   */
  getCaptionForQueryAxis(axisId){
    const queryAxis = this.getQueryAxis(axisId);
    const caption = queryAxis.getCaption();
    return caption;
  }

  /**
   * @returns {QueryAxis}
   */
  getFiltersAxis(){
    return this.getQueryAxis(QueryModel.AXIS_FILTERS);
  }

  /**
   * @returns {QueryAxis}
   */
  getColumnsAxis(){
    return this.getQueryAxis(QueryModel.AXIS_COLUMNS);
  }

  /**
   * @returns {QueryAxis}
   */
  getRowsAxis(){
    return this.getQueryAxis(QueryModel.AXIS_ROWS);
  }

  /**
   * @returns {QueryAxis}
   */
  getCellsAxis(){
    return this.getQueryAxis(QueryModel.AXIS_CELLS);
  }

  /**
   * The measures to fetch and show: the items of the cells axis, plus the
   * derived prior and change items when the date range is a comparison.
   * @returns {Object[]}
   */
  getCellsAxisItems(){
    return expandComparisonItems(
      this.getCellsAxis().getItems(),
      this.#dateRange,
      QueryAxisItem.getCaptionForQueryAxisItem
    );
  }

  #destroyDatasourceHandler(event){
    if (event.target !== this.#datasource) {
      return;
    }
    this.setDatasource(undefined);
  }

  /**
   * @param {import('../DataSource/duckdb/DuckDbDataSource.js').DuckDbDataSource} datasource
   * @param {boolean} [dontClear]
   * @returns {void}
   */
  setDatasource(datasource, dontClear){
    const oldDatasource = this.#datasource;
    if (datasource === oldDatasource) {
      return;
    }

    const eventData = {
      propertiesChanged: {
        datasource: {
          previousValue: oldDatasource,
          newValue: datasource
        }
      }
    }

    this.fireEvent('beforechange', eventData);

    if (oldDatasource) {
      oldDatasource.removeEventListener('destroy', this.#boundDestroyDatasourceHandler);
    }

    if (dontClear !== true) {
      this.#clear();
    }

    this.#datasource = datasource;
    // A date scope belongs to the datasource it was chosen for.
    this.#dateRange = undefined;

    if (datasource){
      datasource.addEventListener('destroy', this.#boundDestroyDatasourceHandler);
    }

    this.fireEvent('change', eventData);
  }

  /**
   * @returns {import('../DataSource/duckdb/DuckDbDataSource.js').DuckDbDataSource|undefined}
   */
  getDatasource(){
    return this.#datasource;
  }

  /**
   * @param {QueryAxisItemConfig} config
   * @returns {QueryAxisItemConfig|undefined}
   */
  findItem(config){
    const _columnName = config.columnName;
    const memberExpressionPath = config.memberExpressionPath;
    const _derivation = config.derivation;
    const aggregator = config.aggregator;

    let axisIds, axisId = config.axis;
    if (axisId) {
      axisIds = [axisId];
    }
    else
    if (aggregator){
      axisIds = ['cells'];
    }
    else {
      axisIds = Object.keys(this.#axes).filter((axisId) =>{
        return axisId !== QueryModel.AXIS_FILTERS;
      });
    }

    const findConfig = {
      columnName: config.columnName,
      memberExpressionPath: memberExpressionPath,
      derivation: config.derivation,
      aggregator: config.aggregator
    };
    let axis, item;
    for (let i = 0; i < axisIds.length; i++){
      axisId = axisIds[i];
      axis = this.getQueryAxis(axisId);
      item = axis.findItem(findConfig);
      if (item) {
        item.axis = axisId;
        break;
      }
    }
    return item;
  }

  #addItem(config){
    const axisId = config.axis;
    const axis = this.getQueryAxis(config.axis);
    const addedItem = axis.addItem(config);
    addedItem.axis = axisId;
    return addedItem;
  }

  #removeItem(config) {
    const axisId = config.axis;
    const axis = this.getQueryAxis(config.axis);
    const removedItem = axis.removeItem(config);
    removedItem.axis = axisId;
    return removedItem;
  }

  /**
   * Add an item to one of the query axes.
   * @param {QueryAxisItemConfig} config
   * @returns {Promise<QueryAxisItemConfig>}
   * @fires QueryModel#beforechange
   * @fires QueryModel#change
   */
  async addItem(config){
    let axis = config.axis;

    if (!axis) {
      if (config.aggregator) {
        axis = QueryModel.AXIS_CELLS;
        config.axis = axis;
      }
      else {
        // todo: find some way to figure out the most appropriate default axis.
        throw new Error(`Can't add item: No axis specified!`);
      }
    }

    // make an axis-less version of the item so we can locate it in case it's already added to the model.
    const copyOfConfig = Object.assign({}, config);
    // filter items are special because they can appear on multiple axes.
    // if the item is a filter axis item, we should not remove the axis.
    if (axis !== QueryModel.AXIS_FILTERS){
      delete copyOfConfig['axis'];
    }
    const foundItem = this.findItem(copyOfConfig);

    if (!config.columnType) {
      if (foundItem && foundItem.columnType) {
        config.columnType = foundItem.columnType;
      }
      else {
        const datasource = this.#datasource;
        const columnMetadata = await datasource.getColumnMetadata();
        for (let i = 0; i < columnMetadata.numRows; i++){
          const row = columnMetadata.get(i);
          if (row.column_name === config.columnName) {
            config.columnType = row.column_type;
          }
        }
      }
    }

    if (!config.formatter) {
      if (foundItem && foundItem.formatter) {
        config.formatter = foundItem.formatter;
      }
      else {
        const formatter = QueryAxisItem.createFormatter(config);
        if (formatter){
          config.formatter = formatter;
        }
      }
    }

    if (!config.literalWriter) {
      if (foundItem && foundItem.literalWriter) {
        config.literalWriter = foundItem.literalWriter;
      }
      else {
        const literalWriter = QueryAxisItem.createLiteralWriter(config);
        if (literalWriter){
          config.literalWriter = literalWriter;
        }
      }
    }

    if (!config.parser) {
      if (foundItem && foundItem.parser) {
        config.parser = foundItem.parser;
      }
      else {
        const parser = QueryAxisItem.createParser(config);
        if (parser){
          config.parser = parser;
        }
      }
    }

    if (axis === QueryModel.AXIS_FILTERS && !config.filter && foundItem && foundItem.filter){
      config.filter = foundItem.filter;
    }

    const itemIsAlreadyAtTargetIndex = foundItem && foundItem.index === config.index;
    const axisItems = this.getQueryAxis(axis).getItems();
    const itemIsAlreadyLastOnAxis = foundItem && foundItem.index === axisItems.length - 1;
    if (
      foundItem &&
      foundItem.axis === axis &&
      (itemIsAlreadyAtTargetIndex || (config.index === undefined && itemIsAlreadyLastOnAxis)) &&
      (config.includeTotals === undefined || config.includeTotals === foundItem.includeTotals) &&
      (config.filter === undefined || config.filter === foundItem.filter)
    ) {
      return foundItem;
    }

    const axesChangeInfo = {};
    const eventData = {
      axesChanged: axesChangeInfo
    };
    axesChangeInfo[config.axis] = {
      added: [config]
    };

    if (foundItem){
      let axisChangeInfo = axesChangeInfo[foundItem.axis];
      if (!axisChangeInfo) {
        axisChangeInfo = {};
        axesChangeInfo[foundItem.axis] = axisChangeInfo;
      }
      axisChangeInfo.removed = [foundItem];
    }
    this.fireEvent('beforechange', eventData);

    let removedItem;
    if (foundItem) {
      // if the item already exits in this model, we first remove it.
      removedItem = this.#removeItem(foundItem);
      axesChangeInfo[removedItem.axis].removed = [removedItem];
    }
    const addedItem = this.#addItem(config);
    axesChangeInfo[addedItem.axis].added = [addedItem];

    this.getQueryAxis(axis).syncItemIndices();
    if (foundItem && foundItem.axis !== axis){
      this.getQueryAxis(foundItem.axis).syncItemIndices();
    }

    this.fireEvent('change', eventData);
    return addedItem;
  }

  /**
   * @param {QueryAxisItemConfig} item
   * @param {string} targetAxis
   * @returns {Promise<QueryAxisItemConfig>}
   */
  moveItem(item, targetAxis) {
    const config = Object.assign({}, item, { axis: targetAxis });
    return this.addItem(config);
  }

  /**
   * @param {QueryAxisItemConfig} config
   * @returns {QueryAxisItemConfig|undefined}
   */
  removeItem(config){
    const copyOfConfig = Object.assign({}, config);

    const newAxisId = copyOfConfig.axis;
    if (newAxisId && newAxisId !== QueryModel.AXIS_FILTERS) {
      delete copyOfConfig.axis;
    }

    const item = this.findItem(copyOfConfig);
    if (!item){
      return undefined;
    }

    const axesChangeInfo = {};
    const eventData = {
      axesChanged: axesChangeInfo
    };

    const oldAxisId = item.axis;
    axesChangeInfo[oldAxisId] = {
      removed: [item]
    };
    this.fireEvent('beforechange', eventData);

    const axis = this.getQueryAxis(oldAxisId);
    const removedItem = axis.removeItem(item);
    axis.syncItemIndices();

    axesChangeInfo[oldAxisId] = {
      removed: [removedItem]
    };

    this.fireEvent('change', eventData);
    return removedItem;
  }

  static #getAxisItemChangeInfo(queryModelItem, propertyName, newValue){
    const itemChangeInfo = {}, propertyChangeInfo = {};
    const itemId = QueryAxisItem.getIdForQueryAxisItem(queryModelItem);
    itemChangeInfo[itemId] = propertyChangeInfo;
    propertyChangeInfo[propertyName] = {
      oldValue: queryModelItem[propertyName],
      newValue: newValue
    };

    const axesChangeInfo = {};
    const axisId = queryModelItem.axis;
    axesChangeInfo[axisId] = {
      changed: itemChangeInfo
    };

    return axesChangeInfo;
  }

  /**
   * @param {QueryAxisItemConfig} queryItemConfig
   * @param {boolean} value
   * @returns {QueryAxisItemConfig|undefined}
   */
  toggleTotals(queryItemConfig, value){
    if (Boolean(value) !== value) {
      return;
    }
    const queryModelItem = this.findItem(queryItemConfig);
    if (!queryModelItem) {
      return;
    }

    let axesChangeInfo = {};
    const eventData = {
      axesChanged: axesChangeInfo
    };

    const axisId = queryModelItem.axis;
    const axis = this.getQueryAxis(axisId);
    const items = axis.getItems();
    const item = items[queryModelItem.index];

    const propertyName = 'includeTotals';
    axesChangeInfo = QueryModel.#getAxisItemChangeInfo(
      item,
      propertyName,
      value
    );

    this.fireEvent('beforechange', eventData);
    item[propertyName] = value;
    this.fireEvent('change', eventData);

    return queryModelItem;
  }

  #clear(axisId){
    let axisIds;
    if (axisId) {
      axisIds = [axisId];
    }
    else {
      axisIds = Object.keys(this.#axes);
    }
    for (let i = 0; i < axisIds.length; i++) {
      const axisId = axisIds[i];
      const axis = this.getQueryAxis(axisId);
      axis.clear();
    }
  }

  /**
   * @param {string} [axisId]
   * @returns {void}
   */
  clear(axisId) {
    const axesChangeInfo = {};
    const eventData = {
      axesChanged: axesChangeInfo
    }
    let axisIds;
    if (axisId) {
      axisIds = [axisId];
    }
    else {
      axisIds = Object.keys(this.#axes);
    }

    for (let i = 0; i < axisIds.length; i++) {
      const localAxisId = axisIds[i];
      const axis = this.getQueryAxis(localAxisId);
      const items = axis.getItems();

      if (!items.length) {
        continue;
      }

      axesChangeInfo[localAxisId] = {
        removed: items
      };
    }

    if (!Object.keys(axesChangeInfo).length){
      // no change, don't fire event.
      return;
    }
    this.fireEvent('beforechange', eventData);
    this.#clear(axisId);
    this.fireEvent('change', eventData);
  }

  /**
   * @param {string} [axisId1]
   * @param {string} [axisId2]
   * @returns {void}
   */
  flipAxes(axisId1, axisId2) {
    if (axisId2 === undefined){
      switch (axisId1) {
        case QueryModel.AXIS_COLUMNS:
          axisId2 = QueryModel.AXIS_ROWS;
          break;
        case QueryModel.AXIS_ROWS:
          axisId2 = QueryModel.AXIS_COLUMNS;
          break;
        case undefined:
          axisId1 = QueryModel.AXIS_COLUMNS;
          axisId2 = QueryModel.AXIS_ROWS;
      }
    }

    const axis1 = this.getQueryAxis(axisId1);
    const axis1Items = axis1.getItems();

    const axis2 = this.getQueryAxis(axisId2);
    const axis2Items = axis2.getItems();

    if (!axis1Items.length && !axis2Items.length) {
      return;
    }

    const axesChangeInfo = {};
    const eventData = {
      axesChanged: axesChangeInfo
    }

    axesChangeInfo[axisId1] = {};
    axesChangeInfo[axisId2] = {};

    if (axis1Items.length) {
      axesChangeInfo[axisId1].removed = axis1Items;
      axesChangeInfo[axisId2].added = axis1Items.map((axisItem) =>{
        return Object.assign({}, axisItem, {
          axis: axisId2
        });
      });
    }
    if (axis2Items.length) {
      axesChangeInfo[axisId2].removed = axis2Items;
      axesChangeInfo[axisId1].added = axis2Items.map((axisItem) =>{
        return Object.assign({}, axisItem, {
          axis: axisId1
        });
      });
    }

    this.fireEvent('beforechange', eventData);
    axis1.setItems(axesChangeInfo[axisId1].added || []);
    axis2.setItems(axesChangeInfo[axisId2].added || []);
    this.fireEvent('change', eventData);
  }

  /**
   * @param {QueryAxisItemConfig} queryAxisItem
   * @param {QueryFilterConfig} filter
   * @returns {void}
   */
  setQueryAxisItemFilter(queryAxisItem, filter){
    const axisId = queryAxisItem.axis;
    if (axisId !== QueryModel.AXIS_FILTERS){
      throw new Error(`Item is not a filter axis item!`);
    }

    const queryModelItem = this.findItem(queryAxisItem);
    if (!queryModelItem) {
      throw new Error(`Item is not part of the model!`);
    }
    const oldFilter = queryAxisItem.filter;

    // update the real item stored in the axis
    // (note that the normal getters return copies)
    const axis = this.getQueryAxis(queryModelItem.axis);
    const items = axis.getItems();

    if (Object.keys(filter.values).length){
      filter.toggleState = oldFilter ? oldFilter.toggleState : 'closed';
    }
    else {
      filter = undefined;
    }
    const updatedQueryAxisItem = items[queryModelItem.index];

    const propertyName = 'filter';
    const axesChangeInfo = QueryModel.#getAxisItemChangeInfo(
      updatedQueryAxisItem,
      propertyName,
      filter
    );
    const eventData = {
      axesChanged: axesChangeInfo
    }
    this.fireEvent('beforechange', eventData);
    updatedQueryAxisItem[propertyName] = filter;
    this.fireEvent('change', eventData);
  }

  /**
   * @param {QueryAxisItemConfig} queryAxisItem
   * @param {'open'|'closed'} toggleState
   * @returns {void}
   */
  setQueryAxisItemFilterToggleState(queryAxisItem, toggleState){
    if (queryAxisItem.axis !== QueryModel.AXIS_FILTERS){
      throw new Error(`Item is not a filter axis item!`);
    }

    const queryModelItem = this.findItem(queryAxisItem);
    if (!queryModelItem) {
      throw new Error(`Item is not part of the model!`);
    }

    const axis = this.getQueryAxis(queryModelItem.axis);
    const items = axis.getItems();
    const item = items[queryModelItem.index];

    const propertyName = 'toggleState';
    const axesChangeInfo = QueryModel.#getAxisItemChangeInfo(
      item,
      propertyName,
      toggleState
    );
    const eventData = {
      axesChanged: axesChangeInfo
    }
    this.fireEvent('beforechange', eventData);
    item.filter[propertyName] = toggleState;
    this.fireEvent('change', eventData);
  }

  /**
  * Gets the sql condition for all filters.
  * If excludeTupleItems is true, then all filter items that appear on the rows and columns axes will be skipped.
  * That option is intended to be used to run the cellset query, because the cellset is already restricted by vales from the tuples
  * So if the tuples are already calculated with the filters in effect, then the tuple values must already be a subset of the values that satisfy the filter
  * and hence we shouldn't need to filter again on those items.
  *
  * NOTE: we probabably shoudl remove the excludeTupleItems option as it can almost never be applied
  * for example, if there are subtotals required, it will result in wrong results.
  */
  /**
   * @param {boolean} [excludeTupleItems]
   * @param {string} [alias]
   * @returns {string|undefined}
   */
  getFilterConditionSql(excludeTupleItems, alias){
    const queryAxis = this.getFiltersAxis();
    let items = queryAxis.getItems();
    if (items.length === 0){
      return undefined;
    }

    if (excludeTupleItems === true){
      const rowsAxis = this.getRowsAxis();
      const columnsAxis = this.getColumnsAxis();
      items = items.filter((item) =>{
        if (rowsAxis.findItem(item)) {
          return false;
        }
        if (columnsAxis.findItem(item)) {
          return false;
        }
        return true;
      });
    }

    // Only keep items that can contribute to the filter.
    // This means less work for the next steps and easier debugging.
    items = items.filter((item) =>{
      return QueryAxisItem.isFilterItemEffective(item);
    });

    // Sort the items.
    // The implied SQL condition is independent of the order of the items
    // and by sorting, we make it easy to see if a change in the filter axis
    // could actually affect the result.
    items = items.sort((filterItem1, filterItem2) =>{
      const id1 = QueryAxisItem.getIdForQueryAxisItem(filterItem1);
      const id2 = QueryAxisItem.getIdForQueryAxisItem(filterItem2);
      if (id1 > id2) {
        return 1;
      }
      else
      if (id1 < id2) {
        return -1;
      }
      return 0;
    });

    // Generate the SQL for each item.
    const conditions = items.map((item) =>{
      const itemCondition = QueryAxisItem.getFilterConditionSql(item, alias);
      return itemCondition;
    });

    if (!conditions.length) {
      return undefined;
    }
    // Combine the individual item conditions
    const condition = conditions.join('\nAND ');
    return condition;
  }

  /**
   * @param {QueryModelState} [oldState]
   * @param {QueryModelState} [newState]
   * @returns {{propertiesChanged?: Object, axesChanged?: Object}}
   */
  static compareStates(oldState, newState){
    oldState = oldState || {};
    newState = newState || {};

    function getPropertyNames(){
      const propertyNames = {};
      for (let i = 0; i < arguments.length; i++){
        const object = arguments[i];
        if (!object) {
          continue;
        }
        Object.keys(arguments[i]).forEach((propertyName) =>{
          propertyNames[propertyName] = propertyName;
        });
      }
      return Object.keys(propertyNames);
    }

    function compareObjects(oldState, newState, ignoreProperties){
      const propertiesChanged = {};
      const propertyNames = getPropertyNames(oldState, newState);
      for (let i = 0; i < propertyNames.length; i++){
        const propertyName = propertyNames[i];
        if (ignoreProperties && ignoreProperties.indexOf(propertyName) !== -1){
          continue;
        }
        const oldValue = oldState[propertyName];
        const newValue = newState[propertyName];

        if (JSON.stringify(oldValue) === JSON.stringify(newValue)) {
          continue;
        }

        propertiesChanged[propertyName] = {
          oldValue: oldValue,
          newValue: newValue
        };
      }
      return Object.keys(propertiesChanged).length ? propertiesChanged : undefined;
    }

    function axisAsObject(axis){
      return axis.reduce((acc, curr) =>{
        const id = QueryAxisItem.getIdForQueryAxisItem(curr);
        acc[id] = curr;
        return acc;
      }, {});
    }

    const axesChanged = {};
    const oldAxes = oldState.axes || {};
    const newAxes = newState.axes || {};
    const axisIds = getPropertyNames(oldAxes, newAxes);
    for (let i = 0; i < axisIds.length; i++){
      const axisChange = {
        added: [],
        removed: [],
        changed: {}
      };
      const axisId = axisIds[i];
      const oldAxisItems = axisAsObject(oldAxes[axisId] || []);
      const newAxisItems = axisAsObject(newAxes[axisId] || []);
      const itemIds = getPropertyNames(oldAxisItems, newAxisItems);
      for (let j = 0; j < itemIds.length; j++){
        const itemId = itemIds[j];
        const oldAxisItem = oldAxisItems[itemId];
        const newAxisItem = newAxisItems[itemId];
        if (oldAxisItem) {
          if (newAxisItem){
            const change = compareObjects(oldAxisItem, newAxisItem);
            if (change) {
              axisChange.changed[itemId] = change;
            }
          }
          else {
            axisChange.removed.push(oldAxisItem);
          }
        }
        else
        if (newAxisItem) {
          axisChange.added.push(newAxisItem);
        }
      }

      if (!axisChange.added.length){
        delete axisChange.added;
      }
      if (!axisChange.removed.length){
        delete axisChange.removed;
      }
      if (!Object.keys(axisChange.changed).length){
        delete axisChange.changed;
      }
      if (Object.keys(axisChange).length) {
        axesChanged[axisId] = axisChange;
      }
    }

    const stateChange = {};
    const propertiesChanged = compareObjects(oldState, newState, ['axes']) || {};
    if (Object.keys(propertiesChanged)){
      stateChange.propertiesChanged = Object.assign({}, propertiesChanged);
    }
    if (Object.keys(axesChanged)){
      stateChange.axesChanged = axesChanged;
    }
    return stateChange;
  }

  /**
   * @param {{includeItemIndices?: boolean}} [options]
   * @returns {QueryModelState|null}
   */
  getState(options){
    return serializeQueryModel(this, options);
  }

  get #autoUpdate(){
    let autoUpdate;
    let settings = this.#settings || {};
    if (settings && typeof settings.getSettings === 'function'){
      settings = settings.getSettings('querySettings');
    }
    if (settings.autoRunQuery !== undefined) {
      autoUpdate = settings.autoRunQuery;
    }
    else {
      autoUpdate = true;
    }
    return autoUpdate;
  }

  /**
   * @param {QueryModelState} queryModelState
   * @returns {Promise<void>}
   */
  async setState(queryModelState){

    const autoRunQuery = this.#autoUpdate;
    const canAssignSettings = this.#settings && typeof this.#settings.assignSettings === 'function';

    if (canAssignSettings){
      settings.assignSettings(['querySettings', 'autoRunQuery'], false);
    }

    try {
      const datasourceId = queryModelState.datasourceId;
      let datasource;
      if (datasourceId){
        datasource = datasourcesUi.getDatasource(datasourceId);
      }
      else
      if ( queryModelState.datasource && queryModelState.datasource instanceof DuckDbDataSource ){
        datasource = queryModelState.datasource;
      }
      else {
        datasource = this.getDatasource();
      }

      if (this.getDatasource() === datasource) {
        this.clear();
      }
      else {
        this.setDatasource(datasource);
      }

      const cellsHeaders = queryModelState.cellsHeaders || QueryModel.AXIS_COLUMNS;
      this.setCellHeadersAxis(cellsHeaders);
      this.#restoreDateRange(queryModelState.dateRange);

      const axes = queryModelState.axes || {};
      for (const axisId in axes){
        const items = axes[axisId];
        if(!items) {
          continue;
        }
        for (let i = 0 ; i < items.length; i++){
          const item = items[i];
          const config = { columnName: item.column || item.columnName };

          config.columnType = item.columnType;
          config.derivation = item.derivation;
          config.aggregator = item.aggregator;
          config.memberExpressionPath = item.memberExpressionPath;
          config.caption = item.caption;
          if (item.includeTotals === true){
            config.includeTotals = true;
          }


          if (axisId === QueryModel.AXIS_FILTERS) {
            const filter = item.filter;
            if (filter) {
              config.filter = filter;
            }
          }
          config.axis = axisId;
          await this.addItem(config);
        }
      }

      const sampling = queryModelState.sampling || undefined;
      this.#sampling = sampling;
    }
    catch(e){
      showErrorDialog(e);
    }
    finally {
      if (canAssignSettings){
        this.#settings.assignSettings(['querySettings', 'autoRunQuery'], autoRunQuery);
      }
    }
  }

  /**
   * @param {QueryModelState} queryModelState
   * @returns {Object.<string, {columnType: string}>|null}
   */
  static getReferencedColumns(queryModelState){
    if (!queryModelState){
      return null;
    }
    const axes = queryModelState.axes;
    const referencedColumns = Object.keys(axes).reduce((acc, curr) =>{
      const items = axes[curr];
      items.forEach((item, _index) =>{
        const columnName = item.column || item.columnName;
        if (columnName === undefined || columnName === '*'){
          return;
        }
        acc[columnName] = {
          columnType: item.columnType
        };
      });
      return acc;
    },{});
    return referencedColumns;
  }

}

export let queryModel;
export function initQueryModel(){
  queryModel = new QueryModel({
    settings: settings
  });
}
