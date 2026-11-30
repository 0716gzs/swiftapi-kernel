"""开发启动脚本：python start.py [--reload] [--port 8001]"""

from __future__ import annotations

import argparse

import uvicorn

from __PROJECT__.conf.settings import settings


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
