"""Unit tests for the stable and lazer overall modes."""

from __future__ import annotations

import pytest

from soumetsu_api.constants import OverallMode
from soumetsu_api.resources.leaderboard import _build_leaderboard_key
from soumetsu_api.resources.scores import ScoresRepository
from soumetsu_api.services import leaderboard as leaderboard_service
from soumetsu_api.services import scores as scores_service
from soumetsu_api.utilities.mods import Mod
from soumetsu_api.utilities.mods import with_classic
from tests.conftest import MockContext
from tests.conftest import MockMySQLAdapter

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


@pytest.mark.parametrize("setting", [0, None])
async def test_overall_modes_are_refused_while_off(
    mock_context: MockContext,
    mock_mysql: MockMySQLAdapter,
    setting: int | None,
) -> None:
    mock_mysql.set_result("system_settings", setting)

    ranking = await leaderboard_service.get_global(mock_context, 0, 6)
    best = await scores_service.get_player_best(mock_context, 5, 0, 6)
    board = await scores_service.get_beatmap_scores(mock_context, "a" * 32, 0, 6)

    assert ranking == leaderboard_service.LeaderboardError.INVALID_CUSTOM_MODE
    assert best == scores_service.ScoreError.INVALID_CUSTOM_MODE
    assert board == scores_service.ScoreError.INVALID_CUSTOM_MODE


async def test_overall_ranking_only_sorts_by_pp(
    mock_context: MockContext, mock_mysql: MockMySQLAdapter
) -> None:
    mock_mysql.set_result("system_settings", 1)

    result = await leaderboard_service.get_global(mock_context, 0, 6, sort="score")

    assert result == leaderboard_service.LeaderboardError.INVALID_CUSTOM_MODE


async def test_dodge_the_beat_maps_are_not_merged(
    mock_context: MockContext, mock_mysql: MockMySQLAdapter
) -> None:
    mock_mysql.set_result("system_settings", 1)

    result = await scores_service.get_beatmap_scores(
        mock_context,
        "a" * 32,
        2,
        6,
        dodge_the_beat=True,
    )

    assert result == scores_service.ScoreError.INVALID_CUSTOM_MODE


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


async def test_overall_top_plays_are_refused_while_off(
    mock_context: MockContext, mock_mysql: MockMySQLAdapter,
) -> None:
    mock_mysql.set_result("system_settings", 0)

    plays = await scores_service.get_top_plays(mock_context, 0, 6)

    assert plays == scores_service.ScoreError.INVALID_CUSTOM_MODE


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
