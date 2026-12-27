import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "watch_agent.sh")
FAKES = os.path.join(HERE, "fakes")
PANE = "wT:p9"


class WatchAgentTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="watch-")
        self.addCleanup(shutil.rmtree, self.tmp)
        self.art = os.path.join(self.tmp, "artifact.md")

    def watch(self, steps, artifact=None):
        with open(os.path.join(self.tmp, "agent-steps"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(steps) + "\n")
        env = dict(os.environ, PATH=FAKES + os.pathsep + os.environ["PATH"],
                   FAKE_DIR=self.tmp, WATCH_INTERVAL="0", ART=self.art)
        # Never reach the real herdr.
        self.assertEqual(shutil.which("herdr", path=env["PATH"]), os.path.join(FAKES, "herdr"))
        args = ["bash", SCRIPT, PANE] + ([artifact] if artifact else [])
        proc = subprocess.run(args, capture_output=True, text=True, env=env, timeout=30)
        return proc.returncode, proc.stdout.splitlines()

    def test_state_changes_and_gone(self):
        rc, lines = self.watch(["working", "working", "ERR", "working", "idle", "idle", "GONE"])
        self.assertEqual(rc, 0)
        self.assertEqual(lines, [
            f"[agent] {PANE} worker -→working",
            f"[agent] {PANE} worker working→idle",
            f"[agent] {PANE} gone",
        ])

    def test_transient_errors_do_not_exit(self):
        rc, lines = self.watch(["ERR", "ERR", "blocked", "ERR", "working"])
        self.assertEqual(rc, 0)
        self.assertEqual(lines, [
            f"[需处理] {PANE} worker -→blocked (blocked，读屏查看提示)",
            f"[agent] {PANE} worker blocked→working",
            f"[agent] {PANE} gone",
        ])

    def test_idle_without_artifact_needs_attention(self):
        rc, lines = self.watch(["working", "idle", "working", 'done|: > "$ART"', "GONE"], self.art)
        self.assertEqual(rc, 0)
        self.assertEqual(lines, [
            f"[agent] {PANE} worker -→working",
            f"[需处理] {PANE} worker working→idle (idle 但无产物)",
            f"[agent] {PANE} worker idle→working",
            f"[需处理] {PANE} worker working→done (done 但产物为空)",
            f"[artifact] {PANE} {self.art} appeared (0 bytes)",
            f"[agent] {PANE} gone",
        ])

    def test_artifact_signals(self):
        rc, lines = self.watch([
            "working",
            'working|: > "$ART"',
            'working|printf data > "$ART"; touch -t 202001010000 "$ART"',
            'working|touch -t 202101010000 "$ART"',
            "done",
            "GONE",
        ], self.art)
        self.assertEqual(rc, 0)
        self.assertEqual(lines, [
            f"[agent] {PANE} worker -→working",
            f"[artifact] {PANE} {self.art} appeared (0 bytes)",
            f"[artifact] {PANE} {self.art} became non-empty (4 bytes)",
            f"[artifact] {PANE} {self.art} mtime updated (4 bytes)",
            f"[agent] {PANE} worker working→done",
            f"[agent] {PANE} gone",
        ])

    def test_gone_at_start(self):
        rc, lines = self.watch(["GONE"])
        self.assertEqual((rc, lines), (0, [f"[agent] {PANE} gone"]))

    def test_usage(self):
        proc = subprocess.run(["bash", SCRIPT], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
