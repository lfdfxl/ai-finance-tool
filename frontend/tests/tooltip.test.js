/* ===========================================================================
   单元测试 —— tooltip 内容
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: node:test, node:assert, ../assets/chart/tooltip.js

   覆盖点: 无论激活哪个指标都恒显三值; 空值与负 PE 显示「—」; 股价带币种;
           估值线行只属于当前指标。
   =========================================================================== */

import test from "node:test";
import assert from "node:assert/strict";

import "./helpers/load-decimal.js";
import { METRIC_ORDER, TEXT } from "../assets/chart/constants.js";
import { buildBandRows, buildPointRows, buildTooltipHtml } from "../assets/chart/tooltip.js";
import { validateChartPayload } from "../assets/chart/validate.js";
import { A_SHARE, LOSS_MAKING, NO_VALUATION } from "./helpers/fixtures.js";

const CTX = {
  currency: "CNY",
  adjustLabel: "前复权",
  peDefinition: "TTM",
  pbDefinition: "MRQ"
};

/**
 * 把行数组转成 label -> value 便于断言。
 *
 * @param {Array<{label: string, value: string}>} rows 行
 * @returns {Record<string, string>} 映射
 */
function toMap(rows) {
  /** @type {Record<string, string>} */
  const out = {};
  for (const row of rows) out[row.label] = row.value;
  return out;
}

test("tooltip 恒显股价 / PE / PB 三值", () => {
  const payload = validateChartPayload(A_SHARE);
  const point = payload.points[0];
  const rows = buildPointRows(point, CTX);
  assert.equal(rows.length, 4, "日期 + 三个指标");
  const map = toMap(rows);
  assert.equal(map["日期"], "2024-01-02");
  assert.equal(map["股价"], "1685.01 CNY");
  assert.equal(map["PE(TTM)"], "22.31");
  assert.equal(map["PB(MRQ)"], "8.12");
});

test("缺失值显示「—」而不是 0", () => {
  const payload = validateChartPayload(A_SHARE);
  const last = payload.points[3]; // pe / pb 为 null
  const map = toMap(buildPointRows(last, CTX));
  assert.equal(map["PE(TTM)"], TEXT.missing);
  assert.equal(map["PB(MRQ)"], TEXT.missing);
  assert.equal(map["股价"], "1650.00 CNY", "缺失的是 PE/PB, 股价照常显示");
  assert.notEqual(map["PE(TTM)"], "0");
});

test("负 PE 显示「—」, 但同一行的股价与 PB 正常", () => {
  const payload = validateChartPayload(LOSS_MAKING);
  const map = toMap(buildPointRows(payload.points[0], CTX));
  assert.equal(map["PE(TTM)"], TEXT.missing);
  assert.equal(map["股价"], "12.30 CNY");
  assert.equal(map["PB(MRQ)"], "1.20");
});

test("指标整列缺失时依然给出行, 值为「—」", () => {
  const payload = validateChartPayload(NO_VALUATION);
  const rows = buildPointRows(payload.points[0], { ...CTX, currency: "HKD" });
  assert.equal(rows.length, 4);
  const map = toMap(rows);
  assert.equal(map["PE(TTM)"], TEXT.missing);
  assert.equal(map["PB(MRQ)"], TEXT.missing);
  assert.equal(map["股价"], "6.120 HKD");
});

test("估值线行只取当前指标, 且三条齐全", () => {
  const payload = validateChartPayload(A_SHARE);
  const price = buildBandRows(payload.bands, "PRICE", payload.meta, CTX);
  assert.equal(price.length, 3);
  assert.deepEqual(
    price.map(function (r) { return r.label; }),
    ["高估线 P80", "平均线 P50", "低估线 P20"]
  );
  assert.equal(price[0].value, "1900.00");
  assert.equal(price[2].value, "1400.00");

  const pe = buildBandRows(payload.bands, "PE", payload.meta, CTX);
  assert.equal(pe[0].value, "29.90", "切到 PE 后应取 PE 的高估线");
});

test("无有效估值线时不产生估值线行", () => {
  const payload = validateChartPayload(LOSS_MAKING);
  assert.deepEqual(buildBandRows(payload.bands, "PE", payload.meta, CTX), []);
});

test("HTML 同时包含三个指标与日期, 与激活指标无关", () => {
  const payload = validateChartPayload(A_SHARE);
  for (const activeMetric of METRIC_ORDER) {
    const html = buildTooltipHtml({
      point: payload.points[0],
      bands: payload.bands,
      meta: payload.meta,
      activeMetric: activeMetric,
      ctx: CTX
    });
    assert.ok(html.includes("2024-01-02"));
    assert.ok(html.includes("股价"));
    assert.ok(html.includes("PE(TTM)"));
    assert.ok(html.includes("PB(MRQ)"));
    assert.ok(html.includes("1685.01 CNY"));
    assert.ok(html.includes("22.31"));
    assert.ok(html.includes("8.12"));
  }
});

test("HTML 对服务端文本做转义", () => {
  const payload = validateChartPayload(A_SHARE);
  const evil = { ...payload.points[0], date: "2024-01-02<img src=x onerror=alert(1)>" };
  const html = buildTooltipHtml({
    point: evil,
    bands: payload.bands,
    meta: payload.meta,
    activeMetric: "PRICE",
    ctx: CTX
  });
  assert.ok(!html.includes("<img"), "未转义的内容会破坏提示框结构");
  assert.ok(html.includes("&lt;img"));
});
