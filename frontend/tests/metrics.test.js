/* ===========================================================================
   单元测试 —— 指标描述与展示规则
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: node:test, node:assert, ../assets/chart/metrics.js

   覆盖点: 小数位随币种、PE/PB 无单位、角标与轴名文案、非正 PE 视为缺失、
           缺失值一律「—」而不是 0。
   =========================================================================== */

import test from "node:test";
import assert from "node:assert/strict";

import "./helpers/load-decimal.js";
import { TEXT } from "../assets/chart/constants.js";
import {
  bandLegendName,
  curveHasValues,
  bandStat,
  displayValue,
  formatMetricValue,
  metricAxisName,
  metricDecimals,
  metricHintText,
  metricTooltipLabel,
  metricUnitSuffix,
  percentileLabel
} from "../assets/chart/metrics.js";

/** A 股渲染上下文。 */
const CTX_CNY = {
  currency: "CNY",
  adjustLabel: "前复权",
  peDefinition: "TTM",
  pbDefinition: "MRQ"
};

/** 港股渲染上下文。 */
const CTX_HKD = {
  currency: "HKD",
  adjustLabel: "后复权",
  peDefinition: "TTM",
  pbDefinition: "MRQ"
};

test("小数位: 股价随币种(A股 2 位 / 港股 3 位), PE 与 PB 固定 2 位", () => {
  assert.equal(metricDecimals("PRICE", CTX_CNY), 2);
  assert.equal(metricDecimals("PRICE", CTX_HKD), 3);
  assert.equal(metricDecimals("PE", CTX_CNY), 2);
  assert.equal(metricDecimals("PB", CTX_HKD), 2);
});

test("单位: 只有股价带币种, PE/PB 是倍数因此无单位", () => {
  assert.equal(metricUnitSuffix("PRICE", CTX_CNY), " CNY");
  assert.equal(metricUnitSuffix("PRICE", CTX_HKD), " HKD");
  assert.equal(metricUnitSuffix("PE", CTX_CNY), "");
  assert.equal(metricUnitSuffix("PB", CTX_CNY), "");
});

test("Y 轴名称随激活指标切换", () => {
  assert.equal(metricAxisName("PRICE", CTX_CNY), "股价(CNY)");
  assert.equal(metricAxisName("PRICE", CTX_HKD), "股价(HKD)");
  assert.equal(metricAxisName("PE", CTX_CNY), "PE(TTM，倍)");
  assert.equal(metricAxisName("PB", CTX_CNY), "PB(MRQ，倍)");
});

test("角标文案与需求示例一致", () => {
  assert.equal(metricHintText("PRICE", CTX_CNY), "当前指标：股价（CNY，前复权）");
  assert.equal(metricHintText("PRICE", CTX_HKD), "当前指标：股价（HKD，后复权）");
  assert.equal(metricHintText("PE", CTX_CNY), "当前指标：PE（TTM）");
  assert.equal(metricHintText("PB", CTX_CNY), "当前指标：PB（MRQ）");
});

test("tooltip 标签带上口径", () => {
  assert.equal(metricTooltipLabel("PRICE", CTX_CNY), "股价");
  assert.equal(metricTooltipLabel("PE", CTX_CNY), "PE(TTM)");
  assert.equal(metricTooltipLabel("PB", CTX_CNY), "PB(MRQ)");
});

test("非正 PE 视为缺失(需求: 为负显示「—」)", () => {
  assert.equal(displayValue("PE", "22.31") !== null, true);
  assert.equal(displayValue("PE", "0"), null);
  assert.equal(displayValue("PE", "0.00"), null);
  assert.equal(displayValue("PE", "-8.40"), null);
});

test("PB 为负是真实信息, 照常展示(不受非正 PE 规则影响)", () => {
  const value = displayValue("PB", "-1.20");
  assert.ok(value !== null);
  assert.equal(value.toString(), "-1.2");
});

test("缺失值一律显示「—」, 不显示 0", () => {
  assert.equal(formatMetricValue("PRICE", null, CTX_CNY), TEXT.missing);
  assert.equal(formatMetricValue("PE", null, CTX_CNY), TEXT.missing);
  assert.equal(formatMetricValue("PB", "", CTX_CNY), TEXT.missing);
  assert.equal(formatMetricValue("PE", "-3.20", CTX_CNY), TEXT.missing);
  for (const metric of ["PRICE", "PE", "PB"]) {
    assert.notEqual(formatMetricValue(metric, null, CTX_CNY), "0");
  }
});

test("格式化: 股价带币种, PE/PB 不带单位", () => {
  assert.equal(formatMetricValue("PRICE", "1685.01", CTX_CNY), "1685.01 CNY");
  assert.equal(formatMetricValue("PRICE", "301.4", CTX_HKD), "301.400 HKD");
  assert.equal(formatMetricValue("PE", "22.315", CTX_CNY), "22.32");
  assert.equal(formatMetricValue("PB", "8.1", CTX_CNY), "8.10");
});

test("估值线图例名用 meta 里的分位数值", () => {
  const meta = { highPercentile: "0.8", lowPercentile: "0.2" };
  assert.equal(bandLegendName("high", meta), "高估线 P80");
  assert.equal(bandLegendName("avg", meta), "中位线 P50");
  assert.equal(bandLegendName("low", meta), "低估线 P20");
});

test("股价 tab 画 PE Band 曲线时用轨道命名, 不叫分位线", () => {
  const meta = { highPercentile: "0.8", lowPercentile: "0.2" };
  assert.equal(bandLegendName("high", meta, true), "PE Band 上轨 P80");
  assert.equal(bandLegendName("avg", meta, true), "PE Band 中轨 P50");
  assert.equal(bandLegendName("low", meta, true), "PE Band 下轨 P20");
  // 没有曲线时必须退回水平分位线命名, 不能名不副实
  assert.equal(bandLegendName("high", meta, false), "高估线 P80");
});

test("曲线有效性: 全为 null 的轨道不算有数据", () => {
  const curve = {
    high: [null, "10.00", null],
    avg: [null, null, null],
    low: ["8.00", null, null]
  };
  assert.equal(curveHasValues(curve, "high"), true);
  assert.equal(curveHasValues(curve, "avg"), false);
  assert.equal(curveHasValues(curve, "low"), true);
  assert.equal(curveHasValues(null, "high"), false);
});

test("分位数值用 Decimal 计算, 缺省时回退到 80/50/20", () => {
  assert.equal(percentileLabel({ highPercentile: "0.9", lowPercentile: "0.1" }, "high"), "90");
  assert.equal(percentileLabel({ highPercentile: "0.9", lowPercentile: "0.1" }, "low"), "10");
  assert.equal(percentileLabel({}, "high"), "80");
  assert.equal(percentileLabel({}, "low"), "20");
  assert.equal(percentileLabel({}, "avg"), "50");
});

test("NORMAL 口径不报分位点, 图例改报均值与 σ 倍数", () => {
  const meta = { bandMethod: "NORMAL", highPercentile: "0.8", lowPercentile: "0.2" };
  assert.equal(bandLegendName("high", meta), "均值 +1.5σ");
  assert.equal(bandLegendName("avg", meta), "均值");
  assert.equal(bandLegendName("low", meta), "均值 -1.5σ");
});

test("bandStat 只接受字符串, 缺失或空串一律返回 null", () => {
  const bands = {
    pe: { current: "12.34", currentPercentile: "0.63", zScore: "-0.42" },
    pb: { current: null, currentPercentile: "", zScore: undefined }
  };
  assert.equal(bandStat(bands, "PE", "current"), "12.34");
  assert.equal(bandStat(bands, "PE", "currentPercentile"), "0.63");
  assert.equal(bandStat(bands, "PB", "current"), null);
  assert.equal(bandStat(bands, "PB", "currentPercentile"), null);
  assert.equal(bandStat(bands, "PB", "zScore"), null);
});
