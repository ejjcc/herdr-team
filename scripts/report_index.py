#!/usr/bin/env python3
"""Index worker reports by task and UTC timestamp without updating seen files."""
import argparse
from datetime import date, datetime
import glob
import html
import os
from pathlib import Path
import re
import sys

# Import only the parser; do not create bytecode or the watcher's seen files.
# python3 -I drops the script directory from sys.path, so add it explicitly.
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from watch_reports import REQUIRED, parse


def since_date(value):
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError("日期必须为 YYYY-MM-DD") from None


def markdown(value):
    return (html.escape(str(value), quote=False).replace("\\", "\\\\")
            .replace("|", "\\|").replace("\r", " ").replace("\n", "<br>"))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--task", default="", help="任务路径子串")
    ap.add_argument("--agent", default="", help="agent 名，精确匹配")
    ap.add_argument("--coordinator", default="", help="协调者名，精确匹配")
    ap.add_argument("--since", type=since_date, help="起始日期 YYYY-MM-DD（含当天，UTC）")
    args = ap.parse_args()
    home = os.environ.get("HERDR_TEAM_HOME") or os.path.expanduser("~/.cache/herdr-team")
    groups, invalid = {}, []
    for filename in sorted(glob.glob(os.path.join(home, "reports", "*.md"))):
        path = Path(filename)
        try:
            header, title = parse(path)
        except OSError as exc:
            invalid.append((path, f"读取失败：{exc.strerror}"))
            continue
        missing = [key for key in REQUIRED if key not in header]
        if missing:
            invalid.append((path, "缺少字段：" + "、".join(missing)))
            continue
        try:
            stamp_text = path.name.split("-", 1)[0]
            if not re.fullmatch(r"\d{8}T\d{6}Z", stamp_text):
                raise ValueError
            stamp = datetime.strptime(stamp_text, "%Y%m%dT%H%M%SZ")
        except ValueError:
            invalid.append((path, "文件名缺少有效 UTC 时间戳"))
            continue
        if args.task and args.task not in header["任务"]:
            continue
        if args.agent and args.agent != header["agent"]:
            continue
        if args.coordinator and args.coordinator != header.get("协调者"):
            continue
        if args.since and stamp.date() < args.since:
            continue
        groups.setdefault(header["任务"], []).append((path, stamp, header, title))

    for task in sorted(groups):
        print(f"## {markdown(task)}\n")
        print("| 时间 | agent | 状态 | 待决 | 协调者 | 会话 | 来源 | 标题 | 文件 |")
        print("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for path, stamp, header, title in groups[task]:
            values = [stamp.strftime("%Y-%m-%d %H:%M:%S UTC"), header["agent"],
                      header["状态"], header["待决"] or "无", header.get("协调者", ""),
                      header.get("会话", ""), header.get("来源", ""), title, path]
            print("| " + " | ".join(markdown(value) for value in values) + " |")
        print()
    if invalid:
        print("## 格式不符\n")
        print("| 文件 | 原因 |")
        print("| --- | --- |")
        for path, reason in invalid:
            print(f"| {markdown(path)} | {markdown(reason)} |")
        print()
    if not groups and not invalid:
        print("没有符合条件的报告。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
