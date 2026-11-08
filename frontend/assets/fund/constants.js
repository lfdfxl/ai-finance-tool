/* ===========================================================================
   基金模块常量（纯数据，不碰 DOM）
   与后端 app/dto/fund.py 的取值必须一一对应。
   =========================================================================== */

/** 净值口径。取值与后端 FundNavChartQuery.navType 完全一致。 */
export const NAV_TYPE = Object.freeze({
  CUMULATIVE: "CUMULATIVE",
  UNIT: "UNIT",
  ADJUSTED: "ADJUSTED"
});

export const NAV_TYPE_ORDER = Object.freeze(["CUMULATIVE", "UNIT", "ADJUSTED"]);
export const DEFAULT_NAV_TYPE = "CUMULATIVE";

export const NAV_TYPE_LABEL = Object.freeze({
  CUMULATIVE: "累计净值",
  UNIT: "单位净值",
  ADJUSTED: "复权净值"
});

/** points 上对应口径的字段名。 */
export const NAV_FIELD = Object.freeze({
  CUMULATIVE: "cumulative",
  UNIT: "unit",
  ADJUSTED: "adjusted"
});

/** 三条历史位置分位线。 */
export const BAND_KINDS = Object.freeze(["high", "avg", "low"]);
export const BAND_LABEL = Object.freeze({
  high: "P80 偏高线",
  avg: "P50 中位线",
  low: "P20 偏低线"
});

/** 系列配色：主线主题蓝、均线与分位线拉开层次。
 *  位置线用红/灰/绿，与估值红绿灯的直觉一致（红=偏高、绿=偏低）。 */
export const COLORS = Object.freeze({
  nav: "#2563eb",
  ma120: "#e0962f",
  ma250: "#8a63d2",
  high: "#d0453d",
  avg: "#8b96a5",
  low: "#1c9a55",
  axis: "#6b7686"
});

export const ZONE_CLASS = Object.freeze({
  LOW: "fund-zone--LOW",
  MID: "fund-zone--MID",
  HIGH: "fund-zone--HIGH",
  UNKNOWN: "fund-zone--UNKNOWN"
});

/** 默认展示区间（年）。 */
export const DEFAULT_YEARS = 3;

/** 图例与提示文案。 */
export const TEXT = Object.freeze({
  ma120: "MA120",
  ma250: "MA250",
  empty: "输入基金代码或名称，点选候选后即可查看近年净值走势",
  noData: "所选区间内没有净值数据，试试放宽时间范围",
  positionTitle: "当前位置分位",
  notValuation: "位置分位 ≠ 估值",
  disclaimer: "数据仅供参考，不构成投资建议。基金过往业绩不代表未来。"
});
