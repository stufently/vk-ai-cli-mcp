from __future__ import annotations

import stat
from pathlib import Path

from vk_ai.diagnostics import build_doctor_report


def test_doctor_report_contains_no_data_directory_path(tmp_path: Path) -> None:
    tmp_path.chmod(0o700)

    report = build_doctor_report(
        tmp_path,
        profile_count=2,
        proxy_configured=True,
        proxy_auth_configured=True,
    )

    assert report["profile_count"] == 2
    assert report["vk_api_version"] != "missing"
    assert "data_dir" not in report
    assert str(tmp_path) not in str(report)
    assert report["proxy_configured"] is True
    assert report["proxy_auth_configured"] is True
    if report["platform"] != "Windows":
        assert report["data_dir_mode"] == "0700"
        assert report["data_dir_permissions_secure"] is True
        assert stat.S_IMODE(tmp_path.stat().st_mode) == 0o700
