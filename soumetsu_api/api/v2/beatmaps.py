from __future__ import annotations

from fastapi import APIRouter
from fastapi import Query
from fastapi import Response
from pydantic import BaseModel

from soumetsu_api.api.v2 import response
from soumetsu_api.api.v2.context import OptionalAuth
from soumetsu_api.api.v2.context import RequiresAuth
from soumetsu_api.api.v2.context import RequiresContext
from soumetsu_api.constants import MAX_PAGE
from soumetsu_api.constants import BoardMode
from soumetsu_api.constants import CustomMode
from soumetsu_api.constants import GameMode
from soumetsu_api.resources.scores import ScoreWithPlayer
from soumetsu_api.services import beatmaps
from soumetsu_api.services import scores
from soumetsu_api.utilities.mods import Mod
from soumetsu_api.utilities.mods import mods_from_score

router = APIRouter(prefix="/beatmaps")


class BeatmapResponse(BaseModel):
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


class ScorePlayerResponse(BaseModel):
    player_id: int
    username: str
    country: str


class ScoreResponse(response.BaseScore):
    beatmap_md5: str
    player_id: int
    score: int
    max_combo: int
    full_combo: bool
    mods: list[Mod]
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
    player: ScorePlayerResponse
    custom_mode: int | None = None


def _to_response(b: beatmaps.BeatmapResult) -> BeatmapResponse:
    return BeatmapResponse(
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


@router.get("/", response_model=response.BaseResponse[list[BeatmapResponse]])
async def search_beatmaps(
    ctx: RequiresContext,
    q: str | None = Query(None),
    mode: int | None = Query(None, ge=0, le=3),
    status: int | None = Query(None),
    page: int = Query(1, ge=1, le=MAX_PAGE),
    limit: int = Query(50, ge=1, le=100),
) -> Response:
    result = await beatmaps.search_beatmaps(ctx, q, mode, status, page, limit)
    result = response.unwrap(result)

    return response.create([_to_response(b) for b in result])


@router.get("/popular", response_model=response.BaseResponse[list[BeatmapResponse]])
async def get_popular(
    ctx: RequiresContext,
    mode: int | None = Query(None, ge=0, le=3),
    page: int = Query(1, ge=1, le=MAX_PAGE),
    limit: int = Query(50, ge=1, le=100),
) -> Response:
    result = await beatmaps.get_popular(ctx, mode, page, limit)
    result = response.unwrap(result)

    return response.create([_to_response(b) for b in result])


@router.get("/lookup", response_model=response.BaseResponse[BeatmapResponse])
async def lookup_beatmap(
    ctx: RequiresContext,
    md5: str = Query(..., min_length=32, max_length=32),
) -> Response:
    result = await beatmaps.get_beatmap_by_md5(ctx, md5)
    result = response.unwrap(result)

    return response.create(_to_response(result))


class RankRequestStatusResponse(BaseModel):
    submitted: int
    queue_size: int
    can_submit: bool
    submitted_by_user: int | None = None
    max_per_user: int | None = None
    next_expiration: str | None = None


class RankRequestSubmitRequest(BaseModel):
    url: str


class RankRequestSubmitResponse(BaseModel):
    request_id: int


class RankRequestBeatmapResponse(BaseModel):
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


class RankRequestListItemResponse(BaseModel):
    request_id: int
    request_type: str
    requested_at: int
    beatmaps: list[RankRequestBeatmapResponse]


class RankRequestListResponse(BaseModel):
    requests: list[RankRequestListItemResponse]
    total: int
    page: int
    limit: int
    has_more: bool


class RankRequestCheckResponse(BaseModel):
    requested: bool


@router.get(
    "/rank-requests",
    response_model=response.BaseResponse[RankRequestListResponse],
)
async def list_rank_requests(
    ctx: RequiresContext,
    page: int = Query(1, ge=1, le=MAX_PAGE),
    limit: int = Query(20, ge=1, le=50),
) -> Response:
    result = await beatmaps.list_rank_requests(ctx, page, limit)
    result = response.unwrap(result)

    return response.create(
        RankRequestListResponse(
            requests=[
                RankRequestListItemResponse(
                    request_id=req.request_id,
                    request_type=req.request_type,
                    requested_at=req.requested_at,
                    beatmaps=[
                        RankRequestBeatmapResponse(
                            beatmap_id=b.beatmap_id,
                            beatmapset_id=b.beatmapset_id,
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
                            ranked=b.ranked,
                            mapper_id=b.mapper_id,
                        )
                        for b in req.beatmaps
                    ],
                )
                for req in result.requests
            ],
            total=result.total,
            page=result.page,
            limit=result.limit,
            has_more=result.has_more,
        ),
    )


@router.get(
    "/rank-requests/status",
    response_model=response.BaseResponse[RankRequestStatusResponse],
)
async def get_rank_request_status(ctx: OptionalAuth) -> Response:
    user_id = ctx.session.user_id if ctx.session else None
    result = await beatmaps.get_rank_request_status(ctx, user_id)
    result = response.unwrap(result)

    return response.create(
        RankRequestStatusResponse(
            submitted=result.submitted,
            queue_size=result.queue_size,
            can_submit=result.can_submit,
            submitted_by_user=result.submitted_by_user,
            max_per_user=result.max_per_user,
            next_expiration=result.next_expiration,
        ),
    )


@router.get(
    "/rank-requests/check/{set_id}",
    response_model=response.BaseResponse[RankRequestCheckResponse],
)
async def check_rank_request(
    ctx: RequiresContext,
    set_id: int,
) -> Response:
    result = await beatmaps.check_rank_request(ctx, set_id)
    return response.create(RankRequestCheckResponse(requested=result))


@router.post(
    "/rank-requests",
    response_model=response.BaseResponse[RankRequestSubmitResponse],
)
async def submit_rank_request(
    ctx: RequiresAuth,
    body: RankRequestSubmitRequest,
) -> Response:
    result = await beatmaps.submit_rank_request(ctx, ctx.session.user_id, body.url)
    result = response.unwrap(result)

    return response.create(RankRequestSubmitResponse(request_id=result))


@router.get(
    "/set/{beatmapset_id}",
    response_model=response.BaseResponse[list[BeatmapResponse]],
)
async def get_beatmapset(
    ctx: RequiresContext,
    beatmapset_id: int,
) -> Response:
    result = await beatmaps.get_beatmapset(ctx, beatmapset_id)
    result = response.unwrap(result)

    return response.create([_to_response(b) for b in result])


@router.get("/{beatmap_id}", response_model=response.BaseResponse[BeatmapResponse])
async def get_beatmap(
    ctx: RequiresContext,
    beatmap_id: int,
) -> Response:
    result = await beatmaps.get_beatmap(ctx, beatmap_id)
    result = response.unwrap(result)

    return response.create(_to_response(result))


def _score_response(s: ScoreWithPlayer) -> ScoreResponse:
    return ScoreResponse(
        id=s.id,
        is_stable=s.is_stable,
        beatmap_md5=s.beatmap_md5,
        player_id=s.player_id,
        score=s.score,
        max_combo=s.max_combo,
        full_combo=s.full_combo,
        mods=mods_from_score(s.mods, s.mods_json),
        count_300=s.count_300,
        count_100=s.count_100,
        count_50=s.count_50,
        count_katus=s.count_katus,
        count_gekis=s.count_gekis,
        count_misses=s.count_misses,
        submitted_at=s.submitted_at,
        play_mode=s.play_mode,
        completed=s.completed,
        accuracy=s.accuracy,
        pp=s.pp,
        playtime=s.playtime,
        player=ScorePlayerResponse(
            player_id=s.player.player_id,
            username=s.player.username,
            country=s.player.country,
        ),
        custom_mode=s.custom_mode,
    )


@router.get(
    "/{beatmap_id}/scores",
    response_model=response.BaseResponse[list[ScoreResponse]],
)
async def get_beatmap_scores(
    ctx: RequiresContext,
    beatmap_id: int,
    mode: GameMode = Query(GameMode.STD),
    custom_mode: BoardMode = CustomMode.VANILLA,
    page: int = Query(1, ge=1, le=MAX_PAGE),
    limit: int = Query(50, ge=1, le=100),
) -> Response:
    beatmap = await beatmaps.get_beatmap(ctx, beatmap_id)
    beatmap = response.unwrap(beatmap)

    result = response.unwrap(
        await scores.get_beatmap_scores(
            ctx,
            beatmap.beatmap_md5,
            mode,
            custom_mode,
            page=page,
            limit=limit,
            dodge_the_beat=beatmap.dodge_the_beat,
        ),
    )

    return response.create([_score_response(s) for s in result])


@router.get(
    "/{beatmap_id}/scores/users/{user_id}",
    response_model=response.BaseResponse[list[ScoreResponse]],
)
async def get_player_beatmap_scores(
    ctx: OptionalAuth,
    beatmap_id: int,
    user_id: int,
    mode: GameMode = Query(GameMode.STD),
    custom_mode: BoardMode = CustomMode.VANILLA,
    page: int = Query(1, ge=1, le=MAX_PAGE),
    limit: int = Query(50, ge=1, le=100),
) -> Response:
    """Every play a player passed on a beatmap, best first, the way the board ranks them."""
    beatmap = response.unwrap(await beatmaps.get_beatmap(ctx, beatmap_id))
    result = response.unwrap(
        await scores.get_player_beatmap_scores(
            ctx,
            beatmap.beatmap_md5,
            user_id,
            mode,
            custom_mode,
            page=page,
            limit=limit,
            viewer=ctx.session,
            dodge_the_beat=beatmap.dodge_the_beat,
        ),
    )

    return response.create([_score_response(s) for s in result])
