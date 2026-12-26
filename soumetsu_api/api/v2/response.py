from __future__ import annotations

from typing import Any

from fastapi import status
from fastapi.responses import Response
from pydantic import BaseModel
from pydantic import computed_field

from soumetsu_api.constants import CustomMode
from soumetsu_api.constants import custom_mode_of
from soumetsu_api.services import ServiceError
from soumetsu_api.utilities import logging

logger = logging.get_logger(__name__)


class BaseResponse[T](BaseModel):
    status: int
    data: T


class BaseScore(BaseModel):
    id: int

    @computed_field(description="False for a play set on lazer.")
    @property
    def is_stable(self) -> bool:
        return custom_mode_of(self.id) != CustomMode.LAZER


class ServiceInterruptionException(Exception):
    def __init__(self, response: Response) -> None:
        self.response = response


def create(data: Any, *, status: int = status.HTTP_200_OK) -> Response:

    model_json = BaseResponse(status=status, data=data).model_dump_json(
        exclude_none=False,
    )
    return Response(
        content=model_json,
        media_type="application/json",
        status_code=status,
    )


def unwrap[T](service_response: ServiceError.OnSuccess[T]) -> T:
    if isinstance(service_response, ServiceError):
        logger.debug(
            "API call was interrupted by a service error.",
            extra={
                "error": service_response.resolve_name(),
                "status_code": service_response.status_code(),
            },
        )

        raise ServiceInterruptionException(
            create(
                data=service_response.resolve_name(),
                status=service_response.status_code(),
            ),
        )

    return service_response
