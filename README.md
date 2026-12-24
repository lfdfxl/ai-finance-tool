# AI 金融数据工具

> A 股与场外基金的可视化分析工具：估值分位、财报、股息率、同业对比、基金净值与定投回测，全部数据可溯源，不含任何模拟行情。
>
> 完全开源，GPL-3.0，详见 [LICENSE](LICENSE)。

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white)
![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-2.0-D71F00)
![Frontend](https://img.shields.io/badge/前端-原生%20ES%20Module%20·%20零构建-blue)
![Database](https://img.shields.io/badge/数据库-SQLite%20%7C%20MySQL%20%7C%20PostgreSQL-4479A1)
![Tests](https://img.shields.io/badge/测试-后端%20684%20·%20前端%20287-brightgreen)
![License](https://img.shields.io/badge/License-GPL--3.0-blue)

---

## 目录

- [项目简介](#项目简介)
- [功能特性](#功能特性)
- [界面预览](#界面预览)
- [技术架构](#技术架构)
- [快速开始](#快速开始)
- [Linux 部署与守护](#linux-部署与守护)
- [配置说明](#配置说明)
- [项目结构](#项目结构)
- [数据口径与合规](#数据口径与合规)
- [开发与测试](#开发与测试)
- [已知限制](#已知限制)
- [免责声明](#免责声明)
- [开源协议](#开源协议)

---

## 项目简介

这是一个本地部署的 A 股 / 场外基金分析工具。它不做预测、不给买卖建议，只把「现在贵不贵、跟自己过去比在什么位置、同业横向差多少」用可核查的方式画出来。

项目从第一天起就守着三条硬约束：

1. **不伪造数据。** 上游取不到时接口直接返回 `503 DATA_SOURCE_UNAVAILABLE`，绝不用随机数或合成序列冒充行情。内置示例数据默认关闭；即便开启，响应也强制带 `isSample=true`，前端会打上「示例数据」角标。
2. **口径写在界面上。** 每个图表都标注复权方式、数据源、取数时间、是否命中本地缓存。PE 用 TTM、PB 用 MRQ、估值带用 P75/P50/P25，这些不是注释里的小字，而是页面上的标签。
3. **金额不走浮点。** 后端金额字段统一 `Decimal`，前端按字符串渲染，避免累加误差在收益率上放大。

技术上是「零构建前端 + 单体 FastAPI」：前端不需要 `npm install`，不需要打包器，改完刷新即可；后端按 `controller / service / datasource / repository / domain` 分层，方便替换数据源或加新指标。

---

## 功能特性

### 股票模块（A 股）

| 功能 | 说明 |
| --- | --- |
| **股价 / PE / PB 绘图** | 支持 1/2/3/4/5/7/10 年区间与任意起止日期；前复权 / 后复权 / 不复权；估值分位带 P75/P50/P25 三条参考线；PE、PB、股价三条曲线可同图叠加（各指标独立 Y 轴，可分别开关） |
| **大盘数据** | 7 个主要指数（上证 / 深证 / 创业板 / 科创50 / 沪深300 / 中证500 / 北证50）的当日点位、涨跌、成交额与振幅；点卡片切换指数，主图支持**分时 / 日 K / 周 K / 月 K** 自由切换（参考同花顺、东方财富、雪球）：分时有昨收基准线与均价线，历史图支持 K 线 / 收盘线、MA5/10/20、红涨绿跌成交量与缩放，日线可选 20/60/120 根；下方另有**沪深两市量能图**：逐日成交额与成交量双轴折线，可选 1/2/3/4/5 年，可叠加任意一只 A 股的成交额（第三轴）；量能序列落库并增量更新。行情三家数据源（东财 / 腾讯 / 新浪）轮询分摊、失败自动切换并冷却，上游全断时展示标注时间的近期缓存 |
| **板块数据** | 与「大盘数据」同级切换（二级视图）。左侧 90 个行业列表（含当日涨跌幅、可筛选）；右侧五张图：板块指数、平均 PE、平均 PB、加权平均 PE、加权平均 PB，各带 P80 / P50 / P20 三条参考线；另有九线同框图，把板块指数、四项估值与大盘指数、任意个股按各自首个有效值归一化到 100 后同尺度绘制，图例可逐条开关 |
| **财报数据** | 最多 32 期报告期指标（可切 12 / 16 / 20 / 24 / 28 / 32 期）：营收与净利、盈利能力、偿债与营运、每股指标四组图表 + 明细表；切换期数只读本地缓存 |
| **股息率 / 股债利差** | 股息率与 10 年期国债收益率对比，给出利差曲线与历史分位；分红方案明细可查 |
| **同业对比** | 2–6 只 A 股横向对比：每格「数值（行业中位数）+ 同业排名」，另配雷达图、估值-成长散点、归一化股价走势；行业基准取申万二级中位数并剔除 PE/PB ≤ 0 与 B 股 |

### 基金模块（场外基金）

| 功能 | 说明 |
| --- | --- |
| **净值走势 / 历史位置** | 累计净值 / 单位净值 / 复权净值三条口径；P80/P50/P20 分位线与当前位置标签；叠加 MA120 / MA250 均线观察趋势；可展开基金档案卡（类型、规模、经理、成立日） |
| **模拟定投** | 按历史复权净值回测：每日 / 每周 / 每两周 / 每月 / 期初一次性买入；支持定期定额、均线偏离、估值分位、回撤加仓四种策略；现金分红 vs 红利再投；最多 7 个方案同图对比 XIRR 与最大回撤 |
| **基金对比** | 2–4 只基金归一化累计收益（起点 = 0），可叠加沪深 300 等指数基准；输出区间收益、年化、最大回撤、波动率、夏普、上涨交易日占比、阶段涨幅、日收益相关性矩阵 |

### AI 助手

- 仅对 **VIP 用户**开放，VIP 账号与管理员账号分表存放（`vip_users` / `users`），物理隔离。
- 流式输出；自动注入当前页面上下文（正在看的标的、区间、指标），可直接问「这只股票现在估值贵吗」。
- 模型厂商由管理员在后台配置：内置国内常见厂商、自定义 BaseURL、本地部署（Ollama / LM Studio 等），API Key 加密入库、界面只回显末四位。
- 按 VIP 账号配置配额（总量 / 每日）与可用模型范围。

### 管理后台（独立端口 8849）

| 菜单 | 功能 |
| --- | --- |
| **管理员管理** | 管理员账号增删改、停用、重置密码 |
| **VIP 用户管理** | VIP 账号、配额（总量 / 每日）、模型授权 |
| **模型配置** | 厂商 BaseURL / API Key / 模型列表 / 思考强度 / 超时；支持测试对话 |
| **模块访问权限** | 按角色控制股票、基金、AI 等模块的可见性 |
| **功能启停** | 全局开关（如 AI 应用、同业对比），关闭后对应接口返回 403 |
| **数据库连接** | SQLite / MySQL / PostgreSQL 切换，填地址、端口、库名、账号密码；支持「测试连接」，保存后写入 `.env` 并提示重启 |
| **备份恢复** | 应用配置导出 / 导入（可选口令加密）、自动备份（日 / 周 / 月，落点支持本地、FTP/FTPS、SFTP、TFTP、SMB）、备份记录与一键恢复 |
| **服务启停** | 查看实例状态、重启服务（调 `start.bat` / `stop.bat`） |

#### 首次运行：自己设置管理员账号

系统默认**不会**自动生成管理员密码。全新数据库第一次打开 `http://127.0.0.1:8849/`
会直接进入**初始化引导**：

1. 填写管理员账号（默认 `admin`，可改）与显示名；
2. 设置密码（至少 8 位，需包含大写 / 小写 / 数字 / 符号中的至少两类，不能与账号相同）；
3. 创建成功后页面会停在「**管理员已创建**」，请立即把账号与密码保存到密码管理器——
   系统只保存密码哈希，**无法找回明文**，忘记只能手工重置；
4. 点「我已保存，进入后台」进入管理面板；之后再打开就是普通登录页。

已有账号的系统不会显示引导页，直接登录即可。无人值守部署（容器 / CI）可设
`AUTO_CREATE_ADMIN=true`，用 `.env` 的 `ADMIN_USERNAME` / `ADMIN_INITIAL_PASSWORD` 自动建号。

### 其他

- **双端口进程隔离**：8848 是普通用户只读实例，8849 是管理实例。管理接口在 public 进程里**根本不注册**，不是靠前端隐藏。
- **多数据库**：同一套迁移脚本，执行时按目标方言转译，SQLite / MySQL / PostgreSQL 均可建表。
- **移动端适配**：≤ 720px 自动切换为顶部胶囊导航，图表高度自适应。
- **缓存落库**：行情、净值、财报、同业基准均落本地表，带「末端到齐 + 起点覆盖」双判据，不会把半截数据当完整缓存。

---

## 界面预览

**股票 · 股价 / PE / PB 绘图**：XD 贵州茅台，3 年区间，股价（前复权）叠加 P80 / 中位 / P20 估值带；纯白底三栏工作台，右侧为估值位置标尺。

![股价 PE PB 绘图](docs/screenshots/readme-01-stock-pe.png)

**浅色 / 深色主题**：默认浅色，点顶栏「◐ 切换深色」即时换肤并记住选择；深色为中性深灰，不是青色底。

![深色主题](docs/screenshots/readme-16-dark.png)

**股票 · 大盘数据**：7 个主要指数当日快照，点卡片切换指数，主图可在「分时 / 日 K / 周 K / 月 K」间切换，历史图可选 K 线或收盘线；分时含昨收基准线与均价线，历史图带 MA5/10/20 与红涨绿跌成交量。

![大盘数据](docs/screenshots/readme-14-market.png)

**大盘 · 沪深两市量能**：逐日成交额（蓝）与成交量（橙）双轴折线，可选 1/2/3/4/5 年；输入代码即可叠加个股成交额（第三轴，虚线）。数据落库在 `daily_ohlcv`，切更长区间时只补更早的年份。

![沪深两市量能](docs/screenshots/readme-15-turnover.png)

| 财报数据 | 股息率 / 股债利差 |
| --- | --- |
| ![财报数据](docs/screenshots/readme-02-finance.png) | ![股息率与股债利差](docs/screenshots/readme-03-dividend.png) |

**股票 · 同业对比**：贵州茅台 / 五粮液 / 泸州老窖，每格「数值（行业中位数）+ 同业排名」，下方是雷达图与估值-成长散点。

![同业对比](docs/screenshots/readme-04-peer.png)

| 基金 · 净值走势 / 历史位置 | 基金 · 模拟定投 |
| --- | --- |
| ![基金净值](docs/screenshots/readme-05-fund-nav.png) | ![模拟定投](docs/screenshots/readme-06-dca.png) |

**基金 · 基金对比**：两只基金归一化累计收益，附区间收益、回撤、夏普与相关性矩阵。

![基金对比](docs/screenshots/readme-07-fund-compare.png)

| 管理后台 · 管理员管理 | 管理后台 · 数据库连接 |
| --- | --- |
| ![管理员管理](docs/screenshots/readme-08-admin-users.png) | ![数据库连接](docs/screenshots/readme-09-admin-db.png) |

**管理后台 · 备份恢复**：上半部是配置导出 / 导入，下半部是自动备份（图示切到 SFTP 目标）。

![备份恢复](docs/screenshots/readme-11-admin-backup.png)

| 管理后台 · 模型配置 | AI 助手（VIP 登录入口） |
| --- | --- |
| ![模型配置](docs/screenshots/readme-10-admin-ai.png) | ![AI 助手](docs/screenshots/readme-12-ai-drawer.png) |

**移动端**：390px 视口自动切换为胶囊导航，图表与表格纵向排布。

<img src="docs/screenshots/readme-13-mobile.png" width="360" alt="移动端">

> 截图取自本机实际运行环境（2026-12-20），行情数据日期为 2026-12-18。实际界面以你本地取数时间为准。
> AI 助手截图是未配置厂商时的 VIP 登录入口——AI 功能需要先在「模型配置」里填好厂商才能对话。

---

## 技术架构

```
┌──────────────────────────────────────────────────────────────┐
│  浏览器（原生 ES Module，无构建、无框架）                      │
│  index.html / admin.html + ECharts 5 + 自研视图层              │
└───────────────────────────┬──────────────────────────────────┘
                            │  HTTP / JSON（统一信封 code/message/data/requestId）
┌───────────────────────────▼──────────────────────────────────┐
│  FastAPI（8848 public / 8849 admin 两个独立进程）              │
│  ├── controller/   路由与鉴权，统一异常映射                    │
│  ├── service/      业务编排：缓存判据、图表组装、配额、备份    │
│  ├── datasource/   上游取数 + 降级链（gfskills → eastmoney → sample）│
│  ├── repository/   数据访问                                    │
│  ├── domain/       SQLAlchemy ORM 模型                         │
│  └── util/         加密（secretbox）、传输（FTP/SFTP/SMB）、转义 │
└───────────────────────────┬──────────────────────────────────┘
                            │  SQLAlchemy 2.0
┌───────────────────────────▼──────────────────────────────────┐
│  SQLite（默认，WAL） / MySQL / PostgreSQL                       │
│  migrations/*.sql + 方言转译层（AUTOINCREMENT → IDENTITY 等）   │
└──────────────────────────────────────────────────────────────┘
```

### 技术选型

| 层 | 选择 | 理由 |
| --- | --- | --- |
| Web 框架 | FastAPI + Uvicorn | 类型化出入参、自动 OpenAPI、异步流式输出（AI 场景） |
| ORM | SQLAlchemy 2.0 | 同一套模型跨三种数据库，迁移不必写三份 |
| 校验 / 配置 | Pydantic v2 + pydantic-settings | `.env` 加载、字段校验、密钥用 `SecretStr` 防日志泄漏 |
| 数据库 | SQLite（默认）/ MySQL / PostgreSQL | 单机零依赖起步；需要多人共用时切服务端库，迁移脚本自动转译方言 |
| 前端 | 原生 ES Module + ECharts 5 | 无 `node_modules`、无打包步骤，改一行刷新即生效 |
| 类型检查 | `tsc --checkJs` 严格模式 | 纯 JS 也享受类型安全（`strict` + `noUncheckedIndexedAccess`） |
| 测试 | pytest + pytest-xdist / `node:test` | 后端 626 项、前端 233 项 |

### 关键设计

**1. 缓存双判据（不是数行数）**

判断缓存能否复用必须同时满足：

- **末端到齐**：最新行 ≥ `expected_last_trading_day(end, today)`。当日 K 线未收盘时锚点取「今天 − 1 天」，`end` 早于今天时锚点就是 `end`（减一天会吞掉当天），周末回退到周五。
- **起点已覆盖**：`metrics_coverage` 记录的「请求窗口」必须覆盖本次 `start`。

只满足其一就回源。只数行数会被「中间被上游截断」的序列骗过。

**2. 同源约束**

复权与不复权序列必须来自同一厂商。降级时如果只成功一半，整组换源重取——混口径会让斜率和分位失真。

**3. 不伪造降级**

降级链按 `DATA_PROVIDER_CHAIN` 顺序尝试，每次回退记 `warnings`，但低优先级源**不得冒称**高优先级源的 `source`。全部失败则 503，让问题暴露而不是掩盖。

**4. 双端口物理隔离**

`ACCESS_MODE=public` 的进程里，管理路由压根不 `include_router`；不是靠前端隐藏菜单。所以打 8848 的 `/api/v1/admin/*` 只会 404。

**5. 备份不依赖数据库客户端**

备份包是 zip：`manifest.json` + `config.json` + `data/<表>.json`。用 SQLAlchemy 逐表导 JSON，不做 `mysqldump` / `pg_dump`，因此三种数据库一套代码，目标机也不需要装数据库客户端。远端密码与厂商密钥共用同一套 secretbox 加密，接口只回 `hasPassword`。

---

## 快速开始

### 环境要求

- **Python ≥ 3.11**（用到 `X | None` 语法与新版类型特性）
- **Windows 10/11** 或 **Linux**（glibc 发行版；systemd 可选）
- 无需 Node.js —— 前端是零构建的，Node 只在跑前端测试和类型检查时才需要

### 1. 安装

```bash
cd ai-finance-tool/backend
python -m venv .venv

# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
```

### 2. 配置

```bash
# Windows
copy .env.example .env
# Linux / macOS
cp .env.example .env
```

**首次运行务必改这两项**，否则会看到示例数据：

```ini
DATA_PROVIDER_CHAIN=eastmoney    # 去掉末尾的 sample
ALLOW_SAMPLE_DATA=false          # 关闭示例数据兜底
```

### 3. 启动

**Windows：一键脚本**

```bat
start.bat              :: 同时启动 public(8848) + admin(8849)
start.bat status       :: 只检测状态，不改动任何东西
start.bat restart      :: 先停再启
stop.bat               :: 停止两个实例
```

**Linux / macOS：一键脚本**（首次需赋执行位）

```bash
chmod +x start.sh stop.sh restart.sh status.sh scripts/*.sh

./start.sh              # 同时启动两个实例
./status.sh             # 只检测，不改动
./restart.sh            # 先停再启
./stop.sh               # 停止两个实例
./start.sh --instance public          # 只启普通用户实例
./start.sh --no-install --wait 90     # 禁止自动建 venv / 延长健康检查等待
```

**手动启动（便于调试，两个平台通用）**

```bash
# 终端 1 —— 公共实例
ACCESS_MODE=public .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8848

# 终端 2 —— 管理实例
ACCESS_MODE=admin .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8849
```

> Windows 下把 `ACCESS_MODE=public` 换成 `set ACCESS_MODE=public`，解释器路径换成 `.venv\Scripts\python.exe`。

### 4. 访问

| 地址 | 说明 |
| --- | --- |
| <http://127.0.0.1:8848/> | 普通用户页面（只读） |
| <http://127.0.0.1:8849/> | 管理后台（默认账号 `admin`，初始密码 `Admin@123456`；可用 `.env` 的 `ADMIN_INITIAL_PASSWORD` 覆盖） |
| <http://127.0.0.1:8848/docs> | FastAPI 自动生成的接口文档 |

> 首次启动会自动建库、按顺序应用 `migrations/*.sql`，无需手工执行。
> 数据库默认落在 `backend/data/affin.db`（SQLite + WAL）。

---

## Linux 部署与守护

### 一键部署与一键更新

首次部署用 `deploy.sh`，之后日常升级用 `update.sh`。两者都面向 Linux 服务器，Debian / Ubuntu / CentOS / Rocky 均可。

```bash
# 首次部署：clone → 建 venv → 装依赖 → 生成 .env → 装 systemd → 健康检查
sudo ./deploy.sh                          # 默认 /opt/ai-finance-tool，绑定 0.0.0.0:8848
sudo ./deploy.sh --port 9000 --bind 127.0.0.1

# 日常更新：备份 → 硬同步 → 依赖有变化才重装 → 重启 → 健康检查（失败自动回滚）
sudo ./update.sh
sudo ./update.sh --check                  # 只看落后几个提交，什么都不改
```

| 场景 | 做法 |
| --- | --- |
| 目标目录已是 git 仓库 | `deploy.sh` 会拒绝并提示改用 `update.sh` |
| 已用 rsync/scp 传好源码 | `./deploy.sh --local /path/to/source` 原地补环境 |
| 国内直连 GitHub 超时 | `--repo <镜像地址>`；或先传源码再 `--local`（`deploy.sh` 自带 3 次重试） |
| 没有 systemd / 无 root | `--no-systemd`，改用仓库自带 `start.sh` 后台启动 |

`deploy.sh` 首次运行会从 `.env.example` 生成 `backend/.env`，写入监听地址并生成随机 `AUTH_SECRET_KEY`；管理员账号不预置，打开 8849 走初始化引导。

`update.sh` 的行为：

- 备份到部署目录的上一级 `backup/`，保留最近 5 份（`affin-*.db` / `env-*.bak` / `commit-*.txt`）；数据库走 SQLite 在线备份 API，不停服务。单份大小约等于库文件（当前全量数据约 300 MB），磁盘紧张时自行调小保留份数。
- 本地已跟踪文件有改动时自动 `git stash`（消息带时间戳），`--force` 则直接丢弃。
- `backend/requirements.txt` 没变就跳过 `pip install`。
- 健康检查连续失败（约 60 秒）自动 `reset --hard` 回更新前的提交并重启，退出码 4。

> 迁移脚本只增不删，回滚代码不会回滚表结构。

### 生产部署用 systemd（推荐）

```bash
sudo ./scripts/install-systemd.sh              # 系统级：开机自启 + 立即启动
sudo ./scripts/install-systemd.sh --no-start   # 只装不启
./scripts/install-systemd.sh --user            # 用户级（无需 root）
./scripts/install-systemd.sh --dry-run         # 只打印将生成的单元，不落盘
```

安装脚本会把 `deploy/systemd/*.service` 模板里的路径占位符替换成本机实际路径，
再 `systemctl daemon-reload` + `enable --now`。生成的服务：

| 单元 | 端口 | 说明 |
| --- | --- | --- |
| `affin-public.service` | 8848 | 普通用户只读页 |
| `affin-admin.service` | 8849 | 管理后台 + 备份调度器 |

```bash
systemctl status affin-public affin-admin
sudo systemctl restart affin-public affin-admin
journalctl -u affin-public -f
```

### 公网只放行 8848，8849 留在回环

默认两个实例都绑 `127.0.0.1`。要让普通用户页可公网访问，只给 public 加一个 drop-in，
把绑定地址改成 `0.0.0.0`，**不要**给 admin 加同样的配置：

```bash
sudo mkdir -p /etc/systemd/system/affin-public.service.d
printf '[Service]\nEnvironment=AFFIN_HOST=0.0.0.0\n' \
  | sudo tee /etc/systemd/system/affin-public.service.d/bind.conf
sudo systemctl daemon-reload && sudo systemctl restart affin-public
ss -lntp | grep -E ':8848|:8849'   # 期望：8848=0.0.0.0，8849=127.0.0.1
```

云服务器还要在**安全组**只放行 8848（SSH 端口按实际放行）。管理后台通过 SSH 隧道访问，
注意把端口换成你自己服务器的 SSH 端口（不是所有机器都用 22，例如百度云/腾讯云常改）：

```bash
ssh -p 12200 -L 8849:127.0.0.1:8849 root@<服务器IP>   # -p 换成实际 SSH 端口
# 保持该终端不关，然后浏览器打开 http://127.0.0.1:8849/
```

关键配置：`Restart=always` + `RestartSec=3`（崩溃自动拉起）、`KillSignal=SIGTERM`
（走 uvicorn 优雅关闭）、`StartLimitBurst=10/120s`（崩溃循环保护）、
`KillMode=mixed`（避免子进程收不到信号拖到超时）。

> **装成 systemd 服务后不要再用 `./stop.sh`**：手动 kill 会被 `Restart=always`
> 立刻拉回来，两边会打架。此时请用 `systemctl`。
> 管理后台的「服务启停」按钮会自动识别 systemd 环境（检测 `INVOCATION_ID`），
> 改走 `systemctl restart`，不会走错路径。

### 没有 systemd 时用内置看护

```bash
./scripts/daemon.sh start  --instance public
./scripts/daemon.sh status --instance public
./scripts/daemon.sh stop   --instance public
```

守护进程会：前台拉起 `serve.sh`（`exec uvicorn`）、异常退出后重启（3s→6s→12s→30s 退避，
稳定 60 秒后重置）、收到 SIGTERM 时先停子进程再退出。
日志写到 `logs/daemon-<instance>.log`（服务自身输出也在这个文件里）。

### 脚本一览

| 脚本 | 作用 |
| --- | --- |
| `start.sh` / `stop.sh` / `restart.sh` / `status.sh` | 顶层入口，与 `.bat` 对称，默认操作两个实例 |
| `scripts/start-service.sh` | 单实例启动，含四态判定（见下） |
| `scripts/stop-service.sh` | 单实例停止，动手前复核进程身份 |
| `scripts/serve.sh` | 前台 `exec uvicorn`，供 systemd / daemon 调用 |
| `scripts/daemon.sh` | 无 systemd 环境的看护循环 |
| `scripts/install-systemd.sh` | 生成并安装 systemd 单元 |
| `scripts/service-common.sh` | 公共库：路径 / 配置 / 进程 / 端口 / 健康 / PID / Python 探测 |

### 启动时的四态判定（两个平台一致）

```
端口空闲、无本服务进程            -> 正常启动
端口被本服务占用 + 健康检查通过    -> 已在运行：不重复启动、不结束任何进程（幂等）
端口被本服务占用 + 健康检查失败    -> 僵死实例：结束它后重新启动
端口被「非本服务」进程占用         -> 拒绝启动，一个进程都不碰（退出码 2）
```

「本服务」的判定不靠进程名，而是要求命令行**同时**命中 `uvicorn` 与 `app.main`：
单看端口会把别人的程序误判成服务，单看进程名会把任意 Python 进程当成服务。


---

## 配置说明

配置全部走 `backend/.env`，改完需重启进程。管理后台的「数据库连接」面板保存时也会写回这个文件。

### 数据库

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `DB_BACKEND` | `sqlite` | `sqlite` / `mysql` / `postgresql` |
| `DB_HOST` | 空 | 服务端数据库地址 |
| `DB_PORT` | 空 | 留空用协议默认（MySQL 3306 / PG 5432） |
| `DB_NAME` | 空 | 库名，需事先手工创建 |
| `DB_USER` | 空 | 账号 |
| `DB_PASSWORD` | 空 | 密码；含 `#` 空格等字符时用双引号包裹 |
| `DATABASE_URL` | `sqlite:///./data/affin.db` | 仅 `DB_BACKEND=sqlite` 时生效 |

切到 MySQL / PostgreSQL 后，首次启动会自动建表。**注意：历史缓存不跨库迁移**，等于从空库开始重新回源取数。

### 数据源

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `DATA_PROVIDER_CHAIN` | `eastmoney,sample` | 按顺序回退；可选 `gfskills`（广发官方，需 Key）/ `eastmoney` / `sample` |
| `GF_SKILLS_APIKEY` | 空 | 广发证券 Skills API Key，留空自动跳过该源 |
| `ALLOW_SAMPLE_DATA` | `true` | **生产建议 `false`**；为 `true` 时示例数据会带 `isSample` 标记 |
| `HTTP_TIMEOUT_SECONDS` | `12` | 上游超时 |
| `HTTP_MAX_RETRIES` | `2` | 重试次数 |

### 访问控制

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `ACCESS_MODE` | `public` | `public` = 只读页，`admin` = 管理后台；由启动脚本按实例注入 |
| `AUTH_SECRET_KEY` | `dev-only-change-me` | **必须改**；派生出账号令牌与密钥加密密钥。启动守卫会拒绝弱值与不足 32 位的值 |
| `ADMIN_USERNAME` | `admin` | 初始管理员账号 |
| `ADMIN_INITIAL_PASSWORD` | `Admin@123456` | 仅 `AUTO_CREATE_ADMIN=true` 时使用；沿用默认值会被启动守卫拒绝 |
| `ALLOW_INSECURE_SECRET` | `false` | 仅本地开发可设 `true`，放行弱密钥；生产不要开 |
| `SEARCH_HISTORY_LIMIT` | `24` | 匿名搜索历史保留条数（前端按 3 行 × 8 列展示） |

> `.env.example` 里 `SEARCH_HISTORY_LIMIT` 仍写着 `20`，是模板未跟上默认值变更。以代码默认 `24` 为准，或自行在 `.env` 中显式指定。

**密钥守卫**：仓库公开后默认密钥与默认口令等于明文，而 `AUTH_SECRET_KEY` 同时用于签发管理员令牌、加密已存的 AI 厂商密钥与备份远端密码。因此应用启动时会校验：命中公开弱值或长度不足 32 位直接拒绝启动；`AUTO_CREATE_ADMIN=true` 且仍用默认口令同样拒绝。`deploy.sh` 新建 `.env` 时会自动生成 64 位随机密钥；`update.sh` 会在改动前检查，发现弱密钥就中止并给出生成命令（不自动轮换——换密钥会让已签发的令牌与加密的厂商密钥失效）。

### AI 厂商

不写在 `.env` 里。管理员在 8849「模型配置」维护，密钥加密入库，界面只回显末四位。

---

## 项目结构

```
ai-finance-tool/
├── backend/
│   ├── app/
│   │   ├── controller/         # 路由：stocks / funds / access / vip / ai / db / backup / service
│   │   ├── service/            # 业务编排：chart / finance / dividend / peer / fund / dca / backup ...
│   │   ├── datasource/         # 上游适配：eastmoney / gfskills / tencent / fund / index / rate ...
│   │   ├── repository/         # 数据访问
│   │   ├── domain/models.py    # ORM 模型（29 张表，连同迁移表全库 30 张）
│   │   ├── dto/                # 出入参模型
│   │   ├── util/               # secretbox 加密 / transfer 传输 / envfile 读写
│   │   ├── db/session.py       # 引擎与连接池（按 DB_BACKEND 分支）
│   │   ├── config.py           # Settings（Pydantic）
│   │   └── main.py             # 应用装配、静态资源、迁移触发
│   ├── migrations/
│   │   ├── 0xx_*.sql           # 按序迁移脚本（SQLite 为权威源）
│   │   ├── dialect.py          # 方言转译：MySQL / PostgreSQL
│   │   └── migrate.py          # 执行器与版本记录
│   ├── tests/unit | integration
│   └── requirements.txt
├── frontend/
│   ├── index.html              # 用户页（股票 / 基金 / AI 抽屉）
│   ├── admin.html              # 管理后台
│   ├── assets/                 # 视图层 JS（按模块分目录，纯 ES Module）
│   ├── tests/                  # node:test 单测
│   ├── jsconfig.json           # tsc 严格类型检查配置
│   └── package.json            # 无运行时依赖，仅测试脚本
├── docs/screenshots/           # 文档截图
├── deploy/systemd/             # systemd 单元模板（affin-public / affin-admin）
├── scripts/                    # 跨平台启停与守护脚本
│   ├── *.ps1                   # Windows：启动 / 停止 / 计划任务重启
│   ├── *.sh                    # Linux：启动 / 停止 / 前台运行 / 看护 / 安装服务
│   └── check-secrets.py        # 提交前密钥扫描
├── start.bat / stop.bat / restart.bat   # Windows 入口
├── start.sh / stop.sh / restart.sh / status.sh   # Linux / macOS 入口
├── DELIVERY.md                 # 交付记录：每轮改动的根因与验证数据
├── PITFALLS.md                 # 踩坑清单
└── LICENSE                     # GPL-3.0
```

---

## 数据口径与合规

| 指标 | 口径 | 说明 |
| --- | --- | --- |
| PE | TTM | 滚动 12 个月净利润，亏损时可能为负，界面上负值不参与分位 |
| PB | MRQ | 最近一期净资产 |
| 估值带 | P75 / P50 / P25 | 当前区间内该指标的历史分位线；P75 为高估参考、P25 为低估参考 |
| 分位 | 区间内排名百分位 | 只说明「相对自己过去的位置」，不代表未来涨跌 |
| 股息率 | 近 12 个月现金分红 / 当前价 | 分红方案明细可查 |
| 股债利差 | 股息率 − 10 年期国债收益率 | 国债收益率取东方财富数据中心（口径与中债国债核对一致） |
| 基金净值分位 | P80 / P50 / P20 | 与股票不同，基金用 80/50/20（基金无 PE/PB 概念） |
| 同业基准 | 申万二级行业中位数 | 剔除 PE/PB ≤ 0 与 B 股；`BOARD_RANK` 4 级以上为地区/概念，不作同业基准 |
| 大盘指数 | 快照 + 当日分时 + 日/周/月 K | 分时一个交易日约 241 点（09:30–15:00）；周/月线取上游原生周期或由日线按自然周/月聚合（开取首日、高低取极值、收取末日、量求和）；成交量折算为**亿手**、成交额**亿元**；三家数据源轮询分摊，成交量统一为手 |
| 量能序列 | 沪深两市逐日成交量 / 成交额 | 沪市取上证指数、深市取**深证综指**（覆盖全市场，不是成分股）；两市缺一侧的日期直接不出点，不拿半天数据冒充全天；`daily_ohlcv` 落库，按“缺哪年补哪年”增量更新 |
| 板块估值 | 平均（算术）/ 加权（整体法） | 分类与指数沿用同花顺 90 个行业（`bk_881xxx`）；估值取东财全市场个股估值，按申万二级板块名归组。平均值为正样本均值；整体法为 Σ总市值 / Σ(总市值 / PE)，亏损股**整体剔除**，不只从分子剔除 |

数据来源：

- **行情 / 估值 / 财报 / 分红 / 国债收益率**：东方财富公开接口（`push2his`、`datacenter`、F10）
- **大盘指数**：东方财富 / 腾讯 / 新浪三家公开行情接口轮询分摊，单源报错自动切换并按指数退避冷却（429 长冷却），失败原因与真实来源写入 `meta.warnings` / `meta.source`；全部上游不可用时展示近期缓存并明示取数时间
- **量能序列**：同花顺历史日线（按年取，含成交量与成交额）；东财/腾讯作为补充与备份
- **板块**：行业分类与指数取自同花顺行业（`q.10jqka.com.cn` / `d.10jqka.com.cn`）；成分口径的估值取东财数据中心全市场估值明细（`RPT_VALUEANALYSIS_DET`），按 `BOARD_NAME` 归组
- **基金净值 / 档案**：天天基金（`fund.eastmoney.com`）
- **指数基准**：沪深 300 / 中证 500 / 创业板指，走东方财富日线接口
- **可选**：广发证券 GF Skills 官方接口（需 API Key）

所有接口响应带 `meta.source` / `meta.sources`（各字段来源）、`meta.dataDate`（最新交易日）、`meta.isSample`；命中本地缓存时 `meta.fromCache = true`，界面右上角显示「缓存 命中」并给出数据日期。

---

## 开发与测试

### 后端

```bash
cd backend
.venv\Scripts\python -m pytest              # 全量
.venv\Scripts\python -m pytest -n auto       # 并行（pytest-xdist）
.venv\Scripts\python -m pytest tests/unit    # 只跑单测
```

当前规模：**681 项通过**，1 项按日期条件跳过（周末无当日快照）。

### 前端

```bash
cd frontend
npm test          # node:test
npm run typecheck # tsc --checkJs 严格模式，需 0 error
npm run check     # 两者一起跑，提交前用它
```

当前规模：**281 项通过**，`tsc` 严格检查 **0 error**。

> 类型检查是项目的硬门槛：不允许用 `@ts-nocheck` 或放宽 `checkJs` 绕过，新增 JS 模块必须补 JSDoc 注解；纯类型文件（`assets/*/types.js`）末尾要有 `export {}` 才会被当作模块。
>
> **提交前请跑 `npm run check`**（= `tsc -p jsconfig.json && node --test`），不要只跑 `npm test`：运行时测试覆盖不到类型层，而 `package.json` 里没有 typescript 依赖，新机器若没装全局 `tsc`，`typecheck` 会被静默跳过。
>
> 典型坑见 `PITFALLS.md` 第 23 条：JSDoc 注解与声明之间若插入别的注释块，TypeScript 会**静默忽略**该注解，`state` 退回 `never` 推断，一次冒出十几条看似莫名其妙的错误。`tests/type-annotations.test.js` 已加守卫，不装 TypeScript 也能拦住这类退化。

### 接口约定

所有响应统一信封：

```json
{
  "code": "OK",
  "message": "success",
  "data": { "meta": { }, "points": [ ] },
  "requestId": "a1b2c3d4"
}
```

`meta`、`points` 在 `data` 里面，不在顶层。错误码与 HTTP 状态码分开：`INVALID_PARAM`（400）、`UNAUTHORIZED`（401）、`FORBIDDEN`（403）、`STOCK_NOT_FOUND` / `NO_DATA`（404）、`RATE_LIMITED`（429）、`DATA_SOURCE_UNAVAILABLE`（503）。

### 日志与排查

- `logs/` 下按实例分文件：`backend.out.log` / `backend.err.log`（公共实例）、`admin.out.log` / `admin.err.log`（管理实例）。
- 回源是否走到低优先级源，看 `回源取数完成 provider=... rows=...` 与 `meta.sources`，不要只看失败日志——成功的候选不打日志。

---

## 已知限制

1. **上游是公开接口**，可能被限流或路径级拦截（东财 kline 曾出现握手正常、同域其它接口 200、唯独该路径被丢的情况）。这类问题属上游波动，应用会返回 503 而不是编造数据。
2. **财报数据按季更新**，最新一期通常滞后 1–3 个月；页面标注报告期，不做「预估」。
3. **同业对比仅支持 A 股**，行业基准依赖申万分类，港股 / 美股不提供该视图。
4. **备份的远端传输**（FTP / SFTP / TFTP / SMB）只做过协议级单测，未对真实远端服务器冒烟；首次接入请用面板上的「测试目标」确认。TFTP 固定 512 字节块，大包较慢。
5. **切换数据库等于从空库开始**，历史缓存不迁移，需要重新回源。
6. **AI 功能需要自备厂商 Key**，工具不内置任何免费额度；VIP 账号与配额由管理员分配。
7. **本工具不提供交易接口**，不接券商、不下单、不托管资金。

---

## 免责声明

本工具输出的全部数据与图表仅供参考，**不构成任何投资建议**。行情数据可能延迟、缺失或存在偏差，请以交易所、基金公司及券商官方披露为准。

投资有风险，决策需谨慎。

---

## 开源协议

本项目以 **GPL-3.0** 协议完全开源，详见 [LICENSE](LICENSE)。

Copyright (C) 2026 lfdfxl
