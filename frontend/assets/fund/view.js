/* ===========================================================================
   基金视图：搜索、时间区间、净值口径切换、走势图渲染
   作者: WorkBuddy  创建/更新时间: 2026-11-08

   分层约定与 app.js 一致：本文件只负责「DOM 事件 -> 状态 -> 调用渲染」，
   图形配置在 fund/option.js，响应校验在 fund/validate.js，常量在 fund/constants.js。

   刻意自包含：基金模块不依赖 app.js 的闭包内私有函数（apiGet / showAlert / el），
   顶部 Tab 切换只需调用 initFundView() 与 showFundView() 两个入口。
   =========================================================================== */

import {
  DEFAULT_NAV_TYPE,
  DEFAULT_YEARS,
  NAV_TYPE_LABEL,
  NAV_TYPE_ORDER,
  TEXT,
  ZONE_CLASS
} from "./constants.js";
import { buildFundOption, describeFundState } from "./option.js";
import { buildProfileModel } from "./profile.js";
import { initCompareView, resizeCompareCharts } from "./compare/view.js";
import { initDcaView, resizeDcaCharts, runDca } from "./dca/view.js";
import { setSearchLoading, setSearchTarget } from "../search-status.js";
import { validateFundHits, validateFundPayload, validateFundProfile } from "./validate.js";

/** @typedef {import("./types.js").FundPayload} FundPayload */
/** @typedef {import("./types.js").FundHit} FundHit */
/** @typedef {import("./types.js").FundProfile} FundProfile */
/** @typedef {import("./types.js").FundSelection} FundSelection */
/** @typedef {import("./types.js").NavType} NavType */

/**
 * 视图状态。
 *
 * @typedef {object} FundState
 * @property {FundSelection|null} fund 已选基金
 * @property {string|null} start 区间起
 * @property {string|null} end 区间止
 * @property {number|null} years 快捷年数（手动改日期后置 null）
 * @property {NavType} navType 当前口径
 * @property {EChartsInstance|null} chart 图表实例
 * @property {number|null} searchTimer 输入防抖定时器
 * @property {FundHit[]} searchItems 当前候选（下标即下拉项的 data-index）
 * @property {number} requestSeq 走势图请求序号（丢弃过期响应）
 * @property {number} profileSeq 档案请求序号
 * @property {"fund-nav"|"fund-dca"|"fund-compare"} pane 当前子视图
 */

var API = "/api/v1";

/** @type {FundState} */
var state = {
  fund: null,
  start: null,
  end: null,
  years: DEFAULT_YEARS,
  navType: DEFAULT_NAV_TYPE,
  chart: null,
  searchTimer: null,
  searchItems: [],
  requestSeq: 0,
  profileSeq: 0,
  pane: "fund-nav"
};

/**
 * 按 id 取元素，取不到直接抛（fail fast）。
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
 * 按 id 取表单控件（input / select 通用，两者都有 .value）。
 *
 * @param {string} id 元素 id
 * @returns {HTMLInputElement|HTMLSelectElement} 控件
 */
function field(id) {
  return /** @type {HTMLInputElement|HTMLSelectElement} */ (el(id));
}

/**
 * @param {unknown} v 原始值
 * @returns {string} 转义后的文本
 */
function esc(v) {
  return String(v)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

/**
 * @param {unknown} err 捕获到的错误
 * @returns {string} 可直接展示的文案
 */
function humanize(err) {
  if (err && typeof err === "object" && "message" in err
      && typeof err.message === "string" && err.message) return err.message;
  return "请求失败，请稍后重试";
}

/** 统一请求封装（与 app.js 的信封约定一致）。
 *
 * @param {string} path 接口路径
 * @param {Record<string, unknown>} [params] 查询参数
 * @returns {Promise<any>} data 段
 */
function apiGet(path, params) {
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
  return fetch(url, { headers: { Accept: "application/json" } })
    .then(function (res) { return res.json().catch(function () { return null; }); })
    .then(function (body) {
      if (!body) throw new Error("服务无响应或响应格式异常");
      if (body.code !== "OK") {
        /** @type {Error & {code?: string, requestId?: string}} */
        var e = new Error(body.message || "请求失败");
        e.code = body.code;
        e.requestId = body.requestId || "";
        throw e;
      }
      return body.data;
    });
}

/** POST 请求封装（搜索历史回写）。
 *
 * @param {string} path 接口路径
 * @param {unknown} payload 请求体
 * @returns {Promise<any>} data 段
 */
function apiPost(path, payload) {
  return fetch(API + path, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(payload)
  }).then(function (res) { return res.json().catch(function () { return null; }); })
    .then(function (body) {
      if (!body) throw new Error("服务无响应或响应格式异常");
      if (body.code !== "OK") throw new Error(body.message || "请求失败");
      return body.data;
    });
}

/** DELETE 请求封装（删除单条基金搜索历史）。
 *
 * @param {string} path 接口路径
 * @param {Record<string, unknown>} params 查询参数
 * @returns {Promise<any>} data 段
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
      if (!body) throw new Error("服务无响应或响应格式异常");
      if (body.code !== "OK") throw new Error(body.message || "请求失败");
      return body.data;
    });
}

/** 匿名 clientId：与股票模块共用同一个 localStorage key，历史都在同一身份下。 */
function getClientId() {
  var KEY = "affin.clientId";
  try {
    var v = window.localStorage.getItem(KEY);
    if (v) return v;
    var id = "cid-" + Math.random().toString(36).slice(2) + Date.now().toString(36);
    window.localStorage.setItem(KEY, id);
    return id;
  } catch (e) {
    return "session-" + Math.random().toString(36).slice(2);
  }
}

/** 从搜索历史响应里取 items 数组（结构未知，逐层收窄）。
 *
 * @param {unknown} data 响应 data 段
 * @returns {FundSelection[]} 历史项（缺 code/name 的丢弃）
 */
function readItems(data) {
  if (typeof data !== "object" || data === null) return [];
  var raw = /** @type {Record<string, unknown>} */ (data)["items"];
  if (!Array.isArray(raw)) return [];
  /** @type {FundSelection[]} */
  var out = [];
  for (var i = 0; i < raw.length; i++) {
    var item = /** @type {Record<string, unknown>} */ (raw[i]);
    if (typeof item.code === "string" && typeof item.name === "string") {
      out.push({
        code: item.code,
        name: item.name,
        category: typeof item.category === "string" ? item.category : ""
      });
    }
  }
  return out;
}

/**
 * @param {string} level alert-- 后面的级别
 * @param {string} msg 文案
 */
function showAlert(level, msg) {
  var bar = el("fundAlert");
  bar.className = "alert alert--" + level;
  bar.textContent = msg;
  bar.hidden = false;
}

function hideAlert() {
  var bar = el("fundAlert");
  bar.hidden = true;
  bar.textContent = "";
}

/**
 * @param {Date} d 日期
 * @returns {string} YYYY-MM-DD
 */
function iso(d) {
  var m = String(d.getMonth() + 1).padStart(2, "0");
  var day = String(d.getDate()).padStart(2, "0");
  return d.getFullYear() + "-" + m + "-" + day;
}

/** 按年数设置起止日期（end 为今天，与股票模块的 applyQuickRange 同口径）。
 *
 * @param {number} years 年数
 */
function applyQuickRange(years) {
  var end = new Date();
  var start = new Date(end.getFullYear(), end.getMonth(), end.getDate());
  start.setFullYear(start.getFullYear() - years);
  state.start = iso(start);
  state.end = iso(end);
  state.years = years;
  field("fundStartDate").value = state.start;
  field("fundEndDate").value = state.end;
  Array.from(el("fundQuickRanges").querySelectorAll(".chip")).forEach(function (chip) {
    chip.classList.toggle("is-active", Number(chip.getAttribute("data-years")) === years);
  });
  if (state.fund) loadChart();
}

/* ------------------------------------------------------------------ 搜索 */

function closeList() {
  var list = el("fundSearchList");
  list.hidden = true;
  list.innerHTML = "";
  el("fundSearchInput").setAttribute("aria-expanded", "false");
}

/**
 * @param {string} q 搜索词
 * @param {unknown} err 搜索失败时的错误
 * @param {string[]} warnings 告警
 * @param {number} total 命中总数（可能大于已展示条数）
 */
function renderHits(q, err, warnings, total) {
  var list = el("fundSearchList");
  if (err) {
    list.innerHTML = '<li class="opt-empty">搜索失败：' + esc(humanize(err)) + "</li>";
  } else if (!state.searchItems.length) {
    list.innerHTML = '<li class="opt-empty">未找到「' + esc(q)
      + '」，试试更短的词或多个关键词，如「白酒 指数」</li>';
  } else {
    /** @type {Record<string, string>} */
    var badgeMap = { fuzzy: "模糊命中", category: "分类命中", pinyin: "拼音命中", "pinyin-full": "拼音命中" };
    var html = state.searchItems.map(function (it, i) {
      var tag = badgeMap[it.matchType]
        ? '<span class="opt-py">' + esc(badgeMap[it.matchType]) + "</span>" : "";
      return '<li role="option" data-index="' + i + '">'
        + '<span class="badge badge--a">基金</span>'
        + '<span class="opt-code">' + esc(it.code) + "</span>"
        + '<span class="opt-name">' + esc(it.name) + "</span>"
        + (it.category ? '<span class="opt-py">' + esc(it.category) + "</span>" : "")
        + tag
        + "</li>";
    }).join("");
    // 宽泛词可能命中几百只，必须告诉用户「还有更多」，否则会以为只有这几只。
    if (total > state.searchItems.length) {
      html += '<li class="opt-empty">共匹配 ' + total + " 只，显示前 "
        + state.searchItems.length + " 只；补充关键词可缩小范围</li>";
    }
    list.innerHTML = html;
  }
  list.hidden = false;
  el("fundSearchInput").setAttribute("aria-expanded", "true");

  Array.from(list.querySelectorAll("li[data-index]")).forEach(function (li) {
    li.addEventListener("click", function () {
      var item = state.searchItems[Number(li.getAttribute("data-index"))];
      if (item) selectFund(item);
    });
  });
  if (warnings && warnings.length) showAlert("info", warnings.join("；"));
}

/** @param {string} q 搜索词 */
function doSearch(q) {
  apiGet("/funds/search", {
    q: q,
    limit: 10,
    category: field("fundCategorySelect").value || "ALL"
  })
    .then(function (data) {
      var parsed = validateFundHits(data);
      state.searchItems = parsed.items;
      renderHits(q, null, parsed.warnings, parsed.total);
    })
    .catch(function (err) {
      state.searchItems = [];
      renderHits(q, err, [], 0);
    });
}

/** @param {FundSelection} item 选中的基金 */
function selectFund(item) {
  state.fund = { code: item.code, name: item.name, category: item.category };
  // 顶栏搜索入口立即显示当前基金，加载中由 setLoading 追加进度提示
  setSearchTarget("fund", item.name, item.code);
  var box = el("fundSelected");
  box.className = "fund-selected is-picked";
  box.innerHTML = esc(item.name) + '<span class="fund-code">' + esc(item.code) + "</span>";
  el("fundName").textContent = item.name + "（" + item.code + "）";
  el("fundSub").textContent = (item.category || "公募基金") + " · 净值走势与历史位置";
  field("fundSearchInput").value = item.name;
  closeList();
  recordFundHistory(item);
  loadProfile();
  // 点选后**按当前所在子视图**直接出数据：在「净值走势」出走势图，
  // 在「模拟定投」直接跑一次回测，用户不用再点一次「查询」。
  if (state.pane === "fund-dca") runDca();
  else loadChart();
  // 通知外层（app.js）：收起全局搜索弹层，必要时切换到基金分组
  document.dispatchEvent(new CustomEvent("affin:fund-selected"));
}

/* ------------------------------------------------------------ 分类与历史 */

/** 拉取分类树并渲染到下拉（口径由后端单一真源提供）。 */
function loadCategories() {
  apiGet("/funds/categories")
    .then(function (data) {
      var groups = (data && data.groups) || [];
      var html = "";
      for (var i = 0; i < groups.length; i++) {
        var g = groups[i];
        html += '<optgroup label="' + esc(g.group) + '">';
        var items = g.items || [];
        for (var j = 0; j < items.length; j++) {
          html += '<option value="' + esc(items[j].key) + '">' + esc(items[j].label) + "</option>";
        }
        html += "</optgroup>";
      }
      var select = el("fundCategorySelect");
      select.innerHTML = html || '<option value="ALL">全部</option>';
    })
    .catch(function () {
      el("fundCategorySelect").innerHTML = '<option value="ALL">全部</option>';
    });
}

function loadFundHistory() {
  apiGet("/funds/search-history", { clientId: getClientId(), limit: 10 })
    .then(function (data) { renderFundHistory(readItems(data)); })
    .catch(function () { renderFundHistory([]); });
}

/** @param {FundSelection[]} items 历史项 */
function renderFundHistory(items) {
  var wrap = el("fundHistoryItems");
  if (!items.length) {
    wrap.innerHTML = '<span class="history-empty">暂无记录</span>';
    return;
  }
  // 与股票搜索历史一致：chip 用 span 承载，右上角挂独立的删除 ×。
  wrap.innerHTML = items.map(function (it, i) {
    var name = esc(it.name);
    return '<span class="history-chip" role="button" tabindex="0" data-index="' + i + '">'
      + name + '<span class="code">' + esc(it.code) + "</span>"
      + '<button type="button" class="history-del" data-del-index="' + i + '"'
      + ' aria-label="删除 ' + name + ' 这条记录" title="删除这条记录">×</button>'
      + "</span>";
  }).join("");
  Array.from(wrap.querySelectorAll(".history-chip")).forEach(function (chip) {
    chip.addEventListener("click", function (e) {
      var target = /** @type {HTMLElement} */ (e.target);
      if (target && target.classList && target.classList.contains("history-del")) return;
      var item = items[Number(chip.getAttribute("data-index"))];
      if (item) selectFund(item);
    });
    chip.addEventListener("keydown", function (ev) {
      var e = /** @type {KeyboardEvent} */ (ev);
      if (e.key !== "Enter" && e.key !== " ") return;
      e.preventDefault();
      var item = items[Number(chip.getAttribute("data-index"))];
      if (item) selectFund(item);
    });
  });
  Array.from(wrap.querySelectorAll(".history-del")).forEach(function (btn) {
    btn.addEventListener("click", function (e) {
      e.stopPropagation();
      var item = items[Number(btn.getAttribute("data-del-index"))];
      if (item) deleteFundHistory(item, /** @type {HTMLButtonElement} */ (btn));
    });
  });
}

/** 删除一条基金搜索历史（只删当前匿名身份下的这一只）。
 *
 * @param {FundSelection} item 历史项
 * @param {HTMLButtonElement} btn 触发删除的按钮
 */
function deleteFundHistory(item, btn) {
  btn.disabled = true;
  apiDelete("/funds/search-history", { clientId: getClientId(), code: item.code })
    .then(function () { loadFundHistory(); })
    .catch(function () {
      btn.disabled = false;
      showAlert("error", "删除这条历史记录失败，请稍后重试。");
    });
}

/** @param {FundSelection} item 选中的基金 */
function recordFundHistory(item) {
  apiPost("/funds/search-history", {
    clientId: getClientId(),
    code: item.code,
    name: item.name,
    category: item.category || ""
  }).then(function () { loadFundHistory(); }).catch(function () { /* 历史写失败不影响主流程 */ });
}

/* -------------------------------------------------------------- 档案卡 */

/** 展开 / 收起档案明细（默认收起，只留一行摘要）。
 *
 * @param {boolean} expanded 是否展开
 */
function setProfileExpanded(expanded) {
  var detail = el("fundProfileDetail");
  var btn = el("fundProfileToggle");
  detail.hidden = !expanded;
  btn.setAttribute("aria-expanded", expanded ? "true" : "false");
  btn.textContent = expanded ? "收起档案" : "展开完整档案";
}

/** @param {FundProfile} profile 已收窄的档案 */
function renderProfile(profile) {
  var model = buildProfileModel(profile);
  var card = el("fundProfileCard");
  card.hidden = false;
  el("fundProfileName").textContent = model.name;
  el("fundProfileSub").textContent = model.sub;

  var h = model.headline;
  el("fundProfileNav").innerHTML = '<span>最新单位净值</span>'
    + "<strong>" + esc(h.nav) + "</strong>"
    + (h.growth ? '<span class="is-' + esc(h.tone) + '">' + esc(h.growth) + "</span>" : "")
    + (h.date ? "<span>" + esc(h.date) + "</span>" : "");

  el("fundProfileGrid").innerHTML = model.sections.map(function (section) {
    return '<h3 class="fund-profile-section">' + esc(section.title) + "</h3>"
      + section.items.map(function (it) {
        var cls = "v" + (it.tone ? " is-" + it.tone : "") + (it.v === "—" ? " is-muted" : "");
        return '<div class="fund-kv"><span class="k">' + esc(it.k) + '</span>'
          + '<span class="' + cls + '">' + esc(it.v) + "</span></div>";
      }).join("");
  }).join("");

  var holdings = el("fundProfileHoldings");
  if (model.holdings.length) {
    holdings.hidden = false;
    holdings.innerHTML = "<span>前十大重仓股代码</span>"
      + model.holdings.map(function (code) {
        return '<span class="fund-holding-code">' + esc(code) + "</span>";
      }).join("");
  } else {
    holdings.hidden = true;
    holdings.innerHTML = "";
  }
  el("fundProfileNote").textContent = model.note;
  // 换基金时回到收起状态，避免上一只基金的明细挡住当前内容
  setProfileExpanded(false);
}

function loadProfile() {
  if (!state.fund) return;
  var code = state.fund.code;
  var seq = ++state.profileSeq;
  apiGet("/funds/" + encodeURIComponent(code) + "/profile")
    .then(function (data) {
      if (seq !== state.profileSeq) return;   // 丢弃过期响应
      renderProfile(validateFundProfile(data));
    })
    .catch(function (err) {
      if (seq !== state.profileSeq) return;
      // 档案加载失败不阻塞走势图：只隐藏卡片并提示。
      el("fundProfileCard").hidden = true;
      showAlert("warn", "基金档案加载失败：" + humanize(err));
    });
}

/* -------------------------------------------------------------- 图表渲染 */

/** @param {boolean} on 是否进入加载态 */
function setLoading(on) {
  el("fundChartLoading").hidden = !on;
  var text = el("fundChartLoadingText");
  if (on) {
    var f = state.fund;
    text.textContent = f ? "正在加载 " + f.name + "（" + f.code + "）…" : "加载中…";
    hideAlert();
  } else {
    text.textContent = "加载中…";
  }
  setSearchLoading("fund", on);
}

/** @param {FundPayload} payload 已收窄的 payload */
function renderPosition(payload) {
  var card = el("fundPositionCard");
  var p = payload.position;
  if (p.zone === "UNKNOWN" || p.currentPercentile === null) {
    card.hidden = true;
    return;
  }
  card.hidden = false;
  var zone = el("fundZone");
  zone.className = "fund-zone " + (ZONE_CLASS[p.zone] || ZONE_CLASS.UNKNOWN);
  zone.textContent = p.zoneLabel;
  el("fundPercentile").textContent = p.currentPercentile + "%";
  el("fundLatestNav").textContent =
    "最新" + (NAV_TYPE_LABEL[payload.meta.navType] || "净值") + " " + (p.latestValue || "—");
  el("fundPositionNote").textContent = (p.note || TEXT.notValuation)
    + " 注意：波动上行的趋势型资产（如红利低波指数基金）会长期处在偏高位置，"
    + "位置分位容易持续亮红灯，不能据此判断贵贱；更该参考股息率与国债利差，"
    + "本工具暂未接入该类授权数据源，故不提供，也不猜测。";
}

/** @param {FundPayload} payload 已收窄的 payload */
function renderMeta(payload) {
  var s = describeFundState(payload);
  var m = payload.meta;
  /** @type {Array<[string, string]>} */
  var pairs = [
    ["口径", m.navTypeLabel],
    ["区间", m.start + " ~ " + m.end],
    ["点位", String(s.pointCount)],
    ["分位", "P" + Number(m.lowPercentile) * 100 + " / 中位 / P" + Number(m.highPercentile) * 100],
    ["最新净值日", m.dataDate || "—"],
    ["取数", m.fromCache ? "本地缓存" : "上游回源"],
    ["来源", m.source]
  ];
  if (m.inceptionDate) pairs.push(["成立", m.inceptionDate]);
  var html = pairs.map(function (kv) {
    return '<span class="kv"><span class="k">' + esc(kv[0]) + '</span><span class="v">' + esc(kv[1]) + "</span></span>";
  }).join("");
  el("fundMetaBar").innerHTML = html;
  el("fundMetaBar").hidden = false;
  if (s.warnings.length) showAlert("warn", s.warnings.join("；"));
}

function loadChart() {
  if (!state.fund) {
    showAlert("info", "请先在上方搜索并点选一只基金");
    return;
  }
  if (!state.start || !state.end) return;
  var seq = ++state.requestSeq;
  setLoading(true);
  apiGet("/funds/" + encodeURIComponent(state.fund.code) + "/nav-chart", {
    start: state.start,
    end: state.end,
    navType: state.navType,
    highPercentile: 0.8,
    lowPercentile: 0.2
  })
    .then(function (data) {
      if (seq !== state.requestSeq) return;   // 丢弃过期响应
      var payload = validateFundPayload(data);
      renderPosition(payload);
      renderMeta(payload);
      el("fundDisclaimerNote").textContent = payload.disclaimer || TEXT.disclaimer;
      el("fundChartEmpty").hidden = payload.points.length > 0;
      if (!payload.points.length) {
        el("fundChartEmpty").textContent = TEXT.noData;
        if (state.chart) state.chart.clear();
        return;
      }
      var chart = ensureChart();
      chart.setOption(buildFundOption(payload, state.navType), { notMerge: true });
      chart.resize();
    })
    .catch(function (err) {
      if (seq !== state.requestSeq) return;
      showAlert("error", humanize(err));
      el("fundChartEmpty").hidden = false;
      el("fundChartEmpty").textContent = "加载失败：" + humanize(err);
    })
    .finally(function () {
      if (seq === state.requestSeq) setLoading(false);
    });
}

/**
 * 初始化图表（已建则复用），返回实例。
 *
 * 容器从 display:none 恢复后 ECharts 拿到的是 0×0，所以调用方必须 resize。
 *
 * @returns {EChartsInstance} 图表实例
 */
function ensureChart() {
  if (!state.chart) {
    state.chart = echarts.init(el("fundChart"), null, { renderer: "canvas" });
    window.addEventListener("resize", function () {
      if (state.chart && !el("viewFund").hidden) state.chart.resize();
    });
  }
  return state.chart;
}

/* ---------------------------------------------------------------- 初始化 */

/** 顶部 Tab 切到基金、或左侧菜单切换子视图时调用。
 *  用 data-fund-pane 标记区分「净值走势」与「模拟定投」两块内容，
 *  避免为了切视图大段搬运 DOM。
 *  @param {"fund-nav"|"fund-dca"} pane 目标子视图
 */
/** @param {"fund-nav"|"fund-dca"|"fund-compare"} pane 目标子视图 */
export function showFundView(pane) {
  var target = /** @type {"fund-nav"|"fund-dca"|"fund-compare"} */ (
    pane === "fund-dca" ? "fund-dca" : (pane === "fund-compare" ? "fund-compare" : "fund-nav")
  );
  var changed = state.pane !== target;
  state.pane = target;
  Array.from(document.querySelectorAll("[data-fund-pane]")).forEach(function (node) {
    /** @type {HTMLElement} */ (node).hidden = node.getAttribute("data-fund-pane") !== target;
  });
  if (state.chart) state.chart.resize();
  resizeDcaCharts();
  resizeCompareCharts();
  // 切到基金子视图时，若已选基金，**直接把该基金的数据呈现出来**。
  // 「基金对比」需要用户先添加至少 2 只基金，由面板自己的按钮触发，不自动跑。
  if (changed && state.fund) {
    if (target === "fund-dca") runDca();
    else if (target === "fund-nav") loadChart();
  }
  // 内容区如果已经被滚到视口外（用户先前滚到下面去了），带回内容区顶部。
  // 页面本来就在顶部时**不要动**：早先的实现把滚动目标算在搜索层自己底部，
  // 滚完搜索层只剩 12px 露在视口里，看起来就像「搜索层消失了」。
  // 判据用顶栏高度（56px）：正文区顶部被顶栏遮住才需要回滚。
  var body = document.querySelector(".body");
  if (body) {
    var rect = body.getBoundingClientRect();
    if (rect.top < 56) {
      window.scrollTo({ top: Math.max(0, rect.top + window.scrollY - 8), behavior: "smooth" });
    }
  }
}

/** 应用启动时调用一次，绑定基金视图的全部事件。 */
export function initFundView() {
  var searchInput = /** @type {HTMLInputElement} */ (el("fundSearchInput"));
  loadCategories();
  loadFundHistory();
  el("fundCategorySelect").addEventListener("change", function () {
    var q = searchInput.value.trim();
    if (q) doSearch(q);
  });
  el("fundProfileToggle").addEventListener("click", function () {
    setProfileExpanded(el("fundProfileDetail").hidden);
  });
  searchInput.addEventListener("input", function () {
    var q = searchInput.value.trim();
    if (state.searchTimer) clearTimeout(state.searchTimer);
    if (!q) { closeList(); return; }
    state.searchTimer = setTimeout(function () { doSearch(q); }, 220);
  });
  searchInput.addEventListener("keydown", function (e) {
    if (e.key === "Escape") closeList();
    var first = state.searchItems[0];
    if (e.key === "Enter" && first) selectFund(first);
  });
  document.addEventListener("click", function (e) {
    if (e.target instanceof Node && !el("fundSearchBox").contains(e.target)) closeList();
  });

  Array.from(el("fundQuickRanges").querySelectorAll(".chip")).forEach(function (chip) {
    chip.addEventListener("click", function () {
      applyQuickRange(Number(chip.getAttribute("data-years")));
    });
  });
  field("fundStartDate").addEventListener("change", function () {
    state.start = field("fundStartDate").value;
    state.years = null;
  });
  field("fundEndDate").addEventListener("change", function () {
    state.end = field("fundEndDate").value;
    state.years = null;
  });
  el("fundQueryBtn").addEventListener("click", function () { loadChart(); });

  Array.from(el("fundNavButtons").querySelectorAll(".metric-btn")).forEach(function (btn) {
    btn.addEventListener("click", function () {
      var navType = String(btn.getAttribute("data-navtype"));
      if (NAV_TYPE_ORDER.indexOf(navType) < 0 || navType === state.navType) return;
      state.navType = /** @type {NavType} */ (navType);
      Array.from(el("fundNavButtons").querySelectorAll(".metric-btn")).forEach(function (b) {
        b.classList.toggle("is-active", b === btn);
      });
      // 与股价菜单不同：分位线必须按当前口径重算，因此切换会重新取数（本地缓存命中很快）。
      if (state.fund) loadChart();
    });
  });

  applyQuickRange(DEFAULT_YEARS);
  initDcaView();
  initCompareView();
  // 初始化各子视图的显隐：只有「净值走势 / 历史位置」那组可见。
  // HTML 里 data-fund-pane 只是标记，显隐统一由 showFundView 控制。
  showFundView("fund-nav");
}
