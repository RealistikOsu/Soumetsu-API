from __future__ import annotations

import httpx

from soumetsu_api import settings
from soumetsu_api.utilities import tls

VERIFY_URL = "https://api.hcaptcha.com/siteverify"


async def verify_token(token: str | None, remote_ip: str | None = None) -> bool:
    if not settings.HCAPTCHA_ENABLED:
        return True

    if not settings.HCAPTCHA_SECRET_KEY:
        return True

    if not token:
        return False

    data = {
        "secret": settings.HCAPTCHA_SECRET_KEY,
        "response": token,
    }

    if remote_ip:
        data["remoteip"] = remote_ip

    async with httpx.AsyncClient(verify=tls.SSL_CONTEXT) as client:
        response = await client.post(VERIFY_URL, data=data)

    if response.status_code != 200:
        return False

    result = response.json()
    return result.get("success", False)
