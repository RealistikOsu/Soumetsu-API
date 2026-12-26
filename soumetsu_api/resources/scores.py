from __future__ import annotations

import asyncio
import json
import time as time_module

from pydantic import BaseModel
from pydantic import TypeAdapter
from pydantic import computed_field
from pydantic import field_validator

from soumetsu_api.adapters.mysql import ImplementsMySQL
from soumetsu_api.constants import OVERALL_VARIANTS
from soumetsu_api.constants import LAZER_VARIANTS
from soumetsu_api.constants import CustomMode
from soumetsu_api.constants import custom_mode_of
from soumetsu_api.resources.ranked_play import stars_for
from soumetsu_api.utilities import lazer
from soumetsu_api.utilities.grades import stable_grade
from soumetsu_api.utilities.mods import Mod
from soumetsu_api.utilities.mods import OsuMods
from soumetsu_api.utilities.mods import mods_from_score
from soumetsu_api.utilities.mods import score_rate
from soumetsu_api.utilities.mods import with_classic

SCORE_TABLES = ["scores", "scores_relax", "scores_ap"]
DIFFICULTY_COLUMNS = [
    "difficulty_std",
    "difficulty_taiko",
    "difficulty_ctb",
    "difficulty_mania",
]


LAZER_SCORE_COLUMNS = """l.id, l.beatmap_md5, l.user_id AS player_id, l.total_score AS score,
       l.max_combo, CAST(l.mods AS CHAR) AS lazer_mods,
       CAST(l.statistics AS CHAR) AS lazer_statistics,
       CAST(UNIX_TIMESTAMP(l.ended_at) AS SIGNED) AS submitted_at,
       l.ruleset_id AS play_mode, l.accuracy, l.pp, l.passed, l.has_replay"""


# Lazer lists NC and DC on their own, where stable sets DT and HT beside them.
_LAZER_NAMES = {"DT": ["DT", "NC"], "HT": ["HT", "DC"]}
# Mods that come with the board or the client, or that don't change pp, are left out when mods are matched.
_IGNORED_MODS = ["CL", "RX", "AP", "SD", "PF"]
_IGNORED_BITS = int(OsuMods.RX | OsuMods.AP | OsuMods.SD | OsuMods.PF | OsuMods.NC)


def _no_other_mods(column: str, mods: list[str]) -> str:
    allowed = _IGNORED_MODS + [name for mod in mods for name in _LAZER_NAMES.get(mod, [mod])]
    # An empty or missing list has no acronyms to compare, which is NULL.
    return f""" AND COALESCE(JSON_CONTAINS('{json.dumps(allowed)}',
                                JSON_EXTRACT({column}, '$[*].acronym')), 1)"""


def _stable_mods_filter(mods: list[str] | None) -> str:
    """Keeps plays with exactly these mods, so an empty list keeps the ones without any."""
    if mods is None:
        return ""
    bits = int(sum(OsuMods[mod] for mod in set(mods)))
    # The bits have no place for lazer's mods, like DA, which only the list shows.
    return f" AND s.mods & ~{_IGNORED_BITS} = {bits}{_no_other_mods('s.mods_json', mods)}"


def _lazer_mods_filter(mods: list[str] | None) -> str:
    if mods is None:
        return ""
    wanted = "".join(
        f""" AND JSON_OVERLAPS(JSON_EXTRACT(l.mods, '$[*].acronym'),
                               '{json.dumps(_LAZER_NAMES.get(mod, [mod]))}')"""
        for mod in mods
    )
    return wanted + _no_other_mods("l.mods", mods)


def lazer_score_row_to_data(row: dict) -> dict:
    mods = row.pop("lazer_mods")
    counts = lazer.legacy_counts(row["play_mode"], row.pop("lazer_statistics"))
    return {
        **row,
        **counts,
        "full_combo": counts["count_misses"] == 0,
        "mods": lazer.legacy_mod_bits(mods),
        # The bits lose lazer-only mods and their settings, like DA's values.
        "mods_json": mods,
        "accuracy": float(row["accuracy"]) * 100,
        "pp": float(row["pp"]),
        "completed": 3 if row.pop("passed") else 0,
        "has_replay": bool(row["has_replay"]),
        "playtime": 0,
    }


def _lazer_beatmap_columns(mode: int) -> str:
    return f"""b.beatmap_id, b.beatmapset_id, b.song_name,
       b.{DIFFICULTY_COLUMNS[mode]} AS difficulty, b.ranked"""


def _lazer_top_plays_select(
    mode: int, key: str = "", extra_columns: str = "", mods: list[str] | None = None,
) -> str:
    # Walks idx_lazer_scores_top in pp order and stops at the page, instead of ranking every score first.
    return f"""SELECT STRAIGHT_JOIN {LAZER_SCORE_COLUMNS}, {_lazer_beatmap_columns(mode)},
                      u.username{extra_columns}
               FROM lazer_scores l FORCE INDEX (idx_lazer_scores_top)
               INNER JOIN beatmaps b ON l.beatmap_md5 = b.beatmap_md5
               INNER JOIN users u ON l.user_id = u.id
               WHERE l.ruleset_id = :mode{key} AND l.variant = :variant{key}
                 AND l.ranked_mods = 1 AND l.passed = 1 AND l.pp > 0
                 AND b.ranked IN (2, 3) AND u.privileges & 1 > 0{_lazer_mods_filter(mods)}
                 AND NOT EXISTS (
                     SELECT 1 FROM lazer_scores l2
                     WHERE l2.user_id = l.user_id AND l2.beatmap_md5 = l.beatmap_md5
                       AND l2.ruleset_id = l.ruleset_id AND l2.variant = l.variant
                       AND l2.ranked_mods = 1 AND l2.passed = 1
                       AND (l2.pp > l.pp OR (l2.pp = l.pp AND l2.id > l.id))
                 )
               ORDER BY l.pp DESC, l.id DESC"""


class ScoreData(BaseModel):
    id: int
    beatmap_md5: str
    player_id: int
    score: int
    max_combo: int
    full_combo: bool
    mods: int
    count_300: int
    count_100: int
    count_50: int
    count_katus: int
    count_gekis: int
    count_misses: int
    submitted_at: int
    play_mode: int
    completed: int
    accuracy: float
    pp: float
    playtime: int
    # The patcher's own mod list, when the score came with one.
    mods_json: list[Mod] | None = None
    # Only lazer rows know this; stable scores keep a replay by their completed flag instead.
    has_replay: bool | None = None
    # In an overall list, the mode of the table the score is in, as stable and lazer ids overlap.
    custom_mode: int | None = None

    @field_validator("mods_json", mode="before")
    @classmethod
    def _decode_mods_json(cls, value: object) -> object:
        # The driver returns a JSON column as text.
        return json.loads(value) if isinstance(value, (str, bytes)) else value

    @computed_field
    @property
    def playback_rate(self) -> float:
        return score_rate(self.mods, self.mods_json)


class ScoreWithBeatmap(ScoreData):
    beatmap_id: int
    beatmapset_id: int
    song_name: str
    difficulty: float
    ranked: int


class ScorePlayer(BaseModel):
    player_id: int
    username: str
    country: str


class ScoreWithPlayer(ScoreData):
    player: ScorePlayer


class ScoreTopPlay(ScoreWithBeatmap):
    username: str


class ScoreTopPlayWithMode(ScoreTopPlay):
    custom_mode: int = 0


class LazerScoreBeatmapData(BaseModel):
    beatmap_id: int
    beatmapset_id: int
    song_name: str
    creator: str | None
    stars: float
    mode: int
    ranked: int


class LazerScorePlayerData(BaseModel):
    id: int
    username: str
    country: str
    privileges: int
    last_active: int


class LazerScoreDetailData(BaseModel):
    id: int
    variant: int
    play_mode: int
    score: int
    accuracy: float
    max_combo: int
    pp: float
    rank: str
    passed: bool
    submitted_at: int
    has_replay: bool
    ranked_mods: bool
    mods: list[dict]
    statistics: dict[str, int]
    beatmap_md5: str
    beatmap: LazerScoreBeatmapData | None
    player: LazerScorePlayerData


def lazer_detail_row_to_data(row: dict) -> LazerScoreDetailData:
    beatmap = None
    if row["beatmap_set_id"] is not None:
        beatmap = LazerScoreBeatmapData(
            beatmap_id=row["beatmap_id"],
            beatmapset_id=row["beatmap_set_id"],
            song_name=row["song_name"],
            creator=row["creator"],
            stars=float(row["stars"]),
            mode=row["beatmap_mode"],
            ranked=row["beatmap_ranked"],
        )

    return LazerScoreDetailData(
        id=row["id"],
        variant=row["variant"],
        play_mode=row["play_mode"],
        score=row["score"],
        accuracy=float(row["accuracy"]) * 100,
        max_combo=row["max_combo"],
        pp=float(row["pp"]),
        rank=row["rank"],
        passed=bool(row["passed"]),
        submitted_at=row["submitted_at"],
        has_replay=bool(row["has_replay"]),
        ranked_mods=bool(row["ranked_mods"]),
        mods=json.loads(row["lazer_mods"]),
        statistics=json.loads(row["lazer_statistics"]),
        beatmap_md5=row["beatmap_md5"],
        beatmap=beatmap,
        player=LazerScorePlayerData(
            id=row["player_id"],
            username=row["username"],
            country=row["country"],
            privileges=row["privileges"],
            last_active=row["latest_activity"],
        ),
    )


def stable_statistics(row: dict) -> dict[str, int]:
    match row["play_mode"]:
        case 1:
            return {
                "great": row["count_300"],
                "ok": row["count_100"],
                "miss": row["count_misses"],
            }
        case 2:
            return {
                "great": row["count_300"],
                "large_tick_hit": row["count_100"],
                "small_tick_hit": row["count_50"],
                "small_tick_miss": row["count_katus"],
                "miss": row["count_misses"],
            }
        case 3:
            return {
                "perfect": row["count_gekis"],
                "great": row["count_300"],
                "good": row["count_katus"],
                "ok": row["count_100"],
                "meh": row["count_50"],
                "miss": row["count_misses"],
            }
        case _:
            return {
                "great": row["count_300"],
                "ok": row["count_100"],
                "meh": row["count_50"],
                "miss": row["count_misses"],
            }


_MODS = TypeAdapter(list[Mod])


def avoided_counts(row: dict) -> dict:
    """A dodge the beat play with the objects the player avoided as the ones they hit, which is how the game
    shows it, so the grade and statistics agree with the accuracy that is stored for it."""
    return {
        **row,
        "count_300": row["count_misses"],
        "count_100": 0,
        "count_50": row["count_katus"],
        "count_katus": row["count_50"],
        "count_misses": row["count_300"] + row["count_100"],
    }


def stable_detail_row_to_data(row: dict, custom_mode: int) -> LazerScoreDetailData:
    if row.get("dodge_the_beat") and row["play_mode"] == 2:
        row = avoided_counts(row)

    beatmap = None
    if row["beatmap_set_id"] is not None:
        beatmap = LazerScoreBeatmapData(
            beatmap_id=row["beatmap_id"],
            beatmapset_id=row["beatmap_set_id"],
            song_name=row["song_name"],
            creator=row["creator"],
            stars=float(row["stars"]),
            mode=row["beatmap_mode"],
            ranked=row["beatmap_ranked"],
        )

    if row["mods_json"] is not None:
        mods = [mod.model_dump() for mod in _MODS.validate_json(row["mods_json"])]
    else:
        mods = []
        for mod in mods_from_score(row["mods"]):
            settings = mod.settings
            if settings is not None:
                settings = {"speed_change": settings["speed_change"]}
            mods.append({"acronym": mod.acronym, "settings": settings})

    return LazerScoreDetailData(
        id=row["id"],
        variant=custom_mode,
        play_mode=row["play_mode"],
        score=row["score"],
        accuracy=float(row["accuracy"]),
        max_combo=row["max_combo"],
        pp=float(row["pp"]),
        rank=stable_grade(
            row["play_mode"],
            row["mods"],
            row["count_300"],
            row["count_100"],
            row["count_50"],
            row["count_katus"],
            row["count_gekis"],
            row["count_misses"],
            row["completed"],
        ),
        passed=row["completed"] >= 2,
        submitted_at=row["submitted_at"],
        has_replay=row["completed"] == 3,
        ranked_mods=True,
        mods=mods,
        statistics=stable_statistics(row),
        beatmap_md5=row["beatmap_md5"],
        beatmap=beatmap,
        player=LazerScorePlayerData(
            id=row["player_id"],
            username=row["username"],
            country=row["country"],
            privileges=row["privileges"],
            last_active=row["latest_activity"],
        ),
    )


def board_order(dodge_the_beat: bool, newest_first: bool = False) -> str:
    # A dodge the beat map stores the share of it that was avoided as the accuracy, which is rounded because the
    # column is a single precision float. A tie goes to the lower score, then whoever got there first.
    if dodge_the_beat:
        return "ROUND(s.accuracy, 4) DESC, s.score ASC, s.time ASC, s.id ASC"
    return "s.pp DESC, s.id DESC" if newest_first else "s.pp DESC"


def stable_board_row_to_score(row: dict) -> ScoreWithPlayer:
    return ScoreWithPlayer(
        id=row["id"],
        beatmap_md5=row["beatmap_md5"],
        player_id=row["player_id"],
        score=row["score"],
        max_combo=row["max_combo"],
        full_combo=row["full_combo"],
        mods=row["mods"],
        count_300=row["count_300"],
        count_100=row["count_100"],
        count_50=row["count_50"],
        count_katus=row["count_katus"],
        count_gekis=row["count_gekis"],
        count_misses=row["count_misses"],
        submitted_at=row["submitted_at"],
        play_mode=row["play_mode"],
        completed=row["completed"],
        accuracy=row["accuracy"],
        pp=row["pp"],
        playtime=row["playtime"],
        mods_json=row["mods_json"],
        player=ScorePlayer(
            player_id=row["player_db_id"],
            username=row["username"],
            country=row["country"],
        ),
    )


def lazer_board_row_to_score(row: dict) -> ScoreWithPlayer:
    data = lazer_score_row_to_data(dict(row))
    return ScoreWithPlayer(
        **data,
        player=ScorePlayer(
            player_id=data["player_db_id"],
            username=data["username"],
            country=data["country"],
        ),
    )


def overall_board_order(variant: int) -> str:
    # As on lazer's boards, vanilla ranks by score and relax and autopilot by pp. A tie goes to whoever got
    # there first.
    key = "score DESC" if variant == 0 else "pp DESC, score DESC"
    return f"{key}, submitted_at ASC, id ASC"


class ScoresRepository:
    __slots__ = ("_mysql",)

    def __init__(self, mysql: ImplementsMySQL) -> None:
        self._mysql = mysql

    def _get_table(self, custom_mode: int) -> str:
        return SCORE_TABLES[custom_mode]

    # Queries for one player's scores use NO_INDEX_MERGE: otherwise MySQL intersects the single-column
    # userid, play_mode and completed indexes, which scans far more rows than walking the player's own
    # (userid, play_mode, ...) indexes and made profile lists take most of a second.

    async def find_by_id(self, score_id: int) -> ScoreData | None:
        custom_mode = custom_mode_of(score_id)
        if custom_mode == CustomMode.LAZER:
            return await self._find_lazer_by_id(score_id)

        table = self._get_table(custom_mode)
        query = f"""
            SELECT id, beatmap_md5, userid as player_id, score, max_combo,
                   full_combo, mods, 300_count as count_300,
                   100_count as count_100, 50_count as count_50,
                   katus_count as count_katus, gekis_count as count_gekis,
                   misses_count as count_misses, time as submitted_at, play_mode,
                   completed, accuracy, pp, playtime, mods_json
            FROM {table}
            WHERE id = :score_id
        """
        row = await self._mysql.fetch_one(query, {"score_id": score_id})
        if not row:
            return None

        return ScoreData(**row)

    async def _find_lazer_by_id(self, score_id: int) -> ScoreData | None:
        row = await self._mysql.fetch_one(
            f"SELECT {LAZER_SCORE_COLUMNS} FROM lazer_scores l WHERE l.id = :id",
            {"id": score_id},
        )
        return ScoreData(**lazer_score_row_to_data(dict(row))) if row else None

    async def find_lazer_detail(self, score_id: int) -> LazerScoreDetailData | None:
        row = await self._mysql.fetch_one(
            f"""SELECT l.id, l.variant, l.ruleset_id AS play_mode, l.total_score AS score,
                       l.accuracy, l.max_combo, l.pp, l.`rank`, l.passed, l.has_replay,
                       l.ranked_mods, l.beatmap_md5, l.beatmap_id, l.user_id AS player_id,
                       CAST(UNIX_TIMESTAMP(l.ended_at) AS SIGNED) AS submitted_at,
                       CAST(l.mods AS CHAR) AS lazer_mods,
                       CAST(l.statistics AS CHAR) AS lazer_statistics,
                       u.username, u.country, u.privileges, u.latest_activity,
                       b.beatmapset_id AS beatmap_set_id, b.song_name, b.mode AS beatmap_mode,
                       b.ranked AS beatmap_ranked, mu.username AS creator,
                       {stars_for("l.ruleset_id")} AS stars
                FROM lazer_scores l
                INNER JOIN users u ON u.id = l.user_id
                LEFT JOIN beatmaps b ON b.beatmap_id = l.beatmap_id AND b.ranked != -1
                LEFT JOIN users mu ON mu.id = b.mapper_id
                WHERE l.id = :id""",
            {"id": score_id},
        )
        return lazer_detail_row_to_data(dict(row)) if row else None

    async def find_stable_detail(self, score_id: int) -> LazerScoreDetailData | None:
        custom_mode = custom_mode_of(score_id)
        table = self._get_table(custom_mode)
        row = await self._mysql.fetch_one(
            f"""SELECT s.id, s.beatmap_md5, s.userid AS player_id, s.score, s.max_combo,
                       s.mods, s.300_count AS count_300, s.100_count AS count_100,
                       s.50_count AS count_50, s.katus_count AS count_katus,
                       s.gekis_count AS count_gekis, s.misses_count AS count_misses,
                       s.time AS submitted_at, s.play_mode, s.completed, s.accuracy,
                       s.pp, s.mods_json,
                       u.username, u.country, u.privileges, u.latest_activity,
                       b.beatmap_id, b.beatmapset_id AS beatmap_set_id, b.song_name,
                       b.mode AS beatmap_mode, b.ranked AS beatmap_ranked,
                       b.dodge_the_beat, mu.username AS creator,
                       {stars_for("s.play_mode")} AS stars
                FROM {table} s
                INNER JOIN users u ON u.id = s.userid
                LEFT JOIN beatmaps b ON b.beatmap_md5 = s.beatmap_md5 AND b.ranked != -1
                LEFT JOIN users mu ON mu.id = b.mapper_id
                WHERE s.id = :id""",
            {"id": score_id},
        )
        return stable_detail_row_to_data(dict(row), custom_mode) if row else None

    async def stable_global_rank(self, score_id: int) -> int | None:
        custom_mode = custom_mode_of(score_id)
        table = self._get_table(custom_mode)
        # Vanilla boards rank by score, relax and autopilot by pp. Only the best score per player has
        # completed = 3, so counting rows counts players.
        column = "score" if custom_mode == 0 else "pp"
        row = await self._mysql.fetch_one(
            f"""SELECT
                   (SELECT COUNT(*) FROM {table} o
                    INNER JOIN users u ON u.id = o.userid
                    WHERE o.beatmap_md5 = s.beatmap_md5 AND o.play_mode = s.play_mode
                      AND o.completed = 3 AND u.privileges & 1 > 0
                      AND (o.{column} > s.{column}
                           OR (o.{column} = s.{column} AND o.id < s.id))) AS ahead
               FROM {table} s
               WHERE s.id = :id AND s.completed = 3""",
            {"id": score_id},
        )
        return int(row["ahead"]) + 1 if row else None

    async def lazer_global_rank(self, score_id: int) -> int | None:
        # Same best-per-player ordering as _list_lazer_beatmap_scores: a score is on the board only when no
        # other score of its player beats it, and its place is one more than the players with a better best.
        row = await self._mysql.fetch_one(
            """SELECT
                   (SELECT COUNT(*) FROM lazer_scores o
                    WHERE o.user_id = s.user_id AND o.beatmap_md5 = s.beatmap_md5
                      AND o.ruleset_id = s.ruleset_id AND o.variant = s.variant
                      AND o.ranked_mods = 1 AND o.passed = 1
                      AND (o.pp > s.pp OR (o.pp = s.pp AND o.id > s.id))) AS better_own,
                   (SELECT COUNT(DISTINCT l.user_id) FROM lazer_scores l
                    INNER JOIN users u ON u.id = l.user_id
                    WHERE l.beatmap_md5 = s.beatmap_md5 AND l.ruleset_id = s.ruleset_id
                      AND l.variant = s.variant AND l.ranked_mods = 1 AND l.passed = 1
                      AND u.privileges & 1 > 0
                      AND (l.pp > s.pp OR (l.pp = s.pp AND l.id > s.id))) AS ahead
               FROM lazer_scores s
               WHERE s.id = :id AND s.ranked_mods = 1 AND s.passed = 1""",
            {"id": score_id},
        )
        if not row or row["better_own"]:
            return None
        return int(row["ahead"]) + 1

    async def list_with_beatmap(
        self,
        score_ids: list[int],
        custom_mode: int,
    ) -> list[ScoreWithBeatmap]:
        if custom_mode in LAZER_VARIANTS:
            return await self._list_lazer_with_beatmap(
                score_ids, LAZER_VARIANTS[custom_mode]
            )

        table = self._get_table(custom_mode)
        placeholders = ", ".join(f":id{i}" for i in range(len(score_ids)))
        query = f"""
            SELECT s.id, s.beatmap_md5, s.userid as player_id, s.score,
                   s.max_combo, s.full_combo, s.mods, s.300_count as count_300,
                   s.100_count as count_100, s.50_count as count_50,
                   s.katus_count as count_katus, s.gekis_count as count_gekis,
                   s.misses_count as count_misses, s.time as submitted_at, s.play_mode,
                   s.completed, s.accuracy, s.pp, s.playtime, s.mods_json,
                   b.beatmap_id, b.beatmapset_id, b.song_name, b.ranked,
                   CASE s.play_mode
                       WHEN 0 THEN b.difficulty_std
                       WHEN 1 THEN b.difficulty_taiko
                       WHEN 2 THEN b.difficulty_ctb
                       ELSE b.difficulty_mania
                   END as difficulty
            FROM {table} s
            INNER JOIN beatmaps b ON s.beatmap_md5 = b.beatmap_md5
            WHERE s.id IN ({placeholders})
        """
        rows = await self._mysql.fetch_all(
            query,
            {f"id{i}": score_id for i, score_id in enumerate(score_ids)},
        )
        return [ScoreWithBeatmap(**row) for row in rows]

    async def list_player_best(
        self,
        player_id: int,
        mode: int,
        custom_mode: int,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ScoreWithBeatmap]:
        if custom_mode in LAZER_VARIANTS:
            return await self._list_lazer_best(
                player_id, mode, LAZER_VARIANTS[custom_mode], limit, offset
            )

        if custom_mode in OVERALL_VARIANTS:
            return await self._list_overall_best(
                player_id, mode, OVERALL_VARIANTS[custom_mode], limit, offset
            )

        table = self._get_table(custom_mode)
        diff_col = DIFFICULTY_COLUMNS[mode]

        query = f"""
            SELECT /*+ NO_INDEX_MERGE(s) */
                   s.id, s.beatmap_md5, s.userid as player_id, s.score,
                   s.max_combo, s.full_combo, s.mods, s.300_count as count_300,
                   s.100_count as count_100, s.50_count as count_50,
                   s.katus_count as count_katus, s.gekis_count as count_gekis,
                   s.misses_count as count_misses, s.time as submitted_at, s.play_mode,
                   s.completed, s.accuracy, s.pp, s.playtime, s.mods_json,
                   b.beatmap_id, b.beatmapset_id, b.song_name,
                   b.{diff_col} as difficulty, b.ranked
            FROM {table} s
            INNER JOIN beatmaps b ON s.beatmap_md5 = b.beatmap_md5
            WHERE s.userid = :player_id
            AND s.play_mode = :mode
            AND s.completed = 3
            AND b.ranked = 2
            ORDER BY s.pp DESC, s.id DESC
            LIMIT :limit OFFSET :offset
        """
        rows = await self._mysql.fetch_all(
            query,
            {
                "player_id": player_id,
                "mode": mode,
                "limit": limit,
                "offset": offset,
            },
        )
        return [ScoreWithBeatmap(**row) for row in rows]

    async def _list_overall_best(
        self, player_id: int, mode: int, variant: int, limit: int, offset: int
    ) -> list[ScoreWithBeatmap]:
        """The player's best play by pp on each map, whether stable or lazer set it, as the overall pp counts
        them. This only finds the ids, and each client's own query loads its scores. Stable plays are shown as on
        the overall map board."""
        lazer_mode = CustomMode.LAZER + variant
        ranked = await self._mysql.fetch_all(
            f"""SELECT custom_mode, id, standardised_score FROM (
                    SELECT custom_mode, id, standardised_score, pp, ROW_NUMBER() OVER (
                        PARTITION BY beatmap_md5 ORDER BY pp DESC, custom_mode, id DESC
                    ) AS rn
                    FROM (
                        SELECT {variant} AS custom_mode, s.id, s.beatmap_md5, s.pp,
                               s.standardised_score
                        FROM {SCORE_TABLES[variant]} s
                        INNER JOIN beatmaps b ON b.beatmap_md5 = s.beatmap_md5
                        WHERE s.userid = :player_id AND s.play_mode = :mode AND s.completed = 3
                          AND s.pp > 0 AND b.ranked IN (2, 3) AND b.dodge_the_beat = 0
                        UNION ALL
                        SELECT {lazer_mode}, l.id, l.beatmap_md5, l.pp, NULL
                        FROM lazer_scores l
                        INNER JOIN beatmaps b ON b.beatmap_md5 = l.beatmap_md5
                        WHERE l.user_id = :player_id AND l.ruleset_id = :mode
                          AND l.variant = :variant AND l.ranked_mods = 1 AND l.passed = 1
                          AND l.pp > 0 AND b.ranked IN (2, 3) AND b.dodge_the_beat = 0
                    ) plays
                ) best
                WHERE rn = 1
                ORDER BY pp DESC, id DESC
                LIMIT :limit OFFSET :offset""",
            {
                "player_id": player_id,
                "mode": mode,
                "variant": variant,
                "limit": limit,
                "offset": offset,
            },
        )
        return await self._load_overall(ranked, variant)

    async def _list_overall_recent(
        self,
        player_id: int,
        mode: int,
        variant: int,
        limit: int,
        offset: int,
        exclude_failed: bool,
    ) -> list[ScoreWithBeatmap]:
        """Both clients' plays, newest first. Ids of the two tables don't follow one clock, so they are ordered by
        time, and each side only reads as far as the page reaches."""
        lazer_mode = CustomMode.LAZER + variant
        stable_passed = "AND s.completed >= 2" if exclude_failed else ""
        lazer_passed = "AND l.passed = 1" if exclude_failed else ""
        played = await self._mysql.fetch_all(
            f"""SELECT custom_mode, id, standardised_score FROM (
                    (SELECT {variant} AS custom_mode, s.id, s.standardised_score, s.time AS played_at
                     FROM {SCORE_TABLES[variant]} s
                     INNER JOIN beatmaps b ON b.beatmap_md5 = s.beatmap_md5
                     WHERE s.userid = :player_id AND s.play_mode = :mode {stable_passed}
                     ORDER BY s.id DESC
                     LIMIT :reach)
                    UNION ALL
                    (SELECT {lazer_mode}, l.id, NULL, UNIX_TIMESTAMP(l.ended_at)
                     FROM lazer_scores l
                     INNER JOIN beatmaps b ON b.beatmap_md5 = l.beatmap_md5
                     WHERE l.user_id = :player_id AND l.ruleset_id = :mode
                       AND l.variant = :variant {lazer_passed}
                     ORDER BY l.id DESC
                     LIMIT :reach)
                ) recent_plays
                ORDER BY played_at DESC, id DESC
                LIMIT :limit OFFSET :offset""",
            {
                "player_id": player_id,
                "mode": mode,
                "variant": variant,
                "reach": offset + limit,
                "limit": limit,
                "offset": offset,
            },
        )
        return await self._load_overall(played, variant)

    async def _list_overall_top_plays(
        self, mode: int, variant: int, limit: int, offset: int, mods: list[str] | None,
    ) -> list[ScoreTopPlay]:
        """Every player's best play by pp on each map, highest first. Each side only reads as far as the page
        reaches, which is enough: a play hidden by a better one on the other client ranks below that one.
        """
        lazer_mode = CustomMode.LAZER + variant
        table = SCORE_TABLES[variant]
        ranked = await self._mysql.fetch_all(
            f"""SELECT custom_mode, id, standardised_score, username FROM (
                    SELECT custom_mode, id, standardised_score, username, pp, ROW_NUMBER() OVER (
                        PARTITION BY user_id, beatmap_md5 ORDER BY pp DESC, custom_mode, id DESC
                    ) AS rn
                    FROM (
                        (SELECT /*+ JOIN_ORDER(s, b, u) INDEX(s {table}_mode_top) */
                                {variant} AS custom_mode, s.id, s.userid AS user_id, s.beatmap_md5,
                                s.pp, s.standardised_score, u.username
                         FROM {table} s
                         INNER JOIN beatmaps b ON b.beatmap_md5 = s.beatmap_md5
                         INNER JOIN users u ON u.id = s.userid
                         WHERE s.play_mode = :mode AND s.completed = 3 AND s.pp > 0
                           AND b.ranked IN (2, 3) AND b.dodge_the_beat = 0
                           AND u.privileges & 1 > 0{_stable_mods_filter(mods)}
                         ORDER BY s.pp DESC
                         LIMIT :reach)
                        UNION ALL
                        (SELECT STRAIGHT_JOIN {lazer_mode}, l.id, l.user_id, l.beatmap_md5,
                                l.pp, NULL, u.username
                         FROM lazer_scores l FORCE INDEX (idx_lazer_scores_top)
                         INNER JOIN beatmaps b ON b.beatmap_md5 = l.beatmap_md5
                         INNER JOIN users u ON u.id = l.user_id
                         WHERE l.ruleset_id = :mode AND l.variant = :variant
                           AND l.ranked_mods = 1 AND l.passed = 1 AND l.pp > 0
                           AND b.ranked IN (2, 3) AND b.dodge_the_beat = 0
                           AND u.privileges & 1 > 0{_lazer_mods_filter(mods)}
                           AND NOT EXISTS (
                               SELECT 1 FROM lazer_scores l2
                               WHERE l2.user_id = l.user_id AND l2.beatmap_md5 = l.beatmap_md5
                                 AND l2.ruleset_id = l.ruleset_id AND l2.variant = l.variant
                                 AND l2.ranked_mods = 1 AND l2.passed = 1
                                 AND (l2.pp > l.pp OR (l2.pp = l.pp AND l2.id > l.id))
                           )
                         ORDER BY l.pp DESC, l.id DESC
                         LIMIT :reach)
                    ) plays
                ) best
                WHERE rn = 1
                ORDER BY pp DESC, id DESC
                LIMIT :limit OFFSET :offset""",
            {
                "mode": mode,
                "variant": variant,
                "reach": offset + limit,
                "limit": limit,
                "offset": offset,
            },
        )
        scores = await self._load_overall(ranked, variant)
        return [
            ScoreTopPlay(**score.model_dump(), username=row["username"])
            for score, row in zip(scores, ranked, strict=True)
        ]

    async def _load_overall(
        self, rows: list[dict], variant: int
    ) -> list[ScoreWithBeatmap]:
        """Loads overall list entries (custom mode, id and standardised score) in their order. Stable plays are
        shown as on the overall map board."""
        lazer_mode = CustomMode.LAZER + variant
        found = {}
        for custom_mode in (variant, lazer_mode):
            ids = [r["id"] for r in rows if r["custom_mode"] == custom_mode]
            if not ids:
                continue
            for score in await self.list_with_beatmap(ids, custom_mode):
                found[custom_mode, score.id] = score.model_copy(
                    update={"custom_mode": int(custom_mode)}
                )

        scores = []
        for row in rows:
            score = found[row["custom_mode"], row["id"]]
            if row["custom_mode"] == variant:
                converted = row["standardised_score"]
                score = score.model_copy(
                    update={
                        "mods_json": with_classic(score.mods, score.mods_json),
                        # An unconverted play still counts towards pp, so it stays listed with its own score.
                        "score": score.score if converted is None else converted,
                    }
                )
            scores.append(score)
        return scores

    async def _list_lazer_with_beatmap(
        self, score_ids: list[int], variant: int
    ) -> list[ScoreWithBeatmap]:
        placeholders = ", ".join(f":id{i}" for i in range(len(score_ids)))
        rows = await self._mysql.fetch_all(
            f"""SELECT {LAZER_SCORE_COLUMNS},
                       b.beatmap_id, b.beatmapset_id, b.song_name, b.ranked,
                       CASE l.ruleset_id
                           WHEN 0 THEN b.difficulty_std
                           WHEN 1 THEN b.difficulty_taiko
                           WHEN 2 THEN b.difficulty_ctb
                           ELSE b.difficulty_mania
                       END AS difficulty
                FROM lazer_scores l
                INNER JOIN beatmaps b ON l.beatmap_md5 = b.beatmap_md5
                WHERE l.id IN ({placeholders}) AND l.variant = :variant""",
            {
                **{f"id{i}": score_id for i, score_id in enumerate(score_ids)},
                "variant": variant,
            },
        )
        return [ScoreWithBeatmap(**lazer_score_row_to_data(dict(r))) for r in rows]

    async def _list_lazer_best(
        self, player_id: int, mode: int, variant: int, limit: int, offset: int
    ) -> list[ScoreWithBeatmap]:
        rows = await self._mysql.fetch_all(
            # A play is the player's best on its map when no other play of theirs beats it, so this walks their
            # plays in pp order and stops at the page instead of ranking every one of them first.
            f"""SELECT {LAZER_SCORE_COLUMNS}, {_lazer_beatmap_columns(mode)}
                FROM lazer_scores l
                INNER JOIN beatmaps b ON l.beatmap_md5 = b.beatmap_md5
                WHERE l.user_id = :player_id AND l.ruleset_id = :mode
                  AND l.variant = :variant AND l.ranked_mods = 1 AND l.passed = 1
                  AND l.pp > 0 AND b.ranked IN (2, 3)
                  AND NOT EXISTS (
                      SELECT 1 FROM lazer_scores l2
                      WHERE l2.user_id = l.user_id AND l2.beatmap_md5 = l.beatmap_md5
                        AND l2.ruleset_id = l.ruleset_id AND l2.variant = l.variant
                        AND l2.ranked_mods = 1 AND l2.passed = 1
                        AND (l2.pp > l.pp OR (l2.pp = l.pp AND l2.id > l.id))
                  )
                ORDER BY l.pp DESC, l.id DESC
                LIMIT :limit OFFSET :offset""",
            {
                "player_id": player_id,
                "mode": mode,
                "variant": variant,
                "limit": limit,
                "offset": offset,
            },
        )
        return [ScoreWithBeatmap(**lazer_score_row_to_data(dict(r))) for r in rows]

    async def _list_lazer_recent(
        self,
        player_id: int,
        mode: int,
        variant: int,
        limit: int,
        offset: int,
        exclude_failed: bool,
    ) -> list[ScoreWithBeatmap]:
        passed_only = "AND l.passed = 1" if exclude_failed else ""
        rows = await self._mysql.fetch_all(
            f"""SELECT {LAZER_SCORE_COLUMNS}, {_lazer_beatmap_columns(mode)}
                FROM lazer_scores l
                INNER JOIN beatmaps b ON l.beatmap_md5 = b.beatmap_md5
                WHERE l.user_id = :player_id AND l.ruleset_id = :mode
                AND l.variant = :variant
                {passed_only}
                ORDER BY l.id DESC
                LIMIT :limit OFFSET :offset""",
            {
                "player_id": player_id,
                "mode": mode,
                "variant": variant,
                "limit": limit,
                "offset": offset,
            },
        )
        return [ScoreWithBeatmap(**lazer_score_row_to_data(dict(r))) for r in rows]

    async def _list_lazer_top_plays(
        self, mode: int, variant: int, limit: int, offset: int, mods: list[str] | None,
    ) -> list[ScoreTopPlay]:
        rows = await self._mysql.fetch_all(
            f"{_lazer_top_plays_select(mode, mods=mods)} LIMIT :limit OFFSET :offset",
            {"mode": mode, "variant": variant, "limit": limit, "offset": offset},
        )
        return [ScoreTopPlay(**lazer_score_row_to_data(dict(r))) for r in rows]

    async def _list_lazer_beatmap_scores(
        self, beatmap_md5: str, mode: int, variant: int, limit: int, offset: int
    ) -> list[ScoreWithPlayer]:
        rows = await self._mysql.fetch_all(
            f"""SELECT * FROM (
                    SELECT {LAZER_SCORE_COLUMNS},
                           u.id AS player_db_id, u.username, u.country,
                           ROW_NUMBER() OVER (
                               PARTITION BY l.user_id ORDER BY l.pp DESC, l.id DESC
                           ) AS rn
                    FROM lazer_scores l
                    INNER JOIN users u ON l.user_id = u.id
                    WHERE l.beatmap_md5 = :beatmap_md5 AND l.ruleset_id = :mode
                      AND l.variant = :variant AND l.ranked_mods = 1 AND l.passed = 1
                      AND u.privileges & 1 > 0
                ) best
                WHERE best.rn = 1
                ORDER BY best.pp DESC
                LIMIT :limit OFFSET :offset""",
            {
                "beatmap_md5": beatmap_md5,
                "mode": mode,
                "variant": variant,
                "limit": limit,
                "offset": offset,
            },
        )
        return [lazer_board_row_to_score(row) for row in rows]

    async def list_player_beatmap_scores(
        self,
        beatmap_md5: str,
        player_id: int,
        mode: int,
        custom_mode: int,
        limit: int = 50,
        offset: int = 0,
        dodge_the_beat: bool = False,
    ) -> list[ScoreWithPlayer]:
        """Every play a player passed on a map, best first."""
        if custom_mode in OVERALL_VARIANTS:
            return await self._list_overall_player_beatmap_scores(
                beatmap_md5,
                player_id,
                mode,
                OVERALL_VARIANTS[custom_mode],
                limit,
                offset,
            )

        if custom_mode in LAZER_VARIANTS:
            return await self._list_lazer_player_beatmap_scores(
                beatmap_md5,
                player_id,
                mode,
                LAZER_VARIANTS[custom_mode],
                limit,
                offset,
            )

        table = self._get_table(custom_mode)
        rows = await self._mysql.fetch_all(
            f"""SELECT s.id, s.beatmap_md5, s.userid as player_id, s.score, s.max_combo,
                       s.full_combo, s.mods, s.300_count as count_300,
                       s.100_count as count_100, s.50_count as count_50,
                       s.katus_count as count_katus, s.gekis_count as count_gekis,
                       s.misses_count as count_misses, s.time as submitted_at, s.play_mode,
                       s.completed, s.accuracy, s.pp, s.playtime, s.mods_json,
                       u.id as player_db_id, u.username, u.country
                FROM {table} s
                INNER JOIN users u ON s.userid = u.id
                WHERE s.beatmap_md5 = :beatmap_md5 AND s.userid = :player_id
                  AND s.play_mode = :mode AND s.completed >= 2
                ORDER BY {board_order(dodge_the_beat, newest_first=True)}
                LIMIT :limit OFFSET :offset""",
            {
                "beatmap_md5": beatmap_md5,
                "player_id": player_id,
                "mode": mode,
                "limit": limit,
                "offset": offset,
            },
        )
        return [stable_board_row_to_score(row) for row in rows]

    async def _list_overall_player_beatmap_scores(
        self,
        beatmap_md5: str,
        player_id: int,
        mode: int,
        variant: int,
        limit: int,
        offset: int,
    ) -> list[ScoreWithPlayer]:
        """Both clients' plays by pp, each side only read as far as the page reaches. Stable plays are shown as on
        the overall map board."""
        lazer_mode = CustomMode.LAZER + variant
        reach = offset + limit
        stable = await self.list_player_beatmap_scores(
            beatmap_md5, player_id, mode, variant, reach
        )
        lazer = await self.list_player_beatmap_scores(
            beatmap_md5, player_id, mode, lazer_mode, reach
        )
        plays = [
            *(s.model_copy(update={"custom_mode": variant}) for s in stable),
            *(s.model_copy(update={"custom_mode": int(lazer_mode)}) for s in lazer),
        ]
        plays.sort(key=lambda s: (s.pp, s.id), reverse=True)
        page = plays[offset:reach]

        ids = [s.id for s in page if s.custom_mode == variant]
        if not ids:
            return page

        placeholders = ", ".join(f":id{i}" for i in range(len(ids)))
        rows = await self._mysql.fetch_all(
            f"""SELECT id, standardised_score FROM {SCORE_TABLES[variant]}
                WHERE id IN ({placeholders})""",
            {f"id{i}": score_id for i, score_id in enumerate(ids)},
        )
        converted = {row["id"]: row["standardised_score"] for row in rows}
        return [
            s.model_copy(
                update={
                    "mods_json": with_classic(s.mods, s.mods_json),
                    # An unconverted play stays listed with its own score.
                    "score": converted.get(s.id) or s.score,
                }
            )
            if s.custom_mode == variant
            else s
            for s in page
        ]

    async def _list_lazer_player_beatmap_scores(
        self,
        beatmap_md5: str,
        player_id: int,
        mode: int,
        variant: int,
        limit: int,
        offset: int,
    ) -> list[ScoreWithPlayer]:
        rows = await self._mysql.fetch_all(
            f"""SELECT {LAZER_SCORE_COLUMNS},
                       u.id AS player_db_id, u.username, u.country
                FROM lazer_scores l
                INNER JOIN users u ON l.user_id = u.id
                WHERE l.beatmap_md5 = :beatmap_md5 AND l.user_id = :player_id
                  AND l.ruleset_id = :mode AND l.variant = :variant
                  AND l.ranked_mods = 1 AND l.passed = 1
                ORDER BY l.pp DESC, l.id DESC
                LIMIT :limit OFFSET :offset""",
            {
                "beatmap_md5": beatmap_md5,
                "player_id": player_id,
                "mode": mode,
                "variant": variant,
                "limit": limit,
                "offset": offset,
            },
        )
        return [lazer_board_row_to_score(row) for row in rows]

    async def list_player_recent(
        self,
        player_id: int,
        mode: int,
        custom_mode: int,
        limit: int = 50,
        offset: int = 0,
        exclude_failed: bool = False,
    ) -> list[ScoreWithBeatmap]:
        if custom_mode in LAZER_VARIANTS:
            return await self._list_lazer_recent(
                player_id,
                mode,
                LAZER_VARIANTS[custom_mode],
                limit,
                offset,
                exclude_failed,
            )

        if custom_mode in OVERALL_VARIANTS:
            return await self._list_overall_recent(
                player_id,
                mode,
                OVERALL_VARIANTS[custom_mode],
                limit,
                offset,
                exclude_failed,
            )

        table = self._get_table(custom_mode)
        # IDs follow submission order, and sorting by them walks the index instead of sorting every one of
        # the player's scores by time.
        passed_only = "AND s.completed >= 2" if exclude_failed else ""
        diff_col = [
            "difficulty_std",
            "difficulty_taiko",
            "difficulty_ctb",
            "difficulty_mania",
        ][mode]

        query = f"""
            SELECT /*+ NO_INDEX_MERGE(s) */ s.id, s.beatmap_md5, s.userid as player_id, s.score,
                   s.max_combo, s.full_combo, s.mods, s.300_count as count_300,
                   s.100_count as count_100, s.50_count as count_50,
                   s.katus_count as count_katus, s.gekis_count as count_gekis,
                   s.misses_count as count_misses, s.time as submitted_at, s.play_mode,
                   s.completed, s.accuracy, s.pp, s.playtime, s.mods_json,
                   b.beatmap_id, b.beatmapset_id, b.song_name,
                   b.{diff_col} as difficulty, b.ranked
            FROM {table} s
            INNER JOIN beatmaps b ON s.beatmap_md5 = b.beatmap_md5
            WHERE s.userid = :player_id
            AND s.play_mode = :mode
            {passed_only}
            ORDER BY s.id DESC
            LIMIT :limit OFFSET :offset
        """
        rows = await self._mysql.fetch_all(
            query,
            {
                "player_id": player_id,
                "mode": mode,
                "limit": limit,
                "offset": offset,
            },
        )
        return [ScoreWithBeatmap(**row) for row in rows]

    async def list_player_firsts(
        self,
        player_id: int,
        mode: int,
        custom_mode: int,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ScoreWithBeatmap]:
        if custom_mode in LAZER_VARIANTS:
            return []

        table = self._get_table(custom_mode)
        diff_col = [
            "difficulty_std",
            "difficulty_taiko",
            "difficulty_ctb",
            "difficulty_mania",
        ][mode]

        query = f"""
            SELECT s.id, s.beatmap_md5, s.userid as player_id, s.score,
                   s.max_combo, s.full_combo, s.mods, s.300_count as count_300,
                   s.100_count as count_100, s.50_count as count_50,
                   s.katus_count as count_katus, s.gekis_count as count_gekis,
                   s.misses_count as count_misses, s.time as submitted_at, s.play_mode,
                   s.completed, s.accuracy, s.pp, s.playtime, s.mods_json,
                   b.beatmap_id, b.beatmapset_id, b.song_name,
                   b.{diff_col} as difficulty, b.ranked
            FROM first_places f
            INNER JOIN {table} s ON f.score_id = s.id
            INNER JOIN beatmaps b ON f.beatmap_md5 = b.beatmap_md5
            WHERE f.user_id = :player_id
            AND f.mode = :mode
            AND f.relax = :relax
            ORDER BY f.timestamp DESC
            LIMIT :limit OFFSET :offset
        """
        rows = await self._mysql.fetch_all(
            query,
            {
                "player_id": player_id,
                "mode": mode,
                "relax": custom_mode,
                "limit": limit,
                "offset": offset,
            },
        )
        return [ScoreWithBeatmap(**row) for row in rows]

    async def list_player_pinned(
        self,
        player_id: int,
        mode: int,
        custom_mode: int,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ScoreWithBeatmap]:
        if custom_mode in LAZER_VARIANTS:
            return []

        table = self._get_table(custom_mode)
        diff_col = [
            "difficulty_std",
            "difficulty_taiko",
            "difficulty_ctb",
            "difficulty_mania",
        ][mode]

        query = f"""
            SELECT s.id, s.beatmap_md5, s.userid as player_id, s.score,
                   s.max_combo, s.full_combo, s.mods, s.300_count as count_300,
                   s.100_count as count_100, s.50_count as count_50,
                   s.katus_count as count_katus, s.gekis_count as count_gekis,
                   s.misses_count as count_misses, s.time as submitted_at, s.play_mode,
                   s.completed, s.accuracy, s.pp, s.playtime, s.mods_json,
                   b.beatmap_id, b.beatmapset_id, b.song_name,
                   b.{diff_col} as difficulty, b.ranked
            FROM user_pinned p
            INNER JOIN {table} s ON p.scoreid = s.id
            INNER JOIN beatmaps b ON s.beatmap_md5 = b.beatmap_md5
            WHERE p.userid = :player_id
            AND s.play_mode = :mode
            ORDER BY p.pin_date DESC
            LIMIT :limit OFFSET :offset
        """
        rows = await self._mysql.fetch_all(
            query,
            {
                "player_id": player_id,
                "mode": mode,
                "limit": limit,
                "offset": offset,
            },
        )
        return [ScoreWithBeatmap(**row) for row in rows]

    async def is_pinned(self, player_id: int, score_id: int) -> bool:
        count = await self._mysql.fetch_val(
            "SELECT COUNT(*) FROM user_pinned WHERE userid = :player_id AND scoreid = :score_id",
            {"player_id": player_id, "score_id": score_id},
        )
        return count > 0

    async def pin_score(self, player_id: int, score_id: int) -> None:
        pinned_at = str(int(time_module.time()))
        await self._mysql.execute(
            """INSERT INTO user_pinned (userid, scoreid, pin_date)
               VALUES (:player_id, :score_id, :pinned_at)
               ON DUPLICATE KEY UPDATE pin_date = :pinned_at""",
            {
                "player_id": player_id,
                "score_id": score_id,
                "pinned_at": pinned_at,
            },
        )

    async def unpin_score(self, player_id: int, score_id: int) -> None:
        await self._mysql.execute(
            "DELETE FROM user_pinned WHERE userid = :player_id AND scoreid = :score_id",
            {"player_id": player_id, "score_id": score_id},
        )

    async def list_top_plays(
        self,
        mode: int,
        custom_mode: int,
        limit: int = 50,
        offset: int = 0,
        mods: list[str] | None = None,
    ) -> list[ScoreTopPlay]:
        if custom_mode in LAZER_VARIANTS:
            return await self._list_lazer_top_plays(
                mode, LAZER_VARIANTS[custom_mode], limit, offset, mods,
            )

        if custom_mode in OVERALL_VARIANTS:
            return await self._list_overall_top_plays(
                mode, OVERALL_VARIANTS[custom_mode], limit, offset, mods,
            )

        table = self._get_table(custom_mode)
        diff_col = [
            "difficulty_std",
            "difficulty_taiko",
            "difficulty_ctb",
            "difficulty_mania",
        ][mode]

        query = f"""
            SELECT /*+ JOIN_ORDER(s, b, u) INDEX(s {table}_mode_top) */
                   s.id, s.beatmap_md5, s.userid as player_id, s.score,
                   s.max_combo, s.full_combo, s.mods, s.300_count as count_300,
                   s.100_count as count_100, s.50_count as count_50,
                   s.katus_count as count_katus, s.gekis_count as count_gekis,
                   s.misses_count as count_misses, s.time as submitted_at, s.play_mode,
                   s.completed, s.accuracy, s.pp, s.playtime, s.mods_json,
                   b.beatmap_id, b.beatmapset_id, b.song_name,
                   b.{diff_col} as difficulty, b.ranked,
                   u.username
            FROM {table} s
            INNER JOIN beatmaps b ON s.beatmap_md5 = b.beatmap_md5
            INNER JOIN users u ON s.userid = u.id
            WHERE s.play_mode = :mode
            AND s.completed = 3
            AND s.pp > 0
            AND b.ranked = 2
            AND u.privileges & 1 > 0{_stable_mods_filter(mods)}
            ORDER BY s.pp DESC
            LIMIT :limit OFFSET :offset
        """
        rows = await self._mysql.fetch_all(
            query,
            {"mode": mode, "limit": limit, "offset": offset},
        )
        return [ScoreTopPlay(**row) for row in rows]

    async def list_top_plays_all_modes(self) -> list[ScoreTopPlayWithMode]:
        # Valid combinations:
        # custom_mode 0 (vanilla): modes 0,1,2,3 (std, taiko, ctb, mania)
        # custom_mode 1 (relax): modes 0,1,2 (std, taiko, ctb)
        # custom_mode 2 (autopilot): mode 0 only (std)
        diff_cols = [
            "difficulty_std",
            "difficulty_taiko",
            "difficulty_ctb",
            "difficulty_mania",
        ]

        mode_queries = []
        for custom_mode, table in enumerate(SCORE_TABLES):
            if custom_mode == 0:
                modes = [0, 1, 2, 3]
            elif custom_mode == 1:
                modes = [0, 1, 2]
            else:
                modes = [0]

            for mode in modes:
                diff_col = diff_cols[mode]
                mode_queries.append(
                    f"""
                    (SELECT /*+ JOIN_ORDER(s, b, u) INDEX(s {table}_mode_top) */
                            s.id, s.beatmap_md5, s.userid as player_id, s.score,
                            s.max_combo, s.full_combo, s.mods, s.300_count as count_300,
                            s.100_count as count_100, s.50_count as count_50,
                            s.katus_count as count_katus, s.gekis_count as count_gekis,
                            s.misses_count as count_misses, s.time as submitted_at, s.play_mode,
                            s.completed, s.accuracy, s.pp, s.playtime, s.mods_json,
                            b.beatmap_id, b.beatmapset_id, b.song_name,
                            b.{diff_col} as difficulty, b.ranked,
                            u.username, {custom_mode} as custom_mode
                     FROM {table} s
                     INNER JOIN beatmaps b ON s.beatmap_md5 = b.beatmap_md5
                     INNER JOIN users u ON s.userid = u.id
                     WHERE s.play_mode = {mode} AND s.completed = 3 AND s.pp > 0
                       AND b.ranked = 2 AND u.privileges & 1 > 0
                     ORDER BY s.pp DESC LIMIT 1)
                """,
                )

        query = " UNION ALL ".join(mode_queries) + " ORDER BY pp DESC"

        lazer_queries = []
        lazer_params = {}
        for custom_mode, variant in LAZER_VARIANTS.items():
            for mode in range(4):
                key = f"_{variant}_{mode}"
                lazer_params |= {f"mode{key}": mode, f"variant{key}": variant}
                select = _lazer_top_plays_select(
                    mode,
                    key,
                    f", {custom_mode} AS custom_mode",
                )
                lazer_queries.append(f"({select} LIMIT 1)")

        rows, lazer_rows = await asyncio.gather(
            self._mysql.fetch_all(query, {}),
            self._mysql.fetch_all(" UNION ALL ".join(lazer_queries), lazer_params),
        )
        plays = [ScoreTopPlayWithMode(**row) for row in rows]
        # Ties in pp keep this order, which a union does not promise.
        plays.extend(
            ScoreTopPlayWithMode(**lazer_score_row_to_data(dict(r)))
            for r in sorted(
                lazer_rows, key=lambda r: (r["custom_mode"], r["play_mode"])
            )
        )

        return sorted(plays, key=lambda p: p.pp, reverse=True)

    async def list_beatmap_scores(
        self,
        beatmap_md5: str,
        mode: int,
        custom_mode: int,
        limit: int = 50,
        offset: int = 0,
        dodge_the_beat: bool = False,
    ) -> list[ScoreWithPlayer]:
        if custom_mode in LAZER_VARIANTS:
            return await self._list_lazer_beatmap_scores(
                beatmap_md5, mode, LAZER_VARIANTS[custom_mode], limit, offset
            )

        if custom_mode in OVERALL_VARIANTS:
            return await self._list_overall_beatmap_scores(
                beatmap_md5, mode, OVERALL_VARIANTS[custom_mode], limit, offset
            )

        table = self._get_table(custom_mode)
        query = f"""
            SELECT s.id, s.beatmap_md5, s.userid as player_id, s.score, s.max_combo,
                   s.full_combo, s.mods, s.300_count as count_300,
                   s.100_count as count_100, s.50_count as count_50,
                   s.katus_count as count_katus, s.gekis_count as count_gekis,
                   s.misses_count as count_misses, s.time as submitted_at, s.play_mode,
                   s.completed, s.accuracy, s.pp, s.playtime, s.mods_json,
                   u.id as player_db_id, u.username, u.country
            FROM {table} s
            INNER JOIN users u ON s.userid = u.id
            WHERE s.beatmap_md5 = :beatmap_md5
            AND s.play_mode = :mode
            AND s.completed = 3
            AND u.privileges & 1 > 0
            ORDER BY {board_order(dodge_the_beat)}
            LIMIT :limit OFFSET :offset
        """
        rows = await self._mysql.fetch_all(
            query,
            {
                "beatmap_md5": beatmap_md5,
                "mode": mode,
                "limit": limit,
                "offset": offset,
            },
        )
        return [stable_board_row_to_score(row) for row in rows]

    async def _list_overall_beatmap_scores(
        self, beatmap_md5: str, mode: int, variant: int, limit: int, offset: int
    ) -> list[ScoreWithPlayer]:
        """One entry per player, the better of their stable best and their lazer plays. Stable plays compete with
        their score converted to lazer's scoring, so one that hasn't been converted yet is left off."""
        lazer_mode = CustomMode.LAZER + variant
        order = overall_board_order(variant)
        ranked = await self._mysql.fetch_all(
            f"""SELECT custom_mode, id, score FROM (
                    SELECT plays.*, ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY {order}) AS rn
                    FROM (
                        SELECT {variant} AS custom_mode, id, userid AS user_id,
                               standardised_score AS score, pp,
                               CAST(time AS SIGNED) AS submitted_at
                        FROM {SCORE_TABLES[variant]}
                        WHERE beatmap_md5 = :beatmap_md5 AND play_mode = :mode
                          AND completed = 3 AND standardised_score IS NOT NULL
                        UNION ALL
                        SELECT {lazer_mode}, id, user_id, total_score, pp,
                               CAST(UNIX_TIMESTAMP(ended_at) AS SIGNED)
                        FROM lazer_scores
                        WHERE beatmap_md5 = :beatmap_md5 AND ruleset_id = :mode
                          AND variant = :variant AND ranked_mods = 1 AND passed = 1
                    ) plays
                    WHERE user_id IN (SELECT id FROM users WHERE privileges & 1)
                ) best
                WHERE rn = 1
                ORDER BY {order}
                LIMIT :limit OFFSET :offset""",
            {
                "beatmap_md5": beatmap_md5,
                "mode": mode,
                "variant": variant,
                "limit": limit,
                "offset": offset,
            },
        )

        found = {}
        stable_ids = [r["id"] for r in ranked if r["custom_mode"] == variant]
        if stable_ids:
            placeholders = ", ".join(f":id{i}" for i in range(len(stable_ids)))
            rows = await self._mysql.fetch_all(
                f"""SELECT s.id, s.beatmap_md5, s.userid as player_id, s.score, s.max_combo,
                           s.full_combo, s.mods, s.300_count as count_300,
                           s.100_count as count_100, s.50_count as count_50,
                           s.katus_count as count_katus, s.gekis_count as count_gekis,
                           s.misses_count as count_misses, s.time as submitted_at, s.play_mode,
                           s.completed, s.accuracy, s.pp, s.playtime, s.mods_json,
                           u.id as player_db_id, u.username, u.country
                    FROM {SCORE_TABLES[variant]} s
                    INNER JOIN users u ON s.userid = u.id
                    WHERE s.id IN ({placeholders})""",
                {f"id{i}": score_id for i, score_id in enumerate(stable_ids)},
            )
            for row in rows:
                score = stable_board_row_to_score(row)
                found[variant, score.id] = score.model_copy(
                    update={"mods_json": with_classic(score.mods, score.mods_json)}
                )

        lazer_ids = [r["id"] for r in ranked if r["custom_mode"] == lazer_mode]
        if lazer_ids:
            placeholders = ", ".join(f":id{i}" for i in range(len(lazer_ids)))
            rows = await self._mysql.fetch_all(
                f"""SELECT {LAZER_SCORE_COLUMNS},
                           u.id AS player_db_id, u.username, u.country
                    FROM lazer_scores l
                    INNER JOIN users u ON l.user_id = u.id
                    WHERE l.id IN ({placeholders})""",
                {f"id{i}": score_id for i, score_id in enumerate(lazer_ids)},
            )
            for row in rows:
                score = lazer_board_row_to_score(row)
                found[lazer_mode, score.id] = score

        return [
            found[r["custom_mode"], r["id"]].model_copy(
                update={"score": r["score"], "custom_mode": int(r["custom_mode"])}
            )
            for r in ranked
        ]
