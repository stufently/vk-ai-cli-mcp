from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from vk_ai.version import __version__


def run(*args: str, env: dict[str, str] | None = None, cwd: Path | None = None) -> str:
    completed = subprocess.run(args, check=False, text=True, capture_output=True, env=env, cwd=cwd)
    if completed.returncode != 0:
        sys.stderr.write(completed.stdout + completed.stderr)
        raise subprocess.CalledProcessError(completed.returncode, args)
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

        # Run outside the checkout and without inherited VK_AI_* so a developer's .env or
        # proxy cannot leak into, or mask a failure of, the installed wheel.
        process_environment = {
            key: value for key, value in os.environ.items() if not key.startswith("VK_AI_")
        }
        process_environment["VK_AI_DATA_DIR"] = str(root / "data")

        def vk_ai(*args: str) -> str:
            return run(str(python), "-m", "vk_ai", *args, env=process_environment, cwd=root)

        assert vk_ai("--version") == __version__
        report = json.loads(vk_ai("doctor", "--json"))
        assert report["app_version"] == __version__
        vk_ai("profile", "create", "smoke")
        status = json.loads(vk_ai("auth", "status", "smoke", "--json"))
        assert status["state"] == "logged_out"
        # `mcp serve` imports the server lazily, so a broken MCP dependency would pass above.
        run(
            str(python),
            "-c",
            "from vk_ai.mcp_server import build_server; build_server()",
            env=process_environment,
            cwd=root,
        )


if __name__ == "__main__":
    main()
