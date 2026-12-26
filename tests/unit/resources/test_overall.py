"""Unit tests for the stable and lazer overall modes."""

from __future__ import annotations

import pytest
from pydantic import TypeAdapter

from soumetsu_api.constants import BoardMode
from soumetsu_api.constants import CustomMode
from soumetsu_api.constants import OverallMode
from soumetsu_api.resources.leaderboard import LeaderboardRepository
from soumetsu_api.resources.leaderboard import _build_leaderboard_key
from soumetsu_api.resources.scores import ScoresRepository
from soumetsu_api.resources.user_stats import UserStatsRepository
from soumetsu_api.services import scores as scores_service
from soumetsu_api.services._common import find_board
from soumetsu_api.utilities.mods import Mod
from soumetsu_api.utilities.mods import with_classic
from tests.conftest import MockContext
from tests.conftest import MockMySQLAdapter
from tests.conftest import MockRedisClient

STABLE_ROW = {
    "id": 7,
    "beatmap_md5": "a" * 32,
    "player_id": 5,
    "score": 12_000_000,
    "max_combo": 300,
    "full_combo": False,
    "mods": 8,
    "count_300": 200,
    "count_100": 3,
    "count_50": 0,
    "count_katus": 2,
    "count_gekis": 40,
    "count_misses": 1,
    "submitted_at": 1_700_000_000,
    "play_mode": 0,
    "completed": 3,
    "accuracy": 98.5,
    "pp": 150.0,
    "playtime": 90,
    "mods_json": None,
    "player_db_id": 5,
    "username": "u",
    "country": "GB",
}

LAZER_ROW = {
    "id": 7,
    "beatmap_md5": "a" * 32,
    "player_id": 6,
    "score": 900_000,
    "max_combo": 280,
    "lazer_mods": '[{"acronym": "HR"}]',
    "lazer_statistics": '{"great": 200, "ok": 3, "miss": 1}',
    "submitted_at": 1_700_000_100,
    "play_mode": 0,
    "accuracy": 0.99,
    "pp": 140,
    "passed": 1,
    "has_replay": 1,
    "player_db_id": 6,
    "username": "v",
    "country": "GB",
}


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


@pytest.mark.parametrize(
    ("asked", "mode"), [("0", 0), ("5", 5), ("6", 0), ("7", 1), ("8", 2)],
)
def test_the_old_overall_numbers_still_work(asked: str, mode: int) -> None:
    assert TypeAdapter(BoardMode).validate_python(asked) == mode


async def test_dodge_the_beat_maps_stay_on_stable(
    mock_context: MockContext, mock_mysql: MockMySQLAdapter
) -> None:
    mock_mysql.set_result("system_settings", 1)
    mock_mysql.set_result("FROM scores s", [STABLE_ROW])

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
        [{**player, "id": 5, "ranked_score": 9}, {**player, "id": 6, "ranked_score": 8}],
    )

    entries = await LeaderboardRepository(mock_mysql, MockRedisClient()).list_sorted(
        0, OverallMode.VANILLA, "score", limit=2, offset=2
    )

    assert [(e.id, e.global_rank, e.chosen_mode.ranked_score) for e in entries] == [
        (5, 3, 9),
        (6, 4, 8),
    ]


async def test_a_players_plays_on_a_map_mix_both_clients_best_first(
    mock_mysql: MockMySQLAdapter,
) -> None:
    mock_mysql.set_result(
        "FROM scores s",
        [STABLE_ROW, {**STABLE_ROW, "id": 6, "pp": 90.0}],
    )
    mock_mysql.set_result("FROM lazer_scores l", [{**LAZER_ROW, "id": 1_500_000_001}])
    mock_mysql.set_result(
        "SELECT id, standardised_score",
        [{"id": 7, "standardised_score": 950_000}, {"id": 6, "standardised_score": None}],
    )
    repository = ScoresRepository(mock_mysql)

    plays = await repository.list_player_beatmap_scores(
        "a" * 32, 5, 0, OverallMode.VANILLA
    )
    second_page = await repository.list_player_beatmap_scores(
        "a" * 32, 5, 0, OverallMode.VANILLA, limit=2, offset=2
    )

    assert [(p.id, p.score, p.custom_mode) for p in plays] == [
        (7, 950_000, 0),
        (1_500_000_001, 900_000, 3),
        (6, 12_000_000, 0),
    ]
    assert [p.id for p in second_page] == [6]


async def test_overall_board_tells_the_clients_apart(
    mock_mysql: MockMySQLAdapter,
) -> None:
    # The same id in both tables.
    mock_mysql.set_result(
        "ROW_NUMBER",
        [
            {"custom_mode": 0, "id": 7, "score": 950_000},
            {"custom_mode": 3, "id": 7, "score": 900_000},
        ],
    )
    mock_mysql.set_result("FROM scores s", [STABLE_ROW])
    mock_mysql.set_result("FROM lazer_scores l", [LAZER_ROW])

    stable, lazer = await ScoresRepository(mock_mysql).list_beatmap_scores(
        "a" * 32,
        0,
        OverallMode.VANILLA,
    )

    assert (stable.custom_mode, stable.player_id, stable.score) == (0, 5, 950_000)
    assert [mod.acronym for mod in stable.mods_json] == ["CL", "HD"]
    assert (lazer.custom_mode, lazer.player_id, lazer.score) == (3, 6, 900_000)
    assert [mod.acronym for mod in lazer.mods_json] == ["HR"]


async def test_overall_best_shows_stable_plays_as_the_board_does(
    mock_mysql: MockMySQLAdapter,
) -> None:
    beatmap = {
        "beatmap_id": 1,
        "beatmapset_id": 1,
        "song_name": "x",
        "difficulty": 5.0,
        "ranked": 2,
    }
    mock_mysql.set_result(
        "ROW_NUMBER",
        [{"custom_mode": 0, "id": 7, "standardised_score": 950_000}],
    )
    mock_mysql.set_result("FROM scores s", [{**STABLE_ROW, **beatmap}])

    (best,) = await ScoresRepository(mock_mysql).list_player_best(
        5,
        0,
        OverallMode.VANILLA,
    )

    assert best.score == 950_000
    assert [mod.acronym for mod in best.mods_json] == ["CL", "HD"]


def test_classic_is_added_to_a_sent_mod_list_once() -> None:
    sent = [Mod(acronym="DT", settings={"speed_change": 1.2})]

    assert with_classic(64, sent) == [Mod(acronym="CL"), *sent]
    assert with_classic(64, with_classic(64, sent)) == [Mod(acronym="CL"), *sent]


async def test_overall_recent_mixes_both_clients_newest_first(
    mock_mysql: MockMySQLAdapter,
) -> None:
    beatmap = {
        "beatmap_id": 1,
        "beatmapset_id": 1,
        "song_name": "x",
        "difficulty": 5.0,
        "ranked": 2,
    }
    mock_mysql.set_result(
        "recent_plays",
        [
            {"custom_mode": 3, "id": 1_500_000_001, "standardised_score": None},
            {"custom_mode": 0, "id": 7, "standardised_score": 950_000},
        ],
    )
    mock_mysql.set_result("FROM scores s", [{**STABLE_ROW, **beatmap}])
    mock_mysql.set_result(
        "FROM lazer_scores l",
        [{**LAZER_ROW, "id": 1_500_000_001, **beatmap}],
    )

    lazer, stable = await ScoresRepository(mock_mysql).list_player_recent(
        5,
        0,
        OverallMode.VANILLA,
    )

    assert (lazer.custom_mode, lazer.id) == (3, 1_500_000_001)
    assert (stable.custom_mode, stable.id, stable.score) == (0, 7, 950_000)
    assert [mod.acronym for mod in stable.mods_json] == ["CL", "HD"]


async def test_top_plays_are_stable_only_while_off(
    mock_context: MockContext, mock_mysql: MockMySQLAdapter,
) -> None:
    mock_mysql.set_result("system_settings", 0)

    plays = await scores_service.get_top_plays(mock_context, 0, 0)

    assert plays == []


async def test_overall_top_plays_name_the_player_and_client(
    mock_mysql: MockMySQLAdapter,
) -> None:
    beatmap = {
        "beatmap_id": 1,
        "beatmapset_id": 1,
        "song_name": "a - b [c]",
        "difficulty": 5.0,
        "ranked": 2,
    }
    mock_mysql.set_result(
        "ROW_NUMBER",
        [
            {"custom_mode": 1, "id": 7, "standardised_score": 1, "username": "u"},
            {"custom_mode": 4, "id": 7, "standardised_score": None, "username": "v"},
        ],
    )
    mock_mysql.set_result("FROM scores_relax", [{**STABLE_ROW, **beatmap}])
    mock_mysql.set_result("WHERE l.id IN", [{**LAZER_ROW, **beatmap}])

    plays = await ScoresRepository(mock_mysql).list_top_plays(
        0, OverallMode.RELAX, limit=50, offset=50,
    )

    assert [(p.username, p.custom_mode, p.pp) for p in plays] == [
        ("u", 1, 150.0),
        ("v", 4, 140.0),
    ]
