<p align="center">
  <img src="https://raw.githubusercontent.com/zhaomaota97/focus-infra/main/docs/assets/banner-focus-llm.png" alt="focus-llm" width="100%" />
</p>

# focus-llm · 统一 LLM 网关 + 积分计费

<p align="center">
  <b>全生态一个出口：验 key → 转发 → 按用户扣积分</b><br/>
  <sub>Python 3.12 · FastAPI · OpenAI 兼容 · PostgreSQL 账本 · 峰谷四维定价</sub>
</p>

<p align="center">
  <a href="https://github.com/zhaomaota97/focus-llm/actions/workflows/deploy.yml"><img alt="ci" src="https://github.com/zhaomaota97/focus-llm/actions/workflows/deploy.yml/badge.svg?branch=main" /></a>
  <a href="https://github.com/zhaomaota97/focus-llm/commits/main"><img alt="last commit" src="https://img.shields.io/github/last-commit/zhaomaota97/focus-llm?color=3da639" /></a>
  <img alt="stack" src="https://img.shields.io/badge/stack-FastAPI-1f3a5f" />
  <img alt="license" src="https://img.shields.io/badge/license-MIT-3da639" />
  <img alt="deploy" src="https://img.shields.io/badge/deploy-ACR%20%2B%20Traefik-2496ed" />
  <a href="https://github.com/zhaomaota97/focus-infra/blob/main/docs/ECOSYSTEM.md"><img alt="ecosystem" src="https://img.shields.io/badge/eco-Focus%20Suite-6f42c1" /></a>
  <a href="https://github.com/zhaomaota97/focus-llm/stargazers"><img alt="stars" src="https://img.shields.io/github/stars/zhaomaota97/focus-llm?style=social" /></a>
</p>

> **本仓库是 [Focus 生态](https://github.com/zhaomaota97/focus-infra/blob/main/docs/ECOSYSTEM.md) 的一部分**：
> 统一账号（focus-auth）· 统一部署（focus-infra）· 统一分发（OSS + CDN）· 统一 AI 能力（focus-llm）。
>
> 📚 生态总览 → [ECOSYSTEM.md](https://github.com/zhaomaota97/focus-infra/blob/main/docs/ECOSYSTEM.md)

> **文档约定**：上游 key、网关 key、数据库口令、域名均为占位符，真实值只在服务器
> `/srv/stack/focus-llm/.env`（600）。仓库里只有 `.env.example`。

---

## ✨ 特性

- **OpenAI 兼容 + 薄透传**：`/v1/chat/completions`、`/v1/models`，任何 OpenAI SDK 改 `base_url` 即用；
  不实现协议语义，只做「验 key → 换上游 key → 转发 → 扒 usage → 结算」，上游新增字段（工具调用、多模态）自动跟随。
- **按用户计积分**：计费主体是 Logto 的 `user_id`，**跨项目共享一个积分池**，纯内部记账。
- **峰谷 × 缓存四维定价**：缓存命中输入 / 未命中输入 / 输出 / 是否峰时（峰时 ×2）。
- **调用前冻结、调用后结算**：按 `max_tokens` 估算冻结，结算时按实际用量扣款并退回差额；余额不足直接 **402，不打上游**。
- **流式也能量**：强制 `stream_options.include_usage=true`，从 SSE 尾部扒 usage 计费；
  上游异常中断时按冻结估算收费，避免白嫖。
- **没有控制台**：配置全靠环境变量，管理全靠 `scripts/manage.py`（8 个子命令）。
- **对账可查 + 故障不吞钱**：`llm.usage` 明细 + `llm.ledger` 流水（只增不改、`request_id` 幂等）；
  结算异常会回滚并释放冻结，另提供 `reset-frozen` 清理泄漏冻结。

## 🧭 生态位

整套系统长这样（本仓库用 **粗体** 标出）：

```mermaid
flowchart LR
    C["caixin-web / recall-api<br/>voucherledger / App"] --> T["Traefik<br/>focus-infra"]
    T --> L["<b>focus-llm</b><br/>OpenAI 兼容网关"]
    T --> A["focus-auth<br/>统一账号"]
    T --> U["focus-updates<br/>OTA"]
    L -- "验 key / 冻结 / 转发" --> D[("focus-db<br/>llm schema")]
    L -- "Bearer 上游 key" --> UP["DeepSeek 官方 API"]
    A -. "JWT 里的 user_id = 计费主体" .-> L
```

| 仓库 | 职责 | 与本仓库的关系 |
|---|---|---|
| [focus-auth](https://github.com/zhaomaota97/focus-auth) | 统一账号（Logto + 短信桥） | **计费主体来源**：`X-Focus-User` 里放的就是 Logto 的 `user_id`（由业务后端注入） |
| [focus-db](https://github.com/zhaomaota97/focus-db) | 共享 PostgreSQL | **本仓库写入它的 `llm` 库**：`llm.account / ledger / usage / api_key / price` |
| [focus-infra](https://github.com/zhaomaota97/focus-infra) | Traefik 边缘 + 可复用部署流水线 | 本仓库由它的流水线（`type: docker`、`data_network: true`）部署到 `llm.example.com` |
| [focus-updates](https://github.com/zhaomaota97/focus-updates) | 自建 OTA 更新服务 | 无直接依赖：OTA 与 AI 能力互不相关 |
| [focus-llm](https://github.com/zhaomaota97/focus-llm) | 统一 LLM 网关 + 积分计费 | **本仓库**：对外只暴露 `chat-fast` 等内部别名 |
| [caixin-app](https://github.com/zhaomaota97/caixin-app) | 看财新 App 阅读器 | 通过 `/v1/chat/completions` 调用 AI 能力（走自己的后端） |
| [caixin-web](https://github.com/zhaomaota97/caixin-web) | 看财新 Web 阅读器 + API | **主要调用方**：后端持项目 key，注入用户身份后转发 |
| [recall-api](https://github.com/zhaomaota97/recall-api) | Recall 后端 | **调用方**：同一个网关 key 体系，按用户计费 |
| [recall-web](https://github.com/zhaomaota97/recall-web) | Recall 网页端 | 间接：AI 请求经 recall-api 转发 |
| [recall-app](https://github.com/zhaomaota97/recall-app) | Recall App | 间接：同上 |
| [voucherledger](https://github.com/zhaomaota97/voucherledger) | 账账包（代账工作台） | **调用方**：凭证相关的 AI 辅助 |
| [focus-website](https://github.com/zhaomaota97/focus-website) | 官网 / 导航 / 下载页 | 无直接依赖 |

> 完整架构图、四条主线（账号 / 部署 / 分发 / AI）见 [ECOSYSTEM.md](https://github.com/zhaomaota97/focus-infra/blob/main/docs/ECOSYSTEM.md)。

## 🏗 架构

```mermaid
flowchart TB
    subgraph Client["调用方（业务后端，不是浏览器）"]
        APP["caixin-web API / recall-api<br/>Authorization: Bearer sk-focus-xxx<br/>X-Focus-User: &lt;logto user_id&gt;"]
    end

    subgraph GW["focus-llm（FastAPI，单进程，mem 256m）"]
        AUTH["_auth()<br/>sha256(key) 查 llm.api_key"]
        PREP["_prepare()<br/>别名映射 / 强制 include_usage"]
        BILL1["_estimate_max_cny()<br/>_freeze() 原子冻结"]
        RELAY["httpx 转发<br/>accept-encoding: identity"]
        BILL2["_tokens() → _cost_cny()<br/>_settle() / _release()"]
    end

    subgraph Store["focus-db / llm schema"]
        ACC[("account<br/>balance · frozen")]
        LED[("ledger<br/>只增不改")]
        USE[("usage<br/>明细对账")]
        PRC[("price<br/>USD/token")]
    end

    UP["DeepSeek<br/>api.deepseek.com"]

    APP --> AUTH --> PREP --> BILL1 --> RELAY --> UP
    RELAY -- "usage" --> BILL2
    AUTH --> ACC
    BILL1 --> ACC
    BILL2 --> USE
    BILL2 --> LED
    BILL2 --> ACC
```

## 🔄 一次请求的生命周期

```mermaid
sequenceDiagram
    autonumber
    participant B as 业务后端
    participant G as focus-llm
    participant DB as PostgreSQL(llm)
    participant U as DeepSeek

    B->>G: POST /v1/chat/completions（Bearer 项目 key）
    G->>DB: select * from llm.api_key where key_hash=sha256(key)
    alt key 无效
        G-->>B: 401 {"detail":"无效的 API key"}
    end
    G->>G: 别名映射 model=chat-fast→deepseek-flash；stream 则强制 include_usage
    G->>DB: upsert account → 估算冻结（balance-frozen >= 估算额）
    alt 余额不足
        G-->>B: 402 {"detail":"积分不足，请联系管理员充值"}
    end
    G->>U: POST /chat/completions（替成上游 key）
    U-->>G: JSON usage 或 SSE 流
    G->>DB: insert usage → insert ledger(consume) → balance-=cost, frozen-=estimate
    G-->>B: 原样响应 + x-focus-request-id / x-focus-cost
```

## 💰 四维定价

价格写在 `main.py` 的 `PRICE_USD_PER_MTOK`（DeepSeek 官方价目，USD / 1M tokens），
启动时除以 `1_000_000` 写入 `llm.price`（单位变成 USD / token）：

| 维度 | deepseek-flash | 说明 |
|---|---|---|
| 缓存命中输入 | `0.003` USD / 1M | 命中前缀缓存的部分，便宜 50 倍 |
| 未命中输入 | `0.15` USD / 1M | 正常输入价 |
| 输出 | `0.6` USD / 1M | completion tokens |
| 峰时倍率 | `×2` | 谷时 ×1 |

计算（`_cost_cny`）：

```text
usd = (hit×0.003 + miss×0.15 + out×0.6) / 1e6 × (峰时 ? 2 : 1)；cny = usd × USD_CNY（7.2），保留 8 位
```

**峰时窗口**（`PEAK_HOURS_UTC`，周一至周五）：UTC `[01,04)` 与 `[06,10)`，
即北京时间 `09:00–12:00`、`14:00–18:00`。周六周日全天谷时；
中国法定假日可用 `CN_HOLIDAYS=2026-01-01,2026-02-17,...`（UTC 日期）覆盖为全天谷时。

`_tokens()` 的兜底很关键：上游若没给 `prompt_cache_hit_tokens` / `prompt_cache_miss_tokens`，
**全部按未命中计价**（高估成本，绝不漏收）。

## 🪙 积分与元的换算

账本里一律存「元」，`numeric(14,8)`；对外展示用「积分」：

| 概念 | 值 | 说明 |
|---|---|---|
| 1 积分 | `CREDIT_UNIT_CNY` = `0.01` 元，100 积分 = 1 元 | 新用户 `INITIAL_CREDITS` = 1000 积分 = 10 元，首次出现时自动建户 |
| 余额 | `llm.account.balance`（元） | 可用 = `balance - frozen` |
| 冻结 | `llm.account.frozen`（元） | 请求进行中的预扣，结算时释放 |

举例：一次调用 100k 未命中输入 + 20k 输出，谷时 →
`(100000×0.15 + 20000×0.6)/1e6 = 0.027 USD → ×7.2 = 0.1944 元 = 19.44 积分`。

## 🧩 模型别名

| 别名 | 实际模型 | 说明 |
|---|---|---|
| `chat-fast` | `deepseek-flash` | 默认（不传 `model` 时也用它） |
| `chat` | `deepseek-flash` | 兼容写法 |
| `deepseek-flash` | `deepseek-flash` | 直接写厂商名 |

项目代码里**永远写别名**；换厂商/换型号只改网关的 `MODEL_ALIASES`，调用方无感。
未知别名直接 400 `不支持的模型：<name>`。

## 🔐 鉴权与身份

| 头 | 谁提供 | 作用 |
|---|---|---|
| `Authorization: Bearer sk-focus-...` | 业务后端 | 项目虚拟 key，库里只存 `sha256` |
| `X-Focus-User: <logto user_id>` | **业务后端**（前端拿不到） | 计费主体；缺省时按 `<project>:anon` 记账 |
| `X-Request-Id` | 可选 | 幂等键；缺省由网关生成 `req_<uuid>` |

- key 生成：`manage.py key-new` 打印一次明文（`sk-focus-` + 32 字节 urlsafe token），库里只留 hash；
  `models`/`daily_limit` 字段已建表，但当前请求路径只强制 `active` 与余额。
- 无数据库时（首次联调）：用 `API_KEYS=k1,k2` 环境变量放行，project 记为 `bootstrap`。

## 🗃 账本结构（`llm` schema）

`schema.sql` 在服务启动时幂等执行（`create ... if not exists`）：

| 表 | 主键 | 作用 |
|---|---|---|
| `llm.api_key` | `key_hash` | 项目虚拟 key（sha256）、`active`、`models[]`、`daily_limit` |
| `llm.account` | `user_id` | `balance` / `frozen` / `daily_cap`，计费主体是 Logto 用户 |
| `llm.ledger` | `id` + `unique(request_id, kind)` | 资金流水，只增不改：`grant` / `adjust` / `consume` |
| `llm.usage` | `request_id` | 用量明细：token 数、命中数、`is_peak`、`cost`、`latency_ms`、`status` |
| `llm.price` | `(vendor, vendor_model, effective_from)` | 价目快照，USD/token + `peak_multiplier` |

## 🛠 管理脚本

没有控制台，全部操作走 `scripts/manage.py`（需要 `DATABASE_URL` 指向 `llm` 库）：

| 子命令 | 作用 | 示例 |
|---|---|---|
| `key-new` | 新建项目 key（**只显示一次**） | `manage.py key-new --project caixin-web --label 生产` |
| `key-list` | 列出 key（hash 前缀 / 项目 / 状态） | `manage.py key-list` |
| `key-revoke` | 按 hash 前缀停用 | `manage.py key-revoke --key-hash 3f2a1b` |
| `grant` | 充/扣积分（记 `grant` 或 `adjust`） | `manage.py grant --user <user_id> --credits 5000 --note 初始额度` |
| `balance` | 查余额、冻结、日上限 | `manage.py balance --user <user_id>` |
| `usage` | 按用户查用量（按模型聚合） | `manage.py usage --user <user_id> --since 2026-12-01` |
| `report` | 按项目汇总 | `manage.py report --since 2026-12-01` |
| `reset-frozen` | 清理泄漏的冻结额度 | `manage.py reset-frozen --user <user_id>` |

```bash
# 服务器上（.env 已含 DATABASE_URL）
cd /srv/stack/focus-llm
python scripts/manage.py key-new  --project caixin-web --label 生产
python scripts/manage.py grant    --user <logto_user_id> --credits 5000
python scripts/manage.py balance  --user <logto_user_id>
python scripts/manage.py report   --since 2026-12-01
```

`grant` 会把积分换算成元再写账：`5000 积分 → 50.00 元`。

## 🧱 技术栈

| 层 | 选型 | 说明 |
|---|---|---|
| Web / 上游 | `fastapi` + `uvicorn[standard]`；`httpx`（`AsyncClient`，超时 300s / connect 10s） | 关掉 `/docs`、`/redoc`、`openapi.json`；流式与非流式共用 |
| 数据库 | `psycopg2-binary` + `ThreadedConnectionPool(1, 8)` | 记账是同步事务，单 worker |
| 部署 | `type: docker`、`transport: ssh`、`data_network: true` | 内存上限 256 MB、`compress: true` |

## 📁 目录结构

```text
focus-llm/
├─ main.py                 # 网关全部逻辑（约 500 行）：鉴权/冻结/转发/结算
├─ schema.sql              # llm schema 五张表（启动时幂等执行）
├─ scripts/manage.py       # 运维脚本：key / grant / balance / usage / report
├─ Dockerfile              # python:3.12-slim，uvicorn 单 worker
├─ requirements.txt        # fastapi / uvicorn / httpx / psycopg2-binary；.env.example 变量模板
└─ .github/workflows/deploy.yml
```

## 🚀 快速开始

### 1. 本地起服务（不连库也能跑）

```bash
git clone https://github.com/zhaomaota97/focus-llm.git && cd focus-llm
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

export DEEPSEEK_API_KEY='<上游 key>'
export API_KEYS='sk-focus-dev'      # 无 DATABASE_URL 时用环境变量放行
export ENFORCE_BALANCE=false
uvicorn main:app --port 8080
```

### 2. 调一次

```bash
curl -s http://127.0.0.1:8080/v1/chat/completions \
  -H 'Authorization: Bearer sk-focus-dev' \
  -H 'X-Focus-User: user_abc123' \
  -H 'Content-Type: application/json' \
  -d '{"model":"chat-fast","messages":[{"role":"user","content":"ping"}]}' | jq .usage
```

### 3. 接入真实账本

```bash
# 1) focus-db 里建 llm 库与账号（见 focus-db README 的「新增一个应用的库」）
# 2) 配 DATABASE_URL，服务启动会自动执行 schema.sql 并写入价目
export DATABASE_URL='postgresql://llm:<口令>@platform-postgres:5432/llm'
uvicorn main:app --port 8080
curl -s http://127.0.0.1:8080/health   # {"ok":true,"billing":true,"peak":false}
```

### 4. 项目侧接入（OpenAI SDK）

```python
from openai import OpenAI

client = OpenAI(
    base_url="https://llm.example.com/v1",
    api_key=os.environ["LLM_KEY"],        # 网关发的项目 key，不是官方 key
)

resp = client.chat.completions.create(
    model="chat-fast",                     # 内部别名 → deepseek-flash
    messages=[{"role": "user", "content": "..."}],
)
```

> 按用户计费时由**业务后端**注入 `X-Focus-User: <logto user_id>`；前端绝不能拿到网关 key，否则身份可伪造、额度可盗刷。

## ⚙️ 环境变量

服务器 `/srv/stack/focus-llm/.env`：

| 变量 | 必填 | 默认值 | 说明 |
|---|---|---|---|
| `DEEPSEEK_API_KEY` | ✅ | 空 | 上游官方 key，**只存服务器** |
| `DEEPSEEK_BASE_URL` | ⬜ | `https://api.deepseek.com` | OpenAI 兼容上游 |
| `DATABASE_URL` | ✅ | 空 | 指向 `focus-db` 的 `llm` 库；**不配则只打日志不记账** |
| `USD_CNY` | ⬜ | `7.2` | 汇率 |
| `CREDIT_UNIT_CNY` | ⬜ | `0.01` | 1 积分 = 多少元 |
| `INITIAL_CREDITS` | ⬜ | `1000` | 自动建户时的初始积分（=10 元） |
| `ENFORCE_BALANCE` | ⬜ | `true` | 是否强制余额检查（关掉 = 只记账不拦截） |
| `CN_HOLIDAYS` | ⬜ | 空 | 法定假日（UTC 日期，逗号分隔），当天全按谷时 |
| `API_KEYS` | ⬜ | 空 | 仅无数据库时的调试用放行 key 列表 |

## 🔌 接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | `{"ok","upstream","billing","peak"}`，`billing=false` 表示没连库 |
| GET | `/v1/models` | 列出所有别名（OpenAI `list` 格式） |
| GET | `/` | 自述信息（服务名、端点、模型） |
| POST | `/v1/chat/completions` | 主接口，支持 `stream: true` |
| — | `/docs` / `/redoc` / `/openapi.json` | **已关闭** |

响应头：非流式返回 `x-focus-request-id`、`x-focus-cost`（元）；流式返回 `x-focus-request-id`、
`cache-control: no-cache`、`x-accel-buffering: no`。上游 4xx/5xx 原样透传，且转发失败时已释放冻结。

错误码：

| 状态 | detail | 触发条件 |
|---|---|---|
| 400 | `请求体不是合法 JSON` | body 解析失败 |
| 400 | `不支持的模型：<alias>` | 别名不在 `MODEL_ALIASES` |
| 401 | `缺少 API key` / `无效的 API key` | 无 Bearer / hash 不在库或已停用 |
| 402 | `积分不足，请联系管理员充值` | 冻结失败（`balance - frozen < 估算额`） |
## 🚢 部署

```yaml
jobs:
  deploy:
    uses: zhaomaota97/focus-infra/.github/workflows/deploy-app.yml@v2
    with:
      app: focus-llm
      type: docker
      domain: llm.example.com
      port: 8080
      health_path: /health
      memory_limit: 256m
      transport: ssh
      use_env_file: true     # 上游 key 只存服务器 .env
      data_network: true     # 连 platform-postgres 记账
    secrets: inherit
```

| 点 | 说明 |
|---|---|
| `data_network: true` | 否则解析不到 `platform-postgres`，`billing` 会变 false |
| `use_env_file: true` | 上游 key / 数据库口令都在 `.env`，不进仓库 |
| 单 worker / 建表 | `Dockerfile` 固定单进程（同步事务，多 worker 放大连接数）；`paths-ignore: ['**.md']` 只改文档不部署；建表由启动时 `schema.sql` 自动完成 |

## 🧯 排障 FAQ

<details>
<summary><b><code>/health</code> 返回 <code>billing: false</code>，没有记账</b></summary>

`DATABASE_URL` 没配或连不上。启动日志会打印 `未配置 DATABASE_URL：只打日志，不记账`。
另外确认容器在 `data` 网络上（`data_network: true`），且 `focus-db` 里确实有 `llm` 库与该账号。
</details>

<details>
<summary><b>用户被 402，但账面上明明有余额</b></summary>

余额要扣掉**冻结**：`balance - frozen >= 估算额` 才放行。并发的长请求会各冻一笔，
看起来「有钱却扣不动」。查一下：

```sql
select user_id, balance, frozen, balance - frozen as available from llm.account where user_id = '<user_id>';
```

若 `frozen` 是历史泄漏值（结算异常/进程被杀），确认没有在跑的请求后执行
`manage.py reset-frozen --user <user_id>`。
</details>

<details>
<summary><b>流式请求能出字，但 <code>llm.usage</code> 里 token 全是 0</b></summary>

网关强制加 `stream_options.include_usage=true`，上游才会在最后一帧给 `usage`；不支持该参数则拿不到用量，按**冻结估算**收费并标记 `status='no_usage'`（不会白嫖，但不精确）。
</details>

<details>
<summary><b>账对不上，要按请求追一笔钱</b></summary>

`llm.usage` 是唯一对账依据：`request_id` 幂等（`on conflict do nothing`），
`llm.ledger` 同 `request_id` 只有一条 `consume`。用响应头 `x-focus-request-id`
或调用方传的 `X-Request-Id` 直接查：

```sql
select request_id, user_id, model_alias, prompt_tokens, cache_hit_tokens, completion_tokens, is_peak, cost, status
  from llm.usage where request_id = 'req_xxx';
```
</details>

## 🚧 边界与路线图

- 只有一家上游、一把 key：**没有多 key 轮询与故障降级**。
- `daily_limit` / `daily_cap` 字段已建表但请求路径**还没强制**；只透传 `chat/completions`，不支持 embeddings / 图片 / 语音。
- 按「请求」结算，不做流式实时累计；无 Web 报表与额度预警；`reset-frozen` 只能人工兜底。

## 📄 许可

本仓库代码遵循 MIT。FastAPI / httpx / psycopg2 各自遵循上游许可；
上游模型服务按 DeepSeek 的服务条款与价目使用。仓库内不含真实 key、口令与域名。

---

## 🔗 生态导航

<table>
  <tr>
    <td align="center" width="25%"><b>账号</b><br/><a href="https://github.com/zhaomaota97/focus-auth">focus-auth</a></td>
    <td align="center" width="25%"><b>数据</b><br/><a href="https://github.com/zhaomaota97/focus-db">focus-db</a></td>
    <td align="center" width="25%"><b>部署</b><br/><a href="https://github.com/zhaomaota97/focus-infra">focus-infra</a></td>
    <td align="center" width="25%"><b>OTA</b><br/><a href="https://github.com/zhaomaota97/focus-updates">focus-updates</a></td>
  </tr>
  <tr>
    <td align="center"><b>AI 网关</b><br/><a href="https://github.com/zhaomaota97/focus-llm">focus-llm</a></td>
    <td align="center"><b>阅读器 App</b><br/><a href="https://github.com/zhaomaota97/caixin-app">caixin-app</a></td>
    <td align="center"><b>阅读器 Web</b><br/><a href="https://github.com/zhaomaota97/caixin-web">caixin-web</a></td>
    <td align="center"><b>官网</b><br/><a href="https://github.com/zhaomaota97/focus-website">focus-website</a></td>
  </tr>
  <tr>
    <td align="center"><b>Recall API</b><br/><a href="https://github.com/zhaomaota97/recall-api">recall-api</a></td>
    <td align="center"><b>Recall Web</b><br/><a href="https://github.com/zhaomaota97/recall-web">recall-web</a></td>
    <td align="center"><b>Recall App</b><br/><a href="https://github.com/zhaomaota97/recall-app">recall-app</a></td>
    <td align="center"><b>账账包</b><br/><a href="https://github.com/zhaomaota97/voucherledger">voucherledger</a></td>
  </tr>
</table>

<p align="center"><sub>Focus Suite · 自托管 · 统一账号 · 统一部署</sub></p>
