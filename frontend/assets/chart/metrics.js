/* ===========================================================================
   AI金融数据工具 —— 指标描述与展示规则
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: ./constants.js, ./decimal.js, ./types.js(仅类型)

   用途:
     把「一个指标是什么、怎么显示、什么值算有效」集中成单一事实来源。
     折线、Y 轴、图例、tooltip 都从这里取值, 避免同一个规则在多处各写一遍
     而导致「线画了但悬停显示 —」这类自相矛盾。

   关键规则(需求约定):
     - 股价: 货币单位跟随 currency(CNY / HKD), 小数位 A股 2 位 / 港股 3 位。
     - PE、PB: 倍数, 无货币单位, 统一 2 位小数。
     - PE ≤ 0(亏损股)在估值上无意义: 由 SETTINGS.treatNonPositivePeAsMissing
       统一按缺失处理 —— 折线断开、不进 Y 轴范围、tooltip 显示「—」。
       PB 为负是真实信息(净资产为负), 照常展示, 不受该开关影响。
   =========================================================================== */

import {
  BAND_BAND_LABEL,
  BAND_LABEL,
  LINE_COLOR,
  SETTINGS,
  TEXT
} from "./constants.js";
import { formatFixed, toDecimalOrNull } from "./decimal.js";

/**
 * @typedef {import("./types.js").MetricId} MetricId
 * @typedef {import("./types.js").MetricField} MetricField
 * @typedef {import("./types.js").BandKind} BandKind
 * @typedef {import("./types.js").ChartPoint} ChartPoint
 * @typedef {import("./types.js").BandSet} BandSet
 * @typedef {import("./types.js").ChartMeta} ChartMeta
 * @typedef {import("./types.js").MetricContext} MetricContext
 */

/** 指标 -> points[] 字段名 */
const METRIC_FIELD = Object.freeze({ PRICE: "price", PE: "pe", PB: "pb" });

/** 指标 -> 中文简称(折线名、按钮名、角标名共用) */
const METRIC_LABEL = Object.freeze({ PRICE: "股价", PE: "PE", PB: "PB" });

/** PE / PB 统一保留的小数位(倍数值)。 */
const MULTIPLE_DP = 2;

/**
 * 取指标对应的 points[] 字段名。
 *
 * @param {MetricId} metric 指标
 * @returns {MetricField} "price" | "pe" | "pb"
 */
export function metricField(metric) {
  return METRIC_FIELD[metric];
}

/**
 * 取指标中文简称。
 *
 * @param {MetricId} metric 指标
 * @returns {string} 股价 / PE / PB
 */
export function metricLabel(metric) {
  return METRIC_LABEL[metric];
}

/**
 * 取指标折线的固定配色。注意: 未激活折线不使用本色, 而是统一灰色,
 * 灰色由 constants.DIM_COLOR / DIM_OPACITY 提供。
 *
 * @param {MetricId} metric 指标
 * @returns {string} 十六进制颜色
 */
export function metricColor(metric) {
  return LINE_COLOR[metric];
}

/**
 * 取指标数值应保留的小数位。
 *
 * @param {MetricId} metric 指标
 * @param {MetricContext} ctx 渲染上下文(需要 currency)
 * @returns {number} 小数位数
 */
export function metricDecimals(metric, ctx) {
  if (metric === "PRICE") return ctx.currency === "HKD" ? 3 : 2;
  return MULTIPLE_DP;
}

/**
 * 取指标的单位后缀。PE / PB 是倍数, 无单位, 因此返回空串 ——
 * 需求「PE/PB 无单位」在这里落地, 调用方不要再自行拼接。
 *
 * @param {MetricId} metric 指标
 * @param {MetricContext} ctx 渲染上下文
 * @returns {string} 有单位时为 " CNY" 这类带前导空格的后缀, 无单位时为空串
 */
export function metricUnitSuffix(metric, ctx) {
  return metric === "PRICE" ? " " + ctx.currency : "";
}

/**
 * 取 Y 轴名称。单轴方案下, 轴名是「当前刻度属于哪个指标」的主要载体。
 *
 * @param {MetricId} metric 指标
 * @param {MetricContext} ctx 渲染上下文
 * @returns {string} 例如 "股价(CNY)" / "PE(TTM，倍)" / "PB(MRQ，倍)"
 */
export function metricAxisName(metric, ctx) {
  if (metric === "PRICE") return "股价(" + ctx.currency + ")";
  if (metric === "PE") return "PE(" + ctx.peDefinition + "，倍)";
  return "PB(" + ctx.pbDefinition + "，倍)";
}

/**
 * 取图表角落角标文案。
 *
 * @param {MetricId} metric 指标
 * @param {MetricContext} ctx 渲染上下文
 * @returns {string} 例如 "当前指标：股价（CNY，前复权）" / "当前指标：PE（TTM）"
 */
export function metricHintText(metric, ctx) {
  if (metric === "PRICE") {
    return TEXT.hintPrefix + "股价（" + ctx.currency + "，" + ctx.adjustLabel + "）";
  }
  if (metric === "PE") return TEXT.hintPrefix + "PE（" + ctx.peDefinition + "）";
  return TEXT.hintPrefix + "PB（" + ctx.pbDefinition + "）";
}

/**
 * tooltip 每行的标签。口径来自后端 meta, 不写死。
 *
 * @param {MetricId} metric 指标
 * @param {MetricContext} ctx 渲染上下文
 * @returns {string} 例如 "股价" / "PE(TTM)" / "PB(MRQ)"
 */
export function metricTooltipLabel(metric, ctx) {
  if (metric === "PE") return "PE(" + ctx.peDefinition + ")";
  if (metric === "PB") return "PB(" + ctx.pbDefinition + ")";
  return "股价";
}

/**
 * 判断一个解析后的数值是否「可展示」。
 *
 * @param {MetricId} metric 指标
 * @param {Decimal|null} value 已解析的数值
 * @returns {boolean} true 表示可展示
 */
export function isDisplayable(metric, value) {
  if (value === null) return false;
  if (metric === "PE" && SETTINGS.treatNonPositivePeAsMissing && value.lte(0)) return false;
  return true;
}

/**
 * 把原始十进制字符串转成「可展示的 Decimal」。
 * 缺失、空串、非正 PE 一律返回 null(而不是 0)。
 *
 * @param {MetricId} metric 指标
 * @param {string|null|undefined} raw 原始字符串
 * @returns {Decimal|null} 可展示时返回 Decimal, 否则 null
 * @throws {import("./errors.js").DecimalParseError} 非空但无法解析
 */
export function displayValue(metric, raw) {
  const parsed = toDecimalOrNull(raw);
  return isDisplayable(metric, parsed) ? parsed : null;
}

/**
 * 把原始值格式化成「可直接展示」的文案。
 *
 * 空值统一返回「—」而不是 0 —— 需求明确禁止把缺失数据显示成 0。
 * 只有股价会带币种后缀, PE / PB 是倍数因此不带单位。
 *
 * @param {MetricId} metric 指标
 * @param {string|null|undefined} raw 原始十进制字符串
 * @param {MetricContext} ctx 渲染上下文(决定小数位与币种)
 * @returns {string} 例如 "1685.01 CNY" / "22.31" / "—"
 * @throws {import("./errors.js").DecimalParseError} 非空但无法解析
 *
 * @example
 *   formatMetricValue("PRICE", "1685.01", ctx); // "1685.01 CNY"
 *   formatMetricValue("PE", null, ctx);          // "—"
 *   formatMetricValue("PE", "-3.20", ctx);       // "—"（非正 PE 视为缺失）
 */
export function formatMetricValue(metric, raw, ctx) {
  const value = displayValue(metric, raw);
  if (value === null) return TEXT.missing;
  return formatFixed(value, metricDecimals(metric, ctx)) + metricUnitSuffix(metric, ctx);
}

/**
 * 取某个数据点上某指标的原始字符串。
 *
 * @param {ChartPoint} point 数据点
 * @param {MetricId} metric 指标
 * @returns {string|null} 原始值或 null
 */
export function pointRawValue(point, metric) {
  const value = point[metricField(metric)];
  return value === undefined ? null : value;
}

/**
 * 取某指标在当前范围内全部可展示的数值, 供 Y 轴范围计算使用。
 *
 * @param {ReadonlyArray<ChartPoint>} points 数据点序列
 * @param {MetricId} metric 指标
 * @returns {Decimal[]} 可展示数值(已剔除缺失与非正 PE)
 * @throws {import("./errors.js").DecimalParseError} 存在脏数据
 */
export function displayValuesOf(points, metric) {
  /** @type {Decimal[]} */
  const out = [];
  for (const point of points) {
    const value = displayValue(metric, pointRawValue(point, metric));
    if (value !== null) out.push(value);
  }
  return out;
}

/**
 * 构造 ECharts 折线的 data 数组: 不可展示的点用 null 占位(断线, 不补零)。
 *
 * 说明: 交给 ECharts 的最终数值必然要转成 JS number —— 渲染器内部是浮点,
 * 这一步无法避免。所有**推导**(范围、步长、分位、格式化)都在 Decimal 上完成,
 * 轴刻度文案与 tooltip 也用 Decimal 重新格式化, 因此显示值不会出现浮点脏数字。
 *
 * @param {ReadonlyArray<ChartPoint>} points 数据点序列
 * @param {MetricId} metric 指标
 * @returns {Array<number|null>} 与 points 等长
 */
export function buildSeriesData(points, metric) {
  return points.map(function (point) {
    const value = displayValue(metric, pointRawValue(point, metric));
    return value === null ? null : Number(value.toString());
  });
}

/**
 * 取某指标某条估值线的原始字符串。
 *
 * @param {BandSet} bands 估值带集合
 * @param {MetricId} metric 指标
 * @param {BandKind} kind 估值线种类
 * @returns {string|null} 原始值或 null
 */
export function bandRawValue(bands, metric, kind) {
  const set = bands[metricField(metric)];
  const value = set[kind];
  return value === undefined ? null : value;
}

/**
 * 取某指标某条估值线的 Decimal 值。
 *
 * @param {BandSet} bands 估值带集合
 * @param {MetricId} metric 指标
 * @param {BandKind} kind 估值线种类
 * @returns {Decimal|null} 有效时返回 Decimal
 * @throws {import("./errors.js").DecimalParseError} 非空但无法解析
 */
export function bandValue(bands, metric, kind) {
  return displayValue(metric, bandRawValue(bands, metric, kind));
}

/**
 * 取某指标参与估值线计算的有效样本数。
 *
 * @param {BandSet} bands 估值带集合
 * @param {MetricId} metric 指标
 * @returns {number} 样本数, 缺失时为 0
 */
export function bandSampleSize(bands, metric) {
  const set = bands[metricField(metric)];
  const size = set.sampleSize;
  return typeof size === "number" && Number.isFinite(size) ? size : 0;
}

/**
 * 计算分位数值(百分数整数), 用于估值线图例名。
 *
 * 用 Decimal 乘 100 而不是 JS 的 `p * 100`: 0.8 * 100 在浮点下是 80.00000000000001,
 * 直接 toFixed(0) 虽然也能得到 80, 但把乘法交给 Decimal 更稳妥, 也符合项目约定。
 *
 * @param {ChartMeta} meta 元信息
 * @param {BandKind} kind 估值线种类
 * @returns {string} 例如 "80" / "50" / "20"; 元信息缺失时回退到默认 80/50/20
 */
export function percentileLabel(meta, kind) {
  if (kind === "avg") return "50";
  const raw = kind === "high" ? meta.highPercentile : meta.lowPercentile;
  const fallback = kind === "high" ? "0.8" : "0.2";
  const value = toDecimalOrNull(raw === undefined || raw === null ? fallback : raw);
  if (value === null) return kind === "high" ? "80" : "20";
  return formatFixed(value.times(100), 0);
}

/**
 * 取估值线的图例名。
 *
 * 三种形态的命名必须能让人一眼看出「这条线是什么」:
 *   - 股价 + PE Band 曲线: 「PE Band 上轨 P80」—— 曲线是倍数轨道, 不是分位线;
 *   - PE / PB: 「高估线 P80」/「中位线 P50」/「低估线 P20」—— 水平分位线;
 *   - NORMAL 口径: 「均值 +1.5σ」等。
 *
 * 「中位线」而非「平均线」: P50 是中位数, 与算术平均不是一回事。
 * 叫成平均线会让人以为它理应居中于 P20–P80 之间, 而实际上它的位置由分布
 * 偏度决定(中国平安 3 年区间里 P50 落在区间的 76% 处), 从而误判为缺陷。
 *
 * @param {BandKind} kind 估值线种类
 * @param {ChartMeta} meta 元信息(提供分位数值)
 * @param {boolean} [isCurve] 该线是否为 PE Band 曲线; 只有真画曲线时才用曲线命名
 * @returns {string} 例如 "PE Band 上轨 P80" / "中位线 P50" / "均值 +1.5σ"
 */
export function bandLegendName(kind, meta, isCurve) {
  if (meta.bandMethod === "NORMAL") {
    if (kind === "avg") return "均值";
    return kind === "high" ? "均值 +1.5σ" : "均值 -1.5σ";
  }
  if (isCurve) {
    return "PE Band " + BAND_BAND_LABEL[kind] + " P" + percentileLabel(meta, kind);
  }
  return BAND_LABEL[kind] + " P" + percentileLabel(meta, kind);
}

/**
 * 判断某条 PE Band 曲线是否真有数据可画。
 *
 * 只有「曲线存在且至少有一个非空点」才算数 —— 亏损年份整段 PE ≤ 0 时
 * 曲线全为 null, 此时必须降级回水平分位线, 否则会画出三条不存在的空轨道,
 * 图例却写着「PE Band 上轨」。
 *
 * @param {import("./types.js").BandCurve|null} curve 曲线对象
 * @param {BandKind} kind 轨道种类
 * @returns {boolean} 可画曲线时返回 true
 */
export function curveHasValues(curve, kind) {
  if (!curve) return false;
  const list = curve[kind];
  if (!Array.isArray(list)) return false;
  return list.some(function (raw) {
    return raw !== null && raw !== undefined && raw !== "";
  });
}

/**
 * 取某个指标估值带的附加统计量(当前值 / 当前分位 / z 值)。
 *
 * 三个字段都是可选字符串: 后端算不出时下发 null, 这里统一转成 null,
 * 调用方据此决定是否展示, 不要用 "—" 之类的占位混进格式化逻辑。
 *
 * @param {BandSet} bands 估值带集合
 * @param {MetricId} metric 指标
 * @param {"current"|"currentPercentile"|"zScore"} field 字段名
 * @returns {string|null} 原始字符串, 缺失或非法时为 null
 */
export function bandStat(bands, metric, field) {
  const set = bands[metricField(metric)];
  const value = set[field];
  return typeof value === "string" && value !== "" ? value : null;
}
