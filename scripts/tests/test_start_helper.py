import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "start_helper.sh")
FAKES = os.path.join(HERE, "fakes")
FIXTURES = os.path.join(HERE, "fixtures")
PANE = "wT:p9"

APPROVAL = "  Allow command `rm -rf build`?\n› 1. Yes\n  2. No\n"


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def fixture(name):
    return read(os.path.join(FIXTURES, name))


class StartHelperTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="start-")
        self.addCleanup(shutil.rmtree, self.tmp)
        self.proj = os.path.join(self.tmp, "proj")
        os.makedirs(os.path.join(self.proj, "sub"))
        self.cfg = os.path.join(self.tmp, "cfg")
        os.makedirs(self.cfg)
        self.write("cfg/trust-blacklist", "~/.ssh/**\n")
        # Login shell stand-in: every profile resolves.
        self.shell = self.write("fake-shell", "#!/bin/sh\nexit 0\n")
        os.chmod(self.shell, 0o755)

    def write(self, rel, text):
        path = os.path.join(self.tmp, rel)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def codex_screen(self):
        return (fixture("fixture-codex-trust.txt")
                .replace("/example/repo/sub", os.path.join(self.proj, "sub"))
                .replace("/example/repo", self.proj))

    def claude_screen(self, on_yes=False):
        text = fixture("fixture-claude-trust.txt").replace("/example/project", self.proj)
        if on_yes:
            text = text.replace("❯ No, exit", "  No, exit").replace("  Yes, I trust this folder", "❯ Yes, I trust this folder")
        return text

    def on_key(self, key, script):
        self.write(f"on-{key}", script)

    def run_helper(self, status, screen, profile="fakeprofile", auto_trust="1"):
        self.write("status", status)
        self.write("screen", screen)
        env = dict(os.environ, PATH=FAKES + os.pathsep + os.environ["PATH"], FAKE_DIR=self.tmp,
                   FAKE_PANE=PANE, SHELL=self.shell, HERDR_TEAM_AUTO_TRUST=auto_trust,
                   HERDR_TEAM_CONFIG=self.cfg, HERDR_TEAM_HOME=self.tmp)
        # Never reach the real herdr: this script sends keys.
        self.assertEqual(shutil.which("herdr", path=env["PATH"]), os.path.join(FAKES, "herdr"))
        start = time.monotonic()
        proc = subprocess.run(["bash", SCRIPT, "helper-x", profile, PANE, "10"],
                              capture_output=True, text=True, env=env, timeout=60)
        self.elapsed = time.monotonic() - start
        self.stderr = proc.stderr
        keys_file = os.path.join(self.tmp, "keys")
        keys = read(keys_file).split() if os.path.exists(keys_file) else []
        out = json.loads(proc.stdout) if proc.returncode == 0 else None
        return proc.returncode, out, keys

    def test_rejects_credential_arguments_before_launch(self):
        for profile in ("codex --api-key demo-value", "claude --token=demo-value", "agy --password demo-value"):
            rc, _, keys = self.run_helper("idle", "", profile=profile)
            self.assertEqual((rc, keys), (2, []))
            self.assertNotIn("demo-value", self.stderr)
            self.assertFalse(os.path.exists(os.path.join(self.tmp, "calls")))

    def test_no_trust_without_opt_in(self):
        rc, out, keys = self.run_helper("blocked", self.codex_screen(), auto_trust="")
        self.assertEqual((rc, keys, out["agent_status"], out["trust"]), (0, [], "blocked", None))

    def test_codex_trust_sends_enter(self):
        self.on_key("enter", 'echo idle > "$FAKE_DIR/status"\n')
        rc, out, keys = self.run_helper("blocked", self.codex_screen())
        self.assertEqual(rc, 0, self.stderr)
        self.assertEqual(keys, ["enter"])
        self.assertEqual(out["agent_status"], "idle")
        self.assertEqual(out["trust"]["action"], "trust")
        self.assertEqual(out["trust"]["target"], self.proj)
        self.assertEqual({k: out[k] for k in ("name", "profile", "pane_id", "agent")},
                         {"name": "helper-x", "profile": "fakeprofile", "pane_id": PANE, "agent": "codex"})
        self.assertIn(f"auto-trusted {self.proj}", self.stderr)

    def test_claude_trust_sends_down_then_enter(self):
        self.on_key("down", f'cp "$FAKE_DIR/screen-yes" "$FAKE_DIR/screen"\n')
        self.on_key("enter", 'echo idle > "$FAKE_DIR/status"\n')
        self.write("screen-yes", self.claude_screen(on_yes=True))
        rc, out, keys = self.run_helper("blocked", self.claude_screen())
        self.assertEqual(rc, 0, self.stderr)
        self.assertEqual(keys, ["down", "enter"])
        self.assertEqual(out["agent_status"], "idle")
        self.assertEqual((out["trust"]["kind"], out["trust"]["next_key"]), ("claude-folder-trust", "Enter"))

    def test_stale_blocked_after_enter_waits_for_final_state(self):
        # Status stays blocked on the same trust screen for a while after Enter.
        self.on_key("enter", '(sleep 3; echo idle > "$FAKE_DIR/status") >/dev/null 2>&1 &\n')
        rc, out, keys = self.run_helper("blocked", self.codex_screen())
        self.assertEqual(rc, 0, self.stderr)
        self.assertEqual(keys, ["enter"])
        self.assertEqual(out["agent_status"], "idle")

    def test_blocked_on_other_prompt_after_enter_stops_early(self):
        self.on_key("enter", f'cp "$FAKE_DIR/screen-approval" "$FAKE_DIR/screen"\n')
        self.write("screen-approval", APPROVAL)
        rc, out, keys = self.run_helper("blocked", self.codex_screen())
        self.assertEqual(rc, 0, self.stderr)
        self.assertEqual(keys, ["enter"])
        self.assertEqual(out["agent_status"], "blocked")
        self.assertLess(self.elapsed, 15)

    def test_blacklisted_sends_nothing(self):
        self.write("cfg/trust-blacklist", self.tmp + "/**\n")
        rc, out, keys = self.run_helper("blocked", self.codex_screen())
        self.assertEqual(rc, 0, self.stderr)
        self.assertEqual(keys, [])
        self.assertEqual(out["agent_status"], "blocked")
        self.assertEqual(out["trust"]["action"], "excluded")
        self.assertIn("blacklisted", self.stderr)

    def test_missing_blacklist_sends_nothing(self):
        os.remove(os.path.join(self.cfg, "trust-blacklist"))
        rc, out, keys = self.run_helper("blocked", self.codex_screen())
        self.assertEqual((rc, keys, out["agent_status"]), (0, [], "blocked"))
        self.assertEqual(out["trust"]["action"], "unknown")

    def test_unknown_highlight_sends_nothing(self):
        screen = self.codex_screen().replace("› 1. Trust", "  1. Trust").replace("  2. Quit", "› 2. Quit")
        rc, out, keys = self.run_helper("blocked", screen)
        self.assertEqual((rc, keys, out["agent_status"]), (0, [], "blocked"))
        self.assertEqual(out["trust"]["action"], "unknown")

    def test_highlight_that_never_moves_stops_after_three_keys(self):
        rc, out, keys = self.run_helper("blocked", self.claude_screen())
        self.assertEqual(rc, 0, self.stderr)
        self.assertEqual(keys, ["down", "down", "down"])
        self.assertEqual(out["agent_status"], "blocked")
        self.assertIn("not reached after 3 keys", self.stderr)

    def test_other_prompt_sends_nothing(self):
        rc, out, keys = self.run_helper("blocked", APPROVAL)
        self.assertEqual((rc, keys, out["agent_status"], out["trust"]), (0, [], "blocked", None))
        self.assertIn("not a folder trust prompt", self.stderr)

    def test_idle_start_skips_trust_handling(self):
        rc, out, keys = self.run_helper("idle", self.codex_screen())
        self.assertEqual((rc, keys, out["agent_status"], out["trust"]), (0, [], "idle", None))
        calls = read(os.path.join(self.tmp, "calls"))
        self.assertNotIn("agent read", calls)

    def test_records_launch_profile_when_session_is_present(self):
        self.write("agent", "claude")
        self.write("session", "demo-session")
        rc, out, _ = self.run_helper("idle", "", profile="claude --model example")
        self.assertEqual(rc, 0, self.stderr)
        self.assertEqual(out["agent"], "claude")
        log_path = os.path.join(self.tmp, "launch-profiles.jsonl")
        self.assertTrue(os.path.isfile(log_path))
        self.assertEqual(os.stat(log_path).st_mode & 0o777, 0o600)
        rec = json.loads(read(log_path).strip())
        self.assertEqual(
            {k: rec[k] for k in ("pane_id", "session", "agent", "profile")},
            {
                "pane_id": PANE,
                "session": "demo-session",
                "agent": "claude",
                "profile": "claude --model example",
            },
        )

    def test_records_agy_launch_profile_without_agent_session(self):
        self.write("agent", "agy")
        rc, out, _ = self.run_helper("idle", "", profile="agy --model example")
        self.assertEqual(rc, 0, self.stderr)
        self.assertEqual(out["agent"], "agy")
        log_path = os.path.join(self.tmp, "launch-profiles.jsonl")
        self.assertTrue(os.path.isfile(log_path))
        self.assertEqual(os.stat(log_path).st_mode & 0o777, 0o600)
        rec = json.loads(read(log_path).strip())
        self.assertEqual(
            {k: rec[k] for k in ("pane_id", "session", "agent", "profile")},
            {
                "pane_id": PANE,
                "session": "",
                "agent": "agy",
                "profile": "agy --model example",
            },
        )

    def test_records_agy_conversation_id_from_profile_args(self):
        self.write("agent", "agy")
        conv = "demo-conversation"
        rc, out, _ = self.run_helper("idle", "", profile=f"agy --conversation {conv}")
        self.assertEqual(rc, 0, self.stderr)
        self.assertEqual(out["agent"], "agy")
        log_path = os.path.join(self.tmp, "launch-profiles.jsonl")
        rec = json.loads(read(log_path).strip())
        self.assertEqual(
            {k: rec[k] for k in ("pane_id", "session", "agent", "profile")},
            {
                "pane_id": PANE,
                "session": conv,
                "agent": "agy",
                "profile": f"agy --conversation {conv}",
            },
        )


if __name__ == "__main__":
    unittest.main()
