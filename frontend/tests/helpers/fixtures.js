/* ===========================================================================
   测试辅助 —— 图表响应样本
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: ./load-decimal.js

   用途:
     构造与后端 valuation-chart 响应同形的样本, 覆盖需求点名的各种边界:
     正常 A 股 / 港股 / 低价高 PE(参考线超出 Y 轴范围)/ PE 全为负(亏损股)/
     指标整列缺失。所有数值都是字符串, 与真实契约一致。
   =========================================================================== */

import "./load-decimal.js";

/**
 * 克隆后返回, 避免用例之间互相污染。
 *
 * @param {object} value 原始对象
 * @returns {object} 深拷贝
 */
function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

/** A 股样本: 股价 1400~1900, PE 约 22, PB 约 8。 */
export const A_SHARE = {
  stock: { market: "A_SHARE", code: "600519", name: "贵州茅台", currency: "CNY" },
  points: [
    { date: "2024-01-02", price: "1685.01", pe: "22.31", pb: "8.12" },
    { date: "2024-01-03", price: "1700.00", pe: "22.51", pb: "8.19" },
    { date: "2024-01-04", price: "1660.50", pe: "21.99", pb: "8.00" },
    { date: "2024-01-05", price: "1650.00", pe: null, pb: null }
  ],
  bands: {
    price: { high: "1900.00", avg: "1600.00", low: "1400.00", sampleSize: 4, filteredOut: 0 },
    pe: { high: "29.90", avg: "22.07", low: "19.62", sampleSize: 3, filteredOut: 1 },
    pb: { high: "9.50", avg: "8.10", low: "7.20", sampleSize: 3, filteredOut: 1 }
  },
  meta: {
    adjustLabel: "前复权",
    peDefinition: "TTM",
    pbDefinition: "MRQ",
    highPercentile: "0.8",
    lowPercentile: "0.2",
    peGranularity: "DAILY",
    pbGranularity: "DAILY",
    fromCache: false,
    source: "eastmoney:kline+eastmoney:valuation",
    dataDate: "2024-01-05"
  }
};

/** 港股样本: 币种 HKD, 价格应保留 3 位小数。 */
export const HK = {
  stock: { market: "HK", code: "00700", name: "腾讯控股", currency: "HKD" },
  points: [
    { date: "2024-01-02", price: "301.400", pe: "14.20", pb: "3.10" },
    { date: "2024-01-03", price: "305.600", pe: "14.41", pb: "3.14" },
    { date: "2024-01-04", price: "298.800", pe: "14.09", pb: "3.07" }
  ],
  bands: {
    price: { high: "380.000", avg: "310.000", low: "260.000", sampleSize: 3, filteredOut: 0 },
    pe: { high: "18.50", avg: "15.10", low: "12.80", sampleSize: 3, filteredOut: 0 },
    pb: { high: "4.20", avg: "3.40", low: "2.90", sampleSize: 3, filteredOut: 0 }
  },
  meta: {
    adjustLabel: "前复权",
    peDefinition: "TTM",
    pbDefinition: "MRQ",
    highPercentile: "0.8",
    lowPercentile: "0.2",
    peGranularity: "DAILY",
    pbGranularity: "DAILY"
  }
};

/**
 * 低价高 PE 样本: 股价个位数, PE 几十倍 —— 用于验证
 * 「非激活指标数值超出 Y 轴范围时不裁剪数据、不改轴」。
 */
export const LOW_PRICE_HIGH_PE = {
  stock: { market: "A_SHARE", code: "600036", name: "招商银行", currency: "CNY" },
  points: [
    { date: "2024-01-02", price: "3.50", pe: "45.20", pb: "0.52" },
    { date: "2024-01-03", price: "3.62", pe: "46.10", pb: "0.54" },
    { date: "2024-01-04", price: "3.44", pe: "44.80", pb: "0.51" }
  ],
  bands: {
    price: { high: "4.10", avg: "3.55", low: "3.05", sampleSize: 3, filteredOut: 0 },
    pe: { high: "52.00", avg: "45.30", low: "40.10", sampleSize: 3, filteredOut: 0 },
    pb: { high: "0.62", avg: "0.53", low: "0.46", sampleSize: 3, filteredOut: 0 }
  },
  meta: {
    adjustLabel: "前复权",
    peDefinition: "TTM",
    pbDefinition: "MRQ",
    highPercentile: "0.8",
    lowPercentile: "0.2"
  }
};

/**
 * 亏损股样本: PE 全为负 -> 按约定视为无有效数据, 估值线也不计算。
 * 股价与 PB 仍然正常, 用于验证「其他折线仍可悬停读取」。
 */
export const LOSS_MAKING = {
  stock: { market: "A_SHARE", code: "000001", name: "示例亏损股", currency: "CNY" },
  points: [
    { date: "2024-01-02", price: "12.30", pe: "-8.40", pb: "1.20" },
    { date: "2024-01-03", price: "12.05", pe: "-8.22", pb: "1.18" },
    { date: "2024-01-04", price: "11.88", pe: "-8.10", pb: "1.16" }
  ],
  bands: {
    price: { high: "14.20", avg: "12.30", low: "10.80", sampleSize: 3, filteredOut: 0 },
    pe: { high: null, avg: null, low: null, sampleSize: 0, filteredOut: 3 },
    pb: { high: "1.35", avg: "1.21", low: "1.10", sampleSize: 3, filteredOut: 0 }
  },
  meta: {
    adjustLabel: "前复权",
    peDefinition: "TTM",
    pbDefinition: "MRQ",
    highPercentile: "0.8",
    lowPercentile: "0.2"
  }
};

/** 指标整列缺失样本: PE / PB 全为 null(如港股无公开估值序列)。 */
export const NO_VALUATION = {
  stock: { market: "HK", code: "00939", name: "建设银行", currency: "HKD" },
  points: [
    { date: "2024-01-02", price: "6.120", pe: null, pb: null },
    { date: "2024-01-03", price: "6.180", pe: null, pb: null },
    { date: "2024-01-04", price: "6.050", pe: null, pb: null }
  ],
  bands: {
    price: { high: "7.40", avg: "6.30", low: "5.60", sampleSize: 3, filteredOut: 0 },
    pe: { high: null, avg: null, low: null, sampleSize: 0, filteredOut: 0 },
    pb: { high: null, avg: null, low: null, sampleSize: 0, filteredOut: 0 }
  },
  meta: {
    adjustLabel: "前复权",
    peDefinition: "TTM",
    pbDefinition: "MRQ",
    highPercentile: "0.8",
    lowPercentile: "0.2",
    peGranularity: "UNAVAILABLE",
    pbGranularity: "UNAVAILABLE"
  }
};

/**
 * 取样本的深拷贝。
 *
 * @param {object} fixture 样本模板
 * @returns {object} 副本
 */
export function copy(fixture) {
  return clone(fixture);
}
