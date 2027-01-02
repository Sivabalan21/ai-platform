-- Takes tokens from one or more buckets, or from none of them.
--
-- KEYS      one bucket each
-- ARGV[1]   "take", or "settle" to correct an earlier take. Settling always works: a negative
--           amount gives tokens back, and a positive one can push a bucket below zero.
-- ARGV[2..] capacity and amount for each bucket. A bucket refills to its capacity in one minute.
--
-- Returns 0 when it worked. Otherwise the milliseconds to wait, and nothing was taken.
--
-- Redis runs a script without running anything else in between. So no other request can read a
-- bucket after we read it and before we write it.

local MINUTE = 60000

-- The clock of Redis, because the clocks of several API servers differ.
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000 + math.floor(tonumber(time[2]) / 1000)

local left = {}
local wait = 0
for i, key in ipairs(KEYS) do
  local capacity = tonumber(ARGV[2 * i])
  local amount = tonumber(ARGV[2 * i + 1])
  local saved = redis.call('HMGET', key, 'left', 'at')
  -- No saved bucket means a full one.
  local before = tonumber(saved[1]) or capacity
  local passed = math.max(0, now - (tonumber(saved[2]) or now))
  -- Nothing runs in the background to refill buckets. We add what flowed in since the last time.
  left[i] = math.min(capacity, before + passed * capacity / MINUTE)
  if left[i] < amount then
    wait = math.max(wait, math.ceil((amount - left[i]) * MINUTE / capacity))
  end
end

if ARGV[1] == 'take' and wait > 0 then
  return wait
end

for i, key in ipairs(KEYS) do
  local capacity = tonumber(ARGV[2 * i])
  local after = math.min(capacity, left[i] - tonumber(ARGV[2 * i + 1]))
  redis.call('HSET', key, 'left', after, 'at', now)
  -- Once it is full again, a bucket is the same as no bucket, so Redis may forget it.
  redis.call('PEXPIRE', key, math.ceil((capacity - after) * MINUTE / capacity) + 1000)
end
return 0
