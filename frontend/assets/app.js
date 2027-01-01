/* ===========================================================================
   AI金融数据工具 —— 前端主逻辑
   作者: WorkBuddy   创建/更新时间: 2026-09-15
   依赖: /vendor/echarts.min.js, /vendor/decimal.min.js(传统 script, 挂全局)
         本模块自身以 ES module 方式加载(见 index.html 的 type="module")

   本期范围: 股票模块 → 股价 / PE / PB 绘图
     1. 顶部 Tab: 股票 / 基金（基金净值走势与历史位置）
     2. 左下角设置按钮(占位 -> 提示"暂未开放")
     3. 二级页面左侧菜单
     4. 搜索框: A股/港股, 代码/名称/拼音首字母模糊匹配
     5. 搜索历史: 匿名 clientId 关联, 服务端去重保留 20 条, 展示最近 20 条(3 行)
     6. 时间选择: 手动起止 + 1/2/3/4/5/7/10 年快捷
     7. 三条折线同图: 股价 / PE / PB 各挂自己的 Y 轴, 因此量纲差一到两个数量级
        也都能看清走势。**只有激活指标那根轴可见**(唯一一套刻度); 激活折线用
        固定本色, 另外两条压成灰色低透明度参考线, 各自按自身区间缩放。
     8. 指标按钮: 切换"哪根轴可见 / 哪套刻度生效", 并只显示当前指标的三条
        估值线(P80/中位/P20, 三条线等距, 与板块、基金同口径)
     9. 悬停: 垂直虚线 + 日期 + 股价/PE/PB 三值(与激活指标无关, 空值显示「—」)
    10. 免责声明常驻

   分层约定:
     本文件只负责「DOM 事件 -> 状态 -> 调用渲染」; 一切需要计算的逻辑
     (Y 轴范围、估值线取舍、tooltip 内容、响应校验) 都在 assets/chart/ 下,
     以纯函数形式实现并有单元测试覆盖。改动图表行为时请优先改那些模块。

   精度约定:
     接口下发的是 Decimal 字符串, 涉及金额/价格/PE/PB 的推导与展示一律用
     decimal.js, 不做原生 JS 浮点运算。
   =========================================================================== */

import { BAND_KINDS, DEFAULT_METRIC, METRIC, TEXT } from "./chart/constants.js";
import { describeChartState, buildChartOption } from "./chart/option.js";
import { validateChartPayload } from "./chart/validate.js";
import { initPeerView, showPeerView } from "./peer.js";
import { initFundView, showFundView } from "./fund/view.js";
import { initFinanceView, showFinanceView } from "./finance.js";
import { initDividendView, showDividendView } from "./dividend.js";
import { initMarketView, showMarketView } from "./market/view.js";
import { log, logError } from "./logger.js";
import { refreshSearchStatus, setSearchLoading, setSearchTarget } from "./search-status.js";
import { initAccessView } from "./access-view.js";
import {
  readTheme, writeTheme, applyThemeToDocument,
  themeButtonLabel, nextTheme
} from "./theme.js";

(function () {
  "use strict";

  /**
   * 带 AI 上下文钩子的 window 类型。
   *
   * 本文件通过 `window.__affinContext = buildAiContext` 向 VIP AI 助手暴露
   * 页面快照（vip.js 跨脚本读取），lib.dom 的 Window 并不认识这个运行时钩子。
   * 这里在 IIFE 内用同名局部绑定把类型补全，运行时值仍是全局 window 本身：
   * 所有既有 window.xxx 用法照常工作，且钩子获得精确的函数签名。
   *
   * @type {Window & {__affinContext?: () => {text: string, meta: object}}}
   */
  var window = globalThis.window;

  /* ----------------------------------------------------------- 常量配置 */

  var API = "/api/v1";

  /**
   * 搜索历史展示条数。
   *
   * 服务端去重后保留 20 条(settings.search_history_limit 默认 20), 接口的
   * limit 上限同样是 20, 因此这里取 20 —— 把服务端记得的全显示出来。
   * 面板按 3 行排布(见 app.css 的 .history-items), 20 条刚好铺满 3 行。
   */
  // 3 行 x 8 个，占满搜索层右侧空白（与后端 search_history_limit 保持一致）
  var HISTORY_DISPLAY = 24;

  /* --------------------------------------------------------------- 状态 */

  /**
   * @typedef {object} AppState
   * @property {string} clientId
   * @property {string} adjust
   * @property {import("./chart/types.js").MetricId} activeMetric
   * @property {string|null} start
   * @property {string|null} end
   * @property {number|null} activeYears
   * @property {import("./chart/types.js").ChartStock|null} stock
   * @property {EChartsInstance|null} chart
   * @property {import("./chart/types.js").ChartPayload|null} payload
   * @property {string} market
   * @property {number|null} searchTimer
   * @property {Array<Record<string, unknown>>} searchItems
   * @property {number} focusIndex
   * @property {number} requestSeq 估值图请求序号（丢弃过期响应，避免覆盖当前标的）
   */

  /** @type {AppState} */
  var state = {
    clientId: "",
    adjust: "QFQ",
    activeMetric: DEFAULT_METRIC,
    start: null,
    end: null,
    activeYears: 3,
    stock: null,
    chart: null,
    payload: null,
    market: "ALL",
    searchTimer: null,
    searchItems: [],
    focusIndex: -1,
    requestSeq: 0
  };

  /* --------------------------------------------------------------- 工具 */

  /**
   * 按 id 取元素。
   *
   * 这里在取不到时直接抛错(fail fast), 而不是返回 null 让调用方逐个判空:
   * 这些 id 由 index.html 保证存在, 一旦改错页面结构, 希望第一次调用就炸,
   * 而不是安静地什么都不做。
   *
   * @param {string} id 元素 id
   * @returns {HTMLElement} 对应元素
   * @throws {Error} 页面缺少该 id 的元素
   */
  function el(id) {
    var node = document.getElementById(id);
    if (node === null) throw new Error("页面缺少必需的 DOM 元素：#" + id);
    return node;
  }

  /**
   * 按 id 取输入框。
   *
   * @param {string} id 元素 id
   * @returns {HTMLInputElement} 输入框
   * @throws {Error} 页面缺少该 id 的元素或类型不符
   */
  function input(id) {
    var node = el(id);
    if (!(node instanceof HTMLInputElement)) throw new Error("元素类型应为 input：#" + id);
    return node;
  }

  /**
   * 按 id 取下拉框。
   *
   * @param {string} id 元素 id
   * @returns {HTMLSelectElement} 下拉框
   * @throws {Error} 页面缺少该 id 的元素或类型不符
   */
  function select(id) {
    var node = el(id);
    if (!(node instanceof HTMLSelectElement)) throw new Error("元素类型应为 select：#" + id);
    return node;
  }

  /** 生成/读取匿名 clientId（UUID4，存 localStorage，用于关联搜索历史）。
   *  @returns {string} 客户端标识
   */
  function getClientId() {
    var KEY = "affin.clientId";
    try {
      var v = window.localStorage.getItem(KEY);
      if (v && v.length >= 8) return v;
      var id = makeUuid4();
      window.localStorage.setItem(KEY, id);
      return id;
    } catch (e) {
      // localStorage 不可用（隐私模式）时退化为会话级 ID
      log("warn", "client-id.localstorage-unavailable", { reason: "无法读写 localStorage，改用会话级 ID" });
      return makeUuid4();
    }
  }

  /** 生成 UUID4。
   *  @returns {string} UUID4 字符串
   */
  function makeUuid4() {
    if (window.crypto && window.crypto.randomUUID) return window.crypto.randomUUID();
    var s = "";
    for (var i = 0; i < 32; i++) s += Math.floor(Math.random() * 16).toString(16);
    return s.slice(0, 8) + "-" + s.slice(8, 12) + "-4" + s.slice(13, 16) +
           "-" + s.slice(16, 20) + "-" + s.slice(20, 32);
  }

  /** ISO 日期（YYYY-MM-DD）。
   *  @param {Date} d 日期
   *  @returns {string} YYYY-MM-DD
   */
  function isoDate(d) {
    var y = d.getFullYear();
    var m = String(d.getMonth() + 1).padStart(2, "0");
    var day = String(d.getDate()).padStart(2, "0");
    return y + "-" + m + "-" + day;
  }

  /** 当前 UTC 偏移分钟数（用于服务端展示换算）。
   *  @returns {number} 偏移分钟数
   */
  function tzOffsetMinutes() {
    return -new Date().getTimezoneOffset();
  }

  /** HTML 转义，防止服务端文案里的特殊字符破坏结构。
   *  @param {unknown} s 原始值
   *  @returns {string} 转义后的字符串
   */
  function esc(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  /* --------------------------------------------------------------- API */

  /**
   * 统一请求封装：解析信封、抛出业务错误。
   * 返回的是 unknown(而不是 any) —— 调用方必须先用 validateChartPayload
   * 之类的校验函数收窄, 不允许直接把未知结构喂给渲染层。
   *
   * @param {string} path 接口路径
   * @param {Record<string, string|number|null|undefined>} [params] 查询参数
   * @returns {Promise<unknown>} data 段（未经结构校验）
   */
  function apiGet(path, params) {
    var url = API + path;
    if (params) {
      var keys = Object.keys(params);
      var pairs = [];
      for (var i = 0; i < keys.length; i++) {
        var k = keys[i];
        if (k === undefined) continue;
        var v = params[k];
        if (v === undefined || v === null || v === "") continue;
        pairs.push(encodeURIComponent(k) + "=" + encodeURIComponent(String(v)));
      }
      if (pairs.length) url += "?" + pairs.join("&");
    }
    return fetch(url, { headers: { Accept: "application/json" } })
      .then(function (res) { return res.json().catch(function () { return null; }); })
      .then(function (body) {
        if (!body) throw new ApiError("INTERNAL_ERROR", "服务无响应或响应格式异常", "-");
        if (body.code !== "OK") throw new ApiError(body.code, body.message, body.requestId);
        return /** @type {unknown} */ (body.data);
      });
  }

  /**
   * 业务错误对象。
   *
   * @constructor
   * @param {string} code 后端错误码
   * @param {string} message 后端文案
   * @param {string} requestId 请求号
   */
  function ApiError(code, message, requestId) {
    this.name = "ApiError";
    this.code = code;
    this.message = message;
    this.requestId = requestId;
  }
  ApiError.prototype = Object.create(Error.prototype);

  /**
   * POST 请求封装。
   *
   * @param {string} path 接口路径
   * @param {unknown} payload 请求体
   * @returns {Promise<unknown>} data 段
   */
  function apiPost(path, payload) {
    return fetch(API + path, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(payload)
    })
      .then(function (res) { return res.json().catch(function () { return null; }); })
      .then(function (body) {
        if (!body) throw new ApiError("INTERNAL_ERROR", "服务无响应或响应格式异常", "-");
        if (body.code !== "OK") throw new ApiError(body.code, body.message, body.requestId);
        return /** @type {unknown} */ (body.data);
      });
  }

  /* ------------------------------------------------------------ 提示条 */

  /**
   * 显示提示条。
   * @param {"info"|"warn"|"error"} level 级别
   * @param {string} msg 文案
   * @returns {void}
   */
  function showAlert(level, msg) {
    var bar = el("alertBar");
    bar.className = "alert alert--" + level;
    bar.textContent = msg;
    bar.hidden = false;
  }

  /** 隐藏提示条。
   *  @returns {void}
   */
  function hideAlert() {
    var bar = el("alertBar");
    bar.hidden = true;
    bar.textContent = "";
  }

  /**
   * 把后端错误码翻译成人话。
   *
   * @param {unknown} err 异常对象
   * @returns {string} 面向用户的文案
   */
  function humanizeError(err) {
    /** @type {{code?: string, message?: string, requestId?: string}} */
    var bag = (typeof err === "object" && err !== null)
      ? /** @type {Record<string, unknown>} */ (/** @type {unknown} */ (err))
      : {};
    var code = typeof bag.code === "string" ? bag.code : "INTERNAL_ERROR";
    var message = typeof bag.message === "string" ? bag.message : "";
    var requestId = typeof bag.requestId === "string" ? bag.requestId : "";
    /** @type {Record<string, string>} 后端错误码 -> 用户文案(用 Record 声明以获得字符串下标签名) */
    var map = {
      INVALID_PARAM: "请求参数不合法，请检查时间范围与市场选择。",
      STOCK_NOT_FOUND: "未找到该证券，请确认代码或改用名称搜索。",
      NO_DATA: "该时间范围内没有数据，请调整起止日期或复权方式。",
      DATA_SOURCE_UNAVAILABLE: "数据源暂时不可用，请稍后重试。",
      RATE_LIMITED: "请求过于频繁，请稍后重试。",
      INTERNAL_ERROR: "服务内部错误，请稍后重试。"
    };
    var base = map[code] || message || "请求失败";
    if (message && code !== "INTERNAL_ERROR" && code !== "DATA_SOURCE_UNAVAILABLE") {
      base = message;
    }
    return base + (requestId && requestId !== "-" ? "（请求号 " + requestId.slice(0, 8) + "）" : "");
  }

  /* -------------------------------------------------------------- 搜索 */

  /** 绑定搜索框交互（含键盘选择与失焦收起）。
   *  @returns {void}
   */
  function bindSearch() {
    var box = input("searchInput");
    var list = el("searchList");
    var marketSel = select("marketSelect");

    box.addEventListener("input", function () {
      state.market = marketSel.value;
      var q = box.value.trim();
      window.clearTimeout(state.searchTimer === null ? undefined : state.searchTimer);
      if (!q) { closeList(); return; }
      // 300ms 防抖，避免逐字触发上游
      state.searchTimer = window.setTimeout(function () { doSearch(q); }, 300);
    });

    box.addEventListener("keydown", function (e) {
      if (list.hidden || !state.searchItems.length) return;
      if (e.key === "ArrowDown") {
        e.preventDefault();
        state.focusIndex = Math.min(state.focusIndex + 1, state.searchItems.length - 1);
        paintFocus();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        state.focusIndex = Math.max(state.focusIndex - 1, 0);
        paintFocus();
      } else if (e.key === "Enter") {
        e.preventDefault();
        var pick = state.searchItems[state.focusIndex >= 0 ? state.focusIndex : 0];
        if (pick) selectStock(pick);
      } else if (e.key === "Escape") {
        closeList();
      }
    });

    marketSel.addEventListener("change", function () {
      state.market = marketSel.value;
      var q = box.value.trim();
      if (q) doSearch(q);
    });

    document.addEventListener("click", function (e) {
      if (e.target instanceof Node && !el("searchBox").contains(e.target)) closeList();
    });
  }

  /**
   * 执行搜索。
   * @param {string} q 关键字
   * @returns {void}
   */
  function doSearch(q) {
    apiGet("/stocks/search", { q: q, market: state.market, limit: 10 })
      .then(function (data) {
        var items = readItems(data);
        state.searchItems = items;
        state.focusIndex = items.length ? 0 : -1;
        renderSearchList(q, null, readWarnings(data));
      })
      .catch(function (err) {
        state.searchItems = [];
        renderSearchList(q, err, []);
      });
  }

  /**
   * 从搜索响应里取 items 数组。响应结构未知, 因此逐层收窄。
   *
   * @param {unknown} data 接口 data 段
   * @returns {Array<Record<string, unknown>>} 条目数组
   */
  function readItems(data) {
    if (typeof data !== "object" || data === null) return [];
    var raw = /** @type {Record<string, unknown>} */ (data)["items"];
    if (!Array.isArray(raw)) return [];
    var list = /** @type {unknown[]} */ (raw);
    /** @type {Array<Record<string, unknown>>} */
    var out = [];
    for (var i = 0; i < list.length; i++) {
      var item = list[i];
      if (typeof item === "object" && item !== null) out.push(/** @type {Record<string, unknown>} */ (item));
    }
    return out;
  }

  /**
   * 读取搜索响应里的 warnings。
   *
   * @param {unknown} data 接口 data 段
   * @returns {string[]} 警告文案
   */
  function readWarnings(data) {
    if (typeof data !== "object" || data === null) return [];
    var raw = /** @type {Record<string, unknown>} */ (data)["warnings"];
    if (!Array.isArray(raw)) return [];
    var list = /** @type {unknown[]} */ (raw);
    /** @type {string[]} */
    var out = [];
    for (var i = 0; i < list.length; i++) {
      var item = list[i];
      if (typeof item === "string") out.push(item);
    }
    return out;
  }

  /**
   * 渲染搜索结果下拉。
   *
   * @param {string} q 关键字
   * @param {unknown} err 失败时的异常, 成功传 null
   * @param {string[]} warnings 服务端警告
   * @returns {void}
   */
  function renderSearchList(q, err, warnings) {
    var list = el("searchList");
    if (err) {
      logError("search.failed", err, { q: q });
      list.innerHTML = '<li class="opt-empty">搜索失败：' + esc(humanizeError(err)) + "</li>";
      list.hidden = false;
      input("searchInput").setAttribute("aria-expanded", "true");
      return;
    }
    if (!state.searchItems.length) {
      list.innerHTML = '<li class="opt-empty">未找到「' + esc(q) + '」，试试代码或拼音首字母</li>';
      list.hidden = false;
      input("searchInput").setAttribute("aria-expanded", "true");
      return;
    }
    list.innerHTML = state.searchItems.map(function (it, i) {
      var market = String(it["market"]);
      var badge = market === "HK"
        ? '<span class="badge badge--hk">港股</span>'
        : '<span class="badge badge--a">A股</span>';
      var pinyin = it["pinyin"] ? '<span class="opt-py">' + esc(it["pinyin"]) + "</span>" : "";
      return '<li role="option" data-index="' + i + '" class="' + (i === state.focusIndex ? "is-focus" : "") + '">' +
             badge +
             '<span class="opt-code">' + esc(it["code"]) + "</span>" +
             '<span class="opt-name">' + esc(it["name"]) + "</span>" + pinyin +
             "</li>";
    }).join("");
    list.hidden = false;
    input("searchInput").setAttribute("aria-expanded", "true");

    Array.from(list.querySelectorAll("li[data-index]")).forEach(function (li) {
      li.addEventListener("click", function () {
        var index = Number(li.getAttribute("data-index"));
        var item = state.searchItems[index];
        if (item) selectStock(item);
      });
    });

    if (warnings.length) showAlert("info", warnings.join("；"));
  }

  /** 刷新下拉里的选中态。
   *  @returns {void}
   */
  function paintFocus() {
    var list = el("searchList");
    Array.from(list.querySelectorAll("li[data-index]")).forEach(function (li) {
      var idx = Number(li.getAttribute("data-index"));
      li.classList.toggle("is-focus", idx === state.focusIndex);
      if (idx === state.focusIndex && li instanceof HTMLElement) {
        li.scrollIntoView({ block: "nearest" });
      }
    });
  }

  /** 收起下拉。
   *  @returns {void}
   */
  function closeList() {
    var list = el("searchList");
    list.hidden = true;
    list.innerHTML = "";
    state.focusIndex = -1;
    input("searchInput").setAttribute("aria-expanded", "false");
  }

  /**
   * 选中一只股票：落历史 + 拉图表。
   *
   * @param {Record<string, unknown>} item 搜索条目
   * @returns {void}
   */
  function selectStock(item) {
    var market = String(item["market"] || "");
    var code = String(item["code"] || "");
    var name = String(item["name"] || "");
    var currency = String(item["currency"] || "");
    if ((market !== "A_SHARE" && market !== "HK") || !code) {
      logError("search.select-rejected", new Error("搜索条目缺少必要的 market/code"), { market: market, code: code });
      showAlert("error", "该搜索结果的标的信息不完整，无法加载图表。");
      return;
    }
    state.stock = {
      market: market,
      code: code,
      name: name,
      currency: currency
    };
    // 顶栏搜索入口立即显示「正在加载 …」；页头同步切到新标的，避免加载期间仍显示上一只股票
    setSearchTarget("stock", name, code);
    renderPendingStock(state.stock);
    input("searchInput").value = code + " " + name;
    // 第二层搜索层的「已选证券」指示器（与基金模块同款）
    var picked = el("stockSelected");
    picked.className = "stock-selected is-picked";
    picked.innerHTML = esc(name) + '<span class="stock-code">' + esc(code) + " · "
      + (market === "HK" ? "港股" : "A股") + "</span>";
    closeList();
    closeSearchOverlay();

    apiPost("/search-history", {
      clientId: state.clientId,
      market: market,
      code: code,
      name: name
    })
      .then(function () { return loadHistory(); })
      .catch(function (err) {
        // 历史写入失败不影响主流程, 但必须留下日志(不允许静默吞异常)
        logError("history.write-failed", err, { code: code, market: market });
      });

    loadChart();
    // 从市场/基金等其它分组搜索选股时，直接落到个股估值视图
    if (groupOf(activeView) !== "stock") switchView("valuation-chart");
    // 用户当前若停在「财报数据」，选完股票就直接刷新该页，不用再切一次菜单
    if (activeView === "finance") showFinanceView(state.stock);
    if (activeView === "dividend") showDividendView(state.stock);
  }

  /* ---------------------------------------------------------- 搜索历史 */

  /**
   * DELETE 请求封装（删除单条搜索历史）。
   *
   * @param {string} path 接口路径
   * @param {Record<string, unknown>} params 查询参数
   * @returns {Promise<unknown>} data 段
   */
  function apiDelete(path, params) {
    var url = API + path;
    /** @type {string[]} */
    var pairs = [];
    var query = params || {};
    Object.keys(query).forEach(function (k) {
      var v = query[k];
      if (v === undefined || v === null || v === "") return;
      pairs.push(encodeURIComponent(k) + "=" + encodeURIComponent(String(v)));
    });
    if (pairs.length) url += "?" + pairs.join("&");
    return fetch(url, { method: "DELETE", headers: { Accept: "application/json" } })
      .then(function (res) { return res.json().catch(function () { return null; }); })
      .then(function (body) {
        if (!body) throw new ApiError("INTERNAL_ERROR", "服务无响应或响应格式异常", "-");
        if (body.code !== "OK") throw new ApiError(body.code, body.message, body.requestId);
        return /** @type {unknown} */ (body.data);
      });
  }

  /**
   * 拉取并渲染搜索历史。
   * @returns {Promise<void>} 完成即 resolve(失败也已降级为空列表)
   */
  function loadHistory() {
    return apiGet("/search-history", { clientId: state.clientId, limit: HISTORY_DISPLAY })
      .then(function (data) { renderHistory(readItems(data)); })
      .catch(function (err) {
        logError("history.load-failed", err, {});
        renderHistory([]);
      });
  }

  /**
   * 渲染搜索历史快捷按钮。
   *
   * @param {Array<Record<string, unknown>>} items 历史条目
   * @returns {void}
   */
  function renderHistory(items) {
    var wrap = el("historyItems");
    if (!items.length) {
      wrap.innerHTML = '<span class="history-empty">暂无记录</span>';
      return;
    }
    // chip 从 <button> 改成 <span role="button">：HTML 不允许按钮嵌套按钮，
    // 右上角的删除 × 必须是独立可点击元素。
    wrap.innerHTML = items.map(function (it, i) {
      var name = esc(it["name"]);
      return '<span class="history-chip" role="button" tabindex="0" data-index="' + i + '">'
        + name + '<span class="code">' + esc(it["code"]) + "</span>"
        + '<button type="button" class="history-del" data-del-index="' + i + '"'
        + ' aria-label="删除 ' + name + ' 这条记录" title="删除这条记录">×</button>'
        + "</span>";
    }).join("");
    Array.from(wrap.querySelectorAll(".history-chip")).forEach(function (chip) {
      chip.addEventListener("click", function (e) {
        var target = /** @type {HTMLElement} */ (e.target);
        if (target && target.classList && target.classList.contains("history-del")) return;
        pickHistory(chip);
      });
      /** @type {HTMLElement} */ (chip).addEventListener("keydown", function (e) {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          pickHistory(chip);
        }
      });
    });
    Array.from(wrap.querySelectorAll(".history-del")).forEach(function (btn) {
      btn.addEventListener("click", function (e) {
        e.stopPropagation();
        var item = items[Number(btn.getAttribute("data-del-index"))];
        if (item) deleteHistory(item, /** @type {HTMLButtonElement} */ (btn));
      });
    });

    /** @param {Element} chip chip 元素 */
    function pickHistory(chip) {
      var item = items[Number(chip.getAttribute("data-index"))];
      if (item) selectStock(item);
    }
  }

  /**
   * 删除一条搜索历史（只删当前匿名身份下的这一条）。
   *
   * @param {Record<string, unknown>} item 历史条目
   * @param {HTMLButtonElement} btn 触发删除的按钮（用于失败时恢复可点）
   * @returns {void}
   */
  function deleteHistory(item, btn) {
    btn.disabled = true;
    apiDelete("/search-history", {
      clientId: state.clientId,
      market: item["market"],
      code: item["code"]
    })
      .then(function () { return loadHistory(); })
      .catch(function (err) {
        btn.disabled = false;
        logError("history.delete-failed", err, { code: item["code"] });
        showAlert("error", "删除这条历史记录失败，请稍后重试。");
      });
  }

  /* ------------------------------------------------------------ 时间范围 */

  /** 绑定时间范围与查询按钮。
   *  @returns {void}
   */
  function bindTimeControls() {
    var startEl = input("startDate");
    var endEl = input("endDate");

    startEl.addEventListener("change", function () {
      state.start = startEl.value;
      clearQuickActive();
    });
    endEl.addEventListener("change", function () {
      state.end = endEl.value;
      clearQuickActive();
    });

    Array.from(el("quickRanges").querySelectorAll(".chip")).forEach(function (chip) {
      chip.addEventListener("click", function () {
        var years = Number(chip.getAttribute("data-years"));
        applyQuickRange(years);
      });
    });

    el("queryBtn").addEventListener("click", function () {
      if (!state.stock) {
        showAlert("warn", "请先在上方搜索并选择一只股票。");
        return;
      }
      loadChart();
    });
  }

  /**
   * 应用 N 年快捷区间（默认单位：年）。
   *
   * @param {number} years 年数
   * @returns {void}
   */
  function applyQuickRange(years) {
    var end = new Date();
    var start = new Date();
    start.setFullYear(start.getFullYear() - years);
    state.activeYears = years;
    state.start = isoDate(start);
    state.end = isoDate(end);
    input("startDate").value = state.start;
    input("endDate").value = state.end;
    markQuickActive(years);
    if (state.stock) loadChart();
  }

  /**
   * 标记当前快捷区间。
   * @param {number} years 年数
   * @returns {void}
   */
  function markQuickActive(years) {
    Array.from(el("quickRanges").querySelectorAll(".chip")).forEach(function (chip) {
      chip.classList.toggle("is-active", Number(chip.getAttribute("data-years")) === years);
    });
  }

  /** 清除快捷区间选中态。
   *  @returns {void}
   */
  function clearQuickActive() {
    state.activeYears = null;
    Array.from(el("quickRanges").querySelectorAll(".chip")).forEach(function (chip) {
      chip.classList.remove("is-active");
    });
  }

  /* ------------------------------------------------------------ 指标切换 */

  /**
   * 判断字符串是否为合法指标标识。
   *
   * @param {string|null} value 待判断值
   * @returns {value is import("./chart/types.js").MetricId} 是否合法
   */
  function isMetricId(value) {
    return value === METRIC.PRICE || value === METRIC.PE || value === METRIC.PB;
  }

  /** 绑定指标按钮。
   *  @returns {void}
   */
  function bindMetricButtons() {
    Array.from(el("metricButtons").querySelectorAll(".metric-btn")).forEach(function (btn) {
      btn.addEventListener("click", function () {
        var raw = btn.getAttribute("data-metric");
        if (!isMetricId(raw)) {
          logError("chart.metric-invalid", new Error("按钮上的 data-metric 取值非法"), { value: raw });
          return;
        }
        if (raw === state.activeMetric) return;
        applyMetric(raw, true);
      });
    });
  }

  /**
   * 切换激活指标并重绘。
   *
   * @param {import("./chart/types.js").MetricId} metric 目标指标
   * @param {boolean} smooth 是否使用合并更新(切换指标时必须, 否则会闪屏)
   * @returns {void}
   */
  function applyMetric(metric, smooth) {
    state.activeMetric = metric;
    paintMetricButtons();
    log("info", "chart.metric-changed", { metric: metric });
    // 估值带随响应一次下发(含三个指标), 切换按钮只需重绘, 不重新请求
    if (state.payload) renderChart(state.payload, smooth);
  }

  /** 同步按钮选中态。
   *  @returns {void}
   */
  function paintMetricButtons() {
    Array.from(el("metricButtons").querySelectorAll(".metric-btn")).forEach(function (btn) {
      btn.classList.toggle("is-active", btn.getAttribute("data-metric") === state.activeMetric);
    });
  }

  /**
   * 重置为默认激活指标（股价）。
   *
   * 需求: 切换股票 / 复权方式 / 时间范围时都重置。这三个操作最后都会走到
   * loadChart, 因此重置统一放在 loadChart 入口, 避免将来新增入口时漏掉。
   *
   * @returns {void}
   */
  function resetActiveMetric() {
    if (state.activeMetric === DEFAULT_METRIC) return;
    state.activeMetric = DEFAULT_METRIC;
    paintMetricButtons();
    log("info", "chart.metric-reset", { metric: DEFAULT_METRIC });
  }

  /* --------------------------------------------------------------- 图表 */

  /** 初始化 ECharts 实例。
   *  @returns {void}
   */
  function initChart() {
    state.chart = echarts.init(el("chart"), null, { renderer: "canvas" });
    /* 拖动窗口时 resize 会高频触发；120ms 尾部节流避免低配设备连续重排。
       图表实例可能尚未就绪，回调里再判一次空。 */
    /** @type {number|null} */
    var resizeTimer = null;
    window.addEventListener("resize", function () {
      if (resizeTimer !== null) clearTimeout(resizeTimer);
      resizeTimer = setTimeout(function () {
        resizeTimer = null;
        if (state.chart) state.chart.resize();
        renderRailGauge();
      }, 120);
    });
  }

  /**
   * 选中股票后立即把页头切到新标的并清空旧行情，避免等待响应时仍显示上一只股票的数据。
   * 真实数值由 renderHeader / renderSymbolOverview 在响应到达后覆盖。
   *
   * @param {import("./chart/types.js").ChartStock} stock 新选中的标的
   * @returns {void}
   */
  function renderPendingStock(stock) {
    var marketLabel = stock.market === "HK" ? "港股" : "A股";
    el("chartStockName").textContent = stock.name + "（" + stock.code + "）";
    el("chartStockMeta").textContent = marketLabel + " · 正在加载数据…";
    el("chartEmpty").hidden = true;
    el("chartsMeta").hidden = true;
    el("symName").textContent = stock.name;
    // 与 renderSymbolOverview 的展示保持一致（加载完成后同样显示 market / code）
    el("symCode").textContent = stock.market + " / " + stock.code;
    el("symPrice").textContent = "…";
    el("symChg").textContent = "";
    el("symSource").textContent = "…";
    el("symRange").textContent = "…";
    el("kpiPrice").textContent = "…";
    el("kpiPE").textContent = "…";
    el("kpiPESub").textContent = "—";
    el("kpiPB").textContent = "…";
    el("kpiPBSub").textContent = "—";
    el("kpiZone").textContent = "…";
    state.payload = null;
    var gauge = document.getElementById("railGauge");
    if (gauge) gauge.innerHTML = "";
  }

  /**
   * 拉取图表数据并渲染。
   *
   * @returns {void}
   */
  function loadChart() {
    if (!state.stock) return;
    // 切换股票 / 复权 / 时间范围都会走到这里 —— 统一重置激活指标
    resetActiveMetric();
    if (!state.start || !state.end) applyQuickRange(state.activeYears || 3);

    var seq = ++state.requestSeq;
    setLoading(true);
    hideAlert();

    var s = state.stock;
    var requestId = s.market + "/" + s.code;
    apiGet("/stocks/" + s.market + "/" + s.code + "/valuation-chart", {
      start: state.start,
      end: state.end,
      adjust: state.adjust,
      activeMetric: state.activeMetric,
      bandMethod: "QUANTILE",
      highPercentile: 0.8,
      lowPercentile: 0.2,
      tzOffsetMinutes: tzOffsetMinutes()
    })
      .then(function (data) {
        if (seq !== state.requestSeq) return;   // 丢弃过期响应，避免旧标的覆盖新标的
        // 响应结构必须先过校验: 脏数据在入口暴露, 不会带着 null 走到渲染层
        var payload = validateChartPayload(data);
        state.payload = payload;
        setLoading(false);
        renderHeader(payload);
        renderMeta(payload.meta);
        renderWarnings(payload.meta, payload.bands);
        renderChart(payload, false);
        log("info", "chart.loaded", {
          symbol: requestId,
          points: payload.points.length,
          metric: state.activeMetric
        });
      })
      .catch(function (err) {
        if (seq !== state.requestSeq) return;
        setLoading(false);
        state.payload = null;
        el("chartStockMeta").textContent =
          (s.market === "HK" ? "港股" : "A股") + " · 加载失败，请稍后重试";
        el("chartEmpty").hidden = false;
        logError("chart.load-failed", err, { symbol: requestId });
        showAlert("error", humanizeError(err));
      });
  }

  /**
   * 切换加载态。
   * @param {boolean} on 是否显示加载中
   * @returns {void}
   */
  function setLoading(on) {
    el("chartLoading").hidden = !on;
    if (on) {
      el("chartEmpty").hidden = true;
      var s = state.stock;
      el("chartLoadingText").textContent = s
        ? "正在加载 " + s.name + "（" + s.code + "）…"
        : "加载中…";
      setSearchLoading("stock", true);
    } else {
      el("chartLoadingText").textContent = "加载中…";
      setSearchLoading("stock", false);
    }
  }

  /**
   * 渲染图表头部。
   *
   * @param {import("./chart/types.js").ChartPayload} payload 已校验响应
   * @returns {void}
   */
  function renderHeader(payload) {
    var s = payload.stock;
    var marketLabel = s.market === "HK" ? "港股" : "A股";
    el("chartStockName").textContent = s.name + "（" + s.code + "）";
    el("chartStockMeta").textContent =
      marketLabel + " · " + s.currency + " · " + state.start + " ~ " + state.end;
    el("chartEmpty").hidden = true;
  }

  /**
   * 渲染口径信息条。
   *
   * @param {import("./chart/types.js").ChartMeta} meta 元信息
   * @returns {void}
   */
  function renderMeta(meta) {
    var chips = [
      ["复权", meta.adjustLabel],
      ["PE口径", meta.peDefinition],
      ["PB口径", meta.pbDefinition],
      ["估值线", bandMethodText(meta)],
      ["粒度", "PE " + granLabel(meta.peGranularity) + " · PB " + granLabel(meta.pbGranularity)],
      ["来源", sourceLabel(meta.source)],
      ["缓存", meta.fromCache ? "命中" : "回源"],
      ["最新数据日", meta.dataDate || "—"]
    ];
    var html = chips.map(function (kv) {
      return '<span class="kv"><span class="k">' + esc(kv[0]) + '</span><span class="v">' +
             esc(kv[1]) + "</span></span>";
    }).join("");
    if (meta.bandNote) {
      html += '<span class="kv"><span class="k">样本口径</span><span class="v">' +
              esc(meta.bandNote) + "</span></span>";
    }
    if (meta.isSample) {
      html += '<span class="badge badge--sample">示例数据（非真实行情）</span>';
    }
    var box = el("chartsMeta");
    box.innerHTML = html;
    box.hidden = false;
  }

  /**
   * 估值线的算法文案。
   *
   * NORMAL 口径没有分位点，不能硬套 "P80/P20"，否则图例与后端口径对不上。
   *
   * @param {import("./chart/types.js").ChartMeta} meta 元信息
   * @returns {string} 算法文案
   */
  function bandMethodText(meta) {
    if (meta.bandMethod === "NORMAL") return "均值±1.5σ";
    return "分位法 P" + percentileText(meta.highPercentile, 80) +
           "/中位/P" + percentileText(meta.lowPercentile, 20);
  }

  /**
   * 把分位字符串转成百分数文案。
   *
   * @param {string|null|undefined} raw 分位原始值, 如 "0.8"
   * @param {number} fallback 缺省时的百分数
   * @returns {string} 百分数文案
   */
  function percentileText(raw, fallback) {
    if (raw === null || raw === undefined || raw === "") return String(fallback);
    var n = Number(raw);
    if (!Number.isFinite(n)) return String(fallback);
    return String(Math.round(n * 100));
  }

  /**
   * 数据粒度文案。
   * @param {string|undefined} g 粒度标识
   * @returns {string} 中文文案
   */
  function granLabel(g) {
    return g === "REPORT_PERIOD" ? "报告期" : "日频";
  }

  /**
   * 数据来源文案。
   * @param {string|undefined} src 来源标识
   * @returns {string} 中文文案
   */
  function sourceLabel(src) {
    /** @type {Record<string, string>} 数据源标识 -> 中文文案 */
    // tencent 是东财 K 线被上游拦截时的**备用价格来源**（见后端
    // datasource/eastmoney.py 的 _TENCENT_KLINE_URL）。来源串形如
    // "tencent:kline+eastmoney:valuation"，取 ":" 前一段作为 key。
    var map = { eastmoney: "东方财富公开接口", sample: "内置示例数据",
                gfskills: "广发证券 GF Skills", tencent: "腾讯财经公开接口" };
    // split 在严格模式下返回 string|undefined, 兜底成空串后再作为下标使用。
    var key = String(src || "").split(":")[0] || "";
    return map[key] || src || "—";
  }

  /**
   * 渲染数据源层面的告警(与当前激活指标无关, 覆盖三个指标)。
   *
   * @param {import("./chart/types.js").ChartMeta} meta 元信息
   * @param {import("./chart/types.js").BandSet} bands 估值带集合
   * @returns {void}
   */
  function renderWarnings(meta, bands) {
    var msgs = [];
    if (meta.isSample) {
      msgs.push("当前为内置示例数据，非真实行情，请勿用于任何投资判断。");
    }
    if (meta.peGranularity === "UNAVAILABLE" && meta.pbGranularity === "UNAVAILABLE") {
      msgs.push("该标的暂无公开的 PE/PB 历史序列，图中仅显示股价；PE/PB 为空不补零。");
    } else {
      if (meta.peGranularity === "REPORT_PERIOD") {
        msgs.push("该标的 PE 仅有报告期数据，非报告期交易日为空白点，未做插值。");
      }
      if (meta.peGranularity === "UNAVAILABLE") {
        msgs.push("该标的 PE 暂无可用数据。");
      }
      if (meta.pbGranularity === "REPORT_PERIOD") {
        msgs.push("该标的 PB 仅有报告期数据，非报告期交易日为空白点，未做插值。");
      }
      if (meta.pbGranularity === "UNAVAILABLE") {
        msgs.push("该标的 PB 暂无可用数据。");
      }
    }
    if (bands.pe.sampleSize === 0) {
      msgs.push("PE 区间内无有效正样本（可能为亏损股），未计算 PE 估值线。");
    }
    if (bands.pb.sampleSize === 0) {
      msgs.push("PB 区间内无有效正样本，未计算 PB 估值线。");
    }
    if (msgs.length) showAlert("warn", msgs.join(" "));
  }

  /**
   * 渲染图表。
   *
   * @param {import("./chart/types.js").ChartPayload} payload 已校验响应
   * @param {boolean} smooth true 时用合并更新(切换指标: Y 轴范围与折线样式平滑过渡);
   *                         false 时整体重建(换股票/换区间: 横轴都变了, 重建更干净)
   * @returns {void}
   */
  function renderChart(payload, smooth) {
    if (!state.chart) return;
    var chartState = describeChartState(payload, state.activeMetric);
    var option = buildChartOption(payload, state.activeMetric);
    state.chart.setOption(option, { notMerge: !smooth });
    renderChartOverlay(chartState);
    renderSymbolOverview(payload);
    renderRailGauge();
  }

  /* -------------------------------------------------------- 主题 / 概览 */

  /** 当前主题（默认浅色，由 init 时从 localStorage 恢复）。 @type {import("./theme.js").Theme} */
  var currentTheme = "light";

  /**
   * 应用主题并同步按钮文案；canvas 图表需要重绘，由调用方决定是否重绘。
   * @param {import("./theme.js").Theme} theme
   * @returns {void}
   */
  function setTheme(theme) {
    currentTheme = theme;
    applyThemeToDocument(document, theme);
    writeTheme(window.localStorage, theme);
    var btn = el("themeToggle");
    if (btn) btn.textContent = themeButtonLabel(theme);
  }

  /**
   * 绑定主题按钮。样式由 CSS 变量负责，图表用 notMerge 重建以刷新 canvas 配色。
   * @returns {void}
   */
  function bindTheme() {
    setTheme(readTheme(window.localStorage));
    var btn = el("themeToggle");
    if (!btn) return;
    btn.addEventListener("click", function () {
      setTheme(nextTheme(currentTheme));
      if (state.payload) renderChart(state.payload, false);
      log("info", "theme.changed", { theme: currentTheme });
    });
  }

  /**
   * 安全取数：空值一律显示占位符，不显示 0。
   * @param {*} value
   * @returns {string}
   */
  function textOrDash(value) {
    return value === null || value === undefined || value === "" ? "—" : String(value);
  }

  /**
   * 标的头 + KPI：从已有 payload 取数，不新增接口请求。
   * @param {import("./chart/types.js").ChartPayload} payload
   * @returns {void}
   */
  function renderSymbolOverview(payload) {
    var meta = payload.meta || /** @type {any} */ ({});
    var stock = payload.stock || /** @type {any} */ ({});
    var points = payload.points || [];
    var last = points.length ? points[points.length - 1] : null;
    var bands = payload.bands || /** @type {any} */ ({});
    var pe = bands.pe || {};
    var pb = bands.pb || {};
    var price = bands.price || {};

    /**
     * @param {string} id
     * @param {string} value
     */
    function set(id, value) {
      var node = el(id);
      if (node) node.textContent = value;
    }
    set("symName", textOrDash(stock.name));
    set("symCode", (textOrDash(stock.market) + " / " + textOrDash(stock.code)).replace(/^— \/ —$/, "未选择标的"));
    set("symPrice", last ? textOrDash(last.price) : "—");
    set("symAdjust", textOrDash(meta.adjustLabel));
    set("symSource", String(meta.isSample ? "示例数据" : textOrDash(meta.source)));
    var first = points[0];
    set("symRange", first && last ? (first.date + " ~ " + last.date) : "—");
    set("kpiPrice", last ? textOrDash(last.price) : "—");
    set("kpiPriceSub", textOrDash(meta.adjustLabel));
    set("kpiPE", last ? textOrDash(last.pe) : "—");
    set("kpiPESub", "分位区间 " + textOrDash(pe.low) + " ~ " + textOrDash(pe.high));
    set("kpiPB", last ? textOrDash(last.pb) : "—");
    set("kpiPBSub", "分位区间 " + textOrDash(pb.low) + " ~ " + textOrDash(pb.high));
    set("kpiZone", textOrDash(price.high) + " / " + textOrDash(price.avg) + " / " + textOrDash(price.low));
    set("railAdjust", textOrDash(meta.adjustLabel));
  }

  /**
   * 右侧估值标尺：用当前激活指标的三线画位置条，纯 SVG，无动画。
   * @returns {void}
   */
  function renderRailGauge() {
    var svg = document.getElementById("railGauge");
    if (!svg || !state.payload) return;
    const svgEl = svg;
    /** @type {import("./chart/types.js").MetricField} */
    var field = state.activeMetric === "PE" ? "pe" : (state.activeMetric === "PB" ? "pb" : "price");
    var bands = state.payload.bands || /** @type {any} */ ({});
    var band = bands[field];
    var points = state.payload.points || [];
    if (!band || !band.high || !band.avg || !band.low || !points.length) {
      svgEl.innerHTML = "";
      return;
    }
    var last = points[points.length - 1];
    var raw = last ? last[field] : null;
    if (raw === null || raw === undefined || raw === "") {
      svgEl.innerHTML = "";
      return;
    }
    var style = getComputedStyle(document.documentElement);
    /**
     * @param {string} name
     * @returns {string}
     */
    function color(name) { return style.getPropertyValue(name).trim(); }
    var high = Number(band.high), mid = Number(band.avg), low = Number(band.low), cur = Number(raw);
    if (![high, mid, low, cur].every(function (n) { return isFinite(n); })) return;
    var ratio = high === low ? 0.5 : Math.max(0, Math.min(1, (cur - low) / (high - low)));
    var x0 = 24, x1 = 250, yTop = 20, yBot = 146;
    /**
     * @param {number} r
     * @returns {number}
     */
    function y(r) { return yBot - (yBot - yTop) * r; }
    var NS = "http://www.w3.org/2000/svg";
    /**
     * @param {string} tag
     * @param {Record<string, string|number>} attrs
     * @param {string} [text]
     * @returns {SVGElement}
     */
    function mk(tag, attrs, text) {
      var n = /** @type {SVGElement} */ (document.createElementNS(NS, tag));
      for (var k in attrs) n.setAttribute(k, String(attrs[k]));
      if (text !== undefined) n.textContent = text;
      return n;
    }
    svgEl.innerHTML = "";
    svgEl.appendChild(mk("line", { x1: x0, x2: x0, y1: yTop, y2: yBot, stroke: color("--border") }));
    /** @type {Array<[number, string, string]>} */
    var levels = [[0.9, "--c-high", "高估 " + band.high], [0.55, "--c-avg", "中位 " + band.avg],
      [0.18, "--c-low", "低估 " + band.low]];
    levels.forEach(function (b) {
      var yy = y(b[0]);
      svgEl.appendChild(mk("line", { x1: x0, x2: x1, y1: yy, y2: yy, stroke: color(b[1]), "stroke-dasharray": "4 4" }));
      svgEl.appendChild(mk("text", { x: x1 + 4, y: yy + 3, fill: color("--text-2"), "font-size": 9 }, b[2]));
    });
    svgEl.appendChild(mk("rect", { x: x0, y: yTop, width: 8, height: yBot - yTop, fill: color("--border"), rx: 1 }));
    var ry = y(ratio), accent = color("--primary");
    svgEl.appendChild(mk("rect", { x: x0, y: ry, width: 8, height: yBot - ry, fill: accent, rx: 1 }));
    svgEl.appendChild(mk("polygon", {
      points: (x0 + 12) + "," + ry + " " + (x0 + 22) + "," + (ry - 5) + " " + (x0 + 22) + "," + (ry + 5),
      fill: accent
    }));
    svgEl.appendChild(mk("text", { x: x0 + 27, y: ry + 4, fill: color("--text"), "font-size": 10.5 },
      "当前 " + raw));
  }

  /**
   * 更新图表上的角标与空态提示。
   *
   * @param {import("./chart/option.js").ChartState} chartState 图表状态
   * @returns {void}
   */
  function renderChartOverlay(chartState) {
    var hint = el("metricHint");
    hint.innerHTML = "";
    var main = document.createElement("span");
    main.className = "metric-hint__main";
    main.textContent = chartState.hint;
    hint.appendChild(main);

    if (chartState.noBand) {
      var warn = document.createElement("span");
      warn.className = "metric-hint__warn";
      warn.textContent = TEXT.noBand;
      hint.appendChild(warn);
    }

    // 当前值 / 分位 / z 值 / 样本数：只画线不给数，用户无法判断位置有多极端。
    // 后三项都必须带上样本数，否则「分位 92%」到底基于 200 个点还是 20 个点，
    // 可信度完全不同。
    var statText = bandStatText(chartState);
    if (statText !== "") {
      var stat = document.createElement("span");
      stat.className = "metric-hint__note";
      stat.textContent = statText;
      hint.appendChild(stat);
    }

    // 参考折线是按各自区间缩放画出来的, 与左侧刻度不同量纲。只要图上真有参考
    // 折线就必须说明这一点, 否则用户会把三条线的相对高度当成同一套刻度来读。
    if (chartState.referenceCount > 0) {
      var note = document.createElement("span");
      note.className = "metric-hint__note";
      note.textContent = TEXT.referenceNote;
      hint.appendChild(note);
    }
    hint.hidden = false;

    // 「该指标暂无数据」用居中提示, 但必须 pointer-events:none ——
    // 另外两条折线仍要能悬停读取真实数值。
    var noData = el("chartNoData");
    noData.textContent = TEXT.noData;
    noData.hidden = !chartState.noData;

    log("info", "chart.rendered", {
      metric: state.activeMetric,
      series: chartState.lineCount + chartState.bandCount,
      lineCount: chartState.lineCount,
      referenceCount: chartState.referenceCount,
      bandCount: chartState.bandCount,
      noData: chartState.noData,
      noBand: chartState.noBand
    });
  }

  /**
   * 拼装当前指标的位置统计文案。
   *
   * @param {import("./chart/option.js").ChartState} chartState 图表状态
   * @returns {string} 形如 "当前 12.34 · 分位 63% · z +1.24 · 样本 236"；无可用数据时为空串
   */
  function bandStatText(chartState) {
    var parts = [];
    if (chartState.bandCurrent !== null && chartState.bandCurrent !== undefined) {
      var current = Number(chartState.bandCurrent);
      if (Number.isFinite(current)) parts.push("当前 " + current.toFixed(2));
    }
    if (chartState.bandPercentile !== null && chartState.bandPercentile !== undefined) {
      var pct = Number(chartState.bandPercentile);
      if (Number.isFinite(pct)) parts.push("分位 " + Math.round(pct * 100) + "%");
    }
    if (chartState.bandZScore !== null && chartState.bandZScore !== undefined) {
      var z = Number(chartState.bandZScore);
      if (Number.isFinite(z)) parts.push("z " + (z > 0 ? "+" : "") + z.toFixed(2));
    }
    if (chartState.bandSampleSize > 0) parts.push("样本 " + chartState.bandSampleSize);
    return parts.join(" · ");
  }

  /* ------------------------------------------------------------ 全局搜索弹层 */

  /**
   * 当前视图所属的一级分组。
   * @param {string} name 视图名
   * @returns {"market"|"stock"|"fund"} 一级分组
   */
  function groupOf(name) {
    if (name === "market") return "market";
    if (name === "fund-nav" || name === "fund-dca" || name === "fund-compare") return "fund";
    return "stock";
  }

  /**
   * 同步搜索弹层里的股票/基金面板显隐。
   * @param {"stock"|"fund"} scope 搜索范围
   * @returns {void}
   */
  function setSearchScope(scope) {
    var isFund = scope === "fund";
    el("stockSearchLayer").hidden = isFund;
    el("fundSearchLayer").hidden = !isFund;
    Array.from(el("searchScope").querySelectorAll("[data-search-scope]")).forEach(function (btn) {
      var on = btn.getAttribute("data-search-scope") === scope;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", on ? "true" : "false");
    });
  }

  /**
   * 打开全局搜索弹层（股票 / 基金共用）。
   * @param {string} [scope] 可选范围（stock / fund），默认跟随当前一级导航
   * @returns {void}
   */
  function openSearchOverlay(scope) {
    el("searchOverlay").hidden = false;
    /** @type {"stock"|"fund"} */
    var target = scope === "fund" || scope === "stock"
      ? scope
      : (groupOf(activeView) === "fund" ? "fund" : "stock");
    setSearchScope(target);
    var box = target === "fund" ? el("fundSearchInput") : el("searchInput");
    window.setTimeout(function () {
      if (box instanceof HTMLInputElement) box.focus();
    }, 0);
    log("info", "search.overlay-open", { scope: target });
  }

  /**
   * 关闭全局搜索弹层。
   * @returns {void}
   */
  function closeSearchOverlay() {
    var overlay = el("searchOverlay");
    if (overlay.hidden) return;
    overlay.hidden = true;
    closeList();
  }

  /**
   * 绑定全局搜索入口、快捷键与搜索范围切换。
   * @returns {void}
   */
  function bindGlobalSearch() {
    el("globalSearchTrigger").addEventListener("click", function () { openSearchOverlay(); });
    el("searchOverlayClose").addEventListener("click", closeSearchOverlay);
    el("searchOverlayMask").addEventListener("click", closeSearchOverlay);
    el("searchScope").addEventListener("click", function (e) {
      var target = e.target instanceof Element ? e.target.closest("[data-search-scope]") : null;
      if (!target) return;
      /** @type {"stock"|"fund"} */
      var scope = target.getAttribute("data-search-scope") === "fund" ? "fund" : "stock";
      setSearchScope(scope);
      var box = scope === "fund" ? el("fundSearchInput") : el("searchInput");
      if (box instanceof HTMLInputElement) box.focus();
    });
    document.addEventListener("keydown", function (e) {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && (e.key === "k" || e.key === "K")) {
        e.preventDefault();
        if (el("searchOverlay").hidden) openSearchOverlay();
        else closeSearchOverlay();
      } else if (e.key === "Escape" && !el("searchOverlay").hidden) {
        closeSearchOverlay();
      }
    });
    // 基金模块选中基金后广播事件：统一收起弹层，并确保落在基金视图
    document.addEventListener("affin:fund-selected", function () {
      closeSearchOverlay();
      if (groupOf(activeView) !== "fund") switchView("fund-nav");
    });
  }

  /* ---------------------------------------------------------- 占位交互 */

  /** 绑定占位交互。
   *  @returns {void}
   */
  function bindPlaceholders() {
    // 一级 Tab（顶栏与移动端底部 Tab 同源）：市场 / 个股 / 基金
    Array.from(document.querySelectorAll(".tab")).forEach(function (tab) {
      tab.addEventListener("click", function () {
        switchTopTab(String(tab.getAttribute("data-tab")));
      });
    });
    Array.from(document.querySelectorAll(".mtab[data-top-tab]")).forEach(function (tab) {
      tab.addEventListener("click", function () {
        switchTopTab(String(tab.getAttribute("data-top-tab")));
      });
    });

    // 左侧二级菜单中已禁用项
    Array.from(document.querySelectorAll(".menu-item.is-disabled")).forEach(function (item) {
      item.addEventListener("click", function (e) {
        e.preventDefault();
        showAlert("info", "该功能暂未开放。");
      });
    });
  }

  /* ------------------------------------------------------------ 视图切换 */

  /**
   * 当前视图。首次打开页面默认落在「市场」（大盘），init() 里会再显式切一次。
   *
   * @type {"valuation-chart"|"market"|"finance"|"dividend"|"peer-compare"|"fund-nav"|"fund-compare"|"fund-dca"}
   */
  var activeView = "market";
  /** 个股分组上次停留的视图。 @type {string} */
  var lastStockView = "valuation-chart";
  /** 基金分组上次停留的视图。 @type {string} */
  var lastFundView = "fund-nav";

  /** 首次打开页面时展示的视图（市场 → 大盘）。 @type {string} */
  var DEFAULT_VIEW = "market";

  /**
   * 一级导航切换（市场 / 个股 / 基金），切回时恢复该分组上次的视图。
   * @param {string} name 一级分组名
   * @returns {void}
   */
  function switchTopTab(name) {
    var group = groupOf(activeView);
    if (name === "market") {
      switchView("market");
    } else if (name === "fund") {
      if (group !== "fund") switchView(lastFundView);
    } else if (group !== "stock") {
      switchView(lastStockView);
    }
  }

  /**
   * 切换左侧菜单对应的视图。
   *
   * 两个视图共用同一个 `<main>`，靠 `hidden` 互斥显示。切换到图表视图时
   * 必须重算图表尺寸 —— 容器从 `display:none` 恢复后 ECharts 拿到的是 0×0，
   * 不 resize 会画成空白（这是 ECharts 的经典坑）。
   *
   * @param {string} name 视图名
   * @returns {void}
   */
  function switchView(name) {
    if (name !== "valuation-chart" && name !== "market" && name !== "peer-compare" && name !== "finance"
        && name !== "dividend"
        && name !== "fund-nav" && name !== "fund-dca" && name !== "fund-compare") return;
    activeView = name;
    var group = groupOf(name);
    if (group === "stock") lastStockView = name;
    if (group === "fund") lastFundView = name;

    // 一级导航分组：市场 / 个股 / 基金（顶栏 Tab 与移动端底部 Tab 保持一致）
    Array.from(document.querySelectorAll(".tab")).forEach(function (tab) {
      var on = String(tab.getAttribute("data-tab")) === group;
      tab.classList.toggle("is-active", on);
      tab.setAttribute("aria-selected", on ? "true" : "false");
    });
    Array.from(document.querySelectorAll(".mtab[data-top-tab]")).forEach(function (tab) {
      var on = String(tab.getAttribute("data-top-tab")) === group;
      tab.classList.toggle("is-active", on);
      tab.setAttribute("aria-selected", on ? "true" : "false");
    });

    // 左侧菜单按一级分组切换
    el("marketMenu").hidden = group !== "market";
    el("stockMenu").hidden = group !== "stock";
    el("fundMenu").hidden = group !== "fund";

    // 移动端导航条与左侧菜单同源：窄屏只显示当前一级分组对应的那组按钮
    var mobileStockNav = document.getElementById("mobileStockNav");
    var mobileFundNav = document.getElementById("mobileFundNav");
    var mobileMarketNav = document.getElementById("mobileMarketNav");
    if (mobileStockNav) mobileStockNav.hidden = group !== "stock";
    if (mobileFundNav) mobileFundNav.hidden = group !== "fund";
    if (mobileMarketNav) mobileMarketNav.hidden = group !== "market";

    Array.from(document.querySelectorAll(".menu-item[data-view]")).forEach(function (item) {
      var isActive = item.getAttribute("data-view") === name;
      item.classList.toggle("is-active", isActive);
      if (isActive) item.setAttribute("aria-current", "page");
      else item.removeAttribute("aria-current");
    });

    el("viewChart").hidden = name !== "valuation-chart";
    el("viewMarket").hidden = name !== "market";
    el("viewPeer").hidden = name !== "peer-compare";
    el("viewFinance").hidden = name !== "finance";
    el("viewDividend").hidden = name !== "dividend";
    el("viewFund").hidden = group !== "fund";

    if (name === "peer-compare") {
      showPeerView();
    } else if (name === "market") {
      showMarketView();
    } else if (name === "finance") {
      showFinanceView(state.stock);
    } else if (name === "dividend") {
      showDividendView(state.stock);
    } else if (group === "fund") {
      // 直接把当前子视图名传下去；不要在这里把「非 dca」硬编码成 fund-nav，
      // 否则新增的「基金对比」菜单会被错误地路由到净值走势视图。
      showFundView(/** @type {"fund-nav"|"fund-dca"|"fund-compare"} */ (name));
    } else if (state.chart) {
      state.chart.resize();
    }
    refreshSearchStatus();
    log("info", "view.changed", { view: name });
  }

  /**
   * 绑定左侧二级菜单的视图切换。
   *
   * @returns {void}
   */
  function bindViewSwitch() {
    Array.from(document.querySelectorAll(".menu-item[data-view]")).forEach(function (item) {
      item.addEventListener("click", function () {
        switchView(String(item.getAttribute("data-view")));
        // 窄屏切子视图后回到顶部，避免停在上一视图的空白区；桌面保持原滚动位置
        if (window.matchMedia && window.matchMedia("(max-width: 960px)").matches) {
          window.scrollTo({ top: 0, behavior: "smooth" });
        }
      });
    });
  }

  /* ------------------------------------------------------------ 启动 */

  /**
   * 全局异常兜底。
   *
   * 目的是让「没被 catch 到的异常」也留下结构化日志, 而不是只出现在控制台的
   * 一行红字里。注意这里不吞异常: 记录之后不再做任何"修复"动作。
   *
   * @returns {void}
   */
  function bindGlobalErrorLogging() {
    window.addEventListener("error", function (event) {
      logError("window.error", /** @type {unknown} */ (event.error), {
        message: event.message,
        line: event.lineno
      });
    });
    window.addEventListener("unhandledrejection", function (event) {
      logError("window.unhandledrejection", /** @type {unknown} */ (event.reason), {});
    });
  }

  /** 启动应用。
   *  @returns {void}
   */
  function init() {
    bindGlobalErrorLogging();
    state.clientId = getClientId();
    state.adjust = select("adjustSelect").value;
    state.activeMetric = DEFAULT_METRIC;
    paintMetricButtons();

    select("adjustSelect").addEventListener("change", function () {
      state.adjust = select("adjustSelect").value;
      log("info", "chart.adjust-changed", { adjust: state.adjust });
      if (state.stock) loadChart();
    });

    initChart();
    bindTheme();
    bindSearch();
    bindTimeControls();
    bindMetricButtons();
    bindPlaceholders();
    bindGlobalSearch();
    bindViewSwitch();
    initPeerView();
    initFundView();
  initFinanceView();
  initDividendView();
  initMarketView();

    // 首次打开页面默认展示「市场」（大盘）：显式切一次，让选中态与市场数据加载
    // 都走同一套 switchView / showMarketView 逻辑；市场模块被管理员关闭时，
    // initAccessView 拿到权限配置后会自动回退到第一个仍可见的页签。
    switchView(DEFAULT_VIEW);

  initAccessView();

    applyQuickRange(3);   // 默认 3 年
    loadHistory();
    refreshSearchStatus();

    log("info", "app.started", {
      clientIdPrefix: state.clientId.slice(0, 8),
      metric: state.activeMetric,
      bandKinds: BAND_KINDS.join(",")
    });
  }

  /* --------------------------------------------- AI 助手 · 页面上下文快照 */

  /**
   * 压缩空白，避免表格里的换行把上下文撑爆。
   *
   * @param {unknown} text 原始值（DOM 的 textContent 可能为 null）
   * @returns {string} 压缩后的单行文本
   */
  function squeeze(text) {
    return String(text === null || text === undefined ? "" : text).replace(/\s+/g, " ").trim();
  }

  /**
   * 十进制字符串转数字；空值/非数字返回 null。
   *
   * @param {unknown} value 原始值
   * @returns {number|null} 数值；空值或非法值返回 null
   */
  function num(value) {
    if (value === null || value === undefined || value === "") return null;
    var n = Number(value);
    return isFinite(n) ? n : null;
  }

  /**
   * 变化百分比（保留两位小数）。
   *
   * @param {number|null} from 起始值
   * @param {number|null} to 结束值
   * @returns {number|null} 百分比；无法计算时返回 null
   */
  function changePct(from, to) {
    if (from === null || to === null || from === 0) return null;
    return Math.round((to / from - 1) * 10000) / 100;
  }

  /** 摘要块选择器：各模块把"关键数值"放在这些容器里（含最新快照）。 */
  var SUMMARY_SELECTORS = ".div-snapshot, .fin-meta, .compare-meta, .peer-sub, "
    + ".peer-badges, .chart-sub, .fund-profile-head, .dca-summary, [id$=\"Meta\"]";

  /** 当前可见的视图根节点（基金内部各 pane 由 hidden 控制，一并过滤）。 */
  function currentViewRoot() {
    var views = Array.prototype.slice.call(document.querySelectorAll("main.content .view"));
    return views.filter(function (view) { return view.offsetParent !== null; })[0] || null;
  }

  /**
   * 采集当前视图里的"关键数值"块（股息率快照、财报口径、对比摘要等）。
   *
   * 这些块往往就是页面上最显眼的数字，而它们并不在 <table> 里 ——
   * 只扫表格会让模型看不到"当前股息率"这种最关键的最新值。
   *
   * @param {Element|null} root 当前视图根节点（无可见视图时为 null）
   * @param {number} maxChars 结果文本的长度上限
   * @returns {string} 摘要文本
   */
  function collectSummaries(root, maxChars) {
    if (!root) return "";
    /** @type {Element[]} 已收录的节点，用于去重父子容器 */
    var kept = [];
    /** @type {string[]} */
    var out = [];
    Array.prototype.forEach.call(root.querySelectorAll(SUMMARY_SELECTORS), function (node) {
      if (node.offsetParent === null) return;
      var text = squeeze(node.textContent);
      if (!text) return;
      // 父容器已收录就跳过子容器，避免同一段文字重复占额度
      var duplicated = kept.some(function (other) {
        return other === node || other.contains(node) || node.contains(other);
      });
      if (duplicated) return;
      kept.push(node);
      if (text.length > 600) text = text.slice(0, 600) + "…";
      out.push("· " + text);
      if (out.join("\n").length > maxChars) return;
    });
    return out.join("\n").slice(0, maxChars);
  }

  /**
   * 判断一个表头单元格是否像时间（列名或列值都可能）。
   *
   * @param {string} text 表头单元格文本
   * @returns {boolean} 是否像时间
   */
  function looksLikeDate(text) {
    return /^\d{4}(-\d{2}(-\d{2})?)?$/.test(text)
      || /^\d{4}\s*(年|中报|年报|一季报|三季报|半年报)/.test(text)
      || /^\d{4}[-/]\d{1,2}$/.test(text);
  }

  /**
   * 表格摘要，**保证时间维度从新到旧**。
   *
   * 两种常见排布都处理：
   *   - 时间在行（首列是报告期/日期）：按该列降序后再截取，避免只抓到最旧几行；
   *   - 时间在列（财报那种"指标为行、报告期为列"）：列本身已是新→旧，
   *     截断到前若干列即可。
   * 每表最多 6 行、每行最多 10 个单元格，总长受限，防止把 32 期财报整张贴进提示词。
   *
   * @param {number} maxRowsPerTable 每张表最多保留的行数
   * @param {number} maxChars 结果文本的长度上限
   * @returns {string} 表格摘要文本
   */
  function tableDigest(maxRowsPerTable, maxChars) {
    /** @type {string[]} */
    var blocks = [];
    var tables = Array.prototype.slice.call(document.querySelectorAll("table"))
      .filter(function (table) { return table.offsetParent !== null; });
    tables.forEach(function (table) {
      if (blocks.join("\n").length > maxChars) return;
      var head = Array.prototype.slice.call(table.querySelectorAll("thead th"))
        .map(function (th) { return squeeze(th.textContent); })
        .filter(Boolean);
      var dateCols = head.filter(looksLikeDate).length;
      var rows = Array.prototype.slice.call(table.querySelectorAll("tbody tr"));
      var note = "";
      var colLimit = 10;

      if (dateCols >= 2) {
        // 时间在列：列顺序即时间顺序，保留最前面的（最新）若干列
        colLimit = 8;
        note = "（列按时间从新到旧，仅列最新 8 期）";
      } else {
        var timeIndex = head.findIndex(function (cell) {
          return /日期|时间|年度|报告期|交易日|年份/.test(cell);
        });
        if (timeIndex >= 0) {
          rows = rows.slice().sort(function (a, b) {
            var aCells = a.querySelectorAll("td");
            var bCells = b.querySelectorAll("td");
            var aText = aCells[timeIndex] ? squeeze(aCells[timeIndex].textContent) : "";
            var bText = bCells[timeIndex] ? squeeze(bCells[timeIndex].textContent) : "";
            return bText.localeCompare(aText);   // 降序：最新在前
          });
          note = "（按" + head[timeIndex] + "从新到旧）";
        }
      }

      var lines = [];
      if (head.length) lines.push(head.slice(0, colLimit).join(" | ") + note);
      rows.slice(0, maxRowsPerTable).forEach(function (tr) {
        var cells = Array.prototype.slice.call(tr.querySelectorAll("td"))
          .map(function (td) { return squeeze(td.textContent); })
          .slice(0, colLimit)
          .filter(Boolean);
        if (cells.length) lines.push(cells.join(" | "));
      });
      if (lines.length) blocks.push(lines.join("\n"));
    });
    return blocks.join("\n").slice(0, maxChars);
  }

  /** 图表摘要：只在估值绘图视图使用，避免把别处残留的 payload 混进当前页面上下文。 */
  function chartDigest() {
    var payload = state.payload;
    if (!payload || !payload.points || !payload.points.length) return "";
    var points = payload.points;
    var first = points[0];
    var last = points[points.length - 1];
    // noUncheckedIndexedAccess: 下标结果可能是 undefined，先守卫再用。
    // 用 const 固化收窄结果，回调里也保持非 undefined（var 在闭包中会放宽）。
    if (!first || !last) return "";
    const firstPoint = first;
    const lastPoint = last;
    var parts = ["区间 " + firstPoint.date + " ~ " + lastPoint.date + "（" + points.length + " 个交易日）"];
    /** @type {Array<[import("./chart/types.js").MetricField, string]>} */
    var metricPairs = [
      ["price", "收盘价"], ["pe", "PE(TTM)"], ["pb", "PB(MRQ)"]
    ];
    metricPairs.forEach(function (pair) {
      var from = num(firstPoint[pair[0]]);
      var to = num(lastPoint[pair[0]]);
      var chg = changePct(from, to);
      if (to !== null) {
        parts.push(pair[1] + " " + from + " → " + to +
          (chg === null ? "" : "（" + (chg > 0 ? "+" : "") + chg + "%）"));
      }
    });
    var bands = payload.bands || {};
    /** @type {import("./chart/types.js").MetricField} */
    var key = state.activeMetric === "PE" ? "pe" : (state.activeMetric === "PB" ? "pb" : "price");
    var band = bands[key];
    if (band && band.high) {
      parts.push("当前指标估值带 P80=" + band.high + " / 中位=" + band.avg + " / P20=" + band.low);
    }
    var meta = payload.meta || {};
    var extra = [];
    if (meta.adjustLabel) extra.push("复权 " + meta.adjustLabel);
    if (meta.dataDate) extra.push("数据日期 " + meta.dataDate);
    if (meta.isSample) extra.push("示例数据");
    if (extra.length) parts.push(extra.join("，"));
    return parts.join("；");
  }

  /** 当前页面视角（菜单 key 与中文名）。 */
  function currentView() {
    var menu = document.querySelector(".menu-item.is-active");
    var tab = document.querySelector(".tab.is-active");
    return {
      module: tab ? squeeze(tab.textContent) : "",
      viewKey: menu ? menu.getAttribute("data-view") || "" : "",
      viewName: menu ? squeeze(menu.textContent) : ""
    };
  }

  /**
   * 给 AI 助手的页面上下文快照。
   *
   * 三条硬约束（都是踩过坑后定下的）:
   *   1. **只读当前视图**：切到股息率页时，不能把估值图视图残留的 payload 带进去，
   *      否则模型拿到的是"另一个页面"的股价与估值带，答案会对不上页面；
   *   2. **时间从新到旧**：历史表格一律按时间降序后再截断，避免只把最旧几行
   *      喂给模型（曾出现"股息率明显滞后"的根因）；
   *   3. **优先最新快照**：股息率/利差这类"当前值"在摘要卡片里，不在表格里，
   *      必须单独采集，否则模型只能靠表格差值反推。
   *
   * @returns {{text: string, meta: object}} 上下文文本与简要元信息
   */
  function buildAiContext() {
    var view = currentView();
    var root = currentViewRoot();
    var lines = [];
    var title = [view.module, view.viewName].filter(Boolean).join(" · ");
    lines.push("【当前页面】" + (title || "未知"));

    if (state.stock) {
      var marketLabel = state.stock.market === "A_SHARE" ? "A股"
        : (state.stock.market === "HK" ? "港股" : state.stock.market);
      lines.push("【标的】" + state.stock.name + "（" + state.stock.code + "，" +
        marketLabel + "，" + (state.stock.currency || "") + "）");
    } else {
      var stockSelected = document.getElementById("stockSelected");
      var fundSelected = document.getElementById("fundSelected");
      var selectedText = "";
      if (fundSelected && fundSelected.offsetParent !== null) selectedText = squeeze(fundSelected.textContent);
      if (!selectedText && stockSelected) selectedText = squeeze(stockSelected.textContent);
      if (selectedText && selectedText.indexOf("尚未选择") === -1) {
        lines.push("【已选】" + selectedText);
      }
    }

    var params = [];
    var startInput = /** @type {HTMLInputElement|null} */ (document.getElementById("startDate"));
    var endInput = /** @type {HTMLInputElement|null} */ (document.getElementById("endDate"));
    if (startInput && startInput.value) params.push("起 " + startInput.value);
    if (endInput && endInput.value) params.push("止 " + endInput.value);
    var adjustLabel = state.adjust === "QFQ" ? "前复权"
      : (state.adjust === "HFQ" ? "后复权" : "不复权");
    params.push("复权 " + adjustLabel);
    var metricLabel = state.activeMetric === "PRICE" ? "股价" : state.activeMetric;
    params.push("当前指标 " + metricLabel);
    lines.push("【查询参数】" + params.join("，"));

    // 摘要卡片：股息率/利差/口径等最新值
    var summaries = collectSummaries(root, 1200);
    if (summaries) lines.push("【页面关键数值】\n" + summaries);

    // 估值图的数据摘要只在估值视图给（其它视图的 state.payload 是历史残留）
    if (view.viewKey === "valuation-chart") {
      var digest = chartDigest();
      if (digest) lines.push("【图表摘要】" + digest);
    }

    var tables = tableDigest(6, 1800);
    if (tables) lines.push("【当前页面表格（已截断，时间从新到旧）】\n" + tables);

    var text = lines.join("\n");
    if (text.length > 4000) text = text.slice(0, 4000) + "\n…（已截断）";
    return { text: text, meta: { module: view.module, view: view.viewKey, chars: text.length } };
  }

  window.__affinContext = buildAiContext;

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
