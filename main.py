"""focus-llm —— 内部统一 LLM 网关（透传代理 + 按用户计积分）

设计原则（与 2026-12-13 讨论定稿一致）：
1. **没有控制台**：配置走环境变量，管理走 scripts/manage.py
2. **计费主体 = 用户**（Logto 的 sub），跨项目共享一个积分池
3. **纯内部记账**：网关自己算钱、自己记账，不依赖第三方账单
4. **薄透传**：不实现协议语义，只做「验 key → 换上游 key → 转发 → 扒 usage → 结算」
   这样上游新增字段（工具调用、多模态）自动跟随，不会像自研 SDK 那样掉队

上游：DeepSeek 官方（OpenAI 兼容），当前只需要 deepseek-flash。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("focus-llm")

# ─────────────────────────── 配置 ───────────────────────────
UPSTREAM_BASE = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
UPSTREAM_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()

# 模型别名：对外只暴露内部名，项目不写厂商模型名
MODEL_ALIASES = {
    "chat-fast": "deepseek-flash",
    "chat": "deepseek-flash",
    "deepseek-flash": "deepseek-flash",
}

USD_CNY = Decimal(os.environ.get("USD_CNY", "7.2"))          # 汇率（可改）
CREDIT_UNIT = Decimal(os.environ.get("CREDIT_UNIT_CNY", "0.01"))  # 1 积分 = 0.01 元
INITIAL_CREDITS = Decimal(os.environ.get("INITIAL_CREDITS", "1000"))  # 新用户初始积分
ENFORCE_BALANCE = os.environ.get("ENFORCE_BALANCE", "true").lower() == "true"

# DeepSeek 官方价目（USD / 1M tokens，2026-12-13 核对官方 Models & Pricing）
# 峰时 = 谷时 × 2；峰时窗口见 _is_peak()
PRICE_USD_PER_MTOK = {
    "deepseek-flash": {
        "cache_hit": Decimal("0.003"),
        "cache_miss": Decimal("0.15"),
        "output": Decimal("0.6"),
        "peak_multiplier": Decimal("2"),
    }
}
PEAK_HOURS_UTC = ((1, 4), (6, 10))  # [1,4) 和 [6,10) UTC，周一至周五（不含中国法定假日）

# ─────────────────────────── 数据库 ───────────────────────────
_pool = None


def _db_ready() -> bool:
    return bool(DATABASE_URL) and _pool is not None


def _init_db() -> None:
    """建表 + 写入价目（幂等）。表结构见 schema.sql。"""
    global _pool
    if not DATABASE_URL:
        log.warning("未配置 DATABASE_URL：只打日志，不记账")
        return
    import psycopg2
    from psycopg2.pool import ThreadedConnectionPool

    _pool = ThreadedConnectionPool(1, 8, dsn=DATABASE_URL)
    schema_path = os.path.join(os.path.dirname(__file__), "schema.sql")
    with open(schema_path, encoding="utf-8") as f:
        ddl = f.read()
    with _pool.getconn() as conn:
        with conn.cursor() as cur:
            cur.execute(ddl)
            for model, p in PRICE_USD_PER_MTOK.items():
                cur.execute(
                    """
                    insert into llm.price
                      (vendor, vendor_model, cache_hit_input, cache_miss_input, output, peak_multiplier, effective_from)
                    values ('deepseek', %s, %s, %s, %s, %s, '2026-12-13T00:00:00Z')
                    on conflict do nothing
                    """,
                    (
                        model,
                        p["cache_hit"] / Decimal(1_000_000),
                        p["cache_miss"] / Decimal(1_000_000),
                        p["output"] / Decimal(1_000_000),
                        p["peak_multiplier"],
                    ),
                )
        conn.commit()
    _pool.putconn(conn)
    log.info("数据库就绪（记账已启用）")


def _db():
    conn = _pool.getconn()
    return conn


def _put(conn) -> None:
    _pool.putconn(conn)


# ─────────────────────────── 计费 ───────────────────────────
def _is_peak(now: datetime | None = None) -> bool:
    """DeepSeek 峰时：UTC 01:00-04:00 / 06:00-10:00，周一至周五。

    中国法定假日全天按谷时计价；节假日清单可通过 CN_HOLIDAYS 环境变量覆盖
    （逗号分隔的 YYYY-MM-DD，UTC 日期）。
    """
    now = now or datetime.now(timezone.utc)
    holidays = {d.strip() for d in os.environ.get("CN_HOLIDAYS", "").split(",") if d.strip()}
    if now.strftime("%Y-%m-%d") in holidays:
        return False
    if now.weekday() >= 5:  # 周六周日
        return False
    h = now.hour
    return any(a <= h < b for a, b in PEAK_HOURS_UTC)


def _cost_cny(vendor_model: str, *, cache_hit: int, cache_miss: int, output: int, peak: bool) -> Decimal:
    p = PRICE_USD_PER_MTOK.get(vendor_model)
    if not p:
        return Decimal("0")
    mult = p["peak_multiplier"] if peak else Decimal("1")
    usd = (
        Decimal(cache_hit) * p["cache_hit"]
        + Decimal(cache_miss) * p["cache_miss"]
        + Decimal(output) * p["output"]
    ) / Decimal(1_000_000) * mult
    return (usd * USD_CNY).quantize(Decimal("0.00000001"))


def _estimate_max_cny(vendor_model: str, body: dict, prompt_tokens_guess: int) -> Decimal:
    """调用前冻结估算（宁可多冻，结算时退回）。"""
    p = PRICE_USD_PER_MTOK.get(vendor_model)
    if not p:
        return Decimal("0")
    max_out = int(body.get("max_tokens") or 4096)
    usd = (Decimal(prompt_tokens_guess) * p["cache_miss"] + Decimal(max_out) * p["output"]) / Decimal(1_000_000)
    return (usd * USD_CNY * p["peak_multiplier"]).quantize(Decimal("0.00000001"))


def _tokens(usage: dict) -> tuple[int, int, int]:
    """从上游 usage 里取出 (缓存命中输入, 未命中输入, 输出)。"""
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    hit = int(usage.get("prompt_cache_hit_tokens") or 0)
    miss = int(usage.get("prompt_cache_miss_tokens") or 0)
    if hit == 0 and miss == 0:
        miss = prompt  # 上游没给缓存字段时，全部按未命中算（对成本估高，不会漏收）
    elif miss == 0:
        miss = max(prompt - hit, 0)
    return hit, miss, completion


# ─────────────────────────── 账户 ───────────────────────────
def _ensure_account(cur, user_id: str) -> None:
    cur.execute(
        "insert into llm.account (user_id, balance) values (%s, %s) on conflict do nothing",
        (user_id, INITIAL_CREDITS * CREDIT_UNIT),
    )


def _freeze(cur, user_id: str, amount: Decimal) -> None:
    """原子冻结；余额不足抛 402。"""
    if amount <= 0:
        return
    cur.execute(
        """
        update llm.account
           set frozen = frozen + %s, updated_at = now()
         where user_id = %s and balance - frozen >= %s
        returning balance, frozen
        """,
        (amount, user_id, amount),
    )
    if cur.fetchone() is None:
        raise HTTPException(status_code=402, detail="积分不足，请联系管理员充值")


def _settle(cur, *, user_id: str, project: str, request_id: str, vendor_model: str,
            model_alias: str, hit: int, miss: int, out: int, peak: bool, estimate: Decimal,
            latency_ms: int, api_key_hash: str, status: str = "ok") -> Decimal:
    cost = _cost_cny(vendor_model, cache_hit=hit, cache_miss=miss, output=out, peak=peak)
    cur.execute(
        """
        insert into llm.usage
          (request_id, user_id, project, api_key_hash, model_alias, vendor, vendor_model,
           prompt_tokens, cache_hit_tokens, completion_tokens, is_peak, cost, latency_ms, status)
        values (%s,%s,%s,%s,%s,'deepseek',%s,%s,%s,%s,%s,%s,%s,%s)
        on conflict (request_id) do nothing
        """,
        (request_id, user_id, project, api_key_hash, model_alias, vendor_model,
         hit + miss, hit, out, peak, cost, latency_ms, status),
    )
    cur.execute(
        """
        insert into llm.ledger (user_id, delta, kind, request_id, project)
        values (%s, %s, 'consume', %s, %s)
        on conflict (request_id, kind) do nothing
        """,
        (user_id, -cost, request_id, project),
    )
    cur.execute(
        """
        update llm.account
           set balance = balance - %s,
               frozen  = greatest(frozen - %s, 0),
               updated_at = now()
         where user_id = %s
        """,
        (cost, estimate, user_id),
    )
    return cost


def _release(cur, user_id: str, estimate: Decimal) -> None:
    cur.execute(
        "update llm.account set frozen = greatest(frozen - %s, 0), updated_at = now() where user_id = %s",
        (estimate, user_id),
    )


# ─────────────────────────── 鉴权 ───────────────────────────
def _hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _auth(request: Request) -> dict:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="缺少 API key")
    raw = auth.split(" ", 1)[1].strip()
    kh = _hash_key(raw)

    if _db_ready():
        conn = _db()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "select project, label, models, daily_limit from llm.api_key where key_hash=%s and active",
                    (kh,),
                )
                row = cur.fetchone()
            conn.commit()
        finally:
            _put(conn)
        if not row:
            raise HTTPException(status_code=401, detail="无效的 API key")
        project, label, models, daily_limit = row
    else:
        # 无数据库时：允许 API_KEYS 环境变量里的逗号分隔 key，便于本地/首次联调
        allowed = {k.strip() for k in os.environ.get("API_KEYS", "").split(",") if k.strip()}
        if kh not in {_hash_key(k) for k in allowed}:
            raise HTTPException(status_code=401, detail="无效的 API key")
        project, label, models, daily_limit = "bootstrap", "bootstrap", None, None

    # 用户身份由调用方后端注入（前端拿不到这个头）
    user_id = (request.headers.get("x-focus-user") or "").strip() or f"{project}:anon"
    return {
        "user_id": user_id,
        "project": project,
        "models": models,
        "daily_limit": daily_limit,
        "key_hash": kh,
    }


# ─────────────────────────── 应用 ───────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    _init_db()
    if not UPSTREAM_KEY:
        log.warning("DEEPSEEK_API_KEY 未配置，转发会失败")
    yield


app = FastAPI(title="focus-llm", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


@app.get("/health")
def health():
    return {"ok": True, "upstream": UPSTREAM_BASE, "billing": _db_ready(), "peak": _is_peak()}


@app.get("/v1/models")
def models():
    return {"object": "list", "data": [{"id": a, "object": "model"} for a in MODEL_ALIASES]}


@app.get("/")
def index():
    return {
        "service": "focus-llm",
        "desc": "内部统一 LLM 网关（按用户计积分，无控制台）",
        "endpoints": ["/v1/models", "/v1/chat/completions", "/health"],
        "models": list(MODEL_ALIASES),
    }


def _prepare(body_raw: bytes, request: Request) -> tuple[bytes, dict, str, str, bool, bool]:
    try:
        body = json.loads(body_raw or b"{}")
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="请求体不是合法 JSON")

    alias = body.get("model") or "chat-fast"
    vendor_model = MODEL_ALIASES.get(alias)
    if not vendor_model:
        raise HTTPException(status_code=400, detail=f"不支持的模型：{alias}")
    body["model"] = vendor_model

    stream = bool(body.get("stream"))
    if stream:
        opts = body.get("stream_options") or {}
        opts["include_usage"] = True  # 流式也要拿 usage，否则没法计费
        body["stream_options"] = opts

    return json.dumps(body).encode(), body, alias, vendor_model, stream, True


@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    body_raw = await request.body()
    payload, body, alias, vendor_model, stream, _ = _prepare(body_raw, request)
    ident = _auth(request)

    request_id = request.headers.get("x-request-id") or f"req_{uuid.uuid4().hex}"
    start = time.monotonic()

    # 估算 prompt 长度（4 字符 ≈ 1 token 的粗估，只用于冻结）
    prompt_guess = max(1, sum(len(str(m.get("content") or "")) for m in body.get("messages", [])) // 4)
    estimate = Decimal("0")

    if _db_ready() and ENFORCE_BALANCE:
        conn = _db()
        try:
            with conn.cursor() as cur:
                _ensure_account(cur, ident["user_id"])
                estimate = _estimate_max_cny(vendor_model, body, prompt_guess)
                _freeze(cur, ident["user_id"], estimate)
            conn.commit()
        except HTTPException:
            conn.rollback()
            _put(conn)
            raise
        finally:
            try:
                _put(conn)
            except Exception:
                pass

    headers = {
        "authorization": f"Bearer {UPSTREAM_KEY}",
        "content-type": "application/json",
        # 不透传压缩：SSE 要逐块解析 usage，压缩流没法扒
        "accept-encoding": "identity",
    }
    client = httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=10.0))

    if not stream:
        try:
            r = await client.post(f"{UPSTREAM_BASE}/chat/completions", content=payload, headers=headers)
        finally:
            await client.aclose()
        latency = int((time.monotonic() - start) * 1000)

        if r.status_code >= 400:
            if _db_ready() and estimate:
                conn = _db()
                with conn.cursor() as cur:
                    _release(cur, ident["user_id"], estimate)
                conn.commit()
                _put(conn)
            return Response(content=r.content, status_code=r.status_code,
                            media_type=r.headers.get("content-type", "application/json"))

        data = r.json()
        usage = data.get("usage") or {}
        hit, miss, out_tok = _tokens(usage)
        peak = _is_peak()
        cost = _cost_cny(vendor_model, cache_hit=hit, cache_miss=miss, output=out_tok, peak=peak)
        if _db_ready():
            conn = _db()
            try:
                with conn.cursor() as cur:
                    cost = _settle(cur, user_id=ident["user_id"], project=ident["project"],
                                   request_id=request_id, vendor_model=vendor_model,
                                   model_alias=alias, hit=hit, miss=miss, out=out_tok, peak=peak,
                                   estimate=estimate, latency_ms=latency,
                                   api_key_hash=ident["key_hash"])
                conn.commit()
            except Exception:
                # 记账失败绝不能把冻结额度漏在账上
                conn.rollback()
                try:
                    with conn.cursor() as cur:
                        _release(cur, ident["user_id"], estimate)
                    conn.commit()
                except Exception as e2:
                    log.error("释放冻结失败 user=%s req=%s err=%s", ident["user_id"], request_id, e2)
                log.exception("结算失败 user=%s req=%s", ident["user_id"], request_id)
            finally:
                _put(conn)
        log.info("ok user=%s project=%s model=%s hit=%d miss=%d out=%d peak=%s cost=%.6f cny",
                 ident["user_id"], ident["project"], vendor_model, hit, miss, out_tok, peak, cost)
        resp = JSONResponse(content=data, status_code=r.status_code)
        resp.headers["x-focus-request-id"] = request_id
        resp.headers["x-focus-cost"] = str(cost)
        return resp

    # ── 流式：边透传边抓 usage ──
    async def relay():
        buffered = []
        usage: dict = {}
        status = "ok"
        try:
            async with client.stream("POST", f"{UPSTREAM_BASE}/chat/completions",
                                     content=payload, headers=headers) as r:
                if r.status_code >= 400:
                    raw = await r.aread()
                    status = f"upstream_{r.status_code}"
                    yield raw
                    return
                async for chunk in r.aiter_bytes():
                    yield chunk
                    buffered.append(chunk)
                    if len(buffered) > 64:
                        buffered = buffered[-64:]
            # 从最后若干块里找 usage
            for chunk in reversed(buffered):
                for line in chunk.split(b"\n"):
                    if not line.startswith(b"data:"):
                        continue
                    text = line[5:].strip()
                    if not text or text == b"[DONE]":
                        continue
                    try:
                        obj = json.loads(text)
                    except Exception:
                        continue
                    if obj.get("usage"):
                        usage = obj["usage"]
                        break
                if usage:
                    break
        except Exception as e:  # 客户端断开 / 上游超时
            status = f"stream_error:{type(e).__name__}"
            log.warning("流式中断 user=%s req=%s err=%s", ident["user_id"], request_id, e)
        finally:
            await client.aclose()
            latency = int((time.monotonic() - start) * 1000)
            hit, miss, out_tok = _tokens(usage)
            peak = _is_peak()
            cost = _cost_cny(vendor_model, cache_hit=hit, cache_miss=miss, output=out_tok, peak=peak)
            if not usage:
                # 上游没回 usage（异常中断）：按冻结估算收费并标记，避免白嫖
                cost = estimate
                status = status if status != "ok" else "no_usage"
            if _db_ready():
                conn = _db()
                try:
                    with conn.cursor() as cur:
                        cost = _settle(
                            cur, user_id=ident["user_id"], project=ident["project"],
                            request_id=request_id, vendor_model=vendor_model,
                            model_alias=alias, hit=hit, miss=miss, out=out_tok, peak=peak,
                            estimate=estimate, latency_ms=latency,
                            api_key_hash=ident["key_hash"], status=status,
                        )
                    conn.commit()
                except Exception:
                    conn.rollback()
                    try:
                        with conn.cursor() as cur:
                            _release(cur, ident["user_id"], estimate)
                        conn.commit()
                    except Exception as e2:
                        log.error("释放冻结失败 user=%s req=%s err=%s", ident["user_id"], request_id, e2)
                    log.exception("流式结算失败 user=%s req=%s", ident["user_id"], request_id)
                finally:
                    _put(conn)
            log.info(
                "stream user=%s req=%s status=%s hit=%d miss=%d out=%d peak=%s cost=%.8f cny",
                ident["user_id"], request_id, status, hit, miss, out_tok, peak, cost,
            )

    return StreamingResponse(
        relay(),
        media_type="text/event-stream",
        headers={"x-focus-request-id": request_id, "cache-control": "no-cache", "x-accel-buffering": "no"},
    )
