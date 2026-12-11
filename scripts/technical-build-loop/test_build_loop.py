"""Run the build-loop self-tests without invoking Codex or TestLookup services."""

import argparse
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
import sys
from unittest.mock import patch

import build_loop as loop


class BuildLoopTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.candidate = self.root / "candidate"
        self.candidate.mkdir()
        loop.git(self.candidate, "init", "-q", "-b", loop.BRANCH)
        (self.candidate / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
        (self.candidate / "test_app.py").write_text("def test_app(): pass\n", encoding="utf-8")
        (self.candidate / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n", encoding="utf-8")
        loop.git(self.candidate, "add", "--all")
        initial = loop.git(self.candidate, "write-tree")
        base = loop.git(self.candidate, "commit-tree", initial, "-m", "fixture",
                        env={**loop.os.environ, **loop.CHECKPOINT_IDENTITY})
        loop.git(self.candidate, "update-ref", "HEAD", base)
        loop.atomic_json(self.root / "state.json",
                         {"version": 1, "base": base, "head": base, "completed": {}, "active": None})
        self.base = base
        self.batches = {
            key: {
                "id": key, "title": key, "items": [story], "depends_on": dependencies,
                "ready": True, "checks": [], "test_paths": ["test_app.py"],
            }
            for key, story, dependencies in [
                ("first", "TL-R01", []),
                ("next", "TL-R02", ["first"]),
            ]
        }
        self.stories = {key: f"Fixture {key}" for key in ("TL-R01", "TL-R02")}

    def state(self):
        return loop.read_json(self.root / "state.json")

    def edit(self, command, cwd, log, timeout, prompt=None, env=None):
        self.assertEqual(cwd, self.candidate)
        log.write_text("synthetic editor invoked", encoding="utf-8")
        for name in ("app.py", "test_app.py"):
            with (cwd / name).open("a", encoding="utf-8") as stream:
                stream.write("# candidate change\n")
        return 0

    def run_batches(self, verifier=lambda *args: None, edit=None, **options):
        args = argparse.Namespace(check_timeout=10, agent_timeout=10, batch=None, limit=None,
                                  codex=None, attempts=1, retry=False)
        vars(args).update(options)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.ExitStack() as hooks:
            hooks.enter_context(patch.object(loop, "resolve_codex", return_value="synthetic-executor"))
            hooks.enter_context(patch.object(loop, "run_logged", side_effect=edit or self.edit))
            hooks.enter_context(patch.object(loop, "verify", side_effect=verifier))
            loop.run_loop(self.root, self.batches, self.stories, args)

    def test_pass_resume_and_dependency_order(self):
        self.run_batches(limit=1)
        self.assertEqual(set(self.state()["completed"]), {"first"})
        first = self.state()["head"]
        self.assertNotEqual(first, self.base)
        self.assertTrue((self.root / "patches" / "first.patch").is_file())
        self.run_batches()
        self.assertEqual(list(self.state()["completed"]), ["first", "next"])
        self.assertEqual(self.state()["completed"]["next"]["base"], first)

    def test_failed_verification_preserves_patch_candidate_and_budget(self):
        with self.assertRaisesRegex(loop.LoopError, "exhausted"):
            self.run_batches(verifier=lambda *args: "fixed check failed")
        self.assertEqual(self.state()["head"], self.base)
        self.assertTrue(loop.git(self.candidate, "status", "--porcelain"))
        with self.assertRaisesRegex(loop.LoopError, "exhausted"):
            self.run_batches()
        self.run_batches(limit=1, retry=True)
        self.assertEqual(self.state()["completed"]["first"]["attempts"], 2)
        self.assertTrue((self.root / "evidence" / "first" / "attempt-001" / "codex.log").is_file())

    def test_working_files_cannot_change_during_verification(self):
        def mutate(candidate, *args):
            (candidate / "app.py").write_text("VALUE = 999\n", encoding="utf-8")
            return None
        with self.assertRaisesRegex(loop.LoopError, "exhausted"):
            self.run_batches(verifier=mutate)
        self.assertEqual(self.state()["head"], self.base)
        self.assertIn("changed during verification", self.state()["active"]["reason"])

    def test_checkpoint_recovers_after_interruption(self):
        with patch.object(loop, "checkpoint", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_batches(limit=1)
        prepared = self.state()["active"]["checkpoint"]
        self.assertEqual(self.state()["head"], self.base)
        self.run_batches(limit=1, edit=lambda *args, **kwargs: self.fail("editor ran again"))
        self.assertEqual(self.state()["head"], prepared)

    def test_dirty_candidate_is_refused_before_editor(self):
        (self.candidate / "personal.txt").write_text("keep", encoding="utf-8")
        with self.assertRaisesRegex(loop.LoopError, "changes outside an active batch"):
            self.run_batches(edit=lambda *args, **kwargs: self.fail("editor ran"))
        self.assertEqual((self.candidate / "personal.txt").read_text(encoding="utf-8"), "keep")

    def test_ready_and_deferred_prerequisite(self):
        with self.assertRaisesRegex(loop.LoopError, "is not ready"):
            self.run_batches(batch="next")
        self.batches["first"]["ready"] = False
        self.run_batches(edit=lambda *args, **kwargs: self.fail("editor ran"))
        self.assertFalse(self.state()["completed"])

    def test_required_test_report_rejects_skips_and_zero_cases(self):
        report = self.root / "sample.xml"
        report.write_text("<testsuite/>", encoding="utf-8")
        self.assertIn("0 passed", loop.verify_count(report, pytest=True))
        report.write_text("<testsuite><testcase><skipped/></testcase></testsuite>", encoding="utf-8")
        self.assertIn("1 skipped", loop.verify_count(report, pytest=True))
        report.write_text("<testsuite><testcase/></testsuite>", encoding="utf-8")
        self.assertIsNone(loop.verify_count(report, pytest=True))

    def test_check_working_directory_cannot_escape_candidate(self):
        with self.assertRaisesRegex(loop.LoopError, "stay inside"):
            loop.safe_child(self.candidate, "../")

    def submit_patch(self, expected_value):
        patch_file = self.root / "product.patch"
        patch_file.write_text(
            "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n"
            "@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n"
            "diff --git a/test_app.py b/test_app.py\n--- a/test_app.py\n+++ b/test_app.py\n"
            "@@ -1 +1,3 @@\n-def test_app(): pass\n+from app import VALUE\n"
            f"+def test_app():\n+    assert VALUE == {expected_value}\n", encoding="utf-8", newline="\n")
        self.batches["first"]["checks"] = [{
            "cwd": ".", "label": "fixture regression",
            "argv": ["{python}", "-m", "pytest", "--disable-plugin-autoload", "-q", "test_app.py"],
        }]
        args = argparse.Namespace(batch="first", patch=patch_file, limit=None, attempts=1, retry=False,
                                  check_timeout=30, python_by_dir={}, python=sys.executable)
        with patch.object(loop, "resolve_codex", side_effect=AssertionError("unexpected editor")):
            loop.run_loop(self.root, self.batches, self.stories, args)

    def test_patch_uses_real_verification_and_retains_input(self):
        self.submit_patch(2)
        done = self.state()["completed"]["first"]
        evidence = self.root / done["evidence"]
        self.assertEqual((evidence / "submission.patch").read_bytes(), (self.root / "product.patch").read_bytes())
        self.assertIsNone(loop.verify_count(evidence / "pytest-1.xml", pytest=True))

    def test_patch_that_fails_verification_keeps_previous_head(self):
        with self.assertRaisesRegex(loop.LoopError, "fixture regression exited"):
            self.submit_patch(9)
        self.assertEqual(self.state()["head"], self.base)
        self.assertEqual(self.state()["completed"], {})


if __name__ == "__main__":
    unittest.main()
