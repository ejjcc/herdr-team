#!/bin/bash
# Write one worker report into the herdr-team report directory
# ($HERDR_TEAM_HOME/reports, default ~/.cache/herdr-team/reports).
# The coordinator watches that directory with watch_reports.py; workers never prompt its pane,
# because the user types there. The file appears in one rename, so a watcher never reads half of it.
# Usage: report.sh --status <progress|waiting|ready|blocked|failed|dropped> --task <brief path>
#                  --agent <name> --title "<one-line conclusion>" [--pending "<one question>"]
#                  [--coordinator <name>] [--session <id>] [--source "<text>"] [<body-file>|-]
#   --pending      one open question; defaults to the no-decision marker
#   --coordinator  agent name of the coordinator the report is for (the one who dispatched the brief);
#                  several coordinators share the directory and each watches only its own
#   --session      producing session; default: this Herdr pane's agent_session.value,
#                  then CLAUDE_CODE_SESSION_ID; Herdr lookup is silent and limited to 5 seconds
#   --source       optional one-line task source, e.g. "user" or "coordinator"
#   body       evidence paths and short notes; omitted means title only
# Output: path of the written report
# Exit:   0 ok, 2 usage
set -euo pipefail
umask 077

dir="${HERDR_TEAM_HOME:-$HOME/.cache/herdr-team}/reports"

usage() {
  echo 'usage: report.sh --status <progress|waiting|ready|blocked|failed|dropped> --task <path> --agent <name> --title "<text>" [--pending "<text>"] [--coordinator <name>] [--session <id>] [--source "<text>"] [<body-file>|-]' >&2
  exit 2
}

status="" task="" agent="" title="" pending="无" coordinator="" session="" source="" body_arg=""
session_given=0
while [ $# -gt 0 ]; do
  case "$1" in
    --status|--task|--agent|--title|--pending|--coordinator|--session|--source)
      [ $# -ge 2 ] || usage
      case "$1" in
        --status) status="$2" ;; --task) task="$2" ;; --agent) agent="$2" ;;
        --title) title="$2" ;; --pending) pending="$2" ;; --coordinator) coordinator="$2" ;;
        --session) session="$2"; session_given=1 ;; --source) source="$2" ;;
      esac
      shift 2 ;;
    -h|--help) usage ;;
    *) [ -z "$body_arg" ] || usage; body_arg="$1"; shift ;;
  esac
done
case "$status" in progress|waiting|ready|blocked|failed|dropped) ;; *) echo "invalid status: ${status:-<empty>}" >&2; usage ;; esac
[ -n "$task" ] && [ -n "$agent" ] && [ -n "$title" ] || usage
[ -n "$pending" ] || pending="无"
if [ "$session_given" -eq 0 ]; then
  if [ -n "${HERDR_PANE_ID:-}" ]; then
    session="$(python3 -I - 2>/dev/null <<'PY'
import json
import os
import subprocess

try:
    result = subprocess.run(
        ["herdr", "agent", "list"], stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True, timeout=5, check=True,
    )
    data = json.loads(result.stdout)
    if isinstance(data, dict):
        data = data.get("result", data)
    agents = data.get("agents", []) if isinstance(data, dict) else data
    if isinstance(agents, list):
        for agent in agents:
            if not isinstance(agent, dict) or agent.get("pane_id") != os.environ["HERDR_PANE_ID"]:
                continue
            session = agent.get("agent_session")
            value = session.get("value") if isinstance(session, dict) else None
            if isinstance(value, str) and value:
                print(value, end="")
                break
except (OSError, ValueError, subprocess.SubprocessError):
    pass
PY
)" || session=""
  fi
  [ -n "$session" ] || session="${CLAUDE_CODE_SESSION_ID:-}"
fi
for v in "$task" "$agent" "$title" "$pending" "$coordinator" "$session" "$source"; do
  case "$v" in *$'\n'*|*$'\r'*) echo "header values must be one line" >&2; exit 2 ;; esac
done
body=""
if [ "$body_arg" = "-" ]; then
  body="$(cat)"
elif [ -n "$body_arg" ]; then
  [ -f "$body_arg" ] || { echo "body file not found: $body_arg" >&2; exit 2; }
  body="$(cat "$body_arg")"
fi

mkdir -p "$dir"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
slug="$(python3 -I -c 'import re,sys; s=re.sub(r"[^\w]+","-",sys.argv[1]).strip("-")[:40]; print(s or "report")' "$title")"
safe_agent="$(python3 -I -c 'import re,sys; print(re.sub(r"[^\w-]+","-",sys.argv[1]).strip("-")[:32] or "agent")' "$agent")"
name="$stamp-$safe_agent-$slug.md"
n=2
while [ -e "$dir/$name" ]; do name="$stamp-$safe_agent-$slug-$n.md"; n=$((n + 1)); done

tmp="$(mktemp "$dir/.report.XXXXXX")"
{
  printf '状态: %s\n任务: %s\nagent: %s\n待决: %s\n' "$status" "$task" "$agent" "$pending"
  [ -z "$coordinator" ] || printf '协调者: %s\n' "$coordinator"
  [ -z "$session" ] || printf '会话: %s\n' "$session"
  [ -z "$source" ] || printf '来源: %s\n' "$source"
  printf '\n# %s\n' "$title"
  [ -z "$body" ] || printf '\n%s\n' "$body"
} >"$tmp"
mv "$tmp" "$dir/$name"
echo "$dir/$name"
