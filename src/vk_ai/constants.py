from typing import Final

APP_NAME: Final = "vk-ai-cli-mcp"
PROFILE_SCHEMA_VERSION: Final = 2
COOKIE_SCHEMA_VERSION: Final = 1
SESSION_SCHEMA_VERSION: Final = 1
ALLOWED_VK_HOSTS: Final[frozenset[str]] = frozenset(
    {
        "vk.ru",
        "www.vk.ru",
        "api.vk.ru",
        "login.vk.ru",
        "vk.com",
        "www.vk.com",
        "m.vk.ru",
        "m.vk.com",
    }
)
