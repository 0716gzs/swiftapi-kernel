"""`python -m swiftapi` 入口：不依赖 PATH 的兜底命令行。

`pip install` 只会把 `swiftapi` 脚本写进"当前环境 / 用户"的 bin 目录
（`~/.local/bin`、`~/Library/Python/3.12/bin`、`.venv/bin` …），而这个目录不一定在
`PATH` 上；此时 `swiftapi` 会 `command not found`，但解释器本身是知道的。
所以提供 `python -m swiftapi <命令>`：只要包装上了，这条路径就一定能用。
"""

from __future__ import annotations

from swiftapi.cli.main import main

if __name__ == "__main__":
    main()
