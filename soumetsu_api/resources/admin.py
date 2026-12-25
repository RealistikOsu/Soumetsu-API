from __future__ import annotations

import json
import time

from soumetsu_api.adapters.mysql import ImplementsMySQL
from soumetsu_api.adapters.redis import RedisClient
from soumetsu_api.constants import stats_params
from soumetsu_api.utilities.validation import safe_username


class AdminRepository:
    __slots__ = ("_mysql", "_redis")

    def __init__(self, mysql: ImplementsMySQL, redis: RedisClient) -> None:
        self._mysql = mysql
        self._redis = redis

    # bancho disconnects the player when it hears this.
    async def publish_ban(self, user_id: int) -> None:
        await self._redis.publish("peppy:ban", user_id)

    # bancho reads the player's privileges again when it hears this, and hides them if they are restricted.
    async def publish_privileges(self, user_id: int) -> None:
        await self._redis.publish("peppy:refresh_privs", user_id)

    # The website's staffLog.ts lists the actions and what each keeps in extra.
    async def create_staff_log(
        self,
        user_id: int,
        action: str,
        target_id: int | None,
        extra: dict[str, str | int],
    ) -> int:
        return await self._mysql.execute(
            """INSERT INTO staff_logs (user_id, action, target_id, extra)
               VALUES (:user_id, :action, :target_id, :extra)""",
            {
                "user_id": user_id,
                "action": action,
                "target_id": target_id,
                "extra": json.dumps(extra),
            },
        )

    async def ban_user(self, user_id: int, reason: str = "") -> None:
        await self._mysql.execute(
            """UPDATE users SET privileges = privileges & ~3,
                               ban_datetime = :ban_time,
                               ban_reason = :reason
               WHERE id = :user_id""",
            {
                "user_id": user_id,
                "ban_time": str(int(time.time())),
                "reason": reason,
            },
        )

    async def restrict_user(self, user_id: int, reason: str = "") -> None:
        await self._mysql.execute(
            """UPDATE users SET privileges = privileges & ~1,
                               ban_datetime = :ban_time,
                               ban_reason = :reason
               WHERE id = :user_id""",
            {
                "user_id": user_id,
                "ban_time": str(int(time.time())),
                "reason": reason,
            },
        )

    async def unrestrict_user(self, user_id: int) -> None:
        await self._mysql.execute(
            """UPDATE users SET privileges = privileges | 3,
                               ban_datetime = '0',
                               ban_reason = ''
               WHERE id = :user_id""",
            {"user_id": user_id},
        )

    async def update_user(
        self,
        user_id: int,
        username: str | None = None,
        email: str | None = None,
        country: str | None = None,
        silence_end: int | None = None,
        notes: str | None = None,
    ) -> None:
        updates = []
        params: dict[str, int | str] = {"user_id": user_id}

        if username is not None:
            updates.append("username = :username")
            updates.append("username_safe = :username_safe")
            params["username"] = username
            params["username_safe"] = safe_username(username)

        if email is not None:
            updates.append("email = :email")
            params["email"] = email

        if country is not None:
            updates.append("country = :country")
            params["country"] = country

        if silence_end is not None:
            updates.append("silence_end = :silence_end")
            params["silence_end"] = silence_end

        if notes is not None:
            updates.append("notes = :notes")
            params["notes"] = notes

        if not updates:
            return

        query = f"UPDATE users SET {', '.join(updates)} WHERE id = :user_id"
        await self._mysql.execute(query, params)

    async def wipe_user_stats(
        self,
        user_id: int,
        mode: int | None = None,
        custom_mode: int = 0,
    ) -> None:
        """Wipes one mode of a custom mode, or all of them."""
        await self._mysql.execute(
            """UPDATE user_stats SET
                pp = 0,
                ranked_score = 0,
                total_score = 0,
                playcount = 0,
                accuracy = 0,
                total_hits = 0,
                playtime = 0,
                max_combo = 0,
                replays_watched = 0,
                level = 1
                WHERE user_id = :user_id AND client = :client AND variant = :variant
                AND (:mode IS NULL OR mode = :mode)""",
            {"user_id": user_id, **stats_params(0, custom_mode), "mode": mode},
        )
