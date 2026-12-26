"""Every score the API returns says which client set it."""

from __future__ import annotations

import pytest
from soumetsu_api.api.v2.beatmaps import ScoreResponse as BoardScoreResponse
from soumetsu_api.api.v2.clans import ClanTopScoreResponse
from soumetsu_api.api.v2.scores import LazerScoreDetailResponse
from soumetsu_api.api.v2.scores import ScoreResponse
from soumetsu_api.api.v2.scores import ScoreTopPlayResponse
from soumetsu_api.api.v2.scores import ScoreWithBeatmapResponse


@pytest.mark.parametrize(
    "model",
    [
        ScoreResponse,
        ScoreWithBeatmapResponse,
        ScoreTopPlayResponse,
        LazerScoreDetailResponse,
        BoardScoreResponse,
        ClanTopScoreResponse,
    ],
)
@pytest.mark.parametrize(
    ("score_id", "is_stable"),
    [
        (7, True),
        (1_076_343_012, True),
        (1_499_999_999, True),
        (1_500_000_000, False),
        (1_500_006_694, False),
        (2_000_000_000, True),
    ],
)
def test_a_score_says_whether_stable_set_it(
    model: type, score_id: int, is_stable: bool
) -> None:
    dumped = model.model_construct(id=score_id).model_dump(include={"is_stable"})

    assert dumped == {"is_stable": is_stable}
    assert "is_stable" in model.model_json_schema(mode="serialization")["properties"]
