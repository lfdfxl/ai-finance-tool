import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const adminHtml = readFileSync(join(root, "admin.html"), "utf8");
const adminJs = readFileSync(join(root, "assets/admin.js"), "utf8");

test("管理页有「备份恢复」入口与面板", () => {
  assert.match(adminHtml, /data-admin-tab="backup"[\s\S]{0,80}备份恢复/);
  assert.match(adminHtml, /id="adminTabBackup"/);
  assert.match(adminHtml, /id="cfgExportBtn"/);
  assert.match(adminHtml, /id="cfgImportFile"/);
  assert.match(adminHtml, /id="backupRunBtn"/);
  assert.match(adminHtml, /id="backupRecords"/);
});

test("备份目标覆盖 local/ftp/sftp/tftp/smb", () => {
  const select = adminHtml.match(/<select id="backupTarget">([\s\S]*?)<\/select>/);
  assert.ok(select, "缺少备份目标下拉框");
  for (const kind of ["local", "ftp", "sftp", "tftp", "smb"]) {
    assert.match(select[1], new RegExp(`value="${kind}"`), `缺少目标类型 ${kind}`);
  }
});

test("备份周期支持每日/每周/每月", () => {
  const select = adminHtml.match(/<select id="backupFrequency">([\s\S]*?)<\/select>/);
  assert.ok(select, "缺少备份周期下拉框");
  for (const freq of ["daily", "weekly", "monthly"]) {
    assert.match(select[1], new RegExp(`value="${freq}"`), `缺少周期 ${freq}`);
  }
});

test("前端调用的接口与后端路由一致", () => {
  for (const path of [
    "/admin/config/export",
    "/admin/config/preview",
    "/admin/config/import",
    "/admin/backup/settings",
    "/admin/backup/test",
    "/admin/backup/run",
    "/admin/backup/records",
    "/admin/backup/download/",
    "/admin/backup/restore",
  ]) {
    assert.ok(adminJs.includes(path), `缺少接口调用 ${path}`);
  }
});

test("导入与恢复都需要二次确认", () => {
  assert.match(adminJs, /function importConfig\(\)[\s\S]*?window\.confirm/);
  assert.match(adminJs, /function restoreBackup\([\s\S]*?window\.confirm/);
  assert.match(adminJs, /confirm:\s*"RESTORE"/);
});

test("下载带管理员令牌，不直接用裸链接", () => {
  assert.match(adminJs, /function fetchBackupBlob[\s\S]*?Authorization/);
});

test("界面不写死任何密码", () => {
  assert.ok(!/password\s*[:=]\s*["'][^"']+["']/i.test(adminJs), "脚本里不应出现字面密码");
  assert.ok(!/Root@|Postgres@|Admin@123456/.test(adminHtml), "页面里不应出现默认密码");
});
