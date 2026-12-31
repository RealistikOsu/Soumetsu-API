from __future__ import annotations

from collections.abc import Awaitable
from collections.abc import Callable

from pydantic import TypeAdapter
from pydantic import ValidationError

from soumetsu_api.adapters.redis import RedisClient

_TTL_SECONDS = 60


class CacheRepository:
    """Rankings that are slow to work out and may be a minute old, shared by every worker."""

    __slots__ = ("_redis",)

    def __init__(self, redis: RedisClient) -> None:
        self._redis = redis

    async def get_or_load[
        T
    ](self, key: str, kind: type[T], load: Callable[[], Awaitable[T]]) -> T:
        key = f"soumetsuapi:cache:{key}"
        adapter = TypeAdapter(kind)

        stored = await self._redis.get(key)
        if stored is not None:
            try:
                return adapter.validate_json(stored)
            except ValidationError:
                # Another version of this service stored it, during a deploy.
                pass

        value = await load()
        await self._redis.set(
            key, adapter.dump_json(value, round_trip=True), ex=_TTL_SECONDS,
        )
        return value
