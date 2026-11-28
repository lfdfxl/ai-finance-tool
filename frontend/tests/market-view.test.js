/**
 * 大盘数据模块测试（2026-11-27）
 *
 * 覆盖两部分：
 *   1. 页面结构：菜单入口、视图容器、图表容器、区间按钮；
 *   2. 图表纯函数：分时基准线、日 K 的 OHLC 顺序与红涨绿跌、空数据不崩。
 *
 * 图表函数刻意做成纯函数，就是为了这里能在 Node 里直接断言，
 * 不必起浏览器、也不必等 ECharts 渲染。
 */

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import { buildDailyOption, buildIntradayOption, buildTurnoverOption, MARKET_COLOR } from "../assets/market/charts.js";

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const indexHtml = readFileSync(join(root, "index.html"), "utf8");
const appJs = readFileSync(join(root, "assets/app.js"), "utf8");

test("股票菜单有大盘数据入口（桌面 + 移动端）", () => {
  const hits = indexHtml.match(/data-view="market"/g) || [];
  assert.equal(hits.length, 2, "桌面菜单与移动端胶囊导航各应有 1 个入口");
  assert.match(indexHtml, /data-view="market"[^>]*>[\s\S]{0,80}大盘数据/);
});

test("大盘视图容器与图表挂载点齐全", () => {
  assert.match(indexHtml, /<section class="view" id="viewMarket" hidden>/);
  for (const id of ["marketGrid", "marketIntraday", "marketDaily", "marketRefresh", "marketSummary", "marketWarning"]) {
    assert.ok(indexHtml.includes(`id="${id}"`), `缺少元素 #${id}`);
  }
});

test("日线区间按钮覆盖 20 / 60 / 120 日", () => {
  for (const days of ["20", "60", "120"]) {
    assert.ok(
      indexHtml.includes(`data-market-days="${days}"`),
      `缺少 ${days} 日按钮`
    );
  }
});

test("app.js 注册了 market 视图", () => {
  assert.match(appJs, /import \{ initMarketView, showMarketView \} from "\.\/market\/view\.js"/);
  assert.ok(appJs.includes('"market"'), "activeView 联合类型与白名单应包含 market");
  assert.match(appJs, /el\("viewMarket"\)\.hidden = name !== "market"/);
  assert.match(appJs, /showMarketView\(\)/);
});

const intraday = {
  date: "2026-11-27",
  preClose: 3476.88,
  points: [
    { time: "09:30", price: 3482.38, avgPrice: 3488.03, volume: 4489631 },
    { time: "10:30", price: 3500.0, avgPrice: 3495.5, volume: 1200000 },
    { time: "15:00", price: 3606.49, avgPrice: 3709.43, volume: 6387069 }
  ]
};

test("分时图：两条线、X 轴点数对齐、含昨收基准线", () => {
  const option = buildIntradayOption(intraday);
  const series = /** @type {any[]} */ (option.series);
  assert.equal(series.length, 2, "应有 点位 与 均价 两条线");
  assert.equal(series[0].data.length, 3);
  assert.equal(series[1].data.length, 3);

  const xAxis = /** @type {any} */ (option.xAxis);
  assert.deepEqual(xAxis.data, ["09:30", "10:30", "15:00"]);

  const markLine = series[0].markLine;
  assert.ok(markLine, "缺少昨收基准线");
  assert.equal(markLine.data[0].yAxis, 3476.88);
});

test("分时图：Y 轴范围必须包含昨收（否则基准线跑到画布外）", () => {
  const option = buildIntradayOption(intraday);
  const yAxis = /** @type {any} */ (option.yAxis);
  assert.ok(yAxis.min < 3476.88, "Y 轴下界应低于昨收");
  assert.ok(yAxis.max > 3606.49, "Y 轴上界应高于当日最高价");
});

test("分时图：均价缺失时给占位符而不是 0", () => {
  const option = buildIntradayOption({
    date: "2026-11-27",
    preClose: 3000,
    points: [{ time: "09:30", price: 3010, avgPrice: null, volume: null }]
  });
  const series = /** @type {any[]} */ (option.series);
  assert.deepEqual(series[1].data, ["-"]);
});

const daily = {
  days: 3,
  bars: [
    { date: "2026-11-25", open: 3400, close: 3420, high: 3430, low: 3390, volume: 8.0 },
    { date: "2026-11-26", open: 3420, close: 3476.88, high: 3490, low: 3410, volume: 8.5 },
    { date: "2026-11-27", open: 3482.38, close: 3606.49, high: 3610.72, low: 3467.41, volume: 6.35 }
  ]
};

test("日 K：数据顺序为 [开, 收, 低, 高]，成交量单独成柱", () => {
  const option = buildDailyOption(daily);
  const series = /** @type {any[]} */ (option.series);

  assert.equal(series[0].type, "candlestick");
  assert.deepEqual(series[0].data[2], [3482.38, 3606.49, 3467.41, 3610.72]);

  assert.equal(series[1].type, "bar");
  assert.deepEqual(series[1].data, [8.0, 8.5, 6.35]);

  const xAxis = /** @type {any[]} */ (option.xAxis);
  assert.deepEqual(xAxis[0].data, ["2026-11-25", "2026-11-26", "2026-11-27"]);
});

test("日 K：A 股习惯红涨绿跌", () => {
  const option = buildDailyOption(daily);
  const series = /** @type {any[]} */ (option.series);
  const style = series[0].itemStyle;
  assert.equal(style.color, MARKET_COLOR.up);
  assert.equal(style.color0, MARKET_COLOR.down);
  assert.equal(MARKET_COLOR.up, "#e5484d", "上涨应为红色");
  assert.equal(MARKET_COLOR.down, "#16a34a", "下跌应为绿色");
});

test("空数据不崩：分时与日线都能生成安全 option", () => {
  const emptyIntraday = buildIntradayOption({ date: "", preClose: null, points: [] });
  const emptyDaily = buildDailyOption({ days: 60, bars: [] });

  assert.equal(/** @type {any[]} */ (emptyIntraday.series)[0].data.length, 0);
  assert.equal(/** @type {any} */ (emptyIntraday.series)[0].markLine, undefined);
  assert.equal(/** @type {any[]} */ (emptyDaily.series)[0].data.length, 0);
});

// ---------------------------------------------------------------- 量能图（2026-11-27）

test("量能图：1–5 年快捷选项与叠加输入齐全", () => {
  for (const years of ["1", "2", "3", "4", "5"]) {
    assert.ok(
      indexHtml.includes(`data-turnover-years="${years}"`),
      `缺少 ${years} 年按钮`
    );
  }
  for (const id of ["marketTurnover", "turnoverYears", "turnoverOverlayInput", "turnoverOverlayBtn", "turnoverOverlayClear"]) {
    assert.ok(indexHtml.includes(`id="${id}"`), `缺少元素 #${id}`);
  }
  const chartsJs = readFileSync(join(root, "assets/market/charts.js"), "utf8");
  assert.match(chartsJs, /export function buildTurnoverOption/);
});

const turnoverPoints = [
  { date: "2026-11-25", amount: 13830.98, volume: 10.3, overlayAmount: 68.42 },
  { date: "2026-11-26", amount: 13173.77, volume: 9.99, overlayAmount: 47.48 },
  { date: "2026-11-27", amount: 19997.94, volume: 13.96, overlayAmount: null }
];

test("量能图：双轴两条主线，叠加个股时增加第三轴与虚线", () => {
  const plain = buildTurnoverOption(turnoverPoints, "");
  const plainSeries = /** @type {any[]} */ (plain.series);
  assert.equal(plainSeries.length, 2);
  assert.equal(/** @type {any[]} */ (plain.yAxis).length, 2);

  const withOverlay = buildTurnoverOption(turnoverPoints, "贵州茅台");
  const series = /** @type {any[]} */ (withOverlay.series);
  assert.equal(series.length, 3, "叠加后应多一条线");
  assert.equal(series[2].name, "贵州茅台成交额");
  assert.equal(series[2].lineStyle.type, "dashed");
  assert.equal(series[2].yAxisIndex, 2, "个股成交额应挂第三根轴");
  assert.equal(/** @type {any[]} */ (withOverlay.yAxis).length, 3);
  assert.equal(/** @type {any[]} */ (withOverlay.yAxis)[2].offset, 58);
});

test("量能图：空值保持 null（断线），不补 0", () => {
  const option = buildTurnoverOption(
    [
      { date: "2026-11-25", amount: 100, volume: null, overlayAmount: null },
      { date: "2026-11-26", amount: null, volume: 8, overlayAmount: null }
    ],
    "贵州茅台"
  );
  const series = /** @type {any[]} */ (option.series);
  assert.deepEqual(series[0].data, [100, null]);
  assert.deepEqual(series[1].data, [null, 8]);
  assert.equal(series[0].connectNulls, false, "缺数据要断线，不能连成假趋势");
});

test("量能图：个股全无数据时不画第三条线", () => {
  const option = buildTurnoverOption(
    [{ date: "2026-11-27", amount: 1000, volume: 5, overlayAmount: null }],
    "贵州茅台"
  );
  assert.equal(/** @type {any[]} */ (option.series).length, 2);
});

test("量能图：x 轴日期与数据点对齐", () => {
  const option = buildTurnoverOption(turnoverPoints, "");
  assert.deepEqual(/** @type {any} */ (option.xAxis).data, [
    "2026-11-25",
    "2026-11-26",
    "2026-11-27"
  ]);
});

test("分时与日线是两张独立卡片：区间按钮只属于日线", () => {
  const html = readFileSync(join(root, "index.html"), "utf8");
  const view = html.slice(html.indexOf('id="viewMarket"'));
  const panels = [...view.matchAll(/<section class="card market-chart-panel">([\s\S]*?)<\/section>/g)]
    .map((m) => m[1]);

  assert.ok(panels.length >= 2, "大盘图表应有分时、日线两张卡片");
  const intraday = panels.find((p) => p.includes('id="marketIntraday"'));
  const daily = panels.find((p) => p.includes('id="marketDaily"'));
  assert.ok(intraday && daily, "缺少分时或日线卡片");

  assert.ok(!intraday.includes("data-market-days"), "20/60/120 区间按钮不应放在分时卡片里");
  assert.ok(daily.includes("data-market-days"), "区间按钮应放在日线卡片标题行");
  assert.ok(daily.includes('id="marketDailyCaption"'), "日线卡片需保留可更新的标题");
  assert.ok(intraday.includes('id="marketIntradayCaption"'), "分时卡片仍需显示取数日期");
});

test("分时图有图例：指数与均价都要能认出来", () => {
  const option = /** @type {any} */ (buildIntradayOption({
    preClose: 3000,
    points: [
      { time: "09:30", price: 3001, avgPrice: 3001 },
      { time: "09:31", price: 3002, avgPrice: 3001.5 }
    ]
  }));
  assert.ok(option.legend, "分时图缺少图例");
  const names = /** @type {any[]} */ (option.series).map((s) => s.name);
  assert.deepEqual(names, ["指数", "当日均价"]);
});

test("日 K 图有图例：蜡烛与成交量分别标注", () => {
  const option = /** @type {any} */ (buildDailyOption({
    days: 2,
    bars: [
      { date: "2026-11-26", open: 1, close: 2, low: 0.5, high: 2.5, volume: 3 },
      { date: "2026-11-27", open: 2, close: 1.5, low: 1, high: 2.2, volume: 4 }
    ]
  }));
  assert.ok(option.legend, "日 K 图缺少图例");
  const names = /** @type {any[]} */ (option.series).map((s) => s.name);
  assert.deepEqual(names, ["日K", "成交量（亿手）"]);
});
