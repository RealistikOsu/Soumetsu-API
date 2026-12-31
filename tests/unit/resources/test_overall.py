"""Unit tests for the stable and lazer overall modes."""

from __future__ import annotations

import pytest
from pydantic import TypeAdapter

from soumetsu_api.constants import BoardMode
from soumetsu_api.constants import CustomMode
from soumetsu_api.constants import OverallMode
from soumetsu_api.resources import leaderboard
from soumetsu_api.resources.leaderboard import LeaderboardRepository
from soumetsu_api.resources.leaderboard import _build_leaderboard_key
from soumetsu_api.resources.scores import ScoresRepository
from soumetsu_api.resources.user_stats import UserStatsRepository
from soumetsu_api.services import scores as scores_service
from soumetsu_api.services._common import find_board
from tests.conftest import BEATMAP_COLUMNS
from tests.conftest import LAZER_ROW
from tests.conftest import STABLE_ROW
from tests.conftest import MockContext
from tests.conftest import MockMySQLAdapter
from tests.conftest import MockRedisClient


@pytest.mark.parametrize(
    ("custom_mode", "key"),
    [
        (OverallMode.VANILLA, "ripple:leaderboard_all:std:gb"),
        (OverallMode.RELAX, "ripple:leaderboard_all_relax:std:gb"),
        (OverallMode.AUTOPILOT, "ripple:leaderboard_all_ap:std:gb"),
    ],
)
def test_overall_leaderboard_keys(custom_mode: OverallMode, key: str) -> None:
    assert _build_leaderboard_key(custom_mode, 0, "GB") == key


@pytest.mark.parametrize(
    ("custom_mode", "setting", "board"),
    [
        (0, 1, OverallMode.VANILLA),
        (2, 1, OverallMode.AUTOPILOT),
        (4, 1, CustomMode.LAZER_RELAX),
        (0, 0, CustomMode.VANILLA),
        (1, None, CustomMode.RELAX),
        (4, 0, CustomMode.LAZER_RELAX),
        (6, 1, None),
        (-1, 1, None),
    ],
)
async def test_the_first_three_modes_take_both_clients_while_overall_is_on(
    mock_context: MockContext,
    mock_mysql: MockMySQLAdapter,
    custom_mode: int,
    setting: int | None,
    board: int | None,
) -> None:
    mock_mysql.set_result("system_settings", setting)

    assert await find_board(mock_context, custom_mode) == board


async def test_the_overall_setting_is_read_again_after_a_few_seconds(
    mock_context: MockContext,
    mock_mysql: MockMySQLAdapter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 100.0
    monkeypatch.setattr(leaderboard.time, "monotonic", lambda: now)
    mock_mysql.set_result("system_settings", 1)
    assert await find_board(mock_context, 0) == OverallMode.VANILLA

    mock_mysql.set_result("system_settings", 0)
    assert await find_board(mock_context, 0) == OverallMode.VANILLA

    now += 5
    assert await find_board(mock_context, 0) == CustomMode.VANILLA


@pytest.mark.parametrize(
    ("asked", "mode"),
    [("0", 0), ("5", 5), ("6", 0), ("7", 1), ("8", 2)],
)
def test_the_old_overall_numbers_still_work(asked: str, mode: int) -> None:
    assert TypeAdapter(BoardMode).validate_python(asked) == mode


async def test_dodge_the_beat_maps_stay_on_stable(
    mock_context: MockContext, mock_mysql: MockMySQLAdapter,
) -> None:
    mock_mysql.set_result("system_settings", 1)
    mock_mysql.set_result("s.client = 0", [STABLE_ROW])

    result = await scores_service.get_beatmap_scores(
        mock_context,
        "a" * 32,
        2,
        0,
        dodge_the_beat=True,
    )

    assert [s.score for s in result] == [12_000_000]


async def test_overall_stats_add_the_counters_of_both_clients(
    mock_mysql: MockMySQLAdapter,
) -> None:
    counted = {
        "pp": 900,
        "accuracy": 98.5,
        "playcount": 30,
        "total_score": 26_931_190_829,
        "ranked_score": 5,
        "total_hits": 7,
        "playtime": 8,
        "max_combo": 300,
        "replays_watched": 1,
    }
    mock_mysql.set_result("SUM(playcount)", counted)

    stats = await UserStatsRepository(mock_mysql).get_stats(5, 0, OverallMode.VANILLA)

    assert stats is not None
    assert (stats.pp, stats.playcount, stats.level) == (900, 30, 100)


async def test_the_score_ranking_adds_both_clients_for_the_page_only(
    mock_mysql: MockMySQLAdapter,
) -> None:
    player = {
        "username": "u",
        "country": "GB",
        "privileges": 3,
        "pp": 900,
        "accuracy": 98.5,
        "playcount": 30,
        "total_score": 100,
        "coins": 0,
    }
    mock_mysql.set_result("ORDER BY SUM(s.ranked_score)", [{"id": 5}, {"id": 6}])
    mock_mysql.set_result(
        "ORDER BY FIELD",
        [
            {**player, "id": 5, "ranked_score": 9},
            {**player, "id": 6, "ranked_score": 8},
        ],
    )

    entries = await LeaderboardRepository(mock_mysql, MockRedisClient()).list_sorted(
        0, OverallMode.VANILLA, "score", limit=2, offset=2,
    )

    assert [(e.id, e.global_rank, e.chosen_mode.ranked_score) for e in entries] == [
        (5, 3, 9),
        (6, 4, 8),
    ]


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("list_beatmap_scores", ("a" * 32, 0)),
        ("list_player_beatmap_scores", ("a" * 32, 5, 0)),
        ("list_player_best", (5, 0)),
        ("list_player_recent", (5, 0)),
        ("list_top_plays", (0,)),
    ],
)
async def test_lists_of_both_clients_tell_them_apart(
    mock_mysql: MockMySQLAdapter, method: str, args: tuple,
) -> None:
    mock_mysql.set_result(
        "FROM scores_new", [row | BEATMAP_COLUMNS for row in (STABLE_ROW, LAZER_ROW)],
    )

    stable, lazer = await getattr(ScoresRepository(mock_mysql), method)(
        *args, OverallMode.VANILLA,
    )

    assert (stable.custom_mode, stable.player_id, stable.score) == (0, 5, 950_000)
    assert [mod.acronym for mod in stable.mods_json] == ["CL", "HD"]
    assert (lazer.custom_mode, lazer.player_id, lazer.score) == (3, 6, 900_000)
    assert [mod.acronym for mod in lazer.mods_json] == ["DT"]


async def test_top_plays_are_stable_only_while_off(
    mock_context: MockContext,
    mock_mysql: MockMySQLAdapter,
) -> None:
    mock_mysql.set_result("system_settings", 0)

    plays = await scores_service.get_top_plays(mock_context, 0, 0)

    assert plays == []
