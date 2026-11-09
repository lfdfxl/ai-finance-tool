/* 模拟定投模块常量。取值必须与后端 app/domain/dca.py、app/dto/dca.py 一致。 */

export const FREQUENCIES = Object.freeze([
  { value: "DAILY", label: "每个交易日", perYear: 244 },
  { value: "WEEKLY", label: "每周", perYear: 52 },
  { value: "BIWEEKLY", label: "每两周", perYear: 26 },
  { value: "MONTHLY", label: "每月", perYear: 12 }
]);

export const WEEKDAYS = Object.freeze([
  { value: 0, label: "周一" }, { value: 1, label: "周二" }, { value: 2, label: "周三" },
  { value: 3, label: "周四" }, { value: 4, label: "周五" }
]);

export const STRATEGIES = Object.freeze([
  { value: "FIXED", label: "定期定额" },
  { value: "MA_INDEX", label: "慧定投 · 指数均线" },
  { value: "MA_NAV", label: "慧定投 · 基金净值均线" },
  { value: "DRAWDOWN", label: "回撤加仓（不假设均值回归）" }
]);

export const DIVIDEND_MODES = Object.freeze([
  { value: "REINVEST", label: "红利再投资" },
  { value: "CASH", label: "现金分红" }
]);

/** 期初一次性买入不是定投频率，但作为机会成本对照放在同一个下拉里。 */
export const LUMP_SUM = Object.freeze({ value: "LUMP_SUM", label: "期初一次性买入", perYear: 1 });
export const ALL_FREQUENCIES = Object.freeze([...FREQUENCIES, LUMP_SUM]);

export const INDEXES = Object.freeze([
  { value: "HS300", label: "沪深300" },
  { value: "CSI500", label: "中证500" },
  { value: "GEM", label: "创业板指" }
]);

export const MA_WINDOWS = Object.freeze([
  { value: 180, label: "180 日线" },
  { value: 250, label: "250 日线" },
  { value: 500, label: "500 日线" }
]);

export const INTENSITIES = Object.freeze([
  { value: "0.5", label: "稳健" },
  { value: "1.0", label: "标准" },
  { value: "1.5", label: "激进" }
]);

/** 多方案曲线配色，循环使用。 */
export const PALETTE = Object.freeze([
  "#2563eb", "#e0962f", "#8a63d2", "#1c9a55", "#d0453d", "#0f8b9a"
]);

export const MAX_PLANS = 8;

export const TEXT = Object.freeze({
  needFund: "请先在上方搜索并点选一只基金，再开始定投回测",
  needPlans: "至少需要一个方案",
  noResult: "暂无回测结果",
  conclusionTitle: "对比结论",
  disclaimer: "历史回测不构成投资建议",
  weekdayLabel: "扣款周几",
  domLabel: "扣款日（号）",
  dailyTiming: "每个交易日",
  lumpSumTiming: "期初一次性"
});

/** 周期每年大致扣款次数，用于把年度预算折算成每期金额。
 *
 * @param {string} freq 频率值
 * @returns {number} 每年扣款次数（未知频率按每月 12 次兜底）
 */
export function perYearOf(freq) {
  const hit = FREQUENCIES.find((f) => f.value === freq);
  return hit ? hit.perYear : 12;
}
