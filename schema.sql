-- focus-llm 账本结构（幂等，服务启动时自动执行）
create schema if not exists llm;

-- 项目虚拟 key：库里只存 sha256，不存明文
create table if not exists llm.api_key (
  key_hash    text primary key,
  project     text not null,
  label       text,
  models      text[],
  daily_limit numeric(14,4),
  active      boolean not null default true,
  created_at  timestamptz not null default now()
);

-- 账户：计费主体 = Logto user_id，跨项目共享一个池
create table if not exists llm.account (
  user_id    text primary key,
  balance    numeric(14,8) not null default 0,
  frozen     numeric(14,8) not null default 0,
  daily_cap  numeric(14,4),
  updated_at timestamptz not null default now()
);

-- 流水：只增不改，request_id 保证幂等
create table if not exists llm.ledger (
  id         bigserial primary key,
  user_id    text not null,
  delta      numeric(14,8) not null,
  kind       text not null,
  request_id text,
  project    text,
  note       text,
  created_at timestamptz not null default now(),
  unique (request_id, kind)
);
create index if not exists ledger_user_time on llm.ledger (user_id, created_at desc);

-- 用量明细：对账唯一依据
create table if not exists llm.usage (
  request_id        text primary key,
  user_id           text not null,
  project           text not null,
  api_key_hash      text not null,
  model_alias       text not null,
  vendor            text not null,
  vendor_model      text not null,
  prompt_tokens     int not null default 0,
  cache_hit_tokens  int not null default 0,
  completion_tokens int not null default 0,
  is_peak           boolean not null default false,
  cost              numeric(14,8) not null default 0,
  latency_ms        int,
  status            text not null default 'ok',
  created_at        timestamptz not null default now()
);
create index if not exists usage_user_time on llm.usage (user_id, created_at desc);

-- 价目：厂商模型 × (缓存命中/未命中/输出) × 峰时倍率，USD/token
create table if not exists llm.price (
  vendor           text not null,
  vendor_model     text not null,
  cache_hit_input  numeric(18,12) not null,
  cache_miss_input numeric(18,12) not null,
  output           numeric(18,12) not null,
  peak_multiplier  numeric(4,2) not null default 1.0,
  currency         text not null default 'USD',
  effective_from   timestamptz not null,
  primary key (vendor, vendor_model, effective_from)
);
