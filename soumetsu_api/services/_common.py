from __future__ import annotations

from abc import ABC
from abc import ABCMeta
from abc import abstractmethod
from enum import EnumMeta
from enum import StrEnum

try:
    from typing import TypeIs
except ImportError:
    from typing_extensions import TypeIs

from fastapi import status

from soumetsu_api.adapters.mysql import ImplementsMySQL
from soumetsu_api.adapters.redis import RedisClient
from soumetsu_api.adapters.storage import StorageAdapter
from soumetsu_api.constants import STABLE_CUSTOM_MODES
from soumetsu_api.constants import OverallMode
from soumetsu_api.constants import is_valid_custom_mode
from soumetsu_api.resources import AchievementsRepository
from soumetsu_api.resources import AdminRepository
from soumetsu_api.resources import BadgesRepository
from soumetsu_api.resources import BeatmapsRepository
from soumetsu_api.resources import CacheRepository
from soumetsu_api.resources import ClanFilesRepository
from soumetsu_api.resources import ClansRepository
from soumetsu_api.resources import CommentsRepository
from soumetsu_api.resources import DailyStatsRepository
from soumetsu_api.resources import DiscordOAuthRepository
from soumetsu_api.resources import ExampleRepository
from soumetsu_api.resources import FriendsRepository
from soumetsu_api.resources import LeaderboardRepository
from soumetsu_api.resources import MultiplayerRepository
from soumetsu_api.resources import RankedPlayRepository
from soumetsu_api.resources import RoomsRepository
from soumetsu_api.resources import ScoresRepository
from soumetsu_api.resources import SessionRepository
from soumetsu_api.resources import StatsRepository
from soumetsu_api.resources import TwoFactorRepository
from soumetsu_api.resources import UploadRequestsRepository
from soumetsu_api.resources import UserFilesRepository
from soumetsu_api.resources import UserHistoryRepository
from soumetsu_api.resources import UserRepository
from soumetsu_api.resources import UserStatsRepository


class _CombinedMeta(EnumMeta, ABCMeta):
    pass


class ServiceError(ABC, StrEnum, metaclass=_CombinedMeta):
    _ignore_ = ["OnSuccess"]
    type OnSuccess[T] = T | ServiceError

    @abstractmethod
    def service(self) -> str: ...

    def status_code(self) -> int:
        return status.HTTP_500_INTERNAL_SERVER_ERROR

    def resolve_name(self) -> str:
        return f"{self.service()}.{self.value}"


def is_success[V](result: ServiceError.OnSuccess[V]) -> TypeIs[V]:
    return not isinstance(result, ServiceError)


def is_error[V](result: ServiceError.OnSuccess[V]) -> TypeIs[ServiceError]:
    return isinstance(result, ServiceError)


class AbstractContext(ABC):
    @property
    @abstractmethod
    def _mysql(self) -> ImplementsMySQL: ...

    @property
    @abstractmethod
    def _redis(self) -> RedisClient: ...

    @property
    @abstractmethod
    def _storage(self) -> StorageAdapter: ...

    @property
    def examples(self) -> ExampleRepository:
        return ExampleRepository(self._mysql)

    @property
    def users(self) -> UserRepository:
        return UserRepository(self._mysql)

    @property
    def user_stats(self) -> UserStatsRepository:
        return UserStatsRepository(self._mysql)

    @property
    def sessions(self) -> SessionRepository:
        return SessionRepository(self._redis)

    @property
    def stats(self) -> StatsRepository:
        return StatsRepository(self._redis)

    @property
    def two_factor(self) -> TwoFactorRepository:
        return TwoFactorRepository(self._mysql, self._redis)

    @property
    def scores(self) -> ScoresRepository:
        return ScoresRepository(self._mysql)

    @property
    def beatmaps(self) -> BeatmapsRepository:
        return BeatmapsRepository(self._mysql)

    @property
    def leaderboard(self) -> LeaderboardRepository:
        return LeaderboardRepository(self._mysql, self._redis)

    @property
    def cache(self) -> CacheRepository:
        return CacheRepository(self._redis)

    @property
    def clans(self) -> ClansRepository:
        return ClansRepository(self._mysql)

    @property
    def discord_oauth(self) -> DiscordOAuthRepository:
        return DiscordOAuthRepository(self._mysql)

    @property
    def friends(self) -> FriendsRepository:
        return FriendsRepository(self._mysql)

    @property
    def comments(self) -> CommentsRepository:
        return CommentsRepository(self._mysql)

    @property
    def admin(self) -> AdminRepository:
        return AdminRepository(self._mysql, self._redis)

    @property
    def badges(self) -> BadgesRepository:
        return BadgesRepository(self._mysql)

    @property
    def achievements(self) -> AchievementsRepository:
        return AchievementsRepository(self._mysql)

    @property
    def upload_requests(self) -> UploadRequestsRepository:
        return UploadRequestsRepository(self._mysql)

    @property
    def user_history(self) -> UserHistoryRepository:
        return UserHistoryRepository(self._mysql)

    @property
    def multiplayer(self) -> MultiplayerRepository:
        return MultiplayerRepository(self._mysql)

    @property
    def daily_stats(self) -> DailyStatsRepository:
        return DailyStatsRepository(self._mysql)

    @property
    def ranked_play(self) -> RankedPlayRepository:
        return RankedPlayRepository(self._mysql)

    @property
    def rooms(self) -> RoomsRepository:
        return RoomsRepository(self._mysql)

    @property
    def user_files(self) -> UserFilesRepository:
        return UserFilesRepository(self._storage)

    @property
    def clan_files(self) -> ClanFilesRepository:
        return ClanFilesRepository(self._storage)


async def find_board(ctx: AbstractContext, custom_mode: int) -> int | None:
    """What a request's custom mode reads. Vanilla, relax and autopilot are stable and lazer together while the
    overall leaderboards are on, and stable alone while they are off."""
    if not is_valid_custom_mode(custom_mode):
        return None
    if (
        custom_mode in STABLE_CUSTOM_MODES
        and await ctx.leaderboard.is_overall_enabled()
    ):
        return OverallMode.VANILLA + custom_mode
    return custom_mode
