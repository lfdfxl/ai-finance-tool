/* 定投回测响应校验（纯函数）。 */

export class DcaPayloadError extends Error {
  constructor(message) {
    super(message);
    this.name = "DcaPayloadError";
  }
}

function isObject(v) {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}
function str(v, fallback = "") {
  return typeof v === "string" ? v : fallback;
}
/** 后端承诺金额/比率一律以 Decimal 字符串下发；出现 number 说明契约被破坏。 */
function numStr(v, fallback = "0") {
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") {
    throw new DcaPayloadError("金额/比率字段应为字符串，实际为 " + typeof v);
  }
  return fallback;
}
function strArray(v) {
  return Array.isArray(v) ? v.filter((x) => typeof x === "string") : [];
}

/** @param {unknown} raw apiPost 返回的 data 段 */
export function validateDcaPayload(raw) {
  if (!isObject(raw)) throw new DcaPayloadError("响应 data 不是对象");
  const d = /** @type {Record<string, unknown>} */ (raw);
  if (!Array.isArray(d.plans)) throw new DcaPayloadError("缺少 plans 数组");

  const f = isObject(d.fund) ? /** @type {Record<string, unknown>} */ (d.fund) : {};
  const m = isObject(d.meta) ? /** @type {Record<string, unknown>} */ (d.meta) : {};
  const c = isObject(d.comparison) ? /** @type {Record<string, unknown>} */ (d.comparison) : {};

  const plans = d.plans.map((p, i) => {
    if (!isObject(p)) throw new DcaPayloadError("plans[" + i + "] 不是对象");
    const r = /** @type {Record<string, unknown>} */ (p);
    const curve = Array.isArray(r.curve) ? r.curve.filter(isObject).map((o) => {
      const q = /** @type {Record<string, unknown>} */ (o);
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

  const robust = {};
  if (isObject(d.robust)) {
    for (const [key, val] of Object.entries(/** @type {Record<string, unknown>} */ (d.robust))) {
      if (!isObject(val)) continue;
      const r = /** @type {Record<string, unknown>} */ (val);
      robust[key] = {
        windows: typeof r.windows === "number" ? r.windows : 0,
        avgReturnRate: numStr(r.avgReturnRate),
        bestRate: numStr(r.bestRate),
        worstRate: numStr(r.worstRate),
        winRateVsFixed: typeof r.winRateVsFixed === "string" ? r.winRateVsFixed : null
      };
    }
  }

  const b = isObject(d.benchmark) ? /** @type {Record<string, unknown>} */ (d.benchmark) : null;
  const a = isObject(d.assetState) ? /** @type {Record<string, unknown>} */ (d.assetState) : null;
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
