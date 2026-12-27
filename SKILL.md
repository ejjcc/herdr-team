---
name: herdr-team
description: 'Coordinate coding agents in Herdr. Use when the user requests a workspace patrol, dispatch to workers, L1–L3 coordination, report collection, unblocking, recovery after a restart, or cleanup of Herdr tabs, panes and worktrees. Limit the task to the current workspace unless the user names another agent or authorizes another workspace. Skip ordinary single-agent work.'
metadata:
  version: 2.0.0
---

# Herdr Team

The **leader** resolves scope, dispatches work and verifies results. A **worker** is any agent receiving a task. A **helper** is a worker this orchestration started. Track which tabs and worktrees belong to this task so cleanup can leave other sessions intact.

## Preflight and scope

1. Check `test "${HERDR_ENV:-}" = 1` and confirm `HERDR_WORKSPACE_ID` and `HERDR_PANE_ID` are available. Stop outside a managed pane. Use the installed `herdr --skill` and command help for syntax.
2. Identify the requested action. A status request is read-only. Use [Patrol](references/workflows.md#patrol) to inspect live state without prompting, naming, starting or closing anything.
3. Default to the caller's workspace. The user can grant access to one agent by name or pane ID for this task, or to a workspace by ID, label or number. Resolve labels with `herdr workspace list`. An explicit fleet-wide request covers the session. Never infer additional scope from a matching name or an earlier conversation.
4. Scope every inventory, read, prompt and cleanup operation. Use `herdr pane list --workspace "$ws"` and `herdr tab list --workspace "$ws"`. Filter `herdr agent list` JSON by `.workspace_id` before displaying results. For an individual grant, filter to that agent alone. Resolve ambiguity before acting.
5. Read actual IDs from JSON. Include the workspace ID, label and source of authorization in the report.

## Addressing and state

Use agent commands for recognized workers. Use pane commands for terminal processes and shell input. Check the live tab label and agent name before assigning a new task. Choose a unique name matching `[a-z][a-z0-9_-]{0,31}`, such as `api-review`. Rename a worker with `herdr agent rename <pane-id> <name>` and update its task label with `herdr tab rename <tab-id> "<label>"` when authorized. Reuse the existing name for a continuation.

A tab label is display text. Address prompts by agent name or pane ID. Use pane IDs for watches and waits because a rename can break a wait addressed by the old name. Never prompt a pane where a person types, including a coordinator's pane.

| State | Action |
| --- | --- |
| `working` | Leave the worker running unless cancellation is authorized. |
| `blocked` | Read the visible prompt. Follow [Unblock](references/workflows.md#unblock). |
| `idle`, `done` | Check the latest result and expected artifact before reuse. |
| `unknown` | [Diagnose the state](references/monitoring.md#diagnosing-unknown) before sending input. |

## Launching helpers

Choose a profile in this order. Use the user's explicit selection, then the role variable, then discovery with `scripts/list_profiles.sh`. If discovery returns one suitable candidate, use it and report the choice. If several are suitable, ask once. A profile is a command or shell alias with optional plain arguments, passed as one quoted string. Never print alias definitions or put credentials in arguments. Preserve the user's configured permission mode.

| Role | Variable | Verification |
| --- | --- | --- |
| Executor | `HERDR_TEAM_EXECUTOR_PROFILE` | For research, commands, edits and tests, check the artifact, diff and exit status. |
| Writer | `HERDR_TEAM_WRITER_PROFILE` | For documents and summaries, provide verified sources, structure and limits. Check the full text against the evidence. |

Give each helper a background tab in the scoped workspace. Keep at most two panes in the leader's tab. To launch in the caller's workspace, run `scripts/launch_helper.sh <name> "<profile>" [brief]`. It returns the tab, pane, state and `dispatched` flag. A blocked or busy helper receives no brief. For an existing empty pane, use `scripts/start_helper.sh <name> "<profile>" <pane-id>`. Read the [dispatch workflow](references/workflows.md#dispatch-and-collect) before sending work.

### Folder trust

Leave approvals and trust prompts for the user unless the current task already grants that exact decision. A user may explicitly enable automated folder trust for new helpers with `HERDR_TEAM_AUTO_TRUST=1` and a readable `${HERDR_TEAM_CONFIG:-$HOME/.config/herdr-team}/trust-blacklist`. Never enable it on the user's behalf.

With this option, an empty exclusion file allows **every** recognized folder. Each non-comment line excludes an absolute path or a path starting with `~/`. A trailing `/**` excludes descendants too. An ancestor of any excluded path is also excluded. The parser checks the effective repository root, resolves symlinks and verifies the highlighted option. Missing or invalid rules, ambiguous screens and unrelated prompts stay blocked. Inspect `trust` in the result before continuing.

## Dispatch and verification

- State the objective, read and write boundaries, verification command, return path and restrictions on external actions in each [brief](references/workflows.md#submit-bounded-work). Every worker inherits the parent task's authorization limits.
- Allow at most one writer per checkout. Give parallel writers separate Git worktrees and branches. Reviewers may share a checkout read-only. Preserve unrelated changes and stage only files owned by the task.
- Attach a [background watch](references/monitoring.md#background-watch) to each worker. Check that the expected artifact exists, is non-empty and was updated after dispatch. Verify important claims outside the transcript. A quiet terminal alone proves nothing.
- For high-impact changes or a requested cross-check, seek independent review using a different underlying model when available. Report limitations and disagreements with evidence. The leader makes the final assessment.
- When changing a launcher, keep the same client and resume the original session where supported. Check the session ID, live model and permissions. If a different client is required, hand off verified progress and remaining work explicitly.

## Layered teams

Use [L1–L3 coordination](references/team-hierarchy.md) when the user requests a layered team or report-based handoffs. L3 coordinates and checks decisions, L2 handles complex tasks, and L1 handles routine work. Keep project decisions with the project and personal configuration local.

At coordinator startup, after compaction and on resume, verify the coordinator name and run `scripts/watch_reports.py --coordinator <name> --until-event` in the background. Restart the watch after processing each batch. Each worker writes a report using `scripts/report.sh --coordinator <name>` with the status, task, agent and title specified in its brief. For read-only summaries use `scripts/report_index.py`. Keep the individual worker watches active until collection.

## Recovery and cleanup

- After a Herdr restart, inspect session drift with `scripts/restore_after_restart.py --workspace <id> --dry-run`. Use the [recovery procedure](references/restart-restore.md) before any authorized `--apply`. Never restart the calling pane or interrupt active work.
- Keep helpers available for follow-ups and pending decisions. Follow [Cleanup](references/workflows.md#cleanup) once the goal is complete. Only close tabs created by this orchestration or explicitly named for closure by the user. Never stop the Herdr server as cleanup.

## Reporting

Use the user's language. Start with the scope and outcome. For multiple workers, show the visible tab label, agent name if different, current state, verified result, blocker and next action. Separate worker claims from independent checks. Avoid exposing session IDs, private paths or transcript content unless needed for the user's next action.
