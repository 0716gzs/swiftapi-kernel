"""日志归档：按周期把 logs/ 下的日志压成 zip，存到指定目录。

关键约束：**不能 unlink 正在写的日志文件**。
`RotatingFileHandler` 持有打开的 inode，删掉路径后 handler 会继续写一个
"已删除"的文件——`tail -f logs/app.log` 永远看不到新日志（真实踩过：
服务启动即归档，之后所有日志凭空消失）。
因此对顶层 `*.log` 采用**原地截断**（保留 inode），只删除轮转出来的
`*.log.N` 备份；空文件不参与归档。

约定：
- 压缩包名 `YYYYmmddHHMMSS.zip`（本地时区，便于人工检索）；
- 只处理 `log_dir` **顶层**的 `*.log*`（不会把 archive 目录自身打进去）；
- 周期由 `log_archive_interval_days` 控制，最后归档时间记在 `log_dir/.last_archive`；
- 归档失败只记日志，不抛给调用方。
"""

from __future__ import annotations

import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from swiftapi.config.settings import Settings
from swiftapi.core.observability.logging import get_logger

_STATE_FILE = ".last_archive"
logger = get_logger("swiftapi.logs")


@dataclass(frozen=True, slots=True)
class ArchiveResult:
    path: Path
    files: tuple[str, ...]
    bytes_written: int

    @property
    def empty(self) -> bool:
        return not self.files


class LogArchiver:
    def __init__(self, settings: Settings, *, now: datetime | None = None) -> None:
        obs = settings.observability
        self.log_dir = Path(obs.log_dir)
        self.archive_dir = Path(obs.log_archive_dir)
        self.interval = timedelta(days=obs.log_archive_interval_days)
        self._now = now

    # ---------------- 判定 ----------------

    def now(self) -> datetime:
        return self._now or datetime.now().astimezone()

    def _state_file(self) -> Path:
        return self.log_dir / _STATE_FILE

    def last_archived_at(self) -> datetime | None:
        state = self._state_file()
        if not state.is_file():
            return None
        try:
            return datetime.fromisoformat(state.read_text(encoding="utf-8").strip())
        except ValueError:
            return None

    def collect(self) -> list[Path]:
        if not self.log_dir.is_dir():
            return []
        return sorted(
            path
            for path in self.log_dir.iterdir()
            if path.is_file()
            and (path.name.endswith(".log") or ".log." in path.name)
            and path.stat().st_size > 0
        )

    def is_due(self) -> bool:
        files = self.collect()
        if not files:
            return False
        last = self.last_archived_at()
        if last is None:
            return True
        return self.now() - last >= self.interval

    # ---------------- 执行 ----------------

    def archive(self) -> ArchiveResult:
        files = self.collect()
        if not files:
            return ArchiveResult(path=self.archive_dir, files=(), bytes_written=0)

        self.archive_dir.mkdir(parents=True, exist_ok=True)
        stamp = self.now().strftime("%Y%m%d%H%M%S")
        target = self.archive_dir / f"{stamp}.zip"
        suffix = 1
        while target.exists():  # 同秒并发/重跑
            target = self.archive_dir / f"{stamp}-{suffix}.zip"
            suffix += 1

        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            for path in files:
                bundle.write(path, arcname=path.name)

        for path in files:
            if ".log." in path.name:
                path.unlink(missing_ok=True)  # 轮转备份：没有 handler 持有
            else:
                path.write_bytes(b"")  # 活动日志：原地截断，保住 inode

        self._state_file().write_text(self.now().isoformat(), encoding="utf-8")
        written = target.stat().st_size
        logger.info(
            "log.archived",
            archive=str(target),
            files=len(files),
            bytes=written,
        )
        return ArchiveResult(path=target, files=tuple(p.name for p in files), bytes_written=written)

    def archive_if_due(self) -> ArchiveResult | None:
        try:
            if not self.is_due():
                return None
            return self.archive()
        except OSError as exc:  # 归档失败不能影响服务
            logger.warning("log.archive_failed", error=str(exc))
            return None


def utc_now() -> datetime:
    return datetime.now(UTC)


__all__ = ["ArchiveResult", "LogArchiver", "utc_now"]
