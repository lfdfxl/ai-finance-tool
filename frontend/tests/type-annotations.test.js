/**
 * 源码结构守卫：防止 JSDoc 类型注解被注释块隔断而静默失效。
 *
 * 背景（2026-11-27）：`/** @type {AdminState} *\/` 与 `var state` 之间被插入
 * 了一段 DbConfig 的 typedef 注释后，TypeScript 判定注解没有附着到任何声明上，
 * 直接忽略它 —— 不报"注解无主"，而是让 state 退回无注解推断
 * （user → null、users → never[]），一次性产生 13 条 TS2339 / TS2322 假错，
 * 外加 9 条回调参数 TS7006。
 *
 * 这类错误 tsc 能查出来，但前提是有人跑 `npm run typecheck`。本文件用纯文本
 * 断言把"注解是否紧贴声明"固化下来，即使不装 TypeScript 也能在 `npm test`
 * 里发现退化。
 */

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const assetsDir = join(root, "assets");

/** 递归列出 assets 下所有 .js 文件（跳过 vendor）。 */
function listJs(dir) {
  const out = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) {
      if (name === "vendor" || name === "node_modules") continue;
      out.push(...listJs(full));
    } else if (name.endsWith(".js")) {
      out.push(full);
    }
  }
  return out;
}

/** 按出现顺序切出所有 JSDoc 注释块及其位置。 */
function jsdocBlocks(src) {
  const blocks = [];
  const re = /\/\*\*[\s\S]*?\*\//g;
  let m;
  while ((m = re.exec(src)) !== null) {
    blocks.push({ text: m[0], start: m.index, end: m.index + m[0].length });
  }
  return blocks;
}

test("assets 下没有「类型注解后面紧跟另一段注释」的写法", () => {
  const problems = [];
  for (const file of listJs(assetsDir)) {
    const src = readFileSync(file, "utf8");
    const blocks = jsdocBlocks(src);
    for (let i = 0; i < blocks.length - 1; i += 1) {
      const current = blocks[i];
      const next = blocks[i + 1];
      // 只关心含 `@type {` 断言（不是 @typedef / @property）的块
      if (!/@type\s*\{/.test(current.text)) continue;
      const between = src.slice(current.end, next.start);
      if (/^\s*$/.test(between)) {
        const line = src.slice(0, current.start).split("\n").length;
        problems.push(`${file}:${line} 的 @type 注解被下一段注释隔断，TypeScript 会忽略它`);
      }
    }
  }
  assert.deepEqual(problems, [], problems.join("\n"));
});

test("state 的类型注解紧贴在 var state 之前", () => {
  const adminJs = readFileSync(join(assetsDir, "admin.js"), "utf8");
  const idx = adminJs.indexOf("@type {AdminState}");
  assert.ok(idx > 0, "admin.js 里找不到 AdminState 的类型注解");
  const tail = adminJs.slice(idx);
  // 注解块结束后，第一个非空内容必须就是 var state 声明
  const afterBlock = tail.slice(tail.indexOf("*/") + 2);
  const firstStatement = afterBlock.replace(/^\s+/, "");
  assert.ok(
    firstStatement.startsWith("var state"),
    "AdminState 注解与 var state 之间不能插入注释或 typedef，否则注解会失效",
  );
});

test("AdminState 覆盖 state 对象的全部字段", () => {
  const adminJs = readFileSync(join(assetsDir, "admin.js"), "utf8");
  const typedef = adminJs.match(/@typedef \{object\} AdminState([\s\S]*?)\*\//);
  assert.ok(typedef, "缺少 AdminState typedef");
  const declared = new Set(
    [...typedef[1].matchAll(/@property\s+\{[^}]*\}\s+(\w+)/g)].map((m) => m[1]),
  );

  // 取 state 字面量的键（顶层缩进 2 空格的 `key:`）
  const literal = adminJs.match(/var state = \{([\s\S]*?)\n\};/);
  assert.ok(literal, "缺少 var state 字面量");
  const actual = new Set(
    [...literal[1].matchAll(/^ {2}(\w+):/gm)].map((m) => m[1]),
  );

  const missing = [...actual].filter((k) => !declared.has(k));
  assert.deepEqual(
    missing,
    [],
    `AdminState 缺少字段：${missing.join(", ")}（新增 state 字段时要同步补 @property，否则 tsc 会报 TS2353）`,
  );
});
