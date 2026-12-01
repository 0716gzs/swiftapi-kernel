"""开发启动脚本：python start.py [--reload] [--port 8001]"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 项目包名就是本目录名，父目录才是导入根。
# 不插入这一行时，在项目根目录执行 `python start.py` 会报 No module named '__PROJECT__'
# （真实踩过：README 让用户这么启动）。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uvicorn  # noqa: E402

from __PROJECT__.conf.settings import settings  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default=settings["server"]["host"])
    parser.add_argument("--port", type=int, default=settings["server"]["port"])
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()
    uvicorn.run(
        "__PROJECT__.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
