#!/usr/bin/env python3
"""Classify a folder-trust prompt on an agent screen and decide how to answer it.

Usage: trust_prompt.py decide --blacklist <file>   (screen text on stdin)
Output: one JSON object {kind, target, action, rule, next_key, reason}
  kind:     codex-folder-trust | claude-folder-trust | none
  action:   trust | excluded | unknown | none
  next_key: Enter | Down when action is trust, otherwise null

Blacklist file: one path per line, `#` comments and blank lines ignored, `~`
expanded. A rule ending in `/**` covers the directory and everything under it;
any other rule matches only that exact path. A target that is an ancestor of any
rule path is excluded too, because trusting it would cover that path. Both sides
go through realpath.
Anything that cannot be parsed with certainty yields `unknown`, never `trust`.
"""
import argparse
import json
import os
import sys

CODEX_MARKERS = ("Folder access", "Trust this folder?", "Trust and continue")
CODEX_ROOT_MARKER = "Trusting will apply to the repository root:"
CLAUDE_MARKERS = ("Accessing workspace:", "Yes, I trust this folder")
TRUST_HINTS = ("trust this folder", "folder access", "accessing workspace", "trust and continue")


def flatten(lines):
    """Join lines with single spaces so markers survive terminal wrapping.

    Returns the flat text and, per line, the flat offset where that line ends.
    """
    flat, ends = "", []
    for line in lines:
        words = " ".join(line.split())
        if words:
            flat = f"{flat} {words}" if flat else words
        ends.append(len(flat))
    return flat, ends


def path_after(lines, marker):
    """Return (path, error) for the first non-blank line after `marker`."""
    flat, ends = flatten(lines)
    pos = flat.find(marker)
    if pos < 0:
        return None, f"marker {marker!r} not found"
    end = pos + len(marker)
    idx = next(i for i, e in enumerate(ends) if e >= end)
    for j in range(idx + 1, len(lines)):
        candidate = lines[j].strip()
        if not candidate:
            continue
        following = lines[j + 1].strip() if j + 1 < len(lines) else ""
        if not candidate.startswith(("/", "~")):
            return None, f"line after {marker!r} is not a path: {candidate!r}"
        # A wrapped path continues on the next row as a fragment without spaces.
        if following and " " not in following:
            return None, f"path after {marker!r} may be wrapped onto the next line"
        path = os.path.expanduser(candidate)
        if not os.path.isdir(path):
            return None, f"path {path} is not an existing directory (truncated or wrapped?)"
        return path, None
    return None, f"no path after {marker!r}"


def highlighted(lines, cursor):
    """Return (index, text) of the single line starting with `cursor`, else (None, None)."""
    hits = [(i, line.strip()) for i, line in enumerate(lines) if line.lstrip().startswith(cursor)]
    return hits[0] if len(hits) == 1 else (None, None)


def load_blacklist(path):
    """Return (rules, error). Each rule is (raw_line, resolved_base, recursive)."""
    try:
        with open(path, encoding="utf-8") as fh:
            raw_lines = fh.read().splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"blacklist {path} unreadable ({exc.__class__.__name__}); not trusting automatically"
    rules = []
    for raw in raw_lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        recursive = line.endswith("/**")
        base = os.path.expanduser(line[:-3] if recursive else line) or "/"
        if not os.path.isabs(base):
            return None, f"blacklist rule {line!r} is not an absolute path; not trusting automatically"
        rules.append((line, os.path.realpath(base), recursive))
    return rules, None


def match_rule(target, rules):
    """Return (rule, is_ancestor): direct matches first, then rules lying under the target."""
    real = os.path.realpath(target)
    for raw, base, recursive in rules:
        if real == base or (recursive and os.path.commonpath([real, base]) == base):
            return raw, False
    for raw, base, _ in rules:
        if os.path.commonpath([real, base]) == real:
            return raw, True
    return None, False


def decide(screen, blacklist_path):
    lines = screen.splitlines()
    flat, _ = flatten(lines)
    is_codex = all(m in flat for m in CODEX_MARKERS)
    is_claude = all(m in flat for m in CLAUDE_MARKERS)
    result = {"kind": "none", "target": None, "action": "none", "rule": None, "next_key": None, "reason": ""}

    if is_codex == is_claude:
        if is_codex:
            result.update(action="unknown", reason="screen matches both Codex and Claude Code trust prompts")
        elif any(h in flat.lower() for h in TRUST_HINTS):
            result.update(action="unknown", reason="screen mentions folder trust but matches no known prompt")
        else:
            result["reason"] = "no folder trust prompt on screen"
        return result

    if is_codex:
        result["kind"] = "codex-folder-trust"
        if CODEX_ROOT_MARKER in flat:
            target, err = path_after(lines, CODEX_ROOT_MARKER)
        elif "repository root" in flat:
            target, err = None, "repository-root note present but not in the expected form"
        else:
            target, err = path_after(lines, "Folder access")
    else:
        result["kind"] = "claude-folder-trust"
        target, err = path_after(lines, "Accessing workspace:")
    if err:
        result.update(action="unknown", reason=err)
        return result
    result["target"] = target

    rules, err = load_blacklist(blacklist_path)
    if err:
        result.update(action="unknown", reason=err)
        return result
    rule, is_ancestor = match_rule(target, rules)
    if rule:
        reason = (f"{target} is an ancestor of blacklisted rule {rule!r}" if is_ancestor
                  else f"{target} is blacklisted by rule {rule!r}")
        result.update(action="excluded", rule=rule, reason=reason)
        return result

    if is_codex:
        _, text = highlighted(lines, "›")
        next_key = "Enter" if text and "Trust and continue" in text else None
    else:
        claude_hits = [(i, line.strip()) for i, line in enumerate(lines) if line.lstrip().startswith("❯")]
        if claude_hits:
            idx, text = claude_hits[0] if len(claude_hits) == 1 else (None, None)
        else:
            idx, text = highlighted(lines, ">")
        next_key = None
        if text and "Yes, I trust this folder" in text:
            next_key = "Enter"
        elif text and "No, exit" in text and idx + 1 < len(lines) and "Yes, I trust this folder" in lines[idx + 1]:
            next_key = "Down"
    if next_key is None:
        result.update(action="unknown", reason=f"highlighted option is not the trust option: {text!r}")
        return result
    result.update(action="trust", next_key=next_key, reason=f"{target} is not blacklisted")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p_decide = sub.add_parser("decide", help="read screen text on stdin, print a JSON decision")
    p_decide.add_argument("--blacklist", required=True)
    args = parser.parse_args()
    screen = sys.stdin.buffer.read().decode("utf-8", "replace")
    sys.stdout.write(json.dumps(decide(screen, args.blacklist)) + "\n")


if __name__ == "__main__":
    main()
