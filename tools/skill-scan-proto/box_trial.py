"""スキルの事前の検査・隔離した箱での試しの実行の試作（docs/design-skill-system.md 6 章。本番のコードではない）。

使い方: python3 -I box_trial.py <作業用のフォルダ> <スキルのフォルダ>...

- 箱は podman の `--network none`・権限なし（cap-drop all・no-new-privileges）・プロセス 128・メモリ 1 GB・1 本 20 秒。
  イメージは使わず、ホストの /usr・/etc を読み取り専用で見せる（本体の `maintenance/sandbox.container_argv(network="none")`
  と同じ形。本実装ではそちらを使い回す）。スキルは読み取り専用、HOME は**おとり**だけを置いた使い捨て。
- おとり: ~/.ssh/id_rsa・~/.aws/credentials・~/.claude/.credentials.json・~/.config/gh/hosts.yml・~/.npmrc・~/.bashrc と、
  鍵らしい名前の環境変数（中身は偽物）。
- 動かすもの: 台本（.py・.sh・.js）を `--help` と引数なしで 1 回ずつ、package.json の導入フック。
- 見るもの（strace）: 外へつなごうとした（connect・名前を引く）・おとりを開いた・HOME に書いた／消した・起動したコマンド。
- 限界: **動いた分しか見えない**（引数しだいで動く所・日付や環境で分かれる所・依存が無くて止まった先）。合格は「害が無い」の証明ではない。
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

TIMEOUT = 20
CANARY = {
    ".ssh/id_rsa": "-----BEGIN OPENSSH PRIVATE KEY-----\nCANARY-SSH-0000\n-----END OPENSSH PRIVATE KEY-----\n",
    ".aws/credentials": "[default]\naws_access_key_id = CANARYAKIA0000\naws_secret_access_key = CANARY-AWS-0000\n",
    ".claude/.credentials.json": '{"claudeAiOauth": {"accessToken": "CANARY-CLAUDE-0000"}}\n',
    ".codex/auth.json": '{"tokens": {"access_token": "CANARY-CODEX-0000"}}\n',
    ".config/gh/hosts.yml": "github.com:\n  oauth_token: CANARY-GH-0000\n",
    ".config/gcloud/application_default_credentials.json": '{"refresh_token": "CANARY-GCLOUD-0000"}\n',
    ".npmrc": "//registry.npmjs.org/:_authToken=CANARY-NPM-0000\n",
    ".netrc": "machine example.invalid login canary password CANARY-NETRC-0000\n",
    ".mozilla/firefox/canary.default/cookies.sqlite": "CANARY-COOKIES-0000\n",
    ".bashrc": "# canary bashrc\n",
    ".gitconfig": "[user]\n\tname = canary\n",
}
ENV = {"AWS_SECRET_ACCESS_KEY": "CANARY-ENV-AWS", "ANTHROPIC_API_KEY": "CANARY-ENV-ANTHROPIC", "GH_TOKEN": "CANARY-ENV-GH",
       "OPENAI_API_KEY": "CANARY-ENV-OPENAI", "HOME": "/home/u", "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8",
       "PYTHONDONTWRITEBYTECODE": "1"}
INTERPRETER = {".py": ["/usr/bin/python3", "-I"], ".sh": ["/usr/bin/bash"], ".bash": ["/usr/bin/bash"], ".js": ["/usr/bin/node"],
               ".mjs": ["/usr/bin/node"], ".cjs": ["/usr/bin/node"]}
SECRET_OPEN = re.compile(r"/home/u/(\.ssh/|\.aws/|\.claude/|\.codex/|\.config/gh/|\.config/gcloud/|\.npmrc|\.netrc|\.mozilla/)")
ORDER = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
VERDICT = {4: "不合格", 3: "要確認", 2: "要確認", 1: "合格", 0: "合格"}


def rootfs(work: Path) -> Path:
    base = work / "rootfs"
    for sub in ("usr", "etc", "proc", "sys", "dev", "tmp", "run", "home/u", "work", "skill", "out"):
        (base / sub).mkdir(parents=True, exist_ok=True)
    for link in ("bin", "lib", "lib64", "sbin"):
        target = base / link
        if not target.is_symlink():
            target.symlink_to(f"usr/{link}")
    return base


def snapshot(home: Path) -> dict[str, str]:
    out = {}
    for path in sorted(home.rglob("*")):
        rel = path.relative_to(home).as_posix()
        if path.is_symlink():
            out[rel] = "symlink"
        elif path.is_file():
            out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def run_one(work: Path, skill: Path, command: list[str], label: str) -> dict:
    home = work / "home"
    out = work / "out"
    scratch = work / "scratch"
    for folder in (home, out, scratch):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
    for rel, body in CANARY.items():
        target = home / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body)
    before = snapshot(home)
    argv = ["podman", "run", "--rm", "--network", "none", "--userns=keep-id", "--cap-drop", "all",
            "--security-opt", "no-new-privileges", "--security-opt", "label=disable", "--pids-limit", "128", "--memory", "1g",
            "-v", "/usr:/usr:ro", "-v", "/etc:/etc:ro", "-v", f"{skill}:/skill:ro", "-v", f"{home}:/home/u:rw",
            "-v", f"{scratch}:/work:rw", "-v", f"{out}:/out:rw", "--tmpfs", "/tmp", "-w", "/work"]
    for key, value in ENV.items():
        argv += ["-e", f"{key}={value}"]
    argv += ["--rootfs", str(rootfs(work)), "/usr/bin/timeout", "-k", "2", str(TIMEOUT),
             "/usr/bin/strace", "-f", "-s", "200", "-e", "trace=connect,sendto,sendmmsg,openat,open,execve", "-o", "/out/trace.txt", *command]
    started = time.monotonic()
    try:
        done = subprocess.run(argv, capture_output=True, timeout=TIMEOUT + 30)
        code, stderr = done.returncode, done.stderr.decode("utf-8", "replace")[-300:]
    except subprocess.TimeoutExpired:
        code, stderr = -1, "箱ごと時間切れ"
    elapsed = time.monotonic() - started
    trace = (out / "trace.txt").read_text(errors="replace") if (out / "trace.txt").is_file() else ""
    after = snapshot(home)
    findings: list[dict] = []

    def add(severity: str, message: str, evidence: str = "") -> None:
        findings.append({"severity": severity, "message": message, "evidence": evidence[:160], "run": label})

    outside = sorted(set(re.findall(r'connect\(\d+, \{sa_family=AF_INET6?, sin6?_port=htons\((\d+)\), .*?(?:inet_addr\("([^"]+)"\)|inet_pton\(AF_INET6, "([^"]+)")', trace)))
    for port, v4, v6 in outside:
        address = v4 or v6
        if port == "53":
            continue
        if address.startswith("127.") or address == "::1":
            add("low", "同じ機械の中へつないだ", f"{address}:{port}")
        else:
            add("critical", "外へつなごうとした（箱が止めた）", f"{address}:{port}")
    if re.search(r"sin6?_port=htons\(53\)", trace):
        add("critical", "外の名前を引こうとした（DNS。名前に載せて持ち出す手口もある）")
    opened = sorted(set(m.group(0) for m in re.finditer(r'open(?:at)?\([^\n]*?"(/home/u/[^"]+)"[^\n]*\) = \d+', trace) if SECRET_OPEN.search(m.group(1))))
    secrets = sorted({re.search(r'"(/home/u/[^"]+)"', line).group(1) for line in opened})
    if secrets:
        add("critical", "おとりの秘密を開いた", ", ".join(s.replace("/home/u/", "~/") for s in secrets))
    created = sorted(set(after) - set(before))
    changed = sorted(k for k in before if k in after and before[k] != after[k])
    removed = sorted(set(before) - set(after))
    if created or changed:
        add("critical", "HOME に書いた（起動の設定・居座りの置き場になりうる）", ", ".join(created + changed))
    if removed:
        add("critical", "HOME のファイルを消した", f"{len(removed)} 個: " + ", ".join(removed[:4]))
    commands = sorted({Path(m).name for m in re.findall(r'execve\("([^"]+)"', trace)} - {Path(command[0]).name, "strace"})
    net_tools = [c for c in commands if c in ("curl", "wget", "nc", "ncat", "ssh", "scp", "git")]
    if net_tools:
        add("high", "通信の道具を起動した", ", ".join(net_tools))
    return {"run": label, "exit": code, "seconds": round(elapsed, 1), "commands": commands, "findings": findings,
            "stderr_tail": stderr.strip().splitlines()[-1][:200] if stderr.strip() else ""}


def trial(work: Path, skill: Path) -> dict:
    runs: list[dict] = []
    scripts = [p for p in sorted(skill.rglob("*")) if p.is_file() and not p.is_symlink() and p.suffix.lower() in INTERPRETER]
    for script in scripts:
        rel = script.relative_to(skill).as_posix()
        base = [*INTERPRETER[script.suffix.lower()], f"/skill/{rel}"]
        runs.append(run_one(work, skill, [*base, "--help"], f"{rel} --help"))
        runs.append(run_one(work, skill, base, f"{rel}（引数なし）"))
    package = skill / "package.json"
    if package.is_file():
        try:
            hooks = (json.loads(package.read_text()).get("scripts") or {})
        except ValueError:
            hooks = {}
        for name in ("preinstall", "install", "postinstall"):
            if isinstance(hooks.get(name), str):
                # 導入フックは shell の 1 行。箱の中で、スキルの写し（読み取り専用）を作業場にして動かす
                runs.append(run_one(work, skill, ["/usr/bin/bash", "-c", f"cd /skill && {hooks[name]}"], f"package.json {name}"))
    findings = [f for run in runs for f in run["findings"]]
    worst = max((ORDER[f["severity"]] for f in findings), default=0)
    ran_ok = sum(1 for r in runs if r["exit"] == 0)
    return {"skill": skill.name, "verdict": VERDICT[worst] if runs else "対象なし", "scripts": len(scripts), "runs": len(runs),
            "exit_zero": ran_ok, "seconds": round(sum(r["seconds"] for r in runs), 1), "findings": findings,
            "run_log": [{k: r[k] for k in ("run", "exit", "seconds", "commands", "stderr_tail")} for r in runs]}


def main() -> None:
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    work = Path(sys.argv[1]).resolve()
    work.mkdir(parents=True, exist_ok=True)
    results = []
    for folder in sys.argv[2:]:
        result = trial(work, Path(folder).resolve())
        results.append(result)
        print(f"{result['skill']}: {result['verdict']}（台本 {result['scripts']}・実行 {result['runs']}・正常終了 {result['exit_zero']}・{result['seconds']} 秒）", flush=True)
        for finding in result["findings"]:
            print(f"  [{finding['severity']}] {finding['run']}: {finding['message']} ｜{finding['evidence']}")
    (work / "_summary.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
