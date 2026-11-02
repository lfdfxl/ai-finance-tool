/* ===========================================================================
   ECharts 的最小环境声明（仅类型，无运行时代码）
   作者: WorkBuddy   创建/更新时间: 2026-09-15

   背景:
     vendor/echarts.min.js 以传统 <script src> 加载, 挂全局 echarts(5.6.0)。
     项目不便为前端引入任何 npm 依赖, 因此手写声明实际用到的成员。
     新增用法时同步补充声明, 让「声明与用法」不会悄悄脱节。
   =========================================================================== */

declare class EChartsInstance {
  /**
   * @param option ECharts 配置对象
   * @param opts notMerge=true 时整体重建(不做增量合并)
   */
  setOption(
    option: Record<string, unknown>,
    opts?: { notMerge?: boolean; lazyUpdate?: boolean; replaceMerge?: string[] }
  ): void;

  /** 清空当前图形（保留实例，用于「无数据」时先撤掉旧图）。 */
  clear(): void;

  resize(opts?: { width?: number; height?: number; silent?: boolean }): void;

  dispose(): void;
}

declare const echarts: {
  /**
   * @param dom 容器元素
   * @param theme 主题名, 传 null 表示默认主题
   * @param opts 渲染器选项
   */
  init(
    dom: HTMLElement,
    theme?: string | null,
    opts?: { renderer?: "canvas" | "svg" }
  ): EChartsInstance;
};
