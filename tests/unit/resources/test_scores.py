"""Unit tests for the scores repository."""

from __future__ import annotations

import pytest

from soumetsu_api.constants import CustomMode
from soumetsu_api.constants import is_valid_custom_mode
from soumetsu_api.constants import stats_params
from soumetsu_api.resources import scores
from soumetsu_api.resources.leaderboard import _build_leaderboard_key
from soumetsu_api.services import scores as scores_service
from soumetsu_api.utilities.grades import stable_grade
from soumetsu_api.utilities.mods import Mod
from soumetsu_api.utilities.mods import OsuMods
from tests.conftest import BEATMAP_COLUMNS
from tests.conftest import LAZER_ROW
from tests.conftest import STABLE_ROW
from tests.conftest import MockContext
from tests.conftest import MockMySQLAdapter

LAZER_MODES = [
    (CustomMode.LAZER, 0),
    (CustomMode.LAZER_RELAX, 1),
    (CustomMode.LAZER_AUTOPILOT, 2),
]

LAZER_ID = LAZER_ROW["id"]


def score_of(row: dict, client: int = 0) -> scores.ScoreData:
    return scores.ScoreData(**scores.score_row_to_data(row, client))


def test_a_lazer_play_comes_in_stables_shape() -> None:
    score = score_of(LAZER_ROW)

    assert score.score == 900_000
    assert score.accuracy == 98.75
    assert (score.count_300, score.count_misses) == (250, 1)
    assert not score.full_combo
    assert score.mods == 64
    assert score.playback_rate == 1.3
    assert score.completed == 3
    assert score.has_replay is True
    assert not score.is_stable


def test_lazer_mods_keep_their_settings() -> None:
    sent = '[{"acronym": "DA", "settings": {"approach_rate": 11}}]'

    score = score_of({**LAZER_ROW, "mods": sent})

    assert score.mods == 0
    assert score.mods_json == [Mod(acronym="DA", settings={"approach_rate": 11})]


def test_a_failed_lazer_play_is_not_completed() -> None:
    assert score_of({**LAZER_ROW, "status": 1}).completed == 0


def test_a_stable_play_keeps_what_the_client_sent() -> None:
    score = score_of(STABLE_ROW)

    assert score.score == 12_000_000
    assert (score.count_gekis, score.count_katus) == (40, 2)
    assert score.mods == 8
    # The list in the row was made from the bits.
    assert score.mods_json is None
    assert score.custom_mode is None
    assert score.is_stable


def test_a_mod_list_from_the_patcher_is_shown() -> None:
    sent = '[{"acronym": "CL"}, {"acronym": "DT", "settings": {"speed_change": 1.2}}]'

    score = score_of({**STABLE_ROW, "mods": sent, "legacy_mods": 64})

    assert [mod.acronym for mod in score.mods_json] == ["CL", "DT"]
    assert score.playback_rate == 1.2


@pytest.mark.parametrize(
    ("converted", "shown"), [(950_000, 950_000), (None, 12_000_000)],
)
def test_beside_lazer_a_stable_play_has_lazers_score_and_classic(
    converted: int | None, shown: int,
) -> None:
    score = score_of({**STABLE_ROW, "total_score": converted, "variant": 1}, client=2)

    assert score.score == shown
    assert [mod.acronym for mod in score.mods_json] == ["CL", "HD"]
    assert score.custom_mode == 1
    assert score_of({**LAZER_ROW, "variant": 1}, client=2).custom_mode == 4


class RecordingMySQL(MockMySQLAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.values: list[dict] = []

    async def fetch_one(self, query, values=None):
        self.values.append(values)
        return await super().fetch_one(query, values)

    async def fetch_all(self, query, values=None):
        self.values.append(values)
        return await super().fetch_all(query, values)


class TestRepository:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(("custom_mode", "variant"), LAZER_MODES)
    async def test_best_plays_carry_their_beatmap(
        self, custom_mode: CustomMode, variant: int,
    ) -> None:
        mysql = RecordingMySQL()
        mysql.set_result("s.client = 1", [{**LAZER_ROW, **BEATMAP_COLUMNS}])

        best = await scores.ScoresRepository(mysql).list_player_best(5, 0, custom_mode)

        assert [(s.id, s.beatmap_id, s.pp) for s in best] == [(LAZER_ID, 1, 140.0)]
        assert mysql.values[0]["variant"] == variant

    @pytest.mark.asyncio
    @pytest.mark.parametrize("custom_mode", [m for m, _ in LAZER_MODES])
    @pytest.mark.parametrize("method", ["list_player_firsts", "list_player_pinned"])
    async def test_lazer_has_no_firsts_or_pins(
        self, mock_mysql: MockMySQLAdapter, method: str, custom_mode: CustomMode,
    ) -> None:
        repository = scores.ScoresRepository(mock_mysql)

        assert await getattr(repository, method)(5, 0, custom_mode) == []


@pytest.mark.asyncio
async def test_lazer_scores_cannot_be_pinned(
    mock_context: MockContext, mock_mysql: MockMySQLAdapter,
) -> None:
    mock_mysql.set_result("FROM scores_new", LAZER_ROW)

    result = await scores_service.pin_score(mock_context, 5, LAZER_ID)

    assert result == scores_service.ScoreError.INVALID_CUSTOM_MODE


@pytest.mark.parametrize(
    ("custom_mode", "prefix"),
    [
        (CustomMode.LAZER, "ripple:leaderboard_lazer"),
        (CustomMode.LAZER_RELAX, "ripple:leaderboard_lazer_relax"),
        (CustomMode.LAZER_AUTOPILOT, "ripple:leaderboard_lazer_ap"),
    ],
)
def test_lazer_leaderboard_keys(custom_mode: CustomMode, prefix: str) -> None:
    assert _build_leaderboard_key(custom_mode, 3) == f"{prefix}:mania"
    assert _build_leaderboard_key(custom_mode, 0, "GB") == f"{prefix}:std:gb"


@pytest.mark.parametrize(("custom_mode", "variant"), LAZER_MODES)
def test_lazer_variants_have_their_own_stats_rows(
    custom_mode: CustomMode,
    variant: int,
) -> None:
    assert stats_params(3, custom_mode) == {"client": 1, "variant": variant, "mode": 3}


def test_custom_mode_range() -> None:
    assert is_valid_custom_mode(5)
    assert not is_valid_custom_mode(6)


DETAIL_COLUMNS = {
    "rank": "S",
    "ranked_mods": 1,
    "beatmap_id": 7,
    "beatmap_set_id": 70,
    "song_name": "Artist - Title [Insane]",
    "creator": "Mapper",
    "stars": 5.4,
    "beatmap_mode": 0,
    "beatmap_ranked": 2,
    "dodge_the_beat": 0,
    "privileges": 7,
    "latest_activity": 1_700_000_500,
}
LAZER_DETAIL = {**LAZER_ROW, **DETAIL_COLUMNS}
STABLE_DETAIL = {
    **STABLE_ROW,
    **DETAIL_COLUMNS,
    "mods": '[{"acronym": "HD"}, {"acronym": "DT"}]',
    "legacy_mods": int(OsuMods.HD | OsuMods.DT),
    "statistics": '{"great": 480, "ok": 15, "meh": 3, "miss": 2, "geki": 90, "katu": 8}',
}
DETAIL_QUERY = "mu.username AS creator"
RANK_QUERY = "COUNT(*)"


def test_a_lazer_plays_page_has_its_own_mods_and_statistics() -> None:
    detail = scores.detail_row_to_data(LAZER_DETAIL)

    assert not detail.is_stable
    assert detail.statistics == {"great": 250, "ok": 10, "meh": 2, "miss": 1}
    assert detail.mods == [{"acronym": "DT", "settings": {"speed_change": 1.3}}]
    assert detail.accuracy == 98.75
    assert detail.has_replay
    assert detail.beatmap is not None
    assert detail.beatmap.beatmapset_id == 70
    assert detail.player.last_active == 1_700_000_500


def test_a_play_on_a_deleted_map_has_no_beatmap() -> None:
    detail = scores.detail_row_to_data({**LAZER_DETAIL, "beatmap_set_id": None})

    assert detail.beatmap is None


class TestDetail:
    @pytest.mark.asyncio
    async def test_hides_restricted_players(
        self, mock_mysql: MockMySQLAdapter, mock_context: MockContext,
    ) -> None:
        mock_mysql.set_result(DETAIL_QUERY, {**LAZER_DETAIL, "privileges": 2})

        result = await scores_service.get_score_detail(mock_context, LAZER_ID)

        assert result == scores_service.ScoreError.SCORE_NOT_FOUND

    @pytest.mark.asyncio
    async def test_unknown_score_is_not_found(self, mock_context: MockContext) -> None:
        result = await scores_service.get_score_detail(mock_context, LAZER_ID)

        assert result == scores_service.ScoreError.SCORE_NOT_FOUND

    @pytest.mark.asyncio
    async def test_rank_is_one_past_the_players_ahead(
        self, mock_mysql: MockMySQLAdapter, mock_context: MockContext,
    ) -> None:
        mock_mysql.set_result(DETAIL_QUERY, LAZER_DETAIL)
        mock_mysql.set_result("SELECT client, variant", {"client": 1, "variant": 0})
        mock_mysql.set_result(RANK_QUERY, 4)

        result = await scores_service.get_score_detail(mock_context, LAZER_ID)

        assert not isinstance(result, scores_service.ScoreError)
        assert result.global_rank == 5

    @pytest.mark.asyncio
    async def test_no_rank_when_not_the_players_best(
        self, mock_mysql: MockMySQLAdapter, mock_context: MockContext,
    ) -> None:
        mock_mysql.set_result(DETAIL_QUERY, LAZER_DETAIL)

        result = await scores_service.get_score_detail(mock_context, LAZER_ID)

        assert not isinstance(result, scores_service.ScoreError)
        assert result.global_rank is None


def test_a_stable_plays_page_matches_lazers() -> None:
    detail = scores.detail_row_to_data(STABLE_DETAIL)

    assert detail.is_stable
    assert detail.accuracy == 98.5
    assert detail.passed
    assert detail.has_replay
    assert detail.statistics == {"great": 480, "ok": 15, "meh": 3, "miss": 2}
    assert [m["acronym"] for m in detail.mods] == ["CL", "HD", "DT"]
    assert detail.mods[2]["settings"] == {"speed_change": 1.5}
    assert detail.mods[1]["settings"] is None


def test_a_stable_plays_page_shows_the_patchers_mods_untouched() -> None:
    sent = (
        '[{"acronym": "CL"}, {"acronym": "DT", '
        '"settings": {"speed_change": 1.3, "adjust_pitch": false}}]'
    )

    detail = scores.detail_row_to_data({**STABLE_DETAIL, "mods": sent})

    assert detail.mods == [
        {"acronym": "CL", "settings": None},
        {"acronym": "DT", "settings": {"speed_change": 1.3, "adjust_pitch": False}},
    ]


@pytest.mark.parametrize(
    ("status", "passed", "has_replay"),
    [(3, True, True), (2, True, False), (0, False, False)],
)
def test_only_a_stable_best_has_a_replay(
    status: int, passed: bool, has_replay: bool,
) -> None:
    detail = scores.detail_row_to_data({**STABLE_DETAIL, "status": status})

    assert (detail.passed, detail.has_replay) == (passed, has_replay)


COUNTS = {
    "count_300": 480,
    "count_100": 15,
    "count_50": 3,
    "count_katus": 8,
    "count_gekis": 90,
    "count_misses": 2,
}


@pytest.mark.parametrize(
    ("play_mode", "statistics"),
    [
        (1, {"great": 480, "ok": 15, "miss": 2}),
        (
            2,
            {
                "great": 480,
                "large_tick_hit": 15,
                "small_tick_hit": 3,
                "small_tick_miss": 8,
                "miss": 2,
            },
        ),
        (
            3,
            {"perfect": 90, "great": 480, "good": 8, "ok": 15, "meh": 3, "miss": 2},
        ),
    ],
)
def test_stable_statistics_per_mode(play_mode: int, statistics: dict) -> None:
    assert scores.stable_statistics({**COUNTS, "play_mode": play_mode}) == statistics


@pytest.mark.parametrize(
    ("play_mode", "mods", "counts", "completed", "grade"),
    [
        (0, 0, (100, 0, 0, 0, 0, 0), 3, "X"),
        (0, int(OsuMods.HD), (100, 0, 0, 0, 0, 0), 3, "XH"),
        (0, int(OsuMods.FL), (95, 5, 0, 0, 0, 0), 3, "SH"),
        (0, 0, (95, 5, 0, 0, 0, 0), 3, "S"),
        (0, 0, (95, 0, 5, 0, 0, 0), 3, "A"),
        (0, 0, (95, 4, 0, 0, 0, 1), 3, "A"),
        (0, 0, (85, 15, 0, 0, 0, 0), 3, "A"),
        (0, 0, (75, 25, 0, 0, 0, 0), 3, "B"),
        (0, 0, (85, 10, 0, 0, 0, 5), 3, "B"),
        (0, 0, (65, 35, 0, 0, 0, 0), 3, "C"),
        (0, 0, (50, 50, 0, 0, 0, 0), 3, "D"),
        (0, 0, (0, 0, 0, 0, 0, 0), 3, "D"),
        (0, 0, (100, 0, 0, 0, 0, 0), 0, "F"),
        (0, 0, (100, 0, 0, 0, 0, 0), 1, "F"),
        (1, 0, (100, 0, 0, 0, 0, 0), 2, "X"),
        (1, 0, (95, 5, 0, 0, 0, 0), 2, "S"),
        (2, 0, (100, 0, 0, 0, 0, 0), 3, "X"),
        (2, int(OsuMods.HD), (990, 0, 0, 0, 0, 5), 3, "SH"),
        (2, 0, (950, 0, 0, 0, 0, 50), 3, "A"),
        (2, 0, (910, 0, 0, 0, 0, 90), 3, "B"),
        (2, 0, (860, 0, 0, 0, 0, 140), 3, "C"),
        (2, 0, (500, 0, 0, 0, 0, 500), 3, "D"),
        (3, 0, (100, 0, 0, 0, 0, 0), 3, "X"),
        (3, int(OsuMods.FL), (100, 0, 0, 0, 100, 0), 3, "XH"),
        (3, 0, (96, 4, 0, 0, 0, 0), 3, "S"),
        (3, 0, (90, 10, 0, 0, 0, 0), 3, "A"),
        (3, 0, (70, 30, 0, 0, 0, 0), 3, "C"),
        (3, 0, (50, 50, 0, 0, 0, 0), 3, "D"),
    ],
)
def test_stable_grade(
    play_mode: int,
    mods: int,
    counts: tuple[int, int, int, int, int, int],
    completed: int,
    grade: str,
) -> None:
    # counts: 300, 100, 50, katus, gekis, misses
    c300, c100, c50, katus, gekis, misses = counts

    assert (
        stable_grade(play_mode, mods, c300, c100, c50, katus, gekis, misses, completed)
        == grade
    )


class TestBeatmapBoard:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("custom_mode", "dodge_the_beat", "order"),
        [
            (0, False, "ORDER BY s.pp DESC, s.ended_at ASC, s.id ASC"),
            (
                0,
                True,
                "ORDER BY ROUND(s.accuracy * 100, 4) DESC, s.legacy_total_score ASC",
            ),
            (6, False, "ORDER BY s.total_score DESC, s.ended_at ASC"),
            (7, False, "ORDER BY s.pp DESC, s.total_score DESC"),
        ],
    )
    async def test_each_board_has_its_order(
        self, custom_mode: int, dodge_the_beat: bool, order: str,
    ) -> None:
        mysql = MockMySQLAdapter()
        mysql.set_result(order, [STABLE_ROW])

        board = await scores.ScoresRepository(mysql).list_beatmap_scores(
            "a" * 32, 2, custom_mode, dodge_the_beat=dodge_the_beat,
        )

        assert [s.player.username for s in board] == ["u"]


class TestDodgeTheBeatGrade:
    ROW = {
        **STABLE_DETAIL,
        "play_mode": 2,
        "rank": "D",
        "mods": "[]",
        "legacy_mods": 0,
        "statistics": '{"great": 0, "small_tick_miss": 5, "miss": 95}',
        "accuracy": 1.0,
    }

    def test_a_perfect_dodge_is_graded_as_one_and_shows_the_avoided_objects(
        self,
    ) -> None:
        detail = scores.detail_row_to_data({**self.ROW, "dodge_the_beat": 1})

        assert detail.rank == "X"
        assert detail.statistics["great"] == 95
        assert detail.statistics["miss"] == 0

    def test_the_same_counts_on_another_map_keep_their_grade(self) -> None:
        detail = scores.detail_row_to_data(self.ROW)

        assert detail.rank == "D"
        assert detail.statistics["miss"] == 95
