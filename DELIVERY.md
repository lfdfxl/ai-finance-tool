# AI 金融数据工具 · 本期交付说明

> 本期范围：**股票模块**（股价 / PE / PB 绘图、同业对比）**+ 基金模块**（净值走势与历史位置，见第 15 节）；设置、交易、荐股、支付仍未实现，仅占位
> 技术栈：Python 3.11+ / FastAPI / SQLAlchemy 2.0 / SQLite(WAL) / Pydantic v2 / pytest / 原生 JS + ECharts
> 数据日期口径：以下所有实测结论采集于 **2026-09-15（UTC+8）**，行情可能延迟。

---

## 1. 技能与数据源调研报告

### 1.1 可用技能（Skill / Connector）

| 名称 | 类型 | 与本期范围的关系 | 结论 |
| --- | --- | --- | --- |
| `gfsecurities`（广发证券 MCP） | Connector（已连接） | 提供新闻、研报、行情排行、资金流向、个股/ETF 异动、热点专题、投研日历 | **可用于资讯与排行，但不提供「单只股票的日频股价 + PE/PB 历史序列」**，因此不能作为绘图主数据源 |
| `gf_stock_f10` / `gf_stock_valuation` | 用户级 Skill | 公司基础信息、估值横向对比（当前值 + 分位） | 可做「同业估值对比」，**无历史时间序列**，本期未接入 |
| `gf_lhb_list` / `gf_etf_rank` / `gf_etf_super_fund` / `gf_fund_invest` | 用户级 Skill | 龙虎榜 / ETF 排行 / 资金 / 定投回测 | 与「股票模块股价 PE PB 绘图」无关，本期未接入 |
| `westock-data` / `neodata-financial-search` | 用户级 Skill | 通用金融数据检索 | 依赖平台账号与配额，本期未接入 |

**结论**：本期绘图所需的「日频价格 + 日频 PE/PB 历史序列」在已连接的技能里没有现成能力，必须走公开行情接口，并设计**可降级的数据源链**。

### 1.2 公开数据源实测结论（2026-09-15 实测）

| 数据源 | 用途 | 实测结果 | 是否采用 |
| --- | --- | --- | --- |
| `searchapi.eastmoney.com/api/suggest/get` | 证券模糊搜索（代码/名称/拼音） | HTTP 200，返回 A 股与港股候选，含拼音字段 | ✅ 采用 |
| `push2his.eastmoney.com/api/qt/stock/kline/get` | 日频 K 线（前复权 `fqt=1` / 不复权 `fqt=0` / 后复权 `fqt=2`） | HTTP 200，A 股与港股均可用 | ✅ 采用 |
| `datacenter-web.eastmoney.com` · `RPT_VALUEANALYSIS_DET` | A 股日频 PE(TTM) / PB(MRQ) | HTTP 200，日频序列，字段完整 | ✅ 采用（**仅 A 股**） |
| `RPT_HKF10_FN_MAININDICATOR` | 港股 PE/PB | ⚠️ **快照陷阱**：返回的 `PE_TTM` / `PB_TTM` 是「当前值重复填充到每一行历史」（00700.HK 2001—2026 每行都是 14.687 / 2.997），**不是时点序列** | ❌ **拒绝采用** |
| 广发 GF Skills | 官方数据 | 需 API Key，且不提供历史日频序列 | ❌ 本期未启用（保留 provider 占位） |

### 1.3 合规与诚实性口径（写入代码，不靠约定）

1. **不伪造数据源**：港股 PE/PB 无公开历史序列 → 一律置空（`null`），并在 `meta.pbGranularity = UNAVAILABLE` 与响应 `warnings` 中显式说明，**不做插值、不做前向填充、不补零**。
2. **降级必须显式**：上游全部不可用时才回退内置示例数据，响应置 `isSample=true`，前端强制显示「示例数据（非真实行情）」角标 + 顶部警示条。
3. **来源可追溯**：`meta.sources` 逐字段标注实际生效来源（如 `eastmoney:kline+eastmoney:valuation`）。
4. **密钥不入库**：`GF_SKILLS_APIKEY` 仅存进程环境，`repr`/日志脱敏为 `***`，不下发前端。

---

## 2. 需求澄清

### 2.1 已确认结论（复述，避免歧义）

| # | 不明确点 | 确认结论 |
| --- | --- | --- |
| 1 | 市场范围 | A 股（6 位代码）+ 港股（5 位代码），A 股计价 CNY、港股 HKD |
| 2 | 复权口径 | 默认**前复权 QFQ**；可选 `NONE`（不复权/除权价）、`HFQ`（后复权） |
| 3 | 估值口径 | PE 默认 **TTM**，PB 默认 **MRQ** |
| 4 | 估值线算法 | 默认**分位数法**：低估 = P20、平均 = P50、高估 = P80（可调 `highPercentile` / `lowPercentile`） |
| 5 | 亏损股 PE | 负值**不参与**分位计算（`filteredOut` 计数上报），但**图上原样显示**该点 |
| 6 | 快速时间 | 1 / 2 / 3 / 4 / 5 / 7 / 10 年（默认 3 年） |
| 7 | 登录 | **不做登录**。前端生成匿名 `clientId`（UUID4 存 `localStorage`）关联搜索历史 |
| 8 | 存储 | 服务端 SQLite 本地文件，路径由 `DATABASE_URL` 配置，开启 **WAL** |
| 9 | 数值精度 | 金额/价格/PE/PB 全程 **Decimal**，禁止浮点直接参与计算 |
| 10 | 时间 | 存储 UTC，展示按客户端时区（`tzOffsetMinutes` 参数） |
| 11 | 缓存 | 重复查询优先读服务端缓存（`meta.fromCache` 可见命中情况） |
| 12 | 免责声明 | 页面**常驻**，不可关闭 |
| 13 | 未开放功能 | 设置 / 交易 / 荐股 / 支付 → 仅占位，不实现（基金已于 2026-11-08 落地，见第 15 节） |
| 14 | PE/PB 与复权的关系 | PE/PB 由总市值决定，**与复权无关**；切换复权只影响价格线，估值带不变 |

### 2.2 实现期新发现并已处理的边界（诚实披露）

- **港股 PE/PB 无公开历史序列** → 置空并显式告警（见 1.2 / 1.3）。
- **`daily_metrics` 唯一键不含 adjust 维度** → 该表固化为「`close_price` = 不复权、`adjusted_close` = 前复权」两个与请求无关的权威口径；`HFQ` 序列**不落库**（避免污染前复权口径），按需回源。
- **示例数据的残留治理** → 见第 8.3 节「变更说明」，这是本期修复的 4 个真实缺陷中的 3 个。

---

## 3. 技术方案

### 3.1 分层架构

```
controller  → 参数绑定 / DTO 校验 / 响应信封
service     → 业务编排（标的解析 → 缓存判定 → 取数落库 → 分位计算 → 组装）
repository  → 纯数据访问（幂等 upsert / 区间查询 / 缓存读写）
domain      → 领域模型与算法（ORM 模型、分位算法、枚举、口径常量）
datasource  → 外部数据源 Provider + 降级链（真实优先，示例兜底）
dto         → 出参契约（严格校验，数值以字符串下发）
```

依赖方向单向向下：`controller → service → repository → domain`；`datasource` 通过 `registry` 注入 service，便于测试替换。

### 3.2 关键设计决策

| 决策 | 原因 |
| --- | --- |
| **Decimal 全链路**（含 SQLite 存储） | SQLite 无原生 DECIMAL，浮点会丢精度。自定义 `DecimalText(scale=6)` 以 TEXT 存储量化字符串，读取还原 Decimal；对外 `_s()` 量化到 4 位并**以字符串下发**，避免 JSON number → IEEE754 二次损失 |
| **前端 `decimal.js` 二次防护** | 浏览器解析 JSON 时数字仍会变成 double，故服务端只发字符串，前端用 decimal.js 格式化 |
| **分位数用线性插值** | `pos = (n-1) * p`，与 numpy `linear` / R `type=7` 一致，可比对、可复现 |
| **数据源降级链** | 单点上游不可用（限流/改版）不应导致功能不可用，但降级必须打标 |
| **缓存三级** | ① `stocks` 按 (market, code) 复用；② `daily_metrics` 区间 + **双判据**（末端**到齐**：最新行不早于 `expected_last_trading_day`（≈min(end,today) 的前一交易日），**且** 起点已被 `metrics_coverage` 记录的「已取过数的请求窗口」覆盖，缺一不可；末端落后时仅 `CACHE_REVALIDATE_MINUTES=15` 节流窗口内跳过回源）；③ `valuation_bands_cache` 键 = (stock, metric, 起, 止, adjust, method, 高分位, 低分位) |
| **估值带是派生量，必须随底层数据失效** | 分位数从 `daily_metrics` 算出，底层一变（示例→真实、新增交易日、值修正）旧分位立即不成立 → 回源改写数据后强制失效该股票估值带缓存 |
| **降级数据不得进缓存** | 见 8.3 缺陷 #1/#3/#4 |
| **统一响应信封** | `{code, message, data, requestId}`；`requestId` 由中间件注入，贯穿结构化日志，便于按请求排障 |
| **主流程与异常分离** | 业务异常走 `AppError` 体系（带 `ErrorCode`），全局处理器统一转 HTTP 状态码；不吞异常、不用裸 `except` 掩盖失败 |

### 3.3 错误码

| 错误码 | HTTP | 触发场景 |
| --- | --- | --- |
| `INVALID_PARAM` | 400 | 代码位数不符、日期格式错误、起始晚于结束、枚举越界、分位点越界 |
| `STOCK_NOT_FOUND` | 404 | 数据源正常响应但确实不存在该证券 |
| `NO_DATA` | 404 | 标的可解析，但区间内无任何数据点 |
| `DATA_SOURCE_UNAVAILABLE` | 503 | 数据源出现真实故障（网络失败 / 限流 / 未配置），**不可断言标的不存在** |
| `RATE_LIMITED` | 429 | 上游限流且无降级可用源 |
| `INTERNAL_ERROR` | 500 | 未预期异常（对外不暴露堆栈，细节只进日志） |

---

## 4. 接口契约与数据模型

### 4.1 接口一览（前缀 `/api/v1`）

| # | 方法 | 路径 | 说明 |
| --- | --- | --- | --- |
| 1 | GET | `/stocks/search` | 模糊搜索：`q`（必填，1–20）、`market=ALL\|A_SHARE\|HK`、`limit`（1–20） |
| 2 | GET | `/stocks/{market}/{code}/valuation-chart` | 估值图数据：`start`、`end`（必填，`YYYY-MM-DD` 含当日）、`adjust=QFQ\|NONE\|HFQ`、`activeMetric=PRICE\|PE\|PB`、`bandMethod=QUANTILE`、`highPercentile`（0.5–1.0）、`lowPercentile`（0–0.5）、`tzOffsetMinutes` |
| 3 | GET | `/search-history` | 搜索历史：`clientId`、`limit`（≤20） |
| 4 | POST | `/search-history` | 写入搜索历史（幂等去重，裁剪至 `SEARCH_HISTORY_LIMIT`） |
| 4b | DELETE | `/search-history` | 删除一条历史：`clientId`、`market`、`code`（精确匹配，幂等） |
| 5 | GET | `/health`、`/meta` | 健康检查 / 口径元信息 |

**响应示例（估值图，节选）**

```json
{
  "code": "OK",
  "message": "success",
  "data": {
    "stock": { "market": "A_SHARE", "code": "600519", "name": "贵州茅台", "currency": "CNY" },
    "activeMetric": "PE",
    "points": [
      { "date": "2023-09-15", "price": "1628.5400", "pe": "32.4882", "pb": "11.1416" },
      { "date": "2026-09-15", "price": "1275.8400", "pe": null, "pb": null }
    ],
    "bands": {
      "pe": { "high": "27.9530", "avg": "22.0684", "low": "19.9640", "sampleSize": 725, "filteredOut": 1 }
    },
    "meta": {
      "adjust": "QFQ", "adjustLabel": "前复权", "priceField": "adjusted_close",
      "peDefinition": "TTM", "pbDefinition": "MRQ", "bandMethod": "QUANTILE",
      "highPercentile": "0.8", "lowPercentile": "0.2",
      "source": "eastmoney:kline+eastmoney:valuation",
      "sources": { "price": "eastmoney:kline+eastmoney:valuation", "pe": "...", "pb": "..." },
      "isSample": false, "peGranularity": "DAILY", "pbGranularity": "DAILY",
      "fromCache": true, "tzOffsetMinutes": 480, "dataDate": "2026-09-15"
    },
    "disclaimer": "数据仅供参考，不构成投资建议……"
  },
  "requestId": "fbb6950d-…"
}
```

> 上例中 `2026-09-15` 的 `pe`/`pb` 为 `null` 是**正确行为**：真实估值表尚未更新到当日，按口径留空不补值；`bands.pe` 的 `sampleSize=725, filteredOut=1` 说明该空点未参与分位计算。

### 4.2 数据模型（5 张表）

| 表 | 关键列 | 约束/索引 |
| --- | --- | --- |
| `stocks` | market, code, name, pinyin, currency, status | UNIQUE(market, code)；INDEX(name)、(pinyin) |
| `daily_metrics` | stock_id, trade_date, close_price, adjusted_close, pe_ttm, pb_mrq, source, is_sample | UNIQUE(stock_id, trade_date)；INDEX(stock_id, trade_date) |
| `search_histories` | client_id, market, code, name, searched_at | UNIQUE(client_id, market, code)；INDEX(client_id, searched_at) |
| `valuation_bands_cache` | stock_id, metric, start_date, end_date, adjust, method, high_percentile, low_percentile, high/avg/low_value, sample_size, filtered_out | UNIQUE(八元键)；INDEX(stock_id, metric) |
| `data_sources` | name, type, base_url, license_note, enabled | UNIQUE(name)，合规档案 |

### 4.3 迁移脚本

| 版本 | 文件 | 内容 |
| --- | --- | --- |
| 001 | `migrations/001_init.sql` | 建 5 张表 + 索引 + 数据源登记 |
| 002 | `migrations/002_band_cache_percentiles.sql` | **为估值带缓存补 `high_percentile` / `low_percentile` 两列并纳入唯一键** —— 修复「不同分位点错误复用同一缓存」的静默错值缺陷 |
| 003 | `migrations/003_tencent_kline_source.sql` | 登记腾讯财经为备用价格来源（`data_sources`，见 §11） |
| — | `migrations/migrate.py` | 按 `schema_migrations` 版本表顺序执行，幂等可重复运行（服务启动时自动执行） |

---

## 5. 文件树

```
ai-finance-tool/
├── DELIVERY.md                      # 本文档
├── backend/
│   ├── requirements.txt
│   ├── .env.example
│   ├── pytest.ini
│   ├── data/affin.db                # SQLite（WAL，运行时生成）
│   ├── migrations/
│   │   ├── 001_init.sql
│   │   ├── 002_band_cache_percentiles.sql
│   │   ├── 003_tencent_kline_source.sql
│   │   └── migrate.py
│   ├── app/
│   │   ├── main.py                  # 入口：lifespan 迁移 + 挂载前端静态资源
│   │   ├── config.py                # Settings（lru_cache 单例）
│   │   ├── errors.py                # ErrorCode + AppError 体系 + 全局处理器
│   │   ├── logging_conf.py          # JSON 日志 + RequestId 中间件 + 脱敏
│   │   ├── deps.py                  # 依赖容器（Container）
│   │   ├── controller/              # stocks.py / history.py
│   │   ├── service/                 # chart_service.py / search_service.py / history_service.py
│   │   ├── repository/              # stock / metrics / history / band_cache
│   │   ├── domain/                  # models.py / enums.py / valuation.py
│   │   ├── dto/                     # common / stock / chart
│   │   ├── datasource/              # base / registry / eastmoney / gfskills / sample
│   │   ├── db/                      # session.py（WAL）/ types.py（DecimalText）
│   │   └── util/validator.py
│   └── tests/
│       ├── conftest.py              # 临时库 + FakeProvider + build_rows
│       ├── unit/                    # valuation / dto / validator / db_types / repositories / providers
│       └── integration/             # api_search / api_history / api_chart / cache
└── frontend/
    ├── index.html                   # 单页：Tab / 左菜单 / 搜索 / 口径 / 时间 / 指标 / 图表 / 免责声明
    ├── package.json                 # type=module + test/typecheck 两个脚本（运行时零依赖）
    ├── jsconfig.json                # TS 严格检查配置（checkJs + strict，仅检查 assets/）
    ├── assets/
    │   ├── app.css                  # 浅色主题
    │   ├── app.js                   # 主逻辑（clientId、debounce 搜索、ECharts 装配、指标切换）
    │   ├── logger.js                # 结构化日志（前端侧）
    │   └── chart/                   # 图表分层模块（本期重构新增，见第 9 节）
    │       ├── types.js             # JSDoc typedef（MetricId / ChartPayload / BandSet …）
    │       ├── constants.js         # 指标、配色、轴算法参数、文案、业务开关
    │       ├── errors.js            # ChartPayloadError / DecimalParseError / DecimalUnavailableError
    │       ├── decimal.js           # Decimal 运算封装（niceStep / alignFloor / alignCeil …）
    │       ├── metrics.js           # 指标描述：字段、小数位、单位、可展示性、格式化
    │       ├── validate.js          # 响应校验与归一化（严格/宽松分界）
    │       ├── axis.js              # 单 Y 轴范围推导与轴配置
    │       ├── series.js            # 三条折线 + 当前指标三条估值线
    │       ├── tooltip.js           # tooltip 内容构造（三值恒显）
    │       └── option.js            # option 组装（纯函数，无 DOM）
    ├── types/                       # decimal.d.ts / echarts.d.ts（环境声明）
    ├── tests/                       # node:test 单元测试 + 跨栈契约测试
    │   ├── helpers/                 # load-decimal.js（vm 注入全局 Decimal）、fixtures.js
    │   ├── fixtures/                # backend-chart-response.json（后端真实响应金样本）
    │   └── *.test.js                # axis / metrics / series / tooltip / validate / option
    │                                # scenarios / page-wiring / contract-backend
    └── vendor/echarts.min.js, decimal.min.js   # 本地 vendor，离线可用
```

规模：后端业务代码 ≈ 3,800 行（36 个模块）、测试 ≈ 2,100 行；前端 ≈ 4,250 行（其中图表分层模块 10 个文件共 1,447 行、`app.js` 860 行、前端测试 1,357 行）。

---

## 6. 代码说明（要点）

- **分层与注释**：每个模块头部含 `用途/模块/作者/依赖`；公共函数用 Google 风格 docstring（`Args` / `Returns` / `Raises` / `Example`）。
- **无硬编码密钥**：全部走 `Settings` + 环境变量，`.env` 不入库。
- **不吞异常**：`registry` 对单个 provider 异常记录后继续降级，但**不把故障伪装成业务正常**；全挂时抛 `DATA_SOURCE_UNAVAILABLE`（503）而非 404。
- **前端精度**：所有数值渲染走 `decimal.js`，不做 `+`/`*` 浮点运算。
- **口径可视化**：`charts-meta` 条形区域常驻展示「复权 / PE 口径 / PB 口径 / 估值线算法与分位 / 粒度 / 来源 / 缓存命中 / 最新数据日」，让用户一眼看清数据的口径与新鲜度。

---

## 7. 测试

### 7.1 结果

```
backend> python -m pytest
143 passed  (tests/unit)
 72 passed  (tests/integration)
215 passed
```

> 计数口径：`--collect-only` 的逐文件用例数（unit 9+24+47+17+24+22=143，
> integration 27+13+14+18=72）。较 §7 初次交付的 204 个增加 11 个，
> 全部来自 §11 的价格冗余：K 线主机回退 5 + 腾讯跨厂商回退 5 + 回退命中日志 1。

前端（`node --test` + `tsc`，见 **9.4** 与 **12.5.1**）：
起于 85 passed，§12 后为 **91 passed / 0 failed**、类型检查 **0 error**。

### 7.2 覆盖要点

| 层 | 文件 | 关键断言 |
| --- | --- | --- |
| 单元 | `test_valuation.py` | 线性插值分位值（与手算一致）；亏损 PE 被 `filteredOut` 且不参与分位 |
| 单元 | `test_db_types.py` | DecimalText 往返不丢精度、超精度量化、None 透传 |
| 单元 | `test_repositories.py` | 幂等 upsert 不产生重复行；**示例行不得覆盖真实值**；**真实行覆盖示例行时缺字段必须清空**；搜索历史去重+裁剪 |
| 单元 | `test_dto.py` / `test_validator.py` | 严格校验：代码位数、日期格式与顺序、分位点范围、枚举越界；错误文案压缩 |
| 单元 | `test_providers.py` | 降级链顺序、异常隔离、来源标识不被伪造 |
| 集成 | `test_api_search.py` | 代码/名称/拼音首字母、市场过滤、空结果告警 |
| 集成 | `test_api_chart.py` | 契约结构、口径元信息、复权三态、错误码 404/400/503 |
| 集成 | `test_cache.py` | 二次查询命中缓存、切换指标不回源；**示例缓存必须回源重试**；**混杂脏缓存自愈**；**底层数据变化后估值带重算** |

### 7.3 回归测试的「有效性」验证

对本期新增的 4 个缺陷修复，逐一做了**反向验证**（临时关闭修复代码 → 测试必须失败 → 恢复）：

```
临时关闭修复后：
FAILED test_all_sample_cache_is_not_reused       assert 1 == 2      （示例数据被缓存钉住）
FAILED test_bands_recomputed_after_fallback…     '97.2000' != '207.2000'  （估值带错误复用旧分位）
FAILED test_real_data_replaces_sample…           assert True is False
FAILED test_stored_metrics_flag_is_downgraded
4 failed, 10 deselected
```

确认测试确实能捕获缺陷，而不是「写完就绿」的装饰性用例。

---

## 8. 运行与验收说明

### 8.1 启动

```bash
cd ai-finance-tool/backend
python -m venv .venv && .venv/Scripts/python -m pip install -r requirements.txt
cp .env.example .env                 # 按需修改 DATABASE_URL / DATA_PROVIDER_CHAIN

# 开发启动（前端静态资源由同一进程挂载，无需单独起前端服务）
.venv/Scripts/python -m uvicorn app.main:app --host 127.0.0.1 --port 8848
```

浏览器打开 `http://127.0.0.1:8848/`。数据库迁移在服务启动时自动执行（幂等）。
运行测试：`python -m pytest`（离线、确定性，不访问真实网络）。

> **Windows 上更省事的方式**：直接双击 `start.bat` / `stop.bat`（见 8.2）。
> 它们会自动检测环境并把服务拉起或停掉，不必手工敲上面的命令。

### 8.2 一键启动 / 停止脚本（Windows）

双击即可，不需要命令行。两个入口是纯 ASCII 的 `.bat`：项目目录名可能含中文，把路径硬编码进 `.bat`
会把编码问题固化进文件，因此路径一律由 `%~dp0` 在运行时推导。真正的逻辑在 `scripts\*.ps1`
（UTF-8 with BOM —— PowerShell 5.1 依赖 BOM 才能正确解析文件内的中文字符串）。

| 入口 | 作用 |
| --- | --- |
| `start.bat` | 检测后台 → 判定 → 启动 / 复用 / 拒绝 |
| `stop.bat` | 检测后台 → 只结束「确认为本服务」的进程 |

**start.bat 判定表**

| 现场情况 | 行为 | 退出码 |
| --- | --- | --- |
| 端口空闲 | 备好运行环境 → 预检 → 启动 → 等健康检查 | 0 / 1 / 3 |
| 端口被本服务占用且健康 | **幂等复用**：不启动新实例、不结束任何进程（PID 文件缺失则补登） | 0 |
| 端口被本服务占用但健康检查失败 | 判定僵死实例，结束它再启动（`-NoKill` 可拒绝） | 0 / 3 |
| 端口被非本服务进程占用 | **拒绝启动，且不结束任何进程** | 2 |

**stop.bat 判定表**

| 现场情况 | 行为 | 退出码 |
| --- | --- | --- |
| 有本服务进程 | 逐个「动手前重新复核命令行」后结束，并复核残留 | 0 |
| 无本服务进程 | 不结束任何进程；有陈旧 PID 文件则清理 | 0 |
| 端口被非本服务占用 | 明确跳过该进程并告知 | 0 / 2 |
| 有进程结束失败 | 报出 PID，建议以管理员身份重试 | 4 |

**为什么不会误杀**

1. **两条独立证据交叉验证**：端口监听进程（`Get-NetTCPConnection`，不可用时回退解析 `netstat`）
   ＋ 进程命令行（`Win32_Process.CommandLine` 必须同时命中 `uvicorn` 与 `app.main`）。
   只看端口，会把「别的程序占了我的端口」误判成服务在跑；只看进程名，会把任意 python 进程当成服务。
2. **PID 文件只是线索，不是依据**：结束前对目标进程重新读取命令行复核身份，防御 PID 被系统复用后误杀。
3. **端口被无关进程占用时一律拒绝**（退出码 2），不做猜测、不替用户决定杀谁。
4. 读不到进程信息的（权限不足等），按「不明占用者」保守处理，同样不碰。

**解释器选择：不信「目录存在」，只信实测**

顺序：`AFFIN_PYTHON` 环境变量 > `backend\.env` 的 `PYTHON=` > `backend\.venv` > `.venv` >
PATH 的 `python.exe` / `python3.exe` > `py` 启动器（`-3.13` / `-3.12` / `-3.11` / `-3.14` / `-3`）。
每个候选都实测**「版本 ≥ 3.11 且能导入 fastapi / uvicorn 等项目依赖」**，第一个通过的才采用，
被跳过的逐条给出具体原因（版本不够 / 缺哪个包）。

全部不可用时（且未加 `-NoInstall`）：把不可用的 `backend\.venv` 挪到 `.venv.broken-<时间戳>`
（**不删除**，可自行还原或清理）→ 选一个 ≥ 3.11 且 pip 可用的基础解释器重建 → 安装
`requirements.txt` → 复测；依赖安装失败则连半成品一起挪走，**绝不留残骸**影响下一轮。

**参数**

| 脚本 | 参数 | 说明 |
| --- | --- | --- |
| `start.bat` | （无参数） | 按判定表启动 —— **最常用，双击即此用法** |
| | `status` | 只检测，不做任何改动 |
| | `restart` | 结束现有实例后重新启动 |
| | `-NoBrowser` | 不自动打开浏览器 |
| | `-NoKill` | 拒绝结束僵死实例，直接报错退出 |
| | `-NoInstall` | 禁止自动创建环境 / 安装依赖 |
| `stop.bat` | （无参数） | 停止本服务 |
| | `status` | 只检测，不做任何改动 |
| | `-PortOnly` | 只处理配置端口上的进程，不扫其它端口 |
| | `-KeepPidFile` | 停止后保留 PID 文件 |
| 两者通用 | `-NoPause` | 不等待按键（供自动化调用）。**由 `.bat` 自己消费，不会转发给 `scripts\*.ps1`** |

**参数转发为什么不用字符串替换**

`-NoPause` 只是启动器的开关（两个 `.ps1` 里都没有这个参数），必须由 `.bat` 摘掉再转发。
早先的实现用的是 cmd 的子串替换：

```
set "ARGS=%*"
set "ARGS=%ARGS:-NoPause=%"
```

这里有个隐蔽的坑：**不带任何参数**运行时（也就是最常用的双击场景）`%*` 是空的，
`set "ARGS="` 会把变量**删除**而不是置空；下一行对未定义变量做替换时不会得到空串，
而是原样吐出 `-NoPause=` 这段字面量，PowerShell 随即报
`找不到与参数名称"NoPause="匹配的参数` —— **双击运行必然失败**。

现在改为逐 token 重建参数表（`goto` 循环，避开括号块的解析期展开），并**额外**在两个 `.ps1` 的
`param()` 里接受一个被忽略的 `-NoPause` 作为兜底：就算转发环节再出问题，也不会因「找不到参数」而启动失败。

**实测记录（2026-09-15 实跑，均为真实进程）**

| 用例 | 结果 | 耗时 |
| --- | --- | --- |
| `start.bat status`（服务在跑） | 判定「服务正在运行且健康，无需启动，也无需结束任何进程」，现场零改动 | 4.7s |
| `start.bat`（服务在跑） | 判定「已在运行且健康：本次不启动新实例，也不结束任何进程」，PID／进程数／端口完全不变 | 5.1s |
| `stop.bat status` | 列出 2 个本服务进程为待处理目标，现场零改动 | 4.7s |
| `stop.bat`（真实停止） | 结束监听进程 → 父进程自行退出 → 复核「无残留进程 / 健康不再响应 / 端口已释放」→ 删除 PID 文件 | 7.6s |
| `start.bat`（真实启动） | 采用 `backend\.venv`（Python 3.14）→ 预检通过 → 健康检查通过 → PID 文件登记**端口占用者** | 19.1s |
| 不可信 PID 文件自愈 | 启动时发现 PID 文件指向已退出的进程 → 判定「PID 已不存在」并清理，随后正常启动 | — |
| 半成品 venv 自愈 | 检出 `backend\.venv` 实测不可用（3.10 且无依赖）→ 挪走 → 用 Python 3.14 重建并装依赖 → 复测通过 | 3m26s（含装依赖） |

**参数转发修复后的回归验证（2026-09-15 12:14–12:15 实跑，7 例全过）**

| 用例 | 结果 | 耗时 |
| --- | --- | --- |
| `start.bat`（**不带任何参数** —— 修复前必然失败的那一例） | 无 `NoPause=` 报错 → 识别陈旧 PID 文件并清理 → 预检通过 → 健康检查通过 → 退出码 0 | 24.7s |
| `start.bat -NoPause` | 判定「已在运行且健康」→ **幂等复用**，不启动新实例、不结束任何进程 → 退出码 0 | 8.6s |
| `start.bat status -NoPause` | 只检测，判定「无需启动，也无需结束任何进程」，现场零改动 → 退出码 0 | 5.1s |
| `stop.bat -NoPause` | 复核后结束本服务进程 → 清理 PID 文件 → 退出码 0 | 7.1s |
| `stop.bat status -NoPause`（已停止） | 判定「未发现本服务进程」，零改动 → 退出码 0 | 5.9s |
| `start.bat -NoPause`（停止后重新启动） | 采用 `backend\.venv`（Python 3.14）→ 预检通过 → 健康检查通过 → PID 文件登记端口占用者 → 退出码 0 | 17.5s |
| `start.bat status -NoPause`（复核） | 判定「服务正在运行且健康」→ 退出码 0 | 6.4s |

参数过滤逻辑另做 6 组隔离子测试（无参 / 仅开关 / 开关与其它参数混排 / 尾部带值参数 / 位置参数），
`-NoPause` 全部被摘净并正确置位，其余参数原样保留、顺序不变。

**为什么 PID 文件登记的是「端口占用者」**

Windows 上 `backend\.venv\Scripts\python.exe` 是启动器，会派生真正的解释器去监听端口，
两者命令行一模一样、父进程自己不监听；进程链可能是
`cmd.exe（包装）→ venv 启动器 → 真实解释器（占端口）`。PID 文件登记端口占用者，
才和 `stop.bat` 的判断口径一致，用户按 PID 去任务管理器核对也不会找错人。

### 8.3 实测验收结果（2026-09-15 实跑）

**接口层**

| 验收项 | 结果 |
| --- | --- |
| 健康检查 | `code=OK`，providers = `eastmoney` / `sample` |
| 搜索 `600519` | → `A_SHARE 600519 贵州茅台` |
| 搜索 `招商银行` | → `A_SHARE 600036 招商银行` + `HK 03968 招商银行`（跨市场） |
| 搜索 `ZSYH`（拼音首字母） | → `600036 招商银行` / `601916 浙商银行` / `HK 02016 浙商银行` |
| 搜索 `00700`（港股） | → `HK 00700 腾讯控股`，`currency=HKD` |
| **真实数据**：600519 三年窗口 | `source=eastmoney:kline+eastmoney:valuation`，`isSample=false`，**726 点**，PE/PB 日频，`peGranularity=DAILY` |
| 三种复权（同区间） | QFQ `1550.6700` / NONE `1685.0100` / HFQ `9397.4400`，`priceField` 分别为 `adjusted_close`/`close_price`/`adjusted_close` |
| 自定义分位点 P0.9/P0.1 | PE 带 `high=29.9093 / avg=22.0684 / low=19.6171`（与默认 P0.8/P0.2 不同 → 未误用缓存） |
| 缓存 | 二次请求 `fromCache=true`，`source` 与点数完全一致 |
| 错误码 | 不存在代码 → `404 STOCK_NOT_FOUND`；起晚于止 / 代码 5 位 / `adjust=XXX` / 分位越界 → `400 INVALID_PARAM`（含具体原因） |

**前端层（Chromium 实跑截图，见 `ai-finance-tool/.tmp/ui/`）**

| 验收项 | 结果 |
| --- | --- |
| 页面结构 | 顶部 Tab（股票 / 基金，均可切换）、左侧菜单随 Tab 联动（股票：绘图可用 / 财务概览占位 / 同业对比可用；基金：净值走势）、左下角「⚙ 设置」占位 |
| 搜索交互 | 输入 `600519` → 下拉返回 `A股 600519 贵州茅台 GZMT` → 点击选中，标题变「贵州茅台（600519）」 |
| 搜索历史 | 「最近搜索」显示已选项并去重 |
| 时间选择 | 默认 3 年（`3年` chip 高亮），日期框 `2023/09/15 — 2026/09/15` |
| 图表 | 双 Y 轴：股价（蓝，左轴）/ PE（橙）+ PB（紫，右轴）；3 条虚线估值线随指标切换 |
| 指标切换 | PE → 股价：`股价 高估线 P80 / 平均线 P50 / 低估线 P20`，虚线移至价格量级（左轴），高亮切换正确 |
| 空点处理 | `pe=null` 处折线断开（运行时断言 `peNulls=1`） |
| 运行时配置断言 | `gridTop=92`、`legend.left=center`、两 Y 轴 `nameLocation=end, nameGap=12`、`tooltip.trigger=axis`、6 条 series（3 实线 + 3 虚线） |
| 免责声明 | 常驻底部：「数据仅供参考，不构成投资建议。行情可能延迟。」 |
| 示例数据警示 | 当 `isSample=true` 时顶部出现「当前为内置示例数据，非真实行情，请勿用于任何投资判断。」+ 元信息条「示例数据（非真实行情）」角标 |

### 8.4 变更说明（本期修复的真实缺陷）

| # | 缺陷 | 危害 | 修复 |
| --- | --- | --- | --- |
| 1 | **估值带缓存键缺分位点维度** | 同一区间换分位点查询会复用旧结果 → **静默返回错误数值** | `002` 迁移新增 `high_percentile`/`low_percentile` 列并纳入唯一键，`band_cache_repo.load_all/put` 与 service 全链透传 |
| 2 | **数据源全挂被误报为「标的不存在」** | 上游故障被当成 404，用户以为股票不存在，排障方向被带偏 | `registry.search` 返回 `any_available` 三元组，`chart_service._resolve_stock` 据此区分 `STOCK_NOT_FOUND` 与 `DATA_SOURCE_UNAVAILABLE(503)` |
| 3 | **降级示例数据被永久钉在缓存里** | 上游恢复后仍一直命中示例数据，用户看到「缓存命中」而非真实行情 → **数据被静默伪造** | 新增 `_contains_fallback_rows`：区间内只要存在 `is_sample` 行即判定缓存不可信、强制回源；回源后 `isSample` 只可由 True 降为 False |
| 4 | **示例数值被盖上真实来源标识 / 示例行覆盖真实行** | 真实来源未提供 PE/PB 时（真实估值未更新到当日、港股无估值序列），旧的**示例数值被保留**而 `is_sample` 却翻成 `False` → 伪造数值此后无法从数据上分辨 | `bulk_upsert` 改为**字段级来源保护**：① 示例行不得覆盖真实行；② 真实行覆盖示例行时，真实来源未提供的字段**清空**而非保留；③ 真实→真实仍遵循「缺值不回写空」。另新增 `delete_sample_range`，真实数据到达后清除区间内未被覆盖的示例行 |

**连带修复（前端）**

| # | 缺陷 | 修复 |
| --- | --- | --- |
| 5 | `hidden` 属性失效：`.chart-loading` / `.charts-meta` 作者样式声明了 `display:flex`，优先级高于 UA 样式表的 `[hidden]{display:none}` → **「加载中…」动画常驻显示**，与空态文案叠在一起 | `app.css` 增加 `[hidden] { display: none !important; }`（已用运行时断言复核 `display:none`） |
| 6 | ECharts 图例与左右 Y 轴名称在左上角**重叠**（`grid.top=46`，图例 `left:0 top:4`，轴名称默认画在轴顶端） | `grid.top` 46→92 留给「图例行 + 轴名称行」两行；图例改为 `left:"center"`；两轴显式 `nameLocation:"end", nameGap:12` |

**脚本层（本轮新增）**

| # | 缺陷 | 危害 | 修复 |
| --- | --- | --- | --- |
| 7 | 「虚拟环境目录存在即采用」 | 只建了目录、依赖没装上的**半成品 venv** 会被永久采用，`start.bat` 每次都在预检处失败，且只报一行 `Traceback` 看不到真实原因 → 一键启动形同废掉 | 改为逐个候选实测「版本 ≥ 3.11 且能导入项目依赖」，第一个通过的才采用；被跳过的逐条给出原因（`Resolve-PythonInterpreter`） |
| 8 | 自动建环境失败后把残骸留在原地 | 残骸被下一轮当成「已有虚拟环境」再次采用，**启动失败变成永久性**的 | 不可用/半成品 venv 一律挪到 `.venv.broken-<时间戳>`；依赖装失败连半成品一起挪走 |
| 9 | 预检报错被 `$ErrorActionPreference='Stop'` 吞成一行 | 只看到 `Traceback (most recent call last):`，缺哪个包看不到，排障方向被带偏 | 新增 `Invoke-PythonProbe`：探测期间临时把 EAP 放回 `Continue`，完整拿到 stderr 并印出栈尾若干行 |
| 10 | 传给 `python -c` 的内联代码用了双引号 | PowerShell 5.1 向 native 程序传参会**剥掉参数里的 `"`**，python 收到 `print(PYVER=%d.%d % ...)` 直接 `SyntaxError`，还被误读成「解释器不可用」 | 内联代码统一用 Python 单引号（PS 单引号串里 `''` 转义），并在 `Invoke-PythonProbe` 注释里写明此坑 |
| 11 | 拉起进程依赖 `Start-Process` 单一路径，且内层包装继承调用方句柄 | ① 环境块里存在 `PATH`/`Path` 这类大小写重复项时 `Start-Process` 抛「已添加项。字典中的关键字…」；② 用脚本/管道调用 `start.bat` 时，服务进程持有调用方句柄导致**迟迟不返回** | `Start-BackendProcess` 两层启动（`Start-Process` → `.NET Process + cmd.exe` 包装，后者用 `UseShellExecute` 避免句柄继承）；失败时明确报错而非抛出未预期异常 |
| 12 | PID 文件登记「启动器」而非端口占用者 | venv 启动器／cmd 包装都会多一层，PID 文件指向的不是监听进程，与 `stop.bat` 口径不一致，用户核对会找错人 | 启动后以 `Find-ServiceListenerPid` 解析真实监听进程再登记 |
| 13 | **不带参数的 `start.bat` 必然启动失败** | 摘除启动器开关 `-NoPause` 用的是 cmd 子串替换。无参数时 `set "ARGS="` 把变量**删除**，对未定义变量做替换不会得到空串，而是吐出字面量 `-NoPause=`，PowerShell 报 `找不到与参数名称"NoPause="匹配的参数`。**双击（最常用用法）直接失败**，反而只有带参数调用才正常 | `.bat` 改为逐 token 重建参数表（`goto` 循环，避开括号块的解析期展开）；两个 `.ps1` 的 `param()` 另加一个被忽略的 `-NoPause` 兜底 |

**缓存充分性（2026-10-04 补）**

| # | 缺陷 | 危害 | 修复 |
| --- | --- | --- | --- |
| 14 | **缓存充分性只校验区间末端、完全忽略起点 → 区间扩大时历史被静默截断** | 前端首次加载默认 3 年，先落库 2023-10-09 起；此后改查 5/7/10 年时，区间内已有行且末端新鲜，被判「缓存充分」→ **根本不回源**，图表永远停在 2023-10-09，且 `meta` 不提示缺了多少。行数少不等于数据缺，也可能只是当初没问过 —— 属 #1/#3 同类的「不报错、不告警，只是数据不全」 | 新增 `metrics_coverage` 表（`004` 迁移）记录「已成功向上游取过数的**请求窗口**」，`chart_service` 的命中判据由「末端新鲜」改为「末端新鲜 **且** 起点已覆盖」；`_fetch_and_store` 仅在拿到真实行时登记窗口（纯示例兜底不登记）。窗口合并规则见 `repository/coverage_repo.py`：包含则不缩小、交叠则取并集、**完全不相交则不合并**（否则会把从未取过数的空档虚报成已覆盖） |

**存量数据无需修复**：该缺陷只影响「缓存的窗口长度」，未污染任何数值。升级后 `metrics_coverage` 为空的标的，首次查询会按请求区间补一次历史，之后即恢复正常缓存命中。

**数据修复**：修复 #4 前写入的污染行（`is_sample=False` 但携带示例数值）**无法自愈**，已对受影响标的（600519）执行 `daily_metrics` + `valuation_bands_cache` 清理并重新回源，复核结果为纯真实来源。

### 8.5 已知局限（不掩盖）

1. **港股 PE/PB 无历史序列** → 图中为 `null` 空点，`pbGranularity=UNAVAILABLE`，仅显示股价与价格分位带。
2. **当日估值未更新时该点 PE/PB 为空** → 属真实数据状态，不补值、不前向填充。
3. **`daily_metrics` 唯一键不含 adjust** → `HFQ` 价格序列每次回源获取、不落库（保护前复权口径）；代价是 HFQ 查询无法享受价格缓存。
4. **依赖公开第三方接口** → 上游可能限流（实测 `push2his` 曾出现 HTTP 000）或改版；降级链会兜底并显式打标，但**真实行情缺失时无法凭空恢复**。
5. 未实现：设置面板、登录/多用户、交易、荐股、支付。基金模块已于 2026-11-08 实现（第 15 节），其中**不含**指数 PE/PB 估值、持仓穿透与基金筛选排行。
6. 未做：接口鉴权与限流（本地单机工具定位）、HTTPS、多进程部署下的跨进程缓存一致性。
7. **一键脚本首次运行需要联网装依赖**（约 3 分钟）：本机 PATH 上的 `python` 是 3.10（低于项目要求的 3.11+），
   脚本会用 `py -3.14` 重建 `backend\.venv` 并安装 `requirements.txt`。离线环境下需自行准备好 3.11+ 的解释器，
   或先在 `backend\.env` 里用 `PYTHON=` 指定。
8. 被判定不可用的 `backend\.venv` 会被**改名**为 `.venv.broken-<时间戳>`（不删除），需要用户自行清理。
9. **本轮无法在沙箱里验证服务跨「启动器窗口关闭」后长期存活**：本机调试环境会在驱动它的 shell 退出后
   回收派生进程树，因此 `start.bat` 拉起的服务表现为「检测期间存活、命令结束即被回收」。
   已核实这是环境行为而非脚本缺陷 —— `logs\backend.err.log` 只有干净启动记录，
   **无 traceback、无 shutdown 日志**，属被外部强杀而非自行退出。脚本的启动方式按「脱离调用方」设计
   （`UseShellExecute` + 隐藏窗口，不继承调用方句柄），正常双击运行不受此限。

---

## 9. 图表交互重构（单 Y 轴）

> ⚠️ **本节已被第 12 节取代（2026-09-16）**。本节记录的是「单一 Y 轴」阶段的设计；
> 后续需求要求另外两个指标的折线也要看得见趋势，单轴方案会把 PE/PB 压成贴底直线，因此
> 第 12 节把 `yAxis` 改回「每指标一根轴、任一时刻仅激活轴可见」。本节保留作为演进记录，
> 其中「`yAxis` 为单个对象」的描述**不再代表当前实现**。

### 9.1 改动清单

| # | 问题 | 处理 |
| --- | --- | --- |
| 1 | **双 Y 轴**：股价按左轴、PE/PB 按右轴，三条线各看各的轴，无法横向比较 | `yAxis` 改为**单个对象**（不是数组），全图只有一根轴；轴范围由当前激活指标单独推导 |
| 2 | **PE/PB 被压成贴底直线**：ECharts 默认按全图极值算范围，股价上千与 PE 十几混算，PE 被压成一条贴底直线 | 显式用 Decimal 算好 `min/max/interval` 交给 ECharts，不交给默认算法 |
| 3 | **非激活指标被隐藏** | 三条折线**永远全部绘制**，未激活的用灰色 `#98a2b3` + 透明度 `0.3` 作参考，`show` 从不为 false |
| 4 | **tooltip 只显示当前指标** | tooltip 恒显「日期 + 股价 + PE + PB」四项，与激活指标无关 |
| 5 | **空值显示为 0** | 空值统一显示 `—`；PE ≤ 0（亏损股）按缺失处理（折线断开、不进轴范围、显示 `—`）；PB 为负是真实信息，照常展示 |
| 6 | **九条估值线同时出现** | 估值线只画**当前激活指标**的三条（高估 P80 红 / 平均 P50 灰 / 低估 P20 绿，均为虚线），其余指标的估值线不绘制 |
| 7 | 切换指标时闪屏 | 每条 series 带稳定 `id`（`line-PRICE` / `band-high` …），`setOption` 走**合并更新**（`{ notMerge: !smooth }`），只改样式与轴范围，不重放折线生长动画 |
| 8 | 无非激活指标越界时的行为约定 | 参考线超出轴范围时**不改轴、不裁剪数据**（`clip: true` 只裁可视部分），悬停仍读到真实数值 |
| 9 | 无「指标无数据」提示 | 激活指标无可用数据时，Y 轴保留 `[0,1]` 占位（网格照常渲染，参考线仍可悬停），角落显示「该指标暂无数据」 |
| 10 | 无「指标无估值线」提示 | 激活指标估值线全为 null 时显示「该指标无有效估值线」 |
| 11 | 切换股票/复权/时间范围后指标不重置 | 这三个入口统一重置为**默认指标「股价」**并重算估值线（`resetActiveMetric()` 在 `loadChart()` 入口调用） |
| 12 | 角落无当前指标提示 | 新增角标，文案如「当前指标：股价（CNY，前复权）」/「当前指标：PE（TTM）」，PE/PB 不带单位 |

**未改动**：后端接口契约、数据模型、缓存策略一律未动（前端仅消费既有字段）。

### 9.2 交互设计

- **指标按钮**：位于图表上方，默认选「股价」。点击后：① Y 轴名称与量纲随之切换（`股价(CNY)` / `PE(TTM，倍)` / `PB(MRQ，倍)`）；② 轴范围按新指标重算；③ 激活折线用指标固定色（股价蓝 `#2f6fed` / PE 橙 `#e8890c` / PB 紫 `#8b5cf6`），另外两条压灰；④ 图例文案给激活项加「（当前 Y 轴）」后缀；⑤ 估值线换成新指标的三条；⑥ 角标文案更新。全程 340ms 合并更新，不闪屏。
- **悬停**：竖向虚线指示轴 + tooltip 固定四行。四行**恒显**，空值为 `—`。tooltip 取值直接读数据点，不读轴，因此越界的参考线也能读到真实值。
- **Y 轴唯一性**：`buildYAxis` 返回对象而非数组，且三条折线与三条估值线的 `yAxisIndex` 恒为 `0` —— 这是「单轴」在 option 结构上的硬保证，单元测试对此有断言。

### 9.3 分层与文件

新增 `frontend/assets/chart/`，按职责拆分为 10 个纯逻辑模块：`types`（类型）→ `constants`（常量/开关）→ `errors` → `decimal`（精度运算）→ `metrics`（指标规则）→ `validate`（入口校验）→ `axis` / `series` / `tooltip` → `option`（组装）。除 `app.js` 外**均不碰 DOM、不碰 state**，因此核心交互语义可脱离浏览器用普通单元测试直接断言。

- **类型方案**：不引入构建步骤，改为 JSDoc + `jsconfig.json`（`checkJs` + `strict` + `noUncheckedIndexedAccess`），由 `tsc --noEmit` 把关 —— 等价满足「TS 严格、禁止 `any`」，但前端运行时仍是零构建、零 npm 依赖。
- **精度**：所有推导（轴范围、步长、分位、格式化）在 `decimal.js` 上完成；只在交给 ECharts 渲染器的最后一步转成 JS number（这一步无法避免），轴刻度文案再用 Decimal 重新格式化，因此不会出现 `1699.9999999998` 这类脏刻度。P20/P50/P80 的计算仍在后端，参数未动。
- **不吞异常**：`validate.js` 在入口把坏数据变成明确的 `ChartPayloadError`（带字段路径），不让 `null` 一路带到渲染期变成「NaN 折线」；`app.js` 有全局 `error` / `unhandledrejection` 监听并走结构化日志。

### 9.4 测试

```bash
cd ai-finance-tool/frontend
npm test          # = node --test tests/      -> 85 passed / 0 failed
npm run typecheck # = tsc -p jsconfig.json   -> 0 error（strict）
```

| 文件 | 覆盖点 |
| --- | --- |
| `axis.test.js` | 范围只由激活指标决定；三个指标范围互不相同；非激活指标越界不改轴；步长落在 1/2/2.5/5/10×10ᵏ；上下界整除步长；空数据返回占位范围；单点/全等值不退化 |
| `metrics.test.js` | 小数位（A 股 2 位 / 港股 3 位 / PE·PB 2 位）；单位后缀；非正 PE 视为缺失；空值返回 `—` 而非 `0`；PB 为负照常展示 |
| `series.test.js` | 折线恒 3 条且都不隐藏；激活用本色、其余灰色低透明度；估值线恰好 3 条且仅来自激活指标；series `id` 稳定 |
| `tooltip.test.js` | 四个指标组合下都恒显三值；空值为 `—`；港股带 HKD；HTML 转义 |
| `validate.test.js` | 必需字段缺失/类型错误抛 `ChartPayloadError`；可选字段补默认；币种格式（小写、长度不足、非字符串均拒绝） |
| `option.test.js` | `yAxis` 是对象不是数组；所有 series 的 `yAxisIndex === 0`；图例 6 项且激活项带后缀 |
| `scenarios.test.js` | 7 个需求场景：正常 A 股 / 港股 / 低价高 PE / 亏损股（PE 全负）/ 估值整列缺失 / 切换重置 / 复权切换 |
| `page-wiring.test.js` | `index.html` 结构：指标按钮默认股价、角标与空态占位节点存在、脚本以 module 方式加载 |
| `contract-backend.test.js` | **跨栈**：用后端真实响应（`fixtures/backend-chart-response.json`，由 `backend/.tmp/dump_chart.py` 走 `app.main:app` 的 TestClient 生成）驱动前端管线，断言契约未走样，且在真实量纲（股价≈1700 / PE≈12 / PB≈1.2）下单轴行为正确 |

**测试期望值来自实跑而非臆测**：`axis.test.js` 与 `contract-backend.test.js` 中各有 1 处初版期望值写错，均以实跑结果为准修正（详见 9.5）。

### 9.5 自测结果与本期修出的缺陷

**后端契约取样**（离线、强制 `sample` 数据源）：

```
[A_SHARE/600519] status=200  points=65  currency=CNY  adjustLabel=前复权
[HK/00700]       status=200  points=65  currency=HKD  adjustLabel=前复权
```

**前端测试与类型检查**：

```
node --test tests/       85 passed, 0 failed
tsc -p jsconfig.json     0 error
```

**本期修出的真实缺陷（4 处，均为自查发现，非用户报告）**：

| # | 缺陷 | 影响 | 处理 |
| --- | --- | --- | --- |
| 1 | `app.js` 中错误码/数据源映射表用字符串下标取值，严格模式下报 `TS7053`（隐式 `any`） | 违反「禁止 `any`」；`tsc` 不通过 | 两处映射表补 `@type {Record<string,string>}` 声明 |
| 2 | `app.js` 中 `String(src).split(":")[0]` 在 `noUncheckedIndexedAccess` 下是 `string\|undefined`，直接当索引用报 `TS2538` | 同上 | 兜底成空串后再作下标 |
| 3 | `tooltip.js` 自建了一份 `ROW_METRICS = ["PRICE","PE","PB"]`，与 `constants.METRIC_ORDER` 重复且未标注类型 | 两个真相来源，将来改序容易走偏；严格模式下 `string` 不能赋给 `MetricId` | 删除重复常量，直接复用 `METRIC_ORDER` |
| 4 | `option.js` 注释称「更新动画略长于入场动画」，实际 `animationDurationUpdate=340` **短于** `animationDuration=380` | 注释与代码相反，误导后续维护者按错误前提调参 | 修正注释：说明更新动画更短（追求跟手），并且真正防闪屏的是 series 稳定 `id` 而非时长 |

另修正 3 处**测试自身**的错误期望（代码无误）：`axis.test.js` 单点分支未应用 6% 留白（实际 `9.4/10.6/0.2`，初版误写 `9.25/10.75/0.25`，已改用两点路径以保住「0.25 这个最易出浮点脏数字的步长」这一原意）；`validate.test.js` 用 `"RMB"` 当非法币种，但它恰好匹配 `/^[A-Z]{3}$/`，已换成小写、长度不足、非字符串三种真正非法值；`contract-backend.test.js` 误以为 PE 轴整体高于 PB 轴（PE 轴因步长对齐会下探到 0，与 PB 轴重叠），已改为断言「股价轴高于 PE/PB 轴」+「三个步长依次递减且互不相同」+「上下界整除步长」。

### 9.6 已知局限（不掩盖）

1. **未在真实浏览器中人工验收**：本机调试环境会在驱动它的 shell 退出后回收派生进程树，`start.bat` 拉起的服务表现为「检测期间存活、命令结束即被回收」（同 8.5 第 9 条）。因此本轮**以「后端真实响应 + 前端全链路纯函数断言」替代浏览器点击验收**：契约与 option 结构已用真实数据验证，但**过渡动画的观感、tooltip 的实际排版、窄屏下角标换行**这三项仍建议由人眼过一遍。
2. **估值线的分布是「阶梯」而非连续曲线**：P80/P50/P20 在整段区间内是常数，因此三条估值线是水平直线。这是分位数法的固有语义，非缺陷。
3. **PE 轴可能下探到 0**：步长按 1/2/2.5/5/10 对齐后，`alignFloor` 会把下界压到 0 的整数倍（如 PE 数据 3.63~19.26 → 轴 0~25）。好处是刻度整齐，代价是轴下界可能低于数据最小值较多。如需贴紧数据，可调 `constants.AXIS_TARGET_TICKS`（当前 5）。
4. **非正 PE 的开关默认开启**：`SETTINGS.treatNonPositivePeAsMissing = true`，即亏损股的 PE 折线断开、tooltip 显示 `—`。原始字符串仍保留在 `payload.points` 中未被改写，若业务上要「照原值画负 PE」，把该开关置 `false` 即可（仅影响 PE，不影响 PB）。

---

## 10. 本机配置变更与数据清理（关闭示例数据兜底）

### 10.1 起因

查询「中国平安」时图表角标显示「内置数据」。排查结论（有日志与库内证据，非推测）：

1. `601318 中国平安` 本就在内置示例标的池 `_SAMPLE_UNIVERSE` 中，所以**搜得到、画得出**；
2. 库内它**从未有过真实数据** —— 只有 262 行 `is_sample=1` 的示例行；
3. 当时东方财富的日频 K 线域名 `push2his.eastmoney.com` 请求被中断：

```
WARNING app.datasource.eastmoney 东财接口调用失败
  url=https://push2his.eastmoney.com/api/qt/stock/kline/get
  err=Server disconnected without sending a response.
INFO    app.datasource.registry   取数降级 name=eastmoney reason=东财接口不可用 code=601318
INFO    app.service.chart_service 回源取数完成 code=601318 provider=sample rows=262
```

网络探针佐证这不是整体断网，而是**单域名问题**：`searchapi` 返回 HTTP 400（可达）、
`datacenter-web` 返回 HTTP 200（可达），仅 `push2his` 被中断。而图表取数必须同时拿到 K 线，
K 线一挂整条链就降级到 `sample`。

> 补充：缓存覆盖到查询区间的标的（如 `600519`）仍能给出真实数据（实测 HTTP 200 / `isSample=false`）；
> 只有像 `601318` 这种**库里一条真实数据都没有**的标的，才会每次都落到示例数据。

### 10.2 处置

**① 关闭示例数据兜底** —— 新增 `backend/.env`（此前不存在，一直用的是内置默认值），两处差异：

```ini
DATA_PROVIDER_CHAIN=eastmoney   # 移除 sample
ALLOW_SAMPLE_DATA=false         # 示例 provider 根本不装载
```

理由：宁可明确报「数据源不可用」，也不用合成数据冒充真实行情。`allow_sample_data` 全项目只有
一处使用点（`ProviderRegistry._build_chain` 决定是否装载 sample），无其它副作用。

**② 清除库内全部示例数据**（`backend/.tmp/purge_sample.py`，先 dry-run 再 `--apply`）：

| 表 | 删除 | 说明 |
| --- | --- | --- |
| `daily_metrics` | **2611 行** | 000001 平安银行 1827 行（2016–2023 历史遗留）、00700 腾讯控股 522 行、601318 中国平安 262 行 |
| `valuation_bands_cache` | **6 行** | stock_id 1（腾讯）与 9（平安）各 3 行 —— 其区间内已无任何真实数据支撑，属示例来源 |

**保留** `valuation_bands_cache` 中 24 行真实来源的估值带（600519 与 000001，其区间内有真实日频行），
避免把真实分位一并误删。判定规则可复核：逐行检查该估值带 `[start_date, end_date]` 区间内
`is_sample=0` 的行数是否为 0。

### 10.3 验收结果

```
生效配置      provider_chain=['eastmoney']  allow_sample_data=False  已装载数据源=['eastmoney']
请求 601318   HTTP 503  DATA_SOURCE_UNAVAILABLE  data 为空（不再返回任何假行情）
请求 600519   HTTP 200  isSample=false  points=242（缓存覆盖，仍给真实数据）
库状态        daily_metrics 1452 行，is_sample=1 共 0 行
写入副作用    新增行 0、新增示例行 0
```

后端回归：`python -m pytest` → **204 passed**（新增 `.env` 未影响测试）。

清理前状态已备份（含 WAL 内容）：`.tmp-scratch/backup-20260916-before-cleanup.db`（4063 行 / 2611 示例行，校验通过）。

### 10.4 顺带修正的运维坑（重要）

**WAL 模式下不能用 `Copy-Item` 备份 SQLite。** 排查时我先用 `Copy-Item` 复制 `affin.db`，
得到的是**滞后快照**（当时 WAL 有 1.6 MB，主库文件只有 352 KB，最近的提交全在 WAL 里），
副本里真实数据全部"消失"，险些得出错误结论。

正确做法是用备份 API（`backend/.tmp/snapshot.py`）：

```python
src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
dst = sqlite3.connect(target)
src.backup(dst)          # 主库 + WAL 已提交内容一起写入，得到一致快照
```

同时清理脚本末尾执行 `PRAGMA wal_checkpoint(TRUNCATE)`，把 WAL 合并回主库，避免主库文件长期滞后。
本次处置后 `affin.db` 由 352 KB 变为 917 KB，`-wal`/`-shm` 已消失。

### 10.5 遗留说明

`push2his` 被中断属**上游/网络侧**行为（同域其它接口均可达），非代码缺陷。上游恢复后，
重新查询即可由降级前的正常链路写入真实数据；在此之前，无缓存覆盖的标的会返回
`503 DATA_SOURCE_UNAVAILABLE`（这是关闭兜底后的预期行为，前端会显示错误提示而非假数据）。

### 10.6 上游恢复后的复测（2026-09-16 10:52）

复测时 `push2his` **已恢复**。为不污染线上库，复测在**数据库副本**上执行
（`backend/.tmp/verify_final.py`：先 `shutil.copy2` 复制线上库到 `.tmp-scratch/affin-replica-verify.db`，
再把 `DATABASE_URL` 指向副本）：

```
生效配置      provider_chain=['eastmoney']  allow_sample_data=False
请求 601318   HTTP 200  points=898   meta.isSample=False
              meta.source=eastmoney:kline+eastmoney:valuation
请求 600519   HTTP 200  points=726   meta.isSample=False
副本写入副作用  is_sample=1 仍为 0（回源日志 purged_sample=0，无任何合成数据落库）
```

结论：**中国平安不再走示例数据** —— 删掉库内示例行、关掉兜底之后，链路直接从东财取到 898 条真实
序列。线上库此时仍是 1452 行（副本不回写），下次在页面上真实查询 601318 即会写入这批真实数据。

线上库与备份的最终对账：

| 对象 | daily_metrics | is_sample=1 | valuation_bands_cache |
| --- | --- | --- | --- |
| 线上 `backend/data/affin.db` | 1452 | **0** | 27 |
| 清理前备份 `.tmp-scratch/backup-20260916-before-cleanup.db` | 4063 | 2611（其中 601318 占 262） | 30 |

备份 `PRAGMA integrity_check` = `ok`；`stocks` 表中 `601318 中国平安`（id=9, A_SHARE）保留，
仅其 0 条真实数据、0 条示例数据，等下次查询回填。

## 11. 排查「数据源暂时不可用（请求号 4e2f2a0b）」并加两级价格冗余

### 11.1 复现与定位

用户界面提示「数据源暂时不可用，请稍后重试。（请求号 4e2f2a0b）」。请求号直接在
`logs/backend.out.log` 命中：

```
WARNING app.datasource.eastmoney 东财接口调用失败
  url=https://push2his.eastmoney.com/api/qt/stock/kline/get
  err=Server disconnected without sending a response.
INFO    app.datasource.registry  取数降级 name=eastmoney reason=东财接口不可用 code=601766
WARNING app.errors               业务异常 code=DATA_SOURCE_UNAVAILABLE
  rid=4e2f2a0b-... path=/api/v1/stocks/A_SHARE/601766/valuation-chart
```

即 `601766 中国中车` 回源时东财 K 线被掐断，而示例兜底已关闭 → 503。

### 11.2 关键结论：是**路径级**拦截，不是断网

按「同域多端点分别探测」逐层缩小范围（探针 `backend/.tmp/probe_small.py`）：

| 目标 | 结果 |
| --- | --- |
| 通用外网（baidu）、eastmoney 首页、行情页 | 200 可达 |
| `searchapi` 搜索、`datacenter-web` 估值报表、`push2` 实时快照 | 200 可达 |
| `push2his` 的 kline 路径（裸域名 / `1.` / `12.`） | **全部被丢弃** |
| 对 `push2his` 做 TCP 443 握手 | **成功（58 ms）** |

TCP 能通、同域其它接口正常、**唯独 kline 这一个路径的请求被丢弃**——属接口级过滤，
不是断网、不是 DNS、不是代码缺陷。

再按主机分组连打（`backend/.tmp/probe_kline_hosts2.py`，每主机 4 次）发现**并非随机抖动**：

```
0/4   push2his.eastmoney.com        <- 裸域名
0/4   7.push2his.eastmoney.com
4/4   1./2./3./4./5./6./8./9./10./11./12.push2his.eastmoney.com
```

DNS 佐证：裸域名只解析到 **2 个后端 IP**，编号节点解析到 **5 个**；坏掉的正是裸域名那 2 个。

> 说明：该故障状态会变化（12:13 时全部节点均被掐断，12:33 复测时东财已自愈恢复）。
> 排查中为定位范围做了较密集的探测，可能加重了当时的限流，此处如实记录。

### 11.3 处置：给价格序列加两级冗余

原先整个项目只有 `push2his` 一个 K 线来源，单点被拦即全线 503（估值接口明明正常）。
现改为两级：

**第一级 · 主机级回退**（`_KLINE_HOSTS`）：主入口失败后依次尝试编号节点，
逐个试而非原地重试（实测失败是「立即断开」而非超时，换主机更快）。

**第二级 · 跨厂商回退**（`_TENCENT_KLINE_URL`）：整个 kline 路径不可用时，
改用腾讯财经日线（`web.ifzq.gtimg.cn/appstock/app/fqkline/get`）。
实测该接口可达，601766 取到 640 根；单次上限 640 根，故按 `end` **反向分页**
直到覆盖 `start`（详见 `_TENCENT_MAX_PAGES`）。

两条硬约束：

1. **同源约束**：复权与不复权两条序列必须来自同一厂商。同一张图里混两家口径会让
   斜率与分位失真，故东财只成功一半时也整组换源（有测试固化）。
2. **来源标识不混标**：走腾讯时价格来源为 `tencent:kline`，估值仍为
   `eastmoney:valuation`，数据行 `source` 形如 `tencent:kline+eastmoney:valuation`，
   `ProviderResult.provider` 记为 `eastmoney+tencent`。这与 registry
   「来源标识必须反映真实生效者」的约定一致。

**口径差异已实测**：600519 在 2026-09-01~09-15 共 11 个交易日，腾讯「不复权收盘价」
与库内东财 `close_price` 有 **10 天完全一致**，仅 09-15 相差 3.09 元
（东财 1275.84 / 腾讯 1272.75）。已排除「复权价漏写进不复权字段」的可能
（该窗口内腾讯 qfq 与不复权完全相同）。两家偶有单点差异，故必须区分来源。

**合规登记**：新增迁移 `003_tencent_kline_source.sql`，把腾讯登记进
`data_sources`（`PUBLIC_API` + 授权说明），并同步更新 `EastmoneyProvider.license_note`
与模块 docstring 的合规提示。

### 11.4 验收

```
后端测试        python -m pytest -> 215 passed（新增 11 个：主机回退 5 + 腾讯回退 5 + 回退命中日志 1）
前端测试        node --test -> 85 passed；tsc -p jsconfig.json -> 0 error
数据源登记      data_sources 新增 tencent 行（迁移 003 已应用）
```

#### 11.4.1 生产现场一：主机回退救回请求（12:29）

**线上运行日志（12:29）——主机回退在生产中真的救回了这次请求**：

```
东财接口调用失败 url=https://push2his.eastmoney.com/...  err=Server disconnected
K线主机不可用，尝试下一个候选 host=push2his.eastmoney.com
东财接口调用失败 url=https://1.push2his.eastmoney.com/... err=Server disconnected
K线主机不可用，尝试下一个候选 host=1.push2his.eastmoney.com
东财接口调用失败 url=https://2.push2his.eastmoney.com/... err=Server disconnected
K线主机不可用，尝试下一个候选 host=2.push2his.eastmoney.com
回源取数完成 code=601766 provider=eastmoney rows=726 upserted=726        <- HTTP 200
```

裸域名与 `1.`、`2.` 三个候选连续失败（每失败一次记一条日志），**第 4 个候选
`3.push2his` 成功故不产生日志** —— 这正是 §11.2 那张「裸域名与个别节点全挂、
其余节点 4/4」表的现场复现。即：**东财主入口当时并未恢复，是主机级回退把请求救回来的。**

> 这条「成功的候选不产生日志」曾让我误判为「东财已自愈走主链路」。已修正代码：
> 非首个候选命中时补记一行 `K线回退命中 host=... （跳过了 N 个不可用候选）`，
> 并加了对应单测。今后判断「走没走回退」看这一行或响应里的 `meta.sources`，
> **不要只看失败日志的有无**。

#### 11.4.2 生产现场二：跨厂商回退接管（12:5x 与 13:15）

**12:5x 复测：探测的 13 个候选主机（裸域名 + `1.`~`12.`）全部被掐断**，
此时由跨厂商回退接管。（代码里 `_KLINE_HOSTS` 只收录其中 8 个：裸域名 + `1.`~`6.`、`8.`，
其余节点在探测中未表现出额外可用性。）
用库里**没有缓存**的 `600036 招商银行` 实测：

```
600036 招商银行: HTTP 200  points=726  isSample=False
  price 来源  = tencent:kline+eastmoney:valuation
  复权价首/末 = 27.0320 / 40.7100   2023-09-18 .. 2026-09-16
```

**13:13 用 `start.bat` 重启后再复测（走的是修复后的代码）**，用两个库里没有的
历史窗口对 `601766` 强制回源，实测仍然全节点被掐断、由腾讯接管：

```
13:15:11  push2his / 1. / 2. / 3. / 4. / 5. / 6. / 8.  逐个 Server disconnected
13:15:17  东财K线不可用，回退腾讯K线 code=601766 adjust=QFQ
13:15:17  回源取数完成 code=601766 provider=eastmoney+tencent rows=241 upserted=241 purged_sample=0
          -> GET .../valuation-chart?start=2010-01-04&end=2010-12-31  200 OK

13:15:18  （同 8 个候选再次全挂）
13:15:24  回源取数完成 code=601766 provider=eastmoney+tencent rows=16 upserted=16 purged_sample=0
          -> GET .../valuation-chart?start=2015-06-01&end=2015-06-30  200 OK
```

对应响应体（`data.meta`）：

```
2010 窗口：source="tencent:kline"  sources={"price":"tencent:kline"}
          isSample=false  fromCache=false  points=241
          首/末 = 2.9900 (2010-01-04) / 5.0200 (2010-12-31)
2015 窗口：source="tencent:kline"  points=16
          首/末 = 30.2700 (2015-06-08) / 16.2300 (2015-06-30)
```

即：**东财 K 线全节点不可用时工具仍能出图，且界面如实标注来源为腾讯。**
两条回退路径都已在**生产环境**验证过，而非仅单测。

两条交叉校验（证明腾讯取到的是真数据、不是错位序列）：

- `2015-06-08` 才出现首个数据点，与「中国南车/中国北车合并后以中国中车复牌」
  的时间点吻合，区间起点 `2015-06-01` 前几日无数据符合史实；
- 2010 年价格 2.99→5.02 元与 601766 当年区间一致。

**同时确认一条「不是 bug」的现象**：同一时段请求 `2003-01-01~2003-12-31` 返回
`503 DATA_SOURCE_UNAVAILABLE`。原因是 601766 上市于 2008 年，该区间**本就无数据**，
此时两条链路都取不到，降级链如实报「所有数据源均无法提供该区间的数据」，
**没有用合成数据填空** —— 这正是 §1.3 想要的诚实行为。

线上库存量：`601766` / `601318` 各 726 行（12:29 经主机回退写入）、
`600036` 726 行（经腾讯回退写入）、`600519` 726 行、`000001` 726 行；
另加 13:15 经腾讯回退新写入的 601766 2010 年 241 行、2015-06 16 行；`is_sample=1` 恒为 0。

### 11.5 前端来源文案

`frontend/assets/app.js` 的 `sourceLabel()` 按 `":"` 取首段查表；`tencent` 原先不在表内，
界面会直接显示原始串 `tencent:kline+eastmoney:valuation`。已补
`tencent: "腾讯财经公开接口"`，现显示为可读中文来源。
（该函数是 `app.js` 内部闭包、未导出，故无单测覆盖；改动仅为映射表数据、逻辑未变，
`tsc` 严格模式 0 error，前端 85 个测试全绿。）

### 11.6 已知局限（如实记录）

- **服务无法由本次会话永久常驻**：`start.bat` / `scripts/start-service.ps1` 都能正常拉起并通过
  健康检查（`backend.err.log` 只有 `Application startup complete`，无 traceback），
  但沙箱会在**驱动 shell 退出后**回收派生进程树。表现为：启动脚本报「健康检查通过（PID …）
  退出码 0」，几秒后端口又空 —— 这不是服务崩溃，是父 shell 退出的连坐。
  会话内要它活着，就让驱动 shell 挂住（本次即用「启动脚本 + `Start-Sleep` 保持 shell」实现，
  13:13 起持续可用并完成了全部复测）；要它在会话之外长期运行，请自己双击 `start.bat`。
- **上游拦截状态一直在变化**（单节点坏 ↔ 全节点坏 ↔ 短暂恢复），
  故「当前走哪条路径」只代表取样时刻，不构成对上游可用性的承诺。
- 排查期间为定位范围做了较密集的探测，**可能加重了当时的限流**
  （观测到从「单节点坏」扩大到「全节点坏」），如实记录，不把扩大后的状态当作独立结论。
- 港股在腾讯复权参数下实测只返回 `day` 节点，代码接受该节点但**会输出告警**，
  不把「不复权」当作「前复权」静默使用。

---

## 12. 三个指标折线同时可见（各指标独立 Y 轴）+ 搜索历史扩到 3 行 / 20 条

本节对应 2026-09-16 的两条新需求：

1. **在股价 / PE / PB 任一标签页下，另外两个指标的折线也要画出来**，方便看趋势；
   **Y 轴刻度仍以当前标签页的指标为准**，参考折线不必与这条轴对齐。
2. **搜索历史由 1 行扩为 3 行，可记录不少于 20 条。**

### 12.1 为什么不能沿用第 9 节的单 Y 轴

第 9 节把三条折线塞进同一根轴，是为「避免双轴各说各话」。但实测后果是：
股价 1275 ~ 1550、PE 15 ~ 35、PB 4 ~ 12，量纲差一至两个数量级。
同一根轴上，PE/PB 会被压成贴着底边的直线 —— **画了等于没画**，正好违背新需求
「另外两个指标要方便查看趋势」。因此需求本身要求改回多轴。

### 12.2 关键设计：三根轴，但**任一时刻只有一根可见**

既要三条线都看得清，又不能让用户以为三条线共用一套刻度（那是误导）。
落地方案是「**轴与指标一一对应，但只显示激活指标那一根**」：

| 轴 | 归属 | 可见性 | 作用 |
| --- | --- | --- | --- |
| `yAxis[0]` | PRICE | 仅当激活指标为 PRICE | 承载**唯一一套**刻度：轴名、刻度文案、分割线 |
| `yAxis[1]` | PE | 仅当激活指标为 PE | 同上 |
| `yAxis[2]` | PB | 仅当激活指标为 PB | 同上 |

- **激活轴**：`buildYAxis(metric, ctx, range)` —— 可见，范围 = 该指标折线 + 该指标的三条估值线。
- **另外两根**：`buildReferenceYAxis(range)` —— `show:false`，且
  `axisLine / axisTick / axisLabel / splitLine / axisPointer` **全部显式关掉**。
  只负责把参考折线按**它自己的**区间铺满绘图区。

> 为什么要显式关 `splitLine`：ECharts 对 `value` 轴的 `splitLine` **默认是开的**，
> 只写 `show:false` 仍会漏出一套水平网格线，看起来像又出现了第二根轴的刻度。

**下标固定在指标上**（`METRIC_AXIS_INDEX = {PRICE:0, PE:1, PB:2}`），而不是「激活的排第 0」。
这样 `series.yAxisIndex` 在切换指标时保持不变，ECharts 走 `series.id` 合并更新，
不会把折线当新系列重放生长动画 —— 切换跟手且不闪屏。

**参考折线仍画真实值**：不改数据、不裁剪、不改写数值。tooltip 取的是数据点，不是轴，
所以悬停在参考线上读到的仍是真实 PE / PB。

**图例与角标明确告知，不靠用户猜**：

- 激活折线图例后缀「（当前 Y 轴）」，参考折线后缀「（参考）」（估值线不加后缀）；
- 角标下方常驻说明：`另两条为参考折线（按各自区间缩放，仅看走势）`，
  仅在「确实存在参考折线」时出现（`referenceCount > 0`），避免为一条都没画的线解释。

### 12.3 改动文件

| 文件 | 改动 |
| --- | --- |
| `frontend/assets/chart/constants.js` | 新增 `METRIC_AXIS_INDEX`；`TEXT` 增加 `axisActiveSuffix` / `axisReferenceSuffix` / `referenceNote` |
| `frontend/assets/chart/axis.js` | 新增 `buildReferenceYAxis(range)`（隐藏轴）；`buildYAxis` 注释改为「可见轴」 |
| `frontend/assets/chart/series.js` | 折线 `yAxisIndex` 改为 `METRIC_AXIS_INDEX[metric]`（固定绑指标）；`makeLegendFormatter` 增加两种后缀 |
| `frontend/assets/chart/option.js` | 新增 `buildAxes(payload, activeMetric)` / `axisOfMetric(axes, metric)`；`yAxis` 由单对象改为**长度恒为 3 的数组**；`describeChartState` 增加 `referenceCount` |
| `frontend/assets/app.js` | `HISTORY_DISPLAY` 5 → **20**；角标下渲染 `referenceNote`；日志带 `referenceCount` |
| `frontend/assets/app.css` | `.history-items` 改为 `grid-template-rows: repeat(3, auto)` + `grid-auto-flow: column`；新增 `.metric-hint__note` |
| `frontend/index.html` | 注释与 `aria-label` 同步为「三根轴、仅一根可见」 |

### 12.4 搜索历史 3 行 / 20 条

**单条删除**（股票与基金都支持）：

- 每个历史标签右上角有 14px 圆形 `×`（`.history-del`），点它只删**这一条**，
  不会触发选中该标的；没有「清空全部」，避免误操作一次清光。
- 标签本身从 `<button>` 改为 `<span role="button" tabindex="0">`——
  HTML 不允许按钮嵌套按钮，删除钮必须是独立可点击元素；键盘 Enter / 空格仍可选股。
- 删除走 `DELETE /api/v1/search-history?clientId&market&code`（基金为
  `DELETE /api/v1/funds/search-history?clientId&code`），按 `(client_id, market, code)`
  精确定位，只影响自己的匿名身份；幂等，记录不存在时返回 `deleted=0` 而非报错。
- 服务层显式 `commit`，避免「删完立刻刷新」读到删除前的快照。

- **后端无需改动**：`config.search_history_limit` 默认就是 **20**
  （`Field(default=20, ge=1, le=200)`），`SearchHistoryQuery.limit` 上限也是 **20**，去重后按时间倒序返回。
- **前端**：`HISTORY_DISPLAY = 20`，请求 `limit=20`；布局用 CSS Grid 结构性保证 3 行：

  ```css
  .history-items {
    display: grid;
    grid-template-rows: repeat(3, auto);  /* 恒为 3 行, 与容器宽度无关 */
    grid-auto-flow: column;               /* 放满一列再换下一列 */
    grid-auto-columns: max-content;
    justify-content: start;
    align-content: start;
    overflow-x: auto;                     /* 列多了横向滚动, 不破行数 */
  }
  ```

  用 `grid-template-rows` 而不是 `flex-wrap`，是因为 `flex-wrap` 的行数随容器宽度变化，
  拉宽窗口就会从 3 行塌成 2 行 —— 那是「看起来像 3 行」，不是「就是 3 行」。

### 12.5 验收

#### 12.5.1 单元测试与类型检查（全绿）

| 项目 | 结果 |
| --- | --- |
| `node --test "tests/**/*.test.js"`（frontend） | **91 passed / 0 failed**（较上一版 85 增加 6 条） |
| `tsc -p jsconfig.json`（frontend，严格模式） | **exit 0，0 error** |

新增/改写的断言覆盖：`yAxis` 恒为 3 根、**恰好 1 根可见**、隐藏轴无 `splitLine`、
三条折线 `yAxisIndex` 分别 = 0/1/2、估值线跟随激活指标、图例两种后缀、
`referenceCount` 只数真有数据的指标、历史 3 行 CSS、`HISTORY_DISPLAY ∈ [20,20]`。

#### 12.5.2 SSR 真实渲染验证（绕开浏览器沙箱）

沙箱内 `agent-browser` 的**任何读回命令**（`get url` / `eval` / `errors` / `screenshot`）
都会把 PowerShell shell 打成 exit 1 且无输出，浏览器端到端无法在本会话完成。
改用**等效且更强**的验证：用真实 ECharts 5.5.1 `svg` 渲染器（`ssr:true`，不需要 DOM）
渲染**真实模块产出的 option** + **真实后端 payload**（贵州茅台 600519，656 个交易日，非示例数据），
再解析产出的 SVG。

三个指标全部通过（产物：`docs/verification/chart-multi-axis-ssr-preview.html` 可直接肉眼核对）：

| 断言 | PRICE | PE | PB |
| --- | --- | --- | --- |
| `yAxis` 根数 / 可见根数 | 3 / **1** | 3 / **1** | 3 / **1** |
| 可见轴名 | 股价(CNY) | PE(TTM，倍) | PB(MRQ，倍) |
| 可见轴范围（Decimal 推导） | 1000 ~ 1800 步长 200 | 15 ~ 35 步长 5 | 4 ~ 12 步长 2 |
| 三条折线 `yAxisIndex` | 0,1,2 | 0,1,2 | 0,1,2 |
| series 条数（3 折线 + 激活的 3 估值线） | 6 | 6 | 6 |
| SVG 中数字刻度文案数 | **5** | **5** | **5** |
| 图例含「（当前 Y 轴）」/「（参考）」 | ✓ / ✓ | ✓ / ✓ | ✓ / ✓ |

> 「数字刻度文案数 = 5」是**单轴的关键证据**：`AXIS_TARGET_TICKS = 5`，
> 若两根隐藏轴漏出刻度，该数会变成 10 或 15。实测恒为 5，说明屏幕上确实只有一套刻度。

#### 12.5.3 HTTP 层端到端（真实服务 8848）

| 检查 | 结果 |
| --- | --- |
| `GET /api/v1/health` | 200，`database: up`，`eastmoney: available` |
| 部署产物含新代码 | `app.js` 有 `HISTORY_DISPLAY = 20` / `referenceCount`；`option.js` 有 `buildAxes` / `yAxis: buildAxes(...)`；`axis.js` 导出 `buildReferenceYAxis`；`app.css` 有 `grid-template-rows: repeat(3` / `grid-auto-flow: column` / `.metric-hint__note` |
| `GET /search-history?clientId=…&limit=20` | 200，`total=20`，`items` 长 **20** |
| `GET /stocks/A_SHARE/600519/valuation-chart` | 200，**656** 点，`isSample=false`，`source=eastmoney:kline+eastmoney:valuation`；`price` 656 / `pe` 655 / `pb` 655 个非空 → 前端 `referenceCount = 2` |
| `bands` | 三个指标各一组（`price` / `pe` / `pb`，含 high / avg / low / sampleSize） |

### 12.6 已知局限（如实记录）

- **浏览器端到端未能在本会话完成**：受沙箱限制（`agent-browser` 读回即杀 shell），
  上述结论来自「真实模块 + 真实数据 + 真实 ECharts SSR 渲染」与 HTTP 层实测，
  **不含**真实 Chromium 里的最终视觉确认。建议在本机浏览器打开页面肉眼复核一次。
- **参考折线与可见刻度不对齐是刻意设计**（需求明确允许），依靠图例后缀 + 角标说明来
  防止误读；若后续需求要求「三线共用刻度」，则参考折线必然再次被压平，需要另择方案。
- 三根轴按指标固定占位，`grid.left = 68` 与单轴版一致：隐藏轴不渲染刻度，因此不含额外留白。

## 13. 同业对比（2026-10-27）

### 13.1 需求与范围

股票模块新增「同业对比」：搜索添加 2~6 只 A 股 → 逐股指标 + 行业基准 + 同业排名 + 三张图。

- **不支持港股**：行业板块（东财 F10）只覆盖 A 股，硬凑会给出错误基准，故接口只接受 A 股并显式报错。
- 复用既有搜索接口（`market=A_SHARE`），不重复实现搜索。

### 13.2 指标口径（17 项 / 6 组）

| 分组 | 指标 | 行业基准 | 排名方向 |
| --- | --- | --- | --- |
| 行情 | 最新价、涨跌幅、成交额、换手率、量比、一年区间位置 | 除最新价/区间位置外 | 不排名 |
| 规模 | 总市值、流通市值 | ✅ | 越大越前 |
| 估值 | PE(TTM)、PE(动态)、PB(MRQ) | ✅ | 越小越前 |
| 盈利 | ROE(加权)、毛利率、净利率 | ✅ | 越大越前 |
| 成长 | 营收同比、净利同比 | ✅ | 越大越前 |
| 财务结构 | 资产负债率 | ✅ | **不排名**（银行与工商企业不可直接比） |

指标清单在 `app/dto/peer.py` 的 `METRIC_SPECS` 里**只写一份**，随响应下发，前端照此渲染表头。

### 13.3 数据源与字段实测（关键证据）

| 用途 | 来源 |
| --- | --- |
| 行情/估值/市值 | 腾讯 `qt.gtimg.cn`（批量，单次可查多只） |
| 财报指标 | 东财 `datacenter-web` · `RPT_F10_FINANCE_MAINFINADATA` |
| 行业归属/成分 | 东财 `RPT_F10_CORETHEME_BOARDTYPE` |

**为什么不用 push2**：2026-10-27 实测 `push2.eastmoney.com` 及其 `1.`~`9.` 编号节点在连续约 8 次请求后**整体掐断连接**
（`RemoteProtocolError`），而同刻 `push2his`（K 线）、`emweb`、`datacenter-web`、腾讯均正常。
因此本功能**刻意不依赖 push2**，而不是等它恢复。

**字段交叉核对**（600519，2026-10-26 收盘）：腾讯 `[39]` PE(TTM)=**20.72**、`[46]` PB=**6.72**、
`[45]` 总市值=**16875.85 亿**、`[38]` 换手率=**0.33**、`[49]` 量比=**1.00**、`[52]` PE动=**18.95**、
`[53]` PE静=**20.50** —— 与东财 push2 的 `f164/f167/f116/f168/f50/f162/f163` **逐项相等**。

**口径陷阱（已确认）**：东财 F10 的 `ROEJQ`(16.75)、`XSMLL`(89.56)、`ZCFZL`(15.19)、`TOTALOPERATEREVETZ`(1.30)
与 push2 的 `f173/f186/f188/f184` 完全一致，而它们都是**最新报告期**（2026 中报）口径，**不是 TTM**。
因此每个标的都带 `reportPeriod`，前端必须显示。

**行业层级规则**：`BOARD_RANK` 1/2/3 依次是一级/二级/三级行业，**4 以后是地区、概念、风格、指数成分**，不能当同业。
取 rank=2（二级），无二级时退回一级。实测 600519→白酒Ⅱ、000858→白酒Ⅱ、601398→银行Ⅱ、300750→电池，四例一致。

**行业基准自算，不采信上游"行业平均"**：上游用算术平均，遇亏损股会严重失真
（东财个股页行业平均净利率曾出现 280%）。本项目同时给中位数与均值，**中位数为主**。
实测白酒Ⅱ PE 中位 **25.11** vs 均值 **104.43** —— 差距本身就是证据。

### 13.4 实现

| 层 | 文件 | 职责 |
| --- | --- | --- |
| 数据源 | `app/datasource/peer.py` | 腾讯批量行情解析、F10 批量财报/行业/成分；TTL 缓存（行情 60s、财报/行业 6h、成分 1h） |
| DTO | `app/dto/peer.py` | `METRIC_SPECS` 单一事实来源、请求/响应模型 |
| 服务 | `app/service/peer_service.py` | 编排取数、净利/估值聚合、排名与分位、降级告警、60s 结果缓存 |
| 接口 | `app/controller/stocks.py` | `GET /api/v1/stocks/peer-compare?codes=600519,000858` |
| 前端 | `assets/peer.js` + `assets/peer/{table,charts,types}.js` | 视图切换、搜索加标的、表格、雷达/散点/走势 |
| 样式 | `assets/app.css` §同业对比 | 对比表横向滚动、排名徽标、图表容器 |

**表格读法（2026-10-30 调整）**：行业中位数不再单独占一块，而是**内联到每个数值后面**
（浅色括号，如 `20.79（25.92）`），紧跟同业排名角标 `5/14`。
理由：放在表格底部时用户要上下扫视才能比较，并排后一眼就能看出贵/便宜、强/弱。
每只股票用它**自己所属行业**的中位数，跨行业对比时不会串味；个股取值缺失时不再补中位数
（避免渲染成「—（25.11）」被误读成该股取值）。

**自动降级**：行业取数失败 → 仍返回逐股指标并给告警（无排名）；成分股行情不全 → 标注覆盖率；
财报缺失 → 该股财务类为空并提示；行情全挂 → 503。

### 13.5 测试与验收

| 项 | 结果 |
| --- | --- |
| 后端 `pytest` | **264 passed**（原 225 + 新增 39：32 单测 + 7 集成） |
| 前端 `node --test` | **111 passed**（原 91 + 新增 20） |
| `tsc -p jsconfig.json` | **0 error** |
| 真实接口 | 3 只跨 2 行业（19+42 只成分股）**1.10s**；重复请求命中缓存 **0.01s** |
| ECharts SSR | 雷达/散点/走势三图真实渲染通过，跨行业与同行业两种分支均断言 |
| 预览 | `docs/verification/peer-compare-preview.html`（真实数据 + SSR 图快照） |

**本期修出的缺陷（如实记录）**

0. **空态复用了图表遮罩类，把整个页面盖住了**（2026-10-27 用户截图反馈）：
   同业对比的初始空态最初写成 `class="chart-empty"`。该类是给图表容器做居中遮罩的
   `position:absolute; inset:0; background:#fff`，放进视图容器后**相对视口铺满**，
   于是左侧菜单和工具条全被白色遮罩盖住 —— 只剩居中的提示文字，看起来像「功能没做」。
   顶栏因为 `position:sticky; z-index:30` 才没被盖掉。
   **修复**：新增独立的 `.peer-empty`（正常文档流、虚线框），并补 `.view` 的纵向布局；
   同时在 `tests/page-wiring.test.js` 加了 6 条装配断言锁死（空态不得用 `.chart-empty`、
   `.peer-empty` 不得绝对定位、工具条节点齐全、视图默认隐藏等）。
   **教训**：`[hidden]`/遮罩这类全局样式不能跨上下文复用；页面级改动必须有
   「读 HTML/CSS 的装配测试」兜底，光靠模块单测和 SSR 图渲染看不出来。

1. **空数据系列导致 markLine 不绘制**：散点图的行业中位线最初挂在 `data: []` 的系列上，
   浏览器与 SSR 都是空白。ECharts 会整条系列跳过，连带跳过 markLine。改为给一个不可见锚点后正常。
2. **财务指标的行业基准被误关**：最初判断"逐只拉财报太贵"，把 `aggregatable` 设成 False；
   实测东财支持 `(SECUCODE in (...))` 批量过滤后改为 True，请求数并未增加。
3. **前端严格类型**：项目 `tsc` 开了 `strict` + `noUncheckedIndexedAccess`，
   新模块首轮 92 个类型错误，全部通过 JSDoc 注解消除（未使用 `@ts-nocheck`）。

### 13.6 已知局限（不掩盖）

- **仅 A 股**：港股无对应行业板块数据，接口对港股代码会按"缺 6 位"直接拒绝。
- **财务基准存在报告期错配**：成分股中尚未披露最新报告期的公司会沿用其上一期数据，
  行业基准因此是"各自最新一期"的混合口径，已在响应中给出各自的 `reportPeriod`，但未逐个对齐。
- **一年区间位置**取腾讯的 52 周高低，与交易所口径可能存在单点差异。
- **走势图为按需拉取**：复用 `/valuation-chart` 拉近一年日线，某只股票取数失败时该线缺失，不阻塞其余内容。
- **未做浏览器端到端**：受沙箱限制（`agent-browser` 读回即杀 shell），
  本次以「真实接口 + 真实模块 + ECharts SSR」验证，**不含**真实 Chromium 的最终视觉确认，
  建议在本机浏览器复核一次。

---

## 14. 缓存新鲜度判据修正（2026-10-29）

### 14.1 现象

用户在股价/PE/PB 页把终点选到 2026-10-29，图表仍停在 2026-10-20，且界面显示「缓存命中」。
停更 7 个交易日，**没有任何提示**。

### 14.2 根因（两处）

1. **末端判据用了固定天数**：`_cache_is_fresh` 为 `latest >= end - 10 天`。
   10-20 距 10-29 只有 9 天 < 10，被判「新鲜」→ 直接命中缓存。
   这 10 天本意是吸收周末/节假日，却把**缺失的交易日一起吸收了**。
   同一缺陷对历史区间同样成立：先查 08-25、再查 09-01，08-26~09-01 会被静默吞掉。
2. **`meta.fromCache` 混了两个来源**：原写法 `metrics_from_cache and bands_hit`。
   行情确实是缓存里的旧数据、只是估值带重算过时，它返回 `false`（显示"回源"），
   反而**掩盖**了缓存陈旧。

### 14.3 修复

- 新增 `expected_last_trading_day(end, today)`：`end >= 今天` 时锚点取「今天-1 天」
  （当日 K 线未收盘）；`end < 今天` 时锚点**就是 end**（历史区间减一天会吞掉 end 当天）；
  锚点落在周末回退到周五。
- `_cache_is_fresh` 改为「最新行 ≥ 应到交易日」。落后时仅一个例外允许跳过回源，
  三条**同时**满足：15 分钟内刚回源 ＋ 那次拿到的上游最新日 == 缓存最新日 ＋ 那次终点与本次相同。
  记录在 `ChartService._last_upstream`（进程内，不落库），避免节假日/长期停牌反复打上游。
- `meta.fromCache` 改为**只表示行情/估值序列来自缓存**，不再与估值带是否复用做与运算。

### 14.4 验证

| 项 | 结果 |
| --- | --- |
| 真实数据（快照库，600036，end=2026-10-29） | 修前 `dataDate=2026-10-20 / 720 点`；修后 `2026-10-29 / 727 点`，`fromCache=false` |
| 同一请求再来一次 | `fromCache=true`，`dataDate=2026-10-29`（正确命中） |
| 历史窗口（601318、000001，end=2026-10-21） | 均补到 `2026-10-21`（原停 10-20） |
| 后端 `pytest` | **286 passed**（新增 22 条缓存判据单测） |

### 14.6 静态资源加 Cache-Control: no-cache（2026-10-30）

**现象**：同业对比表格里"行业中位数括号"没出现，但服务端 `curl /assets/peer.js`
拿到的**已经是新代码**（含 `peer-median`、不含 `medianCells`）。

**根因**：Starlette 的 `StaticFiles` 默认只发 `ETag` / `Last-Modified`、**不发 Cache-Control**，
浏览器于是按「启发式新鲜度」（约文件 mtime 之后 10% 的时间）直接复用缓存、不来校验。
页面若不重新加载，ES module 就不会重新取 —— 改了前端却看不到效果。

**修复**：`app/main.py` 新增 `NoCacheStaticFiles`，给 `/assets` 与 `/vendor` 的响应补
`Cache-Control: no-cache`（**不是**不缓存，而是每次使用前回源校验：文件没变仍返回 304）。
接口响应不加该头。回归测试见 `tests/integration/test_static_cache.py`（8 条）。

**给使用者的提示**：改造前就已经打开着的页面，仍需要一次硬刷新（Ctrl+Shift+R）才会换掉
内存里的旧模块；此后前端改动普通刷新即可生效。

### 14.5 顺带修掉的一个性能缺陷

`PeerDataProvider.__init__` 里急切创建 `httpx.Client`。本机实测**单次构造约 4.1 秒**
（构建 SSL 上下文），而测试每个用例都会新建 Container → 未使用同业对比的用例也白付 4 秒，
整个套件从 45 秒被拖到 5 分钟以上（一度看起来像死锁）。改为**首次请求时才建**
（`client` property），构造耗时降到 0.000s。

---

## 15. 基金模块（2026-11-08）

### 15.1 需求与调研结论

解锁顶部「基金」Tab，做基金搜索 + 近年净值走势；「高估低估」「均值线」这类说法若有行业依据，一并仿照股价 PE/PB 的形态做出来。

调研了且慢 / 蛋卷 / 韭圈儿 / 理杏仁 / 乌龟量化 / 中证指数官网等工具的口径，结论有一条必须先讲清楚：

> **基金本身没有 PE / PB。** 主流工具的「估值红绿灯」指的是**指数或 ETF 所跟踪指数**的 PE/PB 历史百分位（常用 P20/P50/P80 或 30%/70% 划低 / 中 / 高）。
> 主动基金没有固定跟踪指数，没有可靠估值锚；业界只能参考全 A 等权 PE 分位、行业指数估值、前十大重仓股估值或历史回撤，都不是基金自身的估值。
> 均线法是另一套东西：定投场景常用 120 日 / 250 日均线判断价格相对趋势的位置，属于**位置指标**，不是估值。

因此本模块**不伪造基金 PE/PB**，而是把股价 PE/PB 的三条线形态复刻为「净值在所选区间内的 **P80 / P50 / P20 历史位置分位线**」，并在字段名、红绿灯文案、免责声明与页面说明卡里明确写「位置 ≠ 估值」。真正想要指数估值时，应去看跟踪指数的 PE/PB 分位；本模块不提供，也不假装提供。

### 15.2 数据源选型（实测，不靠记忆）

| 接口 | 结论 |
| --- | --- |
| `fund.eastmoney.com/js/fundcode_search.js` | 全量清单 28297 只，含代码 / 拼音首字母 / 名称 / 分类 / 全拼。一次拉取后进程内 TTL 缓存，搜索纯本地，支持代码 / 名称 / 拼音；上游挂了降级到本地已缓存档案 |
| `fund.eastmoney.com/pingzhongdata/{code}.js` | **主数据源**。一次给全历史：`Data_netWorthTrend`（单位净值 + 日增长率 + 分红）、`Data_ACWorthTrend`（累计净值）、`fS_name`。110022 实测 3919 点（2010-08-20 ~ 2026-11-06） |
| `api.fund.eastmoney.com/f10/lsjz` | 不用于主链路。实测 **pageSize 被上游钉死为 20 行**，传 50/100/200 仍只给 20 行，传 ≥500 直接返回空壳；10 年数据要翻上百页。仅保留其字段口径作校验（`FSRQ/DWJZ/LJJZ/JZZZL`） |

**两个容易出错的口径**（均已写进代码注释并有单测锁死）：

1. 净值序列时间戳是「北京时间当日 00:00」按 UTC 存储，即 UTC 前一天 16:00。解析必须 **+8h** 再取日期，否则整条曲线错一天。实测 `1793894400000` → 北京 2026-11-06，与 lsjz 的 `FSRQ` 一致。
2. 走势图默认用**累计净值**（单位净值 + 历次分红），分红日不会出现假跌；单位净值是申赎计价；复权净值由日增长率连乘还原、含红利再投资，但受上游日增长率仅两位小数的四舍五入影响，存在轻微累积误差（110022 实测 3.0028 vs 3.0050，约 0.07%），已在页面说明卡如实标注。
3. 货币型基金报的是每万份收益、没有标准净值曲线，显式识别并拒绝，不把 1.0000 的常数序列伪装成走势。

### 15.3 实现要点

- **命名空间完全独立**：新增 `funds / fund_nav / fund_nav_coverage` 三表（`migrations/005_fund.sql`）、独立 controller / DTO / service / datasource / repository。基金代码同为 6 位数字，会与 A 股代码段撞号；若复用 `stocks` 或给 `Market` 加 `FUND`，会污染搜索 / 图表 / 同业对比的每条既有链路。
- **缓存策略与 004 的差异**：基金数据源一次就给**全历史**，不存在股票那种「只问了 3 年」的静默截断。判定简化为「做过一次全量回源 + 末端新鲜（净值 T+1 公布，允许滞后 4 天）」。`fund_nav_coverage` 记的是**实际拿到的全历史边界**而非请求窗口 —— 这里记数据边界是诚实的，因为确实拿到了全部，与 004 的语境不同。
- **均线** `MA120 / MA250` 基于**全历史**滑动和计算（O(n)、全程 Decimal），因此查询窗口开头就有正确均线值，不会前 250 个点空着；样本不足或窗口内含空值返回 `None`，前端断线不补零。
- **分位带**复用 `domain.valuation.compute_bands`（线性插值、Decimal），净值恒正故 `drop_non_positive=False`；当前位置分位用 midrank，配合 P20/P80 给出 LOW / MID / HIGH 三色标签。
- **切换净值口径会重新请求**（本地缓存命中很快），因为三条分位线必须按当前口径重算；这与股价模块「一次下发三套估值带、切换只重绘」不同，是刻意的。

### 15.4 验证

- 后端全量 `pytest`：**328 passed**（原 294 + 新增 34）；前端 `node --test "tests/**/*.test.js"`：**138 passed**（原 122 + 新增 16）。
- 真实接口实测：搜索 `110022` → 易方达消费行业股票；3 年走势 728 点，P80/P50/P20 = 3.6126 / 3.4470 / 3.1218，当前位置 15.87%（历史偏低位置），`asOf` 2026-11-06；扩大到 5 年命中缓存且起点正确，**无静默截断**。
- 原有股票链路（health / 搜索 / 同业对比）在重启后复核正常，未受新表与新路由影响。

### 15.5 已知局限（如实记录）

- **不提供指数 PE/PB 估值分位**。这是基金「贵不贵」的正确口径，但需接入指数估值数据源（中证指数官网或第三方授权数据），本期未做；页面明确提示用户「指数基金应看跟踪指数的 PE/PB 分位」。
- **不含持仓穿透**，因此主动基金无法给出基于重仓股的估值参考。
- 复权净值为日增长率连乘还原，有上述轻微累积误差；分红密集的基金误差可能更明显。
- 净值分位是**相对所选窗口**的，换时间区间结论就会变，不能跨区间比较；也不预测涨跌。
- 天天基金接口为公开网页接口、非官方承诺的开放 API，已登记 `data_sources`；生产部署前应替换为已签署授权协议的数据源。

### 15.6 模糊词搜索与基金档案卡（同日追加）

用户反馈「基金不同于股票，要给模糊词搜索」且「搜完不能只有一张图」，补了两块：

**模糊搜索**：基金名称长、同系列有大量 A/C/E/美元现汇份额，用户通常只记得主题词、公司名或分类词。
因此搜索从「整串包含」升级为：
- **多词 AND**：按空格/逗号/顿号拆词，每个词都要命中，如「白酒 指数」「易方达 消费」「债券 QDII」
- **分类词**：`category`（指数型 / 债券型 / QDII）参与匹配
- **中文非连续字符**：「招白指」也能命中「招商中证白酒指数」，但作为最低优先级
- **相关性排序**：代码精确 > 代码前缀 > 名称前缀 > 名称包含 > 分类 > 拼音 > 模糊；同分按名称长度、代码排
  （短名称优先，避免「易方达标普消费品指数美元现汇A」压过「易方达消费精选股票」）
- 返回**总命中数**，宽泛词（「新能源」227 只）会提示「共匹配 N 只，显示前 10 只」
- 上游清单挂掉时，本地降级路径用**同一套评分函数**，不会「断网后连刚看过的基金都搜不出来」

**档案卡** `GET /api/v1/funds/{code}/profile`：从概况页解析并展示分类、成立日（以首个净值日近似）、
最新单位/累计净值与日涨跌、近 1/3/6/12 月收益、规模及报告期、现任基金经理（星级/任职年限/管理规模）、
原/现申购费率与最小申购金额、股票/债券/现金占比、机构/个人持有比例、业绩评价分、前十大重仓股代码。
涨红跌绿沿用 A 股配色；缺失字段显示「—」不补零。

- 新增 `migrations/006_fund_profile.sql`：档案整段 JSON 存 `fund_profiles`，**不建 30 个列**
  （上游字段常增减），24 小时缓存，避免每次重下 568KB 概况页；`fromCache` 是请求级状态，不写进缓存。
- 变量名反直觉，已写进代码注释并单测锁死：`syl_1n`=近1年、`syl_6y`=近6月、`syl_3y`=近3月、`syl_1y`=近1月。
- 口径如实标注：规模/资产配置/持有人结构是**最近报告期**，阶段收益是第三方快照，以基金公司公告为准。

**局限**：档案不含跟踪指数名称、基金公司、业绩比较基准与基金合同成立日（上游概况页未提供，需 F10 接口补）；
重仓股只有代码没有名称，避免为 10 个代码额外发 10 次请求。

### 15.7 模拟定投回测（同日追加）

用户问「有没有必要做模拟定投」并要求：四种频率 + 方案对比 + 支付宝式智能扣款。
**结论是有必要，但这类回测极易误导**：换区间结论常反转、天然忽略费用、且「哪个频率更明智」
容易被当成收益承诺。因此实现重点放在「等额总投入对比 + 多起点稳健性检验 + 中性结论文案」。

**调研来源与还原口径**：
- 支付宝《基金定投协议》（render.alipay.com）：扣款日遇非工作日**顺延至下一交易日**，
  「顺延后与下一个扣款日重合则仅扣一次款」，设置计划当日不扣款，按顺延当日净值确认份额。
- 慧定投（蚂蚁财富）：T 日用 **T-1 日**的「指数收盘价 / 指数 N 日均线 / 近 10 日振幅」决定扣款率，
  参考指数沪深300 / 中证500 / 创业板指，均线 180 / 250 / 500 日，官方口径扣款率 **60%~210%**。
  档位（按公开资料还原，**非支付宝当前官方参数**）：
  高于均线 0~15% / 15~50% / 50~100% / >100% → 90% / 80% / 70% / 60%；
  低于均线且近 10 日振幅 ≤5% → 180%~210%（越跌越买）；
  低于均线但近 10 日振幅 >5% → 60%~110%（判定为快速下跌初期，先观望，防抄底在半山腰）。
  部分二手资料把低波动上限写到 230%，此处从官方宣传的 210% 保守口径截断。
- 「级差」概念落成 `intensity`（稳健 0.5 / 标准 1.0 / 激进 1.5），对相对 100% 的偏移量做缩放并 clamp。

**四种频率**：每个交易日 / 每周（指定周一至周五）/ 每两周（同周几隔周）/ 每月（1~28 号）。
预设按「年度对比预算」自动折算每期金额（244 / 52 / 26 / 12 次），让四种频率**总投入大致相同**，
否则日投与月投的绝对收益根本没有可比性。

**两种智能锚**：`MA_INDEX` 用参考指数日线（沪深300 等，`007_index_daily.sql` 缓存 5304 根、
2005 起，足够 MA500 预热）；`MA_NAV` 用基金自身复权净值均线。
指数不可用时如实告警并退化为定额，不伪造信号。

**回测口径**：计价用**复权净值**（含红利再投资），份额 = 当期金额 / T 日复权净值，
期末市值 = 总份额 × 期末复权净值；未计申赎费、税费、滑点与止盈；年化用 **XIRR**（不规则现金流），
不是「总收益 / 总投入」；最大回撤基于持仓市值曲线。
`robustness()` 从起始日每 6 个月取一个新起点（至少留 2 年），统计平均收益率、最好/最差与
「跑赢定额方案的起点占比」，用来回答「长期来看哪种更明智」——而不是拿单一区间下结论。

**实测（110022，2021-11-08 ~ 2026-11-08）**：
每日 / 每周三 / 每月5号定额收益率 −15.83% / −15.84% / −15.78%（频率差异仅 0.06 个百分点），
慧定投 −15.90% 但年化 XIRR −6.56% 反而优于定额，多起点 7 个窗口中跑赢定额 71.43%。
这正好说明**单一区间的最优方案与多起点稳健性可以给出不同答案**，页面结论文案如实并列两者。

**已知局限**：不含止盈卖出、申赎费与税费；复权净值由日增长率连乘还原有约 0.07% 累积误差；
指数与基金交易日对齐时按「<= T-1 的最近指数日」取值；智能扣款档位为公开资料还原，
与支付宝当前线上规则可能不一致；历史回测不构成投资建议。

### 15.8 按「趋势型资产」的方法论改进（同日追加）

用户提出：红利低波这类波动上行的指数基金，直接用简单「高估/低估」是否不合适、该对比什么。
讨论结论：分位线隐含均值回归假设，而红利低波的收益来自股息再投资 + 低波/质量因子，
定价锚是**利率与股息**而非自己的历史价格；慧定投式「高于均线减仓」对趋势资产更可能是反向的。
于是按「先补能真实算出的对比，再谈估值」的顺序改造。

**股债利差如实留白**：实测东财 `RPT_BOND_YIELD` / `RPT_VALUEINDEX_DET` 报表已失效、
`100.BOND_CN10Y` 行情返回空，暂无法取得可信的指数股息率与 10 年期国债收益率序列。
因此**不猜测、不给假数据**，只在资产状态卡与免责说明里写明「更该看股债利差，本工具暂未接入授权数据源」。

**新增对比维度**（全部基于已有净值，无新上游）：
1. **分红口径**：`REINVEST` 用复权净值计价（含红利再投）；`CASH` 按单位净值买入，
   从「累计净值 − 单位净值」的跳增推断每份现金分红，按当日持有份额结算到现金账户，期末加回。
   上游净值只有 4 位小数，用 0.0001 阈值滤掉舍入噪声。
2. **期初一次性买入** `LUMP_SUM`：同样总资金在起始日后第一个交易日一次买入，
   作为定投的机会成本对照；排期只扣一次，但价值曲线按每个交易日完整生成。
3. **机会成本基准**：同样扣款放进固定年化（默认 1.5%）现金账户的期末值，
   明确标注「假设值，不是任何真实货基/债券产品收益」。
4. **回撤加仓策略** `DRAWDOWN`：按「相对自身历史高点的回撤」分档（<5% 正常投、
   5/10/20/30% 逐步加码，上限 210%），**不假设均值回归**，创新高时按基础金额而不减仓。
5. **资产状态量**：最新复权净值、距历史高点回撤、相对 MA250 偏离、近 1/3 年涨幅、
   近一年年化波动率，以及 `trendLike` 判定（站上 MA250 且近三年为正）。
   趋势型资产会给出明确提示「位置分位长期偏高不代表贵贱」，并在走势页的位置卡与
   「这张图怎么看」说明卡里同步写明，不再让人把价格位置误读成估值。

**实测（012708 东方红中证红利低波动指数A，2022-01-01 ~ 2026-11-08，7 个方案）**：
四种频率定额收益率 25.53%~25.98%（差异 <0.5 个百分点）；**期初一次性 53.88%**，
多起点 6 个窗口里跑赢定额 100%；现金分红口径 24.34%（分红现金 5502.45 元）低于红利再投 25.53%；
回撤加仓 26.08%。资产状态：站上 MA250 3.87%、近三年 +32.95%、近一年波动 11.67%、
当前回撤 0.30% → `trendLike=true`。这组结果正是上一轮判断的实证：
**趋势上行资产里，定投的机会成本与分红再投的复利贡献，比「日投还是周投」重要得多。**

**口径与局限**：现金分红按「累计净值−单位净值」推断，若上游两个序列精度不一致会有误差；
一次性买入的总投入由前端按「年度预算 × 区间年数」折算，是近似等额而非精确等额；
回测仍不含申赎费、税费、止盈；年化用 XIRR；历史回测不构成投资建议。

### 15.9 基金页面整体改版：三层结构 + 分类搜索 + 历史（同日追加）

用户要求把基金页整体重排为上中下三层，并把「净值走势/历史位置」与「模拟定投」拆成两个子视图。

**结构（第一层不动）**：
- 第一层：顶部「股票 / 基金」Tab，与原有一致，未改动。
- 第二层（搜索层）：搜索框 + **分类下拉** + **最近搜索（10 条）**。
  「已选基金」指示器也从这里展示，提示当前选的是哪只。
- 中间公共区：基金档案卡（分类、成立日、规模、经理、费率、资产配置、重仓股…），
  两个子视图共用，不重复加载。
- 第三层：左侧二级菜单拆成 **净值走势 / 历史位置** 与 **模拟定投** 两项；
  右侧内容按 `data-fund-pane` 属性分组显隐，切换视图不必搬运 DOM。

**分类体系**（`app/domain/fund_category.py`，前后端单一真源）：
- 天天基金清单的 category 原始值实测有 **33 种**（「债券型-混合二级」「QDII-混合偏股」
  「FOF-稳健型」…），直接展示等于把内部编码暴露给用户，因此按支付宝/蚂蚁财富的方式整理：
  - 一级（资产类型）：全部 / 股票型 / 混合型 / 债券型 / 指数型 / QDII / 货币型 / FOF /
    场内ETF / 其他（REITs、商品）
  - 二级细分：债券型、指数型、混合型、QDII、货币型、FOF 各自的细分类
- **场内ETF 在清单里并不单列**（ETF 与其联接基金混在「指数型-股票」等分类里），
  只能按名称判定：名称含 ETF 且不含「联接」。
- 搜索接口新增 `category` 参数：先按分类缩小候选池再做模糊匹配，
  所以 total 是「该分类内的匹配数」，可搜全部分类也可只在某个分类内搜。
  实测「红利」：全部分类 579 只 / 指数型 349 / 债券型 21 / 场内ETF 98。

**搜索历史**：
- 新表 `fund_search_histories`（`migrations/008_fund_search_history.sql`），
  与股票的 `search_histories` 分开（后者带 stock_id 外键与 market，语义是「证券」）。
- 去重键 `(client_id, code)`，同一只基金只留最新一条，最多保留 **10 条**；
  clientId 与股票模块共用同一个 localStorage key（`affin.clientId`），历史都在同一身份下。
- **修掉一个竞态**：FastAPI 的 yield 依赖清理发生在**响应发送之后**，
  「POST 写历史 → 紧接着 GET 读历史」会读不到刚写入的记录（实测复现）。
  因此 `record_search` 里显式 `session.commit()`（单条 insert，提前提交无副作用）。
- **单条删除**：`DELETE /api/v1/funds/search-history?clientId&code`，
  标签右上角圆形 `×` 触发，语义与实现同股票侧（幂等、按 client_id 隔离、
  删除后显式 commit）；前端 `fund/view.js` 的 chip 同样改为
  `<span role="button">` + 内嵌 `.history-del`。

**点击搜索结果直接出数据**：点选候选或历史记录后，按**当前所在子视图**直接加载——
在「净值走势」出走势图与档案卡，在「模拟定投」直接跑一次回测（`runDca()`），
不用再点「查询」。

**快捷回测年限（2026-11-22）**：模拟定投在手动起止日期之外，新增「近 1~6 年」6 个按钮，
按**当天本地日期**倒推（不是 365.25 天估算，闰日钳到 2 月 28 日），默认高亮近 5 年。
点一下即设好区间、同步重算等额预算（含期初一次性买入总额）；若已选中基金，直接触发回测，
不再需要点「开始回测」。手动改日期会自动取消快捷高亮。

**两图配色对应（2026-11-22）**：右下角「总收益率 / 年化收益率」柱状图的 X 轴方案名，
改用与左侧持仓市值折线完全相同的 `PALETTE` 方案色（ECharts rich 文本按序号上色）。
方案名自行截断到 12 字并转义 `|{}`，不让 ECharts 的 `overflow: truncate` 破坏 rich 标记；
柱子本身仍按涨红跌绿 / 年化橙色，图例与tooltip 不受影响。

**验证**：后端基金相关 51 例全过，前端 156 例全过；真实服务实测分类过滤、分类+模糊词组合、
历史读写（含 POST 后立刻 GET）均正常；`data-fund-pane` 标记 4 处、两个子视图菜单就位；
股票链路 health 正常。

### 15.10 合入后的两处回归：启动性能与严格类型（2026-11-09）

基金模块是从远程分支合入的，合入后出现两处回归。两处都不是新功能，而是**既有约定被打破**。

**（1）启动性能：`httpx.Client` 又被急切创建了**

- 现象：`Container` 构造 **8.2 秒**（改前 0.03 秒），集成测试跑到第 22 个就超时。
- 根因：新增的 `FundDataProvider.__init__` 与 `IndexDataProvider.__init__` 直接
  `httpx.Client(...)`。本机 SSL 上下文构造一次约 **4.1 秒**，两个实例就吃掉 8 秒以上。
  这与 §14.5 修过的是**同一个坑**，只是换了模块。
- 修复：与 `PeerDataProvider` 一致，改为 `self._client: Optional[httpx.Client] = client`
  + `client` property 懒加载；`close()` 用 `self._owns_client` 判断归属，
  不替调用方关它传进来的客户端。
- 效果：`Container` 构造 8.2s → **0.03s**，后端 381 例 **57 秒**跑完。
- **约定**：数据源 provider 一律按需建 http 客户端；合入外部代码后要复查这一条。

**（2）严格类型：230 个 `tsc` 错误**

- 现象：`tsc -p jsconfig.json` 由 0 error 变成 **230 error**。分布：
  `fund/dca/view.js` 89、`fund/view.js` 69、`fund/option.js` 24、`fund/dca/option.js` 15、
  `fund/validate.js` 14、`fund/profile.js` 8、`fund/dca/validate.js` 7、`app.js` 3、
  `fund/dca/constants.js` 1。主要是 `TS7006`（参数隐式 any，112 个）与
  `TS2339`（属性不存在于 `never`/`Element`，81 个）。
- **不采用**「给新文件放宽 `checkJs`/加 `@ts-nocheck`」：那会把已有的契约保护一起关掉。
  按项目既有风格补齐注解，让检查继续有效。
- 新增 `frontend/assets/fund/types.js`：只有 JSDoc typedef、无运行时代码（末尾 `export {}`
  使其成为模块），字段与 `app/dto/fund.py`、`app/dto/dca.py` 一一对应，
  与 `assets/peer/types.js` 同一套做法。
- 三个「一处注解治一片」的改动：
  - `isObject(v)` 写成 **类型谓词** `@returns {v is Record<string, unknown>}`，
    `validate*.js` 里几十处 `as any` 断言随之删掉；
  - `el(id)` 补 `@returns {HTMLElement}`，另加 `field(id)`（input/select 通用，都有 `.value`）
    与 `button(id)`（`.disabled`），替代原来的「用 `HTMLElement` 硬取 `.value`」；
  - `state` 用 `@typedef` + `@type` 显式声明，否则 `fund: null` 会被推断成 `null` 类型，
    后续 `state.fund.code` 全报 `never`。
- 顺带改掉 4 处**同一含义但更安全**的写法（不改行为）：
  - `window.echarts.init` → `echarts.init`，与 `app.js`/`peer.js` 一致（`window.echarts`
    没有全局声明，且裸全局本就可用）；
  - `ensureChart()` / `ensureCharts()` 改为**返回实例**，调用方不再对 `state.chart`
    做「刚赋值又判空」的二次收窄；
  - `readItems()` 只保留 `code`/`name` 均为字符串的历史项（后端
    `FundSearchHistoryItem` 正是这三个字段，已核对）；
  - 日期相减改成 `.getTime()` 相减（Date 直接相减在严格模式下不合法）。
- `app.js` 两处：`activeView` 的类型联合补上 `"fund-dca"`；`showFundView(name)` 显式窄化成
  `name === "fund-dca" ? "fund-dca" : "fund-nav"` —— `isFund` 是布尔变量，`tsc` 不会据此收窄。

**验证**：

| 项 | 结果 |
| --- | --- |
| `pytest`（junit 解析） | **381 tests, 0 failures, 0 errors**（57s） |
| `node --test "tests/**/*.test.js"` | **158 passed** |
| `tsc -p jsconfig.json` | **exit 0，0 error** |
| 真实服务 11 项探测 | health / 搜索 / 分类 / 静态资源 `no-cache` / `types.js` / nav-chart（352 点，回源）/ 档案 / dca-backtest（1 方案，352 点曲线）/ 搜索历史 / 股票 valuation-chart（447 点）**全部 PASS** |
| DOM 桩冒烟（临时脚本，不入库） | `initFundView` → 输入搜索 → Enter 选中 → 切「模拟定投」→ 切回「净值走势」，**0 异常**；档案网格、元信息条、历史、回测表格与结论均已产出，`setOption` 调用 4 次（走势图 2 次 + 定投曲线/柱状各 1 次）、实例 3 个 |

### 15.10 基金对比（第三个子菜单，2026-11-09）

用户需求：左侧增加第三个子菜单「基金对比」，2~4 只基金按年份给走势图，不同基金不同颜色，
并参考天天基金/支付宝等平台，把比较秀的案例功能也抄过来。

**调研结论（2026-11-09 检索）**：
- 天天基金 APP「PK 对比」：最多 5 只，走势图可切指标与时间段（1/2/3/5 年等），
  业绩表现给收益率/排名/百分位，往下是盈利概率、投资组合、**风险数据（近 1 年波动率、
  夏普比率、最大回撤）**、持有人结构、基金经理、基本信息。
- 支付宝「PK」：详情页底部入口，添加 2~5 只（自选/最近浏览/搜索），
  风险收益特征里横向看夏普比率与最大回撤；业绩走势可与沪深300、同类均值对比。
- 且慢（qieman）资产配置工具：**相关性自查**（-1~1），专门用来发现「买了几只其实走势一样、
  没有分散风险」的基金 —— 这是本次抄过来的「比较秀」功能。

**实现**：
1. 左侧菜单加第三项 `fund-compare`；第三层右内容新增 `data-fund-pane="fund-compare"` 面板，
   与净值走势、模拟定投三选一显隐。
2. 对比篮：搜索框复用 `/funds/search`，可添加 2~4 只，带配色圆点与移除按钮，去重。
3. **归一化**（核心）：不同基金净值量级不同（1.0 与 4.5），不能直接画在一起。
   以**共同可比起点**（最晚成立基金的净值起始日）统一归一为累计收益率（0% 起点），
   只取所有基金都有净值的共同交易日，避免前向填充假装「没数据的日子没跌」。
4. 走势图：ECharts time 轴，多色折线（蓝/橙/紫/绿），0% 基准线，
   可选叠加沪深300 / 中证500 / 创业板指（灰色虚线）。
5. 时间段：1 / 3 / 5 / 10 年快捷；也支持自定义起止日期。
6. **指标对比表**：区间收益、年化、最大回撤、年化波动率、夏普比率、上涨交易日占比（涨红跌绿）。
7. **阶段涨幅表**：近 1 月 / 3 月 / 6 月 / 1 年 / 3 年；区间不足时显示「—」而非 0。
8. **相关性矩阵**：共同交易日日收益率的 Pearson 相关，≥0.8 标红并提示「走势高度同步，
   同时持有分散风险的作用有限」。样本不足 30 日不计算。
9. 口径提示与免责声明常驻（复权净值、未计费用、夏普按 1.5% 无风险利率估算、
   历史业绩不代表未来）。

**真实数据实测（2026-11-09）**：110022 易方达消费 / 012708 东方红红利低波 /
161725 招商中证白酒，近 3 年 + 沪深300：727 个共同交易日，4 条曲线；
区间收益 -18.41% / +37.69% / -43.76%，沪深300 +12.22%；
相关性矩阵里「消费 vs 白酒 = 0.9041」高度相关，红利低波与两者分别为 0.5785 / 0.4989 ——
正好演示了相关性矩阵的价值（同持消费+白酒分散作用有限）。

**浏览器实测（Edge）**：点「基金对比」菜单 → 面板出现且走势图/定投组隐藏 →
「载入示例」自动跑出 2 只基金 + 基准的曲线、指标表、阶段涨幅表 →
搜索「白酒」点选候选后变成 3/4 →「开始对比」重跑出三条彩色曲线与三行指标。

**已知局限**：相关性只做 Pearson 线性相关，不做滚动相关；未提供同类排名/百分位、
基金经理与持仓重合度（需另接授权数据源）；夏普按固定 1.5% 无风险利率假设，
不是真实货基/国债收益；未做「基准跟踪误差」与「超额收益」分解。

### 15.11 股票模块「财报数据」（2026-11-15）

需求：股票左侧新增「财报数据」菜单，用图表展示搜索标的的财报趋势，
要通用且全量、不同行业展示不同重点指标，**数据必须真实、杜绝编造**。

**数据源选型（先验证再动手）**：
- 实测东财 F10 的三表 JSON 接口（`lrbAjaxNew` / `zcfzbAjaxNew` / `xjllbAjaxNew`）已 302 改版；
- 但 `RPT_F10_FINANCE_MAINFINADATA` 稳定可用，**单表 165 个字段**，
  同时包含通用指标与银行 / 保险 / 证券的专属字段，且自带 `ORG_TYPE` 行业类型。
- 于是只接这一个接口，就能满足「通用 + 全量 + 分行业」三个要求，无需再拉行业分类。

**四套模板（按 ORG_TYPE 自动切换）**：
| 类型 | 图表重点 | 典型指标 | 实测指标数 |
|---|---|---|---|
| 通用（含地产、消费等） | 成长 / 盈利 / 偿债 / 每股现金流 | 营收、归母净利、毛利率、ROE、资产负债率 | 29 |
| 银行 | 资产质量 / 资本充足 / 存贷结构 | 不良贷款率、拨备覆盖率、资本充足率、存贷比 | 15 |
| 保险 | 保费 / 赔付 / 新业务价值 | 已赚保费、赔付支出、新业务价值及率、偿付能力 | 11 |
| 证券 | 净资本 / 业务结构 | 净资本、净资产、每股指标、ROE | 12 |

**图表设计**（每套模板 4 张，两列并排）：
- 金额统一换算成**亿元**（上游是元，否则坐标轴是 1e11 天文数字），比率保持百分数；
- `bar_line` 双轴：柱子看规模、折线看同比增速；`line` 单轴看比率；`bar` 看每股指标；
- 每张图配一句「怎么看」的说明（如「不良率上升 + 拨备覆盖率下降 = 资产质量恶化」）。

**真实性保障**（对应用户第 3 条要求）：
- 数值原样透传，只做「元 → 亿元」的单位换算与 2 位小数取舍，**不做任何推算、插值、补零**；
- 缺失字段一律 `null` → 前端显示「—」；整组指标全为空时该图表/该行直接不展示；
- 每期都带 `reportDate` / `reportName` / `noticeDate`，页面顶部展示**最新报告期 + 公告日 + 取数时间 + 数据源**；
- 报告期为累计口径（三季报 = 1-9 月累计），同比为与上年同期比较，页面上明示。

**实现**：
- 后端：`datasource/finance.py`（取数 + `build_secucode`）、`domain/finance.py`（指标字典 + 四套模板 + 组装）、`dto/finance.py`、`service/finance_service.py`（24 小时缓存）、
  `repository/finance_repo.py`、迁移 `009_finance_indicator_cache.sql`、
  接口 `GET /api/v1/stocks/{market}/{code}/finance?periods=12&force=false`。
- 前端：股票菜单原「财务概览」占位替换为「财报数据」；新增 `assets/finance.js`
  （图表 option 纯函数 + 指标表 + 期数切换）；视图 `#viewFinance`。

**实测（2026-11-15，均为真实报告期）**：
- 贵州茅台 600519：2026 三季报，营收 1332.84 亿、归母净利 644.67 亿、毛利率 89.58%、ROE 24.47%，29 项指标；
- 工商银行 601398：不良率 1.29%、拨备覆盖率 211.64%、资本充足率 18.5%，15 项指标；
- 中国平安 601318：营收 7281.34 亿、已赚保费 4229.44 亿，11 项指标；
- 中信证券 600030：净资本 1896.13 亿，12 项指标；
- 港股 00700 明确拒绝并提示「只覆盖 A 股」。

**验证**：后端全量 421 passed、前端 171 passed；浏览器实测（Edge）从搜索选中工商银行 →
点「财报数据」→ 四张银行专属图表 + 12 期指标表正常渲染，缓存命中标记正确。

**已知局限**：只有主要财务指标，**没有三表明细**（上游已改版，需另找接口）；
不含同行排名/百分位；港股不支持；报告期为累计口径，跨季度比较需注意。

**期数档位与上游访问优化（2026-11-22）**：
- 报告期数固定 8 档：4 / 8 / 12 / 16 / 20 / 24 / 28 / 32，默认 12 期（4 列 × 2 行栅格）。
- 回源时一次取满 32 期写进本地 SQLite（`finance_indicator_cache`），切档只做本地切片；
  一只股票 24 小时内最多访问上游一次，不再出现「换档 = 再请求一次东财」。
- 上游失败时自动回退到本地缓存（哪怕已过期），页面给出告警；`force=true` 仍可强制刷新。
- 「财务指标明细」表由旧 → 新改为**新 → 旧**：最新报告期排在最左，优先呈现用户最关心的数据；
  图表仍按时间序列旧 → 新绘制，表格用副本倒序，不影响图表数据。
- 页面 meta 的「数据取数时间」改为缓存真实写入时间，缓存命中时明确标注「本地缓存」，
  避免误以为刚回源过；日志按 `FINANCE cache-hit / FINANCE upstream-fetch` 记录，
  可直接统计上游访问次数（日志中的中文在部分 Windows 控制台会乱码，故日志标记用 ASCII）。

### 15.12 股息率 / 股债利差（2026-11-15）

需求：把个股股息率与短中长期国债收益率、央行隔夜/7 天利率放在一起对比，准确展示利差，
可选 1/2/3/4/5/7/10 年区间观察「利率—股息率—股价」的关系。

**数据源落实过程（先验证再动手）**：
- 中债官网 `yield.chinabond.com.cn/cbweb-mn/yc/searchYc` 各种参数组合均返回空数组 `[]`；
- 中国货币网收益率接口路径已 404；东财「中美国债收益率」网页有滑块验证码；
- 最终可用：东财 `RPTA_WEB_TREASURYYIELD`（国债）、`RPT_IMP_INTRESTRATEN`（SHIBOR）、
  `RPT_SHAREBONUS_DET`（分红，用于算股息率）。

**国债期限的确认（没靠猜）**：该接口返回 4 个中国期限，字段名是 EMM 编码。
把 2026-11-13 的取值（1.2319 / 1.3307 / 1.6123 / 2.0595）与公开的中债曲线
（2Y 1.238 / 5Y 1.393 / 10Y 1.672 / 30Y 2.100）对照，四者差值均匀落在 1~6bp（日期差异）；
若按 1/2/5/10 假设，差值会从 1.5bp 扩大到 39bp —— 因此判定为 **2/5/10/30 年**。
⚠ 该源**不提供**中国 1 年、3 年、7 年期国债收益率，模块不展示、**不插值**。

**SHIBOR 的坑**：同一张表里混了三种口径（真正的 SHIBOR 1.297%、银行间拆借 2.50%、
另一组 1.34%），仅靠 `REPORT_PERIOD` 无法区分。必须用
`CURRENCY="Shibor人民币"` + `MARKET="上海银行同业拆借市场"` 过滤，否则会把 2.5% 的旧口径
混进 1.3% 的 SHIBOR 里。SHIBOR 是**银行间市场利率**，不是央行政策利率，页面已如实标注。

**口径**：
- **股息率 = 最近一个完整年度的每股税前现金分红 ÷ 当日不复权收盘价 × 100**；
  年度分红按**报告期**归集（年报 + 同期中报），只统计已实施（已除息）的分红，送转股不计入。
  > 首版用的是「过去 365 天滚动求和」，实测平安银行时把 2023 年报 + 2024 中报 + 2024 年报
  > 加成了 1.327 元/股，导致股息率尖峰。已改为年度口径：2024 年度 = 0.246 + 0.362 = 0.608，
  > 2025 年度 = 0.236 + 0.360 = 0.596。**一年两次分红不会被放大**。
- **股债利差 = 股息率 − 所选期限国债收益率**（默认 10 年），单位百分点。
- 利率按「当日或之前最近一次」对齐到交易日（行业通行做法，非造数据）。

**功能**：
- 左侧菜单新增「股息率 / 利差」；
- 区间可选 1/2/3/4/5/7/10 年；利差对照期限可选 2/5/10/30 年；
- 主图：股息率 + 选定国债（左轴 %）、股价（右轴 元）三条线叠加；
- 利差图：以 0 为界的面积图，正负一目了然；
- 快照卡：股息率、国债、利差、利差历史分位、SHIBOR 隔夜/1周；
- 表格：各期限利率最新值与「股息率 − 该利率」的差。

**实测（2026-11-15，真实数据）**：
- 贵州茅台 600519：股息率 **3.62%**（TTM 每股分红 51.98 元）、10Y 国债 1.6123%、
  **利差 2.01 pct**；
- 浦发银行 600000：股息率 **5.21%**（每股 0.4614 元）、**利差 3.60 pct**；
- 利率：2Y 1.2319 / 5Y 1.3307 / 10Y 1.6123 / 30Y 2.0595；
  SHIBOR 隔夜 1.297%、1周 1.381%、3月 1.40%、1年 1.437%。

**验证**：后端全量 427 passed（新增 6 例计算单测）、前端 177 passed（新增 5 例图表单测）；
接口实测 3 只标的均出数，首次 8.3 秒（回源）、二次 0.1 秒（进程内缓存 1 小时）。

**已知局限**：只有 A 股；国债缺 1/3/7 年期（源限制）；股息率是税前口径，
实际到手需按持股期限扣税；不提供「股息率分位 vs 历史」的行业对比；
浏览器自动化点击这个新菜单时工具层不触发（与之前财报菜单同样的现象），
需手动点一次验证界面。

### 15.13 缓存盘点与长期历史数据表（2026-11-22）

**各模块缓存现状（实测代码与 SQLite 库 `backend/data/affin.db`）**：

| 模块 | 缓存介质 | 策略 | 是否在用 |
|---|---|---|---|
| 股票行情/估值 | `stocks` / `daily_metrics` / `metrics_coverage` / `valuation_bands_cache` + 进程内回源节流 | 日线长期积累，估值带失效重算，节流 15 分钟 | 是 |
| 财报 | `finance_indicator_cache` | 24h TTL，一次取满 32 期，切档只读本地 | 是 |
| 股息率与利差 | `price_daily` + `market_cache`（`rates:*` / `price-floor:*` / `dividend:*`） | 股价本地优先增量补；利率全量积累按最新日期增量合并 | 是 |
| 基金净值/档案/搜索 | `funds` / `fund_nav` / `fund_nav_coverage` / `fund_profiles` / `fund_search_histories` | 净值全历史落库；档案 24h；目录仅内存 1h，命中才落 `funds` | 是 |
| 指数日线 | `index_daily` | HS300 / CSI500 / GEM 全历史，供慧定投与基准对比 | 是 |
| 同业对比 | 仅进程内 TTLCache（60s 行情 / 6h 财报 / 1h 成分） | 无 SQLite 表 | 是（非历史数据） |
| 搜索历史 | `search_histories` / `fund_search_histories` | 保留最近 20 / 10 条 | 是 |

**补建**：分红事件此前只放在 `market_cache.dividend:{code}`，24 小时到期整段覆盖，
不可结构化查询也不留历史版本。新增 `012_dividend_events.sql` + `DividendEventRepository`，
按 `(code, ex_date, report_date)` 长期 upsert；`market_cache` 键继续当 24 小时新鲜度标记，
老缓存首次命中会自动回填新表，**不额外回源**。已加仓储幂等/追溯调整/旧缓存回填单测。

**停用**：`data_sources`（001 建表，003/005/007 写入 6 行种子）全仓库**零读写**，
仅 `base.py` 等处注释提到「供该表登记」但从未实现。新增 `013_disable_data_sources.sql`
将其重命名为 `data_sources_disabled`（**保留数据、不删除**），并从 `models.ALL_TABLES`
移除模型，避免 `create_all` 把它建回来；相关注释同步更正。

**未建表说明**：同业对比的行情是 60 秒级实时数据、基金全量清单是参考目录，
均不属于「可长期存储的历史时间序列」，暂不建表；如后续需要可再按同样的仓储 + 迁移模式补。

### 15.14 AI 分析分支 · 管理员与普通用户（2026-11-22）

分支名 `ai-analysis`，从 `main` 的 `0001a95` 切出，**当前仅在该分支开发测试，未合并 main**。

**访问模型 —— 双端口物理隔离（2026-11-22 升级）**：同一份代码起两个进程，用环境变量 `ACCESS_MODE` 区分：

| 端口 | 模式 | 首页 | 用途 |
|---|---|---|---|
| 8848 | `public` | `index.html` | 普通用户数据展示页，只读，**无任何管理员入口** |
| 8849 | `admin` | `admin.html` | 独立管理后台，账号密码登录后才能管理 |

- 普通页 `index.html` 已**彻底移除** `#adminLoginBtn`、`#settingsBtn` 及全部管理弹窗 DOM，
  也不加载 `admin.js`；只加载 `access-view.js`（只读 `/access/effective` 裁剪菜单）。
- 后端按模式挂载路由：`/api/v1/auth/*`、`/api/v1/admin/*`、`/api/v1/admin/service/*`
  **只在 8849 挂载**，8848 上这些路径直接 404（不是靠前端隐藏）。
- `deps.bearer_token()` 在 public 模式**永远返回 None**：即便有人拿到管理员令牌，
  从 8848 调任何接口都按匿名 USER 处理；`/access/effective` 在 public 也强制 USER 视角。
- 数据接口仍挂 `require_module()`：模块被关/功能被停时 403，双端口一致。
- 令牌用 HMAC-SHA256 签名、8 小时有效，只存浏览器 `sessionStorage`（关闭标签页即失效），
  口令用 PBKDF2-SHA256（20 万次迭代）存哈希，不存明文。

- 初始管理员：`.env` 的 `ADMIN_USERNAME` / `ADMIN_INITIAL_PASSWORD` 可覆盖，
  默认 `admin` / `Admin@123456`；服务启动时幂等创建，**部署时务必改密码与 `AUTH_SECRET_KEY`**。
- 新表（迁移 `014_access_control.sql`）：`users`、`role_module_permissions`、`feature_flags`。
- 接口：
  - `POST /api/v1/auth/login`、`GET /api/v1/auth/me`（仅 8849）；
  - `GET /api/v1/access/effective`（双端口，public 强制 USER 视角）；
  - `GET/POST/PATCH/DELETE /api/v1/admin/users`（仅 8849）；
  - `GET/PUT /api/v1/admin/module-permissions`、`GET /api/v1/admin/feature-flags`、
    `PUT /api/v1/admin/feature-flags/{key}`（仅 8849）；
  - `POST /api/v1/admin/service/control`（仅 8849，白名单动作 restart/stop/start）。
  管理接口一律 `Bearer` 令牌 + ADMIN 角色校验。

**管理页四项**：用户管理（新建/改名/换角色/启停/改密/删除，禁止删除或降级最后一个管理员）、
模块访问权限（按角色，默认全开）、功能启停（默认 6 项全开）、
**服务启停**（快捷重启/启动/停止整个后端服务，约 10 秒自动恢复，前端会提示并自动刷新；
并内置打开 8848 的快捷链接，改完权限即可快速验证）。

**启停脚本（双实例）**：`start.bat` / `stop.bat` / `restart.bat` 默认同时管理两个实例，
也可 `-Instance public|admin` 单独操作；实例间的端口、PID 文件（`.run/backend.pid` /
`.run/admin.pid`）、日志（`backend.*.log` / `admin.*.log`）互相独立。
`restart.bat` 一步完成「停 → 起」，省去手动 stop + start。
Windows 计划任务 `AI-Finance-Tool-Backend` 执行 `start.bat -NoPause -NoBrowser`，
两个实例随登录自动启动、异常重启。

**服务控制为什么经计划任务 + WMI**：管理后台 8849 运行在计划任务的作业对象(Job Object)内，
从 HTTP 工作线程直接 `Popen` 派生 uvicorn，会因父请求结束/作业对象清理导致新进程消失
（实测 8848 短暂恢复后又掉线）。因此 `POST /admin/service/control` 的执行链为：
HTTP 线程 → PowerShell → **WMI `Win32_Process.Create`** → 独立脚本 `scripts/restart-task.ps1`
→ `Stop-ScheduledTask` + `Start-ScheduledTask` → 由系统 Task Scheduler 服务重新托管两个实例。
WMI 创建进程的父进程是 `wmiprvse.exe`（系统服务），不在 admin 作业对象内，
所以停掉 admin 后重启脚本仍能继续把任务拉起，进程生命周期与 HTTP 请求彻底解耦。

**验证**：后端约 450 passed、前端 186 passed；真实 HTTP 实测——8848 首页无管理员 DOM、
管理接口 404、带管理员令牌仍返回 USER 视角；8849 首页为管理页、未登录管理接口 401、
登录后可读写；服务控制触发重启后等待 20 秒双端口仍健康，`logs/service-control.log`
记录 `task restarted OK`。

### 15.15 VIP 用户组 · AI 应用配额与模型范围（2026-11-22）

**需求**：新增 VIP 用户组，登录后可调用后续开发的 AI 应用；管理员能管理并限制每个 VIP 的
**调用次数**与**调用模型范围**，并看到**实时统计**；VIP 与管理员账号必须**分表隔离**，
避免注入类攻击跨表取数。

**四张新表（迁移 `015_vip_ai.sql`）**

| 表 | 作用 | 关键点 |
|---|---|---|
| `vip_users` | VIP 账号 | 独立于 `users`；`quota_total` / `quota_daily`（-1=不限）、`quota_used` |
| `vip_models` | 模型白名单 | 预置 deepseek-chat / qwen-plus / glm-4-flash，可启停 |
| `vip_user_models` | 用户→模型授权 | 未配置任何行 = 采用全部启用模型 |
| `vip_ai_calls` | 调用流水 | 实时统计的唯一数据来源，含成功/失败、耗时、字数 |

**隔离机制（四道）**

1. **物理分表**：`users` 只存 ADMIN/USER，`vip_users` 只存 VIP，两条链路查不同的表，
   代码里没有任何一处 `users ⋈ vip_users` 的 join，注入也拼不出跨表结果。
2. **令牌打标**：VIP 令牌 claims 带 `typ=vip`。`AccessService.current()` 见到 `typ=vip`
   直接返回 None —— 这一点是必须的：两张表 id 都从 1 自增，若不区分，VIP 的 uid=1
   会被当成 `users` 表里的 1 号管理员。
3. **路由分挂**：VIP 自助接口（`/api/v1/vip/*`）双端口挂载（VIP 就在 8848 用 AI）；
   管理员 VIP 管理接口（`/api/v1/admin/vip-*`）**只在 8849 挂载**，8848 上直接 404。
4. **参数化 + 白名单**：所有 SQL 走 SQLAlchemy 绑定参数，仓库层不拼接输入；
   账号名限 `^[A-Za-z0-9_.@-]{2,64}$`，用户名两张表互斥重名，模型 key 必须先存在于
   `vip_models`，任意字符串（如 `../etc/passwd`、`' OR 1=1--`）在 DTO 或业务层即被拒。

**配额口径与扣减**

- 累计额度 `quota_total`、每日额度 `quota_daily` 两个维度同时生效，`-1` 表示不限。
- 扣减用条件 UPDATE 一次完成「判断是否超额 + 加一」，并发请求不会同时通过校验：
  `UPDATE vip_users SET quota_used = quota_used + 1 WHERE id=? AND (quota_total < 0 OR quota_used < quota_total)`。
- **只有成功调用才计数**：上游异常时回退 `quota_used` 并记一条 `ERROR` 流水，
  用户不会为失败调用白扣次数；上游未配置时直接提示且不扣次数。
- 每日额度按**本地自然日**重置（东八区 0 点），不是 UTC 0 点。

**实时统计**：`vip_ai_calls` 聚合出「累计已用 / 今日已用 / 剩余」，管理页 VIP 面板
**每 5 秒自动刷新**（正在编辑配额或模型范围时暂停刷新，避免打断输入）；点「明细」可看
最近 20 条流水（模型、成功/失败、耗时、问题与回复字数、错误原因）。

**接口**

- VIP 自助（双端口）：`POST /api/v1/vip/auth/login`、`GET /api/v1/vip/auth/me`、
  `GET /api/v1/vip/usage`、`POST /api/v1/vip/ai/chat`
- 管理员（仅 8849）：`GET/POST /api/v1/admin/vip-users`、
  `PATCH/DELETE /api/v1/admin/vip-users/{id}`、`PUT .../quota`、`PUT .../models`、
  `GET .../usage`、`GET /api/v1/admin/vip-models`、`PUT /api/v1/admin/vip-models/{key}`

**页面**

- 8848 顶栏新增「AI 助手 VIP」按钮 —— 右侧抽屉，未登录显示 VIP 登录框；登录后显示
  剩余次数、模型下拉（只列已授权模型）、对话区。未配置上游时显示提示并禁用发送。
- 8849 左侧菜单新增「VIP 用户」：新建（账号/密码/显示名/累计/每日/备注）、配额编辑、
  模型范围勾选、启停、重置密码、删除、调用明细。
- 令牌分别存 `affin.vipToken` 与 `affin.adminToken`，互不覆盖。

**上游配置**：自 2026-11-22 起**不再走 .env**，改为管理后台 8849「模型配置」维护
（厂商 / BaseURL / API Key / 模型 / 思考强度），密钥加密入库，详见 §15.16。
`.env` 只剩 `VIP_DEFAULT_QUOTA_TOTAL` / `VIP_DEFAULT_QUOTA_DAILY` / `AI_UPSTREAM_TIMEOUT_SECONDS`
三个非敏感默认值。功能开关 `ai_app` 仍在功能启停页，停用后 VIP 提问 403 且不扣次数。

**验证**：后端 475 passed（新增 VIP 集成 17 例 + 网关单测 7 例）、前端 201 passed；
真实 HTTP 冒烟 11 组全过（建号→登录→8848 上管理接口 404→VIP 令牌访问管理接口 401→
未配置不扣次数→未授权模型 403→改配额/范围→删除）；
浏览器实测（Edge headless + CDP）——管理页登录后 VIP 表格与配额回填正常、
普通页抽屉打开→VIP 登录→额度与模型正确→未配置提示与禁用发送→关闭遮罩收起。

### 15.16 管理员配置大模型厂商（内置国内厂商 / 自定义 / 本地部署，2026-11-22）

**需求**：管理员选择厂商后填模型名、密钥与高级参数（思考强度、上下文长度默认 128k）即可直接调用；
除内置厂商外，支持任意 OpenAI 兼容的自定义厂商与本地部署（Ollama / vLLM / LM Studio）。

**表结构（迁移 `016_ai_providers.sql`）**

| 表 | 变化 | 说明 |
|---|---|---|
| `ai_providers`（新） | vendor / name / base_url / api_key_enc / api_key_hint / enabled / is_local / timeout_seconds | 一个"厂商配置"= 一套地址+密钥+超时；同厂商可建多条（多账号、多区域） |
| `vip_models`（扩展） | + provider_id / upstream_model / context_window / reasoning / temperature / max_tokens / is_default | 模型挂在厂商下；`model_key` 是授权标识，`upstream_model` 是真实模型名 |

> 015 里预置的 3 个无厂商归属的占位模型在本迁移中清除（无法调用，且本分支尚未产生 VIP 数据）。

**内置厂商预设**（`domain/ai_vendors.py`，均为公开的 OpenAI 兼容根地址）

| 厂商 | BaseURL | 思考强度风格 |
|---|---|---|
| 阿里云百炼（通义千问） | `https://dashscope.aliyuncs.com/compatible-mode/v1` | qwen |
| 腾讯混元（TokenHub） | `https://api.hunyuan.cloud.tencent.com/v1` | openai |
| DeepSeek | `https://api.deepseek.com/v1` | openai |
| 字节跳动 · 火山方舟 | `https://ark.cn-beijing.volces.com/api/v3` | ark |
| 硅基流动 SiliconFlow | `https://api.siliconflow.cn/v1` | qwen |
| 智谱 BigModel | `https://open.bigmodel.cn/api/paas/v4` | openai |
| 月之暗面 Kimi | `https://api.moonshot.cn/v1` | openai |
| MiniMax | `https://api.minimax.chat/v1` | openai |
| OpenAI（官方/中转） | `https://api.openai.com/v1` | openai |
| 自定义（OpenAI 兼容） | 管理员自填 | openai |
| 本地部署 | `http://127.0.0.1:11434/v1`（Ollama） | openai |

选厂商会自动填 BaseURL 与名称、按厂商勾选「本地部署」，并给出该厂商的提示与常见模型；
BaseURL 允许改写，因此自建网关、中转、内网服务同样可用。

**密钥安全**

- 入库前加密：`secretbox.encrypt_secret`（HMAC-SHA256 派生密钥 + CTR 风格 keystream + HMAC-SHA256 校验），
  密文格式 `v1$nonce$cipher$tag`；库文件单独泄露不会直接暴露 Key；
- 出参只给末四位（`••••1234`）与 `hasApiKey`，任何接口都不回显明文；
- 更新配置时 `apiKey` 传空字符串 = 沿用原密钥（改超时不用重填）；
- `AUTH_SECRET_KEY` 变更后密文不可解，调用时明确提示"请重新填写 API Key"，且**不扣次数**；
- 前端密钥框为 `password` 类型，不写 localStorage/sessionStorage。

**思考强度与高级参数**

`off / low / medium / high` 按厂商风格翻译（`AiGateway.build_payload`，有单测）：

- qwen 风格（阿里百炼、硅基流动）：`enable_thinking=true` + `thinking_budget`（1024/4096/8192）；
- ark 风格（火山方舟）：`thinking={"type":"enabled","budget_tokens":N}`；
- openai 风格（DeepSeek/混元/自建/本地）：`reasoning_effort=low|medium|high`；
- `off` 时**不发送任何思考参数**，避免给不支持该参数的厂商造成 400。

上下文长度仅作裁剪依据，不发给上游：按 `len*0.7` 估 token，保留 system 与最近消息，
预算 = 窗口 × 75%（预留输出）。温度与最大输出为空/0 时不发送。

**模型目录**

- 「从厂商拉取模型」调 `GET {base}/models`，勾选后批量导入；已存在的置灰标注；
- 同名模型（如 `qwen-plus` 同时存在于百炼与硅基流动）用 `qwen-plus#<providerId>` 作授权标识，
  `upstream_model` 保持原名，调用时仍发原名；
- 表格内可直接改上下文 / 思考强度 / 最大输出 / 默认模型（change 即 PATCH 保存）；
- 同一厂商只保留一个默认模型；VIP 不指定模型时优先用默认模型；
- 删除厂商级联删除其模型与 `vip_user_models` 授权，避免"授权了但调不了"的幻觉。

**接口（全部仅 8849）**

`GET /api/v1/admin/ai-vendors`、`GET/POST /admin/ai-providers`、
`PATCH/DELETE /admin/ai-providers/{id}`、`POST /admin/ai-providers/test`、
`GET /admin/ai-providers/{id}/remote-models`、`GET/POST /admin/ai-models`、
`POST /admin/ai-models/batch`、`PATCH/DELETE /admin/ai-models/{key}`。
测试连接可测"还没保存的表单"（传 baseUrl+apiKey），也可测已存配置（传 providerId 复用密钥）。

**验证**：后端 523 passed（新增厂商接口 13 例、网关参数/裁剪 23 例、密钥加密 8 例）、前端 208 passed。
真实 HTTP 端到端（本地 mock OpenAI 服务）：建自定义厂商 → 测试连接（mock 收到 `Bearer` 密钥）→
拉取 2 个模型 → 批量导入 → 设 `reasoning=high`/`maxTokens`/`temperature` → VIP 授权并提问 →
mock 收到 `model=mock-chat`、`reasoning_effort=high`、`max_tokens=1024`、`temperature=0.2`，配额 5→4；
本地部署（空密钥）连接测试通过。浏览器实测（Edge+CDP）：厂商表格/密钥末四位、模型表回填、
表格内改上下文与思考强度即时落库、拉取列表"已存在"标记、选厂商自动填 BaseURL、切本地部署自动勾选并填 11434。

### 15.17 修复「调用报连接异常」+ 管理员测试对话 + AI 上下文注入（2026-11-22）

**一、现象与根因（真实故障，已修复）**

现象：硅基流动配置完成、点「测试连接」成功，但 VIP 真正调用报
`AI 上游连接异常，请检查地址与网络`，且**厂商后台查不到这次调用**。

日志里的真实异常是 `err=ReadError`（`Server disconnected without sending a response`）。
排查过程：用同一份密钥、同一个 BaseURL 写独立脚本直连，
`GET /models` 200、`POST /chat/completions` 200 —— 说明密钥、地址、模型名都没问题，
问题出在**服务进程里的 HTTP 连接复用**。

根因：共享 `httpx.Client` 的连接池会保留空闲 keep-alive 连接。厂商侧（实测硅基流动）
十几秒后主动关闭空闲连接，客户端手里还是死句柄；下一个 POST 复用到这条半死连接时
被 RST，抛 `ReadError`。这解释了全部三个"矛盾"现象：

- 为什么 GET 正常：幂等请求 httpcore 会自动重试一次，所以看不出来；
- 为什么只有 POST 挂：非幂等不重试，一次 RST 就直接失败；
- 为什么厂商后台没记录：请求根本没进入应用层，只在 TCP 层就被重置。

修法（两道同时上，`AiGateway`）：

1. `limits=httpx.Limits(max_keepalive_connections=0, max_connections=20)` —— 用完即关，不留空闲连接；
2. 连接层异常（`ConnectError` / `ReadError` / `WriteError` / `RemoteProtocolError` /
   `ConnectTimeout`）自动重试一次（间隔 0.4s）。此时请求尚未被上游处理，重试不会重复计费；
3. **读超时不重试**：请求可能已被上游受理，重试会重复扣费，改为提示"调大超时设置"。

修复后实测：管理员测试对话 5.1s 返回；VIP 带上下文的真实调用 10.4s 返回，配额正常扣减。

**二、管理员测试对话窗**

- 接口 `POST /api/v1/admin/ai-test-chat`（仅 8849，管理员令牌），入参
  `{modelKey, messages[]}`，出参 `{reply, model, latencyMs, reasoning}`。
- 与 VIP 调用走**同一条网关链路**（同样的思考强度映射、上下文裁剪、超时、重试），
  区别只是**不校验也不扣减任何 VIP 配额**、不写 `vip_ai_calls` —— 属于配置自检。
- 管理页「模型配置」底部新增「测试对话」：选模型（只列该厂商已启用的模型）→
  输入问题（Ctrl+Enter 发送）→ 对话气泡显示问答，右上角显示
  「调用成功 · 实际模型 X · 耗时 N ms」，失败时红底显示具体原因（密钥/限流/超时）。

**三、VIP 对话注入当前页面数据**

- `app.js` 在 IIFE 内组装 `window.__affinContext()`（页面上下文快照），内容：
  当前模块与子视图、已选标的（代码/名称/市场/币种）、查询参数（起止日期、
  复权方式中文、当前指标中文）、图表摘要（区间交易日数、收盘/PE/PB 起止值与涨跌幅、
  当前指标估值带 P80/P50/P20、数据日期）、当前可见表格（每表前 6 行，单元格用 `|` 分隔）。
- **只读已渲染内容**：不额外请求接口、不读本地存储，避免把用户没看的数据也送出去；
  文本上限 4000 字符，超出截断并在末尾标注。表格采集用 `offsetParent` 判可见，
  隐藏的子面板（基金定投/对比）不会混进来。
- `vip.js` 每次提问重新生成上下文（用户可能刚换标的或切区间），拼成
  **system 消息**放在 `messages` 首位，再带最近 8 轮对话；system 提示明确要求
  "优先基于这些数据回答，数据不足时如实说明，不要编造数值，不给投资建议"。
- 抽屉里新增开关「附带当前页面数据（约 N 字）」：默认开启，可关闭（状态存 localStorage），
  关闭后仅提示"已关闭"，让数据外发范围对用户可见、可控。

**验证**：后端 530 passed（新增连接重试 3 例、测试对话 4 例）、前端 211 passed；
真实环境用管理员真实的硅基流动配置跑通——测试对话 200、VIP 带 system 上下文调用 200
（模型回答引用了页面里的 PE 28.4 与估值带 P50=28）；浏览器实测管理页对话气泡与耗时、
普通页上下文 317 字、开关默认开与关闭提示。

### 15.18 个人信息与密钥安全审计（2026-11-22）

**一、审计范围与方法**

| 检查项 | 方法 | 结论 |
|---|---|---|
| 已跟踪文件是否含 .env / 数据库 / 日志 / PID | `git ls-files` 过滤 | 无，全部被 `.gitignore` 覆盖 |
| 已跟踪文件是否含真实 API Key | 正则扫 `sk-[A-Za-z0-9_-]{20,}`、`Bearer <长串>`、`AKIA…`、私钥块 | 仅测试夹具的短假值（如 `sk-test-abcd1234`），无真实密钥 |
| 是否含个人身份信息 | 扫 `C:\Users\<名字>`、GitHub 用户名、私人邮箱 | 无；唯一邮箱是 `frontend/vendor/decimal.min.js` 作者邮箱（第三方开源库自带） |
| 是否含真实账号/模型配置 | 扫 `vip001`、模型名、密钥末四位 | 无 |
| 历史提交是否曾带入敏感文件 | `git log --all --name-only` 全历史 | 从未提交过 `.env` / `*.db` / 日志 / `.workbuddy`；仅 `.env.example` 模板 |
| 历史提交是否曾带入真实密钥 | 遍历全部 27 个提交逐一 grep | 无 |
| 仓库可见性 | GitHub API 未认证访问 | 返回 404 → 仓库为 **private** |
| 数据库内密钥存储方式 | 直查 `ai_providers.api_key_enc` | 密文（`v1$…`，117 字符），非明文，界面只回显末四位 |

**二、已加固的提交链路**

- `scripts/check-secrets.py`：提交前扫描**暂存区**内容，分两级：
  - **BLOCK**（阻止提交）：`.env`/`*.db`/日志/PID/`.workbuddy`/证书/SSH 私钥被暂存；
    命中 `sk-` 长串、AWS Key、私钥块、长 Bearer 令牌；
  - **WARN**（提示人工确认）：疑似口令赋值、本机 Windows 用户目录、私人邮箱（已放行
    开源库与示例域名）。
  - 命中只打印"文件:行号 + 类型"，**不回显内容**，避免机密被复制到终端日志。
- `.githooks/pre-commit`：调用上述脚本，已通过 `git config core.hooksPath .githooks` 启用。
  每个新 clone 需执行一次该命令（已写入 README 说明位置的 DELIVERY）。
  实测：暂存含 `sk-…`（34 字符）的文件 → `[BLOCK]` 退出码 1；暂存 `.env.probe` → `[BLOCK]`。
- `.gitignore` 补充 `*.db.bak` / `*.db.backup` / `*.sqlite.bak` / `.admin-initial-password`
  —— 手工备份的数据库同样含全量业务数据与账号哈希，不能入库。

**三、代码层已有的隔离（复核结论）**

- 厂商 API Key：管理员录入后经 `AUTH_SECRET_KEY` 派生密钥加密入库；出参只给末四位；
  前端密钥框 `type=password`，不写 localStorage / sessionStorage。
- 账号口令：PBKDF2-SHA256（20 万次）+ 随机盐，只存哈希。
- 令牌：HMAC-SHA256 签名、8 小时有效、只放 `sessionStorage`（关标签页即失效）。
- 数据库、日志、`.workbuddy` 会话记录一律不入库。

**四、关于管理员口令**

初始管理员口令只是首次启动的引导值，账号由部署方自行管理：程序**不擅自修改**，
也**不在启动时提醒**（管理员已明确不需要该提醒）。若确需更换：登录管理后台 →
「用户管理」→ 对 admin 点「重置密码」；或在 `.env` 设置 `ADMIN_INITIAL_PASSWORD`
后由启动流程重建该账号（会丢该账号历史，不推荐）。

### 15.19 流式输出与页面上下文修复（2026-11-22）

**一、AI 助手改为流式，实时显示思考与生成过程**

问题：推理模型先思考十几秒到几十秒再吐正文，非流式接口在这段时间里什么都不返回，
用户会以为应用卡死。

接口：`POST /api/v1/vip/ai/chat/stream`（SSE，`text/event-stream`）。
事件序列：

```
data: {"type":"start","model":"..."}                       // 已连上模型
data: {"type":"reasoning","text":"..."}                    // 思考增量（可多块）
data: {"type":"content","text":"..."}                      // 正文增量（可多块）
data: {"type":"done","reply":"...","reasoning":"...",      // 结束：汇总 + 配额 + 耗时
       "model":"...","latencyMs":17600,"remaining":9,"todayUsed":1}
data: {"type":"error","message":"..."}                     // 业务错误（配额/授权/上游）
```

- 网关 `AiGateway.chat_stream` 用 `client.stream` 逐行解析 SSE，同时兼容两种上游行为：
  标准 `data:` 分块，以及"被要求 stream 却一次性返回整段 JSON"（按 content 事件兜底），
  空流明确报错而不是静默成功；`finish_reason` 与 `[DONE]` 都会终止读取。
- 鉴权在返回响应**之前**先校验一次（未登录仍得到正常 401）；进入流之后的业务错误
  （配额用完、模型未授权、上游故障）以 `error` 事件下发，前端就地显示。
- 记账口径：正常结束记 1 次成功；上游报错回退额度并记 ERROR；**客户端中途断开时，
  已产生输出按成功计**（上游已计费），一个字都没产出才回退。
- 前端：正文增量追加、思考过程放可折叠区实时滚动、状态行依次显示
  「正在连接模型 → 模型已连接，正在处理 → 思考中 → 生成中 → 已完成 · 17.6s」。
- 非流式 `/vip/ai/chat` 保留，供旧页面/脚本调用。

**实测**（真实硅基流动，推理模型）：首个事件 **0.54 秒**到达，思考 1085 字、正文 40 字，
总耗时 17.6 秒 —— 用户从点击到看到反馈不到 1 秒。

**二、页面上下文修复：为什么模型拿到的是"滞后"的股息率**

现象：平安银行页面股息率 4.8773%，模型回答却像是用了旧数据/另一套数字。

排查后是三个独立缺陷叠加：

1. **没采集"关键数值卡片"**：股息率页的当前股息率、国债收益率、股债利差、利差分位
   全在 `#dividendSnapshot`（`div` 卡片）里，而旧实现只扫 `<table>`。模型拿不到最新快照，
   只能从"利率对比表"的 `股息率 − 该利率` 反推，口径一错就整体偏。
2. **跨视图数据串台**：旧实现无条件把 `state.payload`（估值图视图最后一次查询的结果）
   写成【图表摘要】。用户切到股息率页后，模型同时看到"股息率页的表格"和"估值页残留的
   股价/估值带"，两套数字来自不同区间，看起来就像数据滞后。
3. **表格只取前 6 行且不排序**：财报这类"指标为行、报告期为列"的表，列本身已是新→旧，
   但如果表格是"日期为行"的历史表，取前 6 行拿到的就是最旧的 6 期。

修法（`app.js` 的 `buildAiContext`）：

- **只读当前可见视图**：新增 `currentViewRoot()` 定位 `main.content .view` 中可见的那个；
  【图表摘要】仅在 `viewKey === "valuation-chart"` 时输出，彻底消除串台；
- **优先采集关键数值**：`collectSummaries()` 扫 `.div-snapshot`、`.fin-meta`、`.compare-meta`、
  `[id$="Meta"]` 等容器，父容器已收录则跳过子容器，每块截断 600 字、总 1200 字；
- **时间维度强制从新到旧**：
  - 表头有 ≥2 个日期型列 → 判定"时间在列"，保留**最前面（最新）8 列**并标注
    「列按时间从新到旧，仅列最新 8 期」；
  - 否则找首列中的「日期/时间/年度/报告期/交易日/年份」，按该列**降序**排序后再取前 6 行，
    表头标注「按 XX 从新到旧」；
  - 每表最多 6 行、每行最多 10 个单元格，防止 32 期财报整张贴进提示词；
- **提示词同步约束**：system 消息里明确"数据按时间从新到旧排列，涉及当前/最新请以最前面
  的数值为准；表格若被截断，不要假设截断部分不存在"。

**实测**：
- 股息率页上下文包含页面快照值 `4.8773%`，且**不再出现**【图表摘要】；
- 切回估值视图后才出现【图表摘要】，标的仍为平安银行；
- 财报视图上下文表格为：`指标 | 2026三季报 | 2026中报 | 2026一季报 | 2025年报 | …`，
  与页面表头一致，并带「列按时间从新到旧」标注。

**验证**：后端 541 passed（新增流式网关 7 例、流式接口 5 例）、前端 213 passed；
真实上游流式与上下文采集均跑通（见上文实测数据）。

---

## 16. 严格类型检查回归修复（2026-11-23）

从 GitHub 同步 main + ai-analysis 双分支后（两个分支同指向 `faaac25`，落后 10 个提交），
`tsc -p jsconfig.json` 由 0 error 变成 **302 error**——与 §15.10 同类问题：远程合入的
AI 分析模块（admin/vip/access-view）只写了逻辑、没写 JSDoc 注解。

**分布**：admin.js 170、vip.js 61、app.js 37、access-view.js 15、dividend.js 8、
fund/compare/view.js 3、fund/view.js 2、fund/dca/view.js 2、finance.js 2、
fund/dca/option.js 1、fund/dca/constants.js 1。
按错误码：TS2339 151、TS7006 84、TS18047/18048 21、TS7053 11 等。

**根因与修法**（沿用 §15.10 的方法，不用 `@ts-nocheck` / 放宽 `checkJs` / 字段标 `any` 蒙混）：
1. **参数隐式 any（TS7006）**——回调签名缺注解。逐补 `@param {类型}`，键盘事件单独收窄为
   `KeyboardEvent`（`keydown` 回调参数被推断成 `Event`，没有 `.key`）；
2. **DOM 元素属性不存在（TS2339）**——`el()` 只返回 `HTMLElement`，调用方却取 `.value` / `.checked`。
   补 `field()`（input/select）、`checkbox()`、`button()` 三个收窄助手；
3. **state 被推断成 never/null**——字面量初始化 `user: null`、`users: []` 让 tsc 认定属性不存在。
   用 `@typedef` 定义结构再 `/** @type {AdminState|VipState|...} */` 显式标注：
   admin.js 12 个 typedef（AdminUser / ModulePermissionItem / ProviderItem / AdminState 等）、
   vip.js 9 个（ChatMessage / ChatEvent / VipMe / VipState 等），字段与后端 DTO 一一对应；
4. **数组索引可能为 undefined（TS2538/18048）**——`.find()` / `searchItems[0]` 加真值守卫；
   阶段涨幅表的二维数组标注为 `Array<[string, string]>` 元组，消除下标索引告警；
5. **字符串索引对象（TS7053）**——`{}` 改标注 `Record<string, unknown>` / `Record<string, boolean>`；
6. **activeView 联合类型不全（TS2367/2322）**——补上 `finance` / `dividend` / `fund-compare`，
   并显式窄化 `showFundView` 的三个分支（`isFund` 是布尔变量，tsc 不据此收窄联合类型）。

**验证**：
- tsc 302 → **0 error**；全程未改 `jsconfig.json`，未引入 `@ts-nocheck` / `@ts-ignore` / `@type {any}`
- 后端 pytest **534 passed** / 0 failure、前端 node --test **213 passed**
- 11 个文件共 +679 / −175 行，均为注解与等价改写，未改任何运行时逻辑

---

## 17. 用户端移动适配（2026-11-25）

**范围**：只改用户端 `index.html` / `app.css` / `app.js`；管理端 `admin.html` / `admin.css`
按用户要求暂不动，等后续指令。

**为什么要改**：原样式只有 `960 / 720` 两个断点，窄屏下左侧菜单直接 `display:none`，
但「财报 / 股息率 / 同业对比 / 定投 / 基金对比」没有任何替代入口 —— 手机上等于丢了一半功能。

**做法**

| 层次 | 落点 | 说明 |
|---|---|---|
| 设备识别 | `index.html` 内联脚本 | UA + `maxTouchPoints` 给 `<html>` 加 `is-mobile` / `data-device`，只补宽度断点识别不了的场景（iPad 横屏 > 960 仍是触摸设备） |
| 子视图导航 | `#mobileNav` | ≤960px 在顶栏下方吸顶、可横向滑动的胶囊条；按钮复用 `.menu-item[data-view]`，`switchView()` 双向同步选中态与股票/基金分组显隐 |
| 顶栏 | `@media ≤960 / ≤480` | 收紧间距；≤480 只留 AF 图标，给 Tab 与 AI 按钮让位 |
| 触控 | `@media ≤960` | 输入控件 42px 高、字号 16px（iOS 聚焦不再放大页面）；chip 34px；工具条控件各占一行 |
| 图表 | `≤960 → 340px`、`≤720 → 310px`、`≤480 → 280px` | 多列图表网格 `fin-charts / peer-chart-grid / dca-chart-grid` 在 ≤720 全部单列 |
| 表格 | 沿用 `overflow-x:auto` | 字号降一档、单元格内边距收紧；首列吸附保持不变 |
| AI 抽屉 | `≤720` | 占满整屏，底部 `env(safe-area-inset-bottom)` 避让手势条 |
| 刘海屏 | `viewport-fit=cover` + `env(safe-area-inset-*)` | 顶栏、内容区、抽屉三处避让 |
| 搜索历史 | `≤960` | 由 3 行网格改为 1 行横向滑动，不再占用首屏高度 |

**验证**

- 前端 `node --test` **223 passed / 0 failed**（新增 `tests/mobile-layout.test.js` 10 条，锁住
  viewport 能力、UA 标记、导航与视图一一对应、关键断点与 16px 防缩放规则）
- CDP 强制设备视口实测（不是窗口缩放）：
  - 390×844（iPhone，移动 UA）：`scrollWidth = clientWidth = 390`，零横向溢出；
    隐私路径 —— 切「财报数据」、切「基金」Tab、打开 AI 抽屉（抽屉宽 390 = 全屏）全部正常，
    `data-device=mobile`、输入框 16px
  - 768×1024（平板）：零溢出，侧栏收起、胶囊导航生效
  - 1440×900（桌面回归）：零溢出，**未出现移动端导航条**
- 临时静态服务与无头浏览器验证后已停止，未改动任何系统设置

**已知限制**

- 管理端（8849）未适配，仍按桌面布局使用；
- 图表 tooltip 走 ECharts 默认触控行为，未做手机专属的手势/浮层优化；
- 手机横屏（`orientation: landscape`）仅把图表压到 240px，布局仍按宽度断点走。

---

## 18. 测试并行化（2026-11-25）

**测试怎么写的**

| 层 | 入口 | 组织方式 | 隔离手段 |
|---|---|---|---|
| 后端 | `backend/.venv/Scripts/python.exe -m pytest` | `tests/unit` + `tests/integration` 共 34 个文件、**534 个用例** | 每用例经 `make_settings` 在 `tmp_path` 下建独立 SQLite；`TestClient` 进程内调用不监听端口；httpx 全部 `MockTransport`，零真实网络 |
| 前端 | `cd frontend && npm test` | `tests/**/*.test.js`、**223 个用例**，纯 Node `node:test` | 读文件做结构与纯函数断言，无外部依赖 |

**瓶颈**：后端串行 **102s**，前端仅 **1.8s** —— 要提速只需动后端。

**做法**：`pytest-xdist`，`pytest.ini` 默认加 `-n auto --dist loadfile`。

- **worker 数不写死**：由 `tests/_parallel.py` 计算「宿主机逻辑核心（含超线程）× 2/3，向下取整，最少 1」，
  经 `PYTEST_XDIST_AUTO_NUM_WORKERS` 传给 `-n auto`。本机 12 逻辑核 → 8 worker；
  换机器自动跟着变，单核也至少 1 个。
- 用 **进程**而不是线程：Python 有 GIL，CPU 型用例开线程没有收益，xdist 本身就是进程级。
- `--dist loadfile` 而非默认 `load`：同一文件的用例留在同一 worker，保证文件内执行顺序与模块级状态不变；
  实测也比 `load` 更快（26s vs 33s），减少了跨 worker 重复建 app 与跑迁移。

**提速结果**

| 场景 | 耗时 | 用例数 |
|---|---|---|
| 后端串行（基线） | 102.4s | 534 |
| 后端 `-n 6` 默认分发 | 32.8s | 534 |
| 后端 `-n auto`（= 2/3 逻辑核，8 worker）+ loadfile | **25.6 ~ 25.7s** | 534 → **538** |
| 前端全量 | 1.8s | 223 |

后端约 **4 倍**加速，整轮测试从约 104s 降到约 27s。538 = 原 534 + 新增 4 条并发度计算单测。

**质量怎么保证的**

- 不能只看进度点全绿：用 `--junit-xml` 统计 `testcase` 总数，必须与 `pytest --collect-only` 的总数完全相等，
  且 `failures=0`、`errors=0`；
- 连跑两次并行（25.7s / 25.7s）结果一致，排除偶发顺序依赖；
- 并行前提已逐条核对：独立临时库、无真实端口、无真实网络。三条任一不成立，加 `-n` 只会制造随机失败；
- worker 数计算本身有单测覆盖：12 核→8、16 核→10、8 核→5、6 核→4、1 核→1，并验证 1..256 核均不超 2/3。

**使用方式**

- 默认即按本机 2/3 逻辑核并行，无需任何参数；
- 临时固定 worker 数：`PYTEST_XDIST_AUTO_NUM_WORKERS=4 pytest`；
- 调试单个文件用 `-n 0` 覆盖为串行：`pytest -n 0 tests/unit/test_dca.py`。

---

## 19. 缓存盘查、多数据库支持与连接管理（2026-11-25）

### 19.1 缓存盘查：哪些上游数据还没落库

逐条核对数据源与表后，结论是**只有同业对比是纯内存缓存**，其余早已落库：

| 上游数据 | 落库位置 | 说明 |
|---|---|---|
| 股价 / PE / PB 日线 | `daily_metrics` / `price_daily` | 按标的 + 区间增量补齐 |
| 估值分位（P80/P50/P20） | `valuation_bands_cache` | 与区间口径绑定 |
| 数据覆盖度 | `metrics_coverage` | 判断是否需要回源 |
| 财报指标 | `finance_indicator_cache` | 按报告期 |
| 分红事件 | `dividend_events` | 长期积累 + 回源 upsert |
| 国债收益率 / SHIBOR | `market_cache` | 长 TTL + 增量更新（`dividend_service._rates`） |
| 基金净值 / 覆盖度 | `fund_nav` / `fund_nav_coverage` | — |
| 基金档案 | `fund_profiles` | — |
| 指数日线 | `index_daily` | — |
| 证券 / 基金搜索 | `stocks` / `funds`（`source=local-cache`） | 先查本地再回源 |
| 搜索历史 | `search_histories` / `fund_search_histories` | — |

**唯一缺口**：同业对比的行情（60s）、财报（6h）、行业归属（6h）、板块成分（1h）
只存在于 `datasource/peer.py` 的进程内 `TTLCache`——重启即丢、两个实例各一份、
重复对比同一组股票会重复打上游。

**做法**：不另建表，复用 `market_cache`（本来就是「市场级 / 慢变数据通用 JSON 缓存」）。
`PeerService.compare(query, session)` 增加二级缓存：
- 一级：进程内 60s（保持原样，最快）；
- 二级：`market_cache`，key `peer-compare:{codes}`，TTL 5 分钟，存整份对比结果；
- 命中即返回并标记 `fromCache=true`；写缓存失败只记日志，不影响主流程。

### 19.2 MySQL / PostgreSQL 支持

- 驱动：`pymysql`（MySQL）、`psycopg[binary]`（PostgreSQL），已写入 `requirements.txt`。
- 连接参数：`DB_BACKEND` / `DB_HOST` / `DB_PORT` / `DB_NAME` / `DB_USER` / `DB_PASSWORD`；
  `Settings` 在启动时拼出 `database_url`（密码按 URL userinfo 规则编码），下游代码零改动。
- 连接池：远端库额外启用 `pool_size=5`、`max_overflow=10`、`pool_recycle=1800`、`pool_pre_ping`。
- 建表：现有 16 个 `.sql` 迁移是 SQLite 方言（`AUTOINCREMENT` / `INSERT OR REPLACE`），
  远端库改为 **ORM 模型为权威**：`Base.metadata.create_all` + 同步写入默认功能开关（7 条）
  与默认 VIP 模型（3 条），并把版本号记入 `schema_migrations`。该路径幂等。
  `schema_migrations` 的时间戳列按方言选型（MySQL/SQLite `DATETIME`、PostgreSQL `TIMESTAMP`）。
- 验证（2026-11-26，真实实例 **192.168.66.132**）：

  | 项目 | MySQL 8.4.13 | PostgreSQL 18.6 |
  |---|---|---|
  | TCP 3306 / 5432 | 连通 34ms | 连通 15ms |
  | 管理端「测试连接」 | 成功 81ms | 成功 51ms |
  | 密码错误提示 | 1045 Access denied，密码未泄漏 | SCRAM 认证失败，密码未泄漏 |
  | ORM 建表 | 23 张表 + schema_migrations | 23 张表 + schema_migrations |
  | 种子（7 开关 + 3 模型） | 写入成功、重跑幂等 | 写入成功、重跑幂等 |
  | 中文字段 CRUD | 插入/读取/更新/删除通过 | 插入/读取/更新/删除通过 |
  | 应用端到端启动 | 迁移→容器→引导 admin，health/meta/access 全 200 | 同左，全 200 |


### 19.3 数据库连接管理（管理端口）

- 新面板「数据库连接」：类型（SQLite / MySQL / PostgreSQL）、地址、端口、库名、用户名、密码。
- 接口：`GET /admin/db-config`、`POST /admin/db-test`（试连 5 秒超时）、`PUT /admin/db-config`。
- 只挂在 8849；public 端口路径直接 404（已加测试）。
- 保存写入 `backend/.env`：**只替换 DB_* 与 DATABASE_URL，其余键与注释原样保留**，
  临时文件 + 原子替换，密码双引号包裹。
- 安全：密码只写不回显（接口只给 `hasPassword`）、异常信息抹掉密码、`.env` 已在 `.gitignore`；
  保存后 `restartRequired=true`，重启服务生效。
- MySQL/PG 密码留空保存时沿用 `.env` 里的旧密码，避免界面不回显导致误清空。

### 19.4 管理界面改名

`用户管理` → `管理员管理`，`VIP 用户` → `VIP 用户管理`（菜单与面板标题）。

### 19.5 验证

- 后端 **569 passed / 0 failed**（新增 31 条：URL 构造与编码、配置解析、.env 读写、
  接口鉴权/脱敏/public 404、多库 DDL 编译、种子幂等、同业缓存命中、引导建表方言）。
- 前端 **223 passed / 0 failed**（菜单项数量断言由 6 更新为 7）。
- 修复三个只有多库场景才暴露的问题：
  ① `fund_profiles.payload` 用了无长度 `String`，MySQL 编译直接报错，改 `Text`；
  ② `quote_plus` 会把密码空格编成 `+`（userinfo 中不表示空格），改用 `quote(safe="")`；
  ③ `schema_migrations` 建表写死 `DATETIME`，PostgreSQL 报 `type "datetime" does not exist`，
  改为按方言选 `TIMESTAMP`；同时给迁移用的临时引擎补 `dispose()`，避免占着远端连接。
- 启动日志不再打印带密码的 `DATABASE_URL`，改打脱敏串。

---

## 20. 配置备份 / 恢复与自动备份（2026-11-26）

### 20.1 应用配置导出 / 导入

管理端新增「备份恢复」面板（第 8 个菜单项），把"重装或换机后要重新配一遍"的东西打成一个 JSON：

| 分区 | 内容 |
|---|---|
| `settings` | `DATA_PROVIDER_CHAIN`、`GF_SKILLS_APIKEY`、超时/重试、日志级别、`AUTH_SECRET_KEY`、管理员初始密码、VIP 默认配额等 14 项 |
| `database` | `DB_BACKEND/HOST/PORT/NAME/USER/PASSWORD` 与 SQLite 路径（同时给出脱敏 `urlHint`） |
| `tables` | 管理员账号、角色模块权限、功能开关、模型厂商（含 API Key）、VIP 账号、模型、模型授权 |

- **不含**行情/净值/财报等可回源缓存——体积大、无恢复价值；需要整库搬迁用 20.2 的 `all` 范围。
- **口令封装**：填了导出密码就走 `PBKDF2-HMAC-SHA256(20 万次) + HMAC-CTR + 16 字节 tag` 封装，
  文件里只有密文；口令不落盘、不入库，导入时必须重输。不填则明文导出（界面有红字提醒）。
- **跨机器可用**：厂商 API Key 导出时解密为明文，导入时用**目标机**的 `AUTH_SECRET_KEY` 重新加密，
  不会出现"换了机器密钥解不开"。
- 导入两种模式：`merge` 只补缺、不动现有项；`replace` 覆盖同名项（不删除文件里没有的行）。
  账号类表始终按用户名 upsert，避免把当前管理员挤掉。
- 导入写 `backend/.env` 与数据库，返回 `restartRequired=true`，**重启后生效**。
- 接口：`POST /admin/config/export`、`POST /admin/config/preview`、`POST /admin/config/import`，
  只挂 8849；内容以 JSON 返回、由前端触发下载，不在服务端落临时文件。

### 20.2 自动备份

- 开关 + 周期（每日 / 每周 / 每月）+ 时刻 `HH:MM`；周备份选周几（1-7），月备份选 1-28 号（避开 2 月缺日）。
- 备份内容：应用配置快照 + 数据库；数据库范围可选 `config`（配置/账号表）或 `all`（含行情缓存与调用流水）。
- 目标：本地目录、FTP / FTPS、SFTP、TFTP、Samba(SMB)。
  端口留空用协议默认（21/22/69/445）；远端密码与厂商密钥同一套 secretbox 加密，接口只回 `hasPassword`。
- 产物是一个 zip：`manifest.json`（版本、时间、库类型、各表行数）+ `config.json` + `data/<表>.json`。
  用 SQLAlchemy 逐表导 JSON 而不用 `mysqldump/pg_dump`，SQLite/MySQL/PostgreSQL 一套代码通吃，
  也不要求目标机装数据库客户端。
- 保留份数只对本地目录生效（超出按修改时间删最旧）；远端只负责上传，不自动清理。
- **调度不用 Windows 计划任务**：进程内 asyncio 定时器每 30 秒检查一次，且只在 `ACCESS_MODE=admin`
  的进程里启动，避免 8848/8849 双进程重复备份。这样做也符合"不改宿主机设置"的约束。
- 执行记录写 `backup_records`（时间、触发方式、状态、大小、落点、消息），保留最近 200 条。

### 20.3 恢复

- 面板上的「恢复配置」取该备份包里的 `config.json` 覆盖本机配置（等价于导入 + `replace`）。
- 完整数据恢复走 `POST /admin/backup/restore`，`scope=all` + `confirm=RESTORE`：
  逐表 `DELETE` 后按原 id 回插，PostgreSQL 额外对齐自增序列。

### 20.4 验证

- 后端 **626 passed / 0 failed**（新增 58 条：快照结构/加密/预览/合并与覆盖、包结构、保留清理、
  失败记录、调度时间、恢复校验、传输层 FTP/TFTP/本地、接口鉴权与 public 404）。
- 前端 **230 passed / 0 failed**（新增 7 条：面板结构、协议与周期选项、接口路径、二次确认）。
- 真机实测（临时库 + 临时目录，未动生产数据）：导出 → 加密导出 → 预览 → 导入新库 → 自动备份 → 下载 →
  恢复，全链路通过；管理端页面 1440px 下无溢出、记录表与按钮显示正常。
- 修复实测暴露的两个问题：
  ① 备份文件名只精确到秒，同一秒连续备份会互相覆盖 → 加毫秒 + 2 位随机后缀；
  ② 备份记录的 `fileName` 从未写回、时间按 UTC 直出（差 8 小时）→ 补写文件名并按本机时区展示。
- 复核阶段又修掉五处逻辑隐患（均已加回归用例）：
  ③ 调度参考点用 UTC、比较用本地时间，差 8 小时会让「已执行」被误判成「未执行」，可能每 30 秒重复备份
  → 统一换算成本地 naive 再比较；
  ④ 配置包缺少 `database` 段时会写空 `DB_*`，把本机库清成 SQLite → 只在文件确实带该段时才改写；
  ⑤ 跨机器恢复时配置包会改写 `AUTH_SECRET_KEY`，厂商密钥必须用「导入后生效的密钥」重新加密，
  且 `data/ai_providers.json` 里的旧密文不得覆盖它 → 有 config.json 时跳过同名配置表的整表恢复；
  ⑥ 备份包不带 `users` 数据时整表恢复会清空账号（自锁）→ 账号表为空时跳过并告警；
  ⑦ 备份/恢复并发会同时导两份大表 → 加非阻塞运行锁，手动连点直接返回"已有任务执行中"。
- 另外：TFTP 增加 32MB 上限校验（512×65535 块的回绕边界），恢复增加非 zip/超 2GB 的拦截。

### 20.5 已知限制

- FTP / SFTP / TFTP / SMB 只用替身做过协议级单测（登录、目录创建、分块、错误脱敏），
  **未对真实远端服务器做冒烟**；首次接入请在面板点「测试目标」确认。
- TFTP 不协商 `blksize`（固定 512 字节块），大包传输较慢；TFTP 无握手，`probe` 只能校验地址可解析。
- SMB 需要目标共享已存在且有写权限，程序不会创建共享。
- 备份包含 API Key 与数据库密码，目标目录/服务器的访问控制由使用者负责。

---

## 21. 修复类型检查失效：注解被隔断导致的 22 处假错（2026-11-27）

### 21.1 问题

`npm run typecheck` 报 22 处错误，13 处为 `never` 相关
（`Property 'x' does not exist on type 'never'`、`Type 'UserItem[]' is not assignable to 'never[]'`），
9 处为回调参数 `TS7006`。功能不受影响，但类型保护实际已失效。

### 21.2 根因

`ccff245` 加数据库连接面板时，在 `/** @type {AdminState} */` 与 `var state` 之间插入了
`DbConfig` 的 typedef 注释块。JSDoc 注解要求紧贴声明，被隔断后 TypeScript **静默忽略**
该注解（不报"注解无主"），`state` 退回无注解推断：`user → null`、`users → never[]`。

同一时期 `AdminState` typedef 也缺了 `dbConfig` / `backup` / `backupRecords` 三个字段——
只是在注解失效期间没暴露出来。

### 21.3 修复

| 项 | 改动 |
|---|---|
| 注解位置 | `@type {AdminState}` 移到 `var state` 正上方，并在注释里写明"不可隔断"的原因 |
| typedef 补全 | `AdminState` 增加 `dbConfig`、`backup`、`backupRecords` |
| 回调参数 | `setBackupMsg` / `fmtSize` / `fetchBackupBlob` / `downloadBackup` / `restoreBackup` / `saveJsonFile` 及 4 处 `find`/`filter`/`forEach` 回调补注解 |
| 防回归 | 新增 `frontend/tests/type-annotations.test.js`（3 条）：注解不得被下一段注释隔断、`AdminState` 必须紧贴 `var state`、state 字面量字段必须全部在 typedef 里 |
| 命令入口 | `package.json` 增加 `npm run check`（= typecheck + test） |

### 21.4 验证

- `tsc -p jsconfig.json`：**22 error → 0 error**
- 前端 `node --test`：**233 passed / 0 failed**（原 230 + 新增 3 条守卫）
- 后端未改动，626 passed 不受影响

### 21.5 给其他开发者的提醒

1. `frontend/package.json` 不含 typescript，`npm run typecheck` 依赖 PATH 上的全局 `tsc`。
   新机器先确认 `tsc --version`（验证用 5.6.3），否则这条检查会被静默跳过。
2. 提交前跑 `npm run check`，不要只跑 `npm test`——本项目的运行时测试无法覆盖类型层。
3. 看到 `never[]` / `does not exist on type 'never'` 时，先查注解是否失效，
   不要直接改业务代码：这类假错会让人误以为数据结构错了。

---

## 22. 多平台适配：Linux 启停脚本与守护程序（2026-11-27）

### 22.1 背景

此前仅有 Windows 一键脚本（`start.bat` → `scripts/start-service.ps1`）与基于计划任务的重启。
在 Linux 上只能手工敲 `uvicorn`，且管理后台的「服务启停」按钮直接调 `powershell.exe`，
在 Linux 下必然失效。

### 22.2 实现

新增 Linux 侧脚本，**行为与 Windows 版逐条对齐**，不是简化重写：

| 文件 | 作用 |
|---|---|
| `scripts/service-common.sh` | 公共库：路径推导、`.env` 解析（不 source）、端口监听、进程身份、健康探针、PID 文件、Python 探测与 venv 重建 |
| `scripts/start-service.sh` | 单实例启动，沿用四态判定（空闲 / 已健康 / 僵死 / 端口被占） |
| `scripts/stop-service.sh` | 单实例停止，动手前复核命令行，PID 文件仅作线索 |
| `scripts/serve.sh` | 前台 `exec uvicorn`，供 systemd 与看护脚本调用（信号直达 uvicorn） |
| `scripts/daemon.sh` | 无 systemd 环境的看护：退避重启 + 优雅停止 |
| `scripts/install-systemd.sh` | 生成并安装 systemd 单元（系统级 / `--user` / `--dry-run`） |
| `deploy/systemd/*.service` | 单元模板，路径占位符由安装脚本替换 |
| `start.sh` / `stop.sh` / `restart.sh` / `status.sh` | 顶层入口，与 `.bat` 对称 |

关键的平台差异处理：

| 关注点 | Windows | Linux |
|---|---|---|
| 端口监听者 | `Get-NetTCPConnection` → `netstat` | `ss -ltnp` → `lsof` → `/proc/net/tcp` inode 反查 |
| 进程命令行 | `Win32_Process.CommandLine` | `/proc/<pid>/cmdline`，无 `/proc` 时回退 `ps -eo` |
| 脱离父进程 | WMI 创建（父级是系统服务） | `setsid`（无则 `nohup` + `disown`）+ `start_new_session` |
| 优雅停止 | 只能终止进程（无控制台投递 Ctrl+C） | `SIGTERM` → 等 4s → `SIGKILL` |
| 解释器路径 | `.venv/Scripts/python.exe` | `.venv/bin/python` |
| 开机自启 | 计划任务 | systemd 单元 |

### 22.3 守护程序的两种形态

1. **systemd（推荐）**：`Restart=always` + `RestartSec=3` + `KillSignal=SIGTERM`
   + `StartLimitIntervalSec=120/Burst=10`（崩溃循环保护）+ `KillMode=mixed`
   （避免子进程收不到信号拖到 `TimeoutStopSec`）。日志 `append` 到 `logs/*.log`，
   与手动启动的落点一致。
2. **`daemon.sh`（无 systemd）**：前台拉起 `serve.sh`，退出即重启，退避 3→6→12→30s，
   稳定运行 60s 后重置；SIGTERM 时先停子进程再退出。

### 22.4 管理后台的服务启停

`app/controller/service_control.py` 按平台分流，Windows 分支完全保留原逻辑：

- **Windows**：HTTP → PowerShell → WMI → `restart-task.ps1` → 计划任务重托管（不变）。
- **Linux（脚本模式）**：`subprocess.Popen(..., start_new_session=True)` 调 `restart.sh`，
  新会话保证 admin 自己被停掉不会带走重启流程；输出写 `logs/service-control.log`，
  避免"按钮点了没反应但毫无线索"。
- **Linux（systemd 模式）**：检测到 `INVOCATION_ID` / `JOURNAL_STREAM` 时改走
  `systemctl restart affin-public affin-admin`（先系统级，失败再 `--user`）。
  这是必须的：systemd 下手动 kill 会被 `Restart=always` 立刻拉回，脚本再启动就撞端口。

### 22.5 验证

- 10 个 shell 脚本 `bash -n` 全部通过；换行符确认为 LF。
- 在 Git Bash（Windows）实测：配置解析正确读取 `.env`（HOST/PORT/DATA_PROVIDER_CHAIN）、
  陈旧 PID 文件识别与清理、Python 探测、`import app.main` 预检、`nohup` 拉起、
  健康检查通过（`数据库 up · 数据源 eastmoney`）。
- 后端相关测试：`tests/integration/test_port_isolation.py` + `test_access_api.py` 共 11 项通过。

### 22.6 已知限制（如实记录）

1. **本机没有 Linux 环境，systemd 单元未做真机验证**。`systemd-analyze verify` 也未跑过；
   首次部署请先 `install-systemd.sh --dry-run` 看生成的单元，再正式安装。
2. Git Bash 缺 `/proc`、`ss`、`lsof`、`setsid`，因此"进程识别"与"脚本退出后服务存活"
   这两条**未能在本机验证**；这两处正是 Linux 与 Windows 差异最大的地方，
   属于实现依据明确但缺实测的部分。
3. macOS 未验证。脚本避开了 GNU 特有选项（`ps -eo`、`sed -E` 均用 POSIX 写法），
   但 Homebrew 环境下的 `ps`/`lsof` 行为未实测。
4. systemd 与手动脚本**不能混用**：装了服务后用 `systemctl`，否则 `Restart=always`
   会与 `stop.sh` 打架。README 已写明。

---

## 23. 大盘数据模块（2026-11-27）

### 23.1 范围

股票分组新增第 2 个菜单「大盘数据」：

- 7 个主要指数的当日快照（点位、涨跌额/幅、今开、最高、最低、昨收、振幅、成交量、成交额）；
- 点卡片切换：该指数**当日分时**（点位 + 均价 + 昨收基准线）与**近 20/60/120 日日 K + 成交量**；
- 顶部给出指数横向汇总（上涨/下跌/平盘个数、成交额合计、领涨/领跌）。

不做的事：不做全市场涨跌家数（东财该接口不稳定，宁可不做也不猜）、不做资金流向、
不落库（当日快照分钟级失效，没有回看价值）。

### 23.2 数据源实测（2026-11-27，不凭记忆）

| 用途 | 接口 | 实测结果 |
|---|---|---|
| 批量快照 | `push2.eastmoney.com/api/qt/ulist.np/get` | 7 个指数一次返回，字段 f2/f3/f4/f5/f6/f12-f18 齐全 |
| 当日分时 | `push2.eastmoney.com/api/qt/stock/trends2/get` | 241 个点（09:30–15:00），含 `preClose` 与均价 |
| 日线（主） | `push2his.eastmoney.com/api/qt/stock/kline/get` | **当天三个域名全部 `RemoteProtocolError`**，主域与 1. 长期被丢，2. 时好时坏 |
| 日线（备） | `web.ifzq.gtimg.cn` 腾讯日 K | 正常，字段 `[日期,开,收,高,低,成交量]`，成交量单位与东财一致，但**没有成交额** |

### 23.3 关键决策

1. **展示值用字符串、图表序列用数值**：卡片走 `peer` 模块的约定（后端格式化好，前端不算术），
   但 ECharts 的坐标轴需要 number，所以 `daily.bars` / `intraday.points` 保持 float。
2. **日线副图用成交量而不是成交额**：东财有成交额、腾讯没有；改用两个源都有的成交量，
   换源时图不会突然空一半。单位统一为亿手。
3. **日线失败不拖垮整页**：`bars` 为空 + `meta.warnings` 说明，快照与分时照常展示。
   只有快照或分时失败才返回 503。
4. **东财 kline 熔断**：一次失败要试 3 域名 × 2 种网络模式（约 8 秒），失败后
   5 分钟内直接用腾讯，避免每次刷新都让用户等一轮。
5. **代理与直连都要能走**：实测系统代理能转发 `push2`，却对 `push2his` 直接断开；
   而只能靠代理上网的环境反过来。日线请求两种模式都试，谁通用谁。
6. **点卡片立即高亮**：切换指数要回源取日线，首次可能几秒；高亮等接口回来才变会让用户
   以为没点上，所以先乐观更新，数据回来再按 `selected` 校正。

### 23.4 前端结构

| 文件 | 职责 |
|---|---|
| `assets/market/types.js` | 纯 JSDoc typedef，与 `dto/market.py` 字段一一对应 |
| `assets/market/charts.js` | 纯函数：`buildIntradayOption` / `buildDailyOption`，可在 Node 里直接断言 |
| `assets/market/view.js` | 取数、卡片渲染、事件绑定、loading/告警 |
| `index.html` | 桌面菜单 + 移动端胶囊 + `section#viewMarket` |
| `app.js` | `activeView` 联合类型、`switchView` 白名单与显隐、`initMarketView` / `showMarketView` |

### 23.5 验证

- 接口实测：`/api/v1/market/overview?code=SH000001&days=60` 返回 7 个指数、241 个分时点、
  60 根日线，`meta.warnings` 为空（东财失败后自动走腾讯）。
- 页面实测（无头 Edge，1440×1100 整页截图）：卡片 7 个成 4+3、两张图正常渲染、
  无告警条、日线未隐藏。
- 交互实测：点「深证成指」→ `selected=深证成指`、卡片高亮切换、请求数 +1；
  点「120 日」→ 日 K 根数 60 → 120、标题变「近 120 日走势」。
- 后端新增 10 项单测（字段解析、缓存命中、多域名回退、全失败抛错、格式化、汇总、降级、参数夹取）
  全部通过；`tests/unit` 套件全绿。
- 前端 243 项通过（新增 10 项大盘用例）；`tsc` 0 error。

### 23.6 已知限制

1. 分时只在交易时段有数据；非交易日接口返回上一交易日，`meta.tradeDate` 会如实反映。
2. 指数只覆盖 7 个，港股/美股/中证全指等未接入。
3. 腾讯备份源没有成交额，因此日线副图只能表达量能，不能表达金额。
4. 北证50 在腾讯源可能不可用；若东财同时不可用，该指数的日线会降级为空并给出提示。
5. 大盘**快照/分时/日 K** 不落库，换设备/清缓存后首次打开需要回源（约 1–3 秒，东财不可用时约 8 秒）；
   逐日**量能序列**是落库的，见第 24 章。

---

## 24. 沪深两市量能图与增量缓存（2026-11-27）

### 24.1 需求

在大盘视图再加一张图：逐日成交量 + 成交额折线，1/2/3/4/5 年快捷区间，
可叠加一只个股的成交额；相关数据落库并动态增量更新。

### 24.2 数据源选型（全部实测，不凭记忆）

| 源 | 结果 |
|---|---|
| 东财 `push2his/push2/2.push2his` 的 `kline/get` | **三个域名全部 RemoteProtocolError**（当天整段被丢，换 UA/token/协议均无效） |
| 网易 `quotes.money.163.com/service/chddata.html` | 502（服务不可用） |
| 腾讯 `web.ifzq.gtimg.cn/.../fqkline` | 可用，但**只有成交量，没有成交额** |
| 同花顺 `d.10jqka.com.cn/v6/line/{code}/01/{year}.js` | **可用，且同时带成交量与成交额** |

同花顺要点：

- 字段顺序是 `日期,开,高,低,收,量,额,涨幅`（**收盘在第 5 列**，不是第 3 列）；
- 成交量单位是**股**，东财是**手**，入库前统一 ×100 归一为股；
- 上证指数要用历史遗留代码 `hs_1A0001`，不是 `hs_000001`（后者是平安银行）；
- 按自然年分文件，一年一次请求，天然幂等。

### 24.3 表与增量策略

新表 `daily_ohlcv(kind, code, trade_date, open/high/low/close, volume, amount, source)`，
迁移 `018`。`amount` 允许为空，upsert 时空值不覆盖已有值。

增量判断（`_ensure_covered`）：

- **起点按年份比较**：`first.year > start.year` 才补。用精确日期比较会因
  “库里第一条是 1 月 3 日、start 是 12 月 1 日”这种跨年边界差一天就每次重拉整年；
- **末端按精确日期比较**：必须覆盖到最近一个交易日（工作日 15:00 后要求当天）。

覆盖后的请求零网络；切到更长区间时只补更早的年份。

### 24.4 关键决策

1. **深市用深证综指（399106），不是深证成指**：成指只统计 500 只成分股，
   成交额会明显偏小；综指才覆盖深市全部。
2. **两市缺一侧就留空**：只有沪市有数据的日期不出点，不拿半天数据冒充全天。
3. **末点用当日快照补**：同花顺当天那行常是“量 0 / 额空”的占位，
   展示层用 `push2` 实时快照补最后一个点（仅内存，不写库——当日值明天就变）。
4. **0 归一为 NULL**：同花顺占位行的成交量 0 若原样入库，会把当天覆盖成 0
   （实测 2026-11-27 上证就被清过一次），因此在解析层把 0 转成 None，
   仓储层“空值不覆盖”。
5. **个股叠加挂第三根轴**：大盘成交额（万亿级）与个股（十亿级）差 2–3 个数量级，
   同轴会把个股压成贴地直线。

### 24.5 顺带修正的口径错误

第 23 章的 `summary.totalAmount` 原先把 7 个指数的成交额直接相加，
深市（成指与综指同口径）被重复计算，得到 36466.50 亿这种无意义数字。
现改为**只取上证指数 + 深证成指**（两市各一个代表），得到 19997.94 亿。

### 24.6 验证

- 接口实测：3 年 727 个交易日、5 年 1212 个交易日；首点 7727.68 亿、
  末点 19997.94 亿（沪 9297.77 + 深 10700.17）；重复请求 `fromCache=True` 且零回源。
- 增量实测：1 年 → 5 年时自动补 2021/2022 年，起始日期变为 2021-11-29。
- 叠加实测：输入 600519 → 三条线三个轴，名称反查为“贵州茅台”，
  日成交额 25–95 亿区间，与卡片数据自洽。
- 后端新增 12 项单测（解析/归一/幂等/缓存命中/补历史/缺一侧/末点补值/叠加/失败抛出）全过；
  前端新增 5 项（选项与元素、双轴、叠加第三轴、空值断线、无数据不画线）全过，共 248 项；
  `tsc` 0 error。

### 24.7 已知限制

1. 同花顺是公开网页接口，非官方承诺的开放 API；已把请求压到“一年一次”，
   但大批量首次建缓存（5 年 × 2 市场 + 个股）仍需约 10 秒，期间页面显示加载态。
2. 个股叠加只支持 6 位 A 股代码，港股/美股没有同口径的量能数据。
3. 个股当日数据要等上游更新（通常收盘后一段时间），最后一点可能缺失，图中断线。
4. 若同花顺整体不可用且本地无缓存，接口返回 503；有缓存时降级用本地数据并给出提示。

---

## 21. 首次运行初始化引导（2026-11-28）

**背景**：部署时自动生成随机管理员密码，用户不知道，只能 SSH 上服务器翻 `.env`；
登录提示"账号密码错误"时容易误以为是程序 bug。

**做法**：把"设账号密码"交回管理员本人。

- 后端新增 `GET /api/v1/setup/status`（空库返回 `initialized=false`）与
  `POST /api/v1/setup/admin`（仅当 `users` 表为空时可调，成功后直接返回登录令牌）。
- 长度/强度在 `SetupService` 校验：账号 3-32 位（字母数字 `_.-`）、密码 ≥8 位、
  至少两类字符、不得与账号相同、拒绝常见弱口令；密码只存 `pbkdf2_sha256` 哈希。
- 已初始化后再次调用固定 **403**，避免被用来添加第二个管理员。
- 接口只挂在 8849，public 端口 404（与其它管理接口一致）。
- 新增配置 `AUTO_CREATE_ADMIN`（默认 `false`）：默认不建号；无人值守部署设 `true`
  可保留旧的"用 `.env` 密码自动建号"行为。
- 前端：管理页启动先查 `/setup/status`，未初始化显示引导页；创建成功后进入
  「管理员已创建」页，提醒立即保存（密码不再显示），点「我已保存，进入后台」才进面板。

**验证**

- 后端 **660 passed**（新增 13 条：状态、建号、令牌可用、重复调用 403、6 类非法输入、
  哈希落库、AUTO_CREATE 兼容、public 404）。
- 前端 **260 passed**（新增 6 条：三视图结构、启动分支、skipAuth、保存提醒、前端校验）。
- 真浏览器联调（空库实例）：进页面→引导页；弱密码→"需包含…至少两类"并停留；
  强密码→保存提醒页（账号 admin）→进入后台；刷新直接进后台；再次调初始化接口 403。

**已知限制**：忘记密码没有自助找回，需手工重置（后续可加"重置管理员"命令）。

**部署侧修复**：空库 + public/admin 同时启动时，两个进程并发跑迁移会撞
`ON CONFLICT ... does not match any UNIQUE constraint`（admin 首启崩溃、靠 systemd 重启恢复）。
新增 `migrations/lock.py` 跨进程文件锁串行化迁移，已验证两进程同时启动均正常。

---

## 22. 模块权限同步补全（2026-11-28）

**问题**：「大盘数据」是后来新增的模块，但只加了前端菜单，管理后台两处管理都没它：

| 漏登记位置 | 后果 |
|---|---|
| 后端 `MODULES` | 「模块访问权限」表里没有 market，管理员关不掉 |
| `feature_flags` + `FEATURE_BY_PATH` | 「功能启停」里没有大盘，`/api/v1/market/*` 停用后仍可调用 |
| 前端 `VIEW_MODULE` / `MODULE_FEATURE` | 即使权限关了，菜单也不会隐藏 |

**修复**

- `MODULES` 增加 `("market", "大盘数据")`，位置与左侧菜单一致（股价之后）
- 新增迁移 `019_market_permission.sql` 登记功能开关 `market`；`DEFAULT_FEATURE_FLAGS` 同步
- `FEATURE_BY_PATH` 增加 `/market` → `market`，两个大盘接口挂 `require_module("market", "market")`
- `access-view.js` 补 `market` 映射，菜单与 `data-fund-pane` 隐藏逻辑生效
- 管理后台不需要改代码：模块权限表由 `MODULES` 派生、功能启停由 `feature_flags` 派生，
  新增后自动出现在两个面板里

**防回归**

- 新增 `frontend/tests/module-sync.test.js`：菜单 `data-view`、`VIEW_MODULE` 映射、
  后端 `MODULES`、功能开关清单四者交叉校验，少一处就失败
- 新增 `backend/tests/integration/test_market_permission.py`：管理端能看到 market、
  `access/effective` 暴露它、关闭开关或撤销模块授权后接口返回 403

**验证**：后端 666 passed（+5），前端 266 passed（+3）。

---

## 25. 板块估值历史回填扩展到 5 年（2026-12-01）

**现象**：板块详情页选 5 年时，板块指数曲线是全程的，但平均/加权 PE、PB
只从 2025-10 左右开始（银行板块截图确认）。

**根因**：个股估值底座 `stock_valuation_daily` 的回填起点写死为
`SECTOR_DEFAULT_DAYS`（250 交易日，`_calendar_span` 折算约 402 自然日）。
2026-11-30 倒推 402 天正好是 2025-10-24，与图上估值线起点吻合；
`_sync_valuation` 又把请求区间与底座取交集，于是更早日期静默留空。
同花顺板块指数走的是另一条按年取数的链路，所以不受影响。

**修复**

- 新增 `_HISTORY_TARGET_DAYS = SECTOR_MAX_DAYS`（5 年）作为底座目标历史；
- 后台回填改为两阶段：先把末端补到最近交易日（列表页不受影响），
  再每轮向前补约一年，直到覆盖目标起点；一次后台任务最多推进 8 轮。
  东财全市场 5 年约 628 万行 / 629 页，分批可避免首轮长时间占用；
- 请求区间早于底座起点时，`meta.warnings` 明示最早日期并触发后台补数，
  不再静默截断；补完后刷新即可看到完整曲线。

**验证**

- `test_extends_history_after_tail_is_current`：末端齐备后下一轮回源区间
  落在底座起点之前，且按年分块而非一次拉 5 年；
- `test_long_range_warns_and_kicks_history_backfill`：长区间请求带警示并触发补数；
- `test_stale_tail_is_fetched_in_chunks`：老库落后多年时末端也按段推进，
  不做一次性全区间拉取；
- 原有分页边界「按完整交易日落库」用例保持通过；板块单测 18 passed，
  后端全量 **687 passed / 0 failed**。

---

## 26. 大盘多源负载均衡、自动切换与指数多周期图（2026-12-24）

**背景**：阿里云实例 `39.103.85.57` 在 2026-12-23 盘中连续出现
`/api/v1/market/overview` 返回 503，日志显示 `push2.eastmoney.com/api/qt/ulist.np/get`
与 `push2his` 全系主机 `RemoteProtocolError: Server disconnected without sending a response`
（上游对该服务器 IP 的路径/域名级拦截，共 8 次 503）。同日实测腾讯
`qt.gtimg.cn` / `web.ifzq.gtimg.cn` 与新浪 `hq.sinajs.cn` / `quotes.sina.cn`
均 200，且覆盖全部 7 个指数（含北证50）的快照、分时与日/周/月 K 线。

**改动**

- 新增 `backend/app/datasource/market_sources.py`：东财 / 腾讯 / 新浪三家独立适配器，
  统一产出 `IndexQuote` / `IntradayPoint` / `DailyBar`；东财内部多编号主机轮询，
  单主机探测超时压到 4 秒。
- `MarketSourcePool` 负责**加权轮询 + 失败自动切换 + 冷却恢复**：随机起点避免多实例
  同时打同一家；成功即游标前进并清零失败计数；失败按 120s → 240s → 480s（上限 600s）
  退避冷却，429 直接 600s；全冷却时按到期先后半开探测，上游恢复后自动回切。
  降级与真实来源写入 `meta.warnings` / `meta.source`。
- `MarketDataProvider` 增加陈旧缓存兜底：全部上游不可用时，快照/分时/K 线分别在
  600s / 900s / 3600s 内展示缓存并明示取数时间，而不是立刻 503；无任何缓存才抛错。
- 新增 `GET /api/v1/market/kline?code=&period=day|week|month&limit=` 与 `MarketKline` DTO，
  周/月线优先取上游原生周期，新浪源由日线按自然周/月聚合（开取首日、高低取极值、
  收取末日、量求和）。
- 前端指数主图合并为单卡周期切换（参考同花顺/东方财富/雪球）：
  `分时 / 日K / 周K / 月K`，历史图支持 `K 线 / 收盘线`、MA5/10/20、
  红涨绿跌成交量与 dataZoom 缩放；按 `code|period|limit` 前端短缓存。
  腾讯/新浪不提供均价线时隐藏均价图例，不臆造换算值。

**验证**

- 阿里云实测：东财被拒时 1.04s 自动切腾讯，快照/分时/周/月 K 在腾讯与新浪间轮询分摊，
  东财进入 120s 冷却；全部 7 指数均可取数。
- 新增 `tests/unit/test_market_sources.py` 9 项（三厂商解析、轮询、切换、冷却、
  429 长冷却、陈旧缓存、服务层与接口校验）；后端全量 **770 passed / 0 failed**，
  前端 **296 passed**，`tsc -p jsconfig.json` **0 error**。

---

## 27. 日/周/月 K 线自定义时间段（2026-12-24）

**背景**：第 26 章的指数主图虽支持 `分时 / 日K / 周K / 月K`，但历史 K 线只能取「最近 N 根」，
且日线写死 20/60/120、周/月写死 60 根，用户无法按任意起止日期回看行情。

**改动**

- `GET /api/v1/market/kline` 新增 `start` / `end`（`YYYY-MM-DD`，含端点，可只传一端），
  与 `limit` 模式互斥、区间优先；`MarketKline` 增加 `start`、`end`、`rangeFrom`、
  `rangeTo`；所选区间无交易数据时在 `meta.warnings` 明示而不是报错。
- 三家数据源按各自能力支持区间：东财透传 `beg`/`end`；腾讯原生支持日期区间，
  但实测 `count` 参数优先于 `start`，故按 **3 年一段**切分请求再合并去重；新浪只有
  「最近 N 根」（实测上限 400），按起始日估算回看深度，深度不足即抛错触发池切换到其他厂商。
- 进程内 K 线缓存键扩展为含起止日期，最多保留 48 项（淘汰最旧的 24 项）避免无界增长；
  全部上游失败仍沿用陈旧缓存兜底与告警。
- 前端 index 主图工具行新增「时间段」条：近1月 / 近3月 / 近6月 / 近1年 / 近3年 / 近5年 /
  全部 + 起止日期输入与「应用」，默认「近1年」，日/周/月三周期共用；点 20/60/120 根
  可切回根数模式（对三周期均生效）。前端缓存键含起止日期，并用请求序号避免快速切换时
  旧响应覆盖新结果；标题下如实显示实际返回的起止日期与根数。

**验证**

- 新增后端单测 5 项（区间过滤与参数透传、空区间告警、腾讯分段拼接、新浪深度守卫、
  接口日期校验），大盘相关 42 项全部通过；前端 297 passed、严格 `tsc` 0 error。
- 真实上游实测腾讯 `fqkline/get` 原生区间有效、3 年分段（count=800）完整覆盖起始日。

**免责声明**：本工具及其输出的全部数据仅供参考，不构成任何投资建议。行情数据可能延迟或存在缺失，请以交易所及券商官方数据为准。投资有风险，决策需谨慎。



## 28. 大盘多源与自定义时间段修复（2026-12-24）

**修复范围**：一次处理排查出的 P0 + 全部 P1 + P2。

- **前端竞态**：`load()` 加 `overviewSeq` 并校验 `payload.selected === state.selected`；
  切换指数、刷新直接调用 `reloadKline()` 强制按新指数回源并先隐藏旧图；概览回调不再
  间接触发 K 线请求；命中 K 线缓存复位 `klineLoading`；自定义日期补 `YYYY-MM-DD` 校验
  与起止输入框 min/max 联动。
- **来源标注与并发隔离**：`last_sources` / `warnings` 改为 `ContextVar` 每请求独立；
  快照 / 分时 / K 线缓存平行记录 vendor，命中与陈旧兜底时如实回填 `meta.source`；
  `MarketSourcePool` 的游标/冷却/失败计数加 `RLock`（网络请求在锁外）。
- **上游深度与区间**：新浪实测深度上限 400（原按 1023 估算），区间模式同时校验起止
  覆盖，不足即抛错触发切源；腾讯仅传 `end` 时回推 3 年窗口（从 6 段降到 1 段），
  分段空返回抛错避免静默缺段，并限制最多 12 段；起始日缺口 >7 天改报「上游历史最早
  可追溯至 X」；区间模式 `limit` 取 `max(6000, len(bars))` 与实际返回一致。

**验证**：新增后端 6 项、前端 1 项回归测试；大盘相关后端 48 项、前端 298 passed、
严格 `tsc` 0 error。详见 `PITFALLS.md` 第 36 条。

**免责声明**：本工具及其输出的全部数据仅供参考，不构成任何投资建议。行情数据可能延迟或存在缺失，请以交易所及券商官方数据为准。投资有风险，决策需谨慎。
