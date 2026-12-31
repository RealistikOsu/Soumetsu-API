from __future__ import annotations

import json
import time as time_module

from pydantic import BaseModel
from pydantic import computed_field

from soumetsu_api.adapters.mysql import ImplementsMySQL
from soumetsu_api.adapters.mysql import MySQLRow
from soumetsu_api.constants import VARIANT_MODES
from soumetsu_api.resources.ranked_play import stars_for
from soumetsu_api.utilities import lazer
from soumetsu_api.utilities.grades import stable_grade
from soumetsu_api.utilities.mods import Mod
from soumetsu_api.utilities.mods import OsuMods
from soumetsu_api.utilities.mods import mods_from_score
from soumetsu_api.utilities.mods import score_rate
from soumetsu_api.utilities.mods import sent_mods

# A custom mode is client * 3 + variant, as in stats_params. The last client takes stable and lazer together.
_STABLE, _LAZER, _BOTH = range(3)

DIFFICULTY_COLUMNS = [
    "difficulty_std",
    "difficulty_taiko",
    "difficulty_ctb",
    "difficulty_mania",
]

SCORE_COLUMNS = """s.id, s.client, s.variant, s.status, s.beatmap_md5, s.user_id AS player_id,
       s.total_score, s.legacy_total_score, s.max_combo, s.full_combo, CAST(s.mods AS CHAR) AS mods,
       s.legacy_mods, CAST(s.statistics AS CHAR) AS statistics,
       CAST(UNIX_TIMESTAMP(s.ended_at) AS SIGNED) AS submitted_at, s.ruleset_id AS play_mode,
       s.accuracy, s.pp, COALESCE(s.playtime, 0) AS playtime, s.has_replay"""

BEATMAP_COLUMNS = """b.beatmap_id, b.beatmapset_id, b.song_name, b.ranked,
       CASE s.ruleset_id
           WHEN 0 THEN b.difficulty_std
           WHEN 1 THEN b.difficulty_taiko
           WHEN 2 THEN b.difficulty_ctb
           ELSE b.difficulty_mania
       END AS difficulty"""

_PLAYER_COLUMNS = "u.id AS player_db_id, u.username, u.country"

# Lazer lists NC and DC on their own, where stable sets DT and HT beside them.
_LAZER_NAMES = {"DT": ["DT", "NC"], "HT": ["HT", "DC"]}
# Mods that come with the board or the client, or that don't change pp, are left out when mods are matched.
_IGNORED_MODS = ["CL", "RX", "AP", "SD", "PF"]
_IGNORED_BITS = int(OsuMods.RX | OsuMods.AP | OsuMods.SD | OsuMods.PF | OsuMods.NC)


def _mods_filter(mods: list[str] | None) -> str:
    """Keeps plays with exactly these mods, so an empty list keeps the ones without any."""
    if mods is None:
        return ""
    bits = int(sum(OsuMods[mod] for mod in set(mods)))
    wanted = "".join(
        f""" AND JSON_OVERLAPS(JSON_EXTRACT(s.mods, '$[*].acronym'),
                               '{json.dumps(_LAZER_NAMES.get(mod, [mod]))}')"""
        for mod in mods
    )
    allowed = _IGNORED_MODS + [name for mod in mods for name in _LAZER_NAMES.get(mod, [mod])]
    # The bits are in the index, so most stable plays are skipped without reading their list. An empty list has no
    # acronyms to compare, which is NULL.
    return f""" AND (s.client = {_LAZER} OR s.legacy_mods & ~{_IGNORED_BITS} = {bits}){wanted}
                AND COALESCE(JSON_CONTAINS('{json.dumps(allowed)}',
                                           JSON_EXTRACT(s.mods, '$[*].acronym')), 1)"""


def _client_filter(client: int) -> str:
    return "" if client == _BOTH else f" AND s.client = {client}"


def _pp_filter(client: int) -> str:
    """The plays a player's pp counts. Lazer and the two together count approved maps too."""
    if client == _STABLE:
        return " AND s.status = 3 AND b.ranked = 2"
    counted = " AND s.status = 3 AND s.pp > 0 AND b.ranked IN (2, 3)"
    if client == _LAZER:
        return counted
    # Each client has its own best on a map, and only the better one counts.
    return f"""{counted} AND b.dodge_the_beat = 0
                AND NOT EXISTS (
                    SELECT 1 FROM scores_new o
                    WHERE o.user_id = s.user_id AND o.beatmap_md5 = s.beatmap_md5
                      AND o.ruleset_id = s.ruleset_id AND o.variant = s.variant AND o.status = 3
                      AND (o.pp > s.pp OR (o.pp = s.pp AND o.client < s.client))
                )"""


def _top_plays_select(
    mode: int, variant: int, client: int, mods: list[str] | None = None
) -> str:
    # Walks the index in pp order and stops at the page, instead of ranking every score first.
    return f"""SELECT /*+ JOIN_ORDER(s, b, u) INDEX(s mode_top) */
                      {SCORE_COLUMNS}, {BEATMAP_COLUMNS}, u.username
               FROM scores_new s
               INNER JOIN beatmaps b ON b.beatmap_md5 = s.beatmap_md5
               INNER JOIN users u ON u.id = s.user_id
               WHERE s.ruleset_id = {int(mode)} AND s.variant = {variant}
                 AND s.pp > 0{_client_filter(client)}{_pp_filter(client)}
                 AND u.privileges & 1 > 0{_mods_filter(mods)}
               ORDER BY s.pp DESC, s.id DESC"""


def score_row_to_data(row: MySQLRow, client: int = _STABLE) -> dict:
    """A row in the shape both clients share, which is stable's. In a list of both clients a stable play is shown
    with its score in lazer's scoring and the Classic mod."""
    mods = json.loads(row["mods"])
    data = {
        **row,
        **lazer.legacy_counts(row["play_mode"], row["statistics"]),
        "is_stable": row["client"] == _STABLE,
        "accuracy": round(float(row["accuracy"]) * 100, 12),
        "pp": float(row["pp"]),
        "custom_mode": row["client"] * 3 + row["variant"] if client == _BOTH else None,
    }

    if row["client"] == _LAZER:
        return data | {
            "score": row["total_score"],
            "full_combo": data["count_misses"] == 0,
            "mods": lazer.legacy_mod_bits(mods),
            # The bits lose lazer-only mods and their settings, like DA's values.
            "mods_json": mods,
            "completed": 3 if row["status"] >= 2 else 0,
            "has_replay": bool(row["has_replay"]),
        }

    sent = sent_mods(mods)
    # An unconverted play still counts, so it stays listed with its own score.
    converted = client == _BOTH and row["total_score"] is not None
    return data | {
        "score": row["total_score"] if converted else row["legacy_total_score"],
        "mods": row["legacy_mods"],
        "mods_json": mods_from_score(row["legacy_mods"], sent) if client == _BOTH else sent,
        "completed": row["status"],
        "has_replay": None,
    }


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
    variant: int
    is_stable: bool
    # The patcher's own mod list, when the score came with one.
    mods_json: list[Mod] | None = None
    # Only given for lazer. A stable score has one when it is the player's best.
    has_replay: bool | None = None
    # Only given in a list of both clients, where it says which one the score is from.
    custom_mode: int | None = None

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
    is_stable: bool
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


def _stable_mods(data: dict) -> list[dict]:
    if data["mods_json"] is not None:
        return [Mod(**mod).model_dump() for mod in data["mods_json"]]

    mods = []
    for mod in mods_from_score(data["mods"]):
        settings = mod.settings
        if settings is not None:
            settings = {"speed_change": settings["speed_change"]}
        mods.append({"acronym": mod.acronym, "settings": settings})
    return mods


def detail_row_to_data(row: MySQLRow) -> LazerScoreDetailData:
    data = score_row_to_data(row)
    rank = row["rank"]
    if data["is_stable"]:
        if row["dodge_the_beat"] and row["play_mode"] == 2:
            data = avoided_counts(data)
            rank = stable_grade(
                row["play_mode"],
                data["mods"],
                data["count_300"],
                data["count_100"],
                data["count_50"],
                data["count_katus"],
                data["count_gekis"],
                data["count_misses"],
                row["status"],
            )
        has_replay = row["status"] == 3
        mods = _stable_mods(data)
        statistics = stable_statistics(data)
    else:
        has_replay = data["has_replay"]
        mods = data["mods_json"]
        statistics = json.loads(row["statistics"])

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
        is_stable=data["is_stable"],
        variant=row["variant"],
        play_mode=row["play_mode"],
        score=data["score"],
        accuracy=data["accuracy"],
        max_combo=row["max_combo"],
        pp=data["pp"],
        rank=rank,
        passed=row["status"] >= 2,
        submitted_at=row["submitted_at"],
        has_replay=has_replay,
        ranked_mods=bool(row["ranked_mods"]),
        mods=mods,
        statistics=statistics,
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


def _pp_order(dodge_the_beat: bool) -> str:
    # A tie goes to whoever got there first. A dodge the beat map stores the share of it that was avoided as the
    # accuracy, which is rounded because it was only kept to single precision, and looks at the lower score before that.
    if dodge_the_beat:
        return "ROUND(s.accuracy * 100, 4) DESC, s.legacy_total_score ASC, s.ended_at ASC, s.id ASC"
    return "s.pp DESC, s.ended_at ASC, s.id ASC"


def _overall_board_order(variant: int) -> str:
    # As on lazer's boards, vanilla ranks by score and relax and autopilot by pp. A tie goes to whoever got
    # there first.
    key = "s.total_score DESC" if variant == 0 else "s.pp DESC, s.total_score DESC"
    return f"{key}, s.ended_at ASC, s.id ASC"


def _board_score(row: MySQLRow, client: int) -> ScoreWithPlayer:
    return ScoreWithPlayer(
        **score_row_to_data(row, client),
        player=ScorePlayer(
            player_id=row["player_db_id"],
            username=row["username"],
            country=row["country"],
        ),
    )


class ScoresRepository:
    __slots__ = ("_mysql",)

    def __init__(self, mysql: ImplementsMySQL) -> None:
        self._mysql = mysql

    async def find_by_id(self, score_id: int) -> ScoreData | None:
        row = await self._mysql.fetch_one(
            f"SELECT {SCORE_COLUMNS} FROM scores_new s WHERE s.id = :id",
            {"id": score_id},
        )
        return ScoreData(**score_row_to_data(row)) if row else None

    async def find_detail(self, score_id: int) -> LazerScoreDetailData | None:
        row = await self._mysql.fetch_one(
            f"""SELECT {SCORE_COLUMNS}, s.`rank`, s.ranked_mods,
                       u.username, u.country, u.privileges, u.latest_activity,
                       b.beatmap_id, b.beatmapset_id AS beatmap_set_id, b.song_name,
                       b.mode AS beatmap_mode, b.ranked AS beatmap_ranked,
                       b.dodge_the_beat, mu.username AS creator,
                       {stars_for("s.ruleset_id")} AS stars
                FROM scores_new s
                INNER JOIN users u ON u.id = s.user_id
                LEFT JOIN beatmaps b ON b.beatmap_md5 = s.beatmap_md5 AND b.ranked != -1
                LEFT JOIN users mu ON mu.id = b.mapper_id
                WHERE s.id = :id""",
            {"id": score_id},
        )
        return detail_row_to_data(row) if row else None

    async def find_global_rank(self, score_id: int) -> int | None:
        """Where a player's best play is among the same client's plays on its map."""
        board = await self._mysql.fetch_one(
            "SELECT client, variant FROM scores_new WHERE id = :id AND status = 3",
            {"id": score_id},
        )
        if board is None:
            return None

        # Stable's vanilla boards rank by score and every other one by pp. A tie goes to whoever got there first.
        # Naming the column, and repeating it as a range, lets MySQL read only the better plays when it's indexed.
        vanilla = board["client"] == _STABLE and board["variant"] == 0
        key = "legacy_total_score" if vanilla else "pp"
        ahead = await self._mysql.fetch_val(
            f"""SELECT COUNT(*)
                FROM scores_new s
                INNER JOIN scores_new o ON o.beatmap_md5 = s.beatmap_md5
                  AND o.ruleset_id = s.ruleset_id AND o.variant = s.variant
                  AND o.client = s.client AND o.status = 3
                INNER JOIN users u ON u.id = o.user_id
                WHERE s.id = :id AND u.privileges & 1 > 0 AND o.{key} >= s.{key}
                  AND (o.{key} > s.{key} OR o.id < s.id)""",
            {"id": score_id},
        )
        return int(ahead) + 1

    async def list_with_beatmap(self, score_ids: list[int]) -> list[ScoreWithBeatmap]:
        placeholders = ", ".join(f":id{i}" for i in range(len(score_ids)))
        rows = await self._mysql.fetch_all(
            f"""SELECT {SCORE_COLUMNS}, {BEATMAP_COLUMNS}
                FROM scores_new s
                INNER JOIN beatmaps b ON b.beatmap_md5 = s.beatmap_md5
                WHERE s.id IN ({placeholders})""",
            {f"id{i}": score_id for i, score_id in enumerate(score_ids)},
        )
        return [ScoreWithBeatmap(**score_row_to_data(row)) for row in rows]

    async def list_player_best(
        self,
        player_id: int,
        mode: int,
        custom_mode: int,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ScoreWithBeatmap]:
        client, variant = divmod(custom_mode, 3)
        rows = await self._mysql.fetch_all(
            # The page's ids come first, so the plays before it are never read in full.
            f"""SELECT {SCORE_COLUMNS}, {BEATMAP_COLUMNS}
                FROM (
                    SELECT s.id
                    FROM scores_new s
                    INNER JOIN beatmaps b ON b.beatmap_md5 = s.beatmap_md5
                    WHERE s.user_id = :player_id AND s.ruleset_id = :mode
                      AND s.variant = :variant{_client_filter(client)}{_pp_filter(client)}
                    ORDER BY s.pp DESC, s.id DESC
                    LIMIT :limit OFFSET :offset
                ) page
                INNER JOIN scores_new s ON s.id = page.id
                INNER JOIN beatmaps b ON b.beatmap_md5 = s.beatmap_md5
                ORDER BY s.pp DESC, s.id DESC""",
            {
                "player_id": player_id,
                "mode": mode,
                "variant": variant,
                "limit": limit,
                "offset": offset,
            },
        )
        return [ScoreWithBeatmap(**score_row_to_data(row, client)) for row in rows]

    async def list_player_recent(
        self,
        player_id: int,
        mode: int,
        custom_mode: int,
        limit: int = 50,
        offset: int = 0,
        exclude_failed: bool = False,
    ) -> list[ScoreWithBeatmap]:
        client, variant = divmod(custom_mode, 3)
        passed_only = " AND s.status >= 2" if exclude_failed else ""
        rows = await self._mysql.fetch_all(
            # Every play is after 2000. Being a range, that has MySQL check the client in the index instead of
            # reading each of the other client's plays.
            f"""SELECT /*+ INDEX(s user_recent) */ {SCORE_COLUMNS}, {BEATMAP_COLUMNS}
                FROM scores_new s
                INNER JOIN beatmaps b ON b.beatmap_md5 = s.beatmap_md5
                WHERE s.user_id = :player_id AND s.ruleset_id = :mode AND s.variant = :variant
                  AND s.ended_at > '2000-01-01'{_client_filter(client)}{passed_only}
                ORDER BY s.ended_at DESC, s.id DESC
                LIMIT :limit OFFSET :offset""",
            {
                "player_id": player_id,
                "mode": mode,
                "variant": variant,
                "limit": limit,
                "offset": offset,
            },
        )
        return [ScoreWithBeatmap(**score_row_to_data(row, client)) for row in rows]

    async def list_player_firsts(
        self,
        player_id: int,
        mode: int,
        custom_mode: int,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ScoreWithBeatmap]:
        client, variant = divmod(custom_mode, 3)
        if client == _LAZER:
            return []

        rows = await self._mysql.fetch_all(
            f"""SELECT {SCORE_COLUMNS}, {BEATMAP_COLUMNS}
                FROM first_places f
                INNER JOIN scores_new s ON s.id = f.score_id
                INNER JOIN beatmaps b ON b.beatmap_md5 = f.beatmap_md5
                WHERE f.user_id = :player_id AND f.mode = :mode AND f.relax = :variant
                ORDER BY f.timestamp DESC
                LIMIT :limit OFFSET :offset""",
            {
                "player_id": player_id,
                "mode": mode,
                "variant": variant,
                "limit": limit,
                "offset": offset,
            },
        )
        return [ScoreWithBeatmap(**score_row_to_data(row)) for row in rows]

    async def list_player_pinned(
        self,
        player_id: int,
        mode: int,
        custom_mode: int,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ScoreWithBeatmap]:
        client, variant = divmod(custom_mode, 3)
        if client == _LAZER:
            return []

        rows = await self._mysql.fetch_all(
            f"""SELECT {SCORE_COLUMNS}, {BEATMAP_COLUMNS}
                FROM user_pinned p
                INNER JOIN scores_new s ON s.id = p.scoreid
                INNER JOIN beatmaps b ON b.beatmap_md5 = s.beatmap_md5
                WHERE p.userid = :player_id AND s.ruleset_id = :mode
                  AND s.variant = :variant AND s.client = {_STABLE}
                ORDER BY p.pin_date DESC
                LIMIT :limit OFFSET :offset""",
            {
                "player_id": player_id,
                "mode": mode,
                "variant": variant,
                "limit": limit,
                "offset": offset,
            },
        )
        return [ScoreWithBeatmap(**score_row_to_data(row)) for row in rows]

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
        client, variant = divmod(custom_mode, 3)
        rows = await self._mysql.fetch_all(
            f"{_top_plays_select(mode, variant, client, mods)} LIMIT :limit OFFSET :offset",
            {"limit": limit, "offset": offset},
        )
        return [ScoreTopPlay(**score_row_to_data(row, client)) for row in rows]

    async def list_top_plays_all_modes(self) -> list[ScoreTopPlayWithMode]:
        """The highest play of each client in every mode."""
        selects = [
            f"({_top_plays_select(mode, variant, client)} LIMIT 1)"
            for client in (_STABLE, _LAZER)
            for variant, modes in enumerate(VARIANT_MODES)
            for mode in modes
        ]
        rows = await self._mysql.fetch_all(" UNION ALL ".join(selects), {})
        plays = [
            ScoreTopPlayWithMode(
                **score_row_to_data(row)
                | {"custom_mode": row["client"] * 3 + row["variant"]}
            )
            for row in rows
        ]
        return sorted(plays, key=lambda p: (-p.pp, p.custom_mode, p.play_mode))

    async def list_beatmap_scores(
        self,
        beatmap_md5: str,
        mode: int,
        custom_mode: int,
        limit: int = 50,
        offset: int = 0,
        dodge_the_beat: bool = False,
    ) -> list[ScoreWithPlayer]:
        client, variant = divmod(custom_mode, 3)
        if client == _BOTH:
            return await self._list_overall_beatmap_scores(
                beatmap_md5, mode, variant, limit, offset
            )

        rows = await self._mysql.fetch_all(
            # Every pp is at least 0, a range for the same reason as in list_player_recent.
            f"""SELECT {SCORE_COLUMNS}, {_PLAYER_COLUMNS}
                FROM scores_new s
                INNER JOIN users u ON u.id = s.user_id
                WHERE s.beatmap_md5 = :beatmap_md5 AND s.ruleset_id = :mode
                  AND s.variant = :variant AND s.client = {client} AND s.status = 3
                  AND s.pp >= 0 AND u.privileges & 1 > 0
                ORDER BY {_pp_order(dodge_the_beat and client == _STABLE)}
                LIMIT :limit OFFSET :offset""",
            {
                "beatmap_md5": beatmap_md5,
                "mode": mode,
                "variant": variant,
                "limit": limit,
                "offset": offset,
            },
        )
        return [_board_score(row, client) for row in rows]

    async def _list_overall_beatmap_scores(
        self, beatmap_md5: str, mode: int, variant: int, limit: int, offset: int
    ) -> list[ScoreWithPlayer]:
        """One entry per player, the better of their stable best and their lazer plays. Stable plays compete with
        their score converted to lazer's scoring, so one that hasn't been converted yet is left off."""
        order = _overall_board_order(variant)
        rows = await self._mysql.fetch_all(
            f"""SELECT {SCORE_COLUMNS}, {_PLAYER_COLUMNS}
                FROM (
                    -- The index holds all of this, but on a big map MySQL would rather look each player up.
                    SELECT /*+ JOIN_ORDER(s, u) INDEX(s map_board) */
                           s.id, ROW_NUMBER() OVER (PARTITION BY s.user_id ORDER BY {order}) AS place
                    FROM scores_new s
                    INNER JOIN users u ON u.id = s.user_id
                    WHERE s.beatmap_md5 = :beatmap_md5 AND s.ruleset_id = :mode
                      AND s.variant = :variant AND s.status >= 2
                      AND (s.status = 3 OR s.client = {_LAZER}) AND s.ranked_mods = 1
                      AND s.total_score IS NOT NULL AND u.privileges & 1 > 0
                ) best
                INNER JOIN scores_new s ON s.id = best.id
                INNER JOIN users u ON u.id = s.user_id
                WHERE best.place = 1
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
        return [_board_score(row, _BOTH) for row in rows]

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
        client, variant = divmod(custom_mode, 3)
        rows = await self._mysql.fetch_all(
            f"""SELECT {SCORE_COLUMNS}, {_PLAYER_COLUMNS}
                FROM scores_new s
                INNER JOIN users u ON u.id = s.user_id
                WHERE s.beatmap_md5 = :beatmap_md5 AND s.user_id = :player_id
                  AND s.ruleset_id = :mode AND s.variant = :variant{_client_filter(client)}
                  AND s.status >= 2 AND s.ranked_mods = 1
                ORDER BY {_pp_order(dodge_the_beat and client == _STABLE)}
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
        return [_board_score(row, client) for row in rows]
