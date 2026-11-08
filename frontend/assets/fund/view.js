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
import { validateFundHits, validateFundPayload, validateFundProfile } from "./validate.js";

var API = "/api/v1";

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
  profileSeq: 0
};

function el(id) {
  var node = document.getElementById(id);
  if (node === null) throw new Error("页面缺少必需的 DOM 元素：#" + id);
  return node;
}

function esc(v) {
  return String(v)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function humanize(err) {
  if (err && typeof err.message === "string" && err.message) return err.message;
  return "请求失败，请稍后重试";
}

/** 统一请求封装（与 app.js 的信封约定一致）。 */
function apiGet(path, params) {
  var url = API + path;
  var pairs = [];
  Object.keys(params || {}).forEach(function (k) {
    var v = params[k];
    if (v === undefined || v === null || v === "") return;
    pairs.push(encodeURIComponent(k) + "=" + encodeURIComponent(String(v)));
  });
  if (pairs.length) url += "?" + pairs.join("&");
  return fetch(url, { headers: { Accept: "application/json" } })
    .then(function (res) { return res.json().catch(function () { return null; }); })
    .then(function (body) {
      if (!body) throw new Error("服务无响应或响应格式异常");
      if (body.code !== "OK") {
        var e = new Error(body.message || "请求失败");
        e.code = body.code;
        e.requestId = body.requestId || "";
        throw e;
      }
      return body.data;
    });
}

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

function iso(d) {
  var m = String(d.getMonth() + 1).padStart(2, "0");
  var day = String(d.getDate()).padStart(2, "0");
  return d.getFullYear() + "-" + m + "-" + day;
}

/** 按年数设置起止日期（end 为今天，与股票模块的 applyQuickRange 同口径）。 */
function applyQuickRange(years) {
  var end = new Date();
  var start = new Date(end.getFullYear(), end.getMonth(), end.getDate());
  start.setFullYear(start.getFullYear() - years);
  state.start = iso(start);
  state.end = iso(end);
  state.years = years;
  el("fundStartDate").value = state.start;
  el("fundEndDate").value = state.end;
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

function renderHits(q, err, warnings, total) {
  var list = el("fundSearchList");
  if (err) {
    list.innerHTML = '<li class="opt-empty">搜索失败：' + esc(humanize(err)) + "</li>";
  } else if (!state.searchItems.length) {
    list.innerHTML = '<li class="opt-empty">未找到「' + esc(q)
      + '」，试试更短的词或多个关键词，如「白酒 指数」</li>';
  } else {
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

function doSearch(q) {
  apiGet("/funds/search", { q: q, limit: 10 })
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

function selectFund(item) {
  state.fund = { code: item.code, name: item.name, category: item.category };
  var box = el("fundSelected");
  box.className = "fund-selected is-picked";
  box.innerHTML = esc(item.name) + '<span class="fund-code">' + esc(item.code) + "</span>";
  el("fundName").textContent = item.name + "（" + item.code + "）";
  el("fundSub").textContent = (item.category || "公募基金") + " · 净值走势与历史位置";
  el("fundSearchInput").value = item.name;
  closeList();
  loadProfile();
  loadChart();
}

/* -------------------------------------------------------------- 档案卡 */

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

function setLoading(on) {
  el("fundChartLoading").hidden = !on;
  if (on) hideAlert();
}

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
  el("fundPositionNote").textContent = p.note || TEXT.notValuation;
}

function renderMeta(payload) {
  var s = describeFundState(payload);
  var m = payload.meta;
  var pairs = [
    ["口径", m.navTypeLabel],
    ["区间", m.start + " ~ " + m.end],
    ["点位", String(s.pointCount)],
    ["分位", "P" + Number(m.lowPercentile) * 100 + " / P50 / P" + Number(m.highPercentile) * 100],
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
      ensureChart();
      state.chart.setOption(buildFundOption(payload, state.navType), { notMerge: true });
      state.chart.resize();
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

function ensureChart() {
  if (state.chart) return;
  state.chart = window.echarts.init(el("fundChart"), null, { renderer: "canvas" });
  window.addEventListener("resize", function () {
    if (state.chart && !el("viewFund").hidden) state.chart.resize();
  });
}

/* ---------------------------------------------------------------- 初始化 */

/** 顶部 Tab 切到基金时调用：容器从 display:none 恢复后必须重算尺寸。 */
export function showFundView() {
  if (state.chart) state.chart.resize();
}

/** 应用启动时调用一次，绑定基金视图的全部事件。 */
export function initFundView() {
  var searchInput = el("fundSearchInput");
  searchInput.addEventListener("input", function () {
    var q = searchInput.value.trim();
    if (state.searchTimer) clearTimeout(state.searchTimer);
    if (!q) { closeList(); return; }
    state.searchTimer = setTimeout(function () { doSearch(q); }, 220);
  });
  searchInput.addEventListener("keydown", function (e) {
    if (e.key === "Escape") closeList();
    if (e.key === "Enter" && state.searchItems.length) selectFund(state.searchItems[0]);
  });
  document.addEventListener("click", function (e) {
    if (e.target instanceof Node && !el("fundSearchBox").contains(e.target)) closeList();
  });

  Array.from(el("fundQuickRanges").querySelectorAll(".chip")).forEach(function (chip) {
    chip.addEventListener("click", function () {
      applyQuickRange(Number(chip.getAttribute("data-years")));
    });
  });
  el("fundStartDate").addEventListener("change", function () {
    state.start = el("fundStartDate").value;
    state.years = null;
  });
  el("fundEndDate").addEventListener("change", function () {
    state.end = el("fundEndDate").value;
    state.years = null;
  });
  el("fundQueryBtn").addEventListener("click", function () { loadChart(); });

  Array.from(el("fundNavButtons").querySelectorAll(".metric-btn")).forEach(function (btn) {
    btn.addEventListener("click", function () {
      var navType = String(btn.getAttribute("data-navtype"));
      if (NAV_TYPE_ORDER.indexOf(navType) < 0 || navType === state.navType) return;
      state.navType = navType;
      Array.from(el("fundNavButtons").querySelectorAll(".metric-btn")).forEach(function (b) {
        b.classList.toggle("is-active", b === btn);
      });
      // 与股价菜单不同：分位线必须按当前口径重算，因此切换会重新取数（本地缓存命中很快）。
      if (state.fund) loadChart();
    });
  });

  applyQuickRange(DEFAULT_YEARS);
}
