#!/usr/bin/env python3
"""Watch the herdr-team report directory and print one line per new report.

Meant as the command of a Claude Code Monitor run by a coordinator: every printed line
becomes a notification. The watch exits after --max-minutes so the Monitor ends and the
coordinator re-arms it. Printed reports are recorded in a seen file, so a re-armed watch
prints every report it has not printed yet, including those written while no watch ran.

Several coordinators share the directory. With --coordinator NAME the watch prints the
reports whose 协调者 field is NAME and those without the field (marked 未写协调者), and
keeps its own seen file (.seen-NAME); reports for other coordinators are passed over.
Without --coordinator it prints every report and uses .seen.

Line: [report] <agent> <status> 待决=<question> | <title> | <path>
A line starts with [需处理] instead when status is waiting or blocked, or 待决 is not 无.
A file without the four required header fields prints [report] ? 格式不符 | <path>.

Usage: watch_reports.py [--coordinator NAME] [--interval SECONDS] [--max-minutes MINUTES] [--once | --until-event]
  --once         print unseen reports and exit (session start, tests)
  --until-event  wait with no time limit and exit after printing the first new reports; meant for a
                 background shell command, which notifies the coordinator only when a report arrives
                 and never produces periodic expiry notices
Directory: $HERDR_TEAM_HOME/reports, default ~/.cache/herdr-team/reports
"""
import argparse
import os
import re
import shutil
import sys
import time

REQUIRED = ("状态", "任务", "agent", "待决")
OPTIONAL = ("协调者", "会话", "来源")
NEEDS_USER = ("waiting", "blocked")


def parse(path):
    header, title = {}, ""
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.rstrip("\n")
            key, sep, value = line.partition(": ")
            if not title and sep and key in REQUIRED + OPTIONAL and key not in header:
                header[key] = value.strip()
            elif line.strip() and all(k in header for k in REQUIRED):
                title = line.strip().lstrip("#").strip()
                break
    return header, title


def describe(path, header, title, coordinator):
    if not all(k in header for k in REQUIRED):
        return f"[report] ? 格式不符 | {path}"
    pending = header["待决"] or "无"
    tag = "[需处理]" if header["状态"] in NEEDS_USER or pending != "无" else "[report]"
    note = "（未写协调者）" if coordinator and not header.get("协调者") else ""
    return f"{tag} {header['agent']} {header['状态']} 待决={pending}{note} | {title or '(无标题)'} | {path}"


def scan(directory, seen_path, coordinator):
    try:
        with open(seen_path, encoding="utf-8") as f:
            seen = set(f.read().split("\n"))
    except FileNotFoundError:
        seen = set()
    names = sorted(n for n in os.listdir(directory) if n.endswith(".md") and not n.startswith("."))
    printed = 0
    for name in names:
        if name in seen:
            continue
        path = os.path.join(directory, name)
        try:
            header, title = parse(path)
        except OSError as e:
            header, title, line = {}, "", f"[report] ? 读取失败 {e.strerror} | {path}"
        else:
            line = describe(path, header, title, coordinator)
        owner = header.get("协调者")
        if not (coordinator and owner and owner != coordinator):
            print(line, flush=True)
            printed += 1
        with open(seen_path, "a", encoding="utf-8") as f:
            f.write(name + "\n")
    return printed


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--coordinator", default="")
    ap.add_argument("--interval", type=float, default=30)
    ap.add_argument("--max-minutes", type=float, default=30)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--until-event", action="store_true")
    args = ap.parse_args()
    if args.coordinator and not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", args.coordinator):
        ap.error("--coordinator must be an agent name")
    home = os.environ.get("HERDR_TEAM_HOME") or os.path.expanduser("~/.cache/herdr-team")
    os.umask(0o077)
    directory = os.path.join(home, "reports")
    os.makedirs(directory, exist_ok=True)
    shared_seen = os.path.join(directory, ".seen")
    seen_path = os.path.join(directory, f".seen-{args.coordinator}") if args.coordinator else shared_seen
    if seen_path != shared_seen and not os.path.exists(seen_path) and os.path.exists(shared_seen):
        shutil.copyfile(shared_seen, seen_path)  # first filtered watch: keep what the shared watch already printed
    if args.until_event:
        # Background mode: no time limit and no expiry line; exit right after the first
        # scan that printed something, so the caller is notified only when a report arrives.
        while not scan(directory, seen_path, args.coordinator):
            time.sleep(args.interval)
        return 0
    deadline = time.monotonic() + args.max_minutes * 60
    while True:
        scan(directory, seen_path, args.coordinator)
        if args.once or time.monotonic() >= deadline:
            break
        time.sleep(min(args.interval, max(0.0, deadline - time.monotonic())))
    if not args.once:
        print(f"[watch] 已到 {args.max_minutes:g} 分钟上限，重新挂上 Monitor", flush=True)


if __name__ == "__main__":
    sys.exit(main())
