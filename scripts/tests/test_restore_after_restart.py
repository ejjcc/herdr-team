import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "restore_after_restart.py")

spec = importlib.util.spec_from_file_location("restore_after_restart", SCRIPT)
restore = importlib.util.module_from_spec(spec)
spec.loader.exec_module(restore)


class RestoreAfterRestartTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="restore-test-")
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home_dir = os.path.join(self.tmp, "cache")
        self.cfg_dir = os.path.join(self.tmp, "cfg")
        os.makedirs(self.home_dir)
        os.makedirs(self.cfg_dir)

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def test_bare_model_and_family_strip_provider_prefix(self):
        self.assertEqual(restore.bare_model("vendor/example-large"), "example-large")
        self.assertEqual(restore.bare_model("example-large"), "example-large")
        self.assertEqual(restore.bare_model("example/vendor/claude-demo"), "claude-demo")
        self.assertIsNone(restore.bare_model("vendor/"))
        self.assertIsNone(restore.bare_model(""))
        self.assertIsNone(restore.bare_model(None))

        self.assertEqual(restore.family("example-large"), "example")
        self.assertEqual(restore.family("vendor/example-large"), "example")
        self.assertEqual(restore.family("Vendor/Example-Large"), "example")
        self.assertEqual(restore.family("example/vendor/claude-demo"), "claude")
        self.assertEqual(restore.family("vendor/gpt-example"), "gpt")
        self.assertIsNone(restore.family("vendor/"))
        self.assertIsNone(restore.family(None))

    def test_inspect_claude_no_false_drift_for_prefixed_model_argv(self):
        sid = "demo-session-1"
        hist = {
            "transcript": "/tmp/fake.jsonl",
            "before": {
                "model": "example-large",
                "requested_model": "vendor/example-large",
                "permission": "default",
            },
            "after": {},
        }
        agent = {"agent_session": {"value": sid}}
        proc = {
            "pid": 12345,
            "argv": ["claude", "--permission-mode", "default", "--model", "vendor/example-large", "--resume", sid],
        }
        with mock.patch.object(restore, "claude_history", return_value=hist):
            row = restore.inspect_claude(agent, proc, None, "")
        self.assertEqual(row["verdict"], "consistent")
        self.assertNotIn("drift", row)

    def test_inspect_claude_no_false_drift_when_after_model_has_prefix(self):
        sid = "demo-session-2"
        hist = {
            "transcript": "/tmp/fake.jsonl",
            "before": {"model": "example-large", "permission": "default"},
            "after": {"model": "vendor/example-large", "permission": "default"},
        }
        agent = {"agent_session": {"value": sid}}
        proc = {"pid": 12345, "argv": ["claude", "--permission-mode", "default", "--resume", sid]}
        with mock.patch.object(restore, "claude_history", return_value=hist):
            row = restore.inspect_claude(agent, proc, None, "")
        self.assertEqual(row["verdict"], "consistent")

    def test_inspect_claude_detects_real_model_drift_between_model_variants(self):
        sid = "demo-session-3"
        hist = {
            "transcript": "/tmp/fake.jsonl",
            "before": {"model": "example-large", "permission": "default"},
            "after": {"model": "example-small", "permission": "default"},
        }
        agent = {"agent_session": {"value": sid}}
        proc = {"pid": 12345, "argv": ["claude", "--permission-mode", "default", "--resume", sid]}
        env = {"HERDR_TEAM_HOME": self.home_dir, "HERDR_TEAM_CONFIG": self.cfg_dir}
        with mock.patch.dict(os.environ, env, clear=False), \
             mock.patch.object(restore, "claude_history", return_value=hist):
            row = restore.inspect_claude(agent, proc, None, "")
        self.assertEqual(row["verdict"], "drifted")
        self.assertEqual(row["drift"], ["model"])

    def test_permission_mode_change_is_reported_without_injecting_flags(self):
        hist = {"before": {"permission": "plan", "model": "example"}, "after": {"permission": "default"}}
        agent = {"agent_session": {"value": "demo-thread"}}
        proc = {"argv": ["claude", "--model", "example"]}
        with mock.patch.object(restore, "claude_history", return_value=hist):
            row = restore.inspect_claude(agent, proc, None, "claude:*=claude")
            self.assertEqual(row["drift"], ["permission"])
            self.assertEqual(row["command"], "claude --model example --resume demo-thread")

    def test_recorded_profile_requires_matching_session_and_model(self):
        records = [
            {"agent": "claude", "session": "test", "profile": "launcher --model example-large"},
            {"agent": "claude", "session": "test", "profile": "unsafe; command"},
            {"agent": "codex", "session": "test", "profile": "other"},
        ]
        self.write(os.path.join(self.home_dir, "launch-profiles.jsonl"),
                   "".join(json.dumps(row) + "\n" for row in records))
        with mock.patch.dict(os.environ, {"HERDR_TEAM_HOME": self.home_dir}):
            self.assertEqual(restore.original_profile("", "claude", "example-large", "test"),
                             "launcher --model example-large")
            self.assertIsNone(restore.original_profile("", "claude", "example-small", "test"))
            self.assertIsNone(restore.original_profile("", "claude", "example-large", "other"))
            self.assertIsNone(restore.original_profile("claude:*=claude --api-key demo", "claude", "example-large", "test"))
            self.assertIsNone(restore.original_profile("claude:*=bad; command", "claude", "example-large", "test"))

    def test_codex_preserves_profile_permissions_and_effort(self):
        hist = {"before": {"model": "example", "effort": "high", "approval": "on-request",
                           "sandbox": "workspace-write"}}
        agent = {"agent_session": {"value": "thread-1"}}
        proc = {"pid": 12, "argv": ["codex", "resume", "thread-1"]}
        with mock.patch.object(restore, "codex_history", return_value=hist):
            row = restore.inspect_codex(agent, proc, None, "codex:*=codex")
            self.assertEqual(row["command"], "codex -m example -c model_reasoning_effort=high resume thread-1")
            self.assertEqual(row["drift"], ["model", "effort"])
            row = restore.inspect_codex(agent, proc, None, "codex:*=")
            self.assertNotIn("command", row)
            configured = "codex --model example -c model_reasoning_effort=high"
            row = restore.inspect_codex(agent, proc, None, "codex:*=" + configured)
            self.assertEqual(row["command"], configured + " resume thread-1")

    def test_agy_restores_conversation_without_repeating_options(self):
        agent = {"pane_id": "w1:p2", "agent_session": {"value": "demo"}}
        row = restore.inspect_agy(agent, {"argv": ["agy"]}, "agy:*=agy --model example --continue")
        self.assertEqual(row["drift"], ["model"])
        self.assertEqual(row["command"], "agy --model example --conversation demo")

    def test_restart_skips_agent_that_started_working(self):
        row = {"workspace_id": "w1", "pane_id": "w1:p1", "session": "test"}
        live = {"result": {"agent": {"agent": "codex", "workspace_id": "w1", "agent_status": "working"}}}
        with mock.patch.object(restore, "herdr", return_value=live) as call:
            self.assertIn("target changed", restore.restart(row, "codex"))
            call.assert_called_once_with("agent", "get", "w1:p1")

    def test_explicit_profile_map_precedence_and_opt_out(self):
        env = {"HERDR_TEAM_HOME": self.home_dir, "HERDR_TEAM_CONFIG": self.cfg_dir}
        with mock.patch.dict(os.environ, env, clear=False):
            # Specific model mapped before generic example-* empty rule.
            pmap = "claude:example-large=claude --model example-large,claude:example-*=,claude:*=claude,codex:*=codex"
            self.assertEqual(
                restore.original_profile(pmap, "claude", "example-large", "s1", "vendor/example-large"),
                "claude --model example-large",
            )
            self.assertEqual(
                restore.original_profile(pmap, "claude", "example-fast", "s2", "example-fast-alias"),
                "",
            )
            self.assertEqual(
                restore.original_profile(pmap, "claude", "claude-demo", "s3", "claude-demo"),
                "claude",
            )

            # Prefixed pattern matches via requested_model.
            pmap_prefixed = "claude:vendor/example-large=custom-profile,claude:example-*=,claude:*=claude"
            self.assertEqual(
                restore.original_profile(pmap_prefixed, "claude", "example-large", "s1", "vendor/example-large"),
                "custom-profile",
            )

            # Explicit empty rule opts out and leaves session for the leader.
            self.assertEqual(
                restore.original_profile("claude:example-large=,claude:*=claude", "claude", "example-large", "s1", None),
                "",
            )
            self.assertEqual(
                restore.original_profile("claude:example-*=,claude:*=claude", "claude", "example-large", "s1", None),
                "",
            )

            # Other models stay unmapped when profile map is empty.
            self.assertIsNone(
                restore.original_profile("", "claude", "example-fast", "s2", "example-fast-alias"),
            )

    def test_claude_history_extracts_model_and_requested_model(self):
        sid = "demo-session-7"
        fake_home = os.path.join(self.tmp, "home")
        transcript = os.path.join(fake_home, ".claude", "projects", "demo", f"{sid}.jsonl")
        self.write(
            transcript,
            "\n".join([
                json.dumps({
                    "type": "user",
                    "timestamp": "2024-01-01T10:00:00Z",
                    "permissionMode": "default",
                }),
                json.dumps({
                    "type": "assistant",
                    "timestamp": "2024-01-01T10:00:05Z",
                    "requestedModel": "vendor/example-large",
                    "message": {"model": "example-large"},
                }),
            ]) + "\n",
        )
        started = datetime(2024, 1, 1, 10, 5, 0, tzinfo=timezone.utc)
        with mock.patch.dict(os.environ, {"HOME": fake_home}, clear=False):
            hist = restore.claude_history(sid, started)
        self.assertIsNotNone(hist)
        self.assertEqual(hist["before"]["model"], "example-large")
        self.assertEqual(hist["before"]["requested_model"], "vendor/example-large")
        self.assertEqual(hist["before"]["permission"], "default")
        self.assertEqual(hist["after"], {})

    def test_inspect_agy_skips_unrecorded_manual_session(self):
        env = {"HERDR_TEAM_HOME": self.home_dir, "HERDR_TEAM_CONFIG": self.cfg_dir}
        with mock.patch.dict(os.environ, env, clear=False):
            bare_agy = {"pid": 400, "argv0": "agy", "argv": ["agy"]}
            row = restore.inspect_agy({"pane_id": "w4:p99"}, bare_agy, "")
            self.assertEqual(row["verdict"], "skipped")

    def test_restart_agy_captures_conversation_id_on_exit(self):
        row = {
            "pane_id": "w4:p10", "workspace_id": "w4",
            "name": "worker-agy",
            "session": None,
            "command": "agy --model example-large --continue",
        }
        calls = []

        def fake_herdr(*args):
            calls.append(args)
            if args[:2] == ("agent", "get"):
                return {"result": {"agent": {"workspace_id": "w4", "agent": "agy", "agent_status": "idle"}}}
            if args[:2] == ("pane", "read"):
                return "Resume with -c (or command below):\nagy --conversation=demo-conversation\n$ "
            if args[:2] == ("pane", "list"):
                return {"result": {"panes": [{"pane_id": "w4:p10", "agent": "agy", "agent_status": "idle"}]}}
            return {"result": {"type": "ok"}}

        with mock.patch.object(restore, "herdr", side_effect=fake_herdr), \
             mock.patch.object(restore, "agent_process", return_value=None):
            err = restore.restart(row, "agy")
        self.assertIsNone(err)
        self.assertEqual(row["session"], "demo-conversation")
        self.assertEqual(row["command"], "agy --model example-large --conversation demo-conversation")
        self.assertIn(
            ("pane", "run", "w4:p10", "agy --model example-large --conversation demo-conversation"),
            calls,
        )

if __name__ == "__main__":
    unittest.main()
