from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class AuthState(StrEnum):
    AUTHENTICATED = "authenticated"
    LOGGED_OUT = "logged_out"
    CHALLENGE_REQUIRED = "challenge_required"
    RATE_LIMITED = "rate_limited"
    BLOCKED = "blocked"
    UNKNOWN = "unknown"


class AuthStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: str
    state: AuthState
    detail: str | None = None
