/* 双端口隔离：普通页(8848)无管理入口，管理页(8849)独立登录与管理面板。 */

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
const adminHtml = readFileSync(new URL("../admin.html", import.meta.url), "utf8");
const appJs = readFileSync(new URL("../assets/app.js", import.meta.url), "utf8");
const adminJs = readFileSync(new URL("../assets/admin.js", import.meta.url), "utf8");
const accessViewJs = readFileSync(new URL("../assets/access-view.js", import.meta.url), "utf8");

test("普通用户页彻底移除管理员入口与管理 DOM", () => {
  for (const token of [
    'id="adminLoginBtn"', 'id="settingsBtn"', 'id="adminLoginModal"', 'id="adminPanel"',
    "/assets/admin.js"
  ]) {
    assert.ok(!html.includes(token), "普通页不应出现 " + token);
  }
  assert.match(html, /href="\/assets\/app\.css/);
});

test("普通用户页加载 access-view.js 做菜单裁剪，不加载 admin.js", () => {
  assert.match(appJs, /import \{ initAccessView \} from "\.\/access-view\.js"/);
  assert.match(appJs, /initAccessView\(\)/);
  assert.ok(!appJs.includes("initAdmin"), "普通页不应初始化管理员模块");
  assert.match(accessViewJs, /\/access\/effective/, "应读取只读配置裁剪菜单");
  assert.ok(!/Authorization|Bearer|sessionStorage/.test(accessViewJs), "普通页权限模块不得含令牌逻辑");
});

test("管理页 admin.html 提供登录视图与六个管理面板", () => {
  assert.match(adminHtml, /id="loginView"/);
  assert.match(adminHtml, /id="loginForm"/);
  assert.match(adminHtml, /id="adminView"[^>]*hidden/, "管理面板默认隐藏，登录后显示");
  for (const tab of ["users", "vip", "ai", "modules", "features", "database", "service"]) {
    assert.ok(adminHtml.includes('data-admin-tab="' + tab + '"'), "缺少设置页签 " + tab);
  }
  for (const id of [
    "adminTabUsers", "adminTabVip", "adminTabAi", "adminTabModules", "adminTabFeatures",
    "adminTabService", "adminUserTable", "vipUserTable", "aiProviderTable", "aiModelTable",
    "adminModuleTable", "adminFeatureTable", "serviceStatus",
    "svcRestart", "svcStart", "svcStop", "adminLogout"
  ]) {
    assert.ok(adminHtml.includes('id="' + id + '"'), "管理页缺少 #" + id);
  }
  assert.match(adminHtml, /\/assets\/admin\.js/);
});

test("管理页提供快捷访问普通用户页面(8848)链接", () => {
  assert.match(adminHtml, /href="http:\/\/[^"]*:8848\/"/, "应有跳转到 8848 的链接");
  assert.match(adminHtml, /target="_blank"/);
});

test("管理页 admin.js 含登录、令牌与服务控制调用", () => {
  assert.match(adminJs, /\/auth\/login/);
  assert.match(adminJs, /Bearer /, "管理接口必须携带令牌");
  assert.match(adminJs, /sessionStorage/, "令牌只放会话存储");
  assert.match(adminJs, /\/admin\/service\/control/, "应含服务控制接口调用");
  for (const action of ["restart", "stop", "start"]) {
    assert.ok(adminJs.includes('"' + action + '"'), "服务控制应支持 " + action);
  }
});

test("admin.js 必须自启动 initAdmin，否则登录表单走原生提交而刷新", () => {
  // 回归锁定：admin.js 曾只 export initAdmin 却从不调用，
  // 导致点登录触发表单原生提交 -> 页面刷新 -> 输入清空 -> 停在登录页。
  assert.match(adminJs, /DOMContentLoaded["']?\s*,\s*initAdmin/, "DOM 就绪后绑定 initAdmin");
  assert.match(adminJs, /else\s*\{?\s*initAdmin\(\)/, "DOM 已就绪时直接调用 initAdmin");
});

test("管理页采用左侧纵向菜单 + 右侧内容区（对齐股票/基金模块）", () => {
  assert.match(adminHtml, /class="app admin-app"/, "复用主页面 app 布局");
  assert.match(adminHtml, /id="adminView"[^>]*class="body admin-layout"/, "登录后用左右布局");
  assert.match(adminHtml, /<aside class="sidebar admin-sidebar">/, "左侧为纵向菜单区");
  assert.match(adminHtml, /<main class="content admin-content">/, "右侧为内容区");
  // 七个管理入口是纵向 menu-item，不是横向 chip tab
  const menuItems = (adminHtml.match(/class="menu-item[^"]*" data-admin-tab=/g) || []).length;
  assert.equal(menuItems, 8, "八个管理入口应为左侧菜单项");
  assert.ok(!/class="admin-tabs"/.test(adminHtml), "不应再有旧的横向页签容器");
});

test("VIP 用户管理面板：配额、模型范围与实时统计入口齐全", () => {
  for (const id of [
    "vipUserForm", "vipNewUsername", "vipNewQuotaTotal", "vipNewQuotaDaily",
    "vipQuotaEditor", "vipModelEditor", "vipModelBox", "vipUsageDetail", "vipRefresh"
  ]) {
    assert.ok(adminHtml.includes('id="' + id + '"'), "VIP 面板缺少 #" + id);
  }
  assert.match(adminJs, /\/admin\/vip-users/, "应调用 VIP 管理接口");
  assert.match(adminJs, /\/quota/, "应支持设置调用次数");
  assert.match(adminJs, /\/models/, "应支持设置模型范围");
  assert.match(adminJs, /setInterval\([\s\S]{0,120}5000\)/, "统计应定时刷新（实时统计）");
});

test("模块权限与功能启停表格描述统一中文", () => {
  assert.match(adminJs, /<th>模块名称<\/th><th>普通用户可访问<\/th>/, "模块表用中文表头");
  assert.match(adminJs, /<th>功能名称<\/th><th>启用<\/th>/, "功能表用中文表头");
  assert.ok(!/<th>key<\/th>/.test(adminJs), "两表都不应再显示英文 key 列");
  assert.match(adminJs, /esc\(item\.name \|\| item\.moduleKey\)/, "模块列显示中文名");
});
