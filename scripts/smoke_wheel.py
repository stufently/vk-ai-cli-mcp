from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from vk_ai.version import __version__


def run(*args: str, env: dict[str, str] | None = None) -> str:
    completed = subprocess.run(
        args,
        check=True,
        text=True,
        capture_output=True,
        env=env,
    )
    return completed.stdout.strip()


def main() -> None:
    wheels = list(Path("dist").glob(f"vk_ai_cli_mcp-{__version__}-*.whl"))
    if len(wheels) != 1:
        raise RuntimeError(f"Expected one {__version__} wheel, found {len(wheels)}.")
    uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError("uv is required for the wheel smoke test.")

    with tempfile.TemporaryDirectory(prefix="vk-ai-wheel-smoke-") as temporary:
        root = Path(temporary)
        environment = root / "venv"
        run(uv, "venv", str(environment), "--python", sys.executable)
        python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        run(uv, "pip", "install", "--python", str(python), str(wheels[0].resolve()))

        process_environment = os.environ.copy()
        process_environment["VK_AI_DATA_DIR"] = str(root / "data")
        assert run(str(python), "-m", "vk_ai", "--version", env=process_environment) == __version__
        report = json.loads(
            run(str(python), "-m", "vk_ai", "doctor", "--json", env=process_environment)
        )
        assert report["app_version"] == __version__
        run(
            str(python),
            "-m",
            "vk_ai",
            "profile",
            "create",
            "smoke",
            env=process_environment,
        )
        status = json.loads(
            run(
                str(python),
                "-m",
                "vk_ai",
                "auth",
                "status",
                "smoke",
                "--json",
                env=process_environment,
            )
        )
        assert status["state"] == "logged_out"


if __name__ == "__main__":
    main()
