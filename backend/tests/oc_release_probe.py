import asyncio
from infrastructure.redis import RedisPipelineLock
async def m():
    lk = RedisPipelineLock("redis://redis:6379/0")
    own = await lk.owner()
    print("owner_actual:", own)
    if own == "live-v73.3":
        await lk.release("live-v73.3")
    print("busy_tras_release:", await lk.is_busy())
asyncio.run(m())
