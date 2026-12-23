"""API tests for the key count filter of the rankings."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


@pytest.mark.parametrize(
    ("query", "status"),
    [
        ("mode=3&keys=5", 422),
        ("mode=0&keys=4", 400),
        ("mode=3&keys=4&sort=score", 400),
    ],
)
@pytest.mark.parametrize("path", ["", "country/pl"])
async def test_refuses_keys_without_rankings(
    test_client: AsyncClient,
    path: str,
    query: str,
    status: int,
) -> None:
    result = await test_client.get(f"/api/v2/leaderboard/{path}?{query}")

    assert result.status_code == status
