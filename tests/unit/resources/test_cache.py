from __future__ import annotations

import pytest

from soumetsu_api.resources.cache import CacheRepository
from soumetsu_api.resources.scores import ScoreTopPlay
from soumetsu_api.resources.scores import score_row_to_data
from tests.conftest import BEATMAP_COLUMNS
from tests.conftest import LAZER_ROW
from tests.conftest import STABLE_ROW
from tests.conftest import MockRedisClient


@pytest.mark.parametrize("stored", [None, "[{}]"])
async def test_plays_come_back_as_they_went_in(stored: str | None) -> None:
    redis = MockRedisClient()
    if stored is not None:
        redis.set_data("soumetsuapi:cache:plays", stored)
    plays = [
        ScoreTopPlay(**score_row_to_data({**row, **BEATMAP_COLUMNS}, client))
        for row, client in ((STABLE_ROW, 0), (STABLE_ROW, 2), (LAZER_ROW, 1))
    ]
    loads = 0

    async def load() -> list[ScoreTopPlay]:
        nonlocal loads
        loads += 1
        return plays

    cache = CacheRepository(redis)  # type: ignore[arg-type]
    for _ in range(2):
        assert await cache.get_or_load("plays", list[ScoreTopPlay], load) == plays
    assert loads == 1
