"""Unit tests for the 4K and 7K mania rankings."""

from __future__ import annotations

from typing import Any

import pytest

from soumetsu_api.resources.leaderboard import _build_leaderboard_key
from soumetsu_api.services import leaderboard as leaderboard_service
from soumetsu_api.services import users as users_service
from tests.conftest import MockContext
from tests.conftest import MockMySQLAdapter
from tests.conftest import MockRedisClient

PLAYER = {
    "id": 5,
    "username": "u",
    "country": "PL",
    "privileges": 3,
    "pp": 1234,
    "accuracy": 97.5,
    "playcount": 0,
    "total_score": 0,
    "ranked_score": 0,
    "coins": 0,
}


class RankedRedis(MockRedisClient):
    """Has one player on every board, and remembers which boards were read."""

    def __init__(self) -> None:
        super().__init__()
        self.read: list[str] = []

    async def zrevrange(self, key: str, start: int, end: int) -> list[str]:
        self.read.append(key)
        return ["5"]

    def pipeline(self, *, transaction: bool) -> RankedRedis:
        self._asked: list[str] = []
        return self

    def zrevrank(self, key: str, member: str) -> None:
        self.read.append(key)
        self._asked.append(key)

    async def execute(self) -> list[int]:
        return [0 for _ in self._asked]


@pytest.mark.parametrize(
    ("custom_mode", "country", "key"),
    [
        (0, None, "ripple:leaderboard:mania_4k"),
        (3, None, "ripple:leaderboard_lazer:mania_4k"),
        (6, "PL", "ripple:leaderboard_all:mania_4k:pl"),
    ],
)
def test_leaderboard_keys(custom_mode: int, country: str | None, key: str) -> None:
    assert _build_leaderboard_key(custom_mode, 3, country, 4) == key


async def test_ranking_reads_the_board_and_totals_of_those_keys(
    mock_mysql: MockMySQLAdapter,
) -> None:
    redis = RankedRedis()
    mock_mysql.set_result("FROM user_mania_key_stats", [PLAYER])
    ctx = MockContext(mock_mysql, redis)

    result: Any = await leaderboard_service.get_global(ctx, 3, 0, keys=7)

    assert redis.read == [
        "ripple:leaderboard:mania_7k",
        "ripple:leaderboard:mania_7k:pl",
    ]
    assert [(entry.id, entry.chosen_mode.pp) for entry in result] == [(5, 1234)]


@pytest.mark.parametrize(
    ("mode", "custom_mode", "sort"),
    [(0, 0, "pp"), (3, 1, "pp"), (3, 0, "score")],
)
async def test_only_vanilla_mania_pp_has_key_rankings(
    mock_context: MockContext,
    mode: int,
    custom_mode: int,
    sort: str,
) -> None:
    result = await leaderboard_service.get_global(
        mock_context, mode, custom_mode, sort=sort, keys=4,
    )

    assert result == leaderboard_service.LeaderboardError.INVALID_KEYS


async def test_player_totals_come_with_ranks(mock_mysql: MockMySQLAdapter) -> None:
    redis = RankedRedis()
    mock_mysql.set_result(
        "FROM users",
        {
            "id": 5,
            "username": "u",
            "username_safe": "u",
            "country": "PL",
            "privileges": 3,
            "registered_at": 0,
            "latest_activity": 0,
            "coins": 0,
            "email": "",
        },
    )
    mock_mysql.set_result(
        "FROM user_mania_key_stats",
        [{"key_count": 4, "pp": 1234, "accuracy": 97.5}],
    )
    ctx = MockContext(mock_mysql, redis)

    result: Any = await users_service.get_mania_keys(ctx, 5, 0)

    assert [
        (total.keys, total.pp, total.global_rank, total.country_rank)
        for total in result
    ] == [(4, 1234, 1, 1)]
    assert redis.read == [
        "ripple:leaderboard:mania_4k",
        "ripple:leaderboard:mania_4k:pl",
    ]
