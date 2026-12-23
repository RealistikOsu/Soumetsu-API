from __future__ import annotations

from dataclasses import dataclass
from typing import override

from fastapi import status

from soumetsu_api.constants import OVERALL_VARIANTS
from soumetsu_api.constants import has_key_rankings
from soumetsu_api.constants import is_valid_custom_mode
from soumetsu_api.constants import is_valid_mode
from soumetsu_api.resources.leaderboard import FirstPlaceEntry
from soumetsu_api.resources.leaderboard import LeaderboardEntry
from soumetsu_api.services._common import AbstractContext
from soumetsu_api.services._common import ServiceError
from soumetsu_api.services._common import is_board_offered


class LeaderboardError(ServiceError):
    INVALID_MODE = "invalid_mode"
    INVALID_CUSTOM_MODE = "invalid_custom_mode"
    INVALID_KEYS = "invalid_keys"

    @override
    def service(self) -> str:
        return "leaderboard"

    @override
    def status_code(self) -> int:
        match self:
            case (
                LeaderboardError.INVALID_MODE
                | LeaderboardError.INVALID_CUSTOM_MODE
                | LeaderboardError.INVALID_KEYS
            ):
                return status.HTTP_400_BAD_REQUEST
            case _:
                return status.HTTP_500_INTERNAL_SERVER_ERROR


@dataclass
class LeaderboardModeStatsResult:
    pp: int
    accuracy: float
    playcount: int
    level: float
    ranked_score: int


@dataclass
class LeaderboardEntryResult:
    id: int
    username: str
    country: str
    privileges: int
    chosen_mode: LeaderboardModeStatsResult
    global_rank: int
    country_rank: int
    coins: int


@dataclass
class FirstPlaceResult:
    player_id: int
    username: str
    score_id: int
    beatmap_md5: str
    song_name: str
    pp: float
    achieved_at: int
    mode: int


def _entry_to_result(e: LeaderboardEntry) -> LeaderboardEntryResult:
    return LeaderboardEntryResult(
        id=e.id,
        username=e.username,
        country=e.country,
        privileges=e.privileges,
        chosen_mode=LeaderboardModeStatsResult(
            pp=e.chosen_mode.pp,
            accuracy=e.chosen_mode.accuracy,
            playcount=e.chosen_mode.playcount,
            level=e.chosen_mode.level,
            ranked_score=e.chosen_mode.ranked_score,
        ),
        global_rank=e.global_rank,
        country_rank=e.country_rank,
        coins=e.coins,
    )


def _first_to_result(f: FirstPlaceEntry) -> FirstPlaceResult:
    return FirstPlaceResult(
        player_id=f.player_id,
        username=f.username,
        score_id=f.score_id,
        beatmap_md5=f.beatmap_md5,
        song_name=f.song_name,
        pp=f.pp,
        achieved_at=f.achieved_at,
        mode=f.mode,
    )


async def get_global(
    ctx: AbstractContext,
    mode: int = 0,
    custom_mode: int = 0,
    page: int = 1,
    limit: int = 50,
    sort: str = "pp",
    keys: int | None = None,
) -> LeaderboardError.OnSuccess[list[LeaderboardEntryResult]]:
    if not is_valid_mode(mode):
        return LeaderboardError.INVALID_MODE

    if not await is_board_offered(ctx, custom_mode):
        return LeaderboardError.INVALID_CUSTOM_MODE

    # Overall totals only hold pp and accuracy.
    if custom_mode in OVERALL_VARIANTS and sort != "pp":
        return LeaderboardError.INVALID_CUSTOM_MODE

    if keys and (sort != "pp" or not has_key_rankings(mode, custom_mode)):
        return LeaderboardError.INVALID_KEYS

    if limit > 100:
        limit = 100
    offset = (page - 1) * limit

    if sort == "pp":
        entries = await ctx.leaderboard.get_global(
            mode, custom_mode, limit, offset, keys
        )
    else:
        entries = await ctx.leaderboard.list_sorted(
            mode,
            custom_mode,
            sort,
            limit=limit,
            offset=offset,
        )
    return [_entry_to_result(e) for e in entries]


async def get_country(
    ctx: AbstractContext,
    country: str,
    mode: int = 0,
    custom_mode: int = 0,
    page: int = 1,
    limit: int = 50,
    sort: str = "pp",
    keys: int | None = None,
) -> LeaderboardError.OnSuccess[list[LeaderboardEntryResult]]:
    if not is_valid_mode(mode):
        return LeaderboardError.INVALID_MODE

    if not await is_board_offered(ctx, custom_mode):
        return LeaderboardError.INVALID_CUSTOM_MODE

    # Overall totals only hold pp and accuracy.
    if custom_mode in OVERALL_VARIANTS and sort != "pp":
        return LeaderboardError.INVALID_CUSTOM_MODE

    if keys and (sort != "pp" or not has_key_rankings(mode, custom_mode)):
        return LeaderboardError.INVALID_KEYS

    if limit > 100:
        limit = 100
    offset = (page - 1) * limit

    if sort == "pp":
        entries = await ctx.leaderboard.get_country(
            country,
            mode,
            custom_mode,
            limit,
            offset,
            keys,
        )
    else:
        entries = await ctx.leaderboard.list_sorted(
            mode,
            custom_mode,
            sort,
            country=country,
            limit=limit,
            offset=offset,
        )
    return [_entry_to_result(e) for e in entries]


async def get_user_rank(
    ctx: AbstractContext,
    user_id: int,
    mode: int = 0,
    custom_mode: int = 0,
) -> LeaderboardError.OnSuccess[int]:
    if not is_valid_mode(mode):
        return LeaderboardError.INVALID_MODE

    if not await is_board_offered(ctx, custom_mode):
        return LeaderboardError.INVALID_CUSTOM_MODE

    return await ctx.leaderboard.get_user_global_rank(user_id, mode, custom_mode)


async def get_rank_for_pp(
    ctx: AbstractContext,
    pp: int,
    mode: int = 0,
    custom_mode: int = 0,
) -> LeaderboardError.OnSuccess[int]:
    if not is_valid_mode(mode):
        return LeaderboardError.INVALID_MODE

    if not await is_board_offered(ctx, custom_mode):
        return LeaderboardError.INVALID_CUSTOM_MODE

    return await ctx.leaderboard.get_rank_for_pp(pp, mode, custom_mode)


async def get_total_ranked_users(
    ctx: AbstractContext,
    mode: int = 0,
    custom_mode: int = 0,
) -> LeaderboardError.OnSuccess[int]:
    if not is_valid_mode(mode):
        return LeaderboardError.INVALID_MODE

    if not await is_board_offered(ctx, custom_mode):
        return LeaderboardError.INVALID_CUSTOM_MODE

    return await ctx.leaderboard.get_total_ranked_users(mode, custom_mode)


async def list_oldest_firsts(
    ctx: AbstractContext,
    mode: int = 0,
    custom_mode: int = 0,
    page: int = 1,
    limit: int = 50,
) -> LeaderboardError.OnSuccess[list[FirstPlaceResult]]:
    if not is_valid_mode(mode):
        return LeaderboardError.INVALID_MODE

    if not is_valid_custom_mode(custom_mode):
        return LeaderboardError.INVALID_CUSTOM_MODE

    if limit > 100:
        limit = 100
    offset = (page - 1) * limit

    entries = await ctx.leaderboard.list_oldest_firsts(mode, custom_mode, limit, offset)
    return [_first_to_result(f) for f in entries]
