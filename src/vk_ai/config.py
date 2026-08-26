from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_data_path

from vk_ai.constants import APP_NAME


@dataclass(frozen=True, slots=True)
class Settings:
    data_dir: Path

    @classmethod
    def from_environment(cls) -> Settings:
        override = os.environ.get("VK_AI_DATA_DIR")
        data_dir = Path(override).expanduser() if override else user_data_path(APP_NAME)
        return cls(data_dir=data_dir.resolve())
