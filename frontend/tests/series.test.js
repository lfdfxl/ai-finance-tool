/* ===========================================================================
   单元测试 —— 折线与估值线的 series 构造
   作者: WorkBuddy   创建/更新时间: 2026-09-15（2026-09-16 改为每指标一根轴）
   依赖: node:test, node:assert, ../assets/chart/series.js

   覆盖点(对应需求里的几条禁令):
     1. 三条折线永远全部绘制, 不允许隐藏;
     2. 未激活折线用灰色 + 低透明度, 激活折线用固定本色;
     3. 每条折线挂到**本指标**的轴上(下标固定), 估值线跟激活指标同轴;
     4. 估值线只有当前指标的三条, 不允许出现 9 条。
   =========================================================================== */

import test from "node:test";
import assert from "node:assert/strict";

import "./helpers/load-decimal.js";
import {
  BAND_KINDS,
  DIM_OPACITY,
  LINE_COLOR,
  METRIC_AXIS_INDEX,
  METRIC_ORDER
} from "../assets/chart/constants.js";
import {
  buildBandSeries,
  buildLegendData,
  buildLineSeries,
  makeLegendFormatter
} from "../assets/chart/series.js";
import { validateChartPayload } from "../assets/chart/validate.js";
import { A_SHARE, LOSS_MAKING } from "./helpers/fixtures.js";

/**
 * 取 series 上某个属性, 保持断言可读。
 *
 * @param {Record<string, unknown>} series 系列
 * @param {string} key 属性名
 * @returns {unknown} 属性值
 */
function prop(series, key) {
  return series[key];
}

/**
 * 取嵌套属性(如 lineStyle.color)。
 *
 * @param {Record<string, unknown>} series 系列
 * @param {string} outer 外层键
 * @param {string} inner 内层键
 * @returns {unknown} 属性值
 */
function nested(series, outer, inner) {
  const box = /** @type {Record<string, unknown>} */ (series[outer]);
  return box[inner];
}

test("折线恒为 3 条, 顺序固定, 各自挂到本指标的轴上(下标绑在指标上)", () => {
  const payload = validateChartPayload(A_SHARE);
  for (const metric of METRIC_ORDER) {
    const lines = buildLineSeries(payload.points, metric);
    assert.equal(lines.length, 3, "三条折线一条都不能少");
    assert.deepEqual(
      lines.map(function (s) { return prop(s, "name"); }),
      ["股价", "PE", "PB"]
    );
    lines.forEach(function (series, index) {
      const owner = METRIC_ORDER[index];
      assert.equal(
        prop(series, "yAxisIndex"),
        METRIC_AXIS_INDEX[owner],
        owner + " 折线必须挂在自己的轴上"
      );
      assert.equal(prop(series, "connectNulls"), false, "空点必须断线, 不能补零");
    });
    // 轴下标与激活指标无关: 同一根线在任意标签页下都挂同一根轴
    assert.deepEqual(
      lines.map(function (s) { return prop(s, "yAxisIndex"); }),
      METRIC_ORDER.map(function (m) { return METRIC_AXIS_INDEX[m]; })
    );
  }
});

test("激活折线用固定本色且不透明, 另外两条用灰色低透明度", () => {
  const payload = validateChartPayload(A_SHARE);
  for (const activeMetric of METRIC_ORDER) {
    const lines = buildLineSeries(payload.points, activeMetric);
    const byName = {
      股价: lines[0],
      PE: lines[1],
      PB: lines[2]
    };
    for (const name of ["股价", "PE", "PB"]) {
      const series = /** @type {Record<string, unknown>} */ (byName[name]);
      const metric = name === "股价" ? "PRICE" : name;
      const isActive = metric === activeMetric;
      const color = nested(series, "lineStyle", "color");
      const opacity = nested(series, "lineStyle", "opacity");
      if (isActive) {
        assert.equal(color, LINE_COLOR[metric], name + " 激活时应使用本色");
        assert.equal(opacity, 1);
      } else {
        assert.equal(color, LINE_COLOR[metric], name + " 未激活时仍用本色(便于区分)");
        assert.equal(opacity, DIM_OPACITY);
      }
    }
  }
});

test("未激活折线保留本色, 透明度落在 0.35 ~ 0.5 区间", () => {
  assert.ok(DIM_OPACITY >= 0.35 && DIM_OPACITY <= 0.5, "DIM_OPACITY=" + DIM_OPACITY);
});

test("未激活折线不会被隐藏: 数据完整保留", () => {
  const payload = validateChartPayload(A_SHARE);
  const lines = buildLineSeries(payload.points, "PRICE");
  for (const series of lines) {
    const data = /** @type {Array<number|null>} */ (prop(series, "data"));
    assert.equal(data.length, payload.points.length, "每条折线的点数都必须与横轴一致");
  }
  // PE 未激活, 但真实数值仍在
  const peData = /** @type {Array<number|null>} */ (prop(lines[1], "data"));
  assert.equal(peData[0], 22.31);
});

test("估值线只有当前指标的三条, 不会出现 9 条", () => {
  const payload = validateChartPayload(A_SHARE);
  const dates = payload.points.map(function (p) { return p.date; });
  const total = METRIC_ORDER.reduce(function (sum, metric) {
    return sum + buildBandSeries(dates, payload.bands, metric, payload.meta).length;
  }, 0);
  // 若把三个指标的估值线都画上就是 9 条 —— 这正是被禁止的
  assert.equal(total, 9, "（对照）三个指标各 3 条");
  const bands = buildBandSeries(dates, payload.bands, "PE", payload.meta);
  assert.equal(bands.length, 3, "每次只允许画 3 条");
  for (const series of bands) {
    assert.equal(
      prop(series, "yAxisIndex"),
      METRIC_AXIS_INDEX["PE"],
      "估值线必须与激活折线同坐标系(这里是 PE 那根轴)"
    );
    assert.equal(nested(series, "lineStyle", "type"), "dashed", "估值线必须是虚线");
  }
});

test("切换指标时估值线取的是该指标自己的分位数", () => {
  const payload = validateChartPayload(A_SHARE);
  const dates = payload.points.map(function (p) { return p.date; });
  const expect = { PRICE: 1900, PE: 29.9, PB: 9.5 };
  for (const metric of METRIC_ORDER) {
    const bands = buildBandSeries(dates, payload.bands, metric, payload.meta);
    const high = /** @type {Array<number|null>} */ (prop(bands[0], "data"));
    const low = /** @type {Array<number|null>} */ (prop(bands[2], "data"));
    assert.equal(high[0], expect[metric], metric + " 的高估线应取该指标 P80");
    assert.ok(low[0] !== null);
    assert.ok(/** @type {number} */ (low[0]) < /** @type {number} */ (high[0]));
  }
});

test("指标无有效估值线时用全 null 占位(不画线, 也不进图例)", () => {
  const payload = validateChartPayload(LOSS_MAKING);
  const dates = payload.points.map(function (p) { return p.date; });
  const bands = buildBandSeries(dates, payload.bands, "PE", payload.meta);
  assert.equal(bands.length, 3, "占位保持 3 条, 避免合并更新时重放入场动画");
  for (const series of bands) {
    const data = /** @type {Array<number|null>} */ (prop(series, "data"));
    assert.ok(data.every(function (v) { return v === null; }));
  }
  const legend = buildLegendData("PE", payload.meta, []);
  assert.deepEqual(legend, ["股价", "PE", "PB"], "无有效估值线时图例不应出现估值线项");
});

test("图例项: 正常情况为 3 条折线 + 3 条估值线", () => {
  const payload = validateChartPayload(A_SHARE);
  const legend = buildLegendData("PRICE", payload.meta, BAND_KINDS);
  assert.equal(legend.length, 6);
  assert.deepEqual(legend, ["股价", "PE", "PB", "高估线 P80", "中位线 P50", "低估线 P20"]);
});

test("图例文案: 激活项标「当前 Y 轴」, 另外两条参考折线标「（参考）」", () => {
  for (const activeMetric of METRIC_ORDER) {
    const format = makeLegendFormatter(activeMetric);
    const label = activeMetric === "PRICE" ? "股价" : activeMetric;
    assert.equal(format(label), label + "（当前 Y 轴）");
    for (const other of METRIC_ORDER) {
      if (other === activeMetric) continue;
      const otherLabel = other === "PRICE" ? "股价" : other;
      assert.equal(format(otherLabel), otherLabel + "（参考）", "参考折线必须标明量纲不同");
    }
    // 估值线不是折线, 不加任何后缀
    assert.equal(format("高估线 P80"), "高估线 P80");
  }
});

test("系列 id 稳定 —— 合并更新时 ECharts 不会把折线当成新系列", () => {
  const payload = validateChartPayload(A_SHARE);
  const dates = payload.points.map(function (p) { return p.date; });
  const before = buildLineSeries(payload.points, "PRICE").map(function (s) { return s["id"]; });
  const after = buildLineSeries(payload.points, "PE").map(function (s) { return s["id"]; });
  assert.deepEqual(after, before);
  const bandIds = buildBandSeries(dates, payload.bands, "PE", payload.meta).map(function (s) { return s["id"]; });
  assert.deepEqual(bandIds, ["band-high", "band-avg", "band-low"]);
});

test("股价 tab 有 PE Band 曲线时按曲线绘制, 财报台阶逐点不同", () => {
  // 曲线长度必须与 points 等长, 否则 validate 会判结构不符并降级
  const pad = function (head) {
    const out = new Array(A_SHARE.points.length).fill(null);
    head.forEach(function (v, i) { out[i] = v; });
    return out;
  };
  const payload = validateChartPayload(Object.assign({}, A_SHARE, {
    priceBands: {
      high: pad(["60.00", "72.00"]),
      avg: pad(["50.00", "60.00"]),
      low: pad(["40.00", "48.00"]),
      peMultiples: { high: "9.07", avg: "8.51", low: "7.56" }
    }
  }));
  const dates = payload.points.map(function (p) { return p.date; });
  const bands = buildBandSeries(dates, payload.bands, "PRICE", payload.meta, payload.priceBands);

  const high = /** @type {Array<number|null>} */ (prop(bands[0], "data"));
  assert.equal(high[0], 60, "曲线必须逐点取自后端, 不是常数");
  assert.equal(high[1], 72);
  assert.equal(prop(bands[0], "connectNulls"), false, "曲线缺口必须断开, 不能连成直线误导读数");
  assert.equal(prop(bands[0], "name"), "PE Band 上轨 P80");

  // PE / PB tab 不受曲线影响, 仍是水平分位线
  const peBands = buildBandSeries(dates, payload.bands, "PE", payload.meta, payload.priceBands);
  const peHigh = /** @type {Array<number|null>} */ (prop(peBands[0], "data"));
  assert.ok(peHigh.every(function (v) { return v === peHigh[0]; }), "PE 的估值线必须是水平线");
  assert.equal(prop(peBands[0], "name"), "高估线 P80");
});

test("曲线缺失时股价 tab 降级为水平分位线, 图例也跟着改回分位线", () => {
  const payload = validateChartPayload(A_SHARE);
  const dates = payload.points.map(function (p) { return p.date; });
  const bands = buildBandSeries(dates, payload.bands, "PRICE", payload.meta, null);
  assert.equal(prop(bands[0], "name"), "高估线 P80");
  assert.equal(prop(bands[0], "connectNulls"), true);
  const legend = buildLegendData("PRICE", payload.meta, BAND_KINDS, null);
  assert.deepEqual(legend, ["股价", "PE", "PB", "高估线 P80", "中位线 P50", "低估线 P20"]);
});
