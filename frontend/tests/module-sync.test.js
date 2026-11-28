/**
 * 模块清单一致性（2026-11-28）
 *
 * 背景：新增「大盘数据」时只加了前端入口，后端 MODULES（模块访问权限）与
 * feature_flags（功能启停）都没登记，导致管理员既关不掉、接口也没有 403 兜底。
 *
 * 本文件把三处清单钉在一起，任何一处漏改都会在 `npm test` 里失败：
 *   1. index.html 左侧菜单的 data-view（用户看到的入口）
 *   2. access-view.js 的 VIEW_MODULE（模块 key -> 是否隐藏菜单）
 *   3. backend/app/service/access_service.py 的 MODULES（管理员页面的模块权限表）
 * 另外校验 MODULE_FEATURE 引用的开关都存在于后端默认开关列表。
 */

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const backendRoot = join(root, "..", "backend");

const indexHtml = readFileSync(join(root, "index.html"), "utf8");
const accessView = readFileSync(join(root, "assets", "access-view.js"), "utf8");
const accessService = readFileSync(join(backendRoot, "app", "service", "access_service.py"), "utf8");
const migratePy = readFileSync(join(backendRoot, "migrations", "migrate.py"), "utf8");

/** index.html 里用户能点到的页面入口（去重，排除菜单说明里的示例） */
function navViews() {
  const set = new Set();
  for (const m of indexHtml.matchAll(/<button[^>]*data-view="([a-z-]+)"/g)) set.add(m[1]);
  return set;
}

/** 后端 MODULES 元组里的模块 key */
function backendModules() {
  const start = accessService.indexOf("MODULES = (");
  const end = accessService.indexOf("\n)", start);  // 元组以行首右括号结束
  const block = accessService.slice(start, end);
  return new Set([...block.matchAll(/\("([a-z-]+)",\s*"/g)].map((m) => m[1]));
}

/** access-view.js 的 VIEW_MODULE：页面 key -> 后端模块 key */
function viewModuleMap() {
  const start = accessView.indexOf("const VIEW_MODULE");
  const end = accessView.indexOf("});", start);
  const block = accessView.slice(start, end);
  const map = new Map();
  for (const m of block.matchAll(/(?:"([a-z-]+)"|([a-z-]+))\s*:\s*"([a-z-]+)"/g)) {
    map.set(m[1] || m[2], m[3]);
  }
  return map;
}

/** VIEW_MODULE 的键集合 */
function viewModuleKeys() {
  return new Set(viewModuleMap().keys());
}

/** access-view.js 的 MODULE_FEATURE 值（功能开关 key） */
function moduleFeatures() {
  const start = accessView.indexOf("const MODULE_FEATURE");
  const end = accessView.indexOf("});", start);
  const block = accessView.slice(start, end);
  return new Set(
    [...block.matchAll(/(?:"[a-z-]+"|[a-z-]+)\s*:\s*"([a-z_]+)"/g)].map((m) => m[1])
  );
}

/** 后端默认功能开关 key（非 SQLite 初始化用，与迁移保持一致） */
function defaultFlags() {
  const start = migratePy.indexOf("DEFAULT_FEATURE_FLAGS = [");
  const end = migratePy.indexOf("\n]", start);
  const block = migratePy.slice(start, end);
  return new Set([...block.matchAll(/\("([a-z_]+)",\s*"/g)].map((m) => m[1]));
}

/** 迁移 SQL 里补登记的功能开关（SQLite 路径） */
function migrationFlags() {
  const dir = join(backendRoot, "migrations");
  const keys = new Set();
  for (const name of readdirSync(dir)) {
    if (!name.endsWith(".sql")) continue;
    const sql = readFileSync(join(dir, name), "utf8");
    if (!sql.includes("feature_flags")) continue;
    for (const m of sql.matchAll(/\('([a-z_]+)',\s*'[^']*',\s*[01],/g)) keys.add(m[1]);
  }
  return keys;
}

test("菜单入口 = 后端模块清单 = 前端映射", () => {
  const nav = navViews();
  const backend = backendModules();
  const mapping = viewModuleMap();

  const missingInView = [...nav].filter((v) => !mapping.has(v));
  assert.deepEqual(missingInView, [], "这些菜单没有 VIEW_MODULE 映射，权限关掉也不会隐藏");

  // 页面 key 与模块 key 不一定同名（fund-dca -> dca），要按映射后的模块 key 比对
  const mappedModules = new Set(mapping.values());
  const missingInBackend = [...mappedModules].filter((m) => !backend.has(m));
  assert.deepEqual(missingInBackend, [], "映射指向了后端不存在的模块，管理员页关不掉");

  const orphanBackend = [...backend].filter((m) => !mappedModules.has(m));
  assert.deepEqual(orphanBackend, [], "后端有模块但前端没有入口，管理员会看到无效开关");
});

test("模块引用的功能开关都已登记", () => {
  const known = new Set([...defaultFlags(), ...migrationFlags()]);
  const used = moduleFeatures();
  const missing = [...used].filter((k) => !known.has(k));
  assert.deepEqual(missing, [], "MODULE_FEATURE 引用了未登记的功能开关");
});

test("大盘数据已纳入两套管理", () => {
  assert.ok(backendModules().has("market"), "MODULES 缺少 market");
  assert.ok(viewModuleKeys().has("market"), "VIEW_MODULE 缺少 market");
  assert.ok(
    defaultFlags().has("market") || migrationFlags().has("market"),
    "功能开关缺少 market，接口没有 403 兜底"
  );
});
