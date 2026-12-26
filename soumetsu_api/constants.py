"""Centralized constants for Soumetsu API."""

from __future__ import annotations

from enum import IntEnum
from typing import Annotated

from fastapi import Query
from pydantic import BeforeValidator

# Far past any real page, and keeps (page - 1) * limit within what MySQL and Redis accept.
MAX_PAGE = 1_000_000_000


class GameMode(IntEnum):
    """osu! game modes."""

    STD = 0
    TAIKO = 1
    CTB = 2
    MANIA = 3


class ManiaKeys(IntEnum):
    """The key counts mania has rankings of their own for."""

    FOUR = 4
    SEVEN = 7


class CustomMode(IntEnum):
    """Custom game modes (vanilla, relax, autopilot and their lazer counterparts)."""

    VANILLA = 0
    RELAX = 1
    AUTOPILOT = 2
    LAZER = 3
    LAZER_RELAX = 4
    LAZER_AUTOPILOT = 5


class OverallMode(IntEnum):
    """Stable and lazer taken together, numbered on from CustomMode. A request asks for these with vanilla, relax
    and autopilot, which find_board turns into them while the overall_leaderboards setting is on."""

    VANILLA = 6
    RELAX = 7
    AUTOPILOT = 8


def _from_old_number(value: object) -> object:
    return int(str(value)) - 6 if str(value) in ("6", "7", "8") else value


# The boards of both clients used to be asked for as 6 to 8, which some bots still do. FastAPI only runs the
# validator with the Query in here, so a parameter's default is given without one.
BoardMode = Annotated[
    CustomMode,
    BeforeValidator(_from_old_number),
    Query(
        description="0 vanilla, 1 relax and 2 autopilot, with stable and lazer plays together. 3 to 5 are the same "
        "on lazer alone.",
    ),
]


# The modes backed by the stable score tables
STABLE_CUSTOM_MODES = (CustomMode.VANILLA, CustomMode.RELAX, CustomMode.AUTOPILOT)

# The lazer_scores.variant each lazer mode reads
LAZER_VARIANTS: dict[int, int] = {
    CustomMode.LAZER: 0,
    CustomMode.LAZER_RELAX: 1,
    CustomMode.LAZER_AUTOPILOT: 2,
}

# The stable score table and lazer_scores.variant each overall mode reads together
OVERALL_VARIANTS: dict[int, int] = {
    OverallMode.VANILLA: 0,
    OverallMode.RELAX: 1,
    OverallMode.AUTOPILOT: 2,
}


def custom_mode_of(score_id: int) -> CustomMode:
    """Where a score is stored. Ids are unique across the server, as each table counts through a block of its
    own. Lazer's block gives LAZER whatever the score's variant is."""
    if score_id >= 2_000_000_000:
        return CustomMode.AUTOPILOT
    if score_id >= 1_500_000_000:
        return CustomMode.LAZER
    if score_id >= 1 << 30:
        return CustomMode.RELAX
    return CustomMode.VANILLA


# The game modes vanilla, relax and autopilot each have
VARIANT_MODES = ((0, 1, 2, 3), (0, 1, 2), (0,))

# Level calculation constants
LEVEL_100_THRESHOLD = 100
MAX_LEVEL = 120
LEVEL_BASE_SCORE = 5000
LEVEL_HIGH_MULTIPLIER = 1.8
LEVEL_HIGH_BASE = 60
LEVEL_100_SCORE = 26931190829
LEVEL_100_INCREMENT = 100000000000


def is_valid_mode(mode: int) -> bool:
    """Check if mode is a valid game mode (0-3)."""
    return 0 <= mode <= 3


def is_valid_custom_mode(custom_mode: int) -> bool:
    """Check if custom mode is valid (0-5)."""
    return 0 <= custom_mode <= 5


def has_key_rankings(mode: int, custom_mode: int) -> bool:
    """Only vanilla mania counts keys, on any client."""
    return mode == GameMode.MANIA and custom_mode % 3 == 0


def stats_params(mode: int, custom_mode: int) -> dict[str, int]:
    """The user_stats columns that pick out a mode. A custom mode is client * 3 + variant."""
    client, variant = divmod(custom_mode, 3)
    return {"client": client, "variant": variant, "mode": mode}
