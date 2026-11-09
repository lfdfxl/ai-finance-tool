/* ===========================================================================
   基金走势响应校验（纯函数）
   接口返回的是 unknown，必须先收窄再喂给 ECharts / DOM，避免后端字段改动
   在渲染层变成一堆 undefined 或静默空白图。
   =========================================================================== */

import { NAV_TYPE_ORDER, ZONE_CLASS } from "./constants.js";

/** 响应结构不合法时抛出。 */
export class FundPayloadError extends Error {
  /** @param {string} message 错误文案 */
  constructor(message) {
    super(message);
    this.name = "FundPayloadError";
  }
}

/**
 * @param {unknown} v 待判值
 * @returns {v is Record<string, unknown>} 是否为普通对象（非数组、非 null）
 */
function isObject(v) {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

/** 允许 string / null / undefined，其余（尤其 number）一律视为口径错误。
 *  后端承诺所有净值以 Decimal 字符串下发，出现 number 说明契约被破坏。
 *
 * @param {unknown} v 待收窄的值
 * @param {string} path 字段路径（报错用）
 * @returns {string|null} 字符串或 null
 */
function nullableString(v, path) {
  if (v === null || v === undefined || v === "") return null;
  if (typeof v !== "string") {
    throw new FundPayloadError(path + " 应为字符串或 null，实际为 " + typeof v);
  }
  return v;
}

/**
 * @param {unknown} v 待收窄的值
 * @param {string} path 字段路径（报错用）
 * @returns {string} 非空字符串
 */
function requireString(v, path) {
  if (typeof v !== "string" || !v) throw new FundPayloadError(path + " 缺失或不是字符串");
  return v;
}

/**
 * @param {unknown} v 待收窄的值
 * @returns {number} 整数值，非数值一律 0
 */
function intOrZero(v) {
  return typeof v === "number" && Number.isFinite(v) ? Math.trunc(v) : 0;
}

/**
 * @param {unknown} v 待收窄的值
 * @returns {string[]} 只保留字符串项
 */
function stringArray(v) {
  if (!Array.isArray(v)) return [];
  return v.filter((x) => typeof x === "string");
}

/**
 * 校验并规范化 nav-chart 的 data 段。
 *
 * @param {unknown} raw apiGet 返回的 data 段
 * @returns {import("./types.js").FundPayload} 已收窄的 payload
 * @throws {FundPayloadError} 结构不合法
 */
export function validateFundPayload(raw) {
  if (!isObject(raw)) throw new FundPayloadError("响应 data 不是对象");
  const d = raw;

  const f = d.fund;
  if (!isObject(f)) throw new FundPayloadError("缺少 fund 对象");
  const fund = {
    code: requireString(f.code, "fund.code"),
    name: requireString(f.name, "fund.name"),
    category: typeof f.category === "string" ? f.category : ""
  };

  if (!Array.isArray(d.points)) throw new FundPayloadError("points 不是数组");
  const points = d.points.map((p, i) => {
    if (!isObject(p)) throw new FundPayloadError("points[" + i + "] 不是对象");
    const row = /** @type {Record<string, unknown>} */ (p);
    return {
      date: requireString(row.date, "points[" + i + "].date"),
      unit: nullableString(row.unit, "points[" + i + "].unit"),
      cumulative: nullableString(row.cumulative, "points[" + i + "].cumulative"),
      adjusted: nullableString(row.adjusted, "points[" + i + "].adjusted"),
      ma120: nullableString(row.ma120, "points[" + i + "].ma120"),
      ma250: nullableString(row.ma250, "points[" + i + "].ma250")
    };
  });

  const b = isObject(d.bands) ? d.bands : {};
  const bands = {
    high: nullableString(b.high, "bands.high"),
    avg: nullableString(b.avg, "bands.avg"),
    low: nullableString(b.low, "bands.low"),
    sampleSize: intOrZero(b.sampleSize),
    filteredOut: intOrZero(b.filteredOut)
  };

  const p = isObject(d.position) ? d.position : {};
  // 用 `in` 判定而不是取下标：ZONE_CLASS 是字面量对象，没有 string 索引签名。
  const zone = typeof p.zone === "string" && p.zone in ZONE_CLASS
    ? /** @type {import("./types.js").ZoneKey} */ (p.zone)
    : "UNKNOWN";
  const position = {
    currentPercentile: nullableString(p.currentPercentile, "position.currentPercentile"),
    zone,
    zoneLabel: typeof p.zoneLabel === "string" ? p.zoneLabel : "样本不足",
    latestValue: nullableString(p.latestValue, "position.latestValue"),
    note: typeof p.note === "string" ? p.note : ""
  };

  const m = isObject(d.meta) ? d.meta : {};
  const navType = typeof m.navType === "string" && NAV_TYPE_ORDER.indexOf(m.navType) >= 0
    ? /** @type {import("./types.js").NavType} */ (m.navType)
    : "CUMULATIVE";
  const meta = {
    navType,
    navTypeLabel: typeof m.navTypeLabel === "string" ? m.navTypeLabel : navType,
    highPercentile: typeof m.highPercentile === "string" ? m.highPercentile : "0.8",
    lowPercentile: typeof m.lowPercentile === "string" ? m.lowPercentile : "0.2",
    source: typeof m.source === "string" ? m.source : "",
    sources: isObject(m.sources) ? m.sources : {},
    fromCache: m.fromCache === true,
    isSample: m.isSample === true,
    start: typeof m.start === "string" ? m.start : "",
    end: typeof m.end === "string" ? m.end : "",
    pointCount: intOrZero(m.pointCount),
    dataDate: typeof m.dataDate === "string" ? m.dataDate : null,
    inceptionDate: typeof m.inceptionDate === "string" ? m.inceptionDate : null,
    maWindows: isObject(m.maWindows) ? m.maWindows : { ma120: 120, ma250: 250 },
    warnings: stringArray(m.warnings)
  };

  return {
    fund,
    points,
    bands,
    position,
    meta,
    disclaimer: typeof d.disclaimer === "string" ? d.disclaimer : ""
  };
}

/**
 * 校验基金档案卡响应。
 * 字段多且上游常缺失，一律按「字符串或 null」收窄，缺失显示「—」，绝不补零。
 *
 * @param {unknown} raw data 段
 * @returns {import("./types.js").FundProfile} 已收窄的档案
 * @throws {FundPayloadError} 结构不合法
 */
export function validateFundProfile(raw) {
  if (!isObject(raw)) throw new FundPayloadError("档案响应 data 不是对象");
  const d = raw;
  const keys = [
    "category", "inceptionDate", "latestNavDate", "unitNav", "cumulativeNav",
    "dailyGrowth", "return1m", "return3m", "return6m", "return1y",
    "fundScale", "scaleAsOf", "manager", "managerStar", "managerWorkTime",
    "managerFundSize", "originalFee", "currentFee", "minPurchase",
    "stockRatio", "bondRatio", "cashRatio", "institutionRatio", "personalRatio",
    "performanceScore", "source", "disclaimer"
  ];
  /** @type {Record<string, string|null|boolean|string[]>} */
  const out = {
    code: requireString(d.code, "profile.code"),
    name: requireString(d.name, "profile.name"),
    fromCache: d.fromCache === true,
    topHoldings: stringArray(d.topHoldings),
    warnings: stringArray(d.warnings)
  };
  for (const k of keys) out[k] = nullableString(d[k], "profile." + k);
  return /** @type {import("./types.js").FundProfile} */ (out);
}

/**
 * 校验基金搜索候选列表。
 * @param {unknown} raw data 段
 * @returns {import("./types.js").FundHits} 命中列表
 */
export function validateFundHits(raw) {
  if (!isObject(raw) || !Array.isArray(raw.items)) return { items: [], total: 0, warnings: [] };
  const d = raw;
  const items = raw.items.filter(isObject).map((o) => {
    const r = o;
    return {
      code: typeof r.code === "string" ? r.code : "",
      name: typeof r.name === "string" ? r.name : "",
      category: typeof r.category === "string" ? r.category : "",
      pinyin: typeof r.pinyin === "string" ? r.pinyin : "",
      matchType: typeof r.matchType === "string" ? r.matchType : ""
    };
  }).filter((x) => x.code && x.name);
  return {
    items,
    total: typeof d.total === "number" && Number.isFinite(d.total) ? d.total : items.length,
    warnings: stringArray(d.warnings)
  };
}
