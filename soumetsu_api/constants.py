"""Centralized constants for Soumetsu API."""

from __future__ import annotations

from enum import IntEnum

# Far past any real page, and keeps (page - 1) * limit within what MySQL and Redis accept.
MAX_PAGE = 1_000_000_000


class GameMode(IntEnum):
    """osu! game modes."""

    STD = 0
    TAIKO = 1
    CTB = 2
    MANIA = 3


class CustomMode(IntEnum):
    """Custom game modes (vanilla, relax, autopilot and their lazer counterparts)."""

    VANILLA = 0
    RELAX = 1
    AUTOPILOT = 2
    LAZER = 3
    LAZER_RELAX = 4
    LAZER_AUTOPILOT = 5


# The modes backed by the stable score tables
STABLE_CUSTOM_MODES = (CustomMode.VANILLA, CustomMode.RELAX, CustomMode.AUTOPILOT)

# The lazer_scores.variant each lazer mode reads
LAZER_VARIANTS: dict[int, int] = {
    CustomMode.LAZER: 0,
    CustomMode.LAZER_RELAX: 1,
    CustomMode.LAZER_AUTOPILOT: 2,
}

# Database column suffixes for mode-specific stats
MODE_SUFFIXES: dict[int, str] = {
    GameMode.STD: "std",
    GameMode.TAIKO: "taiko",
    GameMode.CTB: "ctb",
    GameMode.MANIA: "mania",
}

# Database table names for custom mode-specific stats
STATS_TABLES: dict[int, str] = {
    CustomMode.VANILLA: "users_stats",
    CustomMode.RELAX: "rx_stats",
    CustomMode.AUTOPILOT: "ap_stats",
    CustomMode.LAZER: "lazer_stats",
    CustomMode.LAZER_RELAX: "lazer_rx_stats",
    CustomMode.LAZER_AUTOPILOT: "lazer_ap_stats",
}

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


def get_mode_suffix(mode: int) -> str:
    """Get the database column suffix for a game mode."""
    return MODE_SUFFIXES[mode]


def get_stats_table(custom_mode: int) -> str:
    """Get the database table name for a custom mode."""
    return STATS_TABLES[custom_mode]
