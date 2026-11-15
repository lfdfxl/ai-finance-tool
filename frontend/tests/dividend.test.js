/* 股息率视图纯函数单测。 */

import test from "node:test";
import assert from "node:assert/strict";

import { buildMainOption, buildSpreadOption } from "../assets/dividend.js";

function line(key, label, pairs) {
  return {
    key, label, unit: "%",
    points: pairs.map(([d, v]) => ({ date: d, value: v }))
  };
}

function payload() {
  return {
    meta: { code: "600000", name: "浦发银行", tenor: "10Y", tenorLabel: "10年期国债", warnings: [] },
    price: line("price", "收盘价", [["2026-11-13", "10.50"], ["2026-11-14", "10.62"]]),
    dividendYield: line("dividendYield", "股息率", [["2026-11-13", "5.2100"], ["2026-11-14", "5.1500"]]),
    rates: [
      line("2Y", "2年期国债", [["2026-11-13", "1.2319"], ["2026-11-14", "1.2300"]]),
      line("10Y", "10年期国债", [["2026-11-13", "1.6123"], ["2026-11-14", "1.6100"]]),
      line("ON", "隔夜 SHIBOR", [["2026-11-13", "1.2970"], ["2026-11-14", "1.3000"]])
    ],
    spread: line("spread", "股息率 − 10年期国债", [["2026-11-13", "3.5977"], ["2026-11-14", "3.5400"]]),
    snapshot: {
      dividendYield: "5.1500", treasury: "1.6100", spread: "3.5400",
      spreadPercentile: "82.50", shiborOn: "1.3000", shibor1W: "1.3810"
    },
    summary: {},
    disclaimer: "不构成投资建议"
  };
}

test("主图三条线：股息率与国债走左轴，股价走右轴", () => {
  const opt = buildMainOption(payload(), "10Y");
  assert.equal(opt.series.length, 3);
  assert.equal(opt.series[0].name, "股息率");
  assert.equal(opt.series[0].yAxisIndex, 0);
  assert.equal(opt.series[1].name, "10年期国债");
  assert.equal(opt.series[1].yAxisIndex, 0);
  assert.equal(opt.series[2].name, "股价");
  assert.equal(opt.series[2].yAxisIndex, 1);
  assert.equal(opt.yAxis.length, 2);
  assert.equal(opt.xAxis.type, "time");
});

test("切换到 2 年期时国债线跟着换", () => {
  const opt = buildMainOption(payload(), "2Y");
  assert.equal(opt.series[1].name, "2年期国债");
  assert.equal(opt.series[1].data[0][1], 1.2319);
});

test("缺失利率时只画两条线，不崩", () => {
  const opt = buildMainOption(payload(), "30Y");
  assert.equal(opt.series.length, 2, "没有 30Y 数据时不画国债线");
});

test("利差图带 0 基准线，正负一目了然", () => {
  const opt = buildSpreadOption(payload());
  assert.equal(opt.series.length, 1);
  assert.equal(opt.series[0].markLine.data[0].yAxis, 0);
  assert.equal(opt.series[0].data[0][1], 3.5977);
});

test("null 值保持 null，不被画成 0", () => {
  const p = payload();
  p.dividendYield = line("dividendYield", "股息率", [["2026-11-13", null], ["2026-11-14", "5.15"]]);
  const opt = buildMainOption(p, "10Y");
  assert.equal(opt.series[0].data[0][1], null);
  assert.equal(opt.series[0].data[1][1], 5.15);
});
