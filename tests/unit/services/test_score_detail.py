from types import SimpleNamespace

import pytest

from soumetsu_api.resources.scores import LazerScoreDetailData
from soumetsu_api.resources.scores import LazerScorePlayerData
from soumetsu_api.resources.sessions import SessionData
from soumetsu_api.services import scores
from soumetsu_api.services.scores import ScoreError
from soumetsu_api.utilities.privileges import UserPrivileges

RESTRICTED = UserPrivileges.NORMAL
STAFF = (
    UserPrivileges.PUBLIC | UserPrivileges.NORMAL | UserPrivileges.ADMIN_MANAGE_USERS
)

DETAIL = LazerScoreDetailData(
    id=1076321260,
    is_stable=True,
    variant=1,
    play_mode=0,
    score=1,
    accuracy=99.0,
    max_combo=1,
    pp=1.0,
    rank="S",
    passed=True,
    submitted_at=1,
    has_replay=False,
    ranked_mods=True,
    mods=[],
    statistics={},
    beatmap_md5="x",
    beatmap=None,
    player=LazerScorePlayerData(
        id=13355, username="p", country="XX", privileges=RESTRICTED, last_active=1,
    ),
)


class _Scores:
    async def find_detail(self, score_id: int) -> LazerScoreDetailData:
        return DETAIL

    async def find_global_rank(self, score_id: int) -> int | None:
        return None


def _session(user_id: int, privileges: int, *, mfa: bool = True) -> SessionData:
    return SessionData(
        user_id=user_id,
        privileges=privileges,
        created_at=0,
        expires_at=0,
        ip_address="",
        mfa=mfa,
    )


async def _detail(viewer: SessionData | None) -> object:
    ctx = SimpleNamespace(scores=_Scores())
    return await scores.get_score_detail(ctx, DETAIL.id, viewer=viewer)  # type: ignore[arg-type]  # the service only reads ctx.scores


@pytest.mark.asyncio
async def test_a_restricted_players_score_is_hidden_from_the_public():
    assert await _detail(None) == ScoreError.SCORE_NOT_FOUND
    assert (
        await _detail(_session(1, UserPrivileges.PUBLIC | UserPrivileges.NORMAL))
        == ScoreError.SCORE_NOT_FOUND
    )


@pytest.mark.asyncio
async def test_the_player_and_staff_can_open_a_restricted_players_score():
    for viewer in (_session(13355, RESTRICTED), _session(2, STAFF)):
        result = await _detail(viewer)
        assert not isinstance(result, ScoreError)
        assert result.score.id == DETAIL.id


@pytest.mark.asyncio
async def test_staff_without_two_factor_cannot():
    assert await _detail(_session(2, STAFF, mfa=False)) == ScoreError.SCORE_NOT_FOUND
