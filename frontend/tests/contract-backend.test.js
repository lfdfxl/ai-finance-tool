/* ===========================================================================
   跨栈契约测试 —— 用后端真实响应驱动前端渲染管线
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: node:test, node:assert, ../assets/chart/*, ./fixtures/backend-chart-response.json

   为什么需要这一层:
     其余测试用的都是**手写样本**, 只能证明「前端对自己的假数据自洽」。
     本测试吃的是后端 FastAPI 序列化出来的**真实响应**(见 fixtures/ 下同名 JSON),
     因此能同时守住两件事:
       1. 契约没走样 —— 后端字段名/类型/字符串精度一旦变动, 这里立刻失败;
       2. 真实数值下的多轴行为 —— 真实样本的股价 ~1700、PE ~12、PB ~1.2
          恰好是量纲差异最大的情形: 本期要守住的是"三条折线各自按自身区间显示,
          而可见轴只有一根(激活指标那根)"。

   样本如何重新生成(后端已修复或契约变更后应重跑一次):
     cd ai-finance-tool/backend
     python .tmp/dump_chart.py .tmp/chart-response.json     # 强制 sample 数据源, 离线可跑
     # 再把 .tmp/chart-response.json 覆盖到 frontend/tests/fixtures/
   该脚本走的是 app.main:app 的 TestClient, 与真实 HTTP 请求同一条代码路径。
   =========================================================================== */

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import "./helpers/load-decimal.js";
import {
  DIM_OPACITY,
  LINE_COLOR,
  METRIC_AXIS_INDEX,
  METRIC_ORDER
} from "../assets/chart/constants.js";
import { axisOfMetric, axesOf, assertAxisHidden, visibleAxisOf } from "./helpers/axis-access.js";
import { buildChartOption, describeChartState } from "../assets/chart/option.js";
import { validateChartPayload } from "../assets/chart/validate.js";

const FIXTURE_URL = new URL("./fixtures/backend-chart-response.json", import.meta.url);
const RAW = JSON.parse(readFileSync(FIXTURE_URL, "utf8"));

/** 样本里包含的市场/代码组合。 */
const CASES = Object.keys(RAW);

/**
 * 取某组合的已校验响应(data 段)。
 *
 * @param {string} key "A_SHARE/600519" 这样的键
 * @returns {import("../assets/chart/types.js").ChartPayload} 已校验响应
 */
function payloadOf(key) {
  const entry = RAW[key];
  assert.equal(entry.status, 200, key + " 的 HTTP 状态应为 200");
  // 后端统一信封: { code, message, data }
  assert.equal(entry.body.code, "OK", key + " 的响应 code 应为 OK");
  return validateChartPayload(entry.body.data);
}

/**
 * 取某指标下的 option。
 *
 * @param {string} key 组合键
 * @param {"PRICE"|"PE"|"PB"} metric 指标
 * @returns {Record<string, any>} ECharts option
 */
function optionOf(key, metric) {
  return /** @type {Record<string, any>} */ (buildChartOption(payloadOf(key), metric));
}

test("真实响应能通过前端契约校验(两个市场)", () => {
  assert.deepEqual(CASES, ["A_SHARE/600519", "HK/00700"]);
  for (const key of CASES) {
    const payload = payloadOf(key);
    assert.ok(payload.points.length > 0, key + " 应有数据点");
    assert.ok(["A_SHARE", "HK"].includes(payload.stock.market));
    assert.match(payload.stock.currency, /^[A-Z]{3}$/);
    assert.equal(payload.meta.adjustLabel.length > 0, true);
  }
});

test("真实响应: 三根轴(每指标一根), 任一时刻只有激活指标那根可见", () => {
  for (const key of CASES) {
    for (const metric of METRIC_ORDER) {
      const option = optionOf(key, metric);
      assert.equal(axesOf(option).length, 3, "三个指标各一根轴");
      const visible = visibleAxisOf(option);
      assert.equal(visible, axisOfMetric(option, metric), "可见轴必须是激活指标的轴");
      assert.equal(Number.isFinite(visible.min), true);
      assert.equal(Number.isFinite(visible.max), true);
      assert.ok(visible.max > visible.min, "轴上界必须大于下界");
      for (const other of METRIC_ORDER) {
        if (other === metric) continue;
        const hidden = axisOfMetric(option, other);
        assertAxisHidden(hidden, key + " 的 " + other + " 轴");
        assert.ok(Number.isFinite(hidden.min) && Number.isFinite(hidden.max));
        assert.ok(hidden.max > hidden.min, other + " 的隐藏轴也要有有效范围");
      }
    }
  }
});

test("真实响应: 三条折线全部绘制且各挂本指标的轴, 没有任何一条被隐藏", () => {
  for (const key of CASES) {
    for (const metric of METRIC_ORDER) {
      const option = optionOf(key, metric);
      const lines = option.series.filter(
        /** @param {any} s */ (s) => typeof s.id === "string" && s.id.startsWith("line-")
      );
      assert.equal(lines.length, 3, "折线必须恰好 3 条");
      assert.deepEqual(
        lines.map(/** @param {any} s */ (s) => s.id),
        METRIC_ORDER.map((m) => "line-" + m),
        "折线顺序固定为 股价 / PE / PB"
      );
      const pointCount = payloadOf(key).points.length;
      for (const line of lines) {
        assert.notEqual(line.show, false, line.id + " 不允许被隐藏");
        const owner = /** @type {"PRICE"|"PE"|"PB"} */ (line.id.slice(5));
        assert.equal(
          line.yAxisIndex,
          METRIC_AXIS_INDEX[owner],
          line.id + " 必须挂在自己的轴上"
        );
        assert.equal(line.data.length, pointCount, line.id + " 的数据长度应与数据点一致");
        assert.ok(
          line.data.some((/** @type {number|null} */ v) => v !== null),
          line.id + " 不应整条为空"
        );
      }
    }
  }
});

test("真实响应: 量纲差两个数量级的参考折线, 值全落在自己轴的范围里", () => {
  // 真实样本 600519: 股价 ~1700、PE ~12、PB ~1.2。
  // 这是本期需求的核心验收 —— 参考线必须真的画得出来, 而不是被裁到可视区之外。
  for (const key of CASES) {
    for (const metric of METRIC_ORDER) {
      const option = optionOf(key, metric);
      const lines = option.series.filter(
        /** @param {any} s */ (s) => typeof s.id === "string" && s.id.startsWith("line-")
      );
      for (const line of lines) {
        const owner = /** @type {"PRICE"|"PE"|"PB"} */ (line.id.slice(5));
        const axis = axisOfMetric(option, owner);
        const values = line.data.filter((/** @type {number|null} */ v) => v !== null);
        for (const value of values) {
          assert.ok(
            value >= axis.min && value <= axis.max,
            key + " " + line.id + " 的点 " + value + " 超出自身轴范围 " + axis.min + "~" + axis.max
          );
        }
      }
    }
  }
});

test("真实响应: 激活折线用本色, 另外两条为灰色低透明度参考线", () => {
  for (const key of CASES) {
    for (const metric of METRIC_ORDER) {
      const lines = optionOf(key, metric).series.filter(
        /** @param {any} s */ (s) => typeof s.id === "string" && s.id.startsWith("line-")
      );
      const active = lines.find(/** @param {any} s */ (s) => s.id === "line-" + metric);
      assert.ok(active, "应存在激活折线");
      assert.equal(active.lineStyle.color, LINE_COLOR[metric], "激活折线应使用指标固定色");
      assert.equal(active.lineStyle.opacity, 1);

      const others = lines.filter(/** @param {any} s */ (s) => s.id !== "line-" + metric);
      assert.equal(others.length, 2);
      for (const other of others) {
        const otherMetric = other.id.replace("line-", "");
        assert.equal(
          other.lineStyle.color, LINE_COLOR[otherMetric],
          other.id + " 应保留本色(仅压透明度, 便于区分三条线)"
        );
        assert.equal(other.lineStyle.opacity, DIM_OPACITY, other.id + " 应降低透明度");
        assert.ok(
          DIM_OPACITY >= 0.35 && DIM_OPACITY <= 0.5,
          "透明度应落在 0.35 ~ 0.5"
        );
      }
    }
  }
});

test("真实响应: 估值线只属于当前激活指标, 不会同时出现九条", () => {
  for (const key of CASES) {
    for (const metric of METRIC_ORDER) {
      const option = optionOf(key, metric);
      const bands = option.series.filter(
        /** @param {any} s */ (s) => typeof s.id === "string" && s.id.startsWith("band-")
      );
      assert.equal(bands.length, 3, "估值线恰好 3 条");
      for (const band of bands) {
        assert.equal(
          band.yAxisIndex,
          METRIC_AXIS_INDEX[metric],
          band.id + " 必须与激活折线同轴(" + metric + " 那根)"
        );
        const value = band.data[0];
        const expected = payloadOf(key).bands[metricFieldKey(metric)][band.id.slice(5)];
        // 估值线取值来自当前指标: 与响应里该指标的对应分位数一致
        const expectedNumber = expected === null ? null : Number(expected);
        assert.equal(value, expectedNumber, band.id + " 的取值应来自 " + metric + " 的分位数");
        assert.equal(band.data.length, option.xAxis.data.length);
      }
    }
  }
});

/**
 * 指标 -> 响应里 bands 的键名。
 *
 * @param {"PRICE"|"PE"|"PB"} metric 指标
 * @returns {string} price / pe / pb
 */
function metricFieldKey(metric) {
  return { PRICE: "price", PE: "pe", PB: "pb" }[metric];
}

test("真实响应: 可见轴范围跟着激活指标走, 三个量纲互不干扰", () => {
  for (const key of CASES) {
    const price = visibleAxisOf(optionOf(key, "PRICE"));
    const pe = visibleAxisOf(optionOf(key, "PE"));
    const pb = visibleAxisOf(optionOf(key, "PB"));
    // 真实样本: 股价上千、PE 十几、PB 个位数 —— 股价轴整体抬在高位,
    // PE / PB 的量级则依次递减。
    assert.ok(price.min > pe.max, "股价轴整体应高于 PE 轴");
    assert.ok(price.min > pb.max, "股价轴整体应高于 PB 轴");
    // 轴的「刻度密度」必须随量纲变: 股价按十元级走, PE 按元级, PB 按角分
    assert.ok(price.interval > pe.interval, "股价刻度步长应大于 PE");
    assert.ok(pe.interval > pb.interval, "PE 刻度步长应大于 PB");
    assert.equal(new Set([price.interval, pe.interval, pb.interval]).size, 3, "三个步长应互不相同");
    // 轴上界恒大于下界, 且都落在步长的整数倍上(对齐后才不会出现脏刻度)
    for (const axis of [price, pe, pb]) {
      assert.ok(axis.max > axis.min);
      assert.ok(Math.abs(axis.min / axis.interval - Math.round(axis.min / axis.interval)) < 1e-9);
      assert.ok(Math.abs(axis.max / axis.interval - Math.round(axis.max / axis.interval)) < 1e-9);
    }
  }
});

test("真实响应: 非激活指标的数据仍是真实值, 且由自己的隐藏轴承载", () => {
  const key = "A_SHARE/600519";
  const payload = payloadOf(key);
  const option = optionOf(key, "PRICE");
  const priceAxis = visibleAxisOf(option);

  const peLine = option.series.find(/** @param {any} s */ (s) => s.id === "line-PE");
  const peValues = peLine.data.filter((/** @type {number|null} */ v) => v !== null);
  assert.ok(peValues.length > 0);

  // PE 全部落在股价轴下界之外: 可见轴只对当前指标负责, 需求明确这一点
  const peMax = Math.max(...peValues);
  assert.ok(peMax < priceAxis.min, "PE 应整体低于股价轴下界(可见轴不迁就它)");
  // 与响应原始字符串逐个比对: 说明刻意没有因超出范围而改数据
  const rawPe = payload.points
    .map((p) => p.pe)
    .filter((v) => v !== null)
    .map((v) => Number(v));
  assert.deepEqual(peValues, rawPe, "折线数据必须原样保留, 不做缩放改写");
  // 但它有自己那根隐藏轴, 因此这条参考线在图上确实画得出来
  const peAxis = axisOfMetric(option, "PE");
  assert.ok(peAxis.max >= peMax, "PE 的隐藏轴必须覆盖 PE 的极大值");
  assert.ok(peAxis.min <= Math.min(...peValues), "PE 的隐藏轴必须覆盖 PE 的极小值");
});

test("真实响应: tooltip 恒显日期 + 股价 / PE / PB 三值", () => {
  const key = "HK/00700";
  for (const metric of METRIC_ORDER) {
    const option = optionOf(key, metric);
    const html = option.tooltip.formatter([{ dataIndex: 3 }]);
    assert.equal(typeof html, "string");
    assert.ok(html.length > 0, "tooltip 不应为空");
    assert.ok(html.includes("股价"), "无论激活哪个指标都要显示股价");
    assert.ok(html.includes("PE"), "无论激活哪个指标都要显示 PE");
    assert.ok(html.includes("PB"), "无论激活哪个指标都要显示 PB");
    // 港股价格带 HKD 后缀
    assert.ok(html.includes("HKD"), "港股股价应带 HKD 币种");
    const point = payloadOf(key).points[3];
    assert.ok(html.includes(point.date), "应显示该点日期");
  }
});

test("真实响应: 角标文案随激活指标变化, 且估值线齐备时不报空态", () => {
  for (const key of CASES) {
    const payload = payloadOf(key);
    const states = METRIC_ORDER.map((m) => describeChartState(payload, m));
    for (const state of states) {
      assert.equal(state.lineCount, 3);
      assert.equal(state.pointCount, payload.points.length);
      assert.equal(state.noData, false, "真实样本三个指标都有数据");
      assert.equal(state.noBand, false, "真实样本三个指标都有估值线");
      assert.equal(state.bandCount, 3);
      assert.equal(state.referenceCount, 2, "真实样本每个标签页上都有两条参考折线");
    }
    assert.ok(states[0].hint.includes("股价"), "默认指标角标应说明是股价");
    assert.ok(states[1].hint.includes("PE"));
    assert.ok(states[2].hint.includes("PB"));
    // 三个指标的角标必须各不相同(否则切换时用户看不出变化)
    assert.equal(new Set(states.map((s) => s.hint)).size, 3);
  }
});

test("真实响应: 图例含 3 条折线 + 3 条估值线, 激活项标当前 Y 轴、参考项标参考", () => {
  const key = "A_SHARE/600519";
  for (const metric of METRIC_ORDER) {
    const option = optionOf(key, metric);
    assert.equal(option.legend.data.length, 6);
    const activeName = { PRICE: "股价", PE: "PE", PB: "PB" }[metric];
    for (const other of METRIC_ORDER) {
      const label = { PRICE: "股价", PE: "PE", PB: "PB" }[other];
      const expected = other === metric ? label + "（当前 Y 轴）" : label + "（参考）";
      assert.equal(option.legend.formatter(label), expected);
    }
    assert.equal(option.legend.formatter("平均线 P50"), "平均线 P50", "估值线文案不变");
  }
});

test("真实响应: 切换到任意指标都产出可直接 setOption 的完整 option", () => {
  for (const key of CASES) {
    for (const metric of METRIC_ORDER) {
      const option = optionOf(key, metric);
      // 六个系列 id 稳定 —— 合并更新时靠它避免重放入场动画(不闪屏)
      assert.deepEqual(
        option.series.map(/** @param {any} s */ (s) => s.id),
        ["line-PRICE", "line-PE", "line-PB", "band-high", "band-avg", "band-low"]
      );
      assert.equal(typeof option.xAxis.data.length, "number");
      // 切换指标走「合并更新」: 更新动画开启且不慢于入场动画
      assert.ok(option.animationDurationUpdate > 0);
      assert.ok(option.animationDurationUpdate <= option.animationDuration);
      assert.equal(option.tooltip.axisPointer.type, "line");
      assert.equal(option.tooltip.axisPointer.lineStyle.type, "dashed");
    }
  }
});
