from __future__ import annotations

from soumetsu_api.adapters.redis import RedisClient

ONLINE_USERS_KEY = "ripple:online_users"
REGISTERED_USERS_KEY = "ripple:registered_users"


class StatsRepository:
    __slots__ = ("_redis",)

    def __init__(self, redis: RedisClient) -> None:
        self._redis = redis

    async def get_user_counts(self) -> tuple[int, int]:
        """Online and registered users, in that order."""
        online, registered = await self._redis.mget(
            ONLINE_USERS_KEY,
            REGISTERED_USERS_KEY,
        )
        return int(online or 0), int(registered or 0)

    async def increment_registered_users(self) -> None:
        await self._redis.incr(REGISTERED_USERS_KEY)
