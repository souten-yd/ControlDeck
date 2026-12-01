"""testharness — 試験の実行の囲い・残り物の掃除・結果の台帳・失敗の成果物を、どのリポジトリの試験にも使える汎用の道具。

Python の標準ライブラリだけ（ControlDeck の app を import しない。pip 不要）。リポジトリごとの差は `testharness.toml` に書く
（試験の種類 suite の command・cwd・env・result・timeout・ports・artifacts・rerun・sweep）。設計は docs/design-test-harness.md。

  python /path/to/tools/testharness run --suite backend            # カレント以下の testharness.toml を探す
  PYTHONPATH=/path/to/tools/testharness python -m testharness report --config /repo/testharness.toml
"""
__version__ = "1.0"
