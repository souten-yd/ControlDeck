"""箱の中で動く橋渡し（標準ライブラリだけ。箱の /usr の python3 で動く）。

CLI の箱はネットワークを持たない。箱の中の CLI が 127.0.0.1:<ポート> へ送ったものを、箱へつないだ
Unix ソケット（箱の外の中継・外向きの許可リスト proxy）へ渡し、その後ろで本来のコマンドを動かす。

  python3 box_forward.py --map 3128=/path/egress.sock --map 18900=/path/relay.sock -- command args...

コマンドの終了コードをそのまま返す。SIGTERM・SIGINT はコマンドへ渡す。
"""
from __future__ import annotations

import argparse
import os
import signal
import socket
import subprocess
import sys
import threading


def _pump(src: socket.socket, dst: socket.socket) -> None:
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def _serve(client: socket.socket, path: str) -> None:
    upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        upstream.connect(path)
    except OSError:
        client.close()
        upstream.close()
        return
    forward = threading.Thread(target=_pump, args=(client, upstream), daemon=True)
    forward.start()
    _pump(upstream, client)
    forward.join(timeout=5)
    client.close()
    upstream.close()


def listen(port: int, path: str) -> socket.socket:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", port))
    server.listen(64)

    def loop() -> None:
        while True:
            try:
                client, _ = server.accept()
            except OSError:
                return
            threading.Thread(target=_serve, args=(client, path), daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()
    return server


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="box_forward")
    parser.add_argument("--map", action="append", default=[], help="PORT=/path/to.sock")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        print("box_forward: command required", file=sys.stderr)
        return 2
    servers = []
    for spec in args.map:
        port, _, path = spec.partition("=")
        servers.append(listen(int(port), path))
    child = subprocess.Popen(command)

    def relay(signum, _frame) -> None:
        try:
            child.send_signal(signum)
        except OSError:
            pass

    signal.signal(signal.SIGTERM, relay)
    signal.signal(signal.SIGINT, relay)
    code = child.wait()
    for server in servers:
        server.close()
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    os._exit(main(sys.argv[1:]))
