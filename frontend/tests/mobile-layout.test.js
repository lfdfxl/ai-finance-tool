/**
 * 移动端适配（用户端 index.html）回归测试
 *
 * 只锁「结构性的东西」：viewport 能力、UA 标记、移动端导航与视图一一对应、
 * 关键断点与防缩放规则是否存在。具体像素值不锁，避免调样式就红。
 */

import test from "node:test";
import assert from "node:assert";
import { readFileSync } from "node:fs";

const HTML = readFileSync(new URL("../index.html", import.meta.url), "utf8");
const CSS = readFileSync(new URL("../assets/app.css", import.meta.url), "utf8");
const APP_JS = readFileSync(new URL("../assets/app.js", import.meta.url), "utf8");

const MOBILE_CSS = CSS.slice(CSS.indexOf("移动端适配（2026-11-25）"));

test("viewport 支持刘海屏（viewport-fit=cover）", () => {
  assert.match(HTML, /name="viewport"[^>]*viewport-fit=cover/);
});

test("按浏览器标识标记设备类型（UA + 触摸能力）", () => {
  assert.match(HTML, /navigator\.userAgent/, "应读取 UA");
  assert.match(HTML, /classList\.add\(mobile \? "is-mobile"/, "应给 html 加 is-mobile");
  assert.match(HTML, /data-device/, "应暴露 data-device 便于调试");
  assert.match(HTML, /maxTouchPoints/, "UA 之外还要看触摸能力");
});

test("移动端导航覆盖市场 / 个股 / 基金全部子视图", () => {
  const marketBlock = HTML.match(/id="mobileMarketNav"([\s\S]*?)<\/div>/);
  const stockBlock = HTML.match(/id="mobileStockNav"([\s\S]*?)<\/div>/);
  const fundBlock = HTML.match(/id="mobileFundNav"([\s\S]*?)<\/div>/);
  assert.ok(marketBlock, "缺少 #mobileMarketNav");
  assert.ok(stockBlock, "缺少 #mobileStockNav");
  assert.ok(fundBlock, "缺少 #mobileFundNav");

  const marketTabs = [...marketBlock[1].matchAll(/data-market-tab="([^"]+)"/g)].map((m) => m[1]);
  assert.deepEqual(marketTabs, ["market", "sector", "position"]);
  const views = (block) => [...block[1].matchAll(/data-view="([^"]+)"/g)].map((m) => m[1]);
  assert.deepEqual(views(stockBlock), ["valuation-chart", "finance", "dividend", "peer-compare"]);
  assert.deepEqual(views(fundBlock), ["fund-nav", "fund-dca", "fund-compare"]);
});

test("移动端提供底部一级导航（市场 / 个股 / 基金）", () => {
  const bar = HTML.match(/<nav class="mobile-tabbar" id="mobileTabbar"[\s\S]*?<\/nav>/);
  assert.ok(bar, "缺少底部一级导航 #mobileTabbar");
  const tabs = [...bar[0].matchAll(/data-top-tab="([^"]+)"/g)].map((m) => m[1]);
  assert.deepEqual(tabs, ["market", "stock", "fund"]);
  assert.match(MOBILE_CSS, /\.mobile-tabbar\s*\{[^}]*display:\s*flex/);
});

test("移动端导航与左侧菜单同源：复用 .menu-item[data-view] 并同步显隐", () => {
  assert.match(HTML, /class="mobile-nav"[\s\S]*?class="menu-item[^"]*"[^>]*data-view=/,
    "导航按钮要带 menu-item[data-view]，才能被 app.js 统一绑定");
  assert.match(APP_JS, /mobileStockNav/, "switchView 应同步股票组显隐");
  assert.match(APP_JS, /mobileFundNav/, "switchView 应同步基金组显隐");
  assert.match(APP_JS, /max-width: 960px/, "窄屏切换子视图后应回到顶部");
});

test("≤960px 打开移动端导航，并吸在顶栏下方", () => {
  assert.ok(MOBILE_CSS.length > 500, "app.css 缺少移动端适配区块");
  assert.match(MOBILE_CSS, /@media \(max-width: 960px\)/);
  assert.match(MOBILE_CSS, /\.mobile-nav\s*\{[^}]*display:\s*block/);
  assert.match(MOBILE_CSS, /\.mobile-nav\s*\{[^}]*position:\s*sticky/);
  assert.match(MOBILE_CSS, /overflow-x:\s*auto/, "导航条要能横向滑动");
});

test("输入控件 16px，避免 iOS 聚焦时放大页面", () => {
  assert.match(CSS, /text-size-adjust:\s*100%/);
  assert.match(CSS, /\.is-mobile input[^{]*\{[^}]*font-size:\s*16px/);
});

test("移动端 AI 抽屉占满整屏", () => {
  assert.match(MOBILE_CSS, /\.ai-drawer\s*\{[^}]*width:\s*100%/);
  assert.match(MOBILE_CSS, /safe-area-inset-bottom/, "底部要避让手势条");
});

test("≤720px 多列图表改单列", () => {
  assert.match(MOBILE_CSS, /@media \(max-width: 720px\)/);
  assert.match(MOBILE_CSS, /\.fin-charts,[\s\S]{0,120}grid-template-columns:\s*1fr/);
});

test("≤480px 收起品牌文字，给 Tab 与 AI 按钮让位", () => {
  assert.match(MOBILE_CSS, /@media \(max-width: 480px\)/);
  assert.match(MOBILE_CSS, /\.brand-text\s*\{\s*display:\s*none/);
});

test("样式版本号已随本次样式变更递增", () => {
  const m = HTML.match(/app\.css\?v=(\d+)([a-z])/);
  assert.ok(m, "app.css 应带缓存版本号");
  assert.ok(Number(m[1]) >= 20261125, "版本号不应回退");
});
