"""Unit tests for narrowing top plays down to a set of mods."""

from __future__ import annotations

from typing import Any

import pytest

from soumetsu_api.resources.scores import ScoresRepository
from tests.conftest import MockMySQLAdapter

HD = 8
DT = 64
# SD, RX, NC, AP and PF.
IGNORED = 32 | 128 | 512 | 8192 | 16384


@pytest.fixture
def queries(mock_mysql: MockMySQLAdapter, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []

    async def fetch_all(query: str, values: dict[str, Any] | None = None) -> list[Any]:
        seen.append(query)
        return []

    monkeypatch.setattr(mock_mysql, "fetch_all", fetch_all)
    return seen


async def test_stable_plays_match_the_mods_exactly(
    mock_mysql: MockMySQLAdapter,
    queries: list[str],
) -> None:
    await ScoresRepository(mock_mysql).list_top_plays(0, 0, mods=["HD", "DT"])

    assert f"s.legacy_mods & ~{IGNORED} = {HD | DT}" in queries[0]
    assert '["CL", "RX", "AP", "SD", "PF", "HD", "DT", "NC"]' in queries[0]


async def test_lazer_plays_have_the_mods_and_no_others(
    mock_mysql: MockMySQLAdapter,
    queries: list[str],
) -> None:
    await ScoresRepository(mock_mysql).list_top_plays(0, 3, mods=["DT"])

    assert """'["DT", "NC"]'""" in queries[0]
    assert '["CL", "RX", "AP", "SD", "PF", "DT", "NC"]' in queries[0]


async def test_overall_plays_are_narrowed_on_both_clients(
    mock_mysql: MockMySQLAdapter,
    queries: list[str],
) -> None:
    await ScoresRepository(mock_mysql).list_top_plays(0, 6, mods=["HD"])

    assert f"s.legacy_mods & ~{IGNORED} = {HD}" in queries[0]
    assert """'["HD"]'""" in queries[0]


async def test_no_mods_match_plays_without_any(
    mock_mysql: MockMySQLAdapter,
    queries: list[str],
) -> None:
    await ScoresRepository(mock_mysql).list_top_plays(0, 6, mods=[])

    assert f"s.legacy_mods & ~{IGNORED} = 0" in queries[0]
    assert "JSON_OVERLAPS" not in queries[0]


@pytest.mark.parametrize("custom_mode", [0, 3, 6])
async def test_no_filter_leaves_mods_alone(
    mock_mysql: MockMySQLAdapter,
    queries: list[str],
    custom_mode: int,
) -> None:
    await ScoresRepository(mock_mysql).list_top_plays(0, custom_mode)

    assert "s.legacy_mods &" not in queries[0]
    assert "JSON_" not in queries[0]
