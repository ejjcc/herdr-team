import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]


class ReportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = dict(os.environ, HERDR_TEAM_HOME=tmp.name, HERDR_PANE_ID="",
                        CLAUDE_CODE_SESSION_ID="")

    def call(self, command, *args, check=True):
        return subprocess.run([str(SCRIPTS / command), *args], env=self.env, check=check,
                              capture_output=True, text=True, timeout=8)

    def report(self, name, *args, status="ready", title="Build passed", check=True):
        return self.call("report.sh", "--status", status, "--task", "build.md",
                         "--agent", name, "--title", title, *args, check=check)

    def test_routing_and_rearming(self):
        self.report("worker-a", "--coordinator", "lead-a", "--pending", "Ship?", status="waiting")
        self.report("worker-b", "--coordinator", "lead-b")
        a = self.call("watch_reports.py", "--coordinator", "lead-a", "--until-event").stdout
        self.assertIn("[需处理] worker-a waiting", a)
        self.assertNotIn("worker-b", a)
        self.assertFalse(self.call("watch_reports.py", "--coordinator", "lead-a", "--once").stdout)
        self.report("other")
        b = self.call("watch_reports.py", "--coordinator", "lead-b", "--once").stdout
        self.assertIn("[report] worker-b ready", b)
        self.assertIn("未写协调者", b)
        self.assertNotIn("worker-a", b)

    def test_index_filters_and_leaves_reports_unseen(self):
        p = Path(self.report("writer", "--session", "example", "--source", "docs",
                             title="Notes | draft").stdout.strip())
        self.assertEqual(p.stat().st_mode & 0o777, 0o600)
        self.report("other")
        result = self.call("report_index.py", "--task", "build", "--agent", "writer",
                           "--since", "2000-01-01").stdout
        self.assertIn(r"Notes \| draft", result)
        self.assertIn("example | docs", result)
        self.assertNotIn("other", result)
        self.assertFalse(list((self.home / "reports").glob(".seen*")))
        self.assertEqual(self.call("watch_reports.py", "--once").stdout.count("[report]"), 2)

    def test_rejects_multiline_headers_and_invalid_status(self):
        self.assertEqual(self.report("a", title="hello\nextra: data", check=False).returncode, 2)
        self.assertEqual(self.report("a", status="bad", check=False).returncode, 2)
        self.assertFalse((self.home / "reports").exists())
