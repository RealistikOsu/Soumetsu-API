import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
@pytest.mark.parametrize("custom_mode", [6, 7, 8])
async def test_recent_takes_the_overall_modes_best_does(
    test_client: AsyncClient, custom_mode: int
) -> None:
    query = f"mode=0&custom_mode={custom_mode}"
    best = await test_client.get(f"/api/v2/users/9/scores/best?{query}")
    recent = await test_client.get(f"/api/v2/users/9/scores/recent?{query}")

    assert recent.status_code != 422
    assert recent.status_code == best.status_code


@pytest.mark.asyncio
async def test_score_detail_reads_the_session(test_client: AsyncClient) -> None:
    response = await test_client.get("/api/v2/scores/1/detail")

    assert response.status_code != 500


@pytest.mark.asyncio
@pytest.mark.parametrize("custom_mode", [6, 7, 8])
async def test_top_plays_take_the_overall_modes(
    test_client: AsyncClient, custom_mode: int,
) -> None:
    response = await test_client.get(
        f"/api/v2/scores/top?mode=0&custom_mode={custom_mode}",
    )

    assert response.status_code != 422


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mods", "accepted"),
    [("NM", True), ("HD", True), ("HDDT", True), ("XX", False), ("NMHD", False), ("H", False)],
)
async def test_top_plays_take_a_mod_filter(
    test_client: AsyncClient, mods: str, accepted: bool,
) -> None:
    response = await test_client.get(f"/api/v2/scores/top?mode=0&mods={mods}")

    assert (response.status_code != 422) is accepted
