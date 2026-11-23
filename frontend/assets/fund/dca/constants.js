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

/** 定投快捷回测年限：一键把起止日期倒推到今天的 N 年前。 */
export const QUICK_YEARS = Object.freeze([1, 2, 3, 4, 5, 6]);

/**
 * 按「当天日期」倒推 N 年，得到 [start, end]。
 *
 * 用本地日历而非毫秒差：365.25 天 × N 会把起止日错开一两天。
 * 闰日（2 月 29 日）倒推到非闰年时，JS 会溢出到 3 月 1 日，这里钳回 2 月 28 日。
 *
 * @param {number} years 倒推年数（1~6）
 * @param {Date} [now] 注入当前时间，便于测试
 * @returns {{start: string, end: string}} YYYY-MM-DD
 */
/** @param {number} years @param {Date} [now] */
export function quickRange(years, now = new Date()) {
  const end = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  let start = new Date(end.getFullYear() - years, end.getMonth(), end.getDate());
  // 2 月 29 日落到非闰年会被 Date 自动进到 3 月，显式钳回 2 月末
  if (start.getMonth() !== end.getMonth()) {
    start = new Date(end.getFullYear() - years, end.getMonth(), 28);
  }
  /** @param {Date} d */
  const iso = (d) => d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0")
    + "-" + String(d.getDate()).padStart(2, "0");
  return { start: iso(start), end: iso(end) };
}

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
