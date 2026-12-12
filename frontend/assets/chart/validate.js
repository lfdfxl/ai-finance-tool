/* ===========================================================================
   AI金融数据工具 —— 图表响应校验与归一化
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: ./errors.js, ./types.js(仅类型)

   用途:
     在渲染之前把后端响应校验一遍, 并把可选字段补成统一形状。
     目的有两个:
       1. 坏数据在入口就暴露(抛 ChartPayloadError), 不会一路带着 null 走到
          渲染阶段再以「NaN 折线」这种难查的形式表现出来;
       2. 渲染模块可以假定字段完整, 不需要到处写防御性判空。

   宽松/严格的分界:
     - 严格: 已存在于契约中的字段, 若类型不对直接抛错(说明上游改了契约或返回了
             脏数据, 必须让人知道, 不能静默兼容)。
     - 宽松: 契约里允许的「可选/可为 null」字段缺失时补默认值, 这样后端将来
             只增字段(契约允许的唯一变更方向)不会导致前端崩。
   =========================================================================== */

import { ChartPayloadError } from "./errors.js";

/** 与后端 Market 枚举一致的取值。 */
const MARKETS = Object.freeze(["A_SHARE", "HK"]);

/** 交易日格式。 */
const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

/** 币种: 三位大写字母。 */
const CURRENCY_PATTERN = /^[A-Z]{3}$/;

/** PE / PB 口径在响应缺省时的兜底文案(与后端 DTO 默认值一致)。 */
const DEFAULT_PE_DEFINITION = "TTM";
const DEFAULT_PB_DEFINITION = "MRQ";

/**
 * @typedef {import("./types.js").ChartPayload} ChartPayload
 * @typedef {import("./types.js").ChartPoint} ChartPoint
 * @typedef {import("./types.js").BandValues} BandValues
 */

/**
 * 判断是否为「普通对象」(排除 null、数组)。
 *
 * @param {unknown} value 待判断值
 * @returns {boolean} true 表示可按键取值
 */
function isRecord(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * 从一个未知对象上按键取值。
 *
 * 用 unknown 而不是 any: 取出来的值仍然是未知类型, 必须经过下面的
 * 类型守卫才能使用 —— 这正是「禁止 any」想要的效果。
 *
 * @param {unknown} source 来源对象
 * @param {string} key 键名
 * @returns {unknown} 值(可能为 undefined)
 */
function pick(source, key) {
  return isRecord(source) ? (/** @type {Record<string, unknown>} */ (source))[key] : undefined;
}

/**
 * 校验「十进制字符串或缺失」。
 *
 * @param {unknown} value 待校验值
 * @param {string} path 出错时用于定位的字段路径
 * @returns {string|null} 归一化后的值(null 表示缺失)
 * @throws {ChartPayloadError} 既非字符串也非 null/undefined
 */
function asDecimalStringOrNull(value, path) {
  if (value === null || value === undefined) return null;
  if (typeof value !== "string") {
    throw new ChartPayloadError("字段类型应为十进制字符串：" + path, {
      path: path,
      actualType: typeof value
    });
  }
  return value;
}

/**
 * 校验「有限数字或缺失」。
 *
 * @param {unknown} value 待校验值
 * @param {number} fallback 缺失时的兜底值
 * @param {string} path 字段路径
 * @returns {number} 归一化后的数字
 * @throws {ChartPayloadError} 存在但不是有限数字
 */
function asFiniteNumber(value, fallback, path) {
  if (value === null || value === undefined) return fallback;
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new ChartPayloadError("字段类型应为数字：" + path, {
      path: path,
      actualType: typeof value
    });
  }
  return value;
}

/**
 * 校验单个指标的三条估值线。
 *
 * @param {unknown} raw 原始 band 对象
 * @param {string} path 字段路径
 * @returns {BandValues} 归一化后的估值线
 * @throws {ChartPayloadError} 结构不合法
 */
function validateBandValues(raw, path) {
  if (!isRecord(raw)) {
    throw new ChartPayloadError("估值线字段应为对象：" + path, { path: path });
  }
  return Object.freeze({
    high: asDecimalStringOrNull(pick(raw, "high"), path + ".high"),
    avg: asDecimalStringOrNull(pick(raw, "avg"), path + ".avg"),
    low: asDecimalStringOrNull(pick(raw, "low"), path + ".low"),
    sampleSize: asFiniteNumber(pick(raw, "sampleSize"), 0, path + ".sampleSize"),
    filteredOut: asFiniteNumber(pick(raw, "filteredOut"), 0, path + ".filteredOut"),
    current: asDecimalStringOrNull(pick(raw, "current"), path + ".current"),
    currentPercentile: asDecimalStringOrNull(pick(raw, "currentPercentile"), path + ".currentPercentile"),
    zScore: asDecimalStringOrNull(pick(raw, "zScore"), path + ".zScore")
  });
}

/**
 * 校验价格空间的三条 PE Band 曲线。
 *
 * 契约里这是**可选**字段: 旧响应没有它, PE 数据不可用时后端也返回 null。
 * 因此结构不合法时按「没有曲线」处理(降级回水平分位线), 不抛错 ——
 * 曲线是增强信息, 缺了不该让整张图挂掉。
 *
 * 与 points 的长度必须一致, 否则曲线与横轴会错位; 不一致时同样降级。
 *
 * @param {unknown} raw 原始对象
 * @param {number} pointCount 数据点数量
 * @returns {import("./types.js").BandCurve|null} 归一化后的曲线
 */
function validateBandCurve(raw, pointCount) {
  if (!isRecord(raw)) return null;
  const out = {};
  for (const kind of ["high", "avg", "low"]) {
    const list = pick(raw, kind);
    if (!Array.isArray(list) || list.length !== pointCount) return null;
    /** @type {Array<string|null>} */
    const values = [];
    for (const item of list) {
      if (item === null || item === undefined) {
        values.push(null);
      } else if (typeof item === "string") {
        values.push(item);
      } else {
        return null;
      }
    }
    out[kind] = Object.freeze(values);
  }
  const rawMultiples = pick(raw, "peMultiples");
  out.peMultiples = Object.freeze(
    isRecord(rawMultiples) ? { ...rawMultiples } : {}
  );
  return Object.freeze(out);
}

/**
 * 校验单个数据点。
 *
 * @param {unknown} raw 原始数据点
 * @param {number} index 下标(用于错误定位)
 * @returns {ChartPoint} 归一化后的数据点
 * @throws {ChartPayloadError} 结构不合法
 */
function validatePoint(raw, index) {
  const path = "points[" + index + "]";
  if (!isRecord(raw)) {
    throw new ChartPayloadError("数据点应为对象：" + path, { path: path });
  }
  const date = pick(raw, "date");
  if (typeof date !== "string" || !DATE_PATTERN.test(date)) {
    throw new ChartPayloadError("数据点日期格式应为 YYYY-MM-DD：" + path + ".date", { path: path + ".date" });
  }
  return Object.freeze({
    date: date,
    price: asDecimalStringOrNull(pick(raw, "price"), path + ".price"),
    pe: asDecimalStringOrNull(pick(raw, "pe"), path + ".pe"),
    pb: asDecimalStringOrNull(pick(raw, "pb"), path + ".pb")
  });
}

/**
 * 校验并归一化 valuation-chart 接口的 data 段。
 *
 * @param {unknown} input 接口返回的 data 段(未知类型, 必须校验后使用)
 * @returns {ChartPayload} 冻结后的归一化结果
 * @throws {ChartPayloadError} 任一必需字段缺失或类型不符
 *
 * @example
 *   const payload = validateChartPayload(await apiGet("/stocks/A_SHARE/600519/valuation-chart", q));
 *   payload.points.length; // 已完成校验, 可直接使用
 */
export function validateChartPayload(input) {
  if (!isRecord(input)) {
    throw new ChartPayloadError("图表响应应为对象", { actualType: typeof input });
  }

  // ---- stock
  const rawStock = pick(input, "stock");
  if (!isRecord(rawStock)) {
    throw new ChartPayloadError("缺少 stock 字段或类型不符", { path: "stock" });
  }
  const market = pick(rawStock, "market");
  if (typeof market !== "string" || MARKETS.indexOf(market) < 0) {
    throw new ChartPayloadError("stock.market 取值不合法", { path: "stock.market", actual: market });
  }
  const code = pick(rawStock, "code");
  if (typeof code !== "string" || code === "") {
    throw new ChartPayloadError("stock.code 缺失或为空", { path: "stock.code" });
  }
  const name = pick(rawStock, "name");
  if (typeof name !== "string") {
    throw new ChartPayloadError("stock.name 缺失", { path: "stock.name" });
  }
  const currency = pick(rawStock, "currency");
  if (typeof currency !== "string" || !CURRENCY_PATTERN.test(currency)) {
    throw new ChartPayloadError("stock.currency 应为三位大写币种代码", {
      path: "stock.currency",
      actual: currency
    });
  }

  // ---- points
  const rawPoints = pick(input, "points");
  if (rawPoints !== undefined && rawPoints !== null && !Array.isArray(rawPoints)) {
    throw new ChartPayloadError("points 应为数组", { path: "points" });
  }
  const rawPointList = Array.isArray(rawPoints) ? rawPoints : [];
  const points = rawPointList.map(function (item, index) {
    return validatePoint(item, index);
  });

  // ---- bands
  const rawBands = pick(input, "bands");
  if (rawBands !== undefined && rawBands !== null && !isRecord(rawBands)) {
    throw new ChartPayloadError("bands 应为对象", { path: "bands" });
  }
  const emptyBand = { high: null, avg: null, low: null, sampleSize: 0, filteredOut: 0 };
  const bands = Object.freeze({
    price: validateBandValues(pick(rawBands, "price") === undefined ? emptyBand : pick(rawBands, "price"), "bands.price"),
    pe: validateBandValues(pick(rawBands, "pe") === undefined ? emptyBand : pick(rawBands, "pe"), "bands.pe"),
    pb: validateBandValues(pick(rawBands, "pb") === undefined ? emptyBand : pick(rawBands, "pb"), "bands.pb")
  });

  // ---- priceBands（可选：缺失或结构不符时降级为水平分位线）
  const priceBands = validateBandCurve(pick(input, "priceBands"), points.length);

  // ---- meta
  const rawMeta = pick(input, "meta");
  if (!isRecord(rawMeta)) {
    throw new ChartPayloadError("缺少 meta 字段或类型不符", { path: "meta" });
  }
  const adjustLabel = pick(rawMeta, "adjustLabel");
  if (typeof adjustLabel !== "string" || adjustLabel === "") {
    throw new ChartPayloadError("meta.adjustLabel 缺失", { path: "meta.adjustLabel" });
  }
  const peDefinition = pick(rawMeta, "peDefinition");
  const pbDefinition = pick(rawMeta, "pbDefinition");
  const meta = Object.freeze({
    adjustLabel: adjustLabel,
    peDefinition: typeof peDefinition === "string" && peDefinition !== "" ? peDefinition : DEFAULT_PE_DEFINITION,
    pbDefinition: typeof pbDefinition === "string" && pbDefinition !== "" ? pbDefinition : DEFAULT_PB_DEFINITION,
    highPercentile: asDecimalStringOrNull(pick(rawMeta, "highPercentile"), "meta.highPercentile"),
    lowPercentile: asDecimalStringOrNull(pick(rawMeta, "lowPercentile"), "meta.lowPercentile"),
    bandMethod: typeof pick(rawMeta, "bandMethod") === "string" ? String(pick(rawMeta, "bandMethod")) : "QUANTILE",
    bandNote: typeof pick(rawMeta, "bandNote") === "string" ? String(pick(rawMeta, "bandNote")) : null,
    isSample: pick(rawMeta, "isSample") === true,
    peGranularity: typeof pick(rawMeta, "peGranularity") === "string" ? String(pick(rawMeta, "peGranularity")) : undefined,
    pbGranularity: typeof pick(rawMeta, "pbGranularity") === "string" ? String(pick(rawMeta, "pbGranularity")) : undefined,
    fromCache: pick(rawMeta, "fromCache") === true,
    source: typeof pick(rawMeta, "source") === "string" ? String(pick(rawMeta, "source")) : undefined,
    dataDate: typeof pick(rawMeta, "dataDate") === "string" ? String(pick(rawMeta, "dataDate")) : undefined
  });

  return Object.freeze({
    stock: Object.freeze({
      market: /** @type {import("./types.js").MarketId} */ (market),
      code: code,
      name: name,
      currency: currency
    }),
    points: Object.freeze(points),
    bands: bands,
    priceBands: priceBands,
    meta: meta
  });
}
