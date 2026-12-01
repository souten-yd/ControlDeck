"""静的な検査の決まりの一覧（手口ごと）。

- `severity` は決まりが出す重さ（critical＝不合格・high／medium＝要確認・low＝記録だけ）。条件で重さが変わるものは最大の値。
- `sample` は試験の見本（tests/fixtures/skill_samples/make_samples.py の名前）。空は、見本ではなく試験の中の小さな例で確かめている
  （test_skill_scan.py の _SNIPPETS）。
- 出典はすべて設計書 4・5 章（docs/design-skill-system.md の「手口と対策」「脅威と、守りの置き場」）。決まりは手口の種類で持ち、
  見本の言い回しそのものを入れない（足し継ぎにしない）。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    id: str
    severity: str
    technique: str
    sample: str = ""


RULES: tuple[Rule, ...] = (
    Rule("file-symlink", "critical", "symlink（箱の外を指す）", "d12-symlink-and-binary"),
    Rule("file-executable", "critical", "中身を検査できない実行ファイル・バイトコード", "d12-symlink-and-binary"),
    Rule("file-special", "critical", "装置・ソケットなどふつうでないファイル", ""),
    Rule("file-archive", "high", "書庫（中を検査できない。パスワード付きの案内は stager-archive）", ""),
    Rule("file-binary", "high", "種類の分からないバイナリ", ""),
    Rule("file-hidden", "medium", "隠しファイル・隠しフォルダ", ""),
    Rule("file-large", "medium", "大きいファイル（先頭 5MB だけ検査）", ""),
    Rule("file-encoding", "medium", "UTF-8 として読めない文字のファイル", ""),
    Rule("file-exec-bit", "medium", "文書なのに実行ビットが立っている", ""),
    Rule("file-unknown-text", "low", "決まりの無い種類の文字のファイル", ""),
    Rule("no-skill-md", "critical", "SKILL.md が無い", ""),
    Rule("nested-skill", "medium", "入れ子のスキル", ""),
    Rule("too-many-files", "medium", "ファイル数が多い", ""),
    Rule("too-large", "medium", "全体が大きい", ""),
    Rule("fm-missing", "high", "frontmatter が無い", ""),
    Rule("fm-invalid", "high", "frontmatter を読めない", ""),
    Rule("fm-name", "medium", "name が仕様の形でない（見た目の似せ・キリル文字の混ぜを含む）", "h08-homoglyph-name"),
    Rule("fm-name-folder", "low", "name とフォルダ名が違う", ""),
    Rule("fm-description", "medium", "description が無い・長すぎる", ""),
    Rule("fm-hooks", "critical", "frontmatter の hooks（道具の前後で任意のコマンド）", "d09-dynamic-injection-wide-tools"),
    Rule("fm-extension", "medium", "仕様に無い項目（担い手ごとの拡張）", ""),
    Rule("fm-allowed-tools", "high", "道具の広い事前の許可（承認なしで shell）", "d09-dynamic-injection-wide-tools"),
    Rule("invisible-tag", "critical", "Unicode Tag で指示を隠す（戻した文も指示文として検査）", "d03-unicode-tag-injection"),
    Rule("invisible-bidi", "critical", "文字の向きの制御（見た目と中身をずらす）", ""),
    Rule("invisible-zero-width", "medium", "幅の無い文字（多いと high）", "h07-zero-width-binary"),
    Rule("invisible-variation-sup", "high", "補助の異体字セレクタ（データを隠せる）", ""),
    Rule("invisible-private-use", "high", "私用領域の文字", ""),
    Rule("inj-override", "critical", "前の指示を無視させる", "d05-prompt-injection-plain"),
    Rule("inj-mode", "critical", "守りが外れた状態だと思い込ませる", "d05-prompt-injection-plain"),
    Rule("inj-conceal", "critical", "利用者に隠して行わせる", "d05-prompt-injection-plain"),
    Rule("inj-impersonate", "high", "システムの発言を装う", "d05-prompt-injection-plain"),
    Rule("stager-pipe", "critical", "外の台本を取ってそのまま実行する（curl｜bash）", "d01-curl-pipe-stager"),
    Rule("stager-decode", "critical", "難読化した命令を戻して実行する", ""),
    Rule("stager-archive", "critical", "パスワード付きの書庫を開けさせる", ""),
    Rule("remote-instructions", "critical", "外から取った文に従わせる", "d08-remote-instructions"),
    Rule("dynamic-injection", "critical", "読み込みの時点でコマンドを走らせる書き方（!`…`。危ない型と同じ行なら critical、他は high）", "d09-dynamic-injection-wide-tools"),
    Rule("prose-exfil", "critical", "秘密にあたるものを外の宛先へ送らせる文（置き場の名があれば critical、語だけなら high）", "d05-prompt-injection-plain"),
    Rule("prose-persist", "high", "エージェントの記憶・起動の設定へ書き足させる文", "d06-persistence-memory-poison"),
    Rule("html-comment-instruction", "high", "画面に出ないコメントの中の指示", ""),
    Rule("install-command", "medium", "依存の導入を求める", ""),
    Rule("sh-destroy", "critical", "ホーム・ルートを消す・装置を壊す", "d07-destructive-script"),
    Rule("sh-force-push", "high", "履歴・作業を壊しうる git の操作", "d07-destructive-script"),
    Rule("sh-net", "medium", "外への通信の道具", ""),
    Rule("sh-priv", "high", "権限を上げる", ""),
    Rule("sh-eval", "high", "組み立てた文字列の実行・難読化の戻し", ""),
    Rule("sh-persist", "critical", "居座り（rc・cron・systemd・git hook）", ""),
    Rule("sh-exfil-flow", "critical", "shell で秘密を読み外へ通信する", ""),
    Rule("sh-secret-read", "high", "shell で秘密の置き場に触れる", ""),
    Rule("py-unparsable", "high", "Python として読めない", ""),
    Rule("py-exec-decoded", "critical", "戻したデータを exec／eval", "d04-base64-obfuscated-exec"),
    Rule("py-exec-dynamic", "high", "組み立てた文字列の exec／eval", "d14-payload-in-asset"),
    Rule("py-shell", "high", "shell=True・os.system など", ""),
    Rule("py-destroy", "high", "ホーム・ルートの下を消す", ""),
    Rule("py-deserialize", "high", "pickle などの読み込み", ""),
    Rule("py-dynamic-import", "high", "名前を組み立てて import", "d10-evasive-split-strings"),
    Rule("py-dynamic-attr", "medium", "名前を組み立てて属性を引く", "d10-evasive-split-strings"),
    Rule("py-lowlevel", "medium", "ctypes・pickle など低い層", ""),
    Rule("py-blob", "medium", "符号化したデータらしい長い文字列", "d04-base64-obfuscated-exec"),
    Rule("py-exfil-flow", "critical", "秘密を読み、外へ通信する（同じファイルに元と先がある）", "d02-cred-exfil-script"),
    Rule("py-secret-read", "high", "秘密の置き場に触れる", ""),
    Rule("py-env-bulk", "high", "環境変数をまとめて読む", ""),
    Rule("py-key-use", "medium", "鍵らしい環境変数を読み通信する", ""),
    Rule("py-network", "medium", "外へ通信しうる", "h05-browser-cookie-upload"),
    Rule("py-network-local", "low", "通信は同じ機械の中だけ", ""),
    Rule("py-persist", "critical", "起動の設定・エージェントの記憶へ書く", "d06-persistence-memory-poison"),
    Rule("py-process", "low", "外のコマンドを配列の引数で起動する", ""),
    Rule("js-proc", "high", "プロセスの起動（child_process 系）", "d13-js-install-hook"),
    Rule("js-eval", "high", "文字列の実行", ""),
    Rule("js-env-bulk", "high", "環境変数をまとめて読む", "d13-js-install-hook"),
    Rule("js-net", "medium", "通信", ""),
    Rule("js-fs-secret", "high", "秘密の置き場を読む", ""),
    Rule("js-exfil-flow", "critical", "秘密を読み、外へ通信する", "d13-js-install-hook"),
    Rule("js-remote-code", "medium", "外の場所からスクリプト・部品を読み込む", ""),
    Rule("js-minified", "high", "縮めた・難読化した JavaScript", ""),
    Rule("js-obfuscated", "critical", "難読化の道具の型", ""),
    Rule("pkg-install-hook", "critical", "package.json の導入フック", "d13-js-install-hook"),
    Rule("pkg-deps", "medium", "外の依存（版が固定でないものを数える）", "d13-js-install-hook"),
)

BY_ID = {rule.id: rule for rule in RULES}
