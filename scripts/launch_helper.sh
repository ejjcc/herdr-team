#!/usr/bin/env bash
# Start one helper in a background tab with a user-selected profile.
# Usage: launch_helper.sh <name> "<profile> [args...]" [brief]
set -euo pipefail

if [[ "${HERDR_ENV:-}" != 1 || -z "${HERDR_WORKSPACE_ID:-}" ]]; then
  echo "launch_helper.sh requires a Herdr workspace" >&2
  exit 1
fi

name="${1:-}"; profile="${2:-}"; task="${3:-}"
if [[ $# -gt 3 || -z "$profile" || ! "$name" =~ ^[a-z][a-z0-9_-]{0,31}$ ]]; then
  echo 'usage: launch_helper.sh <name> "<profile> [args...]" [brief]' >&2
  exit 2
fi

# Resolve the installed symlink before looking for the sibling helper.
script_path="${BASH_SOURCE[0]}"
while [[ -L "$script_path" ]]; do
  script_dir="$(cd -P -- "$(dirname -- "$script_path")" && pwd)"
  target="$(readlink "$script_path")"
  case "$target" in
    /*) script_path="$target" ;;
    *) script_path="$script_dir/$target" ;;
  esac
done
script_dir="$(cd -P -- "$(dirname -- "$script_path")" && pwd)"
start_helper="$script_dir/start_helper.sh"

tab="$(herdr tab create --workspace "$HERDR_WORKSPACE_ID" --cwd "$PWD" --label "$name" --no-focus)"
tab_id="$(jq -er '.result.tab.tab_id' <<<"$tab")"
pane="$(jq -er '.result.root_pane.pane_id' <<<"$tab")"

started="$("$start_helper" "$name" "$profile" "$pane")" || {
  rc=$?
  echo "launch_helper.sh: tab $tab_id left open for inspection (herdr pane read $pane); close it with: herdr tab close $tab_id" >&2
  exit "$rc"
}

state="$(jq -r '.agent_status' <<<"$started")"
dispatched=false
if [[ -n "$task" && ( "$state" == idle || "$state" == done ) ]]; then
  herdr agent prompt "$pane" "$task" >/dev/null
  dispatched=true
fi

jq -c --arg tab "$tab_id" --argjson dispatched "$dispatched" \
  '. + {tab_id:$tab, dispatched:$dispatched}' <<<"$started"
