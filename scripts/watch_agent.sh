#!/usr/bin/env bash
# Watch one Herdr worker for an L3 Monitor: print a line only on a state change or artifact signal.
#
# Usage: watch_agent.sh [--until-attention] <pane-id> [artifact-path]
#   --until-attention  exit 0 right after the first [需处理] or gone line; meant for a background
#                      shell command, which notifies the leader only when the worker needs attention
# Env:   WATCH_INTERVAL seconds between probes (default 30)
# Output, one line per event:
#   [agent] <pane> <name> <old>→<new>              first line uses "-" as the old state
#   [需处理] <pane> <name> <old>→<new> (<reason>)   blocked, or idle/done without a usable artifact
#   [artifact] <pane> <path> <event>               appeared / became non-empty / mtime updated
#   [agent] <pane> gone                            the pane has no agent any more; exit 0
# Other `herdr agent get` failures are retried silently.
set -uo pipefail

until_attention=0
if [[ "${1:-}" == --until-attention ]]; then until_attention=1; shift; fi
pane="${1:-}"; artifact="${2:-}"
interval="${WATCH_INTERVAL:-30}"
if [[ -z "$pane" ]]; then
  echo "usage: watch_agent.sh [--until-attention] <pane-id> [artifact-path]" >&2
  exit 2
fi

# Prints "<size> <mtime>" for an existing artifact, nothing otherwise (GNU stat first, then BSD).
artifact_stat() {
  [[ -e "$artifact" ]] || return 0
  stat -c '%s %Y' "$artifact" 2>/dev/null || stat -f '%z %m' "$artifact" 2>/dev/null
}

art_prev="$(if [[ -n "$artifact" ]]; then artifact_stat; fi)"
prev="-"
while :; do
  if [[ -n "$artifact" ]]; then
    art_now="$(artifact_stat)"
    if [[ "$art_now" != "$art_prev" && -n "$art_now" ]]; then
      size="${art_now%% *}"
      if [[ -z "$art_prev" ]]; then
        echo "[artifact] $pane $artifact appeared (${size} bytes)"
      elif [[ "${art_prev%% *}" == 0 && "$size" != 0 ]]; then
        echo "[artifact] $pane $artifact became non-empty (${size} bytes)"
      elif [[ "${art_now#* }" != "${art_prev#* }" ]]; then
        echo "[artifact] $pane $artifact mtime updated (${size} bytes)"
      fi
    fi
    art_prev="$art_now"
  fi

  if out="$(herdr agent get "$pane" 2>&1)"; then
    status="$(jq -r '.result.agent.agent_status // "unknown"' <<<"$out" 2>/dev/null || true)"
    name="$(jq -r '.result.agent.name // "-"' <<<"$out" 2>/dev/null || true)"
    if [[ -n "$status" && "$status" != "$prev" ]]; then
      reason=""
      if [[ "$status" == blocked ]]; then
        reason="blocked，读屏查看提示"
      elif [[ -n "$artifact" && ( "$status" == idle || "$status" == done ) ]]; then
        if [[ ! -e "$artifact" ]]; then
          reason="$status 但无产物"
        elif [[ ! -s "$artifact" ]]; then
          reason="$status 但产物为空"
        fi
      fi
      if [[ -n "$reason" ]]; then
        echo "[需处理] $pane $name ${prev}→${status} ($reason)"
        (( until_attention )) && exit 0
      else
        echo "[agent] $pane $name ${prev}→${status}"
      fi
      prev="$status"
    fi
  else
    code="$(jq -r '.error.code // empty' <<<"$out" 2>/dev/null || true)"
    if [[ "$code" == agent_not_found || "$code" == pane_not_found ]]; then
      echo "[agent] $pane gone"
      exit 0
    fi
  fi
  sleep "$interval"
done
