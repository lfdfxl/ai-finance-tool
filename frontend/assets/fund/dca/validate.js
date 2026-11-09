/* 定投回测响应校验（纯函数）。 */

export class DcaPayloadError extends Error {
  /** @param {string} message 错误文案 */
  constructor(message) {
    super(message);
    this.name = "DcaPayloadError";
  }
}

/**
 * @param {unknown} v 待判值
 * @returns {v is Record<string, unknown>} 是否为普通对象（非数组、非 null）
 */
function isObject(v) {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

/**
 * @param {unknown} v 待收窄的值
 * @param {string} [fallback] 缺失时的回退值
 * @returns {string} 字符串
 */
function str(v, fallback = "") {
  return typeof v === "string" ? v : fallback;
}

/** 后端承诺金额/比率一律以 Decimal 字符串下发；出现 number 说明契约被破坏。
 *
 * @param {unknown} v 待收窄的值
 * @param {string} [fallback] 缺失时的回退值
 * @returns {string} Decimal 字符串
 */
function numStr(v, fallback = "0") {
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") {
    throw new DcaPayloadError("金额/比率字段应为字符串，实际为 " + typeof v);
  }
  return fallback;
}

/**
 * @param {unknown} v 待收窄的值
 * @returns {string[]} 只保留字符串项
 */
function strArray(v) {
  return Array.isArray(v) ? v.filter((x) => typeof x === "string") : [];
}

/** @param {unknown} raw apiPost 返回的 data 段
 *  @returns {import("../types.js").DcaPayload} 已收窄的 payload */
export function validateDcaPayload(raw) {
  if (!isObject(raw)) throw new DcaPayloadError("响应 data 不是对象");
  const d = raw;
  if (!Array.isArray(d.plans)) throw new DcaPayloadError("缺少 plans 数组");

  const f = isObject(d.fund) ? d.fund : {};
  const m = isObject(d.meta) ? d.meta : {};
  const c = isObject(d.comparison) ? d.comparison : {};

  const plans = d.plans.map((p, i) => {
    if (!isObject(p)) throw new DcaPayloadError("plans[" + i + "] 不是对象");
    const r = p;
    const curve = Array.isArray(r.curve) ? r.curve.filter(isObject).map((o) => {
      const q = o;
      return { date: str(q.date), invested: numStr(q.invested), value: numStr(q.value) };
    }).filter((x) => x.date) : [];
    return {
      id: str(r.id, "plan" + i),
      label: str(r.label, "方案 " + (i + 1)),
      frequency: str(r.frequency),
      strategy: str(r.strategy),
      invested: numStr(r.invested),
      finalValue: numStr(r.finalValue),
      profit: numStr(r.profit),
      returnRate: numStr(r.returnRate),
      annualized: typeof r.annualized === "string" ? r.annualized : null,
      maxDrawdown: numStr(r.maxDrawdown),
      contributions: typeof r.contributions === "number" ? r.contributions : 0,
      avgAmount: numStr(r.avgAmount),
      minAmount: numStr(r.minAmount),
      maxAmount: numStr(r.maxAmount),
      dividendCash: numStr(r.dividendCash, "0"),
      curve,
      warnings: strArray(r.warnings)
    };
  });

  /** @type {Record<string, import("../types.js").DcaRobust>} */
  const robust = {};
  if (isObject(d.robust)) {
    for (const [key, val] of Object.entries(d.robust)) {
      if (!isObject(val)) continue;
      const r = val;
      robust[key] = {
        windows: typeof r.windows === "number" ? r.windows : 0,
        avgReturnRate: numStr(r.avgReturnRate),
        bestRate: numStr(r.bestRate),
        worstRate: numStr(r.worstRate),
        winRateVsFixed: typeof r.winRateVsFixed === "string" ? r.winRateVsFixed : null
      };
    }
  }

  const b = isObject(d.benchmark) ? d.benchmark : null;
  const a = isObject(d.assetState) ? d.assetState : null;
  /** @param {unknown} v 待收窄的值 @returns {string|null} 字符串或 null */
  const maybe = (v) => (typeof v === "string" ? v : null);

  return {
    fund: { code: str(f.code), name: str(f.name), category: str(f.category) },
    meta: {
      start: str(m.start), end: str(m.end),
      tradeDays: typeof m.tradeDays === "number" ? m.tradeDays : 0,
      navField: str(m.navField, "adjusted_nav"),
      navSource: str(m.navSource), indexSource: str(m.indexSource),
      indexCodes: strArray(m.indexCodes),
      scheduleRule: str(m.scheduleRule), rateRule: str(m.rateRule),
      warnings: strArray(m.warnings)
    },
    plans,
    robust,
    benchmark: b ? {
      annualRate: numStr(b.annualRate), invested: numStr(b.invested),
      finalValue: numStr(b.finalValue), profit: numStr(b.profit),
      returnRate: numStr(b.returnRate), note: str(b.note)
    } : null,
    assetState: a ? {
      latestNav: maybe(a.latestNav), currentDrawdown: maybe(a.currentDrawdown),
      aboveMa250: maybe(a.aboveMa250), return1y: maybe(a.return1y),
      return3y: maybe(a.return3y), volatility1y: maybe(a.volatility1y),
      trendLike: a.trendLike === true, hint: str(a.hint)
    } : null,
    comparison: {
      bestPlanId: typeof c.bestPlanId === "string" ? c.bestPlanId : null,
      note: str(c.note),
      disclaimer: str(c.disclaimer)
    },
    disclaimer: str(d.disclaimer)
  };
}
