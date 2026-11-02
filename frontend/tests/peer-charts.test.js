/* ===========================================================================
   单元测试 —— 同业对比图表配置
   作者: WorkBuddy   创建/更新时间: 2026-10-27
   依赖: node:test, node:assert, ../assets/peer/charts.js

   覆盖点: 雷达分位合成与「估值反向」、散点剔除亏损股、单行业才画中位线、
           走势归一化（首日=100）、多序列日期对齐。
   =========================================================================== */

import test from "node:test";
import assert from "node:assert/strict";

import {
  RADAR_AXES,
  alignSeries,
  buildPriceOption,
  buildRadarOption,
  buildScatterOption,
  normalizePrices,
  radarScore
} from "../assets/peer/charts.js";

/** 构造一只股票。 */
function stock(code, name, metrics, ranks) {
  return {
    code,
    name,
    industry: { boardCode: "1277", name: "白酒Ⅱ", parentName: "食品饮料", level: 2 },
    reportPeriod: "2026中报",
    quoteTime: "2026-10-26 15:00:00",
    metrics,
    ranks,
    sources: {},
    warnings: []
  };
}

/** 构造一份 payload。 */
function payload(stocks, industries) {
  return {
    asOf: "2026-10-27",
    metrics: [],
    stocks,
    industries: industries || [
      {
        boardCode: "1277", name: "白酒Ⅱ", parentName: "食品饮料",
        peerCount: 19, sampled: 19,
        medians: { peTtm: "25.11", pb: "2.32", profitGrowth: "12.00" },
        means: {}, members: []
      }
    ],
    primaryIndustryCode: "1277",
    warnings: [], sources: {}, disclaimer: "测试用"
  };
}

const A = stock(
  "600519", "贵州茅台",
  { peTtm: "20.72", pb: "6.72", roe: "16.75", netMargin: "50.75", grossMargin: "89.56",
    revenueGrowth: "1.30", profitGrowth: "-1.95", totalMarketCap: "16875.85" },
  {
    peTtm: { rank: 5, total: 14, percentile: "30.77" },
    pb: { rank: 18, total: 19, percentile: "94.44" },
    roe: { rank: 1, total: 19, percentile: "100.00" },
    netMargin: { rank: 1, total: 19, percentile: "100.00" },
    grossMargin: { rank: 1, total: 19, percentile: "100.00" },
    revenueGrowth: { rank: 4, total: 19, percentile: "83.33" },
    profitGrowth: { rank: 5, total: 19, percentile: "77.78" },
    totalMarketCap: { rank: 1, total: 19, percentile: "100.00" }
  }
);

const B = stock(
  "600809", "山西汾酒",
  { peTtm: "13.78", pb: "3.68", roe: "15.02", netMargin: "30.74", grossMargin: "75.40",
    revenueGrowth: "-12.18", profitGrowth: "8.00", totalMarketCap: "1402.71" },
  {
    peTtm: { rank: 1, total: 14, percentile: "0.00" },
    pb: { rank: 17, total: 19, percentile: "88.89" },
    roe: { rank: 2, total: 19, percentile: "94.44" },
    netMargin: { rank: 6, total: 19, percentile: "72.22" },
    grossMargin: { rank: 6, total: 19, percentile: "72.22" },
    revenueGrowth: { rank: 7, total: 19, percentile: "66.67" },
    profitGrowth: { rank: 8, total: 19, percentile: "61.11" },
    totalMarketCap: { rank: 3, total: 19, percentile: "88.89" }
  }
);

test("radarScore：估值维度要反过来（越便宜分越高）", () => {
  const axis = RADAR_AXES.find((a) => a.key === "valuation");
  assert.ok(axis);
  // 茅台 PE 分位 30.77 → 便宜度 69.23；PB 分位 94.44 → 5.56；均值 37.4
  const score = radarScore(A, axis);
  assert.equal(score, 37.4);
});

test("radarScore：盈利/成长/规模为分位均值", () => {
  const profit = RADAR_AXES.find((a) => a.key === "profit");
  assert.ok(profit);
  // (100 + 100 + 100) / 3
  assert.equal(radarScore(A, profit), 100);

  const growth = RADAR_AXES.find((a) => a.key === "growth");
  assert.ok(growth);
  // (83.33 + 77.78) / 2 = 80.555 → 80.6
  assert.equal(radarScore(A, growth), 80.6);

  const scale = RADAR_AXES.find((a) => a.key === "scale");
  assert.ok(scale);
  assert.equal(radarScore(A, scale), 100);
});

test("radarScore：缺排名时返回 null（而不是 0）", () => {
  const bare = stock("600000", "无排名", { peTtm: "10" }, {});
  const valuation = RADAR_AXES.find((a) => a.key === "valuation");
  assert.ok(valuation);
  assert.equal(radarScore(bare, valuation), null);
});

test("buildRadarOption：四条轴、每只股票一条数据、缺失补 0", () => {
  const bare = stock("600000", "无排名", { peTtm: "10" }, {});
  const option = buildRadarOption(payload([A, bare]));
  assert.equal(option.radar.indicator.length, 4);
  assert.deepEqual(
    option.radar.indicator.map((i) => i.name),
    ["估值（便宜）", "盈利能力", "成长性", "规模"]
  );
  const series = option.series[0];
  assert.equal(series.data.length, 2);
  assert.equal(series.data[0].name, "贵州茅台");
  assert.deepEqual(series.data[1].value, [0, 0, 0, 0]);
});

test("buildScatterOption：剔除亏损股（PE<=0 不画点）", () => {
  const loss = stock(
    "600003", "亏损股",
    { peTtm: "-5.00", profitGrowth: "10.00", totalMarketCap: "100" },
    {}
  );
  const option = buildScatterOption(payload([A, loss]));
  assert.equal(option.series[0].data.length, 1);
  assert.equal(option.series[1].data.length, 0);
  assert.deepEqual(option.series[0].data[0].value, [20.72, -1.95]);
});

test("buildScatterOption：单一行业画中位数十字线，跨行业不画", () => {
  const single = buildScatterOption(payload([A, B]));
  const medianSeries = single.series.find((s) => s.name === "行业中位数");
  assert.ok(medianSeries, "单行业应有人中位数线");
  assert.equal(medianSeries.markLine.data.length, 2);

  const multi = payload(
    [A, B],
    [
      { boardCode: "1277", name: "白酒Ⅱ", parentName: "食品饮料", peerCount: 19, sampled: 19,
        medians: { peTtm: "25.11" }, means: {}, members: [] },
      { boardCode: "475", name: "银行Ⅱ", parentName: "银行", peerCount: 42, sampled: 42,
        medians: { peTtm: "6.30" }, means: {}, members: [] }
    ]
  );
  assert.equal(
    buildScatterOption(multi).series.some((s) => s.name === "行业中位数"),
    false
  );
});

test("normalizePrices：首日=100，跳过缺失与非正数", () => {
  const out = normalizePrices([
    { date: "2026-01-02", price: null },
    { date: "2026-01-05", price: "10.00" },
    { date: "2026-01-06", price: "12.00" },
    { date: "2026-01-07", price: "0" },
    { date: "2026-01-08", price: "5.00" }
  ]);
  assert.deepEqual(out, [
    { date: "2026-01-05", value: 100 },
    { date: "2026-01-06", value: 120 },
    { date: "2026-01-08", value: 50 }
  ]);
});

test("normalizePrices：全空返回空数组", () => {
  assert.deepEqual(normalizePrices([{ date: "2026-01-02", price: null }]), []);
  assert.deepEqual(normalizePrices([]), []);
});

test("alignSeries：按日期并集对齐，缺失补 null", () => {
  const out = alignSeries([
    { name: "甲", series: [{ date: "2026-01-05", value: 100 }, { date: "2026-01-06", value: 101 }] },
    { name: "乙", series: [{ date: "2026-01-06", value: 100 }, { date: "2026-01-07", value: 99 }] }
  ]);
  assert.deepEqual(out.dates, ["2026-01-05", "2026-01-06", "2026-01-07"]);
  assert.deepEqual(out.series[0].data, [100, 101, null]);
  assert.deepEqual(out.series[1].data, [null, 100, 99]);
  assert.equal(out.series[0].connectNulls, true);
});

test("buildPriceOption：带基准 100 参考线与标题", () => {
  const option = buildPriceOption(
    [{ name: "贵州茅台", series: [{ date: "2026-01-05", value: 100 }, { date: "2026-01-06", value: 102 }] }],
    "近一年"
  );
  assert.match(option.title.text, /首日=100/);
  assert.match(option.title.text, /近一年/);
  const baseline = option.series.find((s) => s.name === "基准 100");
  assert.ok(baseline);
  assert.deepEqual(baseline.data, [100, 100]);
  assert.equal(baseline.silent, true);
});
