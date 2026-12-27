# Restore agents after a Herdr restart

A restart can reopen a session with a plain executable and lose the original launcher, model or permission settings. Use the installed Herdr CLI to confirm the target workspace, pane, current session and state. Inspect first. A status request allows only the dry run.

## Inspect

```bash
"$skill_dir/scripts/restore_after_restart.py" --workspace "$ws" --pane "$pane"
```

Omit `--pane` to inspect the whole authorized workspace or repeat it for a subset. The workspace defaults to `HERDR_WORKSPACE_ID`. Each JSON line describes a single pane. The verdict is `consistent`, `drifted`, `unknown_original` or `skipped`. Exit 1 means a drifted or unknown session still needs attention. Read the action and inspect skipped sessions separately.

- Claude Code and Codex use the last 50 relevant records before process start in local transcripts under `~/.claude/projects` or `~/.codex/sessions`. Compare model and permissions with live arguments. Codex also checks reasoning effort. Claude Code checks recent transcript records and explicit model and permission arguments. Verify settings hidden by aliases or environment variables in the running client. Provider prefixes are ignored for comparisons where appropriate.
- For `agy`, compare the explicit model in the selected profile to the live arguments. An alias can hide settings. Verify the actual model in the pane when the launcher is opaque.
- A missing transcript, stale pane ID or different harness requires manual investigation. Do not infer session identity from a tab label.

## Select a profile

Use `--profiles` or `HERDR_TEAM_RESTORE_PROFILES` for a comma-separated list of `harness:model-glob=profile` rules. First match wins. An empty value disables automatic restoration for the match.

```bash
export HERDR_TEAM_RESTORE_PROFILES='codex:experimental-*=,codex:*=codex,claude:*=claude'
```

Without a match, the script looks for a profile saved by `start_helper.sh` in `${HERDR_TEAM_HOME:-$HOME/.cache/herdr-team}/launch-profiles.jsonl`. It looks up the session and harness. Only when an `agy` session has no ID does it try the pane ID. Confirm that the pane still belongs to the same task. With no usable profile, inspect `scripts/list_profiles.sh` and choose an installed launcher.

The profile is a command name with optional plain arguments. Keep secrets in the launcher's own credential store. The launch log and the dry run can contain session IDs, commands and arguments. Keep both local. Verify the exact command, model, permissions and session before applying. The script never adds a permission bypass flag.

## Apply and verify

Only after authorization, target a verified, settled worker from a different Herdr pane.

```bash
"$skill_dir/scripts/restore_after_restart.py" --workspace "$ws" --pane "$pane" --apply
```

The script skips the calling pane and leaves working, blocked and unknown workers alone. It checks the target again, exits the old process, resumes in the same pane and restores the name. Claude Code uses `--resume`, Codex uses `resume`, and `agy` uses `--conversation`. If an `agy` session has no ID, inspect the exit output. A missing ID after exit requires manual recovery.

Read the resulting screen. Verify the original session, model, approval mode, effort and tab label before dispatching further work. Reopen the [coordinator report watch](team-hierarchy.md) if necessary. For a different harness, pass verified progress and outstanding work in a new brief only after confirming the change with the user.
