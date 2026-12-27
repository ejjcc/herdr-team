#!/usr/bin/env python3
"""Inspect launch settings after a Herdr restart. The default is a dry run.

Use --workspace ID and optionally repeat --pane ID. Only --apply may restart
a settled worker. Supply comma-separated, first-match rules via --profiles or
HERDR_TEAM_RESTORE_PROFILES, e.g. claude:*=claude,codex:*=codex.
An empty right side leaves a session for review. Otherwise unmatched sessions
use a recorded launch profile when available. Keep credentials out of profiles.
Exit 0 when resolved, 1 when review is needed, 2 for usage errors.
"""
import argparse
import fnmatch
import glob
import json
import os
import re
import shlex
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone

BASELINE_WINDOW = 50  # records before the restart that define the original setting
SAFE_PROFILE_CMD = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]*$")
SAFE_PROFILE_ARG = re.compile(r"^[A-Za-z0-9._/:=@+-]+$")
SENSITIVE_ARG = re.compile(r"^(?:--?)?(?:api[-_]?key|token|password|secret|access[-_]?token|auth[-_]?token)(?:=|$)|://[^/]*@", re.I)
AGY_CONVERSATION_RE = re.compile(r"agy\s+--conversation=([A-Za-z0-9_-]+)")


def herdr(*args):
    out = subprocess.run(["herdr", *args], capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError(f"herdr {' '.join(args)}: {out.stderr.strip()}")
    return json.loads(out.stdout) if out.stdout.strip().startswith("{") else out.stdout


def pane_processes(pane):
    info = herdr("pane", "process-info", "--pane", pane)["result"]["process_info"]
    return info.get("foreground_processes", [])


def agent_process(pane, kind, procs=None):
    if procs is None:
        procs = pane_processes(pane)
    for proc in procs:
        if os.path.basename(proc.get("argv0", "")) == kind:
            return proc
    return None


def process_start(pid):
    out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return datetime.strptime(out, "%a %b %d %H:%M:%S %Y").astimezone(timezone.utc) if out else None


def ts(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def flag_value(argv, *names):
    for i, word in enumerate(argv):
        for name in names:
            if word == name and i + 1 < len(argv):
                return argv[i + 1]
            if word.startswith(name + "="):
                return word.split("=", 1)[1]
    return None


def bare_model(model):
    if not model:
        return None
    name = model.rsplit("/", 1)[-1].strip()
    return name or None


def family(model):
    name = bare_model(model)
    return re.split(r"[-_.]", name.lower(), maxsplit=1)[0] if name else None


def is_safe_profile(profile):
    words = (profile or "").split()
    if not words or not SAFE_PROFILE_CMD.match(words[0]):
        return False
    return all(SAFE_PROFILE_ARG.fullmatch(w) and not SENSITIVE_ARG.search(w) for w in words[1:])


def recorded_launch_profile(session_id, harness, pane_id=None, log_path=None):
    if not session_id and not pane_id:
        return None
    if log_path is None:
        home = os.environ.get("HERDR_TEAM_HOME") or os.path.expanduser("~/.cache/herdr-team")
        log_path = os.path.join(os.path.expanduser(home), "launch-profiles.jsonl")
    if not os.path.isfile(log_path):
        return None
    by_session = None
    by_pane = None
    try:
        with open(log_path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                if (not session_id or session_id not in line) and (not pane_id or pane_id not in line):
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("agent") != harness:
                    continue
                prof = (rec.get("profile") or "").strip()
                if not is_safe_profile(prof):
                    continue
                if session_id and rec.get("session") == session_id:
                    by_session = prof
                if pane_id and not session_id and rec.get("pane_id") == pane_id:
                    by_pane = prof
    except OSError:
        return None
    return by_session if by_session is not None else by_pane


def normalize_agy_profile(profile):
    words = (profile or "").split()
    if not words:
        return ""
    cleaned = []
    i = 0
    while i < len(words):
        w = words[i]
        if w == "--conversation":
            i += 2
            continue
        if w.startswith("--conversation=") or w in ("--continue", "-c"):
            i += 1
            continue
        cleaned.append(w)
        i += 1
    return " ".join(cleaned)


def build_agy_resume_command(profile, session_id):
    base = normalize_agy_profile(profile)
    words = base.split()
    if not words:
        return None
    if session_id:
        return f"{base} --conversation {shlex.quote(session_id)}"
    return f"{base} --continue"


def original_profile(profile_map, kind, model, session_id, requested=None, pane=None):
    profile = resolve_profile(profile_map, kind, model, requested)
    if profile is None:
        profile = recorded_launch_profile(session_id, kind, pane_id=pane)
    if not profile:
        return profile
    if not is_safe_profile(profile):
        return None
    words = profile.split()
    if kind != "agy" and any(w in {"resume", "-r", "--resume", "--continue"} or
                             w.startswith("--resume=") for w in words):
        return None
    explicit = flag_value(words, "-m", "--model")
    if kind != "agy" and explicit and bare_model(explicit) not in {bare_model(model), bare_model(requested)}:
        return None
    return " ".join(words)


def build_codex_resume_command(profile, model, effort, tid):
    words = profile.split()
    if not words or not tid or not model:
        return None
    if not flag_value(words, "-m", "--model") and bare_model(model) not in [bare_model(w) for w in words[1:]]:
        words.extend(["-m", model])
    if effort and not any("model_reasoning_effort=" in w for w in words):
        words.extend(["-c", f"model_reasoning_effort={effort}"])
    return shlex.join(words + ["resume", tid])


def scan_jsonl(path, keep):
    """Yield parsed records whose raw line contains one of the `keep` substrings."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if any(k in line for k in keep):
                try:
                    yield json.loads(line)
                except ValueError:
                    continue


def majority(values):
    """Most common of the last BASELINE_WINDOW values. A wrong resume leaves only a
    short run of deviating records, so it cannot outvote the original setting."""
    recent = values[-BASELINE_WINDOW:]
    return Counter(recent).most_common(1)[0][0] if recent else None


def claude_history(session_id, started):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", session_id):
        return None
    paths = glob.glob(os.path.expanduser(f"~/.claude/projects/*/{session_id}.jsonl"))
    if not paths:
        return None
    before = {"permission": [], "model": [], "requested_model": []}
    after = {}
    for rec in scan_jsonl(paths[0], ('"permissionMode"', '"model"')):
        when = ts(rec.get("timestamp"))
        if not when:
            continue
        is_assistant = rec.get("type") == "assistant"
        model = (rec.get("message") or {}).get("model") if is_assistant else None
        model = model if model and not model.startswith("<") else None
        req_model = rec.get("requestedModel") if is_assistant else None
        req_model = req_model if req_model and not req_model.startswith("<") else None
        if started is None or when < started:
            if rec.get("permissionMode"):
                before["permission"].append(rec["permissionMode"])
            if model:
                before["model"].append(model)
            if req_model:
                before["requested_model"].append(req_model)
        else:
            if rec.get("permissionMode"):
                after["permission"] = rec["permissionMode"]
            if model:
                after["model"] = model
    base = {k: majority(v) for k, v in before.items() if v}
    return {"transcript": paths[0], "before": base, "after": after}


def codex_history(thread_id, started):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", thread_id):
        return None
    paths = glob.glob(os.path.expanduser(f"~/.codex/sessions/*/*/*/rollout-*{thread_id}.jsonl"))
    if not paths:
        return None
    contexts = []
    for rec in scan_jsonl(paths[0], ('"turn_context"',)):
        when = ts(rec.get("timestamp"))
        if rec.get("type") != "turn_context" or (started and when and when >= started):
            continue
        p = rec.get("payload", {})
        sandbox = p.get("sandbox_policy")
        contexts.append((p.get("model"), p.get("effort") or p.get("reasoning_effort"), p.get("approval_policy"),
                         sandbox.get("type") if isinstance(sandbox, dict) else sandbox))
    base = majority(contexts)
    before = dict(zip(("model", "effort", "approval", "sandbox"), base)) if base else {}
    return {"transcript": paths[0], "before": before}


def resolve_profile(profile_map, harness, model, requested_model=None):
    candidates = []
    for m in (model, bare_model(model), requested_model):
        if m and m not in candidates:
            candidates.append(m)
    if not candidates:
        candidates = [""]
    for entry in filter(None, (e.strip() for e in profile_map.split(","))):
        pattern, sep, profile = entry.partition("=")
        h, _, glob_ = pattern.partition(":")
        if sep and h == harness and any(fnmatch.fnmatch(m, glob_ or "*") for m in candidates):
            return profile.strip()
    return None


def inspect_claude(agent, proc, started, profile_map):
    argv = proc["argv"]
    sid = (agent.get("agent_session") or {}).get("value") or flag_value(argv, "--resume", "-r")
    row = {"session": sid}
    hist = claude_history(sid, started) if sid else None
    if not hist:
        row.update(verdict="unknown_original", reason="session transcript not found")
        return row
    if not hist["before"]:
        row.update(verdict="consistent", reason="no history before the current process started; nothing to restore")
        return row
    base, after = hist["before"], hist["after"]
    row["original"] = {"model": base.get("model"), "permission": base.get("permission")}
    requested = flag_value(argv, "--model")
    current_model = after.get("model") or requested or "default"
    current_perm = after.get("permission") or flag_value(argv, "--permission-mode")
    row["current"] = {"model": current_model, "permission": current_perm}
    issues = []
    if base.get("permission") and current_perm and current_perm != base["permission"]:
        issues.append("permission")
    # Gateways may answer under a different id than the requested alias, so compare
    # exact ids only transcript-to-transcript; otherwise compare model families.
    base_model = base.get("model")
    if base_model and after.get("model"):
        if bare_model(after["model"]) != bare_model(base_model):
            issues.append("model")
    elif base_model and requested and family(base_model) != family(requested):
        issues.append("model")
    if not issues:
        if base_model and not after.get("model") and not requested:
            row.update(verdict="skipped", reason="current model not reported; verify in the pane")
        else:
            row["verdict"] = "consistent"
        return row
    profile = original_profile(profile_map, "claude", base_model, sid, base.get("requested_model"))
    row.update(verdict="drifted", drift=issues, profile=profile)
    if profile:
        words = profile.split()
        model = base.get("requested_model") or base_model
        if model and not flag_value(words, "--model") and model not in words:
            words.extend(["--model", model])
        row["command"] = shlex.join(words + ["--resume", sid])
    return row


def inspect_codex(agent, proc, started, profile_map):
    argv = proc["argv"]
    tid = (agent.get("agent_session") or {}).get("value")
    if not tid and "resume" in argv:
        i = argv.index("resume")
        tid = argv[i + 1] if i + 1 < len(argv) else None
    row = {"session": tid}
    hist = codex_history(tid, started) if tid else None
    if not hist:
        row.update(verdict="unknown_original", reason="thread id or rollout not found")
        return row
    if not hist["before"]:
        row.update(verdict="consistent", reason="no history before the current process started; nothing to restore")
        return row
    base = hist["before"]
    row["original"] = {k: base.get(k) for k in ("model", "effort", "approval", "sandbox")}
    effort = None
    cfg_approval = None
    cfg_sandbox = None
    for i, word in enumerate(argv):
        if word in ("-c", "--config") and i + 1 < len(argv):
            val = argv[i + 1]
            if val.startswith("model_reasoning_effort="):
                effort = val.split("=", 1)[1].strip("'\"")
            elif val.startswith("approval_policy="):
                cfg_approval = val.split("=", 1)[1].strip("'\"")
            elif val.startswith("sandbox_mode="):
                cfg_sandbox = val.split("=", 1)[1].strip("'\"")
    current = {
        "model": flag_value(argv, "-m", "--model"),
        "effort": effort,
        "approval": flag_value(argv, "-a", "--ask-for-approval") or cfg_approval,
        "sandbox": flag_value(argv, "-s", "--sandbox") or cfg_sandbox,
    }
    row["current"] = current
    issues = []
    if any(base.get(k) and current[k] and current[k] != base[k] for k in ("approval", "sandbox")):
        issues.append("permission")
    if current["model"] != base.get("model"):
        issues.append("model")
    if base.get("effort") and current["effort"] != base.get("effort"):
        issues.append("effort")
    if not issues:
        row["verdict"] = "consistent"
        return row
    profile = original_profile(profile_map, "codex", base.get("model"), tid)
    row.update(verdict="drifted", drift=issues, profile=profile)
    if profile:
        cmd_str = build_codex_resume_command(profile, base.get("model"), base.get("effort"), tid)
        if cmd_str:
            row["command"] = cmd_str
    return row


def inspect_agy(agent, proc, profile_map):
    argv = proc["argv"]
    sid = (agent.get("agent_session") or {}).get("value") or flag_value(argv, "--conversation")
    current_model = flag_value(argv, "--model")
    row = {"session": sid, "current": {"model": current_model}}
    profile = original_profile(profile_map, "agy", current_model, sid, pane=agent.get("pane_id"))
    if not profile:
        row.update(verdict="skipped", reason="no matching launch profile")
        return row
    expected = normalize_agy_profile(profile)
    words = expected.split()
    model = flag_value(words, "--model")
    row["original"] = {"profile": expected}
    issues = []
    if model and bare_model(current_model) != bare_model(model):
        issues.append("model")
    if not model:
        row.update(verdict="skipped", reason="no explicit model to compare")
        return row
    if not issues:
        row["verdict"] = "consistent"
        return row
    row.update(verdict="drifted", drift=issues, profile=expected,
               command=build_agy_resume_command(expected, sid))
    return row


def wait_for(predicate, timeout, interval=2):
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(interval)
    return None


def restart(row, kind):
    pane = row["pane_id"]
    live = herdr("agent", "get", pane)["result"]["agent"]
    current_session = (live.get("agent_session") or {}).get("value")
    if (live.get("agent_status") not in ("idle", "done") or live.get("agent") != kind
            or (current_session and current_session != row.get("session"))
            or live.get("workspace_id") != row["workspace_id"]):
        return "target changed since inspection; run a new dry run"
    herdr("pane", "run", pane, "/exit")
    if not wait_for(lambda: agent_process(pane, kind) is None, 30):
        return "agent did not exit after /exit"
    command = row["command"]
    if kind == "agy" and not row.get("session") and " --continue" in command:
        try:
            screen = herdr("pane", "read", pane, "--source", "recent-unwrapped", "--lines", "10")
            text = screen if isinstance(screen, str) else json.dumps(screen)
            matches = AGY_CONVERSATION_RE.findall(text)
            if matches:
                command = command.replace(" --continue", f" --conversation {shlex.quote(matches[-1])}", 1)
                row["command"] = command
                row["session"] = matches[-1]
        except RuntimeError:
            pass
        if not row.get("session"):
            return "conversation id missing after exit; resume manually"
    herdr("pane", "run", pane, command)

    def ready():
        pane_info = next((p for p in herdr("pane", "list")["result"]["panes"] if p["pane_id"] == pane), {})
        return pane_info.get("agent") == kind and pane_info.get("agent_status") in ("idle", "done", "blocked")

    if not wait_for(ready, 90):
        return "agent not detected within 90s; read the pane"
    target = herdr("agent", "get", pane)["result"]["agent"]
    if target.get("agent_status") == "blocked":
        return "agent is blocked after resume; inspect before continuing"
    resumed = (target.get("agent_session") or {}).get("value")
    if row.get("session") and resumed and resumed != row["session"]:
        return "resumed a different session; inspect the pane"
    if row.get("name"):
        herdr("agent", "rename", pane, row["name"])
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", default=os.environ.get("HERDR_WORKSPACE_ID"))
    ap.add_argument("--pane", action="append", help="limit to these pane ids (repeatable)")
    ap.add_argument("--profiles", default=os.environ.get("HERDR_TEAM_RESTORE_PROFILES", ""))
    ap.add_argument("--apply", action="store_true", help="restart drifted idle/done agents")
    ap.add_argument("--dry-run", action="store_true", help="report only (default)")
    args = ap.parse_args()
    if not args.workspace:
        ap.error("no workspace: pass --workspace or run inside Herdr")
    if args.apply and args.dry_run:
        ap.error("--apply and --dry-run are exclusive")

    if args.apply and (os.environ.get("HERDR_ENV") != "1" or not os.environ.get("HERDR_PANE_ID")):
        ap.error("--apply requires a Herdr-managed pane")
    agents = herdr("api", "snapshot")["result"]["snapshot"]["agents"]
    names = {a["pane_id"]: a.get("name") for a in herdr("agent", "list")["result"]["agents"]}
    self_pane = os.environ.get("HERDR_PANE_ID")
    pending = 0
    for agent in agents:
        pane = agent["pane_id"]
        if agent.get("workspace_id") != args.workspace or (args.pane and pane not in args.pane):
            continue
        kind = agent.get("agent")
        row = {"workspace_id": args.workspace, "pane_id": pane, "name": names.get(pane), "harness": kind, "status": agent.get("agent_status")}
        procs = pane_processes(pane) if kind in ("claude", "codex", "agy") else []
        proc = agent_process(pane, kind, procs=procs) if kind in ("claude", "codex", "agy") else None
        if not proc:
            row.update(verdict="skipped", reason=f"no {kind} process to compare (unsupported harness or not running)")
        elif kind == "agy":
            row.update(inspect_agy(agent, proc, args.profiles))
        else:
            started = process_start(proc["pid"])
            inspect = inspect_claude if kind == "claude" else inspect_codex
            row.update(inspect(agent, proc, started, args.profiles))
        if row.get("verdict") == "drifted":
            if not row.get("profile") or not row.get("command"):
                row["action"] = "leader: no profile matches; pass --profiles (see list_profiles.sh)"
            elif pane == self_pane:
                row["action"] = "leader: this is the calling pane; restart it by hand"
            elif row["status"] not in ("idle", "done"):
                row["action"] = f"wait: agent is {row['status']}; rerun when it settles" if row["status"] == "working" \
                    else f"leader: agent is {row['status']}"
            elif args.apply:
                error = restart(row, kind)
                row["action"] = f"failed: {error}" if error else "restored"
            else:
                row["action"] = "would run: " + row["command"]
        if row.get("verdict") in ("drifted", "unknown_original") and row.get("action") != "restored":
            pending += 1
        print(json.dumps(row, ensure_ascii=False, default=str))
    return 1 if pending else 0


if __name__ == "__main__":
    sys.exit(main())
