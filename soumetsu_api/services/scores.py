from __future__ import annotations

from dataclasses import dataclass
from typing import override

from fastapi import status

from soumetsu_api.constants import OVERALL_VARIANTS
from soumetsu_api.constants import is_valid_mode
from soumetsu_api.resources.scores import LazerScoreDetailData
from soumetsu_api.resources.scores import ScoreData
from soumetsu_api.resources.scores import ScoreTopPlay
from soumetsu_api.resources.scores import ScoreTopPlayWithMode
from soumetsu_api.resources.scores import ScoreWithBeatmap
from soumetsu_api.resources.scores import ScoreWithPlayer
from soumetsu_api.resources.sessions import SessionData
from soumetsu_api.services._common import AbstractContext
from soumetsu_api.services._common import ServiceError
from soumetsu_api.services._common import find_board
from soumetsu_api.utilities import privileges
from soumetsu_api.utilities.mods import Mod


class ScoreError(ServiceError):
    SCORE_NOT_FOUND = "score_not_found"
    USER_NOT_FOUND = "user_not_found"
    USER_RESTRICTED = "user_restricted"
    FORBIDDEN = "forbidden"
    ALREADY_PINNED = "already_pinned"
    NOT_PINNED = "not_pinned"
    NOT_YOUR_SCORE = "not_your_score"
    INVALID_MODE = "invalid_mode"
    INVALID_CUSTOM_MODE = "invalid_custom_mode"

    @override
    def service(self) -> str:
        return "scores"

    @override
    def status_code(self) -> int:
        match self:
            case ScoreError.SCORE_NOT_FOUND | ScoreError.USER_NOT_FOUND:
                return status.HTTP_404_NOT_FOUND
            case (
                ScoreError.USER_RESTRICTED
                | ScoreError.FORBIDDEN
                | ScoreError.NOT_YOUR_SCORE
            ):
                return status.HTTP_403_FORBIDDEN
            case ScoreError.ALREADY_PINNED | ScoreError.NOT_PINNED:
                return status.HTTP_409_CONFLICT
            case ScoreError.INVALID_MODE | ScoreError.INVALID_CUSTOM_MODE:
                return status.HTTP_400_BAD_REQUEST
            case _:
                return status.HTTP_500_INTERNAL_SERVER_ERROR


@dataclass
class ScoreResult:
    id: int
    is_stable: bool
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
    playback_rate: float
    mods_json: list[Mod] | None
    has_replay: bool | None


@dataclass
class ScoreWithBeatmapResult(ScoreResult):
    beatmap_id: int
    beatmapset_id: int
    song_name: str
    difficulty: float
    ranked: int
    # Only given in a list of both clients, where it says which one the score is from.
    custom_mode: int | None = None


@dataclass
class ScoreTopPlayResult(ScoreWithBeatmapResult):
    username: str = ""


@dataclass
class ScoreTopPlayWithModeResult(ScoreTopPlayResult):
    custom_mode: int = 0


def _score_to_result(score: ScoreData) -> ScoreResult:
    return ScoreResult(
        id=score.id,
        is_stable=score.is_stable,
        beatmap_md5=score.beatmap_md5,
        player_id=score.player_id,
        score=score.score,
        max_combo=score.max_combo,
        full_combo=score.full_combo,
        mods=score.mods,
        count_300=score.count_300,
        count_100=score.count_100,
        count_50=score.count_50,
        count_katus=score.count_katus,
        count_gekis=score.count_gekis,
        count_misses=score.count_misses,
        submitted_at=score.submitted_at,
        play_mode=score.play_mode,
        completed=score.completed,
        accuracy=score.accuracy,
        pp=score.pp,
        playtime=score.playtime,
        playback_rate=score.playback_rate,
        mods_json=score.mods_json,
        has_replay=score.has_replay,
    )


def score_with_beatmap_to_result(score: ScoreWithBeatmap) -> ScoreWithBeatmapResult:
    return ScoreWithBeatmapResult(
        id=score.id,
        is_stable=score.is_stable,
        beatmap_md5=score.beatmap_md5,
        player_id=score.player_id,
        score=score.score,
        max_combo=score.max_combo,
        full_combo=score.full_combo,
        mods=score.mods,
        count_300=score.count_300,
        count_100=score.count_100,
        count_50=score.count_50,
        count_katus=score.count_katus,
        count_gekis=score.count_gekis,
        count_misses=score.count_misses,
        submitted_at=score.submitted_at,
        play_mode=score.play_mode,
        completed=score.completed,
        accuracy=score.accuracy,
        pp=score.pp,
        playtime=score.playtime,
        playback_rate=score.playback_rate,
        mods_json=score.mods_json,
        has_replay=score.has_replay,
        beatmap_id=score.beatmap_id,
        beatmapset_id=score.beatmapset_id,
        song_name=score.song_name,
        difficulty=score.difficulty,
        ranked=score.ranked,
        custom_mode=score.custom_mode,
    )


async def get_score(
    ctx: AbstractContext,
    score_id: int,
) -> ScoreError.OnSuccess[ScoreResult]:
    score = await ctx.scores.find_by_id(score_id)
    if not score:
        return ScoreError.SCORE_NOT_FOUND

    return _score_to_result(score)


async def get_player_best(
    ctx: AbstractContext,
    player_id: int,
    mode: int = 0,
    custom_mode: int = 0,
    page: int = 1,
    limit: int = 50,
    viewer: SessionData | None = None,
) -> ScoreError.OnSuccess[list[ScoreWithBeatmapResult]]:
    board = await find_board(ctx, custom_mode)
    if board is None:
        return ScoreError.INVALID_CUSTOM_MODE

    user = await ctx.users.find_by_id(player_id)
    if not user:
        return ScoreError.USER_NOT_FOUND

    user_privs = privileges.UserPrivileges(user.privileges)
    if not privileges.can_view(user.id, user_privs, viewer):
        return ScoreError.USER_RESTRICTED

    if limit > 100:
        limit = 100
    offset = (page - 1) * limit

    scores = await ctx.scores.list_player_best(
        player_id,
        mode,
        board,
        limit,
        offset,
    )
    return [score_with_beatmap_to_result(s) for s in scores]


async def get_beatmap_scores(
    ctx: AbstractContext,
    beatmap_md5: str,
    mode: int,
    custom_mode: int,
    page: int = 1,
    limit: int = 50,
    dodge_the_beat: bool = False,
) -> ScoreError.OnSuccess[list[ScoreWithPlayer]]:
    board = await find_board(ctx, custom_mode)
    if board is None:
        return ScoreError.INVALID_CUSTOM_MODE

    # A dodge the beat map ranks by its own rule, which stable and lazer plays can't be compared by.
    if dodge_the_beat:
        board = OVERALL_VARIANTS.get(board, board)

    if limit > 100:
        limit = 100

    return await ctx.scores.list_beatmap_scores(
        beatmap_md5,
        mode,
        board,
        limit,
        (page - 1) * limit,
        dodge_the_beat=dodge_the_beat,
    )


async def get_player_beatmap_scores(
    ctx: AbstractContext,
    beatmap_md5: str,
    player_id: int,
    mode: int,
    custom_mode: int,
    page: int = 1,
    limit: int = 50,
    viewer: SessionData | None = None,
    dodge_the_beat: bool = False,
) -> ScoreError.OnSuccess[list[ScoreWithPlayer]]:
    board = await find_board(ctx, custom_mode)
    if board is None:
        return ScoreError.INVALID_CUSTOM_MODE

    if dodge_the_beat:
        board = OVERALL_VARIANTS.get(board, board)

    user = await ctx.users.find_by_id(player_id)
    if not user:
        return ScoreError.USER_NOT_FOUND

    user_privs = privileges.UserPrivileges(user.privileges)
    if not privileges.can_view(user.id, user_privs, viewer):
        return ScoreError.USER_RESTRICTED

    if limit > 100:
        limit = 100

    return await ctx.scores.list_player_beatmap_scores(
        beatmap_md5,
        player_id,
        mode,
        board,
        limit,
        (page - 1) * limit,
        dodge_the_beat,
    )


async def get_player_recent(
    ctx: AbstractContext,
    player_id: int,
    mode: int = 0,
    custom_mode: int = 0,
    page: int = 1,
    limit: int = 50,
    exclude_failed: bool = False,
    viewer: SessionData | None = None,
) -> ScoreError.OnSuccess[list[ScoreWithBeatmapResult]]:
    board = await find_board(ctx, custom_mode)
    if board is None:
        return ScoreError.INVALID_CUSTOM_MODE

    user = await ctx.users.find_by_id(player_id)
    if not user:
        return ScoreError.USER_NOT_FOUND

    user_privs = privileges.UserPrivileges(user.privileges)
    if not privileges.can_view(user.id, user_privs, viewer):
        return ScoreError.USER_RESTRICTED

    if limit > 100:
        limit = 100
    offset = (page - 1) * limit

    scores = await ctx.scores.list_player_recent(
        player_id,
        mode,
        board,
        limit,
        offset,
        exclude_failed,
    )
    return [score_with_beatmap_to_result(s) for s in scores]


async def get_player_firsts(
    ctx: AbstractContext,
    player_id: int,
    mode: int = 0,
    custom_mode: int = 0,
    page: int = 1,
    limit: int = 50,
    viewer: SessionData | None = None,
) -> ScoreError.OnSuccess[list[ScoreWithBeatmapResult]]:
    user = await ctx.users.find_by_id(player_id)
    if not user:
        return ScoreError.USER_NOT_FOUND

    user_privs = privileges.UserPrivileges(user.privileges)
    if not privileges.can_view(user.id, user_privs, viewer):
        return ScoreError.USER_RESTRICTED

    if limit > 100:
        limit = 100
    offset = (page - 1) * limit

    scores = await ctx.scores.list_player_firsts(
        player_id,
        mode,
        custom_mode,
        limit,
        offset,
    )
    return [score_with_beatmap_to_result(s) for s in scores]


async def get_player_pinned(
    ctx: AbstractContext,
    player_id: int,
    mode: int = 0,
    custom_mode: int = 0,
    page: int = 1,
    limit: int = 50,
    viewer: SessionData | None = None,
) -> ScoreError.OnSuccess[list[ScoreWithBeatmapResult]]:
    user = await ctx.users.find_by_id(player_id)
    if not user:
        return ScoreError.USER_NOT_FOUND

    user_privs = privileges.UserPrivileges(user.privileges)
    if not privileges.can_view(user.id, user_privs, viewer):
        return ScoreError.USER_RESTRICTED

    if limit > 100:
        limit = 100
    offset = (page - 1) * limit

    scores = await ctx.scores.list_player_pinned(
        player_id,
        mode,
        custom_mode,
        limit,
        offset,
    )
    return [score_with_beatmap_to_result(s) for s in scores]


def _top_play_to_result(score: ScoreTopPlay) -> ScoreTopPlayResult:
    return ScoreTopPlayResult(
        id=score.id,
        is_stable=score.is_stable,
        beatmap_md5=score.beatmap_md5,
        player_id=score.player_id,
        score=score.score,
        max_combo=score.max_combo,
        full_combo=score.full_combo,
        mods=score.mods,
        count_300=score.count_300,
        count_100=score.count_100,
        count_50=score.count_50,
        count_katus=score.count_katus,
        count_gekis=score.count_gekis,
        count_misses=score.count_misses,
        submitted_at=score.submitted_at,
        play_mode=score.play_mode,
        completed=score.completed,
        accuracy=score.accuracy,
        pp=score.pp,
        playtime=score.playtime,
        playback_rate=score.playback_rate,
        mods_json=score.mods_json,
        has_replay=score.has_replay,
        beatmap_id=score.beatmap_id,
        beatmapset_id=score.beatmapset_id,
        song_name=score.song_name,
        difficulty=score.difficulty,
        ranked=score.ranked,
        custom_mode=score.custom_mode,
        username=score.username,
    )


async def get_top_plays(
    ctx: AbstractContext,
    mode: int = 0,
    custom_mode: int = 0,
    page: int = 1,
    limit: int = 50,
    mods: list[str] | None = None,
) -> ScoreError.OnSuccess[list[ScoreTopPlayResult]]:
    if not is_valid_mode(mode):
        return ScoreError.INVALID_MODE

    board = await find_board(ctx, custom_mode)
    if board is None:
        return ScoreError.INVALID_CUSTOM_MODE

    if limit > 100:
        limit = 100
    offset = (page - 1) * limit

    async def load() -> list[ScoreTopPlay]:
        return await ctx.scores.list_top_plays(mode, board, limit, offset, mods)

    # Only the pages people open are kept, so that no request can fill Redis.
    if mods is None and 0 <= offset < 500:
        top_scores = await ctx.cache.get_or_load(
            f"top_plays:{mode}:{board}:{limit}:{offset}",
            list[ScoreTopPlay],
            load,
        )
    else:
        top_scores = await load()
    return [_top_play_to_result(s) for s in top_scores]


def _top_play_with_mode_to_result(
    score: ScoreTopPlayWithMode,
) -> ScoreTopPlayWithModeResult:
    return ScoreTopPlayWithModeResult(
        id=score.id,
        is_stable=score.is_stable,
        beatmap_md5=score.beatmap_md5,
        player_id=score.player_id,
        score=score.score,
        max_combo=score.max_combo,
        full_combo=score.full_combo,
        mods=score.mods,
        count_300=score.count_300,
        count_100=score.count_100,
        count_50=score.count_50,
        count_katus=score.count_katus,
        count_gekis=score.count_gekis,
        count_misses=score.count_misses,
        submitted_at=score.submitted_at,
        play_mode=score.play_mode,
        completed=score.completed,
        accuracy=score.accuracy,
        pp=score.pp,
        playtime=score.playtime,
        playback_rate=score.playback_rate,
        mods_json=score.mods_json,
        has_replay=score.has_replay,
        beatmap_id=score.beatmap_id,
        beatmapset_id=score.beatmapset_id,
        song_name=score.song_name,
        difficulty=score.difficulty,
        ranked=score.ranked,
        username=score.username,
        custom_mode=score.custom_mode,
    )


async def get_top_plays_all_modes(
    ctx: AbstractContext,
) -> list[ScoreTopPlayWithModeResult]:
    top_scores = await ctx.cache.get_or_load(
        "top_plays:all_modes",
        list[ScoreTopPlayWithMode],
        ctx.scores.list_top_plays_all_modes,
    )
    return [_top_play_with_mode_to_result(s) for s in top_scores]


async def pin_score(
    ctx: AbstractContext,
    player_id: int,
    score_id: int,
) -> ScoreError.OnSuccess[None]:
    score = await ctx.scores.find_by_id(score_id)
    if not score:
        return ScoreError.SCORE_NOT_FOUND

    if not score.is_stable:
        return ScoreError.INVALID_CUSTOM_MODE

    if score.player_id != player_id:
        return ScoreError.NOT_YOUR_SCORE

    if await ctx.scores.is_pinned(player_id, score_id):
        return ScoreError.ALREADY_PINNED

    await ctx.scores.pin_score(player_id, score_id)
    return None


async def unpin_score(
    ctx: AbstractContext,
    player_id: int,
    score_id: int,
) -> ScoreError.OnSuccess[None]:
    if not await ctx.scores.is_pinned(player_id, score_id):
        return ScoreError.NOT_PINNED

    await ctx.scores.unpin_score(player_id, score_id)
    return None


@dataclass
class ScoreDetailResult:
    score: LazerScoreDetailData
    global_rank: int | None


async def get_score_detail(
    ctx: AbstractContext, score_id: int, *, viewer: SessionData | None = None,
) -> ScoreError.OnSuccess[ScoreDetailResult]:
    score = await ctx.scores.find_detail(score_id)
    if not score or not privileges.can_view(
        score.player.id, privileges.UserPrivileges(score.player.privileges), viewer,
    ):
        return ScoreError.SCORE_NOT_FOUND

    global_rank = await ctx.scores.find_global_rank(score_id)
    return ScoreDetailResult(score=score, global_rank=global_rank)
