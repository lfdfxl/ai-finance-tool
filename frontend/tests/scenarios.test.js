/* ===========================================================================
   场景测试 —— 需求逐条验收
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: node:test, node:assert, ../assets/chart/*

   这里按需求里的「边界与异常」「切换行为」逐条写用例, 每条对应一个真实
   用户操作路径。断言尽量落在可观察结果上(轴范围、系列条数、提示文案、
   tooltip 内容), 而不是内部实现细节。
   =========================================================================== */

import test from "node:test";
import assert from "node:assert/strict";

import "./helpers/load-decimal.js";
import { DEFAULT_METRIC, METRIC_AXIS_INDEX, METRIC_ORDER } from "../assets/chart/constants.js";
import { axisOfMetric, axesOf, assertAxisHidden, visibleAxisOf } from "./helpers/axis-access.js";
import { buildChartOption, describeChartState } from "../assets/chart/option.js";
import { buildPointRows, buildTooltipHtml } from "../assets/chart/tooltip.js";
import { validateChartPayload } from "../assets/chart/validate.js";
import {
  A_SHARE,
  HK,
  LOSS_MAKING,
  LOW_PRICE_HIGH_PE,
  NO_VALUATION,
  copy
} from "./helpers/fixtures.js";

/**
 * 取 option 的某个键。
 *
 * @param {Record<string, unknown>} option 配置
 * @param {string} key 键名
 * @returns {any} 值
 */
function at(option, key) {
  return option[key];
}

/**
 * 模拟 app.js 的渲染入口: 校验 -> 组装 option -> 取状态。
 *
 * @param {object} fixture 响应样本
 * @param {"PRICE"|"PE"|"PB"} metric 激活指标
 * @returns {{option: Record<string, unknown>, state: object}} 渲染结果
 */
function render(fixture, metric) {
  const payload = validateChartPayload(fixture);
  return { option: buildChartOption(payload, metric), state: describeChartState(payload, metric) };
}

test("场景1 切换指标标签: 可见轴 / 轴名 / 估值线一起切, 折线数量不变", () => {
  for (const metric of METRIC_ORDER) {
    const { option, state } = render(A_SHARE, metric);
    const series = at(option, "series");
    // 每图三根轴, 但只有激活指标那根可见 —— 图上永远只有一套刻度
    assert.equal(axesOf(option).length, 3);
    assert.equal(visibleAxisOf(option), axisOfMetric(option, metric));
    for (const other of METRIC_ORDER) {
      if (other !== metric) assertAxisHidden(axisOfMetric(option, other), other + " 轴");
    }
    assert.equal(series.length, 6, "3 条折线 + 3 条估值线");
    assert.equal(state.bandCount, 3);
    assert.equal(state.lineCount, 3);
    assert.equal(state.noData, false);
    assert.equal(state.noBand, false);
  }
  // 三个指标给出的轴范围互不相同
  const mins = METRIC_ORDER.map(function (metric) {
    return visibleAxisOf(render(A_SHARE, metric).option)["min"];
  });
  assert.equal(new Set(mins).size, 3);
});

test("场景1c 三条折线都能落在自己那根轴的范围内(量纲差两个数量级也看得见)", () => {
  // 这是本期需求的核心: 参考折线不能再整条跑出可视区。
  const { option } = render(A_SHARE, "PRICE");
  const series = /** @type {Array<Record<string, any>>} */ (at(option, "series"));
  const lines = series.slice(0, 3);
  for (const line of lines) {
    const axis = axisOfMetric(option, /** @type {"PRICE"} */ (line["id"].slice(5)));
    const values = /** @type {Array<number|null>} */ (line["data"]).filter(function (v) {
      return v !== null;
    });
    assert.ok(values.length > 0, line["id"] + " 不该整条为空");
    const low = /** @type {number} */ (axis["min"]);
    const high = /** @type {number} */ (axis["max"]);
    for (const value of values) {
      assert.ok(
        value >= low && value <= high,
        line["id"] + " 的 " + value + " 落在轴范围 " + low + "~" + high + " 内"
      );
    }
  }
});

test("场景1b 切换指标只重绘, 不触发重新请求(估值带随首次响应一次下发)", () => {
  // 三个指标都能用同一份 payload 渲染出完整的估值线, 说明无需二次请求
  const payload = validateChartPayload(A_SHARE);
  for (const metric of METRIC_ORDER) {
    const state = describeChartState(payload, metric);
    assert.equal(state.bandCount, 3, metric + " 的估值线应当已包含在首次响应里");
  }
});

test("场景2 切换股票: 默认激活回到「股价」, 且轴范围按新标的重算", () => {
  assert.equal(DEFAULT_METRIC, "PRICE", "默认激活指标必须是股价");
  const first = render(A_SHARE, "PE");        // 用户先把指标切到 PE
  assert.equal(first.state.hint, "当前指标：PE（TTM）");

  // 切换到另一只股票(低价高 PE) -> app.js 会重置为默认指标
  const second = render(LOW_PRICE_HIGH_PE, DEFAULT_METRIC);
  const yAxis = visibleAxisOf(second.option);
  assert.equal(second.state.hint, "当前指标：股价（CNY，前复权）");
  assert.equal(yAxis["name"], "股价(CNY)");
  assert.equal(yAxis["max"], 4.25, "轴范围按新标的的股价重算");
});

test("场景3 切换复权方式: 角标带上新的复权口径, 指标重置为股价", () => {
  const raw = copy(A_SHARE);
  raw.meta.adjustLabel = "后复权";
  const { state, option } = render(raw, DEFAULT_METRIC);
  assert.equal(state.hint, "当前指标：股价（CNY，后复权）");
  // 后复权价格量级不同时轴范围应随之变化
  const yAxis = visibleAxisOf(option);
  assert.equal(yAxis["name"], "股价(CNY)");
});

test("场景4 切换时间范围: 范围重算, 指标重置为股价", () => {
  const short = copy(A_SHARE);
  short.points = short.points.slice(0, 2);   // 只留前两天
  short.bands = {
    price: { high: "1705.00", avg: "1692.00", low: "1680.00", sampleSize: 2, filteredOut: 0 },
    pe: { high: "22.60", avg: "22.41", low: "22.25", sampleSize: 2, filteredOut: 0 },
    pb: { high: "8.22", avg: "8.15", low: "8.10", sampleSize: 2, filteredOut: 0 }
  };
  const full = render(A_SHARE, DEFAULT_METRIC);
  const partial = render(short, DEFAULT_METRIC);
  const fullAxis = visibleAxisOf(full.option);
  const partialAxis = visibleAxisOf(partial.option);
  assert.notDeepEqual([fullAxis["min"], fullAxis["max"]], [partialAxis["min"], partialAxis["max"]]);
  assert.equal(partial.state.pointCount, 2);
  assert.equal(partial.state.hint, "当前指标：股价（CNY，前复权）");
});

test("场景5 当前指标无数据: 可见轴保留占位, 另外两条折线仍可悬停读取", () => {
  const payload = validateChartPayload(NO_VALUATION);
  const { option, state } = render(NO_VALUATION, "PE");
  const yAxis = visibleAxisOf(option);
  assert.equal(state.noData, true, "应给出「该指标暂无数据」");
  assert.equal(state.bandCount, 0);
  assert.equal(yAxis["min"], 0, "Y 轴保留占位");
  assert.equal(yAxis["max"], 1);
  assert.equal(at(option, "series").length, 6, "其他折线仍在图上");
  // 股价这条参考线有数据, 因此角标要说明它按自身区间缩放
  assert.equal(state.referenceCount, 1);

  // 悬停仍然读得到真实数值(股价)
  const rows = buildPointRows(payload.points[0], {
    currency: "HKD",
    adjustLabel: "前复权",
    peDefinition: "TTM",
    pbDefinition: "MRQ"
  });
  const stockRow = rows.find(function (r) { return r.label === "股价"; });
  assert.ok(stockRow);
  assert.equal(stockRow.value, "6.120 HKD");
  const peRow = rows.find(function (r) { return r.label === "PE(TTM)"; });
  assert.ok(peRow);
  assert.equal(peRow.value, "—");
});

test("场景6 亏损股(PE 全为负): 无数据 + 无有效估值线, tooltip 显示「—」", () => {
  const payload = validateChartPayload(LOSS_MAKING);
  const { option, state } = render(LOSS_MAKING, "PE");
  assert.equal(state.noData, true);
  assert.equal(state.noBand, true, "应给出「该指标无有效估值线」");
  assert.equal(state.bandSampleSize, 0);

  const series = /** @type {Array<Record<string, unknown>>} */ (at(option, "series"));
  const bandData = /** @type {Array<Array<number|null>>} */ (
    series.slice(3).map(function (s) { return s["data"]; })
  );
  for (const data of bandData) {
    assert.ok(data.every(function (v) { return v === null; }), "估值线不计算: 全部为空");
  }

  const html = buildTooltipHtml({
    point: payload.points[0],
    bands: payload.bands,
    meta: payload.meta,
    activeMetric: "PE",
    ctx: { currency: "CNY", adjustLabel: "前复权", peDefinition: "TTM", pbDefinition: "MRQ" }
  });
  assert.ok(html.includes("—"));
  assert.ok(!html.includes("-8.40"), "负 PE 不应按原值展示");
  assert.ok(html.includes("1.20"), "PB 是真实信息, 照常展示");
});

test("场景6b 亏损股的股价与 PB 指标不受影响", () => {
  const priceState = describeChartState(validateChartPayload(LOSS_MAKING), "PRICE");
  assert.equal(priceState.noData, false);
  assert.equal(priceState.bandCount, 3);
  const pbState = describeChartState(validateChartPayload(LOSS_MAKING), "PB");
  assert.equal(pbState.noData, false);
});

test("场景7 跨市场: 港股用 HKD 与 3 位小数, A 股用 CNY 与 2 位", () => {
  const cn = render(A_SHARE, "PRICE");
  const hk = render(HK, "PRICE");

  const cnAxis = visibleAxisOf(cn.option);
  const hkAxis = visibleAxisOf(hk.option);
  assert.equal(cnAxis["name"], "股价(CNY)");
  assert.equal(hkAxis["name"], "股价(HKD)");
  assert.equal(cn.state.hint, "当前指标：股价（CNY，前复权）");
  assert.equal(hk.state.hint, "当前指标：股价（HKD，前复权）");

  const ctxHk = { currency: "HKD", adjustLabel: "前复权", peDefinition: "TTM", pbDefinition: "MRQ" };
  const hkPayload = validateChartPayload(HK);
  assert.equal(buildPointRows(hkPayload.points[0], ctxHk)[1].value, "301.400 HKD");
});

test("边界 参考折线量纲不同: 可见轴不受影响, 参考线按自己的轴完整显示", () => {
  const payload = validateChartPayload(LOW_PRICE_HIGH_PE);
  const { option } = render(LOW_PRICE_HIGH_PE, "PRICE");
  const yAxis = visibleAxisOf(option);
  const series = /** @type {Array<Record<string, any>>} */ (at(option, "series"));

  // 可见轴仍是股价量级, PE 的 45.2 远在其上 —— 需求明确: 轴以当前标签页为主
  assert.ok(/** @type {number} */ (yAxis["max"]) < 45.2);
  // 但 PE 折线的数据没有被改写成 null, 也没有被裁掉
  const peData = /** @type {Array<number|null>} */ (series[1]["data"]);
  assert.deepEqual(peData, [45.2, 46.1, 44.8]);
  // 关键: PE 有自己那根隐藏轴, 44.8 ~ 46.1 全在范围内 -> 这条参考线在图上真的可见
  const peAxis = axisOfMetric(option, "PE");
  assert.ok(/** @type {number} */ (peAxis["min"]) <= 44.8);
  assert.ok(/** @type {number} */ (peAxis["max"]) >= 46.1);
  assert.equal(series[1]["yAxisIndex"], METRIC_AXIS_INDEX.PE, "PE 折线挂 PE 自己的轴");
  // 悬停仍能读出真实 PE
  const rows = buildPointRows(payload.points[1], {
    currency: "CNY",
    adjustLabel: "前复权",
    peDefinition: "TTM",
    pbDefinition: "MRQ"
  });
  const peRow = rows.find(function (r) { return r.label === "PE(TTM)"; });
  assert.ok(peRow);
  assert.equal(peRow.value, "46.10");
});

test("边界 空点断线而不是补零", () => {
  const payload = validateChartPayload(A_SHARE);
  const { option } = render(A_SHARE, "PE");
  const series = /** @type {Array<Record<string, unknown>>} */ (at(option, "series"));
  const peData = /** @type {Array<number|null>} */ (series[1]["data"]);
  assert.deepEqual(peData, [22.31, 22.51, 21.99, null], "第 4 天 PE 缺失应为 null 而不是 0");
});

test("边界 轴范围只由当前指标决定, 不受另一指标的极端值影响", () => {
  const payload = validateChartPayload(NO_VALUATION);
  const priceState = describeChartState(payload, "PRICE");
  const peState = describeChartState(payload, "PE");
  assert.equal(priceState.visiblePointCount, 3);
  assert.equal(peState.visiblePointCount, 0);
  assert.equal(peState.bandSampleSize, 0);

  const priceAxis = visibleAxisOf(render(NO_VALUATION, "PRICE").option);
  assert.equal(priceAxis["min"], 5);
  assert.equal(priceAxis["max"], 8);
  assert.equal(priceAxis["interval"], 0.5);
});
