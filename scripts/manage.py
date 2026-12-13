"""focus-llm 运维脚本（没有控制台，管理全靠它）

用法（在仓库目录下执行，需要 DATABASE_URL 指向 platform-postgres 的 llm 库）：

    python scripts/manage.py grant  --user zhaomaota97 --credits 5000 --note "初始额度"
    python scripts/manage.py balance --user zhaomaota97
    python scripts/manage.py usage  --user zhaomaota97 --since 2026-12-01
    python scripts/manage.py key-new --project caixin-web --label "生产"
    python scripts/manage.py key-list
    python scripts/manage.py key-revoke --key-hash <hash 前缀>
    python scripts/manage.py report --since 2026-12-01

积分与金额：1 积分 = CREDIT_UNIT_CNY 元（默认 0.01，即 100 积分 = 1 元）。
"""

from __future__ import annotations

import argparse
import hashlib
import os
import secrets
from decimal import Decimal

import psycopg2

DSN = os.environ.get("DATABASE_URL", "")
CREDIT_UNIT = Decimal(os.environ.get("CREDIT_UNIT_CNY", "0.01"))


def conn():
    if not DSN:
        raise SystemExit("请先设置 DATABASE_URL")
    c = psycopg2.connect(DSN)
    c.autocommit = True
    return c


def credits_to_cny(credits: Decimal) -> Decimal:
    return (credits * CREDIT_UNIT).quantize(Decimal("0.00000001"))


def cmd_grant(a):
    cny = credits_to_cny(Decimal(str(a.credits)))
    with conn() as c, c.cursor() as cur:
        cur.execute(
            "insert into llm.account (user_id, balance) values (%s, %s) on conflict do nothing",
            (a.user, cny),
        )
        cur.execute(
            """
            insert into llm.ledger (user_id, delta, kind, note)
            values (%s, %s, %s, %s)
            """,
            (a.user, cny, "adjust" if a.credits < 0 else "grant", a.note or f"grant {a.credits} 积分"),
        )
        cur.execute(
            "update llm.account set balance = balance + %s, updated_at = now() where user_id = %s returning balance",
            (cny, a.user),
        )
        bal = cur.fetchone()[0]
    print(f"{a.user}: +{a.credits} 积分（{cny} 元）→ 余额 {bal} 元 = {(bal / CREDIT_UNIT):.0f} 积分")


def cmd_balance(a):
    with conn() as c, c.cursor() as cur:
        cur.execute("select balance, frozen, daily_cap from llm.account where user_id=%s", (a.user,))
        row = cur.fetchone()
    if not row:
        print(f"{a.user}: 无账户")
        return
    bal, frozen, cap = row
    print(f"{a.user}: 余额 {bal} 元 = {bal / CREDIT_UNIT:.0f} 积分（冻结 {frozen} 元），日上限 {cap or '不限'}")


def cmd_usage(a):
    with conn() as c, c.cursor() as cur:
        cur.execute(
            """
            select vendor_model, count(*), sum(prompt_tokens), sum(cache_hit_tokens),
                   sum(completion_tokens), sum(cost), sum(case when is_peak then 1 else 0 end)
              from llm.usage
             where user_id=%s and created_at >= %s
             group by vendor_model order by 6 desc
            """,
            (a.user, a.since),
        )
        rows = cur.fetchall()
    print(f"{a.user} 自 {a.since} 起：")
    total = Decimal("0")
    for model, n, pt, hit, ct, cost, peaks in rows:
        total += cost or 0
        print(f"  {model:<16} {n:>5} 次  输入 {pt:>8}（命中 {hit:>8}）输出 {ct:>7}  "
              f"费用 {cost:.6f} 元 = {cost / CREDIT_UNIT:.2f} 积分  峰时 {peaks} 次")
    print(f"  合计：{total:.6f} 元 = {total / CREDIT_UNIT:.2f} 积分")


def cmd_key_new(a):
    raw = "sk-focus-" + secrets.token_urlsafe(32)
    kh = hashlib.sha256(raw.encode()).hexdigest()
    with conn() as c, c.cursor() as cur:
        cur.execute(
            "insert into llm.api_key (key_hash, project, label, models, daily_limit) values (%s,%s,%s,%s,%s)",
            (kh, a.project, a.label, a.models.split(",") if a.models else None, a.daily_limit),
        )
    print(f"项目 {a.project} 的 key（只显示这一次，请立刻保存）：\n{raw}\nkey_hash={kh}")


def cmd_key_list(a):
    with conn() as c, c.cursor() as cur:
        cur.execute("select key_hash, project, label, active, created_at from llm.api_key order by created_at")
        for kh, proj, label, active, created in cur.fetchall():
            print(f"  {kh[:12]}…  {proj:<14} {label or '':<10} {'启用' if active else '停用'}  {created:%Y-%m-%d}")


def cmd_key_revoke(a):
    with conn() as c, c.cursor() as cur:
        cur.execute("update llm.api_key set active=false where key_hash like %s returning project", (a.key_hash + "%",))
        row = cur.fetchone()
    print(f"已停用 {row[0]}" if row else "未找到该 key")


def cmd_report(a):
    with conn() as c, c.cursor() as cur:
        cur.execute(
            """
            select project, count(*), sum(prompt_tokens), sum(completion_tokens), sum(cost)
              from llm.usage where created_at >= %s
             group by project order by 5 desc
            """,
            (a.since,),
        )
        print(f"自 {a.since} 起按项目：")
        total = Decimal("0")
        for proj, n, pt, ct, cost in cur.fetchall():
            total += cost or 0
            print(f"  {proj:<16} {n:>5} 次  输入 {pt}  输出 {ct}  {cost:.4f} 元")
        print(f"  合计 {total:.4f} 元 = {total / CREDIT_UNIT:.2f} 积分")


def cmd_reset_frozen(a):
    """清理泄漏的冻结额度（例如结算异常中断留下的）。确认没有在跑的请求再用。"""
    with conn() as c, c.cursor() as cur:
        if a.user:
            cur.execute("update llm.account set frozen=0, updated_at=now() where user_id=%s returning balance", (a.user,))
        else:
            cur.execute("update llm.account set frozen=0, updated_at=now() returning user_id, balance")
        rows = cur.fetchall()
    print(f"已清零 {len(rows)} 个账户的冻结额度")


def main():
    p = argparse.ArgumentParser(description="focus-llm 运维脚本")
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("grant"); g.add_argument("--user", required=True)
    g.add_argument("--credits", type=float, required=True); g.add_argument("--note")
    g.set_defaults(func=cmd_grant)

    b = sub.add_parser("balance"); b.add_argument("--user", required=True); b.set_defaults(func=cmd_balance)

    u = sub.add_parser("usage"); u.add_argument("--user", required=True)
    u.add_argument("--since", default="2026-01-01"); u.set_defaults(func=cmd_usage)

    k = sub.add_parser("key-new"); k.add_argument("--project", required=True)
    k.add_argument("--label"); k.add_argument("--models", help="逗号分隔，默认全部")
    k.add_argument("--daily-limit", type=float); k.set_defaults(func=cmd_key_new)

    kl = sub.add_parser("key-list"); kl.set_defaults(func=cmd_key_list)
    kr = sub.add_parser("key-revoke"); kr.add_argument("--key-hash", required=True); kr.set_defaults(func=cmd_key_revoke)

    r = sub.add_parser("report"); r.add_argument("--since", default="2026-01-01"); r.set_defaults(func=cmd_report)

    rf = sub.add_parser("reset-frozen"); rf.add_argument("--user"); rf.set_defaults(func=cmd_reset_frozen)

    a = p.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()
