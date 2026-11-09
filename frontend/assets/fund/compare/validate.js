/* 基金对比响应校验与类型定义（纯函数）。 */

/** @typedef {object} ComparePoint
 * @property {string} date 日期
 * @property {string} value 归一化累计收益率（百分数字符串）
 */

/** @typedef {object} CompareSeries
 * @property {string} code 基金代码（基准为 __benchmark__）
 * @property {string} name 名称
 * @property {string} category 分类
 * @property {string} color 折线颜色
 * @property {ComparePoint[]} points 曲线点
 * @property {boolean} isBenchmark 是否为基准
 */

/** @typedef {object} CompareMetric
 * @property {string} code
 * @property {string} name
 * @property {string} totalReturn
 * @property {string|null} annualized
 * @property {string} maxDrawdown
 * @property {string|null} volatility
 * @property {string|null} sharpe
 * @property {string|null} positiveDays
 * @property {Record<string, string|null>} stage
 */

/** @typedef {object} CompareMeta
 * @property {string} start
 * @property {string} end
 * @property {string} requestedStart
 * @property {number} commonDays
 * @property {string} navField
 * @property {string} benchmark
 * @property {string} riskFreeRate
 * @property {string[]} warnings
 * @property {string} normalization
 */

/** @typedef {object} ComparePayload
 * @property {CompareMeta} meta
 * @property {CompareSeries[]} series
 * @property {CompareMetric[]} metrics
 * @property {Record<string, Array<string|null>>} correlation
 * @property {string} disclaimer
 */

export class ComparePayloadError extends Error {
  /** @param {string} message */
  constructor(message) {
    super(message);
    this.name = "ComparePayloadError";
  }
}

/** @param {unknown} v @returns {boolean} */
function isObject(v) {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}
/** @param {unknown} v @param {string} [fallback] @returns {string} */
function str(v, fallback = "") {
  return typeof v === "string" ? v : fallback;
}
/** @param {unknown} v @returns {string|null} */
function maybe(v) {
  return typeof v === "string" ? v : null;
}
/** @param {unknown} v @returns {string[]} */
function strArray(v) {
  return Array.isArray(v) ? v.filter((x) => typeof x === "string") : [];
}

/**
 * 收窄对比接口返回的 data 段。
 * @param {unknown} raw
 * @returns {ComparePayload}
 */
export function validateComparePayload(raw) {
  if (!isObject(raw)) throw new ComparePayloadError("响应 data 不是对象");
  const d = /** @type {Record<string, unknown>} */ (raw);
  if (!Array.isArray(d.series)) throw new ComparePayloadError("缺少 series 数组");
  if (!Array.isArray(d.metrics)) throw new ComparePayloadError("缺少 metrics 数组");

  const m = isObject(d.meta) ? /** @type {Record<string, unknown>} */ (d.meta) : {};
  const meta = {
    start: str(m.start), end: str(m.end), requestedStart: str(m.requestedStart),
    commonDays: typeof m.commonDays === "number" ? m.commonDays : 0,
    navField: str(m.navField, ""), benchmark: str(m.benchmark, ""),
    riskFreeRate: str(m.riskFreeRate, ""), warnings: strArray(m.warnings),
    normalization: str(m.normalization, "")
  };

  /** @type {CompareSeries[]} */
  const series = [];
  for (const item of d.series) {
    if (!isObject(item)) continue;
    const s = /** @type {Record<string, unknown>} */ (item);
    const pts = Array.isArray(s.points) ? s.points : [];
    series.push({
      code: str(s.code), name: str(s.name), category: str(s.category),
      color: str(s.color, "#2563eb"), isBenchmark: s.isBenchmark === true,
      points: pts.filter(isObject).map((p) => {
        const q = /** @type {Record<string, unknown>} */ (p);
        return { date: str(q.date), value: typeof q.value === "string" ? q.value : "0" };
      }).filter((p) => p.date)
    });
  }

  /** @type {CompareMetric[]} */
  const metrics = [];
  for (const item of d.metrics) {
    if (!isObject(item)) continue;
    const x = /** @type {Record<string, unknown>} */ (item);
    /** @type {Record<string, string|null>} */
    const stage = {};
    if (isObject(x.stage)) {
      for (const [k, v] of Object.entries(/** @type {Record<string, unknown>} */ (x.stage))) {
        stage[k] = maybe(v);
      }
    }
    metrics.push({
      code: str(x.code), name: str(x.name),
      totalReturn: str(x.totalReturn, "0"), annualized: maybe(x.annualized),
      maxDrawdown: str(x.maxDrawdown, "0"), volatility: maybe(x.volatility),
      sharpe: maybe(x.sharpe), positiveDays: maybe(x.positiveDays), stage
    });
  }

  /** @type {Record<string, Array<string|null>>} */
  const correlation = {};
  if (isObject(d.correlation)) {
    for (const [k, v] of Object.entries(/** @type {Record<string, unknown>} */ (d.correlation))) {
      if (!Array.isArray(v)) continue;
      correlation[k] = v.map((cell) => (typeof cell === "string" ? cell : null));
    }
  }

  return { meta, series, metrics, correlation, disclaimer: str(d.disclaimer) };
}
