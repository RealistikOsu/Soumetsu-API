from __future__ import annotations

import asyncio
import re
from collections import Counter
import time as time_module
from dataclasses import dataclass
from typing import Literal
from typing import override

from fastapi import status

from soumetsu_api.resources.beatmaps import BeatmapData
from soumetsu_api.resources.beatmaps import ProfileDifficultyData
from soumetsu_api import settings
from soumetsu_api.services._common import AbstractContext
from soumetsu_api.services._common import ServiceError


class BeatmapError(ServiceError):
    BEATMAP_NOT_FOUND = "beatmap_not_found"
    ALREADY_REQUESTED = "already_requested"
    DAILY_LIMIT_REACHED = "daily_limit_reached"
    INVALID_URL = "invalid_url"
    ALREADY_RANKED = "already_ranked"

    @override
    def service(self) -> str:
        return "beatmaps"

    @override
    def status_code(self) -> int:
        match self:
            case BeatmapError.BEATMAP_NOT_FOUND:
                return status.HTTP_404_NOT_FOUND
            case BeatmapError.ALREADY_REQUESTED:
                return status.HTTP_409_CONFLICT
            case BeatmapError.DAILY_LIMIT_REACHED:
                return status.HTTP_429_TOO_MANY_REQUESTS
            case BeatmapError.INVALID_URL:
                return status.HTTP_400_BAD_REQUEST
            case BeatmapError.ALREADY_RANKED:
                return status.HTTP_400_BAD_REQUEST
            case _:
                return status.HTTP_500_INTERNAL_SERVER_ERROR


@dataclass
class BeatmapResult:
    beatmap_id: int
    beatmapset_id: int
    beatmap_md5: str
    song_name: str
    ar: float
    od: float
    mode: int
    difficulty_std: float
    difficulty_taiko: float
    difficulty_ctb: float
    difficulty_mania: float
    max_combo: int
    hit_length: int
    bpm: int
    playcount: int
    passcount: int
    ranked: int
    updated_at: int
    ranked_status_frozen: bool
    mapper_id: int
    dodge_the_beat: bool


def _beatmap_to_result(b: BeatmapData) -> BeatmapResult:
    return BeatmapResult(
        beatmap_id=b.beatmap_id,
        beatmapset_id=b.beatmapset_id,
        beatmap_md5=b.beatmap_md5,
        song_name=b.song_name,
        ar=b.ar,
        od=b.od,
        mode=b.mode,
        difficulty_std=b.difficulty_std,
        difficulty_taiko=b.difficulty_taiko,
        difficulty_ctb=b.difficulty_ctb,
        difficulty_mania=b.difficulty_mania,
        max_combo=b.max_combo,
        hit_length=b.hit_length,
        bpm=b.bpm,
        playcount=b.playcount,
        passcount=b.passcount,
        ranked=b.ranked,
        updated_at=b.updated_at,
        ranked_status_frozen=b.ranked_status_frozen,
        mapper_id=b.mapper_id,
        dodge_the_beat=b.dodge_the_beat,
    )


async def get_beatmap(
    ctx: AbstractContext,
    beatmap_id: int,
) -> BeatmapError.OnSuccess[BeatmapResult]:
    beatmap = await ctx.beatmaps.find_by_id(beatmap_id)
    if not beatmap:
        return BeatmapError.BEATMAP_NOT_FOUND

    return _beatmap_to_result(beatmap)


async def get_beatmap_by_md5(
    ctx: AbstractContext,
    beatmap_md5: str,
) -> BeatmapError.OnSuccess[BeatmapResult]:
    beatmap = await ctx.beatmaps.find_by_md5(beatmap_md5)
    if not beatmap:
        return BeatmapError.BEATMAP_NOT_FOUND

    return _beatmap_to_result(beatmap)


async def search_beatmaps(
    ctx: AbstractContext,
    query: str | None = None,
    mode: int | None = None,
    status: int | None = None,
    page: int = 1,
    limit: int = 50,
) -> BeatmapError.OnSuccess[list[BeatmapResult]]:
    if limit > 100:
        limit = 100
    offset = (page - 1) * limit

    beatmaps = await ctx.beatmaps.search(query, mode, status, limit, offset)
    return [_beatmap_to_result(b) for b in beatmaps]


async def get_popular(
    ctx: AbstractContext,
    mode: int | None = None,
    page: int = 1,
    limit: int = 50,
) -> BeatmapError.OnSuccess[list[BeatmapResult]]:
    if limit > 100:
        limit = 100
    offset = (page - 1) * limit

    beatmaps = await ctx.beatmaps.list_popular(mode, limit, offset)
    return [_beatmap_to_result(b) for b in beatmaps]


async def get_beatmapset(
    ctx: AbstractContext,
    beatmapset_id: int,
) -> BeatmapError.OnSuccess[list[BeatmapResult]]:
    beatmaps = await ctx.beatmaps.list_beatmapset(beatmapset_id)
    if not beatmaps:
        return BeatmapError.BEATMAP_NOT_FOUND

    return [_beatmap_to_result(b) for b in beatmaps]


@dataclass
class MostPlayedBeatmapInfo:
    beatmap_id: int
    beatmapset_id: int
    song_name: str


@dataclass
class MostPlayedResult:
    beatmap: MostPlayedBeatmapInfo
    playcount: int


@dataclass
class ProfileDifficulty:
    beatmap_id: int
    version: str
    mode: int
    stars: float


@dataclass
class ProfileBeatmapSet:
    beatmapset_id: int
    artist: str
    title: str
    # Known for maps uploaded here; osu!'s own maps leave it to the mirror.
    creator: str | None
    # Set only for maps uploaded here: the uploader's user ID.
    creator_id: int | None
    status: int
    time: int
    difficulties: list[ProfileDifficulty]


def split_song(song_name: str) -> tuple[str, str, str]:
    # song_name is one difficulty's "Artist - Title [Difficulty]".
    song, version = song_name, ""
    if song_name.endswith("]") and " [" in song_name:
        song, version = song_name[:-1].rsplit(" [", 1)
    artist, _, title = song.partition(" - ")
    return (artist, title, version) if title else ("", song, version)


# A set's difficulties can differ; it shows the status most of them have, and ranked wins a tie.
def _common_status(diffs: list[ProfileDifficultyData]) -> int:
    counts = Counter(d.status for d in diffs)
    return max(counts, key=lambda status: (counts[status], status == 2))


async def list_user_sets(
    ctx: AbstractContext,
    user_id: int,
    kind: Literal["ranked", "mapped"],
    page: int = 1,
    limit: int = 5,
) -> BeatmapError.OnSuccess[list[ProfileBeatmapSet]]:
    limit = min(limit, 50)
    offset = (page - 1) * limit
    lister = (
        ctx.beatmaps.list_user_ranked_sets
        if kind == "ranked"
        else ctx.beatmaps.list_user_mapped_sets
    )
    sets = await lister(user_id, limit, offset)
    diffs = await ctx.beatmaps.list_set_difficulties(
        [s.beatmapset_id for s in sets],
        ranked_by=user_id if kind == "ranked" else None,
    )

    result = []
    for s in sets:
        mine = sorted(
            (d for d in diffs if d.beatmapset_id == s.beatmapset_id),
            key=lambda d: d.stars,
        )
        if not mine:
            continue
        artist, title, _ = split_song(mine[0].song_name)
        result.append(
            ProfileBeatmapSet(
                beatmapset_id=s.beatmapset_id,
                artist=artist,
                title=title,
                creator=mine[0].mapper,
                creator_id=mine[0].mapper_id if mine[0].mapper_id > 0 else None,
                status=_common_status(mine),
                time=s.time,
                difficulties=[
                    ProfileDifficulty(
                        beatmap_id=d.beatmap_id,
                        version=split_song(d.song_name)[2],
                        mode=d.mode,
                        stars=d.stars,
                    )
                    for d in mine
                ],
            ),
        )
    return result


async def get_user_most_played(
    ctx: AbstractContext,
    user_id: int,
    mode: int,
    custom_mode: int,
    page: int = 1,
    limit: int = 5,
) -> BeatmapError.OnSuccess[list[MostPlayedResult]]:
    if limit > 50:
        limit = 50
    offset = (page - 1) * limit

    beatmaps = await ctx.beatmaps.get_user_most_played(
        user_id,
        mode,
        custom_mode,
        limit,
        offset,
    )

    return [
        MostPlayedResult(
            beatmap=MostPlayedBeatmapInfo(
                beatmap_id=b.beatmap_id,
                beatmapset_id=b.beatmapset_id,
                song_name=b.song_name,
            ),
            playcount=b.playcount,
        )
        for b in beatmaps
    ]


@dataclass
class RankRequestBeatmapInfo:
    beatmap_id: int
    beatmapset_id: int
    song_name: str
    ar: float
    od: float
    mode: int
    difficulty_std: float
    difficulty_taiko: float
    difficulty_ctb: float
    difficulty_mania: float
    max_combo: int
    hit_length: int
    bpm: int
    ranked: int
    mapper_id: int


@dataclass
class RankRequestListItem:
    request_id: int
    request_type: str
    requested_at: int
    beatmaps: list[RankRequestBeatmapInfo]


@dataclass
class RankRequestListResult:
    requests: list[RankRequestListItem]
    total: int
    page: int
    limit: int
    has_more: bool


@dataclass
class RankRequestStatusResult:
    submitted: int
    queue_size: int
    can_submit: bool
    submitted_by_user: int | None = None
    max_per_user: int | None = None
    next_expiration: str | None = None


def _format_relative_time(unix_timestamp: int) -> str:
    now = time_module.time()
    tomorrow = unix_timestamp + 86400

    if tomorrow <= now:
        return "now"

    diff = int(tomorrow - now)
    hours = diff // 3600
    minutes = (diff % 3600) // 60

    if hours > 0:
        return f"in {hours}h {minutes}m"
    else:
        return f"in {minutes}m"


async def get_rank_request_status(
    ctx: AbstractContext,
    user_id: int | None = None,
) -> BeatmapError.OnSuccess[RankRequestStatusResult]:
    if user_id is None:
        return RankRequestStatusResult(
            submitted=await ctx.beatmaps.count_recent_rank_requests(),
            queue_size=settings.RANK_QUEUE_SIZE,
            can_submit=False,
        )

    submitted_recent, submitted_by_user = await asyncio.gather(
        ctx.beatmaps.count_recent_rank_requests(),
        ctx.beatmaps.count_user_recent_rank_requests(user_id),
    )
    can_submit = (
        submitted_by_user < settings.RANK_REQUESTS_PER_USER
        and submitted_recent < settings.RANK_QUEUE_SIZE
    )

    next_expiration = None
    if not can_submit:
        oldest_time = await ctx.beatmaps.find_user_oldest_recent_rank_request(user_id)
        if oldest_time:
            next_expiration = _format_relative_time(oldest_time)

    return RankRequestStatusResult(
        submitted=submitted_recent,
        queue_size=settings.RANK_QUEUE_SIZE,
        can_submit=can_submit,
        submitted_by_user=submitted_by_user,
        max_per_user=settings.RANK_REQUESTS_PER_USER,
        next_expiration=next_expiration,
    )


async def check_rank_request(
    ctx: AbstractContext,
    set_id: int,
) -> bool:
    """Check if a beatmapset has already been requested for ranking."""
    existing = await ctx.beatmaps.find_rank_request_by_beatmap(set_id)
    return existing is not None and existing.request_type == "s"


BEATMAP_URL_PATTERN = re.compile(
    r"(?:/beatmapsets/(\d+)(?:#\w+/(\d+))?)"  # /beatmapsets/{set_id} or /beatmapsets/{set_id}#mode/{beatmap_id}
    r"|(?:/beatmaps/(\d+))"  # /beatmaps/{beatmap_id}
    r"|(?:/b/(\d+))"  # /b/{beatmap_id}
    r"|(?:/s/(\d+))",  # /s/{set_id}
)


def parse_beatmap_url(url: str) -> tuple[str, int] | None:
    """Parse a beatmap URL from any domain.

    Supported formats:
    - /beatmapsets/{set_id} -> ("s", set_id)
    - /beatmapsets/{set_id}#mode/{beatmap_id} -> ("b", beatmap_id)
    - /beatmaps/{beatmap_id} -> ("b", beatmap_id)
    - /b/{beatmap_id} -> ("b", beatmap_id)
    - /s/{set_id} -> ("s", set_id)
    """
    match = BEATMAP_URL_PATTERN.search(url)
    if not match:
        return None

    groups = match.groups()
    # groups: (beatmapset_id, beatmap_from_hash, beatmaps_id, b_id, s_id)

    # /beatmapsets/{set_id}#mode/{beatmap_id}
    if groups[1]:
        return ("b", int(groups[1]))
    # /beatmapsets/{set_id}
    if groups[0]:
        return ("s", int(groups[0]))
    # /beatmaps/{beatmap_id}
    if groups[2]:
        return ("b", int(groups[2]))
    # /b/{beatmap_id}
    if groups[3]:
        return ("b", int(groups[3]))
    # /s/{set_id}
    if groups[4]:
        return ("s", int(groups[4]))

    return None


async def submit_rank_request(
    ctx: AbstractContext,
    user_id: int,
    url: str,
) -> BeatmapError.OnSuccess[int]:
    parsed = parse_beatmap_url(url)
    if not parsed:
        return BeatmapError.INVALID_URL

    request_type, beatmap_id = parsed
    if beatmap_id >= 2**31:
        return BeatmapError.INVALID_URL

    existing = await ctx.beatmaps.find_rank_request_by_beatmap(beatmap_id)
    if existing:
        return BeatmapError.ALREADY_REQUESTED

    if request_type == "b":
        beatmap = await ctx.beatmaps.find_by_id(beatmap_id)
        if beatmap and beatmap.ranked in (2, 3, 4, 5):
            return BeatmapError.ALREADY_RANKED
    else:
        beatmapset = await ctx.beatmaps.list_beatmapset(beatmap_id)
        if beatmapset and all(b.ranked in (2, 3, 4, 5) for b in beatmapset):
            return BeatmapError.ALREADY_RANKED

    request_id = await ctx.beatmaps.create_rank_request_with_atomic_limit(
        user_id,
        beatmap_id,
        request_type,
        settings.RANK_REQUESTS_PER_USER,
        settings.RANK_QUEUE_SIZE,
    )
    if request_id is None:
        return BeatmapError.DAILY_LIMIT_REACHED

    return request_id


async def list_rank_requests(
    ctx: AbstractContext,
    page: int = 1,
    limit: int = 20,
) -> BeatmapError.OnSuccess[RankRequestListResult]:
    if limit > 50:
        limit = 50
    offset = (page - 1) * limit

    rows, total = await asyncio.gather(
        ctx.beatmaps.list_pending_rank_requests(limit + 1, offset),
        ctx.beatmaps.count_pending_rank_requests(),
    )

    has_more = len(rows) > limit
    rows = rows[:limit]

    requests_dict: dict[int, RankRequestListItem] = {}
    for row in rows:
        if row.request_id not in requests_dict:
            requests_dict[row.request_id] = RankRequestListItem(
                request_id=row.request_id,
                request_type=row.request_type,
                requested_at=row.requested_at,
                beatmaps=[],
            )
        requests_dict[row.request_id].beatmaps.append(
            RankRequestBeatmapInfo(
                beatmap_id=row.beatmap_id,
                beatmapset_id=row.beatmapset_id,
                song_name=row.song_name,
                ar=row.ar,
                od=row.od,
                mode=row.mode,
                difficulty_std=row.difficulty_std,
                difficulty_taiko=row.difficulty_taiko,
                difficulty_ctb=row.difficulty_ctb,
                difficulty_mania=row.difficulty_mania,
                max_combo=row.max_combo,
                hit_length=row.hit_length,
                bpm=row.bpm,
                ranked=row.ranked,
                mapper_id=row.mapper_id,
            ),
        )

    return RankRequestListResult(
        requests=list(requests_dict.values()),
        total=total,
        page=page,
        limit=limit,
        has_more=has_more,
    )
