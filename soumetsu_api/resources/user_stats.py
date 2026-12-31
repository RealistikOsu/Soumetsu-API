from __future__ import annotations

from pydantic import BaseModel

from soumetsu_api.adapters.mysql import ImplementsMySQL
from soumetsu_api.constants import OVERALL_VARIANTS
from soumetsu_api.constants import VARIANT_MODES
from soumetsu_api.constants import stats_params
from soumetsu_api.resources.leaderboard import calculate_level


class UserStatsData(BaseModel):
    pp: int
    accuracy: float
    playcount: int
    total_score: int
    ranked_score: int
    total_hits: int
    playtime: int
    max_combo: int
    replays_watched: int
    level: int


class ManiaKeyStats(BaseModel):
    key_count: int
    pp: int
    accuracy: float


class UserSettingsData(BaseModel):
    username_aka: str
    favourite_mode: int
    prefer_relax: int
    play_style: int
    show_country: bool
    custom_badge_icon: str
    custom_badge_name: str
    show_custom_badge: bool
    can_custom_badge: bool


class PreferredModeStats(BaseModel):
    mode: int
    custom_mode: int
    pp: int
    accuracy: float
    playcount: int


class UserStatsRepository:
    __slots__ = ("_mysql",)

    def __init__(self, mysql: ImplementsMySQL) -> None:
        self._mysql = mysql

    async def initialise_all(self, user_id: int) -> None:
        await self._mysql.execute(
            "INSERT INTO user_profiles (user_id) VALUES (:user_id)",
            {"user_id": user_id},
        )

        rows = ", ".join(
            f"(:user_id, {client}, {variant}, {mode})"
            for client in range(3)
            for variant, modes in enumerate(VARIANT_MODES)
            for mode in modes
        )
        await self._mysql.execute(
            f"INSERT INTO user_stats (user_id, client, variant, mode) VALUES {rows}",
            {"user_id": user_id},
        )

    async def get_stats(
        self,
        user_id: int,
        mode: int,
        custom_mode: int,
    ) -> UserStatsData | None:
        if custom_mode in OVERALL_VARIANTS:
            return await self._get_overall_stats(user_id, mode, custom_mode)

        row = await self._mysql.fetch_one(
            """SELECT pp, accuracy, playcount, total_score, ranked_score,
                      total_hits, playtime, max_combo, replays_watched, level
               FROM user_stats
               WHERE user_id = :user_id AND client = :client
               AND variant = :variant AND mode = :mode""",
            {"user_id": user_id, **stats_params(mode, custom_mode)},
        )
        return UserStatsData(**row) if row else None

    async def _get_overall_stats(
        self, user_id: int, mode: int, custom_mode: int,
    ) -> UserStatsData | None:
        """The overall row only holds pp and accuracy, so the counters are stable's and lazer's added together."""
        row = await self._mysql.fetch_one(
            """SELECT MAX(IF(client = :client, pp, 0)) AS pp,
                      MAX(IF(client = :client, accuracy, 0)) AS accuracy,
                      CAST(SUM(playcount) AS SIGNED) AS playcount,
                      CAST(SUM(total_score) AS SIGNED) AS total_score,
                      CAST(SUM(ranked_score) AS SIGNED) AS ranked_score,
                      CAST(SUM(total_hits) AS SIGNED) AS total_hits,
                      CAST(SUM(playtime) AS SIGNED) AS playtime,
                      MAX(max_combo) AS max_combo,
                      CAST(SUM(replays_watched) AS SIGNED) AS replays_watched
               FROM user_stats
               WHERE user_id = :user_id AND variant = :variant AND mode = :mode
               HAVING COUNT(*) > 0""",
            {"user_id": user_id, **stats_params(mode, custom_mode)},
        )
        if not row:
            return None
        level = max(1, int(calculate_level(row["total_score"])))
        return UserStatsData(**row, level=level)

    async def list_mania_key_stats(
        self,
        user_id: int,
        client: int,
    ) -> list[ManiaKeyStats]:
        rows = await self._mysql.fetch_all(
            """SELECT key_count, pp, accuracy FROM user_mania_key_stats
               WHERE user_id = :user_id AND client = :client
               ORDER BY key_count""",
            {"user_id": user_id, "client": client},
        )
        return [ManiaKeyStats(**row) for row in rows]

    async def get_first_place_count(
        self,
        user_id: int,
        mode: int,
        custom_mode: int,
    ) -> int:
        query = """
            SELECT COUNT(*) FROM first_places
            WHERE user_id = :user_id
            AND mode = :mode
            AND relax = :relax
        """
        result = await self._mysql.fetch_val(
            query,
            {"user_id": user_id, "mode": mode, "relax": custom_mode},
        )
        return result or 0

    async def get_settings(self, user_id: int) -> UserSettingsData | None:
        row = await self._mysql.fetch_one(
            """SELECT username_aka, favourite_mode, prefer_relax,
                      play_style, show_country, custom_badge_icon,
                      custom_badge_name, show_custom_badge, can_custom_badge
               FROM user_profiles WHERE user_id = :user_id""",
            {"user_id": user_id},
        )
        if not row:
            return None

        return UserSettingsData(
            username_aka=row["username_aka"],
            favourite_mode=row["favourite_mode"],
            prefer_relax=row["prefer_relax"],
            play_style=row["play_style"],
            show_country=bool(row["show_country"]),
            custom_badge_icon=row["custom_badge_icon"] or "",
            custom_badge_name=row["custom_badge_name"] or "",
            show_custom_badge=bool(row["show_custom_badge"]),
            can_custom_badge=bool(row["can_custom_badge"]),
        )

    async def update_settings(
        self,
        user_id: int,
        username_aka: str | None = None,
        favourite_mode: int | None = None,
        prefer_relax: int | None = None,
        play_style: int | None = None,
        show_country: bool | None = None,
        custom_badge_icon: str | None = None,
        custom_badge_name: str | None = None,
        show_custom_badge: bool | None = None,
    ) -> None:
        updates = []
        params: dict[str, int | str | bool] = {"user_id": user_id}

        if username_aka is not None:
            updates.append("username_aka = :username_aka")
            params["username_aka"] = username_aka

        if favourite_mode is not None:
            updates.append("favourite_mode = :favourite_mode")
            params["favourite_mode"] = favourite_mode

        if prefer_relax is not None:
            updates.append("prefer_relax = :prefer_relax")
            params["prefer_relax"] = prefer_relax

        if play_style is not None:
            updates.append("play_style = :play_style")
            params["play_style"] = play_style

        if show_country is not None:
            updates.append("show_country = :show_country")
            params["show_country"] = int(show_country)

        if custom_badge_icon is not None:
            updates.append("custom_badge_icon = :custom_badge_icon")
            params["custom_badge_icon"] = custom_badge_icon

        if custom_badge_name is not None:
            updates.append("custom_badge_name = :custom_badge_name")
            params["custom_badge_name"] = custom_badge_name

        if show_custom_badge is not None:
            updates.append("show_custom_badge = :show_custom_badge")
            params["show_custom_badge"] = int(show_custom_badge)

        if not updates:
            return

        query = (
            f"UPDATE user_profiles SET {', '.join(updates)} WHERE user_id = :user_id"
        )
        await self._mysql.execute(query, params)

    async def get_userpage(self, user_id: int) -> str | None:
        result = await self._mysql.fetch_val(
            "SELECT userpage_content FROM user_profiles WHERE user_id = :user_id",
            {"user_id": user_id},
        )
        return result

    async def update_userpage(self, user_id: int, content: str) -> None:
        await self._mysql.execute(
            "UPDATE user_profiles SET userpage_content = :content WHERE user_id = :user_id",
            {"user_id": user_id, "content": content},
        )

    async def get_preferred_mode_stats(
        self,
        user_ids: list[int],
    ) -> dict[int, PreferredModeStats]:
        """The most played stable mode of each user who has played at all, in a single query."""
        if not user_ids:
            return {}

        placeholders = ", ".join(f":id_{i}" for i in range(len(user_ids)))
        rows = await self._mysql.fetch_all(
            f"""SELECT user_id, variant AS custom_mode, mode, pp, accuracy, playcount
                FROM user_stats
                WHERE user_id IN ({placeholders}) AND client = 0 AND playcount > 0
                ORDER BY playcount DESC, variant, mode""",
            {f"id_{i}": user_id for i, user_id in enumerate(user_ids)},
        )

        preferred: dict[int, PreferredModeStats] = {}
        for row in rows:
            preferred.setdefault(row["user_id"], PreferredModeStats(**row))
        return preferred
