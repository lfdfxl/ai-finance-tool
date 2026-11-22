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

/* ---------------------------------------------------- 财报期数档位 */

test("财报期数提供 4/8/12/16/20/24/28/32 共 8 档，默认 12 期", () => {
  const block = HTML.match(/<div class="quick-ranges" id="financePeriods"[^>]*>([\s\S]*?)<\/div>/);
  assert.ok(block, "缺少财报期数容器 #financePeriods");
  const values = [...block[1].matchAll(/data-periods="(\d+)"/g)].map((m) => Number(m[1]));
  assert.deepEqual(values, [4, 8, 12, 16, 20, 24, 28, 32]);
  assert.match(block[1], /data-periods="12"[^>]*class="[^"]*is-active|class="chip is-active" data-periods="12"/,
    "默认应选中 12 期");
  const css = readFileSync(new URL("../assets/app.css", import.meta.url), "utf8");
  const rule = css.match(/#financePeriods\s*\{([\s\S]*?)\}/);
  assert.ok(rule, "8 个档位应有固定栅格，避免工具条被撑乱");
  assert.match(rule[1], /grid-template-columns:\s*repeat\(4,/);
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

test("搜索历史 24 条: 3 行 x 8 列铺满搜索层", () => {
  const match = APP_JS.match(/HISTORY_DISPLAY\s*=\s*(\d+)/);
  assert.ok(match, "app.js 里应有 HISTORY_DISPLAY 常量");
  const display = Number(match[1]);
  assert.ok(display >= 24, "3 行 x 8 列需要 24 条, 当前 HISTORY_DISPLAY=" + display);
  // 接口 SearchHistoryQuery.limit 的上限是 50, 请求超过它会被 422 拒掉
  assert.ok(display <= 50, "请求条数不能超过接口上限 50, 当前=" + display);
});

test("参考折线说明文案与图例后缀都在 constants 里, 不散落在 app.js", () => {
  const constants = readFileSync(new URL("../assets/chart/constants.js", import.meta.url), "utf8");
  assert.ok(constants.includes("referenceNote"), "缺少参考折线说明文案");
  assert.ok(constants.includes("axisActiveSuffix"), "缺少「当前 Y 轴」后缀");
  assert.ok(constants.includes("axisReferenceSuffix"), "缺少「参考」后缀");
  // app.js 只引用常量, 不自己写死文案
  assert.ok(APP_JS.includes("TEXT.referenceNote"), "角标说明应取自 TEXT.referenceNote");
});

/* ------------------------------------------------------------------ 同业对比 */

const PEER_CSS = readFileSync(new URL("../assets/app.css", import.meta.url), "utf8");

test("同业对比视图与图表视图并列, 且默认隐藏", () => {
  assert.ok(HTML.includes('id="viewChart"'), "缺少图表视图容器");
  assert.ok(HTML.includes('id="viewPeer"'), "缺少同业对比视图容器");
  const peer = HTML.match(/<section class="view" id="viewPeer"([^>]*)>/);
  assert.ok(peer, "同业对比视图应由 .view 包裹");
  assert.ok(peer[1].includes("hidden"), "同业对比视图默认必须是隐藏的");
});

test("同业对比的工具条齐全（搜索 / 已选 / 按钮）", () => {
  for (const id of ["peerSearchInput", "peerSearchList", "peerChips", "peerCount",
                    "peerCompareBtn", "peerClearBtn"]) {
    assert.ok(HTML.includes('id="' + id + '"'), "缺少同业对比节点: " + id);
  }
  // 只对比 A 股，搜索必须带市场约束，否则会混进港股
  const peerJs = readFileSync(new URL("../assets/peer.js", import.meta.url), "utf8");
  assert.ok(peerJs.includes('market: "A_SHARE"'), "同业搜索应限定 A 股");
  assert.ok(peerJs.includes("MAX_PEERS"), "应有标的数量上限");
});

test("同业对比的初始空态不能用 .chart-empty（它是绝对定位遮罩）", () => {
  // .chart-empty 是 position:absolute;inset:0;background:#fff 的图表遮罩，
  // 放进视图里会覆盖整页（实测把左侧菜单和工具条一起盖住），因此必须用独立类。
  const emptyTag = HTML.match(/<div id="peerEmpty"[^>]*>/);
  assert.ok(emptyTag, "缺少 peerEmpty 节点");
  assert.ok(!emptyTag[0].includes("chart-empty"),
    "peerEmpty 不能复用 .chart-empty（会变成覆盖整页的白色遮罩）");
  assert.ok(emptyTag[0].includes("peer-empty"), "peerEmpty 应使用 .peer-empty");

  const rule = PEER_CSS.match(/\.peer-empty\s*\{([\s\S]*?)\}/);
  assert.ok(rule, "app.css 里应有 .peer-empty 规则");
  const body = rule[1].replace(/\s+/g, "");
  assert.ok(!body.includes("position:absolute"),
    ".peer-empty 必须是正常文档流，不能绝对定位");
});

test("两个视图共用 .content，且 .view 自身负责纵向排布", () => {
  const rule = PEER_CSS.match(/^\.view\s*\{([\s\S]*?)\}/m);
  assert.ok(rule, "app.css 里应有 .view 规则");
  const viewBody = rule[1].replace(/\s+/g, "");
  assert.ok(viewBody.includes("flex-direction:column"), ".view 应纵向排布");
  assert.ok(viewBody.includes("gap:"), ".view 应保留卡片间距");
});

test("app.js 以 module 方式接入同业对比视图", () => {
  assert.ok(APP_JS.includes('from "./peer.js"'), "app.js 应导入 peer.js");
  assert.ok(APP_JS.includes("initPeerView()"), "app.js 应初始化同业对比视图");
  assert.ok(APP_JS.includes("switchView("), "app.js 应有视图切换");
});

test("peer.js 的纯逻辑拆分到 peer/ 子模块，便于单测", () => {
  for (const name of ["table", "charts", "types"]) {
    const file = readFileSync(new URL(`../assets/peer/${name}.js`, import.meta.url), "utf8");
    assert.ok(file.length > 200, `peer/${name}.js 内容过短，疑似空文件`);
  }
});
