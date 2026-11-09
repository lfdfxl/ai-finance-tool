/* 基金对比前端纯函数单测。 */

import test from "node:test";
import assert from "node:assert/strict";

import { corrTable } from "../assets/fund/compare/view.js";
import { buildCompareOption } from "../assets/fund/compare/option.js";
import { validateComparePayload, ComparePayloadError } from "../assets/fund/compare/validate.js";

function payload(overrides = {}) {
  return {
    meta: {
      start: "2023-11-09", end: "2026-11-06", requestedStart: "2023-11-09",
      commonDays: 727, navField: "adjusted_nav", benchmark: "HS300",
      riskFreeRate: "0.015", warnings: [], normalization: "0% 起点"
    },
    series: [
      {
        code: "110022", name: "易方达消费行业股票", category: "股票型",
        color: "#2563eb", isBenchmark: false,
        points: [{ date: "2023-11-09", value: "0.00" }, { date: "2026-11-06", value: "-18.41" }]
      },
      {
        code: "012708", name: "东方红中证红利低波动指数A", category: "指数型-股票",
        color: "#e0962f", isBenchmark: false,
        points: [{ date: "2023-11-09", value: "0.00" }, { date: "2026-11-06", value: "37.69" }]
      },
      {
        code: "__benchmark__", name: "沪深300", category: "宽基基准",
        color: "#9aa6b5", isBenchmark: true,
        points: [{ date: "2023-11-09", value: "0.00" }, { date: "2026-11-06", value: "12.22" }]
      }
    ],
    metrics: [
      {
        code: "110022", name: "易方达消费行业股票", totalReturn: "-18.41",
        annualized: "-6.57", maxDrawdown: "34.07", volatility: "17.55",
        sharpe: "-0.460", positiveDays: "48.20",
        stage: { "1m": "7.72", "3m": "2.85", "6m": "-2.91", "1y": "-15.73", "3y": null }
      },
      {
        code: "012708", name: "东方红中证红利低波动指数A", totalReturn: "37.69",
        annualized: "11.27", maxDrawdown: "12.27", volatility: "13.30",
        sharpe: "0.735", positiveDays: "53.10",
        stage: { "1m": "2.55", "3m": "5.74", "6m": "3.76", "1y": "1.20", "3y": null }
      }
    ],
    correlation: {
      "110022": ["1.0000", "0.5785"],
      "012708": ["0.5785", "1.0000"]
    },
    disclaimer: "历史业绩不代表未来，不构成投资建议",
    ...overrides
  };
}

test("validateComparePayload 收窄曲线、指标与相关性", () => {
  const p = validateComparePayload(payload());
  assert.equal(p.series.length, 3);
  assert.equal(p.series[2].isBenchmark, true);
  assert.equal(p.series[0].points[1].value, "-18.41");
  assert.equal(p.metrics[0].stage["3y"], null, "区间不足 3 年时为 null 而不是 0");
  assert.equal(p.correlation["110022"][1], "0.5785");
  assert.equal(p.meta.commonDays, 727);
});

test("validateComparePayload 拒绝缺少 series/metrics 的响应", () => {
  assert.throws(() => validateComparePayload(null), ComparePayloadError);
  assert.throws(() => validateComparePayload(payload({ series: null })), ComparePayloadError);
  assert.throws(() => validateComparePayload(payload({ metrics: undefined })), ComparePayloadError);
});

test("validateComparePayload 容忍缺失的可选字段", () => {
  const p = validateComparePayload(payload({ correlation: null, disclaimer: 42 }));
  assert.deepEqual(p.correlation, {});
  assert.equal(p.disclaimer, "");
  assert.deepEqual(p.meta.warnings, []);
});

test("走势图用 time 轴，基准为灰色虚线，并画出 0% 基准线", () => {
  const opt = buildCompareOption(validateComparePayload(payload()));
  assert.equal(opt.xAxis.type, "time");
  assert.equal(opt.series.length, 3);
  const benchmark = opt.series[2];
  assert.equal(benchmark.lineStyle.type, "dashed");
  assert.equal(benchmark.lineStyle.color, "#9aa6b5");
  assert.equal(opt.series[0].lineStyle.color, "#2563eb");
  assert.equal(opt.series[0].markLine.data[0].yAxis, 0);
  assert.equal(opt.series[0].data[1][1], -18.41);
});

test("数值必须是数字或 null，不能被当成 0", () => {
  const p = validateComparePayload(payload());
  p.series[0].points[0].value = "not-a-number";
  const opt = buildCompareOption(p);
  assert.equal(opt.series[0].data[0][1], null, "非法数值应断线而不是画成 0");
});

test("相关性矩阵表格把系数和高度相关提示都渲染出来", () => {
  const p = validateComparePayload(payload({
    correlation: { "110022": ["1.0000", "0.9041"], "012708": ["0.9041", "1.0000"] }
  }));
  const html = corrTable(p);
  assert.match(html, /日收益率相关性/);
  assert.match(html, /0\.9041/);
  assert.match(html, /is-up/, "≥0.8 应标红提示重复配置");
  assert.match(html, /易方达消费行业股票/);
  assert.match(html, /<table/);
});

test("相关性为 null 时显示占位符而不是崩溃或补 0", () => {
  const p = validateComparePayload(payload({
    correlation: { "110022": ["1.0000", null], "012708": [null, "1.0000"] }
  }));
  const html = corrTable(p);
  assert.match(html, /—/);
  assert.doesNotMatch(html, /undefined|NaN/);
});
