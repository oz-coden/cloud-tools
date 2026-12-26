import base64
from dataclasses import replace
import io
import unittest
from unittest.mock import call, patch
from auto import smoke as s

REPO = "org/project"
PROJECT = "runner-project"
START = s.status.Deployment(REPO, "false", s.ZONE, "2", "2026-12", 0, 20)
END = replace(START, used=2)


class SmokeTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.enterContext(patch.object(s.time, "sleep"))
        self.check = self.enterContext(patch.object(s.status, "check", side_effect=[START, END]))
        self.configure = self.enterContext(patch.object(s, "configure"))
        self.resources = self.enterContext(patch.object(s, "resources", return_value=[]))
        self.github = self.enterContext(patch.object(s, "github"))
        self.file = {"content": base64.b64encode(s.TEMPLATE.read_bytes())}
        self.before = [dict(id=77, full_name=REPO, private=True, default_branch="main"),
                       dict(state="active"), self.file, dict(workflow_runs=[])]
        self.jobs = [dict(id=i, name=f"sarm-node-{version}", runner_name=f"sarm-auto-77-{i}",
                          conclusion="success") for i, version in enumerate((24, 26), start=1)]
        self.done = [dict(workflow_run_id=99), dict(run_attempt=1, status="completed",
                     conclusion="success"), dict(jobs=self.jobs)]
        self.github.side_effect = self.before + self.done
        self.cycle = [call(PROJECT, True, 2), call(PROJECT, False, 20)]

    def test_default_read_only(self):
        s.smoke(PROJECT, REPO)
        self.configure.assert_not_called()
        self.assertEqual(self.github.call_count, 4)

    def test_one_dispatch_with_cleanup_before_enabling(self):
        self.resources.side_effect = [[], ["disks/sarm-auto-77-2"], []]
        s.smoke(PROJECT, REPO, True, True)
        self.assertEqual(self.configure.call_args_list, self.cycle+[call(PROJECT, True, 20)])
        self.assertEqual(self.resources.call_count, 3)
        self.assertEqual(self.github.call_args_list[4:], [
            call(REPO, "/actions/workflows/runner-check.yml/dispatches", "-X", "POST", "-f", "ref=main"),
            call(REPO, "/actions/runs/99"), call(REPO, "/actions/runs/99/jobs")])

    def test_only_two_additional_slots_and_default_disabled(self):
        self.check.side_effect = [replace(START, used=5), replace(END, used=7)]
        s.smoke(PROJECT, REPO, True)
        self.assertEqual(self.configure.call_args_list, [call(PROJECT, True, 7), call(PROJECT, False, 20)])

    def test_staging_requirements(self):
        for bad in (dict(enabled="true"), dict(used=19), dict(target="other/repo"), dict(concurrency="1")):
            self.check.side_effect = [replace(START, **bad)]
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                s.smoke(PROJECT, REPO, True, True)
        self.github.assert_not_called()
        self.configure.assert_not_called()

    def test_preflight_mismatch(self):
        self.file["content"] = b""
        with self.assertRaisesRegex(SystemExit, "template"):
            s.smoke(PROJECT, REPO, True, True)
        self.configure.assert_not_called()

    def test_wrong_runner_restores_disabled(self):
        self.jobs[0]["runner_name"] = "another-runner"
        with self.assertRaisesRegex(SystemExit, "expected runners"):
            s.smoke(PROJECT, REPO, True, True)
        self.assertEqual(self.configure.call_args_list, self.cycle)

    def test_lost_dispatch_response_never_retries(self):
        self.github.side_effect = self.before + [{}]
        with self.assertRaisesRegex(SystemExit, "Missing run ID"):
            s.smoke(PROJECT, REPO, True, True)
        self.assertEqual(self.github.call_count, 5)
        self.assertEqual(self.configure.call_args_list, self.cycle)

    def test_queue_timeout_cancels_only_this_run(self):
        self.github.side_effect = self.before + [dict(workflow_run_id=99),
            dict(run_attempt=1, status="queued"), dict(jobs=[]), {}]
        with patch.object(s.time, "monotonic", side_effect=[0, 421]), self.assertRaisesRegex(SystemExit, "Timed out"):
            s.smoke(PROJECT, REPO, True, True)
        self.github.assert_called_with(REPO, "/actions/runs/99/cancel", "-X", "POST")
        self.assertEqual(self.configure.call_args_list, self.cycle)

    def test_remaining_disk_blocks_activation(self):
        self.resources.side_effect = [[]]+[["disks/sarm-auto-77-2"]]*12
        with self.assertRaisesRegex(SystemExit, "still present"):
            s.smoke(PROJECT, REPO, True, True)
        self.assertEqual(self.configure.call_args_list, self.cycle)

    def test_wrong_ledger_blocks_activation(self):
        self.check.side_effect = [START, START]
        with self.assertRaisesRegex(SystemExit, "ledger"):
            s.smoke(PROJECT, REPO, True, True)
        self.assertEqual(self.configure.call_args_list, self.cycle)
