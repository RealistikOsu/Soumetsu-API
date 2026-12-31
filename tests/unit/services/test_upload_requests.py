"""Unit tests for the upload requests service."""

from __future__ import annotations

import pytest

from soumetsu_api.services import upload_requests
from soumetsu_api.services._common import is_success
from tests.conftest import LAZER_ROW
from tests.conftest import STABLE_ROW
from tests.conftest import MockContext
from tests.conftest import MockMySQLAdapter

PLAYER = 5
OPEN_LOOKUP = "SELECT user_id, status FROM upload_requests"

SCORE_ROW = {**STABLE_ROW, "id": 77, "player_id": PLAYER}


class TestVote:
    @pytest.mark.asyncio
    async def test_cannot_vote_on_own_request(
        self,
        mock_context: MockContext,
        mock_mysql: MockMySQLAdapter,
    ) -> None:
        mock_mysql.set_result(OPEN_LOOKUP, {"user_id": PLAYER, "status": 0})

        result = await upload_requests.vote(mock_context, PLAYER, 1, 1)

        assert result == upload_requests.UploadRequestError.CANNOT_VOTE

    @pytest.mark.asyncio
    async def test_cannot_vote_once_decided(
        self,
        mock_context: MockContext,
        mock_mysql: MockMySQLAdapter,
    ) -> None:
        mock_mysql.set_result(OPEN_LOOKUP, {"user_id": 9, "status": 1})

        result = await upload_requests.vote(mock_context, PLAYER, 1, 1)

        assert result == upload_requests.UploadRequestError.CANNOT_VOTE

    @pytest.mark.asyncio
    async def test_returns_the_new_counts(
        self,
        mock_context: MockContext,
        mock_mysql: MockMySQLAdapter,
    ) -> None:
        mock_mysql.set_result(OPEN_LOOKUP, {"user_id": 9, "status": 0})
        mock_mysql.set_result("FROM upload_request_votes WHERE", {"up": 2, "down": 1})

        result = await upload_requests.vote(mock_context, PLAYER, 1, -1)

        assert is_success(result)
        assert (result.up, result.down, result.mine) == (2, 1, -1)


class TestCreateRequest:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "row", [SCORE_ROW | {"player_id": 9}, LAZER_ROW | {"player_id": PLAYER}],
    )
    async def test_only_takes_the_players_own_stable_scores(
        self,
        mock_context: MockContext,
        mock_mysql: MockMySQLAdapter,
        row: dict,
    ) -> None:
        mock_mysql.set_result("FROM scores_new", row)

        result = await upload_requests.create_request(
            mock_context,
            PLAYER,
            3,
            77,
            "",
            "Clean play",
        )

        assert result == upload_requests.UploadRequestError.SCORE_NOT_FOUND

    @pytest.mark.asyncio
    async def test_limits_open_requests(
        self,
        mock_context: MockContext,
        mock_mysql: MockMySQLAdapter,
    ) -> None:
        mock_mysql.set_result("FROM scores_new", SCORE_ROW)
        mock_mysql.set_result(
            "FROM upload_requests WHERE user_id",
            upload_requests.MAX_OPEN_PER_USER,
        )

        result = await upload_requests.create_request(
            mock_context,
            PLAYER,
            3,
            77,
            "",
            "Clean play",
        )

        assert result == upload_requests.UploadRequestError.TOO_MANY_OPEN


class TestSkinLink:
    @pytest.mark.asyncio
    async def test_rejects_a_bad_skin_link(
        self,
        mock_context: MockContext,
        mock_mysql: MockMySQLAdapter,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        mock_mysql.set_result("FROM scores_new", SCORE_ROW)
        mock_mysql.set_result("FROM upload_requests WHERE user_id", 0)

        async def invalid(url: str) -> bool:
            return False

        monkeypatch.setattr(upload_requests.skins, "is_valid_skin_url", invalid)

        result = await upload_requests.create_request(
            mock_context,
            PLAYER,
            3,
            77,
            "https://example.com/not-a-skin",
            "Clean play",
        )

        assert result == upload_requests.UploadRequestError.INVALID_SKIN
