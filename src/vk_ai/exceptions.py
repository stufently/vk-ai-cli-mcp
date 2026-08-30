class VKAIError(Exception):
    """Base class for safe, user-facing failures."""


class ConfigurationError(VKAIError):
    pass


class InvalidProfileNameError(VKAIError):
    pass


class ProfileExistsError(VKAIError):
    pass


class ProfileNotFoundError(VKAIError):
    pass


class ProfileLockedError(VKAIError):
    pass


class AuthenticationError(VKAIError):
    pass


class InvalidCredentialsError(AuthenticationError):
    pass


class HumanActionRequiredError(AuthenticationError):
    """VK asked for a verification only the account owner can complete."""

    def __init__(self, message: str | None = None, *, url: str | None = None) -> None:
        super().__init__(message or "VK requires an interactive verification.")
        self.url = url


class ChallengeRequiredError(HumanActionRequiredError):
    """A verification is outstanding; retrying before its backoff expires makes things worse."""


class ReauthRequiredError(AuthenticationError):
    """The session cannot be renewed automatically and needs a fresh QR approval."""


class SessionUnavailableError(VKAIError):
    """The session could not be checked right now; retrying later is the correct answer."""


class AccountRestrictedError(AuthenticationError):
    pass


class RateLimitedError(AuthenticationError):
    pass


class UnsafeRedirectError(VKAIError):
    pass


class SessionDataError(VKAIError):
    pass


class IdentityMismatchError(VKAIError):
    pass


class ActionNotAvailableError(VKAIError):
    pass


class OutcomeUnknownError(VKAIError):
    pass
