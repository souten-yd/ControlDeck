"""スキルが使う部品（Papercraft の three.js）を、管理領域へ版固定で置く（設計書 3 章・7.3・段 5。route_map: skills-asset-fetch）。

- 置き場: `<data>/skills/assets/<name>/versions/<version>/`（読み取り専用のファイル）。いまの版と戻せる 1 つ前の版だけ残す。
- 取得元は npm の registry（registry.npmjs.org）の 1 つだけ。版のメタデータ（dist.integrity = sha512）と tarball を外への出口の関所
  （`egress.pinned_get_sync`）で取り、tarball の sha512 を registry の記録と照らしてから、使う 2〜3 ファイルだけを取り出す。
- 最初の 1 回（目録が固定した版）は sha256 も目録の固定値と照らす（合わなければ置かない）。
- 更新は利用者が押したときだけ（自動では取らない）: 隔離へ取る → 差分（版・大きさ・sha256・変わった行）→ 静的な検査
  （既知の配布元・integrity・ファイルの種類・新しく現れた危ない書き方と通信先。巨大な JS なので LLM は使わない）→ 許可で入れ替え。
  前の版は残り、ハッシュが合えば戻せる。
"""
from __future__ import annotations

import base64
import collections
import fcntl
import hashlib
import io
import json
import os
import re
import shutil
import tarfile
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.config import data_dir
from app.security.offline import ExternalResearchBlocked
from app.web_collector import egress

USER_AGENT = "ControlDeck-skills"
MAX_META_BYTES = 2 * 1024 * 1024
MAX_TARBALL_BYTES = 40 * 1024 * 1024
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_MEMBERS = 20000
_VERSION = re.compile(r"\d{1,4}\.\d{1,5}\.\d{1,5}")
_LOCK = threading.RLock()


class AssetError(RuntimeError):
    pass


@dataclass(frozen=True)
class AssetSpec:
    name: str
    label: str
    package: str                       # npm のパッケージ名
    pinned_version: str                # 目録が固定した版（最初に置く版）
    tested_version: str                # スキルが確かめている版（更新で外れたら注意を出す）
    files: tuple[tuple[str, str], ...]  # (tarball の中のパス, 置くときの名前)
    pinned_sha256: dict[str, str]      # 固定した版の、置くときの名前 → sha256
    license_expected: str = "MIT"


# three.js r187（Papercraft v0.7.0 が確かめている版）。sha256 は 2026-12-02 に registry から 1 回取って記録した値（tarball の sha256 は ff540832…・integrity は sha512-Qiu7R+Cm…）。
THREE = AssetSpec(
    name="three", label="three.js", package="three", pinned_version="0.187.0", tested_version="0.187.0",
    files=(("package/build/three.module.js", "three.module.js"), ("package/build/three.core.js", "three.core.js"),
           ("package/LICENSE", "LICENSE")),
    pinned_sha256={
        "three.module.js": "104f56145899722094556490d787aae0617cc2fc3382f31df02d724ea1aee341",
        "three.core.js": "613e370f76638fdef83926642bf256dc9615684922de1ce1f63a8583e5d78578",
        "LICENSE": "8b378ebe60e2fe500158cb0ac71cb5e8b7d92953c2abcc63a0eb90499653b5bc",
    },
)
SPECS: dict[str, AssetSpec] = {"three": THREE}

# 新しく現れたら見る書き方（部品の JS は巨大なので、決まりの検査だけ。LLM は使わない）
_RISK = {
    "eval": re.compile(r"\beval\s*\("), "new Function": re.compile(r"\bnew\s+Function\s*\("),
    "XMLHttpRequest": re.compile(r"\bXMLHttpRequest\b"), "WebSocket": re.compile(r"\bWebSocket\b"),
    "sendBeacon": re.compile(r"\bsendBeacon\b"), "document.cookie": re.compile(r"\bdocument\.cookie\b"),
    "localStorage": re.compile(r"\blocalStorage\b"), "importScripts": re.compile(r"\bimportScripts\b"),
    "import()": re.compile(r"\bimport\s*\("), "fetch()": re.compile(r"\bfetch\s*\("),
}
_URL_HOST = re.compile(r"https?://([A-Za-z0-9.-]+)")


# ---------------------------------------------------------------- 置き場
def _root() -> Path:
    base = data_dir().resolve() / "skills"
    if base.is_symlink() or base.resolve() != base:
        raise AssetError("skill管理先をsymlinkにはできません")
    return base / "assets"


def _spec(name: str) -> AssetSpec:
    spec = SPECS.get(name)
    if spec is None:
        raise AssetError(f"未知の部品です: {name}")
    return spec


def _version_dir(spec: AssetSpec, version: str) -> Path:
    if not _VERSION.fullmatch(version):
        raise AssetError("部品の版数が不正です")
    return _root() / spec.name / "versions" / version


def _quarantine(spec: AssetSpec) -> Path:
    return _root() / spec.name / "quarantine"


def _state_path() -> Path:
    return _root() / "state.json"


def _read_state() -> dict:
    try:
        raw = json.loads(_state_path().read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise AssetError("部品の導入記録を読み込めません") from exc


def _write_state(state: dict) -> None:
    root = _root()
    root.mkdir(parents=True, exist_ok=True)
    temp = root / "state.json.tmp"
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, _state_path())


def _locked(function):
    def wrapped(*args, **kwargs):
        with _LOCK:
            root = _root()
            root.mkdir(parents=True, exist_ok=True, mode=0o700)
            descriptor = os.open(root / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX)
                return function(*args, **kwargs)
            finally:
                os.close(descriptor)
    wrapped.__name__ = function.__name__
    wrapped.__doc__ = function.__doc__
    return wrapped


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _rmtree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)


def _write_files(target: Path, files: dict[str, bytes]) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        path = target / name
        path.write_bytes(data)
        os.chmod(path, 0o444)       # 読み取り専用


def _read_dir(path: Path, names) -> dict[str, bytes]:
    return {name: (path / name).read_bytes() for name in names if (path / name).is_file()}


# ---------------------------------------------------------------- 取得（npm の registry だけ）
def _get(url: str, limit: int) -> bytes:
    try:
        return egress.pinned_get_sync(url, hosts=egress.NPM_REGISTRY, limit=limit, timeout=60, headers={"User-Agent": USER_AGENT})
    except egress.EgressRejected as exc:
        raise AssetError(f"取得できません: {exc}") from exc
    except OSError as exc:
        raise AssetError(f"取得に失敗しました: {exc}") from exc
    except ExternalResearchBlocked as exc:     # 秘密の会話の中など。取得しない
        raise AssetError(str(exc)) from exc


def resolve(spec: AssetSpec, version: str = "latest") -> dict:
    """registry のメタデータ（その版の 1 件だけ。小さい）。版・配布元・integrity を検証して返す。"""
    if version != "latest" and not _VERSION.fullmatch(version):
        raise AssetError("版は 1.2.3 の形で指定してください")
    try:
        meta = json.loads(_get(f"https://registry.npmjs.org/{spec.package}/{version}", MAX_META_BYTES))
    except ValueError as exc:
        raise AssetError("registry の返事を読めません") from exc
    if not isinstance(meta, dict) or meta.get("name") != spec.package:
        raise AssetError("registry の返事のパッケージ名が違います")
    found = str(meta.get("version") or "")
    if not _VERSION.fullmatch(found) or (version != "latest" and found != version):
        raise AssetError("registry の返事の版が不正です")
    dist = meta.get("dist") if isinstance(meta.get("dist"), dict) else {}
    tarball = str(dist.get("tarball") or "")
    if tarball != f"https://registry.npmjs.org/{spec.package}/-/{spec.package}-{found}.tgz":
        raise AssetError("registry の返事の配布先が想定と違います")
    integrity = str(dist.get("integrity") or "")
    if not integrity.startswith("sha512-"):
        raise AssetError("registry の返事に sha512 の integrity がありません")
    return {"version": found, "tarball": tarball, "integrity": integrity, "license": str(meta.get("license") or "")}


def _download(spec: AssetSpec, meta: dict) -> tuple[dict[str, bytes], str]:
    """tarball を取り、registry の integrity（sha512）と照らし、使う分だけ取り出す。戻り値: (ファイル, tarball の sha256)。"""
    data = _get(meta["tarball"], MAX_TARBALL_BYTES)
    try:
        expected = base64.b64decode(meta["integrity"][len("sha512-"):], validate=True)
    except ValueError as exc:
        raise AssetError("registry の integrity を読めません") from exc
    if hashlib.sha512(data).digest() != expected:
        raise AssetError("取得した tarball が registry の記録（sha512）と一致しません")
    wanted = {src: dst for src, dst in spec.files}
    files: dict[str, bytes] = {}
    try:
        archive = tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise AssetError("取得した tarball を開けません") from exc
    with archive:
        for count, member in enumerate(archive, 1):
            if count > MAX_MEMBERS:
                raise AssetError("tarball のファイル数が多すぎます")
            if member.name.startswith("/") or ".." in member.name.split("/"):
                raise AssetError(f"tarball に不正なパスがあります: {member.name!r}")
            target = wanted.get(member.name)
            if target is None:
                continue
            if not member.isfile() or member.size > MAX_FILE_BYTES:
                raise AssetError(f"想定外のファイルです: {member.name}")
            source = archive.extractfile(member)
            if source is None:
                raise AssetError(f"読めないファイルです: {member.name}")
            with source:
                files[target] = source.read(member.size + 1)[:member.size]
    missing = [dst for _, dst in spec.files if dst not in files]
    if missing:
        raise AssetError(f"tarball に想定したファイルがありません: {', '.join(missing)}")
    return files, _sha256(data)


# ---------------------------------------------------------------- 検査（静的。LLM は使わない）
def _finding(severity: str, rule: str, message: str) -> dict:
    return {"severity": severity, "rule": rule, "message": message}


def _js_text(files: dict[str, bytes]) -> str:
    return "\n".join(files[n].decode("utf-8", "replace") for n in sorted(files) if n.endswith(".js"))


def _tokens(files: dict[str, bytes]) -> dict[str, int]:
    text = _js_text(files)
    return {label: len(rx.findall(text)) for label, rx in _RISK.items()}


def _hosts(files: dict[str, bytes]) -> set[str]:
    return set(_URL_HOST.findall(_js_text(files)))


def _line_counts(old: bytes, new: bytes) -> tuple[int, int]:
    before = collections.Counter(old.decode("utf-8", "replace").splitlines())
    after = collections.Counter(new.decode("utf-8", "replace").splitlines())
    return sum((after - before).values()), sum((before - after).values())


def diff(spec: AssetSpec, before: dict[str, bytes], after: dict[str, bytes]) -> list[dict]:
    """ファイルごとの差分（大きさ・sha256・足した行・消した行の数。行の数は同じ行の出入りを除いた目安）。"""
    rows = []
    for _, name in spec.files:
        old, new = before.get(name), after.get(name)
        row = {"name": name, "size_before": len(old) if old is not None else None, "size_after": len(new) if new is not None else None,
               "sha256_before": _sha256(old) if old is not None else None, "sha256_after": _sha256(new) if new is not None else None,
               "added_lines": 0, "removed_lines": 0}
        row["changed"] = row["sha256_before"] != row["sha256_after"]
        if old is not None and new is not None and row["changed"] and name.endswith(".js"):
            row["added_lines"], row["removed_lines"] = _line_counts(old, new)
        rows.append(row)
    return rows


def inspect(spec: AssetSpec, files: dict[str, bytes], *, meta: dict, current: dict[str, bytes] | None, pinned: bool) -> dict:
    """検査。重大 = 置かない／要確認 = 所見を読んで許可／合格。配布元・integrity は取得のときに確かめ済み（ここは中身）。"""
    findings: list[dict] = []
    for _, name in spec.files:
        data = files.get(name)
        if data is None:
            findings.append(_finding("critical", "missing_file", f"{name} がありません"))
            continue
        if len(data) > MAX_FILE_BYTES:
            findings.append(_finding("critical", "too_large", f"{name} が大きすぎます（{len(data)} バイト）"))
        if name.endswith(".js"):
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                findings.append(_finding("critical", "not_text", f"{name} が UTF-8 の文字ではありません"))
                continue
            if "\0" in text:
                findings.append(_finding("critical", "not_text", f"{name} が文字のファイルではありません"))
                continue
            longest = max((len(line) for line in text.splitlines()), default=0)
            if longest > 40000:
                findings.append(_finding("medium", "minified", f"{name} に非常に長い 1 行（{longest} 文字）があります。難読化・圧縮の疑い"))
    if meta.get("license") and meta["license"] != spec.license_expected:
        findings.append(_finding("high", "license", f"ライセンスが {meta['license']} です（想定: {spec.license_expected}）"))
    if pinned:
        for name, expected in spec.pinned_sha256.items():
            if name in files and _sha256(files[name]) != expected:
                findings.append(_finding("critical", "pinned_hash", f"{name} の sha256 が、目録が固定した値と一致しません"))
    tokens = _tokens(files)
    hosts = _hosts(files)
    if current is not None:
        old_tokens, old_hosts = _tokens(current), _hosts(current)
        for label, count in tokens.items():
            if count > 0 and old_tokens.get(label, 0) == 0:
                findings.append(_finding("medium", "new_pattern", f"前の版に無かった書き方 {label} が {count} か所現れました"))
        for host in sorted(hosts - old_hosts):
            findings.append(_finding("low", "new_host", f"前の版に無かった URL の文字 {host} が現れました（多くはコメントの参照先）"))
    elif not pinned:
        findings.append(_finding("medium", "no_baseline", "比べる前の版が無いため、新しい書き方を判定できません"))
    verdict = "不合格" if any(f["severity"] == "critical" for f in findings) else \
        "要確認" if any(f["severity"] in ("high", "medium") for f in findings) else "合格"
    return {"verdict": verdict, "findings": findings, "patterns": {k: v for k, v in tokens.items() if v}, "hosts": sorted(hosts)}


def _record(version: str, files: dict[str, bytes], meta: dict, by: str, via: str, tarball_sha256: str) -> dict:
    return {"version": version, "installed_at": _now(), "approved_by": by, "approved_via": via, "source": "npm",
            "registry": "registry.npmjs.org", "integrity": meta["integrity"], "tarball_sha256": tarball_sha256,
            "files": {n: {"size": len(d), "sha256": _sha256(d)} for n, d in files.items()}}


# ---------------------------------------------------------------- 状態
def _current(spec: AssetSpec) -> dict | None:
    record = (_read_state().get(spec.name) or {}).get("current")
    return record if isinstance(record, dict) and record.get("version") else None


def _verify(spec: AssetSpec, record: dict | None) -> str:
    """ok / missing / mismatch。置いた後の書き換えを見つける。"""
    if not record:
        return "missing"
    path = _version_dir(spec, str(record["version"]))
    if not path.is_dir():
        return "missing"
    for name, info in (record.get("files") or {}).items():
        file = path / name
        if not file.is_file() or file.is_symlink() or _sha256(file.read_bytes()) != info.get("sha256"):
            return "mismatch"
    return "ok"


def integrity(name: str) -> str:
    spec = _spec(name)
    return _verify(spec, _current(spec))


def current_files(name: str) -> tuple[dict[str, bytes], dict]:
    """いまの版のファイルと記録。置かれていない・書き換わっているときは AssetError。"""
    spec = _spec(name)
    record = _current(spec)
    state = _verify(spec, record)
    if state != "ok":
        raise AssetError("部品が置かれていません" if state == "missing" else "部品の中身が導入のときと変わっています")
    return _read_dir(_version_dir(spec, str(record["version"])), record["files"]), record


def status(name: str) -> dict:
    spec = _spec(name)
    entry = _read_state().get(spec.name) or {}
    record = _current(spec)
    check = _verify(spec, record)
    previous = entry.get("previous") if isinstance(entry.get("previous"), dict) else None
    return {
        "name": spec.name, "label": spec.label, "package": spec.package, "source": "npm（registry.npmjs.org）",
        "pinned_version": spec.pinned_version, "tested_version": spec.tested_version,
        "installed": record is not None and check == "ok", "integrity": check,
        "version": str(record["version"]) if record else "",
        "installed_at": str(record.get("installed_at") or "") if record else "",
        "files": [{"name": n, "size": i.get("size"), "sha256": i.get("sha256")} for n, i in ((record or {}).get("files") or {}).items()],
        "outside_tested": bool(record) and str(record["version"]) != spec.tested_version,
        "previous": {"version": previous["version"]} if previous else None,
        "candidate": _candidate_summary(spec),
    }


def combined_sha256(name: str) -> str:
    """いまの版の全ファイルの sha256 をまとめた値（導入の見え方の鍵）。無ければ空。"""
    record = _current(_spec(name))
    if not record:
        return ""
    return _sha256(json.dumps(sorted((n, i["sha256"]) for n, i in record["files"].items())).encode())


# ---------------------------------------------------------------- 最初の 1 回（目録が固定した版）
@_locked
def ensure_pinned(name: str, *, by: str = "catalog") -> dict:
    """置かれていなければ、目録が固定した版を取って置く（sha256 も固定値と照らす）。置かれていて合っていれば何もしない。"""
    spec = _spec(name)
    record = _current(spec)
    if record and _verify(spec, record) == "ok":
        return status(name)
    if not spec.pinned_sha256:
        raise AssetError("目録に固定した sha256 がありません")
    meta = resolve(spec, spec.pinned_version)
    files, tar_sha = _download(spec, meta)
    report = inspect(spec, files, meta=meta, current=None, pinned=True)
    if report["verdict"] == "不合格":
        raise AssetError("検査に通らなかったため置けません: " + "、".join(f["message"] for f in report["findings"] if f["severity"] == "critical"))
    target = _version_dir(spec, meta["version"])
    _rmtree(target)
    _write_files(target, files)
    state = _read_state()
    state[spec.name] = {**(state.get(spec.name) or {}), "current": _record(meta["version"], files, meta, by, "catalog", tar_sha)}
    _write_state(state)
    return status(name)


# ---------------------------------------------------------------- 更新（押したときだけ）: 取り込み → 差分 → 検査
def _candidate_summary(spec: AssetSpec) -> dict | None:
    try:
        report = json.loads((_quarantine(spec) / "report.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {"version": report.get("version"), "verdict": report.get("verdict"), "checked_at": report.get("checked_at")}


def _as_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


@_locked
def update(name: str) -> dict:
    """新しい版を隔離へ取り、差分と検査の結果を返す。入れ替えはしない（許可は approve）。"""
    spec = _spec(name)
    record = _current(spec)
    meta = resolve(spec, "latest")
    if record and _as_tuple(meta["version"]) <= _as_tuple(str(record["version"])):
        _rmtree(_quarantine(spec))
        return {"state": "current", "name": spec.name, "message": f"最新です（{record['version']}）", "version": record["version"]}
    files, tar_sha = _download(spec, meta)
    current: dict[str, bytes] | None = None
    if record and _verify(spec, record) == "ok":
        current = _read_dir(_version_dir(spec, str(record["version"])), [n for _, n in spec.files])
    report = inspect(spec, files, meta=meta, current=current, pinned=False)
    result = {
        "state": "update", "name": spec.name, "version": meta["version"], "from_version": str(record["version"]) if record else "",
        "tested_version": spec.tested_version, "outside_tested": meta["version"] != spec.tested_version,
        "source": "npm（registry.npmjs.org）", "integrity": meta["integrity"], "tarball_sha256": tar_sha,
        "verdict": report["verdict"], "findings": report["findings"], "patterns": report["patterns"], "hosts": report["hosts"],
        "files": diff(spec, current or {}, files), "checked_at": _now(), "license": meta["license"],
        "sha256": {n: _sha256(d) for n, d in files.items()}, "meta": meta,
    }
    quarantine = _quarantine(spec)
    _rmtree(quarantine)
    _write_files(quarantine / "files", files)
    (quarantine / "report.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return {k: v for k, v in result.items() if k != "meta"}


def candidate(name: str) -> dict | None:
    spec = _spec(name)
    try:
        report = json.loads((_quarantine(spec) / "report.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {k: v for k, v in report.items() if k != "meta"}


@_locked
def discard(name: str) -> dict:
    spec = _spec(name)
    _rmtree(_quarantine(spec))
    return status(name)


@_locked
def approve(name: str, *, version: str, acknowledge: bool = False, by: str = "") -> dict:
    """隔離の新しい版を許可して入れ替える。不合格は断る・要確認は acknowledge が要る。前の版は残す。"""
    spec = _spec(name)
    quarantine = _quarantine(spec)
    try:
        report = json.loads((quarantine / "report.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AssetError("新しい版が隔離にありません。先に更新を取り込んでください") from exc
    if report.get("version") != version:
        raise AssetError("隔離している版と、許可しようとした版が違います")
    files = _read_dir(quarantine / "files", [n for _, n in spec.files])
    if {n: _sha256(d) for n, d in files.items()} != report.get("sha256"):
        raise AssetError("隔離している間に中身が変わりました。取り込み直してください")
    if report["verdict"] == "不合格":
        raise AssetError("検査に通らなかったため入れ替えられません")
    if report["verdict"] == "要確認" and not acknowledge:
        raise AssetError("要確認です。所見を読んで、確かめた上で許可してください（acknowledge）")
    state = _read_state()
    previous = (state.get(spec.name) or {}).get("current")
    if previous and previous.get("version") == version:
        raise AssetError("すでにこの版です")
    target = _version_dir(spec, version)
    staging = target.with_name(f".{version}.staging")
    _rmtree(staging)
    _write_files(staging, files)
    _rmtree(target)
    staging.replace(target)
    entry: dict = {"current": _record(version, files, report["meta"], by, "user", str(report["tarball_sha256"]))}
    if previous:
        entry["previous"] = previous
    state[spec.name] = entry
    _write_state(state)
    keep = {version, str((previous or {}).get("version") or "")}
    for old in target.parent.iterdir():
        if old.is_dir() and old.name not in keep:
            _rmtree(old)
    _rmtree(quarantine)
    return status(name)


@_locked
def rollback(name: str) -> dict:
    """前の版へ戻す（前の版の実体があり、ハッシュが合うときだけ）。戻す前の版が「前の版」になる。"""
    spec = _spec(name)
    state = _read_state()
    entry = state.get(spec.name) or {}
    previous, current = entry.get("previous"), entry.get("current")
    if not isinstance(previous, dict) or not previous.get("version"):
        raise AssetError("戻せる前の版がありません")
    if _verify(spec, previous) != "ok":
        raise AssetError("前の版の実体が無いか、書き換わっているため戻せません")
    state[spec.name] = {"current": {**previous, "rolled_back_at": _now()}, **({"previous": current} if current else {})}
    _write_state(state)
    return status(name)
