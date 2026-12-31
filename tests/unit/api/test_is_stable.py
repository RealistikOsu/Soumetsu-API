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
def test_every_score_has_to_say_whether_stable_set_it(model: type) -> None:
    assert "is_stable" in model.model_json_schema()["required"]
