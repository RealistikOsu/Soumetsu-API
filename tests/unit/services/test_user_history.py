from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from soumetsu_api.constants import CustomMode
from soumetsu_api.resources.user_history import UserHistoryData
from soumetsu_api.services import user_history
from soumetsu_api.utilities import privileges


def _context() -> SimpleNamespace:
    row = UserHistoryData(rank=5, pp=100, country_rank=1, captured_at="2026-12-22")
    user = SimpleNamespace(id=1, privileges=privileges.UserPrivileges.PUBLIC)
    return SimpleNamespace(
        users=SimpleNamespace(find_by_id=AsyncMock(return_value=user)),
        user_history=SimpleNamespace(get_history=AsyncMock(return_value=[row])),
    )


@pytest.mark.parametrize(
    ("custom_mode", "mode", "history_mode"),
    [
        (CustomMode.VANILLA, 3, 3),
        (CustomMode.RELAX, 2, 6),
        (CustomMode.AUTOPILOT, 0, 7),
    ],
)
async def test_history_reads_the_recorded_mode(
    custom_mode: CustomMode, mode: int, history_mode: int,
) -> None:
    ctx = _context()

    result = await user_history.get_rank_history(ctx, 1, mode, custom_mode)

    ctx.user_history.get_history.assert_awaited_once_with(1, history_mode)
    assert len(result) == 1


async def test_lazer_has_no_history() -> None:
    ctx = _context()

    assert await user_history.get_pp_history(ctx, 1, 0, CustomMode.LAZER) == []
