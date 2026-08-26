from __future__ import annotations

from typing import Any, Protocol

from vk_ai.exceptions import AuthenticationError, SessionDataError


class JsonResponse(Protocol):
    status_code: int

    def json(self) -> Any: ...


def parse_feed_identity(response: JsonResponse) -> int:
    """Extract the authenticated owner ID from VK's small ``feed2.php`` response."""
    if response.status_code != 200:
        raise SessionDataError("VK did not return account identity data.")
    try:
        payload = response.json()
        user_id = payload["user"]["id"]
    except (KeyError, TypeError, ValueError) as exc:
        raise SessionDataError("VK returned an unsupported account identity response.") from exc
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        raise SessionDataError("VK returned an invalid account owner ID.")
    if user_id <= 0:
        raise AuthenticationError("The saved VK web session is logged out or expired.")
    return user_id
