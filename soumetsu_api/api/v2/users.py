from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter
from fastapi import Query
from fastapi import Request
from fastapi import Response
from fastapi import UploadFile
from pydantic import BaseModel
from pydantic import Field

from soumetsu_api.api.v2 import response
from soumetsu_api.api.v2.context import OptionalAuth
from soumetsu_api.api.v2.context import RequiresAuth
from soumetsu_api.api.v2.context import RequiresAuthTransaction
from soumetsu_api.api.v2.context import RequiresContext
from soumetsu_api.constants import MAX_PAGE
from soumetsu_api.constants import BoardMode
from soumetsu_api.constants import CustomMode
from soumetsu_api.constants import GameMode
from soumetsu_api.services import achievements
from soumetsu_api.services import beatmaps
from soumetsu_api.services import comments
from soumetsu_api.services import friends
from soumetsu_api.services import user_history
from soumetsu_api.services import users
from soumetsu_api.utilities import privileges
from soumetsu_api.utilities.validation import Latin1Str
from soumetsu_api.utilities.validation import Utf8mb3Str

router = APIRouter(prefix="/users")


class ClanInfoResponse(BaseModel):
    id: int
    name: str
    tag: str


class UserStatsResponse(BaseModel):
    mode: int
    custom_mode: int
    global_rank: int
    country_rank: int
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
    first_places: int


class DiscordProfileInfo(BaseModel):
    id: str
    username: str
    avatar: str


def _discord_to_response(
    discord: users.DiscordLink | None,
) -> DiscordProfileInfo | None:
    if discord is None:
        return None
    return DiscordProfileInfo(
        id=discord.discord_id,
        username=discord.discord_username,
        avatar=discord.discord_avatar,
    )


class UserProfileResponse(BaseModel):
    id: int
    username: str
    country: str
    privileges: int
    registered_at: int
    latest_activity: int
    is_online: bool
    clan: ClanInfoResponse | None
    discord: DiscordProfileInfo | None = None
    stats: UserStatsResponse


class UserCompactResponse(BaseModel):
    id: int
    username: str
    country: str
    privileges: int


class UserCardResponse(BaseModel):
    """Minimal user info for hover cards - optimized payload size."""

    id: int
    username: str
    country: str
    privileges: int
    global_rank: int
    country_rank: int
    is_online: bool
    pp: int
    accuracy: float
    mode: int
    custom_mode: int


class CustomBadgeResponse(BaseModel):
    show: bool
    icon: str
    name: str
    can_custom_badge: bool


class UserSettingsResponse(BaseModel):
    username_aka: str
    favourite_mode: int
    prefer_relax: int
    play_style: int
    show_country: bool
    email: str
    custom_badge: CustomBadgeResponse
    disabled_comments: bool


class UpdateCustomBadgeRequest(BaseModel):
    show: bool | None = None
    icon: Annotated[Latin1Str, Field(max_length=32)] | None = None
    name: Annotated[Utf8mb3Str, Field(max_length=256)] | None = None


class UpdateSettingsRequest(BaseModel):
    username_aka: Annotated[Latin1Str, Field(max_length=64)] | None = None
    favourite_mode: Annotated[int, Field(ge=-(2**7), lt=2**7)] | None = None
    prefer_relax: Annotated[int, Field(ge=-(2**31), lt=2**31)] | None = None
    play_style: Annotated[int, Field(ge=-(2**15), lt=2**15)] | None = None
    show_country: bool | None = None
    custom_badge: UpdateCustomBadgeRequest | None = None
    disabled_comments: bool | None = None


class UserpageResponse(BaseModel):
    content: str


class UpdateUserpageRequest(BaseModel):
    content: str


class ChangeUsernameRequest(BaseModel):
    username: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str | None = None
    new_email: Annotated[Latin1Str, Field(max_length=254)] | None = None


class EmailResponse(BaseModel):
    email: str


class DiscordLinkResponse(BaseModel):
    discord_id: str | None
    discord_username: str | None = None
    discord_avatar: str | None = None


class LinkDiscordRequest(BaseModel):
    code: str
    redirect_uri: str


@router.get("/search", response_model=response.BaseResponse[list[UserCompactResponse]])
async def search_users(
    ctx: OptionalAuth,
    q: str = Query(..., min_length=1),
    page: int = Query(1, ge=1, le=MAX_PAGE),
    limit: int = Query(50, ge=1, le=100),
) -> Response:
    # Staff who manage users can find restricted players too, everyone else only sees public ones.
    staff = ctx.session is not None and privileges.has_privilege(
        privileges.effective(ctx.session.privileges, ctx.session.mfa),
        privileges.UserPrivileges.ADMIN_MANAGE_USERS,
    )
    result = await users.search_users(ctx, q, page, limit, include_restricted=staff)
    result = response.unwrap(result)

    return response.create(
        [
            UserCompactResponse(
                id=u.id,
                username=u.username,
                country=u.country,
                privileges=u.privileges,
            )
            for u in result
        ],
    )


@router.get("/resolve", response_model=response.BaseResponse[int])
async def resolve_username(
    ctx: RequiresContext,
    username: str = Query(..., min_length=1),
) -> Response:
    result = await users.resolve_username(ctx, username)
    result = response.unwrap(result)

    return response.create(result)


@router.get("/me", response_model=response.BaseResponse[UserProfileResponse])
async def get_me(
    ctx: RequiresAuth,
    mode: GameMode = Query(GameMode.STD),
    custom_mode: BoardMode = Query(CustomMode.VANILLA),
) -> Response:
    result = await users.get_profile(
        ctx, ctx.user_id, mode, custom_mode, viewer=ctx.session
    )
    result = response.unwrap(result)

    clan = None
    if result.clan:
        clan = ClanInfoResponse(
            id=result.clan.id,
            name=result.clan.name,
            tag=result.clan.tag,
        )

    return response.create(
        UserProfileResponse(
            id=result.id,
            username=result.username,
            country=result.country,
            privileges=result.privileges,
            registered_at=result.registered_at,
            latest_activity=result.latest_activity,
            is_online=result.is_online,
            clan=clan,
            discord=_discord_to_response(result.discord),
            stats=UserStatsResponse(
                mode=result.stats.mode,
                custom_mode=result.stats.custom_mode,
                global_rank=result.stats.global_rank,
                country_rank=result.stats.country_rank,
                pp=result.stats.pp,
                accuracy=result.stats.accuracy,
                playcount=result.stats.playcount,
                total_score=result.stats.total_score,
                ranked_score=result.stats.ranked_score,
                total_hits=result.stats.total_hits,
                playtime=result.stats.playtime,
                max_combo=result.stats.max_combo,
                replays_watched=result.stats.replays_watched,
                level=result.stats.level,
                first_places=result.stats.first_places,
            ),
        ),
    )


@router.get("/me/settings", response_model=response.BaseResponse[UserSettingsResponse])
async def get_settings(ctx: RequiresAuth) -> Response:
    result = await users.get_settings(ctx, ctx.user_id)
    result = response.unwrap(result)

    return response.create(
        UserSettingsResponse(
            username_aka=result.username_aka,
            favourite_mode=result.favourite_mode,
            prefer_relax=result.prefer_relax,
            play_style=result.play_style,
            show_country=result.show_country,
            email=result.email,
            custom_badge=CustomBadgeResponse(
                show=result.show_custom_badge,
                icon=result.custom_badge_icon,
                name=result.custom_badge_name,
                can_custom_badge=result.can_custom_badge,
            ),
            disabled_comments=result.disabled_comments,
        ),
    )


@router.put("/me/settings", response_model=response.BaseResponse[None])
async def update_settings(
    ctx: RequiresAuthTransaction,
    body: UpdateSettingsRequest,
) -> Response:
    result = await users.update_settings(
        ctx,
        ctx.user_id,
        username_aka=body.username_aka,
        favourite_mode=body.favourite_mode,
        prefer_relax=body.prefer_relax,
        play_style=body.play_style,
        show_country=body.show_country,
        custom_badge_icon=body.custom_badge.icon if body.custom_badge else None,
        custom_badge_name=body.custom_badge.name if body.custom_badge else None,
        show_custom_badge=body.custom_badge.show if body.custom_badge else None,
        disabled_comments=body.disabled_comments,
    )
    response.unwrap(result)

    return response.create(None)


@router.get("/me/userpage", response_model=response.BaseResponse[UserpageResponse])
async def get_my_userpage(ctx: RequiresAuth) -> Response:
    result = await users.get_userpage(ctx, ctx.user_id)
    result = response.unwrap(result)

    return response.create(UserpageResponse(content=result))


@router.put("/me/userpage", response_model=response.BaseResponse[None])
async def update_my_userpage(
    ctx: RequiresAuthTransaction,
    body: UpdateUserpageRequest,
) -> Response:
    result = await users.update_userpage(ctx, ctx.user_id, body.content)
    response.unwrap(result)

    return response.create(None)


@router.put("/me/username", response_model=response.BaseResponse[None])
async def change_username(
    ctx: RequiresAuthTransaction,
    body: ChangeUsernameRequest,
) -> Response:
    result = await users.change_username(ctx, ctx.user_id, body.username)
    response.unwrap(result)

    return response.create(None)


@router.get("/me/discord", response_model=response.BaseResponse[DiscordLinkResponse])
async def get_discord(ctx: RequiresAuth) -> Response:
    link = await users.get_discord_link(ctx, ctx.user_id)
    if not link:
        return response.create(DiscordLinkResponse(discord_id=None))
    return response.create(
        DiscordLinkResponse(
            discord_id=link.discord_id,
            discord_username=link.discord_username,
            discord_avatar=link.discord_avatar,
        ),
    )


@router.post("/me/discord", response_model=response.BaseResponse[DiscordLinkResponse])
async def link_discord(
    ctx: RequiresAuthTransaction,
    body: LinkDiscordRequest,
) -> Response:
    result = await users.link_discord(
        ctx,
        ctx.user_id,
        body.code,
        body.redirect_uri,
    )
    result = response.unwrap(result)

    return response.create(
        DiscordLinkResponse(
            discord_id=result.discord_id,
            discord_username=result.discord_username,
            discord_avatar=result.discord_avatar,
        ),
    )


@router.delete("/me/discord", response_model=response.BaseResponse[None])
async def unlink_discord(ctx: RequiresAuthTransaction) -> Response:
    result = await users.unlink_discord(ctx, ctx.user_id)
    response.unwrap(result)

    return response.create(None)


@router.get("/me/email", response_model=response.BaseResponse[EmailResponse])
async def get_email(ctx: RequiresAuth) -> Response:
    result = await users.get_email(ctx, ctx.user_id)
    result = response.unwrap(result)

    return response.create(EmailResponse(email=result))


@router.put("/me/password", response_model=response.BaseResponse[None])
async def change_password(
    request: Request,
    ctx: RequiresAuthTransaction,
    body: ChangePasswordRequest,
) -> Response:
    result = await users.change_password(
        ctx,
        ctx.user_id,
        request.headers.get("Authorization", "")[7:],
        body.current_password,
        body.new_password or "",
        body.new_email,
    )
    response.unwrap(result)

    return response.create(None)


class UploadResponse(BaseModel):
    path: str


@router.post("/me/avatar", response_model=response.BaseResponse[UploadResponse])
async def upload_avatar(ctx: RequiresAuth, file: UploadFile) -> Response:
    image_data = await file.read()

    result = await users.upload_avatar(ctx, ctx.user_id, image_data)
    result = response.unwrap(result)

    return response.create(UploadResponse(path=result))


@router.delete("/me/avatar", response_model=response.BaseResponse[None])
async def delete_avatar(ctx: RequiresAuth) -> Response:
    result = await users.delete_avatar(ctx, ctx.user_id)
    response.unwrap(result)

    return response.create(None)


@router.post("/me/banner", response_model=response.BaseResponse[UploadResponse])
async def upload_banner(ctx: RequiresAuth, file: UploadFile) -> Response:
    image_data = await file.read()

    result = await users.upload_banner(ctx, ctx.user_id, image_data)
    result = response.unwrap(result)

    return response.create(UploadResponse(path=result))


@router.delete("/me/banner", response_model=response.BaseResponse[None])
async def delete_banner(ctx: RequiresAuth) -> Response:
    result = await users.delete_banner(ctx, ctx.user_id)
    response.unwrap(result)

    return response.create(None)


@router.get("/{user_id}/card", response_model=response.BaseResponse[UserCardResponse])
async def get_user_card(
    ctx: OptionalAuth,
    user_id: int,
) -> Response:
    """Get minimal user info for hover cards. Optimized for fast loading."""
    result = await users.get_card(ctx, user_id, viewer=ctx.session)
    result = response.unwrap(result)

    return response.create(
        UserCardResponse(
            id=result.id,
            username=result.username,
            country=result.country,
            privileges=result.privileges,
            global_rank=result.global_rank,
            country_rank=result.country_rank,
            is_online=result.is_online,
            pp=result.pp,
            accuracy=result.accuracy,
            mode=result.mode,
            custom_mode=result.custom_mode,
        ),
    )


@router.get("/{user_id}", response_model=response.BaseResponse[UserProfileResponse])
async def get_user(
    ctx: OptionalAuth,
    user_id: int,
    mode: GameMode = Query(GameMode.STD),
    custom_mode: BoardMode = Query(CustomMode.VANILLA),
) -> Response:
    result = await users.get_profile(
        ctx, user_id, mode, custom_mode, viewer=ctx.session
    )
    result = response.unwrap(result)

    clan = None
    if result.clan:
        clan = ClanInfoResponse(
            id=result.clan.id,
            name=result.clan.name,
            tag=result.clan.tag,
        )

    return response.create(
        UserProfileResponse(
            id=result.id,
            username=result.username,
            country=result.country,
            privileges=result.privileges,
            registered_at=result.registered_at,
            latest_activity=result.latest_activity,
            is_online=result.is_online,
            clan=clan,
            discord=_discord_to_response(result.discord),
            stats=UserStatsResponse(
                mode=result.stats.mode,
                custom_mode=result.stats.custom_mode,
                global_rank=result.stats.global_rank,
                country_rank=result.stats.country_rank,
                pp=result.stats.pp,
                accuracy=result.stats.accuracy,
                playcount=result.stats.playcount,
                total_score=result.stats.total_score,
                ranked_score=result.stats.ranked_score,
                total_hits=result.stats.total_hits,
                playtime=result.stats.playtime,
                max_combo=result.stats.max_combo,
                replays_watched=result.stats.replays_watched,
                level=result.stats.level,
                first_places=result.stats.first_places,
            ),
        ),
    )


class ManiaKeyTotalsResponse(BaseModel):
    keys: int
    pp: int
    accuracy: float
    global_rank: int
    country_rank: int


@router.get(
    "/{user_id}/mania-keys",
    response_model=response.BaseResponse[list[ManiaKeyTotalsResponse]],
)
async def get_mania_keys(
    ctx: OptionalAuth,
    user_id: int,
    custom_mode: BoardMode = Query(CustomMode.VANILLA),
) -> Response:
    result = await users.get_mania_keys(ctx, user_id, custom_mode, viewer=ctx.session)
    result = response.unwrap(result)

    return response.create(
        [
            ManiaKeyTotalsResponse(
                keys=total.keys,
                pp=total.pp,
                accuracy=total.accuracy,
                global_rank=total.global_rank,
                country_rank=total.country_rank,
            )
            for total in result
        ],
    )


@router.get(
    "/{user_id}/userpage",
    response_model=response.BaseResponse[UserpageResponse],
)
async def get_userpage(
    ctx: RequiresContext,
    user_id: int,
) -> Response:
    result = await users.get_userpage(ctx, user_id)
    result = response.unwrap(result)

    return response.create(UserpageResponse(content=result))


class CommentResponse(BaseModel):
    id: int
    author_id: int
    author_username: str
    profile_id: int
    message: str
    created_at: int


@router.get(
    "/{user_id}/comments",
    response_model=response.BaseResponse[list[CommentResponse]],
)
async def list_profile_comments(
    ctx: OptionalAuth,
    user_id: int,
    page: int = Query(1, ge=1, le=MAX_PAGE),
    limit: int = Query(50, ge=1, le=100),
) -> Response:
    result = await comments.list_profile_comments(
        ctx, user_id, page, limit, viewer=ctx.session
    )
    result = response.unwrap(result)

    return response.create(
        [
            CommentResponse(
                id=c.id,
                author_id=c.author_id,
                author_username=c.author_username,
                profile_id=c.profile_id,
                message=c.message,
                created_at=c.created_at,
            )
            for c in result
        ],
    )


class FollowerStatsResponse(BaseModel):
    follower_count: int
    friend_count: int


@router.get(
    "/{user_id}/followers",
    response_model=response.BaseResponse[FollowerStatsResponse],
)
async def get_user_followers(
    ctx: RequiresContext,
    user_id: int,
) -> Response:
    result = await friends.get_follower_stats(ctx, user_id)
    result = response.unwrap(result)

    return response.create(
        FollowerStatsResponse(
            follower_count=result.follower_count,
            friend_count=result.friend_count,
        ),
    )


class AchievementResponse(BaseModel):
    id: int
    name: str
    description: str
    file: str
    achieved: bool
    achieved_at: int | None


@router.get(
    "/{user_id}/achievements",
    response_model=response.BaseResponse[list[AchievementResponse]],
)
async def get_user_achievements(
    ctx: OptionalAuth,
    user_id: int,
) -> Response:
    result = await achievements.get_user_achievements(ctx, user_id, viewer=ctx.session)
    result = response.unwrap(result)

    return response.create(
        [
            AchievementResponse(
                id=a.id,
                name=a.name,
                description=a.description,
                file=a.file,
                achieved=a.achieved,
                achieved_at=a.achieved_at,
            )
            for a in result
        ],
    )


class RankHistoryResponse(BaseModel):
    overall: int
    country: int | None
    captured_at: str


class PPHistoryResponse(BaseModel):
    pp: int | None
    captured_at: str


@router.get(
    "/{user_id}/history/rank",
    response_model=response.BaseResponse[list[RankHistoryResponse]],
)
async def get_user_rank_history(
    ctx: OptionalAuth,
    user_id: int,
    mode: GameMode = Query(GameMode.STD),
    custom_mode: CustomMode = Query(CustomMode.VANILLA),
) -> Response:
    result = await user_history.get_rank_history(
        ctx, user_id, mode, custom_mode, viewer=ctx.session
    )
    result = response.unwrap(result)

    return response.create(
        [
            RankHistoryResponse(
                overall=h.overall,
                country=h.country,
                captured_at=h.captured_at,
            )
            for h in result
        ],
    )


@router.get(
    "/{user_id}/history/pp",
    response_model=response.BaseResponse[list[PPHistoryResponse]],
)
async def get_user_pp_history(
    ctx: OptionalAuth,
    user_id: int,
    mode: GameMode = Query(GameMode.STD),
    custom_mode: CustomMode = Query(CustomMode.VANILLA),
) -> Response:
    result = await user_history.get_pp_history(
        ctx, user_id, mode, custom_mode, viewer=ctx.session
    )
    result = response.unwrap(result)

    return response.create(
        [
            PPHistoryResponse(
                pp=h.pp,
                captured_at=h.captured_at,
            )
            for h in result
        ],
    )


class MostPlayedBeatmapResponse(BaseModel):
    beatmap_id: int
    beatmapset_id: int
    song_name: str


class MostPlayedResponse(BaseModel):
    beatmap: MostPlayedBeatmapResponse
    playcount: int


class ProfileDifficultyResponse(BaseModel):
    beatmap_id: int
    version: str
    mode: int
    stars: float


class ProfileBeatmapSetResponse(BaseModel):
    beatmapset_id: int
    artist: str
    title: str
    creator: str | None
    creator_id: int | None
    status: int
    time: int
    difficulties: list[ProfileDifficultyResponse]


def _sets_response(result: list[beatmaps.ProfileBeatmapSet]) -> Response:
    return response.create(
        [
            ProfileBeatmapSetResponse(
                beatmapset_id=s.beatmapset_id,
                artist=s.artist,
                title=s.title,
                creator=s.creator,
                creator_id=s.creator_id,
                status=s.status,
                time=s.time,
                difficulties=[
                    ProfileDifficultyResponse(
                        beatmap_id=d.beatmap_id,
                        version=d.version,
                        mode=d.mode,
                        stars=d.stars,
                    )
                    for d in s.difficulties
                ],
            )
            for s in result
        ],
    )


@router.get(
    "/{user_id}/beatmaps/ranked",
    response_model=response.BaseResponse[list[ProfileBeatmapSetResponse]],
)
async def get_user_ranked_sets(
    ctx: RequiresContext,
    user_id: int,
    page: int = Query(1, ge=1, le=MAX_PAGE),
    limit: int = Query(5, ge=1, le=50),
) -> Response:
    result = await beatmaps.list_user_sets(ctx, user_id, "ranked", page, limit)
    return _sets_response(response.unwrap(result))


@router.get(
    "/{user_id}/beatmaps/mapped",
    response_model=response.BaseResponse[list[ProfileBeatmapSetResponse]],
)
async def get_user_mapped_sets(
    ctx: RequiresContext,
    user_id: int,
    page: int = Query(1, ge=1, le=MAX_PAGE),
    limit: int = Query(5, ge=1, le=50),
) -> Response:
    result = await beatmaps.list_user_sets(ctx, user_id, "mapped", page, limit)
    return _sets_response(response.unwrap(result))


@router.get(
    "/{user_id}/beatmaps/most-played",
    response_model=response.BaseResponse[list[MostPlayedResponse]],
)
async def get_user_most_played(
    ctx: RequiresContext,
    user_id: int,
    mode: GameMode = Query(GameMode.STD),
    custom_mode: CustomMode = Query(CustomMode.VANILLA),
    page: int = Query(1, ge=1, le=MAX_PAGE),
    limit: int = Query(5, ge=1, le=50),
) -> Response:
    result = await beatmaps.get_user_most_played(
        ctx,
        user_id,
        mode,
        custom_mode,
        page,
        limit,
    )
    result = response.unwrap(result)

    return response.create(
        [
            MostPlayedResponse(
                beatmap=MostPlayedBeatmapResponse(
                    beatmap_id=mp.beatmap.beatmap_id,
                    beatmapset_id=mp.beatmap.beatmapset_id,
                    song_name=mp.beatmap.song_name,
                ),
                playcount=mp.playcount,
            )
            for mp in result
        ],
    )
