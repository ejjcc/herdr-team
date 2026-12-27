import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "trust_prompt.py")
FIXTURES = os.path.join(HERE, "fixtures")

CODEX_REPO = "/example/repo"
CODEX_SUB = "/example/repo/sub"
CLAUDE_WS = "/example/project"


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
        return fh.read()


class TrustPromptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="trust-")
        self.addCleanup(shutil.rmtree, self.tmp)
        # Substitute disposable directories for the synthetic paths in the fixtures.
        self.repo = os.path.join(self.tmp, "repo")
        self.sub = os.path.join(self.repo, "sub")
        os.makedirs(self.sub)
        self.blacklist = os.path.join(self.tmp, "bl")
        self.write_blacklist("")

    def write_blacklist(self, text):
        with open(self.blacklist, "w", encoding="utf-8") as fh:
            fh.write(text)

    def decide(self, screen, blacklist=None, env=None):
        proc = subprocess.run(
            [sys.executable, "-I", SCRIPT, "decide", "--blacklist", blacklist or self.blacklist],
            input=screen.encode("utf-8"), capture_output=True, env=env, check=True,
        )
        return json.loads(proc.stdout)

    def codex(self, highlight_trust=True, root=True):
        text = fixture("fixture-codex-trust.txt").replace(CODEX_SUB, self.sub).replace(CODEX_REPO, self.repo)
        if not root:
            text = "\n".join(l for l in text.splitlines() if "repository root" not in l and l.strip() != self.repo)
        if not highlight_trust:
            text = text.replace("› 1. Trust and continue", "  1. Trust and continue").replace("  2. Quit", "› 2. Quit")
        return text

    def claude(self, highlight_yes=False):
        text = fixture("fixture-claude-trust.txt").replace(CLAUDE_WS, self.repo)
        if highlight_yes:
            text = text.replace("❯ No, exit", "  No, exit").replace("  Yes, I trust this folder", "❯ Yes, I trust this folder")
        return text

    def agy(self, highlight_yes=True):
        if highlight_yes:
            opts = "  > Yes, I trust this folder\n    No, exit\n"
        else:
            opts = "  > No, exit\n    Yes, I trust this folder\n"
        return (
            "Accessing workspace:\n\n"
            f"{self.repo}\n\n"
            "Do you trust the contents of this project?\n\n"
            "Antigravity CLI requires permission to read, edit, and execute files here.\n\n"
            + opts
        )

    # --- raw fixtures ---


    def test_codex_fixture_targets_repository_root(self):
        out = self.decide(self.codex())
        self.assertEqual(out["kind"], "codex-folder-trust")
        self.assertEqual(out["target"], self.repo)
        self.assertEqual(out["action"], "trust")
        self.assertEqual(out["next_key"], "Enter")
        self.assertIsNone(out["rule"])

    def test_claude_fixture_needs_down(self):
        out = self.decide(self.claude())
        self.assertEqual(out["kind"], "claude-folder-trust")
        self.assertEqual(out["target"], self.repo)
        self.assertEqual(out["action"], "trust")
        self.assertEqual(out["next_key"], "Down")

    def test_claude_fixture_highlight_on_yes_needs_enter(self):
        out = self.decide(self.claude(highlight_yes=True))
        self.assertEqual(out["target"], self.repo)
        self.assertEqual((out["action"], out["next_key"]), ("trust", "Enter"))

    # --- target parsing ---

    def test_codex_without_root_note_uses_folder_access_path(self):
        out = self.decide(self.codex(root=False))
        self.assertEqual(out["target"], self.sub)
        self.assertEqual(out["action"], "trust")

    def test_codex_wrapped_root_note_still_targets_root(self):
        text = self.codex().replace("Trusting will apply to the repository root:", "Trusting will apply to\n  the repository root:")
        self.assertEqual(self.decide(text)["target"], self.repo)

    def test_wrapped_path_is_unknown(self):
        # Wrapped at a directory boundary: the first row alone is an existing directory.
        text = self.codex().replace(f"\n  {self.repo}\n", f"\n  {self.tmp}\n  /repo\n")
        out = self.decide(text)
        self.assertEqual(out["action"], "unknown")
        self.assertIn("wrapped", out["reason"])
        self.assertIsNone(out["next_key"])

    def test_nonexistent_path_is_unknown(self):
        out = self.decide(self.claude().replace(self.repo, self.repo + "-missing"))
        self.assertEqual(out["action"], "unknown")

    # --- blacklist ---

    def test_exact_rule_matches_only_that_path(self):
        self.write_blacklist(self.repo + "\n")
        self.assertEqual(self.decide(self.claude())["action"], "excluded")
        self.write_blacklist(self.tmp + "\n")
        self.assertEqual(self.decide(self.claude())["action"], "trust")

    def test_recursive_rule_covers_dir_and_descendants(self):
        self.write_blacklist(self.tmp + "/**\n")
        out = self.decide(self.claude())
        self.assertEqual(out["action"], "excluded")
        self.assertEqual(out["rule"], self.tmp + "/**")
        self.assertIsNone(out["next_key"])
        self.write_blacklist(self.repo + "/**\n")
        self.assertEqual(self.decide(self.claude())["action"], "excluded")
        # A descendant of an exact rule is not covered.
        self.write_blacklist(self.tmp + "\n" + os.path.join(self.tmp, "other") + "/**\n")
        self.assertEqual(self.decide(self.claude())["action"], "trust")

    def test_ancestor_of_rule_path_is_excluded(self):
        for rule in (self.sub, self.sub + "/**", os.path.join(self.sub, "deep", "missing") + "/**"):
            self.write_blacklist(f"# comment\n{os.path.join(self.tmp, 'other')}/**\n{rule}\n")
            out = self.decide(self.claude())
            self.assertEqual((out["action"], out["rule"], out["next_key"]), ("excluded", rule, None), rule)
            self.assertIn("ancestor", out["reason"])

    def test_direct_match_reported_before_ancestor(self):
        self.write_blacklist(f"{self.sub}\n{self.repo}\n")
        out = self.decide(self.claude())
        self.assertEqual(out["rule"], self.repo)
        self.assertNotIn("ancestor", out["reason"])

    def test_ancestor_of_home_rule_is_excluded(self):
        # A home-level target or above is excluded.
        home = os.path.join(self.repo, "home")
        os.makedirs(home)
        env = dict(os.environ, HOME=home)
        self.write_blacklist("~/.ssh/**\n")
        for target in (home, self.repo, self.tmp):
            out = self.decide(self.claude().replace(self.repo, target), env=env)
            self.assertEqual((out["target"], out["action"], out["rule"]), (target, "excluded", "~/.ssh/**"))
            self.assertIn("ancestor", out["reason"])
        out = self.decide(self.claude().replace(self.repo, self.sub), env=env)
        self.assertEqual(out["action"], "trust")

    def test_ancestor_check_uses_realpath(self):
        def alias(path):  # /private/tmp/... -> /tmp/... on macOS, unchanged elsewhere
            real = os.path.realpath(path)
            return real.replace("/private/tmp/", "/tmp/", 1) if real.startswith("/private/tmp/") else real
        self.write_blacklist(os.path.realpath(self.sub) + "\n")
        self.assertEqual(self.decide(self.claude().replace(self.repo, alias(self.repo)))["action"], "excluded")
        self.write_blacklist(alias(self.sub) + "/**\n")
        out = self.decide(self.claude().replace(self.repo, os.path.realpath(self.repo)))
        self.assertEqual((out["action"], out["rule"]), ("excluded", alias(self.sub) + "/**"))
        link = os.path.join(self.tmp, "link")
        os.symlink(self.sub, link)
        self.write_blacklist(link + "\n")
        self.assertIn("ancestor", self.decide(self.claude())["reason"])

    def test_comments_and_blank_lines_ignored(self):
        self.write_blacklist(f"# {self.repo}\n\n   \n#{self.repo}/**\n")
        self.assertEqual(self.decide(self.claude())["action"], "trust")

    def test_tilde_expands_to_home(self):
        env = dict(os.environ, HOME=self.tmp)
        self.write_blacklist("~/repo\n")
        out = self.decide(self.claude(), env=env)
        self.assertEqual((out["action"], out["rule"]), ("excluded", "~/repo"))
        self.write_blacklist("~\n")
        self.assertEqual(self.decide(self.claude(), env=env)["action"], "trust")
        self.write_blacklist("~/**\n")
        self.assertEqual(self.decide(self.claude(), env=env)["action"], "excluded")
        # A screen path written with ~ expands too.
        screen = self.claude().replace(self.repo, "~/repo")
        out = self.decide(screen, env=env)
        self.assertEqual((out["target"], out["action"]), (self.repo, "excluded"))

    def test_realpath_equivalence(self):
        real = os.path.realpath(self.repo)
        alias = real.replace("/private/tmp/", "/tmp/", 1) if real.startswith("/private/tmp/") else real
        self.write_blacklist(real + "\n")
        self.assertEqual(self.decide(self.claude().replace(self.repo, alias))["action"], "excluded")
        self.write_blacklist(alias + "\n")
        self.assertEqual(self.decide(self.claude().replace(self.repo, real))["action"], "excluded")
        link = os.path.join(self.tmp, "link")
        os.symlink(self.repo, link)
        self.write_blacklist(link + "/**\n")
        self.assertEqual(self.decide(self.claude())["action"], "excluded")

    def test_missing_blacklist_is_unknown(self):
        out = self.decide(self.claude(), blacklist=os.path.join(self.tmp, "missing"))
        self.assertEqual(out["action"], "unknown")
        self.assertIsNone(out["next_key"])
        self.assertIn("unreadable", out["reason"])

    def test_unreadable_blacklist_is_unknown(self):
        self.assertEqual(self.decide(self.claude(), blacklist=self.tmp)["action"], "unknown")

    def test_relative_rule_is_unknown(self):
        self.write_blacklist("repo/**\n")
        self.assertEqual(self.decide(self.claude())["action"], "unknown")

    # --- highlight ---

    def test_codex_highlight_not_on_trust_is_unknown(self):
        out = self.decide(self.codex(highlight_trust=False))
        self.assertEqual((out["action"], out["next_key"]), ("unknown", None))

    def test_codex_without_highlight_is_unknown(self):
        out = self.decide(self.codex().replace("› 1. Trust", "  1. Trust"))
        self.assertEqual(out["action"], "unknown")

    def test_claude_highlight_elsewhere_is_unknown(self):
        text = self.claude().replace("❯ No, exit", "  No, exit").replace(" Security guide", "❯ Security guide")
        out = self.decide(text)
        self.assertEqual(out["action"], "unknown")
        self.assertIn("Security guide", out["reason"])

    def test_claude_trust_option_not_adjacent_is_unknown(self):
        text = self.claude().replace("❯ No, exit\n", "❯ No, exit\n   Maybe later\n")
        self.assertEqual(self.decide(text)["action"], "unknown")

    def test_agy_cursor_highlight_on_yes_needs_enter(self):
        out = self.decide(self.agy(highlight_yes=True))
        self.assertEqual(out["kind"], "claude-folder-trust")
        self.assertEqual(out["target"], self.repo)
        self.assertEqual((out["action"], out["next_key"]), ("trust", "Enter"))

    def test_agy_cursor_highlight_on_no_needs_down(self):
        out = self.decide(self.agy(highlight_yes=False))
        self.assertEqual(out["kind"], "claude-folder-trust")
        self.assertEqual(out["target"], self.repo)
        self.assertEqual((out["action"], out["next_key"]), ("trust", "Down"))

    def test_agy_cursor_blacklisted_is_excluded(self):
        self.write_blacklist(self.repo + "\n")
        out = self.decide(self.agy(highlight_yes=True))
        self.assertEqual((out["action"], out["rule"], out["next_key"]), ("excluded", self.repo, None))

    def test_agy_multiple_gt_cursors_is_unknown(self):
        text = self.agy(highlight_yes=True).replace("    No, exit", "  > No, exit")
        out = self.decide(text)
        self.assertEqual((out["action"], out["next_key"]), ("unknown", None))

    # --- other screens ---

    def test_non_trust_screen_is_none(self):
        out = self.decide("› Write tests for @filename\n\n  demo-model · ~/proj\n")
        self.assertEqual(out, {"kind": "none", "target": None, "action": "none", "rule": None,
                               "next_key": None, "reason": out["reason"]})

    def test_partial_trust_screen_is_unknown(self):
        out = self.decide("  Trust this folder? Some new wording\n› 1. Yes\n")
        self.assertEqual((out["kind"], out["action"]), ("none", "unknown"))


if __name__ == "__main__":
    unittest.main()
