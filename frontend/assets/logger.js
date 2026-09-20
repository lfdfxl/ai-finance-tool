/* ===========================================================================
   AI金融数据工具 —— 结构化日志
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: 无

   用途:
     前端唯一的结构化日志出口。规则: 任何被捕获的异常都必须先经过 log / logError,
     不允许出现「catch 里什么都不做」的静默吞异常。

   输出格式:
     单行 JSON, 固定字段 ts / level / event / app, 其余字段由调用方传入。
     用 JSON 而不是拼字符串的原因: 控制台可按 event 过滤, 日后接远端采集时
     不需要改动任何一个调用点。

   示例:
     log("info", "chart.rendered", { metric: "PE", points: 726 });
     logError("chart.load-failed", err, { market: "A_SHARE" });
   =========================================================================== */

/** 日志里携带的应用标识, 便于与同页面的第三方脚本日志区分。 */
const APP_NAME = "ai-finance-tool";

/**
 * @typedef {"debug"|"info"|"warn"|"error"} LogLevel
 *
 * @typedef {object} SerializedError
 * @property {string} name
 * @property {string} message
 * @property {string} [code]
 * @property {string} [requestId]
 * @property {string} [stack]
 */

/**
 * 把任意抛出物序列化成可 JSON 化的对象。
 *
 * 入参类型是 unknown 而不是 Error: 前端可以 throw 任何东西(字符串、Promise、
 * 第三方库的自定义对象), 日志必须还能出得来, 不能因为类型不符再抛一次。
 *
 * @param {unknown} err 任意抛出物
 * @returns {SerializedError} 至少含 name / message
 */
export function serializeError(err) {
  if (err instanceof Error) {
    /** @type {SerializedError} */
    const out = { name: err.name, message: err.message };
    const bag = /** @type {Record<string, unknown>} */ (/** @type {unknown} */ (err));
    if (typeof bag["code"] === "string") out.code = bag["code"];
    if (typeof bag["requestId"] === "string") out.requestId = bag["requestId"];
    if (typeof err.stack === "string") out.stack = err.stack;
    return out;
  }
  return { name: "NonError", message: String(err) };
}

/**
 * 写一条结构化日志。
 *
 * @param {LogLevel} level 日志级别
 * @param {string} event 稳定的事件名(供过滤), 建议 "<模块>.<动作>-<结果>" 形式
 * @param {Record<string, unknown>} [fields] 附加上下文, 会与固定字段合并
 * @returns {void}
 */
export function log(level, event, fields) {
  /** @type {Record<string, unknown>} */
  const line = {
    ts: new Date().toISOString(),
    level: level,
    event: event,
    app: APP_NAME
  };
  if (fields) {
    for (const key of Object.keys(fields)) line[key] = fields[key];
  }
  /** @type {string} */
  let text;
  try {
    text = JSON.stringify(line);
  } catch (e) {
    // 上下文里有循环引用等情况: 退化成不带上下文的日志, 保证日志本身不炸
    text = JSON.stringify({ ts: line["ts"], level: level, event: event, app: APP_NAME, note: "fields-serialize-failed" });
  }
  write(level, text);
}

/**
 * 记录一个异常。异常对象会被展开到 err 字段, 便于按 code 检索。
 *
 * @param {string} event 事件名
 * @param {unknown} err 被捕获的异常
 * @param {Record<string, unknown>} [fields] 附加上下文
 * @returns {void}
 */
export function logError(event, err, fields) {
  /** @type {Record<string, unknown>} */
  const merged = { err: serializeError(err) };
  if (fields) {
    for (const key of Object.keys(fields)) merged[key] = fields[key];
  }
  log("error", event, merged);
}

/**
 * 按级别选择控制台通道。
 *
 * 不用 `console[level]` 是因为动态下标在严格类型检查下失去类型信息, 而且
 * debug/info 都写 info 通道更符合浏览器控制台的折叠习惯。
 *
 * @param {LogLevel} level
 * @param {string} text
 * @returns {void}
 */
function write(level, text) {
  if (level === "error") {
    console.error(text);
  } else if (level === "warn") {
    console.warn(text);
  } else if (level === "debug") {
    console.debug(text);
  } else {
    console.info(text);
  }
}
