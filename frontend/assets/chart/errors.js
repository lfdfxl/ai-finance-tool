/* ===========================================================================
   AI金融数据工具 —— 图表模块的错误类型
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: 无

   用途:
     图表侧所有「可预期的失败」都用这里的具名错误类型抛出, 便于调用方按
     instanceof 分支处理, 也便于日志按 error.name 聚合。

   约定:
     子类一律设置 name(而不是依赖 constructor.name), 因为压缩后
     constructor.name 会被改写, 日志就失去可读性了。
   =========================================================================== */

/**
 * 图表响应结构不符合契约时抛出。
 * 触发场景: 顶层不是对象、points 不是数组、数值字段不是字符串等。
 */
export class ChartPayloadError extends Error {
  /**
   * @param {string} message 人类可读的原因
   * @param {Record<string, unknown>} [details] 出错位置等上下文, 会进日志
   */
  constructor(message, details) {
    super(message);
    this.name = "ChartPayloadError";
    this.details = details || {};
  }
}

/**
 * 注入的十进制字符串无法解析时抛出。
 *
 * 单独成类的原因: 这属于「上游数据坏了」, 与「响应结构不对」的排障方向不同,
 * 混在一起会让人误以为是前端解析逻辑有 bug。
 */
export class DecimalParseError extends Error {
  /**
   * @param {string} message 人类可读的原因
   * @param {Record<string, unknown>} [details] 出错位置等上下文
   */
  constructor(message, details) {
    super(message);
    this.name = "DecimalParseError";
    this.details = details || {};
  }
}

/**
 * 运行环境里没有 decimal.js(全局 Decimal 不存在)时抛出。
 *
 * 项目硬性要求金额/价格/PE/PB 一律用 decimal.js, 禁止退化成原生浮点,
 * 因此这里选择直接失败而不是静默降级。
 */
export class DecimalUnavailableError extends Error {
  /** @param {string} [message] 自定义文案 */
  constructor(message) {
    super(message || "decimal.js 未加载：全局 Decimal 不存在，拒绝用原生浮点替代计算");
    this.name = "DecimalUnavailableError";
  }
}
