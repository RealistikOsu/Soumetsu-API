from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from soumetsu_api.services import users
from soumetsu_api.services.users import UserError
from soumetsu_api.utilities.privileges import UserPrivileges

DAY = 24 * 60 * 60
SUPPORTER = UserPrivileges.PUBLIC | UserPrivileges.NORMAL | UserPrivileges.DONOR


def _context(renamed_days_ago: float | None, privileges: int = SUPPORTER) -> SimpleNamespace:
    renamed_at = None if renamed_days_ago is None else int(time.time() - renamed_days_ago * DAY)
    return SimpleNamespace(
        users=SimpleNamespace(
            find_by_id=AsyncMock(
                return_value=SimpleNamespace(username="before", privileges=privileges)
            ),
            username_exists=AsyncMock(return_value=False),
            username_in_history=AsyncMock(return_value=False),
            last_renamed_at=AsyncMock(return_value=renamed_at),
            update_username=AsyncMock(),
        ),
    )


@pytest.mark.parametrize("renamed_days_ago", [None, 7.1])
async def test_a_supporter_can_rename_after_a_week(renamed_days_ago: float | None) -> None:
    ctx = _context(renamed_days_ago)

    assert await users.change_username(ctx, 1, "after") is None
    ctx.users.update_username.assert_awaited_once_with(1, "after", "before")


@pytest.mark.parametrize("renamed_days_ago", [0, 6.9])
async def test_a_second_rename_within_a_week_is_refused(renamed_days_ago: float) -> None:
    ctx = _context(renamed_days_ago)

    assert await users.change_username(ctx, 1, "after") is UserError.USERNAME_COOLDOWN
    ctx.users.update_username.assert_not_awaited()


async def test_only_supporters_can_rename() -> None:
    ctx = _context(None, UserPrivileges.PUBLIC | UserPrivileges.NORMAL)

    assert await users.change_username(ctx, 1, "after") is UserError.FORBIDDEN
    ctx.users.update_username.assert_not_awaited()
