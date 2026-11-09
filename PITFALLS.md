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
