from __future__ import annotations

import math
import time
from bisect import bisect_right

from pydantic import BaseModel

from soumetsu_api.adapters.mysql import ImplementsMySQL
from soumetsu_api.adapters.redis import RedisClient
from soumetsu_api.constants import OVERALL_VARIANTS
from soumetsu_api.constants import CustomMode
from soumetsu_api.constants import OverallMode
from soumetsu_api.constants import stats_params


class LeaderboardModeStats(BaseModel):
    pp: int
    accuracy: float
    playcount: int
    level: float
    ranked_score: int = 0


class LeaderboardEntry(BaseModel):
    id: int
    username: str
    country: str
    privileges: int
    chosen_mode: LeaderboardModeStats
    global_rank: int
    country_rank: int
    coins: int = 0


class FirstPlaceEntry(BaseModel):
    player_id: int
    username: str
    score_id: int
    beatmap_md5: str
    song_name: str
    pp: float
    achieved_at: int
    mode: int


LEADERBOARD_KEY_PREFIXES = {
    CustomMode.VANILLA: "ripple:leaderboard",
    CustomMode.RELAX: "ripple:leaderboard_relax",
    CustomMode.AUTOPILOT: "ripple:leaderboard_ap",
    CustomMode.LAZER: "ripple:leaderboard_lazer",
    CustomMode.LAZER_RELAX: "ripple:leaderboard_lazer_relax",
    CustomMode.LAZER_AUTOPILOT: "ripple:leaderboard_lazer_ap",
    OverallMode.VANILLA: "ripple:leaderboard_all",
    OverallMode.RELAX: "ripple:leaderboard_all_relax",
    OverallMode.AUTOPILOT: "ripple:leaderboard_all_ap",
}

LEADERBOARD_MODES = ("std", "taiko", "ctb", "mania")


def _build_leaderboard_key(
    custom_mode: int,
    mode: int,
    country: str | None = None,
    keys: int | None = None,
) -> str:
    base_key = f"{LEADERBOARD_KEY_PREFIXES[custom_mode]}:{LEADERBOARD_MODES[mode]}"
    if keys:
        base_key += f"_{keys}k"

    if country:
        return f"{base_key}:{country.lower()}"
    return base_key


# The curve of zxq.co/ripple/ocl, which the v1 API serves.
def _required_score(level: int) -> int:
    if level > 100:
        return 26931190829 + 100000000000 * (level - 100)
    if level > 1:
        return math.floor(
            5000 / 3 * (4 * level**3 - 3 * level**2 - level)
            + math.floor(1.25 * 1.8 ** (level - 60)),
        )
    return 1


_REQUIRED_SCORES = [_required_score(level) for level in range(1, 101)]


def calculate_level(total_score: int) -> float:
    if total_score < 1:
        return 0.0

    level = bisect_right(_REQUIRED_SCORES, total_score)
    if level == 100:
        level = max(100, 100 + (total_score - 26931190829) // 100000000000)

    required = _required_score(level)
    return level + (total_score - required) / (_required_score(level + 1) - required)


def _counters(custom_mode: int, user_ids: str) -> tuple[str, str]:
    """The table plays and scores are read from, and the join it needs. Overall totals only hold pp and accuracy,
    so there they are stable's and lazer's added together."""
    if custom_mode not in OVERALL_VARIANTS:
        return "s", ""
    return (
        "c",
        f"""
                LEFT JOIN (
                    SELECT user_id, CAST(SUM(playcount) AS SIGNED) AS playcount,
                           CAST(SUM(total_score) AS SIGNED) AS total_score,
                           CAST(SUM(ranked_score) AS SIGNED) AS ranked_score
                    FROM user_stats
                    WHERE user_id IN ({user_ids}) AND client < 2
                      AND variant = :variant AND mode = :mode
                    GROUP BY user_id
                ) c ON c.user_id = s.user_id""",
    )


# Nearly every request reads the overall setting, so each worker remembers it for a few seconds.
_OVERALL_TTL = 5.0
_overall: tuple[float, bool] | None = None


class LeaderboardRepository:
    __slots__ = ("_mysql", "_redis")

    def __init__(self, mysql: ImplementsMySQL, redis: RedisClient) -> None:
        self._mysql = mysql
        self._redis = redis

    async def is_overall_enabled(self) -> bool:
        global _overall
        if _overall is not None and time.monotonic() < _overall[0]:
            return _overall[1]

        value = await self._mysql.fetch_val(
            "SELECT value_int FROM system_settings WHERE name = 'overall_leaderboards'",
        )
        _overall = (time.monotonic() + _OVERALL_TTL, bool(value))
        return _overall[1]

    async def get_global(
        self,
        mode: int,
        custom_mode: int,
        limit: int = 50,
        offset: int = 0,
        keys: int | None = None,
    ) -> list[LeaderboardEntry]:
        key = _build_leaderboard_key(custom_mode, mode, keys=keys)
        user_ids = await self._redis.zrevrange(key, offset, offset + limit - 1)

        if not user_ids:
            return []

        return await self._fetch_users_with_ranks(
            user_ids,
            mode,
            custom_mode,
            offset,
            keys,
        )

    async def get_country(
        self,
        country: str,
        mode: int,
        custom_mode: int,
        limit: int = 50,
        offset: int = 0,
        keys: int | None = None,
    ) -> list[LeaderboardEntry]:
        key = _build_leaderboard_key(custom_mode, mode, country, keys)
        user_ids = await self._redis.zrevrange(key, offset, offset + limit - 1)

        if not user_ids:
            return []

        return await self._fetch_users_with_ranks(
            user_ids,
            mode,
            custom_mode,
            offset,
            keys,
        )

    async def get_user_global_rank(
        self,
        user_id: int,
        mode: int,
        custom_mode: int,
    ) -> int:
        key = _build_leaderboard_key(custom_mode, mode)
        rank = await self._redis.zrevrank(key, str(user_id))
        if rank is None:
            return 0
        return rank + 1

    async def get_user_ranks(
        self,
        lookups: list[tuple[int, int, int, str | None]],
        keys: int | None = None,
    ) -> list[int]:
        """Takes (user_id, mode, custom_mode, country) lookups in one round trip."""

        pipe = self._redis.pipeline(transaction=False)
        for user_id, mode, custom_mode, country in lookups:
            key = _build_leaderboard_key(custom_mode, mode, country, keys)
            pipe.zrevrank(key, str(user_id))

        return [0 if rank is None else rank + 1 for rank in await pipe.execute()]

    async def get_user_pp(
        self,
        user_id: int,
        mode: int,
        custom_mode: int,
    ) -> float | None:
        key = _build_leaderboard_key(custom_mode, mode)
        return await self._redis.zscore(key, str(user_id))

    async def _fetch_users_with_ranks(
        self,
        user_ids: list[str],
        mode: int,
        custom_mode: int,
        base_offset: int,
        keys: int | None,
    ) -> list[LeaderboardEntry]:
        if not user_ids:
            return []

        placeholders = ", ".join(f":id_{i}" for i in range(len(user_ids)))
        params = {f"id_{i}": int(uid) for i, uid in enumerate(user_ids)}
        stats = stats_params(mode, custom_mode)

        if keys:
            # Plays and score aren't counted by keys.
            params.update(client=stats["client"], keys=keys)
            query = f"""
                SELECT u.id, u.username, u.country, u.privileges,
                       s.pp, s.accuracy, 0 AS playcount, 0 AS total_score, 0 AS ranked_score,
                       u.coins
                FROM user_mania_key_stats s
                INNER JOIN users u ON s.user_id = u.id
                WHERE s.user_id IN ({placeholders})
                AND s.client = :client AND s.key_count = :keys
            """
        else:
            params.update(stats)
            counters, join = _counters(custom_mode, placeholders)
            query = f"""
                SELECT u.id, u.username, u.country, u.privileges, s.pp, s.accuracy,
                       {counters}.playcount, {counters}.total_score, {counters}.ranked_score,
                       u.coins
                FROM user_stats s
                INNER JOIN users u ON s.user_id = u.id{join}
                WHERE s.user_id IN ({placeholders})
                AND s.client = :client AND s.variant = :variant AND s.mode = :mode
            """

        rows = await self._mysql.fetch_all(query, params)
        user_data = {row["id"]: row for row in rows}

        ranked = [
            (base_offset + i + 1, user_data[int(uid)])
            for i, uid in enumerate(user_ids)
            if int(uid) in user_data
        ]
        country_ranks = await self.get_user_ranks(
            [(row["id"], mode, custom_mode, row["country"]) for _, row in ranked],
            keys,
        )

        entries = []
        for (global_rank, row), country_rank in zip(ranked, country_ranks):
            entries.append(
                LeaderboardEntry(
                    id=row["id"],
                    username=row["username"],
                    country=row["country"],
                    privileges=row["privileges"],
                    chosen_mode=LeaderboardModeStats(
                        pp=row["pp"],
                        accuracy=row["accuracy"],
                        playcount=row["playcount"],
                        level=calculate_level(row["total_score"]),
                        ranked_score=row["ranked_score"],
                    ),
                    global_rank=global_rank,
                    country_rank=country_rank,
                    coins=row["coins"] or 0,
                ),
            )

        return entries

    async def list_sorted(
        self,
        mode: int,
        custom_mode: int,
        sort: str,
        country: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[LeaderboardEntry]:
        # Coins don't depend on the mode, so they are ranked even under one that doesn't exist, such as relax
        # mania. The score board has to be able to start from user_stats to use an index.
        if sort == "coins":
            join, order = "LEFT JOIN", "u.coins DESC, u.id"
        else:
            join, order = "INNER JOIN", "s.ranked_score DESC, s.user_id"

        country_filter = "AND u.country = :country" if country else ""
        params: dict[str, str | int] = {
            **stats_params(mode, custom_mode),
            "limit": limit,
            "offset": offset,
        }
        if country:
            params["country"] = country.upper()

        counters, counters_join, page_filter = "s", "", ""
        if custom_mode in OVERALL_VARIANTS:
            # Adding everybody up is slow, so only the page's players are, once it's known who is on it.
            user_ids = await self._list_overall_sorted_ids(sort, country_filter, params)
            if not user_ids:
                return []
            placeholders = ", ".join(f":id_{i}" for i in range(len(user_ids)))
            params.update({f"id_{i}": uid for i, uid in enumerate(user_ids)}, offset=0)
            counters, counters_join = _counters(custom_mode, placeholders)
            page_filter = f"AND u.id IN ({placeholders})"
            order = f"FIELD(u.id, {placeholders})"

        query = f"""
            SELECT u.id, u.username, u.country, u.privileges, s.pp, s.accuracy,
                   {counters}.playcount, {counters}.total_score, {counters}.ranked_score,
                   u.coins
            FROM users u
            {join} user_stats s ON s.user_id = u.id
                AND s.client = :client AND s.variant = :variant AND s.mode = :mode{counters_join}
            WHERE u.privileges & 1 = 1
            {country_filter}
            {page_filter}
            ORDER BY {order}
            LIMIT :limit OFFSET :offset
        """
        rows = await self._mysql.fetch_all(query, params)

        return [
            LeaderboardEntry(
                id=row["id"],
                username=row["username"],
                country=row["country"],
                privileges=row["privileges"],
                chosen_mode=LeaderboardModeStats(
                    pp=row["pp"] or 0,
                    accuracy=row["accuracy"] or 0.0,
                    playcount=row["playcount"] or 0,
                    level=calculate_level(row["total_score"] or 0),
                    ranked_score=row["ranked_score"] or 0,
                ),
                global_rank=offset + i + 1,
                country_rank=0,
                coins=row["coins"] or 0,
            )
            for i, row in enumerate(rows)
        ]

    async def _list_overall_sorted_ids(
        self, sort: str, country_filter: str, params: dict[str, str | int],
    ) -> list[int]:
        if sort == "coins":
            query = f"""
                SELECT u.id FROM users u
                WHERE u.privileges & 1 = 1 {country_filter}
                ORDER BY u.coins DESC, u.id
                LIMIT :limit OFFSET :offset
            """
            unused = ("client", "variant", "mode")
        else:
            query = f"""
                SELECT s.user_id AS id
                FROM user_stats s
                INNER JOIN users u ON u.id = s.user_id
                WHERE s.client IN (0, 1) AND s.variant = :variant AND s.mode = :mode
                AND s.ranked_score > 0 AND u.privileges & 1 = 1 {country_filter}
                GROUP BY s.user_id
                ORDER BY SUM(s.ranked_score) DESC, s.user_id
                LIMIT :limit OFFSET :offset
            """
            unused = ("client",)
        rows = await self._mysql.fetch_all(
            query, {key: value for key, value in params.items() if key not in unused},
        )
        return [row["id"] for row in rows]

    async def list_oldest_firsts(
        self,
        mode: int,
        custom_mode: int,
        limit: int = 50,
        offset: int = 0,
    ) -> list[FirstPlaceEntry]:
        query = """
            SELECT f.user_id as player_id, u.username, f.score_id, f.beatmap_md5,
                   b.song_name, f.pp, f.timestamp as achieved_at, f.mode
            FROM first_places f
            INNER JOIN users u ON f.user_id = u.id
            INNER JOIN beatmaps b ON f.beatmap_md5 = b.beatmap_md5
            WHERE f.mode = :mode
            AND f.relax = :relax
            AND u.privileges & 1 = 1
            ORDER BY f.timestamp ASC
            LIMIT :limit OFFSET :offset
        """
        rows = await self._mysql.fetch_all(
            query,
            {"mode": mode, "relax": custom_mode, "limit": limit, "offset": offset},
        )

        return [FirstPlaceEntry(**row) for row in rows]

    async def get_rank_for_pp(
        self,
        pp: int,
        mode: int,
        custom_mode: int,
    ) -> int:
        key = _build_leaderboard_key(custom_mode, mode)
        count = await self._redis.zcount(key, f"({pp}", "+inf")
        return count + 1

    async def get_total_ranked_users(
        self,
        mode: int,
        custom_mode: int,
    ) -> int:
        key = _build_leaderboard_key(custom_mode, mode)
        return await self._redis.zcard(key)

    async def get_country_total_ranked_users(
        self,
        mode: int,
        custom_mode: int,
        country: str,
    ) -> int:
        key = _build_leaderboard_key(custom_mode, mode, country)
        return await self._redis.zcard(key)
