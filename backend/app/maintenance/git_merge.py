"""git の合流の設定 `./deck.sh git-setup`: 生成物のぶつかりを自動で解く merge driver を登録する。

目的と根拠: `docs/test-catalog.md`・`docs/ROUTE-MAP.md`・`docs/FEATURE-MAP.md` は生成物（`./deck.sh test-catalog`・`route-map`・
`feature-map`）なのに rebase のたびにぶつかり、2026-11-29 だけで 10 回以上、手で「main の版を取って作り直す」をした。
- `.gitattributes`（版管理される）が生成物に `merge=regen` を、追記の記録（implementation-status・ISSUES）に `merge=union` を指す。
- driver の登録（`git config merge.regen.driver`）は版管理されないので、clone・worktree ごとに 1 回この命令で登録する。
  git の config は worktree 間で共有されるため、元のリポジトリで 1 回流せば worktree でも効く。
- regen driver: まず普通の 3 方向の合流を試し、ぶつかったら自分側（rebase では main 側）の版を取る。中身が古くなるので、
  合流の後に dev-check の「生成物が古い」の検査が作り直しを促す（`./deck.sh test-catalog`・`route-map`・`feature-map`）。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]

DRIVER_NAME = "regen"
# %O 共通の祖先・%A 自分側（結果をここへ書く。rebase では main 側）・%B 相手側。
# 3 方向の合流がぶつかったら（merge-file が 0 以外）、合流の途中経過（衝突の印）を捨てて自分側へ戻し、成功として返す。
DRIVER_COMMAND = 'cp %A %A.keep && { git merge-file -q %A %O %B || cp %A.keep %A; }; rm -f %A.keep; true'
DRIVER_DESCRIPTION = "generated docs: 3-way merge, on conflict keep our side (regenerate afterwards)"


def configured(repo: Path = REPO) -> bool:
    """driver が登録済みか。"""
    result = subprocess.run(["git", "-C", str(repo), "config", "--get", f"merge.{DRIVER_NAME}.driver"],
                            capture_output=True, text=True, check=False)
    return result.returncode == 0 and result.stdout.strip() == DRIVER_COMMAND


def register(repo: Path = REPO) -> None:
    for key, value in ((f"merge.{DRIVER_NAME}.name", DRIVER_DESCRIPTION), (f"merge.{DRIVER_NAME}.driver", DRIVER_COMMAND)):
        subprocess.run(["git", "-C", str(repo), "config", key, value], check=True)


def main(argv: list[str]) -> int:
    if argv:
        print("使い方: ./deck.sh git-setup（引数なし。このリポジトリの git config に merge driver を登録する）", file=sys.stderr)
        return 2
    register()
    print(f"登録しました: merge.{DRIVER_NAME}.driver（生成物の docs のぶつかりを rebase・merge で自動で解く。"
          "解いた後は ./deck.sh test-catalog・route-map・feature-map で作り直す）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
