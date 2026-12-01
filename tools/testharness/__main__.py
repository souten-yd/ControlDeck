"""`python /path/to/tools/testharness …` で呼べるようにする入口（パッケージの置き場を import の道に足して本体へ渡す）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from testharness.cli import main  # noqa: E402

sys.exit(main())
