from __future__ import annotations

import asyncio

from dataclasses import dataclass
from pathlib import Path
from typing import override

from fastapi import status

from soumetsu_api import settings
from soumetsu_api.constants import STABLE_CUSTOM_MODES
from soumetsu_api.constants import is_valid_mode
from soumetsu_api.resources.clans import CLAN_PERM_MEMBER
from soumetsu_api.resources.clans import CLAN_PERM_OWNER
from soumetsu_api.resources.clans import ClanData
from soumetsu_api.resources.clans import ClanLeaderboardRow
from soumetsu_api.resources.clans import ClanMemberData
from soumetsu_api.resources.clans import ClanMemberStats
from soumetsu_api.resources.leaderboard import calculate_level
from soumetsu_api.services._common import AbstractContext
from soumetsu_api.services._common import ServiceError
from soumetsu_api.utilities import crypto
from soumetsu_api.utilities.images import validate_image_magic
from soumetsu_api.utilities.mods import Mod


class ClanError(ServiceError):
    CLAN_NOT_FOUND = "clan_not_found"
    NOT_OWNER = "not_owner"
    NOT_MEMBER = "not_member"
    ALREADY_IN_CLAN = "already_in_clan"
    CLAN_FULL = "clan_full"
    INVALID_INVITE = "invalid_invite"
    NAME_TAKEN = "name_taken"
    TAG_TAKEN = "tag_taken"
    CANNOT_KICK_OWNER = "cannot_kick_owner"
    USER_NOT_IN_CLAN = "user_not_in_clan"
    INVALID_MODE = "invalid_mode"
    INVALID_CUSTOM_MODE = "invalid_custom_mode"
    FILE_TOO_LARGE = "file_too_large"
    INVALID_FILE_FORMAT = "invalid_file_format"
    UPLOAD_FAILED = "upload_failed"
    ICON_NOT_FOUND = "icon_not_found"

    @override
    def service(self) -> str:
        return "clans"

    @override
    def status_code(self) -> int:
        match self:
            case (
                ClanError.CLAN_NOT_FOUND
                | ClanError.USER_NOT_IN_CLAN
                | ClanError.ICON_NOT_FOUND
            ):
                return status.HTTP_404_NOT_FOUND
            case (
                ClanError.NOT_OWNER | ClanError.NOT_MEMBER | ClanError.CANNOT_KICK_OWNER
            ):
                return status.HTTP_403_FORBIDDEN
            case (
                ClanError.ALREADY_IN_CLAN
                | ClanError.CLAN_FULL
                | ClanError.NAME_TAKEN
                | ClanError.TAG_TAKEN
            ):
                return status.HTTP_409_CONFLICT
            case (
                ClanError.INVALID_INVITE
                | ClanError.INVALID_MODE
                | ClanError.INVALID_CUSTOM_MODE
                | ClanError.FILE_TOO_LARGE
                | ClanError.INVALID_FILE_FORMAT
            ):
                return status.HTTP_400_BAD_REQUEST
            case _:
                return status.HTTP_500_INTERNAL_SERVER_ERROR


@dataclass
class ClanResult:
    id: int
    name: str
    description: str
    tag: str
    member_limit: int
    member_count: int


@dataclass
class ClanMemberResult:
    user_id: int
    username: str
    country: str
    is_owner: bool


def _clan_to_result(c: ClanData, member_count: int) -> ClanResult:
    return ClanResult(
        id=c.id,
        name=c.name,
        description=c.description,
        tag=c.tag,
        member_limit=c.member_limit,
        member_count=member_count,
    )


@dataclass
class ClanStatsResult:
    total_pp: int
    total_ranked_score: int
    total_total_score: int
    rank: int


@dataclass
class ClanModeStatsResult:
    pp: int
    ranked_score: int
    total_score: int
    playcount: int


@dataclass
class ClanLeaderboardEntryResult:
    id: int
    name: str
    tag: str
    chosen_mode: ClanModeStatsResult
    rank: int
    member_count: int


@dataclass
class ClanTopScoreResult:
    id: int
    is_stable: bool
    player_id: int
    username: str
    pp: float
    accuracy: float
    mods: int
    max_combo: int
    playback_rate: float
    mods_json: list[Mod] | None
    beatmap_id: int
    beatmapset_id: int
    song_name: str
    difficulty: float
    ranked: int


@dataclass
class ClanMemberLeaderboardResult:
    id: int
    username: str
    country: str
    pp: int
    accuracy: float
    playcount: int
    level: float


def _compute_weighted_pp(member_stats: list[ClanMemberStats]) -> int:
    total = 0.0
    for i, m in enumerate(member_stats):
        total += m.pp * (0.95**i)
    return int(total)


def _member_to_result(m: ClanMemberData) -> ClanMemberResult:
    return ClanMemberResult(
        user_id=m.user_id,
        username=m.username,
        country=m.country,
        is_owner=m.perms == CLAN_PERM_OWNER,
    )


async def get_clan(
    ctx: AbstractContext,
    clan_id: int,
) -> ClanError.OnSuccess[ClanResult]:
    clan = await ctx.clans.get_by_id(clan_id)
    if not clan:
        return ClanError.CLAN_NOT_FOUND

    member_count = await ctx.clans.get_member_count(clan_id)
    return _clan_to_result(clan, member_count)


async def search_clans(
    ctx: AbstractContext,
    query: str | None = None,
    page: int = 1,
    limit: int = 50,
) -> ClanError.OnSuccess[list[ClanResult]]:
    if limit > 100:
        limit = 100
    offset = (page - 1) * limit

    clans, member_counts = await asyncio.gather(
        ctx.clans.search(query, limit, offset),
        ctx.clans.get_member_counts(),
    )

    return [_clan_to_result(c, member_counts.get(c.id, 0)) for c in clans]


async def create_clan(
    ctx: AbstractContext,
    user_id: int,
    name: str,
    tag: str,
    description: str = "",
) -> ClanError.OnSuccess[ClanResult]:
    if await ctx.clans.get_user_clan(user_id):
        return ClanError.ALREADY_IN_CLAN

    if await ctx.clans.name_exists(name):
        return ClanError.NAME_TAKEN

    if await ctx.clans.tag_exists(tag):
        return ClanError.TAG_TAKEN

    clan_id = await ctx.clans.create(name, description, tag)
    await ctx.clans.add_member(clan_id, user_id, CLAN_PERM_OWNER)

    clan = await ctx.clans.get_by_id(clan_id)
    if not clan:
        return ClanError.CLAN_NOT_FOUND

    return _clan_to_result(clan, 1)


async def update_clan(
    ctx: AbstractContext,
    user_id: int,
    clan_id: int,
    name: str | None = None,
    description: str | None = None,
    tag: str | None = None,
) -> ClanError.OnSuccess[ClanResult]:
    clan = await ctx.clans.get_by_id(clan_id)
    if not clan:
        return ClanError.CLAN_NOT_FOUND

    perms = await ctx.clans.get_user_perms(user_id, clan_id)
    if perms != CLAN_PERM_OWNER:
        return ClanError.NOT_OWNER

    if name and name.lower() != clan.name.lower():
        if await ctx.clans.name_exists(name):
            return ClanError.NAME_TAKEN

    if tag and tag.lower() != clan.tag.lower():
        if await ctx.clans.tag_exists(tag):
            return ClanError.TAG_TAKEN

    await ctx.clans.update(clan_id, name, description, tag)

    clan = await ctx.clans.get_by_id(clan_id)
    if not clan:
        return ClanError.CLAN_NOT_FOUND

    member_count = await ctx.clans.get_member_count(clan_id)
    return _clan_to_result(clan, member_count)


async def delete_clan(
    ctx: AbstractContext,
    user_id: int,
    clan_id: int,
) -> ClanError.OnSuccess[None]:
    clan = await ctx.clans.get_by_id(clan_id)
    if not clan:
        return ClanError.CLAN_NOT_FOUND

    perms = await ctx.clans.get_user_perms(user_id, clan_id)
    if perms != CLAN_PERM_OWNER:
        return ClanError.NOT_OWNER

    await ctx.clans.delete(clan_id)
    await ctx.clan_files.delete_clan_icon(clan_id)
    return None


async def upload_clan_icon(
    ctx: AbstractContext,
    user_id: int,
    clan_id: int,
    image_data: bytes,
) -> ClanError.OnSuccess[str]:
    clan = await ctx.clans.get_by_id(clan_id)
    if not clan:
        return ClanError.CLAN_NOT_FOUND

    perms = await ctx.clans.get_user_perms(user_id, clan_id)
    if perms != CLAN_PERM_OWNER:
        return ClanError.NOT_OWNER

    if len(image_data) > settings.MAX_CLAN_ICON_SIZE:
        return ClanError.FILE_TOO_LARGE

    if not validate_image_magic(image_data):
        return ClanError.INVALID_FILE_FORMAT

    path = await ctx.clan_files.save_clan_icon(clan_id, image_data)
    if not path:
        return ClanError.UPLOAD_FAILED

    return path


async def delete_clan_icon(
    ctx: AbstractContext,
    user_id: int,
    clan_id: int,
) -> ClanError.OnSuccess[None]:
    clan = await ctx.clans.get_by_id(clan_id)
    if not clan:
        return ClanError.CLAN_NOT_FOUND

    perms = await ctx.clans.get_user_perms(user_id, clan_id)
    if perms != CLAN_PERM_OWNER:
        return ClanError.NOT_OWNER

    await ctx.clan_files.delete_clan_icon(clan_id)
    return None


async def get_clan_icon_path(
    ctx: AbstractContext,
    clan_id: int,
) -> ClanError.OnSuccess[Path]:
    path = ctx.clan_files.clan_icon_path(clan_id)
    if not path.exists():
        return ClanError.ICON_NOT_FOUND
    return path


async def get_members(
    ctx: AbstractContext,
    clan_id: int,
    page: int = 1,
    limit: int = 50,
) -> ClanError.OnSuccess[list[ClanMemberResult]]:
    clan = await ctx.clans.get_by_id(clan_id)
    if not clan:
        return ClanError.CLAN_NOT_FOUND

    if limit > 100:
        limit = 100
    offset = (page - 1) * limit

    members = await ctx.clans.get_members(clan_id, limit, offset)
    return [_member_to_result(m) for m in members]


async def join_clan(
    ctx: AbstractContext,
    user_id: int,
    invite: str,
) -> ClanError.OnSuccess[ClanResult]:
    if await ctx.clans.get_user_clan(user_id):
        return ClanError.ALREADY_IN_CLAN

    clan_id = await ctx.clans.get_clan_by_invite(invite)
    if not clan_id:
        return ClanError.INVALID_INVITE

    clan = await ctx.clans.get_by_id(clan_id)
    if not clan:
        return ClanError.CLAN_NOT_FOUND

    added = await ctx.clans.add_member_with_atomic_limit(
        clan_id,
        user_id,
        clan.member_limit,
        CLAN_PERM_MEMBER,
    )
    if not added:
        return ClanError.CLAN_FULL

    member_count = await ctx.clans.get_member_count(clan_id)
    return _clan_to_result(clan, member_count)


async def leave_clan(
    ctx: AbstractContext,
    user_id: int,
    clan_id: int,
) -> ClanError.OnSuccess[None]:
    clan = await ctx.clans.get_by_id(clan_id)
    if not clan:
        return ClanError.CLAN_NOT_FOUND

    perms = await ctx.clans.get_user_perms(user_id, clan_id)
    if perms is None:
        return ClanError.NOT_MEMBER

    if perms == CLAN_PERM_OWNER:
        await ctx.clans.delete(clan_id)
        await ctx.clan_files.delete_clan_icon(clan_id)
    else:
        await ctx.clans.remove_member(clan_id, user_id)

    return None


async def kick_member(
    ctx: AbstractContext,
    owner_id: int,
    clan_id: int,
    user_id: int,
) -> ClanError.OnSuccess[None]:
    clan = await ctx.clans.get_by_id(clan_id)
    if not clan:
        return ClanError.CLAN_NOT_FOUND

    owner_perms = await ctx.clans.get_user_perms(owner_id, clan_id)
    if owner_perms != CLAN_PERM_OWNER:
        return ClanError.NOT_OWNER

    user_perms = await ctx.clans.get_user_perms(user_id, clan_id)
    if user_perms is None:
        return ClanError.USER_NOT_IN_CLAN

    if user_perms == CLAN_PERM_OWNER:
        return ClanError.CANNOT_KICK_OWNER

    await ctx.clans.remove_member(clan_id, user_id)
    return None


async def get_invite(
    ctx: AbstractContext,
    user_id: int,
    clan_id: int,
) -> ClanError.OnSuccess[str]:
    clan = await ctx.clans.get_by_id(clan_id)
    if not clan:
        return ClanError.CLAN_NOT_FOUND

    perms = await ctx.clans.get_user_perms(user_id, clan_id)
    if perms != CLAN_PERM_OWNER:
        return ClanError.NOT_OWNER

    invite = await ctx.clans.get_invite(clan_id)
    if not invite:
        invite = crypto.generate_token(8)
        await ctx.clans.set_invite(clan_id, invite)

    return invite


async def regenerate_invite(
    ctx: AbstractContext,
    user_id: int,
    clan_id: int,
) -> ClanError.OnSuccess[str]:
    clan = await ctx.clans.get_by_id(clan_id)
    if not clan:
        return ClanError.CLAN_NOT_FOUND

    perms = await ctx.clans.get_user_perms(user_id, clan_id)
    if perms != CLAN_PERM_OWNER:
        return ClanError.NOT_OWNER

    invite = crypto.generate_token(8)
    await ctx.clans.set_invite(clan_id, invite)

    return invite


async def _ranking_rows(
    ctx: AbstractContext, mode: int, custom_mode: int
) -> list[ClanLeaderboardRow]:
    return await ctx.cache.get_or_load(
        f"clan_ranking:{mode}:{custom_mode}",
        list[ClanLeaderboardRow],
        lambda: ctx.clans.list_leaderboard_rows(mode, custom_mode),
    )


async def get_clan_stats(
    ctx: AbstractContext,
    clan_id: int,
    mode: int = 0,
    custom_mode: int = 0,
) -> ClanError.OnSuccess[ClanStatsResult]:
    if not is_valid_mode(mode):
        return ClanError.INVALID_MODE

    if custom_mode not in STABLE_CUSTOM_MODES:
        return ClanError.INVALID_CUSTOM_MODE

    clan, rows = await asyncio.gather(
        ctx.clans.get_by_id(clan_id),
        _ranking_rows(ctx, mode, custom_mode),
    )
    if not clan:
        return ClanError.CLAN_NOT_FOUND

    by_clan: dict[int, list[ClanLeaderboardRow]] = {}
    for row in rows:
        by_clan.setdefault(row.clan_id, []).append(row)

    member_stats = by_clan.get(clan_id)
    if not member_stats:
        return ClanStatsResult(
            total_pp=0,
            total_ranked_score=0,
            total_total_score=0,
            rank=0,
        )

    total_pp = _compute_weighted_pp(member_stats)
    rank = 1 + sum(
        1
        for other_id, others in by_clan.items()
        if other_id != clan_id and _compute_weighted_pp(others) > total_pp
    )

    return ClanStatsResult(
        total_pp=total_pp,
        total_ranked_score=sum(m.ranked_score for m in member_stats),
        total_total_score=sum(m.total_score for m in member_stats),
        rank=rank,
    )


async def get_clan_leaderboard(
    ctx: AbstractContext,
    mode: int = 0,
    custom_mode: int = 0,
    page: int = 1,
    limit: int = 50,
) -> ClanError.OnSuccess[list[ClanLeaderboardEntryResult]]:
    if not is_valid_mode(mode):
        return ClanError.INVALID_MODE

    if custom_mode not in STABLE_CUSTOM_MODES:
        return ClanError.INVALID_CUSTOM_MODE

    if limit > 100:
        limit = 100

    # Two queries for every clan at once; one per clan made the page take seconds.
    rows, member_counts = await asyncio.gather(
        _ranking_rows(ctx, mode, custom_mode),
        ctx.clans.get_member_counts(),
    )

    by_clan: dict[int, list[ClanLeaderboardRow]] = {}
    for row in rows:
        by_clan.setdefault(row.clan_id, []).append(row)

    ranked = sorted(
        ((_compute_weighted_pp(members), members) for members in by_clan.values()),
        key=lambda entry: entry[0],
        reverse=True,
    )

    offset = (page - 1) * limit
    return [
        ClanLeaderboardEntryResult(
            id=members[0].clan_id,
            name=members[0].name,
            tag=members[0].tag,
            chosen_mode=ClanModeStatsResult(
                pp=weighted_pp,
                ranked_score=sum(m.ranked_score for m in members),
                total_score=sum(m.total_score for m in members),
                playcount=sum(m.playcount for m in members),
            ),
            rank=offset + i + 1,
            member_count=member_counts.get(members[0].clan_id, 0),
        )
        for i, (weighted_pp, members) in enumerate(ranked[offset : offset + limit])
    ]


async def get_clan_top_scores(
    ctx: AbstractContext,
    clan_id: int,
    mode: int = 0,
    custom_mode: int = 0,
    limit: int = 4,
) -> ClanError.OnSuccess[list[ClanTopScoreResult]]:
    if not is_valid_mode(mode):
        return ClanError.INVALID_MODE

    if custom_mode not in STABLE_CUSTOM_MODES:
        return ClanError.INVALID_CUSTOM_MODE

    clan = await ctx.clans.get_by_id(clan_id)
    if not clan:
        return ClanError.CLAN_NOT_FOUND

    if limit > 100:
        limit = 100

    scores = await ctx.clans.get_clan_top_scores(clan_id, mode, custom_mode, limit)

    return [
        ClanTopScoreResult(
            id=s.id,
            is_stable=s.is_stable,
            player_id=s.player_id,
            username=s.username,
            pp=s.pp,
            accuracy=s.accuracy,
            mods=s.mods,
            max_combo=s.max_combo,
            playback_rate=s.playback_rate,
            mods_json=s.mods_json,
            beatmap_id=s.beatmap_id,
            beatmapset_id=s.beatmapset_id,
            song_name=s.song_name,
            difficulty=s.difficulty,
            ranked=s.ranked,
        )
        for s in scores
    ]


async def get_clan_member_leaderboard(
    ctx: AbstractContext,
    clan_id: int,
    mode: int = 0,
    custom_mode: int = 0,
) -> ClanError.OnSuccess[list[ClanMemberLeaderboardResult]]:
    if not is_valid_mode(mode):
        return ClanError.INVALID_MODE

    if custom_mode not in STABLE_CUSTOM_MODES:
        return ClanError.INVALID_CUSTOM_MODE

    clan = await ctx.clans.get_by_id(clan_id)
    if not clan:
        return ClanError.CLAN_NOT_FOUND

    entries = await ctx.clans.get_clan_member_leaderboard(clan_id, mode, custom_mode)

    return [
        ClanMemberLeaderboardResult(
            id=e.id,
            username=e.username,
            country=e.country,
            pp=e.pp,
            accuracy=e.accuracy,
            playcount=e.playcount,
            level=calculate_level(e.total_score),
        )
        for e in entries
    ]


async def get_total_clans(ctx: AbstractContext) -> int:
    return await ctx.clans.get_total_count()
