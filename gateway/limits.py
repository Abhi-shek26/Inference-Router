import asyncio
import os
import time

from fastapi import HTTPException

SCRIPT = """
local now=redis.call('TIME')
local t=tonumber(now[1])+tonumber(now[2])/1000000
local cap=tonumber(ARGV[1])
local prev=redis.call('HMGET',KEYS[1],'tokens','time')
local tokens=math.min(cap,tonumber(prev[1] or cap)+math.max(0,t-tonumber(prev[2] or t))*cap/60)
local ok=0
if tokens>=1 then tokens=tokens-1 ok=1 end
redis.call('HSET',KEYS[1],'tokens',tokens,'time',t)
redis.call('EXPIRE',KEYS[1],120)
return ok
"""


class Limiter:
    def __init__(self):
        self.buckets = {}
        self.lock = asyncio.Lock()
        self.redis = None
        if url := os.getenv("REDIS_URL"):
            from redis.asyncio import Redis

            self.redis = Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)

    async def admit(self, p):
        if self.redis:
            from redis.exceptions import RedisError

            try:
                ok = await self.redis.eval(SCRIPT, 1, "ir:bucket:" + p.id, p.rpm)
            except RedisError:
                raise HTTPException(503, "Rate limiter unavailable") from None
        else:
            async with self.lock:
                now = time.monotonic()
                tokens, then = self.buckets.get(p.id, (p.rpm, now))
                tokens = min(p.rpm, tokens + (now - then) * p.rpm / 60)
                ok = tokens >= 1
                self.buckets[p.id] = (tokens - int(ok), now)
        if not ok:
            raise HTTPException(429, "Project rate limit reached")
