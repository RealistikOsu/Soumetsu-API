from __future__ import annotations

import pytest

from soumetsu_api.utilities import validation


@pytest.mark.parametrize("username", ["Aochi", "two words", "[x]_-"])
def test_accepts_ordinary_usernames(username: str) -> None:
    validation.validate_username(username)


@pytest.mark.parametrize("username", ["name ", " name", " name ", "two words "])
def test_refuses_outer_spaces(username: str) -> None:
    with pytest.raises(validation.ValidationError):
        validation.validate_username(username)
