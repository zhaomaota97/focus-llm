# focus-llm —— 内部统一 LLM 网关

给所有项目用的统一大模型入口。**没有控制台**，配置靠环境变量、管理靠 `scripts/manage.py`。

- 服务：<https://llm.focus.beer>
- 上游：DeepSeek 官方（OpenAI 兼容），当前只开 `deepseek-flash`
- 计费：**按用户计积分**（Logto 的 `user_id`），跨项目共享一个池；纯内部记账
- 账本：`platform-postgres` 的 `llm` schema

## 为什么是「薄透传」而不是现成网关

试过 LiteLLM / New API 这类方案后放弃，原因：

1. 它们都不表达 DeepSeek 的**峰谷 × 缓存命中**四维价（峰时是谷时 2 倍，缓存命中价只有未命中的 1/50），账根本算不准
2. 你不做对外售卖、不需要兑换码/多租户后台——那正是它们的核心价值
3. 透传不实现协议语义，上游加字段（工具调用、多模态）自动跟随

所以这里只做三件事：**验 key → 换上游 key 转发 → 扒 usage 记账**。

## 用法（项目侧）

```python
from openai import OpenAI

client = OpenAI(
    base_url="https://llm.focus.beer/v1",
    api_key=os.environ["LLM_KEY"],      # 网关发的项目虚拟 key，不是官方 key
)

resp = client.chat.completions.create(
    model="chat-fast",                   # 内部别名，指向 deepseek-flash
    messages=[{"role": "user", "content": "..."}],
)
```

需要按用户计费时，由**项目后端**注入身份头（前端拿不到）：

```
X-Focus-User: <logto user_id>
```

不带这个头时按 `<project>:anon` 记账。

## 内部别名

| 别名 | 实际模型 | 说明 |
|---|---|---|
| `chat-fast` / `chat` / `deepseek-flash` | `deepseek-flash` | 当前唯一可用 |

项目里永远写别名，换厂商只改网关的 `MODEL_ALIASES`。

## 计费规则

- 单价来自 DeepSeek 官方价目（USD/1M tokens），汇率 `USD_CNY`（默认 7.2）折算人民币
- 四个维度：**缓存命中输入 / 未命中输入 / 输出 / 是否峰时**
- 峰时 = UTC 01:00–04:00、06:00–10:00 的周一至周五（北京 9–12 点、14–18 点），其余半价
- 账本以「元」存 `numeric(14,8)`，对外展示「积分」：**1 积分 = 0.01 元**
- 调用前按 `max_tokens` **冻结**估算额，结算后释放差额；余额不足直接 402，不打上游

## 运维

```bash
# 在服务器 /srv/stack/focus-llm 下（.env 已含 DATABASE_URL）
python scripts/manage.py grant   --user zhaomaota97 --credits 5000 --note "初始额度"
python scripts/manage.py balance --user zhaomaota97
python scripts/manage.py usage   --user zhaomaota97 --since 2026-12-01
python scripts/manage.py key-new --project caixin-web --label 生产
python scripts/manage.py key-list
python scripts/manage.py report  --since 2026-12-01
```

健康检查：`GET /health` → `{"ok":true,"billing":true,"peak":false}`

## 环境变量

| 变量 | 说明 |
|---|---|
| `DEEPSEEK_API_KEY` | 官方 key（**只存服务器 .env，不进仓库**） |
| `DEEPSEEK_BASE_URL` | 默认 `https://api.deepseek.com` |
| `DATABASE_URL` | `platform-postgres` 的 llm 库；不配则只打日志不记账 |
| `USD_CNY` | 汇率，默认 7.2 |
| `CREDIT_UNIT_CNY` | 1 积分对应多少元，默认 0.01 |
| `INITIAL_CREDITS` | 新用户自动建户时的初始积分，默认 1000 |
| `ENFORCE_BALANCE` | 是否强制余额检查，默认 true |
| `CN_HOLIDAYS` | 中国法定假日（UTC 日期，逗号分隔），这些天全按谷时算 |

## 已知边界

- 目前只有一家上游、一把 key：没有多 key 轮询和故障降级（P1 补）
- 日上限（`daily_cap`）字段已建表但还没在请求路径里强制（P2 补）
- 不支持 embeddings / 图片 / 语音，只透传 chat/completions
- 流式请求会强制 `stream_options.include_usage=true`，否则拿不到用量
