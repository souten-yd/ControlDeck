import sys

from testharness.cli import main

try:
    sys.exit(main())
except BrokenPipeError:      # `tests catalog | head` のように読み手が先に閉じたとき、トレースバックを出さずに終える
    import os

    os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    sys.exit(0)
