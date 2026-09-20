/* ===========================================================================
   单元测试 —— option 组装（每指标一轴 / 系列结构 / 图例 / tooltip 回调）
   作者: WorkBuddy   创建/创建时间: 2026-09-15（2026-09-16 改为每指标一根轴）
   依赖: node:test, node:assert, ../assets/chart/option.js

   覆盖点:
     - yAxis 恒为 3 根(每指标一根), 且**恰好一根可见**;
     - 三条折线各挂本指标的轴, 估值线跟激活指标同轴;
     - 估值线恒为 3 条且只属于当前指标;
     - 图例 6 项, 激活项标「当前 Y 轴」、参考项标「（参考）」;
     - tooltip 回调对空 / 非法入参不抛错。
   =========================================================================== */

import test from "node:test";
import assert from "node:assert/strict";

import "./helpers/load-decimal.js";
import { METRIC_AXIS_INDEX, METRIC_ORDER } from "../assets/chart/constants.js";
import { axisOfMetric, axesOf, assertAxisHidden, visibleAxisOf } from "./helpers/axis-access.js";
import { buildChartOption, describeChartState } from "../assets/chart/option.js";
import { validateChartPayload } from "../assets/chart/validate.js";
import { A_SHARE, LOSS_MAKING, NO_VALUATION } from "./helpers/fixtures.js";

/**
 * 取 option 里某个键。
 *
 * @param {Record<string, unknown>} option 配置
 * @param {string} key 键名
 * @returns {any} 值
 */
function at(option, key) {
  return option[key];
}

test("yAxis 恒为 3 根(每指标一根), 且恰好一根可见 —— 单刻度保证", () => {
  const payload = validateChartPayload(A_SHARE);
  for (const metric of METRIC_ORDER) {
    const option = buildChartOption(payload, metric);
    const axes = axesOf(option);
    assert.equal(axes.length, 3, "三个指标各一根轴");
    // 可见的那根必须是激活指标的轴
    assert.equal(visibleAxisOf(option), axisOfMetric(option, metric), metric + " 的轴才是可见轴");
    // 另外两根必须什么都不画
    for (const other of METRIC_ORDER) {
      if (other === metric) continue;
      assertAxisHidden(axisOfMetric(option, other), other + " 轴（" + metric + " 激活时）");
    }
  }
});

test("三条折线各挂本指标的轴, 估值线跟激活指标同轴", () => {
  const payload = validateChartPayload(A_SHARE);
  const option = buildChartOption(payload, "PE");
  const series = /** @type {Array<Record<string, unknown>>} */ (at(option, "series"));
  assert.equal(series.length, 6);
  const lines = series.slice(0, 3);
  assert.deepEqual(
    lines.map(function (s) { return s["yAxisIndex"]; }),
    METRIC_ORDER.map(function (m) { return METRIC_AXIS_INDEX[m]; }),
    "折线下标固定绑在指标上, 不随激活状态变化"
  );
  for (const band of series.slice(3)) {
    assert.equal(band["yAxisIndex"], METRIC_AXIS_INDEX["PE"], "估值线必须与激活折线同轴");
  }
  const lineNames = lines.map(function (s) { return s["name"]; });
  assert.deepEqual(lineNames, ["股价", "PE", "PB"]);
});

test("Y 轴名称与范围随激活指标切换(可见轴), 隐藏轴各按本指标区间缩放", () => {
  const payload = validateChartPayload(A_SHARE);
  const price = visibleAxisOf(buildChartOption(payload, "PRICE"));
  const pe = visibleAxisOf(buildChartOption(payload, "PE"));
  const pb = visibleAxisOf(buildChartOption(payload, "PB"));

  assert.equal(price["name"], "股价(CNY)");
  assert.equal(pe["name"], "PE(TTM，倍)");
  assert.equal(pb["name"], "PB(MRQ，倍)");

  assert.equal(price["min"], 1200);
  assert.equal(price["max"], 2000);
  assert.equal(price["interval"], 200);
  assert.equal(pe["min"], 17.5);
  assert.equal(pe["max"], 32.5);
  assert.equal(pe["interval"], 2.5);
  assert.notDeepEqual([price["min"], price["max"]], [pe["min"], pe["max"]]);

  // 无论哪个指标激活, 每根轴的范围都只由它自己的数值决定(下标固定, 不串味)。
  // 这里不写死隐藏轴的 min/max: 可见轴多了估值线参与范围推导, 隐藏轴只按折线算,
  // 两者的对齐结果本就不同。真正要守的是"包得住自己那条线"。
  const option = buildChartOption(payload, "PRICE");
  const peHidden = axisOfMetric(option, "PE");
  assert.ok(
    /** @type {number} */ (peHidden["min"]) <= 21.99 && /** @type {number} */ (peHidden["max"]) >= 22.51,
    "PE 的隐藏轴必须包住 PE 折线的 21.99 ~ 22.51"
  );
  const pbHidden = axisOfMetric(option, "PB");
  assert.ok(
    /** @type {number} */ (pbHidden["min"]) <= 8.0 && /** @type {number} */ (pbHidden["max"]) >= 8.19,
    "PB 的隐藏轴必须包住 PB 折线的 8.00 ~ 8.19"
  );
  // 量纲越小, 刻度越细 —— 否则 PB 那条线会被压成直线
  assert.ok(
    /** @type {number} */ (pbHidden["interval"]) < /** @type {number} */ (peHidden["interval"]),
    "PB 的刻度步长应小于 PE"
  );
});

test("轴刻度标签用 Decimal 定点格式化, 不暴露浮点误差", () => {
  const payload = validateChartPayload(A_SHARE);
  const pe = visibleAxisOf(buildChartOption(payload, "PE"));
  const axisLabel = /** @type {Record<string, unknown>} */ (pe["axisLabel"]);
  const format = /** @type {(v: number|string) => string} */ (axisLabel["formatter"]);
  assert.equal(format(19.999999999999996), "20.00");
  assert.equal(format(22.5), "22.50");
});

test("图例 6 项: 激活项标「当前 Y 轴」, 参考折线标「（参考）」", () => {
  const payload = validateChartPayload(A_SHARE);
  for (const metric of METRIC_ORDER) {
    const legend = /** @type {Record<string, unknown>} */ (at(buildChartOption(payload, metric), "legend"));
    const data = /** @type {string[]} */ (legend["data"]);
    assert.equal(data.length, 6);
    const format = /** @type {(name: string) => string} */ (legend["formatter"]);
    for (const other of METRIC_ORDER) {
      const label = other === "PRICE" ? "股价" : other;
      const expected = other === metric ? label + "（当前 Y 轴）" : label + "（参考）";
      assert.equal(format(label), expected);
    }
    // 估值线不属于任何折线, 不加后缀
    assert.equal(format("高估线 P80"), "高估线 P80");
  }
});

test("横轴是按日的类目轴", () => {
  const payload = validateChartPayload(A_SHARE);
  const xAxis = /** @type {Record<string, unknown>} */ (at(buildChartOption(payload, "PRICE"), "xAxis"));
  assert.equal(xAxis["type"], "category");
  assert.deepEqual(xAxis["data"], ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]);
});

test("tooltip 回调: 正常入参返回三值, 异常入参返回空串而不抛错", () => {
  const payload = validateChartPayload(A_SHARE);
  const tooltip = /** @type {Record<string, unknown>} */ (at(buildChartOption(payload, "PB"), "tooltip"));
  const format = /** @type {(params: unknown) => string} */ (tooltip["formatter"]);

  const html = format([{ dataIndex: 0 }]);
  assert.ok(html.includes("1685.01 CNY"));
  assert.ok(html.includes("22.31"));
  assert.ok(html.includes("8.12"));

  // ECharts 在边界情况下会给出空数组 / null 元素, 这里都不能把页面搞崩
  assert.equal(format([]), "");
  assert.equal(format(null), "");
  assert.equal(format([null]), "");
  assert.equal(format([{ dataIndex: -1 }]), "");
  assert.equal(format([{ dataIndex: 999 }]), "");
  assert.equal(format([{ dataIndex: "0" }]), "");
});

test("describeChartState: 正常样本下三条线三条估值线都有, 两条参考线有数据", () => {
  const payload = validateChartPayload(A_SHARE);
  const state = describeChartState(payload, "PRICE");
  assert.equal(state.lineCount, 3);
  assert.equal(state.bandCount, 3);
  assert.equal(state.referenceCount, 2, "PE 与 PB 都有数据, 图上真有两条参考折线");
  assert.equal(state.noData, false);
  assert.equal(state.noBand, false);
  assert.equal(state.hint, "当前指标：股价（CNY，前复权）");
});

test("describeChartState: 参考线条数只数真有数据的指标", () => {
  const loss = validateChartPayload(LOSS_MAKING);
  // 亏损股 PE 全是负值 -> 按缺失处理, PE 参考线画不出来, 因此只算 PB 一条
  assert.equal(describeChartState(loss, "PRICE").referenceCount, 1);
  // 切到 PE 时, 股价与 PB 都还是有数据的参考线
  assert.equal(describeChartState(loss, "PE").referenceCount, 2);

  const empty = validateChartPayload(NO_VALUATION);
  // PE / PB 整列缺失 -> 股价页面上没有任何参考折线, 角标也就不该去解释缩放
  assert.equal(describeChartState(empty, "PRICE").referenceCount, 0);
  assert.equal(describeChartState(empty, "PE").referenceCount, 1, "只剩股价这条参考线");
});

test("describeChartState: PE 全为负时同时报无数据与无估值线", () => {
  const payload = validateChartPayload(LOSS_MAKING);
  const state = describeChartState(payload, "PE");
  assert.equal(state.noData, true);
  assert.equal(state.noBand, true);
  assert.equal(state.bandCount, 0);
  assert.equal(state.visiblePointCount, 0);
  assert.equal(state.lineCount, 3, "折线仍然三条都在, 只是当前指标没有数据");
  assert.equal(state.bandSampleSize, 0);
});

test("describeChartState: 估值列整列缺失时只报无数据, 股价仍可用", () => {
  const payload = validateChartPayload(NO_VALUATION);
  const peState = describeChartState(payload, "PE");
  assert.equal(peState.noData, true);
  const priceState = describeChartState(payload, "PRICE");
  assert.equal(priceState.noData, false);
  assert.equal(priceState.visiblePointCount, 3);
  assert.equal(priceState.hint, "当前指标：股价（HKD，前复权）");
});
