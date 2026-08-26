from __future__ import annotations

import json
import re
from typing import Any

from vk_ai.exceptions import SessionDataError

COMMENT_WRAPPER = re.compile(r"^\s*<!--(?P<body>.*)-->\s*$", re.DOTALL)


def parse_al_response(text: str) -> Any:
    """Parse common JSON and VK ``<!>`` response envelopes."""
    stripped = text.strip()
    comment = COMMENT_WRAPPER.match(stripped)
    if comment:
        stripped = comment.group("body").strip()

    candidates = [stripped]
    if "<!>" in stripped:
        candidates.extend(part.strip() for part in stripped.split("<!>") if part.strip())

    for candidate in reversed(candidates):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    raise SessionDataError("VK returned an unsupported web response format.")
