/* ===========================================================================
   集成测试 —— 页面骨架与图表模块的接线
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: node:test, node:assert, node:fs, ../index.html

   用途:
     图表逻辑本身有单测, 但「页面是否按新约定接线」只有读 index.html 才能
     守住 —— 例如默认激活指标必须是股价、app.js 必须以 module 方式加载、
     两个新增浮层元素必须存在。这些都是改页面结构时最容易回退的点。
   =========================================================================== */

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const HTML = readFileSync(new URL("../index.html", import.meta.url), "utf8");

test("默认激活指标是「股价」", () => {
  const activeButtons = HTML.match(/class="metric-btn[^"]*is-active"[^>]*data-metric="([A-Z]+)"/g) || [];
  assert.equal(activeButtons.length, 1, "有且只有一个按钮处于激活态");
  assert.ok(activeButtons[0].includes('data-metric="PRICE"'), "默认激活的必须是股价");
});

test("三个指标按钮齐全", () => {
  for (const metric of ["PRICE", "PE", "PB"]) {
    assert.ok(HTML.includes('data-metric="' + metric + '"'), "缺少按钮: " + metric);
  }
});

test("app.js 以 ES module 加载, vendor 仍是传统脚本", () => {
  assert.ok(/<script\s+type="module"\s+src="\/assets\/app\.js">/.test(HTML), "app.js 必须是 module");
  assert.ok(/<script\s+src="\/vendor\/echarts\.min\.js">/.test(HTML), "echarts 应保持传统脚本");
  assert.ok(/<script\s+src="\/vendor\/decimal\.min\.js">/.test(HTML), "decimal 应保持传统脚本");
});

test("两个新增浮层元素都在, 且角标不阻塞鼠标事件", () => {
  assert.ok(/id="metricHint"/.test(HTML), "缺少角标容器");
  assert.ok(/id="chartNoData"/.test(HTML), "缺少无数据提示容器");
  // 提示元素不能在 HTML 里写死文案(由 constants.TEXT 统一提供)
  assert.ok(/id="chartNoData"[^>]*><\/div>/.test(HTML), "无数据提示不应内联文案");
});

test("角标与无数据提示默认隐藏, 由渲染逻辑决定何时显示", () => {
  assert.ok(/id="metricHint"[^>]*hidden/.test(HTML));
  assert.ok(/id="chartNoData"[^>]*hidden/.test(HTML));
});

test("常驻免责声明仍在", () => {
  assert.ok(HTML.includes("数据仅供参考，不构成投资建议。行情可能延迟。"));
});

test("样式表已为新增浮层提供规则(含 pointer-events:none)", () => {
  const css = readFileSync(new URL("../assets/app.css", import.meta.url), "utf8");
  assert.ok(/\.metric-hint\s*\{/.test(css), "缺少 .metric-hint 样式");
  assert.ok(/\.chart-nodata\s*\{/.test(css), "缺少 .chart-nodata 样式");
  const hintBlock = css.slice(css.indexOf(".metric-hint {"));
  assert.ok(hintBlock.slice(0, 600).includes("pointer-events: none"), "角标必须让出鼠标事件");
  const noDataBlock = css.slice(css.indexOf(".chart-nodata {"));
  assert.ok(noDataBlock.slice(0, 600).includes("pointer-events: none"), "居中提示必须让出鼠标事件");
});

/* ---------------------------------------------------- 搜索历史：3 行 / 20 条 */

const APP_JS = readFileSync(new URL("../assets/app.js", import.meta.url), "utf8");
const CSS = readFileSync(new URL("../assets/app.css", import.meta.url), "utf8");

test("搜索历史固定 3 行: 用 grid-template-rows 结构性保证, 不依赖容器宽度", () => {
  const block = CSS.slice(CSS.indexOf(".history-items {"));
  assert.ok(block.length > 0, "缺少 .history-items 样式");
  const body = block.slice(0, 600);
  assert.ok(
    /grid-template-rows:\s*repeat\(3,/.test(body),
    "必须是 3 行 —— 这是本期需求「扩展为 3 行」在样式上的落点"
  );
  assert.ok(/grid-auto-flow:\s*column/.test(body), "排满 3 行后向右增列, 而不是继续往下长高");
  // 不能靠 max-height 假装 3 行(窄屏会变成 2 行或 5 行)
  assert.ok(!/max-height/.test(body), "不要用 max-height 模拟行数");
  // 列多了要能横向滚动, 否则第 7 列之后会被裁掉看不见
  assert.ok(/overflow-x:\s*auto/.test(body), "列超出宽度时必须可横向滚动");
});

test("搜索历史至少能放下 20 条: 展示条数 ≥ 20 且不超过接口上限", () => {
  const match = APP_JS.match(/HISTORY_DISPLAY\s*=\s*(\d+)/);
  assert.ok(match, "app.js 里应有 HISTORY_DISPLAY 常量");
  const display = Number(match[1]);
  assert.ok(display >= 20, "需求要求能记录不少于 20 个, 当前 HISTORY_DISPLAY=" + display);
  // 接口 SearchHistoryQuery.limit 的上限是 20, 请求超过它会被 422 拒掉
  assert.ok(display <= 20, "请求条数不能超过接口上限 20, 当前=" + display);
});

test("参考折线说明文案与图例后缀都在 constants 里, 不散落在 app.js", () => {
  const constants = readFileSync(new URL("../assets/chart/constants.js", import.meta.url), "utf8");
  assert.ok(constants.includes("referenceNote"), "缺少参考折线说明文案");
  assert.ok(constants.includes("axisActiveSuffix"), "缺少「当前 Y 轴」后缀");
  assert.ok(constants.includes("axisReferenceSuffix"), "缺少「参考」后缀");
  // app.js 只引用常量, 不自己写死文案
  assert.ok(APP_JS.includes("TEXT.referenceNote"), "角标说明应取自 TEXT.referenceNote");
});
