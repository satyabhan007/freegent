# Redis reservation semantics

The in-memory `Ledger` in `ledger.py` is the reference implementation. In
production the same reserve/commit/release protocol runs on Redis so multiple
gateway replicas share one atomic quota view. This note sketches the key
layout and the Lua scripts.

## Why Lua

A reservation must check **every** dimension and decrement them atomically. A
`GET`/compare/`DECRBY` sequence is not safe across replicas: two workers can both
observe headroom and both reserve, overrunning the limit. A single Lua script
executes atomically on the server, so check + decrement is one indivisible step
— the Redis equivalent of the `threading.RLock` in `Ledger`.

## Key layout

| Key | Type | Contents |
| --- | --- | --- |
| `quota:{quota_id}:remaining` | hash | field per dimension → remaining amount |
| `quota:{quota_id}:limit` | hash | field per dimension → configured limit |
| `quota:{quota_id}:reset_at` | hash | field per dimension → unix epoch of next reset |
| `quota:{quota_id}:period` | hash | field per dimension → period seconds (`0` = manual) |
| `reservation:{res_id}` | hash | `quota_id`, `reserved` (json), `created_at`, `ttl_ms` |
| `reservations:expiring` | zset | score = expiry epoch, member = `res_id` |
| `credential:{cred_id}:blocked` | string | set on 401/402/403, never auto-cleared |

Windowed reset is done lazily: every script compares `now` to `reset_at` and, if
the window has rolled, rewrites `remaining` to `limit` for the affected
dimensions before applying the operation. This mirrors `Ledger._roll`.

## Atomic reserve (Lua sketch)

```lua
-- Reserve across all dimensions or fail without side effects.
-- KEYS[1] = quota:{id}:remaining
-- KEYS[2] = quota:{id}:limit
-- KEYS[3] = quota:{id}:reset_at
-- KEYS[4] = quota:{id}:period
-- KEYS[5] = reservation:{res_id}
-- KEYS[6] = reservations:expiring
-- ARGV[1] = now (unix epoch, float)
-- ARGV[2] = ttl_ms (0 = no expiry)
-- ARGV[3..] = repeating pairs: dimension, amount
--
-- Returns {1, remaining_after_json} on success or
--         {0, dimension, needed, remaining} on the first failing dimension.

local now    = tonumber(ARGV[1])
local ttl_ms = tonumber(ARGV[2])

-- 1) Lazy reset of any dimension whose window has rolled.
local resets = redis.call('HGETALL', KEYS[3])
for i = 1, #resets, 2 do
    local dim  = resets[i]
    local at   = tonumber(resets[i + 1])
    if at and now >= at then
        local limit  = tonumber(redis.call('HGET', KEYS[2], dim) or '0')
        local period = tonumber(redis.call('HGET', KEYS[4], dim) or '0')
        redis.call('HSET', KEYS[1], dim, limit)
        if period and period > 0 then
            local next_at = at
            while now >= next_at do next_at = next_at + period end
            redis.call('HSET', KEYS[3], dim, next_at)
        else
            redis.call('HDEL', KEYS[3], dim)
        end
    end
end

-- 2) Validate every dimension before mutating anything.
local pairs_n = (#ARGV - 2) / 2
for i = 1, pairs_n do
    local dim    = ARGV[2 + i * 2 - 1]
    local amount = tonumber(ARGV[2 + i * 2])
    local rem    = tonumber(redis.call('HGET', KEYS[1], dim))
    if rem == nil then
        return redis.error_reply('unknown quota dimension ' .. dim)
    end
    if rem < amount then
        return {0, dim, tostring(amount), tostring(rem)}
    end
end

-- 3) Decrement atomically (validation already passed).
local after = {}
for i = 1, pairs_n do
    local dim    = ARGV[2 + i * 2 - 1]
    local amount = tonumber(ARGV[2 + i * 2])
    after[dim] = redis.call('HINCRBYFLOAT', KEYS[1], dim, -amount)
end

-- 4) Record the reservation and its expiry.
redis.call('HSET', KEYS[5], 'quota_id', KEYS[1])
for i = 1, pairs_n do
    local dim = ARGV[2 + i * 2 - 1]
    redis.call('HSET', KEYS[5], 'res:' .. dim, ARGV[2 + i * 2])
end
if ttl_ms > 0 then
    redis.call('PEXPIRE', KEYS[5], ttl_ms)
    redis.call('ZADD', KEYS[6], now + ttl_ms / 1000.0, KEYS[5])
end
return {1, cjson.encode(after)}
```

## Commit (reconcile actual usage)

`commit(reservation_id, actual)` must be idempotent and only run for an `open`
reservation. The script reads the stored reserved amounts, computes
`delta = actual - reserved` per dimension, applies `HINCRBYFLOAT remaining -delta`
(unused reservations are refunded, overspend is deducted and may drive remaining
negative, matching `Ledger.commit`), marks the reservation hash `status=committed`,
and removes it from `reservations:expiring`.

## Release

`release(reservation_id)` adds each reserved amount back with `HINCRBYFLOAT`,
sets `status=released`, and `ZREM`s the expiry entry. A conditional check
(`HGET reservation:{id} status == open`) makes release/commit mutually exclusive.

## Expiry / TTL reconciliation

A Redis key TTL deletes the reservation hash but does **not** refund quota. To
avoid leaks after a crashed worker:

1. Reservations are added to `reservations:expiring` (zset, score = expiry).
2. A single-flight sweeper runs every few seconds:
   `ZRANGEBYSCORE reservations:expiring -inf now`, and for each id, atomically
   loads the reservation; if still `open`, it runs the release script and marks
   it `expired`. The zset is the source of truth so a lost process still gets
   its reservation returned.
3. `PEXPIRE` on the reservation hash is a backstop only; treat the zset as
   authoritative.

## reset_tz handling

`reset_at` values are stored as absolute epoch seconds computed from the quota's
`reset_tz` (e.g. provider quotas that reset at midnight PST). The reserve/
commit/release scripts all compare against `now` supplied by the caller's clock
so the values are deterministic in tests; in production pass `redis.call('TIME')`
or a trusted NTP-synced gateway clock. Never mix clocks between replicas.

## Mapping to the Python `Ledger`

| Ledger method | Redis operation |
| --- | --- |
| `register_quota` | `HSET` limit / period / reset_at |
| `reserve` | reserve Lua script, `ZADD` expiry |
| `commit` | commit Lua script, `ZREM` expiry |
| `release` | release Lua script, `ZREM` expiry |
| `snapshot` / `headroom_fraction` / `has_headroom` | `HGETALL` + lazy reset script |
| `_sweep` of expired reservations | expiry sweeper over `reservations:expiring` |
