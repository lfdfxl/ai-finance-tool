/* 财报视图纯函数单测：图表 option 与指标表。 */

import test from "node:test";
import assert from "node:assert/strict";

import { buildFinanceOption, financeTable } from "../assets/finance.js";

const PERIODS = [
  { reportDate: "2025-09-30", reportName: "2025三季报", noticeDate: "2025-10-30" },
  { reportDate: "2025-12-31", reportName: "2025年报", noticeDate: "2026-03-28" },
  { reportDate: "2026-03-31", reportName: "2026一季报", noticeDate: "2026-04-25" },
  { reportDate: "2026-09-30", reportName: "2026三季报", noticeDate: "2026-10-31" }
];

function chart(kind, bars, lines) {
  return { key: "k", title: "标题", kind, note: "", bars, lines };
}

function series(key, label, unit, values) {
  return { key, label, unit, unitLabel: unit === "yuan" ? "亿元" : "%", values };
}

test("line 形态：双轴只留一条，全部是折线", () => {
  const c = chart("line", [], [
    series("XSMLL", "销售毛利率", "pct", ["89.5", "90.1", "91.2", "89.6"]),
    series("ROEJQ", "加权 ROE", "pct", ["24.5", "30.1", "8.2", "24.47"])
  ]);
  const opt = buildFinanceOption(c, PERIODS);
  assert.equal(opt.series.length, 2);
  assert.ok(opt.series.every((s) => s.type === "line"));
  assert.ok(opt.series.every((s) => s.yAxisIndex === 0));
  assert.equal(opt.yAxis.length, 1);
  assert.deepEqual(opt.xAxis.data, ["2025三季报", "2025年报", "2026一季报", "2026三季报"]);
});

test("bar_line 形态：柱走左轴（亿元），线走右轴（%）", () => {
  const c = chart("bar_line",
    [series("TOTALOPERATEREVE", "营业总收入", "yuan", ["1332.84", "922.78", "547.03", "1332.84"])],
    [series("TOTALOPERATEREVETZ", "营收同比", "pct", ["1.82", "2.10", "-0.5", "1.82"])]);
  const opt = buildFinanceOption(c, PERIODS);
  assert.equal(opt.yAxis.length, 2);
  assert.equal(opt.series[0].type, "bar");
  assert.equal(opt.series[0].yAxisIndex, 0);
  assert.equal(opt.series[1].type, "line");
  assert.equal(opt.series[1].yAxisIndex, 1);
  assert.equal(opt.yAxis[0].name, "亿元");
  assert.equal(opt.yAxis[1].name, "%");
});

test("缺失值必须是 null，不能被画成 0", () => {
  const c = chart("bar", [series("JZB", "净资本", "yuan", ["1896.13", null, "2010.00"])], []);
  const opt = buildFinanceOption(c, PERIODS.slice(0, 3));
  assert.equal(opt.series[0].data[0], 1896.13);
  assert.equal(opt.series[0].data[1], null, "null 应保持 null（断柱），不能变 0");
  assert.equal(opt.series[0].data[2], 2010);
});

test("指标表按报告期从新到旧排列，缺失显示 —", () => {
  const payload = {
    meta: { code: "600519", name: "贵州茅台", market: "A_SHARE", orgType: "通用", template: "COMMON",
      templateLabel: "通用工商企业", focus: "", periods: 3, latestReport: "2026三季报",
      latestNoticeDate: "2026-10-31", source: "eastmoney:F10", updatedAt: "2026-11-15T10:00:00",
      fromCache: false, warnings: [] },
    periods: PERIODS.slice(0, 3),
    charts: [],
    metrics: [
      series("TOTALOPERATEREVE", "营业总收入", "yuan", ["922.78", "547.03", "1332.84"]),
      series("XSMLL", "销售毛利率", "pct", ["90.1", null, "89.58"])
    ],
    disclaimer: "不构成投资建议"
  };
  const html = financeTable(payload);
  assert.match(html, /2025年报/);
  assert.match(html, /1332\.84/);
  assert.match(html, /—/);
  assert.match(html, /\(亿元\)/);
  // 三列报告期 + 一列指标名；最新一期排在最左（表格倒序，图表仍升序）
  assert.equal((html.match(/<th>/g) || []).length, 4);
  const heads = [...html.matchAll(/<th>(.*?)<\/th>/g)].map((m) => m[1]);
  assert.deepEqual(heads, ["指标", "2026一季报", "2025年报", "2025三季报"]);
  assert.ok(html.indexOf("1332.84") < html.indexOf("922.78"), "最新一期数值应在旧数据之前");
  assert.match(html, /is-up/, "正数应标红（涨红跌绿）");
});

test("报告期超过 8 期时 x 轴标签旋转，避免重叠", () => {
  const many = Array.from({ length: 12 }, (_, i) => ({
    reportDate: `20${20 + Math.floor(i / 4)}-0${(i % 4) * 3 + 3}-30`,
    reportName: `第${i + 1}期`,
    noticeDate: null
  }));
  const c = chart("line", [], [series("ROEJQ", "ROE", "pct", many.map(() => "10.00"))]);
  const opt = buildFinanceOption(c, many);
  assert.equal(opt.xAxis.axisLabel.rotate, 45);
});
