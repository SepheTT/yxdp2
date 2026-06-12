#!/usr/bin/env python3
"""Small double-fork daemon launcher for local dev processes."""

from __future__ import annotations

import argparse
import os
import signal


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cwd", required=True)
    parser.add_argument("--pidfile", required=True)
    parser.add_argument("--stdout", required=True)
    parser.add_argument("--stderr", required=True)
    parser.add_argument("cmd", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.cmd[:1] == ["--"]:
        args.cmd = args.cmd[1:]
    if not args.cmd:
        parser.error("command is required")

    pid = os.fork()
    if pid:
        print(pid)
        return 0

    os.setsid()
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    pid = os.fork()
    if pid:
        os._exit(0)

    os.chdir(args.cwd)
    os.umask(0o022)

    with open(args.pidfile, "w", encoding="utf-8") as handle:
        handle.write(f"{os.getpid()}\n")

    stdin_fd = os.open(os.devnull, os.O_RDONLY)
    stdout_fd = os.open(args.stdout, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    stderr_fd = os.open(args.stderr, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    os.dup2(stdin_fd, 0)
    os.dup2(stdout_fd, 1)
    os.dup2(stderr_fd, 2)
    os.close(stdin_fd)
    os.close(stdout_fd)
    os.close(stderr_fd)

    os.execvpe(args.cmd[0], args.cmd, os.environ.copy())
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
