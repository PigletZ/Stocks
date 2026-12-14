# Stocks · 股票复盘软件

用于个人复盘、关注验证与公共行情浏览的网页工具。数据只使用 Tushare；Vue 3 前端由 FastAPI 托管，SQLite 保存行情缓存和个人记录。

## 手机浏览

在 iPhone 上用 Safari 打开同一个站点即可。管理员底部有「概览」「自选」「策略」「台账」，「更多」里可以打开提醒中心、复盘工作台、全市场股票、财务分析、ETF 和系统管理。访客底部仅提供公开行情入口。

- 点按概览中的指数可查看近 30 个交易日的走势。全市场股票列表可以横滑查看其他列，左侧固定名称和代码，点按可进入个股 K 线与回放。
- 竖屏下，短线候选、价值候选和估值修复按股票分卡展示。点按共振或展开按钮核对依据。
- 「台账」直接进入交易台账，仍可切换到笔记、持仓和交易分析。持仓和成交截图在手机竖屏下可以展开核对。

## 持仓风险监控

「概览 → 短线异动 → 今日盘中关注池」和「台账 → 当前持仓」都能核对持仓采样、证据缺口与异常。持仓默认优先，已明确关闭的设置继续保留。采样频率取决于上游额度。风险提醒进入站内提醒中心，详细口径见[短线监测](docs/short-term.md)。

## 页面和用途

| 入口 | 用途 |
|---|---|
| 概览 | 市场统计、涨跌停、连板天梯、区间表现；管理员另可查看短线异动和游资跟踪 |
| 提醒中心 | 近期行情与全部复盘待办、持仓联动、关联源数据修订、人工反馈及收盘效果回看 |
| 策略发现 | 短线量价转强与价值观察。短线有收盘与次日开盘效果对照，价值观察有快照补跑、修复提醒及 Kimi 审阅效果回看 |
| 每周复盘 | 提醒中心内汇总新增关注、人工验证、提醒／AI 标注、逾期与下周待办，可导出 Markdown／CSV |
| 财务分析 | 单季／累计切换、同比／环比、同行缓存样本参照、三张原始报表；暂不支持银行股 |
| ETF 观察台 | 行情与方向、复权区间表现；管理员可查看固定宽基篮子及人工核对披露 |
| 复盘工作台 | 原始关注、量化条件、人工验证及手动 Kimi 审阅，原判断与 AI 意见分开保存 |
| 自选、台账 | 自选分组、手工持仓及真实交易记录。支持浏览器本地识别历史成交、持仓截图对账、差异补录、账户趋势、仓位提醒和个人交易分析 |
| 系统管理 | 数据覆盖、任务结果、源数据修订、补漏、备份与隔离恢复验证 |

旧版策略选股、选股器和回测模块已下线。新入口从短线量价转强开始，见 [策略发现](docs/strategy-discovery.md)。

## 管理员与访客

- 管理员使用服务器配置的账号密码登录，可进行记录和维护操作。
- 配置 `GUEST_ENABLED=true` 后，登录页显示“访客浏览 · 公共行情只读”，无需分享管理员账号；代码默认关闭访客入口。
- 访客开放：日概览、涨跌停及连板结构、全市场股票与缓存 K 线、ETF 行情与方向、财务分析。
- 访客不开放：提醒与周报、自选清单、持仓与台账、浏览历史、个人复盘和 AI 记录、私有跟踪范围、披露登记及系统管理。含个人范围的短线／游资页和宽基登记页也不开放。
- 后端按签名角色及接口白名单鉴权；访客不能写业务数据、同步行情、修改配置、生成审阅或调用数据源。财务对比虽用 POST，也是只读缓存计算。访客会话最长两小时，修改浏览器中的角色不能获得管理员权限。
- 公共页面只使用已有缓存，缺资料时留空或提示，访客不能发起补齐；ETF 的本浏览器观察清单也不在访客模式加载。
- 关闭开关并重启后，已有访客 token 失效。修改管理员凭据或签名密钥会使旧 token 失效。

## 数据与复盘口径

- 收入、利润和现金流可按同年累计报表拆分单季；资产负债保持期末值，缺少必要前期不估算。同行比较显示实际缓存覆盖，不提供全行业评分。
- 区间表现使用官方交易日历及端点复权因子。缺报价、缺因子、未到期和日历未知分别保留，不补零、不猜工作日；价格变化不等于实际交易收益或判断正确。
- 修订提醒只关联持仓或待验证关注，按对象／来源／数据日合并。纯元数据更新不提醒，处理状态只覆盖所见版本，后续实质修订重新提示；不自动改写原判断、触发快照或调用 AI。
- 周报按北京时间周一至周日统计实际保存／更新的记录。补录单列，重复反馈按轮次或意见项最后版本计数；历史处理版本无法还原时显示未知。支持中文 Markdown／CSV，已结束周可显式保存定稿并保留多个版本，定稿导出文件固定；实时导出重新生成，长文本标注摘录。
- 人工验证从升级起保留每次修改，关注详情可查看版本历史；升级前已覆盖的内容无法恢复，原始关注理由不随验证改写。
- 源数据可能后补或订正，历史视图不是当时已知信息的完整回放，也不是策略回测。游资名录关联、ETF 份额估算或成交异动不能判定特定机构身份。
- 分钟接口受账号额度和跨进程退避约束；低频采样不能运行连续分钟规则，修改频率不会增加数据权限。

## 环境与开发启动

现有生产后端使用 Python 3.9，前端使用 Node.js 与 npm。依赖以 `backend/requirements.txt`、`frontend/package-lock.json` 为准。

```bash
cd backend
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# 填写必需的登录配置后启动
uvicorn app.main:app --reload --port 8000
```

```bash
cd frontend
npm ci
npm run dev
```

## 配置

| 配置 | 位置／变量 | 说明 |
|---|---|---|
| 登录 | `AUTH_USERNAME`、`AUTH_PASSWORD`、`AUTH_SECRET` | 只放服务器环境或被 Git 忽略的 `backend/.env`；签名密钥至少32字符 |
| 访客 | `GUEST_ENABLED` | 默认 false，开启公共行情只读入口 |
| 数据库 | `DATABASE_URL` | 默认 `sqlite:///./stocks.db` |
| 数据源 | `/etc/kimi/stocks/base.conf` 的 `[tushare] token` 或 `TUSHARE_TOKEN` | 不返回前端，不提交 Git |
| Kimi | 同文件 `[kimi]` 的 `api_key`，可选 `base_url`／`model` | 可用 `AI_API_KEY`、`AI_BASE_URL`、`AI_MODEL` 覆盖；地址与密钥类型须对应 |
| 公网白名单 | `PUBLIC_HOST` | 公网 IP 或域名，不带协议 |
| 状态、备份 | `SYSTEM_STATE_DIR`、`BACKUP_DIR` | 空值使用后端默认目录 |

用 `python -c "import secrets; print(secrets.token_hex(32))"` 可生成签名密钥。禁止把真实服务器账号、密码、token 或配置文件提交到仓库。
Kimi 只由管理员手动调用，失败不写假成功结果；人工纠错复用需明确确认，可撤回并保留历史。

## 修改、编译和部署

流程：本地修改并提交 Git → 推送主分支 → 服务器正常拉取 → 编译、迁移及重启 → 验证页面与 API。

```bash
git pull --ff-only
cd frontend
npm ci
npm run test:unit
npm run build:safe
cd ../backend
source venv/bin/activate
python -m unittest discover -s tests -q
python scripts/backup_database.py
# 按本次升级需要执行相应迁移
python scripts/migrate_add_data_revisions.py
python scripts/migrate_add_revision_reminders.py
systemctl restart stocks
systemctl status stocks
```

服务名为小写 `stocks`。服务单元、目录和任务计划以实际服务器配置为准，不在 README 存放连接凭据。
启用访客时在服务器配置 `GUEST_ENABLED=true` 并重启；核对公共页面可读、私有接口和写操作返回403，管理员操作仍正常。

## 同步与备份

- `scripts/import_daily.py`：每日及晚间补漏，包含市场、复盘、复权因子和独立 ETF 报价端点核对。
- `scripts/sync_strategy_data.py`：个股与 K 线；沿用旧脚本名不代表恢复策略选股。
- `scripts/sync_fin_daily.py`：财报；ETF 报价也可单独执行 `scripts/sync_etf_quotes.py` 或从维护页提交。
- 短线、游资、宽基各有监控脚本和共享任务锁，打开页面不代表任务已同步成功。
- 已有每日一致性备份、7天／4周自动副本保留及每周隔离恢复演练；手工备份不自动删除。`scripts/verify_backup_restore.py` 只恢复到临时数据库，不覆盖业务库。
- 自动备份可能复用当天旧副本；部署新增结构后须创建新的手工备份并恢复验证，确认新增表和触发器已覆盖。
- 已提供加密异地备份和独立恢复演练，配置独立存储目标及接收公钥后启用。参见 [HTTPS 入口和异地备份](docs/public-entry-and-offsite.md)。

## 验证与文档

后端：`python -m unittest discover -s tests -q`；前端：`npm run test:unit`；类型检查和构建：`npm run build:safe`。模拟持仓、反馈、判断只写独立测试库，不写生产业务库。

| 文档 | 内容 |
|---|---|
| [每周复盘](docs/weekly-review.md) | 汇总、补录、历史限制和导出 |
| [访客访问](docs/guest-access.md) | 开放范围、鉴权、只读缓存和开关 |
| [统一提醒](docs/notifications.md) | 待办、分组、持仓及修订关联 |
| [效果回看](docs/outcome-review.md) | 真实交易日和反馈口径 |
| [数据修订](docs/data-revisions.md) | 源版本保留和关联提醒 |
| [财务分析](docs/financial-analysis.md) | 累计／单季、同行样本和报表 |
| [ETF](docs/etf.md) | 行情、缓存和报价补齐 |
| [宽基观察](docs/broad-funds.md) | 份额估算和人工披露 |
| [运行可靠性](docs/reliability.md) | 分钟预算、备份和恢复 |
