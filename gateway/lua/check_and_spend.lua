-- AgentGuard Atomic Spend Cap Enforcement Script
-- Enforces per-transaction, per-agent rolling window, and fleet-wide rolling window caps
-- in a single atomic Redis execution (zero race-condition overspend).
--
-- KEYS:
--   KEYS[1] = agent rolling window ZSET key
--   KEYS[2] = fleet rolling window ZSET key
--   KEYS[3] = agent rolling window sum key
--   KEYS[4] = fleet rolling window sum key
--
-- ARGV:
--   ARGV[1] = now_ms (integer epoch milliseconds)
--   ARGV[2] = amount_cents (integer > 0)
--   ARGV[3] = max_per_tx_cents (integer >= 0)
--   ARGV[4] = agent_cap_cents (integer >= 0)
--   ARGV[5] = agent_window_ms (integer > 0)
--   ARGV[6] = fleet_cap_cents (integer >= 0)
--   ARGV[7] = fleet_window_ms (integer > 0)
--   ARGV[8] = tx_uid (unique transaction identifier)

local now_ms = tonumber(ARGV[1])
local amount_cents = tonumber(ARGV[2])
local max_per_tx_cents = tonumber(ARGV[3])
local agent_cap_cents = tonumber(ARGV[4])
local agent_window_ms = tonumber(ARGV[5])
local fleet_cap_cents = tonumber(ARGV[6])
local fleet_window_ms = tonumber(ARGV[7])
local tx_uid = ARGV[8]

if not now_ms or not amount_cents or not max_per_tx_cents
   or not agent_cap_cents or not agent_window_ms
   or not fleet_cap_cents or not fleet_window_ms
   or not tx_uid or tx_uid == "" then
    return {0, "invalid_spend_args", 0, 0, 0}
end

if amount_cents <= 0 or agent_window_ms <= 0 or fleet_window_ms <= 0 then
    return {0, "invalid_spend_args", 0, 0, 0}
end

-- 1. Check per-transaction cap before mutating any state
if amount_cents > max_per_tx_cents then
    return {0, "per_tx_limit_exceeded", 0, 0, max_per_tx_cents}
end

local function parse_member_amount(member)
    local sep = string.find(member, ":", 1, true)
    if not sep then
        return 0
    end
    return tonumber(string.sub(member, sep + 1)) or 0
end

local function prune_and_get_spent(zset_key, sum_key, cutoff_ms, ttl_ms)
    local raw_sum = redis.call("GET", sum_key)
    if not raw_sum then
        redis.call("ZREMRANGEBYSCORE", zset_key, "-inf", cutoff_ms)
        local active = redis.call("ZRANGE", zset_key, 0, -1)
        local total = 0
        for i = 1, #active do
            total = total + parse_member_amount(active[i])
        end
        if total > 0 then
            redis.call("SET", sum_key, tostring(total), "PX", ttl_ms)
            redis.call("PEXPIRE", zset_key, ttl_ms)
        end
        return total
    end

    local total = tonumber(raw_sum) or 0
    local expired = redis.call("ZRANGEBYSCORE", zset_key, "-inf", cutoff_ms)
    if #expired > 0 then
        local expired_sum = 0
        for i = 1, #expired do
            expired_sum = expired_sum + parse_member_amount(expired[i])
        end
        redis.call("ZREMRANGEBYSCORE", zset_key, "-inf", cutoff_ms)
        total = total - expired_sum
        if total < 0 then
            total = 0
        end
        redis.call("SET", sum_key, tostring(total), "PX", ttl_ms)
    end
    return total
end

local agent_cutoff = now_ms - agent_window_ms
local fleet_cutoff = now_ms - fleet_window_ms
local agent_ttl = agent_window_ms + 5000
local fleet_ttl = fleet_window_ms + 5000

local agent_spent = prune_and_get_spent(KEYS[1], KEYS[3], agent_cutoff, agent_ttl)
local fleet_spent = prune_and_get_spent(KEYS[2], KEYS[4], fleet_cutoff, fleet_ttl)

-- 2. Check per-agent rolling window cap (do NOT mutate if exceeded)
if (agent_spent + amount_cents) > agent_cap_cents then
    return {0, "agent_window_cap_exceeded", agent_spent, fleet_spent, agent_cap_cents}
end

-- 3. Check fleet-wide rolling window cap (do NOT mutate if exceeded)
if (fleet_spent + amount_cents) > fleet_cap_cents then
    return {0, "fleet_window_cap_exceeded", agent_spent, fleet_spent, fleet_cap_cents}
end

-- 4. All checks passed: commit spend atomically
local member = tx_uid .. ":" .. tostring(amount_cents)
local new_agent_spent = agent_spent + amount_cents
local new_fleet_spent = fleet_spent + amount_cents

redis.call("ZADD", KEYS[1], now_ms, member)
redis.call("SET", KEYS[3], tostring(new_agent_spent), "PX", agent_ttl)
redis.call("PEXPIRE", KEYS[1], agent_ttl)

redis.call("ZADD", KEYS[2], now_ms, member)
redis.call("SET", KEYS[4], tostring(new_fleet_spent), "PX", fleet_ttl)
redis.call("PEXPIRE", KEYS[2], fleet_ttl)

return {
    1,
    "allowed",
    new_agent_spent,
    new_fleet_spent,
    agent_cap_cents - new_agent_spent,
    fleet_cap_cents - new_fleet_spent
}
