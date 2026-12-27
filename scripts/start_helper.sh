#!/usr/bin/env bash
# Start a named helper agent in an existing Herdr pane through a launch profile.
#
# A launch profile is a command name in the user's interactive shell: usually an
# alias that carries the model environment and permission flags, or a plain
# agent executable, optionally followed by plain arguments. `herdr agent start
# --kind` cannot carry alias environment variables, so helpers start through the
# profile instead.
#
# Folder trust automation requires explicit opt-in and a readable exclusion file.
# Unknown prompts stay blocked for the leader.
#
# Usage: start_helper.sh <name> "<profile> [args...]" <pane-id> [timeout-seconds]
# Output: one JSON object {name, profile, pane_id, agent, agent_status, trust}
#         trust: null, or the trust_prompt.py decision when a trust prompt was met
# Exit:   2 usage / invalid name, 3 profile not found, 4 agent not detected
set -euo pipefail
umask 077

name="${1:-}"; profile="${2:-}"; pane="${3:-}"; timeout="${4:-90}"

if [[ -z "$name" || -z "$profile" || -z "$pane" ]]; then
  echo "usage: start_helper.sh <name> <profile> <pane-id> [timeout-seconds]" >&2
  [[ -z "$profile" ]] && echo "no profile given: the role variable is unset; pick one from list_profiles.sh" >&2
  exit 2
fi
if ! [[ "$name" =~ ^[a-z][a-z0-9_-]{0,31}$ ]]; then
  echo "invalid agent name: $name (must match [a-z][a-z0-9_-]{0,31})" >&2
  exit 2
fi
# A profile may carry plain arguments, e.g. a launcher taking a model name: "<launcher> <model>".
if [[ "$profile" == *$'\n'* || "$profile" == *$'\r'* ]]; then
  echo "profile must fit on one line" >&2
  exit 2
fi
read -r -a words <<<"$profile"
command_name="${words[0]:-}"
if ! [[ "$command_name" =~ ^[A-Za-z0-9_][A-Za-z0-9_-]*$ ]]; then
  echo "invalid profile name" >&2
  exit 2
fi
sensitive='^(-{1,2})?(api[-_]?key|token|password|secret|access[-_]?token|auth[-_]?token)(=|$)|://[^/]*@'
shopt -s nocasematch
for ((i = 1; i < ${#words[@]}; i++)); do
  if [[ "${words[i]}" =~ $sensitive ]]; then
    echo "keep credentials out of launch profiles" >&2
    exit 2
  fi
  if ! [[ "${words[i]}" =~ ^[A-Za-z0-9._/:=@+-]+$ ]]; then
    echo "invalid profile argument" >&2
    exit 2
  fi
done
shopt -u nocasematch

# Resolve in the user's interactive shell so aliases and functions count.
# `type` prints alias definitions, which can embed tokens: discard its output.
shell="${SHELL:-/bin/sh}"
if ! "$shell" -ic "type $command_name" >/dev/null 2>&1; then
  echo "launch profile '$command_name' is not an alias, function, or command in $shell on this device" >&2
  exit 3
fi

herdr pane run "$pane" "${words[*]}" >/dev/null

probe() {
  info="$(herdr pane list | jq -c --arg p "$pane" '.result.panes[] | select(.pane_id==$p)' 2>/dev/null || true)"
  agent="$(jq -r '.agent // empty' <<<"$info")"
  status="$(jq -r '.agent_status // empty' <<<"$info")"
}

deadline=$((SECONDS + timeout))
agent=""; status=""
while (( SECONDS < deadline )); do
  probe
  # blocked: the helper opened on a prompt (folder trust, approval) for the leader to handle
  if [[ -n "$agent" && ( "$status" == "idle" || "$status" == "done" || "$status" == "blocked" ) ]]; then
    break
  fi
  sleep 2
done

if [[ -z "$agent" ]]; then
  echo "no agent detected in $pane after ${timeout}s; read the pane before retrying" >&2
  exit 4
fi

trust="null"
if [[ "$status" == "blocked" && "${HERDR_TEAM_AUTO_TRUST:-0}" == 1 ]]; then
  trust_py="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/trust_prompt.py"
  blacklist="${HERDR_TEAM_CONFIG:-$HOME/.config/herdr-team}/trust-blacklist"
  decide() {
    herdr agent read "$pane" --source visible 2>/dev/null \
      | python3 -I "$trust_py" decide --blacklist "$blacklist" 2>/dev/null || true
  }
  field() { jq -r --arg k "$1" '.[$k] // empty' <<<"$decision" 2>/dev/null || true; }

  decision="$(decide)"
  if [[ -z "$(field action)" ]]; then
    echo "$pane is blocked and the prompt could not be classified; kept blocked, read the pane" >&2
  elif [[ "$(field action)" == "none" ]]; then
    echo "$pane is blocked on a prompt that is not a folder trust prompt; read the pane" >&2
  else
    # Follow next_key until Enter answers the prompt: at most 3 keys, one prompt per start.
    keys=0; entered=0
    while [[ "$(field action)" == "trust" ]] && (( keys < 3 )); do
      key="$(field next_key)"
      herdr pane send-keys "$pane" "$(tr '[:upper:]' '[:lower:]' <<<"$key")" >/dev/null || break
      keys=$((keys + 1))
      sleep 1
      if [[ "$key" == "Enter" ]]; then entered=1; break; fi
      decision="$(decide)"
    done
    trust="$(jq -c . <<<"$decision" 2>/dev/null || echo null)"

    if (( entered )); then
      deadline=$((SECONDS + 30))
      while (( SECONDS < deadline )); do
        probe
        [[ -n "$agent" && ( "$status" == "idle" || "$status" == "done" ) ]] && break
        # A blocked status right after Enter may still show the trust prompt being dismissed;
        # stop early only when the agent is blocked on a different prompt.
        [[ -n "$agent" && "$status" == "blocked" && "$(decision="$(decide)"; field action)" == "none" ]] && break
        sleep 2
      done
      if [[ -z "$agent" ]]; then
        echo "auto-trusted $(field target) but no agent is detected in $pane any more; read the pane" >&2
        exit 4
      fi
      echo "auto-trusted $(field target) ($(field kind)); $pane is now $status" >&2
    elif [[ "$(field action)" == "excluded" ]]; then
      echo "folder trust prompt for $(field target) kept blocked: blacklisted by rule '$(field rule)'" >&2
    elif [[ "$(field action)" == "trust" ]]; then
      echo "folder trust prompt for $(field target) kept blocked: trust option not reached after $keys keys" >&2
    else
      echo "folder trust prompt kept blocked after $keys key(s): $(field reason)" >&2
    fi
  fi
fi

herdr agent rename "$pane" "$name" >/dev/null
session_id="$(jq -r '.agent_session.value // empty' <<<"$info" 2>/dev/null || true)"
if [[ -z "$session_id" ]]; then
  for ((i = 1; i < ${#words[@]}; i++)); do
    case "${words[i]}" in
      --conversation=*)
        session_id="${words[i]#--conversation=}"
        break
        ;;
      --conversation)
        if (( i + 1 < ${#words[@]} )); then
          session_id="${words[i+1]}"
        fi
        break
        ;;
    esac
  done
fi
if [[ -n "$session_id" || "$agent" == "agy" ]]; then
  {
    profile_log_dir="${HERDR_TEAM_HOME:-$HOME/.cache/herdr-team}"
    mkdir -p "$profile_log_dir"
    profile_log="$profile_log_dir/launch-profiles.jsonl"
    (jq -cn --arg ts "$(date -u +%Y-%m-%dT%H:%M:%SZ)" --arg pane "$pane" \
      --arg session "$session_id" --arg agent "$agent" --arg profile "${words[*]}" \
      '{ts:$ts, pane_id:$pane, session:$session, agent:$agent, profile:$profile}' >>"$profile_log")
  } 2>/dev/null || true
fi
jq -cn --arg name "$name" --arg profile "$profile" --arg pane "$pane" \
  --arg agent "$agent" --arg status "$status" --argjson trust "$trust" \
  '{name:$name, profile:$profile, pane_id:$pane, agent:$agent, agent_status:$status, trust:$trust}'
