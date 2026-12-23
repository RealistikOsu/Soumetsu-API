from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter
from fastapi import Response
from pydantic import BaseModel
from pydantic import Field

from soumetsu_api.api.v2 import response
from soumetsu_api.api.v2.context import RequiresAuth
from soumetsu_api.api.v2.context import RequiresAuthTransaction
from soumetsu_api.services import admin
from soumetsu_api.utilities.validation import Latin1Str
from soumetsu_api.utilities.validation import Utf8mb3Str

router = APIRouter(prefix="/admin")


class CreateLogRequest(BaseModel):
    text: Utf8mb3Str
    through: Utf8mb3Str = "soumetsu-api"


class LogResponse(BaseModel):
    log_id: int


class UserStatusRequest(BaseModel):
    action: str  # "ban", "restrict", "unrestrict"
    reason: Annotated[Utf8mb3Str, Field(max_length=128)] = ""


class UpdateUserRequest(BaseModel):
    username: Annotated[Latin1Str, Field(max_length=30)] | None = None
    email: Annotated[Latin1Str, Field(max_length=254)] | None = None
    country: Annotated[Utf8mb3Str, Field(max_length=2)] | None = None
    silence_end: Annotated[int, Field(ge=-(2**31), lt=2**31)] | None = None
    notes: Utf8mb3Str | None = None


class WipeStatsRequest(BaseModel):
    mode: int | None = None
    custom_mode: int = 0


@router.post("/logs", response_model=response.BaseResponse[LogResponse])
async def create_log(
    ctx: RequiresAuthTransaction,
    body: CreateLogRequest,
) -> Response:
    result = await admin.create_staff_log(
        ctx,
        ctx.user_id,
        ctx.privileges,
        body.text,
        body.through,
    )
    result = response.unwrap(result)

    return response.create(LogResponse(log_id=result))


@router.put(
    "/users/{user_id}/status",
    response_model=response.BaseResponse[None],
)
async def update_user_status(
    # Autocommit, so the ban is in place by the time bancho and new logins react to it.
    ctx: RequiresAuth,
    user_id: int,
    body: UserStatusRequest,
) -> Response:
    match body.action:
        case "ban":
            result = await admin.ban_user(
                ctx,
                ctx.user_id,
                ctx.privileges,
                user_id,
                body.reason,
            )
        case "restrict":
            result = await admin.restrict_user(
                ctx,
                ctx.user_id,
                ctx.privileges,
                user_id,
                body.reason,
            )
        case "unrestrict":
            result = await admin.unrestrict_user(
                ctx,
                ctx.user_id,
                ctx.privileges,
                user_id,
            )
        case _:
            return response.create(
                data="admin.invalid_action",
                status=400,
            )

    response.unwrap(result)
    return response.create(None)


@router.patch(
    "/users/{user_id}",
    response_model=response.BaseResponse[None],
)
async def update_user(
    ctx: RequiresAuthTransaction,
    user_id: int,
    body: UpdateUserRequest,
) -> Response:
    result = await admin.update_user(
        ctx,
        ctx.user_id,
        ctx.privileges,
        user_id,
        body.username,
        body.email,
        body.country,
        body.silence_end,
        body.notes,
    )
    response.unwrap(result)

    return response.create(None)


@router.post(
    "/users/{user_id}/wipe",
    response_model=response.BaseResponse[None],
)
async def wipe_user_stats(
    ctx: RequiresAuthTransaction,
    user_id: int,
    body: WipeStatsRequest,
) -> Response:
    result = await admin.wipe_user_stats(
        ctx,
        ctx.user_id,
        ctx.privileges,
        user_id,
        body.mode,
        body.custom_mode,
    )
    response.unwrap(result)

    return response.create(None)


@router.delete(
    "/users/{user_id}/avatar",
    response_model=response.BaseResponse[None],
)
async def reset_user_avatar(
    ctx: RequiresAuthTransaction,
    user_id: int,
) -> Response:
    result = await admin.reset_avatar(
        ctx,
        ctx.user_id,
        ctx.privileges,
        user_id,
    )
    response.unwrap(result)

    return response.create(None)
