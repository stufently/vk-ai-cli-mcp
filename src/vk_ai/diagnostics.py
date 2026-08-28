from __future__ import annotations

import os
import platform
import stat
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from vk_ai.version import __version__


def dependency_version(distribution: str) -> str:
    try:
        return version(distribution)
    except PackageNotFoundError:
        return "missing"


def build_doctor_report(
    data_dir: Path,
    *,
    profile_count: int,
    proxy_configured: bool = False,
    proxy_auth_configured: bool = False,
) -> dict[str, Any]:
    mode = stat.S_IMODE(data_dir.stat().st_mode)
    windows = platform.system() == "Windows"
    return {
        "app_version": __version__,
        "python_version": platform.python_version(),
        "platform": platform.system() or "unknown",
        "data_dir_source": "environment" if os.environ.get("VK_AI_DATA_DIR") else "default",
        "data_dir_mode": None if windows else f"{mode:04o}",
        "data_dir_permissions_secure": None if windows else mode == 0o700,
        "vk_api_version": dependency_version("vk-api"),
        "profile_count": profile_count,
        "proxy_configured": proxy_configured,
        "proxy_auth_configured": proxy_auth_configured,
    }
