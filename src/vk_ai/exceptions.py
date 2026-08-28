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
    pass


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
