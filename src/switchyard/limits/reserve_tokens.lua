local used = tonumber(redis.call("GET", KEYS[1]) or "0")
local tokens = tonumber(ARGV[1])
if used + tokens > tonumber(ARGV[2]) then
    return {0, used}
end
used = redis.call("INCRBY", KEYS[1], tokens)
redis.call("EXPIRE", KEYS[1], ARGV[3])
return {1, used}
