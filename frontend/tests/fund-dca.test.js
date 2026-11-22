/* 模拟定投前端纯函数单测。 */

import test from "node:test";
import assert from "node:assert/strict";

import {
  DIVIDEND_MODES, FREQUENCIES, LUMP_SUM, MAX_PLANS, PALETTE, QUICK_YEARS,
  STRATEGIES, perYearOf, quickRange
} from "../assets/fund/dca/constants.js";
import { buildBarOption, buildCurveOption } from "../assets/fund/dca/option.js";
import { validateDcaPayload, DcaPayloadError } from "../assets/fund/dca/validate.js";

function payload(overrides = {}) {
  const base = {
    fund: { code: "110022", name: "测试基金", category: "股票型" },
    meta: {
      start: "2021-01-01", end: "2026-11-08", tradeDays: 1400,
      navField: "adjusted_nav", navSource: "tiantianfund:pingzhongdata",
      indexSource: "eastmoney:index-kline", indexCodes: ["HS300"],
      scheduleRule: "非交易日顺延", rateRule: "60%~210%", warnings: []
    },
    plans: [
      {
        id: "daily", label: "每日 · 定额", frequency: "DAILY", strategy: "FIXED",
        invested: "190600.00", finalValue: "163679.01", profit: "-26920.99",
        returnRate: "-14.12", annualized: "-3.90", maxDrawdown: "31.20",
        contributions: 1906, avgAmount: "100.00", minAmount: "100.00", maxAmount: "100.00",
        curve: [
          { date: "2021-01-04", invested: "100", value: "100" },
          { date: "2026-11-06", invested: "190600", value: "163679.01" }
        ],
        warnings: []
      },
      {
        id: "smart", label: "每月5号 · 慧定投", frequency: "MONTHLY", strategy: "MA_INDEX",
        invested: "230800.00", finalValue: "199300.05", profit: "-31499.95",
        returnRate: "-13.65", annualized: "-3.92", maxDrawdown: "30.10",
        contributions: 95, avgAmount: "2429.47", minAmount: "1200.00", maxAmount: "4000.00",
        curve: [
          { date: "2021-01-05", invested: "1600", value: "1600" },
          { date: "2026-11-06", invested: "230800", value: "199300.05" }
        ],
        warnings: []
      }
    ],
    robust: {
      daily: { windows: 12, avgReturnRate: "-14.82", bestRate: "-8.76", worstRate: "-19.96", winRateVsFixed: null },
      smart: { windows: 12, avgReturnRate: "-14.56", bestRate: "-7.10", worstRate: "-19.30", winRateVsFixed: "66.67" }
    },
    benchmark: {
      annualRate: "0.015", invested: "190600.00", finalValue: "195213.75",
      profit: "4613.75", returnRate: "2.42", note: "按固定年化复利假设计算"
    },
    assetState: {
      latestNav: "1.5388", currentDrawdown: "0.30", aboveMa250: "3.87",
      return1y: "1.90", return3y: "32.95", volatility1y: "11.67",
      trendLike: true, hint: "趋势型资产的价格位置不能当估值"
    },
    comparison: { bestPlanId: "smart", note: "本区间内收益率最高的是…", disclaimer: "不构成投资建议" },
    disclaimer: "历史回测不构成投资建议"
  };
  return { ...base, ...overrides };
}

test("年度预算折算与新增对比维度", () => {
  assert.equal(FREQUENCIES.length, 4);
  assert.equal(perYearOf("DAILY"), 244);
  assert.equal(perYearOf("MONTHLY"), 12);
  assert.equal(MAX_PLANS, 8);
  assert.equal(LUMP_SUM.value, "LUMP_SUM");
  assert.ok(STRATEGIES.some((s) => s.value === "DRAWDOWN"), "应提供回撤加仓策略");
  assert.deepEqual(DIVIDEND_MODES.map((m) => m.value), ["REINVEST", "CASH"]);
});

test("快捷年限 1~6 年按当天日期倒推，不用固定天数估算", () => {
  assert.deepEqual(QUICK_YEARS, [1, 2, 3, 4, 5, 6]);
  const now = new Date(2026, 10, 22); // 2026-11-22（本地日历）
  assert.deepEqual(quickRange(1, now), { start: "2025-11-22", end: "2026-11-22" });
  assert.deepEqual(quickRange(5, now), { start: "2021-11-22", end: "2026-11-22" });
  assert.deepEqual(quickRange(6, now), { start: "2020-11-22", end: "2026-11-22" });
  // 闰日倒推到非闰年要钳到 2 月 28 日，不能溢到 3 月
  assert.deepEqual(quickRange(1, new Date(2024, 1, 29)),
    { start: "2023-02-28", end: "2024-02-29" });
});

test("validateDcaPayload 收窄方案与稳健性字段", () => {
  const p = validateDcaPayload(payload());
  assert.equal(p.plans.length, 2);
  assert.equal(p.plans[0].returnRate, "-14.12");
  assert.equal(p.robust.smart.winRateVsFixed, "66.67");
  assert.equal(p.robust.daily.winRateVsFixed, null, "定额基准方案不适用胜率");
  assert.equal(p.comparison.bestPlanId, "smart");
});

test("validateDcaPayload 解析资产状态与机会成本基准", () => {
  const p = validateDcaPayload(payload());
  assert.equal(p.plans[0].dividendCash, "0", "缺失分红现金字段时给默认 0");
  assert.equal(p.benchmark.returnRate, "2.42");
  assert.equal(p.benchmark.annualRate, "0.015");
  assert.equal(p.assetState.trendLike, true);
  assert.equal(p.assetState.aboveMa250, "3.87");
  assert.match(p.assetState.hint, /估值/);
});

test("缺少状态量时返回 null，前端不显示空卡", () => {
  const p = validateDcaPayload(payload({ benchmark: null, assetState: null }));
  assert.equal(p.benchmark, null);
  assert.equal(p.assetState, null);
});

test("validateDcaPayload 拒绝 number 型金额与缺失 plans", () => {
  const bad = payload();
  bad.plans[0].invested = 190600;
  assert.throws(() => validateDcaPayload(bad), DcaPayloadError);
  assert.throws(() => validateDcaPayload(payload({ plans: null })), DcaPayloadError);
});

test("市值曲线用 time 轴，并额外画出累计投入基准线", () => {
  const p = validateDcaPayload(payload());
  const opt = buildCurveOption(p);
  assert.equal(opt.xAxis.type, "time");
  assert.equal(opt.series.length, p.plans.length + 1);
  assert.equal(opt.series.at(-1).name, "累计投入（基准）");
  assert.equal(opt.series[0].data[0][0], "2021-01-04");
});

test("柱状图两系列用不同色系：总收益红/绿，年化橙，图例色与主色一致", () => {
  const p = validateDcaPayload(payload());
  const opt = buildBarOption(p);
  assert.equal(opt.series.length, 2);
  // 总收益率：负收益绿色
  assert.equal(opt.series[0].data[0].itemStyle.color, "#12813f");
  assert.equal(opt.series[0].data[0].value, -14.12);
  // 年化 XIRR：橙色系，且必须与总收益那根区分开
  const annualColor = opt.series[1].data[0].itemStyle.color;
  assert.ok(["#e0962f", "#b8791f"].includes(annualColor));
  assert.notEqual(annualColor, opt.series[0].data[0].itemStyle.color);
  // legend 取 series 级 itemStyle.color，不能再是默认调色板的蓝/绿
  assert.equal(opt.series[0].itemStyle.color, "#c0392b");
  assert.equal(opt.series[1].itemStyle.color, "#e0962f");

  const positive = payload({
    plans: [{ ...payload().plans[0], returnRate: "8.20", profit: "1200.00", annualized: "5.20" }],
    robust: {}, comparison: { bestPlanId: null, note: "", disclaimer: "" }
  });
  const opt2 = buildBarOption(validateDcaPayload(positive));
  assert.equal(opt2.series[0].data[0].itemStyle.color, "#c0392b");
  assert.equal(opt2.series[1].data[0].itemStyle.color, "#e0962f");
});

test("柱状图 X 轴方案名与左侧折线同色，rich 语法字符被转义", () => {
  const p = validateDcaPayload(payload());
  const curve = buildCurveOption(p);
  const bar = buildBarOption(p);
  const rich = /** @type {Record<string, {color: string}>} */ (bar.xAxis.axisLabel.rich);
  assert.deepEqual(Object.values(rich).map((s) => s.color), [PALETTE[0], PALETTE[1]]);
  assert.equal(curve.series[0].lineStyle.color, PALETTE[0]);
  assert.equal(curve.series[1].lineStyle.color, PALETTE[1]);
  const fmt = /** @type {(v: string, i: number) => string} */ (bar.xAxis.axisLabel.formatter);
  assert.equal(fmt("每日 · 定额", 0), "{plan0|每日 · 定额}");
  assert.equal(fmt("每月5号 · 慧定投", 1), "{plan1|每月5号 · 慧定投}");
  assert.equal(fmt("A|B{C}", 0), "{plan0|A｜B｛C｝}");
  assert.equal(fmt("每月5号 · 回撤加仓（不假设均值回归）", 0), "{plan0|每月5号 · 回撤加仓…}");
  assert.ok(!("overflow" in bar.xAxis.axisLabel), "不能让 ECharts 在 rich 标记上做 truncate");
});

test("年化缺失时柱子为灰色占位，不被当成零收益", () => {
  const p = payload();
  p.plans[0].annualized = null;
  const validated = validateDcaPayload(p);
  const opt = buildBarOption(validated);
  assert.equal(opt.series[1].data[0].value, null);
  assert.equal(opt.series[1].data[0].itemStyle.color, "#c9d2dd");
});
