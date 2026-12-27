import json
import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.dirname(HERE)
REAL_LAUNCH_HELPER = os.path.join(SCRIPTS_DIR, "launch_helper.sh")


class LaunchHelperTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="launch_helper.sh-test-")
        self.addCleanup(shutil.rmtree, self.tmp)
        self.bin_dir = os.path.join(self.tmp, "bin")
        self.work_scripts = os.path.join(self.tmp, "scripts")
        os.makedirs(self.bin_dir)
        os.makedirs(self.work_scripts)

        # Copy launch_helper.sh next to a stub start_helper.sh so we capture the exact profile passed.
        self.launcher = os.path.join(self.work_scripts, "launch_helper.sh")
        shutil.copy2(REAL_LAUNCH_HELPER, self.launcher)

        self.start_log = os.path.join(self.tmp, "start_helper.json")
        start_stub = os.path.join(self.work_scripts, "start_helper.sh")
        with open(start_stub, "w", encoding="utf-8") as fh:
            fh.write(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                "jq -cn --arg name \"$1\" --arg profile \"$2\" --arg pane \"$3\" "
                "'{name:$name, profile:$profile, pane_id:$pane, agent:\"codex\", agent_status:env.STATUS, trust:null}' "
                "| tee \"$START_LOG\"\n"
            )
        os.chmod(start_stub, 0o755)

        fake_herdr = os.path.join(self.bin_dir, "herdr")
        with open(fake_herdr, "w", encoding="utf-8") as fh:
            fh.write(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                'echo "$*" >> "$CALLS"\n'
                "if [[ \"$1\" == tab && \"$2\" == create ]]; then\n"
                "  echo '{\"result\":{\"tab\":{\"tab_id\":\"wT:t1\"},\"root_pane\":{\"pane_id\":\"wT:p1\"}}}'\n"
                "else\n"
                "  echo '{\"result\":{\"type\":\"ok\"}}'\n"
                "fi\n"
            )
        os.chmod(fake_herdr, 0o755)

    def launch(self, *args, extra_env=None):
        env = os.environ.copy()
        env.update({
            "PATH": f"{self.bin_dir}:{env.get('PATH', '')}",
            "HERDR_ENV": "1",
            "HERDR_WORKSPACE_ID": "wT",
            "START_LOG": self.start_log,
            "CALLS": os.path.join(self.tmp, "calls"),
            "STATUS": "idle",
        })
        if extra_env:
            env.update(extra_env)
        return subprocess.run([self.launcher, *args], capture_output=True, text=True, env=env)

    def test_keeps_exact_profile_and_targets_new_pane(self):
        profile = "codex -m example -c model_reasoning_effort=high"
        proc = self.launch("review", profile, "check the diff")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["profile"], profile)
        self.assertTrue(data["dispatched"])
        self.assertEqual(data["tab_id"], "wT:t1")
        with open(os.path.join(self.tmp, "calls")) as f:
            calls = f.read()
        self.assertIn("tab create --workspace wT", calls)
        self.assertIn("--no-focus", calls)
        self.assertIn("agent prompt wT:p1 check the diff", calls)

    def test_does_not_prompt_unready_workers(self):
        for status in ("blocked", "working", "unknown"):
            proc = self.launch("review", "claude", "task", extra_env={"STATUS": status})
            self.assertFalse(json.loads(proc.stdout)["dispatched"])
        with open(os.path.join(self.tmp, "calls")) as f:
            self.assertNotIn("agent prompt", f.read())

    def test_refuses_outside_workspace(self):
        self.assertEqual(self.launch("review", "codex", extra_env={"HERDR_ENV": ""}).returncode, 1)
        self.assertEqual(self.launch("bad name", "codex").returncode, 2)
        self.assertFalse(os.path.exists(self.start_log))


if __name__ == "__main__":
    unittest.main()
