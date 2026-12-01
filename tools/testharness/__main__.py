"""`python /path/to/tools/testharness …` で呼べるようにする入口（パッケージの置き場を import の道に足して本体へ渡す）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from testharness.cli import main  # noqa: E402

try:
    sys.exit(main())
except BrokenPipeError:      # `tests catalog | head` のように読み手が先に閉じたとき、トレースバックを出さずに終える
    import os

    os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    sys.exit(0)
