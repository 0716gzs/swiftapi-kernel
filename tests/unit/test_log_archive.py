"""日志归档：周期判定、zip 内容、原文件清理、状态记录。"""

from __future__ import annotations

import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from swiftapi.config.settings import Settings
from swiftapi.core.observability.archive import LogArchiver


def _settings(tmp_path: Path, *, days: int = 7) -> Settings:
    return Settings(
        app={"env": "test"},
        observability={
            "log_dir": str(tmp_path / "logs"),
            "log_archive_dir": str(tmp_path / "archive"),
            "log_archive_interval_days": days,
            "log_archive_enabled": True,
        },
        docs={"enabled": False},
    )


def _seed(tmp_path: Path, count: int = 2) -> list[Path]:
    logs = tmp_path / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    files = []
    for index in range(count):
        path = logs / f"app.log.{index}" if index else logs / "app.log"
        path.write_text('{"event":"x"}\n', encoding="utf-8")
        files.append(path)
    return files


def test_archive_creates_zip_and_truncates_active_logs(tmp_path: Path) -> None:
    files = _seed(tmp_path)
    archiver = LogArchiver(_settings(tmp_path))
    assert archiver.is_due() is True

    result = archiver.archive()

    assert result.empty is False
    assert result.path.suffix == ".zip"
    assert result.path.parent == tmp_path / "archive"
    assert result.path.stem.isdigit() and len(result.path.stem) == 14, "应为 YYYYmmddHHMMSS"
    with zipfile.ZipFile(result.path) as bundle:
        assert set(bundle.namelist()) == {path.name for path in files}
    # 活动日志原地截断（handler 还持有 inode，删了会导致日志"消失"）
    assert files[0].exists() and files[0].read_text(encoding="utf-8") == ""
    # 轮转备份没有 handler 持有，直接删除
    assert not files[1].exists()
    assert (tmp_path / "logs" / ".last_archive").exists()


def test_is_due_respects_interval(tmp_path: Path) -> None:
    _seed(tmp_path)
    archiver = LogArchiver(_settings(tmp_path, days=7))
    archiver.archive()

    again = LogArchiver(_settings(tmp_path, days=7))
    assert again.is_due() is False, "刚归档过不应再触发"

    later = LogArchiver(_settings(tmp_path, days=7), now=datetime.now().astimezone() + timedelta(days=8))
    _seed(tmp_path, count=1)
    assert later.is_due() is True


def test_empty_dir_is_not_due_and_returns_empty(tmp_path: Path) -> None:
    (tmp_path / "logs").mkdir()
    archiver = LogArchiver(_settings(tmp_path))
    assert archiver.is_due() is False
    result = archiver.archive()
    assert result.empty is True
    assert list((tmp_path / "archive").glob("*.zip")) == []


def test_archive_skips_nested_archive_dir(tmp_path: Path) -> None:
    _seed(tmp_path, count=1)
    nested = tmp_path / "logs" / "archive"
    nested.mkdir()
    (nested / "old.zip").write_bytes(b"x")

    archiver = LogArchiver(_settings(tmp_path))
    result = archiver.archive()
    assert result.files == ("app.log",), "只归档顶层 *.log*"
    assert (nested / "old.zip").exists()
