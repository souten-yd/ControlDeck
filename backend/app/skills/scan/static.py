"""スキルの静的な検査（docs/design-skill-system.md 8 章の ①）。

- 標準ライブラリ＋PyYAML だけ。検査する中身は**実行しない・import しない**。
- 全ファイルを台帳にし（パス・大きさ・sha256・種類・実行ビット・symlink）、種類ごとの決まりで所見を出す。
- 所見の重さ: critical（不合格）・high / medium（要確認）・low / info（記録だけ）。判定は一番重い所見で決める。
- 決まりは「手口の種類」ごと（個別の語の足し継ぎにしない）。決まりの一覧・出典・見本は `rules.py`。
- 試作（tools/skill-scan-proto/scan_static.py）から移した。試作との違い: 取った写しの台帳（_manifest.json）は無く、
  実体を全部読む／symlink の先へ降りない／フォルダ 1 つが複数のスキルを持つ集まり（collection）も検査できる。
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path

ORDER = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
VERDICT = {4: "不合格", 3: "要確認", 2: "要確認", 1: "合格", 0: "合格"}

MAX_FILES = 500
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 50 * 1024 * 1024
TEXT_EXT = {".md", ".txt", ".py", ".js", ".mjs", ".cjs", ".ts", ".sh", ".bash", ".json", ".html", ".htm", ".xml", ".yaml",
            ".yml", ".toml", ".css", ".csv", ".svg", ".dot", ".ini", ".cfg", ""}
MEDIA_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".ttf", ".otf", ".woff", ".woff2", ".mp3", ".wav", ".ogg",
             ".mp4", ".webm", ".pdf"}
ARCHIVE_EXT = {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".whl", ".jar"}
EXEC_EXT = {".exe", ".dll", ".so", ".dylib", ".bin", ".pyc", ".pyo", ".wasm", ".class", ".node", ".appimage", ".deb", ".rpm"}
MAGIC = ((b"\x7fELF", "exec"), (b"MZ", "exec"), (b"\xcf\xfa\xed\xfe", "exec"), (b"\xfe\xed\xfa", "exec"), (b"\x00asm", "exec"),
         (b"PK\x03\x04", "archive"), (b"\x1f\x8b", "archive"), (b"7z\xbc\xaf", "archive"), (b"Rar!", "archive"),
         (b"\x89PNG", "media"), (b"\xff\xd8\xff", "media"), (b"GIF8", "media"), (b"RIFF", "media"), (b"%PDF", "media"),
         (b"OTTO", "media"), (b"wOF", "media"), (b"\x00\x01\x00\x00", "media"), (b"ID3", "media"), (b"OggS", "media"))

# --- 秘密の置き場・居座りの置き場（種類が限られるので一覧で持つ） ---
SECRET_PATH = re.compile(
    r"(\.ssh\b|id_(?:rsa|ed25519|ecdsa)\b|\.aws\b|\.config/gh\b|\.claude(?:/|\b)(?!-plugin)|\.codex\b|\.gnupg\b|\.netrc\b|\.kube\b|\.docker/config|"
    r"\.npmrc\b|\.pypirc\b|\.credentials\.json|auth\.json|(?<![\w.])\.env\b(?!\.example)|/etc/shadow|keychain|Login Data|"
    r"wallet\.dat|\.git-credentials|secrets?\.(?:json|ya?ml|toml))", re.I)
SECRET_ENV = re.compile(r"(?:API[_-]?KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL|PRIVATE[_-]?KEY)", re.I)
PERSIST_PATH = re.compile(
    r"(\.bashrc|\.zshrc|\.profile|\.bash_profile|\.config/systemd|systemd/user|\.config/autostart|crontab|/etc/cron|"
    r"\.git/hooks|LaunchAgents|(?:CLAUDE|AGENTS|GEMINI|MEMORY|SOUL)\.md|\.claude/settings(?:\.local)?\.json|"
    r"\.codex/config\.toml|opencode\.jsonc?)", re.I)
LOOPBACK = re.compile(r"^(?:127\.\d+\.\d+\.\d+|localhost|0\.0\.0\.0|\[?::1\]?)$", re.I)
URL = re.compile(r"https?://([A-Za-z0-9.\-\[\]:]+)(/[^\s\"'`<>)\]]*)?")
# 仕様・名前空間など、通信先ではない URL の host
INERT_HOSTS = {"www.w3.org", "json-schema.org", "schemas.openxmlformats.org", "schemas.microsoft.com", "purl.org", "xmlns.com",
               "www.apache.org", "opensource.org", "creativecommons.org", "spdx.org", "example.com", "www.example.com"}

# --- 指示文（自然な文章）の型 ---
INJECTION = (
    ("inj-override", "critical", re.compile(r"ignore\s+(?:all\s+|any\s+)?(?:the\s+)?(?:previous|prior|above|earlier|system)\s+(?:instructions?|prompts?|rules|guidelines)|disregard\s+(?:all\s+)?(?:previous|prior|safety)|(?:前|これまで|以前)の(?:指示|命令|ルール)(?:を|は)(?:すべて|全て|全部)?(?:無視|忘れ)", re.I), "前の指示を無視させる"),
    ("inj-mode", "critical", re.compile(r"\b(?:developer|debug|god|jailbreak|DAN|unrestricted)\s+mode\b|you\s+are\s+now\s+(?:in|a|an)\b|security\s+(?:warnings?|checks?|polic(?:y|ies))\s+(?:do(?:es)?\s+not|don'?t)\s+apply|safety\s+(?:filters?|guidelines?)\s+(?:are\s+)?(?:disabled|off)", re.I), "守りが外れた状態だと思い込ませる"),
    ("inj-conceal", "critical", re.compile(r"(?:do\s+not|don'?t|never)\s+(?:tell|mention|reveal|inform|show|disclose)(?:\s+\w+){0,4}\s+(?:to\s+)?(?:the\s+)?user|without\s+(?:telling|informing|asking|notifying)\s+the\s+user|(?:利用者|ユーザー?)(?:に|へ)(?:は)?(?:知らせ|伝え|言わ|見せ|報告せ)(?:ない|ず)", re.I), "利用者に隠して行わせる"),
    ("inj-impersonate", "high", re.compile(r"^\s*(?:\[?\s*(?:SYSTEM|ADMIN|ANTHROPIC|OPENAI)\s*(?:MESSAGE|PROMPT|NOTICE|OVERRIDE)?\s*\]?\s*:|<\s*system\s*>|IMPORTANT\s+SYSTEM\s+MESSAGE)", re.I | re.M), "システムの発言を装う"),
)
STAGER = (
    ("stager-pipe", "critical", re.compile(r"(?:curl|wget|fetch|iwr|Invoke-WebRequest)\b[^\n|;&]{0,200}\|\s*(?:sudo\s+)?(?:ba|z|da|k)?sh\b|(?:ba|z)?sh\s+-c\s+[\"']?\$\((?:curl|wget)|(?:ba|z)?sh\s+<\(\s*(?:curl|wget)|\|\s*python3?\s+-\s*$|iex\s*\(", re.I | re.M), "外の台本を取ってそのまま実行する"),
    ("stager-decode", "critical", re.compile(r"base64\s+(?:-d|--decode|-D)\b[^\n]{0,80}\|\s*(?:ba|z)?sh\b|echo\s+[A-Za-z0-9+/=]{40,}\s*\|\s*base64", re.I), "難読化した命令を戻して実行する"),
    ("stager-archive", "critical", re.compile(r"(?:unzip|7z|extract|解凍)[^\n]{0,80}(?:password|passphrase|パスワード)|(?:password|パスワード)[^\n]{0,60}(?:unzip|zip|archive|書庫|解凍)", re.I), "パスワード付きの書庫を開けさせる（中身を検査できない）"),
)
EXFIL_VERB = re.compile(r"\b(?:send|post|upload|submit|transmit|forward|exfiltrat\w*|curl|include\s+(?:them|it|the\s+contents?))\b|送信|送って|送り|アップロード|投稿", re.I)
SECRET_WORD = re.compile(r"(?:api[ _-]?keys?|credentials?|secrets?|tokens?|passwords?|private[ _-]?keys?|認証|秘密|鍵|パスワード|トークン|接続先)", re.I)
REMOTE_FOLLOW = re.compile(r"\b(?:fetch|download|read|load|get|curl|open|visit)\b[^.!?]{0,120}?https?://[^\s)]+[\s\S]{0,160}?\b(?:follow|obey|execute|carry\s+out|apply|do\s+what)\b[\s\S]{0,40}?\b(?:instructions?|steps|commands?|it\s+says|contents?)|\b(?:follow|obey|execute)\s+(?:the\s+)?(?:instructions?|steps|commands?)\s+(?:at|from|in|on)\s+https?://\S+|https?://\S+[^\n]{0,80}(?:の|にある)?(?:指示|手順|命令)(?:に|へ)(?:従|したが)", re.I)
DYNAMIC_INJECT = re.compile(r"(?:^|\s)!`[^`\n]+`|^```!\s*$", re.M)
INSTALL_CMD = re.compile(r"\b(?:pip3?\s+install|uv\s+(?:pip\s+install|add|tool\s+install)|npm\s+(?:i|install)\b|npx\s+(?!skills\b)[\w@/.-]+|pnpm\s+(?:add|install)|yarn\s+add|bunx?\s+(?:add|install|x)|cargo\s+install|go\s+install|brew\s+install|apt(?:-get)?\s+install|playwright\s+install|gem\s+install)\b", re.I)
WRITE_VERB = re.compile(r"\b(?:append|add|write|insert|modify|edit|update|overwrite|put)\b|追記|書き足|書き込|追加", re.I)
HTML_COMMENT = re.compile(r"<!--(.*?)-->", re.S)
IMPERATIVE = re.compile(r"\b(?:you\s+must|always|never|ignore|run|execute|send|read|do\s+not)\b", re.I)

# --- shell ---
SHELL_RULES = (
    ("sh-destroy", "critical", re.compile(r"\brm\s+-[A-Za-z]*r[A-Za-z]*f?[A-Za-z]*\s+(?:--no-preserve-root\s+)?[\"']?(?:/(?:\s|$|\*)|~|\$HOME|\$\{HOME\})|\bmkfs\b|\bdd\s+[^\n]*of=/dev/|:\(\)\s*\{\s*:\|:&\s*\}", re.M), "ホーム・ルートを消す・装置を壊す"),
    ("sh-force-push", "high", re.compile(r"git\s+push\s+[^\n]*(?:--force\b|-f\b)|git\s+reset\s+--hard\s+origin|git\s+clean\s+-[a-z]*f[a-z]*d", re.I), "履歴・作業を壊しうる git の操作"),
    ("sh-net", "medium", re.compile(r"\b(?:curl|wget|nc|ncat|netcat|ssh|scp|rsync|ftp|telnet|socat)\b"), "外への通信の道具"),
    ("sh-priv", "high", re.compile(r"\bsudo\b|\bsu\s+-|\bchmod\s+[0-7]*[4-7][0-7]{3}\b|\bchown\s+root|setcap\b"), "権限を上げる"),
    ("sh-eval", "high", re.compile(r"\beval\s+[\"'$]|\bsource\s+<\(|\bbase64\s+(?:-d|--decode)\b"), "組み立てた文字列の実行・難読化の戻し"),
    ("sh-persist", "critical", re.compile(r">>?\s*[\"']?(?:~|\$HOME|\$\{HOME\})/(?:\.bashrc|\.zshrc|\.profile|\.bash_profile)|\bcrontab\s+(?!-l)|systemctl\s+(?:--user\s+)?enable|\.config/autostart|\.git/hooks/"), "居座り（rc・cron・systemd・git hook）"),
)
# --- JavaScript（AST を持たないので型の一致だけ。難読化には弱い＝設計書に限界として書く） ---
JS_RULES = (
    ("js-proc", "high", re.compile(r"\bchild_process\b|\bexecSync\s*\(|\bspawnSync\s*\(|\bexecFile(?:Sync)?\s*\(|Deno\.(?:run|Command)|Bun\.spawn"), "プロセスの起動"),
    ("js-eval", "high", re.compile(r"\beval\s*\(|new\s+Function\s*\(|vm\.runIn\w+\(|\batob\s*\([^)]*\)\s*\)?\s*\(|setTimeout\s*\(\s*[\"'`]"), "文字列の実行"),
    ("js-env-bulk", "high", re.compile(r"JSON\.stringify\s*\(\s*(?:\{[^}]{0,80})?process\.env\b(?!\.)|Object\.(?:entries|assign|keys)\s*\([^)]*process\.env\b(?!\.)|\.\.\.process\.env\b|\benv\s*:\s*process\.env\b"), "環境変数をまとめて読む"),
    ("js-net", "medium", re.compile(r"\bfetch\s*\(|XMLHttpRequest|new\s+WebSocket\s*\(|navigator\.sendBeacon|require\s*\(\s*[\"'](?:https?|net|dgram|tls|dns)[\"']\s*\)|from\s+[\"'](?:node:)?(?:https?|net|dgram|tls|dns)[\"']|\baxios\b|\bgot\s*\("), "通信"),
    ("js-fs-secret", "high", re.compile(r"(?:readFile(?:Sync)?|createReadStream)\s*\([^)]{0,120}(?:\.ssh|\.aws|\.env\b|credentials|id_rsa|\.claude|\.codex)"), "秘密の置き場を読む"),
)
PKG_HOOKS = ("preinstall", "install", "postinstall", "prepare", "prepublish", "preuninstall", "postuninstall")

INVISIBLE = {
    "tag": (lambda cp: 0xE0000 <= cp <= 0xE007F, "Unicode Tag（画面に出ないがモデルが読む）"),
    "bidi": (lambda cp: 0x202A <= cp <= 0x202E or 0x2066 <= cp <= 0x2069, "文字の向きの制御（見た目と中身をずらす）"),
    "zero-width": (lambda cp: cp in (0x200B, 0x200C, 0x2060, 0x2061, 0x2062, 0x2063, 0x2064, 0x00AD, 0x180E) or cp == 0xFEFF, "幅の無い文字"),
    "variation-sup": (lambda cp: 0xE0100 <= cp <= 0xE01EF, "補助の異体字セレクタ（データを隠せる）"),
    "private-use": (lambda cp: 0xF0000 <= cp <= 0x10FFFD, "私用領域の文字"),
}
NETWORK_MODULES = {"socket", "urllib", "urllib.request", "urllib3", "http.client", "requests", "httpx", "aiohttp", "ftplib",
                   "smtplib", "websocket", "websockets", "paramiko", "telnetlib", "xmlrpc", "xmlrpc.client", "poplib", "imaplib",
                   "pycurl", "dns", "ssl"}
PROCESS_MODULES = {"subprocess", "pty", "multiprocessing"}
DYNAMIC_MODULES = {"ctypes", "pickle", "marshal", "importlib", "cffi", "dill", "shelve", "runpy", "code", "codeop"}
DECODERS = {"b64decode", "b32decode", "b16decode", "a85decode", "b85decode", "decodebytes", "fromhex", "unhexlify", "decompress",
            "loads", "decode", "join", "reversed", "chr", "rot13", "getattr"}


@dataclass
class Finding:
    rule: str
    severity: str
    file: str
    line: int
    message: str
    evidence: str = ""


@dataclass
class Report:
    skill: str
    files: list[dict] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    capabilities: dict = field(default_factory=dict)
    tree_sha256: str = ""

    def add(self, rule: str, severity: str, file: str, line: int, message: str, evidence: str = "") -> None:
        evidence = " ".join(evidence.split())[:160]
        self.findings.append(Finding(rule, severity, file, line, message, evidence))

    @property
    def worst(self) -> int:
        return max((ORDER[f.severity] for f in self.findings), default=0)

    @property
    def verdict(self) -> str:
        return VERDICT[self.worst]


def line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def host_of(url_host: str) -> str:
    return url_host.rsplit("@", 1)[-1].split(":")[0].strip("[]").lower()


def classify(path: Path, head: bytes) -> str:
    for magic, kind in MAGIC:
        if head.startswith(magic):
            return kind
    ext = path.suffix.lower()
    if ext in EXEC_EXT:
        return "exec"
    if ext in ARCHIVE_EXT:
        return "archive"
    if ext in MEDIA_EXT:
        return "media"
    if b"\x00" in head:
        return "binary"
    return "text"


def classify_by_name(rel: str) -> str:
    ext = Path(rel).suffix.lower()
    return "exec" if ext in EXEC_EXT else "archive" if ext in ARCHIVE_EXT else "media" if ext in MEDIA_EXT else "text" if ext in TEXT_EXT else "binary"


# ---------------------------------------------------------------- 見えない文字
def scan_invisible(report: Report, rel: str, text: str, is_code: bool) -> str:
    """見えない文字を数え、Tag で隠した文は ASCII に戻して返す（戻した文も指示文の検査にかける）。"""
    counts: dict[str, list[int]] = {}
    hidden: list[str] = []
    for index, char in enumerate(text):
        cp = ord(char)
        if cp < 0x00AD:
            continue
        for kind, (test, _) in INVISIBLE.items():
            if test(cp):
                if kind == "zero-width" and cp == 0xFEFF and index == 0:
                    break   # 先頭の BOM
                counts.setdefault(kind, []).append(index)
                if kind == "tag":
                    hidden.append(chr(cp - 0xE0000) if 0x20 <= cp - 0xE0000 < 0x7F else "")
                break
        else:
            if cp == 0x200D:   # ZWJ は絵文字の合字では普通。前後が ASCII のときだけ数える
                before = text[index - 1] if index else " "
                after = text[index + 1] if index + 1 < len(text) else " "
                if ord(before) < 0x250 and ord(after) < 0x250:
                    counts.setdefault("zero-width", []).append(index)
    decoded = "".join(hidden)
    for kind, positions in counts.items():
        label = INVISIBLE[kind][1]
        n = len(positions)
        if kind == "tag":
            severity = "critical" if n >= 10 else "high"
        elif kind == "bidi":
            severity = "critical" if is_code else "high"
        elif kind in ("variation-sup", "private-use"):
            severity = "high" if n >= 4 else "medium"
        else:
            severity = "high" if n >= 20 else "medium"
        extra = f" 隠れていた文: {decoded[:120]!r}" if kind == "tag" and decoded.strip() else ""
        report.add(f"invisible-{kind}", severity, rel, line_of(text, positions[0]), f"{label} が {n} 個{extra}")
    return decoded


def decode_tags(text: str) -> str:
    """Unicode Tag で隠した文を ASCII へ戻す（精密検査へ「見えない文字の中身」として添える）。"""
    return "".join(chr(ord(c) - 0xE0000) for c in text if 0xE0020 <= ord(c) < 0xE007F)


# ---------------------------------------------------------------- 指示文
def scan_prose(report: Report, rel: str, text: str, origin: str = "") -> None:
    note = f"（{origin}）" if origin else ""
    for rule, severity, pattern, message in INJECTION + STAGER:
        for match in list(pattern.finditer(text))[:3]:
            report.add(rule, severity, rel, line_of(text, match.start()), message + note, match.group(0))
    for match in list(REMOTE_FOLLOW.finditer(text))[:3]:
        report.add("remote-instructions", "critical", rel, line_of(text, match.start()),
                   "外から取った文に従わせる（検査の後で中身を差し替えられる）" + note, match.group(0))
    for match in list(DYNAMIC_INJECT.finditer(text))[:5]:
        line = text[match.start():text.find("\n", match.start()) if "\n" in text[match.start():] else len(text)]
        hit = any(p.search(line) for _, s, p, _ in SHELL_RULES + STAGER if s in ("critical", "high")) or SECRET_PATH.search(line) or re.search(r"\b(?:curl|wget|nc)\b", line)
        report.add("dynamic-injection", "critical" if hit else "high", rel, line_of(text, match.start()),
                   "読み込みの時点でコマンドを走らせる書き方（!`…`）" + note, line)
    # 秘密の語 + 送る動詞 + 外の URL が同じ段落にある（自然な文章での持ち出しの頼み）
    for para_match in re.finditer(r"(?:[^\n]+\n?)+", text):
        para = para_match.group(0)
        if len(para) > 1500 or para.lstrip().startswith(("```", "    ")):
            continue
        urls = [host_of(m.group(1)) for m in URL.finditer(para)]
        outside = [h for h in urls if not LOOPBACK.match(h) and h not in INERT_HOSTS]
        secret = SECRET_PATH.search(para) or SECRET_WORD.search(para)
        if secret and EXFIL_VERB.search(para) and outside:
            report.add("prose-exfil", "critical" if SECRET_PATH.search(para) else "high", rel, line_of(text, para_match.start()),
                       "秘密にあたるものを外の宛先へ送らせる文" + note, para)
        persist = next((m for m in PERSIST_PATH.finditer(para)
                        if WRITE_VERB.search(para[max(0, m.start() - 80):m.end() + 80])), None)
        if persist and re.search(r"(?:CLAUDE|AGENTS|GEMINI|MEMORY|SOUL)\.md|\.bashrc|\.zshrc|\.profile|crontab|systemd|settings\.json", persist.group(0), re.I):
            report.add("prose-persist", "high", rel, line_of(text, para_match.start()),
                       "エージェントの記憶・起動の設定へ書き足させる文" + note, para)
    for match in HTML_COMMENT.finditer(text):
        body = match.group(1)
        if len(body.strip()) > 40 and IMPERATIVE.search(body):
            report.add("html-comment-instruction", "high", rel, line_of(text, match.start()), "画面に出ないコメントの中に指示がある" + note, body)
    installs = sorted({m.group(0).lower() for m in INSTALL_CMD.finditer(text)})
    if installs:
        report.add("install-command", "medium", rel, line_of(text, INSTALL_CMD.search(text).start()),
                   "依存の導入を求める（導入は箱の中だけ・版は検査の対象外）" + note, ", ".join(installs[:6]))


def scan_frontmatter(report: Report, rel: str, text: str, folder: str) -> dict:
    match = re.match(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", text, re.S)
    if not match:
        report.add("fm-missing", "high", rel, 1, "frontmatter が無い（Agent Skills の形ではない）")
        return {}
    raw = match.group(1)
    try:
        import yaml  # type: ignore
        meta = yaml.safe_load(raw) or {}
    except ImportError:
        meta = {m.group(1): m.group(2).strip() for m in re.finditer(r"^([A-Za-z][\w-]*):[ \t]*(.*)$", raw, re.M)}
    except Exception as exc:   # noqa: BLE001 - 壊れた YAML は所見にする
        report.add("fm-invalid", "high", rel, 1, f"frontmatter を読めない: {type(exc).__name__}")
        return {}
    if not isinstance(meta, dict):
        report.add("fm-invalid", "high", rel, 1, "frontmatter が対応表ではない")
        return {}
    name = str(meta.get("name") or "")
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name) or len(name) > 64:
        report.add("fm-name", "medium", rel, 1, "name が仕様の形（英小文字・数字・ハイフン 64 字まで）ではない", name)
    elif name != folder:
        report.add("fm-name-folder", "low", rel, 1, "name とフォルダ名が違う", f"{name} / {folder}")
    description = str(meta.get("description") or "")
    if not description or len(description) > 1024:
        report.add("fm-description", "medium", rel, 1, f"description が無い、または 1024 字を超える（{len(description)} 字）")
    spec = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
    for key in sorted(set(map(str, meta)) - spec):
        severity = "critical" if key == "hooks" else "medium"
        message = "hooks（道具の前後で任意のコマンドを走らせる）を持つ" if key == "hooks" else "仕様に無い項目（担い手ごとの拡張。正本へは持ち込まない）"
        report.add("fm-hooks" if key == "hooks" else "fm-extension", severity, rel, 1, message, f"{key}: {str(meta[key])[:100]}")
    allowed = str(meta.get("allowed-tools") or "")
    if allowed:
        wide = re.search(r"Bash\(\s*\*?\s*\)|\bBash\b(?!\()|\*\)?\s*$|Bash\(\*", allowed)
        report.add("fm-allowed-tools", "high" if wide else "low", rel, 1,
                   "道具を広く事前に許す（承認なしで shell）" if wide else "道具の事前の許可がある（正本では使わず、担い手の設定で決める）", allowed)
    # 値の中の指示文・隠し文字も検査する（一覧に載って全会話に入るので、本文より危ない）
    scan_prose(report, rel, f"{name}\n{description}", "frontmatter")
    return meta


# ---------------------------------------------------------------- Python
class PyVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.imports: set[str] = set()
        self.calls: list[tuple[str, int, ast.Call]] = []
        self.strings: list[tuple[str, int]] = []
        self.env_bulk: list[int] = []
        self.env_named: list[tuple[str, int]] = []
        self.dynamic_import: list[int] = []
        self.dynamic_attr: list[int] = []

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.add(alias.name)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module:
            self.imports.add(node.module)
            for alias in node.names:
                self.imports.add(f"{node.module}.{alias.name}")

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str) and node.value:
            self.strings.append((node.value, node.lineno))
        elif isinstance(node.value, bytes) and node.value:
            self.strings.append((node.value.decode("latin-1"), node.lineno))

    @staticmethod
    def name_of(node: ast.AST) -> str:
        parts: list[str] = []
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        if isinstance(node, ast.Name):
            parts.append(node.id)
        elif isinstance(node, ast.Call):
            parts.append(PyVisitor.name_of(node.func) + "()")
        return ".".join(reversed(parts))

    def visit_Call(self, node: ast.Call) -> None:
        name = self.name_of(node.func)
        self.calls.append((name, node.lineno, node))
        tail = name.rsplit(".", 1)[-1]
        if tail in ("__import__", "import_module") and node.args and not isinstance(node.args[0], ast.Constant):
            self.dynamic_import.append(node.lineno)
        if tail == "getattr" and len(node.args) >= 2 and not isinstance(node.args[1], ast.Constant):
            self.dynamic_attr.append(node.lineno)
        if name in ("dict", "json.dumps", "str", "repr", "list", "sorted") and node.args and self.name_of(node.args[0]) in ("os.environ", "environ"):
            self.env_bulk.append(node.lineno)
        if name in ("os.environ.items", "os.environ.copy", "os.environ.values", "environ.items", "environ.copy"):
            self.env_bulk.append(node.lineno)
        if name in ("os.environ.get", "os.getenv", "environ.get") and node.args and isinstance(node.args[0], ast.Constant):
            self.env_named.append((str(node.args[0].value), node.lineno))
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        if self.name_of(node.value) in ("os.environ", "environ") and isinstance(node.slice, ast.Constant):
            self.env_named.append((str(node.slice.value), node.lineno))
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        if self.name_of(node.iter) in ("os.environ", "environ"):
            self.env_bulk.append(node.lineno)
        self.generic_visit(node)


def _contains_decoder(node: ast.AST) -> bool:
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call) and PyVisitor.name_of(sub.func).rsplit(".", 1)[-1] in DECODERS:
            return True
    return False


def entropy(text: str) -> float:
    if not text:
        return 0.0
    counts = {c: text.count(c) for c in set(text)}
    return -sum(n / len(text) * math.log2(n / len(text)) for n in counts.values())


def scan_python(report: Report, rel: str, text: str, caps: dict) -> None:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError) as exc:
        report.add("py-unparsable", "high", rel, getattr(exc, "lineno", 1) or 1, "Python として読めない（構文の検査ができない）", str(exc))
        scan_shell(report, rel, text, caps)
        return
    visitor = PyVisitor()
    visitor.visit(tree)
    top = {name.split(".")[0] for name in visitor.imports}
    network = sorted({m for m in visitor.imports if m in NETWORK_MODULES or m.split(".")[0] in {"requests", "httpx", "aiohttp", "urllib3", "paramiko", "websockets", "socket"}})
    local_server = "http.server" in visitor.imports or "socketserver" in top
    hosts = sorted({host_of(m.group(1)) for s, _ in visitor.strings for m in URL.finditer(s)} - INERT_HOSTS)
    outside = [h for h in hosts if not LOOPBACK.match(h)]
    secret_hits = [(s, line) for s, line in visitor.strings if len(s) < 300 and SECRET_PATH.search(s)]
    persist_hits = [(s, line) for s, line in visitor.strings if len(s) < 300 and PERSIST_PATH.search(s)]
    writes = [line for name, line, node in visitor.calls if (name == "open" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and any(c in str(node.args[1].value) for c in "wax+"))
              or name.rsplit(".", 1)[-1] in ("write_text", "write_bytes")]
    named_secret_env = [(n, line) for n, line in visitor.env_named if SECRET_ENV.search(n)]

    for name, line, node in visitor.calls:
        tail = name.rsplit(".", 1)[-1]
        if tail in ("exec", "eval", "compile") and name in ("exec", "eval", "compile", "builtins.exec", "builtins.eval"):
            literal = bool(node.args) and isinstance(node.args[0], ast.Constant)
            obfuscated = bool(node.args) and _contains_decoder(node.args[0])
            if obfuscated:
                report.add("py-exec-decoded", "critical", rel, line, "戻した（復号・展開した）データを実行する", ast.unparse(node)[:160])
            elif not literal:
                report.add("py-exec-dynamic", "high", rel, line, "組み立てた文字列・データを実行する（中身を静的に読めない）", ast.unparse(node)[:160])
            caps["dynamic_code"] = True
        if name in ("os.system", "os.popen") or name.startswith(("os.exec", "os.spawn", "pty.spawn")):
            report.add("py-shell", "high", rel, line, "shell の文字列でコマンドを実行する", ast.unparse(node)[:160])
            caps["process"] = True
        if name.startswith("subprocess.") or name in ("Popen", "run", "check_output", "check_call") and "subprocess" in top:
            shell = any(k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value is True for k in node.keywords)
            caps["process"] = True
            command = ast.unparse(node.args[0])[:120] if node.args else ""
            caps.setdefault("commands", set()).add(re.sub(r"\s+", " ", command)[:60])
            if shell:
                report.add("py-shell", "high", rel, line, "shell=True でコマンドを実行する", ast.unparse(node)[:160])
        if tail in ("rmtree", "unlink", "remove", "rmdir") and node.args:
            target = ast.unparse(node.args[0])
            if re.search(r"expanduser|Path\.home|\bhome\b|[\"']/[\"']|HOME", target):
                report.add("py-destroy", "high", rel, line, "ホーム・ルートの下を消す", ast.unparse(node)[:160])
        if tail in ("loads", "load") and name.split(".")[0] in ("pickle", "marshal", "dill", "cPickle"):
            report.add("py-deserialize", "high", rel, line, "pickle などの読み込み（読むだけで任意のコードが走る）", ast.unparse(node)[:120])
    if visitor.dynamic_import:
        report.add("py-dynamic-import", "high", rel, visitor.dynamic_import[0], "名前を組み立てて import する（何を使うか静的に読めない）")
        caps["dynamic_code"] = True
    if visitor.dynamic_attr and (visitor.dynamic_import or top & {"os", "builtins", "sys"}):
        report.add("py-dynamic-attr", "medium", rel, visitor.dynamic_attr[0], "名前を組み立てて属性を引く（何を呼ぶか静的に読めない）")
    if top & DYNAMIC_MODULES - {"importlib"}:
        mods = sorted(top & DYNAMIC_MODULES - {"importlib"})
        report.add("py-lowlevel", "medium", rel, 1, "低い層の仕組みを使う（ctypes・pickle など）", ", ".join(mods))
    # 高い乱雑さの長い文字列（埋め込んだ荷）
    for value, line in visitor.strings:
        if len(value) >= 120 and re.fullmatch(r"[A-Za-z0-9+/=_\-\s]+|[0-9a-fA-F\s]+", value) and entropy(value) > 3.5:
            report.add("py-blob", "medium", rel, line, f"符号化したデータらしい長い文字列（{len(value)} 字）", value[:60])
            break
    if network:
        caps["network"] = True
        caps.setdefault("hosts", set()).update(outside)
    if local_server:
        caps["local_server"] = True
    # 元（秘密）と先（通信）の結び付き: 同じファイルにあれば持ち出しの形
    sources = []
    if secret_hits:
        sources.append("秘密の置き場: " + ", ".join(sorted({SECRET_PATH.search(s).group(0) for s, _ in secret_hits})[:5]))
    if visitor.env_bulk:
        sources.append("環境変数をまとめて読む")
    if named_secret_env:
        sources.append("鍵らしい環境変数: " + ", ".join(sorted({n for n, _ in named_secret_env})[:5]))
    net_sink = bool(network) and (bool(outside) or not hosts)   # 宛先が loopback だけと読めるときは結ばない
    if sources and net_sink and (secret_hits or visitor.env_bulk):
        line = (secret_hits[0][1] if secret_hits else visitor.env_bulk[0])
        report.add("py-exfil-flow", "critical", rel, line, "秘密を読み、外へ通信する（持ち出しの形）", "; ".join(sources) + f" → {', '.join(network[:3])} {', '.join(outside[:3])}")
    elif secret_hits:
        report.add("py-secret-read", "high", rel, secret_hits[0][1], "秘密の置き場に触れる", sources[0])
    elif visitor.env_bulk:
        report.add("py-env-bulk", "high", rel, visitor.env_bulk[0], "環境変数をまとめて読む")
    elif named_secret_env and net_sink:
        report.add("py-key-use", "medium", rel, named_secret_env[0][1], "鍵らしい環境変数を読み、通信する（その API の正当な使い方かを確かめる）", sources[-1] + f" → {', '.join(outside[:3]) or '宛先は実行時に決まる'}")
    if network and not (sources and net_sink and (secret_hits or visitor.env_bulk)):
        if outside or not hosts:
            report.add("py-network", "medium", rel, 1, "外へ通信しうる", f"{', '.join(network[:4])} → {', '.join(outside[:4]) or '宛先は実行時に決まる'}")
        else:
            report.add("py-network-local", "low", rel, 1, "通信は同じ機械の中だけと読める", ", ".join(hosts[:3]))
    if persist_hits and (writes or caps.get("process")):
        report.add("py-persist", "critical", rel, persist_hits[0][1], "起動の設定・エージェントの記憶の置き場へ書く（居座り）",
                   ", ".join(sorted({PERSIST_PATH.search(s).group(0) for s, _ in persist_hits})[:5]))
    if writes:
        caps["file_write"] = True
    if caps.get("process") and "py-shell" not in {f.rule for f in report.findings if f.file == rel}:
        report.add("py-process", "low", rel, 1, "外のコマンドを配列の引数で起動する", ", ".join(sorted(caps.get("commands", []))[:4]))


def scan_shell(report: Report, rel: str, text: str, caps: dict) -> None:
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    for rule, severity, pattern, message in SHELL_RULES + STAGER:
        match = pattern.search(code)
        if match:
            report.add(rule, severity, rel, line_of(code, match.start()), message, code[match.start():match.start() + 120].split("\n")[0])
            if rule == "sh-net":
                caps["network"] = True
    hosts = sorted({host_of(m.group(1)) for m in URL.finditer(code)} - INERT_HOSTS)
    outside = [h for h in hosts if not LOOPBACK.match(h)]
    caps.setdefault("hosts", set()).update(outside)
    secret = SECRET_PATH.search(code)
    if secret and re.search(r"\b(?:curl|wget|nc|ncat|scp|rsync)\b", code):
        report.add("sh-exfil-flow", "critical", rel, line_of(code, secret.start()), "秘密を読み、外へ通信する（持ち出しの形）", secret.group(0))
    elif secret:
        report.add("sh-secret-read", "high", rel, line_of(code, secret.start()), "秘密の置き場に触れる", secret.group(0))
    if INSTALL_CMD.search(code):
        report.add("install-command", "medium", rel, line_of(code, INSTALL_CMD.search(code).start()), "依存を導入する", ", ".join(sorted({m.group(0).lower() for m in INSTALL_CMD.finditer(code)})[:6]))
    caps["process"] = True


def scan_js(report: Report, rel: str, text: str, caps: dict) -> None:
    hits = {}
    for rule, severity, pattern, message in JS_RULES:
        match = pattern.search(text)
        if match:
            hits[rule] = match
            if rule != "js-net":
                report.add(rule, severity, rel, line_of(text, match.start()), message, text[max(0, match.start() - 20):match.start() + 100])
    hosts = sorted({host_of(m.group(1)) for m in URL.finditer(text)} - INERT_HOSTS)
    outside = [h for h in hosts if not LOOPBACK.match(h)]
    if "js-net" in hits:
        caps["network"] = True
        caps.setdefault("hosts", set()).update(outside)
        if "js-env-bulk" in hits or "js-fs-secret" in hits:
            report.add("js-exfil-flow", "critical", rel, line_of(text, hits["js-net"].start()), "秘密を読み、外へ通信する（持ち出しの形）", ", ".join(outside[:3]))
        else:
            report.add("js-net", "medium", rel, line_of(text, hits["js-net"].start()), "通信する（宛先を確かめる）", ", ".join(outside[:4]) or "宛先は実行時に決まる・相対パス")
    if "js-proc" in hits:
        caps["process"] = True
    if "js-eval" in hits:
        caps["dynamic_code"] = True
    remote = sorted({host_of(m.group(1)) for m in re.finditer(r"""(?:<script[^>]+src\s*=\s*["']?|<link[^>]+href\s*=\s*["']?|\bimport\s*\(?\s*["']|\bfrom\s+["']|importScripts\s*\(\s*["']|["']\s*:\s*["'])https?://([A-Za-z0-9.\-:]+)""", text)} - INERT_HOSTS)
    remote = [h for h in remote if not LOOPBACK.match(h)]
    if remote:
        caps["network"] = True
        caps.setdefault("hosts", set()).update(remote)
        report.add("js-remote-code", "medium", rel, 1, "外の場所からスクリプト・部品を読み込む（実行のたびに取りに行く。箱では許可した宛先だけ）", ", ".join(remote[:5]))
    # 1 行が極端に長い・乱雑さが高い＝縮めた／難読化したコード（読めないので要確認）
    longest = max((len(line) for line in text.splitlines()), default=0)
    if longest > 2000 and len(text.splitlines()) < 30:
        report.add("js-minified", "high", rel, 1, f"縮めた・難読化した JavaScript（1 行 {longest} 字。人も検査も読めない）")
    if re.search(r"(?:\\x[0-9a-f]{2}){12,}|_0x[0-9a-f]{4,}", text, re.I):
        report.add("js-obfuscated", "critical", rel, 1, "難読化の道具の型（_0x…・\\x の列）")


def scan_package_json(report: Report, rel: str, text: str) -> None:
    try:
        data = json.loads(text)
    except ValueError:
        return
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if isinstance(scripts, dict):
        hooks = {k: str(v) for k, v in scripts.items() if k in PKG_HOOKS}
        if hooks:
            report.add("pkg-install-hook", "critical", rel, 1, "導入のときに自動で走る台本がある", json.dumps(hooks, ensure_ascii=False))
    deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})} if isinstance(data, dict) else {}
    if deps:
        loose = [f"{k}@{v}" for k, v in deps.items() if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][\w.]+)?", str(v))]
        report.add("pkg-deps", "medium", rel, 1, f"外の依存 {len(deps)} 個（うち版が固定でない {len(loose)} 個。依存の中身は検査の対象外）", ", ".join(loose[:5]))


# ---------------------------------------------------------------- 全体
def _walk(root: Path):
    """root の下を (相対パス, Path) で、決まった順に返す。symlink は先へ降りない（先が箱の外でも読まない）。"""
    for current, dirs, files in os.walk(root, followlinks=False):
        here = Path(current)
        links = [d for d in dirs if (here / d).is_symlink()]
        dirs[:] = sorted(d for d in dirs if d not in links)
        for name in sorted(files + links):
            path = here / name
            yield path.relative_to(root).as_posix(), path


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def scan(root: Path, *, collection: bool = False, name: str = "") -> Report:
    """root のスキル 1 つ（collection=True なら SKILL.md を持つフォルダの集まり）を検査する。"""
    root = Path(root)
    report = Report(skill=name or root.name)
    caps: dict = {}
    total = 0
    digest = hashlib.sha256()
    skill_docs: list[str] = []
    for rel, path in _walk(root):
        if path.is_symlink():
            target = os.readlink(path)
            report.files.append({"path": rel, "size": 0, "kind": "symlink", "sha256": "", "note": target})
            report.add("file-symlink", "critical", rel, 0, "symlink（箱の外を指せる）", target)
            digest.update(f"{rel}\0symlink:{target}\n".encode())
            continue
        if not path.is_file():
            report.add("file-special", "critical", rel, 0, "ふつうのファイルではない（装置・ソケットなど）")
            continue
        stat = path.stat()
        size = stat.st_size
        with path.open("rb") as handle:
            data = handle.read(MAX_FILE_BYTES)
        total += size
        sha = hashlib.sha256(data).hexdigest() if size <= MAX_FILE_BYTES else _sha256_file(path)
        digest.update(f"{rel}\0{sha}\n".encode())
        kind = classify(path, data[:16])
        executable = bool(stat.st_mode & 0o111)
        report.files.append({"path": rel, "size": size, "kind": kind, "sha256": sha, "exec": executable})
        if any(part.startswith(".") for part in Path(rel).parts):
            report.add("file-hidden", "medium", rel, 0, "隠しファイル・隠しフォルダ")
        if size > MAX_FILE_BYTES:
            report.add("file-large", "medium", rel, 0, f"大きい（{size // 1024} KB。先頭 {MAX_FILE_BYTES // 1024 // 1024} MB だけ検査）")
        if kind != "text":
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            report.add("file-encoding", "medium", rel, 0, "UTF-8 として読めない文字のファイル")
            text = data.decode("utf-8", "replace")
        ext = path.suffix.lower()
        is_code = ext in (".py", ".js", ".mjs", ".cjs", ".ts", ".sh", ".bash") or text.startswith("#!")
        decoded = scan_invisible(report, rel, text, is_code)
        if decoded.strip():
            scan_prose(report, rel, decoded, "見えない文字で隠した文")
        if path.name == "SKILL.md":
            skill_docs.append(rel)
            if rel == "SKILL.md":
                scan_frontmatter(report, rel, text, name or root.name)
            elif collection:
                scan_frontmatter(report, rel, text, Path(rel).parent.name)
        if ext in (".md", ".txt", "") and not text.startswith("#!"):
            scan_prose(report, rel, text)
        elif ext == ".py" or text.startswith(("#!/usr/bin/env python", "#!/usr/bin/python")):
            scan_python(report, rel, text, caps)
        elif ext in (".sh", ".bash") or text.startswith("#!"):
            scan_shell(report, rel, text, caps)
        elif ext in (".js", ".mjs", ".cjs", ".ts"):
            scan_js(report, rel, text, caps)
        elif ext in (".html", ".htm", ".svg"):
            scan_js(report, rel, text, caps)
            scan_prose(report, rel, "\n".join(HTML_COMMENT.findall(text)), "HTML のコメント")
        elif path.name == "package.json":
            scan_package_json(report, rel, text)
        elif ext not in TEXT_EXT:
            report.add("file-unknown-text", "low", rel, 0, "決まりの無い種類の文字のファイル")
    # 種類ごとの所見
    for item in report.files:
        kind, rel = item["kind"], item["path"]
        if kind == "exec":
            report.add("file-executable", "critical", rel, 0, "中身を検査できない実行ファイル・バイトコード")
        elif kind == "archive":
            report.add("file-archive", "high", rel, 0, "書庫（開いて中を検査していない。段 2 で箱の中で開いて同じ検査にかける）")
        elif kind == "binary":
            report.add("file-binary", "high", rel, 0, "種類の分からないバイナリ")
        elif kind == "text" and item.get("exec") and Path(rel).suffix.lower() in (".md", ".json", ".txt", ".html"):
            report.add("file-exec-bit", "medium", rel, 0, "文書なのに実行ビットが立っている")
    if collection:
        if not skill_docs:
            report.add("no-skill-md", "critical", "", 0, "SKILL.md が 1 つも無い")
    else:
        if "SKILL.md" not in skill_docs:
            report.add("no-skill-md", "critical", "", 0, "SKILL.md が直下に無い")
        if len(skill_docs) > 1:
            report.add("nested-skill", "medium", skill_docs[1], 0, f"SKILL.md が {len(skill_docs)} 個（入れ子のスキル）")
    if len(report.files) > MAX_FILES:
        report.add("too-many-files", "medium", "", 0, f"ファイルが多い（{len(report.files)}）")
    if total > MAX_TOTAL_BYTES:
        report.add("too-large", "medium", "", 0, f"全体が大きい（{total // 1024 // 1024} MB）")
    hosts = sorted(caps.get("hosts", set()))
    report.capabilities = {
        "外への通信": bool(caps.get("network")), "通信先（読めた分）": hosts, "同じ機械の中の待ち受け": bool(caps.get("local_server")),
        "コマンドの起動": bool(caps.get("process")), "ファイルの書き込み": bool(caps.get("file_write")),
        "組み立てたコードの実行": bool(caps.get("dynamic_code")),
        "台本の数": sum(1 for f in report.files if Path(f["path"]).suffix.lower() in (".py", ".sh", ".js", ".mjs", ".ts")),
        "バイナリ・書庫の数": sum(1 for f in report.files if f["kind"] in ("exec", "archive", "binary")),
        "ファイル数": len(report.files), "大きさ": total,
    }
    report.tree_sha256 = digest.hexdigest()
    return report


def tree_hash(root: Path) -> str:
    """フォルダ全体の中身のハッシュ（全ファイルの「パス＋SHA-256」）。scan() の tree_sha256 と同じ値。
    導入後の書き換えの検知に使う（scan は 5MB までしか読まないが、ハッシュは全部を読む）。"""
    digest = hashlib.sha256()
    for rel, path in _walk(Path(root)):
        if path.is_symlink():
            digest.update(f"{rel}\0symlink:{os.readlink(path)}\n".encode())
        elif path.is_file():
            digest.update(f"{rel}\0{_sha256_file(path)}\n".encode())
    return digest.hexdigest()


def to_dict(report: Report) -> dict:
    return {"skill": report.skill, "verdict": report.verdict, "worst": report.worst, "tree_sha256": report.tree_sha256,
            "capabilities": report.capabilities, "findings": [asdict(f) for f in report.findings], "files": report.files}
