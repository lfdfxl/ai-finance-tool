/**
 * 板块模块测试（2026-11-29）
 *
 * 覆盖三部分：
 *   1. 页面结构：大盘/板块二级切换、行业列表容器、六张图挂载点；
 *   2. 视图接线：大盘视图复用 sector.js 的初始化与显示；
 *   3. 图表纯函数：估值带三条参考线、空数据不崩、多指标归一化同框。
 *
 * 图表函数是纯函数，这里直接断言 option 结构，不必起浏览器。
 */

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import {
  SECTOR_COLOR,
  buildSectorMetricOption,
  buildSectorOverlayOption
} from "../assets/market/charts.js";

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const indexHtml = readFileSync(join(root, "index.html"), "utf8");
const viewJs = readFileSync(join(root, "assets/market/view.js"), "utf8");
const sectorJs = readFileSync(join(root, "assets/market/sector.js"), "utf8");

test("大盘视图顶部有「大盘 / 板块」二级切换", () => {
  assert.match(indexHtml, /id="marketTabs"/);
  assert.ok(indexHtml.includes('data-market-tab="market"'), "缺少大盘页签");
  assert.ok(indexHtml.includes('data-market-tab="sector"'), "缺少板块页签");
  // 板块是大盘的二级模块：默认显示大盘
  assert.match(indexHtml, /data-market-tab="market"[^>]*>\s*大盘/);
});

test("两个面板容器都存在，板块面板默认隐藏", () => {
  assert.match(indexHtml, /<div id="marketPaneMarket">/);
  assert.match(indexHtml, /<div id="marketPaneSector" hidden>/);
});

test("板块视图的容器齐全（列表 + 同框图 + 五张单指标图）", () => {
  const ids = [
    "sectorList",
    "sectorFilter",
    "sectorCount",
    "sectorTitle",
    "sectorDays",
    "sectorOverlayChart",
    "sectorOverlayInput",
    "sectorIndexChart",
    "sectorAvgPeChart",
    "sectorAvgPbChart",
    "sectorWeightedPeChart",
    "sectorWeightedPbChart",
    "sectorWarning",
    "sectorDataWarning",
    "sectorDisclaimer"
  ];
  for (const id of ids) {
    assert.ok(indexHtml.includes(`id="${id}"`), `缺少元素 #${id}`);
  }
});

test("板块区间按钮覆盖 1 / 2 / 3 / 5 年", () => {
  for (const days of ["250", "500", "750", "1250"]) {
    assert.ok(indexHtml.includes(`data-sector-days="${days}"`), `缺少 ${days} 交易日按钮`);
  }
});

test("大盘视图接线：初始化 tabs 与板块视图，切到板块时不再拉大盘", () => {
  assert.match(viewJs, /from "\.\/sector\.js"/);
  assert.match(viewJs, /initMarketTabs\(\)/);
  assert.match(viewJs, /initSectorView\(\)/);
  assert.match(viewJs, /if \(!el\("marketPaneSector"\)\.hidden\) \{\s*showSectorView\(\);/);
});

test("数据完整性提示放在图表上方并读取 meta.dataWarnings", () => {
  assert.ok(indexHtml.includes('id="sectorDataWarning"'), "缺少图表上方的数据提示容器");
  const bannerPos = indexHtml.indexOf('id="sectorDataWarning"');
  const overlayPos = indexHtml.indexOf('id="sectorOverlayChart"');
  assert.ok(bannerPos > 0 && bannerPos < overlayPos, "数据提示应在同框图和单指标图之前");
  assert.match(sectorJs, /meta\.dataWarnings/);
  assert.match(sectorJs, /el\("sectorDataWarning"\)/);
  assert.match(sectorJs, /banner\.hidden = !dataWarnings\.length/);
});

test("板块视图调用两个板块接口", () => {
  assert.ok(sectorJs.includes('"/market/sectors"'), "列表接口未调用");
  assert.ok(sectorJs.includes('"/market/sectors/"'), "详情接口未调用");
});

test("单指标图：三条参考线按分位值画出，标签为高估/中位/低估", () => {
  const points = [
    { date: "2026-01-05", avgPe: 20 },
    { date: "2026-01-06", avgPe: 25 }
  ];
  const band = { high: 40, avg: 25, low: 10, sampleSize: 2 };
  const option = buildSectorMetricOption(points, "avgPe", band, { name: "平均 PE" });
  const line = option.series[0];
  const names = line.markLine.data.map((d) => d.name);
  assert.deepEqual(names, ["高估线", "中位线", "低估线"]);
  assert.deepEqual(
    line.markLine.data.map((d) => d.yAxis),
    [40, 25, 10]
  );
  assert.equal(line.markLine.data[0].lineStyle.color, SECTOR_COLOR.high);
  assert.equal(line.markLine.data[2].lineStyle.color, SECTOR_COLOR.low);
});

test("单指标图：估值带缺失时不画参考线（不补 0）", () => {
  const points = [{ date: "2026-01-05", close: 100 }];
  const option = buildSectorMetricOption(points, "close", { high: null, avg: null, low: null }, {
    name: "板块指数"
  });
  assert.equal(option.series[0].markLine.data.length, 0);
});

test("单指标图：空值保持 null 让折线断开，不要当成 0", () => {
  const points = [
    { date: "2026-01-05", avgPb: 3 },
    { date: "2026-01-06", avgPb: null },
    { date: "2026-01-07", avgPb: 3.4 }
  ];
  const option = buildSectorMetricOption(points, "avgPb", { high: null, avg: null, low: null }, {
    name: "平均 PB"
  });
  assert.deepEqual(option.series[0].data, [3, null, 3.4]);
});

test("单指标图：空数据也能生成安全 option", () => {
  const option = buildSectorMetricOption([], "close", null, { name: "板块指数" });
  assert.equal(option.series[0].data.length, 0);
  assert.ok(Array.isArray(option.xAxis.data));
  assert.ok(option.yAxis.max > option.yAxis.min);
});

test("同框图：各序列按首个有效值归一化到 100", () => {
  const points = [
    { date: "2026-01-05", close: 100, avgPe: 20 },
    { date: "2026-01-06", close: 120, avgPe: 30 }
  ];
  const overlay = {
    market: {
      code: "SH000001",
      name: "上证指数",
      kind: "market",
      points: [
        { date: "2026-01-05", close: 3000 },
        { date: "2026-01-06", close: 3300 }
      ]
    }
  };
  const option = buildSectorOverlayOption(points, overlay);
  const byName = new Map(option.series.map((s) => [s.name, s.data]));
  assert.deepEqual(byName.get("板块指数"), [100, 120]);
  assert.deepEqual(byName.get("上证指数"), [100, 110]);
  assert.deepEqual(byName.get("板块平均 PE"), [100, 150]);
});

test("同框图：默认只开板块指数与大盘指数，其余靠图例手动打开", () => {
  const points = [{ date: "2026-01-05", close: 100 }];
  const overlay = {
    market: { code: "SH000001", name: "上证指数", kind: "market", points: [{ date: "2026-01-05", close: 3000 }] }
  };
  const option = buildSectorOverlayOption(points, overlay);
  assert.equal(option.legend.selected["板块指数"], true);
  assert.equal(option.legend.selected["上证指数"], true);
  assert.equal(option.legend.selected["板块平均 PE"], false);
  assert.equal(option.legend.selected["板块加权 PB"], false);
});

test("同框图：叠加个股时增加股价/PE/PB 三条线，日期取并集对齐", () => {
  const points = [
    { date: "2026-01-05", close: 100 },
    { date: "2026-01-06", close: 110 }
  ];
  const overlay = {
    stock: {
      code: "600519",
      name: "贵州茅台",
      kind: "stock",
      points: [
        { date: "2026-01-05", close: 1500, pe: 30, pb: 9 },
        { date: "2026-01-07", close: 1650, pe: 33, pb: 9.9 }
      ]
    }
  };
  const option = buildSectorOverlayOption(points, overlay);
  const names = option.series.map((s) => s.name);
  assert.ok(names.includes("贵州茅台 股价"));
  assert.ok(names.includes("贵州茅台 PE"));
  assert.ok(names.includes("贵州茅台 PB"));
  // 1/7 只有个股有数据，横轴必须包含它，其余序列在该点为 null
  assert.deepEqual(option.xAxis.data, ["2026-01-05", "2026-01-06", "2026-01-07"]);
  const price = option.series.find((s) => s.name === "贵州茅台 股价");
  assert.equal(price.data.length, 3);
  assert.equal(price.data[1], null);
  assert.equal(price.data[2], 110);
});

test("同框图：非正数与缺失值不参与归一化，也不会被当成基准", () => {
  const points = [
    { date: "2026-01-05", avgPe: -5 },
    { date: "2026-01-06", avgPe: 20 },
    { date: "2026-01-07", avgPe: 30 }
  ];
  const option = buildSectorOverlayOption(points, {});
  const avgPe = option.series.find((s) => s.name === "板块平均 PE");
  // 首个有效值是 20，负值与空值都不该成为分母
  assert.deepEqual(avgPe.data, [null, 100, 150]);
});

test("同框图：没有任何数据时不崩，系列为空", () => {
  const option = buildSectorOverlayOption([], {});
  assert.equal(option.series.length, 0);
  assert.deepEqual(option.xAxis.data, []);
});

test("同框图：个股 PE/PB 的颜色不能与板块平均 PE/PB 相同", () => {
  const points = [{ date: "2026-01-05", close: 100, avgPe: 20, avgPb: 3 }];
  const overlay = {
    stock: {
      code: "600519",
      name: "贵州茅台",
      kind: "stock",
      points: [{ date: "2026-01-05", close: 1500, pe: 30, pb: 9 }]
    }
  };
  const option = buildSectorOverlayOption(points, overlay);
  const colorOf = (name) => option.series.find((s) => s.name === name).itemStyle.color;
  assert.notEqual(colorOf("贵州茅台 PE"), colorOf("板块平均 PE"));
  assert.notEqual(colorOf("贵州茅台 PB"), colorOf("板块平均 PB"));
  // 个股内部两条线之间也要能区分
  assert.notEqual(colorOf("贵州茅台 PE"), colorOf("贵州茅台 PB"));
});

test("单指标图：步长 0.25 的刻度标签必须保留两位小数", () => {
  // 9.5~10.5 经 6% 外扩后 raw≈0.224，量级 0.1、归一化 2.24 → nice=2.5 → step=0.25
  const points = [
    { date: "2026-01-05", close: 9.5 },
    { date: "2026-01-06", close: 10.5 }
  ];
  const option = buildSectorMetricOption(points, "close", null, { name: "板块指数" });
  assert.equal(option.yAxis.interval, 0.25);
  const label = option.yAxis.axisLabel.formatter;
  // 旧实现按 log10(0.25)=0.602 向上取整只给 1 位，9.25 会显示成 9.3
  assert.equal(label(option.yAxis.min), option.yAxis.min.toFixed(2));
  assert.ok(String(label(option.yAxis.min)).includes("."));
});

test("单指标图：步长 2.5 时刻度标签不能被整数位砍掉小数", () => {
  const points = [
    { date: "2026-01-05", close: 89.5 },
    { date: "2026-01-06", close: 100.5 }
  ];
  const option = buildSectorMetricOption(points, "close", null, { name: "板块指数" });
  assert.equal(option.yAxis.interval, 2.5);
  const label = option.yAxis.axisLabel.formatter;
  // 旧实现 step>=1 一律 0 位小数，42.5 会显示成 43
  assert.equal(label(option.yAxis.min), option.yAxis.min.toFixed(1));
});

test("详情请求不做单请求互斥：连点行业不会丢掉后一次请求", () => {
  // 旧的 state.loadingDetail 互斥会把「点 B 时 A 还在飞」的 B 请求直接丢掉
  assert.ok(!sectorJs.includes("loadingDetail"), "仍在用 loadingDetail 做互斥");
  assert.match(sectorJs, /detailSeq/);
  assert.match(sectorJs, /if \(seq !== detailSeq\) return;/);
});

test("搜索框并入「行业板块」标题行，不再独占一行挤压列表", () => {
  const head = indexHtml.match(/<div class="sector-side-head">([\s\S]*?)<\/div>/);
  assert.ok(head, "缺少 .sector-side-head");
  assert.ok(head[1].includes('id="sectorFilter"'), "搜索框应在标题行内");
  assert.ok(head[1].includes('id="sectorCount"'), "计数仍在标题行");
});

test("年份按钮靠左、行业列表不再限高裁切（CSS 末尾规则覆盖旧的 120px）", () => {
  assert.match(indexHtml, /class="market-chart-head sector-head"[\s\S]*?id="sectorDays"/);
  const css = readFileSync(join(root, "assets/app.css"), "utf8");
  assert.ok(css.includes(".sector-list { max-height: none;"), "行业列表不应再限高内滚动");
  assert.ok(css.includes(".sector-head { justify-content: flex-start;"), "年份按钮应靠左");
});
