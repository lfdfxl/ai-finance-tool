# 踩坑记录（2026-11-08 · 基金模块）

> 写给后续接手这个项目的智能体/开发者。
> 今天的教训很具体：**有些 bug 靠读代码发现不了，必须在真实浏览器里点一遍**。
> 本文里的每一条都是今天真实踩过、真实定位过、有的已修有的未修。
> 未修的条目都标注了 **【未修】**，并给出可直接照抄的修法。

---

## 一、这次没做好的地方（先说结论）

用户提了 4 条需求，我交付的版本**两处不达标**：

1. **搜索层没有真正"凌驾于左侧菜单之上"** —— 我把它从 `<main>` 里挪到了 `.app` 下（结构上对了），
   但随后加的"切换视图后自动滚动"把搜索层又滚出了视口，用户看到的还是"搜索栏没有在菜单上方"。
2. **点「模拟定投」后右侧一片空白** —— 见下面第 2 条，这是我自己的低级错误。

两个问题**都是用户截图指出、浏览器实测才定位的**。我此前的"静态推理 + 单测全绿"给出了错误的安全感。

---

## 二、`data-fund-pane` 取值不一致 → 两个面板一起被隐藏（已修）

### 现象
点左侧「模拟定投」，菜单高亮了，但右侧内容区**整块空白**：
走势图没了、定投面板也没有。DOM 快照里找不到任何一个子视图里的按钮。

### 根因
HTML 里标记属性写的是短名，JS 里比对的是长名：

```html
<!-- index.html -->
<section class="toolbar card" data-fund-pane="nav">     ← 短名
<section class="card dca-panel"        data-fund-pane="dca"> ← 短名
```
```js
// fund/view.js
var target = pane === "fund-dca" ? "fund-dca" : "fund-nav";  ← 长名
node.hidden = node.getAttribute("data-fund-pane") !== target;
```

`"nav" !== "fund-nav"` → true → 隐藏；`"dca" !== "fund-dca"` → true → 隐藏。
**两组都被判定为"不是当前视图"，于是全隐藏。**

### 修法
两侧统一成 `fund-nav` / `fund-dca`（已修），并补了一个**专门锁死两侧一致**的单测：

```js
test("data-fund-pane 的取值必须与 JS 里的子视图标识一致", () => {
  const values = [...html.matchAll(/data-fund-pane="([^"]+)"/g)].map((m) => m[1]);
  assert.deepEqual([...new Set(values)].sort(), ["fund-dca", "fund-nav"]);
  const mainView = readFileSync(join(root, "assets", "fund", "view.js"), "utf8");
  const target = mainView.match(/pane === "([^"]+)" \? "([^"]+)" : "([^"]+)"/);
  assert.ok(target);
  [target[2], target[3]].forEach((v) => {
    assert.ok(values.includes(v), "JS 里的 " + v + " 在 HTML 中没有对应的 data-fund-pane");
  });
});
```

### 教训
- **单测只断言"属性存在"是不够的**，必须断言"属性值与 JS 常量一致"。
  我原来的测试是 `assert.match(html, /data-fund-pane="nav"/)` —— 它在 bug 存在时依然通过。
- 用 HTML 属性做视图路由时，属性值应有**唯一真源**（比如都从同一常量表生成），
  不要在 HTML 和 JS 里各写一遍字符串。

---

## 三、自动滚动把目标自己滚出视口（已修）

### 现象
刷新页面后切到基金 Tab，**搜索层不见了**；左侧菜单和内容区直接顶到 topbar 下面。

### 根因（`frontend/assets/fund/view.js` → `showFundView`）
```js
var layer = el("fundSearchLayer");
if (layer && !layer.hidden) {
  var top = layer.getBoundingClientRect().bottom + window.scrollY - 12;
  window.scrollTo({ top: Math.max(0, top), behavior: "smooth" });
}
```
本意是"切换后把视线带到内容区"，但算出来的 `top` 是**文档中搜索层底部再往上 12px**，
滚动后搜索层只剩底部 12px 露在视口里 —— 看起来就是"搜索层消失了"。
（`getBoundingClientRect().bottom` 是视口坐标，加 `window.scrollY` 换算成文档坐标这一步没错，
错的是**目标点选在了搜索层自己身上**，而不是它下面的内容区。）

### 修法（已按此修复）
改成「只有正文区确实被滚走了才回滚，页面本来就在顶部时不动」：
```js
var body = document.querySelector(".body");
if (body) {
  var rect = body.getBoundingClientRect();
  if (rect.top < 56) {                       // 56 = 顶栏高度，正文区顶部被遮住才需要回滚
    window.scrollTo({ top: Math.max(0, rect.top + window.scrollY - 8), behavior: "smooth" });
  }
}
```
比"滚到 .body 顶部"更克制：**页面在顶部时完全不滚动**，避免每次切视图都晃一下。

### 教训
- 「让目标内容可见」和「让目标元素自己可见」是两件事，滚动目标点要想清楚。
- 加任何自动滚动前，先在浏览器里看一眼效果再定参数。
- 自动滚动要加**前置条件**（这里用 `rect.top < 56`），否则它会在不该动的时候也动。

---

## 三·补、新增子视图时的「四处取值一致性」（2026-11-09 追加）

给基金页加第三个子菜单「基金对比」时，差点又踩一遍第二节的坑：
子视图标识其实散落在**四个地方**，任何一处漏改都会静默出错。

| 位置 | 例子 | 漏改的后果 |
|---|---|---|
| 左侧菜单 `data-view` | `fund-compare` | 菜单点不动 |
| `app.js` 的 `switchView` 白名单 | `fund-compare` | 点击直接 `return`，什么也不发生 |
| HTML `data-fund-pane` | `fund-compare` | 面板永远显示不出来 |
| `fund/view.js` 的 `showFundView` target | `fund-compare` | 被兜底成 `fund-nav` |

更隐蔽的是：新拉的代码里 `app.js` 有一句
```js
showFundView(name === "fund-dca" ? "fund-dca" : "fund-nav");
```
它把**所有非 dca 的子视图硬编码成 fund-nav**。加第三个菜单时必须直接传 `showFundView(name)`，
否则点「基金对比」会跳到净值走势。

**做法**：把「四处取值一致」写成一个测试（见 `frontend/tests/fund-wiring.test.js`），
从 HTML 提取菜单与 pane 值、在 app.js / fund/view.js 里断言三个字面量都存在，
并额外断言 `doesNotMatch(appJs, /showFundView\(name === "fund-dca"/)`。
新增第四个子菜单时，这个测试会立刻逼着人把四处一起改完。

**教训**：视图路由这种「字符串协议」不要靠人工记忆同步，
要么用单一常量表生成，要么用测试把散落点锁死。

---

## 四、`hidden` 属性与 author 的 `display` 规则

`.view { display: flex; ... }` 这类 author 规则遇上 `element.hidden = true` 时，
到底谁赢？**实测（Chrome / 2026-11-08）：UA 的 `[hidden]` 生效，view 能正确隐藏。**
所以本项目里"用 `hidden` 属性控制视图显隐"是可靠做法，不必改成 `style.display` 手动操作。

但注意：**`.fund-layer[hidden] { display: none; }` 这条 author 规则只在你确实写了
`hidden` 属性时才起作用**，移除属性后由 `.fund-layer { display: flex }` 接管 —— 两条要成对维护。

---

## 五、FastAPI 的 `yield` 依赖清理发生在**响应发送之后**

### 现象
「POST 写搜索历史 → 紧接着 GET 读历史」返回空列表，但数据库里明明有刚写的行。

### 根因
`get_session` 是 yield 依赖，`session.commit()` 在**响应已经发给客户端之后**才执行。
客户端收到 200 就立刻发下一个请求，读到的自然是还没提交的数据。

### 修法（已修）
在 service 里显式提交（单条 insert，提前提交没有副作用）：
```python
FundSearchHistoryRepository(session).record(...)
session.commit()   # 不等请求级事务结束
```
> 股票模块的 `search_history` 有同样的竞态，本次未改（超出范围），后续要改请一并处理。

### 教训
- 「写完立刻读」这种前端最常见的交互，**后端必须显式提交**，不能依赖依赖注入的收尾。
- 读到空结果时，先查库确认「数据到底在不在」，再怀疑查询逻辑 —— 今天就是靠这一步定位的。

---

## 五·补、改完后端必须**重启服务**再验证（2026-11-15 血泪）

### 现象
用 `TestClient` 测接口全部通过、`pytest` 全绿，但用户在浏览器里点开新功能，
页面报「服务内部错误」。服务日志里是修复**之前**的那个异常。

### 根因
`TestClient` 在**当前进程内**直接 import 应用，用的是磁盘上的最新代码；
而线上 `uvicorn` 进程是在修复之前启动的，内存里还是旧代码。
两者不是同一个运行实例 —— **改完后端不重启，线上就一直跑旧代码**。

### 规则（写给以后的自己）
1. 只要动过 `backend/app/**`，交付前**必须重启服务**，然后**用真实 HTTP 请求**验证，
   不能只跑 `TestClient` / `pytest` 就宣布完成。
2. 验证顺序固定为：改代码 → `pytest` → **重启** → `curl` 真实接口 → 浏览器点一遍。
3. 前端改动不需要重启（静态文件实时读），但**要更新 `app.css?v=` 版本号**（见第三节）。

### 这次的代价
用户点开「股息率 / 利差」直接看到报错，评价「根本没法使用」——
实际功能是好的，纯粹因为少做了一次重启。

---

## 六、天天基金（pingzhongdata）相关

1. **ETF 在清单里不单列**：`fundcode_search.js` 的 `category` 实测 33 种
   （`债券型-混合二级`、`QDII-混合偏股`、`FOF-稳健型`…），ETF 与其**联接基金**混在
   `指数型-股票` 里。判定"场内 ETF"只能按**名称**：含 `ETF` 且不含 `联接`。
2. **净值时间戳是"北京时间当日 00:00"按 UTC 存**（UTC 前一天 16:00），
   解析必须 **+8h**，否则整条曲线错一天。
3. **默认用累计净值**：分红日不假跌；单位净值是申赎计价；复权净值按日增长率连乘还原，
   受上游 4 位小数四舍五入影响有约 0.07% 累积误差。
4. **`api.fund.eastmoney.com/f10/lsjz` 的 `pageSize` 被上游钉死为 20 行**，
   传 50/100/200 仍只给 20 行，`>=500` 直接返回空壳 —— 10 年数据要翻上百页，别用。
5. **货币基金报的是"每万份收益"**，没有标准净值曲线，要显式拒绝，别拿 1.0000 常数冒充。
6. **指数日线** `push2his.eastmoney.com/api/qt/stock/kline/get?secid=1.000300` 可用，
   `beg=20020101` 能拿 5304 根（2005 起），足够 MA500 预热。
   但**股债利差**要的"指数股息率 + 10Y 国债收益率"目前拿不到：
   `RPT_BOND_YIELD` / `RPT_VALUEINDEX_DET` 报表配置已失效，`100.BOND_CN10Y` 返回空。
   → **没有授权数据源就不要给这个指标，也不要拿别的口径凑**，页面上如实写明。

---

## 六·补、财报模块新增的两条坑（2026-11-15）

### 1. 缓存要「自包含」，别假设上游字段里一定有主键

第一版财报缓存只存上游 `values` 原始字典，反序列化时用 `parse_row` 从
`values["REPORT_DATE"]` 还原日期。真实上游确实有这个字段，但**测试数据没有**，
于是缓存读出来直接抛「缺少 REPORT_DATE」，表现为「明明取过数，第二次还是回源」。

修法：缓存显式写入 `reportDate` / `reportName` / `noticeDate` / `orgType` + `values`，
反序列化用专门的 `_row_from_cache`，不再依赖 values 里有什么。

**教训**：缓存是**内部数据格式**，结构要自己定义完整，不能让下游去猜上游字段是否存在。

### 2. 又踩了一次「`yield` 依赖在响应后才 commit」

`PITFALLS` 第六节记过：FastAPI 的 yield 依赖清理发生在响应发送之后。
财报缓存写完后没显式提交，导致「刚取完数立刻再请求」读不到缓存（测试直接抓到）。
修法同样是 service 内 `session.commit()`。

**教训**：这条坑**写进文档不等于不会再犯**。凡是「写缓存/写历史，紧接着可能要读」
的路径，提交动作必须放在 service 里，并且测试要覆盖「连续两次请求」。

### 3. flex 容器默认 `min-width: auto` 会把内容宽度一路顶上去

财报页 13 列 nowrap 表格曾把布局撑出视口，连带工具栏都不换行。
`overflow-x: auto` 只加在表格外层不够 —— 需要给**每一级 flex 容器**
（`.app` / `.body` / 视图容器 / 表格 wrapper）都补 `min-width: 0`，
否则 min-content 宽度会向上传播。


## 六·补二、利率/股息率数据源的坑（2026-11-15）

### 1. 「报表名猜不对」是常态，先探测再写

中债、中国货币网、东财三家试了 8 个候选入口才落地：
- 中债 `searchYc` 各种参数组合全返回 `[]`；
- 货币网收益率接口 404；
- 东财中美国债网页有**滑块验证码**（自动化访问拿不到数据）；
- 最后是 `RPTA_WEB_TREASURYYIELD` + `RPT_IMP_INTRESTRATEN` + `RPT_SHAREBONUS_DET` 三个报表。

**做法**：把候选 reportName 列成数组批量请求，只看 `success` 与 `rows` 数，
10 秒就能排除 8 个错误猜测，比逐个读文档快得多。

### 2. 字段是 EMM 编码时，必须用「数值形态」交叉验证

`RPTA_WEB_TREASURYYIELD` 返回 `EMM00588704` 这类无语义编码。判断期限归属的办法：
把 4 个值与公开曲线的候选期限组合逐一对比，看**差值是否均匀**。
- 若判为 2/5/10/30：差值 0.6~6bp，均匀 → 成立；
- 若判为 1/2/5/10：差值 1.5~39bp，递增放大 → 不成立。

**教训**：遇到编码字段，**不要按顺序猜**，要用外部已知数据做残差检验。

### 3. 同一张表混多种口径，必须找到区分字段

`RPT_IMP_INTRESTRATEN` 里 2026-11-13 出现了 **3 组**同期限数据：
SHIBOR（隔夜 1.297%）、银行间拆借（2.50%）、另一组（1.34%）。
仅靠 `REPORT_PERIOD` 完全无法区分，会把 2.5% 混进 1.3% 里。

区分维度在**其他字段**：`CURRENCY="Shibor人民币"` + `MARKET="上海银行同业拆借市场"`。
**教训**：拿到的字段值"看起来不对"时，先把整条记录的**所有字段打出来**，
答案往往在没注意的那一列（这里是 MARKET / CURRENCY / LATEST_RECORD）。

### 4. `ps` 有上限，长历史必须翻页

`RPTA_WEB_TREASURYYIELD` 传 `ps=1000/2000` 都只回 500 条。
要 10 年历史（约 2800 个交易日）必须 `p=1..6` 翻页 —— 否则只能拿到近 2 年，
用户选「10 年」时会看到一条突然截断的曲线。

### 5. 改完 CSS 一定要更新 `index.html` 里的版本号

见第三节末尾：`app.css?v=YYYYMMDDx`。这一轮又因为没更新版本号，
三张截图看起来"改了没反应"，实际是浏览器复用了旧样式表。

---

## 六·补三、股息率算错：365 天滚动窗口会把两个年度加在一起（2026-11-15）

### 现象
用户看平安银行股息率曲线，发现「突然跳到 7% 又跳回去」，怀疑数据造假。

### 根因
第一版用「除息日往前 365 天的分红之和」。平安银行的真实记录：

    2024-06-14  2023年报  0.719 元/股
    2024-10-10  2024中报  0.246 元/股
    2025-06-12  2024年报  0.362 元/股

在 **2025-06-12** 这天，365 天窗口里同时装着 **2023 年报 + 2024 中报 + 2024 年报**
= 1.327 元/股 —— 把两个年度的分红加在了一起，股息率瞬间虚高；
两天后 0.719 满 365 天被剔除，立刻掉回 5%。**一年两次分红的公司更容易踩这个坑。**

### 正确口径
按**报告期**归集年度总额，取「最近一个年报已除息的年度」：
- 2024-06-14 ~ 2025-06-11 → 2023 年度 0.719
- 2025-06-12 ~ 2026-06-11 → 2024 年度 0.246 + 0.362 = 0.608
- 2026-06-12 起 → 2025 年度 0.236 + 0.360 = 0.596

跳变只发生在年报除息日（一年一次），幅度即真实的分红变化。
修完复测：平安银行 4 年 969 个点，相邻日变化 >1pct 的只剩 **1 个**（2024-06-14
从 2.64% 跳到 7.06%），而这次跳变是**真的** —— 平安银行 2023 年度把每 10 股派息
从 2.85 元提到 7.19 元。

### 教训
1. **「过去 12 个月」不等于「一个年度」**。有中期分红的公司，12 个月里可能装进
   1.5 个年度；除息日逐年漂移还会制造空窗。按**报告期**归集才稳。
2. 用户说「数据看着不对」时，**先算一遍具体数字**（这里是 1.327 = 0.719+0.246+0.362），
   数字一摆出来就知道错在哪，比看图表猜快得多。
3. 曲线跳变未必都是 bug：真实的分红政策变化（分红率从 12% 提到 30%）也会造成台阶。
   修完之后要能**逐点解释**每一次跳变，才算修好。

---

## 七、其他零碎的坑

| 坑 | 现象 | 处理 |
|---|---|---|
| 6 位基金代码与 A 股代码段撞号 | 基金塞进 `stocks` 会污染搜索/图表/同业对比 | 独立命名空间：`funds` / `fund_nav` / `fund_nav_coverage` / `fund_profiles` / `fund_search_histories` |
| `Number(null) === 0` | 图表把「年化缺失」画成「零收益」，误导 | 取值前先挡 `null / undefined / ""` |
| 沙箱 safe-delete | `rm` 被拦 → 启动脚本自愈清理 PID 时二次失败 | 启动前先 `rm -f .run/backend.pid` |
| `pytest \| tail` | 管道的退出码是 `tail` 的，**pytest 失败也显示 0** | 用 `set -o pipefail` 并保留 `PYTEST_EXIT`，完整日志落文件 |
| 回测年化 | 「总收益 / 总投入」对定投没有意义 | 用 **XIRR**（不规则现金流内部收益率），二分法求解 |
| 分红口径 | 只有累计净值，分红日会"假跌" | 用「累计净值 − 单位净值」的**跳增**推断每份分红，阈值 0.0001 滤舍入噪声 |
| 搜索 `total` 语义 | 分类过滤后 total 含义会变 | 先按分类缩小候选池再模糊匹配，total = **该分类内的匹配数** |
| 沙箱里无法做浏览器端 ECharts SSR | 图形 option 只能靠纯函数单测覆盖 | 把 option 构建拆成纯函数（`option.js`）再单测 |

---

## 八、方法论教训（比 bug 本身更值钱）

1. **「三层结构」这种视觉关系，必须用截图确认，不能靠 DOM 顺序推断。**
   今天我把搜索层挪到了 `.app` 下（DOM 顺序确实在左侧菜单之前），
   但用户看到的仍不是那样 —— 因为滚动把它顶出了视口。
   *判据：截图里它必须在视觉上压过菜单，不是"代码里在前面"。*
2. **单测全绿 ≠ 功能可用。** 今天的 `data-fund-pane` bug 在 158 个前端用例全绿的情况下存在。
   凡是"UI 元素显隐 / 路由 / 交互"类改动，除了单测，**必须有一次真实浏览器点击**。
3. **先做一次最小可验证切片。** 改版应该在第一步就验证"新结构能渲染出来"，
   而不是一口气把搜索层、分类、历史、子视图、折叠全写完再测。
4. **用户的截图是最快的缺陷定位手段**。今天两个问题都是用户截图直接暴露的，
   而我自己读代码读了两轮都没看出来。
5. **沙箱环境**：全量 pytest 约 6~14 分钟，**放后台跑并先交付可用版本**，
   不要让用户等测试；改完后用 `pipefail` + 日志文件确认真实退出码。

---

## 九、本文档产出时的代码状态

- `data-fund-pane` 取值不一致：**已修**（见第二节）
- 自动滚动导致搜索层滚出视口：**已修**（见第三节，加了 `rect.top < 56` 前置条件）
- 后端全量测试：`381 passed`（退出码 0）
- 前端测试：`158 passed`
- 其余当日新增功能（模糊词搜索、分类搜索、基金档案卡、模拟定投与多方案对比、
  现金分红口径、期初一次性买入、机会成本基准、回撤加仓策略、多起点稳健性检验）
  均已通过真实接口与浏览器验证。

### 浏览器实测记录（Edge，2026-11-08 21:20 左右）
1. 刷新 → 点「基金」Tab：搜索层横跨全宽、压在左侧菜单之上、分类下拉与历史可见 ✔
2. 搜索「红利低波」→ 点选「红利低波ETF万家 158023」：档案卡折叠成一行、历史新增该条 ✔
3. 点左侧「模拟定投」：菜单高亮、走势图组隐藏、**定投面板出现且自动跑完 7 个方案**，
   资产状态卡 / 机会成本基准 / 对比结论 / 结果表全部渲染 ✔
4. 点回「净值走势 / 历史位置」：时间控件与图表区恢复、定投面板隐藏 ✔

### 仍未处理的已知点（不影响主流程）
- 当期初一次性买入与定额方案**投入期数差异很大**时（例如基金历史只有 3 个月，
  但一次性金额按「年度预算 × 5 年」折算），表格里两者的「累计投入」差一个数量级。
  收益率本身仍可比，但绝对收益不可比。若要更严谨，可让 LUMP_SUM 的金额
  自动取「同期第一个定额方案的实际总投入」。
- 结果表列较多，窄屏需要横向滚动（`overflow-x: auto`），未做列冻结。

---

## 十、双端口隔离与 Windows 启停脚本（2026-11-22）

### 1. bat 文件必须纯 ASCII —— 一个中文注释毁掉整个脚本
**现象**：`start.bat` / `stop.bat` 里我加了中文注释和中文 echo，运行时报
`'ORLEVEL' 不是内部或外部命令`，随后一堆乱码也被当命令执行，但退出码还是 0。
**根因**：这两个 bat 文件是 UTF-8 编码，而中文 Windows 的 cmd 用代码页 936（GBK）解读，
中文注释/提示字节被错解成命令。更隐蔽的是 REM 注释里写 `%ERRORLEVEL%`，
`%变量%` 在 REM 里**仍会被展开**，进一步引发解析异常。
**修法**：bat 文件一律纯 ASCII（原文件头部就写明 "deliberately ASCII-only"）；
中文提示写进 UTF-8 BOM 的 `.ps1`。改完用 `grep -P '[^\x00-\x7F]' *.bat` 确认无残留。

### 2. 括号块里的 `%ERRORLEVEL%` / `%VAR%` 是延迟展开陷阱
**现象**：`start.bat` 默认启动两个实例，第二个（admin）总是不启动；
输出里只看到 public 的日志被打印两遍（其实是同一个实例在两处打印模式行）。
**根因**：`if defined X ( call... & set "RC=%ERRORLEVEL%" & if "%RC%"=="0" (...))`
整块在进入时一次性展开，`%RC%` 还是进入块前的值（空），
条件永假，第二个实例被静默跳过。
**修法**：不用括号块包"多次调用 + 退出码判断"，改用 `goto :label` 顺序执行，
每次调用后立刻能读到最新 `ERRORLEVEL`。stop.bat 同理。

### 3. 计划任务的作业对象(Job Object)会让 HTTP 派生进程被连带清理
**现象**：管理页服务控制用 `Popen` 派生 `restart.bat` 重启，接口返回成功，
8848 短暂恢复后**又掉线**；或停掉全部后两个端口都没了。
**根因**：服务由计划任务 `AI-Finance-Tool-Backend` 托管，进程在 Job Object 内；
HTTP 工作线程（admin 进程，也在 Job 内）派生的任何新进程都继承该 Job，
父请求结束或父实例被停时，新进程被系统连带清理。
从工具会话直接 `start.bat` 起的进程同样会在会话结束时被清理（老问题）。
**修法（最终）**：服务控制的执行链改为
`HTTP → powershell → WMI(Win32_Process.Create) → restart-task.ps1 → Stop/Start-ScheduledTask`。
关键点：WMI 创建的进程父进程是 `wmiprvse.exe`（系统服务），**不在 admin 的 Job 内**，
所以它能安全地停掉 admin 后再由 Task Scheduler 服务重新拉起两个实例，
进程生命周期与 HTTP 请求彻底解耦。
中间踩过的坑：曾改成"只重启 public、不碰 admin"想保住 Job，但 public 仍由 HTTP 线程派生，
照样被清理 —— 光避开 admin 不够，必须让执行重启的进程脱离整个 Job。
实测最终方案：触发后等 20 秒双端口仍健康，`service-control.log` 记录 `task restarted OK`。

### 4. 双端口隔离要做在后端路由层，不是前端藏按钮
普通页移除管理员 DOM 只是体验层；真正的隔离是：
① 管理路由只在 `ACCESS_MODE=admin` 时 `include_router`（public 上路径直接 404）；
② `deps.bearer_token()` 在 public 模式恒返回 None，拿到管理员令牌也无法在 8848 越权。
两者缺一不可，缺② 就能靠令牌绕过。测试 `test_port_isolation.py` 覆盖了这两条。

### 5. 分表存放的账号，令牌必须带类型标记（否则 uid 撞号 = 越权）
**现象**：VIP 用户与管理员分两张表（`vip_users` / `users`），两边 id 都从 1 自增。
最初 VIP 令牌只带 `{uid, role}`，`AccessService.current()` 拿 uid 去 `users` 表查 ——
VIP 的 1 号账号会直接命中 1 号管理员，等于发一张管理员通行证。
**根因**：分表只是存储隔离，**鉴权入口没隔离**。令牌里缺"我来自哪张表"的信息，
任何按 uid 跨表查询的地方都会串号。
**修法**：VIP 令牌 claims 加 `typ=vip`；管理员链路 `current()` 见 `typ=vip` 直接返回 None，
VIP 链路要求 `typ==vip`。两套令牌互不通用（实测 VIP 令牌打 `/admin/**` 与 `/auth/me` 均 401，
管理员令牌打 `/vip/**` 也 401）。新增分表账号体系时，**第一步就定令牌类型字段**，
不要等出问题再补。

### 6. 配额要"原子扣减 + 失败回退"，否则用户会为失败调用买单
`SELECT quota_used` 判断再 `UPDATE +1` 的写法在并发下会同时通过校验；
正确做法是条件更新 `UPDATE ... WHERE quota_used < quota_total`，看 `rowcount`。
另外上游失败（超时、4xx、空回复）必须回退额度并记一条 ERROR 流水 ——
否则用户点了五次失败一次不剩。上游**未配置**时更要直接拒绝且不扣次数。

### 7. 厂商 API Key 落库：可逆加密 + 只回显末四位
管理员要填 Key，就必须能取出来调厂商 —— 所以既不能明文存，也不能只存哈希。
做法：`AUTH_SECRET_KEY` 派生密钥（HMAC-SHA256）→ CTR 风格 keystream 异或 →
HMAC 校验，密文形如 `v1$nonce$cipher$tag`（标准库实现，不引 cryptography）。
好处：单独拿到 .db 解不开；被篡改或密钥变更时校验失败，直接提示"重新填写"而不是
把乱码当 Key 发出去。配套约定：更新配置时 `apiKey` 传空字符串 = 沿用原密钥，
出参永远只有 `••••1234`，前端输入框 `type=password` 且不写 storage。

### 8. 不同厂商有同名模型，模型表的主键不能直接存上游模型名
`qwen-plus` 同时存在于阿里百炼和硅基流动，若用上游模型名当主键，
第二家就插不进去（或覆盖第一家的授权）。解法：`model_key` 作全局唯一的**授权标识**，
冲突时加 `#<providerId>` 后缀；真正发给厂商的名字单独存 `upstream_model`。
调用链路里务必用 `upstream_model`，授权/配额/流水里用 `model_key`，两者不能混。

### 9. "思考强度"不能无脑塞给所有厂商
qwen 系认 `enable_thinking`+`thinking_budget`，火山方舟认
`thinking:{type,budget_tokens}`，OpenAI 规范是 `reasoning_effort`；
给不支持的厂商强塞参数会直接 400。因此 `off` 时不发任何思考参数，
只有管理员显式选择档位才按 `vendor -> reasoningStyle` 映射发送。

### 10. 长连接复用导致 POST 静默失败：测试连接成功、真实调用报"连接异常"
**现象**：硅基流动配置好，点「测试连接」成功，VIP 真正提问却报
`AI 上游连接异常`，且**厂商后台没有这次调用的记录**。
**根因**：共享 `httpx.Client` 的连接池复用了已被厂商关闭的空闲 keep-alive 连接，
服务端 RST，客户端抛 `ReadError`（Server disconnected without sending a response）。
三个"矛盾"都能用这一条解释：① GET /models 是幂等请求，httpcore 会自动重试一次，
所以测试连接看不出来；② POST 非幂等不重试，直接失败；③ 请求只在 TCP 层就被重置，
没进应用层，所以厂商侧无记录。
**修法**：`httpx.Limits(max_keepalive_connections=0)` 用完即关；连接层异常
（Connect/Read/Write/RemoteProtocol/ConnectTimeout）自动重试一次 —— 此时请求尚未被
上游处理，重试不重复计费。**读超时不重试**（上游可能已在处理，重试会重复扣费），
改为提示调大超时。
**教训**：报"连接异常"时先看日志里的**具体异常类名**；`ReadError` 与 `ConnectError`
含义完全不同，前者是"连上了但被断开"，别一律当成网络不通。

### 11. "别提交 .env" 靠人记不住，要用钩子拦
个人数据（API Key、账号密码、数据库、会话记录）泄露最常见的原因不是"想泄露"，
而是一次 `git add -A` 顺手带走了 `.env` / `*.db` / `.workbuddy`。
**做法**：`.gitignore` 兜底 + `.githooks/pre-commit` 强制扫描暂存区：
路径黑名单（.env、*.db、日志、.workbuddy、证书、SSH 私钥）+ 内容规则
（`sk-` 长串、AWS Key、私钥块、长 Bearer、本机用户目录、私人邮箱）。
命中 BLOCK 直接拒绝提交，且**只报位置不回显内容**（避免机密进终端日志）。
启用：`git config core.hooksPath .githooks`（每个 clone 一次）。

判断"是不是泄露"要看三层，缺一不可：
① 现在跟踪了哪些文件（`git ls-files`）；② 历史提交带过什么（`git log --all --name-only`
+ 逐 commit grep）；③ 远端仓库可见性（public/private）。
本项目实测：三层均无真实密钥或个人数据，仓库为 private。
默认管理员口令作为首次启动的引导值写在代码里，属于"设计默认值"：
程序既不擅自修改（会打断部署者登录），也不在启动时反复告警（噪音会让人习惯性忽略告警），
改不改、何时改由部署方自己决定。

### 12. 推理模型必须流式，否则用户以为卡死；上下文要"只读当前视图 + 从新到旧"
**现象①（体感卡死）**：点提问后 20 秒没有任何反馈，用户以为应用没响应。
**根因**：推理模型先输出几十秒 `reasoning_content` 再吐正文，非流式接口全程静默。
**修法**：SSE 流式，把 `reasoning` 与 `content` 分成两类事件推给前端，前端单独渲染
"思考过程"。实测首个事件 0.54s 到达，用户立刻有反馈。要点：鉴权要在返回响应**之前**
做完（否则 200 之后才发现没登录没法回 401）；流内业务错误用 `error` 事件下发；
客户端中途断开时"已产生输出按成功计、零输出才回退"，否则会白送次数。

**现象②（数据"滞后"）**：页面股息率 4.8773%，模型却像在用旧数据。
**根因是三个缺陷叠加**，单独修任何一个都看不出效果：
1. 只扫 `<table>`，没采集 `#dividendSnapshot` 这类"关键数值卡片" —— 模型拿不到最新股息率，
   只能从"股息率 − 利率"的差值反推，口径一错整体偏；
2. 无条件把 `state.payload`（**估值图视图**最后一次查询）写成【图表摘要】，用户切到
   股息率页后两套数字来自不同区间，看起来就是"滞后/对不上"；
3. 历史表只取前 6 行且不排序 —— 日期为行的表取到的是最旧的 6 期。
**修法**：上下文只读当前可见视图（`offsetParent !== null`）；图表摘要仅估值视图输出；
先采集快照/口径卡片，再采集表格；表格按"时间在列/时间在行"两种排布分别处理，
统一成**从新到旧**并在文本里标注口径。提示词同时要求"以最前面的最新值为准"。

### 13. 测试并行化：先证明隔离，再并行；worker 数别写死（2026-11-25）

**背景**：全量用例串行 102 秒，每轮迭代都要干等近两分钟。

**能并行的前提**（三条缺一不可，否则 `-n` 只会制造随机失败）：
① 每个用例独享数据库——本项目 `make_settings` 用 `tmp_path` 派生独立 SQLite 文件；
② 不监听真实端口——用 `TestClient` 进程内调用；
③ 不访问真实网络——httpx 全部走 `MockTransport`。

**worker 数不要写死**：需求是「不超过宿主机 2/3 的逻辑核（含超线程）」。
xdist 支持 `-n auto`，但默认用满 100% 核心；用环境变量
`PYTEST_XDIST_AUTO_NUM_WORKERS` 把 `auto` 改成计算值即可：
`tests/_parallel.py` 算 `floor(os.cpu_count() × 2/3)`，最低 1；conftest 顶层
（早于 `pytest_configure`）用 `setdefault` 写入，用户显式指定时仍可覆盖。
本机 12 逻辑核 → 8 worker。

**选 `--dist loadfile` 而不是默认 `load`**：同文件用例留在一个 worker，保持文件内顺序与
模块级状态；实测反而更快（26s vs 33s），因为减少了跨 worker 重复建 app 与跑迁移。

**质量核对不能只看绿点**：用 `--junit-xml` 统计 `testcase` 总数，必须与
`pytest --collect-only` 的总数完全一致，且 failures/errors 为 0；连跑两次确认无顺序依赖。
worker 数计算本身也要有单测（12→8、16→10、8→5、6→4、1→1，1..256 核均不超 2/3）。

**坑**：
- 单核机器上「至少 1 个」与「不超 2/3」冲突（1 > 0.67），下限 1 优先，测试断言要写成
  `<= max(1, cpus * 2/3)`，否则自己把自己跑红；
- 默认并行后调试单文件也会拉起全部 worker，用 `-n 0` 覆盖；
- xdist 是**进程**并行，不是线程——Python GIL 下线程跑 CPU 型用例没有收益；
- 以后新增测试若依赖模块级单例或固定路径，会破坏并行前提，要改成 `tmp_path`/fixture；
- 并行耗时受机器负载影响明显（同一份代码在浏览器开着 19 个进程时 43s，空闲时 25.7s），
  对比基线要在相近负载下测，别拿噪声当性能回归。

### 14. SQLite 能跑的 DDL，MySQL 未必能（多数据库支持，2026-11-25）

**现象**：`fund_profiles.payload` 用无长度的 `String`，SQLite 上一切正常；
换成 MySQL 方言编译 `create_all` 直接报 `VARCHAR requires a length on dialect mysql`。

**根因**：SQLite 对类型极宽容，`VARCHAR` 不带长度会退化成 TEXT；MySQL 必须给长度，
PostgreSQL 虽能建但语义也不同。

**修法**：JSON / 长文本列一律 `Text`；新增或改表后，用真实方言编译器对**全部表**跑一遍
`CreateTable(...).compile(dialect=mysql.dialect())` 做静态校验（本项目已固化为单测）。
另外 `AUTOINCREMENT`、`INSERT OR REPLACE` 都不可移植——远端库不重放 16 个 SQL 迁移，
改以 ORM 模型为权威 `create_all` + 种子写入，版本号仅作对照。

### 15. 连接串里的密码要用 `quote`，不是 `quote_plus`

**现象**：管理员填的 MySQL 密码含空格时认证失败，但密码本身没输错。

**根因**：`quote_plus` 把空格编成 `+`。URL 的 query 部分 `+` 表示空格，
但 **userinfo（`user:pass@host`）部分不会**——`+` 就是字面加号，
SQLAlchemy 解码后密码多出一个 `+`。

**修法**：userinfo 一律 `quote(value, safe="")`（空格 → `%20`）；
连接串构造收敛到 `app/util/db_url.py` 一个函数，配置层与连接测试层共用，避免两处实现漂移。

### 16. `DATETIME` 不是 PostgreSQL 类型（真实连库才暴露，2026-11-26）

**现象**：MySQL 上 23 张表 + 种子全部正常；换到 PostgreSQL 18.6 直接报
`type "datetime" does not exist`，卡在 `CREATE TABLE schema_migrations (applied_at DATETIME ...)`。

**根因**：`migrations/migrate.py` 的 bootstrap DDL 是手写字符串，写死了 SQLite/MySQL 都认的
`DATETIME`；PostgreSQL 只认 `TIMESTAMP`（`DATETIME` 是 MySQL 方言）。

**修法**：按 `engine.dialect.name` 选类型（`postgresql → TIMESTAMP`，其余 `DATETIME`），
并加单测用三种 dialect 的 engine 断言 DDL 文本。教训同第 14 条：**方言编译校验覆盖不到手写的
原生 SQL 字符串**，这类语句只有真实连库才会炸。

**附带修**：`run_migrations` 里临时引擎没 `dispose()`，切到 MySQL/PG 后连接一直挂着，
`DROP DATABASE` 报 `database is being accessed by other users`；现在 `finally` 里统一释放。

### 17. 启动日志别打印 `DATABASE_URL`

URL 编码的密码（`Root%40Mysql2026`）可逆，和明文没区别。改用 `settings.masked_database_url`，
只输出 `user:******@host`。

### 18. 备份文件名精确到秒会互相覆盖（2026-11-26）

**现象**：并行跑测试时 `test_retention_prunes_old_packages` 偶发失败——连续执行 4 次备份，
目录里只剩 1 个文件。手工连点「立即备份」同样会覆盖。

**根因**：包名 `affin-backup-%Y%m%d-%H%M%S.zip` 只到秒；备份文件先写在临时目录、
再 copy 到目标目录，`shutil.copy2` 会直接覆盖同名文件，不报错。

**修法**：文件名加毫秒 + 2 位随机（`-0181e`），并补一条"同秒三次备份产生三个不同文件"的回归测试。
凡是"按时间戳命名产物"的地方都要想到这一层——定时任务不会同秒触发，人手点会。

### 19. 备份调度用进程内定时器，不要注册系统计划任务

**背景**：需求是"每日/每周/每月自动备份"，最直觉的做法是 Windows 计划任务或 cron。

**为什么不**：
① 本项目明确约定"未经允许不改宿主机设置"，注册系统任务属于越界；
② 计划任务要再写一套路径/环境变量/日志，跨机器迁移就失效；
③ 应用自己就知道数据库连在哪、密钥在哪，进程内执行最短路径。

**代价与规避**：
- 服务不跑就不备份 → 界面上明确显示"下次执行"与"上次结果"，避免误以为在跑；
- 8848/8849 两个进程都会加载 app → 只在 `ACCESS_MODE=admin` 启动调度器，否则会双份备份；
- 阻塞式 IO 必须 `asyncio.to_thread`，否则备份大库时接口全卡住；
- 同刻只允许一个任务（`_running` 标志），避免慢速远端导致堆积。

### 20. 备份记录的时间字段：库里存 UTC，界面必须转本地

`utcnow()` 写库、`isoformat()` 直出，页面上会比本地时间早 8 小时（用户会以为备份没执行）。
统一在序列化时 `local_iso()` 转换；同时注意 `nextRunAt` 是用本地 `datetime.now()` 算的，
两者口径必须一致，否则"下次执行"和"上次执行"看着像穿越。

### 21. 库里存 UTC、`datetime.now()` 是本地：调度器别直接比

**现象**（代码复核发现，未上线）：每日 15:00 的备份，手动跑过一次后，每 30 秒又被判定"到期"，
反复备份。UTC+8 下 `last_run_at=07:00`（UTC）看着像"还没到 15:00"，实际本地已经 15:00 过了。

**根因**：`utcnow()` 写库（naive UTC），`next_run_at(row, last_run_at)` 与 `now=datetime.now()`
（本地 naive）混用，两个口径相差一个时区偏移。

**修法**：比较前统一 `to_local_naive()`；展示用 `local_iso()`。凡是"存 UTC、算本地"的地方都要
显式转换一次，并补一条"跑完立刻再判 due 必须为 False"的回归测试——这种 bug 在 UTC 时区的 CI 上测不出来。

### 22. 配置恢复的密钥闭环：用哪个 key 加密，取决于"重启后哪个 key 生效"

**背景**：厂商 API Key 用 `AUTH_SECRET_KEY` 加密入库；配置包会把 `AUTH_SECRET_KEY` 一起导出/导入。

**坑一**：导入时若用**当前进程**的 key 重新加密，而 `.env` 已被改成文件里的 key，
重启后就会用新 key 去解旧密文 → 厂商密钥全部失效。正确做法是按"导入后生效的 key"加密。

**坑二**：备份包里 `data/ai_providers.json` 是**源机密文**。`scope=all` 恢复时若先用 config.json
重新加密、再用 data 整表覆盖，等于把刚修好的密钥又换回解不开的版本。
有 `config.json` 时必须跳过同名配置表的数据恢复。

**坑三**：`AUTH_SECRET_KEY` 为空字符串时不要写进 `.env`——那会把现有密钥清空，令牌与密文一起废掉。

**教训**：涉及"密钥 + 配置文件 + 换机"的功能，必须把"哪个密钥在什么时候生效"画成时序再写代码，
并至少用一个"目标机 key 不同"的用例覆盖，同机自测永远发现不了。

### 23. JSDoc 类型注解被注释块隔断：tsc 不报错，整块状态却退回 any（2026-11-27）

**现象**：`npm run typecheck` 报 22 处错误，其中 13 条形如
`Property 'displayName' does not exist on type 'never'`、
`Type 'UserItem[]' is not assignable to type 'never[]'`，
全部集中在 `assets/admin.js` 里对 `state` 的读写上。

**根因**：`ccff245` 加数据库连接面板时，在 `/** @type {AdminState} */` 与 `var state`
之间插入了 `DbConfig` 的 typedef 注释块：

```js
/** @type {AdminState} */     // 注解后面不是声明，而是另一段注释
/**
 * @typedef {object} DbConfig
 * ...
 */
var state = { ... };          // 真正需要注解的声明
```

TypeScript 的规则是"JSDoc 注解必须紧贴声明"。中间夹了别的东西时，它**不会报"注解无主"，
而是静默忽略**，`state` 退回无注解推断：`user: null` → `null`，`users: []` → `never[]`。
于是所有 `state.users.find(...)` 都拿到 `never`，连带报一串假错。

**为什么另一台机器"没事"**：

1. `frontend/package.json` 没有 typescript 依赖，`npm run typecheck` 用的是 PATH 里的全局 `tsc`。
   没装就是 `command not found`，提交时只跑 `pytest` / `node --test` 就漏过去了。
2. 这类错误只影响静态检查，页面运行时完全正常（浏览器里把管理端各面板点一遍全通）。
   **"看起来没事"不等于"检查通过"**。

**修法**（四处，缺一不可）：

1. 把 `@type` 注解移到 `var state` 正上方，中间不留任何注释；
2. 补齐 typedef 缺失字段（`dbConfig` / `backup` / `backupRecords`）——注解一旦生效，
   多余属性会立刻以 TS2353 暴露，这是好事，说明检查真的在工作；
3. 给推断不出的回调参数补注解（`find` / `filter` / `forEach` 的匿名函数参数常见）；
4. 加源码守卫测试 `tests/type-annotations.test.js`：即使不装 TypeScript，
   `npm test` 也能发现"注解被下一段注释隔断"和"state 新增字段没补 typedef"。

**检测方法**（提交前必跑，任一不过就不要提交）：

```bash
cd frontend
npm run check      # = tsc -p jsconfig.json && node --test
```

**教训**：JSDoc 断言是"就近附着"语义，没有编译期绑定。任何在注解与声明之间的插入
（新增 typedef、搬注释、加一行说明）都可能让它失效，而失败方式是**静默的**——
表现成一堆看似莫名其妙的 `never` 错误。看到 `never[]` 或
`Property ... does not exist on type 'never'` 时，第一反应应该是
"注解是不是没挂上"，而不是去改业务代码。

### 24. 跨平台脚本：Windows 上写完，Linux 上不一定能跑（2026-11-27）

做 Linux 适配时一次踩到的六个坑，都属"在本机看不出问题"的类型。

**坑一：`.sh` 必须是 LF 换行。**
Windows 上新建的脚本默认 CRLF，Linux 执行时会报
`bash: $'\r': command not found`，或者更隐蔽地让 `if [ ... ]; then\r` 语法错。
检测：`grep -q $'\r' file.sh`。写入时统一 `newline="\n"`。

**坑二：可执行位要进 git。**
Windows 没有 `chmod` 语义，`git add` 默认记成 100644，clone 到 Linux 后
`./start.sh` 直接 Permission denied。必须 `git update-index --chmod=+x`，
或让脚本内部用 `bash xxx.sh` 调用（本项目两种都做了）。

**坑三：不能假设 `ss` / `lsof` 存在。**
最小化镜像（alpine、slim、容器）常常两个都没有。三级回退：
`ss` → `lsof` → 解析 `/proc/net/tcp` 的 inode 再反查 `/proc/*/fd`。

**坑四：`&` 不足以让进程活过脚本。**
Linux 下必须 `setsid`（或 `nohup` + `disown`）才能脱离会话，
否则脚本退出时子进程收到 SIGHUP 一起走。本项目用
`( cd ... && exec setsid env ... ) >>log 2>>err </dev/null &`。
注意 `setsid` 若发现调用者已是进程组长会 fork，所以**不要依赖 `$!` 当 PID**，
启动后应以「端口监听者」为准登记（与 Windows 版同一口径）。

**坑五：systemd 托管时不要再用自定义 stop 脚本。**
`Restart=always` 会在你 kill 掉进程后 3 秒拉回来，紧接着 `start.sh` 去绑定同一端口
就报 Address already in use，看起来像"端口被别的程序占了"。
判断方法：进程环境里有 `INVOCATION_ID` / `JOURNAL_STREAM` 就是 systemd 拉起的。
本项目在 `service_control.py` 里据此改走 `systemctl`。

**坑六：PID 文件的 JSON 字段类型会随写入方变化。**
PowerShell 的 `ConvertTo-Json` 把 `"port": 8848` 写成**数字**，
而 shell 侧手写 JSON 时容易写成字符串 `"port": "8848"`。
Linux 脚本一开始只按字符串解析，结果在 Windows 留下的旧 PID 文件上读出空值。
修法：两种写法都匹配（先试带引号，再试纯数字）。

**另外一条不是坑但容易忽略**：端口"有监听"不等于"本服务健康"。
判断健康必须要求响应体里 `code=OK`，只看 HTTP 200 会把别人的服务误判成自己的。

### 23. systemd 单元里的路径不要加引号（2026-11-28）

**现象**：`install-systemd.sh` 装完，`systemctl status` 显示
`Loaded: bad-setting (Reason: Unit affin-public.service has a bad unit file setting.)`，
日志明说 `WorkingDirectory= path is not absolute: "/opt/ai-finance-tool/backend"`。

**根因**：模板写成了 `WorkingDirectory="@APP_ROOT@/backend"`。systemd 的 `WorkingDirectory=`
不支持引号——引号会被当成路径的一部分，于是"不是绝对路径"。`ExecStart=` 虽能容忍引号，
但同一份模板两种写法容易混，统一去掉。

**修法**：模板里所有路径类指令都不加引号（`WorkingDirectory=`、`ExecStart=`、`Environment=` 的路径值）；
唯一需要引号的是含空格的值，而部署路径本来就不该带空格。

**教训**：部署脚本"装完说 OK"不等于服务能起来——`install-systemd.sh` 只检查了文件写入，
没校验 unit 是否 `Loaded`。上线前务必 `systemctl is-active` + `ss -lntp` 双确认。

### 24. 云服务器排障顺序：进程 → 系统防火墙 → 安全组；SSH 端口未必是 22

**顺序**：`ss -lntp` 看有没有监听 → `ufw status` / `firewall-cmd` 看本机策略 →
云控制台安全组。只查前两层会误判成"代码没起来"。

**SSH 端口**：不要把 22 写死。本次百度云实例 sshd 监听 **12200**，写成
`ssh -L 8849:... root@IP` 会直接连不上。先 `ss -lntp | grep sshd` 确认，再给带 `-p` 的命令。

### 25. 同一个 `127.0.0.1:8849` 会同时是"本机开发实例"和"SSH 隧道对端"

**现象**：本机开发时登录过后台，后来本地实例停了，用
`ssh -p 12200 -L 8849:127.0.0.1:8849 root@服务器` 打开远端管理页，
一进页面就红字提示"登录已过期，请重新登录"——而远端从没登录过。

**根因**：`sessionStorage` 按 **origin** 隔离，隧道把远端映射到同一个 `127.0.0.1:8849`，
于是浏览器复用了本机实例签发的旧令牌。远端用另一把 `AUTH_SECRET_KEY` 验签失败返回 401，
前端又把"任何 401"统一翻译成"登录已过期"。

**修法**（前端三态区分，别一刀切）：
- 登录接口 401 = 账号或密码错误，走 `skipAuth`，直接显示服务端文案；
- 启动校验令牌 401 = 旧令牌/别的服务端，走 `silent`，清掉令牌后安静地显示登录页；
- 会话中途 401 才是真正的失效，才提示"登录状态已失效，请重新登录"。
另外静态脚本加 `?v=` 版本参数，避免浏览器继续用旧缓存复现旧行为。

**教训**：凡是用 `sessionStorage/localStorage` 存会话的地方，都要想到
"同一个 origin 背后可能换了服务端"（隧道、端口转发、hosts、反代都算）。
令牌校验失败是**正常情况**，不该吓用户。

### 26. 部署生成的随机管理员密码，用户永远猜不到（2026-11-28）

**现象**：部署后登录 8849 一直提示"账号或密码错误"。实际是部署脚本随机生成了密码存进
`backend/.env`，用户按本机开发习惯输 `Admin@123456`，自然不对。

**为什么不该靠"提示去找密码"**：把密码写在服务器文件里，用户要么 SSH 翻文件，要么来问，
每次重装都重复一次；而且随机密码本身难记，多半会被改成弱密码。

**改法**：空库时打开管理页进**初始化引导**，由管理员自己设账号密码；创建后停在
"管理员已创建 / 请立即保存"页，确认后才进后台。`AUTO_CREATE_ADMIN=true` 只留给无人值守场景。

**顺带一个坑**：把 `min_length` 之类约束写在 Pydantic DTO 上，FastAPI 会在进业务层前返回 422，
项目统一异常处理后前端只看到"请求参数不合法"——说不清是哪一项错。
**长度/强度校验放 service，DTO 只留 `max_length` 防超长**，前端才能拿到具体原因。

### 27. 两个实例同时启动，迁移必须加跨进程锁（2026-11-28）

**现象**：全新部署后 `affin-admin` 启动即退出（`status=3`），日志：
`sqlite3.OperationalError: ON CONFLICT clause does not match any PRIMARY KEY or UNIQUE constraint`，
systemd 重启一次后恢复正常。只在**空库 + 两实例同时启动**时复现。

**根因**：8848/public 与 8849/admin 是两个进程，开机时同时跑 `run_migrations()`。
A 进程刚 `CREATE TABLE data_sources`、唯一约束还没建完，B 进程的
`INSERT ... ON CONFLICT (name)` 就撞上去了。迁移本身幂等，但同时执行不幂等。

**修法**：`migrations/lock.py` 用文件锁把迁移段串起来
（POSIX `fcntl.flock` / Windows `msvcrt.locking`），后到进程等前一个跑完，
再读 `schema_migrations` 直接跳过。锁文件放在 SQLite 库旁（`affin.db.migrate.lock`）或
系统临时目录（远端库按连接串哈希命名）。

**验证**：单测用两个 `python -c` 子进程同时迁移空库，两个都退出 0、
`schema_migrations` 恰好 18 条；服务器上删库后 `systemctl start` 两实例同时拉起，
两个都 active、日志无 startup failed。

**教训**：任何"启动时自动建表/写种子"的服务，只要允许多实例（双端口、多 worker、多副本），
就必须考虑并发启动；幂等不等于并发安全。

### 28. 新增模块只加了前端入口，权限/开关全漏登记（2026-11-28）

**现象**：「大盘数据」模块上线后，管理员后台的「模块访问权限」里根本没有它，
关不掉；「功能启停」里也没有它，`/api/v1/market/*` 即使全站停用也不会 403。

**根因**：新增模块时只改了 `index.html` 的菜单和 `app.js` 的视图分支，
漏了三处登记：
① 后端 `MODULES`（模块访问权限表的数据源）；
② `feature_flags` 种子 + `FEATURE_BY_PATH`（接口级 403 兜底）；
③ 前端 `access-view.js` 的 `VIEW_MODULE` / `MODULE_FEATURE`（菜单隐藏）。

**修法**：补齐以上三处，并把三份清单用测试钉死（`tests/module-sync.test.js`）：
菜单 `data-view`、`VIEW_MODULE` 映射、后端 `MODULES` 三者必须一一对应，
`MODULE_FEATURE` 引用的开关必须存在于后端默认开关列表。以后漏改一处，`npm test` 直接失败。

**教训**：管理后台的清单如果靠"开发者记得同步"，迟早不同步；
要么让清单从唯一数据源派生（本项目已这么做：权限表直接读 `MODULES`），
要么用测试把多份清单锁在一起。

### 29. 图表可选 5 年，估值底座只回填 1 年（2026-12-01）

**现象**：板块详情选 5 年，指数线是全程的，PE/PB 线只有最近一年
（2025-10 之后）。用户会以为是上游没历史数据。

**根因**：两条曲线的取数链路不同——板块指数按年文件落 `daily_ohlcv`，
天然覆盖多年；估值底座来自东财全市场个股估值，回填起点写死为
`SECTOR_DEFAULT_DAYS`（250 交易日 ≈ 402 天）。`_sync_valuation` 取请求区间
与底座覆盖区间的交集，交之外直接留空，而且没有任何提示。

**修法**：把底座目标历史提升到 `SECTOR_MAX_DAYS`，后台按年分批向前补，
末端仍优先补齐；请求超出已有历史时在 `meta.warnings` 明示并触发补数。
分批很重要：5 年全市场约 628 万行 / 629 页，一次拉完既慢又占库。

**教训**：同一张图上多条序列若来自不同缓存链路，必须逐条核对各自的
覆盖区间；"图上有线"不等于"所有线都覆盖了用户选的区间"。
区间被缓存截断时要告诉用户，不能静默画半条。

### 30. 板块聚合的四类"看起来能跑"的隐患（2026-12-08）

**现象**：功能全部正常，但压测与并发场景下有四个静默问题：
① 后台回填的锁被别人提前释放；② 底座补到 5 年、聚合仍只算最近 402 天；
③ 两个实例同时预热时撞主键整轮回滚；④ 快速连点行业，页面显示的是上一次的数据。

**根因**：
① `_run_backfill` 的早退分支（发现锁已存在）直接 `return`，却仍然走 `finally`
  把锁删掉——删的是**别人**的锁，跨进程互斥当场失效；
② 预热起点写死 `SECTOR_DEFAULT_DAYS`，与底座目标历史（`SECTOR_MAX_DAYS`）不一致；
  `mark_valuation` 又无条件覆盖 `valuation_start`，尾部增量一跑，历史段就被标成没算；
③ 聚合是「先删区间、再逐行 `INSERT`」，两个写者之间留窗口，后到者撞主键；
④ 前端用 `state.loadingDetail` 当单请求互斥，用户点 B 时 A 还在飞，B 的请求被丢弃，
  而 A 的响应回来又写进了 B 的 state。

**修法**：
- 锁：`acquired` 标记，只有真正持锁才在 `finally` 释放；`get`/`put` 收进同一事务。
- 预热：`_valuation_gaps()` 算出「历史缺口 + 尾部缺口」，与底座刚写入的日期
  合并去重后逐段补；`mark_valuation` 改取并集；请求路径缺口超过 30 个交易日
  就交给后台并给出 `warnings`，不占 worker。
- 写入：`INSERT ... ON CONFLICT (sector_code, trade_date) DO UPDATE`。
- 前端：请求序号 `detailSeq`，只认最后一次响应。

**教训**：`return` + `finally` 释放资源时，必须用一个「是否真的持有」的布尔量
把早退分支分开；「先删后插」在允许多写者的表上等价于裸奔，要么加锁要么用
upsert；前端用布尔量做请求互斥，等于把并发问题变成丢请求问题。

### 31. 估值分位的三处"数值没错但解读会错"（2026-12-12）

**现象**：估值线一直能画、数值也自洽，但用户拿它跟理杏仁/东财对比时对不上，
而且同一只票切 1 年 / 5 年，参考线会变。

**根因**：
① 个股接口 `Query(0.75/0.25)`、DTO 默认 `0.8/0.2`、页面说明写 `P80/P20`，
   三处口径不一致——实际生效的是最外层 `Query`，于是图上是 P75 却标着 P80；
② 日频样本直接算分位：同一财报季内 EPS 恒定，PE 的逐日变化等价于股价变化，
   分位实际在算「价格分布」；且个别极高 PE 会把 P80 推飞，未做去极值；
③ `filtered_out` 把抽样丢掉的点也算成「剔除」，5 年 1250 天只留 250 个样本时
   用户看到「剔除 1000 个」，会误判成数据脏。

**修法**：
- 口径统一到 P80/P20，默认值只保留一处（controller 的 Query），DTO 与前端跟随；
- 样本处理固定为「剔无效/非正 → 每 5 日抽样（短区间自适应退回逐点）
  → 1.5 倍 IQR 去极值」，价格/指数序列不抽样不去极值（趋势序列会被 IQR 削掉低位）；
- `filtered_out` 只计无效值与极端值，抽样量不计；
- 同时下发 `current / currentPercentile / zScore`，只画线不给数，用户无法判断
  位置有多极端；`bandNote` 明确写出「参考区间即所选区间」，避免被当成全历史分位。

**教训**：参考线这种东西，「数值算对」只完成一半，剩下的是**口径唯一**和
**样本可解释**。默认值散落在三层（Query/DTO/前端）时，一定会在某一层漂移；
派生统计量必须能回答「基于多少个点、剔掉了什么」。

### 32. 三条参考线必须等距：中位线取高低轨中点，不取 P50（2026-12-12）

**现象**：估值图上 P80 / P50 / P20 三条水平线，中间那条在切指标、切区间时会
贴着上轨或下轨，视觉上不居中，用户直接质疑「线画错了」。

**根因**：分位数按分布取值，P50 与 P80、P20 的**数值间距天然不等**（PE 右偏时
P50 明显靠下）。用户拿它当「基准线」读图，基准线自己漂移，图就没法看。

**修法**：
- `compute_bands` 的 `avg` 改为 `(high + low) / 2`，三条线严格等距；
  `high/low` 仍是真实 P80/P20，抗极值能力不变；
- 中位线不再对应某个分位点，图例就叫「中位线」，不要写 P50（会让人以为是样本中位数）；
  「当前值处于 P96」这类判断仍由 `percentile_of` 单独给出，两者不要混用；
- **缓存键必须进位**：`ValuationBandCache.method` 里加 `v2`（`policy_key`），
  否则旧行继续返回不等距的 P50，改了算法线上也看不出变化。

**教训**：给人看的参考线，几何性质（等距、居中）优先于统计纯度；要报真实分位
就单独给数字，别把两件事挤在同一根线上。改算法口径等于改缓存语义，键里必须带版本。

